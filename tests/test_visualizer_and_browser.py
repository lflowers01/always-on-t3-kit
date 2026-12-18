"""Unit and integration tests for visualizer/ and browser/ modules.

All fixtures are 100% synthetic (temporary SQLite DBs, mock executors, local
loopback HTTP/SSE servers, and temp config files).
"""

from __future__ import annotations

import base64
import gzip
import http.client
import json
import re
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
VISUALIZER_DIR = REPO_ROOT / "visualizer"
BROWSER_DIR = REPO_ROOT / "browser"
for _p in (str(REPO_ROOT), str(VISUALIZER_DIR), str(BROWSER_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import browser_ctl  # noqa: E402
import remote_poller  # noqa: E402
import server as vis_server  # noqa: E402
import snapshot_hub  # noqa: E402
import state_reader  # noqa: E402
from control_plane.kit_config import KitConfig  # noqa: E402


def _create_synthetic_t3_db(db_path: Path) -> None:
    """Create a minimal read-only-compatible T3 statev2.sqlite schema."""
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(
            """
            CREATE TABLE projection_projects (
                project_id TEXT PRIMARY KEY,
                title TEXT,
                workspace_root TEXT,
                pinned_at TEXT,
                archived_at TEXT,
                deleted_at TEXT,
                updated_at TEXT
            );
            CREATE TABLE projection_threads (
                thread_id TEXT PRIMARY KEY,
                project_id TEXT,
                title TEXT,
                branch TEXT,
                worktree_path TEXT,
                interaction_mode TEXT,
                pinned_at TEXT,
                archived_at TEXT,
                settled_at TEXT,
                unsettled_at TEXT,
                settled_override TEXT,
                snoozed_at TEXT,
                snoozed_until TEXT,
                deleted_at TEXT,
                pending_approval_count INTEGER DEFAULT 0,
                pending_user_input_count INTEGER DEFAULT 0,
                created_at TEXT,
                updated_at TEXT
            );
            CREATE TABLE orchestration_v2_projection_runs (
                run_id TEXT PRIMARY KEY,
                thread_id TEXT,
                ordinal INTEGER,
                status TEXT,
                provider TEXT,
                requested_at TEXT,
                completed_at TEXT,
                payload_json TEXT
            );
            CREATE TABLE orchestration_v2_projection_subagents (
                subagent_id TEXT PRIMARY KEY,
                thread_id TEXT,
                child_thread_id TEXT,
                provider TEXT,
                origin TEXT,
                status TEXT,
                started_at TEXT,
                completed_at TEXT,
                updated_at TEXT,
                payload_json TEXT
            );
            CREATE TABLE orchestration_v2_projection_messages (
                message_id TEXT PRIMARY KEY,
                thread_id TEXT,
                role TEXT,
                search_text TEXT,
                payload_json TEXT,
                created_at TEXT
            );
            """
        )
        conn.execute(
            "INSERT INTO projection_projects VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("proj-alpha", "Alpha Service", "/workspace/alpha", None, None, None, "2026-12-16T01:00:00Z"),
        )
        conn.execute(
            "INSERT INTO projection_threads VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "thread-root",
                "proj-alpha",
                "Coordinator",
                "main",
                "/workspace/alpha",
                "default",
                "2026-12-16T00:00:00Z",
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                0,
                0,
                "2026-12-16T00:00:00Z",
                "2026-12-16T01:00:00Z",
            ),
        )
        conn.execute(
            "INSERT INTO projection_threads VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "thread-worker",
                "proj-alpha",
                "Build API",
                "feat/api",
                "/workspace/alpha",
                "default",
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                0,
                0,
                "2026-12-16T00:30:00Z",
                "2026-12-16T01:05:00Z",
            ),
        )
        conn.execute(
            "INSERT INTO orchestration_v2_projection_runs VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "run-1",
                "thread-worker",
                1,
                "running",
                "emulated_antigravity",
                "2026-12-16T01:00:00Z",
                None,
                json.dumps({"modelSelection": {"model": "demo-model", "provider": "demo-provider"}}),
            ),
        )
        conn.execute(
            "INSERT INTO orchestration_v2_projection_subagents VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "sub-1",
                "thread-worker",
                None,
                "emulated_antigravity",
                "Verifier",
                "completed",
                "2026-12-16T01:01:00Z",
                "2026-12-16T01:02:00Z",
                "2026-12-16T01:02:00Z",
                json.dumps({"title": "Unit Verifier", "executedModel": "demo-fast"}),
            ),
        )
        conn.execute(
            "INSERT INTO orchestration_v2_projection_messages VALUES (?, ?, ?, ?, ?, ?)",
            (
                "msg-1",
                "thread-worker",
                "assistant",
                "Working with token Bearer abcdefgh12345678 and api_key=supersecret123",
                "{}",
                "2026-12-16T01:05:00Z",
            ),
        )
        conn.commit()
    finally:
        conn.close()


