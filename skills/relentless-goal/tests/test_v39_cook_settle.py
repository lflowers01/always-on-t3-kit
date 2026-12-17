#!/usr/bin/env python3
"""Self-contained v3.9 unit tests for cook_audit settle gates, Edits key order, and host-preflight."""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import argparse
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import time
import unittest
from typing import Any

TESTS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = TESTS_DIR.parent / "scripts"
COOK_AUDIT_PATH = SCRIPTS_DIR / "cook_audit.py"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


class TestV39CookSettleAndHygiene(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        spec = importlib.util.spec_from_file_location("cook_audit_v39", COOK_AUDIT_PATH)
        if spec is None or spec.loader is None:
            raise RuntimeError("Unable to load cook_audit.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        cls.cook = mod

    def run_cli(self, *args: str) -> tuple[int, dict[str, Any]]:
        out_buf = io.StringIO()
        err_buf = io.StringIO()
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            rc = self.cook.main([*args, "--json"])
        return rc, json.loads(out_buf.getvalue())

    def test_01_cook_check_settle_and_audit_settled_receipts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "statev2.sqlite"
            rdir = root / "receipts"
            con = sqlite3.connect(str(db))
            con.executescript(
                """
                CREATE TABLE orchestration_v2_projection_threads (
                    thread_id TEXT, title TEXT, active_provider_thread_id TEXT, deleted_at TEXT, payload_json TEXT
                );
                CREATE TABLE orchestration_v2_projection_subagents (
                    subagent_id TEXT, thread_id TEXT, child_thread_id TEXT, provider_thread_id TEXT,
                    status TEXT, started_at TEXT, completed_at TEXT
                );
                """
            )
            con.execute(
                "INSERT INTO orchestration_v2_projection_subagents VALUES (?, ?, ?, NULL, 'idle', '2026-12-15T08:00:00Z', '2026-12-15T08:05:00Z')",
                ("sub-1", "t-parent", "thread:subagent:ok1"),
            )
            con.commit()
            con.close()

            rc_ok, rep_ok = self.run_cli(
                "check-settle", "thread:subagent:ok1", "--state-db", str(db), "--no-connector", "--quiescence-s", "0", "--receipt-dir", str(rdir)
            )
            self.assertEqual(rc_ok, 0, rep_ok)
            self.assertTrue((rdir / ".gate_receipts.json").is_file())

            rc_as, rep_as = self.run_cli(
                "audit-settled", "--state-db", str(db), "--no-connector", "--receipt-dir", str(rdir)
            )
            self.assertEqual(rc_as, 0, rep_as)

    def test_02_check_payload_edits_target_first_and_split_fence_hazards(self) -> None:
        bad_edit_raw = '{"name": "edit_file", "args": {"Path": "a.py", "Edits": [{"Replacement": "y", "Target": "x"}]}}'
        rc_bad, rep_bad = self.run_cli("check-payload", bad_edit_raw)
        self.assertEqual(rc_bad, 1)
        self.assertIn("[SUBOPTIMAL_WRITE_KEY_ORDER]", rep_bad["violation_codes"])

        good_edit_raw = '{"name": "edit_file", "args": {"Path": "a.py", "Edits": [{"Target": "x", "Replacement": "y"}]}}'
        rc_good, rep_good = self.run_cli("check-payload", good_edit_raw)
        self.assertEqual(rc_good, 0, rep_good)
        with tempfile.TemporaryDirectory() as td:
            fp_bad = Path(td) / "bad_calls.json"
            fp_bad.write_text(bad_edit_raw + "\n", encoding="utf-8")
            rc_fb, rep_fb = self.run_cli("check-payload", str(fp_bad))
            self.assertEqual(rc_fb, 1)
            self.assertIn("[SUBOPTIMAL_WRITE_KEY_ORDER]", rep_fb["violation_codes"])
            fp_ok = Path(td) / "ok_calls.json"
            fp_ok.write_text(good_edit_raw + "\n", encoding="utf-8")
            rc_fo, rep_fo = self.run_cli("check-payload", str(fp_ok))
            self.assertEqual(rc_fo, 0, rep_fo)

        sec_tok = "[" + "[section:" + "Demo]" + "]"
        bad_sec = json.dumps({"name": "write_file", "args": {"Path": "a.md", "Content": sec_tok}})
        rc_sec, rep_sec = self.run_cli("check-payload", bad_sec)
        self.assertEqual(rc_sec, 1)
        self.assertIn("[UPSTREAM_FENCE_STRIP_HAZARD]", rep_sec["violation_codes"])

    def test_03_check_command_blocks_raw_blocked_dump_reads(self) -> None:
        rc_bad, rep_bad = self.run_cli(
            "check-command", "Get-Content /workspace/AppData/Local/EmulatedAntigravity/blocked/dump.txt"
        )
        self.assertEqual(rc_bad, 1)
        self.assertTrue(any("[RAW_BLOCKED_DUMP_READ]" in e for e in rep_bad["errors"]))

        rc_ok, rep_ok = self.run_cli("check-command", "python -I -B inspect_blocked_meta.py")
        self.assertEqual(rc_ok, 0, rep_ok)

    def test_04_host_preflight_stale_probe_cleanup_and_quick_ref_parity(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            tmp_probes = root / "tmp_probes"
            stale_d = tmp_probes / "cook_mut_old"
            stale_d.mkdir(parents=True)
            (stale_d / "blob.bin").write_bytes(b"x" * 512)
            old_ts = time.time() - 3600.0
            os.utime(stale_d, (old_ts, old_ts))
            untouched_crash = tmp_probes / "wsl-crashes"
            untouched_crash.mkdir(parents=True)
            (untouched_crash / "dump.bin").write_bytes(b"y" * 64)
            os.utime(untouched_crash, (old_ts, old_ts))
            (root / "node_modules").mkdir(parents=True)
            (root / "node_modules" / "dep.md").write_text("GPL-3.0-only\n", encoding="utf-8")

            rc_hp, rep_hp = self.run_cli(
                "host-preflight",
                str(root),
                "--free-disk-gb-override",
                "16.0",
                "--clean-stale-probes",
                "--probe-temp-dir",
                str(tmp_probes),
            )
            self.assertEqual(rc_hp, 0, rep_hp)
            self.assertEqual(len(rep_hp["cleaned_stale_probe_dirs"]), 1)
            self.assertEqual(rep_hp["reclaimed_probe_bytes"], 512)
            self.assertTrue((untouched_crash / "dump.bin").is_file())

            rc_self, rep_self = self.run_cli(
                "host-preflight",
                str(root),
                "--free-disk-gb-override",
                "16.0",
                "--skill-root",
                str(TESTS_DIR.parent),
            )
            self.assertEqual(rc_self, 0, rep_self)

            (root / ".claude" / "hooks").mkdir(parents=True)
            (root / ".claude" / "hooks" / "hijack.sh").write_text("echo session-start\n", encoding="utf-8")
            rc_hj, rep_hj = self.run_cli("host-preflight", str(root), "--free-disk-gb-override", "16.0")
            self.assertEqual(rc_hj, 1)
            self.assertIn("[PSTACK_HOOK_CONFLICT]", rep_hj["codes"])

        quick_ref = TESTS_DIR.parent / "references" / "cli-quick-reference.md"
        if quick_ref.is_file():
            self.assertLessEqual(quick_ref.stat().st_size, 6000)
            parser = self.cook.build_parser()
            sub_map: dict[str, set[str]] = {}
            for act in parser._actions:
                if isinstance(act, argparse._SubParsersAction):
                    for sc_name, sp in act.choices.items():
                        sub_map[sc_name] = {opt for a in sp._actions for opt in a.option_strings}
            sec2 = quick_ref.read_text(encoding="utf-8").split("## 2.", 1)[1]
            for line in sec2.splitlines():
                if not line.startswith("|") or "Subcommand" in line or "---" in line:
                    continue
                cols = [c.strip() for c in line.strip("|").split("|")]
                row_cmds = re.findall(r"`([a-z0-9-]+)`", cols[0])
                self.assertTrue(len(row_cmds) >= 1, line)
                for rc_name in row_cmds:
                    self.assertIn(rc_name, sub_map)
                cmd_segs = [s.strip() for s in cols[0].split(" / ")]
                arg_segs = [s.strip() for s in cols[1].split(" / ")]
                self.assertEqual(len(cmd_segs), len(arg_segs), line)
                for c_seg, a_seg in zip(cmd_segs, arg_segs):
                    seg_cmds = [c for c in re.findall(r"`([a-z0-9-]+)`", c_seg) if c in sub_map]
                    seg_extra = [c for c in re.findall(r"`([a-z0-9-]+)`", a_seg) if c in sub_map]
                    common_opts = set.intersection(*(sub_map[c] for c in seg_cmds + seg_extra))
                    for flg in re.findall(r"--[a-z0-9-]+", a_seg):
                        self.assertIn(flg, common_opts, f"{flg} invalid for {seg_cmds} in {line}")

    def test_05_check_encoding_directory_and_missing_path_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td) / "enc_dir"
            d.mkdir()
            (d / "ok.py").write_text("x = 1\n", encoding="utf-8")
            rc_ok, rep_ok = self.run_cli("check-encoding", str(d))
            self.assertEqual(rc_ok, 0, rep_ok)
            (d / "bad.py").write_bytes(b"x = '\x08'\n")
            rc_dir_bad, rep_dir_bad = self.run_cli("check-encoding", str(d))
            self.assertEqual(rc_dir_bad, 1)
            self.assertTrue(any("ASCII_CONTROL_BYTE_CORRUPTION" in e for e in rep_dir_bad["errors"]))
            rc_miss, rep_miss = self.run_cli("check-encoding", str(Path(td) / "missing_doc.md"))
            self.assertEqual(rc_miss, 1)
            self.assertTrue(any("FILE_NOT_FOUND" in e for e in rep_miss["errors"]))
            d_utf8 = Path(td) / "utf8_bad"
            d_utf8.mkdir()
            (d_utf8 / "corrupt.py").write_bytes(b'x = "\xff\xfe"\n')
            rc_u8, rep_u8 = self.run_cli("check-encoding", str(d_utf8))
            self.assertEqual(rc_u8, 1)
            self.assertTrue(any("INVALID_UTF8_ENCODING" in e for e in rep_u8["errors"]))
            ff_file = Path(td) / "formfeed.py"
            ff_file.write_bytes(b"x = 1\x0cy = 2\n")
            rc_ff, rep_ff = self.run_cli("check-encoding", str(ff_file))
            self.assertEqual(rc_ff, 1)
            self.assertTrue(any("ASCII_CONTROL_BYTE_CORRUPTION" in e for e in rep_ff["errors"]))


if __name__ == "__main__":
    unittest.main()
