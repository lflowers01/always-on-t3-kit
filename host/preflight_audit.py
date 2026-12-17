#!/usr/bin/env python3
"""Read-only local readiness auditor for always-on-t3-kit hosts.

Checks Python, Git, Node.js, Tailscale daemon state, T3 Code configuration
(including Linked Environments gating and provider wiring), gemproxy health,
skill/memory directories, and live host RAM/commit/disk headroom without
mutating system state or reading credentials.
"""

from __future__ import annotations

import argparse
import ctypes
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Mapping, Sequence

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from control_plane.kit_config import KitConfig, load_config

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
CORE_SKILLS = ("zerg", "relentless-goal", "swarm", "ponytail")
DEFAULT_PROXY_PORT = 48765
DEFAULT_EXTRA_DISK_PATHS: tuple[Path, ...] = ()

CommandRunner = Callable[[Sequence[str], float], tuple[int, str, str]]
HttpProbe = Callable[[str, float], tuple[int, dict[str, Any] | None, str]]


def is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def parse_port_from_url(url: str, fallback: int = DEFAULT_PROXY_PORT) -> int:
    try:
        parsed = urllib.parse.urlparse(url)
        if parsed.port and 1 <= parsed.port <= 65535:
            return int(parsed.port)
    except ValueError:
        pass
    return fallback


