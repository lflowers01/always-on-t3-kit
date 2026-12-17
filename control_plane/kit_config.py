"""Shared configuration loader for always-on-t3-kit.

Resolution order (highest precedence first):
1. Explicit ``T3_KIT_*`` environment variables.
2. Config file at ``T3_KIT_CONFIG`` env var, ``~/.always-on-t3/config.toml``, or ``./config.toml``.
3. Portable ``Path.home()`` defaults.
"""

from __future__ import annotations

import os
import socket
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

DEFAULT_CONFIG_PATH = Path.home() / ".always-on-t3" / "config.toml"
REPO_ROOT = Path(__file__).resolve().parent.parent


def expand_path(value: str | Path | None, default: Path | None = None) -> Path:
    """Expand ``~`` and environment variables in a path string."""
    if value is None or str(value).strip() == "":
        return (default or Path.home()).expanduser()
    raw = os.path.expandvars(str(value).strip())
    return Path(raw).expanduser()


def _load_toml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    with path.open("rb") as fh:
        data = tomllib.load(fh)
    return data if isinstance(data, dict) else {}


def resolve_config_path(explicit: str | Path | None = None) -> Path:
    """Return the first existing config file path, or ``DEFAULT_CONFIG_PATH``."""
    candidates: list[Path] = []
    if explicit:
        candidates.append(expand_path(explicit))
    env_path = os.environ.get("T3_KIT_CONFIG", "").strip()
    if env_path:
        candidates.append(expand_path(env_path))
    candidates.append(DEFAULT_CONFIG_PATH)
    candidates.append(REPO_ROOT / "config.toml")
    for cand in candidates:
        if cand.is_file():
            return cand
    return candidates[0]


def extract_config_arg(argv_list: Sequence[str]) -> str | None:
    """Extract the first ``--config <path>`` or ``--config=<path>`` before ``--``."""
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


@dataclass(frozen=True)
class KitConfig:
    """Normalized runtime configuration for all always-on-t3-kit modules."""

    mode: str = "always-on-server"
    operator_name: str = "Operator"
    operator_handle: str = "operator"
    host_name: str = field(default_factory=lambda: socket.gethostname() or "local-host")
    workspace_root: Path = field(default_factory=lambda: Path.home() / "work")
    kit_root: Path = field(default_factory=lambda: REPO_ROOT)

    t3_data_dir: Path = field(default_factory=lambda: Path.home() / ".t3" / "userdata")
    t3_state_db: Path = field(default_factory=lambda: Path.home() / ".t3" / "userdata" / "statev2.sqlite")
    t3_env_id_path: Path = field(default_factory=lambda: Path.home() / ".t3" / "userdata" / "environment-id")
    t3_server_url: str = "http://127.0.0.1:3773"
    t3_server_port: int = 3773
    t3_runner_cmd: Path = field(default_factory=lambda: Path.home() / ".t3" / "bin" / "run-t3-server.cmd")
    t3_server_task_name: str = "AlwaysOnT3-Server"
    watchdog_task_name: str = "AlwaysOnT3-Watchdog"
    ui_retire_task_name: str = "AlwaysOnT3-UiIdleRetire"
    alert_thread_id: str = ""

    provider_name: str = "emulated_antigravity"
    gemproxy_url: str = "http://127.0.0.1:48765"
    gemproxy_fast_url: str = ""
    connector_install_dir: Path = field(
        default_factory=lambda: Path.home() / "AppData" / "Local" / "EmulatedAntigravity"
    )

    ntfy_url: str = ""
    tailscale_ip: str = ""
    magic_dns: str = ""

    peer_name: str = ""
    peer_host: str = ""
    peer_user: str = ""
    peer_ssh_key: str = ""
    peer_remote_sync_root: str = ""
    peer_remote_state_db: str = ""
    peer_remote_env_id_path: str = ""

    browser_enabled: bool = False
    browser_cdp_port: int = 9222
    browser_root_dir: Path = field(default_factory=lambda: REPO_ROOT / "browser")

    visualizer_enabled: bool = True
    visualizer_port: int = 8448
    visualizer_task_name: str = "AlwaysOnT3-Visualizer"
    visualizer_master_root_thread_id: str = ""

    protected_title_patterns: tuple[str, ...] = ("do not disturb", "do_not_disturb", "pinned")
    extra_disk_paths: tuple[str, ...] = ()
    config_path: Path = field(default_factory=lambda: DEFAULT_CONFIG_PATH)

    @property
    def runtime_dir(self) -> Path:
        return self.kit_root / "runtime"

    @property
    def watchdog_status_path(self) -> Path:
        return self.runtime_dir / "watchdog_status.json"

    @property
    def boss_db_path(self) -> Path:
        return self.runtime_dir / "boss_state.sqlite3"

    @property
    def goals_md_path(self) -> Path:
        return self.workspace_root / "GOALS.md"


