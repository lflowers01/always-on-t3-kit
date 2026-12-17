#!/usr/bin/env python3
"""AST and token detector for silent quality hazards in shipped Python code.

Designed as a zero-dependency drop-in subcommand (`code-hygiene` / `silent-hazard`)
for `cook_audit.py`.
"""

from __future__ import annotations

import argparse
import ast
import io
import json
import os
import re
import sys
import tokenize
from pathlib import Path
from typing import Any, Sequence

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
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
    }
)
TEST_DIR_NAMES = frozenset({"test", "tests", "__tests__", "fixtures"})
MUTABLE_CALL_NAMES = frozenset(
    {"list", "dict", "set", "defaultdict", "OrderedDict", "Counter", "deque", "bytearray"}
)
ABSTRACT_DECORATORS = frozenset(
    {
        "abstractmethod",
        "abstractclassmethod",
        "abstractstaticmethod",
        "abstractproperty",
        "overload",
    }
)
ABSTRACT_BASE_NAMES = frozenset({"ABC", "ABCMeta", "Protocol", "Exception", "BaseException"})
NOOP_DUNDER_ALLOWLIST = frozenset(
    {"__init__", "__enter__", "__exit__", "__aenter__", "__aexit__", "__del__", "close"}
)
BROAD_EXC_NAMES = frozenset({"Exception", "BaseException"})
PRAGMA_IGNORE_RE = re.compile(r"#\s*(?:hygiene\s*:\s*ignore|noqa)\b", re.IGNORECASE)
UPPER_MARKER_RE = re.compile(r"(?<!`)\b(TODO|FIXME|XXX)\b(?!`)")
COLON_MARKER_RE = re.compile(r"(?<!`)\b(todo|fixme|xxx)\s*[:(\[]", re.IGNORECASE)


def _is_test_file(path: Path, root: Path | None = None) -> bool:
    name = path.name.lower()
    if name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py":
        return True
    rel_parts = path.relative_to(root).parts[:-1] if root and path.is_relative_to(root) else ()
    return any(p.lower() in TEST_DIR_NAMES for p in rel_parts)


def _iter_python_files(target: Path, include_tests: bool) -> list[Path]:
    if target.is_file():
        return [target] if target.suffix.lower() == ".py" else []
    found: list[Path] = []
    for root_str, dirs, files in os.walk(target):
        dirs[:] = sorted(
            d
            for d in dirs
            if d not in IGNORED_WALK_DIRS and (include_tests or d.lower() not in TEST_DIR_NAMES)
        )
        for fname in sorted(files):
            fpath = Path(root_str) / fname
            if fpath.suffix.lower() != ".py":
                continue
            if not include_tests and _is_test_file(fpath, root=target):
                continue
            found.append(fpath)
    return found


def _decorator_name(node: ast.expr) -> str:
    if isinstance(node, ast.Call):
        node = node.func
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _base_name(node: ast.expr) -> str:
    if isinstance(node, ast.Subscript):
        node = node.value
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _is_trivial_swallow_body(stmts: list[ast.stmt]) -> bool:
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


def _body_reraises(stmts: list[ast.stmt]) -> bool:
    for stmt in stmts:
        for child in ast.walk(stmt):
            if isinstance(child, ast.Raise):
                return True
    return False


def _catches_broad_exception(exc_type: ast.expr | None) -> bool:
    if exc_type is None:
        return True
    if isinstance(exc_type, ast.Name):
        return exc_type.id in BROAD_EXC_NAMES
    if isinstance(exc_type, ast.Tuple):
        return any(_catches_broad_exception(elt) for elt in exc_type.elts)
    return False


def _extract_type_names(type_expr: ast.expr) -> set[str]:
    if isinstance(type_expr, ast.Name):
        return {type_expr.id}
    if isinstance(type_expr, ast.Tuple):
        out: set[str] = set()
        for elt in type_expr.elts:
            out.update(_extract_type_names(elt))
        return out
    if isinstance(type_expr, ast.BinOp) and isinstance(type_expr.op, ast.BitOr):
        return _extract_type_names(type_expr.left) | _extract_type_names(type_expr.right)
    return set()


