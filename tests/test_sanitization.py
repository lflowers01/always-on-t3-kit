"""Unit and repository-wide sanitization tests for scripts/scan_pii.py."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import scan_pii  # noqa: E402


class TestPiiScanner(unittest.TestCase):
    def test_catches_real_home_paths_and_allows_exact_placeholders(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            win_bad = "C:/" + "Users/" + "jdoe/work"
            json_bad = "C:\\\\" + "Users\\\\" + "jdoe\\\\work"
            wsl_bad = "/mnt/c/" + "Users/" + "jdoe/work"
            msys_bad = "/c/" + "Users/" + "jdoe/work"
            mac_bad = "/" + "Users/" + "jdoe/app"
            nix_bad = "/" + "home/" + "jdoe/repo"
            wildcard_bypass_1 = "C:/" + "Users/" + "yourrealname/work"
            wildcard_bypass_2 = "C:/" + "Users/" + "testjdoe/work"
            (root / "bad.txt").write_text(
                "\n".join(
                    [
                        win_bad,
                        json_bad,
                        wsl_bad,
                        msys_bad,
                        mac_bad,
                        nix_bad,
                        wildcard_bypass_1,
                        wildcard_bypass_2,
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            (root / "good.txt").write_text(
                "C:/Users/you/work\nC:/Users/operator/work\n/Users/user/app\n/home/runner/repo\n/mnt/c/Users/your-user/work\n",
                encoding="utf-8",
            )
            findings = scan_pii.scan_directory(root)
            bad_hits = [f for f in findings if f.path == "bad.txt" and f.rule == "home_path"]
            good_hits = [f for f in findings if f.path == "good.txt"]
            self.assertEqual(len(bad_hits), 8)
            self.assertEqual(good_hits, [])

    def test_catches_tailscale_ips_ipv6_and_domains_but_allows_doc_examples(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bad_ip = "100." + "77.12.34"
            bad_v6 = "fd7a:115c:a1e0:" + "ab12::42"
            bad_ts = "box.tail99ab12." + "ts.net"
            (root / "bad.txt").write_text(
                f"host = {bad_ip}\nv6 = {bad_v6}\nurl = https://{bad_ts}\n",
                encoding="utf-8",
            )
            (root / "good.txt").write_text(
                "cidr = 100.64.0.0/10\nexample = 100.64.0.1\nv6cidr = fd7a:115c:a1e0::/48\nurl = https://my-host.tailnet.ts.net\n",
                encoding="utf-8",
            )
            findings = scan_pii.scan_directory(root)
            rules = {(f.path, f.rule) for f in findings}
            self.assertIn(("bad.txt", "tailscale_ip"), rules)
            self.assertIn(("bad.txt", "tailscale_ipv6"), rules)
            self.assertIn(("bad.txt", "tailscale_domain"), rules)
            self.assertEqual([f for f in findings if f.path == "good.txt"], [])

    def test_catches_real_emails_and_allows_safe_domains(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bad_email = "jdoe" + "@" + "private-corp.org"
            (root / "bad.txt").write_text(f"contact = {bad_email}\n", encoding="utf-8")
            (root / "good.txt").write_text(
                "ops@example.com\ndev@example.org\nroot@localhost\n123+dev@users.noreply.github.com\n",
                encoding="utf-8",
            )
            findings = scan_pii.scan_directory(root)
            self.assertEqual(len(findings), 1)
            self.assertEqual(findings[0].path, "bad.txt")
            self.assertEqual(findings[0].rule, "email_address")

    def test_catches_private_keys_tokens_jwts_url_creds_and_ntfy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            key_header = "-----" + "BEGIN RSA PRIVATE KEY" + "-----"
            gh_tok = "gh" + "p_" + "A" * 36
            gho_tok = "gh" + "o_" + "B" * 36
            ghu_tok = "gh" + "u_" + "C" * 36
            ghs_tok = "gh" + "s_" + "D" * 36
            ghr_tok = "gh" + "r_" + "E" * 36
            aws_tok = "AK" + "IA" + "1234567890ABCDEF"
            sk_tok = "sk" + "-" + "x" * 32
            ts_tok = "ts" + "key-auth-" + "k9AbCdEf12345678"
            google_tok = "AI" + "za" + "SyDaBcDeFgHiJkLmNoPqRsTuVwXyZ123456"
            age_tok = "AGE-SECRET-" + "KEY-1" + "Q" * 30
            jwt_tok = "ey" + "JhbGciOiJIUzI1NiJ9." + "ey" + "JzdWIiOiIxMjM0NTY3ODkwIn0." + "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
            url_cred = "https://" + "admin:s3cr3tpass" + "@internal.corp/api"
            ntfy_bad = "https://" + "ntfy.sh/" + "private-alerts-99x1"
            (root / "secrets.txt").write_text(
                "\n".join(
                    [
                        key_header,
                        gh_tok,
                        gho_tok,
                        ghu_tok,
                        ghs_tok,
                        ghr_tok,
                        aws_tok,
                        sk_tok,
                        ts_tok,
                        google_tok,
                        age_tok,
                        jwt_tok,
                        url_cred,
                        ntfy_bad,
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            (root / "good.txt").write_text(
                "https://user:pass@example.com/api\nhttps://<user>:<pass>@internal.corp/api\nhttps://ntfy.sh/your-topic\n",
                encoding="utf-8",
            )
            findings = scan_pii.scan_directory(root)
            bad_rules = [f.rule for f in findings if f.path == "secrets.txt"]
            self.assertIn("private_key", bad_rules)
            self.assertIn("github_classic_token", bad_rules)
            self.assertEqual(bad_rules.count("github_token"), 4)
            self.assertIn("aws_access_key", bad_rules)
            self.assertIn("api_sk_token", bad_rules)
            self.assertIn("tailscale_key", bad_rules)
            self.assertIn("google_api_key", bad_rules)
            self.assertIn("age_secret_key", bad_rules)
            self.assertIn("jwt_token", bad_rules)
            self.assertIn("url_credentials", bad_rules)
            self.assertIn("ntfy_topic", bad_rules)
            self.assertEqual([f for f in findings if f.path == "good.txt"], [])

    def test_catches_forbidden_files_and_allows_env_example(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            forbidden = {
                ".env",
                ".env.local",
                ".env.production",
                "config.toml",
                "vault.age",
                "id.pem",
                "state.sqlite3",
                "phone-pair-qr.png",
                "accounts.json",
                "cookies.json",
                "storageState.json",
                "id_rsa",
                "id_ed25519",
                "cert.pfx",
                "bundle.p12",
            }
            for name in forbidden:
                (root / name).write_bytes(b"placeholder")
            (root / ".env.example").write_text("PORT=3773\n", encoding="utf-8")
            findings = scan_pii.scan_directory(root)
            flagged = {f.path for f in findings if f.rule == "forbidden_file"}
            self.assertEqual(flagged, forbidden)

    def test_decodes_utf16_and_cp1252_files_instead_of_skipping(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bad_path = "C:/" + "Users/" + "jdoe/work\n"
            (root / "utf16le_bom.txt").write_bytes(bad_path.encode("utf-16"))
            (root / "utf16le_nobom.txt").write_bytes(bad_path.encode("utf-16-le"))
            (root / "utf16be_nobom.txt").write_bytes(bad_path.encode("utf-16-be"))
            # cp1252 smart quote (0x93 / 0x94) is invalid UTF-8
            (root / "cp1252.txt").write_bytes(b"\x93" + bad_path.encode("ascii") + b"\x94")
            # genuine binary blob should be skipped cleanly
            (root / "blob.bin").write_bytes(bytes(range(256)))

            findings = scan_pii.scan_directory(root)
            flagged = {f.path for f in findings if f.rule == "home_path"}
            self.assertEqual(
                flagged,
                {"utf16le_bom.txt", "utf16le_nobom.txt", "utf16be_nobom.txt", "cp1252.txt"},
            )

    def test_git_log_email_check_and_opt_out(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "README.md").write_text("hello operator\n", encoding="utf-8")
            env = dict(os.environ)
            env["GIT_AUTHOR_NAME"] = "Operator"
            env["GIT_COMMITTER_NAME"] = "Operator"
            env["GIT_AUTHOR_EMAIL"] = "jdoe" + "@" + "private-corp.org"
            env["GIT_COMMITTER_EMAIL"] = "jdoe" + "@" + "private-corp.org"
            subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "add", "README.md"], cwd=root, check=True, capture_output=True)
            subprocess.run(
                ["git", "commit", "-m", "initial"],
                cwd=root,
                env=env,
                check=True,
                capture_output=True,
            )

            default_proc = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "scan_pii.py"), "--root", str(root), "--json"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(default_proc.returncode, 1)
            default_payload = json.loads(default_proc.stdout)
            self.assertTrue(any(f["rule"] == "git_log_email" for f in default_payload["findings"]))

            skip_proc = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "scan_pii.py"),
                    "--root",
                    str(root),
                    "--no-git-log",
                    "--json",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(skip_proc.returncode, 0, skip_proc.stdout + skip_proc.stderr)
            self.assertEqual(json.loads(skip_proc.stdout)["finding_count"], 0)

    def test_hashed_denylist_catches_tokens_and_phrases(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            extra = {
                hashlib.sha256(b"synthetic-secret-id").hexdigest(),
                hashlib.sha256(b"alpha beta").hexdigest(),
            }
            (root / "doc.md").write_text(
                "Mentions synthetic-secret-id and also Alpha Beta here.\n",
                encoding="utf-8",
            )
            findings = scan_pii.scan_directory(root, extra_denylist_hashes=extra)
            hash_hits = [f for f in findings if f.rule == "denylist_hash"]
            self.assertEqual(len(hash_hits), 2)

    def test_cli_json_and_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "clean.txt").write_text("hello operator\n", encoding="utf-8")
            clean_proc = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "scan_pii.py"), "--root", str(root), "--json"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(clean_proc.returncode, 0, clean_proc.stdout + clean_proc.stderr)
            self.assertEqual(json.loads(clean_proc.stdout)["finding_count"], 0)

            bad_path = "C:/" + "Users/" + "jdoe/secret"
            (root / "dirty.txt").write_text(f"{bad_path}\n", encoding="utf-8")
            dirty_proc = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "scan_pii.py"), "--root", str(root), "--json"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(dirty_proc.returncode, 1)
            self.assertGreaterEqual(json.loads(dirty_proc.stdout)["finding_count"], 1)

    def test_repository_root_has_zero_pii_findings(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "scan_pii.py"), "--root", str(REPO_ROOT), "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"PII scan failed on repository root:\n{proc.stdout}\n{proc.stderr}",
        )
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["finding_count"], 0, json.dumps(payload, indent=2))


if __name__ == "__main__":
    unittest.main()
