#!/usr/bin/env python3
"""Unit tests for reel-analyst scripts (fetch_reel.py and log_reel.py)."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import fetch_reel  # noqa: E402
import log_reel  # noqa: E402


class TestUrlNormalization(unittest.TestCase):
    def test_instagram_reel_strips_tracking_params(self) -> None:
        info = fetch_reel.normalize_url(
            "https://www.instagram.com/reel/Dg5KPNEuwFX/?cnvx=cmg3ajg3aDU0a2Ny&gwpx=abc&igsh=xyz"
        )
        self.assertEqual(info["platform"], "instagram")
        self.assertEqual(info["kind"], "reel")
        self.assertEqual(info["shortcode"], "Dg5KPNEuwFX")
        self.assertEqual(info["canonical_url"], "https://www.instagram.com/reel/Dg5KPNEuwFX/")

    def test_instagram_reels_plural_and_username_prefix(self) -> None:
        info = fetch_reel.normalize_url("https://instagram.com/somecreator/reels/AbC123_xyZ/?utm_source=ig")
        self.assertEqual(info["kind"], "reel")
        self.assertEqual(info["shortcode"], "AbC123_xyZ")
        self.assertEqual(info["canonical_url"], "https://www.instagram.com/reel/AbC123_xyZ/")

    def test_instagram_post_url(self) -> None:
        info = fetch_reel.normalize_url("https://instagr.am/p/PostCode99/?img_index=1")
        self.assertEqual(info["kind"], "p")
        self.assertEqual(info["shortcode"], "PostCode99")
        self.assertEqual(info["canonical_url"], "https://www.instagram.com/p/PostCode99/")

    def test_youtube_shorts_url(self) -> None:
        info = fetch_reel.normalize_url("https://www.youtube.com/shorts/dQw4w9WgXcQ?si=track123")
        self.assertEqual(info["platform"], "youtube")
        self.assertEqual(info["shortcode"], "yt_dQw4w9WgXcQ")
        self.assertEqual(info["canonical_url"], "https://www.youtube.com/shorts/dQw4w9WgXcQ")

    def test_invalid_urls_raise(self) -> None:
        for bad in ["", "not-a-url", "ftp://instagram.com/reel/abc123", "https://www.instagram.com/explore/"]:
            with self.assertRaises(ValueError):
                fetch_reel.normalize_url(bad)


    def test_spread_indices_and_creator_handle(self) -> None:
        self.assertEqual(fetch_reel._select_spread_indices(20, 8), [0, 3, 5, 8, 11, 14, 16, 19])
        self.assertEqual(fetch_reel._select_spread_indices(5, 8), [0, 1, 2, 3, 4])
        self.assertEqual(
            fetch_reel._pick_creator_handle(
                {"channel": "example_creator", "uploader_id": "12345678901", "uploader": "Example Creator"}
            ),
            "example_creator",
        )
        self.assertEqual(
            fetch_reel._pick_creator_handle(
                {"uploader_id": "12345678901", "title": "Video by example_creator"}
            ),
            "example_creator",
        )


class TestCacheAndErrorHandling(unittest.TestCase):
    def test_cache_hit_skips_download(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            cache_dir = out_dir / "Dg5KPNEuwFX"
            cache_dir.mkdir(parents=True)
            video = cache_dir / "video.mp4"
            video.write_bytes(b"fake-mp4")
            bundle_data = {
                "ok": True,
                "cached": False,
                "shortcode": "Dg5KPNEuwFX",
                "canonical_url": "https://www.instagram.com/reel/Dg5KPNEuwFX/",
                "files": {"video": str(video)},
            }
            (cache_dir / "bundle.json").write_text(json.dumps(bundle_data), encoding="utf-8")

            with mock.patch.object(fetch_reel, "find_yt_dlp") as m_yt:
                result = fetch_reel.fetch_single_reel(
                    "https://www.instagram.com/reel/Dg5KPNEuwFX/?cnvx=123",
                    out_dir=out_dir,
                    force=False,
                )
                m_yt.assert_not_called()
            self.assertTrue(result["ok"])
            self.assertTrue(result["cached"])
            self.assertEqual(result["shortcode"], "Dg5KPNEuwFX")

    def test_force_bypasses_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            cache_dir = out_dir / "Dg5KPNEuwFX"
            cache_dir.mkdir(parents=True)
            video = cache_dir / "video.mp4"
            video.write_bytes(b"old")
            (cache_dir / "bundle.json").write_text(
                json.dumps({"ok": True, "files": {"video": str(video)}}),
                encoding="utf-8",
            )
            with mock.patch.object(fetch_reel, "find_yt_dlp", return_value=None):
                result = fetch_reel.fetch_single_reel(
                    "https://www.instagram.com/reel/Dg5KPNEuwFX/",
                    out_dir=out_dir,
                    force=True,
                )
            self.assertFalse(result["ok"])
            self.assertEqual(result["error_code"], "tool_missing")

    def test_error_classification_safety_gates(self) -> None:
        code, _ = fetch_reel.classify_yt_dlp_error("ERROR: Instagram sent an empty media response. Login required.")
        self.assertEqual(code, "login_required")
        code, _ = fetch_reel.classify_yt_dlp_error("HTTP Error 403: challenge_required / captcha")
        self.assertEqual(code, "captcha_or_antibot")
        code, _ = fetch_reel.classify_yt_dlp_error("HTTP Error 429: Too Many Requests")
        self.assertEqual(code, "rate_limited")
        code, _ = fetch_reel.classify_yt_dlp_error("ERROR: Video unavailable or private")
        self.assertEqual(code, "not_found_or_private")

    def test_cli_outputs_clean_json_on_invalid_url(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = fetch_reel.main(["not-a-valid-url"])
        self.assertEqual(rc, 1)
        payload = json.loads(buf.getvalue())
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error_code"], "invalid_url")

    def test_cli_returns_exit_code_2_on_login_block(self) -> None:
        fake_proc = mock.Mock(returncode=1, stdout="", stderr="ERROR: login required to view this reel")
        with tempfile.TemporaryDirectory() as tmp:
            buf = io.StringIO()
            with (
                mock.patch.object(fetch_reel, "find_yt_dlp", return_value=["yt-dlp"]),
                mock.patch.object(fetch_reel, "_run_cmd", return_value=fake_proc),
                redirect_stdout(buf),
            ):
                rc = fetch_reel.main(["--out-dir", tmp, "https://www.instagram.com/reel/AbCdEf12345/"])
            self.assertEqual(rc, 2)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["error_code"], "login_required")


class TestVaultLogger(unittest.TestCase):
    def test_add_and_deduplicate_update_by_shortcode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp) / "reel-vault.md"
            act1 = log_reel.upsert_reel_entry(
                vault_path=vault,
                shortcode="Dg5KPNEuwFX",
                url="https://www.instagram.com/reel/Dg5KPNEuwFX/",
                creator="creator1",
                date_str="2026-12-17",
                mode="workflow",
                tags=["agents", "workflow"],
                summary="Initial summary.",
                takeaways=["Takeaway A"],
            )
            self.assertEqual(act1, "added")

            act2 = log_reel.upsert_reel_entry(
                vault_path=vault,
                shortcode="OtherCode99",
                url="https://www.instagram.com/reel/OtherCode99/",
                creator="@creator2",
                date_str="2026-12-17",
                mode="project",
                tags=["ui"],
                summary="Second reel.",
                takeaways=["Takeaway B"],
            )
            self.assertEqual(act2, "added")

            # Update existing shortcode in place without duplicating
            act3 = log_reel.upsert_reel_entry(
                vault_path=vault,
                shortcode="Dg5KPNEuwFX",
                url="https://www.instagram.com/reel/Dg5KPNEuwFX/",
                creator="creator1",
                date_str="2026-12-17",
                mode="workflow",
                tags=["agents", "updated"],
                summary="Updated summary.",
                takeaways=["Takeaway A2", "Takeaway C"],
            )
            self.assertEqual(act3, "updated")
            text = vault.read_text(encoding="utf-8")
            self.assertEqual(text.count("<!-- reel:Dg5KPNEuwFX:start -->"), 1)
            self.assertEqual(text.count("<!-- reel:OtherCode99:start -->"), 1)
            self.assertIn("Updated summary.", text)
            self.assertNotIn("Initial summary.", text)
            self.assertIn("Takeaway C", text)

    def test_cli_reads_defaults_from_bundle_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp) / "reel-vault.md"
            bundle = Path(tmp) / "bundle.json"
            bundle.write_text(
                json.dumps(
                    {
                        "shortcode": "TestReel77",
                        "canonical_url": "https://www.instagram.com/reel/TestReel77/",
                        "metadata": {"uploader_id": "demo_user"},
                    }
                ),
                encoding="utf-8",
            )
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = log_reel.main(
                    [
                        "--vault",
                        str(vault),
                        "--bundle",
                        str(bundle),
                        "--tags",
                        "design,motion",
                        "--summary",
                        "Clean kinetic nav bar.",
                        "--takeaway",
                        "Use CSS transforms only.",
                    ]
                )
            self.assertEqual(rc, 0)
            res = json.loads(buf.getvalue())
            self.assertTrue(res["ok"])
            self.assertEqual(res["action"], "added")
            self.assertEqual(res["shortcode"], "TestReel77")
            self.assertIn("@demo_user", vault.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
