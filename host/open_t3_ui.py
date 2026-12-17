#!/usr/bin/env python3
"""Launch a local T3 Code UI window backed by the headless T3 server.

Records the launched UI PID and profile directory in ``ui_window_state.json``
so ``t3_ui_idle_retire.py`` can close the UI after an idle timeout while
leaving the headless server running.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Sequence

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from control_plane.kit_config import KitConfig, load_config

DEFAULT_IDLE_RETIRE_SECONDS = 3600
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


class _FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", ctypes.c_uint32), ("dwHighDateTime", ctypes.c_uint32)]


def query_process_identity(pid: int, fallback_exe: Path | None = None) -> dict[str, Any]:
    """Return {pid, exe_name, creation_time} for a live process on Windows."""
    exe_name = fallback_exe.name if fallback_exe is not None else ""
    creation_time: int | None = None
    if isinstance(pid, int) and pid > 0 and hasattr(ctypes, "windll"):
        k32 = ctypes.windll.kernel32
        handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if handle:
            try:
                ct = _FILETIME()
                et = _FILETIME()
                kt = _FILETIME()
                ut = _FILETIME()
                if k32.GetProcessTimes(handle, ctypes.byref(ct), ctypes.byref(et), ctypes.byref(kt), ctypes.byref(ut)):
                    creation_time = (int(ct.dwHighDateTime) << 32) | int(ct.dwLowDateTime)
                buf_len = ctypes.c_uint32(1024)
                buf = ctypes.create_unicode_buffer(1024)
                if k32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(buf_len)):
                    exe_name = Path(buf.value).name
            finally:
                k32.CloseHandle(handle)
    return {"pid": int(pid), "exe_name": exe_name, "creation_time": creation_time}


def atomic_write_json(path: Path, data: dict[str, Any]) -> None:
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


def build_candidates(
    profile_dir: Path,
    server_url: str = "http://127.0.0.1:3773",
    local_app_data: Path | None = None,
    program_files: Path | None = None,
    program_files_x86: Path | None = None,
) -> list[tuple[str, Path, list[str]]]:
    local_app = local_app_data or Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
    pf = program_files or Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    pf86 = program_files_x86 or Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
    url = server_url.rstrip("/")
    return [
        ("t3_app", local_app / "Programs" / "T3 Code (Beta)" / "T3 Code (Beta).exe", []),
        ("t3_app", local_app / "Programs" / "t3-code" / "T3 Code.exe", []),
        (
            "edge_app",
            pf86 / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            [f"--user-data-dir={profile_dir}", f"--app={url}"],
        ),
        (
            "chrome_app",
            pf / "Google" / "Chrome" / "Application" / "chrome.exe",
            [f"--user-data-dir={profile_dir}", f"--app={url}"],
        ),
        (
            "firefox",
            pf / "Mozilla Firefox" / "firefox.exe",
            ["-profile", str(profile_dir), "-new-window", url],
        ),
    ]


def open_ui(
    cfg: KitConfig | None = None,
    state_path: Path | None = None,
    profile_dir: Path | None = None,
    idle_retire_seconds: int = DEFAULT_IDLE_RETIRE_SECONDS,
    dry_run: bool = False,
) -> dict[str, Any] | None:
    eff_cfg = cfg or load_config()
    eff_state = state_path or (eff_cfg.t3_data_dir / "ui_window_state.json")
    eff_profile = profile_dir or (eff_cfg.t3_data_dir / "t3-ui-window-profile")
    candidates = build_candidates(eff_profile, server_url=eff_cfg.t3_server_url)
    for kind, exe, args in candidates:
        if exe.exists():
            if dry_run:
                return {
                    "dry_run": True,
                    "kind": kind,
                    "exe": str(exe),
                    "args": args,
                    "profile_dir": str(eff_profile),
                    "headless_server_task": eff_cfg.t3_server_task_name,
                    "headless_port": eff_cfg.t3_server_port,
                    "idle_retire_seconds": int(idle_retire_seconds),
                }
            eff_profile.mkdir(parents=True, exist_ok=True)
            proc = subprocess.Popen([str(exe), *args], stdin=subprocess.DEVNULL)
            proc_ident = query_process_identity(proc.pid, fallback_exe=exe)
            state: dict[str, Any] = {
                "kind": kind,
                "exe": str(exe),
                "profile_dir": str(eff_profile),
                "ui_pids": [proc.pid],
                "ui_processes": [proc_ident],
                "opened_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "headless_server_task": eff_cfg.t3_server_task_name,
                "headless_port": eff_cfg.t3_server_port,
                "idle_retire_seconds": int(idle_retire_seconds),
            }
            atomic_write_json(eff_state, state)
            return state
    return None


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Open a T3 Code UI window connected to the headless server.")
    parser.add_argument("--config", type=Path, default=None, help="Optional path to config.toml.")
    parser.add_argument("--state-path", type=Path, default=None, help="Override ui_window_state.json path.")
    parser.add_argument("--profile-dir", type=Path, default=None, help="Override browser app profile directory.")
    parser.add_argument(
        "--idle-retire-seconds",
        type=int,
        default=DEFAULT_IDLE_RETIRE_SECONDS,
        help="Idle timeout before t3_ui_idle_retire closes the window.",
    )
    parser.add_argument("--apply", action="store_true", help="Launch the UI window (default is dry-run).")
    parser.add_argument("--dry-run", action="store_true", help="Preview candidate launch without starting a process.")
    parser.add_argument("--json", action="store_true", help="Print JSON output.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    dry_run = True if args.dry_run else (not args.apply)
    cfg = load_config(args.config)
    result = open_ui(
        cfg=cfg,
        state_path=args.state_path,
        profile_dir=args.profile_dir,
        idle_retire_seconds=args.idle_retire_seconds,
        dry_run=dry_run,
    )
    if args.json:
        print(json.dumps(result or {"found": False, "dry_run": dry_run}, indent=2))
    elif result is None:
        print("[open_t3_ui] No supported T3 app or browser binary found.")
        return 1
    else:
        mode = "DRY-RUN" if dry_run else "OPENED"
        print(f"[open_t3_ui:{mode}] kind={result['kind']} exe={result['exe']}")
    return 0 if result is not None else 1


if __name__ == "__main__":
    raise SystemExit(main())