def test_state_reader_snapshot_and_redaction(tmp_path: Path) -> None:
    db_path = tmp_path / "statev2.sqlite"
    _create_synthetic_t3_db(db_path)
    env_path = tmp_path / "environment-id"
    env_path.write_text("env-demo-001\n", encoding="utf-8")
    watchdog_path = tmp_path / "watchdog_status.json"
    watchdog_path.write_text(
        json.dumps({"ram_pct": 42.5, "pressure_band": "normal", "avail_ram_gb": 18.2}),
        encoding="utf-8",
    )

    snap = state_reader.read_machine_snapshot(
        db_path=db_path,
        machine="local",
        machine_label="alpha-host",
        master_root_thread_id="thread-root",
        watchdog_path=watchdog_path,
        env_id_path=env_path,
    )
    assert snap["online"] is True
    assert snap["machine"] == "local"
    assert snap["environment_id"] == "env-demo-001"
    assert snap["root_id"] == "thread-root"
    assert snap["host_status"]["ram_pct"] == 42.5
    assert snap["stats"]["total_projects"] == 1
    assert snap["stats"]["total_threads"] == 1
    assert snap["stats"]["total_subagents"] == 1

    nodes_by_id = {n["id"]: n for n in snap["nodes"]}
    worker = nodes_by_id["thread-worker"]
    assert worker["status"] == "running"
    assert worker["t3_link"] == "t3-thread://v2/env-demo-001/thread-worker"
    assert "abcdefgh12345678" not in worker["snippet"]
    assert "supersecret123" not in worker["snippet"]
    assert "[REDACTED]" in worker["snippet"]

    missing = state_reader.read_machine_snapshot(db_path=tmp_path / "missing.sqlite", machine="local", machine_label="alpha-host")
    assert missing["online"] is False
    assert "Failed to read SQLite DB" in (missing["error"] or "")


def test_remote_poller_encode_decode_and_degrade() -> None:
    sample_snap: dict[str, Any] = {
        "machine": "peer",
        "environment_id": "env-peer-1",
        "online": True,
        "error": None,
        "generated_at": "2026-12-16T01:10:00Z",
        "host_status": {"online": True, "ram_pct": 30, "pressure_band": "normal"},
        "root_id": "root:peer",
        "projects": [],
        "nodes": [
            {
                "id": "root:peer",
                "raw_id": "root:peer",
                "machine": "peer",
                "kind": "root",
                "title": "beta-peer",
                "status": "idle",
                "parent_id": None,
                "depth": 0,
                "child_count": 0,
                "archived": False,
            }
        ],
        "edges": [],
        "stats": {"total_nodes": 1, "running": 0, "waiting": 0},
    }
    encoded = base64.b64encode(gzip.compress(json.dumps(sample_snap).encode("utf-8"))).decode("ascii")

    calls = {"n": 0}

    def _fake_exec(_cmd: list[str], _script: str, _timeout: float) -> tuple[int, str, str]:
        calls["n"] += 1
        if calls["n"] == 1:
            return 0, encoded, ""
        return 255, "", "ssh: connect timed out"

    poller = remote_poller.RemotePoller(
        host="198.51.100.9",
        user="operator",
        machine_id="peer",
        machine_label="beta-peer",
        executor=_fake_exec,
    )
    cmd = poller.build_ssh_command()
    assert "operator@198.51.100.9" in cmd

    online_snap = poller.poll_once()
    assert online_snap["online"] is True
    assert online_snap["machine"] == "peer"
    assert online_snap["last_seen_at"] == "2026-12-16T01:10:00Z"

    degraded_snap = poller.poll_once()
    assert degraded_snap["online"] is False
    assert degraded_snap["last_seen_at"] == "2026-12-16T01:10:00Z"
    assert "beta-peer offline or asleep" in (degraded_snap["error"] or "")


