"""Self-contained unit test suite for Pass 8 v3.8 cook_audit.py extensions and helper gates."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
from pathlib import Path
import socket
import struct
import subprocess
import sys
sys.dont_write_bytecode = True
import tempfile
import textwrap
import unittest
import zlib
from typing import Any

TESTS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = TESTS_DIR.parent / "scripts"
COOK_AUDIT_PATH = SCRIPTS_DIR / "cook_audit.py"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


def _make_png_bytes(width: int, height: int, pixel_fn: Any, color_type: int = 2) -> bytes:
    sig = b"\x89PNG\r\n\x1a\n"

    def _chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I4s", len(data), ctype) + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        for x in range(width):
            px = pixel_fn(x, y)
            if color_type == 0:
                raw.append(px[0] & 0xFF)
            elif color_type == 2:
                raw.extend((px[0] & 0xFF, px[1] & 0xFF, px[2] & 0xFF))
            elif color_type == 6:
                a = px[3] if len(px) > 3 else 255
                raw.extend((px[0] & 0xFF, px[1] & 0xFF, px[2] & 0xFF, a & 0xFF))
    return sig + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(bytes(raw))) + _chunk(b"IEND", b"")


def _build_glb_bytes(gltf_dict: dict[str, Any]) -> bytes:
    raw_json = json.dumps(gltf_dict).encode("utf-8")
    pad_len = (4 - (len(raw_json) % 4)) % 4
    payload = raw_json + (b" " * pad_len)
    total_len = 12 + 8 + len(payload)
    header = struct.pack("<III", 0x46546C67, 2, total_len)
    chunk_hdr = struct.pack("<II", len(payload), 0x4E4F534A)
    return header + chunk_hdr + payload


class TestV38CookExtensions(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        spec = importlib.util.spec_from_file_location("cook_audit", COOK_AUDIT_PATH)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        cls.cook = mod

    def run_cli(self, *args: str) -> tuple[int, dict[str, Any] | None, str, str]:
        out_buf = io.StringIO()
        err_buf = io.StringIO()
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            try:
                rc = self.cook.main(list(args))
            except SystemExit as exc:
                rc = exc.code if (isinstance(exc.code, int) and not isinstance(exc.code, bool)) else 1
        out = out_buf.getvalue()
        err = err_buf.getvalue()
        payload = json.loads(out) if "--json" in args and out.strip() else None
        return rc, payload, out, err

    def test_01_verify_deliverable_polyglot_standalone_and_control_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # 1. Polyglot standalone extraction across .lean, .tla, .rs, .ts, .go, .sql, .luau, .html, .css
            poly_md = root / "polyglot_bundle.md"
            poly_md.write_text(
                textwrap.dedent(
                    """
                    ```lean
                    theorem add_zero_right (n : Nat) : n + 0 = n := rfl
                    ```
                    ```tla
                    ---- MODULE Spec ----
                    Init == TRUE
                    ====
                    ```
                    ```rust
                    pub fn double(x: i32) -> i32 { x * 2 }
                    ```
                    ```ts
                    export const VERSION: number = 38;
                    ```
                    ```go
                    package main
                    func Add(a int, b int) int { return a + b }
                    ```
                    ```sql
                    CREATE TABLE metrics (id INT PRIMARY KEY);
                    ```
                    ```luau
                    local M = {}
                    return M
                    ```
                    ```html
                    <!doctype html><html><head><title>App</title></head><body><main>Ok</main></body></html>
                    ```
                    ```css
                    body { color: #0f172a; background: #f8fafc; }
                    ```
                    """
                ).strip()
                + "\n",
                encoding="utf-8",
            )
            rc, data, _, _ = self.run_cli("verify-deliverable", str(poly_md), "--json")
            self.assertEqual(rc, 0, data)
            assert data is not None and data["passed"]
            for expected_ext in (".lean", ".tla", ".rs", ".ts", ".go", ".sql", ".luau", ".html", ".css"):
                self.assertTrue(
                    any(f.endswith(expected_ext) for f in data["extracted_files"]),
                    f"Missing extracted file for {expected_ext}: {data['extracted_files']}",
                )

            # 2. --single-file-name explicit override
            lean_md = root / "single_lean.md"
            lean_md.write_text("```lean\ntheorem t1 : True := trivial\n```\n", encoding="utf-8")
            rc_s, data_s, _, _ = self.run_cli(
                "verify-deliverable",
                str(lean_md),
                "--single-file-name",
                "Proofs/Main.lean",
                "--require-file",
                "Proofs/Main.lean",
                "--json",
            )
            self.assertEqual(rc_s, 0, data_s)
            assert data_s is not None and data_s["extracted_files"] == ["Proofs/Main.lean"]

            # 3. ASCII control byte rejection (0x08 backspace / 0x07 bell)
            bad_ctrl = root / "corrupt_ctrl.md"
            bad_ctrl.write_bytes(b"### FILE: app.py\n```python\npath = 'D:\x08otdata\x07rchive'\n```\n")
            rc_c, data_c, _, _ = self.run_cli("verify-deliverable", str(bad_ctrl), "--json")
            self.assertEqual(rc_c, 1)
            assert data_c is not None and not data_c["passed"]
            self.assertTrue(any("[ASCII_CONTROL_BYTE_CORRUPTION]" in e for e in data_c["errors"]))

    def test_02_check_banner_rejects_empty_whitespace_and_zero_width(self) -> None:
        for sample in ("", "   \n\t  ", "\u200b", "\ufeff", "\ufeff\u200b\n  "):
            rc, data, _, _ = self.run_cli("check-banner", sample, "--optional-banner", "--json")
            self.assertEqual(rc, 1, f"Should reject {sample!r}")
            assert data is not None and not data["passed"]
            self.assertTrue(
                any("[EMPTY_OR_ZERO_WIDTH_MESSAGE]" in e for e in data["errors"]),
                f"Missing [EMPTY_OR_ZERO_WIDTH_MESSAGE] in {data['errors']}",
            )

        rc_ok, data_ok, _, _ = self.run_cli(
            "check-banner", "Completed verification pass with all 42 unit tests passing.", "--json"
        )
        self.assertEqual(rc_ok, 0, data_ok)

    def test_03_stop_gate_require_consecutive_clean_passes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            base_goal = {
                "id": "g-clean-passes",
                "objective": "Verify consecutive clean passes gate",
                "status": "complete",
                "constraints": ["stdlib only"],
                "criteria": [
                    {"id": "C1", "acceptance": "All tests green", "status": "proven", "evidence": ["tests/test_x.py"]}
                ],
                "next_action": "None",
                "consecutive_clean_passes": 1,
            }
            gp = root / "goal.json"
            gp.write_text(json.dumps(base_goal), encoding="utf-8")

            rc_fail, data_fail, _, _ = self.run_cli(
                "stop-gate", str(gp), "--require-consecutive-clean-passes", "2", "--json"
            )
            self.assertEqual(rc_fail, 1)
            assert data_fail is not None
            self.assertTrue(any("[INSUFFICIENT_CONSECUTIVE_CLEAN_PASSES]" in e for e in data_fail["errors"]))

            base_goal["consecutive_clean_passes"] = 2
            gp.write_text(json.dumps(base_goal), encoding="utf-8")
            rc_ok, data_ok, _, _ = self.run_cli(
                "stop-gate", str(gp), "--require-consecutive-clean-passes", "2", "--json"
            )
            self.assertEqual(rc_ok, 0, data_ok)
            assert data_ok is not None and data_ok["consecutive_clean_passes"] == 2

            # Boolean spoofing of consecutive_clean_passes must fail
            base_goal["consecutive_clean_passes"] = True
            gp.write_text(json.dumps(base_goal), encoding="utf-8")
            rc_bool, data_bool, _, _ = self.run_cli("stop-gate", str(gp), "--json")
            self.assertEqual(rc_bool, 1)
            assert data_bool is not None
            self.assertTrue(any("[INVALID_CONSECUTIVE_CLEAN_PASSES]" in e for e in data_bool["errors"]))

    def test_04_quantitative_and_tournament_subcommands(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            rdir = root / "receipts"

            # 1. verify-notebook-claims
            model_py = root / "model.py"
            model_py.write_text(
                textwrap.dedent(
                    """
                    import json
                    from pathlib import Path

                    PARAMETERS = {
                        "rate": {"baseline": 10.0, "range": [8.0, 12.0], "source": "user_prompt"},
                    }

                    def evaluate(params):
                        r = params["rate"]
                        return {"throughput": r * 2.5}

                    if __name__ == "__main__":
                        Path("metrics.json").write_text(json.dumps(evaluate({"rate": 10.0})), encoding="utf-8")
                    """
                ).strip()
                + "\n",
                encoding="utf-8",
            )
            metrics_json = root / "metrics.json"
            metrics_json.write_text(json.dumps({"throughput": 25.0}), encoding="utf-8")
            rc_nb, d_nb, _, _ = self.run_cli(
                "verify-notebook-claims",
                "--script",
                str(model_py),
                "--expected-metrics",
                str(metrics_json),
                "--receipt-dir",
                str(rdir),
                "--json",
            )
            self.assertEqual(rc_nb, 0, d_nb)
            assert d_nb is not None and d_nb["passed"] and d_nb["provenance_verified"]

            # 2. verify-probe
            bdir = root / "probe_base"
            bdir.mkdir()
            (bdir / "calc.py").write_text("def clamp(x):\n    return 0 if x < 0 else x\n", encoding="utf-8")
            (bdir / "probe.py").write_text(
                "import calc\nassert calc.clamp(-2) == 0 and calc.clamp(4) == 4\n", encoding="utf-8"
            )
            rc_vp, d_vp, _, _ = self.run_cli(
                "verify-probe",
                "--probe-cmd",
                "python probe.py",
                "--baseline-dir",
                str(bdir),
                "--auto-mutate",
                "calc.py",
                "--receipt-dir",
                str(rdir),
                "--json",
            )
            self.assertEqual(rc_vp, 0, d_vp)
            assert d_vp is not None and d_vp["passed"] and d_vp["mutants_killed"] >= 1

            # 3. check-benchmark
            bench_json = root / "bench.json"
            bench_json.write_text(
                json.dumps(
                    {
                        "limiter": "cpu_bound_hash_loop",
                        "theoretical_ceiling": 4.0,
                        "interleaved": True,
                        "baseline_trials": [100.0, 101.0, 99.5, 100.5, 100.2],
                        "candidate_trials": [40.0, 40.5, 39.8, 40.2, 40.1],
                        "baseline_errors": 0,
                        "candidate_errors": 0,
                        "baseline_digest": "sha256:aabbcc",
                        "candidate_digest": "sha256:aabbcc",
                        "baseline_work_units": 1000,
                        "candidate_work_units": 1000,
                    }
                ),
                encoding="utf-8",
            )
            rc_cb, d_cb, _, _ = self.run_cli(
                "check-benchmark", str(bench_json), "--receipt-dir", str(rdir), "--json"
            )
            self.assertEqual(rc_cb, 0, d_cb)
            assert d_cb is not None and d_cb["passed"] and d_cb["verdict"] == "faster"

            # 4. diff-discriminate & 5. tournament-fuse
            c1 = root / "cand1"
            c2 = root / "cand2"
            c1.mkdir()
            c2.mkdir()
            (c1 / "mod.py").write_text(
                "def f(x: int) -> int:\n    return x + 1\n\ndef g(x: int) -> int:\n    return 0\n",
                encoding="utf-8",
            )
            (c2 / "mod.py").write_text(
                "def f(x: int) -> int:\n    return x + 1\n\ndef g(x: int) -> int:\n    return x * 2\n",
                encoding="utf-8",
            )
            (c1 / "test_mod.py").write_text(
                "import unittest\nimport mod\nclass T(unittest.TestCase):\n"
                "  def test_f(self): self.assertEqual(mod.f(2), 3)\n"
                "  def test_g(self): self.assertEqual(mod.g(3), 6)\n",
                encoding="utf-8",
            )
            (c2 / "test_mod.py").write_text((c1 / "test_mod.py").read_text(encoding="utf-8"), encoding="utf-8")
            rc_dd, d_dd, _, _ = self.run_cli(
                "diff-discriminate",
                "--candidates",
                str(c1),
                str(c2),
                "--target-module",
                "mod.py",
                "--max-trials",
                "12",
                "--receipt-dir",
                str(rdir),
                "--json",
            )
            self.assertEqual(rc_dd, 0, d_dd)
            assert d_dd is not None and d_dd["passed"] and d_dd["divergent_witness_count"] >= 1

            rc_tf, d_tf, _, _ = self.run_cli(
                "tournament-fuse",
                "--primary",
                str(c1),
                "--inspirations",
                str(c2),
                "--target",
                "mod.py",
                "--test-cmd",
                "python -m unittest test_mod.py",
                "--ablate-hunks",
                "--receipt-dir",
                str(rdir),
                "--json",
            )
            self.assertEqual(rc_tf, 0, d_tf)
            assert d_tf is not None and d_tf["passed"]

            # 6. recite-state & 7. log-decision
            gp = root / "goal.json"
            gp.write_text(
                json.dumps(
                    {
                        "id": "g-recite",
                        "status": "active",
                        "objective": "Verify recitation and decision logging",
                        "criteria": [{"id": "C1", "status": "in_progress", "acceptance": "Pass tests"}],
                        "next_action": "Run final gate",
                    }
                ),
                encoding="utf-8",
            )
            rc_rs, d_rs, _, _ = self.run_cli(
                "recite-state", str(gp), "--max-tokens", "80", "--receipt-dir", str(rdir), "--json"
            )
            self.assertEqual(rc_rs, 0, d_rs)
            assert d_rs is not None and d_rs["passed"] and d_rs["token_count"] <= 80

            rc_ld, d_ld, _, _ = self.run_cli(
                "log-decision",
                str(root),
                "--phase",
                "L2.5",
                "--decision",
                "Fuse g(x) hunk",
                "--rationale",
                "Restores test_g without regression",
                "--evidence-path",
                "mod.py",
                "--outcome",
                "kept",
                "--receipt-dir",
                str(rdir),
                "--json",
            )
            self.assertEqual(rc_ld, 0, d_ld)
            assert d_ld is not None and d_ld["passed"] and d_ld["row_index"] == 1

    def test_05_domain_and_surface_verifiers(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            rdir = root / "receipts"

            # 1. check-visual-dom
            ui_html = root / "index.html"
            ui_html.write_text(
                "<!doctype html><html><head><style>body { color: #0f172a; background: #f8fafc; }</style></head>"
                "<body><button type='button' id='go'>Run</button></body></html>\n",
                encoding="utf-8",
            )
            rc_vd, d_vd, _, _ = self.run_cli(
                "check-visual-dom", str(ui_html), "--receipt-dir", str(rdir), "--json"
            )
            self.assertEqual(rc_vd, 0, d_vd)
            assert d_vd is not None and d_vd["passed"]

            # 2. check-formal-proof
            lean_f = root / "Spec.lean"
            lean_f.write_text("theorem ok_thm (n : Nat) : n = n := rfl\n", encoding="utf-8")
            rc_fp, d_fp, _, _ = self.run_cli(
                "check-formal-proof", str(lean_f), "--receipt-dir", str(rdir), "--json"
            )
            self.assertEqual(rc_fp, 0, d_fp)
            assert d_fp is not None and d_fp["passed"]

            # 3. check-ml-quant
            ml_py = root / "pipeline.py"
            ml_py.write_text(
                "def run_split(train_df, test_df, scaler):\n"
                "    scaler.fit(train_df)\n"
                "    return scaler.transform(train_df), scaler.transform(test_df)\n",
                encoding="utf-8",
            )
            rc_ml, d_ml, _, _ = self.run_cli(
                "check-ml-quant", str(ml_py), "--receipt-dir", str(rdir), "--json"
            )
            self.assertEqual(rc_ml, 0, d_ml)
            assert d_ml is not None and d_ml["passed"]

            # 4. check-spatial-3d
            scene_json = root / "scene.json"
            scene_json.write_text(
                json.dumps(
                    {
                        "parts": [
                            {"name": "Floor", "position": [0, 0, 0], "size": [20, 1, 20], "anchored": True, "transparency": 0.0},
                            {"name": "Pillar", "position": [0, 5.5, 0], "size": [2, 10, 2], "anchored": True, "transparency": 0.0},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            rc_3d, d_3d, _, _ = self.run_cli(
                "check-spatial-3d", str(scene_json), "--receipt-dir", str(rdir), "--json"
            )
            self.assertEqual(rc_3d, 0, d_3d)
            assert d_3d is not None and d_3d["passed"]

            # 5. check-keybindings
            kb_root = root / "game_proj"
            (kb_root / "assets").mkdir(parents=True)
            (kb_root / "src").mkdir(parents=True)
            glb_dict = {
                "asset": {"version": "2.0"},
                "textures": [{"source": 0}, {"source": 1}, {"source": 2}],
                "materials": [
                    {
                        "name": "HullPBR",
                        "pbrMetallicRoughness": {
                            "baseColorTexture": {"index": 0},
                            "metallicRoughnessTexture": {"index": 1},
                        },
                        "normalTexture": {"index": 2},
                    }
                ],
                "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "material": 0}]}],
            }
            (kb_root / "assets" / "hull.glb").write_bytes(_build_glb_bytes(glb_dict))
            (kb_root / "src" / "main.ts").write_text(
                "export const MESH = 'assets/hull.glb';\n"
                "window.addEventListener('keydown', (e) => { if (e.key === 'e') { useItem(); } });\n",
                encoding="utf-8",
            )
            rc_kb, d_kb, _, _ = self.run_cli(
                "check-keybindings",
                str(kb_root),
                "--asset-dir",
                "assets",
                "--src-dir",
                "src",
                "--receipt-dir",
                str(rdir),
                "--json",
            )
            self.assertEqual(rc_kb, 0, d_kb)
            assert d_kb is not None and d_kb["passed"]

            # 6. check-uv-pdf
            tex_path = root / "albedo.png"
            tex_path.write_bytes(
                _make_png_bytes(64, 64, lambda x, y: ((x * 7) % 256, (y * 13) % 256, ((x + y) * 5) % 256))
            )
            page_path = root / "page.png"
            page_path.write_bytes(
                _make_png_bytes(80, 80, lambda x, y: (20, 20, 20) if (20 <= x <= 60 and 20 <= y <= 60) else (255, 255, 255))
            )
            rc_uv, d_uv, _, _ = self.run_cli(
                "check-uv-pdf",
                "--texture",
                str(tex_path),
                "--page-png",
                str(page_path),
                "--receipt-dir",
                str(rdir),
                "--json",
            )
            self.assertEqual(rc_uv, 0, d_uv)
            assert d_uv is not None and d_uv["passed"]

    def test_06_ops_host_and_payload_hygiene_subcommands(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            rdir = root / "receipts"

            # 1. host-preflight (min_disk_gb=12.0 default + worktree-vs-shared guidance)
            rc_hp_low, d_hp_low, _, _ = self.run_cli(
                "host-preflight",
                str(root),
                "--free-disk-gb-override",
                "8.5",
                "--repo-license",
                "Apache-2.0",
                "--json",
            )
            self.assertEqual(rc_hp_low, 1)
            assert d_hp_low is not None and not d_hp_low["passed"]
            self.assertEqual(d_hp_low["min_disk_gb"], 12.0)
            self.assertEqual(d_hp_low["recommended_isolation"], "shared")
            self.assertTrue(any("[LOW_DISK_SPACE]" in e and "shared" in e for e in d_hp_low["errors"]))

            rc_hp_ok, d_hp_ok, _, _ = self.run_cli(
                "host-preflight",
                str(root),
                "--free-disk-gb-override",
                "24.0",
                "--repo-license",
                "Apache-2.0",
                "--receipt-dir",
                str(rdir),
                "--json",
            )
            self.assertEqual(rc_hp_ok, 0, d_hp_ok)
            assert d_hp_ok is not None and d_hp_ok["passed"]
            self.assertEqual(d_hp_ok["recommended_isolation"], "worktree")

            # 2. preflight-port
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", 0))
                free_port = s.getsockname()[1]
            rc_pp, d_pp, _, _ = self.run_cli(
                "preflight-port", str(free_port), "--receipt-dir", str(rdir), "--json"
            )
            self.assertEqual(rc_pp, 0, d_pp)
            assert d_pp is not None and d_pp["passed"] and d_pp["selected_port"] == free_port

            # 3. reconcile-ops
            g_ops = root / "goal_ops.json"
            g_ops.write_text(
                json.dumps({"id": "g1", "revision": 2, "status": "active", "active_operations": ["op-1"]}),
                encoding="utf-8",
            )
            threads_json = root / "threads.json"
            threads_json.write_text(
                json.dumps([{"id": "op-1", "status": "completed", "lastMessage": "Completed all 15 tests cleanly."}]),
                encoding="utf-8",
            )
            rc_ro, d_ro, _, _ = self.run_cli(
                "reconcile-ops",
                str(g_ops),
                "--live-threads",
                str(threads_json),
                "--fix-in-place",
                "--receipt-dir",
                str(rdir),
                "--json",
            )
            self.assertEqual(rc_ro, 1)
            assert d_ro is not None and d_ro["fixed_in_place"]

            # 4. check-encoding
            clean_txt = root / "clean.py"
            clean_txt.write_text("x = 42\n", encoding="utf-8")
            rc_ce, d_ce, _, _ = self.run_cli(
                "check-encoding", str(clean_txt), "--receipt-dir", str(rdir), "--json"
            )
            self.assertEqual(rc_ce, 0, d_ce)
            assert d_ce is not None and d_ce["passed"]

            # 5. check-payload
            good_call = json.dumps(
                {"name": "write_file", "args": {"Path": "src/mod.py", "Overwrite": True, "Content": "x = 1\n"}}
            )
            rc_cp, d_cp, _, _ = self.run_cli(
                "check-payload", good_call, "--receipt-dir", str(rdir), "--json"
            )
            self.assertEqual(rc_cp, 0, d_cp)
            assert d_cp is not None and d_cp["passed"]

            # 6. check-patch-id
            diff_a = (
                "diff --git a/pkg/mod.py b/pkg/mod.py\n"
                "index 1111111..2222222 100644\n"
                "--- a/pkg/mod.py\n"
                "+++ b/pkg/mod.py\n"
                "@@ -1,3 +1,3 @@\n"
                " def compute():\n"
                "-    return 41\n"
                "+    return 42\n"
            )
            diff_b = (
                "Commit: abcdef123456\n"
                "diff --git a/pkg/mod.py b/pkg/mod.py\n"
                "index 9999999..8888888 100644\n"
                "--- a/pkg/mod.py\n"
                "+++ b/pkg/mod.py\n"
                "@@ -25,3 +25,3 @@ def wrapper():\n"
                " def compute():\n"
                "-    return 41\n"
                "+    return 42\n"
            )
            rc_pi, d_pi, _, _ = self.run_cli(
                "check-patch-id", diff_a, diff_b, "--receipt-dir", str(rdir), "--json"
            )
            self.assertEqual(rc_pi, 0, d_pi)
            assert d_pi is not None and d_pi["passed"] and d_pi["match"]

            # 7. check-anchors
            repo = root / "anchor_repo"
            (repo / "src").mkdir(parents=True)
            (repo / "src" / "core.py").write_text(
                "def verify_epoch(epoch: int) -> bool:\n    return epoch >= 0\n", encoding="utf-8"
            )
            subprocess.run(["git", "init"], cwd=repo, capture_output=True, check=False)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, capture_output=True, check=False)
            subprocess.run(["git", "config", "user.name", "Test User"], cwd=repo, capture_output=True, check=False)
            subprocess.run(["git", "add", "."], cwd=repo, capture_output=True, check=False)
            subprocess.run(["git", "commit", "-m", "init"], cwd=repo, capture_output=True, check=False)
            sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=False).stdout.strip()
            spec_f = repo / "Spec.tla"
            spec_f.write_text(
                f"\\* Source read at {sha[:12]}\n\\* Anchor: `src/core.py:verify_epoch#L1-L2`\n", encoding="utf-8"
            )
            rc_ca, d_ca, _, _ = self.run_cli(
                "check-anchors", str(spec_f), str(repo), "--check-git-head", "--receipt-dir", str(rdir), "--json"
            )
            self.assertEqual(rc_ca, 0, d_ca)
            assert d_ca is not None and d_ca["passed"]

            # 8. check-marker-comments
            before_py = "# Source read at abcdef012345\n# ponytail: keep simple\nx = 1\n"
            after_py = "# Source read at abcdef012345\n# ponytail: keep simple\nx = 2\n"
            rc_mc, d_mc, _, _ = self.run_cli(
                "check-marker-comments", before_py, after_py, "--receipt-dir", str(rdir), "--json"
            )
            self.assertEqual(rc_mc, 0, d_mc)
            assert d_mc is not None and d_mc["passed"]

            rc_mc_bad, d_mc_bad, _, _ = self.run_cli(
                "check-marker-comments", before_py, "x = 2\n", "--json"
            )
            self.assertEqual(rc_mc_bad, 1)
            assert d_mc_bad is not None and not d_mc_bad["passed"]


if __name__ == "__main__":
    unittest.main()
