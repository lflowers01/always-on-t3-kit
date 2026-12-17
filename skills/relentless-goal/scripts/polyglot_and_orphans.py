#!/usr/bin/env python3
"""Polyglot clean-room deliverable extraction, static UI surface checks, and AST/entrypoint reachability orphan analysis.

Pure Python 3.10+ standard library module implementing Pass 8 [F-06] and [F-10] upgrades:
  1. extract_and_verify_polyglot_deliverable (drop-in for cook_audit.py verify-deliverable)
  2. analyze_polyglot_reachability_orphans (drop-in for zerg_validate.py orphans)
"""

from __future__ import annotations

import argparse
import ast
import fnmatch
import hashlib
import json
import os
from pathlib import Path
import posixpath
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from typing import Any, Mapping, Sequence

FILE_SECTION_HEADER_RE = re.compile(
    r"^[ \t]{0,3}#{2,4}[ \t]+FILE[ \t]*:[ \t]*(.+?)[ \t]*$",
    re.IGNORECASE,
)
FENCE_OPEN_RE = re.compile(r"^[ \t]{0,6}(`{3,}|~{3,})")

STANDALONE_PY_LANGS = frozenset({"python", "py", "python3"})
LANG_TAG_TO_EXT: dict[str, str] = {
    "python": ".py",
    "py": ".py",
    "python3": ".py",
    "lean": ".lean",
    "lean4": ".lean",
    "tla": ".tla",
    "tlaplus": ".tla",
    "tla+": ".tla",
    "rust": ".rs",
    "rs": ".rs",
    "typescript": ".ts",
    "ts": ".ts",
    "mts": ".mts",
    "cts": ".cts",
    "tsx": ".tsx",
    "javascript": ".js",
    "js": ".js",
    "mjs": ".mjs",
    "cjs": ".cjs",
    "jsx": ".jsx",
    "go": ".go",
    "golang": ".go",
    "sql": ".sql",
    "postgres": ".sql",
    "postgresql": ".sql",
    "sqlite": ".sql",
    "mysql": ".sql",
    "plpgsql": ".sql",
    "tsql": ".sql",
    "luau": ".luau",
    "lua": ".lua",
    "html": ".html",
    "htm": ".html",
    "css": ".css",
    "scss": ".css",
    "json": ".json",
}
LANG_TAG_DEFAULT_FILENAME: dict[str, str] = {
    ".py": "solution.py",
    ".lean": "solution.lean",
    ".tla": "solution.tla",
    ".rs": "solution.rs",
    ".ts": "solution.ts",
    ".mts": "solution.mts",
    ".cts": "solution.cts",
    ".tsx": "solution.tsx",
    ".js": "solution.js",
    ".mjs": "solution.mjs",
    ".cjs": "solution.cjs",
    ".jsx": "solution.jsx",
    ".go": "solution.go",
    ".sql": "solution.sql",
    ".luau": "solution.luau",
    ".lua": "solution.lua",
    ".html": "index.html",
    ".css": "styles.css",
    ".json": "data.json",
}
DIRECT_SOURCE_EXTS = frozenset(LANG_TAG_DEFAULT_FILENAME.keys()) | frozenset({".htm"})

CLEANROOM_IGNORE_DIRS = frozenset({"__pycache__", ".git", ".pytest_cache", "node_modules", ".venv", "venv"})
BINARY_EXTENSIONS = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".ico",
        ".pdf",
        ".zip",
        ".gz",
        ".tar",
        ".exe",
        ".dll",
        ".so",
        ".dylib",
        ".pyc",
        ".woff",
        ".woff2",
    }
)

PY_EXTS = frozenset({".py"})
TS_JS_EXTS = frozenset({".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs"})
LUA_EXTS = frozenset({".lua", ".luau"})
RS_EXTS = frozenset({".rs"})
GO_EXTS = frozenset({".go"})
SQL_EXTS = frozenset({".sql"})
LEAN_EXTS = frozenset({".lean"})
ALL_CODE_EXTS = PY_EXTS | TS_JS_EXTS | LUA_EXTS | RS_EXTS | GO_EXTS | SQL_EXTS | LEAN_EXTS

IGNORED_WALK_DIRS = frozenset(
    {
        ".git",
        "__pycache__",
        "node_modules",
        ".venv",
        "venv",
        "env",
        "dist",
        "build",
        ".next",
        ".tox",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        "coverage",
        "target",
        ".lake",
    }
)
NON_PROD_DIR_NAMES = frozenset(
    {
        "test",
        "tests",
        "__tests__",
        "spec",
        "specs",
        "bench",
        "benches",
        "benchmark",
        "benchmarks",
        "fixtures",
        "__mocks__",
    }
)


def _reject_nonstandard_json_constant(token: str) -> Any:
    raise ValueError(f"Non-standard JSON constant {token!r} is not allowed")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _normalize_relpath(raw_path: str) -> tuple[str | None, str | None]:
    cleaned = raw_path.strip().strip("`\"'").strip()
    if not cleaned:
        return None, f"[UNSAFE_FILE_PATH] Empty file path in header: {raw_path!r}"
    slash_norm = cleaned.replace("\\", "/")
    if (
        slash_norm.startswith("/")
        or slash_norm.startswith("~")
        or re.match(r"^[A-Za-z]:", slash_norm)
    ):
        return None, f"[UNSAFE_FILE_PATH] Absolute or drive path rejected: {raw_path!r}"
    parts = [p for p in slash_norm.split("/") if p and p != "."]
    if not parts or any(p == ".." for p in parts):
        return None, f"[UNSAFE_FILE_PATH] Path traversal or empty path rejected: {raw_path!r}"
    norm = posixpath.normpath("/".join(parts))
    if norm.startswith("..") or norm.startswith("/") or norm == ".":
        return None, f"[UNSAFE_FILE_PATH] Invalid normalized relative path: {raw_path!r}"
    return norm, None


def _extract_top_level_defs(code: str, ext: str = ".py") -> set[str]:
    if ext == ".py":
        try:
            tree = ast.parse(code)
            names: set[str] = set()
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    names.add(node.name)
            return names
        except SyntaxError:
            return set(
                re.findall(
                    r"^(?:async\s+def|def|class)\s+([A-Za-z_][A-Za-z0-9_]*)\b",
                    code,
                    flags=re.MULTILINE,
                )
            )
    if ext == ".rs":
        return set(
            re.findall(
                r"^\s*(?:pub\s+)?(?:async\s+)?(?:fn|struct|enum|trait|mod)\s+([A-Za-z_][A-Za-z0-9_]*)\b",
                code,
                flags=re.MULTILINE,
            )
        )
    if ext == ".go":
        return set(
            re.findall(
                r"^\s*(?:func|type)\s+([A-Za-z_][A-Za-z0-9_]*)\b",
                code,
                flags=re.MULTILINE,
            )
        )
    if ext == ".lean":
        return set(
            re.findall(
                r"^\s*(?:private\s+|protected\s+|noncomputable\s+)*(?:def|theorem|lemma|inductive|structure|class)\s+([A-Za-z_][A-Za-z0-9_']*)",
                code,
                flags=re.MULTILINE,
            )
        )
    if ext in TS_JS_EXTS:
        return set(
            re.findall(
                r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function|class|interface|type)\s+([A-Za-z_$][A-Za-z0-9_$]*)\b",
                code,
                flags=re.MULTILINE,
            )
        )
    return set()


def _split_cmd_tokens(cmd_str: str) -> list[str]:
    if os.name == "nt":
        tokens = shlex.split(cmd_str, posix=False)
        cleaned: list[str] = []
        for tok in tokens:
            if len(tok) >= 2 and (
                (tok[0] == '"' and tok[-1] == '"') or (tok[0] == "'" and tok[-1] == "'")
            ):
                inner = tok[1:-1]
                if tok[0] == '"':
                    inner = inner.replace('\\"', '"')
                cleaned.append(inner)
            else:
                cleaned.append(tok)
        return cleaned
    return shlex.split(cmd_str, posix=True)


def _is_seed_verifier_path(rel_posix: str) -> bool:
    parts = [p.lower() for p in rel_posix.replace("\\", "/").split("/") if p]
    if not parts:
        return False
    for d in parts[:-1]:
        if d in NON_PROD_DIR_NAMES or d in {"verifiers", "harness", "grading", "eval"}:
            return True
    fname = parts[-1]
    if fname in {"conftest.py", "pytest.ini", "tox.ini"}:
        return True
    stem = posixpath.splitext(fname)[0]
    if (
        stem.startswith(("test_", "spec_", "verify_", "check_", "grade_", "harness_"))
        or stem.endswith(("_test", "_spec", "_verify", "_verifier", "_harness", "_grade"))
        or ".test." in fname
        or ".spec." in fname
    ):
        return True
    return False

_SAFE_HTML_ESCAPE_RE = re.compile(
    r"\b(?:escapeHtml|html\.escape|DOMPurify\.sanitize|sanitizeHtml|escape_html|encodeURIComponent|textContent)\b"
)
_INNER_HTML_ASSIGN_RE = re.compile(
    r"\.(?:innerHTML|outerHTML)\s*\+?=[ \t]*([^;\n]+)"
)
_INSERT_ADJACENT_HTML_RE = re.compile(
    r"\.insertAdjacentHTML\s*\(\s*[^,]+,\s*([^)\n]+)\)"
)
_DANGEROUS_SET_INNER_HTML_RE = re.compile(
    r"dangerouslySetInnerHTML\s*=\s*\{\s*\{\s*__html\s*:\s*([^}\n]+)\}"
)
_PY_FSTRING_HTML_INTERP_RE = re.compile(
    r"\.(?:innerHTML|outerHTML)\s*\+?=\s*f[\"'][^\"']*\{[^}]+\}"
)
_TABLE_BLOCK_RE = re.compile(r"<table\b[^>]*>(.*?)</table\s*>", re.IGNORECASE | re.DOTALL)
_TH_TAG_RE = re.compile(r"<th\b[^>]*>", re.IGNORECASE)
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)


def _rhs_has_unescaped_interpolation(rhs: str, full_source: str = "") -> bool:
    cleaned = rhs.strip()
    if not cleaned:
        return False
    if _SAFE_HTML_ESCAPE_RE.search(cleaned):
        return False
    if "${" in cleaned:
        interp_exprs = re.findall(r"\$\{([^}]+)\}", cleaned)
        if not interp_exprs:
            return True
        for expr in interp_exprs:
            if not _SAFE_HTML_ESCAPE_RE.search(expr):
                var_name = expr.strip()
                if re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$]*", var_name) and full_source:
                    safe_assign = re.search(
                        rf"\b{re.escape(var_name)}\s*=\s*[^;\n]*{_SAFE_HTML_ESCAPE_RE.pattern}",
                        full_source,
                    )
                    if safe_assign:
                        continue
                return True
        return False
    if "+" in cleaned:
        string_stripped = re.sub(r"\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'", "", cleaned)
        if re.search(r"[A-Za-z_$][A-Za-z0-9_$]*", string_stripped):
            return True
    if re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$.\[\]()]*", cleaned):
        if full_source:
            safe_var = re.search(
                rf"\b{re.escape(cleaned)}\s*=\s*[^;\n]*{_SAFE_HTML_ESCAPE_RE.pattern}",
                full_source,
            )
            if safe_var:
                return False
        return True
    return False