def test_snapshot_hub_single_and_peer_configs(tmp_path: Path) -> None:
    db_path = tmp_path / "statev2.sqlite"
    _create_synthetic_t3_db(db_path)

    single_cfg = KitConfig(
        host_name="solo-node",
        t3_state_db=db_path,
        t3_env_id_path=tmp_path / "env-id",
        peer_host="",
        peer_user="",
    )
    hub_single = snapshot_hub.SnapshotHub(config=single_cfg, enable_remote=True)
    cfg_payload = hub_single.get_config()
    assert cfg_payload["has_peer"] is False
    assert [m["id"] for m in cfg_payload["machines"]] == ["local"]
    assert cfg_payload["machines"][0]["label"] == "solo-node"
    with pytest.raises(ValueError):
        hub_single.get_snapshot("peer")

    fake_poller = remote_poller.RemotePoller(
        host="198.51.100.10",
        user="operator",
        machine_id="peer",
        machine_label="peer-node",
        executor=lambda _c, _s, _t: (255, "", "offline"),
    )
    hub_dual = snapshot_hub.SnapshotHub(
        config=single_cfg,
        remote_poller=fake_poller,
        enable_remote=True,
    )
    dual_cfg = hub_dual.get_config()
    assert dual_cfg["has_peer"] is True
    assert [m["id"] for m in dual_cfg["machines"]] == ["local", "peer", "all"]
    all_snap = hub_dual.get_snapshot("all")
    assert all_snap["root_id"] == "root:all"
    assert set(all_snap["machines"].keys()) == {"local", "peer"}


def test_visualizer_server_http_and_sse(tmp_path: Path) -> None:
    db_path = tmp_path / "statev2.sqlite"
    _create_synthetic_t3_db(db_path)
    cfg = KitConfig(
        host_name="test-host",
        t3_state_db=db_path,
        t3_env_id_path=tmp_path / "env-id",
        peer_host="",
        peer_user="",
    )
    hub = snapshot_hub.SnapshotHub(config=cfg, enable_remote=False)
    app_state = vis_server.AppState(
        hub=hub,
        static_dir=VISUALIZER_DIR / "static",
        hosts=["127.0.0.1"],
        port=0,
        sse_ping_interval=1.0,
    )
    with vis_server.create_servers(["127.0.0.1"], 0, app_state) as srv:
        host, port = srv.bound_addresses[0]

        conn = http.client.HTTPConnection(host, port, timeout=5)
        conn.request("GET", "/api/config")
        resp = conn.getresponse()
        assert resp.status == 200
        cfg_data = json.loads(resp.read().decode("utf-8"))
        assert cfg_data["ok"] is True
        assert cfg_data["default_machine"] == "local"
        assert cfg_data["machines"] == [{"id": "local", "label": "test-host", "kind": "local"}]
        conn.close()

        conn = http.client.HTTPConnection(host, port, timeout=5)
        conn.request("GET", "/api/snapshot?machine=local")
        resp = conn.getresponse()
        assert resp.status == 200
        snap_data = json.loads(resp.read().decode("utf-8"))
        assert snap_data["machine"] == "local"
        assert snap_data["online"] is True
        conn.close()

        conn = http.client.HTTPConnection(host, port, timeout=5)
        conn.request("GET", "/api/snapshot?machine=invalid")
        resp = conn.getresponse()
        assert resp.status == 400
        resp.read()
        conn.close()

        conn = http.client.HTTPConnection(host, port, timeout=5)
        conn.request("POST", "/api/snapshot")
        resp = conn.getresponse()
        assert resp.status == 405
        resp.read()
        conn.close()

        conn = http.client.HTTPConnection(host, port, timeout=5)
        conn.request("GET", "/api/events?machine=local")
        resp = conn.getresponse()
        assert resp.status == 200
        assert "text/event-stream" in (resp.getheader("Content-Type") or "")
        line1 = resp.readline().decode("utf-8").strip()
        line2 = resp.readline().decode("utf-8").strip()
        assert line1 == "event: snapshot"
        assert line2.startswith("data: ")
        sse_payload = json.loads(line2[len("data: ") :])
        assert sse_payload["machine"] == "local"
        conn.close()


def test_server_bind_host_validation() -> None:
    assert vis_server.validate_bind_host("127.0.0.1") == "127.0.0.1"
    cgnat_ip = ".".join(("100", "64", "1", "2"))
    assert vis_server.validate_bind_host(cgnat_ip) == cgnat_ip
    with pytest.raises(ValueError):
        vis_server.validate_bind_host("0.0.0.0")
    with pytest.raises(ValueError):
        vis_server.validate_bind_host("192.168.1.10")


