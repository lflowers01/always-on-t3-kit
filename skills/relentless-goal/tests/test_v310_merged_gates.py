#!/usr/bin/env python3
"""Integration tests for v3.10 merged gates: priority, directives, anti-overcook, l0-plan, and peer briefs."""

from __future__ import annotations
import pathlib as _pl, sys as _sys
_sys.path.insert(0, str(_pl.Path(__file__).resolve().parents[1] / 'scripts'))

import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = pathlib.Path(__file__).resolve().parents[1] / "scripts"
ZV = SCRIPTS / "zerg_validate.py"
CA = SCRIPTS / "cook_audit.py"


class V310MergedGatesTest(unittest.TestCase):
    def test_backlog_priority_inversion_and_directives(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            gp = pathlib.Path(td) / "goal.json"
            gp.write_text(json.dumps({"id": "g1", "objective": "test", "status": "active", "criteria": []}), encoding="utf-8")
            bg = SCRIPTS / "backlog_guard.py"
            r1 = subprocess.run([sys.executable, "-I", "-B", str(bg), "--json", "backlog-sync", str(gp), "--add", "REQ-P0:Fix critical crash", "--priority", "P0", "--directive", "DIR-1:Never use flash"], capture_output=True, text=True)
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            r2 = subprocess.run([sys.executable, "-I", "-B", str(bg), "--json", "backlog-sync", str(gp), "--add", "REQ-P2:Polish docs", "--priority", "P2"], capture_output=True, text=True)
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)

            wave = pathlib.Path(td) / "wave.json"
            wave.write_text(json.dumps([{"workstream_id": "REQ-P2", "role": "implementation"}, {"workstream_id": "REQ-P2", "role": "implementation"}, {"workstream_id": "REQ-P2", "role": "verification"}]), encoding="utf-8")
            rc = subprocess.run([sys.executable, "-I", "-B", str(bg), "--json", "check-backlog", str(gp), "--wave", str(wave)], capture_output=True, text=True)
            self.assertNotEqual(rc.returncode, 0)
            self.assertIn("[PRIORITY_INVERSION_STARVATION]", rc.stdout)

            data = json.loads(gp.read_text(encoding="utf-8"))
            data["user_directives"] = []
            gp.write_text(json.dumps(data), encoding="utf-8")
            rd = subprocess.run([sys.executable, "-I", "-B", str(bg), "--json", "check-backlog", str(gp)], capture_output=True, text=True)
            self.assertNotEqual(rd.returncode, 0)
            self.assertIn("[DIRECTIVE_DROPPED]", rd.stdout)

    def test_l0_plan_and_peer_brief_cli(self) -> None:
        if not ZV.is_file():
            return
        with tempfile.TemporaryDirectory() as td:
            ref = pathlib.Path(td) / "prior_art.md"
            ref.write_text("# Prior Art Notes\n", encoding="utf-8")
            plan = pathlib.Path(td) / "plan.json"
            plan.write_text(json.dumps({"task": "Build 3D renderer", "research_benefit_pct": 25, "prior_art_refs": [str(ref)]}), encoding="utf-8")
            rl0 = subprocess.run([sys.executable, "-I", "-B", str(ZV), "l0-plan", str(plan), "--json"], capture_output=True, text=True)
            self.assertEqual(rl0.returncode, 0, rl0.stdout + rl0.stderr)

            rb = subprocess.run([sys.executable, "-I", "-B", str(ZV), "compile-brief", "--role", "implementation", "--task", "Implement module A", "--write", "src/a.py", "--verify-cmd", "pytest -q", "--peers", "worker-b", "worker-qa", "--collab-dir", "scratch/collab", "--json"], capture_output=True, text=True)
            self.assertEqual(rb.returncode, 0, rb.stdout + rb.stderr)
            bobj = json.loads(rb.stdout)
            self.assertIn("worker-b", bobj["brief"])
            self.assertIn("scratch/collab", bobj["brief"])

    def test_super_overcook_spin_rejected(self) -> None:
        if not CA.is_file():
            return
        with tempfile.TemporaryDirectory() as td:
            ev = pathlib.Path(td) / "ev.txt"
            ev.write_text("ok\n", encoding="utf-8")
            gp = pathlib.Path(td) / "goal.json"
            gp.write_text(json.dumps({
                "id": "g-spin", "objective": "test", "status": "complete",
                "cook_mode": {"active": True, "max_recursion_depth": 12},
                "criteria": [{"id": "C1", "description": "pass", "status": "proven", "evidence": [str(ev)]}],
                "deep_optimize": {
                    "baseline": 0.80, "best_verified": 0.8008, "end_to_end_verified": True, "stop_outcome": "quality_exhausted",
                    "skeptic_pass": {"independent": True, "provider": "emulated_antigravity", "model": "gemini-4-neon", "thought_level": "xhigh", "executed_commands": ["pytest"], "unresolved_defects": 0},
                    "exhaustion_audit": {
                        "rounds_completed": 2,
                        "rounds": [
                            {"round": 1, "improved": "tiny1", "score_before": 0.8000, "score_after": 0.8004, "findings": [], "falsifications": []},
                            {"round": 2, "improved": "tiny2", "score_before": 0.8004, "score_after": 0.8008, "findings": [], "falsifications": []},
                        ],
                        "remaining_credible_improvements": [],
                    },
                },
            }), encoding="utf-8")
            rs = subprocess.run([sys.executable, "-I", "-B", str(CA), "stop-gate", str(gp), "--require-complete", "--require-cook-mode", "--require-exhaustion", "--json"], capture_output=True, text=True)
            self.assertNotEqual(rs.returncode, 0)
            self.assertIn("[SUPER_OVERCOOK_SPIN]", rs.stdout)


if __name__ == "__main__":
    unittest.main()
