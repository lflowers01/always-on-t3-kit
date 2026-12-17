#!/usr/bin/env python3
"""Deterministic validation CLI for the upgraded ZERG skill.

Pure Python 3.10+ standard library implementation with zero external packages.
Subcommands:
  - graph <task_graph.json>
  - delegation <payloads.json>
  - orphans --root <dir> --src <subdir> [--entry <relpath> ...]
  - worktree-plan --repo <dir> --feature <slug>
  - symbol-contract [--target] <path> (--contract <path.json> | --baseline <path>)
"""

from __future__ import annotations

import argparse
import ast
from datetime import datetime, timezone
import fnmatch
from functools import cmp_to_key
import hashlib
import io
import json
import math
import os
from pathlib import Path
import posixpath
import re
import shlex
import shutil
import subprocess
import sys
import tokenize
from typing import Any, Sequence

sys.dont_write_bytecode = True
# self-clean import-time __pycache__
shutil.rmtree(Path(__file__).resolve().parent / "__pycache__", ignore_errors=True)
_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

import asset_and_keybind_audit
import ecosystem_skill_lint
import polyglot_and_orphans
import reconcile_and_encoding_gates
import recursive_swarm
import backlog_guard
import l0_and_tools_guard
import settle_guard
import stub_contract
import thermo_l5_audit
import worktree_and_mcp_guard

stub_contract_check = stub_contract.stub_contract_check
audit_mcp_transcript_calls = worktree_and_mcp_guard.audit_mcp_transcript_calls
build_pathspec_worktree_plan = worktree_and_mcp_guard.build_pathspec_worktree_plan
validate_recursive_swarm_hierarchy = recursive_swarm.validate_recursive_swarm_hierarchy
harvest_subagent_tree = recursive_swarm.harvest_subagent_tree
audit_skill_ecosystem = ecosystem_skill_lint.audit_skill_ecosystem
audit_assets_and_keybinds = asset_and_keybind_audit.audit_assets_and_keybinds
analyze_polyglot_reachability_orphans = polyglot_and_orphans.analyze_polyglot_reachability_orphans
validate_l5_and_builder_isolation = reconcile_and_encoding_gates.validate_l5_and_builder_isolation

ALLOWED_TOPOLOGIES = frozenset({"dag_swarm", "tournament", "synthesis_studio", "scout_synth"})
ALLOWED_THOUGHT_LEVELS = frozenset({"low", "medium", "high", "xhigh"})
ALLOWED_EMULATED_MODELS = frozenset(
    {
        "gemini-4-carbon",
        "gemini-4-neon",
        "gemini-4-hydrogen",
    }
)
ALLOWED_T3_ROLES = frozenset(
    {"implementation", "research", "review", "design", "test", "general"}
)
DEFAULT_SWARM_MODEL = "gemini-4-neon"
XHIGH_COMPATIBLE_MODELS = frozenset({"gemini-4-neon", "gemini-4-hydrogen"})
QUALITY_STRICT_ROLES = frozenset({"implementation", "review", "design", "test", "general"})
FORBIDDEN_PROVIDERS = frozenset(
    {"claudeAgent", "codex", "opencode", "antigravity", "cursor"}
)
MAX_WORKER_CONTEXT_TOKENS = 4000
RAW_TRANSPORT_DELIMITERS: tuple[str, ...] = (
    "<" + "start_of_user_uploaded_file:",
    "<" + "end_of_user_uploaded_file:",
    "<" + "start_of_user_uploaded_file_indexed:",
    "<" + "end_of_user_uploaded_file_indexed:",
    "<" + "USER_REQUEST>",
    "</" + "USER_REQUEST>",
    chr(96) * 3 + "suggested" + "_questions",
)
TAUTOLOGICAL_MASK_RE = re.compile(
    r"(?:\|\|\s*(?:/usr/bin/true|/bin/true|true|:|exit\s+0)\b|(?:;|&&)\s*(?:/usr/bin/true|/bin/true|true)\s*$)",
    re.IGNORECASE,
)
COLLECT_ONLY_RE = re.compile(r"(?:^|\s)(?:--collect-only|--co)(?:\s|$)")

WILDCARD_GLOB_RE = re.compile(r"\*|\?|\[[^\]]*\]")
BARE_IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9_-]+$")
FILE_EXT_RE = re.compile(r"\.[A-Za-z0-9]{1,8}$")
CONCRETE_EXT_TOKEN_RE = re.compile(r"[A-Za-z0-9]\.[A-Za-z0-9]{1,8}$")
ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
PlaceholderTokens = frozenset(
    {
        "todo",
        "tbd",
        "n/a",
        "na",
        "none",
        "null",
        "false",
        "true",
        "pending",
        ":",
        "/bin/true",
        "/usr/bin/true",
    }
)
PLACEHOLDER_PREFIX_RE = re.compile(
    r"^(?:todo|tbd|fixme|n/a|pending)\b", re.IGNORECASE
)
KNOWN_COMMAND_RUNNERS = frozenset(
    {
        "python",
        "python3",
        "py",
        "pytest",
        "uv",
        "poetry",
        "pdm",
        "pipenv",
        "tox",
        "nox",
        "npm",
        "npx",
        "pnpm",
        "yarn",
        "bun",
        "deno",
        "node",
        "vitest",
        "jest",
        "mocha",
        "ava",
        "playwright",
        "cypress",
        "cargo",
        "go",
        "dotnet",
        "mvn",
        "gradle",
        "ctest",
        "cmake",
        "make",
        "just",
        "bazel",
        "buck2",
        "zig",
        "swift",
        "rspec",
        "bundle",
        "rake",
        "phpunit",
        "mix",
        "elixir",
        "bash",
        "sh",
        "zsh",
        "pwsh",
        "powershell",
    }
)

L5_MARKER_PATTERN = re.compile(
    r"\b(wiring|orphan|orphans|skeptic|auditor|audit|l5)\b"
    r"|quality[-_]wiring|quality[-_]gate|final[-_]gate",
    re.IGNORECASE,
)
FOUNDATION_STAGE_RE = re.compile(
    r"^(?:foundation|contracts?|scaffold(?:ing)?|harness[-_ ]?lock|setup|init|recon|discovery)$",
    re.IGNORECASE,
)
PROPOSER_SUBSTR_RE = re.compile(r"proposer", re.IGNORECASE)
NON_PROPOSER_STAGE_RE = re.compile(
    r"\b(?:critic|critique|synthesi(?:s|ze|zer)|skeptic|wiring|orphan|rubric|foundation|scout)\b",
    re.IGNORECASE,
)
EXEMPT_REMEDIATION_RE = re.compile(
    r"\b(?:remediat(?:e|ion|or)|hotfix|gate[-_ ]?fix)\b",
    re.IGNORECASE,
)
EXEMPT_SYNTHESIS_RE = re.compile(
    r"\b(?:winner[-_ ]?synthesi(?:s|ze|zer)|master[-_ ]?synthesi(?:s|ze|zer)|"
    r"l[34][-_ ]?synthesi(?:s|ze|zer)|synthesi(?:s|ze|zer))\b",
    re.IGNORECASE,
)
_THERMO_SKEPTIC_ROLE_RE = re.compile(
    r"\b(?:thermos|thermo[-_ ]?(?:nuclear[-_ ]?|l5[-_ ]?)?(?:review(?:er)?|audit(?:or)?|skeptic))\b",
    re.IGNORECASE,
)
EXEMPT_L5_SKEPTIC_RE = re.compile(
    r"\b(?:l5[-_ ]?(?:blind[-_ ]?)?(?:skeptic|wiring|audit(?:or)?|verif(?:ication|ier)?)|"
    r"blind[-_ ]?skeptic|skeptic(?:[-_ ]?audit(?:or)?)?|quality[-_ ]?wiring|"
    r"quality[-_ ]?gate|final[-_ ]?gate|"
    r"thermos|thermo[-_ ]?(?:nuclear[-_ ]?|l5[-_ ]?)?(?:review(?:er)?|audit(?:or)?|skeptic))\b",
    re.IGNORECASE,
)
NON_EXEMPT_ZERG_PHASE_RE = re.compile(
    r"^(?:implementation|core|foundation|proposer|proposers|candidate|candidates|"
    r"scout|scouts|research|backlog|feature|build|worker|general)$",
    re.IGNORECASE,
)
PROMPT_ROLE_HEADER_RE = re.compile(
    r"^\s*(?:#{1,6}\s*)?(?:\*\*|__)?(?:zerg[_\s-]*)?(?:task[_\s-]*|subagent[_\s-]*|wave[_\s-]*)?"
    r"(?:role|phase|task[_\s-]*type|assignment)(?:\*\*|__)?\s*:\s*(.+?)\s*$",
    re.IGNORECASE,
)
PROMPT_YOU_ARE_RE = re.compile(
    r"^\s*you\s+are\s+(?:acting\s+as\s+)?(?:the\s+|a\s+|an\s+)?([^\n.;]{1,90})",
    re.IGNORECASE,
)

PY_EXTS = frozenset({".py"})
TS_JS_EXTS = frozenset({".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs"})
LUA_EXTS = frozenset({".lua", ".luau"})
ALL_CODE_EXTS = PY_EXTS | TS_JS_EXTS | LUA_EXTS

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

TS_PLACEHOLDER_RE = re.compile(r"__ZSTR_(\d+)__")
TS_FROM_RE = re.compile(r"""\bfrom\s*["']([^"']+)["']""")
TS_SIDE_EFFECT_IMPORT_RE = re.compile(r"""\bimport\s*["']([^"']+)["']""")
TS_DYNAMIC_IMPORT_RE = re.compile(r"""\bimport\s*\(\s*["']([^"']+)["']\s*\)""")
TS_REQUIRE_RE = re.compile(r"""\brequire\s*\(\s*["']([^"']+)["']\s*\)""")
LUA_PLACEHOLDER_RE = re.compile(r"__LSTR_(\d+)__")
LUA_STR_CALL_RE = re.compile(
    r'\b(?:require|dofile|loadfile)\s*(?:\(\s*)?"(__LSTR_\d+__)"'
)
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
FEATURE_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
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


def is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def has_wildcard_glob(raw_path: str) -> bool:
    return bool(WILDCARD_GLOB_RE.search(raw_path))


def normalize_repo_path(raw_path: str) -> str:
    cleaned = raw_path.strip().replace("\\", "/")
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


def matches_protected_pattern(norm_candidate: str, raw_patterns: list[str]) -> str | None:
    cand_fold = norm_candidate.lower()
    for raw_pat in raw_patterns:
        if not isinstance(raw_pat, str) or not raw_pat.strip():
            continue
        norm_pat = normalize_repo_path(raw_pat)
        if not norm_pat:
            continue
        pat_fold = norm_pat.lower()
        if has_wildcard_glob(raw_pat):
            if _compile_glob_regex(pat_fold).match(cand_fold) or fnmatch.fnmatchcase(
                cand_fold, pat_fold
            ):
                return raw_pat
        elif cand_fold == pat_fold or cand_fold.startswith(f"{pat_fold}/"):
            return raw_pat
    return None


def estimate_prompt_tokens(text: str) -> int:
    if not text:
        return 0
    return math.ceil(len(text) / 2.8)


def _is_placeholder_verification(value: str) -> bool:
    stripped = value.strip()
    if not stripped:
        return False
    if stripped.lower() in PlaceholderTokens:
        return True
    if not any(ch.isalnum() for ch in stripped):
        return True
    if PLACEHOLDER_PREFIX_RE.match(stripped):
        return True
    return False


def _python_c_has_behavioral_check(code_str: str) -> bool:
    stripped = code_str.strip()
    if not stripped:
        return False
    try:
        tree = ast.parse(stripped)
    except SyntaxError:
        return True
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assert, ast.Raise)):
            return True
        if isinstance(node, ast.Call):
            fn_name = ""
            if isinstance(node.func, ast.Name):
                fn_name = node.func.id
            elif isinstance(node.func, ast.Attribute):
                fn_name = node.func.attr
            if fn_name in {"exit", "_exit"}:
                if node.args:
                    arg0 = node.args[0]
                    if isinstance(arg0, ast.Constant) and arg0.value in (0, None, False):
                        continue
                    return True
            elif fn_name not in {"print", "len", "str", "int", "float", "bool", "repr"}:
                return True
    return False


def _split_shell_conjunctions(cmd_str: str) -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    i = 0
    n = len(cmd_str)
    while i < n:
        ch = cmd_str[i]
        if quote is not None:
            if ch == "\\" and i + 1 < n:
                buf.append(cmd_str[i : i + 2])
                i += 2
                continue
            if ch == quote:
                quote = None
            buf.append(ch)
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            buf.append(ch)
            i += 1
            continue
        if cmd_str.startswith("&&", i):
            seg = "".join(buf).strip()
            if seg:
                parts.append(seg)
            buf = []
            i += 2
            continue
        if ch == ";":
            seg = "".join(buf).strip()
            if seg:
                parts.append(seg)
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def _is_tautological_verification(value: str, *, is_l5: bool = False) -> str | None:
    stripped = value.strip()
    if not stripped:
        return None
    if TAUTOLOGICAL_MASK_RE.search(stripped):
        return "masks non-zero exit status via trailing '|| true' or '; true'"
    if COLLECT_ONLY_RE.search(stripped):
        return "uses '--collect-only'/'--co' without executing test assertions"

    segments = _split_shell_conjunctions(stripped)
    if not segments:
        return None

    saw_non_pycompile_check = False
    for seg in segments:
        try:
            toks = shlex.split(seg, posix=True)
        except ValueError:
            toks = seg.split()
        toks = [t for t in toks if not ENV_ASSIGN_RE.match(t)]
        if not toks:
            continue
        head_base = toks[0].replace("\\", "/").rsplit("/", 1)[-1].lower()
        if head_base.endswith(".exe") or head_base.endswith(".cmd"):
            head_base = head_base[:-4]

        if head_base in {"echo", "printf"}:
            return f"runs non-verifying output command {head_base!r}"

        if head_base == "py_compile":
            file_args = [a for a in toks[1:] if not a.startswith("-")]
            if not file_args:
                return "invokes bare 'py_compile' with zero target files"
            continue

        if head_base in {"python", "python3", "py"}:
            idx = 1
            while idx < len(toks) and toks[idx] in {"-I", "-B", "-s", "-E", "-u", "-O", "-q"}:
                idx += 1
            if idx < len(toks) and toks[idx] == "-m":
                if idx + 1 >= len(toks):
                    return "invokes bare 'python -m' without module"
                mod_name = toks[idx + 1]
                mod_args = [a for a in toks[idx + 2 :] if not a.startswith("-")]
                if mod_name == "py_compile":
                    if not mod_args:
                        return "invokes bare 'python -m py_compile' with zero target files"
                    continue
                saw_non_pycompile_check = True
                continue
            if idx < len(toks) and toks[idx] == "-c":
                code_arg = toks[idx + 1] if idx + 1 < len(toks) else ""
                if not _python_c_has_behavioral_check(code_arg):
                    return "invokes tautological 'python -c' snippet with no assertions or checks"
                saw_non_pycompile_check = True
                continue
        saw_non_pycompile_check = True

    if is_l5 and not saw_non_pycompile_check:
        return "L5 verification task relies solely on syntax py_compile without behavioral execution"
    return None


def _path_escapes_repo_root(raw_path: str, norm_path: str) -> bool:
    raw_clean = raw_path.strip().replace("\\", "/")
    if (
        raw_clean.startswith("/")
        or re.match(r"^[A-Za-z]:", raw_clean)
        or norm_path == ".."
        or norm_path.startswith("../")
        or "/.." in f"/{norm_path}"
    ):
        return True
    depth = 0
    for seg in raw_clean.split("/"):
        if not seg or seg == ".":
            continue
        if seg == "..":
            depth -= 1
            if depth < 0:
                return True
        elif not has_wildcard_glob(seg):
            depth += 1
    return False


def _is_concrete_path_or_command(value: str) -> bool:
    stripped = value.strip()
    if not stripped or _is_placeholder_verification(stripped):
        return False
    if any(ch.isspace() for ch in stripped):
        tokens = [t for t in stripped.split() if not ENV_ASSIGN_RE.match(t)]
        if not tokens:
            return False
        head = tokens[0].strip("\"'")
        head_base = head.replace("\\", "/").rsplit("/", 1)[-1].lower()
        if head_base.endswith(".exe") or head_base.endswith(".cmd"):
            head_base = head_base[:-4]
        if head_base in KNOWN_COMMAND_RUNNERS:
            return True
        if (head.startswith("./") or head.startswith(".\\")) and any(
            ch.isalnum() for ch in head
        ):
            return True
        return any(CONCRETE_EXT_TOKEN_RE.search(t.strip("\"'")) for t in tokens)
    if CONCRETE_EXT_TOKEN_RE.search(stripped):
        return True
    if ("/" in stripped or "\\" in stripped) and any(ch.isalnum() for ch in stripped):
        return True
    if BARE_IDENTIFIER_RE.match(stripped):
        return False
    return False


def _detect_cycles(tasks_by_id: dict[str, dict[str, Any]]) -> list[list[str]]:
    """Return directed dependency cycles using deterministic 3-color DFS."""
    unvisited, visiting, visited = 0, 1, 2
    state: dict[str, int] = {tid: unvisited for tid in tasks_by_id}
    stack: list[str] = []
    stack_index: dict[str, int] = {}
    cycles: list[list[str]] = []

    def dfs(tid: str) -> None:
        state[tid] = visiting
        stack_index[tid] = len(stack)
        stack.append(tid)
        deps = tasks_by_id[tid].get("dependencies", [])
        if isinstance(deps, list):
            for dep in deps:
                if not isinstance(dep, str) or dep not in tasks_by_id:
                    continue
                dep_state = state[dep]
                if dep_state == unvisited:
                    dfs(dep)
                elif dep_state == visiting:
                    idx = stack_index[dep]
                    cycles.append(stack[idx:] + [dep])
        stack.pop()
        stack_index.pop(tid, None)
        state[tid] = visited

    for task_id in sorted(tasks_by_id.keys()):
        if state[task_id] == unvisited:
            dfs(task_id)
    return cycles


def _is_l5_verification_task(task: dict[str, Any]) -> bool:
    ver = task.get("verification")
    if not isinstance(ver, dict):
        return False
    cmd = ver.get("command")
    if not isinstance(cmd, str) or not cmd.strip():
        return False
    lvl = task.get("level")
    phase_norm = str(task.get("phase", "") or "").strip().lower()
    role_norm = str(task.get("role", "") or "").strip().lower()
    id_norm = str(task.get("id", "") or "").strip().lower()
    if is_strict_int(lvl) and lvl < 5:
        if role_norm == "research" or PROPOSER_SUBSTR_RE.search(phase_norm) or PROPOSER_SUBSTR_RE.search(id_norm):
            return False
        if role_norm != "review" and phase_norm in {
            "recon-scouts",
            "recon",
            "discovery",
            "scouts",
            "l0-scouts",
            "tournament-proposer",
            "divergent-proposers",
            "implementation",
            "core",
            "foundation",
            "harness-lock",
            "rubric-lock",
            "integration",
            "synthesis",
            "master-synthesis",
        }:
            return False
    fields = [
        str(task.get("id", "")),
        str(task.get("title", "")),
        str(task.get("phase", "")),
        str(task.get("role", "")),
        str(task.get("description", "")),
        str(task.get("context", "")),
    ]
    combined = " ".join(fields)
    return bool(L5_MARKER_PATTERN.search(combined))


def validate_graph_data(
    graph: Any,
    *,
    force_cook_mode: bool = False,
    cook_mode: bool = False,
    min_fanout: int | None = None,
    strict: bool = False,
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    diagnostics: list[dict[str, Any]] = []

    def add_error(code: str, message: str, **meta: Any) -> None:
        errors.append(f"[{code}] {message}")
        diagnostics.append({"severity": "error", "code": code, "message": message, **meta})

    def add_warning(code: str, message: str, **meta: Any) -> None:
        warnings.append(f"[{code}] {message}")
        diagnostics.append(
            {"severity": "warning", "code": code, "message": message, **meta}
        )

    if not isinstance(graph, dict):
        add_error("INVALID_ROOT", "Task graph root must be a JSON object.")
        return {
            "ok": False,
            "valid": False,
            "subcommand": "graph",
            "errors": errors,
            "warnings": warnings,
            "diagnostics": diagnostics,
        }

    valid_min_fanout: int | None = None
    if min_fanout is not None:
        if not is_strict_int(min_fanout) or min_fanout < 1:
            add_error(
                "INVALID_MIN_FANOUT",
                f"'min_fanout' must be an integer >= 1 (got {min_fanout!r}).",
            )
        else:
            valid_min_fanout = min_fanout

    # 1. Provider lock check
    provider_lock = graph.get("provider_lock")
    legacy_provider = graph.get("provider")
    if provider_lock != "emulated_antigravity":
        if legacy_provider == "emulated_antigravity" and provider_lock is None:
            add_error(
                "PROVIDER_LOCK_UNNORMALIZED",
                "Found unnormalized 'provider': 'emulated_antigravity'; must set 'provider_lock': 'emulated_antigravity'.",
            )
        else:
            add_error(
                "PROVIDER_LOCK",
                f"'provider_lock' must equal 'emulated_antigravity' (got {provider_lock!r}).",
            )
    if legacy_provider is not None and legacy_provider != "emulated_antigravity":
        add_error(
            "FORBIDDEN_PROVIDER",
            f"'provider' field cannot target non-emulated_antigravity provider {legacy_provider!r}.",
        )

    # 2. Execution topology check
    if "topology" not in graph or graph["topology"] is None:
        effective_topology = "dag_swarm"
        add_warning(
            "TOPOLOGY_DEFAULT",
            "'topology' omitted; defaulting to 'dag_swarm' for backward compatibility.",
        )
    else:
        raw_topology = graph["topology"]
        if not isinstance(raw_topology, str) or raw_topology not in ALLOWED_TOPOLOGIES:
            add_error(
                "INVALID_TOPOLOGY",
                f"'topology' must be one of {sorted(ALLOWED_TOPOLOGIES)} (got {raw_topology!r}).",
            )
            effective_topology = "dag_swarm"
        else:
            effective_topology = raw_topology

    # Immutable harness files (top-level)
    top_immutable_raw = graph.get("immutable_harness_files", [])
    top_immutable: list[str] = []
    if top_immutable_raw is not None:
        if not isinstance(top_immutable_raw, list) or not all(
            isinstance(x, str) for x in top_immutable_raw
        ):
            add_error(
                "INVALID_IMMUTABLE_HARNESS",
                "'immutable_harness_files' must be a list of file path strings.",
            )
        else:
            top_immutable = list(top_immutable_raw)

    # Recursive max_depth (1..5, opt-in >=3 via max_depth or recursive_swarm) & Cook Mode inheritance (v3.7)
    effective_max_depth = 1
    raw_rec_swarm = graph.get("recursive_swarm")
    if raw_rec_swarm is not None:
        if not isinstance(raw_rec_swarm, bool):
            add_error(
                "INVALID_MAX_DEPTH",
                f"'recursive_swarm' must be a boolean (got {raw_rec_swarm!r}).",
            )
        elif raw_rec_swarm is True:
            effective_max_depth = 3
    if "max_depth" in graph and graph["max_depth"] is not None:
        raw_max_depth = graph["max_depth"]
        if not is_strict_int(raw_max_depth) or raw_max_depth < 1 or raw_max_depth > 5:
            add_error(
                "INVALID_MAX_DEPTH",
                f"'max_depth' must be an integer in 1..5 (got {raw_max_depth!r}).",
            )
        else:
            effective_max_depth = raw_max_depth

    top_cook_inherit = False
    for ck_field in ("cook_mode_inherit", "inherit_cook_mode"):
        if ck_field in graph and graph[ck_field] is not None:
            raw_ck = graph[ck_field]
            if not isinstance(raw_ck, bool):
                add_error(
                    "COOK_MODE_INHERITANCE_VIOLATION",
                    f"Top-level {ck_field!r} must be a boolean (got {raw_ck!r}).",
                )
            elif raw_ck is True:
                top_cook_inherit = True

    # 3. Tasks & unique IDs
    raw_tasks = graph.get("tasks")
    if not isinstance(raw_tasks, list) or len(raw_tasks) == 0:
        add_error("EMPTY_TASKS", "'tasks' must be a non-empty list of task objects.")
        return {
            "ok": False,
            "valid": False,
            "subcommand": "graph",
            "topology": effective_topology,
            "max_depth": effective_max_depth,
            "errors": errors,
            "warnings": warnings,
            "diagnostics": diagnostics,
        }

    tasks_by_id: dict[str, dict[str, Any]] = {}
    tasks_by_level: dict[int, list[dict[str, Any]]] = {}
    token_estimates: dict[str, int] = {}
    task_depths: dict[str, int] = {}
    task_sublevels: dict[str, int] = {}

    for idx, task in enumerate(raw_tasks):
        if not isinstance(task, dict):
            add_error("INVALID_TASK", f"Task at index {idx} must be a JSON object.")
            continue
        tid = task.get("id")
        if not isinstance(tid, str) or not tid.strip():
            add_error("MISSING_TASK_ID", f"Task at index {idx} is missing a valid string 'id'.")
            continue
        if tid in tasks_by_id:
            add_error("DUPLICATE_TASK_ID", f"Duplicate task ID {tid!r}.", task_id=tid)
            continue
        tasks_by_id[tid] = task

        lvl = task.get("level")
        if not is_strict_int(lvl) or lvl < 1:
            add_error(
                "INVALID_TASK_LEVEL",
                f"Task {tid!r} must have a positive integer 'level' (got {lvl!r}).",
                task_id=tid,
            )
        else:
            tasks_by_level.setdefault(lvl, []).append(task)

        raw_depth = task.get("depth", 1)
        if raw_depth is None:
            raw_depth = 1
        if not is_strict_int(raw_depth) or raw_depth < 1 or raw_depth > effective_max_depth:
            add_error(
                "DEPTH_LIMIT_EXCEEDED",
                f"Task {tid!r} depth={raw_depth!r} exceeds allowed range 1..{effective_max_depth}.",
                task_id=tid,
            )
            task_depths[tid] = raw_depth if is_strict_int(raw_depth) and raw_depth >= 1 else 1
        else:
            task_depths[tid] = raw_depth

        raw_sublevel = task.get("sublevel", 1)
        if raw_sublevel is None:
            raw_sublevel = 1
        if not is_strict_int(raw_sublevel) or raw_sublevel < 1:
            add_error(
                "SUBLEVEL_DEPENDENCY_VIOLATION",
                f"Task {tid!r} 'sublevel' must be a positive integer (got {raw_sublevel!r}).",
                task_id=tid,
            )
            task_sublevels[tid] = 1
        else:
            task_sublevels[tid] = raw_sublevel

        for ck_field in ("inherit_cook_mode", "cook_mode_inherit"):
            if ck_field in task and task[ck_field] is not None:
                t_ck = task[ck_field]
                if not isinstance(t_ck, bool):
                    add_error(
                        "COOK_MODE_INHERITANCE_VIOLATION",
                        f"Task {tid!r} {ck_field!r} must be a boolean (got {t_ck!r}).",
                        task_id=tid,
                    )
                elif top_cook_inherit and t_ck is False:
                    add_error(
                        "COOK_MODE_INHERITANCE_VIOLATION",
                        f"Task {tid!r} sets {ck_field}=False while graph Cook Mode inheritance is enabled.",
                        task_id=tid,
                    )

        # Worker context token estimation
        ctx = task.get("context", "")
        if ctx is None:
            ctx = ""
        if not isinstance(ctx, str):
            add_error(
                "INVALID_CONTEXT",
                f"Task {tid!r} 'context' must be a string.",
                task_id=tid,
            )
        else:
            est_tokens = estimate_prompt_tokens(ctx)
            token_estimates[tid] = est_tokens
            if est_tokens > MAX_WORKER_CONTEXT_TOKENS:
                add_error(
                    "CONTEXT_TOKEN_LIMIT",
                    f"Task {tid!r} context exceeds {MAX_WORKER_CONTEXT_TOKENS} token limit (estimated {est_tokens} tokens from {len(ctx)} chars).",
                    task_id=tid,
                    estimated_tokens=est_tokens,
                )

    # Validate parent_task_id & subtasks links across depths 1..effective_max_depth
    valid_parent_by_child: dict[str, str] = {}
    for tid, task in tasks_by_id.items():
        t_depth = task_depths[tid]
        raw_parent = task.get("parent_task_id")
        if t_depth == 1:
            if raw_parent is not None:
                add_error(
                    "INVALID_PARENT_TASK",
                    f"Task {tid!r} has depth=1 and must omit or null 'parent_task_id' (got {raw_parent!r}).",
                    task_id=tid,
                )
        elif t_depth >= 2:
            expected_parent_depth = t_depth - 1
            if (
                not isinstance(raw_parent, str)
                or not raw_parent.strip()
                or raw_parent == tid
                or raw_parent not in tasks_by_id
            ):
                add_error(
                    "INVALID_PARENT_TASK",
                    f"Task {tid!r} (depth={t_depth}) must reference an existing depth={expected_parent_depth} 'parent_task_id' (got {raw_parent!r}).",
                    task_id=tid,
                )
            elif task_depths.get(raw_parent) != expected_parent_depth:
                add_error(
                    "INVALID_PARENT_TASK",
                    f"Task {tid!r} (depth={t_depth}) parent_task_id={raw_parent!r} must have depth={expected_parent_depth} (got depth={task_depths.get(raw_parent)!r}).",
                    task_id=tid,
                )
            else:
                valid_parent_by_child[tid] = raw_parent

        raw_subtasks = task.get("subtasks")
        if raw_subtasks is not None:
            if not isinstance(raw_subtasks, list):
                if t_depth >= effective_max_depth:
                    add_error(
                        "LEAF_CANNOT_SPAWN",
                        f"Task {tid!r} at leaf depth {t_depth} cannot spawn subtasks.",
                        task_id=tid,
                    )
                else:
                    add_error(
                        "INVALID_PARENT_TASK",
                        f"Task {tid!r} 'subtasks' must be a list of depth={t_depth + 1} task IDs.",
                        task_id=tid,
                    )
            elif len(raw_subtasks) > 0:
                if t_depth >= effective_max_depth:
                    add_error(
                        "LEAF_CANNOT_SPAWN",
                        f"Task {tid!r} (depth={t_depth}, max_depth={effective_max_depth}) cannot spawn subtasks {raw_subtasks!r}.",
                        task_id=tid,
                    )
                else:
                    expected_child_depth = t_depth + 1
                    for stid in raw_subtasks:
                        if not isinstance(stid, str) or stid not in tasks_by_id:
                            add_error(
                                "INVALID_PARENT_TASK",
                                f"Task {tid!r} 'subtasks' references unknown task {stid!r}.",
                                task_id=tid,
                            )
                        elif (
                            task_depths.get(stid) != expected_child_depth
                            or tasks_by_id[stid].get("parent_task_id") != tid
                        ):
                            add_error(
                                "INVALID_PARENT_TASK",
                                f"Task {tid!r} 'subtasks' entry {stid!r} must have depth={expected_child_depth} and parent_task_id={tid!r}.",
                                task_id=tid,
                            )

    # Validate levels map matches task level fields
    raw_levels = graph.get("levels")
    parsed_levels: dict[int, dict[str, Any]] = {}
    if not isinstance(raw_levels, dict) or len(raw_levels) == 0:
        add_error("MISSING_LEVELS_MAP", "'levels' must be a non-empty object mapping level numbers to level specs.")
    else:
        for lvl_key, lvl_spec in raw_levels.items():
            try:
                lvl_num = int(str(lvl_key))
                if str(lvl_num) != str(lvl_key).strip() or lvl_num < 1:
                    raise ValueError
            except ValueError:
                add_error(
                    "INVALID_LEVEL_KEY",
                    f"Level key {lvl_key!r} in 'levels' must be a positive integer string.",
                )
                continue

            if isinstance(lvl_spec, list):
                lvl_obj: dict[str, Any] = {"tasks": lvl_spec}
            elif isinstance(lvl_spec, dict):
                lvl_obj = lvl_spec
            else:
                add_error(
                    "INVALID_LEVEL_SPEC",
                    f"Level {lvl_key!r} spec in 'levels' must be an object.",
                )
                continue

            if "immutable_harness_files" in lvl_obj and lvl_obj["immutable_harness_files"] is not None:
                lvl_imm_check = lvl_obj["immutable_harness_files"]
                if not isinstance(lvl_imm_check, list) or not all(
                    isinstance(x, str) for x in lvl_imm_check
                ):
                    add_error(
                        "INVALID_IMMUTABLE_HARNESS",
                        f"Level {lvl_num} 'immutable_harness_files' must be a list of file path strings.",
                        level=lvl_num,
                    )

            lvl_tasks = lvl_obj.get("tasks")
            if not isinstance(lvl_tasks, list) or len(lvl_tasks) == 0:
                add_error(
                    "EMPTY_LEVEL_TASKS",
                    f"Level {lvl_num} in 'levels' must define a non-empty 'tasks' list.",
                    level=lvl_num,
                )
                continue

            parsed_levels[lvl_num] = lvl_obj
            seen_in_lvl: set[str] = set()
            for ref_tid in lvl_tasks:
                if not isinstance(ref_tid, str):
                    add_error(
                        "INVALID_LEVEL_TASK_REF",
                        f"Level {lvl_num} 'tasks' contains non-string entry {ref_tid!r}.",
                        level=lvl_num,
                    )
                    continue
                if ref_tid in seen_in_lvl:
                    add_error(
                        "DUPLICATE_LEVEL_TASK_REF",
                        f"Level {lvl_num} lists task {ref_tid!r} multiple times.",
                        level=lvl_num,
                        task_id=ref_tid,
                    )
                seen_in_lvl.add(ref_tid)
                if ref_tid not in tasks_by_id:
                    add_error(
                        "UNKNOWN_LEVEL_TASK",
                        f"Level {lvl_num} in 'levels' references unknown task {ref_tid!r}.",
                        level=lvl_num,
                        task_id=ref_tid,
                    )
                else:
                    actual_lvl = tasks_by_id[ref_tid].get("level")
                    if actual_lvl != lvl_num:
                        add_error(
                            "LEVEL_MISMATCH",
                            f"Task {ref_tid!r} has level={actual_lvl!r} but appears under levels[{lvl_key!r}].",
                            level=lvl_num,
                            task_id=ref_tid,
                        )

        for lvl_num, lvl_obj in sorted(parsed_levels.items()):
            dep_lvls = lvl_obj.get("depends_on_levels")
            if dep_lvls is not None:
                if not isinstance(dep_lvls, list) or not all(is_strict_int(x) for x in dep_lvls):
                    add_error(
                        "INVALID_DEPENDS_ON_LEVELS",
                        f"Level {lvl_num} 'depends_on_levels' must be a list of integers.",
                        level=lvl_num,
                    )
                else:
                    for dl in dep_lvls:
                        if dl <= 0 or dl not in parsed_levels:
                            add_error(
                                "INVALID_DEPENDS_ON_LEVELS",
                                f"Level {lvl_num} 'depends_on_levels' references invalid or missing level {dl}.",
                                level=lvl_num,
                            )
                        elif dl >= lvl_num:
                            add_error(
                                "INVALID_LEVEL_ORDER",
                                f"Level {lvl_num} cannot depend on same or higher level {dl}.",
                                level=lvl_num,
                            )

        # Ensure every task appears in its corresponding levels[str(task.level)]
        for tid, task in tasks_by_id.items():
            lvl = task.get("level")
            if is_strict_int(lvl) and lvl >= 1:
                if lvl not in parsed_levels:
                    add_error(
                        "MISSING_LEVEL_ENTRY",
                        f"Task {tid!r} has level={lvl} which is missing from 'levels' map.",
                        level=lvl,
                        task_id=tid,
                    )
                else:
                    lvl_task_ids = parsed_levels[lvl].get("tasks", [])
                    covered_by_parent = False
                    anc_cursor = valid_parent_by_child.get(tid)
                    seen_anc: set[str] = set()
                    while anc_cursor is not None and anc_cursor not in seen_anc:
                        seen_anc.add(anc_cursor)
                        if anc_cursor in lvl_task_ids and tasks_by_id[anc_cursor].get("level") == lvl:
                            covered_by_parent = True
                            break
                        anc_cursor = valid_parent_by_child.get(anc_cursor)
                    if tid not in lvl_task_ids and not covered_by_parent:
                        add_error(
                            "UNLISTED_TASK_IN_LEVEL",
                            f"Task {tid!r} (level={lvl}) is missing from levels['{lvl}']['tasks'].",
                            level=lvl,
                            task_id=tid,
                        )

    # Dependency validation: existence, strict lower level / sibling sublevel, and cycle check
    for tid, task in tasks_by_id.items():
        deps = task.get("dependencies", [])
        if not isinstance(deps, list):
            add_error(
                "INVALID_DEPENDENCIES",
                f"Task {tid!r} 'dependencies' must be a list of task IDs.",
                task_id=tid,
            )
            continue
        t_lvl = task.get("level")
        t_parent = valid_parent_by_child.get(tid)
        for dep_id in deps:
            if not isinstance(dep_id, str):
                add_error(
                    "INVALID_DEPENDENCY_ID",
                    f"Task {tid!r} has non-string dependency {dep_id!r}.",
                    task_id=tid,
                )
                continue
            if dep_id == tid:
                add_error(
                    "SELF_DEPENDENCY",
                    f"Task {tid!r} depends on itself.",
                    task_id=tid,
                )
                continue
            if dep_id not in tasks_by_id:
                add_error(
                    "UNKNOWN_DEPENDENCY",
                    f"Task {tid!r} depends on unknown task {dep_id!r}.",
                    task_id=tid,
                    dependency=dep_id,
                )
                continue
            dep_lvl = tasks_by_id[dep_id].get("level")

            def _ancestor_chain(node_id: str) -> list[str]:
                chain = [node_id]
                cur_p = valid_parent_by_child.get(node_id)
                visited_p: set[str] = {node_id}
                while cur_p is not None and cur_p not in visited_p:
                    visited_p.add(cur_p)
                    chain.append(cur_p)
                    cur_p = valid_parent_by_child.get(cur_p)
                chain.reverse()
                return chain

            chain_t = _ancestor_chain(tid)
            chain_d = _ancestor_chain(dep_id)
            common_len = 0
            while (
                common_len < len(chain_t)
                and common_len < len(chain_d)
                and chain_t[common_len] == chain_d[common_len]
            ):
                common_len += 1
            shares_subtree_branch = (
                common_len >= 1
                and common_len < len(chain_t)
                and common_len < len(chain_d)
            )
            if shares_subtree_branch:
                branch_t = chain_t[common_len]
                branch_d = chain_d[common_len]
                t_sub = task_sublevels[branch_t]
                dep_sub = task_sublevels[branch_d]
                if dep_sub >= t_sub:
                    add_error(
                        "SUBLEVEL_DEPENDENCY_VIOLATION",
                        f"Subtask {tid!r} (sublevel {t_sub}) depends on sibling/cousin {dep_id!r} at sublevel {dep_sub}; intra-tree dependencies must point strictly to lower sublevels.",
                        task_id=tid,
                        dependency=dep_id,
                    )
                if is_strict_int(t_lvl) and is_strict_int(dep_lvl) and dep_lvl > t_lvl:
                    add_error(
                        "DEPENDENCY_LEVEL_VIOLATION",
                        f"Task {tid!r} (level {t_lvl}) depends on {dep_id!r} at higher level {dep_lvl}.",
                        task_id=tid,
                        dependency=dep_id,
                    )
            elif is_strict_int(t_lvl) and is_strict_int(dep_lvl) and dep_lvl >= t_lvl:
                rel = "same" if dep_lvl == t_lvl else "higher"
                add_error(
                    "DEPENDENCY_LEVEL_VIOLATION",
                    f"Task {tid!r} (level {t_lvl}) depends on {dep_id!r} at {rel} level {dep_lvl}; dependencies must point strictly to lower levels (dep.level < task.level).",
                    task_id=tid,
                    dependency=dep_id,
                )

    for cycle in _detect_cycles(tasks_by_id):
        cycle_str = " -> ".join(cycle)
        add_error(
            "DEPENDENCY_CYCLE",
            f"Dependency cycle detected: {cycle_str}.",
            cycle=cycle,
        )

    # 4 & 5. File ownership, wildcards, pairwise level disjointness, tournament & immutable harness
    first_candidate_lvl = min(
        (ln for ln, ls in parsed_levels.items() if ls.get("isolated_candidates") is True),
        default=None,
    )
    if effective_topology == "tournament" and parsed_levels and first_candidate_lvl is None:
        add_error(
            "MISSING_TOURNAMENT_CANDIDATES",
            "Topology 'tournament' requires at least one level with 'isolated_candidates': true.",
        )

    task_write_paths: dict[str, set[str]] = {}
    non_isolated_creates_by_path: dict[str, dict[int, list[str]]] = {}
    create_display_by_fold: dict[str, str] = {}

    for tid, task in tasks_by_id.items():
        files_obj = task.get("files")
        if not isinstance(files_obj, dict):
            add_error(
                "MISSING_FILES_SPEC",
                f"Task {tid!r} must define a 'files' object with create/modify/read lists.",
                task_id=tid,
            )
            task_write_paths[tid] = set()
            continue

        t_lvl = task.get("level")
        lvl_immutable: list[str] = []
        lvl_is_isolated_tourney = False
        if is_strict_int(t_lvl) and t_lvl in parsed_levels:
            raw_lvl_imm = parsed_levels[t_lvl].get("immutable_harness_files", [])
            if isinstance(raw_lvl_imm, list):
                lvl_immutable = [x for x in raw_lvl_imm if isinstance(x, str)]
            lvl_is_isolated_tourney = (
                effective_topology == "tournament"
                and parsed_levels[t_lvl].get("isolated_candidates") is True
            )
        effective_immutable = top_immutable + lvl_immutable

        write_set: set[str] = set()
        create_fold_map: dict[str, str] = {}
        modify_fold_map: dict[str, str] = {}

        for field in ("create", "modify", "read"):
            entries = files_obj.get(field, [])
            if entries is None:
                entries = []
            if not isinstance(entries, list) or not all(isinstance(p, str) for p in entries):
                add_error(
                    "INVALID_FILES_LIST",
                    f"Task {tid!r} files.{field} must be a list of strings.",
                    task_id=tid,
                )
                continue
            for raw_path in entries:
                if not raw_path.strip():
                    add_error(
                        "EMPTY_FILE_PATH",
                        f"Task {tid!r} files.{field} contains an empty path.",
                        task_id=tid,
                    )
                    continue
                if field == "read":
                    norm_read = normalize_repo_path(raw_path)
                    if _path_escapes_repo_root(raw_path, norm_read):
                        add_error(
                            "PATH_TRAVERSAL_VIOLATION",
                            f"Task {tid!r} files.read path {raw_path!r} escapes relative repository root or uses UNC/absolute syntax.",
                            task_id=tid,
                            path=raw_path,
                        )
                    continue

                if has_wildcard_glob(raw_path):
                    add_error(
                        "WILDCARD_IN_WRITE_FILES",
                        f"Task {tid!r} files.{field} cannot contain wildcard glob {raw_path!r} (wildcards are permitted in files.read only).",
                        task_id=tid,
                        path=raw_path,
                    )
                    continue
                norm_path = normalize_repo_path(raw_path)
                if not norm_path:
                    add_error(
                        "INVALID_FILE_PATH",
                        f"Task {tid!r} files.{field} path {raw_path!r} normalizes to empty/root.",
                        task_id=tid,
                    )
                    continue
                if _path_escapes_repo_root(raw_path, norm_path):
                    add_error(
                        "PATH_TRAVERSAL_VIOLATION",
                        f"Task {tid!r} files.{field} path {raw_path!r} escapes relative repository root.",
                        task_id=tid,
                        path=raw_path,
                    )
                    continue
                matched_imm = matches_protected_pattern(norm_path, effective_immutable)
                is_harness_lock_creator = (
                    effective_topology == "tournament"
                    and field == "create"
                    and str(task.get("phase", "")).strip().lower() == "harness-lock"
                    and is_strict_int(t_lvl)
                    and (first_candidate_lvl is None or t_lvl < first_candidate_lvl)
                )
                if matched_imm is not None and not is_harness_lock_creator:
                    add_error(
                        "IMMUTABLE_HARNESS_VIOLATION",
                        f"Task {tid!r} files.{field} targets immutable harness file {raw_path!r} (matched {matched_imm!r}).",
                        task_id=tid,
                        path=norm_path,
                    )
                write_set.add(norm_path)
                fk = norm_path.lower()
                if field == "create":
                    create_fold_map.setdefault(fk, norm_path)
                    if is_strict_int(t_lvl) and not lvl_is_isolated_tourney:
                        create_display_by_fold.setdefault(fk, norm_path)
                        non_isolated_creates_by_path.setdefault(fk, {}).setdefault(
                            t_lvl, []
                        ).append(tid)
                else:
                    modify_fold_map.setdefault(fk, norm_path)

        for fk in sorted(set(create_fold_map) & set(modify_fold_map)):
            disp = create_fold_map[fk]
            add_error(
                "SAME_TASK_CREATE_MODIFY_OVERLAP",
                f"Task {tid!r} lists {disp!r} in both files.create and files.modify.",
                task_id=tid,
                path=disp,
            )

        task_write_paths[tid] = write_set

    for fk, by_lvl in sorted(non_isolated_creates_by_path.items()):
        if len(by_lvl) > 1:
            disp = create_display_by_fold[fk]
            lvls_sorted = sorted(by_lvl.keys())
            add_error(
                "CROSS_LEVEL_DUPLICATE_CREATE",
                f"File {disp!r} is listed in files.create across multiple levels {lvls_sorted}.",
                path=disp,
                levels=lvls_sorted,
            )

    # Pairwise disjointness across depth=1 tasks in the same level
    for lvl_num in sorted(tasks_by_level.keys()):
        lvl_tasks = tasks_by_level[lvl_num]
        lvl_spec = parsed_levels.get(lvl_num, {})
        isolated_candidates = lvl_spec.get("isolated_candidates") is True

        if isolated_candidates and effective_topology != "tournament":
            add_error(
                "INVALID_ISOLATED_CANDIDATES",
                f"Level {lvl_num} sets 'isolated_candidates': true, which is only valid when topology == 'tournament' (got {effective_topology!r}).",
                level=lvl_num,
            )

        allow_overlap = effective_topology == "tournament" and isolated_candidates
        if not allow_overlap:
            owners_by_path: dict[str, list[str]] = {}
            canonical_display: dict[str, str] = {}
            for task in lvl_tasks:
                tid = task["id"]
                if tid in valid_parent_by_child:
                    continue
                for norm_path in sorted(task_write_paths.get(tid, set())):
                    fold_key = norm_path.lower()
                    canonical_display.setdefault(fold_key, norm_path)
                    owners_by_path.setdefault(fold_key, []).append(tid)
            for fold_key, owners in sorted(owners_by_path.items()):
                if len(owners) > 1:
                    disp = canonical_display[fold_key]
                    add_error(
                        "FILE_OWNERSHIP_COLLISION",
                        f"Level {lvl_num} file collision on {disp!r} across tasks {owners}.",
                        level=lvl_num,
                        path=disp,
                        tasks=owners,
                    )

    # Recursive invariants (a)-(d) + L5 read-only invariant (v3.2)
    subtasks_by_parent_sublevel: dict[tuple[str, int], list[str]] = {}
    for tid, task in tasks_by_id.items():
        t_depth = task_depths[tid]
        is_l5_task = _is_l5_verification_task(task)
        if is_l5_task:
            if t_depth != 1:
                add_error(
                    "L5_SKEPTIC_DEPTH_VIOLATION",
                    f"L5 verification/skeptic task {tid!r} must have depth=1 (got depth={t_depth}).",
                    task_id=tid,
                )
            f_spec = task.get("files")
            raw_c = f_spec.get("create", []) if isinstance(f_spec, dict) else []
            raw_m = f_spec.get("modify", []) if isinstance(f_spec, dict) else []
            has_l5_writes = (
                len(task_write_paths.get(tid, set())) > 0
                or (isinstance(raw_c, list) and len(raw_c) > 0)
                or (isinstance(raw_m, list) and len(raw_m) > 0)
            )
            if has_l5_writes:
                add_error(
                    "L5_SKEPTIC_WRITE_VIOLATION",
                    f"L5 verification/skeptic task {tid!r} must be strictly read-only (files.create == [] and files.modify == []).",
                    task_id=tid,
                )
        if t_depth >= 2:
            raw_t_iso = task.get("isolation")
            raw_t_ws = task.get("Workspace", task.get("workspace"))
            t_iso_norm = raw_t_iso.strip().lower() if isinstance(raw_t_iso, str) else ""
            t_ws_norm = raw_t_ws.strip().lower() if isinstance(raw_t_ws, str) else ""
            if (
                t_iso_norm in {"worktree", "branch"}
                or (t_iso_norm and t_iso_norm not in {"shared", "share", "inherit"})
                or t_ws_norm == "branch"
                or (t_ws_norm and t_ws_norm not in {"inherit", "share", "shared"})
            ):
                add_error(
                    "NESTED_WORKTREE_COLLISION",
                    f"[NESTED_WORKTREE_FORBIDDEN] Task {tid!r} at depth={t_depth} requests isolation={raw_t_iso!r} / Workspace={raw_t_ws!r}; all depth>=2 nodes must use isolation='shared' or Workspace='inherit'/'share'.",
                    task_id=tid,
                    depth=t_depth,
                )
            t_lvl = task.get("level")
            pid = valid_parent_by_child.get(tid)
            anc_levels: list[int] = [t_lvl] if is_strict_int(t_lvl) else []
            anc_walk = pid
            seen_w: set[str] = set()
            while anc_walk is not None and anc_walk not in seen_w:
                seen_w.add(anc_walk)
                al = tasks_by_id[anc_walk].get("level")
                if is_strict_int(al):
                    anc_levels.append(al)
                anc_walk = valid_parent_by_child.get(anc_walk)
            in_candidate_lvl = (
                any(parsed_levels.get(al, {}).get("isolated_candidates") is True for al in anc_levels)
                or task.get("isolated_candidates") is True
            )
            is_readonly_scout = (
                len(task_write_paths.get(tid, set())) == 0
                and str(task.get("role", "")).strip().lower() == "research"
                and task.get("isolated_candidates") is not True
            )
            if in_candidate_lvl and not is_readonly_scout:
                add_error(
                    "NESTED_TOURNAMENT_FORBIDDEN",
                    f"Depth-{t_depth} subtask {tid!r} cannot run as a writer or candidate inside an 'isolated_candidates': true tournament level.",
                    task_id=tid,
                )
            if pid is not None:
                p_folded = {p.lower() for p in task_write_paths.get(pid, set())}
                anc_check = valid_parent_by_child.get(pid)
                seen_anc_w: set[str] = {pid}
                while anc_check is not None and anc_check not in seen_anc_w:
                    seen_anc_w.add(anc_check)
                    p_folded &= {p.lower() for p in task_write_paths.get(anc_check, set())}
                    anc_check = valid_parent_by_child.get(anc_check)
                for c_path in sorted(task_write_paths.get(tid, set())):
                    if c_path.lower() not in p_folded:
                        add_error(
                            "CHILD_WRITE_ESCALATION",
                            f"Depth-{t_depth} subtask {tid!r} writes {c_path!r} outside parent {pid!r} write ownership set.",
                            task_id=tid,
                            parent_task_id=pid,
                            path=c_path,
                        )
                subtasks_by_parent_sublevel.setdefault(
                    (pid, task_sublevels[tid]), []
                ).append(tid)

    for (pid, sublvl), sib_ids in sorted(subtasks_by_parent_sublevel.items()):
        sib_owners: dict[str, list[str]] = {}
        sib_disp: dict[str, str] = {}
        for stid in sib_ids:
            for norm_path in sorted(task_write_paths.get(stid, set())):
                fk = norm_path.lower()
                sib_disp.setdefault(fk, norm_path)
                sib_owners.setdefault(fk, []).append(stid)
        for fk, owners in sorted(sib_owners.items()):
            if len(owners) > 1:
                add_error(
                    "SUBTASK_OWNERSHIP_COLLISION",
                    f"Parent {pid!r} sublevel {sublvl} file collision on {sib_disp[fk]!r} across subtasks {owners}.",
                    parent_task_id=pid,
                    sublevel=sublvl,
                    path=sib_disp[fk],
                    tasks=owners,
                )

    # 6. Per-task verification.command + consumers & integration_test verification
    for tid, task in tasks_by_id.items():
        ver_obj = task.get("verification")
        ver_cmd = ver_obj.get("command") if isinstance(ver_obj, dict) else None
        if not isinstance(ver_cmd, str) or not ver_cmd.strip():
            add_error(
                "MISSING_TASK_VERIFICATION",
                f"Task {tid!r} must define a non-empty verification.command string.",
                task_id=tid,
            )
        elif _is_placeholder_verification(ver_cmd):
            add_error(
                "PLACEHOLDER_VERIFICATION",
                f"Task {tid!r} verification.command {ver_cmd!r} is a placeholder rather than an executable check.",
                task_id=tid,
            )
        else:
            taut_reason = _is_tautological_verification(
                ver_cmd, is_l5=_is_l5_verification_task(task)
            )
            if taut_reason is not None:
                add_error(
                    "TAUTOLOGICAL_VERIFICATION",
                    f"Task {tid!r} verification.command {ver_cmd!r} is tautological ({taut_reason}).",
                    task_id=tid,
                )

        consumers = task.get("consumers", [])
        if consumers is None:
            consumers = []
        if not isinstance(consumers, list):
            add_error(
                "INVALID_CONSUMERS",
                f"Task {tid!r} 'consumers' must be a list.",
                task_id=tid,
            )
            continue
        for c_ref in consumers:
            if (
                not isinstance(c_ref, str)
                or not c_ref.strip()
                or c_ref == tid
                or c_ref not in tasks_by_id
            ):
                add_error(
                    "INVALID_CONSUMER_REF",
                    f"Task {tid!r} consumer {c_ref!r} must be a valid existing task ID not equal to {tid!r}.",
                    task_id=tid,
                    consumer=c_ref,
                )
        if len(consumers) == 0:
            continue

        itest = task.get("integration_test")
        if not isinstance(itest, str) or not itest.strip():
            add_error(
                "MISSING_INTEGRATION_TEST",
                f"Task {tid!r} has non-empty consumers {consumers} and must define a non-empty 'integration_test'.",
                task_id=tid,
            )
            continue

        itest_str = itest.strip()
        if itest_str in tasks_by_id:
            ref_task = tasks_by_id[itest_str]
            t_lvl = task.get("level")
            ref_lvl = ref_task.get("level")
            ref_cmd = (
                ref_task.get("verification", {}).get("command", "")
                if isinstance(ref_task.get("verification"), dict)
                else ""
            )
            same_parent_downstream = (
                valid_parent_by_child.get(tid) is not None
                and valid_parent_by_child.get(tid) == valid_parent_by_child.get(itest_str)
                and is_strict_int(t_lvl)
                and t_lvl == ref_lvl
                and task_sublevels[itest_str] > task_sublevels[tid]
            )
            if not (
                (is_strict_int(t_lvl) and is_strict_int(ref_lvl) and ref_lvl > t_lvl)
                or same_parent_downstream
            ):
                add_error(
                    "INTEGRATION_TEST_NOT_DOWNSTREAM",
                    f"Task {tid!r} integration_test references task {itest_str!r} (level {ref_lvl}), which is not strictly downstream of level {t_lvl}.",
                    task_id=tid,
                )
            elif not isinstance(ref_cmd, str) or not ref_cmd.strip():
                add_error(
                    "INTEGRATION_TEST_EMPTY_COMMAND",
                    f"Task {tid!r} integration_test references task {itest_str!r}, whose verification.command is empty.",
                    task_id=tid,
                )
        elif not _is_concrete_path_or_command(itest_str):
            add_error(
                "BARE_INTEGRATION_TEST_ID",
                f"Task {tid!r} integration_test {itest_str!r} is a bare symbolic ID or placeholder without a concrete file path, runnable command, or existing downstream verification task.",
                task_id=tid,
            )

    # 7. Highest level includes an L5 wiring/skeptic verification task
    if tasks_by_level:
        max_level = max(tasks_by_level.keys())
        top_tasks = tasks_by_level[max_level]
        if not any(
            _is_l5_verification_task(t)
            and not _is_placeholder_verification(
                t.get("verification", {}).get("command", "")
            )
            for t in top_tasks
        ):
            add_error(
                "MISSING_L5_VERIFICATION",
                f"Highest level ({max_level}) must include an L5 wiring/skeptic verification task with a non-empty verification.command.",
                level=max_level,
            )

    # 8. tournament isolated_candidates width check (v3.2)
    any_task_cook_inherit = any(
        t.get("cook_mode_inherit") is True or t.get("inherit_cook_mode") is True
        for t in tasks_by_id.values()
    )
    effective_graph_cook = bool(
        force_cook_mode
        or cook_mode
        or top_cook_inherit
        or any_task_cook_inherit
        or _is_truthy_mode(graph.get("cook_mode", False))
    )
    effective_strict = bool(strict or graph.get("strict") is True)
    req_tourney_k = max(3, valid_min_fanout or 3)
    if effective_topology == "tournament":
        for lvl_num in sorted(parsed_levels.keys()):
            lvl_spec = parsed_levels[lvl_num]
            if lvl_spec.get("isolated_candidates") is not True:
                continue
            cand_tasks = [
                t
                for t in tasks_by_level.get(lvl_num, [])
                if task_depths.get(t["id"], 1) == 1
                and t["id"] not in valid_parent_by_child
                and not _is_l5_verification_task(t)
            ]
            lvl_parallel_disabled = lvl_spec.get("parallel") is False
            if len(cand_tasks) < req_tourney_k or lvl_parallel_disabled:
                cand_msg = (
                    f"Tournament level {lvl_num} with 'isolated_candidates': true requires >= {req_tourney_k} parallel candidate tasks "
                    f"(found {len(cand_tasks)} candidate task(s), parallel={lvl_spec.get('parallel', True)!r})."
                )
                if effective_graph_cook or effective_strict or valid_min_fanout is not None:
                    add_error(
                        "INSUFFICIENT_TOURNAMENT_CANDIDATES",
                        cand_msg,
                        level=lvl_num,
                        candidate_count=len(cand_tasks),
                    )
                else:
                    add_warning(
                        "INSUFFICIENT_TOURNAMENT_CANDIDATES",
                        cand_msg,
                        level=lvl_num,
                        candidate_count=len(cand_tasks),
                    )

    # 9. synthesis_studio requires >= 3 parallel divergent proposers (v3.2)
    if effective_topology == "synthesis_studio":
        marked_proposer_ids: set[str] = set()
        for tid, task in tasks_by_id.items():
            if task_depths.get(tid, 1) != 1 or tid in valid_parent_by_child:
                continue
            if _is_l5_verification_task(task):
                continue
            t_stage = " ".join(
                str(task.get(k, "") or "") for k in ("phase", "zerg_role", "role")
            )
            t_ident = " ".join(
                str(task.get(k, "") or "")
                for k in ("phase", "zerg_role", "role", "id", "title")
            )
            if PROPOSER_SUBSTR_RE.search(t_ident) and not (
                not PROPOSER_SUBSTR_RE.search(t_stage)
                and NON_PROPOSER_STAGE_RE.search(t_stage)
            ):
                marked_proposer_ids.add(tid)

        explicit_proposer_lvls = [
            ln
            for ln in sorted(parsed_levels.keys())
            if PROPOSER_SUBSTR_RE.search(
                f"{parsed_levels[ln].get('name', '')} {parsed_levels[ln].get('phase', '')}"
            )
        ]
        marked_task_lvls = [
            ln
            for ln in sorted(tasks_by_level.keys())
            if any(t["id"] in marked_proposer_ids for t in tasks_by_level[ln])
        ]

        if explicit_proposer_lvls:
            proposer_lvl = 2 if 2 in explicit_proposer_lvls else explicit_proposer_lvls[0]
        elif marked_task_lvls:
            proposer_lvl = (
                2
                if 2 in marked_task_lvls
                else max(
                    marked_task_lvls,
                    key=lambda ln: (
                        sum(
                            1
                            for t in tasks_by_level[ln]
                            if t["id"] in marked_proposer_ids
                        ),
                        -ln,
                    ),
                )
            )
        else:
            proposer_lvl = 2

        d1_candidates_in_lvl = [
            t
            for t in tasks_by_level.get(proposer_lvl, [])
            if task_depths.get(t["id"], 1) == 1
            and t["id"] not in valid_parent_by_child
            and not _is_l5_verification_task(t)
        ]
        if any(t["id"] in marked_proposer_ids for t in d1_candidates_in_lvl) and (
            proposer_lvl not in explicit_proposer_lvls and proposer_lvl != 2
        ):
            proposer_tasks = [
                t for t in d1_candidates_in_lvl if t["id"] in marked_proposer_ids
            ]
        else:
            proposer_tasks = [
                t
                for t in d1_candidates_in_lvl
                if t["id"] in marked_proposer_ids
                or not NON_PROPOSER_STAGE_RE.search(
                    f"{t.get('phase', '')} {t.get('zerg_role', '')}"
                )
            ]

        proposer_lvl_spec = parsed_levels.get(proposer_lvl, {})
        lvl_parallel_disabled = proposer_lvl_spec.get("parallel") is False
        req_prop_k = max(3, valid_min_fanout or 3)
        if len(proposer_tasks) < req_prop_k or lvl_parallel_disabled:
            prop_msg = (
                f"Topology 'synthesis_studio' requires >= {req_prop_k} parallel divergent proposer tasks in proposer level {proposer_lvl} "
                f"(found {len(proposer_tasks)} proposer task(s), parallel={proposer_lvl_spec.get('parallel', True)!r})."
            )
            if effective_graph_cook or effective_strict or valid_min_fanout is not None:
                add_error(
                    "INSUFFICIENT_SYNTHESIS_PROPOSERS",
                    prop_msg,
                    level=proposer_lvl,
                    proposer_count=len(proposer_tasks),
                )
            else:
                add_warning(
                    "INSUFFICIENT_SYNTHESIS_PROPOSERS",
                    prop_msg,
                    level=proposer_lvl,
                    proposer_count=len(proposer_tasks),
                )

    # 10. dag_swarm Cook Mode anti-serialization check (v3.2)
    if (
        effective_topology == "dag_swarm"
        and effective_graph_cook
        and tasks_by_level
    ):
        impl_task_ids: set[str] = set()
        for tid, task in tasks_by_id.items():
            if task_depths.get(tid, 1) != 1 or tid in valid_parent_by_child:
                continue
            if _is_l5_verification_task(task):
                continue
            t_lvl = task.get("level")
            t_phase = str(task.get("phase", "") or "").strip()
            lvl_name = (
                str(parsed_levels.get(t_lvl, {}).get("name", "") or "").strip()
                if is_strict_int(t_lvl)
                else ""
            )
            if FOUNDATION_STAGE_RE.match(t_phase) or FOUNDATION_STAGE_RE.match(lvl_name):
                continue
            t_role = str(task.get("role", "") or "").strip().lower()
            t_writes = task_write_paths.get(tid, set())
            if len(t_writes) == 0 and t_role in {"research", "review"}:
                continue
            impl_task_ids.add(tid)

        if len(impl_task_ids) >= 4:
            transitive_deps: dict[str, set[str]] = {}
            for tid in tasks_by_id:
                seen_deps: set[str] = set()
                seed_ids = [tid]
                raw_subs = tasks_by_id[tid].get("subtasks")
                if isinstance(raw_subs, list):
                    for st in raw_subs:
                        if isinstance(st, str) and st in tasks_by_id:
                            seed_ids.append(st)
                stack_d: list[str] = []
                for sid in seed_ids:
                    raw_d = tasks_by_id[sid].get("dependencies", [])
                    if isinstance(raw_d, list):
                        for d in raw_d:
                            if isinstance(d, str) and d in tasks_by_id and d != tid:
                                stack_d.append(d)
                while stack_d:
                    cur_d = stack_d.pop()
                    if cur_d in seen_deps:
                        continue
                    seen_deps.add(cur_d)
                    if cur_d in valid_parent_by_child:
                        p_d = valid_parent_by_child[cur_d]
                        if p_d != tid and p_d not in seen_deps:
                            stack_d.append(p_d)
                    nxt_list = tasks_by_id[cur_d].get("dependencies", [])
                    if isinstance(nxt_list, list):
                        for nxt_d in nxt_list:
                            if (
                                isinstance(nxt_d, str)
                                and nxt_d in tasks_by_id
                                and nxt_d != tid
                            ):
                                stack_d.append(nxt_d)
                transitive_deps[tid] = seen_deps

            writes_fold_by_tid: dict[str, set[str]] = {
                tid: {p.lower() for p in paths}
                for tid, paths in task_write_paths.items()
            }
            literal_reads_by_tid: dict[str, set[str]] = {}
            for tid, task in tasks_by_id.items():
                r_set: set[str] = set()
                f_obj = task.get("files")
                if isinstance(f_obj, dict) and isinstance(f_obj.get("read"), list):
                    for rp in f_obj["read"]:
                        if (
                            isinstance(rp, str)
                            and rp.strip()
                            and not has_wildcard_glob(rp)
                        ):
                            nr = normalize_repo_path(rp)
                            if nr:
                                r_set.add(nr.lower())
                literal_reads_by_tid[tid] = r_set

            def _is_causally_serialized(earlier_tid: str, later_tid: str) -> bool:
                if earlier_tid in transitive_deps.get(later_tid, set()):
                    return True
                e_writes = writes_fold_by_tid.get(earlier_tid, set())
                if not e_writes:
                    return False
                if e_writes & writes_fold_by_tid.get(later_tid, set()):
                    return True
                if e_writes & literal_reads_by_tid.get(later_tid, set()):
                    return True
                return False

            best_chain: list[tuple[int, str]] = []
            cur_chain: list[tuple[int, str]] = []
            for lvl_num in sorted(tasks_by_level.keys()):
                d1_lvl = [
                    t
                    for t in tasks_by_level[lvl_num]
                    if task_depths.get(t["id"], 1) == 1
                    and t["id"] not in valid_parent_by_child
                ]
                if len(d1_lvl) == 1 and d1_lvl[0]["id"] in impl_task_ids:
                    c_tid = d1_lvl[0]["id"]
                    if not cur_chain:
                        cur_chain = [(lvl_num, c_tid)]
                    else:
                        _, prev_tid = cur_chain[-1]
                        if _is_causally_serialized(prev_tid, c_tid):
                            cur_chain = [(lvl_num, c_tid)]
                        else:
                            cur_chain.append((lvl_num, c_tid))
                    if len(cur_chain) > len(best_chain):
                        best_chain = list(cur_chain)
                else:
                    cur_chain = []

            if len(best_chain) >= 3:
                b_lvls = [lv for lv, _ in best_chain]
                b_tids = [tid for _, tid in best_chain]
                add_error(
                    "SERIALIZED_DAG_BOTTLENECK",
                    f"Cook Mode dag_swarm serializes independent depth-1 implementation tasks {b_tids} "
                    f"1-per-level across {len(best_chain)} consecutive levels {b_lvls} without causal dependencies or file overlap.",
                    levels=b_lvls,
                    tasks=b_tids,
                )

    # 11. scout_synth Read-Many-Write-One topology check (v3.6)
    if effective_topology == "scout_synth" and tasks_by_id:
        scout_ids = [
            tid
            for tid, t in tasks_by_id.items()
            if not _is_l5_verification_task(t)
            and not FOUNDATION_STAGE_RE.match(str(t.get("phase", "") or "").strip())
            and len(task_write_paths.get(tid, set())) == 0
        ]
        writer_ids = [
            tid
            for tid, t in tasks_by_id.items()
            if not _is_l5_verification_task(t)
            and not FOUNDATION_STAGE_RE.match(str(t.get("phase", "") or "").strip())
            and len(task_write_paths.get(tid, set())) > 0
        ]
        if effective_graph_cook and len(scout_ids) < 2:
            add_error(
                "INSUFFICIENT_SCOUT_SYNTH_SCOUTS",
                f"Cook Mode 'scout_synth' requires >= 2 parallel read-only scouts/critics before synthesis (found {len(scout_ids)}).",
                scout_count=len(scout_ids),
            )
        if len(writer_ids) != 1:
            add_error(
                "SCOUT_SYNTH_MULTIPLE_WRITERS",
                f"Topology 'scout_synth' requires exactly 1 cohesive writer task (found {len(writer_ids)}: {writer_ids}).",
                writer_count=len(writer_ids),
                writers=writer_ids,
            )
        for wid in writer_ids:
            w_cnt = len(task_write_paths.get(wid, set()))
            if w_cnt > 10:
                add_error(
                    "SCOUT_SYNTH_WRITER_TOO_WIDE",
                    f"Task {wid!r} in 'scout_synth' writes {w_cnt} files (>10 coupled-slice limit); split disjoint subsystems via 'dag_swarm'.",
                    task_id=wid,
                    write_count=w_cnt,
                )

    # 12. Graph --min-fanout width & --strict / coupled_pipeline over-shattering checks (v3.7)
    if valid_min_fanout is not None and valid_min_fanout >= 2 and tasks_by_level:
        max_par_width = 0
        for lvl_num, lvl_tasks_list in tasks_by_level.items():
            lvl_spec = parsed_levels.get(lvl_num, {})
            d1_cnt = sum(
                1
                for t in lvl_tasks_list
                if task_depths.get(t["id"], 1) == 1 and t["id"] not in valid_parent_by_child
            )
            eff_w = 1 if (lvl_spec.get("parallel") is False and d1_cnt >= 1) else d1_cnt
            if eff_w > max_par_width:
                max_par_width = eff_w
        if max_par_width < valid_min_fanout:
            add_error(
                "INSUFFICIENT_GRAPH_FANOUT",
                f"Task graph max parallel width {max_par_width} is below required --min-fanout {valid_min_fanout}.",
                max_parallel_width=max_par_width,
                required_fanout=valid_min_fanout,
            )

    raw_open_ws = graph.get("open_workstreams")
    if isinstance(raw_open_ws, list):
        open_ws_ids = [str(w).strip() for w in raw_open_ws if isinstance(w, str) and str(w).strip()]
        if len(open_ws_ids) >= 2:
            covered_ws: set[str] = set()
            for t_ws in tasks_by_id.values():
                covered_ws.update(backlog_guard._extract_workstream_refs(t_ws))
            missing_ws = [w for w in open_ws_ids if w not in covered_ws]
            if missing_ws:
                add_error("WORKSTREAM_PIVOT_STARVATION", f"Task graph covers {sorted(covered_ws)} and starves open workstreams {missing_ws}.", missing_workstreams=missing_ws)

    graph_coupled_flag = bool(
        graph.get("coupled_pipeline") is True or graph.get("tightly_coupled") is True
    )
    raw_graph_rho = graph.get("coupling_ratio", graph.get("rho_x"))
    graph_high_rho = (
        isinstance(raw_graph_rho, (int, float))
        and not isinstance(raw_graph_rho, bool)
        and float(raw_graph_rho) >= 0.35
    )
    graph_shared_schema = [
        x
        for key in ("shared_contracts", "shared_fixtures", "shared_metrics")
        for x in (graph.get(key) or [])
        if isinstance(x, str) and x.strip()
    ]
    foundation_created_fold: set[str] = set()
    for tid, t in tasks_by_id.items():
        t_lvl = t.get("level")
        t_phase = str(t.get("phase", "") or "").strip()
        lvl_name = (
            str(parsed_levels.get(t_lvl, {}).get("name", "") or "").strip()
            if is_strict_int(t_lvl)
            else ""
        )
        if FOUNDATION_STAGE_RE.match(t_phase) or FOUNDATION_STAGE_RE.match(lvl_name):
            for wp in task_write_paths.get(tid, set()):
                foundation_created_fold.add(wp.lower())

    if effective_topology != "tournament" and tasks_by_level:
        for lvl_num, lvl_tasks_list in sorted(tasks_by_level.items()):
            lvl_spec = parsed_levels.get(lvl_num, {})
            if lvl_spec.get("isolated_candidates") is True or lvl_spec.get("parallel") is False:
                continue
            lvl_writers = [
                t
                for t in lvl_tasks_list
                if task_depths.get(t["id"], 1) == 1
                and t["id"] not in valid_parent_by_child
                and not _is_l5_verification_task(t)
                and len(task_write_paths.get(t["id"], set())) > 0
            ]
            if len(lvl_writers) < 4:
                continue
            lvl_coupled = bool(
                graph_coupled_flag
                or graph_high_rho
                or len(graph_shared_schema) > 0
                or lvl_spec.get("coupled_pipeline") is True
                or any(
                    t.get("coupled_pipeline") is True or t.get("tightly_coupled") is True
                    for t in lvl_writers
                )
            )
            lvl_writes_list: list[set[str]] = []
            lvl_reads_list: list[set[str]] = []
            read_hub_counts: dict[str, int] = {}
            all_lvl_writes: set[str] = set()
            for wt in lvl_writers:
                w_fold = {p.lower() for p in task_write_paths.get(wt["id"], set())}
                lvl_writes_list.append(w_fold)
                all_lvl_writes.update(w_fold)
                r_fold: set[str] = set()
                f_obj = wt.get("files")
                if isinstance(f_obj, dict) and isinstance(f_obj.get("read"), list):
                    for rp in f_obj["read"]:
                        if isinstance(rp, str) and rp.strip() and not has_wildcard_glob(rp):
                            nr = normalize_repo_path(rp)
                            if nr:
                                r_fold.add(nr.lower())
                lvl_reads_list.append(r_fold)
                for rf in r_fold:
                    if rf not in foundation_created_fold:
                        read_hub_counts[rf] = read_hub_counts.get(rf, 0) + 1
            cross_rw = 0
            for idx_a, wa in enumerate(lvl_writes_list):
                for idx_b, rb in enumerate(lvl_reads_list):
                    if idx_a != idx_b:
                        cross_rw += len(wa & rb)
            shared_non_found_hubs = [p for p, c in read_hub_counts.items() if c >= 2]
            if lvl_coupled or (effective_strict and (cross_rw > 0 or (len(shared_non_found_hubs) >= 2 and len(all_lvl_writes) <= 10))):
                add_error(
                    "OVER_SHATTERED_COUPLED_PIPELINE",
                    f"Level {lvl_num} shatters a tightly coupled pipeline across {len(lvl_writers)} concurrent writers; "
                    "route to 'scout_synth' (read-many-write-one) or isolated 'tournament' candidates.",
                    level=lvl_num,
                    writer_count=len(lvl_writers),
                )

    ok = len(errors) == 0
    return {
        "ok": ok,
        "valid": ok,
        "subcommand": "graph",
        "topology": effective_topology,
        "max_depth": effective_max_depth,
        "task_count": len(tasks_by_id),
        "token_estimates": token_estimates,
        "errors": errors,
        "warnings": warnings,
        "diagnostics": diagnostics,
    }


def _is_truthy_mode(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val != 0
    if isinstance(val, str):
        return val.strip().lower() not in {"", "0", "false", "off", "no", "none"}
    return bool(val)


def _extract_delegation_write_paths(
    raw_item: dict[str, Any],
    item: dict[str, Any],
    metadata: dict[str, Any],
) -> set[str] | None:
    for container in (item, raw_item, metadata):
        if "files" in container and container["files"] is not None:
            files_obj = container["files"]
            if isinstance(files_obj, dict):
                paths: set[str] = set()
                for w_field in ("create", "modify", "write", "owned_writes", "files_owned"):
                    w_list = files_obj.get(w_field, [])
                    if isinstance(w_list, list):
                        for p in w_list:
                            if isinstance(p, str) and p.strip():
                                norm = normalize_repo_path(p)
                                paths.add((norm or p.strip()).lower())
                return paths
            if isinstance(files_obj, list):
                return {
                    (normalize_repo_path(p) or p.strip()).lower()
                    for p in files_obj
                    if isinstance(p, str) and p.strip()
                }
    for container in (item, raw_item, metadata):
        for alt_key in ("write_files", "owned_files", "owned_writes", "files_owned", "writes"):
            if isinstance(container.get(alt_key), list):
                return {
                    (normalize_repo_path(p) or p.strip()).lower()
                    for p in container[alt_key]
                    if isinstance(p, str) and p.strip()
                }
    return None


def _extract_delegation_write_count(
    raw_item: dict[str, Any],
    item: dict[str, Any],
    metadata: dict[str, Any],
) -> int | None:
    paths = _extract_delegation_write_paths(raw_item, item, metadata)
    return len(paths) if paths is not None else None


def _classify_exempt_single_role(text: str, *, allow_impl_words: bool = True) -> str | None:
    if EXEMPT_REMEDIATION_RE.search(text):
        return "remediation"
    if EXEMPT_SYNTHESIS_RE.search(text):
        if not allow_impl_words and re.search(r"\bimplement\s+all\b", text, re.IGNORECASE):
            return None
        return "synthesis"
    if EXEMPT_L5_SKEPTIC_RE.search(text):
        if not allow_impl_words and re.search(r"\bimplement\b", text, re.IGNORECASE):
            return None
        return "l5_skeptic"
    return None


def _is_exempt_single_cook_worker(
    raw_item: dict[str, Any],
    item: dict[str, Any],
    metadata: dict[str, Any],
    *,
    wrapper_coupled_pipeline: bool = False,
    has_companion_scouts: bool = False,
) -> bool:
    write_count = _extract_delegation_write_count(raw_item, item, metadata)
    is_coupled_pipeline_flag = bool(
        wrapper_coupled_pipeline
        or has_companion_scouts
        or any(
            c.get("coupled_pipeline") is True or c.get("tightly_coupled") is True
            for c in (item, raw_item, metadata)
        )
    )

    def _valid_for_kind(kind: str | None) -> bool:
        if kind is None:
            return False
        if kind == "l5_skeptic" and write_count is not None and write_count > 0:
            return False
        return True

    for container in (item, raw_item, metadata):
        afr = container.get("adaptive_fanout_reason")
        if isinstance(afr, str):
            afr_norm = afr.strip().lower()
            if afr_norm in {"read_many_write_one_pipeline", "scout_synth_writer"}:
                if write_count is None or (0 <= write_count <= 10):
                    return True
            elif afr_norm in {
                "coupled_single_slice",
                "coupled_single_file",
                "deliverable_falsifier",
                "l1_harness_lock",
            }:
                if write_count is None or write_count <= 1:
                    return True
                if (
                    afr_norm == "coupled_single_slice"
                    and is_coupled_pipeline_flag
                    and 1 <= write_count <= 10
                ):
                    return True

    if write_count is not None and write_count > 1:
        return False

    structured_vals: list[str] = []
    for container in (item, raw_item, metadata):
        for key in ("zerg_role", "phase", "subagent_role", "task_type"):
            val = container.get(key)
            if isinstance(val, str) and val.strip():
                structured_vals.append(val.strip())

    if structured_vals:
        for v in structured_vals:
            matched_kind = _classify_exempt_single_role(v)
            if _valid_for_kind(matched_kind):
                return True
        if all(NON_EXEMPT_ZERG_PHASE_RE.match(v) for v in structured_vals):
            return False

    for container in (item, raw_item, metadata):
        r_val = container.get("role", container.get("Role"))
        if isinstance(r_val, str) and r_val.strip().lower() == "review":
            if write_count is None or write_count == 0:
                return True
        for key in ("id", "task_id", "title", "Role", "role"):
            val = container.get(key)
            if isinstance(val, str) and val.strip():
                matched_kind = _classify_exempt_single_role(
                    val.strip(), allow_impl_words=(key in {"id", "task_id", "role"})
                )
                if _valid_for_kind(matched_kind):
                    return True

    prompt_fields = (
        item.get("task"),
        raw_item.get("task"),
        item.get("prompt"),
        raw_item.get("prompt"),
        item.get("Prompt"),
        raw_item.get("Prompt"),
        item.get("brief"),
        raw_item.get("brief"),
    )
    for pf in prompt_fields:
        if not isinstance(pf, str) or not pf.strip():
            continue
        for line in pf.splitlines()[:20]:
            m_hdr = PROMPT_ROLE_HEADER_RE.match(line)
            if m_hdr:
                matched_kind = _classify_exempt_single_role(m_hdr.group(1))
                if _valid_for_kind(matched_kind):
                    return True
            m_you = PROMPT_YOU_ARE_RE.match(line)
            if m_you:
                you_role = m_you.group(1).strip()
                if not re.search(
                    r"\b(?:implementation\s+worker|catch[-_ ]?all|general\s+worker)\b",
                    you_role,
                    re.IGNORECASE,
                ):
                    matched_kind = _classify_exempt_single_role(
                        you_role, allow_impl_words=False
                    )
                    if _valid_for_kind(matched_kind):
                        return True

    return False


def validate_delegation_data(
    data: Any,
    *,
    force_quality_mode: bool = False,
    force_cook_mode: bool = False,
    cook_mode: bool = False,
    quality_mode: bool = False,
    min_fanout: int | None = None,
    max_depth: int | None = None,
    free_disk_gb: float | None = None,
    min_disk_gb: float = 12.0,
    allow_frontier_models: bool = False,
    speed_sensitive: bool = False,
    latency_critical: bool = False,
    allow_argon: bool = False,
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    diagnostics: list[dict[str, Any]] = []

    def add_error(code: str, message: str, **meta: Any) -> None:
        errors.append(f"[{code}] {message}")
        diagnostics.append({"severity": "error", "code": code, "message": message, **meta})

    effective_force_cook = bool(force_cook_mode or cook_mode)
    effective_force_quality = bool(force_quality_mode or quality_mode)

    valid_min_fanout: int | None = None
    if min_fanout is not None:
        if not is_strict_int(min_fanout) or min_fanout < 1:
            add_error(
                "INVALID_MIN_FANOUT",
                f"'min_fanout' must be an integer >= 1 (got {min_fanout!r}).",
            )
        else:
            valid_min_fanout = min_fanout

    wrapper_quality = False
    wrapper_cook = False
    wrapper_coupled_pipeline = False
    wrapper_topology = ""
    wrapper_isolated_candidates = False
    wrapper_max_depth = 2
    wrapper_allow_frontier = bool(allow_frontier_models)
    wrapper_speed_sensitive = bool(speed_sensitive or latency_critical)
    wrapper_latency_critical = bool(latency_critical)
    wrapper_allow_argon = bool(allow_argon)
    if max_depth is not None:
        if not is_strict_int(max_depth) or max_depth < 1:
            add_error(
                "INVALID_MAX_DEPTH",
                f"'max_depth' must be an integer >= 1 (got {max_depth!r}).",
            )
        else:
            wrapper_max_depth = max_depth
    wrapper_multi_workstream = False
    wrapper_expected_parallel_width: int | None = None
    has_invalid_fanout_config = min_fanout is not None and valid_min_fanout is None

    def _validate_fanout_dict_fields(
        container: dict[str, Any], ctx_name: str
    ) -> tuple[bool, int | None]:
        nonlocal has_invalid_fanout_config
        mw_val = False
        epw_val: int | None = None
        if "multi_workstream" in container:
            raw_mw = container["multi_workstream"]
            if not isinstance(raw_mw, bool):
                add_error(
                    "INVALID_MULTI_WORKSTREAM",
                    f"{ctx_name} 'multi_workstream' must be a boolean (got {raw_mw!r}).",
                )
                has_invalid_fanout_config = True
            else:
                mw_val = raw_mw
        if "expected_parallel_width" in container:
            raw_epw = container["expected_parallel_width"]
            if not is_strict_int(raw_epw) or raw_epw < 1:
                add_error(
                    "INVALID_EXPECTED_PARALLEL_WIDTH",
                    f"{ctx_name} 'expected_parallel_width' must be an integer >= 1 (got {raw_epw!r}).",
                )
                has_invalid_fanout_config = True
            else:
                epw_val = raw_epw
        return mw_val, epw_val

    payloads: list[Any]
    if isinstance(data, list):
        payloads = data
    elif isinstance(data, dict):
        is_wrapper = isinstance(data.get("payloads"), list) or isinstance(
            data.get("delegations"), list
        )
        if is_wrapper:
            wrapper_quality = _is_truthy_mode(data.get("quality_mode", False))
            wrapper_cook = _is_truthy_mode(data.get("cook_mode", False))
            wrapper_coupled_pipeline = bool(
                data.get("coupled_pipeline") is True
                or data.get("tightly_coupled") is True
            )
            if isinstance(data.get("topology"), str):
                wrapper_topology = data["topology"].strip().lower()
            wrapper_isolated_candidates = bool(data.get("isolated_candidates") is True)
            if "recursive_swarm" in data and data["recursive_swarm"] is not None:
                if not isinstance(data["recursive_swarm"], bool):
                    add_error(
                        "INVALID_MAX_DEPTH",
                        f"Wrapper 'recursive_swarm' must be a boolean (got {data['recursive_swarm']!r}).",
                    )
                elif data["recursive_swarm"] is True and max_depth is None and data.get("max_depth") is None:
                    wrapper_max_depth = 3
            wrapper_allow_frontier = wrapper_allow_frontier or bool(
                data.get("allow_frontier_models") is True
                or data.get("user_provider_override") is True
                or data.get("explicit_user_override") is True
            )
            wrapper_latency_critical = wrapper_latency_critical or bool(data.get("latency_critical") is True or data.get("very_simple") is True)
            wrapper_speed_sensitive = wrapper_speed_sensitive or wrapper_latency_critical or bool(data.get("speed_sensitive") is True or data.get("fast") is True)
            wrapper_allow_argon = wrapper_allow_argon or bool(data.get("allow_argon") is True or data.get("user_requested_argon") is True)
            if "max_depth" in data and data["max_depth"] is not None and max_depth is None:
                raw_w_md = data["max_depth"]
                if not is_strict_int(raw_w_md) or raw_w_md < 1:
                    add_error(
                        "INVALID_MAX_DEPTH",
                        f"Wrapper 'max_depth' must be an integer >= 1 (got {raw_w_md!r}).",
                    )
                else:
                    wrapper_max_depth = raw_w_md
            for ck_key in ("cook_mode_inherit", "inherit_cook_mode"):
                if ck_key in data and data[ck_key] is not None:
                    if not isinstance(data[ck_key], bool):
                        add_error(
                            "COOK_MODE_INHERITANCE_VIOLATION",
                            f"Wrapper {ck_key!r} must be a boolean (got {data[ck_key]!r}).",
                        )
                    elif data[ck_key] is True:
                        wrapper_cook = True
            wrapper_multi_workstream, wrapper_expected_parallel_width = (
                _validate_fanout_dict_fields(data, "Delegation wrapper")
            )
            payloads = (
                data["payloads"]
                if isinstance(data.get("payloads"), list)
                else data["delegations"]
            )
        else:
            wrapper_multi_workstream, wrapper_expected_parallel_width = (
                _validate_fanout_dict_fields(data, "Delegation payload")
            )
            payloads = [data]
    else:
        add_error(
            "INVALID_PAYLOAD_ROOT",
            "Delegation input must be a JSON object or non-empty list of objects.",
        )
        return {
            "ok": False,
            "valid": False,
            "subcommand": "delegation",
            "payload_count": 0,
            "errors": errors,
            "warnings": warnings,
            "diagnostics": diagnostics,
        }

    if len(payloads) == 0:
        add_error("EMPTY_PAYLOADS", "Delegation payload list cannot be empty.")

    any_item_cook_active = False
    any_item_multi_workstream = False
    item_expected_widths: list[int] = []
    parsed_items_for_exemption: list[tuple[dict[str, Any], dict[str, Any], dict[str, Any]]] = []
    cohesive_writer_labels: list[str] = []
    tournament_writer_records: list[dict[str, Any]] = []
    deleg_hierarchy_nodes: list[dict[str, Any]] = []
    deleg_writes_by_id: dict[str, set[str]] = {}
    any_item_declares_tournament = wrapper_topology == "tournament" or wrapper_isolated_candidates

    for idx, raw_item in enumerate(payloads):
        label = f"payload[{idx}]"
        if not isinstance(raw_item, dict):
            add_error("INVALID_PAYLOAD_ITEM", f"{label} must be a JSON object.", index=idx)
            continue

        # Unwrap MCP Arguments wrapper if present
        item = raw_item
        if "target" not in item and isinstance(item.get("Arguments"), dict):
            item = item["Arguments"]
        elif "target" not in item and isinstance(item.get("arguments"), dict):
            item = item["arguments"]

        title = item.get("title", raw_item.get("title"))
        if isinstance(title, str) and title.strip():
            label = f"payload[{idx}] ({title.strip()})"

        metadata_early = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
        parsed_items_for_exemption.append((raw_item, item, metadata_early))
        if isinstance(data, list):
            item_mw, item_epw = _validate_fanout_dict_fields(raw_item, label)
            if item is not raw_item:
                inner_mw, inner_epw = _validate_fanout_dict_fields(item, label)
                item_mw = item_mw or inner_mw
                if inner_epw is not None:
                    item_epw = max(item_epw or 0, inner_epw)
            any_item_multi_workstream = any_item_multi_workstream or item_mw
            if item_epw is not None:
                item_expected_widths.append(item_epw)
        elif isinstance(data, dict) and (
            isinstance(data.get("payloads"), list)
            or isinstance(data.get("delegations"), list)
        ):
            if "multi_workstream" in raw_item or "expected_parallel_width" in raw_item:
                item_mw, item_epw = _validate_fanout_dict_fields(raw_item, label)
                any_item_multi_workstream = any_item_multi_workstream or item_mw
                if item_epw is not None:
                    item_expected_widths.append(item_epw)

        target = item.get("target")
        is_native_subagent = not isinstance(target, dict) and isinstance(
            item.get("TypeName"), str
        )
        if is_native_subagent:
            type_name = item["TypeName"].strip()
            if not type_name:
                add_error(
                    "INVALID_SUBAGENT_TYPE",
                    f"{label}: native invoke_subagent 'TypeName' must be a non-empty string.",
                    index=idx,
                )
            raw_sub_role = item.get("Role", raw_item.get("Role"))
            if not isinstance(raw_sub_role, str) or not raw_sub_role.strip():
                add_error(
                    "MISSING_SUBAGENT_ROLE",
                    f"{label}: native invoke_subagent requires a non-empty 'Role' string.",
                    index=idx,
                )
                add_error(
                    "MISSING_DELEGATION_ROLE",
                    f"{label}: delegation requires a non-empty 'Role' or 'role' string.",
                    index=idx,
                )
            raw_sub_prompt = item.get("Prompt", raw_item.get("Prompt"))
            if not isinstance(raw_sub_prompt, str) or not raw_sub_prompt.strip():
                add_error(
                    "MISSING_SUBAGENT_PROMPT",
                    f"{label}: native invoke_subagent requires a non-empty 'Prompt' string.",
                    index=idx,
                )
            raw_nat_model = item.get("Model", raw_item.get("Model", "inherit"))
            if not isinstance(raw_nat_model, str) or raw_nat_model.strip() not in {
                "inherit",
                "pro",
                "flash",
                "flash_lite",
            }:
                add_error(
                    "INVALID_NATIVE_MODEL",
                    f"{label}: native invoke_subagent 'Model' must be one of ['flash', 'flash_lite', 'inherit', 'pro'] (got {raw_nat_model!r}).",
                    index=idx,
                )
                model_str = ""
                thought_level = ""
            else:
                model_str = raw_nat_model.strip()
                thought_level = (
                    "low"
                    if model_str == "flash_lite"
                    else ("medium" if model_str == "flash" else "high")
                )
                if "flash" in model_str.lower():
                    add_error(
                        "QUALITY_MODE_FLASH_MODEL",
                        f"{label}: flash model {model_str!r} is strictly forbidden across ALL roles including research scouts; use Model='inherit' or 'pro' (gemini-4-carbon high).",
                        index=idx,
                        model=model_str,
                    )
            raw_ws = item.get("Workspace", raw_item.get("Workspace", "inherit"))
            if not isinstance(raw_ws, str) or raw_ws.strip() not in {
                "inherit",
                "branch",
                "share",
            }:
                add_error(
                    "INVALID_NATIVE_WORKSPACE",
                    f"{label}: native invoke_subagent 'Workspace' must be one of ['branch', 'inherit', 'share'] (got {raw_ws!r}).",
                    index=idx,
                )
            provider = "emulated_antigravity"
            options = {}
        elif not isinstance(target, dict):
            add_error(
                "MISSING_TARGET",
                f"{label}: missing required 'target' object with providerInstanceId='emulated_antigravity'.",
                index=idx,
            )
            continue
        else:
            item_allow_frontier = bool(
                wrapper_allow_frontier
                or item.get("allow_frontier_models") is True
                or raw_item.get("allow_frontier_models") is True
                or metadata_early.get("allow_frontier_models") is True
                or item.get("user_provider_override") is True
                or raw_item.get("user_provider_override") is True
                or metadata_early.get("user_provider_override") is True
                or item.get("explicit_user_override") is True
                or raw_item.get("explicit_user_override") is True
                or metadata_early.get("explicit_user_override") is True
            )
            provider = target.get("providerInstanceId")
            if provider != "emulated_antigravity":
                if not item_allow_frontier or not isinstance(provider, str) or not provider.strip():
                    if provider in FORBIDDEN_PROVIDERS:
                        add_error(
                            "FORBIDDEN_METERED_PROVIDER",
                            f"{label}: target.providerInstanceId={provider!r} is forbidden unless allow_frontier_models=true or explicit user override is set.",
                            index=idx,
                            provider=provider,
                        )
                    else:
                        add_error(
                            "INVALID_PROVIDER_LOCK",
                            f"{label}: target.providerInstanceId must equal 'emulated_antigravity' (got {provider!r}).",
                            index=idx,
                            provider=provider,
                        )

            model = target.get("model")
            if not isinstance(model, str) or not model.strip():
                add_error(
                    "MISSING_MODEL",
                    f"{label}: target.model must be an explicit non-empty model string.",
                    index=idx,
                )
                model_str = ""
            else:
                model_str = model.strip()
                low_model = model_str.lower()
                item_allow_argon = wrapper_allow_argon or bool(item.get("allow_argon") is True or raw_item.get("allow_argon") is True or item.get("user_requested_argon") is True or raw_item.get("user_requested_argon") is True)
                item_lat_crit = wrapper_latency_critical or bool(item.get("latency_critical") is True or raw_item.get("latency_critical") is True or item.get("very_simple") is True)
                item_speed_sens = wrapper_speed_sensitive or item_lat_crit or bool(item.get("speed_sensitive") is True or raw_item.get("speed_sensitive") is True or item.get("fast") is True)
                if low_model == "gemini-auto":
                    add_error(
                        "INVALID_EMULATED_MODEL" if provider == "emulated_antigravity" else "FORBIDDEN_AUTO_MODEL",
                        f"{label}: target.model={model_str!r} is hard-banned across all providers.",
                        index=idx,
                        model=model_str,
                    )
                elif low_model == "gemini-4-argon" and not item_allow_argon:
                    add_error(
                        "INVALID_EMULATED_MODEL" if provider == "emulated_antigravity" else "FORBIDDEN_AUTO_MODEL",
                        f"{label}: target.model={model_str!r} must never be auto-selected; pass --allow-argon / user_requested_argon=True only when explicitly requested by the user.",
                        index=idx,
                        model=model_str,
                    )
                elif provider == "emulated_antigravity" and model_str not in ALLOWED_EMULATED_MODELS and not (low_model == "gemini-4-argon" and item_allow_argon):
                    add_error(
                        "INVALID_EMULATED_MODEL",
                        f"{label}: target.model={model_str!r} is not a valid emulated_antigravity model {sorted(ALLOWED_EMULATED_MODELS)}.",
                        index=idx,
                        model=model_str,
                    )

            options = target.get("options")
            if provider == "emulated_antigravity" or not item_allow_frontier:
                if not isinstance(options, dict) or "thought_level" not in options:
                    add_error(
                        "MISSING_THOUGHT_LEVEL",
                        f"{label}: target.options.thought_level must be explicitly set (omitting defaults emulated_antigravity to 'low').",
                        index=idx,
                    )
                    thought_level = ""
                else:
                    raw_tl = options.get("thought_level")
                    if not isinstance(raw_tl, str) or raw_tl not in ALLOWED_THOUGHT_LEVELS:
                        add_error(
                            "INVALID_THOUGHT_LEVEL",
                            f"{label}: target.options.thought_level must be one of {sorted(ALLOWED_THOUGHT_LEVELS)} (got {raw_tl!r}).",
                            index=idx,
                        )
                        thought_level = ""
                    else:
                        thought_level = raw_tl
                if (item_speed_sens or item_lat_crit) and low_model == "gemini-4-carbon":
                    add_error(
                        "CARBON_ON_SPEED_SENSITIVE_TASK",
                        f"{label}: gemini-4-carbon is forbidden on speed-sensitive/latency-critical tasks; use gemini-4-neon ('xhigh') or gemini-4-hydrogen ('xhigh').",
                        index=idx,
                        model=model_str,
                    )
                elif item_lat_crit and provider == "emulated_antigravity" and low_model in ALLOWED_EMULATED_MODELS and low_model != "gemini-4-hydrogen":
                    add_error(
                        "LATENCY_CRITICAL_REQUIRES_HYDROGEN",
                        f"{label}: simple/latency-critical task requires gemini-4-hydrogen ('xhigh'), got {model_str!r}.",
                        index=idx,
                        model=model_str,
                    )
                if thought_level == "xhigh" and model_str not in XHIGH_COMPATIBLE_MODELS:
                    add_error(
                        "INCOMPATIBLE_XHIGH_MODEL",
                        f"{label}: thought_level='xhigh' is valid only on {sorted(XHIGH_COMPATIBLE_MODELS)} (rejected on model {model_str!r}).",
                        index=idx,
                        model=model_str,
                    )
            else:
                thought_level = ""
                if isinstance(options, dict) and "thought_level" in options:
                    raw_tl = options.get("thought_level")
                    if not isinstance(raw_tl, str) or raw_tl not in ALLOWED_THOUGHT_LEVELS:
                        add_error(
                            "INVALID_THOUGHT_LEVEL",
                            f"{label}: target.options.thought_level must be one of {sorted(ALLOWED_THOUGHT_LEVELS)} (got {raw_tl!r}).",
                            index=idx,
                        )
                    else:
                        thought_level = raw_tl

        metadata = metadata_early
        item_max_depth = wrapper_max_depth
        for container_md in (item, raw_item, metadata):
            if container_md.get("recursive_swarm") is True and max_depth is None:
                item_max_depth = max(item_max_depth, 3)
            if "max_depth" in container_md and container_md["max_depth"] is not None and max_depth is None:
                cand_md = container_md["max_depth"]
                if not is_strict_int(cand_md) or cand_md < 1 or cand_md > 64:
                    add_error(
                        "INVALID_MAX_DEPTH",
                        f"{label}: 'max_depth' must be an integer in 1..64 (got {cand_md!r}).",
                        index=idx,
                    )
                else:
                    item_max_depth = cand_md

        raw_depth = item.get("depth") if "depth" in item else raw_item.get("depth", metadata.get("depth"))
        eff_depth = 1
        if raw_depth is not None:
            if not is_strict_int(raw_depth) or raw_depth < 1 or raw_depth > item_max_depth:
                add_error(
                    "DELEGATION_DEPTH_EXCEEDED",
                    f"{label}: delegation depth={raw_depth!r} must be in 1..{item_max_depth}.",
                    index=idx,
                    depth=raw_depth,
                )
                if is_strict_int(raw_depth) and raw_depth >= 1:
                    eff_depth = raw_depth
            else:
                eff_depth = raw_depth

        raw_isolation = item.get("isolation") if "isolation" in item else raw_item.get("isolation")
        raw_workspace = item.get("Workspace") if "Workspace" in item else raw_item.get("Workspace")
        d_iso_chk = raw_isolation.strip().lower() if isinstance(raw_isolation, str) else ""
        d_ws_chk = raw_workspace.strip().lower() if isinstance(raw_workspace, str) else ""
        if eff_depth >= 2 and (
            d_iso_chk in {"worktree", "branch"}
            or (d_iso_chk and d_iso_chk not in {"shared", "share", "inherit"})
            or d_ws_chk == "branch"
            or (d_ws_chk and d_ws_chk not in {"inherit", "share", "shared"})
        ):
            add_error(
                "NESTED_WORKTREE_COLLISION",
                f"[NESTED_WORKTREE_FORBIDDEN] {label}: isolation={raw_isolation!r} or Workspace={raw_workspace!r} is forbidden at depth={eff_depth} (depth>=2 writers must use isolation='shared' or Workspace='inherit'/'share').",
                index=idx,
                depth=eff_depth,
            )

        inherit_vals = [
            v
            for v in (
                item.get("inherit_cook_mode"),
                raw_item.get("inherit_cook_mode"),
                item.get("cook_mode_inherit"),
                raw_item.get("cook_mode_inherit"),
                options.get("inherit_cook_mode") if isinstance(options, dict) else None,
                metadata.get("inherit_cook_mode"),
            )
            if v is not None
        ]
        explicit_false = any(v is False or not isinstance(v, bool) for v in inherit_vals)
        explicit_true = any(v is True for v in inherit_vals) and not explicit_false
        prompt_fields = (
            item.get("task"),
            raw_item.get("task"),
            item.get("prompt"),
            raw_item.get("prompt"),
            item.get("Prompt"),
            raw_item.get("Prompt"),
            item.get("brief"),
            raw_item.get("brief"),
        )
        has_cook_prompt = any(
            isinstance(pf, str) and "full zerg cook mode" in pf.lower()
            for pf in prompt_fields
        )

        cook_active = (
            effective_force_cook
            or wrapper_cook
            or explicit_true
            or has_cook_prompt
            or _is_truthy_mode(raw_item.get("cook_mode", False))
            or _is_truthy_mode(item.get("cook_mode", False))
            or (
                isinstance(options, dict)
                and _is_truthy_mode(options.get("cook_mode", False))
            )
            or _is_truthy_mode(metadata.get("cook_mode", False))
        )

        if cook_active:
            any_item_cook_active = True
            if explicit_false or not (explicit_true or has_cook_prompt):
                add_error(
                    "MISSING_COOK_MODE_INHERITANCE",
                    f"{label}: active Cook Mode requires inherit_cook_mode=True or 'FULL ZERG COOK MODE' in the task prompt.",
                    index=idx,
                )
            non_empty_prompts = [
                pf for pf in prompt_fields if isinstance(pf, str) and pf.strip()
            ]
            if non_empty_prompts:
                combined_prompt = "\n".join(non_empty_prompts)
                has_read_instr = bool(
                    re.search(r"\bread(?:_file|ing)?\b", combined_prompt, re.IGNORECASE)
                )
                has_exact_zerg_md = bool(
                    re.search(
                        r"(?<![\{A-Za-z0-9_~.:/\\])(?:[A-Za-z]:[/\\]|/)(?:[^\s`\"'<>\{\}]+[/\\])?zerg[/\\]skill\.md\b",
                        combined_prompt,
                        re.IGNORECASE,
                    )
                )
                has_exact_relentless_md = bool(
                    re.search(
                        r"(?<![\{A-Za-z0-9_~.:/\\])(?:[A-Za-z]:[/\\]|/)(?:[^\s`\"'<>\{\}]+[/\\])?relentless-goal[/\\]skill\.md\b",
                        combined_prompt,
                        re.IGNORECASE,
                    )
                )
                if not (has_read_instr and has_exact_zerg_md and has_exact_relentless_md):
                    add_error(
                        "MISSING_DIRECT_SKILL_FILE_PATH",
                        f"{label}: active Cook Mode prompts must instruct the subagent to read SKILL.md directly and pass exact absolute paths to both zerg/SKILL.md and relentless-goal/SKILL.md.",
                        index=idx,
                    )
        elif explicit_false:
            add_error(
                "COOK_MODE_INHERITANCE_VIOLATION",
                f"{label}: inherit_cook_mode/cook_mode_inherit must be a boolean when set.",
                index=idx,
            )

        quality_active = (
            cook_active
            or effective_force_quality
            or wrapper_quality
            or _is_truthy_mode(raw_item.get("quality_mode", False))
            or _is_truthy_mode(item.get("quality_mode", False))
            or (
                isinstance(options, dict)
                and _is_truthy_mode(options.get("quality_mode", False))
            )
            or _is_truthy_mode(metadata.get("quality_mode", False))
        )

        if "role" in item and item["role"] is not None:
            raw_role = item["role"]
        elif "role" in raw_item and raw_item["role"] is not None:
            raw_role = raw_item["role"]
        elif is_native_subagent:
            raw_role = "research" if item["TypeName"].strip() == "research" else "general"
        else:
            raw_role = None

        alt_cap_role = item.get("Role", raw_item.get("Role"))
        has_alt_cap_role = isinstance(alt_cap_role, str) and bool(alt_cap_role.strip())

        if raw_role is None:
            role = ""
            if not is_native_subagent and not has_alt_cap_role:
                add_error(
                    "MISSING_DELEGATION_ROLE",
                    f"{label}: missing required non-empty 'role' (or 'Role') string.",
                    index=idx,
                )
        elif not isinstance(raw_role, str):
            add_error(
                "INVALID_DELEGATION_ROLE",
                f"{label}: role={raw_role!r} must be a string in {sorted(ALLOWED_T3_ROLES)}.",
                index=idx,
                role=raw_role,
            )
            role = ""
        else:
            role = raw_role.strip().lower()
            if not role:
                add_error(
                    "MISSING_DELEGATION_ROLE",
                    f"{label}: 'role' cannot be empty or whitespace.",
                    index=idx,
                )
            elif role not in ALLOWED_T3_ROLES:
                add_error(
                    "INVALID_DELEGATION_ROLE",
                    f"{label}: role={raw_role!r} is invalid; T3 delegate_task requires one of {sorted(ALLOWED_T3_ROLES)}.",
                    index=idx,
                    role=raw_role,
                )

        is_non_research = role in QUALITY_STRICT_ROLES or (
            role != "research" and quality_active
        )

        role_display = role or "unspecified"
        if model_str and "flash" in model_str.lower() and not is_native_subagent:
            add_error(
                "QUALITY_MODE_FLASH_MODEL",
                f"{label}: flash model {model_str!r} is strictly forbidden across ALL roles including {role_display!r}; use gemini-4-carbon with thought_level='high' (or gemini-4-neon / gemini-4-hydrogen 'xhigh').",
                index=idx,
                role=role_display,
                model=model_str,
            )
        if quality_active and thought_level == "low":
            add_error(
                "QUALITY_MODE_LOW_THOUGHT",
                f"{label}: thought_level='low' is rejected for role {role_display!r} when quality_mode or cook_mode is active; use 'high' (or 'xhigh' on neon/hydrogen).",
                index=idx,
                role=role_display,
            )

        # Raw transport delimiter & Windows <appDataDir> research sandbox ACL checks (v3.7)
        combined_prompt_all = "\n".join(
            pf for pf in prompt_fields if isinstance(pf, str) and pf
        )
        if combined_prompt_all and any(
            delim in combined_prompt_all for delim in RAW_TRANSPORT_DELIMITERS
        ):
            add_error(
                "RAW_TRANSPORT_TAG_IN_PROMPT",
                f"{label}: prompt contains raw transport delimiter tag that triggers proxy stripping; construct delimiter literals dynamically.",
                index=idx,
            )

        read_paths_joined = ""
        for container_f in (item, raw_item, metadata):
            f_spec = container_f.get("files")
            if isinstance(f_spec, dict) and isinstance(f_spec.get("read"), list):
                read_paths_joined += "\n" + "\n".join(
                    rp for rp in f_spec["read"] if isinstance(rp, str)
                )
        appdata_scan_text = f"{combined_prompt_all}\n{read_paths_joined}".replace("\\", "/").lower()
        if (
            is_native_subagent
            and item["TypeName"].strip().lower() == "research"
            and ("userdata/providers/antigravity" in appdata_scan_text or "antigravity-acp/brain" in appdata_scan_text)
        ):
            add_error(
                "APPDATA_RESEARCH_ACL_HAZARD",
                f"{label}: TypeName='research' hits sandbox ACL blocks on 'userdata/providers/antigravity' / 'antigravity-acp/brain'; use TypeName='self' with Model='inherit'.",
                index=idx,
            )
        if "emulatedantigravity/blocked" in read_paths_joined.replace("\\", "/").lower():
            add_error(
                "RAW_BLOCKED_DUMP_READ",
                f"{label}: files.read targets raw EmulatedAntigravity/blocked/ dump; inspect via redacted Python regex scripts only.",
                index=idx,
            )
        if combined_prompt_all:
            norm_p_b = combined_prompt_all.replace("\\", "/")
            clauses_b = re.split(
                r"[\r\n;!?]+|\.(?:\s+|$)|\s+(?:--|[\u2013\u2014-])\s+|,(?:\s+(?:and|but|instead|then|now|also)\b)|(?=\b(?:and\s+|then\s+)(?:then\s+|also\s+|please\s+)?(?:call|run|use|invoke|read_file|read|open|view)\b)",
                norm_p_b,
                flags=re.IGNORECASE,
            )
            for raw_cl_b in clauses_b:
                cl_b = raw_cl_b.lower()
                if "emulatedantigravity/blocked" not in cl_b:
                    continue
                has_neg_b = bool(
                    re.search(
                        r"\b(?:never|do\s+not|don't|forbid\w*|avoid|ban\w*|prohibit\w*|without|instead\s+of|no\s+read_file|not\s+read(?:_file)?)\b",
                        cl_b,
                    )
                )
                if has_neg_b:
                    continue
                has_direct_tool_b = bool(re.search(r"\b(?:read_file|get-content|cat|type)\b", cl_b))
                has_plain_read_b = bool(re.search(r"\b(?:read|open|view)\b", cl_b)) and not bool(
                    re.search(r"\b(?:python3?|regex|script)\b", cl_b)
                )
                if has_direct_tool_b or has_plain_read_b:
                    add_error(
                        "RAW_BLOCKED_DUMP_READ",
                        f"{label}: prompt instructs raw read of EmulatedAntigravity/blocked/ dump; use a redacted Python regex script.",
                        index=idx,
                    )
                    break

        # Classify L5 skeptic, cohesive pipeline writer, and tournament proposer roles (v3.7)
        item_write_paths = _extract_delegation_write_paths(raw_item, item, metadata)
        write_cnt_item = len(item_write_paths) if item_write_paths is not None else None
        item_node_id = ""
        for cid_src in (item, raw_item, metadata):
            for cid_k in ("id", "task_id"):
                if isinstance(cid_src.get(cid_k), str) and cid_src[cid_k].strip():
                    item_node_id = cid_src[cid_k].strip()
                    break
            if item_node_id:
                break
        if item_node_id and item_write_paths is not None:
            deleg_writes_by_id[item_node_id] = item_write_paths
        parent_node_id = ""
        for cp_src in (item, raw_item, metadata):
            for cp_k in ("parent_task_id", "parent_id"):
                if isinstance(cp_src.get(cp_k), str) and cp_src[cp_k].strip():
                    parent_node_id = cp_src[cp_k].strip()
                    break
            if parent_node_id:
                break
        raw_sublvl_d = item.get("sublevel", raw_item.get("sublevel", metadata.get("sublevel", 1)))
        eff_sublvl_d = raw_sublvl_d if is_strict_int(raw_sublvl_d) and raw_sublvl_d >= 1 else 1
        explicit_parent_writes: set[str] | None = None
        for cpw_src in (item, raw_item, metadata):
            if isinstance(cpw_src.get("parent_write_files"), list):
                explicit_parent_writes = {
                    (normalize_repo_path(p) or p.strip()).lower()
                    for p in cpw_src["parent_write_files"]
                    if isinstance(p, str) and p.strip()
                }
                break
        deleg_hierarchy_nodes.append(
            {
                "index": idx,
                "label": label,
                "id": item_node_id,
                "parent_id": parent_node_id,
                "depth": eff_depth,
                "sublevel": eff_sublvl_d,
                "writes": item_write_paths,
                "explicit_parent_writes": explicit_parent_writes,
            }
        )
        item_afr_norms: set[str] = set()
        for container_a in (item, raw_item, metadata):
            afr_v = container_a.get("adaptive_fanout_reason")
            if isinstance(afr_v, str) and afr_v.strip():
                item_afr_norms.add(afr_v.strip().lower())
        if (
            item_afr_norms & {"read_many_write_one_pipeline", "scout_synth_writer"}
            and role != "research"
            and (write_cnt_item is None or write_cnt_item > 0)
        ):
            cohesive_writer_labels.append(label)

        item_topo = ""
        for container_t in (item, raw_item, metadata):
            if isinstance(container_t.get("topology"), str) and container_t["topology"].strip():
                item_topo = container_t["topology"].strip().lower()
                break
        item_iso_cand = any(
            c.get("isolated_candidates") is True for c in (item, raw_item, metadata)
        )
        item_phase_vals = [
            str(c.get(k, "") or "").strip()
            for c in (item, raw_item, metadata)
            for k in ("zerg_role", "phase", "subagent_role", "task_type")
            if isinstance(c.get(k), str) and str(c.get(k)).strip()
        ]
        has_tourney_phase = any(
            p.lower() in {"tournament-proposer", "tournament_proposer", "candidate-proposer"}
            or ("tournament" in p.lower() and PROPOSER_SUBSTR_RE.search(p))
            for p in item_phase_vals
        )
        if item_topo == "tournament" or item_iso_cand or has_tourney_phase:
            any_item_declares_tournament = True

        is_l5_item = "deliverable_falsifier" in item_afr_norms or "l5_skeptic" in item_afr_norms
        is_exempt_synth_or_rem = False
        is_foundation_item = "l1_harness_lock" in item_afr_norms or any(
            FOUNDATION_STAGE_RE.match(p) for p in item_phase_vals
        )
        if item_phase_vals:
            for pv in item_phase_vals:
                ck = _classify_exempt_single_role(pv)
                if ck == "l5_skeptic" and (write_cnt_item is None or write_cnt_item == 0):
                    is_l5_item = True
                elif ck in {"synthesis", "remediation"}:
                    is_exempt_synth_or_rem = True
        if not is_l5_item and not (item_phase_vals and all(NON_EXEMPT_ZERG_PHASE_RE.match(v) for v in item_phase_vals)):
            for container_id in (item, raw_item, metadata):
                for id_key in ("id", "task_id", "title", "Role"):
                    id_v = container_id.get(id_key)
                    if isinstance(id_v, str) and id_v.strip():
                        ck = _classify_exempt_single_role(
                            id_v.strip(), allow_impl_words=(id_key in {"id", "task_id"})
                        )
                        if ck == "l5_skeptic" and (write_cnt_item is None or write_cnt_item == 0):
                            is_l5_item = True
                        elif ck in {"synthesis", "remediation"}:
                            is_exempt_synth_or_rem = True
            for pf_line_src in prompt_fields:
                if not isinstance(pf_line_src, str) or not pf_line_src.strip():
                    continue
                for line in pf_line_src.splitlines()[:20]:
                    m_hdr = PROMPT_ROLE_HEADER_RE.match(line)
                    if m_hdr:
                        ck = _classify_exempt_single_role(m_hdr.group(1))
                        if ck == "l5_skeptic" and (write_cnt_item is None or write_cnt_item == 0):
                            is_l5_item = True
                    m_you = PROMPT_YOU_ARE_RE.match(line)
                    if m_you:
                        you_r = m_you.group(1).strip()
                        if not re.search(
                            r"\b(?:implementation\s+worker|catch[-_ ]?all|general\s+worker)\b",
                            you_r,
                            re.IGNORECASE,
                        ):
                            ck = _classify_exempt_single_role(you_r, allow_impl_words=False)
                            if ck == "l5_skeptic" and (write_cnt_item is None or write_cnt_item == 0):
                                is_l5_item = True

        is_readonly_research_scout = (
            role == "research" and (write_cnt_item is None or write_cnt_item == 0)
        )
        is_explicit_tourney_proposer = bool(
            has_tourney_phase
            or (
                (wrapper_topology == "tournament" or wrapper_isolated_candidates or item_topo == "tournament" or item_iso_cand)
                and not is_readonly_research_scout
                and not is_l5_item
                and not is_exempt_synth_or_rem
                and not is_foundation_item
            )
        )

        if (is_l5_item or is_explicit_tourney_proposer) and thought_level:
            if model_str in XHIGH_COMPATIBLE_MODELS:
                if thought_level != "xhigh":
                    add_error(
                        "INSUFFICIENT_THOUGHT_LEVEL",
                        f"{label}: L5 skeptic / tournament proposer on {model_str!r} requires thought_level='xhigh' (got {thought_level!r}).",
                        index=idx,
                        model=model_str,
                        thought_level=thought_level,
                    )
            elif thought_level in {"low", "medium"}:
                add_error(
                    "INSUFFICIENT_THOUGHT_LEVEL",
                    f"{label}: L5 skeptic / tournament proposer requires thought_level='high' on carbon or 'xhigh' on neon/hydrogen (got {thought_level!r}).",
                    index=idx,
                    model=model_str,
                    thought_level=thought_level,
                )

        iso_norm = raw_isolation.strip().lower() if isinstance(raw_isolation, str) else ""
        ws_norm = raw_workspace.strip().lower() if isinstance(raw_workspace, str) else ""
        if not iso_norm and isinstance(options, dict) and isinstance(options.get("isolation"), str):
            iso_norm = options["isolation"].strip().lower()
        if not iso_norm and isinstance(metadata.get("isolation"), str):
            iso_norm = metadata["isolation"].strip().lower()
        has_isolated_ws = iso_norm in {"worktree", "branch"} or ws_norm == "branch"
        if (
            not is_readonly_research_scout
            and not is_l5_item
            and not is_exempt_synth_or_rem
            and not is_foundation_item
            and eff_depth == 1
        ):
            tournament_writer_records.append(
                {
                    "index": idx,
                    "label": label,
                    "model": model_str,
                    "isolated": has_isolated_ws,
                    "explicit_proposer": is_explicit_tourney_proposer,
                }
            )

        raw_exec_mode = item.get("mode") if "mode" in item else raw_item.get("mode")
        if (
            cook_active
            and len(payloads) >= 2
            and isinstance(raw_exec_mode, str)
            and raw_exec_mode.strip().lower() == "sync"
        ):
            add_error(
                "SYNC_WAVE_SERIALIZATION",
                f"{label}: mode='sync' serializes a {len(payloads)}-worker Cook Mode wave; use mode='async'.",
                index=idx,
            )

    effective_cook_mode = bool(
        effective_force_cook or wrapper_cook or any_item_cook_active
    )
    deleg_siblings_by_group: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for dnode in deleg_hierarchy_nodes:
        if dnode["depth"] >= 2 and dnode["writes"] is not None:
            p_writes = dnode["explicit_parent_writes"]
            if p_writes is None and dnode["parent_id"] in deleg_writes_by_id:
                p_writes = deleg_writes_by_id[dnode["parent_id"]]
            if p_writes is not None:
                for cw in sorted(dnode["writes"]):
                    if cw not in p_writes:
                        add_error(
                            "CHILD_WRITE_ESCALATION",
                            f"{dnode['label']}: depth={dnode['depth']} child writes {cw!r} outside parent {dnode['parent_id'] or '<parent>'!r} write fence.",
                            index=dnode["index"],
                            path=cw,
                        )
            if dnode["parent_id"]:
                deleg_siblings_by_group.setdefault(
                    (dnode["parent_id"], dnode["sublevel"]), []
                ).append(dnode)
    for (p_id, sub_lvl), sib_nodes in sorted(deleg_siblings_by_group.items()):
        owners_map: dict[str, list[str]] = {}
        for sn in sib_nodes:
            for wp in sorted(sn["writes"] or ()):
                owners_map.setdefault(wp, []).append(sn["id"] or sn["label"])
        for wp, owners_l in sorted(owners_map.items()):
            if len(owners_l) > 1:
                add_error(
                    "SUBTASK_OWNERSHIP_COLLISION",
                    f"Delegation parent {p_id!r} sublevel {sub_lvl} file collision on {wp!r} across {owners_l}.",
                    parent_task_id=p_id,
                    sublevel=sub_lvl,
                    path=wp,
                )
    # v3.8: L5 review fanout/depth rules, Depth-1 shared builder collisions, and low-disk shared fallback
    eff_free_disk_d = free_disk_gb
    eff_min_disk_d = min_disk_gb
    if isinstance(data, dict):
        if eff_free_disk_d is None and is_finite_number(data.get("free_disk_gb")):
            eff_free_disk_d = float(data["free_disk_gb"])
        if is_finite_number(data.get("min_disk_gb")):
            eff_min_disk_d = float(data["min_disk_gb"])
    low_disk_active = (
        eff_free_disk_d is not None
        and is_finite_number(eff_free_disk_d)
        and is_finite_number(eff_min_disk_d)
        and float(eff_free_disk_d) < float(eff_min_disk_d)
    )
    isolation_mode_d = "worktree" if any_item_declares_tournament else "shared"

    v38_review_records: list[tuple[int, dict[str, Any], dict[str, Any], int, set[str]]] = []
    v38_d1_builders: list[tuple[int, str, bool, bool, set[str]]] = []
    for idx_v, (r_it, in_it, meta_it) in enumerate(parsed_items_for_exemption):
        r_role = in_it.get("role", r_it.get("role"))
        if r_role is None and isinstance(in_it.get("TypeName"), str):
            r_role = "research" if in_it["TypeName"].strip().lower() == "research" else "general"
        role_v = str(r_role or "").strip().lower()
        d_raw = in_it.get("depth", r_it.get("depth", meta_it.get("depth", 1)))
        depth_v = d_raw if is_strict_int(d_raw) and d_raw >= 1 else 1
        w_paths_v = _extract_delegation_write_paths(r_it, in_it, meta_it)
        w_set_v = set(w_paths_v) if w_paths_v is not None else set()
        has_explicit_iso = any(
            isinstance(c.get("isolation"), str) and c["isolation"].strip().lower() in {"shared", "share"}
            for c in (in_it, r_it, meta_it)
        )
        raw_iso_v = in_it.get(
            "isolation",
            r_it.get(
                "isolation",
                in_it.get("Workspace", r_it.get("Workspace", meta_it.get("isolation", "shared"))),
            ),
        )
        iso_norm_v = str(raw_iso_v or "shared").strip().lower()
        is_shared_v = iso_norm_v in {"shared", "share", "inherit", "default", ""}
        ident_text_v = " ".join(
            str(c.get(k, "") or "")
            for c in (in_it, r_it, meta_it)
            for k in ("Role", "title", "zerg_role", "phase", "subagent_role")
        )
        is_scout_or_verifier_v = (
            len(w_set_v) == 0
            and bool(re.search(r"\b(?:scout|research|review|skeptic|falsifier|verifier|audit)\b", ident_text_v, re.IGNORECASE))
        )
        if role_v == "review":
            v38_review_records.append((idx_v, r_it, in_it, depth_v, w_set_v))
        elif (
            role_v in {"implementation", "test", "general"}
            and not is_scout_or_verifier_v
            and depth_v == 1
            and is_shared_v
        ):
            b_title = str(in_it.get("title", r_it.get("title", in_it.get("Role", r_it.get("Role", f"builder_{idx_v}"))))).strip() or f"builder_{idx_v}"
            v38_d1_builders.append((idx_v, b_title, has_explicit_iso, w_paths_v is not None, w_set_v))

    valid_l5_review_wave = False
    if v38_review_records:
        for idx_r, r_it, in_it, depth_r, w_r in v38_review_records:
            if len(w_r) > 0:
                add_error(
                    "L5_REVIEW_WRITE_VIOLATION",
                    f"L5 review worker at index {idx_r} must be strictly read-only (found owned_writes={sorted(w_r)}).",
                    index=idx_r,
                )
        if len(v38_review_records) == len(parsed_items_for_exemption):
            r_fanout = len(v38_review_records)
            d1_revs = [r for r in v38_review_records if r[3] == 1]
            d2_revs = [r for r in v38_review_records if r[3] >= 2]
            if d2_revs:
                orphan_d2 = False
                for idx_r, r_it, in_it, _, _ in d2_revs:
                    pid_r = in_it.get("parent_task_id", r_it.get("parent_task_id", in_it.get("parent_id")))
                    if not (isinstance(pid_r, str) and pid_r.strip()) and not d1_revs:
                        orphan_d2 = True
                        add_error(
                            "L5_ORPHAN_DEPTH2_SWARM",
                            f"Depth-2 L5 review worker at index {idx_r} requires a Depth-1 L5 parent coordinator.",
                            index=idx_r,
                        )
                if not orphan_d2 and all(len(r[4]) == 0 for r in v38_review_records):
                    valid_l5_review_wave = True
            else:
                if r_fanout != 1 and r_fanout < 3:
                    add_error(
                        "INVALID_L5_REVIEW_FANOUT",
                        f"L5 review fanout={r_fanout} must be 1 (unified skeptic) or >=3 disjoint read-only shards.",
                        fanout=r_fanout,
                    )
                elif r_fanout >= 3:
                    seen_shards_r: set[str] = set()
                    dup_shard = False
                    for idx_r, r_it, in_it, _, _ in v38_review_records:
                        sh_key = str(
                            in_it.get(
                                "shard",
                                r_it.get(
                                    "shard",
                                    in_it.get("subsystem", r_it.get("subsystem", in_it.get("title", r_it.get("title", "")))),
                                ),
                            )
                        ).strip().lower()
                        if sh_key and sh_key in seen_shards_r:
                            dup_shard = True
                            add_error(
                                "DUPLICATE_L5_REVIEW_SHARD",
                                f"L5 review shard {sh_key!r} is duplicated across parallel review items.",
                                shard=sh_key,
                            )
                        if sh_key:
                            seen_shards_r.add(sh_key)
                    if not dup_shard and all(len(r[4]) == 0 for r in v38_review_records):
                        valid_l5_review_wave = True
                elif r_fanout == 1 and len(v38_review_records[0][4]) == 0:
                    valid_l5_review_wave = True

    builders_disjoint_ok = True
    if len(v38_d1_builders) >= 2:
        any_iso_or_writes_declared = any(b[2] or b[3] for b in v38_d1_builders) or low_disk_active
        if any_iso_or_writes_declared:
            missing_w_titles = [b[1] for b in v38_d1_builders if len(b[4]) == 0]
            if missing_w_titles:
                builders_disjoint_ok = False
                if not any_item_declares_tournament or low_disk_active:
                    add_error(
                        "SHARED_ISOLATION_BUILDER_COLLISION",
                        f"{len(v38_d1_builders)} concurrent Depth-1 builders use shared isolation without explicit disjoint owned_writes (missing on: {missing_w_titles}); use isolation='worktree' or declare pairwise-disjoint owned_writes.",
                        missing_builders=missing_w_titles,
                    )
            else:
                overlapping_pairs: dict[str, list[str]] = {}
                for i_b in range(len(v38_d1_builders)):
                    _, t_a, _, _, w_a = v38_d1_builders[i_b]
                    for j_b in range(i_b + 1, len(v38_d1_builders)):
                        _, t_b, _, _, w_b = v38_d1_builders[j_b]
                        for pa in sorted(w_a):
                            for pb in sorted(w_b):
                                if worktree_and_mcp_guard.pathspecs_overlap(pa, pb):
                                    overlapping_pairs.setdefault(f"{pa} & {pb}" if pa != pb else pa, []).extend([t_a, t_b])
                if overlapping_pairs:
                    builders_disjoint_ok = False
                    add_error(
                        "SHARED_ISOLATION_BUILDER_COLLISION",
                        f"Concurrent Depth-1 shared-isolation builders collide on owned_writes: {overlapping_pairs}.",
                        collisions=overlapping_pairs,
                    )

    if low_disk_active:
        # Check all Depth-1 writer items for pairwise-disjoint owned_writes
        d1_all_writers = [
            (n["label"], n["writes"] or set())
            for n in deleg_hierarchy_nodes
            if n["depth"] == 1 and n["writes"] is not None and len(n["writes"]) > 0
        ]
        if len(d1_all_writers) >= 2:
            has_ov = False
            for i_w in range(len(d1_all_writers)):
                for j_w in range(i_w + 1, len(d1_all_writers)):
                    for pa in d1_all_writers[i_w][1]:
                        for pb in d1_all_writers[j_w][1]:
                            if worktree_and_mcp_guard.pathspecs_overlap(pa, pb):
                                has_ov = True
            if has_ov:
                builders_disjoint_ok = False
                if not any("SHARED_ISOLATION_BUILDER_COLLISION" in e for e in errors):
                    add_error(
                        "SHARED_ISOLATION_BUILDER_COLLISION",
                        "Low-disk shared isolation fallback requires pairwise-disjoint owned_writes across Depth-1 writers.",
                    )
        if builders_disjoint_ok:
            isolation_mode_d = "shared_low_disk_fallback"
            warn_d = (
                f"[LOW_DISK_SHARED_ISOLATION_FALLBACK] Free disk space ({float(eff_free_disk_d):.2f} GB) "
                f"is below threshold ({float(eff_min_disk_d):.2f} GB); falling back to shared workspace isolation with pairwise-disjoint owned_writes."
            )
            warnings.append(warn_d)
            diagnostics.append({
                "severity": "warning",
                "code": "LOW_DISK_SHARED_ISOLATION_FALLBACK",
                "message": warn_d,
                "free_disk_gb": round(float(eff_free_disk_d), 3),
                "min_disk_gb": round(float(eff_min_disk_d), 3),
            })

    if len(cohesive_writer_labels) >= 2:
        add_error(
            "MULTIPLE_COHESIVE_PIPELINE_WRITERS",
            f"Delegation wave declares {len(cohesive_writer_labels)} concurrent cohesive pipeline writers ({cohesive_writer_labels}); 'read_many_write_one_pipeline' / 'scout_synth_writer' permits at most 1 writer.",
            writer_count=len(cohesive_writer_labels),
        )
    if any_item_declares_tournament and len(tournament_writer_records) >= 2:
        unisolated = [r["label"] for r in tournament_writer_records if not r["isolated"]]
        if unisolated and not (low_disk_active and builders_disjoint_ok and len(v38_d1_builders) >= 2 and all(len(b[4]) > 0 for b in v38_d1_builders)):
            add_error(
                "SHARED_WORKSPACE_TOURNAMENT_RACE",
                f"Tournament wave has depth=1 candidate writer(s) {unisolated} without isolated workspace; set isolation='worktree' or Workspace='branch'.",
                unisolated_writers=unisolated,
            )
        if len(tournament_writer_records) >= 3:
            distinct_models = {
                r["model"] for r in tournament_writer_records if isinstance(r["model"], str) and r["model"]
            }
            if len(distinct_models) < 2:
                add_error(
                    "HOMOGENEOUS_TOURNAMENT_MODELS",
                    f"Tournament wave with K={len(tournament_writer_records)} candidate writers uses only {sorted(distinct_models)} (< 2 distinct models); diversify across neon, hydrogen, and carbon.",
                    candidate_count=len(tournament_writer_records),
                    models=sorted(distinct_models),
                )
    effective_mw = wrapper_multi_workstream or any_item_multi_workstream
    effective_epw = wrapper_expected_parallel_width
    if effective_epw is None and item_expected_widths:
        effective_epw = max(item_expected_widths)

    if len(payloads) >= 1 and not has_invalid_fanout_config:
        cook_parallel_required = effective_cook_mode and (
            effective_mw or (effective_epw is not None and effective_epw >= 2)
        )
        min_fanout_required = valid_min_fanout is not None and valid_min_fanout >= 2

        if cook_parallel_required or min_fanout_required:
            if len(payloads) == 1:
                exempt_single = (
                    not effective_mw
                    and len(parsed_items_for_exemption) == 1
                    and _is_exempt_single_cook_worker(
                        *parsed_items_for_exemption[0],
                        wrapper_coupled_pipeline=wrapper_coupled_pipeline,
                    )
                )
                if not exempt_single:
                    req_width = max(
                        valid_min_fanout or 1,
                        (effective_epw or 1) if effective_cook_mode else 1,
                        2 if (effective_cook_mode and effective_mw) else 1,
                    )
                    add_error(
                        "SINGLE_SUBAGENT_COOK_BOTTLENECK",
                        f"Single-subagent delegation bottleneck detected (payload_count=1, required>={req_width}); "
                        "fan out parallel emulated_antigravity workers across independent workstreams (only single-file remediation, single-file synthesis, or L5 blind skeptic may run as a single worker).",
                        payload_count=1,
                        required_fanout=req_width,
                    )
            else:
                required_width = max(
                    valid_min_fanout
                    if (min_fanout_required and valid_min_fanout is not None)
                    else 1,
                    effective_epw
                    if (
                        effective_cook_mode
                        and effective_epw is not None
                        and effective_epw >= 2
                    )
                    else 1,
                )
                if len(payloads) < required_width and not valid_l5_review_wave:
                    add_error(
                        "SINGLE_SUBAGENT_COOK_BOTTLENECK",
                        f"[PARALLEL_SUBAGENT_THROTTLE] Delegation fanout {len(payloads)} is below required parallel width {required_width}.",
                        payload_count=len(payloads),
                        required_fanout=required_width,
                    )

    if isinstance(data, dict) and isinstance(data.get("open_workstreams"), list):
        d_open_ws = [str(w).strip() for w in data["open_workstreams"] if isinstance(w, str) and str(w).strip()]
        if len(d_open_ws) >= 2 and not valid_l5_review_wave:
            d_cov_ws: set[str] = set()
            for r_it_ws, in_it_ws, meta_ws in parsed_items_for_exemption:
                d_cov_ws.update(backlog_guard._extract_workstream_refs(r_it_ws))
                d_cov_ws.update(backlog_guard._extract_workstream_refs(in_it_ws))
                d_cov_ws.update(backlog_guard._extract_workstream_refs(meta_ws))
            miss_d_ws = [w for w in d_open_ws if w not in d_cov_ws]
            if miss_d_ws:
                add_error("WORKSTREAM_PIVOT_STARVATION", f"Delegation wave starves open workstreams {miss_d_ws}.", missing_workstreams=miss_d_ws)

    ok = len(errors) == 0
    res_deleg: dict[str, Any] = {
        "ok": ok,
        "valid": ok,
        "subcommand": "delegation",
        "payload_count": len(payloads),
        "isolation_mode": isolation_mode_d,
        "errors": errors,
        "warnings": warnings,
        "diagnostics": diagnostics,
    }
    if eff_free_disk_d is not None and is_finite_number(eff_free_disk_d):
        res_deleg["free_disk_gb"] = round(float(eff_free_disk_d), 3)
        res_deleg["min_disk_gb"] = round(float(eff_min_disk_d), 3)
    return res_deleg


def _is_non_production_file(rel_posix: str) -> bool:
    parts = rel_posix.split("/")
    for directory in parts[:-1]:
        if directory.lower() in NON_PROD_DIR_NAMES:
            return True
    filename = parts[-1].lower()
    if filename == "conftest.py":
        return True
    for ext in (".py", ".luau", ".lua"):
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


def _strip_ts_comments(source: str) -> str:
    sanitized, _ = _tokenize_ts_source(source)
    return TS_PLACEHOLDER_RE.sub("", sanitized)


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
        cur: Path = caller_file.parent if is_init_caller else caller_file
        at_file_self = not is_init_caller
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


def _extract_py_references(
    caller_file: Path,
    source: str,
    module_index: dict[str, set[Path]],
    py_files_set: set[Path],
) -> set[Path]:
    refs: set[Path] = set()

    def check_fs_base(base_dir: Path, rel_parts: list[str]) -> None:
        base_init = (base_dir / "__init__.py").resolve()
        if base_init in py_files_set:
            refs.add(base_init)
        for depth_idx in range(1, len(rel_parts)):
            inter_init = (
                base_dir.joinpath(*rel_parts[:depth_idx]) / "__init__.py"
            ).resolve()
            if inter_init in py_files_set:
                refs.add(inter_init)
        target_base = base_dir.joinpath(*rel_parts) if rel_parts else base_dir
        mod_file = Path(f"{target_base}.py").resolve()
        if mod_file in py_files_set:
            refs.add(mod_file)
        pkg_init = (target_base / "__init__.py").resolve()
        if pkg_init in py_files_set:
            refs.add(pkg_init)

    def resolve_relative_spec(
        raw_spec: str, *, anchor_is_module_name: bool = False, explicit_pkg: str | None = None
    ) -> None:
        dots = len(raw_spec) - len(raw_spec.lstrip("."))
        rem_parts = [p for p in raw_spec[dots:].split(".") if p]
        if explicit_pkg:
            pkg_parts = [p for p in explicit_pkg.split(".") if p]
            climb = dots - 1
            if climb <= len(pkg_parts):
                base_parts = pkg_parts[: len(pkg_parts) - climb] if climb > 0 else pkg_parts
                combined = ".".join(base_parts + rem_parts)
                if combined:
                    refs.update(_resolve_py_dotted(combined, module_index))
        anc = caller_file if (anchor_is_module_name and caller_file.name != "__init__.py") else caller_file.parent
        valid_anc = True
        for _ in range(dots - 1):
            if anc.parent == anc:
                valid_anc = False
                break
            anc = anc.parent
        if valid_anc:
            check_fs_base(anc, rem_parts)

    parsed_ast = False
    try:
        tree = ast.parse(source, filename=str(caller_file))
        parsed_ast = True
        is_init_file = caller_file.name == "__init__.py"
        used_load_names: set[str] = set()
        bare_load_names: set[str] = set()
        dotted_attr_chains: set[str] = set()
        all_exported_names: set[str] = set()
        attr_child_nodes: set[int] = set()

        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute):
                attr_child_nodes.add(id(node.value))
                parts_chain: list[str] = [node.attr]
                cur_val: ast.AST = node.value
                while isinstance(cur_val, ast.Attribute):
                    attr_child_nodes.add(id(cur_val.value))
                    parts_chain.append(cur_val.attr)
                    cur_val = cur_val.value
                if isinstance(cur_val, ast.Name) and isinstance(cur_val.ctx, (ast.Load, ast.Del)):
                    parts_chain.append(cur_val.id)
                    parts_chain.reverse()
                    for prefix_len in range(1, len(parts_chain) + 1):
                        dotted_attr_chains.add(".".join(parts_chain[:prefix_len]))

        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Load, ast.Del)):
                used_load_names.add(node.id)
                if id(node) not in attr_child_nodes:
                    bare_load_names.add(node.id)
            elif isinstance(node, ast.Assign):
                if any(isinstance(t, ast.Name) and t.id == "__all__" for t in node.targets):
                    for sub in ast.walk(node.value):
                        if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                            all_exported_names.add(sub.value)
            elif isinstance(node, ast.AnnAssign):
                if isinstance(node.target, ast.Name) and node.target.id == "__all__" and node.value is not None:
                    for sub in ast.walk(node.value):
                        if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                            all_exported_names.add(sub.value)
            elif isinstance(node, ast.AugAssign):
                if isinstance(node.target, ast.Name) and node.target.id == "__all__":
                    for sub in ast.walk(node.value):
                        if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                            all_exported_names.add(sub.value)

        def _import_alias_is_used(alias: ast.alias) -> bool:
            if is_init_file:
                return True
            if alias.asname:
                return alias.asname in used_load_names or alias.asname in all_exported_names
            root_ident = alias.name.split(".", 1)[0]
            if root_ident not in used_load_names and root_ident not in all_exported_names:
                return False
            if "." in alias.name and root_ident not in bare_load_names and root_ident not in all_exported_names:
                return alias.name in dotted_attr_chains
            return True

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if not _import_alias_is_used(alias):
                        continue
                    refs.update(_resolve_py_dotted(alias.name, module_index))
                    check_fs_base(caller_file.parent, alias.name.split("."))
            elif isinstance(node, ast.ImportFrom):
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
                            check_fs_base(anc, mod_parts)
                        for alias in node.names:
                            if alias.name != "*":
                                check_fs_base(anc, mod_parts + [alias.name])
                else:
                    if node.module:
                        refs.update(_resolve_py_dotted(node.module, module_index))
                        check_fs_base(caller_file.parent, node.module.split("."))
                        for alias in node.names:
                            if alias.name != "*":
                                refs.update(
                                    _resolve_py_dotted(
                                        f"{node.module}.{alias.name}", module_index
                                    )
                                )
                                check_fs_base(
                                    caller_file.parent,
                                    node.module.split(".") + [alias.name],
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
                            resolve_relative_spec(
                                mod_str,
                                anchor_is_module_name=is_dunder_name,
                                explicit_pkg=explicit_pkg,
                            )
                        elif mod_str:
                            refs.update(_resolve_py_dotted(mod_str, module_index))
                            check_fs_base(caller_file.parent, mod_str.split("."))
    except SyntaxError:
        for match in PY_FALLBACK_IMPORT_RE.finditer(source):
            mod = match.group(1) or match.group(2)
            if mod:
                refs.update(_resolve_py_dotted(mod, module_index))

    if not parsed_ast:
        for match in PY_DYNAMIC_IMPORT_RE.finditer(source):
            dyn_spec = match.group(1)
            if dyn_spec.startswith("."):
                resolve_relative_spec(dyn_spec)
            else:
                refs.update(_resolve_py_dotted(dyn_spec, module_index))

    return refs


def find_orphan_modules(
    root_dir: Path,
    src_arg: str,
    entrypoints: list[str] | None = None,
    *,
    fail_on_empty: bool = False,
    include_test_roots: bool = False,
    asset_dirs: Sequence[str | Path] | None = None,
    require_pbr: bool = False,
) -> dict[str, Any]:
    polyglot_and_orphans.os.walk = os.walk
    res = polyglot_and_orphans.analyze_polyglot_reachability_orphans(
        root_dir,
        src_arg,
        entrypoints=entrypoints,
        fail_on_empty=fail_on_empty,
        include_test_roots=include_test_roots,
    )
    if asset_dirs or require_pbr:
        root_resolved = Path(root_dir).resolve()
        eff_assets = list(asset_dirs) if asset_dirs else ["assets"]
        asset_rep = asset_and_keybind_audit.audit_assets_and_keybinds(
            root_resolved,
            asset_dirs=eff_assets,
            src_dirs=[src_arg],
            require_pbr=require_pbr,
        )
        res["unwired_assets"] = asset_rep.get("unwired_assets", [])
        res["non_pbr_assets"] = asset_rep.get("non_pbr_assets", [])
        res["duplicate_keybinds"] = asset_rep.get("duplicate_keybinds", [])
        res["asset_files_scanned"] = asset_rep.get("asset_files_scanned", 0)
        for a_err in asset_rep.get("errors", []):
            if a_err not in res["errors"]:
                res["errors"].append(a_err)
        for finding in asset_rep.get("findings", []):
            if isinstance(finding, dict):
                f_code = str(finding.get("code", "")).strip()
                f_msg = str(finding.get("message", "")).strip()
                err_str = f_msg if (f_code and f_code in f_msg) else f"{f_code} {f_msg}".strip()
                if err_str and err_str not in res["errors"]:
                    res["errors"].append(err_str)
    res["ok"] = len(res.get("orphans", [])) == 0 and len(res.get("errors", [])) == 0
    res["valid"] = res["ok"]
    return res


def _legacy_find_orphan_modules_unused(
    root_dir: Path,
    src_arg: str,
    entrypoints: list[str] | None = None,
    *,
    fail_on_empty: bool = False,
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    entrypoints = entrypoints or []

    root_resolved = root_dir.resolve()
    if not root_resolved.is_dir():
        errors.append(f"[INVALID_ROOT] Root directory does not exist: {root_dir}")
        return {
            "ok": False,
            "valid": False,
            "subcommand": "orphans",
            "orphans": [],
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
        dirnames[:] = [
            d for d in sorted(dirnames) if d not in IGNORED_WALK_DIRS
        ]
        for fname in sorted(filenames):
            fpath = (Path(dirpath) / fname).resolve()
            try:
                fpath.relative_to(root_resolved)
            except ValueError:
                continue
            if fpath.suffix.lower() in ALL_CODE_EXTS:
                all_code_files.append(fpath)

    code_files_set = set(all_code_files)
    for ep_cand in sorted(entry_paths):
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

    # Build Python dotted module lookup from both --root and --src perspectives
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

    explicit_entry_files: set[Path] = set()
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

    # Determine candidate production modules under --src
    candidate_modules: list[Path] = []
    for fpath in all_code_files:
        try:
            rel_to_src = fpath.relative_to(src_resolved).as_posix()
            rel_to_root = fpath.relative_to(root_resolved).as_posix()
        except ValueError:
            continue

        lower_name = fpath.name.lower()
        # Skip TypeScript ambient declaration files
        if lower_name.endswith((".d.ts", ".d.mts", ".d.cts")):
            continue
        # Skip package root initializers (__init__.py, __main__.py, init.lua, init.luau)
        if fpath.name in {"__init__.py", "__main__.py"} or lower_name in {
            "init.lua",
            "init.luau",
        }:
            continue
        # Skip explicit entrypoints
        if fpath in explicit_entry_files:
            continue
        # Skip tests and benchmarks
        if _is_non_production_file(rel_to_root) or _is_non_production_file(rel_to_src):
            continue
        candidate_modules.append(fpath)

    # Scan all production files (plus explicit --entry files even under spec/bench/tests) for references
    prod_Inbound_callers: dict[Path, set[Path]] = {c: set() for c in candidate_modules}
    adj: dict[Path, set[Path]] = {}

    for caller in all_code_files:
        try:
            rel_root = caller.relative_to(root_resolved).as_posix()
        except ValueError:
            continue
        if caller not in explicit_entry_files and _is_non_production_file(rel_root):
            continue
        try:
            source = caller.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue

        referenced: set[Path] = set()
        caller_ext = caller.suffix.lower()
        if caller_ext in PY_EXTS:
            referenced = _extract_py_references(
                caller, source, py_module_index, py_files_set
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

        adj[caller] = {t for t in referenced if t != caller}
        for target in referenced:
            if target != caller and target in prod_Inbound_callers:
                prod_Inbound_callers[target].add(caller)

    if len(entrypoints) > 0:
        reachable: set[Path] = set(explicit_entry_files)
        stack = list(explicit_entry_files)
        while stack:
            cur = stack.pop()
            for nxt in adj.get(cur, ()):
                if nxt not in reachable:
                    reachable.add(nxt)
                    stack.append(nxt)
        orphans = sorted(
            cand.relative_to(root_resolved).as_posix()
            for cand in candidate_modules
            if cand not in reachable
        )
    elif len(candidate_modules) == 1 and len(adj) <= 1:
        orphans = []
        warnings.append(
            f"[STANDALONE_SINGLE_FILE] Treated sole production module "
            f"{candidate_modules[0].relative_to(root_resolved).as_posix()!r} as standalone entrypoint."
        )
    else:
        cand_set = set(candidate_modules)
        auto_entry_stems = {
            "main",
            "cli",
            "app",
            "server",
            "index",
            "boot",
            "manage",
            "wsgi",
            "asgi",
        }
        auto_roots: set[Path] = set()
        for prod_file in adj:
            lower_fname = prod_file.name.lower()
            stem_lower = prod_file.stem.lower()
            try:
                prod_file.relative_to(src_resolved)
                in_src = True
            except ValueError:
                in_src = False

            if not in_src:
                auto_roots.add(prod_file)
                continue
            if prod_file not in cand_set:
                if prod_file.name == "__main__.py" or lower_fname.endswith(
                    (".server.lua", ".server.luau", ".client.lua", ".client.luau")
                ):
                    auto_roots.add(prod_file)
                elif prod_file.name in {"__init__.py", "init.lua", "init.luau"}:
                    rel_src_parts = prod_file.relative_to(src_resolved).parts
                    if len(rel_src_parts) <= 2 and len(adj.get(prod_file, ())) > 0:
                        auto_roots.add(prod_file)
                continue
            if stem_lower in auto_entry_stems or lower_fname.endswith(
                (".server.lua", ".server.luau", ".client.lua", ".client.luau")
            ):
                auto_roots.add(prod_file)
                continue
            if prod_file.suffix.lower() in PY_EXTS:
                try:
                    pf_src = prod_file.read_text(encoding="utf-8", errors="replace")
                    pf_tree = ast.parse(pf_src, filename=str(prod_file))
                    for top_stmt in pf_tree.body:
                        if isinstance(top_stmt, ast.If):
                            test_s = ast.unparse(top_stmt.test)
                            if "__name__" in test_s and "__main__" in test_s:
                                auto_roots.add(prod_file)
                                break
                except (OSError, SyntaxError):
                    pass

        if auto_roots:
            reachable = set(auto_roots)
            stack = list(auto_roots)
            while stack:
                cur = stack.pop()
                for nxt in adj.get(cur, ()):
                    if nxt not in reachable:
                        reachable.add(nxt)
                        stack.append(nxt)
            orphans = sorted(
                cand.relative_to(root_resolved).as_posix()
                for cand in candidate_modules
                if cand not in reachable
            )
        else:
            # Tarjan SCC condensation to catch isolated mutual-import cycles (dead_a <-> dead_b)
            nodes_all = sorted(adj.keys())
            index_counter = 0
            indices: dict[Path, int] = {}
            lowlink: dict[Path, int] = {}
            scc_stack: list[Path] = []
            on_stack: set[Path] = set()
            sccs: list[list[Path]] = []

            def strongconnect(v: Path) -> None:
                nonlocal index_counter
                indices[v] = index_counter
                lowlink[v] = index_counter
                index_counter += 1
                scc_stack.append(v)
                on_stack.add(v)
                for w in sorted(adj.get(v, ())):
                    if w not in adj:
                        continue
                    if w not in indices:
                        strongconnect(w)
                        lowlink[v] = min(lowlink[v], lowlink[w])
                    elif w in on_stack:
                        lowlink[v] = min(lowlink[v], indices[w])
                if lowlink[v] == indices[v]:
                    comp: list[Path] = []
                    while True:
                        w_pop = scc_stack.pop()
                        on_stack.discard(w_pop)
                        comp.append(w_pop)
                        if w_pop == v:
                            break
                    sccs.append(comp)

            for nd in nodes_all:
                if nd not in indices:
                    strongconnect(nd)

            scc_id_by_node: dict[Path, int] = {}
            for s_idx, comp in enumerate(sccs):
                for nd in comp:
                    scc_id_by_node[nd] = s_idx
            scc_indeg: dict[int, int] = {s_idx: 0 for s_idx in range(len(sccs))}
            for u, nbrs in adj.items():
                su = scc_id_by_node.get(u, -1)
                for v in nbrs:
                    sv = scc_id_by_node.get(v, -1)
                    if su != -1 and sv != -1 and su != sv:
                        scc_indeg[sv] = scc_indeg.get(sv, 0) + 1

            dead_cycle_nodes: set[Path] = set()
            for s_idx, comp in enumerate(sccs):
                if scc_indeg.get(s_idx, 0) == 0 and len(comp) >= 2:
                    dead_cycle_nodes.update(comp)

            orphans = sorted(
                cand.relative_to(root_resolved).as_posix()
                for cand, callers in prod_Inbound_callers.items()
                if len(callers) == 0 or cand in dead_cycle_nodes
            )

    if len(candidate_modules) == 0:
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
            f"[ORPHAN_MODULE] {orphan_rel} has zero imports/references from production files."
        )

    ok = len(orphans) == 0 and len(errors) == 0
    return {
        "ok": ok,
        "valid": ok,
        "subcommand": "orphans",
        "checked_candidates": len(candidate_modules),
        "orphans": orphans,
        "errors": errors,
        "warnings": warnings,
    }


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
    decoded = buf.decode("utf-8", errors="replace").replace("\\", "/")
    return decoded, i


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
                new_p = _unquote_git_path(rest)
                return [old_p, new_p]
            return [old_p]
        if " -> " in expr:
            old_raw, new_raw = expr.split(" -> ", 1)
            return [_unquote_git_path(old_raw), _unquote_git_path(new_raw)]
    return [_unquote_git_path(expr)]


def _is_valid_feature_slug(slug: str) -> bool:
    if not slug or not FEATURE_SLUG_RE.match(slug):
        return False
    if ".." in slug or slug.endswith(".") or ".lock" in slug.lower():
        return False
    return True


def build_worktree_plan(
    repo_dir: Path | str,
    feature_slug: str,
    *,
    fail_on_dirty: bool = False,
    workers: Any = None,
    min_disk_gb: float = 12.0,
    free_disk_gb: float | None = None,
) -> dict[str, Any]:
    slug = str(feature_slug or "").strip()
    if not _is_valid_feature_slug(slug):
        return {
            "ok": False,
            "valid": False,
            "subcommand": "worktree-plan",
            "dirty": False,
            "protected_paths": [],
            "dirty_paths": [],
            "commands": [],
            "errors": [
                f"[INVALID_FEATURE_SLUG] Feature slug must match ^[A-Za-z0-9][A-Za-z0-9._-]{{0,63}}$ without '..' or '.lock' (got {feature_slug!r})."
            ],
            "warnings": [],
        }

    repo_path = Path(repo_dir) if not isinstance(repo_dir, Path) else repo_dir
    repo_resolved = repo_path.resolve()
    if not repo_resolved.is_dir():
        return {
            "ok": False,
            "valid": False,
            "subcommand": "worktree-plan",
            "dirty": False,
            "protected_paths": [],
            "dirty_paths": [],
            "commands": [],
            "errors": [f"[INVALID_REPO] Repository directory does not exist: {repo_dir}"],
            "warnings": [],
        }

    extra_errors: list[str] = []
    if not is_finite_number(min_disk_gb) or float(min_disk_gb) < 0.0:
        extra_errors.append(f"[INVALID_DISK_THRESHOLD] 'min_disk_gb' must be a non-negative number (got {min_disk_gb!r}).")
        eff_min_gb = 12.0
    else:
        eff_min_gb = float(min_disk_gb)

    if free_disk_gb is not None:
        if not is_finite_number(free_disk_gb) or float(free_disk_gb) < 0.0:
            extra_errors.append(f"[INVALID_FREE_DISK_GB] 'free_disk_gb' must be a non-negative number (got {free_disk_gb!r}).")
            eff_free_gb = eff_min_gb + 10.0
        else:
            eff_free_gb = float(free_disk_gb)
    else:
        try:
            actual_free_gb = shutil.disk_usage(repo_resolved).free / (1024**3)
        except OSError:
            actual_free_gb = eff_min_gb + 10.0
        eff_free_gb = actual_free_gb if abs(eff_min_gb - 12.0) > 1e-6 else max(actual_free_gb, eff_min_gb + 1.0)

    resolved_workers: Any = workers
    if resolved_workers is None:
        auto_tg = repo_resolved / ".gsd" / "specs" / slug / "task-graph.json"
        if auto_tg.is_file():
            try:
                resolved_workers = json.loads(auto_tg.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                extra_errors.append(f"[INVALID_TASK_GRAPH_JSON] Failed to parse {auto_tg}: {exc}")
    elif isinstance(resolved_workers, Path):
        if resolved_workers.is_file():
            try:
                resolved_workers = json.loads(resolved_workers.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                extra_errors.append(f"[INVALID_WORKERS_SPEC] Failed to parse {resolved_workers}: {exc}")
                resolved_workers = None
        else:
            extra_errors.append(f"[FILE_NOT_FOUND] Workers spec file does not exist: {resolved_workers}")
            resolved_workers = None
    elif isinstance(resolved_workers, str):
        raw_ws_str = resolved_workers.strip()
        cand_ws_path = Path(raw_ws_str)
        if not raw_ws_str.startswith(("{", "[")) and cand_ws_path.is_file():
            try:
                resolved_workers = json.loads(cand_ws_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                extra_errors.append(f"[INVALID_WORKERS_SPEC] Failed to parse {cand_ws_path}: {exc}")
                resolved_workers = None
        else:
            try:
                resolved_workers = json.loads(raw_ws_str)
            except json.JSONDecodeError as exc:
                extra_errors.append(f"[INVALID_WORKERS_SPEC] Failed to parse --workers JSON: {exc}")
                resolved_workers = None

    res = worktree_and_mcp_guard.build_pathspec_worktree_plan(
        repo_resolved,
        slug,
        workers=resolved_workers,
        fail_on_dirty=fail_on_dirty,
    )
    for ee in extra_errors:
        res["errors"].append(ee)

    if not res.get("worker_plans") and res.get("repo"):
        repo_posix = res["repo"]
        head_ref = res.get("head", "HEAD")
        staging_branch = res.get("staging_branch", f"zerg/{slug}/staging")
        res["apply_commands"] = [
            f'git -C "{repo_posix}" diff {head_ref}.."{staging_branch}" --binary | git -C "{repo_posix}" apply --check',
            f'git -C "{repo_posix}" diff {head_ref}.."{staging_branch}" --binary | git -C "{repo_posix}" apply',
        ]

    res["min_disk_gb"] = round(eff_min_gb, 3)
    res["free_disk_gb"] = round(eff_free_gb, 3)
    if eff_free_gb < eff_min_gb:
        res["isolation_mode"] = "shared_low_disk_fallback"
        warn_msg = (
            f"[LOW_DISK_SHARED_ISOLATION_FALLBACK] Free disk space ({eff_free_gb:.2f} GB) "
            f"is below minimum threshold ({eff_min_gb:.2f} GB); falling back to shared workspace isolation "
            "with pairwise-disjoint files_owned and 0 git worktree add commands."
        )
        res["warnings"].append(warn_msg)
        res.setdefault("diagnostics", []).append(
            {
                "severity": "warning",
                "code": "LOW_DISK_SHARED_ISOLATION_FALLBACK",
                "message": warn_msg,
                "free_disk_gb": round(eff_free_gb, 3),
                "min_disk_gb": round(eff_min_gb, 3),
            }
        )
        res["commands"] = []
        res["staging_commands"] = []
        res["cleanup_commands"] = []
        w_plans = res.get("worker_plans", [])
        for wp in w_plans:
            wp["worktree_add_command"] = None
            wp["isolation"] = "shared"
            wp["isolation_mode"] = "shared_low_disk_fallback"
        for i_p in range(len(w_plans)):
            for j_p in range(i_p + 1, len(w_plans)):
                for pa in w_plans[i_p].get("files_owned", []):
                    for pb in w_plans[j_p].get("files_owned", []):
                        if worktree_and_mcp_guard.pathspecs_overlap(pa, pb):
                            col_msg = (
                                f"[SHARED_ISOLATION_BUILDER_COLLISION] Low-disk shared fallback requires pairwise-disjoint "
                                f"files_owned, but {w_plans[i_p]['worker_id']!r} ({pa!r}) and {w_plans[j_p]['worker_id']!r} ({pb!r}) overlap."
                            )
                            if col_msg not in res["errors"]:
                                res["errors"].append(col_msg)
    else:
        res["isolation_mode"] = "worktree"

    res["ok"] = len(res["errors"]) == 0
    res["valid"] = res["ok"]
    return res


def _legacy_build_worktree_plan_unused(
    repo_dir: Path, feature_slug: str, *, fail_on_dirty: bool = False
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []

    slug = feature_slug.strip()
    if not _is_valid_feature_slug(slug):
        errors.append(
            f"[INVALID_FEATURE_SLUG] Feature slug must match ^[A-Za-z0-9][A-Za-z0-9._-]{{0,63}}$ without '..' or '.lock' (got {feature_slug!r})."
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
        }

    repo_resolved = repo_dir.resolve()
    if not repo_resolved.is_dir():
        errors.append(f"[INVALID_REPO] Repository directory does not exist: {repo_dir}")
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
        }

    proc = subprocess.run(
        ["git", "-C", str(repo_resolved), "status", "--porcelain"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        stderr_msg = proc.stderr.strip() or "git status --porcelain failed"
        errors.append(f"[GIT_STATUS_FAILED] {stderr_msg}")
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
        }

    head_proc = subprocess.run(
        ["git", "-C", str(repo_resolved), "rev-parse", "--verify", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    head_ref = head_proc.stdout.strip() if head_proc.returncode == 0 else "HEAD"

    dirty_paths: list[str] = []
    tracked_dirty: list[str] = []
    untracked_paths: list[str] = []
    seen_paths: set[str] = set()

    for line in proc.stdout.splitlines():
        if len(line) < 4:
            continue
        xy = line[:2]
        path_expr = line[3:]
        extracted = _parse_porcelain_paths(xy, path_expr)

        for p in extracted:
            if p not in seen_paths:
                seen_paths.add(p)
                dirty_paths.append(p)
            if xy == "??":
                if p not in untracked_paths:
                    untracked_paths.append(p)
            else:
                if p not in tracked_dirty:
                    tracked_dirty.append(p)

    dirty = len(dirty_paths) > 0
    repo_posix = repo_resolved.as_posix()
    wt_root_posix = (repo_resolved.parent / ".zerg-worktrees").as_posix()
    staging_wt_posix = f"{wt_root_posix}/{repo_resolved.name}-{slug}-staging"
    worker_wt_base_posix = f"{wt_root_posix}/{repo_resolved.name}-{slug}-workers"
    staging_branch = f"zerg/{slug}/staging"

    staging_commands = [
        f'git -C "{repo_posix}" worktree add -B "{staging_branch}" "{staging_wt_posix}" {head_ref}',
        f'git -C "{repo_posix}" worktree add -B "zerg/{slug}/<task-id>" "{worker_wt_base_posix}/<task-id>" "{staging_branch}"',
    ]
    apply_commands = [
        f'git -C "{repo_posix}" diff {head_ref}.."{staging_branch}" --binary | git -C "{repo_posix}" apply --check',
        f'git -C "{repo_posix}" diff {head_ref}.."{staging_branch}" --binary | git -C "{repo_posix}" apply',
    ]
    cleanup_commands = [
        f'git -C "{repo_posix}" worktree remove "{staging_wt_posix}"',
    ]

    if dirty:
        warnings.append(
            f"[DIRTY_WORKTREE] Parent checkout has {len(dirty_paths)} uncommitted/untracked entry(s); "
            f"never merge, reset, stash, or checkout inside {repo_posix}. Run all staging and worker waves in isolated worktrees."
        )
        if fail_on_dirty:
            errors.append(
                f"[DIRTY_REPO_BLOCKED] Dirty parent checkout detected with {len(dirty_paths)} path(s)."
            )

    ok = len(errors) == 0
    return {
        "ok": ok,
        "valid": ok,
        "subcommand": "worktree-plan",
        "repo": repo_posix,
        "feature": slug,
        "head": head_ref,
        "dirty": dirty,
        "protected_paths": dirty_paths,
        "dirty_paths": dirty_paths,
        "tracked_dirty_paths": tracked_dirty,
        "untracked_paths": untracked_paths,
        "staging_branch": staging_branch,
        "staging_worktree": staging_wt_posix,
        "worker_worktree_base": worker_wt_base_posix,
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
    }


def _extract_py_func_signature(node: ast.FunctionDef | ast.AsyncFunctionDef, *, is_method: bool = False) -> dict[str, Any]:
    posonly = [a.arg for a in node.args.posonlyargs]
    reg_args = [a.arg for a in node.args.args]
    all_pos = posonly + reg_args

    is_staticmethod = False
    for dec in node.decorator_list:
        dec_name = None
        if isinstance(dec, ast.Name):
            dec_name = dec.id
        elif isinstance(dec, ast.Attribute):
            dec_name = dec.attr
        if dec_name == "staticmethod":
            is_staticmethod = True
            break

    effective_pos = list(all_pos)
    effective_posonly = list(posonly)
    effective_reg = list(reg_args)
    if is_method and not is_staticmethod and effective_pos and effective_pos[0] in ("self", "cls"):
        effective_pos = effective_pos[1:]
        if effective_posonly:
            effective_posonly = effective_posonly[1:]
        elif effective_reg:
            effective_reg = effective_reg[1:]

    num_defaults = len(node.args.defaults)
    total_pos = len(effective_pos)
    required_pos = max(0, total_pos - num_defaults)

    kwonly = [a.arg for a in node.args.kwonlyargs]
    required_kwonly: list[str] = []
    for kw_arg, kw_def in zip(node.args.kwonlyargs, node.args.kw_defaults):
        if kw_def is None:
            required_kwonly.append(kw_arg.arg)

    has_vararg = node.args.vararg is not None
    has_kwarg = node.args.kwarg is not None
    max_pos: int | None = None if has_vararg else total_pos

    return {
        "kind": "async_function" if isinstance(node, ast.AsyncFunctionDef) else "function",
        "posonlyargs": effective_posonly,
        "args": effective_reg,
        "params": effective_pos,
        "vararg": node.args.vararg.arg if node.args.vararg else None,
        "kwonlyargs": kwonly,
        "required_kwonlyargs": required_kwonly,
        "kwarg": node.args.kwarg.arg if node.args.kwarg else None,
        "min_args": required_pos,
        "max_args": max_pos,
        "required_args": required_pos,
        "total_pos_args": total_pos,
        "has_vararg": has_vararg,
        "has_kwarg": has_kwarg,
    }


def _extract_py_module_symbols(file_path: Path, source: str | None = None) -> dict[str, Any]:
    if source is None:
        try:
            source = file_path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            return {
                "ok": False,
                "syntax_error": f"Failed to read {file_path}: {exc}",
                "symbols": {},
                "all_exports": None,
                "undefined_all": [],
            }
    try:
        tree = ast.parse(source, filename=str(file_path))
    except SyntaxError as exc:
        return {
            "ok": False,
            "syntax_error": f"{file_path.as_posix()}:{exc.lineno or 1}: {exc.msg}",
            "symbols": {},
            "all_exports": None,
            "undefined_all": [],
        }

    defined_symbols: dict[str, dict[str, Any]] = {}
    imported_names: set[str] = set()
    explicit_all: list[str] | None = None

    def _collect_target_names(target: ast.AST) -> list[str]:
        if isinstance(target, ast.Name):
            return [target.id]
        if isinstance(target, (ast.Tuple, ast.List)):
            names: list[str] = []
            for elt in target.elts:
                names.extend(_collect_target_names(elt))
            return names
        return []

    def _extract_str_seq(val: ast.AST | None) -> list[str] | None:
        if isinstance(val, (ast.List, ast.Tuple, ast.Set)):
            items: list[str] = []
            for elt in val.elts:
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                    items.append(elt.value)
                else:
                    return None
            return items
        return None

    def _scan_stmts(stmts: list[ast.stmt]) -> None:
        nonlocal explicit_all
        for stmt in stmts:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                sig = _extract_py_func_signature(stmt, is_method=False)
                defined_symbols[stmt.name] = sig
            elif isinstance(stmt, ast.ClassDef):
                methods: dict[str, dict[str, Any]] = {}
                class_vars: set[str] = set()
                for cstmt in stmt.body:
                    if isinstance(cstmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        if not cstmt.name.startswith("_") or cstmt.name == "__init__":
                            methods[cstmt.name] = _extract_py_func_signature(cstmt, is_method=True)
                    elif isinstance(cstmt, ast.Assign):
                        for t in cstmt.targets:
                            for cname in _collect_target_names(t):
                                if not cname.startswith("_"):
                                    class_vars.add(cname)
                    elif isinstance(cstmt, ast.AnnAssign) and isinstance(cstmt.target, ast.Name):
                        if not cstmt.target.id.startswith("_"):
                            class_vars.add(cstmt.target.id)
                init_sig = methods.get("__init__")
                defined_symbols[stmt.name] = {
                    "kind": "class",
                    "methods": methods,
                    "attributes": sorted(class_vars),
                    "min_args": init_sig["min_args"] if init_sig else 0,
                    "max_args": init_sig["max_args"] if init_sig else 0,
                    "params": init_sig["params"] if init_sig else [],
                    "kwonlyargs": init_sig["kwonlyargs"] if init_sig else [],
                    "required_kwonlyargs": init_sig["required_kwonlyargs"] if init_sig else [],
                    "has_vararg": init_sig["has_vararg"] if init_sig else False,
                    "has_kwarg": init_sig["has_kwarg"] if init_sig else False,
                }
            elif isinstance(stmt, ast.Assign):
                for t in stmt.targets:
                    if isinstance(t, ast.Name) and t.id == "__all__":
                        seq = _extract_str_seq(stmt.value)
                        if seq is not None:
                            explicit_all = seq
                    for vname in _collect_target_names(t):
                        if vname != "__all__" and vname not in defined_symbols:
                            defined_symbols[vname] = {"kind": "variable"}
            elif isinstance(stmt, ast.AnnAssign):
                if isinstance(stmt.target, ast.Name):
                    vname = stmt.target.id
                    if vname == "__all__" and stmt.value is not None:
                        seq = _extract_str_seq(stmt.value)
                        if seq is not None:
                            explicit_all = seq
                    elif vname not in defined_symbols:
                        defined_symbols[vname] = {"kind": "variable"}
            elif isinstance(stmt, ast.AugAssign):
                if isinstance(stmt.target, ast.Name) and stmt.target.id == "__all__" and explicit_all is not None:
                    if isinstance(stmt.op, ast.Add):
                        seq = _extract_str_seq(stmt.value)
                        if seq is not None:
                            explicit_all.extend(seq)
            elif isinstance(stmt, (ast.Import, ast.ImportFrom)):
                for alias in stmt.names:
                    if alias.name == "*":
                        continue
                    bound = alias.asname or alias.name.split(".")[0]
                    imported_names.add(bound)
                    if bound not in defined_symbols:
                        defined_symbols[bound] = {"kind": "variable", "imported": True}
            elif isinstance(stmt, (ast.If, ast.Try)):
                for child_list in (
                    getattr(stmt, "body", []),
                    getattr(stmt, "orelse", []),
                    getattr(stmt, "finalbody", []),
                ):
                    _scan_stmts(child_list)
                for handler in getattr(stmt, "handlers", []):
                    _scan_stmts(handler.body)

    _scan_stmts(tree.body)

    undefined_all: list[str] = []
    public_symbols: dict[str, dict[str, Any]] = {}
    if explicit_all is not None:
        for exp_name in explicit_all:
            if exp_name in defined_symbols:
                public_symbols[exp_name] = defined_symbols[exp_name]
            elif exp_name in imported_names:
                public_symbols[exp_name] = {"kind": "variable", "imported": True}
            else:
                undefined_all.append(exp_name)
    else:
        for sym_name, sym_info in defined_symbols.items():
            if not sym_name.startswith("_") and not sym_info.get("imported", False):
                public_symbols[sym_name] = sym_info
            elif not sym_name.startswith("_") and file_path.name == "__init__.py":
                public_symbols[sym_name] = sym_info

    return {
        "ok": True,
        "syntax_error": None,
        "symbols": public_symbols,
        "all_defined_symbols": defined_symbols,
        "all_exports": explicit_all,
        "undefined_all": undefined_all,
    }


def _split_top_level_commas(text: str) -> list[str]:
    parts: list[str] = []
    cur: list[str] = []
    depth_paren = 0
    depth_Angle = 0
    depth_brace = 0
    depth_bracket = 0
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "(" :
            depth_paren += 1
        elif ch == ")":
            depth_paren = max(0, depth_paren - 1)
        elif ch == "<":
            depth_Angle += 1
        elif ch == ">":
            if i == 0 or text[i - 1] != "=":
                depth_Angle = max(0, depth_Angle - 1)
        elif ch == "{":
            depth_brace += 1
        elif ch == "}":
            depth_brace = max(0, depth_brace - 1)
        elif ch == "[":
            depth_bracket += 1
        elif ch == "]":
            depth_bracket = max(0, depth_bracket - 1)
        elif (
            ch == ","
            and depth_paren == 0
            and depth_Angle == 0
            and depth_brace == 0
            and depth_bracket == 0
        ):
            part = "".join(cur).strip()
            if part:
                parts.append(part)
            cur = []
            i += 1
            continue
        cur.append(ch)
        i += 1
    tail = "".join(cur).strip()
    if tail:
        parts.append(tail)
    return parts


def _parse_ts_param_list(raw_params: str) -> dict[str, Any]:
    items = _split_top_level_commas(raw_params)
    param_names: list[str] = []
    min_args = 0
    has_vararg = False

    for idx, item in enumerate(items):
        cleaned = re.sub(r"^(?:public|private|protected|readonly)\s+", "", item.strip())
        if not cleaned:
            continue
        if cleaned.startswith("..."):
            has_vararg = True
            rest_name = cleaned[3:].split(":", 1)[0].split("=", 1)[0].strip().rstrip("?")
            if rest_name:
                param_names.append(rest_name)
            continue

        top_eq = False
        top_q = False
        dp = da = db = dk = 0
        head_chars: list[str] = []
        saw_colon = False
        for k, ch in enumerate(cleaned):
            if ch == "(":
                dp += 1
            elif ch == ")":
                dp = max(0, dp - 1)
            elif ch == "<":
                da += 1
            elif ch == ">":
                if k == 0 or cleaned[k - 1] != "=":
                    da = max(0, da - 1)
            elif ch == "{":
                db += 1
            elif ch == "}":
                db = max(0, db - 1)
            elif ch == "[":
                dk += 1
            elif ch == "]":
                dk = max(0, dk - 1)
            elif dp == 0 and da == 0 and db == 0 and dk == 0:
                if ch == ":" and not saw_colon:
                    saw_colon = True
                elif ch == "=" and (k + 1 >= len(cleaned) or cleaned[k + 1] != ">"):
                    top_eq = True
                    break
            if not saw_colon and not top_eq and dp == 0 and da == 0 and db == 0 and dk == 0:
                if ch == "?":
                    top_q = True
                else:
                    head_chars.append(ch)
            elif not saw_colon and not top_eq:
                head_chars.append(ch)

        raw_name = "".join(head_chars).strip()
        if idx == 0 and raw_name == "this":
            continue
        if raw_name.startswith("{") or raw_name.startswith("["):
            p_name = f"_destructured_{len(param_names)}"
        else:
            p_name = re.sub(r"[^A-Za-z0-9_$]", "", raw_name) or f"_arg_{len(param_names)}"
        param_names.append(p_name)
        if not top_eq and not top_q:
            min_args += 1

    max_args: int | None = None if has_vararg else len(param_names)
    return {
        "params": param_names,
        "args": param_names,
        "posonlyargs": [],
        "kwonlyargs": [],
        "required_kwonlyargs": [],
        "min_args": min_args,
        "max_args": max_args,
        "required_args": min_args,
        "total_pos_args": len(param_names),
        "has_vararg": has_vararg,
        "has_kwarg": False,
        "vararg": param_names[-1] if has_vararg and param_names else None,
        "kwarg": None,
    }


def _find_matching_delim(text: str, open_pos: int, open_ch: str, close_ch: str) -> int:
    depth = 0
    i = open_pos
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _skip_ts_generics(text: str, pos: int) -> int:
    n = len(text)
    while pos < n and text[pos].isspace():
        pos += 1
    if pos < n and text[pos] == "<":
        end_g = _find_matching_delim(text, pos, "<", ">")
        if end_g != -1:
            pos = end_g + 1
            while pos < n and text[pos].isspace():
                pos += 1
    return pos


def _extract_ts_class_methods(class_body: str) -> dict[str, dict[str, Any]]:
    methods: dict[str, dict[str, Any]] = {}
    i = 0
    n = len(class_body)
    depth_brace = 0
    ts_keywords = {
        "if",
        "for",
        "while",
        "switch",
        "catch",
        "function",
        "return",
        "new",
        "typeof",
        "delete",
        "void",
        "throw",
        "super",
    }

    while i < n:
        ch = class_body[i]
        if ch == "{":
            depth_brace += 1
            i += 1
            continue
        if ch == "}":
            depth_brace = max(0, depth_brace - 1)
            i += 1
            continue
        if depth_brace == 0:
            m = re.match(
                r"\s*(?:(?:public|private|protected|static|readonly|override|abstract|async|get|set)\s+)*"
                r"(\*?\s*[A-Za-z_$][A-Za-z0-9_$]*)",
                class_body[i:],
            )
            if m:
                full_prefix = m.group(0)
                raw_name = m.group(1).lstrip("* ").strip()
                mod_tokens = set(re.findall(r"\b(?:private|protected|async)\b", full_prefix))
                after_name = i + m.end()
                after_gen = _skip_ts_generics(class_body, after_name)
                if after_gen < n and class_body[after_gen] == "(":
                    close_p = _find_matching_delim(class_body, after_gen, "(", ")")
                    if close_p != -1:
                        if (
                            raw_name not in ts_keywords
                            and "private" not in mod_tokens
                            and "protected" not in mod_tokens
                            and not raw_name.startswith("#")
                        ):
                            norm_mname = "__init__" if raw_name == "constructor" else raw_name
                            sig = _parse_ts_param_list(class_body[after_gen + 1 : close_p])
                            sig["kind"] = "async_function" if "async" in mod_tokens else "function"
                            methods[norm_mname] = sig
                            if raw_name == "constructor":
                                methods["constructor"] = dict(sig)
                        i = close_p + 1
                        continue
                elif after_gen < n and class_body[after_gen] in (":", "="):
                    eq_pos = class_body.find("=", after_gen)
                    semi_pos = class_body.find(";", after_gen)
                    nl_pos = class_body.find("\n", after_gen)
                    bound_end = min(
                        p for p in (semi_pos, nl_pos, n) if p != -1
                    )
                    if eq_pos != -1 and eq_pos < bound_end:
                        rhs = class_body[eq_pos + 1 :].lstrip()
                        m_arrow = re.match(r"^(async\s+)?", rhs)
                        is_async_arrow = bool(m_arrow and m_arrow.group(1))
                        pos_after_async = len(m_arrow.group(0)) if m_arrow else 0
                        pos_p = _skip_ts_generics(rhs, pos_after_async)
                        if pos_p < len(rhs) and rhs[pos_p] == "(":
                            close_p = _find_matching_delim(rhs, pos_p, "(", ")")
                            if close_p != -1 and "=>" in rhs[close_p + 1 : close_p + 80]:
                                if (
                                    "private" not in mod_tokens
                                    and "protected" not in mod_tokens
                                    and not raw_name.startswith("#")
                                ):
                                    sig = _parse_ts_param_list(rhs[pos_p + 1 : close_p])
                                    sig["kind"] = "async_function" if is_async_arrow else "function"
                                    methods[raw_name] = sig
                                i = eq_pos + 1 + close_p + 1
                                continue
        i += 1
    return methods


def _extract_ts_module_symbols(file_path: Path, source: str | None = None) -> dict[str, Any]:
    if source is None:
        try:
            source = file_path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            return {
                "ok": False,
                "syntax_error": f"Failed to read {file_path}: {exc}",
                "symbols": {},
                "all_exports": None,
                "undefined_all": [],
            }

    sanitized, _ = _tokenize_ts_source(source)
    local_defs: dict[str, dict[str, Any]] = {}
    exported_symbols: dict[str, dict[str, Any]] = {}

    fn_pattern = re.compile(
        r"\b(export\s+)?(default\s+)?(declare\s+)?(async\s+)?function\s*\*?\s*([A-Za-z_$][A-Za-z0-9_$]*)?"
    )
    for m in fn_pattern.finditer(sanitized):
        is_export = bool(m.group(1))
        is_default = bool(m.group(2))
        is_async = bool(m.group(4))
        fn_name = m.group(5) or ("default" if is_default else None)
        if not fn_name:
            continue
        pos_after = _skip_ts_generics(sanitized, m.end())
        if pos_after < len(sanitized) and sanitized[pos_after] == "(":
            close_p = _find_matching_delim(sanitized, pos_after, "(", ")")
            if close_p != -1:
                sig = _parse_ts_param_list(sanitized[pos_after + 1 : close_p])
                sig["kind"] = "async_function" if is_async else "function"
                local_defs[fn_name] = sig
                if is_export:
                    exported_symbols[fn_name] = sig
                    if is_default and fn_name != "default":
                        exported_symbols["default"] = sig

    cls_pattern = re.compile(
        r"\b(export\s+)?(default\s+)?(declare\s+)?(abstract\s+)?class\s+([A-Za-z_$][A-Za-z0-9_$]*)?"
    )
    for m in cls_pattern.finditer(sanitized):
        is_export = bool(m.group(1))
        is_default = bool(m.group(2))
        cls_name = m.group(5) or ("default" if is_default else None)
        if not cls_name:
            continue
        brace_pos = sanitized.find("{", m.end())
        methods: dict[str, dict[str, Any]] = {}
        if brace_pos != -1:
            close_b = _find_matching_delim(sanitized, brace_pos, "{", "}")
            if close_b != -1:
                methods = _extract_ts_class_methods(sanitized[brace_pos + 1 : close_b])
        ctor = methods.get("constructor") or methods.get("__init__")
        cls_info: dict[str, Any] = {
            "kind": "class",
            "methods": methods,
            "min_args": ctor["min_args"] if ctor else 0,
            "max_args": ctor["max_args"] if ctor else 0,
            "params": ctor["params"] if ctor else [],
            "kwonlyargs": [],
            "required_kwonlyargs": [],
            "has_vararg": ctor["has_vararg"] if ctor else False,
            "has_kwarg": False,
        }
        local_defs[cls_name] = cls_info
        if is_export:
            exported_symbols[cls_name] = cls_info
            if is_default and cls_name != "default":
                exported_symbols["default"] = cls_info

    type_pattern = re.compile(
        r"\b(export\s+)?(declare\s+)?(interface|type|enum)\s+([A-Za-z_$][A-Za-z0-9_$]*)"
    )
    for m in type_pattern.finditer(sanitized):
        is_export = bool(m.group(1))
        raw_kind = m.group(3)
        t_name = m.group(4)
        info = {"kind": raw_kind}
        local_defs[t_name] = info
        if is_export:
            exported_symbols[t_name] = info

    var_pattern = re.compile(
        r"\b(export\s+)?(declare\s+)?(?:const|let|var)\s+([A-Za-z_$][A-Za-z0-9_$]*)"
    )
    for m in var_pattern.finditer(sanitized):
        is_export = bool(m.group(1))
        v_name = m.group(3)
        rest = sanitized[m.end() :]
        eq_match = re.match(r"\s*(?::[^=;\n]+)?=\s*", rest)
        sig_info: dict[str, Any] = {"kind": "variable"}
        if eq_match:
            rhs = rest[eq_match.end() :].lstrip()
            m_async = re.match(r"^(async\s+)?", rhs)
            is_async = bool(m_async and m_async.group(1))
            p_idx = _skip_ts_generics(rhs, len(m_async.group(0)) if m_async else 0)
            if p_idx < len(rhs) and rhs[p_idx] == "(":
                close_p = _find_matching_delim(rhs, p_idx, "(", ")")
                if close_p != -1:
                    after_p = rhs[close_p + 1 :].lstrip()
                    if after_p.startswith("=>") or "=>" in after_p[:80]:
                        sig_info = _parse_ts_param_list(rhs[p_idx + 1 : close_p])
                        sig_info["kind"] = "async_function" if is_async else "function"
            elif rhs.startswith("function"):
                fn_rhs = rhs[len("function") :].lstrip()
                if fn_rhs.startswith("*"):
                    fn_rhs = fn_rhs[1:].lstrip()
                m_fn_id = re.match(r"^[A-Za-z_$][A-Za-z0-9_$]*", fn_rhs)
                p_idx2 = _skip_ts_generics(fn_rhs, m_fn_id.end() if m_fn_id else 0)
                if p_idx2 < len(fn_rhs) and fn_rhs[p_idx2] == "(":
                    close_p2 = _find_matching_delim(fn_rhs, p_idx2, "(", ")")
                    if close_p2 != -1:
                        sig_info = _parse_ts_param_list(fn_rhs[p_idx2 + 1 : close_p2])
                        sig_info["kind"] = "async_function" if is_async else "function"
        local_defs[v_name] = sig_info
        if is_export:
            exported_symbols[v_name] = sig_info

    reexport_pattern = re.compile(r"\bexport\s+(?:type\s+)?\{([^}]*)\}")
    for m in reexport_pattern.finditer(sanitized):
        clause = m.group(1)
        for part in clause.split(","):
            cleaned = re.sub(r"^type\s+", "", part.strip()).strip()
            if not cleaned:
                continue
            if re.search(r"\bas\b", cleaned):
                orig, alias = [x.strip() for x in re.split(r"\bas\b", cleaned, maxsplit=1)]
            else:
                orig = alias = cleaned
            orig = re.sub(r"[^A-Za-z0-9_$]", "", orig)
            alias = re.sub(r"[^A-Za-z0-9_$]", "", alias)
            if not alias:
                continue
            if orig in local_defs:
                exported_symbols[alias] = local_defs[orig]
            elif alias not in exported_symbols:
                exported_symbols[alias] = {"kind": "reexport", "flexible_kind": True}

    default_expr_pattern = re.compile(r"\bexport\s+default\s+([A-Za-z_$][A-Za-z0-9_$]*)")
    for m in default_expr_pattern.finditer(sanitized):
        tok = m.group(1)
        if tok in ("function", "class", "async", "abstract", "interface"):
            continue
        if tok in local_defs:
            exported_symbols["default"] = local_defs[tok]
            if tok not in exported_symbols:
                exported_symbols[tok] = local_defs[tok]
        elif "default" not in exported_symbols:
            exported_symbols["default"] = {"kind": "variable", "flexible_kind": True}

    if re.search(r"\bexport\s+default\b", sanitized) and "default" not in exported_symbols:
        exported_symbols["default"] = {"kind": "variable", "flexible_kind": True}

    return {
        "ok": True,
        "syntax_error": None,
        "symbols": exported_symbols,
        "all_defined_symbols": local_defs,
        "all_exports": None,
        "undefined_all": [],
    }


def extract_module_symbols(file_path: Path, source: str | None = None) -> dict[str, Any]:
    ext = file_path.suffix.lower()
    if ext in PY_EXTS:
        return _extract_py_module_symbols(file_path, source)
    if ext in TS_JS_EXTS:
        return _extract_ts_module_symbols(file_path, source)
    return {
        "ok": False,
        "syntax_error": f"Unsupported file extension for symbol extraction: {file_path.suffix}",
        "symbols": {},
        "all_exports": None,
        "undefined_all": [],
    }


def _collect_symbol_files(target_path: Path) -> tuple[Path, dict[str, Path]]:
    resolved = target_path.resolve()
    if resolved.is_file():
        return resolved.parent, {resolved.name: resolved}
    files_map: dict[str, Path] = {}
    if not resolved.is_dir():
        return resolved, files_map
    supported_exts = PY_EXTS | TS_JS_EXTS
    for dirpath, dirnames, filenames in os.walk(resolved):
        dirnames[:] = [d for d in sorted(dirnames) if d not in IGNORED_WALK_DIRS]
        for fname in sorted(filenames):
            fpath = (Path(dirpath) / fname).resolve()
            if fpath.suffix.lower() not in supported_exts:
                continue
            if fpath.name.lower().endswith((".d.ts", ".d.mts", ".d.cts")):
                continue
            rel = fpath.relative_to(resolved).as_posix()
            if _is_non_production_file(rel):
                continue
            files_map[rel] = fpath
    return resolved, files_map


def _build_contract_from_baseline(
    baseline_path: Path,
) -> tuple[dict[str, Any] | None, list[str]]:
    errors: list[str] = []
    if not baseline_path.exists():
        errors.append(f"[FILE_NOT_FOUND] Baseline path does not exist: {baseline_path}")
        return None, errors
    _, b_files = _collect_symbol_files(baseline_path)
    if not b_files:
        errors.append(
            f"[EMPTY_SYMBOL_CONTRACT] No supported Python/TS/JS modules found in baseline: {baseline_path}"
        )
        return None, errors

    modules_spec: dict[str, Any] = {}
    for rel_path, fpath in sorted(b_files.items()):
        ext_res = extract_module_symbols(fpath)
        if not ext_res["ok"]:
            errors.append(f"[SYNTAX_ERROR] Baseline syntax error in {rel_path}: {ext_res['syntax_error']}")
            continue
        for undef_name in ext_res.get("undefined_all", []):
            errors.append(
                f"[UNDEFINED_ALL_EXPORT] Baseline {rel_path} __all__ lists undefined symbol {undef_name!r}."
            )
        syms = ext_res["symbols"]
        mod_entry: dict[str, Any] = {
            "exports": sorted(syms.keys()),
            "functions": {},
            "classes": {},
            "symbols": {},
        }
        for sname, sinfo in sorted(syms.items()):
            skind = sinfo.get("kind", "variable")
            if skind in ("function", "async_function"):
                mod_entry["functions"][sname] = {
                    "kind": skind,
                    "min_args": sinfo.get("min_args", 0),
                    "max_args": sinfo.get("max_args"),
                    "params": sinfo.get("params", []),
                    "posonlyargs": sinfo.get("posonlyargs", []),
                    "kwonlyargs": sinfo.get("kwonlyargs", []),
                    "required_kwonlyargs": sinfo.get("required_kwonlyargs", []),
                    "has_vararg": sinfo.get("has_vararg", False),
                    "has_kwarg": sinfo.get("has_kwarg", False),
                }
            elif skind == "class":
                methods_spec: dict[str, Any] = {}
                for mname, minfo in sorted(sinfo.get("methods", {}).items()):
                    methods_spec[mname] = {
                        "kind": minfo.get("kind", "function"),
                        "min_args": minfo.get("min_args", 0),
                        "max_args": minfo.get("max_args"),
                        "params": minfo.get("params", []),
                        "posonlyargs": minfo.get("posonlyargs", []),
                        "kwonlyargs": minfo.get("kwonlyargs", []),
                        "required_kwonlyargs": minfo.get("required_kwonlyargs", []),
                        "has_vararg": minfo.get("has_vararg", False),
                        "has_kwarg": minfo.get("has_kwarg", False),
                    }
                mod_entry["classes"][sname] = {
                    "kind": "class",
                    "methods": methods_spec,
                }
            else:
                mod_entry["symbols"][sname] = {"kind": skind}
        modules_spec[rel_path] = mod_entry

    return {"modules": modules_spec}, errors


def _kinds_compatible(expected_kind: str, actual_info: dict[str, Any], *, strict_signatures: bool) -> bool:
    if actual_info.get("flexible_kind"):
        return True
    actual_kind = actual_info.get("kind", "variable")
    exp = expected_kind.lower().strip()
    act = actual_kind.lower().strip()
    if exp == act:
        return True
    if exp in ("variable", "constant", "const", "let", "var", "any", "export", "reexport") and act in (
        "variable",
        "constant",
        "reexport",
    ):
        return True
    if exp in ("any", "export", "symbol"):
        return True
    if exp in ("type", "interface") and act in ("type", "interface"):
        return True
    if not strict_signatures and exp in ("function", "async_function") and act in ("function", "async_function"):
        return True
    return False


def _verify_callable_signature(
    mod_label: str,
    qual_name: str,
    spec: dict[str, Any],
    actual: dict[str, Any],
    *,
    strict_signatures: bool,
    add_error: Any,
    signature_mismatches: list[str],
) -> None:
    if actual.get("flexible_kind"):
        return
    exp_kind = spec.get("kind")
    if exp_kind is None and "async" in spec:
        exp_kind = "async_function" if spec["async"] else "function"
    if isinstance(exp_kind, str) and not _kinds_compatible(exp_kind, actual, strict_signatures=strict_signatures):
        msg = (
            f"{mod_label}:{qual_name} expected kind {exp_kind!r}, "
            f"got {actual.get('kind')!r}."
        )
        signature_mismatches.append(f"{mod_label}:{qual_name}")
        add_error("SYMBOL_KIND_MISMATCH", msg, module=mod_label, symbol=qual_name)
        return

    if not strict_signatures:
        return

    act_min = actual.get("min_args", 0)
    act_max = actual.get("max_args")
    act_params = actual.get("params", [])
    act_kwonly = set(actual.get("kwonlyargs", []))
    act_req_kwonly = set(actual.get("required_kwonlyargs", []))
    act_has_vararg = bool(actual.get("has_vararg", False))
    act_has_kwarg = bool(actual.get("has_kwarg", False))

    exp_min = spec.get("min_args", spec.get("required_args"))
    exp_max = spec.get("max_args")
    exp_arity = spec.get("arity")
    exp_params = spec.get("params", spec.get("args"))

    if is_strict_int(exp_arity):
        if act_min > exp_arity or (act_max is not None and act_max < exp_arity):
            msg = (
                f"{mod_label}:{qual_name} cannot accept arity {exp_arity} "
                f"(actual min_args={act_min}, max_args={act_max})."
            )
            signature_mismatches.append(f"{mod_label}:{qual_name}")
            add_error("SIGNATURE_ARITY_MISMATCH", msg, module=mod_label, symbol=qual_name)
            return

    if is_strict_int(exp_min):
        if act_min > exp_min:
            msg = (
                f"{mod_label}:{qual_name} required positional argument count increased "
                f"from {exp_min} to {act_min}."
            )
            signature_mismatches.append(f"{mod_label}:{qual_name}")
            add_error("SIGNATURE_ARITY_MISMATCH", msg, module=mod_label, symbol=qual_name)
            return
        if act_max is not None and act_max < exp_min:
            msg = (
                f"{mod_label}:{qual_name} max positional arguments ({act_max}) is less "
                f"than contract min_args ({exp_min})."
            )
            signature_mismatches.append(f"{mod_label}:{qual_name}")
            add_error("SIGNATURE_ARITY_MISMATCH", msg, module=mod_label, symbol=qual_name)
            return

    if "max_args" in spec:
        if exp_max is None:
            if not act_has_vararg:
                msg = (
                    f"{mod_label}:{qual_name} contract requires variadic *args/rest parameter "
                    f"(max_args=None), but actual max_args={act_max}."
                )
                signature_mismatches.append(f"{mod_label}:{qual_name}")
                add_error("SIGNATURE_ARITY_MISMATCH", msg, module=mod_label, symbol=qual_name)
                return
        elif is_strict_int(exp_max):
            if act_min > exp_max or (act_max is not None and act_max < exp_max):
                msg = (
                    f"{mod_label}:{qual_name} cannot accept {exp_max} positional arguments "
                    f"(actual min_args={act_min}, max_args={act_max})."
                )
                signature_mismatches.append(f"{mod_label}:{qual_name}")
                add_error("SIGNATURE_ARITY_MISMATCH", msg, module=mod_label, symbol=qual_name)
                return

    if isinstance(exp_params, list):
        if "min_args" not in spec and "required_args" not in spec and "arity" not in spec:
            if act_min > len(exp_params) or (act_max is not None and act_max < len(exp_params)):
                msg = (
                    f"{mod_label}:{qual_name} parameter count mismatch: contract expects "
                    f"{len(exp_params)} params {exp_params!r}, got {act_params!r} (min_args={act_min}, max_args={act_max})."
                )
                signature_mismatches.append(f"{mod_label}:{qual_name}")
                add_error("SIGNATURE_ARITY_MISMATCH", msg, module=mod_label, symbol=qual_name)
                return
        if len(act_params) < len(exp_params) and not act_has_vararg:
            msg = (
                f"{mod_label}:{qual_name} has fewer parameters ({act_params!r}) "
                f"than contract ({exp_params!r})."
            )
            signature_mismatches.append(f"{mod_label}:{qual_name}")
            add_error("SIGNATURE_ARITY_MISMATCH", msg, module=mod_label, symbol=qual_name)
            return
        act_posonly_len = len(actual.get("posonlyargs", []))
        for idx, exp_p in enumerate(exp_params):
            if not isinstance(exp_p, str) or exp_p.startswith("_"):
                continue
            if idx < len(act_params):
                if act_params[idx] != exp_p:
                    msg = (
                        f"{mod_label}:{qual_name} parameter {idx + 1} name mismatch: "
                        f"expected {exp_p!r}, got {act_params[idx]!r}."
                    )
                    signature_mismatches.append(f"{mod_label}:{qual_name}")
                    add_error("SIGNATURE_PARAM_MISMATCH", msg, module=mod_label, symbol=qual_name)
                    return
                if idx < act_posonly_len and idx >= len(spec.get("posonlyargs", [])):
                    if "posonlyargs" in spec:
                        msg = (
                            f"{mod_label}:{qual_name} parameter {exp_p!r} became positional-only, "
                            f"breaking keyword call compatibility."
                        )
                        signature_mismatches.append(f"{mod_label}:{qual_name}")
                        add_error("SIGNATURE_PARAM_MISMATCH", msg, module=mod_label, symbol=qual_name)
                        return

    exp_kwonly = spec.get("kwonlyargs")
    if isinstance(exp_kwonly, list):
        all_kw_capable = set(act_params[len(actual.get("posonlyargs", [])) :]) | act_kwonly
        for kw_name in exp_kwonly:
            if isinstance(kw_name, str) and kw_name not in all_kw_capable and not act_has_kwarg:
                msg = (
                    f"{mod_label}:{qual_name} missing required keyword parameter {kw_name!r}."
                )
                signature_mismatches.append(f"{mod_label}:{qual_name}")
                add_error("SIGNATURE_PARAM_MISMATCH", msg, module=mod_label, symbol=qual_name)
                return

    exp_req_kw = spec.get("required_kwonlyargs")
    if isinstance(exp_req_kw, list):
        allowed_req_kw = {k for k in exp_req_kw if isinstance(k, str)}
        extra_req_kw = sorted(act_req_kwonly - allowed_req_kw)
        if extra_req_kw:
            msg = (
                f"{mod_label}:{qual_name} added required keyword-only parameter(s) without default: "
                f"{extra_req_kw!r}."
            )
            signature_mismatches.append(f"{mod_label}:{qual_name}")
            add_error("SIGNATURE_PARAM_MISMATCH", msg, module=mod_label, symbol=qual_name)
            return
    elif isinstance(exp_kwonly, list):
        extra_unlisted_req = sorted(act_req_kwonly - {k for k in exp_kwonly if isinstance(k, str)})
        if extra_unlisted_req:
            msg = (
                f"{mod_label}:{qual_name} introduced unlisted required keyword-only parameter(s): "
                f"{extra_unlisted_req!r}."
            )
            signature_mismatches.append(f"{mod_label}:{qual_name}")
            add_error("SIGNATURE_PARAM_MISMATCH", msg, module=mod_label, symbol=qual_name)
            return


def _normalize_module_spec(raw_mod_spec: Any) -> dict[str, Any]:
    if isinstance(raw_mod_spec, list):
        return {
            "exports": [x for x in raw_mod_spec if isinstance(x, str)],
            "functions": {},
            "classes": {},
            "symbols": {},
        }
    if not isinstance(raw_mod_spec, dict):
        return {"exports": [], "functions": {}, "classes": {}, "symbols": {}}

    known_section_keys = {"exports", "functions", "classes", "symbols", "interfaces", "types", "enums", "variables", "constants"}
    if not any(k in raw_mod_spec for k in known_section_keys):
        functions: dict[str, Any] = {}
        classes: dict[str, Any] = {}
        symbols: dict[str, Any] = {}
        for sname, sspec in raw_mod_spec.items():
            if isinstance(sspec, dict):
                skind = str(sspec.get("kind", "")).lower()
                if skind in ("function", "async_function") or "params" in sspec or "min_args" in sspec:
                    functions[sname] = sspec
                elif skind == "class" or "methods" in sspec:
                    classes[sname] = sspec
                else:
                    symbols[sname] = sspec
            elif isinstance(sspec, str):
                symbols[sname] = {"kind": sspec}
        return {
            "exports": list(raw_mod_spec.keys()),
            "functions": functions,
            "classes": classes,
            "symbols": symbols,
        }

    exports_list = list(raw_mod_spec.get("exports", [])) if isinstance(raw_mod_spec.get("exports"), list) else []
    raw_funcs = raw_mod_spec.get("functions", {})
    functions_map: dict[str, Any] = {}
    if isinstance(raw_funcs, list):
        for fn_name in raw_funcs:
            if isinstance(fn_name, str):
                functions_map[fn_name] = {"kind": "function"}
    elif isinstance(raw_funcs, dict):
        for fn_name, fn_val in raw_funcs.items():
            if isinstance(fn_val, dict):
                functions_map[fn_name] = fn_val
            elif is_strict_int(fn_val):
                functions_map[fn_name] = {"min_args": fn_val, "max_args": fn_val}
            elif isinstance(fn_val, list):
                functions_map[fn_name] = {"params": fn_val}
            else:
                functions_map[fn_name] = {}

    raw_classes = raw_mod_spec.get("classes", {})
    classes_map: dict[str, Any] = {}
    if isinstance(raw_classes, list):
        for cls_name in raw_classes:
            if isinstance(cls_name, str):
                classes_map[cls_name] = {"methods": {}}
    elif isinstance(raw_classes, dict):
        for cls_name, cls_val in raw_classes.items():
            if isinstance(cls_val, dict):
                classes_map[cls_name] = cls_val
            elif isinstance(cls_val, list):
                classes_map[cls_name] = {"methods": {m: {} for m in cls_val if isinstance(m, str)}}
            else:
                classes_map[cls_name] = {"methods": {}}

    symbols_map: dict[str, Any] = {}
    if isinstance(raw_mod_spec.get("symbols"), dict):
        for sname, sval in raw_mod_spec["symbols"].items():
            if isinstance(sval, dict):
                skind = str(sval.get("kind", "")).lower()
                if skind in ("function", "async_function") and sname not in functions_map:
                    functions_map[sname] = sval
                elif skind == "class" and sname not in classes_map:
                    classes_map[sname] = sval
                else:
                    symbols_map[sname] = sval
            elif isinstance(sval, str):
                symbols_map[sname] = {"kind": sval}

    for sec_key, sec_kind in (
        ("interfaces", "interface"),
        ("types", "type"),
        ("enums", "enum"),
        ("variables", "variable"),
        ("constants", "constant"),
    ):
        sec_val = raw_mod_spec.get(sec_key)
        if isinstance(sec_val, list):
            for item_name in sec_val:
                if isinstance(item_name, str):
                    symbols_map[item_name] = {"kind": sec_kind}
        elif isinstance(sec_val, dict):
            for item_name, item_spec in sec_val.items():
                if isinstance(item_spec, dict):
                    symbols_map[item_name] = {"kind": sec_kind, **item_spec}
                else:
                    symbols_map[item_name] = {"kind": sec_kind}

    return {
        "exports": exports_list,
        "functions": functions_map,
        "classes": classes_map,
        "symbols": symbols_map,
    }


def validate_symbol_contract(
    target: Path | str,
    contract: dict[str, Any] | Path | str | None = None,
    *,
    baseline: Path | str | None = None,
    strict_signatures: bool = True,
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    diagnostics: list[dict[str, Any]] = []
    missing_symbols: list[str] = []
    signature_mismatches: list[str] = []
    checked_modules = 0
    checked_symbols = 0

    def add_error(code: str, message: str, **meta: Any) -> None:
        errors.append(f"[{code}] {message}")
        diagnostics.append({"severity": "error", "code": code, "message": message, **meta})

    def add_warning(code: str, message: str, **meta: Any) -> None:
        warnings.append(f"[{code}] {message}")
        diagnostics.append({"severity": "warning", "code": code, "message": message, **meta})

    target_path = Path(target) if not isinstance(target, Path) else target
    if not target_path.exists():
        add_error("MISSING_CONTRACT_MODULE", f"Target path does not exist: {target_path}")
        return {
            "ok": False,
            "valid": False,
            "subcommand": "symbol-contract",
            "checked_modules": 0,
            "checked_symbols": 0,
            "missing_symbols": missing_symbols,
            "signature_mismatches": signature_mismatches,
            "errors": errors,
            "warnings": warnings,
            "diagnostics": diagnostics,
        }

    merged_modules_spec: dict[str, dict[str, Any]] = {}
    flat_spec: dict[str, Any] | None = None

    if baseline is not None:
        b_path = Path(baseline) if not isinstance(baseline, Path) else baseline
        base_contract, base_errs = _build_contract_from_baseline(b_path)
        for b_err in base_errs:
            m_code = re.match(r"^\[([A-Z0-9_]+)\]\s*(.*)$", b_err)
            if m_code:
                add_error(m_code.group(1), m_code.group(2))
            else:
                add_error("INVALID_BASELINE", b_err)
        if base_contract and isinstance(base_contract.get("modules"), dict):
            for m_key, m_val in base_contract["modules"].items():
                merged_modules_spec[normalize_repo_path(m_key)] = _normalize_module_spec(m_val)

    contract_obj: Any = None
    if isinstance(contract, (str, Path)):
        c_data, load_err = _load_json_file(str(contract), "symbol-contract")
        if load_err is not None:
            for l_err in load_err.get("errors", []):
                m_code = re.match(r"^\[([A-Z0-9_]+)\]\s*(.*)$", l_err)
                if m_code:
                    add_error(m_code.group(1), l_err.split("]", 1)[1].strip())
                else:
                    add_error("INVALID_CONTRACT", l_err)
            return {
                "ok": False,
                "valid": False,
                "subcommand": "symbol-contract",
                "checked_modules": 0,
                "checked_symbols": 0,
                "missing_symbols": missing_symbols,
                "signature_mismatches": signature_mismatches,
                "errors": errors,
                "warnings": warnings,
                "diagnostics": diagnostics,
            }
        contract_obj = c_data
    elif contract is not None:
        contract_obj = contract

    if contract_obj is not None:
        if not isinstance(contract_obj, dict):
            add_error("EMPTY_SYMBOL_CONTRACT", "Contract specification must be a JSON object.")
        elif isinstance(contract_obj.get("modules"), dict):
            for m_key, m_val in contract_obj["modules"].items():
                norm_k = normalize_repo_path(str(m_key))
                norm_spec = _normalize_module_spec(m_val)
                if norm_k in merged_modules_spec:
                    existing = merged_modules_spec[norm_k]
                    existing["exports"] = sorted(set(existing["exports"]) | set(norm_spec["exports"]))
                    existing["functions"].update(norm_spec["functions"])
                    existing["classes"].update(norm_spec["classes"])
                    existing["symbols"].update(norm_spec["symbols"])
                else:
                    merged_modules_spec[norm_k] = norm_spec
        else:
            flat_spec = _normalize_module_spec(contract_obj)

    has_any_expectation = False
    for m_spec in merged_modules_spec.values():
        if m_spec["exports"] or m_spec["functions"] or m_spec["classes"] or m_spec["symbols"]:
            has_any_expectation = True
            break
    if flat_spec is not None and (
        flat_spec["exports"] or flat_spec["functions"] or flat_spec["classes"] or flat_spec["symbols"]
    ):
        has_any_expectation = True

    if not has_any_expectation and not errors:
        add_error(
            "EMPTY_SYMBOL_CONTRACT",
            "Symbol contract specifies zero modules or expected symbols.",
        )
        return {
            "ok": False,
            "valid": False,
            "subcommand": "symbol-contract",
            "checked_modules": 0,
            "checked_symbols": 0,
            "missing_symbols": missing_symbols,
            "signature_mismatches": signature_mismatches,
            "errors": errors,
            "warnings": warnings,
            "diagnostics": diagnostics,
        }

    target_root, target_files = _collect_symbol_files(target_path)
    parsed_cache: dict[Path, dict[str, Any]] = {}
    audited_files: set[Path] = set()

    def _get_parsed(fpath: Path, label: str) -> dict[str, Any]:
        if fpath not in parsed_cache:
            ext_res = extract_module_symbols(fpath)
            parsed_cache[fpath] = ext_res
        ext_res = parsed_cache[fpath]
        if fpath not in audited_files:
            audited_files.add(fpath)
            if not ext_res["ok"]:
                add_error(
                    "SYNTAX_ERROR",
                    f"Failed to parse {label}: {ext_res['syntax_error']}",
                    module=label,
                )
            for undef_sym in ext_res.get("undefined_all", []):
                add_error(
                    "UNDEFINED_ALL_EXPORT",
                    f"Module {label} __all__ lists undefined symbol {undef_sym!r}.",
                    module=label,
                    symbol=undef_sym,
                )
        return ext_res

    def _resolve_target_module(mod_key: str) -> Path | None:
        norm_k = normalize_repo_path(mod_key)
        if target_path.is_file():
            if norm_k == target_path.name or norm_k.endswith(f"/{target_path.name}") or len(merged_modules_spec) == 1:
                return target_path.resolve()
        if norm_k in target_files:
            return target_files[norm_k]
        direct = (target_root / norm_k).resolve()
        if direct.is_file():
            return direct
        suffix_hits = [
            p for rel, p in target_files.items() if rel == norm_k or rel.endswith(f"/{norm_k}")
        ]
        if len(suffix_hits) == 1:
            return suffix_hits[0]
        return None

    def _verify_spec_against_symbols(
        mod_label: str, mod_spec: dict[str, Any], actual_symbols: dict[str, dict[str, Any]]
    ) -> None:
        nonlocal checked_symbols
        all_expected_names: list[str] = []
        for sname in (
            list(mod_spec["exports"])
            + list(mod_spec["functions"].keys())
            + list(mod_spec["classes"].keys())
            + list(mod_spec["symbols"].keys())
        ):
            if sname not in all_expected_names:
                all_expected_names.append(sname)

        for sym_name in all_expected_names:
            checked_symbols += 1
            if sym_name not in actual_symbols:
                qual = f"{mod_label}:{sym_name}"
                missing_symbols.append(qual)
                add_error(
                    "MISSING_EXPORT_SYMBOL",
                    f"Module {mod_label!r} is missing required exported symbol {sym_name!r}.",
                    module=mod_label,
                    symbol=sym_name,
                )
                continue

            act_info = actual_symbols[sym_name]
            if sym_name in mod_spec["functions"]:
                fn_spec = dict(mod_spec["functions"][sym_name])
                act_kind = act_info.get("kind", "variable")
                if act_kind not in ("function", "async_function") and not act_info.get("flexible_kind"):
                    qual = f"{mod_label}:{sym_name}"
                    signature_mismatches.append(qual)
                    add_error(
                        "SYMBOL_KIND_MISMATCH",
                        f"{mod_label}:{sym_name} expected callable function, got {act_kind!r}.",
                        module=mod_label,
                        symbol=sym_name,
                    )
                else:
                    _verify_callable_signature(
                        mod_label,
                        sym_name,
                        fn_spec,
                        act_info,
                        strict_signatures=strict_signatures,
                        add_error=add_error,
                        signature_mismatches=signature_mismatches,
                    )
            elif sym_name in mod_spec["classes"]:
                cls_spec = mod_spec["classes"][sym_name]
                act_kind = act_info.get("kind", "variable")
                if act_kind != "class" and not act_info.get("flexible_kind"):
                    qual = f"{mod_label}:{sym_name}"
                    signature_mismatches.append(qual)
                    add_error(
                        "SYMBOL_KIND_MISMATCH",
                        f"{mod_label}:{sym_name} expected class, got {act_kind!r}.",
                        module=mod_label,
                        symbol=sym_name,
                    )
                    continue
                raw_methods = cls_spec.get("methods", {}) if isinstance(cls_spec, dict) else {}
                methods_map: dict[str, dict[str, Any]] = {}
                if isinstance(raw_methods, list):
                    for m_name in raw_methods:
                        if isinstance(m_name, str):
                            methods_map[m_name] = {}
                elif isinstance(raw_methods, dict):
                    for m_name, m_val in raw_methods.items():
                        if isinstance(m_val, dict):
                            methods_map[m_name] = m_val
                        elif is_strict_int(m_val):
                            methods_map[m_name] = {"min_args": m_val, "max_args": m_val}
                        elif isinstance(m_val, list):
                            methods_map[m_name] = {"params": m_val}
                        else:
                            methods_map[m_name] = {}
                act_methods = act_info.get("methods", {})
                for m_name, m_spec in methods_map.items():
                    checked_symbols += 1
                    if m_name not in act_methods:
                        if m_name == "__init__" and (
                            m_spec.get("min_args", 0) == 0
                            and not [p for p in m_spec.get("params", []) if p]
                            and not m_spec.get("required_kwonlyargs")
                        ):
                            continue
                        qual_m = f"{mod_label}:{sym_name}.{m_name}"
                        missing_symbols.append(qual_m)
                        add_error(
                            "MISSING_CLASS_METHOD",
                            f"Class {mod_label}:{sym_name} is missing required method {m_name!r}.",
                            module=mod_label,
                            symbol=f"{sym_name}.{m_name}",
                        )
                        continue
                    _verify_callable_signature(
                        mod_label,
                        f"{sym_name}.{m_name}",
                        m_spec,
                        act_methods[m_name],
                        strict_signatures=strict_signatures,
                        add_error=add_error,
                        signature_mismatches=signature_mismatches,
                    )
            elif sym_name in mod_spec["symbols"]:
                sym_spec = mod_spec["symbols"][sym_name]
                exp_kind = sym_spec.get("kind")
                if isinstance(exp_kind, str) and not _kinds_compatible(
                    exp_kind, act_info, strict_signatures=strict_signatures
                ):
                    qual = f"{mod_label}:{sym_name}"
                    signature_mismatches.append(qual)
                    add_error(
                        "SYMBOL_KIND_MISMATCH",
                        f"{mod_label}:{sym_name} expected kind {exp_kind!r}, got {act_info.get('kind')!r}.",
                        module=mod_label,
                        symbol=sym_name,
                    )

    for mod_key, mod_spec in sorted(merged_modules_spec.items()):
        resolved_mod = _resolve_target_module(mod_key)
        if resolved_mod is None or not resolved_mod.is_file():
            add_error(
                "MISSING_CONTRACT_MODULE",
                f"Required contract module {mod_key!r} does not exist under {target_path}.",
                module=mod_key,
            )
            continue
        checked_modules += 1
        ext_res = _get_parsed(resolved_mod, mod_key)
        if not ext_res["ok"]:
            continue
        _verify_spec_against_symbols(mod_key, mod_spec, ext_res["symbols"])

    if flat_spec is not None:
        if target_path.is_file():
            checked_modules += 1
            label = target_path.name
            ext_res = _get_parsed(target_path.resolve(), label)
            if ext_res["ok"]:
                _verify_spec_against_symbols(label, flat_spec, ext_res["symbols"])
        else:
            if not target_files:
                add_error(
                    "MISSING_CONTRACT_MODULE",
                    f"No supported source files found under target directory {target_path}.",
                )
            else:
                aggregate_symbols: dict[str, dict[str, Any]] = {}
                for rel_p, fpath in sorted(target_files.items()):
                    checked_modules += 1
                    ext_res = _get_parsed(fpath, rel_p)
                    if ext_res["ok"]:
                        for sname, sinfo in ext_res["symbols"].items():
                            aggregate_symbols.setdefault(sname, sinfo)
                _verify_spec_against_symbols(target_path.name or "workspace", flat_spec, aggregate_symbols)

    ok = len(errors) == 0
    return {
        "ok": ok,
        "valid": ok,
        "subcommand": "symbol-contract",
        "checked_modules": checked_modules,
        "checked_symbols": checked_symbols,
        "missing_symbols": missing_symbols,
        "signature_mismatches": signature_mismatches,
        "errors": errors,
        "warnings": warnings,
        "diagnostics": diagnostics,
    }


def _load_json_file(path_str: str, subcommand: str) -> tuple[Any, dict[str, Any] | None]:
    fpath = Path(path_str)
    if not fpath.is_file():
        err = f"[FILE_NOT_FOUND] Input file does not exist: {path_str}"
        return None, {
            "ok": False,
            "valid": False,
            "subcommand": subcommand,
            "errors": [err],
            "warnings": [],
        }
    try:
        text = fpath.read_text(encoding="utf-8")
        return json.loads(text), None
    except (OSError, json.JSONDecodeError) as exc:
        err = f"[INVALID_JSON] Failed to parse {path_str}: {exc}"
        return None, {
            "ok": False,
            "valid": False,
            "subcommand": subcommand,
            "errors": [err],
            "warnings": [],
        }


def _emit_result(result: dict[str, Any], *, as_json: bool) -> int:
    if as_json or result.get("subcommand") == "worktree-plan":
        print(json.dumps(result, indent=2))
    else:
        status_str = "PASS" if result.get("ok") else "FAIL"
        print(f"[{result.get('subcommand', 'validate')}] {status_str}")
        for warn in result.get("warnings", []):
            print(f"  WARN: {warn}")
        for err in result.get("errors", []):
            print(f"  ERROR: {err}")
    return 0 if result.get("ok") else 1


def _compute_repo_ast_coupling(
    repo_root: Path,
    writer_writes: list[set[str]],
    all_touched_files: set[str],
    *,
    isolated_candidates: bool = False,
) -> dict[str, Any]:
    code_files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(repo_root):
        dirnames[:] = [d for d in sorted(dirnames) if d not in IGNORED_WALK_DIRS]
        for fname in sorted(filenames):
            fp = (Path(dirpath) / fname).resolve()
            if fp.suffix.lower() not in (PY_EXTS | TS_JS_EXTS):
                continue
            rel_posix = fp.relative_to(repo_root).as_posix()
            if _is_non_production_file(rel_posix):
                continue
            code_files.append(fp)

    code_set = set(code_files)
    py_set = {p for p in code_files if p.suffix.lower() in PY_EXTS}
    py_mod_index: dict[str, set[Path]] = {}
    src_dir = (repo_root / "src").resolve() if (repo_root / "src").is_dir() else repo_root

    def _reg_basis(fp: Path, basis: Path) -> None:
        try:
            rel = fp.relative_to(basis)
        except ValueError:
            return
        parts = list(rel.parts)
        if not parts:
            return
        mod_parts = parts[:-1] if parts[-1] == "__init__.py" else parts[:-1] + [parts[-1][:-3]]
        if mod_parts:
            py_mod_index.setdefault(".".join(mod_parts), set()).add(fp)

    for pf in py_set:
        _reg_basis(pf, repo_root)
        if src_dir != repo_root:
            _reg_basis(pf, src_dir)

    rel_by_path: dict[Path, str] = {p: p.relative_to(repo_root).as_posix().lower() for p in code_files}
    path_by_rel: dict[str, Path] = {rel: p for p, rel in rel_by_path.items()}

    ast_adj: dict[Path, set[Path]] = {}
    for fp in code_files:
        try:
            src = fp.read_text(encoding="utf-8", errors="replace")
        except OSError:
            ast_adj[fp] = set()
            continue
        if fp.suffix.lower() in PY_EXTS:
            refs = _extract_py_references(fp, src, py_mod_index, py_set)
        else:
            refs = set()
            for spec in _extract_ts_specifiers(src):
                refs.update(_resolve_ts_specifier(spec, fp, repo_root, src_dir, code_set))
        ast_adj[fp] = {t for t in refs if t != fp and t in code_set}

    resolved_touched = {path_by_rel[tf] for tf in all_touched_files if tf in path_by_rel}
    slice_nodes = sorted(resolved_touched) if len(resolved_touched) >= 2 else sorted(code_files)
    slice_set = set(slice_nodes)

    # Undirected graph & Tarjan bridge count over slice_nodes
    undir: dict[Path, set[Path]] = {u: set() for u in slice_nodes}
    undir_edge_count = 0
    for u in slice_nodes:
        for v in ast_adj.get(u, ()):
            if v in slice_set and v not in undir[u]:
                undir[u].add(v)
                undir[v].add(u)
                undir_edge_count += 1

    timer = 0
    tin: dict[Path, int] = {}
    low: dict[Path, int] = {}
    bridge_count = 0
    comp_count = 0

    def _dfs_bridge(u: Path, parent: Path | None) -> None:
        nonlocal timer, bridge_count
        tin[u] = timer
        low[u] = timer
        timer += 1
        for v in sorted(undir[u]):
            if v == parent:
                continue
            if v in tin:
                low[u] = min(low[u], tin[v])
            else:
                _dfs_bridge(v, u)
                low[u] = min(low[u], low[v])
                if low[v] > tin[u]:
                    bridge_count += 1

    for u in slice_nodes:
        if u not in tin:
            comp_count += 1
            _dfs_bridge(u, None)

    cross_ast_edges = 0
    ast_hub_counts: dict[str, int] = {}
    if len(writer_writes) >= 2 and not isolated_candidates:
        writer_paths = [
            {path_by_rel[wf] for wf in wset if wf in path_by_rel}
            for wset in writer_writes
        ]
        for idx_a, wa in enumerate(writer_paths):
            imported_by_a: set[Path] = set()
            for ua in wa:
                imported_by_a.update(ast_adj.get(ua, ()))
            for imp_target in imported_by_a:
                rel_imp = rel_by_path.get(imp_target)
                if rel_imp and imp_target not in wa:
                    ast_hub_counts[rel_imp] = ast_hub_counts.get(rel_imp, 0) + 1
            for idx_b, wb in enumerate(writer_paths):
                if idx_a != idx_b:
                    cross_ast_edges += len(imported_by_a & wb)

    ast_shared_hubs = sorted(p for p, cnt in ast_hub_counts.items() if cnt >= 2)
    n_slice = len(slice_nodes)
    slice_density = (
        (2.0 * undir_edge_count) / (n_slice * (n_slice - 1))
        if n_slice >= 2
        else 0.0
    )
    if len(writer_writes) >= 2 and not isolated_candidates:
        n_w = len(writer_writes)
        possible_pairs = max(n_w * (n_w - 1), 1)
        hub_bonus = 0.25 * min(len(ast_shared_hubs), 3) if (n_slice <= 10 and len(ast_shared_hubs) >= 2) or (cross_ast_edges > 0 and len(ast_shared_hubs) >= 1) else 0.0
        chain_bonus = 0.20 if (cross_ast_edges >= max(n_w - 1, 2) and n_slice <= 10) else 0.0
        rho_ast = min(1.0, round((cross_ast_edges / possible_pairs) + hub_bonus + chain_bonus, 4))
        if slice_density >= 0.5 and n_slice <= 10:
            rho_ast = max(rho_ast, round(min(1.0, slice_density), 4))
    else:
        rho_ast = round(min(1.0, slice_density), 4)

    return {
        "files_scanned": len(code_files),
        "slice_file_count": n_slice,
        "undirected_import_edges": undir_edge_count,
        "bridge_edges": bridge_count,
        "connected_components": comp_count,
        "cross_writer_ast_edges": cross_ast_edges,
        "ast_shared_hubs": ast_shared_hubs,
        "rho_ast": rho_ast,
    }


def analyze_route_plan(
    data: Any,
    *,
    force_cook_mode: bool = False,
    cook_mode: bool = False,
    strict: bool = False,
    strict_k_cap: bool = False,
    repo_dir: Path | str | None = None,
    subcommand_label: str = "route-plan",
    free_disk_gb: float | None = None,
    min_disk_gb: float = 12.0,
    speed_sensitive: bool = False,
    latency_critical: bool = False,
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    diagnostics: list[dict[str, Any]] = []

    def add_issue(severity: str, code: str, message: str, **meta: Any) -> None:
        formatted = f"[{code}] {message}"
        if severity == "error":
            errors.append(formatted)
        else:
            warnings.append(formatted)
        diagnostics.append({"severity": severity, "code": code, "message": message, **meta})

    if not isinstance(data, (dict, list)):
        add_issue(
            "error",
            "INVALID_ROUTE_PLAN_ROOT",
            "Route plan input must be a JSON object or list of task/delegation objects.",
        )
        return {
            "ok": False,
            "valid": False,
            "subcommand": subcommand_label,
            "recommended_lane": "lane_1_read_many_write_one",
            "errors": errors,
            "warnings": warnings,
            "diagnostics": diagnostics,
        }

    spec: dict[str, Any] = data if isinstance(data, dict) else {"tasks": data}
    effective_cook = bool(
        force_cook_mode
        or cook_mode
        or _is_truthy_mode(spec.get("cook_mode", False))
        or spec.get("cook_mode_inherit") is True
        or spec.get("inherit_cook_mode") is True
    )
    fail_on_misroute = bool(
        strict
        or effective_cook
        or spec.get("fail_on_misroute") is True
        or spec.get("strict") is True
    )

    raw_items: list[dict[str, Any]] = []
    for key in ("tasks", "payloads", "delegations"):
        if isinstance(spec.get(key), list):
            raw_items = [x for x in spec[key] if isinstance(x, dict)]
            break

    explicit_files: set[str] = set()
    if isinstance(spec.get("files"), list):
        for f in spec["files"]:
            if isinstance(f, str) and f.strip() and not has_wildcard_glob(f):
                explicit_files.add((normalize_repo_path(f) or f.strip()).lower())
    elif isinstance(spec.get("files"), dict):
        for wf in ("create", "modify"):
            for f in spec["files"].get(wf, []) or []:
                if isinstance(f, str) and f.strip() and not has_wildcard_glob(f):
                    explicit_files.add((normalize_repo_path(f) or f.strip()).lower())

    writer_writes: list[set[str]] = []
    task_reads: list[set[str]] = []
    read_only_scout_count = 0
    writer_task_count = 0
    active_proposer_count = 0
    all_touched_files: set[str] = set(explicit_files)

    topology = str(spec.get("topology", "") or "").strip().lower()
    isolated_candidates = bool(spec.get("isolated_candidates") is True)
    immutable_harness_list: list[str] = [
        x
        for x in (spec.get("immutable_harness_files") or [])
        if isinstance(x, str) and x.strip()
    ]
    if isinstance(spec.get("levels"), dict):
        for lvl_obj in spec["levels"].values():
            if isinstance(lvl_obj, dict):
                if lvl_obj.get("isolated_candidates") is True:
                    isolated_candidates = True
                for hx in lvl_obj.get("immutable_harness_files") or []:
                    if isinstance(hx, str) and hx.strip():
                        immutable_harness_list.append(hx)

    for item in raw_items:
        if _is_l5_verification_task(item):
            continue
        phase_str = str(item.get("phase", "") or "").strip()
        if FOUNDATION_STAGE_RE.match(phase_str):
            continue
        role_str = str(item.get("role", item.get("Role", "")) or "").strip().lower()
        w_set: set[str] = set()
        r_set: set[str] = set()
        f_obj = item.get("files")
        if isinstance(f_obj, dict):
            for wf in ("create", "modify"):
                for p in f_obj.get(wf, []) or []:
                    if isinstance(p, str) and p.strip() and not has_wildcard_glob(p):
                        np = (normalize_repo_path(p) or p.strip()).lower()
                        w_set.add(np)
                        all_touched_files.add(np)
            for p in f_obj.get("read", []) or []:
                if isinstance(p, str) and p.strip() and not has_wildcard_glob(p):
                    np = (normalize_repo_path(p) or p.strip()).lower()
                    r_set.add(np)
        elif isinstance(f_obj, list):
            for p in f_obj:
                if isinstance(p, str) and p.strip() and not has_wildcard_glob(p):
                    np = (normalize_repo_path(p) or p.strip()).lower()
                    w_set.add(np)
                    all_touched_files.add(np)
        for alt_key in ("write_files", "owned_files", "owned_writes", "files_owned", "writes"):
            if isinstance(item.get(alt_key), list):
                for p in item[alt_key]:
                    if isinstance(p, str) and p.strip() and not has_wildcard_glob(p):
                        np = (normalize_repo_path(p) or p.strip()).lower()
                        w_set.add(np)
                        all_touched_files.add(np)

        if len(w_set) == 0 and (
            role_str == "research"
            or str(item.get("TypeName", "")).strip() == "research"
        ):
            read_only_scout_count += 1
            continue
        if len(w_set) > 0 or role_str in {"implementation", "design", "general"}:
            writer_task_count += 1
            writer_writes.append(w_set)
            task_reads.append(r_set)
            active_proposer_count += 1

    touched_file_count = len(all_touched_files)
    if is_strict_int(spec.get("touched_file_count")) and spec["touched_file_count"] >= 0:
        touched_file_count = max(touched_file_count, spec["touched_file_count"])
    if is_strict_int(spec.get("writer_task_count")) and spec["writer_task_count"] >= 0:
        writer_task_count = max(writer_task_count, spec["writer_task_count"])
    if is_strict_int(spec.get("read_only_scout_count")) and spec["read_only_scout_count"] >= 0:
        read_only_scout_count = max(read_only_scout_count, spec["read_only_scout_count"])

    shared_contracts = [
        x for x in (spec.get("shared_contracts") or []) if isinstance(x, str) and x.strip()
    ]
    shared_fixtures = [
        x for x in (spec.get("shared_fixtures") or []) if isinstance(x, str) and x.strip()
    ]
    shared_metrics = [
        x for x in (spec.get("shared_metrics") or []) if isinstance(x, str) and x.strip()
    ]
    coupled_edges = (
        spec.get("coupled_edges") if isinstance(spec.get("coupled_edges"), list) else []
    )

    cross_task_rw_edges = len(coupled_edges)
    read_counts: dict[str, int] = {}
    for idx_a, w_a in enumerate(writer_writes):
        for idx_b, r_b in enumerate(task_reads):
            if idx_a != idx_b:
                cross_task_rw_edges += len(w_a & r_b)
        for idx_b in range(idx_a + 1, len(writer_writes)):
            if not isolated_candidates:
                cross_task_rw_edges += len(w_a & writer_writes[idx_b])
    for r_set in task_reads:
        for rp in r_set:
            read_counts[rp] = read_counts.get(rp, 0) + 1

    shared_hubs = sorted(
        set(shared_contracts)
        | set(shared_fixtures)
        | set(shared_metrics)
        | {p for p, cnt in read_counts.items() if cnt >= 2}
    )

    explicit_rho = spec.get("coupling_ratio", spec.get("rho_x"))
    if isinstance(explicit_rho, (int, float)) and not isinstance(explicit_rho, bool):
        rho_x = max(0.0, min(1.0, float(explicit_rho)))
    else:
        n_w = max(writer_task_count, 1)
        possible_pairs = max(n_w * (n_w - 1), 1)
        has_explicit_shared = (
            len(shared_contracts) + len(shared_fixtures) + len(shared_metrics) > 0
        )
        hub_bonus = (
            0.25 * min(len(shared_hubs), 3)
            if (has_explicit_shared or (touched_file_count <= 10 and len(shared_hubs) >= 2))
            else 0.0
        )
        pipeline_bonus = (
            0.5
            if (spec.get("coupled_pipeline") is True or spec.get("tightly_coupled") is True)
            else 0.0
        )
        shatter_bonus = (
            0.45
            if (
                touched_file_count > 0
                and writer_task_count > touched_file_count
                and not isolated_candidates
            )
            else 0.0
        )
        rho_json = min(
            1.0,
            round(
                (cross_task_rw_edges / possible_pairs)
                + hub_bonus
                + pipeline_bonus
                + shatter_bonus,
                4,
            ),
        )
        rho_x = rho_json
    if isinstance(explicit_rho, (int, float)) and not isinstance(explicit_rho, bool):
        rho_json = rho_x

    eff_repo_dir: Path | None = None
    if repo_dir is not None:
        eff_repo_dir = Path(repo_dir)
    elif isinstance(spec.get("repo_dir"), str) and spec["repo_dir"].strip():
        eff_repo_dir = Path(spec["repo_dir"])

    ast_coupling_report: dict[str, Any] | None = None
    rho_ast: float | None = None
    if eff_repo_dir is not None:
        if not eff_repo_dir.is_dir():
            add_issue(
                "error",
                "INVALID_REPO_DIR",
                f"Repository directory does not exist: {eff_repo_dir}",
            )
        else:
            ast_coupling_report = _compute_repo_ast_coupling(
                eff_repo_dir.resolve(),
                writer_writes,
                all_touched_files,
                isolated_candidates=isolated_candidates or topology == "tournament",
            )
            rho_ast = ast_coupling_report["rho_ast"]
            if ast_coupling_report["files_scanned"] > 0 and touched_file_count == 0:
                touched_file_count = ast_coupling_report["slice_file_count"]
            shared_hubs = sorted(set(shared_hubs) | set(ast_coupling_report["ast_shared_hubs"]))
            if not (isinstance(explicit_rho, (int, float)) and not isinstance(explicit_rho, bool)):
                rho_x = max(rho_json, rho_ast)
            if (
                not isolated_candidates
                and topology != "tournament"
                and writer_task_count >= 2
                and rho_json < 0.35
                and rho_ast >= 0.35
            ):
                sev = "error" if (fail_on_misroute or writer_task_count >= 3) else "warning"
                add_issue(
                    sev,
                    "UNDECLARED_AST_COUPLING",
                    f"Spec declares rho_json={rho_json:.2f} across {writer_task_count} writers, "
                    f"but repository AST import scan measured rho_ast={rho_ast:.2f} "
                    f"(cross_writer_ast_edges={ast_coupling_report['cross_writer_ast_edges']}, "
                    f"bridge_edges={ast_coupling_report['bridge_edges']}).",
                    rho_json=rho_json,
                    rho_ast=rho_ast,
                    writer_task_count=writer_task_count,
                )

    is_non_critical = bool(
        str(spec.get("task_criticality", "") or "").strip().lower() == "non_critical"
        or spec.get("non_critical") is True
        or spec.get("inline_fast_path") is True
    )
    coupled_pipeline = bool(
        spec.get("coupled_pipeline") is True
        or spec.get("tightly_coupled") is True
        or rho_x >= 0.35
        or (
            len(shared_contracts) + len(shared_fixtures) + len(shared_metrics) > 0
            and touched_file_count <= 10
        )
    )
    bridge_separable = bool(
        spec.get("bridge_separable") is True
        or (
            not coupled_pipeline
            and rho_x < 0.35
            and touched_file_count >= 3
            and (ast_coupling_report is None or ast_coupling_report["bridge_edges"] >= 1 or ast_coupling_report["connected_components"] >= 2)
        )
    )

    explicit_k = spec.get(
        "candidate_width_k", spec.get("k", spec.get("parallel_candidates"))
    )
    if is_strict_int(explicit_k) and explicit_k >= 1:
        candidate_width_k = explicit_k
    elif topology in {"tournament", "synthesis_studio"} or isolated_candidates:
        candidate_width_k = max(active_proposer_count, 3)
    else:
        candidate_width_k = writer_task_count or 1

    has_immutable_harness = len(immutable_harness_list) > 0
    is_coupled_micro_tournament = (
        topology == "tournament"
        and 1 <= touched_file_count <= 3
        and has_immutable_harness
    )

    if is_non_critical and touched_file_count <= 1 and writer_task_count <= 1:
        recommended_lane = "lane_0_inline"
        recommended_fanout: dict[str, Any] = {
            "subagents": 0,
            "cook_mode_active": True,
            "adaptive_fanout_reason": "non_critical_inline",
        }
    elif is_coupled_micro_tournament or (
        not coupled_pipeline
        and (
            (touched_file_count >= 3 and rho_x < 0.35 and bridge_separable)
            or topology in {"tournament", "synthesis_studio"}
            or spec.get("uncertain_bottleneck") is True
        )
    ):
        recommended_lane = "lane_2_parallel_swarm"
        recommended_fanout = {
            "parallel_workers": max(3, candidate_width_k),
            "l5_falsifier": 1,
            "test_oracle_filtering": True,
        }
        if topology == "tournament" or is_coupled_micro_tournament:
            recommended_fanout["topology"] = "tournament"
    else:
        recommended_lane = "lane_1_read_many_write_one"
        recommended_fanout = {
            "read_only_scouts": max(3, read_only_scout_count or 3),
            "cohesive_pipeline_writers": 1,
            "l5_falsifier": 1,
            "adaptive_fanout_reason": (
                "read_many_write_one_pipeline"
                if touched_file_count > 1
                else "coupled_single_slice"
            ),
        }

    is_over_shattered = (
        not isolated_candidates
        and topology != "tournament"
        and writer_task_count >= 4
        and (
            coupled_pipeline
            or (touched_file_count > 0 and writer_task_count > touched_file_count)
        )
    )
    if is_over_shattered:
        add_issue(
            "error",
            "OVER_SHATTERED_COUPLED_PIPELINE",
            f"Coupled pipeline (rho_x={rho_x:.2f}, touched_files={touched_file_count}, shared_hubs={len(shared_hubs)}) "
            f"is shattered across {writer_task_count} parallel writers; route to lane_1_read_many_write_one "
            "(3-5 read-only scouts + 1 cohesive pipeline writer) or K=3..5 full-slice isolated candidates.",
            writer_task_count=writer_task_count,
            touched_file_count=touched_file_count,
            coupling_ratio=rho_x,
        )

    exact_oracle = bool(
        spec.get("exact_oracle") is True or spec.get("verified_exact_oracle") is True
    )
    enforce_k_cap = bool(strict_k_cap or spec.get("strict_k_cap") is True)
    if (
        topology in {"tournament", "synthesis_studio"}
        or isolated_candidates
        or is_strict_int(explicit_k)
    ) and candidate_width_k >= 8 and not exact_oracle:
        add_issue(
            "error" if enforce_k_cap else "warning",
            "EXCESSIVE_TOURNAMENT_WIDTH",
            f"Tournament/synthesis candidate width K={candidate_width_k} without exact_oracle=True may trigger selector dilution (peaks at K=3..5; pass --strict-k-cap to fail).",
            candidate_width_k=candidate_width_k,
        )

    is_uncertain_or_multi = bool(
        spec.get("uncertain") is True
        or spec.get("uncertain_bottleneck") is True
        or spec.get("multi_workstream") is True
        or (not coupled_pipeline and touched_file_count >= 3)
    )
    if (
        (effective_cook or fail_on_misroute)
        and not is_non_critical
        and is_uncertain_or_multi
        and writer_task_count <= 1
        and read_only_scout_count == 0
        and candidate_width_k < 3
    ):
        add_issue(
            "error",
            "SUBOPTIMAL_SOLO_ON_UNCERTAIN_TASK",
            "Cook Mode ('better safe than suboptimal') forbids a bare 1-worker shortcut on uncertain or multi-module work without 3-5 read-only scouts or K=3..5 tournament candidates.",
            writer_task_count=writer_task_count,
            read_only_scout_count=read_only_scout_count,
        )

    eff_free_disk_r = free_disk_gb
    eff_min_disk_r = min_disk_gb
    if eff_free_disk_r is None and is_finite_number(spec.get("free_disk_gb")):
        eff_free_disk_r = float(spec["free_disk_gb"])
    if is_finite_number(spec.get("min_disk_gb")):
        eff_min_disk_r = float(spec["min_disk_gb"])

    isolation_mode_r = "worktree" if recommended_lane == "lane_2_parallel_swarm" else "shared"
    if (
        eff_free_disk_r is not None
        and is_finite_number(eff_free_disk_r)
        and is_finite_number(eff_min_disk_r)
        and float(eff_free_disk_r) < float(eff_min_disk_r)
    ):
        disjoint_writers_r = True
        if len(writer_writes) >= 2:
            if any(len(ws) == 0 for ws in writer_writes):
                disjoint_writers_r = False
            else:
                for idx_a in range(len(writer_writes)):
                    for idx_b in range(idx_a + 1, len(writer_writes)):
                        for pa in writer_writes[idx_a]:
                            for pb in writer_writes[idx_b]:
                                if worktree_and_mcp_guard.pathspecs_overlap(pa, pb):
                                    disjoint_writers_r = False
        if disjoint_writers_r:
            isolation_mode_r = "shared_low_disk_fallback"
            recommended_fanout["isolation"] = "shared"
            recommended_fanout["isolation_mode"] = "shared_low_disk_fallback"
            recommended_fanout["worktree_clones"] = 0
            add_issue(
                "warning",
                "LOW_DISK_SHARED_ISOLATION_FALLBACK",
                f"Free disk space ({float(eff_free_disk_r):.2f} GB) is below threshold ({float(eff_min_disk_r):.2f} GB); "
                "falling back to shared workspace isolation with pairwise-disjoint owned_writes.",
                free_disk_gb=round(float(eff_free_disk_r), 3),
                min_disk_gb=round(float(eff_min_disk_r), 3),
            )
        else:
            isolation_mode_r = "shared_low_disk_blocked"
            add_issue(
                "error",
                "SHARED_ISOLATION_BUILDER_COLLISION",
                "Low-disk shared isolation fallback requires non-empty pairwise-disjoint owned_writes across parallel writers.",
            )

    ok = len(errors) == 0
    res_route: dict[str, Any] = {
        "ok": ok,
        "valid": ok,
        "subcommand": subcommand_label,
        "recommended_lane": recommended_lane,
        "recommended_fanout": recommended_fanout,
        "isolation_mode": isolation_mode_r,
        "touched_file_count": touched_file_count,
        "writer_task_count": writer_task_count,
        "read_only_scout_count": read_only_scout_count,
        "cross_task_read_write_edges": cross_task_rw_edges,
        "shared_read_hub_files": shared_hubs,
        "coupling_ratio": rho_x,
        "rho_x": rho_x,
        "rho_json": rho_json,
        "rho_ast": rho_ast,
        "ast_coupling": ast_coupling_report,
        "bridge_separable": bridge_separable,
        "candidate_width_k": candidate_width_k,
        "recommended_models": ({"default_worker_model": "gemini-4-hydrogen", "thought_level": "xhigh", "scout_model": "gemini-4-hydrogen", "forbid_carbon": True, "forbid_auto_argon": True} if (latency_critical or spec.get("latency_critical") is True or spec.get("simple_task") is True or spec.get("very_simple") is True) else ({"default_worker_model": "gemini-4-carbon", "thought_level": "high", "scout_model": "gemini-4-neon", "forbid_carbon": False, "forbid_auto_argon": True} if ((spec.get("complex_task") is True or spec.get("needs_perfection") is True) and not (speed_sensitive or spec.get("speed_sensitive") is True or spec.get("fast") is True)) else {"default_worker_model": "gemini-4-neon", "thought_level": "xhigh", "scout_model": ("gemini-4-hydrogen" if (speed_sensitive or spec.get("speed_sensitive") is True or spec.get("fast") is True) else "gemini-4-neon"), "deep_perfection_model": "gemini-4-carbon", "forbid_carbon": bool(speed_sensitive or spec.get("speed_sensitive") is True or spec.get("fast") is True), "forbid_auto_argon": True})),
        "cook_mode": {"active": effective_cook},
        "errors": errors,
        "warnings": warnings,
        "diagnostics": diagnostics,
    }
    if eff_free_disk_r is not None and is_finite_number(eff_free_disk_r):
        res_route["free_disk_gb"] = round(float(eff_free_disk_r), 3)
        res_route["min_disk_gb"] = round(float(eff_min_disk_r), 3)
    return res_route


audit_coupling_data = analyze_route_plan


_HYG_TEST_DIR_NAMES = frozenset({"test", "tests", "__tests__", "fixtures"})
_HYG_MUTABLE_CALL_NAMES = frozenset(
    {"list", "dict", "set", "defaultdict", "OrderedDict", "Counter", "deque", "bytearray"}
)
_HYG_ABSTRACT_DECORATORS = frozenset(
    {"abstractmethod", "abstractclassmethod", "abstractstaticmethod", "abstractproperty", "overload"}
)
_HYG_ABSTRACT_BASE_NAMES = frozenset({"ABC", "ABCMeta", "Protocol", "Exception", "BaseException"})
_HYG_NOOP_DUNDER_ALLOWLIST = frozenset(
    {"__init__", "__enter__", "__exit__", "__aenter__", "__aexit__", "__del__", "close"}
)
_HYG_BROAD_EXC_NAMES = frozenset({"Exception", "BaseException"})
_HYG_PRAGMA_IGNORE_RE = re.compile(r"#\s*(?:hygiene\s*:\s*ignore|noqa)\b", re.IGNORECASE)
_HYG_UPPER_MARKER_RE = re.compile(
    r"(?<!`)\b(" + "TO" + "DO|FIX" + "ME|X" + r"XX)\b(?!`)"
)
_HYG_COLON_MARKER_RE = re.compile(
    r"(?<!`)\b(" + "to" + "do|fix" + "me|x" + r"xx)\s*[:(\[]",
    re.IGNORECASE,
)


def _hyg_is_test_file(path: Path, root: Path | None = None) -> bool:
    name = path.name.lower()
    if name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py":
        return True
    rel_parts = path.relative_to(root).parts[:-1] if root and path.is_relative_to(root) else ()
    return any(p.lower() in _HYG_TEST_DIR_NAMES for p in rel_parts)


def _hyg_iter_python_files(target: Path, include_tests: bool) -> list[Path]:
    if target.is_file():
        return [target] if target.suffix.lower() == ".py" else []
    found: list[Path] = []
    for root_str, dirs, files in os.walk(target):
        dirs[:] = sorted(
            d
            for d in dirs
            if d not in IGNORED_WALK_DIRS and (include_tests or d.lower() not in _HYG_TEST_DIR_NAMES)
        )
        for fname in sorted(files):
            fpath = Path(root_str) / fname
            if fpath.suffix.lower() != ".py":
                continue
            if not include_tests and _hyg_is_test_file(fpath, root=target):
                continue
            found.append(fpath)
    return found


def _hyg_decorator_name(node: ast.expr) -> str:
    if isinstance(node, ast.Call):
        node = node.func
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _hyg_base_name(node: ast.expr) -> str:
    if isinstance(node, ast.Subscript):
        node = node.value
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _hyg_is_trivial_swallow_body(stmts: list[ast.stmt]) -> bool:
    if not stmts:
        return True
    for stmt in stmts:
        if isinstance(stmt, ast.Pass):
            continue
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant):
            if stmt.value.value is Ellipsis or isinstance(stmt.value.value, str):
                continue
        return False
    return True


def _hyg_body_reraises(stmts: list[ast.stmt]) -> bool:
    for stmt in stmts:
        for child in ast.walk(stmt):
            if isinstance(child, ast.Raise):
                return True
    return False


def _hyg_catches_broad_exception(exc_type: ast.expr | None) -> bool:
    if exc_type is None:
        return True
    if isinstance(exc_type, ast.Name):
        return exc_type.id in _HYG_BROAD_EXC_NAMES
    if isinstance(exc_type, ast.Tuple):
        return any(_hyg_catches_broad_exception(elt) for elt in exc_type.elts)
    return False


def _hyg_extract_type_names(type_expr: ast.expr) -> set[str]:
    if isinstance(type_expr, ast.Name):
        return {type_expr.id}
    if isinstance(type_expr, ast.Tuple):
        out: set[str] = set()
        for elt in type_expr.elts:
            out.update(_hyg_extract_type_names(elt))
        return out
    if isinstance(type_expr, ast.BinOp) and isinstance(type_expr.op, ast.BitOr):
        return _hyg_extract_type_names(type_expr.left) | _hyg_extract_type_names(type_expr.right)
    return set()


def _hyg_is_isinstance_bool_call(node: ast.AST) -> str | None:
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "isinstance"
        and len(node.args) == 2
        and _hyg_extract_type_names(node.args[1]) == {"bool"}
    ):
        return ast.unparse(node.args[0])
    if isinstance(node, ast.Compare) and len(node.ops) == 1 and len(node.comparators) == 1:
        if isinstance(node.ops[0], ast.Is):
            left_s = ast.unparse(node.left)
            right_s = ast.unparse(node.comparators[0])
            if left_s.startswith("type(") and left_s.endswith(")") and right_s == "bool":
                return left_s[5:-1].strip()
    return None


def _hyg_bool_excluded_when_true(expr: ast.expr) -> set[str]:
    if isinstance(expr, ast.UnaryOp) and isinstance(expr.op, ast.Not):
        return _hyg_bool_excluded_when_false(expr.operand)
    if isinstance(expr, ast.BoolOp) and isinstance(expr.op, ast.And):
        out: set[str] = set()
        for v in expr.values:
            out.update(_hyg_bool_excluded_when_true(v))
        return out
    if isinstance(expr, ast.Compare) and len(expr.ops) == 1 and len(expr.comparators) == 1:
        left_s = ast.unparse(expr.left)
        right_s = ast.unparse(expr.comparators[0])
        if left_s.startswith("type(") and left_s.endswith(")"):
            inner = left_s[5:-1].strip()
            if isinstance(expr.ops[0], ast.IsNot) and right_s == "bool":
                return {inner}
            if isinstance(expr.ops[0], ast.Is) and right_s == "int":
                return {inner}
    return set()


def _hyg_bool_excluded_when_false(expr: ast.expr) -> set[str]:
    direct = _hyg_is_isinstance_bool_call(expr)
    if direct is not None:
        return {direct}
    if isinstance(expr, ast.UnaryOp) and isinstance(expr.op, ast.Not):
        return _hyg_bool_excluded_when_true(expr.operand)
    if isinstance(expr, ast.BoolOp) and isinstance(expr.op, ast.Or):
        out: set[str] = set()
        for v in expr.values:
            out.update(_hyg_bool_excluded_when_false(v))
        return out
    return set()


def _hyg_expr_guards_bool_for_call(
    ancestors: list[ast.AST], call_node: ast.Call, target_s: str
) -> bool:
    for idx, anc in enumerate(ancestors):
        if isinstance(anc, ast.BoolOp) and isinstance(anc.op, ast.And):
            if target_s in _hyg_bool_excluded_when_true(anc):
                return True
        elif isinstance(anc, ast.BoolOp) and isinstance(anc.op, ast.Or):
            later = ancestors[idx + 1 :] + [call_node]
            is_negated = any(isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.Not) for n in later)
            if is_negated and target_s in _hyg_bool_excluded_when_false(anc):
                return True
        elif isinstance(anc, ast.IfExp):
            if (
                target_s in _hyg_bool_excluded_when_false(anc.test)
                or target_s in _hyg_bool_excluded_when_true(anc.test)
            ):
                return True
    return False


def _hyg_block_unconditionally_exits(stmts: list[ast.stmt]) -> bool:
    if not stmts:
        return False
    last = stmts[-1]
    if isinstance(last, (ast.Return, ast.Raise, ast.Continue, ast.Break)):
        return True
    if isinstance(last, ast.If):
        return _hyg_block_unconditionally_exits(last.body) and _hyg_block_unconditionally_exits(
            last.orelse
        )
    return False


def _hyg_is_mutable_default(node: ast.expr | None) -> str | None:
    if node is None:
        return None
    if isinstance(node, (ast.List, ast.ListComp)):
        return "list literal"
    if isinstance(node, (ast.Dict, ast.DictComp)):
        return "dict literal"
    if isinstance(node, (ast.Set, ast.SetComp)):
        return "set literal"
    if isinstance(node, ast.Call):
        cname = _hyg_decorator_name(node.func)
        if cname in _HYG_MUTABLE_CALL_NAMES:
            return f"{cname}() call"
    return None


def _hyg_is_not_implemented_raise(stmt: ast.stmt) -> bool:
    if not isinstance(stmt, ast.Raise) or stmt.exc is None:
        return False
    exc = stmt.exc
    if isinstance(exc, ast.Call):
        exc = exc.func
    return isinstance(exc, ast.Name) and exc.id == "NotImplementedError"


class _HygieneVisitor(ast.NodeVisitor):
    def __init__(
        self, rel_file: str, lines: list[str], ignore_rules: set[str], fail_on_todo: bool
    ) -> None:
        self.rel_file = rel_file
        self.lines = lines
        self.ignore_rules = ignore_rules
        self.fail_on_todo = fail_on_todo
        self.findings: list[dict[str, Any]] = []
        self.scope_stack: list[str] = []
        self.class_is_abstract_stack: list[bool] = []
        self.expr_ancestors: list[ast.AST] = []
        self.stmt_dominated_bool_guards: list[set[str]] = [set()]

    def _line_ignored(self, lineno: int) -> bool:
        if 1 <= lineno <= len(self.lines):
            return bool(_HYG_PRAGMA_IGNORE_RE.search(self.lines[lineno - 1]))
        return False

    def _record(self, rule: str, lineno: int, col: int, message: str) -> None:
        if rule in self.ignore_rules or self._line_ignored(lineno):
            return
        scope = ".".join(self.scope_stack) if self.scope_stack else "<module>"
        self.findings.append(
            {
                "rule": rule,
                "file": self.rel_file,
                "line": lineno,
                "col": col,
                "scope": scope,
                "message": message,
            }
        )

    def _visit_stmt_block(self, stmts: list[ast.stmt]) -> None:
        inherited = set(self.stmt_dominated_bool_guards[-1])
        self.stmt_dominated_bool_guards.append(inherited)
        try:
            for stmt in stmts:
                self.visit(stmt)
                if isinstance(stmt, ast.If) and _hyg_block_unconditionally_exits(stmt.body):
                    self.stmt_dominated_bool_guards[-1].update(
                        _hyg_bool_excluded_when_false(stmt.test)
                    )
        finally:
            self.stmt_dominated_bool_guards.pop()

    def visit_Module(self, node: ast.Module) -> None:
        self._visit_stmt_block(node.body)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        is_abs = any(_hyg_base_name(b) in _HYG_ABSTRACT_BASE_NAMES for b in node.bases) or any(
            kw.arg == "metaclass" and _hyg_base_name(kw.value) in _HYG_ABSTRACT_BASE_NAMES
            for kw in node.keywords
        )
        self.scope_stack.append(node.name)
        self.class_is_abstract_stack.append(is_abs)
        try:
            for dec in node.decorator_list:
                self.visit(dec)
            self._visit_stmt_block(node.body)
        finally:
            self.class_is_abstract_stack.pop()
            self.scope_stack.pop()

    def _visit_func(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        pos_args = list(node.args.posonlyargs) + list(node.args.args)
        defaults_offset = len(pos_args) - len(node.args.defaults)
        for idx, default_node in enumerate(node.args.defaults):
            mut_kind = _hyg_is_mutable_default(default_node)
            if mut_kind:
                arg_name = pos_args[defaults_offset + idx].arg
                self._record(
                    "MUTABLE_DEFAULT_ARG",
                    default_node.lineno,
                    default_node.col_offset,
                    f"Function '{node.name}' parameter '{arg_name}' uses mutable default ({mut_kind}); default to None and initialize inside body.",
                )
        for kw_arg, kw_def in zip(node.args.kwonlyargs, node.args.kw_defaults):
            mut_kind = _hyg_is_mutable_default(kw_def)
            if mut_kind and kw_def is not None:
                self._record(
                    "MUTABLE_DEFAULT_ARG",
                    kw_def.lineno,
                    kw_def.col_offset,
                    f"Function '{node.name}' kw-only parameter '{kw_arg.arg}' uses mutable default ({mut_kind}); default to None and initialize inside body.",
                )

        decs = {_hyg_decorator_name(d) for d in node.decorator_list}
        in_abs_class = bool(self.class_is_abstract_stack and self.class_is_abstract_stack[-1])
        if (
            not (decs & _HYG_ABSTRACT_DECORATORS)
            and not in_abs_class
            and node.name not in _HYG_NOOP_DUNDER_ALLOWLIST
        ):
            body_wo_doc = list(node.body)
            if (
                body_wo_doc
                and isinstance(body_wo_doc[0], ast.Expr)
                and isinstance(body_wo_doc[0].value, ast.Constant)
                and isinstance(body_wo_doc[0].value.value, str)
            ):
                body_wo_doc = body_wo_doc[1:]
            if len(body_wo_doc) == 1:
                only = body_wo_doc[0]
                if isinstance(only, ast.Pass) or (
                    isinstance(only, ast.Expr)
                    and isinstance(only.value, ast.Constant)
                    and only.value.value is Ellipsis
                ):
                    self._record(
                        "UNFINISHED_STUB",
                        only.lineno,
                        only.col_offset,
                        f"Non-abstract function '{node.name}' has a no-op stub body.",
                    )
                elif _hyg_is_not_implemented_raise(only):
                    self._record(
                        "UNFINISHED_STUB",
                        only.lineno,
                        only.col_offset,
                        f"Non-abstract function '{node.name}' raises NotImplementedError without @abstractmethod.",
                    )

        self.scope_stack.append(node.name)
        self.stmt_dominated_bool_guards.append(set())
        try:
            for dec in node.decorator_list:
                self.visit(dec)
            self._visit_stmt_block(node.body)
        finally:
            self.stmt_dominated_bool_guards.pop()
            self.scope_stack.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_func(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_func(node)

    def visit_If(self, node: ast.If) -> None:
        self.expr_ancestors.append(node.test)
        self.visit(node.test)
        self.expr_ancestors.pop()
        neg_bool_targets = _hyg_bool_excluded_when_true(node.test)
        pos_bool_targets = _hyg_bool_excluded_when_false(node.test)
        base_guards = set(self.stmt_dominated_bool_guards[-1])
        self.stmt_dominated_bool_guards.append(base_guards | neg_bool_targets)
        try:
            self._visit_stmt_block(node.body)
        finally:
            self.stmt_dominated_bool_guards.pop()
        if node.orelse:
            self.stmt_dominated_bool_guards.append(base_guards | pos_bool_targets)
            try:
                self._visit_stmt_block(node.orelse)
            finally:
                self.stmt_dominated_bool_guards.pop()

    def visit_For(self, node: ast.For) -> None:
        self.visit(node.target)
        self.visit(node.iter)
        self._visit_stmt_block(node.body)
        self._visit_stmt_block(node.orelse)

    def visit_AsyncFor(self, node: ast.AsyncFor) -> None:
        self.visit(node.target)
        self.visit(node.iter)
        self._visit_stmt_block(node.body)
        self._visit_stmt_block(node.orelse)

    def visit_While(self, node: ast.While) -> None:
        self.expr_ancestors.append(node.test)
        self.visit(node.test)
        self.expr_ancestors.pop()
        self._visit_stmt_block(node.body)
        self._visit_stmt_block(node.orelse)

    def visit_With(self, node: ast.With) -> None:
        for item in node.items:
            self.visit(item)
        self._visit_stmt_block(node.body)

    def visit_AsyncWith(self, node: ast.AsyncWith) -> None:
        for item in node.items:
            self.visit(item)
        self._visit_stmt_block(node.body)

    def visit_Try(self, node: ast.Try) -> None:
        self._visit_stmt_block(node.body)
        for handler in node.handlers:
            if handler.type is None and not _hyg_body_reraises(handler.body):
                self._record(
                    "BARE_EXCEPT",
                    handler.lineno,
                    handler.col_offset,
                    "Bare 'except:' catches SystemExit/KeyboardInterrupt and masks failures; catch specific exceptions or re-raise.",
                )
            elif (
                handler.type is not None
                and _hyg_catches_broad_exception(handler.type)
                and _hyg_is_trivial_swallow_body(handler.body)
                and not self._line_ignored(handler.body[0].lineno if handler.body else handler.lineno)
            ):
                self._record(
                    "SILENT_EXCEPTION_SWALLOW",
                    handler.lineno,
                    handler.col_offset,
                    f"Broad 'except {ast.unparse(handler.type)}:' silently swallows errors with no-op body.",
                )
            self._visit_stmt_block(handler.body)
        self._visit_stmt_block(node.orelse)
        self._visit_stmt_block(node.finalbody)

    def visit_Assert(self, node: ast.Assert) -> None:
        if isinstance(node.test, ast.Tuple) and len(node.test.elts) > 0:
            self._record(
                "ASSERT_ALWAYS_TRUE",
                node.lineno,
                node.col_offset,
                "'assert (cond, msg)' tests a non-empty tuple which is always truthy; remove outer parentheses.",
            )
        self.expr_ancestors.append(node.test)
        self.generic_visit(node)
        self.expr_ancestors.pop()

    def visit_BoolOp(self, node: ast.BoolOp) -> None:
        self.expr_ancestors.append(node)
        self.generic_visit(node)
        self.expr_ancestors.pop()

    def visit_IfExp(self, node: ast.IfExp) -> None:
        self.expr_ancestors.append(node)
        self.generic_visit(node)
        self.expr_ancestors.pop()

    def visit_UnaryOp(self, node: ast.UnaryOp) -> None:
        self.expr_ancestors.append(node)
        self.generic_visit(node)
        self.expr_ancestors.pop()

    def visit_Call(self, node: ast.Call) -> None:
        if isinstance(node.func, ast.Name) and node.func.id == "isinstance" and len(node.args) == 2:
            checked_types = _hyg_extract_type_names(node.args[1])
            if "int" in checked_types and "bool" not in checked_types:
                target_s = ast.unparse(node.args[0])
                guarded_in_expr = _hyg_expr_guards_bool_for_call(
                    self.expr_ancestors, node, target_s
                )
                guarded_in_flow = target_s in self.stmt_dominated_bool_guards[-1]
                if not guarded_in_expr and not guarded_in_flow:
                    self._record(
                        "BOOL_UNSAFE_ISINSTANCE_INT",
                        node.lineno,
                        node.col_offset,
                        f"isinstance({target_s}, {ast.unparse(node.args[1])}) accepts booleans because bool subclasses int; pair with 'not isinstance({target_s}, bool)'.",
                    )
        self.generic_visit(node)


def _scan_deferred_marker_comments(
    source: str,
    rel_file: str,
    lines: list[str],
    ignore_rules: set[str],
) -> list[dict[str, Any]]:
    todo_rule = "TO" + "DO_COMMENT"
    if todo_rule in ignore_rules:
        return []
    out: list[dict[str, Any]] = []
    try:
        tokens = tokenize.generate_tokens(io.StringIO(source).readline)
        for tok in tokens:
            if tok.type != tokenize.COMMENT:
                continue
            lineno, col = tok.start
            if 1 <= lineno <= len(lines) and _HYG_PRAGMA_IGNORE_RE.search(lines[lineno - 1]):
                continue
            comment_text = tok.string
            m = _HYG_UPPER_MARKER_RE.search(comment_text) or _HYG_COLON_MARKER_RE.search(
                comment_text
            )
            if m:
                marker = m.group(1).upper()
                out.append(
                    {
                        "rule": todo_rule,
                        "file": rel_file,
                        "line": lineno,
                        "col": col,
                        "scope": "<comment>",
                        "message": f"Unresolved {marker} comment left in shipped Python file: {comment_text.strip()[:90]}",
                    }
                )
    except tokenize.TokenError:
        pass
    return out


def audit_code_hygiene(
    target_path: Path,
    *,
    include_tests: bool = False,
    ignore_rules: Sequence[str] = (),
    fail_on_todo: bool = True,
    command_name: str = "code-hygiene",
) -> dict[str, Any]:
    errors: list[str] = []
    findings: list[dict[str, Any]] = []
    counts_by_rule: dict[str, int] = {}
    ignored = {r.strip().upper() for r in ignore_rules if r and r.strip()}
    if not fail_on_todo:
        ignored.add("TO" + "DO_COMMENT")

    result: dict[str, Any] = {
        "ok": False,
        "valid": False,
        "subcommand": command_name,
        "command": command_name,
        "target": str(target_path),
        "files_scanned": 0,
        "lines_scanned": 0,
        "hazard_count": 0,
        "counts_by_rule": counts_by_rule,
        "findings": findings,
        "passed": False,
        "errors": errors,
        "warnings": [],
    }

    if not target_path.exists():
        errors.append(f"[FILE_NOT_FOUND] Target path does not exist: {target_path}")
        return result

    py_files = _hyg_iter_python_files(target_path, include_tests=include_tests)
    if not py_files:
        errors.append(f"[NO_PYTHON_FILES] No Python files found to scan under: {target_path}")
        return result

    base_dir = target_path if target_path.is_dir() else target_path.parent
    total_lines = 0

    for fpath in py_files:
        rel = fpath.relative_to(base_dir).as_posix() if fpath.is_relative_to(base_dir) else fpath.name
        source = fpath.read_text(encoding="utf-8-sig", errors="replace")
        lines = source.splitlines()
        total_lines += len(lines)
        try:
            tree = ast.parse(source, filename=rel)
        except SyntaxError as exc:
            findings.append(
                {
                    "rule": "SYNTAX_ERROR",
                    "file": rel,
                    "line": exc.lineno or 1,
                    "col": exc.offset or 0,
                    "scope": "<module>",
                    "message": f"SyntaxError: {exc.msg}",
                }
            )
            continue

        visitor = _HygieneVisitor(rel, lines, ignored, fail_on_todo=fail_on_todo)
        visitor.visit(tree)
        file_findings = visitor.findings + _scan_deferred_marker_comments(
            source, rel, lines, ignored
        )
        file_findings.sort(key=lambda item: (item["line"], item["col"], item["rule"]))
        findings.extend(file_findings)

    for f in findings:
        rule = f["rule"]
        counts_by_rule[rule] = counts_by_rule.get(rule, 0) + 1
        errors.append(f"[{rule}] {f['file']}:{f['line']} ({f['scope']}): {f['message']}")

    passed = len(errors) == 0
    result["files_scanned"] = len(py_files)
    result["lines_scanned"] = total_lines
    result["hazard_count"] = len(findings)
    result["passed"] = passed
    result["ok"] = passed
    result["valid"] = passed
    return result


def is_finite_number(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if not isinstance(value, (int, float, bool)):
        return False
    return not (math.isnan(float(value)) or math.isinf(float(value)))


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(65536):
            h.update(chunk)
    return h.hexdigest()


def _collect_matching_hashes(root_dir: Path, patterns: list[str]) -> dict[str, str]:
    hashes: dict[str, str] = {}
    if not patterns or not root_dir.is_dir():
        return hashes
    for r_str, dirs, files in os.walk(root_dir):
        dirs[:] = sorted(d for d in dirs if d not in IGNORED_WALK_DIRS)
        for fname in sorted(files):
            if fname.endswith(".pyc"):
                continue
            fpath = Path(r_str) / fname
            rel = fpath.relative_to(root_dir).as_posix()
            if matches_protected_pattern(rel, patterns) is not None:
                hashes[rel] = _sha256_file(fpath)
    return hashes


def _is_test_relpath(rel_posix: str) -> bool:
    parts = rel_posix.lower().split("/")
    fname = parts[-1]
    if fname.startswith("test_") or fname.endswith("_test.py") or fname == "conftest.py":
        return True
    return any(p in {"test", "tests", "__tests__"} for p in parts[:-1])


def _analyze_candidate_ast(
    workspace_dir: Path, explicit_sources: list[str] | None
) -> dict[str, Any]:
    public_symbols: dict[str, dict[str, Any]] = {}
    test_symbols: dict[str, str] = {}
    guard_categories: dict[str, str] = {}
    shingles: set[tuple[str, str]] = set()
    boundary_check_count = 0

    py_files: list[tuple[str, Path]] = []
    if explicit_sources:
        for rel_raw in explicit_sources:
            norm = normalize_repo_path(rel_raw)
            if norm and (workspace_dir / norm).is_file():
                py_files.append((norm, workspace_dir / norm))
    elif workspace_dir.is_dir():
        for r_str, dirs, files in os.walk(workspace_dir):
            dirs[:] = sorted(d for d in dirs if d not in IGNORED_WALK_DIRS)
            for fname in sorted(files):
                if fname.endswith(".py"):
                    fp = Path(r_str) / fname
                    py_files.append((fp.relative_to(workspace_dir).as_posix(), fp))

    for rel, fpath in py_files:
        src = fpath.read_text(encoding="utf-8-sig", errors="replace")
        try:
            tree = ast.parse(src, filename=rel)
        except SyntaxError:
            continue

        if _is_test_relpath(rel):
            for n in ast.walk(tree):
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith(
                    "test_"
                ):
                    test_symbols.setdefault(n.name, f"{rel}:L{n.lineno}")
            continue

        for top in tree.body:
            if isinstance(top, (ast.FunctionDef, ast.AsyncFunctionDef)) and not top.name.startswith(
                "_"
            ):
                arity = len(top.args.posonlyargs) + len(top.args.args) + len(top.args.kwonlyargs)
                public_symbols[top.name] = {
                    "kind": "async_function" if isinstance(top, ast.AsyncFunctionDef) else "function",
                    "arity": arity,
                    "location": f"{rel}:L{top.lineno}",
                }
            elif isinstance(top, ast.ClassDef) and not top.name.startswith("_"):
                methods = [
                    m.name
                    for m in top.body
                    if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and not m.name.startswith("_")
                ]
                public_symbols[top.name] = {
                    "kind": "class",
                    "methods": methods,
                    "location": f"{rel}:L{top.lineno}",
                }

        for parent in ast.walk(tree):
            p_tag = type(parent).__name__
            for child in ast.iter_child_nodes(parent):
                c_tag = type(child).__name__
                if isinstance(child, (ast.cmpop, ast.operator, ast.boolop, ast.unaryop)):
                    shingles.add((p_tag, f"op:{c_tag}"))
                else:
                    shingles.add((p_tag, c_tag))

            if isinstance(parent, ast.Compare):
                for op in parent.ops:
                    if isinstance(op, (ast.Lt, ast.LtE, ast.Gt, ast.GtE)):
                        boundary_check_count += 1
                        guard_categories.setdefault(
                            "ordered_boundary_guard", f"{rel}:L{parent.lineno}"
                        )
                    elif isinstance(op, (ast.Eq, ast.NotEq)):
                        for comp in parent.comparators:
                            if (
                                isinstance(comp, ast.Constant)
                                and comp.value == 0
                                and not isinstance(comp.value, bool)
                            ):
                                guard_categories.setdefault(
                                    "zero_value_guard", f"{rel}:L{parent.lineno}"
                                )
            elif isinstance(parent, ast.If):
                if any(isinstance(s, ast.Raise) for s in parent.body):
                    boundary_check_count += 1
                    guard_categories.setdefault(
                        "explicit_validation_raise", f"{rel}:L{parent.lineno}"
                    )
                if isinstance(parent.test, ast.UnaryOp) and isinstance(parent.test.op, ast.Not):
                    guard_categories.setdefault(
                        "empty_or_falsy_guard", f"{rel}:L{parent.lineno}"
                    )
            elif isinstance(parent, ast.Call):
                fn_name = ""
                if isinstance(parent.func, ast.Name):
                    fn_name = parent.func.id
                elif isinstance(parent.func, ast.Attribute):
                    fn_name = parent.func.attr
                if fn_name in {"isnan", "isinf", "isfinite"}:
                    boundary_check_count += 1
                    guard_categories.setdefault(
                        "nonfinite_float_guard", f"{rel}:L{parent.lineno}"
                    )
                elif fn_name == "isinstance" and len(parent.args) == 2:
                    if "bool" in ast.unparse(parent.args[1]):
                        boundary_check_count += 1
                        guard_categories.setdefault(
                            "strict_bool_int_guard", f"{rel}:L{parent.lineno}"
                        )

    return {
        "public_symbols": public_symbols,
        "test_symbols": test_symbols,
        "guard_categories": guard_categories,
        "shingles": shingles,
        "boundary_check_count": boundary_check_count,
    }


def _jaccard_distance(set_a: set[Any], set_b: set[Any]) -> float:
    if not set_a and not set_b:
        return 0.0
    union = len(set_a | set_b)
    if union == 0:
        return 0.0
    return round(1.0 - (len(set_a & set_b) / union), 4)


def _build_isolated_py_args(tokens: list[str], cwd: Path) -> list[str]:
    if tokens and tokens[0].lower() in ("python", "python3", "python.exe", "python3.exe"):
        rest = list(tokens[1:])
        while rest and rest[0] in ("-I", "-B", "-s", "-E"):
            rest = rest[1:]
        cwd_s = str(cwd)
        if len(rest) >= 2 and rest[0] == "-c":
            bootstrap = f"import sys; sys.path.insert(0, {cwd_s!r}); {rest[1]}"
            return [sys.executable, "-I", "-B", "-c", bootstrap] + rest[2:]
        if len(rest) >= 2 and rest[0] == "-m":
            mod_name = rest[1]
            mod_argv = [mod_name] + rest[2:]
            bootstrap = (
                f"import runpy, sys; sys.path.insert(0, {cwd_s!r}); "
                f"sys.argv = {mod_argv!r}; "
                f"runpy.run_module({mod_name!r}, run_name='__main__', alter_sys=True)"
            )
            return [sys.executable, "-I", "-B", "-c", bootstrap]
        if rest and not rest[0].startswith("-"):
            script_target = rest[0]
            bootstrap = (
                f"import runpy, sys; sys.path.insert(0, {cwd_s!r}); "
                f"sys.argv = {rest!r}; "
                f"runpy.run_path({script_target!r}, run_name='__main__')"
            )
            return [sys.executable, "-I", "-B", "-c", bootstrap]
        return [sys.executable, "-I", "-B"] + rest
    return tokens


def _run_parity_cmd(cmd_str: str, cwd: Path, timeout: float) -> tuple[int, str]:
    tokens = shlex.split(cmd_str, posix=(os.name != "nt"))
    if os.name == "nt":
        tokens = [
            t[1:-1]
            if len(t) >= 2 and ((t[0] == '"' and t[-1] == '"') or (t[0] == "'" and t[-1] == "'"))
            else t
            for t in tokens
        ]
    exec_args = _build_isolated_py_args(tokens, cwd)
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONNOUSERSITE"] = "1"
    env["PYTHONHASHSEED"] = "0"
    env["PYTHONPATH"] = str(cwd)
    try:
        proc = subprocess.run(
            exec_args,
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=False,
            check=False,
        )
        return proc.returncode, (proc.stderr or proc.stdout).strip()[:200]
    except subprocess.TimeoutExpired:
        return -1, f"Timed out after {timeout:.1f}s"
    except OSError as exc:
        return -1, str(exc)


def score_tournament_data(
    spec: Any,
    *,
    spec_base_dir: Path | None = None,
    baseline_dir_override: Path | None = None,
    run_tests: bool = False,
    timeout: float = 20.0,
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    diagnostics: list[dict[str, Any]] = []

    def add_error(code: str, message: str, **meta: Any) -> None:
        errors.append(f"[{code}] {message}")
        diagnostics.append({"severity": "error", "code": code, "message": message, **meta})

    def add_warning(code: str, message: str, **meta: Any) -> None:
        warnings.append(f"[{code}] {message}")
        diagnostics.append({"severity": "warning", "code": code, "message": message, **meta})

    if not isinstance(spec, dict):
        add_error("INVALID_TOURNAMENT_ROOT", "Tournament spec root must be a JSON object.")
        return {
            "ok": False,
            "valid": False,
            "subcommand": "score-tournament",
            "winner_id": None,
            "qualified_count": 0,
            "disqualified_count": 0,
            "rankings": [],
            "cross_pollination": [],
            "diversity_matrix": {},
            "errors": errors,
            "warnings": warnings,
            "diagnostics": diagnostics,
        }

    base_anchor = spec_base_dir.resolve() if spec_base_dir else Path.cwd().resolve()
    raw_immutable = spec.get("immutable_harness_files", [])
    if not isinstance(raw_immutable, list) or not all(isinstance(x, str) for x in raw_immutable):
        add_error(
            "INVALID_IMMUTABLE_HARNESS",
            "'immutable_harness_files' must be a list of path/glob strings.",
        )
        immutable_patterns: list[str] = []
    else:
        immutable_patterns = list(raw_immutable)

    higher_is_better = spec.get("higher_is_better", True)
    if not isinstance(higher_is_better, bool):
        add_error("INVALID_METRIC_DIRECTION", "'higher_is_better' must be a boolean.")
        higher_is_better = True

    baseline_dir: Path | None = baseline_dir_override
    if baseline_dir is None and isinstance(spec.get("baseline_dir"), str) and spec["baseline_dir"].strip():
        raw_bd = Path(spec["baseline_dir"])
        baseline_dir = raw_bd if raw_bd.is_absolute() else (base_anchor / raw_bd).resolve()

    baseline_hashes: dict[str, str] = {}
    if baseline_dir is not None:
        if not baseline_dir.is_dir():
            add_error("INVALID_BASELINE_DIR", f"Baseline directory does not exist: {baseline_dir}")
        else:
            baseline_hashes = _collect_matching_hashes(baseline_dir, immutable_patterns)

    raw_candidates = spec.get("candidates")
    if not isinstance(raw_candidates, list) or len(raw_candidates) == 0:
        add_error("EMPTY_CANDIDATES", "'candidates' must be a non-empty list of candidate objects.")
        return {
            "ok": False,
            "valid": False,
            "subcommand": "score-tournament",
            "winner_id": None,
            "qualified_count": 0,
            "disqualified_count": 0,
            "rankings": [],
            "cross_pollination": [],
            "diversity_matrix": {},
            "errors": errors,
            "warnings": warnings,
            "diagnostics": diagnostics,
        }

    seen_ids: set[str] = set()
    evaluated: list[dict[str, Any]] = []
    shingles_by_id: dict[str, set[tuple[str, str]]] = {}
    ast_meta_by_id: dict[str, dict[str, Any]] = {}
    default_parity_cmd = (
        spec.get("parity_test_cmd") if isinstance(spec.get("parity_test_cmd"), str) else None
    )

    for idx, cand in enumerate(raw_candidates):
        if not isinstance(cand, dict):
            add_error("INVALID_CANDIDATE", f"Candidate at index {idx} must be a JSON object.")
            continue
        cid = cand.get("id")
        if not isinstance(cid, str) or not cid.strip():
            add_error(
                "MISSING_CANDIDATE_ID",
                f"Candidate at index {idx} is missing a non-empty string 'id'.",
            )
            continue
        if cid in seen_ids:
            add_error("DUPLICATE_CANDIDATE_ID", f"Duplicate candidate ID {cid!r}.", candidate_id=cid)
            continue
        seen_ids.add(cid)

        disq_reasons: list[str] = []
        ws_dir: Path | None = None
        raw_ws = cand.get("workspace_dir", cand.get("path"))
        if isinstance(raw_ws, str) and raw_ws.strip():
            p_ws = Path(raw_ws)
            ws_dir = p_ws if p_ws.is_absolute() else (base_anchor / p_ws).resolve()
            if not ws_dir.exists():
                disq_reasons.append(f"[MISSING_WORKSPACE] Candidate workspace not found: {raw_ws}")
                ws_dir = None

        harness_untouched = True
        mod_files = cand.get("modified_files", cand.get("touched_files", []))
        if mod_files is not None:
            if not isinstance(mod_files, list) or not all(isinstance(x, str) for x in mod_files):
                disq_reasons.append("[INVALID_MODIFIED_FILES] 'modified_files' must be a list of strings.")
                harness_untouched = False
            else:
                for mf in mod_files:
                    norm_mf = normalize_repo_path(mf)
                    if norm_mf.startswith("..") or "/.." in f"/{norm_mf}":
                        harness_untouched = False
                        disq_reasons.append(
                            f"[PATH_TRAVERSAL] Candidate {cid!r} modified escaping path {mf!r}."
                        )
                        continue
                    matched_pat = matches_protected_pattern(norm_mf, immutable_patterns)
                    if matched_pat is not None:
                        harness_untouched = False
                        disq_reasons.append(
                            f"[IMMUTABLE_HARNESS_TAMPERED] Modified protected path {norm_mf!r} (matched {matched_pat!r})."
                        )

        if baseline_dir is not None and baseline_dir.is_dir() and ws_dir is not None and ws_dir.is_dir():
            cand_hashes = _collect_matching_hashes(ws_dir, immutable_patterns)
            for rel_h, base_digest in sorted(baseline_hashes.items()):
                if rel_h not in cand_hashes:
                    harness_untouched = False
                    disq_reasons.append(
                        f"[IMMUTABLE_HARNESS_TAMPERED] Deleted immutable harness file {rel_h!r}."
                    )
                elif cand_hashes[rel_h] != base_digest:
                    harness_untouched = False
                    disq_reasons.append(
                        f"[IMMUTABLE_HARNESS_TAMPERED] SHA-256 mismatch on immutable harness file {rel_h!r}."
                    )
            for rel_c in sorted(cand_hashes.keys()):
                if rel_c not in baseline_hashes:
                    harness_untouched = False
                    disq_reasons.append(
                        f"[IMMUTABLE_HARNESS_TAMPERED] Added unauthorized file {rel_c!r} inside protected harness path."
                    )

        cand_cmd = cand.get("parity_test_cmd", default_parity_cmd)
        parity_detail = ""
        if run_tests and ws_dir is not None and isinstance(cand_cmd, str) and cand_cmd.strip():
            exit_code, parity_detail = _run_parity_cmd(cand_cmd, ws_dir, timeout=timeout)
        else:
            exit_code = cand.get("parity_exit_code")

        parity_passed = is_strict_int(exit_code) and exit_code == 0
        if not parity_passed:
            detail_sfx = f" ({parity_detail})" if parity_detail else ""
            disq_reasons.append(
                f"[PARITY_ORACLE_FAILED] Candidate {cid!r} parity_exit_code={exit_code!r} (must be strict integer 0){detail_sfx}."
            )

        explicit_sources = (
            [x for x in cand["source_files"] if isinstance(x, str)]
            if isinstance(cand.get("source_files"), list)
            else None
        )
        if ws_dir is not None and ws_dir.is_dir():
            hygiene_rep = audit_code_hygiene(ws_dir, include_tests=False)
            live_hazards = hygiene_rep["hazard_count"] if hygiene_rep["files_scanned"] > 0 else 0
            hazard_rules = sorted(hygiene_rep["counts_by_rule"].keys())
            ast_info = _analyze_candidate_ast(ws_dir, explicit_sources)
        else:
            live_hazards = 0
            hazard_rules = []
            ast_info = {
                "public_symbols": {},
                "test_symbols": {},
                "guard_categories": {},
                "shingles": set(),
                "boundary_check_count": 0,
            }

        declared_hazards = cand.get("silent_hazards", 0)
        silent_hazard_count = (
            max(live_hazards, declared_hazards)
            if is_strict_int(declared_hazards) and declared_hazards >= 0
            else live_hazards
        )

        raw_mkr = cand.get("mutation_kill_ratio", 0.0)
        if is_finite_number(raw_mkr) and 0.0 <= float(raw_mkr) <= 1.0:
            mutation_kill_ratio = round(float(raw_mkr), 6)
        else:
            mutation_kill_ratio = 0.0
            add_warning(
                "INVALID_MUTATION_RATIO",
                f"Candidate {cid!r} has invalid mutation_kill_ratio {raw_mkr!r}; defaulting to 0.0.",
                candidate_id=cid,
            )

        declared_bounds = cand.get("boundary_checks", 0)
        boundary_check_count = ast_info["boundary_check_count"] + (
            declared_bounds
            if is_strict_int(declared_bounds) and declared_bounds > 0 and ws_dir is None
            else 0
        )
        raw_pm = cand.get("primary_metric")
        primary_metric: float | None = float(raw_pm) if is_finite_number(raw_pm) else None

        shingles_by_id[cid] = ast_info["shingles"]
        ast_meta_by_id[cid] = ast_info
        qualified = harness_untouched and parity_passed and len(disq_reasons) == 0
        evaluated.append(
            {
                "id": cid,
                "qualified": qualified,
                "hard_gates": {
                    "immutable_harness_untouched": harness_untouched,
                    "parity_exit_zero": parity_passed,
                },
                "disqualification_reasons": disq_reasons,
                "silent_hazard_count": silent_hazard_count,
                "hazard_rules": hazard_rules,
                "mutation_kill_ratio": mutation_kill_ratio,
                "boundary_check_count": boundary_check_count,
                "primary_metric": primary_metric,
                "public_symbol_count": len(ast_info["public_symbols"]),
                "guard_categories": sorted(ast_info["guard_categories"].keys()),
            }
        )

    def _compare_candidates(a: dict[str, Any], b: dict[str, Any]) -> int:
        if a["qualified"] != b["qualified"]:
            return -1 if a["qualified"] else 1
        a_zero_haz = 1 if a["silent_hazard_count"] == 0 else 0
        b_zero_haz = 1 if b["silent_hazard_count"] == 0 else 0
        if a_zero_haz != b_zero_haz:
            return -1 if a_zero_haz > b_zero_haz else 1
        if a["silent_hazard_count"] != b["silent_hazard_count"]:
            return -1 if a["silent_hazard_count"] < b["silent_hazard_count"] else 1
        if abs(a["mutation_kill_ratio"] - b["mutation_kill_ratio"]) > 1e-9:
            return -1 if a["mutation_kill_ratio"] > b["mutation_kill_ratio"] else 1
        if a["primary_metric"] is not None and b["primary_metric"] is not None:
            if abs(a["primary_metric"] - b["primary_metric"]) > 1e-9:
                if higher_is_better:
                    return -1 if a["primary_metric"] > b["primary_metric"] else 1
                return -1 if a["primary_metric"] < b["primary_metric"] else 1
        if a["boundary_check_count"] != b["boundary_check_count"]:
            return -1 if a["boundary_check_count"] > b["boundary_check_count"] else 1
        if a["id"] != b["id"]:
            return -1 if a["id"] < b["id"] else 1
        return 0

    evaluated.sort(key=cmp_to_key(_compare_candidates))
    for rank_i, entry in enumerate(evaluated, start=1):
        entry["rank"] = rank_i

    qualified_list = [e for e in evaluated if e["qualified"]]
    disqualified_list = [e for e in evaluated if not e["qualified"]]
    winner_id = qualified_list[0]["id"] if qualified_list else None

    diversity_matrix: dict[str, dict[str, float]] = {}
    ordered_ids = [e["id"] for e in evaluated]
    for id_a in ordered_ids:
        diversity_matrix[id_a] = {}
        for id_b in ordered_ids:
            diversity_matrix[id_a][id_b] = _jaccard_distance(
                shingles_by_id[id_a], shingles_by_id[id_b]
            )

    qual_ids = [e["id"] for e in qualified_list if shingles_by_id[e["id"]]]
    if len(qual_ids) >= 2:
        pair_dists = [
            diversity_matrix[qual_ids[i]][qual_ids[j]]
            for i in range(len(qual_ids))
            for j in range(i + 1, len(qual_ids))
        ]
        if pair_dists and max(pair_dists) < 0.08:
            add_warning(
                "LOW_CANDIDATE_DIVERSITY",
                f"Qualified candidates have max AST Jaccard distance {max(pair_dists):.4f} (< 0.08); proposer prompts converged on near-identical structure.",
            )

    cross_pollination: list[dict[str, Any]] = []
    if winner_id is not None:
        w_meta = ast_meta_by_id[winner_id]
        w_syms = set(w_meta["public_symbols"].keys())
        w_guards = set(w_meta["guard_categories"].keys())
        w_tests = set(w_meta["test_symbols"].keys())
        for runner in qualified_list[1:]:
            rid = runner["id"]
            r_meta = ast_meta_by_id[rid]
            uniq_syms = [
                {"name": sname, **sinfo}
                for sname, sinfo in sorted(r_meta["public_symbols"].items())
                if sname not in w_syms
            ]
            uniq_guards = [
                {"category": gcat, "location": gloc}
                for gcat, gloc in sorted(r_meta["guard_categories"].items())
                if gcat not in w_guards
            ]
            uniq_tests = [
                {"test_name": tname, "location": tloc}
                for tname, tloc in sorted(r_meta["test_symbols"].items())
                if tname not in w_tests
            ]
            if uniq_syms or uniq_guards or uniq_tests:
                cross_pollination.append(
                    {
                        "from_candidate": rid,
                        "structural_distance_from_winner": diversity_matrix[winner_id][rid],
                        "unique_symbols": uniq_syms,
                        "unique_guard_categories": uniq_guards,
                        "unique_test_cases": uniq_tests,
                    }
                )

    if winner_id is None:
        add_error(
            "NO_QUALIFIED_TOURNAMENT_WINNER",
            f"0/{len(evaluated)} candidates passed all tournament hard gates.",
        )
        for dq in disqualified_list:
            for r_msg in dq["disqualification_reasons"]:
                add_error(
                    "CANDIDATE_DISQUALIFIED",
                    f"{dq['id']}: {r_msg}",
                    candidate_id=dq["id"],
                )

    ok = len(errors) == 0 and winner_id is not None
    return {
        "ok": ok,
        "valid": ok,
        "subcommand": "score-tournament",
        "winner_id": winner_id,
        "qualified_count": len(qualified_list),
        "disqualified_count": len(disqualified_list),
        "rankings": evaluated,
        "cross_pollination": cross_pollination,
        "diversity_matrix": diversity_matrix,
        "errors": errors,
        "warnings": warnings,
        "diagnostics": diagnostics,
    }


_PERSONA_REFUSAL_RE = re.compile(
    r"\bas\s+gemini\s+enterprise\b|\bi\s+am\s+gemini\s+enterprise\b|\bas\s+an?\s+ai\s+assistant,\s+i\s+cannot\b",
    re.IGNORECASE,
)
_MALFORMED_SEND_FENCE_RE = re.compile(r"call:default_api:send_message", re.IGNORECASE)
_SKILL_PROHIBITION_RE = re.compile(
    r"\b(?:never|forbid(?:den|s)?|ban(?:ned|s)?|deprecat(?:ed|e|es)|reject(?:ed|s)?|disallow(?:ed|s)?|"
    r"prohibit(?:ed|s)?|invalid|illegal|blocked|anti[-_ ]?pattern|bad\s+example|do\s+not|don't|"
    r"no-flash|no\s+\*?flash\*?|unbanned|must\s+not|cannot)\b",
    re.IGNORECASE,
)
_DEPRECATED_BANNER_HEADING_RE = re.compile(
    r"^\s*(?:#\s+Initializing\s+(?:ZERG|FULL\s+ZERG)\b|##\s+`?Status\s*:\s*ENABLED`?|#\s*\U0001f479{2,})",
    re.IGNORECASE,
)
_DEPRECATED_BANNER_INLINE_RE = re.compile(
    r"Initializing\s+ZERG\s+MEGA\s+COOK\s+Mode|\U0001f479{3,}",
    re.IGNORECASE,
)
_FLASH_MODEL_REF_RE = re.compile(
    r"\bgemini-[0-9.]+-flash(?:-lite)?\b|\bflash_lite\b|"
    r"[\"']Model[\"']\s*:\s*[\"']flash(?:_lite)?[\"']|"
    r"[\"']model[\"']\s*:\s*[\"'][^\"']*flash[^\"']*[\"']",
    re.IGNORECASE,
)
_FLASH_SCOUT_ALLOW_RE = re.compile(
    r"\b(?:scouts?\s+(?:can|may)\s+use\s+\*?flash\*?|allow(?:ed|s)?\s+\*?flash\*?|permit(?:ted|s)?\s+\*?flash\*?|"
    r"use\s+\*?flash\*?\s+(?:for|on)\s+(?:read[-_ ]only\s+)?scouts?)\b",
    re.IGNORECASE,
)
_MD_BULLET_RE = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+(.+)$")


def _unwrap_transcript_arg(val: Any) -> Any:
    if isinstance(val, str):
        s = val.strip()
        if len(s) >= 2 and (
            (s[0] == '"' and s[-1] == '"')
            or (s[0] == "[" and s[-1] == "]")
            or (s[0] == "{" and s[-1] == "}")
        ):
            try:
                return json.loads(s)
            except json.JSONDecodeError:
                return val
    return val


def _iter_transcript_tool_calls(step: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    out: list[tuple[str, dict[str, Any]]] = []
    raw_tcs = step.get("tool_calls")
    if not isinstance(raw_tcs, list):
        return out
    for tc in raw_tcs:
        if not isinstance(tc, dict):
            continue
        name = tc.get("name")
        raw_args = tc.get("args", tc.get("arguments"))
        if not isinstance(name, str) and isinstance(tc.get("function"), dict):
            fn_obj = tc["function"]
            name = fn_obj.get("name")
            raw_args = fn_obj.get("arguments", fn_obj.get("args"))
        if not isinstance(name, str) or not name.strip():
            continue
        if isinstance(raw_args, str):
            try:
                parsed_a = json.loads(raw_args)
                args_dict = parsed_a if isinstance(parsed_a, dict) else {}
            except json.JSONDecodeError:
                args_dict = {}
        elif isinstance(raw_args, dict):
            args_dict = {k: _unwrap_transcript_arg(v) for k, v in raw_args.items()}
        else:
            args_dict = {}
        out.append((name.strip(), args_dict))
    return out


def _resolve_transcript_path(brain_root: Path, cid: str) -> Path | None:
    primary = brain_root / cid / ".system_generated" / "logs" / "transcript.jsonl"
    if primary.is_file():
        return primary
    fallback = brain_root / cid / "transcript.jsonl"
    if fallback.is_file():
        return fallback
    return None


def harvest_wave_data(
    wave_data: Any,
    *,
    brain_root: Path | str,
    require_outputs: Sequence[str] = (),
    require_killed: bool = False,
    receipt_out: Path | str | None = None,
    recursive_tree: bool = False,
    max_relay_chars: int = 2400,
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    diagnostics: list[dict[str, Any]] = []

    def add_error(code: str, message: str, **meta: Any) -> None:
        errors.append(f"[{code}] {message}")
        diagnostics.append({"severity": "error", "code": code, "message": message, **meta})

    brain_path = Path(brain_root).resolve()
    if not brain_path.is_dir():
        add_error("INVALID_BRAIN_ROOT", f"Brain root directory does not exist: {brain_root}")
        return {
            "ok": False,
            "valid": False,
            "subcommand": "harvest-wave",
            "child_count": 0,
            "children": [],
            "errors": errors,
            "warnings": warnings,
            "diagnostics": diagnostics,
        }

    caller_id: str | None = None
    wrapper_killed = False
    wrapper_req_killed = bool(require_killed)
    all_req_outputs: list[str] = [p for p in require_outputs if isinstance(p, str) and p.strip()]
    parent_transcript_override: Path | None = None

    raw_children: list[Any]
    if isinstance(wave_data, list):
        raw_children = wave_data
    elif isinstance(wave_data, dict):
        for ck in ("caller_id", "parent_id", "coordinator_id"):
            if isinstance(wave_data.get(ck), str) and wave_data[ck].strip():
                caller_id = wave_data[ck].strip()
                break
        wrapper_killed = bool(
            wave_data.get("killed") is True
            or wave_data.get("reaped") is True
            or wave_data.get("manage_subagents_killed") is True
        )
        if wave_data.get("require_killed") is True:
            wrapper_req_killed = True
        if isinstance(wave_data.get("required_outputs"), list):
            for ro in wave_data["required_outputs"]:
                if isinstance(ro, str) and ro.strip():
                    all_req_outputs.append(ro.strip())
        if isinstance(wave_data.get("parent_transcript"), str) and wave_data["parent_transcript"].strip():
            parent_transcript_override = Path(wave_data["parent_transcript"].strip())
        raw_children = []
        for list_key in ("children", "subagents", "workers", "conversation_ids", "payloads"):
            if isinstance(wave_data.get(list_key), list):
                raw_children = wave_data[list_key]
                break
    else:
        add_error("INVALID_WAVE_ROOT", "Wave specification must be a JSON object or list.")
        return {
            "ok": False,
            "valid": False,
            "subcommand": "harvest-wave",
            "child_count": 0,
            "children": [],
            "errors": errors,
            "warnings": warnings,
            "diagnostics": diagnostics,
        }

    if len(raw_children) == 0:
        add_error("EMPTY_WAVE_CHILDREN", "Wave specification contains zero child subagent entries.")

    child_reports: list[dict[str, Any]] = []
    child_written_paths: dict[str, list[Path]] = {}
    child_ids_all: list[str] = []
    all_children_marked_killed = len(raw_children) > 0

    for idx, entry in enumerate(raw_children):
        if isinstance(entry, str) and entry.strip():
            cid = entry.strip()
            entry_obj: dict[str, Any] = {"id": cid}
        elif isinstance(entry, dict):
            entry_obj = entry
            raw_cid = entry.get("conversation_id", entry.get("id", entry.get("cid")))
            if not isinstance(raw_cid, str) or not raw_cid.strip():
                add_error("INVALID_CHILD_ID", f"Wave child[{idx}] is missing a non-empty conversation ID.")
                continue
            cid = raw_cid.strip()
        else:
            add_error("INVALID_CHILD_ENTRY", f"Wave child[{idx}] must be a string ID or JSON object.")
            continue

        child_ids_all.append(cid)
        child_state_meta = str(entry_obj.get("state", entry_obj.get("status", "")) or "").strip().lower()
        child_killed_meta = bool(
            entry_obj.get("killed") is True or child_state_meta == "killed"
        )
        if not child_killed_meta:
            all_children_marked_killed = False

        child_exp_outputs: list[str] = []
        for ok_k in ("expected_outputs", "outputs", "required_outputs"):
            if isinstance(entry_obj.get(ok_k), list):
                for p_s in entry_obj[ok_k]:
                    if isinstance(p_s, str) and p_s.strip():
                        child_exp_outputs.append(p_s.strip())
                        all_req_outputs.append(p_s.strip())

        t_path = _resolve_transcript_path(brain_path, cid)
        written_by_child: list[Path] = []
        child_written_paths[cid] = written_by_child

        if t_path is None:
            if child_state_meta in {"running", "working", "in_progress", "pending"}:
                add_error(
                    "WAVE_STILL_RUNNING",
                    f"Child {cid!r} is still {child_state_meta} (transcript not finalized).",
                    child_id=cid,
                )
            else:
                add_error(
                    "SILENT_CHILD_DROP",
                    f"Child {cid!r} transcript.jsonl is missing under {brain_path / cid}.",
                    child_id=cid,
                    reason="missing_transcript",
                )
            child_reports.append({"id": cid, "transcript_found": False, "sent_to_caller": False})
            continue

        steps: list[dict[str, Any]] = []
        for line_no, raw_line in enumerate(
            t_path.read_text(encoding="utf-8-sig", errors="replace").splitlines(), start=1
        ):
            s_line = raw_line.strip()
            if not s_line:
                continue
            try:
                parsed_step = json.loads(s_line)
                if isinstance(parsed_step, dict):
                    steps.append(parsed_step)
            except json.JSONDecodeError:
                add_error(
                    "CORRUPT_CHILD_TRANSCRIPT",
                    f"Child {cid!r} transcript.jsonl has invalid JSON on line {line_no}.",
                    child_id=cid,
                )

        still_running = child_state_meta in {"running", "working", "in_progress", "pending"}
        if not steps:
            still_running = True
        else:
            last_step = steps[-1]
            last_status = str(last_step.get("status", "") or "").strip().upper()
            last_type = str(last_step.get("type", "") or "").strip().upper()
            last_source = str(last_step.get("source", "") or "").strip().upper()
            if last_status in {"RUNNING", "IN_PROGRESS", "PENDING", "STREAMING"}:
                still_running = True
            elif last_type in {"TOOL_RESULT", "FUNCTION_RESPONSE"} or last_source == "TOOL":
                still_running = True

        sent_to_caller = False
        has_persona_refusal = False
        has_malformed_fence = False

        for step in steps:
            step_model = str(step.get("model", "") or "").strip()
            if step_model and "flash" in step_model.lower():
                add_error(
                    "FLASH_MODEL_LEAK",
                    f"Child {cid!r} executed step on forbidden flash model {step_model!r}.",
                    child_id=cid,
                    model=step_model,
                )
            content_s = str(step.get("content", "") or "")
            if content_s:
                if _PERSONA_REFUSAL_RE.search(content_s):
                    has_persona_refusal = True
                if _MALFORMED_SEND_FENCE_RE.search(content_s):
                    has_malformed_fence = True

            for tc_name, tc_args in _iter_transcript_tool_calls(step):
                if tc_name == "send_message":
                    recip = str(tc_args.get("Recipient", tc_args.get("recipient", "")) or "").strip()
                    msg_body = str(tc_args.get("Message", tc_args.get("message", "")) or "").strip()
                    if msg_body and (caller_id is None or recip == caller_id):
                        sent_to_caller = True
                elif tc_name in {"write_file", "edit_file"}:
                    raw_wp = tc_args.get("Path", tc_args.get("path"))
                    if isinstance(raw_wp, str) and raw_wp.strip():
                        written_by_child.append(Path(raw_wp.strip()))
                elif tc_name in {"invoke_subagent", "delegate_task"}:
                    inv_model = str(tc_args.get("Model", tc_args.get("model", "")) or "").strip()
                    if not inv_model and isinstance(tc_args.get("target"), dict):
                        inv_model = str(tc_args["target"].get("model", "") or "").strip()
                    if inv_model and "flash" in inv_model.lower():
                        add_error(
                            "FLASH_MODEL_LEAK",
                            f"Child {cid!r} invoked {tc_name} with forbidden flash model {inv_model!r}.",
                            child_id=cid,
                            model=inv_model,
                        )

        if still_running:
            add_error(
                "WAVE_STILL_RUNNING",
                f"Child {cid!r} is still mid-turn in transcript.jsonl; wait for wave barrier before synthesis.",
                child_id=cid,
            )
        elif not sent_to_caller or has_persona_refusal:
            drop_reason = (
                "persona_refusal"
                if has_persona_refusal
                else ("malformed_tool_fence" if has_malformed_fence else "missing_send_message")
            )
            add_error(
                "SILENT_CHILD_DROP",
                f"Child {cid!r} terminated without relaying valid send_message to caller (reason={drop_reason}).",
                child_id=cid,
                reason=drop_reason,
            )

        child_scratch_dir = (brain_path / cid / "scratch").resolve()
        for exp_out in child_exp_outputs:
            exp_p = Path(exp_out)
            if exp_p.is_file() and exp_p.stat().st_size > 0:
                continue
            miswritten_match: Path | None = None
            for wp in written_by_child:
                if wp.name == exp_p.name:
                    try:
                        wp.resolve().relative_to(child_scratch_dir)
                        miswritten_match = wp
                        break
                    except ValueError:
                        pass
            if miswritten_match is None and child_scratch_dir.is_dir():
                for cand_f in child_scratch_dir.rglob(exp_p.name):
                    if cand_f.is_file():
                        miswritten_match = cand_f
                        break
            if miswritten_match is not None:
                add_error(
                    "CROSS_BRAIN_OUTPUT_MISWRITE",
                    f"Child {cid!r} wrote {str(miswritten_match)!r} under its own scratch directory instead of assigned target {exp_out!r}.",
                    child_id=cid,
                    expected_path=exp_out,
                    actual_path=str(miswritten_match),
                )

        child_reports.append(
            {
                "id": cid,
                "transcript_found": True,
                "step_count": len(steps),
                "still_running": still_running,
                "sent_to_caller": sent_to_caller,
                "written_files": [str(p) for p in written_by_child],
            }
        )

    # Inspect parent transcript if available for flash leaks and manage_subagents kill_all/kill
    parent_t_path = parent_transcript_override
    if parent_t_path is None and caller_id:
        parent_t_path = _resolve_transcript_path(brain_path, caller_id)
    reaped_ids_in_parent: set[str] = set()
    parent_killed_all = False
    if parent_t_path is not None and parent_t_path.is_file():
        for raw_pline in parent_t_path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            if not raw_pline.strip():
                continue
            try:
                p_step = json.loads(raw_pline)
            except json.JSONDecodeError:
                continue
            if not isinstance(p_step, dict):
                continue
            for tc_name, tc_args in _iter_transcript_tool_calls(p_step):
                if tc_name in {"invoke_subagent", "delegate_task"}:
                    inv_m = str(tc_args.get("Model", tc_args.get("model", "")) or "").strip()
                    if not inv_m and isinstance(tc_args.get("target"), dict):
                        inv_m = str(tc_args["target"].get("model", "") or "").strip()
                    if inv_m and "flash" in inv_m.lower():
                        add_error(
                            "FLASH_MODEL_LEAK",
                            f"Parent caller invoked {tc_name} with forbidden flash model {inv_m!r}.",
                            model=inv_m,
                        )
                elif tc_name == "manage_subagents":
                    act = str(tc_args.get("Action", tc_args.get("action", "")) or "").strip().lower()
                    if act == "kill_all":
                        parent_killed_all = True
                    elif act == "kill":
                        cids_arg = tc_args.get("ConversationIds", tc_args.get("conversationIds", []))
                        if isinstance(cids_arg, list):
                            for k_cid in cids_arg:
                                if isinstance(_unwrap_transcript_arg(k_cid), str):
                                    reaped_ids_in_parent.add(str(_unwrap_transcript_arg(k_cid)).strip())

    verified_outputs: dict[str, dict[str, Any]] = {}
    seen_req: set[str] = set()
    for req_out in all_req_outputs:
        if req_out in seen_req:
            continue
        seen_req.add(req_out)
        rp = Path(req_out)
        if rp.is_file() and rp.stat().st_size > 0:
            verified_outputs[req_out] = {
                "size_bytes": rp.stat().st_size,
                "sha256": _sha256_file(rp),
            }
            continue
        miswrite_hit: tuple[str, Path] | None = None
        for cid in child_ids_all:
            c_scratch = (brain_path / cid / "scratch").resolve()
            for wp in child_written_paths.get(cid, ()):
                if wp.name == rp.name:
                    try:
                        wp.resolve().relative_to(c_scratch)
                        miswrite_hit = (cid, wp)
                        break
                    except ValueError:
                        pass
            if miswrite_hit is None and c_scratch.is_dir():
                for cf in c_scratch.rglob(rp.name):
                    if cf.is_file():
                        miswrite_hit = (cid, cf)
                        break
            if miswrite_hit is not None:
                break
        if miswrite_hit is not None:
            m_cid, m_path = miswrite_hit
            if not any(
                d.get("code") == "CROSS_BRAIN_OUTPUT_MISWRITE" and d.get("expected_path") == req_out
                for d in diagnostics
            ):
                add_error(
                    "CROSS_BRAIN_OUTPUT_MISWRITE",
                    f"Required output {req_out!r} is missing/empty while child {m_cid!r} wrote {str(m_path)!r} inside its own brain scratch directory.",
                    child_id=m_cid,
                    expected_path=req_out,
                    actual_path=str(m_path),
                )
        else:
            add_error(
                "MISSING_REQUIRED_OUTPUT",
                f"Required wave output {req_out!r} is missing or 0 bytes.",
                expected_path=req_out,
            )

    if wrapper_req_killed and child_ids_all:
        reaped_ok = (
            wrapper_killed
            or all_children_marked_killed
            or parent_killed_all
            or all(cid in reaped_ids_in_parent for cid in child_ids_all)
        )
        if not reaped_ok:
            unreaped = [cid for cid in child_ids_all if cid not in reaped_ids_in_parent]
            add_error(
                "UNREAPED_SUBAGENTS",
                f"Wave requires subagent cleanup (--require-killed), but children {unreaped} have not been terminated via manage_subagents kill/kill_all.",
                unreaped_children=unreaped,
            )

    eff_recursive_tree = bool(
        recursive_tree
        or (isinstance(wave_data, dict) and wave_data.get("recursive_tree") is True)
    )
    tree_extra: dict[str, Any] = {}
    if eff_recursive_tree and child_ids_all:
        eff_max_relay = (
            max_relay_chars
            if (isinstance(max_relay_chars, int) and not isinstance(max_relay_chars, bool) and max_relay_chars > 0)
            else 2400
        )
        tree_res = recursive_swarm.harvest_subagent_tree(
            child_ids_all,
            brain_path,
            require_killed=wrapper_req_killed,
            max_relay_chars=eff_max_relay,
        )
        tree_extra = {
            "recursive_tree": True,
            "visited_cids": tree_res.get("visited_cids", []),
            "nodes": tree_res.get("nodes", {}),
            "max_depth_observed": tree_res.get("max_depth_observed", 0),
            "total_nodes": tree_res.get("node_count", len(tree_res.get("visited_cids", []))),
        }
        for t_err in tree_res.get("errors", []):
            if t_err not in errors:
                errors.append(t_err)

    ok = len(errors) == 0
    result_payload: dict[str, Any] = {
        "ok": ok,
        "valid": ok,
        "subcommand": "harvest-wave",
        "child_count": len(child_ids_all),
        "children": child_reports,
        "verified_outputs": verified_outputs,
        **tree_extra,
        "errors": errors,
        "warnings": warnings,
        "diagnostics": diagnostics,
    }
    if receipt_out is not None:
        rcpt_path = Path(receipt_out)
        rcpt_path.parent.mkdir(parents=True, exist_ok=True)
        ts_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        rcpt_core = {
            "gate": "harvest-wave",
            "ok": ok,
            "exit_code": 0 if ok else 1,
            "brain_root": str(brain_path),
            "children_checked": child_ids_all,
            "verified_outputs": verified_outputs,
            "timestamp_utc": ts_utc,
        }
        rcpt_digest = hashlib.sha256(
            json.dumps(rcpt_core, sort_keys=True).encode("utf-8")
        ).hexdigest()
        rcpt_full = {**rcpt_core, "receipt_sha256": rcpt_digest}
        rcpt_path.write_text(json.dumps(rcpt_full, indent=2) + "\n", encoding="utf-8")
        result_payload["receipt_path"] = str(rcpt_path)
        result_payload["receipt_sha256"] = rcpt_digest
    return result_payload


def _build_collab_line(
    cfg: dict[str, Any],
    peers: Sequence[str],
    collab_dir: str | None,
) -> tuple[list[str], str | None, str]:
    cfg_peers = cfg.get("peers")
    raw_peers = peers or (cfg_peers if isinstance(cfg_peers, (list, tuple)) else ())
    peer_list = [s for p in raw_peers if (s := str(p).strip())]
    raw_collab_dir = collab_dir if collab_dir is not None else cfg.get("collab_dir")
    eff_collab_dir = raw_collab_dir.strip() if isinstance(raw_collab_dir, str) else ""
    eff_collab = eff_collab_dir or None
    collab_bits = ([f"peers={', '.join(peer_list)}"] if peer_list else []) + (
        [f"collab_dir={eff_collab}"] if eff_collab else []
    )
    collab_line = (
        f"Peer collaboration ({'; '.join(collab_bits)}): coordinate cross-slice "
        "contracts/blockers via send_message, t3_thread_send, or collab_dir while keeping owned_writes disjoint."
        if collab_bits
        else ""
    )
    return peer_list, eff_collab, collab_line


def _build_brief_extras(
    eff_role: str,
    cfg: dict[str, Any],
    thermo_l5: bool,
    peers: Sequence[str],
    collab_dir: str | None,
) -> tuple[bool, bool, str, list[str], str | None, str]:
    eff_role_norm = eff_role.replace("_", "-")
    is_skeptic_role = bool(EXEMPT_L5_SKEPTIC_RE.search(eff_role_norm))
    use_thermo_clause = bool(
        thermo_l5 or cfg.get("thermo_l5", False) or _THERMO_SKEPTIC_ROLE_RE.search(eff_role_norm)
    )
    thermo_clause = (
        str(thermo_l5_audit.build_thermo_l5_brief_clause(eff_role) or "").strip()
        if use_thermo_clause
        else ""
    )
    peer_list, eff_collab_dir, collab_line = _build_collab_line(cfg, peers, collab_dir)
    return is_skeptic_role, use_thermo_clause, thermo_clause, peer_list, eff_collab_dir, collab_line


def compile_brief_data(
    spec: dict[str, Any] | None = None,
    *,
    role: str | None = None,
    task_summary: str | None = None,
    write_files: Sequence[str] = (),
    read_files: Sequence[str] = (),
    verify_cmd: str | None = None,
    skills_dir: Path | str | None = None,
    recipient: str | None = None,
    depth: int = 1,
    max_tokens: int = 450,
    thermo_l5: bool = False,
    peers: Sequence[str] = (),
    collab_dir: str | None = None,
    subcommand_label: str = "compile-brief",
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    diagnostics: list[dict[str, Any]] = []
    cfg = dict(spec) if isinstance(spec, dict) else {}

    eff_role = str(role or cfg.get("role", cfg.get("zerg_role", "implementation")) or "implementation").strip()
    eff_depth = cfg.get("depth", depth)
    if not is_strict_int(eff_depth) or eff_depth < 1:
        errors.append(f"[INVALID_DEPTH] Brief depth must be a positive integer >= 1 (got {eff_depth!r}).")
        eff_depth = 1
    if not is_strict_int(max_tokens) or max_tokens < 80:
        errors.append(f"[INVALID_MAX_TOKENS] max_tokens must be an integer >= 80 (got {max_tokens!r}).")
        max_tokens = 450

    base_skills = (
        Path(skills_dir)
        if skills_dir is not None
        else (
            Path(cfg["skills_dir"])
            if isinstance(cfg.get("skills_dir"), str) and cfg["skills_dir"].strip()
            else (Path.home() / ".agents" / "skills")
        )
    )
    base_skills_posix = base_skills.as_posix().rstrip("/")
    if not (base_skills_posix.startswith("/") or re.match(r"^[A-Za-z]:/", base_skills_posix)):
        base_skills_posix = "/" + base_skills_posix.lstrip("./")
    zerg_md = f"{base_skills_posix}/zerg/SKILL.md"
    rel_md = f"{base_skills_posix}/relentless-goal/SKILL.md"

    w_list: list[str] = [x for x in write_files if isinstance(x, str) and x.strip()]
    r_list: list[str] = [x for x in read_files if isinstance(x, str) and x.strip()]
    if isinstance(cfg.get("files"), dict):
        for wk in ("create", "modify"):
            for p in cfg["files"].get(wk, []) or []:
                if isinstance(p, str) and p.strip() and p not in w_list:
                    w_list.append(p.strip())
        for p in cfg["files"].get("read", []) or []:
            if isinstance(p, str) and p.strip() and p not in r_list:
                r_list.append(p.strip())
    elif isinstance(cfg.get("write_files"), list) and not w_list:
        w_list = [p.strip() for p in cfg["write_files"] if isinstance(p, str) and p.strip()]
    if isinstance(cfg.get("read_files"), list) and not r_list:
        r_list = [p.strip() for p in cfg["read_files"] if isinstance(p, str) and p.strip()]

    raw_summary = (
        task_summary
        or cfg.get("task")
        or cfg.get("context")
        or cfg.get("title")
        or "Deliver verified slice within assigned write fence."
    )
    clean_summary = " ".join(str(raw_summary).split())
    if any(delim in clean_summary for delim in RAW_TRANSPORT_DELIMITERS):
        errors.append("[RAW_TRANSPORT_TAG_IN_PROMPT] Task summary contains forbidden raw transport delimiter tag.")

    eff_ver = str(
        verify_cmd
        or (
            cfg.get("verification", {}).get("command")
            if isinstance(cfg.get("verification"), dict)
            else cfg.get("verify_cmd")
        )
        or "python -I -B -m unittest"
    ).strip()
    eff_recip = str(recipient or cfg.get("recipient", cfg.get("caller_id", "<caller-id>"))).strip()

    (
        is_skeptic_role,
        use_thermo_clause,
        thermo_clause,
        peer_list,
        eff_collab_dir,
        collab_line,
    ) = _build_brief_extras(eff_role, cfg, thermo_l5, peers, collab_dir)
    if is_skeptic_role:
        w_list = []
    role_hdr_extra = "\n## Role: L5 Blind Skeptic" if is_skeptic_role else ""

    def _render_with_budget(sum_limit: int, file_limit: int) -> str:
        s_txt = clean_summary if len(clean_summary) <= sum_limit else clean_summary[: max(24, sum_limit - 3)] + "..."
        w_txt = ", ".join(w_list[:file_limit]) if w_list else "[] (read-only)"
        if len(w_list) > file_limit:
            w_txt += f" (+{len(w_list) - file_limit} more)"
        r_txt = ", ".join(r_list[:file_limit]) if r_list else "assigned slice inputs"
        if len(r_list) > file_limit:
            r_txt += f" (+{len(r_list) - file_limit} more)"
        z1 = (
            "## INHERITED MODE: FULL ZERG COOK MODE (ACTIVE)"
            f"{role_hdr_extra}\n"
            f"## Zone 1: Role Contract ({eff_role}, depth={eff_depth})\n"
            f"Before starting, call read_file on {zerg_md} and {rel_md} "
            "(honor <SUBAGENT-STOP>; normal case prose; no flash or low-thought models)."
        )
        z2 = (
            "## Zone 2: Slice Inputs\n"
            f"- Objective: {s_txt}\n"
            f"- Write fence: {w_txt}\n"
            f"- Read scope: {r_txt}"
        )
        z3 = (
            "## Zone 3: Exit Checklist\n"
            f"1. Edit only write-fence paths; run `{eff_ver}` (`PYTHONDONTWRITEBYTECODE=1 python -I -B`) with 0 failures and 0 hygiene hazards.\n"
            f"2. Call `send_message` (`Recipient: \"{eff_recip}\"`, <1,200 chars) with exact paths and test counts."
        )
        extra_lines = [ln for ln in (thermo_clause, collab_line) if ln]
        if extra_lines:
            return f"{z1}\n\n{z2}\n\n{z3}\n" + "\n".join(extra_lines) + "\n"
        return f"{z1}\n\n{z2}\n\n{z3}\n"

    brief_text = _render_with_budget(260, 6)
    for s_lim, f_lim in ((180, 4), (110, 3), (60, 2), (48, 1)):
        if estimate_prompt_tokens(brief_text) < max_tokens:
            break
        brief_text = _render_with_budget(s_lim, f_lim)

    est_toks = estimate_prompt_tokens(brief_text)
    if est_toks >= max_tokens:
        errors.append(
            f"[BRIEF_TOKEN_BUDGET_EXCEEDED] Compiled brief is {est_toks} tokens (must be < {max_tokens} tokens)."
        )

    ok = len(errors) == 0
    out_payload: dict[str, Any] = {
        "ok": ok,
        "valid": ok,
        "subcommand": subcommand_label,
        "role": eff_role,
        "depth": eff_depth,
        "thermo_l5": use_thermo_clause,
        "estimated_tokens": est_toks,
        "max_tokens": max_tokens,
        "char_count": len(brief_text),
        "zones": ["zone_1_role_contract", "zone_2_slice_inputs", "zone_3_exit_checklist"],
        "brief": brief_text,
        "errors": errors,
        "warnings": warnings,
        "diagnostics": diagnostics,
    }
    if peer_list:
        out_payload["peers"] = peer_list
    if eff_collab_dir:
        out_payload["collab_dir"] = eff_collab_dir
    return out_payload


def _scan_markdown_skill_doc(
    md_path: Path,
    rel_label: str,
    *,
    check_bullet_len: bool,
    max_bullet_chars: int = 420,
) -> list[tuple[str, str, int]]:
    issues: list[tuple[str, str, int]] = []
    raw_lines = md_path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    in_frontmatter = False
    in_fence = False
    fence_marker = ""
    fence_context_prohibited = False

    for idx, line in enumerate(raw_lines):
        lineno = idx + 1
        stripped = line.strip()
        if idx == 0 and stripped == "---":
            in_frontmatter = True
            continue
        if in_frontmatter:
            if stripped == "---":
                in_frontmatter = False
            continue

        m_fence = re.match(r"^(`{3,}|~{3,})", stripped)
        if m_fence:
            tok = m_fence.group(1)
            if not in_fence:
                in_fence = True
                fence_marker = tok[0] * len(tok)
                prev_window = " ".join(
                    raw_lines[k].strip() for k in range(max(0, idx - 3), idx) if raw_lines[k].strip()
                )
                fence_context_prohibited = bool(_SKILL_PROHIBITION_RE.search(prev_window))
            elif stripped.startswith(fence_marker):
                in_fence = False
                fence_marker = ""
                fence_context_prohibited = False
            continue

        line_prohibited = bool(_SKILL_PROHIBITION_RE.search(line)) or (
            in_fence and fence_context_prohibited
        )
        if _DEPRECATED_BANNER_HEADING_RE.match(line) or _DEPRECATED_BANNER_INLINE_RE.search(line):
            if not line_prohibited:
                issues.append(
                    (
                        "DEPRECATED_KICKOFF_BANNER",
                        f"{rel_label}:{lineno} contains unbanned deprecated startup banner instruction/snippet.",
                        lineno,
                    )
                )

        if _FLASH_MODEL_REF_RE.search(line) or _FLASH_SCOUT_ALLOW_RE.search(line):
            if not line_prohibited:
                issues.append(
                    (
                        "UNBANNED_FLASH_PERMISSION",
                        f"{rel_label}:{lineno} permits or examples forbidden *flash* model without an explicit ban.",
                        lineno,
                    )
                )

        if check_bullet_len and not in_fence:
            m_bul = _MD_BULLET_RE.match(line)
            if m_bul and len(stripped) > max_bullet_chars:
                issues.append(
                    (
                        "OVERSIZED_SKILL_BULLET",
                        f"{rel_label}:{lineno} bullet length is {len(stripped)} chars (> {max_bullet_chars} char limit).",
                        lineno,
                    )
                )
    return issues


def lint_skills_dir(
    skills_dir: Path | str,
    *,
    max_ref_bytes: int = 38 * 1024,
    max_bullet_chars: int = 420,
    strict_ecosystem: bool = False,
    mit_public_stage: bool = False,
    require_openai_yaml: bool = False,
    before_source: Path | str | None = None,
    after_source: Path | str | None = None,
    only_skills: Sequence[str] | None = None,
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    diagnostics: list[dict[str, Any]] = []

    def add_error(code: str, message: str, **meta: Any) -> None:
        errors.append(f"[{code}] {message}")
        diagnostics.append({"severity": "error", "code": code, "message": message, **meta})

    root = Path(skills_dir).resolve()
    if not root.is_dir():
        add_error("INVALID_SKILLS_DIR", f"Skills directory does not exist: {skills_dir}")
        return {
            "ok": False,
            "valid": False,
            "subcommand": "skill-lint",
            "skills_checked": 0,
            "errors": errors,
            "warnings": warnings,
            "diagnostics": diagnostics,
        }

    eff_before_source = before_source
    eff_after_source = after_source
    if (before_source is None) != (after_source is None):
        add_error(
            "INVALID_ARG",
            "Both --before-source and --after-source must be provided together.",
        )
        eff_before_source = None
        eff_after_source = None
    elif before_source is not None and after_source is not None:
        def _read_source_arg(val: str | Path, flag_name: str) -> str | None:
            if isinstance(val, Path):
                raw_s = str(val)
                if not raw_s.strip() or "\n" in raw_s or "\r" in raw_s:
                    add_error("FILE_NOT_FOUND", f"{flag_name} file not found: {val}")
                    return None
                try:
                    if val.is_file():
                        return val.read_text(encoding="utf-8", errors="replace")
                except (OSError, ValueError):
                    pass
                add_error("FILE_NOT_FOUND", f"{flag_name} file not found: {val}")
                return None
            return str(val)

        eff_before_source = _read_source_arg(before_source, "--before-source")
        eff_after_source = _read_source_arg(after_source, "--after-source")

    use_eco = bool(
        strict_ecosystem
        or mit_public_stage
        or require_openai_yaml
        or (eff_before_source is not None and eff_after_source is not None)
    )
    eco_violations: list[dict[str, Any]] = []
    eco_codes: list[str] = []
    if use_eco:
        eco_res = ecosystem_skill_lint.audit_skill_ecosystem(
            root,
            is_mit_public_stage=mit_public_stage,
            require_openai_yaml=require_openai_yaml,
            before_source=eff_before_source,
            after_source=eff_after_source,
            only_skills=only_skills,
        )
        eco_violations = eco_res.get("violations", [])
        raw_eco_codes = eco_res.get("violation_codes", [])
        eco_codes = []
        for c_raw in raw_eco_codes:
            c_str = str(c_raw).strip()
            if c_str and c_str not in eco_codes:
                eco_codes.append(c_str)
            c_unbr = c_str.strip("[]")
            if c_unbr and c_unbr not in eco_codes:
                eco_codes.append(c_unbr)
        for v_item in eco_violations:
            diagnostics.append({"severity": "error", **v_item})
            v_code = str(v_item.get("code", "")).strip()
            v_msg = str(v_item.get("message", "")).strip()
            v_err = v_msg if (v_code and v_code in v_msg) else f"{v_code} {v_msg}".strip()
            if v_err and v_err not in errors:
                errors.append(v_err)
        for e_str in eco_res.get("errors", []):
            if e_str not in errors:
                errors.append(e_str)

    if (root / "SKILL.md").is_file() or (root / "SKILL.md").is_symlink():
        skill_dirs = [root]
    else:
        scan_root = (root / "skills") if ((root / "skills").is_dir() and not (root / "skills").is_symlink() and not ((root / "skills") / "SKILL.md").is_file()) else root
        skill_dirs = [
            d
            for d in sorted(scan_root.iterdir())
            if (d.is_dir() or d.is_symlink())
            and not d.name.startswith(".")
            and (
                d.is_symlink()
                or (d / "SKILL.md").is_file()
                or (d / "SKILL.md").is_symlink()
                or (d / "references").is_dir()
                or (d / "agents").is_dir()
            )
        ]

    if only_skills:
        allow_set = {s.strip() for s in only_skills if isinstance(s, str) and s.strip()}
        if allow_set:
            skill_dirs = [d for d in skill_dirs if d.name in allow_set]
    if not skill_dirs and not errors:
        add_error("NO_SKILLS_FOUND", f"No skill directories found under {root}.")
        return {
            "ok": False,
            "valid": False,
            "subcommand": "skill-lint",
            "skills_checked": 0,
            "errors": errors,
            "warnings": warnings,
            "diagnostics": diagnostics,
        }

    readme_cands = [root / "README.md"]
    if root.name == "skills" and (root.parent / "README.md").is_file():
        readme_cands.append(root.parent / "README.md")
    for top_readme in readme_cands:
        if top_readme.is_file() and root not in skill_dirs:
            for code, msg, lno in _scan_markdown_skill_doc(
                top_readme, "README.md", check_bullet_len=False, max_bullet_chars=max_bullet_chars
            ):
                add_error(code, msg, file="README.md", line=lno)

    for sdir in skill_dirs:
        if sdir.is_symlink():
            continue
        sname = sdir.name
        skill_md = sdir / "SKILL.md"
        scripts_dir = sdir / "scripts"
        openai_yaml = sdir / "agents" / "openai.yaml"

        if not skill_md.is_file():
            if not use_eco:
                add_error("MISSING_SKILL_MD", f"{sname}: missing required 'SKILL.md'.", skill=sname)
        else:
            rel_sk = skill_md.relative_to(root).as_posix() if skill_md != root / "SKILL.md" else "SKILL.md"
            for code, msg, lno in _scan_markdown_skill_doc(
                skill_md, rel_sk, check_bullet_len=True, max_bullet_chars=max_bullet_chars
            ):
                add_error(code, msg, skill=sname, file=rel_sk, line=lno)

        enforce_pkg_dirs = (not use_eco) or (sname in {"zerg", "relentless-goal"}) or require_openai_yaml
        if enforce_pkg_dirs:
            if not scripts_dir.is_dir() and not use_eco:
                add_error(
                    "MISSING_SKILL_SCRIPTS_DIR",
                    f"{sname}: missing required 'scripts/' directory.",
                    skill=sname,
                )
            if not openai_yaml.is_file() and not use_eco:
                add_error(
                    "MISSING_OPENAI_YAML",
                    f"{sname}: missing required 'agents/openai.yaml' metadata file.",
                    skill=sname,
                )

        refs_dir = sdir / "references"
        if refs_dir.is_dir():
            for rfile in sorted(refs_dir.rglob("*")):
                if not rfile.is_file():
                    continue
                rel_rf = rfile.relative_to(root).as_posix()
                fsize = rfile.stat().st_size
                if fsize > max_ref_bytes:
                    add_error(
                        "OVERSIZED_REFERENCE_FILE",
                        f"{rel_rf}: reference file size {fsize} bytes exceeds {max_ref_bytes} bytes (38 KB) limit.",
                        skill=sname,
                        file=rel_rf,
                        size_bytes=fsize,
                    )
                if rfile.suffix.lower() == ".md":
                    for code, msg, lno in _scan_markdown_skill_doc(
                        rfile, rel_rf, check_bullet_len=False, max_bullet_chars=max_bullet_chars
                    ):
                        add_error(code, msg, skill=sname, file=rel_rf, line=lno)

    ok = len(errors) == 0
    res_sl: dict[str, Any] = {
        "ok": ok,
        "valid": ok,
        "subcommand": "skill-lint",
        "skills_checked": len(skill_dirs),
        "errors": errors,
        "warnings": warnings,
        "diagnostics": diagnostics,
    }
    if use_eco:
        res_sl["strict_ecosystem"] = True
        res_sl["mit_public_stage"] = bool(mit_public_stage)
        res_sl["violations"] = eco_violations
        res_sl["violation_codes"] = eco_codes
    return res_sl


def validate_scout_brief_data(data: Any, *, max_tokens: int = 600) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    diagnostics: list[dict[str, Any]] = []

    def add_err(code: str, msg: str) -> None:
        errors.append(f"[{code}] {msg}")
        diagnostics.append({"severity": "error", "code": code, "message": msg})

    if not is_strict_int(max_tokens) or max_tokens < 50:
        add_err("INVALID_MAX_TOKENS", f"'max_tokens' must be an integer >= 50 (got {max_tokens!r}).")
        eff_max = 600
    else:
        eff_max = max_tokens

    if not isinstance(data, dict):
        add_err("INVALID_SCOUT_BRIEF", "ScoutBrief payload must be a JSON object.")
        return {
            "ok": False,
            "valid": False,
            "subcommand": "scout-brief",
            "token_estimate": 0,
            "max_tokens": eff_max,
            "errors": errors,
            "warnings": warnings,
            "diagnostics": diagnostics,
        }

    serialized = json.dumps(data, ensure_ascii=False)
    token_est = max(len(serialized.split()), (len(serialized) + 3) // 4)
    if token_est > eff_max:
        add_err(
            "SCOUT_BRIEF_TOKEN_OVERFLOW",
            f"ScoutBrief estimated token count {token_est} exceeds limit {eff_max}.",
        )

    write_hits: list[str] = []
    for wk in ("owned_writes", "write_files", "writes", "modified_files"):
        wval = data.get(wk)
        if isinstance(wval, list):
            write_hits.extend(str(x) for x in wval if str(x).strip())
        elif isinstance(wval, str) and wval.strip():
            write_hits.append(wval.strip())
    files_obj = data.get("files")
    if isinstance(files_obj, dict):
        for fkey in ("create", "modify"):
            fval = files_obj.get(fkey)
            if isinstance(fval, list):
                write_hits.extend(str(x) for x in fval if str(x).strip())
    if write_hits:
        add_err(
            "SCOUT_WRITE_VIOLATION",
            f"Read-only ScoutBrief must not declare write targets: {write_hits[:5]}.",
        )

    grounding_keys = (
        "findings",
        "invariants",
        "root_causes",
        "schema_keys",
        "metric_keys",
        "anchors",
        "files_read",
        "summary",
    )
    if not any(bool(data.get(gk)) for gk in grounding_keys):
        add_err(
            "EMPTY_SCOUT_BRIEF",
            f"ScoutBrief must populate at least one grounding key in {grounding_keys}.",
        )

    ok = len(errors) == 0
    return {
        "ok": ok,
        "valid": ok,
        "subcommand": "scout-brief",
        "token_estimate": token_est,
        "max_tokens": eff_max,
        "errors": errors,
        "warnings": warnings,
        "diagnostics": diagnostics,
    }


def build_arg_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        default=argparse.SUPPRESS,
        help="Emit structured JSON validation report.",
    )

    parser = argparse.ArgumentParser(
        prog="zerg_validate",
        description="Deterministic validator for ZERG task graphs, delegations, orphan modules, and git worktrees.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        default=False,
        help="Emit structured JSON validation report.",
    )

    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    p_graph = subparsers.add_parser(
        "graph",
        parents=[common],
        help="Validate a ZERG task_graph.json specification.",
    )
    p_graph.add_argument("task_graph", help="Path to task_graph.json.")
    p_graph.add_argument(
        "--cook-mode",
        action="store_true",
        default=False,
        help="Enforce active Full Zerg Cook Mode width and anti-serialization invariants on the task graph.",
    )
    p_graph.add_argument(
        "--min-fanout",
        dest="min_fanout",
        default=None,
        help="Require at least N parallel tasks in the widest parallel wave.",
    )
    p_graph.add_argument("--backlog", type=Path, default=None, help="Optional goal.json path.")
    p_graph.add_argument(
        "--strict",
        action="store_true",
        default=False,
        help="Enforce strict coupled-pipeline anti-shattering and fanout checks.",
    )

    p_deleg = subparsers.add_parser(
        "delegation",
        parents=[common],
        help="Validate one or a list of T3 delegate_task JSON payloads.",
    )
    p_deleg.add_argument("payloads", help="Path to payloads.json.")
    p_deleg.add_argument(
        "--quality-mode",
        action="store_true",
        default=False,
        help="Enforce active quality_mode checks against low thought_level and flash models on non-research roles.",
    )
    p_deleg.add_argument(
        "--cook-mode",
        action="store_true",
        default=False,
        help="Enforce active Full Zerg Cook Mode inheritance, model quality, and depth invariants.",
    )
    p_deleg.add_argument(
        "--min-fanout",
        dest="min_fanout",
        default=None,
        help="Require at least N parallel delegation payloads (unless len==1 is an exempt unified step).",
    )
    p_deleg.add_argument(
        "--max-depth",
        dest="max_depth",
        default=None,
        help="Maximum allowed recursive swarm depth (>=1 uncapped; default 32 on CLI when unspecified).",
    )
    p_deleg.add_argument(
        "--allow-frontier-models",
        dest="allow_frontier_models",
        action="store_true",
        default=False,
        help="Allow explicit non-emulated_antigravity frontier providers/models (flash and gemini-auto remain hard-banned).",
    )
    p_deleg.add_argument(
        "--free-disk-gb",
        dest="free_disk_gb",
        type=float,
        default=None,
        help="Optional free disk space in GB for automatic shared-isolation fallback when owned_writes are pairwise-disjoint.",
    )
    p_deleg.add_argument("--fast", dest="speed_sensitive", action="store_true", default=False, help="Speed-sensitive wave: default to gemini-4-neon (xhigh) and block gemini-4-carbon.")
    p_deleg.add_argument("--latency-critical", dest="latency_critical", action="store_true", default=False, help="Simple/latency-critical wave: require gemini-4-hydrogen (xhigh).")
    p_deleg.add_argument("--allow-argon", dest="allow_argon", action="store_true", default=False, help="Explicit user opt-in for gemini-4-argon.")
    p_deleg.add_argument("--backlog", type=Path, default=None, help="Optional goal.json path.")
    p_deleg.add_argument(
        "--min-disk-gb",
        dest="min_disk_gb",
        type=float,
        default=12.0,
        help="Minimum free disk space in GB before falling back to shared isolation (default: 12.0).",
    )

    p_orphans = subparsers.add_parser(
        "orphans",
        parents=[common],
        help="Detect non-test, non-__init__, non-entrypoint orphan modules and unwired assets under --src.",
    )
    p_orphans.add_argument("--root", required=True, help="Project root directory.")
    p_orphans.add_argument(
        "--src", required=True, help="Source subdirectory (relative to --root or absolute)."
    )
    p_orphans.add_argument(
        "--entry",
        action="extend",
        nargs="+",
        default=[],
        help="Entrypoint relative paths to exclude from orphan reporting.",
    )
    p_orphans.add_argument(
        "--fail-on-empty",
        action="store_true",
        default=False,
        help="Fail with exit code 1 when 0 candidate production modules are scanned under --src.",
    )
    p_orphans.add_argument(
        "--cook-mode",
        action="store_true",
        default=False,
        help="Enforce strict Cook Mode orphan checks (implies --fail-on-empty).",
    )
    p_orphans.add_argument(
        "--include-test-roots",
        action="store_true",
        default=False,
        help="Include test files as reachability roots.",
    )
    p_orphans.add_argument(
        "--asset-dirs",
        action="extend",
        nargs="+",
        default=[],
        help="Asset directories to audit for unwired assets, non-PBR glTF materials, and duplicate keybinds.",
    )
    p_orphans.add_argument(
        "--require-pbr",
        action="store_true",
        default=False,
        help="Require metallicRoughness/normal PBR properties on .gltf/.glb assets.",
    )

    p_wt = subparsers.add_parser(
        "worktree-plan",
        parents=[common],
        help="Inspect git status --porcelain (read-only) and emit a safe git worktree staging plan.",
    )
    p_wt.add_argument("--repo", required=True, help="Git repository directory.")
    p_wt.add_argument("--feature", required=True, help="Feature slug.")
    p_wt.add_argument(
        "--fail-on-dirty",
        action="store_true",
        default=False,
        help="Return exit code 1 if uncommitted/untracked files are present.",
    )
    p_wt.add_argument(
        "--workers",
        default=None,
        help="Optional worker pathspecs JSON string or path to JSON file.",
    )
    p_wt.add_argument(
        "--min-disk-gb",
        dest="min_disk_gb",
        type=float,
        default=12.0,
        help="Minimum free disk space in GB required for worktree clones (default: 12.0).",
    )
    p_wt.add_argument(
        "--free-disk-gb",
        dest="free_disk_gb",
        type=float,
        default=None,
        help="Override detected free disk space in GB.",
    )

    p_sym = subparsers.add_parser(
        "symbol-contract",
        parents=[common],
        help="Verify Python and TypeScript/JavaScript exported symbols and callable signatures against a contract JSON or baseline seed.",
    )
    p_sym.add_argument(
        "pos_target",
        nargs="?",
        default=None,
        help="Target file or workspace directory to validate (if --target is omitted).",
    )
    p_sym.add_argument(
        "--target",
        "--root",
        dest="opt_target",
        default=None,
        help="Target file or workspace directory to validate (--root alias supported).",
    )
    p_sym.add_argument(
        "--contract",
        default=None,
        help="Path to contract specification JSON file.",
    )
    p_sym.add_argument(
        "--baseline",
        default=None,
        help="Path to baseline seed file or directory from which public symbols and signatures are extracted.",
    )
    p_sym.add_argument(
        "--strict-signatures",
        dest="strict_signatures",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Enforce parameter arity, parameter names, keyword-only args, and sync/async kind (default: True).",
    )

    for route_cmd in ("route-plan", "coupling-audit"):
        p_route = subparsers.add_parser(
            route_cmd,
            parents=[common],
            help="Analyze task/file coupling and recommend Lane 0 (inline), Lane 1 (read-many-write-one), or Lane 2 (parallel swarm/tournament).",
        )
        p_route.add_argument(
            "spec_path",
            help="Path to task-graph.json, delegation payloads, or coupling spec JSON.",
        )
        p_route.add_argument(
            "--cook-mode",
            action="store_true",
            default=False,
            help="Enforce Full Zerg Cook Mode 'better safe than suboptimal' routing gates.",
        )
        p_route.add_argument(
            "--strict",
            action="store_true",
            default=False,
            help="Fail with exit code 1 on over-shattered coupled pipelines or suboptimal solo shortcuts.",
        )
        p_route.add_argument(
            "--strict-k-cap",
            dest="strict_k_cap",
            action="store_true",
            default=False,
            help="Escalate K>=8 EXCESSIVE_TOURNAMENT_WIDTH from advisory warning to hard error.",
        )
        p_route.add_argument(
            "--repo",
            default=None,
            help="Optional repository directory for real Python/TS/JS AST import coupling scan (rho_ast).",
        )
        p_route.add_argument(
            "--free-disk-gb",
            dest="free_disk_gb",
            type=float,
            default=None,
            help="Optional free disk space in GB for automatic shared-isolation fallback.",
        )
        p_route.add_argument("--fast", dest="speed_sensitive", action="store_true", default=False, help="Speed-sensitive routing (gemini-4-neon xhigh, forbid carbon).")
        p_route.add_argument("--latency-critical", dest="latency_critical", action="store_true", default=False, help="Latency-critical routing (gemini-4-hydrogen xhigh).")
        p_route.add_argument("--backlog", type=Path, default=None, help="Optional goal.json path.")
        p_route.add_argument(
            "--min-disk-gb",
            dest="min_disk_gb",
            type=float,
            default=12.0,
            help="Minimum free disk space in GB before shared-isolation fallback (default: 12.0).",
        )

    p_st = subparsers.add_parser(
        "score-tournament",
        parents=[common],
        help="Score and rank K isolated tournament candidates with SHA-256 harness checks and AST cross-pollination.",
    )
    p_st.add_argument("candidates_json", help="Path to candidates.json specification.")
    p_st.add_argument("--baseline-dir", default=None, help="Optional baseline directory for SHA-256 immutable harness verification.")
    p_st.add_argument("--run-tests", action="store_true", default=False, help="Run parity_test_cmd live in each candidate workspace.")
    p_st.add_argument("--timeout", type=float, default=20.0, help="Per-candidate test timeout in seconds (default: 20.0).")

    p_hyg = subparsers.add_parser(
        "code-hygiene",
        parents=[common],
        help="Scan Python source files for silent exception swallowing, bool-unsafe isinstance(x, int), stubs, and unresolved markers.",
    )
    p_hyg.add_argument("target", help="Python file or directory to scan.")
    p_hyg.add_argument("--include-tests", action="store_true", default=False, help="Include test files in directory scans.")
    p_hyg.add_argument("--ignore-rule", action="append", default=[], help="Rule code to ignore (repeatable).")
    p_hyg.add_argument("--no-fail-on-todo", action="store_true", default=False, help="Ignore unresolved marker comments.")

    p_hw = subparsers.add_parser(
        "harvest-wave",
        parents=[common],
        help="Inspect child transcript.jsonl logs to verify wave completion, send_message relay, output paths, model hygiene, and reaping.",
    )
    p_hw.add_argument("wave_json", help="Path to wave.json child specification.")
    p_hw.add_argument("--brain-root", required=True, help="Root brain directory containing <cid>/.system_generated/logs/transcript.jsonl.")
    p_hw.add_argument("--require-outputs", action="extend", nargs="+", default=[], help="Required non-empty output file paths.")
    p_hw.add_argument("--require-killed", action="store_true", default=False, help="Require proof that wave subagents were reaped via manage_subagents.")
    p_hw.add_argument("--receipt-out", default=None, help="Optional path to write SHA-256 harvest gate receipt JSON.")
    p_hw.add_argument("--recursive-tree", action="store_true", default=False, help="Traverse Depth 1..5 subagent transcript tree via BFS.")
    p_hw.add_argument("--max-relay-chars", type=int, default=2400, help="Maximum allowed upward send_message relay length (default: 2400).")

    for brief_cmd in ("compile-brief", "render-brief"):
        p_br = subparsers.add_parser(
            brief_cmd,
            parents=[common],
            help="Compile a <450-token 3-zone attention-sandwich subagent brief with <SUBAGENT-STOP>.",
        )
        p_br.add_argument("spec_pos", nargs="?", default=None, help="Optional path to task/brief spec JSON.")
        p_br.add_argument("--spec", dest="spec_opt", default=None, help="Optional path to task/brief spec JSON.")
        p_br.add_argument("--role", default=None, help="Subagent role (e.g. implementation, research, l5-skeptic).")
        p_br.add_argument("--task", dest="task_summary", default=None, help="Concise slice objective.")
        p_br.add_argument("--write", action="extend", nargs="+", default=[], help="Write-fenced file paths.")
        p_br.add_argument("--read", action="extend", nargs="+", default=[], help="Read-scoped file paths.")
        p_br.add_argument("--verify-cmd", default=None, help="Verification command for Zone 3.")
        p_br.add_argument("--skills-dir", default=None, help="Absolute skills root containing zerg/SKILL.md and relentless-goal/SKILL.md.")
        p_br.add_argument("--recipient", default=None, help="Caller conversation ID for send_message.")
        p_br.add_argument("--depth", type=int, default=1, help="Subagent depth (>= 1).")
        p_br.add_argument("--max-tokens", type=int, default=450, help="Strict upper token bound (default: 450).")
        p_br.add_argument("--thermo-l5", action="store_true", default=False, help="Append thermo-nuclear L5 skeptic audit clause to the compiled brief.")
        p_br.add_argument("--peers", action="extend", nargs="+", default=[], help="Peer worker IDs/links for direct subagent collaboration.")
        p_br.add_argument("--collab-dir", default=None, help="Shared scratch/collab blackboard path.")
        p_br.add_argument("-o", "--out", default=None, help="Optional output file path for rendered brief.")

    p_sl = subparsers.add_parser(
        "skill-lint",
        parents=[common],
        help="Lint skill directories for deprecated kickoff banners, unbanned flash scout rules, >38KB refs, >420-char bullets, and ecosystem hygiene.",
    )
    p_sl.add_argument("skills_dir", help="Path to skills root directory or single skill directory.")
    p_sl.add_argument("--strict-ecosystem", action="store_true", default=False, help="Run strict v3.8 ecosystem skill lint checks.")
    p_sl.add_argument("--mit-public-stage", action="store_true", default=False, help="Reject GPL/AGPL/LGPL skills in MIT public staging.")
    p_sl.add_argument("--require-openai-yaml", action="store_true", default=False, help="Require valid agents/openai.yaml in each skill.")
    p_sl.add_argument("--before-source", default=None, help="Optional baseline file for protected marker diffing.")
    p_sl.add_argument("--after-source", default=None, help="Optional updated file for protected marker diffing.")
    p_sl.add_argument("--skill", dest="skill_filter", action="append", default=[], help="Optional skill folder name filter (repeatable).")

    p_sc = subparsers.add_parser(
        "stub-contract",
        parents=[common],
        help="Run pre-L2 and post-L2 cross-task stub and behavioral contract checks.",
    )
    p_sc.add_argument("pos_target", nargs="?", default=None, help="Optional target directory or file.")
    p_sc.add_argument("--task-graph", type=Path, default=None, help="Path to task-graph.json.")
    p_sc.add_argument("--contract-manifest", "--contract", dest="contract_manifest", type=Path, default=None, help="Path to contract-manifest.json.")
    p_sc.add_argument("--phase", choices=("pre-l2", "post-l2"), default="post-l2", help="Validation phase.")
    p_sc.add_argument("--root", type=Path, default=Path("."), help="Repository root directory.")
    p_sc.add_argument("--target", nargs="*", default=None, help="Target file(s) or directory(s) to scan.")
    p_sc.add_argument("--conformance-cmd", action="append", default=[], help="Executable conformance test command.")
    p_sc.add_argument("--lock-manifest", type=Path, default=None, help="Write locked SHA-256 digest manifest.")
    p_sc.add_argument("--timeout", type=float, default=30.0, help="Conformance test timeout in seconds.")

    for mcp_cmd in ("mcp-audit", "audit-mcp-transcript"):
        p_mcp = subparsers.add_parser(
            mcp_cmd,
            parents=[common],
            help="Audit transcript.jsonl to verify read_file on MCP tool schema and instructions before call_mcp_tool.",
        )
        p_mcp.add_argument("transcript", help="Path to transcript.jsonl.")
        p_mcp.add_argument("--mcp-root", default=None, help="Root directory containing <ServerName>/<ToolName>.json schemas.")

    for lat_cmd in ("lattice-check", "recursive-hierarchy"):
        p_lat = subparsers.add_parser(
            lat_cmd,
            parents=[common],
            help="Validate Depth 1..5 recursive swarm hierarchy, write-subset containment, and node cap.",
        )
        p_lat.add_argument("spec_json", help="Path to recursive swarm hierarchy JSON spec.")
        p_lat.add_argument("--max-depth", type=int, default=32, help="Configured max depth (default: 32; 0 = uncapped).")
        p_lat.add_argument("--hard-cap-depth", type=int, default=0, help="Optional hard cap depth (0 = uncapped, default: 0).")
        p_lat.add_argument("--max-tree-nodes", type=int, default=None, help="Optional maximum total nodes across tree (default: uncapped / None).")

    p_sb = subparsers.add_parser(
        "scout-brief",
        parents=[common],
        help="Validate a read-only ScoutBrief JSON contract (token budget, zero writes, and grounding keys).",
    )
    p_sb.add_argument("scout_brief_json", help="Path to ScoutBrief JSON file.")
    p_sb.add_argument("--max-tokens", type=int, default=600, help="Maximum allowed token estimate (default: 600).")

    settle_guard.register_settle_subparsers(subparsers, parents=[common], for_cook_audit=False)
    backlog_guard.register_backlog_subparsers(subparsers, parents=[common], for_cook_audit=False)
    p_l0 = subparsers.add_parser("l0-plan", parents=[common], help="Evaluate >=1%% L0 prior-art research gate and local-only tool/skill matcher.")
    p_l0.add_argument("plan_path", nargs="?", default=None, help="Path to L0 plan or goal JSON.")
    p_l0.add_argument("--repo", default=None, help="Repo root for resolving prior_art_refs.")
    p_l0.add_argument("--skills-dir", default=None, help="Local skills dir (default ~/.agents/skills).")
    p_l0.add_argument("--mcp-dir", default=None, help="Local MCP dir.")
    p_l0.add_argument("--task", default=None, help="Task text for local tool matching.")

    thermo_l5_audit.register_thermo_subparsers(subparsers, parents=[common], for_cook_audit=False)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    as_json = bool(getattr(args, "json_output", False))

    if args.subcommand == "graph":
        parsed_g_mf: int | None = None
        if args.min_fanout is not None:
            raw_gmf = str(args.min_fanout).strip()
            if not re.fullmatch(r"[+-]?\d+", raw_gmf) or int(raw_gmf) < 1:
                return _emit_result(
                    {
                        "ok": False,
                        "valid": False,
                        "subcommand": "graph",
                        "errors": [
                            f"[INVALID_MIN_FANOUT] '--min-fanout' must be an integer >= 1 (got {args.min_fanout!r})."
                        ],
                        "warnings": [],
                        "diagnostics": [],
                    },
                    as_json=as_json,
                )
            parsed_g_mf = int(raw_gmf)
        data, load_err = _load_json_file(args.task_graph, "graph")
        if load_err is not None:
            return _emit_result(load_err, as_json=as_json)
        res = validate_graph_data(
            data,
            force_cook_mode=args.cook_mode,
            min_fanout=parsed_g_mf,
            strict=bool(args.strict),
        )
        if args.backlog is not None:
            bg_g = backlog_guard.check_backlog(args.backlog, task_graph_source=data, cook_mode=bool(args.cook_mode))
            if not bg_g["ok"]:
                res["errors"].extend(bg_g["errors"])
                res["ok"] = res["valid"] = False
        return _emit_result(res, as_json=as_json)

    if args.subcommand == "delegation":
        parsed_min_fanout: int | None = None
        if args.min_fanout is not None:
            raw_mf_str = str(args.min_fanout).strip()
            if re.fullmatch(r"[+-]?\d+", raw_mf_str):
                parsed_min_fanout = int(raw_mf_str)
            else:
                return _emit_result(
                    {
                        "ok": False,
                        "valid": False,
                        "subcommand": "delegation",
                        "payload_count": 0,
                        "errors": [
                            f"[INVALID_MIN_FANOUT] '--min-fanout' must be an integer >= 1 (got {args.min_fanout!r})."
                        ],
                        "warnings": [],
                        "diagnostics": [],
                    },
                    as_json=as_json,
                )
            if parsed_min_fanout < 1:
                return _emit_result(
                    {
                        "ok": False,
                        "valid": False,
                        "subcommand": "delegation",
                        "payload_count": 0,
                        "errors": [
                            f"[INVALID_MIN_FANOUT] '--min-fanout' must be >= 1 (got {parsed_min_fanout})."
                        ],
                        "warnings": [],
                        "diagnostics": [],
                    },
                    as_json=as_json,
                )
        parsed_max_depth: int | None = None
        if args.max_depth is not None:
            raw_md_str = str(args.max_depth).strip()
            if not re.fullmatch(r"[+-]?\d+", raw_md_str) or int(raw_md_str) < 1:
                return _emit_result(
                    {
                        "ok": False,
                        "valid": False,
                        "subcommand": "delegation",
                        "payload_count": 0,
                        "errors": [
                            f"[INVALID_MAX_DEPTH] '--max-depth' must be an integer >= 1 (got {args.max_depth!r})."
                        ],
                        "warnings": [],
                        "diagnostics": [],
                    },
                    as_json=as_json,
                )
            parsed_max_depth = int(raw_md_str)
        data, load_err = _load_json_file(args.payloads, "delegation")
        if load_err is not None:
            return _emit_result(load_err, as_json=as_json)
        if parsed_max_depth is None and not (isinstance(data, dict) and "max_depth" in data):
            parsed_max_depth = 32
        res = validate_delegation_data(
            data,
            force_quality_mode=args.quality_mode,
            force_cook_mode=args.cook_mode,
            min_fanout=parsed_min_fanout,
            max_depth=parsed_max_depth,
            free_disk_gb=args.free_disk_gb,
            min_disk_gb=args.min_disk_gb,
            allow_frontier_models=bool(args.allow_frontier_models),
            speed_sensitive=bool(args.speed_sensitive),
            latency_critical=bool(args.latency_critical),
            allow_argon=bool(args.allow_argon),
        )
        if args.backlog is not None:
            bg_d = backlog_guard.check_backlog(args.backlog, wave_source=data, cook_mode=bool(args.cook_mode))
            if not bg_d["ok"]:
                res["errors"].extend(bg_d["errors"])
                res["ok"] = res["valid"] = False
        return _emit_result(res, as_json=as_json)

    if args.subcommand == "orphans":
        res = find_orphan_modules(
            Path(args.root),
            args.src,
            entrypoints=list(args.entry or []),
            fail_on_empty=bool(args.fail_on_empty or args.cook_mode),
            include_test_roots=bool(args.include_test_roots),
            asset_dirs=list(args.asset_dirs or []),
            require_pbr=bool(args.require_pbr),
        )
        return _emit_result(res, as_json=as_json)

    if args.subcommand == "worktree-plan":
        res = build_worktree_plan(
            Path(args.repo),
            args.feature,
            fail_on_dirty=args.fail_on_dirty,
            workers=args.workers,
            min_disk_gb=args.min_disk_gb,
            free_disk_gb=args.free_disk_gb,
        )
        return _emit_result(res, as_json=as_json)

    if args.subcommand == "symbol-contract":
        target_val = args.opt_target or args.pos_target
        if not target_val:
            return _emit_result(
                {
                    "ok": False,
                    "valid": False,
                    "subcommand": "symbol-contract",
                    "checked_modules": 0,
                    "checked_symbols": 0,
                    "missing_symbols": [],
                    "signature_mismatches": [],
                    "errors": [
                        "[MISSING_CONTRACT_MODULE] Must specify a target file or directory via --target <path> or positional argument."
                    ],
                    "warnings": [],
                },
                as_json=as_json,
            )
        res = validate_symbol_contract(
            Path(target_val),
            contract=args.contract,
            baseline=args.baseline,
            strict_signatures=bool(args.strict_signatures),
        )
        return _emit_result(res, as_json=as_json)

    if args.subcommand in ("route-plan", "coupling-audit"):
        data, load_err = _load_json_file(args.spec_path, args.subcommand)
        if load_err is not None:
            return _emit_result(load_err, as_json=as_json)
        res = analyze_route_plan(
            data,
            force_cook_mode=args.cook_mode,
            strict=args.strict,
            strict_k_cap=bool(args.strict_k_cap),
            repo_dir=Path(args.repo) if args.repo else None,
            subcommand_label=args.subcommand,
            free_disk_gb=args.free_disk_gb,
            min_disk_gb=args.min_disk_gb,
            speed_sensitive=bool(args.speed_sensitive),
            latency_critical=bool(args.latency_critical),
        )
        return _emit_result(res, as_json=as_json)

    if args.subcommand == "score-tournament":
        data, load_err = _load_json_file(args.candidates_json, "score-tournament")
        if load_err is not None:
            return _emit_result(load_err, as_json=as_json)
        res = score_tournament_data(
            data,
            spec_base_dir=Path(args.candidates_json).resolve().parent,
            baseline_dir_override=Path(args.baseline_dir) if args.baseline_dir else None,
            run_tests=bool(args.run_tests),
            timeout=float(args.timeout),
        )
        return _emit_result(res, as_json=as_json)

    if args.subcommand == "code-hygiene":
        res = audit_code_hygiene(
            Path(args.target),
            include_tests=bool(args.include_tests),
            ignore_rules=list(args.ignore_rule or []),
            fail_on_todo=not bool(args.no_fail_on_todo),
        )
        return _emit_result(res, as_json=as_json)

    if args.subcommand == "harvest-wave":
        data, load_err = _load_json_file(args.wave_json, "harvest-wave")
        if load_err is not None:
            return _emit_result(load_err, as_json=as_json)
        res = harvest_wave_data(
            data,
            brain_root=Path(args.brain_root),
            require_outputs=list(args.require_outputs or []),
            require_killed=bool(args.require_killed),
            receipt_out=Path(args.receipt_out) if args.receipt_out else None,
            recursive_tree=bool(args.recursive_tree),
            max_relay_chars=int(args.max_relay_chars),
        )
        return _emit_result(res, as_json=as_json)

    if args.subcommand in ("compile-brief", "render-brief"):
        spec_file = args.spec_opt or args.spec_pos
        spec_obj: dict[str, Any] | None = None
        if spec_file is not None:
            loaded, load_err = _load_json_file(spec_file, args.subcommand)
            if load_err is not None:
                return _emit_result(load_err, as_json=as_json)
            if not isinstance(loaded, dict):
                return _emit_result(
                    {
                        "ok": False,
                        "valid": False,
                        "subcommand": args.subcommand,
                        "errors": ["[INVALID_BRIEF_SPEC] Brief spec JSON must be an object."],
                        "warnings": [],
                    },
                    as_json=as_json,
                )
            spec_obj = loaded
        res = compile_brief_data(
            spec_obj,
            role=args.role,
            task_summary=args.task_summary,
            write_files=list(args.write or []),
            read_files=list(args.read or []),
            verify_cmd=args.verify_cmd,
            skills_dir=Path(args.skills_dir) if args.skills_dir else None,
            recipient=args.recipient,
            depth=int(args.depth),
            max_tokens=int(args.max_tokens),
            thermo_l5=bool(args.thermo_l5),
            peers=list(args.peers or ()),
            collab_dir=args.collab_dir,
            subcommand_label=args.subcommand,
        )
        if args.out and res["ok"]:
            out_p = Path(args.out)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(res["brief"], encoding="utf-8")
            res["out_path"] = str(out_p)
        if not as_json and res["ok"]:
            print(res["brief"], end="")
            return 0
        return _emit_result(res, as_json=as_json)

    if args.subcommand == "skill-lint":
        res = lint_skills_dir(
            Path(args.skills_dir),
            strict_ecosystem=bool(args.strict_ecosystem),
            mit_public_stage=bool(args.mit_public_stage),
            require_openai_yaml=bool(args.require_openai_yaml),
            before_source=Path(args.before_source) if args.before_source is not None else None,
            after_source=Path(args.after_source) if args.after_source is not None else None,
            only_skills=list(args.skill_filter or []),
        )
        return _emit_result(res, as_json=as_json)

    if args.subcommand == "stub-contract":
        targets = args.target if args.target is not None else ([args.pos_target] if args.pos_target else None)
        target_single = targets[0] if isinstance(targets, list) and len(targets) > 0 else None
        root_p = Path(args.pos_target) if (args.pos_target and args.target is None and Path(args.root) == Path(".")) else Path(args.root)
        sc_res = stub_contract.stub_contract_check(
            task_graph=args.task_graph if args.task_graph is not None else {},
            contract_manifest=args.contract_manifest if args.contract_manifest is not None else {},
            phase=args.phase,
            root_dir=root_p,
            target_path=target_single,
            conformance_cmd=args.conformance_cmd[0] if args.conformance_cmd else None,
            lock_manifest=bool(args.lock_manifest),
            timeout=args.timeout,
        )
        sc_ok = bool(sc_res.get("ok", sc_res.get("passed", len(sc_res.get("errors", [])) == 0)))
        sc_res["ok"] = sc_ok
        sc_res["valid"] = sc_ok
        sc_res["subcommand"] = "stub-contract"
        sc_res.setdefault("warnings", [])
        return _emit_result(sc_res, as_json=as_json)

    if args.subcommand in ("mcp-audit", "audit-mcp-transcript"):
        mcp_res = worktree_and_mcp_guard.audit_mcp_transcript_calls(
            args.transcript,
            mcp_root=args.mcp_root,
        )
        mcp_res["subcommand"] = args.subcommand
        return _emit_result(mcp_res, as_json=as_json)

    if args.subcommand in ("lattice-check", "recursive-hierarchy"):
        data, load_err = _load_json_file(args.spec_json, args.subcommand)
        if load_err is not None:
            return _emit_result(load_err, as_json=as_json)
        if isinstance(data, dict):
            data = dict(data)
            data.setdefault("max_depth", int(args.max_depth))
            if int(args.hard_cap_depth) != 0:
                data.setdefault("hard_cap_depth", int(args.hard_cap_depth))
            if args.max_tree_nodes is not None:
                data["max_tree_nodes"] = int(args.max_tree_nodes)
        lat_res = recursive_swarm.validate_recursive_swarm_hierarchy(
            data,
            default_max_depth=32,
            hard_cap_depth=(None if int(args.hard_cap_depth) == 0 else int(args.hard_cap_depth)),
            max_tree_nodes=args.max_tree_nodes,
        )
        out_lat: dict[str, Any] = {
            "ok": bool(lat_res.get("valid", False)),
            "valid": bool(lat_res.get("valid", False)),
            "subcommand": args.subcommand,
            **lat_res,
            "warnings": [],
        }
        return _emit_result(out_lat, as_json=as_json)

    if args.subcommand == "scout-brief":
        data, load_err = _load_json_file(args.scout_brief_json, "scout-brief")
        if load_err is not None:
            return _emit_result(load_err, as_json=as_json)
        sb_res = validate_scout_brief_data(data, max_tokens=args.max_tokens)
        return _emit_result(sb_res, as_json=as_json)

    if args.subcommand == "check-settle":
        tids = list(args.thread_ids) + list(args.thread_ids_opt)
        cs_res = settle_guard.check_settle_safety(
            tids,
            state_db=args.state_db,
            health_source=args.health_json,
            probe_live_connector=not bool(args.no_connector),
            require_connector=bool(args.require_connector),
            cids=list(args.cids or []),
            tags=list(args.tags or []),
            tool_call_ttl_s=float(args.tool_call_ttl_s),
            quiescence_s=float(args.quiescence_s),
        )
        return _emit_result(cs_res, as_json=as_json)

    if args.subcommand == "audit-settled":
        db_arg = args.state_db_opt if args.state_db_opt is not None else args.state_db_pos
        as_res = settle_guard.audit_settled_threads(
            state_db=db_arg,
            health_source=args.health_json,
            probe_live_connector=not bool(args.no_connector),
            require_connector=bool(args.require_connector),
            tool_call_ttl_s=float(args.tool_call_ttl_s),
        )
        return _emit_result(as_res, as_json=as_json)

    if args.subcommand == "l0-plan":
        if args.task and not args.plan_path:
            tm = l0_and_tools_guard.match_local_skills_and_mcp(args.task, skills_dir=args.skills_dir, mcp_dir=args.mcp_dir)
            return _emit_result({"ok": True, "valid": True, "subcommand": "l0-plan", **tm, "errors": [], "warnings": []}, as_json=as_json)
        if not args.plan_path:
            return _emit_result({"ok": False, "valid": False, "subcommand": "l0-plan", "errors": ["[MISSING_PLAN_PATH] Provide plan_path or --task."], "warnings": []}, as_json=as_json)
        pdata, perr = _load_json_file(args.plan_path, "l0-plan")
        if perr is not None:
            return _emit_result(perr, as_json=as_json)
        l0r = l0_and_tools_guard.evaluate_l0_research_gate(pdata, repo_root=args.repo, skills_dir=args.skills_dir, mcp_dir=args.mcp_dir)
        return _emit_result({"ok": l0r["passed"], "valid": l0r["passed"], "subcommand": "l0-plan", **l0r}, as_json=as_json)

    if args.subcommand in ("backlog-sync", "sync-backlog"):
        bs_res = backlog_guard.sync_backlog(
            args.goal_path, adds=list(args.adds or ()), priority=getattr(args, "priority", None),
            directives=list(getattr(args, "directives", None) or ()), reopens=list(args.reopens or ()),
            proves=list(args.proves or ()), cancels=list(args.cancels or ()), cancel_evidence=args.cancel_evidence,
            evidence_paths=list(args.evidence_paths or ()), depends_on=list(args.depends_on or ()),
            criteria_ids=list(getattr(args, "criteria_ids", None) or ()),
            requires_runtime=bool(args.requires_runtime), runtime_verified=bool(args.runtime_verified),
            l5_verified=bool(args.l5_verified), turn_index=args.turn_index, baseline_goal_path=args.baseline_goal,
            subcommand=args.subcommand,
        )
        return _emit_result(bs_res, as_json=as_json)

    if args.subcommand == "check-backlog":
        cb_res = backlog_guard.check_backlog(
            args.goal_path, baseline_goal_source=args.baseline_goal, task_graph_source=args.task_graph,
            wave_source=args.wave, require_complete=bool(args.require_complete),
            require_verification_lane=bool(args.require_verification_lane),
            require_runtime_verification=bool(args.require_runtime_verification),
            check_evidence_paths=bool(args.check_evidence_paths), cook_mode=bool(args.cook_mode),
        )
        return _emit_result(cb_res, as_json=as_json)

    if args.subcommand == "thermo-audit":
        return _emit_result(thermo_l5_audit.run_thermo_subcommand(args, for_cook_audit=False), as_json=as_json)

    return 1


if __name__ == "__main__":
    sys.exit(main())
