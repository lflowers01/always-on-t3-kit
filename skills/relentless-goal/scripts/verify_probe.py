#!/usr/bin/env python3
"""Two-sided probe calibration validator (`verify-probe`) for cook_audit.py."""

from __future__ import annotations

import argparse
import ast
import copy
import datetime
import hashlib
import json
import math
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

CLEANROOM_IGNORE_DIRS = frozenset(
    {".git", "__pycache__", "node_modules", ".venv", "venv", ".mypy_cache", ".pytest_cache"}
)

CMP_MUTATIONS: dict[type[ast.cmpop], tuple[type[ast.cmpop], str, int]] = {
    ast.Lt: (ast.LtE, "boundary_compare", 1),
    ast.LtE: (ast.Lt, "boundary_compare", 1),
    ast.Gt: (ast.GtE, "boundary_compare", 1),
    ast.GtE: (ast.Gt, "boundary_compare", 1),
    ast.Eq: (ast.NotEq, "equality_check", 2),
    ast.NotEq: (ast.Eq, "equality_check", 2),
    ast.Is: (ast.IsNot, "identity_check", 2),
    ast.IsNot: (ast.Is, "identity_check", 2),
    ast.In: (ast.NotIn, "membership_check", 3),
    ast.NotIn: (ast.In, "membership_check", 3),
}


@dataclass(frozen=True)
class ProbeMutationSite:
    preorder_idx: int
    kind: str
    sub_idx: int
    lineno: int
    col_offset: int
    scope: str
    category: str
    priority: int
    original_snippet: str
    mutated_snippet: str


def _is_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _is_num(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


def _split_cmd_tokens(cmd_str: str) -> list[str]:
    if os.name == "nt":
        tokens = shlex.split(cmd_str, posix=False)
        cleaned: list[str] = []
        for tok in tokens:
            if len(tok) >= 2 and ((tok[0] == '"' and tok[-1] == '"') or (tok[0] == "'" and tok[-1] == "'")):
                inner = tok[1:-1]
                if tok[0] == '"':
                    inner = inner.replace('\\"', '"')
                cleaned.append(inner)
            else:
                cleaned.append(tok)
        return cleaned
    return shlex.split(cmd_str, posix=True)


def _build_exec_args(tokens: list[str], cleanroom_dir: Path) -> list[str]:
    if tokens and tokens[0].lower() in ("python", "python3", "python.exe", "python3.exe"):
        rest = list(tokens[1:])
        while rest and rest[0] in ("-I", "-B", "-s", "-E"):
            rest = rest[1:]
        cr_str = str(cleanroom_dir)
        if len(rest) >= 2 and rest[0] == "-c":
            bootstrap = f"import sys; sys.path.insert(0, {cr_str!r}); {rest[1]}"
            return [sys.executable, "-I", "-B", "-c", bootstrap] + rest[2:]
        if len(rest) >= 2 and rest[0] == "-m":
            mod_name = rest[1]
            mod_argv = [mod_name] + rest[2:]
            bootstrap = (
                f"import runpy, sys; sys.path.insert(0, {cr_str!r}); "
                f"sys.argv = {mod_argv!r}; "
                f"runpy.run_module({mod_name!r}, run_name='__main__', alter_sys=True)"
            )
            return [sys.executable, "-I", "-B", "-c", bootstrap]
        if rest and not rest[0].startswith("-"):
            script_target = rest[0]
            bootstrap = (
                f"import os, sys; cr = {cr_str!r}; sys.path.insert(0, cr); "
                f"sys.argv = {rest!r}; "
                f"p = {script_target!r}; "
                f"p_res = p if os.path.isabs(p) else os.path.join(cr, p); "
                f"p_dir = os.path.dirname(os.path.abspath(p_res)); "
                f"(sys.path.insert(1, p_dir) if p_dir != cr and p_dir not in sys.path else None); "
                f"g = {{'__name__': '__main__', '__file__': p_res, '__package__': None}}; "
                f"_b = open(p_res, 'rb').read(); "
                f"exec(compile(_b, p_res, 'exec'), g)"
            )
            return [sys.executable, "-I", "-B", "-c", bootstrap]
        return [sys.executable, "-I", "-B"] + rest
    return tokens


def _copy_workspace_tree(src_dir: Path, dst_dir: Path) -> None:
    for root_str, dirs, filenames in os.walk(src_dir):
        dirs[:] = sorted(d for d in dirs if d not in CLEANROOM_IGNORE_DIRS)
        rel_dir = Path(root_str).relative_to(src_dir)
        target_sub = dst_dir / rel_dir
        target_sub.mkdir(parents=True, exist_ok=True)
        for fname in sorted(filenames):
            if fname.endswith(".pyc"):
                continue
            shutil.copy2(Path(root_str) / fname, target_sub / fname)


def _hash_workspace_tree(src_dir: Path) -> str:
    digest = hashlib.sha256()
    for root_str, dirs, filenames in os.walk(src_dir):
        dirs[:] = sorted(d for d in dirs if d not in CLEANROOM_IGNORE_DIRS)
        rel_dir = Path(root_str).relative_to(src_dir)
        for fname in sorted(filenames):
            if fname.endswith(".pyc"):
                continue
            fpath = Path(root_str) / fname
            rel_posix = (rel_dir / fname).as_posix()
            digest.update(rel_posix.encode("utf-8"))
            digest.update(b"\x00")
            digest.update(fpath.read_bytes())
            digest.update(b"\x00")
    return digest.hexdigest()


def _is_main_or_typing_guard(node: ast.If) -> bool:
    test = node.test
    if isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.ops[0], ast.Eq):
        left_s = ast.unparse(test.left)
        right_s = ast.unparse(test.comparators[0])
        if (left_s == "__name__" and right_s in {"'__main__'", '"__main__"'}) or (
            right_s == "__name__" and left_s in {"'__main__'", '"__main__"'}
        ):
            return True
    return ast.unparse(test) in {"TYPE_CHECKING", "typing.TYPE_CHECKING"}


