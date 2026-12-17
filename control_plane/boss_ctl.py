#!/usr/bin/env python3
"""Unified control plane CLI for always-on-t3-kit.

Subcommands (all support --json):
  status              Tailscale, gemproxy health + connector detection, T3 server, watchdog, RAM/commit/disks
  threads             Read-only T3 thread summary via t3 CLI with read-only SQLite fallback
  phone-pair          Prepare or run `t3 pair --tailscale --ttl 1h --label mobile-device`
  bidirectional-link  Plan or run SSH-assisted bidirectional T3 environment linking
  project-icons       Pick, plan, or apply domain-relevant, non-repeating emoji icons for T3 projects
  t3-update           Check or safely apply T3 Code updates when no threads/subagents are active
  sync-to-desktop     Stream files/folders to a configured peer over Tailscale SSH with security blocks
"""

from __future__ import annotations

import argparse
from collections import Counter
import ctypes
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import random
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import urllib.error
import urllib.request
from typing import Any, Callable, Sequence

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from control_plane.kit_config import KitConfig, expand_path, load_config  # noqa: E402
from control_plane import desktop_sync as _desktop_sync  # noqa: E402
from control_plane import fleet_ctl as _fleet_ctl  # noqa: E402
from control_plane.engine import boss_engine as _boss_engine  # noqa: E402

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
DEFAULT_T3_RELEASES_REPO = "pingdotgg/t3code"
T3_ACTIVE_STATUSES = frozenset({"running", "starting", "queued", "preparing", "pending", "in_progress"})
T3_VERSION_RE = re.compile(r"\bv?(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)\b")
T3_HARDCODED_EXE_RE = re.compile(r'"([^"]*\\cli-([0-9][^\\"]*)\\[^"]*t3\.exe)"', re.IGNORECASE)
T3_TASK_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")

GENERAL_ICON_POOL: tuple[str, ...] = (
    "\U0001f9f0", "\U0001f6e0\ufe0f", "\u2699\ufe0f", "\U0001f4e6", "\U0001f9e9", "\U0001f527", "\U0001f528", "\U0001f9ed",
    "\U0001f4a1", "\U0001f680", "\u26a1", "\U0001f9f1", "\U0001f4cc", "\U0001f3d7\ufe0f", "\U0001f5c2\ufe0f", "\U0001f4cb",
    "\U0001f4c1", "\U0001f5a5\ufe0f", "\u2328\ufe0f", "\U0001f4e1", "\U0001f6f0\ufe0f", "\U0001f50b", "\U0001f9f2", "\U0001fa9c",
    "\U0001f3af", "\U0001f4ce", "\U0001f517", "\U0001f4d0", "\U0001f9ea", "\U0001f52c", "\U0001f50d", "\U0001f4bb",
)
DOMAIN_ICON_RULES: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...] = (
    ("email", ("\U0001f4e7", "\U0001f4ec", "\u2709\ufe0f", "\U0001f4e8"), ("email", "gmail", "outlook", "mail", "inbox", "imap", "smtp", "newsletter")),
    ("browser_web", ("\U0001f310", "\U0001f578\ufe0f", "\U0001f9ed", "\U0001f517"), ("browser", "chrome", "chromium", "playwright", "selenium", "cdp", "scrape", "scraper", "crawler", "website", "webapp", "frontend", "nextjs", "react", "html", "css")),
    ("proxy_network", ("\U0001f500", "\U0001f4e1", "\U0001f50c", "\U0001f6f0\ufe0f"), ("proxy", "gateway", "router", "network", "tailscale", "vpn", "tunnel", "socket", "sse", "webhook", "mcp")),
    ("ai_ml", ("\U0001f9e0", "\U0001f916", "\U0001f52e", "\u2728"), ("ai", "llm", "model", "qwen", "claude", "gemini", "openai", "gpt", "fine tuning", "finetune", "persona", "neural", "transformer", "inference", "speculative", "kv cache", "radix", "embedding", "rag", "machine learning", "deep learning")),
    ("agents_automation", ("\u26a1", "\U0001f916", "\u2699\ufe0f", "\U0001f579\ufe0f"), ("agent", "subagent", "swarm", "orchestrator", "automation", "workflow", "copilot", "bot", "daemon")),
    ("supervision_schedule", ("\U0001f319", "\u23f1\ufe0f", "\U0001f4c5", "\U0001f514"), ("overnight", "watch", "watchdog", "monitor", "supervision", "heartbeat", "schedule", "cron", "timer", "calendar", "reminder")),
    ("robotics_control", ("\U0001f9be", "\U0001f916", "\U0001f39b\ufe0f", "\U0001f3ce\ufe0f"), ("robot", "robotics", "robotic", "arm", "dof", "actuator", "servo", "autonomous", "vehicle", "lqr", "koopman", "control", "cbf", "barrier", "pid", "kinematics", "imu", "drone")),
    ("hardware_electronics", ("\U0001f3ce\ufe0f", "\U0001f50c", "\U0001f50b", "\U0001f5a5\ufe0f"), ("pcb", "circuit", "hardware", "firmware", "embedded", "microcontroller", "fpga", "sensor", "gpio", "laptop")),
    ("finance_trading", ("\U0001f4c8", "\U0001f4ca", "\U0001f4b9", "\U0001f4b0"), ("trading", "trade", "market", "stock", "stocks", "crypto", "portfolio", "quant", "finance", "paper trading", "strategy", "backtest", "budget")),
    ("academic_education", ("\U0001f393", "\U0001f4da", "\U0001f3eb", "\U0001f3db\ufe0f"), ("academic", "university", "college", "course", "coursework", "exam", "study", "homework", "syllabus", "lecture", "tutor", "student", "campus")),
    ("math_verification", ("\U0001f4d0", "\U0001f9ee", "\U0001f6e1\ufe0f", "\U0001f4cf"), ("math", "proof", "proofs", "lean", "theorem", "conjecture", "formal", "verifier", "verification", "fixed point", "calculus", "algebra", "geometry", "solver", "tla")),
    ("security_auth", ("\U0001f511", "\U0001f510", "\U0001f6e1\ufe0f", "\U0001f512"), ("auth", "login", "oauth", "sso", "credential", "password", "secret", "encrypt", "encryption", "security", "token", "session", "mfa", "totp")),
    ("search_files", ("\U0001f50d", "\U0001f5c2\ufe0f", "\U0001f4c1", "\U0001f4cb"), ("search", "finder", "index", "indexer", "filesystem", "file search", "grep", "query", "knowledge base", "wiki", "notes", "memory")),
    ("graphics_3d", ("\U0001f9ca", "\U0001f3a8", "\U0001f9f1", "\U0001f5bc\ufe0f"), ("glb", "gltf", "mesh", "lod", "texture", "atlas", "shader", "blender", "3d", "render", "vulkan", "opengl", "webgl", "canvas", "cad")),
    ("design_ui", ("\U0001f3a8", "\U0001f5bc\ufe0f", "\U0001f58c\ufe0f", "\U0001faaa"), ("wallpaper", "design", "ui", "ux", "theme", "icon", "icons", "favicon", "figma", "aesthetic")),
    ("gaming", ("\U0001f3ae", "\u26cf\ufe0f", "\U0001f9f1", "\U0001f47b"), ("game", "gaming", "unity", "godot", "unreal", "arcade")),
    ("video_camera", ("\U0001f3ac", "\U0001f4f7", "\U0001f3a5", "\U0001f4f9"), ("video", "camera", "calibration", "shutter", "opencv", "ffmpeg", "stream", "youtube", "social")),
    ("audio_music", ("\U0001f3b5", "\U0001f3a7", "\U0001f3b6", "\U0001f399\ufe0f"), ("music", "playlist", "audio", "podcast", "sound", "voice", "tts", "speech", "whisper", "midi")),
    ("bio_health", ("\U0001f9ec", "\U0001f9ea", "\U0001f48a", "\U0001f52c"), ("biology", "biomed", "medical", "health", "fitness", "workout", "nutrition", "genetics", "chemistry", "molecule")),
    ("testing_qa", ("\U0001f9ea", "\U0001f52c", "\U0001fa7a", "\u2705"), ("test", "tests", "testing", "validator", "chaos", "benchmark", "eval", "audit", "lint", "qa", "ci")),
    ("business_org", ("\U0001f3e2", "\U0001f4bc", "\U0001f4cb", "\U0001f9fe"), ("agency", "client", "intake", "company", "crm", "invoice", "sales", "business", "enterprise", "resume", "job")),
    ("database_data", ("\U0001f5c4\ufe0f", "\U0001f4ca", "\U0001f9ee", "\U0001f4e6"), ("database", "sqlite", "postgres", "sql", "etl", "pipeline", "analytics", "dataset", "csv", "parquet", "spreadsheet", "xlsx")),
    ("devops_infra", ("\U0001f433", "\u2601\ufe0f", "\U0001f5a5\ufe0f", "\u2699\ufe0f"), ("docker", "kubernetes", "k8s", "terraform", "deploy", "infra", "infrastructure", "server", "linux", "windows", "cli", "ops", "shell", "powershell")),
)
_WORKSPACE_IGNORE_PARTS = frozenset({
    "c:", "d:", "users", "user", "home", "desktop", "documents", "projects",
    "imported-projects", "work", "repos", "src", "code", "tmp", "temp",
})

DEFAULT_PHONE_TTL = "1h"
DEFAULT_PHONE_LABEL = "mobile-device"
DEFAULT_LINK_TTL = "15m"
DEFAULT_LINK_ACCESS = "full-access"
VALID_LINK_ACCESS = frozenset({"read-only", "approval-required", "auto-accept-edits", "auto", "full-access"})
_LINK_TTL_RE = re.compile(r"^(?:\d+[smhdw])+$|^\d+$")
_LINK_LABEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_REMOTE_T3_RE = re.compile(r"^[A-Za-z0-9_/\\.][A-Za-z0-9._/\\:+-]{0,255}$")

URL_RE = re.compile(r"https://[A-Za-z0-9._:-]+(?:/[^\s\"'<>]*)?")
PAIR_CODE_KV_RE = re.compile(
    r"(?i)(?:pairing[-_\s]*code|code|token)\s*[:=]\s*([A-Za-z0-9._~+/=-]{6,})"
)
PAIR_URL_QUERY_RE = re.compile(r"[?&](?:code|token|pairingCode)=([A-Za-z0-9._~+/=-]{6,})")
BEARER_TOKEN_RE = re.compile(r"(?i)\bBearer\s+([A-Za-z0-9._~+/=-]{6,})")
TSKEY_RE = re.compile(r"\btskey-[A-Za-z0-9_-]{6,}\b")
URL_CRED_RE = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*://)([^/\s:@]+):([^/\s@]+)@")

