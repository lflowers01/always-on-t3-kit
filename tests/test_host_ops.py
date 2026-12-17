"""Tests for Windows host operations scripts and setup.ps1."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tomllib
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
HOST_DIR = REPO_ROOT / "host"
for _p in (str(REPO_ROOT), str(HOST_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import open_t3_ui
import preflight_audit
import shelf_watchdog
import t3_ui_idle_retire
import tailscale_health_guard

PS_EXE = shutil.which("pwsh") or shutil.which("powershell") or "powershell.exe"

PS1_SCRIPTS = [
    REPO_ROOT / "setup.ps1",
    HOST_DIR / "bootstrap_windows_host.ps1",
    HOST_DIR / "setup_t3_server.ps1",
    HOST_DIR / "cap_local_pagefile.ps1",
]


def _run_ps(args: list[str], timeout: int = 30) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [PS_EXE, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


@pytest.mark.skipif(os.name != "nt", reason="PowerShell AST and Windows script checks require Windows")
@pytest.mark.parametrize("script_path", PS1_SCRIPTS, ids=lambda p: p.name)
def test_powershell_ast_parse(script_path: Path) -> None:
    assert script_path.is_file(), f"Missing script: {script_path}"
    ps_cmd = (
        "$tokens = $null; $errors = $null; "
        f"[void][System.Management.Automation.Language.Parser]::ParseFile('{script_path}', [ref]$tokens, [ref]$errors); "
        "if ($errors -and $errors.Count -gt 0) { "
        "  $errors | ForEach-Object { Write-Error $_.Message }; exit 1 "
        "}"
    )
    res = _run_ps(["-Command", ps_cmd])
    assert res.returncode == 0, f"AST parse failed for {script_path}: {res.stderr}"


@pytest.mark.skipif(os.name != "nt", reason="PowerShell execution requires Windows")
@pytest.mark.parametrize("mode", ["always-on-server", "desktop-app"])
def test_setup_ps1_dry_run_modes(tmp_path: Path, mode: str) -> None:
    cfg_path = tmp_path / "config.toml"
    ws_root = tmp_path / "workspace"
    res = _run_ps(
        [
            "-File",
            str(REPO_ROOT / "setup.ps1"),
            "-Mode",
            mode,
            "-OperatorName",
            "Test Operator",
            "-OperatorHandle",
            "testop",
            "-HostName",
            "test-host",
            "-WorkspaceRoot",
            str(ws_root),
            "-GemproxyUrl",
            "http://127.0.0.1:48765",
            "-ConfigPath",
            str(cfg_path),
            "-InstallSkills",
            "-EnableVisualizer",
            "-ConfigureFirewall",
            "-NonInteractive",
            "-DryRun",
            "-Json",
        ]
    )
    assert res.returncode == 0, f"setup.ps1 dry-run failed: {res.stderr}\n{res.stdout}"
    payload = json.loads(res.stdout)
    assert payload["mode"] == mode
    assert payload["dry_run"] is True
    assert not cfg_path.exists(), "DryRun must not write config.toml"
    assert not ws_root.exists(), "DryRun must not create workspace root"
    step_ids = {s["id"] for s in payload["steps"]}
    assert "write_config_toml" in step_ids
    assert "render_workspace_templates" in step_ids
    assert "install_skills_pack" in step_ids
    if mode == "always-on-server":
        assert "bootstrap_windows_host" in step_ids
        assert "setup_t3_server" in step_ids
    else:
        assert "bootstrap_windows_host" not in step_ids
        assert "setup_t3_server" not in step_ids


@pytest.mark.skipif(os.name != "nt", reason="PowerShell execution requires Windows")
def test_setup_ps1_desktop_app_writes_valid_toml_and_renders_templates(tmp_path: Path) -> None:
    cfg_path = tmp_path / "cfg" / "config.toml"
    ws_root = tmp_path / "workspace"
    res = _run_ps(
        [
            "-File",
            str(REPO_ROOT / "setup.ps1"),
            "-Mode",
            "desktop-app",
            "-OperatorName",
            "Alex Rivera",
            "-OperatorHandle",
            "arivera",
            "-HostName",
            "dev-box",
            "-WorkspaceRoot",
            str(ws_root),
            "-GemproxyUrl",
            "http://127.0.0.1:48765",
            "-ConfigPath",
            str(cfg_path),
            "-InstallSkills:$false",
            "-EnableVisualizer:$false",
            "-NonInteractive",
            "-Json",
        ]
    )
    assert res.returncode == 0, f"setup.ps1 failed: {res.stderr}\n{res.stdout}"
    assert cfg_path.is_file()
    parsed = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
    assert parsed["kit"]["mode"] == "desktop-app"
    assert parsed["kit"]["operator_name"] == "Alex Rivera"
    assert parsed["kit"]["operator_handle"] == "arivera"
    assert parsed["kit"]["host_name"] == "dev-box"
    user_md = ws_root / "USER.md"
    assert user_md.is_file()
    text = user_md.read_text(encoding="utf-8")
    assert "{{OPERATOR_NAME}}" not in text
    assert "{{HOST_NAME}}" not in text


@pytest.mark.skipif(os.name != "nt", reason="PowerShell execution requires Windows")
def test_host_ps1_dry_run_outputs_json() -> None:
    for script in (
        HOST_DIR / "bootstrap_windows_host.ps1",
        HOST_DIR / "setup_t3_server.ps1",
        HOST_DIR / "cap_local_pagefile.ps1",
    ):
        res = _run_ps(["-File", str(script), "-Json"])
        assert res.returncode == 0, f"{script.name} dry-run failed: {res.stderr}"
        data = json.loads(res.stdout)
        assert data["dry_run"] is True


# --- preflight_audit.py ---

def test_preflight_compute_subagent_cap() -> None:
    assert preflight_audit.compute_subagent_cap(0.5, 50.0, 20.0, mega_cook=True) == ("critical", 0)
    assert preflight_audit.compute_subagent_cap(8.0, 10.0, 20.0, mega_cook=True) == ("critical", 0)
    assert preflight_audit.compute_subagent_cap(8.0, 40.0, 24.0, mega_cook=True) == ("mega", 8)
    assert preflight_audit.compute_subagent_cap(6.0, 40.0, 24.0, mega_cook=False) == ("ok", 3)


def test_preflight_mask_user_paths() -> None:
    masked = preflight_audit.mask_user_paths("C:/Users/example/work/repo")
    assert masked == "~/work/repo"


def test_preflight_run_audit_isolated(tmp_path: Path) -> None:
    t3_ud = tmp_path / ".t3" / "userdata"
    t3_ud.mkdir(parents=True)
    bin_file = tmp_path / "AppData" / "Local" / "EmulatedAntigravity" / "agy.cmd"
    bin_file.parent.mkdir(parents=True)
    bin_file.write_text("@echo off\n", encoding="utf-8")
    (bin_file.parent / "gemproxy.py").write_text("# stub\n", encoding="utf-8")
    (t3_ud / "settings.json").write_text(
        json.dumps(
            {
                "linkedEnvironmentsEnabled": True,
                "providerInstances": {
                    "emulated_antigravity": {
                        "enabled": True,
                        "driver": "antigravity",
                        "config": {"binaryPath": str(bin_file)},
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    for skill in preflight_audit.CORE_SKILLS:
        sdir = tmp_path / ".agents" / "skills" / skill
        sdir.mkdir(parents=True)
        (sdir / "SKILL.md").write_text("# skill\n", encoding="utf-8")
    (tmp_path / "USER.md").write_text("# user\n", encoding="utf-8")
    (tmp_path / "AGENTS.md").write_text("# agents\n", encoding="utf-8")

    def fake_runner(argv: Any, _timeout: float) -> tuple[int, str, str]:
        cmd = str(argv[0]).lower()
        if "git" in cmd:
            return 0, "git version 2.45.0", ""
        if "node" in cmd:
            return 0, "v22.1.0", ""
        if "tailscale" in cmd:
            return 0, json.dumps({"BackendState": "Running", "Self": {"TailscaleIPs": ["100.64.0.1"], "DNSName": "host.example.ts.net", "KeyExpiry": None}}), ""
        return 1, "", "unknown"

    def fake_probe(_url: str, _timeout: float) -> tuple[int, dict[str, Any] | None, str]:
        return 200, {"status": "ready", "account": "operator@example.com"}, ""

    report = preflight_audit.run_preflight_audit(
        home_dir=tmp_path,
        env={"LOCALAPPDATA": str(tmp_path / "AppData" / "Local")},
        runner=fake_runner,
        http_probe=fake_probe,
        proxy_port=48765,
        extra_disk_paths=(),
    )
    assert report["sections"]["toolchains"]["status"] == "ok"
    assert report["sections"]["t3_code"]["status"] == "ok"
    assert report["sections"]["gemproxy"]["status"] == "ok"
    assert report["sections"]["skills_and_memory"]["status"] == "ok"


# --- shelf_watchdog.py ---

def test_proxy_guard_signed_out_never_restarts(tmp_path: Path) -> None:
    (tmp_path / "gemproxy.py").write_text("# stub\n", encoding="utf-8")
    spawned: list[Any] = []
    guard = shelf_watchdog.ProxyGuard(
        port=48765,
        proxy_dir=tmp_path,
        http_probe=lambda _u, _t: (200, {"status": "signed_out"}, ""),
        spawner=lambda cmd, cwd: spawned.append((cmd, cwd)),
        down_for_s=0,
        auto_restart=True,
        dry_run=False,
    )
    res = guard.tick(now=1000.0)
    assert res["proxy_status"] == "signed_out"
    assert res["sso_reauth_needed"] is True
    assert res["action"] == "await_interactive_login"
    assert not spawned


def test_proxy_guard_restarts_after_down_threshold(tmp_path: Path) -> None:
    (tmp_path / "gemproxy.py").write_text("# stub\n", encoding="utf-8")
    spawned: list[Any] = []
    guard = shelf_watchdog.ProxyGuard(
        port=48765,
        proxy_dir=tmp_path,
        http_probe=lambda _u, _t: (0, None, "ConnectionRefusedError"),
        spawner=lambda cmd, cwd: spawned.append((cmd, cwd)),
        down_for_s=60,
        cooldown_s=120,
        auto_restart=True,
        dry_run=False,
    )
    r1 = guard.tick(now=1000.0)
    assert r1["action"] == "monitor_only"
    r2 = guard.tick(now=1065.0)
    assert r2["action"] == "restarted_proxy"
    assert r2["restarts_used"] == 1
    assert len(spawned) == 1


def test_browser_guard_reaps_excess_tabs() -> None:
    closed_urls: list[str] = []
    tabs = [{"type": "page", "id": f"t{i}"} for i in range(4)]
    bg = shelf_watchdog.BrowserGuard(
        port=9222,
        http_probe=lambda _u, _t: (200, {"Browser": "Chrome"}, ""),
        tabs_probe=lambda _u, _t: (200, tabs, ""),
        tab_closer=lambda url, _t: (closed_urls.append(url) or True),
        max_tabs=2,
        dry_run=False,
    )
    res = bg.tick(now=500.0)
    assert res["browser_cdp_status"] == "ready"
    assert res["tabs_reaped"] == 2
    assert res["open_tabs"] == 2
    assert len(closed_urls) == 2


def test_priority_guard_raises_t3_and_lowers_workers() -> None:
    procs = [
        {"pid": 100, "ppid": 1, "name": "t3.exe", "cmdline": ""},
        {"pid": 200, "ppid": 100, "name": "node.exe", "cmdline": "worker.js"},
        {"pid": 300, "ppid": 100, "name": "python.exe", "cmdline": "gemproxy.py serve"},
    ]
    set_calls: list[tuple[int, int]] = []
    pg = shelf_watchdog.PriorityGuard(
        dry_run=False,
        process_lister=lambda: procs,
        priority_getter=lambda _pid: shelf_watchdog.NORMAL_PRIORITY_CLASS,
        priority_setter=lambda pid, prio: (set_calls.append((pid, prio)) or True),
        self_pid=9999,
    )
    res = pg.tick()
    assert res["raised"] == [100]
    assert res["lowered"] == [200]
    assert res["protected_skipped"] == 1
    assert (100, shelf_watchdog.ABOVE_NORMAL_PRIORITY_CLASS) in set_calls
    assert (200, shelf_watchdog.BELOW_NORMAL_PRIORITY_CLASS) in set_calls


def test_shelf_watchdog_writes_status_and_latches_disk_hysteresis(tmp_path: Path) -> None:
    readings = [
        {"avail_ram_gb": 8.0, "free_disk_gb": 11.5, "avail_commit_gb": 24.0},
        {"avail_ram_gb": 8.0, "free_disk_gb": 12.2, "avail_commit_gb": 24.0},
        {"avail_ram_gb": 8.0, "free_disk_gb": 18.0, "avail_commit_gb": 24.0},
    ]
    idx = {"i": 0}

    def reader(_dir: Path) -> dict[str, Any]:
        val = readings[idx["i"]]
        idx["i"] += 1
        return val

    pg = shelf_watchdog.ProxyGuard(http_probe=lambda _u, _t: (200, {"status": "ready"}, ""), dry_run=False)
    bg = shelf_watchdog.BrowserGuard(http_probe=lambda _u, _t: (200, {"Browser": "Chrome"}, ""), tabs_probe=lambda _u, _t: (200, [], ""), dry_run=False)
    prio = shelf_watchdog.PriorityGuard(process_lister=lambda: [], dry_run=False)
    wd = shelf_watchdog.ShelfWatchdog(
        state_dir=tmp_path,
        proxy_guard=pg,
        browser_guard=bg,
        priority_guard=prio,
        resource_reader=reader,
        hysteresis_s=0,
        disk_hysteresis_gb=0.5,
        dry_run=False,
    )
    s1 = wd.evaluate_once(now=100.0)
    assert s1["pressure_band"] == "critical"
    assert (tmp_path / "watchdog_status.json").is_file()
    s2 = wd.evaluate_once(now=120.0)
    assert s2["pressure_band"] == "critical"
    s3 = wd.evaluate_once(now=140.0)
    assert s3["pressure_band"] == "mega"
    assert s3["new_spawns_allowed"] is True


# --- tailscale_health_guard.py ---

def test_tailscale_guard_parsers() -> None:
    assert tailscale_health_guard.parse_sc_state("        STATE              : 4  RUNNING") == "RUNNING"
    route_out = "          0.0.0.0          0.0.0.0      192.168.1.1    192.168.1.50     25"
    assert tailscale_health_guard.parse_default_gateway(route_out) == "192.168.1.1"
    wlan = tailscale_health_guard.parse_wlan_state("    State : connected\n    SSID : OfficeNet\n    Signal : 88%")
    assert wlan == {"state": "connected", "ssid": "OfficeNet", "signal": "88%"}
    reqs = tailscale_health_guard.parse_powercfg_system_requests("DISPLAY:\nNone.\nSYSTEM:\n[PROCESS] pythonw.exe\n")
    assert reqs == ["[PROCESS] pythonw.exe"]


def test_tailscale_guard_healthy_and_heal_escalation(tmp_path: Path) -> None:
    state_file = tmp_path / "ts_guard.json"

    def fake_cmd(args: Any, _timeout: float) -> tailscale_health_guard.CmdResult:
        argv = list(args)
        if argv[:2] == ["sc.exe", "query"]:
            return tailscale_health_guard.CmdResult(0, "STATE : 4 RUNNING")
        if len(argv) >= 2 and argv[1] == "status":
            return tailscale_health_guard.CmdResult(
                0,
                json.dumps({"BackendState": "Stopped", "Self": {"Online": False, "Relay": ""}, "Peer": {}}),
            )
        if argv[:2] == ["netsh", "wlan"]:
            return tailscale_health_guard.CmdResult(0, "State : connected\nSSID : Lab\nSignal : 90%")
        if argv[:2] == ["route", "print"]:
            return tailscale_health_guard.CmdResult(0, "0.0.0.0 0.0.0.0 192.168.1.1 192.168.1.10 25")
        if argv[0] == "ping":
            return tailscale_health_guard.CmdResult(0, "Reply from 192.168.1.1")
        if argv[:2] == ["powercfg", "/requests"]:
            return tailscale_health_guard.CmdResult(0, "SYSTEM:\n[PROCESS] pythonw.exe\n")
        return tailscale_health_guard.CmdResult(0, "ok")

    cfg = tailscale_health_guard.GuardConfig(
        state_path=state_file,
        t3_task="AlwaysOnT3-Server",
        t3_port=3773,
        gemproxy_url="http://127.0.0.1:48765/health",
    )
    now_box = {"t": 1000.0}
    guard = tailscale_health_guard.TailscaleHealthGuard(
        config=cfg,
        run_cmd=fake_cmd,
        tcp_probe=lambda _h, _p, _t: False,
        http_probe=lambda _u, _t: (True, 200, {"status": "ready"}, ""),
        power_probe=lambda: {"ac_online": True, "battery_percent": 80, "keep_awake_ok": True},
        now_fn=lambda: now_box["t"],
        tailscale_exe="tailscale",
    )
    st = guard.run_once(heal=True)
    assert st["healthy"] is False
    action_names = [a["action"] for a in st["actions_taken"]]
    assert "tailscale_up" in action_names
    assert "start_t3_server" in action_names
    assert state_file.is_file()

    now_box["t"] = 1030.0
    st2 = guard.run_once(heal=True)
    action_names2 = [a["action"] for a in st2["actions_taken"]]
    assert "restart_tailscale_service" in action_names2


# --- t3_ui_idle_retire.py & open_t3_ui.py ---

def test_idle_retire_helpers_and_close(tmp_path: Path) -> None:
    assert t3_ui_idle_retire.resolve_idle_limit_seconds({"idle_retire_seconds": 900}, env={}) == 900.0
    assert t3_ui_idle_retire.resolve_idle_limit_seconds({"idle_retire_seconds": 900}, env={"T3_UI_IDLE_SECONDS": "120"}) == 120.0
    eff = t3_ui_idle_retire.compute_effective_idle_seconds(
        5000.0,
        {"opened_at": "2026-01-01T00:00:00Z"},
        now=t3_ui_idle_retire.parse_iso_utc("2026-01-01T00:05:00Z"),
    )
    assert eff == pytest.approx(300.0)
    pdir = tmp_path / "profile"
    cmd = f'"msedge.exe" --user-data-dir="{pdir}" --app=http://127.0.0.1:3773'
    assert t3_ui_idle_retire.matches_profile_dir(cmd, pdir)

    state_path = tmp_path / "ui_window_state.json"
    state_path.write_text(
        json.dumps(
            {
                "ui_pids": [4242],
                "profile_dir": str(pdir),
                "opened_at": "2026-01-01T00:00:00Z",
                "idle_retire_seconds": 60,
            }
        ),
        encoding="utf-8",
    )
    alive = {4242}

    def fake_run(argv: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        if argv[0] == "taskkill" and "/F" in argv:
            alive.discard(int(argv[2]))
        return subprocess.CompletedProcess(argv, 0, "", "")

    closed = t3_ui_idle_retire.close_ui_pids(
        state_path=state_path,
        run_cmd=fake_run,
        pid_alive_fn=lambda pid: pid in alive,
        edge_finder_fn=lambda _p: [],
        sleep_fn=lambda _s: None,
    )
    assert closed == [4242]
    updated = json.loads(state_path.read_text(encoding="utf-8"))
    assert updated["ui_pids"] == []
    assert "retired_headless_at" in updated


def test_open_t3_ui_build_candidates(tmp_path: Path) -> None:
    cands = open_t3_ui.build_candidates(
        profile_dir=tmp_path / "prof",
        server_url="http://127.0.0.1:3773",
        local_app_data=tmp_path / "local",
        program_files=tmp_path / "pf",
        program_files_x86=tmp_path / "pf86",
    )
    assert len(cands) == 5
    assert cands[2][0] == "edge_app"
    assert "--app=http://127.0.0.1:3773" in cands[2][2]
    assert "-profile" in cands[4][2]


# --- Stage 7 R1 regression tests ---

@pytest.mark.skipif(os.name != "nt", reason="PowerShell execution requires Windows")
def test_setup_ps1_preserves_existing_config_and_mode_defaults(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.toml"
    ws_root = tmp_path / "workspace"
    cfg_path.write_text(
        """[kit]
