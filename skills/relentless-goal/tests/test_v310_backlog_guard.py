#!/usr/bin/env python3
"""Unit tests for hardened backlog_guard (v3.10)."""

from __future__ import annotations
import pathlib as _pl, sys as _sys
_sys.path.insert(0, str(_pl.Path(__file__).resolve().parents[1] / 'scripts'))

import argparse
import io
import json
from contextlib import redirect_stdout
from pathlib import Path
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import backlog_guard as bg


def _write_json(path: Path, payload: object) -> Path:
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


class BacklogGuardV310Tests(unittest.TestCase):
    def test_01_subparser_aliases_backlog_sync_and_sync_backlog(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            gp = _write_json(Path(td) / "goal.json", {"revision": 1, "request_ledger": []})
            parser = bg.build_parser()
            ns1 = parser.parse_args(["backlog-sync", str(gp), "--add", "REQ-1:First task"])
            ns2 = parser.parse_args(["sync-backlog", str(gp), "--add", "REQ-2:Second task", "--prev-goal", str(gp)])
            self.assertEqual(ns1.command, "backlog-sync")
            self.assertEqual(ns2.command, "sync-backlog")
            self.assertEqual(ns2.baseline_goal, gp)
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = bg.main(["sync-backlog", str(gp), "--add", "REQ-1:First task", "--criteria-id", "C1"])
            self.assertEqual(rc, 0)
            out = json.loads(buf.getvalue())
            self.assertTrue(out["ok"])
            self.assertEqual(out["subcommand"], "sync-backlog")
            saved = json.loads(gp.read_text(encoding="utf-8"))
            self.assertEqual(saved["revision"], 2)
            self.assertEqual(saved["request_ledger"][0]["criteria_ids"], ["C1"])

    def test_02_workstreams_and_user_requirements_containers(self) -> None:
        goal_ws = {
            "workstreams": [
                {"id": "WS-1", "summary": "Auth workstream", "status": "pending"},
            ]
        }
        goal_ur = {
            "user_requirements": [
                {"id": "UR-1", "summary": "Export PDF", "status": "in_progress"},
            ]
        }
        goal_combined = {
            "request_ledger": [{"id": "REQ-1", "summary": "Shared", "status": "pending"}],
            "workstreams": [
                {"id": "REQ-1", "summary": "Mirrored", "status": "pending"},
                {"id": "WS-2", "summary": "Extra workstream", "status": "pending"},
            ],
            "user_requirements": [{"id": "UR-3", "summary": "Extra req", "status": "pending"}],
        }
        self.assertTrue(bg.check_backlog(goal_ws)["ok"])
        self.assertTrue(bg.check_backlog(goal_ur)["ok"])
        res = bg.check_backlog(goal_combined)
        self.assertTrue(res["ok"])
        self.assertEqual(res["ledger_count"], 3)
        self.assertEqual(set(res["open_unblocked_ids"]), {"REQ-1", "WS-2", "UR-3"})

    def test_03_criteria_ids_linkage_valid_broken_and_unproven(self) -> None:
        goal_ok = {
            "criteria": [{"id": "C1", "status": "proven"}],
            "request_ledger": [
                {
                    "id": "REQ-1",
                    "summary": "Ship feature",
                    "status": "proven",
                    "criteria_ids": ["C1"],
                    "evidence": ["proof.txt"],
                    "verified_by_l5": True,
                }
            ],
        }
        self.assertTrue(bg.check_backlog(goal_ok, require_complete=True)["ok"])

        goal_broken = {
            "criteria": [{"id": "C1", "status": "proven"}],
            "request_ledger": [
                {"id": "REQ-1", "summary": "Ship", "status": "pending", "criteria_ids": ["C999"]}
            ],
        }
        res_b = bg.check_backlog(goal_broken)
        self.assertFalse(res_b["ok"])
        self.assertIn("[BROKEN_CRITERIA_LINKAGE]", res_b["violation_codes"])

        goal_unproven_c = {
            "criteria": [{"id": "C1", "status": "pending"}],
            "request_ledger": [
                {
                    "id": "REQ-1",
                    "summary": "Ship",
                    "status": "proven",
                    "criteria_ids": ["C1"],
                    "evidence": ["proof.txt"],
                }
            ],
        }
        res_u = bg.check_backlog(goal_unproven_c)
        self.assertFalse(res_u["ok"])
        self.assertIn("[UNPROVEN_LINKED_CRITERION]", res_u["violation_codes"])

    def test_04_cancel_requires_cancelled_by_user_and_verbatim_evidence(self) -> None:
        g_no_flag = {
            "request_ledger": [
                {
                    "id": "REQ-1",
                    "summary": "Drop it",
                    "status": "cancelled",
                    "cancel_evidence": "User said: drop REQ-1",
                }
            ]
        }
        r1 = bg.check_backlog(g_no_flag)
        self.assertFalse(r1["ok"])
        self.assertIn("[UNVERIFIED_BACKLOG_CANCEL]", r1["violation_codes"])

        g_no_quote = {
            "request_ledger": [
                {
                    "id": "REQ-1",
                    "summary": "Drop it",
                    "status": "cancelled",
                    "cancelled_by_user": True,
                }
            ]
        }
        r2 = bg.check_backlog(g_no_quote)
        self.assertFalse(r2["ok"])
        self.assertIn("[UNVERIFIED_BACKLOG_CANCEL]", r2["violation_codes"])

        g_alias_ok = {
            "request_ledger": [
                {
                    "id": "REQ-1",
                    "summary": "Drop it",
                    "status": "cancelled",
                    "cancelled_by_user": True,
                    "cancellation_evidence": "User said: cancel REQ-1",
                }
            ]
        }
        self.assertTrue(bg.check_backlog(g_alias_ok, require_complete=True)["ok"])

    def test_05_sync_backlog_cancel_sets_both_fields_and_rejects_unverified(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            gp = _write_json(
                Path(td) / "goal.json",
                {"request_ledger": [{"id": "REQ-1", "summary": "Item", "status": "pending"}]},
            )
            bad = bg.sync_backlog(gp, cancels=["REQ-1"], cancel_evidence="")
            self.assertFalse(bad["ok"])
            self.assertIn("[UNVERIFIED_BACKLOG_CANCEL]", bad["violation_codes"])

            bad2 = bg.sync_backlog(gp, cancels=["REQ-1"], cancel_evidence="drop it", cancelled_by_user=False)
            self.assertFalse(bad2["ok"])
            self.assertIn("[UNVERIFIED_BACKLOG_CANCEL]", bad2["violation_codes"])

            good = bg.sync_backlog(gp, cancels=["REQ-1"], cancel_evidence="User: skip REQ-1")
            self.assertTrue(good["ok"])
            saved = json.loads(gp.read_text(encoding="utf-8"))
            it = saved["request_ledger"][0]
            self.assertTrue(it["cancelled_by_user"])
            self.assertEqual(it["cancel_evidence"], "User: skip REQ-1")
            self.assertEqual(it["cancellation_evidence"], "User: skip REQ-1")
            self.assertTrue(bg.check_backlog(gp, require_complete=True)["ok"])

    def test_06_defect_report_not_reopened_flagged(self) -> None:
        goal = {
            "request_ledger": [
                {
                    "id": "REQ-1",
                    "summary": "Physics",
                    "status": "proven",
                    "evidence": ["ok.txt"],
                    "open_defects": ["Camera clips through wall"],
                }
            ]
        }
        res = bg.check_backlog(goal)
        self.assertFalse(res["ok"])
        self.assertIn("[DEFECT_REPORT_NOT_REOPENED]", res["violation_codes"])

        goal_alt = {
            "request_ledger": [
                {
                    "id": "REQ-2",
                    "summary": "Audio",
                    "status": "proven",
                    "evidence": ["ok.txt"],
                    "unresolved_defects": 2,
                }
            ]
        }
        res2 = bg.check_backlog(goal_alt)
        self.assertFalse(res2["ok"])
        self.assertIn("[DEFECT_REPORT_NOT_REOPENED]", res2["violation_codes"])

    def test_07_sync_backlog_auto_reopens_proven_item_with_defects(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            gp = _write_json(
                Path(td) / "goal.json",
                {
                    "revision": 3,
                    "request_ledger": [
                        {
                            "id": "REQ-1",
                            "summary": "UI",
                            "status": "proven",
                            "verified_by_l5": True,
                            "skeptic_verified": True,
                            "exhaustion_verified": True,
                            "runtime_verified": True,
                            "open_defects": ["Button overlaps header"],
                            "evidence": ["shot.png"],
                        }
                    ],
                },
            )
            res = bg.sync_backlog(gp, adds=["REQ-2:Add dark mode"])
            self.assertTrue(res["ok"])
            saved = json.loads(gp.read_text(encoding="utf-8"))
            it = saved["request_ledger"][0]
            self.assertEqual(it["status"], "reopened")
            self.assertFalse(it["verified_by_l5"])
            self.assertFalse(it["skeptic_verified"])
            self.assertFalse(it["exhaustion_verified"])
            self.assertFalse(it["runtime_verified"])

    def test_08_backlog_item_dropped_via_ledger_history_ids(self) -> None:
        goal = {
            "ledger_history_ids": ["REQ-1", "REQ-2"],
            "request_ledger": [{"id": "REQ-2", "summary": "Only second", "status": "pending"}],
        }
        res = bg.check_backlog(goal)
        self.assertFalse(res["ok"])
        self.assertIn("[BACKLOG_ITEM_DROPPED]", res["violation_codes"])

    def test_09_backlog_item_dropped_via_baseline_goal_and_criteria(self) -> None:
        base = {
            "criteria": [{"id": "C1", "status": "pending"}],
            "ledger_history_ids": ["REQ-0"],
            "request_ledger": [{"id": "REQ-1", "summary": "Initial", "status": "pending"}],
        }
        cur = {
            "criteria": [],
            "request_ledger": [{"id": "REQ-2", "summary": "Pivoted", "status": "pending"}],
        }
        res = bg.check_backlog(cur, baseline_goal_source=base)
        self.assertFalse(res["ok"])
        self.assertIn("[BACKLOG_ITEM_DROPPED]", res["violation_codes"])
        self.assertGreaterEqual(len(res["errors"]), 3)

    def test_10_sync_backlog_baseline_goal_preserves_dropped_items(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = _write_json(
                Path(td) / "base.json",
                {
                    "criteria": [{"id": "C1", "status": "pending"}],
                    "ledger_history_ids": ["REQ-1"],
                    "request_ledger": [{"id": "REQ-1", "summary": "First", "status": "pending"}],
                },
            )
            cur = _write_json(
                Path(td) / "cur.json",
                {"revision": 1, "criteria": [], "request_ledger": []},
            )
            res = bg.sync_backlog(cur, adds=["REQ-2:Second"], baseline_goal_path=base)
            self.assertTrue(res["ok"])
            chk = bg.check_backlog(cur, baseline_goal_source=base)
            self.assertTrue(chk["ok"])
            self.assertEqual(chk["ledger_count"], 2)

    def test_11_stale_task_graph_backlog(self) -> None:
        goal = {
            "request_ledger": [
                {"id": "REQ-1", "summary": "A", "status": "pending"},
                {"id": "REQ-2", "summary": "B", "status": "in_progress"},
            ]
        }
        tg_stale = {"tasks": [{"id": "T1", "workstream_id": "REQ-1"}]}
        r_bad = bg.check_backlog(goal, task_graph_source=tg_stale)
        self.assertFalse(r_bad["ok"])
        self.assertIn("[STALE_TASK_GRAPH_BACKLOG]", r_bad["violation_codes"])

        tg_ok = {"tasks": [{"id": "T1", "workstream_ids": ["REQ-1", "REQ-2"]}]}
        self.assertTrue(bg.check_backlog(goal, task_graph_source=tg_ok)["ok"])

    def test_12_workstream_pivot_starvation(self) -> None:
        goal = {
            "request_ledger": [
                {"id": "REQ-1", "summary": "A", "status": "in_progress"},
                {"id": "REQ-2", "summary": "B", "status": "pending"},
            ]
        }
        wave_starved = {
            "payloads": [
                {"role": "builder", "workstream_id": "REQ-1"},
                {"role": "builder", "workstream_id": "REQ-1"},
                {"role": "l5_skeptic", "workstream_id": "REQ-1"},
            ]
        }
        res = bg.check_backlog(goal, wave_source=wave_starved)
        self.assertFalse(res["ok"])
        self.assertIn("[WORKSTREAM_PIVOT_STARVATION]", res["violation_codes"])

    def test_13_under_swarmed_backlog_wave(self) -> None:
        goal = {
            "request_ledger": [
                {"id": "REQ-1", "summary": "A", "status": "pending"},
                {"id": "REQ-2", "summary": "B", "status": "pending"},
            ]
        }
        wave_small = {
            "payloads": [
                {"role": "builder", "workstream_id": "REQ-1"},
                {"role": "l5_verifier", "workstream_id": "REQ-2"},
            ]
        }
        res = bg.check_backlog(goal, wave_source=wave_small)
        self.assertFalse(res["ok"])
        self.assertIn("[UNDER_SWARMED_BACKLOG_WAVE]", res["violation_codes"])

    def test_14_missing_parallel_verification_swarm_flag_and_cook_mode(self) -> None:
        goal = {
            "request_ledger": [
                {"id": "REQ-1", "summary": "A", "status": "in_progress"},
                {"id": "REQ-2", "summary": "B", "status": "pending"},
            ]
        }
        wave_no_qa = {
            "payloads": [
                {"role": "builder", "workstream_id": "REQ-1"},
                {"role": "builder", "workstream_id": "REQ-2"},
                {"role": "builder", "workstream_id": "REQ-1"},
            ]
        }
        r_flag = bg.check_backlog(goal, wave_source=wave_no_qa, require_verification_lane=True)
        self.assertFalse(r_flag["ok"])
        self.assertIn("[MISSING_PARALLEL_VERIFICATION_SWARM]", r_flag["violation_codes"])

        r_cook = bg.check_backlog(goal, wave_source=wave_no_qa, cook_mode=True)
        self.assertFalse(r_cook["ok"])
        self.assertIn("[MISSING_PARALLEL_VERIFICATION_SWARM]", r_cook["violation_codes"])

        wave_with_qa = {
            "payloads": [
                {"role": "builder", "workstream_id": "REQ-1"},
                {"role": "builder", "workstream_id": "REQ-2"},
                {"role": "L5 skeptic verifier", "workstream_id": "REQ-1"},
            ]
        }
        self.assertTrue(bg.check_backlog(goal, wave_source=wave_with_qa, require_verification_lane=True, cook_mode=True)["ok"])

    def test_15_smoke_only_verification_rejected(self) -> None:
        goal_smoke = {
            "request_ledger": [
                {
                    "id": "REQ-1",
                    "summary": "3D render",
                    "status": "proven",
                    "requires_runtime_verification": True,
                    "runtime_verified": False,
                    "verification_kind": "smoke_only",
                    "evidence": ["out.log"],
                }
            ]
        }
        res = bg.check_backlog(goal_smoke)
        self.assertFalse(res["ok"])
        self.assertIn("[SMOKE_ONLY_VERIFICATION_REJECTED]", res["violation_codes"])

        goal_ok = {
            "request_ledger": [
                {
                    "id": "REQ-1",
                    "summary": "3D render",
                    "status": "proven",
                    "requires_runtime_verification": True,
                    "runtime_verified": True,
                    "verification_kind": "runtime_visual",
                    "evidence": ["out.png"],
                    "verified_by_l5": True,
                }
            ]
        }
        self.assertTrue(bg.check_backlog(goal_ok, require_runtime_verification=True, require_complete=True)["ok"])

    def test_16_unverified_workstream_close_and_skeptic_exhaustion_parity(self) -> None:
        goal_unv = {
            "request_ledger": [
                {
                    "id": "REQ-1",
                    "summary": "Core",
                    "status": "proven",
                    "evidence": ["a.txt"],
                    "verified_by_l5": False,
                }
            ]
        }
        res = bg.check_backlog(goal_unv, require_complete=True, cook_mode=True)
        self.assertFalse(res["ok"])
        self.assertEqual(res["violation_codes"].count("[UNVERIFIED_WORKSTREAM_CLOSE]"), 1)
        self.assertEqual(len([v for v in res["violations"] if v["code"] == "[UNVERIFIED_WORKSTREAM_CLOSE]"]), 1)

        goal_sk_ex = {
            "request_ledger": [
                {
                    "id": "REQ-1",
                    "summary": "Core",
                    "status": "proven",
                    "evidence": ["a.txt"],
                    "skeptic_verified": True,
                    "exhaustion_verified": True,
                }
            ]
        }
        self.assertTrue(bg.check_backlog(goal_sk_ex, require_complete=True)["ok"])

    def test_17_reject_bool_as_int_in_goal_wave_and_sync(self) -> None:
        self.assertFalse(bg.is_strict_int(True))
        self.assertFalse(bg.is_strict_int(False))
        self.assertTrue(bg.is_strict_int(3))
        self.assertFalse(bg.is_finite_number(True))

        goal_bool = {
            "revision": True,
            "request_ledger": [{"id": "REQ-1", "summary": "X", "status": "pending", "added_turn": False}],
        }
        res = bg.check_backlog(goal_bool)
        self.assertFalse(res["ok"])
        self.assertIn("[INVALID_NUMERIC_TYPE]", res["violation_codes"])

        wave_bool = {"payloads": [{"role": "builder", "workstream_id": "REQ-1", "priority": True}]}
        res_w = bg.check_backlog({"request_ledger": [{"id": "REQ-1", "summary": "X", "status": "pending"}]}, wave_source=wave_bool)
        self.assertFalse(res_w["ok"])
        self.assertIn("[INVALID_NUMERIC_TYPE]", res_w["violation_codes"])

        with tempfile.TemporaryDirectory() as td:
            gp = _write_json(Path(td) / "goal.json", {"revision": 1, "request_ledger": []})
            res_s = bg.sync_backlog(gp, adds=["REQ-1:Task"], turn_index=True)
            self.assertFalse(res_s["ok"])
            self.assertIn("[INVALID_NUMERIC_TYPE]", res_s["violation_codes"])

    def test_18_reject_nan_and_inf_in_dict_and_json_files(self) -> None:
        self.assertFalse(bg.is_finite_number(float("nan")))
        self.assertFalse(bg.is_finite_number(float("inf")))
        self.assertFalse(bg.is_finite_number(float("-inf")))

        goal_nan = {
            "score": float("nan"),
            "request_ledger": [{"id": "REQ-1", "summary": "X", "status": "pending", "metric": float("inf")}],
        }
        res = bg.check_backlog(goal_nan)
        self.assertFalse(res["ok"])
        self.assertIn("[NON_FINITE_NUMBER]", res["violation_codes"])

        with tempfile.TemporaryDirectory() as td:
            bad_json = Path(td) / "nan_goal.json"
            bad_json.write_text('{"revision": 1, "score": NaN, "request_ledger": []}', encoding="utf-8")
            res_f = bg.check_backlog(bad_json)
            self.assertFalse(res_f["ok"])
            self.assertIn("[NON_FINITE_NUMBER]", res_f["violation_codes"])

            bad_wave = Path(td) / "inf_wave.json"
            bad_wave.write_text('[{"role": "builder", "score": Infinity}]', encoding="utf-8")
            ok_goal = _write_json(Path(td) / "ok_goal.json", {"request_ledger": [{"id": "REQ-1", "summary": "A", "status": "pending"}]})
            res_w = bg.check_backlog(ok_goal, wave_source=bad_wave)
            self.assertFalse(res_w["ok"])
            self.assertIn("[NON_FINITE_NUMBER]", res_w["violation_codes"])

    def test_19_check_evidence_paths_zero_byte_and_missing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            empty_ev = td_p / "empty.log"
            empty_ev.write_text("", encoding="utf-8")
            real_ev = td_p / "real.log"
            real_ev.write_text("verified ok\n", encoding="utf-8")

            gp_bad = _write_json(
                td_p / "g_bad.json",
                {"request_ledger": [{"id": "REQ-1", "summary": "A", "status": "proven", "evidence": ["empty.log", "missing.log"]}]},
            )
            r_bad = bg.check_backlog(gp_bad, check_evidence_paths=True)
            self.assertFalse(r_bad["ok"])
            self.assertIn("[MISSING_BACKLOG_EVIDENCE]", r_bad["violation_codes"])

            gp_ok = _write_json(
                td_p / "g_ok.json",
                {"request_ledger": [{"id": "REQ-1", "summary": "A", "status": "proven", "evidence": ["real.log"], "verified_by_l5": True}]},
            )
            self.assertTrue(bg.check_backlog(gp_ok, check_evidence_paths=True, require_complete=True)["ok"])

    def test_20_cli_for_cook_audit_flags_and_exit_codes(self) -> None:
        root = argparse.ArgumentParser()
        sp = root.add_subparsers(dest="command", required=True)
        bg.register_backlog_subparsers(sp, for_cook_audit=True)
        ns_sync = root.parse_args(["sync-backlog", "g.json", "--receipt-dir", "rdir", "--json"])
        self.assertEqual(ns_sync.command, "sync-backlog")
        self.assertEqual(ns_sync.receipt_dir, Path("rdir"))
        ns_chk = root.parse_args(["check-backlog", "g.json", "--prev-goal", "p.json", "--receipt-dir", "rdir"])
        self.assertEqual(ns_chk.baseline_goal, Path("p.json"))

        with tempfile.TemporaryDirectory() as td:
            gp = _write_json(
                Path(td) / "goal.json",
                {"request_ledger": [{"id": "REQ-1", "summary": "Open", "status": "pending"}]},
            )
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = bg.main(["check-backlog", str(gp), "--require-complete"])
            self.assertEqual(rc, 1)
            parsed = json.loads(buf.getvalue())
            self.assertIn("[UNPROVEN_BACKLOG_ITEM]", parsed["violation_codes"])


if __name__ == "__main__":
    unittest.main()
