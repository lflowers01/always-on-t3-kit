#!/usr/bin/env python3
"""RAM/CPU/disk admission watchdog and gemproxy.py service guard.

Defaults to non-destructive --dry-run single-tick mode unless --daemon and --apply
are passed explicitly. Distinguishes signed_out SSO expiry (requiring interactive
re-login) from hung/crashed proxy processes so Playwright is never loop-restarted.
Enforces Win32 Job Object or POSIX RLIMIT_AS memory caps on bounded child tasks.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Sequence

_SCRIPT_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _SCRIPT_DIR.parent
for _p in (str(_SCRIPT_DIR), str(_REPO_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from control_plane.kit_config import load_config
from preflight_audit import (
    CREATE_NO_WINDOW,
    DEFAULT_PROXY_PORT,
    HttpProbe,
    compute_subagent_cap,
    default_http_probe,
    expand_config_path,
    is_strict_int,
    parse_port_from_url,
    read_host_resources,
)

CREATE_SUSPENDED = 0x00000004 if os.name == "nt" else 0
DETACHED_NO_WINDOW = (0x08000000 | 0x00000008) if os.name == "nt" else 0
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
JOB_OBJECT_LIMIT_PRIORITY_CLASS = 0x0020
JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x0100
JOB_OBJECT_LIMIT_JOB_MEMORY = 0x0200
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
IDLE_PRIORITY_CLASS = 0x0040
NORMAL_PRIORITY_CLASS = 0x0020
BELOW_NORMAL_PRIORITY_CLASS = 0x4000
ABOVE_NORMAL_PRIORITY_CLASS = 0x8000
PROCESS_SET_INFORMATION = 0x0200
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TH32CS_SNAPPROCESS = 0x00000002
DEFAULT_WORKER_CHILD_NAMES = ("node.exe", "python.exe", "pythonw.exe", "agy.exe")

DEFAULT_DOWN_FOR_SECONDS = 300
DEFAULT_MAX_RESTARTS = 3
DEFAULT_RESTART_COOLDOWN_SECONDS = 600
DEFAULT_HYSTERESIS_SECONDS = 90
DEFAULT_DISK_HYSTERESIS_GB = 0.5
DEFAULT_INTERVAL_SECONDS = 20
DEFAULT_CHILD_CAP_GB = 2.0
DEFAULT_BROWSER_CDP_PORT = 9222
DEFAULT_BROWSER_MAX_TABS = 6
DEFAULT_BROWSER_PROBE_TIMEOUT_SECONDS = 1.5
DEFAULT_BROWSER_COOLDOWN_SECONDS = 60
DEFAULT_BROWSER_START_TIMEOUT_SECONDS = 20.0

_LOOPBACK_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def set_system_keep_awake(enable: bool = True) -> bool:
    """Prevent Windows idle S0/S3 sleep without forcing the laptop panel on."""
    if os.name != "nt":
        return False
    flags = (ES_CONTINUOUS | ES_SYSTEM_REQUIRED) if enable else ES_CONTINUOUS
    res = ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint(flags))
    return bool(res)


def process_alive(pid: int) -> bool:
    if not is_strict_int(pid) or pid <= 0:
        return False
    if os.name == "nt":
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        exit_code = ctypes.c_ulong()
        ok = ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
        ctypes.windll.kernel32.CloseHandle(handle)
        return bool(ok) and exit_code.value == 259
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def validate_positive_cap_gb(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite positive number")
    fval = float(value)
    if not math.isfinite(fval) or fval <= 0.0 or fval > 1024.0:
        raise ValueError(f"{name} must be a finite positive number in (0, 1024]")
    return fval


def create_memory_job_object(
    job_gb: float,
    proc_gb: float | None = None,
    priority_class: int | None = None,
) -> Any:
    """Create a Win32 Job Object configured with memory limits, optional priority class, and KILL_ON_JOB_CLOSE."""
    job_val = validate_positive_cap_gb(job_gb, "job_gb")
    eff_proc = proc_gb if proc_gb is not None else job_val
    proc_val = validate_positive_cap_gb(eff_proc, "proc_gb")
    if priority_class is not None and (not is_strict_int(priority_class) or priority_class <= 0):
        raise ValueError("priority_class must be a positive int or None")
    if os.name != "nt":
        return None

    from ctypes import wintypes as W

    k32 = ctypes.windll.kernel32

    class _BasicLimit(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", W.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", W.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", W.DWORD),
            ("SchedulingClass", W.DWORD),
        ]

    class _IoCounters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulonglong) for name in ("r_op", "w_op", "o_op", "r_tr", "w_tr", "o_tr")]

    class _ExtendedLimit(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _BasicLimit),
            ("IoInfo", _IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, W.LPCWSTR]
    k32.CreateJobObjectW.restype = W.HANDLE
    k32.SetInformationJobObject.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD]
    k32.SetInformationJobObject.restype = W.BOOL
    k32.CloseHandle.argtypes = [W.HANDLE]
    k32.CloseHandle.restype = W.BOOL

    job = k32.CreateJobObjectW(None, None)
    if not job:
        return None
    info = _ExtendedLimit()
    limit_flags = (
        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        | JOB_OBJECT_LIMIT_PROCESS_MEMORY
        | JOB_OBJECT_LIMIT_JOB_MEMORY
    )
    if priority_class is not None:
        limit_flags |= JOB_OBJECT_LIMIT_PRIORITY_CLASS
        info.BasicLimitInformation.PriorityClass = priority_class
    info.BasicLimitInformation.LimitFlags = limit_flags
    info.ProcessMemoryLimit = int(proc_val * (2**30))
    info.JobMemoryLimit = int(job_val * (2**30))
    if not k32.SetInformationJobObject(W.HANDLE(job), 9, ctypes.byref(info), ctypes.sizeof(info)):
        k32.CloseHandle(W.HANDLE(job))
        return None
    return job


def apply_current_process_job_cap(
    job_gb: float,
    proc_gb: float | None = None,
    priority_class: int | None = None,
) -> Any:
    """Attach a Win32 Job Object memory cap + kill-on-close to the current process."""
    job = create_memory_job_object(job_gb=job_gb, proc_gb=proc_gb, priority_class=priority_class)
    if not job or os.name != "nt":
        return None
    from ctypes import wintypes as W

    k32 = ctypes.windll.kernel32
    k32.GetCurrentProcess.restype = W.HANDLE
    k32.AssignProcessToJobObject.argtypes = [W.HANDLE, W.HANDLE]
    k32.AssignProcessToJobObject.restype = W.BOOL
    k32.AssignProcessToJobObject(W.HANDLE(job), W.HANDLE(k32.GetCurrentProcess()))
    return job


def run_capped_command(
    argv: Sequence[str],
    max_gb: float = DEFAULT_CHILD_CAP_GB,
    dry_run: bool = False,
    priority_class: int | None = BELOW_NORMAL_PRIORITY_CLASS,
) -> int:
    cap_val = validate_positive_cap_gb(max_gb, "max_gb")
    if not isinstance(dry_run, bool):
        raise TypeError("dry_run must be a bool")
    if priority_class is not None and (not is_strict_int(priority_class) or priority_class <= 0):
        raise ValueError("priority_class must be a positive int or None")
    if not argv:
        raise ValueError("argv must be non-empty")
    if dry_run:
        return 0

    if os.name == "nt":
        from ctypes import wintypes as W

        k32 = ctypes.windll.kernel32
        ntdll = ctypes.windll.ntdll
        k32.AssignProcessToJobObject.argtypes = [W.HANDLE, W.HANDLE]
        k32.AssignProcessToJobObject.restype = W.BOOL
        k32.CloseHandle.argtypes = [W.HANDLE]
        k32.CloseHandle.restype = W.BOOL
        ntdll.NtResumeProcess.argtypes = [W.HANDLE]
        ntdll.NtResumeProcess.restype = ctypes.c_long

        job = create_memory_job_object(job_gb=cap_val, proc_gb=cap_val, priority_class=priority_class)
        try:
            proc = subprocess.Popen(list(argv), creationflags=CREATE_NO_WINDOW | CREATE_SUSPENDED)
            child_handle = W.HANDLE(int(proc._handle))
            try:
                if job:
                    if not k32.AssignProcessToJobObject(W.HANDLE(job), child_handle):
                        proc.kill()
                        proc.wait()
                        raise OSError("AssignProcessToJobObject failed for child process")
                ntdll.NtResumeProcess(child_handle)
                return int(proc.wait())
            except BaseException:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
                raise
        finally:
            if job:
                k32.CloseHandle(W.HANDLE(job))

    import resource

    byte_cap = int(cap_val * (2**30))

    def _preexec() -> None:
        resource.setrlimit(resource.RLIMIT_AS, (byte_cap, byte_cap))

    proc_posix = subprocess.run(list(argv), check=False, preexec_fn=_preexec)
    return int(proc_posix.returncode)


class ProxyGuard:
    """Rate-limited gemproxy.py health monitor with signed_out hysteresis."""

    def __init__(
        self,
        port: int = DEFAULT_PROXY_PORT,
        proxy_dir: Path | None = None,
        http_probe: HttpProbe = default_http_probe,
        spawner: Callable[[Sequence[str], Path], None] | None = None,
        down_for_s: int = DEFAULT_DOWN_FOR_SECONDS,
        max_restarts: int = DEFAULT_MAX_RESTARTS,
        cooldown_s: int = DEFAULT_RESTART_COOLDOWN_SECONDS,
        max_starting_s: int = DEFAULT_DOWN_FOR_SECONDS,
        auto_restart: bool = False,
        dry_run: bool = True,
    ) -> None:
        if not is_strict_int(port) or not (1 <= port <= 65535):
            raise ValueError("port must be an int in 1..65535")
        for arg_name, arg_val in (
            ("down_for_s", down_for_s),
            ("max_restarts", max_restarts),
            ("cooldown_s", cooldown_s),
            ("max_starting_s", max_starting_s),
        ):
            if not is_strict_int(arg_val) or arg_val < 0:
                raise ValueError(f"{arg_name} must be a non-negative int")
        if not isinstance(auto_restart, bool) or not isinstance(dry_run, bool):
            raise TypeError("auto_restart and dry_run must be bool")
        self.port = port
        self.proxy_dir = proxy_dir
        self.http_probe = http_probe
        self.spawner = spawner or self._default_spawn
        self.down_for_s = down_for_s
        self.max_restarts = max_restarts
        self.cooldown_s = cooldown_s
        self.max_starting_s = max_starting_s
        self.auto_restart = auto_restart
        self.dry_run = dry_run
        self.bad_since: float | None = None
        self.starting_since: float | None = None
        self.restarts = 0
        self.last_restart = 0.0

    @staticmethod
    def _default_spawn(argv: Sequence[str], cwd: Path) -> None:
        kwargs: dict[str, Any] = {
            "cwd": str(cwd),
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        if os.name == "nt":
            kwargs["creationflags"] = DETACHED_NO_WINDOW
        else:
            kwargs["start_new_session"] = True
        subprocess.Popen(list(argv), **kwargs)

    def resolve_proxy_dir(self) -> Path | None:
        if self.proxy_dir and (self.proxy_dir / "gemproxy.py").is_file():
            return self.proxy_dir
        cfg = load_config()
        candidates = [
            Path(os.environ["EMULATED_ANTIGRAVITY_DIR"]) if os.environ.get("EMULATED_ANTIGRAVITY_DIR") else None,
            cfg.connector_install_dir,
            Path(os.environ["LOCALAPPDATA"]) / "EmulatedAntigravity" if os.environ.get("LOCALAPPDATA") else None,
            Path.home() / ".local" / "share" / "emulated-antigravity",
        ]
        for cand in candidates:
            if cand is not None and (cand / "gemproxy.py").is_file():
                return cand
        return None

    def tick(self, now: float | None = None) -> dict[str, Any]:
        if now is not None:
            if isinstance(now, bool) or not isinstance(now, (int, float)):
                raise TypeError("now must be numeric")
            if not math.isfinite(float(now)):
                raise ValueError("now must be finite")
            ts = float(now)
        else:
            ts = time.time()
        code, payload, err = self.http_probe(f"http://127.0.0.1:{self.port}/health", 3.0)
        raw_status = str(payload.get("status", "unreachable")) if (code == 200 and isinstance(payload, dict)) else "unreachable"

        if raw_status == "ready":
            self.bad_since = None
            self.starting_since = None
            return {
                "proxy_status": "ready",
                "sso_reauth_needed": False,
                "action": "none",
                "restarts_used": self.restarts,
            }

        if raw_status == "signed_out":
            # Never restart gemproxy when the browser session needs interactive SSO/MFA.
            self.bad_since = None
            self.starting_since = None
            return {
                "proxy_status": "signed_out",
                "sso_reauth_needed": True,
                "action": "await_interactive_login",
                "restarts_used": self.restarts,
            }

        if raw_status == "starting":
            if self.starting_since is None:
                self.starting_since = ts
            if (ts - self.starting_since) < self.max_starting_s:
                return {
                    "proxy_status": "starting",
                    "sso_reauth_needed": False,
                    "action": "wait_startup",
                    "restarts_used": self.restarts,
                }
            if self.bad_since is None:
                self.bad_since = self.starting_since
        else:
            self.starting_since = None

        if self.bad_since is None:
            self.bad_since = ts

        down_elapsed = ts - self.bad_since
        cooldown_ok = (self.last_restart == 0.0) or ((ts - self.last_restart) >= self.cooldown_s)
        can_restart = (
            self.auto_restart
            and down_elapsed >= self.down_for_s
            and cooldown_ok
            and self.restarts < self.max_restarts
        )
        if not can_restart:
            return {
                "proxy_status": raw_status,
                "detail": err or raw_status,
                "sso_reauth_needed": False,
                "down_seconds": int(down_elapsed),
                "action": "monitor_only",
                "restarts_used": self.restarts,
            }

        pdir = self.resolve_proxy_dir()
        if pdir is None:
            return {
                "proxy_status": raw_status,
                "sso_reauth_needed": False,
                "down_seconds": int(down_elapsed),
                "action": "proxy_dir_not_found",
                "restarts_used": self.restarts,
            }

        cfg_interp: Path | None = None
        cfg_path = pdir / "config.json"
        if cfg_path.is_file():
            try:
                cfg_data = json.loads(cfg_path.read_text(encoding="utf-8", errors="replace"))
                if isinstance(cfg_data, dict) and isinstance(cfg_data.get("python"), str):
                    cand_py = expand_config_path(cfg_data["python"])
                    if cand_py.is_file():
                        cfg_interp = cand_py
            except json.JSONDecodeError:
                pass
        base_py = cfg_interp or Path(sys.executable)
        pyw = base_py.with_name("pythonw.exe")
        interp = str(pyw if (os.name == "nt" and pyw.is_file()) else base_py)
        cmd = [interp, str(pdir / "gemproxy.py"), "serve"]
        if self.dry_run:
            return {
                "proxy_status": raw_status,
                "sso_reauth_needed": False,
                "down_seconds": int(down_elapsed),
                "action": "would_restart_proxy",
                "restarts_used": self.restarts,
            }

        self.restarts += 1
        self.last_restart = ts
        self.starting_since = None
        self.spawner(cmd, pdir)
        return {
            "proxy_status": "restarting",
            "sso_reauth_needed": False,
            "down_seconds": int(down_elapsed),
            "action": "restarted_proxy",
            "restarts_used": self.restarts,
        }


class BrowserGuard:
    """Warm loopback CDP browser (127.0.0.1:9222) monitor, tab-cap reaper, and windowless restarter."""

    def __init__(
        self,
        port: int = DEFAULT_BROWSER_CDP_PORT,
        ctl_path: Path | None = None,
        state_path: Path | None = None,
        http_probe: HttpProbe = default_http_probe,
        runner: Callable[[Sequence[str], Path, float], tuple[int, str, str]] | None = None,
        probe_timeout_s: float = DEFAULT_BROWSER_PROBE_TIMEOUT_SECONDS,
        cooldown_s: int = DEFAULT_BROWSER_COOLDOWN_SECONDS,
        start_timeout_s: float = DEFAULT_BROWSER_START_TIMEOUT_SECONDS,
        auto_start: bool = True,
        dry_run: bool = True,
        max_tabs: int = DEFAULT_BROWSER_MAX_TABS,
        tabs_probe: Callable[[str, float], tuple[int, list[dict[str, Any]] | None, str]] | None = None,
        tab_closer: Callable[[str, float], bool] | None = None,
    ) -> None:
        if not is_strict_int(port) or not (1 <= port <= 65535):
            raise ValueError("port must be an int in 1..65535")
        if not is_strict_int(cooldown_s) or cooldown_s < 0:
            raise ValueError("cooldown_s must be a non-negative int")
        if not is_strict_int(max_tabs) or max_tabs < 1:
            raise ValueError("max_tabs must be an int >= 1")
        self.probe_timeout_s = validate_positive_cap_gb(probe_timeout_s, "probe_timeout_s")
        self.start_timeout_s = validate_positive_cap_gb(start_timeout_s, "start_timeout_s")
        if not isinstance(auto_start, bool) or not isinstance(dry_run, bool):
            raise TypeError("auto_start and dry_run must be bool")
        self.port = port
        self.ctl_path = ctl_path
        self.state_path = state_path
        self.http_probe = http_probe
        self.tabs_probe = tabs_probe
        self.tab_closer = tab_closer or self._default_tab_closer
        self.runner = runner or self._default_runner
        self.cooldown_s = cooldown_s
        self.auto_start = auto_start
        self.dry_run = dry_run
        self.max_tabs = max_tabs
        self.bad_since: float | None = None
        self.restarts = 0
        self.last_restart = 0.0
        self.total_tabs_reaped = 0

    @staticmethod
    def _default_tabs_probe(url: str, timeout_s: float = 1.5) -> tuple[int, list[dict[str, Any]] | None, str]:
        req = urllib.request.Request(url, method="GET")
        try:
            with _LOOPBACK_NO_PROXY_OPENER.open(req, timeout=timeout_s) as resp:
                code = int(getattr(resp, "status", 200))
                payload = json.loads(resp.read().decode("utf-8", errors="replace"))
                if isinstance(payload, list):
                    return code, payload, ""
                return code, None, "non_list_json"
        except urllib.error.HTTPError as exc:
            return int(exc.code), None, f"http_{exc.code}"
        except Exception as exc:
            return 0, None, type(exc).__name__

    @staticmethod
    def _default_tab_closer(url: str, timeout_s: float = 1.5) -> bool:
        req = urllib.request.Request(url, method="GET")
        try:
            with _LOOPBACK_NO_PROXY_OPENER.open(req, timeout=timeout_s) as resp:
                resp.read()
                return 200 <= int(getattr(resp, "status", 200)) < 300
        except Exception:
            return False

    @staticmethod
    def _default_runner(argv: Sequence[str], cwd: Path, timeout_s: float = 20.0) -> tuple[int, str, str]:
        kwargs: dict[str, Any] = {
            "cwd": str(cwd),
            "stdin": subprocess.DEVNULL,
            "capture_output": True,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "timeout": timeout_s,
            "check": False,
        }
        if os.name == "nt":
            kwargs["creationflags"] = CREATE_NO_WINDOW
        try:
            proc = subprocess.run(list(argv), **kwargs)
            return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
        except subprocess.TimeoutExpired:
            return 124, "", "command_timed_out"
        except OSError as exc:
            return 126, "", str(exc)

    def resolve_ctl_path(self) -> Path | None:
        if self.ctl_path is not None:
            return self.ctl_path if self.ctl_path.is_file() else None
        cfg = load_config()
        candidates = [
            Path(os.environ["T3_KIT_BROWSER_ROOT"]) / "browser_ctl.py" if os.environ.get("T3_KIT_BROWSER_ROOT") else None,
            Path(os.environ["BOSS_BROWSER_ROOT"]) / "browser_ctl.py" if os.environ.get("BOSS_BROWSER_ROOT") else None,
            cfg.browser_root_dir / "browser_ctl.py",
            _REPO_ROOT / "browser" / "browser_ctl.py",
        ]
        for cand in candidates:
            if cand is not None and cand.is_file():
                return cand
        return None

    def resolve_state_path(self, ctl: Path | None = None) -> Path:
        if self.state_path is not None:
            return self.state_path
        if self.ctl_path is None and os.environ.get("BOSS_BROWSER_STATE"):
            return Path(os.environ["BOSS_BROWSER_STATE"])
        eff_ctl = ctl if ctl is not None else self.ctl_path
        if eff_ctl is not None:
            return eff_ctl.parent / "state.json"
        return load_config().browser_root_dir / "state.json"

    def _inspect_and_reap_tabs(self) -> dict[str, Any]:
        list_url = f"http://127.0.0.1:{self.port}/json/list"
        raw_targets: Any = None
        if self.tabs_probe is not None:
            code, raw_targets, _ = self.tabs_probe(list_url, self.probe_timeout_s)
            if code != 200 or not isinstance(raw_targets, list):
                raw_targets = None
        elif self.http_probe is default_http_probe:
            code, raw_targets, _ = self._default_tabs_probe(list_url, self.probe_timeout_s)
            if code != 200 or not isinstance(raw_targets, list):
                raw_targets = None
        else:
            code, maybe_list, _ = self.http_probe(list_url, self.probe_timeout_s)
            if code == 200 and isinstance(maybe_list, list):
                raw_targets = maybe_list

        if not isinstance(raw_targets, list):
            return {"open_tabs": None, "open_tabs_before_reap": None, "tabs_reaped": 0, "action": "none"}

        page_tabs = [t for t in raw_targets if isinstance(t, dict) and t.get("type") == "page" and t.get("id")]
        open_before = len(page_tabs)
        excess = max(0, open_before - self.max_tabs)
        if excess == 0:
            return {"open_tabs": open_before, "open_tabs_before_reap": open_before, "tabs_reaped": 0, "action": "none"}
        if self.dry_run:
            return {"open_tabs": open_before, "open_tabs_before_reap": open_before, "tabs_reaped": 0, "action": "would_reap_tabs"}

        candidates = list(reversed(page_tabs[self.max_tabs :]))
        reaped = 0
        for tab in candidates:
            tid = str(tab.get("id", "")).strip()
            if not tid:
                continue
            close_url = f"http://127.0.0.1:{self.port}/json/close/{urllib.parse.quote(tid, safe='')}"
            if self.tab_closer(close_url, self.probe_timeout_s):
                reaped += 1
        self.total_tabs_reaped += reaped
        return {
            "open_tabs": max(0, open_before - reaped),
            "open_tabs_before_reap": open_before,
            "tabs_reaped": reaped,
            "action": "reaped_tabs" if reaped > 0 else "none",
        }

    def read_state_mode(self, ctl: Path | None = None) -> str | None:
        spath = self.resolve_state_path(ctl)
        if not spath.is_file():
            return None
        try:
            data = json.loads(spath.read_text(encoding="utf-8", errors="replace"))
        except (OSError, json.JSONDecodeError):
            return None
        if isinstance(data, dict) and isinstance(data.get("mode"), str):
            return data["mode"].strip().lower()
        return None

    def tick(self, now: float | None = None) -> dict[str, Any]:
        if now is not None:
            if isinstance(now, bool) or not isinstance(now, (int, float)):
                raise TypeError("now must be numeric")
            if not math.isfinite(float(now)):
                raise ValueError("now must be finite")
            ts = float(now)
        else:
            ts = time.time()

        probe_url = f"http://127.0.0.1:{self.port}/json/version"
        code, payload, err = self.http_probe(probe_url, self.probe_timeout_s)
        if code == 200 and isinstance(payload, dict):
            self.bad_since = None
            tab_stats = self._inspect_and_reap_tabs()
            return {
                "browser_cdp_status": "ready",
                "port": self.port,
                "action": tab_stats["action"],
                "restarts_used": self.restarts,
                "max_tabs": self.max_tabs,
                "open_tabs": tab_stats["open_tabs"],
                "open_tabs_before_reap": tab_stats["open_tabs_before_reap"],
                "tabs_reaped": tab_stats["tabs_reaped"],
                "total_tabs_reaped": self.total_tabs_reaped,
            }

        if self.bad_since is None:
            self.bad_since = ts

        ctl = self.resolve_ctl_path()
        mode = self.read_state_mode(ctl)
        if mode == "gui":
            return {"browser_cdp_status": "gui_mode", "port": self.port, "mode": "gui", "action": "skip_gui_mode", "restarts_used": self.restarts}
        if ctl is None:
            return {"browser_cdp_status": "unreachable", "port": self.port, "detail": err or "unreachable", "action": "ctl_not_found", "restarts_used": self.restarts}
        if not self.auto_start:
            return {"browser_cdp_status": "unreachable", "port": self.port, "detail": err or "unreachable", "action": "monitor_only", "restarts_used": self.restarts}

        cooldown_ok = (self.last_restart == 0.0) or ((ts - self.last_restart) >= self.cooldown_s)
        if not cooldown_ok:
            return {
                "browser_cdp_status": "unreachable",
                "port": self.port,
                "detail": err or "unreachable",
                "cooldown_remaining_s": max(0, int(math.ceil(self.cooldown_s - (ts - self.last_restart)))),
                "action": "cooldown_wait",
                "restarts_used": self.restarts,
            }

        base_py = Path(sys.executable)
        py_exe = base_py.with_name("python.exe")
        interp = str(py_exe if (os.name == "nt" and py_exe.is_file()) else base_py)
        cmd = [interp, str(ctl), "start", "--json"]
        if self.port != DEFAULT_BROWSER_CDP_PORT:
            cmd.extend(["--port", str(self.port)])

        if self.dry_run:
            return {"browser_cdp_status": "unreachable", "port": self.port, "action": "would_start_browser", "restarts_used": self.restarts}

        self.restarts += 1
        self.last_restart = ts
        rc, out, serr = self.runner(cmd, ctl.parent, self.start_timeout_s)
        if rc != 0:
            return {"browser_cdp_status": "unreachable", "port": self.port, "detail": (serr or out or f"exit_{rc}")[:200], "exit_code": rc, "action": "start_failed", "restarts_used": self.restarts}

        code2, payload2, _ = self.http_probe(probe_url, self.probe_timeout_s)
        ready_now = code2 == 200 and isinstance(payload2, dict)
        if ready_now:
            self.bad_since = None
        return {"browser_cdp_status": "ready" if ready_now else "starting", "port": self.port, "action": "started_browser", "restarts_used": self.restarts}


def _default_list_processes() -> list[dict[str, Any]]:
    """Enumerate live processes (pid, ppid, name) on Windows via Win32 Toolhelp32."""
    if os.name != "nt":
        return []
    from ctypes import wintypes as W

    class _ProcessEntry32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", W.DWORD),
            ("cntUsage", W.DWORD),
            ("th32ProcessID", W.DWORD),
            ("th32DefaultHeapID", ctypes.c_void_p),
            ("th32ModuleID", W.DWORD),
            ("cntThreads", W.DWORD),
            ("th32ParentProcessID", W.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", W.DWORD),
            ("szExeFile", W.WCHAR * 260),
        ]

    k32 = ctypes.windll.kernel32
    k32.CreateToolhelp32Snapshot.argtypes = [W.DWORD, W.DWORD]
    k32.CreateToolhelp32Snapshot.restype = W.HANDLE
    k32.Process32FirstW.argtypes = [W.HANDLE, ctypes.POINTER(_ProcessEntry32W)]
    k32.Process32FirstW.restype = W.BOOL
    k32.Process32NextW.argtypes = [W.HANDLE, ctypes.POINTER(_ProcessEntry32W)]
    k32.Process32NextW.restype = W.BOOL
    k32.CloseHandle.argtypes = [W.HANDLE]
    k32.CloseHandle.restype = W.BOOL

    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == W.HANDLE(-1).value:
        return []
    results: list[dict[str, Any]] = []
    try:
        entry = _ProcessEntry32W()
        entry.dwSize = ctypes.sizeof(_ProcessEntry32W)
        if k32.Process32FirstW(snap, ctypes.byref(entry)):
            while True:
                results.append(
                    {
                        "pid": int(entry.th32ProcessID),
                        "ppid": int(entry.th32ParentProcessID),
                        "name": str(entry.szExeFile),
                        "cmdline": "",
                    }
                )
                if not k32.Process32NextW(snap, ctypes.byref(entry)):
                    break
    finally:
        k32.CloseHandle(snap)
    return results


def _default_get_priority(pid: int) -> int | None:
    if os.name != "nt" or not is_strict_int(pid) or pid <= 0:
        return None
    k32 = ctypes.windll.kernel32
    handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        prio = int(k32.GetPriorityClass(handle))
        return prio if prio > 0 else None
    finally:
        k32.CloseHandle(handle)


def _default_set_priority(pid: int, priority_class: int) -> bool:
    if os.name != "nt" or not is_strict_int(pid) or pid <= 0:
        return False
    k32 = ctypes.windll.kernel32
    handle = k32.OpenProcess(PROCESS_SET_INFORMATION, False, pid)
    if not handle:
        return False
    try:
        return bool(k32.SetPriorityClass(handle, priority_class))
    finally:
        k32.CloseHandle(handle)


def _default_load_cmdlines(pids: Sequence[int]) -> dict[int, str]:
    """Fetch CommandLine for specific PIDs via a targeted Win32_Process query."""
    if os.name != "nt":
        return {}
    clean_pids = sorted({int(p) for p in pids if is_strict_int(p) and p > 0})
    if not clean_pids:
        return {}
    filter_expr = " OR ".join(f"ProcessId={p}" for p in clean_pids)
    ps_cmd = (
        f'Get-CimInstance Win32_Process -Filter "{filter_expr}" '
        "| Select-Object ProcessId, CommandLine | ConvertTo-Json -Compress"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_cmd],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10.0,
            creationflags=CREATE_NO_WINDOW,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {}
    if proc.returncode != 0 or not (proc.stdout or "").strip():
        return {}
    try:
        parsed = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {}
    items = parsed if isinstance(parsed, list) else [parsed]
    out: dict[int, str] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        pid = item.get("ProcessId")
        if is_strict_int(pid) and pid > 0:
            out[int(pid)] = str(item.get("CommandLine") or "")
    return out


def _is_protected_process(proc: dict[str, Any], self_pid: int) -> bool:
    pid = proc.get("pid")
    if pid == self_pid:
        return True
    name = str(proc.get("name") or "").strip().lower()
    cmd = str(proc.get("cmdline") or "").strip().lower()
    if name == "t3.exe" or name.startswith("tailscale") or name.startswith("sshd"):
        return True
    if "shelf_watchdog.py" in cmd:
        return True
    if "gemproxy.py" in cmd and " serve" in cmd:
        return True
    return False


class PriorityGuard:
    """Keep t3.exe at AboveNormal and demote T3-spawned agent worker children to BelowNormal."""

    def __init__(
        self,
        dry_run: bool = True,
        worker_child_names: Sequence[str] = DEFAULT_WORKER_CHILD_NAMES,
        process_lister: Callable[[], Sequence[dict[str, Any]]] = _default_list_processes,
        priority_getter: Callable[[int], int | None] = _default_get_priority,
        priority_setter: Callable[[int, int], bool] = _default_set_priority,
        self_pid: int | None = None,
        cmdline_loader: Callable[[Sequence[int]], dict[int, str]] | None = None,
    ) -> None:
        if not isinstance(dry_run, bool):
            raise TypeError("dry_run must be bool")
        self.dry_run = dry_run
        self.worker_child_names = frozenset(n.strip().lower() for n in worker_child_names if n.strip())
        self.process_lister = process_lister
        self.priority_getter = priority_getter
        self.priority_setter = priority_setter
        self.self_pid = os.getpid() if self_pid is None else int(self_pid)
        if cmdline_loader is not None:
            self.cmdline_loader: Callable[[Sequence[int]], dict[int, str]] | None = cmdline_loader
        elif process_lister is _default_list_processes:
            self.cmdline_loader = _default_load_cmdlines
        else:
            self.cmdline_loader = None

    def tick(self) -> dict[str, Any]:
        procs = list(self.process_lister())
        by_pid: dict[int, dict[str, Any]] = {}
        t3_pids: set[int] = set()
        for p in procs:
            pid = p.get("pid")
            if not is_strict_int(pid) or pid <= 0:
                continue
            by_pid[pid] = p
            if str(p.get("name") or "").strip().lower() == "t3.exe":
                t3_pids.add(pid)

        def _has_t3_ancestor(pid: int) -> bool:
            cur = pid
            seen: set[int] = set()
            while cur and cur not in seen:
                seen.add(cur)
                node = by_pid.get(cur)
                if node is None:
                    return False
                ppid = node.get("ppid")
                if not is_strict_int(ppid) or ppid <= 0:
                    return False
                if ppid in t3_pids:
                    return True
                cur = ppid
            return False

        raised: list[int] = []
        would_raise: list[int] = []
        lowered: list[int] = []
        would_lower: list[int] = []
        protected_skipped = 0

        for tp in sorted(t3_pids):
            cur_prio = self.priority_getter(tp)
            if cur_prio == ABOVE_NORMAL_PRIORITY_CLASS:
                continue
            if self.dry_run:
                would_raise.append(tp)
            elif self.priority_setter(tp, ABOVE_NORMAL_PRIORITY_CLASS):
                raised.append(tp)

        if self.cmdline_loader is not None:
            missing_cmd_pids = [
                pid
                for pid in sorted(by_pid)
                if not str(by_pid[pid].get("cmdline") or "").strip()
                and (
                    str(by_pid[pid].get("name") or "").strip().lower().startswith("python")
                    or (
                        str(by_pid[pid].get("name") or "").strip().lower() in self.worker_child_names
                        and _has_t3_ancestor(pid)
                    )
                )
            ]
            if missing_cmd_pids:
                loaded = self.cmdline_loader(missing_cmd_pids)
                for cpid, cmdline in loaded.items():
                    if cpid in by_pid and cmdline:
                        by_pid[cpid] = {**by_pid[cpid], "cmdline": str(cmdline)}

        for pid in sorted(by_pid):
            proc = by_pid[pid]
            name = str(proc.get("name") or "").strip().lower()
            if name not in self.worker_child_names:
                continue
            if _is_protected_process(proc, self.self_pid):
                protected_skipped += 1
                continue
            if not _has_t3_ancestor(pid):
                continue
            cur_prio = self.priority_getter(pid)
            if cur_prio in (BELOW_NORMAL_PRIORITY_CLASS, IDLE_PRIORITY_CLASS):
                continue
            if self.dry_run:
                would_lower.append(pid)
            elif self.priority_setter(pid, BELOW_NORMAL_PRIORITY_CLASS):
                lowered.append(pid)

        if raised or lowered:
            action = "adjusted"
        elif would_raise or would_lower:
            action = "would_adjust"
        else:
            action = "none"

        return {
            "t3_pids": sorted(t3_pids),
            "raised": raised,
            "lowered": lowered,
            "would_raise": would_raise,
            "would_lower": would_lower,
            "protected_skipped": protected_skipped,
            "action": action,
        }


class ShelfWatchdog:
    """Combined RAM/commit admission controller and connector health state writer."""

    def __init__(
        self,
        state_dir: Path,
        proxy_guard: ProxyGuard,
        mega_cook: bool = True,
        hysteresis_s: int = DEFAULT_HYSTERESIS_SECONDS,
        dry_run: bool = True,
        resource_reader: Callable[..., dict[str, Any]] = read_host_resources,
        extra_disk_paths: Sequence[Path | str] | None = None,
        browser_guard: BrowserGuard | None = None,
        disk_hysteresis_gb: float = DEFAULT_DISK_HYSTERESIS_GB,
        priority_guard: PriorityGuard | None = None,
    ) -> None:
        if not is_strict_int(hysteresis_s) or hysteresis_s < 0:
            raise ValueError("hysteresis_s must be a non-negative int")
        if isinstance(disk_hysteresis_gb, bool) or not isinstance(disk_hysteresis_gb, (int, float)):
            raise ValueError("disk_hysteresis_gb must be a finite non-negative number")
        if not math.isfinite(float(disk_hysteresis_gb)) or float(disk_hysteresis_gb) < 0.0:
            raise ValueError("disk_hysteresis_gb must be a finite non-negative number")
        if not isinstance(mega_cook, bool) or not isinstance(dry_run, bool):
            raise TypeError("mega_cook and dry_run must be bool")
        self.state_dir = state_dir.resolve()
        self.proxy_guard = proxy_guard
        self.browser_guard = browser_guard or BrowserGuard(auto_start=False, dry_run=True)
        self.priority_guard = priority_guard or PriorityGuard(dry_run=dry_run)
        self.mega_cook = mega_cook
        self.hysteresis_s = hysteresis_s
        self.disk_hysteresis_gb = float(disk_hysteresis_gb)
        self.dry_run = dry_run
        self.resource_reader = resource_reader
        self.extra_disk_paths = tuple(extra_disk_paths) if extra_disk_paths else None
        self.low_since: float | None = None
        self._disk_sub12_latched = False
        self._disk_sub16_latched = False

    def evaluate_once(self, now: float | None = None) -> dict[str, Any]:
        if now is not None:
            if isinstance(now, bool) or not isinstance(now, (int, float)):
                raise TypeError("now must be numeric")
            if not math.isfinite(float(now)):
                raise ValueError("now must be finite")
            ts = float(now)
        else:
            ts = time.time()
        if self.resource_reader is read_host_resources:
            res = read_host_resources(self.state_dir, extra_disk_paths=self.extra_disk_paths)
        else:
            res = self.resource_reader(self.state_dir)
        raw_ram = res["avail_ram_gb"]
        raw_disk = res["free_disk_gb"]
        raw_commit = res.get("avail_commit_gb")
        compute_subagent_cap(raw_ram, raw_disk, raw_commit, mega_cook=self.mega_cook)
        avail_ram = float(raw_ram)
        free_disk = float(raw_disk)
        avail_commit = float(raw_commit) if raw_commit is not None else None

        if free_disk < 12.0:
            self._disk_sub12_latched = True
            self._disk_sub16_latched = True
        else:
            if self._disk_sub12_latched and free_disk >= (12.0 + self.disk_hysteresis_gb):
                self._disk_sub12_latched = False
            if free_disk < 16.0:
                self._disk_sub16_latched = True
            elif self._disk_sub16_latched and free_disk >= (16.0 + self.disk_hysteresis_gb):
                self._disk_sub16_latched = False

        eff_disk = free_disk
        if self._disk_sub12_latched and eff_disk >= 12.0:
            eff_disk = 11.99
        elif self._disk_sub16_latched and eff_disk >= 16.0:
            eff_disk = 15.99

        band, cap = compute_subagent_cap(avail_ram, eff_disk, avail_commit, mega_cook=self.mega_cook)

        if band == "critical":
            if self.low_since is None:
                if eff_disk >= 8.0 and (avail_commit is None or avail_commit >= 6.0):
                    self.low_since = ts
                else:
                    self.low_since = ts - self.hysteresis_s
            if (ts - self.low_since) < self.hysteresis_s:
                band, cap = "tight", 0
            else:
                cap = 0
        else:
            self.low_since = None

        proxy_state = self.proxy_guard.tick(now=ts)
        browser_state = self.browser_guard.tick(now=ts)
        priority_state = self.priority_guard.tick()
        snapshot = {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts)),
            "dry_run": self.dry_run,
            "mega_cook": self.mega_cook,
            "pressure_band": band,
            "max_subagents_per_wave": cap,
            "new_spawns_allowed": cap > 0 and proxy_state["proxy_status"] == "ready",
            "avail_ram_gb": avail_ram,
            "avail_commit_gb": avail_commit,
            "free_disk_gb": free_disk,
            "extra_disks": res.get("extra_disks", {}),
            "browser_cdp_status": browser_state["browser_cdp_status"],
            "browser_cdp": browser_state,
            "priorities": priority_state,
            "connector": proxy_state,
        }

        if not self.dry_run:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            tmp = self.state_dir / "watchdog_status.json.tmp"
            target = self.state_dir / "watchdog_status.json"
            tmp.write_text(json.dumps(snapshot, indent=2) + "\n", encoding="utf-8")
            for _ in range(5):
                try:
                    os.replace(tmp, target)
                    break
                except PermissionError:
                    time.sleep(0.2)
        return snapshot


def acquire_pid_lock(lock_file: Path) -> bool:
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    if lock_file.is_file():
        raw = lock_file.read_text(encoding="utf-8", errors="replace").strip()
        if raw.isdigit():
            old_pid = int(raw)
            if old_pid != os.getpid() and process_alive(old_pid):
                return False
    lock_file.write_text(f"{os.getpid()}\n", encoding="utf-8")
    return True


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="shelf_watchdog.py",
        description="RAM/commit admission guard and gemproxy.py watchdog (dry-run by default).",
    )
    p.add_argument("--config", type=Path, default=None, help="Optional path to config.toml.")
    p.add_argument("--state-dir", type=Path, default=None, help="Directory for watchdog_status.json and PID lock.")
    p.add_argument("--extra-disk-paths", nargs="*", type=Path, default=None, help="Additional volume paths to monitor for free disk space.")
    p.add_argument("--port", type=int, default=None, help="gemproxy HTTP port (default from config or 48765).")
    p.add_argument("--proxy-dir", type=Path, default=None, help="Optional emulated-antigravity install folder.")
    p.add_argument("--browser-port", type=int, default=None, help="Warm browser CDP port (default from config or 9222).")
    p.add_argument("--browser-max-tabs", type=int, default=DEFAULT_BROWSER_MAX_TABS, help="Maximum warm browser page tabs before reaping oldest idle tabs.")
    p.add_argument("--browser-ctl", type=Path, default=None, help="Optional browser_ctl.py path.")
    p.add_argument("--browser-state", type=Path, default=None, help="Optional browser state.json path.")
    p.add_argument("--no-auto-start-browser", action="store_true", help="Monitor warm browser CDP without auto-starting browser_ctl.py.")
    p.add_argument("--interval", type=int, default=DEFAULT_INTERVAL_SECONDS, help="Poll interval seconds in --daemon mode.")
    p.add_argument("--daemon", action="store_true", help="Run continuous watchdog loop instead of single evaluation.")
    p.add_argument("--auto-restart-proxy", action="store_true", help="Restart hung/dead gemproxy after 300s down.")
    p.add_argument("--keep-awake", action="store_true", help="Hold Win32 ES_SYSTEM_REQUIRED while daemon runs.")
    p.add_argument("--apply", action="store_true", help="Persist watchdog_status.json and permit restarts (default is dry-run).")
    p.add_argument("--dry-run", action="store_true", help="Explicitly force dry-run mode.")
    p.add_argument("--cap-gb", type=float, default=None, help="Run trailing '-- <cmd>' inside a hard memory cap.")
    p.add_argument("--json", action="store_true", help="Emit JSON output.")
    p.add_argument("remainder", nargs=argparse.REMAINDER, help="Optional '-- <command>' when --cap-gb is set.")
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    dry_run = True if args.dry_run else (not args.apply)

    if args.cap_gb is not None:
        rem = list(args.remainder)
        if rem[:1] == ["--"]:
            rem = rem[1:]
        if not rem:
            sys.exit("--cap-gb requires '-- <command> [args...]'")
        return run_capped_command(rem, max_gb=args.cap_gb, dry_run=dry_run)

    if not is_strict_int(args.interval) or args.interval < 1:
        sys.exit("--interval must be a positive integer")

    cfg = load_config(args.config)
    state_dir = (args.state_dir or cfg.runtime_dir).resolve()
    proxy_port = args.port if args.port is not None else parse_port_from_url(cfg.gemproxy_url, DEFAULT_PROXY_PORT)
    browser_port = args.browser_port if args.browser_port is not None else cfg.browser_cdp_port
    extra_disks = args.extra_disk_paths if args.extra_disk_paths is not None else cfg.extra_disk_paths
    auto_start_browser = cfg.browser_enabled and (not args.no_auto_start_browser)

    guard = ProxyGuard(
        port=proxy_port,
        proxy_dir=args.proxy_dir or cfg.connector_install_dir,
        auto_restart=args.auto_restart_proxy,
        dry_run=dry_run,
    )
    browser_guard = BrowserGuard(
        port=browser_port,
        ctl_path=args.browser_ctl,
        state_path=args.browser_state,
        auto_start=auto_start_browser,
        dry_run=dry_run,
        max_tabs=args.browser_max_tabs,
    )
    wd = ShelfWatchdog(
        state_dir=state_dir,
        proxy_guard=guard,
        browser_guard=browser_guard,
        dry_run=dry_run,
        extra_disk_paths=extra_disks,
    )

    if not args.daemon:
        snap = wd.evaluate_once()
        if args.json:
            print(json.dumps(snap, indent=2))
        else:
            print(
                f"[watchdog] dry_run={snap['dry_run']} band={snap['pressure_band']} "
                f"max_subagents={snap['max_subagents_per_wave']} proxy={snap['connector']['proxy_status']} "
                f"browser_cdp={snap['browser_cdp_status']}"
            )
        return 0

    if not dry_run:
        lock_path = state_dir / "locks" / "shelf_watchdog.pid"
        if not acquire_pid_lock(lock_path):
            sys.exit("shelf_watchdog already running")
        if args.keep_awake:
            set_system_keep_awake(True)

    try:
        while True:
            snap = wd.evaluate_once()
            if args.json:
                print(json.dumps(snap), flush=True)
            if dry_run:
                return 0
            time.sleep(args.interval)
    finally:
        if not dry_run and args.keep_awake:
            set_system_keep_awake(False)


if __name__ == "__main__":
    sys.exit(main())
