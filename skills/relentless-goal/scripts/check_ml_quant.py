#!/usr/bin/env python3
"""Pure-stdlib ML, signal-processing, and quantitative backtest integrity auditor.

Implements `audit_check_ml_quant(target_path, *, metrics_json=None, require_friction=False)`
for `cook_audit.py check-ml-quant`.
"""

from __future__ import annotations

import argparse
import ast
import io
import json
import re
import sys
from pathlib import Path
from typing import Any, Sequence

IGNORED_DIRS = frozenset(
    {".git", "__pycache__", "node_modules", ".venv", "venv", ".mypy_cache", ".pytest_cache"}
)

PREPROCESSOR_CLASS_PATTERNS = (
    "scaler",
    "normalizer",
    "vectorizer",
    "tfidf",
    "imputer",
    "pca",
    "selectkbest",
    "variance",
    "discretizer",
    "powertransformer",
    "quantiletransformer",
    "polynomialfeatures",
)

PREPROCESSOR_VAR_PATTERNS = (
    "scaler",
    "normalizer",
    "vectorizer",
    "tfidf",
    "imputer",
    "pca",
    "preprocessor",
    "transformer",
)

SPLIT_CALL_NAMES = frozenset(
    {
        "train_test_split",
        "TimeSeriesSplit",
        "GroupKFold",
        "StratifiedGroupKFold",
        "KFold",
        "StratifiedKFold",
        "temporal_split",
        "time_split",
        "walk_forward_split",
        "purged_kfold",
    }
)

TEMPORAL_TOKEN_RE = re.compile(
    r"(?:^|_)(?:timestamp|timestamps|datetime|timeseries|time_series|ohlcv|ohlc|"
    r"vwap|candle|candles|bar|bars|tick|ticks|epoch|epochs|lookback|horizon|"
    r"return|returns|price|prices|close|open|high|low|volume|dtw|signal|signals|"
    r"waveform|audio|ecg|eeg|sensor)(?:$|_)|^(?:ts|dt)$",
    re.IGNORECASE,
)

FEATURE_IDENTIFIER_RE = re.compile(
    r"^(?:x|x_.*|.*_x|feat.*|.*_feat.*|feature.*|.*_feature.*|"
    r"signal.*|.*_signal.*|input.*|.*_input.*|obs.*|indicator.*)$",
    re.IGNORECASE,
)

TARGET_IDENTIFIER_RE = re.compile(
    r"^(?:y|y_.*|.*_y|target.*|.*_target.*|label.*|.*_label.*|"
    r"fwd_ret.*|forward_ret.*|future_ret.*|next_ret.*|gt|ground_truth.*)$",
    re.IGNORECASE,
)

STRATEGY_METRIC_KEYS = frozenset(
    {
        "sharpe",
        "sharpe_ratio",
        "pnl",
        "total_pnl",
        "net_pnl",
        "sortino",
        "sortino_ratio",
        "win_rate",
        "cagr",
        "calmar",
        "profit_factor",
    }
)

BACKTEST_CONTEXT_KEYS = frozenset(
    {
        "fee_bps",
        "commission",
        "commission_bps",
        "slippage_bps",
        "slippage",
        "spread_bps",
        "sample_trades",
        "num_trades",
        "trade_count",
        "trades",
        "backtest",
    }
)

FEE_KEYS = ("fee_bps", "commission", "commission_bps", "fees", "trading_fee_bps", "cost_bps")
SLIPPAGE_KEYS = ("slippage_bps", "slippage", "spread_bps", "half_spread_bps")
TRADE_COUNT_KEYS = ("sample_trades", "num_trades", "trade_count", "n_trades", "total_trades")

DATA_LOAD_FUNCS = frozenset(
    {
        "read_csv",
        "read_parquet",
        "read_feather",
        "read_json",
        "read_pickle",
        "read_table",
        "loadtxt",
        "genfromtxt",
        "load",
        "open",
        "load_dataset",
        "TensorDataset",
        "Dataset",
    }
)

TRAIN_VAR_RE = re.compile(
    r"^(?:train|train_.*|.*_train|x_train|y_train|df_train|train_df|"
    r"train_data|train_dataset|train_loader|train_set|tr_data|dtrain)$",
    re.IGNORECASE,
)

EVAL_VAR_RE = re.compile(
    r"^(?:eval|eval_.*|.*_eval|test|test_.*|.*_test|val|val_.*|.*_val|"
    r"valid|valid_.*|.*_valid|x_test|y_test|x_val|y_val|df_test|test_df|"
    r"df_val|val_df|eval_df|df_eval|test_data|test_dataset|test_loader|"
    r"eval_data|eval_dataset|eval_loader|val_data|val_dataset|val_loader|"
    r"test_set|eval_set|val_set|dtest|deval|dval)$",
    re.IGNORECASE,
)


