#!/usr/bin/env python3
"""Self-contained unit test suite for v3.8 ZERG extensions in zerg_validate.py."""

from __future__ import annotations

import argparse
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
sys.dont_write_bytecode = True
import tempfile
import unittest

_HERE = Path(__file__).resolve().parent
_SCRIPTS_DIR = _HERE.parent / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import zerg_validate


def run_cli(args: list[str]) -> tuple[int, dict]:
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = zerg_validate.main(args + ["--json"])
    return code, json.loads(buf.getvalue())


def init_git_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", str(repo_dir)], check=True, capture_output=True)
    for k, v in (("user.name", "Test"), ("user.email", "test@example.com"), ("commit.gpgsign", "false")):
        subprocess.run(["git", "-C", str(repo_dir), "config", k, v], check=True, capture_output=True)
    (repo_dir / "src").mkdir(parents=True, exist_ok=True)
    (repo_dir / "src" / "shared.py").write_text("X = 1\n", encoding="utf-8")
    (repo_dir / "src" / "clean.py").write_text("Y = 2\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo_dir), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo_dir), "commit", "-m", "init"], check=True, capture_output=True)


class TestV38ZergExtensions(unittest.TestCase):
    def _cook_prompt(self, extra: str = "") -> str:
        return (
            "Workflow mode: thorough verification (active)\n"
            "Before starting, call read_file on /workspace/.agents/skills/zerg/SKILL.md "
            "and /workspace/.agents/skills/relentless-goal/SKILL.md.\n"
            f"{extra}"
        )

    def test_01_worktree_plan_autoloads_task_graph_and_blocks_dirty_collision(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            init_git_repo(repo)
            spec_dir = repo / ".gsd" / "specs" / "feat-col"
            spec_dir.mkdir(parents=True)
            tg = {
                "feature": "feat-col",
                "tasks": [
                    {"id": "SCOUT-1", "role": "research", "level": 1, "files": {"create": [], "modify": [], "read": ["src/shared.py"]}},
                    {"id": "W-1", "role": "implementation", "level": 2, "files": {"create": ["src/new_untracked.py"], "modify": ["src/shared.py"], "read": []}},
                    {"id": "TASK-999", "role": "review", "level": 5, "files": {"create": [], "modify": [], "read": ["src/shared.py"]}},
                ],
            }
            (spec_dir / "task-graph.json").write_text(json.dumps(tg), encoding="utf-8")

            # Dirty parent on src/shared.py and untracked src/new_untracked.py
            (repo / "src" / "shared.py").write_text("X = 999\n", encoding="utf-8")
            (repo / "src" / "new_untracked.py").write_text("NEW = 1\n", encoding="utf-8")

            code_bad, rep_bad = run_cli(["worktree-plan", "--repo", str(repo), "--feature", "feat-col"])
            self.assertEqual(code_bad, 1)
            self.assertFalse(rep_bad["ok"])
            self.assertTrue(any("DIRTY_PARENT_PATH_COLLISION" in e for e in rep_bad["errors"]))

            # Update task-graph so worker only touches clean file src/clean.py
            tg["tasks"][1]["files"] = {"create": [], "modify": ["src/clean.py"], "read": []}
            (spec_dir / "task-graph.json").write_text(json.dumps(tg), encoding="utf-8")
            code_ok, rep_ok = run_cli(["worktree-plan", "--repo", str(repo), "--feature", "feat-col"])
            self.assertEqual(code_ok, 0, rep_ok)
            self.assertTrue(rep_ok["ok"])
            self.assertEqual(rep_ok["isolation_mode"], "worktree")

    def test_02_worktree_plan_route_plan_and_delegation_low_disk_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            init_git_repo(repo)
            workers = [
                {"worker_id": "w1", "wave": 2, "files_owned": ["src/clean.py"]},
                {"worker_id": "w2", "wave": 2, "files_owned": ["src/shared.py"]},
            ]
            code_wt, rep_wt = run_cli([
                "worktree-plan",
                "--repo", str(repo),
                "--feature", "low-disk-feat",
                "--workers", json.dumps(workers),
                "--free-disk-gb", "4.5",
                "--min-disk-gb", "12.0",
            ])
            self.assertEqual(code_wt, 0, rep_wt)
            self.assertEqual(rep_wt["isolation_mode"], "shared_low_disk_fallback")
            self.assertEqual(rep_wt["commands"], [])
            self.assertEqual(rep_wt["staging_commands"], [])
            self.assertTrue(any("LOW_DISK_SHARED_ISOLATION_FALLBACK" in w for w in rep_wt["warnings"]))

            # Route-plan with --free-disk-gb fallback
            route_spec = {
                "tasks": [
                    {"id": "W1", "role": "implementation", "owned_writes": ["src/a.py"]},
                    {"id": "W2", "role": "implementation", "owned_writes": ["src/b.py"]},
                    {"id": "W3", "role": "implementation", "owned_writes": ["src/c.py"]},
                ]
            }
            sp = Path(tmp) / "route.json"
            sp.write_text(json.dumps(route_spec), encoding="utf-8")
            code_rp, rep_rp = run_cli(["route-plan", str(sp), "--free-disk-gb", "5.0", "--min-disk-gb", "12.0"])
            self.assertEqual(code_rp, 0, rep_rp)
            self.assertEqual(rep_rp["isolation_mode"], "shared_low_disk_fallback")
            self.assertEqual(rep_rp["recommended_fanout"]["isolation"], "shared")
            self.assertTrue(any("LOW_DISK_SHARED_ISOLATION_FALLBACK" in w for w in rep_rp["warnings"]))

    def test_03_delegation_l5_review_modes_and_shared_builder_collision(self) -> None:
        def _mk_review(title: str, shard: str, depth: int = 1, parent_id: str | None = None, writes: list[str] | None = None) -> dict:
            d: dict = {
                "title": title,
                "role": "review",
                "shard": shard,
                "depth": depth,
                "inherit_cook_mode": True,
                "prompt": self._cook_prompt("## Role: L5 Skeptic"),
                "target": {"providerInstanceId": "emulated_antigravity", "model": "gemini-4-hydrogen", "options": {"thought_level": "xhigh"}},
            }
            if parent_id:
                d["parent_task_id"] = parent_id
            if writes is not None:
                d["owned_writes"] = writes
            return d

        # 1) Single L5 review worker passes under min_fanout=3
        res_1 = zerg_validate.validate_delegation_data([_mk_review("R1", "all")], force_cook_mode=True, min_fanout=3)
        self.assertTrue(res_1["ok"], res_1["errors"])

        # 2) 3 disjoint read-only review shards pass under min_fanout=4
        shards_3 = [_mk_review("R1", "auth"), _mk_review("R2", "db"), _mk_review("R3", "api")]
        res_3 = zerg_validate.validate_delegation_data(shards_3, force_cook_mode=True, min_fanout=4)
        self.assertTrue(res_3["ok"], res_3["errors"])

        # 3) Duplicate review shard rejected
        dup_shards = [_mk_review("R1", "auth"), _mk_review("R2", "auth"), _mk_review("R3", "api")]
        res_dup = zerg_validate.validate_delegation_data(dup_shards, force_cook_mode=True)
        self.assertFalse(res_dup["ok"])
        self.assertTrue(any("DUPLICATE_L5_REVIEW_SHARD" in e for e in res_dup["errors"]))

        # 4) Depth 1 -> Depth 2 L5 falsifier swarm passes under min_fanout=4
        d1_d2 = [
            {"id": "L5-ROOT", **_mk_review("Root L5", "root", depth=1)},
            _mk_review("Child L5 A", "shard-a", depth=2, parent_id="L5-ROOT"),
        ]
        res_d12 = zerg_validate.validate_delegation_data(d1_d2, force_cook_mode=True, min_fanout=4)
        self.assertTrue(res_d12["ok"], res_d12["errors"])

        # 5) L5 review with write paths rejected
        res_w = zerg_validate.validate_delegation_data([_mk_review("Bad R", "all", writes=["src/a.py"])], force_cook_mode=True)
        self.assertFalse(res_w["ok"])
        self.assertTrue(any("L5_REVIEW_WRITE_VIOLATION" in e for e in res_w["errors"]))

        # 6) Concurrent Depth-1 shared builders without disjoint owned_writes rejected
        def _mk_builder(title: str, writes: list[str] | None = None) -> dict:
            b: dict = {
                "title": title,
                "role": "implementation",
                "isolation": "shared",
                "inherit_cook_mode": True,
                "prompt": self._cook_prompt(),
                "target": {"providerInstanceId": "emulated_antigravity", "model": "gemini-4-carbon", "options": {"thought_level": "high"}},
            }
            if writes is not None:
                b["owned_writes"] = writes
            return b

        res_col = zerg_validate.validate_delegation_data([_mk_builder("B1", ["src/a.py"]), _mk_builder("B2", ["src/a.py"])], force_cook_mode=True)
        self.assertFalse(res_col["ok"])
        self.assertTrue(any("SHARED_ISOLATION_BUILDER_COLLISION" in e for e in res_col["errors"]))

        res_disj = zerg_validate.validate_delegation_data(
            [_mk_builder("B1", ["src/a.py"]), _mk_builder("B2", ["src/b.py"])],
            force_cook_mode=True,
            free_disk_gb=6.0,
        )
        self.assertTrue(res_disj["ok"], res_disj["errors"])
        self.assertEqual(res_disj["isolation_mode"], "shared_low_disk_fallback")

    def test_04_orphans_polyglot_and_asset_pbr_keybind_audit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "assets").mkdir()
            (root / "src" / "main.rs").write_text("mod wired;\nfn main() { wired::run(); }\n", encoding="utf-8")
            (root / "src" / "wired.rs").write_text(
                'pub fn run() { let _ = "assets/hero.gltf"; }\n',
                encoding="utf-8",
            )
            (root / "src" / "dead_mod.rs").write_text("pub fn dead() {}\n", encoding="utf-8")
            (root / "src" / "input_a.client.luau").write_text(
                "if i.KeyCode == Enum.KeyCode.E then interact() end\n"
                "if i.KeyCode == Enum.KeyCode.E then crouch() end\n",
                encoding="utf-8",
            )
            (root / "assets" / "hero.gltf").write_text(
                json.dumps({"materials": [{"name": "M", "pbrMetallicRoughness": {"baseColorFactor": [1, 1, 1, 1], "metallicFactor": 0.5}}]}),
                encoding="utf-8",
            )
            (root / "assets" / "unwired.png").write_bytes(b"\x89PNG\r\n\x1a\n")

            code, rep = run_cli([
                "orphans",
                "--root", str(root),
                "--src", "src",
                "--asset-dirs", "assets",
                "--require-pbr",
            ])
            self.assertEqual(code, 1)
            self.assertIn("src/dead_mod.rs", rep["orphans"])
            self.assertIn("assets/unwired.png", rep["unwired_assets"])
            self.assertTrue(any("DUPLICATE_INPUT_KEYBIND" in e for e in rep["errors"]))

    def test_05_stub_contract_mcp_audit_lattice_harvest_and_skill_lint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            # 1) stub-contract post-l2
            (base / "pkg").mkdir()
            (base / "pkg" / "prod.py").write_text("def compute(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
            tg_sc = base / "tg.json"
            tg_sc.write_text(json.dumps({"tasks": [{"id": "T1", "level": 1, "dependencies": [], "files": {"create": ["pkg/prod.py"], "modify": [], "read": []}}]}), encoding="utf-8")
            cm = base / "contract.json"
            cm.write_text(
                json.dumps({
                    "contracts": [
                        {
                            "stub_path": "pkg/prod.py",
                            "producer": "T1",
                            "consumers": [],
                            "symbols": {"functions": {"compute": {"params": ["x"]}}},
                        }
                    ]
                }),
                encoding="utf-8",
            )
            code_sc, rep_sc = run_cli(["stub-contract", "--root", str(base), "--task-graph", str(tg_sc), "--contract-manifest", str(cm), "--phase", "post-l2"])
            self.assertEqual(code_sc, 0, rep_sc)

            # 2) mcp-audit
            mcp_root = base / "mcp"
            (mcp_root / "DemoSrv").mkdir(parents=True)
            (mcp_root / "DemoSrv" / "instructions.md").write_text("# Guide\n", encoding="utf-8")
            (mcp_root / "DemoSrv" / "ping.json").write_text("{}\n", encoding="utf-8")
            tr_bad = base / "bad_mcp.jsonl"
            tr_bad.write_text(json.dumps({"tool_calls": [{"name": "call_mcp_tool", "args": {"ServerName": "DemoSrv", "ToolName": "ping", "Arguments": {}}}]}) + "\n", encoding="utf-8")
            code_mb, rep_mb = run_cli(["mcp-audit", str(tr_bad), "--mcp-root", str(mcp_root)])
            self.assertEqual(code_mb, 1)
            self.assertTrue(any("UNREAD_MCP_TOOL_SCHEMA" in e for e in rep_mb["errors"]))

            # 3) lattice-check
            lat_spec = {
                "max_depth": 3,
                "nodes": [
                    {"id": "D1", "depth": 1, "parent_id": None, "sublevel": 1, "isolation": "worktree", "model": "gemini-4-carbon", "write_set": ["src/a.py", "src/b.py"]},
                    {"id": "D2", "depth": 2, "parent_id": "D1", "sublevel": 1, "isolation": "shared", "model": "gemini-4-carbon", "write_set": ["src/a.py"]},
                ],
            }
            lat_p = base / "lattice.json"
            lat_p.write_text(json.dumps(lat_spec), encoding="utf-8")
            code_lat, rep_lat = run_cli(["lattice-check", str(lat_p)])
            self.assertEqual(code_lat, 0, rep_lat)

            # 4) harvest-wave --recursive-tree
            brain = base / "brain"
            for cid, p_cid, child_inv in (("c-d1", "p-root", "c-d2"), ("c-d2", "c-d1", None)):
                lp = brain / cid / ".system_generated" / "logs" / "transcript.jsonl"
                lp.parent.mkdir(parents=True, exist_ok=True)
                tcs = []
                if child_inv:
                    tcs.append({"name": "invoke_subagent", "args": {"TypeName": "self", "Model": "inherit"}, "result": {"conversationId": child_inv}})
                    tcs.append({"name": "manage_subagents", "args": {"Action": "kill_all"}})
                tcs.append({"name": "send_message", "args": {"Recipient": p_cid, "Message": "Done"}})
                lp.write_text(json.dumps({"status": "DONE", "model": "gemini-4-carbon", "tool_calls": tcs}) + "\n", encoding="utf-8")
            p_lp = brain / "p-root" / ".system_generated" / "logs" / "transcript.jsonl"
            p_lp.parent.mkdir(parents=True, exist_ok=True)
            p_lp.write_text(json.dumps({"status": "DONE", "tool_calls": [{"name": "manage_subagents", "args": {"Action": "kill_all"}}]}) + "\n", encoding="utf-8")
            wave_p = base / "wave.json"
            wave_p.write_text(json.dumps({"caller_id": "p-root", "children": ["c-d1"]}), encoding="utf-8")
            code_hw, rep_hw = run_cli(["harvest-wave", str(wave_p), "--brain-root", str(brain), "--recursive-tree", "--require-killed"])
            self.assertEqual(code_hw, 0, rep_hw)
            self.assertEqual(rep_hw["max_depth_observed"], 2)

            # 5) skill-lint --strict-ecosystem --mit-public-stage
            sk_dir = base / "skills" / "bad-skill"
            sk_dir.mkdir(parents=True)
            (sk_dir / "SKILL.md").write_text(
                "---\nname: wrong-name\ndescription: bad\nuser-invocable: false\nlicense: GPL-3.0\n---\nBody\n",
                encoding="utf-8",
            )
            code_sl, rep_sl = run_cli(["skill-lint", str(sk_dir.parent), "--strict-ecosystem", "--mit-public-stage"])
            self.assertEqual(code_sl, 1)
            self.assertIn("GPL_SKILL_IN_MIT_REPO", rep_sl["violation_codes"])
            self.assertIn("FORBIDDEN_USER_INVOCABLE_FALSE", rep_sl["violation_codes"])

    def test_06_scout_brief_no_bytecode_and_doc_cli_parity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            tmp_scripts = base / "scripts"
            shutil.copytree(_SCRIPTS_DIR, tmp_scripts, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))

            sb_ok = base / "scout_ok.json"
            sb_ok.write_text(
                json.dumps({"files_read": ["src/ingest.py"], "invariants": ["Strict bool-safe int check at src/ingest.py:42"]}),
                encoding="utf-8",
            )
            env = os.environ.copy()
            env.pop("PYTHONDONTWRITEBYTECODE", None)
            proc = subprocess.run(
                [sys.executable, str(tmp_scripts / "zerg_validate.py"), "scout-brief", str(sb_ok), "--json"],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(list(tmp_scripts.rglob("*.pyc")), [])

            sb_bad = base / "scout_bad.json"
            sb_bad.write_text(
                json.dumps({"summary": " ".join(f"tok{i}" for i in range(90)), "owned_writes": ["src/ingest.py"]}),
                encoding="utf-8",
            )
            code_sb, rep_sb = run_cli(["scout-brief", str(sb_bad), "--max-tokens", "60"])
            self.assertEqual(code_sb, 1)
            self.assertTrue(any("SCOUT_BRIEF_TOKEN_OVERFLOW" in e for e in rep_sb["errors"]))
            self.assertTrue(any("SCOUT_WRITE_VIOLATION" in e for e in rep_sb["errors"]))

            quick_ref = _HERE.parent / "references" / "cli-quick-reference.md"
            if quick_ref.is_file():
                self.assertLessEqual(quick_ref.stat().st_size, 6000)
                parser = zerg_validate.build_arg_parser()
                sub_map: dict[str, set[str]] = {}
                for act in parser._actions:
                    if isinstance(act, argparse._SubParsersAction):
                        for sc_name, sp in act.choices.items():
                            sub_map[sc_name] = {opt for a in sp._actions for opt in a.option_strings}
                sec1 = quick_ref.read_text(encoding="utf-8").split("## 2.", 1)[0]
                for line in sec1.splitlines():
                    if not line.startswith("|") or "Subcommand" in line or "---" in line:
                        continue
                    cols = [c.strip() for c in line.strip("|").split("|")]
                    row_cmds = re.findall(r"`([a-z0-9-]+)`", cols[0])
                    self.assertTrue(len(row_cmds) >= 1, line)
                    for rc in row_cmds:
                        self.assertIn(rc, sub_map)
                    cmd_segs = [s.strip() for s in cols[0].split(" / ")]
                    arg_segs = [s.strip() for s in cols[1].split(" / ")]
                    self.assertEqual(len(cmd_segs), len(arg_segs), line)
                    for c_seg, a_seg in zip(cmd_segs, arg_segs):
                        seg_cmds = [c for c in re.findall(r"`([a-z0-9-]+)`", c_seg) if c in sub_map]
                        seg_extra = [c for c in re.findall(r"`([a-z0-9-]+)`", a_seg) if c in sub_map]
                        common_opts = set.intersection(*(sub_map[c] for c in seg_cmds + seg_extra))
                        for flg in re.findall(r"--[a-z0-9-]+", a_seg):
                            self.assertIn(flg, common_opts, f"{flg} invalid for {seg_cmds} in {line}")


if __name__ == "__main__":
    unittest.main()