def _is_isinstance_bool_call(node: ast.AST) -> str | None:
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "isinstance"
        and len(node.args) == 2
        and _extract_type_names(node.args[1]) == {"bool"}
    ):
        return ast.unparse(node.args[0])
    if isinstance(node, ast.Compare) and len(node.ops) == 1 and len(node.comparators) == 1:
        if isinstance(node.ops[0], ast.Is):
            left_s = ast.unparse(node.left)
            right_s = ast.unparse(node.comparators[0])
            if left_s.startswith("type(") and left_s.endswith(")") and right_s == "bool":
                return left_s[5:-1].strip()
    return None


def _bool_excluded_when_true(expr: ast.expr) -> set[str]:
    """Targets guaranteed NOT to be bool when `expr` evaluates to True."""
    if isinstance(expr, ast.UnaryOp) and isinstance(expr.op, ast.Not):
        return _bool_excluded_when_false(expr.operand)
    if isinstance(expr, ast.BoolOp) and isinstance(expr.op, ast.And):
        out: set[str] = set()
        for v in expr.values:
            out.update(_bool_excluded_when_true(v))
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


def _bool_excluded_when_false(expr: ast.expr) -> set[str]:
    """Targets guaranteed NOT to be bool when `expr` evaluates to False."""
    direct = _is_isinstance_bool_call(expr)
    if direct is not None:
        return {direct}
    if isinstance(expr, ast.UnaryOp) and isinstance(expr.op, ast.Not):
        return _bool_excluded_when_true(expr.operand)
    if isinstance(expr, ast.BoolOp) and isinstance(expr.op, ast.Or):
        out: set[str] = set()
        for v in expr.values:
            out.update(_bool_excluded_when_false(v))
        return out
    return set()


def _expr_guards_bool_for_call(ancestors: list[ast.AST], call_node: ast.Call, target_s: str) -> bool:
    for idx, anc in enumerate(ancestors):
        if isinstance(anc, ast.BoolOp) and isinstance(anc.op, ast.And):
            if target_s in _bool_excluded_when_true(anc):
                return True
        elif isinstance(anc, ast.BoolOp) and isinstance(anc.op, ast.Or):
            # Safe if `call_node` is negated inside an `or` that also tests `isinstance(x, bool)`
            later = ancestors[idx + 1 :] + [call_node]
            is_negated = any(isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.Not) for n in later)
            if is_negated and target_s in _bool_excluded_when_false(anc):
                return True
        elif isinstance(anc, ast.IfExp):
            if target_s in _bool_excluded_when_false(anc.test) or target_s in _bool_excluded_when_true(anc.test):
                return True
    return False


def _block_unconditionally_exits(stmts: list[ast.stmt]) -> bool:
    if not stmts:
        return False
    last = stmts[-1]
    if isinstance(last, (ast.Return, ast.Raise, ast.Continue, ast.Break)):
        return True
    if isinstance(last, ast.If):
        return _block_unconditionally_exits(last.body) and _block_unconditionally_exits(last.orelse)
    return False


def _is_mutable_default(node: ast.expr | None) -> str | None:
    if node is None:
        return None
    if isinstance(node, (ast.List, ast.ListComp)):
        return "list literal"
    if isinstance(node, (ast.Dict, ast.DictComp)):
        return "dict literal"
    if isinstance(node, (ast.Set, ast.SetComp)):
        return "set literal"
    if isinstance(node, ast.Call):
        cname = _decorator_name(node.func)
        if cname in MUTABLE_CALL_NAMES:
            return f"{cname}() call"
    return None


def _is_not_implemented_raise(stmt: ast.stmt) -> bool:
    if not isinstance(stmt, ast.Raise) or stmt.exc is None:
        return False
    exc = stmt.exc
    if isinstance(exc, ast.Call):
        exc = exc.func
    return isinstance(exc, ast.Name) and exc.id == "NotImplementedError"