def _iter_target_files(target_path: Path) -> list[Path]:
    if target_path.is_file():
        return [target_path]
    files: list[Path] = []
    if target_path.is_dir():
        for p in sorted(target_path.rglob("*")):
            if any(part in IGNORED_DIRS for part in p.parts):
                continue
            if p.is_file() and p.suffix.lower() in {".py", ".json"}:
                files.append(p)
    return files


def _call_func_name(node: ast.Call) -> str:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return ""


def _call_full_name(node: ast.Call) -> str:
    parts: list[str] = []
    curr: ast.AST = node.func
    while isinstance(curr, ast.Attribute):
        parts.append(curr.attr)
        curr = curr.value
    if isinstance(curr, ast.Name):
        parts.append(curr.id)
    return ".".join(reversed(parts))


def _is_preprocessor_expr(expr: ast.AST, preproc_vars: set[str]) -> bool:
    if isinstance(expr, ast.Name):
        low = expr.id.lower()
        if expr.id in preproc_vars:
            return True
        return any(pat in low for pat in PREPROCESSOR_VAR_PATTERNS)
    if isinstance(expr, ast.Call):
        cname = _call_func_name(expr).lower()
        if cname == "pipeline":
            return False
        return any(pat in cname for pat in PREPROCESSOR_CLASS_PATTERNS)
    if isinstance(expr, ast.Attribute):
        return any(pat in expr.attr.lower() for pat in PREPROCESSOR_VAR_PATTERNS)
    return False


def _is_train_scoped_arg(arg: ast.AST, split_outputs: set[str]) -> bool:
    """Return True if the argument passed to .fit / .fit_transform is already train-split."""
    for sub in ast.walk(arg):
        if isinstance(sub, ast.Name):
            if sub.id in split_outputs or TRAIN_VAR_RE.match(sub.id):
                return True
        elif isinstance(sub, ast.Constant) and isinstance(sub.value, str):
            if TRAIN_VAR_RE.match(sub.value):
                return True
    if isinstance(arg, ast.Subscript):
        # Check if subscript slices by train_idx or train mask
        slice_node = arg.slice
        for sub in ast.walk(slice_node):
            if isinstance(sub, ast.Name) and (
                "train" in sub.id.lower() or sub.id in split_outputs
            ):
                return True
    return False


def _is_temporal_slice_assign(stmt: ast.stmt) -> tuple[bool, set[str]]:
    """Detect manual train/test slicing such as `train = df.iloc[:split]` or `X_train, X_test = X[:n], X[n:]`."""
    targets_out: set[str] = set()
    if not isinstance(stmt, (ast.Assign, ast.AnnAssign)):
        return False, targets_out

    targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
    value = stmt.value
    if value is None:
        return False, targets_out

    target_names: list[str] = []
    for tgt in targets:
        for node in ast.walk(tgt):
            if isinstance(node, ast.Name):
                target_names.append(node.id)

    has_split_target = any(
        TRAIN_VAR_RE.match(n) or EVAL_VAR_RE.match(n) for n in target_names
    )
    if not has_split_target:
        return False, targets_out

    has_slice = any(isinstance(sub, ast.Slice) for sub in ast.walk(value))
    if has_slice:
        for n in target_names:
            if TRAIN_VAR_RE.match(n):
                targets_out.add(n)
        return True, targets_out
    return False, targets_out