mode = "desktop-app"
operator_name = "Existing User"
operator_handle = "existing"
host_name = "kept-host"
workspace_root = "C:/existing/work"

[t3]
server_port = 3999
server_task_name = "CustomT3-Server"
alert_thread_id = "thr_keep_123"

[connector]
gemproxy_url = "http://127.0.0.1:48999"
gemproxy_fast_url = "http://127.0.0.1:48998"

[notifications]
ntfy_url = "https://ntfy.example.com/kept"

[network]
tailscale_ip = "100.64.0.1"
magic_dns = "host.example.com"

[peer]
name = "peer-a"
host = "peer.example.com"
user = "alice"

[browser]
enabled = true
cdp_port = 9333

[visualizer]
enabled = false
port = 8555
task_name = "Custom-Visualizer"
master_root_thread_id = "thr_master_1"

[guards]
protected_title_patterns = [
  "keep me",
]
extra_disk_paths = ["D:/data"]
""",
        encoding="utf-8",
    )
    res = _run_ps(
        [
            "-File",
            str(REPO_ROOT / "setup.ps1"),
            "-Mode",
            "desktop-app",
            "-HostName",
            "override-host",
            "-WorkspaceRoot",
            str(ws_root),
            "-ConfigPath",
            str(cfg_path),
            "-InstallSkills:$false",
            "-NonInteractive",
            "-Json",
        ]
    )
    assert res.returncode == 0, f"setup.ps1 failed: {res.stderr}\n{res.stdout}"
    payload = json.loads(res.stdout)
    assert payload["enable_visualizer"] is False
    step_ids = {s["id"] for s in payload["steps"]}
    assert "setup_visualizer" not in step_ids

    parsed = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
    assert parsed["kit"]["operator_name"] == "Existing User"
    assert parsed["kit"]["host_name"] == "override-host"
    assert parsed["t3"]["server_port"] == 3999
    assert parsed["t3"]["server_task_name"] == "CustomT3-Server"
    assert parsed["t3"]["alert_thread_id"] == "thr_keep_123"
    assert parsed["connector"]["gemproxy_fast_url"] == "http://127.0.0.1:48998"
    assert parsed["notifications"]["ntfy_url"] == "https://ntfy.example.com/kept"
    assert parsed["network"]["magic_dns"] == "host.example.com"
    assert parsed["peer"]["name"] == "peer-a"
    assert parsed["browser"]["cdp_port"] == 9333
    assert parsed["visualizer"]["port"] == 8555
    assert parsed["visualizer"]["task_name"] == "Custom-Visualizer"
    assert parsed["visualizer"]["master_root_thread_id"] == "thr_master_1"
    assert parsed["guards"]["protected_title_patterns"] == ["keep me"]
    assert parsed["guards"]["extra_disk_paths"] == ["D:/data"]


@pytest.mark.skipif(os.name != "nt", reason="PowerShell execution requires Windows")
def test_setup_ps1_server_mode_tasks_and_skip_visualizer(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.toml"
    ws_root = tmp_path / "workspace"
    res = _run_ps(
        [
            "-File",
            str(REPO_ROOT / "setup.ps1"),
            "-Mode",
            "always-on-server",
            "-Port",
            "3888",
            "-TaskName",
            "Custom-T3-Server",
            "-WorkspaceRoot",
            str(ws_root),
            "-ConfigPath",
            str(cfg_path),
            "-SkipVisualizer",
            "-EnableBatteryGuard",
            "-NonInteractive",
            "-DryRun",
            "-Json",
        ]
    )
    assert res.returncode == 0, f"setup.ps1 failed: {res.stderr}\n{res.stdout}"
    payload = json.loads(res.stdout)
    assert payload["enable_visualizer"] is False
    assert payload["t3_server_port"] == 3888
    assert payload["t3_server_task_name"] == "Custom-T3-Server"
    step_ids = {s["id"] for s in payload["steps"]}
    assert "setup_visualizer" not in step_ids
    assert "setup_ui_idle_retire" in step_ids
    assert "setup_battery_guard" in step_ids


@pytest.mark.skipif(os.name != "nt", reason="PowerShell execution requires Windows")
def test_setup_t3_server_host_validation_and_metachars(tmp_path: Path) -> None:
    script = str(HOST_DIR / "setup_t3_server.ps1")
    for valid_host in ("127.0.0.1", "::1", "localhost", "100.64.0.1", "100." + "127.255.254"):
        res = _run_ps(["-File", script, "-HostAddress", valid_host, "-T3Home", str(tmp_path), "-Json"])
        assert res.returncode == 0, f"Expected {valid_host} to be accepted: {res.stderr}"
    for bad_host in ("0.0.0.0", "::", "192.168.1.50", "8.8.8.8", "100.128.0.1", "127.0.0.1&calc"):
        res = _run_ps(["-File", script, "-HostAddress", bad_host, "-T3Home", str(tmp_path)])
        assert res.returncode != 0, f"Expected {bad_host} to be rejected"
    bad_task = _run_ps(["-File", script, "-TaskName", "Bad&Task", "-T3Home", str(tmp_path)])
    assert bad_task.returncode != 0


@pytest.mark.skipif(os.name != "nt", reason="PowerShell execution requires Windows")
def test_cap_local_pagefile_drive_validation() -> None:
    script = str(HOST_DIR / "cap_local_pagefile.ps1")
    ok_res = _run_ps(["-File", script, "-Drive", "D:", "-Json"])
    assert ok_res.returncode == 0, ok_res.stderr
    bad_res = _run_ps(["-File", script, "-Drive", "C:\\bad"])
    assert bad_res.returncode != 0


def test_ps1_and_cmd_security_hardening_invariants() -> None:
    bootstrap_src = (HOST_DIR / "bootstrap_windows_host.ps1").read_text(encoding="utf-8")
    assert "*S-1-5-32-544:F" in bootstrap_src
    assert "*S-1-5-18:F" in bootstrap_src
    assert "'Administrators:F'" not in bootstrap_src
    assert "'SYSTEM:F'" not in bootstrap_src
    assert "100.0.0.0-100.63.255.255" in bootstrap_src
    assert "100.128.0.0-126.255.255.255" in bootstrap_src
    assert "AlwaysOnT3-Block-External-Visualizer" in bootstrap_src
    assert "AlwaysOnT3-Block-External-BrowserCDP" in bootstrap_src
    assert "-Profile Public,Private,Domain" in bootstrap_src
    assert "WindowsBuiltInRole]::Administrator" in bootstrap_src

    t3_srv_src = (HOST_DIR / "setup_t3_server.ps1").read_text(encoding="utf-8")
    assert "-Encoding ASCII" not in t3_srv_src
    assert "UTF8Encoding" in t3_srv_src
    assert "-RestartCount 999" in t3_srv_src
    assert "ExecutionTimeLimit ([TimeSpan]::Zero)" in t3_srv_src

    runner_cmd = (HOST_DIR / "run-t3-server.cmd").read_text(encoding="utf-8")
    assert '--host "%T3CODE_HOST%"' in runner_cmd
    assert '--port "%T3CODE_PORT%"' in runner_cmd

    pagefile_src = (HOST_DIR / "cap_local_pagefile.ps1").read_text(encoding="utf-8")
    assert "AutomaticManagedPagefile = $false" in pagefile_src
    assert "-PassThru" in pagefile_src
    assert "$proc.ExitCode" in pagefile_src
    assert "$LASTEXITCODE" not in pagefile_src


def test_priority_guard_loads_cmdlines_for_candidates_and_drops_dead_check() -> None:
    wd_src = (HOST_DIR / "shelf_watchdog.py").read_text(encoding="utf-8")
    assert ("session_vault_" + "daemon") not in wd_src

    procs = [
        {"pid": 100, "ppid": 1, "name": "t3.exe", "cmdline": ""},
        {"pid": 200, "ppid": 100, "name": "node.exe", "cmdline": ""},
        {"pid": 300, "ppid": 100, "name": "python.exe", "cmdline": ""},
        {"pid": 301, "ppid": 100, "name": "pythonw.exe", "cmdline": ""},
    ]
    queried: list[list[int]] = []

    def fake_loader(pids: Any) -> dict[int, str]:
        queried.append(list(pids))
        return {
            200: "node worker.js",
            300: "python.exe C:/app/gemproxy.py serve",
            301: "pythonw.exe C:/app/shelf_watchdog.py --daemon",
        }

    set_calls: list[tuple[int, int]] = []
    pg = shelf_watchdog.PriorityGuard(
        dry_run=False,
        process_lister=lambda: procs,
        priority_getter=lambda _pid: shelf_watchdog.NORMAL_PRIORITY_CLASS,
        priority_setter=lambda pid, prio: (set_calls.append((pid, prio)) or True),
        self_pid=9999,
        cmdline_loader=fake_loader,
    )
    res = pg.tick()
    assert queried == [[200, 300, 301]]
    assert res["lowered"] == [200]
    assert res["protected_skipped"] == 2
    assert all(pid != 300 and pid != 301 for pid, _ in set_calls)


def test_tailscale_guard_adapter_validation_and_check_only_no_write(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        tailscale_health_guard.GuardConfig(wifi_adapter="Wi-Fi'; calc.exe; '")
    with pytest.raises(ValueError):
        tailscale_health_guard.GuardConfig(wifi_adapter="Wi-Fi\nwhoami")

    state_file = tmp_path / "ts_check_only.json"
    seen_cmds: list[list[str]] = []

    def fake_cmd(args: Any, _timeout: float) -> tailscale_health_guard.CmdResult:
        argv = list(args)
        seen_cmds.append(argv)
        if argv[:2] == ["sc.exe", "query"]:
            return tailscale_health_guard.CmdResult(0, "STATE : 4 RUNNING")
        if argv[:2] == ["route", "print"]:
            return tailscale_health_guard.CmdResult(0, "")
        return tailscale_health_guard.CmdResult(0, "")

    cfg = tailscale_health_guard.GuardConfig(
        state_path=state_file,
        wifi_adapter="O'Brien Wi-Fi",
        gateway_bounce_threshold_s=0.0,
    )
    guard = tailscale_health_guard.TailscaleHealthGuard(
        config=cfg,
        run_cmd=fake_cmd,
        tcp_probe=lambda _h, _p, _t: True,
        http_probe=lambda _u, _t: (True, 200, {"status": "ready"}, ""),
        power_probe=lambda: {"ac_online": True, "battery_percent": 100, "keep_awake_ok": True},
        now_fn=lambda: 2000.0,
        tailscale_exe="tailscale",
    )
    guard.run_once(heal=False)
    assert not state_file.exists(), "check-only mode must not write state_path to disk"

    # Verify single-quote escaping in heal() PowerShell command
    state_file.write_text(json.dumps({"trackers": {"gateway_unreachable_since": 1000.0}}), encoding="utf-8")
    guard.run_once(heal=True)
    ps_cmds = [c[-1] for c in seen_cmds if c and c[0] == "powershell.exe"]
    assert any("O''Brien Wi-Fi" in cmd for cmd in ps_cmds)


def test_idle_retire_verifies_process_identity_and_sweeps_all_browsers(tmp_path: Path) -> None:
    pdir = tmp_path / "profile"
    state_path = tmp_path / "ui_window_state.json"
    state_path.write_text(
        json.dumps(
            {
                "ui_pids": [5001, 5002, 5003],
                "ui_processes": [
                    {"pid": 5001, "exe_name": "msedge.exe", "creation_time": 111},
                    {"pid": 5002, "exe_name": "msedge.exe", "creation_time": 222},
                    {"pid": 5003, "exe_name": "chrome.exe", "creation_time": 333},
                ],
                "profile_dir": str(pdir),
                "opened_at": "2026-01-01T00:00:00Z",
            }
        ),
        encoding="utf-8",
    )
    killed: list[int] = []

    def fake_info(pid: int) -> dict[str, Any] | None:
        if pid == 5001:
            return {"pid": 5001, "exe_name": "notepad.exe", "creation_time": 999}  # PID reused by other exe
        if pid == 5002:
            return {"pid": 5002, "exe_name": "msedge.exe", "creation_time": 888}  # PID reused (different creation_time)
        if pid == 5003:
            return None  # Inaccessible / ERROR_ACCESS_DENIED
        return None

    def fake_run(argv: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        if argv[0] == "taskkill":
            killed.append(int(argv[2]))
        return subprocess.CompletedProcess(argv, 0, "", "")

    closed = t3_ui_idle_retire.close_ui_pids(
        state_path=state_path,
        run_cmd=fake_run,
        pid_alive_fn=lambda _pid: True,
        edge_finder_fn=lambda _p: [],
        sleep_fn=lambda _s: None,
        process_info_fn=fake_info,
    )
    assert closed == []
    assert killed == []
    updated = json.loads(state_path.read_text(encoding="utf-8"))
    assert updated["ui_pids"] == []
    assert updated["ui_processes"] == []

    # Detached profile sweep must include msedge.exe, chrome.exe, and firefox.exe
    captured_ps: list[str] = []

    def fake_sweep(argv: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        captured_ps.append(argv[-1])
        payload = [
            {"ProcessId": 6001, "CommandLine": f'"chrome.exe" --user-data-dir="{pdir}"'},
            {"ProcessId": 6002, "CommandLine": f'"firefox.exe" -profile "{pdir}" -new-window http://127.0.0.1:3773'},
        ]
        return subprocess.CompletedProcess(argv, 0, json.dumps(payload), "")

    found = t3_ui_idle_retire.find_profile_edge_pids(pdir, run_cmd=fake_sweep)
    assert found == [6001, 6002]
    assert "Name='chrome.exe'" in captured_ps[0]
    assert "Name='firefox.exe'" in captured_ps[0]
    assert "Name='msedge.exe'" in captured_ps[0]