CommandRunner = Callable[[Sequence[str], float, str | None], tuple[int, str, str]]
HttpProbe = Callable[[str, float], dict[str, Any]]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _health_url(base_url: str) -> str:
    cleaned = (base_url or "").strip().rstrip("/")
    if not cleaned:
        return ""
    return cleaned if cleaned.endswith("/health") else f"{cleaned}/health"


def _default_drives(cfg: KitConfig | None = None) -> tuple[str, ...]:
    c = cfg or load_config()
    if os.name == "nt":
        drive = os.path.splitdrive(str(Path.home()))[0] or "C:"
        base = [f"{drive}/"]
    else:
        base = ["/"]
    for extra in c.extra_disk_paths:
        if extra and extra not in base:
            base.append(extra)
    return tuple(base)


def detect_emulated_antigravity(cfg: KitConfig | None = None) -> dict[str, Any]:
    """Auto-detect an existing local emulated-antigravity connector installation without bundling it."""
    c = cfg or load_config()
    install_dir = c.connector_install_dir
    bin_name = "agy.cmd" if os.name == "nt" else "agy"
    candidates = (
        install_dir / "bin" / bin_name,
        install_dir / bin_name,
        install_dir / "bin" / "agy.cmd",
        install_dir / "agy.cmd",
    )
    agy_bin: str | None = None
    for cand in candidates:
        if cand.is_file():
            agy_bin = str(cand)
            break
    if agy_bin is None:
        agy_bin = shutil.which("agy.cmd") or shutil.which("agy.exe") or shutil.which("agy") or None
    gemproxy_py = install_dir / "gemproxy.py"
    has_gemproxy_py = gemproxy_py.is_file()
    return {
        "provider_name": c.provider_name,
        "install_dir": str(install_dir),
        "install_dir_exists": install_dir.is_dir(),
        "agy_bin": agy_bin,
        "gemproxy_py": str(gemproxy_py) if has_gemproxy_py else None,
        "installed": bool(agy_bin or has_gemproxy_py),
        "gemproxy_url": c.gemproxy_url,
    }


def resolve_tailscale_bin(explicit: str | None = None) -> str:
    if explicit:
        return explicit
    for name in ("tailscale", "tailscale.exe"):
        found = shutil.which(name)
        if found:
            return found
    win_path = Path("C:/Program Files/Tailscale/tailscale.exe")
    if win_path.is_file():
        return str(win_path)
    return "tailscale"


def resolve_t3_bin(explicit: str | None = None, home: Path | None = None) -> str:
    if explicit:
        return explicit
    for name in ("t3.cmd", "t3.exe", "t3"):
        found = shutil.which(name)
        if found:
            return found
    base_home = home or Path.home()
    for rel in ((".t3", "bin", "t3.cmd"), (".t3", "bin", "t3.exe"), (".t3", "bin", "t3")):
        cand = base_home.joinpath(*rel)
        if cand.is_file():
            return str(cand)
    return "t3.cmd" if os.name == "nt" else "t3"


def redact_secrets(text: str, secret: str | None = None) -> str:
    out = text
    if secret:
        out = out.replace(secret, "[REDACTED]")
    out = BEARER_TOKEN_RE.sub("Bearer [REDACTED]", out)
    out = TSKEY_RE.sub("[REDACTED]", out)
    out = URL_CRED_RE.sub(r"\1[REDACTED]:[REDACTED]@", out)
    out = PAIR_CODE_KV_RE.sub(lambda m: m.group(0).replace(m.group(1), "[REDACTED]"), out)
    out = PAIR_URL_QUERY_RE.sub("?code=[REDACTED]", out)
    return out


def _open_readonly_sqlite(db_path: Path, timeout: float = 3.0) -> sqlite3.Connection:
    resolved = db_path.expanduser().resolve()
    conn = sqlite3.connect(resolved.as_uri() + "?mode=ro", uri=True, timeout=timeout)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON;")
    return conn


def parse_pair_output(output: str, fallback_url: str | None = None) -> tuple[str, str]:
    url = fallback_url or ""
    code = ""

    q_match = PAIR_URL_QUERY_RE.search(output)
    if q_match:
        code = q_match.group(1)
    if not code:
        kv_match = PAIR_CODE_KV_RE.search(output)
        if kv_match:
            code = kv_match.group(1)
    if not url:
        for m in URL_RE.finditer(output):
            url = m.group(0).rstrip(".,;)").split("?", 1)[0]
            break
    if not code:
        for raw_line in output.splitlines():
            line = raw_line.strip()
            if re.fullmatch(r"[A-Za-z0-9_-]{12,128}", line):
                code = line
                break
    if not url or not code:
        raise ValueError("Could not parse tailnet URL or pairing code from t3 pair output.")
    return url, code


def default_command_runner(
    argv: Sequence[str],
    timeout_s: float = 10.0,
    stdin_text: str | None = None,
) -> tuple[int, str, str]:
    kwargs: dict[str, Any] = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout_s,
        "check": False,
    }
    if stdin_text is not None:
        kwargs["input"] = stdin_text
    if os.name == "nt":
        kwargs["creationflags"] = CREATE_NO_WINDOW
    try:
        proc = subprocess.run(list(argv), **kwargs)
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError:
        return 127, "", "executable_not_found"
    except subprocess.TimeoutExpired:
        return 124, "", "command_timed_out"
    except OSError as exc:
        return 126, "", str(exc)


def default_http_probe(url: str, timeout_s: float = 2.5) -> dict[str, Any]:
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            code = int(getattr(resp, "status", 200))
            raw = resp.read(65536).decode("utf-8", errors="replace")
            parsed: dict[str, Any] | None = None
            try:
                obj = json.loads(raw)
                if isinstance(obj, dict):
                    parsed = obj
            except json.JSONDecodeError:
                parsed = None
            return {"reachable": True, "status_code": code, "json": parsed, "error": ""}
    except urllib.error.HTTPError as exc:
        return {"reachable": True, "status_code": int(exc.code), "json": None, "error": f"http_{exc.code}"}
    except Exception as exc:
        return {"reachable": False, "status_code": 0, "json": None, "error": f"{type(exc).__name__}: {exc}"}


def read_memory_info() -> dict[str, Any]:
    if os.name == "nt":
        class _MemStatusEx(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        ms = _MemStatusEx()
        ms.dwLength = ctypes.sizeof(ms)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)):
            return {
                "total_ram_gb": round(ms.ullTotalPhys / (2**30), 2),
                "avail_ram_gb": round(ms.ullAvailPhys / (2**30), 2),
                "total_commit_gb": round(ms.ullTotalPageFile / (2**30), 2),
                "avail_commit_gb": round(ms.ullAvailPageFile / (2**30), 2),
                "memory_load_pct": int(ms.dwMemoryLoad),
            }
    elif Path("/proc/meminfo").is_file():
        info: dict[str, int] = {}
        for line in Path("/proc/meminfo").read_text(encoding="utf-8", errors="replace").splitlines():
            parts = line.split(":")
            if len(parts) == 2:
                nums = re.findall(r"\d+", parts[1])
                if nums:
                    info[parts[0].strip()] = int(nums[0]) * 1024
        total_ram = info.get("MemTotal", 0)
        avail_ram = info.get("MemAvailable", info.get("MemFree", 0))
        commit_lim = info.get("CommitLimit", 0)
        committed = info.get("Committed_AS", 0)
        return {
            "total_ram_gb": round(total_ram / (2**30), 2),
            "avail_ram_gb": round(avail_ram / (2**30), 2),
            "total_commit_gb": round(commit_lim / (2**30), 2) if commit_lim else None,
            "avail_commit_gb": round(max(0, commit_lim - committed) / (2**30), 2) if commit_lim else None,
            "memory_load_pct": round((1.0 - avail_ram / total_ram) * 100) if total_ram else None,
        }
    return {
        "total_ram_gb": None,
        "avail_ram_gb": None,
        "total_commit_gb": None,
        "avail_commit_gb": None,
        "memory_load_pct": None,
    }


def read_disk_info(drives: Sequence[str] | None = None, *, cfg: KitConfig | None = None) -> dict[str, Any]:
    target_drives = tuple(drives) if drives is not None else _default_drives(cfg)
    out: dict[str, Any] = {}
    for raw in target_drives:
        label = raw.rstrip("/\\") or "/"
        p = Path(raw)
        if not p.exists():
            out[label] = {"exists": False}
            continue
        try:
            usage = shutil.disk_usage(p)
            free_pct = round((usage.free / usage.total) * 100.0, 1) if usage.total else 0.0
            out[label] = {
                "exists": True,
                "total_gb": round(usage.total / (2**30), 2),
                "used_gb": round(usage.used / (2**30), 2),
                "free_gb": round(usage.free / (2**30), 2),
                "free_pct": free_pct,
            }
        except OSError as exc:
            out[label] = {"exists": True, "error": str(exc)}
    return out


def check_tailscale(
    runner: CommandRunner = default_command_runner,
    tailscale_bin: str | None = None,
) -> dict[str, Any]:
    binary = resolve_tailscale_bin(tailscale_bin)
    rc, out, err = runner([binary, "status", "--json"], 8.0, None)
    if rc != 0:
        return {"ok": False, "binary": binary, "returncode": rc, "error": (err or out).strip()[:300]}
    try:
        payload = json.loads(out)
    except json.JSONDecodeError as exc:
        return {"ok": False, "binary": binary, "returncode": rc, "error": f"invalid_json: {exc}"}
    self_node = payload.get("Self") if isinstance(payload, dict) else {}
    if not isinstance(self_node, dict):
        self_node = {}
    peers = payload.get("Peer") if isinstance(payload, dict) else {}
    backend_state = str(payload.get("BackendState", "")) if isinstance(payload, dict) else ""
    dns_name = str(self_node.get("DNSName", "")).rstrip(".")
    return {
        "ok": backend_state == "Running",
        "binary": binary,
        "backend_state": backend_state,
        "hostname": self_node.get("HostName"),
        "dns_name": dns_name or None,
        "tailscale_ips": list(self_node.get("TailscaleIPs") or []),
        "online": bool(self_node.get("Online", False)),
        "peer_count": len(peers) if isinstance(peers, dict) else 0,
    }