def audit_html_ui_surface(rel_path: str, content: str) -> dict[str, Any]:
    errors: list[str] = []
    violations: list[dict[str, Any]] = []
    stripped_comments = _HTML_COMMENT_RE.sub("", content)

    for line_no, line in enumerate(content.splitlines(), start=1):
        for pattern in (
            _INNER_HTML_ASSIGN_RE,
            _INSERT_ADJACENT_HTML_RE,
            _DANGEROUS_SET_INNER_HTML_RE,
        ):
            for m in pattern.finditer(line):
                rhs = m.group(1)
                if _rhs_has_unescaped_interpolation(rhs, content):
                    msg = (
                        f"[UNESCAPED_HTML_INTERPOLATION] {rel_path}:{line_no}: "
                        f"unescaped interpolation into innerHTML/HTML sink without html.escape/escapeHtml or textContent."
                    )
                    errors.append(msg)
                    violations.append(
                        {
                            "rule": "UNESCAPED_HTML_INTERPOLATION",
                            "file": rel_path,
                            "line": line_no,
                            "snippet": line.strip()[:120],
                        }
                    )
        if _PY_FSTRING_HTML_INTERP_RE.search(line) and not _SAFE_HTML_ESCAPE_RE.search(line):
            msg = (
                f"[UNESCAPED_HTML_INTERPOLATION] {rel_path}:{line_no}: "
                f"unescaped f-string interpolation into innerHTML without html.escape."
            )
            errors.append(msg)
            violations.append(
                {
                    "rule": "UNESCAPED_HTML_INTERPOLATION",
                    "file": rel_path,
                    "line": line_no,
                    "snippet": line.strip()[:120],
                }
            )

    for m_block in _INNER_HTML_ASSIGN_RE.finditer(stripped_comments):
        rhs_multi = m_block.group(1)
        if "`" in rhs_multi and rhs_multi.count("`") == 1:
            start_pos = m_block.start(1)
            end_tick = stripped_comments.find("`", start_pos + rhs_multi.find("`") + 1)
            if end_tick != -1:
                full_tpl = stripped_comments[start_pos : end_tick + 1]
                if _rhs_has_unescaped_interpolation(full_tpl, content):
                    line_no = stripped_comments[: m_block.start()].count("\n") + 1
                    if not any(
                        v["rule"] == "UNESCAPED_HTML_INTERPOLATION" and v["line"] == line_no
                        for v in violations
                    ):
                        msg = (
                            f"[UNESCAPED_HTML_INTERPOLATION] {rel_path}:{line_no}: "
                            f"unescaped multiline template literal assigned to innerHTML without escapeHtml/textContent."
                        )
                        errors.append(msg)
                        violations.append(
                            {
                                "rule": "UNESCAPED_HTML_INTERPOLATION",
                                "file": rel_path,
                                "line": line_no,
                                "snippet": full_tpl.splitlines()[0].strip()[:120],
                            }
                        )

    for m_table in _TABLE_BLOCK_RE.finditer(stripped_comments):
        table_inner = m_table.group(1)
        if not _TH_TAG_RE.search(table_inner):
            line_no = stripped_comments[: m_table.start()].count("\n") + 1
            msg = (
                f"[MISSING_SEMANTIC_TH_HEADER] {rel_path}:{line_no}: "
                f"<table> element lacks semantic <th> column/row header cells."
            )
            errors.append(msg)
            violations.append(
                {
                    "rule": "MISSING_SEMANTIC_TH_HEADER",
                    "file": rel_path,
                    "line": line_no,
                    "snippet": m_table.group(0).splitlines()[0].strip()[:120],
                }
            )

    return {
        "file": rel_path,
        "passed": len(errors) == 0,
        "errors": errors,
        "violations": violations,
    }


def _load_immutable_manifest(
    manifest: Path | str | Mapping[str, str] | None,
) -> tuple[dict[str, str], str | None]:
    if manifest is None:
        return {}, None
    if isinstance(manifest, Mapping):
        out: dict[str, str] = {}
        for k, v in manifest.items():
            norm_k, err = _normalize_relpath(str(k))
            if not err and norm_k is not None:
                out[norm_k] = str(v).strip().lower()
        return out, None
    mpath = Path(manifest)
    if not mpath.is_file():
        return {}, f"[INVALID_IMMUTABLE_MANIFEST] Manifest file does not exist: {mpath}"
    try:
        data = json.loads(mpath.read_text(encoding="utf-8-sig", errors="replace"))
    except (OSError, ValueError) as exc:
        return {}, f"[INVALID_IMMUTABLE_MANIFEST] Failed to parse {mpath}: {exc}"
    if not isinstance(data, dict):
        return {}, f"[INVALID_IMMUTABLE_MANIFEST] Expected JSON object in {mpath}"
    raw_map = data.get("files", data) if isinstance(data.get("files"), dict) else data
    out = {}
    for k, v in raw_map.items():
        if isinstance(v, str):
            norm_k, err = _normalize_relpath(str(k))
            if not err and norm_k is not None:
                out[norm_k] = v.strip().lower()
    return out, None

def extract_and_verify_polyglot_deliverable(
    deliverable_path: Path | str,
    seed_dir: Path | str | None = None,
    default_filename: str = "solution.py",
    single_file_name: str | None = None,
    test_cmds: Sequence[str] = (),
    timeout: float = 30.0,
    require_files: Sequence[str] = (),
    immutable_harness_files: Sequence[str] = (),
    immutable_manifest: Path | str | Mapping[str, str] | None = None,
    protect_seed_verifiers: bool = True,
    run_ui_surface_checks: bool = True,
) -> dict[str, Any]:
    deliv_path = Path(deliverable_path)
    seed_path = Path(seed_dir) if seed_dir is not None else None

    errors: list[str] = []
    warnings: list[str] = []
    duplicate_files: list[str] = []
    test_results: list[dict[str, Any]] = []
    ui_surface_violations: list[dict[str, Any]] = []
    immutable_overwrites: list[str] = []
    extracted_map: dict[str, str] = {}
    seen_casefolded: dict[str, str] = {}
    seed_verifier_digests: dict[str, str] = {}

    result: dict[str, Any] = {
        "command": "verify-deliverable",
        "deliverable_file": str(deliv_path),
        "seed_dir": str(seed_path) if seed_path is not None else None,
        "single_file_name": single_file_name,
        "extracted_files": [],
        "duplicate_files": duplicate_files,
        "unclosed_fence": False,
        "max_open_fence_len": 0,
        "immutable_overwrites": immutable_overwrites,
        "seed_verifier_digests": seed_verifier_digests,
        "ui_surface_violations": ui_surface_violations,
        "test_results": test_results,
        "passed": False,
        "errors": errors,
        "warnings": warnings,
    }

    if not deliv_path.exists():
        errors.append(f"Deliverable path does not exist: {deliv_path}")
        return result

    effective_default = single_file_name if single_file_name is not None else default_filename
    norm_default, def_err = _normalize_relpath(effective_default)
    if def_err or norm_default is None:
        errors.append(
            def_err or f"[UNSAFE_FILE_PATH] Invalid default filename: {effective_default!r}"
        )
        return result

    is_dir_deliverable = deliv_path.is_dir()
    if is_dir_deliverable:
        for root, dirs, filenames in os.walk(deliv_path):
            dirs[:] = sorted(d for d in dirs if d not in CLEANROOM_IGNORE_DIRS)
            for fname in sorted(filenames):
                fpath = Path(root) / fname
                rel = fpath.relative_to(deliv_path).as_posix()
                if fpath.suffix.lower() not in BINARY_EXTENSIONS:
                    extracted_map[rel] = fpath.read_text(encoding="utf-8-sig", errors="replace")
        if not extracted_map:
            errors.append("[NO_EXTRACTABLE_CODE] Directory contained no extractable files.")
            return result
    elif deliv_path.suffix.lower() in DIRECT_SOURCE_EXTS:
        if single_file_name is not None:
            target_name = norm_default
        elif default_filename != "solution.py":
            target_name = norm_default
        else:
            target_name = deliv_path.name
        extracted_map[target_name] = deliv_path.read_text(encoding="utf-8-sig", errors="replace")
    else:
        raw_text = deliv_path.read_text(encoding="utf-8-sig", errors="replace")
        lines = raw_text.splitlines()
        in_fence = False
        fence_char = ""
        open_fence_len = 0
        fence_lang = ""
        fence_buf: list[str] = []

        current_section_raw: str | None = None
        current_section_norm: str | None = None
        current_section_blocks: list[str] = []
        saw_any_file_header = False
        standalone_blocks: list[tuple[str, str]] = []

        for line_no, line in enumerate(lines, start=1):
            if not in_fence:
                m_hdr = FILE_SECTION_HEADER_RE.match(line)
                if m_hdr:
                    if (
                        saw_any_file_header
                        and current_section_norm is not None
                        and len(current_section_blocks) == 0
                    ):
                        errors.append(
                            f"[EMPTY_FILE_SECTION] Section {current_section_raw!r} had no fenced code block before line {line_no}."
                        )
                    saw_any_file_header = True
                    raw_rel = m_hdr.group(1)
                    norm_rel, err_msg = _normalize_relpath(raw_rel)
                    current_section_raw = raw_rel
                    current_section_blocks = []
                    if err_msg or norm_rel is None:
                        errors.append(err_msg or f"[UNSAFE_FILE_PATH] Invalid path {raw_rel!r}")
                        current_section_norm = None
                    else:
                        cf_key = norm_rel.lower()
                        if cf_key in seen_casefolded:
                            if norm_rel not in duplicate_files:
                                duplicate_files.append(norm_rel)
                            prior = seen_casefolded[cf_key]
                            errors.append(
                                f"[DUPLICATE_FILE_BLOCK] Duplicate or case-colliding ### FILE: section {norm_rel!r} (collides with {prior!r}) at line {line_no}."
                            )
                        else:
                            seen_casefolded[cf_key] = norm_rel
                        current_section_norm = norm_rel
                    continue

                m_open = FENCE_OPEN_RE.match(line)
                if m_open and m_open.group(1) not in line[m_open.end() :]:
                    in_fence = True
                    fence_char = m_open.group(1)[0]
                    open_fence_len = len(m_open.group(1))
                    if open_fence_len > result["max_open_fence_len"]:
                        result["max_open_fence_len"] = open_fence_len
                    info_str = line[m_open.end() :].strip()
                    fence_lang = info_str.split()[0].lower() if info_str else ""
                    fence_buf = []
            else:
                if FILE_SECTION_HEADER_RE.match(line) and open_fence_len < 4:
                    result["unclosed_fence"] = True
                    errors.append(
                        f"[UNCLOSED_CODE_FENCE] Code fence opened before line {line_no} was not closed before new ### FILE: header."
                    )
                    return result
                close_re = re.compile(
                    rf"^[ \t]{{0,6}}{re.escape(fence_char)}{{{open_fence_len},}}[ \t]*$"
                )
                if close_re.match(line):
                    block_text = "\n".join(fence_buf) + ("\n" if fence_buf else "")
                    if saw_any_file_header:
                        if current_section_norm is not None:
                            if (
                                not block_text.strip()
                                and posixpath.basename(current_section_norm) != "__init__.py"
                            ):
                                errors.append(
                                    f"[EMPTY_CODE_BLOCK] Fenced code block for {current_section_norm!r} is empty/whitespace-only at line {line_no}."
                                )
                            if len(current_section_blocks) == 0:
                                current_section_blocks.append(block_text)
                                if current_section_norm not in extracted_map:
                                    extracted_map[current_section_norm] = block_text
                            else:
                                current_section_blocks.append(block_text)
                                if current_section_norm not in duplicate_files:
                                    duplicate_files.append(current_section_norm)
                                errors.append(
                                    f"[MULTIPLE_BLOCKS_IN_FILE_SECTION] Section {current_section_norm!r} contains multiple fenced code blocks (second block closed at line {line_no})."
                                )
                    else:
                        standalone_blocks.append((fence_lang, block_text))
                    in_fence = False
                    fence_char = ""
                    open_fence_len = 0
                    fence_lang = ""
                    fence_buf = []
                else:
                    fence_buf.append(line)

        if in_fence:
            result["unclosed_fence"] = True
            errors.append("[UNCLOSED_CODE_FENCE] Unclosed fenced code block at end of deliverable.")
            return result

        if saw_any_file_header:
            if any(
                lang in LANG_TAG_TO_EXT and code.strip()
                for lang, code in standalone_blocks
            ):
                errors.append(
                    "[ORPHAN_CODE_BLOCK_BEFORE_FILE_HEADER] Deliverable contains standalone code block(s) before the first ### FILE: header."
                )
            if current_section_norm is not None and len(current_section_blocks) == 0:
                errors.append(
                    f"[EMPTY_FILE_SECTION] Section {current_section_raw!r} had no fenced code block before EOF."
                )
            if errors:
                result["extracted_files"] = sorted(extracted_map.keys())
                return result
        else:
            non_empty_standalone = [
                (lang, code) for lang, code in standalone_blocks if code.strip()
            ]
            polyglot_blocks: list[tuple[str, str]] = []
            for lang, code in non_empty_standalone:
                if lang in LANG_TAG_TO_EXT:
                    polyglot_blocks.append((LANG_TAG_TO_EXT[lang], code))
                elif lang == "" and (single_file_name is not None or default_filename != "solution.py"):
                    ext_guess = posixpath.splitext(norm_default)[1].lower() or ".py"
                    polyglot_blocks.append((ext_guess, code))

            if not polyglot_blocks:
                errors.append(
                    "[NO_EXTRACTABLE_CODE] Deliverable contained no ### FILE: sections or standalone polyglot code blocks."
                )
                return result

            first_ext = polyglot_blocks[0][0]
            if single_file_name is not None or default_filename != "solution.py":
                target_rel = norm_default
                target_ext = posixpath.splitext(target_rel)[1].lower() or first_ext
                matching_codes = [
                    code
                    for ext, code in polyglot_blocks
                    if ext == target_ext or len(polyglot_blocks) == 1
                ]
                if not matching_codes:
                    matching_codes = [code for _, code in polyglot_blocks]
                _merge_or_reject_standalone_blocks(
                    matching_codes,
                    target_rel,
                    target_ext,
                    extracted_map,
                    duplicate_files,
                    errors,
                )
            else:
                by_ext: dict[str, list[str]] = {}
                for ext, code in polyglot_blocks:
                    by_ext.setdefault(ext, []).append(code)
                for ext, codes in sorted(by_ext.items()):
                    inferred_name = LANG_TAG_DEFAULT_FILENAME.get(ext, f"solution{ext}")
                    _merge_or_reject_standalone_blocks(
                        codes,
                        inferred_name,
                        ext,
                        extracted_map,
                        duplicate_files,
                        errors,
                    )
            if errors:
                return result

    result["extracted_files"] = sorted(extracted_map.keys())
    control_byte_hits: list[dict[str, Any]] = []
    for rel_p, text_c in sorted(extracted_map.items()):
        for lno, ln in enumerate(text_c.splitlines(keepends=True), start=1):
            for col, ch in enumerate(ln, start=1):
                code_pt = ord(ch)
                if 0x00 <= code_pt <= 0x1F and code_pt not in (0x09, 0x0A, 0x0D):
                    control_byte_hits.append(
                        {"file": rel_p, "line": lno, "col": col, "byte_hex": f"0x{code_pt:02X}"}
                    )
                    errors.append(
                        f"[ASCII_CONTROL_BYTE_CORRUPTION] Illegal ASCII control byte 0x{code_pt:02X} in {rel_p}:{lno}:{col}."
                    )
    result["control_byte_hits"] = control_byte_hits
    if errors:
        return result

    return _verify_extracted_cleanroom(
        result=result,
        extracted_map=extracted_map,
        is_dir_deliverable=is_dir_deliverable,
        seed_path=seed_path,
        test_cmds=test_cmds,
        timeout=timeout,
        require_files=require_files,
        immutable_harness_files=immutable_harness_files,
        immutable_manifest=immutable_manifest,
        protect_seed_verifiers=protect_seed_verifiers,
        run_ui_surface_checks=run_ui_surface_checks,
        seed_verifier_digests=seed_verifier_digests,
        immutable_overwrites=immutable_overwrites,
        ui_surface_violations=ui_surface_violations,
        test_results=test_results,
        errors=errors,
    )

