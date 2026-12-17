#!/usr/bin/env python3
"""Clean-room notebook/model provenance and OAT sensitivity auditor (`verify-notebook-claims`)."""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Sequence

UNGROUNDED_SOURCES = frozenset(
    {
        "",
        "assumed",
        "assumption",
        "zero_shot",
        "zero-shot",
        "guess",
        "guessed",
        "estimated",
        "unverified",
        "heuristic",
        "magic_number",
        "unknown",
        "none",
        "tbd",
        "todo",
    }
)
DIRECT_GROUNDED_SOURCES = frozenset(
    {"user_prompt", "user_provided", "user_spec", "measured", "empirical_benchmark"}
)
NUMBER_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9_])-?\d[\d,]*(?:\.\d+)?(?:[eE][+-]?\d+)?")

_SWEEP_WORKER_CODE = r'''
import importlib.util, json, math, os, subprocess, sys
from pathlib import Path

def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))

def _load_mod(script_path: Path):
    spec = importlib.util.spec_from_file_location("_prov_model", str(script_path))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load module spec for {script_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_prov_model"] = mod
    spec.loader.exec_module(mod)
    return mod

def _extract_ranking(data: dict):
    opts = data.get("options")
    lower_better = (
        data.get("objective_direction") in ("minimize", "min", "lower_is_better")
        or data.get("lower_is_better") is True
        or data.get("higher_is_better") is False
    )
    rank_metric = data.get("ranking_metric")
    scores = {}
    if isinstance(opts, dict):
        for k, v in opts.items():
            if _is_num(v):
                scores[str(k)] = float(v)
            elif isinstance(v, dict):
                if isinstance(rank_metric, str) and _is_num(v.get(rank_metric)):
                    scores[str(k)] = float(v[rank_metric])
                else:
                    for cand_k in ("utility", "score", "value", "net_score"):
                        if _is_num(v.get(cand_k)):
                            scores[str(k)] = float(v[cand_k])
                            break
                    else:
                        num_vals = [float(x) for x in v.values() if _is_num(x)]
                        if len(num_vals) == 1:
                            scores[str(k)] = num_vals[0]
    elif isinstance(opts, list):
        for item in opts:
            if isinstance(item, dict) and isinstance(item.get("name"), str):
                nm = item["name"]
                for cand_k in ([rank_metric] if isinstance(rank_metric, str) else []) + ["utility", "score", "value"]:
                    if cand_k and _is_num(item.get(cand_k)):
                        scores[nm] = float(item[cand_k])
                        break
    explicit = data.get("rankings") or data.get("ranking")
    if isinstance(explicit, list) and explicit and all(isinstance(x, str) for x in explicit):
        ordered = list(explicit)
    elif scores:
        ordered = [k for k, _ in sorted(scores.items(), key=lambda kv: (kv[1] if lower_better else -kv[1], kv[0]))]
    elif isinstance(data.get("recommended_option"), str):
        ordered = [data["recommended_option"]]
    elif isinstance(data.get("winner"), str):
        ordered = [data["winner"]]
    else:
        ordered = []
    return ordered, scores, lower_better

def main():
    cfg = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    script_path = Path(cfg["script_path"])
    expected_name = cfg["expected_name"]
    perturb_pct = float(cfg["perturb_pct"])
    mod = _load_mod(script_path)

    eval_fn = None
    for fn_name in ("evaluate", "compute_metrics", "run_model"):
        cand = getattr(mod, fn_name, None)
        if callable(cand):
            eval_fn = cand
            break

    inv_fn = getattr(mod, "check_invariants", None)
    if not callable(inv_fn):
        inv_fn = None

    raw_params = cfg.get("parameters") or {}
    if not raw_params:
        for attr in ("PARAMETERS", "PROVENANCE_MANIFEST", "MODEL_SPEC"):
            obj = getattr(mod, attr, None)
            if isinstance(obj, dict):
                if "parameters" in obj and isinstance(obj["parameters"], dict):
                    raw_params = obj["parameters"]
                elif attr == "PARAMETERS":
                    raw_params = obj
                break

    mod_laws = getattr(mod, "CONSERVATION_LAWS", None)
    extra_laws = mod_laws if isinstance(mod_laws, list) else []

    def run_point(params_dict, tag):
        if eval_fn is not None:
            out = eval_fn(dict(params_dict))
            if not isinstance(out, dict):
                raise RuntimeError("Model evaluation function must return a dict")
        else:
            sub = script_path.parent / f"run_{tag}"
            sub.mkdir(parents=True, exist_ok=True)
            target_py = sub / script_path.name
            target_py.write_text(script_path.read_text(encoding="utf-8"), encoding="utf-8")
            env = os.environ.copy()
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            env["PYTHONNOUSERSITE"] = "1"
            env["PYTHONHASHSEED"] = "0"
            env["COOK_PARAM_OVERRIDES"] = json.dumps(params_dict)
            proc = subprocess.run(
                [sys.executable, "-I", "-B", target_py.name],
                cwd=str(sub),
                env=env,
                capture_output=True,
                text=True,
                timeout=float(cfg["timeout"]),
                check=False,
            )
            if proc.returncode != 0:
                raise RuntimeError(f"Subprocess failed ({proc.returncode}): {(proc.stderr or proc.stdout).strip()[:200]}")
            out = None
            for cand_name in (expected_name, "metrics.json"):
                p = sub / cand_name
                if p.is_file():
                    out = json.loads(p.read_text(encoding="utf-8"))
                    break
            if out is None:
                s = proc.stdout.strip()
                if s.startswith("{"):
                    out = json.loads(s)
            if not isinstance(out, dict):
                raise RuntimeError("Perturbation run produced no JSON dict")
        fn_viols = []
        if inv_fn is not None:
            try:
                res = inv_fn(out, dict(params_dict))
                if isinstance(res, dict):
                    for k, ok in res.items():
                        if ok is not True:
                            fn_viols.append(f"{k}=False")
                elif isinstance(res, list):
                    fn_viols.extend(str(x) for x in res)
                elif res is False:
                    fn_viols.append("check_invariants returned False")
            except AssertionError as exc:
                fn_viols.append(str(exc) or "AssertionError in check_invariants")
        return out, fn_viols

    norm_params = {}
    base_vec = {}
    for p_name, spec in raw_params.items():
        if isinstance(spec, dict):
            b = spec.get("baseline", spec.get("value"))
            rng = spec.get("range")
            src = spec.get("source")
        else:
            b, rng, src = spec, None, None
        if not _is_num(b):
            return {"param_error": f"Parameter {p_name!r} has non-numeric baseline {b!r}"}
        norm_params[p_name] = {"baseline": float(b), "range": rng, "source": src}
        base_vec[p_name] = float(b)

    if not norm_params:
        base_out = cfg["baseline_metrics"]
        fn_viols = []
        if inv_fn is not None:
            try:
                res = inv_fn(base_out, {})
                if isinstance(res, dict):
                    fn_viols.extend(f"{k}=False" for k, ok in res.items() if ok is not True)
                elif isinstance(res, list):
                    fn_viols.extend(str(x) for x in res)
            except AssertionError as exc:
                fn_viols.append(str(exc) or "AssertionError in check_invariants")
        return {"parameters": {}, "points": [], "crossovers": [], "fn_violations": fn_viols, "extra_laws": extra_laws}

    base_out, base_fn_viols = run_point(base_vec, "base")
    base_order, _, lower_better = _extract_ranking(base_out)
    base_winner = base_order[0] if base_order else None

    points_out = []
    crossovers = []
    all_fn_viols = [f"baseline: {v}" for v in base_fn_viols]
    run_idx = 0

    for p_name, p_info in norm_params.items():
        b0 = p_info["baseline"]
        if abs(b0) > 1e-15:
            lo_oat = b0 * (1.0 - perturb_pct)
            hi_oat = b0 * (1.0 + perturb_pct)
            if lo_oat > hi_oat:
                lo_oat, hi_oat = hi_oat, lo_oat
        else:
            lo_oat, hi_oat = -perturb_pct, perturb_pct

        sweep_vals = {lo_oat, b0, hi_oat}
        if eval_fn is not None:
            sweep_vals.add(0.5 * (lo_oat + b0))
            sweep_vals.add(0.5 * (b0 + hi_oat))
        rng = p_info.get("range")
        if isinstance(rng, list) and len(rng) == 2 and _is_num(rng[0]) and _is_num(rng[1]) and float(rng[0]) <= float(rng[1]):
            r_lo, r_hi = float(rng[0]), float(rng[1])
            sweep_vals.add(r_lo)
            sweep_vals.add(r_hi)
            if eval_fn is not None:
                for step_i in range(1, 5):
                    sweep_vals.add(r_lo + (r_hi - r_lo) * (step_i / 5.0))

        sorted_vals = sorted(sweep_vals)
        eval_cache = {}
        for val in sorted_vals:
            if abs(val - b0) <= 1e-15:
                eval_cache[val] = base_out
                continue
            run_idx += 1
            vec = dict(base_vec)
            vec[p_name] = val
            try:
                pt_out, pt_viols = run_point(vec, f"{p_name}_{run_idx}")
            except (ValueError, AssertionError, ZeroDivisionError, RuntimeError) as exc:
                all_fn_viols.append(f"{p_name}={val:.6g}: {exc}")
                continue
            eval_cache[val] = pt_out
            for v in pt_viols:
                all_fn_viols.append(f"{p_name}={val:.6g}: {v}")

        points_out.append(
            {
                "parameter": p_name,
                "baseline": b0,
                "lo_val": lo_oat,
                "hi_val": hi_oat,
                "lo_out": eval_cache.get(lo_oat),
                "hi_out": eval_cache.get(hi_oat),
                "base_out": base_out,
                "sweep_outputs": [(v, eval_cache[v]) for v in sorted_vals if v in eval_cache],
            }
        )

        if base_winner is not None:
            valid_pts = [(v, eval_cache[v]) for v in sorted_vals if v in eval_cache]
            for idx in range(len(valid_pts) - 1):
                v_a, out_a = valid_pts[idx]
                v_b, out_b = valid_pts[idx + 1]
                ord_a, sc_a, lb = _extract_ranking(out_a)
                ord_b, sc_b, _ = _extract_ranking(out_b)
                win_a = ord_a[0] if ord_a else None
                win_b = ord_b[0] if ord_b else None
                if win_a and win_b and win_a != win_b and (win_a == base_winner or win_b == base_winner):
                    left_v, right_v = v_a, v_b
                    if eval_fn is not None:
                        for _ in range(28):
                            mid_v = 0.5 * (left_v + right_v)
                            vec = dict(base_vec)
                            vec[p_name] = mid_v
                            try:
                                mid_out, _ = run_point(vec, "bisect")
                            except (ValueError, AssertionError, ZeroDivisionError, RuntimeError):
                                break
                            ord_m, _, _ = _extract_ranking(mid_out)
                            win_m = ord_m[0] if ord_m else win_a
                            if win_m == win_a:
                                left_v = mid_v
                            else:
                                right_v = mid_v
                        theta_star = 0.5 * (left_v + right_v)
                    elif win_a in sc_a and win_b in sc_a and win_a in sc_b and win_b in sc_b:
                        sign = -1.0 if lb else 1.0
                        da = sign * (sc_a[win_a] - sc_a[win_b])
                        db = sign * (sc_b[win_a] - sc_b[win_b])
                        theta_star = v_a + (v_b - v_a) * (da / (da - db)) if abs(da - db) > 1e-15 else 0.5 * (v_a + v_b)
                    else:
                        theta_star = 0.5 * (v_a + v_b)
                    alt_win = win_b if win_a == base_winner else win_a
                    crossovers.append(
                        {
                            "parameter": p_name,
                            "threshold": round(float(theta_star), 6),
                            "winner_below": win_a,
                            "winner_above": win_b,
                            "baseline_winner": base_winner,
                            "flipped_winner": alt_win,
                        }
                    )
                    break

    return {
        "parameters": norm_params,
        "baseline_winner": base_winner,
        "points": points_out,
        "crossovers": crossovers,
        "fn_violations": all_fn_viols,
        "extra_laws": extra_laws,
    }

if __name__ == "__main__":
    print(json.dumps(main()))
'''

