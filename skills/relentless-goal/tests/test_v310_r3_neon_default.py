#!/usr/bin/env python3
"""Regression tests for Neon-default swarm routing, speed-sensitive Carbon block, and explicit-only Argon."""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SIBLING_ROOT = Path(__file__).resolve().parents[2]
ZV = SIBLING_ROOT / "zerg" / "scripts" / "zerg_validate.py"


def _run_zv(args: list[str]) -> tuple[int, dict]:
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONNOUSERSITE"] = "1"
    r = subprocess.run([sys.executable, "-I", "-B", str(ZV), "--json", *args], env=env, capture_output=True, text=True)
    return r.returncode, json.loads(r.stdout)


class TestNeonDefaultAndArgonGuard(unittest.TestCase):
    def test_route_plan_defaults_to_neon_and_switches_for_complex_or_latency(self) -> None:
        if not ZV.is_file():
            return
        with tempfile.TemporaryDirectory() as td:
            sp = Path(td) / "r.json"
            sp.write_text(json.dumps({"writer_task_count": 3, "touched_file_count": 3}), encoding="utf-8")
            rc, d = _run_zv(["route-plan", str(sp)])
            self.assertEqual(rc, 0)
            self.assertEqual(d["recommended_models"]["default_worker_model"], "gemini-4-neon")
            self.assertFalse(d["recommended_models"]["forbid_carbon"])
            _, df = _run_zv(["route-plan", str(sp), "--fast"])
            self.assertEqual(df["recommended_models"]["default_worker_model"], "gemini-4-neon")
            self.assertTrue(df["recommended_models"]["forbid_carbon"])
            _, dl = _run_zv(["route-plan", str(sp), "--latency-critical"])
            self.assertEqual(dl["recommended_models"]["default_worker_model"], "gemini-4-hydrogen")
            sp_c = Path(td) / "rc.json"
            sp_c.write_text(json.dumps({"writer_task_count": 3, "touched_file_count": 3, "needs_perfection": True}), encoding="utf-8")
            _, dc = _run_zv(["route-plan", str(sp_c)])
            self.assertEqual(dc["recommended_models"]["default_worker_model"], "gemini-4-carbon")

    def test_delegation_fast_blocks_carbon_and_argon_requires_explicit_opt_in(self) -> None:
        if not ZV.is_file():
            return
        base_task = "Workflow mode: thorough verification (active)\nRead ~/.agents/skills/zerg/SKILL.md and ~/.agents/skills/relentless-goal/SKILL.md (<SUBAGENT-STOP>). Build slice."
        with tempfile.TemporaryDirectory() as td:
            p_c = Path(td) / "c.json"
            p_c.write_text(json.dumps([{"role": "implementation", "isolation": "shared", "owned_writes": ["a.py"], "target": {"providerInstanceId": "emulated_antigravity", "model": "gemini-4-carbon", "options": {"thought_level": "high"}}, "task": base_task}]), encoding="utf-8")
            rc_f, df = _run_zv(["delegation", str(p_c), "--fast"])
            self.assertEqual(rc_f, 1)
            self.assertTrue(any("CARBON_ON_SPEED_SENSITIVE_TASK" in e for e in df["errors"]))
            p_a = Path(td) / "a.json"
            p_a.write_text(json.dumps([{"role": "implementation", "isolation": "shared", "owned_writes": ["a.py"], "target": {"providerInstanceId": "emulated_antigravity", "model": "gemini-4-argon", "options": {"thought_level": "high"}}, "task": base_task}]), encoding="utf-8")
            rc_a0, _ = _run_zv(["delegation", str(p_a), "--allow-frontier-models"])
            self.assertEqual(rc_a0, 1)
            rc_a1, _ = _run_zv(["delegation", str(p_a), "--allow-argon"])
            self.assertEqual(rc_a1, 0)


if __name__ == "__main__":
    unittest.main()