def _merge_or_reject_standalone_blocks(
    codes: list[str],
    target_rel: str,
    ext: str,
    extracted_map: dict[str, str],
    duplicate_files: list[str],
    errors: list[str],
) -> None:
    if len(codes) == 1:
        extracted_map[target_rel] = codes[0]
        return
    seen_defs: set[str] = set()
    overlap_defs: set[str] = set()
    seen_exact_blocks: set[str] = set()
    duplicate_exact = False
    for blk in codes:
        norm_blk = blk.strip()
        if norm_blk in seen_exact_blocks:
            duplicate_exact = True
        seen_exact_blocks.add(norm_blk)
        blk_defs = _extract_top_level_defs(blk, ext=ext)
        overlap = seen_defs.intersection(blk_defs)
        if overlap:
            overlap_defs.update(overlap)
        seen_defs.update(blk_defs)
    if duplicate_exact or overlap_defs:
        if target_rel not in duplicate_files:
            duplicate_files.append(target_rel)
        errors.append(
            f"[DUPLICATE_CODE_BLOCK] Multiple standalone {ext} blocks redefine {sorted(overlap_defs) or ['identical block']} without ### FILE: headers."
        )
        return
    extracted_map[target_rel] = "\n\n".join(b.rstrip("\n") for b in codes) + "\n"


def _verify_extracted_cleanroom(
    *,
    result: dict[str, Any],
    extracted_map: dict[str, str],
    is_dir_deliverable: bool,
    seed_path: Path | None,
    test_cmds: Sequence[str],
    timeout: float,
    require_files: Sequence[str],
    immutable_harness_files: Sequence[str],
    immutable_manifest: Path | str | Mapping[str, str] | None,
    protect_seed_verifiers: bool,
    run_ui_surface_checks: bool,
    seed_verifier_digests: dict[str, str],
    immutable_overwrites: list[str],
    ui_surface_violations: list[dict[str, Any]],
    test_results: list[dict[str, Any]],
    errors: list[str],
) -> dict[str, Any]:
    manifest_map, man_err = _load_immutable_manifest(immutable_manifest)
    if man_err:
        errors.append(man_err)
        return result

    explicit_immutable_patterns: list[str] = []
    for raw_imm in immutable_harness_files:
        norm_imm, imm_err = _normalize_relpath(raw_imm)
        if not imm_err and norm_imm is not None:
            explicit_immutable_patterns.append(norm_imm)

    for m_rel, m_sha in manifest_map.items():
        seed_verifier_digests[m_rel] = m_sha

    if seed_path is not None:
        if not seed_path.exists() or not seed_path.is_dir():
            errors.append(
                f"[INVALID_SEED_DIR] Seed directory does not exist or is not a directory: {seed_path}"
            )
            return result
        for root, dirs, filenames in os.walk(seed_path):
            dirs[:] = sorted(d for d in dirs if d not in CLEANROOM_IGNORE_DIRS)
            for fname in sorted(filenames):
                if fname.endswith(".pyc"):
                    continue
                fpath = Path(root) / fname
                rel_posix = fpath.relative_to(seed_path).as_posix()
                is_explicit_imm = any(
                    rel_posix.lower() == pat.lower() or fnmatch.fnmatch(rel_posix.lower(), pat.lower())
                    for pat in explicit_immutable_patterns
                )
                if is_explicit_imm or (protect_seed_verifiers and _is_seed_verifier_path(rel_posix)):
                    try:
                        text_val = fpath.read_text(encoding="utf-8-sig", errors="replace")
                        seed_verifier_digests[rel_posix] = _sha256_text(text_val)
                    except OSError:
                        seed_verifier_digests[rel_posix] = _sha256_bytes(fpath.read_bytes())

    seed_digest_ci: dict[str, tuple[str, str]] = {
        k.lower(): (k, v) for k, v in seed_verifier_digests.items()
    }

    for rel_path, content in sorted(extracted_map.items()):
        rel_lower = rel_path.lower()
        matched_explicit = any(
            rel_lower == pat.lower() or fnmatch.fnmatch(rel_lower, pat.lower())
            for pat in explicit_immutable_patterns
        )
        in_seed_digests = rel_lower in seed_digest_ci
        if matched_explicit or in_seed_digests:
            cand_sha = _sha256_text(content)
            orig_rel, baseline_sha = seed_digest_ci.get(rel_lower, (rel_path, ""))
            if not is_dir_deliverable or not baseline_sha or cand_sha != baseline_sha:
                if rel_path not in immutable_overwrites:
                    immutable_overwrites.append(rel_path)
                errors.append(
                    f"[IMMUTABLE_VERIFIER_OVERWRITE] Candidate attempted to overwrite protected verifier/harness file {orig_rel!r} "
                    f"(baseline_sha256={baseline_sha[:12] if baseline_sha else 'explicit-lock'}, candidate_sha256={cand_sha[:12]})."
                )

    if is_dir_deliverable and seed_verifier_digests:
        extracted_ci = {k.lower() for k in extracted_map}
        for orig_rel, baseline_sha in sorted(seed_verifier_digests.items()):
            if orig_rel.lower() not in extracted_ci:
                if orig_rel not in immutable_overwrites:
                    immutable_overwrites.append(orig_rel)
                errors.append(
                    f"[IMMUTABLE_VERIFIER_OVERWRITE] Protected baseline verifier file {orig_rel!r} (sha256={baseline_sha[:12]}) is missing from candidate directory."
                )

    with tempfile.TemporaryDirectory(prefix="cook_cleanroom_") as cleanroom_str:
        cleanroom_dir = Path(cleanroom_str)
        if seed_path is not None:
            for root, dirs, filenames in os.walk(seed_path):
                dirs[:] = [d for d in dirs if d not in CLEANROOM_IGNORE_DIRS]
                rel_dir = Path(root).relative_to(seed_path)
                target_dir = cleanroom_dir / rel_dir
                target_dir.mkdir(parents=True, exist_ok=True)
                for fname in filenames:
                    if fname.endswith(".pyc"):
                        continue
                    shutil.copy2(Path(root) / fname, target_dir / fname)

        for rel_path, content in sorted(extracted_map.items()):
            if rel_path in immutable_overwrites:
                continue
            dest = cleanroom_dir / rel_path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(content, encoding="utf-8")
            sfx = dest.suffix.lower()
            if sfx == ".py":
                try:
                    ast.parse(content, filename=rel_path)
                except SyntaxError as exc:
                    errors.append(f"[SYNTAX_ERROR] {rel_path}:{exc.lineno}: {exc.msg}")
            elif sfx == ".json":
                try:
                    json.loads(content, parse_constant=_reject_nonstandard_json_constant)
                except Exception as exc:
                    errors.append(f"[INVALID_JSON] [SYNTAX_ERROR] {rel_path}: invalid JSON ({exc})")
            if run_ui_surface_checks and sfx in {".html", ".htm", ".tsx", ".jsx"}:
                ui_rep = audit_html_ui_surface(rel_path, content)
                if not ui_rep["passed"]:
                    errors.extend(ui_rep["errors"])
                    ui_surface_violations.extend(ui_rep["violations"])

        for req in require_files:
            norm_req, req_err = _normalize_relpath(req)
            if req_err or norm_req is None:
                errors.append(req_err or f"[UNSAFE_FILE_PATH] Invalid required file path: {req!r}")
                continue
            if not (cleanroom_dir / norm_req).is_file():
                errors.append(f"[MISSING_REQUIRED_FILE] Required file missing in clean-room: {norm_req}")

        if errors:
            return result

        env = os.environ.copy()
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONNOUSERSITE"] = "1"
        env["PYTHONHASHSEED"] = "0"
        env["PYTHONPATH"] = str(cleanroom_dir)

        for cmd_str in test_cmds:
            stripped_cmd = cmd_str.strip()
            if not stripped_cmd:
                continue
            try:
                tokens = _split_cmd_tokens(stripped_cmd)
            except ValueError as exc:
                errors.append(f"[TEST_CMD_FAILED] Unable to parse command {cmd_str!r}: {exc}")
                test_results.append(
                    {
                        "command": cmd_str,
                        "returncode": -1,
                        "stdout": "",
                        "stderr": str(exc),
                        "timed_out": False,
                    }
                )
                continue

            if tokens and tokens[0].lower() in ("python", "python3", "python.exe", "python3.exe"):
                rest = list(tokens[1:])
                while rest and rest[0] in ("-I", "-B", "-s", "-E"):
                    rest = rest[1:]
                cr_str = str(cleanroom_dir)
                if len(rest) >= 2 and rest[0] == "-c":
                    bootstrap = f"import sys; sys.path.insert(0, {cr_str!r}); {rest[1]}"
                    exec_args: list[str] = [sys.executable, "-I", "-B", "-c", bootstrap] + rest[2:]
                elif len(rest) >= 2 and rest[0] == "-m":
                    mod_name = rest[1]
                    mod_argv = [mod_name] + rest[2:]
                    bootstrap = (
                        f"import runpy, sys; sys.path.insert(0, {cr_str!r}); "
                        f"sys.argv = {mod_argv!r}; "
                        f"runpy.run_module({mod_name!r}, run_name='__main__', alter_sys=True)"
                    )
                    exec_args = [sys.executable, "-I", "-B", "-c", bootstrap]
                elif rest and not rest[0].startswith("-"):
                    script_target = rest[0]
                    bootstrap = (
                        f"import runpy, sys; sys.path.insert(0, {cr_str!r}); "
                        f"sys.argv = {rest!r}; "
                        f"runpy.run_path({script_target!r}, run_name='__main__')"
                    )
                    exec_args = [sys.executable, "-I", "-B", "-c", bootstrap]
                else:
                    exec_args = [sys.executable, "-I", "-B"] + rest
                use_shell = False
            else:
                exec_args = tokens
                use_shell = False

            try:
                proc = subprocess.run(
                    exec_args,
                    cwd=str(cleanroom_dir),
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=timeout,
                    shell=use_shell,
                    check=False,
                )
                t_entry = {
                    "command": cmd_str,
                    "returncode": proc.returncode,
                    "stdout": proc.stdout,
                    "stderr": proc.stderr,
                    "timed_out": False,
                }
                test_results.append(t_entry)
                if proc.returncode != 0:
                    tail = (proc.stderr or proc.stdout).strip()[-400:]
                    errors.append(
                        f"[TEST_CMD_FAILED] Command {cmd_str!r} exited with code {proc.returncode}: {tail}"
                    )
            except subprocess.TimeoutExpired as exc:
                test_results.append(
                    {
                        "command": cmd_str,
                        "returncode": -1,
                        "stdout": (exc.stdout or "") if isinstance(exc.stdout, str) else "",
                        "stderr": (exc.stderr or "") if isinstance(exc.stderr, str) else "",
                        "timed_out": True,
                    }
                )
                errors.append(f"[TEST_CMD_TIMEOUT] Command {cmd_str!r} timed out after {timeout}s.")
            except OSError as exc:
                test_results.append(
                    {
                        "command": cmd_str,
                        "returncode": -1,
                        "stdout": "",
                        "stderr": str(exc),
                        "timed_out": False,
                    }
                )
                errors.append(f"[TEST_CMD_FAILED] Command {cmd_str!r} failed to execute: {exc}")

    result["passed"] = len(errors) == 0
    return result