def expand_config_path(
    raw: str,
    home_dir: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> Path:
    text = raw.strip()
    eff_env = env if env is not None else os.environ
    local_app = eff_env.get("LOCALAPPDATA") or (
        str(home_dir / "AppData" / "Local") if home_dir is not None else os.environ.get("LOCALAPPDATA", "")
    )
    home_str = str(home_dir) if home_dir is not None else (
        eff_env.get("HOME") or eff_env.get("USERPROFILE") or str(Path.home())
    )
    if local_app:
        for token in ("${LOCALAPPDATA}", "$LOCALAPPDATA", "%LOCALAPPDATA%"):
            text = text.replace(token, local_app)
    if home_str:
        for token in ("${HOME}", "$HOME", "%HOME%", "${USERPROFILE}", "$USERPROFILE", "%USERPROFILE%"):
            text = text.replace(token, home_str)
    expanded = os.path.expandvars(text)
    return Path(expanded).expanduser()


def mask_user_paths(raw: str, home_dir: Path | None = None) -> str:
    text = raw
    if home_dir is not None:
        for variant in (str(home_dir), home_dir.as_posix(), str(home_dir).replace("\\", "\\\\")):
            if variant:
                text = text.replace(variant, "~")
    pat = re.compile(
        r"(?:[A-Za-z]:[\\/]+|(?<![A-Za-z0-9_.-])/)"
        + r"(?:Us" + r"ers|ho" + r"me)[\\/]+[A-Za-z0-9._-]+",
        re.IGNORECASE,
    )
    return pat.sub("~", text)


def default_command_runner(argv: Sequence[str], timeout_s: float = 5.0) -> tuple[int, str, str]:
    kwargs: dict[str, Any] = {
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
    except FileNotFoundError:
        return 127, "", "executable_not_found"
    except subprocess.TimeoutExpired:
        return 124, "", "command_timed_out"
    except OSError as exc:
        return 126, "", str(exc)


def default_http_probe(url: str, timeout_s: float = 2.0) -> tuple[int, dict[str, Any] | None, str]:
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            code = int(getattr(resp, "status", 200))
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
            if isinstance(payload, dict):
                return code, payload, ""
            return code, None, "non_object_json"
    except urllib.error.HTTPError as exc:
        return int(exc.code), None, f"http_{exc.code}"
    except Exception as exc:
        return 0, None, type(exc).__name__


def validate_non_negative_finite(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be numeric, not {type(value).__name__}")
    fval = float(value)
    if not math.isfinite(fval) or fval < 0.0:
        raise ValueError(f"{name} must be a finite non-negative number")
    return fval


def compute_subagent_cap(
    avail_ram_gb: float,
    free_disk_gb: float,
    avail_commit_gb: float | None = None,
    mega_cook: bool = True,
) -> tuple[str, int]:
    if not isinstance(mega_cook, bool):
        raise TypeError("mega_cook must be a bool")
    ram = validate_non_negative_finite(avail_ram_gb, "avail_ram_gb")
    disk = validate_non_negative_finite(free_disk_gb, "free_disk_gb")
    commit = (
        validate_non_negative_finite(avail_commit_gb, "avail_commit_gb")
        if avail_commit_gb is not None
        else None
    )

    if disk < 12.0 or (commit is not None and commit < 5.0):
        return "critical", 0
    eff_commit = commit if commit is not None else ram * 4.0
    if mega_cook:
        if ram < 0.9:
            return "critical", 0
        if 12.0 <= disk < 16.0 and ram >= 12.0 and eff_commit >= 24.0:
            return "roomy_shared", 8
        if disk < 16.0 or (commit is not None and commit < 8.0) or ram < 1.1:
            return "tight", 0
        if eff_commit >= 20.0 and ram >= 3.5:
            return "mega", 8
        if eff_commit >= 14.0 and ram >= 1.8:
            return "roomy", 6
        if eff_commit >= 10.0 and ram >= 1.1:
            return "ok", 4
        return "lean", 2
    if ram < 1.8 or disk < 12.0:
        return "critical", 0
    if 12.0 <= disk < 20.0 and ram >= 12.0 and eff_commit >= 24.0:
        return "roomy_shared", 4
    if ram < 3.0 or disk < 20.0:
        return "tight", 0
    if ram < 5.0:
        return "lean", 2
    if ram < 8.0:
        return "ok", 3
    return "roomy", 4


def read_host_resources(
    target_dir: Path,
    extra_disk_paths: Sequence[Path | str] | None = None,
) -> dict[str, Any]:
    avail_ram_gb = 0.0
    total_ram_gb = 0.0
    avail_commit_gb: float | None = None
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
            total_ram_gb = ms.ullTotalPhys / (2**30)
            avail_ram_gb = ms.ullAvailPhys / (2**30)
            avail_commit_gb = ms.ullAvailPageFile / (2**30)
    elif Path("/proc/meminfo").is_file():
        info: dict[str, int] = {}
        for line in Path("/proc/meminfo").read_text(encoding="utf-8", errors="replace").splitlines():
            parts = line.split(":")
            if len(parts) == 2:
                nums = re.findall(r"\d+", parts[1])
                if nums:
                    info[parts[0].strip()] = int(nums[0]) * 1024
        total_ram_gb = info.get("MemTotal", 0) / (2**30)
        avail_ram_gb = info.get("MemAvailable", info.get("MemFree", 0)) / (2**30)
        commit_lim = info.get("CommitLimit", 0)
        committed = info.get("Committed_AS", 0)
        if commit_lim > 0:
            avail_commit_gb = max(0.0, (commit_lim - committed) / (2**30))

    anchor = target_dir if target_dir.exists() else Path.cwd()
    disk_usage = shutil.disk_usage(anchor)
    primary_free_disk_gb = disk_usage.free / (2**30)
    min_free_disk_gb = primary_free_disk_gb

    extra_candidates: list[Path] = []
    if extra_disk_paths:
        for raw_p in extra_disk_paths:
            extra_candidates.append(expand_config_path(str(raw_p)))
    for default_extra in DEFAULT_EXTRA_DISK_PATHS:
        if default_extra.exists():
            extra_candidates.append(default_extra)

    extra_disks: dict[str, float] = {}
    seen_resolved: set[Path] = set()
    for cand in extra_candidates:
        probe_target = cand if cand.exists() else (cand.parent if cand.parent.exists() else None)
        if probe_target is None:
            continue
        try:
            resolved = probe_target.resolve()
        except OSError:
            continue
        if resolved in seen_resolved:
            continue
        seen_resolved.add(resolved)
        try:
            extra_free_gb = shutil.disk_usage(probe_target).free / (2**30)
        except OSError:
            continue
        extra_disks[cand.as_posix()] = round(extra_free_gb, 2)
        min_free_disk_gb = min(min_free_disk_gb, extra_free_gb)

    band, cap = compute_subagent_cap(avail_ram_gb, min_free_disk_gb, avail_commit_gb, mega_cook=True)
    return {
        "status": "ok" if band not in ("critical", "tight") else "warn",
        "total_ram_gb": round(total_ram_gb, 2),
        "avail_ram_gb": round(avail_ram_gb, 2),
        "avail_commit_gb": round(avail_commit_gb, 2) if avail_commit_gb is not None else None,
        "free_disk_gb": round(min_free_disk_gb, 2),
        "primary_free_disk_gb": round(primary_free_disk_gb, 2),
        "extra_disks": extra_disks,
        "pressure_band": band,
        "recommended_max_subagents": cap,
    }


def check_toolchains(runner: CommandRunner) -> dict[str, Any]:
    py_ok = sys.version_info >= (3, 10)
    pyw_path = Path(sys.executable).with_name("pythonw.exe")
    has_playwright = importlib.util.find_spec("playwright") is not None

    git_rc, git_out, git_err = runner(["git", "--version"], 5.0)
    node_rc, node_out, node_err = runner(["node", "--version"], 5.0)
    node_major = 0
    if node_rc == 0 and node_out:
        m_node = re.search(r"v?(\d+)", node_out)
        if m_node:
            node_major = int(m_node.group(1))

    status = "ok" if (py_ok and git_rc == 0 and node_rc == 0 and node_major >= 18) else "warn"
    if not py_ok or git_rc != 0:
        status = "fail"

    return {
        "status": status,
        "python_version": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        "python_ok": py_ok,
        "pythonw_available": pyw_path.is_file() if os.name == "nt" else True,
        "playwright_installed": has_playwright,
        "git_installed": git_rc == 0,
        "git_version": git_out if git_rc == 0 else git_err,
        "node_installed": node_rc == 0,
        "node_version": node_out if node_rc == 0 else node_err,
        "node_major": node_major,
    }


def check_tailscale(
    runner: CommandRunner,
    env: Mapping[str, str],
) -> dict[str, Any]:
    ts_bin = shutil.which("tailscale")
    if not ts_bin and os.name == "nt":
        prog_files = env.get("ProgramFiles", r"C:\Program Files")
        candidate = Path(prog_files) / "Tailscale" / "tailscale.exe"
        if candidate.is_file():
            ts_bin = str(candidate)

    if not ts_bin:
        return {
            "status": "warn",
            "installed": False,
            "backend_state": "not_installed",
            "ip_count": 0,
            "magic_dns_enabled": False,
            "key_expiry_disabled": False,
        }

    rc, out, err = runner([ts_bin, "status", "--json"], 5.0)
    if rc != 0 or not out:
        return {
            "status": "warn",
            "installed": True,
            "backend_state": "unreachable",
            "detail": mask_user_paths(err or "status_failed"),
            "ip_count": 0,
            "magic_dns_enabled": False,
            "key_expiry_disabled": False,
        }

    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        return {
            "status": "warn",
            "installed": True,
            "backend_state": "invalid_json",
            "ip_count": 0,
            "magic_dns_enabled": False,
            "key_expiry_disabled": False,
        }

    backend_state = str(data.get("BackendState", "Unknown"))
    self_node = data.get("Self") if isinstance(data.get("Self"), dict) else {}
    ips = self_node.get("TailscaleIPs") if isinstance(self_node.get("TailscaleIPs"), list) else []
    dns_name = str(self_node.get("DNSName", ""))
    key_expiry = self_node.get("KeyExpiry")
    tags = self_node.get("Tags") if isinstance(self_node.get("Tags"), list) else []
    key_expiry_disabled = (key_expiry in (None, "", "0001-01-01T00:00:00Z")) or len(tags) > 0

    return {
        "status": "ok" if backend_state == "Running" and len(ips) > 0 else "warn",
        "installed": True,
        "backend_state": backend_state,
        "ip_count": len(ips),
        "magic_dns_enabled": bool(dns_name),
        "has_acl_tags": len(tags) > 0,
        "key_expiry_disabled": key_expiry_disabled,
    }


def check_t3_code(
    home_dir: Path,
    env: Mapping[str, str] | None = None,
    provider_name: str = "emulated_antigravity",
) -> dict[str, Any]:
    t3_root = home_dir / ".t3"
    settings_path = t3_root / "userdata" / "settings.json"
    desktop_settings_path = t3_root / "userdata" / "desktop-settings.json"
    env_id_path = t3_root / "userdata" / "environment-id"
    t3_cmd = t3_root / "bin" / ("t3.cmd" if os.name == "nt" else "t3")

    if not settings_path.is_file():
        return {
            "status": "warn",
            "installed": t3_root.is_dir(),
            "settings_present": False,
            "emulated_provider_configured": False,
            "emulated_binary_exists": False,
            "linked_environments_enabled": False,
            "environment_id_present": env_id_path.is_file(),
        }

    try:
        settings = json.loads(settings_path.read_text(encoding="utf-8", errors="replace"))
    except json.JSONDecodeError:
        return {
            "status": "fail",
            "installed": True,
            "settings_present": True,
            "parse_error": True,
            "emulated_provider_configured": False,
            "emulated_binary_exists": False,
            "linked_environments_enabled": False,
            "environment_id_present": env_id_path.is_file(),
        }

    providers = settings.get("providerInstances") if isinstance(settings, dict) else {}
    emu = providers.get(provider_name) if isinstance(providers, dict) else None
    emu_ok = isinstance(emu, dict) and bool(emu.get("enabled", False)) and emu.get("driver") == "antigravity"
    bin_path_raw = ""
    if isinstance(emu, dict) and isinstance(emu.get("config"), dict):
        bin_path_raw = str(emu["config"].get("binaryPath", ""))
    bin_path_expanded = expand_config_path(bin_path_raw, home_dir=home_dir, env=env) if bin_path_raw else None
    bin_exists = bin_path_expanded is not None and bin_path_expanded.is_file()
    valid_bin_name = bin_path_expanded.name.lower() in ("agy.cmd", "agy.exe", "agy.bat", "agy") if bin_path_expanded else False

    linked_enabled = False
    if isinstance(settings, dict):
        if bool(settings.get("linkedEnvironmentsEnabled")):
            linked_enabled = True
        labs = settings.get("labs")
        if isinstance(labs, dict) and bool(labs.get("linkedEnvironments") or labs.get("linked_environments")):
            linked_enabled = True
    if not linked_enabled and desktop_settings_path.is_file():
        try:
            dset = json.loads(desktop_settings_path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(dset, dict):
                if bool(dset.get("linkedEnvironmentsEnabled")):
                    linked_enabled = True
                labs = dset.get("labs")
                if isinstance(labs, dict) and bool(labs.get("linkedEnvironments") or labs.get("linked_environments")):
                    linked_enabled = True
        except json.JSONDecodeError:
            pass

    return {
        "status": "ok" if (emu_ok and bin_exists and valid_bin_name) else "warn",
        "installed": True,
        "cli_shim_present": t3_cmd.is_file() or shutil.which("t3") is not None,
        "settings_present": True,
        "emulated_provider_configured": emu_ok,
        "emulated_binary_exists": bin_exists,
        "emulated_binary_valid_name": valid_bin_name,
        "linked_environments_enabled": linked_enabled,
        "environment_id_present": env_id_path.is_file(),
    }


def check_gemproxy(
    home_dir: Path,
    env: Mapping[str, str],
    http_probe: HttpProbe,
    port_override: int | None = None,
    install_dir_override: Path | None = None,
) -> dict[str, Any]:
    if port_override is not None and (not is_strict_int(port_override) or not (1 <= port_override <= 65535)):
        raise ValueError("port_override must be an integer in 1..65535")

    candidates: list[Path] = []
    if install_dir_override is not None:
        candidates.append(install_dir_override)
    if env.get("EMULATED_ANTIGRAVITY_DIR"):
        candidates.append(Path(env["EMULATED_ANTIGRAVITY_DIR"]))
    local_app = env.get("LOCALAPPDATA")
    if local_app:
        candidates.append(Path(local_app) / "EmulatedAntigravity")
    candidates.append(home_dir / "AppData" / "Local" / "EmulatedAntigravity")
    candidates.append(home_dir / ".local" / "share" / "emulated-antigravity")

    install_dir: Path | None = None
    for cand in candidates:
        if (cand / "gemproxy.py").is_file():
            install_dir = cand
            break

    port = port_override or DEFAULT_PROXY_PORT
    browser = "firefox"
    reuse_sessions = True
    has_app_url = False
    has_profile = False
    configured_python_exists = False
    if install_dir is not None:
        cfg_file = install_dir / "config.json"
        if cfg_file.is_file():
            try:
                cfg = json.loads(cfg_file.read_text(encoding="utf-8", errors="replace"))
                if isinstance(cfg, dict):
                    raw_port = cfg.get("port")
                    if port_override is None and is_strict_int(raw_port) and 1 <= raw_port <= 65535:
                        port = raw_port
                    browser = str(cfg.get("browser", "firefox"))
                    reuse_sessions = bool(cfg.get("reuse_sessions", True))
                    has_app_url = bool(cfg.get("app_url"))
                    cfg_py = cfg.get("python")
                    if isinstance(cfg_py, str) and cfg_py.strip():
                        configured_python_exists = expand_config_path(cfg_py, home_dir=home_dir, env=env).is_file()
            except json.JSONDecodeError:
                pass
        prof_name = "profile" if browser == "firefox" else f"profile-{browser}"
        has_profile = (install_dir / prof_name).is_dir()

    code, health, err = http_probe(f"http://127.0.0.1:{port}/health", 2.0)
    live_ready = code == 200 and isinstance(health, dict) and health.get("status") == "ready"
    health_status = str(health.get("status", "unreachable")) if isinstance(health, dict) else (err or "unreachable")

    status = "ok" if (install_dir is not None and live_ready) else "warn"
    return {
        "status": status,
        "installed": install_dir is not None,
        "install_location": mask_user_paths(str(install_dir), home_dir) if install_dir else None,
        "port": port,
        "browser": browser,
        "reuse_sessions": reuse_sessions,
        "has_saved_app_url": has_app_url,
        "has_browser_profile_dir": has_profile,
        "configured_python_exists": configured_python_exists,
        "health_http_code": code,
        "health_status": health_status,
        "account_signed_in": bool(health.get("account")) if isinstance(health, dict) else False,
    }


def check_skills_and_memory(home_dir: Path, workspace_root: Path | None = None) -> dict[str, Any]:
    agents_skills_dir = home_dir / ".agents" / "skills"
    claude_skills_dir = home_dir / ".claude" / "skills"
    anchor = workspace_root if (workspace_root is not None and (workspace_root / "AGENTS.md").is_file()) else home_dir
    user_md = anchor / "USER.md"
    agents_md = anchor / "AGENTS.md"

    found_core: list[str] = []
    missing_core: list[str] = []
    total_agent_skills = 0
    if agents_skills_dir.is_dir():
        for child in sorted(agents_skills_dir.iterdir()):
            if child.is_dir() and (child / "SKILL.md").is_file():
                total_agent_skills += 1
        for req in CORE_SKILLS:
            if (agents_skills_dir / req / "SKILL.md").is_file():
                found_core.append(req)
            else:
                missing_core.append(req)
    else:
        missing_core = list(CORE_SKILLS)

    claude_skill_count = 0
    if claude_skills_dir.is_dir():
        for child in sorted(claude_skills_dir.iterdir()):
            if (child.is_dir() or child.is_symlink()) and (child / "SKILL.md").is_file():
                claude_skill_count += 1

    status = "ok" if (not missing_core and user_md.is_file() and agents_md.is_file()) else "warn"
    return {
        "status": status,
        "agents_skills_count": total_agent_skills,
        "claude_skills_present": claude_skills_dir.exists(),
        "claude_skills_count": claude_skill_count,
        "core_skills_found": found_core,
        "core_skills_missing": missing_core,
        "user_md_present": user_md.is_file(),
        "agents_md_present": agents_md.is_file(),
    }


def run_preflight_audit(
    home_dir: Path | None = None,
    env: Mapping[str, str] | None = None,
    runner: CommandRunner = default_command_runner,
    http_probe: HttpProbe = default_http_probe,
    proxy_port: int | None = None,
    extra_disk_paths: Sequence[Path | str] | None = None,
    kit_config: KitConfig | None = None,
) -> dict[str, Any]:
    cfg = kit_config or load_config()
    resolved_home = (home_dir or Path.home()).resolve()
    resolved_env = env if env is not None else os.environ
    eff_port = proxy_port if proxy_port is not None else parse_port_from_url(cfg.gemproxy_url, DEFAULT_PROXY_PORT)
    eff_extra = extra_disk_paths if extra_disk_paths is not None else cfg.extra_disk_paths
    install_override = cfg.connector_install_dir if home_dir is None else None

    toolchains = check_toolchains(runner)
    tailscale = check_tailscale(runner, resolved_env)
    t3_code = check_t3_code(resolved_home, env=resolved_env, provider_name=cfg.provider_name)
    gemproxy = check_gemproxy(
        resolved_home,
        resolved_env,
        http_probe,
        port_override=eff_port,
        install_dir_override=install_override,
    )
    skills = check_skills_and_memory(resolved_home, workspace_root=cfg.workspace_root if home_dir is None else None)
    resources = read_host_resources(resolved_home, extra_disk_paths=eff_extra)

    sections = {
        "toolchains": toolchains,
        "tailscale": tailscale,
        "t3_code": t3_code,
        "gemproxy": gemproxy,
        "skills_and_memory": skills,
        "host_resources": resources,
    }
    statuses = [sec["status"] for sec in sections.values()]
    overall = "fail" if "fail" in statuses else ("warn" if "warn" in statuses else "ok")

    recommendations: list[str] = []
    if not t3_code.get("linked_environments_enabled"):
        recommendations.append(
            "Enable Settings -> Labs -> Linked environments (linkedEnvironmentsEnabled: true in ~/.t3/userdata/settings.json)."
        )
    if not tailscale.get("installed") or tailscale.get("backend_state") != "Running":
        recommendations.append(
            "Run tailscale up --unattended and disable node key expiry in the Tailscale admin console."
        )
    elif not tailscale.get("key_expiry_disabled"):
        recommendations.append(
            "Disable Tailscale node key expiry (or assign an ACL tag) so 24/7 sessions do not drop after 180 days."
        )
    if gemproxy.get("health_status") != "ready":
        recommendations.append(
            f"Start gemproxy.py serve and verify http://127.0.0.1:{eff_port}/health returns status ready."
        )
    if skills.get("core_skills_missing"):
        recommendations.append(
            "Install core skills with setup.ps1 -InstallSkills before launching parallel swarms."
        )

    return {
        "schema_version": "1.0",
        "read_only": True,
        "platform": sys.platform,
        "overall_status": overall,
        "sections": sections,
        "recommendations": recommendations,
    }


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="preflight_audit.py",
        description="Read-only readiness auditor for always-on-t3-kit hosts.",
    )
    p.add_argument("--config", type=Path, default=None, help="Optional path to config.toml.")
    p.add_argument("--home", type=Path, default=None, help="Override home directory for testing.")
    p.add_argument("--port", type=int, default=None, help="Override gemproxy port (default from config or 48765).")
    p.add_argument(
        "--extra-disk-paths",
        nargs="*",
        type=Path,
        default=None,
        help="Additional volume paths to monitor for free disk space.",
    )
    p.add_argument("--output", type=Path, default=None, help="Optional file path to write JSON report.")
    p.add_argument("--json", action="store_true", help="Print full JSON report to stdout.")
    p.add_argument("--strict", action="store_true", help="Exit non-zero on warn as well as fail.")
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    cfg = load_config(args.config)
    report = run_preflight_audit(
        home_dir=args.home,
        proxy_port=args.port,
        extra_disk_paths=args.extra_disk_paths,
        kit_config=cfg,
    )
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"[preflight] overall={report['overall_status']} platform={report['platform']}")
        for name, sec in report["sections"].items():
            print(f"  - {name}: {sec['status']}")
        for rec in report["recommendations"]:
            print(f"  * action: {rec}")
    if report["overall_status"] == "fail":
        return 1
    if args.strict and report["overall_status"] != "ok":
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