def _check_scope_pre_split_leakage(
    stmts: list[ast.stmt],
    file_label: str,
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    preproc_vars: set[str] = set()
    split_outputs: set[str] = set()
    pre_split_fits: list[tuple[int, str, str]] = []
    split_seen_lines: list[int] = []

    for stmt in stmts:
        # Check if statement defines a preprocessor variable
        if isinstance(stmt, (ast.Assign, ast.AnnAssign)) and stmt.value is not None:
            targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
            if isinstance(stmt.value, ast.Call):
                cname = _call_func_name(stmt.value).lower()
                if cname != "pipeline" and any(pat in cname for pat in PREPROCESSOR_CLASS_PATTERNS):
                    for tgt in targets:
                        if isinstance(tgt, ast.Name):
                            preproc_vars.add(tgt.id)

        # Check if statement performs a train/test split or temporal split slice
        stmt_has_split = False
        for sub in ast.walk(stmt):
            if isinstance(sub, ast.Call):
                fn = _call_func_name(sub)
                if fn in SPLIT_CALL_NAMES or (
                    fn == "split" and isinstance(sub.func, ast.Attribute)
                ):
                    stmt_has_split = True
                    split_seen_lines.append(getattr(sub, "lineno", getattr(stmt, "lineno", 1)))
                    if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
                        targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
                        for tgt in targets:
                            for nm in ast.walk(tgt):
                                if isinstance(nm, ast.Name):
                                    split_outputs.add(nm.id)
            elif isinstance(sub, ast.For):
                # e.g., `for train_idx, val_idx in tscv.split(X):`
                if isinstance(sub.iter, ast.Call) and _call_func_name(sub.iter) == "split":
                    stmt_has_split = True
                    split_seen_lines.append(getattr(sub, "lineno", 1))
                    for nm in ast.walk(sub.target):
                        if isinstance(nm, ast.Name):
                            split_outputs.add(nm.id)

        is_slice_split, slice_train_vars = _is_temporal_slice_assign(stmt)
        if is_slice_split:
            stmt_has_split = True
            split_seen_lines.append(getattr(stmt, "lineno", 1))
            split_outputs.update(slice_train_vars)

        # Check for .fit(...) or .fit_transform(...) calls on preprocessors
        if not stmt_has_split and not split_seen_lines:
            for sub in ast.walk(stmt):
                if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute):
                    method = sub.func.attr
                    if method in {"fit", "fit_transform"}:
                        receiver = sub.func.value
                        if _is_preprocessor_expr(receiver, preproc_vars):
                            first_arg = sub.args[0] if sub.args else None
                            if first_arg is None or not _is_train_scoped_arg(first_arg, split_outputs):
                                arg_src = ast.unparse(first_arg) if first_arg is not None else ""
                                recv_src = ast.unparse(receiver)
                                pre_split_fits.append(
                                    (
                                        getattr(sub, "lineno", getattr(stmt, "lineno", 1)),
                                        f"{recv_src}.{method}({arg_src})",
                                        arg_src,
                                    )
                                )

    if split_seen_lines and pre_split_fits:
        first_split_line = min(split_seen_lines)
        for fit_line, call_repr, _ in pre_split_fits:
            if fit_line <= first_split_line:
                findings.append(
                    {
                        "code": "PRE_SPLIT_DATA_LEAKAGE",
                        "file": file_label,
                        "line": fit_line,
                        "message": (
                            f"[PRE_SPLIT_DATA_LEAKAGE] {file_label}:{fit_line}: "
                            f"Preprocessor call `{call_repr}` fitted on unsplit dataset "
                            f"before split at line {first_split_line}."
                        ),
                    }
                )
    return findings


def _has_temporal_context(tree: ast.AST) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and TEMPORAL_TOKEN_RE.search(node.id):
            return True
        if isinstance(node, ast.Attribute) and TEMPORAL_TOKEN_RE.search(node.attr):
            return True
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if len(node.value) <= 64 and TEMPORAL_TOKEN_RE.search(node.value):
                return True
        if isinstance(node, ast.arg) and TEMPORAL_TOKEN_RE.search(node.arg):
            return True
    return False


