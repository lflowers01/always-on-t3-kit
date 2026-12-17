#!/usr/bin/env python3
"""L0 research/reference gate and <50ms local-only skill/MCP matcher.

Pure Python 3.10+ standard library implementation with zero network calls.
Designed to be mirrored into both `zerg/scripts/` and `relentless-goal/scripts/`
and wired as `l0-plan` on `zerg_validate.py` and `cook_audit.py`.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import sys
import time
from typing import Any, Sequence

sys.dont_write_bytecode = True

RESEARCH_TASK_KEYWORDS = frozenset(
    {
        "3d",
        "algorithm",
        "algorithmic",
        "api",
        "architecture",
        "benchmark",
        "browser",
        "chart",
        "compiler",
        "concurrency",
        "css",
        "database",
        "design",
        "distributed",
        "dom",
        "formal",
        "frontend",
        "glb",
        "gltf",
        "gpu",
        "graphics",
        "heuristic",
        "html",
        "kernel",
        "lean",
        "llm",
        "mesh",
        "migration",
        "ml",
        "model",
        "network",
        "neural",
        "optimization",
        "optimize",
        "paper",
        "parser",
        "pbr",
        "pdf",
        "physics",
        "protocol",
        "quant",
        "render",
        "renderer",
        "research",
        "roblox",
        "routing",
        "scheduler",
        "shader",
        "simulation",
        "solver",
        "spatial",
        "spec",
        "svg",
        "tla",
        "ui",
        "ux",
        "visual",
        "webgl",
        "webgpu",
        "zero-shot",
    }
)

STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "any",
        "are",
        "as",
        "at",
        "be",
        "before",
        "build",
        "by",
        "can",
        "check",
        "code",
        "create",
        "data",
        "do",
        "does",
        "each",
        "file",
        "files",
        "fix",
        "for",
        "from",
        "function",
        "get",
        "helper",
        "how",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "local",
        "make",
        "mode",
        "more",
        "need",
        "new",
        "not",
        "of",
        "on",
        "only",
        "or",
        "other",
        "our",
        "out",
        "project",
        "python",
        "run",
        "script",
        "should",
        "simple",
        "some",
        "such",
        "task",
        "tasks",
        "test",
        "tests",
        "that",
        "the",
        "their",
        "them",
        "then",
        "this",
        "to",
        "tool",
        "tools",
        "update",
        "use",
        "used",
        "user",
        "using",
        "want",
        "wants",
        "when",
        "where",
        "which",
        "with",
        "work",
        "write",
        "you",
        "your",
    }
)

TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9._+-]*")
FRONTMATTER_RE = re.compile(r"^---\s*\r?\n(.*?)\r?\n---", re.DOTALL)
NAME_LINE_RE = re.compile(r"^name\s*:\s*(.+)$", re.MULTILINE)
DESC_LINE_RE = re.compile(r"^description\s*:\s*(.+)$", re.MULTILINE)


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_strict_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _tokenize(text: str) -> set[str]:
    tokens: set[str] = set()
    for match in TOKEN_RE.findall(text.lower()):
        clean = match.strip("._-+")
        if len(clean) >= 2 and clean not in STOPWORDS:
            tokens.add(clean)
        if "." in clean or "_" in clean or "+" in clean or "-" in clean:
            for part in re.split(r"[._+-]+", clean):
                if len(part) >= 2 and part not in STOPWORDS:
                    tokens.add(part)
    return tokens


def _read_skill_head(skill_dir_name: str, skill_dir_path: str) -> tuple[str, str, str] | None:
    skill_md = os.path.join(skill_dir_path, "SKILL.md")
    try:
        with open(skill_md, "r", encoding="utf-8", errors="replace") as fh:
            return skill_dir_name, skill_md, fh.read(900)
    except OSError:
        return None


def _default_skills_dir() -> Path:
    return Path.home() / ".agents" / "skills"


def _default_mcp_dir() -> Path | None:
    appdata = Path.home() / ".t3" / "userdata" / "providers" / "antigravity"
    if not appdata.is_dir():
        return None
    try:
        with os.scandir(appdata) as it:
            for entry in it:
                if entry.is_dir():
                    cand = Path(entry.path) / "antigravity-acp" / "mcp"
                    if cand.is_dir():
                        return cand
    except OSError:
        return None
    return None


def match_local_skills_and_mcp(
    task_text: str,
    *,
    skills_dir: Path | str | None = None,
    mcp_dir: Path | str | None = None,
    max_matches: int = 3,
) -> dict[str, Any]:
    """Match task_text against local SKILL.md frontmatter and MCP server folders."""
    t0 = time.perf_counter()
    cap = max(1, min(int(max_matches), 3))
    task_lower = (task_text or "").lower()
    task_tokens = _tokenize(task_text or "")

    s_dir = Path(skills_dir) if skills_dir is not None else _default_skills_dir()
    m_dir: Path | None = Path(mcp_dir) if mcp_dir is not None else None
    if m_dir is None and mcp_dir is None:
        m_dir = _default_mcp_dir()

    candidates: list[dict[str, Any]] = []
    scanned_skills = 0
    scanned_mcp_servers = 0

    if task_tokens and s_dir.is_dir():
        try:
            with os.scandir(s_dir) as it:
                skill_dirs = [
                    (entry.name, entry.path)
                    for entry in it
                    if not entry.name.startswith(".") and entry.is_dir()
                ]
            with ThreadPoolExecutor(max_workers=8) as pool:
                skill_heads = list(pool.map(lambda item: _read_skill_head(item[0], item[1]), skill_dirs))
            for item in skill_heads:
                if item is None:
                    continue
                dir_name, skill_md, head = item
                scanned_skills += 1
                head_lower = head.lower()
                if not any(tok in head_lower for tok in task_tokens):
                    continue
                fm_match = FRONTMATTER_RE.match(head)
                block = fm_match.group(1) if fm_match else head
                sname = dir_name
                name_match = NAME_LINE_RE.search(block)
                if name_match:
                    raw_name = name_match.group(1).strip().strip("\"'")
                    if raw_name:
                        sname = raw_name
                sdesc = ""
                desc_match = DESC_LINE_RE.search(block)
                if desc_match:
                    sdesc = desc_match.group(1).strip().strip("\"'")
                    not_idx = sdesc.find("NOT for:")
                    if not_idx > 0:
                        sdesc = sdesc[:not_idx]
                sname_lower = sname.lower()
                name_tokens = _tokenize(sname_lower)
                desc_tokens = _tokenize(sdesc)

                exact_name_hit = (
                    len(sname_lower) >= 3
                    and re.search(rf"(?<![a-z0-9_-]){re.escape(sname_lower)}(?![a-z0-9_-])", task_lower) is not None
                )
                name_overlap = task_tokens & name_tokens
                desc_overlap = (task_tokens & desc_tokens) - name_overlap

                score = 0.0
                if exact_name_hit:
                    score += 10.0
                score += 3.0 * len(name_overlap)
                score += 1.25 * len(desc_overlap)

                strong_match = exact_name_hit or (
                    len(name_overlap) >= 1 and (len(name_overlap) + len(desc_overlap)) >= 2
                ) or len(desc_overlap) >= 3
                if strong_match and score >= 3.75:
                    candidates.append(
                        {
                            "kind": "skill",
                            "name": sname,
                            "path": Path(skill_md).as_posix(),
                            "score": round(score, 2),
                            "matched_tokens": sorted(name_overlap | desc_overlap),
                        }
                    )
        except OSError:
            pass

    if task_tokens and m_dir is not None and m_dir.is_dir():
        try:
            with os.scandir(m_dir) as srv_it:
                for srv_entry in srv_it:
                    if not srv_entry.is_dir() or srv_entry.name.startswith("."):
                        continue
                    scanned_mcp_servers += 1
                    srv_name = srv_entry.name
                    srv_tokens = _tokenize(srv_name)
                    srv_overlap = task_tokens & srv_tokens

                    tool_files: list[Path] = []
                    try:
                        with os.scandir(srv_entry.path) as tf_it:
                            for tf in tf_it:
                                if tf.is_file() and tf.name.endswith(".json"):
                                    tool_files.append(Path(tf.path))
                    except OSError:
                        continue

                    best_tool: Path | None = None
                    best_tool_score = 0.0
                    best_tokens: set[str] = set()
                    for tf_path in tool_files:
                        t_tokens = _tokenize(tf_path.stem)
                        t_overlap = task_tokens & t_tokens
                        if not t_overlap and not srv_overlap:
                            continue
                        t_score = (3.5 * len(srv_overlap)) + (3.0 * len(t_overlap))
                        if t_score > best_tool_score:
                            best_tool_score = t_score
                            best_tool = tf_path
                            best_tokens = srv_overlap | t_overlap

                    if best_tool is not None and best_tool_score >= 4.0:
                        candidates.append(
                            {
                                "kind": "mcp",
                                "name": f"{srv_name}/{best_tool.stem}",
                                "path": best_tool.as_posix(),
                                "score": round(best_tool_score, 2),
                                "matched_tokens": sorted(best_tokens),
                            }
                        )
        except OSError:
            pass

    candidates.sort(key=lambda item: (-item["score"], item["kind"], item["name"]))
    matches = candidates[:cap]
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "matches": matches,
        "matched_paths": [m["path"] for m in matches],
        "scanned_skills": scanned_skills,
        "scanned_mcp_servers": scanned_mcp_servers,
        "elapsed_ms": elapsed_ms,
        "local_only": True,
    }

def _extract_ref_path(item: Any) -> str | None:
    if isinstance(item, str):
        stripped = item.strip()
        return stripped if stripped else None
    if isinstance(item, dict):
        for key in ("path", "file", "ref", "target"):
            val = item.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return None


def _resolve_ref_path(raw_path: str, base_dir: Path) -> Path:
    cand = Path(raw_path)
    if not cand.is_absolute():
        cand = base_dir / cand
    return cand


def infer_research_benefit_pct(plan: dict[str, Any]) -> int | float:
    """Return explicit research_benefit_pct or infer default (>=1 for non-trivial tasks)."""
    if "research_benefit_pct" in plan and plan["research_benefit_pct"] is not None:
        val = plan["research_benefit_pct"]
        if _is_strict_number(val):
            return val
        return -1

    if bool(plan.get("self_contained_local", False)):
        return 0

    context_mode = str(plan.get("context_mode") or "").strip().lower()
    topology = str(plan.get("topology") or "").strip().lower()
    domain = str(plan.get("domain") or plan.get("task_type") or "").strip().lower()
    task_text = " ".join(
        str(plan.get(k) or "")
        for k in ("task", "title", "goal", "summary", "context", "description")
    ).strip()
    tokens = _tokenize(f"{domain} {task_text}")

    if context_mode == "zero_shot_grounded" or topology == "synthesis_studio":
        return 25
    if tokens & RESEARCH_TASK_KEYWORDS:
        return 25
    if bool(plan.get("non_trivial", False)):
        return 10
    if len(tokens) >= 4:
        return 5
    return 0


def evaluate_l0_research_gate(
    plan: dict[str, Any],
    *,
    repo_root: Path | str | None = None,
    skills_dir: Path | str | None = None,
    mcp_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Evaluate L0 >=1% research gate, verify >0B prior_art_refs, and match local skills/MCPs."""
    errors: list[str] = []
    warnings: list[str] = []
    base_dir = Path(repo_root).resolve() if repo_root is not None else Path.cwd().resolve()

    if not isinstance(plan, dict):
        return {
            "passed": False,
            "l0_required": True,
            "research_benefit_pct": 0,
            "self_contained_local": False,
            "prior_art_refs_verified": [],
            "compile_brief_files_read": [],
            "matched_skills_and_mcp": [],
            "matched_paths": [],
            "errors": ["[INVALID_L0_PLAN] Plan payload must be a JSON object."],
            "warnings": [],
        }

    self_contained_local = bool(plan.get("self_contained_local", False))
    benefit_pct = infer_research_benefit_pct(plan)
    if benefit_pct < 0 or benefit_pct > 100:
        errors.append(
            f"[INVALID_RESEARCH_BENEFIT_PCT] research_benefit_pct must be 0..100 (got {plan.get('research_benefit_pct')!r})."
        )
        benefit_pct = 1

    l0_required = (not self_contained_local) and (benefit_pct >= 1)

    raw_refs = plan.get("prior_art_refs")
    verified_refs: list[str] = []
    missing_refs: list[str] = []

    if raw_refs is not None:
        if not isinstance(raw_refs, list):
            errors.append("[MISSING_L0_PRIOR_ART_REFS] 'prior_art_refs' must be a list of file paths.")
        else:
            for item in raw_refs:
                raw_path = _extract_ref_path(item)
                if not raw_path:
                    missing_refs.append(repr(item))
                    continue
                resolved = _resolve_ref_path(raw_path, base_dir)
                try:
                    if resolved.is_file() and resolved.stat().st_size > 0:
                        posix_path = resolved.resolve().as_posix()
                        if posix_path not in verified_refs:
                            verified_refs.append(posix_path)
                    else:
                        missing_refs.append(raw_path)
                except OSError:
                    missing_refs.append(raw_path)

    if missing_refs:
        errors.append(
            f"[MISSING_L0_PRIOR_ART_REFS] Prior-art ref(s) missing or 0B on disk: {', '.join(missing_refs)}."
        )
    elif l0_required and not verified_refs:
        errors.append(
            f"[MISSING_L0_PRIOR_ART_REFS] research_benefit_pct={benefit_pct}% (>=1%) requires at least one >0B prior_art_refs file on disk before L1/L2 starts."
        )

    if self_contained_local and not verified_refs:
        warnings.append("L0 research skipped (self_contained_local=true).")

    task_text = " ".join(
        str(plan.get(k) or "")
        for k in ("task", "title", "goal", "summary", "context", "description", "domain")
    ).strip()
    tool_match = match_local_skills_and_mcp(
        task_text,
        skills_dir=skills_dir,
        mcp_dir=mcp_dir,
    )

    return {
        "passed": len(errors) == 0,
        "l0_required": l0_required,
        "research_benefit_pct": benefit_pct,
        "self_contained_local": self_contained_local,
        "prior_art_refs_verified": verified_refs,
        "compile_brief_files_read": list(verified_refs),
        "matched_skills_and_mcp": tool_match["matches"],
        "matched_paths": tool_match["matched_paths"],
        "matcher_elapsed_ms": tool_match["elapsed_ms"],
        "scanned_skills": tool_match["scanned_skills"],
        "scanned_mcp_servers": tool_match["scanned_mcp_servers"],
        "errors": errors,
        "warnings": warnings,
    }


