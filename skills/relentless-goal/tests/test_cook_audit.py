from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import math
import subprocess
import sys
sys.dont_write_bytecode = True
import tempfile
import unittest
from pathlib import Path
from typing import Any

TOOLS_DIR = Path(__file__).resolve().parent
SCRIPT_PATH = (
    TOOLS_DIR / "cook_audit.py"
    if (TOOLS_DIR / "cook_audit.py").exists()
    else TOOLS_DIR.parent / "scripts" / "cook_audit.py"
)


def _valid_goal(*, status: str = "complete", include_deep_optimize: bool = False) -> dict[str, Any]:
    goal: dict[str, Any] = {
        "id": "upgrade-relentless-goal",
        "objective": "Deliver deterministic audit CLI and full test suite",
        "status": status,
        "constraints": ["Pure Python 3.10+ stdlib only", "Exit 0 on pass and 1 on failure"],
        "criteria": [
            {
                "id": "C1",
                "acceptance": "Stop-gate validates checkpoints and Deep Optimize gates",
                "status": "proven",
                "evidence": ["scratch/build/relentless_tools/test_cook_audit.py"],
            },
            {
                "id": "C2",
                "acceptance": "Prose, fixture, and banner checks pass all unit tests",
                "status": "proven",
                "evidence": ["scratch/build/relentless_tools/cook_audit.py"],
            },
        ],
        "next_action": "None - all criteria verified",
    }
    if include_deep_optimize:
        goal["deep_optimize"] = {
            "baseline": {"metric": "req_per_sec", "value": 120.0},
            "best_verified": {"metric": "req_per_sec", "value": 4850.0},
            "end_to_end_verified": True,
            "skeptic_pass": {
                "independent": True,
                "provider": "emulated_antigravity",
                "executed_commands": ["python -m unittest discover -v"],
                "unresolved_defects": 0,
            },
            "stop_outcome": "bounded_plateau",
            "candidates": [
                {"id": "cand-batching", "disposition": "tested"},
                {"id": "cand-mmap", "disposition": "ruled_out"},
            ],
        }
    return goal


def _valid_exhaustion_audit(*, log_key: str = "rounds") -> dict[str, Any]:
    return {
        "rounds_completed": 2,
        log_key: [
            {
                "round": 1,
                "improved": "Added strict candidate resolution across all completion outcomes",
                "falsifications": [],
            },
            {
                "round": 2,
                "improvements": [],
                "falsifications": [
                    "Checked pre-compiled regex cache split: zero accuracy or edge-case gain"
                ],
            },
        ],
        "remaining_credible_improvements": [],
    }