def _is_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _is_num(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


def _compare_json_values(
    expected: Any,
    actual: Any,
    path: str,
    abs_tol: float,
    rel_tol: float,
    diffs: list[str],
) -> None:
    if isinstance(expected, bool) or isinstance(actual, bool):
        if not (isinstance(expected, bool) and isinstance(actual, bool) and expected == actual):
            diffs.append(f"{path}: expected {expected!r}, got {actual!r}")
        return
    if isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
        ef, af = float(expected), float(actual)
        if not (math.isfinite(ef) and math.isfinite(af)):
            diffs.append(f"{path}: non-finite float expected={expected!r}, actual={actual!r}")
            return
        tol = max(abs_tol, rel_tol * abs(ef))
        delta = abs(af - ef)
        if delta > tol:
            diffs.append(f"{path}: expected {expected!r}, got {actual!r} (diff={delta:.3e} > tol={tol:.3e})")
        return
    if isinstance(expected, dict) and isinstance(actual, dict):
        exp_keys = set(expected.keys())
        act_keys = set(actual.keys())
        for missing_k in sorted(exp_keys - act_keys):
            diffs.append(f"{path}.{missing_k}: missing key in regenerated output")
        for extra_k in sorted(act_keys - exp_keys):
            diffs.append(f"{path}.{extra_k}: unexpected extra key in regenerated output")
        for k in sorted(exp_keys & act_keys):
            _compare_json_values(expected[k], actual[k], f"{path}.{k}", abs_tol, rel_tol, diffs)
        return
    if isinstance(expected, list) and isinstance(actual, list):
        if len(expected) != len(actual):
            diffs.append(f"{path}: list length expected {len(expected)}, got {len(actual)}")
            return
        for idx, (e_item, a_item) in enumerate(zip(expected, actual)):
            _compare_json_values(e_item, a_item, f"{path}[{idx}]", abs_tol, rel_tol, diffs)
        return
    if type(expected) is not type(actual) or expected != actual:
        diffs.append(f"{path}: expected {expected!r}, got {actual!r}")


def _extract_scalar_metrics(data: dict[str, Any]) -> dict[str, float]:
    out: dict[str, float] = {}
    skip_keys = {"seed"}
    for k, v in data.items():
        if k in skip_keys:
            continue
        if _is_num(v):
            out[k] = float(v)
    sub_metrics = data.get("metrics")
    if isinstance(sub_metrics, dict):
        for k, v in sub_metrics.items():
            if _is_num(v):
                out[k] = float(v)
    opts = data.get("options")
    if isinstance(opts, dict):
        for opt_k, opt_v in opts.items():
            if _is_num(opt_v):
                out[f"option.{opt_k}"] = float(opt_v)
            elif isinstance(opt_v, dict):
                for m_k, m_v in opt_v.items():
                    if _is_num(m_v):
                        out[f"option.{opt_k}.{m_k}"] = float(m_v)
    return out


def _lookup_field(data: dict[str, Any], dotted: str) -> Any:
    cur: Any = data
    for part in dotted.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, dict) and isinstance(cur.get("metrics"), dict) and part in cur["metrics"]:
            cur = cur["metrics"][part]
        else:
            return None
    return cur