def inject_l0_into_brief_spec(
    brief_spec: dict[str, Any],
    l0_result: dict[str, Any],
    *,
    include_matched_tools: bool = True,
) -> dict[str, Any]:
    """Inject verified prior_art_refs (and optional matched local tool paths) into files.read."""
    updated = dict(brief_spec)
    files_obj = dict(updated.get("files") or {}) if isinstance(updated.get("files"), dict) else {}
    read_list: list[str] = [
        str(p).strip()
        for p in (files_obj.get("read") or [])
        if isinstance(p, str) and p.strip()
    ]
    for ref_path in l0_result.get("compile_brief_files_read", []):
        if ref_path not in read_list:
            read_list.append(ref_path)
    if include_matched_tools:
        for tool_path in l0_result.get("matched_paths", []):
            if tool_path not in read_list:
                read_list.append(tool_path)
    files_obj["read"] = read_list
    updated["files"] = files_obj
    return updated


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="l0_and_tools_guard.py",
        description="L0 research/reference gate and <50ms local-only skill/MCP matcher.",
    )
    parser.add_argument("plan_path", nargs="?", help="Path to plan/goal JSON file.")
    parser.add_argument("--repo", default=None, help="Repo root for resolving relative prior_art_refs.")
    parser.add_argument("--skills-dir", default=None, help="Local skills directory (default: ~/.agents/skills).")
    parser.add_argument("--mcp-dir", default=None, help="Local MCP directory.")
    parser.add_argument("--task", default=None, help="Task text for standalone local skill/MCP matching.")
    parser.add_argument("--json", action="store_true", help="Emit JSON output (always JSON).")
    args = parser.parse_args(argv)

    if args.task and not args.plan_path:
        res = match_local_skills_and_mcp(
            args.task,
            skills_dir=args.skills_dir,
            mcp_dir=args.mcp_dir,
        )
        print(json.dumps(res, indent=2))
        return 0

    if not args.plan_path:
        parser.error("Provide plan_path or --task.")

    plan_file = Path(args.plan_path)
    if not plan_file.is_file():
        out = {
            "passed": False,
            "errors": [f"[FILE_NOT_FOUND] Plan file not found: {plan_file}"],
        }
        print(json.dumps(out, indent=2))
        return 1

    try:
        plan_data = json.loads(plan_file.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        out = {
            "passed": False,
            "errors": [f"[INVALID_JSON] Failed to parse {plan_file}: {exc}"],
        }
        print(json.dumps(out, indent=2))
        return 1

    repo_dir = Path(args.repo) if args.repo else plan_file.resolve().parent
    result = evaluate_l0_research_gate(
        plan_data,
        repo_root=repo_dir,
        skills_dir=args.skills_dir,
        mcp_dir=args.mcp_dir,
    )
    print(json.dumps(result, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
