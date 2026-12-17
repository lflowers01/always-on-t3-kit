#!/usr/bin/env python3
"""Pre-L2 and Post-L2 executable contract stub validator (`stub-contract`).

Pure Python 3.10+ stdlib implementation designed for `zerg_validate.py stub-contract`.
Enforces:
  - `--phase pre-l2`: Python (`.py`/`.pyi`) and TypeScript (`.ts`/`.d.ts`) stub existence,
    clean AST/lexical parsing, isolated `python -I -B` runtime importability, typed callable
    checks, 100% `task-graph.json` cross-task edge coverage (`[UNCOVERED_DAG_EDGE_SYMBOL]`),
    and SHA-256 contract hash recording.
  - `--phase post-l2`: residual `Ellipsis` (`...`), `pass`, or `NotImplementedError` blocking
    in non-abstract target callables (`[RESIDUAL_STUB_UNIMPLEMENTED]`), AST signature
    compatibility against locked stubs (`[CONTRACT_SIGNATURE_MISMATCH]`), SHA-256 drift
    detection (`[STALE_CONTRACT_CONSUMER]`), and optional conformance execution mapping
    `[CONSUMER_PRECONDITION_FAIL]` vs `[PRODUCER_POSTCONDITION_FAIL]`.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import posixpath
import re
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any, Sequence

READONLY_ROLES = frozenset({"research", "review", "l5_skeptic", "skeptic"})
ABSTRACT_DECORATORS = frozenset(
    {
        "abstractmethod",
        "abstractclassmethod",
        "abstractstaticmethod",
        "abstractproperty",
        "overload",
    }
)
PROTOCOL_BASE_NAMES = frozenset({"Protocol"})
DATACLASS_DECORATORS = frozenset({"dataclass"})

_TS_DECL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("interface", re.compile(r"\b(?:export\s+)?(?:declare\s+)?interface\s+([A-Za-z_$][\w$]*)")),
    ("type", re.compile(r"\b(?:export\s+)?(?:declare\s+)?type\s+([A-Za-z_$][\w$]*)\s*(?:<[^>]*>)?\s*=")),
    ("class", re.compile(r"\b(?:export\s+)?(?:declare\s+)?(?:abstract\s+)?class\s+([A-Za-z_$][\w$]*)")),
    ("enum", re.compile(r"\b(?:export\s+)?(?:declare\s+)?(?:const\s+)?enum\s+([A-Za-z_$][\w$]*)")),
    ("function", re.compile(r"\b(?:export\s+)?(?:declare\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*(?:<[^>]*>)?\s*\(([^)]*)\)\s*(:\s*[^;{]+)?")),
    ("const", re.compile(r"\b(?:export\s+)?(?:declare\s+)?const\s+([A-Za-z_$][\w$]*)\s*:")),
)


def is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def normalize_rel_path(raw_path: str) -> str:
    cleaned = raw_path.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    if not cleaned:
        return ""
    normed = posixpath.normpath(cleaned)
    return "" if normed == "." else normed


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(65536):
            digest.update(chunk)
    return digest.hexdigest()


def _resolve_path(raw: str | Path, base_dir: Path) -> Path:
    p = Path(raw)
    return p.resolve() if p.is_absolute() else (base_dir / p).resolve()


def _run_isolated_cmd(cmd_str: str, cwd: Path, timeout: float = 20.0) -> tuple[int, str, str]:
    tokens = shlex.split(cmd_str, posix=(os.name != "nt"))
    if os.name == "nt":
        tokens = [
            t[1:-1] if len(t) >= 2 and ((t[0] == '"' and t[-1] == '"') or (t[0] == "'" and t[-1] == "'")) else t
            for t in tokens
        ]
    if not tokens:
        return -1, "", "Empty command"
    if tokens[0].lower() in ("python", "python3", "python.exe", "python3.exe"):
        rest = list(tokens[1:])
        while rest and rest[0] in ("-I", "-B", "-s", "-E"):
            rest = rest[1:]
        cwd_s = str(cwd)
        if len(rest) >= 2 and rest[0] == "-c":
            boot = f"import sys; sys.path.insert(0, {cwd_s!r}); {rest[1]}"
            exec_args = [sys.executable, "-I", "-B", "-c", boot] + rest[2:]
        elif len(rest) >= 2 and rest[0] == "-m":
            mod_name = rest[1]
            mod_argv = [mod_name] + rest[2:]
            boot = (
                f"import runpy, sys; sys.path.insert(0, {cwd_s!r}); "
                f"sys.argv = {mod_argv!r}; "
                f"runpy.run_module({mod_name!r}, run_name='__main__', alter_sys=True)"
            )
            exec_args = [sys.executable, "-I", "-B", "-c", boot]
        elif rest and not rest[0].startswith("-"):
            target_script = rest[0]
            boot = (
                f"import runpy, sys; sys.path.insert(0, {cwd_s!r}); "
                f"sys.argv = {rest!r}; "
                f"runpy.run_path({target_script!r}, run_name='__main__')"
            )
            exec_args = [sys.executable, "-I", "-B", "-c", boot]
        else:
            exec_args = [sys.executable, "-I", "-B"] + rest
    else:
        exec_args = tokens

    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONNOUSERSITE"] = "1"
    env["PYTHONHASHSEED"] = "0"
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
        return proc.returncode, proc.stdout, proc.stderr
    except subprocess.TimeoutExpired:
        return -1, "", f"Command timed out after {timeout:.1f}s"
    except OSError as exc:
        return -1, "", str(exc)


def _verify_python_importable(stub_path: Path, root_dir: Path, timeout: float = 15.0) -> tuple[bool, str]:
    harness = (
        "import importlib.util, sys\n"
        "root, target = sys.argv[1], sys.argv[2]\n"
        "sys.path.insert(0, root)\n"
        "spec = importlib.util.spec_from_file_location('_zerg_contract_stub', target)\n"
        "if spec is None or spec.loader is None:\n"
        "    raise ImportError(f'Cannot build spec for {target}')\n"
        "mod = importlib.util.module_from_spec(spec)\n"
        "sys.modules['_zerg_contract_stub'] = mod\n"
        "spec.loader.exec_module(mod)\n"
    )
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONNOUSERSITE"] = "1"
    env["PYTHONHASHSEED"] = "0"
    try:
        proc = subprocess.run(
            [sys.executable, "-I", "-B", "-c", harness, str(root_dir), str(stub_path)],
            cwd=str(root_dir),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=False,
            check=False,
        )
        if proc.returncode == 0:
            return True, ""
        detail = (proc.stderr or proc.stdout).strip().splitlines()
        tail = detail[-1] if detail else f"exit={proc.returncode}"
        return False, tail[:240]
    except subprocess.TimeoutExpired:
        return False, f"Import timed out after {timeout:.1f}s"
    except OSError as exc:
        return False, str(exc)


def _is_non_code_boundary_task(task: dict[str, Any]) -> bool:
    role = task.get("role")
    if isinstance(role, str) and role.strip().lower() in READONLY_ROLES:
        return True
    files = task.get("files")
    if isinstance(files, dict):
        creates = files.get("create", [])
        modifies = files.get("modify", [])
        has_no_writes = isinstance(creates, list) and isinstance(modifies, list) and not creates and not modifies
        level = task.get("level")
        phase = str(task.get("phase", "")).strip().lower()
        if has_no_writes and ((is_strict_int(level) and level >= 5) or phase in {"quality-wiring", "scout"}):
            return True
    return False


def extract_dag_edges(task_graph: Any) -> tuple[list[tuple[str, str]], list[str]]:
    if not isinstance(task_graph, dict):
        return [], ["[INVALID_TASK_GRAPH] task-graph root must be a JSON object."]
    raw_tasks = task_graph.get("tasks")
    if not isinstance(raw_tasks, list):
        return [], ["[INVALID_TASK_GRAPH] task-graph 'tasks' must be a list."]

    tasks_by_id: dict[str, dict[str, Any]] = {}
    errors: list[str] = []
    for idx, item in enumerate(raw_tasks):
        if not isinstance(item, dict):
            errors.append(f"[INVALID_TASK_GRAPH] Task at index {idx} must be an object.")
            continue
        tid = item.get("id")
        if not isinstance(tid, str) or not tid.strip():
            errors.append(f"[INVALID_TASK_GRAPH] Task at index {idx} is missing string 'id'.")
            continue
        tasks_by_id[tid] = item

    seen: set[tuple[str, str]] = set()
    edges: list[tuple[str, str]] = []

    def record_edge(prod: str, cons: str) -> None:
        if prod == cons or (prod, cons) in seen:
            return
        p_task = tasks_by_id.get(prod)
        c_task = tasks_by_id.get(cons)
        if p_task is not None and _is_non_code_boundary_task(p_task):
            return
        if c_task is not None and _is_non_code_boundary_task(c_task):
            return
        seen.add((prod, cons))
        edges.append((prod, cons))

    for tid, item in tasks_by_id.items():
        deps = item.get("dependencies", [])
        if isinstance(deps, list):
            for dep in deps:
                if isinstance(dep, str) and dep.strip():
                    record_edge(dep.strip(), tid)
        consumers = item.get("consumers", [])
        if isinstance(consumers, list):
            for cons in consumers:
                if isinstance(cons, str) and cons.strip():
                    record_edge(tid, cons.strip())

    return edges, errors


def _short_attr_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Call):
        return _short_attr_name(node.func)
    if isinstance(node, ast.Subscript):
        return _short_attr_name(node.value)
    return ""


def _normalize_annotation(node: ast.AST | None) -> str | None:
    if node is None:
        return None
    raw = ast.unparse(node).strip()
    if len(raw) >= 2 and raw[0] in ("'", '"') and raw[-1] == raw[0]:
        raw = raw[1:-1].strip()
    raw = re.sub(r"\b(?:typing|typing_extensions|collections\.abc)\.", "", raw)
    for old_t, new_t in (
        ("List[", "list["),
        ("Dict[", "dict["),
        ("Tuple[", "tuple["),
        ("Set[", "set["),
        ("FrozenSet[", "frozenset["),
        ("Type[", "type["),
    ):
        raw = raw.replace(old_t, new_t)
    m_opt = re.fullmatch(r"Optional\[([^\[\]]+)\]", raw)
    if m_opt:
        raw = f"{m_opt.group(1).strip()} | None"
    raw = re.sub(r"\s*\|\s*", " | ", raw)
    raw = re.sub(r"\s*,\s*", ", ", raw)
    if "[" not in raw and " | " in raw:
        raw = " | ".join(sorted(part.strip() for part in raw.split(" | ")))
    return raw


def _extract_callable_sig(
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    *,
    is_method: bool = False,
) -> dict[str, Any]:
    posonly = list(fn.args.posonlyargs)
    regular = list(fn.args.args)
    if is_method:
        if posonly and posonly[0].arg in ("self", "cls"):
            posonly = posonly[1:]
        elif regular and regular[0].arg in ("self", "cls"):
            regular = regular[1:]

    all_pos = posonly + regular
    num_defaults = len(fn.args.defaults)
    first_default_idx = len(all_pos) - num_defaults

    params: list[dict[str, Any]] = []
    missing_annotations = False
    for idx, arg in enumerate(all_pos):
        kind = "posonly" if idx < len(posonly) else "pos_or_kw"
        ann = _normalize_annotation(arg.annotation)
        if ann is None:
            missing_annotations = True
        params.append(
            {
                "name": arg.arg,
                "kind": kind,
                "has_default": idx >= first_default_idx,
                "annotation": ann,
            }
        )

    for kw_arg, kw_def in zip(fn.args.kwonlyargs, fn.args.kw_defaults):
        ann = _normalize_annotation(kw_arg.annotation)
        if ann is None:
            missing_annotations = True
        params.append(
            {
                "name": kw_arg.arg,
                "kind": "kwonly",
                "has_default": kw_def is not None,
                "annotation": ann,
            }
        )

    ret_ann = _normalize_annotation(fn.returns)
    if ret_ann is None and fn.name != "__init__":
        missing_annotations = True

    return {
        "name": fn.name,
        "is_async": isinstance(fn, ast.AsyncFunctionDef),
        "params": params,
        "has_vararg": fn.args.vararg is not None,
        "has_kwarg": fn.args.kwarg is not None,
        "returns": "None" if (ret_ann is None and fn.name == "__init__") else ret_ann,
        "fully_typed": not missing_annotations,
        "lineno": fn.lineno,
    }

def _is_abstract_callable(
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    enclosing_cls: ast.ClassDef | None = None,
) -> bool:
    for dec in fn.decorator_list:
        if _short_attr_name(dec) in ABSTRACT_DECORATORS:
            return True
    if enclosing_cls is not None:
        for base in enclosing_cls.bases:
            if _short_attr_name(base) in PROTOCOL_BASE_NAMES:
                return True
    return False


def _strip_docstring(stmts: list[ast.stmt]) -> list[ast.stmt]:
    if (
        stmts
        and isinstance(stmts[0], ast.Expr)
        and isinstance(stmts[0].value, ast.Constant)
        and isinstance(stmts[0].value.value, str)
    ):
        return stmts[1:]
    return stmts


def _iter_own_scope_stmts(stmts: list[ast.stmt]) -> list[ast.stmt]:
    out: list[ast.stmt] = []
    stack = list(reversed(stmts))
    while stack:
        cur = stack.pop()
        if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        out.append(cur)
        for child in reversed(list(ast.iter_child_nodes(cur))):
            if isinstance(child, ast.stmt) and not isinstance(
                child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
            ):
                stack.append(child)
            elif isinstance(child, (ast.ExceptHandler, ast.match_case)):
                for sub in reversed(child.body):
                    stack.append(sub)
    return out


def _find_residual_stub_reason(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> str | None:
    eff = _strip_docstring(fn.body)
    if eff and all(
        isinstance(s, ast.Pass)
        or (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant) and s.value.value is Ellipsis)
        for s in eff
    ):
        return "callable body consists solely of pass or Ellipsis (...)"

    for stmt in eff:
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and stmt.value.value is Ellipsis:
            return "callable contains residual Ellipsis (...) statement"

    for stmt in _iter_own_scope_stmts(eff):
        if isinstance(stmt, ast.Raise) and stmt.exc is not None:
            if _short_attr_name(stmt.exc) == "NotImplementedError":
                return "callable raises NotImplementedError"
    return None


def _compare_callable_sigs(
    stub_sig: dict[str, Any],
    impl_sig: dict[str, Any],
    symbol_label: str,
) -> list[str]:
    mismatches: list[str] = []
    if stub_sig["is_async"] != impl_sig["is_async"]:
        mismatches.append(
            f"{symbol_label}: async mismatch (stub async={stub_sig['is_async']}, impl async={impl_sig['is_async']})"
        )

    stub_pos = [p for p in stub_sig["params"] if p["kind"] in ("posonly", "pos_or_kw")]
    impl_pos = [p for p in impl_sig["params"] if p["kind"] in ("posonly", "pos_or_kw")]
    stub_kw = {p["name"]: p for p in stub_sig["params"] if p["kind"] == "kwonly"}
    impl_kw = {p["name"]: p for p in impl_sig["params"] if p["kind"] == "kwonly"}
    impl_pos_by_name = {p["name"]: p for p in impl_pos if p["kind"] == "pos_or_kw"}

    if len(impl_pos) < len(stub_pos) and not impl_sig["has_vararg"]:
        mismatches.append(
            f"{symbol_label}: expected at least {len(stub_pos)} positional parameter(s), got {len(impl_pos)}"
        )

    paired_count = min(len(stub_pos), len(impl_pos))
    for idx in range(paired_count):
        sp = stub_pos[idx]
        ip = impl_pos[idx]
        if sp["kind"] == "pos_or_kw":
            if ip["kind"] == "posonly":
                mismatches.append(f"{symbol_label}: parameter {sp['name']!r} became positional-only")
            elif sp["name"] != ip["name"]:
                mismatches.append(
                    f"{symbol_label}: parameter {idx + 1} renamed from {sp['name']!r} to {ip['name']!r}"
                )
        if sp["has_default"] and not ip["has_default"]:
            mismatches.append(f"{symbol_label}: optional parameter {sp['name']!r} lost its default value")
        if (
            sp["annotation"] is not None
            and ip["annotation"] is not None
            and sp["annotation"] != "Any"
            and sp["annotation"] != ip["annotation"]
        ):
            mismatches.append(
                f"{symbol_label}: parameter {sp['name']!r} annotation {ip['annotation']!r} != stub {sp['annotation']!r}"
            )

    for extra_p in impl_pos[len(stub_pos) :]:
        if not extra_p["has_default"]:
            mismatches.append(
                f"{symbol_label}: extra positional parameter {extra_p['name']!r} has no default value"
            )

    for kw_name, sp in stub_kw.items():
        ip = impl_kw.get(kw_name) or impl_pos_by_name.get(kw_name)
        if ip is None:
            if not impl_sig["has_kwarg"]:
                mismatches.append(f"{symbol_label}: missing keyword parameter {kw_name!r}")
            continue
        if sp["has_default"] and not ip["has_default"]:
            mismatches.append(f"{symbol_label}: optional keyword parameter {kw_name!r} lost its default value")
        if (
            sp["annotation"] is not None
            and ip["annotation"] is not None
            and sp["annotation"] != "Any"
            and sp["annotation"] != ip["annotation"]
        ):
            mismatches.append(
                f"{symbol_label}: keyword parameter {kw_name!r} annotation {ip['annotation']!r} != stub {sp['annotation']!r}"
            )

    stub_kw_names = set(stub_kw.keys()) | {p["name"] for p in stub_pos if p["kind"] == "pos_or_kw"}
    for kw_name, ip in impl_kw.items():
        if kw_name not in stub_kw_names and not ip["has_default"]:
            mismatches.append(f"{symbol_label}: extra required keyword-only parameter {kw_name!r}")

    s_ret = stub_sig["returns"]
    i_ret = impl_sig["returns"]
    if s_ret is not None and i_ret is not None and s_ret != "Any" and s_ret != i_ret:
        mismatches.append(f"{symbol_label}: return annotation {i_ret!r} != stub {s_ret!r}")

    return mismatches


def _inspect_python_stub(
    stub_path: Path,
    root_dir: Path,
    *,
    verify_import: bool = True,
    timeout: float = 15.0,
) -> dict[str, Any]:
    try:
        src = stub_path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        return {"ok": False, "error_code": "MISSING_CONTRACT_STUB", "error": str(exc), "symbols": {}}

    try:
        tree = ast.parse(src, filename=str(stub_path))
    except SyntaxError as exc:
        return {
            "ok": False,
            "error_code": "SYNTAX_ERROR_IN_STUB",
            "error": f"{stub_path.name}:L{exc.lineno}: {exc.msg}",
            "symbols": {},
        }

    symbols: dict[str, dict[str, Any]] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if any(_short_attr_name(d) == "overload" for d in node.decorator_list) and node.name in symbols:
                continue
            sig = _extract_callable_sig(node, is_method=False)
            symbols[node.name] = {"kind": "function", "sig": sig, "lineno": node.lineno}
        elif isinstance(node, ast.ClassDef):
            is_proto = any(_short_attr_name(b) in PROTOCOL_BASE_NAMES for b in node.bases)
            is_dc = any(_short_attr_name(d) in DATACLASS_DECORATORS for d in node.decorator_list)
            methods: dict[str, dict[str, Any]] = {}
            fields: dict[str, str | None] = {}
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    if any(_short_attr_name(d) == "overload" for d in item.decorator_list) and item.name in methods:
                        continue
                    methods[item.name] = _extract_callable_sig(item, is_method=True)
                elif isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                    fields[item.target.id] = _normalize_annotation(item.annotation)
            kind = "protocol" if is_proto else ("dataclass" if is_dc else "class")
            symbols[node.name] = {
                "kind": kind,
                "methods": methods,
                "fields": fields,
                "lineno": node.lineno,
            }
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            symbols[node.target.id] = {"kind": "type_alias", "lineno": node.lineno}
        elif isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name):
                    symbols[tgt.id] = {"kind": "type_alias", "lineno": node.lineno}
        elif hasattr(ast, "TypeAlias") and isinstance(node, getattr(ast, "TypeAlias")):
            t_name = getattr(node, "name", None)
            if isinstance(t_name, ast.Name):
                symbols[t_name.id] = {"kind": "type_alias", "lineno": node.lineno}

    if stub_path.suffix.lower() == ".py" and verify_import:
        imp_ok, imp_err = _verify_python_importable(stub_path, root_dir, timeout=timeout)
        if not imp_ok:
            return {
                "ok": False,
                "error_code": "UNIMPORTABLE_PYTHON_STUB",
                "error": f"{stub_path.name}: {imp_err}",
                "symbols": symbols,
            }

    return {"ok": True, "error_code": None, "error": "", "symbols": symbols}


def _strip_ts_comments_and_check_balance(src: str) -> tuple[bool, str, str]:
    cleaned: list[str] = []
    stack: list[tuple[str, int]] = []
    pairs = {")": "(", "}": "{", "]": "["}
    i, n, line = 0, len(src), 1
    while i < n:
        ch = src[i]
        nxt = src[i + 1] if i + 1 < n else ""
        if ch == "\n":
            line += 1
            cleaned.append("\n")
            i += 1
            continue
        if ch == "/" and nxt == "/":
            i += 2
            while i < n and src[i] != "\n":
                i += 1
            continue
        if ch == "/" and nxt == "*":
            start_line = line
            i += 2
            closed = False
            while i < n:
                if src[i] == "\n":
                    line += 1
                if src[i] == "*" and i + 1 < n and src[i + 1] == "/":
                    i += 2
                    closed = True
                    break
                i += 1
            if not closed:
                return False, f"Unterminated block comment starting at L{start_line}", ""
            cleaned.append(" ")
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            start_line = line
            i += 1
            closed = False
            while i < n:
                c2 = src[i]
                if c2 == "\\":
                    if i + 1 < n and src[i + 1] == "\n":
                        line += 1
                    i += 2
                    continue
                if c2 == "\n":
                    if quote != "`":
                        break
                    line += 1
                if c2 == quote:
                    i += 1
                    closed = True
                    break
                i += 1
            if not closed:
                return False, f"Unterminated string literal starting at L{start_line}", ""
            cleaned.append("''")
            continue
        if ch in ("(", "{", "["):
            stack.append((ch, line))
        elif ch in pairs:
            if not stack or stack[-1][0] != pairs[ch]:
                return False, f"Unmatched closing delimiter {ch!r} at L{line}", ""
            stack.pop()
        cleaned.append(ch)
        i += 1

    if stack:
        open_ch, open_line = stack[-1]
        return False, f"Unclosed delimiter {open_ch!r} opened at L{open_line}", ""
    return True, "", "".join(cleaned)


def _inspect_ts_stub(stub_path: Path) -> dict[str, Any]:
    try:
        src = stub_path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        return {"ok": False, "error_code": "MISSING_CONTRACT_STUB", "error": str(exc), "symbols": {}}

    bal_ok, bal_err, stripped = _strip_ts_comments_and_check_balance(src)
    if not bal_ok:
        return {
            "ok": False,
            "error_code": "SYNTAX_ERROR_IN_STUB",
            "error": f"{stub_path.name}: {bal_err}",
            "symbols": {},
        }

    symbols: dict[str, dict[str, Any]] = {}
    for kind, pattern in _TS_DECL_PATTERNS:
        for m in pattern.finditer(stripped):
            name = m.group(1)
            lineno = stripped.count("\n", 0, m.start()) + 1
            fully_typed = True
            if kind == "function":
                ret_group = m.group(3)
                if ret_group is None or not ret_group.strip():
                    fully_typed = False
            symbols[name] = {"kind": kind, "fully_typed": fully_typed, "lineno": lineno}
    return {"ok": True, "error_code": None, "error": "", "symbols": symbols}

def _inspect_target_file(target_path: Path) -> dict[str, Any]:
    try:
        src = target_path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        return {"ok": False, "error_code": "MISSING_TARGET_FILE", "error": str(exc)}

    suffix = target_path.suffix.lower()
    if suffix in (".ts", ".tsx"):
        bal_ok, bal_err, stripped = _strip_ts_comments_and_check_balance(src)
        if not bal_ok:
            return {
                "ok": False,
                "error_code": "SYNTAX_ERROR_IN_TARGET",
                "error": f"{target_path.name}: {bal_err}",
            }
        symbols: set[str] = set()
        for _, pat in _TS_DECL_PATTERNS:
            for m in pat.finditer(stripped):
                symbols.add(m.group(1))
        residual_stubs: list[dict[str, Any]] = []
        not_impl_re = re.compile(r"\bthrow\s+new\s+(?:Error\s*\(\s*['\"]NotImplemented|NotImplementedError)")
        for m in not_impl_re.finditer(stripped):
            lineno = stripped.count("\n", 0, m.start()) + 1
            residual_stubs.append(
                {
                    "symbol": target_path.name,
                    "lineno": lineno,
                    "reason": "throws NotImplementedError",
                    "file": target_path.name,
                }
            )
        return {
            "ok": True,
            "language": "typescript",
            "functions": {},
            "classes": {},
            "other_symbols": symbols,
            "imported_names": set(),
            "residual_stubs": residual_stubs,
        }

    try:
        tree = ast.parse(src, filename=str(target_path))
    except SyntaxError as exc:
        return {
            "ok": False,
            "error_code": "SYNTAX_ERROR_IN_TARGET",
            "error": f"{target_path.name}:L{exc.lineno}: {exc.msg}",
        }

    functions: dict[str, dict[str, Any]] = {}
    classes: dict[str, dict[str, Any]] = {}
    other_symbols: set[str] = set()
    imported_names: set[str] = set()
    residual_stubs = []

    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_names.add(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                imported_names.add(alias.asname or alias.name)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            is_ovl = any(_short_attr_name(d) == "overload" for d in node.decorator_list)
            if not (is_ovl and node.name in functions):
                functions[node.name] = _extract_callable_sig(node, is_method=False)
            if not _is_abstract_callable(node, None):
                reason = _find_residual_stub_reason(node)
                if reason is not None:
                    residual_stubs.append(
                        {
                            "symbol": node.name,
                            "lineno": node.lineno,
                            "reason": reason,
                            "file": target_path.name,
                        }
                    )
        elif isinstance(node, ast.ClassDef):
            bases = [_short_attr_name(b) for b in node.bases if _short_attr_name(b)]
            is_proto = any(b in PROTOCOL_BASE_NAMES for b in bases)
            methods: dict[str, dict[str, Any]] = {}
            fields: dict[str, str | None] = {}
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    is_ovl = any(_short_attr_name(d) == "overload" for d in item.decorator_list)
                    if not (is_ovl and item.name in methods):
                        methods[item.name] = _extract_callable_sig(item, is_method=True)
                    if not _is_abstract_callable(item, node):
                        reason = _find_residual_stub_reason(item)
                        if reason is not None:
                            residual_stubs.append(
                                {
                                    "symbol": f"{node.name}.{item.name}",
                                    "lineno": item.lineno,
                                    "reason": reason,
                                    "file": target_path.name,
                                }
                            )
                elif isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                    fields[item.target.id] = _normalize_annotation(item.annotation)
            classes[node.name] = {
                "is_protocol": is_proto,
                "bases": bases,
                "methods": methods,
                "fields": fields,
                "lineno": node.lineno,
            }
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            other_symbols.add(node.target.id)
        elif isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name):
                    other_symbols.add(tgt.id)

    return {
        "ok": True,
        "language": "python",
        "functions": functions,
        "classes": classes,
        "other_symbols": other_symbols,
        "imported_names": imported_names,
        "residual_stubs": residual_stubs,
    }


def _verify_symbol_compatibility(
    sym_name: str,
    stub_sym: dict[str, Any],
    target_info: dict[str, Any],
    *,
    is_producer_target: bool,
) -> list[str]:
    if target_info.get("language") == "typescript":
        all_ts = target_info.get("other_symbols", set())
        if sym_name not in all_ts:
            return [f"{sym_name}: missing TypeScript implementation symbol"]
        return []

    kind = stub_sym.get("kind")
    t_funcs: dict[str, dict[str, Any]] = target_info["functions"]
    t_classes: dict[str, dict[str, Any]] = target_info["classes"]
    t_imports: set[str] = target_info["imported_names"]
    t_other: set[str] = target_info["other_symbols"]

    if "." in sym_name:
        cls_part, meth_part = sym_name.split(".", 1)
        if cls_part not in t_classes or meth_part not in t_classes[cls_part]["methods"]:
            return [f"{sym_name}: missing method on target class {cls_part!r}"]
        if kind == "function":
            return _compare_callable_sigs(stub_sym["sig"], t_classes[cls_part]["methods"][meth_part], sym_name)
        return []

    if kind == "function":
        if sym_name in t_funcs:
            return _compare_callable_sigs(stub_sym["sig"], t_funcs[sym_name], sym_name)
        if not is_producer_target and sym_name in t_imports:
            return []
        return [f"{sym_name}: contracted function missing in target module"]

    if kind == "protocol":
        proto_methods: dict[str, dict[str, Any]] = {
            k: v for k, v in stub_sym.get("methods", {}).items() if not (k.startswith("__") and k.endswith("__"))
        }
        concrete_classes = {cname: cinfo for cname, cinfo in t_classes.items() if not cinfo["is_protocol"]}
        matched_cls_name: str | None = None
        for cname, cinfo in concrete_classes.items():
            if sym_name in cinfo["bases"] or cname == sym_name:
                matched_cls_name = cname
                break
        if matched_cls_name is None and proto_methods and concrete_classes:
            best_name, best_overlap = None, 0
            for cname, cinfo in concrete_classes.items():
                overlap = len(set(proto_methods.keys()) & set(cinfo["methods"].keys()))
                if overlap > best_overlap:
                    best_name, best_overlap = cname, overlap
            if best_name is not None:
                matched_cls_name = best_name
            elif len(concrete_classes) == 1:
                matched_cls_name = next(iter(concrete_classes.keys()))

        if matched_cls_name is None:
            return [f"{sym_name}: no concrete class in target implements protocol"]

        c_methods = concrete_classes[matched_cls_name]["methods"]
        errs: list[str] = []
        for m_name, m_sig in proto_methods.items():
            if m_name not in c_methods:
                errs.append(f"{matched_cls_name} (for {sym_name}): missing protocol method {m_name!r}")
            else:
                errs.extend(_compare_callable_sigs(m_sig, c_methods[m_name], f"{matched_cls_name}.{m_name}"))
        return errs

    if kind == "dataclass":
        if sym_name in t_classes:
            t_cls = t_classes[sym_name]
            t_fields = t_cls["fields"]
            init_params = {
                p["name"]: p["annotation"] for p in t_cls["methods"].get("__init__", {}).get("params", [])
            }
            errs = []
            for fname, f_ann in stub_sym.get("fields", {}).items():
                if fname not in t_fields and fname not in init_params:
                    errs.append(f"{sym_name}: missing dataclass field {fname!r}")
                else:
                    impl_ann = t_fields.get(fname, init_params.get(fname))
                    if f_ann is not None and impl_ann is not None and f_ann != "Any" and f_ann != impl_ann:
                        errs.append(f"{sym_name}.{fname}: field annotation {impl_ann!r} != stub {f_ann!r}")
            return errs
        if not is_producer_target and sym_name in t_imports:
            return []
        return [f"{sym_name}: contracted dataclass missing in target module"]

    if sym_name in t_classes or sym_name in t_funcs or sym_name in t_other:
        return []
    if not is_producer_target and sym_name in t_imports:
        return []
    return [f"{sym_name}: contracted symbol missing in target module"]


def _normalize_manifest(manifest: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    errors: list[str] = []
    entries: list[dict[str, Any]] = []

    raw_contracts = manifest.get("contracts", [])
    if isinstance(raw_contracts, dict):
        for k_path, val in raw_contracts.items():
            if isinstance(val, dict):
                merged = {"stub_path": k_path, **val}
                entries.append(merged)
            else:
                errors.append(f"[INVALID_MANIFEST] Contract entry for {k_path!r} must be an object.")
    elif isinstance(raw_contracts, list):
        for idx, val in enumerate(raw_contracts):
            if isinstance(val, dict):
                entries.append(dict(val))
            else:
                errors.append(f"[INVALID_MANIFEST] Contract at index {idx} must be an object.")
    elif raw_contracts is not None:
        errors.append("[INVALID_MANIFEST] 'contracts' must be a list or object.")

    raw_edges = manifest.get("edges", [])
    if isinstance(raw_edges, list):
        for idx, edge_obj in enumerate(raw_edges):
            if not isinstance(edge_obj, dict):
                errors.append(f"[INVALID_MANIFEST] Edge at index {idx} must be an object.")
                continue
            entries.append(dict(edge_obj))
    elif raw_edges is not None:
        errors.append("[INVALID_MANIFEST] 'edges' must be a list.")

    return entries, errors


def stub_contract_check(
    task_graph: dict[str, Any] | Path,
    contract_manifest: dict[str, Any] | Path,
    *,
    phase: str,
    root_dir: Path | None = None,
    target_path: Path | str | None = None,
    conformance_cmd: str | None = None,
    lock_manifest: bool = False,
    verify_import: bool = True,
    timeout: float = 20.0,
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    diagnostics: list[dict[str, Any]] = []

    def add_error(code: str, message: str, **meta: Any) -> None:
        errors.append(f"[{code}] {message}")
        diagnostics.append({"severity": "error", "code": code, "message": message, **meta})

    norm_phase = phase.strip().lower() if isinstance(phase, str) else ""
    if norm_phase not in ("pre-l2", "post-l2"):
        add_error("INVALID_PHASE", f"Unsupported phase {phase!r}; expected 'pre-l2' or 'post-l2'.")
        return {
            "ok": False,
            "valid": False,
            "subcommand": "stub-contract",
            "phase": phase,
            "contract_hashes": {},
            "covered_edges": [],
            "uncovered_edges": [],
            "residual_stubs": [],
            "signature_mismatches": [],
            "blame_attribution": None,
            "errors": errors,
            "warnings": warnings,
            "diagnostics": diagnostics,
        }

    manifest_file_path: Path | None = None
    if isinstance(task_graph, Path):
        anchor_dir = (root_dir or task_graph.parent).resolve()
        try:
            tg_data = json.loads(task_graph.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            add_error("INVALID_TASK_GRAPH", f"Failed to load task-graph {task_graph}: {exc}")
            tg_data = {}
    else:
        anchor_dir = (root_dir or Path.cwd()).resolve()
        tg_data = task_graph

    if isinstance(contract_manifest, Path):
        manifest_file_path = contract_manifest.resolve()
        if root_dir is None:
            anchor_dir = manifest_file_path.parent
        try:
            cm_data = json.loads(manifest_file_path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            add_error("INVALID_MANIFEST", f"Failed to load contract-manifest {contract_manifest}: {exc}")
            cm_data = {}
    else:
        cm_data = contract_manifest

    if not isinstance(cm_data, dict):
        add_error("INVALID_MANIFEST", "Contract manifest root must be a JSON object.")
        cm_data = {}

    dag_edges, tg_errs = extract_dag_edges(tg_data)
    for te in tg_errs:
        add_error("INVALID_TASK_GRAPH", te)

    entries, man_errs = _normalize_manifest(cm_data)
    for me in man_errs:
        add_error("INVALID_MANIFEST", me)

    top_locked_hashes = cm_data.get("contract_hashes", {})
    if not isinstance(top_locked_hashes, dict):
        top_locked_hashes = {}
    consumer_locks = cm_data.get("consumer_locks", {})
    if not isinstance(consumer_locks, dict):
        consumer_locks = {}

    stub_cache: dict[str, dict[str, Any]] = {}
    live_hashes: dict[str, str] = {}
    edge_symbols: dict[tuple[str, str], set[str]] = {}

    for idx, entry in enumerate(entries):
        raw_stub = entry.get("stub_path", entry.get("path", entry.get("stub", "")))
        if not isinstance(raw_stub, str) or not raw_stub.strip():
            add_error("INVALID_MANIFEST", f"Contract entry {idx} is missing 'stub_path'.")
            continue
        norm_stub = normalize_rel_path(raw_stub)
        abs_stub = _resolve_path(raw_stub, anchor_dir)

        if norm_stub not in stub_cache:
            if not abs_stub.is_file():
                add_error("MISSING_CONTRACT_STUB", f"Contract stub does not exist: {raw_stub}", stub_path=norm_stub)
                stub_cache[norm_stub] = {"ok": False, "symbols": {}}
            else:
                live_hashes[norm_stub] = sha256_file(abs_stub)
                lower_name = abs_stub.name.lower()
                if lower_name.endswith((".py", ".pyi")):
                    info = _inspect_python_stub(
                        abs_stub,
                        anchor_dir,
                        verify_import=(verify_import and norm_phase == "pre-l2"),
                        timeout=timeout,
                    )
                elif lower_name.endswith((".ts", ".d.ts")):
                    info = _inspect_ts_stub(abs_stub)
                else:
                    info = {
                        "ok": False,
                        "error_code": "UNSUPPORTED_STUB_LANGUAGE",
                        "error": f"Unsupported stub file extension: {abs_stub.name}",
                        "symbols": {},
                    }
                stub_cache[norm_stub] = info
                if not info["ok"]:
                    add_error(info["error_code"], info["error"], stub_path=norm_stub)

        s_info = stub_cache[norm_stub]
        avail_symbols: dict[str, dict[str, Any]] = s_info.get("symbols", {})

        raw_syms = entry.get("symbols", [])
        declared_syms: list[str] = []
        if isinstance(raw_syms, list):
            for s_item in raw_syms:
                if isinstance(s_item, str) and s_item.strip():
                    declared_syms.append(s_item.strip())
                elif isinstance(s_item, dict) and isinstance(s_item.get("name"), str):
                    declared_syms.append(s_item["name"].strip())

        valid_entry_syms: set[str] = set()
        for sym in declared_syms:
            base_sym = sym.split(".", 1)[0]
            if s_info.get("ok") and base_sym not in avail_symbols:
                add_error(
                    "MISSING_CONTRACT_SYMBOL",
                    f"Declared symbol {sym!r} not found in stub {norm_stub!r}.",
                    stub_path=norm_stub,
                    symbol=sym,
                )
            elif s_info.get("ok"):
                sym_meta = avail_symbols[base_sym]
                if norm_phase == "pre-l2":
                    if "sig" in sym_meta and not sym_meta["sig"]["fully_typed"]:
                        add_error(
                            "UNTYPED_CONTRACT_STUB",
                            f"Stub callable {base_sym!r} in {norm_stub!r} is missing parameter or return type annotations.",
                            stub_path=norm_stub,
                            symbol=base_sym,
                        )
                    elif sym_meta.get("kind") == "protocol":
                        for m_name, m_sig in sym_meta.get("methods", {}).items():
                            if not (m_name.startswith("__") and m_name.endswith("__")) and not m_sig["fully_typed"]:
                                add_error(
                                    "UNTYPED_CONTRACT_STUB",
                                    f"Protocol method '{base_sym}.{m_name}' in {norm_stub!r} is missing parameter or return type annotations.",
                                    stub_path=norm_stub,
                                    symbol=f"{base_sym}.{m_name}",
                                )
                    elif sym_meta.get("kind") is not None and sym_meta.get("fully_typed") is False:
                        add_error(
                            "UNTYPED_CONTRACT_STUB",
                            f"TypeScript stub callable {base_sym!r} in {norm_stub!r} is missing return type annotation.",
                            stub_path=norm_stub,
                            symbol=base_sym,
                        )
                valid_entry_syms.add(sym)

        # Map edges declared on this contract entry
        prod = entry.get("producer", entry.get("from", entry.get("source_task")))
        raw_cons = entry.get("consumers", entry.get("to", entry.get("consumer", [])))
        cons_list = [raw_cons] if isinstance(raw_cons, str) else (raw_cons if isinstance(raw_cons, list) else [])
        if isinstance(prod, str) and prod.strip():
            for c_id in cons_list:
                if isinstance(c_id, str) and c_id.strip():
                    edge_symbols.setdefault((prod.strip(), c_id.strip()), set()).update(valid_entry_syms)

        inline_edges = entry.get("edges", [])
        if isinstance(inline_edges, list):
            for pair in inline_edges:
                if isinstance(pair, (list, tuple)) and len(pair) == 2 and all(isinstance(x, str) for x in pair):
                    edge_symbols.setdefault((pair[0].strip(), pair[1].strip()), set()).update(valid_entry_syms)
                elif isinstance(pair, dict):
                    ep = pair.get("from", pair.get("producer"))
                    ec = pair.get("to", pair.get("consumer"))
                    if isinstance(ep, str) and isinstance(ec, str):
                        edge_symbols.setdefault((ep.strip(), ec.strip()), set()).update(valid_entry_syms)

        if norm_phase == "post-l2":
            expected_hash = entry.get("sha256") or top_locked_hashes.get(norm_stub) or top_locked_hashes.get(raw_stub)
            actual_hash = live_hashes.get(norm_stub)
            if isinstance(expected_hash, str) and expected_hash.strip():
                if actual_hash != expected_hash.strip():
                    add_error(
                        "STALE_CONTRACT_CONSUMER",
                        f"Contract stub {norm_stub!r} SHA-256 drifted (locked={expected_hash[:12]}, current={(actual_hash or 'missing')[:12]}).",
                        stub_path=norm_stub,
                    )
            entry_cons_hashes = entry.get("consumer_hashes", {})
            if isinstance(entry_cons_hashes, dict) and actual_hash:
                for c_id, c_hash in entry_cons_hashes.items():
                    if isinstance(c_hash, str) and c_hash.strip() != actual_hash:
                        add_error(
                            "STALE_CONTRACT_CONSUMER",
                            f"Consumer {c_id!r} verified against stale hash {c_hash[:12]} for {norm_stub!r} (current={actual_hash[:12]}).",
                            consumer=c_id,
                            stub_path=norm_stub,
                        )

    if norm_phase == "post-l2":
        for norm_s, locked_h in top_locked_hashes.items():
            clean_s = normalize_rel_path(norm_s)
            cur_h = live_hashes.get(clean_s)
            if cur_h is None:
                abs_s = _resolve_path(norm_s, anchor_dir)
                if abs_s.is_file():
                    cur_h = sha256_file(abs_s)
                    live_hashes[clean_s] = cur_h
            if isinstance(locked_h, str) and locked_h.strip() and cur_h != locked_h.strip():
                already = any(
                    d["code"] == "STALE_CONTRACT_CONSUMER" and d.get("stub_path") == clean_s for d in diagnostics
                )
                if not already:
                    add_error(
                        "STALE_CONTRACT_CONSUMER",
                        f"Contract {clean_s!r} SHA-256 drifted from locked manifest hash.",
                        stub_path=clean_s,
                    )
        for c_id, lock_map in consumer_locks.items():
            if isinstance(lock_map, dict):
                for s_key, c_hash in lock_map.items():
                    clean_s = normalize_rel_path(s_key)
                    cur_h = live_hashes.get(clean_s)
                    if isinstance(c_hash, str) and cur_h and c_hash.strip() != cur_h:
                        add_error(
                            "STALE_CONTRACT_CONSUMER",
                            f"Consumer {c_id!r} holds stale contract hash for {clean_s!r}.",
                            consumer=c_id,
                            stub_path=clean_s,
                        )

    covered_edges: list[dict[str, Any]] = []
    uncovered_edges: list[dict[str, str]] = []
    for prod_id, cons_id in dag_edges:
        syms = sorted(edge_symbols.get((prod_id, cons_id), set()))
        if syms:
            covered_edges.append({"from": prod_id, "to": cons_id, "symbols": syms})
        else:
            uncovered_edges.append({"from": prod_id, "to": cons_id})
            add_error(
                "UNCOVERED_DAG_EDGE_SYMBOL",
                f"DAG dependency edge {prod_id} -> {cons_id} has zero valid contracted symbols in manifest.",
                producer=prod_id,
                consumer=cons_id,
            )

    if norm_phase == "pre-l2" and lock_manifest and manifest_file_path is not None and not errors:
        updated_cm = dict(cm_data)
        updated_cm["contract_hashes"] = dict(live_hashes)
        if isinstance(updated_cm.get("contracts"), list):
            new_list = []
            for item in updated_cm["contracts"]:
                if isinstance(item, dict):
                    item_copy = dict(item)
                    raw_s = item_copy.get("stub_path", item_copy.get("path", ""))
                    if isinstance(raw_s, str) and normalize_rel_path(raw_s) in live_hashes:
                        item_copy["sha256"] = live_hashes[normalize_rel_path(raw_s)]
                    new_list.append(item_copy)
                else:
                    new_list.append(item)
            updated_cm["contracts"] = new_list
        manifest_file_path.write_text(json.dumps(updated_cm, indent=2) + "\n", encoding="utf-8")

    residual_stubs_all: list[dict[str, Any]] = []
    sig_mismatches_all: list[str] = []
    blame_attribution: str | None = None

    if norm_phase == "post-l2":
        targets_to_check: list[tuple[Path, list[dict[str, Any]], bool]] = []
        if target_path is not None:
            resolved_target = _resolve_path(target_path, anchor_dir)
            if resolved_target.is_dir():
                for r_str, dirs, files in os.walk(resolved_target):
                    dirs[:] = sorted(d for d in dirs if d not in {".git", "__pycache__", "node_modules"})
                    for fname in sorted(files):
                        if fname.endswith((".py", ".ts")) and not fname.endswith(".d.ts"):
                            fp = Path(r_str) / fname
                            rel_fp = normalize_rel_path(fp.relative_to(anchor_dir).as_posix()) if fp.is_relative_to(anchor_dir) else fp.name
                            matching = [
                                e for e in entries
                                if isinstance(e.get("target_path"), str) and normalize_rel_path(e["target_path"]) == rel_fp
                            ]
                            targets_to_check.append((fp, matching, bool(matching)))
            else:
                rel_t = (
                    normalize_rel_path(resolved_target.relative_to(anchor_dir).as_posix())
                    if resolved_target.is_relative_to(anchor_dir)
                    else normalize_rel_path(str(target_path))
                )
                exact_entries = [
                    e for e in entries
                    if isinstance(e.get("target_path"), str) and normalize_rel_path(e["target_path"]) == rel_t
                ]
                chosen_entries = exact_entries if exact_entries else entries
                targets_to_check.append((resolved_target, chosen_entries, bool(exact_entries) or len(entries) == 1))
        else:
            seen_targets: set[Path] = set()
            for e in entries:
                raw_tp = e.get("target_path")
                if isinstance(raw_tp, str) and raw_tp.strip():
                    rp = _resolve_path(raw_tp, anchor_dir)
                    if rp not in seen_targets:
                        seen_targets.add(rp)
                        rel_rp = normalize_rel_path(raw_tp)
                        matching = [
                            x for x in entries
                            if isinstance(x.get("target_path"), str) and normalize_rel_path(x["target_path"]) == rel_rp
                        ]
                        targets_to_check.append((rp, matching, True))

        for t_file, bound_entries, is_prod in targets_to_check:
            t_info = _inspect_target_file(t_file)
            if not t_info["ok"]:
                add_error(t_info["error_code"], t_info["error"], target=str(t_file))
                continue
            for r_stub in t_info["residual_stubs"]:
                residual_stubs_all.append(r_stub)
                add_error(
                    "RESIDUAL_STUB_UNIMPLEMENTED",
                    f"{r_stub['file']}:L{r_stub['lineno']} ({r_stub['symbol']}): {r_stub['reason']}.",
                    symbol=r_stub["symbol"],
                    lineno=r_stub["lineno"],
                )
            for b_entry in bound_entries:
                raw_s = b_entry.get("stub_path", b_entry.get("path", b_entry.get("stub", "")))
                norm_s = normalize_rel_path(raw_s) if isinstance(raw_s, str) else ""
                s_info = stub_cache.get(norm_s, {})
                if not s_info.get("ok"):
                    continue
                avail = s_info.get("symbols", {})
                for sym in b_entry.get("symbols", []):
                    sym_str = sym if isinstance(sym, str) else (sym.get("name", "") if isinstance(sym, dict) else "")
                    if not sym_str:
                        continue
                    base_sym = sym_str.split(".", 1)[0]
                    if base_sym not in avail:
                        continue
                    mismatches = _verify_symbol_compatibility(
                        sym_str,
                        avail[base_sym],
                        t_info,
                        is_producer_target=is_prod,
                    )
                    for mm in mismatches:
                        sig_mismatches_all.append(mm)
                        add_error("CONTRACT_SIGNATURE_MISMATCH", mm, symbol=sym_str, target=t_file.name)

        eff_cmd = conformance_cmd
        if eff_cmd is None and isinstance(cm_data.get("conformance_cmd"), str):
            eff_cmd = cm_data["conformance_cmd"]
        if isinstance(eff_cmd, str) and eff_cmd.strip():
            rc, out_s, err_s = _run_isolated_cmd(eff_cmd.strip(), anchor_dir, timeout=timeout)
            if rc != 0:
                combined = f"{out_s}\n{err_s}"
                has_cons = bool(
                    re.search(r"\[CONSUMER_PRECONDITION_FAIL\]|ConsumerPrecondition|PreconditionError", combined)
                )
                has_prod = bool(
                    re.search(r"\[PRODUCER_POSTCONDITION_FAIL\]|ProducerPostcondition|PostconditionError", combined)
                )
                snippet = (err_s or out_s).strip().splitlines()
                tail_msg = snippet[-1][:220] if snippet else f"exit={rc}"
                if has_cons and not has_prod:
                    blame_attribution = "consumer"
                    add_error("CONSUMER_PRECONDITION_FAIL", f"Contract precondition failed: {tail_msg}", blame="consumer")
                elif has_prod and not has_cons:
                    blame_attribution = "producer"
                    add_error("PRODUCER_POSTCONDITION_FAIL", f"Contract postcondition failed: {tail_msg}", blame="producer")
                elif has_cons and has_prod:
                    c_pos = combined.find("CONSUMER_PRECONDITION_FAIL")
                    p_pos = combined.find("PRODUCER_POSTCONDITION_FAIL")
                    if 0 <= c_pos < p_pos:
                        blame_attribution = "consumer"
                        add_error("CONSUMER_PRECONDITION_FAIL", f"Contract precondition failed: {tail_msg}", blame="consumer")
                    else:
                        blame_attribution = "producer"
                        add_error("PRODUCER_POSTCONDITION_FAIL", f"Contract postcondition failed: {tail_msg}", blame="producer")
                else:
                    blame_attribution = "producer"
                    add_error(
                        "PRODUCER_POSTCONDITION_FAIL",
                        f"Contract conformance command exited {rc} without precondition fault: {tail_msg}",
                        blame="producer",
                    )

    ok = len(errors) == 0
    return {
        "ok": ok,
        "valid": ok,
        "subcommand": "stub-contract",
        "phase": norm_phase,
        "contract_hashes": live_hashes,
        "covered_edges": covered_edges,
        "uncovered_edges": uncovered_edges,
        "residual_stubs": residual_stubs_all,
        "signature_mismatches": sig_mismatches_all,
        "blame_attribution": blame_attribution,
        "errors": errors,
        "warnings": warnings,
        "diagnostics": diagnostics,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="stub_contract.py",
        description="Pre-L2 and Post-L2 executable contract stub validator.",
    )
    parser.add_argument("--task-graph", required=True, type=Path, help="Path to task-graph.json.")
    parser.add_argument("--contract-manifest", required=True, type=Path, help="Path to contract_manifest.json.")
    parser.add_argument("--phase", required=True, choices=["pre-l2", "post-l2"], help="Validation phase.")
    parser.add_argument("--root", type=Path, default=None, help="Optional workspace root directory.")
    parser.add_argument("--target", type=Path, default=None, help="Target module/directory for post-l2 verification.")
    parser.add_argument("--conformance-cmd", type=str, default=None, help="Optional contract conformance test command.")
    parser.add_argument("--lock-manifest", action="store_true", help="Persist computed SHA-256 hashes in pre-l2.")
    parser.add_argument("--timeout", type=float, default=20.0, help="Subprocess timeout in seconds.")
    parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    res = stub_contract_check(
        args.task_graph,
        args.contract_manifest,
        phase=args.phase,
        root_dir=args.root,
        target_path=args.target,
        conformance_cmd=args.conformance_cmd,
        lock_manifest=args.lock_manifest,
        timeout=args.timeout,
    )
    if args.json:
        print(json.dumps(res, indent=2))
    else:
        status = "PASS" if res["ok"] else "FAIL"
        print(f"[stub-contract:{res['phase']}] {status} covered_edges={len(res['covered_edges'])}")
        for err in res["errors"]:
            print(f"  ERROR: {err}")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
