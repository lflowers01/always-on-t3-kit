from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = os.path.normcase(str(Path(__file__).resolve().parent.parent))
CAPS = {
    "memory.md": 4500,
    "now.md": 2000,
}


def main() -> None:
    raw_stdin = sys.stdin.read().strip()
    if not raw_stdin:
        print("{}")
        return
    try:
        data = json.loads(raw_stdin)
    except json.JSONDecodeError:
        print("{}")
        return
    if not isinstance(data, dict):
        print("{}")
        return

    tc = data.get("toolCall") or {}
    name = tc.get("name") or data.get("tool_name") or ""
    args = tc.get("args") or data.get("tool_input") or {}
    if not isinstance(args, dict):
        print("{}")
        return

    raw_path = args.get("Path") or args.get("file_path") or ""
    if not raw_path or not isinstance(raw_path, str):
        print("{}")
        return

    resolved = os.path.abspath(raw_path if os.path.isabs(raw_path) else os.path.join(ROOT, raw_path))
    norm = os.path.normcase(resolved)
    base = os.path.basename(norm)
    if os.path.dirname(norm) != ROOT or base not in CAPS:
        print("{}")
        return

    cap = CAPS[base]
    cur = Path(resolved).read_text(encoding="utf-8") if os.path.exists(resolved) else ""
    if name in ("write_file", "Write"):
        content = args.get("Content") if "Content" in args else args.get("content", "")
        content = content if isinstance(content, str) else ""
        nxt = (cur + content) if args.get("Append") else content
    else:
        nxt = cur
        if args.get("Edits"):
            edits = args["Edits"]
            for e in edits:
                if isinstance(e, dict) and e.get("Target"):
                    nxt = nxt.replace(e["Target"], e.get("Replacement", ""))
        elif "Target" in args or "Replacement" in args:
            target = args.get("Target", "")
            if target:
                nxt = nxt.replace(target, args.get("Replacement", ""))
        elif "old_string" in args or "new_string" in args:
            target = args.get("old_string", "")
            if target:
                repl = args.get("new_string", "")
                if args.get("replace_all"):
                    nxt = nxt.replace(target, repl)
                else:
                    nxt = nxt.replace(target, repl, 1)

    if len(nxt) > cap:
        print(
            json.dumps(
                {
                    "decision": "deny",
                    "reason": (
                        f"{os.path.basename(resolved)} would be {len(nxt)} chars (hard cap {cap}). "
                        "Compact in place or offload archival notes via boss_ctl.py memory add."
                    ),
                }
            )
        )
    else:
        print(json.dumps({"decision": "allow"}))


if __name__ == "__main__":
    main()
