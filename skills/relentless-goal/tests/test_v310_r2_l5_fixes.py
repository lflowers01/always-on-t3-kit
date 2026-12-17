#!/usr/bin/env python3
"""Regression tests for v3.10 Round-2 blind L5 findings."""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

SKILL_ROOT = Path(__file__).resolve().parents[1]
SIBLING_ROOT = SKILL_ROOT.parent
ZV = SIBLING_ROOT / "zerg" / "scripts" / "zerg_validate.py"
CA = SIBLING_ROOT / "relentless-goal" / "scripts" / "cook_audit.py"


def _run_py(args: list[str]) -> tuple[int, str]:
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONNOUSERSITE"] = "1"
    r = subprocess.run([sys.executable, "-I", "-B", *args], env=env, capture_output=True, text=True)
    return r.returncode, r.stdout.strip()


class TestV310Round2L5Fixes(unittest.TestCase):
    def test_zerg_skill_numbering_and_local_tool_invariant_above_stop(self) -> None:
        txt = (SIBLING_ROOT / "zerg" / "SKILL.md").read_text(encoding="utf-8")
        above_stop = txt.split("<!-- SUBAGENT-STOP", 1)[0]
        for n in range(1, 7):
            self.assertIn(f"\n{n}. **", above_stop)
        self.assertIn("One-pass local tool pairing", above_stop)

    def test_quick_ref_l0_plan_and_uncapped_lattice(self) -> None:
        q = (SIBLING_ROOT / "zerg" / "references" / "cli-quick-reference.md").read_text(encoding="utf-8")
        sec1 = q.split("## 2.", 1)[0]
        self.assertIn("`l0-plan`", sec1)
        self.assertNotIn("--hard-cap-depth 64", q)
        self.assertLessEqual(len(q.encode("utf-8")), 5950)

    def test_init_goal_preserves_user_directives_unless_allow_reset(self) -> None:
        if not CA.is_file():
            return
        with tempfile.TemporaryDirectory() as td:
            gp = Path(td) / "goal.json"
            rc, _ = _run_py([str(CA), "init-goal", str(gp), "--id", "g1", "--objective", "Obj 1", "--max-recursion-depth", "65", "--json"])
            self.assertEqual(rc, 0)
            rc2, _ = _run_py([str(CA), "backlog-sync", str(gp), "--add", "T1:Ship core", "--priority", "P0", "--directive", "Never drop P0", "--json"])
            self.assertEqual(rc2, 0)
            rc3, _ = _run_py([str(CA), "init-goal", str(gp), "--id", "g1", "--objective", "Obj 2", "--json"])
            self.assertEqual(rc3, 0)
            merged = json.loads(gp.read_text(encoding="utf-8"))
            self.assertEqual(len(merged.get("request_ledger", [])), 1)
            self.assertEqual(len(merged.get("user_directives", [])), 1)
            rc4, _ = _run_py([str(CA), "init-goal", str(gp), "--id", "g1", "--objective", "Fresh", "--allow-reset", "--json"])
            self.assertEqual(rc4, 0)
            reset_g = json.loads(gp.read_text(encoding="utf-8"))
            self.assertEqual(len(reset_g.get("user_directives", [])), 0)

    def test_check_backlog_rejects_two_l5_verifiers(self) -> None:
        if not ZV.is_file():
            return
        with tempfile.TemporaryDirectory() as td:
            gp = Path(td) / "goal.json"
            gp.write_text(json.dumps({"id": "g", "request_ledger": [{"id": "T1", "priority": "P0", "summary": "A", "status": "in_progress"}]}), encoding="utf-8")
            w2 = Path(td) / "wave2.json"
            w2.write_text(json.dumps({"payloads": [
                {"role": "implementation", "workstream_id": "T1", "title": "B1"},
                {"role": "review", "workstream_id": "T1", "title": "L5-1"},
                {"role": "review", "workstream_id": "T1", "title": "L5-2"},
            ]}), encoding="utf-8")
            rc, out = _run_py([str(ZV), "--json", "check-backlog", str(gp), "--wave", str(w2), "--require-verification-lane", "--cook-mode"])
            self.assertEqual(rc, 1)
            self.assertIn("[INVALID_L5_FANOUT]", out)

    def test_lattice_check_default_32_and_uncapped_65(self) -> None:
        if not ZV.is_file():
            return
        with tempfile.TemporaryDirectory() as td:
            nodes_32 = [{"id": "n0", "depth": 0}] + [
                {"id": f"n{i}", "parent_id": f"n{i-1}", "depth": i, "isolation": "shared", "writes": ["src/**"]}
                for i in range(1, 33)
            ]
            sp32 = Path(td) / "lat32.json"
            sp32.write_text(json.dumps({"nodes": nodes_32}), encoding="utf-8")
            rc32, _ = _run_py([str(ZV), "--json", "lattice-check", str(sp32)])
            self.assertEqual(rc32, 0)
            nodes_65 = nodes_32 + [
                {"id": f"n{i}", "parent_id": f"n{i-1}", "depth": i, "isolation": "shared", "writes": ["src/**"]}
                for i in range(33, 66)
            ]
            sp65 = Path(td) / "lat65.json"
            sp65.write_text(json.dumps({"nodes": nodes_65}), encoding="utf-8")
            rc65, _ = _run_py([str(ZV), "--json", "lattice-check", str(sp65), "--max-depth", "65"])
            self.assertEqual(rc65, 0)

    def test_skill_lint_repo_root_and_skills_subdir(self) -> None:
        if not ZV.is_file():
            return
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "pkg"
            (repo / "skills").mkdir(parents=True)
            for s in ("zerg", "relentless-goal"):
                shutil.copytree(SIBLING_ROOT / s, repo / "skills" / s, ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc"))
            (repo / "README.md").write_text("# Clean Package\n\nPlain readme.\n", encoding="utf-8")
            for target in (repo, repo / "skills"):
                rc, out = _run_py([str(ZV), "--json", "skill-lint", str(target), "--strict-ecosystem", "--mit-public-stage", "--require-openai-yaml"])
                self.assertEqual(rc, 0, out)
                self.assertEqual(json.loads(out)["skills_checked"], 2)


if __name__ == "__main__":
    unittest.main()