def _check_conservation_on_output(
    data: dict[str, Any],
    laws: Sequence[dict[str, Any]],
    invariants_checked: Sequence[str],
    label: str,
    seen: set[str],
    errors: list[str],
) -> None:
    def add_violation(msg: str) -> None:
        if msg not in seen:
            seen.add(msg)
            errors.append(f"[CONSERVATION_LAW_VIOLATION] {msg}")

    inv_map = data.get("invariants")
    if isinstance(inv_map, dict):
        for k, v in inv_map.items():
            if v is not True:
                add_violation(f"{label}: invariant {k!r} evaluated to {v!r}.")

    inv_viols = data.get("invariant_violations")
    if isinstance(inv_viols, list):
        for item in inv_viols:
            add_violation(f"{label}: {item}")

    util_val = _lookup_field(data, "utilization")
    if _is_num(util_val) and (
        data.get("steady_state") is True
        or "utilization_lt_1" in invariants_checked
        or "steady_state_latency_ms" in data
    ):
        uf = float(util_val)
        if uf < 0.0 or uf >= 1.0:
            add_violation(f"{label}: steady-state utilization={uf:.6g} violates 0 <= rho < 1.")

    probs = data.get("probabilities")
    if isinstance(probs, (dict, list)):
        vals = list(probs.values()) if isinstance(probs, dict) else list(probs)
        if not vals or not all(_is_num(x) for x in vals):
            add_violation(f"{label}: probabilities contains non-numeric entries.")
        else:
            fvals = [float(x) for x in vals]
            if any(x < -1e-12 or x > 1.0 + 1e-12 for x in fvals):
                add_violation(f"{label}: probability outside [0, 1] in {fvals!r}.")
            total_p = sum(fvals)
            if abs(total_p - 1.0) > 1e-6:
                add_violation(f"{label}: probability sum={total_p:.9f} != 1.0.")

    for law in laws:
        if not isinstance(law, dict):
            continue
        name = str(law.get("name", "unnamed_law"))
        kind = str(law.get("kind", ""))
        tol = float(law.get("tol", 1e-6)) if _is_num(law.get("tol", 1e-6)) else 1e-6
        if kind == "sum_equals":
            fields = law.get("fields", [])
            target = law.get("target", 1.0)
            vals = [_lookup_field(data, str(f)) for f in fields]
            if not fields or not _is_num(target) or not all(_is_num(v) for v in vals):
                add_violation(f"{label}: law {name!r} missing numeric fields {fields!r}.")
            else:
                s = sum(float(v) for v in vals)
                if abs(s - float(target)) > tol:
                    add_violation(f"{label}: law {name!r} sum={s:.9g} != target={float(target):.9g}.")
        elif kind == "littles_law":
            lv = _lookup_field(data, str(law.get("L", "L")))
            lam = _lookup_field(data, str(law.get("lambda", "arrival_rate")))
            wv = _lookup_field(data, str(law.get("W", "W")))
            if not (_is_num(lv) and _is_num(lam) and _is_num(wv)):
                add_violation(f"{label}: Little's Law {name!r} missing numeric L/lambda/W.")
            elif abs(float(lv) - float(lam) * float(wv)) > tol:
                add_violation(
                    f"{label}: Little's Law {name!r} violated: L={float(lv):.6g} != lambda*W={float(lam)*float(wv):.6g}."
                )
        elif kind in {"lt", "le", "gt", "ge", "eq"}:
            fv = _lookup_field(data, str(law.get("field", "")))
            bv = law.get("bound")
            if not (_is_num(fv) and _is_num(bv)):
                add_violation(f"{label}: bound law {name!r} missing numeric field/bound.")
            else:
                x, b = float(fv), float(bv)
                ok = (
                    (x < b) if kind == "lt"
                    else (x <= b + tol) if kind == "le"
                    else (x > b) if kind == "gt"
                    else (x >= b - tol) if kind == "ge"
                    else (abs(x - b) <= tol)
                )
                if not ok:
                    add_violation(f"{label}: bound law {name!r} failed ({x:.6g} {kind} {b:.6g}).")