def _is_non_numeric_literal(node: ast.expr) -> bool:
    if isinstance(node, (ast.JoinedStr, ast.List, ast.Tuple, ast.Dict, ast.Set)):
        return True
    return isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes))


def _discover_sites(tree: ast.Module) -> list[ProbeMutationSite]:
    sites: list[ProbeMutationSite] = []
    excluded_ids: set[int] = set()
    numeric_const_ids: set[int] = set()

    def mark_all(root_node: ast.AST | None, bucket: set[int]) -> None:
        if root_node is not None:
            for sub in ast.walk(root_node):
                bucket.add(id(sub))

    for n in ast.walk(tree):
        if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if (
                n.body
                and isinstance(n.body[0], ast.Expr)
                and isinstance(n.body[0].value, ast.Constant)
                and isinstance(n.body[0].value.value, str)
            ):
                mark_all(n.body[0], excluded_ids)
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            mark_all(n.returns, excluded_ids)
            for arg in list(n.args.posonlyargs) + list(n.args.args) + list(n.args.kwonlyargs):
                mark_all(arg.annotation, excluded_ids)
            if n.args.vararg:
                mark_all(n.args.vararg.annotation, excluded_ids)
            if n.args.kwarg:
                mark_all(n.args.kwarg.annotation, excluded_ids)
        elif isinstance(n, ast.AnnAssign):
            mark_all(n.annotation, excluded_ids)
        elif isinstance(n, ast.If) and _is_main_or_typing_guard(n):
            mark_all(n, excluded_ids)
        elif isinstance(n, (ast.Return, ast.Compare)):
            for sub in ast.walk(n):
                if isinstance(sub, ast.Constant) and isinstance(sub.value, (int, float)) and not isinstance(sub.value, bool):
                    numeric_const_ids.add(id(sub))

    counter = 0
    scopes: list[str] = []

    def visit(node: ast.AST) -> None:
        nonlocal counter
        cur = counter
        counter += 1
        scope_s = ".".join(scopes) if scopes else "<module>"

        if id(node) not in excluded_ids:
            if isinstance(node, ast.Compare):
                for idx, op in enumerate(node.ops):
                    spec = CMP_MUTATIONS.get(type(op))
                    if spec is None:
                        continue
                    new_cls, cat, prio = spec
                    clone = copy.deepcopy(node)
                    clone.ops[idx] = new_cls()
                    sites.append(
                        ProbeMutationSite(
                            cur, "cmp", idx, node.lineno, node.col_offset,
                            scope_s, cat, prio, ast.unparse(node), ast.unparse(clone),
                        )
                    )
            elif isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult)):
                if not (_is_non_numeric_literal(node.left) or _is_non_numeric_literal(node.right)):
                    new_cls = (
                        ast.Sub if isinstance(node.op, ast.Add)
                        else ast.Add if isinstance(node.op, ast.Sub)
                        else ast.FloorDiv
                    )
                    prio = 2 if isinstance(node.op, (ast.Add, ast.Sub)) else 3
                    clone = copy.deepcopy(node)
                    clone.op = new_cls()
                    sites.append(
                        ProbeMutationSite(
                            cur, "binop", 0, node.lineno, node.col_offset,
                            scope_s, "arithmetic_sign", prio, ast.unparse(node), ast.unparse(clone),
                        )
                    )
            elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
                sites.append(
                    ProbeMutationSite(
                        cur, "unary_not", 0, node.lineno, node.col_offset,
                        scope_s, "boolean_negation", 2, ast.unparse(node), ast.unparse(node.operand),
                    )
                )
            elif isinstance(node, ast.BoolOp):
                new_b = ast.Or if isinstance(node.op, ast.And) else ast.And
                clone = copy.deepcopy(node)
                clone.op = new_b()
                sites.append(
                    ProbeMutationSite(
                        cur, "boolop", 0, node.lineno, node.col_offset,
                        scope_s, "boolean_logic", 2, ast.unparse(node), ast.unparse(clone),
                    )
                )
            elif isinstance(node, ast.Constant) and isinstance(node.value, bool):
                sites.append(
                    ProbeMutationSite(
                        cur, "boolconst", 0, node.lineno, node.col_offset,
                        scope_s, "boolean_constant", 2, repr(node.value), repr(not node.value),
                    )
                )
            elif isinstance(node, ast.Constant) and id(node) in numeric_const_ids:
                orig_v = node.value
                mut_v = orig_v + 1 if orig_v != -1 else 1
                sites.append(
                    ProbeMutationSite(
                        cur, "numconst", 0, node.lineno, node.col_offset,
                        scope_s, "numeric_bound", 4, repr(orig_v), repr(mut_v),
                    )
                )

        pushed = isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        if pushed:
            scopes.append(node.name)  # type: ignore[attr-defined]
        try:
            for ch in ast.iter_child_nodes(node):
                visit(ch)
        finally:
            if pushed:
                scopes.pop()

    visit(tree)
    return sites

