#!/usr/bin/env python3
"""Differential test separation (`diff-discriminate`) and DRA hunk-ablation crossover (`tournament-fuse`).

Pure Python 3.10+ stdlib implementation designed for `cook_audit.py`:
  - `diff_discriminate`: executes deterministic edge-input fuzzing across `>= 2` candidate
    workspaces inside isolated `python -I -B` subprocesses to surface witness inputs where
    candidate return values or exception types diverge.
  - `tournament_fuse`: diffs `primary` against `>= 1` `inspirations` at the AST function
    and class-method level, emits minimal surgical `SEARCH/REPLACE` hunk manifests for
    orthogonal symbols, and runs Delta Residue Attribution (`--ablate-hunks`): reverts
    each grafted hunk in a clean-room temp copy, executes `--test-cmd`, and rejects any
    hunk causing regressions (`[CROSSOVER_REGRESSION_REJECTED]`) or zero test/metric
    delta on revert (`[UNNEEDED_RESIDUE_HUNK]`).
"""

from __future__ import annotations

import argparse
import ast
import json
import math
import os
import posixpath
import random
import re
import shlex
import shutil
import subprocess
import sys
sys.dont_write_bytecode = True
import tempfile
from pathlib import Path
from typing import Any, Sequence

IGNORED_COPY_DIRS = (".git", "__pycache__", ".pytest_cache", ".mypy_cache", ".venv", "venv", "node_modules")