def check_gemproxy(
    http_probe: HttpProbe = default_http_probe,
    url: str | None = None,
    *,
    cfg: KitConfig | None = None,
) -> dict[str, Any]:
    c = cfg or load_config()
    target_url = _health_url(url if url is not None else c.gemproxy_url)
    detected = detect_emulated_antigravity(c)
    if not target_url:
        return {
            "ok": False,
            "url": "",
            "reachable": False,
            "status_code": 0,
            "status": None,
            "sso_reauth_needed": False,
            "connector": detected,
            "error": "gemproxy_url_not_configured",
        }
    res = http_probe(target_url, 2.5)
    body = res.get("json") if isinstance(res.get("json"), dict) else {}
    proxy_status = body.get("status")
    sso_reauth = proxy_status == "signed_out"
    ok = bool(res.get("reachable")) and res.get("status_code") == 200 and proxy_status not in ("signed_out", "error", "down")
    return {
        "ok": ok,
        "url": target_url,
        "reachable": bool(res.get("reachable")),
        "status_code": res.get("status_code", 0),
        "status": proxy_status,
        "account": body.get("account"),
        "busy": body.get("busy"),
        "errors": body.get("errors"),
        "requests": body.get("requests"),
        "sso_reauth_needed": sso_reauth,
        "connector": detected,
        "error": res.get("error", ""),
    }


def check_t3(
    http_probe: HttpProbe = default_http_probe,
    url: str | None = None,
    *,
    cfg: KitConfig | None = None,
) -> dict[str, Any]:
    c = cfg or load_config()
    target = (url if url is not None else c.t3_server_url).rstrip("/") + "/"
    res = http_probe(target, 2.5)
    code = int(res.get("status_code", 0) or 0)
    ok = bool(res.get("reachable")) and (200 <= code < 500)
    return {
        "ok": ok,
        "url": target,
        "reachable": bool(res.get("reachable")),
        "status_code": code,
        "error": res.get("error", ""),
    }


def read_watchdog_status(
    status_path: Path | None = None,
    *,
    cfg: KitConfig | None = None,
) -> dict[str, Any]:
    c = cfg or load_config()
    resolved = Path(status_path) if status_path is not None else c.watchdog_status_path
    if not resolved.is_file():
        return {"exists": False, "path": str(resolved)}
    try:
        raw = json.loads(resolved.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"exists": True, "path": str(resolved), "error": str(exc)}
    if not isinstance(raw, dict):
        return {"exists": True, "path": str(resolved), "error": "non_object_json"}
    age_seconds: float | None = None
    ts = raw.get("timestamp")
    if isinstance(ts, str) and ts:
        try:
            dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            age_seconds = round(max(0.0, (datetime.now(timezone.utc) - dt).total_seconds()), 1)
        except ValueError:
            age_seconds = None
    return {
        "exists": True,
        "path": str(resolved),
        "timestamp": ts,
        "age_seconds": age_seconds,
        "pressure_band": raw.get("pressure_band"),
        "max_subagents_per_wave": raw.get("max_subagents_per_wave"),
        "new_spawns_allowed": raw.get("new_spawns_allowed"),
        "connector": raw.get("connector"),
    }


def collect_status(
    runner: CommandRunner = default_command_runner,
    http_probe: HttpProbe = default_http_probe,
    tailscale_bin: str | None = None,
    gemproxy_url: str | None = None,
    t3_url: str | None = None,
    watchdog_status_path: Path | None = None,
    drives: Sequence[str] | None = None,
    memory_reader: Callable[[], dict[str, Any]] = read_memory_info,
    disk_reader: Callable[[Sequence[str]], dict[str, Any]] | None = None,
    cfg: KitConfig | None = None,
) -> dict[str, Any]:
    c = cfg or load_config()
    target_drives = tuple(drives) if drives is not None else _default_drives(c)
    ts = check_tailscale(runner=runner, tailscale_bin=tailscale_bin)
    gp = check_gemproxy(http_probe=http_probe, url=gemproxy_url, cfg=c)
    t3 = check_t3(http_probe=http_probe, url=t3_url, cfg=c)
    wd = read_watchdog_status(status_path=watchdog_status_path, cfg=c)
    mem = memory_reader()
    disks = disk_reader(target_drives) if disk_reader is not None else read_disk_info(target_drives, cfg=c)

    alerts: list[str] = []
    if not ts.get("ok"):
        alerts.append("tailscale_not_running")
    if not gp.get("reachable"):
        alerts.append("gemproxy_unreachable")
    elif gp.get("sso_reauth_needed"):
        alerts.append("gemproxy_signed_out")
    if not t3.get("reachable"):
        alerts.append("t3_unreachable")
    if not wd.get("exists"):
        alerts.append("watchdog_status_missing")
    elif wd.get("pressure_band") in ("critical", "tight"):
        alerts.append(f"watchdog_pressure_{wd.get('pressure_band')}")
    for label, info in disks.items():
        if isinstance(info, dict) and info.get("exists") and isinstance(info.get("free_gb"), (int, float)):
            if float(info["free_gb"]) < 12.0:
                drive_tag = label.rstrip(":")
                alerts.append(f"disk_{drive_tag}_low")

    return {
        "timestamp": utc_now_iso(),
        "host_name": c.host_name,
        "ok": len(alerts) == 0,
        "alerts": alerts,
        "tailscale": ts,
        "gemproxy": gp,
        "t3": t3,
        "watchdog": wd,
        "memory": mem,
        "disks": disks,
    }


def _normalize_thread_item(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": item.get("id") or item.get("threadId") or item.get("thread_id"),
        "title": item.get("title") or item.get("name") or "",
        "status": item.get("status") or item.get("state") or item.get("runState"),
        "project_id": item.get("project_id") or item.get("projectId"),
        "updated_at": item.get("updated_at") or item.get("updatedAt") or item.get("created_at") or item.get("createdAt"),
        "pinned": item.get("pinned"),
        "archived": item.get("archived"),
    }


def find_t3_sqlite_paths(
    explicit: Path | None = None,
    home: Path | None = None,
    *,
    cfg: KitConfig | None = None,
) -> list[Path]:
    if explicit is not None:
        return [explicit]
    cands: list[Path] = []
    if home is None:
        c = cfg or load_config()
        if c.t3_state_db.is_file():
            cands.append(c.t3_state_db)
        base = c.t3_data_dir
    else:
        base = home / ".t3" / "userdata"
    for rel in ("statev2.sqlite", "state.sqlite", "t3.sqlite"):
        p = base / rel
        if p.is_file() and p not in cands:
            cands.append(p)
    for folder in (base, base.parent):
        if folder.is_dir():
            for ext in ("*.sqlite", "*.sqlite3", "*.db"):
                for p in sorted(folder.glob(ext)):
                    if p.is_file() and p not in cands:
                        cands.append(p)
    return cands


def read_threads_sqlite(db_path: Path, limit: int = 50) -> list[dict[str, Any]]:
    conn = _open_readonly_sqlite(db_path)
    try:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
        preferred = [t for t in ("projection_threads", "threads") if t in tables]
        others = [t for t in tables if "thread" in t.lower() and t not in preferred]
        for table in preferred + others:
            cols = [c[1] for c in conn.execute(f'PRAGMA table_info("{table}")').fetchall()]
            col_set = set(cols)
            id_col = next((c for c in ("id", "thread_id", "threadId") if c in col_set), None)
            if not id_col:
                continue
            order_col = next((c for c in ("updated_at", "updatedAt", "created_at", "createdAt") if c in col_set), None)
            order_sql = f' ORDER BY "{order_col}" DESC' if order_col else ""
            rows = conn.execute(f'SELECT * FROM "{table}"{order_sql} LIMIT ?', (int(limit),)).fetchall()
            return [_normalize_thread_item(dict(r)) for r in rows]
        raise ValueError("No thread table found in SQLite database.")
    finally:
        conn.close()


def collect_threads(
    t3_bin: str | None = None,
    project: str | None = None,
    base_dir: str | None = None,
    sqlite_path: Path | None = None,
    limit: int = 50,
    runner: CommandRunner = default_command_runner,
    home: Path | None = None,
    cfg: KitConfig | None = None,
) -> dict[str, Any]:
    binary = resolve_t3_bin(t3_bin, home=home)
    cmd = [binary, "thread", "list", "--json"]
    if project:
        cmd.extend(["--project", project])
    if base_dir:
        cmd.extend(["--base-dir", base_dir])
    rc, out, err = runner(cmd, 10.0, None)
    cli_error = ""
    if rc == 0 and out.strip():
        try:
            parsed = json.loads(out)
            raw_items: list[Any] = []
            if isinstance(parsed, list):
                raw_items = parsed
            elif isinstance(parsed, dict):
                for key in ("threads", "items", "data"):
                    if isinstance(parsed.get(key), list):
                        raw_items = parsed[key]
                        break
            threads = [_normalize_thread_item(x) for x in raw_items[:limit] if isinstance(x, dict)]
            return {
                "timestamp": utc_now_iso(),
                "source": "cli",
                "binary": binary,
                "count": len(threads),
                "threads": threads,
                "cli_error": "",
            }
        except json.JSONDecodeError as exc:
            cli_error = f"invalid_cli_json: {exc}"
    else:
        cli_error = (err or out or f"exit_{rc}").strip()[:300]

    sqlite_errors: list[str] = []
    for cand in find_t3_sqlite_paths(explicit=sqlite_path, home=home, cfg=cfg):
        if not cand.is_file():
            sqlite_errors.append(f"missing:{cand}")
            continue
        try:
            threads = read_threads_sqlite(cand, limit=limit)
            return {
                "timestamp": utc_now_iso(),
                "source": "sqlite",
                "sqlite_path": str(cand),
                "count": len(threads),
                "threads": threads,
                "cli_error": cli_error,
            }
        except Exception as exc:
            sqlite_errors.append(f"{cand}: {exc}")

    return {
        "timestamp": utc_now_iso(),
        "source": "unavailable",
        "count": 0,
        "threads": [],
        "cli_error": cli_error,
        "sqlite_error": "; ".join(sqlite_errors) or "no_sqlite_db_found",
    }


