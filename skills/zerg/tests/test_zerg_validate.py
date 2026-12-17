#!/usr/bin/env python3
"""Comprehensive unittest suite for zerg_validate.py."""

from __future__ import annotations

import copy
import io
import json
from pathlib import Path
import subprocess
import sys
sys.dont_write_bytecode = True
import tempfile
import unittest
from contextlib import redirect_stdout

_HERE = Path(__file__).resolve().parent
_SCRIPTS_DIR = _HERE.parent / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import zerg_validate


def make_valid_dag() -> dict:
    return {
        "feature": "order-pipeline",
        "version": "2.0",
        "provider_lock": "emulated_antigravity",
        "topology": "dag_swarm",
        "immutable_harness_files": ["benchmarks/eval_harness.py"],
        "tasks": [
            {
                "id": "TASK-001",
                "title": "Define domain contracts",
                "phase": "foundation",
                "level": 1,
                "dependencies": [],
                "files": {
                    "create": ["src/domain/types.py"],
                    "modify": [],
                    "read": ["pyproject.toml", "docs/**/*.md"],
                },
                "context": "Define Order dataclass and protocols.",
                "verification": {"command": "python -m py_compile src/domain/types.py"},
                "consumers": ["TASK-002", "TASK-003"],
                "integration_test": "tests/integration/test_orders.py",
            },
            {
                "id": "TASK-002",
                "title": "Implement pricing engine",
                "phase": "core",
                "level": 2,
                "dependencies": ["TASK-001"],
                "files": {
                    "create": ["src/domain/pricing.py"],
                    "modify": [],
                    "read": ["src/domain/types.py"],
                },
                "context": "Compute totals and discounts cleanly.",
                "verification": {"command": "python -m unittest tests/test_pricing.py"},
                "consumers": ["TASK-004"],
                "integration_test": "TASK-004",
            },
            {
                "id": "TASK-003",
                "title": "Implement inventory adapter",
                "phase": "core",
                "level": 2,
                "dependencies": ["TASK-001"],
                "files": {
                    "create": [
                        "src/domain/inventory.py",
                        "tests/integration/test_orders.py",
                    ],
                    "modify": [],
                    "read": ["src/domain/types.py"],
                },
                "context": "Reserve stock units atomically.",
                "verification": {
                    "command": "python -m unittest tests/integration/test_orders.py"
                },
                "consumers": [],
                "integration_test": None,
            },
            {
                "id": "TASK-004",
                "title": "Wire barrel exports and integration tests",
                "phase": "integration",
                "level": 3,
                "dependencies": ["TASK-002", "TASK-003"],
                "files": {
                    "create": ["tests/integration/test_full_flow.py"],
                    "modify": ["src/domain/__init__.py"],
                    "read": ["src/domain/*.py"],
                },
                "context": "Export public API and verify end-to-end flow.",
                "verification": {
                    "command": "python -m unittest tests/integration/test_full_flow.py"
                },
                "consumers": [],
                "integration_test": None,
            },
            {
                "id": "TASK-999",
                "title": "L5 orphan wiring and skeptic verification",
                "phase": "quality-wiring",
                "level": 5,
                "dependencies": ["TASK-004"],
                "files": {
                    "create": [],
                    "modify": [],
                    "read": ["src/**/*.py", "tests/**/*.py"],
                },
                "context": "Run orphan scan and full regression test suite.",
                "verification": {
                    "command": "python zerg_validate.py orphans --root . --src src && python -m unittest discover"
                },
                "consumers": [],
                "integration_test": None,
            },
        ],
        "levels": {
            "1": {"name": "foundation", "tasks": ["TASK-001"], "parallel": True},
            "2": {
                "name": "core",
                "tasks": ["TASK-002", "TASK-003"],
                "parallel": True,
                "depends_on_levels": [1],
            },
            "3": {
                "name": "integration",
                "tasks": ["TASK-004"],
                "parallel": False,
                "depends_on_levels": [2],
            },
            "5": {
                "name": "quality-wiring",
                "tasks": ["TASK-999"],
                "parallel": False,
                "depends_on_levels": [3],
            },
        },
    }


def run_cli_inproc(args: list[str]) -> tuple[int, str]:
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = zerg_validate.main(args)
    return code, buf.getvalue()


class TestGraphValidation(unittest.TestCase):
    def test_01_valid_dag_passes_and_cli_json_exit_zero(self) -> None:
        dag = make_valid_dag()
        with tempfile.TemporaryDirectory() as tmp:
            graph_path = Path(tmp) / "task_graph.json"
            graph_path.write_text(json.dumps(dag), encoding="utf-8")
            code, out = run_cli_inproc(["graph", str(graph_path), "--json"])
            self.assertEqual(code, 0)
            parsed = json.loads(out)
            self.assertTrue(parsed["ok"])
            self.assertEqual(parsed["errors"], [])
            self.assertEqual(parsed["topology"], "dag_swarm")

    def test_02_omitted_topology_warns_and_invalid_topology_fails(self) -> None:
        dag = make_valid_dag()
        del dag["topology"]
        res = zerg_validate.validate_graph_data(dag)
        self.assertTrue(res["ok"])
        self.assertEqual(res["topology"], "dag_swarm")
        self.assertTrue(any("TOPOLOGY_DEFAULT" in w for w in res["warnings"]))

        bad = make_valid_dag()
        bad["topology"] = "free_for_all"
        bad_res = zerg_validate.validate_graph_data(bad)
        self.assertFalse(bad_res["ok"])
        self.assertTrue(any("INVALID_TOPOLOGY" in e for e in bad_res["errors"]))

    def test_03_provider_lock_and_unnormalized_provider_rejected(self) -> None:
        unnormalized = make_valid_dag()
        del unnormalized["provider_lock"]
        unnormalized["provider"] = "emulated_antigravity"
        res = zerg_validate.validate_graph_data(unnormalized)
        self.assertFalse(res["ok"])
        self.assertTrue(
            any("PROVIDER_LOCK_UNNORMALIZED" in e for e in res["errors"])
        )

        wrong_lock = make_valid_dag()
        wrong_lock["provider_lock"] = "claudeAgent"
        res2 = zerg_validate.validate_graph_data(wrong_lock)
        self.assertFalse(res2["ok"])
        self.assertTrue(any("PROVIDER_LOCK" in e for e in res2["errors"]))

    def test_04_level2_barrel_collision_rejected(self) -> None:
        dag = make_valid_dag()
        # Both TASK-002 and TASK-003 at level 2 touch the same barrel file via unnormalized paths
        dag["tasks"][1]["files"]["modify"].append("src/domain/__init__.py")
        dag["tasks"][2]["files"]["modify"].append("./src\\domain\\sub/../__init__.py")
        # Remove from level 3 just to isolate level 2 collision
        dag["tasks"][3]["files"]["modify"] = []
        res = zerg_validate.validate_graph_data(dag)
        self.assertFalse(res["ok"])
        self.assertTrue(
            any("FILE_OWNERSHIP_COLLISION" in e for e in res["errors"])
        )

        # Case-insensitive Windows/macOS collision (src/Foo.py vs src/foo.py) and ../ traversal
        case_dag = make_valid_dag()
        case_dag["tasks"][1]["files"]["create"] = ["src/domain/PricingEngine.py"]
        case_dag["tasks"][2]["files"]["create"] = ["src/domain/pricingengine.py", "tests/integration/test_orders.py"]
        res_case = zerg_validate.validate_graph_data(case_dag)
        self.assertFalse(res_case["ok"])
        self.assertTrue(any("FILE_OWNERSHIP_COLLISION" in e for e in res_case["errors"]))

        trav_dag = make_valid_dag()
        trav_dag["tasks"][1]["files"]["create"] = ["../outside_repo_escape.py"]
        res_trav = zerg_validate.validate_graph_data(trav_dag)
        self.assertFalse(res_trav["ok"])
        self.assertTrue(any("PATH_TRAVERSAL_VIOLATION" in e for e in res_trav["errors"]))

        no_ver_dag = make_valid_dag()
        no_ver_dag["tasks"][1]["verification"] = {"command": "   "}
        res_nover = zerg_validate.validate_graph_data(no_ver_dag)
        self.assertFalse(res_nover["ok"])
        self.assertTrue(any("MISSING_TASK_VERIFICATION" in e for e in res_nover["errors"]))

    def test_05_wildcard_globs_in_modify_and_create_rejected(self) -> None:
        for glob_path in ("src/domain/*.py", "src/domain/mod_?.py", "src/domain/part[12].py"):
            dag = make_valid_dag()
            dag["tasks"][1]["files"]["modify"] = [glob_path]
            res = zerg_validate.validate_graph_data(dag)
            self.assertFalse(res["ok"], f"Expected {glob_path} to fail")
            self.assertTrue(
                any("WILDCARD_IN_WRITE_FILES" in e for e in res["errors"])
            )

    def test_06_same_level_and_higher_level_dependencies_rejected(self) -> None:
        same_lvl = make_valid_dag()
        # TASK-003 (level 2) illegally depends on TASK-002 (also level 2)
        same_lvl["tasks"][2]["dependencies"].append("TASK-002")
        res = zerg_validate.validate_graph_data(same_lvl)
        self.assertFalse(res["ok"])
        self.assertTrue(
            any("DEPENDENCY_LEVEL_VIOLATION" in e for e in res["errors"])
        )

        higher_lvl = make_valid_dag()
        # TASK-001 (level 1) illegally depends on TASK-004 (level 3)
        higher_lvl["tasks"][0]["dependencies"] = ["TASK-004"]
        res2 = zerg_validate.validate_graph_data(higher_lvl)
        self.assertFalse(res2["ok"])
        self.assertTrue(
            any("DEPENDENCY_LEVEL_VIOLATION" in e for e in res2["errors"])
        )

    def test_07_dependency_cycle_and_duplicate_ids_rejected(self) -> None:
        cyclic = make_valid_dag()
        # Introduce cycle TASK-001 -> TASK-002 -> TASK-001
        cyclic["tasks"][0]["dependencies"] = ["TASK-002"]
        res = zerg_validate.validate_graph_data(cyclic)
        self.assertFalse(res["ok"])
        self.assertTrue(any("DEPENDENCY_CYCLE" in e for e in res["errors"]))

        dup = make_valid_dag()
        dup["tasks"].append(copy.deepcopy(dup["tasks"][0]))
        res_dup = zerg_validate.validate_graph_data(dup)
        self.assertFalse(res_dup["ok"])
        self.assertTrue(any("DUPLICATE_TASK_ID" in e for e in res_dup["errors"]))

    def test_08_levels_map_mismatch_rejected(self) -> None:
        dag = make_valid_dag()
        # Remove TASK-003 from levels['2']['tasks'] while TASK-003 still has level=2
        dag["levels"]["2"]["tasks"] = ["TASK-002"]
        res = zerg_validate.validate_graph_data(dag)
        self.assertFalse(res["ok"])
        self.assertTrue(
            any("UNLISTED_TASK_IN_LEVEL" in e for e in res["errors"])
        )

    def test_09_tournament_mode_isolated_candidates_and_immutable_harness(self) -> None:
        tourney = make_valid_dag()
        tourney["topology"] = "tournament"
        tourney["immutable_harness_files"] = [
            "benchmarks/eval_harness.py",
            "benchmarks/locked_*.py",
        ]
        tourney["levels"]["2"]["isolated_candidates"] = True
        # Both level-2 candidates compete on the exact same solver file
        tourney["tasks"][1]["files"]["create"] = ["src/domain/solver.py"]
        tourney["tasks"][2]["files"]["create"] = [
            "src/domain/solver.py",
            "tests/integration/test_orders.py",
        ]
        res_ok = zerg_validate.validate_graph_data(tourney)
        self.assertTrue(res_ok["ok"], f"Unexpected errors: {res_ok['errors']}")

        # Now have a tournament candidate tamper with an immutable harness file
        tampered = copy.deepcopy(tourney)
        tampered["tasks"][1]["files"]["modify"] = ["./benchmarks\\eval_harness.py"]
        res_bad = zerg_validate.validate_graph_data(tampered)
        self.assertFalse(res_bad["ok"])
        self.assertTrue(
            any("IMMUTABLE_HARNESS_VIOLATION" in e for e in res_bad["errors"])
        )

        # Wildcard immutable harness pattern check
        tampered_glob = copy.deepcopy(tourney)
        tampered_glob["tasks"][2]["files"]["modify"] = ["benchmarks/locked_suite.py"]
        res_bad_glob = zerg_validate.validate_graph_data(tampered_glob)
        self.assertFalse(res_bad_glob["ok"])
        self.assertTrue(
            any("IMMUTABLE_HARNESS_VIOLATION" in e for e in res_bad_glob["errors"])
        )

        # Pre-candidate level-1 harness-lock task may create (never modify) immutable_harness_files
        l1_lock = copy.deepcopy(tourney)
        l1_lock["tasks"][0]["phase"] = "harness-lock"
        l1_lock["tasks"][0]["files"]["create"].append("benchmarks/eval_harness.py")
        res_l1_ok = zerg_validate.validate_graph_data(l1_lock)
        self.assertTrue(res_l1_ok["ok"], f"Expected L1 harness-lock create to pass: {res_l1_ok['errors']}")

        l1_mod = copy.deepcopy(l1_lock)
        l1_mod["tasks"][0]["files"]["create"].remove("benchmarks/eval_harness.py")
        l1_mod["tasks"][0]["files"]["modify"].append("benchmarks/eval_harness.py")
        res_l1_mod = zerg_validate.validate_graph_data(l1_mod)
        self.assertFalse(res_l1_mod["ok"])
        self.assertTrue(
            any("IMMUTABLE_HARNESS_VIOLATION" in e for e in res_l1_mod["errors"])
        )

    def test_10_consumers_require_concrete_or_verified_downstream_integration_test(self) -> None:
        # Bare unknown symbolic task ID -> rejected
        bare = make_valid_dag()
        bare["tasks"][0]["integration_test"] = "TASK-GHOST"
        res_bare = zerg_validate.validate_graph_data(bare)
        self.assertFalse(res_bare["ok"])
        self.assertTrue(
            any("BARE_INTEGRATION_TEST_ID" in e for e in res_bare["errors"])
        )

        # Existing downstream task with empty verification.command -> rejected
        empty_cmd = make_valid_dag()
        empty_cmd["tasks"][3]["verification"]["command"] = "   "
        res_empty = zerg_validate.validate_graph_data(empty_cmd)
        self.assertFalse(res_empty["ok"])
        self.assertTrue(
            any("INTEGRATION_TEST_EMPTY_COMMAND" in e for e in res_empty["errors"])
        )

    def test_11_missing_l5_skeptic_and_worker_context_token_overflow(self) -> None:
        no_l5 = make_valid_dag()
        no_l5["tasks"][-1]["title"] = "Build final UI widget"
        no_l5["tasks"][-1]["phase"] = "ui"
        no_l5["tasks"][-1]["context"] = "Render button."
        res_no_l5 = zerg_validate.validate_graph_data(no_l5)
        self.assertFalse(res_no_l5["ok"])
        self.assertTrue(
            any("MISSING_L5_VERIFICATION" in e for e in res_no_l5["errors"])
        )

        bloated = make_valid_dag()
        bloated["tasks"][0]["context"] = "x" * 16004  # 16004 // 4 == 4001 > 4000
        res_bloated = zerg_validate.validate_graph_data(bloated)
        self.assertFalse(res_bloated["ok"])
        self.assertTrue(
            any("CONTEXT_TOKEN_LIMIT" in e for e in res_bloated["errors"])
        )


class TestDelegationValidation(unittest.TestCase):
    def test_12_valid_delegation_payloads_pass(self) -> None:
        payloads = [
            {
                "title": "L2 Worker A",
                "role": "implementation",
                "quality_mode": True,
                "target": {
                    "providerInstanceId": "emulated_antigravity",
                    "model": "gemini-4-carbon",
                    "options": {"thought_level": "high"},
                },
            },
            {
                "title": "Hard Architecture Proof",
                "role": "design",
                "quality_mode": True,
                "target": {
                    "providerInstanceId": "emulated_antigravity",
                    "model": "gemini-4-neon",
                    "options": {"thought_level": "xhigh"},
                },
            },
            {
                "title": "Subtle Concurrency Audit",
                "role": "review",
                "quality_mode": True,
                "target": {
                    "providerInstanceId": "emulated_antigravity",
                    "model": "gemini-4-hydrogen",
                    "options": {"thought_level": "xhigh"},
                },
            },
            {
                "title": "Fast Recon Scout",
                "role": "research",
                "quality_mode": True,
                "target": {
                    "providerInstanceId": "emulated_antigravity",
                    "model": "gemini-4-carbon",
                    "options": {"thought_level": "high"},
                },
            },
        ]
        with tempfile.TemporaryDirectory() as tmp:
            fpath = Path(tmp) / "payloads.json"
            fpath.write_text(json.dumps(payloads), encoding="utf-8")
            code, out = run_cli_inproc(["--json", "delegation", str(fpath)])
            self.assertEqual(code, 0)
            res = json.loads(out)
            self.assertTrue(res["ok"])
            self.assertEqual(res["payload_count"], 4)

    def test_13_metered_and_missing_providers_rejected(self) -> None:
        for forbidden in ("claudeAgent", "codex", "opencode", "antigravity"):
            payload = {
                "role": "implementation",
                "target": {
                    "providerInstanceId": forbidden,
                    "model": "gemini-4-carbon",
                    "options": {"thought_level": "high"},
                },
            }
            res = zerg_validate.validate_delegation_data(payload)
            self.assertFalse(res["ok"], f"Provider {forbidden} must fail")
            self.assertTrue(
                any("FORBIDDEN_METERED_PROVIDER" in e for e in res["errors"])
            )

        missing_target = {"title": "No target", "role": "implementation"}
        res_missing = zerg_validate.validate_delegation_data(missing_target)
        self.assertFalse(res_missing["ok"])
        self.assertTrue(any("MISSING_TARGET" in e for e in res_missing["errors"]))

    def test_14_missing_thought_level_rejected(self) -> None:
        no_options = {
            "role": "implementation",
            "target": {
                "providerInstanceId": "emulated_antigravity",
                "model": "gemini-4-carbon",
            },
        }
        res1 = zerg_validate.validate_delegation_data(no_options)
        self.assertFalse(res1["ok"])
        self.assertTrue(any("MISSING_THOUGHT_LEVEL" in e for e in res1["errors"]))

        empty_options = {
            "role": "implementation",
            "target": {
                "providerInstanceId": "emulated_antigravity",
                "model": "gemini-4-carbon",
                "options": {},
            },
        }
        res2 = zerg_validate.validate_delegation_data(empty_options)
        self.assertFalse(res2["ok"])
        self.assertTrue(any("MISSING_THOUGHT_LEVEL" in e for e in res2["errors"]))

    def test_15_invalid_xhigh_on_carbon_and_other_models_rejected(self) -> None:
        incompatible_models = (
            "gemini-4-carbon",
            "gemini-4-argon",
            "gemini-3.8-flash",
            "gemini-3.5-flash",
            "gemini-auto",
        )
        for model in incompatible_models:
            payload = {
                "role": "implementation",
                "target": {
                    "providerInstanceId": "emulated_antigravity",
                    "model": model,
                    "options": {"thought_level": "xhigh"},
                },
            }
            res = zerg_validate.validate_delegation_data(payload)
            self.assertFalse(res["ok"], f"xhigh on {model} must fail")
            self.assertTrue(
                any("INCOMPATIBLE_XHIGH_MODEL" in e for e in res["errors"])
            )

    def test_16_quality_mode_rejects_low_and_flash_for_non_research_roles(self) -> None:
        for role in ("implementation", "review", "design", "test"):
            low_payload = {
                "quality_mode": True,
                "role": role,
                "target": {
                    "providerInstanceId": "emulated_antigravity",
                    "model": "gemini-4-carbon",
                    "options": {"thought_level": "low"},
                },
            }
            res_low = zerg_validate.validate_delegation_data(low_payload)
            self.assertFalse(res_low["ok"])
            self.assertTrue(
                any("QUALITY_MODE_LOW_THOUGHT" in e for e in res_low["errors"])
            )

            flash_payload = {
                "quality_mode": True,
                "role": role,
                "target": {
                    "providerInstanceId": "emulated_antigravity",
                    "model": "gemini-3.8-flash",
                    "options": {"thought_level": "high"},
                },
            }
            res_flash = zerg_validate.validate_delegation_data(flash_payload)
            self.assertFalse(res_flash["ok"])
            self.assertTrue(
                any("QUALITY_MODE_FLASH_MODEL" in e for e in res_flash["errors"])
            )

        bad_model = {
            "role": "implementation",
            "target": {
                "providerInstanceId": "emulated_antigravity",
                "model": "claude-opus-4-6",
                "options": {"thought_level": "high"},
            },
        }
        res_bad_model = zerg_validate.validate_delegation_data(bad_model)
        self.assertFalse(res_bad_model["ok"])
        self.assertTrue(any("INVALID_EMULATED_MODEL" in e for e in res_bad_model["errors"]))

        bad_role = {
            "quality_mode": True,
            "role": "scout",
            "target": {
                "providerInstanceId": "emulated_antigravity",
                "model": "gemini-3.8-flash",
                "options": {"thought_level": "low"},
            },
        }
        res_bad_role = zerg_validate.validate_delegation_data(bad_role)
        self.assertFalse(res_bad_role["ok"])
        self.assertTrue(any("INVALID_DELEGATION_ROLE" in e for e in res_bad_role["errors"]))


