#!/usr/bin/env python3
"""Auto-retire idle local T3 Code UI windows back to headless server mode."""

from __future__ import annotations

import argparse
import ctypes
from datetime import datetime, timezone
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import shlex
import subprocess
import sys
import time
from typing import Any, Callable, Iterable, Mapping, Sequence

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from control_plane.kit_config import load_config

DEFAULT_IDLE_LIMIT_SECONDS = 3600
POLL_SECONDS = 30
GRACEFUL_KILL_WAIT_SECONDS = 2.0
FORCE_KILL_WAIT_SECONDS = 1.0

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
STILL_ACTIVE = 259
ERROR_ACCESS_DENIED = 5

if hasattr(ctypes, "windll"):
    ctypes.windll.kernel32.GetTickCount64.restype = ctypes.c_uint64


def default_paths() -> tuple[Path, Path, Path]:
    cfg = load_config()
    return (
        cfg.t3_data_dir / "ui_window_state.json",
        cfg.t3_data_dir / "t3_ui_idle_retire.log",
        cfg.t3_data_dir / "t3-ui-window-profile",
    )


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


def setup_logging(log_path: Path | None = None) -> logging.Logger:
    logger = logging.getLogger("t3_ui_idle_retire")
    if logger.handlers:
        return logger
    eff_log = log_path or default_paths()[1]
    logger.setLevel(logging.INFO)
    eff_log.parent.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        eff_log,
        maxBytes=512 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(handler)
    return logger


def atomic_write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    payload = json.dumps(data, indent=2) + "\n"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise


def _parse_positive_seconds(raw: object) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, str) and not raw.strip():
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    if val <= 0:
        return None
    return val


def resolve_idle_limit_seconds(
    state: Mapping[str, object] | None,
    env: Mapping[str, str] | None = None,
) -> float:
    env_map = os.environ if env is None else env
    env_val = _parse_positive_seconds(env_map.get("T3_UI_IDLE_SECONDS"))
    if env_val is not None:
        return env_val
    if state is not None:
        state_val = _parse_positive_seconds(state.get("idle_retire_seconds"))
        if state_val is not None:
            return state_val
    return float(DEFAULT_IDLE_LIMIT_SECONDS)


def parse_iso_utc(raw: object) -> float | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def compute_effective_idle_seconds(
    os_idle_seconds: float,
    state: Mapping[str, object] | None,
    now: float | None = None,
) -> float:
    os_idle = max(0.0, float(os_idle_seconds))
    if not state:
        return os_idle
    opened_ts = parse_iso_utc(state.get("opened_at"))
    if opened_ts is None:
        return os_idle
    current = time.time() if now is None else float(now)
    since_opened = max(0.0, current - opened_ts)
    return min(os_idle, since_opened)


def get_idle_seconds() -> float:
    if not hasattr(ctypes, "windll"):
        return 0.0
    ctypes.windll.kernel32.GetTickCount64.restype = ctypes.c_uint64
    lii = LASTINPUTINFO()
    lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
        return 0.0
    tick = ctypes.windll.kernel32.GetTickCount64()
    elapsed_ms = (int(tick) & 0xFFFFFFFF) - int(lii.dwTime)
    if elapsed_ms < 0:
        elapsed_ms += 0x100000000
    return elapsed_ms / 1000.0


class _FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", ctypes.c_uint32), ("dwHighDateTime", ctypes.c_uint32)]


def get_process_identity(pid: int) -> dict[str, Any] | None:
    """Return {pid, exe_name, creation_time} for an accessible live process, or None."""
    if not isinstance(pid, int) or pid <= 0:
        return None
    if not hasattr(ctypes, "windll"):
        return None
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        exit_code = ctypes.c_ulong(0)
        if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)) and exit_code.value != STILL_ACTIVE:
            return None
        ct = _FILETIME()
        et = _FILETIME()
        kt = _FILETIME()
        ut = _FILETIME()
        creation_time: int | None = None
        if kernel32.GetProcessTimes(handle, ctypes.byref(ct), ctypes.byref(et), ctypes.byref(kt), ctypes.byref(ut)):
            creation_time = (int(ct.dwHighDateTime) << 32) | int(ct.dwLowDateTime)
        buf_len = ctypes.c_uint32(1024)
        buf = ctypes.create_unicode_buffer(1024)
        exe_name = ""
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(buf_len)):
            exe_name = Path(buf.value).name
        return {"pid": pid, "exe_name": exe_name, "creation_time": creation_time}
    finally:
        kernel32.CloseHandle(handle)


