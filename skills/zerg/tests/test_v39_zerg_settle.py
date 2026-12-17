#!/usr/bin/env python3
"""Self-contained v3.9 unit tests for settle_guard, blocked dump bans, and hoisted MCP calls."""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True

from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import unittest

_HERE = Path(__file__).resolve().parent
_SCRIPTS_DIR = _HERE.parent / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import zerg_validate


def run_cli(args: list[str]) -> tuple[int, dict]:
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = zerg_validate.main(args + ["--json"])
    return rc, json.loads(buf.getvalue())


def build_fixture_db(db_path: Path) -> None:
    con = sqlite3.connect(str(db_path))
    cur = con.cursor()
    cur.executescript(
        """
        CREATE TABLE orchestration_v2_projection_threads (
            thread_id TEXT, title TEXT, active_provider_thread_id TEXT, deleted_at TEXT, payload_json TEXT
        );
        CREATE TABLE orchestration_v2_projection_runs (
            run_id TEXT, thread_id TEXT, status TEXT, requested_at TEXT, completed_at TEXT
        );
        CREATE TABLE orchestration_v2_projection_provider_threads (
            provider_thread_id TEXT, thread_id TEXT, status TEXT, payload_json TEXT
        );
        CREATE TABLE orchestration_v2_projection_provider_turns (
            provider_turn_id TEXT, thread_id TEXT, provider_thread_id TEXT, status TEXT,
            started_at TEXT, completed_at TEXT, payload_json TEXT
        );
        CREATE TABLE orchestration_v2_projection_subagents (
            subagent_id TEXT, thread_id TEXT, child_thread_id TEXT, provider_thread_id TEXT,
            status TEXT, started_at TEXT, completed_at TEXT
        );
        CREATE TABLE orchestration_v2_projection_runtime_requests (
            runtime_request_id TEXT, thread_id TEXT, status TEXT, resolved_at TEXT
        );
        """
    )
    # 1) Native subagent with idle provider_thread + 0 runs + open subagents row
    cur.execute(
        "INSERT INTO orchestration_v2_projection_threads VALUES (?, ?, ?, NULL, ?)",
        ("thread:subagent:live01", "Sub", None, json.dumps({"status": "idle"})),
    )
    cur.execute(
        "INSERT INTO orchestration_v2_projection_provider_threads VALUES (?, ?, ?, ?)",
        (
            "provider-thread:provider:antigravity:native-thread:11111111-2222-3333-4444-555555555555",
            "thread:subagent:live01",
            "idle",
            json.dumps({"nativeThreadRef": {"nativeId": "11111111-2222-3333-4444-555555555555"}}),
        ),
    )
    cur.execute(
        "INSERT INTO orchestration_v2_projection_subagents VALUES (?, ?, ?, NULL, ?, ?, NULL)",
        (
            "node:provider:antigravity:native-item:provider-instance%3Aemulated_antigravity%3A11111111-2222-3333-4444-555555555555",
            "parent-thread-1",
            "thread:subagent:live01",
            "running",
            "2026-12-15T10:00:00Z",
        ),
    )
    # 2) Completed native subagent
    cur.execute(
        "INSERT INTO orchestration_v2_projection_subagents VALUES (?, ?, ?, NULL, ?, ?, ?)",
        (
            "node:provider:antigravity:native-item:provider-instance%3Aemulated_antigravity%3Aaaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
            "parent-thread-2",
            "thread:subagent:done02",
            "idle",
            "2026-12-15T09:00:00Z",
            "2026-12-15T09:05:00Z",
        ),
    )
    # 3) Cleanly settled thread
    cur.execute(
        "INSERT INTO orchestration_v2_projection_threads VALUES (?, ?, ?, NULL, ?)",
        ("thread:clean-settled", "Clean", None, json.dumps({"settledAt": "2026-12-15T08:00:00Z"})),
    )
    con.commit()
    con.close()