def test_browser_ctl_helpers_and_accounts_config(tmp_path: Path) -> None:
    assert browser_ctl.validate_loopback_host("127.0.0.1") == "127.0.0.1"
    with pytest.raises(browser_ctl.BrowserCtlError):
        browser_ctl.validate_loopback_host("0.0.0.0")

    safe_profile = tmp_path / "warm-profile"
    assert browser_ctl.validate_profile_dir(safe_profile) == safe_profile.resolve()
    with pytest.raises(browser_ctl.BrowserCtlError):
        browser_ctl.validate_profile_dir(tmp_path / "EmulatedAntigravity" / "profile")

    # Missing accounts.json yields empty list (no personal hardcoded defaults)
    assert browser_ctl.load_account_checks(tmp_path / "missing.json") == []

    # Valid accounts.example.json loads cleanly
    example_checks = browser_ctl.load_account_checks(BROWSER_DIR / "accounts.example.json")
    assert len(example_checks) >= 1
    assert all("name" in item and "url" in item for item in example_checks)

    # Gate detection and account state classification
    captcha_gate = browser_ctl.detect_gate(
        "https://challenges.cloudflare.com/turnstile",
        "Just a moment...",
        "Verify you are human",
    )
    assert captcha_gate["blocked"] is True
    assert captcha_gate["kind"] == "captcha"
    assert captcha_gate["handoff"]["mode"] == "login-gui"

    spec = {
        "name": "github",
        "url": "https://github.com/settings/profile",
        "signed_out_url_patterns": ["github.com/login"],
        "signed_in_url_patterns": ["github.com/settings/profile"],
        "signed_out_text_patterns": ["sign in to github"],
        "signed_in_text_patterns": ["public profile"],
    }
    signed_in = browser_ctl.classify_account_state(
        spec,
        "https://github.com/settings/profile",
        "Your Profile",
        "Public profile settings",
    )
    assert signed_in["state"] == "signed_in"
    assert signed_in["signed_in"] is True

    signed_out = browser_ctl.classify_account_state(
        spec,
        "https://github.com/login",
        "Sign in to GitHub",
        "Sign in to GitHub",
    )
    assert signed_out["state"] == "signed_out"
    assert signed_out["signed_in"] is False

    # CLI parser no longer exposes vault/lease commands
    parser = browser_ctl.build_parser(json_mode=True)
    with pytest.raises(browser_ctl.BrowserCtlError):
        parser.parse_args(["lease-snapshot", "https://example.com"])

    # Legacy boss-browser branding replaced and dead stubs removed
    assert "always-on-t3-browser" in browser_ctl.DOCS_ANNOTATE_INIT_SCRIPT
    assert "boss-browser" not in browser_ctl.DOCS_ANNOTATE_INIT_SCRIPT
    assert not hasattr(browser_ctl, "_resolve_session_tab_id")


