#!/usr/bin/env python3
"""Tailscale, Wi-Fi, power, and T3/gemproxy health guard.

Stdlib-only guard designed to run as a Windows Scheduled Task under SYSTEM
(AtStartup + every 2 minutes) or interactively via CLI.
Defaults to --check-only (non-destructive) unless --heal is passed.
"""

from __future__ import annotations

import argparse
import ctypes
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import time
from typing import Any, Callable, Sequence
import urllib.error
import urllib.request

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from control_plane.kit_config import KitConfig, load_config

DEFAULT_TAILSCALE_PATHS = (
    r"C:\Program Files\Tailscale\tailscale.exe",
    r"C:\Program Files (x86)\Tailscale\tailscale.exe",
)
DEFAULT_WIFI_ADAPTER = "Wi-Fi"
DEFAULT_T3_TASK = "AlwaysOnT3-Server"
DEFAULT_T3_PORT = 3773
DEFAULT_GEMPROXY_URL = "http://127.0.0.1:48765/health"

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001

STUCK_STARTING_THRESHOLD_S = 60.0
GATEWAY_BOUNCE_THRESHOLD_S = 90.0

COOLDOWNS_S: dict[str, float] = {
    "tailscale_up": 180.0,
    "restart_tailscale_service": 300.0,
    "bounce_wifi": 300.0,
    "start_t3_server": 120.0,
}


@dataclass
class CmdResult:
    returncode: int
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False


CommandRunner = Callable[[Sequence[str], float], CmdResult]
TcpProbe = Callable[[str, int, float], bool]
HttpProbe = Callable[[str, float], tuple[bool, int, dict[str, Any] | None, str]]
PowerProbe = Callable[[], dict[str, Any]]


