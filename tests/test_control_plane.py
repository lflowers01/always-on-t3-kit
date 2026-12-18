"""Unit tests for always-on-t3-kit control_plane modules (stdlib unittest + tempfile)."""

from __future__ import annotations

import io
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from control_plane import boss_ctl, desktop_sync, fleet_ctl, isolated_agy, t3_weekly_update
from control_plane.checkpoints import checkpoint_ctl
from control_plane.engine import boss_engine
from control_plane.kit_config import KitConfig
from control_plane.scripts import battery_guard


def _make_cfg(tmp: Path, **overrides: object) -> KitConfig:
    defaults: dict[str, object] = {
        "host_name": "test-host",
        "operator_name": "Test Operator",
        "operator_handle": "operator",
        "kit_root": tmp,
        "workspace_root": tmp / "work",
        "t3_data_dir": tmp / "t3data",
        "t3_state_db": tmp / "t3data" / "statev2.sqlite",
        "t3_env_id_path": tmp / "t3data" / "environment-id",
        "t3_runner_cmd": tmp / "t3bin" / "run-t3-server.cmd",
        "connector_install_dir": tmp / "connector",
        "browser_root_dir": tmp / "browser",
        "gemproxy_url": "http://127.0.0.1:48765",
        "t3_server_url": "http://127.0.0.1:3773",
        "ntfy_url": "",
        "peer_name": "peer-box",
        "peer_host": "peer.example.ts.net",
        "peer_user": "operator",
        "peer_remote_sync_root": "C:/Users/operator/Desktop/sync",
        "protected_title_patterns": ("do not disturb", "pinned", "keep-open"),
    }
    defaults.update(overrides)
    return KitConfig(**defaults)  # type: ignore[arg-type]