def _env_str(key: str, fallback: str) -> str:
    val = os.environ.get(key)
    return val.strip() if val is not None and val.strip() != "" else fallback


def _env_int(key: str, fallback: int) -> int:
    val = os.environ.get(key, "").strip()
    if not val:
        return fallback
    try:
        return int(val)
    except ValueError:
        return fallback


def _env_bool(key: str, fallback: bool) -> bool:
    val = os.environ.get(key, "").strip().lower()
    if val in {"1", "true", "yes", "on"}:
        return True
    if val in {"0", "false", "no", "off"}:
        return False
    return fallback


def load_config(config_path: str | Path | None = None) -> KitConfig:
    """Load ``KitConfig`` from TOML + environment overrides."""
    cfg_file = resolve_config_path(config_path)
    raw = _load_toml(cfg_file)

    kit = raw.get("kit", {}) if isinstance(raw.get("kit"), dict) else {}
    t3 = raw.get("t3", {}) if isinstance(raw.get("t3"), dict) else {}
    conn = raw.get("connector", {}) if isinstance(raw.get("connector"), dict) else {}
    notif = raw.get("notifications", {}) if isinstance(raw.get("notifications"), dict) else {}
    net = raw.get("network", {}) if isinstance(raw.get("network"), dict) else {}
    peer = raw.get("peer", {}) if isinstance(raw.get("peer"), dict) else {}
    browser = raw.get("browser", {}) if isinstance(raw.get("browser"), dict) else {}
    vis = raw.get("visualizer", {}) if isinstance(raw.get("visualizer"), dict) else {}
    guards = raw.get("guards", {}) if isinstance(raw.get("guards"), dict) else {}

    default_host = socket.gethostname() or "local-host"
    t3_data_dir = expand_path(
        _env_str("T3_KIT_T3_DATA_DIR", str(t3.get("data_dir", ""))),
        Path.home() / ".t3" / "userdata",
    )
    t3_state_db = expand_path(
        os.environ.get("T3_STATE_DB") or _env_str("T3_KIT_T3_STATE_DB", str(t3.get("state_db", ""))),
        t3_data_dir / "statev2.sqlite",
    )
    t3_env_id_path = expand_path(
        os.environ.get("T3_ENV_ID_PATH") or _env_str("T3_KIT_T3_ENV_ID_PATH", str(t3.get("env_id_path", ""))),
        t3_data_dir / "environment-id",
    )

    patterns_raw = guards.get("protected_title_patterns")
    if isinstance(patterns_raw, list) and all(isinstance(p, str) for p in patterns_raw):
        patterns = tuple(p for p in patterns_raw if p.strip())
    else:
        patterns = ("do not disturb", "do_not_disturb", "pinned")

    extra_disks_raw = guards.get("extra_disk_paths")
    if isinstance(extra_disks_raw, list) and all(isinstance(p, str) for p in extra_disks_raw):
        extra_disks = tuple(p for p in extra_disks_raw if p.strip())
    else:
        extra_disks = ()

    return KitConfig(
        mode=_env_str("T3_KIT_MODE", str(kit.get("mode", "always-on-server"))),
        operator_name=_env_str("T3_KIT_OPERATOR_NAME", str(kit.get("operator_name", "Operator"))),
        operator_handle=_env_str("T3_KIT_OPERATOR_HANDLE", str(kit.get("operator_handle", "operator"))),
        host_name=_env_str("T3_KIT_HOST_NAME", str(kit.get("host_name", default_host))),
        workspace_root=expand_path(
            _env_str("T3_KIT_WORKSPACE_ROOT", str(kit.get("workspace_root", ""))),
            Path.home() / "work",
        ),
        kit_root=expand_path(
            _env_str("T3_KIT_ROOT", str(kit.get("kit_root", ""))),
            REPO_ROOT,
        ),
        t3_data_dir=t3_data_dir,
        t3_state_db=t3_state_db,
        t3_env_id_path=t3_env_id_path,
        t3_server_url=_env_str("T3_KIT_T3_URL", str(t3.get("server_url", "http://127.0.0.1:3773"))),
        t3_server_port=_env_int("T3_KIT_T3_PORT", int(t3.get("server_port", 3773))),
        t3_runner_cmd=expand_path(
            _env_str("T3_KIT_T3_RUNNER_CMD", str(t3.get("runner_cmd", ""))),
            Path.home() / ".t3" / "bin" / "run-t3-server.cmd",
        ),
        t3_server_task_name=_env_str("T3_KIT_SERVER_TASK", str(t3.get("server_task_name", "AlwaysOnT3-Server"))),
        watchdog_task_name=_env_str("T3_KIT_WATCHDOG_TASK", str(t3.get("watchdog_task_name", "AlwaysOnT3-Watchdog"))),
        ui_retire_task_name=_env_str("T3_KIT_UI_RETIRE_TASK", str(t3.get("ui_retire_task_name", "AlwaysOnT3-UiIdleRetire"))),
        alert_thread_id=_env_str("T3_KIT_ALERT_THREAD_ID", str(t3.get("alert_thread_id", ""))),
        provider_name=_env_str("T3_KIT_PROVIDER_NAME", str(conn.get("provider_name", "emulated_antigravity"))),
        gemproxy_url=_env_str(
            "GEMPROXY_URL",
            _env_str("T3_KIT_GEMPROXY_URL", str(conn.get("gemproxy_url", "http://127.0.0.1:48765"))),
        ),
        gemproxy_fast_url=_env_str("T3_KIT_GEMPROXY_FAST_URL", str(conn.get("gemproxy_fast_url", ""))),
        connector_install_dir=expand_path(
            _env_str("T3_KIT_CONNECTOR_DIR", str(conn.get("install_dir", ""))),
            Path.home() / "AppData" / "Local" / "EmulatedAntigravity",
        ),
        ntfy_url=_env_str("NTFY_URL", _env_str("T3_KIT_NTFY_URL", str(notif.get("ntfy_url", "")))),
        tailscale_ip=_env_str("T3_KIT_TAILSCALE_IP", str(net.get("tailscale_ip", ""))),
        magic_dns=_env_str("T3_KIT_MAGIC_DNS", str(net.get("magic_dns", ""))),
        peer_name=_env_str("T3_KIT_PEER_NAME", str(peer.get("name", ""))),
        peer_host=_env_str("T3_KIT_PEER_HOST", str(peer.get("host", ""))),
        peer_user=_env_str("T3_KIT_PEER_USER", str(peer.get("user", ""))),
        peer_ssh_key=_env_str("T3_KIT_PEER_SSH_KEY", str(peer.get("ssh_key", ""))),
        peer_remote_sync_root=_env_str("T3_KIT_PEER_SYNC_ROOT", str(peer.get("remote_sync_root", ""))),
        peer_remote_state_db=_env_str("T3_KIT_PEER_STATE_DB", str(peer.get("remote_state_db", ""))),
        peer_remote_env_id_path=_env_str("T3_KIT_PEER_ENV_ID_PATH", str(peer.get("remote_env_id_path", ""))),
        browser_enabled=_env_bool("T3_KIT_BROWSER_ENABLED", bool(browser.get("enabled", False))),
        browser_cdp_port=_env_int("T3_KIT_BROWSER_PORT", int(browser.get("cdp_port", 9222))),
        browser_root_dir=expand_path(
            _env_str("T3_KIT_BROWSER_ROOT", str(browser.get("root_dir", ""))),
            REPO_ROOT / "browser",
        ),
        visualizer_enabled=_env_bool("T3_KIT_VISUALIZER_ENABLED", bool(vis.get("enabled", True))),
        visualizer_port=_env_int("T3_KIT_VISUALIZER_PORT", int(vis.get("port", 8448))),
        visualizer_task_name=_env_str("T3_KIT_VISUALIZER_TASK", str(vis.get("task_name", "AlwaysOnT3-Visualizer"))),
        visualizer_master_root_thread_id=_env_str(
            "T3_KIT_MASTER_ROOT_THREAD_ID",
            str(vis.get("master_root_thread_id", "")),
        ),
        protected_title_patterns=patterns,
        extra_disk_paths=extra_disks,
        config_path=cfg_file,
    )