def _select_stratified(sites: list[ProbeMutationSite], max_mutants: int) -> list[ProbeMutationSite]:
    ordered_key = lambda s: (s.priority, s.lineno, s.col_offset, s.preorder_idx, s.sub_idx)
    if len(sites) <= max_mutants:
        return sorted(sites, key=ordered_key)
    buckets: dict[str, list[ProbeMutationSite]] = {}
    scope_order: list[str] = []
    for site in sites:
        if site.scope not in buckets:
            buckets[site.scope] = []
            scope_order.append(site.scope)
        buckets[site.scope].append(site)
    for sc in scope_order:
        buckets[sc].sort(key=ordered_key)
    picked: list[ProbeMutationSite] = []
    cursors = {sc: 0 for sc in scope_order}
    while len(picked) < max_mutants:
        advanced = False
        for sc in scope_order:
            idx = cursors[sc]
            if idx < len(buckets[sc]):
                picked.append(buckets[sc][idx])
                cursors[sc] = idx + 1
                advanced = True
                if len(picked) >= max_mutants:
                    break
        if not advanced:
            break
    return picked


class _SingleSiteMutator(ast.NodeTransformer):
    def __init__(self, site: ProbeMutationSite) -> None:
        self.site = site
        self.counter = 0

    def visit(self, node: ast.AST) -> ast.AST:
        cur = self.counter
        self.counter += 1
        if cur == self.site.preorder_idx:
            kind = self.site.kind
            if kind == "cmp" and isinstance(node, ast.Compare):
                new_cls = CMP_MUTATIONS[type(node.ops[self.site.sub_idx])][0]
                node.ops[self.site.sub_idx] = new_cls()
                return node
            if kind == "binop" and isinstance(node, ast.BinOp):
                node.op = (
                    ast.Sub() if isinstance(node.op, ast.Add)
                    else ast.Add() if isinstance(node.op, ast.Sub)
                    else ast.FloorDiv()
                )
                return node
            if kind == "unary_not" and isinstance(node, ast.UnaryOp):
                return copy.deepcopy(node.operand)
            if kind == "boolop" and isinstance(node, ast.BoolOp):
                node.op = ast.Or() if isinstance(node.op, ast.And) else ast.And()
                return node
            if kind == "boolconst" and isinstance(node, ast.Constant):
                node.value = not bool(node.value)
                return node
            if kind == "numconst" and isinstance(node, ast.Constant):
                orig_v = node.value
                node.value = orig_v + 1 if orig_v != -1 else 1
                return node
        return self.generic_visit(node)