def _init_mock_t3_db(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE projection_projects (
            project_id TEXT PRIMARY KEY,
            title TEXT,
            workspace_root TEXT,
            project_icon_json TEXT,
            favicon_path TEXT,
            deleted_at TEXT,
            archived_at TEXT
        );
        CREATE TABLE projection_threads (
            thread_id TEXT PRIMARY KEY,
            project_id TEXT,
            title TEXT,
            branch TEXT,
            worktree_path TEXT,
            pinned_at TEXT,
            archived_at TEXT,
            settled_at TEXT,
            deleted_at TEXT,
            auto_settle_disabled_at TEXT,
            updated_at TEXT
        );
        CREATE TABLE projection_thread_sessions (
            thread_id TEXT PRIMARY KEY,
            status TEXT,
            last_error TEXT
        );
        CREATE TABLE orchestration_v2_projection_runs (
            run_id TEXT PRIMARY KEY,
            thread_id TEXT,
            ordinal INTEGER,
            provider TEXT,
            status TEXT,
            requested_at TEXT,
            completed_at TEXT
        );
        CREATE TABLE orchestration_v2_projection_subagents (
            subagent_id TEXT PRIMARY KEY,
            thread_id TEXT,
            status TEXT,
            completed_at TEXT
        );
        CREATE TABLE scheduled_tasks (
            task_id TEXT PRIMARY KEY,
            title TEXT,
            enabled INTEGER,
            schedule_json TEXT,
            project_id TEXT,
            thread_id TEXT,
            thread_mode TEXT,
            runtime_mode TEXT,
            next_run_at TEXT,
            last_run_at TEXT,
            last_run_status TEXT,
            last_run_error TEXT,
            run_count INTEGER
        );
        """
    )
    conn.execute(
        "INSERT INTO projection_projects VALUES ('p1', 'Robotics Lab', '/work/robotics', NULL, NULL, NULL, NULL)"
    )
    conn.execute(
        "INSERT INTO projection_projects VALUES ('p2', 'Database ETL', '/work/etl', NULL, NULL, NULL, NULL)"
    )
    conn.execute(
        "INSERT INTO projection_threads VALUES ('t1', 'p1', 'Build kinematics', 'main', NULL, NULL, NULL, NULL, NULL, NULL, '2026-01-01T00:00:00Z')"
    )
    conn.execute(
        "INSERT INTO projection_threads VALUES ('t2', 'p1', 'Do Not Disturb Focus', 'main', NULL, NULL, NULL, NULL, NULL, NULL, '2026-01-02T00:00:00Z')"
    )
    conn.execute("INSERT INTO projection_thread_sessions VALUES ('t1', 'ready', '')")
    conn.execute("INSERT INTO projection_thread_sessions VALUES ('t2', 'error', 'boom')")
    conn.execute(
        "INSERT INTO orchestration_v2_projection_runs VALUES ('r1', 't1', 1, 'emulated_antigravity', 'completed', '2026-01-01T00:00:00Z', '2026-01-01T00:01:00Z')"
    )
    conn.execute(
        "INSERT INTO orchestration_v2_projection_runs VALUES ('r2', 't2', 1, 'emulated_antigravity', 'running', '2026-01-02T00:00:00Z', NULL)"
    )
    conn.execute(
        "INSERT INTO scheduled_tasks VALUES ('s1', 'Nightly Sweep', 1, '{\"cron\":\"0 3 * * *\"}', 'p1', 't1', 'reuse', 'auto', '2026-01-03T03:00:00Z', NULL, 'ok', '', 2)"
    )
    conn.commit()
    conn.close()


class TestBossCtl(unittest.TestCase):
    def test_status_and_connector_autodetect(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = _make_cfg(tmp)
            wd = cfg.watchdog_status_path
            wd.parent.mkdir(parents=True, exist_ok=True)
            wd.write_text(json.dumps({"timestamp": boss_ctl.utc_now_iso(), "pressure_band": "nominal"}), encoding="utf-8")

            def fake_runner(argv, timeout, stdin_text):
                return 0, json.dumps({"BackendState": "Running", "Self": {"HostName": "test-host", "DNSName": "test.example.ts.net.", "Online": True, "TailscaleIPs": ["100.64.0.1"]}, "Peer": {}}), ""

            def fake_http(url, timeout):
                if url.endswith("/health"):
                    return {"reachable": True, "status_code": 200, "json": {"status": "ready"}, "error": ""}
                return {"reachable": True, "status_code": 200, "json": None, "error": ""}

            status = boss_ctl.collect_status(
                runner=fake_runner,
                http_probe=fake_http,
                drives=[str(tmp)],
                memory_reader=lambda: {"avail_ram_gb": 8.0, "avail_commit_gb": 12.0},
                disk_reader=lambda _: {"C:": {"exists": True, "free_gb": 50.0, "total_gb": 200.0, "free_pct": 25.0}},
                cfg=cfg,
            )
            self.assertTrue(status["ok"])
            self.assertEqual(status["host_name"], "test-host")
            self.assertIn("connector", status["gemproxy"])

    def test_no_vault_or_accounts_subcommands(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = _make_cfg(Path(td))
            parser = boss_ctl.build_parser(cfg)
            sub_actions = [a for a in parser._actions if isinstance(a, boss_ctl.argparse._SubParsersAction)]
            choices = set(sub_actions[0].choices.keys())
            for forbidden in ("vault-status", "vault-reauth", "vault-add-site", "vault-set-cred", "vault-remote-drop", "accounts"):
                self.assertNotIn(forbidden, choices)
            self.assertIn("browser", choices)
            self.assertIn("status", choices)

    def test_optional_browser_hook_missing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = _make_cfg(Path(td))
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = boss_ctl._dispatch_barrel(["browser", "status", "--json"], cfg)
            self.assertEqual(rc, 1)
            payload = json.loads(buf.getvalue())
            self.assertFalse(payload["ok"])

    def test_threads_sqlite_fallback_and_project_icons(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = _make_cfg(tmp)
            _init_mock_t3_db(cfg.t3_state_db)

            res = boss_ctl.collect_threads(
                sqlite_path=cfg.t3_state_db,
                runner=lambda argv, timeout, stdin: (127, "", "not_found"),
                cfg=cfg,
            )
            self.assertEqual(res["source"], "sqlite")
            self.assertEqual(res["count"], 2)

            plan = boss_ctl.plan_project_icons(db_path=cfg.t3_state_db, cfg=cfg)
            self.assertTrue(plan["ok"])
            self.assertEqual(plan["missing_count"], 2)
            emojis = [item["emoji"] for item in plan["items"]]
            self.assertEqual(len(emojis), len(set(emojis)))

    def test_phone_pair_and_bidirectional_link_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = _make_cfg(Path(td))
            pp = boss_ctl.run_phone_pair(dry_run=True)
            self.assertEqual(pp["status"], "dry_run")
            self.assertEqual(pp["label"], "mobile-device")

            redacted = boss_ctl.redact_secrets("https://host.example.ts.net/?code=SUPERSECRET123")
            self.assertNotIn("SUPERSECRET123", redacted)

            bl = boss_ctl.run_bidirectional_link(
                dry_run=True,
                runner=lambda argv, t, s: (0, "[]", ""),
                cfg=cfg,
            )
            self.assertEqual(bl["status"], "dry_run")
            self.assertIn("to_peer", bl["plan"])
            self.assertIn("from_peer", bl["plan"])

            cfg_no_peer = _make_cfg(Path(td), peer_host="")
            bl_err = boss_ctl.run_bidirectional_link(cfg=cfg_no_peer)
            self.assertFalse(bl_err["ok"])

    def test_t3_update_blocks_on_active_threads(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = _make_cfg(tmp)
            _init_mock_t3_db(cfg.t3_state_db)

            res = boss_ctl.apply_t3_update(
                apply=True,
                state_db=cfg.t3_state_db,
                runner_path=cfg.t3_runner_cmd,
                runner=lambda argv, t, s: (0, "0.9.0", ""),
                json_fetcher=lambda u, t: (200, {"tag_name": "v1.0.0", "assets": []}, ""),
                cfg=cfg,
            )
            self.assertFalse(res["ok"])
            self.assertEqual(res["status"], "blocked_active_threads")
            self.assertTrue(res["refused"])


class TestBossEngine(unittest.TestCase):
    def test_memory_goals_heartbeat_peer_spans(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = _make_cfg(tmp)
            conn = boss_engine.connect_db(cfg.boss_db_path, cfg=cfg)
            try:
                m = boss_engine.memory_add(conn, kind="fact", title="Server Port", body="T3 listens on 3773", tags="t3,port", pinned=True)
                self.assertEqual(m["pinned"], 1)
                found = boss_engine.memory_search(conn, "3773")
                self.assertEqual(found["count"], 1)

                g = boss_engine.goal_add(conn, title="Verify backup", priority="P1", next_checkin_utc="2020-01-01T00:00:00Z", goals_md_path=cfg.goals_md_path, cfg=cfg)
                self.assertTrue(cfg.goals_md_path.is_file())
                self.assertIn("Verify backup", cfg.goals_md_path.read_text(encoding="utf-8"))
                self.assertEqual(boss_engine.goal_next(conn)["id"], g["id"])
                boss_engine.goal_complete(conn, g["id"], notes="verified", goals_md_path=cfg.goals_md_path, cfg=cfg)

                prot, _ = boss_engine.is_protected_thread("Do Not Disturb Session", cfg=cfg)
                self.assertTrue(prot)

                sent_calls: list[tuple[str, str]] = []
                hb1 = boss_engine.run_heartbeat(
                    conn,
                    ntfy_url="http://127.0.0.1:8446/test",
                    dry_run=False,
                    auto_restart_browser=False,
                    http_getter=lambda url, timeout: (False, 0, None, "down"),
                    sender=lambda u, t, b, priority="default": (sent_calls.append((t, b)) or (True, "http=200")),
                    cfg=cfg,
                )
                self.assertGreaterEqual(hb1["alerts_triggered"], 2)
                self.assertNotIn("vault", hb1["snapshot"]["services"])
                md = boss_engine.render_briefing_markdown(hb1["snapshot"])
                self.assertIn("test-host", md)
                self.assertNotIn("vault", md.lower())

                # Second heartbeat inside cooldown suppresses duplicate sends
                prev_count = len(sent_calls)
                hb2 = boss_engine.run_heartbeat(
                    conn,
                    ntfy_url="http://127.0.0.1:8446/test",
                    dry_run=False,
                    auto_restart_browser=False,
                    http_getter=lambda url, timeout: (False, 0, None, "down"),
                    sender=lambda u, t, b, priority="default": (sent_calls.append((t, b)) or (True, "http=200")),
                    cfg=cfg,
                )
                self.assertEqual(len(sent_calls), prev_count)
                self.assertEqual(hb2["alerts_sent"], 0)

                # Peer outbox + circuit breaker
                boss_engine.peer_outbox_enqueue(conn, peer_id="peer-box", payload={"task": "ping"}, cfg=cfg)
                with self.assertRaises(ValueError):
                    boss_engine.peer_outbox_drain(conn, peer_id="peer-box", cfg=cfg)
                dr = boss_engine.peer_outbox_drain(
                    conn,
                    peer_id="peer-box",
                    peer_url="http://peer.example.ts.net:3773/",
                    sender=lambda url, item: (True, "http=200"),
                    cfg=cfg,
                )
                self.assertEqual(dr["drained"], 1)
                self.assertEqual(dr["circuit"]["state"], "CLOSED")

                # Spans + prune
                old_ts = (datetime.now(timezone.utc) - timedelta(days=45)).strftime("%Y-%m-%dT%H:%M:%SZ")
                sp = boss_engine.span_record(conn, agent_name="worker", operation="sync", started_at=old_ts)
                boss_engine.span_finish(conn, sp["span_id"], status="ok", duration_ms=12.5)
                self.assertEqual(len(boss_engine.span_list(conn, agent_name="worker")), 1)
                pr = boss_engine.span_prune(conn, retention_days=30)
                self.assertEqual(pr["deleted"], 1)
            finally:
                conn.close()


class TestFleetCtl(unittest.TestCase):
    def test_fleet_schedules_and_check_settle(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = _make_cfg(Path(td))
            _init_mock_t3_db(cfg.t3_state_db)

            fl = fleet_ctl.get_fleet(cfg.t3_state_db, cfg=cfg)
            self.assertEqual(fl["summary"]["threads"], 2)
            self.assertEqual(fl["summary"]["active_runs"], 1)

            sc = fleet_ctl.get_schedules(cfg.t3_state_db, enabled_only=True, cfg=cfg)
            self.assertEqual(sc["summary"]["enabled"], 1)

            with mock.patch.object(fleet_ctl, "probe_gemproxy_ready", return_value={"passed": True, "url": cfg.gemproxy_url + "/health"}):
                ok_res = fleet_ctl.check_settle("t1", db_path=cfg.t3_state_db, cfg=cfg)
                self.assertTrue(ok_res["safe_to_settle"])

                blocked_res = fleet_ctl.check_settle("t2", db_path=cfg.t3_state_db, cfg=cfg)
                self.assertFalse(blocked_res["safe_to_settle"])
                self.assertFalse(blocked_res["checks"]["not_protected"]["passed"])

            with self.assertRaises(fleet_ctl.FleetCtlError):
                fleet_ctl.send_notify(title="hi", message="body", ntfy_url="", cfg=cfg)


class TestDesktopSync(unittest.TestCase):
    def test_plan_sync_blocks_secrets_and_excludes_junk(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            src = tmp / "proj"
            (src / "node_modules").mkdir(parents=True)
            (src / "node_modules" / "pkg.js").write_text("x", encoding="utf-8")
            (src / "app.py").write_text("print(1)", encoding="utf-8")
            (src / ".env").write_text("SECRET=1", encoding="utf-8")
            (src / "id.key").write_text("k", encoding="utf-8")
            (src / "cookies.json").write_text("{}", encoding="utf-8")

            plan = desktop_sync.plan_sync(src)
            arcnames = [e.arcname for e in plan.entries]
            self.assertEqual(arcnames, ["app.py"])
            self.assertEqual(sorted(plan.blocked_paths), [".env", "cookies.json", "id.key"])
            self.assertGreaterEqual(plan.excluded_count, 1)

            cfg = _make_cfg(tmp)
            res = desktop_sync.sync_to_desktop(src, dry_run=True, cfg=cfg)
            self.assertTrue(res["ok"])
            self.assertEqual(res["file_count"], 1)

            with self.assertRaises(ValueError):
                desktop_sync.resolve_remote_dest(src, dest="../escape", desktop_root="C:/Users/operator/Desktop/sync")


class TestBatteryGuardAndWeeklyUpdate(unittest.TestCase):
    def test_battery_guard_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = _make_cfg(tmp, alert_thread_id="thread-alert-1")
            st = tmp / "state.json"
            lg = tmp / "guard.log"
            sent: list[tuple[str, str]] = []

            dry = battery_guard.evaluate_once(
                threshold=5,
                dry_run=True,
                sim_percent=3,
                sim_ac=0,
                state_path=st,
                log_path=lg,
                cfg=cfg,
                power_reader=lambda: {"ac_line": 0, "on_battery": True, "percent": 3, "life_seconds": 300},
            )
            self.assertEqual(dry["action"], "would_trigger")

            live = battery_guard.evaluate_once(
                threshold=5,
                dry_run=False,
                sim_percent=3,
                sim_ac=0,
                state_path=st,
                log_path=lg,
                cfg=cfg,
                power_reader=lambda: {"ac_line": 0, "on_battery": True, "percent": 3, "life_seconds": 300},
                wind_down_sender=lambda msg, tid: (sent.append((tid, msg)) or (0, "ok")),
                phone_alerter=lambda pct: None,
            )
            self.assertEqual(live["action"], "triggered")
            self.assertEqual(len(sent), 1)
            self.assertIn("test-host", sent[0][1])

            reset = battery_guard.evaluate_once(
                threshold=5,
                dry_run=False,
                sim_percent=50,
                sim_ac=1,
                state_path=st,
                log_path=lg,
                cfg=cfg,
                power_reader=lambda: {"ac_line": 1, "on_battery": False, "percent": 50, "life_seconds": None},
            )
            self.assertEqual(reset["action"], "reset_armed")

    def test_weekly_update_deferred_and_receipt(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = _make_cfg(tmp)
            log_f = tmp / "u.jsonl"
            st_f = tmp / "u.json"
            summary, rc = t3_weekly_update.run_weekly_update(
                dry_run=False,
                log_file=log_f,
                status_file=st_f,
                apply_fn=lambda **kw: {"status": "blocked_active_threads", "installed_version": "0.9.0", "latest_version": "1.0.0", "update_available": True, "active_probe_ok": True, "active_thread_count": 2},
                cli_update_fn=lambda dry_run: {},
                cfg=cfg,
            )
            self.assertEqual(rc, 0)
            self.assertEqual(summary["outcome"], "deferred_active_threads")
            self.assertTrue(log_f.is_file())
            self.assertTrue(st_f.is_file())


class TestIsolatedAgyAndCheckpoints(unittest.TestCase):
    def test_isolated_agy_dry_run_and_boundaries(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            ws = tmp / "project"
            ws.mkdir()
            cfg = _make_cfg(tmp)

            with self.assertRaises(ValueError):
                isolated_agy.validate_proxy_url("https://example.com:443")
            with self.assertRaises(isolated_agy.WorkspaceScopeError):
                isolated_agy.validate_target_path(ws, ".env", cfg=cfg)
            with self.assertRaises(isolated_agy.WorkspaceScopeError):
                isolated_agy.validate_target_path(ws, "../outside.txt", cfg=cfg)

            rc, tel = isolated_agy.run_isolated_agy(
                ["acp"],
                workspace=ws,
                dry_run=True,
                base_env={"PATH": os.environ.get("PATH", ""), "OPENAI_API_KEY": "secret"},
                cfg=cfg,
            )
            self.assertEqual(rc, 0)
            self.assertEqual(tel["mcp_servers"], [])
            self.assertIn("OPENAI_API_KEY", tel["stripped_env_keys"])

    def test_checkpoint_blocks_and_tasks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = _make_cfg(tmp)
            conn = checkpoint_ctl.connect_db(cfg.boss_db_path, cfg=cfg)
            try:
                checkpoint_ctl.block_set(conn, "notes", "alpha beta")
                rep = checkpoint_ctl.block_replace(conn, "notes", "beta", "gamma")
                self.assertTrue(rep["ok"])
                checkpoint_ctl.task_upsert(conn, "run-1", "Demo", "running")
                rec = checkpoint_ctl.task_reconcile(conn, stale_seconds=1)
                self.assertTrue(rec["ok"])
            finally:
                conn.close()


class TestStage7ControlPlaneFixes(unittest.TestCase):
    def test_goals_md_path_uses_workspace_root(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = _make_cfg(tmp)
            self.assertEqual(cfg.goals_md_path, cfg.workspace_root / "GOALS.md")

    def test_boss_ctl_aliases_detection_redaction_and_ssh_guards(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = _make_cfg(tmp)
            parser = boss_ctl.build_parser(cfg)
            ns = parser.parse_args(["sync-to-peer", str(tmp), "--dry-run"])
            self.assertEqual(ns.command, "sync-to-peer")

            # Connector detection for bin/agy.cmd, agy.cmd, and gemproxy.py
            for rel in (("bin", "agy.cmd"), ("agy.cmd",), ("gemproxy.py",)):
                cdir = tmp / ("conn_" + "_".join(rel).replace(".", "_"))
                target = cdir.joinpath(*rel)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("echo ok", encoding="utf-8")
                c_cfg = _make_cfg(tmp, connector_install_dir=cdir)
                with mock.patch.object(boss_ctl.shutil, "which", return_value=None):
                    det = boss_ctl.detect_emulated_antigravity(c_cfg)
                self.assertTrue(det["installed"])

            # Redaction of Bearer, tskey-*, and URL credentials
            sample = "Bearer secretTok123 " + "tskey-" + "auth-abcdef123456 https://" + "alice:s3cr3t" + "@db.example.com/app"
            red = boss_ctl.redact_secrets(sample)
            self.assertNotIn("secretTok123", red)
            self.assertNotIn("tskey-" + "auth-abcdef123456", red)
            self.assertNotIn("s3cr3t", red)

            # Bidirectional link SSH injection guards + '--' separator
            bl = boss_ctl.run_bidirectional_link(
                dry_run=True,
                runner=lambda argv, t, s: (0, "[]", ""),
                cfg=cfg,
            )
            pair_cmd = bl["plan"]["to_peer"]["pair_cmd"]
            self.assertIn("--", pair_cmd)
            self.assertEqual(pair_cmd[pair_cmd.index("--") + 1], "operator@" + "peer.example.ts.net")

            for bad_kw in (
                {"ttl": "15m;id"},
                {"access": "full-access;id"},
                {"local_label": "bad label"},
                {"remote_t3": "t3;whoami"},
                {"peer_host": "-oProxyCommand=calc"},
            ):
                with self.assertRaises(ValueError):
                    boss_ctl.run_bidirectional_link(dry_run=True, cfg=cfg, **bad_kw)

    def test_boss_ctl_barrel_config_and_browser_env(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = _make_cfg(tmp, browser_root_dir=tmp / "alt_browser", browser_cdp_port=9333)
            b_py = cfg.kit_root / "browser" / "browser_ctl.py"
            b_py.parent.mkdir(parents=True, exist_ok=True)
            b_py.write_text("print('ok')", encoding="utf-8")

            captured: dict[str, object] = {}

            def fake_subproc(cmd, env=None, **kw):
                captured["cmd"] = cmd
                captured["env"] = env
                return mock.Mock(returncode=0)

            with mock.patch.object(boss_ctl.subprocess, "run", side_effect=fake_subproc):
                rc = boss_ctl._dispatch_barrel(["--config", str(tmp / "c.toml"), "browser", "status", "--json"], cfg)
            self.assertEqual(rc, 0)
            self.assertEqual(Path(captured["cmd"][3]), b_py)
            env_map = captured["env"]
            self.assertEqual(env_map["T3_KIT_BROWSER_PORT"], "9333")
            self.assertEqual(env_map["T3_KIT_BROWSER_ROOT"], str(cfg.browser_root_dir))
            self.assertIn("T3_KIT_CONFIG", env_map)

            # Positional '--json' value is preserved in engine barrel dispatch
            fwd_seen: list[list[str]] = []
            cfg_seen: list[object] = []
            with mock.patch.object(
                boss_ctl._boss_engine,
                "main",
                side_effect=lambda a, cfg=None: (fwd_seen.append(list(a)) or cfg_seen.append(cfg) or 0),
            ):
                rc2 = boss_ctl._dispatch_barrel(
                    ["--config", str(tmp / "c.toml"), "--json", "memory", "add", "--kind", "fact", "--title", "t", "--body", "--json"],
                    cfg,
                )
            self.assertEqual(rc2, 0)
            self.assertEqual(fwd_seen[0][-2:], ["--body", "--json"])
            self.assertEqual(cfg_seen, [cfg])

    def test_boss_engine_v2_probe_and_heartbeat_redaction(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = _make_cfg(tmp)
            v2_db = cfg.t3_state_db
            v2_db.parent.mkdir(parents=True, exist_ok=True)
            sconn = sqlite3.connect(str(v2_db))
            sconn.executescript(
                """
                CREATE TABLE orchestration_v2_projection_threads (
                    thread_id TEXT PRIMARY KEY,
                    project_id TEXT,
                    title TEXT,
                    archived_at TEXT,
                    deleted_at TEXT,
                    updated_at TEXT,
                    payload_json TEXT
                );
                CREATE TABLE orchestration_v2_projection_runs (
                    run_id TEXT PRIMARY KEY,
                    thread_id TEXT,
                    ordinal INTEGER,
                    provider TEXT,
                    status TEXT,
                    requested_at TEXT,
                    completed_at TEXT,
                    last_error TEXT
                );
                """
            )
            sconn.execute(
                "INSERT INTO orchestration_v2_projection_threads VALUES ('tv1', 'p1', 'V2 Worker', NULL, NULL, '2026-01-01T00:00:00Z', '{}')"
            )
            sconn.execute(
                "INSERT INTO orchestration_v2_projection_runs VALUES ('rv1', 'tv1', 1, 'emulated_antigravity', 'failed', '2026-01-01T00:00:00Z', '2026-01-01T00:01:00Z', ?)",
                ("Bearer superSecret999 " + "tskey-" + "k12345678 https://" + "u:pw123" + "@example.com/x",),
            )
            sconn.commit()
            sconn.close()

            probe = boss_engine.probe_t3_threads(v2_db, cfg=cfg)
            self.assertTrue(probe["available"])
            self.assertEqual(len(probe["failed"]), 1)
            self.assertNotIn("superSecret999", probe["failed"][0]["last_error"])
            self.assertNotIn("tskey-k12345678", probe["failed"][0]["last_error"])
            self.assertNotIn("pw123", probe["failed"][0]["last_error"])

            conn = boss_engine.connect_db(cfg.boss_db_path, cfg=cfg)
            try:
                sent_bodies: list[str] = []
                boss_engine.run_heartbeat(
                    conn,
                    ntfy_url="http://127.0.0.1:8446/test",
                    dry_run=False,
                    auto_restart_browser=False,
                    http_getter=lambda url, timeout: (True, 200, {"status": "ready"}, ""),
                    sender=lambda u, t, b, priority="default": (sent_bodies.append(b) or (True, "http=200")),
                    cfg=cfg,
                )
                self.assertTrue(any("V2 Worker" in b for b in sent_bodies))
                for b in sent_bodies:
                    self.assertNotIn("superSecret999", b)
                row = conn.execute("SELECT summary_json FROM heartbeat_runs ORDER BY id DESC LIMIT 1").fetchone()
                self.assertNotIn("superSecret999", row["summary_json"])
            finally:
                conn.close()

    def test_desktop_sync_containment_ssh_and_expanded_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            src = tmp / "proj"
            src.mkdir()
            (src / "ok.txt").write_text("ok", encoding="utf-8")
            for secret_name in ("id_rsa", "id_ed25519", "cert.pfx", "cert.p12", "sec.age", "k.dpapi", "state.sqlite-wal", "accounts.json"):
                (src / secret_name).write_text("x", encoding="utf-8")

            plan = desktop_sync.plan_sync(src)
            self.assertEqual([e.arcname for e in plan.entries], ["ok.txt"])
            self.assertEqual(len(plan.blocked_paths), 8)

            # Containment inside desktop_root and rejecting '%'
            root = "C:/Users/operator/Desktop/sync"
            self.assertEqual(desktop_sync.resolve_remote_dest(src, dest=f"{root}/sub", desktop_root=root), f"{root}/sub")
            with self.assertRaises(ValueError):
                desktop_sync.resolve_remote_dest(src, dest="C:/Windows/System32", desktop_root=root)
            with self.assertRaises(ValueError):
                desktop_sync.resolve_remote_dest(src, dest="sub/%COMSPEC%", desktop_root=root)

            ssh_cmd = desktop_sync.build_ssh_extract_cmd(host="peer.example.com", user="op", remote_dest=f"{root}/sub")
            self.assertIn("--", ssh_cmd)
            self.assertEqual(ssh_cmd[ssh_cmd.index("--") + 1], "op@peer.example.com")

    def test_isolated_agy_and_sandbox_env_fixes(self) -> None:
        from control_plane import sandbox_run

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            ws = tmp / "ws"
            ws.mkdir()
            cdir = tmp / "conn"
            cdir.mkdir()
            agy_cmd = cdir / "agy.cmd"
            agy_cmd.write_text("@echo off\r\n", encoding="utf-8")
            cfg = _make_cfg(tmp, connector_install_dir=cdir)

            self.assertEqual(isolated_agy.resolve_default_agy_bin(cfg), agy_cmd)
            self.assertFalse(hasattr(isolated_agy, "FORBIDDEN_MCP_SERVERS"))
            blocked = isolated_agy.get_blocked_sensitive_paths(cfg=cfg)
            self.assertIn(cfg.browser_root_dir, blocked)
            self.assertIn(cdir / "profile-chrome", blocked)

            # Probe bypass fix: ['acp', '--help'] must still inject isolation flags
            rewritten = isolated_agy.rewrite_agy_args(
                ["acp", "--help"],
                workspace=ws,
                app_data_dir=tmp / "ad",
                gemini_dir=tmp / "gd",
                settings_path=tmp / "s.json",
            )
            self.assertIn("--app-data-dir", rewritten)

            # .cmd metacharacter injection rejected when gemproxy.py is absent
            with self.assertRaises(ValueError):
                isolated_agy.run_isolated_agy(["acp", "--foo", "a&calc"], workspace=ws, agy_bin=agy_cmd, dry_run=True, cfg=cfg)

            # Direct python gemproxy.py agy launch when gemproxy.py sits beside agy.cmd
            gp_py = cdir / "gemproxy.py"
            gp_py.write_text("print('ok')", encoding="utf-8")
            rc, tel = isolated_agy.run_isolated_agy(["acp"], workspace=ws, agy_bin=agy_cmd, dry_run=True, cfg=cfg)
            self.assertEqual(rc, 0)
            self.assertEqual(Path(tel["command"][1]), gp_py)
            self.assertEqual(tel["command"][2], "agy")

            # Sandbox env scrubs NTFY_URL, DATABASE_URL, REDIS_URL, and *_URL with @
            cleaned, stripped = sandbox_run.build_sandbox_env(
                tmp / "sb",
                base_env={
                    "PATH": "/usr/bin",
                    "NTFY_URL": "https://" + "ntfy.sh/topic",
                    "DATABASE_URL": "postgres://" + "u:p" + "@h/db",
                    "REDIS_URL": "redis://" + ":p" + "@h:6379/0",
                    "CUSTOM_SVC_URL": "https://" + "user:pass" + "@example.com/api",
                    "PUBLIC_URL": "https://example.com",
                },
            )
            for k in ("NTFY_URL", "DATABASE_URL", "REDIS_URL", "CUSTOM_SVC_URL"):
                self.assertIn(k, stripped)
                self.assertNotIn(k, cleaned)
            self.assertIn("PUBLIC_URL", cleaned)

    def test_weekly_update_and_battery_guard_fixes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = _make_cfg(tmp)
            cli_called: list[bool] = []
            seen_cfg: list[object] = []

            summary, rc = t3_weekly_update.run_weekly_update(
                dry_run=False,
                log_file=tmp / "u.jsonl",
                status_file=tmp / "u.json",
                apply_fn=lambda **kw: (seen_cfg.append(kw.get("cfg")) or {"status": "blocked_active_threads", "active_probe_ok": True, "active_thread_count": 1}),
                cli_update_fn=lambda dry_run: (cli_called.append(True) or {}),
                cfg=cfg,
            )
            self.assertEqual(rc, 0)
            self.assertEqual(seen_cfg, [cfg])
            self.assertEqual(cli_called, [])

            if os.name == "nt":
                resolved = t3_weekly_update._resolve_cli_bin(
                    "npm",
                    which_fn=lambda name: "C:/Program Files/nodejs/npm.cmd" if name == "npm.cmd" else "C:/Program Files/nodejs/npm.ps1",
                )
                self.assertTrue(resolved and resolved.lower().endswith("npm.cmd"))

            # Battery guard rejects invalid thread_id and .cmd metacharacters
            with self.assertRaises(ValueError):
                battery_guard.send_t3_wind_down("hello", "bad&id")
            if os.name == "nt":
                with mock.patch.object(battery_guard, "_resolve_t3_cmd", return_value="C:/t3/t3.cmd"):
                    with self.assertRaises(ValueError):
                        battery_guard.send_t3_wind_down("hello & calc", "thread-1")

    def test_boss_ctl_barrel_end_to_end_leading_and_trailing_config(self) -> None:
        import http.server
        import io
        import threading
        from contextlib import redirect_stdout

        class _HealthHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                body = b'{"status":"ready"}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:
                return

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _HealthHandler)
        srv_thread = threading.Thread(target=srv.serve_forever, daemon=True)
        srv_thread.start()
        try:
            health_base = f"http://127.0.0.1:{srv.server_address[1]}"
            clean_env = {
                k: v
                for k, v in os.environ.items()
                if k != "GEMPROXY_URL" and not k.startswith("T3_KIT_")
            }
            with tempfile.TemporaryDirectory() as td, mock.patch.dict(os.environ, clean_env, clear=True):
                tmp = Path(td)
                ws = tmp / "ws"
                ws.mkdir()
                kit = tmp / "kit"
                kit.mkdir()
                t3_db = tmp / "custom_t3.sqlite"
                sconn = sqlite3.connect(str(t3_db))
                sconn.executescript(
                    """
                    CREATE TABLE projection_projects (project_id TEXT PRIMARY KEY, title TEXT, workspace_root TEXT, deleted_at TEXT);
                    CREATE TABLE orchestration_v2_projection_threads (thread_id TEXT PRIMARY KEY, project_id TEXT, title TEXT, archived_at TEXT, deleted_at TEXT, updated_at TEXT, payload_json TEXT);
                    CREATE TABLE orchestration_v2_projection_runs (run_id TEXT PRIMARY KEY, thread_id TEXT, ordinal INTEGER, provider TEXT, status TEXT, requested_at TEXT, completed_at TEXT, last_error TEXT);
                    CREATE TABLE orchestration_v2_projection_subagents (subagent_id TEXT PRIMARY KEY, thread_id TEXT, status TEXT, completed_at TEXT);
                    """
                )
                sconn.execute("INSERT INTO projection_projects VALUES ('p1', 'CustomProj', ?, NULL)", (str(ws),))
                sconn.execute("INSERT INTO orchestration_v2_projection_threads VALUES ('t-custom', 'p1', 'Custom Thread', NULL, NULL, '2026-01-01T00:00:00Z', '{}')")
                sconn.execute("INSERT INTO orchestration_v2_projection_runs VALUES ('r1', 't-custom', 1, 'emulated_antigravity', 'completed', '2026-01-01T00:00:00Z', '2026-01-01T00:01:00Z', '')")
                sconn.commit()
                sconn.close()

                cfg_file = tmp / "custom.toml"
                cfg_file.write_text(
                    f'[kit]\nhost_name = "custom-barrel-host"\nworkspace_root = "{ws.as_posix()}"\nkit_root = "{kit.as_posix()}"\n\n[t3]\nstate_db = "{t3_db.as_posix()}"\n\n[connector]\ngemproxy_url = "{health_base}"\n',
                    encoding="utf-8",
                )

                # Leading --config on fleet
                buf1 = io.StringIO()
                with redirect_stdout(buf1):
                    rc1 = boss_ctl.main(["--config", str(cfg_file), "--json", "fleet"])
                self.assertEqual(rc1, 0)
                self.assertIn("t-custom", buf1.getvalue())

                # Trailing --config on check-settle (100% deterministic via ephemeral /health server)
                buf2 = io.StringIO()
                with redirect_stdout(buf2):
                    rc2 = boss_ctl.main(["check-settle", "t-custom", "--config", str(cfg_file), "--json"])
                self.assertEqual(rc2, 0)
                cs_payload = json.loads(buf2.getvalue())
                self.assertTrue(cs_payload["safe_to_settle"])
                self.assertEqual(cs_payload["checks"]["gemproxy_ready"]["url"], f"{health_base}/health")

                # Trailing --config on goal next + direct boss_engine.main + checkpoint block list
                buf3 = io.StringIO()
                with redirect_stdout(buf3):
                    rc3 = boss_ctl.main(["goal", "next", "--config", str(cfg_file), "--json"])
                self.assertEqual(rc3, 0)
                self.assertTrue((kit / "runtime" / "boss_state.sqlite3").is_file())

                buf3b = io.StringIO()
                with redirect_stdout(buf3b):
                    rc3b = boss_engine.main(["goal", "next", "--config", str(cfg_file), "--json"])
                self.assertEqual(rc3b, 0)

                # Bare trailing --config without value must fail cleanly (never silently use default)
                with self.assertRaises(SystemExit) as cm:
                    boss_ctl.main(["goal", "next", "--config"])
                self.assertNotEqual(cm.exception.code, 0)

                buf4 = io.StringIO()
                with redirect_stdout(buf4):
                    rc4 = boss_ctl.main(["checkpoint", "block", "list", "--config", str(cfg_file), "--json"])
                self.assertEqual(rc4, 0)
                self.assertIn("custom-barrel-host", buf4.getvalue())

                # battery_guard --config CLI flag + spaced .cmd path execution on Windows
                buf5 = io.StringIO()
                with redirect_stdout(buf5):
                    rc5 = battery_guard.main(["--config", str(cfg_file), "--dry-run", "--simulate-percent", "50", "--simulate-ac", "1", "--json"])
                self.assertEqual(rc5, 0)
                self.assertIn("\"ok\": true", buf5.getvalue().lower())

                if os.name == "nt":
                    spaced_dir = tmp / "dir with space"
                    spaced_dir.mkdir()
                    echo_cmd = spaced_dir / "fake_t3.cmd"
                    echo_cmd.write_text("@echo off\r\necho OK %~1 %~2 %~3 %~4\r\n", encoding="utf-8")
                    with mock.patch.object(battery_guard, "_resolve_t3_cmd", return_value=str(echo_cmd)):
                        rc_sp, out_sp = battery_guard.send_t3_wind_down("hello spaced world", "thr-1")
                    self.assertEqual(rc_sp, 0, msg=out_sp)
                    self.assertIn("hello spaced world", out_sp)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_default_http_probe_and_check_gemproxy_large_2mb_health_json(self) -> None:
        import http.server
        import threading

        payload = {
            "status": "ready",
            "account": "operator@example.com",
            "busy": 3,
            "errors": 1,
            "requests": 2852,
            "tag_conversations": {f"tag-{i}": "x" * 2048 for i in range(600)},
            "conversations": [{"id": f"c-{i}", "data": "y" * 2048} for i in range(600)],
        }
        body = json.dumps(payload).encode("utf-8")
        self.assertGreater(len(body), 2 * 1024 * 1024)

        class _LargeHealthHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: object) -> None:
                return

            def do_GET(self) -> None:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _LargeHealthHandler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as td:
                cfg = _make_cfg(Path(td))
                url = f"http://127.0.0.1:{httpd.server_address[1]}/health"
                gp = boss_ctl.check_gemproxy(http_probe=boss_ctl.default_http_probe, url=url, cfg=cfg)
        finally:
            httpd.shutdown()
            httpd.server_close()

        self.assertTrue(gp["ok"])
        self.assertTrue(gp["reachable"])
        self.assertEqual(gp["status_code"], 200)
        self.assertEqual(gp["status"], "ready")
        self.assertEqual(gp["account"], "operator@example.com")
        self.assertEqual(gp["busy"], 3)
        self.assertEqual(gp["errors"], 1)
        self.assertEqual(gp["requests"], 2852)
        self.assertFalse(gp["sso_reauth_needed"])

    def test_check_settle_native_subagent_threads(self) -> None:
        import http.server
        import threading

        class _ReadyHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: object) -> None:
                return

            def do_GET(self) -> None:
                body = b'{"status":"ready"}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _ReadyHandler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            gp_url = f"http://127.0.0.1:{httpd.server_address[1]}/health"
            with tempfile.TemporaryDirectory() as td:
                tmp = Path(td)
                cfg = _make_cfg(tmp, gemproxy_url=gp_url)
                sub_db = tmp / "native_subagents.sqlite"
                conn = sqlite3.connect(str(sub_db))
                conn.executescript(
                    """
                    CREATE TABLE projection_projects (project_id TEXT PRIMARY KEY, title TEXT NOT NULL, workspace_root TEXT NOT NULL, deleted_at TEXT);
                    CREATE TABLE orchestration_v2_projection_threads (
                        thread_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, title TEXT NOT NULL,
                        archived_at TEXT, deleted_at TEXT, updated_at TEXT NOT NULL, payload_json TEXT NOT NULL
                    );
                    CREATE TABLE orchestration_v2_projection_runs (
                        run_id TEXT PRIMARY KEY, thread_id TEXT NOT NULL, ordinal INTEGER NOT NULL,
                        provider TEXT NOT NULL, status TEXT NOT NULL, requested_at TEXT NOT NULL, completed_at TEXT
                    );
                    CREATE TABLE orchestration_v2_projection_subagents (
                        subagent_id TEXT PRIMARY KEY,
                        thread_id TEXT NOT NULL,
                        child_thread_id TEXT,
                        origin TEXT NOT NULL,
                        provider TEXT NOT NULL,
                        status TEXT NOT NULL,
                        started_at TEXT,
                        completed_at TEXT,
                        updated_at TEXT NOT NULL
                    );
                    """
                )
                conn.execute("INSERT INTO projection_projects VALUES ('p1', 'Demo Project', ?, NULL)", (str(tmp),))
                conn.executemany(
                    "INSERT INTO orchestration_v2_projection_threads VALUES (?, ?, ?, ?, ?, ?, ?)",
                    [
                        ("thread:subagent:done", "p1", "Finished native worker", None, None, "2026-12-17T17:19:07Z", "{}"),
                        ("thread:subagent:running", "p1", "Active native worker", None, None, "2026-12-17T17:24:00Z", "{}"),
                        ("thread:subagent:idle-no-ts", "p1", "Idle without completed_at", None, None, "2026-12-17T17:20:00Z", "{}"),
                        ("thread:subagent:with-child", "p1", "Finished parent subagent", None, None, "2026-12-17T17:21:00Z", "{}"),
                        ("thread:subagent:dup-active", "p1", "Re-invoked subagent", None, None, "2026-12-17T17:22:00Z", "{}"),
                    ],
                )
                conn.executemany(
                    "INSERT INTO orchestration_v2_projection_subagents VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        ("s-done", "mcp:parent", "thread:subagent:done", "provider_native", "emulated_antigravity", "idle", "2026-12-17T17:14:00Z", "2026-12-17T17:19:07Z", "2026-12-17T17:19:07Z"),
                        ("s-running", "mcp:parent", "thread:subagent:running", "provider_native", "emulated_antigravity", "running", "2026-12-17T17:24:00Z", None, "2026-12-17T17:24:30Z"),
                        ("s-idle-no-ts", "mcp:parent", "thread:subagent:idle-no-ts", "provider_native", "emulated_antigravity", "idle", "2026-12-17T17:18:00Z", None, "2026-12-17T17:20:00Z"),
                        ("s-with-child", "mcp:parent", "thread:subagent:with-child", "provider_native", "emulated_antigravity", "idle", "2026-12-17T17:18:00Z", "2026-12-17T17:21:00Z", "2026-12-17T17:21:00Z"),
                        ("s-grandchild", "thread:subagent:with-child", "thread:subagent:grandchild", "provider_native", "emulated_antigravity", "running", "2026-12-17T17:21:05Z", None, "2026-12-17T17:21:10Z"),
                        ("s-dup-1", "mcp:parent", "thread:subagent:dup-active", "provider_native", "emulated_antigravity", "idle", "2026-12-17T17:10:00Z", "2026-12-17T17:15:00Z", "2026-12-17T17:15:00Z"),
                        ("s-dup-2", "mcp:parent", "thread:subagent:dup-active", "provider_native", "emulated_antigravity", "running", "2026-12-17T17:22:00Z", None, "2026-12-17T17:22:05Z"),
                    ],
                )
                conn.commit()
                conn.close()

                ok_res = fleet_ctl.check_settle("thread:subagent:done", db_path=sub_db, gemproxy_url=gp_url, cfg=cfg)
                self.assertTrue(ok_res["safe_to_settle"])
                self.assertTrue(ok_res["checks"]["latest_run_completed"]["passed"])
                self.assertEqual(ok_res["checks"]["latest_run_completed"]["subagent"]["completed_at"], "2026-12-17T17:19:07Z")

                for blocked_tid in (
                    "thread:subagent:running",
                    "thread:subagent:idle-no-ts",
                    "thread:subagent:with-child",
                    "thread:subagent:dup-active",
                ):
                    res_b = fleet_ctl.check_settle(blocked_tid, db_path=sub_db, gemproxy_url=gp_url, cfg=cfg)
                    self.assertFalse(res_b["safe_to_settle"], f"expected {blocked_tid} to be blocked")
                    self.assertGreaterEqual(len(res_b["blockers"]), 1)
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_custom_favicon_never_overwritten_in_project_icons_and_engine(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = _make_cfg(tmp)
            db_path = tmp / "projects.sqlite"
            conn = sqlite3.connect(str(db_path))
            conn.execute(
                """
                CREATE TABLE projection_projects (
                    project_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    workspace_root TEXT,
                    project_icon_json TEXT,
                    favicon_path TEXT,
                    deleted_at TEXT,
                    archived_at TEXT
                )
                """
            )
            conn.executemany(
                "INSERT INTO projection_projects VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    ("p-fav", "Custom Branded", str(tmp), None, str(tmp / "favicon.png"), None, None),
                    ("p-miss", "Plain Project", str(tmp), None, None, None, None),
                ],
            )
            conn.commit()
            conn.close()

            plan = boss_ctl.plan_project_icons(db_path=db_path, include_favicons=True, cfg=cfg)
            self.assertEqual([item["project_id"] for item in plan["items"]], ["p-miss"])

            applied_ids: list[str] = []
            def fake_runner(argv, timeout_s, stdin_text):
                data = json.loads(stdin_text or "{}")
                applied_ids.append(data["projectId"])
                return (0, "{}", "")

            res = boss_ctl.apply_project_icons(
                db_path=db_path,
                include_favicons=True,
                mcp_call_bin="fake-mcp-call",
                runner=fake_runner,
                cfg=cfg,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(applied_ids, ["p-miss"])

            missing = boss_engine.probe_missing_project_icons(db_path, include_favicons=True, cfg=cfg)
            self.assertEqual([m["project_id"] for m in missing], ["p-miss"])


if __name__ == "__main__":
    unittest.main()