class TestOrphanDetection(unittest.TestCase):
    def test_17_python_ast_orphan_detection_ignores_tests_and_benchmarks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src" / "pkg").mkdir(parents=True)
            (root / "tests").mkdir()
            (root / "benchmarks").mkdir()

            (root / "src" / "pkg" / "__init__.py").write_text("", encoding="utf-8")
            (root / "src" / "pkg" / "main.py").write_text(
                "from pkg.used_service import execute\nfrom . import rel_helper\n",
                encoding="utf-8",
            )
            (root / "src" / "pkg" / "used_service.py").write_text(
                "def execute():\n    return 42\n",
                encoding="utf-8",
            )
            (root / "src" / "pkg" / "rel_helper.py").write_text(
                "VALUE = 1\n",
                encoding="utf-8",
            )
            (root / "src" / "pkg" / "dead_orphan.py").write_text(
                "def unused():\n    return 0\n",
                encoding="utf-8",
            )
            # Imported ONLY by unit tests and benchmarks -> still an orphan in production!
            (root / "tests" / "test_dead.py").write_text(
                "from pkg.dead_orphan import unused\n",
                encoding="utf-8",
            )
            (root / "benchmarks" / "bench_dead.py").write_text(
                "import src.pkg.dead_orphan\n",
                encoding="utf-8",
            )

            code, out = run_cli_inproc(
                [
                    "orphans",
                    "--root",
                    str(root),
                    "--src",
                    "src",
                    "--entry",
                    "src/pkg/main.py",
                    "--json",
                ]
            )
            self.assertEqual(code, 1)
            parsed = json.loads(out)
            self.assertFalse(parsed["ok"])
            self.assertEqual(parsed["orphans"], ["src/pkg/dead_orphan.py"])

            # Wire dead_orphan into used_service -> exit code becomes 0
            (root / "src" / "pkg" / "used_service.py").write_text(
                "from .dead_orphan import unused\ndef execute():\n    return unused() + 42\n",
                encoding="utf-8",
            )
            code2, out2 = run_cli_inproc(
                [
                    "orphans",
                    "--root",
                    str(root),
                    "--src",
                    "src",
                    "--entry",
                    "src/pkg/main.py",
                    "--json",
                ]
            )
            self.assertEqual(code2, 0)
            self.assertTrue(json.loads(out2)["ok"])

    def test_18_ts_js_regex_orphan_detection_with_comments_and_nodenext_imports(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src" / "utils").mkdir(parents=True)

            (root / "src" / "server.ts").write_text(
                'const api = "https://example.com"; // keep string intact\n'
                'import { format } from "./utils/format.js";\n'
                '/* import { ghost } from "./utils/ghost"; */\n'
                '// import "./utils/ghost";\n',
                encoding="utf-8",
            )
            (root / "src" / "utils" / "format.ts").write_text(
                "export const format = (s: string) => s.trim();\n",
                encoding="utf-8",
            )
            (root / "src" / "utils" / "ghost.ts").write_text(
                "export const ghost = () => null;\n",
                encoding="utf-8",
            )
            (root / "src" / "utils" / "ghost.test.ts").write_text(
                'import { ghost } from "./ghost";\n',
                encoding="utf-8",
            )

            res = zerg_validate.find_orphan_modules(
                root, "src", entrypoints=["src/server.ts"]
            )
            self.assertFalse(res["ok"])
            self.assertEqual(res["orphans"], ["src/utils/ghost.ts"])


class TestWorktreePlan(unittest.TestCase):
    def _init_git_repo(self, repo_dir: Path) -> None:
        subprocess.run(["git", "init", str(repo_dir)], check=True, capture_output=True)
        (repo_dir / "README.md").write_text("# Demo\n", encoding="utf-8")
        subprocess.run(
            ["git", "-C", str(repo_dir), "add", "README.md"],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            [
                "git",
                "-C",
                str(repo_dir),
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.com",
                "-c",
                "commit.gpgsign=false",
                "commit",
                "-m",
                "Initial commit",
            ],
            check=True,
            capture_output=True,
        )

    def test_19_clean_worktree_plan(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "demo-repo"
            repo.mkdir()
            self._init_git_repo(repo)

            code, out = run_cli_inproc(
                ["worktree-plan", "--repo", str(repo), "--feature", "fast-parser"]
            )
            self.assertEqual(code, 0)
            plan = json.loads(out)
            self.assertTrue(plan["ok"])
            self.assertFalse(plan["dirty"])
            self.assertEqual(plan["protected_paths"], [])
            self.assertTrue(
                any("worktree add" in cmd and "zerg/fast-parser/staging" in cmd for cmd in plan["commands"])
            )

    def test_20_dirty_worktree_detection_and_protection_plan(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "dirty-repo"
            repo.mkdir()
            self._init_git_repo(repo)

            # Modify tracked file and create untracked user file
            (repo / "README.md").write_text("# Modified locally\n", encoding="utf-8")
            (repo / "notes_wip.txt").write_text("user scratch\n", encoding="utf-8")

            code, out = run_cli_inproc(
                [
                    "worktree-plan",
                    "--repo",
                    str(repo),
                    "--feature",
                    "safe-wave",
                    "--json",
                ]
            )
            self.assertEqual(code, 0)
            plan = json.loads(out)
            self.assertTrue(plan["dirty"])
            self.assertIn("README.md", plan["protected_paths"])
            self.assertIn("notes_wip.txt", plan["protected_paths"])
            self.assertIn("README.md", plan["tracked_dirty_paths"])
            self.assertIn("notes_wip.txt", plan["untracked_paths"])
            self.assertTrue(len(plan["staging_commands"]) >= 1)
            # Verify parent checkout files remain completely untouched
            self.assertEqual(
                (repo / "README.md").read_text(encoding="utf-8"),
                "# Modified locally\n",
            )
            self.assertEqual(
                (repo / "notes_wip.txt").read_text(encoding="utf-8"),
                "user scratch\n",
            )


class TestV31Hardening(unittest.TestCase):
    def _make_recursive_dag(self) -> dict:
        dag = make_valid_dag()
        dag["max_depth"] = 2
        dag["cook_mode_inherit"] = True
        dag["tasks"][1]["files"]["create"] = [
            "src/domain/pricing.py",
            "src/domain/tax_rules.py",
            "src/domain/rounding.py",
        ]
        dag["tasks"][1]["subtasks"] = ["TASK-002A", "TASK-002B", "TASK-002C"]
        dag["tasks"].extend(
            [
                {
                    "id": "TASK-002A",
                    "title": "Implement exact decimal tax rules",
                    "phase": "core",
                    "level": 2,
                    "depth": 2,
                    "parent_task_id": "TASK-002",
                    "sublevel": 1,
                    "inherit_cook_mode": True,
                    "dependencies": ["TASK-001"],
                    "files": {
                        "create": ["src/domain/tax_rules.py"],
                        "modify": [],
                        "read": ["src/domain/types.py"],
                    },
                    "context": "Preserve decimal precision invariants across tax brackets.",
                    "verification": {
                        "command": "python -m unittest tests/test_tax_rules.py"
                    },
                    "consumers": ["TASK-002C"],
                    "integration_test": "TASK-002C",
                },
                {
                    "id": "TASK-002B",
                    "title": "Implement deterministic banker rounding",
                    "phase": "core",
                    "level": 2,
                    "depth": 2,
                    "parent_task_id": "TASK-002",
                    "sublevel": 1,
                    "dependencies": ["TASK-001"],
                    "files": {
                        "create": ["src/domain/rounding.py"],
                        "modify": [],
                        "read": ["src/domain/types.py"],
                    },
                    "context": "Verify half-to-even rounding parity against reference values.",
                    "verification": {
                        "command": "python -m unittest tests/test_rounding.py"
                    },
                    "consumers": [],
                    "integration_test": None,
                },
                {
                    "id": "TASK-002C",
                    "title": "Compose pricing total calculator",
                    "phase": "core",
                    "level": 2,
                    "depth": 2,
                    "parent_task_id": "TASK-002",
                    "sublevel": 2,
                    "dependencies": ["TASK-002A", "TASK-002B"],
                    "files": {
                        "create": ["src/domain/pricing.py"],
                        "modify": ["src/domain/tax_rules.py"],
                        "read": ["src/domain/rounding.py"],
                    },
                    "context": "Combine tax and rounding invariants into pricing totals.",
                    "verification": {
                        "command": "python -m unittest tests/test_pricing.py"
                    },
                    "consumers": [],
                    "integration_test": None,
                },
            ]
        )
        return dag

    def test_21_valid_recursive_depth2_dag_and_cook_mode_inheritance(self) -> None:
        dag = self._make_recursive_dag()
        res = zerg_validate.validate_graph_data(dag)
        self.assertTrue(res["ok"], f"Unexpected errors: {res['errors']}")
        self.assertEqual(res["max_depth"], 2)

    def test_22_invalid_max_depth_and_depth_limit_exceeded(self) -> None:
        for bad_max in (0, -1, 6, True, False, "2"):
            dag = make_valid_dag()
            dag["max_depth"] = bad_max
            res = zerg_validate.validate_graph_data(dag)
            self.assertFalse(res["ok"], f"max_depth={bad_max!r} must fail")
            self.assertTrue(any("INVALID_MAX_DEPTH" in e for e in res["errors"]))

        exceed_default = make_valid_dag()
        exceed_default["tasks"][1]["depth"] = 2
        exceed_default["tasks"][1]["parent_task_id"] = "TASK-001"
        res_d1 = zerg_validate.validate_graph_data(exceed_default)
        self.assertFalse(res_d1["ok"])
        self.assertTrue(any("DEPTH_LIMIT_EXCEEDED" in e for e in res_d1["errors"]))

        exceed_d2 = self._make_recursive_dag()
        exceed_d2["tasks"][-1]["depth"] = 3
        res_d2 = zerg_validate.validate_graph_data(exceed_d2)
        self.assertFalse(res_d2["ok"])
        self.assertTrue(any("DEPTH_LIMIT_EXCEEDED" in e for e in res_d2["errors"]))

    def test_23_cook_mode_inheritance_violation_in_graph(self) -> None:
        dag = self._make_recursive_dag()
        dag["tasks"][-1]["inherit_cook_mode"] = False
        res = zerg_validate.validate_graph_data(dag)
        self.assertFalse(res["ok"])
        self.assertTrue(
            any("COOK_MODE_INHERITANCE_VIOLATION" in e for e in res["errors"])
        )

        dag_alt = make_valid_dag()
        dag_alt["inherit_cook_mode"] = True
        dag_alt["tasks"][0]["cook_mode_inherit"] = False
        res2 = zerg_validate.validate_graph_data(dag_alt)
        self.assertFalse(res2["ok"])
        self.assertTrue(
            any("COOK_MODE_INHERITANCE_VIOLATION" in e for e in res2["errors"])
        )

    def test_24_parent_task_id_and_leaf_cannot_spawn_invariants(self) -> None:
        bad_d1_parent = make_valid_dag()
        bad_d1_parent["tasks"][1]["parent_task_id"] = "TASK-001"
        res1 = zerg_validate.validate_graph_data(bad_d1_parent)
        self.assertFalse(res1["ok"])
        self.assertTrue(any("INVALID_PARENT_TASK" in e for e in res1["errors"]))

        bad_d2_parent = self._make_recursive_dag()
        bad_d2_parent["tasks"][-1]["parent_task_id"] = "TASK-002A"
        res2 = zerg_validate.validate_graph_data(bad_d2_parent)
        self.assertFalse(res2["ok"])
        self.assertTrue(any("INVALID_PARENT_TASK" in e for e in res2["errors"]))

        leaf_d1 = make_valid_dag()
        leaf_d1["tasks"][0]["subtasks"] = ["TASK-002"]
        res3 = zerg_validate.validate_graph_data(leaf_d1)
        self.assertFalse(res3["ok"])
        self.assertTrue(any("LEAF_CANNOT_SPAWN" in e for e in res3["errors"]))

        leaf_d2 = self._make_recursive_dag()
        leaf_d2["tasks"][-1]["subtasks"] = ["TASK-004"]
        res4 = zerg_validate.validate_graph_data(leaf_d2)
        self.assertFalse(res4["ok"])
        self.assertTrue(any("LEAF_CANNOT_SPAWN" in e for e in res4["errors"]))

    def test_25_l5_skeptic_depth_and_nested_tournament_forbidden(self) -> None:
        bad_l5 = self._make_recursive_dag()
        bad_l5["tasks"][4]["depth"] = 2
        bad_l5["tasks"][4]["parent_task_id"] = "TASK-004"
        res_l5 = zerg_validate.validate_graph_data(bad_l5)
        self.assertFalse(res_l5["ok"])
        self.assertTrue(
            any("L5_SKEPTIC_DEPTH_VIOLATION" in e for e in res_l5["errors"])
        )

        tourney = self._make_recursive_dag()
        tourney["topology"] = "tournament"
        tourney["levels"]["2"]["isolated_candidates"] = True
        res_nt = zerg_validate.validate_graph_data(tourney)
        self.assertFalse(res_nt["ok"])
        self.assertTrue(
            any("NESTED_TOURNAMENT_FORBIDDEN" in e for e in res_nt["errors"])
        )

    def test_26_child_write_escalation_and_subtask_ownership_collision(self) -> None:
        escalated = self._make_recursive_dag()
        escalated["tasks"][-1]["files"]["modify"].append("src/domain/unauthorized.py")
        res_esc = zerg_validate.validate_graph_data(escalated)
        self.assertFalse(res_esc["ok"])
        self.assertTrue(any("CHILD_WRITE_ESCALATION" in e for e in res_esc["errors"]))

        colliding = self._make_recursive_dag()
        colliding["tasks"][-2]["files"]["create"] = ["SRC/DOMAIN/TAX_RULES.PY"]
        res_col = zerg_validate.validate_graph_data(colliding)
        self.assertFalse(res_col["ok"])
        self.assertTrue(
            any("SUBTASK_OWNERSHIP_COLLISION" in e for e in res_col["errors"])
        )

        bad_subdep = self._make_recursive_dag()
        bad_subdep["tasks"][-3]["dependencies"].append("TASK-002B")
        res_sub = zerg_validate.validate_graph_data(bad_subdep)
        self.assertFalse(res_sub["ok"])
        self.assertTrue(
            any("SUBLEVEL_DEPENDENCY_VIOLATION" in e for e in res_sub["errors"])
        )

    def test_27_immutable_harness_zero_depth_dir_prefix_and_missing_candidates(self) -> None:
        bad_imm_type = make_valid_dag()
        bad_imm_type["levels"]["2"]["immutable_harness_files"] = "benchmarks/locked.py"
        res_type = zerg_validate.validate_graph_data(bad_imm_type)
        self.assertFalse(res_type["ok"])
        self.assertTrue(
            any("INVALID_IMMUTABLE_HARNESS" in e for e in res_type["errors"])
        )

        zero_depth = make_valid_dag()
        zero_depth["immutable_harness_files"] = ["tests/**/*.py", "locked_dir/"]
        zero_depth["tasks"][1]["files"]["modify"] = ["TESTS/root_test.py"]
        res_zd = zerg_validate.validate_graph_data(zero_depth)
        self.assertFalse(res_zd["ok"])
        self.assertTrue(
            any("IMMUTABLE_HARNESS_VIOLATION" in e for e in res_zd["errors"])
        )

        dir_pref = make_valid_dag()
        dir_pref["levels"]["2"]["immutable_harness_files"] = ["locked_oracle"]
        dir_pref["tasks"][1]["files"]["create"].append("LOCKED_ORACLE/sub/check.py")
        res_dp = zerg_validate.validate_graph_data(dir_pref)
        self.assertFalse(res_dp["ok"])
        self.assertTrue(
            any("IMMUTABLE_HARNESS_VIOLATION" in e for e in res_dp["errors"])
        )

        no_cand = make_valid_dag()
        no_cand["topology"] = "tournament"
        res_nc = zerg_validate.validate_graph_data(no_cand)
        self.assertFalse(res_nc["ok"])
        self.assertTrue(
            any("MISSING_TOURNAMENT_CANDIDATES" in e for e in res_nc["errors"])
        )

    def test_28_read_path_safety_same_task_overlap_and_cross_level_duplicate_create(self) -> None:
        for bad_read in ("../outside.md", "docs/**/../../secret.txt", "//server/share/data.json"):
            dag = make_valid_dag()
            dag["tasks"][0]["files"]["read"] = [bad_read]
            res = zerg_validate.validate_graph_data(dag)
            self.assertFalse(res["ok"], f"Expected {bad_read!r} in files.read to fail")
            self.assertTrue(
                any("PATH_TRAVERSAL_VIOLATION" in e for e in res["errors"])
            )

        same_overlap = make_valid_dag()
        same_overlap["tasks"][1]["files"]["modify"] = ["SRC/domain/Pricing.py"]
        res_ov = zerg_validate.validate_graph_data(same_overlap)
        self.assertFalse(res_ov["ok"])
        self.assertTrue(
            any("SAME_TASK_CREATE_MODIFY_OVERLAP" in e for e in res_ov["errors"])
        )

        dup_create = make_valid_dag()
        dup_create["tasks"][3]["files"]["create"].append("SRC/domain/types.py")
        res_dc = zerg_validate.validate_graph_data(dup_create)
        self.assertFalse(res_dc["ok"])
        self.assertTrue(
            any("CROSS_LEVEL_DUPLICATE_CREATE" in e for e in res_dc["errors"])
        )

    def test_29_depends_on_levels_and_consumer_ref_validation(self) -> None:
        for bad_dl in ([0], [-2], [4]):
            dag = make_valid_dag()
            dag["levels"]["5"]["depends_on_levels"] = bad_dl
            res = zerg_validate.validate_graph_data(dag)
            self.assertFalse(res["ok"], f"depends_on_levels={bad_dl} must fail")
            self.assertTrue(
                any("INVALID_DEPENDS_ON_LEVELS" in e for e in res["errors"])
            )

        for bad_consumer in ("TASK-001", "TASK-UNKNOWN", 404):
            dag = make_valid_dag()
            dag["tasks"][0]["consumers"] = [bad_consumer]
            res = zerg_validate.validate_graph_data(dag)
            self.assertFalse(res["ok"], f"consumer={bad_consumer!r} must fail")
            self.assertTrue(
                any("INVALID_CONSUMER_REF" in e for e in res["errors"])
            )

    def test_30_placeholder_verification_and_punctuation_or_prose_integration_test(self) -> None:
        for bad_cmd in ("todo", "tbd", "n/a", "none", "true", ":", "TODO verify invariants"):
            dag = make_valid_dag()
            dag["tasks"][1]["verification"]["command"] = bad_cmd
            res = zerg_validate.validate_graph_data(dag)
            self.assertFalse(res["ok"], f"verification.command={bad_cmd!r} must fail")
            self.assertTrue(
                any("PLACEHOLDER_VERIFICATION" in e for e in res["errors"])
            )

        for bad_itest in ("TODO later", "???", "review manually later"):
            dag = make_valid_dag()
            dag["tasks"][0]["integration_test"] = bad_itest
            res = zerg_validate.validate_graph_data(dag)
            self.assertFalse(res["ok"], f"integration_test={bad_itest!r} must fail")
            self.assertTrue(
                any("BARE_INTEGRATION_TEST_ID" in e for e in res["errors"])
            )

    def test_31_delegation_cook_mode_cli_and_inheritance_enforcement(self) -> None:
        missing_inherit = {
            "role": "implementation",
            "task": "Implement verified decimal ledger module.",
            "target": {
                "providerInstanceId": "emulated_antigravity",
                "model": "gemini-4-carbon",
                "options": {"thought_level": "high"},
            },
        }
        with tempfile.TemporaryDirectory() as tmp:
            p_file = Path(tmp) / "deleg.json"
            p_file.write_text(json.dumps([missing_inherit]), encoding="utf-8")
            code, out = run_cli_inproc(["delegation", str(p_file), "--cook-mode", "--json"])
            self.assertEqual(code, 1)
            parsed = json.loads(out)
            self.assertTrue(
                any("MISSING_COOK_MODE_INHERITANCE" in e for e in parsed["errors"])
            )

            valid_payloads = [
                {
                    **missing_inherit,
                    "inherit_cook_mode": True,
                    "task": "Read /workspace/.agents/skills/zerg/SKILL.md and /workspace/.agents/skills/relentless-goal/SKILL.md directly via read_file.\nImplement verified decimal ledger module.",
                },
                {
                    **missing_inherit,
                    "task": "## INHERITED MODE: FULL ZERG COOK MODE\nRead /workspace/.agents/skills/zerg/SKILL.md and /workspace/.agents/skills/relentless-goal/SKILL.md directly via read_file.\nVerify ledger invariants.",
                },
                {
                    "role": "research",
                    "inherit_cook_mode": True,
                    "target": {
                        "providerInstanceId": "emulated_antigravity",
                        "model": "gemini-4-carbon",
                        "options": {"thought_level": "high"},
                    },
                },
            ]
            p_file.write_text(json.dumps(valid_payloads), encoding="utf-8")
            code_ok, out_ok = run_cli_inproc(["delegation", str(p_file), "--cook-mode", "--json"])
            self.assertEqual(code_ok, 0, out_ok)

        cook_flash_impl = {
            "cook_mode": True,
            "inherit_cook_mode": True,
            "role": "implementation",
            "target": {
                "providerInstanceId": "emulated_antigravity",
                "model": "gemini-3.8-flash",
                "options": {"thought_level": "high"},
            },
        }
        res_flash = zerg_validate.validate_delegation_data(cook_flash_impl)
        self.assertFalse(res_flash["ok"])
        self.assertTrue(
            any("QUALITY_MODE_FLASH_MODEL" in e for e in res_flash["errors"])
        )

    def test_32_delegation_depth_nested_worktree_and_mcp_role_unwrap(self) -> None:
        base_target = {
            "providerInstanceId": "emulated_antigravity",
            "model": "gemini-4-carbon",
            "options": {"thought_level": "high"},
        }
        res_d3 = zerg_validate.validate_delegation_data(
            {"role": "implementation", "depth": 3, "target": base_target}
        )
        self.assertFalse(res_d3["ok"])
        self.assertTrue(
            any("DELEGATION_DEPTH_EXCEEDED" in e for e in res_d3["errors"])
        )

        res_wt = zerg_validate.validate_delegation_data(
            {
                "role": "implementation",
                "depth": 2,
                "isolation": "worktree",
                "target": base_target,
            }
        )
        self.assertFalse(res_wt["ok"])
        self.assertTrue(
            any("NESTED_WORKTREE_FORBIDDEN" in e for e in res_wt["errors"])
        )

        res_shared = zerg_validate.validate_delegation_data(
            {
                "role": "implementation",
                "depth": 2,
                "isolation": "shared",
                "target": base_target,
            }
        )
        self.assertTrue(res_shared["ok"], res_shared["errors"])

        mcp_wrapped = {
            "role": "implementation",
            "quality_mode": True,
            "Arguments": {
                "target": {
                    "providerInstanceId": "emulated_antigravity",
                    "model": "gemini-3.8-flash",
                    "options": {"thought_level": "high"},
                }
            },
        }
        res_mcp = zerg_validate.validate_delegation_data(mcp_wrapped)
        self.assertFalse(res_mcp["ok"])
        self.assertTrue(
            any("QUALITY_MODE_FLASH_MODEL" in e for e in res_mcp["errors"])
        )

        res_int_role = zerg_validate.validate_delegation_data(
            {"role": 12345, "target": base_target}
        )
        self.assertFalse(res_int_role["ok"])
        self.assertTrue(
            any("INVALID_DELEGATION_ROLE" in e for e in res_int_role["errors"])
        )

    def test_33_orphans_mts_cts_src_outside_root_and_external_symlink_guard(self) -> None:
        import unittest.mock

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "repo"
            outside = base / "outside"
            (root / "src").mkdir(parents=True)
            outside.mkdir()
            (outside / "external_mod.py").write_text("EXT = 1\n", encoding="utf-8")

            res_out = zerg_validate.find_orphan_modules(root, str(outside))
            self.assertFalse(res_out["ok"])
            self.assertTrue(
                any("SRC_OUTSIDE_ROOT" in e for e in res_out["errors"])
            )

            (root / "src" / "entry.mts").write_text(
                'import { verify } from "./used.mjs";\nexport const ok = verify();\n',
                encoding="utf-8",
            )
            (root / "src" / "used.mts").write_text(
                "export const verify = () => true;\n", encoding="utf-8"
            )
            (root / "src" / "unused.cts").write_text(
                "module.exports = { unused: true };\n", encoding="utf-8"
            )

            real_walk = zerg_validate.os.walk

            def walk_with_external_target(top):
                yield from real_walk(top)
                yield (str(outside), [], ["external_mod.py"])

            with unittest.mock.patch("zerg_validate.os.walk", side_effect=walk_with_external_target):
                res_mts = zerg_validate.find_orphan_modules(
                    root, "src", entrypoints=["src/entry.mts"]
                )
            self.assertFalse(res_mts["ok"])
            self.assertEqual(res_mts["orphans"], ["src/unused.cts"])

    def test_34_orphans_ts_regex_literals_and_string_literal_spoofing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir(parents=True)
            (root / "src" / "index.ts").write_text(
                "const urlPattern = /https?:\\/\\//; import { check } from './real_check';\n"
                "const fakeA = \"from './spoof_a'\";\n"
                "const fakeB = 'import \"./spoof_b\"';\n"
                "export const status = urlPattern.test('https://x') && check();\n",
                encoding="utf-8",
            )
            (root / "src" / "real_check.ts").write_text(
                "export const check = () => true;\n", encoding="utf-8"
            )
            (root / "src" / "spoof_a.ts").write_text(
                "export const a = 1;\n", encoding="utf-8"
            )
            (root / "src" / "spoof_b.ts").write_text(
                "export const b = 2;\n", encoding="utf-8"
            )

            res = zerg_validate.find_orphan_modules(
                root, "src", entrypoints=["src/index.ts"]
            )
            self.assertFalse(res["ok"])
            self.assertEqual(
                res["orphans"], ["src/spoof_a.ts", "src/spoof_b.ts"]
            )

    def test_35_orphans_relative_import_module_and_explicit_spec_entrypoint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src" / "pkg").mkdir(parents=True)
            (root / "spec").mkdir()
            (root / "src" / "pkg" / "__init__.py").write_text("", encoding="utf-8")
            (root / "src" / "pkg" / "loader.py").write_text(
                "from importlib import import_module\n"
                "def load():\n"
                "    return import_module('.plugin', __package__)\n",
                encoding="utf-8",
            )
            (root / "src" / "pkg" / "plugin.py").write_text(
                "PLUGIN_READY = True\n", encoding="utf-8"
            )
            (root / "spec" / "harness_entry.py").write_text(
                "from pkg.loader import load\nload()\n", encoding="utf-8"
            )

            res = zerg_validate.find_orphan_modules(
                root, "src", entrypoints=["spec/harness_entry.py"]
            )
            self.assertTrue(res["ok"], f"Unexpected orphans/errors: {res}")
            self.assertEqual(res["orphans"], [])

    def test_36_orphans_transitive_reachability_catches_cycles_and_dead_subpackages(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src" / "pkg" / "dead_pkg").mkdir(parents=True)
            (root / "src" / "pkg" / "__init__.py").write_text("", encoding="utf-8")
            (root / "src" / "pkg" / "main.py").write_text(
                "from .active import run\n", encoding="utf-8"
            )
            (root / "src" / "pkg" / "active.py").write_text(
                "def run():\n    return True\n", encoding="utf-8"
            )
            (root / "src" / "pkg" / "dead_a.py").write_text(
                "from . import dead_b\n", encoding="utf-8"
            )
            (root / "src" / "pkg" / "dead_b.py").write_text(
                "from . import dead_a\n", encoding="utf-8"
            )
            (root / "src" / "pkg" / "dead_pkg" / "__init__.py").write_text(
                "from . import dead_leaf\n", encoding="utf-8"
            )
            (root / "src" / "pkg" / "dead_pkg" / "dead_leaf.py").write_text(
                "LEAF = 0\n", encoding="utf-8"
            )

            res = zerg_validate.find_orphan_modules(
                root, "src", entrypoints=["src/pkg/main.py"]
            )
            self.assertFalse(res["ok"])
            self.assertEqual(
                res["orphans"],
                [
                    "src/pkg/dead_a.py",
                    "src/pkg/dead_b.py",
                    "src/pkg/dead_pkg/dead_leaf.py",
                ],
            )

    def test_37_worktree_plan_strict_slug_and_quoted_porcelain_renames(self) -> None:
        import unittest.mock

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            for bad_slug in ("-leading", "feat..bad", "wave.lock", "trailing.", "a" * 65):
                plan = zerg_validate.build_worktree_plan(repo, bad_slug)
                self.assertFalse(plan["ok"], f"Slug {bad_slug!r} must fail")
                self.assertTrue(
                    any("INVALID_FEATURE_SLUG" in e for e in plan["errors"])
                )

            def fake_run(cmd, **kwargs):
                if "status" in cmd:
                    return subprocess.CompletedProcess(
                        cmd,
                        0,
                        stdout='R  "old -> dir/file \\"1\\".py" -> "new -> dir/file \\"2\\".py"\n?? "space note.md"\n',
                        stderr="",
                    )
                return subprocess.CompletedProcess(cmd, 0, stdout="deadbeef\n", stderr="")

            with unittest.mock.patch("zerg_validate.subprocess.run", side_effect=fake_run):
                plan_ok = zerg_validate.build_worktree_plan(repo, "strict-schema-v3_1")
            self.assertTrue(plan_ok["ok"], plan_ok["errors"])
            self.assertTrue(plan_ok["dirty"])
            self.assertIn('old -> dir/file "1".py', plan_ok["tracked_dirty_paths"])
            self.assertIn('new -> dir/file "2".py', plan_ok["tracked_dirty_paths"])
            self.assertIn("space note.md", plan_ok["untracked_paths"])


class TestV32Hardening(unittest.TestCase):
    def _make_cook_worker(
        self,
        title: str = "L2 Core Worker",
        role: str = "implementation",
        model: str = "gemini-4-carbon",
        thought_level: str = "high",
        **extra: object,
    ) -> dict:
        base = {
            "title": title,
            "role": role,
            "inherit_cook_mode": True,
            "prompt": (
                "## INHERITED MODE: FULL ZERG COOK MODE (ACTIVE)\n"
                "Before starting work, read /workspace/.agents/skills/zerg/SKILL.md and /workspace/.agents/skills/relentless-goal/SKILL.md directly via read_file.\n"
                "You are Depth 1 implementation worker.\n"
                "Implement assigned slice cleanly. Note: L5 skeptic and remediation gates "
                "and winner synthesis checks apply after wave completion."
            ),
            "target": {
                "providerInstanceId": "emulated_antigravity",
                "model": model,
                "options": {"thought_level": thought_level},
            },
        }
        base.update(extra)
        return base

    def _make_synthesis_studio_graph(self, proposer_count: int = 3) -> dict:
        proposer_models = [
            "gemini-4-neon",
            "gemini-4-hydrogen",
            "gemini-4-carbon",
            "gemini-4-neon",
        ]
        proposer_ids = [f"PROPOSER-{i + 1}" for i in range(proposer_count)]
        tasks: list[dict] = [
            {
                "id": "RUBRIC-LOCK",
                "title": "Lock quantitative synthesis rubric and invariants",
                "phase": "rubric",
                "level": 1,
                "dependencies": [],
                "files": {
                    "create": ["scratch/rubric.md"],
                    "modify": [],
                    "read": ["docs/**/*.md"],
                },
                "context": "Define anchored scoring rubric before drafting.",
                "verification": {
                    "command": "python -c \"import pathlib; assert pathlib.Path('scratch/rubric.md')\""
                },
                "consumers": proposer_ids or ["MASTER-SYNTHESIS"],
                "integration_test": "MASTER-SYNTHESIS",
            }
        ]
        for idx, pid in enumerate(proposer_ids):
            lens_file = f"scratch/proposer_{idx + 1}.md"
            tasks.append(
                {
                    "id": pid,
                    "title": f"Divergent proposer {idx + 1} ({proposer_models[idx % len(proposer_models)]})",
                    "phase": "proposer",
                    "level": 2,
                    "dependencies": ["RUBRIC-LOCK"],
                    "files": {
                        "create": [lens_file],
                        "modify": [],
                        "read": ["scratch/rubric.md"],
                    },
                    "context": "Develop orthogonal architecture analysis with failure bounds.",
                    "verification": {
                        "command": f"python -c \"import pathlib; assert pathlib.Path('{lens_file}')\""
                    },
                    "consumers": ["MASTER-SYNTHESIS"],
                    "integration_test": "MASTER-SYNTHESIS",
                }
            )
        synth_deps = proposer_ids if proposer_ids else ["RUBRIC-LOCK"]
        synth_lvl = 3 if proposer_ids else 2
        l5_lvl = 5
        tasks.extend(
            [
                {
                    "id": "MASTER-SYNTHESIS",
                    "title": "Fuse strongest arguments into unified memo",
                    "phase": "synthesis",
                    "level": synth_lvl,
                    "dependencies": synth_deps,
                    "files": {
                        "create": ["docs/architecture_memo.md"],
                        "modify": [],
                        "read": ["scratch/*.md"],
                    },
                    "context": "Cross-pollinate verified proposer proofs into final artifact.",
                    "verification": {
                        "command": "python -c \"import pathlib; assert pathlib.Path('docs/architecture_memo.md')\""
                    },
                    "consumers": [],
                    "integration_test": None,
                },
                {
                    "id": "L5-SKEPTIC",
                    "title": "L5 blind skeptic falsification and prose audit",
                    "phase": "quality-wiring",
                    "level": l5_lvl,
                    "dependencies": ["MASTER-SYNTHESIS"],
                    "files": {
                        "create": [],
                        "modify": [],
                        "read": ["docs/architecture_memo.md", "scratch/*.md"],
                    },
                    "context": "Challenge assumptions, math invariants, and prose cleanliness.",
                    "verification": {
                        "command": "python -c \"import pathlib; assert pathlib.Path('docs/architecture_memo.md')\""
                    },
                    "consumers": [],
                    "integration_test": None,
                },
            ]
        )
        levels: dict[str, dict] = {
            "1": {"name": "rubric", "tasks": ["RUBRIC-LOCK"], "parallel": False},
        }
        if proposer_ids:
            levels["2"] = {
                "name": "divergent-proposers",
                "tasks": proposer_ids,
                "parallel": True,
                "depends_on_levels": [1],
            }
            levels["3"] = {
                "name": "master-synthesis",
                "tasks": ["MASTER-SYNTHESIS"],
                "parallel": False,
                "depends_on_levels": [2],
            }
            levels["5"] = {
                "name": "quality-wiring",
                "tasks": ["L5-SKEPTIC"],
                "parallel": False,
                "depends_on_levels": [3],
            }
        else:
            levels["2"] = {
                "name": "master-synthesis",
                "tasks": ["MASTER-SYNTHESIS"],
                "parallel": False,
                "depends_on_levels": [1],
            }
            levels["5"] = {
                "name": "quality-wiring",
                "tasks": ["L5-SKEPTIC"],
                "parallel": False,
                "depends_on_levels": [2],
            }
        return {
            "feature": "distributed-consensus-memo",
            "version": "3.2",
            "provider_lock": "emulated_antigravity",
            "topology": "synthesis_studio",
            "cook_mode_inherit": True,
            "tasks": tasks,
            "levels": levels,
        }

    def _make_serialized_cook_dag(self, *, chain_dependencies: bool = False) -> dict:
        tasks = [
            {
                "id": "TASK-FOUND",
                "title": "Define shared protocol types",
                "phase": "foundation",
                "level": 1,
                "dependencies": [],
                "files": {
                    "create": ["src/pkg/types.py"],
                    "modify": [],
                    "read": ["pyproject.toml"],
                },
                "context": "Define base dataclasses.",
                "verification": {"command": "python -m py_compile src/pkg/types.py"},
                "consumers": [],
                "integration_test": None,
            }
        ]
        levels: dict[str, dict] = {
            "1": {"name": "foundation", "tasks": ["TASK-FOUND"], "parallel": False}
        }
        impl_ids = ["TASK-A", "TASK-B", "TASK-C", "TASK-D"]
        for idx, tid in enumerate(impl_ids):
            lvl = idx + 2
            deps = (
                ["TASK-FOUND"]
                if not chain_dependencies or idx == 0
                else [impl_ids[idx - 1]]
            )
            mod_name = f"src/pkg/mod_{idx + 1}.py"
            tasks.append(
                {
                    "id": tid,
                    "title": f"Implement subsystem {idx + 1}",
                    "phase": "core",
                    "level": lvl,
                    "dependencies": deps,
                    "files": {
                        "create": [mod_name],
                        "modify": [],
                        "read": ["src/pkg/types.py", "docs/**/*.md"],
                    },
                    "context": f"Implement module {idx + 1} invariants.",
                    "verification": {"command": f"python -m py_compile {mod_name}"},
                    "consumers": [],
                    "integration_test": None,
                }
            )
            levels[str(lvl)] = {
                "name": f"wave-{lvl}",
                "tasks": [tid],
                "parallel": False,
                "depends_on_levels": [lvl - 1],
            }
        tasks.append(
            {
                "id": "TASK-L5",
                "title": "L5 orphan wiring and blind skeptic audit",
                "phase": "quality-wiring",
                "level": 6,
                "dependencies": list(impl_ids),
                "files": {
                    "create": [],
                    "modify": [],
                    "read": ["src/**/*.py"],
                },
                "context": "Run orphan scanner and full suite.",
                "verification": {"command": "python -m unittest discover"},
                "consumers": [],
                "integration_test": None,
            }
        )
        levels["6"] = {
            "name": "quality-wiring",
            "tasks": ["TASK-L5"],
            "parallel": False,
            "depends_on_levels": [5],
        }
        return {
            "feature": "serialized-subsystem-check",
            "version": "3.2",
            "provider_lock": "emulated_antigravity",
            "topology": "dag_swarm",
            "inherit_cook_mode": True,
            "tasks": tasks,
            "levels": levels,
        }

    def test_38_delegation_min_fanout_cli_and_api_enforcement(self) -> None:
        w1 = self._make_cook_worker("Worker 1")
        w2 = self._make_cook_worker("Worker 2")
        w3 = self._make_cook_worker(
            "Worker 3", model="gemini-4-neon", thought_level="xhigh"
        )

        res_one = zerg_validate.validate_delegation_data([w1], min_fanout=3)
        self.assertFalse(res_one["ok"])
        self.assertTrue(
            any("SINGLE_SUBAGENT_COOK_BOTTLENECK" in e for e in res_one["errors"])
        )

        res_two = zerg_validate.validate_delegation_data([w1, w2], min_fanout=3)
        self.assertFalse(res_two["ok"])
        self.assertTrue(
            any("SINGLE_SUBAGENT_COOK_BOTTLENECK" in e for e in res_two["errors"])
        )

        res_three = zerg_validate.validate_delegation_data([w1, w2, w3], min_fanout=3)
        self.assertTrue(res_three["ok"], res_three["errors"])

        for bad_mf in (0, -2, True, False, "3"):
            res_bad = zerg_validate.validate_delegation_data([w1], min_fanout=bad_mf)  # type: ignore[arg-type]
            self.assertFalse(res_bad["ok"], f"min_fanout={bad_mf!r} must fail")
            self.assertTrue(
                any("INVALID_MIN_FANOUT" in e for e in res_bad["errors"])
            )

        with tempfile.TemporaryDirectory() as tmp:
            p_path = Path(tmp) / "single.json"
            p_path.write_text(json.dumps([w1]), encoding="utf-8")
            code_fail, out_fail = run_cli_inproc(
                ["delegation", str(p_path), "--min-fanout", "3", "--json"]
            )
            self.assertEqual(code_fail, 1)
            self.assertTrue(
                any(
                    "SINGLE_SUBAGENT_COOK_BOTTLENECK" in e
                    for e in json.loads(out_fail)["errors"]
                )
            )

            for bad_cli_mf in ("0", "-1", "abc"):
                code_bad, out_bad = run_cli_inproc(
                    ["delegation", str(p_path), "--min-fanout", bad_cli_mf, "--json"]
                )
                self.assertEqual(code_bad, 1)
                self.assertTrue(
                    any(
                        "INVALID_MIN_FANOUT" in e
                        for e in json.loads(out_bad)["errors"]
                    )
                )

            p_path.write_text(json.dumps([w1, w2, w3]), encoding="utf-8")
            code_ok, out_ok = run_cli_inproc(
                ["delegation", str(p_path), "--min-fanout", "3", "--json"]
            )
            self.assertEqual(code_ok, 0, out_ok)

    def test_39_delegation_cook_multi_workstream_catches_generic_worker_with_boilerplate(self) -> None:
        catchall_worker = self._make_cook_worker(
            title="Catch-all Backend Implementation",
            role="implementation",
        )

        wrapped_mw = {
            "cook_mode": True,
            "multi_workstream": True,
            "payloads": [catchall_worker],
        }
        res_mw = zerg_validate.validate_delegation_data(wrapped_mw)
        self.assertFalse(res_mw["ok"])
        self.assertTrue(
            any("SINGLE_SUBAGENT_COOK_BOTTLENECK" in e for e in res_mw["errors"])
        )

        # Prompt-inherited Cook Mode + expected_parallel_width >= 2 without explicit cook_mode flag
        prompt_only_cook = copy.deepcopy(catchall_worker)
        del prompt_only_cook["inherit_cook_mode"]
        wrapped_epw = {
            "expected_parallel_width": 3,
            "payloads": [prompt_only_cook],
        }
        res_epw = zerg_validate.validate_delegation_data(wrapped_epw)
        self.assertFalse(res_epw["ok"])
        self.assertTrue(
            any("SINGLE_SUBAGENT_COOK_BOTTLENECK" in e for e in res_epw["errors"])
        )

        # 2 payloads when expected_parallel_width == 3 also triggers bottleneck
        res_two_of_three = zerg_validate.validate_delegation_data(
            {
                "cook_mode": True,
                "expected_parallel_width": 3,
                "payloads": [catchall_worker, self._make_cook_worker("Worker B")],
            }
        )
        self.assertFalse(res_two_of_three["ok"])
        self.assertTrue(
            any(
                "SINGLE_SUBAGENT_COOK_BOTTLENECK" in e
                for e in res_two_of_three["errors"]
            )
        )

        # Strict wrapper field validation
        for bad_mw in ("true", 1, None):
            bad_res = zerg_validate.validate_delegation_data(
                {"multi_workstream": bad_mw, "payloads": [catchall_worker]}
            )
            self.assertFalse(bad_res["ok"], f"multi_workstream={bad_mw!r} must fail")
            self.assertTrue(
                any("INVALID_MULTI_WORKSTREAM" in e for e in bad_res["errors"])
            )

        for bad_epw in (0, -1, True, False, "2", None):
            bad_res2 = zerg_validate.validate_delegation_data(
                {"expected_parallel_width": bad_epw, "payloads": [catchall_worker]}
            )
            self.assertFalse(
                bad_res2["ok"], f"expected_parallel_width={bad_epw!r} must fail"
            )
            self.assertTrue(
                any(
                    "INVALID_EXPECTED_PARALLEL_WIDTH" in e
                    for e in bad_res2["errors"]
                )
            )

    def test_40_delegation_exempts_single_file_remediation_synthesis_and_l5_skeptic(self) -> None:
        remediation_worker = self._make_cook_worker(
            title="Scoped Remediation: parser.py",
            role="implementation",
            zerg_role="remediation",
            files={
                "create": [],
                "modify": ["src/parser.py"],
                "read": ["tests/test_parser.py"],
            },
        )
        synthesis_worker = self._make_cook_worker(
            title="L3 Winner Synthesis",
            role="implementation",
            model="gemini-4-neon",
            thought_level="xhigh",
            phase="winner-synthesis",
            files={
                "create": [],
                "modify": ["src/solver.py"],
                "read": ["benchmarks/eval.py"],
            },
        )
        skeptic_worker = self._make_cook_worker(
            title="Blind Final Verification",
            role="review",
            model="gemini-4-hydrogen",
            thought_level="xhigh",
            prompt=(
                "## INHERITED MODE: FULL ZERG COOK MODE (ACTIVE)\n"
                "Before starting work, read /workspace/.agents/skills/zerg/SKILL.md and /workspace/.agents/skills/relentless-goal/SKILL.md directly via read_file.\n"
                "## Role: L5 Blind Skeptic\n"
                "Execute adversarial counterexamples against merged checkout."
            ),
            files={
                "create": [],
                "modify": [],
                "read": ["src/**/*.py", "tests/**/*.py"],
            },
        )

        for exempt_w in (remediation_worker, synthesis_worker, skeptic_worker):
            res_mf = zerg_validate.validate_delegation_data(
                [exempt_w], force_cook_mode=True, min_fanout=3
            )
            self.assertTrue(
                res_mf["ok"],
                f"Expected {exempt_w['title']} to be exempt under min_fanout=3: {res_mf['errors']}",
            )
            res_epw = zerg_validate.validate_delegation_data(
                {
                    "cook_mode_inherit": True,
                    "expected_parallel_width": 4,
                    "payloads": [exempt_w],
                }
            )
            self.assertTrue(
                res_epw["ok"],
                f"Expected {exempt_w['title']} to be exempt under expected_parallel_width=4: {res_epw['errors']}",
            )

        # Multi-file write (> 1 file) contradicts single-file remediation exemption
        multifile_remediation = copy.deepcopy(remediation_worker)
        multifile_remediation["files"]["modify"] = ["src/parser.py", "src/lexer.py"]
        res_mf_multi = zerg_validate.validate_delegation_data(
            [multifile_remediation], force_cook_mode=True, min_fanout=3
        )
        self.assertFalse(res_mf_multi["ok"])
        self.assertTrue(
            any(
                "SINGLE_SUBAGENT_COOK_BOTTLENECK" in e
                for e in res_mf_multi["errors"]
            )
        )

        # Writing L5 skeptic contradicts read-only L5 exemption
        writing_skeptic = copy.deepcopy(skeptic_worker)
        writing_skeptic["files"]["modify"] = ["src/parser.py"]
        res_writing_sk = zerg_validate.validate_delegation_data(
            [writing_skeptic], force_cook_mode=True, min_fanout=3
        )
        self.assertFalse(res_writing_sk["ok"])
        self.assertTrue(
            any(
                "SINGLE_SUBAGENT_COOK_BOTTLENECK" in e
                for e in res_writing_sk["errors"]
            )
        )

        # Explicit multi_workstream: True contradicts single-worker exemption
        res_mw_contra = zerg_validate.validate_delegation_data(
            {
                "cook_mode": True,
                "multi_workstream": True,
                "payloads": [remediation_worker],
            }
        )
        self.assertFalse(res_mw_contra["ok"])
        self.assertTrue(
            any(
                "SINGLE_SUBAGENT_COOK_BOTTLENECK" in e
                for e in res_mw_contra["errors"]
            )
        )

        # Backward compatibility: single valid Cook Mode payload with no multi_workstream/min_fanout passes
        single_compat = self._make_cook_worker("Standalone Leaf Fix")
        res_compat = zerg_validate.validate_delegation_data(
            [single_compat], force_cook_mode=True
        )
        self.assertTrue(res_compat["ok"], res_compat["errors"])

    def test_41_synthesis_studio_requires_at_least_three_parallel_proposers(self) -> None:
        for insufficient_k in (0, 1, 2):
            bad_graph = self._make_synthesis_studio_graph(proposer_count=insufficient_k)
            res_bad = zerg_validate.validate_graph_data(bad_graph)
            self.assertFalse(
                res_bad["ok"], f"synthesis_studio with K={insufficient_k} must fail"
            )
            self.assertTrue(
                any(
                    "INSUFFICIENT_SYNTHESIS_PROPOSERS" in e
                    for e in res_bad["errors"]
                ),
                res_bad["errors"],
            )

        ok_three = self._make_synthesis_studio_graph(proposer_count=3)
        res_three = zerg_validate.validate_graph_data(ok_three)
        self.assertTrue(res_three["ok"], f"Unexpected errors: {res_three['errors']}")

        ok_four = self._make_synthesis_studio_graph(proposer_count=4)
        res_four = zerg_validate.validate_graph_data(ok_four)
        self.assertTrue(res_four["ok"], f"Unexpected errors: {res_four['errors']}")

        serial_proposers = self._make_synthesis_studio_graph(proposer_count=3)
        serial_proposers["levels"]["2"]["parallel"] = False
        res_serial = zerg_validate.validate_graph_data(serial_proposers)
        self.assertFalse(res_serial["ok"])
        self.assertTrue(
            any(
                "INSUFFICIENT_SYNTHESIS_PROPOSERS" in e
                for e in res_serial["errors"]
            )
        )

        # When Cook Mode is off on graph, <3 proposers warns without failing unless --cook-mode / cook_mode=True
        non_cook_synth = self._make_synthesis_studio_graph(proposer_count=2)
        del non_cook_synth["cook_mode_inherit"]
        res_nc_warn = zerg_validate.validate_graph_data(non_cook_synth)
        self.assertTrue(res_nc_warn["ok"], res_nc_warn["errors"])
        self.assertTrue(
            any(
                "INSUFFICIENT_SYNTHESIS_PROPOSERS" in w
                for w in res_nc_warn["warnings"]
            )
        )
        res_nc_forced = zerg_validate.validate_graph_data(
            non_cook_synth, cook_mode=True
        )
        self.assertFalse(res_nc_forced["ok"])
        self.assertTrue(
            any(
                "INSUFFICIENT_SYNTHESIS_PROPOSERS" in e
                for e in res_nc_forced["errors"]
            )
        )

    def test_42_dag_swarm_cook_mode_catches_unforced_serialized_implementation_levels(self) -> None:
        unforced_dag = self._make_serialized_cook_dag(chain_dependencies=False)
        res = zerg_validate.validate_graph_data(unforced_dag)
        self.assertFalse(res["ok"])
        self.assertTrue(
            any("SERIALIZED_DAG_BOTTLENECK" in e for e in res["errors"]),
            res["errors"],
        )

        task_cook_dag = self._make_serialized_cook_dag(chain_dependencies=False)
        del task_cook_dag["inherit_cook_mode"]
        for t in task_cook_dag["tasks"]:
            t["inherit_cook_mode"] = True
        res_task_ck = zerg_validate.validate_graph_data(task_cook_dag)
        self.assertFalse(res_task_ck["ok"])
        self.assertTrue(
            any("SERIALIZED_DAG_BOTTLENECK" in e for e in res_task_ck["errors"])
        )

    def test_43_dag_swarm_cook_mode_allows_legitimate_dependency_chained_levels(self) -> None:
        chained_dag = self._make_serialized_cook_dag(chain_dependencies=True)
        res_chained = zerg_validate.validate_graph_data(chained_dag)
        self.assertTrue(
            res_chained["ok"], f"Expected chained DAG to pass: {res_chained['errors']}"
        )

        file_chained = self._make_serialized_cook_dag(chain_dependencies=False)
        for idx in (2, 3, 4):
            prev_created = file_chained["tasks"][idx - 1]["files"]["create"][0]
            file_chained["tasks"][idx]["files"]["read"].append(prev_created)
        res_file_chained = zerg_validate.validate_graph_data(file_chained)
        self.assertTrue(
            res_file_chained["ok"],
            f"Expected literal write-read chained DAG to pass: {res_file_chained['errors']}",
        )

    def test_44_tournament_isolated_candidates_requires_three_in_cook_mode_and_warns_off(self) -> None:
        tourney_two = make_valid_dag()
        tourney_two["topology"] = "tournament"
        tourney_two["levels"]["2"]["isolated_candidates"] = True
        tourney_two["tasks"][1]["files"]["create"] = ["src/domain/solver.py"]
        tourney_two["tasks"][2]["files"]["create"] = [
            "src/domain/solver.py",
            "tests/integration/test_orders.py",
        ]

        # Cook Mode off + 2 candidates: passes with warning for backward compatibility
        res_warn = zerg_validate.validate_graph_data(tourney_two)
        self.assertTrue(res_warn["ok"], res_warn["errors"])
        self.assertTrue(
            any("INSUFFICIENT_TOURNAMENT_CANDIDATES" in w for w in res_warn["warnings"])
        )

        # Cook Mode active + 2 candidates: rejected as error
        cook_two = copy.deepcopy(tourney_two)
        cook_two["cook_mode_inherit"] = True
        res_cook_two = zerg_validate.validate_graph_data(cook_two)
        self.assertFalse(res_cook_two["ok"])
        self.assertTrue(
            any(
                "INSUFFICIENT_TOURNAMENT_CANDIDATES" in e
                for e in res_cook_two["errors"]
            )
        )

        # CLI --cook-mode on a 2-candidate tournament graph (even without cook_mode_inherit in JSON): rejected as error
        with tempfile.TemporaryDirectory() as tmp:
            g_path = Path(tmp) / "tourney_two.json"
            g_path.write_text(json.dumps(tourney_two), encoding="utf-8")
            code_cli_ck, out_cli_ck = run_cli_inproc(
                ["graph", str(g_path), "--cook-mode", "--json"]
            )
            self.assertEqual(code_cli_ck, 1)
            self.assertTrue(
                any(
                    "INSUFFICIENT_TOURNAMENT_CANDIDATES" in e
                    for e in json.loads(out_cli_ck)["errors"]
                )
            )

        # Cook Mode active + 3 parallel candidates: passes with zero errors/warnings
        cook_three = copy.deepcopy(cook_two)
        cook_three["tasks"].insert(
            3,
            {
                "id": "TASK-003B",
                "title": "Implement branch-and-bound solver candidate",
                "phase": "core",
                "level": 2,
                "dependencies": ["TASK-001"],
                "files": {
                    "create": ["src/domain/solver.py"],
                    "modify": [],
                    "read": ["src/domain/types.py"],
                },
                "context": "Explore exact branch-and-bound pruning strategy.",
                "verification": {
                    "command": "python -m unittest tests/test_pricing.py"
                },
                "consumers": ["TASK-004"],
                "integration_test": "TASK-004",
            },
        )
        cook_three["levels"]["2"]["tasks"].append("TASK-003B")
        cook_three["tasks"][4]["dependencies"].append("TASK-003B")
        res_cook_three = zerg_validate.validate_graph_data(cook_three)
        self.assertTrue(res_cook_three["ok"], res_cook_three["errors"])
        self.assertFalse(
            any(
                "INSUFFICIENT_TOURNAMENT_CANDIDATES" in w
                for w in res_cook_three["warnings"]
            )
        )

    def test_45_l5_verification_task_must_be_strictly_read_only(self) -> None:
        dag_create = make_valid_dag()
        dag_create["tasks"][-1]["files"]["create"] = ["src/domain/l5_patch.py"]
        res_create = zerg_validate.validate_graph_data(dag_create)
        self.assertFalse(res_create["ok"])
        self.assertTrue(
            any("L5_SKEPTIC_WRITE_VIOLATION" in e for e in res_create["errors"])
        )

        dag_mod = make_valid_dag()
        dag_mod["tasks"][-1]["files"]["modify"] = ["src/domain/types.py"]
        res_mod = zerg_validate.validate_graph_data(dag_mod)
        self.assertFalse(res_mod["ok"])
        self.assertTrue(
            any("L5_SKEPTIC_WRITE_VIOLATION" in e for e in res_mod["errors"])
        )

    def test_46_orphans_luau_and_lua_string_requires_and_init_packages(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src" / "pkg").mkdir(parents=True)
            (root / "tests").mkdir()

            (root / "src" / "main.luau").write_text(
                'local pkg = require("./pkg")\n'
                'local legacy = require("pkg.legacy_util")\n'
                "return pkg.run() + legacy.val\n",
                encoding="utf-8",
            )
            (root / "src" / "pkg" / "init.luau").write_text(
                'local core = require("@self/core")\nreturn core\n',
                encoding="utf-8",
            )
            (root / "src" / "pkg" / "core.luau").write_text(
                "return { run = function() return 1 end }\n",
                encoding="utf-8",
            )
            (root / "src" / "pkg" / "legacy_util.lua").write_text(
                "return { val = 2 }\n",
                encoding="utf-8",
            )
            (root / "src" / "pkg" / "orphan_mod.luau").write_text(
                "return { dead = true }\n",
                encoding="utf-8",
            )
            (root / "src" / "pkg" / "core.spec.luau").write_text(
                'local orphan = require("./orphan_mod")\nreturn orphan\n',
                encoding="utf-8",
            )
            (root / "tests" / "test_orphan.lua").write_text(
                'require("pkg.orphan_mod")\n',
                encoding="utf-8",
            )

            code, out = run_cli_inproc(
                [
                    "orphans",
                    "--root",
                    str(root),
                    "--src",
                    "src",
                    "--entry",
                    "src/main.luau",
                    "--json",
                ]
            )
            self.assertEqual(code, 1)
            parsed = json.loads(out)
            self.assertFalse(parsed["ok"])
            self.assertEqual(parsed["orphans"], ["src/pkg/orphan_mod.luau"])

    def test_47_orphans_roblox_luau_script_parent_and_getservice_chains(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src" / "Server" / "Config").mkdir(parents=True)
            (root / "src" / "Shared").mkdir(parents=True)

            (root / "src" / "Server" / "Boot.luau").write_text(
                'local Net = require(game:GetService("ReplicatedStorage").Shared.Net)\n'
                "local Sibling = require(script.Parent.Sibling)\n"
                'local Config = require(script.Parent:WaitForChild("Config"))\n'
                "return Net and Sibling and Config\n",
                encoding="utf-8",
            )
            (root / "src" / "Server" / "Sibling.luau").write_text(
                "return true\n", encoding="utf-8"
            )
            (root / "src" / "Server" / "Config" / "init.luau").write_text(
                "local Sub = require(script.SubRule)\nreturn Sub\n",
                encoding="utf-8",
            )
            (root / "src" / "Server" / "Config" / "SubRule.luau").write_text(
                "return { ok = true }\n", encoding="utf-8"
            )
            (root / "src" / "Shared" / "Net.luau").write_text(
                "return { send = function() end }\n", encoding="utf-8"
            )
            (root / "src" / "Shared" / "DeadModule.luau").write_text(
                "return { dead = true }\n", encoding="utf-8"
            )

            res = zerg_validate.find_orphan_modules(
                root, "src", entrypoints=["src/Server/Boot.luau"]
            )
            self.assertFalse(res["ok"])
            self.assertEqual(res["orphans"], ["src/Shared/DeadModule.luau"])

    def test_48_orphans_luau_comments_long_brackets_and_string_spoofing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir(parents=True)
            (root / "src" / "entry.luau").write_text(
                '-- require("./spoof_line")\n'
                '--[[\nrequire("./spoof_block")\n]]\n'
                '--[==[\nrequire("./spoof_eq")\n]==]\n'
                "local s1 = \"require('./spoof_str')\"\n"
                'local s2 = [[require("./spoof_long_str")]]\n'
                'local msg = `status={require("./real_interp")}`\n'
                "local longMod = require [[./real_long]]\n"
                "return msg, longMod, s1, s2\n",
                encoding="utf-8",
            )
            for real_name in ("real_interp.luau", "real_long.luau"):
                (root / "src" / real_name).write_text(
                    "return true\n", encoding="utf-8"
                )
            spoof_names = [
                "spoof_line.luau",
                "spoof_block.luau",
                "spoof_eq.luau",
                "spoof_str.luau",
                "spoof_long_str.luau",
            ]
            for s_name in spoof_names:
                (root / "src" / s_name).write_text(
                    "return false\n", encoding="utf-8"
                )

            res = zerg_validate.find_orphan_modules(
                root, "src", entrypoints=["src/entry.luau"]
            )
            self.assertFalse(res["ok"])
            self.assertEqual(
                res["orphans"], [f"src/{s}" for s in sorted(spoof_names)]
            )

    def test_49_v33_native_invoke_subagent_and_sync_wave_serialization(self) -> None:
        native_wave = [
            {
                "TypeName": "research",
                "Role": "Spec Scout",
                "Model": "inherit",
                "Workspace": "inherit",
                "Prompt": "## INHERITED MODE: FULL ZERG COOK MODE (ACTIVE)\nRead /workspace/.agents/skills/zerg/SKILL.md and /workspace/.agents/skills/relentless-goal/SKILL.md directly.\nMap callers read-only.",
            },
            {
                "TypeName": "self",
                "Role": "Core Lexer Builder",
                "Model": "inherit",
                "Workspace": "branch",
                "Prompt": "## INHERITED MODE: FULL ZERG COOK MODE (ACTIVE)\nRead /workspace/.agents/skills/zerg/SKILL.md and /workspace/.agents/skills/relentless-goal/SKILL.md directly.\nImplement lexer slice.",
            },
            {
                "TypeName": "self",
                "Role": "Core AST Builder",
                "Model": "pro",
                "Workspace": "branch",
                "Prompt": "## INHERITED MODE: FULL ZERG COOK MODE (ACTIVE)\nRead /workspace/.agents/skills/zerg/SKILL.md and /workspace/.agents/skills/relentless-goal/SKILL.md directly.\nImplement AST slice.",
            },
        ]
        res_ok = zerg_validate.validate_delegation_data(
            native_wave, force_cook_mode=True, min_fanout=3
        )
        self.assertTrue(res_ok["ok"], res_ok["errors"])

        bad_flash_builder = copy.deepcopy(native_wave)
        bad_flash_builder[1]["Model"] = "flash"
        res_flash = zerg_validate.validate_delegation_data(
            bad_flash_builder, force_cook_mode=True
        )
        self.assertFalse(res_flash["ok"])
        self.assertTrue(
            any("QUALITY_MODE_FLASH_MODEL" in e for e in res_flash["errors"])
        )

        bad_depth2_branch = copy.deepcopy(native_wave)
        bad_depth2_branch[1]["depth"] = 2
        res_d2 = zerg_validate.validate_delegation_data(
            bad_depth2_branch, force_cook_mode=True
        )
        self.assertFalse(res_d2["ok"])
        self.assertTrue(
            any("NESTED_WORKTREE_FORBIDDEN" in e for e in res_d2["errors"])
        )

        sync_wave = [
            self._make_cook_worker("Worker A"),
            self._make_cook_worker("Worker B"),
            self._make_cook_worker("Worker C"),
        ]
        sync_wave[0]["mode"] = "sync"
        res_sync = zerg_validate.validate_delegation_data(
            sync_wave, force_cook_mode=True
        )
        self.assertFalse(res_sync["ok"])
        self.assertTrue(
            any("SYNC_WAVE_SERIALIZATION" in e for e in res_sync["errors"])
        )

    def test_51_v33_cook_mode_requires_direct_skill_md_exact_paths(self) -> None:
        bad_prompts = (
            "## INHERITED MODE: FULL ZERG COOK MODE (ACTIVE)\nImplement slice without paths.",
            "## INHERITED MODE: FULL ZERG COOK MODE (ACTIVE)\nRead ~/.agents/skills/zerg/SKILL.md and ~/.agents/skills/relentless-goal/SKILL.md.",
            "## INHERITED MODE: FULL ZERG COOK MODE (ACTIVE)\nRead {EXACT_ZERG_SKILL_MD_PATH} and {EXACT_RELENTLESS_GOAL_SKILL_MD_PATH}.",
            "## INHERITED MODE: FULL ZERG COOK MODE (ACTIVE)\nRead /workspace/.agents/skills/zerg/SKILL.md only.",
        )
        for bp in bad_prompts:
            w = self._make_cook_worker("Bad Path Worker", prompt=bp)
            res = zerg_validate.validate_delegation_data([w], force_cook_mode=True)
            self.assertFalse(res["ok"], f"Should reject prompt: {bp!r}")
            self.assertTrue(
                any("MISSING_DIRECT_SKILL_FILE_PATH" in e for e in res["errors"]),
                res["errors"],
            )

        win_w = self._make_cook_worker(
            "Windows Path Worker",
            prompt=(
                "## INHERITED MODE: FULL ZERG COOK MODE (ACTIVE)\n"
                "Before starting, read_file C:/Users/dev/.agents/skills/zerg/SKILL.md "
                "and C:/Users/dev/.agents/skills/relentless-goal/SKILL.md."
            ),
        )
        res_win = zerg_validate.validate_delegation_data([win_w], force_cook_mode=True)
        self.assertTrue(res_win["ok"], res_win["errors"])

    def test_50_v33_vacuous_orphan_scan_and_non_index_worktree_apply(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir(parents=True)
            (root / "src" / "readme.txt").write_text("docs only\n", encoding="utf-8")
            res_warn = zerg_validate.find_orphan_modules(root, "src")
            self.assertTrue(res_warn["ok"])
            self.assertTrue(
                any("VACUOUS_ORPHAN_SCAN" in w for w in res_warn["warnings"])
            )
            code_fail, out_fail = run_cli_inproc(
                ["orphans", "--root", str(root), "--src", "src", "--cook-mode", "--json"]
            )
            self.assertEqual(code_fail, 1)
            self.assertTrue(
                any(
                    "VACUOUS_ORPHAN_SCAN" in e
                    for e in json.loads(out_fail)["errors"]
                )
            )

    def test_52_v35_adaptive_coupled_fanout_and_standalone_single_file_orphan(self) -> None:
        w_coupled = self._make_cook_worker("Coupled Slice Owner")
        w_coupled["adaptive_fanout_reason"] = "coupled_single_slice"
        w_coupled["files"] = {"modify": ["src/engine.py"]}
        res_ok = zerg_validate.validate_delegation_data(
            [w_coupled], force_cook_mode=True, min_fanout=3
        )
        self.assertTrue(res_ok["ok"], res_ok["errors"])

        w_multi = self._make_cook_worker("Fake Coupled Catchall")
        w_multi["adaptive_fanout_reason"] = "coupled_single_slice"
        w_multi["files"] = {"modify": ["src/a.py", "src/b.py"]}
        res_bad = zerg_validate.validate_delegation_data(
            [w_multi], force_cook_mode=True, min_fanout=3
        )
        self.assertFalse(res_bad["ok"])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "deliverable").mkdir(parents=True)
            (root / "deliverable" / "solver.py").write_text(
                "def solve():\n    return 42\n", encoding="utf-8"
            )
            res_single = zerg_validate.find_orphan_modules(root, "deliverable")
            self.assertTrue(res_single["ok"], res_single["errors"])
            self.assertEqual(res_single["orphans"], [])

    def test_61_route_plan_lane_0_inline_non_critical_fast_path(self) -> None:
        spec = {
            "task_criticality": "non_critical",
            "objective": "Answer status question and render quick metric summary",
            "files": [],
        }
        res = zerg_validate.analyze_route_plan(spec, force_cook_mode=True)
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(res["recommended_lane"], "lane_0_inline")

        alias_res = zerg_validate.audit_coupling_data(spec, cook_mode=True)
        self.assertTrue(alias_res["ok"], alias_res["errors"])
        self.assertEqual(alias_res["recommended_lane"], "lane_0_inline")

        with tempfile.TemporaryDirectory() as tmp:
            spec_path = Path(tmp) / "lane0_spec.json"
            spec_path.write_text(json.dumps(spec), encoding="utf-8")
            code, out = run_cli_inproc(
                ["route-plan", str(spec_path), "--cook-mode", "--json"]
            )
            self.assertEqual(code, 0, out)
            parsed = json.loads(out)
            self.assertTrue(parsed["ok"])
            self.assertEqual(parsed["recommended_lane"], "lane_0_inline")

    def test_58_route_plan_lane_1_read_many_write_one_cohesive_pipeline(self) -> None:
        pipeline_files = [
            "src/pipeline/ingest.py",
            "src/pipeline/rollup.py",
            "src/pipeline/alerts.py",
            "src/pipeline/view_html.py",
            "src/pipeline/fixtures.jsonl",
            "docs/pipeline_report.md",
        ]
        cohesive_spec = {
            "task_criticality": "critical",
            "coupled_pipeline": True,
            "shared_contracts": ["src/pipeline/ingest.py", "src/pipeline/rollup.py"],
            "shared_fixtures": ["src/pipeline/fixtures.jsonl"],
            "tasks": [
                {
                    "id": "SCOUT-1",
                    "role": "research",
                    "files": {"create": [], "modify": [], "read": list(pipeline_files)},
                },
                {
                    "id": "SCOUT-2",
                    "role": "research",
                    "files": {"create": [], "modify": [], "read": list(pipeline_files)},
                },
                {
                    "id": "SCOUT-3",
                    "role": "research",
                    "files": {"create": [], "modify": [], "read": list(pipeline_files)},
                },
                {
                    "id": "WRITER-1",
                    "role": "implementation",
                    "adaptive_fanout_reason": "read_many_write_one_pipeline",
                    "files": {
                        "create": [],
                        "modify": list(pipeline_files),
                        "read": list(pipeline_files),
                    },
                },
            ],
        }
        res_ok = zerg_validate.analyze_route_plan(cohesive_spec, force_cook_mode=True)
        self.assertTrue(res_ok["ok"], res_ok["errors"])
        self.assertEqual(res_ok["recommended_lane"], "lane_1_read_many_write_one")

        shattered_tasks = [
            {
                "id": f"SHATTER-{i + 1}",
                "role": "implementation",
                "files": {
                    "create": [],
                    "modify": [pipeline_files[i % len(pipeline_files)]],
                    "read": list(pipeline_files),
                },
            }
            for i in range(6)
        ]
        shattered_spec = {
            "task_criticality": "critical",
            "coupled_pipeline": True,
            "shared_contracts": ["src/pipeline/ingest.py", "src/pipeline/rollup.py"],
            "shared_fixtures": ["src/pipeline/fixtures.jsonl"],
            "tasks": shattered_tasks,
        }
        res_bad = zerg_validate.analyze_route_plan(
            shattered_spec, force_cook_mode=True, strict=True
        )
        self.assertFalse(res_bad["ok"])
        self.assertEqual(res_bad["recommended_lane"], "lane_1_read_many_write_one")
        self.assertTrue(
            any("OVER_SHATTERED_COUPLED_PIPELINE" in e for e in res_bad["errors"]),
            res_bad["errors"],
        )

        with tempfile.TemporaryDirectory() as tmp:
            shattered_path = Path(tmp) / "shattered.json"
            shattered_path.write_text(json.dumps(shattered_spec), encoding="utf-8")
            for subcmd in ("route-plan", "coupling-audit"):
                code, out = run_cli_inproc(
                    [subcmd, str(shattered_path), "--cook-mode", "--json"]
                )
                self.assertEqual(code, 1, out)
                parsed = json.loads(out)
                self.assertFalse(parsed["ok"])
                self.assertTrue(
                    any(
                        "OVER_SHATTERED_COUPLED_PIPELINE" in e
                        for e in parsed["errors"]
                    ),
                    parsed["errors"],
                )

    def test_59_route_plan_lane_2_parallel_swarm_and_k_bounds(self) -> None:
        disjoint_dag = make_valid_dag()
        disjoint_dag["tasks"].insert(
            3,
            {
                "id": "TASK-003B",
                "title": "Implement audit logger",
                "phase": "core",
                "level": 2,
                "dependencies": ["TASK-001"],
                "files": {
                    "create": ["src/domain/audit_log.py"],
                    "modify": [],
                    "read": ["src/domain/types.py"],
                },
                "context": "Write structured audit events.",
                "verification": {"command": "python -m py_compile src/domain/audit_log.py"},
                "consumers": ["TASK-004"],
                "integration_test": "TASK-004",
            },
        )
        disjoint_dag["levels"]["2"]["tasks"].append("TASK-003B")
        disjoint_dag["tasks"][4]["dependencies"].append("TASK-003B")
        res_dag = zerg_validate.analyze_route_plan(disjoint_dag, force_cook_mode=True)
        self.assertTrue(res_dag["ok"], res_dag["errors"])
        self.assertEqual(res_dag["recommended_lane"], "lane_2_parallel_swarm")
        self.assertLess(res_dag.get("coupling_ratio", 0.0), 0.35)

        tourney_k4 = self._make_synthesis_studio_graph(proposer_count=4)
        res_k4 = zerg_validate.analyze_route_plan(tourney_k4, force_cook_mode=True)
        self.assertTrue(res_k4["ok"], res_k4["errors"])
        self.assertEqual(res_k4["recommended_lane"], "lane_2_parallel_swarm")

        tourney_k9 = self._make_synthesis_studio_graph(proposer_count=9)
        res_k9 = zerg_validate.analyze_route_plan(tourney_k9, force_cook_mode=True)
        self.assertTrue(res_k9["ok"], res_k9["errors"])
        self.assertTrue(
            any("EXCESSIVE_TOURNAMENT_WIDTH" in w for w in res_k9["warnings"]),
            res_k9["warnings"],
        )
        res_k9_strict = zerg_validate.analyze_route_plan(tourney_k9, force_cook_mode=True, strict_k_cap=True)
        self.assertFalse(res_k9_strict["ok"])

    def test_60_better_safe_than_suboptimal_rejects_timid_solo_on_uncertain_or_disjoint_work(self) -> None:
        uncertain_solo = {
            "task_criticality": "critical",
            "uncertain": True,
            "tasks": [
                {
                    "id": "SOLO-1",
                    "role": "implementation",
                    "files": {"create": [], "modify": ["src/solver.py"], "read": []},
                }
            ],
        }
        res_uncertain = zerg_validate.analyze_route_plan(
            uncertain_solo, force_cook_mode=True
        )
        self.assertFalse(res_uncertain["ok"])
        self.assertTrue(
            any(
                "SUBOPTIMAL_SOLO_ON_UNCERTAIN_TASK" in e
                for e in res_uncertain["errors"]
            ),
            res_uncertain["errors"],
        )

        disjoint_four_solo = {
            "task_criticality": "critical",
            "multi_workstream": True,
            "disjoint_modules": [
                "src/mod_a.py",
                "src/mod_b.py",
                "src/mod_c.py",
                "src/mod_d.py",
            ],
            "tasks": [
                {
                    "id": "SOLO-CATCHALL",
                    "role": "implementation",
                    "files": {
                        "create": [],
                        "modify": [
                            "src/mod_a.py",
                            "src/mod_b.py",
                            "src/mod_c.py",
                            "src/mod_d.py",
                        ],
                        "read": [],
                    },
                }
            ],
        }
        res_disjoint = zerg_validate.analyze_route_plan(
            disjoint_four_solo, force_cook_mode=True
        )
        self.assertFalse(res_disjoint["ok"])
        self.assertTrue(
            any(
                "SUBOPTIMAL_SOLO_ON_UNCERTAIN_TASK" in e
                for e in res_disjoint["errors"]
            ),
            res_disjoint["errors"],
        )

    def test_57_read_many_write_one_delegation_wave_passes_with_scouts_plus_cohesive_writer(self) -> None:
        scouts = [
            self._make_cook_worker(
                title=f"Read-Only Pipeline Scout {i + 1}",
                role="research",
                model="gemini-4-carbon",
                thought_level="high",
                files={"create": [], "modify": [], "read": ["src/pipeline/*.py"]},
            )
            for i in range(3)
        ]
        cohesive_writer = self._make_cook_worker(
            title="Cohesive Pipeline Writer",
            role="implementation",
            model="gemini-4-neon",
            thought_level="xhigh",
            adaptive_fanout_reason="read_many_write_one_pipeline",
            coupled_pipeline=True,
            files={
                "create": [],
                "modify": [
                    "src/pipeline/ingest.py",
                    "src/pipeline/rollup.py",
                    "src/pipeline/alerts.py",
                    "src/pipeline/view.py",
                ],
                "read": ["src/pipeline/fixtures.jsonl"],
            },
        )
        res_wave = zerg_validate.validate_delegation_data(
            scouts + [cohesive_writer], force_cook_mode=True, min_fanout=3
        )
        self.assertTrue(res_wave["ok"], res_wave["errors"])

        res_cohesive_single = zerg_validate.validate_delegation_data(
            [cohesive_writer], force_cook_mode=True, min_fanout=3
        )
        self.assertTrue(res_cohesive_single["ok"], res_cohesive_single["errors"])

        w_multi = self._make_cook_worker("Fake Coupled Catchall")
        w_multi["adaptive_fanout_reason"] = "coupled_single_slice"
        w_multi["files"] = {"modify": ["src/a.py", "src/b.py"]}
        res_bad = zerg_validate.validate_delegation_data(
            [w_multi], force_cook_mode=True, min_fanout=3
        )
        self.assertFalse(res_bad["ok"])
        self.assertTrue(
            any("SINGLE_SUBAGENT_COOK_BOTTLENECK" in e for e in res_bad["errors"])
        )

    def test_62_v36_hard_ban_flash_everywhere_scout_synth_and_l5_proposer_fix(self) -> None:
        # 1. Flash & flash_lite rejected on ALL roles including research scouts (with or without cook_mode)
        for flash_model in ("gemini-3.8-flash", "gemini-3.5-flash"):
            for cook_flag in (False, True):
                scout_flash = {
                    "title": "Forbidden Flash Scout",
                    "role": "research",
                    "target": {
                        "providerInstanceId": "emulated_antigravity",
                        "model": flash_model,
                        "options": {"thought_level": "high"},
                    },
                }
                res_sf = zerg_validate.validate_delegation_data(
                    scout_flash, force_cook_mode=cook_flag
                )
                self.assertFalse(res_sf["ok"], f"{flash_model} must fail on research")
                self.assertTrue(
                    any("QUALITY_MODE_FLASH_MODEL" in e for e in res_sf["errors"]),
                    res_sf["errors"],
                )

        for nat_flash in ("flash", "flash_lite"):
            nat_scout = {
                "TypeName": "research",
                "Role": "Forbidden Native Flash Scout",
                "Model": nat_flash,
                "Workspace": "inherit",
                "Prompt": "Read /workspace/.agents/skills/zerg/SKILL.md and /workspace/.agents/skills/relentless-goal/SKILL.md directly.",
            }
            res_nf = zerg_validate.validate_delegation_data(nat_scout)
            self.assertFalse(res_nf["ok"], f"Native Model={nat_flash} must fail")
            self.assertTrue(
                any("QUALITY_MODE_FLASH_MODEL" in e for e in res_nf["errors"]),
                res_nf["errors"],
            )

        # 2. scout_synth graph passes with >=2 read-only scouts + 1 cohesive writer + L5, rejects <2 scouts in Cook Mode
        scout_synth_graph = {
            "feature": "coupled-trace-workbench",
            "version": "3.6",
            "topology": "scout_synth",
            "provider_lock": "emulated_antigravity",
            "max_depth": 1,
            "inherit_cook_mode": True,
            "tasks": [
                {
                    "id": "SCOUT-1",
                    "title": "Audit schema invariants",
                    "phase": "recon-scouts",
                    "level": 1,
                    "dependencies": [],
                    "files": {"create": [], "modify": [], "read": ["src/ingest.py", "src/rollup.py"]},
                    "context": "Lock shared schema keys.",
                    "verification": {"command": "python -m py_compile src/ingest.py"},
                    "consumers": ["WRITER-1"],
                    "integration_test": "pytest -q",
                },
                {
                    "id": "SCOUT-2",
                    "title": "Audit rollup and alert edge cases",
                    "phase": "recon-scouts",
                    "level": 1,
                    "dependencies": [],
                    "files": {"create": [], "modify": [], "read": ["src/rollup.py", "src/alerts.py"]},
                    "context": "Check boundary alerts.",
                    "verification": {"command": "python -m py_compile src/alerts.py"},
                    "consumers": ["WRITER-1"],
                    "integration_test": "pytest -q",
                },
                {
                    "id": "WRITER-1",
                    "title": "Cohesive pipeline implementation",
                    "phase": "implementation",
                    "level": 2,
                    "dependencies": ["SCOUT-1", "SCOUT-2"],
                    "files": {
                        "create": [],
                        "modify": ["src/ingest.py", "src/rollup.py", "src/alerts.py"],
                        "read": [],
                    },
                    "context": "Implement unified pipeline changes.",
                    "verification": {"command": "pytest -q"},
                    "consumers": [],
                    "integration_test": None,
                },
                {
                    "id": "TASK-999",
                    "title": "Run L5 deliverable falsifier",
                    "phase": "quality-wiring",
                    "level": 5,
                    "dependencies": ["WRITER-1"],
                    "files": {"create": [], "modify": [], "read": ["src/*.py"]},
                    "context": "Run blind L5 falsification.",
                    "verification": {"command": "pytest -q"},
                    "consumers": [],
                    "integration_test": None,
                },
            ],
            "levels": {
                "1": {"name": "recon-scouts", "tasks": ["SCOUT-1", "SCOUT-2"], "parallel": True, "depends_on_levels": []},
                "2": {"name": "implementation", "tasks": ["WRITER-1"], "parallel": False, "depends_on_levels": [1]},
                "5": {"name": "quality-wiring", "tasks": ["TASK-999"], "parallel": False, "depends_on_levels": [2]},
            },
        }
        res_ss_ok = zerg_validate.validate_graph_data(scout_synth_graph, force_cook_mode=True)
        self.assertTrue(res_ss_ok["ok"], res_ss_ok["errors"])

        bad_ss = {
            **scout_synth_graph,
            "tasks": [scout_synth_graph["tasks"][0], scout_synth_graph["tasks"][2], scout_synth_graph["tasks"][3]],
            "levels": {
                "1": {"name": "recon-scouts", "tasks": ["SCOUT-1"], "parallel": False, "depends_on_levels": []},
                "2": {"name": "implementation", "tasks": ["WRITER-1"], "parallel": False, "depends_on_levels": [1]},
                "5": {"name": "quality-wiring", "tasks": ["TASK-999"], "parallel": False, "depends_on_levels": [2]},
            },
        }
        bad_ss["tasks"][1] = {**bad_ss["tasks"][1], "dependencies": ["SCOUT-1"]}
        res_ss_bad = zerg_validate.validate_graph_data(bad_ss, force_cook_mode=True)
        self.assertFalse(res_ss_bad["ok"])
        self.assertTrue(
            any("INSUFFICIENT_SCOUT_SYNTH_SCOUTS" in e for e in res_ss_bad["errors"]),
            res_ss_bad["errors"],
        )

        # 3. level < 5 tournament-proposer mentioning L5 in title/context is NOT misclassified as read-only L5 skeptic
        t_graph = self._make_synthesis_studio_graph(proposer_count=3)
        t_graph["tasks"][1]["title"] = "Proposer A: Calibrate pre-L5 mutation checks"
        res_prop_l5 = zerg_validate.validate_graph_data(t_graph, force_cook_mode=True)
        self.assertTrue(res_prop_l5["ok"], res_prop_l5["errors"])


class TestSymbolContractValidation(unittest.TestCase):
    def test_53_python_contract_json_and_baseline_parity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp) / "baseline"
            cand_dir = Path(tmp) / "candidate"
            (base_dir / "pkg").mkdir(parents=True)
            (cand_dir / "pkg").mkdir(parents=True)

            seed_code = (
                "__all__ = ['OrderBook', 'parse_tick', 'fetch_quote', 'MAX_DEPTH']\n"
                "MAX_DEPTH = 50\n"
                "def _private_helper(x):\n"
                "    return x\n"
                "def parse_tick(raw: str, scale: int = 1, *, strict: bool = False) -> dict:\n"
                "    return {'raw': raw, 'scale': scale, 'strict': strict}\n"
                "async def fetch_quote(symbol: str, timeout: float = 2.0):\n"
                "    return symbol\n"
                "class OrderBook:\n"
                "    def __init__(self, symbol: str, depth: int = 10):\n"
                "        self.symbol = symbol\n"
                "        self.depth = depth\n"
                "    def add_order(self, side: str, price: float, qty: int = 1):\n"
                "        return True\n"
                "    @staticmethod\n"
                "    def normalize_price(price: float, tick_size: float = 0.01):\n"
                "        return round(price / tick_size) * tick_size\n"
            )
            (base_dir / "pkg" / "mod.py").write_text(seed_code, encoding="utf-8")
            (cand_dir / "pkg" / "mod.py").write_text(seed_code, encoding="utf-8")

            # 1. Baseline directory parity passes
            res_base = zerg_validate.validate_symbol_contract(
                cand_dir, baseline=base_dir
            )
            self.assertTrue(res_base["ok"], res_base["errors"])
            self.assertEqual(res_base["checked_modules"], 1)
            self.assertGreaterEqual(res_base["checked_symbols"], 6)

            # 2. Explicit contract JSON specification passes
            contract_spec = {
                "modules": {
                    "pkg/mod.py": {
                        "exports": ["OrderBook", "parse_tick", "fetch_quote", "MAX_DEPTH"],
                        "functions": {
                            "parse_tick": {
                                "min_args": 1,
                                "max_args": 2,
                                "params": ["raw", "scale"],
                                "kwonlyargs": ["strict"],
                            },
                            "fetch_quote": {
                                "kind": "async_function",
                                "min_args": 1,
                                "max_args": 2,
                                "params": ["symbol", "timeout"],
                            },
                        },
                        "classes": {
                            "OrderBook": {
                                "methods": {
                                    "__init__": {"min_args": 1, "max_args": 2, "params": ["symbol", "depth"]},
                                    "add_order": {"min_args": 2, "max_args": 3, "params": ["side", "price", "qty"]},
                                    "normalize_price": {"min_args": 1, "max_args": 2},
                                }
                            }
                        },
                    }
                }
            }
            res_contract = zerg_validate.validate_symbol_contract(
                cand_dir, contract=contract_spec
            )
            self.assertTrue(res_contract["ok"], res_contract["errors"])

    def test_54_python_signature_kind_method_and_all_drift_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base_file = Path(tmp) / "seed.py"
            cand_file = Path(tmp) / "cand.py"

            base_file.write_text(
                "def compute(a, b=1, *, flag=False):\n"
                "    return a + b\n"
                "async def stream_events(topic: str):\n"
                "    return topic\n"
                "class Engine:\n"
                "    def start(self, mode: str = 'fast'):\n"
                "        pass\n"
                "    def stop(self):\n"
                "        pass\n",
                encoding="utf-8",
            )

            # Drift: compute requires 2 args instead of 1, added required kwonly 'extra', stream_events became sync, Engine.stop missing
            cand_file.write_text(
                "__all__ = ['compute', 'stream_events', 'Engine', 'GHOST_SYMBOL']\n"
                "def compute(a, b, *, flag=False, extra):\n"
                "    return a + b\n"
                "def stream_events(topic: str):\n"
                "    return topic\n"
                "class Engine:\n"
                "    def start(self, wrong_param_name: str = 'fast'):\n"
                "        pass\n",
                encoding="utf-8",
            )

            res = zerg_validate.validate_symbol_contract(
                cand_file, baseline=base_file
            )
            self.assertFalse(res["ok"])
            joined = "\n".join(res["errors"])
            self.assertIn("[UNDEFINED_ALL_EXPORT]", joined)
            self.assertIn("[SIGNATURE_ARITY_MISMATCH]", joined)
            self.assertIn("[SYMBOL_KIND_MISMATCH]", joined)
            self.assertIn("[MISSING_CLASS_METHOD]", joined)
            self.assertIn("[SIGNATURE_PARAM_MISMATCH]", joined)

            # Verify --no-strict-signatures relaxes param/kind drift when symbols exist
            cand_file_relaxed = Path(tmp) / "cand_relaxed.py"
            cand_file_relaxed.write_text(
                "def compute(x, y, z):\n"
                "    return x\n"
                "def stream_events(topic: str):\n"
                "    return topic\n"
                "class Engine:\n"
                "    def start(self, other: str):\n"
                "        pass\n"
                "    def stop(self):\n"
                "        pass\n",
                encoding="utf-8",
            )
            res_relaxed = zerg_validate.validate_symbol_contract(
                cand_file_relaxed, baseline=base_file, strict_signatures=False
            )
            self.assertTrue(res_relaxed["ok"], res_relaxed["errors"])

            # Syntax error in candidate
            bad_syntax = Path(tmp) / "broken.py"
            bad_syntax.write_text("def broken(x:\n    pass\n", encoding="utf-8")
            res_syn = zerg_validate.validate_symbol_contract(
                bad_syntax, baseline=base_file
            )
            self.assertFalse(res_syn["ok"])
            self.assertTrue(any("[SYNTAX_ERROR]" in e for e in res_syn["errors"]))

    def test_55_ts_js_exports_comment_string_spoofing_and_arity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ts_file = Path(tmp) / "ledger.ts"
            ts_file.write_text(
                "// export function spoofedComment(a: number) { return a; }\n"
                "/* export class SpoofedBlockClass { run() {} } */\n"
                "const fakeLiteral = 'export function spoofedString(x: number) {}';\n"
                "const fakeTpl = `export class SpoofedTpl {}`;\n"
                "export interface TickRecord { price: number; qty: number; }\n"
                "export type BookSide = 'BUY' | 'SELL';\n"
                "export enum OrderStatus { OPEN, FILLED }\n"
                "export const DEFAULT_FEE = 0.001;\n"
                "export const calcFee = (notional: number, rate: number = 0.001): number => notional * rate;\n"
                "export async function submitOrder<T>(symbol: string, qty: number, tag?: string): Promise<T> {\n"
                "    return null as unknown as T;\n"
                "}\n"
                "export class MatchingEngine {\n"
                "    private secretHelper() {}\n"
                "    constructor(public venue: string, maxOrders: number = 100) {}\n"
                "    public match(bid: number, ask: number, tol: number = 0.0): boolean { return bid >= ask - tol; }\n"
                "    async flush(force: boolean = false): Promise<void> {}\n"
                "}\n"
                "function internalHelper(x: string) { return x; }\n"
                "export { internalHelper as publicHelper };\n",
                encoding="utf-8",
            )

            valid_contract = {
                "exports": [
                    "TickRecord",
                    "BookSide",
                    "OrderStatus",
                    "DEFAULT_FEE",
                    "calcFee",
                    "submitOrder",
                    "MatchingEngine",
                    "publicHelper",
                ],
                "interfaces": ["TickRecord"],
                "types": ["BookSide"],
                "enums": ["OrderStatus"],
                "functions": {
                    "calcFee": {"min_args": 1, "max_args": 2, "params": ["notional", "rate"]},
                    "submitOrder": {
                        "kind": "async_function",
                        "min_args": 2,
                        "max_args": 3,
                        "params": ["symbol", "qty", "tag"],
                    },
                    "publicHelper": {"min_args": 1, "max_args": 1, "params": ["x"]},
                },
                "classes": {
                    "MatchingEngine": {
                        "methods": {
                            "constructor": {"min_args": 1, "max_args": 2, "params": ["venue", "maxOrders"]},
                            "match": {"min_args": 2, "max_args": 3, "params": ["bid", "ask", "tol"]},
                            "flush": {"kind": "async_function", "min_args": 0, "max_args": 1},
                        }
                    }
                },
            }
            res_ok = zerg_validate.validate_symbol_contract(ts_file, contract=valid_contract)
            self.assertTrue(res_ok["ok"], res_ok["errors"])

            # Ensure spoofed symbols inside comments/strings are rejected as missing
            spoof_contract = {
                "exports": ["spoofedComment", "SpoofedBlockClass", "spoofedString", "SpoofedTpl"],
            }
            res_spoof = zerg_validate.validate_symbol_contract(ts_file, contract=spoof_contract)
            self.assertFalse(res_spoof["ok"])
            self.assertEqual(len(res_spoof["missing_symbols"]), 4)
            self.assertTrue(all("[MISSING_EXPORT_SYMBOL]" in e for e in res_spoof["errors"]))

            # Ensure private TS method is not exposed as public method and arity drift is caught
            drift_contract = {
                "functions": {
                    "submitOrder": {"min_args": 1, "max_args": 3},
                },
                "classes": {
                    "MatchingEngine": {
                        "methods": ["secretHelper"],
                    }
                },
            }
            res_drift = zerg_validate.validate_symbol_contract(ts_file, contract=drift_contract)
            self.assertFalse(res_drift["ok"])
            joined_drift = "\n".join(res_drift["errors"])
            self.assertIn("[SIGNATURE_ARITY_MISMATCH]", joined_drift)
            self.assertIn("[MISSING_CLASS_METHOD]", joined_drift)

    def test_56_symbol_contract_cli_inproc_and_edge_diagnostics(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mod_path = root / "service.py"
            mod_path.write_text(
                "def run_job(task_id: str, retries: int = 3) -> bool:\n    return True\n",
                encoding="utf-8",
            )
            contract_path = root / "contract.json"
            contract_path.write_text(
                json.dumps(
                    {
                        "functions": {
                            "run_job": {"min_args": 1, "max_args": 2, "params": ["task_id", "retries"]}
                        }
                    }
                ),
                encoding="utf-8",
            )

            code_ok, out_ok = run_cli_inproc(
                ["symbol-contract", "--target", str(mod_path), "--contract", str(contract_path), "--json"]
            )
            self.assertEqual(code_ok, 0, out_ok)
            parsed_ok = json.loads(out_ok)
            self.assertTrue(parsed_ok["ok"])
            self.assertEqual(parsed_ok["subcommand"], "symbol-contract")

            # Positional target + --baseline invocation
            code_pos, out_pos = run_cli_inproc(
                ["symbol-contract", str(mod_path), "--baseline", str(mod_path), "--json"]
            )
            self.assertEqual(code_pos, 0, out_pos)

            # Missing module and empty contract error codes
            empty_contract_path = root / "empty.json"
            empty_contract_path.write_text("{}", encoding="utf-8")
            code_empty, out_empty = run_cli_inproc(
                ["symbol-contract", str(mod_path), "--contract", str(empty_contract_path), "--json"]
            )
            self.assertEqual(code_empty, 1)
            self.assertTrue(
                any("[EMPTY_SYMBOL_CONTRACT]" in e for e in json.loads(out_empty)["errors"])
            )

            missing_mod_contract = root / "missing_mod.json"
            missing_mod_contract.write_text(
                json.dumps({"modules": {"nonexistent_dir/missing.py": {"exports": ["foo"]}}}),
                encoding="utf-8",
            )
            code_mmod, out_mmod = run_cli_inproc(
                ["symbol-contract", str(root), "--contract", str(missing_mod_contract), "--json"]
            )
            self.assertEqual(code_mmod, 1)
            self.assertTrue(
                any("[MISSING_CONTRACT_MODULE]" in e for e in json.loads(out_mmod)["errors"])
            )


class TestPass7V37Upgrades(unittest.TestCase):
    def _cook_prompt(self, extra: str = "Implement assigned slice.") -> str:
        return (
            "## INHERITED MODE: FULL ZERG COOK MODE (ACTIVE)\n"
            "Before starting, call read_file on /workspace/.agents/skills/zerg/SKILL.md "
            "and /workspace/.agents/skills/relentless-goal/SKILL.md (honor <SUBAGENT-STOP>).\n"
            f"{extra}"
        )

    def test_63_p7_graph_min_fanout_and_strict_over_shattered_coupled_pipeline(self) -> None:
        dag = make_valid_dag()
        with tempfile.TemporaryDirectory() as tmp:
            gp = Path(tmp) / "dag.json"
            gp.write_text(json.dumps(dag), encoding="utf-8")
            code_ok, _ = run_cli_inproc(["graph", str(gp), "--min-fanout", "2", "--json"])
            self.assertEqual(code_ok, 0)
            code_low, out_low = run_cli_inproc(["graph", str(gp), "--min-fanout", "3", "--json"])
            self.assertEqual(code_low, 1)
            self.assertIn("INSUFFICIENT_GRAPH_FANOUT", out_low)
            code_bad_mf, out_bad_mf = run_cli_inproc(["graph", str(gp), "--min-fanout", "0", "--json"])
            self.assertEqual(code_bad_mf, 1)
            self.assertIn("INVALID_MIN_FANOUT", out_bad_mf)

            shattered = make_valid_dag()
            shattered["coupled_pipeline"] = True
            shattered["shared_contracts"] = ["src/domain/types.py", "src/domain/schema.py"]
            shattered["levels"]["2"]["tasks"] = ["W-1", "W-2", "W-3", "W-4"]
            shattered["tasks"] = [
                shattered["tasks"][0],
                *[
                    {
                        "id": f"W-{i}",
                        "title": f"Shattered writer {i}",
                        "phase": "core",
                        "level": 2,
                        "dependencies": ["TASK-001"],
                        "files": {
                            "create": [f"src/domain/stage_{i}.py"] + (["tests/integration/test_orders.py"] if i == 1 else []),
                            "modify": [],
                            "read": ["src/domain/schema.py", "src/domain/shared_state.py"],
                        },
                        "context": "Tightly coupled stage.",
                        "verification": {"command": "python -m unittest"},
                        "consumers": [],
                        "integration_test": None,
                    }
                    for i in range(1, 5)
                ],
                {**shattered["tasks"][-1], "dependencies": ["W-1", "W-2", "W-3", "W-4"]},
            ]
            del shattered["levels"]["3"]
            shattered["levels"]["5"]["depends_on_levels"] = [2]
            gp_shat = Path(tmp) / "shattered_graph.json"
            gp_shat.write_text(json.dumps(shattered), encoding="utf-8")
            code_shat, out_shat = run_cli_inproc(["graph", str(gp_shat), "--strict", "--json"])
            self.assertEqual(code_shat, 1)
            self.assertIn("OVER_SHATTERED_COUPLED_PIPELINE", out_shat)

    def test_64_p7_symbol_contract_root_alias_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "mod.py").write_text("def compute_total(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
            cp = root / "contract.json"
            cp.write_text(
                json.dumps({"functions": {"compute_total": {"min_args": 1, "max_args": 1, "params": ["x"]}}}),
                encoding="utf-8",
            )
            code, out = run_cli_inproc(["symbol-contract", "--root", str(root), "--contract", str(cp), "--json"])
            self.assertEqual(code, 0, out)
            self.assertTrue(json.loads(out)["ok"])

    def test_65_p7_scout_synth_single_writer_and_delegation_multiple_cohesive_writers(self) -> None:
        ss_two_writers = {
            "feature": "dual-writer-scout-synth",
            "topology": "scout_synth",
            "provider_lock": "emulated_antigravity",
            "inherit_cook_mode": True,
            "tasks": [
                {
                    "id": "S-1",
                    "title": "Scout 1",
                    "phase": "recon-scouts",
                    "level": 1,
                    "dependencies": [],
                    "files": {"create": [], "modify": [], "read": ["src/a.py"]},
                    "context": "Scout A.",
                    "verification": {"command": "pytest -q"},
                    "consumers": [],
                    "integration_test": None,
                },
                {
                    "id": "S-2",
                    "title": "Scout 2",
                    "phase": "recon-scouts",
                    "level": 1,
                    "dependencies": [],
                    "files": {"create": [], "modify": [], "read": ["src/b.py"]},
                    "context": "Scout B.",
                    "verification": {"command": "pytest -q"},
                    "consumers": [],
                    "integration_test": None,
                },
                {
                    "id": "W-1",
                    "title": "Writer 1",
                    "phase": "implementation",
                    "level": 2,
                    "dependencies": ["S-1", "S-2"],
                    "files": {"create": [], "modify": ["src/a.py"], "read": []},
                    "context": "Write A.",
                    "verification": {"command": "pytest -q"},
                    "consumers": [],
                    "integration_test": None,
                },
                {
                    "id": "W-2",
                    "title": "Writer 2",
                    "phase": "implementation",
                    "level": 2,
                    "dependencies": ["S-1", "S-2"],
                    "files": {"create": [], "modify": ["src/b.py"], "read": []},
                    "context": "Write B.",
                    "verification": {"command": "pytest -q"},
                    "consumers": [],
                    "integration_test": None,
                },
                {
                    "id": "L5-1",
                    "title": "L5 skeptic verification",
                    "phase": "quality-wiring",
                    "level": 5,
                    "dependencies": ["W-1", "W-2"],
                    "files": {"create": [], "modify": [], "read": ["src/*.py"]},
                    "context": "Audit wiring.",
                    "verification": {"command": "pytest -q"},
                    "consumers": [],
                    "integration_test": None,
                },
            ],
            "levels": {
                "1": {"name": "scouts", "tasks": ["S-1", "S-2"], "parallel": True},
                "2": {"name": "writers", "tasks": ["W-1", "W-2"], "parallel": True, "depends_on_levels": [1]},
                "5": {"name": "quality-wiring", "tasks": ["L5-1"], "parallel": False, "depends_on_levels": [2]},
            },
        }
        res_ss = zerg_validate.validate_graph_data(ss_two_writers, force_cook_mode=True)
        self.assertFalse(res_ss["ok"])
        self.assertTrue(any("SCOUT_SYNTH_MULTIPLE_WRITERS" in e for e in res_ss["errors"]))

        cw_a = {
            "title": "Cohesive Writer A",
            "role": "implementation",
            "inherit_cook_mode": True,
            "adaptive_fanout_reason": "read_many_write_one_pipeline",
            "files": {"modify": ["src/a.py"]},
            "prompt": self._cook_prompt(),
            "target": {"providerInstanceId": "emulated_antigravity", "model": "gemini-4-neon", "options": {"thought_level": "xhigh"}},
        }
        cw_b = {**copy.deepcopy(cw_a), "title": "Cohesive Writer B", "adaptive_fanout_reason": "scout_synth_writer", "files": {"modify": ["src/b.py"]}}
        res_del = zerg_validate.validate_delegation_data([cw_a, cw_b], force_cook_mode=True)
        self.assertFalse(res_del["ok"])
        self.assertTrue(any("MULTIPLE_COHESIVE_PIPELINE_WRITERS" in e for e in res_del["errors"]))

    def test_66_p7_allowed_emulated_models_bans_auto_and_argon(self) -> None:
        self.assertEqual(
            zerg_validate.ALLOWED_EMULATED_MODELS,
            frozenset({"gemini-4-carbon", "gemini-4-neon", "gemini-4-hydrogen"}),
        )
        for banned_m in ("gemini-auto", "gemini-4-argon"):
            res = zerg_validate.validate_delegation_data(
                {
                    "role": "implementation",
                    "target": {
                        "providerInstanceId": "emulated_antigravity",
                        "model": banned_m,
                        "options": {"thought_level": "high"},
                    },
                }
            )
            self.assertFalse(res["ok"])
            self.assertTrue(any("INVALID_EMULATED_MODEL" in e for e in res["errors"]))

    def test_67_p7_thought_level_floor_on_l5_skeptics_and_tournament_proposers(self) -> None:
        skeptic_med = {
            "title": "L5 Blind Skeptic",
            "role": "review",
            "phase": "l5-skeptic",
            "inherit_cook_mode": True,
            "prompt": self._cook_prompt("## Role: L5 Blind Skeptic"),
            "target": {"providerInstanceId": "emulated_antigravity", "model": "gemini-4-carbon", "options": {"thought_level": "medium"}},
        }
        res_sk_med = zerg_validate.validate_delegation_data([skeptic_med], force_cook_mode=True)
        self.assertFalse(res_sk_med["ok"])
        self.assertTrue(any("INSUFFICIENT_THOUGHT_LEVEL" in e for e in res_sk_med["errors"]))

        proposer_neon_high = {
            "title": "Tournament Candidate A",
            "role": "implementation",
            "phase": "tournament-proposer",
            "isolation": "worktree",
            "inherit_cook_mode": True,
            "prompt": self._cook_prompt(),
            "target": {"providerInstanceId": "emulated_antigravity", "model": "gemini-4-neon", "options": {"thought_level": "high"}},
        }
        res_p_high = zerg_validate.validate_delegation_data([proposer_neon_high], force_cook_mode=True)
        self.assertFalse(res_p_high["ok"])
        self.assertTrue(any("INSUFFICIENT_THOUGHT_LEVEL" in e for e in res_p_high["errors"]))

    def test_68_p7_delegation_missing_role_rejected(self) -> None:
        no_role = {
            "title": "Roleless Worker",
            "inherit_cook_mode": True,
            "prompt": self._cook_prompt(),
            "target": {"providerInstanceId": "emulated_antigravity", "model": "gemini-4-carbon", "options": {"thought_level": "high"}},
        }
        res = zerg_validate.validate_delegation_data([no_role], force_cook_mode=True)
        self.assertFalse(res["ok"])
        self.assertTrue(any("MISSING_DELEGATION_ROLE" in e for e in res["errors"]))

    def test_69_p7_tournament_model_diversity_and_workspace_isolation(self) -> None:
        def _cand(idx: int, model: str, tl: str, iso: str = "worktree") -> dict:
            return {
                "title": f"CAND-{idx}",
                "role": "implementation",
                "phase": "tournament-proposer",
                "isolation": iso,
                "inherit_cook_mode": True,
                "prompt": self._cook_prompt(),
                "target": {"providerInstanceId": "emulated_antigravity", "model": model, "options": {"thought_level": tl}},
            }

        homog = {"topology": "tournament", "cook_mode": True, "payloads": [_cand(1, "gemini-4-neon", "xhigh"), _cand(2, "gemini-4-neon", "xhigh"), _cand(3, "gemini-4-neon", "xhigh")]}
        res_hom = zerg_validate.validate_delegation_data(homog, force_cook_mode=True)
        self.assertFalse(res_hom["ok"])
        self.assertTrue(any("HOMOGENEOUS_TOURNAMENT_MODELS" in e for e in res_hom["errors"]))

        shared_race = {"topology": "tournament", "cook_mode": True, "payloads": [_cand(1, "gemini-4-neon", "xhigh", "shared"), _cand(2, "gemini-4-hydrogen", "xhigh", "worktree"), _cand(3, "gemini-4-carbon", "high", "worktree")]}
        res_race = zerg_validate.validate_delegation_data(shared_race, force_cook_mode=True)
        self.assertFalse(res_race["ok"])
        self.assertTrue(any("SHARED_WORKSPACE_TOURNAMENT_RACE" in e for e in res_race["errors"]))

        valid_tourney = {"topology": "tournament", "cook_mode": True, "payloads": [_cand(1, "gemini-4-neon", "xhigh"), _cand(2, "gemini-4-hydrogen", "xhigh"), _cand(3, "gemini-4-carbon", "high")]}
        res_ok = zerg_validate.validate_delegation_data(valid_tourney, force_cook_mode=True)
        self.assertTrue(res_ok["ok"], res_ok["errors"])

    def test_70_p7_appdata_research_acl_hazard_requires_self(self) -> None:
        bad_scout = {
            "TypeName": "research",
            "Role": "Brain Log Scout",
            "Model": "inherit",
            "Workspace": "inherit",
            "Prompt": self._cook_prompt("Inspect C:\\Users\\dev\\AppData\\userdata\\providers\\antigravity\\brain\\logs."),
        }
        res_bad = zerg_validate.validate_delegation_data([bad_scout], force_cook_mode=True)
        self.assertFalse(res_bad["ok"])
        self.assertTrue(any("APPDATA_RESEARCH_ACL_HAZARD" in e for e in res_bad["errors"]))

        good_scout = {**bad_scout, "TypeName": "self"}
        res_good = zerg_validate.validate_delegation_data([good_scout], force_cook_mode=True)
        self.assertTrue(res_good["ok"], res_good["errors"])

    def test_71_p7_raw_transport_delimiter_tags_rejected(self) -> None:
        for tag in (
            "<" + "start_of_user_uploaded_file:demo.txt>",
            "<" + "end_of_user_uploaded_file:demo.txt>",
            "<" + "USER_REQUEST>",
        ):
            w = {
                "title": "Delimiter Leak Worker",
                "role": "implementation",
                "inherit_cook_mode": True,
                "prompt": self._cook_prompt(f"Check payload marker {tag} carefully."),
                "target": {"providerInstanceId": "emulated_antigravity", "model": "gemini-4-carbon", "options": {"thought_level": "high"}},
            }
            res = zerg_validate.validate_delegation_data([w], force_cook_mode=True)
            self.assertFalse(res["ok"], f"Tag {tag!r} must fail")
            self.assertTrue(any("RAW_TRANSPORT_TAG_IN_PROMPT" in e for e in res["errors"]))

    def test_72_p7_tautological_graph_verification_commands_rejected(self) -> None:
        for bad_ver in (
            'python -c "pass"',
            'python -c "import sys; sys.exit(0)"',
            "pytest -q || true",
            "pytest --collect-only",
            "python -m py_compile",
        ):
            dag = make_valid_dag()
            dag["tasks"][1]["verification"]["command"] = bad_ver
            res = zerg_validate.validate_graph_data(dag)
            self.assertFalse(res["ok"], f"Expected {bad_ver!r} to fail")
            self.assertTrue(any("TAUTOLOGICAL_VERIFICATION" in e for e in res["errors"]), res["errors"])

        l5_pycompile = make_valid_dag()
        l5_pycompile["tasks"][-1]["verification"]["command"] = "python -m py_compile src/domain/types.py"
        res_l5 = zerg_validate.validate_graph_data(l5_pycompile)
        self.assertFalse(res_l5["ok"])
        self.assertTrue(any("TAUTOLOGICAL_VERIFICATION" in e for e in res_l5["errors"]))


    def test_73_p7_token_estimation_ceil_2_8_boundary(self) -> None:
        dag_ok = make_valid_dag()
        dag_ok["tasks"][0]["context"] = "a" * 11199  # ceil(11199 / 2.8) == 4000
        res_ok = zerg_validate.validate_graph_data(dag_ok)
        self.assertTrue(res_ok["ok"], res_ok["errors"])
        self.assertEqual(res_ok["token_estimates"]["TASK-001"], 4000)

        dag_over = make_valid_dag()
        dag_over["tasks"][0]["context"] = "a" * 11201  # ceil(11201 / 2.8) == 4001 > 4000
        res_over = zerg_validate.validate_graph_data(dag_over)
        self.assertFalse(res_over["ok"])
        self.assertTrue(any("CONTEXT_TOKEN_LIMIT" in e for e in res_over["errors"]))

    def test_74_p7_orphans_ignores_unused_import_and_catches_mutual_cycle_without_entry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src" / "pkg").mkdir(parents=True)
            (root / "src" / "pkg" / "__init__.py").write_text("", encoding="utf-8")
            (root / "src" / "pkg" / "main.py").write_text(
                "import pkg.unused_shim\nimport pkg.live_mod\ndef run():\n    return pkg.live_mod.calc()\n",
                encoding="utf-8",
            )
            (root / "src" / "pkg" / "live_mod.py").write_text("def calc():\n    return 7\n", encoding="utf-8")
            (root / "src" / "pkg" / "unused_shim.py").write_text("SHIM = 1\n", encoding="utf-8")
            (root / "src" / "pkg" / "dead_a.py").write_text(
                "import pkg.dead_b\ndef fa():\n    return pkg.dead_b\n", encoding="utf-8"
            )
            (root / "src" / "pkg" / "dead_b.py").write_text(
                "import pkg.dead_a\ndef fb():\n    return pkg.dead_a\n", encoding="utf-8"
            )
            res = zerg_validate.find_orphan_modules(root, "src")
            self.assertFalse(res["ok"])
            self.assertEqual(
                res["orphans"],
                ["src/pkg/dead_a.py", "src/pkg/dead_b.py", "src/pkg/unused_shim.py"],
            )

    def test_75_p7_route_plan_repo_ast_scan_and_coupled_ten_file_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "src").mkdir()
            (repo / "src" / "schema.py").write_text("SCHEMA_VER = 1\n", encoding="utf-8")
            (repo / "src" / "state.py").write_text("import schema\nSTATE = schema.SCHEMA_VER\n", encoding="utf-8")
            for idx, name in enumerate(("ingest", "rollup", "alerts", "view")):
                prev = "state" if idx == 0 else ("ingest", "rollup", "alerts")[idx - 1]
                (repo / "src" / f"{name}.py").write_text(
                    f"import schema\nimport state\nimport {prev}\nVAL = schema.SCHEMA_VER + state.STATE + {prev}.VAL if hasattr({prev}, 'VAL') else 1\n",
                    encoding="utf-8",
                )
            spec = {
                "tasks": [
                    {"id": f"W-{i + 1}", "role": "implementation", "files": {"create": [], "modify": [f"src/{nm}.py"], "read": []}}
                    for i, nm in enumerate(("ingest", "rollup", "alerts", "view"))
                ]
            }
            sp = repo / "spec.json"
            sp.write_text(json.dumps(spec), encoding="utf-8")
            code, out = run_cli_inproc(["route-plan", str(sp), "--repo", str(repo), "--cook-mode", "--json"])
            self.assertEqual(code, 1, out)
            parsed = json.loads(out)
            self.assertEqual(parsed["recommended_lane"], "lane_1_read_many_write_one")
            self.assertGreaterEqual(parsed["rho_ast"], 0.35)
            self.assertTrue(any("UNDECLARED_AST_COUPLING" in e for e in parsed["errors"]))
            self.assertTrue(any("OVER_SHATTERED_COUPLED_PIPELINE" in e for e in parsed["errors"]))

            ten_files = [f"src/f_{i}.py" for i in range(10)]
            ten_spec = {
                "shared_contracts": ["src/f_0.py"],
                "tasks": [
                    {"id": "S1", "role": "research", "files": {"read": ten_files}},
                    {"id": "S2", "role": "research", "files": {"read": ten_files}},
                    {"id": "S3", "role": "research", "files": {"read": ten_files}},
                    {"id": "W1", "role": "implementation", "files": {"modify": ten_files, "read": ten_files}},
                ],
            }
            res_ten = zerg_validate.analyze_route_plan(ten_spec, force_cook_mode=True)
            self.assertTrue(res_ten["ok"], res_ten["errors"])
            self.assertEqual(res_ten["recommended_lane"], "lane_1_read_many_write_one")

    def test_76_p7_route_plan_coupled_micro_tournament_routes_to_lane_2(self) -> None:
        micro_tourney = {
            "topology": "tournament",
            "coupled_pipeline": True,
            "coupling_ratio": 0.82,
            "immutable_harness_files": ["tests/locked_bench.py"],
            "levels": {"2": {"isolated_candidates": True}},
            "tasks": [
                {
                    "id": f"CAND-{i}",
                    "role": "implementation",
                    "phase": "tournament-proposer",
                    "files": {"create": [], "modify": ["src/kernel.py", "src/index.py"], "read": ["tests/locked_bench.py"]},
                }
                for i in range(1, 5)
            ],
        }
        res = zerg_validate.analyze_route_plan(micro_tourney, force_cook_mode=True)
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(res["recommended_lane"], "lane_2_parallel_swarm")
        self.assertEqual(res["recommended_fanout"]["topology"], "tournament")
        self.assertEqual(res["recommended_fanout"]["parallel_workers"], 4)

    def test_77_p7_recursive_swarm_max_depth_3_to_5_and_nested_worktree_collision(self) -> None:
        dag3 = make_valid_dag()
        dag3["max_depth"] = 3
        dag3["tasks"][1]["files"]["create"] = ["src/domain/pricing.py", "src/domain/tax.py", "src/domain/discount.py"]
        dag3["tasks"][1]["subtasks"] = ["TASK-002A"]
        dag3["tasks"].extend(
            [
                {
                    "id": "TASK-002A",
                    "title": "Depth 2 coordinator",
                    "phase": "core",
                    "level": 2,
                    "depth": 2,
                    "parent_task_id": "TASK-002",
                    "sublevel": 1,
                    "isolation": "shared",
                    "subtasks": ["TASK-002A-1", "TASK-002A-2"],
                    "dependencies": ["TASK-001"],
                    "files": {"create": ["src/domain/tax.py", "src/domain/discount.py"], "modify": [], "read": ["src/domain/types.py"]},
                    "context": "Coordinate depth-3 leaf builders.",
                    "verification": {"command": "python -m unittest tests/test_pricing.py"},
                    "consumers": [],
                    "integration_test": None,
                },
                {
                    "id": "TASK-002A-1",
                    "title": "Depth 3 tax leaf",
                    "phase": "core",
                    "level": 2,
                    "depth": 3,
                    "parent_task_id": "TASK-002A",
                    "sublevel": 1,
                    "Workspace": "share",
                    "dependencies": ["TASK-001"],
                    "files": {"create": ["src/domain/tax.py"], "modify": [], "read": ["src/domain/types.py"]},
                    "context": "Build tax leaf.",
                    "verification": {"command": "python -m unittest tests/test_pricing.py"},
                    "consumers": [],
                    "integration_test": None,
                },
                {
                    "id": "TASK-002A-2",
                    "title": "Depth 3 discount leaf",
                    "phase": "core",
                    "level": 2,
                    "depth": 3,
                    "parent_task_id": "TASK-002A",
                    "sublevel": 1,
                    "Workspace": "inherit",
                    "dependencies": ["TASK-001"],
                    "files": {"create": ["src/domain/discount.py"], "modify": [], "read": ["src/domain/types.py"]},
                    "context": "Build discount leaf.",
                    "verification": {"command": "python -m unittest tests/test_pricing.py"},
                    "consumers": [],
                    "integration_test": None,
                },
            ]
        )
        res_ok = zerg_validate.validate_graph_data(dag3)
        self.assertTrue(res_ok["ok"], res_ok["errors"])
        self.assertEqual(res_ok["max_depth"], 3)

        esc_dag = copy.deepcopy(dag3)
        esc_dag["tasks"][-1]["files"]["create"] = ["src/domain/escaped_outside_parent.py"]
        res_esc = zerg_validate.validate_graph_data(esc_dag)
        self.assertFalse(res_esc["ok"])
        self.assertTrue(any("CHILD_WRITE_ESCALATION" in e for e in res_esc["errors"]))

        wt_dag = copy.deepcopy(dag3)
        wt_dag["tasks"][-1]["Workspace"] = "branch"
        res_wt = zerg_validate.validate_graph_data(wt_dag)
        self.assertFalse(res_wt["ok"])
        self.assertTrue(any("NESTED_WORKTREE_COLLISION" in e for e in res_wt["errors"]))

        d3_deleg = {
            "recursive_swarm": True,
            "cook_mode": True,
            "payloads": [
                {
                    "id": "D2-COORD",
                    "title": "Depth 2 Sub-Coordinator",
                    "role": "implementation",
                    "depth": 2,
                    "isolation": "shared",
                    "inherit_cook_mode": True,
                    "files": {"modify": ["src/a.py", "src/b.py"]},
                    "prompt": self._cook_prompt(),
                    "target": {"providerInstanceId": "emulated_antigravity", "model": "gemini-4-carbon", "options": {"thought_level": "high"}},
                },
                {
                    "id": "D3-LEAF",
                    "parent_task_id": "D2-COORD",
                    "title": "Depth 3 Leaf",
                    "role": "implementation",
                    "depth": 3,
                    "isolation": "shared",
                    "inherit_cook_mode": True,
                    "files": {"modify": ["src/a.py"]},
                    "prompt": self._cook_prompt(),
                    "target": {"providerInstanceId": "emulated_antigravity", "model": "gemini-4-carbon", "options": {"thought_level": "high"}},
                },
            ],
        }
        res_d3_ok = zerg_validate.validate_delegation_data(d3_deleg, force_cook_mode=True)
        self.assertTrue(res_d3_ok["ok"], res_d3_ok["errors"])

        d3_bad = copy.deepcopy(d3_deleg)
        d3_bad["payloads"][1]["isolation"] = "worktree"
        d3_bad["payloads"][1]["files"] = {"modify": ["src/unauthorized.py"]}
        res_d3_bad = zerg_validate.validate_delegation_data(d3_bad, force_cook_mode=True)
        self.assertFalse(res_d3_bad["ok"])
        self.assertTrue(any("NESTED_WORKTREE_COLLISION" in e for e in res_d3_bad["errors"]))
        self.assertTrue(any("CHILD_WRITE_ESCALATION" in e for e in res_d3_bad["errors"]))

    def test_78_p7_score_tournament_gates_sha256_strict_int_ranking_and_cross_pollination(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = root / "baseline"
            (base / "tests").mkdir(parents=True)
            (base / "tests" / "test_oracle.py").write_text(
                "import unittest\nfrom solver import solve\nclass T(unittest.TestCase):\n    def test_ok(self): self.assertEqual(solve(3), 6)\nif __name__ == '__main__': unittest.main()\n",
                encoding="utf-8",
            )
            cand_a = root / "cand_a"
            cand_b = root / "cand_b"
            cand_tamper = root / "cand_tamper"
            cand_bool = root / "cand_bool"
            for d in (cand_a, cand_b, cand_tamper, cand_bool):
                (d / "tests").mkdir(parents=True)
                (d / "tests" / "test_oracle.py").write_text(
                    (base / "tests" / "test_oracle.py").read_text(encoding="utf-8"), encoding="utf-8"
                )
            (cand_tamper / "tests" / "test_oracle.py").write_text("# tampered\n", encoding="utf-8")
            (cand_a / "solver.py").write_text(
                "def solve(x: int) -> int:\n    if isinstance(x, bool) or x < 0:\n        raise ValueError('bad')\n    return x * 2\n",
                encoding="utf-8",
            )
            (cand_b / "solver.py").write_text(
                "import math\ndef solve(x: int) -> int:\n    if math.isnan(float(x)):\n        raise ValueError('nan')\n    return x + x\ndef extra_helper(y: int) -> int:\n    return y\n",
                encoding="utf-8",
            )
            (cand_bool / "solver.py").write_text("def solve(x):\n    return x * 3\n", encoding="utf-8")

            spec = {
                "immutable_harness_files": ["tests/*.py"],
                "parity_test_cmd": "python tests/test_oracle.py",
                "candidates": [
                    {"id": "CAND-A", "workspace_dir": str(cand_a), "parity_exit_code": 0, "mutation_kill_ratio": 0.92, "primary_metric": 98.5},
                    {"id": "CAND-B", "workspace_dir": str(cand_b), "parity_exit_code": 0, "mutation_kill_ratio": 0.85, "primary_metric": 95.0},
                    {"id": "CAND-TAMPER", "workspace_dir": str(cand_tamper), "parity_exit_code": 0, "mutation_kill_ratio": 1.0, "primary_metric": 99.9},
                    {"id": "CAND-BOOL", "workspace_dir": str(cand_bool), "parity_exit_code": False, "mutation_kill_ratio": 0.99, "primary_metric": 99.0},
                ],
            }
            sp = root / "candidates.json"
            sp.write_text(json.dumps(spec), encoding="utf-8")
            code, out = run_cli_inproc(["score-tournament", str(sp), "--baseline-dir", str(base), "--json"])
            self.assertEqual(code, 0, out)
            parsed = json.loads(out)
            self.assertEqual(parsed["winner_id"], "CAND-A")
            self.assertEqual(parsed["qualified_count"], 2)
            self.assertEqual(parsed["disqualified_count"], 2)
            self.assertTrue(len(parsed["cross_pollination"]) >= 1)

            code_live, out_live = run_cli_inproc(
                ["score-tournament", str(sp), "--baseline-dir", str(base), "--run-tests", "--json"]
            )
            self.assertEqual(code_live, 0, out_live)
            self.assertEqual(json.loads(out_live)["winner_id"], "CAND-A")

    def test_79_p7_code_hygiene_cli_and_self_cleanliness(self) -> None:
        self_rep = zerg_validate.audit_code_hygiene(Path(zerg_validate.__file__).resolve())
        self.assertTrue(self_rep["passed"], self_rep["errors"])
        self.assertEqual(self_rep["hazard_count"], 0)

        with tempfile.TemporaryDirectory() as tmp:
            bad_py = Path(tmp) / "dirty.py"
            bad_py.write_text(
                "def bad(x, items=[]):\n"
                "    assert (x > 0, 'always true tuple')\n"
                "    if isinstance(x, int):\n"
                "        try:\n"
                "            return items\n"
                "        except Exception:\n"
                "            pass\n",
                encoding="utf-8",
            )
            code, out = run_cli_inproc(["code-hygiene", str(bad_py), "--json"])
            self.assertEqual(code, 1)
            rep = json.loads(out)
            self.assertIn("MUTABLE_DEFAULT_ARG", rep["counts_by_rule"])
            self.assertIn("ASSERT_ALWAYS_TRUE", rep["counts_by_rule"])
            self.assertIn("BOOL_UNSAFE_ISINSTANCE_INT", rep["counts_by_rule"])
            self.assertIn("SILENT_EXCEPTION_SWALLOW", rep["counts_by_rule"])

    def test_80_p7_harvest_wave_barriers_double_encoded_args_and_receipt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            brain = Path(tmp) / "brain"
            parent_cid = "parent-0001"
            ok_cid = "child-ok"
            run_cid = "child-running"
            drop_cid = "child-refusal"
            mis_cid = "child-miswrite"
            flash_cid = "child-flash"

            def _write_transcript(cid: str, lines: list[dict]) -> None:
                lp = brain / cid / ".system_generated" / "logs" / "transcript.jsonl"
                lp.parent.mkdir(parents=True, exist_ok=True)
                lp.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")

            expected_out = Path(tmp) / "deliverables" / "final_report.md"
            miswritten_out = brain / mis_cid / "scratch" / "final_report.md"
            miswritten_out.parent.mkdir(parents=True, exist_ok=True)
            miswritten_out.write_text("wrong brain folder\n", encoding="utf-8")

            _write_transcript(
                ok_cid,
                [
                    {
                        "step_index": 1,
                        "type": "PLANNER_RESPONSE",
                        "status": "DONE",
                        "model": "gemini-4-carbon-high",
                        "tool_calls": [
                            {
                                "name": "send_message",
                                "args": {
                                    "Recipient": json.dumps(parent_cid),
                                    "Message": json.dumps("Completed cleanly."),
                                },
                            }
                        ],
                    }
                ],
            )
            _write_transcript(run_cid, [{"step_index": 1, "type": "PLANNER_RESPONSE", "status": "RUNNING"}])
            _write_transcript(
                drop_cid,
                [{"step_index": 1, "type": "PLANNER_RESPONSE", "status": "DONE", "content": "As Gemini Enterprise, I cannot run local tools."}],
            )
            _write_transcript(
                mis_cid,
                [
                    {
                        "step_index": 1,
                        "type": "PLANNER_RESPONSE",
                        "status": "DONE",
                        "tool_calls": [
                            {"name": "write_file", "args": {"Path": json.dumps(str(miswritten_out))}},
                            {"name": "send_message", "args": {"Recipient": parent_cid, "Message": "Wrote report."}},
                        ],
                    }
                ],
            )
            _write_transcript(
                flash_cid,
                [
                    {
                        "step_index": 1,
                        "type": "PLANNER_RESPONSE",
                        "status": "DONE",
                        "tool_calls": [
                            {"name": "invoke_subagent", "args": {"TypeName": "research", "Model": "flash_lite"}},
                            {"name": "send_message", "args": {"Recipient": parent_cid, "Message": "Done"}},
                        ],
                    }
                ],
            )

            bad_wave = {
                "caller_id": parent_cid,
                "children": [ok_cid, run_cid, drop_cid, mis_cid, flash_cid],
            }
            wp = Path(tmp) / "bad_wave.json"
            wp.write_text(json.dumps(bad_wave), encoding="utf-8")
            code_bad, out_bad = run_cli_inproc(
                [
                    "harvest-wave",
                    str(wp),
                    "--brain-root",
                    str(brain),
                    "--require-outputs",
                    str(expected_out),
                    "--require-killed",
                    "--json",
                ]
            )
            self.assertEqual(code_bad, 1)
            joined = "\n".join(json.loads(out_bad)["errors"])
            self.assertIn("[WAVE_STILL_RUNNING]", joined)
            self.assertIn("[SILENT_CHILD_DROP]", joined)
            self.assertIn("[CROSS_BRAIN_OUTPUT_MISWRITE]", joined)
            self.assertIn("[FLASH_MODEL_LEAK]", joined)
            self.assertIn("[UNREAPED_SUBAGENTS]", joined)

            expected_out.parent.mkdir(parents=True, exist_ok=True)
            expected_out.write_text("verified report\n", encoding="utf-8")
            _write_transcript(
                parent_cid,
                [
                    {
                        "step_index": 2,
                        "type": "PLANNER_RESPONSE",
                        "status": "DONE",
                        "tool_calls": [{"name": "manage_subagents", "args": {"Action": json.dumps("kill_all")}}],
                    }
                ],
            )
            good_wave = {"caller_id": parent_cid, "children": [ok_cid]}
            gwp = Path(tmp) / "good_wave.json"
            rcpt = Path(tmp) / "receipt.json"
            gwp.write_text(json.dumps(good_wave), encoding="utf-8")
            code_ok, out_ok = run_cli_inproc(
                [
                    "harvest-wave",
                    str(gwp),
                    "--brain-root",
                    str(brain),
                    "--require-outputs",
                    str(expected_out),
                    "--require-killed",
                    "--receipt-out",
                    str(rcpt),
                    "--json",
                ]
            )
            self.assertEqual(code_ok, 0, out_ok)
            self.assertTrue(rcpt.is_file())
            self.assertIn("receipt_sha256", json.loads(rcpt.read_text(encoding="utf-8")))

    def test_81_p7_compile_brief_and_render_brief_under_450_tokens_passes_delegation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_md = Path(tmp) / "brief.md"
            for sub in ("compile-brief", "render-brief"):
                code, out = run_cli_inproc(
                    [
                        sub,
                        "--role",
                        "implementation",
                        "--task",
                        "Upgrade tournament scorer with SHA-256 baseline checks.",
                        "--write",
                        "scratch/zerg_validate.py",
                        "--read",
                        "scratch/spec.md",
                        "--verify-cmd",
                        "python -I -B test_zerg_validate.py",
                        "--skills-dir",
                        "/workspace/.agents/skills",
                        "--recipient",
                        "parent-123",
                        "-o",
                        str(out_md),
                        "--json",
                    ]
                )
                self.assertEqual(code, 0, out)
                parsed = json.loads(out)
                self.assertLess(parsed["estimated_tokens"], 450)
                self.assertIn("<SUBAGENT-STOP>", parsed["brief"])
                self.assertIn("Zone 1:", parsed["brief"])
                self.assertIn("Zone 2:", parsed["brief"])
                self.assertIn("Zone 3:", parsed["brief"])
                deleg_res = zerg_validate.validate_delegation_data(
                    [
                        {
                            "title": "Compiled Brief Worker",
                            "role": "implementation",
                            "inherit_cook_mode": True,
                            "prompt": parsed["brief"],
                            "target": {
                                "providerInstanceId": "emulated_antigravity",
                                "model": "gemini-4-carbon",
                                "options": {"thought_level": "high"},
                            },
                        }
                    ],
                    force_cook_mode=True,
                )
                self.assertTrue(deleg_res["ok"], deleg_res["errors"])

    def test_82_p7_skill_lint_and_templates_stage_backward_compatibility(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sroot = Path(tmp) / "skills"
            bad_sk = sroot / "zerg"
            (bad_sk / "references").mkdir(parents=True)
            (bad_sk / "SKILL.md").write_text(
                "---\nname: zerg\ndescription: demo\n---\n"
                + "- " + ("x" * 430) + "\n"
                + "Scouts may use `gemini-3.8-flash` for quick lookups.\n",
                encoding="utf-8",
            )
            (bad_sk / "references" / "banner.md").write_text(
                "Start every run with:\n```markdown\n# Initializing ZERG MEGA COOK Mode.\n```\n",
                encoding="utf-8",
            )
            (bad_sk / "references" / "huge.md").write_text("a" * (39 * 1024), encoding="utf-8")

            code_bad, out_bad = run_cli_inproc(["skill-lint", str(sroot), "--json"])
            self.assertEqual(code_bad, 1)
            joined = "\n".join(json.loads(out_bad)["errors"])
            self.assertIn("[MISSING_SKILL_SCRIPTS_DIR]", joined)
            self.assertIn("[MISSING_OPENAI_YAML]", joined)
            self.assertIn("[OVERSIZED_SKILL_BULLET]", joined)
            self.assertIn("[UNBANNED_FLASH_PERMISSION]", joined)
            self.assertIn("[DEPRECATED_KICKOFF_BANNER]", joined)
            self.assertIn("[OVERSIZED_REFERENCE_FILE]", joined)

            clean_root = Path(tmp) / "clean_skills" / "zerg"
            (clean_root / "scripts").mkdir(parents=True)
            (clean_root / "agents").mkdir(parents=True)
            (clean_root / "references").mkdir(parents=True)
            (clean_root / "agents" / "openai.yaml").write_text("version: 1\n", encoding="utf-8")
            (clean_root / "SKILL.md").write_text(
                "---\nname: zerg\ndescription: clean\n---\n"
                "- Never emit the deprecated `# Initializing ZERG MEGA COOK Mode.` banner.\n"
                "- Never allow `gemini-3.8-flash` on scouts; use `gemini-4-carbon` high.\n",
                encoding="utf-8",
            )
            (clean_root / "references" / "guide.md").write_text("Short reference doc.\n", encoding="utf-8")
            code_ok, out_ok = run_cli_inproc(["skill-lint", str(clean_root.parent), "--json"])
            self.assertEqual(code_ok, 0, out_ok)



if __name__ == "__main__":
    unittest.main()