audit_verify_deliverable = extract_and_verify_polyglot_deliverable

TS_PLACEHOLDER_RE = re.compile(r"__ZSTR_(\d+)__")
TS_FROM_RE = re.compile(r"""\bfrom\s*["']([^"']+)["']""")
TS_SIDE_EFFECT_IMPORT_RE = re.compile(r"""\bimport\s*["']([^"']+)["']""")
TS_DYNAMIC_IMPORT_RE = re.compile(r"""\bimport\s*\(\s*["']([^"']+)["']\s*\)""")
TS_REQUIRE_RE = re.compile(r"""\brequire\s*\(\s*["']([^"']+)["']\s*\)""")
LUA_PLACEHOLDER_RE = re.compile(r"__LSTR_(\d+)__")
LUA_STR_CALL_RE = re.compile(r'\b(?:require|dofile|loadfile)\s*(?:\(\s*)?"(__LSTR_\d+__)"')
LUA_CALL_OPEN_RE = re.compile(r"\brequire\s*\(")
ROBLOX_SERVICE_ROOTS = frozenset(
    {
        "replicatedstorage",
        "serverscriptservice",
        "serverstorage",
        "replicatedfirst",
        "starterplayer",
        "starterplayerscripts",
        "startercharacterscripts",
        "startergui",
        "starterpack",
        "workspace",
    }
)
PY_DYNAMIC_IMPORT_RE = re.compile(
    r"""\b(?:import_module|__import__)\s*\(\s*["'](\.+[A-Za-z0-9_.]*|[A-Za-z0-9_.]+)["']"""
)
PY_FALLBACK_IMPORT_RE = re.compile(
    r"^\s*(?:from\s+([A-Za-z0-9_.]+)\s+import|import\s+([A-Za-z0-9_.]+))",
    re.MULTILINE,
)
TS_REGEX_PRECEDERS = frozenset(
    {
        "",
        "(",
        ",",
        "=",
        ":",
        "[",
        "!",
        "&",
        "|",
        "?",
        "{",
        "}",
        ";",
        "+",
        "-",
        "~",
        "*",
        "%",
        "^",
        "<",
        ">",
        "return",
        "throw",
        "case",
        "typeof",
        "void",
        "delete",
        "in",
        "of",
        "instanceof",
        "new",
        "yield",
        "await",
    }
)


def normalize_repo_path(raw: str) -> str:
    cleaned = raw.strip().strip("`\"'").replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.strip("/")


def _is_non_production_file(rel_posix: str) -> bool:
    parts = rel_posix.split("/")
    for directory in parts[:-1]:
        if directory.lower() in NON_PROD_DIR_NAMES:
            return True
    filename = parts[-1].lower()
    if filename == "conftest.py":
        return True
    for ext in (".py", ".luau", ".lua", ".rs", ".go", ".sql", ".lean"):
        if filename.endswith(ext):
            stem = filename[: -len(ext)]
            if (
                stem.startswith("test_")
                or stem.endswith("_test")
                or stem.startswith("spec_")
                or stem.endswith("_spec")
                or stem.startswith("bench_")
                or stem.endswith("_bench")
                or stem.startswith("benchmark_")
                or stem.endswith("_benchmark")
            ):
                return True
    for marker in (".test.", ".spec.", ".bench.", ".benchmark."):
        if marker in filename:
            return True
    return False


def _tokenize_ts_source(source: str) -> tuple[str, list[str]]:
    out: list[str] = []
    string_pool: list[str] = []
    brace_stack: list[str] = []
    last_sig_token = ""
    i = 0
    n = len(source)

    while i < n:
        ch = source[i]
        if ch.isspace():
            out.append(ch)
            i += 1
            continue
        if source.startswith("//", i):
            nl = source.find("\n", i + 2)
            i = n if nl == -1 else nl
            out.append(" ")
            continue
        if source.startswith("/*", i):
            end = source.find("*/", i + 2)
            i = n if end == -1 else end + 2
            out.append(" ")
            continue
        if ch in ('"', "'"):
            quote = ch
            i += 1
            chars: list[str] = []
            while i < n:
                if source[i] == "\\" and i + 1 < n:
                    chars.append(source[i + 1])
                    i += 2
                elif source[i] == quote:
                    i += 1
                    break
                elif source[i] == "\n":
                    break
                else:
                    chars.append(source[i])
                    i += 1
            idx = len(string_pool)
            string_pool.append("".join(chars))
            out.append(f'"__ZSTR_{idx}__"')
            last_sig_token = "__STR__"
            continue
        if ch == "`":
            i += 1
            chars = []
            has_interp = False
            while i < n:
                if source[i] == "\\" and i + 1 < n:
                    chars.append(source[i + 1])
                    i += 2
                elif source.startswith("${", i):
                    has_interp = True
                    brace_stack.append("tpl")
                    out.append(" ( ")
                    last_sig_token = "("
                    i += 2
                    break
                elif source[i] == "`":
                    i += 1
                    if not has_interp:
                        idx = len(string_pool)
                        string_pool.append("".join(chars))
                        out.append(f'"__ZSTR_{idx}__"')
                    else:
                        out.append('""')
                    last_sig_token = "__STR__"
                    break
                else:
                    chars.append(source[i])
                    i += 1
            continue
        if ch == "{":
            brace_stack.append("code")
            out.append("{")
            last_sig_token = "{"
            i += 1
            continue
        if ch == "}":
            if brace_stack and brace_stack[-1] == "tpl":
                brace_stack.pop()
                out.append(" ) ")
                i += 1
                while i < n:
                    if source[i] == "\\" and i + 1 < n:
                        i += 2
                    elif source.startswith("${", i):
                        brace_stack.append("tpl")
                        out.append(" ( ")
                        last_sig_token = "("
                        i += 2
                        break
                    elif source[i] == "`":
                        i += 1
                        out.append('""')
                        last_sig_token = "__STR__"
                        break
                    else:
                        i += 1
            else:
                if brace_stack:
                    brace_stack.pop()
                out.append("}")
                last_sig_token = "}"
                i += 1
            continue
        if ch == "/":
            if last_sig_token in TS_REGEX_PRECEDERS:
                j = i + 1
                in_class = False
                matched_regex = False
                while j < n and source[j] != "\n":
                    if source[j] == "\\" and j + 1 < n:
                        j += 2
                    elif source[j] == "[":
                        in_class = True
                        j += 1
                    elif source[j] == "]":
                        in_class = False
                        j += 1
                    elif source[j] == "/" and not in_class:
                        j += 1
                        while j < n and source[j].isalpha():
                            j += 1
                        out.append(" __REGEX__ ")
                        last_sig_token = "__REGEX__"
                        i = j
                        matched_regex = True
                        break
                    else:
                        j += 1
                if matched_regex:
                    continue
            out.append("/")
            last_sig_token = "/"
            i += 1
            continue
        if ch.isalpha() or ch in ("_", "$"):
            j = i + 1
            while j < n and (source[j].isalnum() or source[j] in ("_", "$")):
                j += 1
            word = source[i:j]
            out.append(word)
            last_sig_token = word
            i = j
            continue
        if ch.isdigit():
            j = i + 1
            while j < n and (source[j].isalnum() or source[j] in (".", "_")):
                j += 1
            out.append(source[i:j])
            last_sig_token = "__NUM__"
            i = j
            continue
        out.append(ch)
        last_sig_token = ch
        i += 1

    return "".join(out), string_pool


def _extract_ts_specifiers(source: str) -> list[str]:
    sanitized, string_pool = _tokenize_ts_source(source)
    specs: list[str] = []
    for regex in (
        TS_FROM_RE,
        TS_SIDE_EFFECT_IMPORT_RE,
        TS_DYNAMIC_IMPORT_RE,
        TS_REQUIRE_RE,
    ):
        for match in regex.finditer(sanitized):
            tok = match.group(1)
            m_idx = TS_PLACEHOLDER_RE.fullmatch(tok)
            if m_idx is not None:
                pool_idx = int(m_idx.group(1))
                if 0 <= pool_idx < len(string_pool):
                    specs.append(string_pool[pool_idx])
    return specs


def _resolve_ts_specifier(
    specifier: str,
    caller_file: Path,
    root_dir: Path,
    src_dir: Path,
    code_files_set: set[Path],
) -> set[Path]:
    matched: set[Path] = set()
    spec = specifier.strip().split("?", 1)[0].split("#", 1)[0]
    if not spec:
        return matched

    candidate_bases: list[Path] = []
    if spec.startswith("."):
        candidate_bases.append((caller_file.parent / spec).resolve())
    elif spec.startswith("@/") or spec.startswith("~/"):
        sub = spec[2:]
        candidate_bases.append((src_dir / sub).resolve())
        candidate_bases.append((root_dir / sub).resolve())
    else:
        candidate_bases.append((src_dir / spec).resolve())
        candidate_bases.append((root_dir / spec).resolve())

    ts_js_try_exts = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")
    ext_remap = {
        ".js": (".ts", ".tsx", ".js", ".jsx"),
        ".jsx": (".tsx", ".jsx"),
        ".mjs": (".mts", ".ts", ".mjs"),
        ".cjs": (".cts", ".ts", ".cjs"),
    }

    for base in candidate_bases:
        if base in code_files_set:
            matched.add(base)
        suffix = base.suffix.lower()
        if suffix in ext_remap:
            stem_path = base.with_suffix("")
            for alt_ext in ext_remap[suffix]:
                cand = Path(f"{stem_path}{alt_ext}").resolve()
                if cand in code_files_set:
                    matched.add(cand)
        for ext in ts_js_try_exts:
            cand = Path(f"{base}{ext}").resolve()
            if cand in code_files_set:
                matched.add(cand)
            idx_cand = (base / f"index{ext}").resolve()
            if idx_cand in code_files_set:
                matched.add(idx_cand)
    return matched

def _match_lua_long_bracket(source: str, pos: int) -> tuple[int, int] | None:
    n = len(source)
    if pos >= n or source[pos] != "[":
        return None
    j = pos + 1
    while j < n and source[j] == "=":
        j += 1
    if j < n and source[j] == "[":
        return (j - pos - 1, j + 1)
    return None


