#!/usr/bin/env python3
"""Pathspec-filtered worktree integrator and MCP schema read-before-call transcript auditor.

Pure Python 3.10+ standard library module implementing:
1. build_pathspec_worktree_plan / validate_worktree_plan_specs ([F-11], [P8-2])
2. audit_mcp_transcript_calls
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import posixpath
import re
import subprocess
import sys
from typing import Any

FEATURE_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
WORKER_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
WILDCARD_GLOB_RE = re.compile(r"\*|\?|\[[^\]]*\]")
FENCED_TOOL_CALL_RE = re.compile(
    r"```call\s+([A-Za-z0-9_.-]+)\s*\r?\n(.*?)\r?\n```",
    re.DOTALL,
)


def has_wildcard_glob(raw_path: str) -> bool:
    return bool(WILDCARD_GLOB_RE.search(raw_path))


def normalize_repo_path(raw_path: str) -> str:
    cleaned = str(raw_path or "").strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    if not cleaned:
        return ""
    normed = posixpath.normpath(cleaned)
    if normed == ".":
        return ""
    return normed


def _compile_glob_regex(pat: str) -> re.Pattern[str]:
    out: list[str] = ["^"]
    i = 0
    n = len(pat)
    while i < n:
        if pat.startswith("/**/", i):
            out.append("(?:/.+)?/")
            i += 4
        elif i == 0 and pat.startswith("**/", i):
            out.append("(?:.+/)?")
            i += 3
        elif pat.startswith("/**", i) and i + 3 == n:
            out.append("(?:/.*)?")
            i += 3
        elif pat.startswith("**", i):
            out.append(".*")
            i += 2
        elif pat[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pat[i] == "?":
            out.append("[^/]")
            i += 1
        elif pat[i] == "[":
            j = i + 1
            if j < n and pat[j] in ("!", "^"):
                j += 1
            if j < n and pat[j] == "]":
                j += 1
            while j < n and pat[j] != "]":
                j += 1
            if j < n:
                stuff = pat[i + 1 : j].replace("\\", "\\\\")
                if stuff.startswith("!"):
                    stuff = "^" + stuff[1:]
                elif stuff.startswith("^"):
                    stuff = "\\" + stuff
                out.append(f"[{stuff}]")
                i = j + 1
            else:
                out.append(r"\[")
                i += 1
        else:
            out.append(re.escape(pat[i]))
            i += 1
    out.append("$")
    return re.compile("".join(out))


def _static_glob_prefix(norm_pat: str) -> str:
    m = WILDCARD_GLOB_RE.search(norm_pat)
    if not m:
        return norm_pat
    prefix = norm_pat[: m.start()].rstrip("/")
    return prefix


def pathspecs_overlap(spec_a: str, spec_b: str) -> bool:
    """Return True if two normalized repo pathspecs or globs can match the same file."""
    a = normalize_repo_path(spec_a)
    b = normalize_repo_path(spec_b)
    if not a or not b:
        return False
    if a == b:
        return True

    a_glob = has_wildcard_glob(a)
    b_glob = has_wildcard_glob(b)

    if not a_glob and not b_glob:
        return a.startswith(f"{b}/") or b.startswith(f"{a}/")

    if a_glob and not b_glob:
        if _compile_glob_regex(a).match(b):
            return True
        pref_a = _static_glob_prefix(a)
        if pref_a and (b == pref_a or b.startswith(f"{pref_a}/") or pref_a.startswith(f"{b}/")):
            if b == pref_a or pref_a.startswith(f"{b}/"):
                return True
            if a.endswith("/**") or a.endswith("/*"):
                return True
        return False

    if b_glob and not a_glob:
        return pathspecs_overlap(b, a)

    if _compile_glob_regex(a).match(b) or _compile_glob_regex(b).match(a):
        return True
    pref_a = _static_glob_prefix(a)
    pref_b = _static_glob_prefix(b)
    if not pref_a or not pref_b:
        return True
    if pref_a == pref_b or pref_a.startswith(f"{pref_b}/") or pref_b.startswith(f"{pref_a}/"):
        ext_a = posixpath.splitext(a)[1]
        ext_b = posixpath.splitext(b)[1]
        if ext_a and ext_b and not has_wildcard_glob(ext_a) and not has_wildcard_glob(ext_b):
            return ext_a == ext_b
        return True
    return False


def _is_valid_feature_slug(slug: str) -> bool:
    if not slug or not FEATURE_SLUG_RE.match(slug):
        return False
    if ".." in slug or slug.endswith(".") or ".lock" in slug.lower():
        return False
    return True


def _consume_git_quoted_path(text: str, start: int = 0) -> tuple[str, int]:
    if start >= len(text) or text[start] != '"':
        return text[start:].replace("\\", "/"), len(text)
    buf = bytearray()
    i = start + 1
    n = len(text)
    esc_map = {
        "a": 0x07,
        "b": 0x08,
        "t": 0x09,
        "n": 0x0A,
        "v": 0x0B,
        "f": 0x0C,
        "r": 0x0D,
        '"': ord('"'),
        "\\": ord("\\"),
    }
    while i < n:
        ch = text[i]
        if ch == '"':
            i += 1
            break
        if ch == "\\" and i + 1 < n:
            nxt = text[i + 1]
            if nxt in "01234567":
                j = i + 1
                while j < min(i + 4, n) and text[j] in "01234567":
                    j += 1
                buf.append(int(text[i + 1 : j], 8) & 0xFF)
                i = j
            elif nxt in esc_map:
                buf.append(esc_map[nxt])
                i += 2
            else:
                buf.extend(nxt.encode("utf-8"))
                i += 2
        else:
            buf.extend(ch.encode("utf-8"))
            i += 1
    return buf.decode("utf-8", errors="replace").replace("\\", "/"), i


def _unquote_git_path(raw: str) -> str:
    text = raw.strip()
    if len(text) >= 2 and text[0] == '"':
        decoded, _ = _consume_git_quoted_path(text, 0)
        return decoded
    return text.replace("\\", "/")


def _parse_porcelain_paths(xy: str, path_expr: str) -> list[str]:
    expr = path_expr.strip()
    if not expr:
        return []
    if "R" in xy or "C" in xy:
        if expr.startswith('"'):
            old_p, idx = _consume_git_quoted_path(expr, 0)
            if expr.startswith(" -> ", idx):
                rest = expr[idx + 4 :].strip()
                return [old_p, _unquote_git_path(rest)]
            return [old_p]
        if " -> " in expr:
            old_raw, new_raw = expr.split(" -> ", 1)
            return [_unquote_git_path(old_raw), _unquote_git_path(new_raw)]
    return [_unquote_git_path(expr)]


def _extract_worker_entries(workers_spec: Any) -> list[dict[str, Any]]:
    if workers_spec is None:
        return []
    if isinstance(workers_spec, dict):
        if (
            isinstance(workers_spec.get("tasks"), list)
            and "workers" not in workers_spec
            and "worker_slices" not in workers_spec
        ):
            out_tasks: list[dict[str, Any]] = []
            for x in workers_spec["tasks"]:
                if not isinstance(x, dict):
                    continue
                if len(_extract_raw_owned_paths(x)) == 0:
                    f_obj = x.get("files")
                    role_s = str(x.get("role", "") or "").strip().lower()
                    if (
                        (isinstance(f_obj, dict) and not f_obj.get("create") and not f_obj.get("modify") and not f_obj.get("write") and not f_obj.get("files_owned"))
                        or role_s in ("research", "review")
                        or x.get("level") == 5
                    ):
                        continue
                out_tasks.append(x)
            return out_tasks
        for list_key in ("workers", "worker_slices", "tasks", "slices", "payloads"):
            if isinstance(workers_spec.get(list_key), list):
                return [x for x in workers_spec[list_key] if isinstance(x, dict)]
        out: list[dict[str, Any]] = []
        for k, v in workers_spec.items():
            if isinstance(v, list):
                out.append({"worker_id": str(k), "files_owned": v})
            elif isinstance(v, dict):
                entry = dict(v)
                entry.setdefault("worker_id", str(k))
                out.append(entry)
        return out
    if isinstance(workers_spec, list):
        return [x for x in workers_spec if isinstance(x, dict)]
    return []


def _extract_raw_owned_paths(entry: dict[str, Any]) -> list[str]:
    raw_list: list[str] = []
    for key in ("files_owned", "owned_files", "write_files", "pathspecs"):
        val = entry.get(key)
        if isinstance(val, list):
            raw_list.extend(str(x) for x in val if isinstance(x, str))
        elif isinstance(val, str) and val.strip():
            raw_list.append(val)
    files_field = entry.get("files")
    if isinstance(files_field, dict):
        for subk in ("create", "modify", "write", "files_owned"):
            subv = files_field.get(subk)
            if isinstance(subv, list):
                raw_list.extend(str(x) for x in subv if isinstance(x, str))
    elif isinstance(files_field, list) and not raw_list:
        raw_list.extend(str(x) for x in files_field if isinstance(x, str))
    return raw_list


def validate_worktree_plan_specs(
    workers_spec: Any,
    dirty_paths: list[str] | None = None,
) -> dict[str, Any]:
    """Validate worker files_owned pathspecs against dirty parent paths and sibling overlaps."""
    errors: list[str] = []
    warnings: list[str] = []
    diagnostics: list[dict[str, Any]] = []
    dirty_collisions: list[dict[str, str]] = []
    worker_overlaps: list[dict[str, str]] = []

    def add_error(code: str, message: str, **meta: Any) -> None:
        errors.append(f"[{code}] {message}")
        diagnostics.append({"severity": "error", "code": code, "message": message, **meta})

    norm_dirty: list[str] = []
    for dp in dirty_paths or []:
        nd = normalize_repo_path(dp)
        if nd and nd not in norm_dirty:
            norm_dirty.append(nd)

    raw_entries = _extract_worker_entries(workers_spec)
    normalized_workers: list[dict[str, Any]] = []

    for idx, entry in enumerate(raw_entries):
        wid = str(
            entry.get("worker_id")
            or entry.get("task_id")
            or entry.get("id")
            or entry.get("name")
            or f"worker-{idx + 1}"
        ).strip()
        if not WORKER_ID_RE.match(wid) or ".." in wid:
            add_error(
                "INVALID_WORKER_ID",
                f"Worker ID {wid!r} is invalid; must match ^[A-Za-z0-9][A-Za-z0-9._-]{{0,63}}$ without '..'.",
                worker_id=wid,
            )
        wave = entry.get("wave", entry.get("level", entry.get("sublevel", 0)))
        raw_paths = _extract_raw_owned_paths(entry)
        clean_paths: list[str] = []
        for rp in raw_paths:
            raw_trim = rp.strip().replace("\\", "/")
            np = normalize_repo_path(raw_trim)
            if (
                not np
                or raw_trim.startswith("/")
                or re.match(r"^[A-Za-z]:", raw_trim)
                or np == ".."
                or np.startswith("../")
                or "/../" in f"/{np}/"
            ):
                add_error(
                    "INVALID_WORKER_PATHSPEC",
                    f"Worker {wid!r} declares unsafe or root-escaping pathspec {rp!r}.",
                    worker_id=wid,
                    pathspec=rp,
                )
                continue
            if np.lower().endswith(".lock") or posixpath.basename(np).startswith(".git"):
                add_error(
                    "LOCKFILE_IN_WORKER_PATHSPEC",
                    f"Worker {wid!r} cannot own git/lock file pathspec {np!r}.",
                    worker_id=wid,
                    pathspec=np,
                )
                continue
            if np not in clean_paths:
                clean_paths.append(np)

        if not clean_paths:
            add_error(
                "EMPTY_WORKER_PATHSPEC",
                f"Worker {wid!r} must declare at least one valid files_owned pathspec.",
                worker_id=wid,
            )

        for cp in clean_paths:
            for dp in norm_dirty:
                if pathspecs_overlap(cp, dp):
                    collision = {"worker_id": wid, "pathspec": cp, "dirty_path": dp}
                    dirty_collisions.append(collision)
                    add_error(
                        "DIRTY_PARENT_PATH_COLLISION",
                        f"Worker {wid!r} pathspec {cp!r} collides with dirty parent path {dp!r}.",
                        **collision,
                    )

        normalized_workers.append(
            {
                "worker_id": wid,
                "wave": wave,
                "files_owned": clean_paths,
            }
        )

    for i in range(len(normalized_workers)):
        wa = normalized_workers[i]
        for j in range(i + 1, len(normalized_workers)):
            wb = normalized_workers[j]
            if wa["wave"] != wb["wave"]:
                continue
            for pa in wa["files_owned"]:
                for pb in wb["files_owned"]:
                    if pathspecs_overlap(pa, pb):
                        ov = {
                            "worker_a": wa["worker_id"],
                            "pathspec_a": pa,
                            "worker_b": wb["worker_id"],
                            "pathspec_b": pb,
                        }
                        worker_overlaps.append(ov)
                        add_error(
                            "WORKER_PATHSPEC_OVERLAP",
                            f"Concurrent workers {wa['worker_id']!r} ({pa!r}) and {wb['worker_id']!r} ({pb!r}) have overlapping files_owned pathspecs.",
                            **ov,
                        )

    ok = len(errors) == 0
    return {
        "ok": ok,
        "valid": ok,
        "workers": normalized_workers,
        "dirty_paths": norm_dirty,
        "dirty_collisions": dirty_collisions,
        "worker_overlaps": worker_overlaps,
        "errors": errors,
        "warnings": warnings,
        "diagnostics": diagnostics,
    }


def build_pathspec_worktree_plan(
    repo_dir: Path | str,
    feature_slug: str,
    *,
    workers: Any = None,
    dirty_paths: list[str] | None = None,
    fail_on_dirty: bool = False,
    head_ref: str | None = None,
) -> dict[str, Any]:
    """Build a pathspec-filtered git worktree plan that blocks dirty-parent collisions and out-of-slice diffs."""
    errors: list[str] = []
    warnings: list[str] = []
    diagnostics: list[dict[str, Any]] = []

    def add_error(code: str, message: str, **meta: Any) -> None:
        errors.append(f"[{code}] {message}")
        diagnostics.append({"severity": "error", "code": code, "message": message, **meta})

    slug = str(feature_slug or "").strip()
    if not _is_valid_feature_slug(slug):
        add_error(
            "INVALID_FEATURE_SLUG",
            f"Feature slug must match ^[A-Za-z0-9][A-Za-z0-9._-]{{0,63}}$ without '..' or '.lock' (got {feature_slug!r}).",
        )
        return {
            "ok": False,
            "valid": False,
            "subcommand": "worktree-plan",
            "dirty": False,
            "protected_paths": [],
            "dirty_paths": [],
            "commands": [],
            "errors": errors,
            "warnings": warnings,
            "diagnostics": diagnostics,
        }

    repo_path = Path(repo_dir) if not isinstance(repo_dir, Path) else repo_dir
    repo_resolved = repo_path.resolve()
    if not repo_resolved.is_dir():
        add_error("INVALID_REPO", f"Repository directory does not exist: {repo_dir}")
        return {
            "ok": False,
            "valid": False,
            "subcommand": "worktree-plan",
            "dirty": False,
            "protected_paths": [],
            "dirty_paths": [],
            "commands": [],
            "errors": errors,
            "warnings": warnings,
            "diagnostics": diagnostics,
        }

    tracked_dirty: list[str] = []
    untracked_paths: list[str] = []
    live_dirty: list[str] = []
    seen_dirty: set[str] = set()

    if dirty_paths is None:
        proc = subprocess.run(
            ["git", "-C", str(repo_resolved), "status", "--porcelain"],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            stderr_msg = proc.stderr.strip() or "git status --porcelain failed"
            add_error("GIT_STATUS_FAILED", stderr_msg)
            return {
                "ok": False,
                "valid": False,
                "subcommand": "worktree-plan",
                "dirty": False,
                "protected_paths": [],
                "dirty_paths": [],
                "commands": [],
                "errors": errors,
                "warnings": warnings,
                "diagnostics": diagnostics,
            }
        for line in proc.stdout.splitlines():
            if len(line) < 4:
                continue
            xy = line[:2]
            path_expr = line[3:]
            for p in _parse_porcelain_paths(xy, path_expr):
                np = normalize_repo_path(p)
                if not np:
                    continue
                if np not in seen_dirty:
                    seen_dirty.add(np)
                    live_dirty.append(np)
                if xy == "??":
                    if np not in untracked_paths:
                        untracked_paths.append(np)
                else:
                    if np not in tracked_dirty:
                        tracked_dirty.append(np)
    else:
        for p in dirty_paths:
            np = normalize_repo_path(p)
            if np and np not in seen_dirty:
                seen_dirty.add(np)
                live_dirty.append(np)
                tracked_dirty.append(np)

    if head_ref is None:
        head_proc = subprocess.run(
            ["git", "-C", str(repo_resolved), "rev-parse", "--verify", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
        )
        resolved_head = head_proc.stdout.strip() if head_proc.returncode == 0 else "HEAD"
    else:
        resolved_head = head_ref.strip() or "HEAD"

    spec_validation = validate_worktree_plan_specs(workers, dirty_paths=live_dirty)
    errors.extend(spec_validation["errors"])
    warnings.extend(spec_validation["warnings"])
    diagnostics.extend(spec_validation["diagnostics"])
    normalized_workers = spec_validation["workers"]

    dirty = len(live_dirty) > 0
    repo_posix = repo_resolved.as_posix()
    wt_root_posix = (repo_resolved.parent / ".zerg-worktrees").as_posix()
    staging_wt_posix = f"{wt_root_posix}/{repo_resolved.name}-{slug}-staging"
    worker_wt_base_posix = f"{wt_root_posix}/{repo_resolved.name}-{slug}-workers"
    staging_branch = f"zerg/{slug}/staging"

    staging_commands: list[str] = [
        f'git -C "{repo_posix}" worktree add -B "{staging_branch}" "{staging_wt_posix}" {resolved_head}',
    ]
    apply_commands: list[str] = []
    cleanup_commands: list[str] = []
    worker_plans: list[dict[str, Any]] = []
    all_owned_union: list[str] = []

    if normalized_workers:
        for w in normalized_workers:
            wid = w["worker_id"]
            owned = w["files_owned"]
            for op in owned:
                if op not in all_owned_union:
                    all_owned_union.append(op)
            w_branch = f"zerg/{slug}/{wid}"
            w_wt = f"{worker_wt_base_posix}/{wid}"
            quoted_specs = " ".join(f'"{p}"' for p in owned)
            add_cmd = f'git -C "{repo_posix}" worktree add -B "{w_branch}" "{w_wt}" "{staging_branch}"'
            staging_commands.append(add_cmd)
            check_cmd = (
                f'git -C "{repo_posix}" diff {resolved_head}.."{w_branch}" --binary -- {quoted_specs} '
                f'| git -C "{staging_wt_posix}" apply --check'
            )
            apply_to_staging_cmd = (
                f'git -C "{repo_posix}" diff {resolved_head}.."{w_branch}" --binary -- {quoted_specs} '
                f'| git -C "{staging_wt_posix}" apply'
            )
            check_parent_cmd = (
                f'git -C "{repo_posix}" diff {resolved_head}.."{w_branch}" --binary -- {quoted_specs} '
                f'| git -C "{repo_posix}" apply --check'
            )
            apply_parent_cmd = (
                f'git -C "{repo_posix}" diff {resolved_head}.."{w_branch}" --binary -- {quoted_specs} '
                f'| git -C "{repo_posix}" apply'
            )
            rm_cmd = f'git -C "{repo_posix}" worktree remove "{w_wt}"'
            apply_commands.extend([check_parent_cmd, apply_parent_cmd])
            cleanup_commands.append(rm_cmd)
            worker_plans.append(
                {
                    "worker_id": wid,
                    "wave": w["wave"],
                    "branch": w_branch,
                    "worktree": w_wt,
                    "files_owned": owned,
                    "worktree_add_command": add_cmd,
                    "staging_check_command": check_cmd,
                    "staging_apply_command": apply_to_staging_cmd,
                    "parent_check_command": check_parent_cmd,
                    "parent_apply_command": apply_parent_cmd,
                    "cleanup_command": rm_cmd,
                }
            )
    else:
        staging_commands.append(
            f'git -C "{repo_posix}" worktree add -B "zerg/{slug}/<task-id>" "{worker_wt_base_posix}/<task-id>" "{staging_branch}"'
        )
        apply_commands.extend(
            [
                f'git -C "{repo_posix}" diff {resolved_head}.."{staging_branch}" --binary -- <files_owned...> | git -C "{repo_posix}" apply --check',
                f'git -C "{repo_posix}" diff {resolved_head}.."{staging_branch}" --binary -- <files_owned...> | git -C "{repo_posix}" apply',
            ]
        )

    cleanup_commands.append(f'git -C "{repo_posix}" worktree remove "{staging_wt_posix}"')

    if dirty:
        warnings.append(
            f"[DIRTY_WORKTREE] Parent checkout has {len(live_dirty)} uncommitted/untracked entry(s); "
            f"never merge, reset, stash, or checkout inside {repo_posix}. Run all staging and worker waves in isolated worktrees."
        )
        if fail_on_dirty:
            add_error(
                "DIRTY_REPO_BLOCKED",
                f"Dirty parent checkout detected with {len(live_dirty)} path(s).",
            )

    ok = len(errors) == 0
    return {
        "ok": ok,
        "valid": ok,
        "subcommand": "worktree-plan",
        "repo": repo_posix,
        "feature": slug,
        "head": resolved_head,
        "dirty": dirty,
        "protected_paths": live_dirty,
        "dirty_paths": live_dirty,
        "tracked_dirty_paths": tracked_dirty,
        "untracked_paths": untracked_paths,
        "staging_branch": staging_branch,
        "staging_worktree": staging_wt_posix,
        "worker_worktree_base": worker_wt_base_posix,
        "all_files_owned": all_owned_union,
        "worker_plans": worker_plans,
        "dirty_collisions": spec_validation["dirty_collisions"],
        "worker_overlaps": spec_validation["worker_overlaps"],
        "commands": staging_commands,
        "staging_commands": staging_commands,
        "apply_commands": apply_commands,
        "cleanup_commands": cleanup_commands,
        "forbidden_parent_commands": (
            [
                "git merge",
                "git apply --index",
                "git reset --hard",
                "git checkout -- .",
                "git clean -fd",
                "git stash --include-untracked",
            ]
            if dirty
            else []
        ),
        "errors": errors,
        "warnings": warnings,
        "diagnostics": diagnostics,
    }


def _normalize_fs_compare_path(raw_path: str | Path) -> str:
    text = str(raw_path or "").strip().replace("\\", "/")
    while "//" in text:
        text = text.replace("//", "/")
    return text.rstrip("/").lower()


def _parse_tool_args(raw_args: Any) -> dict[str, Any]:
    if isinstance(raw_args, dict):
        return raw_args
    if isinstance(raw_args, str):
        s = raw_args.strip()
        if s.startswith("{"):
            try:
                parsed = json.loads(s)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                return {}
    return {}


def _extract_tool_invocations_from_obj(obj: Any) -> list[tuple[str, dict[str, Any]]]:
    """Extract ordered (tool_name, args_dict) pairs from a transcript JSONL line object."""
    found: list[tuple[str, dict[str, Any]]] = []

    def _visit(node: Any) -> None:
        if isinstance(node, dict):
            t_name = (
                node.get("tool_name")
                or node.get("toolName")
                or node.get("ToolName_outer")
                or (
                    node.get("name")
                    if (isinstance(node.get("name"), str) and (node["name"] in {"read_file", "call_mcp_tool", "run_command"} or node["name"].startswith("mcp_")))
                    or node.get("type") in {"tool_use", "tool_call", "function_call", "functionCall"}
                    else None
                )
                or (
                    node.get("tool")
                    if isinstance(node.get("tool"), str)
                    and (
                        node["tool"] in {"read_file", "call_mcp_tool", "run_command"}
                        or node["tool"].startswith("mcp_")
                    )
                    else None
                )
            )
            if isinstance(node.get("functionCall"), dict):
                fc = node["functionCall"]
                fn = fc.get("name")
                if isinstance(fn, str) and fn:
                    found.append((fn, _parse_tool_args(fc.get("args", fc.get("arguments")))))
            elif isinstance(node.get("function"), dict):
                fn_obj = node["function"]
                fn = fn_obj.get("name")
                if isinstance(fn, str) and fn:
                    found.append((fn, _parse_tool_args(fn_obj.get("arguments", fn_obj.get("args")))))
            elif isinstance(t_name, str) and (t_name in {"read_file", "call_mcp_tool", "run_command"} or t_name.startswith("mcp_")):
                raw_a = (
                    node.get("arguments")
                    if "arguments" in node
                    else node.get(
                        "args",
                        node.get(
                            "input",
                            node.get("parameters", node.get("tool_args", node)),
                        ),
                    )
                )
                found.append((t_name, _parse_tool_args(raw_a)))

            for k, v in node.items():
                if k in {"functionCall", "function"}:
                    continue
                if isinstance(v, (dict, list)):
                    _visit(v)
                elif isinstance(v, str) and "```call " in v:
                    for m in FENCED_TOOL_CALL_RE.finditer(v):
                        found.append((m.group(1).strip(), _parse_tool_args(m.group(2))))
        elif isinstance(node, list):
            for item in node:
                _visit(item)

    _visit(obj)
    return found


def audit_mcp_transcript_calls(
    transcript_path: Path | str | list[Any],
    mcp_root: Path | str | None = None,
) -> dict[str, Any]:
    """Audit transcript JSONL for call_mcp_tool invocations made before reading <mcp_root>/<ServerName>/<ToolName>.json."""
    errors: list[str] = []
    warnings: list[str] = []
    diagnostics: list[dict[str, Any]] = []
    violations: list[dict[str, Any]] = []
    checked_calls: list[dict[str, Any]] = []
    read_schemas: list[str] = []
    read_instructions: list[str] = []

    def add_error(code: str, message: str, **meta: Any) -> None:
        errors.append(f"[{code}] {message}")
        diagnostics.append({"severity": "error", "code": code, "message": message, **meta})

    def add_warning(code: str, message: str, **meta: Any) -> None:
        warnings.append(f"[{code}] {message}")
        diagnostics.append({"severity": "warning", "code": code, "message": message, **meta})

    mcp_root_path: Path | None = None
    mcp_root_norm: str | None = None
    if mcp_root is not None:
        mcp_root_path = Path(mcp_root) if not isinstance(mcp_root, Path) else mcp_root
        mcp_root_norm = _normalize_fs_compare_path(mcp_root_path)

    raw_lines: list[tuple[int, Any]] = []
    if isinstance(transcript_path, list):
        for idx, item in enumerate(transcript_path, start=1):
            raw_lines.append((idx, item))
    else:
        t_path = Path(transcript_path) if not isinstance(transcript_path, Path) else transcript_path
        if not t_path.is_file():
            add_error("TRANSCRIPT_NOT_FOUND", f"Transcript file does not exist: {transcript_path}")
            return {
                "ok": False,
                "valid": False,
                "subcommand": "audit-mcp-transcript",
                "checked_mcp_calls": 0,
                "violations": [],
                "read_schemas": [],
                "read_instructions": [],
                "errors": errors,
                "warnings": warnings,
                "diagnostics": diagnostics,
            }
        try:
            content = t_path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            add_error("TRANSCRIPT_READ_ERROR", f"Failed to read transcript {transcript_path}: {exc}")
            return {
                "ok": False,
                "valid": False,
                "subcommand": "audit-mcp-transcript",
                "checked_mcp_calls": 0,
                "violations": [],
                "read_schemas": [],
                "read_instructions": [],
                "errors": errors,
                "warnings": warnings,
                "diagnostics": diagnostics,
            }
        for line_no, raw_line in enumerate(content.splitlines(), start=1):
            stripped = raw_line.strip()
            if not stripped:
                continue
            try:
                parsed_line = json.loads(stripped)
            except json.JSONDecodeError as exc:
                add_error(
                    "INVALID_TRANSCRIPT_JSONL",
                    f"Malformed JSON at line {line_no} of {transcript_path}: {exc}",
                    line_number=line_no,
                )
                continue
            raw_lines.append((line_no, parsed_line))

    read_paths_norm: set[str] = set()
    hoisted_mcp_calls: list[dict[str, Any]] = []
    step_index = 0

    for line_no, entry in raw_lines:
        invocations = _extract_tool_invocations_from_obj(entry)
        for tool_name, args in invocations:
            step_index += 1
            if tool_name == "read_file":
                raw_p = args.get("Path") or args.get("path") or args.get("file_path") or ""
                if isinstance(raw_p, str) and raw_p.strip():
                    np = _normalize_fs_compare_path(raw_p)
                    read_paths_norm.add(np)
                    if "emulatedantigravity/blocked/" in np or np.endswith("/emulatedantigravity/blocked"):
                        b_v = {"line_number": line_no, "step_index": step_index, "tool": "read_file", "path": raw_p}
                        violations.append(b_v)
                        add_error(
                            "RAW_BLOCKED_DUMP_READ",
                            f"Line {line_no} (step {step_index}): read_file on raw blocked dump {raw_p!r} is forbidden; inspect via Python regex scripts.",
                            **b_v,
                        )
                    if np.endswith("/instructions.md"):
                        if np not in read_instructions:
                            read_instructions.append(np)
                    elif np.endswith(".json"):
                        if np not in read_schemas:
                            read_schemas.append(np)
            elif tool_name == "run_command":
                raw_cmd = str(args.get("CommandLine") or args.get("command") or "")
                cmd_low = raw_cmd.replace("\\", "/").lower()
                if "emulatedantigravity/blocked" in cmd_low and re.search(
                    r"(?:^|[;|&\s])(?:cat|type|get-content|gc|more|less)\b", cmd_low
                ):
                    b_v = {"line_number": line_no, "step_index": step_index, "tool": "run_command", "command": raw_cmd}
                    violations.append(b_v)
                    add_error(
                        "RAW_BLOCKED_DUMP_READ",
                        f"Line {line_no} (step {step_index}): shell read of raw EmulatedAntigravity/blocked/ dump is forbidden; use a Python regex script.",
                        **b_v,
                    )
            elif tool_name.startswith("mcp_") and len(tool_name) > 4:
                rest = tool_name[4:]
                matched_srv = ""
                matched_tool = rest
                schema_exists_h: bool | None = None
                if mcp_root_path is not None and mcp_root_path.is_dir():
                    for srv_dir in sorted(mcp_root_path.iterdir(), key=lambda p: len(p.name), reverse=True):
                        if not srv_dir.is_dir():
                            continue
                        for cand_pref in (srv_dir.name, srv_dir.name.replace("-", "_"), srv_dir.name.replace("_", "-")):
                            if rest.lower().startswith(cand_pref.lower() + "_"):
                                matched_srv = srv_dir.name
                                matched_tool = rest[len(cand_pref) + 1 :]
                                schema_exists_h = (srv_dir / f"{matched_tool}.json").is_file()
                                break
                        if matched_srv:
                            break
                if not matched_srv and "_" in rest:
                    matched_srv, matched_tool = rest.split("_", 1)
                hoisted_mcp_calls.append(
                    {
                        "line_number": line_no,
                        "step_index": step_index,
                        "hoisted_name": tool_name,
                        "ServerName": matched_srv,
                        "ToolName": matched_tool,
                        "schema_hoisted": True,
                        "schema_exists_on_disk": schema_exists_h,
                    }
                )
            elif tool_name == "call_mcp_tool":
                server = str(args.get("ServerName") or args.get("server_name") or args.get("server") or "").strip()
                mcp_tool = str(args.get("ToolName") or args.get("tool_name") or args.get("tool") or "").strip()
                if not server or not mcp_tool:
                    add_error(
                        "MALFORMED_MCP_TOOL_CALL",
                        f"Line {line_no} (step {step_index}): call_mcp_tool missing ServerName or ToolName (got ServerName={server!r}, ToolName={mcp_tool!r}).",
                        line_number=line_no,
                        step_index=step_index,
                        ServerName=server,
                        ToolName=mcp_tool,
                    )
                    continue

                expected_rel_schema = f"{server}/{mcp_tool}.json"
                expected_rel_instr = f"{server}/instructions.md"
                if mcp_root_path is not None and mcp_root_norm is not None:
                    expected_schema_display = (mcp_root_path / server / f"{mcp_tool}.json").as_posix()
                    expected_schema_norm = f"{mcp_root_norm}/{server.lower()}/{mcp_tool.lower()}.json"
                    expected_instr_norm = f"{mcp_root_norm}/{server.lower()}/instructions.md"
                else:
                    expected_schema_display = f"<mcp_root>/{expected_rel_schema}"
                    expected_schema_norm = f"/{server.lower()}/{mcp_tool.lower()}.json"
                    expected_instr_norm = f"/{server.lower()}/instructions.md"

                schema_was_read = False
                instr_was_read = False
                suffix_schema = f"/{server.lower()}/{mcp_tool.lower()}.json"
                suffix_instr = f"/{server.lower()}/instructions.md"

                for rp in read_paths_norm:
                    if mcp_root_norm is not None:
                        if rp == expected_schema_norm or rp.endswith(suffix_schema):
                            schema_was_read = True
                        if rp == expected_instr_norm or rp.endswith(suffix_instr):
                            instr_was_read = True
                    else:
                        if rp.endswith(suffix_schema) or rp == f"{server.lower()}/{mcp_tool.lower()}.json":
                            schema_was_read = True
                        if rp.endswith(suffix_instr) or rp == f"{server.lower()}/instructions.md":
                            instr_was_read = True

                schema_exists_on_disk: bool | None = None
                instr_exists_on_disk: bool | None = None
                if mcp_root_path is not None:
                    schema_file = mcp_root_path / server / f"{mcp_tool}.json"
                    instr_file = mcp_root_path / server / "instructions.md"
                    schema_exists_on_disk = schema_file.is_file()
                    instr_exists_on_disk = instr_file.is_file()
                    if not schema_exists_on_disk:
                        add_error(
                            "MISSING_MCP_TOOL_SCHEMA",
                            f"Line {line_no} (step {step_index}): MCP schema file does not exist on disk: {expected_schema_display}",
                            line_number=line_no,
                            step_index=step_index,
                            ServerName=server,
                            ToolName=mcp_tool,
                            expected_schema_path=expected_schema_display,
                        )
                    if instr_exists_on_disk and not instr_was_read:
                        add_warning(
                            "UNREAD_MCP_SERVER_INSTRUCTIONS",
                            f"Line {line_no} (step {step_index}): MCP server instructions {instr_file.as_posix()} exist on disk but were not read prior to calling {server}.{mcp_tool}.",
                            line_number=line_no,
                            step_index=step_index,
                            ServerName=server,
                            ToolName=mcp_tool,
                        )

                if not schema_was_read:
                    violation = {
                        "line_number": line_no,
                        "step_index": step_index,
                        "ServerName": server,
                        "ToolName": mcp_tool,
                        "expected_schema_path": expected_schema_display,
                        "schema_exists_on_disk": schema_exists_on_disk,
                        "instructions_read": instr_was_read,
                    }
                    violations.append(violation)
                    add_error(
                        "UNREAD_MCP_TOOL_SCHEMA",
                        f"Line {line_no} (step {step_index}): call_mcp_tool invoked {server}.{mcp_tool} before reading schema {expected_schema_display} via read_file.",
                        **violation,
                    )

                checked_calls.append(
                    {
                        "line_number": line_no,
                        "step_index": step_index,
                        "ServerName": server,
                        "ToolName": mcp_tool,
                        "schema_read": schema_was_read,
                        "instructions_read": instr_was_read,
                        "schema_exists_on_disk": schema_exists_on_disk,
                        "instructions_exists_on_disk": instr_exists_on_disk,
                        "expected_schema_path": expected_schema_display,
                    }
                )

    ok = len(errors) == 0
    return {
        "ok": ok,
        "valid": ok,
        "subcommand": "audit-mcp-transcript",
        "checked_mcp_calls": len(checked_calls),
        "hoisted_mcp_calls": hoisted_mcp_calls,
        "calls": checked_calls,
        "violations": violations,
        "read_schemas": read_schemas,
        "read_instructions": read_instructions,
        "errors": errors,
        "warnings": warnings,
        "diagnostics": diagnostics,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="worktree_and_mcp_guard",
        description="Pathspec-filtered worktree integrator and MCP schema read-before-call transcript auditor.",
    )
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    p_wt = subparsers.add_parser("worktree-plan", help="Generate pathspec-filtered worktree plan.")
    p_wt.add_argument("--repo", required=True, help="Git repository directory.")
    p_wt.add_argument("--feature", required=True, help="Feature slug.")
    p_wt.add_argument("--workers", default=None, help="Optional path to workers/task-graph JSON file.")
    p_wt.add_argument("--fail-on-dirty", action="store_true", default=False)

    p_mcp = subparsers.add_parser("audit-mcp-transcript", help="Audit JSONL transcript for unread MCP tool schemas.")
    p_mcp.add_argument("transcript", help="Path to transcript.jsonl.")
    p_mcp.add_argument("--mcp-root", default=None, help="Optional path to <appDataDir>/mcp root directory.")

    args = parser.parse_args(argv)
    if args.subcommand == "worktree-plan":
        workers_data = None
        if args.workers:
            workers_data = json.loads(Path(args.workers).read_text(encoding="utf-8"))
        res = build_pathspec_worktree_plan(
            Path(args.repo),
            args.feature,
            workers=workers_data,
            fail_on_dirty=args.fail_on_dirty,
        )
        print(json.dumps(res, indent=2))
        return 0 if res["ok"] else 1

    if args.subcommand == "audit-mcp-transcript":
        res = audit_mcp_transcript_calls(args.transcript, mcp_root=args.mcp_root)
        print(json.dumps(res, indent=2))
        return 0 if res["ok"] else 1

    return 1


if __name__ == "__main__":
    sys.exit(main())