def _materialize_mutant(base_tree: ast.Module, site: ProbeMutationSite) -> str:
    cloned = copy.deepcopy(base_tree)
    mutated = _SingleSiteMutator(site).visit(cloned)
    assert isinstance(mutated, ast.Module)
    ast.fix_missing_locations(mutated)
    return ast.unparse(mutated) + "\n"


def _run_probe_commands(
    parsed_cmds: Sequence[tuple[str, list[str]]],
    cleanroom_dir: Path,
    timeout: float,
) -> tuple[bool, int, bool, str, float]:
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONNOUSERSITE"] = "1"
    env["PYTHONHASHSEED"] = "0"
    env["PYTHONPATH"] = str(cleanroom_dir)

    t0 = time.perf_counter()
    for raw_cmd, tokens in parsed_cmds:
        exec_args = _build_exec_args(tokens, cleanroom_dir)
        try:
            proc = subprocess.run(
                exec_args,
                cwd=str(cleanroom_dir),
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout,
                shell=False,
                check=False,
            )
        except subprocess.TimeoutExpired:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            return False, -1, True, f"Command {raw_cmd!r} timed out after {timeout:.2f}s", elapsed_ms
        except OSError as exc:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            return False, -2, False, f"Command {raw_cmd!r} failed to execute: {exc}", elapsed_ms
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip()[:240]
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            return False, proc.returncode, False, f"Command {raw_cmd!r} exited {proc.returncode}: {detail}", elapsed_ms
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return True, 0, False, "", elapsed_ms