def _utc_iso(ts: float | None = None) -> str:
    now = time.time() if ts is None else ts
    return datetime.fromtimestamp(now, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def resolve_tailscale_exe() -> str:
    found = shutil.which("tailscale")
    if found:
        return found
    for candidate in DEFAULT_TAILSCALE_PATHS:
        if os.path.exists(candidate):
            return candidate
    return "tailscale"


def default_run_cmd(args: Sequence[str], timeout: float = 15.0) -> CmdResult:
    try:
        proc = subprocess.run(
            list(args),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=CREATE_NO_WINDOW,
        )
        return CmdResult(proc.returncode, proc.stdout or "", proc.stderr or "", False)
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout.decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        err = exc.stderr.decode("utf-8", "replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        return CmdResult(124, out, err or "timeout", True)
    except FileNotFoundError as exc:
        return CmdResult(127, "", str(exc), False)
    except OSError as exc:
        return CmdResult(1, "", str(exc), False)


def default_tcp_probe(host: str, port: int, timeout: float = 2.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def default_http_probe(url: str, timeout: float = 3.0) -> tuple[bool, int, dict[str, Any] | None, str]:
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            code = int(getattr(resp, "status", 200))
            raw = resp.read().decode("utf-8", "replace")
            try:
                parsed = json.loads(raw)
                if not isinstance(parsed, dict):
                    parsed = None
            except json.JSONDecodeError:
                parsed = None
            return (200 <= code < 300, code, parsed, "")
    except urllib.error.HTTPError as exc:
        return (False, int(exc.code), None, str(exc))
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        return (False, 0, None, str(exc))


def default_power_probe() -> dict[str, Any]:
    result: dict[str, Any] = {
        "ac_online": None,
        "battery_percent": None,
        "keep_awake_ok": False,
    }
    if os.name != "nt":
        return result

    class _SystemPowerStatus(ctypes.Structure):
        _fields_ = [
            ("ACLineStatus", ctypes.c_ubyte),
            ("BatteryFlag", ctypes.c_ubyte),
            ("BatteryLifePercent", ctypes.c_ubyte),
            ("SystemStatusFlag", ctypes.c_ubyte),
            ("BatteryLifeTime", ctypes.c_ulong),
            ("BatteryFullLifeTime", ctypes.c_ulong),
        ]

    sps = _SystemPowerStatus()
    try:
        if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(sps)):
            result["ac_online"] = None if sps.ACLineStatus == 255 else (sps.ACLineStatus == 1)
            result["battery_percent"] = None if sps.BatteryLifePercent == 255 else int(sps.BatteryLifePercent)
    except (AttributeError, OSError):
        pass

    try:
        prev = ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint(ES_CONTINUOUS | ES_SYSTEM_REQUIRED))
        result["keep_awake_ok"] = bool(prev)
    except (AttributeError, OSError):
        result["keep_awake_ok"] = False
    return result


def parse_sc_state(stdout: str) -> str:
    match = re.search(r"STATE\s*:\s*\d+\s+([A-Z_]+)", stdout or "")
    return match.group(1) if match else "UNKNOWN"


def parse_default_gateway(route_output: str) -> str | None:
    for line in (route_output or "").splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[0] == "0.0.0.0" and parts[1] == "0.0.0.0":
            gw = parts[2]
            if re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", gw) and gw != "0.0.0.0":
                return gw
    return None


def parse_wlan_state(wlan_output: str) -> dict[str, Any]:
    info: dict[str, Any] = {"state": "unknown", "ssid": None, "signal": None}
    for line in (wlan_output or "").splitlines():
        if ":" not in line:
            continue
        key, val = line.split(":", 1)
        k = key.strip().lower()
        v = val.strip()
        if k == "state":
            info["state"] = v.lower()
        elif k == "ssid" and info["ssid"] is None:
            info["ssid"] = v
        elif k == "signal":
            info["signal"] = v
    return info


def parse_powercfg_system_requests(output: str) -> list[str]:
    in_system = False
    holders: list[str] = []
    for raw in (output or "").splitlines():
        line = raw.strip()
        if line.endswith(":") and line[:-1].isupper():
            in_system = line == "SYSTEM:"
            continue
        if in_system and line and line.lower() != "none.":
            if line.startswith("["):
                holders.append(line)
    return holders


_UNSAFE_ADAPTER_CHARS = frozenset(';|&$`"<>')


def validate_wifi_adapter(name: str) -> str:
    """Validate a Windows network adapter name against control/shell metacharacters."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("wifi_adapter must be a non-empty string")
    for ch in name:
        if ord(ch) < 32 or ord(ch) == 127 or ch in _UNSAFE_ADAPTER_CHARS:
            raise ValueError(f"wifi_adapter contains disallowed character: {ch!r}")
    return name.strip()


def _default_state_path(cfg: KitConfig | None = None) -> Path:
    eff = cfg or load_config()
    return eff.runtime_dir / "tailscale_guard.json"


@dataclass
class GuardConfig:
    state_path: Path = field(default_factory=_default_state_path)
    wifi_adapter: str = DEFAULT_WIFI_ADAPTER
    t3_task: str = DEFAULT_T3_TASK
    t3_port: int = DEFAULT_T3_PORT
    gemproxy_url: str = DEFAULT_GEMPROXY_URL
    stuck_starting_threshold_s: float = STUCK_STARTING_THRESHOLD_S
    gateway_bounce_threshold_s: float = GATEWAY_BOUNCE_THRESHOLD_S
    cooldowns_s: dict[str, float] = field(default_factory=lambda: dict(COOLDOWNS_S))

    def __post_init__(self) -> None:
        self.wifi_adapter = validate_wifi_adapter(self.wifi_adapter)

    @classmethod
    def from_kit_config(cls, cfg: KitConfig | None = None) -> GuardConfig:
        eff = cfg or load_config()
        gp_base = eff.gemproxy_url.rstrip("/")
        gp_health = gp_base if gp_base.endswith("/health") else f"{gp_base}/health"
        return cls(
            state_path=eff.runtime_dir / "tailscale_guard.json",
            t3_task=eff.t3_server_task_name,
            t3_port=eff.t3_server_port,
            gemproxy_url=gp_health,
        )


class TailscaleHealthGuard:
    def __init__(
        self,
        config: GuardConfig | None = None,
        run_cmd: CommandRunner = default_run_cmd,
        tcp_probe: TcpProbe = default_tcp_probe,
        http_probe: HttpProbe = default_http_probe,
        power_probe: PowerProbe = default_power_probe,
        now_fn: Callable[[], float] = time.time,
        tailscale_exe: str | None = None,
    ) -> None:
        self.config = config or GuardConfig.from_kit_config()
        self.run_cmd = run_cmd
        self.tcp_probe = tcp_probe
        self.http_probe = http_probe
        self.power_probe = power_probe
        self.now_fn = now_fn
        self.tailscale_exe = tailscale_exe or resolve_tailscale_exe()

    def load_state(self) -> dict[str, Any]:
        try:
            raw = self.config.state_path.read_text(encoding="utf-8")
            data = json.loads(raw)
            if isinstance(data, dict):
                return data
        except (OSError, json.JSONDecodeError):
            pass
        return {}

    def save_state(self, state: dict[str, Any]) -> None:
        self.config.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.config.state_path.parent / f"{self.config.state_path.name}.{os.getpid()}.tmp"
        tmp.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(tmp, self.config.state_path)

    def check_tailscale(self, prev_trackers: dict[str, Any], now: float) -> tuple[dict[str, Any], float | None]:
        sc_res = self.run_cmd(["sc.exe", "query", "Tailscale"], 10.0)
        svc_state = parse_sc_state(sc_res.stdout) if sc_res.returncode == 0 else "ERROR"
        service_running = svc_state == "RUNNING"

        ts_res = self.run_cmd([self.tailscale_exe, "status", "--json"], 10.0)
        backend_state = "Unknown"
        self_online = False
        relay = ""
        peers_total = 0
        peers_online = 0
        health_warnings: list[str] = []
        status_error = ""

        if ts_res.returncode == 0 and ts_res.stdout.strip():
            try:
                payload = json.loads(ts_res.stdout)
                backend_state = str(payload.get("BackendState") or "Unknown")
                self_node = payload.get("Self") or {}
                self_online = bool(self_node.get("Online", False))
                relay = str(self_node.get("Relay") or "")
                peers = payload.get("Peer") or {}
                if isinstance(peers, dict):
                    peers_total = len(peers)
                    peers_online = sum(1 for p in peers.values() if isinstance(p, dict) and p.get("Online"))
                raw_health = payload.get("Health") or []
                if isinstance(raw_health, list):
                    health_warnings = [str(item) for item in raw_health if item]
            except json.JSONDecodeError as exc:
                status_error = f"json_parse_error: {exc}"
        else:
            status_error = (ts_res.stderr or ts_res.stdout or f"rc={ts_res.returncode}").strip()[:200]

        is_starting = backend_state == "Starting" or svc_state == "START_PENDING"
        starting_since: float | None = None
        starting_duration_s = 0.0
        if is_starting:
            prev_s = prev_trackers.get("starting_since")
            starting_since = float(prev_s) if isinstance(prev_s, (int, float)) else now
            starting_duration_s = max(0.0, now - starting_since)
        stuck_starting = is_starting and starting_duration_s >= self.config.stuck_starting_threshold_s

        derp_or_peer_ok = bool(relay) or peers_online > 0
        ok = service_running and backend_state == "Running" and self_online and derp_or_peer_ok and not stuck_starting

        return (
            {
                "ok": ok,
                "service_state": svc_state,
                "backend_state": backend_state,
                "self_online": self_online,
                "relay": relay,
                "peers_total": peers_total,
                "peers_online": peers_online,
                "derp_or_peer_ok": derp_or_peer_ok,
                "stuck_starting": stuck_starting,
                "starting_duration_s": round(starting_duration_s, 1),
                "health_warnings": health_warnings,
                "error": status_error,
            },
            starting_since,
        )

    def check_network(self, prev_trackers: dict[str, Any], now: float) -> tuple[dict[str, Any], float | None]:
        wlan_res = self.run_cmd(["netsh", "wlan", "show", "interfaces"], 8.0)
        wlan = parse_wlan_state(wlan_res.stdout) if wlan_res.returncode == 0 else {"state": "error", "ssid": None, "signal": None}

        route_res = self.run_cmd(["route", "print", "0.0.0.0"], 8.0)
        gateway = parse_default_gateway(route_res.stdout) if route_res.returncode == 0 else None

        gateway_reachable = False
        if gateway:
            ping_res = self.run_cmd(["ping", "-n", "1", "-w", "2000", gateway], 6.0)
            gateway_reachable = ping_res.returncode == 0

        gw_down_since: float | None = None
        gw_down_s = 0.0
        if not gateway_reachable:
            prev_g = prev_trackers.get("gateway_unreachable_since")
            gw_down_since = float(prev_g) if isinstance(prev_g, (int, float)) else now
            gw_down_s = max(0.0, now - gw_down_since)

        return (
            {
                "ok": gateway_reachable,
                "wifi_state": wlan["state"],
                "ssid": wlan["ssid"],
                "signal": wlan["signal"],
                "default_gateway": gateway,
                "gateway_reachable": gateway_reachable,
                "gateway_unreachable_s": round(gw_down_s, 1),
            },
            gw_down_since,
        )

    def check_power(self) -> dict[str, Any]:
        pinfo = dict(self.power_probe())
        req_res = self.run_cmd(["powercfg", "/requests"], 8.0)
        holders = parse_powercfg_system_requests(req_res.stdout) if req_res.returncode == 0 else []
        ac_ok = pinfo.get("ac_online") is not False
        sleep_prevented = bool(pinfo.get("keep_awake_ok")) or bool(holders)
        return {
            "ok": ac_ok and sleep_prevented,
            "ac_online": pinfo.get("ac_online"),
            "battery_percent": pinfo.get("battery_percent"),
            "keep_awake_ok": bool(pinfo.get("keep_awake_ok")),
            "system_sleep_inhibitors": holders,
        }

    def check_services(self) -> dict[str, Any]:
        t3_ok = self.tcp_probe("127.0.0.1", self.config.t3_port, 2.0)
        gp_ok, gp_code, gp_body, gp_err = self.http_probe(self.config.gemproxy_url, 3.0)
        gp_status = str((gp_body or {}).get("status", "")) if gp_body else ""
        gemproxy_healthy = gp_ok and (not gp_status or gp_status in {"ready", "ok", "healthy"})
        return {
            "ok": t3_ok and gemproxy_healthy,
            "t3_server_port": self.config.t3_port,
            "t3_server_ok": t3_ok,
            "gemproxy_url": self.config.gemproxy_url,
            "gemproxy_ok": gemproxy_healthy,
            "gemproxy_http_code": gp_code,
            "gemproxy_status": gp_status,
            "gemproxy_error": gp_err,
        }

    def _cooldown_ready(self, cooldowns: dict[str, float], action: str, now: float) -> bool:
        last_ts = cooldowns.get(action)
        if not isinstance(last_ts, (int, float)):
            return True
        limit = float(self.config.cooldowns_s.get(action, 120.0))
        return (now - float(last_ts)) >= limit

    def _record_action(
        self,
        actions: list[dict[str, Any]],
        cooldowns: dict[str, float],
        action: str,
        ok: bool,
        detail: str,
        now: float,
    ) -> None:
        cooldowns[action] = now
        actions.append({"action": action, "ok": ok, "detail": detail, "at": _utc_iso(now)})

    def heal(
        self,
        checks: dict[str, Any],
        cooldowns: dict[str, float],
        now: float,
    ) -> list[dict[str, Any]]:
        actions: list[dict[str, Any]] = []
        ts = checks["tailscale"]
        net = checks["network"]
        svcs = checks["services"]

        if not net["gateway_reachable"]:
            if net["gateway_unreachable_s"] > self.config.gateway_bounce_threshold_s:
                if self._cooldown_ready(cooldowns, "bounce_wifi", now):
                    safe_adapter = validate_wifi_adapter(self.config.wifi_adapter).replace("'", "''")
                    ps_cmd = (
                        f"Disable-NetAdapter -Name '{safe_adapter}' -Confirm:$false -ErrorAction SilentlyContinue; "
                        f"Start-Sleep -Seconds 3; "
                        f"Enable-NetAdapter -Name '{safe_adapter}' -Confirm:$false"
                    )
                    res = self.run_cmd(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps_cmd], 30.0)
                    self._record_action(
                        actions,
                        cooldowns,
                        "bounce_wifi",
                        res.returncode == 0,
                        (res.stderr or res.stdout or f"rc={res.returncode}").strip()[:200],
                        now,
                    )
                else:
                    actions.append({"action": "bounce_wifi", "ok": False, "detail": "cooldown_active", "skipped": True})
        elif not ts["ok"]:
            need_service_restart = (
                ts["service_state"] != "RUNNING"
                or ts["stuck_starting"]
                or not self._cooldown_ready(cooldowns, "tailscale_up", now)
                or not self._cooldown_ready(cooldowns, "restart_tailscale_service", now)
            )
            if not need_service_restart:
                res = self.run_cmd([self.tailscale_exe, "up", "--unattended"], 25.0)
                self._record_action(
                    actions,
                    cooldowns,
                    "tailscale_up",
                    res.returncode == 0,
                    (res.stderr or res.stdout or f"rc={res.returncode}").strip()[:200],
                    now,
                )
            elif self._cooldown_ready(cooldowns, "restart_tailscale_service", now):
                ps_cmd = "Restart-Service -Name Tailscale -Force -ErrorAction Stop"
                res = self.run_cmd(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps_cmd], 35.0)
                self._record_action(
                    actions,
                    cooldowns,
                    "restart_tailscale_service",
                    res.returncode == 0,
                    (res.stderr or res.stdout or f"rc={res.returncode}").strip()[:200],
                    now,
                )
            else:
                actions.append(
                    {"action": "restart_tailscale_service", "ok": False, "detail": "cooldown_active", "skipped": True}
                )

        if not svcs["t3_server_ok"]:
            if self._cooldown_ready(cooldowns, "start_t3_server", now):
                res = self.run_cmd(["schtasks", "/Run", "/TN", self.config.t3_task], 15.0)
                self._record_action(
                    actions,
                    cooldowns,
                    "start_t3_server",
                    res.returncode == 0,
                    (res.stderr or res.stdout or f"rc={res.returncode}").strip()[:200],
                    now,
                )
            else:
                actions.append({"action": "start_t3_server", "ok": False, "detail": "cooldown_active", "skipped": True})

        return actions

    def run_once(self, heal: bool = False) -> dict[str, Any]:
        now = float(self.now_fn())
        prev = self.load_state()
        prev_trackers = prev.get("trackers") if isinstance(prev.get("trackers"), dict) else {}
        raw_cd = prev.get("cooldowns") if isinstance(prev.get("cooldowns"), dict) else {}
        cooldowns: dict[str, float] = {
            str(k): float(v) for k, v in raw_cd.items() if isinstance(v, (int, float))
        }

        ts_check, starting_since = self.check_tailscale(prev_trackers, now)
        net_check, gw_down_since = self.check_network(prev_trackers, now)
        power_check = self.check_power()
        svc_check = self.check_services()

        checks = {
            "tailscale": ts_check,
            "network": net_check,
            "power": power_check,
            "services": svc_check,
        }

        actions_taken: list[dict[str, Any]] = []
        if heal:
            actions_taken = self.heal(checks, cooldowns, now)

        healthy = bool(ts_check["ok"] and net_check["ok"] and svc_check["ok"])
        prev_failures = int(prev_trackers.get("consecutive_failures", 0)) if isinstance(prev_trackers.get("consecutive_failures"), int) else 0
        consecutive_failures = 0 if healthy else (prev_failures + 1)

        state: dict[str, Any] = {
            "timestamp": _utc_iso(now),
            "epoch": round(now, 3),
            "mode": "heal" if heal else "check-only",
            "healthy": healthy,
            "checks": checks,
            "actions_taken": actions_taken,
            "cooldowns": cooldowns,
            "trackers": {
                "starting_since": starting_since,
                "gateway_unreachable_since": gw_down_since,
                "consecutive_failures": consecutive_failures,
            },
        }
        if heal:
            self.save_state(state)
        return state


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Tailscale, Wi-Fi, power, and T3/gemproxy health guard.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check-only", action="store_true", help="Run health checks without healing actions (default).")
    mode.add_argument("--dry-run", action="store_true", help="Alias for --check-only.")
    mode.add_argument("--heal", action="store_true", help="Run health checks and execute escalating recovery actions.")
    parser.add_argument("--config", type=Path, default=None, help="Optional path to config.toml.")
    parser.add_argument("--once", action="store_true", help="Run a single check/heal cycle and exit.")
    parser.add_argument("--json", action="store_true", help="Print structured JSON report to stdout.")
    parser.add_argument("--state-path", type=Path, default=None, help="Path to JSON state file.")
    parser.add_argument("--wifi-adapter", default=DEFAULT_WIFI_ADAPTER, help="Wi-Fi adapter name.")
    parser.add_argument("--t3-task", default=None, help="Scheduled Task name for T3 server.")
    parser.add_argument("--t3-port", type=int, default=None, help="Local T3 server port.")
    parser.add_argument("--gemproxy-url", default=None, help="gemproxy health URL.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    base = GuardConfig.from_kit_config(load_config(args.config))
    cfg = GuardConfig(
        state_path=args.state_path or base.state_path,
        wifi_adapter=args.wifi_adapter,
        t3_task=args.t3_task or base.t3_task,
        t3_port=args.t3_port if args.t3_port is not None else base.t3_port,
        gemproxy_url=args.gemproxy_url or base.gemproxy_url,
    )
    guard = TailscaleHealthGuard(config=cfg)
    state = guard.run_once(heal=bool(args.heal))
    if args.json:
        print(json.dumps(state, indent=2, sort_keys=True))
    else:
        status = "HEALTHY" if state["healthy"] else "UNHEALTHY"
        ts = state["checks"]["tailscale"]
        net = state["checks"]["network"]
        svcs = state["checks"]["services"]
        print(
            f"[{state['timestamp']}] {status} "
            f"ts={ts['backend_state']}/online={ts['self_online']}/relay={ts['relay'] or 'none'} "
            f"gw={net['default_gateway'] or 'none'}/up={net['gateway_reachable']} "
            f"t3={svcs['t3_server_ok']} gemproxy={svcs['gemproxy_ok']} "
            f"actions={len(state['actions_taken'])}"
        )
    return 0 if state["healthy"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
