---
name: reel-analyst
description: >
  Watch, transcribe, visually inspect, and act on Instagram Reels and short-form
  inspiration videos (Instagram Reels/posts, YouTube Shorts, TikTok). MUST USE
  whenever the user shares an instagram.com/reel/, instagram.com/p/, youtube.com/shorts/,
  or tiktok.com video URL, or asks to watch, break down, summarize, log, or adapt
  ideas from a reel or short-form clip.
---

# Reel Analyst

Deterministically ingest an Instagram Reel or short-form video, inspect both audio
and visuals, and turn it into verified recommendations, a project adaptation spec,
or a vault entry.

## Mandatory Ingestion First (Never Ad-Hoc Scrape)

Always start by running `scripts/fetch_reel.py` on the shared URL(s). Never write
one-off scrapers or curl hacks to pull video media.

```bash
python -B ~/.agents/skills/reel-analyst/scripts/fetch_reel.py "<REEL_URL>"
```

Useful flags:
- `--url <URL>` (repeatable) or multiple positional URLs
- `--out-dir <DIR>` (default: `~/.cache/reel-analyst`)
- `--force` (bypass cache and re-download/re-extract)
- `--max-frames <N>` (default: `8`)
- `--whisper-model <tiny|base|small>` (default: `base`) or `--no-transcribe`

The script normalizes tracking parameters (`?cnvx=...`, `?gwpx=...`, `?igsh=...`),
caches by shortcode, downloads video + `.info.json` via `yt-dlp`, extracts mono audio
and keyframes + a labeled `contact_sheet.jpg` via `ffmpeg`, runs local Whisper if
available, and prints compact JSON matching `bundle.json`.

## Step 2: Inspect the Bundle

After `fetch_reel.py` succeeds, inspect all relevant artifacts before forming conclusions:
1. **Metadata & caption:** Read `metadata.uploader_id`, `metadata.description`, `metadata.duration`, and `transcript_text` from the JSON output or `files.bundle` (`bundle.json`).
2. **Visuals:** Call `read_file` on `files.contact_sheet` (`contact_sheet.jpg`) to scan the entire reel in one view. If text on screen or a UI detail is too small, call `read_file` on specific high-res frames in `files.keyframes`.
3. **Audio fallback:** If `transcript_status` is `audio_ready_for_multimodal_read` (or if tone/music/spoken emphasis matters), call `read_file` on `files.audio` (or `files.video`) directly.

## Step 3: Execute the Matching Mode

Pick the mode that matches the user's intent (or combine Mode 3 with Mode 1/2 when
the reel has lasting reference value).

### Mode 1: Workflow / Advice Mode
Use when the reel shares AI workflow tips, developer tooling, prompting advice, or
operational habits.
1. Extract every concrete claim, tool, or technique from the caption, transcript, and frames.
2. Cross-check claims against current sources using `deep-research` (and `agent-reach` if needed) so hype or outdated advice is caught.
3. Audit each claim against your local setup (`AGENTS.md`, `WORKFLOW.md`, `TOOLS.md`, and installed skills).
4. Present a concise **Keep / Adapt / Skip** table explaining what we already do, what is worth adopting, and what to skip, **before** modifying any config, skill, or workflow file.

### Mode 2: Project Inspiration Mode
Use when the reel showcases a UI/UX pattern, motion effect, product feature, or
engineering trick for one of the user's projects.
1. Locate the target project repository and read its existing docs/architecture.
2. Research the underlying visual, UX, or engineering technique (libraries, CSS/Canvas/API constraints, accessibility, performance).
3. Draft a concrete **Stage 2 adaptation spec** in the target repo's `docs/` directory (for example `docs/reel-<shortcode>-adaptation.md`) referencing the reel URL, shortcode, visual cues, and how it fits the project's `DESIGN.md` and stack.

### Mode 3: Inspiration Vault Mode
Use when the user asks to save/log a reel, or whenever an analyzed reel has lasting
reference value.
Append or update a deduplicated entry (keyed by shortcode) in
`~/.cache/reel-analyst/reel-vault.md` (or `--vault <PATH>`) using `scripts/log_reel.py`:

```bash
python -B ~/.agents/skills/reel-analyst/scripts/log_reel.py \
  --bundle "~/.cache/reel-analyst/<SHORTCODE>/bundle.json" \
  --mode workflow \
  --tags "agents,workflow" \
  --summary "One-sentence summary of what the reel shows." \
  --takeaway "First concrete takeaway." \
  --takeaway "Second concrete takeaway."
```

## Strict Safety Guardrail

**NEVER bypass CAPTCHAs, anti-bot challenges, or login walls.**
- Do not scrape cookies from browsers, spoof sessions, or attempt automated login/challenge solving.
- If `fetch_reel.py` exits with code `2` (`captcha_or_antibot` or `login_required`) or another hard blocker, stop immediately and report the exact `error_code`, `error` message, and canonical URL to the user.