def test_visualizer_server_config_and_default_port(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("T3_KIT_VISUALIZER_PORT", raising=False)
    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text(
        '[visualizer]\nport = 8555\n\n[network]\ntailscale_ip = "100.64.0.1"\n',
        encoding="utf-8",
    )
    parser = vis_server.build_arg_parser()
    parsed_default = parser.parse_args(["--config", str(cfg_file)])
    assert parsed_default.config == cfg_file
    assert parsed_default.port is None

    loaded_cfg = vis_server._load_kit_config(parsed_default.config)
    assert loaded_cfg is not None
    assert vis_server.resolve_port(parsed_default.port, config=loaded_cfg) == 8555
    assert vis_server.resolve_port(8666, config=loaded_cfg) == 8666

    ts_info = vis_server._load_config_tailscale(cfg_file)
    assert ts_info == {"tailscale_ip": "100.64.0.1"}


def test_install_scheduled_task_ps1_ast_and_dry_run(tmp_path: Path) -> None:
    script_path = VISUALIZER_DIR / "scripts" / "install_scheduled_task.ps1"
    script_text = script_path.read_text(encoding="utf-8")
    assert "-RunLevel Limited" in script_text
    assert "-RunLevel Highest" not in script_text

    pwsh = shutil.which("pwsh") or shutil.which("powershell")
    if not pwsh:
        pytest.skip("PowerShell not available in test environment")

    ast_cmd = (
        "$tokens=$null; $errors=$null; "
        f"[System.Management.Automation.Language.Parser]::ParseFile('{script_path.as_posix()}', [ref]$tokens, [ref]$errors) | Out-Null; "
        "if ($errors) { $errors | ForEach-Object { $_.Message }; exit 1 }"
    )
    ast_proc = subprocess.run([pwsh, "-NoProfile", "-Command", ast_cmd], capture_output=True, text=True, check=False)
    assert ast_proc.returncode == 0, ast_proc.stderr + ast_proc.stdout

    fake_cfg = tmp_path / "config.toml"
    dry_proc = subprocess.run(
        [
            pwsh,
            "-NoProfile",
            "-File",
            str(script_path),
            "-DryRun",
            "-Port",
            "8499",
            "-ConfigPath",
            str(fake_cfg),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert dry_proc.returncode == 0, dry_proc.stderr + dry_proc.stdout
    payload = json.loads(dry_proc.stdout)
    assert payload["ok"] is True
    assert payload["dry_run"] is True
    assert payload["run_level"] == "Limited"
    assert payload["port"] == 8499
    assert payload["config_path"] == str(fake_cfg)
    assert "--config" in payload["arguments"]


def test_browser_ctl_config_defaults_and_ipv6_loopback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        "T3_KIT_BROWSER_ROOT",
        "T3_KIT_BROWSER_PORT",
        "T3_KIT_BROWSER_PROFILE",
        "T3_KIT_BROWSER_STATE",
        "T3_KIT_BROWSER_ACCOUNTS",
        "T3_KIT_BROWSER_SCREENSHOTS",
        "BOSS_BROWSER_ROOT",
        "BOSS_BROWSER_PORT",
        "BOSS_BROWSER_PROFILE",
        "BOSS_BROWSER_STATE",
        "BOSS_BROWSER_ACCOUNTS",
        "BOSS_BROWSER_SCREENSHOTS",
    ):
        monkeypatch.delenv(var, raising=False)

    custom_root = tmp_path / "custom-browser"
    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text(
        f'[browser]\ncdp_port = 9333\nroot_dir = "{custom_root.as_posix()}"\n',
        encoding="utf-8",
    )

    defaults = browser_ctl.resolve_browser_defaults(cfg_file)
    assert defaults["cdp_port"] == 9333
    assert defaults["root_dir"] == custom_root
    assert defaults["profile_dir"] == custom_root / "profile"
    assert defaults["state_file"] == custom_root / "state.json"

    # T3_KIT_BROWSER_* takes precedence over BOSS_BROWSER_* and config.toml
    env_root = tmp_path / "env-browser"
    monkeypatch.setenv("BOSS_BROWSER_PORT", "9444")
    monkeypatch.setenv("T3_KIT_BROWSER_PORT", "9555")
    monkeypatch.setenv("T3_KIT_BROWSER_ROOT", str(env_root))
    env_defaults = browser_ctl.resolve_browser_defaults(cfg_file)
    assert env_defaults["cdp_port"] == 9555
    assert env_defaults["root_dir"] == env_root

    # IPv6 loopback URL and Host header formatting
    assert browser_ctl.format_host_port("127.0.0.1", 9222) == "127.0.0.1:9222"
    assert browser_ctl.format_host_port("::1", 9222) == "[::1]:9222"
    assert browser_ctl.format_host_port("[::1]", 9222) == "[::1]:9222"

    seen_urls: list[str] = []

    class _FakeResp:
        status = 200

        def __enter__(self) -> "_FakeResp":
            return self

        def __exit__(self, *_a: Any) -> None:
            return None

        def read(self) -> bytes:
            return b'{"Browser":"Test"}'

    def _fake_open(req: Any, timeout: float = 2.0) -> _FakeResp:
        _ = timeout
        seen_urls.append(req.full_url)
        return _FakeResp()

    monkeypatch.setattr(browser_ctl._NO_PROXY_OPENER, "open", _fake_open)
    assert browser_ctl.cdp_http_json("::1", 9222, "/json/version") == {"Browser": "Test"}
    assert browser_ctl.cdp_close_tab_http("::1", 9222, "tab-1") is True
    assert seen_urls == [
        "http://[::1]:9222/json/version",
        "http://[::1]:9222/json/close/tab-1",
    ]


def test_state_reader_propagates_ancestor_settled_and_archived_to_subagents(tmp_path: Path) -> None:
    db_path = tmp_path / "statev2.sqlite"
    _create_synthetic_t3_db(db_path)
    conn = sqlite3.connect(str(db_path))
    try:
        # Settled parent thread with a completed subagent child, a grandchild subagent, and a still-running subagent
        conn.execute(
            "INSERT INTO projection_threads VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "thread-settled-parent",
                "proj-alpha",
                "Settled Task",
                "main",
                "/workspace/alpha",
                "default",
                None,
                None,
                "2026-12-16T02:00:00Z",
                None,
                "settled",
                None,
                None,
                None,
                0,
                0,
                "2026-12-16T01:00:00Z",
                "2026-12-16T02:00:00Z",
            ),
        )
        conn.execute(
            "INSERT INTO projection_threads VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "thread:subagent:orphan-done",
                "proj-alpha",
                "Orphan Completed Subagent",
                "main",
                "/workspace/alpha",
                "default",
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                0,
                0,
                "2026-12-16T01:05:00Z",
                "2026-12-16T01:30:00Z",
            ),
        )
        conn.execute(
            "INSERT INTO projection_threads VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "thread:subagent:orphan-grandchild",
                "proj-alpha",
                "Orphan Grandchild Subagent",
                "main",
                "/workspace/alpha",
                "default",
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                0,
                0,
                "2026-12-16T01:06:00Z",
                "2026-12-16T01:25:00Z",
            ),
        )
        conn.execute(
            "INSERT INTO projection_threads VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "thread:subagent:still-running",
                "proj-alpha",
                "Active Subagent Under Settled Parent",
                "main",
                "/workspace/alpha",
                "default",
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                0,
                0,
                "2026-12-16T01:10:00Z",
                "2026-12-16T02:05:00Z",
            ),
        )
        # Archived parent thread with a completed subagent child
        conn.execute(
            "INSERT INTO projection_threads VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "thread-archived-parent",
                "proj-alpha",
                "Archived Task",
                "main",
                "/workspace/alpha",
                "default",
                None,
                "2026-12-16T02:00:00Z",
                None,
                None,
                None,
                None,
                None,
                None,
                0,
                0,
                "2026-12-16T01:00:00Z",
                "2026-12-16T02:00:00Z",
            ),
        )
        conn.execute(
            "INSERT INTO projection_threads VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "thread:subagent:archived-child",
                "proj-alpha",
                "Archived Parent Subagent",
                "main",
                "/workspace/alpha",
                "default",
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                0,
                0,
                "2026-12-16T01:05:00Z",
                "2026-12-16T01:20:00Z",
            ),
        )
        conn.executemany(
            "INSERT INTO orchestration_v2_projection_subagents VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    "sub-link-1",
                    "thread-settled-parent",
                    "thread:subagent:orphan-done",
                    "emulated_antigravity",
                    "Worker",
                    "completed",
                    "2026-12-16T01:05:00Z",
                    "2026-12-16T01:30:00Z",
                    "2026-12-16T01:30:00Z",
                    "{}",
                ),
                (
                    "sub-link-2",
                    "thread:subagent:orphan-done",
                    "thread:subagent:orphan-grandchild",
                    "emulated_antigravity",
                    "Worker",
                    "completed",
                    "2026-12-16T01:06:00Z",
                    "2026-12-16T01:25:00Z",
                    "2026-12-16T01:25:00Z",
                    "{}",
                ),
                (
                    "sub-link-3",
                    "thread-settled-parent",
                    "thread:subagent:still-running",
                    "emulated_antigravity",
                    "Worker",
                    "running",
                    "2026-12-16T01:10:00Z",
                    None,
                    "2026-12-16T02:05:00Z",
                    "{}",
                ),
                (
                    "sub-link-4",
                    "thread-archived-parent",
                    "thread:subagent:archived-child",
                    "emulated_antigravity",
                    "Worker",
                    "completed",
                    "2026-12-16T01:05:00Z",
                    "2026-12-16T01:20:00Z",
                    "2026-12-16T01:20:00Z",
                    "{}",
                ),
            ],
        )
        conn.executemany(
            "INSERT INTO orchestration_v2_projection_runs VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                ("run-orphan-done", "thread:subagent:orphan-done", 1, "completed", "emulated_antigravity", "2026-12-16T01:05:00Z", "2026-12-16T01:30:00Z", "{}"),
                ("run-orphan-grandchild", "thread:subagent:orphan-grandchild", 1, "completed", "emulated_antigravity", "2026-12-16T01:06:00Z", "2026-12-16T01:25:00Z", "{}"),
                ("run-still-running", "thread:subagent:still-running", 1, "running", "emulated_antigravity", "2026-12-16T01:10:00Z", None, "{}"),
                ("run-archived-child", "thread:subagent:archived-child", 1, "completed", "emulated_antigravity", "2026-12-16T01:05:00Z", "2026-12-16T01:20:00Z", "{}"),
            ],
        )
        conn.commit()
    finally:
        conn.close()

    snap = state_reader.read_machine_snapshot(
        db_path=db_path,
        machine="local",
        machine_label="alpha-host",
        master_root_thread_id="thread-root",
    )
    by_id = {n["id"]: n for n in snap["nodes"]}

    assert by_id["thread:subagent:orphan-done"]["settled"] is True
    assert by_id["thread:subagent:orphan-done"]["status"] == "settled"
    assert by_id["thread:subagent:orphan-grandchild"]["settled"] is True
    assert by_id["thread:subagent:orphan-grandchild"]["status"] == "settled"
    assert by_id["thread:subagent:still-running"]["status"] == "running"
    assert by_id["thread:subagent:still-running"]["settled"] is False
    assert by_id["thread:subagent:archived-child"]["archived"] is True


