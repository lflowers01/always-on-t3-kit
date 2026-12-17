#!/usr/bin/env python3
"""Unit and regression tests for sibling_digest.py and thread-collab SKILL.md."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import contextlib
import hashlib
import io
import json
import os
import re
import sqlite3
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import sibling_digest
from digest_policy import _sanitize_field
from test_fixtures import ISOLATED_SUBAGENT_UUID, LIVE_V2_SCHEMA_SQL, seed_fixture_db

SKILL_MD_PATH = Path(__file__).resolve().parent.parent / "SKILL.md"
STAGE2_GUARD_CODES = (
    "SELF_OR_SUBAGENT", "PROTECTED_STUDY_DND", "PROTECTED_PINNED",
    "SNOOZED_OR_ARCHIVED", "HUMAN_OR_REACTIVE_WAIT", "SETTLED_DORMANT", "TERMINAL_RUN_BLOCKED",
)


def _run_cli(argv: list[str]) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = sibling_digest.main(argv)
    return rc, out.getvalue(), err.getvalue()


def _run_cli_json(argv: list[str]) -> tuple[int, dict[str, Any]]:
    rc, stdout, _ = _run_cli(argv)
    return rc, json.loads(stdout)


def _parse_yaml_frontmatter(raw: str) -> tuple[str, dict[str, str]]:
    lines = raw.splitlines()
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if not lines or lines[0].strip() != "---" or end is None:
        raise AssertionError("Missing YAML frontmatter delimiters '---'")
    fm_lines = lines[1:end]
    result: dict[str, str] = {}
    for line in fm_lines:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = re.match(r"^([A-Za-z0-9_-]+):\s*(.+?)\s*$", line)
        if not m:
            raise AssertionError(f"Malformed frontmatter line: {line!r}")
        val = m.group(2)
        result[m.group(1)] = val[1:-1] if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'") else val
    return "\n".join(fm_lines), result


class SiblingDigestTests(unittest.TestCase):
    tmpdir: tempfile.TemporaryDirectory[str]
    db_path: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmpdir = tempfile.TemporaryDirectory()
        cls.db_path = Path(cls.tmpdir.name) / "statev2.sqlite"
        seed_fixture_db(cls.db_path)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmpdir.cleanup()

    def test_default_filters_and_latency_budget(self) -> None:
        res = sibling_digest.build_digest(self.db_path, limit=100)
        self.assertTrue(res["ok"])
        budget_ms = 50.0 if os.environ.get("THREAD_COLLAB_STRICT_BENCH") == "1" else 250.0
        self.assertLess(res["elapsed_ms"], budget_ms)
        ids = {t["thread_id"] for t in res["threads"]}

        for expected_visible in (
            "t-peer-active", "t-chem", "t-dnd-title", "t-dnd-tag", "t-boss",
            "t-plan", "t-swarm-active", "t-req-wait", "t-bg-wait", "t-thread-wait",
            "t-v2-reopened-null", "t-reopened-override", "t-reopened-unsettled",
            "t-snooze-expired", "t-v1-pinned-omitted", "t-v1-pinned-cleared",
            "t-run-healthy-cancel", "t-run-stale-cancel", "t-run-done-queued",
            "t-run-fail-queued", "t-run-only-cancel", "t-bg-subagent-done", "t-zw-fallthrough",
        ):
            self.assertIn(expected_visible, ids)

        for expected_hidden in (
            "t-settled", "t-settled-override", "t-snoozed", "t-snoozed-num",
            "t-v1-settled-omitted", "t-v1-snoozed-omitted",
            "t-archived", "t-v2-archived", "t-v2-deleted", "t-departed",
            "thread:delegated-task:sub-1", "t-nested-sub", "t-sidechat",
            "t-workflow-step", "t-top-sidechat", "t-top-workflow",
            "t-delegated-from", ISOLATED_SUBAGENT_UUID,
        ):
            self.assertNotIn(expected_hidden, ids)

        by_id = {t["thread_id"]: t for t in res["threads"]}
        peer = by_id["t-peer-active"]
        self.assertEqual(peer["status"], "running")
        self.assertEqual(peer["branch"], "feat/auth-schema")
        self.assertFalse(peer["protection"]["protected"])
        self.assertTrue(peer["protection"]["auto_send_allowed"])
        self.assertIn("src/api/schema.ts", peer["snippet"])
        self.assertNotIn("supersecrettoken1234567890", peer["snippet"])
        self.assertIn("[REDACTED]", peer["snippet"])

        # Zero-width-only rn=1 message must fall through to rn=2 real summary.
        zw_snip = by_id["t-zw-fallthrough"]["snippet"]
        self.assertIn("Real fallback summary after zero-width message", zw_snip)
        self.assertNotIn("\u200b", zw_snip)

    def test_project_filter_and_thread_id_bypass(self) -> None:
        by_id_res = sibling_digest.build_digest(self.db_path, project_filter="p-study", limit=100)
        self.assertEqual([t["thread_id"] for t in by_id_res["threads"]], ["t-chem"])

        by_title_res = sibling_digest.build_digest(self.db_path, project_filter="coordinator-hub", limit=100)
        self.assertEqual([t["thread_id"] for t in by_title_res["threads"]], ["t-boss"])

        rc_cli, cli_payload = _run_cli_json(["--db", str(self.db_path), "--project", "Ops Core", "--json"])
        self.assertEqual(rc_cli, 0)
        self.assertEqual([t["thread_id"] for t in cli_payload["threads"]], ["t-proj-pinned-title"])
        # --thread-id must bypass --project filter.
        rc_bypass, bypass_payload = _run_cli_json(
            ["--db", str(self.db_path), "--project", "p-study", "--thread-id", "t-peer-active", "--json"]
        )
        self.assertEqual(rc_bypass, 0)
        self.assertEqual([t["thread_id"] for t in bypass_payload["threads"]], ["t-peer-active"])

    def test_uri_special_chars_and_error_handling(self) -> None:
        with tempfile.TemporaryDirectory() as special_tmp:
            base = Path(special_tmp)
            sub = base / "dir#frag"
            sub.mkdir()
            special_db = sub / "state%20pct.sqlite"
            seed_fixture_db(special_db)
            before_root = sorted(p.name for p in base.iterdir())
            before_sub = sorted(p.name for p in sub.iterdir())

            rc, payload = _run_cli_json(["--db", str(special_db), "--json"])
            self.assertEqual(rc, 0)
            self.assertTrue(payload["ok"])
            self.assertEqual(sorted(p.name for p in base.iterdir()), before_root)
            self.assertEqual(sorted(p.name for p in sub.iterdir()), before_sub)

            conn = sibling_digest.open_readonly_db(special_db)
            try:
                with self.assertRaises(sqlite3.OperationalError):
                    conn.execute("DELETE FROM projection_projects")
            finally:
                conn.close()

            corrupt_db = base / "corrupt.sqlite"
            corrupt_db.write_bytes(b"not a valid sqlite database header")
            for bad_argv in (
                ["--db", str(corrupt_db), "--json"],
                ["--db", str(base / "missing.sqlite"), "--json"],
                ["--db", str(special_db), "--limit", "0", "--json"],
                ["--db", str(special_db), "--snippet-chars", "-1", "--json"],
                ["--db", str(special_db), "--thread-id", "", "--json"],
                ["--db", str(special_db), "--thread-id", "   ", "--json"],
                ["--bogus-flag", "--json"],
            ):
                rc_bad, err_bad = _run_cli_json(bad_argv)
                self.assertEqual(rc_bad, 1, bad_argv)
                self.assertFalse(err_bad["ok"], bad_argv)
                self.assertTrue(err_bad.get("error"), bad_argv)
            for blank_tid in ("", "   "):
                with self.assertRaises(sibling_digest.DigestError):
                    sibling_digest.build_digest(special_db, thread_id=blank_tid)
            if os.name == "nt":
                ext_path = Path("\\\\?\\" + str(self.db_path.resolve()))
                ext_conn = sibling_digest.open_readonly_db(ext_path)
                ext_conn.close()
                ext_res = sibling_digest.build_digest(ext_path, limit=5)
                self.assertTrue(ext_res["ok"])
                self.assertGreater(ext_res["returned"], 0)

    def test_protection_flags_false_positives_and_snippet_suppression(self) -> None:
        res = sibling_digest.build_digest(self.db_path, include_subagents=True, limit=100)
        by_id = {t["thread_id"]: t for t in res["threads"]}

        for tid in ("t-dnd-title", "t-dnd-tag", "t-dnd-in-drag"):
            prot = by_id[tid]["protection"]
            self.assertTrue(prot["do_not_disturb"], tid)
            self.assertIn("PROTECTED_STUDY_DND", prot["guard_codes"], tid)
            self.assertFalse(prot["auto_send_allowed"], tid)

        for tid in (
            "t-chem", "t-course-lab", "t-course-honors", "t-course-chem", "t-course-eng",
            "t-study-lms-lec", "t-study-moodle", "t-study-phys-lec", "t-study-rest-lec",
        ):
            prot = by_id[tid]["protection"]
            self.assertTrue(prot["coursework_or_study"], tid)
            self.assertIn("PROTECTED_STUDY_DND", prot["guard_codes"], tid)
            self.assertFalse(prot["auto_send_allowed"], tid)

        for tid in (
            "t-fp-lms", "t-fp-stat200", "t-fp-cs256", "t-fp-canvas-html5",
            "t-fp-canvas-pan", "t-fp-dndkit", "t-fp-dnd-handler", "t-fp-hw-counters",
            "t-fp-lecture-cli",
        ):
            prot = by_id[tid]["protection"]
            self.assertFalse(prot["coursework_or_study"], tid)
            self.assertFalse(prot["do_not_disturb"], tid)
            self.assertNotIn("PROTECTED_STUDY_DND", prot["guard_codes"], tid)
            self.assertTrue(prot["auto_send_allowed"], tid)

        boss_prot = by_id["t-boss"]["protection"]
        self.assertTrue(boss_prot["pinned"])
        self.assertFalse(boss_prot["do_not_disturb"])
        self.assertTrue(boss_prot["protected"])
        self.assertFalse(boss_prot["auto_send_allowed"])
        self.assertIn("PROTECTED_PINNED", boss_prot["guard_codes"])

        for tid, key in (("t-auto-settle-off", "auto_settle_disabled"), ("t-proj-pinned-title", "pinned")):
            prot = by_id[tid]["protection"]
            self.assertTrue(prot[key], tid)
            self.assertTrue(prot["protected"], tid)
            self.assertIn("PROTECTED_PINNED", prot["guard_codes"], tid)
            self.assertFalse(prot["auto_send_allowed"], tid)

        for item in res["threads"]:
            self.assertNotIn("snippet_suppressed", item, item["thread_id"])
            self.assertIn("snippet_suppressed", item["protection"], item["thread_id"])

        chem = by_id["t-chem"]
        self.assertEqual(chem["snippet"], "")
        self.assertTrue(chem["protection"]["snippet_suppressed"])
        self.assertEqual(sibling_digest.build_digest(self.db_path, query="STUDY_SECRET_BODY_TOKEN")["threads"], [])

        sub = by_id["thread:delegated-task:sub-1"]
        self.assertEqual(sub["snippet"], "")
        self.assertTrue(sub["protection"]["snippet_suppressed"])
        q_sub = sibling_digest.build_digest(
            self.db_path, query="SUBAGENT_SECRET_BODY_TOKEN", include_subagents=True
        )
        self.assertEqual(q_sub["threads"], [])

    def test_live_v2_status_run_lookbehind_and_swarm_non_deadlock(self) -> None:
        res = sibling_digest.build_digest(self.db_path, limit=100)
        by_id = {t["thread_id"]: t for t in res["threads"]}

        for swarm_id in ("t-swarm-active", "t-idle-wait-sub"):
            item = by_id[swarm_id]
            self.assertEqual(item["status"], "waiting", swarm_id)
            self.assertEqual(item["running_subagents"], 1, swarm_id)
            self.assertTrue(item["protection"]["auto_send_allowed"], swarm_id)
            self.assertNotIn("HUMAN_OR_REACTIVE_WAIT", item["protection"]["guard_codes"], swarm_id)
            self.assertEqual(item.get("recommended_send_mode"), "queue", swarm_id)

        for blocked_id in ("t-idle-wait-req", "t-req-wait", "t-bg-wait", "t-thread-wait", "t-plan", "t-turn-item-wait"):
            item = by_id[blocked_id]
            self.assertIn("HUMAN_OR_REACTIVE_WAIT", item["protection"]["guard_codes"], blocked_id)
            self.assertFalse(item["protection"]["auto_send_allowed"], blocked_id)
            self.assertEqual(item.get("recommended_send_mode"), "none", blocked_id)

        self.assertNotIn("HUMAN_OR_REACTIVE_WAIT", by_id["t-stale-pt"]["protection"]["guard_codes"])
        self.assertTrue(by_id["t-stale-pt"]["protection"]["auto_send_allowed"])
        for bg_sub_id in ("t-bg-subagent", "t-bg-subagent-done"):
            item = by_id[bg_sub_id]
            self.assertEqual(item["status"], "waiting", bg_sub_id)
            self.assertEqual(item["running_subagents"], 0, bg_sub_id)
            self.assertNotIn("HUMAN_OR_REACTIVE_WAIT", item["protection"]["guard_codes"], bg_sub_id)
            self.assertTrue(item["protection"]["auto_send_allowed"], bg_sub_id)
            self.assertEqual(item["recommended_send_mode"], "queue", bg_sub_id)

        for term_id in ("t-term-failed", "t-term-cancelled", "t-term-interrupted", "t-term-rolled-back"):
            item = by_id[term_id]
            self.assertIn("TERMINAL_RUN_BLOCKED", item["protection"]["guard_codes"], term_id)
            self.assertFalse(item["protection"]["auto_send_allowed"], term_id)
            self.assertEqual(item.get("recommended_send_mode"), "none", term_id)

        # $.startedAt look-behind in payload_json: unstarted cancel falls back; queued latest run stays queued.
        healthy_cancel = by_id["t-run-healthy-cancel"]
        self.assertEqual(healthy_cancel["status"], "completed")
        self.assertTrue(healthy_cancel["protection"]["auto_send_allowed"])
        self.assertEqual(healthy_cancel["protection"]["guard_codes"], [])
        stale_cancel = by_id["t-run-stale-cancel"]
        self.assertEqual(stale_cancel["status"], "cancelled")
        self.assertFalse(stale_cancel["protection"]["auto_send_allowed"])
        self.assertIn("TERMINAL_RUN_BLOCKED", stale_cancel["protection"]["guard_codes"])
        for qid in ("t-run-done-queued", "t-run-fail-queued"):
            qitem = by_id[qid]
            self.assertEqual(qitem["status"], "queued", qid)
            self.assertTrue(qitem["protection"]["auto_send_allowed"], qid)
            self.assertEqual(qitem["recommended_send_mode"], "queue", qid)
        only_cancel = by_id["t-run-only-cancel"]
        self.assertEqual(only_cancel["status"], "idle")
        self.assertTrue(only_cancel["protection"]["auto_send_allowed"])
        self.assertEqual(only_cancel["recommended_send_mode"], "auto")
        self.assertEqual(by_id["t-peer-active"]["status"], "running")

    def test_subagent_lineage_isolated_child_and_departed_handoff(self) -> None:
        sub_res = sibling_digest.build_digest(self.db_path, include_subagents=True, limit=100)
        sub_by_id = {t["thread_id"]: t for t in sub_res["threads"]}

        # Isolated UUID thread referenced via subagents.child_thread_id plus sideChat/workflowStep variants.
        for tid in (
            ISOLATED_SUBAGENT_UUID, "t-top-sidechat", "t-top-workflow",
            "t-sidechat", "t-workflow-step", "t-nested-sub", "t-delegated-from",
        ):
            self.assertIn(tid, sub_by_id, tid)
            prot = sub_by_id[tid]["protection"]
            self.assertTrue(prot["is_subagent"], tid)
            self.assertIn("SELF_OR_SUBAGENT", prot["guard_codes"], tid)
            self.assertFalse(prot["auto_send_allowed"], tid)

        # Departed handoff must be separated from subagents: excluded by default AND excluded by --include-subagents.
        self.assertNotIn("t-departed", sub_by_id)
        rc_dep, dep_payload = _run_cli_json(["--db", str(self.db_path), "--thread-id", "t-departed", "--json"])
        self.assertEqual(rc_dep, 0)
        self.assertEqual(len(dep_payload["threads"]), 1)
        dep_prot = dep_payload["threads"][0]["protection"]
        self.assertFalse(dep_prot["is_subagent"])
        self.assertTrue(dep_prot["departed_handoff"])
        self.assertTrue(dep_prot["snippet_suppressed"])
        self.assertEqual(dep_payload["threads"][0]["snippet"], "")
        self.assertIn("SELF_OR_SUBAGENT", dep_prot["guard_codes"])
        self.assertFalse(dep_prot["auto_send_allowed"])

    def test_thread_id_target_eligibility_and_current_thread(self) -> None:
        cases = [
            ("t-settled", "SETTLED_DORMANT"),
            ("t-settled-override", "SETTLED_DORMANT"),
            ("t-snoozed", "SNOOZED_OR_ARCHIVED"),
            ("t-snoozed-num", "SNOOZED_OR_ARCHIVED"),
            ("thread:delegated-task:sub-1", "SELF_OR_SUBAGENT"),
            (ISOLATED_SUBAGENT_UUID, "SELF_OR_SUBAGENT"),
            ("t-top-sidechat", "SELF_OR_SUBAGENT"),
            ("t-top-workflow", "SELF_OR_SUBAGENT"),
            ("t-departed", "SELF_OR_SUBAGENT"),
        ]
        for tid, expected_guard in cases:
            rc, payload = _run_cli_json(["--db", str(self.db_path), "--thread-id", tid, "--json"])
            self.assertEqual(rc, 0, tid)
            self.assertEqual(len(payload["threads"]), 1, tid)
            item = payload["threads"][0]
            self.assertEqual(item["thread_id"], tid)
            self.assertIn(expected_guard, item["protection"]["guard_codes"], tid)
            self.assertFalse(item["protection"]["auto_send_allowed"], tid)

        rc_self, self_payload = _run_cli_json(["--db", str(self.db_path), "--thread-id", "t-peer-active", "--current-thread", "t-peer-active", "--json"])
        self.assertEqual(rc_self, 0)
        self.assertIn("SELF_OR_SUBAGENT", self_payload["threads"][0]["protection"]["guard_codes"])
        self.assertFalse(self_payload["threads"][0]["protection"]["auto_send_allowed"])
        rc_list, list_payload = _run_cli_json(["--db", str(self.db_path), "--current-thread", "t-peer-active", "--limit", "50", "--json"])
        self.assertEqual(rc_list, 0)
        self.assertNotIn("t-peer-active", {t["thread_id"] for t in list_payload["threads"]})

    def test_v2_settled_reopened_and_deterministic_now_utc_snooze(self) -> None:
        before = datetime(2026, 12, 16, 1, 59, 59, tzinfo=timezone.utc)
        after = datetime(2026, 12, 16, 2, 0, 1, tzinfo=timezone.utc)

        res_before = sibling_digest.build_digest(self.db_path, limit=100, now_utc=before)
        ids_before = {t["thread_id"] for t in res_before["threads"]}
        self.assertNotIn("t-snooze-boundary", ids_before)
        tid_before = sibling_digest.build_digest(self.db_path, thread_id="t-snooze-boundary", now_utc=before)
        self.assertTrue(tid_before["threads"][0]["protection"]["snoozed"])

        res_after = sibling_digest.build_digest(self.db_path, limit=100, now_utc=after)
        by_id_after = {t["thread_id"]: t for t in res_after["threads"]}
        self.assertIn("t-snooze-boundary", by_id_after)
        self.assertFalse(by_id_after["t-snooze-boundary"]["protection"]["snoozed"])

        for reopened_id in ("t-v2-reopened-null", "t-reopened-override", "t-reopened-unsettled"):
            self.assertIn(reopened_id, by_id_after)
            self.assertFalse(by_id_after[reopened_id]["protection"]["settled"], reopened_id)
        self.assertEqual(by_id_after["t-v2-reopened-null"]["branch"], "feat/v2-branch")

        self.assertNotIn("t-v2-archived", by_id_after)
        self.assertNotIn("t-v2-deleted", by_id_after)
        self.assertEqual(sibling_digest.build_digest(self.db_path, thread_id="t-v2-deleted")["threads"], [])

        self.assertTrue(by_id_after["t-v1-pinned-omitted"]["protection"]["pinned"])
        self.assertFalse(by_id_after["t-v1-pinned-cleared"]["protection"]["pinned"])
        self.assertFalse(by_id_after["t-snooze-expired"]["protection"]["snoozed"])

        all_res = sibling_digest.build_digest(
            self.db_path, include_settled=True, include_snoozed=True, limit=100, now_utc=after
        )
        all_by_id = {t["thread_id"]: t for t in all_res["threads"]}
        self.assertTrue(all_by_id["t-settled-override"]["protection"]["settled"])
        self.assertTrue(all_by_id["t-snoozed-num"]["protection"]["snoozed"])
        self.assertTrue(all_by_id["t-v1-settled-omitted"]["protection"]["settled"])
        self.assertTrue(all_by_id["t-v1-snoozed-omitted"]["protection"]["snoozed"])

    def test_query_fts5_docsize_unicode_and_empty_search_text(self) -> None:
        # Verify FTS5 trigger populated docsize > 0 for m10 (rowid 10) and empty sz X'00' for m11 (rowid 11).
        conn = sibling_digest.open_readonly_db(self.db_path)
        try:
            row10 = conn.execute("SELECT sz FROM orchestration_v2_message_search_docsize WHERE id = 10").fetchone()
            row11 = conn.execute("SELECT sz FROM orchestration_v2_message_search_docsize WHERE id = 11").fetchone()
            self.assertIsNotNone(row10)
            self.assertNotEqual(row10["sz"], b"\x00")
            self.assertIsNotNone(row11)
            self.assertEqual(row11["sz"], b"\x00")
        finally:
            conn.close()

        self.assertEqual([t["thread_id"] for t in sibling_digest.build_digest(self.db_path, query="src/api/schema.ts")["threads"]], ["t-peer-active"])
        q_text_null = sibling_digest.build_digest(self.db_path, query="control_plane")
        self.assertEqual([t["thread_id"] for t in q_text_null["threads"]], ["t-boss"])
        self.assertIn("Supervising fleet health", q_text_null["threads"][0]["snippet"])
        self.assertEqual([t["thread_id"] for t in sibling_digest.build_digest(self.db_path, query="content_only_null_marker")["threads"]], ["t-content-null"])
        self.assertEqual([t["thread_id"] for t in sibling_digest.build_digest(self.db_path, query="content_only_empty_marker")["threads"]], ["t-content-empty"])
        self.assertEqual([t["thread_id"] for t in sibling_digest.build_digest(self.db_path, include_archived=True, query="ARCHIVED_DOCSIZE_MARKER")["threads"]], ["t-archived"])
        self.assertEqual([t["thread_id"] for t in sibling_digest.build_digest(self.db_path, query="AGENT_CREATED_USER_MSG_TOKEN")["threads"]], ["t-agent-user-msg"])

        # Non-FTS content fallback Unicode queries.
        for uni_query in ("\u00dcB", "\u00dcBER_TOKEN", "\u00fcber_token"):
            q_uni = sibling_digest.build_digest(self.db_path, query=uni_query)
            self.assertEqual([t["thread_id"] for t in q_uni["threads"]], ["t-content-null"], uni_query)

        # FTS5-indexed (docsize > 0) sharp-s and combining-diacritic Unicode queries.
        for fts_uni_query in ("SSeta_module", "sseta_module", "\u00dfeta_module", "u\u0308x", "\u00fcx"):
            q_fts_uni = sibling_digest.build_digest(self.db_path, query=fts_uni_query)
            self.assertEqual([t["thread_id"] for t in q_fts_uni["threads"]], ["t-fts-unicode"], fts_uni_query)

        # Non-NULL empty/whitespace search_text, whitespace $.text, and Markdown link target fallback parity.
        for qneedle, expected_tid in (
            ("EMPTY_SEARCH_TEXT_LIVE_TRIGGER_NEEDLE", "t-empty-search-text"),
            ("WS_SEARCH_TEXT_FALLBACK_NEEDLE", "t-ws-search-text"),
            ("WS_TEXT_CONTENT_FALLBACK_NEEDLE", "t-ws-text-content"),
            ("t3-thread://v2/env-1/md-link-target-99", "t-md-link-target"),
            ("file:///C:/repo/md_target.py", "t-md-link-target"),
        ):
            rc_q, q_payload = _run_cli_json(["--db", str(self.db_path), "--query", qneedle, "--json"])
            self.assertEqual(rc_q, 0, qneedle)
            self.assertEqual([t["thread_id"] for t in q_payload["threads"]], [expected_tid], qneedle)

        rc_special, special_payload = _run_cli_json(["--db", str(self.db_path), "--query", 'foo"bar* (baz) OR NOT near:1', "--json"])
        self.assertEqual(rc_special, 0)
        self.assertTrue(special_payload["ok"])

    def test_redaction_and_sanitization(self) -> None:
        boundary_secret = "s" * 24
        secrets = [
            ("t-sec-ghpat", "token " + "github_" + "pat_11ABCDEFG0123456789_abcdefghijklmnopqrstuvwxyz0123456789 end", "github_" + "pat_11ABCDEFG"),
            ("t-sec-age", "key " + "AGE-SECRET-" + "KEY-1QQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQQ end", "AGE-SECRET-" + "KEY-1QQQQ"),
            ("t-sec-aws", "aws " + "AKIA" + "IOSFODNN7EXAMPLE end", "AKIA" + "IOSFODNN7EXAMPLE"),
            ("t-sec-bearer", "auth Bearer a+b/c==1234567890abcdef end", "a+b/c==1234567890abcdef"),
            ("t-sec-jwt", "jwt " + "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9." + "eyJzdWIiOiIxMjM0NTY3ODkwIn0." + "dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U end", "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"),
            ("t-sec-url", "url https://user:pass@host.example.com/path end", "user:pass@host"),
            ("t-sec-pair", "pair https://host.example.com/pair?pairingCode=xyz987654 end", "xyz987654"),
            ("t-sec-kv", "env API_KEY=secret123456 end", "secret123456"),
            ("t-sec-json", 'payload {"token": "jsonsecret987654321"} end', "jsonsecret987654321"),
            ("t-sec-access", "env ACCESS_TOKEN=prefixedtok987654 end", "prefixedtok987654"),
            ("t-sec-client", "env CLIENT_SECRET=prefixedsec987654 end", "prefixedsec987654"),
            ("t-sec-qtok", "cb https://host.example.com/cb?access_token=querytok987654 end", "querytok987654"),
            ("t-sec-pem", "key " + "-----BEGIN " + "PRIVATE KEY----- MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcw " + "-----END " + "PRIVATE KEY----- end", "MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcw"),
            ("t-sec-pydict", "cfg {'api_key': 'secret123', 'password': 'pw 123'} end", "secret123"),
            ("t-sec-pydict-pw", "cfg {'api_key': 'secret123', 'password': 'pw 123'} end", "pw 123"),
            ("t-sec-multiword", 'env PASSWORD="part1 part2" end', "part2"),
            ("t-sec-cookie", "hdr Cookie: session=abc123; sid=xyz", "abc123"),
            ("t-sec-cookie-sid", "hdr Cookie: session=abc123; sid=xyz", "sid=xyz"),
            ("t-sec-mix-dq", 'cfg {"password": "my\'secret123"} end', "secret123"),
            ("t-sec-mix-sq", "cfg {'password': 'my\"secret123'} end", "secret123"),
            ("t-sec-esc-dq", r'cfg {"api_key": "abc\"secret999"} end', "secret999"),
            ("t-sec-lead-sq", 'cfg {"password": "\'val"} end', "'val"),
            ("t-sec-trunc-mix", 'cfg {"password": "my\'truncsecret', "truncsecret"),
            ("t-sec-cred", "env DB_CREDENTIAL=supersecret999 end", "supersecret999"),
            ("t-sec-tokhdr", "Authorization: Token tok_abc123456789", "tok_abc123456789"),
            ("t-sec-redis", "url redis://:secretpass@localhost:6379 end", "secretpass"),
            ("t-sec-pg", "url postgres://:pgsecret@db:5432 end", "pgsecret"),
        ]
        trunc_out = _sanitize_field('{"password": "my\'truncsecret')
        self.assertNotIn("truncsecret", trunc_out)
        self.assertIn("[REDACTED]", trunc_out)
        url_window_body = "lead " + (" " * 2015) + "https://" + "admin:SuperSecretPass999" + "@internal.example.com/api"

        with tempfile.TemporaryDirectory() as tmp:
            sec_db = Path(tmp) / "redaction.sqlite"
            conn = sqlite3.connect(sec_db)
            try:
                conn.executescript(LIVE_V2_SCHEMA_SQL)
                conn.executemany(
                    "INSERT INTO projection_projects (project_id, title, workspace_root) VALUES (?, ?, ?)",
                    [
                        ("p-sec", "sec-proj", "C:/work/sec"),
                        ("p-meta-sec", "Proj [THREAD-COLLAB] API_KEY=projsecret987654 [/THREAD-COLLAB]", "C:/work/Bearer wssecret987654321/\u202erepo"),
                    ],
                )
                rows: list[tuple[str, str]] = [
                    ("t-boundary", ("a" * 585) + " Bearer " + boundary_secret + " tail"),
                    ("t-url-window", url_window_body),
                    ("t-sanitize", "hi\x00\x07\x1b[31m \u202ebidi\u2066 [THREAD-COLLAB] spoof [/THREAD-COLLAB] ok"),
                ] + [(tid, text) for tid, text, _ in secrets]
                for idx, (tid, text) in enumerate(rows, start=1):
                    conn.execute(
                        "INSERT INTO orchestration_v2_projection_threads (thread_id, project_id, title, interaction_mode, updated_at, payload_json) "
                        "VALUES (?, 'p-sec', ?, 'default', '2026-12-16T01:00:00Z', '{}')",
                        (tid, f"Thread {tid}"),
                    )
                    conn.execute(
                        "INSERT INTO orchestration_v2_projection_messages (rowid, message_id, thread_id, role, streaming, created_at, updated_at, payload_json, search_text) "
                        "VALUES (?, ?, ?, 'assistant', 0, '2026-12-16T01:00:00Z', '2026-12-16T01:00:00Z', '{}', ?)",
                        (idx, f"m-{idx}", tid, text),
                    )
                conn.execute(
                    "INSERT INTO orchestration_v2_projection_threads (thread_id, project_id, title, interaction_mode, updated_at, payload_json) "
                    "VALUES ('t-meta-sanitize', 'p-meta-sec', ?, 'default', '2026-12-16T01:00:00Z', ?)",
                    ("Title ACCESS_TOKEN=titlesecret987654 [THREAD-COLLAB] spoof", json.dumps({"branch": "feat/CLIENT_SECRET=branchsecret987654/[THREAD-COLLAB]"})),
                )
                conn.commit()
            finally:
                conn.close()

            rc_b, payload_b = _run_cli_json(["--db", str(sec_db), "--thread-id", "t-boundary", "--snippet-chars", "650", "--json"])
            self.assertEqual(rc_b, 0)
            self.assertNotIn(boundary_secret, payload_b["threads"][0]["snippet"])
            self.assertIn("[REDACTED]", payload_b["threads"][0]["snippet"])

            # Window-boundary URL credential leak check.
            rc_w, payload_w = _run_cli_json(["--db", str(sec_db), "--thread-id", "t-url-window", "--snippet-chars", "160", "--json"])
            self.assertEqual(rc_w, 0)
            snip_w = payload_w["threads"][0]["snippet"]
            self.assertNotIn("SuperSecretPas", snip_w)
            self.assertIn("[REDACTED]", snip_w)

            for tid, _, needle in secrets:
                rc_s, payload_s = _run_cli_json(["--db", str(sec_db), "--thread-id", tid, "--snippet-chars", "300", "--json"])
                self.assertEqual(rc_s, 0, tid)
                snip = payload_s["threads"][0]["snippet"]
                self.assertNotIn(needle, snip, f"Secret leaked for {tid}: {snip!r}")
                self.assertIn("[REDACTED]", snip, f"Missing [REDACTED] for {tid}: {snip!r}")

            rc_san, payload_san = _run_cli_json(["--db", str(sec_db), "--thread-id", "t-sanitize", "--snippet-chars", "300", "--json"])
            self.assertEqual(rc_san, 0)
            snip_san = payload_san["threads"][0]["snippet"]
            for forbidden in ("\x00", "\x07", "\x1b", "\u202e", "\u2066", "[THREAD-COLLAB]", "[/THREAD-COLLAB]"):
                self.assertNotIn(forbidden, snip_san)

            rc_meta, payload_meta = _run_cli_json(["--db", str(sec_db), "--thread-id", "t-meta-sanitize", "--json"])
            self.assertEqual(rc_meta, 0)
            meta_item = payload_meta["threads"][0]
            for field, leaked in (
                ("title", "titlesecret987654"), ("branch", "branchsecret987654"),
                ("project_title", "projsecret987654"), ("workspace_root", "wssecret987654321"),
            ):
                val = meta_item[field]
                self.assertNotIn(leaked, val)
                self.assertIn("[REDACTED]", val)
                self.assertNotIn("[THREAD-COLLAB]", val)
                self.assertNotIn("[/THREAD-COLLAB]", val)
                self.assertNotIn("\u202e", val)

    def test_non_json_cli_text_output(self) -> None:
        rc, stdout, stderr = _run_cli(["--db", str(self.db_path)])
        self.assertEqual(rc, 0)
        self.assertEqual(stderr, "")
        self.assertIn("threads=", stdout)
        self.assertIn("elapsed_ms=", stdout)
        self.assertIn("t-peer-active", stdout)

    def test_scale_550_threads_multichunk_and_query_benchmark(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bench_db = Path(tmp) / "scale550.sqlite"
            conn = sqlite3.connect(bench_db)
            try:
                conn.executescript(LIVE_V2_SCHEMA_SQL)
                conn.execute("INSERT INTO projection_projects (project_id, title, workspace_root) VALUES ('p-bench', 'bench-repo', 'C:/work/bench')")
                for i in range(550):
                    tid = f"thread:subagent:bench-{i}" if i % 10 == 0 else f"t-bench-{i:03d}"
                    payload: dict[str, Any] = {"branch": f"feat/branch-{i}"}
                    archived_at = "2026-12-15T00:00:00Z" if i % 5 == 3 else None
                    if i % 5 == 1:
                        payload["settledAt"] = "2026-12-15T00:00:00Z"
                    elif i % 5 == 2:
                        payload["snoozedUntil"] = "9999-12-31T23:59:59.000Z"
                    ts = f"2026-12-16T00:{(i // 60):02d}:{(i % 60):02d}Z"
                    conn.execute(
                        "INSERT INTO orchestration_v2_projection_threads (thread_id, project_id, title, interaction_mode, archived_at, updated_at, payload_json) "
                        "VALUES (?, 'p-bench', ?, 'default', ?, ?, ?)",
                        (tid, f"Bench thread {i}", archived_at, ts, json.dumps(payload)),
                    )
                    conn.execute(
                        "INSERT INTO orchestration_v2_projection_runs (run_id, thread_id, ordinal, status) VALUES (?, ?, 1, 'completed')",
                        (f"r-bench-{i}", tid),
                    )
                    conn.execute(
                        "INSERT INTO orchestration_v2_projection_messages (rowid, message_id, thread_id, role, streaming, created_at, updated_at, payload_json, search_text) "
                        "VALUES (?, ?, ?, 'assistant', 0, ?, ?, '{}', ?)",
                        (i + 1, f"m-bench-{i}", tid, ts, ts, f"Benchmark message payload for thread {i}"),
                    )
                conn.commit()
            finally:
                conn.close()

            base_args = ["--db", str(bench_db), "--include-settled", "--include-snoozed", "--include-archived", "--include-subagents", "--json"]
            budget_ms = 50.0 if os.environ.get("THREAD_COLLAB_STRICT_BENCH") == "1" else 250.0
            t0 = time.perf_counter()
            rc, payload = _run_cli_json([*base_args, "--limit", "10"])
            wall_ms = (time.perf_counter() - t0) * 1000.0
            self.assertEqual(rc, 0)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["returned"], 10)
            self.assertGreaterEqual(payload["total_matching"], 550)
            self.assertLess(payload["elapsed_ms"], budget_ms)
            self.assertLess(wall_ms, budget_ms)
            # Multi-chunk >500-row hydration across IN_CHUNK_SIZE = 500.
            rc_all, all_payload = _run_cli_json([*base_args, "--limit", "550"])
            self.assertEqual(rc_all, 0)
            self.assertEqual(all_payload["returned"], 550)
            # Benchmarked --query search across 550 threads.
            tq0 = time.perf_counter()
            rc_q, q_payload = _run_cli_json([*base_args, "--query", "Benchmark message payload for thread 549", "--limit", "10"])
            q_wall_ms = (time.perf_counter() - tq0) * 1000.0
            self.assertEqual(rc_q, 0)
            self.assertEqual([t["thread_id"] for t in q_payload["threads"]], ["t-bench-549"])
            self.assertLess(q_payload["elapsed_ms"], budget_ms)
            self.assertLess(q_wall_ms, budget_ms)

    def test_skill_frontmatter_and_programmatic_parity(self) -> None:
        raw = SKILL_MD_PATH.read_text(encoding="utf-8")
        fm_text, fm = _parse_yaml_frontmatter(raw)
        self.assertLessEqual(len(fm_text), 1024)
        self.assertNotIn("\u2014", raw)
        self.assertEqual(fm.get("name"), "thread-collab")
        desc = fm.get("description", "")
        self.assertTrue(desc.startswith("Use when "))
        self.assertLessEqual(len(desc), 500)

        parser = sibling_digest.build_parser()
        cli_flags = {opt for a in parser._actions for opt in a.option_strings if opt.startswith("--") and opt != "--help"}
        self.assertEqual(len(cli_flags), 13)
        for flag in sorted(cli_flags):
            self.assertIn(flag, raw, f"CLI flag {flag} missing from SKILL.md")
        for guard in STAGE2_GUARD_CODES:
            self.assertIn(guard, raw, f"Guard code {guard} missing from SKILL.md")

        env_match = re.search(r"\[THREAD-COLLAB\]\n(.*?)\n\[/THREAD-COLLAB\]", raw, re.DOTALL)
        self.assertIsNotNone(env_match)
        hdr = dict(line.split(": ", 1) for line in env_match.group(1).splitlines() if ": " in line)
        expected_key = hashlib.sha256(
            f"{hdr['from_thread_id']}|{hdr['to_thread']}|{hdr['intent']}|{hdr['resource_key']}".encode("utf-8")
        ).hexdigest()[:16]
        self.assertEqual(expected_key, "490c0c9d53a0ef37")
        self.assertEqual(hdr["idempotency_key"], expected_key)

        self.assertNotIn('visited_threads: ["local:', raw)
        self.assertRegex(raw, r"(?i)((?:forbid|never|do not|disallow|no|not)[^\n]*local:|local:[^\n]*(?:forbid|never|disallow|invalid|not))")
        self.assertIn("resource_key", raw)
        self.assertNotIn("+ subject", raw)
        self.assertNotIn('"|" + subject', raw)
        for required_token in (
            "[THREAD-COLLAB]", "max_hops: 2", "visited_threads", "ttl_sec", "REPLY_SKIP",
            "t3_environment_links", "grill-me", "allProjects: true", "pinnedAt",
            "recommended_send_mode", "departed_handoff", 'split(":", 1)',
            "sender_thread_id", "senderThreadId", "linkedSender",
        ):
            self.assertIn(required_token, raw)
        self.assertRegex(raw, r"(?is)(?:senderThreadId|linkedSender).{0,200}(?:normaliz|bare|canonical|<envId>:|selfEnvId|from_env_id)")
        self.assertRegex(raw, r"from_env_id\s*!=\s*selfEnvId")
        self.assertRegex(raw, r"(?is)Receiver Guards.*to_thread")
        self.assertRegex(raw, r"(?i)inbound\s+validation")
        self.assertRegex(raw, r"(?i)terminal\s+outbound\s+suppression")


if __name__ == "__main__":
    unittest.main()