def _crossover_disclosed(deliverable_text: str, param_name: str, threshold: float) -> bool:
    low_txt = deliverable_text.lower()
    human_name = param_name.replace("_", " ").lower()
    if param_name.lower() not in low_txt and human_name not in low_txt:
        return False
    tol = max(abs(threshold) * 0.05, 1e-2)
    for m in NUMBER_TOKEN_RE.finditer(deliverable_text):
        raw = m.group(0).replace(",", "")
        try:
            val = float(raw)
        except ValueError:
            continue
        if math.isfinite(val) and abs(val - threshold) <= tol:
            return True
    return False


def _source_matches_prior_art(source: str, prior_art_refs: Sequence[Any]) -> bool:
    norm_src = source.replace("\\", "/").split("#")[0].strip().lower()
    if not norm_src:
        return False
    for ref in prior_art_refs:
        candidates: list[str] = []
        if isinstance(ref, str):
            candidates.append(ref)
        elif isinstance(ref, dict):
            for k in ("path", "url", "id", "title", "ref", "source"):
                if isinstance(ref.get(k), str):
                    candidates.append(ref[k])
        for cand in candidates:
            norm_c = cand.replace("\\", "/").split("#")[0].strip().lower()
            if norm_c and (norm_src in norm_c or norm_c in norm_src):
                return True
    return False