def _tokenize_lua_source(source: str) -> tuple[str, list[str]]:
    out: list[str] = []
    string_pool: list[str] = []
    brace_stack: list[str] = []
    i = 0
    n = len(source)

    while i < n:
        ch = source[i]
        if ch.isspace():
            out.append(ch)
            i += 1
            continue
        if source.startswith("--", i):
            lb = _match_lua_long_bracket(source, i + 2)
            if lb is not None:
                eq_count, body_start = lb
                close_seq = "]" + ("=" * eq_count) + "]"
                end_idx = source.find(close_seq, body_start)
                i = n if end_idx == -1 else end_idx + len(close_seq)
            else:
                nl = source.find("\n", i + 2)
                i = n if nl == -1 else nl
            out.append(" ")
            continue
        if ch == "[":
            lb = _match_lua_long_bracket(source, i)
            if lb is not None:
                eq_count, body_start = lb
                close_seq = "]" + ("=" * eq_count) + "]"
                end_idx = source.find(close_seq, body_start)
                if end_idx == -1:
                    raw_val = source[body_start:]
                    i = n
                else:
                    raw_val = source[body_start:end_idx]
                    i = end_idx + len(close_seq)
                if raw_val.startswith("\r\n"):
                    raw_val = raw_val[2:]
                elif raw_val.startswith("\n"):
                    raw_val = raw_val[1:]
                idx = len(string_pool)
                string_pool.append(raw_val)
                out.append(f'"__LSTR_{idx}__"')
                continue
        if ch in ('"', "'"):
            quote = ch
            i += 1
            chars: list[str] = []
            while i < n:
                if source[i] == "\\" and i + 1 < n:
                    chars.append(source[i + 1])
                    i += 2
                elif source[i] == quote:
                    i += 1
                    break
                elif source[i] == "\n":
                    break
                else:
                    chars.append(source[i])
                    i += 1
            idx = len(string_pool)
            string_pool.append("".join(chars))
            out.append(f'"__LSTR_{idx}__"')
            continue
        if ch == "`":
            i += 1
            chars = []
            has_interp = False
            while i < n:
                if source[i] == "\\" and i + 1 < n:
                    chars.append(source[i + 1])
                    i += 2
                elif source[i] == "{":
                    has_interp = True
                    brace_stack.append("tpl")
                    out.append(" ( ")
                    i += 1
                    break
                elif source[i] == "`":
                    i += 1
                    if not has_interp:
                        idx = len(string_pool)
                        string_pool.append("".join(chars))
                        out.append(f'"__LSTR_{idx}__"')
                    else:
                        out.append('""')
                    break
                else:
                    chars.append(source[i])
                    i += 1
            continue
        if ch == "{":
            brace_stack.append("code")
            out.append("{")
            i += 1
            continue
        if ch == "}":
            if brace_stack and brace_stack[-1] == "tpl":
                brace_stack.pop()
                out.append(" ) ")
                i += 1
                while i < n:
                    if source[i] == "\\" and i + 1 < n:
                        i += 2
                    elif source[i] == "{":
                        brace_stack.append("tpl")
                        out.append(" ( ")
                        i += 1
                        break
                    elif source[i] == "`":
                        i += 1
                        out.append('""')
                        break
                    else:
                        i += 1
            else:
                if brace_stack:
                    brace_stack.pop()
                out.append("}")
                i += 1
            continue
        out.append(ch)
        i += 1

    return "".join(out), string_pool


def _probe_lua_base(
    base: Path,
    lua_files_set: set[Path],
    src_dir: Path,
    root_dir: Path,
) -> set[Path]:
    hits: set[Path] = set()
    resolved_base = base.resolve()
    if resolved_base in lua_files_set:
        hits.add(resolved_base)
    for ext in (".luau", ".lua", ".server.luau", ".client.luau", ".server.lua", ".client.lua"):
        cand = Path(f"{resolved_base}{ext}").resolve()
        if cand in lua_files_set:
            hits.add(cand)
    for init_name in ("init.luau", "init.lua"):
        init_cand = (resolved_base / init_name).resolve()
        if init_cand in lua_files_set:
            hits.add(init_cand)
    for anchor in (src_dir, root_dir):
        try:
            rel_parts = resolved_base.relative_to(anchor).parts
        except ValueError:
            continue
        for depth_idx in range(1, len(rel_parts)):
            anc_dir = anchor.joinpath(*rel_parts[:depth_idx])
            for init_name in ("init.luau", "init.lua"):
                inter_init = (anc_dir / init_name).resolve()
                if inter_init in lua_files_set:
                    hits.add(inter_init)
    return hits


def _resolve_lua_string_spec(
    specifier: str,
    caller_file: Path,
    root_dir: Path,
    src_dir: Path,
    lua_files_set: set[Path],
) -> set[Path]:
    matched: set[Path] = set()
    spec = specifier.strip().split("?", 1)[0].split("#", 1)[0]
    if not spec:
        return matched

    is_init_caller = caller_file.name.lower() in {
        "init.lua",
        "init.luau",
        "init.server.lua",
        "init.server.luau",
        "init.client.lua",
        "init.client.luau",
    }
    candidate_bases: list[Path] = []
    norm_slash = spec.replace("\\", "/")

    if norm_slash.startswith("./") or norm_slash.startswith("../") or norm_slash in {".", ".."}:
        candidate_bases.append((caller_file.parent / norm_slash).resolve())
    elif norm_slash == "@self" or norm_slash.startswith("@self/"):
        sub = norm_slash[6:] if norm_slash.startswith("@self/") else ""
        candidate_bases.append((caller_file.parent / sub).resolve())
        if not is_init_caller:
            candidate_bases.append((caller_file.with_suffix("") / sub).resolve())
    elif norm_slash.startswith("@/") or norm_slash.startswith("~/"):
        sub = norm_slash[2:]
        candidate_bases.append((src_dir / sub).resolve())
        candidate_bases.append((root_dir / sub).resolve())
    elif norm_slash.startswith("@"):
        parts = [p for p in norm_slash[1:].split("/") if p]
        if parts:
            candidate_bases.append(src_dir.joinpath(*parts).resolve())
            candidate_bases.append(root_dir.joinpath(*parts).resolve())
            if len(parts) >= 2:
                sub_parts = parts[1:]
                candidate_bases.append(src_dir.joinpath(*sub_parts).resolve())
                candidate_bases.append(root_dir.joinpath(*sub_parts).resolve())
                if sub_parts[0].lower() in ROBLOX_SERVICE_ROOTS and len(sub_parts) >= 2:
                    candidate_bases.append(src_dir.joinpath(*sub_parts[1:]).resolve())
                    candidate_bases.append(root_dir.joinpath(*sub_parts[1:]).resolve())
    else:
        candidate_bases.append((caller_file.parent / norm_slash).resolve())
        candidate_bases.append((src_dir / norm_slash).resolve())
        candidate_bases.append((root_dir / norm_slash).resolve())
        if "." in norm_slash and not norm_slash.lower().endswith((".lua", ".luau")):
            dotted_slash = norm_slash.replace(".", "/")
            candidate_bases.append((caller_file.parent / dotted_slash).resolve())
            candidate_bases.append((src_dir / dotted_slash).resolve())
            candidate_bases.append((root_dir / dotted_slash).resolve())

    for base in candidate_bases:
        matched.update(_probe_lua_base(base, lua_files_set, src_dir, root_dir))
    return matched


def _resolve_lua_instance_expr(
    expr: str,
    string_pool: list[str],
    caller_file: Path,
    root_dir: Path,
    src_dir: Path,
    lua_files_set: set[Path],
) -> set[Path]:
    matched: set[Path] = set()
    cleaned = expr.strip()
    if not cleaned or LUA_PLACEHOLDER_RE.fullmatch(cleaned.strip('"')):
        return matched

    def _sub_method(m: re.Match[str]) -> str:
        p_idx = int(m.group(1))
        if 0 <= p_idx < len(string_pool):
            return f".{string_pool[p_idx].strip()}"
        return ""

    normalized = re.sub(
        r'\s*:\s*(?:GetService|WaitForChild|FindFirstChild)\s*\(\s*"__LSTR_(\d+)__"[^)]*\)',
        _sub_method,
        cleaned,
    )
    normalized = re.sub(
        r'\s*\[\s*"__LSTR_(\d+)__"\s*\]',
        _sub_method,
        normalized,
    )
    tokens = [t.strip() for t in normalized.split(".") if t.strip()]
    if not tokens or not all(re.fullmatch(r"[A-Za-z0-9_-]+", t) for t in tokens):
        return matched

    is_init_caller = caller_file.name.lower() in {
        "init.lua",
        "init.luau",
        "init.server.lua",
        "init.server.luau",
        "init.client.lua",
        "init.client.luau",
    }
    if tokens[0] == "script":
        start_modes = [(caller_file.parent, False), (caller_file, True)] if is_init_caller else [(caller_file, True)]
        for start_cur, start_self in start_modes:
            cur: Path = start_cur
            at_file_self = start_self
            for seg in tokens[1:]:
                if seg == "Parent":
                    cur = cur.parent
                    at_file_self = False
                else:
                    if at_file_self:
                        cur = cur.with_suffix("") / seg
                        at_file_self = False
                    else:
                        cur = cur / seg
            matched.update(_probe_lua_base(cur, lua_files_set, src_dir, root_dir))
        return matched

    chain = tokens[1:] if tokens[0] == "game" else tokens
    if not chain:
        return matched
    chain_variants: list[list[str]] = [chain]
    if chain[0].lower() in ROBLOX_SERVICE_ROOTS and len(chain) >= 2:
        chain_variants.append(chain[1:])
    for c_parts in chain_variants:
        matched.update(
            _probe_lua_base(src_dir.joinpath(*c_parts), lua_files_set, src_dir, root_dir)
        )
        matched.update(
            _probe_lua_base(root_dir.joinpath(*c_parts), lua_files_set, src_dir, root_dir)
        )
    return matched


def _extract_lua_references(
    caller_file: Path,
    source: str,
    root_dir: Path,
    src_dir: Path,
    lua_files_set: set[Path],
) -> set[Path]:
    refs: set[Path] = set()
    sanitized, string_pool = _tokenize_lua_source(source)
    for match in LUA_STR_CALL_RE.finditer(sanitized):
        m_idx = LUA_PLACEHOLDER_RE.fullmatch(match.group(1))
        if m_idx is not None:
            pool_idx = int(m_idx.group(1))
            if 0 <= pool_idx < len(string_pool):
                refs.update(
                    _resolve_lua_string_spec(
                        string_pool[pool_idx],
                        caller_file,
                        root_dir,
                        src_dir,
                        lua_files_set,
                    )
                )
    for call_match in LUA_CALL_OPEN_RE.finditer(sanitized):
        start_inner = call_match.end()
        depth = 1
        j = start_inner
        n = len(sanitized)
        while j < n and depth > 0:
            if sanitized[j] == "(":
                depth += 1
            elif sanitized[j] == ")":
                depth -= 1
            j += 1
        if depth == 0:
            inner_expr = sanitized[start_inner : j - 1].strip()
            refs.update(
                _resolve_lua_instance_expr(
                    inner_expr,
                    string_pool,
                    caller_file,
                    root_dir,
                    src_dir,
                    lua_files_set,
                )
            )
    return refs

def _resolve_py_dotted(
    dotted: str, module_index: dict[str, set[Path]]
) -> set[Path]:
    hits: set[Path] = set()
    parts = [p for p in dotted.split(".") if p]
    for i in range(len(parts), 0, -1):
        prefix = ".".join(parts[:i])
        if prefix in module_index:
            hits.update(module_index[prefix])
    return hits


def _collect_py_used_identifiers(tree: ast.Module) -> tuple[set[str], dict[str, set[str]], set[str]]:
    """Collect all referenced identifiers, root.attr chains, and __all__ export names in a Python AST."""
    used_names: set[str] = set()
    root_attrs: dict[str, set[str]] = {}
    bare_roots: set[str] = set()

    def _scan_string_annotation(ann_str: str) -> None:
        for tok in re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", ann_str):
            used_names.add(tok)
            bare_roots.add(tok)

    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Load, ast.Del)):
            used_names.add(node.id)
        elif isinstance(node, ast.Attribute) and isinstance(node.ctx, (ast.Load, ast.Del)):
            cur: ast.AST = node
            chain: list[str] = []
            while isinstance(cur, ast.Attribute):
                chain.append(cur.attr)
                cur = cur.value
            if isinstance(cur, ast.Name) and isinstance(cur.ctx, (ast.Load, ast.Del)):
                chain.reverse()
                if chain:
                    root_attrs.setdefault(cur.id, set()).add(chain[0])
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for arg in (
                list(node.args.posonlyargs)
                + list(node.args.args)
                + list(node.args.kwonlyargs)
                + ([node.args.vararg] if node.args.vararg else [])
                + ([node.args.kwarg] if node.args.kwarg else [])
            ):
                if arg.annotation and isinstance(arg.annotation, ast.Constant) and isinstance(arg.annotation.value, str):
                    _scan_string_annotation(arg.annotation.value)
            if node.returns and isinstance(node.returns, ast.Constant) and isinstance(node.returns.value, str):
                _scan_string_annotation(node.returns.value)
        elif isinstance(node, ast.AnnAssign):
            if isinstance(node.annotation, ast.Constant) and isinstance(node.annotation.value, str):
                _scan_string_annotation(node.annotation.value)
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id == "__all__":
                    if isinstance(node.value, (ast.List, ast.Tuple, ast.Set)):
                        for elt in node.value.elts:
                            if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                                used_names.add(elt.value)
                                bare_roots.add(elt.value)
        elif isinstance(node, ast.AugAssign):
            if isinstance(node.target, ast.Name) and node.target.id == "__all__":
                if isinstance(node.value, (ast.List, ast.Tuple, ast.Set)):
                    for elt in node.value.elts:
                        if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                            used_names.add(elt.value)
                            bare_roots.add(elt.value)

    parent_map: dict[int, ast.AST] = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parent_map[id(child)] = parent
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Load, ast.Del)):
            p = parent_map.get(id(node))
            if not (isinstance(p, ast.Attribute) and p.value is node):
                bare_roots.add(node.id)

    return used_names, root_attrs, bare_roots


