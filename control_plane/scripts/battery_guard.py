#!/usr/bin/env python3
"""Battery guard for always-on-t3-kit laptop hosts.

Monitors combined Windows battery state via GetSystemPowerStatus and triggers
a safe wind-down message to the configured T3 alert thread via `t3 thread send`
when unplugged and battery percentage is <= threshold.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Sequence

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from control_plane.kit_config import KitConfig, load_config  # noqa: E402

DEFAULT_THRESHOLD_PCT = 5
RESET_THRESHOLD_PCT = 10
_THREAD_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_CMD_META_RE = re.compile(r'[&|<>%"\r\n^!]')


class SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_ubyte),
        ("BatteryFlag", ctypes.c_ubyte),
        ("BatteryLifePercent", ctypes.c_ubyte),
        ("SystemStatusFlag", ctypes.c_ubyte),
        ("BatteryLifeTime", ctypes.c_ulong),
        ("BatteryFullLifeTime", ctypes.c_ulong),
    ]


def read_battery_status() -> dict[str, int | bool | None]:
    if os.name != "nt":
        return {
            "ac_line": 1,
            "on_battery": False,
            "percent": None,
            "battery_flag": 255,
            "life_seconds": None,
        }
    status = SYSTEM_POWER_STATUS()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
        raise OSError("GetSystemPowerStatus failed")
    ac_line = int(status.ACLineStatus)
    percent = int(status.BatteryLifePercent)
    life_sec = int(status.BatteryLifeTime)
    return {
        "ac_line": ac_line,
        "on_battery": ac_line == 0,
        "percent": None if percent == 255 else percent,
        "battery_flag": int(status.BatteryFlag),
        "life_seconds": None if life_sec == 0xFFFFFFFF else life_sec,
    }


def load_state(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {"triggered": False}


def save_state(state: dict[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def append_log(message: str, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with path.open("a", encoding="utf-8") as fh:
        fh.write(f"{ts} {message}\n")


def build_wind_down_message(
    percent: int,
    life_seconds: int | None,
    *,
    host_name: str,
    operator_name: str,
) -> str:
    est = f" (~{max(1, life_seconds // 60)} min remaining)" if life_seconds else ""
    return (
        f"[BATTERY GUARD ALERT] {host_name} battery is critically low at {percent} percent"
        f"{est} and unplugged. Wind down everything safely right now before power loss: "
        "1) Tell any active worker threads to save/checkpoint their work and pause cleanly. "
        "2) Flush state and stop non-essential background tasks. "
        f"3) Send {operator_name} a short notification with what was saved and initiate a clean "
        "shutdown (`shutdown /s /t 15`) once safe so nothing corrupts on hard power loss."
    )


def _resolve_t3_cmd() -> str:
    for name in ("t3.exe", "t3.cmd", "t3"):
        found = shutil.which(name)
        if found:
            return found
    cand = Path.home() / ".t3" / "bin" / ("t3.cmd" if os.name == "nt" else "t3")
    return str(cand)


def _validate_cmd_args(*values: str) -> None:
    for val in values:
        if _CMD_META_RE.search(val):
            raise ValueError(f"Unsafe cmd.exe metacharacter in argument: {val!r}")


def _format_cmd_s_c(bat_path: str, args: Sequence[str]) -> str:
    comspec = os.environ.get("ComSpec", "cmd.exe")
    _validate_cmd_args(comspec, bat_path, *args)
    quoted = " ".join(f'"{tok}"' for tok in (bat_path, *args))
    return f'"{comspec}" /d /s /c "{quoted}"'


def send_t3_wind_down(message: str, thread_id: str) -> tuple[int, str]:
    tid = (thread_id or "").strip()
    if not _THREAD_ID_RE.fullmatch(tid):
        raise ValueError(f"Invalid T3 thread_id: {thread_id!r}")
    t3_bin = _resolve_t3_cmd()
    cmd: str | list[str]
    if os.name == "nt" and t3_bin.lower().endswith((".cmd", ".bat")):
        cmd = _format_cmd_s_c(t3_bin, ["thread", "send", tid, message])
    else:
        cmd = [t3_bin, "thread", "send", tid, message]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=45,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    output = (proc.stdout or "") + (proc.stderr or "")
    return proc.returncode, output.strip()


def send_phone_alert(percent: int, *, cfg: KitConfig) -> None:
    if not cfg.ntfy_url:
        return
    try:
        from control_plane import fleet_ctl

        fleet_ctl.send_notify(
            title=f"{cfg.host_name} battery {percent}%",
            message=f"Battery hit {percent}% unplugged on {cfg.host_name}. Triggered safe wind-down.",
            priority="urgent",
            ntfy_url=cfg.ntfy_url,
            cfg=cfg,
        )
    except Exception:
        pass


def evaluate_once(
    threshold: int = DEFAULT_THRESHOLD_PCT,
    dry_run: bool = False,
    sim_percent: int | None = None,
    sim_ac: int | None = None,
    state_path: Path | None = None,
    log_path: Path | None = None,
    thread_id: str | None = None,
    *,
    cfg: KitConfig | None = None,
    power_reader: Callable[[], dict[str, int | bool | None]] = read_battery_status,
    wind_down_sender: Callable[[str, str], tuple[int, str]] = send_t3_wind_down,
    phone_alerter: Callable[[int], None] | None = None,
) -> dict[str, Any]:
    c = cfg or load_config()
    st_path = state_path or (c.runtime_dir / "battery_guard_state.json")
    lg_path = log_path or (c.runtime_dir / "battery_guard.log")
    target_thread = (thread_id if thread_id is not None else c.alert_thread_id).strip()

    power = dict(power_reader())
    if sim_percent is not None:
        power["percent"] = sim_percent
    if sim_ac is not None:
        power["ac_line"] = sim_ac
        power["on_battery"] = sim_ac == 0

    state = load_state(st_path)
    triggered = bool(state.get("triggered", False))
    percent = power["percent"]
    on_battery = bool(power["on_battery"])
    action = "noop"
    send_rc: int | None = None
    send_output = ""

    if percent is None:
        action = "unknown_battery"
    elif not on_battery or int(percent) >= RESET_THRESHOLD_PCT:
        if triggered:
            action = "reset_armed"
            if not dry_run:
                save_state(
                    {
                        "triggered": False,
                        "reset_at": datetime.now(timezone.utc).isoformat(),
                        "percent": percent,
                        "ac_line": power["ac_line"],
                    },
                    st_path,
                )
                append_log(f"RESET armed=true percent={percent}% ac_line={power['ac_line']}", lg_path)
    elif on_battery and int(percent) <= threshold:
        if triggered:
            action = "already_triggered"
        else:
            action = "would_trigger" if dry_run else "triggered"
            msg = build_wind_down_message(
                int(percent),
                power.get("life_seconds") if isinstance(power.get("life_seconds"), int) else None,
                host_name=c.host_name,
                operator_name=c.operator_name,
            )
            if not dry_run:
                if not target_thread:
                    action = "alert_thread_not_configured"
                    append_log(f"WARN battery={percent}% but alert_thread_id not configured", lg_path)
                else:
                    send_rc, send_output = wind_down_sender(msg, target_thread)
                    if phone_alerter is not None:
                        phone_alerter(int(percent))
                    else:
                        send_phone_alert(int(percent), cfg=c)
                    if send_rc == 0:
                        save_state(
                            {
                                "triggered": True,
                                "triggered_at": datetime.now(timezone.utc).isoformat(),
                                "percent": percent,
                                "ac_line": power["ac_line"],
                            },
                            st_path,
                        )
                        append_log(f"TRIGGERED wind-down sent percent={percent}% rc=0", lg_path)
                    else:
                        action = "send_failed"
                        append_log(
                            f"ERROR wind-down send failed percent={percent}% rc={send_rc} out={send_output[:200]}",
                            lg_path,
                        )

    return {
        "ok": action not in ("send_failed", "alert_thread_not_configured"),
        "action": action,
        "threshold": threshold,
        "power": power,
        "previously_triggered": triggered,
        "send_rc": send_rc,
        "send_output": send_output[:300] if send_output else "",
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Trigger safe T3 wind-down on critical battery.")
    parser.add_argument("--config", default=None, help="Optional path to config.toml")
    parser.add_argument("--threshold", type=int, default=DEFAULT_THRESHOLD_PCT)
    parser.add_argument("--thread-id", default=None, help="Override alert_thread_id from config.toml")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--simulate-percent", type=int, default=None)
    parser.add_argument("--simulate-ac", type=int, choices=[0, 1], default=None)
    parser.add_argument("--loop-seconds", type=int, default=0, help="Poll every N seconds instead of exiting after one check.")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    cfg = load_config(args.config)

    if args.loop_seconds > 0:
        while True:
            try:
                res = evaluate_once(
                    threshold=args.threshold,
                    dry_run=args.dry_run,
                    sim_percent=args.simulate_percent,
                    sim_ac=args.simulate_ac,
                    thread_id=args.thread_id,
                    cfg=cfg,
                )
            except Exception as exc:
                res = {"ok": False, "action": "error", "error": str(exc)}
            if args.json:
                print(json.dumps(res), flush=True)
            time.sleep(args.loop_seconds)

    res = evaluate_once(
        threshold=args.threshold,
        dry_run=args.dry_run,
        sim_percent=args.simulate_percent,
        sim_ac=args.simulate_ac,
        thread_id=args.thread_id,
        cfg=cfg,
    )
    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print(f"action={res['action']} percent={res['power']['percent']}% on_battery={res['power']['on_battery']}")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
