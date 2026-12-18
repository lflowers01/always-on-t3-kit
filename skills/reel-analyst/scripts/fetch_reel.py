#!/usr/bin/env python3
"""Deterministic ingestion script for Instagram Reels and short-form videos.

Downloads media + metadata via yt-dlp, extracts audio and keyframes via ffmpeg,
builds a labeled contact sheet, optionally transcribes locally via faster-whisper
or whisper, and writes a cached bundle.json manifest.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

DEFAULT_OUT_DIR = Path.home() / ".cache" / "reel-analyst"

TRACKING_PARAM_PREFIXES = ("utm_", "fbclid", "gclid", "mc_", "si", "feature")
TRACKING_PARAMS = {
    "cnvx",
    "gwpx",
    "igsh",
    "igshid",
    "img_index",
    "hl",
    "r",
    "s",
    "t",
    "ref",
    "ref_src",
    "ref_url",
    "share_id",
}

IG_HOSTS = {"instagram.com", "www.instagram.com", "m.instagram.com", "instagr.am", "www.instagr.am"}
IG_PATH_RE = re.compile(
    r"^/(?:(?P<user>[A-Za-z0-9._]+)/)?(?P<kind>reel|reels|p|tv)/(?P<code_id>[A-Za-z0-9_-]{5,64})(?:/.*)?$"
)
YT_SHORTS_RE = re.compile(r"^/shorts/(?P<code_id>[A-Za-z0-9_-]{6,32})(?:/.*)?$")
TIKTOK_RE = re.compile(r"^/@[^/]+/video/(?P<code_id>\d+)(?:/.*)?$")


def normalize_url(raw_url: str) -> dict[str, str]:
    """Normalize a Reel or short-form video URL and derive a stable cache key."""
    url = (raw_url or "").strip()
    if not url:
        raise ValueError("Empty URL provided")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Invalid URL (expected http/https): {raw_url}")

    host = parsed.netloc.lower()
    if host.startswith("www.") and host[4:] in IG_HOSTS:
        norm_host = "www.instagram.com"
    elif host in IG_HOSTS:
        norm_host = "www.instagram.com"
    else:
        norm_host = host

    if norm_host == "www.instagram.com":
        m = IG_PATH_RE.match(parsed.path)
        if not m:
            raise ValueError(f"Unsupported Instagram URL path: {parsed.path}")
        kind = m.group("kind")
        if kind == "reels":
            kind = "reel"
        shortcode = m.group("code_id")
        canonical = f"https://www.instagram.com/{kind}/{shortcode}/"
        return {
            "platform": "instagram",
            "kind": kind,
            "shortcode": shortcode,
            "canonical_url": canonical,
        }

    # Strip common tracking query params for other short-form platforms
    clean_qs = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in TRACKING_PARAMS
        and not any(k.lower().startswith(p) for p in TRACKING_PARAM_PREFIXES)
    ]
    canonical = urlunparse(
        ("https", host, parsed.path.rstrip("/") or "/", "", urlencode(clean_qs), "")
    )

    if "youtube.com" in host:
        m = YT_SHORTS_RE.match(parsed.path)
        if m:
            return {
                "platform": "youtube",
                "kind": "short",
                "shortcode": f"yt_{m.group('code_id')}",
                "canonical_url": f"https://www.youtube.com/shorts/{m.group('code_id')}",
            }
    if "tiktok.com" in host:
        m = TIKTOK_RE.match(parsed.path)
        if m:
            return {
                "platform": "tiktok",
                "kind": "video",
                "shortcode": f"tt_{m.group('code_id')}",
                "canonical_url": canonical,
            }

    digest = hashlib.sha1(canonical.encode("utf-8")).hexdigest()[:12]
    return {
        "platform": host.split(":")[0],
        "kind": "video",
        "shortcode": f"vid_{digest}",
        "canonical_url": canonical,
    }


def find_binary(name: str, env_var: str, extra_candidates: list[Path] | None = None) -> str | None:
    """Locate an executable via env var, PATH, or known local install locations."""
    env_val = os.environ.get(env_var)
    if env_val and Path(env_val).is_file():
        return str(Path(env_val))
    found = shutil.which(name)
    if found:
        return found
    for cand in extra_candidates or []:
        if cand.is_file():
            return str(cand)
    return None


def find_yt_dlp() -> list[str] | None:
    """Return command prefix to invoke yt-dlp, checking PATH and agent-reach venv."""
    home = Path.home()
    candidates = [
        home / ".agent-reach-venv" / "Scripts" / "yt-dlp.exe",
        home / ".agent-reach-venv" / "bin" / "yt-dlp",
        home / ".local" / "bin" / "yt-dlp.exe",
        home / ".local" / "bin" / "yt-dlp",
        home / "AppData" / "Local" / "Microsoft" / "WinGet" / "Links" / "yt-dlp.exe",
    ]
    binary = find_binary("yt-dlp", "YT_DLP_BIN", candidates)
    if binary:
        return [binary]
    # Check python -m yt_dlp
    try:
        import importlib.util

        if importlib.util.find_spec("yt_dlp") is not None:
            return [sys.executable, "-m", "yt_dlp"]
    except Exception:
        pass
    return None


def find_ffmpeg() -> tuple[str | None, str | None]:
    """Locate ffmpeg and ffprobe executables."""
    home = Path.home()
    winget = home / "AppData" / "Local" / "Microsoft" / "WinGet" / "Links"
    ffmpeg = find_binary("ffmpeg", "FFMPEG_BIN", [winget / "ffmpeg.exe"])
    ffprobe = find_binary("ffprobe", "FFPROBE_BIN", [winget / "ffprobe.exe"])
    return ffmpeg, ffprobe


def classify_yt_dlp_error(stderr: str) -> tuple[str, str]:
    """Classify yt-dlp failure into structured error_code and actionable message."""
    low = (stderr or "").lower()
    if any(k in low for k in ("captcha", "checkpoint", "challenge_required", "verify you are human", "cloudflare")):
        return (
            "captcha_or_antibot",
            "Blocked by CAPTCHA or anti-bot challenge. Do not bypass; report blocker to user.",
        )
    if any(k in low for k in ("login required", "registered users", "cookies", "sign in", "401", "requested content is not available")):
        return (
            "login_required",
            "Blocked by login wall or authentication requirement. Do not bypass; report blocker to user.",
        )
    if any(k in low for k in ("429", "rate-limit", "rate limit", "too many requests")):
        return (
            "rate_limited",
            "Rate limited by platform (HTTP 429). Wait and retry later.",
        )
    if any(k in low for k in ("404", "not found", "private", "unavailable", "removed")):
        return (
            "not_found_or_private",
            "Media is private, deleted, or unavailable.",
        )
    first_line = next((ln.strip() for ln in (stderr or "").splitlines() if ln.strip()), "yt-dlp download failed")
    return ("download_failed", first_line)


def _run_cmd(cmd: list[str], timeout: int = 180) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )


def probe_media(ffprobe: str, video_path: Path) -> dict[str, Any]:
    """Extract duration, dimensions, and audio stream presence via ffprobe."""
    cmd = [
        ffprobe,
        "-v",
        "error",
        "-show_entries",
        "format=duration:stream=codec_type,width,height",
        "-of",
        "json",
        str(video_path),
    ]
    res = _run_cmd(cmd, timeout=30)
    if res.returncode != 0:
        return {"duration": None, "width": None, "height": None, "has_audio": False}
    try:
        data = json.loads(res.stdout)
    except json.JSONDecodeError:
        return {"duration": None, "width": None, "height": None, "has_audio": False}
    dur_raw = (data.get("format") or {}).get("duration")
    duration = float(dur_raw) if dur_raw is not None else None
    width = height = None
    has_audio = False
    for st in data.get("streams") or []:
        if st.get("codec_type") == "video" and width is None:
            width = st.get("width")
            height = st.get("height")
        elif st.get("codec_type") == "audio":
            has_audio = True
    return {"duration": duration, "width": width, "height": height, "has_audio": has_audio}


def extract_audio(ffmpeg: str, video_path: Path, out_audio: Path) -> bool:
    """Extract mono 16kHz MP3 audio track from video."""
    cmd = [
        ffmpeg,
        "-y",
        "-v",
        "error",
        "-i",
        str(video_path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-b:a",
        "64k",
        str(out_audio),
    ]
    res = _run_cmd(cmd, timeout=120)
    return res.returncode == 0 and out_audio.is_file() and out_audio.stat().st_size > 0


def _format_ts(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    mins, secs = divmod(total, 60)
    return f"{mins:02d}:{secs:02d}"


def _select_spread_indices(total: int, count: int) -> list[int]:
    """Pick `count` evenly distributed indices across `0..total-1` including endpoints."""
    if total <= count:
        return list(range(total))
    if count <= 1:
        return [0]
    return sorted({int(round(i * (total - 1) / (count - 1))) for i in range(count)})


def extract_keyframes(
    ffmpeg: str,
    video_path: Path,
    frames_dir: Path,
    duration: float | None,
    max_frames: int,
) -> list[dict[str, Any]]:
    """Extract keyframes using scene-change detection with full-timeline spread and uniform fallback."""
    frames_dir.mkdir(parents=True, exist_ok=True)
    for old in frames_dir.glob("*.jpg"):
        old.unlink(missing_ok=True)

    scene_dir = frames_dir / "_scene_tmp"
    if scene_dir.exists():
        shutil.rmtree(scene_dir, ignore_errors=True)
    scene_dir.mkdir(parents=True, exist_ok=True)

    # Attempt 1: scan scene changes across the full video, then evenly subsample
    scene_cmd = [
        ffmpeg,
        "-y",
        "-v",
        "info",
        "-i",
        str(video_path),
        "-vf",
        "select='eq(n,0)+gt(scene,0.30)',showinfo",
        "-vsync",
        "vfr",
        "-frames:v",
        "80",
        "-q:v",
        "3",
        str(scene_dir / "scene_%03d.jpg"),
    ]
    scene_res = _run_cmd(scene_cmd, timeout=120)
    scene_files = sorted(scene_dir.glob("scene_*.jpg"))
    pts_matches = [float(m) for m in re.findall(r"pts_time:([0-9.]+)", scene_res.stderr or "")]

    min_needed = min(4, max_frames)
    last_pts = pts_matches[len(scene_files) - 1] if (scene_files and len(pts_matches) >= len(scene_files)) else 0.0
    covers_timeline = (not duration) or (duration <= 2.0) or (last_pts >= duration * 0.65)
    selected: list[dict[str, Any]] = []

    if len(scene_files) >= min_needed and covers_timeline:
        chosen_indices = _select_spread_indices(len(scene_files), max_frames)
        for out_idx, src_idx in enumerate(chosen_indices, start=1):
            src = scene_files[src_idx]
            ts = pts_matches[src_idx] if src_idx < len(pts_matches) else float(src_idx)
            dst = frames_dir / f"frame_{out_idx:02d}_{int(round(ts)):03d}s.jpg"
            shutil.move(str(src), str(dst))
            selected.append({"index": out_idx, "timestamp_sec": round(ts, 2), "label": _format_ts(ts), "path": str(dst)})
        shutil.rmtree(scene_dir, ignore_errors=True)
        return selected

    shutil.rmtree(scene_dir, ignore_errors=True)

    # Attempt 2: uniform-interval fallback across duration
    dur = duration if (duration and duration > 0.5) else 10.0
    count = max(1, max_frames)
    if count == 1:
        timestamps = [dur * 0.5]
    else:
        start_t = min(0.25, dur * 0.05)
        end_t = max(start_t + 0.1, dur * 0.95)
        step = (end_t - start_t) / (count - 1)
        timestamps = [start_t + i * step for i in range(count)]

    for idx, ts in enumerate(timestamps, start=1):
        dst = frames_dir / f"frame_{idx:02d}_{int(round(ts)):03d}s.jpg"
        cmd = [
            ffmpeg,
            "-y",
            "-v",
            "error",
            "-ss",
            f"{ts:.3f}",
            "-i",
            str(video_path),
            "-frames:v",
            "1",
            "-q:v",
            "3",
            str(dst),
        ]
        r = _run_cmd(cmd, timeout=30)
        if r.returncode == 0 and dst.is_file():
            selected.append({"index": idx, "timestamp_sec": round(ts, 2), "label": _format_ts(ts), "path": str(dst)})
    return selected


def build_contact_sheet(
    frames: list[dict[str, Any]],
    out_path: Path,
    header_text: str,
    ffmpeg: str | None = None,
) -> bool:
    """Create a single labeled contact sheet image from extracted keyframes."""
    if not frames:
        return False
    try:
        from PIL import Image, ImageDraw, ImageFont

        imgs: list[tuple[Image.Image, str]] = []
        for f in frames:
            p = Path(f["path"])
            if p.is_file():
                im = Image.open(p).convert("RGB")
                imgs.append((im, f"#{f['index']}  {f['label']}"))
        if not imgs:
            return False

        cols = min(4, len(imgs))
        rows = math.ceil(len(imgs) / cols)
        # Fit each cell cleanly preserving aspect ratio
        sample_w, sample_h = imgs[0][0].size
        cell_w = 320
        cell_h = max(180, min(570, int(round(cell_w * (sample_h / max(1, sample_w))))))
        pad = 12
        header_h = 44
        label_h = 26

        sheet_w = cols * cell_w + (cols + 1) * pad
        sheet_h = header_h + rows * (cell_h + label_h) + (rows + 1) * pad

        canvas = Image.new("RGB", (sheet_w, sheet_h), (18, 18, 22))
        draw = ImageDraw.Draw(canvas)
        font = ImageFont.load_default()

        # Header bar
        draw.rectangle([(0, 0), (sheet_w, header_h)], fill=(28, 30, 38))
        draw.text((pad, 14), header_text[:110], fill=(240, 242, 248), font=font)

        for i, (im, label) in enumerate(imgs):
            r, c = divmod(i, cols)
            x = pad + c * (cell_w + pad)
            y = header_h + pad + r * (cell_h + label_h + pad)
            resized = im.resize((cell_w, cell_h), Image.Resampling.LANCZOS)
            canvas.paste(resized, (x, y))
            draw.rectangle([(x, y + cell_h), (x + cell_w, y + cell_h + label_h)], fill=(30, 32, 40))
            draw.text((x + 8, y + cell_h + 7), label, fill=(235, 238, 245), font=font)
            im.close()

        canvas.save(out_path, format="JPEG", quality=86)
        return out_path.is_file()
    except Exception:
        # Fallback: ffmpeg tile filter if PIL is unavailable
        if not ffmpeg:
            return False
        cols = min(4, len(frames))
        rows = math.ceil(len(frames) / cols)
        pattern = Path(frames[0]["path"]).parent
        list_file = pattern / "_sheet_list.txt"
        list_file.write_text(
            "\n".join(f"file '{Path(f['path']).as_posix()}'" for f in frames),
            encoding="utf-8",
        )
        cmd = [
            ffmpeg,
            "-y",
            "-v",
            "error",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(list_file),
            "-vf",
            f"scale=320:-2,tile={cols}x{rows}:padding=8:margin=8:color=0x121216",
            "-frames:v",
            "1",
            str(out_path),
        ]
        res = _run_cmd(cmd, timeout=60)
        list_file.unlink(missing_ok=True)
        return res.returncode == 0 and out_path.is_file()


def transcribe_audio(
    audio_path: Path,
    cache_dir: Path,
    model_size: str = "base",
    skip_transcribe: bool = False,
) -> dict[str, Any]:
    """Transcribe audio via faster-whisper if installed, else signal multimodal read."""
    if skip_transcribe:
        return {
            "status": "audio_ready_for_multimodal_read",
            "engine": None,
            "text": None,
            "transcript_path": None,
            "segments_path": None,
        }

    txt_path = cache_dir / "transcript.txt"
    seg_path = cache_dir / "transcript.json"

    # Preferred: faster-whisper (fast int8 CPU inference)
    try:
        from faster_whisper import WhisperModel  # type: ignore

        model = WhisperModel(model_size, device="cpu", compute_type="int8")
        segments_iter, info = model.transcribe(str(audio_path), beam_size=1, vad_filter=True)
        segments: list[dict[str, Any]] = []
        lines: list[str] = []
        for seg in segments_iter:
            text = (seg.text or "").strip()
            if not text:
                continue
            segments.append({
                "start": round(float(seg.start), 2),
                "end": round(float(seg.end), 2),
                "text": text,
            })
            lines.append(f"[{_format_ts(seg.start)}] {text}")
        full_text = "\n".join(lines)
        txt_path.write_text(full_text, encoding="utf-8")
        seg_path.write_text(
            json.dumps(
                {"language": getattr(info, "language", None), "segments": segments},
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return {
            "status": "transcribed",
            "engine": f"faster-whisper:{model_size}",
            "language": getattr(info, "language", None),
            "text": full_text,
            "transcript_path": str(txt_path),
            "segments_path": str(seg_path),
        }
    except ImportError:
        pass
    except Exception:
        # Fall through to whisper or multimodal read
        pass

    # Secondary: openai-whisper CLI/module
    try:
        import whisper  # type: ignore

        model = whisper.load_model(model_size)
        result = model.transcribe(str(audio_path), fp16=False)
        segments = [
            {
                "start": round(float(s.get("start", 0.0)), 2),
                "end": round(float(s.get("end", 0.0)), 2),
                "text": (s.get("text") or "").strip(),
            }
            for s in (result.get("segments") or [])
            if (s.get("text") or "").strip()
        ]
        full_text = "\n".join(f"[{_format_ts(s['start'])}] {s['text']}" for s in segments) or (result.get("text") or "").strip()
        txt_path.write_text(full_text, encoding="utf-8")
        seg_path.write_text(
            json.dumps({"language": result.get("language"), "segments": segments}, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        return {
            "status": "transcribed",
            "engine": f"whisper:{model_size}",
            "language": result.get("language"),
            "text": full_text,
            "transcript_path": str(txt_path),
            "segments_path": str(seg_path),
        }
    except Exception:
        return {
            "status": "audio_ready_for_multimodal_read",
            "engine": None,
            "text": None,
            "transcript_path": None,
            "segments_path": None,
        }


def _pick_creator_handle(raw: dict[str, Any]) -> str | None:
    for key in ("channel", "uploader_id", "uploader"):
        val = raw.get(key)
        if isinstance(val, str) and val.strip() and not val.strip().isdigit():
            return val.strip().lstrip("@")
    title = raw.get("title") or ""
    m = re.search(r"Video by ([A-Za-z0-9._]+)", str(title))
    if m:
        return m.group(1)
    return raw.get("uploader") or raw.get("uploader_id")


def _load_metadata(info_json_path: Path | None) -> dict[str, Any]:
    if not info_json_path or not info_json_path.is_file():
        return {}
    try:
        raw = json.loads(info_json_path.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return {}
    return {
        "id": raw.get("id"),
        "title": raw.get("title"),
        "description": raw.get("description"),
        "creator": _pick_creator_handle(raw),
        "uploader": raw.get("uploader") or raw.get("channel"),
        "uploader_id": raw.get("uploader_id") or raw.get("channel_id"),
        "upload_date": raw.get("upload_date"),
        "timestamp": raw.get("timestamp"),
        "duration": raw.get("duration"),
        "view_count": raw.get("view_count"),
        "like_count": raw.get("like_count"),
        "comment_count": raw.get("comment_count"),
        "webpage_url": raw.get("webpage_url"),
    }


def fetch_single_reel(
    raw_url: str,
    out_dir: Path,
    force: bool = False,
    max_frames: int = 8,
    whisper_model: str = "base",
    skip_transcribe: bool = False,
) -> dict[str, Any]:
    """Fetch, process, and cache a single Reel/short-form video."""
    try:
        norm = normalize_url(raw_url)
    except ValueError as exc:
        return {
            "ok": False,
            "error_code": "invalid_url",
            "error": str(exc),
            "input_url": raw_url,
        }

    shortcode = norm["shortcode"]
    canonical_url = norm["canonical_url"]
    cache_dir = out_dir / shortcode
    bundle_path = cache_dir / "bundle.json"

    # Cache hit check
    if not force and bundle_path.is_file():
        try:
            cached = json.loads(bundle_path.read_text(encoding="utf-8"))
            video_file = Path((cached.get("files") or {}).get("video") or "")
            if cached.get("ok") is True and video_file.is_file():
                cached["cached"] = True
                cached["bundle_path"] = str(bundle_path)
                return cached
        except Exception:
            pass

    yt_dlp_cmd = find_yt_dlp()
    if not yt_dlp_cmd:
        return {
            "ok": False,
            "error_code": "tool_missing",
            "error": "yt-dlp executable not found in PATH or ~/.agent-reach-venv/Scripts.",
            "input_url": raw_url,
            "canonical_url": canonical_url,
            "shortcode": shortcode,
        }

    cache_dir.mkdir(parents=True, exist_ok=True)
    # Clean stale video/info files on forced re-fetch
    if force:
        for pattern in ("video.*", "audio.*", "contact_sheet.jpg", "transcript.*", "bundle.json"):
            for p in cache_dir.glob(pattern):
                p.unlink(missing_ok=True)

    out_template = str(cache_dir / "video.%(ext)s")
    dl_cmd = [
        *yt_dlp_cmd,
        "--no-playlist",
        "--no-warnings",
        "--write-info-json",
        "--merge-output-format",
        "mp4",
        "-f",
        "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/b",
        "-o",
        out_template,
        canonical_url,
    ]
    try:
        dl_res = _run_cmd(dl_cmd, timeout=180)
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "error_code": "download_timeout",
            "error": "yt-dlp timed out while downloading media.",
            "input_url": raw_url,
            "canonical_url": canonical_url,
            "shortcode": shortcode,
        }

    if dl_res.returncode != 0:
        err_code, err_msg = classify_yt_dlp_error(dl_res.stderr or dl_res.stdout)
        return {
            "ok": False,
            "error_code": err_code,
            "error": err_msg,
            "input_url": raw_url,
            "canonical_url": canonical_url,
            "shortcode": shortcode,
        }

    # Locate downloaded video and info.json
    video_candidates = [
        p
        for p in sorted(cache_dir.glob("video.*"))
        if p.suffix.lower() in {".mp4", ".mov", ".mkv", ".webm"} and not p.name.endswith(".part")
    ]
    if not video_candidates:
        return {
            "ok": False,
            "error_code": "no_video_output",
            "error": "yt-dlp exited 0 but no video file was produced.",
            "input_url": raw_url,
            "canonical_url": canonical_url,
            "shortcode": shortcode,
        }
    video_path = video_candidates[0]
    info_candidates = sorted(cache_dir.glob("video*.info.json"))
    info_path = info_candidates[0] if info_candidates else None
    metadata = _load_metadata(info_path)

    ffmpeg, ffprobe = find_ffmpeg()
    media_info = probe_media(ffprobe, video_path) if ffprobe else {"duration": metadata.get("duration"), "width": None, "height": None, "has_audio": True}
    duration = media_info.get("duration") or metadata.get("duration")

    audio_path: Path | None = None
    keyframes: list[dict[str, Any]] = []
    contact_sheet_path: Path | None = None
    transcript_info: dict[str, Any] = {
        "status": "audio_ready_for_multimodal_read",
        "engine": None,
        "text": None,
        "transcript_path": None,
        "segments_path": None,
    }

    if ffmpeg:
        if media_info.get("has_audio", True):
            candidate_audio = cache_dir / "audio.mp3"
            if extract_audio(ffmpeg, video_path, candidate_audio):
                audio_path = candidate_audio
                transcript_info = transcribe_audio(
                    audio_path,
                    cache_dir,
                    model_size=whisper_model,
                    skip_transcribe=skip_transcribe,
                )
            else:
                transcript_info["status"] = "audio_extract_failed"
        else:
            transcript_info["status"] = "no_audio_stream"

        keyframes = extract_keyframes(
            ffmpeg,
            video_path,
            cache_dir / "frames",
            duration=duration,
            max_frames=max(1, max_frames),
        )
        creator_label = metadata.get("creator") or metadata.get("uploader") or metadata.get("uploader_id") or norm["platform"]
        dur_str = _format_ts(duration) if duration else "??:??"
        header = f"{shortcode}  |  @{creator_label}  |  {dur_str}  |  {len(keyframes)} frames"
        cs_path = cache_dir / "contact_sheet.jpg"
        if build_contact_sheet(keyframes, cs_path, header_text=header, ffmpeg=ffmpeg):
            contact_sheet_path = cs_path

    bundle: dict[str, Any] = {
        "ok": True,
        "cached": False,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "platform": norm["platform"],
        "kind": norm["kind"],
        "shortcode": shortcode,
        "input_url": raw_url,
        "canonical_url": canonical_url,
        "cache_dir": str(cache_dir),
        "bundle_path": str(bundle_path),
        "metadata": {
            **metadata,
            "duration": round(float(duration), 2) if duration is not None else None,
            "width": media_info.get("width"),
            "height": media_info.get("height"),
            "has_audio": media_info.get("has_audio"),
        },
        "transcript_status": transcript_info["status"],
        "transcript_engine": transcript_info.get("engine"),
        "transcript_language": transcript_info.get("language"),
        "transcript_text": transcript_info.get("text"),
        "files": {
            "bundle": str(bundle_path),
            "video": str(video_path),
            "info_json": str(info_path) if info_path else None,
            "audio": str(audio_path) if audio_path else None,
            "contact_sheet": str(contact_sheet_path) if contact_sheet_path else None,
            "transcript": transcript_info.get("transcript_path"),
            "transcript_segments": transcript_info.get("segments_path"),
            "keyframes": [f["path"] for f in keyframes],
        },
        "keyframes": keyframes,
    }

    bundle_path.write_text(json.dumps(bundle, indent=2, ensure_ascii=False), encoding="utf-8")
    return bundle


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Deterministically fetch, extract, and manifest Instagram Reels or short-form videos."
    )
    parser.add_argument("urls", nargs="*", help="One or more Reel/video URLs.")
    parser.add_argument("--url", dest="flag_urls", action="append", default=[], help="Reel/video URL (repeatable).")
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help=f"Cache directory root (default: {DEFAULT_OUT_DIR}).",
    )
    parser.add_argument("--force", action="store_true", help="Bypass cache and re-download/re-extract.")
    parser.add_argument("--max-frames", type=int, default=8, help="Maximum keyframes to extract (default: 8).")
    parser.add_argument(
        "--whisper-model",
        default="base",
        help="Local Whisper model size if whisper/faster-whisper is installed (default: base).",
    )
    parser.add_argument(
        "--no-transcribe",
        action="store_true",
        help="Skip local Whisper transcription and leave audio ready for multimodal read.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    all_urls = [*args.flag_urls, *args.urls]
    if not all_urls:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error_code": "missing_url",
                    "error": "Provide at least one URL via positional argument or --url.",
                },
                ensure_ascii=False,
            )
        )
        return 1

    results = [
        fetch_single_reel(
            raw_url=u,
            out_dir=args.out_dir,
            force=args.force,
            max_frames=args.max_frames,
            whisper_model=args.whisper_model,
            skip_transcribe=args.no_transcribe,
        )
        for u in all_urls
    ]

    if len(results) == 1:
        payload: Any = results[0]
        ok = bool(payload.get("ok"))
        blocked = payload.get("error_code") in {"captcha_or_antibot", "login_required"}
    else:
        ok = all(r.get("ok") for r in results)
        blocked = any(r.get("error_code") in {"captcha_or_antibot", "login_required"} for r in results)
        payload = {"ok": ok, "count": len(results), "results": results}

    print(json.dumps(payload, ensure_ascii=False))
    if ok:
        return 0
    return 2 if blocked else 1


if __name__ == "__main__":
    sys.exit(main())