def _extract_py_references(
    caller_file: Path,
    source: str,
    module_index: dict[str, set[Path]],
    py_files_set: set[Path],
    *,
    unused_import_warnings: list[str] | None = None,
    unused_imports_out: list[dict[str, Any]] | None = None,
    rel_caller_posix: str | None = None,
) -> set[Path]:
    refs: set[Path] = set()
    caller_label = rel_caller_posix or caller_file.name
    is_init_barrel = caller_file.name == "__init__.py"

    def collect_fs_base(base_dir: Path, rel_parts: list[str]) -> set[Path]:
        local_hits: set[Path] = set()
        base_init = (base_dir / "__init__.py").resolve()
        if base_init in py_files_set:
            local_hits.add(base_init)
        for depth_idx in range(1, len(rel_parts)):
            inter_init = (
                base_dir.joinpath(*rel_parts[:depth_idx]) / "__init__.py"
            ).resolve()
            if inter_init in py_files_set:
                local_hits.add(inter_init)
        target_base = base_dir.joinpath(*rel_parts) if rel_parts else base_dir
        mod_file = Path(f"{target_base}.py").resolve()
        if mod_file in py_files_set:
            local_hits.add(mod_file)
        pkg_init = (target_base / "__init__.py").resolve()
        if pkg_init in py_files_set:
            local_hits.add(pkg_init)
        return local_hits

    def resolve_relative_spec(
        raw_spec: str, *, anchor_is_module_name: bool = False, explicit_pkg: str | None = None
    ) -> set[Path]:
        local_hits: set[Path] = set()
        dots = len(raw_spec) - len(raw_spec.lstrip("."))
        rem_parts = [p for p in raw_spec[dots:].split(".") if p]
        if explicit_pkg:
            pkg_parts = [p for p in explicit_pkg.split(".") if p]
            climb = dots - 1
            if climb <= len(pkg_parts):
                base_parts = pkg_parts[: len(pkg_parts) - climb] if climb > 0 else pkg_parts
                combined = ".".join(base_parts + rem_parts)
                if combined:
                    local_hits.update(_resolve_py_dotted(combined, module_index))
        anc = caller_file if (anchor_is_module_name and caller_file.name != "__init__.py") else caller_file.parent
        valid_anc = True
        for _ in range(dots - 1):
            if anc.parent == anc:
                valid_anc = False
                break
            anc = anc.parent
        if valid_anc:
            local_hits.update(collect_fs_base(anc, rem_parts))
        return local_hits

    parsed_ast = False
    try:
        tree = ast.parse(source, filename=str(caller_file))
        parsed_ast = True
        used_names, root_attrs, bare_roots = _collect_py_used_identifiers(tree)

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    cand_targets = set(_resolve_py_dotted(alias.name, module_index))
                    cand_targets.update(collect_fs_base(caller_file.parent, alias.name.split(".")))
                    cand_targets.discard(caller_file)
                    if alias.asname:
                        bound_id = alias.asname
                        is_used = is_init_barrel or (bound_id in used_names)
                    else:
                        parts = alias.name.split(".")
                        bound_id = parts[0]
                        if is_init_barrel:
                            is_used = True
                        elif bound_id not in used_names:
                            is_used = False
                        elif len(parts) == 1:
                            is_used = True
                        else:
                            second = parts[1]
                            is_used = (bound_id in bare_roots) or (second in root_attrs.get(bound_id, set()))
                    if is_used:
                        refs.update(cand_targets)
                    else:
                        msg = (
                            f"[UNUSED_IMPORT_IGNORED] {caller_label}:{node.lineno}: "
                            f"unused import '{alias.name}' (bound as '{bound_id}') ignored during dependency graph construction."
                        )
                        if unused_import_warnings is not None:
                            unused_import_warnings.append(msg)
                        if unused_imports_out is not None:
                            unused_imports_out.append(
                                {
                                    "file": caller_label,
                                    "line": node.lineno,
                                    "imported": alias.name,
                                    "bound_name": bound_id,
                                }
                            )
            elif isinstance(node, ast.ImportFrom):
                if node.module == "__future__":
                    continue
                for alias in node.names:
                    cand_targets = set()
                    if node.level and node.level > 0:
                        anc = caller_file.parent
                        valid_anc = True
                        for _ in range(node.level - 1):
                            if anc.parent == anc:
                                valid_anc = False
                                break
                            anc = anc.parent
                        if valid_anc:
                            mod_parts = node.module.split(".") if node.module else []
                            if mod_parts:
                                cand_targets.update(collect_fs_base(anc, mod_parts))
                            if alias.name != "*":
                                cand_targets.update(collect_fs_base(anc, mod_parts + [alias.name]))
                    else:
                        if node.module:
                            cand_targets.update(_resolve_py_dotted(node.module, module_index))
                            cand_targets.update(collect_fs_base(caller_file.parent, node.module.split(".")))
                            if alias.name != "*":
                                cand_targets.update(
                                    _resolve_py_dotted(f"{node.module}.{alias.name}", module_index)
                                )
                                cand_targets.update(
                                    collect_fs_base(
                                        caller_file.parent,
                                        node.module.split(".") + [alias.name],
                                    )
                                )
                    cand_targets.discard(caller_file)
                    if alias.name == "*":
                        refs.update(cand_targets)
                        continue
                    bound_id = alias.asname or alias.name
                    is_used = is_init_barrel or (bound_id in used_names)
                    if is_used:
                        refs.update(cand_targets)
                    else:
                        mod_prefix = ("." * (node.level or 0)) + (node.module or "")
                        full_imp = f"{mod_prefix}.{alias.name}" if mod_prefix else alias.name
                        msg = (
                            f"[UNUSED_IMPORT_IGNORED] {caller_label}:{node.lineno}: "
                            f"unused from-import '{full_imp}' (bound as '{bound_id}') ignored during dependency graph construction."
                        )
                        if unused_import_warnings is not None:
                            unused_import_warnings.append(msg)
                        if unused_imports_out is not None:
                            unused_imports_out.append(
                                {
                                    "file": caller_label,
                                    "line": node.lineno,
                                    "imported": full_imp,
                                    "bound_name": bound_id,
                                }
                            )
            elif isinstance(node, ast.Call):
                fn_name = None
                if isinstance(node.func, ast.Name):
                    fn_name = node.func.id
                elif isinstance(node.func, ast.Attribute):
                    fn_name = node.func.attr
                if fn_name in ("import_module", "__import__") and node.args:
                    arg0 = node.args[0]
                    if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str):
                        mod_str = arg0.value.strip()
                        pkg_arg = node.args[1] if len(node.args) >= 2 else None
                        for kw in node.keywords:
                            if kw.arg == "package":
                                pkg_arg = kw.value
                        if mod_str.startswith("."):
                            is_dunder_name = (
                                isinstance(pkg_arg, ast.Name) and pkg_arg.id == "__name__"
                            )
                            explicit_pkg = (
                                pkg_arg.value
                                if isinstance(pkg_arg, ast.Constant)
                                and isinstance(pkg_arg.value, str)
                                else None
                            )
                            refs.update(
                                resolve_relative_spec(
                                    mod_str,
                                    anchor_is_module_name=is_dunder_name,
                                    explicit_pkg=explicit_pkg,
                                )
                            )
                        elif mod_str:
                            refs.update(_resolve_py_dotted(mod_str, module_index))
                            refs.update(collect_fs_base(caller_file.parent, mod_str.split(".")))
    except SyntaxError:
        for match in PY_FALLBACK_IMPORT_RE.finditer(source):
            mod = match.group(1) or match.group(2)
            if mod:
                refs.update(_resolve_py_dotted(mod, module_index))

    if not parsed_ast:
        for match in PY_DYNAMIC_IMPORT_RE.finditer(source):
            dyn_spec = match.group(1)
            if dyn_spec.startswith("."):
                refs.update(resolve_relative_spec(dyn_spec))
            else:
                refs.update(_resolve_py_dotted(dyn_spec, module_index))

    return refs

_RS_COMMENT_RE = re.compile(r"//[^\n]*|/\*.*?\*/", re.DOTALL)
_RS_PATH_MOD_RE = re.compile(
    r'#\[\s*path\s*=\s*"([^"]+)"\s*\]\s*(?:pub(?:\([^)]*\))?\s+)?mod\s+([A-Za-z_][A-Za-z0-9_]*)\s*;'
)
_RS_MOD_DECL_RE = re.compile(r"\b(?:pub(?:\([^)]*\))?\s+)?mod\s+([A-Za-z_][A-Za-z0-9_]*)\s*;")
_RS_USE_PATH_RE = re.compile(
    r"\b(?:use\s+)?((?:crate|super|self)(?:::[A-Za-z_][A-Za-z0-9_]*)+)"
)
_RS_INCLUDE_RE = re.compile(r'\binclude(?:_str|_bytes)?!\s*\(\s*"([^"]+)"\s*\)')


def _extract_rust_references(
    caller_file: Path,
    source: str,
    root_dir: Path,
    src_dir: Path,
    rs_files_set: set[Path],
) -> set[Path]:
    refs: set[Path] = set()
    cleaned = _RS_COMMENT_RE.sub(" ", source)
    is_mod_root = caller_file.name in {"lib.rs", "main.rs", "mod.rs"}

    for m_path in _RS_PATH_MOD_RE.finditer(cleaned):
        rel_str = m_path.group(1).strip()
        base_dir = caller_file.parent if is_mod_root else caller_file.with_suffix("")
        for cand in (
            (caller_file.parent / rel_str).resolve(),
            (base_dir / rel_str).resolve(),
        ):
            if cand in rs_files_set:
                refs.add(cand)

    for m_mod in _RS_MOD_DECL_RE.finditer(cleaned):
        mod_name = m_mod.group(1)
        search_dirs = [caller_file.parent]
        if not is_mod_root:
            search_dirs.insert(0, caller_file.with_suffix(""))
        for sdir in search_dirs:
            for cand in (
                (sdir / f"{mod_name}.rs").resolve(),
                (sdir / mod_name / "mod.rs").resolve(),
            ):
                if cand in rs_files_set:
                    refs.add(cand)

    for m_inc in _RS_INCLUDE_RE.finditer(cleaned):
        inc_rel = m_inc.group(1).strip()
        cand = (caller_file.parent / inc_rel).resolve()
        if cand in rs_files_set:
            refs.add(cand)

    for m_use in _RS_USE_PATH_RE.finditer(cleaned):
        raw_chain = m_use.group(1)
        segs = [s for s in raw_chain.split("::") if s]
        if not segs:
            continue
        head = segs[0]
        tail = segs[1:]
        if head == "crate":
            anchors = [src_dir, root_dir, caller_file.parent]
        elif head == "self":
            anchors = [caller_file.parent if is_mod_root else caller_file.with_suffix(""), caller_file.parent]
        else:
            anc = caller_file.parent if is_mod_root else caller_file.with_suffix("")
            while tail and head == "super":
                anc = anc.parent
                if tail and tail[0] == "super":
                    head = tail.pop(0)
                else:
                    break
            anchors = [anc, caller_file.parent.parent]
        for anchor in anchors:
            for depth in range(1, len(tail) + 1):
                sub = tail[:depth]
                for cand in (
                    anchor.joinpath(*sub).with_suffix(".rs").resolve(),
                    (anchor.joinpath(*sub) / "mod.rs").resolve(),
                ):
                    if cand in rs_files_set:
                        refs.add(cand)

    return refs


_GO_SINGLE_IMPORT_RE = re.compile(r'\bimport\s+(?:[A-Za-z0-9_.]+\s+)?"([^"]+)"')
_GO_BLOCK_IMPORT_RE = re.compile(r"\bimport\s*\((.*?)\)", re.DOTALL)
_GO_QUOTED_STR_RE = re.compile(r'"([^"]+)"')
_GO_PKG_DECL_RE = re.compile(r"^\s*package\s+([A-Za-z_][A-Za-z0-9_]*)\b", re.MULTILINE)
_GO_TOP_DEF_RE = re.compile(
    r"^\s*(?:func\s+(?:\([^)]*\)\s*)?|type\s+|var\s+|const\s+)([A-Za-z_][A-Za-z0-9_]*)\b",
    re.MULTILINE,
)


