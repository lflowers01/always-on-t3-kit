#!/usr/bin/env python3
"""v3.10 unit tests for cook_audit backlog_guard wiring, init-goal merge safety, and lifted swarm caps."""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import contextlib
import importlib.util
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from typing import Any

TESTS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = TESTS_DIR.parent / "scripts"
COOK_AUDIT_PATH = SCRIPTS_DIR / "cook_audit.py"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import reconcile_and_encoding_gates  # noqa: E402
import tournament_fuse  # noqa: E402


class TestV310CookBacklogAndCaps(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        spec = importlib.util.spec_from_file_location("cook_audit_v310", COOK_AUDIT_PATH)
        if spec is None or spec.loader is None:
            raise RuntimeError("Unable to load cook_audit.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        cls.cook = mod

    def run_cli(self, *args: str) -> tuple[int, dict[str, Any]]:
        out_buf = io.StringIO()
        err_buf = io.StringIO()
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            rc = self.cook.main([*args, "--json"])
        return rc, json.loads(out_buf.getvalue())

    def test_01_backlog_sync_alias_check_backlog_and_gate_receipts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            gp = root / "goal.json"
            rdir = root / "receipts"
            ev_file = root / "proof.txt"
            ev_file.write_text("verified runtime trace\n", encoding="utf-8")

            rc_init, _ = self.run_cli(
                "init-goal", str(gp), "--id", "g-v310", "--objective", "Verify cumulative backlog", "--criterion", "All proven"
            )
            self.assertEqual(rc_init, 0)

            rc_s1, rep_s1 = self.run_cli(
                "backlog-sync",
                str(gp),
                "--add",
                "REQ-001:Implement core parser",
                "--add",
                "REQ-002:Implement live UI preview",
                "--requires-runtime",
                "--turn",
                "1",
                "--receipt-dir",
                str(rdir),
            )
            self.assertEqual(rc_s1, 0, rep_s1)
            self.assertEqual(rep_s1["ledger_count"], 2)

            snap_before = root / "goal_snap.json"
            shutil.copyfile(gp, snap_before)

            # Exercise sync-backlog alias + cancellation guard
            rc_bad_cancel, rep_bad_cancel = self.run_cli(
                "sync-backlog", str(gp), "--cancel", "REQ-001", "--receipt-dir", str(rdir)
            )
            self.assertEqual(rc_bad_cancel, 1)
            self.assertTrue(any("[UNVERIFIED_BACKLOG_CANCEL]" in e for e in rep_bad_cancel["errors"]))

            rc_s2, rep_s2 = self.run_cli(
                "sync-backlog",
                str(gp),
                "--add",
                "REQ-003:Add export CLI",
                "--prove",
                "REQ-001",
                "--prove",
                "REQ-002",
                "--evidence",
                str(ev_file),
                "--runtime-verified",
                "--l5-verified",
                "--cancel",
                "REQ-003",
                "--cancel-evidence",
                "User said skip REQ-003 in turn 3",
                "--receipt-dir",
                str(rdir),
            )
            self.assertEqual(rc_s2, 0, rep_s2)

            rc_chk, rep_chk = self.run_cli(
                "check-backlog",
                str(gp),
                "--baseline-goal",
                str(snap_before),
                "--require-complete",
                "--check-evidence-paths",
                "--cook-mode",
                "--receipt-dir",
                str(rdir),
            )
            self.assertEqual(rc_chk, 0, rep_chk)

            receipts_fp = rdir / ".gate_receipts.json"
            self.assertTrue(receipts_fp.is_file())
            receipts = json.loads(receipts_fp.read_text(encoding="utf-8"))
            gates_recorded = [r["gate"] for r in receipts]
            self.assertIn("backlog-sync", gates_recorded)
            self.assertIn("check-backlog", gates_recorded)
            self.assertTrue(any(r["gate"] == "backlog-sync" and r["exit_code"] == 1 for r in receipts))
            self.assertEqual(receipts[-1]["gate"], "check-backlog")
            self.assertEqual(receipts[-1]["exit_code"], 0)

    def test_02_init_goal_preserves_ledger_history_and_unproven_criteria_unless_allow_reset(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            gp = root / "goal.json"
            self.assertEqual(
                self.run_cli(
                    "init-goal",
                    str(gp),
                    "--id",
                    "g-turn1",
                    "--objective",
                    "Turn 1 objective",
                    "--criterion",
                    "First unproven criterion",
                )[0],
                0,
            )
            self.assertEqual(
                self.run_cli(
                    "backlog-sync",
                    str(gp),
                    "--add",
                    "REQ-001:First user request",
                    "--add",
                    "REQ-002:Second user request",
                )[0],
                0,
            )
            baseline_fp = root / "baseline_turn1.json"
            shutil.copyfile(gp, baseline_fp)

            # Re-running init-goal without --allow-reset preserves ledger, history, and unproven criteria
            rc_reinit, rep_reinit = self.run_cli(
                "init-goal",
                str(gp),
                "--id",
                "g-turn2",
                "--objective",
                "Turn 2 expanded objective",
                "--criterion",
                "Second merged criterion",
            )
            self.assertEqual(rc_reinit, 0, rep_reinit)
            self.assertTrue(rep_reinit.get("preserved_existing"))
            merged = json.loads(gp.read_text(encoding="utf-8"))
            self.assertEqual([it["id"] for it in merged["request_ledger"]], ["REQ-001", "REQ-002"])
            self.assertEqual(merged["ledger_history_ids"], ["REQ-001", "REQ-002"])
            crit_accs = [c["acceptance"] for c in merged["criteria"]]
            self.assertIn("First unproven criterion", crit_accs)
            self.assertIn("Second merged criterion", crit_accs)
            self.assertGreaterEqual(merged["revision"], 2)

            rc_base_chk, rep_base_chk = self.run_cli("check-backlog", str(gp), "--prev-goal", str(baseline_fp))
            self.assertEqual(rc_base_chk, 0, rep_base_chk)

            # Also verify workstreams key preservation into request_ledger
            ws_gp = root / "ws_goal.json"
            ws_gp.write_text(
                json.dumps(
                    {
                        "id": "ws-1",
                        "objective": "Workstreams seed",
                        "status": "active",
                        "constraints": ["stdlib"],
                        "criteria": [{"id": "C1", "acceptance": "Keep ws", "status": "unverified", "evidence": []}],
                        "workstreams": [{"id": "WS-1", "summary": "Audio subsystem", "status": "in_progress"}],
                        "next_action": "Continue",
                    }
                ),
                encoding="utf-8",
            )
            rc_ws, rep_ws = self.run_cli("init-goal", str(ws_gp), "--id", "ws-2", "--objective", "Updated")
            self.assertEqual(rc_ws, 0, rep_ws)
            ws_merged = json.loads(ws_gp.read_text(encoding="utf-8"))
            self.assertEqual([x["id"] for x in ws_merged["request_ledger"]], ["WS-1"])
            self.assertEqual(ws_merged["ledger_history_ids"], ["WS-1"])

            # --allow-reset explicitly wipes prior state
            rc_rst, rep_rst = self.run_cli(
                "init-goal",
                str(gp),
                "--id",
                "g-reset",
                "--objective",
                "Clean slate",
                "--criterion",
                "Fresh criterion",
                "--allow-reset",
            )
            self.assertEqual(rc_rst, 0, rep_rst)
            self.assertFalse(rep_rst.get("preserved_existing"))
            reset_obj = json.loads(gp.read_text(encoding="utf-8"))
            self.assertNotIn("request_ledger", reset_obj)
            self.assertNotIn("ledger_history_ids", reset_obj)
            self.assertEqual([c["acceptance"] for c in reset_obj["criteria"]], ["Fresh criterion"])
            self.assertEqual(reset_obj["revision"], 1)

    def test_03_stop_gate_close_goal_and_reconcile_ops_enforce_backlog(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            gp = root / "goal.json"
            ev_fp = root / "verified.log"
            ev_fp.write_text("ok\n", encoding="utf-8")

            self.run_cli("init-goal", str(gp), "--id", "g-gates", "--objective", "Enforce backlog", "--criterion", "C1 ok")
            self.run_cli(
                "backlog-sync",
                str(gp),
                "--add",
                "REQ-001:Backend service",
                "--add",
                "REQ-002:Frontend panel",
            )

            # Active mid-flight stop-gate and reconcile-ops pass when backlog items are valid open tasks
            self.assertEqual(self.run_cli("stop-gate", str(gp), "--require-cook-mode")[0], 0)
            rc_ro_ok, rep_ro_ok = self.run_cli("reconcile-ops", str(gp))
            self.assertEqual(rc_ro_ok, 0, rep_ro_ok)
            self.assertTrue(rep_ro_ok.get("backlog_checked"))
            self.assertEqual(rep_ro_ok.get("open_unblocked_ids"), ["REQ-001", "REQ-002"])

            # Starved wave on reconcile-ops fails check_backlog
            starved_wave = root / "wave_starved.json"
            starved_wave.write_text(
                json.dumps({"payloads": [{"title": "Builder 1", "workstream_id": "REQ-001"}]}),
                encoding="utf-8",
            )
            rc_ro_starve, rep_ro_starve = self.run_cli("reconcile-ops", str(gp), "--wave", str(starved_wave))
            self.assertEqual(rc_ro_starve, 1)
            self.assertTrue(any("[WORKSTREAM_PIVOT_STARVATION]" in e for e in rep_ro_starve["errors"]))

            # stop-gate --require-complete and close-goal MUST block while REQ-001/REQ-002 are unproven
            rc_sg_block, rep_sg_block = self.run_cli("stop-gate", str(gp), "--require-complete")
            self.assertEqual(rc_sg_block, 1)
            self.assertTrue(any("[UNPROVEN_BACKLOG_ITEM]" in e for e in rep_sg_block["errors"]))

            rc_cg_block, rep_cg_block = self.run_cli(
                "close-goal",
                str(gp),
                "--baseline",
                "0.5",
                "--best",
                "1.0",
                "--skeptic-cmd",
                "pytest -q",
                "--skeptic-cmd",
                "python -I -B check.py",
                "--round-summary",
                "Attempted premature close",
                "--evidence",
                str(ev_fp),
            )
            self.assertEqual(rc_cg_block, 1)
            self.assertTrue(any("[UNPROVEN_BACKLOG_ITEM]" in e for e in rep_cg_block["errors"]))
            self.assertEqual(json.loads(gp.read_text(encoding="utf-8"))["status"], "active")

            # Prove without L5 sign-off -> close-goal still blocks with [UNVERIFIED_WORKSTREAM_CLOSE]
            self.run_cli("backlog-sync", str(gp), "--prove", "REQ-001", "--prove", "REQ-002", "--evidence", str(ev_fp))
            rc_cg_nol5, rep_cg_nol5 = self.run_cli(
                "close-goal",
                str(gp),
                "--baseline",
                "0.5",
                "--best",
                "1.0",
                "--skeptic-cmd",
                "pytest -q",
                "--skeptic-cmd",
                "python -I -B check.py",
                "--round-summary",
                "Missing L5 on backlog",
                "--evidence",
                str(ev_fp),
            )
            self.assertEqual(rc_cg_nol5, 1)
            self.assertTrue(any("[UNVERIFIED_WORKSTREAM_CLOSE]" in e for e in rep_cg_nol5["errors"]))

            # Dropping an item while ledger_history_ids retains it fails stop-gate and reconcile-ops
            tampered = json.loads(gp.read_text(encoding="utf-8"))
            saved_ledger = list(tampered["request_ledger"])
            tampered["request_ledger"] = [saved_ledger[0]]
            gp.write_text(json.dumps(tampered, indent=2) + "\n", encoding="utf-8")
            rc_drop_ro, rep_drop_ro = self.run_cli("reconcile-ops", str(gp))
            self.assertEqual(rc_drop_ro, 1)
            self.assertTrue(any("[BACKLOG_ITEM_DROPPED]" in e for e in rep_drop_ro["errors"]))
            rc_drop_sg, rep_drop_sg = self.run_cli("stop-gate", str(gp))
            self.assertEqual(rc_drop_sg, 1)
            self.assertTrue(any("[BACKLOG_ITEM_DROPPED]" in e for e in rep_drop_sg["errors"]))

            # Restore ledger, record L5 verification, and close goal cleanly
            tampered["request_ledger"] = saved_ledger
            gp.write_text(json.dumps(tampered, indent=2) + "\n", encoding="utf-8")
            self.assertEqual(
                self.run_cli(
                    "backlog-sync", str(gp), "--prove", "REQ-001", "--prove", "REQ-002", "--evidence", str(ev_fp), "--l5-verified"
                )[0],
                0,
            )
            rc_cg_ok, rep_cg_ok = self.run_cli(
                "close-goal",
                str(gp),
                "--baseline",
                "0.5",
                "--best",
                "1.0",
                "--skeptic-cmd",
                "pytest -q",
                "--skeptic-cmd",
                "python -I -B check.py",
                "--round-summary",
                "Verified both backlog items with L5 sign-off",
                "--evidence",
                str(ev_fp),
            )
            self.assertEqual(rc_cg_ok, 0, rep_cg_ok)

    def test_04_tournament_fuse_four_plus_inspirations_and_l5_fanout_unbounded(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            prim = root / "primary"
            prim.mkdir()
            (prim / "alg.py").write_text(
                "def f1() -> int:\n    return 0\n\n"
                "def f2() -> int:\n    return 0\n\n"
                "def f3() -> int:\n    return 0\n\n"
                "def f4() -> int:\n    return 0\n",
                encoding="utf-8",
            )
            insp_dirs: list[str] = []
            for idx in range(1, 5):
                idir = root / f"insp_{idx}"
                idir.mkdir()
                lines = [
                    f"def f{k}() -> int:\n    return {k * 10 if k == idx else 0}\n"
                    for k in range(1, 5)
                ]
                (idir / "alg.py").write_text("\n".join(lines), encoding="utf-8")
                insp_dirs.append(str(idir))

            res_zero = tournament_fuse.tournament_fuse(prim, [], "alg.py")
            self.assertFalse(res_zero["ok"])
            self.assertTrue(any("INVALID_INSPIRATION_COUNT" in e for e in res_zero["errors"]))

            rc_tf, rep_tf = self.run_cli(
                "tournament-fuse",
                "--primary",
                str(prim),
                "--inspirations",
                *insp_dirs,
                "--target",
                "alg.py",
            )
            self.assertEqual(rc_tf, 0, rep_tf)
            self.assertEqual(len(rep_tf["inspirations"]), 4)
            self.assertEqual(len(rep_tf["orthogonal_inspiration_hunks"]), 4)

        # L5 fanout: 1 passes, 2 fails, 6 disjoint shards passes, duplicate shard fails
        res_one = reconcile_and_encoding_gates.validate_l5_and_builder_isolation(
            [{"role": "review", "depth": 1, "shard": "unified"}]
        )
        self.assertTrue(res_one["passed"], res_one)

        res_two = reconcile_and_encoding_gates.validate_l5_and_builder_isolation(
            [
                {"role": "review", "depth": 1, "shard": "s1"},
                {"role": "review", "depth": 1, "shard": "s2"},
            ]
        )
        self.assertFalse(res_two["passed"])
        self.assertTrue(any("[INVALID_L5_REVIEW_FANOUT]" in e for e in res_two["errors"]))

        six_shards = [{"role": "review", "depth": 1, "shard": f"shard_{i}"} for i in range(1, 7)]
        res_six = reconcile_and_encoding_gates.validate_l5_and_builder_isolation(six_shards)
        self.assertTrue(res_six["passed"], res_six)
        self.assertEqual(res_six["review_count"], 6)

        dup_six = list(six_shards)
        dup_six[5] = {"role": "review", "depth": 1, "shard": "shard_1"}
        res_dup = reconcile_and_encoding_gates.validate_l5_and_builder_isolation(dup_six)
        self.assertFalse(res_dup["passed"])
        self.assertTrue(any("[DUPLICATE_L5_REVIEW_SHARD]" in e for e in res_dup["errors"]))


if __name__ == "__main__":
    unittest.main()