def is_pid_alive(pid: int) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    if not hasattr(ctypes, "windll"):
        return False
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        # If OpenProcess fails (including ERROR_ACCESS_DENIED on a reused SYSTEM PID),
        # this user-level daemon cannot own or terminate it — do not loop-retry.
        return False
    try:
        exit_code = ctypes.c_ulong(0)
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            return True
        return exit_code.value == STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def _normalize_win_path(value: str | Path) -> str:
    raw = str(value).strip().strip('"').strip("'")
    normalized = os.path.normpath(raw.replace("/", "\\"))
    return normalized.rstrip("\\").lower()


def extract_user_data_dir(cmdline: str) -> str | None:
    if not cmdline:
        return None
    try:
        tokens = shlex.split(cmdline, posix=False)
    except ValueError:
        tokens = cmdline.split()
    for idx, token in enumerate(tokens):
        clean = token.strip('"').strip("'")
        lower = clean.lower()
        if lower.startswith("--user-data-dir=") or lower.startswith("--profile="):
            val = clean.split("=", 1)[1].strip('"').strip("'")
            return val or None
        if lower in ("--user-data-dir", "-profile", "--profile") and idx + 1 < len(tokens):
            val = tokens[idx + 1].strip('"').strip("'")
            return val or None
    return None


def matches_profile_dir(
    cmdline: str,
    profile_dir: str | Path | None = None,
) -> bool:
    eff_profile = profile_dir if profile_dir is not None else default_paths()[2]
    extracted = extract_user_data_dir(cmdline)
    if not extracted:
        return False
    return _normalize_win_path(extracted) == _normalize_win_path(eff_profile)