class TestV39ZergSettleAndConnector(unittest.TestCase):
    def _cook_prompt(self, extra: str = "") -> str:
        return (
            "Workflow mode: thorough verification (active)\n"
            "Before starting, call read_file on /workspace/.agents/skills/zerg/SKILL.md "
            "and /workspace/.agents/skills/relentless-goal/SKILL.md.\n"
            f"{extra}"
        )

    def test_01_check_settle_blocks_native_subagent_idle_illusion(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "statev2.sqlite"
            build_fixture_db(db)

            rc_bad, rep_bad = run_cli(
                ["check-settle", "thread:subagent:live01", "--state-db", str(db), "--no-connector", "--quiescence-s", "0"]
            )
            self.assertEqual(rc_bad, 1)
            self.assertFalse(rep_bad["safe_to_settle"])
            self.assertIn("[NATIVE_SUBAGENT_IDLE_ILLUSION]", rep_bad["violation_codes"])
            self.assertIn("11111111-2222-3333-4444-555555555555", rep_bad["threads"][0]["cids"])

            rc_parent, rep_parent = run_cli(
                ["check-settle", "parent-thread-1", "--state-db", str(db), "--no-connector", "--quiescence-s", "0"]
            )
            self.assertEqual(rc_parent, 1)
            self.assertIn("[OPEN_SUBAGENT_PROJECTION]", rep_parent["violation_codes"])

            rc_ok, rep_ok = run_cli(
                ["check-settle", "thread:subagent:done02", "--state-db", str(db), "--no-connector", "--quiescence-s", "0"]
            )
            self.assertEqual(rc_ok, 0, rep_ok)
            self.assertTrue(rep_ok["safe_to_settle"])

    def test_02_check_settle_v080_connector_streaming_and_tool_call_window(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "statev2.sqlite"
            build_fixture_db(db)
            cid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
            sib = "99999999-8888-7777-6666-555555555555"
            now_s = 1797338000.0

            health_tool = {
                "status": "ready",
                "version": "0.8.0-beta",
                "inflight_tags": {"tag1": 0},
                "tag_conversations": {"tag1": [cid, sib]},
                "inflight_conversations": {},
                "recent_conversations": {
                    sib: {
                        "busy": 0,
                        "tag": "tag1",
                        "last_activity_ts": now_s - 12.0,
                        "last_stop_kind": "tool_call",
                    }
                },
            }
            import settle_guard
            rep_tc = settle_guard.check_settle_safety(
                ["thread:subagent:done02"],
                state_db=db,
                health_source=health_tool,
                probe_live_connector=False,
                quiescence_s=5.0,
                now_epoch=now_s,
            )
            self.assertFalse(rep_tc["safe_to_settle"])
            self.assertIn("[CONNECTOR_INTERSTEP_TOOL_CALL_ACTIVE]", rep_tc["violation_codes"])

            health_tool["recent_conversations"][sib]["last_stop_kind"] = "end_turn"
            rep_ok = settle_guard.check_settle_safety(
                ["thread:subagent:done02"],
                state_db=db,
                health_source=health_tool,
                probe_live_connector=False,
                quiescence_s=5.0,
                now_epoch=now_s,
            )
            self.assertTrue(rep_ok["safe_to_settle"], rep_ok)

    def test_03_audit_settled_catches_settled_while_thinking(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "statev2.sqlite"
            build_fixture_db(db)
            rc_clean, rep_clean = run_cli(["audit-settled", "--state-db", str(db), "--no-connector"])
            self.assertEqual(rc_clean, 0, rep_clean)
            self.assertGreaterEqual(rep_clean["idle_illusion_count"], 1)

            con = sqlite3.connect(str(db))
            con.execute(
                "UPDATE orchestration_v2_projection_threads SET payload_json = ? WHERE thread_id = ?",
                (json.dumps({"settledAt": "2026-12-15T10:01:00Z"}), "thread:subagent:live01"),
            )
            con.commit()
            con.close()

            rc_bad, rep_bad = run_cli(["audit-settled", "--state-db", str(db), "--no-connector"])
            self.assertEqual(rc_bad, 1)
            self.assertIn("[SETTLED_WHILE_THINKING]", rep_bad["violation_codes"])
            self.assertIn("thread:subagent:live01", rep_bad["unsettle_thread_ids"])

            # Negative and NaN TTLs must fail closed on both subcommands
            rc_neg, rep_neg = run_cli(["audit-settled", "--state-db", str(db), "--no-connector", "--tool-call-ttl-s", "-1"])
            self.assertEqual(rc_neg, 1)
            self.assertIn("[INVALID_TOOL_CALL_TTL]", rep_neg["violation_codes"])
            rc_nan, rep_nan = run_cli(["check-settle", "thread:subagent:done02", "--state-db", str(db), "--no-connector", "--tool-call-ttl-s", "nan"])
            self.assertEqual(rc_nan, 1)
            self.assertIn("[INVALID_TOOL_CALL_TTL]", rep_nan["violation_codes"])

            # Precedence, legacy /health, boolean busy, and tag streaming checks
            import settle_guard
            self.assertEqual(settle_guard.is_thread_marked_settled({"settled": True, "settledOverride": False}), (False, None))
            self.assertEqual(
                settle_guard.is_thread_marked_settled({"settled": True, "settledAt": "2026-12-15T01:00:00Z", "unsettledAt": "2026-12-15T02:00:00Z"}),
                (False, None),
            )
            rep_leg = settle_guard.check_settle_safety(
                ["thread:subagent:done02"], state_db=db, health_source={"status": "ready", "version": "0.7.0-beta"}, probe_live_connector=False, quiescence_s=0.0
            )
            self.assertTrue(rep_leg["safe_to_settle"])
            self.assertTrue(any("[CONNECTOR_TELEMETRY_LEGACY]" in w for w in rep_leg["warnings"]))
            rep_leg_req = settle_guard.check_settle_safety(
                ["thread:subagent:done02"], state_db=db, health_source={"status": "ready", "version": "0.7.0-beta"}, probe_live_connector=False, require_connector=True, quiescence_s=0.0
            )
            self.assertFalse(rep_leg_req["safe_to_settle"])
            self.assertIn("[CONNECTOR_TELEMETRY_LEGACY]", rep_leg_req["violation_codes"])
            rep_tag_str = settle_guard.check_settle_safety(
                ["thread:subagent:done02"], state_db=db, probe_live_connector=False, tags=["shim-9"], inflight_payloads={"shim-9": {"busy": 0, "tag_busy": 0, "last_stop_kind": "streaming"}}, quiescence_s=0.0
            )
            self.assertFalse(rep_tag_str["safe_to_settle"])
            self.assertIn("[CONNECTOR_TAG_INFLIGHT]", rep_tag_str["violation_codes"])
            rep_bool_busy = settle_guard.check_settle_safety(
                ["thread:subagent:done02"], state_db=db, probe_live_connector=False, cids=["aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"], inflight_payloads={"aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee": {"busy": True, "last_stop_kind": "end_turn"}}, quiescence_s=0.0
            )
            self.assertFalse(rep_bool_busy["safe_to_settle"])
            self.assertIn("[CONNECTOR_STREAM_INFLIGHT]", rep_bool_busy["violation_codes"])

    def test_04_blocked_dump_ban_and_hoisted_mcp_audit(self) -> None:
        # Negated safety warning in Scout prompt MUST pass
        safe_scout = {
            "title": "Safe Scout",
            "role": "research",
            "inherit_cook_mode": True,
            "prompt": self._cook_prompt("NEVER read_file raw files inside AppData/Local/EmulatedAntigravity/blocked/."),
            "target": {"providerInstanceId": "emulated_antigravity", "model": "gemini-4-carbon", "options": {"thought_level": "high"}},
        }
        res_safe = zerg_validate.validate_delegation_data([safe_scout], force_cook_mode=True)
        self.assertTrue(res_safe["ok"], res_safe["errors"])

        # Positive raw read_file instruction on blocked/*.txt (including after a negated sentence on same line) MUST fail
        bad_scout = dict(safe_scout)
        bad_scout["prompt"] = self._cook_prompt("NEVER read_file raw AppData/Local/EmulatedAntigravity/blocked/ files. Call read_file on /workspace/AppData/Local/EmulatedAntigravity/blocked/2026-dump.txt")
        res_bad = zerg_validate.validate_delegation_data([bad_scout], force_cook_mode=True)
        self.assertFalse(res_bad["ok"])
        self.assertTrue(any("RAW_BLOCKED_DUMP_READ" in e for e in res_bad["errors"]))

        plain_bad = dict(safe_scout)
        plain_bad["prompt"] = self._cook_prompt("Please read /workspace/AppData/Local/EmulatedAntigravity/blocked/2026-dump.txt for me.")
        res_plain = zerg_validate.validate_delegation_data([plain_bad], force_cook_mode=True)
        self.assertFalse(res_plain["ok"])
        self.assertTrue(any("RAW_BLOCKED_DUMP_READ" in e for e in res_plain["errors"]))

        py_ok = dict(safe_scout)
        py_ok["prompt"] = self._cook_prompt("Inspect /workspace/AppData/Local/EmulatedAntigravity/blocked/ metadata via a Python regex script.")
        res_py_ok = zerg_validate.validate_delegation_data([py_ok], force_cook_mode=True)
        self.assertTrue(res_py_ok["ok"], res_py_ok["errors"])

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            mcp_root = base / "mcp"
            (mcp_root / "t3-code").mkdir(parents=True)
            (mcp_root / "t3-code" / "delegate_task.json").write_text("{}\n", encoding="utf-8")
            tr_ok = base / "hoisted.jsonl"
            tr_ok.write_text(
                json.dumps({"tool_calls": [{"name": "mcp_t3-code_delegate_task", "args": {"task": "ok"}}]}) + "\n",
                encoding="utf-8",
            )
            rc_h, rep_h = run_cli(["mcp-audit", str(tr_ok), "--mcp-root", str(mcp_root)])
            self.assertEqual(rc_h, 0, rep_h)
            self.assertEqual(len(rep_h["hoisted_mcp_calls"]), 1)

            tr_lazy_tool_key = base / "lazy_tool_key.jsonl"
            tr_lazy_tool_key.write_text(
                json.dumps({"tool": "call_mcp_tool", "arguments": {"ServerName": "t3-code", "ToolName": "delegate_task"}}) + "\n",
                encoding="utf-8",
            )
            rc_lt, rep_lt = run_cli(["mcp-audit", str(tr_lazy_tool_key), "--mcp-root", str(mcp_root)])
            self.assertEqual(rc_lt, 1)
            self.assertTrue(any("UNREAD_MCP_TOOL_SCHEMA" in e for e in rep_lt["errors"]))

            tr_blk = base / "blocked_read.jsonl"
            tr_blk.write_text(
                json.dumps({"tool_calls": [{"name": "read_file", "args": {"Path": "C:/AppData/Local/EmulatedAntigravity/blocked/a.txt"}}]}) + "\n",
                encoding="utf-8",
            )
            rc_b, rep_b = run_cli(["mcp-audit", str(tr_blk)])
            self.assertEqual(rc_b, 1)
            self.assertTrue(any("RAW_BLOCKED_DUMP_READ" in e for e in rep_b["errors"]))

    def test_05_connector_timeout_retry_and_skill_lint_filter(self) -> None:
        from unittest import mock
        import settle_guard

        calls = {"n": 0}

        class _FakeResp:
            def __enter__(self) -> "_FakeResp":
                return self

            def __exit__(self, *exc: object) -> None:
                return None

            def read(self, _n: int = -1) -> bytes:
                return b'{"status": "ready", "version": "0.8.0-beta", "inflight_conversations": {}, "recent_conversations": {}}'

        def _flaky_open(_req: object, timeout: float = 3.5) -> _FakeResp:
            calls["n"] += 1
            if calls["n"] == 1:
                raise TimeoutError("timed out under burst")
            return _FakeResp()

        with mock.patch("urllib.request.urlopen", side_effect=_flaky_open), mock.patch("time.sleep"):
            data, err = settle_guard.fetch_connector_json("http://127.0.0.1:48765/health", timeout_s=3.5, retries=1)
        self.assertIsNone(err)
        self.assertIsNotNone(data)
        self.assertEqual(calls["n"], 2)

        refused_calls = {"n": 0}

        def _refused_open(_req: object, timeout: float = 3.5) -> _FakeResp:
            refused_calls["n"] += 1
            raise ConnectionRefusedError("refused")

        with mock.patch("urllib.request.urlopen", side_effect=_refused_open):
            data2, err2 = settle_guard.fetch_connector_json("http://127.0.0.1:48765/health", timeout_s=3.5, retries=2)
        self.assertIsNone(data2)
        self.assertIsNotNone(err2)
        self.assertEqual(refused_calls["n"], 1)

        with tempfile.TemporaryDirectory() as tmp:
            sroot = Path(tmp) / "skills"
            good = sroot / "good-skill"
            bad = sroot / "other-broken"
            good.mkdir(parents=True)
            bad.mkdir(parents=True)
            (good / "SKILL.md").write_text('---\nname: good-skill\ndescription: "Valid skill."\n---\nBody\n', encoding="utf-8")
            (bad / "SKILL.md").write_text("---\nname: mismatch\ndescription: unquoted\n---\nBody\n", encoding="utf-8")
            rc_f, rep_f = run_cli(["skill-lint", str(sroot), "--skill", "good-skill", "--strict-ecosystem"])
            self.assertEqual(rc_f, 0, rep_f)
            self.assertEqual(rep_f["skills_checked"], 1)


if __name__ == "__main__":
    unittest.main()