def _extract_go_references(
    caller_file: Path,
    source: str,
    root_dir: Path,
    src_dir: Path,
    go_files_set: set[Path],
    go_sibling_defs: dict[Path, tuple[str, set[str]]],
) -> set[Path]:
    refs: set[Path] = set()
    cleaned = _RS_COMMENT_RE.sub(" ", source)
    import_specs: list[str] = []
    for m in _GO_SINGLE_IMPORT_RE.finditer(cleaned):
        import_specs.append(m.group(1).strip())
    for m_blk in _GO_BLOCK_IMPORT_RE.finditer(cleaned):
        for m_str in _GO_QUOTED_STR_RE.finditer(m_blk.group(1)):
            import_specs.append(m_str.group(1).strip())

    for spec in import_specs:
        if not spec:
            continue
        norm_spec = spec.replace("\\", "/").strip("/")
        cand_dirs: list[Path] = []
        if norm_spec.startswith("."):
            cand_dirs.append((caller_file.parent / norm_spec).resolve())
        else:
            parts = [p for p in norm_spec.split("/") if p]
            for i in range(len(parts)):
                suffix_parts = parts[i:]
                cand_dirs.append(src_dir.joinpath(*suffix_parts).resolve())
                cand_dirs.append(root_dir.joinpath(*suffix_parts).resolve())
                cand_dirs.append(caller_file.parent.joinpath(*suffix_parts).resolve())
        for cdir in cand_dirs:
            for gfile in go_files_set:
                if gfile.parent == cdir and not _is_non_production_file(gfile.name):
                    refs.add(gfile)
                elif gfile == cdir.with_suffix(".go"):
                    refs.add(gfile)

    caller_info = go_sibling_defs.get(caller_file)
    if caller_info is not None:
        caller_pkg, _ = caller_info
        caller_tokens = set(re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", cleaned))
        for sib_file, (sib_pkg, sib_defs) in go_sibling_defs.items():
            if sib_file != caller_file and sib_file.parent == caller_file.parent and sib_pkg == caller_pkg:
                if sib_defs and caller_tokens.intersection(sib_defs):
                    refs.add(sib_file)

    return refs


_SQL_COMMENT_RE = re.compile(r"--[^\n]*|/\*.*?\*/", re.DOTALL)
_SQL_INCLUDE_RE = re.compile(
    r"(?:^|\n)\s*(?:\\i(?:r)?|SOURCE|\.read|@@?)\s+['\"]?([A-Za-z0-9_./\\-]+\.sql)['\"]?",
    re.IGNORECASE,
)
_SQL_CREATE_OBJ_RE = re.compile(
    r"\bCREATE\s+(?:OR\s+REPLACE\s+)?(?:TEMP(?:ORARY)?\s+|MATERIALIZED\s+)?"
    r"(?:TABLE|VIEW|FUNCTION|PROCEDURE|TYPE|TRIGGER)\s+(?:IF\s+NOT\s+EXISTS\s+)?"
    r'([A-Za-z0-9_."`\[\]]+)',
    re.IGNORECASE,
)
_SQL_REF_OBJ_RE = re.compile(
    r'\b(?:FROM|JOIN|INTO|UPDATE|REFERENCES|TABLE|CALL|EXEC(?:UTE)?\s+PROCEDURE)\s+([A-Za-z0-9_."`\[\]]+)',
    re.IGNORECASE,
)


def _normalize_sql_ident(raw: str) -> str:
    cleaned = raw.strip().strip('"`[]').lower()
    if "." in cleaned:
        return cleaned.split(".")[-1].strip('"`[]')
    return cleaned


def _extract_sql_defined_objects(source: str) -> set[str]:
    cleaned = _SQL_COMMENT_RE.sub(" ", source)
    objs: set[str] = set()
    for m in _SQL_CREATE_OBJ_RE.finditer(cleaned):
        ident = _normalize_sql_ident(m.group(1))
        if ident and ident not in {"if", "select", "as", "set"}:
            objs.add(ident)
    return objs


def _extract_sql_references(
    caller_file: Path,
    source: str,
    root_dir: Path,
    src_dir: Path,
    sql_files_set: set[Path],
    sql_object_index: dict[str, set[Path]],
) -> set[Path]:
    refs: set[Path] = set()
    for m_inc in _SQL_INCLUDE_RE.finditer(source):
        rel = m_inc.group(1).strip().replace("\\", "/")
        for anchor in (caller_file.parent, src_dir, root_dir):
            cand = (anchor / rel).resolve()
            if cand in sql_files_set:
                refs.add(cand)
    cleaned = _SQL_COMMENT_RE.sub(" ", source)
    for m_ref in _SQL_REF_OBJ_RE.finditer(cleaned):
        ident = _normalize_sql_ident(m_ref.group(1))
        if ident in sql_object_index:
            refs.update(sql_object_index[ident])
    for obj_name, providers in sql_object_index.items():
        if re.search(rf"\b{re.escape(obj_name)}\s*\(", cleaned, re.IGNORECASE):
            refs.update(providers)
    return refs


_LEAN_IMPORT_RE = re.compile(r"^\s*import\s+([A-Za-z0-9_.'\s]+)$", re.MULTILINE)


def _strip_lean_comments(source: str) -> str:
    text = source
    while "/-" in text and "-/" in text:
        nxt = re.sub(r"/-(?:(?!/\-).)*?-/", " ", text, flags=re.DOTALL)
        if nxt == text:
            break
        text = nxt
    return re.sub(r"--[^\n]*", " ", text)


def _extract_lean_references(
    caller_file: Path,
    source: str,
    root_dir: Path,
    src_dir: Path,
    lean_files_set: set[Path],
) -> set[Path]:
    refs: set[Path] = set()
    cleaned = _strip_lean_comments(source)
    for m in _LEAN_IMPORT_RE.finditer(cleaned):
        tokens = [t.strip() for t in m.group(1).split() if t.strip()]
        for mod_tok in tokens:
            parts = [p for p in mod_tok.split(".") if p]
            if not parts:
                continue
            for i in range(len(parts)):
                sub_parts = parts[i:]
                for anchor in (src_dir, root_dir, caller_file.parent):
                    cand = anchor.joinpath(*sub_parts).with_suffix(".lean").resolve()
                    if cand in lean_files_set:
                        refs.add(cand)
                    for f in lean_files_set:
                        try:
                            rel_parts = f.with_suffix("").relative_to(anchor).parts
                        except ValueError:
                            continue
                        if [p.lower() for p in rel_parts] == [p.lower() for p in sub_parts]:
                            refs.add(f)
    return refs

ENTRYPOINT_STEMS = frozenset(
    {
        "__main__",
        "main",
        "cli",
        "index",
        "app",
        "server",
        "lib",
        "init",
        "schema",
        "seed",
        "up",
    }
)
ENTRYPOINT_FILENAMES = frozenset(
    {
        "__main__.py",
        "main.py",
        "cli.py",
        "app.py",
        "server.py",
        "wsgi.py",
        "asgi.py",
        "index.ts",
        "index.tsx",
        "index.js",
        "index.jsx",
        "index.mts",
        "index.mjs",
        "main.ts",
        "main.tsx",
        "main.js",
        "app.ts",
        "app.tsx",
        "cli.ts",
        "cli.js",
        "server.ts",
        "server.js",
        "lib.rs",
        "main.rs",
        "main.go",
        "init.luau",
        "init.lua",
        "main.luau",
        "main.lua",
        "main.lean",
        "main.sql",
        "schema.sql",
        "init.sql",
        "seed.sql",
    }
)
_PY_MAIN_GUARD_RE = re.compile(
    r"if\s+__name__\s*==\s*['\"]__main__['\"]\s*:",
)
_RS_FN_MAIN_RE = re.compile(r"\bfn\s+main\s*\(")
_GO_FUNC_MAIN_RE = re.compile(r"\bfunc\s+main\s*\(")
_LEAN_DEF_MAIN_RE = re.compile(r"^\s*(?:def|abbrev)\s+main\b", re.MULTILINE)


def _is_detected_entrypoint(fpath: Path, source: str, root_dir: Path, src_dir: Path) -> bool:
    lower_name = fpath.name.lower()
    if lower_name in ENTRYPOINT_FILENAMES:
        return True
    if lower_name.endswith((".server.luau", ".client.luau", ".server.lua", ".client.lua")):
        return True
    stem = fpath.stem.lower()
    if stem in ENTRYPOINT_STEMS:
        return True
    ext = fpath.suffix.lower()
    if ext == ".py":
        if lower_name == "__init__.py":
            return True
        if _PY_MAIN_GUARD_RE.search(source):
            return True
    elif ext == ".rs":
        if _RS_FN_MAIN_RE.search(source):
            return True
    elif ext == ".go":
        if _GO_FUNC_MAIN_RE.search(source):
            return True
    elif ext == ".lean":
        if _LEAN_DEF_MAIN_RE.search(source):
            return True
        if fpath.parent in (root_dir, src_dir) and fpath.stem.lower() == root_dir.name.lower():
            return True
    return False


def _find_unreachable_cycle_islands(
    unreachable: set[Path],
    adj: dict[Path, set[Path]],
) -> list[list[Path]]:
    index_counter = 0
    indices: dict[Path, int] = {}
    lowlink: dict[Path, int] = {}
    stack: list[Path] = []
    on_stack: set[Path] = set()
    islands: list[list[Path]] = []

    def strongconnect(node: Path) -> None:
        nonlocal index_counter
        indices[node] = index_counter
        lowlink[node] = index_counter
        index_counter += 1
        stack.append(node)
        on_stack.add(node)

        for nxt in sorted(adj.get(node, set()), key=lambda p: p.as_posix()):
            if nxt not in unreachable:
                continue
            if nxt not in indices:
                strongconnect(nxt)
                if lowlink[nxt] < lowlink[node]:
                    lowlink[node] = lowlink[nxt]
            elif nxt in on_stack:
                if indices[nxt] < lowlink[node]:
                    lowlink[node] = indices[nxt]

        if lowlink[node] == indices[node]:
            scc: list[Path] = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                scc.append(w)
                if w == node:
                    break
            if len(scc) >= 2:
                islands.append(sorted(scc, key=lambda p: p.as_posix()))

    for u in sorted(unreachable, key=lambda p: p.as_posix()):
        if u not in indices:
            strongconnect(u)

    islands.sort(key=lambda grp: grp[0].as_posix() if grp else "")
    return islands


def analyze_polyglot_reachability_orphans(
    root_dir: Path | str,
    src_arg: str = ".",
    entrypoints: list[str] | None = None,
    *,
    fail_on_empty: bool = False,
    include_test_roots: bool | None = None,
) -> dict[str, Any]:
    root_path = Path(root_dir)
    errors: list[str] = []
    warnings: list[str] = []
    unused_imports: list[dict[str, Any]] = []
    mutual_import_islands: list[list[str]] = []
    entrypoints = list(entrypoints) if entrypoints else []

    root_resolved = root_path.resolve()
    if not root_resolved.is_dir():
        errors.append(f"[INVALID_ROOT] Root directory does not exist: {root_dir}")
        return {
            "ok": False,
            "valid": False,
            "subcommand": "orphans",
            "orphans": [],
            "mutual_import_islands": [],
            "unused_imports": [],
            "entrypoints_used": [],
            "errors": errors,
            "warnings": warnings,
        }

    src_candidate = Path(src_arg)
    src_resolved = (
        src_candidate.resolve()
        if src_candidate.is_absolute()
        else (root_resolved / src_candidate).resolve()
    )
    if not src_resolved.is_dir():
        errors.append(f"[INVALID_SRC] Source directory does not exist: {src_arg}")
        return {
            "ok": False,
            "valid": False,
            "subcommand": "orphans",
            "orphans": [],
            "mutual_import_islands": [],
            "unused_imports": [],
            "entrypoints_used": [],
            "errors": errors,
            "warnings": warnings,
        }

    try:
        src_resolved.relative_to(root_resolved)
    except ValueError:
        errors.append(
            f"[SRC_OUTSIDE_ROOT] Source directory {src_arg!r} resolves outside --root {root_dir}."
        )
        return {
            "ok": False,
            "valid": False,
            "subcommand": "orphans",
            "orphans": [],
            "mutual_import_islands": [],
            "unused_imports": [],
            "entrypoints_used": [],
            "errors": errors,
            "warnings": warnings,
        }

    entry_paths: set[Path] = set()
    entry_norm_strings: set[str] = set()
    for raw_entry in entrypoints:
        norm_e = normalize_repo_path(raw_entry)
        if norm_e:
            entry_norm_strings.add(norm_e)
        ep = Path(raw_entry)
        if ep.is_absolute():
            entry_paths.add(ep.resolve())
        else:
            entry_paths.add((root_resolved / ep).resolve())
            entry_paths.add((src_resolved / ep).resolve())

    all_code_files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root_resolved):
        dirnames[:] = [d for d in sorted(dirnames) if d not in IGNORED_WALK_DIRS]
        for fname in sorted(filenames):
            fpath = (Path(dirpath) / fname).resolve()
            try:
                fpath.relative_to(root_resolved)
            except ValueError:
                continue
            if fpath.suffix.lower() in ALL_CODE_EXTS:
                all_code_files.append(fpath)

    code_files_set = set(all_code_files)
    for ep_cand in sorted(entry_paths, key=lambda p: p.as_posix()):
        if ep_cand.is_file() and ep_cand.suffix.lower() in ALL_CODE_EXTS:
            try:
                ep_cand.relative_to(root_resolved)
            except ValueError:
                continue
            if ep_cand not in code_files_set:
                all_code_files.append(ep_cand)
                code_files_set.add(ep_cand)

    py_files_set = {p for p in all_code_files if p.suffix.lower() in PY_EXTS}
    lua_files_set = {p for p in all_code_files if p.suffix.lower() in LUA_EXTS}
    rs_files_set = {p for p in all_code_files if p.suffix.lower() in RS_EXTS}
    go_files_set = {p for p in all_code_files if p.suffix.lower() in GO_EXTS}
    sql_files_set = {p for p in all_code_files if p.suffix.lower() in SQL_EXTS}
    lean_files_set = {p for p in all_code_files if p.suffix.lower() in LEAN_EXTS}

    py_module_index: dict[str, set[Path]] = {}

    def register_py_basis(file_path: Path, basis: Path) -> None:
        try:
            rel = file_path.relative_to(basis)
        except ValueError:
            return
        parts = list(rel.parts)
        if not parts:
            return
        if parts[-1] == "__init__.py":
            mod_parts = parts[:-1]
        else:
            mod_parts = parts[:-1] + [parts[-1][:-3]]
        if mod_parts:
            dotted = ".".join(mod_parts)
            py_module_index.setdefault(dotted, set()).add(file_path)

    for py_file in py_files_set:
        register_py_basis(py_file, root_resolved)
        register_py_basis(py_file, src_resolved)

    file_sources: dict[Path, str] = {}
    for fpath in all_code_files:
        try:
            file_sources[fpath] = fpath.read_text(encoding="utf-8", errors="replace")
        except OSError:
            file_sources[fpath] = ""

    go_sibling_defs: dict[Path, tuple[str, set[str]]] = {}
    for gfile in go_files_set:
        gsrc = _RS_COMMENT_RE.sub(" ", file_sources.get(gfile, ""))
        m_pkg = _GO_PKG_DECL_RE.search(gsrc)
        pkg_name = m_pkg.group(1) if m_pkg else ""
        defs = {m.group(1) for m in _GO_TOP_DEF_RE.finditer(gsrc) if m.group(1) != "main"}
        go_sibling_defs[gfile] = (pkg_name, defs)

    sql_object_index: dict[str, set[Path]] = {}
    for sfile in sql_files_set:
        for obj_ident in _extract_sql_defined_objects(file_sources.get(sfile, "")):
            sql_object_index.setdefault(obj_ident, set()).add(sfile)

    explicit_entry_files: set[Path] = set()
    detected_entry_files: set[Path] = set()
    test_root_files: set[Path] = set()

    for fpath in all_code_files:
        try:
            rel_to_root = fpath.relative_to(root_resolved).as_posix()
        except ValueError:
            continue
        try:
            rel_to_src = fpath.relative_to(src_resolved).as_posix()
        except ValueError:
            rel_to_src = None

        if (
            fpath in entry_paths
            or rel_to_root in entry_norm_strings
            or (rel_to_src is not None and rel_to_src in entry_norm_strings)
        ):
            explicit_entry_files.add(fpath)

        is_non_prod = _is_non_production_file(rel_to_root) or (
            rel_to_src is not None and _is_non_production_file(rel_to_src)
        )
        if is_non_prod:
            test_root_files.add(fpath)
        elif rel_to_src is not None:
            if _is_detected_entrypoint(fpath, file_sources.get(fpath, ""), root_resolved, src_resolved):
                detected_entry_files.add(fpath)

    if len(entrypoints) > 0:
        active_entry_files = set(explicit_entry_files)
        if include_test_roots is True:
            active_entry_files.update(test_root_files)
    else:
        active_entry_files = set(detected_entry_files)
        if include_test_roots is True or (include_test_roots is None and not active_entry_files):
            active_entry_files.update(test_root_files)

    candidate_modules: list[Path] = []
    for fpath in all_code_files:
        try:
            rel_to_src = fpath.relative_to(src_resolved).as_posix()
            rel_to_root = fpath.relative_to(root_resolved).as_posix()
        except ValueError:
            continue

        lower_name = fpath.name.lower()
        if lower_name.endswith((".d.ts", ".d.mts", ".d.cts")):
            continue
        if fpath.name in {"__init__.py", "__main__.py"} or lower_name in {
            "init.lua",
            "init.luau",
        }:
            continue
        if fpath in active_entry_files:
            continue
        if _is_non_production_file(rel_to_root) or _is_non_production_file(rel_to_src):
            continue
        candidate_modules.append(fpath)

    prod_inbound_callers: dict[Path, set[Path]] = {c: set() for c in candidate_modules}
    adj: dict[Path, set[Path]] = {}

    for caller in all_code_files:
        try:
            rel_root = caller.relative_to(root_resolved).as_posix()
        except ValueError:
            continue
        if caller not in active_entry_files and _is_non_production_file(rel_root):
            continue
        source = file_sources.get(caller, "")

        referenced: set[Path] = set()
        caller_ext = caller.suffix.lower()
        if caller_ext in PY_EXTS:
            referenced = _extract_py_references(
                caller,
                source,
                py_module_index,
                py_files_set,
                unused_import_warnings=warnings,
                unused_imports_out=unused_imports,
                rel_caller_posix=rel_root,
            )
        elif caller_ext in TS_JS_EXTS:
            specs = _extract_ts_specifiers(source)
            for spec in specs:
                referenced.update(
                    _resolve_ts_specifier(
                        spec, caller, root_resolved, src_resolved, code_files_set
                    )
                )
        elif caller_ext in LUA_EXTS:
            referenced = _extract_lua_references(
                caller, source, root_resolved, src_resolved, lua_files_set
            )
        elif caller_ext in RS_EXTS:
            referenced = _extract_rust_references(
                caller, source, root_resolved, src_resolved, rs_files_set
            )
        elif caller_ext in GO_EXTS:
            referenced = _extract_go_references(
                caller, source, root_resolved, src_resolved, go_files_set, go_sibling_defs
            )
        elif caller_ext in SQL_EXTS:
            referenced = _extract_sql_references(
                caller, source, root_resolved, src_resolved, sql_files_set, sql_object_index
            )
        elif caller_ext in LEAN_EXTS:
            referenced = _extract_lean_references(
                caller, source, root_resolved, src_resolved, lean_files_set
            )

        adj[caller] = {t for t in referenced if t != caller}
        for target in referenced:
            if target != caller and target in prod_inbound_callers:
                prod_inbound_callers[target].add(caller)

    if len(active_entry_files) > 0:
        reachable: set[Path] = set(active_entry_files)
        stack = list(active_entry_files)
        while stack:
            cur = stack.pop()
            for nxt in adj.get(cur, ()):
                if nxt not in reachable:
                    reachable.add(nxt)
                    stack.append(nxt)
        unreachable_cands = {cand for cand in candidate_modules if cand not in reachable}
        orphans = sorted(
            cand.relative_to(root_resolved).as_posix() for cand in unreachable_cands
        )
    elif len(candidate_modules) == 1 and len(adj) == 1:
        unreachable_cands = set()
        orphans = []
        warnings.append(
            f"[STANDALONE_SINGLE_FILE] Treated sole production module "
            f"{candidate_modules[0].relative_to(root_resolved).as_posix()!r} as standalone entrypoint."
        )
    else:
        all_cands_set = set(candidate_modules)
        cycle_sccs = _find_unreachable_cycle_islands(all_cands_set, adj)
        cycle_nodes: set[Path] = set()
        for scc in cycle_sccs:
            ext_callers = set()
            scc_set = set(scc)
            for node in scc:
                ext_callers.update(prod_inbound_callers.get(node, set()) - scc_set)
            if not ext_callers:
                cycle_nodes.update(scc)
        zero_in_cands = {
            cand for cand, callers in prod_inbound_callers.items() if len(callers) == 0
        }
        unreachable_cands = zero_in_cands | cycle_nodes
        orphans = sorted(
            cand.relative_to(root_resolved).as_posix() for cand in unreachable_cands
        )

    raw_islands = _find_unreachable_cycle_islands(unreachable_cands, adj)
    for scc in raw_islands:
        rel_scc = sorted(p.relative_to(root_resolved).as_posix() for p in scc)
        mutual_import_islands.append(rel_scc)
        errors.append(
            f"[UNREACHABLE_MUTUAL_IMPORT_ISLAND] Isolated mutual-import cycle {' <-> '.join(rel_scc)} "
            f"has zero path from any live entrypoint."
        )

    if len(candidate_modules) == 0 and len(active_entry_files) == 0:
        vac_msg = (
            f"[VACUOUS_ORPHAN_SCAN] Scanned 0 candidate production modules under {src_arg!r} "
            f"(supported extensions: {sorted(ALL_CODE_EXTS)})."
        )
        if fail_on_empty:
            errors.append(vac_msg)
        else:
            warnings.append(vac_msg)

    for orphan_rel in orphans:
        errors.append(
            f"[ORPHAN_MODULE] {orphan_rel} has zero imports/references from live production entrypoints."
        )

    ok = len(orphans) == 0 and len(errors) == 0
    return {
        "ok": ok,
        "valid": ok,
        "subcommand": "orphans",
        "checked_candidates": len(candidate_modules),
        "entrypoints_used": sorted(
            p.relative_to(root_resolved).as_posix() for p in active_entry_files
        ),
        "orphans": orphans,
        "mutual_import_islands": mutual_import_islands,
        "unused_imports": unused_imports,
        "errors": errors,
        "warnings": warnings,
    }


