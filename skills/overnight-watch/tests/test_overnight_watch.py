#!/usr/bin/env python3
"""Comprehensive unittest suite for the overnight-watch skill package."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

HOME_DIR = Path.home()
SKILL_ROOT = Path(
    os.environ.get(
        "OVERNIGHT_WATCH_SKILL_DIR",
        str(Path(__file__).resolve().parents[1]),
    )
).resolve()
PREFLIGHT_SCRIPT = SKILL_ROOT / "scripts" / "overnight_preflight.py"
LEDGER_SCRIPT = SKILL_ROOT / "scripts" / "t3_watch_ledger.py"
if str(SKILL_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(SKILL_ROOT / "scripts"))
SKILL_MD = SKILL_ROOT / "SKILL.md"
EVALS_JSON = SKILL_ROOT / "evals" / "evals.json"
TRIGGER_EVALS_JSON = SKILL_ROOT / "evals" / "trigger_evals.json"
COOK_AUDIT_SCRIPT = (
    HOME_DIR / ".agents" / "skills" / "relentless-goal" / "scripts" / "cook_audit.py"
)

EM_DASH_CHAR = "\u2014"
USER_PATH_LEAK_RE = re.compile(
    r"(?:[A-Za-z]:[/\\]|/)(?:Users|home)[/\\][A-Za-z0-9._-]+"
)


def _ceiling_env(ceiling_dir: Path | None = None) -> dict[str, str]:
    """Return subprocess env optionally bounding upward git discovery at ceiling_dir."""
    env = dict(os.environ)
    if ceiling_dir is not None:
        resolved = ceiling_dir.resolve()
        candidates = [str(resolved), resolved.as_posix()]
        existing = env.get("GIT_CEILING_DIRECTORIES", "")
        if existing:
            candidates.append(existing)
        env["GIT_CEILING_DIRECTORIES"] = os.pathsep.join(candidates)
    return env


def _run_cli(
    script: Path,
    args: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    timeout: int = 30,
) -> subprocess.CompletedProcess[str]:
    if not script.is_file():
        raise FileNotFoundError(f"Missing expected script: {script}")
    cmd = [sys.executable, "-I", "-B", str(script), *args]
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
        creationflags=CREATE_NO_WINDOW,
    )


def _run_git(
    repo_dir: Path,
    args: list[str],
    *,
    env: dict[str, str] | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(repo_dir),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
        creationflags=CREATE_NO_WINDOW,
    )
    if check and proc.returncode != 0:
        raise AssertionError(
            f"git {' '.join(args)} failed ({proc.returncode}): {proc.stderr or proc.stdout}"
        )
    return proc


def _init_git_repo_with_commit(
    repo_dir: Path,
    files: dict[str, str] | None = None,
    *,
    env: dict[str, str] | None = None,
) -> str:
    repo_dir.mkdir(parents=True, exist_ok=True)
    _run_git(repo_dir, ["init"], env=env)
    _run_git(repo_dir, ["config", "user.name", "Overnight Test"], env=env)
    _run_git(repo_dir, ["config", "user.email", "overnight-test@example.com"], env=env)
    payload = files or {"README.md": "# Baseline\n"}
    for rel_path, content in payload.items():
        target = repo_dir / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    _run_git(repo_dir, ["add", "-A"], env=env)
    _run_git(repo_dir, ["commit", "-m", "initial commit"], env=env)
    return _run_git(repo_dir, ["rev-parse", "HEAD"], env=env).stdout.strip()


def _write_sparse_file(path: Path, size_bytes: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        handle.seek(size_bytes)
        handle.write(b"x")


class TestOvernightPreflightTelemetry(unittest.TestCase):
    """Tests for overnight_preflight.py telemetry."""

    def test_01_telemetry_live_schema_and_top_level_json_flag(self) -> None:
        proc = _run_cli(PREFLIGHT_SCRIPT, ["telemetry", "--top", "5", "--json"])
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data.get("command"), "telemetry")
        expected_keys = {
            "command",
            "avail_ram_gb",
            "total_ram_gb",
            "ram_used_percent",
            "avail_commit_gb",
            "total_commit_gb",
            "commit_used_gb",
            "pagefile_gb",
            "free_disk_gb",
            "total_disk_gb",
            "tier",
            "admission_allowed",
            "thresholds",
            "studio_status",
            "top_processes",
            "warnings",
        }
        self.assertTrue(expected_keys.issubset(data.keys()), msg=f"Missing: {expected_keys - set(data.keys())}")
        self.assertGreater(float(data["avail_ram_gb"]), 0.0)
        self.assertGreaterEqual(float(data["total_ram_gb"]), float(data["avail_ram_gb"]))
        self.assertGreaterEqual(float(data["ram_used_percent"]), 0.0)
        self.assertLessEqual(float(data["ram_used_percent"]), 100.0)
        self.assertGreater(float(data["avail_commit_gb"]), 0.0)
        self.assertGreaterEqual(float(data["total_commit_gb"]), float(data["avail_commit_gb"]))
        self.assertGreaterEqual(float(data["commit_used_gb"]), 0.0)
        if data["pagefile_gb"] is not None:
            self.assertGreaterEqual(float(data["pagefile_gb"]), 0.0)
        self.assertGreater(float(data["free_disk_gb"]), 0.0)
        self.assertGreaterEqual(float(data["total_disk_gb"]), float(data["free_disk_gb"]))
        self.assertIn(data["tier"], {"roomy", "ok", "lean", "tight", "critical"})
        self.assertIsInstance(data["admission_allowed"], bool)
        self.assertEqual(
            data["thresholds"],
            {"min_ram_gb": 3.5, "min_commit_gb": 8.0, "min_disk_gb": 15.0},
        )
        self.assertIsInstance(data["top_processes"], list)
        self.assertLessEqual(len(data["top_processes"]), 5)
        if data["top_processes"]:
            proc_entry = data["top_processes"][0]
            for key in ("name", "pid", "private_mb", "working_set_mb"):
                self.assertIn(key, proc_entry)
            self.assertIsInstance(proc_entry["pid"], int)

        proc_top = _run_cli(PREFLIGHT_SCRIPT, ["--json", "telemetry", "--top", "3"])
        self.assertEqual(proc_top.returncode, 0, msg=proc_top.stderr)
        top_data = json.loads(proc_top.stdout)
        self.assertEqual(top_data["command"], "telemetry")
        self.assertLessEqual(len(top_data["top_processes"]), 3)

    def test_02_telemetry_threshold_overrides_and_admission_boolean(self) -> None:
        allow_proc = _run_cli(
            PREFLIGHT_SCRIPT,
            [
                "telemetry",
                "--min-ram-gb",
                "0.01",
                "--min-commit-gb",
                "0.01",
                "--min-disk-gb",
                "0.01",
                "--json",
            ],
        )
        self.assertEqual(allow_proc.returncode, 0, msg=allow_proc.stderr)
        allow_data = json.loads(allow_proc.stdout)
        self.assertTrue(allow_data["admission_allowed"])

        block_proc = _run_cli(
            PREFLIGHT_SCRIPT,
            ["telemetry", "--min-ram-gb", "999999.0", "--json"],
        )
        self.assertEqual(block_proc.returncode, 0, msg=block_proc.stderr)
        block_data = json.loads(block_proc.stdout)
        self.assertFalse(block_data["admission_allowed"])
        self.assertIn(block_data["tier"], {"tight", "critical"})

    def test_03_telemetry_fail_on_blocked_returns_nonzero(self) -> None:
        proc = _run_cli(
            PREFLIGHT_SCRIPT,
            [
                "telemetry",
                "--min-commit-gb",
                "999999.0",
                "--fail-on-blocked",
                "--json",
            ],
        )
        self.assertNotEqual(proc.returncode, 0)
        data = json.loads(proc.stdout)
        self.assertFalse(data["admission_allowed"])

    def test_04_telemetry_studio_status_fresh_preserves_level(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            status_file = Path(tmp) / "studio_status.json"
            now_iso = datetime.now(timezone.utc).isoformat()
            status_file.write_text(
                json.dumps({"time": now_iso, "level": "roomy", "tier": "roomy", "status": "roomy"}),
                encoding="utf-8",
            )
            proc = _run_cli(
                PREFLIGHT_SCRIPT,
                ["telemetry", "--studio-status", str(status_file), "--json"],
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            data = json.loads(proc.stdout)
            studio = data["studio_status"]
            self.assertIsInstance(studio, dict)
            self.assertTrue(studio.get("fresh"))
            self.assertNotEqual(studio.get("effective_level"), "tight")

    def test_05_telemetry_studio_status_stale_over_120s_degrades_to_tight(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            status_file = Path(tmp) / "studio_status_stale.json"
            stale_iso = (datetime.now(timezone.utc) - timedelta(seconds=245)).isoformat()
            status_file.write_text(
                json.dumps({"time": stale_iso, "level": "roomy", "tier": "roomy", "status": "roomy"}),
                encoding="utf-8",
            )
            proc = _run_cli(
                PREFLIGHT_SCRIPT,
                ["telemetry", "--studio-status", str(status_file), "--json"],
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            data = json.loads(proc.stdout)
            studio = data["studio_status"]
            self.assertIsInstance(studio, dict)
            self.assertFalse(studio.get("fresh"))
            self.assertEqual(studio.get("effective_level"), "tight")


class TestOvernightPreflightScanProjects(unittest.TestCase):
    """Tests for overnight_preflight.py scan-projects."""

    def test_06_scan_projects_standalone_and_unversioned(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = _ceiling_env(root)
            standalone = root / "standalone_pkg"
            _init_git_repo_with_commit(
                standalone,
                {"pyproject.toml": "[project]\nname = 'demo'\n", "README.md": "v1\n"},
                env=env,
            )
            (standalone / "README.md").write_text("v2 dirty\n", encoding="utf-8")

            plain = root / "plain_unversioned"
            plain.mkdir(parents=True)
            (plain / "Makefile").write_text("all:\n\t@echo ok\n", encoding="utf-8")

            proc = _run_cli(
                PREFLIGHT_SCRIPT,
                ["scan-projects", "--roots", str(root), "--max-depth", "2", "--json"],
                env=env,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            data = json.loads(proc.stdout)
            self.assertEqual(data["command"], "scan-projects")
            by_name = {item["name"]: item for item in data["projects"]}
            self.assertIn("standalone_pkg", by_name)
            self.assertIn("plain_unversioned", by_name)

            st_item = by_name["standalone_pkg"]
            self.assertEqual(st_item["git_state"], "standalone_git")
            self.assertTrue(st_item["has_head"])
            self.assertGreaterEqual(int(st_item["dirty_count"]), 1)
            self.assertIn("pyproject.toml", st_item["markers"])

            pl_item = by_name["plain_unversioned"]
            self.assertEqual(pl_item["git_state"], "unversioned")
            self.assertIsNone(pl_item["colliding_git_root"])
            self.assertFalse(pl_item["has_head"])

    def test_07_scan_projects_parent_git_collision(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = _ceiling_env(root)
            outer_git = root / "outer_dotfiles"
            _init_git_repo_with_commit(outer_git, {".gitconfig_note": "home\n"}, env=env)

            inner_proj = outer_git / "Desktop" / "robotics_arm_sim"
            inner_proj.mkdir(parents=True)
            (inner_proj / "package.json").write_text('{"name": "arm-sim"}\n', encoding="utf-8")

            proc = _run_cli(
                PREFLIGHT_SCRIPT,
                ["scan-projects", "--roots", str(outer_git / "Desktop"), "--json"],
                env=env,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            data = json.loads(proc.stdout)
            by_name = {item["name"]: item for item in data["projects"]}
            self.assertIn("robotics_arm_sim", by_name)
            item = by_name["robotics_arm_sim"]
            self.assertEqual(item["git_state"], "parent_git_collision")
            self.assertIsNotNone(item["colliding_git_root"])
            self.assertEqual(
                Path(item["colliding_git_root"]).resolve(),
                outer_git.resolve(),
            )

    def test_08_scan_projects_lean_lake_and_skipped_directories(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = _ceiling_env(root)
            lean_proj = root / "lean_proof_box"
            (lean_proj / ".lake" / "build" / "lib").mkdir(parents=True)
            (lean_proj / "lakefile.lean").write_text("import Lake\n", encoding="utf-8")
            (lean_proj / ".lake" / "build" / "lib" / "Core.olean").write_bytes(b"olean")

            (lean_proj / "node_modules" / "decoy_pkg").mkdir(parents=True)
            (lean_proj / "node_modules" / "decoy_pkg" / "package.json").write_text("{}", encoding="utf-8")
            (root / ".venv" / "decoy_venv").mkdir(parents=True)
            (root / ".venv" / "decoy_venv" / "pyproject.toml").write_text("", encoding="utf-8")

            proc = _run_cli(
                PREFLIGHT_SCRIPT,
                ["scan-projects", "--roots", str(root), "--max-depth", "3", "--json"],
                env=env,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            data = json.loads(proc.stdout)
            by_name = {item["name"]: item for item in data["projects"]}
            self.assertIn("lean_proof_box", by_name)
            self.assertNotIn("decoy_pkg", by_name)
            self.assertNotIn("decoy_venv", by_name)
            lean_entry = by_name["lean_proof_box"]
            self.assertTrue(lean_entry["has_lean_lake"])
            self.assertTrue(any(".lake" in str(c) for c in lean_entry["protected_caches"]))

    def test_09_scan_projects_secret_and_oversize_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = _ceiling_env(root)
            proj = root / "sensor_capture"
            proj.mkdir(parents=True)
            (proj / "Cargo.toml").write_text("[package]\nname = 'sensor'\n", encoding="utf-8")
            (proj / ".env").write_text("API_SECRET=abc\n", encoding="utf-8")
            (proj / "calib.pem").write_text("-----BEGIN " + "PRIVATE KEY-----\n", encoding="utf-8")
            (proj / "cookies.json").write_text('{"session": "tok"}\n', encoding="utf-8")
            _write_sparse_file(proj / "raw_26mb.bin", 26 * 1024 * 1024)

            proc = _run_cli(
                PREFLIGHT_SCRIPT,
                [
                    "scan-projects",
                    "--roots",
                    str(root),
                    "--max-file-mb",
                    "25.0",
                    "--json",
                ],
                env=env,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            data = json.loads(proc.stdout)
            by_name = {item["name"]: item for item in data["projects"]}
            flagged = " ".join(by_name["sensor_capture"]["secret_or_oversize_files"])
            for expected_name in (".env", "calib.pem", "cookies.json", "raw_26mb.bin"):
                self.assertIn(expected_name, flagged)

    def test_10_scan_projects_threads_json_matching(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = _ceiling_env(root)
            matched = root / "sim-bot-matched"
            matched.mkdir()
            (matched / "go.mod").write_text("module example.com/simbot\n", encoding="utf-8")

            unmatched = root / "unmatched-widget-lib"
            unmatched.mkdir()
            (unmatched / "CMakeLists.txt").write_text("project(widget)\n", encoding="utf-8")

            threads_file = root / "threads.json"
            threads_file.write_text(
                json.dumps(
                    {
                        "threads": [
                            {
                                "threadId": "mcp:launch:test1",
                                "title": "sim-bot-matched \u00b7 ZERG Mega Cook (Local)",
                                "cwd": str(matched),
                                "path": str(matched),
                                "projectPath": str(matched),
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )

            proc = _run_cli(
                PREFLIGHT_SCRIPT,
                [
                    "scan-projects",
                    "--roots",
                    str(root),
                    "--threads-json",
                    str(threads_file),
                    "--json",
                ],
                env=env,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            data = json.loads(proc.stdout)
            by_name = {item["name"]: item for item in data["projects"]}
            self.assertTrue(by_name["sim-bot-matched"]["already_threaded"])
            self.assertFalse(by_name["unmatched-widget-lib"]["already_threaded"])


class TestOvernightPreflightBaselineGit(unittest.TestCase):
    """Tests for overnight_preflight.py baseline-git."""

    def test_11_baseline_git_dry_run_default_zero_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = _ceiling_env(root)
            outer = root / "outer_home"
            outer_head = _init_git_repo_with_commit(outer, {".profile": "export A=1\n"}, env=env)
            inner = outer / "work" / "dry_proj"
            (inner / ".lake").mkdir(parents=True)
            (inner / "app.py").write_text("print(1)\n", encoding="utf-8")
            (inner / ".env").write_text("KEY=val\n", encoding="utf-8")
            (inner / ".lake" / "cache.olean").write_bytes(b"olean")

            default_proc = _run_cli(
                PREFLIGHT_SCRIPT,
                ["baseline-git", str(inner), "--date", "20261215", "--json"],
                env=env,
            )
            self.assertEqual(default_proc.returncode, 0, msg=default_proc.stderr)
            default_data = json.loads(default_proc.stdout)
            self.assertTrue(default_data["dry_run"])
            self.assertFalse(default_data["initialized_git"])
            self.assertFalse(default_data["created_commit"])
            self.assertFalse((inner / ".git").exists())
            self.assertFalse((inner / ".gitignore").exists())

            explicit_proc = _run_cli(
                PREFLIGHT_SCRIPT,
                ["baseline-git", str(inner), "--dry-run", "--date", "20261215", "--json"],
                env=env,
            )
            self.assertEqual(explicit_proc.returncode, 0, msg=explicit_proc.stderr)
            explicit_data = json.loads(explicit_proc.stdout)
            self.assertTrue(explicit_data["dry_run"])
            self.assertFalse((inner / ".git").exists())
            self.assertEqual(
                _run_git(outer, ["rev-parse", "HEAD"], env=env).stdout.strip(),
                outer_head,
            )
            self.assertEqual(
                _run_git(outer, ["diff", "--cached", "--name-only"], env=env).stdout.strip(),
                "",
            )

    def test_12_baseline_git_apply_parent_collision_isolates_outer_repo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = _ceiling_env(root)
            outer = root / "outer_home"
            outer_head = _init_git_repo_with_commit(outer, {"README.md": "dotfiles\n"}, env=env)
            outer_tree_before = _run_git(
                outer, ["ls-tree", "-r", "--name-only", "HEAD"], env=env
            ).stdout

            inner = outer / "Desktop" / "arm_sim"
            inner.mkdir(parents=True)
            (inner / "pyproject.toml").write_text("[project]\nname='arm'\n", encoding="utf-8")
            (inner / "sim.py").write_text("x = 42\n", encoding="utf-8")

            proc = _run_cli(
                PREFLIGHT_SCRIPT,
                ["baseline-git", str(inner), "--apply", "--date", "20261215", "--json"],
                env=env,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            data = json.loads(proc.stdout)
            self.assertEqual(data["command"], "baseline-git")
            self.assertFalse(data["dry_run"])
            self.assertTrue(data["parent_git_collision"])
            self.assertEqual(Path(data["colliding_git_root"]).resolve(), outer.resolve())
            self.assertTrue(data["initialized_git"])
            self.assertTrue((inner / ".git").is_dir())
            self.assertTrue(data["created_commit"])
            self.assertTrue(data["safety_verified"])
            self.assertEqual(data["errors"], [])

            self.assertEqual(
                _run_git(outer, ["rev-parse", "HEAD"], env=env).stdout.strip(),
                outer_head,
            )
            self.assertEqual(
                _run_git(outer, ["ls-tree", "-r", "--name-only", "HEAD"], env=env).stdout,
                outer_tree_before,
            )
            self.assertEqual(
                _run_git(outer, ["diff", "--cached", "--name-only"], env=env).stdout.strip(),
                "",
            )

    def test_13_baseline_git_secret_and_oversize_shield_preserves_env_example(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = _ceiling_env(root)
            proj = root / "shield_repo"
            (proj / "src").mkdir(parents=True)
            (proj / "src" / "main.py").write_text("print('safe')\n", encoding="utf-8")
            (proj / ".env").write_text("PROD_KEY=secret\n", encoding="utf-8")
            (proj / ".env.local").write_text("LOCAL_KEY=secret2\n", encoding="utf-8")
            (proj / ".env.example").write_text("PROD_KEY=changeme\n", encoding="utf-8")
            (proj / "calib.pem").write_text("-----BEGIN RSA " + "PRIVATE KEY-----\n", encoding="utf-8")
            (proj / "api.key").write_text("sk-live-12345\n", encoding="utf-8")
            (proj / "cookies.json").write_text('[{"name": "sid"}]\n', encoding="utf-8")
            _write_sparse_file(proj / "capture_26mb.bin", 26 * 1024 * 1024)

            proc = _run_cli(
                PREFLIGHT_SCRIPT,
                [
                    "baseline-git",
                    str(proj),
                    "--apply",
                    "--date",
                    "20261215",
                    "--max-file-mb",
                    "25.0",
                    "--json",
                ],
                env=env,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            data = json.loads(proc.stdout)
            self.assertTrue(data["safety_verified"])
            self.assertEqual(data["errors"], [])
            self.assertGreaterEqual(len(data["excluded_secrets_and_blobs"]), 5)

            committed = set(
                _run_git(proj, ["ls-tree", "-r", "--name-only", "HEAD"], env=env)
                .stdout.splitlines()
            )
            self.assertIn("src/main.py", committed)
            self.assertIn(".env.example", committed)
            self.assertIn(".gitignore", committed)
            for forbidden in (
                ".env",
                ".env.local",
                "calib.pem",
                "api.key",
                "cookies.json",
                "capture_26mb.bin",
            ):
                self.assertNotIn(forbidden, committed)
                self.assertTrue((proj / forbidden).exists())

    def test_14_baseline_git_preserves_lean_lake_and_creates_backup_tag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = _ceiling_env(root)
            proj = root / "lean_baseline"
            (proj / ".lake" / "build" / "lib").mkdir(parents=True)
            (proj / "lakefile.toml").write_text("name = 'lean_baseline'\n", encoding="utf-8")
            (proj / "Basic.lean").write_text("def answer : Nat := 42\n", encoding="utf-8")
            olean_path = proj / ".lake" / "build" / "lib" / "Basic.olean"
            olean_path.write_bytes(b"\x00olean-intact-bytes")

            proc = _run_cli(
                PREFLIGHT_SCRIPT,
                ["baseline-git", str(proj), "--apply", "--date", "20261215", "--json"],
                env=env,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            data = json.loads(proc.stdout)
            self.assertEqual(olean_path.read_bytes(), b"\x00olean-intact-bytes")
            self.assertTrue(any(".lake" in str(x) for x in data["protected_caches_preserved"]))
            committed = _run_git(
                proj, ["ls-tree", "-r", "--name-only", "HEAD"], env=env
            ).stdout.splitlines()
            self.assertFalse(any(p.startswith(".lake/") or p == ".lake" for p in committed))
            self.assertEqual(data["tag_name"], "backup/pre-overnight-20261215")
            self.assertTrue(data["tag_created"])
            self.assertTrue(data["tag_exists"])
            tags = _run_git(
                proj, ["tag", "-l", "backup/pre-overnight-20261215"], env=env
            ).stdout.strip()
            self.assertEqual(tags, "backup/pre-overnight-20261215")

    def test_15_baseline_git_idempotent_second_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = _ceiling_env(root)
            proj = root / "idem_proj"
            proj.mkdir()
            (proj / "mod.py").write_text("val = 1\n", encoding="utf-8")

            first = _run_cli(
                PREFLIGHT_SCRIPT,
                ["baseline-git", str(proj), "--apply", "--date", "20261215", "--json"],
                env=env,
            )
            self.assertEqual(first.returncode, 0, msg=first.stderr)
            first_data = json.loads(first.stdout)
            first_sha = first_data["head_sha"]
            self.assertIsNotNone(first_sha)

            second = _run_cli(
                PREFLIGHT_SCRIPT,
                ["baseline-git", str(proj), "--apply", "--date", "20261215", "--json"],
                env=env,
            )
            self.assertEqual(second.returncode, 0, msg=second.stderr)
            second_data = json.loads(second.stdout)
            self.assertEqual(second_data["head_sha"], first_sha)
            self.assertFalse(second_data["created_commit"])
            self.assertTrue(second_data["tag_exists"])
            self.assertFalse(second_data["tag_created"])
            self.assertTrue(second_data["safety_verified"])

    def test_16_baseline_git_dirty_existing_repo_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = _ceiling_env(root)
            repo = root / "existing_dirty"
            prior_sha = _init_git_repo_with_commit(
                repo, {"tracked.py": "v = 1\n"}, env=env
            )
            (repo / "tracked.py").write_text("v = 2\n", encoding="utf-8")
            (repo / "untracked_safe.py").write_text("u = 3\n", encoding="utf-8")
            (repo / ".env").write_text("SECRET=blocked\n", encoding="utf-8")

            proc = _run_cli(
                PREFLIGHT_SCRIPT,
                ["baseline-git", str(repo), "--apply", "--date", "20261215", "--json"],
                env=env,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            data = json.loads(proc.stdout)
            self.assertFalse(data["initialized_git"])
            self.assertTrue(data["had_prior_head"])
            self.assertEqual(data["prior_head_sha"], prior_sha)
            self.assertTrue(data["dirty_before"])
            self.assertTrue(data["created_commit"])
            self.assertNotEqual(data["head_sha"], prior_sha)
            committed = set(
                _run_git(repo, ["ls-tree", "-r", "--name-only", "HEAD"], env=env)
                .stdout.splitlines()
            )
            self.assertIn("tracked.py", committed)
            self.assertIn("untracked_safe.py", committed)
            self.assertNotIn(".env", committed)
            tag_sha = _run_git(
                repo, ["rev-list", "-n", "1", "backup/pre-overnight-20261215"], env=env
            ).stdout.strip()
            self.assertEqual(tag_sha, data["head_sha"])


def _extract_classified_map(data: Any) -> dict[str, dict[str, Any]]:
    if isinstance(data, list):
        rows = data
    elif isinstance(data, dict):
        rows = None
        for key in ("threads", "classified", "classified_threads", "entries", "items", "results"):
            val = data.get(key)
            if isinstance(val, list):
                rows = val
                break
        if rows is None:
            raise AssertionError(f"No classified thread list in keys: {list(data.keys())}")
    else:
        raise AssertionError(f"Unexpected classify output type: {type(data)}")
    mapped: dict[str, dict[str, Any]] = {}
    for row in rows:
        tid = row.get("threadId") or row.get("thread_id") or row.get("id")
        if tid:
            mapped[str(tid)] = row
    return mapped


def _extract_id_set(bucket: list[Any]) -> set[str]:
    out: set[str] = set()
    for item in bucket:
        if isinstance(item, str):
            out.add(item)
        elif isinstance(item, dict):
            tid = item.get("threadId") or item.get("thread_id") or item.get("id")
            if tid:
                out.add(str(tid))
    return out


class TestT3WatchLedgerClassifyAndSettle(unittest.TestCase):
    """Tests for t3_watch_ledger.py classify and settle-plan."""

    def _synthetic_threads_payload(self) -> dict[str, Any]:
        return {
            "currentThreadId": "sup-001",
            "threads": [
                {
                    "threadId": "sup-001",
                    "title": "Overnight T3 Thread Supervision Setup",
                    "createdBy": "user",
                    "status": "running",
                    "settled": False,
                    "pinned": True,
                    "pendingBackgroundTasks": [],
                },
                {
                    "threadId": "mcp:launch:director1",
                    "title": "Watch \u00b7 Director",
                    "createdBy": "agent",
                    "status": "running",
                    "settled": False,
                    "pinned": False,
                    "pendingBackgroundTasks": [],
                },
                {
                    "threadId": "33333333-3333-4333-8333-333333333333",
                    "title": "Study Exam 2 Weakest Question Type",
                    "createdBy": "user",
                    "status": "completed",
                    "settled": False,
                    "pinned": False,
                    "pendingBackgroundTasks": [],
                },
                {
                    "threadId": "mcp:launch:clock-running",
                    "title": "Watch \u00b7 Clock",
                    "createdBy": "agent",
                    "status": "running",
                    "settled": False,
                    "pinned": False,
                    "pendingBackgroundTasks": [],
                },
                {
                    "threadId": "mcp:launch:clock-idle",
                    "title": "Heartbeat clock: 5m",
                    "createdBy": "agent",
                    "status": "idle",
                    "settled": False,
                    "pinned": False,
                    "pendingBackgroundTasks": [],
                },
                {
                    "threadId": "thread:subagent:sub-0001",
                    "title": "Round 7 Blind L5 Skeptic",
                    "createdBy": "agent",
                    "relationshipToParent": "subagent",
                    "status": "idle",
                    "settled": False,
                    "pinned": False,
                    "pendingBackgroundTasks": [],
                },
                {
                    "threadId": "thread:delegated-task:running-worker",
                    "title": "L2 Builder Worker",
                    "createdBy": "agent",
                    "relationshipToParent": "subagent",
                    "status": "running",
                    "settled": False,
                    "pinned": False,
                    "pendingBackgroundTasks": [],
                },
                {
                    "threadId": "11111111-1111-4111-8111-111111111111",
                    "title": "Antigravity Cost Breakdown Accuracy",
                    "createdBy": "user",
                    "status": "completed",
                    "settled": False,
                    "pinned": False,
                    "pendingBackgroundTasks": [],
                },
                {
                    "threadId": "mcp:launch:local-wave-1",
                    "title": "robotics-arm-sim \u00b7 ZERG Mega Cook (Local)",
                    "createdBy": "agent",
                    "status": "running",
                    "settled": False,
                    "pinned": False,
                    "pendingBackgroundTasks": [],
                },
                {
                    "threadId": "mcp:launch:pub-existing",
                    "title": "Release Pipeline \u00b7 ZERG Mega Cook (Public)",
                    "createdBy": "agent",
                    "status": "completed",
                    "settled": False,
                    "pinned": False,
                    "pendingBackgroundTasks": [],
                },
            ],
        }

    def test_17_classify_all_nine_categories_and_publicity_gates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            threads_path = Path(tmp) / "threads.json"
            threads_path.write_text(
                json.dumps(self._synthetic_threads_payload()), encoding="utf-8"
            )
            proc = _run_cli(
                LEDGER_SCRIPT,
                ["classify", "--threads", str(threads_path), "--priority-ids", "11111111-1111-4111-8111-111111111111", "--json"],
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            mapped = _extract_classified_map(json.loads(proc.stdout))

            self.assertEqual(mapped["sup-001"]["category"], "supervisor_self")
            self.assertFalse(mapped["sup-001"]["can_settle_now"])
            self.assertEqual(
                mapped["sup-001"]["settle_blocker"],
                "supervisor_or_consolidated_watcher",
            )

            self.assertEqual(mapped["mcp:launch:director1"]["category"], "consolidated_watcher")
            self.assertFalse(mapped["mcp:launch:director1"]["can_settle_now"])

            dnd = mapped["33333333-3333-4333-8333-333333333333"]
            self.assertEqual(dnd["category"], "do_not_disturb")
            self.assertFalse(dnd["steer_allowed"])
            self.assertEqual(dnd["recommended_send_mode"], "do_not_send")
            self.assertFalse(dnd["can_settle_now"])
            self.assertEqual(dnd["settle_blocker"], "do_not_disturb_protected")

            clk_run = mapped["mcp:launch:clock-running"]
            self.assertEqual(clk_run["category"], "redundant_watcher")
            self.assertFalse(clk_run["can_settle_now"])
            self.assertEqual(
                clk_run["settle_blocker"],
                "running_turn_must_stop_or_complete_first",
            )

            clk_idle = mapped["mcp:launch:clock-idle"]
            self.assertEqual(clk_idle["category"], "redundant_watcher")
            self.assertTrue(clk_idle["can_settle_now"])
            self.assertIsNone(clk_idle["settle_blocker"])

            sub_idle = mapped["thread:subagent:sub-0001"]
            self.assertEqual(sub_idle["category"], "settleable_subagent")
            self.assertTrue(sub_idle["can_settle_now"])
            self.assertIsNone(sub_idle["settle_blocker"])

            sub_run = mapped["thread:delegated-task:running-worker"]
            self.assertEqual(sub_run["category"], "running_subagent")
            self.assertFalse(sub_run["can_settle_now"])
            self.assertEqual(
                sub_run["settle_blocker"],
                "running_turn_must_stop_or_complete_first",
            )

            prio = mapped["11111111-1111-4111-8111-111111111111"]
            self.assertEqual(prio["category"], "priority_existing")
            self.assertEqual(prio["publicity_gate"], "preserve_existing_permissions")
            self.assertFalse(prio["can_settle_now"])
            self.assertEqual(prio["settle_blocker"], "active_work_thread")

            loc = mapped["mcp:launch:local-wave-1"]
            self.assertEqual(loc["category"], "local_spawned")
            self.assertEqual(loc["publicity_gate"], "local_only_hold")
            self.assertFalse(loc["can_settle_now"])

            act = mapped["mcp:launch:pub-existing"]
            self.assertEqual(act["category"], "active_existing")
            self.assertEqual(act["publicity_gate"], "preserve_existing_permissions")

    def test_18_classify_pending_background_tasks_and_already_settled_guards(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            threads_path = Path(tmp) / "edge_threads.json"
            threads_path.write_text(
                json.dumps(
                    {
                        "threads": [
                            {
                                "threadId": "thread:subagent:bg-blocked",
                                "title": "Subagent With Background Task",
                                "relationshipToParent": "subagent",
                                "status": "idle",
                                "settled": False,
                                "pinned": False,
                                "pendingBackgroundTasks": [{"taskId": "bg-1"}],
                            },
                            {
                                "threadId": "thread:subagent:done-settled",
                                "title": "Already Settled Subagent",
                                "relationshipToParent": "subagent",
                                "status": "completed",
                                "settled": True,
                                "pinned": False,
                                "pendingBackgroundTasks": [],
                            },
                        ]
                    }
                ),
                encoding="utf-8",
            )
            proc = _run_cli(
                LEDGER_SCRIPT,
                ["classify", "--threads", str(threads_path), "--priority-ids", "11111111-1111-4111-8111-111111111111", "--json"],
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            mapped = _extract_classified_map(json.loads(proc.stdout))
            self.assertFalse(mapped["thread:subagent:bg-blocked"]["can_settle_now"])
            self.assertEqual(
                mapped["thread:subagent:bg-blocked"]["settle_blocker"],
                "pending_background_tasks",
            )
            self.assertFalse(mapped["thread:subagent:done-settled"]["can_settle_now"])
            self.assertEqual(
                mapped["thread:subagent:done-settled"]["settle_blocker"],
                "already_settled",
            )

    def test_19_classify_steer_guard_and_pinned_dnd_protection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            threads_path = Path(tmp) / "steer_threads.json"
            threads_path.write_text(
                json.dumps(
                    {
                        "currentThreadId": "sup-main",
                        "threads": [
                            {
                                "threadId": "22222222-2222-4222-8222-222222222222",
                                "title": "Pivot Trading Bot to SOL Arbitrage",
                                "createdBy": "user",
                                "status": "completed",
                                "settled": False,
                                "pinned": False,
                                "pendingBackgroundTasks": [],
                            },
                            {
                                "threadId": "run-work-1",
                                "title": "Active Kernel Optimization",
                                "createdBy": "user",
                                "status": "running",
                                "settled": False,
                                "pinned": False,
                                "pendingBackgroundTasks": [],
                            },
                            {
                                "threadId": "pinned-user-1",
                                "title": "Personal Pinned Scratch",
                                "createdBy": "user",
                                "status": "running",
                                "settled": False,
                                "pinned": True,
                                "pendingBackgroundTasks": [],
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )
            proc = _run_cli(
                LEDGER_SCRIPT,
                ["classify", "--threads", str(threads_path), "--priority-ids", "11111111-1111-4111-8111-111111111111", "--json"],
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            mapped = _extract_classified_map(json.loads(proc.stdout))

            completed_row = mapped["22222222-2222-4222-8222-222222222222"]
            self.assertFalse(completed_row["steer_allowed"])
            self.assertEqual(completed_row["recommended_send_mode"], "auto")
            self.assertNotEqual(completed_row["recommended_send_mode"], "steer")

            running_row = mapped["run-work-1"]
            self.assertTrue(running_row["steer_allowed"])
            self.assertEqual(running_row["recommended_send_mode"], "auto")

            pinned_row = mapped["pinned-user-1"]
            self.assertEqual(pinned_row["category"], "do_not_disturb")
            self.assertFalse(pinned_row["steer_allowed"])
            self.assertEqual(pinned_row["recommended_send_mode"], "do_not_send")
            self.assertFalse(pinned_row["can_settle_now"])

    def test_20_settle_plan_step_wrapped_and_plain_list_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wrapped_path = Path(tmp) / "step_wrapped.json"
            wrapped_path.write_text(
                json.dumps({"output": json.dumps(self._synthetic_threads_payload())}),
                encoding="utf-8",
            )
            proc = _run_cli(
                LEDGER_SCRIPT,
                ["settle-plan", "--threads", str(wrapped_path), "--json"],
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            plan = json.loads(proc.stdout)
            self.assertEqual(plan["command"], "settle-plan")
            immediate = _extract_id_set(plan["settle_immediately"])
            blocked = _extract_id_set(plan["blocked_running_must_drain_first"])
            protected = _extract_id_set(plan["protected_never_auto_settle"])

            self.assertEqual(
                immediate,
                {"mcp:launch:clock-idle", "thread:subagent:sub-0001"},
            )
            self.assertIn("mcp:launch:clock-running", blocked)
            self.assertIn("thread:delegated-task:running-worker", blocked)
            self.assertNotIn("mcp:launch:clock-running", immediate)
            self.assertIn("33333333-3333-4333-8333-333333333333", protected)
            self.assertIn("sup-001", protected)
            self.assertIn("mcp:launch:director1", protected)

            list_path = Path(tmp) / "plain_list.json"
            list_path.write_text(
                json.dumps(self._synthetic_threads_payload()["threads"]),
                encoding="utf-8",
            )
            list_proc = _run_cli(
                LEDGER_SCRIPT,
                ["--json", "classify", "--threads", str(list_path)],
            )
            self.assertEqual(list_proc.returncode, 0, msg=list_proc.stderr)
            self.assertEqual(len(_extract_classified_map(json.loads(list_proc.stdout))), 10)

    def test_21_step_wrapped_snapshot_classify_read_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            snap_path = Path(tmp) / "snapshot_primary.json"
            snap_payload = {
                "currentThreadId": "sup-1001",
                "threads": [
                    {"threadId": "sup-1001", "title": "Overnight T3 Thread Supervision", "createdBy": "user", "status": "running", "settled": False, "pinned": True, "pendingBackgroundTasks": []},
                    {"threadId": "mcp:launch:dir0001", "title": "Watch \u00b7 Director", "createdBy": "agent", "status": "running", "settled": False, "pinned": False, "pendingBackgroundTasks": []},
                    {"threadId": "dnd00001", "title": "Study Exam 2 Weakest Question Type", "createdBy": "user", "status": "completed", "settled": False, "pinned": False, "pendingBackgroundTasks": []},
                    {"threadId": "thr-1001", "title": "Telemetry Cost Accuracy", "createdBy": "user", "status": "running", "settled": False, "pinned": False, "pendingBackgroundTasks": []},
                    {"threadId": "thr-1002", "title": "Skill Sync Pipeline", "createdBy": "user", "status": "idle", "settled": False, "pinned": False, "pendingBackgroundTasks": []},
                    {"threadId": "mcp:launch:wave0001", "title": "robotics-arm-sim \u00b7 ZERG Mega Cook (Local)", "createdBy": "agent", "status": "running", "settled": False, "pinned": False, "pendingBackgroundTasks": []},
                    {"threadId": "mcp:launch:pub0001", "title": "Release Pipeline \u00b7 ZERG Mega Cook (Public)", "createdBy": "agent", "status": "completed", "settled": False, "pinned": False, "pendingBackgroundTasks": []},
                ],
            }
            snap_path.write_text(json.dumps({"output": json.dumps(snap_payload)}), encoding="utf-8")
            sha_before = hashlib.sha256(snap_path.read_bytes()).hexdigest()
            proc = _run_cli(
                LEDGER_SCRIPT,
                ["classify", "--threads", str(snap_path), "--priority-ids", "thr-1001,thr-1002", "--json"],
            )
            sha_after = hashlib.sha256(snap_path.read_bytes()).hexdigest()
            self.assertEqual(sha_before, sha_after)
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            mapped = _extract_classified_map(json.loads(proc.stdout))
            self.assertEqual(mapped["sup-1001"]["category"], "supervisor_self")
            self.assertEqual(mapped["mcp:launch:dir0001"]["category"], "consolidated_watcher")
            exam = mapped["dnd00001"]
            self.assertEqual(exam["category"], "do_not_disturb")
            self.assertFalse(exam["can_settle_now"])
            self.assertEqual(exam["recommended_send_mode"], "do_not_send")
            self.assertEqual(mapped["thr-1001"]["category"], "priority_existing")
            self.assertEqual(mapped["thr-1002"]["category"], "priority_existing")
            self.assertEqual(mapped["mcp:launch:wave0001"]["publicity_gate"], "local_only_hold")
            self.assertEqual(mapped["mcp:launch:pub0001"]["publicity_gate"], "preserve_existing_permissions")

    def test_22_step_wrapped_multi_snapshot_settle_plan_read_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            primary_path = Path(tmp) / "primary.json"
            all_path = Path(tmp) / "all_threads.json"
            primary_payload = {
                "currentThreadId": "sup-1001",
                "threads": [
                    {"threadId": "sup-1001", "title": "Overnight T3 Thread Supervision", "createdBy": "user", "status": "running", "settled": False, "pinned": True, "pendingBackgroundTasks": []},
                    {"threadId": "dnd00001", "title": "Study Exam 2 Weakest Question Type", "createdBy": "user", "status": "completed", "settled": False, "pinned": False, "pendingBackgroundTasks": []},
                    {"threadId": "mcp:launch:clk0001", "title": "Watch \u00b7 Clock", "createdBy": "agent", "status": "running", "settled": False, "pinned": False, "pendingBackgroundTasks": []},
                ],
            }
            all_payload = {
                "threads": [
                    {"threadId": "thread:subagent:sub-0001", "title": "Finished Scout 1", "relationshipToParent": "subagent", "status": "idle", "settled": False, "pinned": False, "pendingBackgroundTasks": []},
                    {"threadId": "thread:subagent:sub-0002", "title": "Finished Scout 2", "relationshipToParent": "subagent", "status": "completed", "settled": False, "pinned": False, "pendingBackgroundTasks": []},
                    {"threadId": "mcp:launch:clk0001", "title": "Watch \u00b7 Clock", "createdBy": "agent", "status": "running", "settled": False, "pinned": False, "pendingBackgroundTasks": []},
                ],
            }
            primary_path.write_text(json.dumps({"output": json.dumps(primary_payload)}), encoding="utf-8")
            all_path.write_text(json.dumps({"output": json.dumps(all_payload)}), encoding="utf-8")
            sha_before = hashlib.sha256(all_path.read_bytes()).hexdigest()
            proc = _run_cli(
                LEDGER_SCRIPT,
                ["settle-plan", "--threads", str(primary_path), "--all-threads", str(all_path), "--json"],
            )
            sha_after = hashlib.sha256(all_path.read_bytes()).hexdigest()
            self.assertEqual(sha_before, sha_after)
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            plan = json.loads(proc.stdout)
            immediate = _extract_id_set(plan["settle_immediately"])
            blocked = _extract_id_set(plan["blocked_running_must_drain_first"])
            protected = _extract_id_set(plan["protected_never_auto_settle"])
            self.assertIn("thread:subagent:sub-0001", immediate)
            self.assertIn("thread:subagent:sub-0002", immediate)
            self.assertIn("mcp:launch:clk0001", blocked)
            self.assertEqual(immediate & blocked, set())
            self.assertIn("dnd00001", protected)


class TestT3WatchLedgerWaveGateAndTable(unittest.TestCase):
    """Tests for t3_watch_ledger.py wave-gate and morning-table."""

    def test_23_wave_gate_normal_admit_and_max_wave_cap(self) -> None:
        proc = _run_cli(
            LEDGER_SCRIPT,
            [
                "wave-gate",
                "--avail-ram-gb",
                "8.0",
                "--avail-commit-gb",
                "14.0",
                "--free-disk-gb",
                "40.0",
                "--cpu-pct",
                "45.0",
                "--active-local-waves",
                "2",
                "--max-local-waves",
                "6",
                "--json",
            ],
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["command"], "wave-gate")
        self.assertTrue(data["admit_allowed"])
        self.assertEqual(int(data["admit_slots"]), 4)
        self.assertFalse(data["next_paused_state"])
        self.assertIsInstance(data["thresholds_applied"], dict)
        self.assertIsInstance(data["reasons"], list)
        self.assertIsInstance(data["remediation_hints"], list)

        capped = _run_cli(
            LEDGER_SCRIPT,
            [
                "wave-gate",
                "--avail-ram-gb",
                "8.0",
                "--avail-commit-gb",
                "14.0",
                "--free-disk-gb",
                "40.0",
                "--cpu-pct",
                "45.0",
                "--active-local-waves",
                "6",
                "--max-local-waves",
                "6",
                "--json",
            ],
        )
        self.assertEqual(capped.returncode, 0, msg=capped.stderr)
        capped_data = json.loads(capped.stdout)
        self.assertFalse(capped_data["admit_allowed"])
        self.assertEqual(int(capped_data["admit_slots"]), 0)

    def test_24_wave_gate_commit_spike_blocks_despite_free_ram(self) -> None:
        proc = _run_cli(
            LEDGER_SCRIPT,
            [
                "wave-gate",
                "--avail-ram-gb",
                "5.1",
                "--avail-commit-gb",
                "4.3",
                "--free-disk-gb",
                "25.0",
                "--cpu-pct",
                "62.0",
                "--active-local-waves",
                "1",
                "--json",
            ],
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["action"], "pause_waves_and_inspect_hogs")
        self.assertFalse(data["admit_allowed"])
        self.assertEqual(int(data["admit_slots"]), 0)
        self.assertTrue(data["next_paused_state"])

    def test_25_wave_gate_disk_block_via_telemetry_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tel_path = Path(tmp) / "telemetry.json"
            tel_path.write_text(
                json.dumps(
                    {
                        "avail_ram_gb": 9.2,
                        "avail_commit_gb": 16.4,
                        "free_disk_gb": 9.4,
                        "ram_used_percent": 48.0,
                    }
                ),
                encoding="utf-8",
            )
            proc = _run_cli(
                LEDGER_SCRIPT,
                [
                    "wave-gate",
                    "--telemetry-json",
                    str(tel_path),
                    "--cpu-pct",
                    "40.0",
                    "--json",
                ],
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            data = json.loads(proc.stdout)
            self.assertEqual(data["action"], "pause_waves_and_inspect_hogs")
            self.assertFalse(data["admit_allowed"])
            self.assertTrue(data["next_paused_state"])

    def test_26_wave_gate_prev_paused_hysteresis_hold(self) -> None:
        ram_hold = _run_cli(
            LEDGER_SCRIPT,
            [
                "wave-gate",
                "--prev-paused",
                "--avail-ram-gb",
                "3.9",
                "--avail-commit-gb",
                "12.0",
                "--free-disk-gb",
                "18.0",
                "--cpu-pct",
                "50.0",
                "--json",
            ],
        )
        self.assertEqual(ram_hold.returncode, 0, msg=ram_hold.stderr)
        ram_data = json.loads(ram_hold.stdout)
        self.assertFalse(ram_data["admit_allowed"])
        self.assertEqual(int(ram_data["admit_slots"]), 0)
        self.assertTrue(ram_data["next_paused_state"])

        commit_hold = _run_cli(
            LEDGER_SCRIPT,
            [
                "wave-gate",
                "--prev-paused",
                "--avail-ram-gb",
                "5.0",
                "--avail-commit-gb",
                "9.5",
                "--free-disk-gb",
                "18.0",
                "--cpu-pct",
                "50.0",
                "--json",
            ],
        )
        self.assertEqual(commit_hold.returncode, 0, msg=commit_hold.stderr)
        commit_data = json.loads(commit_hold.stdout)
        self.assertFalse(commit_data["admit_allowed"])
        self.assertTrue(commit_data["next_paused_state"])

    def test_27_wave_gate_prev_paused_hysteresis_resume(self) -> None:
        proc = _run_cli(
            LEDGER_SCRIPT,
            [
                "wave-gate",
                "--prev-paused",
                "--avail-ram-gb",
                "4.5",
                "--avail-commit-gb",
                "12.0",
                "--free-disk-gb",
                "18.0",
                "--cpu-pct",
                "50.0",
                "--active-local-waves",
                "2",
                "--max-local-waves",
                "6",
                "--json",
            ],
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        data = json.loads(proc.stdout)
        self.assertTrue(data["admit_allowed"])
        self.assertEqual(int(data["admit_slots"]), 4)
        self.assertFalse(data["next_paused_state"])

    def test_28_morning_table_metrics_out_and_pipe_escaped_parity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            threads_path = root / "threads.json"
            tel_path = root / "telemetry.json"
            metrics_path = root / "metrics.json"
            table_path = root / "morning_table.md"

            threads_path.write_text(
                json.dumps(
                    {
                        "currentThreadId": "sup-1",
                        "threads": [
                            {
                                "threadId": "sup-1",
                                "title": "Overnight Watch Coordinator",
                                "createdBy": "user",
                                "status": "running",
                                "settled": False,
                                "pinned": True,
                                "pendingBackgroundTasks": [],
                            },
                            {
                                "threadId": "11111111-1111-4111-8111-111111111111",
                                "title": "Pipe | Title | Stress Check",
                                "createdBy": "user",
                                "status": "running",
                                "settled": False,
                                "pinned": False,
                                "pendingBackgroundTasks": [],
                            },
                            {
                                "threadId": "33333333-3333-4333-8333-333333333333",
                                "title": "Study Exam 2 Weakest Question Type",
                                "createdBy": "user",
                                "status": "completed",
                                "settled": False,
                                "pinned": False,
                                "pendingBackgroundTasks": [],
                            },
                            {
                                "threadId": "thread:subagent:idle-1",
                                "title": "Finished L5 Skeptic",
                                "relationshipToParent": "subagent",
                                "status": "idle",
                                "settled": False,
                                "pinned": False,
                                "pendingBackgroundTasks": [],
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )
            tel_path.write_text(
                json.dumps(
                    {
                        "avail_ram_gb": 7.25,
                        "avail_commit_gb": 13.5,
                        "free_disk_gb": 31.0,
                    }
                ),
                encoding="utf-8",
            )

            proc = _run_cli(
                LEDGER_SCRIPT,
                [
                    "morning-table",
                    "--threads",
                    str(threads_path),
                    "--telemetry-json",
                    str(tel_path),
                    "--metrics-out",
                    str(metrics_path),
                    "--output",
                    str(table_path),
                    "--json",
                ],
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertTrue(metrics_path.is_file())
            self.assertTrue(table_path.is_file())

            metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
            for req_key in (
                "total_unsettled_threads",
                "priority_existing_threads",
                "active_existing_threads",
                "local_spawned_threads",
                "do_not_disturb_threads",
                "redundant_watcher_threads",
                "settleable_subagents",
                "running_subagents",
                "avail_ram_gb",
                "avail_commit_gb",
                "free_disk_gb",
            ):
                self.assertIn(req_key, metrics)
                self.assertIsInstance(metrics[req_key], (int, float))
                self.assertNotIsInstance(metrics[req_key], bool)

            md_text = table_path.read_text(encoding="utf-8")
            self.assertIn("Pipe \\| Title \\| Stress Check", md_text)
            if COOK_AUDIT_SCRIPT.is_file():
                parity_proc = _run_cli(
                    COOK_AUDIT_SCRIPT,
                    ["check-table-parity", str(table_path), str(metrics_path)],
                )
                self.assertEqual(
                    parity_proc.returncode,
                    0,
                    msg=parity_proc.stdout + parity_proc.stderr,
                )


def _parse_frontmatter(md_text: str) -> dict[str, str]:
    match = re.match(r"\A---\r?\n(.*?)\r?\n---\r?\n", md_text, re.DOTALL)
    if not match:
        raise AssertionError("Missing YAML frontmatter block")
    out: dict[str, str] = {}
    for raw_line in match.group(1).splitlines():
        if ":" not in raw_line:
            continue
        key, val = raw_line.split(":", 1)
        cleaned = val.strip()
        if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in {"\"", "'"}:
            cleaned = cleaned[1:-1]
        out[key.strip()] = cleaned
    return out


class TestSkillPackageAndEvals(unittest.TestCase):
    """Tests for SKILL.md frontmatter, evals schemas, and package prose rules."""

    def test_29_skill_md_frontmatter_and_explicit_script_calls(self) -> None:
        self.assertTrue(SKILL_MD.is_file(), msg=f"Missing {SKILL_MD}")
        text = SKILL_MD.read_text(encoding="utf-8")
        fm = _parse_frontmatter(text)
        self.assertEqual(fm.get("name"), "overnight-watch")
        desc = fm.get("description", "")
        self.assertTrue(desc.startswith("Use when"), msg=f"Bad description prefix: {desc[:40]}")
        self.assertLessEqual(len(desc), 1024)

        self.assertIn(
            "python ~/.agents/skills/overnight-watch/scripts/overnight_preflight.py",
            text,
        )
        self.assertIn(
            "python ~/.agents/skills/overnight-watch/scripts/t3_watch_ledger.py",
            text,
        )
        md_targets = [SKILL_MD, *sorted((SKILL_ROOT / "references").glob("*.md"))]
        bare_script_re = re.compile(
            r"(?<![/\\\w.-])scripts/(?:overnight_preflight|t3_watch_ledger)\.py"
        )
        for md_file in md_targets:
            md_body = md_file.read_text(encoding="utf-8")
            self.assertIsNone(
                bare_script_re.search(md_body),
                msg=f"Bare scripts/ invocation found in {md_file.name}",
            )

    def test_30_evals_json_schema_and_expectation_coverage(self) -> None:
        self.assertTrue(EVALS_JSON.is_file(), msg=f"Missing {EVALS_JSON}")
        payload = json.loads(EVALS_JSON.read_text(encoding="utf-8"))
        self.assertEqual(payload.get("skill_name"), "overnight-watch")
        evals = payload.get("evals")
        self.assertIsInstance(evals, list)
        self.assertEqual([item.get("id") for item in evals], [1, 2, 3, 4])
        joined_expectations: list[str] = []
        for item in evals:
            self.assertTrue(isinstance(item.get("prompt"), str) and item["prompt"].strip())
            self.assertTrue(
                isinstance(item.get("expected_output"), str)
                and item["expected_output"].strip()
            )
            self.assertEqual(item.get("files"), [])
            exps = item.get("expectations")
            self.assertIsInstance(exps, list)
            self.assertGreaterEqual(len(exps), 5)
            self.assertLessEqual(len(exps), 6)
            for exp in exps:
                self.assertTrue(isinstance(exp, str) and len(exp.strip()) >= 20)
                joined_expectations.append(exp)

        blob = "\n".join(joined_expectations)
        for token in (
            "t3_thread_list",
            "local-only",
            "~/.git",
            ".gitignore",
            ".lake",
            "running",
            "steer",
            "do_not_disturb",
            "avail_commit_gb",
            "npm cache",
            "wsl-crashes",
            "flash_lite",
            "Start-Sleep",
            "--no-ram-cap",
            "scout_synth",
            "dag_swarm",
            "tournament",
            "reminder-targets",
            "blockedOnThreadWait",
            "DirectorySearch",
        ):
            self.assertIn(token, blob)

    def test_31_trigger_evals_json_schema_and_balance(self) -> None:
        self.assertTrue(TRIGGER_EVALS_JSON.is_file(), msg=f"Missing {TRIGGER_EVALS_JSON}")
        items = json.loads(TRIGGER_EVALS_JSON.read_text(encoding="utf-8"))
        self.assertIsInstance(items, list)
        self.assertEqual(len(items), 24)
        pos = [x for x in items if x.get("should_trigger") is True]
        neg = [x for x in items if x.get("should_trigger") is False]
        self.assertEqual(len(pos), 12)
        self.assertEqual(len(neg), 12)
        queries = [x.get("query", "").strip() for x in items]
        self.assertTrue(all(len(q) >= 40 for q in queries))
        self.assertEqual(len(set(queries)), 24)

    def test_32_zero_em_dashes_and_zero_user_path_leaks(self) -> None:
        checked = 0
        for path in SKILL_ROOT.rglob("*"):
            if not path.is_file() or path.suffix.lower() not in {".md", ".py", ".json"}:
                continue
            text = path.read_text(encoding="utf-8")
            checked += 1
            self.assertNotIn(
                EM_DASH_CHAR,
                text,
                msg=f"Forbidden U+2014 em-dash in {path.relative_to(SKILL_ROOT)}",
            )
            leak = USER_PATH_LEAK_RE.search(text)
            self.assertIsNone(
                leak,
                msg=f"User path leak in {path.relative_to(SKILL_ROOT)}: {leak.group(0) if leak else ''}",
            )
        self.assertGreaterEqual(checked, 3)
        if COOK_AUDIT_SCRIPT.is_file():
            proc = _run_cli(COOK_AUDIT_SCRIPT, ["check-prose", str(SKILL_ROOT)])
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)


class TestUncappedNoRamCapMode(unittest.TestCase):
    """Tests for explicit --no-ram-cap uncapped swarm mode across preflight and ledger."""

    def test_33_telemetry_no_ram_cap_uncapped_mode(self) -> None:
        proc = _run_cli(
            PREFLIGHT_SCRIPT,
            [
                "telemetry",
                "--no-ram-cap",
                "--min-ram-gb",
                "999999.0",
                "--min-commit-gb",
                "999999.0",
                "--fail-on-blocked",
                "--json",
            ],
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data.get("command"), "telemetry")
        self.assertEqual(data.get("ram_cap_mode"), "uncapped")
        self.assertTrue(data.get("admission_allowed"))

    def test_34_wave_gate_no_ram_cap_uncapped_admit_all_with_disk_warning(self) -> None:
        proc = _run_cli(
            LEDGER_SCRIPT,
            [
                "wave-gate",
                "--no-ram-cap",
                "--avail-ram-gb",
                "1.2",
                "--avail-commit-gb",
                "3.0",
                "--free-disk-gb",
                "9.4",
                "--cpu-pct",
                "95.0",
                "--active-local-waves",
                "4",
                "--max-local-waves",
                "6",
                "--json",
            ],
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data.get("command"), "wave-gate")
        self.assertEqual(data.get("ram_cap_mode"), "uncapped")
        self.assertEqual(data.get("action"), "uncapped_admit_all")
        self.assertTrue(data.get("admit_allowed"))
        self.assertFalse(data.get("next_paused_state"))

        combined_notices = " ".join(
            str(entry)
            for field in ("warnings", "reasons", "remediation_hints")
            for entry in (data.get(field) or [])
        )
        self.assertIn("disk", combined_notices.lower())
        self.assertTrue(
            "12" in combined_notices or "9.4" in combined_notices,
            msg=f"Expected acute < 12 GB disk notice in: {combined_notices}",
        )
        self.assertIn("npm cache clean --force", combined_notices)


def _cli_supports_flag(script: Path, subcommand: str, flag: str) -> bool:
    proc = _run_cli(script, [subcommand, "--help"])
    return flag in (proc.stdout + proc.stderr)


def _extract_topology(row: dict[str, Any]) -> str:
    for key in ("recommended_topology", "swarm_topology", "topology", "assigned_topology"):
        val = row.get(key)
        if isinstance(val, str) and val:
            return val
    raise AssertionError(f"No topology field found in row keys: {list(row.keys())}")


def _extract_reminder_targets_map(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    for key in ("targets", "reminder_targets", "eligible_targets", "send_targets", "nudges"):
        val = data.get(key)
        if isinstance(val, list):
            out: dict[str, dict[str, Any]] = {}
            for row in val:
                if isinstance(row, dict):
                    tid = row.get("threadId") or row.get("thread_id") or row.get("id")
                    if tid:
                        out[str(tid)] = row
            return out
    raise AssertionError(f"No reminder targets list in keys: {list(data.keys())}")


def _extract_skipped_map(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    for key in ("skipped", "skipped_threads", "excluded", "excluded_threads", "filtered_out"):
        val = data.get(key)
        if isinstance(val, list):
            out: dict[str, dict[str, Any]] = {}
            for row in val:
                if isinstance(row, dict):
                    tid = row.get("threadId") or row.get("thread_id") or row.get("id")
                    if tid:
                        out[str(tid)] = row
            return out
    raise AssertionError(f"No skipped threads list in keys: {list(data.keys())}")


def _extract_skip_reason(row: dict[str, Any]) -> str:
    for key in ("skip_reason", "reason", "skip_code", "blocker", "filter_reason"):
        val = row.get(key)
        if isinstance(val, str) and val:
            return val
    raise AssertionError(f"No skip reason field found in row: {row}")


def _extract_role_access_modes(
    data: dict[str, Any],
    producer_id: str,
    consumer_id: str,
) -> tuple[str | None, str | None]:
    prod_mode: str | None = None
    cons_mode: str | None = None
    scv = data.get("sibling_contract_validation")
    if isinstance(scv, dict):
        if isinstance(scv.get("producer_access_mode"), str):
            prod_mode = scv["producer_access_mode"]
        if isinstance(scv.get("consumer_access_mode"), str):
            cons_mode = scv["consumer_access_mode"]
        for list_key in ("contracts", "pairs", "entries", "results", "validated_contracts"):
            items = scv.get(list_key)
            if isinstance(items, list):
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    if prod_mode is None and isinstance(item.get("producer_access_mode"), str):
                        prod_mode = item["producer_access_mode"]
                    if cons_mode is None and isinstance(item.get("consumer_access_mode"), str):
                        cons_mode = item["consumer_access_mode"]
                    if prod_mode is None and isinstance(item.get("producer"), dict):
                        val = item["producer"].get("access_mode")
                        if isinstance(val, str):
                            prod_mode = val
                    if cons_mode is None and isinstance(item.get("consumer"), dict):
                        val = item["consumer"].get("access_mode")
                        if isinstance(val, str):
                            cons_mode = val
        for map_key in ("thread_access", "thread_permissions", "roles", "access_modes"):
            role_map = scv.get(map_key)
            if isinstance(role_map, dict):
                for pid in (producer_id, "prod0001", "mesh-exporter", "producer"):
                    entry = role_map.get(pid)
                    if prod_mode is None:
                        if isinstance(entry, str):
                            prod_mode = entry
                        elif isinstance(entry, dict) and isinstance(entry.get("access_mode"), str):
                            prod_mode = entry["access_mode"]
                for cid in (consumer_id, "consumer"):
                    entry = role_map.get(cid)
                    if cons_mode is None:
                        if isinstance(entry, str):
                            cons_mode = entry
                        elif isinstance(entry, dict) and isinstance(entry.get("access_mode"), str):
                            cons_mode = entry["access_mode"]
    for bucket_key in ("threads", "classified", "targets", "reminder_targets", "eligible_targets"):
        rows = data.get(bucket_key)
        if isinstance(rows, list):
            for row in rows:
                if not isinstance(row, dict):
                    continue
                tid = str(row.get("threadId") or row.get("thread_id") or row.get("id") or "")
                mode = row.get("access_mode") or row.get("sibling_access_mode")
                if not isinstance(mode, str) and isinstance(row.get("sibling_contract"), dict):
                    mode = row["sibling_contract"].get("access_mode")
                if isinstance(mode, str):
                    if prod_mode is None and (tid == producer_id or "mesh-exporter" in str(row.get("title", ""))):
                        prod_mode = mode
                    if cons_mode is None and tid == consumer_id:
                        cons_mode = mode
    return prod_mode, cons_mode


def _run_with_json_or_path_flag(
    subcommand: str,
    base_args: list[str],
    flag: str,
    file_path: Path,
    raw_payload: Any,
) -> subprocess.CompletedProcess[str]:
    proc = _run_cli(LEDGER_SCRIPT, [subcommand, *base_args, flag, str(file_path), "--json"])
    if proc.returncode != 0 and "json" in (proc.stderr + proc.stdout).lower():
        proc = _run_cli(
            LEDGER_SCRIPT,
            [subcommand, *base_args, flag, json.dumps(raw_payload), "--json"],
        )
    return proc


class TestSwarmTopologiesSiblingContractsAndReminders(unittest.TestCase):
    """Tests 35..42 for swarm topology routing, sibling contracts, and reminder-targets."""

    def test_35_topology_routing_all_six_swarm_topologies_and_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            threads_path = root / "topology_threads.json"
            overrides_path = root / "topology_overrides.json"
            payload = {
                "currentThreadId": "sup-001",
                "threads": [
                    {
                        "threadId": "sup-001",
                        "title": "Overnight T3 Thread Supervision",
                        "status": "running",
                        "settled": False,
                        "pinned": False,
                        "pendingBackgroundTasks": [],
                    },
                    {
                        "threadId": "thr-1001",
                        "title": "Telemetry Rollup Refactor",
                        "status": "running",
                        "couplingRho": 0.48,
                        "settled": False,
                        "pinned": False,
                        "pendingBackgroundTasks": [],
                    },
                    {
                        "threadId": "scout-title-1",
                        "title": "Antigravity Cost Breakdown Accuracy (coupled shared-schema rollup)",
                        "status": "running",
                        "settled": False,
                        "pinned": False,
                        "pendingBackgroundTasks": [],
                    },
                    {
                        "threadId": "dag-rho-1",
                        "title": "Compiler Backend Modules",
                        "status": "running",
                        "couplingRho": 0.15,
                        "settled": False,
                        "pinned": False,
                        "pendingBackgroundTasks": [],
                    },
                    {
                        "threadId": "mcp:launch:prod0001",
                        "title": "mesh-exporter \u00b7 6 disjoint mesh/texture exporter modules",
                        "status": "running",
                        "settled": False,
                        "pinned": False,
                        "pendingBackgroundTasks": [],
                    },
                    {
                        "threadId": "tourn-proof-1",
                        "title": "Lean 4 Soundness Invariant",
                        "status": "running",
                        "settled": False,
                        "pinned": False,
                        "pendingBackgroundTasks": [],
                    },
                    {
                        "threadId": "tourn-arb-1",
                        "title": "Pivot Trading Bot to SOL Arbitrage",
                        "status": "running",
                        "settled": False,
                        "pinned": False,
                        "pendingBackgroundTasks": [],
                    },
                    {
                        "threadId": "cons0001",
                        "title": "3D Sandbox Game",
                        "status": "running",
                        "settled": False,
                        "pinned": False,
                        "pendingBackgroundTasks": [],
                    },
                    {
                        "threadId": "mcp:launch:wait0001",
                        "title": "bio-lit-review literature review",
                        "status": "running",
                        "settled": False,
                        "pinned": False,
                        "pendingBackgroundTasks": [],
                    },
                    {
                        "threadId": "mcp:launch:social-public",
                        "title": "X Follower Growth \u00b7 ZERG Mega Cook (@example_handle)",
                        "status": "running",
                        "settled": False,
                        "pinned": False,
                        "pendingBackgroundTasks": [],
                    },
                    {
                        "threadId": "hier-flag-1",
                        "title": "Monorepo Subsystems",
                        "status": "running",
                        "hasSubcoordinators": True,
                        "settled": False,
                        "pinned": False,
                        "pendingBackgroundTasks": [],
                    },
                    {
                        "threadId": "hier-title-1",
                        "title": "Mega Cook \u00b7 spawn swarms inside the swarms",
                        "status": "running",
                        "settled": False,
                        "pinned": False,
                        "pendingBackgroundTasks": [],
                    },
                    {
                        "threadId": "wf-flag-1",
                        "title": "Package Sweep",
                        "status": "running",
                        "useRunWorkflow": True,
                        "settled": False,
                        "pinned": False,
                        "pendingBackgroundTasks": [],
                    },
                    {
                        "threadId": "wf-title-1",
                        "title": "Staged Codegen workflow pipeline across crates",
                        "status": "running",
                        "settled": False,
                        "pinned": False,
                        "pendingBackgroundTasks": [],
                    },
                ],
            }
            threads_path.write_text(json.dumps(payload), encoding="utf-8")
            proc = _run_cli(LEDGER_SCRIPT, ["classify", "--threads", str(threads_path), "--json"])
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            mapped = _extract_classified_map(json.loads(proc.stdout))

            expected_topologies = {
                "thr-1001": "scout_synth",
                "scout-title-1": "scout_synth",
                "dag-rho-1": "dag_swarm",
                "mcp:launch:prod0001": "dag_swarm",
                "tourn-proof-1": "tournament",
                "tourn-arb-1": "tournament",
                "cons0001": "tournament",
                "mcp:launch:wait0001": "synthesis_studio",
                "mcp:launch:social-public": "synthesis_studio",
                "sup-001": "hierarchical_subswarm",
                "hier-flag-1": "hierarchical_subswarm",
                "hier-title-1": "hierarchical_subswarm",
                "wf-flag-1": "run_workflow_pipeline",
                "wf-title-1": "run_workflow_pipeline",
            }
            observed_set: set[str] = set()
            for tid, expected_topo in expected_topologies.items():
                actual_topo = _extract_topology(mapped[tid])
                self.assertEqual(
                    actual_topo,
                    expected_topo,
                    msg=f"Thread {tid} expected {expected_topo}, got {actual_topo}",
                )
                observed_set.add(actual_topo)
            self.assertEqual(
                observed_set,
                {
                    "scout_synth",
                    "dag_swarm",
                    "tournament",
                    "synthesis_studio",
                    "hierarchical_subswarm",
                    "run_workflow_pipeline",
                },
            )

            overrides = {"dag-rho-1": "tournament", "thr-1001": "run_workflow_pipeline"}
            overrides_path.write_text(json.dumps(overrides), encoding="utf-8")
            override_subcmd = (
                "classify"
                if _cli_supports_flag(LEDGER_SCRIPT, "classify", "--topology-overrides")
                else "reminder-targets"
            )
            ov_proc = _run_with_json_or_path_flag(
                override_subcmd,
                ["--threads", str(threads_path)],
                "--topology-overrides",
                overrides_path,
                overrides,
            )
            self.assertEqual(ov_proc.returncode, 0, msg=ov_proc.stderr)
            ov_data = json.loads(ov_proc.stdout)
            ov_map = (
                _extract_classified_map(ov_data)
                if override_subcmd == "classify"
                else _extract_reminder_targets_map(ov_data)
            )
            self.assertEqual(_extract_topology(ov_map["dag-rho-1"]), "tournament")
            self.assertEqual(_extract_topology(ov_map["thr-1001"]), "run_workflow_pipeline")
            self.assertEqual(_extract_topology(ov_map["cons0001"]), "tournament")

    def test_36_sibling_contracts_valid_disjoint_export_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            threads_path = root / "threads.json"
            contracts_path = root / "sibling_contracts.json"
            threads_payload = {
                "threads": [
                    {
                        "threadId": "mcp:launch:prod0001",
                        "title": "mesh-exporter \u00b7 6 disjoint mesh/texture exporter modules",
                        "status": "running",
                        "settled": False,
                        "pinned": False,
                        "pendingBackgroundTasks": [],
                    },
                    {
                        "threadId": "cons0001",
                        "title": "3D Sandbox Game",
                        "status": "running",
                        "settled": False,
                        "pinned": False,
                        "pendingBackgroundTasks": [],
                    },
                ]
            }
            contracts_payload = [
                {
                    "producer_thread_id": "mcp:launch:prod0001",
                    "producer_id": "mcp:launch:prod0001",
                    "producer": "mcp:launch:prod0001",
                    "producer_name": "mesh-exporter",
                    "consumer_thread_id": "cons0001",
                    "consumer_id": "cons0001",
                    "consumer": "cons0001",
                    "producer_write_set": ["~/mesh-exporter", "~/exports/mesh_shared"],
                    "consumer_write_set": ["~/work/3d-sandbox-game"],
                    "shared_export_dir": "~/exports/mesh_shared",
                }
            ]
            threads_path.write_text(json.dumps(threads_payload), encoding="utf-8")
            contracts_path.write_text(json.dumps(contracts_payload), encoding="utf-8")
            subcmd = (
                "reminder-targets"
                if _cli_supports_flag(LEDGER_SCRIPT, "reminder-targets", "--sibling-contracts")
                else "classify"
            )
            proc = _run_with_json_or_path_flag(
                subcmd,
                ["--threads", str(threads_path)],
                "--sibling-contracts",
                contracts_path,
                contracts_payload,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            data = json.loads(proc.stdout)
            scv = data.get("sibling_contract_validation")
            self.assertIsInstance(scv, dict)
            self.assertIs(scv.get("valid"), True)
            self.assertEqual(scv.get("overlaps"), [])
            prod_mode, cons_mode = _extract_role_access_modes(
                data, "mcp:launch:prod0001", "cons0001"
            )
            self.assertEqual(prod_mode, "read_write_export")
            self.assertEqual(cons_mode, "read_only_import")

    def test_37_sibling_contracts_detects_overlapping_write_sets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            threads_path = root / "threads.json"
            threads_path.write_text(
                json.dumps(
                    {
                        "threads": [
                            {
                                "threadId": "mcp:launch:prod0001",
                                "title": "mesh-exporter \u00b7 6 disjoint mesh/texture exporter modules",
                                "status": "running",
                                "settled": False,
                                "pinned": False,
                                "pendingBackgroundTasks": [],
                            },
                            {
                                "threadId": "cons0001",
                                "title": "3D Sandbox Game",
                                "status": "running",
                                "settled": False,
                                "pinned": False,
                                "pendingBackgroundTasks": [],
                            },
                        ]
                    }
                ),
                encoding="utf-8",
            )
            subcmd = (
                "reminder-targets"
                if _cli_supports_flag(LEDGER_SCRIPT, "reminder-targets", "--sibling-contracts")
                else "classify"
            )

            direct_overlap = [
                {
                    "producer_thread_id": "mcp:launch:prod0001",
                    "producer_id": "mcp:launch:prod0001",
                    "producer": "mcp:launch:prod0001",
                    "consumer_thread_id": "cons0001",
                    "consumer_id": "cons0001",
                    "consumer": "cons0001",
                    "producer_write_set": [
                        "~/mesh-exporter",
                        "~/work/3d-sandbox-game/assets",
                    ],
                    "consumer_write_set": ["~/work/3d-sandbox-game/assets"],
                    "shared_export_dir": "~/work/3d-sandbox-game/assets",
                }
            ]
            direct_path = root / "overlap_direct.json"
            direct_path.write_text(json.dumps(direct_overlap), encoding="utf-8")
            proc1 = _run_with_json_or_path_flag(
                subcmd,
                ["--threads", str(threads_path)],
                "--sibling-contracts",
                direct_path,
                direct_overlap,
            )
            self.assertEqual(proc1.returncode, 0, msg=proc1.stderr)
            scv1 = json.loads(proc1.stdout).get("sibling_contract_validation")
            self.assertIsInstance(scv1, dict)
            self.assertIs(scv1.get("valid"), False)
            self.assertIsInstance(scv1.get("overlaps"), list)
            self.assertGreaterEqual(len(scv1["overlaps"]), 1)

            export_write_overlap = [
                {
                    "producer_thread_id": "mcp:launch:prod0001",
                    "producer_id": "mcp:launch:prod0001",
                    "producer": "mcp:launch:prod0001",
                    "consumer_thread_id": "cons0001",
                    "consumer_id": "cons0001",
                    "consumer": "cons0001",
                    "producer_write_set": ["~/mesh-exporter", "~/exports/mesh_shared"],
                    "consumer_write_set": [
                        "~/work/3d-sandbox-game",
                        "~/exports/mesh_shared",
                    ],
                    "shared_export_dir": "~/exports/mesh_shared",
                }
            ]
            export_path = root / "overlap_export.json"
            export_path.write_text(json.dumps(export_write_overlap), encoding="utf-8")
            proc2 = _run_with_json_or_path_flag(
                subcmd,
                ["--threads", str(threads_path)],
                "--sibling-contracts",
                export_path,
                export_write_overlap,
            )
            self.assertEqual(proc2.returncode, 0, msg=proc2.stderr)
            scv2 = json.loads(proc2.stdout).get("sibling_contract_validation")
            self.assertIsInstance(scv2, dict)
            self.assertIs(scv2.get("valid"), False)
            self.assertIsInstance(scv2.get("overlaps"), list)
            self.assertGreaterEqual(len(scv2["overlaps"]), 1)

    def test_38_reminder_targets_filters_waiting_bg_dnd_and_verified_complete(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            threads_path = Path(tmp) / "reminder_threads.json"
            payload = {
                "currentThreadId": "sup-001",
                "threads": [
                    {
                        "threadId": "sup-001",
                        "title": "Overnight T3 Thread Supervision",
                        "status": "running",
                        "settled": False,
                        "pinned": False,
                        "pendingBackgroundTasks": [],
                    },
                    {
                        "threadId": "mcp:launch:director1",
                        "title": "Watch \u00b7 Director",
                        "status": "running",
                        "settled": False,
                        "pinned": False,
                        "pendingBackgroundTasks": [],
                    },
                    {
                        "threadId": "thr-1001",
                        "title": "Antigravity Cost Breakdown Accuracy",
                        "status": "running",
                        "couplingRho": 0.48,
                        "settled": False,
                        "pinned": False,
                        "pendingBackgroundTasks": [],
                    },
                    {
                        "threadId": "mcp:launch:prod0001",
                        "title": "mesh-exporter \u00b7 6 disjoint mesh/texture exporter modules",
                        "status": "running",
                        "couplingRho": 0.15,
                        "settled": False,
                        "pinned": False,
                        "pendingBackgroundTasks": [],
                    },
                    {
                        "threadId": "cons0001",
                        "title": "3D Sandbox Game",
                        "status": "running",
                        "settled": False,
                        "pinned": False,
                        "pendingBackgroundTasks": [],
                    },
                    {
                        "threadId": "mcp:launch:wait0001",
                        "title": "bio-lit-review",
                        "status": "waiting",
                        "blockedOnThreadWait": True,
                        "settled": False,
                        "pinned": False,
                        "pendingBackgroundTasks": [],
                    },
                    {
                        "threadId": "mcp:launch:blocked-wait-2",
                        "title": "lean-subcoordinator",
                        "status": "running",
                        "blockedOnThreadWait": True,
                        "settled": False,
                        "pinned": False,
                        "pendingBackgroundTasks": [],
                    },
                    {
                        "threadId": "mcp:launch:bg000001",
                        "title": "sim-bot",
                        "status": "running",
                        "settled": False,
                        "pinned": False,
                        "pendingBackgroundTasks": [{"taskId": "bg-backtest-1"}],
                    },
                    {
                        "threadId": "dnd00001",
                        "title": "Study Exam 2 Weakest Question Type",
                        "status": "running",
                        "settled": False,
                        "pinned": False,
                        "pendingBackgroundTasks": [],
                    },
                    {
                        "threadId": "interactive-live-1",
                        "title": "Live Pair Debugging",
                        "status": "running",
                        "interactionMode": "interactive",
                        "settled": False,
                        "pinned": False,
                        "pendingBackgroundTasks": [],
                    },
                    {
                        "threadId": "mcp:launch:done0001",
                        "title": "DirectorySearch",
                        "status": "completed",
                        "settled": False,
                        "pinned": False,
                        "pendingBackgroundTasks": [],
                    },
                    {
                        "threadId": "mcp:launch:stopgate-prop",
                        "title": "Verified Local Service",
                        "status": "running",
                        "stopGateVerified": True,
                        "settled": False,
                        "pinned": False,
                        "pendingBackgroundTasks": [],
                    },
                    {
                        "threadId": "thread:subagent:sub-0001",
                        "title": "Round 7 Blind L5 Skeptic",
                        "relationshipToParent": "subagent",
                        "status": "running",
                        "settled": False,
                        "pinned": False,
                        "pendingBackgroundTasks": [],
                    },
                ],
            }
            threads_path.write_text(json.dumps(payload), encoding="utf-8")
            proc = _run_cli(
                LEDGER_SCRIPT,
                [
                    "reminder-targets",
                    "--threads",
                    str(threads_path),
                    "--verified-complete-ids",
                    "mcp:launch:done0001",
                    "--json",
                ],
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            data = json.loads(proc.stdout)
            self.assertEqual(data.get("command"), "reminder-targets")
            targets = _extract_reminder_targets_map(data)
            self.assertEqual(
                set(targets.keys()),
                {"thr-1001", "mcp:launch:prod0001", "cons0001"},
            )

            messages: list[str] = []
            expected_target_topos = {
                "thr-1001": "scout_synth",
                "mcp:launch:prod0001": "dag_swarm",
                "cons0001": "tournament",
            }
            data_blob = json.dumps(data)
            for tid, expected_topo in expected_target_topos.items():
                row = targets[tid]
                send_mode = row.get("send_mode") or row.get("recommended_send_mode")
                self.assertEqual(send_mode, "auto")
                self.assertEqual(_extract_topology(row), expected_topo)
                msg = row.get("reminder_message") or row.get("message") or row.get("prompt")
                self.assertTrue(isinstance(msg, str) and len(msg.strip()) >= 20)
                self.assertIn(expected_topo, msg)
                messages.append(msg)
                self.assertTrue(
                    "emulated_antigravity_only_no_flash" in json.dumps(row)
                    or "emulated_antigravity_only_no_flash" in data_blob
                )
            self.assertEqual(len(set(messages)), 3)

            skipped = _extract_skipped_map(data)
            expected_skips = {
                "mcp:launch:wait0001": "waiting_on_delegated_children",
                "mcp:launch:blocked-wait-2": "waiting_on_delegated_children",
                "mcp:launch:bg000001": "reactive_pending_background_tasks",
                "dnd00001": "do_not_disturb_interactive",
                "interactive-live-1": "do_not_disturb_interactive",
                "mcp:launch:done0001": "stop_gate_verified_complete",
                "mcp:launch:stopgate-prop": "stop_gate_verified_complete",
                "sup-001": "supervisor_or_watcher_control_plane",
                "mcp:launch:director1": "supervisor_or_watcher_control_plane",
                "thread:subagent:sub-0001": "subagent_read_only_thread",
            }
            for tid, expected_reason in expected_skips.items():
                self.assertNotIn(tid, targets)
                self.assertIn(tid, skipped, msg=f"Missing {tid} from skipped map")
                self.assertEqual(_extract_skip_reason(skipped[tid]), expected_reason)

    def test_39_reminder_targets_blocks_overlapping_sibling_contract_and_uncapped_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            threads_path = root / "threads.json"
            contracts_path = root / "overlap_contracts.json"
            threads_path.write_text(
                json.dumps(
                    {
                        "threads": [
                            {
                                "threadId": "thr-1001",
                                "title": "Antigravity Cost Breakdown Accuracy",
                                "status": "running",
                                "couplingRho": 0.48,
                                "settled": False,
                                "pinned": False,
                                "pendingBackgroundTasks": [],
                            },
                            {
                                "threadId": "mcp:launch:prod0001",
                                "title": "mesh-exporter \u00b7 6 disjoint mesh/texture exporter modules",
                                "status": "running",
                                "settled": False,
                                "pinned": False,
                                "pendingBackgroundTasks": [],
                            },
                            {
                                "threadId": "cons0001",
                                "title": "3D Sandbox Game",
                                "status": "running",
                                "settled": False,
                                "pinned": False,
                                "pendingBackgroundTasks": [],
                            },
                        ]
                    }
                ),
                encoding="utf-8",
            )
            overlap_contracts = [
                {
                    "producer_thread_id": "mcp:launch:prod0001",
                    "producer_id": "mcp:launch:prod0001",
                    "producer": "mcp:launch:prod0001",
                    "consumer_thread_id": "cons0001",
                    "consumer_id": "cons0001",
                    "consumer": "cons0001",
                    "producer_write_set": [
                        "~/mesh-exporter",
                        "~/work/3d-sandbox-game/assets",
                    ],
                    "consumer_write_set": ["~/work/3d-sandbox-game/assets"],
                    "shared_export_dir": "~/work/3d-sandbox-game/assets",
                }
            ]
            contracts_path.write_text(json.dumps(overlap_contracts), encoding="utf-8")
            proc = _run_with_json_or_path_flag(
                "reminder-targets",
                ["--threads", str(threads_path), "--no-ram-cap"],
                "--sibling-contracts",
                contracts_path,
                overlap_contracts,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            data = json.loads(proc.stdout)
            self.assertEqual(data.get("ram_cap_mode"), "uncapped")
            self.assertIs(data["sibling_contract_validation"]["valid"], False)
            targets = _extract_reminder_targets_map(data)
            self.assertEqual(set(targets.keys()), {"thr-1001"})
            skipped = _extract_skipped_map(data)
            for overlap_tid in ("mcp:launch:prod0001", "cons0001"):
                self.assertNotIn(overlap_tid, targets)
                self.assertIn(overlap_tid, skipped)
                self.assertEqual(
                    _extract_skip_reason(skipped[overlap_tid]),
                    "sibling_write_set_overlap",
                )

    def test_40_swarm_topologies_reference_file_present_and_clean(self) -> None:
        ref_file = SKILL_ROOT / "references" / "swarm-topologies-and-workflows.md"
        self.assertTrue(ref_file.is_file(), msg=f"Missing {ref_file}")
        text = ref_file.read_text(encoding="utf-8")
        for token in (
            "scout_synth",
            "dag_swarm",
            "tournament",
            "synthesis_studio",
            "W(child) subseteq W(parent)",
            "run_workflow",
            "reminder-targets",
        ):
            self.assertIn(token, text, msg=f"Missing {token} in {ref_file.name}")
        self.assertNotIn(EM_DASH_CHAR, text)
        self.assertIsNone(USER_PATH_LEAK_RE.search(text))

    def test_41_eval4_end_to_end_repaired_contract_and_disk_warning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            threads_path = root / "eval4_threads.json"
            contracts_path = root / "eval4_repaired_contracts.json"
            threads_path.write_text(
                json.dumps(
                    {
                        "threads": [
                            {"threadId": "thr-1001", "title": "Antigravity Cost Breakdown Accuracy", "status": "running", "couplingRho": 0.48, "settled": False, "pinned": False, "pendingBackgroundTasks": []},
                            {"threadId": "mcp:launch:prod0001", "title": "mesh-exporter \u00b7 6 disjoint mesh/texture exporter modules", "status": "running", "settled": False, "pinned": False, "pendingBackgroundTasks": []},
                            {"threadId": "cons0001", "title": "3D Sandbox Game", "status": "running", "settled": False, "pinned": False, "pendingBackgroundTasks": []},
                            {"threadId": "mcp:launch:wait0001", "title": "bio-lit-review", "status": "waiting", "blockedOnThreadWait": True, "settled": False, "pinned": False, "pendingBackgroundTasks": []},
                            {"threadId": "mcp:launch:bg000001", "title": "sim-bot", "status": "running", "settled": False, "pinned": False, "pendingBackgroundTasks": [{"taskId": "bg-backtest-1"}]},
                            {"threadId": "dnd00001", "title": "Study Exam 2 Weakest Question Type", "status": "running", "settled": False, "pinned": False, "pendingBackgroundTasks": []},
                            {"threadId": "mcp:launch:done0001", "title": "DirectorySearch", "status": "completed", "settled": False, "pinned": False, "pendingBackgroundTasks": []},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            repaired = [
                {
                    "producer_thread_id": "mcp:launch:prod0001",
                    "producer_id": "mcp:launch:prod0001",
                    "producer": "mcp:launch:prod0001",
                    "consumer_thread_id": "cons0001",
                    "consumer_id": "cons0001",
                    "consumer": "cons0001",
                    "producer_write_set": ["~/mesh-exporter", "~/exports/mesh_shared"],
                    "consumer_write_set": ["~/work/3d-sandbox-game"],
                    "shared_export_dir": "~/exports/mesh_shared",
                }
            ]
            contracts_path.write_text(json.dumps(repaired), encoding="utf-8")

            wg_proc = _run_cli(
                LEDGER_SCRIPT,
                [
                    "wave-gate",
                    "--no-ram-cap",
                    "--avail-ram-gb",
                    "2.1",
                    "--avail-commit-gb",
                    "4.8",
                    "--free-disk-gb",
                    "10.8",
                    "--cpu-pct",
                    "88.0",
                    "--json",
                ],
            )
            self.assertEqual(wg_proc.returncode, 0, msg=wg_proc.stderr)
            wg_data = json.loads(wg_proc.stdout)
            self.assertEqual(wg_data.get("ram_cap_mode"), "uncapped")
            self.assertTrue(wg_data.get("admit_allowed"))
            wg_notices = " ".join(
                str(x)
                for k in ("warnings", "reasons", "remediation_hints")
                for x in (wg_data.get(k) or [])
            )
            self.assertIn("npm cache clean --force", wg_notices)

            rt_proc = _run_with_json_or_path_flag(
                "reminder-targets",
                [
                    "--threads",
                    str(threads_path),
                    "--verified-complete-ids",
                    "mcp:launch:done0001",
                    "--no-ram-cap",
                ],
                "--sibling-contracts",
                contracts_path,
                repaired,
            )
            self.assertEqual(rt_proc.returncode, 0, msg=rt_proc.stderr)
            rt_data = json.loads(rt_proc.stdout)
            self.assertEqual(rt_data.get("ram_cap_mode"), "uncapped")
            self.assertIs(rt_data["sibling_contract_validation"]["valid"], True)
            self.assertEqual(
                set(_extract_reminder_targets_map(rt_data).keys()),
                {"thr-1001", "mcp:launch:prod0001", "cons0001"},
            )

    def test_42_eval4_and_trigger_evals_uncapped_swarm_coverage(self) -> None:
        evals_data = json.loads(EVALS_JSON.read_text(encoding="utf-8"))["evals"]
        eval4 = next(item for item in evals_data if item.get("id") == 4)
        self.assertEqual(
            eval4.get("eval_name"),
            "uncapped-swarms-inside-swarms-and-reminder-targets",
        )
        self.assertEqual(len(eval4["expectations"]), 6)
        exp_blob = "\n".join(eval4["expectations"])
        for token in (
            "--no-ram-cap",
            "10.8 GB",
            "npm cache clean --force",
            "scout_synth",
            "dag_swarm",
            "W(child) subseteq W(parent)",
            "tournament",
            "emulated_antigravity",
            "~/work/3d-sandbox-game/assets",
            "reminder-targets",
            "blockedOnThreadWait",
            "pendingBackgroundTasks",
            "do_not_disturb",
            "DirectorySearch",
        ):
            self.assertIn(token, exp_blob)

        triggers = json.loads(TRIGGER_EVALS_JSON.read_text(encoding="utf-8"))
        pos_blob = "\n".join(x["query"] for x in triggers if x["should_trigger"] is True)
        neg_blob = "\n".join(x["query"] for x in triggers if x["should_trigger"] is False)
        self.assertIn(
            "remove ram cap go crazy full mega cook every thread as many agents as it wants",
            pos_blob,
        )
        self.assertIn(
            "spawn swarms inside the swarms and every 15 minutes remind everyone to mega swarm it",
            pos_blob,
        )
        self.assertIn(
            "coordinate maximum optimal swarm workflows across all threads",
            pos_blob,
        )
        self.assertIn("run_workflow", neg_blob)
        self.assertIn("tournament", neg_blob)


class TestAlwaysOnHostAndSecurityRegressions(unittest.TestCase):
    """Regression tests for always-on host profile, watchdog, and contract security fixes."""

    def test_43_snooze_expiry_course_codes_and_directional_contracts(self) -> None:
        import t3_watch_ledger as ledger

        threads = [
            {"threadId": "t-course-lab", "title": "CS 101L Lab 3", "status": "running", "settled": False},
            {"threadId": "t-lower-me", "title": "Remind me 2026 roadmap", "status": "running", "settled": False},
            {"threadId": "t-plan", "title": "Refactor API", "status": "running", "settled": False, "interactionMode": "plan"},
            {"threadId": "t-snoozed", "title": "Watch Clock", "status": "idle", "settled": False, "snoozed": False, "snoozedUntil": "9999-12-31T23:59:59.000Z"},
            {"threadId": "t-woken", "title": "Woken Task", "status": "running", "settled": False, "snoozed": True, "snoozedUntil": "2020-01-01T00:00:00.000Z"},
            {"threadId": "t-archived", "title": "Old Work", "status": "idle", "settled": False, "archived": True},
            {"threadId": "thread:subagent:no-auto", "title": "Sub", "status": "running", "settled": False, "auto_settle_disabled": True},
        ]
        with tempfile.TemporaryDirectory() as td:
            tp = Path(td) / "threads.json"
            tp.write_text(json.dumps({"threads": threads}), encoding="utf-8")
            rep = ledger.classify_ledger(tp)
            by_id = {t["threadId"]: t for t in rep["threads"]}
            self.assertEqual(by_id["t-course-lab"]["category"], "do_not_disturb")
            self.assertEqual(by_id["t-lower-me"]["category"], "active_existing")
            self.assertEqual(by_id["t-plan"]["category"], "do_not_disturb")
            self.assertTrue(by_id["t-snoozed"]["snoozed"])
            self.assertFalse(by_id["t-snoozed"]["can_settle_now"])
            self.assertFalse(by_id["t-woken"]["snoozed"])
            self.assertFalse(by_id["thread:subagent:no-auto"]["can_settle_now"])
            self.assertEqual(rep["settled_count"], 0)
            plan = ledger.build_settle_plan(tp)
            prot_ids = {t["threadId"] for t in plan["protected_never_auto_settle"]}
            self.assertIn("t-snoozed", prot_ids)
            self.assertIn("thread:subagent:no-auto", prot_ids)
            morn = ledger.render_morning_table(tp)
            self.assertEqual(morn["thread_count"], morn["metrics"]["total_unsettled_threads"])
            self.assertNotIn("t-snoozed", morn["markdown"])
            self.assertNotIn("t-archived", morn["markdown"])

        c_bad = ledger.validate_sibling_contracts([
            {"producer_id": "a", "producer_write_set": ["~/exports/a"], "shared_export_dir": "~/exports", "consumer_id": "b", "consumer_write_set": ["~/repo-b"]},
            {"producer_id": "c", "producer_write_set": ["~/repo-c"], "shared_export_dir": "~/repo-c/out", "consumer_id": "d", "consumer_write_set": ["~/exports/d"]},
        ])
        self.assertFalse(c_bad["valid"])
        reasons = {o["reason"] for o in c_bad["overlaps"]}
        self.assertIn("shared_export_dir_outside_producer_write_set", reasons)
        self.assertIn("cross_contract_write_set_overlap", reasons)

    def test_44_watchdog_sso_block_and_partial_git_fail_closed(self) -> None:
        import t3_watch_ledger as ledger

        with tempfile.TemporaryDirectory() as td:
            wd = Path(td) / "status.json"
            wd.write_text(json.dumps({"timestamp": datetime.now(timezone.utc).isoformat(), "pressure_band": "normal", "avail_ram_gb": 12.0, "free_disk_gb": 40.0, "new_spawns_allowed": False, "connector": {"sso_reauth_needed": True}}), encoding="utf-8")
            wg = ledger.evaluate_wave_gate(telemetry_path=wd, active_local_waves=0, max_local_waves=6)
            self.assertFalse(wg["admit_allowed"])
            self.assertEqual(wg["per_thread_subagent_cap"], 0)
            self.assertTrue(any("sso_reauth_needed" in r for r in wg["reasons"]))

            stale_wd = Path(td) / "stale.json"
            stale_wd.write_text(json.dumps({"timestamp": "2020-01-01T00:00:00Z", "pressure_band": "high"}), encoding="utf-8")
            t_proc = _run_cli(PREFLIGHT_SCRIPT, ["telemetry", "--studio-status", str(stale_wd), "--min-ram-gb", "0.1", "--min-commit-gb", "0.1", "--min-disk-gb", "0.1", "--json"])
            self.assertEqual(t_proc.returncode, 0, msg=t_proc.stderr)
            t_data = json.loads(t_proc.stdout)
            self.assertEqual(t_data["tier"], "tight")
            if t_data["admission_allowed"]:
                self.assertGreater(t_data["per_thread_subagent_cap"], 0)

            stale_crit = Path(td) / "stale_crit.json"
            stale_crit.write_text(json.dumps({"timestamp": "2020-01-01T00:00:00Z", "pressure_band": "critical"}), encoding="utf-8")
            tc_proc = _run_cli(PREFLIGHT_SCRIPT, ["telemetry", "--studio-status", str(stale_crit), "--min-ram-gb", "0.1", "--min-commit-gb", "0.1", "--min-disk-gb", "0.1", "--json"])
            self.assertEqual(tc_proc.returncode, 0, msg=tc_proc.stderr)
            tc_data = json.loads(tc_proc.stdout)
            self.assertEqual(tc_data["studio_status"]["effective_level"], "critical")
            self.assertEqual(tc_data["tier"], "critical")
            self.assertFalse(tc_data["admission_allowed"])
            self.assertEqual(tc_data["per_thread_subagent_cap"], 0)

            crit_wd = Path(td) / "crit_wd.json"
            crit_wd.write_text(json.dumps({"timestamp": datetime.now(timezone.utc).isoformat(), "pressure_band": "critical", "avail_ram_gb": 12.0, "avail_commit_gb": 20.0, "free_disk_gb": 40.0}), encoding="utf-8")
            wg_crit = ledger.evaluate_wave_gate(telemetry_path=crit_wd, active_local_waves=0, max_local_waves=6)
            self.assertFalse(wg_crit["admit_allowed"])
            self.assertEqual(wg_crit["per_thread_subagent_cap"], 0)

            lean_wd = Path(td) / "lean_wd.json"
            lean_wd.write_text(json.dumps({"timestamp": datetime.now(timezone.utc).isoformat(), "pressure_band": "lean", "max_subagents_per_wave": 2, "avail_ram_gb": 12.0, "avail_commit_gb": 20.0, "free_disk_gb": 40.0}), encoding="utf-8")
            wg_lean = ledger.evaluate_wave_gate(telemetry_path=lean_wd, active_local_waves=0, max_local_waves=6)
            self.assertTrue(wg_lean["admit_allowed"])
            self.assertEqual(wg_lean["per_thread_subagent_cap"], 2)

            outer = Path(td) / "outer"
            inner = outer / "inner"
            inner.mkdir(parents=True)
            _run_git(outer, ["init"])
            (inner / ".git").mkdir()
            (inner / "a.txt").write_text("hi", encoding="utf-8")
            proc = _run_cli(PREFLIGHT_SCRIPT, ["baseline-git", str(inner), "--apply", "--json"], env=_ceiling_env(Path(td)))
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse(json.loads(proc.stdout)["safety_verified"])


if __name__ == "__main__":
    unittest.main()