def run_phone_pair(
    t3_bin: str | None = None,
    ttl: str = DEFAULT_PHONE_TTL,
    label: str = DEFAULT_PHONE_LABEL,
    tailscale_serve_port: int | None = None,
    apply: bool = False,
    dry_run: bool = False,
    redact: bool = True,
    is_tty: bool | None = None,
    input_fn: Callable[[str], str] = input,
    runner: CommandRunner = default_command_runner,
    home: Path | None = None,
) -> dict[str, Any]:
    binary = resolve_t3_bin(t3_bin, home=home)
    cmd = [binary, "pair", "--tailscale", "--ttl", ttl, "--label", label]
    if tailscale_serve_port is not None:
        cmd.extend(["--tailscale-serve-port", str(tailscale_serve_port)])

    if dry_run:
        return {"status": "dry_run", "dry_run": True, "command": cmd, "ttl": ttl, "label": label}

    tty = sys.stdin.isatty() if is_tty is None else is_tty
    if not apply:
        if not tty:
            return {
                "status": "confirmation_required",
                "dry_run": True,
                "command": cmd,
                "ttl": ttl,
                "label": label,
                "hint": "Re-run interactively or pass --apply to mint a live pairing token.",
            }
        answer = input_fn(f"Run {' '.join(cmd)}? [y/N]: ").strip().lower()
        if answer not in ("y", "yes"):
            return {"status": "cancelled", "dry_run": True, "command": cmd, "ttl": ttl, "label": label}

    rc, out, err = runner(cmd, 60.0, None)
    safe_out = redact_secrets(out) if redact else out
    safe_err = redact_secrets(err) if redact else err
    return {
        "status": "paired" if rc == 0 else "error",
        "dry_run": False,
        "returncode": rc,
        "command": cmd,
        "ttl": ttl,
        "label": label,
        "redacted": redact,
        "output": safe_out.strip(),
        "error": safe_err.strip(),
    }


def _build_ssh_cmd(host: str, user: str | None, ssh_key: Path | None, ssh_port: int, remote_cmd: str) -> list[str]:
    clean_host = (host or "").strip()
    clean_user = (user or "").strip() if user else ""
    if not clean_host or clean_host.startswith("-") or re.search(r"[\s;&|`$<>'\"\r\n]", clean_host):
        raise ValueError(f"Invalid SSH host: {host!r}")
    if clean_user and (clean_user.startswith("-") or re.search(r"[\s;&|`$<>'\"\r\n@]", clean_user)):
        raise ValueError(f"Invalid SSH user: {user!r}")
    target = f"{clean_user}@{clean_host}" if clean_user and "@" not in clean_host else clean_host
    cmd = [
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=10",
        "-o",
        "StrictHostKeyChecking=accept-new",
        "-p",
        str(int(ssh_port)),
    ]
    if ssh_key is not None and ssh_key.is_file():
        cmd.extend(["-i", str(ssh_key), "-o", "IdentitiesOnly=yes"])
    cmd.extend(["--", target, remote_cmd])
    return cmd


def run_bidirectional_link(
    peer_host: str | None = None,
    peer_user: str | None = None,
    ssh_key: Path | None = None,
    ssh_port: int = 22,
    local_t3: str | None = None,
    remote_t3: str = "t3",
    access: str = DEFAULT_LINK_ACCESS,
    ttl: str = DEFAULT_LINK_TTL,
    local_label: str | None = None,
    peer_label: str | None = None,
    direction: str = "both",
    apply: bool = False,
    dry_run: bool = False,
    runner: CommandRunner = default_command_runner,
    home: Path | None = None,
    cfg: KitConfig | None = None,
) -> dict[str, Any]:
    c = cfg or load_config()
    target_host = (peer_host if peer_host is not None else c.peer_host).strip()
    if not target_host:
        return {
            "ok": False,
            "status": "peer_host_not_configured",
            "error": "Peer host is not configured; set [peer].host in config.toml or pass --peer-host.",
        }
    target_user = (peer_user if peer_user is not None else c.peer_user).strip() or None
    resolved_key = ssh_key if ssh_key is not None else (expand_path(c.peer_ssh_key) if c.peer_ssh_key else None)
    loc_lbl = (local_label if local_label is not None else c.host_name).strip() or "local-host"
    peer_lbl = (peer_label if peer_label is not None else (c.peer_name or target_host)).strip()
    clean_ttl = (ttl or "").strip()
    clean_access = (access or "").strip()
    clean_remote_t3 = (remote_t3 or "").strip()
    if not _LINK_TTL_RE.fullmatch(clean_ttl):
        raise ValueError(f"Invalid ttl: {ttl!r}")
    if clean_access not in VALID_LINK_ACCESS:
        raise ValueError(f"Invalid access level: {access!r}")
    if not _LINK_LABEL_RE.fullmatch(loc_lbl):
        raise ValueError(f"Invalid local_label: {local_label!r}")
    if not _LINK_LABEL_RE.fullmatch(peer_lbl):
        raise ValueError(f"Invalid peer_label: {peer_label!r}")
    if not _REMOTE_T3_RE.fullmatch(clean_remote_t3) or clean_remote_t3.startswith("-"):
        raise ValueError(f"Invalid remote_t3: {remote_t3!r}")

    effective_dry_run = True if dry_run else (not apply)
    resolved_local_t3 = resolve_t3_bin(local_t3, home=home)
    local_link_cmd = [resolved_local_t3, "environment", "link", "--access", clean_access, "--from", "-"]
    local_pair_cmd = [resolved_local_t3, "pair", "--tailscale", "--ttl", clean_ttl, "--label", peer_lbl]
    remote_pair_str = (
        f"{shlex.quote(clean_remote_t3)} pair --tailscale "
        f"--ttl {shlex.quote(clean_ttl)} --label {shlex.quote(loc_lbl)}"
    )
    remote_link_str = (
        f"{shlex.quote(clean_remote_t3)} environment link "
        f"--access {shlex.quote(clean_access)} --from -"
    )

    ssh_remote_pair = _build_ssh_cmd(target_host, target_user, resolved_key, ssh_port, remote_pair_str)
    ssh_remote_link = _build_ssh_cmd(target_host, target_user, resolved_key, ssh_port, remote_link_str)

    existing_envs: list[Any] = []
    list_rc, list_out, _ = runner([resolved_local_t3, "environment", "list", "--json"], 10.0, None)
    if list_rc == 0 and list_out.strip():
        try:
            parsed = json.loads(list_out)
            if isinstance(parsed, list):
                existing_envs = parsed
        except json.JSONDecodeError:
            existing_envs = []

    plan: dict[str, Any] = {}
    if direction in ("both", "to-peer"):
        plan["to_peer"] = {"pair_cmd": ssh_remote_pair, "link_cmd": local_link_cmd}
    if direction in ("both", "from-peer"):
        plan["from_peer"] = {"pair_cmd": local_pair_cmd, "link_cmd": ssh_remote_link}

    if effective_dry_run:
        return {
            "status": "dry_run",
            "dry_run": True,
            "direction": direction,
            "peer_host": target_host,
            "access": access,
            "ttl": ttl,
            "existing_linked_count": len(existing_envs),
            "secret_printed": False,
            "plan": plan,
        }

    results: dict[str, Any] = {}
    for step_name, spec in plan.items():
        p_rc, p_out, p_err = runner(spec["pair_cmd"], 60.0, None)
        if p_rc != 0:
            results[step_name] = {"ok": False, "stage": "pair", "returncode": p_rc, "error": redact_secrets(p_err or p_out).strip()[:300]}
            continue
        try:
            url, code = parse_pair_output(p_out)
        except ValueError as exc:
            results[step_name] = {"ok": False, "stage": "parse", "error": str(exc)}
            continue
        l_rc, l_out, l_err = runner(spec["link_cmd"], 30.0, f"{url} {code}\n")
        if l_rc != 0:
            results[step_name] = {"ok": False, "stage": "link", "returncode": l_rc, "error": redact_secrets(l_err or l_out, secret=code).strip()[:300]}
            continue
        results[step_name] = {"ok": True, "url": url}

    all_ok = bool(results) and all(v.get("ok") for v in results.values())
    return {
        "status": "linked" if all_ok else "partial_or_failed",
        "dry_run": False,
        "direction": direction,
        "peer_host": target_host,
        "access": access,
        "ttl": ttl,
        "secret_printed": False,
        "results": results,
    }