find_orphan_modules = analyze_polyglot_reachability_orphans


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="polyglot_and_orphans.py",
        description="Polyglot clean-room deliverable verifier and AST/entrypoint reachability orphan analyzer.",
    )
    sub = parser.add_subparsers(dest="subcommand", required=True)

    p_ver = sub.add_parser("verify-deliverable", help="Extract and verify a polyglot deliverable.")
    p_ver.add_argument("deliverable", type=Path, help="Path to deliverable file or directory.")
    p_ver.add_argument("--seed-dir", type=Path, default=None, help="Optional seed directory.")
    p_ver.add_argument("--default-filename", default="solution.py", help="Default filename.")
    p_ver.add_argument("--single-file-name", default=None, help="Explicit target filename for standalone block.")
    p_ver.add_argument("--test-cmd", action="append", default=[], help="Test command to execute.")
    p_ver.add_argument("--require-file", action="append", default=[], help="Required relative file in clean-room.")
    p_ver.add_argument("--immutable-harness-file", action="append", default=[], help="Protected harness file or glob.")
    p_ver.add_argument("--immutable-manifest", type=Path, default=None, help="JSON manifest of protected file SHA-256 digests.")
    p_ver.add_argument("--timeout", type=float, default=30.0, help="Per-command timeout in seconds.")
    p_ver.add_argument("--json", action="store_true", help="Output JSON.")

    p_orp = sub.add_parser("orphans", help="Analyze polyglot entrypoint reachability and orphan modules.")
    p_orp.add_argument("--root", type=Path, required=True, help="Repository root directory.")
    p_orp.add_argument("--src", default=".", help="Source subdirectory relative to root.")
    p_orp.add_argument("--entry", action="append", default=[], help="Explicit entrypoint path(s).")
    p_orp.add_argument("--fail-on-empty", action="store_true", help="Fail if 0 candidates scanned.")
    p_orp.add_argument("--include-test-roots", action="store_true", help="Include test files as reachability roots.")
    p_orp.add_argument("--json", action="store_true", help="Output JSON.")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.subcommand == "verify-deliverable":
        res = extract_and_verify_polyglot_deliverable(
            args.deliverable,
            seed_dir=args.seed_dir,
            default_filename=args.default_filename,
            single_file_name=args.single_file_name,
            test_cmds=args.test_cmd,
            timeout=args.timeout,
            require_files=args.require_file,
            immutable_harness_files=args.immutable_harness_file,
            immutable_manifest=args.immutable_manifest,
        )
        print(json.dumps(res, indent=2))
        return 0 if res["passed"] else 1

    res_orp = analyze_polyglot_reachability_orphans(
        args.root,
        args.src,
        entrypoints=args.entry,
        fail_on_empty=args.fail_on_empty,
        include_test_roots=True if args.include_test_roots else None,
    )
    print(json.dumps(res_orp, indent=2))
    return 0 if res_orp["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