def test_remote_poller_unchanged_sig_and_script_compilation() -> None:
    # Extractor script must compile cleanly with _PREV_SIG prepended on line 1
    base_script = remote_poller.build_remote_extractor_script(
        machine_id="peer",
        machine_label="beta-peer",
    )
    prefixed = '_PREV_SIG = "[[1,2],null,null]"\n' + base_script
    compile(prefixed, "<remote-extractor>", "exec")

    sample_snap: dict[str, Any] = {
        "machine": "peer",
        "environment_id": "env-peer-2",
        "online": True,
        "error": None,
        "generated_at": "2026-12-16T01:10:00Z",
        "host_status": {"online": True, "ram_pct": 25, "pressure_band": "normal"},
        "root_id": "root:peer",
        "projects": [],
        "nodes": [],
        "edges": [],
        "stats": {"total_nodes": 0, "running": 0, "waiting": 0},
        "_db_sig": "[[100,4096],null,null]",
    }
    encoded = base64.b64encode(gzip.compress(json.dumps(sample_snap).encode("utf-8"))).decode("ascii")

    seen_scripts: list[str] = []
    call_idx = {"n": 0}

    def _fake_exec(_cmd: list[str], script: str, _timeout: float) -> tuple[int, str, str]:
        seen_scripts.append(script)
        call_idx["n"] += 1
        if call_idx["n"] == 1:
            return 0, encoded, ""
        if call_idx["n"] == 2:
            return 0, "UNCHANGED", ""
        if call_idx["n"] == 3:
            return 255, "", "ssh: connection reset"
        return 0, encoded, ""

    poller = remote_poller.RemotePoller(
        host="198.51.100.11",
        user="operator",
        machine_id="peer",
        machine_label="beta-peer",
        executor=_fake_exec,
    )
    assert poller.poll_interval_s == 8.0

    snap1 = poller.poll_once()
    assert snap1["online"] is True
    assert "_db_sig" not in snap1
    assert not seen_scripts[0].startswith("_PREV_SIG =")

    snap2 = poller.poll_once()
    assert snap2["online"] is True
    assert snap2["environment_id"] == "env-peer-2"
    assert seen_scripts[1].startswith('_PREV_SIG = "[[100,4096],null,null]"\n')

    snap3 = poller.poll_once()
    assert snap3["online"] is False
    assert "beta-peer offline or asleep" in (snap3["error"] or "")

    snap4 = poller.poll_once()
    assert snap4["online"] is True
    assert not seen_scripts[3].startswith("_PREV_SIG =")