def is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def is_finite_number(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return not (math.isnan(float(value)) or math.isinf(float(value)))


def normalize_rel_path(raw_path: str) -> str:
    cleaned = raw_path.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    if not cleaned:
        return ""
    normed = posixpath.normpath(cleaned)
    return "" if normed == "." else normed


def _encode_transport_value(val: Any) -> dict[str, Any]:
    if val is None:
        return {"t": "none"}
    if isinstance(val, bool):
        return {"t": "bool", "v": val}
    if isinstance(val, int):
        return {"t": "int", "v": val}
    if isinstance(val, float):
        if math.isnan(val):
            return {"t": "float_special", "v": "nan"}
        if math.isinf(val):
            return {"t": "float_special", "v": "inf" if val > 0 else "-inf"}
        if val == 0.0 and math.copysign(1.0, val) < 0:
            return {"t": "float_special", "v": "-0.0"}
        return {"t": "float", "v": val}
    if isinstance(val, str):
        return {"t": "str", "v": val}
    if isinstance(val, bytes):
        return {"t": "bytes", "v": val.hex()}
    if isinstance(val, tuple):
        return {"t": "tuple", "v": [_encode_transport_value(x) for x in val]}
    if isinstance(val, list):
        return {"t": "list", "v": [_encode_transport_value(x) for x in val]}
    if isinstance(val, set):
        return {"t": "set", "v": [_encode_transport_value(x) for x in sorted(val, key=repr)]}
    if isinstance(val, frozenset):
        return {"t": "frozenset", "v": [_encode_transport_value(x) for x in sorted(val, key=repr)]}
    if isinstance(val, dict):
        return {
            "t": "dict",
            "v": [[_encode_transport_value(k), _encode_transport_value(v)] for k, v in val.items()],
        }
    return {"t": "repr", "v": repr(val)}


_SUBPROCESS_EVAL_HARNESS = r'''
import dataclasses
import importlib.util
import json
import math
import sys
from pathlib import Path

def _decode(node):
    t = node["t"]
    if t == "none":
        return None
    if t in ("bool", "int", "float", "str"):
        return node["v"]
    if t == "float_special":
        s = node["v"]
        return -0.0 if s == "-0.0" else float(s)
    if t == "bytes":
        return bytes.fromhex(node["v"])
    if t == "tuple":
        return tuple(_decode(x) for x in node["v"])
    if t == "list":
        return [_decode(x) for x in node["v"]]
    if t == "set":
        return {_decode(x) for x in node["v"]}
    if t == "frozenset":
        return frozenset(_decode(x) for x in node["v"])
    if t == "dict":
        return {_decode(k): _decode(v) for k, v in node["v"]}
    return node.get("v")

def _canon(val, depth=0):
    if depth > 6:
        return {"t": type(val).__qualname__, "v": repr(val)}
    if val is None:
        return {"t": "NoneType", "v": None}
    if isinstance(val, bool):
        return {"t": "bool", "v": val}
    if isinstance(val, int):
        return {"t": "int", "v": val}
    if isinstance(val, float):
        if math.isnan(val):
            return {"t": "float", "v": "NaN"}
        if math.isinf(val):
            return {"t": "float", "v": "Inf" if val > 0 else "-Inf"}
        return {"t": "float", "v": round(val, 12)}
    if isinstance(val, str):
        return {"t": "str", "v": val}
    if isinstance(val, bytes):
        return {"t": "bytes", "v": val.hex()}
    if isinstance(val, tuple):
        return {"t": "tuple", "v": [_canon(x, depth + 1) for x in val]}
    if isinstance(val, list):
        return {"t": "list", "v": [_canon(x, depth + 1) for x in val]}
    if isinstance(val, (set, frozenset)):
        items = [_canon(x, depth + 1) for x in val]
        items.sort(key=lambda d: json.dumps(d, sort_keys=True))
        return {"t": type(val).__qualname__, "v": items}
    if isinstance(val, dict):
        pairs = [[_canon(k, depth + 1), _canon(v, depth + 1)] for k, v in val.items()]
        pairs.sort(key=lambda kv: json.dumps(kv[0], sort_keys=True))
        return {"t": "dict", "v": pairs}
    if dataclasses.is_dataclass(val) and not isinstance(val, type):
        fields = {f.name: _canon(getattr(val, f.name), depth + 1) for f in dataclasses.fields(val)}
        return {"t": type(val).__qualname__, "v": fields}
    if hasattr(val, "__dict__"):
        pub = {k: _canon(v, depth + 1) for k, v in sorted(vars(val).items()) if not k.startswith("__")}
        return {"t": type(val).__qualname__, "v": pub}
    return {"t": type(val).__qualname__, "v": repr(val)}

def _main():
    payload = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    ws_root = payload["ws_root"]
    mod_path = payload["mod_path"]
    mod_name = payload["mod_name"]
    sys.path.insert(0, ws_root)
    spec = importlib.util.spec_from_file_location(mod_name, mod_path)
    if spec is None or spec.loader is None:
        print(json.dumps({"import_error": f"Cannot load spec for {mod_path}"}))
        return
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    try:
        spec.loader.exec_module(mod)
    except BaseException as exc:
        print(json.dumps({"import_error": f"{type(exc).__name__}: {exc}"}))
        return

    results = []
    for trial in payload["trials"]:
        sym = trial["symbol"]
        args = [_decode(x) for x in trial["args"]]
        kwargs = {k: _decode(v) for k, v in trial["kwargs"].items()}
        try:
            if "." in sym:
                cls_name, meth_name = sym.split(".", 1)
                cls_obj = getattr(mod, cls_name)
                init_args = [_decode(x) for x in trial.get("init_args", [])]
                init_kwargs = {k: _decode(v) for k, v in trial.get("init_kwargs", {}).items()}
                inst = cls_obj(*init_args, **init_kwargs)
                for s_meth, s_args in trial.get("setup_calls", []):
                    getattr(inst, s_meth)(*[_decode(x) for x in s_args])
                out = getattr(inst, meth_name)(*args, **kwargs)
            else:
                fn_obj = getattr(mod, sym)
                out = fn_obj(*args, **kwargs)
            results.append({
                "outcome": "return",
                "canonical": _canon(out),
                "repr": repr(out)[:200],
            })
        except BaseException as exc:
            results.append({
                "outcome": "exception",
                "exc_type": type(exc).__name__,
                "exc_msg": str(exc)[:200],
            })
    print(json.dumps({"results": results}))

_main()
'''


def _edge_pool_for_annotation(ann_str: str | None, param_name: str = "") -> list[Any]:
    p_low = param_name.lower()
    if ann_str is None:
        if any(tok in p_low for tok in ("count", "size", "cap", "max", "min", "len", "idx", "limit", "num", "n")):
            return [0, 1, -1, 2, 10, True, False]
        if any(tok in p_low for tok in ("text", "str", "name", "key", "path", "buf")):
            return ["", " ", "a", "0", "hello\nworld"]
        if any(tok in p_low for tok in ("items", "events", "values", "seq", "arr", "list", "nums")):
            return [[], [0], [1, -1, 2], [0, 0], [5, 3, 1]]
        return [0, 1, -1, True, False, "", "a", [], [0, 1], None, 0.0, float("nan")]

    norm = ann_str.replace("typing.", "").replace("collections.abc.", "").strip()
    has_none = "None" in norm or norm.startswith("Optional[")
    core = norm
    if core.startswith("Optional[") and core.endswith("]"):
        core = core[9:-1].strip()
    elif "|" in core:
        parts = [p.strip() for p in core.split("|") if p.strip() != "None"]
        core = parts[0] if parts else "Any"

    base_pool: list[Any]
    if core == "bool":
        base_pool = [False, True, 0, 1]
    elif core == "int":
        base_pool = [0, 1, -1, 2, -2, 8, 64, 2**31 - 1, -2**31, True, False]
    elif core == "float":
        base_pool = [0.0, -0.0, 1.0, -1.0, 0.5, 1e-9, -1e-9, 1e9, float("nan"), float("inf"), float("-inf"), True]
    elif core == "str":
        base_pool = ["", " ", "a", "0", "-1", "alpha\nbeta", "\t", "x" * 32]
    elif core == "bytes":
        base_pool = [b"", b"\x00", b"abc", b"\xff\xfe", b"x" * 32]
    elif core.startswith(("list", "List", "Sequence", "Iterable", "Collection")):
        if "str" in core:
            base_pool = [[], [""], ["a", "b"], ["a", "a"]]
        elif "bytes" in core:
            base_pool = [[], [b""], [b"a", b"bc"]]
        elif "float" in core:
            base_pool = [[], [0.0], [1.0, -1.0, float("nan")]]
        else:
            base_pool = [[], [0], [1, -1], [1, 2, 2, 3], [0, 0, 0], [-5, 0, 5], [True, 1]]
    elif core.startswith(("tuple", "Tuple")):
        base_pool = [(), (0,), (1, -1), (0, 0)]
    elif core.startswith(("set", "Set", "frozenset", "FrozenSet")):
        base_pool = [set(), {0}, {1, -1, 2}]
    elif core.startswith(("dict", "Dict", "Mapping")):
        base_pool = [{}, {"a": 1}, {"": 0, "k": -1}]
    else:
        base_pool = [0, 1, -1, True, "", [], None]

    if has_none and None not in base_pool:
        base_pool = [None] + base_pool
    return base_pool


def _default_init_value(ann_str: str | None, param_name: str) -> Any:
    p_low = param_name.lower()
    if any(tok in p_low for tok in ("cap", "size", "max", "limit", "window", "width")):
        return 4
    if ann_str:
        if "int" in ann_str:
            return 4
        if "float" in ann_str:
            return 1.0
        if "str" in ann_str:
            return "default"
        if "bool" in ann_str:
            return False
        if "list" in ann_str.lower() or "sequence" in ann_str.lower():
            return []
    return 4

def _discover_callable_specs(
    mod_paths: Sequence[Path],
    explicit_callables: Sequence[str | dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    discovered_funcs: dict[str, dict[str, Any]] = {}
    discovered_classes: dict[str, dict[str, Any]] = {}

    for mp in mod_paths:
        if not mp.is_file():
            continue
        try:
            tree = ast.parse(mp.read_text(encoding="utf-8-sig"), filename=str(mp))
        except (OSError, SyntaxError):
            continue
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and not node.name.startswith("_"):
                if node.name not in discovered_funcs:
                    all_pos = list(node.args.posonlyargs) + list(node.args.args)
                    first_def = len(all_pos) - len(node.args.defaults)
                    pos_specs = [
                        (
                            a.arg,
                            ast.unparse(a.annotation) if a.annotation is not None else None,
                            idx >= first_def,
                        )
                        for idx, a in enumerate(all_pos)
                    ]
                    kw_specs = [
                        (
                            a.arg,
                            ast.unparse(a.annotation) if a.annotation is not None else None,
                            d is not None,
                        )
                        for a, d in zip(node.args.kwonlyargs, node.args.kw_defaults)
                    ]
                    discovered_funcs[node.name] = {"pos": pos_specs, "kw": kw_specs}
            elif isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
                if node.name not in discovered_classes:
                    init_args: list[Any] = []
                    methods: dict[str, dict[str, Any]] = {}
                    for item in node.body:
                        if isinstance(item, ast.FunctionDef) and item.name == "__init__":
                            pos_i = (list(item.args.posonlyargs) + list(item.args.args))[1:]
                            req_count = len(pos_i) - len(item.args.defaults)
                            for req_arg in pos_i[: max(0, req_count)]:
                                ann_s = ast.unparse(req_arg.annotation) if req_arg.annotation is not None else None
                                init_args.append(_default_init_value(ann_s, req_arg.arg))
                        elif isinstance(item, ast.FunctionDef) and not item.name.startswith("_"):
                            pos_m = (list(item.args.posonlyargs) + list(item.args.args))[1:]
                            first_def = len(pos_m) - len(item.args.defaults)
                            p_specs = [
                                (
                                    a.arg,
                                    ast.unparse(a.annotation) if a.annotation is not None else None,
                                    idx >= first_def,
                                )
                                for idx, a in enumerate(pos_m)
                            ]
                            kw_specs = [
                                (
                                    a.arg,
                                    ast.unparse(a.annotation) if a.annotation is not None else None,
                                    d is not None,
                                )
                                for a, d in zip(item.args.kwonlyargs, item.args.kw_defaults)
                            ]
                            methods[item.name] = {"pos": p_specs, "kw": kw_specs}
                    discovered_classes[node.name] = {"init_args": init_args, "methods": methods}

    specs_out: list[dict[str, Any]] = []
    if explicit_callables:
        for item in explicit_callables:
            if isinstance(item, str):
                sym = item.strip()
                meta: dict[str, Any] = {"symbol": sym}
            elif isinstance(item, dict) and isinstance(item.get("symbol"), str):
                sym = item["symbol"].strip()
                meta = dict(item)
                meta["symbol"] = sym
            else:
                continue
            if "." in sym:
                c_name, m_name = sym.split(".", 1)
                c_info = discovered_classes.get(c_name, {"init_args": [], "methods": {}})
                m_info = c_info["methods"].get(m_name, {"pos": [("x", None, False)], "kw": []})
                meta.setdefault("init_args", c_info["init_args"])
                meta.setdefault("pos", m_info["pos"])
                meta.setdefault("kw", m_info["kw"])
            else:
                f_info = discovered_funcs.get(sym, {"pos": [("x", None, False)], "kw": []})
                meta.setdefault("pos", f_info["pos"])
                meta.setdefault("kw", f_info["kw"])
            specs_out.append(meta)
        return specs_out

    for fname, finfo in sorted(discovered_funcs.items()):
        specs_out.append({"symbol": fname, "pos": finfo["pos"], "kw": finfo["kw"]})
    for cname, cinfo in sorted(discovered_classes.items()):
        for mname, minfo in sorted(cinfo["methods"].items()):
            specs_out.append(
                {
                    "symbol": f"{cname}.{mname}",
                    "init_args": cinfo["init_args"],
                    "pos": minfo["pos"],
                    "kw": minfo["kw"],
                }
            )
    return specs_out


def _synthesize_trials(
    callable_specs: list[dict[str, Any]],
    *,
    seed: int = 0,
    max_trials_per_callable: int = 48,
    seed_inputs: Sequence[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    trials: list[dict[str, Any]] = []

    if seed_inputs:
        for s_item in seed_inputs:
            if isinstance(s_item, dict) and isinstance(s_item.get("symbol"), str):
                raw_args = s_item.get("args", [])
                raw_kwargs = s_item.get("kwargs", {})
                raw_init = s_item.get("init_args", [])
                raw_setup = s_item.get("setup_calls", [])
                trials.append(
                    {
                        "symbol": s_item["symbol"],
                        "args_raw": list(raw_args),
                        "kwargs_raw": dict(raw_kwargs),
                        "args": [_encode_transport_value(x) for x in raw_args],
                        "kwargs": {k: _encode_transport_value(v) for k, v in raw_kwargs.items()},
                        "init_args": [_encode_transport_value(x) for x in raw_init],
                        "init_kwargs": {},
                        "setup_calls": [[m, [_encode_transport_value(a) for a in a_list]] for m, a_list in raw_setup],
                    }
                )

    for spec in callable_specs:
        sym = spec["symbol"]
        pos_params: list[tuple[str, str | None, bool]] = spec.get("pos", [])
        kw_params: list[tuple[str, str | None, bool]] = spec.get("kw", [])
        init_args = spec.get("init_args", [])
        setup_calls = spec.get("setup_calls", [])
        enc_init = [_encode_transport_value(x) for x in init_args]
        enc_setup = [[m, [_encode_transport_value(a) for a in a_list]] for m, a_list in setup_calls]

        explicit_sym_inputs = spec.get("inputs", [])
        seen_fingerprints: set[str] = set()
        local_trials: list[dict[str, Any]] = []

        def push_trial(a_vals: list[Any], kw_vals: dict[str, Any]) -> None:
            if len(local_trials) >= max_trials_per_callable:
                return
            enc_a = [_encode_transport_value(x) for x in a_vals]
            enc_kw = {k: _encode_transport_value(v) for k, v in kw_vals.items()}
            fp = json.dumps([enc_a, enc_kw], sort_keys=True)
            if fp in seen_fingerprints:
                return
            seen_fingerprints.add(fp)
            local_trials.append(
                {
                    "symbol": sym,
                    "args_raw": list(a_vals),
                    "kwargs_raw": dict(kw_vals),
                    "args": enc_a,
                    "kwargs": enc_kw,
                    "init_args": enc_init,
                    "init_kwargs": {},
                    "setup_calls": enc_setup,
                }
            )

        for ex_in in explicit_sym_inputs:
            if isinstance(ex_in, (list, tuple)):
                push_trial(list(ex_in), {})
            elif isinstance(ex_in, dict):
                push_trial(list(ex_in.get("args", [])), dict(ex_in.get("kwargs", {})))

        pos_pools = [_edge_pool_for_annotation(ann, pname) for pname, ann, _ in pos_params]
        req_kw = [(kname, _edge_pool_for_annotation(ann, kname)) for kname, ann, has_d in kw_params if not has_d]
        opt_kw = [(kname, _edge_pool_for_annotation(ann, kname)) for kname, ann, has_d in kw_params if has_d]

        base_kw = {kname: pool[0] for kname, pool in req_kw}
        if not pos_pools:
            push_trial([], base_kw)
        else:
            req_pos_count = sum(1 for _, _, has_d in pos_params if not has_d)
            if req_pos_count < len(pos_pools):
                push_trial([pos_pools[i][0] for i in range(req_pos_count)], base_kw)

            anchor = [pool[0] for pool in pos_pools]
            push_trial(anchor, base_kw)

            # One-at-a-time boundary sweep across every parameter
            for p_idx, pool in enumerate(pos_pools):
                for val in pool:
                    varied = list(anchor)
                    varied[p_idx] = val
                    push_trial(varied, base_kw)

            for kname, kpool in req_kw + opt_kw:
                for kval in kpool[:5]:
                    kw_var = dict(base_kw)
                    kw_var[kname] = kval
                    push_trial(anchor, kw_var)

            # Deterministic seeded multi-parameter combinations
            attempts = 0
            while len(local_trials) < max_trials_per_callable and attempts < max_trials_per_callable * 3:
                attempts += 1
                sampled_args = [rng.choice(pool) for pool in pos_pools]
                sampled_kw = dict(base_kw)
                for kname, kpool in opt_kw:
                    if rng.random() < 0.5:
                        sampled_kw[kname] = rng.choice(kpool)
                push_trial(sampled_args, sampled_kw)

        trials.extend(local_trials)
    return trials


def _module_relpath_and_name(raw_target: str) -> tuple[str, str]:
    norm = normalize_rel_path(raw_target)
    if norm.endswith(".py"):
        rel_file = norm
        mod_name = norm[:-3].replace("/", ".")
    else:
        mod_name = norm.replace("/", ".")
        rel_file = norm.replace(".", "/") + ".py"
    return rel_file, mod_name


def _run_candidate_trials(
    cand_dir: Path,
    rel_file: str,
    mod_name: str,
    trials: list[dict[str, Any]],
    timeout: float,
) -> tuple[bool, str, list[dict[str, Any]]]:
    mod_path = cand_dir / rel_file
    if not mod_path.is_file():
        return False, f"Missing target module {rel_file} in {cand_dir}", []

    serial_trials = [
        {
            "symbol": t["symbol"],
            "args": t["args"],
            "kwargs": t["kwargs"],
            "init_args": t["init_args"],
            "init_kwargs": t["init_kwargs"],
            "setup_calls": t["setup_calls"],
        }
        for t in trials
    ]
    payload = {
        "ws_root": str(cand_dir.resolve()),
        "mod_path": str(mod_path.resolve()),
        "mod_name": mod_name,
        "trials": serial_trials,
    }
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONNOUSERSITE"] = "1"
    env["PYTHONHASHSEED"] = "0"

    with tempfile.TemporaryDirectory(prefix="zerg_diff_disc_") as tmp_dir:
        payload_file = Path(tmp_dir) / "payload.json"
        payload_file.write_text(json.dumps(payload), encoding="utf-8")
        try:
            proc = subprocess.run(
                [sys.executable, "-I", "-B", "-c", _SUBPROCESS_EVAL_HARNESS, str(payload_file)],
                cwd=str(cand_dir),
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout,
                shell=False,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return False, f"Candidate subprocess timed out after {timeout:.1f}s", []
        except OSError as exc:
            return False, str(exc), []

    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout).strip().splitlines()
        return False, (tail[-1][:220] if tail else f"exit={proc.returncode}"), []

    try:
        parsed = json.loads(proc.stdout.strip())
    except json.JSONDecodeError as exc:
        return False, f"Malformed subprocess output: {exc}", []

    if "import_error" in parsed:
        return False, f"Import error: {parsed['import_error']}", []
    return True, "", parsed.get("results", [])


def diff_discriminate(
    candidates: Sequence[str | Path | dict[str, Any]],
    target_module: str,
    *,
    callables: Sequence[str | dict[str, Any]] | None = None,
    seed_inputs: Sequence[dict[str, Any]] | None = None,
    seed: int = 0,
    max_trials_per_callable: int = 48,
    timeout: float = 15.0,
    out_path: Path | None = None,
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    diagnostics: list[dict[str, Any]] = []

    def add_error(code: str, message: str, **meta: Any) -> None:
        errors.append(f"[{code}] {message}")
        diagnostics.append({"severity": "error", "code": code, "message": message, **meta})

    if not is_strict_int(seed) or not is_strict_int(max_trials_per_callable) or max_trials_per_callable <= 0:
        add_error(
            "INVALID_PARAMETER",
            "'seed' and 'max_trials_per_callable' must be strict non-bool integers (max_trials_per_callable > 0).",
        )
        return {
            "ok": False,
            "valid": False,
            "subcommand": "diff-discriminate",
            "target_module": target_module,
            "candidates_tested": [],
            "trials_executed": 0,
            "divergent_witness_count": 0,
            "witnesses": [],
            "errors": errors,
            "warnings": warnings,
            "diagnostics": diagnostics,
        }

    if not isinstance(candidates, Sequence) or isinstance(candidates, (str, bytes)) or len(candidates) < 2:
        add_error("INSUFFICIENT_CANDIDATES", "diff_discriminate requires at least 2 candidate directories.")
        return {
            "ok": False,
            "valid": False,
            "subcommand": "diff-discriminate",
            "target_module": target_module,
            "candidates_tested": [],
            "trials_executed": 0,
            "divergent_witness_count": 0,
            "witnesses": [],
            "errors": errors,
            "warnings": warnings,
            "diagnostics": diagnostics,
        }

    rel_file, mod_name = _module_relpath_and_name(target_module)
    cand_entries: list[tuple[str, Path]] = []
    used_ids: set[str] = set()
    for idx, raw_c in enumerate(candidates):
        if isinstance(raw_c, dict):
            cid = str(raw_c.get("id", f"CAND-{idx + 1}")).strip()
            cpath = Path(raw_c["path"]).resolve()
        else:
            cpath = Path(raw_c).resolve()
            cid = cpath.name or f"CAND-{idx + 1}"
        if cid in used_ids:
            cid = f"{cid}_{idx + 1}"
        used_ids.add(cid)
        if not cpath.is_dir():
            add_error("MISSING_CANDIDATE_DIR", f"Candidate directory does not exist: {cpath}", candidate_id=cid)
            continue
        if not (cpath / rel_file).is_file():
            add_error(
                "MISSING_TARGET_MODULE",
                f"Target module {rel_file!r} missing in candidate {cid!r} ({cpath}).",
                candidate_id=cid,
            )
            continue
        cand_entries.append((cid, cpath))

    if errors or len(cand_entries) < 2:
        return {
            "ok": False,
            "valid": False,
            "subcommand": "diff-discriminate",
            "target_module": rel_file,
            "candidates_tested": [c[0] for c in cand_entries],
            "trials_executed": 0,
            "divergent_witness_count": 0,
            "witnesses": [],
            "errors": errors,
            "warnings": warnings,
            "diagnostics": diagnostics,
        }

    mod_paths = [cpath / rel_file for _, cpath in cand_entries]
    callable_specs = _discover_callable_specs(mod_paths, callables)
    if not callable_specs:
        add_error("NO_CALLABLES_FOUND", f"No public callables found in {rel_file!r}.")
        return {
            "ok": False,
            "valid": False,
            "subcommand": "diff-discriminate",
            "target_module": rel_file,
            "candidates_tested": [c[0] for c in cand_entries],
            "trials_executed": 0,
            "divergent_witness_count": 0,
            "witnesses": [],
            "errors": errors,
            "warnings": warnings,
            "diagnostics": diagnostics,
        }

    trials = _synthesize_trials(
        callable_specs,
        seed=seed,
        max_trials_per_callable=max_trials_per_callable,
        seed_inputs=seed_inputs,
    )

    outcomes_by_cand: dict[str, list[dict[str, Any]]] = {}
    for cid, cpath in cand_entries:
        run_ok, run_err, cand_res = _run_candidate_trials(cpath, rel_file, mod_name, trials, timeout=timeout)
        if not run_ok:
            add_error("CANDIDATE_EXECUTION_FAILED", f"{cid}: {run_err}", candidate_id=cid)
        else:
            outcomes_by_cand[cid] = cand_res

    if errors:
        return {
            "ok": False,
            "valid": False,
            "subcommand": "diff-discriminate",
            "target_module": rel_file,
            "candidates_tested": [c[0] for c in cand_entries],
            "trials_executed": len(trials),
            "divergent_witness_count": 0,
            "witnesses": [],
            "errors": errors,
            "warnings": warnings,
            "diagnostics": diagnostics,
        }

    witnesses: list[dict[str, Any]] = []
    for t_idx, trial in enumerate(trials):
        clusters: dict[str, list[str]] = {}
        per_cand_out: dict[str, dict[str, Any]] = {}
        outcome_kinds: set[str] = set()
        for cid, _ in cand_entries:
            out_item = outcomes_by_cand[cid][t_idx]
            per_cand_out[cid] = out_item
            outcome_kinds.add(out_item["outcome"])
            if out_item["outcome"] == "return":
                sig_key = "ret:" + json.dumps(out_item["canonical"], sort_keys=True)
            else:
                sig_key = "exc:" + out_item["exc_type"]
            clusters.setdefault(sig_key, []).append(cid)

        if len(clusters) >= 2:
            if len(outcome_kinds) >= 2:
                div_kind = "return_vs_exception"
            elif "exception" in outcome_kinds:
                div_kind = "exception_type_mismatch"
            else:
                div_kind = "return_value_mismatch"
            witnesses.append(
                {
                    "witness_id": f"W{len(witnesses) + 1:03d}",
                    "symbol": trial["symbol"],
                    "args_repr": [repr(x) for x in trial["args_raw"]],
                    "kwargs_repr": {k: repr(v) for k, v in trial["kwargs_raw"].items()},
                    "serialized_args": trial["args"],
                    "serialized_kwargs": trial["kwargs"],
                    "divergence_kind": div_kind,
                    "candidate_outcomes": per_cand_out,
                    "agreement_clusters": list(clusters.values()),
                }
            )

    report = {
        "ok": True,
        "valid": True,
        "subcommand": "diff-discriminate",
        "target_module": rel_file,
        "candidates_tested": [c[0] for c in cand_entries],
        "trials_executed": len(trials),
        "divergent_witness_count": len(witnesses),
        "witnesses": witnesses,
        "errors": errors,
        "warnings": warnings,
        "diagnostics": diagnostics,
    }
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report

def _build_isolated_cmd_args(cmd_str: str, cwd: Path) -> list[str]:
    tokens = shlex.split(cmd_str, posix=(os.name != "nt"))
    if os.name == "nt":
        tokens = [
            t[1:-1] if len(t) >= 2 and ((t[0] == '"' and t[-1] == '"') or (t[0] == "'" and t[-1] == "'")) else t
            for t in tokens
        ]
    if tokens and tokens[0].lower() in ("python", "python3", "python.exe", "python3.exe"):
        rest = list(tokens[1:])
        while rest and rest[0] in ("-I", "-B", "-s", "-E"):
            rest = rest[1:]
        cwd_s = str(cwd)
        if len(rest) >= 2 and rest[0] == "-c":
            boot = f"import sys; sys.path.insert(0, {cwd_s!r}); {rest[1]}"
            return [sys.executable, "-I", "-B", "-c", boot] + rest[2:]
        if len(rest) >= 2 and rest[0] == "-m":
            mod_name = rest[1]
            mod_argv = [mod_name] + rest[2:]
            boot = (
                f"import runpy, sys; sys.path.insert(0, {cwd_s!r}); "
                f"sys.argv = {mod_argv!r}; "
                f"runpy.run_module({mod_name!r}, run_name='__main__', alter_sys=True)"
            )
            return [sys.executable, "-I", "-B", "-c", boot]
        if rest and not rest[0].startswith("-"):
            script_target = rest[0]
            boot = (
                f"import runpy, sys; sys.path.insert(0, {cwd_s!r}); "
                f"sys.argv = {rest!r}; "
                f"runpy.run_path({script_target!r}, run_name='__main__')"
            )
            return [sys.executable, "-I", "-B", "-c", boot]
        return [sys.executable, "-I", "-B"] + rest
    return tokens


def _ast_fingerprint(node: ast.AST) -> str:
    cloned = ast.parse(ast.unparse(node))
    if cloned.body and isinstance(cloned.body[0], (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        inner = cloned.body[0]
        if (
            inner.body
            and isinstance(inner.body[0], ast.Expr)
            and isinstance(inner.body[0].value, ast.Constant)
            and isinstance(inner.body[0].value.value, str)
        ):
            inner.body = inner.body[1:] or [ast.Pass()]
    return ast.dump(cloned, include_attributes=False)


def _extract_ast_units(src: str, filename: str) -> dict[str, Any]:
    tree = ast.parse(src, filename=filename)
    lines = src.splitlines()
    imports: list[tuple[str, str, set[str]]] = []
    units: dict[str, dict[str, Any]] = {}
    classes: dict[str, dict[str, Any]] = {}

    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            s_ln = node.lineno
            e_ln = node.end_lineno or node.lineno
            raw_imp = "\n".join(lines[s_ln - 1 : e_ln])
            bound = {alias.asname or alias.name.split(".")[0] for alias in node.names}
            imports.append((ast.dump(node, include_attributes=False), raw_imp, bound))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            s_ln = min([node.lineno] + [d.lineno for d in node.decorator_list])
            e_ln = node.end_lineno or node.lineno
            block = "\n".join(lines[s_ln - 1 : e_ln])
            used_names = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
            units[node.name] = {
                "kind": "function",
                "symbol": node.name,
                "class_name": None,
                "start_line": s_ln,
                "end_line": e_ln,
                "source_block": block,
                "fingerprint": _ast_fingerprint(node),
                "used_names": used_names,
            }
        elif isinstance(node, ast.ClassDef):
            c_start = min([node.lineno] + [d.lineno for d in node.decorator_list])
            c_end = node.end_lineno or node.lineno
            c_block = "\n".join(lines[c_start - 1 : c_end])
            classes[node.name] = {"start_line": c_start, "end_line": c_end, "source_block": c_block}
            has_methods = False
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    has_methods = True
                    m_start = min([item.lineno] + [d.lineno for d in item.decorator_list])
                    m_end = item.end_lineno or item.lineno
                    m_block = "\n".join(lines[m_start - 1 : m_end])
                    sym = f"{node.name}.{item.name}"
                    used_names = {n.id for n in ast.walk(item) if isinstance(n, ast.Name)}
                    units[sym] = {
                        "kind": "method",
                        "symbol": sym,
                        "class_name": node.name,
                        "start_line": m_start,
                        "end_line": m_end,
                        "source_block": m_block,
                        "fingerprint": _ast_fingerprint(item),
                        "used_names": used_names,
                    }
            if not has_methods:
                used_names = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
                units[node.name] = {
                    "kind": "class",
                    "symbol": node.name,
                    "class_name": None,
                    "start_line": c_start,
                    "end_line": c_end,
                    "source_block": c_block,
                    "fingerprint": _ast_fingerprint(node),
                    "used_names": used_names,
                }
    return {"imports": imports, "units": units, "classes": classes, "lines": lines}


def _format_search_replace(search_block: str, replace_block: str) -> str:
    return f"<<<<<<< SEARCH\n{search_block}\n=======\n{replace_block}\n>>>>>>> REPLACE"


def _compose_fused_source(
    primary_src: str,
    primary_meta: dict[str, Any],
    active_hunks: Sequence[dict[str, Any]],
) -> str:
    if not active_hunks:
        return primary_src

    out = primary_src
    for h in active_hunks:
        if h["op"] == "modify":
            out = out.replace(h["search_block"], h["replace_block"], 1)

    by_class: dict[str, list[str]] = {}
    top_inserts: list[str] = []
    needed_imports: list[str] = []
    seen_imp: set[str] = {raw_i for _, raw_i, _ in primary_meta["imports"]}

    for h in active_hunks:
        for imp_line in h.get("required_imports", []):
            if imp_line not in seen_imp:
                seen_imp.add(imp_line)
                needed_imports.append(imp_line)
        if h["op"] == "insert_method":
            by_class.setdefault(h["class_name"], []).append(h["inserted_unit_block"])
        elif h["op"] == "insert_top":
            top_inserts.append(h["inserted_unit_block"])

    if by_class:
        cur_meta = _extract_ast_units(out, "<fused>")
        for cname, blocks in by_class.items():
            if cname in cur_meta["classes"]:
                c_src = cur_meta["classes"][cname]["source_block"]
                joined = c_src + "\n\n" + "\n\n".join(blocks)
                out = out.replace(c_src, joined, 1)

    if top_inserts:
        out = out.rstrip("\n") + "\n\n\n" + "\n\n\n".join(top_inserts) + "\n"

    if needed_imports:
        imp_prefix = "\n".join(needed_imports)
        if primary_meta["imports"]:
            last_imp = primary_meta["imports"][-1][1]
            out = out.replace(last_imp, f"{last_imp}\n{imp_prefix}", 1)
        else:
            out = f"{imp_prefix}\n\n{out}"

    if not out.endswith("\n"):
        out += "\n"
    return out


def _parse_test_metrics(rc: int, stdout: str, stderr: str) -> dict[str, Any]:
    combined = f"{stdout}\n{stderr}"
    failed_tests: set[str] = set()
    for m_u in re.finditer(r"^(?:FAIL|ERROR):\s+(\S+)", combined, flags=re.MULTILINE):
        failed_tests.add(m_u.group(1))
    for m_p in re.finditer(r"^FAILED\s+([A-Za-z0-9_./\\:]+\S*)", combined, flags=re.MULTILINE):
        failed_tests.add(m_p.group(1))

    metric: float | None = None
    passed: int | None = None
    failed: int | None = None

    for line in stdout.splitlines():
        s_line = line.strip()
        if s_line.startswith("{") and s_line.endswith("}"):
            try:
                obj = json.loads(s_line)
            except json.JSONDecodeError:
                obj = None
            if isinstance(obj, dict):
                if is_strict_int(obj.get("passed")):
                    passed = obj["passed"]
                if is_strict_int(obj.get("failed")):
                    failed = obj["failed"]
                for m_key in ("score", "metric", "primary_metric", "mutation_kill_ratio"):
                    if is_finite_number(obj.get(m_key)):
                        metric = float(obj[m_key])
                        break

    m_score = re.search(r"\b(?:SCORE|METRIC)=([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\b", combined)
    if m_score and metric is None:
        metric = float(m_score.group(1))

    if passed is None or failed is None:
        m_ran = re.search(r"Ran\s+(\d+)\s+tests?", combined)
        if m_ran:
            total_u = int(m_ran.group(1))
            m_fail_u = re.search(r"FAILED\s*\(([^)]+)\)", combined)
            if m_fail_u:
                f_cnt = sum(int(x) for x in re.findall(r"(?:failures|errors)=(\d+)", m_fail_u.group(1)))
                failed = max(f_cnt, len(failed_tests), 1 if rc != 0 else 0)
                passed = max(0, total_u - failed)
            elif rc == 0:
                failed = 0
                passed = total_u
            else:
                failed = max(len(failed_tests), 1)
                passed = max(0, total_u - failed)
        else:
            m_py_pass = re.search(r"(\d+)\s+passed", combined)
            m_py_fail = re.search(r"(\d+)\s+failed", combined)
            m_py_err = re.search(r"(\d+)\s+errors?", combined)
            if m_py_pass or m_py_fail or m_py_err:
                passed = int(m_py_pass.group(1)) if m_py_pass else 0
                failed = (int(m_py_fail.group(1)) if m_py_fail else 0) + (int(m_py_err.group(1)) if m_py_err else 0)
            else:
                passed = 1 if rc == 0 else 0
                failed = 0 if rc == 0 else 1

    total = passed + failed
    return {
        "syntax_ok": True,
        "exit_code": rc,
        "passed": passed,
        "failed": failed,
        "total": total,
        "metric": metric,
        "failed_tests": failed_tests,
    }


def _evaluate_in_cleanroom(
    primary_dir: Path,
    target_rel: str,
    candidate_src: str,
    test_cmd: str,
    timeout: float,
) -> dict[str, Any]:
    try:
        ast.parse(candidate_src, filename=target_rel)
    except SyntaxError as exc:
        return {
            "syntax_ok": False,
            "exit_code": -1,
            "passed": 0,
            "failed": 1,
            "total": 1,
            "metric": None,
            "failed_tests": {f"SyntaxError:L{exc.lineno}"},
        }

    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONNOUSERSITE"] = "1"
    env["PYTHONHASHSEED"] = "0"

    with tempfile.TemporaryDirectory(prefix="zerg_fuse_clean_") as tmp_root:
        ws_copy = Path(tmp_root) / "ws"
        shutil.copytree(
            primary_dir,
            ws_copy,
            ignore=shutil.ignore_patterns(*IGNORED_COPY_DIRS, "*.pyc"),
        )
        target_fp = ws_copy / target_rel
        target_fp.parent.mkdir(parents=True, exist_ok=True)
        target_fp.write_text(candidate_src, encoding="utf-8")

        exec_args = _build_isolated_cmd_args(test_cmd, ws_copy)
        try:
            proc = subprocess.run(
                exec_args,
                cwd=str(ws_copy),
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout,
                shell=False,
                check=False,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            return {
                "syntax_ok": True,
                "exit_code": -1,
                "passed": 0,
                "failed": 1,
                "total": 1,
                "metric": None,
                "failed_tests": {type(exc).__name__},
            }
    return _parse_test_metrics(proc.returncode, proc.stdout, proc.stderr)


def _causes_regression(before_ev: dict[str, Any], after_ev: dict[str, Any]) -> tuple[bool, str]:
    if not after_ev["syntax_ok"]:
        return True, "grafted hunk introduced SyntaxError"
    newly_broken = sorted(after_ev["failed_tests"] - before_ev["failed_tests"])
    if newly_broken:
        return True, f"introduced test failure(s): {', '.join(newly_broken[:3])}"
    if before_ev["exit_code"] == 0 and after_ev["exit_code"] != 0:
        return True, f"degraded test exit code from 0 to {after_ev['exit_code']}"
    if after_ev["passed"] < before_ev["passed"]:
        return True, f"passed tests dropped from {before_ev['passed']} to {after_ev['passed']}"
    if after_ev["failed"] > before_ev["failed"]:
        return True, f"failed tests increased from {before_ev['failed']} to {after_ev['failed']}"
    if before_ev["metric"] is not None and after_ev["metric"] is not None:
        if after_ev["metric"] < before_ev["metric"] - 1e-12:
            return True, f"metric regressed from {before_ev['metric']} to {after_ev['metric']}"
    return False, ""


def _compute_revert_drop(fused_ev: dict[str, Any], reverted_ev: dict[str, Any]) -> tuple[float, list[str]]:
    pass_drop = fused_ev["passed"] - reverted_ev["passed"]
    fail_rise = reverted_ev["failed"] - fused_ev["failed"]
    exit_drop = 1.0 if (fused_ev["exit_code"] == 0 and reverted_ev["exit_code"] != 0) else 0.0
    metric_drop = (
        (fused_ev["metric"] - reverted_ev["metric"])
        if (fused_ev["metric"] is not None and reverted_ev["metric"] is not None)
        else 0.0
    )
    witnesses_fixed = sorted(reverted_ev["failed_tests"] - fused_ev["failed_tests"])
    denom = max(fused_ev["total"], 1)
    test_delta = max(pass_drop, fail_rise) / denom
    drop = round(max(test_delta, metric_drop, exit_drop, 0.01 if witnesses_fixed else 0.0), 6)
    return drop, witnesses_fixed


def tournament_fuse(
    primary_dir: str | Path,
    inspiration_dirs: Sequence[str | Path],
    fused_target: str,
    *,
    test_cmd: str | None = None,
    ablate_hunks: bool = False,
    out_manifest_path: Path | None = None,
    out_fused_path: Path | None = None,
    timeout: float = 20.0,
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    diagnostics: list[dict[str, Any]] = []

    def add_error(code: str, message: str, **meta: Any) -> None:
        errors.append(f"[{code}] {message}")
        diagnostics.append({"severity": "error", "code": code, "message": message, **meta})

    def add_rejection(code: str, message: str, **meta: Any) -> None:
        warnings.append(f"[{code}] {message}")
        diagnostics.append({"severity": "warning", "code": code, "message": message, **meta})

    p_dir = Path(primary_dir).resolve()
    p_id = p_dir.name or "PRIMARY"
    norm_target = normalize_rel_path(fused_target)

    if (
        not isinstance(inspiration_dirs, Sequence)
        or isinstance(inspiration_dirs, (str, bytes))
        or len(inspiration_dirs) < 1
    ):
        add_error("INVALID_INSPIRATION_COUNT", "tournament_fuse requires >= 1 inspiration candidate directories.")
        return {
            "ok": False,
            "valid": False,
            "subcommand": "tournament-fuse",
            "primary_parent": p_id,
            "orthogonal_inspiration_hunks": [],
            "rejected_regression_hunks": [],
            "pruned_residue_hunks": [],
            "search_replace_hunks": [],
            "fused_content": "",
            "errors": errors,
            "warnings": warnings,
            "diagnostics": diagnostics,
        }

    if ablate_hunks and (not isinstance(test_cmd, str) or not test_cmd.strip()):
        add_error("MISSING_TEST_CMD", "'--ablate-hunks' requires a non-empty '--test-cmd'.")

    p_file = p_dir / norm_target
    if not p_dir.is_dir() or not p_file.is_file():
        add_error("MISSING_PRIMARY_TARGET", f"Primary target file not found: {p_file}")

    insp_entries: list[tuple[str, Path, Path]] = []
    for idx, raw_i in enumerate(inspiration_dirs):
        idir = Path(raw_i).resolve()
        iid = idir.name or f"INSP-{idx + 1}"
        ifile = idir / norm_target
        if not idir.is_dir() or not ifile.is_file():
            add_error("MISSING_INSPIRATION_TARGET", f"Inspiration target file not found: {ifile}", candidate_id=iid)
        else:
            insp_entries.append((iid, idir, ifile))

    if errors:
        return {
            "ok": False,
            "valid": False,
            "subcommand": "tournament-fuse",
            "primary_parent": p_id,
            "orthogonal_inspiration_hunks": [],
            "rejected_regression_hunks": [],
            "pruned_residue_hunks": [],
            "search_replace_hunks": [],
            "fused_content": "",
            "errors": errors,
            "warnings": warnings,
            "diagnostics": diagnostics,
        }

    primary_src = p_file.read_text(encoding="utf-8-sig")
    try:
        primary_meta = _extract_ast_units(primary_src, str(p_file))
    except SyntaxError as exc:
        add_error("PRIMARY_SYNTAX_ERROR", f"{p_file.name}:L{exc.lineno}: {exc.msg}")
        return {
            "ok": False,
            "valid": False,
            "subcommand": "tournament-fuse",
            "primary_parent": p_id,
            "orthogonal_inspiration_hunks": [],
            "rejected_regression_hunks": [],
            "pruned_residue_hunks": [],
            "search_replace_hunks": [],
            "fused_content": primary_src,
            "errors": errors,
            "warnings": warnings,
            "diagnostics": diagnostics,
        }

    p_units = primary_meta["units"]
    p_classes = primary_meta["classes"]
    p_bound_imports = {b for _, _, bset in primary_meta["imports"] for b in bset}

    candidate_hunks: list[dict[str, Any]] = []
    seen_sym_fp: set[tuple[str, str]] = set()

    for iid, _, ifile in insp_entries:
        i_src = ifile.read_text(encoding="utf-8-sig")
        try:
            i_meta = _extract_ast_units(i_src, str(ifile))
        except SyntaxError as exc:
            add_rejection(
                "CROSSOVER_REGRESSION_REJECTED",
                f"Inspiration {iid} failed AST parse at L{exc.lineno}: {exc.msg}",
                source_candidate=iid,
            )
            continue

        for sym, i_unit in i_meta["units"].items():
            fp = i_unit["fingerprint"]
            if sym in p_units and p_units[sym]["fingerprint"] == fp:
                continue
            if (sym, fp) in seen_sym_fp:
                continue
            seen_sym_fp.add((sym, fp))

            req_imps = [
                raw_imp
                for _, raw_imp, bset in i_meta["imports"]
                if (bset & i_unit["used_names"]) and not (bset <= p_bound_imports)
            ]

            hunk_id = f"H{len(candidate_hunks) + 1}"
            if sym in p_units:
                s_blk = p_units[sym]["source_block"]
                r_blk = i_unit["source_block"]
                op = "modify"
                ins_blk = ""
            elif i_unit["kind"] == "method" and i_unit["class_name"] in p_classes:
                s_blk = p_classes[i_unit["class_name"]]["source_block"]
                r_blk = s_blk + "\n\n" + i_unit["source_block"]
                op = "insert_method"
                ins_blk = i_unit["source_block"]
            else:
                tail_anchor = "\n".join(primary_meta["lines"][-min(3, len(primary_meta["lines"])) :])
                s_blk = tail_anchor
                r_blk = (tail_anchor + "\n\n\n" + i_unit["source_block"]).lstrip("\n")
                op = "insert_top"
                ins_blk = i_unit["source_block"]

            diff_lines = abs(len(r_blk.splitlines()) - len(s_blk.splitlines())) + len(i_unit["source_block"].splitlines())
            candidate_hunks.append(
                {
                    "hunk_id": hunk_id,
                    "source_candidate": iid,
                    "symbol": sym,
                    "class_name": i_unit["class_name"],
                    "op": op,
                    "search_block": s_blk,
                    "replace_block": r_blk,
                    "inserted_unit_block": ins_blk,
                    "required_imports": req_imps,
                    "patch_text": _format_search_replace(s_blk, r_blk),
                    "diff_lines": diff_lines,
                }
            )

    rejected_regression_hunks: list[dict[str, Any]] = []
    pruned_residue_hunks: list[dict[str, Any]] = []
    retained_hunks: list[dict[str, Any]] = []

    baseline_eval: dict[str, Any] | None = None
    final_eval: dict[str, Any] | None = None

    if not ablate_hunks:
        occupied_modify_syms: set[str] = set()
        selected: list[dict[str, Any]] = []
        for h in candidate_hunks:
            if h["op"] == "modify" and h["symbol"] in occupied_modify_syms:
                continue
            if h["op"] == "modify":
                occupied_modify_syms.add(h["symbol"])
            selected.append({**h, "graft_disposition": "grafted_unablated"})
        fused_src = _compose_fused_source(primary_src, primary_meta, selected)
        if isinstance(test_cmd, str) and test_cmd.strip():
            baseline_eval = _evaluate_in_cleanroom(p_dir, norm_target, primary_src, test_cmd.strip(), timeout)
            final_eval = _evaluate_in_cleanroom(p_dir, norm_target, fused_src, test_cmd.strip(), timeout)
        retained_hunks = selected
    else:
        assert isinstance(test_cmd, str)
        clean_cmd = test_cmd.strip()
        baseline_eval = _evaluate_in_cleanroom(p_dir, norm_target, primary_src, clean_cmd, timeout)
        cur_active: list[dict[str, Any]] = []
        cur_eval = baseline_eval
        active_by_sym: dict[str, int] = {}

        # Stage 1: Clean-room per-hunk regression gate
        for h in candidate_hunks:
            sym = h["symbol"]
            trial_list = list(cur_active)
            replaced_idx: int | None = None
            if h["op"] == "modify" and sym in active_by_sym:
                replaced_idx = active_by_sym[sym]
                trial_list[replaced_idx] = h
            else:
                trial_list.append(h)

            trial_src = _compose_fused_source(primary_src, primary_meta, trial_list)
            trial_ev = _evaluate_in_cleanroom(p_dir, norm_target, trial_src, clean_cmd, timeout)
            regressed, reg_reason = _causes_regression(cur_eval, trial_ev)
            if regressed:
                reason_msg = f"[CROSSOVER_REGRESSION_REJECTED] {reg_reason}"
                rejected_regression_hunks.append(
                    {
                        "hunk_id": h["hunk_id"],
                        "source_candidate": h["source_candidate"],
                        "symbol": sym,
                        "reason": reason_msg,
                    }
                )
                add_rejection("CROSSOVER_REGRESSION_REJECTED", f"{h['hunk_id']} ({sym}): {reg_reason}", hunk_id=h["hunk_id"], symbol=sym)
                continue

            if replaced_idx is not None:
                drop_vs_prev, _ = _compute_revert_drop(trial_ev, cur_eval)
                if drop_vs_prev <= 0.0:
                    reason_msg = "[UNNEEDED_RESIDUE_HUNK] zero test or metric delta over competing hunk"
                    pruned_residue_hunks.append(
                        {
                            "hunk_id": h["hunk_id"],
                            "source_candidate": h["source_candidate"],
                            "symbol": sym,
                            "reason": reason_msg,
                        }
                    )
                    add_rejection("UNNEEDED_RESIDUE_HUNK", f"{h['hunk_id']} ({sym}): zero lift over prior hunk", hunk_id=h["hunk_id"], symbol=sym)
                    continue
                cur_active[replaced_idx] = h
            else:
                if h["op"] == "modify":
                    active_by_sym[sym] = len(cur_active)
                cur_active.append(h)
            cur_eval = trial_ev

        # Stage 2: Leave-one-out Delta Residue Attribution (revert each grafted hunk in clean-room)
        survivors = list(cur_active)
        idx_scan = 0
        while idx_scan < len(survivors):
            h_target = survivors[idx_scan]
            without_h = [x for i, x in enumerate(survivors) if i != idx_scan]
            reverted_src = _compose_fused_source(primary_src, primary_meta, without_h)
            reverted_ev = _evaluate_in_cleanroom(p_dir, norm_target, reverted_src, clean_cmd, timeout)

            rev_improved, _ = _causes_regression(reverted_ev, cur_eval)
            if rev_improved:
                reason_msg = "[CROSSOVER_REGRESSION_REJECTED] reverting hunk improved fused test/metric score"
                rejected_regression_hunks.append(
                    {
                        "hunk_id": h_target["hunk_id"],
                        "source_candidate": h_target["source_candidate"],
                        "symbol": h_target["symbol"],
                        "reason": reason_msg,
                    }
                )
                add_rejection(
                    "CROSSOVER_REGRESSION_REJECTED",
                    f"{h_target['hunk_id']} ({h_target['symbol']}): interaction regression detected on revert",
                    hunk_id=h_target["hunk_id"],
                    symbol=h_target["symbol"],
                )
                survivors.pop(idx_scan)
                cur_eval = reverted_ev
                continue

            drop_val, fixed_witnesses = _compute_revert_drop(cur_eval, reverted_ev)
            if drop_val <= 0.0:
                reason_msg = "[UNNEEDED_RESIDUE_HUNK] zero test or metric delta on revert"
                pruned_residue_hunks.append(
                    {
                        "hunk_id": h_target["hunk_id"],
                        "source_candidate": h_target["source_candidate"],
                        "symbol": h_target["symbol"],
                        "reason": reason_msg,
                    }
                )
                add_rejection(
                    "UNNEEDED_RESIDUE_HUNK",
                    f"{h_target['hunk_id']} ({h_target['symbol']}): zero test or metric delta on revert",
                    hunk_id=h_target["hunk_id"],
                    symbol=h_target["symbol"],
                )
                survivors.pop(idx_scan)
                cur_eval = reverted_ev
                continue

            h_retained = {
                **h_target,
                "graft_disposition": "retained",
                "dra_revert_score_drop": drop_val,
                "unique_witnesses_passed": fixed_witnesses,
                "regressions_introduced": 0,
            }
            survivors[idx_scan] = h_retained
            idx_scan += 1

        retained_hunks = survivors
        fused_src = _compose_fused_source(primary_src, primary_meta, retained_hunks)
        final_eval = cur_eval

    def _serialize_eval(ev: dict[str, Any] | None) -> dict[str, Any] | None:
        if ev is None:
            return None
        return {
            "exit_code": ev["exit_code"],
            "passed": ev["passed"],
            "failed": ev["failed"],
            "total": ev["total"],
            "metric": ev["metric"],
            "failed_tests": sorted(ev["failed_tests"]),
        }

    public_hunks = [
        {
            "hunk_id": h["hunk_id"],
            "source_candidate": h["source_candidate"],
            "symbol": h["symbol"],
            "diff_lines": h["diff_lines"],
            "graft_disposition": h.get("graft_disposition", "retained"),
            "dra_revert_score_drop": h.get("dra_revert_score_drop", 0.0),
            "unique_witnesses_passed": h.get("unique_witnesses_passed", []),
            "regressions_introduced": 0,
            "patch_text": h["patch_text"],
        }
        for h in retained_hunks
    ]
    all_manifests = [
        {
            "hunk_id": h["hunk_id"],
            "source_candidate": h["source_candidate"],
            "symbol": h["symbol"],
            "op": h["op"],
            "diff_lines": h["diff_lines"],
            "patch_text": h["patch_text"],
        }
        for h in candidate_hunks
    ]

    if out_fused_path is not None:
        out_fused_path.parent.mkdir(parents=True, exist_ok=True)
        out_fused_path.write_text(fused_src, encoding="utf-8")

    ok = len(errors) == 0
    manifest_out = {
        "ok": ok,
        "valid": ok,
        "subcommand": "tournament-fuse",
        "primary_parent": p_id,
        "inspirations": [iid for iid, _, _ in insp_entries],
        "target_module": norm_target,
        "baseline_eval": _serialize_eval(baseline_eval),
        "final_eval": _serialize_eval(final_eval),
        "orthogonal_inspiration_hunks": public_hunks,
        "rejected_regression_hunks": rejected_regression_hunks,
        "pruned_residue_hunks": pruned_residue_hunks,
        "search_replace_hunks": all_manifests,
        "fused_content": fused_src,
        "errors": errors,
        "warnings": warnings,
        "diagnostics": diagnostics,
    }
    if out_manifest_path is not None:
        out_manifest_path.parent.mkdir(parents=True, exist_ok=True)
        out_manifest_path.write_text(json.dumps(manifest_out, indent=2) + "\n", encoding="utf-8")
    return manifest_out


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tournament_fuse.py",
        description="Differential test discriminator and DRA hunk-ablation tournament synthesizer.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_disc = sub.add_parser("diff-discriminate", help="Find differential witness inputs across candidates.")
    p_disc.add_argument("--candidates", nargs="+", required=True, help="2+ candidate workspace directories.")
    p_disc.add_argument("--target-module", required=True, help="Relative target module path.")
    p_disc.add_argument("--callables", nargs="*", default=None, help="Optional callable names (fn or Class.method).")
    p_disc.add_argument("--seed", type=int, default=0, help="Deterministic RNG seed.")
    p_disc.add_argument("--max-trials", type=int, default=48, help="Max edge trials per callable.")
    p_disc.add_argument("--timeout", type=float, default=15.0, help="Per-candidate subprocess timeout.")
    p_disc.add_argument("--out", type=Path, default=None, help="Optional output JSON path.")
    p_disc.add_argument("--json", action="store_true", help="Emit JSON output.")

    p_fuse = sub.add_parser("tournament-fuse", help="AST hunk crossover with clean-room DRA ablation.")
    p_fuse.add_argument("--primary", required=True, type=Path, help="Primary candidate directory.")
    p_fuse.add_argument("--inspirations", nargs="+", required=True, type=Path, help="1+ inspiration directories.")
    p_fuse.add_argument("--fused-target", required=True, help="Relative target Python file path.")
    p_fuse.add_argument("--test-cmd", default=None, help="Test command for clean-room DRA ablation.")
    p_fuse.add_argument("--ablate-hunks", action="store_true", help="Enable clean-room DRA toggle ablation.")
    p_fuse.add_argument("--out", type=Path, default=None, help="Optional output manifest JSON path.")
    p_fuse.add_argument("--out-fused", type=Path, default=None, help="Optional path to write fused Python file.")
    p_fuse.add_argument("--timeout", type=float, default=20.0, help="Per-cleanroom test timeout.")
    p_fuse.add_argument("--json", action="store_true", help="Emit JSON output.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "diff-discriminate":
        res = diff_discriminate(
            args.candidates,
            args.target_module,
            callables=args.callables,
            seed=args.seed,
            max_trials_per_callable=args.max_trials,
            timeout=args.timeout,
            out_path=args.out,
        )
        if args.json:
            print(json.dumps(res, indent=2))
        else:
            print(f"[diff-discriminate] {'PASS' if res['ok'] else 'FAIL'} witnesses={res['divergent_witness_count']}")
        return 0 if res["ok"] else 1

    res = tournament_fuse(
        args.primary,
        args.inspirations,
        args.fused_target,
        test_cmd=args.test_cmd,
        ablate_hunks=args.ablate_hunks,
        out_manifest_path=args.out,
        out_fused_path=args.out_fused,
        timeout=args.timeout,
    )
    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print(
            f"[tournament-fuse] {'PASS' if res['ok'] else 'FAIL'} "
            f"retained={len(res['orthogonal_inspiration_hunks'])} "
            f"rejected={len(res['rejected_regression_hunks'])} "
            f"pruned={len(res['pruned_residue_hunks'])}"
        )
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