def audit_verify_notebook_claims(
    script_path: Path,
    expected_metrics_path: Path,
    *,
    deliverable_path: Path | None = None,
    manifest_path: Path | None = None,
    prior_art_manifest_path: Path | None = None,
    perturb_pct: float = 0.20,
    abs_tol: float = 1e-9,
    rel_tol: float = 0.0,
    high_elasticity_threshold: float = 1.5,
    require_crossover_disclosure: bool = True,
    timeout: float = 20.0,
) -> dict[str, Any]:
    errors: list[str] = []
    elasticities: dict[str, float] = {}
    regime_crossovers: list[dict[str, Any]] = []

    result: dict[str, Any] = {
        "command": "verify-notebook-claims",
        "script_path": str(script_path),
        "expected_metrics_path": str(expected_metrics_path),
        "deliverable_path": str(deliverable_path) if deliverable_path else None,
        "perturb_pct": perturb_pct,
        "abs_tol": abs_tol,
        "provenance_verified": False,
        "baseline_winner": None,
        "elasticities": elasticities,
        "regime_crossovers": regime_crossovers,
        "passed": False,
        "errors": errors,
    }

    if not _is_num(perturb_pct) or float(perturb_pct) <= 0.0 or float(perturb_pct) >= 1.0:
        errors.append(f"[INVALID_ARG] --perturb-pct must be in (0.0, 1.0), got {perturb_pct!r}.")
        return result
    if not _is_num(abs_tol) or float(abs_tol) < 0.0:
        errors.append(f"[INVALID_ARG] --abs-tol must be >= 0.0, got {abs_tol!r}.")
        return result
    if not _is_num(rel_tol) or float(rel_tol) < 0.0:
        errors.append(f"[INVALID_ARG] --rel-tol must be >= 0.0, got {rel_tol!r}.")
        return result
    if not _is_num(high_elasticity_threshold) or float(high_elasticity_threshold) <= 0.0:
        errors.append(f"[INVALID_ARG] --high-elasticity-threshold must be > 0, got {high_elasticity_threshold!r}.")
        return result
    if not _is_num(timeout) or float(timeout) <= 0.0:
        errors.append(f"[INVALID_ARG] --timeout must be > 0, got {timeout!r}.")
        return result
    if not isinstance(require_crossover_disclosure, bool):
        errors.append("[INVALID_ARG] require_crossover_disclosure must be a bool.")
        return result

    if not script_path.is_file():
        errors.append(f"[FILE_NOT_FOUND] Model script not found: {script_path}")
        return result
    if not expected_metrics_path.is_file():
        errors.append(f"[FILE_NOT_FOUND] Expected metrics file not found: {expected_metrics_path}")
        return result

    try:
        script_source = script_path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        errors.append(f"[IO_ERROR] Failed reading script {script_path}: {exc}")
        return result

    try:
        tree = ast.parse(script_source, filename=script_path.name)
    except SyntaxError as exc:
        errors.append(f"[SYNTAX_ERROR] {script_path.name}:{exc.lineno}: {exc.msg}")
        return result

    try:
        expected_data = json.loads(expected_metrics_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        errors.append(f"[INVALID_JSON] Failed reading expected metrics {expected_metrics_path}: {exc}")
        return result

    resolved_expected_posix = expected_metrics_path.resolve().as_posix()
    resolved_expected_native = str(expected_metrics_path.resolve())
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if resolved_expected_posix in node.value.replace("\\", "/") or resolved_expected_native in node.value:
                errors.append(
                    "[HARDCODED_METRIC_PROVENANCE_FAIL] Script references external expected-metrics path directly."
                )
                return result

    manifest_data: dict[str, Any] = {}
    if manifest_path is not None:
        if not manifest_path.is_file():
            errors.append(f"[FILE_NOT_FOUND] Manifest file not found: {manifest_path}")
            return result
        try:
            loaded_m = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"[INVALID_JSON] Invalid manifest JSON {manifest_path}: {exc}")
            return result
        if isinstance(loaded_m, dict):
            manifest_data = loaded_m

    context_mode = "zero_shot_grounded"
    prior_art_refs: list[Any] = []
    has_prior_art_manifest = False
    if prior_art_manifest_path is not None:
        if not prior_art_manifest_path.is_file():
            errors.append(f"[FILE_NOT_FOUND] Prior-art manifest not found: {prior_art_manifest_path}")
            return result
        try:
            goal_obj = json.loads(prior_art_manifest_path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"[INVALID_JSON] Invalid prior-art manifest {prior_art_manifest_path}: {exc}")
            return result
        if isinstance(goal_obj, dict):
            has_prior_art_manifest = True
            if isinstance(goal_obj.get("context_mode"), str):
                context_mode = goal_obj["context_mode"]
            if isinstance(goal_obj.get("prior_art_refs"), list):
                prior_art_refs = goal_obj["prior_art_refs"]

    with tempfile.TemporaryDirectory(prefix="cook_nb_prov_") as tmp_str:
        tmp_root = Path(tmp_str)
        base_dir = tmp_root / "clean_baseline"
        base_dir.mkdir(parents=True, exist_ok=True)
        clean_script = base_dir / script_path.name
        clean_script.write_text(script_source, encoding="utf-8")

        env = os.environ.copy()
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONNOUSERSITE"] = "1"
        env["PYTHONHASHSEED"] = "0"
        env.pop("COOK_PARAM_OVERRIDES", None)

        try:
            proc = subprocess.run(
                [sys.executable, "-I", "-B", clean_script.name],
                cwd=str(base_dir),
                env=env,
                capture_output=True,
                text=True,
                timeout=float(timeout),
                shell=False,
                check=False,
            )
        except subprocess.TimeoutExpired:
            errors.append(f"[HARDCODED_METRIC_PROVENANCE_FAIL] Script timed out after {timeout}s in clean room.")
            return result
        except OSError as exc:
            errors.append(f"[HARDCODED_METRIC_PROVENANCE_FAIL] Failed launching clean-room Python: {exc}")
            return result

        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip()[:240]
            errors.append(
                f"[HARDCODED_METRIC_PROVENANCE_FAIL] Clean-room script exited {proc.returncode}: {detail}"
            )
            return result

        emitted_manifest_path = base_dir / "provenance_manifest.json"
        if not manifest_data and emitted_manifest_path.is_file():
            try:
                em = json.loads(emitted_manifest_path.read_text(encoding="utf-8-sig"))
                if isinstance(em, dict):
                    manifest_data = em
            except (OSError, json.JSONDecodeError) as exc:
                errors.append(f"[INVALID_JSON] Clean-room provenance_manifest.json invalid: {exc}")
                return result

        regen_data: Any = None
        for cand in (base_dir / expected_metrics_path.name, base_dir / "metrics.json"):
            if cand.is_file():
                try:
                    regen_data = json.loads(cand.read_text(encoding="utf-8-sig"))
                except (OSError, json.JSONDecodeError) as exc:
                    errors.append(f"[HARDCODED_METRIC_PROVENANCE_FAIL] Invalid JSON output {cand.name}: {exc}")
                    return result
                break
        if regen_data is None:
            json_files = [
                p for p in sorted(base_dir.glob("*.json")) if p.name != "provenance_manifest.json"
            ]
            if len(json_files) == 1:
                try:
                    regen_data = json.loads(json_files[0].read_text(encoding="utf-8-sig"))
                except (OSError, json.JSONDecodeError) as exc:
                    errors.append(f"[HARDCODED_METRIC_PROVENANCE_FAIL] Invalid JSON output: {exc}")
                    return result
        if regen_data is None and proc.stdout.strip().startswith(("{'"[:1], "[")):
            try:
                regen_data = json.loads(proc.stdout.strip())
            except json.JSONDecodeError:
                regen_data = None

        if regen_data is None:
            errors.append(
                "[HARDCODED_METRIC_PROVENANCE_FAIL] Clean-room execution produced no metrics JSON file or stdout JSON."
            )
            return result

        diffs: list[str] = []
        _compare_json_values(expected_data, regen_data, "$", float(abs_tol), float(rel_tol), diffs)
        if diffs:
            preview = "; ".join(diffs[:5])
            errors.append(
                f"[HARDCODED_METRIC_PROVENANCE_FAIL] Regenerated metrics diverged from {expected_metrics_path.name}: {preview}"
            )
        else:
            result["provenance_verified"] = True

        if not isinstance(regen_data, dict):
            result["passed"] = len(errors) == 0
            return result

        sweep_dir = tmp_root / "sweep"
        sweep_dir.mkdir(parents=True, exist_ok=True)
        sweep_script = sweep_dir / script_path.name
        sweep_script.write_text(script_source, encoding="utf-8")
        worker_py = sweep_dir / "_sweep_worker.py"
        worker_py.write_text(_SWEEP_WORKER_CODE, encoding="utf-8")

        merged_params = manifest_data.get("parameters") or regen_data.get("parameters") or {}
        cfg_path = sweep_dir / "_sweep_cfg.json"
        cfg_path.write_text(
            json.dumps(
                {
                    "script_path": str(sweep_script),
                    "expected_name": expected_metrics_path.name,
                    "perturb_pct": float(perturb_pct),
                    "timeout": float(timeout),
                    "parameters": merged_params if isinstance(merged_params, dict) else {},
                    "baseline_metrics": regen_data,
                }
            ),
            encoding="utf-8",
        )

        try:
            s_proc = subprocess.run(
                [sys.executable, "-I", "-B", str(worker_py), str(cfg_path)],
                cwd=str(sweep_dir),
                env=env,
                capture_output=True,
                text=True,
                timeout=max(float(timeout) * 3.0, 30.0),
                shell=False,
                check=False,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            errors.append(f"[SENSITIVITY_SWEEP_FAILED] Clean-room sensitivity sweep failed: {exc}")
            return result

        if s_proc.returncode != 0:
            detail = (s_proc.stderr or s_proc.stdout).strip()[:240]
            errors.append(f"[SENSITIVITY_SWEEP_FAILED] Sweep worker exited {s_proc.returncode}: {detail}")
            return result

        try:
            sweep_res = json.loads(s_proc.stdout.strip())
        except json.JSONDecodeError as exc:
            errors.append(f"[SENSITIVITY_SWEEP_FAILED] Invalid sweep JSON output: {exc}")
            return result

    if "param_error" in sweep_res:
        errors.append(f"[INVALID_PARAMETER_SPEC] {sweep_res['param_error']}")
        return result

    result["baseline_winner"] = sweep_res.get("baseline_winner")
    laws: list[dict[str, Any]] = []
    for src_d in (regen_data, manifest_data):
        cl = src_d.get("conservation_laws")
        if isinstance(cl, list):
            laws.extend(x for x in cl if isinstance(x, dict))
    extra_laws = sweep_res.get("extra_laws")
    if isinstance(extra_laws, list):
        laws.extend(x for x in extra_laws if isinstance(x, dict))

    invariants_checked: list[str] = []
    for src_d in (regen_data, manifest_data):
        ic = src_d.get("invariants_checked")
        if isinstance(ic, list):
            invariants_checked.extend(str(x) for x in ic)

    seen_viols: set[str] = set()
    for fv in sweep_res.get("fn_violations", []):
        msg = str(fv)
        if msg not in seen_viols:
            seen_viols.add(msg)
            errors.append(f"[CONSERVATION_LAW_VIOLATION] {msg}")

    _check_conservation_on_output(regen_data, laws, invariants_checked, "baseline", seen_viols, errors)

    norm_params: dict[str, dict[str, Any]] = sweep_res.get("parameters", {})
    for pt in sweep_res.get("points", []):
        p_name = pt["parameter"]
        b0 = float(pt["baseline"])
        lo_v = float(pt["lo_val"])
        hi_v = float(pt["hi_val"])
        base_m = _extract_scalar_metrics(pt["base_out"])
        lo_out = pt.get("lo_out")
        hi_out = pt.get("hi_out")
        if isinstance(lo_out, dict) and isinstance(hi_out, dict) and abs(hi_v - lo_v) > 1e-15:
            lo_m = _extract_scalar_metrics(lo_out)
            hi_m = _extract_scalar_metrics(hi_out)
            for m_key, y0 in base_m.items():
                if m_key in lo_m and m_key in hi_m and abs(y0) > 1e-15:
                    el = ((hi_m[m_key] - lo_m[m_key]) / (hi_v - lo_v)) * (b0 / y0)
                    elasticities[f"{m_key}__{p_name}"] = round(el, 6)
        for s_val, s_out in pt.get("sweep_outputs", []):
            if isinstance(s_out, dict):
                _check_conservation_on_output(
                    s_out, laws, invariants_checked, f"{p_name}={float(s_val):.6g}", seen_viols, errors
                )

    deliverable_text: str | None = None
    if deliverable_path is not None:
        if not deliverable_path.is_file():
            errors.append(f"[FILE_NOT_FOUND] Deliverable file not found: {deliverable_path}")
            return result
        try:
            deliverable_text = deliverable_path.read_text(encoding="utf-8-sig")
        except OSError as exc:
            errors.append(f"[IO_ERROR] Failed reading deliverable {deliverable_path}: {exc}")
            return result

    for cross in sweep_res.get("crossovers", []):
        regime_crossovers.append(cross)
        if require_crossover_disclosure:
            p_name = str(cross["parameter"])
            thresh = float(cross["threshold"])
            if deliverable_text is None or not _crossover_disclosed(deliverable_text, p_name, thresh):
                errors.append(
                    f"[UNDECLARED_REGIME_FLIP] Top option {cross['baseline_winner']!r} flips to "
                    f"{cross['flipped_winner']!r} on parameter {p_name!r} near threshold {thresh:.6g} "
                    "without disclosure in deliverable."
                )

    for p_name, p_info in norm_params.items():
        param_els = [abs(v) for k, v in elasticities.items() if k.endswith(f"__{p_name}")]
        max_el = max(param_els, default=0.0)
        if max_el + 1e-12 >= float(high_elasticity_threshold) and context_mode == "zero_shot_grounded":
            raw_src = p_info.get("source")
            src_s = raw_src.strip() if isinstance(raw_src, str) else ""
            src_low = src_s.lower()
            ungrounded = src_low in UNGROUNDED_SOURCES
            if not ungrounded and has_prior_art_manifest and src_low not in DIRECT_GROUNDED_SOURCES:
                if not prior_art_refs or not _source_matches_prior_art(src_s, prior_art_refs):
                    ungrounded = True
            if ungrounded:
                errors.append(
                    f"[UNGROUNDED_HIGH_ELASTICITY_PARAM] Parameter {p_name!r} has max |elasticity|={max_el:.4f} "
                    f">= {float(high_elasticity_threshold):.2f} with ungrounded source={raw_src!r}."
                )

    script_sha = hashlib.sha256(script_source.encode("utf-8")).hexdigest()
    metrics_sha = hashlib.sha256(expected_metrics_path.read_bytes()).hexdigest()
    result["script_sha256"] = script_sha
    result["expected_metrics_sha256"] = metrics_sha
    result["passed"] = len(errors) == 0
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="verify_notebook_claims.py",
        description="Verify clean-room metric provenance, OAT elasticities, rank-flip disclosures, and conservation laws.",
    )
    parser.add_argument("--script", type=Path, required=True, help="Standalone Python model script.")
    parser.add_argument("--expected-metrics", type=Path, required=True, help="Expected metrics JSON path.")
    parser.add_argument("--deliverable", type=Path, default=None, help="Markdown deliverable disclosing crossovers.")
    parser.add_argument("--manifest", type=Path, default=None, help="Optional provenance manifest JSON path.")
    parser.add_argument("--prior-art-manifest", type=Path, default=None, help="Optional goal.json with prior_art_refs.")
    parser.add_argument("--perturb-pct", type=float, default=0.20, help="OAT fractional perturbation (default: 0.20).")
    parser.add_argument("--abs-tol", type=float, default=1e-9, help="Absolute tolerance for provenance check.")
    parser.add_argument("--rel-tol", type=float, default=0.0, help="Relative tolerance for provenance check.")
    parser.add_argument(
        "--high-elasticity-threshold",
        type=float,
        default=1.5,
        help="Elasticity magnitude threshold requiring grounded source (default: 1.5).",
    )
    parser.add_argument(
        "--require-crossover-disclosure",
        dest="require_crossover_disclosure",
        action="store_true",
        default=True,
        help="Require regime crossovers to be disclosed in --deliverable (default: True).",
    )
    parser.add_argument(
        "--no-require-crossover-disclosure",
        dest="require_crossover_disclosure",
        action="store_false",
        help="Allow undeclared regime crossovers without failing.",
    )
    parser.add_argument("--timeout", type=float, default=20.0, help="Timeout in seconds per clean-room run.")
    parser.add_argument("--json", action="store_true", help="Emit JSON report.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    report = audit_verify_notebook_claims(
        args.script,
        args.expected_metrics,
        deliverable_path=args.deliverable,
        manifest_path=args.manifest,
        prior_art_manifest_path=args.prior_art_manifest,
        perturb_pct=args.perturb_pct,
        abs_tol=args.abs_tol,
        rel_tol=args.rel_tol,
        high_elasticity_threshold=args.high_elasticity_threshold,
        require_crossover_disclosure=args.require_crossover_disclosure,
        timeout=args.timeout,
    )
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        status = "PASS" if report["passed"] else "FAIL"
        print(
            f"[{status}] {report['command']} provenance={report['provenance_verified']} "
            f"crossovers={len(report['regime_crossovers'])}"
        )
        for err in report["errors"]:
            print(f"  - {err}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