def test_synthetic_root_node_handling(tmp_path: Path) -> None:
    db_path = tmp_path / "statev2.sqlite"
    _create_synthetic_t3_db(db_path)

    snap_no_master = state_reader.read_machine_snapshot(
        db_path=db_path,
        machine="peer",
        machine_label="beta-peer",
        master_root_thread_id="",
    )
    assert snap_no_master["root_id"] == "root:peer"
    root_node = next(n for n in snap_no_master["nodes"] if n["id"] == "root:peer")
    assert root_node["kind"] == "root"
    assert root_node["title"] == "beta-peer"

    office_layout_js = (VISUALIZER_DIR / "static" / "office-layout.js").read_text(encoding="utf-8")
    office_js = (VISUALIZER_DIR / "static" / "office.js").read_text(encoding="utf-8")
    assert 'nid.indexOf("root:") === 0' in office_layout_js
    assert 'nid.indexOf("root:") === 0' in office_js


def test_visualizer_static_asset_integrity_and_sanitization() -> None:
    static_dir = VISUALIZER_DIR / "static"
    index_html = (static_dir / "index.html").read_text(encoding="utf-8")

    script_srcs = re.findall(r'<script\s+src="/static/([^"]+)"', index_html)
    assert script_srcs == [
        "office-sprites.js",
        "office-props.js",
        "office-layout.js",
        "office.js",
        "app.js",
    ]
    link_hrefs = re.findall(r'<link[^>]+href="/static/([^"]+)"', index_html)
    assert "styles.css" in link_hrefs
    assert "office.css" in link_hrefs
    assert "favicon.svg" in link_hrefs

    for asset in script_srcs + link_hrefs:
        assert (static_dir / asset).is_file(), f"Missing static asset referenced by index.html: {asset}"

    for path in static_dir.iterdir():
        if path.is_file() and path.suffix in {".html", ".js", ".css"}:
            content = path.read_text(encoding="utf-8", errors="replace")
            assert ".png" not in content.lower(), f"Unexpected PNG reference in {path.name}"

    office_css = (static_dir / "office.css").read_text(encoding="utf-8")
    assert ".office-exec-station" in office_css
    assert ".office-coordinator-img" in office_css
    office_sprites_js = (static_dir / "office-sprites.js").read_text(encoding="utf-8")
    assert "/static/favicon.svg" in office_sprites_js


