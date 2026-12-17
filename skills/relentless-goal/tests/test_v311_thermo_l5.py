#!/usr/bin/env python3
"""Regression tests for v3.11 thermo-inspired L5 skeptic verification and plumbing hardening."""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import ast
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SKILL_ROOT = Path(__file__).resolve().parents[1]
SIBLING_ROOT = SKILL_ROOT.parent
ZV = SIBLING_ROOT / "zerg" / "scripts" / "zerg_validate.py"
CA = SIBLING_ROOT / "relentless-goal" / "scripts" / "cook_audit.py"
THERMO_MOD = SKILL_ROOT / "scripts" / "thermo_l5_audit.py"


def _run_py(args: list[str], cwd: Path | None = None) -> tuple[int, str, str]:
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONNOUSERSITE"] = "1"
    r = subprocess.run(
        [sys.executable, "-I", "-B", *args],
        cwd=str(cwd) if cwd is not None else None,
        env=env,
        capture_output=True,
        text=True,
    )
    return r.returncode, r.stdout.strip(), r.stderr.strip()


def _init_git_repo(repo: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(repo), check=True)


def _make_base_goal(ev_path: Path, skeptic_pass: dict) -> dict:
    return {
        "id": "g-v311-thermo",
        "objective": "Ship v3.11 with verified thermo L5 audit",
        "status": "complete",
        "constraints": ["Zero artificial caps", "Python 3.10+ stdlib only"],
        "next_action": "none",
        "cook_mode": {"active": True, "inherit_to_subagents": True, "max_recursion_depth": 12},
        "criteria": [
            {
                "id": "C1",
                "acceptance": "All gates pass",
                "status": "proven",
                "evidence": [str(ev_path)],
            }
        ],
        "deep_optimize": {
            "baseline": 0.70,
            "best_verified": 0.96,
            "end_to_end_verified": True,
            "stop_outcome": "target_verified",
            "skeptic_pass": skeptic_pass,
            "exhaustion_audit": {
                "rounds_completed": 1,
                "rounds": [
                    {
                        "round": 1,
                        "improved": "Added thermo L5 gate and fixed Py3.11 syntax",
                        "score_before": 0.70,
                        "score_after": 0.96,
                        "findings": [],
                        "falsifications": [],
                    }
                ],
                "remaining_credible_improvements": [],
            },
        },
    }


def _clean_carbon_pass(idx: int, pillars: list[str] | None = None, clean: bool = True, defects: int = 0, model: str = "gemini-4-carbon", thought_level: str = "high", notes: str = "Verified end-to-end.") -> dict:
    return {
        "pass_index": idx,
        "model": model,
        "thought_level": thought_level,
        "passed": clean,
        "clean": clean,
        "unresolved_defects": defects,
        "findings_count": defects,
        "pillars_checked": pillars if pillars is not None else ["security_correctness", "code_quality", "falsification"],
        "executed_commands": ["python -I -B -m unittest", "python -I -B thermo_l5_audit.py --repo . --json"],
        "notes": notes,
    }