def audit_verify_probe(
    probe_cmd: str | Sequence[str],
    baseline_dir: Path,
    *,
    mutant_dir: Path | None = None,
    auto_mutate: str | Path | None = None,
    max_mutants: int = 3,
    timeout: float = 15.0,
    receipt_out: Path | None = None,
) -> dict[str, Any]:
    errors: list[str] = []
    mutant_outcomes: list[dict[str, Any]] = []

    result: dict[str, Any] = {
        "command": "verify-probe",
        "baseline_dir": str(baseline_dir),
        "mutant_dir": str(mutant_dir) if mutant_dir is not None else None,
        "auto_mutate": str(auto_mutate) if auto_mutate is not None else None,
        "max_mutants": max_mutants,
        "baseline_passed": False,
        "baseline_duration_ms": 0.0,
        "mutants_evaluated": 0,
        "mutants_killed": 0,
        "mutant_outcomes": mutant_outcomes,
        "receipt": None,
        "passed": False,
        "errors": errors,
    }

    if not _is_int(max_mutants) or max_mutants < 1 or max_mutants > 25:
        errors.append(f"[INVALID_ARG] --max-mutants must be an int in [1, 25], got {max_mutants!r}.")
        return result
    if not _is_num(timeout) or float(timeout) <= 0.0:
        errors.append(f"[INVALID_ARG] --timeout must be > 0, got {timeout!r}.")
        return result

    if isinstance(probe_cmd, str):
        raw_cmds = [probe_cmd]
    elif isinstance(probe_cmd, Sequence) and not isinstance(probe_cmd, (bytes, bytearray)):
        if not all(isinstance(x, str) for x in probe_cmd):
            errors.append("[INVALID_ARG] --probe-cmd entries must be strings.")
            return result
        raw_cmds = list(probe_cmd)
    else:
        errors.append(f"[INVALID_ARG] --probe-cmd must be str or sequence of str, got {probe_cmd!r}.")
        return result

    cleaned_cmds = [c.strip() for c in raw_cmds if c and c.strip()]
    if not cleaned_cmds:
        errors.append("[MISSING_PROBE_CMD] At least one non-empty --probe-cmd is required.")
        return result

    parsed_cmds: list[tuple[str, list[str]]] = []
    for cmd_s in cleaned_cmds:
        try:
            toks = _split_cmd_tokens(cmd_s)
        except ValueError as exc:
            errors.append(f"[INVALID_PROBE_CMD] Failed parsing command {cmd_s!r}: {exc}")
            return result
        if not toks:
            errors.append(f"[INVALID_PROBE_CMD] Empty tokenized command: {cmd_s!r}")
            return result
        parsed_cmds.append((cmd_s, toks))

    if not baseline_dir.is_dir():
        errors.append(f"[INVALID_BASELINE_DIR] Baseline directory does not exist: {baseline_dir}")
        return result

    if (mutant_dir is None) == (auto_mutate is None):
        errors.append("[INVALID_ARG] Provide exactly one of --mutant-dir or --auto-mutate.")
        return result

    resolved_base = baseline_dir.resolve()
    rel_mutate_path: Path | None = None
    prepared_mutants: list[tuple[str, ProbeMutationSite, str]] = []

    if mutant_dir is not None:
        if not mutant_dir.is_dir():
            errors.append(f"[INVALID_MUTANT_DIR] Mutant directory does not exist: {mutant_dir}")
            return result
    else:
        assert auto_mutate is not None
        cand_path = Path(auto_mutate)
        resolved_cand = cand_path.resolve() if cand_path.is_absolute() else (resolved_base / cand_path).resolve()
        if not resolved_cand.is_relative_to(resolved_base):
            errors.append(f"[INVALID_ARG] --auto-mutate path {auto_mutate!r} escapes baseline directory.")
            return result
        if not resolved_cand.is_file():
            errors.append(f"[FILE_NOT_FOUND] --auto-mutate target file not found: {resolved_cand}")
            return result
        rel_mutate_path = resolved_cand.relative_to(resolved_base)
        try:
            src_text = resolved_cand.read_text(encoding="utf-8-sig")
        except OSError as exc:
            errors.append(f"[IO_ERROR] Failed reading {resolved_cand}: {exc}")
            return result
        try:
            base_tree = ast.parse(src_text, filename=resolved_cand.name)
        except SyntaxError as exc:
            errors.append(f"[SYNTAX_ERROR] {resolved_cand.name}:{exc.lineno}: {exc.msg}")
            return result
        sites = _discover_sites(base_tree)
        if not sites:
            errors.append(f"[NO_MUTATION_SITES] Zero eligible AST mutation sites in {rel_mutate_path.as_posix()}.")
            return result
        chosen = _select_stratified(sites, max_mutants=max_mutants)
        for idx, site in enumerate(chosen, start=1):
            prepared_mutants.append((f"M{idx:02d}", site, _materialize_mutant(base_tree, site)))

    with tempfile.TemporaryDirectory(prefix="cook_vprobe_") as tmp_str:
        tmp_root = Path(tmp_str)
        clean_base = tmp_root / "baseline"
        _copy_workspace_tree(resolved_base, clean_base)

        base_ok, base_rc, base_to, base_msg, base_ms = _run_probe_commands(
            parsed_cmds, clean_base, timeout=float(timeout)
        )
        result["baseline_duration_ms"] = round(base_ms, 3)
        if not base_ok:
            reason = "timed out" if base_to else f"exited non-zero ({base_rc})"
            errors.append(
                f"[BROKEN_PROBE_SELF_ORACLE_FAIL] Probe {reason} on clean-room baseline copy: {base_msg}"
            )
            return result
        result["baseline_passed"] = True

        mut_timeout = min(float(timeout), max(2.0, (base_ms / 1000.0) * 5.0 + 1.5))
        if mutant_dir is not None:
            clean_mut = tmp_root / "mutant_dir"
            _copy_workspace_tree(mutant_dir.resolve(), clean_mut)
            m_ok, m_rc, m_to, m_msg, m_ms = _run_probe_commands(parsed_cmds, clean_mut, timeout=mut_timeout)
            killed = not m_ok
            mutant_outcomes.append(
                {
                    "id": "MUTANT_DIR",
                    "killed": killed,
                    "returncode": m_rc,
                    "timed_out": m_to,
                    "duration_ms": round(m_ms, 3),
                    "detail": m_msg,
                }
            )
            result["mutants_evaluated"] = 1
            result["mutants_killed"] = 1 if killed else 0
            if not killed:
                errors.append(
                    f"[VACUOUS_PROBE_MISSED_MUTANT] Probe exited 0 against mutant directory {mutant_dir}."
                )
        else:
            assert rel_mutate_path is not None
            killed_count = 0
            for idx, (mid, site, mut_src) in enumerate(prepared_mutants, start=1):
                slot = tmp_root / f"auto_mut_{idx}"
                shutil.copytree(clean_base, slot)
                target_in_slot = slot / rel_mutate_path
                target_in_slot.write_text(mut_src, encoding="utf-8")
                m_ok, m_rc, m_to, _, m_ms = _run_probe_commands(parsed_cmds, slot, timeout=mut_timeout)
                killed = not m_ok
                if killed:
                    killed_count += 1
                mutant_outcomes.append(
                    {
                        "id": mid,
                        "file": rel_mutate_path.as_posix(),
                        "lineno": site.lineno,
                        "scope": site.scope,
                        "category": site.category,
                        "original": site.original_snippet,
                        "mutated": site.mutated_snippet,
                        "killed": killed,
                        "returncode": m_rc,
                        "timed_out": m_to,
                        "duration_ms": round(m_ms, 3),
                    }
                )
            result["mutants_evaluated"] = len(prepared_mutants)
            result["mutants_killed"] = killed_count
            if killed_count == 0:
                missed = ", ".join(
                    f"{o['id']}({o['original']}->{o['mutated']}@L{o['lineno']})" for o in mutant_outcomes
                )
                errors.append(
                    f"[VACUOUS_PROBE_MISSED_MUTANT] Probe exited 0 on all {len(prepared_mutants)} AST mutants "
                    f"in {rel_mutate_path.as_posix()}: {missed}"
                )

    passed = len(errors) == 0
    result["passed"] = passed
    base_sha = _hash_workspace_tree(resolved_base)
    ts_utc = datetime.datetime.now(datetime.timezone.utc).isoformat()
    receipt_core = {
        "gate": "verify-probe",
        "baseline_dir": str(resolved_base),
        "baseline_sha256": base_sha,
        "probe_cmds": cleaned_cmds,
        "mode": "mutant_dir" if mutant_dir is not None else "auto_mutate",
        "mutants_evaluated": result["mutants_evaluated"],
        "mutants_killed": result["mutants_killed"],
        "exit_code": 0 if passed else 1,
        "timestamp_utc": ts_utc,
    }
    receipt_sha = hashlib.sha256(json.dumps(receipt_core, sort_keys=True).encode("utf-8")).hexdigest()
    receipt = {**receipt_core, "receipt_sha256": receipt_sha}
    result["receipt"] = receipt

    if receipt_out is not None:
        try:
            receipt_out.parent.mkdir(parents=True, exist_ok=True)
            receipt_out.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
        except OSError as exc:
            errors.append(f"[IO_ERROR] Failed writing receipt {receipt_out}: {exc}")
            result["passed"] = False

    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="verify_probe.py",
        description="Two-sided clean-room probe calibration (self-oracle baseline pass + mutant kill).",
    )
    parser.add_argument(
        "--probe-cmd",
        dest="probe_cmd",
        action="append",
        default=[],
        required=True,
        help="Probe command to calibrate (repeatable).",
    )
    parser.add_argument("--baseline-dir", type=Path, required=True, help="Baseline directory (must exit 0).")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--mutant-dir", type=Path, default=None, help="Mutated directory (must exit != 0).")
    group.add_argument(
        "--auto-mutate",
        type=str,
        default=None,
        help="Relative Python path under --baseline-dir for up to --max-mutants single-site AST mutants.",
    )
    parser.add_argument("--max-mutants", type=int, default=3, help="Max AST mutants to generate (default: 3).")
    parser.add_argument("--timeout", type=float, default=15.0, help="Per-command timeout in seconds.")
    parser.add_argument("--receipt-out", type=Path, default=None, help="Optional receipt JSON output path.")
    parser.add_argument("--json", action="store_true", help="Emit JSON report.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    report = audit_verify_probe(
        args.probe_cmd,
        args.baseline_dir,
        mutant_dir=args.mutant_dir,
        auto_mutate=args.auto_mutate,
        max_mutants=args.max_mutants,
        timeout=args.timeout,
        receipt_out=args.receipt_out,
    )
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        status = "PASS" if report["passed"] else "FAIL"
        print(
            f"[{status}] {report['command']} baseline={report['baseline_passed']} "
            f"killed={report['mutants_killed']}/{report['mutants_evaluated']}"
        )
        for err in report["errors"]:
            print(f"  - {err}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