def test_office_layout_runtime_executes_in_node() -> None:
    import shutil
    import subprocess

    node_bin = shutil.which("node")
    assert node_bin is not None, "node must be installed to verify OfficeLayout runtime"
    props_js = (VISUALIZER_DIR / "static" / "office-props.js").resolve()
    layout_js = (VISUALIZER_DIR / "static" / "office-layout.js").resolve()
    script = (
        "const fs = require('fs');"
        "global.window = {};"
        "eval(fs.readFileSync(process.argv[1], 'utf8'));"
        "eval(fs.readFileSync(process.argv[2], 'utf8'));"
        "const ctx = { activeMachine: 'local' };"
        "const rootNodes = [{ id: 'coord-1', kind: 'root', title: 'Coordinator', machine: 'local', status: 'running' }];"
        "const agentNodes = ["
        "  { id: 't-coord', kind: 'thread', parent_id: 'coord-1', project_id: 'proj:coord', project_title: 'Coordinator', title: 'Coord Thread', machine: 'local', status: 'running' },"
        "  { id: 't-app', kind: 'thread', parent_id: 'coord-1', project_id: 'proj:app', project_title: 'Demo App', title: 'Build Feature', machine: 'local', status: 'running' },"
        "  { id: 's-1', kind: 'subagent', parent_id: 't-app', project_id: 'proj:app', project_title: 'Demo App', title: 'Worker 1', machine: 'local', status: 'running' }"
        "];"
        "const projectMeta = new Map(["
        "  ['proj:coord', { id: 'proj:coord', title: 'Coordinator', machine: 'local', color: '#eab308', badge: 'CO' }],"
        "  ['proj:app', { id: 'proj:app', title: 'Demo App', machine: 'local', color: '#3b82f6', badge: 'DA' }]"
        "]);"
        "const layout = window.OfficeLayout.computeFloorplanLayout(ctx, rootNodes, agentNodes, projectMeta);"
        "const coordZone = layout.zones.find(z => z.isCoordinatorZone);"
        "if (!coordZone || coordZone.badge !== 'CO') throw new Error('Expected coordinator zone badge CO');"
        "if (!layout.zones.some(z => z.title === 'Demo App')) throw new Error('Missing Demo App zone');"
        "console.log(JSON.stringify({ zones: layout.zones.length, desks: layout.allDesks.length, badge: coordZone.badge }));"
    )
    proc = subprocess.run(
        [node_bin, "-e", script, str(props_js), str(layout_js)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"OfficeLayout runtime failed: {proc.stderr or proc.stdout}"
    payload = json.loads(proc.stdout.strip())
    assert payload["zones"] >= 2
    assert payload["desks"] >= 3
    assert payload["badge"] == "CO"