def _check_temporal_shuffle_leakage(
    tree: ast.AST,
    file_label: str,
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    temporal_in_module = _has_temporal_context(tree)

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = _call_func_name(node)
        lineno = getattr(node, "lineno", 1)

        if fn == "train_test_split":
            shuffle_kw = None
            for kw in node.keywords:
                if kw.arg == "shuffle":
                    shuffle_kw = kw.value
                    break

            if isinstance(shuffle_kw, ast.Constant) and shuffle_kw.value is True:
                findings.append(
                    {
                        "code": "TEMPORAL_SHUFFLE_LEAKAGE",
                        "file": file_label,
                        "line": lineno,
                        "message": (
                            f"[TEMPORAL_SHUFFLE_LEAKAGE] {file_label}:{lineno}: "
                            f"`train_test_split(..., shuffle=True)` destroys temporal ordering "
                            f"and leaks future context into training folds."
                        ),
                    }
                )
            elif shuffle_kw is None and temporal_in_module:
                findings.append(
                    {
                        "code": "TEMPORAL_SHUFFLE_LEAKAGE",
                        "file": file_label,
                        "line": lineno,
                        "message": (
                            f"[TEMPORAL_SHUFFLE_LEAKAGE] {file_label}:{lineno}: "
                            f"`train_test_split(...)` omits `shuffle=False` (defaults to `shuffle=True`) "
                            f"while temporal/series identifiers are in scope."
                        ),
                    }
                )

        elif fn in {"KFold", "StratifiedKFold", "RepeatedKFold"}:
            shuffle_kw = None
            for kw in node.keywords:
                if kw.arg == "shuffle":
                    shuffle_kw = kw.value
                    break
            if isinstance(shuffle_kw, ast.Constant) and shuffle_kw.value is True:
                findings.append(
                    {
                        "code": "TEMPORAL_SHUFFLE_LEAKAGE",
                        "file": file_label,
                        "line": lineno,
                        "message": (
                            f"[TEMPORAL_SHUFFLE_LEAKAGE] {file_label}:{lineno}: "
                            f"`{fn}(..., shuffle=True)` used instead of `TimeSeriesSplit` "
                            f"or grouped subject split."
                        ),
                    }
                )

    return findings


def _extract_negative_int(node: ast.AST) -> int | None:
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        if (
            isinstance(node.operand, ast.Constant)
            and isinstance(node.operand.value, (int, float))
            and not isinstance(node.operand.value, bool)
        ):
            val = node.operand.value
            if val > 0:
                return -int(val)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        if node.value < 0:
            return int(node.value)
    return None


def _classify_lhs_target(lhs: ast.AST) -> str:
    """Classify assignment target as 'target', 'feature', or 'unknown'."""
    candidates: list[str] = []
    if isinstance(lhs, ast.Name):
        candidates.append(lhs.id)
    elif isinstance(lhs, ast.Subscript):
        if isinstance(lhs.value, ast.Name):
            base_name = lhs.value.id
            if TARGET_IDENTIFIER_RE.match(base_name):
                return "target"
            if FEATURE_IDENTIFIER_RE.match(base_name):
                return "feature"
        slice_node = lhs.slice
        if isinstance(slice_node, ast.Constant) and isinstance(slice_node.value, str):
            candidates.append(slice_node.value)
        else:
            for sub in ast.walk(slice_node):
                if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                    candidates.append(sub.value)
                elif isinstance(sub, ast.Name):
                    candidates.append(sub.id)
    elif isinstance(lhs, ast.Attribute):
        candidates.append(lhs.attr)
        if isinstance(lhs.value, ast.Name):
            candidates.append(lhs.value.id)

    for cand in candidates:
        if TARGET_IDENTIFIER_RE.match(cand):
            return "target"
    for cand in candidates:
        if FEATURE_IDENTIFIER_RE.match(cand):
            return "feature"
    return "unknown"


def _has_negative_shift_or_roll(expr: ast.AST) -> tuple[bool, str]:
    for sub in ast.walk(expr):
        if not isinstance(sub, ast.Call):
            continue
        fn = _call_func_name(sub)
        full_fn = _call_full_name(sub)
        if fn == "shift":
            arg = sub.args[0] if sub.args else None
            if arg is None:
                for kw in sub.keywords:
                    if kw.arg == "periods":
                        arg = kw.value
                        break
            if arg is not None and _extract_negative_int(arg) is not None:
                return True, ast.unparse(sub)
        elif fn == "roll" and ("np." in full_fn or "numpy." in full_fn or isinstance(sub.func, ast.Attribute)):
            shift_arg = sub.args[1] if len(sub.args) >= 2 else None
            if shift_arg is None:
                for kw in sub.keywords:
                    if kw.arg == "shift":
                        shift_arg = kw.value
                        break
            if shift_arg is not None and _extract_negative_int(shift_arg) is not None:
                return True, ast.unparse(sub)
    return False, ""


def _check_lookahead_shift_leakage(
    tree: ast.AST,
    file_label: str,
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    tainted_vars: dict[str, tuple[int, str]] = {}

    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            has_neg, call_str = _has_negative_shift_or_roll(node.value)
            lineno = getattr(node, "lineno", 1)

            if has_neg:
                for tgt in targets:
                    role = _classify_lhs_target(tgt)
                    if role == "feature":
                        findings.append(
                            {
                                "code": "LOOKAHEAD_SHIFT_LEAKAGE",
                                "file": file_label,
                                "line": lineno,
                                "message": (
                                    f"[LOOKAHEAD_SHIFT_LEAKAGE] {file_label}:{lineno}: "
                                    f"Forward-peeking `{call_str}` assigned into feature target "
                                    f"`{ast.unparse(tgt)}`."
                                ),
                            }
                        )
                    elif role == "unknown" and isinstance(tgt, ast.Name):
                        tainted_vars[tgt.id] = (lineno, call_str)
            else:
                # Check if an already-tainted variable is assigned into a feature column
                used_tainted = [
                     sub.id
                    for sub in ast.walk(node.value)
                    if isinstance(sub, ast.Name) and sub.id in tainted_vars
                ]
                if used_tainted:
                    for tgt in targets:
                        if _classify_lhs_target(tgt) == "feature":
                            src_var = used_tainted[0]
                            _, orig_call = tainted_vars[src_var]
                            findings.append(
                                {
                                    "code": "LOOKAHEAD_SHIFT_LEAKAGE",
                                    "file": file_label,
                                    "line": lineno,
                                    "message": (
                                        f"[LOOKAHEAD_SHIFT_LEAKAGE] {file_label}:{lineno}: "
                                        f"Forward-peeking variable `{src_var}` (`{orig_call}`) "
                                        f"assigned into feature `{ast.unparse(tgt)}`."
                                    ),
                                }
                            )

        # Also inspect `.assign(feat_x=df['close'].shift(-1))` keyword arguments
        if isinstance(node, ast.Call) and _call_func_name(node) == "assign":
            lineno = getattr(node, "lineno", 1)
            for kw in node.keywords:
                if kw.arg is not None:
                    has_neg, call_str = _has_negative_shift_or_roll(kw.value)
                    if has_neg and FEATURE_IDENTIFIER_RE.match(kw.arg) and not TARGET_IDENTIFIER_RE.match(kw.arg):
                        findings.append(
                            {
                                "code": "LOOKAHEAD_SHIFT_LEAKAGE",
                                "file": file_label,
                                "line": lineno,
                                "message": (
                                    f"[LOOKAHEAD_SHIFT_LEAKAGE] {file_label}:{lineno}: "
                                    f"Forward-peeking `{call_str}` assigned into feature column `{kw.arg}`."
                                ),
                            }
                        )

    return findings


def _extract_source_signature(expr: ast.AST, path_aliases: dict[str, str]) -> str | None:
    """Extract a normalized source signature from a data loading expression."""
    if isinstance(expr, ast.Call):
        fn = _call_func_name(expr)
        if fn in DATA_LOAD_FUNCS:
            first_arg = expr.args[0] if expr.args else None
            if first_arg is None:
                for kw in expr.keywords:
                    if kw.arg in {"filepath_or_buffer", "path", "file", "fname", "data_files", "dataset"}:
                        first_arg = kw.value
                        break
            if isinstance(first_arg, ast.Constant) and isinstance(first_arg.value, str):
                # Check if split keyword is passed (e.g., load_dataset(..., split='train'))
                split_val = None
                for kw in expr.keywords:
                    if kw.arg in {"split", "subset"} and isinstance(kw.value, ast.Constant):
                        split_val = str(kw.value.value)
                base_sig = f"path:{first_arg.value}"
                return f"{base_sig}#split={split_val}" if split_val else base_sig
            if isinstance(first_arg, ast.Name):
                resolved = path_aliases.get(first_arg.id, f"var:{first_arg.id}")
                split_val = None
                for kw in expr.keywords:
                    if kw.arg in {"split", "subset"} and isinstance(kw.value, ast.Constant):
                        split_val = str(kw.value.value)
                return f"{resolved}#split={split_val}" if split_val else resolved
        elif fn in {"DataLoader", "Dataset", "TensorDataset"} and expr.args:
            inner = expr.args[0]
            if isinstance(inner, ast.Name):
                return path_aliases.get(inner.id, f"dataset_var:{inner.id}")
            return _extract_source_signature(inner, path_aliases)
    elif isinstance(expr, ast.Name):
        return path_aliases.get(expr.id, f"var:{expr.id}")
    return None


def _check_train_on_eval_contamination(
    tree: ast.AST,
    file_label: str,
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    path_aliases: dict[str, str] = {}
    train_sources: dict[str, tuple[int, str]] = {}
    eval_sources: dict[str, tuple[int, str]] = {}

    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if len(targets) != 1 or not isinstance(targets[0], ast.Name):
                continue
            lhs_name = targets[0].id
            lineno = getattr(node, "lineno", 1)

            if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                path_aliases[lhs_name] = f"path:{node.value.value}"
                if TRAIN_VAR_RE.match(lhs_name):
                    train_sources[lhs_name] = (lineno, f"path:{node.value.value}")
                elif EVAL_VAR_RE.match(lhs_name):
                    eval_sources[lhs_name] = (lineno, f"path:{node.value.value}")
                continue

            sig = _extract_source_signature(node.value, path_aliases)
            if sig is not None:
                path_aliases[lhs_name] = sig
                if TRAIN_VAR_RE.match(lhs_name):
                    train_sources[lhs_name] = (lineno, sig)
                elif EVAL_VAR_RE.match(lhs_name):
                    eval_sources[lhs_name] = (lineno, sig)

    # Check if any train_source and eval_source share an identical signature without disjoint slicing
    for eval_var, (eval_line, eval_sig) in eval_sources.items():
        for train_var, (train_line, train_sig) in train_sources.items():
            if eval_sig == train_sig:
                findings.append(
                    {
                        "code": "TRAIN_ON_EVAL_CONTAMINATION",
                        "file": file_label,
                        "line": max(train_line, eval_line),
                        "message": (
                            f"[TRAIN_ON_EVAL_CONTAMINATION] {file_label}:{max(train_line, eval_line)}: "
                            f"Training (`{train_var}`) and evaluation (`{eval_var}`) load identical "
                            f"unsplit data source `{eval_sig}`."
                        ),
                    }
                )

    # Also check direct model.fit(X, y) followed by model.evaluate(X, y) / model.score(X, y) on identical args
    fit_calls: dict[str, tuple[int, str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            method = node.func.attr
            recv = ast.unparse(node.func.value)
            lineno = getattr(node, "lineno", 1)
            if method == "fit" and node.args:
                first_arg = node.args[0]
                arg_sig = (
                    path_aliases.get(first_arg.id, ast.unparse(first_arg))
                    if isinstance(first_arg, ast.Name)
                    else ast.unparse(first_arg)
                )
                fit_calls[recv] = (lineno, arg_sig)
            elif method in {"evaluate", "score", "predict"} and node.args and recv in fit_calls:
                first_arg = node.args[0]
                eval_arg_name = ast.unparse(first_arg)
                eval_sig = (
                    path_aliases.get(first_arg.id, eval_arg_name)
                    if isinstance(first_arg, ast.Name)
                    else eval_arg_name
                )
                fit_line, fit_sig = fit_calls[recv]
                # Flag if evaluating on the exact same dataset variable or file source trained on
                if eval_sig == fit_sig and (method in {"evaluate", "score"} or EVAL_VAR_RE.match(eval_arg_name)):
                    findings.append(
                        {
                            "code": "TRAIN_ON_EVAL_CONTAMINATION",
                            "file": file_label,
                            "line": lineno,
                            "message": (
                                f"[TRAIN_ON_EVAL_CONTAMINATION] {file_label}:{lineno}: "
                                f"`{recv}.{method}({eval_arg_name})` evaluates on the identical "
                                f"data (`{fit_sig}`) passed to `{recv}.fit(...)` at line {fit_line}."
                            ),
                        }
                    )

    return findings


def _ast_dict_to_simple_map(node: ast.Dict) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in zip(node.keys, node.values):
        if isinstance(k, ast.Constant) and isinstance(k.value, str):
            if isinstance(v, ast.Constant) and isinstance(v.value, (int, float, str, bool)):
                out[k.value] = v.value
            elif isinstance(v, ast.UnaryOp) and isinstance(v.op, ast.USub) and isinstance(v.operand, ast.Constant):
                if isinstance(v.operand.value, (int, float)) and not isinstance(v.operand.value, bool):
                    out[k.value] = -v.operand.value
            elif isinstance(v, (ast.List, ast.Tuple)):
                out[k.value] = len(v.elts)
    return out


def _audit_metrics_mapping(
    mapping: dict[str, Any],
    source_label: str,
    line: int,
    require_friction: bool,
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    lower_map: dict[str, Any] = {str(k).lower(): v for k, v in mapping.items()}

    present_strategy_keys = [k for k in lower_map if k in STRATEGY_METRIC_KEYS]
    has_backtest_keys = any(k in lower_map for k in BACKTEST_CONTEXT_KEYS)

    if not present_strategy_keys and not (require_friction and has_backtest_keys):
        return findings

    # Check sample_trades < 5
    for tk in TRADE_COUNT_KEYS:
        if tk in lower_map:
            val = lower_map[tk]
            num_trades: int | float | None = None
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                num_trades = val
            elif isinstance(val, list):
                num_trades = len(val)
            if num_trades is not None and num_trades < 5:
                findings.append(
                    {
                        "code": "UNREALISTIC_ZERO_COST_BACKTEST",
                        "file": source_label,
                        "line": line,
                        "message": (
                            f"[UNREALISTIC_ZERO_COST_BACKTEST] {source_label}:{line}: "
                            f"Backtest reports `{tk}={num_trades}` (< 5 minimum sample trades)."
                        ),
                    }
                )

    # Check zero fee + zero slippage friction
    if present_strategy_keys and (require_friction or has_backtest_keys):
        fee_vals = [
            lower_map[k]
            for k in FEE_KEYS
            if k in lower_map and isinstance(lower_map[k], (int, float)) and not isinstance(lower_map[k], bool)
        ]
        slip_vals = [
            lower_map[k]
            for k in SLIPPAGE_KEYS
            if k in lower_map and isinstance(lower_map[k], (int, float)) and not isinstance(lower_map[k], bool)
        ]

        if fee_vals and slip_vals:
            if all(float(v) == 0.0 for v in fee_vals) and all(float(v) == 0.0 for v in slip_vals):
                findings.append(
                    {
                        "code": "UNREALISTIC_ZERO_COST_BACKTEST",
                        "file": source_label,
                        "line": line,
                        "message": (
                            f"[UNREALISTIC_ZERO_COST_BACKTEST] {source_label}:{line}: "
                            f"Backtest reports strategy metrics ({', '.join(sorted(present_strategy_keys))}) "
                            f"with zero fees and zero slippage."
                        ),
                    }
                )
        elif require_friction and (not fee_vals or not slip_vals):
            if (fee_vals and all(float(v) == 0.0 for v in fee_vals)) or (
                slip_vals and all(float(v) == 0.0 for v in slip_vals)
            ) or (not fee_vals and not slip_vals):
                findings.append(
                    {
                        "code": "UNREALISTIC_ZERO_COST_BACKTEST",
                        "file": source_label,
                        "line": line,
                        "message": (
                            f"[UNREALISTIC_ZERO_COST_BACKTEST] {source_label}:{line}: "
                            f"Strategy metrics ({', '.join(sorted(present_strategy_keys))}) "
                            f"missing non-zero fee and slippage friction under `require_friction=True`."
                        ),
                    }
                )

    return findings


def _walk_json_dicts(
    obj: Any,
    source_label: str,
    require_friction: bool,
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    if isinstance(obj, dict):
        findings.extend(_audit_metrics_mapping(obj, source_label, 1, require_friction))
        # Also merge nested config/metrics dicts if top-level splits `config` and `metrics`
        merged: dict[str, Any] = {}
        for k, v in obj.items():
            if isinstance(v, dict):
                merged.update(v)
            else:
                merged[k] = v
        if merged != obj:
            for f in _audit_metrics_mapping(merged, source_label, 1, require_friction):
                if f not in findings:
                    findings.append(f)
        for v in obj.values():
            if isinstance(v, (dict, list)):
                for f in _walk_json_dicts(v, source_label, require_friction):
                    if f not in findings:
                        findings.append(f)
    elif isinstance(obj, list):
        for item in obj:
            for f in _walk_json_dicts(item, source_label, require_friction):
                if f not in findings:
                    findings.append(f)
    return findings


def _audit_python_file(
    py_path: Path,
    require_friction: bool,
) -> list[dict[str, Any]]:
    file_label = str(py_path)
    try:
        src = py_path.read_text(encoding="utf-8", errors="replace")
        tree = ast.parse(src, filename=file_label)
    except SyntaxError as exc:
        return [
            {
                "code": "SYNTAX_ERROR",
                "file": file_label,
                "line": exc.lineno or 1,
                "message": f"[SYNTAX_ERROR] {file_label}:{exc.lineno or 1}: {exc.msg}",
            }
        ]

    findings: list[dict[str, Any]] = []

    # 1. Pre-split data leakage across module body and each function body
    findings.extend(_check_scope_pre_split_leakage(tree.body, file_label))
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            findings.extend(_check_scope_pre_split_leakage(node.body, file_label))

    # 2. Temporal shuffle leakage
    findings.extend(_check_temporal_shuffle_leakage(tree, file_label))

    # 3. Lookahead shift/roll leakage
    findings.extend(_check_lookahead_shift_leakage(tree, file_label))

    # 4. Unrealistic zero-cost backtest in Python config/metric dicts or keyword calls
    merged_module_consts: dict[str, Any] = {}
    merged_line = 1
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            smap = _ast_dict_to_simple_map(node)
            if smap:
                lineno = getattr(node, "lineno", 1)
                findings.extend(_audit_metrics_mapping(smap, file_label, lineno, require_friction))
                merged_module_consts.update(smap)
                merged_line = lineno
        elif isinstance(node, ast.Call) and node.keywords:
            kw_map: dict[str, Any] = {}
            for kw in node.keywords:
                if kw.arg and isinstance(kw.value, ast.Constant) and isinstance(
                    kw.value.value, (int, float, str, bool)
                ):
                    kw_map[kw.arg] = kw.value.value
            if kw_map:
                lineno = getattr(node, "lineno", 1)
                findings.extend(_audit_metrics_mapping(kw_map, file_label, lineno, require_friction))
                merged_module_consts.update(kw_map)

    if merged_module_consts:
        for f in _audit_metrics_mapping(merged_module_consts, file_label, merged_line, require_friction):
            if not any(existing["code"] == f["code"] and existing["message"] == f["message"] for existing in findings):
                if not any(existing["code"] == "UNREALISTIC_ZERO_COST_BACKTEST" for existing in findings):
                    findings.append(f)

    # 5. Train-on-eval contamination
    findings.extend(_check_train_on_eval_contamination(tree, file_label))

    return findings


def audit_check_ml_quant(
    target_path: str | Path,
    *,
    metrics_json: str | Path | dict[str, Any] | None = None,
    require_friction: bool = False,
) -> dict[str, Any]:
    """Audit Python / JSON files for ML, signal-processing, and backtest validity bugs."""
    path_obj = Path(target_path)
    errors: list[str] = []
    findings: list[dict[str, Any]] = []
    scanned_files: list[str] = []

    if not path_obj.exists():
        errors.append(f"[FILE_NOT_FOUND] Target path does not exist: {target_path}")
        return {
            "command": "check-ml-quant",
            "target_path": str(target_path),
            "require_friction": bool(require_friction),
            "files_scanned": 0,
            "findings": [],
            "errors": errors,
            "passed": False,
        }

    for fpath in _iter_target_files(path_obj):
        scanned_files.append(str(fpath))
        if fpath.suffix.lower() == ".py":
            findings.extend(_audit_python_file(fpath, require_friction=require_friction))
        elif fpath.suffix.lower() == ".json":
            try:
                data = json.loads(fpath.read_text(encoding="utf-8", errors="replace"))
                findings.extend(_walk_json_dicts(data, str(fpath), require_friction=require_friction))
            except json.JSONDecodeError as exc:
                findings.append(
                    {
                        "code": "INVALID_JSON",
                        "file": str(fpath),
                        "line": exc.lineno or 1,
                        "message": f"[INVALID_JSON] {fpath}:{exc.lineno or 1}: {exc.msg}",
                    }
                )

    if metrics_json is not None:
        if isinstance(metrics_json, dict):
            findings.extend(_walk_json_dicts(metrics_json, "<metrics_json>", require_friction=require_friction))
        else:
            mpath = Path(metrics_json)
            if not mpath.exists():
                errors.append(f"[FILE_NOT_FOUND] metrics_json path does not exist: {metrics_json}")
            else:
                try:
                    mdata = json.loads(mpath.read_text(encoding="utf-8", errors="replace"))
                    findings.extend(_walk_json_dicts(mdata, str(mpath), require_friction=require_friction))
                except json.JSONDecodeError as exc:
                    errors.append(f"[INVALID_JSON] {mpath}:{exc.lineno or 1}: {exc.msg}")

    # Deduplicate findings while preserving order
    deduped_findings: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str, int, str]] = set()
    for item in findings:
        key = (item["code"], item["file"], int(item["line"]), item["message"])
        if key not in seen_keys:
            seen_keys.add(key)
            deduped_findings.append(item)
            errors.append(item["message"])

    return {
        "command": "check-ml-quant",
        "target_path": str(target_path),
        "require_friction": bool(require_friction),
        "files_scanned": len(scanned_files),
        "findings": deduped_findings,
        "errors": errors,
        "passed": len(errors) == 0,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="check_ml_quant.py",
        description="Pure-stdlib ML, signal-processing, and quantitative backtest integrity auditor.",
    )
    parser.add_argument("target_path", help="File or directory to audit.")
    parser.add_argument(
        "--metrics-json",
        default=None,
        help="Optional metrics JSON file path to check for zero-cost backtest or tiny trade samples.",
    )
    parser.add_argument(
        "--require-friction",
        action="store_true",
        help="Require explicit non-zero fee and slippage parameters whenever strategy metrics are reported.",
    )
    parser.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        help="Emit structured JSON report.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    if isinstance(sys.stdout, io.TextIOWrapper):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            sys.stderr.write("")

    parser = build_parser()
    args = parser.parse_args(argv)
    report = audit_check_ml_quant(
        args.target_path,
        metrics_json=args.metrics_json,
        require_friction=args.require_friction,
    )
    if args.as_json:
        print(json.dumps(report, indent=2))
    else:
        status = "PASS" if report["passed"] else "FAIL"
        print(f"[{status}] {report['command']} (files_scanned={report['files_scanned']})")
        for err in report["errors"]:
            print(f"  - {err}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