def _read_active_projects(db_path: Path | None = None, *, cfg: KitConfig | None = None) -> list[dict[str, Any]]:
    c = cfg or load_config()
    db_file = Path(db_path) if db_path is not None else c.t3_state_db
    if not db_file.is_file():
        raise FileNotFoundError(f"T3 SQLite database not found: {db_file}")
    conn = _open_readonly_sqlite(db_file, timeout=3.0)
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "projection_projects" not in tables:
            return []
        cols = {r[1] for r in conn.execute("PRAGMA table_info(projection_projects)").fetchall()}
        ws_expr = "workspace_root" if "workspace_root" in cols else "NULL AS workspace_root"
        rows = conn.execute(
            f"""
            SELECT project_id, title, {ws_expr}, project_icon_json, favicon_path
            FROM projection_projects
            WHERE deleted_at IS NULL AND archived_at IS NULL
            ORDER BY project_id ASC
            """
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def _extract_project_emoji(raw_icon_json: str | None) -> str | None:
    if raw_icon_json is None or not str(raw_icon_json).strip():
        return None
    try:
        parsed = json.loads(raw_icon_json)
    except (TypeError, json.JSONDecodeError):
        return None
    if isinstance(parsed, dict) and parsed.get("kind") == "emoji":
        emoji = parsed.get("emoji")
        if isinstance(emoji, str) and emoji.strip():
            return emoji.strip()
    return None


def _count_used_pool_emojis(projects: Sequence[dict[str, Any]]) -> Counter[str]:
    usage: Counter[str] = Counter()
    for proj in projects:
        emoji = _extract_project_emoji(proj.get("project_icon_json"))
        if emoji:
            usage[emoji] += 1
    return usage


def _tokenize_icon_text(text: str | None) -> tuple[set[str], str]:
    if not text:
        return set(), ""
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", str(text))
    tokens = re.findall(r"[a-z0-9]+", spaced.lower())
    if not tokens:
        return set(), ""
    return set(tokens), " " + " ".join(tokens) + " "


def _extract_workspace_hint_text(workspace: Path | str | None) -> str:
    if not workspace:
        return ""
    raw = str(workspace).strip().replace("\\", "/")
    if not raw:
        return ""
    parts = [p for p in raw.split("/") if p and p.lower() not in _WORKSPACE_IGNORE_PARTS]
    return " ".join(parts[-2:]) if parts else ""


def _read_workspace_readme(workspace: Path | str | None, max_bytes: int = 4096) -> str:
    if not workspace:
        return ""
    ws_path = Path(workspace)
    try:
        if not ws_path.is_dir():
            return ""
        for candidate in ("README.md", "readme.md", "README.txt", "README"):
            readme = ws_path / candidate
            if readme.is_file():
                with readme.open("rb") as fh:
                    return fh.read(max_bytes).decode("utf-8", errors="ignore")
    except OSError:
        return ""
    return ""


def _keyword_matches(keyword: str, tokens: set[str], normalized_text: str) -> bool:
    if not tokens:
        return False
    if " " in keyword:
        return f" {keyword} " in normalized_text
    if len(keyword) <= 3:
        return keyword in tokens
    if keyword in tokens:
        return True
    return any(tok.startswith(keyword) for tok in tokens)


def _score_domain_rules(
    *, name: str | None = None, topic: str | None = None, workspace: Path | str | None = None
) -> list[tuple[int, int, str, tuple[str, ...], list[str]]]:
    sources: list[tuple[int, set[str], str]] = []
    for weight, text in (
        (3, name),
        (3, topic),
        (2, _extract_workspace_hint_text(workspace)),
        (1, _read_workspace_readme(workspace)),
    ):
        tokens, normalized = _tokenize_icon_text(text)
        if tokens:
            sources.append((weight, tokens, normalized))
    if not sources:
        return []

    scored: list[tuple[int, int, str, tuple[str, ...], list[str]]] = []
    for rule_idx, (domain, emojis, keywords) in enumerate(DOMAIN_ICON_RULES):
        total_score = 0
        matched_keywords: list[str] = []
        for kw in keywords:
            best_weight = 0
            for weight, tokens, normalized in sources:
                if _keyword_matches(kw, tokens, normalized):
                    if weight > best_weight:
                        best_weight = weight
            if best_weight > 0:
                total_score += best_weight
                matched_keywords.append(kw)
        if total_score > 0:
            scored.append((total_score, rule_idx, domain, emojis, matched_keywords))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return scored


def _choose_next_icon(
    usage: Counter[str],
    *,
    name: str | None = None,
    topic: str | None = None,
    workspace: Path | str | None = None,
    rng: random.Random | None = None,
) -> tuple[str, bool, str, str | None, list[str]]:
    scored = _score_domain_rules(name=name, topic=topic, workspace=workspace)
    for _score, _idx, domain, emojis, matched_keywords in scored:
        for candidate in emojis:
            if usage.get(candidate, 0) == 0:
                return candidate, False, "domain", domain, matched_keywords

    chooser = rng if rng is not None else random
    unused = [e for e in GENERAL_ICON_POOL if usage.get(e, 0) == 0]
    if unused:
        return chooser.choice(unused), False, "fallback", None, []
    min_count = min(usage.get(e, 0) for e in GENERAL_ICON_POOL)
    least_used = [e for e in GENERAL_ICON_POOL if usage.get(e, 0) == min_count]
    return chooser.choice(least_used), True, "fallback", None, []


def pick_project_icon(
    db_path: Path | None = None,
    *,
    name: str | None = None,
    topic: str | None = None,
    workspace: Path | str | None = None,
    rng: random.Random | None = None,
    cfg: KitConfig | None = None,
) -> dict[str, Any]:
    c = cfg or load_config()
    resolved_db = Path(db_path) if db_path is not None else c.t3_state_db
    projects = _read_active_projects(resolved_db, cfg=c)
    usage = _count_used_pool_emojis(projects)
    unused_before = [e for e in GENERAL_ICON_POOL if usage.get(e, 0) == 0]
    chosen, exhausted, match_source, matched_domain, matched_keywords = _choose_next_icon(
        usage,
        name=name,
        topic=topic,
        workspace=workspace,
        rng=rng,
    )
    usage[chosen] += 1
    unused_remaining = sum(1 for e in GENERAL_ICON_POOL if usage.get(e, 0) == 0)
    return {
        "ok": True,
        "emoji": chosen,
        "projectIcon": {"kind": "emoji", "emoji": chosen},
        "match_source": match_source,
        "matched_domain": matched_domain,
        "matched_keywords": matched_keywords,
        "pool_size": len(GENERAL_ICON_POOL),
        "used_count": len(GENERAL_ICON_POOL) - len(unused_before),
        "unused_remaining": unused_remaining,
        "exhausted": exhausted,
        "db_path": str(resolved_db),
    }


def plan_project_icons(
    db_path: Path | None = None,
    include_favicons: bool = False,
    rng: random.Random | None = None,
    *,
    cfg: KitConfig | None = None,
) -> dict[str, Any]:
    c = cfg or load_config()
    resolved_db = Path(db_path) if db_path is not None else c.t3_state_db
    projects = _read_active_projects(resolved_db, cfg=c)
    usage = _count_used_pool_emojis(projects)
    items: list[dict[str, Any]] = []
    for proj in projects:
        raw_icon = proj.get("project_icon_json")
        if raw_icon is not None and str(raw_icon).strip():
            continue
        favicon = proj.get("favicon_path")
        if (not include_favicons) and (favicon is not None and str(favicon).strip()):
            continue
        emoji, exhausted, match_source, matched_domain, matched_keywords = _choose_next_icon(
            usage,
            name=proj.get("title"),
            workspace=proj.get("workspace_root"),
            rng=rng,
        )
        usage[emoji] += 1
        payload = {
            "projectId": proj["project_id"],
            "projectIcon": {"kind": "emoji", "emoji": emoji},
        }
        items.append(
            {
                "project_id": proj["project_id"],
                "title": proj["title"],
                "workspace_root": proj.get("workspace_root"),
                "favicon_path": favicon,
                "emoji": emoji,
                "match_source": match_source,
                "matched_domain": matched_domain,
                "matched_keywords": matched_keywords,
                "exhausted_fallback": exhausted,
                "payload": payload,
            }
        )
    unused_remaining = sum(1 for e in GENERAL_ICON_POOL if usage.get(e, 0) == 0)
    return {
        "ok": True,
        "db_path": str(resolved_db),
        "include_favicons": include_favicons,
        "active_projects": len(projects),
        "missing_count": len(items),
        "pool_size": len(GENERAL_ICON_POOL),
        "unused_remaining": unused_remaining,
        "items": items,
        "payloads": [item["payload"] for item in items],
    }


def apply_project_icons(
    db_path: Path | None = None,
    include_favicons: bool = False,
    mcp_call_bin: str | None = None,
    runner: CommandRunner = default_command_runner,
    rng: random.Random | None = None,
    *,
    cfg: KitConfig | None = None,
) -> dict[str, Any]:
    c = cfg or load_config()
    resolved_db = Path(db_path) if db_path is not None else c.t3_state_db
    plan = plan_project_icons(db_path=resolved_db, include_favicons=include_favicons, rng=rng, cfg=c)
    call_bin = mcp_call_bin if mcp_call_bin is not None else os.environ.get("T3_ACP_MCP_CALL", "").strip()
    if not call_bin:
        return {
            "ok": True,
            "applied": False,
            "reason": "T3_ACP_MCP_CALL not set",
            "db_path": str(resolved_db),
            "include_favicons": include_favicons,
            "missing_count": plan["missing_count"],
            "applied_count": 0,
            "unused_remaining": plan["unused_remaining"],
            "items": plan["items"],
            "payloads": plan["payloads"],
            "results": [],
        }

    results: list[dict[str, Any]] = []
    for item in plan["items"]:
        payload_json = json.dumps(item["payload"], ensure_ascii=True)
        rc, out, err = runner([call_bin, "t3_project_update", "-"], 15.0, payload_json)
        results.append(
            {
                "project_id": item["project_id"],
                "title": item["title"],
                "emoji": item["emoji"],
                "ok": rc == 0,
                "returncode": rc,
                "stdout": out.strip()[:300],
                "stderr": err.strip()[:300],
                "payload": item["payload"],
            }
        )
    all_ok = all(r["ok"] for r in results)
    return {
        "ok": all_ok,
        "applied": all_ok,
        "db_path": str(resolved_db),
        "include_favicons": include_favicons,
        "missing_count": plan["missing_count"],
        "applied_count": sum(1 for r in results if r["ok"]),
        "failed_count": sum(1 for r in results if not r["ok"]),
        "unused_remaining": plan["unused_remaining"],
        "items": plan["items"],
        "payloads": plan["payloads"],
        "results": results,
    }


def parse_t3_version(raw: str | None) -> str | None:
    if not raw:
        return None
    m = T3_VERSION_RE.search(str(raw).strip())
    return m.group(1) if m else None


def _version_sort_key(ver: str) -> tuple[tuple[int, int, int], int, tuple[tuple[int, Any], ...]]:
    core, _, pre = ver.partition("-")
    parts = core.split(".")
    nums = tuple(int(p) for p in parts[:3])
    if not pre:
        return (nums, 1, ())
    pre_parts: list[tuple[int, Any]] = []
    for tok in pre.split("."):
        if tok.isdigit():
            pre_parts.append((0, int(tok)))
        else:
            pre_parts.append((1, tok.lower()))
    return (nums, 0, tuple(pre_parts))


def compare_t3_versions(installed: str, latest: str) -> int:
    a = _version_sort_key(installed)
    b = _version_sort_key(latest)
    if a < b:
        return -1
    if a > b:
        return 1
    return 0


def default_github_json_fetcher(url: str, timeout_s: float = 10.0) -> tuple[int, Any, str]:
    req = urllib.request.Request(
        url,
        method="GET",
        headers={
            "User-Agent": "always-on-t3-kit-update",
            "Accept": "application/vnd.github+json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            code = int(getattr(resp, "status", 200))
            raw = resp.read(524288).decode("utf-8", errors="replace")
            return code, json.loads(raw), ""
    except urllib.error.HTTPError as exc:
        return int(exc.code), None, f"http_{exc.code}"
    except Exception as exc:
        return 0, None, f"{type(exc).__name__}: {exc}"


def fetch_latest_t3_release(
    channel: str = "stable",
    *,
    repo: str = DEFAULT_T3_RELEASES_REPO,
    json_fetcher: Callable[[str, float], tuple[int, Any, str]] = default_github_json_fetcher,
    timeout_s: float = 10.0,
) -> dict[str, Any]:
    chan = (channel or "stable").strip().lower()
    if chan not in ("stable", "nightly", "preview"):
        return {"ok": False, "channel": chan, "version": None, "error": f"invalid_channel:{chan}"}

    if chan == "stable":
        url = f"https://api.github.com/repos/{repo}/releases/latest"
        code, payload, err = json_fetcher(url, timeout_s)
        if code != 200 or not isinstance(payload, dict):
            return {"ok": False, "channel": chan, "version": None, "error": err or f"http_{code}"}
        rel = payload
    else:
        url = f"https://api.github.com/repos/{repo}/releases?per_page=20"
        code, payload, err = json_fetcher(url, timeout_s)
        if code != 200 or not isinstance(payload, list):
            return {"ok": False, "channel": chan, "version": None, "error": err or f"http_{code}"}
        rel = None
        for item in payload:
            if not isinstance(item, dict) or item.get("draft"):
                continue
            tag = str(item.get("tag_name") or "")
            if f"-{chan}." in tag.lower() and parse_t3_version(tag):
                rel = item
                break
        if rel is None:
            return {"ok": False, "channel": chan, "version": None, "error": f"no_{chan}_release_found"}

    tag = str(rel.get("tag_name") or "")
    ver = parse_t3_version(tag)
    assets = rel.get("assets") if isinstance(rel.get("assets"), list) else []
    win32_asset = next(
        (str(a.get("name")) for a in assets if isinstance(a, dict) and "win32-x64" in str(a.get("name") or "")),
        None,
    )
    return {
        "ok": ver is not None,
        "channel": chan,
        "version": ver,
        "tag": tag or None,
        "published_at": rel.get("published_at"),
        "html_url": rel.get("html_url"),
        "win32_asset": win32_asset,
        "error": "" if ver else "unparseable_release_tag",
    }


def inspect_t3_runner(runner_path: Path | None = None, *, cfg: KitConfig | None = None) -> dict[str, Any]:
    c = cfg or load_config()
    path = Path(runner_path) if runner_path is not None else c.t3_runner_cmd
    if not path.is_file():
        return {
            "exists": False,
            "path": str(path),
            "uses_t3_cmd": False,
            "hardcoded_exe": None,
            "hardcoded_version": None,
        }
    text = path.read_text(encoding="utf-8", errors="replace")
    m = T3_HARDCODED_EXE_RE.search(text)
    uses_cmd = bool(re.search(r'(?i)\bt3\.cmd"?\s+serve\b', text))
    return {
        "exists": True,
        "path": str(path),
        "uses_t3_cmd": uses_cmd,
        "hardcoded_exe": m.group(1) if m else None,
        "hardcoded_version": m.group(2) if m else None,
    }


def rewrite_t3_runner_to_t3_cmd(
    runner_path: Path | None = None,
    t3_cmd_path: str | None = None,
    *,
    cfg: KitConfig | None = None,
) -> dict[str, Any]:
    c = cfg or load_config()
    path = Path(runner_path) if runner_path is not None else c.t3_runner_cmd
    info = inspect_t3_runner(path, cfg=c)
    if not info["exists"]:
        return {"ok": False, "changed": False, "path": str(path), "error": "runner_not_found"}
    if info["uses_t3_cmd"] and not info["hardcoded_exe"]:
        return {"ok": True, "changed": False, "path": str(path), "reason": "already_uses_t3_cmd"}
    if not info["hardcoded_exe"]:
        return {"ok": False, "changed": False, "path": str(path), "error": "no_hardcoded_exe_matched"}
    resolved_cmd = t3_cmd_path or resolve_t3_bin()
    text = path.read_text(encoding="utf-8", errors="replace")
    new_text, count = T3_HARDCODED_EXE_RE.subn(lambda _: f'call "{resolved_cmd}"', text, count=1)
    if count == 0:
        return {"ok": False, "changed": False, "path": str(path), "error": "replace_failed"}
    path.write_text(new_text, encoding="utf-8")
    return {"ok": True, "changed": True, "path": str(path), "previous_exe": info["hardcoded_exe"], "t3_cmd": resolved_cmd}


def probe_active_t3_threads(state_db: Path | None = None, *, cfg: KitConfig | None = None) -> dict[str, Any]:
    c = cfg or load_config()
    db_file = Path(state_db) if state_db is not None else c.t3_state_db
    if not db_file.is_file():
        return {
            "ok": False,
            "active_count": None,
            "running_subagents": 0,
            "active_threads": [],
            "db_path": str(db_file),
            "error": f"sqlite_not_found:{db_file}",
        }
    active_by_id: dict[str, dict[str, Any]] = {}
    total_subs = 0
    try:
        fleet = _fleet_ctl.get_fleet(db_path=db_file, include_archived=True, include_settled=True, cfg=c)
        for t in fleet.get("threads", []):
            tid = str(t.get("thread_id") or "")
            lrun = t.get("latest_run") or {}
            run_status = str(lrun.get("status") or "").strip().lower()
            run_active = bool(lrun) and (run_status in T3_ACTIVE_STATUSES or not lrun.get("completed_at"))
            rsub = int(t.get("running_subagents") or 0)
            total_subs += rsub
            if run_active or rsub > 0:
                active_by_id[tid] = {
                    "thread_id": tid,
                    "title": t.get("title") or "",
                    "status": run_status or ("subagents_active" if rsub > 0 else "active"),
                    "running_subagents": rsub,
                }
        conn = _open_readonly_sqlite(db_file, timeout=3.0)
        try:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            if "projection_thread_sessions" in tables:
                rows = conn.execute("SELECT thread_id, status FROM projection_thread_sessions").fetchall()
                for r in rows:
                    st = str(r["status"] or "").strip().lower()
                    if st in T3_ACTIVE_STATUSES:
                        tid = str(r["thread_id"])
                        if tid not in active_by_id:
                            active_by_id[tid] = {
                                "thread_id": tid,
                                "title": "",
                                "status": st,
                                "running_subagents": 0,
                            }
        finally:
            conn.close()
    except Exception as exc:
        return {
            "ok": False,
            "active_count": None,
            "running_subagents": 0,
            "active_threads": [],
            "db_path": str(db_file),
            "error": str(exc),
        }

    active_list = list(active_by_id.values())
    return {
        "ok": True,
        "active_count": len(active_list),
        "running_subagents": total_subs,
        "active_threads": active_list,
        "db_path": str(db_file),
        "error": "",
    }


def check_t3_update(
    *,
    channel: str = "stable",
    t3_bin: str | None = None,
    state_db: Path | None = None,
    runner_path: Path | None = None,
    service_task: str | None = None,
    repo: str = DEFAULT_T3_RELEASES_REPO,
    runner: CommandRunner = default_command_runner,
    json_fetcher: Callable[[str, float], tuple[int, Any, str]] = default_github_json_fetcher,
    home: Path | None = None,
    cfg: KitConfig | None = None,
) -> dict[str, Any]:
    c = cfg or load_config()
    task_name = service_task if service_task is not None else c.t3_server_task_name
    binary = resolve_t3_bin(t3_bin, home=home)
    v_rc, v_out, v_err = runner([binary, "--version"], 10.0, None)
    installed = parse_t3_version(v_out) if v_rc == 0 else None
    release = fetch_latest_t3_release(channel=channel, repo=repo, json_fetcher=json_fetcher)
    latest = release.get("version") if release.get("ok") else None
    runner_info = inspect_t3_runner(runner_path, cfg=c)
    active_info = probe_active_t3_threads(state_db, cfg=c)

    update_available = False
    if installed and latest:
        update_available = compare_t3_versions(installed, latest) < 0

    active_ok = bool(active_info.get("ok"))
    active_count = active_info.get("active_count")
    safe_to_apply = active_ok and active_count == 0
    check_ok = bool(installed) and bool(release.get("ok"))
    status = "check_error" if not check_ok else ("update_available" if update_available else "up_to_date")
    err_parts = []
    if not installed:
        err_parts.append(f"version_probe_failed:{(v_err or v_out or f'exit_{v_rc}').strip()[:120]}")
    if not release.get("ok"):
        err_parts.append(f"release_probe_failed:{release.get('error')}")
    if not active_ok:
        err_parts.append(f"active_probe_failed:{active_info.get('error')}")

    return {
        "timestamp": utc_now_iso(),
        "ok": check_ok,
        "mode": "check",
        "status": status,
        "channel": channel,
        "t3_bin": binary,
        "service_task": task_name,
        "installed_version": installed,
        "latest_version": latest,
        "update_available": update_available,
        "active_probe_ok": active_ok,
        "active_thread_count": active_count,
        "running_subagents": active_info.get("running_subagents", 0),
        "active_threads": active_info.get("active_threads", []),
        "safe_to_apply": safe_to_apply,
        "runner": runner_info,
        "release": release,
        "error": "; ".join(err_parts),
    }


def apply_t3_update(
    *,
    apply: bool = False,
    force: bool = False,
    channel: str = "stable",
    target_version: str | None = None,
    t3_bin: str | None = None,
    state_db: Path | None = None,
    runner_path: Path | None = None,
    service_task: str | None = None,
    t3_url: str | None = None,
    repo: str = DEFAULT_T3_RELEASES_REPO,
    runner: CommandRunner = default_command_runner,
    json_fetcher: Callable[[str, float], tuple[int, Any, str]] = default_github_json_fetcher,
    http_probe: HttpProbe = default_http_probe,
    home: Path | None = None,
    cfg: KitConfig | None = None,
) -> dict[str, Any]:
    c = cfg or load_config()
    task_name = service_task if service_task is not None else c.t3_server_task_name
    target_t3_url = (t3_url if t3_url is not None else c.t3_server_url).rstrip("/") + "/"
    check = check_t3_update(
        channel=channel,
        t3_bin=t3_bin,
        state_db=state_db,
        runner_path=runner_path,
        service_task=task_name,
        repo=repo,
        runner=runner,
        json_fetcher=json_fetcher,
        home=home,
        cfg=c,
    )
    if not apply:
        return check

    if not T3_TASK_NAME_RE.fullmatch(task_name or ""):
        return {**check, "ok": False, "mode": "apply", "status": "invalid_service_task", "refused": True, "applied": False, "error": f"invalid_service_task:{task_name}"}

    if not force:
        if not check["active_probe_ok"]:
            return {
                **check,
                "ok": False,
                "mode": "apply",
                "status": "blocked_active_check_failed",
                "refused": True,
                "applied": False,
                "reason": "Cannot verify active T3 threads/subagents; refusing to update/restart without --force.",
            }
        if int(check["active_thread_count"] or 0) > 0:
            return {
                **check,
                "ok": False,
                "mode": "apply",
                "status": "blocked_active_threads",
                "refused": True,
                "applied": False,
                "reason": f"{check['active_thread_count']} active T3 thread(s)/subagent(s) running; refusing to restart {task_name} without --force.",
            }
        if not target_version and not check["update_available"]:
            return {
                **check,
                "ok": True,
                "mode": "apply",
                "status": "up_to_date",
                "refused": False,
                "applied": False,
            }

    binary = check["t3_bin"]
    update_cmd = [binary, "update", "--channel", channel, "--yes"]
    if target_version:
        update_cmd.append(str(target_version).strip())
    u_rc, u_out, u_err = runner(update_cmd, 180.0, None)
    if u_rc != 0:
        return {
            **check,
            "ok": False,
            "mode": "apply",
            "status": "update_failed",
            "refused": False,
            "applied": False,
            "update_command": update_cmd,
            "returncode": u_rc,
            "output": redact_secrets(u_out).strip()[:500],
            "error": redact_secrets(u_err or u_out or f"exit_{u_rc}").strip()[:500],
        }

    runner_rewrite: dict[str, Any] = {"changed": False}
    if check["runner"].get("exists") and check["runner"].get("hardcoded_exe"):
        runner_rewrite = rewrite_t3_runner_to_t3_cmd(runner_path=runner_path, t3_cmd_path=binary, cfg=c)

    ps_cmd = [
        "powershell.exe",
        "-NoProfile",
        "-NonInteractive",
        "-Command",
        f"Stop-ScheduledTask -TaskName '{task_name}' -ErrorAction SilentlyContinue; Start-Sleep -Seconds 2; Start-ScheduledTask -TaskName '{task_name}'",
    ]
    r_rc, r_out, r_err = runner(ps_cmd, 30.0, None)
    t3_probe = http_probe(target_t3_url, 5.0)
    nv_rc, nv_out, _ = runner([binary, "--version"], 10.0, None)
    new_version = parse_t3_version(nv_out) if nv_rc == 0 else None
    restarted_ok = (r_rc == 0) and bool(t3_probe.get("reachable"))
    return {
        **check,
        "ok": restarted_ok,
        "mode": "apply",
        "status": "applied" if restarted_ok else "restart_unverified",
        "refused": False,
        "applied": True,
        "forced": bool(force),
        "update_command": update_cmd,
        "runner_rewrite": runner_rewrite,
        "restart_returncode": r_rc,
        "restart_error": (r_err or r_out).strip()[:300] if r_rc != 0 else "",
        "t3_reachable_after": bool(t3_probe.get("reachable")),
        "new_version": new_version,
    }


def _format_human(subcommand: str, data: dict[str, Any]) -> str:
    if subcommand == "status":
        lines = [
            f"Always-On T3 Status [{data.get('host_name', 'local-host')}] ({data['timestamp']}): {'OK' if data['ok'] else 'DEGRADED'}",
            f"  Tailscale : {data['tailscale'].get('backend_state', 'error')} ({data['tailscale'].get('dns_name') or 'n/a'})",
            f"  gemproxy  : {data['gemproxy'].get('status') or 'unreachable'} (HTTP {data['gemproxy'].get('status_code')}, installed={data['gemproxy'].get('connector', {}).get('installed')})",
            f"  T3 Server : {'reachable' if data['t3'].get('reachable') else 'unreachable'} (HTTP {data['t3'].get('status_code')})",
            f"  Watchdog  : {data['watchdog'].get('pressure_band') if data['watchdog'].get('exists') else 'missing'}",
            f"  Memory    : avail RAM {data['memory'].get('avail_ram_gb')} GB, avail commit {data['memory'].get('avail_commit_gb')} GB",
        ]
        for drive, info in data.get("disks", {}).items():
            if info.get("exists"):
                lines.append(f"  Disk {drive}   : {info.get('free_gb')} GB free / {info.get('total_gb')} GB ({info.get('free_pct')}%)")
        if data.get("alerts"):
            lines.append(f"  Alerts    : {', '.join(data['alerts'])}")
        return "\n".join(lines)
    if subcommand == "threads":
        lines = [f"Threads ({data['count']}, source={data['source']}):"]
        for t in data.get("threads", []):
            lines.append(f"  - [{t.get('status') or '?'}] {t.get('id')} : {t.get('title')}")
        if data.get("cli_error"):
            lines.append(f"  CLI note: {data['cli_error']}")
        return "\n".join(lines)
    if subcommand == "t3-update":
        lines = [
            f"T3 Update ({data.get('mode', 'check')} | channel={data.get('channel')}): {data.get('status')}",
            f"  Installed : {data.get('installed_version') or 'unknown'}",
            f"  Latest    : {data.get('latest_version') or 'unknown'} (update_available={data.get('update_available')})",
            f"  Active    : {data.get('active_thread_count')} active threads/subagents (safe_to_apply={data.get('safe_to_apply')})",
        ]
        runner = data.get("runner") or {}
        if runner.get("exists"):
            lines.append(
                f"  Runner    : uses_t3_cmd={runner.get('uses_t3_cmd')}, hardcoded_version={runner.get('hardcoded_version') or 'none'}"
            )
        if data.get("refused"):
            lines.append(f"  Refused   : {data.get('reason') or data.get('status')}")
        if data.get("error"):
            lines.append(f"  Error     : {data.get('error')}")
        return "\n".join(lines)
    if subcommand in ("sync-to-desktop", "sync-to-peer"):
        return _desktop_sync.format_sync_human(data)
    return json.dumps(data, indent=2)


def build_parser(cfg: KitConfig | None = None) -> argparse.ArgumentParser:
    c = cfg or load_config()
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml.")
    common.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="Emit JSON output.")

    parser = argparse.ArgumentParser(prog="boss_ctl.py", description="Always-On T3 control plane CLI.", parents=[common])
    sub = parser.add_subparsers(dest="command", required=True)

    p_status = sub.add_parser("status", parents=[common], help="Check Tailscale, gemproxy, T3, watchdog, RAM, commit, and disks.")
    p_status.add_argument("--tailscale-bin", default=None)
    p_status.add_argument("--gemproxy-url", default=c.gemproxy_url)
    p_status.add_argument("--t3-url", default=c.t3_server_url)
    p_status.add_argument("--watchdog-status", type=Path, default=c.watchdog_status_path)
    p_status.add_argument("--drives", nargs="+", default=list(_default_drives(c)))

    p_threads = sub.add_parser("threads", parents=[common], help="Read-only T3 thread summary via t3 CLI or SQLite fallback.")
    p_threads.add_argument("--t3-bin", default=None)
    p_threads.add_argument("--project", default=None)
    p_threads.add_argument("--base-dir", default=None)
    p_threads.add_argument("--sqlite-path", type=Path, default=None)
    p_threads.add_argument("--limit", type=int, default=50)

    p_phone = sub.add_parser("phone-pair", parents=[common], help="Run t3 pair --tailscale --ttl <ttl> --label <label>.")
    p_phone.add_argument("--t3-bin", default=None)
    p_phone.add_argument("--ttl", default=DEFAULT_PHONE_TTL)
    p_phone.add_argument("--label", default=DEFAULT_PHONE_LABEL)
    p_phone.add_argument("--tailscale-serve-port", type=int, default=None)
    p_phone.add_argument("--apply", action="store_true")
    p_phone.add_argument("--dry-run", action="store_true")
    p_phone.add_argument("--show-code", action="store_true", help="Do not redact pairing code in output.")

    p_link = sub.add_parser("bidirectional-link", parents=[common], help="Plan or run bidirectional T3 environment linking.")
    p_link.add_argument("--peer-host", default=c.peer_host)
    p_link.add_argument("--peer-user", default=c.peer_user or None)
    p_link.add_argument("--ssh-key", type=Path, default=expand_path(c.peer_ssh_key) if c.peer_ssh_key else None)
    p_link.add_argument("--ssh-port", type=int, default=22)
    p_link.add_argument("--local-t3", default=None)
    p_link.add_argument("--remote-t3", default="t3")
    p_link.add_argument("--access", default=DEFAULT_LINK_ACCESS, choices=["read-only", "approval-required", "auto-accept-edits", "auto", "full-access"])
    p_link.add_argument("--ttl", default=DEFAULT_LINK_TTL)
    p_link.add_argument("--local-label", default=c.host_name)
    p_link.add_argument("--peer-label", default=c.peer_name or c.peer_host or "peer")
    p_link.add_argument("--direction", default="both", choices=["both", "to-peer", "from-peer"])
    p_link.add_argument("--apply", action="store_true")
    p_link.add_argument("--dry-run", action="store_true")

    p_icons = sub.add_parser("project-icons", parents=[common], help="Pick, plan, or apply domain-relevant, non-repeating emoji icons for T3 projects.")
    icons_sub = p_icons.add_subparsers(dest="icons_action", required=True)
    p_icons_pick = icons_sub.add_parser("pick", parents=[common], help="Pick one unused domain-relevant emoji (or general/tool fallback).")
    p_icons_pick.add_argument("--db-path", type=Path, default=c.t3_state_db)
    p_icons_pick.add_argument("--name", default=None, help="Project title or name for domain matching.")
    p_icons_pick.add_argument("--topic", default=None, help="Short topic or summary of what is being built.")
    p_icons_pick.add_argument("--workspace", type=Path, default=None, help="Optional project workspace path (inspects folder name and README).")
    p_icons_plan = icons_sub.add_parser("plan", parents=[common], help="Plan unique domain-relevant emoji assignments for iconless projects.")
    p_icons_plan.add_argument("--db-path", type=Path, default=c.t3_state_db)
    p_icons_plan.add_argument("--include-favicons", action="store_true")
    p_icons_apply = icons_sub.add_parser("apply", parents=[common], help="Apply planned domain-relevant emoji icons via T3_ACP_MCP_CALL.")
    p_icons_apply.add_argument("--db-path", type=Path, default=c.t3_state_db)
    p_icons_apply.add_argument("--include-favicons", action="store_true")

    p_t3upd = sub.add_parser("t3-update", parents=[common], help="Check or safely apply T3 Code updates during idle windows.")
    p_t3upd.add_argument("--check", action="store_true", help="Check installed vs latest version without modifying anything (default).")
    p_t3upd.add_argument("--apply", action="store_true", help="Apply update and restart the T3 server task only when no threads/subagents are active.")
    p_t3upd.add_argument("--force", action="store_true", help="Override active-thread guard when --apply is set.")
    p_t3upd.add_argument("--channel", default="stable", choices=["stable", "nightly", "preview"])
    p_t3upd.add_argument("--version", dest="target_version", default=None, help="Optional exact T3 version to install.")
    p_t3upd.add_argument("--t3-bin", default=None)
    p_t3upd.add_argument("--db-path", type=Path, default=c.t3_state_db)
    p_t3upd.add_argument("--runner-cmd", type=Path, default=c.t3_runner_cmd)
    p_t3upd.add_argument("--service-task", default=c.t3_server_task_name)
    p_t3upd.add_argument("--t3-url", default=c.t3_server_url)

    p_sync = sub.add_parser("sync-to-desktop", aliases=["sync-to-peer"], parents=[common], help="Sync files/folders to the configured peer host via streaming tar-over-SSH.")
    p_sync.add_argument("source_path", help="Local file or directory to sync.")
    p_sync.add_argument("--dest", default=None, help="Target folder name under peer remote_sync_root or absolute path.")
    p_sync.add_argument("--include-git", action="store_true", help="Include .git directory (excluded by default).")
    p_sync.add_argument("--exclude", action="append", default=[], help="Additional glob pattern to exclude (repeatable).")
    p_sync.add_argument("--dry-run", action="store_true", help="Plan sync and report files/blocks without transferring.")
    p_sync.add_argument("--host", default=c.peer_host, help="Peer Tailscale IP or hostname.")
    p_sync.add_argument("--user", default=c.peer_user, help="Peer SSH username.")
    p_sync.add_argument("--desktop-root", default=c.peer_remote_sync_root, help="Peer staging root directory.")
    p_sync.add_argument("--ssh-port", type=int, default=22, help="SSH port (default: 22).")
    p_sync.add_argument("--ssh-key", type=Path, default=None, help="Optional SSH identity key path.")
    p_sync.add_argument("--timeout", type=float, default=180.0, help="Transfer timeout in seconds (default: 180).")

    for _bname, _bhelp in (
        ("memory", "Persistent SQLite FTS5 memory recall and facts."),
        ("goal", "Standing goals ledger synced to GOALS.md."),
        ("heartbeat", "Zero-LLM health sweep and deduplicated ntfy alerts."),
        ("briefing", "Compact mobile morning and evening briefing."),
        ("peer", "Peer outbox and circuit breaker."),
        ("span", "Background run audit spans."),
        ("fleet", "Cross-project T3 thread and run join."),
        ("schedules", "List T3 scheduled_tasks state."),
        ("check-settle", "Verify safe-to-settle invariants for a thread."),
        ("notify", "Send notification to configured ntfy URL."),
        ("checkpoint", "Shadow-git undo snapshots, memory blocks, and task_runs."),
        ("browser", "Optional local CDP browser controller (if browser_ctl.py is installed)."),
    ):
        sub.add_parser(_bname, parents=[common], help=_bhelp)
    return parser


_ENGINE_CMDS = frozenset({"memory", "goal", "heartbeat", "briefing", "peer", "span"})
_FLEET_CMDS = frozenset({"fleet", "schedules", "check-settle", "notify"})


def _extract_config_arg(argv_list: Sequence[str]) -> str | None:
    i = 0
    while i < len(argv_list):
        tok = argv_list[i]
        if tok == "--":
            break
        if tok == "--config" and i + 1 < len(argv_list):
            return argv_list[i + 1]
        if tok.startswith("--config="):
            return tok.split("=", 1)[1]
        i += 1
    return None


def _dispatch_barrel(argv_list: list[str], cfg: KitConfig) -> int | None:
    top_json = False
    idx = None
    cmd_tok = None
    skip_indices: set[int] = set()
    i = 0
    while i < len(argv_list):
        tok = argv_list[i]
        if tok == "--":
            break
        if tok == "--json" and cmd_tok is None:
            top_json = True
            skip_indices.add(i)
            i += 1
            continue
        if tok == "--config":
            skip_indices.add(i)
            if i + 1 < len(argv_list):
                skip_indices.add(i + 1)
                i += 2
            else:
                i += 1
            continue
        if tok.startswith("--config="):
            skip_indices.add(i)
            i += 1
            continue
        if cmd_tok is None:
            if tok in ("-h", "--help"):
                return None
            if not tok.startswith("-"):
                idx = i
                cmd_tok = tok
        i += 1
    if cmd_tok is None or idx is None:
        return None
    rest = [tok for j, tok in enumerate(argv_list) if j != idx and j not in skip_indices]
    if cmd_tok in _ENGINE_CMDS:
        fwd = (["--json"] if top_json else []) + [cmd_tok, *rest]
        return int(_boss_engine.main(fwd, cfg=cfg))
    if cmd_tok in _FLEET_CMDS:
        fwd = (["--json"] if top_json else []) + [cmd_tok, *rest]
        return int(_fleet_ctl.main(fwd, cfg=cfg))
    if cmd_tok == "checkpoint":
        from control_plane.checkpoints import checkpoint_ctl as _checkpoint_ctl

        fwd = rest + (["--json"] if top_json and "--json" not in rest else [])
        return int(_checkpoint_ctl.main(fwd, cfg=cfg))
    if cmd_tok == "browser":
        primary_b_py = cfg.kit_root / "browser" / "browser_ctl.py"
        fallback_b_py = cfg.browser_root_dir / "browser_ctl.py"
        b_py = primary_b_py if primary_b_py.is_file() else fallback_b_py
        if not b_py.is_file():
            want_json = top_json or ("--json" in rest)
            err = {"ok": False, "command": "browser", "error": f"browser_ctl.py not found at {primary_b_py} or {fallback_b_py}"}
            print(json.dumps(err, indent=2) if want_json else f"Error: {err['error']}")
            return 1
        fwd = rest + (["--json"] if top_json and "--json" not in rest else [])
        child_env = dict(os.environ)
        child_env["T3_KIT_CONFIG"] = str(cfg.config_path)
        child_env["T3_KIT_BROWSER_PORT"] = str(cfg.browser_cdp_port)
        child_env["T3_KIT_BROWSER_ROOT"] = str(cfg.browser_root_dir)
        return int(subprocess.run([sys.executable, "-I", "-B", str(b_py), *fwd], env=child_env).returncode)
    return None


def main(argv: Sequence[str] | None = None) -> int:
    _raw_argv = list(sys.argv[1:] if argv is None else argv)
    cfg = load_config(_extract_config_arg(_raw_argv))
    _delegated_rc = _dispatch_barrel(_raw_argv, cfg)
    if _delegated_rc is not None:
        return _delegated_rc
    parser = build_parser(cfg)
    args = parser.parse_args(_raw_argv)
    as_json = bool(getattr(args, "json", False))

    if args.command == "status":
        data = collect_status(
            tailscale_bin=args.tailscale_bin,
            gemproxy_url=args.gemproxy_url,
            t3_url=args.t3_url,
            watchdog_status_path=args.watchdog_status,
            drives=args.drives,
            cfg=cfg,
        )
    elif args.command == "threads":
        if args.limit < 1 or args.limit > 10000:
            err = {"ok": False, "error": f"--limit must be in 1..10000, got {args.limit}", "command": "threads"}
            print(json.dumps(err, indent=2) if as_json else f"Error: {err['error']}")
            return 1
        data = collect_threads(
            t3_bin=args.t3_bin,
            project=args.project,
            base_dir=args.base_dir,
            sqlite_path=args.sqlite_path,
            limit=args.limit,
            cfg=cfg,
        )
    elif args.command == "phone-pair":
        redact = (not args.show_code) if as_json else False
        data = run_phone_pair(
            t3_bin=args.t3_bin,
            ttl=args.ttl,
            label=args.label,
            tailscale_serve_port=args.tailscale_serve_port,
            apply=args.apply,
            dry_run=args.dry_run,
            redact=redact,
        )
    elif args.command == "bidirectional-link":
        try:
            data = run_bidirectional_link(
                peer_host=args.peer_host,
                peer_user=args.peer_user,
                ssh_key=args.ssh_key,
                ssh_port=args.ssh_port,
                local_t3=args.local_t3,
                remote_t3=args.remote_t3,
                access=args.access,
                ttl=args.ttl,
                local_label=args.local_label,
                peer_label=args.peer_label,
                direction=args.direction,
                apply=args.apply,
                dry_run=args.dry_run,
                cfg=cfg,
            )
        except ValueError as exc:
            data = {"ok": False, "command": "bidirectional-link", "error": str(exc)}
            print(json.dumps(data, indent=2) if as_json else f"Error: {exc}")
            return 1
        if data.get("ok") is False:
            print(json.dumps(data, indent=2) if as_json else f"Error: {data.get('error')}")
            return 1
    elif args.command == "project-icons":
        try:
            if args.icons_action == "pick":
                data = pick_project_icon(
                    db_path=args.db_path,
                    name=args.name,
                    topic=args.topic,
                    workspace=args.workspace,
                    cfg=cfg,
                )
            elif args.icons_action == "plan":
                data = plan_project_icons(db_path=args.db_path, include_favicons=args.include_favicons, cfg=cfg)
            elif args.icons_action == "apply":
                data = apply_project_icons(db_path=args.db_path, include_favicons=args.include_favicons, cfg=cfg)
            else:
                parser.error(f"Unknown project-icons action: {args.icons_action}")
                return 2
        except (FileNotFoundError, sqlite3.Error, ValueError) as exc:
            data = {"ok": False, "error": str(exc), "command": "project-icons"}
            print(json.dumps(data, indent=2) if as_json else f"Error: {exc}")
            return 1
    elif args.command == "t3-update":
        do_apply = bool(args.apply and not args.check)
        data = apply_t3_update(
            apply=do_apply,
            force=bool(args.force),
            channel=args.channel,
            target_version=args.target_version,
            t3_bin=args.t3_bin,
            state_db=args.db_path,
            runner_path=args.runner_cmd,
            service_task=args.service_task,
            t3_url=args.t3_url,
            cfg=cfg,
        )
        if not data.get("ok"):
            print(json.dumps(data, indent=2) if as_json else _format_human("t3-update", data))
            return 1
    elif args.command in ("sync-to-desktop", "sync-to-peer"):
        try:
            data = _desktop_sync.sync_to_desktop(
                args.source_path,
                dest=args.dest,
                include_git=bool(args.include_git),
                extra_excludes=args.exclude,
                dry_run=bool(args.dry_run),
                host=args.host,
                user=args.user,
                desktop_root=args.desktop_root,
                ssh_port=args.ssh_port,
                ssh_key=args.ssh_key,
                timeout_s=args.timeout,
                cfg=cfg,
            )
        except (FileNotFoundError, ValueError, _desktop_sync.SecurityBlockError, OSError) as exc:
            blocked = isinstance(exc, _desktop_sync.SecurityBlockError)
            data = {
                "ok": False,
                "command": "sync-to-desktop",
                "blocked": blocked,
                "error": str(exc),
            }
            print(json.dumps(data, indent=2) if as_json else f"Error: {exc}")
            return 1
        if not data.get("ok"):
            print(json.dumps(data, indent=2) if as_json else _format_human("sync-to-desktop", data))
            return 1
    else:
        parser.error(f"Unknown command: {args.command}")
        return 2

    print(json.dumps(data, indent=2) if as_json else _format_human(args.command, data))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