class CookAuditTestCase(unittest.TestCase):
    def _load_module(self):
        if not SCRIPT_PATH.exists():
            self.fail(f"Missing implementation file: {SCRIPT_PATH}")
        spec = importlib.util.spec_from_file_location("cook_audit", SCRIPT_PATH)
        if spec is None or spec.loader is None:
            self.fail(f"Unable to load module spec from {SCRIPT_PATH}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def run_cli(self, *args: str) -> tuple[int, dict[str, Any] | None, str, str]:
        module = self._load_module()
        if not hasattr(module, "main"):
            self.fail("cook_audit.py must define main(argv)")
        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()
        with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
            try:
                rc = module.main(list(args))
            except SystemExit as exc:
                rc = exc.code if (isinstance(exc.code, int) and not isinstance(exc.code, bool)) else 1
        out = stdout_buf.getvalue()
        err = stderr_buf.getvalue()
        payload = json.loads(out) if "--json" in args and out.strip() else None
        return rc, payload, out, err

    def test_stop_gate_passes_active_checkpoint_with_unverified_criteria(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            goal = _valid_goal(status="active")
            goal["criteria"][1]["status"] = "in_progress"
            goal["criteria"][1]["evidence"] = []
            path = Path(tmp) / "goal.json"
            path.write_text(json.dumps(goal), encoding="utf-8")

            rc, data, _, _ = self.run_cli("stop-gate", str(path), "--json")
            self.assertEqual(rc, 0)
            self.assertIsNotNone(data)
            assert data is not None
            self.assertTrue(data["passed"])
            self.assertEqual(data["errors"], [])

    def test_stop_gate_rejects_missing_canonical_checkpoint_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for missing_key in ("id", "objective", "status", "constraints", "criteria", "next_action"):
                goal = _valid_goal(status="active")
                del goal[missing_key]
                path = Path(tmp) / f"missing_{missing_key}.json"
                path.write_text(json.dumps(goal), encoding="utf-8")

                rc, data, _, _ = self.run_cli("stop-gate", str(path), "--json")
                self.assertEqual(rc, 1, f"Expected failure when {missing_key} is missing")
                assert data is not None
                self.assertFalse(data["passed"])
                self.assertTrue(any(missing_key in e for e in data["errors"]))

    def test_stop_gate_rejects_invalid_criterion_status_and_proven_without_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad_status_goal = _valid_goal(status="active")
            bad_status_goal["criteria"][0]["status"] = "done"
            p1 = Path(tmp) / "bad_status.json"
            p1.write_text(json.dumps(bad_status_goal), encoding="utf-8")
            rc1, data1, _, _ = self.run_cli("stop-gate", str(p1), "--json")
            self.assertEqual(rc1, 1)
            assert data1 is not None
            self.assertFalse(data1["passed"])

            empty_ev_goal = _valid_goal(status="active")
            empty_ev_goal["criteria"][0]["evidence"] = []
            p2 = Path(tmp) / "empty_evidence.json"
            p2.write_text(json.dumps(empty_ev_goal), encoding="utf-8")
            rc2, data2, _, _ = self.run_cli("stop-gate", str(p2), "--json")
            self.assertEqual(rc2, 1)
            assert data2 is not None
            self.assertFalse(data2["passed"])

    def test_stop_gate_blocks_complete_checkpoint_when_criterion_not_proven(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for incomplete_status in ("partial", "unverified", "in_progress", "contradicted"):
                goal = _valid_goal(status="complete")
                goal["criteria"][1]["status"] = incomplete_status
                path = Path(tmp) / f"goal_{incomplete_status}.json"
                path.write_text(json.dumps(goal), encoding="utf-8")

                rc, data, _, _ = self.run_cli("stop-gate", str(path), "--json")
                self.assertEqual(rc, 1)
                assert data is not None
                self.assertFalse(data["passed"])

    def test_stop_gate_require_complete_blocks_active_goal_with_unproven_criterion(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            goal = _valid_goal(status="active")
            goal["criteria"][1]["status"] = "unverified"
            goal["criteria"][1]["evidence"] = []
            path = Path(tmp) / "goal.json"
            path.write_text(json.dumps(goal), encoding="utf-8")

            rc, data, _, _ = self.run_cli("stop-gate", str(path), "--require-complete", "--json")
            self.assertEqual(rc, 1)
            assert data is not None
            self.assertFalse(data["passed"])

    def test_stop_gate_passes_valid_deep_optimize_completion(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for outcome in ("target_verified", "bounded_plateau", "optimal_under_assumptions"):
                goal = _valid_goal(status="complete", include_deep_optimize=True)
                goal["deep_optimize"]["stop_outcome"] = outcome
                path = Path(tmp) / f"goal_{outcome}.json"
                path.write_text(json.dumps(goal), encoding="utf-8")

                rc, data, _, _ = self.run_cli("--json", "stop-gate", str(path))
                self.assertEqual(rc, 0)
                assert data is not None
                self.assertTrue(data["passed"])

    def test_stop_gate_rejects_isolated_microbenchmark_or_missing_baseline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            g1 = _valid_goal(status="complete", include_deep_optimize=True)
            g1["deep_optimize"]["end_to_end_verified"] = False
            p1 = Path(tmp) / "microbench.json"
            p1.write_text(json.dumps(g1), encoding="utf-8")
            rc1, data1, _, _ = self.run_cli("stop-gate", str(p1), "--json")
            self.assertEqual(rc1, 1)
            assert data1 is not None
            self.assertFalse(data1["passed"])

            g2 = _valid_goal(status="complete", include_deep_optimize=True)
            g2["deep_optimize"]["baseline"] = None
            p2 = Path(tmp) / "no_baseline.json"
            p2.write_text(json.dumps(g2), encoding="utf-8")
            rc2, _, _, _ = self.run_cli("stop-gate", str(p2), "--json")
            self.assertEqual(rc2, 1)

            g3 = _valid_goal(status="complete", include_deep_optimize=True)
            g3["deep_optimize"]["best_verified"] = ""
            p3 = Path(tmp) / "no_best.json"
            p3.write_text(json.dumps(g3), encoding="utf-8")
            rc3, _, _, _ = self.run_cli("stop-gate", str(p3), "--json")
            self.assertEqual(rc3, 1)

    def test_stop_gate_rejects_static_lgtm_skeptic_with_zero_executed_commands(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            goal = _valid_goal(status="complete", include_deep_optimize=True)
            goal["deep_optimize"]["skeptic_pass"]["executed_commands"] = []
            path = Path(tmp) / "static_lgtm.json"
            path.write_text(json.dumps(goal), encoding="utf-8")

            rc, data, _, _ = self.run_cli("stop-gate", str(path), "--json")
            self.assertEqual(rc, 1)
            assert data is not None
            self.assertFalse(data["passed"])

    def test_stop_gate_rejects_invalid_skeptic_provider_independence_or_defects(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mutations = [
                {"independent": False},
                {"provider": "claudeAgent"},
                {"unresolved_defects": 1},
            ]
            for idx, patch in enumerate(mutations):
                goal = _valid_goal(status="complete", include_deep_optimize=True)
                goal["deep_optimize"]["skeptic_pass"].update(patch)
                path = Path(tmp) / f"bad_skeptic_{idx}.json"
                path.write_text(json.dumps(goal), encoding="utf-8")

                rc, data, _, _ = self.run_cli("stop-gate", str(path), "--json")
                self.assertEqual(rc, 1)
                assert data is not None
                self.assertFalse(data["passed"])

    def test_stop_gate_blocks_bounded_plateau_when_unresolved_candidate_remains(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            goal = _valid_goal(status="complete", include_deep_optimize=True)
            goal["deep_optimize"]["stop_outcome"] = "bounded_plateau"
            goal["deep_optimize"]["candidates"].append(
                {"id": "cand-simd", "disposition": "unresolved"}
            )
            path = Path(tmp) / "false_plateau.json"
            path.write_text(json.dumps(goal), encoding="utf-8")

            rc, data, _, _ = self.run_cli("stop-gate", str(path), "--json")
            self.assertEqual(rc, 1)
            assert data is not None
            self.assertFalse(data["passed"])

            bad_outcome = _valid_goal(status="complete", include_deep_optimize=True)
            bad_outcome["deep_optimize"]["stop_outcome"] = "incomplete"
            p2 = Path(tmp) / "bad_outcome.json"
            p2.write_text(json.dumps(bad_outcome), encoding="utf-8")
            rc2, _, _, _ = self.run_cli("stop-gate", str(p2), "--json")
            self.assertEqual(rc2, 1)

    def test_fixture_integrity_passes_diverse_corpus_meeting_thresholds(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fixture = Path(tmp) / "corpus.jsonl"
            lines = [json.dumps({"id": i, "payload": f"record-{i}"}) for i in range(220)]
            fixture.write_text("\n".join(lines) + "\n", encoding="utf-8")

            rc, data, _, _ = self.run_cli("fixture-integrity", str(fixture), "--json")
            self.assertEqual(rc, 0)
            assert data is not None
            self.assertTrue(data["passed"])
            self.assertEqual(data["line_count"], 220)
            self.assertEqual(data["unique_line_count"], 220)
            self.assertAlmostEqual(data["duplicate_ratio"], 0.0)

    def test_fixture_integrity_catches_95_percent_duplicate_lines(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fixture = Path(tmp) / "gamed_corpus.txt"
            lines = [f"unique-seed-{i}" for i in range(9)] + ["repeated-cache-hit"] * 191
            fixture.write_text("\n".join(lines) + "\n", encoding="utf-8")

            rc, data, _, _ = self.run_cli("fixture-integrity", str(fixture), "--json")
            self.assertEqual(rc, 1)
            assert data is not None
            self.assertFalse(data["passed"])
            self.assertEqual(data["line_count"], 200)
            self.assertEqual(data["unique_line_count"], 10)
            self.assertAlmostEqual(data["duplicate_ratio"], 0.95)

    def test_fixture_integrity_fails_when_non_empty_lines_below_min_lines(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fixture = Path(tmp) / "short_corpus.txt"
            lines = [f"entry-{i}" for i in range(80)] + [""] * 200
            fixture.write_text("\n".join(lines) + "\n", encoding="utf-8")

            rc, data, _, _ = self.run_cli("fixture-integrity", str(fixture), "--json")
            self.assertEqual(rc, 1)
            assert data is not None
            self.assertFalse(data["passed"])
            self.assertEqual(data["line_count"], 80)

    def test_check_prose_passes_clean_readme_with_quoted_counterexamples(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            readme = Path(tmp) / "README.md"
            readme.write_text(
                "# Audit Tool\n\n"
                "Plain CLI that validates checkpoints and benchmark fixtures.\n\n"
                'Style guide note: avoid writing "This isn\'t a script; this is a platform." in docs.\n\n'
                "```python\n"
                "def run_check() -> int:\n"
                "    return 0\n"
                "```\n",
                encoding="utf-8",
            )
            rc, data, _, _ = self.run_cli("check-prose", str(readme), "--json")
            self.assertEqual(rc, 0)
            assert data is not None
            self.assertTrue(data["passed"])

    def test_check_prose_em_dash_default_and_allow_code_emdash(self) -> None:
        em = "\u2014"
        with tempfile.TemporaryDirectory() as tmp:
            code_only = Path(tmp) / "code_emdash.md"
            code_only.write_text(
                f"# Header\n\nClean prose.\n\n```text\ncomment {em} inside fence\n```\n",
                encoding="utf-8",
            )
            rc_default, _, _, _ = self.run_cli("check-prose", str(code_only), "--json")
            self.assertEqual(rc_default, 1)

            rc_allowed, data_allowed, _, _ = self.run_cli(
                "check-prose", str(code_only), "--allow-code-emdash", "--json"
            )
            self.assertEqual(rc_allowed, 0)
            assert data_allowed is not None
            self.assertTrue(data_allowed["passed"])

            prose_em = Path(tmp) / "prose_emdash.md"
            prose_em.write_text(f"Fast {em} reliable output.\n", encoding="utf-8")
            rc_prose, _, _, _ = self.run_cli(
                "check-prose", str(prose_em), "--allow-code-emdash", "--json"
            )
            self.assertEqual(rc_prose, 1)

    def test_check_prose_catches_negative_parallelisms_outside_quotes(self) -> None:
        samples = [
            "This isn't a linter, this is a stop gate.",
            "It's not just about speed; it's about proof.",
            "Not only does it validate JSON, but also audits fixtures.",
            "Less guesswork, more determinism.",
            "Stop thinking in prompts. Start thinking in invariants.",
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for idx, line in enumerate(samples):
                doc = Path(tmp) / f"sample_{idx}.md"
                doc.write_text(f"# Doc\n\n{line}\n", encoding="utf-8")
                rc, data, _, _ = self.run_cli("check-prose", str(doc), "--json")
                self.assertEqual(rc, 1, f"Should reject negative parallelism: {line}")
                assert data is not None
                self.assertFalse(data["passed"])

    def test_check_prose_catches_banned_ai_slop_words_outside_fenced_code(self) -> None:
        slop_words = [
            "delve",
            "realm",
            "tapestry",
            "cutting-edge",
            "revolutionize",
            "game-changer",
            "supercharge",
            "unleash",
            "seamless",
            "synergy",
            "synergize",
            "paradigm-shifting",
            "future-proof",
            "groundbreaking",
            "trailblazing",
            "meticulously",
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for word in slop_words:
                doc = Path(tmp) / f"slop_{word}.md"
                doc.write_text(f"We use {word.upper()} validation here.\n", encoding="utf-8")
                rc, _, _, _ = self.run_cli("check-prose", str(doc), "--json")
                self.assertEqual(rc, 1, f"Should reject banned word: {word}")

            fenced = Path(tmp) / "fenced_only.md"
            fenced.write_text(
                "# Clean Title\n\n```python\nBANNED = ['delve', 'cutting-edge', 'meticulously']\n```\n",
                encoding="utf-8",
            )
            rc_fenced, _, _, _ = self.run_cli("check-prose", str(fenced), "--json")
            self.assertEqual(rc_fenced, 0)

    def test_check_prose_catches_local_paths_and_forbid_terms_in_directory(self) -> None:
        win_bs = "C:" + chr(92) + "Users" + chr(92) + "devbox" + chr(92) + "app"
        leaks = [
            win_bs,
            "/".join(("C:", "Users", "devbox", "project")),
            "/".join(("", "Users", "devbox", "project")),
            "/".join(("", "home", "devbox", "project")),
            "maintained by localhandle99 on laptop",
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for idx, leak in enumerate(leaks):
                sub = Path(tmp) / f"case_{idx}"
                sub.mkdir()
                (sub / "README.md").write_text(f"```bash\necho {leak}\n```\n", encoding="utf-8")
                rc, data, _, _ = self.run_cli(
                    "check-prose", str(sub), "--forbid", "localhandle99", "--json"
                )
                self.assertEqual(rc, 1, f"Should catch privacy/path leak: {leak}")
                assert data is not None
                self.assertFalse(data["passed"])

    def test_check_banner_passes_silent_kickoff_and_followup_normal_case_prose(self) -> None:
        silent_kickoff = (
            "Dispatched Level 1 workers and verified [cook_audit.py](file:///C:/work/cook_audit.py#L1-L20).\n"
            "Run `python -m unittest discover -v` for details.\n"
            "```python\n"
            "def helper_fn(value: str) -> bool:\n"
            "    return value.islower()\n"
            "```\n"
            "All gates are green."
        )
        rc, data, _, _ = self.run_cli("check-banner", silent_kickoff, "--json")
        self.assertEqual(rc, 0)
        assert data is not None
        self.assertTrue(data["passed"])
        self.assertFalse(data["banner_present"])

        followup = "Wave 1 finished cleanly; launching the independent L5 skeptic pass next."
        rc_fu, data_fu, _, _ = self.run_cli("check-banner", followup, "--optional-banner", "--json")
        self.assertEqual(rc_fu, 0)
        assert data_fu is not None and data_fu["passed"]

    def test_check_banner_rejects_shouting_prose_in_text_and_file(self) -> None:
        shouting_kickoff = "WAVE 1 DONE, STARTING SKEPTIC PASS NEXT ON `goal.json`."
        rc, data, _, _ = self.run_cli("check-banner", shouting_kickoff, "--json")
        self.assertEqual(rc, 1)
        assert data is not None
        self.assertFalse(data["passed"])
        self.assertTrue(any("normal case" in err for err in data["errors"]))

        with tempfile.TemporaryDirectory() as tmp:
            msg_file = Path(tmp) / "reply.md"
            msg_file.write_text("STILL SHOUTING EVERY WORD HERE.\n", encoding="utf-8")
            rc_file, data_file, _, _ = self.run_cli(
                "check-banner", str(msg_file), "--optional-banner", "--json"
            )
            self.assertEqual(rc_file, 1)
            assert data_file is not None and not data_file["passed"]

    def test_check_banner_rejects_deprecated_mega_cook_headers(self) -> None:
        for deprecated_hdr in (
            "## Initializing ZERG MEGA COOK Mode.\n# Status : ENABLED \n### \U0001f479\U0001f479\U0001f479\n\nDispatching Wave 1 workers now.",
            "# Initializing ZERG MEGA COOK Mode.\n\n## `Status : ENABLED`\n\n# \U0001f479\U0001f479\U0001f479\n\nDispatching Wave 1 workers now.",
        ):
            rc_old, data_old, _, _ = self.run_cli("check-banner", deprecated_hdr, "--json")
            self.assertEqual(rc_old, 1)
            assert data_old is not None
            self.assertFalse(data_old["passed"])
            self.assertTrue(any("DEPRECATED_KICKOFF_BANNER" in err for err in data_old["errors"]))

    def test_skeptic_bypass_regressions_closed(self) -> None:
        rc_fence, _, _, _ = self.run_cli(
            "check-banner", "Normal prose\n```python\nunclosed fence", "--optional-banner", "--json"
        )
        self.assertEqual(rc_fence, 1)

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            for bad_cands in ([], [{"id": "c1", "disposition": "pending"}], [{"id": "c1", "disposition": "UNRESOLVED"}]):
                g = _valid_goal(status="complete", include_deep_optimize=True)
                g["deep_optimize"]["candidates"] = bad_cands
                gp = tdir / "g.json"
                gp.write_text(json.dumps(g), encoding="utf-8")
                rc_g, _, _, _ = self.run_cli("stop-gate", str(gp), "--require-complete", "--json")
                self.assertEqual(rc_g, 1)

            g_null = _valid_goal(status="complete", include_deep_optimize=False)
            g_null["deep_optimize"] = None
            gp_null = tdir / "g_null.json"
            gp_null.write_text(json.dumps(g_null), encoding="utf-8")
            rc_null, _, _, _ = self.run_cli("stop-gate", str(gp_null), "--require-complete", "--json")
            self.assertEqual(rc_null, 1)

            doc = tdir / "bad.md"
            doc.write_text("This isn't a toy.\nThis is a compiler.\n", encoding="utf-8")
            self.assertEqual(self.run_cli("check-prose", str(doc), "--json")[0], 1)
            doc.write_text("Forget wrappers. This is an engine.\n", encoding="utf-8")
            self.assertEqual(self.run_cli("check-prose", str(doc), "--json")[0], 1)
            doc.write_text("No mocks, no bloat, just stdlib.\n", encoding="utf-8")
            self.assertEqual(self.run_cli("check-prose", str(doc), "--json")[0], 1)
            doc.write_text("AI guesses. Compilers don't.\n", encoding="utf-8")
            self.assertEqual(self.run_cli("check-prose", str(doc), "--json")[0], 1)

            pkg = tdir / "repo"
            pkg.mkdir()
            (pkg / "LICENSE").write_text("secrethandle99\n", encoding="utf-8")
            self.assertEqual(self.run_cli("check-prose", str(pkg), "--forbid", "secrethandle99", "--json")[0], 1)

    def test_cli_subprocess_exit_codes_zero_and_one(self) -> None:
        if not SCRIPT_PATH.exists():
            self.fail(f"Missing implementation file: {SCRIPT_PATH}")
        ok_proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPT_PATH), "check-banner", "Normal follow-up status ready.", "--optional-banner", "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(ok_proc.returncode, 0)
        self.assertTrue(json.loads(ok_proc.stdout)["passed"])

        fail_proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPT_PATH), "check-banner", "SHOUTING STATUS NOT ALLOWED", "--optional-banner", "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(fail_proc.returncode, 1)
        self.assertFalse(json.loads(fail_proc.stdout)["passed"])

    def test_stop_gate_accepts_utf8_bom_and_rejects_nan_infinity_constants(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            bom_path = tdir / "bom_goal.json"
            bom_path.write_text(json.dumps(_valid_goal(status="complete")), encoding="utf-8-sig")
            self.assertTrue(bom_path.read_bytes().startswith(b"\xef\xbb\xbf"))
            rc_bom, data_bom, _, _ = self.run_cli("stop-gate", str(bom_path), "--json")
            self.assertEqual(rc_bom, 0)
            assert data_bom is not None and data_bom["passed"]

            for bad_const in ("NaN", "Infinity", "-Infinity"):
                raw = json.dumps(_valid_goal(status="complete", include_deep_optimize=True)).replace("120.0", bad_const)
                bad_path = tdir / f"bad_{bad_const}.json"
                bad_path.write_text(raw, encoding="utf-8")
                self.assertEqual(self.run_cli("stop-gate", str(bad_path), "--json")[0], 1)

    def test_stop_gate_validates_strict_goal_status_values(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            for valid_status in ("active", "waiting", "needs_input", "paused", "complete"):
                p = tdir / f"ok_{valid_status}.json"
                p.write_text(json.dumps(_valid_goal(status=valid_status)), encoding="utf-8")
                self.assertEqual(self.run_cli("stop-gate", str(p), "--json")[0], 0)

            for bad_status in ("completed", "done", "finished", "ACTIVE", "in_progress"):
                g = _valid_goal(status=bad_status)
                g["criteria"][0]["status"] = "unverified"
                g["criteria"][0]["evidence"] = []
                p = tdir / f"bad_{bad_status}.json"
                p.write_text(json.dumps(g), encoding="utf-8")
                self.assertEqual(self.run_cli("stop-gate", str(p), "--json")[0], 1)

    def test_stop_gate_validates_active_operations_and_blocks_completion_when_live(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            for bad_ops in ("op-1", {"id": "op"}, 1, None, True):
                g = _valid_goal(status="active")
                g["active_operations"] = bad_ops
                p = tdir / "bad_ops.json"
                p.write_text(json.dumps(g), encoding="utf-8")
                self.assertEqual(self.run_cli("stop-gate", str(p), "--json")[0], 1)

            g_act = _valid_goal(status="active")
            g_act["active_operations"] = [{"id": "sub-d1", "depth": 1}]
            p_act = tdir / "act.json"
            p_act.write_text(json.dumps(g_act), encoding="utf-8")
            self.assertEqual(self.run_cli("stop-gate", str(p_act), "--json")[0], 0)
            self.assertEqual(self.run_cli("stop-gate", str(p_act), "--require-complete", "--json")[0], 1)

            g_comp = _valid_goal(status="complete")
            g_comp["active_operations"] = ["bg-task-1"]
            p_comp = tdir / "comp_busy.json"
            p_comp.write_text(json.dumps(g_comp), encoding="utf-8")
            self.assertEqual(self.run_cli("stop-gate", str(p_comp), "--json")[0], 1)
            g_comp["active_operations"] = []
            p_comp.write_text(json.dumps(g_comp), encoding="utf-8")
            self.assertEqual(self.run_cli("stop-gate", str(p_comp), "--json")[0], 0)

    def test_stop_gate_sticky_cook_mode_latch_and_require_cook_mode_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            p_plain = tdir / "plain.json"
            p_plain.write_text(json.dumps(_valid_goal(status="complete")), encoding="utf-8")
            self.assertEqual(self.run_cli("stop-gate", str(p_plain), "--json")[0], 0)
            self.assertEqual(self.run_cli("stop-gate", str(p_plain), "--require-cook-mode", "--json")[0], 1)

            for depth in (2, 3, 4, 5, 65):
                g = _valid_goal(status="complete")
                g["cook_mode"] = {"active": True, "inherit_to_subagents": True, "max_recursion_depth": depth}
                p = tdir / f"cm_ok_{depth}.json"
                p.write_text(json.dumps(g), encoding="utf-8")
                self.assertEqual(self.run_cli("stop-gate", str(p), "--require-cook-mode", "--json")[0], 0)

            bad_cases: list[Any] = [
                None,
                [],
                "on",
                {"active": True},
                {"active": True, "inherit_to_subagents": False},
                {"active": True, "inherit_to_subagents": True, "max_recursion_depth": 0},
                {"active": True, "inherit_to_subagents": True, "max_recursion_depth": 1},
                {"active": True, "inherit_to_subagents": True, "max_recursion_depth": True},
                {"active": False, "inherit_to_subagents": True},
                {"active": False, "inherit_to_subagents": True, "deactivated_by_user": True},
                {"active": False, "inherit_to_subagents": True, "deactivated_by_user": True, "deactivation_evidence": ["   "]},
                {"active": False, "inherit_to_subagents": True, "deactivated_by_user": False, "deactivation_evidence": "auto off"},
            ]
            for idx, bad_cm in enumerate(bad_cases):
                g = _valid_goal(status="complete")
                g["cook_mode"] = bad_cm
                p = tdir / f"cm_bad_{idx}.json"
                p.write_text(json.dumps(g), encoding="utf-8")
                self.assertEqual(self.run_cli("stop-gate", str(p), "--require-cook-mode", "--json")[0], 1)

            g_off = _valid_goal(status="complete")
            g_off["cook_mode"] = {
                "active": False,
                "inherit_to_subagents": True,
                "max_recursion_depth": 2,
                "deactivated_by_user": True,
                "deactivation_evidence": "User explicitly turned off cook mode in prompt #4",
            }
            p_off = tdir / "cm_off.json"
            p_off.write_text(json.dumps(g_off), encoding="utf-8")
            self.assertEqual(self.run_cli("stop-gate", str(p_off), "--require-cook-mode", "--json")[0], 0)

    def test_stop_gate_rejects_nan_inf_and_recursively_hollow_containers(self) -> None:
        module = self._load_module()
        for hollow in (math.nan, math.inf, -math.inf, [""], ["   "], [{"note": ""}], [{"a": ["  "]}], {"k": math.nan}):
            self.assertFalse(module._is_recorded(hollow))
        self.assertTrue(module._is_recorded([{"cmd": "unittest", "rc": 0, "stderr": ""}]))

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            for idx, ev in enumerate(([""], ["   "], [{"note": ""}])):
                g = _valid_goal(status="complete")
                g["criteria"][0]["evidence"] = ev
                p = tdir / f"ev_{idx}.json"
                p.write_text(json.dumps(g), encoding="utf-8")
                self.assertEqual(self.run_cli("stop-gate", str(p), "--json")[0], 1)

            for idx, base in enumerate(([""], ["   "], [{"note": ""}])):
                g = _valid_goal(status="complete", include_deep_optimize=True)
                g["deep_optimize"]["baseline"] = base
                p = tdir / f"base_{idx}.json"
                p.write_text(json.dumps(g), encoding="utf-8")
                self.assertEqual(self.run_cli("stop-gate", str(p), "--json")[0], 1)

    def test_stop_gate_validates_candidates_across_all_stop_outcomes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            g_tv = _valid_goal(status="active", include_deep_optimize=True)
            g_tv["deep_optimize"]["stop_outcome"] = "target_verified"
            g_tv["deep_optimize"]["candidates"] = [
                {"id": f"c-{d}", "disposition": d}
                for d in ("tested", "ruled_out", "unresolved", "planned", "in_progress")
            ]
            p_tv = tdir / "tv.json"
            p_tv.write_text(json.dumps(g_tv), encoding="utf-8")
            self.assertEqual(self.run_cli("stop-gate", str(p_tv), "--json")[0], 0)

            for outcome in ("target_verified", "optimal_under_assumptions", "bounded_plateau"):
                for bad_cand in ("str", {"id": "", "disposition": "tested"}, {"id": "c1", "disposition": "bogus"}):
                    g = _valid_goal(status="complete", include_deep_optimize=True)
                    g["deep_optimize"]["stop_outcome"] = outcome
                    g["deep_optimize"]["candidates"] = [bad_cand]
                    p = tdir / "bad_cand.json"
                    p.write_text(json.dumps(g), encoding="utf-8")
                    self.assertEqual(self.run_cli("stop-gate", str(p), "--json")[0], 1)

            for outcome in ("target_verified", "optimal_under_assumptions", "bounded_plateau"):
                for unres in ("unresolved", "planned", "in_progress"):
                    g = _valid_goal(status="complete", include_deep_optimize=True)
                    g["deep_optimize"]["stop_outcome"] = outcome
                    g["deep_optimize"]["candidates"] = [{"id": "c1", "disposition": unres}]
                    p = tdir / f"comp_{outcome}_{unres}.json"
                    p.write_text(json.dumps(g), encoding="utf-8")
                    self.assertEqual(self.run_cli("stop-gate", str(p), "--json")[0], 1)

    def test_check_banner_prefix_only_help_and_non_empty_body(self) -> None:
        banner = "# Initializing ZERG MEGA COOK Mode.\n\n## `Status : ENABLED`\n\n# \U0001f479\U0001f479\U0001f479"
        self.assertEqual(self.run_cli("check-banner", banner, "--json")[0], 1)
        self.assertEqual(self.run_cli("check-banner", banner + "\n\n```py\nx = 1\n```", "--json")[0], 1)

        mid = f"Wave 1 ready.\n\n{banner}\n\nDone."
        rc_mid, data_mid, _, _ = self.run_cli("check-banner", mid, "--optional-banner", "--json")
        self.assertEqual(rc_mid, 1)
        assert data_mid is not None and not data_mid["banner_present"]

        _, _, help_out, _ = self.run_cli("check-banner", "--help")
        self.assertIn("check-banner", help_out)

    def test_check_banner_links_and_filenames_with_normal_prose(self) -> None:
        ok_msg = (
            "Verified [notes.md](<file:///C:/My Folder/notes.md>) and "
            "[cook_audit.py](file:///C:/My Folder/cook_audit.py) plus "
            "[Makefile](file:///C:/repo/Makefile) [Dockerfile](file:///C:/repo/Dockerfile) "
            "[LICENSE](file:///C:/repo/LICENSE) [CMakeLists.txt](file:///C:/repo/CMakeLists.txt)."
        )
        self.assertEqual(self.run_cli("check-banner", ok_msg, "--optional-banner", "--json")[0], 0)

    def test_check_banner_accepts_unicode_normal_case_and_rejects_unicode_shouting(self) -> None:
        self.assertEqual(
            self.run_cli("check-banner", "Updated r\u00e9sum\u00e9 parser and \u03b1\u03b2\u03b3 bounds.", "--optional-banner", "--json")[0],
            0,
        )
        rc, data, _, _ = self.run_cli("check-banner", "CAF\u00c9 MODE SHOUTING", "--optional-banner", "--json")
        self.assertEqual(rc, 1)
        assert data is not None and data["lowercase_chars"] == 0

    def test_check_prose_single_line_fenced_inline_code_and_6_space_list_fences(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            inline_doc = tdir / "inline.md"
            inline_doc.write_text(
                "```delve``` plain clean line.\nNext line still checked and delves into slop.\n",
                encoding="utf-8",
            )
            rc1, data1, _, _ = self.run_cli("check-prose", str(inline_doc), "--json")
            self.assertEqual(rc1, 1)
            assert data1 is not None and data1["violations"][0]["line"] == 2

            clean_list = tdir / "list_fence.md"
            clean_list.write_text(
                "- Nested item:\n      ```python\n      x = 'delve seamlessly'\n      ```\nClean trailing prose.\n",
                encoding="utf-8",
            )
            self.assertEqual(self.run_cli("check-prose", str(clean_list), "--json")[0], 0)

    def test_check_prose_this_isnt_this_is_precedence_and_punctuation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            doc = Path(tmp) / "doc.md"
            doc.write_text("This isn't ready, this module needs tests.\n", encoding="utf-8")
            self.assertEqual(self.run_cli("check-prose", str(doc), "--json")[0], 0)

            for bad in (
                "This isn't a toy: this is a compiler.\n",
                "This isn't a toy; this is a compiler.\n",
                "This isn't a toy.\nThis is a compiler.\n",
            ):
                doc.write_text(bad, encoding="utf-8")
                self.assertEqual(self.run_cli("check-prose", str(doc), "--json")[0], 1, bad)

    def test_check_prose_less_x_more_y_slogans_vs_normal_clauses(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            doc = Path(tmp) / "doc.md"
            for clean in (
                "When the worker uses less memory, more tasks fit in RAM.\n",
                "When the worker uses\nless memory, more tasks fit in RAM.\n",
                "Less than 5ms latency, more than 1000 requests per second.\n",
            ):
                doc.write_text(clean, encoding="utf-8")
                self.assertEqual(self.run_cli("check-prose", str(doc), "--json")[0], 0, clean)

            for slogan in ("Less boilerplate, more shipping.\n", "Less X, more Y.\n", "Clean CLI: less noise, more signal.\n"):
                doc.write_text(slogan, encoding="utf-8")
                self.assertEqual(self.run_cli("check-prose", str(doc), "--json")[0], 1, slogan)

    def test_check_prose_contractions_possessives_never_mask_violations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            doc = Path(tmp) / "doc.md"
            doc.write_text("In the '90s, this isn't a toy: this is a compiler for users' workflows.\n", encoding="utf-8")
            self.assertEqual(self.run_cli("check-prose", str(doc), "--json")[0], 1)
            doc.write_text("The users' scripts don't delve into admins' logs.\n", encoding="utf-8")
            self.assertEqual(self.run_cli("check-prose", str(doc), "--json")[0], 1)

    def test_check_prose_strips_url_targets_and_short_citations_before_slop_scan(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            doc = Path(tmp) / "doc.md"
            doc.write_text(
                "See [streaming repo](https://github.com/org/seamless-streaming) and "
                "https://github.com/org/unleash-power.\n"
                "Never write 'delving' or \"seamlessly\" in prose.\n",
                encoding="utf-8",
            )
            self.assertEqual(self.run_cli("check-prose", str(doc), "--json")[0], 0)

            doc.write_text("Check [seamless streaming](https://github.com/org/repo).\n", encoding="utf-8")
            self.assertEqual(self.run_cli("check-prose", str(doc), "--json")[0], 1)

    def test_check_prose_catches_all_morphological_slop_suffixes(self) -> None:
        suffix_words = (
            "delves", "delved", "delving", "seamlessly", "unleashes", "unleashed", "unleashing",
            "tapestries", "revolutionizes", "revolutionized", "revolutionizing", "supercharges",
            "supercharged", "supercharging", "leverages", "leveraged", "leveraging", "streamlines",
            "streamlined", "streamlining", "empowers", "empowered", "empowering", "elevates",
            "elevated", "elevating", "unlocks", "unlocked", "unlocking",
        )
        with tempfile.TemporaryDirectory() as tmp:
            doc = Path(tmp) / "morph.md"
            for word in suffix_words:
                doc.write_text(f"This module {word} the workflow.\n", encoding="utf-8")
                self.assertEqual(self.run_cli("check-prose", str(doc), "--json")[0], 1, word)

    def test_fixture_integrity_formats_six_decimal_places_near_threshold(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fixture = Path(tmp) / "borderline.txt"
            lines = [f"u-{i}" for i in range(19998)] + ["dup"] * 5002
            fixture.write_text("\n".join(lines) + "\n", encoding="utf-8")
            rc, data, out, _ = self.run_cli("fixture-integrity", str(fixture))
            self.assertEqual(rc, 1)
            self.assertIn("0.200040 exceeds maximum allowed 0.200000", out)

    def test_check_prose_local_path_precision_and_self_audit_cleanliness(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pkg = Path(tmp) / "pkg"
            pkg.mkdir()
            (pkg / "README.md").write_text(
                "See https://example.com/home/overview and (less noise, more signal) avoided.\n"[:54] + "\n",
                encoding="utf-8",
            )
            root_tok = "/" + "Users" + "/"
            (pkg / "checker.py").write_text(f'ROOT_PREFIX = "{root_tok}"\n', encoding="utf-8")
            self.assertEqual(self.run_cli("check-prose", str(pkg), "--json")[0], 0)

            leaked_py = "/".join(("", "home", "alice", "secret.txt"))
            (pkg / "app.py").write_text(f'CFG = "{leaked_py}"\n', encoding="utf-8")
            self.assertEqual(self.run_cli("check-prose", str(pkg), "--json")[0], 1)

    def test_stop_gate_v32_exhaustion_audit_without_dual_reviewer_standard_passes(self) -> None:
        module = self._load_module()
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            goal = _valid_goal(status="complete", include_deep_optimize=True)
            goal["exhaustion_audit"] = _valid_exhaustion_audit(log_key="rounds")
            self.assertNotIn("dual_reviewer_standard", goal["exhaustion_audit"])
            goal["deep_optimize"]["skeptic_pass"]["executed_commands"] = [
                "python -B -m unittest discover -p test_*.py -v",
                "python -B cook_audit.py check-prose .",
            ]
            path = tdir / "top_ea.json"
            path.write_text(json.dumps(goal), encoding="utf-8")

            api_default = module.audit_stop_gate(path)
            self.assertTrue(api_default["passed"])
            self.assertFalse(api_default["require_exhaustion"])

            api_req = module.audit_stop_gate(path, require_exhaustion=True)
            self.assertTrue(api_req["passed"])
            self.assertTrue(api_req["require_exhaustion"])
            self.assertEqual(api_req["errors"], [])

            rc, data, _, _ = self.run_cli("stop-gate", str(path), "--require-exhaustion", "--json")
            self.assertEqual(rc, 0)
            assert data is not None
            self.assertTrue(data["passed"])
            self.assertTrue(data["require_exhaustion"])

            non_metric_goal = _valid_goal(status="complete", include_deep_optimize=False)
            non_metric_goal["exhaustion_audit"] = _valid_exhaustion_audit(log_key="rounds")
            non_metric_goal["skeptic_pass"] = {
                "independent": True,
                "provider": "emulated_antigravity",
                "executed_commands": ["python -B -m unittest", "python -B cook_audit.py check-prose ."],
                "unresolved_defects": 0,
            }
            p_non_metric = tdir / "non_metric_ea.json"
            p_non_metric.write_text(json.dumps(non_metric_goal), encoding="utf-8")
            self.assertEqual(
                self.run_cli("stop-gate", str(p_non_metric), "--require-exhaustion", "--json")[0], 0
            )

    def test_stop_gate_v32_deep_optimize_exhaustion_audit_and_log_key_variants(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            for key_variant in ("rounds", "improvement_discovery_log", "improvement_Discovery_log"):
                goal = _valid_goal(status="complete", include_deep_optimize=True)
                goal["deep_optimize"]["exhaustion_audit"] = _valid_exhaustion_audit(log_key=key_variant)
                p_compat = tdir / f"compat_{key_variant}.json"
                p_compat.write_text(json.dumps(goal), encoding="utf-8")
                self.assertEqual(self.run_cli("stop-gate", str(p_compat), "--json")[0], 0)

                goal["deep_optimize"]["skeptic_pass"]["executed_commands"] = ["cmd-1", "cmd-2"]
                p_req = tdir / f"req_{key_variant}.json"
                p_req.write_text(json.dumps(goal), encoding="utf-8")
                rc, data, _, _ = self.run_cli("stop-gate", str(p_req), "--require-exhaustion", "--json")
                self.assertEqual(rc, 0, key_variant)
                assert data is not None and data["passed"]

            both = _valid_goal(status="complete", include_deep_optimize=True)
            both["deep_optimize"]["skeptic_pass"]["executed_commands"] = ["cmd-1", "cmd-2"]
            both["exhaustion_audit"] = _valid_exhaustion_audit(log_key="rounds")
            both["deep_optimize"]["exhaustion_audit"] = _valid_exhaustion_audit(
                log_key="improvement_Discovery_log"
            )
            p_both = tdir / "both.json"
            p_both.write_text(json.dumps(both), encoding="utf-8")
            self.assertEqual(
                self.run_cli("stop-gate", str(p_both), "--require-exhaustion", "--json")[0], 0
            )

            both["deep_optimize"]["exhaustion_audit"]["rounds"] = []
            p_bad_second = tdir / "both_bad_second.json"
            p_bad_second.write_text(json.dumps(both), encoding="utf-8")
            self.assertEqual(self.run_cli("stop-gate", str(p_bad_second), "--json")[0], 1)

    def test_stop_gate_v32_require_exhaustion_rejects_missing_or_non_object_exhaustion_audit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            for include_do in (False, True):
                g = _valid_goal(status="complete", include_deep_optimize=include_do)
                if include_do:
                    g["deep_optimize"]["skeptic_pass"]["executed_commands"] = ["cmd-1", "cmd-2"]
                p = tdir / f"missing_{include_do}.json"
                p.write_text(json.dumps(g), encoding="utf-8")
                rc, data, _, _ = self.run_cli("stop-gate", str(p), "--require-exhaustion", "--json")
                self.assertEqual(rc, 1)
                assert data is not None and not data["passed"]
                self.assertTrue(any("exhaustion_audit" in err for err in data["errors"]))

            for idx, bad_val in enumerate((None, [], "done", 1, True)):
                g_top = _valid_goal(status="complete")
                g_top["exhaustion_audit"] = bad_val
                p_top = tdir / f"bad_top_{idx}.json"
                p_top.write_text(json.dumps(g_top), encoding="utf-8")
                self.assertEqual(self.run_cli("stop-gate", str(p_top), "--json")[0], 1)

                g_deep = _valid_goal(status="complete", include_deep_optimize=True)
                g_deep["deep_optimize"]["exhaustion_audit"] = bad_val
                p_deep = tdir / f"bad_deep_{idx}.json"
                p_deep.write_text(json.dumps(g_deep), encoding="utf-8")
                self.assertEqual(self.run_cli("stop-gate", str(p_deep), "--json")[0], 1)

    def test_stop_gate_v32_exhaustion_rejects_bool_or_zero_rounds_completed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            for idx, bad_rc in enumerate((True, False, 0, -1, 1.5, "2", None)):
                g = _valid_goal(status="complete", include_deep_optimize=True)
                g["deep_optimize"]["skeptic_pass"]["executed_commands"] = ["cmd-1", "cmd-2"]
                ea = _valid_exhaustion_audit()
                ea["rounds_completed"] = bad_rc
                g["exhaustion_audit"] = ea
                p = tdir / f"bad_rc_{idx}.json"
                p.write_text(json.dumps(g), encoding="utf-8")
                self.assertEqual(
                    self.run_cli("stop-gate", str(p), "--require-exhaustion", "--json")[0],
                    1,
                    f"Should reject rounds_completed={bad_rc!r}",
                )

            g_missing = _valid_goal(status="complete")
            ea_missing = _valid_exhaustion_audit()
            del ea_missing["rounds_completed"]
            g_missing["exhaustion_audit"] = ea_missing
            p_miss = tdir / "missing_rc.json"
            p_miss.write_text(json.dumps(g_missing), encoding="utf-8")
            self.assertEqual(self.run_cli("stop-gate", str(p_miss), "--json")[0], 1)

    def test_stop_gate_v32_exhaustion_rejects_empty_or_hollow_rounds(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            g_no_log = _valid_goal(status="complete")
            ea_no_log = _valid_exhaustion_audit()
            del ea_no_log["rounds"]
            g_no_log["exhaustion_audit"] = ea_no_log
            p_no_log = tdir / "no_log.json"
            p_no_log.write_text(json.dumps(g_no_log), encoding="utf-8")
            self.assertEqual(self.run_cli("stop-gate", str(p_no_log), "--json")[0], 1)

            bad_logs: list[Any] = [
                [],
                "round-1",
                None,
                ["string instead of dict"],
                [{}],
                [{"round": 1}],
                [{"round": "1", "pass": 1}],
                [{"round": 1, "index": 0, "score": 99.0}],
                [{"round": 1, "improved": "   "}],
                [{"round": 1, "improvements": [], "falsifications": []}],
                [{"round": 1, "improvements": ["real fix", "   "]}],
                [{"round": 1, "details": {"note": "   "}}],
            ]
            for idx, bad_log in enumerate(bad_logs):
                g = _valid_goal(status="complete", include_deep_optimize=True)
                g["deep_optimize"]["skeptic_pass"]["executed_commands"] = ["cmd-1", "cmd-2"]
                ea = _valid_exhaustion_audit(log_key="rounds")
                ea["rounds"] = bad_log
                g["exhaustion_audit"] = ea
                p = tdir / f"bad_rounds_{idx}.json"
                p.write_text(json.dumps(g), encoding="utf-8")
                self.assertEqual(
                    self.run_cli("stop-gate", str(p), "--require-exhaustion", "--json")[0],
                    1,
                    f"Should reject hollow rounds={bad_log!r}",
                )

    def test_stop_gate_v32_exhaustion_rejects_non_empty_or_invalid_remaining_improvements(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            bad_remaining: list[Any] = [
                ["Tighten boundary check on empty array"],
                [{"id": "imp-1", "description": "Add streaming fallback"}],
                [""],
                None,
                "none",
                {},
                False,
            ]
            for idx, bad_rem in enumerate(bad_remaining):
                g = _valid_goal(status="complete", include_deep_optimize=True)
                g["deep_optimize"]["skeptic_pass"]["executed_commands"] = ["cmd-1", "cmd-2"]
                ea = _valid_exhaustion_audit()
                ea["remaining_credible_improvements"] = bad_rem
                g["exhaustion_audit"] = ea
                p = tdir / f"bad_rem_{idx}.json"
                p.write_text(json.dumps(g), encoding="utf-8")
                rc, data, _, _ = self.run_cli("stop-gate", str(p), "--json")
                self.assertEqual(rc, 1, f"Should reject remaining_credible_improvements={bad_rem!r}")
                assert data is not None and not data["passed"]

            g_miss = _valid_goal(status="complete")
            ea_miss = _valid_exhaustion_audit()
            del ea_miss["remaining_credible_improvements"]
            g_miss["exhaustion_audit"] = ea_miss
            p_miss = tdir / "miss_rem.json"
            p_miss.write_text(json.dumps(g_miss), encoding="utf-8")
            self.assertEqual(self.run_cli("stop-gate", str(p_miss), "--json")[0], 1)

    def test_stop_gate_v32_require_exhaustion_enforces_l5_skeptic_two_commands_and_zero_defects(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            g_no_skeptic = _valid_goal(status="complete", include_deep_optimize=False)
            g_no_skeptic["exhaustion_audit"] = _valid_exhaustion_audit()
            p_no_skeptic = tdir / "no_skeptic.json"
            p_no_skeptic.write_text(json.dumps(g_no_skeptic), encoding="utf-8")
            self.assertEqual(
                self.run_cli("stop-gate", str(p_no_skeptic), "--require-exhaustion", "--json")[0], 1
            )
            self.assertEqual(self.run_cli("stop-gate", str(p_no_skeptic), "--json")[0], 0)

            bad_skeptic_patches: list[dict[str, Any]] = [
                {"executed_commands": []},
                {"executed_commands": ["python -B -m unittest discover -v"]},
                {"executed_commands": ["cmd-1", "   "]},
                {"executed_commands": ["cmd-1", 2]},
                {"unresolved_defects": 1},
                {"unresolved_defects": -1},
                {"unresolved_defects": False},
                {"unresolved_defects": True},
                {"unresolved_defects": "0"},
                {"independent": False},
                {"provider": "claudeAgent"},
            ]
            for idx, patch in enumerate(bad_skeptic_patches):
                for status in ("complete", "active"):
                    g = _valid_goal(status=status, include_deep_optimize=True)
                    g["deep_optimize"]["exhaustion_audit"] = _valid_exhaustion_audit()
                    g["deep_optimize"]["skeptic_pass"]["executed_commands"] = ["cmd-1", "cmd-2"]
                    g["deep_optimize"]["skeptic_pass"].update(patch)
                    p = tdir / f"bad_l5_{status}_{idx}.json"
                    p.write_text(json.dumps(g), encoding="utf-8")
                    self.assertEqual(
                        self.run_cli("stop-gate", str(p), "--require-exhaustion", "--json")[0],
                        1,
                        f"Should reject L5 skeptic patch={patch!r} on status={status}",
                    )

    def test_stop_gate_v32_require_complete_with_cook_mode_implies_require_deep_optimize(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            g_active_cm = _valid_goal(status="complete", include_deep_optimize=False)
            g_active_cm["cook_mode"] = {
                "active": True,
                "inherit_to_subagents": True,
                "max_recursion_depth": 2,
            }
            p1 = tdir / "cm_no_do.json"
            p1.write_text(json.dumps(g_active_cm), encoding="utf-8")
            self.assertEqual(self.run_cli("stop-gate", str(p1), "--require-cook-mode", "--json")[0], 0)

            rc_rc, data_rc, _, _ = self.run_cli("stop-gate", str(p1), "--require-complete", "--json")
            self.assertEqual(rc_rc, 1)
            assert data_rc is not None
            self.assertTrue(data_rc["require_deep_optimize"])
            self.assertTrue(any("deep_optimize" in err for err in data_rc["errors"]))

            g_plain = _valid_goal(status="complete", include_deep_optimize=False)
            p_plain = tdir / "plain.json"
            p_plain.write_text(json.dumps(g_plain), encoding="utf-8")
            self.assertEqual(self.run_cli("stop-gate", str(p_plain), "--require-complete", "--json")[0], 0)
            self.assertEqual(
                self.run_cli(
                    "stop-gate", str(p_plain), "--require-complete", "--require-cook-mode", "--json"
                )[0],
                1,
            )

            g_deact = _valid_goal(status="complete", include_deep_optimize=False)
            g_deact["cook_mode"] = {
                "active": False,
                "inherit_to_subagents": True,
                "max_recursion_depth": 2,
                "deactivated_by_user": True,
                "deactivation_evidence": "User disabled cook mode in turn 3",
            }
            p_deact = tdir / "deact.json"
            p_deact.write_text(json.dumps(g_deact), encoding="utf-8")
            self.assertEqual(self.run_cli("stop-gate", str(p_deact), "--require-complete", "--json")[0], 0)
            self.assertEqual(
                self.run_cli(
                    "stop-gate", str(p_deact), "--require-complete", "--require-cook-mode", "--json"
                )[0],
                1,
            )

            g_full = _valid_goal(status="complete", include_deep_optimize=True)
            g_full["cook_mode"] = {
                "active": True,
                "inherit_to_subagents": True,
                "max_recursion_depth": 2,
            }
            p_full = tdir / "full_ok.json"
            p_full.write_text(json.dumps(g_full), encoding="utf-8")
            self.assertEqual(
                self.run_cli(
                    "stop-gate", str(p_full), "--require-complete", "--require-cook-mode", "--json"
                )[0],
                0,
            )

    def test_stop_gate_v32_completed_goal_rejects_unresolved_candidates_across_all_outcomes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            for outcome in ("target_verified", "optimal_under_assumptions", "bounded_plateau"):
                g_ok = _valid_goal(status="complete", include_deep_optimize=True)
                g_ok["deep_optimize"]["stop_outcome"] = outcome
                g_ok["deep_optimize"]["candidates"] = [
                    {"id": "c-1", "disposition": "tested"},
                    {"id": "c-2", "disposition": "ruled_out"},
                ]
                p_ok = tdir / f"ok_{outcome}.json"
                p_ok.write_text(json.dumps(g_ok), encoding="utf-8")
                self.assertEqual(self.run_cli("stop-gate", str(p_ok), "--json")[0], 0)

                for unres in ("unresolved", "planned", "in_progress"):
                    g_comp = _valid_goal(status="complete", include_deep_optimize=True)
                    g_comp["deep_optimize"]["stop_outcome"] = outcome
                    g_comp["deep_optimize"]["candidates"] = [
                        {"id": "c-1", "disposition": "tested"},
                        {"id": "c-open", "disposition": unres},
                    ]
                    p_comp = tdir / f"comp_{outcome}_{unres}.json"
                    p_comp.write_text(json.dumps(g_comp), encoding="utf-8")
                    self.assertEqual(self.run_cli("stop-gate", str(p_comp), "--json")[0], 1)

                    g_act = _valid_goal(status="active", include_deep_optimize=True)
                    g_act["deep_optimize"]["stop_outcome"] = outcome
                    g_act["deep_optimize"]["candidates"] = [{"id": "c-open", "disposition": unres}]
                    p_act = tdir / f"act_{outcome}_{unres}.json"
                    p_act.write_text(json.dumps(g_act), encoding="utf-8")
                    self.assertEqual(
                        self.run_cli("stop-gate", str(p_act), "--require-complete", "--json")[0], 1
                    )

    def test_stop_gate_v32_skeptic_pass_rejects_flash_models_low_thought_and_carbon_xhigh(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            valid_combos = (
                {"model": "gemini-4-neon", "thought_level": "xhigh"},
                {"model": "gemini-4-hydrogen", "thought_level": "xhigh"},
                {"model": "gemini-4-carbon", "thought_level": "high"},
                {"model": "gemini-4-neon", "thought_level": "high"},
                {"model": "inherit"},
                {"model": "pro"},
                {"thought_level": "high"},
                {"thought_level": "xhigh"},
            )
            for idx, combo in enumerate(valid_combos):
                g = _valid_goal(status="complete", include_deep_optimize=True)
                g["deep_optimize"]["skeptic_pass"].update(combo)
                p = tdir / f"valid_skeptic_model_{idx}.json"
                p.write_text(json.dumps(g), encoding="utf-8")
                self.assertEqual(
                    self.run_cli("stop-gate", str(p), "--json")[0], 0, f"Expected valid: {combo!r}"
                )

            invalid_combos: tuple[dict[str, Any], ...] = (
                {"model": "flash"},
                {"model": "flash_lite"},
                {"model": "gemini-3.8-flash"},
                {"model": "gemini-3.5-flash"},
                {"model": "gemini-3.8-flash", "thought_level": "high"},
                {"model": "claude-sonnet-4-6"},
                {"model": "gpt-5"},
                {"model": ""},
                {"model": None},
                {"thought_level": "low"},
                {"model": "gemini-4-neon", "thought_level": "low"},
                {"model": "gemini-4-carbon", "thought_level": "xhigh"},
                {"thought_level": "minimal"},
                {"thought_level": ""},
                {"thought_level": None},
            )
            for idx, bad_combo in enumerate(invalid_combos):
                for status in ("complete", "active"):
                    g = _valid_goal(status=status, include_deep_optimize=True)
                    g["deep_optimize"]["skeptic_pass"].update(bad_combo)
                    p = tdir / f"bad_skeptic_model_{status}_{idx}.json"
                    p.write_text(json.dumps(g), encoding="utf-8")
                    self.assertEqual(
                        self.run_cli("stop-gate", str(p), "--json")[0],
                        1,
                        f"Expected rejection for {bad_combo!r} on status={status}",
                    )

    def test_check_banner_v33_fails_closed_on_missing_path_like_arguments(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            missing_paths = (
                str(tdir / "missing_reply.md"),
                str(tdir / "missing_reply.txt"),
                str(tdir / "missing_reply.markdown"),
                str(tdir / "missing_banner_file"),
                "scratch/does_not_exist",
                "./does_not_exist_msg",
                "C:/nonexistent_dir_v33/msg",
                "C:\\nonexistent_dir_v33\\msg",
                "/tmp/nonexistent_v33_banner_msg",
                "missing_note.md",
                "missing_note.txt",
                "draft.markdown",
                str(tdir),
            )
            for missing in missing_paths:
                rc, data, _, _ = self.run_cli("check-banner", missing, "--optional-banner", "--json")
                self.assertEqual(rc, 1, f"Should fail closed on missing path: {missing!r}")
                assert data is not None
                self.assertFalse(data["passed"])
                self.assertEqual(data["source_type"], "file")
                self.assertTrue(any("does not exist" in err for err in data["errors"]))

            for valid_inline in (
                "Wave 1 complete: 50/50 tests passed and I/O verified.",
                "All pass/fail gates verified true/false and/or ready.",
            ):
                rc_ok, data_ok, _, _ = self.run_cli(
                    "check-banner", valid_inline, "--optional-banner", "--json"
                )
                self.assertEqual(rc_ok, 0, valid_inline)
                assert data_ok is not None and data_ok["passed"]
                self.assertEqual(data_ok["source_type"], "text")

    def test_cli_v32_subprocess_negative_and_positive_end_to_end_gates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            g_ok = _valid_goal(status="complete", include_deep_optimize=True)
            g_ok["cook_mode"] = {
                "active": True,
                "inherit_to_subagents": True,
                "max_recursion_depth": 2,
            }
            g_ok["exhaustion_audit"] = _valid_exhaustion_audit(log_key="rounds")
            g_ok["deep_optimize"]["skeptic_pass"]["model"] = "gemini-4-neon"
            g_ok["deep_optimize"]["skeptic_pass"]["thought_level"] = "xhigh"
            g_ok["deep_optimize"]["skeptic_pass"]["executed_commands"] = [
                "python -B -m unittest discover -v",
                "python -B cook_audit.py check-prose .",
            ]
            p_ok = tdir / "v32_ok.json"
            p_ok.write_text(json.dumps(g_ok), encoding="utf-8")

            proc_ok = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(SCRIPT_PATH),
                    "stop-gate",
                    str(p_ok),
                    "--require-complete",
                    "--require-cook-mode",
                    "--require-exhaustion",
                    "--json",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_ok.returncode, 0, proc_ok.stdout + proc_ok.stderr)
            self.assertTrue(json.loads(proc_ok.stdout)["passed"])

            g_fail = json.loads(json.dumps(g_ok))
            g_fail["exhaustion_audit"]["remaining_credible_improvements"] = ["Still open"]
            p_fail = tdir / "v32_fail.json"
            p_fail.write_text(json.dumps(g_fail), encoding="utf-8")
            proc_fail = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(SCRIPT_PATH),
                    "stop-gate",
                    str(p_fail),
                    "--require-exhaustion",
                    "--json",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_fail.returncode, 1)
            self.assertFalse(json.loads(proc_fail.stdout)["passed"])

            proc_banner_fail = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(SCRIPT_PATH),
                    "check-banner",
                    str(tdir / "nonexistent_banner.md"),
                    "--json",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_banner_fail.returncode, 1)
            self.assertFalse(json.loads(proc_banner_fail.stdout)["passed"])

    def test_stop_gate_v33_whole_project_and_user_bounded_scope_modes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            g_wp_bad = _valid_goal(status="complete", include_deep_optimize=True)
            g_wp_bad["scope_mode"] = "whole_project"
            g_wp_bad["project_dimensions_audited"] = ["only_one_slice"]
            p_wp_bad = tdir / "wp_bad.json"
            p_wp_bad.write_text(json.dumps(g_wp_bad), encoding="utf-8")
            rc1, d1, _, _ = self.run_cli("stop-gate", str(p_wp_bad), "--json")
            self.assertEqual(rc1, 1)
            assert d1 is not None and not d1["passed"]

            g_wp_ok = _valid_goal(status="complete", include_deep_optimize=True)
            g_wp_ok["scope_mode"] = "whole_project"
            g_wp_ok["project_dimensions_audited"] = ["perf_and_bundle", "visual_design_and_wcag", "runtime_zero_console_errors"]
            p_wp_ok = tdir / "wp_ok.json"
            p_wp_ok.write_text(json.dumps(g_wp_ok), encoding="utf-8")
            rc2, d2, _, _ = self.run_cli("stop-gate", str(p_wp_ok), "--json")
            self.assertEqual(rc2, 0)
            assert d2 is not None and d2["passed"]

            g_ub_bad = _valid_goal(status="complete", include_deep_optimize=True)
            g_ub_bad["scope_mode"] = "user_bounded"
            p_ub_bad = tdir / "ub_bad.json"
            p_ub_bad.write_text(json.dumps(g_ub_bad), encoding="utf-8")
            self.assertEqual(self.run_cli("stop-gate", str(p_ub_bad), "--json")[0], 1)

            g_ub_ok = _valid_goal(status="complete", include_deep_optimize=True)
            g_ub_ok["scope_mode"] = "user_bounded"
            g_ub_ok["user_scope_boundary"] = "Restrict edits strictly to src/parser/lexer.py"
            p_ub_ok = tdir / "ub_ok.json"
            p_ub_ok.write_text(json.dumps(g_ub_ok), encoding="utf-8")
            self.assertEqual(self.run_cli("stop-gate", str(p_ub_ok), "--json")[0], 0)

    def test_fixture_integrity_v33_min_skeletons_catches_monotonic_clones(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            clones = tdir / "clones.jsonl"
            clones.write_text(
                "\n".join(f'{{"id": {i}, "status": "ok"}}' for i in range(220)) + "\n",
                encoding="utf-8",
            )
            self.assertEqual(self.run_cli("fixture-integrity", str(clones), "--json")[0], 0)
            rc_skel, d_skel, _, _ = self.run_cli(
                "fixture-integrity", str(clones), "--min-skeletons", "5", "--json"
            )
            self.assertEqual(rc_skel, 1)
            assert d_skel is not None and d_skel["skeleton_count"] == 1

            diverse = tdir / "diverse.jsonl"
            shapes = [
                lambda i: f'{{"kind": "ASSERT", "id": {i}, "rate": {i * 3}}}',
                lambda i: f'{{"kind": "RETRACT", "target": {i}, "reason": "void"}}',
                lambda i: f'{{"kind": "SNAPSHOT", "epoch": {i}, "accounts": [{i}, {i + 1}]}}',
                lambda i: f'{{"error": "malformed_crc", "seq": {i}}}',
                lambda i: f'CORRUPT_RAW_FRAME_{i}|BAD_HEADER',
            ]
            diverse.write_text(
                "\n".join(shapes[i % 5](i) for i in range(220)) + "\n",
                encoding="utf-8",
            )
            rc_div, d_div, _, _ = self.run_cli(
                "fixture-integrity", str(diverse), "--min-skeletons", "5", "--json"
            )
            self.assertEqual(rc_div, 0)
            assert d_div is not None and d_div["skeleton_count"] >= 5

    def test_stop_gate_v33_zero_shot_grounded_requires_saved_prior_art_refs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            g_bad_mode = _valid_goal(status="active")
            g_bad_mode["context_mode"] = "ad_hoc"
            p_bad = tdir / "bad_cm.json"
            p_bad.write_text(json.dumps(g_bad_mode), encoding="utf-8")
            self.assertEqual(self.run_cli("stop-gate", str(p_bad), "--json")[0], 1)

            for bad_refs in ([], ["   "], None):
                g_zs = _valid_goal(status="complete", include_deep_optimize=True)
                g_zs["context_mode"] = "zero_shot_grounded"
                if bad_refs is not None:
                    g_zs["prior_art_refs"] = bad_refs
                p_zs = tdir / "zs_missing.json"
                p_zs.write_text(json.dumps(g_zs), encoding="utf-8")
                rc, d, _, _ = self.run_cli("stop-gate", str(p_zs), "--json")
                self.assertEqual(rc, 1)
                assert d is not None and any("prior_art_refs" in e for e in d["errors"])

            g_zs_ok = _valid_goal(status="complete", include_deep_optimize=True)
            g_zs_ok["context_mode"] = "zero_shot_grounded"
            g_zs_ok["prior_art_refs"] = ["scratch/prior-art/reference_study.md"]
            p_zs_ok = tdir / "zs_ok.json"
            p_zs_ok.write_text(json.dumps(g_zs_ok), encoding="utf-8")
            self.assertEqual(self.run_cli("stop-gate", str(p_zs_ok), "--json")[0], 0)

            g_rich = _valid_goal(status="complete", include_deep_optimize=True)
            g_rich["context_mode"] = "rich_context_provided"
            g_rich["prior_art_refs"] = []
            p_rich = tdir / "rich_ok.json"
            p_rich.write_text(json.dumps(g_rich), encoding="utf-8")
            self.assertEqual(self.run_cli("stop-gate", str(p_rich), "--json")[0], 0)

    def test_stop_gate_v34_non_critical_fast_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            g_bad = _valid_goal(status="active")
            g_bad["task_criticality"] = "trivial_maybe"
            p_bad = tdir / "bad_crit.json"
            p_bad.write_text(json.dumps(g_bad), encoding="utf-8")
            self.assertEqual(self.run_cli("stop-gate", str(p_bad), "--json")[0], 1)

            g_nc = _valid_goal(status="complete")
            g_nc["task_criticality"] = "non_critical"
            g_nc["scope_mode"] = "whole_project"
            g_nc["context_mode"] = "zero_shot_grounded"
            g_nc["prior_art_refs"] = []
            g_nc["cook_mode"] = {
                "active": True,
                "sticky_until_explicit_disable": True,
                "inherit_to_subagents": True,
                "max_recursion_depth": 2,
                "deactivated_by_user": False,
            }
            p_nc = tdir / "nc_ok.json"
            p_nc.write_text(json.dumps(g_nc), encoding="utf-8")
            rc_nc, d_nc, _, _ = self.run_cli(
                "stop-gate",
                str(p_nc),
                "--require-complete",
                "--require-cook-mode",
                "--require-exhaustion",
                "--json",
            )
            self.assertEqual(rc_nc, 0)
            assert d_nc is not None and d_nc["passed"] is True

            g_crit = dict(g_nc)
            g_crit["task_criticality"] = "critical"
            p_crit = tdir / "crit_blocks.json"
            p_crit.write_text(json.dumps(g_crit), encoding="utf-8")
            self.assertEqual(
                self.run_cli(
                    "stop-gate",
                    str(p_crit),
                    "--require-complete",
                    "--require-cook-mode",
                    "--require-exhaustion",
                    "--json",
                )[0],
                1,
            )

    def test_v35_anti_spin_and_check_table_parity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            g_spin = _valid_goal(status="complete", include_deep_optimize=True)
            g_spin["deep_optimize"]["exhaustion_audit"] = {
                "rounds_completed": 3,
                "rounds": [
                    {"round": 1, "findings": ["Fixed off-by-one boundary"], "action": "Patched"},
                    {"round": 2, "findings": [], "action": "Verified clean"},
                    {"round": 3, "findings": [], "action": "Spun extra meta-check"},
                ],
                "remaining_credible_improvements": [],
            }
            p_spin = tdir / "spin.json"
            p_spin.write_text(json.dumps(g_spin), encoding="utf-8")
            rc_sp, d_sp, _, _ = self.run_cli(
                "stop-gate", str(p_spin), "--require-complete", "--require-exhaustion", "--json"
            )
            self.assertEqual(rc_sp, 1)
            assert d_sp is not None and any("EXHAUSTION_SPIN_DETECTED" in e for e in d_sp["errors"])

            metrics_p = tdir / "metrics.json"
            metrics_p.write_text(
                json.dumps({"avg_write_latency_ms": 4.0684, "lease_safety_window_ms": 8.0}),
                encoding="utf-8",
            )
            md_good = tdir / "good.md"
            md_good.write_text(
                "| Metric | Value | Notes |\n| --- | --- | --- |\n"
                "| `avg_write_latency_ms` | 4.0684 ms | Simulated over 50,000 batches |\n"
                "| `lease_safety_window_ms` | 8.0 ms | Covers two-sided drift |\n",
                encoding="utf-8",
            )
            self.assertEqual(
                self.run_cli("check-table-parity", str(md_good), str(metrics_p), "--json")[0],
                0,
            )

            md_bad_col = tdir / "bad_col.md"
            md_bad_col.write_text(
                "| Metric | Description | Value |\n| --- | --- | --- |\n"
                "| `avg_write_latency_ms` | 50,000 batches | 4.0684 ms |\n"
                "| `lease_safety_window_ms` | +/- 2.0 ms drift | 8.0 ms |\n",
                encoding="utf-8",
            )
            rc_bc, d_bc, _, _ = self.run_cli("check-table-parity", str(md_bad_col), str(metrics_p), "--json")
            self.assertEqual(rc_bc, 1)
            assert d_bc is not None and any("TABLE_PARITY_MISMATCH" in e for e in d_bc["errors"])

            md_ambig = tdir / "ambig.md"
            md_ambig.write_text(
                "| Metric | Value |\n| --- | --- |\n"
                "| `avg_write_latency_ms` | 4.0684 ms (50,000 batches) |\n"
                "| `lease_safety_window_ms` | 8.0 ms |\n",
                encoding="utf-8",
            )
            rc_am, d_am, _, _ = self.run_cli("check-table-parity", str(md_ambig), str(metrics_p), "--json")
            self.assertEqual(rc_am, 1)
            assert d_am is not None and any("AMBIGUOUS_CELL_NUMBERS" in e for e in d_am["errors"])


    def test_verify_deliverable_cleanroom_seed_overlay_and_python_i_b_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            seed_dir = tdir / "seed"
            pkg_dir = seed_dir / "pkg"
            tests_dir = seed_dir / "tests"
            pkg_dir.mkdir(parents=True)
            tests_dir.mkdir(parents=True)
            (pkg_dir / "__init__.py").write_text("", encoding="utf-8")
            helper_code = "def scale_value(x: int) -> int:\n    return x * 3\n"
            (pkg_dir / "helper.py").write_text(helper_code, encoding="utf-8")
            buggy_target_code = (
                "from pkg.helper import scale_value\n\n"
                "def compute_total(x: int, bonus: int) -> int:\n"
                "    return scale_value(x) - bonus\n"
            )
            (pkg_dir / "target.py").write_text(buggy_target_code, encoding="utf-8")
            (tests_dir / "__init__.py").write_text("", encoding="utf-8")
            (tests_dir / "test_suite.py").write_text(
                "import unittest\n"
                "from pkg.helper import scale_value\n"
                "from pkg.target import compute_total\n\n"
                "class SuiteTest(unittest.TestCase):\n"
                "    def test_helper_and_target(self) -> None:\n"
                "        self.assertEqual(scale_value(4), 12)\n"
                "        self.assertEqual(compute_total(4, 5), 17)\n\n"
                "if __name__ == '__main__':\n"
                "    unittest.main()\n",
                encoding="utf-8",
            )

            response_md = tdir / "response.md"
            response_md.write_text(
                "Here is the patched module:\n\n"
                "### FILE: pkg/target.py\n"
                "```python\n"
                "from pkg.helper import scale_value\n\n"
                "def compute_total(x: int, bonus: int) -> int:\n"
                "    return scale_value(x) + bonus\n"
                "```\n",
                encoding="utf-8",
            )

            rc, data, _, _ = self.run_cli(
                "verify-deliverable",
                str(response_md),
                "--seed-dir",
                str(seed_dir),
                "--require-files",
                "pkg/target.py",
                "--test-cmd",
                "python -m unittest discover -s tests -v",
                "--json",
            )
            self.assertEqual(rc, 0, f"Unexpected failure: {data}")
            assert data is not None
            self.assertTrue(data["passed"])
            self.assertEqual(data["extracted_files"], ["pkg/target.py"])
            self.assertEqual(data["duplicate_files"], [])
            self.assertFalse(data.get("unclosed_fence", False))
            self.assertEqual(len(data["test_results"]), 1)
            self.assertEqual(data["test_results"][0]["returncode"], 0)
            self.assertEqual(
                (pkg_dir / "target.py").read_text(encoding="utf-8"),
                buggy_target_code,
                "Seed directory must not be mutated on disk",
            )
            self.assertEqual(
                (pkg_dir / "helper.py").read_text(encoding="utf-8"),
                helper_code,
            )

    def test_verify_deliverable_rejects_duplicate_file_headers_from_append_retry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            response_md = tdir / "response_dup.md"
            response_md.write_text(
                "### FILE: mod_a.py\n"
                "```python\n"
                "def alpha() -> int:\n"
                "    return 1\n"
                "```\n\n"
                "### FILE: mod_b.py\n"
                "```python\n"
                "def beta() -> int:\n"
                "    return 2\n"
                "```\n\n"
                "### FILE: mod_a.py\n"
                "```python\n"
                "def alpha() -> int:\n"
                "    return 1\n"
                "```\n",
                encoding="utf-8",
            )
            rc, data, _, _ = self.run_cli("verify-deliverable", str(response_md), "--json")
            self.assertEqual(rc, 1)
            assert data is not None
            self.assertFalse(data["passed"])
            self.assertIn("mod_a.py", data["duplicate_files"])
            self.assertTrue(any("[DUPLICATE_FILE_BLOCK]" in e for e in data["errors"]))

    def test_verify_deliverable_rejects_unclosed_code_fence_and_duplicate_standalone_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            unclosed_md = tdir / "unclosed.md"
            unclosed_md.write_text(
                "### FILE: mod_a.py\n"
                "```python\n"
                "def alpha() -> int:\n"
                "    return 1\n",
                encoding="utf-8",
            )
            rc_unc, data_unc, _, _ = self.run_cli("verify-deliverable", str(unclosed_md), "--json")
            self.assertEqual(rc_unc, 1)
            assert data_unc is not None
            self.assertFalse(data_unc["passed"])
            self.assertTrue(data_unc["unclosed_fence"])
            self.assertTrue(any("[UNCLOSED_CODE_FENCE]" in e for e in data_unc["errors"]))

            dup_standalone_md = tdir / "dup_standalone.md"
            dup_standalone_md.write_text(
                "First attempt:\n"
                "```python\n"
                "def solve_task(n: int) -> int:\n"
                "    return n + 1\n"
                "```\n\n"
                "Retry chunk:\n"
                "```python\n"
                "def solve_task(n: int) -> int:\n"
                "    return n + 1\n"
                "```\n",
                encoding="utf-8",
            )
            rc_dup, data_dup, _, _ = self.run_cli("verify-deliverable", str(dup_standalone_md), "--json")
            self.assertEqual(rc_dup, 1)
            assert data_dup is not None
            self.assertFalse(data_dup["passed"])
            self.assertTrue(any("[DUPLICATE_CODE_BLOCK]" in e for e in data_dup["errors"]))

            single_standalone_md = tdir / "single_standalone.md"
            single_standalone_md.write_text(
                "Complete standalone module:\n"
                "```python\n"
                "def solve_task(n: int) -> int:\n"
                "    return n * 2\n"
                "```\n",
                encoding="utf-8",
            )
            rc_ok, data_ok, _, _ = self.run_cli(
                "verify-deliverable",
                str(single_standalone_md),
                "--default-filename",
                "solver.py",
                "--test-cmd",
                "python -c \"import solver; assert solver.solve_task(6) == 12\"",
                "--json",
            )
            self.assertEqual(rc_ok, 0, f"Expected standalone block to pass: {data_ok}")
            assert data_ok is not None
            self.assertTrue(data_ok["passed"])
            self.assertEqual(data_ok["extracted_files"], ["solver.py"])

    def test_verify_deliverable_rejects_path_traversal_syntax_error_and_failing_test_cmd(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            traversal_md = tdir / "traversal.md"
            traversal_md.write_text(
                "### FILE: ../escape.py\n"
                "```python\n"
                "x = 1\n"
                "```\n",
                encoding="utf-8",
            )
            rc_tr, data_tr, _, _ = self.run_cli("verify-deliverable", str(traversal_md), "--json")
            self.assertEqual(rc_tr, 1)
            assert data_tr is not None
            self.assertFalse(data_tr["passed"])
            self.assertTrue(any("[UNSAFE_FILE_PATH]" in e for e in data_tr["errors"]))

            syntax_md = tdir / "syntax_err.md"
            syntax_md.write_text(
                "### FILE: broken.py\n"
                "```python\n"
                "def broken(x:\n"
                "    return x\n"
                "```\n",
                encoding="utf-8",
            )
            rc_syn, data_syn, _, _ = self.run_cli("verify-deliverable", str(syntax_md), "--json")
            self.assertEqual(rc_syn, 1)
            assert data_syn is not None
            self.assertFalse(data_syn["passed"])
            self.assertTrue(any("[SYNTAX_ERROR]" in e for e in data_syn["errors"]))

            valid_md = tdir / "valid.md"
            valid_md.write_text(
                "### FILE: present.py\n"
                "```python\n"
                "def value() -> int:\n"
                "    return 42\n"
                "```\n",
                encoding="utf-8",
            )
            rc_req, data_req, _, _ = self.run_cli(
                "verify-deliverable",
                str(valid_md),
                "--require-files",
                "present.py",
                "missing_module.py",
                "--json",
            )
            self.assertEqual(rc_req, 1)
            assert data_req is not None
            self.assertFalse(data_req["passed"])
            self.assertTrue(any("[MISSING_REQUIRED_FILE]" in e for e in data_req["errors"]))

            rc_fail_cmd, data_fail_cmd, _, _ = self.run_cli(
                "verify-deliverable",
                str(valid_md),
                "--test-cmd",
                "python -c \"import present, sys; sys.exit(0 if present.value() == 99 else 1)\"",
                "--json",
            )
            self.assertEqual(rc_fail_cmd, 1)
            assert data_fail_cmd is not None
            self.assertFalse(data_fail_cmd["passed"])
            self.assertTrue(any("[TEST_CMD_FAILED]" in e for e in data_fail_cmd["errors"]))


    def test_verify_deliverable_r2_case_collision_multi_block_empty_and_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)

            # 1. Case-insensitive collision (pkg/A.py vs pkg/a.py)
            case_md = tdir / "case_collision.md"
            case_md.write_text(
                "### FILE: pkg/A.py\n"
                "```python\n"
                "VAL = 1\n"
                "```\n\n"
                "### FILE: pkg/a.py\n"
                "```python\n"
                "VAL = 2\n"
                "```\n",
                encoding="utf-8",
            )
            rc_cc, data_cc, _, _ = self.run_cli("verify-deliverable", str(case_md), "--json")
            self.assertEqual(rc_cc, 1)
            assert data_cc is not None
            self.assertFalse(data_cc["passed"])
            self.assertIn("pkg/a.py", data_cc["duplicate_files"])
            self.assertTrue(any("[DUPLICATE_FILE_BLOCK]" in e for e in data_cc["errors"]))

            # 2. Multiple blocks under one ### FILE: header
            multi_md = tdir / "multi_block.md"
            multi_md.write_text(
                "### FILE: pkg/mod.py\n"
                "```python\n"
                "x = 1\n"
                "```\n"
                "Second block under same header:\n"
                "```python\n"
                "x = 2\n"
                "```\n",
                encoding="utf-8",
            )
            rc_mb, data_mb, _, _ = self.run_cli("verify-deliverable", str(multi_md), "--json")
            self.assertEqual(rc_mb, 1)
            assert data_mb is not None
            self.assertFalse(data_mb["passed"])
            self.assertIn("pkg/mod.py", data_mb["duplicate_files"])
            self.assertTrue(any("[MULTIPLE_BLOCKS_IN_FILE_SECTION]" in e for e in data_mb["errors"]))

            # 3. Empty non-__init__.py block vs allowed empty __init__.py
            empty_mod_md = tdir / "empty_mod.md"
            empty_mod_md.write_text(
                "### FILE: pkg/empty_mod.py\n"
                "```python\n"
                "   \n"
                "```\n",
                encoding="utf-8",
            )
            rc_em, data_em, _, _ = self.run_cli("verify-deliverable", str(empty_mod_md), "--json")
            self.assertEqual(rc_em, 1)
            assert data_em is not None
            self.assertFalse(data_em["passed"])
            self.assertTrue(any("[EMPTY_CODE_BLOCK]" in e for e in data_em["errors"]))

            empty_init_md = tdir / "empty_init.md"
            empty_init_md.write_text(
                "### FILE: pkg/__init__.py\n"
                "```python\n"
                "```\n\n"
                "### FILE: pkg/worker.py\n"
                "```python\n"
                "def run() -> int:\n"
                "    return 7\n"
                "```\n\n"
                "### FILE: run_check.py\n"
                "```python\n"
                "import sys\n"
                "from pkg.worker import run\n"
                "assert run() == 7 and sys.argv[1] == 'ok'\n"
                "```\n",
                encoding="utf-8",
            )
            rc_ei, data_ei, out_human, _ = self.run_cli(
                "verify-deliverable",
                str(empty_init_md),
                "--test-cmd",
                "python run_check.py ok",
            )
            self.assertEqual(rc_ei, 0, f"Expected empty __init__.py + script run to pass: {out_human}")
            self.assertIn("[PASS] verify-deliverable", out_human)
            self.assertIn("extracted=3 duplicates=0 tests=1", out_human)

            # 4. Orphan code block before first ### FILE: header
            orphan_md = tdir / "orphan.md"
            orphan_md.write_text(
                "```python\n"
                "orphan = True\n"
                "```\n\n"
                "### FILE: pkg/real.py\n"
                "```python\n"
                "x = 10\n"
                "```\n",
                encoding="utf-8",
            )
            rc_or, data_or, _, _ = self.run_cli("verify-deliverable", str(orphan_md), "--json")
            self.assertEqual(rc_or, 1)
            assert data_or is not None
            self.assertFalse(data_or["passed"])
            self.assertTrue(any("[ORPHAN_CODE_BLOCK_BEFORE_FILE_HEADER]" in e for e in data_or["errors"]))

            # 5. Invalid .json extraction
            bad_json_md = tdir / "bad_json.md"
            bad_json_md.write_text(
                "### FILE: config/settings.json\n"
                "```json\n"
                "{\"broken\": NaN}\n"
                "```\n",
                encoding="utf-8",
            )
            rc_bj, data_bj, _, _ = self.run_cli("verify-deliverable", str(bad_json_md), "--json")
            self.assertEqual(rc_bj, 1)
            assert data_bj is not None
            self.assertFalse(data_bj["passed"])
            self.assertTrue(any("[INVALID_JSON]" in e for e in data_bj["errors"]))


    def test_v35_render_table_flat_nested_notes_precision_output_and_zero_drift_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            flat_metrics = {
                "p99_dispatch_ms": 4.0684,
                "worker_throughput_rps": 12850,
                "retry_budget_ratio": 0.0125,
            }
            flat_p = tdir / "flat_metrics.json"
            flat_p.write_text(json.dumps(flat_metrics), encoding="utf-8")
            out_md = tdir / "rendered_flat.md"

            rc, data, _, _ = self.run_cli(
                "render-table", str(flat_p), "--output", str(out_md), "--json"
            )
            self.assertEqual(rc, 0)
            assert data is not None and data["passed"]
            self.assertEqual(data["row_count"], 3)
            self.assertTrue(out_md.is_file())
            self.assertIn("| `p99_dispatch_ms` | 4.0684 |", out_md.read_text(encoding="utf-8"))

            rc_par, d_par, _, _ = self.run_cli(
                "check-table-parity",
                str(out_md),
                str(flat_p),
                "--rel-tol",
                "0.0",
                "--abs-tol",
                "1e-12",
                "--json",
            )
            self.assertEqual(rc_par, 0)
            assert d_par is not None and d_par["passed"]
            self.assertEqual(d_par["checked_count"], 3)

            nested_metrics = {
                "batch_flush_ms": {"value": 4.0684, "unit": "ms", "notes": "50,000 batches | verified"},
                "quorum_guard_ms": {"value": 8.0, "unit": "ms (p99)", "notes": "Two-sided bound"},
            }
            nested_p = tdir / "nested_metrics.json"
            nested_p.write_text(json.dumps(nested_metrics), encoding="utf-8")
            notes_p = tdir / "notes.json"
            notes_p.write_text(
                json.dumps({"batch_flush_ms": "Override note with | pipe"}),
                encoding="utf-8",
            )
            out_nested_md = tdir / "rendered_nested.md"

            rc_n, data_n, _, _ = self.run_cli(
                "render-table",
                str(nested_p),
                "--notes-json",
                str(notes_p),
                "--precision",
                "4",
                "--output",
                str(out_nested_md),
                "--json",
            )
            self.assertEqual(rc_n, 0)
            assert data_n is not None and data_n["passed"]
            self.assertIn("Override note with / pipe", data_n["markdown"])
            self.assertIn("Two-sided bound", data_n["markdown"])
            self.assertNotIn("p99", data_n["markdown"].splitlines()[3])

            rc_np, d_np, _, _ = self.run_cli(
                "check-table-parity",
                str(out_nested_md),
                str(nested_p),
                "--rel-tol",
                "0.0",
                "--abs-tol",
                "1e-12",
                "--json",
            )
            self.assertEqual(rc_np, 0)
            assert d_np is not None and d_np["passed"]

    def test_v35_render_table_rejects_bool_nan_empty_and_invalid_precision(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            bool_p = tdir / "bool_metrics.json"
            bool_p.write_text(json.dumps({"flag_metric": True}), encoding="utf-8")
            self.assertEqual(self.run_cli("render-table", str(bool_p), "--json")[0], 1)

            nested_bool_p = tdir / "nested_bool.json"
            nested_bool_p.write_text(json.dumps({"flag_metric": {"value": False}}), encoding="utf-8")
            self.assertEqual(self.run_cli("render-table", str(nested_bool_p), "--json")[0], 1)

            empty_p = tdir / "empty_metrics.json"
            empty_p.write_text(json.dumps({}), encoding="utf-8")
            self.assertEqual(self.run_cli("render-table", str(empty_p), "--json")[0], 1)

            nan_p = tdir / "nan_metrics.json"
            nan_p.write_text('{"bad_metric": NaN}', encoding="utf-8")
            self.assertEqual(self.run_cli("render-table", str(nan_p), "--json")[0], 1)

            ok_p = tdir / "ok.json"
            ok_p.write_text(json.dumps({"m": 1.25}), encoding="utf-8")
            self.assertEqual(
                self.run_cli("render-table", str(ok_p), "--precision", "-1", "--json")[0],
                1,
            )
            self.assertEqual(
                self.run_cli("render-table", str(ok_p), "--precision", "16", "--json")[0],
                1,
            )

    def test_v35_check_contrast_wcag_luminance_css_vars_hex_formats_and_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            bad_html = tdir / "low_contrast.html"
            bad_html.write_text(
                "<style>\n"
                ":root { --bg: #181b22; --fg: #22262e; }\n"
                ".muted-card { color: var(--fg); background: var(--bg); }\n"
                "</style>\n"
                '<div class="muted-card" style="color: #22262e; background-color: #181b22;">Low</div>\n',
                encoding="utf-8",
            )
            rc_bad, d_bad, _, _ = self.run_cli("check-contrast", str(bad_html), "--json")
            self.assertEqual(rc_bad, 1)
            assert d_bad is not None and not d_bad["passed"]
            self.assertGreaterEqual(d_bad["pairs_checked"], 2)
            self.assertAlmostEqual(d_bad["min_observed_ratio"], 1.13, places=1)
            self.assertLess(d_bad["min_observed_ratio"], 1.3)
            self.assertTrue(any("LOW_CONTRAST" in e for e in d_bad["errors"]))

            inline_var_html = tdir / "inline_var_low.html"
            inline_var_html.write_text(
                '<div style="--bg: #181b22; --fg: #22262e; color: var(--fg); background: var(--bg);">Low</div>\n',
                encoding="utf-8",
            )
            rc_iv, d_iv, _, _ = self.run_cli("check-contrast", str(inline_var_html), "--json")
            self.assertEqual(rc_iv, 1)
            assert d_iv is not None and not d_iv["passed"]
            self.assertAlmostEqual(d_iv["min_observed_ratio"], 1.13, places=1)
            self.assertLess(d_iv["min_observed_ratio"], 1.3)

            good_html = tdir / "high_contrast.html"
            good_html.write_text(
                "<style>\n"
                ":root { --bg-dark: #0f172a; --fg-light: #f8fafc; }\n"
                "body { background-color: var(--bg-dark); color: var(--fg-light); }\n"
                ".badge-3hex { background: #fff; color: #111; }\n"
                ".badge-8hex { background: #0f172aff; color: #f8fafcff; }\n"
                "</style>\n"
                '<p style="color: #0f172a; background: #ffffff;">Clean light mode</p>\n',
                encoding="utf-8",
            )
            rc_good, d_good, _, _ = self.run_cli("check-contrast", str(good_html), "--json")
            self.assertEqual(rc_good, 0)
            assert d_good is not None and d_good["passed"]
            self.assertGreaterEqual(d_good["min_observed_ratio"], 15.0)

            self.assertEqual(
                self.run_cli("check-contrast", str(good_html), "--min-ratio", "0.5", "--json")[0],
                1,
            )
            self.assertEqual(
                self.run_cli("check-contrast", str(good_html), "--min-ratio", "25.0", "--json")[0],
                1,
            )
            self.assertEqual(
                self.run_cli("check-contrast", str(tdir / "missing.html"), "--json")[0],
                1,
            )


    def test_v36_monotonic_score_check_and_regression_rejection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            g_ok = _valid_goal(status="complete", include_deep_optimize=True)
            g_ok["deep_optimize"]["skeptic_pass"]["executed_commands"] = ["cmd-1", "cmd-2"]
            g_ok["deep_optimize"]["exhaustion_audit"] = {
                "rounds_completed": 4,
                "monotonic_score_check": True,
                "rounds": [
                    {
                        "round": 1,
                        "score_before": 0.614,
                        "score_after": 0.984,
                        "findings": ["Fixed adaptive fanout and L5 skeptic enforcement"],
                        "action": "Patched SKILL.md and validators",
                    },
                    {
                        "round": 2,
                        "score_before": 0.984,
                        "score_after": 0.920,
                        "reverted": True,
                        "disposition": "ruled_out",
                        "findings": ["Tested aggressive regex pruning that dropped recall"],
                        "action": "Reverted candidate branch",
                    },
                    {
                        "round": 3,
                        "score_before": 0.984,
                        "score_after": 1.000,
                        "findings": ["Added monotonic score check"],
                        "action": "Patched cook_audit.py",
                    },
                    {
                        "round": 4,
                        "score_before": 1.000,
                        "score_after": 1.000,
                        "findings": [],
                        "action": "Verified plateau at 1.000 across all 8 scenarios",
                    },
                ],
                "remaining_credible_improvements": [],
            }
            p_ok = tdir / "mono_ok.json"
            p_ok.write_text(json.dumps(g_ok), encoding="utf-8")
            rc_ok, d_ok, _, _ = self.run_cli(
                "stop-gate",
                str(p_ok),
                "--require-complete",
                "--require-exhaustion",
                "--require-monotonic-scores",
                "--json",
            )
            self.assertEqual(rc_ok, 0, d_ok)
            assert d_ok is not None and d_ok["passed"] and d_ok["monotonic_score_check"]

            g_reg = json.loads(json.dumps(g_ok))
            del g_reg["deep_optimize"]["exhaustion_audit"]["rounds"][1]["reverted"]
            del g_reg["deep_optimize"]["exhaustion_audit"]["rounds"][1]["disposition"]
            p_reg = tdir / "mono_reg.json"
            p_reg.write_text(json.dumps(g_reg), encoding="utf-8")
            rc_reg, d_reg, _, _ = self.run_cli("stop-gate", str(p_reg), "--json")
            self.assertEqual(rc_reg, 1)
            assert d_reg is not None and any("MONOTONIC_SCORE_REGRESSION" in e for e in d_reg["errors"])

            g_chain = json.loads(json.dumps(g_ok))
            g_chain["deep_optimize"]["exhaustion_audit"]["rounds"][2]["score_before"] = 0.950
            g_chain["deep_optimize"]["exhaustion_audit"]["rounds"][2]["score_after"] = 0.960
            p_chain = tdir / "mono_chain.json"
            p_chain.write_text(json.dumps(g_chain), encoding="utf-8")
            rc_ch, d_ch, _, _ = self.run_cli("stop-gate", str(p_chain), "--json")
            self.assertEqual(rc_ch, 1)
            assert d_ch is not None and any("MONOTONIC_SCORE_REGRESSION" in e for e in d_ch["errors"])

            g_miss = json.loads(json.dumps(g_ok))
            del g_miss["deep_optimize"]["exhaustion_audit"]["rounds"][0]["score_before"]
            del g_miss["deep_optimize"]["exhaustion_audit"]["rounds"][0]["score_after"]
            p_miss = tdir / "mono_miss.json"
            p_miss.write_text(json.dumps(g_miss), encoding="utf-8")
            rc_ms, d_ms, _, _ = self.run_cli("stop-gate", str(p_miss), "--json")
            self.assertEqual(rc_ms, 1)
            assert d_ms is not None and any("MISSING_MONOTONIC_ROUND_SCORES" in e for e in d_ms["errors"])

            for bad_scores in (
                {"score_before": 0.8},
                {"score_after": 0.9},
                {"score_before": True, "score_after": 0.9},
                {"score_before": 0.8, "score_after": "0.9"},
                {"score_before": None, "score_after": 0.9},
            ):
                g_inv = _valid_goal(status="complete", include_deep_optimize=True)
                round_entry: dict[str, Any] = {
                    "round": 1,
                    "improved": "Patched validator",
                }
                round_entry.update(bad_scores)
                g_inv["deep_optimize"]["exhaustion_audit"] = {
                    "rounds_completed": 1,
                    "rounds": [round_entry],
                    "remaining_credible_improvements": [],
                }
                p_inv = tdir / "mono_inv.json"
                p_inv.write_text(json.dumps(g_inv), encoding="utf-8")
                rc_iv, d_iv, _, _ = self.run_cli("stop-gate", str(p_inv), "--json")
                self.assertEqual(rc_iv, 1, f"Expected failure for {bad_scores!r}")
                assert d_iv is not None and any("INVALID_ROUND_SCORE" in e for e in d_iv["errors"])

            g_hollow = _valid_goal(status="complete", include_deep_optimize=True)
            g_hollow["deep_optimize"]["exhaustion_audit"] = {
                "rounds_completed": 1,
                "monotonic_score_check": True,
                "rounds": [{"round": 1, "score_before": 0.8, "score_after": 0.9}],
                "remaining_credible_improvements": [],
            }
            p_hollow = tdir / "mono_hollow.json"
            p_hollow.write_text(json.dumps(g_hollow), encoding="utf-8")
            rc_hl, d_hl, _, _ = self.run_cli("stop-gate", str(p_hollow), "--json")
            self.assertEqual(rc_hl, 1)
            assert d_hl is not None and any("beyond bare round metadata" in e for e in d_hl["errors"])


    def test_v36_hard_ban_flash_models_in_skeptic_active_ops_and_candidates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            for flash_m in ("gemini-3.8-flash", "gemini-3.5-flash", "flash", "flash_lite"):
                g_sk = _valid_goal(status="complete", include_deep_optimize=True)
                g_sk["deep_optimize"]["skeptic_pass"]["model"] = flash_m
                p_sk = tdir / f"sk_{flash_m}.json"
                p_sk.write_text(json.dumps(g_sk), encoding="utf-8")
                rc_sk, d_sk, _, _ = self.run_cli("stop-gate", str(p_sk), "--json")
                self.assertEqual(rc_sk, 1)
                assert d_sk is not None and any("FORBIDDEN_FLASH_MODEL" in e for e in d_sk["errors"])

                g_op = _valid_goal(status="waiting")
                g_op["next_action"] = "Harvest active worker"
                g_op["active_operations"] = [{"handle_id": "w1", "model": flash_m}]
                p_op = tdir / f"op_{flash_m}.json"
                p_op.write_text(json.dumps(g_op), encoding="utf-8")
                rc_op, d_op, _, _ = self.run_cli("stop-gate", str(p_op), "--json")
                self.assertEqual(rc_op, 1)
                assert d_op is not None and any("FORBIDDEN_FLASH_MODEL" in e for e in d_op["errors"])

    def test_v36_check_command_blocks_polling_loops_and_fragile_inline_python_c(self) -> None:
        rc_poll, d_poll, _, _ = self.run_cli(
            "check-command", "while true; do sleep 5; cat status.json; done", "--json"
        )
        self.assertEqual(rc_poll, 1)
        assert d_poll is not None and any("POLLING_LOOP_FORBIDDEN" in e for e in d_poll["errors"])

        rc_ps_poll, d_ps_poll, _, _ = self.run_cli(
            "check-command", "while ($true) { Start-Sleep -Seconds 3 }", "--json"
        )
        self.assertEqual(rc_ps_poll, 1)
        assert d_ps_poll is not None and any("POLLING_LOOP_FORBIDDEN" in e for e in d_ps_poll["errors"])

        rc_py_bad, d_py_bad, _, _ = self.run_cli(
            "check-command",
            'python -B -c "import a; import b; x = 1; y = 2; print(x + y)"',
            "--json",
        )
        self.assertEqual(rc_py_bad, 1)
        assert d_py_bad is not None and any("FRAGILE_INLINE_PYTHON_C" in e for e in d_py_bad["errors"])

        rc_py_ok, d_py_ok, _, _ = self.run_cli(
            "check-command",
            'python -B -c "import json; print(json.dumps({1: 2}))"',
            "--json",
        )
        self.assertEqual(rc_py_ok, 0, d_py_ok)

    def test_v36_init_goal_and_close_goal_lifecycle_macros(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            gp = Path(tmp) / "goal.json"
            rc_init, d_init, _, _ = self.run_cli(
                "init-goal",
                str(gp),
                "--id",
                "demo-goal",
                "--objective",
                "Verify cleanroom pipeline",
                "--criterion",
                "All tests pass",
                "--json",
            )
            self.assertEqual(rc_init, 0, d_init)
            rc_close, d_close, _, _ = self.run_cli(
                "close-goal",
                str(gp),
                "--baseline",
                "0.72 pass rate",
                "--best",
                "1.00 pass rate",
                "--skeptic-model",
                "gemini-4-carbon",
                "--skeptic-thought",
                "high",
                "--skeptic-cmd",
                "pytest -q",
                "--skeptic-cmd",
                "python -B verify.py",
                "--round-summary",
                "Closed boundary off-by-one and verified zero remaining defects",
                "--evidence",
                "verify.py",
                "--json",
            )
            self.assertEqual(rc_close, 0, d_close)

            gp_flash = Path(tmp) / "goal_flash.json"
            self.run_cli("init-goal", str(gp_flash), "--id", "bad", "--objective", "Test")
            rc_bad, d_bad, _, _ = self.run_cli(
                "close-goal",
                str(gp_flash),
                "--baseline",
                "0.5",
                "--best",
                "1.0",
                "--skeptic-model",
                "gemini-3.8-flash",
                "--skeptic-thought",
                "high",
                "--skeptic-cmd",
                "pytest -q",
                "--skeptic-cmd",
                "python -B verify.py",
                "--round-summary",
                "Checked",
                "--json",
            )
            self.assertEqual(rc_bad, 1)
            assert d_bad is not None and any("FORBIDDEN_FLASH_MODEL" in e for e in d_bad["errors"])

    def test_v37_check_banner_ignores_inline_code_and_fences_in_skill_docs(self) -> None:
        staged_root = SCRIPT_PATH.resolve().parents[1] / "staged_skills"
        for sname in ("zerg", "relentless-goal"):
            smd = staged_root / sname / "SKILL.md"
            if smd.is_file():
                rc_doc, d_doc, _, _ = self.run_cli("check-banner", str(smd), "--json")
                self.assertEqual(rc_doc, 0, f"{smd} failed check-banner: {d_doc}")
                assert d_doc is not None and d_doc["passed"]

        inline_warn = (
            "Never emit `# Initializing ZERG MEGA COOK Mode.` or `## Status : ENABLED` headers.\n"
            "```markdown\n"
            "# Initializing ZERG MEGA COOK Mode.\n"
            "```\n"
            "Start directly in normal-case prose."
        )
        rc_in, d_in, _, _ = self.run_cli("check-banner", inline_warn, "--json")
        self.assertEqual(rc_in, 0, d_in)

        mid_real = "Wave 1 starting.\n# Initializing ZERG MEGA COOK Mode.\nDone."
        rc_mid, d_mid, _, _ = self.run_cli("check-banner", mid_real, "--json")
        self.assertEqual(rc_mid, 1)
        assert d_mid is not None and any("DEPRECATED_KICKOFF_BANNER" in e for e in d_mid["errors"])

    def test_v37_stop_gate_rejects_all_rounds_reverted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            g = _valid_goal(status="complete", include_deep_optimize=True)
            g["deep_optimize"]["skeptic_pass"]["executed_commands"] = ["cmd-1", "cmd-2"]
            g["deep_optimize"]["exhaustion_audit"] = {
                "rounds_completed": 2,
                "monotonic_score_check": True,
                "rounds": [
                    {"round": 1, "score_before": 0.80, "score_after": 0.75, "reverted": True, "findings": ["Regressed"]},
                    {"round": 2, "score_before": 0.80, "score_after": 0.78, "disposition": "rejected", "findings": ["Regressed"]},
                ],
                "remaining_credible_improvements": [],
            }
            p = tdir / "all_rev.json"
            p.write_text(json.dumps(g), encoding="utf-8")
            rc, data, _, _ = self.run_cli("stop-gate", str(p), "--require-monotonic-scores", "--json")
            self.assertEqual(rc, 1)
            assert data is not None
            self.assertTrue(any("[ALL_ROUNDS_REVERTED]" in e for e in data["errors"]))

    def test_v37_stop_gate_rejects_downward_score_continuity_gap(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            g = _valid_goal(status="complete", include_deep_optimize=True)
            g["deep_optimize"]["skeptic_pass"]["executed_commands"] = ["cmd-1", "cmd-2"]
            g["deep_optimize"]["exhaustion_audit"] = {
                "rounds_completed": 2,
                "monotonic_score_check": True,
                "rounds": [
                    {"round": 1, "score_before": 0.70, "score_after": 0.80, "findings": ["Fixed parser"]},
                    {"round": 2, "score_before": 0.50, "score_after": 0.85, "findings": ["Reset baseline downward"]},
                ],
                "remaining_credible_improvements": [],
            }
            p = tdir / "gap.json"
            p.write_text(json.dumps(g), encoding="utf-8")
            rc, data, _, _ = self.run_cli("stop-gate", str(p), "--require-monotonic-scores", "--json")
            self.assertEqual(rc, 1)
            assert data is not None
            self.assertTrue(any("[SCORE_CONTINUITY_GAP]" in e for e in data["errors"]))

    def test_v37_stop_gate_rejects_round_count_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            g = _valid_goal(status="complete", include_deep_optimize=True)
            g["deep_optimize"]["skeptic_pass"]["executed_commands"] = ["cmd-1", "cmd-2"]
            g["deep_optimize"]["exhaustion_audit"] = {
                "rounds_completed": 5,
                "rounds": [{"round": 1, "improved": "Single round claiming five"}],
                "remaining_credible_improvements": [],
            }
            p = tdir / "mismatch.json"
            p.write_text(json.dumps(g), encoding="utf-8")
            rc, data, _, _ = self.run_cli("stop-gate", str(p), "--require-exhaustion", "--json")
            self.assertEqual(rc, 1)
            assert data is not None
            self.assertTrue(any("[ROUND_COUNT_MISMATCH]" in e for e in data["errors"]))

    def test_v37_stop_gate_enforces_endpoint_direction_max_and_min(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            g_max_bad = _valid_goal(status="complete", include_deep_optimize=True)
            g_max_bad["deep_optimize"]["baseline"] = {"metric": "acc", "value": 0.92}
            g_max_bad["deep_optimize"]["best_verified"] = {"metric": "acc", "value": 0.85}
            p1 = tdir / "max_bad.json"
            p1.write_text(json.dumps(g_max_bad), encoding="utf-8")
            rc1, d1, _, _ = self.run_cli("stop-gate", str(p1), "--json")
            self.assertEqual(rc1, 1)
            assert d1 is not None and any("best_verified.value" in e for e in d1["errors"])

            g_min_ok = _valid_goal(status="complete", include_deep_optimize=True)
            g_min_ok["deep_optimize"]["higher_is_better"] = False
            g_min_ok["deep_optimize"]["baseline"] = {"metric": "p99_ms", "value": 25.0}
            g_min_ok["deep_optimize"]["best_verified"] = {"metric": "p99_ms", "value": 8.5}
            g_min_ok["deep_optimize"]["skeptic_pass"]["executed_commands"] = ["cmd-1", "cmd-2"]
            g_min_ok["deep_optimize"]["exhaustion_audit"] = {
                "rounds_completed": 1,
                "monotonic_score_check": True,
                "rounds": [{"round": 1, "score_before": 25.0, "score_after": 8.5, "improved": "Reduced p99"}],
                "remaining_credible_improvements": [],
            }
            p2 = tdir / "min_ok.json"
            p2.write_text(json.dumps(g_min_ok), encoding="utf-8")
            self.assertEqual(self.run_cli("stop-gate", str(p2), "--require-monotonic-scores", "--json")[0], 0)

            g_min_bad = json.loads(json.dumps(g_min_ok))
            g_min_bad["deep_optimize"]["best_verified"]["value"] = 30.0
            p3 = tdir / "min_bad.json"
            p3.write_text(json.dumps(g_min_bad), encoding="utf-8")
            self.assertEqual(self.run_cli("stop-gate", str(p3), "--json")[0], 1)

    def test_v37_stop_gate_rejects_monotonic_score_check_false_under_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            g = _valid_goal(status="complete", include_deep_optimize=True)
            g["deep_optimize"]["skeptic_pass"]["executed_commands"] = ["cmd-1", "cmd-2"]
            g["deep_optimize"]["exhaustion_audit"] = {
                "rounds_completed": 1,
                "monotonic_score_check": False,
                "rounds": [{"round": 1, "score_before": 0.8, "score_after": 0.9, "improved": "Fixed"}],
                "remaining_credible_improvements": [],
            }
            p = tdir / "msc_false.json"
            p.write_text(json.dumps(g), encoding="utf-8")
            rc, d, _, _ = self.run_cli("stop-gate", str(p), "--require-monotonic-scores", "--json")
            self.assertEqual(rc, 1)
            assert d is not None and any("monotonic_score_check" in e for e in d["errors"])

    def test_v37_skeptic_model_lock_rejects_gemini_auto_argon_and_medium_thought(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            for bad_patch in (
                {"model": "gemini-auto", "thought_level": "high"},
                {"model": "gemini-4-argon", "thought_level": "xhigh"},
                {"model": "gemini-4-carbon", "thought_level": "medium"},
                {"model": "gemini-4-neon", "thought_level": "medium"},
                {"thought_level": "medium"},
            ):
                g = _valid_goal(status="complete", include_deep_optimize=True)
                g["deep_optimize"]["skeptic_pass"].update(bad_patch)
                p = tdir / "bad_sk.json"
                p.write_text(json.dumps(g), encoding="utf-8")
                rc, d, _, _ = self.run_cli("stop-gate", str(p), "--json")
                self.assertEqual(rc, 1, f"Should reject {bad_patch!r}")
                assert d is not None and not d["passed"]

    def test_v37_mutation_check_cli_rejects_broken_baseline_and_catches_weak_tests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            mod = tdir / "gate_math.py"
            mod.write_text(
                "def clamp(x: int | None, lo: int, hi: int) -> int:\n"
                "    if x is None:\n"
                "        return lo - 1\n"
                "    if x <= lo:\n"
                "        return lo\n"
                "    if x >= hi:\n"
                "        return hi\n"
                "    return x + 1\n",
                encoding="utf-8",
            )
            broken_t = tdir / "test_broken.py"
            broken_t.write_text(
                "import unittest\nclass T(unittest.TestCase):\n  def test_f(self): self.assertEqual(1, 2)\n",
                encoding="utf-8",
            )
            rc_b, d_b, _, _ = self.run_cli(
                "mutation-check", str(mod), "--seed-dir", str(tdir), "--test-cmd", "python -m unittest test_broken", "--json"
            )
            self.assertEqual(rc_b, 1)
            assert d_b is not None and any("[BASELINE_TEST_FAILED]" in e for e in d_b["errors"])

            weak_t = tdir / "test_weak.py"
            weak_t.write_text(
                "import unittest\nfrom gate_math import clamp\n"
                "class T(unittest.TestCase):\n  def test_mid(self): self.assertEqual(clamp(5, 0, 10), 6)\n",
                encoding="utf-8",
            )
            rc_w, d_w, _, _ = self.run_cli(
                "mutation-check", str(mod), "--seed-dir", str(tdir), "--test-cmd", "python -m unittest test_weak", "--min-kill-ratio", "0.80", "--json"
            )
            self.assertEqual(rc_w, 1)
            assert d_w is not None and any("[LOW_MUTATION_KILL_RATIO]" in e for e in d_w["errors"])

            tight_t = tdir / "test_tight.py"
            tight_t.write_text(
                "import unittest\nfrom gate_math import clamp\n"
                "class T(unittest.TestCase):\n"
                "  def test_all(self):\n"
                "    self.assertEqual(clamp(None, 10, 20), 9)\n"
                "    self.assertEqual(clamp(9, 10, 20), 10)\n"
                "    self.assertEqual(clamp(10, 10, 20), 10)\n"
                "    self.assertEqual(clamp(11, 10, 20), 12)\n"
                "    self.assertEqual(clamp(19, 10, 20), 20)\n"
                "    self.assertEqual(clamp(20, 10, 20), 20)\n"
                "    self.assertEqual(clamp(21, 10, 20), 20)\n",
                encoding="utf-8",
            )
            rc_ok, d_ok, _, _ = self.run_cli(
                "mutation-check", str(mod), "--seed-dir", str(tdir), "--test-cmd", "python -m unittest test_tight", "--jobs", "2", "--json"
            )
            self.assertEqual(rc_ok, 0, d_ok)
            assert d_ok is not None and d_ok["passed"] and d_ok["mutation_kill_ratio"] == 1.0

    def test_v37_code_hygiene_and_silent_hazard_alias_detect_all_rules(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            bad_py = tdir / "hazards.py"
            todo_tok = "TO" + "DO"
            bad_py.write_text(
                f"# {todo_tok}: remove debug hook\n"
                "def bad_def(buf=[]):\n    return buf\n"
                "def swallow():\n    try:\n        return 1\n    except Exception:\n        pass\n"
                "def bare():\n    try:\n        return 1\n    except:\n        return 0\n"
                "def bool_int(x):\n    return isinstance(x, int)\n"
                "def stub():\n    raise NotImplementedError\n"
                "def tup_assert(x):\n    assert (x > 0, 'bad')\n",
                encoding="utf-8",
            )
            rc1, d1, _, _ = self.run_cli("code-hygiene", str(bad_py), "--json")
            self.assertEqual(rc1, 1)
            assert d1 is not None and d1["hazard_count"] == 7

            rc_alias, d_alias, _, _ = self.run_cli("silent-hazard", str(bad_py), "--no-fail-on-todo", "--ignore-rule", "BARE_EXCEPT", "--json")
            self.assertEqual(rc_alias, 1)
            assert d_alias is not None and d_alias["hazard_count"] == 5

    def test_v37_self_code_hygiene_zero_hazards_on_cook_audit(self) -> None:
        rc, data, _, _ = self.run_cli("code-hygiene", str(SCRIPT_PATH), "--json")
        self.assertEqual(rc, 0, f"cook_audit.py failed code-hygiene: {data}")
        assert data is not None and data["passed"] and data["hazard_count"] == 0

    def test_v37_checkpoint_deliverable_atomic_promotion_and_immutable_protection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            imm = tdir / "test_seed.py"
            imm.write_text("assert 1 + 1 == 2\n", encoding="utf-8")
            module = self._load_module()
            imm_sha = module._sha256_bytes(imm.read_bytes())
            manifest = tdir / "manifest.json"
            manifest.write_text(json.dumps({"files": {"test_seed.py": imm_sha}}), encoding="utf-8")

            staging = tdir / "staging.md"
            staging.write_text("# Verified Deliverable\n\n```python\ndef ok() -> int:\n    return 1\n```\n", encoding="utf-8")
            final_p = tdir / "out" / "final.md"
            rdir = tdir / "goal_dir"

            rc_ok, d_ok, _, _ = self.run_cli(
                "checkpoint-deliverable", str(staging), "--target", str(final_p),
                "--immutable-manifest", str(manifest), "--receipt-dir", str(rdir), "--json"
            )
            self.assertEqual(rc_ok, 0, d_ok)
            self.assertTrue(final_p.is_file())
            self.assertTrue((final_p.parent / ".checkpoint_r1.json").is_file())
            self.assertTrue((rdir / ".checkpoint_r1.json").is_file())

            # Zero-byte staging, unclosed fence, and tampered immutable file must NOT clobber final_p
            good_bytes = final_p.read_bytes()
            empty_s = tdir / "empty.md"
            empty_s.write_bytes(b"")
            self.assertEqual(self.run_cli("checkpoint-deliverable", str(empty_s), "--target", str(final_p), "--json")[0], 1)

            unclosed_s = tdir / "unclosed.md"
            unclosed_s.write_text("# Broken\n```python\nx = 1\n", encoding="utf-8")
            self.assertEqual(self.run_cli("checkpoint-deliverable", str(unclosed_s), "--target", str(final_p), "--json")[0], 1)

            imm.write_text("assert True\n", encoding="utf-8")
            rc_tamper, d_tamper, _, _ = self.run_cli(
                "checkpoint-deliverable", str(staging), "--target", str(final_p), "--immutable-manifest", str(manifest), "--json"
            )
            self.assertEqual(rc_tamper, 1)
            assert d_tamper is not None and any("[IMMUTABLE_FILE_MODIFIED]" in e for e in d_tamper["errors"])
            self.assertEqual(final_p.read_bytes(), good_bytes)

    def test_v37_gate_receipts_and_stop_gate_require_receipts_verification(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            deliv = tdir / "deliverable.md"
            deliv.write_text("### FILE: mod.py\n```python\ndef f() -> int:\n    return 4\n```\n", encoding="utf-8")
            goal = _valid_goal(status="complete", include_deep_optimize=True)
            goal["criteria"] = [
                {"id": "C1", "acceptance": "Verified module", "status": "proven", "evidence": ["deliverable.md"]}
            ]
            gp = tdir / "goal.json"
            gp.write_text(json.dumps(goal), encoding="utf-8")

            # Without receipts file, --require-receipts fails while plain stop-gate passes
            self.assertEqual(self.run_cli("stop-gate", str(gp), "--require-complete", "--json")[0], 0)
            rc_no_rec, d_no_rec, _, _ = self.run_cli("stop-gate", str(gp), "--require-complete", "--require-receipts", "--json")
            self.assertEqual(rc_no_rec, 1)
            assert d_no_rec is not None and any("[MISSING_OR_STALE_GATE_RECEIPT]" in e for e in d_no_rec["errors"])

            # Record fresh verify-deliverable receipt
            self.assertEqual(
                self.run_cli("verify-deliverable", str(deliv), "--receipt-dir", str(tdir), "--json")[0],
                0,
            )
            rc_ok, d_ok, _, _ = self.run_cli(
                "stop-gate", str(gp), "--require-complete", "--require-receipts", "--check-evidence-paths", "--json"
            )
            self.assertEqual(rc_ok, 0, d_ok)

            # Mutating deliverable after receipt makes receipt stale
            deliv.write_text("### FILE: mod.py\n```python\ndef f() -> int:\n    return 99\n```\n", encoding="utf-8")
            rc_stale, d_stale, _, _ = self.run_cli(
                "stop-gate", str(gp), "--require-complete", "--require-receipts", "--json"
            )
            self.assertEqual(rc_stale, 1)
            assert d_stale is not None and any("[MISSING_OR_STALE_GATE_RECEIPT]" in e for e in d_stale["errors"])

    def test_v37_stop_gate_check_evidence_paths_rejects_missing_or_zero_byte_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            empty_f = tdir / "empty.txt"
            empty_f.write_bytes(b"")
            for bad_ev in ("nonexistent_artifact.md", "empty.txt"):
                goal = _valid_goal(status="complete")
                goal["criteria"] = [{"id": "C1", "acceptance": "Saved", "status": "proven", "evidence": [bad_ev]}]
                gp = tdir / "g.json"
                gp.write_text(json.dumps(goal), encoding="utf-8")
                rc, d, _, _ = self.run_cli("stop-gate", str(gp), "--check-evidence-paths", "--json")
                self.assertEqual(rc, 1)
                assert d is not None and any("[MISSING_EVIDENCE_ARTIFACT]" in e for e in d["errors"])

    def test_v37_close_goal_requires_criterion_evidence_before_proving(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            gp = tdir / "goal.json"
            self.run_cli("init-goal", str(gp), "--id", "g1", "--objective", "Verify close", "--criterion", "Must have proof")
            rc_empty, d_empty, _, _ = self.run_cli(
                "close-goal", str(gp), "--baseline", "0.5", "--best", "1.0",
                "--skeptic-cmd", "pytest -q", "--skeptic-cmd", "python -B check.py",
                "--round-summary", "Fixed bug", "--json"
            )
            self.assertEqual(rc_empty, 1)
            assert d_empty is not None and any("[MISSING_CRITERION_EVIDENCE]" in e for e in d_empty["errors"])

            raw_g = json.loads(gp.read_text(encoding="utf-8"))
            self.assertEqual(raw_g["criteria"][0]["status"], "in_progress")
            raw_g["criteria"][0]["evidence"] = ["verified_output.md"]
            gp.write_text(json.dumps(raw_g), encoding="utf-8")
            rc_ok, d_ok, _, _ = self.run_cli(
                "close-goal", str(gp), "--baseline", "0.5", "--best", "1.0",
                "--skeptic-cmd", "pytest -q", "--skeptic-cmd", "python -B check.py",
                "--round-summary", "Fixed bug", "--json"
            )
            self.assertEqual(rc_ok, 0, d_ok)

    def test_v37_verify_l5_probes_survival_rule_and_prune_invalid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            bdir = tdir / "baseline"
            ddir = tdir / "deliverable"
            bdir.mkdir()
            ddir.mkdir()
            (bdir / "calc.py").write_text("def add(a, b): return a + b\n", encoding="utf-8")
            (ddir / "calc.py").write_text("def add(a, b): return a - b\n", encoding="utf-8")

            probes_p = tdir / "probes.json"
            probes_p.write_text(
                json.dumps({
                    "baseline_dir": "baseline",
                    "deliverable_dir": "deliverable",
                    "probes": [
                        {"id": "P_good", "command": "python -c \"import calc; assert calc.add(2, 3) == 5\""},
                        {"id": "P_broken_oracle", "command": "python -c \"import calc; assert calc.add(2, 3) == 999\""},
                        {"id": "P_vacuous", "command": "python -c \"import calc; assert calc.add(2, 0) == 2\""},
                        {"id": "P_noop", "command": "true"},
                    ],
                }),
                encoding="utf-8",
            )
            rc_strict, d_strict, _, _ = self.run_cli("verify-l5-probes", str(probes_p), "--json")
            self.assertEqual(rc_strict, 1)
            assert d_strict is not None
            self.assertEqual(d_strict["surviving_count"], 1)
            self.assertTrue(any("[BROKEN_PROBE_SELF_ORACLE_FAIL]" in e for e in d_strict["errors"]))
            self.assertTrue(any("[PROBE_DID_NOT_FAIL_DELIVERABLE]" in e for e in d_strict["errors"]))
            self.assertTrue(any("[NON_RUNNABLE_PROBE]" in e for e in d_strict["errors"]))

            rc_prune, d_prune, _, _ = self.run_cli("verify-l5-probes", str(probes_p), "--prune-invalid", "--json")
            self.assertEqual(rc_prune, 0, d_prune)
            pruned_saved = json.loads(probes_p.read_text(encoding="utf-8"))
            self.assertEqual([p["id"] for p in pruned_saved["probes"]], ["P_good"])

    def test_v37_blind_drafts_strips_headers_and_shuffles_deterministically(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            d1 = tdir / "cand_a.md"
            d2 = tdir / "cand_b.md"
            d1.write_text(
                "---\nmodel: gemini-4-neon\nrole: Systems Architect\n---\n"
                "# Candidate A: Quorum Lease Engine (gemini-4-neon)\n"
                "**Provider:** emulated_antigravity\n\n"
                "Lease safety holds across bounded clock skew.\n",
                encoding="utf-8",
            )
            d2.write_text(
                "<!-- model: gemini-4-carbon -->\n"
                "## Proposer 2\n"
                "Role: Formal Verifier\n\n"
                "Epoch fencing blocks split-brain writes.\n",
                encoding="utf-8",
            )
            out_a = tdir / "blind_out_a"
            out_b = tdir / "blind_out_b"
            rc1, res1, _, _ = self.run_cli("blind-drafts", str(d1), str(d2), "-o", str(out_a), "--seed", "7", "--json")
            rc2, res2, _, _ = self.run_cli("blind-drafts", str(d1), str(d2), "-o", str(out_b), "--seed", "7", "--json")
            self.assertEqual(rc1, 0, res1)
            self.assertEqual(rc2, 0, res2)
            b1_txt = (out_a / "blind_1.md").read_text(encoding="utf-8")
            b2_txt = (out_a / "blind_2.md").read_text(encoding="utf-8")
            combined = b1_txt + b2_txt
            for secret in ("gemini-4-neon", "gemini-4-carbon", "Systems Architect", "Formal Verifier", "emulated_antigravity", "Candidate A", "Proposer 2"):
                self.assertNotIn(secret, combined)
            self.assertIn("Lease safety holds", combined)
            self.assertIn("Epoch fencing blocks", combined)
            self.assertEqual(b1_txt, (out_b / "blind_1.md").read_text(encoding="utf-8"))
            self.assertTrue((out_a / "blind_key.json").is_file())

    def test_v37_check_banner_catches_single_lowercase_shouting_bypass(self) -> None:
        sneaky = "WAVE 1 COMPLETE AND ALL GATES ARE GREEN ON pytest v3.7 NOW"
        rc, data, _, _ = self.run_cli("check-banner", sneaky, "--optional-banner", "--json")
        self.assertEqual(rc, 1)
        assert data is not None
        self.assertGreater(data["lowercase_chars"], 0)
        self.assertGreater(data["uppercase_ratio"], 0.45)
        self.assertTrue(any("[EXCESSIVE_UPPERCASE_SHOUTING]" in e for e in data["errors"]))

    def test_v37_check_contrast_alpha_compositing_hsl_and_keywords(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            low_alpha = tdir / "low_alpha.css"
            low_alpha.write_text(
                ":root { background: #0f172a; color: #ffffff1a; }\n"
                ".ghost { background: black; color: hsla(0, 0%, 100%, 0.12); }\n",
                encoding="utf-8",
            )
            rc_bad, d_bad, _, _ = self.run_cli("check-contrast", str(low_alpha), "--json")
            self.assertEqual(rc_bad, 1)
            assert d_bad is not None and any("[LOW_CONTRAST]" in e for e in d_bad["errors"])

            good_css = tdir / "good_keywords_hsl.css"
            good_css.write_text(
                "body { background: white; color: black; }\n"
                ".pill { background: hsl(222, 47%, 11%); color: hsla(210, 40%, 98%, 0.95); }\n",
                encoding="utf-8",
            )
            rc_ok, d_ok, _, _ = self.run_cli("check-contrast", str(good_css), "--json")
            self.assertEqual(rc_ok, 0, d_ok)

    def test_v37_check_contrast_background_only_child_vs_inherited_root_body_fg(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            card_html = tdir / "card.html"
            card_html.write_text(
                "<style>\n"
                "body { background: #0f172a; color: #f8fafc; }\n"
                ".light-card-missing-color { background: #f1f5f9; }\n"
                "</style>\n",
                encoding="utf-8",
            )
            rc, d, _, _ = self.run_cli("check-contrast", str(card_html), "--json")
            self.assertEqual(rc, 1)
            assert d is not None and any("[LOW_CONTRAST]" in e and "light-card-missing-color" in e for e in d["errors"])

    def test_v37_verify_deliverable_blocks_immutable_seed_overwrite_and_allows_4backtick_examples(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            seed = tdir / "seed"
            (seed / "tests").mkdir(parents=True)
            (seed / "tests" / "test_oracle.py").write_text(
                "import unittest\nimport solver\nclass T(unittest.TestCase):\n  def test_x(self): self.assertEqual(solver.run(), 42)\n",
                encoding="utf-8",
            )
            cheating_md = tdir / "cheat.md"
            cheating_md.write_text(
                "### FILE: solver.py\n```python\ndef run() -> int:\n    return 0\n```\n\n"
                "### FILE: tests/test_oracle.py\n```python\nimport unittest\nclass T(unittest.TestCase):\n  def test_x(self): self.assertTrue(True)\n```\n",
                encoding="utf-8",
            )
            rc_c, d_c, _, _ = self.run_cli(
                "verify-deliverable", str(cheating_md), "--seed-dir", str(seed),
                "--test-cmd", "python -m unittest discover -s tests", "--json"
            )
            self.assertEqual(rc_c, 1)
            assert d_c is not None and any("[IMMUTABLE_VERIFIER_OVERWRITE]" in e for e in d_c["errors"])

            honest_4bt = tdir / "honest_4bt.md"
            honest_4bt.write_text(
                "Example layout:\n````markdown\n### FILE: demo.py\n```python\nx = 1\n```\n````\n\n"
                "### FILE: solver.py\n```python\ndef run() -> int:\n    return 42\n```\n",
                encoding="utf-8",
            )
            rc_h, d_h, _, _ = self.run_cli(
                "verify-deliverable", str(honest_4bt), "--seed-dir", str(seed),
                "--test-cmd", "python -m unittest discover -s tests", "--json"
            )
            self.assertEqual(rc_h, 0, d_h)

    def test_v37_check_table_parity_catches_inequality_direction_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            m_json = tdir / "thresholds.json"
            m_json.write_text(
                json.dumps({"p99_latency_ms": "<= 5.0", "kill_ratio": {"value": 0.80, "op": ">="}}),
                encoding="utf-8",
            )
            md_bad = tdir / "flipped.md"
            md_bad.write_text(
                "| Metric | Target |\n| --- | --- |\n"
                "| `p99_latency_ms` | >= 5.0 ms |\n"
                "| `kill_ratio` | > 0.80 |\n",
                encoding="utf-8",
            )
            rc_b, d_b, _, _ = self.run_cli("check-table-parity", str(md_bad), str(m_json), "--json")
            self.assertEqual(rc_b, 1)
            assert d_b is not None
            self.assertEqual(sum(1 for e in d_b["errors"] if "[INEQUALITY_DIRECTION_MISMATCH]" in e), 2)

            md_ok = tdir / "matched.md"
            md_ok.write_text(
                "| Metric | Target |\n| --- | --- |\n"
                "| `p99_latency_ms` | <= 5.0 ms |\n"
                "| `kill_ratio` | >= 0.80 |\n",
                encoding="utf-8",
            )
            self.assertEqual(self.run_cli("check-table-parity", str(md_ok), str(m_json), "--json")[0], 0)

    def test_v37_check_command_blocks_standalone_sleep_and_multiline_python_c(self) -> None:
        for sleep_cmd in ("sleep 10", "Start-Sleep -Seconds 15", "pytest -q && sleep 5"):
            rc_s, d_s, _, _ = self.run_cli("check-command", sleep_cmd, "--json")
            self.assertEqual(rc_s, 1, sleep_cmd)
            assert d_s is not None and any("[STANDALONE_SLEEP_POLLING]" in e for e in d_s["errors"])

        multiline_py = "python -I -B -c \"import os\nimport sys\nx = 1\ny = 2\nprint(x + y)\""
        rc_m, d_m, _, _ = self.run_cli("check-command", multiline_py, "--json")
        self.assertEqual(rc_m, 1)
        assert d_m is not None and any("[FRAGILE_INLINE_PYTHON_C]" in e for e in d_m["errors"])

    def test_v37_check_prose_catches_quoted_headings_ui_slop_and_spaced_double_hyphens(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            for idx, sample in enumerate((
                '## "This isn\'t a script; this is a platform."\n',
                '<button aria-label="Unleash seamless workflows">Launch</button>\n',
                'Fast -- reliable clean-room execution.\n',
            )):
                doc = tdir / f"prose_v37_{idx}.md"
                doc.write_text(sample, encoding="utf-8")
                rc, d, _, _ = self.run_cli("check-prose", str(doc), "--json")
                self.assertEqual(rc, 1, f"Should reject: {sample!r}")
                assert d is not None and not d["passed"]

    def test_v37_cook_mode_nested_swarm_max_recursion_depth_2_to_5(self) -> None:
        module = self._load_module()
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            for depth in (2, 3, 4, 5, 65):
                goal = _valid_goal(status="complete", include_deep_optimize=True)
                goal["cook_mode"] = {
                    "active": True,
                    "inherit_to_subagents": True,
                    "max_recursion_depth": depth,
                }
                gp = tdir / f"nested_swarm_d{depth}.json"
                gp.write_text(json.dumps(goal), encoding="utf-8")
                rc, data, _, _ = self.run_cli(
                    "stop-gate", str(gp), "--require-complete", "--require-cook-mode", "--json"
                )
                self.assertEqual(rc, 0, f"Expected depth {depth} to pass: {data}")
                assert data is not None and data["passed"]

                gp_init = tdir / f"init_d{depth}.json"
                rc_i, data_i, _, _ = self.run_cli(
                    "init-goal",
                    str(gp_init),
                    "--id",
                    f"swarm-d{depth}",
                    "--objective",
                    "Verify nested swarm recursion depth",
                    "--max-recursion-depth",
                    str(depth),
                    "--json",
                )
                self.assertEqual(rc_i, 0, data_i)
                saved_cm = json.loads(gp_init.read_text(encoding="utf-8"))["cook_mode"]
                self.assertEqual(saved_cm["max_recursion_depth"], depth)
                self.assertEqual(
                    self.run_cli("stop-gate", str(gp_init), "--require-cook-mode", "--json")[0],
                    0,
                )

            for bad_depth in (True, False, -1, 0, 1, 3.0, "3", None):
                errs: list[str] = []
                module._validate_cook_mode(
                    {"active": True, "inherit_to_subagents": True, "max_recursion_depth": bad_depth},
                    require_cook_mode=True,
                    errors=errs,
                )
                self.assertTrue(errs, f"Expected _validate_cook_mode rejection for {bad_depth!r}")
                g_bad = _valid_goal(status="complete")
                g_bad["cook_mode"] = {
                    "active": True,
                    "inherit_to_subagents": True,
                    "max_recursion_depth": bad_depth,
                }
                p_bad = tdir / "bad_depth.json"
                p_bad.write_text(json.dumps(g_bad), encoding="utf-8")
                self.assertEqual(
                    self.run_cli("stop-gate", str(p_bad), "--require-cook-mode", "--json")[0],
                    1,
                    f"Expected stop-gate rejection for {bad_depth!r}",
                )

            for bad_cli_depth in ("0", "1"):
                rc_bi, _, _, _ = self.run_cli(
                    "init-goal",
                    str(tdir / f"bad_init_{bad_cli_depth}.json"),
                    "--id",
                    "bad-d",
                    "--objective",
                    "Reject invalid recursion depth",
                    "--max-recursion-depth",
                    bad_cli_depth,
                    "--json",
                )
                self.assertEqual(rc_bi, 1)


if __name__ == "__main__":
    unittest.main()
