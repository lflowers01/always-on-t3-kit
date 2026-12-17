#!/usr/bin/env python3
"""Unit and performance tests for l0_and_tools_guard.py (v310_m2)."""

from __future__ import annotations
import pathlib as _pl, sys as _sys
_sys.path.insert(0, str(_pl.Path(__file__).resolve().parents[1] / 'scripts'))

import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True

_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

import l0_and_tools_guard as guard  # noqa: E402

REAL_SKILLS_DIR = Path.home() / ".agents" / "skills"


class TestL0AndToolsGuard(unittest.TestCase):
    def test_01_infer_research_benefit_defaults_to_ge_1_for_nontrivial_domains(self) -> None:
        for task in (
            "Design distributed consensus architecture",
            "Build WebGL 3D PBR mesh renderer",
            "Zero-shot algorithm for routing optimization",
            "Create visual DOM dashboard layout",
        ):
            pct = guard.infer_research_benefit_pct({"task": task})
            self.assertGreaterEqual(pct, 1, msg=f"Expected >=1 for {task!r}")

    def test_02_self_contained_local_skips_l0_requirement(self) -> None:
        res = guard.evaluate_l0_research_gate(
            {"task": "Refactor local helper", "self_contained_local": True}
        )
        self.assertTrue(res["passed"])
        self.assertFalse(res["l0_required"])
        self.assertEqual(res["research_benefit_pct"], 0)
        self.assertTrue(any("self_contained_local=true" in w for w in res["warnings"]))

    def test_03_explicit_research_benefit_pct_boundaries(self) -> None:
        ok_zero = guard.evaluate_l0_research_gate(
            {"task": "Tiny local rename", "research_benefit_pct": 0}
        )
        self.assertTrue(ok_zero["passed"])
        self.assertFalse(ok_zero["l0_required"])

        need_one = guard.evaluate_l0_research_gate(
            {"task": "Tiny local rename", "research_benefit_pct": 1}
        )
        self.assertFalse(need_one["passed"])
        self.assertTrue(need_one["l0_required"])
        self.assertTrue(any("[MISSING_L0_PRIOR_ART_REFS]" in e for e in need_one["errors"]))

    def test_04_invalid_research_benefit_pct_rejected(self) -> None:
        for bad in (True, -5, 105, "high"):
            res = guard.evaluate_l0_research_gate({"task": "x", "research_benefit_pct": bad})
            self.assertFalse(res["passed"])
            self.assertTrue(any("[INVALID_RESEARCH_BENEFIT_PCT]" in e for e in res["errors"]))

    def test_05_missing_prior_art_refs_on_nontrivial_task_fails(self) -> None:
        res = guard.evaluate_l0_research_gate(
            {"task": "Build 3D spatial renderer architecture", "context_mode": "zero_shot_grounded"}
        )
        self.assertFalse(res["passed"])
        self.assertTrue(res["l0_required"])
        self.assertTrue(any("[MISSING_L0_PRIOR_ART_REFS]" in e for e in res["errors"]))

    def test_06_nonexistent_and_zero_byte_prior_art_refs_fail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            empty_ref = root / "empty_notes.md"
            empty_ref.write_text("", encoding="utf-8")
            res_empty = guard.evaluate_l0_research_gate(
                {"task": "Algorithmic solver", "prior_art_refs": ["empty_notes.md"]},
                repo_root=root,
            )
            self.assertFalse(res_empty["passed"])
            self.assertTrue(any("[MISSING_L0_PRIOR_ART_REFS]" in e for e in res_empty["errors"]))

            res_missing = guard.evaluate_l0_research_gate(
                {"task": "Algorithmic solver", "prior_art_refs": ["does_not_exist.pdf"]},
                repo_root=root,
            )
            self.assertFalse(res_missing["passed"])
            self.assertTrue(any("[MISSING_L0_PRIOR_ART_REFS]" in e for e in res_missing["errors"]))

    def test_07_valid_prior_art_refs_pass_and_emit_compile_brief_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paper = root / "paper_notes.md"
            paper.write_text("# Prior art notes\n", encoding="utf-8")
            img = root / "ref_layout.png"
            img.write_bytes(b"\x89PNG\r\n\x1a\n")

            res = guard.evaluate_l0_research_gate(
                {
                    "task": "Build visual 3D architecture",
                    "prior_art_refs": ["paper_notes.md", {"path": str(img)}],
                },
                repo_root=root,
            )
            self.assertTrue(res["passed"])
            self.assertEqual(len(res["prior_art_refs_verified"]), 2)
            self.assertEqual(res["compile_brief_files_read"], res["prior_art_refs_verified"])
            self.assertIn(paper.resolve().as_posix(), res["compile_brief_files_read"])
            self.assertIn(img.resolve().as_posix(), res["compile_brief_files_read"])

    def test_08_inject_l0_into_brief_spec_deduplicates_files_read(self) -> None:
        l0_res = {
            "compile_brief_files_read": ["C:/repo/notes.md", "C:/repo/ref.png"],
            "matched_paths": ["C:/skills/formal-verify/SKILL.md"],
        }
        brief = {"role": "implementation", "files": {"read": ["C:/repo/notes.md"], "create": ["C:/repo/a.py"]}}
        updated = guard.inject_l0_into_brief_spec(brief, l0_res)
        self.assertEqual(
            updated["files"]["read"],
            ["C:/repo/notes.md", "C:/repo/ref.png", "C:/skills/formal-verify/SKILL.md"],
        )
        self.assertEqual(updated["files"]["create"], ["C:/repo/a.py"])

    def test_09_local_skill_matcher_returns_1_to_3_high_confidence_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp) / "skills"
            for name, desc in (
                ("formal-verify", "Model-check thread protocols with TLA+ and TLC, prove invariants with Lean 4."),
                ("xlsx", "Open, read, edit, or fix spreadsheet .xlsx and .csv files."),
                ("pdf", "Read or extract text and tables from PDF documents."),
                ("cooking-pasta", "Boil salted water and cook pasta al dente."),
            ):
                d = sdir / name
                d.mkdir(parents=True)
                (d / "SKILL.md").write_text(f'---\nname: {name}\ndescription: "{desc}"\n---\n# {name}\n', encoding="utf-8")

            res = guard.match_local_skills_and_mcp(
                "Verify TLA+ protocol concurrency and Lean 4 invariants",
                skills_dir=sdir,
                mcp_dir=Path(tmp) / "no_mcp",
            )
            self.assertTrue(res["local_only"])
            self.assertGreaterEqual(len(res["matched_paths"]), 1)
            self.assertLessEqual(len(res["matched_paths"]), 3)
            self.assertTrue(any("formal-verify/SKILL.md" in p for p in res["matched_paths"]))
            self.assertFalse(any("cooking-pasta" in p for p in res["matched_paths"]))

    def test_10_local_skill_matcher_returns_empty_on_irrelevant_task(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp) / "skills"
            d = sdir / "formal-verify"
            d.mkdir(parents=True)
            (d / "SKILL.md").write_text(
                '---\nname: formal-verify\ndescription: "Model-check TLA+ and Lean 4 proofs."\n---\n',
                encoding="utf-8",
            )
            res = guard.match_local_skills_and_mcp(
                "Rename variable foo to bar in helper module",
                skills_dir=sdir,
                mcp_dir=Path(tmp) / "no_mcp",
            )
            self.assertEqual(res["matched_paths"], [])

    def test_11_local_mcp_matcher_matches_schema_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mdir = Path(tmp) / "mcp"
            rdir = mdir / "Roblox_Studio"
            rdir.mkdir(parents=True)
            (rdir / "execute_luau.json").write_text('{"name":"execute_luau"}', encoding="utf-8")
            bdir = mdir / "blender"
            bdir.mkdir(parents=True)
            (bdir / "generate_3d.json").write_text('{"name":"generate_3d"}', encoding="utf-8")

            res = guard.match_local_skills_and_mcp(
                "Run Roblox_Studio execute_luau script",
                skills_dir=Path(tmp) / "no_skills",
                mcp_dir=mdir,
            )
            self.assertEqual(len(res["matched_paths"]), 1)
            self.assertTrue(res["matched_paths"][0].endswith("Roblox_Studio/execute_luau.json"))

    def test_12_real_skills_dir_scan_is_under_50ms(self) -> None:
        if not REAL_SKILLS_DIR.is_dir():
            self.skipTest("Real ~/.agents/skills directory not present")
        # Warm filesystem cache once, then measure cold-ish matching call
        res = guard.match_local_skills_and_mcp(
            "Use formal-verify to model-check TLA+ concurrency and Lean 4 proofs",
            skills_dir=REAL_SKILLS_DIR,
        )
        self.assertGreater(res["scanned_skills"], 20)
        self.assertLess(res["elapsed_ms"], 50.0, msg=f"Elapsed {res['elapsed_ms']}ms exceeded 50ms")
        self.assertTrue(any("formal-verify/SKILL.md" in p for p in res["matched_paths"]))
        self.assertLessEqual(len(res["matched_paths"]), 3)

    def test_13_cli_task_mode_and_plan_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ref = root / "prior.md"
            ref.write_text("Prior art reference content", encoding="utf-8")
            good_plan = root / "good_plan.json"
            good_plan.write_text(
                json.dumps({"task": "Optimize routing algorithm", "prior_art_refs": ["prior.md"]}),
                encoding="utf-8",
            )
            bad_plan = root / "bad_plan.json"
            bad_plan.write_text(
                json.dumps({"task": "Optimize routing algorithm", "prior_art_refs": []}),
                encoding="utf-8",
            )
            self.assertEqual(guard.main([str(good_plan), "--skills-dir", str(root)]), 0)
            self.assertEqual(guard.main([str(bad_plan), "--skills-dir", str(root)]), 1)
            self.assertEqual(guard.main(["--task", "simple local rename", "--skills-dir", str(root)]), 0)

    def test_14_cli_missing_or_invalid_plan_returns_1(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bad_json = root / "broken.json"
            bad_json.write_text("{not json", encoding="utf-8")
            self.assertEqual(guard.main([str(root / "missing.json")]), 1)
            self.assertEqual(guard.main([str(bad_json)]), 1)


if __name__ == "__main__":
    unittest.main()
