#!/usr/bin/env python3
"""Deduplicated Inspiration Vault logger for reel-analyst.

Appends or updates a structured entry keyed by shortcode in
~/.cache/reel-analyst/reel-vault.md (or the path passed via --vault).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_VAULT_PATH = Path.home() / ".cache" / "reel-analyst" / "reel-vault.md"
VAULT_HEADER = "# Reel Inspiration Vault\n\nStructured takeaways from analyzed Instagram Reels and short-form videos.\n"


def _normalize_tags(raw_tags: list[str]) -> list[str]:
    tags: list[str] = []
    seen: set[str] = set()
    for item in raw_tags:
        for part in item.split(","):
            tag = part.strip().lstrip("#").lower()
            if tag and tag not in seen:
                seen.add(tag)
                tags.append(tag)
    return tags


def _format_entry(
    shortcode: str,
    url: str,
    creator: str,
    date_str: str,
    mode: str,
    tags: list[str],
    summary: str,
    takeaways: list[str],
) -> str:
    start_marker = f"<!-- reel:{shortcode}:start -->"
    end_marker = f"<!-- reel:{shortcode}:end -->"
    creator_disp = creator if creator.startswith("@") or creator == "unknown" else f"@{creator}"
    tags_disp = ", ".join(f"`{t}`" for t in tags) if tags else "`untagged`"
    lines = [
        start_marker,
        f"## {shortcode} | {creator_disp} ({date_str})",
        "",
        f"- **URL:** {url}",
        f"- **Shortcode:** `{shortcode}`",
        f"- **Creator:** {creator_disp}",
        f"- **Date:** {date_str}",
        f"- **Mode:** `{mode}`",
        f"- **Tags:** {tags_disp}",
        f"- **Summary:** {summary.strip()}",
    ]
    if takeaways:
        lines.append("- **Takeaways:**")
        for t in takeaways:
            clean = t.strip().lstrip("-*").strip()
            if clean:
                lines.append(f"  - {clean}")
    lines.append(end_marker)
    return "\n".join(lines)


def upsert_reel_entry(
    vault_path: Path,
    shortcode: str,
    url: str,
    creator: str,
    date_str: str,
    mode: str,
    tags: list[str],
    summary: str,
    takeaways: list[str],
) -> str:
    """Insert or replace the entry for `shortcode` in `vault_path`. Returns 'added' or 'updated'."""
    if not shortcode or not re.fullmatch(r"[A-Za-z0-9_-]{3,64}", shortcode):
        raise ValueError(f"Invalid shortcode: {shortcode!r}")
    if not summary.strip():
        raise ValueError("Summary must not be empty")

    entry_block = _format_entry(
        shortcode=shortcode,
        url=url,
        creator=creator or "unknown",
        date_str=date_str,
        mode=mode,
        tags=tags,
        summary=summary,
        takeaways=takeaways,
    )

    vault_path.parent.mkdir(parents=True, exist_ok=True)
    if not vault_path.is_file():
        content = VAULT_HEADER + "\n" + entry_block + "\n"
        vault_path.write_text(content, encoding="utf-8")
        return "added"

    existing = vault_path.read_text(encoding="utf-8")
    pattern = re.compile(
        rf"<!-- reel:{re.escape(shortcode)}:start -->.*?<!-- reel:{re.escape(shortcode)}:end -->",
        re.DOTALL,
    )
    if pattern.search(existing):
        updated = pattern.sub(lambda _m: entry_block, existing, count=1)
        vault_path.write_text(updated, encoding="utf-8")
        return "updated"

    sep = "\n\n" if existing.endswith("\n") else "\n\n"
    updated = existing.rstrip() + sep + entry_block + "\n"
    vault_path.write_text(updated, encoding="utf-8")
    return "added"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Append or update a deduplicated Reel entry in reel-vault.md.")
    parser.add_argument("--vault", type=Path, default=DEFAULT_VAULT_PATH, help="Path to reel-vault.md.")
    parser.add_argument("--bundle", type=Path, help="Optional bundle.json to pre-populate url/shortcode/creator.")
    parser.add_argument("--url", help="Canonical Reel URL.")
    parser.add_argument("--shortcode", help="Reel shortcode key.")
    parser.add_argument("--creator", help="Creator handle or name.")
    parser.add_argument(
        "--date",
        default=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        help="Entry date YYYY-MM-DD (default: today UTC).",
    )
    parser.add_argument(
        "--mode",
        default="vault",
        help="Analysis mode: workflow, project, or vault (default: vault).",
    )
    parser.add_argument("--tags", action="append", default=[], help="Comma-separated or repeatable tags.")
    parser.add_argument("--summary", required=True, help="Concise summary of the reel.")
    parser.add_argument(
        "--takeaway",
        dest="takeaways",
        action="append",
        default=[],
        help="Actionable takeaway bullet (repeatable).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    bundle_data: dict = {}
    if args.bundle:
        if not args.bundle.is_file():
            print(json.dumps({"ok": False, "error": f"Bundle not found: {args.bundle}"}))
            return 1
        try:
            bundle_data = json.loads(args.bundle.read_text(encoding="utf-8"))
        except Exception as exc:
            print(json.dumps({"ok": False, "error": f"Failed to parse bundle: {exc}"}))
            return 1

    meta = bundle_data.get("metadata") or {}
    shortcode = args.shortcode or bundle_data.get("shortcode")
    url = args.url or bundle_data.get("canonical_url") or bundle_data.get("input_url")
    creator = args.creator or meta.get("creator") or meta.get("uploader") or meta.get("uploader_id") or "unknown"

    if not shortcode or not url:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": "Both --shortcode and --url are required (or provide --bundle).",
                }
            )
        )
        return 1

    try:
        action = upsert_reel_entry(
            vault_path=args.vault,
            shortcode=shortcode,
            url=url,
            creator=creator,
            date_str=args.date,
            mode=args.mode,
            tags=_normalize_tags(args.tags),
            summary=args.summary,
            takeaways=args.takeaways,
        )
    except ValueError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 1

    print(
        json.dumps(
            {
                "ok": True,
                "action": action,
                "shortcode": shortcode,
                "vault_path": str(args.vault),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