class _HygieneVisitor(ast.NodeVisitor):
    def __init__(self, rel_file: str, lines: list[str], ignore_rules: set[str], fail_on_todo: bool) -> None:
        self.rel_file = rel_file
        self.lines = lines
        self.ignore_rules = ignore_rules
        self.fail_on_todo = fail_on_todo
        self.findings: list[dict[str, Any]] = []
        self.scope_stack: list[str] = []
        self.class_is_abstract_stack: list[bool] = []
        self.expr_ancestors: list[ast.AST] = []
        self.stmt_Dominated_bool_guards: list[set[str]] = [set()]

    def _line_ignored(self, lineno: int) -> bool:
        if 1 <= lineno <= len(self.lines):
            return bool(PRAGMA_IGNORE_RE.search(self.lines[lineno - 1]))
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
        inherited = set(self.stmt_Dominated_bool_guards[-1])
        self.stmt_Dominated_bool_guards.append(inherited)
        try:
            for stmt in stmts:
                self.visit(stmt)
                if isinstance(stmt, ast.If) and _block_unconditionally_exits(stmt.body):
                    self.stmt_Dominated_bool_guards[-1].update(_bool_excluded_when_false(stmt.test))
        finally:
            self.stmt_Dominated_bool_guards.pop()

    def visit_Module(self, node: ast.Module) -> None:
        self._visit_stmt_block(node.body)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        is_abs = any(_base_name(b) in ABSTRACT_BASE_NAMES for b in node.bases) or any(
            kw.arg == "metaclass" and _base_name(kw.value) in ABSTRACT_BASE_NAMES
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
            mut_kind = _is_mutable_default(default_node)
            if mut_kind:
                arg_name = pos_args[defaults_offset + idx].arg
                self._record(
                    "MUTABLE_DEFAULT_ARG",
                    default_node.lineno,
                    default_node.col_offset,
                    f"Function '{node.name}' parameter '{arg_name}' uses mutable default ({mut_kind}); default to None and initialize inside body.",
                )
        for kw_arg, kw_def in zip(node.args.kwonlyargs, node.args.kw_defaults):
            mut_kind = _is_mutable_default(kw_def)
            if mut_kind and kw_def is not None:
                self._record(
                    "MUTABLE_DEFAULT_ARG",
                    kw_def.lineno,
                    kw_def.col_offset,
                    f"Function '{node.name}' kw-only parameter '{kw_arg.arg}' uses mutable default ({mut_kind}); default to None and initialize inside body.",
                )

        decs = {_decorator_name(d) for d in node.decorator_list}
        in_abs_class = bool(self.class_is_abstract_stack and self.class_is_abstract_stack[-1])
        if not (decs & ABSTRACT_DECORATORS) and not in_abs_class and node.name not in NOOP_DUNDER_ALLOWLIST:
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
                elif _is_not_implemented_raise(only):
                    self._record(
                        "UNFINISHED_STUB",
                        only.lineno,
                        only.col_offset,
                        f"Non-abstract function '{node.name}' raises NotImplementedError without @abstractmethod.",
                    )

        self.scope_stack.append(node.name)
        self.stmt_Dominated_bool_guards.append(set())
        try:
            for dec in node.decorator_list:
                self.visit(dec)
            self._visit_stmt_block(node.body)
        finally:
            self.stmt_Dominated_bool_guards.pop()
            self.scope_stack.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_func(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_func(node)

    def visit_If(self, node: ast.If) -> None:
        self.expr_ancestors.append(node.test)
        self.visit(node.test)
        self.expr_ancestors.pop()

        # Propagate polarity-sound bool exclusions into body (test True) and orelse (test False)
        neg_bool_targets = _bool_excluded_when_true(node.test)
        pos_bool_targets = _bool_excluded_when_false(node.test)

        base_guards = set(self.stmt_Dominated_bool_guards[-1])
        self.stmt_Dominated_bool_guards.append(base_guards | neg_bool_targets)
        try:
            self._visit_stmt_block(node.body)
        finally:
            self.stmt_Dominated_bool_guards.pop()

        if node.orelse:
            self.stmt_Dominated_bool_guards.append(base_guards | pos_bool_targets)
            try:
                self._visit_stmt_block(node.orelse)
            finally:
                self.stmt_Dominated_bool_guards.pop()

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
            if handler.type is None and not _body_reraises(handler.body):
                self._record(
                    "BARE_EXCEPT",
                    handler.lineno,
                    handler.col_offset,
                    "Bare 'except:' catches SystemExit/KeyboardInterrupt and masks failures; catch specific exceptions or re-raise.",
                )
            elif (
                handler.type is not None
                and _catches_broad_exception(handler.type)
                and _is_trivial_swallow_body(handler.body)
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
            checked_types = _extract_type_names(node.args[1])
            if "int" in checked_types and "bool" not in checked_types:
                target_s = ast.unparse(node.args[0])
                guarded_in_expr = _expr_guards_bool_for_call(
                    self.expr_ancestors, node, target_s
                )
                guarded_in_flow = target_s in self.stmt_Dominated_bool_guards[-1]
                if not guarded_in_expr and not guarded_in_flow:
                    self._record(
                        "BOOL_UNSAFE_ISINSTANCE_INT",
                        node.lineno,
                        node.col_offset,
                        f"isinstance({target_s}, {ast.unparse(node.args[1])}) accepts booleans because bool subclasses int; pair with 'not isinstance({target_s}, bool)'.",
                    )
        self.generic_visit(node)


def _scan_todo_comments(
    source: str,
    rel_file: str,
    lines: list[str],
    ignore_rules: set[str],
) -> list[dict[str, Any]]:
    if "TODO_COMMENT" in ignore_rules:
        return []
    out: list[dict[str, Any]] = []
    try:
        tokens = tokenize.generate_tokens(io.StringIO(source).readline)
        for tok in tokens:
            if tok.type != tokenize.COMMENT:
                continue
            lineno, col = tok.start
            if 1 <= lineno <= len(lines) and PRAGMA_IGNORE_RE.search(lines[lineno - 1]):
                continue
            comment_text = tok.string
            m = UPPER_MARKER_RE.search(comment_text) or COLON_MARKER_RE.search(comment_text)
            if m:
                marker = m.group(1).upper()
                out.append(
                    {
                        "rule": "TODO_COMMENT",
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
        ignored.add("TODO_COMMENT")

    result: dict[str, Any] = {
        "command": command_name,
        "target": str(target_path),
        "files_scanned": 0,
        "lines_scanned": 0,
        "hazard_count": 0,
        "counts_by_rule": counts_by_rule,
        "findings": findings,
        "passed": False,
        "errors": errors,
    }

    if not target_path.exists():
        errors.append(f"[FILE_NOT_FOUND] Target path does not exist: {target_path}")
        return result

    py_files = _iter_python_files(target_path, include_tests=include_tests)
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
            finding = {
                "rule": "SYNTAX_ERROR",
                "file": rel,
                "line": exc.lineno or 1,
                "col": exc.offset or 0,
                "scope": "<module>",
                "message": f"SyntaxError: {exc.msg}",
            }
            findings.append(finding)
            continue

        visitor = _HygieneVisitor(rel, lines, ignored, fail_on_todo=fail_on_todo)
        visitor.visit(tree)
        file_findings = visitor.findings + _scan_todo_comments(source, rel, lines, ignored)
        file_findings.sort(key=lambda item: (item["line"], item["col"], item["rule"]))
        findings.extend(file_findings)

    for f in findings:
        rule = f["rule"]
        counts_by_rule[rule] = counts_by_rule.get(rule, 0) + 1
        errors.append(f"[{rule}] {f['file']}:{f['line']} ({f['scope']}): {f['message']}")

    result["files_scanned"] = len(py_files)
    result["lines_scanned"] = total_lines
    result["hazard_count"] = len(findings)
    result["passed"] = len(errors) == 0
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="code_hygiene.py",
        description="AST and token detector for silent quality hazards in shipped Python code.",
    )
    parser.add_argument("target", type=Path, help="Python file or directory to scan.")
    parser.add_argument(
        "--include-tests",
        action="store_true",
        help="Scan test_*.py and tests/ directories as well when target is a directory.",
    )
    parser.add_argument(
        "--ignore-rule",
        action="append",
        default=[],
        help="Rule code to ignore (repeatable, e.g. BOOL_UNSAFE_ISINSTANCE_INT).",
    )
    parser.add_argument(
        "--no-fail-on-todo",
        action="store_true",
        help="Suppress TODO/FIXME/XXX comment failures.",
    )
    parser.add_argument("--json", action="store_true", help="Emit structured JSON report.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    report = audit_code_hygiene(
        args.target,
        include_tests=args.include_tests,
        ignore_rules=args.ignore_rule,
        fail_on_todo=not args.no_fail_on_todo,
    )
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        status = "PASS" if report["passed"] else "FAIL"
        print(f"[{status}] {report['command']} files={report['files_scanned']} hazards={report['hazard_count']}")
        for err in report["errors"]:
            print(f"  - {err}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