def find_profile_edge_pids(
    profile_dir: str | Path | None = None,
    run_cmd: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> list[int]:
    eff_profile = profile_dir if profile_dir is not None else default_paths()[2]
    ps_cmd = (
        "Get-CimInstance Win32_Process -Filter \"Name='msedge.exe' OR Name='chrome.exe' OR Name='firefox.exe'\" "
        "| Select-Object ProcessId, CommandLine "
        "| ConvertTo-Json -Compress"
    )
    r = run_cmd(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_cmd],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=15,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if r.returncode != 0 or not (r.stdout or "").strip():
        return []
    try:
        parsed = json.loads(r.stdout)
    except json.JSONDecodeError:
        return []
    items = parsed if isinstance(parsed, list) else [parsed]
    matched: list[int] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        pid = item.get("ProcessId")
        cmdline = item.get("CommandLine") or ""
        if isinstance(pid, int) and pid > 0 and matches_profile_dir(cmdline, eff_profile):
            matched.append(pid)
    return sorted(set(matched))


def _taskkill(
    pid: int,
    force: bool = False,
    run_cmd: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> subprocess.CompletedProcess:
    cmd = ["taskkill", "/PID", str(pid), "/T"]
    if force:
        cmd.append("/F")
    return run_cmd(
        cmd,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=15,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _verify_tracked_entry(
    entry: Mapping[str, Any],
    pid_alive_fn: Callable[[int], bool],
    process_info_fn: Callable[[int], dict[str, Any] | None],
) -> bool:
    pid = entry.get("pid")
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    if not pid_alive_fn(pid):
        return False
    expected_exe = str(entry.get("exe_name") or "").strip().lower()
    expected_ct = entry.get("creation_time")
    if expected_exe or expected_ct is not None:
        actual = process_info_fn(pid)
        if actual is None:
            return False
        actual_exe = str(actual.get("exe_name") or "").strip().lower()
        if expected_exe and actual_exe != expected_exe:
            return False
        if expected_ct is not None and actual.get("creation_time") != expected_ct:
            return False
    return True


def _parse_tracked_entries(data: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw_procs = data.get("ui_processes")
    entries: list[dict[str, Any]] = []
    seen_pids: set[int] = set()
    if isinstance(raw_procs, list):
        for item in raw_procs:
            if not isinstance(item, dict):
                continue
            pid = item.get("pid")
            if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0 and pid not in seen_pids:
                seen_pids.add(pid)
                entries.append(
                    {
                        "pid": pid,
                        "exe_name": str(item.get("exe_name") or ""),
                        "creation_time": item.get("creation_time"),
                    }
                )
    for p in data.get("ui_pids", []):
        if isinstance(p, int) and not isinstance(p, bool) and p > 0 and p not in seen_pids:
            seen_pids.add(p)
            entries.append({"pid": p, "exe_name": "", "creation_time": None})
    return entries


def _collect_alive_pids(
    tracked_entries: Iterable[Mapping[str, Any]],
    profile_dir: str | Path,
    pid_alive_fn: Callable[[int], bool],
    edge_finder_fn: Callable[[str | Path], list[int]],
    process_info_fn: Callable[[int], dict[str, Any] | None] = get_process_identity,
) -> list[int]:
    alive = {
        int(entry["pid"])
        for entry in tracked_entries
        if _verify_tracked_entry(entry, pid_alive_fn, process_info_fn)
    }
    for ep in edge_finder_fn(profile_dir):
        if isinstance(ep, int) and ep > 0 and pid_alive_fn(ep):
            alive.add(ep)
    return sorted(alive)


def close_ui_pids(
    state_path: Path | None = None,
    run_cmd: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    pid_alive_fn: Callable[[int], bool] = is_pid_alive,
    edge_finder_fn: Callable[[str | Path], list[int]] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    graceful_wait: float = GRACEFUL_KILL_WAIT_SECONDS,
    force_wait: float = FORCE_KILL_WAIT_SECONDS,
    logger: logging.Logger | None = None,
    dry_run: bool = False,
    process_info_fn: Callable[[int], dict[str, Any] | None] = get_process_identity,
) -> list[int]:
    eff_state, _, default_profile = default_paths()
    target_state = state_path or eff_state
    closed: list[int] = []
    if not target_state.exists():
        return closed
    try:
        data = json.loads(target_state.read_text(encoding="utf-8"))
    except Exception:
        if logger:
            logger.exception("Failed to read UI state file %s", target_state)
        return closed

    tracked_entries = _parse_tracked_entries(data)
    entries_by_pid = {int(e["pid"]): e for e in tracked_entries}
    profile_dir = data.get("profile_dir") or str(default_profile)
    finder = edge_finder_fn or (lambda pdir: find_profile_edge_pids(pdir, run_cmd=run_cmd))

    targets = _collect_alive_pids(tracked_entries, profile_dir, pid_alive_fn, finder, process_info_fn)
    if dry_run:
        return targets

    attempted: set[int] = set()
    if targets:
        for pid in targets:
            attempted.add(pid)
            r = _taskkill(pid, force=False, run_cmd=run_cmd)
            if logger:
                logger.info("Graceful taskkill PID=%s rc=%s", pid, r.returncode)
        if graceful_wait > 0:
            sleep_fn(graceful_wait)

        target_entries = [entries_by_pid.get(p, {"pid": p, "exe_name": "", "creation_time": None}) for p in targets]
        survivors = _collect_alive_pids(target_entries, profile_dir, pid_alive_fn, finder, process_info_fn)
        if survivors:
            for pid in survivors:
                attempted.add(pid)
                r = _taskkill(pid, force=True, run_cmd=run_cmd)
                if logger:
                    logger.warning("Forced taskkill /F PID=%s rc=%s", pid, r.returncode)
            if force_wait > 0:
                sleep_fn(force_wait)

    all_entries = [entries_by_pid.get(p, {"pid": p, "exe_name": "", "creation_time": None}) for p in (attempted | set(entries_by_pid))]
    remaining = _collect_alive_pids(all_entries, profile_dir, pid_alive_fn, finder, process_info_fn)
    closed = sorted(attempted - set(remaining))

    if not remaining:
        data["retired_headless_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        data["ui_pids"] = []
        if "ui_processes" in data:
            data["ui_processes"] = []
        atomic_write_json(target_state, data)
        if logger:
            logger.info("Retired UI to headless mode (closed=%s)", closed)
    else:
        data["ui_pids"] = remaining
        if "ui_processes" in data:
            data["ui_processes"] = [entries_by_pid[p] for p in remaining if p in entries_by_pid]
        atomic_write_json(target_state, data)
        if logger:
            logger.warning(
                "UI processes still alive after retire attempt; retaining for retry: %s",
                remaining,
            )
    return closed


def run_once(
    state_path: Path | None = None,
    env: Mapping[str, str] | None = None,
    idle_fn: Callable[[], float] = get_idle_seconds,
    now_fn: Callable[[], float] = time.time,
    close_fn: Callable[..., list[int]] = close_ui_pids,
    logger: logging.Logger | None = None,
    dry_run: bool = False,
) -> bool:
    target_state = state_path or default_paths()[0]
    if not target_state.exists():
        return False
    try:
        st = json.loads(target_state.read_text(encoding="utf-8"))
    except Exception:
        if logger:
            logger.exception("Invalid JSON in %s", target_state)
        return False
    if not st.get("ui_pids") and not st.get("ui_processes"):
        return False
    limit = resolve_idle_limit_seconds(st, env=env)
    os_idle = idle_fn()
    effective_idle = compute_effective_idle_seconds(os_idle, st, now=now_fn())
    if effective_idle >= limit:
        if logger:
            logger.info(
                "Idle threshold reached (effective=%.1fs os=%.1fs limit=%.1fs dry_run=%s); retiring UI",
                effective_idle,
                os_idle,
                limit,
                dry_run,
            )
        if dry_run:
            return True
        close_fn(state_path=target_state, logger=logger)
        return True
    return False


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Retire idle local T3 Code UI windows back to headless mode.")
    parser.add_argument("--config", type=Path, default=None, help="Optional path to config.toml.")
    parser.add_argument("--state-path", type=Path, default=None, help="Override ui_window_state.json path.")
    parser.add_argument("--poll-seconds", type=int, default=POLL_SECONDS, help="Daemon poll interval in seconds.")
    parser.add_argument("--daemon", action="store_true", help="Run continuously instead of a single check.")
    parser.add_argument("--apply", action="store_true", help="Close idle UI processes (default is dry-run).")
    parser.add_argument("--dry-run", action="store_true", help="Evaluate idle threshold without killing processes.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    dry_run = True if args.dry_run else (not args.apply)
    cfg = load_config(args.config)
    state_path = args.state_path or (cfg.t3_data_dir / "ui_window_state.json")
    log_path = cfg.t3_data_dir / "t3_ui_idle_retire.log"

    if not args.daemon:
        retired = run_once(state_path=state_path, dry_run=dry_run)
        mode = "DRY-RUN" if dry_run else "APPLIED"
        print(f"[t3_ui_idle_retire:{mode}] retired={retired}")
        return 0

    logger = setup_logging(log_path)
    logger.info("t3_ui_idle_retire daemon started (poll=%ss dry_run=%s)", args.poll_seconds, dry_run)
    while True:
        try:
            run_once(state_path=state_path, logger=logger, dry_run=dry_run)
        except Exception:
            logger.exception("Unhandled error in idle retire poll loop")
        if dry_run:
            return 0
        time.sleep(max(1, int(args.poll_seconds)))


if __name__ == "__main__":
    raise SystemExit(main())