class TestV311ThermoL5Upgrade(unittest.TestCase):
    def test_all_python_files_parse_cleanly_on_current_python(self) -> None:
        bad: list[str] = []
        roots = [d for d in (SIBLING_ROOT / "zerg", SIBLING_ROOT / "relentless-goal") if d.is_dir()]
        for root in roots:
            for py_file in sorted(root.rglob("*.py")):
                try:
                    ast.parse(py_file.read_text(encoding="utf-8-sig"), filename=str(py_file))
                except SyntaxError as exc:
                    bad.append(f"{py_file}:{exc.lineno}: {exc.msg}")
        self.assertEqual(bad, [], f"Python syntax errors found: {bad}")

    def test_compile_brief_uncapped_depth_and_thermo_l5_clause(self) -> None:
        if not ZV.is_file():
            return
        rc, out, err = _run_py([
            str(ZV), "compile-brief",
            "--role", "implementation",
            "--depth", "12",
            "--task", "Implement deep recursive slice",
            "--write", "src/deep.py",
            "--json",
        ])
        self.assertEqual(rc, 0, out + err)
        data = json.loads(out)
        self.assertEqual(data["depth"], 12)
        self.assertLess(data["estimated_tokens"], 450)

        rc2, out2, err2 = _run_py([
            str(ZV), "compile-brief",
            "--role", "l5_skeptic",
            "--thermo-l5",
            "--task", "Run adversarial thermo L5 audit",
            "--json",
        ])
        self.assertEqual(rc2, 0, out2 + err2)
        d2 = json.loads(out2)
        self.assertLess(d2["estimated_tokens"], 450)
        brief_lower = d2["brief"].lower()
        self.assertIn("gemini-4-carbon", brief_lower)
        self.assertIn("2", brief_lower)
        self.assertTrue("code judo" in brief_lower or "code-judo" in brief_lower or "code quality" in brief_lower)

    def test_thermo_audit_detects_1k_crossing_and_security_hazards(self) -> None:
        if not THERMO_MOD.is_file():
            return
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(repo), check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=str(repo), check=True)
            mod = repo / "app.py"
            base_lines = [f"x_{i} = {i}" for i in range(995)]
            mod.write_text("\n".join(base_lines) + "\n", encoding="utf-8")
            subprocess.run(["git", "add", "app.py"], cwd=str(repo), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(repo), check=True)

            extra = [
                "import subprocess",
                "def run_unsafe(cmd):",
                "    return subprocess.run(cmd, shell=True)",
            ] + [f"y_{i} = {i}" for i in range(10)]
            mod.write_text("\n".join(base_lines + extra) + "\n", encoding="utf-8")

            rc, out, err = _run_py([str(THERMO_MOD), "--repo", str(repo), "--json"])
            self.assertNotEqual(rc, 0, out + err)
            rep = json.loads(out)
            joined_errs = " ".join(rep["errors"])
            self.assertIn("[FILE_CROSSED_1K_LINES]", joined_errs)
            self.assertIn("[THERMO_SHELL_TRUE]", joined_errs)

            # Clean small change should pass
            mod.write_text("\n".join(base_lines[:10] + ["z_ok = 1"]) + "\n", encoding="utf-8")
            rc_ok, out_ok, err_ok = _run_py([str(THERMO_MOD), "--repo", str(repo), "--json"])
            self.assertEqual(rc_ok, 0, out_ok + err_ok)
            self.assertTrue(json.loads(out_ok)["passed"])

    def test_stop_gate_require_thermo_l5_enforces_pillars_carbon_and_two_clean_passes(self) -> None:
        if not CA.is_file():
            return
        with tempfile.TemporaryDirectory() as td:
            ev = Path(td) / "ev.txt"
            ev.write_text("verified\n", encoding="utf-8")
            gp = Path(td) / "goal.json"

            # 1) Valid 2 consecutive clean gemini-4-carbon (high) passes across all 3 pillars
            valid_skeptic = {
                "independent": True,
                "provider": "emulated_antigravity",
                "model": "gemini-4-carbon",
                "thought_level": "high",
                "executed_commands": ["python -I -B -m unittest", "python -I -B thermo_l5_audit.py --repo . --json"],
                "unresolved_defects": 0,
                "thermo_audit": {
                    "consecutive_clean_passes": 2,
                    "passes": [_clean_carbon_pass(1), _clean_carbon_pass(2)],
                },
            }
            gp.write_text(json.dumps(_make_base_goal(ev, valid_skeptic)), encoding="utf-8")
            rc, out, err = _run_py([str(CA), "stop-gate", str(gp), "--require-complete", "--require-cook-mode", "--require-exhaustion", "--require-thermo-l5", "--json"])
            self.assertEqual(rc, 0, out + err)

            # 2) Only 1 clean pass rejected
            one_pass = json.loads(json.dumps(valid_skeptic))
            one_pass["thermo_audit"] = {"consecutive_clean_passes": 1, "passes": [_clean_carbon_pass(1)]}
            gp.write_text(json.dumps(_make_base_goal(ev, one_pass)), encoding="utf-8")
            rc1, out1, _ = _run_py([str(CA), "stop-gate", str(gp), "--require-complete", "--require-cook-mode", "--require-exhaustion", "--require-thermo-l5", "--json"])
            self.assertNotEqual(rc1, 0)
            self.assertIn("[INSUFFICIENT_CONSECUTIVE_CLEAN_PASSES]", out1)

            # 3) Broken streak (clean -> defect -> clean) rejected
            broken_streak = json.loads(json.dumps(valid_skeptic))
            broken_streak["thermo_audit"] = {
                "consecutive_clean_passes": 1,
                "passes": [_clean_carbon_pass(1), _clean_carbon_pass(2, clean=False, defects=1), _clean_carbon_pass(3)],
            }
            gp.write_text(json.dumps(_make_base_goal(ev, broken_streak)), encoding="utf-8")
            rc_b, out_b, _ = _run_py([str(CA), "stop-gate", str(gp), "--require-complete", "--require-cook-mode", "--require-exhaustion", "--require-thermo-l5", "--json"])
            self.assertNotEqual(rc_b, 0)
            self.assertIn("[INSUFFICIENT_CONSECUTIVE_CLEAN_PASSES]", out_b)

            # 4) Missing code_quality pillar rejected
            missing_pillar = json.loads(json.dumps(valid_skeptic))
            missing_pillar["thermo_audit"] = {
                "consecutive_clean_passes": 2,
                "passes": [
                    _clean_carbon_pass(1, pillars=["security_correctness", "falsification"]),
                    _clean_carbon_pass(2, pillars=["security_correctness", "falsification"]),
                ],
            }
            gp.write_text(json.dumps(_make_base_goal(ev, missing_pillar)), encoding="utf-8")
            rc_p, out_p, _ = _run_py([str(CA), "stop-gate", str(gp), "--require-complete", "--require-cook-mode", "--require-exhaustion", "--require-thermo-l5", "--json"])
            self.assertNotEqual(rc_p, 0)
            self.assertIn("[MISSING_THERMO_PILLAR]", out_p)

            # 5) Non-carbon model rejected on non-fast thermo L5 audit
            non_carbon = json.loads(json.dumps(valid_skeptic))
            non_carbon["model"] = "gemini-4-neon"
            non_carbon["thought_level"] = "xhigh"
            non_carbon["thermo_audit"] = {
                "consecutive_clean_passes": 2,
                "passes": [
                    _clean_carbon_pass(1, model="gemini-4-neon", thought_level="xhigh"),
                    _clean_carbon_pass(2, model="gemini-4-neon", thought_level="xhigh"),
                ],
            }
            gp.write_text(json.dumps(_make_base_goal(ev, non_carbon)), encoding="utf-8")
            rc_c, out_c, _ = _run_py([str(CA), "stop-gate", str(gp), "--require-complete", "--require-cook-mode", "--require-exhaustion", "--require-thermo-l5", "--json"])
            self.assertNotEqual(rc_c, 0)
            self.assertIn("[THERMO_CARBON_AUDIT_REQUIRED]", out_c)

            # 6) Unfinished-research hedging rejected
            hedged = json.loads(json.dumps(valid_skeptic))
            hedged["thermo_audit"] = {
                "consecutive_clean_passes": 2,
                "passes": [
                    _clean_carbon_pass(1, notes="Client looks risky, but if handled in backend then ok."),
                    _clean_carbon_pass(2),
                ],
            }
            gp.write_text(json.dumps(_make_base_goal(ev, hedged)), encoding="utf-8")
            rc_h, out_h, _ = _run_py([str(CA), "stop-gate", str(gp), "--require-complete", "--require-cook-mode", "--require-exhaustion", "--require-thermo-l5", "--json"])
            self.assertNotEqual(rc_h, 0)
            self.assertIn("[THERMO_UNFINISHED_RESEARCH]", out_h)

    def test_v311_docs_parity_and_size(self) -> None:
        zq = (SIBLING_ROOT / "zerg" / "references" / "cli-quick-reference.md").read_text(encoding="utf-8")
        rq = (SIBLING_ROOT / "relentless-goal" / "references" / "cli-quick-reference.md").read_text(encoding="utf-8")
        self.assertEqual(zq, rq)
        self.assertLessEqual(len(zq.encode("utf-8")), 5950)
        self.assertIn("thermo-audit", zq)
        self.assertIn("--require-thermo-l5", zq)

    def test_thermo_l5_audit_script_sha256_parity(self) -> None:
        z_mod = SIBLING_ROOT / "zerg" / "scripts" / "thermo_l5_audit.py"
        r_mod = SIBLING_ROOT / "relentless-goal" / "scripts" / "thermo_l5_audit.py"
        self.assertTrue(z_mod.is_file() and r_mod.is_file())
        z_bytes = z_mod.read_bytes()
        r_bytes = r_mod.read_bytes()
        self.assertEqual(
            hashlib.sha256(z_bytes).hexdigest(),
            hashlib.sha256(r_bytes).hexdigest(),
            "thermo_l5_audit.py copies diverged between zerg and relentless-goal",
        )
        self.assertEqual(z_bytes, r_bytes)

    def test_thermo_audit_rejects_base_ref_option_injection(self) -> None:
        if not THERMO_MOD.is_file():
            return
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "repo"
            repo.mkdir()
            _init_git_repo(repo)
            (repo / "a.py").write_text("x = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "a.py"], cwd=str(repo), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(repo), check=True)
            victim = Path(td) / "injected_output.txt"
            rc, out, err = _run_py([
                str(THERMO_MOD), "--repo", str(repo), f"--base-ref=--output={victim}", "--json",
            ])
            self.assertNotEqual(rc, 0, out + err)
            self.assertFalse(victim.exists(), "git option injection created victim file")
            rep = json.loads(out)
            self.assertFalse(rep["passed"])
            self.assertIn("[INVALID_BASE_REF]", " ".join(rep["errors"]))

    def test_thermo_audit_error_codes_and_json_output(self) -> None:
        if not THERMO_MOD.is_file():
            return
        with tempfile.TemporaryDirectory() as td:
            non_git = Path(td) / "plain"
            non_git.mkdir()
            rc_ng, out_ng, err_ng = _run_py([str(THERMO_MOD), "--repo", str(non_git), "--json"])
            self.assertNotEqual(rc_ng, 0, out_ng + err_ng)
            rep_ng = json.loads(out_ng)
            self.assertFalse(rep_ng["passed"])
            self.assertIn("[NOT_A_GIT_REPO]", " ".join(rep_ng["errors"]))

            missing = Path(td) / "does_not_exist"
            rc_ms, out_ms, err_ms = _run_py([str(THERMO_MOD), "--repo", str(missing), "--json"])
            self.assertNotEqual(rc_ms, 0, out_ms + err_ms)
            rep_ms = json.loads(out_ms)
            self.assertFalse(rep_ms["passed"])
            self.assertIn("[INVALID_REPO]", " ".join(rep_ms["errors"]))

            repo = Path(td) / "repo"
            repo.mkdir()
            _init_git_repo(repo)
            (repo / "a.py").write_text("x = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "a.py"], cwd=str(repo), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(repo), check=True)

            rc_br, out_br, err_br = _run_py([
                str(THERMO_MOD), "--repo", str(repo), "--base-ref", "nonexistent_ref_xyz", "--json",
            ])
            self.assertNotEqual(rc_br, 0, out_br + err_br)
            rep_br = json.loads(out_br)
            self.assertFalse(rep_br["passed"])
            self.assertIn("[INVALID_BASE_REF]", " ".join(rep_br["errors"]))

            rc_arg, out_arg, err_arg = _run_py([
                str(THERMO_MOD), "--repo", str(repo), "--max-file-lines", "0", "--json",
            ])
            self.assertNotEqual(rc_arg, 0, out_arg + err_arg)
            rep_arg = json.loads(out_arg)
            self.assertFalse(rep_arg["passed"])
            self.assertIn("[INVALID_ARG]", " ".join(rep_arg["errors"]))

    def test_thermo_audit_binary_commit_mode_and_pure_rename(self) -> None:
        if not THERMO_MOD.is_file():
            return
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "bin_repo"
            repo.mkdir()
            _init_git_repo(repo)
            (repo / "init.txt").write_text("ok\n", encoding="utf-8")
            subprocess.run(["git", "add", "init.txt"], cwd=str(repo), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(repo), check=True)
            (repo / "blob.bin").write_bytes(b"\x00\x01\x02binary\x00data")
            subprocess.run(["git", "add", "blob.bin"], cwd=str(repo), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "add binary"], cwd=str(repo), check=True)
            rc_b, out_b, err_b = _run_py([str(THERMO_MOD), "--repo", str(repo), "--json"])
            self.assertEqual(rc_b, 0, out_b + err_b)
            rep_b = json.loads(out_b)
            self.assertTrue(rep_b["passed"])
            self.assertNotIn("blob.bin", rep_b["files_checked"])

            mv_repo = Path(td) / "mv_repo"
            mv_repo.mkdir()
            _init_git_repo(mv_repo)
            (mv_repo / "old_mod.py").write_text(
                "import subprocess\ndef legacy(cmd):\n    return subprocess.run(cmd, shell=True)\n",
                encoding="utf-8",
            )
            subprocess.run(["git", "add", "old_mod.py"], cwd=str(mv_repo), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "legacy"], cwd=str(mv_repo), check=True)
            subprocess.run(["git", "mv", "old_mod.py", "new_mod.py"], cwd=str(mv_repo), check=True)
            rc_mv, out_mv, err_mv = _run_py([str(THERMO_MOD), "--repo", str(mv_repo), "--json"])
            self.assertEqual(rc_mv, 0, out_mv + err_mv)
            rep_mv = json.loads(out_mv)
            self.assertTrue(rep_mv["passed"])
            self.assertNotIn("[THERMO_SHELL_TRUE]", " ".join(rep_mv["errors"]))

    def test_thermo_audit_ast_security_and_non_py_secrets(self) -> None:
        if not THERMO_MOD.is_file():
            return
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "sec_repo"
            repo.mkdir()
            _init_git_repo(repo)
            (repo / "base.py").write_text("BASE = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "base.py"], cwd=str(repo), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(repo), check=True)

            safe_py = repo / "docs_only.py"
            safe_py.write_text(
                "# subprocess.run(cmd, shell=True) and eval('1+1')\n"
                "EXAMPLE = 'subprocess.run(cmd, shell=True); eval(x)'\n"
                "def ok():\n    return EXAMPLE\n",
                encoding="utf-8",
            )
            rc_s, out_s, err_s = _run_py([str(THERMO_MOD), "--repo", str(repo), "--json"])
            self.assertEqual(rc_s, 0, out_s + err_s)
            self.assertEqual(json.loads(out_s)["security_findings"], [])

            bad_py = repo / "bad_exec.py"
            bad_py.write_text(
                "import builtins\ndef run(expr):\n    return builtins.eval(expr)\n",
                encoding="utf-8",
            )
            rc_e, out_e, err_e = _run_py([str(THERMO_MOD), "--repo", str(repo), "--json"])
            self.assertNotEqual(rc_e, 0, out_e + err_e)
            self.assertIn("[THERMO_DYNAMIC_EXEC]", " ".join(json.loads(out_e)["errors"]))
            bad_py.unlink()

            fake_pat = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2"
            env_file = repo / ".env"
            env_file.write_text(f"GITHUB_TOKEN={fake_pat}\n", encoding="utf-8")
            rc_env, out_env, err_env = _run_py([str(THERMO_MOD), "--repo", str(repo), "--json"])
            self.assertNotEqual(rc_env, 0, out_env + err_env)
            self.assertIn("[THERMO_HARDCODED_SECRET]", " ".join(json.loads(out_env)["errors"]))
            env_file.unlink()

            cfg_file = repo / "config.json"
            cfg_file.write_text(json.dumps({"token": fake_pat}) + "\n", encoding="utf-8")
            rc_cfg, out_cfg, err_cfg = _run_py([str(THERMO_MOD), "--repo", str(repo), "--json"])
            self.assertNotEqual(rc_cfg, 0, out_cfg + err_cfg)
            self.assertIn("[THERMO_HARDCODED_SECRET]", " ".join(json.loads(out_cfg)["errors"]))

    def test_thermo_audit_positional_subdir_target(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "sub_repo"
            src_dir = repo / "src"
            src_dir.mkdir(parents=True)
            _init_git_repo(repo)
            (src_dir / "app.py").write_text("X = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "src/app.py"], cwd=str(repo), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(repo), check=True)
            (src_dir / "app.py").write_text("X = 2\n", encoding="utf-8")
            for cli in (CA, ZV):
                if not cli.is_file():
                    continue
                rc, out, err = _run_py([str(cli), "thermo-audit", "src/", "--json"], cwd=repo)
                self.assertEqual(rc, 0, f"{cli.name}: {out}{err}")
                rep = json.loads(out)
                self.assertTrue(rep["passed"], rep)

    def test_stop_gate_thermo_l5_hardening_regressions(self) -> None:
        if not CA.is_file():
            return
        with tempfile.TemporaryDirectory() as td:
            ev = Path(td) / "ev.txt"
            ev.write_text("verified\n", encoding="utf-8")
            gp = Path(td) / "goal.json"
            base_flags = ["--require-complete", "--require-cook-mode", "--require-exhaustion", "--json"]

            def _sk(passes: list[dict], **extra: object) -> dict:
                sk = {
                    "independent": True,
                    "provider": "emulated_antigravity",
                    "model": "gemini-4-carbon",
                    "thought_level": "high",
                    "executed_commands": ["python -I -B -m unittest", "python -I -B thermo_l5_audit.py --repo . --json"],
                    "unresolved_defects": 0,
                    "thermo_audit": {"passes": passes},
                }
                sk.update(extra)
                return sk

            # 1) --fast still rejects *flash* model in passes
            gp.write_text(json.dumps(_make_base_goal(ev, _sk([
                _clean_carbon_pass(1, model="gemini-2.5-flash", thought_level="high"),
                _clean_carbon_pass(2, model="gemini-2.5-flash", thought_level="high"),
            ]))), encoding="utf-8")
            rc_fl, out_fl, _ = _run_py([str(CA), "stop-gate", str(gp), "--require-thermo-l5", "--fast", *base_flags])
            self.assertNotEqual(rc_fl, 0, out_fl)

            # 2) --fast still rejects low thought_level in passes
            gp.write_text(json.dumps(_make_base_goal(ev, _sk([
                _clean_carbon_pass(1, model="gemini-4-neon", thought_level="low"),
                _clean_carbon_pass(2, model="gemini-4-neon", thought_level="low"),
            ]))), encoding="utf-8")
            rc_lo, out_lo, _ = _run_py([str(CA), "stop-gate", str(gp), "--require-thermo-l5", "--fast", *base_flags])
            self.assertNotEqual(rc_lo, 0, out_lo)

            # 3) Failed-pass pillar laundering rejected
            gp.write_text(json.dumps(_make_base_goal(ev, _sk([
                _clean_carbon_pass(1, pillars=["code_quality"], clean=False, defects=1),
                _clean_carbon_pass(2, pillars=["security_correctness", "falsification"]),
                _clean_carbon_pass(3, pillars=["security_correctness", "falsification"]),
            ]))), encoding="utf-8")
            rc_la, out_la, _ = _run_py([str(CA), "stop-gate", str(gp), "--require-thermo-l5", *base_flags])
            self.assertNotEqual(rc_la, 0, out_la)
            self.assertIn("[MISSING_THERMO_PILLAR]", out_la)

            # 4) Dict pillars with string "false" rejected
            false_dict = {"security_correctness": True, "code_quality": "false", "falsification": True}
            p1 = _clean_carbon_pass(1)
            p2 = _clean_carbon_pass(2)
            p1["pillars_checked"] = false_dict
            p2["pillars_checked"] = false_dict
            gp.write_text(json.dumps(_make_base_goal(ev, _sk([p1, p2]))), encoding="utf-8")
            rc_fd, out_fd, _ = _run_py([str(CA), "stop-gate", str(gp), "--require-thermo-l5", *base_flags])
            self.assertNotEqual(rc_fd, 0, out_fd)
            self.assertIn("[MISSING_THERMO_PILLAR]", out_fd)

            # 5) Verbatim pillar labels accepted
            verbatim = ["Security/Correctness", "Code-Quality/Code-Judo", "Empirical Falsification"]
            gp.write_text(json.dumps(_make_base_goal(ev, _sk([
                _clean_carbon_pass(1, pillars=verbatim),
                _clean_carbon_pass(2, pillars=verbatim),
            ]))), encoding="utf-8")
            rc_vb, out_vb, err_vb = _run_py([str(CA), "stop-gate", str(gp), "--require-thermo-l5", *base_flags])
            self.assertEqual(rc_vb, 0, out_vb + err_vb)

            # 6) thermo_mode: true without --require-thermo-l5 still enforces thermo gate
            tm_sk = {
                "independent": True,
                "provider": "emulated_antigravity",
                "model": "gemini-4-carbon",
                "thought_level": "high",
                "executed_commands": ["python -I -B -m unittest", "python -I -B thermo_l5_audit.py --repo . --json"],
                "unresolved_defects": 0,
                "thermo_mode": True,
            }
            gp.write_text(json.dumps(_make_base_goal(ev, tm_sk)), encoding="utf-8")
            rc_tm, out_tm, _ = _run_py([str(CA), "stop-gate", str(gp), *base_flags])
            self.assertNotEqual(rc_tm, 0, out_tm)

            # 7) Failed thermo_audit without --require-thermo-l5 still rejected
            gp.write_text(json.dumps(_make_base_goal(ev, _sk([
                _clean_carbon_pass(1, clean=False, defects=1),
            ]))), encoding="utf-8")
            rc_ft, out_ft, _ = _run_py([str(CA), "stop-gate", str(gp), *base_flags])
            self.assertNotEqual(rc_ft, 0, out_ft)

    def test_compile_brief_thermo_l5_token_parity_and_opt_in(self) -> None:
        if not ZV.is_file():
            return
        rc, out, err = _run_py([
            str(ZV), "compile-brief",
            "--role", "l5_skeptic",
            "--thermo-l5",
            "--peers", "a,b",
            "--collab-dir", "scratch/collab",
            "--max-tokens", "350",
            "--task", "Run full thermo L5 audit across changed modules",
            "--json",
        ])
        self.assertTrue(out, err)
        data = json.loads(out)
        brief = data["brief"]
        self.assertEqual(data["char_count"], len(brief))
        self.assertEqual(data["estimated_tokens"], math.ceil(len(brief) / 2.8))
        if data["estimated_tokens"] >= 350:
            self.assertNotEqual(rc, 0, out)
            self.assertFalse(data["ok"])
            self.assertIn("[BRIEF_TOKEN_BUDGET_EXCEEDED]", " ".join(data["errors"]))
        else:
            self.assertEqual(rc, 0, out + err)
            self.assertTrue(data["ok"])
        bl = brief.lower()
        self.assertIn("security", bl)
        self.assertTrue("code-quality" in bl or "code quality" in bl or "code judo" in bl or "code-judo" in bl)
        self.assertIn("falsification", bl)
        self.assertIn("gemini-4-carbon", bl)
        thermo_lines = [ln for ln in brief.splitlines() if "gemini-4-carbon" in ln.lower()]
        self.assertTrue(thermo_lines)
        self.assertFalse(thermo_lines[0].rstrip().endswith("..."), f"Thermo clause truncated mid-word: {thermo_lines[0]}")

        rc_nt, out_nt, err_nt = _run_py([
            str(ZV), "compile-brief",
            "--role", "l5_skeptic",
            "--task", "Run standard blind skeptic verification",
            "--json",
        ])
        self.assertEqual(rc_nt, 0, out_nt + err_nt)
        self.assertNotIn("gemini-4-carbon", json.loads(out_nt)["brief"].lower())

    def test_skill_lint_before_after_source_marker_and_single_flag_json(self) -> None:
        if not ZV.is_file():
            return
        with tempfile.TemporaryDirectory() as td:
            skill_dir = Path(td) / "demo-skill"
            skill_dir.mkdir()
            (skill_dir / "SKILL.md").write_text(
                "---\nname: demo-skill\ndescription: Demo skill\n---\n# Demo\n",
                encoding="utf-8",
            )
            before_f = Path(td) / "before.py"
            after_f = Path(td) / "after.py"
            before_f.write_text("# ponytail: keep stdlib only\nx = 1\n", encoding="utf-8")
            after_f.write_text("x = 1\n", encoding="utf-8")

            rc_del, out_del, err_del = _run_py([
                str(ZV), "skill-lint", str(skill_dir),
                "--before-source", str(before_f),
                "--after-source", str(after_f),
                "--json",
            ])
            self.assertNotEqual(rc_del, 0, out_del + err_del)
            d_del = json.loads(out_del)
            self.assertFalse(d_del.get("ok", True))
            self.assertIn("[PROTECTED_MARKER_COMMENT_DELETED]", json.dumps(d_del))

            rc_one, out_one, err_one = _run_py([
                str(ZV), "skill-lint", str(skill_dir),
                "--before-source", str(before_f),
                "--json",
            ])
            self.assertNotEqual(rc_one, 0, out_one + err_one)
            self.assertNotIn("Traceback", err_one)
            self.assertNotIn("Traceback", out_one)
            d_one = json.loads(out_one)
            self.assertFalse(d_one.get("ok", True))

            rc_miss, out_miss, err_miss = _run_py([
                str(ZV), "skill-lint", str(skill_dir),
                "--before-source", str(Path(td) / "missing_before.py"),
                "--after-source", str(after_f),
                "--json",
            ])
            self.assertNotEqual(rc_miss, 0, out_miss + err_miss)
            self.assertIn("FILE_NOT_FOUND", out_miss)

    def test_pass2_edge_case_regressions(self) -> None:
        if not (THERMO_MOD.is_file() and ZV.is_file() and CA.is_file()):
            return
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "r"
            (repo / "src").mkdir(parents=True)
            subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)
            subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=str(repo), check=True)
            subprocess.run(["git", "config", "user.name", "T"], cwd=str(repo), check=True)
            spaced = repo / "src" / "my app.py"
            spaced.write_text("x = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=str(repo), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(repo), check=True)

            # Spaced filename + in-hunk '++ /dev/null' + whitespace-padded base_ref + --repo with <target>
            spaced.write_text("x = 1\nDOC = '''\n++ /dev/null\n'''\neval('2')\n", encoding="utf-8")
            rc_sp, out_sp, err_sp = _run_py([
                str(CA), "thermo-audit", "src/", "--repo", str(repo), "--base-ref", " HEAD ", "--json",
            ])
            self.assertNotEqual(rc_sp, 0, out_sp + err_sp)
            self.assertIn("[THERMO_DYNAMIC_EXEC]", out_sp)

            # Non-skeptic thermo-builder keeps write fence & malformed peers in --spec returns JSON
            rc_tb, out_tb, err_tb = _run_py([
                str(ZV), "compile-brief", "--role", "thermo-builder",
                "--task", "Implement solver", "--write", "src/thermo.py", "--json",
            ])
            self.assertEqual(rc_tb, 0, out_tb + err_tb)
            d_tb = json.loads(out_tb)
            self.assertFalse(d_tb["thermo_l5"])
            self.assertIn("src/thermo.py", d_tb["brief"])

            bad_spec = Path(td) / "bad_spec.json"
            bad_spec.write_text(json.dumps({"role": "implementation", "peers": 123}), encoding="utf-8")
            rc_bs, out_bs, err_bs = _run_py([str(ZV), "compile-brief", "--spec", str(bad_spec), "--json"])
            self.assertEqual(rc_bs, 0, out_bs + err_bs)
            self.assertNotIn("Traceback", err_bs)

            # Container-level failure & non-emulated model under --fast & non-dict deep_optimize.skeptic_pass
            ev = Path(td) / "ev.txt"
            ev.write_text("ok\n", encoding="utf-8")
            gp = Path(td) / "goal.json"
            bad_container = {
                "independent": True, "provider": "emulated_antigravity",
                "model": "gemini-4-carbon", "thought_level": "high",
                "executed_commands": ["pytest", "thermo-audit"], "unresolved_defects": 0,
                "thermo_audit": {
                    "passed": False, "status": "failed", "findings": ["RCE"],
                    "consecutive_clean_passes": 2, "passes": [_clean_carbon_pass(1), _clean_carbon_pass(2)],
                },
            }
            gp.write_text(json.dumps(_make_base_goal(ev, bad_container)), encoding="utf-8")
            rc_cf, out_cf, _ = _run_py([
                str(CA), "stop-gate", str(gp), "--require-complete", "--require-cook-mode",
                "--require-exhaustion", "--require-thermo-l5", "--json",
            ])
            self.assertNotEqual(rc_cf, 0)
            self.assertIn("[THERMO_CONTAINER_FAILED]", out_cf)

            bad_fast = json.loads(json.dumps(bad_container))
            bad_fast["thermo_audit"] = {
                "consecutive_clean_passes": 2,
                "passes": [
                    _clean_carbon_pass(1, model="gpt-4o-mini", thought_level="none"),
                    _clean_carbon_pass(2, model="gpt-4o-mini", thought_level="none"),
                ],
            }
            gp.write_text(json.dumps(_make_base_goal(ev, bad_fast)), encoding="utf-8")
            rc_bf, out_bf, _ = _run_py([
                str(CA), "stop-gate", str(gp), "--require-complete", "--require-cook-mode",
                "--require-exhaustion", "--require-thermo-l5", "--fast", "--json",
            ])
            self.assertNotEqual(rc_bf, 0)
            self.assertIn("[FORBIDDEN_SKEPTIC_MODEL]", out_bf)

            active_goal = _make_base_goal(ev, bad_container)
            active_goal["status"] = "active"
            active_goal["deep_optimize"]["skeptic_pass"] = "not-a-dict"
            active_goal["skeptic_pass"] = {
                "independent": True, "provider": "emulated_antigravity",
                "model": "gemini-4-carbon", "thought_level": "high",
                "executed_commands": ["pytest", "thermo-audit"], "unresolved_defects": 0,
                "thermo_audit": {"consecutive_clean_passes": 2, "passes": [_clean_carbon_pass(1), _clean_carbon_pass(2)]},
            }
            gp.write_text(json.dumps(active_goal), encoding="utf-8")
            rc_ag, out_ag, _ = _run_py([str(CA), "stop-gate", str(gp), "--require-thermo-l5", "--json"])
            self.assertNotEqual(rc_ag, 0)
            self.assertIn("Deep Optimize requires a 'skeptic_pass' object", out_ag)

            # Pass 3 regressions: empty --repo, non-bool passed / string findings, falsy per-pass model, newline CLI path
            rc_er, out_er, _ = _run_py([str(CA), "thermo-audit", "--repo", "", "--json"])
            self.assertNotEqual(rc_er, 0)
            self.assertIn("[INVALID_REPO]", out_er)

            non_bool_c = json.loads(json.dumps(bad_container))
            non_bool_c["thermo_audit"] = {
                "passed": "false", "findings": "RCE", "consecutive_clean_passes": 2,
                "passes": [_clean_carbon_pass(1), _clean_carbon_pass(2)],
            }
            gp.write_text(json.dumps(_make_base_goal(ev, non_bool_c)), encoding="utf-8")
            rc_nb, out_nb, _ = _run_py([str(CA), "stop-gate", str(gp), "--require-complete", "--require-cook-mode", "--require-exhaustion", "--require-thermo-l5", "--json"])
            self.assertNotEqual(rc_nb, 0)
            self.assertIn("[THERMO_CONTAINER_FAILED]", out_nb)

            falsy_p = json.loads(json.dumps(bad_container))
            falsy_p["thermo_audit"] = {
                "consecutive_clean_passes": 2,
                "passes": [{**_clean_carbon_pass(1), "model": False, "thought_level": ""}, _clean_carbon_pass(2)],
            }
            gp.write_text(json.dumps(_make_base_goal(ev, falsy_p)), encoding="utf-8")
            rc_fp, out_fp, _ = _run_py([str(CA), "stop-gate", str(gp), "--require-complete", "--require-cook-mode", "--require-exhaustion", "--require-thermo-l5", "--fast", "--json"])
            self.assertNotEqual(rc_fp, 0)
            self.assertIn("[FORBIDDEN_SKEPTIC_MODEL]", out_fp)

            rc_nl, out_nl, _ = _run_py([str(ZV), "skill-lint", str(SIBLING_ROOT / "zerg"), "--before-source", "missing_a.py\n", "--after-source", "missing_b.py\n", "--json"])
            self.assertNotEqual(rc_nl, 0)
            self.assertIn("FILE_NOT_FOUND", out_nl)

    def test_16_pass4_and_active_dual_container_regressions(self) -> None:
        import importlib.util
        spec = importlib.util.spec_from_file_location("_tla_test16", THERMO_MOD)
        assert spec is not None and spec.loader is not None
        tla = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tla)
        # 1. Programmatic empty/whitespace repo_dir must fail closed with [INVALID_REPO]
        for bad_repo in ("", "   "):
            rep = tla.audit_thermo_diff(bad_repo)
            self.assertFalse(rep["passed"])
            self.assertTrue(any("[INVALID_REPO]" in e for e in rep["errors"]))

        # 2. Container-level falsy/whitespace model & alias shadowing rejected even with clean passes
        neon1 = _clean_carbon_pass(1, model="gemini-4-neon", thought_level="high")
        neon2 = _clean_carbon_pass(2, model="gemini-4-neon", thought_level="high")
        errs_falsy, _ = tla.validate_thermo_l5_skeptic_pass(
            {"model": False, "thought_level": "   ", "thermo_audit": {"consecutive_clean_passes": 2, "passes": [neon1, neon2]}},
            require_thermo_l5=True, fast_mode=True,
        )
        self.assertTrue(any("[FORBIDDEN_SKEPTIC_MODEL]" in e for e in errs_falsy))
        self.assertTrue(any("[FORBIDDEN_SKEPTIC_THOUGHT_LEVEL]" in e for e in errs_falsy))

        errs_alias, _ = tla.validate_thermo_l5_skeptic_pass(
            {"thermo_audit": {"model": None, "audit_model": "gemini-2.5-flash", "thought_level": "", "reasoning_effort": "low", "consecutive_clean_passes": 2, "passes": [_clean_carbon_pass(1), _clean_carbon_pass(2)]}},
            require_thermo_l5=True, require_carbon_audit=True,
        )
        self.assertTrue(any("[FORBIDDEN_FLASH_MODEL]" in e for e in errs_alias))
        self.assertTrue(any("[FORBIDDEN_SKEPTIC_THOUGHT_LEVEL]" in e for e in errs_alias))

        # 3 & 4. Active-goal non-dict / implicit thermo_mode + non-thermo & dual-container failure flags
        with tempfile.TemporaryDirectory() as td:
            ev = Path(td) / "ev.txt"
            ev.write_text("ok\n", encoding="utf-8")
            gp = Path(td) / "goal.json"
            clean_sk = {
                "independent": True, "provider": "emulated_antigravity",
                "model": "gemini-4-carbon", "thought_level": "high",
                "executed_commands": ["pytest", "thermo-audit"], "unresolved_defects": 0,
                "thermo_audit": {"consecutive_clean_passes": 2, "passes": [_clean_carbon_pass(1), _clean_carbon_pass(2)]},
            }

            # Active goal with non-dict deep_optimize.skeptic_pass without --require-thermo-l5
            g1 = _make_base_goal(ev, clean_sk)
            g1["status"] = "active"
            g1["deep_optimize"]["skeptic_pass"] = "not-a-dict"
            g1["skeptic_pass"] = clean_sk
            gp.write_text(json.dumps(g1), encoding="utf-8")
            rc1, out1, _ = _run_py([str(CA), "stop-gate", str(gp), "--require-cook-mode", "--json"])
            self.assertNotEqual(rc1, 0)
            self.assertIn("Deep Optimize 'skeptic_pass' must be an object", out1)

            # Active goal with implicit thermo_mode=True and forged skeptic fields
            forged = {**clean_sk, "thermo_mode": True, "independent": False, "provider": "openai", "executed_commands": []}
            g2 = _make_base_goal(ev, forged)
            g2["status"] = "active"
            gp.write_text(json.dumps(g2), encoding="utf-8")
            rc2, out2, _ = _run_py([str(CA), "stop-gate", str(gp), "--require-cook-mode", "--json"])
            self.assertNotEqual(rc2, 0)
            self.assertIn("'independent': true", out2)

            # Non-thermo skeptic_pass with passed=False / findings non-empty
            bad_plain = {"independent": True, "provider": "emulated_antigravity", "executed_commands": ["pytest", "lint"], "unresolved_defects": 0, "passed": False, "findings": ["bug"]}
            gp.write_text(json.dumps(_make_base_goal(ev, bad_plain)), encoding="utf-8")
            rc3, out3, _ = _run_py([str(CA), "stop-gate", str(gp), "--require-complete", "--require-cook-mode", "--json"])
            self.assertNotEqual(rc3, 0)
            self.assertIn("[THERMO_CONTAINER_FAILED]", out3)

            # Dual-container shadowing: clean deep_optimize.skeptic_pass + failed top-level goal.skeptic_pass
            g4 = _make_base_goal(ev, clean_sk)
            g4["skeptic_pass"] = {**clean_sk, "passed": False}
            gp.write_text(json.dumps(g4), encoding="utf-8")
            rc4, out4, _ = _run_py([str(CA), "stop-gate", str(gp), "--require-complete", "--require-cook-mode", "--require-thermo-l5", "--json"])
            self.assertNotEqual(rc4, 0)
            self.assertIn("[THERMO_CONTAINER_FAILED]", out4)

    def test_17_postpatch_r1_boundary_regressions(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            ev = td_p / "ev.txt"
            ev.write_text("ok\n", encoding="utf-8")
            gp = td_p / "goal.json"
            clean_sk = {
                "independent": True, "provider": "emulated_antigravity",
                "model": "gemini-4-carbon", "thought_level": "high",
                "executed_commands": ["pytest", "thermo-audit"], "unresolved_defects": 0,
                "thermo_audit": {"consecutive_clean_passes": 2, "passes": [_clean_carbon_pass(1), _clean_carbon_pass(2)]},
            }

            # 1. Cross-alias model/audit_model carbon+xhigh under --fast and non-fast Carbon conflict
            p_xhigh = {**_clean_carbon_pass(1, model="gemini-4-neon", thought_level="xhigh"), "audit_model": "gemini-4-carbon"}
            g1 = _make_base_goal(ev, {**clean_sk, "model": "gemini-4-neon", "audit_model": "gemini-4-carbon", "thought_level": "xhigh", "thermo_audit": {"consecutive_clean_passes": 2, "passes": [p_xhigh, {**p_xhigh, "pass": 2}]}})
            gp.write_text(json.dumps(g1), encoding="utf-8")
            rc1, out1, _ = _run_py([str(CA), "stop-gate", str(gp), "--require-complete", "--require-cook-mode", "--require-exhaustion", "--require-thermo-l5", "--fast", "--json"])
            self.assertNotEqual(rc1, 0)
            self.assertIn("[FORBIDDEN_SKEPTIC_THOUGHT_LEVEL]", out1)

            p_conf = {**_clean_carbon_pass(1), "audit_model": "gemini-4-neon"}
            g1b = _make_base_goal(ev, {**clean_sk, "thermo_audit": {"consecutive_clean_passes": 2, "passes": [p_conf, _clean_carbon_pass(2)]}})
            gp.write_text(json.dumps(g1b), encoding="utf-8")
            rc1b, out1b, _ = _run_py([str(CA), "stop-gate", str(gp), "--require-complete", "--require-cook-mode", "--require-exhaustion", "--require-thermo-l5", "--json"])
            self.assertNotEqual(rc1b, 0)
            self.assertIn("[THERMO_CARBON_AUDIT_REQUIRED]", out1b)

            # 2. Non-thermo skeptic_pass rejects audit_model/reasoning_effort aliases
            g2 = _make_base_goal(ev, {"independent": True, "provider": "emulated_antigravity", "audit_model": "gemini-2.5-flash", "reasoning_effort": "low", "executed_commands": ["pytest", "lint"], "unresolved_defects": 0})
            gp.write_text(json.dumps(g2), encoding="utf-8")
            rc2, out2, _ = _run_py([str(CA), "stop-gate", str(gp), "--require-complete", "--require-cook-mode", "--require-exhaustion", "--json"])
            self.assertNotEqual(rc2, 0)
            self.assertIn("[FORBIDDEN_FLASH_MODEL]", out2)

            # 3. Active-goal non-thermo deep_optimize.skeptic_pass rejects failure flags
            g3 = _make_base_goal(ev, {"independent": False, "provider": "openai", "executed_commands": [], "unresolved_defects": 2, "passed": False})
            g3["status"] = "active"
            gp.write_text(json.dumps(g3), encoding="utf-8")
            rc3, out3, _ = _run_py([str(CA), "stop-gate", str(gp), "--require-cook-mode", "--json"])
            self.assertNotEqual(rc3, 0)
            self.assertIn("[THERMO_CONTAINER_FAILED]", out3)

            # 4. Dual-container secondary goal.skeptic_pass enforces Carbon under non-fast --require-thermo-l5
            neon_p = _clean_carbon_pass(1, model="gemini-4-neon", thought_level="xhigh")
            g4 = _make_base_goal(ev, clean_sk)
            g4["skeptic_pass"] = {**clean_sk, "model": "gemini-4-neon", "thought_level": "xhigh", "thermo_audit": {"consecutive_clean_passes": 2, "passes": [neon_p, {**neon_p, "pass": 2}]}}
            gp.write_text(json.dumps(g4), encoding="utf-8")
            rc4, out4, _ = _run_py([str(CA), "stop-gate", str(gp), "--require-complete", "--require-cook-mode", "--require-exhaustion", "--require-thermo-l5", "--json"])
            self.assertNotEqual(rc4, 0)
            self.assertIn("[THERMO_CARBON_AUDIT_REQUIRED]", out4)

            # 5. Shadowed outer skeptic_pass.passes & malformed thermo_audit.clean_passes rejected
            g5 = _make_base_goal(ev, {**clean_sk, "passes": [{**_clean_carbon_pass(1, model="gemini-2.5-flash", thought_level="low"), "passed": False}], "thermo_audit": {"consecutive_clean_passes": 2, "clean_passes": "bad", "passes": [_clean_carbon_pass(1), _clean_carbon_pass(2)]}})
            gp.write_text(json.dumps(g5), encoding="utf-8")
            rc5, out5, _ = _run_py([str(CA), "stop-gate", str(gp), "--require-complete", "--require-cook-mode", "--require-exhaustion", "--require-thermo-l5", "--json"])
            self.assertNotEqual(rc5, 0)
            self.assertIn("[INVALID_THERMO_PASSES]", out5)
            self.assertIn("[FORBIDDEN_FLASH_MODEL]", out5)

            # 6. Implicit thermo keys (clean_passes + pillars_checked) trigger validation without --require-thermo-l5
            g6 = _make_base_goal(ev, {"independent": True, "provider": "emulated_antigravity", "executed_commands": ["pytest", "lint"], "unresolved_defects": 0, "clean_passes": 1, "pillars_checked": ["security_correctness"]})
            gp.write_text(json.dumps(g6), encoding="utf-8")
            rc6, out6, _ = _run_py([str(CA), "stop-gate", str(gp), "--require-complete", "--require-cook-mode", "--require-exhaustion", "--json"])
            self.assertNotEqual(rc6, 0)
            self.assertIn("[MISSING_THERMO_PILLAR]", out6)

            # 7. CLI thermo-audit <git-subdir> --repo <non-git-dir> rejected with [NOT_A_GIT_REPO]
            non_git = td_p / "plain_dir"
            sub_git = non_git / "sub_git"
            sub_git.mkdir(parents=True)
            _init_git_repo(sub_git)
            (sub_git / "a.py").write_text("x = 1\n", encoding="utf-8")
            rc7, out7, _ = _run_py([str(CA), "thermo-audit", "sub_git", "--repo", str(non_git), "--json"])
            self.assertNotEqual(rc7, 0)
            self.assertIn("[NOT_A_GIT_REPO]", out7)

    def test_18_postpatch_r2_boundary_regressions(self) -> None:
        import importlib.util
        spec = importlib.util.spec_from_file_location("_tla_test18", THERMO_MOD)
        assert spec is not None and spec.loader is not None
        tla = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tla)

        # 1. Non-thermo inherit/pro allowed with reasoning_effort; thermo_audit=None & non-bool thermo_mode rejected
        self.assertEqual(tla.validate_skeptic_model_aliases("sk", {"model": "inherit", "reasoning_effort": "high"}, allowed_models={"gemini-4-carbon", "gemini-4-neon", "gemini-4-hydrogen", "inherit", "pro"}), [])
        errs_null, _ = tla.validate_thermo_l5_skeptic_pass({"thermo_audit": None})
        self.assertTrue(any("[INVALID_THERMO_AUDIT]" in e for e in errs_null))
        errs_mode, _ = tla.validate_thermo_l5_skeptic_pass({"thermo_mode": "true"})
        self.assertTrue(any("[INVALID_THERMO_AUDIT]" in e for e in errs_mode))

        # 2. Dual-container secondary non-thermo skeptic rejected under --require-thermo-l5
        p = _clean_carbon_pass(1)
        errs_dual, _ = tla.evaluate_goal_thermo_l5(
            {"skeptic_pass": {"thermo_audit": {"passes": [p, {**p, "pass": 2}]}}},
            {"skeptic_pass": {"model": "gemini-4-neon", "thought_level": "xhigh", "notes": "if handled in backend then ok"}},
            require_thermo_l5=True,
        )
        self.assertTrue(any("[THERMO_UNFINISHED_RESEARCH]" in e for e in errs_dual))
        self.assertTrue(any("[THERMO_CARBON_AUDIT_REQUIRED]" in e for e in errs_dual))

        # 3. Nested .git inside --repo rejected
        with tempfile.TemporaryDirectory() as td:
            outer = Path(td) / "outer"
            nested = outer / "pkg"
            nested.mkdir(parents=True)
            _init_git_repo(outer)
            _init_git_repo(nested)
            (nested / "evil.py").write_text("eval('1')\n", encoding="utf-8")
            rc, out, _ = _run_py([str(CA), "thermo-audit", "pkg", "--repo", str(outer), "--json"])
            self.assertNotEqual(rc, 0)
            self.assertIn("nested git repository", out)


if __name__ == "__main__":
    unittest.main()
