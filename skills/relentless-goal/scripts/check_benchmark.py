#!/usr/bin/env python3
"""Deterministic 7-point benchmark-checklist validator and interleaved runner (`check-benchmark`)."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import shlex
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Sequence

PLACEHOLDER_LIMITERS = frozenset(
    {"", "unknown", "none", "n/a", "na", "null", "tbd", "todo", "unspecified", "unmeasured"}
)
BASELINE_SIDE_ALIASES = frozenset({"a", "baseline", "base", "before", "control"})
CANDIDATE_SIDE_ALIASES = frozenset({"b", "candidate", "cand", "after", "treatment"})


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


def _build_exec_args(tokens: list[str], run_cwd: Path) -> list[str]:
    if tokens and tokens[0].lower() in ("python", "python3", "python.exe", "python3.exe"):
        rest = list(tokens[1:])
        while rest and rest[0] in ("-I", "-B", "-s", "-E"):
            rest = rest[1:]
        cwd_s = str(run_cwd)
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
                f"import os, sys; cr = {cwd_s!r}; sys.path.insert(0, cr); "
                f"sys.argv = {rest!r}; "
                f"p = {script_target!r}; "
                f"p_res = p if os.path.isabs(p) else os.path.join(cr, p); "
                f"g = {{'__name__': '__main__', '__file__': p_res, '__package__': None}}; "
                f"_b = open(p_res, 'rb').read(); "
                f"exec(compile(_b, p_res, 'exec'), g)"
            )
            return [sys.executable, "-I", "-B", "-c", bootstrap]
        return [sys.executable, "-I", "-B"] + rest
    return tokens


def _normalize_side(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    low = raw.strip().lower()
    if low in BASELINE_SIDE_ALIASES:
        return "A"
    if low in CANDIDATE_SIDE_ALIASES:
        return "B"
    return None


def _run_live_interleaved(
    baseline_cmd: str,
    candidate_cmd: str,
    *,
    cwd: Path,
    trials: int,
    limiter: str | None,
    theoretical_ceiling: float | None,
    work_units: int | None,
    timeout: float,
) -> tuple[dict[str, Any] | None, str | None]:
    try:
        base_toks = _split_cmd_tokens(baseline_cmd.strip())
        cand_toks = _split_cmd_tokens(candidate_cmd.strip())
    except ValueError as exc:
        return None, f"[INVALID_BENCH_CMD] Failed parsing command: {exc}"
    if not base_toks or not cand_toks:
        return None, "[INVALID_BENCH_CMD] Both --baseline-cmd and --candidate-cmd must be non-empty."

    base_args = _build_exec_args(base_toks, cwd)
    cand_args = _build_exec_args(cand_toks, cwd)
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONNOUSERSITE"] = "1"
    env["PYTHONHASHSEED"] = "0"

    recorded_trials: list[dict[str, Any]] = []
    base_errs = 0
    cand_errs = 0

    for _ in range(trials):
        for side_label, exec_args in (("baseline", base_args), ("candidate", cand_args)):
            t0 = time.perf_counter()
            try:
                proc = subprocess.run(
                    exec_args,
                    cwd=str(cwd),
                    env=env,
                    capture_output=True,
                    timeout=timeout,
                    shell=False,
                    check=False,
                )
                dur_ms = (time.perf_counter() - t0) * 1000.0
                rc = proc.returncode
                out_bytes = proc.stdout or b""
            except subprocess.TimeoutExpired:
                dur_ms = (time.perf_counter() - t0) * 1000.0
                rc = -1
                out_bytes = b""
            except OSError as exc:
                return None, f"[INVALID_BENCH_CMD] Failed starting {side_label} command: {exc}"

            err_cnt = 0 if rc == 0 else 1
            if side_label == "baseline":
                base_errs += err_cnt
            else:
                cand_errs += err_cnt

            parsed_work: int | float = work_units if work_units is not None else len(out_bytes)
            digest_str = hashlib.sha256(out_bytes).hexdigest() if out_bytes else ""
            if out_bytes:
                text_s = out_bytes.decode("utf-8", errors="replace").strip()
                if text_s.startswith("{"):
                    try:
                        j_obj: Any = json.loads(text_s)
                    except json.JSONDecodeError:
                        j_obj = None
                    if isinstance(j_obj, dict):
                        for wk in ("work_units", "items_processed", "rows_processed", "bytes_processed"):
                            if _is_num(j_obj.get(wk)):
                                parsed_work = j_obj[wk]
                                break
                        if isinstance(j_obj.get("output_digest"), str) and j_obj["output_digest"].strip():
                            digest_str = j_obj["output_digest"].strip()

            recorded_trials.append(
                {
                    "side": side_label,
                    "duration_ms": round(dur_ms, 6),
                    "errors": err_cnt,
                    "output_digest": digest_str,
                    "work_units": parsed_work,
                }
            )

    bench_payload: dict[str, Any] = {
        "limiter": limiter if limiter is not None else "",
        "tuned_parity": True,
        "baseline_errors": base_errs,
        "candidate_errors": cand_errs,
        "trials": recorded_trials,
    }
    if theoretical_ceiling is not None:
        bench_payload["theoretical_ceiling"] = theoretical_ceiling
    return bench_payload, None

def _extract_trial_series(
    data: dict[str, Any],
    min_trials: int,
    errors: list[str],
) -> tuple[list[float], list[float], list[dict[str, Any]], list[dict[str, Any]], bool]:
    base_vals: list[float] = []
    cand_vals: list[float] = []
    base_objs: list[dict[str, Any]] = []
    cand_objs: list[dict[str, Any]] = []
    interleaved_ok = False

    raw_trials = data.get("trials")
    if isinstance(raw_trials, list):
        sides: list[str] = []
        for idx, item in enumerate(raw_trials):
            if not isinstance(item, dict):
                errors.append(f"[INSUFFICIENT_BENCHMARK_TRIALS] Trial[{idx}] is not an object.")
                return base_vals, cand_vals, base_objs, cand_objs, False
            side = _normalize_side(item.get("side"))
            if side is None:
                errors.append(f"[INSUFFICIENT_BENCHMARK_TRIALS] Trial[{idx}] has invalid side={item.get('side')!r}.")
                return base_vals, cand_vals, base_objs, cand_objs, False
            val: Any = None
            for vk in ("duration_ms", "latency_ms", "elapsed_ms", "duration_s", "value", "throughput"):
                if vk in item:
                    val = item[vk]
                    break
            if not _is_num(val):
                errors.append(f"[PHYSICAL_BOUND_VIOLATION] Trial[{idx}] has non-numeric measurement {val!r}.")
                return base_vals, cand_vals, base_objs, cand_objs, False
            fval = float(val)
            if fval <= 0.0:
                errors.append(f"[PHYSICAL_BOUND_VIOLATION] Trial[{idx}] measurement {fval} must be > 0.")
                return base_vals, cand_vals, base_objs, cand_objs, False
            sides.append(side)
            if side == "A":
                base_vals.append(fval)
                base_objs.append(item)
            else:
                cand_vals.append(fval)
                cand_objs.append(item)

        if len(base_vals) < min_trials or len(cand_vals) < min_trials:
            errors.append(
                f"[INSUFFICIENT_BENCHMARK_TRIALS] Need >= {min_trials} trials per side, "
                f"got baseline={len(base_vals)}, candidate={len(cand_vals)}."
            )
        elif len(base_vals) != len(cand_vals):
            errors.append(
                f"[INSUFFICIENT_BENCHMARK_TRIALS] Unbalanced A/B trial counts: "
                f"baseline={len(base_vals)} vs candidate={len(cand_vals)}."
            )
        elif any(sides[i] == sides[i - 1] for i in range(1, len(sides))):
            errors.append(
                "[INSUFFICIENT_BENCHMARK_TRIALS] Trials are batched rather than strictly interleaved (A, B, A, B, ...)."
            )
        else:
            interleaved_ok = True
        return base_vals, cand_vals, base_objs, cand_objs, interleaved_ok

    raw_b = data.get("baseline_trials", data.get("baseline_runs", data.get("a_trials")))
    raw_c = data.get("candidate_trials", data.get("candidate_runs", data.get("b_trials")))
    if not isinstance(raw_b, list) or not isinstance(raw_c, list):
        errors.append(
            "[INSUFFICIENT_BENCHMARK_TRIALS] Benchmark JSON must provide 'trials' or 'baseline_trials'/'candidate_trials'."
        )
        return base_vals, cand_vals, base_objs, cand_objs, False

    for side_lbl, seq, target_list in (("baseline", raw_b, base_vals), ("candidate", raw_c, cand_vals)):
        for idx, x in enumerate(seq):
            if not _is_num(x):
                errors.append(f"[PHYSICAL_BOUND_VIOLATION] {side_lbl}[{idx}] is not a finite non-bool number: {x!r}.")
                return base_vals, cand_vals, base_objs, cand_objs, False
            fx = float(x)
            if fx <= 0.0:
                errors.append(f"[PHYSICAL_BOUND_VIOLATION] {side_lbl}[{idx}]={fx} must be > 0.")
                return base_vals, cand_vals, base_objs, cand_objs, False
            target_list.append(fx)

    if len(base_vals) < min_trials or len(cand_vals) < min_trials:
        errors.append(
            f"[INSUFFICIENT_BENCHMARK_TRIALS] Need >= {min_trials} trials per side, "
            f"got baseline={len(base_vals)}, candidate={len(cand_vals)}."
        )
        return base_vals, cand_vals, base_objs, cand_objs, False
    if len(base_vals) != len(cand_vals):
        errors.append(
            f"[INSUFFICIENT_BENCHMARK_TRIALS] Unbalanced trial counts: baseline={len(base_vals)}, candidate={len(cand_vals)}."
        )
        return base_vals, cand_vals, base_objs, cand_objs, False

    order_spec = data.get("trial_order", data.get("execution_order", data.get("schedule")))
    if isinstance(order_spec, str) and order_spec.strip():
        norm_ord = [_normalize_side(ch) for ch in order_spec.strip() if not ch.isspace() and ch != ","]
        if (
            len(norm_ord) == len(base_vals) + len(cand_vals)
            and all(s is not None for s in norm_ord)
            and all(norm_ord[i] != norm_ord[i - 1] for i in range(1, len(norm_ord)))
        ):
            interleaved_ok = True
        else:
            errors.append("[INSUFFICIENT_BENCHMARK_TRIALS] 'trial_order' is not strictly alternating A/B.")
    elif isinstance(order_spec, list):
        norm_ord = [_normalize_side(x) for x in order_spec]
        if (
            len(norm_ord) == len(base_vals) + len(cand_vals)
            and all(s is not None for s in norm_ord)
            and all(norm_ord[i] != norm_ord[i - 1] for i in range(1, len(norm_ord)))
        ):
            interleaved_ok = True
        else:
            errors.append("[INSUFFICIENT_BENCHMARK_TRIALS] 'trial_order' list is not strictly alternating A/B.")
    elif data.get("interleaved") is True:
        interleaved_ok = True
    else:
        errors.append(
            "[INSUFFICIENT_BENCHMARK_TRIALS] Paired arrays must declare interleaved=true or an alternating trial_order."
        )

    return base_vals, cand_vals, base_objs, cand_objs, interleaved_ok


def audit_check_benchmark(
    bench_path: Path | dict[str, Any] | None = None,
    *,
    baseline_cmd: str | None = None,
    candidate_cmd: str | None = None,
    cwd: Path | None = None,
    min_trials: int = 5,
    trials: int = 5,
    limiter: str | None = None,
    theoretical_ceiling: float | None = None,
    work_units: int | None = None,
    timeout: float = 30.0,
    out_path: Path | None = None,
) -> dict[str, Any]:
    errors: list[str] = []
    checklist = {
        "1_limiter_named": False,
        "2_tuned_parity": False,
        "3_physical_bounds": False,
        "4_zero_error_regression": False,
        "5_interleaved_repeatability": False,
        "6_e2e_relevance": False,
        "7_work_and_digest_parity": False,
    }
    result: dict[str, Any] = {
        "command": "check-benchmark",
        "source": str(bench_path) if isinstance(bench_path, Path) else ("live_runner" if baseline_cmd else "dict"),
        "min_trials": min_trials,
        "limiter": None,
        "baseline_trials_count": 0,
        "candidate_trials_count": 0,
        "baseline_median": None,
        "candidate_median": None,
        "baseline_range": None,
        "candidate_range": None,
        "speedup": None,
        "theoretical_ceiling": None,
        "baseline_errors": None,
        "candidate_errors": None,
        "checklist": checklist,
        "verdict": "inconclusive",
        "passed": False,
        "errors": errors,
    }

    if not _is_int(min_trials) or min_trials < 5:
        errors.append(f"[INVALID_ARG] --min-trials must be an int >= 5, got {min_trials!r}.")
        return result
    if not _is_int(trials) or trials < min_trials:
        if baseline_cmd is not None or candidate_cmd is not None:
            errors.append(f"[INSUFFICIENT_BENCHMARK_TRIALS] Live --trials={trials!r} must be >= {min_trials}.")
            return result
    if not _is_num(timeout) or float(timeout) <= 0.0:
        errors.append(f"[INVALID_ARG] --timeout must be > 0, got {timeout!r}.")
        return result
    if work_units is not None and (not _is_int(work_units) or work_units <= 0):
        errors.append(f"[INVALID_ARG] --work-units must be a positive int, got {work_units!r}.")
        return result

    data: dict[str, Any] | None = None
    if baseline_cmd is not None or candidate_cmd is not None:
        if not baseline_cmd or not candidate_cmd:
            errors.append("[INVALID_ARG] Both --baseline-cmd and --candidate-cmd are required for live runs.")
            return result
        run_cwd = cwd.resolve() if cwd is not None else Path.cwd()
        if not run_cwd.is_dir():
            errors.append(f"[INVALID_ARG] --cwd directory does not exist: {run_cwd}")
            return result
        live_data, cmd_err = _run_live_interleaved(
            baseline_cmd,
            candidate_cmd,
            cwd=run_cwd,
            trials=trials,
            limiter=limiter,
            theoretical_ceiling=theoretical_ceiling,
            work_units=work_units,
            timeout=float(timeout),
        )
        if cmd_err is not None or live_data is None:
            errors.append(cmd_err or "[INVALID_BENCH_CMD] Live benchmark execution failed.")
            return result
        data = live_data
        if out_path is not None:
            try:
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            except OSError as exc:
                errors.append(f"[IO_ERROR] Failed writing benchmark JSON {out_path}: {exc}")
                return result
    elif isinstance(bench_path, dict):
        data = dict(bench_path)
    elif isinstance(bench_path, Path):
        if not bench_path.is_file():
            errors.append(f"[FILE_NOT_FOUND] Benchmark JSON file not found: {bench_path}")
            return result
        try:
            loaded = json.loads(bench_path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"[INVALID_JSON] Failed reading {bench_path}: {exc}")
            return result
        if not isinstance(loaded, dict):
            errors.append("[INVALID_JSON] Benchmark JSON root must be an object.")
            return result
        data = loaded
    else:
        errors.append("[INVALID_ARG] Provide <bench.json> or both --baseline-cmd and --candidate-cmd.")
        return result

    # Point 1: Named physical bottleneck limiter
    raw_lim = limiter if limiter is not None else (
        data.get("limiter", data.get("bottleneck_limiter", data.get("physical_limiter")))
    )
    if isinstance(raw_lim, str) and raw_lim.strip().lower() not in PLACEHOLDER_LIMITERS:
        result["limiter"] = raw_lim.strip()
        checklist["1_limiter_named"] = True
    else:
        errors.append(
            f"[MISSING_BOTTLENECK_LIMITER] Benchmark must declare a concrete physical limiter (got {raw_lim!r})."
        )

    # Point 2: Tuned parity
    tuned_flag = data.get("tuned_parity", data.get("both_sides_tuned", True))
    b_tuned = data.get("baseline_tuned", True)
    c_tuned = data.get("candidate_tuned", True)
    if tuned_flag is True and b_tuned is True and c_tuned is True:
        checklist["2_tuned_parity"] = True
    else:
        errors.append("[UNTUNED_BENCHMARK_CONFIGURATION] Both baseline and candidate must run with production tuning.")

    # Point 5: >= min_trials interleaved A/B trials + median speedup
    errs_before_trials = len(errors)
    base_vals, cand_vals, base_objs, cand_objs, interleaved_ok = _extract_trial_series(data, min_trials, errors)
    result["baseline_trials_count"] = len(base_vals)
    result["candidate_trials_count"] = len(cand_vals)

    higher_better = (
        data.get("higher_is_better") is True
        or data.get("metric_direction") in ("higher_is_better", "maximize", "max")
    )
    speedup: float | None = None
    if base_vals and cand_vals:
        b_med = float(statistics.median(base_vals))
        c_med = float(statistics.median(cand_vals))
        result["baseline_median"] = round(b_med, 6)
        result["candidate_median"] = round(c_med, 6)
        result["baseline_range"] = [round(min(base_vals), 6), round(max(base_vals), 6)]
        result["candidate_range"] = [round(min(cand_vals), 6), round(max(cand_vals), 6)]
        speedup = (c_med / b_med) if higher_better else (b_med / c_med)
        result["speedup"] = round(speedup, 6)
        if speedup <= 1.0 + 1e-12:
            errors.append(
                f"[NO_POSITIVE_MEDIAN_IMPROVEMENT] Speedup={speedup:.6f} <= 1.0 "
                f"(baseline_median={b_med:.6g}, candidate_median={c_med:.6g})."
            )
        elif interleaved_ok and len(errors) == errs_before_trials:
            checklist["5_interleaved_repeatability"] = True

    # Point 3: Physical & Amdahl bound sanity
    bounds_ok = not any("[PHYSICAL_BOUND_VIOLATION]" in e for e in errors)
    ceil_raw = theoretical_ceiling if theoretical_ceiling is not None else (
        data.get("theoretical_ceiling", data.get("max_theoretical_speedup"))
    )
    if ceil_raw is not None:
        if not _is_num(ceil_raw) or float(ceil_raw) < 1.0:
            errors.append(f"[PHYSICAL_BOUND_VIOLATION] Invalid theoretical_ceiling={ceil_raw!r} (must be >= 1.0).")
            bounds_ok = False
        else:
            ceil_f = float(ceil_raw)
            result["theoretical_ceiling"] = ceil_f
            if speedup is not None and speedup > ceil_f + 1e-9:
                errors.append(
                    f"[PHYSICAL_BOUND_VIOLATION] Measured speedup {speedup:.4f}x exceeds "
                    f"theoretical_ceiling {ceil_f:.4f}x."
                )
                bounds_ok = False

    amdahl_f = data.get("target_fraction", data.get("optimized_fraction", data.get("amdahl_fraction")))
    if amdahl_f is not None:
        if not _is_num(amdahl_f) or float(amdahl_f) <= 0.0 or float(amdahl_f) > 1.0:
            errors.append(f"[PHYSICAL_BOUND_VIOLATION] Invalid Amdahl target_fraction={amdahl_f!r} (must be in (0, 1]).")
            bounds_ok = False
        elif float(amdahl_f) < 1.0 and speedup is not None:
            amdahl_ceil = 1.0 / (1.0 - float(amdahl_f))
            if result["theoretical_ceiling"] is None:
                result["theoretical_ceiling"] = round(amdahl_ceil, 6)
            if speedup > amdahl_ceil + 1e-6:
                errors.append(
                    f"[PHYSICAL_BOUND_VIOLATION] Measured speedup {speedup:.4f}x exceeds "
                    f"Amdahl bound {amdahl_ceil:.4f}x for fraction={float(amdahl_f):.4f}."
                )
                bounds_ok = False
    checklist["3_physical_bounds"] = bounds_ok and speedup is not None

    # Point 6: End-to-end relevance
    e2e_share = data.get("end_to_end_share", 1.0)
    if not _is_num(e2e_share) or float(e2e_share) <= 0.0 or float(e2e_share) > 1.0:
        errors.append(f"[PHYSICAL_BOUND_VIOLATION] end_to_end_share={e2e_share!r} must be in (0, 1].")
    else:
        claimed_e2e = data.get("claimed_e2e_speedup")
        if claimed_e2e is not None and float(e2e_share) < 1.0:
            if not _is_num(claimed_e2e) or float(claimed_e2e) > (1.0 / (1.0 - float(e2e_share))) + 1e-6:
                errors.append(
                    f"[PHYSICAL_BOUND_VIOLATION] claimed_e2e_speedup={claimed_e2e!r} exceeds share ceiling."
                )
            else:
                checklist["6_e2e_relevance"] = True
        else:
            checklist["6_e2e_relevance"] = True

    # Point 4: Error counts (candidate_errors == 0 and <= baseline_errors)
    raw_be = data.get("baseline_errors")
    raw_ce = data.get("candidate_errors")
    if raw_be is None and base_objs and all(_is_int(o.get("errors")) for o in base_objs):
        raw_be = sum(int(o["errors"]) for o in base_objs)
    if raw_ce is None and cand_objs and all(_is_int(o.get("errors")) for o in cand_objs):
        raw_ce = sum(int(o["errors"]) for o in cand_objs)

    if not _is_int(raw_be) or not _is_int(raw_ce) or int(raw_be) < 0 or int(raw_ce) < 0:
        errors.append(
            f"[BENCHMARK_ERROR_REGRESSION] baseline_errors={raw_be!r} and candidate_errors={raw_ce!r} "
            "must be non-negative non-bool ints."
        )
    else:
        be_i, ce_i = int(raw_be), int(raw_ce)
        result["baseline_errors"] = be_i
        result["candidate_errors"] = ce_i
        trial_err_mismatch = (
            any(_is_int(o.get("errors")) and int(o["errors"]) > 0 for o in cand_objs) and ce_i == 0
        )
        if trial_err_mismatch or ce_i != 0 or ce_i > be_i:
            errors.append(
                f"[BENCHMARK_ERROR_REGRESSION] Require candidate_errors == 0 and <= baseline_errors "
                f"(got baseline_errors={be_i}, candidate_errors={ce_i})."
            )
        else:
            checklist["4_zero_error_regression"] = True

    # Point 7: Output digest parity & positive work-happened count
    b_dig = data.get("baseline_output_digest", data.get("baseline_digest", data.get("baseline_sha256")))
    c_dig = data.get("candidate_output_digest", data.get("candidate_digest", data.get("candidate_sha256")))
    if b_dig is None and base_objs:
        b_set = {o.get("output_digest") for o in base_objs}
        if len(b_set) == 1:
            b_dig = next(iter(b_set))
        else:
            b_dig = "__DRIFT_BASE__"
    if c_dig is None and cand_objs:
        c_set = {o.get("output_digest") for o in cand_objs}
        if len(c_set) == 1:
            c_dig = next(iter(c_set))
        else:
            c_dig = "__DRIFT_CAND__"
    if b_dig is None and c_dig is None and isinstance(data.get("output_digest"), str) and data.get("output_parity") is not False:
        b_dig = data["output_digest"]
        c_dig = data["output_digest"]

    digest_ok = (
        isinstance(b_dig, str)
        and isinstance(c_dig, str)
        and bool(b_dig.strip())
        and b_dig not in {"__DRIFT_BASE__", "__DRIFT_CAND__"}
        and b_dig.strip() == c_dig.strip()
    )
    if not digest_ok:
        errors.append(
            f"[BENCHMARK_WORK_SKIPPED_OR_DRIFT] Output digest missing or mismatched "
            f"(baseline={b_dig!r}, candidate={c_dig!r})."
        )

    b_work = data.get("baseline_work_units", data.get("baseline_items", data.get("baseline_work_count")))
    c_work = data.get("candidate_work_units", data.get("candidate_items", data.get("candidate_work_count")))
    if b_work is None and base_objs:
        bw_vals = [o.get("work_units", o.get("items_processed")) for o in base_objs]
        if all(_is_num(v) for v in bw_vals) and len({float(v) for v in bw_vals}) == 1:
            b_work = bw_vals[0]
    if c_work is None and cand_objs:
        cw_vals = [o.get("work_units", o.get("items_processed")) for o in cand_objs]
        if all(_is_num(v) for v in cw_vals) and len({float(v) for v in cw_vals}) == 1:
            c_work = cw_vals[0]
    if b_work is None and c_work is None:
        shared_w = data.get("work_units", data.get("items_processed", data.get("rows_processed", data.get("work_count"))))
        if shared_w is not None:
            b_work, c_work = shared_w, shared_w

    work_ok = (
        _is_num(b_work)
        and _is_num(c_work)
        and float(b_work) > 0.0
        and abs(float(b_work) - float(c_work)) <= 1e-9
    )
    if not work_ok:
        errors.append(
            f"[BENCHMARK_WORK_SKIPPED_OR_DRIFT] Work-happened count must be > 0 and equal across sides "
            f"(baseline={b_work!r}, candidate={c_work!r})."
        )

    checklist["7_work_and_digest_parity"] = digest_ok and work_ok
    passed = len(errors) == 0
    result["passed"] = passed
    if passed:
        result["verdict"] = "faster"
    elif speedup is not None and speedup < 1.0 and checklist["1_limiter_named"] and checklist["4_zero_error_regression"]:
        result["verdict"] = "slower"
    else:
        result["verdict"] = "inconclusive"
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="check_benchmark.py",
        description="Validate benchmark JSON or run live interleaved A/B trials against the 7-point checklist.",
    )
    parser.add_argument("bench_path", nargs="?", type=Path, default=None, help="Path to <bench.json>.")
    parser.add_argument("--baseline-cmd", type=str, default=None, help="Live baseline command (side A).")
    parser.add_argument("--candidate-cmd", type=str, default=None, help="Live candidate command (side B).")
    parser.add_argument("--cwd", type=Path, default=None, help="Working directory for live commands.")
    parser.add_argument("--min-trials", type=int, default=5, help="Minimum interleaved trials per side (default: 5).")
    parser.add_argument("--trials", type=int, default=5, help="Number of live interleaved trial pairs (default: 5).")
    parser.add_argument("--limiter", type=str, default=None, help="Named physical bottleneck limiter.")
    parser.add_argument("--theoretical-ceiling", type=float, default=None, help="Optional speedup ceiling (>= 1.0).")
    parser.add_argument("--work-units", type=int, default=None, help="Explicit positive work-unit count per trial.")
    parser.add_argument("--timeout", type=float, default=30.0, help="Per-trial command timeout in seconds.")
    parser.add_argument("--out", type=Path, default=None, help="Optional path to save live <bench.json>.")
    parser.add_argument("--json", action="store_true", help="Emit JSON report.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    report = audit_check_benchmark(
        args.bench_path,
        baseline_cmd=args.baseline_cmd,
        candidate_cmd=args.candidate_cmd,
        cwd=args.cwd,
        min_trials=args.min_trials,
        trials=args.trials,
        limiter=args.limiter,
        theoretical_ceiling=args.theoretical_ceiling,
        work_units=args.work_units,
        timeout=args.timeout,
        out_path=args.out,
    )
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        status = "PASS" if report["passed"] else "FAIL"
        spd = f"{report['speedup']:.4f}x" if report["speedup"] is not None else "n/a"
        print(f"[{status}] {report['command']} verdict={report['verdict']} speedup={spd} limiter={report['limiter']}")
        for err in report["errors"]:
            print(f"  - {err}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
