#!/usr/bin/env python3
"""Thermo-nuclear L5 audit validators and git-diff static checks."""

from __future__ import annotations

import argparse, ast, json, re, subprocess, sys
from pathlib import Path
from typing import Any

THERMO_L5_PILLARS: tuple[str, ...] = ("security_correctness", "code_quality", "falsification")
DEFAULT_FILE_LINE_THRESHOLD: int = 1000
DEFAULT_MIN_CLEAN_PASSES: int = 2
DEFAULT_BRANCH_GROWTH_THRESHOLD: int = 8

UNFINISHED_RESEARCH_RE = re.compile(
    r"\b(?:if\s+(?:handled|checked|validated|enforced|guarded|sanitized)\s+"
    r"(?:(?:in|by|at)\s+)?(?:the\s+)?(?:backend|server|elsewhere|upstream|downstream|caller|api)"
    r"|assuming\s+(?:the\s+)?(?:caller|backend|server|upstream|downstream|client|api)"
    r"|probably\s+(?:handled|checked|safe|fine)\s+(?:elsewhere|in\s+(?:the\s+)?backend)"
    r"|presumably\s+(?:handled|checked|validated))\b",
    re.IGNORECASE,
)

_BRANCH_NODE_TYPES = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.ExceptHandler, ast.BoolOp, ast.IfExp)
_SECRET_RE = re.compile(r"\b(?:AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{20,})\b")
_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")
_PILLAR_KEYS: tuple[str, ...] = ("audit_pillars", "pillars", "pillars_covered", "pillars_checked", "pillar")
_PILLAR_ALIASES: dict[str, str] = {"code_quality_code_judo": "code_quality", "empirical_falsification": "falsification", "security_and_correctness": "security_correctness"}
_FORBIDDEN_MODELS: frozenset[str] = frozenset({"gemini-auto", "gemini-4-argon"})
_VALID_SKEPTIC_MODELS: frozenset[str] = frozenset({"gemini-4-carbon", "gemini-4-neon", "gemini-4-hydrogen"})
_FORBIDDEN_THOUGHTS: frozenset[str] = frozenset({"low", "medium"})
_VALID_SKEPTIC_THOUGHTS: frozenset[str] = frozenset({"high", "xhigh"})


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _norm_pillar(value: Any) -> str:
    norm = re.sub(r"[\s/\-]+", "_", str(value).strip().lower()).strip("_")
    return _PILLAR_ALIASES.get(norm, norm)


def _collect_pillars(source: Any, target: set[str]) -> None:
    if isinstance(source, dict):
        for k, v in source.items():
            if v is True or (isinstance(v, dict) and v.get("passed") is True):
                target.add(_norm_pillar(k))
    elif isinstance(source, (list, tuple, set)):
        target.update(_norm_pillar(i) for i in source if isinstance(i, str) and i.strip())
    elif isinstance(source, str) and source.strip():
        target.add(_norm_pillar(source))


def _containers(audit: dict[str, Any], skeptic: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    return [("audit", audit)] + ([("skeptic", skeptic)] if audit is not skeptic else [])


def _pass_status_ok(entry: dict[str, Any]) -> bool:
    flags = ([entry["passed"] is True] if "passed" in entry else []) + ([entry["clean"] is True] if "clean" in entry else [])
    if "status" in entry:
        flags.append(str(entry["status"]).strip().lower() in ("pass", "passed", "clean"))
    return bool(flags) and all(flags)


def _is_clean_pass(entry: Any) -> bool:
    if not isinstance(entry, dict) or not _pass_status_ok(entry):
        return False
    if any(not (_is_strict_int(entry[k]) and entry[k] == 0) for k in ("unresolved_defects", "findings_count") if k in entry):
        return False
    if "findings" in entry and entry["findings"] != []:
        return False
    cmds = entry.get("executed_commands")
    return isinstance(cmds, list) and bool(cmds) and all(isinstance(c, str) and c.strip() for c in cmds)


def _pass_list_type_errors(lbl: str, c: dict[str, Any]) -> list[str]:
    errs: list[str] = []
    if "passes" in c and not isinstance(c["passes"], list):
        errs.append(f"[INVALID_THERMO_PASSES] {lbl}.passes must be a list, got {type(c['passes']).__name__}.")
    if "clean_passes" in c:
        cp = c["clean_passes"]
        if not isinstance(cp, list) and not (_is_strict_int(cp) and cp >= 0):
            errs.append(f"[INVALID_THERMO_PASSES] {lbl}.clean_passes must be a list or non-negative integer, got {cp!r}.")
    for key in ("passes", "clean_passes"):
        if isinstance(c.get(key), list) and any(not isinstance(e, dict) for e in c[key]):
            errs.append(f"[INVALID_THERMO_PASSES] {lbl}.{key} entries must all be objects.")
    return errs


def _resolve_passes(audit: dict[str, Any], skeptic: dict[str, Any]) -> tuple[Any, list[Any], list[str]]:
    pairs = _containers(audit, skeptic)
    errs = [e for lbl, c in pairs for e in _pass_list_type_errors(lbl, c)]
    for _, c in pairs:
        for key in ("passes", "clean_passes"):
            if isinstance(c.get(key), list):
                return c[key], c[key], errs
    return None, [], errs


def _entry_pillars(entry: dict[str, Any], fallback: set[str]) -> set[str]:
    if not any(k in entry for k in _PILLAR_KEYS):
        return set(fallback)
    found: set[str] = set()
    for key in _PILLAR_KEYS:
        if key in entry:
            _collect_pillars(entry[key], found)
    return found


def _extract_covered_pillars(audit: dict[str, Any], skeptic: dict[str, Any], raw_passes: Any, clean_tail: list[dict[str, Any]]) -> list[str]:
    base: set[str] = set()
    for _, c in _containers(audit, skeptic):
        for key in _PILLAR_KEYS:
            if key in c:
                _collect_pillars(c[key], base)
    if isinstance(raw_passes, list) and clean_tail:
        common = set.intersection(*(_entry_pillars(e, base) for e in clean_tail))
        return [p for p in THERMO_L5_PILLARS if p in common]
    return [p for p in THERMO_L5_PILLARS if p in base]


def _container_failure_errors(lbl: str, c: dict[str, Any]) -> list[str]:
    errs: list[str] = []
    for bk in ("passed", "clean"):
        if bk in c and c[bk] is not True:
            errs.append(f"[THERMO_CONTAINER_FAILED] {lbl}.{bk}={c[bk]!r} must be true.")
    if "status" in c and str(c["status"]).strip().lower() not in ("pass", "passed", "clean"):
        errs.append(f"[THERMO_CONTAINER_FAILED] {lbl}.status={c['status']!r} is not clean.")
    for key in ("unresolved_defects", "findings_count"):
        if key in c and not (_is_strict_int(c[key]) and c[key] == 0):
            errs.append(f"[THERMO_UNRESOLVED_DEFECTS] {lbl}.{key}={c[key]!r} must be 0.")
    if "findings" in c and c["findings"] != []:
        errs.append(f"[THERMO_UNRESOLVED_DEFECTS] {lbl}.findings must be an empty list (got {c['findings']!r}).")
    return errs


def _container_failed(container: dict[str, Any]) -> bool:
    return bool(_container_failure_errors("container", container))


def validate_skeptic_container_status(label: str, skeptic: dict[str, Any]) -> list[str]:
    """Return container-level failure errors for a skeptic_pass object."""
    return _container_failure_errors(label, skeptic) if isinstance(skeptic, dict) else []


def _compute_clean_streak(raw_passes: Any, passes: list[Any], audit: dict[str, Any], skeptic: dict[str, Any]) -> tuple[int, list[dict[str, Any]]]:
    if isinstance(raw_passes, list):
        streak, tail = 0, []
        for entry in passes:
            if _is_clean_pass(entry):
                streak, tail = streak + 1, [*tail, entry]
            else:
                streak, tail = 0, []
        return streak, tail
    if _container_failed(audit):
        return 0, []
    for _, c in _containers(audit, skeptic):
        val = c.get("clean_passes")
        if _is_strict_int(val):
            return (0, []) if _container_failed(c) else (max(0, val), [])
    return 0, []


def _check_container_and_streak_errors(streak: int, min_clean: int, audit: dict[str, Any], skeptic: dict[str, Any], *, has_pass_list: bool = False) -> list[str]:
    errs: list[str] = []
    for lbl, c in _containers(audit, skeptic):
        errs.extend(_container_failure_errors(lbl, c))
        explicit = c.get("consecutive_clean_passes")
        if explicit is not None and (not _is_strict_int(explicit) or explicit != streak):
            errs.append(f"[THERMO_CLEAN_PASS_MISMATCH] Explicit {lbl}.consecutive_clean_passes={explicit!r} != computed tail streak={streak}.")
        if has_pass_list and _is_strict_int(c.get("clean_passes")) and c["clean_passes"] != streak:
            errs.append(f"[THERMO_CLEAN_PASS_MISMATCH] Explicit {lbl}.clean_passes={c['clean_passes']!r} != computed tail streak={streak}.")
    if streak < min_clean:
        errs.append(f"[INSUFFICIENT_CONSECUTIVE_CLEAN_PASSES] Found {streak} consecutive clean passes; minimum required is {min_clean}.")
    return errs


def _all_str_values(obj: Any, keys: tuple[str, ...]) -> list[tuple[str, str]]:
    if not isinstance(obj, dict):
        return []
    return [(k, obj[k].strip().lower() if isinstance(obj[k], str) and obj[k].strip() else "") for k in keys if k in obj]


def _extract_str_field(obj: Any, keys: tuple[str, ...], fb: str) -> str:
    vals = _all_str_values(obj, keys)
    return vals[0][1] if vals else fb


def _model_and_thought(obj: Any, fb_m: str = "", fb_t: str = "") -> tuple[str, str]:
    return _extract_str_field(obj, ("model", "audit_model"), fb_m), _extract_str_field(obj, ("thought_level", "reasoning_effort"), fb_t)


def _forbidden_model_errors(
    loc: str, model: str, thought: str, *, require_model: bool = False, require_thought: bool = False,
    allowed_models: frozenset[str] | set[str] | None = None,
) -> list[str]:
    valid_models = _VALID_SKEPTIC_MODELS if allowed_models is None else allowed_models
    errs: list[str] = []
    if "flash" in model:
        errs.append(f"[FORBIDDEN_FLASH_MODEL] {loc}: model={model!r} is forbidden for skeptic audit.")
    elif (model or require_model) and (model in _FORBIDDEN_MODELS or model not in valid_models):
        errs.append(f"[FORBIDDEN_SKEPTIC_MODEL] {loc}: model={model!r} is forbidden for skeptic audit.")
    if (thought or require_thought) and (thought in _FORBIDDEN_THOUGHTS or thought not in _VALID_SKEPTIC_THOUGHTS or ("carbon" in model and thought == "xhigh")):
        errs.append(f"[FORBIDDEN_SKEPTIC_THOUGHT_LEVEL] {loc}: thought_level={thought!r} is invalid for skeptic audit.")
    return errs


def _explicit_model_thought_errors(
    loc: str, obj: Any, eff_model: str, eff_thought: str = "", *, allowed_models: frozenset[str] | set[str] | None = None
) -> list[str]:
    m_pairs = _all_str_values(obj, ("model", "audit_model"))
    t_pairs = _all_str_values(obj, ("thought_level", "reasoning_effort"))
    models = [v for _, v in m_pairs if v] or ([eff_model] if eff_model else [])
    thoughts = [v for _, v in t_pairs if v] or ([eff_thought] if eff_thought else [])
    errs: list[str] = []
    for k, val in m_pairs:
        errs.extend(_forbidden_model_errors(f"{loc}.{k}", val, "", require_model=True, allowed_models=allowed_models))
    for k, val in t_pairs:
        errs.extend(_forbidden_model_errors(f"{loc}.{k}", eff_model, val, require_thought=True, allowed_models=allowed_models))
    if len(set(v for _, v in m_pairs if v)) > 1:
        errs.append(f"[FORBIDDEN_SKEPTIC_MODEL] {loc}: conflicting model/audit_model values.")
    if len(set(v for _, v in t_pairs if v)) > 1:
        errs.append(f"[FORBIDDEN_SKEPTIC_THOUGHT_LEVEL] {loc}: conflicting thought_level/reasoning_effort values.")
    if any("carbon" in m for m in models) and "xhigh" in thoughts:
        errs.append(f"[FORBIDDEN_SKEPTIC_THOUGHT_LEVEL] {loc}: thought_level='xhigh' is invalid with carbon model.")
    return errs


def validate_skeptic_model_aliases(
    label: str, skeptic: dict[str, Any], *, allowed_models: frozenset[str] | set[str] | None = None
) -> list[str]:
    """Validate audit_model/reasoning_effort aliases and cross-alias conflicts on a skeptic_pass dict."""
    if not isinstance(skeptic, dict) or not ("audit_model" in skeptic or "reasoning_effort" in skeptic):
        return []
    s_m, s_t = _model_and_thought(skeptic)
    return _explicit_model_thought_errors(label, skeptic, s_m, s_t, allowed_models=allowed_models)


def _is_carbon_entry(p: Any, d_model: str, d_thought: str) -> bool:
    if _model_and_thought(p, d_model, d_thought) != ("gemini-4-carbon", "high"):
        return False
    m_vals = [v for _, v in _all_str_values(p, ("model", "audit_model"))]
    t_vals = [v for _, v in _all_str_values(p, ("thought_level", "reasoning_effort"))]
    return all(v == "gemini-4-carbon" for v in m_vals) and all(v == "high" for v in t_vals)


def _containers_carbon_ok(audit: dict[str, Any], skeptic: dict[str, Any]) -> bool:
    for _, c in _containers(audit, skeptic):
        if any(v != "gemini-4-carbon" for _, v in _all_str_values(c, ("model", "audit_model"))):
            return False
        if any(v != "high" for _, v in _all_str_values(c, ("thought_level", "reasoning_effort"))):
            return False
    return True


def _check_models_and_carbon(
    audit: dict[str, Any], skeptic: dict[str, Any], passes: list[Any], tail: list[dict[str, Any]],
    *, require_carbon: bool, require_thermo_l5: bool, fast_mode: bool,
) -> tuple[list[str], bool]:
    s_m, s_t = _model_and_thought(skeptic)
    d_model, d_thought = _model_and_thought(audit, s_m, s_t)
    errs = _explicit_model_thought_errors("skeptic", skeptic, s_m, s_t) if audit is not skeptic else []
    errs.extend(_explicit_model_thought_errors("audit", audit, d_model, d_thought))
    errs.extend(_forbidden_model_errors("audit", d_model, d_thought, require_model=not passes, require_thought=not passes))
    for idx, p in enumerate(passes):
        p_m, p_t = _model_and_thought(p, d_model, d_thought)
        errs.extend(_explicit_model_thought_errors(f"passes[{idx}]", p, p_m, p_t))
        errs.extend(_forbidden_model_errors(f"passes[{idx}]", p_m, p_t, require_model=True, require_thought=True))
    carbon_ok = _containers_carbon_ok(audit, skeptic) and all(_is_carbon_entry(p, d_model, d_thought) for p in (tail or passes or [audit]))
    need_carbon = require_carbon or ((require_thermo_l5 or skeptic.get("thermo_mode") is True or audit.get("thermo_mode") is True) and not fast_mode)
    if need_carbon and not carbon_ok:
        errs.append("[THERMO_CARBON_AUDIT_REQUIRED] Thermo L5 audit requires model='gemini-4-carbon' with thought_level='high' on clean audit passes.")
    return list(dict.fromkeys(errs)), carbon_ok


def _extract_texts(value: Any, prefix: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    if isinstance(value, str):
        out.append((prefix, value))
    elif isinstance(value, list):
        for idx, item in enumerate(value):
            out.extend(_extract_texts(item, f"{prefix}[{idx}]"))
    elif isinstance(value, dict):
        for key in ("summary", "notes", "note", "message", "detail", "details", "text", "description"):
            if key in value:
                out.extend(_extract_texts(value[key], f"{prefix}.{key}"))
    return out


def _collect_hedging_errors(audit: dict[str, Any], skeptic: dict[str, Any], passes: list[Any]) -> list[str]:
    sources = [(*pair,) for pair in _containers(audit, skeptic)] + [(f"passes[{i}]", e) for i, e in enumerate(passes) if isinstance(e, dict)]
    fields = [pair for lbl, c in sources for k in ("findings", "notes", "summary") if k in c for pair in _extract_texts(c[k], f"{lbl}.{k}")]
    return [f"[THERMO_UNFINISHED_RESEARCH] Unverified assumption in {p}: {m.group(0)!r}." for p, t in fields if (m := UNFINISHED_RESEARCH_RE.search(t))]


def _has_thermo_indicator(skeptic: dict[str, Any] | None) -> bool:
    if not isinstance(skeptic, dict):
        return False
    has_mode = "thermo_mode" in skeptic and skeptic.get("thermo_mode") is not False
    return "thermo_audit" in skeptic or has_mode or any(k in skeptic for k in (*_PILLAR_KEYS, "passes", "clean_passes"))


def _extra_pass_list_errors(audit: dict[str, Any], skeptic: dict[str, Any], primary_passes: Any, *, need_carbon: bool = False) -> list[str]:
    errs: list[str] = []
    d_model, d_thought = _model_and_thought(audit, *_model_and_thought(skeptic))
    for lbl, c in _containers(audit, skeptic):
        for key in ("passes", "clean_passes"):
            lst = c.get(key)
            if not isinstance(lst, list) or lst is primary_passes:
                continue
            for idx, entry in enumerate(lst):
                if not _is_clean_pass(entry):
                    errs.append(f"[THERMO_CONTAINER_FAILED] {lbl}.{key}[{idx}] is not a clean pass.")
                p_m, p_t = _model_and_thought(entry, d_model, d_thought)
                errs.extend(_explicit_model_thought_errors(f"{lbl}.{key}[{idx}]", entry, p_m, p_t))
                errs.extend(_forbidden_model_errors(f"{lbl}.{key}[{idx}]", p_m, p_t, require_model=True, require_thought=True))
                if need_carbon and not _is_carbon_entry(entry, d_model, d_thought):
                    errs.append(f"[THERMO_CARBON_AUDIT_REQUIRED] {lbl}.{key}[{idx}] requires model='gemini-4-carbon' with thought_level='high'.")
            errs.extend(_collect_hedging_errors({}, {}, lst))
    return errs


def _thermo_shape_errors(sk: dict[str, Any], audit: dict[str, Any]) -> list[str]:
    errs: list[str] = []
    if "thermo_audit" in sk and not isinstance(sk["thermo_audit"], dict):
        errs.append(f"[INVALID_THERMO_AUDIT] thermo_audit must be a dict, got {type(sk['thermo_audit']).__name__}.")
    for lbl, c in _containers(audit, sk):
        if "thermo_mode" in c and not isinstance(c["thermo_mode"], bool):
            errs.append(f"[INVALID_THERMO_AUDIT] {lbl}.thermo_mode must be a boolean, got {c['thermo_mode']!r}.")
    return errs


def validate_thermo_l5_skeptic_pass(
    skeptic: dict[str, Any], *, require_thermo_l5: bool = False, require_carbon_audit: bool = False,
    min_clean_passes: int = DEFAULT_MIN_CLEAN_PASSES, fast_mode: bool = False,
) -> tuple[list[str], dict[str, Any]]:
    """Validate L5 thermo-nuclear skeptic audit metadata and pass streaks."""
    inactive = {"thermo_active": False, "consecutive_clean_passes": 0, "pillars_covered": [], "carbon_verified": False}
    if not _is_strict_int(min_clean_passes) or min_clean_passes < 0:
        return [f"[INVALID_ARG] min_clean_passes must be a non-negative integer, got {min_clean_passes!r}."], inactive
    sk = skeptic if isinstance(skeptic, dict) else {}
    if not (require_thermo_l5 or _has_thermo_indicator(sk)):
        return [], inactive
    audit = sk["thermo_audit"] if isinstance(sk.get("thermo_audit"), dict) else sk
    errors = _thermo_shape_errors(sk, audit)
    raw_passes, passes_list, pass_errs = _resolve_passes(audit, sk)
    errors.extend(pass_errs)
    streak, clean_tail = _compute_clean_streak(raw_passes, passes_list, audit, sk)
    pillars = _extract_covered_pillars(audit, sk, raw_passes, clean_tail)
    if missing := [p for p in THERMO_L5_PILLARS if p not in pillars]:
        errors.append(f"[MISSING_THERMO_PILLAR] Missing required L5 thermo pillars: {', '.join(missing)}.")
    errors.extend(_check_container_and_streak_errors(streak, min_clean_passes, audit, sk, has_pass_list=isinstance(raw_passes, list)))
    need_carbon = require_carbon_audit or ((require_thermo_l5 or sk.get("thermo_mode") is True or audit.get("thermo_mode") is True) and not fast_mode)
    m_errs, carbon_ok = _check_models_and_carbon(audit, sk, passes_list, clean_tail, require_carbon=need_carbon, require_thermo_l5=require_thermo_l5, fast_mode=fast_mode)
    errors.extend(m_errs)
    errors.extend(_collect_hedging_errors(audit, sk, passes_list))
    errors.extend(_extra_pass_list_errors(audit, sk, raw_passes, need_carbon=need_carbon))
    return list(dict.fromkeys(errors)), {"thermo_active": True, "consecutive_clean_passes": streak, "pillars_covered": pillars, "carbon_verified": carbon_ok}


def _select_skeptic(goal: dict[str, Any], deep_opt: dict[str, Any] | None) -> dict[str, Any] | None:
    cands = [c for src in (deep_opt, goal) if isinstance(src, dict) and isinstance(c := src.get("skeptic_pass"), dict)]
    return next((c for c in cands if _has_thermo_indicator(c)), cands[0] if cands else None)


def _cand_needs_carbon(cand: dict[str, Any] | None, *, require_thermo_l5: bool, fast_mode: bool) -> bool:
    if fast_mode:
        return False
    audit = cand.get("thermo_audit") if isinstance(cand, dict) else None
    return require_thermo_l5 or (isinstance(cand, dict) and cand.get("thermo_mode") is True) or (isinstance(audit, dict) and audit.get("thermo_mode") is True)


def _secondary_skeptic_errors(
    goal: dict[str, Any], deep_opt: dict[str, Any] | None, primary: dict[str, Any] | None,
    *, require_thermo_l5: bool, min_clean: int, fast_mode: bool,
) -> list[str]:
    errs: list[str] = []
    for lbl, src in (("deep_optimize.skeptic_pass", deep_opt), ("skeptic_pass", goal)):
        cand = src.get("skeptic_pass") if isinstance(src, dict) else None
        if not isinstance(cand, dict) or cand is primary:
            continue
        errs.extend(_container_failure_errors(lbl, cand))
        if require_thermo_l5 or _has_thermo_indicator(cand):
            sec_errs, _ = validate_thermo_l5_skeptic_pass(
                cand, require_thermo_l5=require_thermo_l5,
                require_carbon_audit=_cand_needs_carbon(cand, require_thermo_l5=require_thermo_l5, fast_mode=fast_mode),
                min_clean_passes=min_clean, fast_mode=fast_mode,
            )
            errs.extend(sec_errs)
    return errs


def evaluate_goal_thermo_l5(
    goal: dict[str, Any], deep_opt_dict: dict[str, Any] | None, *, require_thermo_l5: bool = False,
    fast_mode: bool = False, require_consecutive_clean_passes: int = 0, is_non_critical: bool = False,
) -> tuple[list[str], dict[str, Any] | None]:
    """Single-source-of-truth goal-level Thermo-L5 skeptic pass evaluator."""
    if is_non_critical:
        return [], None
    skeptic = _select_skeptic(goal, deep_opt_dict)
    if not require_thermo_l5 and not _has_thermo_indicator(skeptic):
        return [], None
    valid_req = _is_strict_int(require_consecutive_clean_passes) and require_consecutive_clean_passes >= 0
    min_clean = max(require_consecutive_clean_passes, DEFAULT_MIN_CLEAN_PASSES) if valid_req else require_consecutive_clean_passes
    need_carbon = _cand_needs_carbon(skeptic, require_thermo_l5=require_thermo_l5, fast_mode=fast_mode)
    errs, summary = validate_thermo_l5_skeptic_pass(
        skeptic or {}, require_thermo_l5=require_thermo_l5, require_carbon_audit=need_carbon, min_clean_passes=min_clean, fast_mode=fast_mode
    )
    errs.extend(_secondary_skeptic_errors(goal, deep_opt_dict, skeptic, require_thermo_l5=require_thermo_l5, min_clean=min_clean, fast_mode=fast_mode))
    return list(dict.fromkeys(errs)), summary


def _run_git(repo_dir: Path, args: list[str], *, as_bytes: bool = False) -> subprocess.CompletedProcess[Any]:
    cmd = ["git", "-c", "core.quotePath=false", *args]
    if as_bytes:
        return subprocess.run(cmd, cwd=str(repo_dir), capture_output=True, text=False, check=False)
    return subprocess.run(cmd, cwd=str(repo_dir), capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)


def _git_show_text(repo_dir: Path, ref: str | None, rel_path: str) -> str | None:
    if not ref:
        return None
    proc = _run_git(repo_dir, ["show", f"{ref}:{rel_path}"], as_bytes=True)
    if proc.returncode != 0 or b"\x00" in proc.stdout:
        return None
    return proc.stdout.decode("utf-8", errors="replace")


def _is_test_file(rel_path: str) -> bool:
    parts = [p.lower() for p in rel_path.replace("\\", "/").split("/")]
    name = parts[-1]
    in_dir = any(p in ("test", "tests", "__tests__") for p in parts[:-1])
    return in_dir or name.startswith("test_") or name.endswith(("_test.py", ".test.ts", ".test.js", ".spec.ts", ".spec.js")) or name == "conftest.py"


def _parse_name_status(stdout: str) -> list[tuple[str, str | None, str]]:
    entries: list[tuple[str, str | None, str]] = []
    for line in stdout.splitlines():
        parts = line.split("\t")
        if len(parts) < 2 or parts[0].startswith("D"):
            continue
        if parts[0].startswith(("R", "C")) and len(parts) >= 3:
            entries.append((parts[0][0], parts[1], parts[2]))
        else:
            entries.append((parts[0][0], parts[1] if parts[0] != "A" else None, parts[1]))
    return entries


def _validate_base_ref(git_root: Path, base_ref: str) -> str | None:
    if not isinstance(base_ref, str) or not base_ref.strip():
        return "[INVALID_BASE_REF] base_ref must be a non-empty string."
    cleaned = base_ref.strip()
    if cleaned.startswith("-") or ".." in cleaned or "\x00" in cleaned:
        return f"[INVALID_BASE_REF] Rejected unsafe base_ref: {base_ref!r}."
    if _run_git(git_root, ["rev-parse", "--verify", "--end-of-options", f"{cleaned}^{{commit}}"]).returncode != 0:
        return f"[INVALID_BASE_REF] Unknown or non-commit base_ref: {base_ref!r}."
    return None


def _append_untracked(git_root: Path, entries: list[tuple[str, str | None, str]]) -> None:
    tracked = {np for _, _, np in entries}
    proc = _run_git(git_root, ["ls-files", "--others", "--exclude-standard"])
    if proc.returncode == 0:
        entries.extend(("U", None, s) for rel in proc.stdout.splitlines() if (s := rel.strip()) and s not in tracked)


def _collect_changed_entries(git_root: Path, base_ref: str | None) -> tuple[list[tuple[str, str | None, str]], str | None, bool, bool, list[str]]:
    has_head = _run_git(git_root, ["rev-parse", "--verify", "HEAD"]).returncode == 0
    if base_ref is None and not has_head:
        staged = _run_git(git_root, ["diff", "--cached", "--name-status", "-M"])
        if staged.returncode != 0:
            return [], None, False, True, [f"[GIT_DIFF_FAILED] git diff --cached exited {staged.returncode}."]
        entries = [(st, None, np) for st, _, np in _parse_name_status(staged.stdout)]
        _append_untracked(git_root, entries)
        return entries, None, False, True, []
    effective_base = base_ref or "HEAD"
    diff_proc = _run_git(git_root, ["diff", "--name-status", "-M", "--end-of-options", effective_base])
    if diff_proc.returncode != 0:
        return [], effective_base, False, False, [f"[GIT_DIFF_FAILED] git diff exited {diff_proc.returncode}: {diff_proc.stderr.strip()[:200]}"]
    has_any_wt = bool(diff_proc.stdout.strip())
    entries = _parse_name_status(diff_proc.stdout)
    _append_untracked(git_root, entries)
    if not entries and not has_any_wt and base_ref is None and _run_git(git_root, ["rev-parse", "--verify", "HEAD~1"]).returncode == 0:
        c_proc = _run_git(git_root, ["diff", "--name-status", "-M", "--end-of-options", "HEAD~1", "HEAD"])
        if c_proc.returncode != 0:
            return [], "HEAD~1", True, False, [f"[GIT_DIFF_FAILED] git diff HEAD~1..HEAD exited {c_proc.returncode}."]
        return _parse_name_status(c_proc.stdout), "HEAD~1", True, False, []
    return entries, effective_base, False, False, []


def _parse_diff_plus_header(raw: str) -> str | None:
    t = raw[4:]
    if t.endswith("\t"):
        t = t[:-1]
    if t == "/dev/null":
        return None
    return (t[2:] if t.startswith("b/") else t).replace("\\", "/")


def _parse_repo_diff_added_lines(diff_text: str) -> dict[str, list[tuple[int, str]]]:
    by_file: dict[str, list[tuple[int, str]]] = {}
    cur_path, lineno, in_hunk = None, 0, False
    for raw in diff_text.splitlines():
        if raw.startswith("diff --git "):
            cur_path, lineno, in_hunk = None, 0, False
        elif not in_hunk and raw.startswith("+++ "):
            cur_path = _parse_diff_plus_header(raw)
            if cur_path is not None:
                by_file.setdefault(cur_path, [])
        elif cur_path is None:
            continue
        elif m := _HUNK_RE.match(raw):
            lineno, in_hunk = int(m.group(1)), True
        elif in_hunk:
            if raw.startswith("+"):
                by_file[cur_path].append((lineno, raw[1:]))
                lineno += 1
            elif not raw.startswith(("-", "\\")):
                lineno += 1
    return by_file


def _collect_repo_added_lines(git_root: Path, effective_base: str | None, commit_mode: bool, unborn_head: bool) -> tuple[dict[str, list[tuple[int, str]]], list[str]]:
    prefix = ["-M", "-U0", "--src-prefix=a/", "--dst-prefix=b/"]
    d_args = ["diff", "--cached", *prefix] if unborn_head else (["diff", *prefix, "--end-of-options", "HEAD~1", "HEAD"] if commit_mode else (["diff", *prefix, "--end-of-options", effective_base] if effective_base else []))
    if not d_args:
        return {}, []
    proc = _run_git(git_root, d_args)
    if proc.returncode != 0:
        return {}, [f"[GIT_DIFF_FAILED] git diff -U0 exited {proc.returncode}: {proc.stderr.strip()[:200]}"]
    return _parse_repo_diff_added_lines(proc.stdout), []


def _read_new_text(git_root: Path, norm_rel: str, commit_mode: bool) -> str | None:
    if commit_mode:
        return _git_show_text(git_root, "HEAD", norm_rel)
    file_path = git_root / norm_rel
    if not file_path.is_file():
        return None
    raw = file_path.read_bytes()
    return None if b"\x00" in raw else raw.decode("utf-8", errors="replace")


def _count_function_branches(tree: ast.AST) -> dict[str, int]:
    counts: dict[str, int] = {}
    def _count_body(nodes: list[ast.stmt]) -> int:
        total, stack = 0, list(nodes)
        while stack:
            node = stack.pop()
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            total += int(isinstance(node, _BRANCH_NODE_TYPES))
            stack.extend(ast.iter_child_nodes(node))
        return total
    def _visit(node: ast.AST, scope: list[str]) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef):
                _visit(child, [*scope, child.name])
            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                counts[".".join([*scope, child.name])] = _count_body(child.body)
                _visit(child, [*scope, child.name])
            else:
                _visit(child, scope)
    _visit(tree, [])
    return counts


def _check_python_ast(norm_rel: str, new_text: str, old_text: str | None, branch_growth_threshold: int, strict: bool) -> tuple[ast.AST | None, list[str], list[str], list[dict[str, Any]]]:
    errors, warnings, spaghetti = [], [], []
    try:
        new_tree = ast.parse(new_text, filename=norm_rel)
    except SyntaxError as exc:
        return None, [f"[PYTHON_SYNTAX_ERROR] {norm_rel}:{exc.lineno or 0}: {exc.msg}."], [], []
    old_counts: dict[str, int] = {}
    if old_text is not None:
        try:
            old_counts = _count_function_branches(ast.parse(old_text, filename=norm_rel))
        except SyntaxError:
            return new_tree, errors, warnings, spaghetti
    for func_name, new_b in _count_function_branches(new_tree).items():
        old_b = old_counts.get(func_name, 0)
        delta = new_b - old_b
        if delta >= branch_growth_threshold and new_b >= 12:
            spaghetti.append({"path": norm_rel, "function": func_name, "old_branches": old_b, "new_branches": new_b, "delta": delta})
            (errors if strict else warnings).append(f"[SPAGHETTI_BRANCH_GROWTH] {norm_rel}:{func_name}: branches grew by +{delta} ({old_b} -> {new_b}).")
    return new_tree, errors, warnings, spaghetti


def _scan_added_secrets(rel_path: str, added_lines: list[tuple[int, str]]) -> tuple[list[dict[str, Any]], list[str]]:
    findings, errors = [], []
    for lineno, text in added_lines:
        if (stripped := text.strip()) and _SECRET_RE.search(text):
            findings.append({"code": "[THERMO_HARDCODED_SECRET]", "path": rel_path, "line": lineno, "snippet": stripped[:120]})
            errors.append(f"[THERMO_HARDCODED_SECRET] {rel_path}:{lineno}: detected hardcoded credential token.")
    return findings, errors


def _inspect_call_node(node: ast.Call, start: int) -> list[tuple[int, str, str]]:
    hits: list[tuple[int, str, str]] = []
    for kw in node.keywords:
        if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
            hits.append((getattr(kw, "lineno", start) or start, "[THERMO_SHELL_TRUE]", "subprocess shell execution enabled"))
            break
    func = node.func
    if (isinstance(func, ast.Name) and func.id in ("eval", "exec")) or (isinstance(func, ast.Attribute) and func.attr in ("eval", "exec")):
        hits.append((start, "[THERMO_DYNAMIC_EXEC]", "unguarded dynamic code execution"))
    return hits


def _scan_python_security_ast(rel_path: str, tree: ast.AST, new_text: str, added_lines: list[tuple[int, str]]) -> tuple[list[dict[str, Any]], list[str]]:
    added_nums = {ln for ln, _ in added_lines}
    if not added_nums:
        return [], []
    raw_hits: list[tuple[int, str, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            start = getattr(node, "lineno", 0) or 0
            end = getattr(node, "end_lineno", start) or start
            if any(start <= ln <= end for ln in added_nums):
                raw_hits.extend(_inspect_call_node(node, start))
    src_lines = new_text.splitlines()
    findings, errors = [], []
    for lineno, code, desc in sorted(raw_hits):
        snippet = src_lines[lineno - 1].strip()[:120] if 1 <= lineno <= len(src_lines) else ""
        findings.append({"code": code, "path": rel_path, "line": lineno, "snippet": snippet})
        errors.append(f"{code} {rel_path}:{lineno}: detected {desc}.")
    return findings, errors


def _validate_audit_args(repo_dir: Path, file_line_threshold: int, branch_growth_threshold: int) -> tuple[Path | None, list[str]]:
    errs: list[str] = []
    if not _is_strict_int(file_line_threshold) or file_line_threshold < 1:
        errs.append(f"[INVALID_ARG] file_line_threshold must be an integer >= 1, got {file_line_threshold!r}.")
    if not _is_strict_int(branch_growth_threshold) or branch_growth_threshold < 1:
        errs.append(f"[INVALID_ARG] branch_growth_threshold must be an integer >= 1, got {branch_growth_threshold!r}.")
    if _is_bad_path_arg(repo_dir):
        return None, [*errs, f"[INVALID_REPO] repo_dir must be a non-empty valid path (got {repo_dir!r})."]
    try:
        repo = Path(repo_dir).resolve()
    except (OSError, TypeError) as exc:
        return None, [*errs, f"[INVALID_REPO] Invalid repo_dir {repo_dir!r}: {exc}."]
    if not repo.exists() or not repo.is_dir():
        return None, [*errs, f"[INVALID_REPO] Repository path does not exist or is not a directory: {repo_dir!r}."]
    return (None, errs) if errs else (repo, [])


def _resolve_git_scope(repo: Path, base_ref: str | None) -> tuple[Path | None, str, list[str]]:
    top_proc = _run_git(repo, ["rev-parse", "--show-toplevel"])
    if top_proc.returncode != 0 or not top_proc.stdout.strip():
        return None, "", [f"[NOT_A_GIT_REPO] Path is not inside a git repository: {repo}."]
    git_root = Path(top_proc.stdout.strip()).resolve()
    if base_ref is not None and (ref_err := _validate_base_ref(git_root, base_ref)):
        return None, "", [ref_err]
    try:
        rel = repo.relative_to(git_root).as_posix()
        prefix = "" if rel in ("", ".") else rel.rstrip("/") + "/"
    except ValueError:
        prefix = ""
    return git_root, prefix, []


def _audit_single_file(
    git_root: Path, entry: tuple[str, str | None, str], effective_base: str | None, commit_mode: bool,
    diff_added_map: dict[str, list[tuple[int, str]]], file_line_threshold: int, branch_growth_threshold: int,
    strict: bool, report: dict[str, Any],
) -> None:
    status, old_path, rel_path = entry
    norm_rel = rel_path.replace("\\", "/")
    new_text = _read_new_text(git_root, norm_rel, commit_mode)
    if new_text is None:
        return
    report["files_checked"].append(norm_rel)
    old_text = _git_show_text(git_root, effective_base, old_path.replace("\\", "/")) if old_path else None
    old_lines, new_lines = (len(old_text.splitlines()) if old_text is not None else 0), len(new_text.splitlines())
    is_hist = any(p in (".t3-history", ".git") for p in norm_rel.split("/")[:-1]) or norm_rel in (".t3-history", ".git")
    if not is_hist and old_lines < file_line_threshold <= new_lines:
        report["crossed_1k_files"].append({"path": norm_rel, "old_lines": old_lines, "new_lines": new_lines, "threshold": file_line_threshold})
        report["errors"].append(f"[FILE_CROSSED_1K_LINES] {norm_rel}: line count crossed threshold ({old_lines} -> {new_lines} >= {file_line_threshold}).")
    is_test = _is_test_file(norm_rel)
    added = list(enumerate(new_text.splitlines(), start=1)) if status in ("U", "A") else diff_added_map.get(norm_rel, [])
    if not is_test:
        sec_f, sec_e = _scan_added_secrets(norm_rel, added)
        report["security_findings"].extend(sec_f)
        report["errors"].extend(sec_e)
    if not norm_rel.lower().endswith(".py"):
        return
    new_tree, ast_err, ast_warn, ast_spag = _check_python_ast(norm_rel, new_text, old_text, branch_growth_threshold, strict)
    report["errors"].extend(ast_err)
    report["warnings"].extend(ast_warn)
    report["spaghetti_functions"].extend(ast_spag)
    if not is_test and new_tree is not None:
        ast_f, ast_e = _scan_python_security_ast(norm_rel, new_tree, new_text, added)
        report["security_findings"].extend(ast_f)
        report["errors"].extend(ast_e)


def audit_thermo_diff(
    repo_dir: Path, *, base_ref: str | None = None, file_line_threshold: int = DEFAULT_FILE_LINE_THRESHOLD,
    branch_growth_threshold: int = DEFAULT_BRANCH_GROWTH_THRESHOLD, strict: bool = False,
) -> dict[str, Any]:
    """Audit git diff for 1k-line crossings, Python syntax, branch growth, and security."""
    report: dict[str, Any] = {"command": "thermo-audit", "passed": False, "errors": [], "warnings": [], "files_checked": [], "crossed_1k_files": [], "spaghetti_functions": [], "security_findings": []}
    repo, arg_errs = _validate_audit_args(repo_dir, file_line_threshold, branch_growth_threshold)
    if arg_errs or repo is None:
        report["errors"] = arg_errs
        return report
    git_root, scope_prefix, scope_errs = _resolve_git_scope(repo, base_ref)
    if scope_errs or git_root is None:
        report["errors"] = scope_errs
        return report
    clean_base_ref = base_ref.strip() if isinstance(base_ref, str) else None
    entries, effective_base, commit_mode, unborn_head, entry_errs = _collect_changed_entries(git_root, clean_base_ref)
    if entry_errs:
        report["errors"] = entry_errs
        return report
    if scope_prefix:
        entries = [e for e in entries if e[2].replace("\\", "/").startswith(scope_prefix)]
    diff_added_map, diff_errs = _collect_repo_added_lines(git_root, effective_base, commit_mode, unborn_head) if entries else ({}, [])
    if diff_errs:
        report["errors"] = diff_errs
        return report
    for entry in entries:
        _audit_single_file(git_root, entry, effective_base, commit_mode, diff_added_map, file_line_threshold, branch_growth_threshold, strict, report)
    report["passed"] = len(report["errors"]) == 0
    return report


def build_thermo_l5_brief_clause(role: str = "l5_skeptic") -> str:
    """Return a concise L5 thermo-nuclear audit contract for skeptic briefs."""
    return f"[{role}] Audit security/correctness, code-quality/code-judo, empirical falsification; need 2 clean gemini-4-carbon (high) passes (0 defects)."


def _add_thermo_args(parser: argparse.ArgumentParser, *, for_cook_audit: bool = False) -> None:
    parser.add_argument("target", nargs="?", default=None, help="Optional repo or subdirectory path.")
    parser.add_argument("--repo", default=None, help="Path to git repository.")
    parser.add_argument("--base-ref", "--base", dest="base_ref", default=None, help="Git base ref to diff against.")
    parser.add_argument("--max-file-lines", "--max-lines", dest="max_file_lines", type=int, default=DEFAULT_FILE_LINE_THRESHOLD)
    parser.add_argument("--branch-growth-threshold", type=int, default=DEFAULT_BRANCH_GROWTH_THRESHOLD)
    parser.add_argument("--strict", action="store_true", help="Treat spaghetti warnings as errors.")
    if for_cook_audit:
        parser.add_argument("--receipt-dir", type=Path, default=None, help="Optional gate receipt directory.")
        parser.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)


def register_thermo_subparsers(subparsers: Any, *, parents: tuple[argparse.ArgumentParser, ...] = (), for_cook_audit: bool = False) -> argparse.ArgumentParser:
    """Register the shared `thermo-audit` subcommand parser."""
    sub = subparsers.add_parser("thermo-audit", parents=list(parents), help="Run Thermo-L5 diff audit.")
    _add_thermo_args(sub, for_cook_audit=for_cook_audit)
    return sub


def _is_bad_path_arg(val: Any) -> bool:
    return not isinstance(val, (str, Path)) or not str(val).strip() or "\x00" in str(val)


def _resolve_target_under_repo(raw_repo: Any, raw_target: Any) -> tuple[Path | None, str | None]:
    repo_p = Path(raw_repo).resolve()
    if not repo_p.exists() or not repo_p.is_dir():
        return None, f"[INVALID_REPO] --repo does not exist or is not a directory: {raw_repo!r}."
    repo_top = _run_git(repo_p, ["rev-parse", "--show-toplevel"])
    if repo_top.returncode != 0 or not repo_top.stdout.strip():
        return None, f"[NOT_A_GIT_REPO] --repo is not inside a git repository: {repo_p}."
    cand = Path(raw_target)
    resolved = cand.resolve() if cand.is_absolute() else (repo_p / cand).resolve()
    if not resolved.is_relative_to(repo_p):
        return None, f"[INVALID_ARG] Target path {raw_target!r} escapes --repo {raw_repo!r}."
    if resolved.is_dir():
        sub_top = _run_git(resolved, ["rev-parse", "--show-toplevel"])
        if sub_top.returncode == 0 and Path(sub_top.stdout.strip()).resolve() != Path(repo_top.stdout.strip()).resolve():
            return None, f"[INVALID_ARG] Target path {raw_target!r} belongs to a nested git repository separate from --repo {raw_repo!r}."
    return resolved, None


def resolve_thermo_target(args: argparse.Namespace) -> tuple[Path | None, str | None]:
    """Resolve target path from optional positional `target` and `--repo`."""
    raw_target, raw_repo = getattr(args, "target", None), getattr(args, "repo", None)
    if raw_repo is not None and _is_bad_path_arg(raw_repo):
        return None, f"[INVALID_REPO] --repo must be a non-empty valid path (got {raw_repo!r})."
    if raw_target is not None and _is_bad_path_arg(raw_target):
        return None, f"[INVALID_ARG] Target path must be a non-empty valid path (got {raw_target!r})."
    try:
        if raw_target is not None and raw_repo is not None:
            return _resolve_target_under_repo(raw_repo, raw_target)
        return Path(raw_target or raw_repo or "."), None
    except (OSError, ValueError) as exc:
        return None, f"[INVALID_ARG] Invalid target/repo path: {exc}"


def run_thermo_subcommand(args: argparse.Namespace, *, for_cook_audit: bool = False) -> dict[str, Any]:
    """Execute the shared `thermo-audit` subcommand."""
    target_p, tgt_err = resolve_thermo_target(args)
    if tgt_err or target_p is None:
        report: dict[str, Any] = {"command": "thermo-audit", "passed": False, "errors": [tgt_err or "[INVALID_ARG] Invalid target."], "warnings": [], "files_checked": [], "crossed_1k_files": [], "spaghetti_functions": [], "security_findings": []}
    else:
        report = audit_thermo_diff(target_p, base_ref=getattr(args, "base_ref", None), file_line_threshold=args.max_file_lines, branch_growth_threshold=args.branch_growth_threshold, strict=bool(getattr(args, "strict", False)))
    if for_cook_audit:
        return report
    ok = bool(report.get("passed", False))
    return {"ok": ok, "valid": ok, "subcommand": "thermo-audit", **report}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Thermo-L5 diff audit.")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")
    _add_thermo_args(parser, for_cook_audit=False)
    report = run_thermo_subcommand(args := parser.parse_args(argv), for_cook_audit=True)
    if args.as_json:
        print(json.dumps(report, indent=2))
    else:
        print(f"thermo-audit: {'PASS' if report['passed'] else 'FAIL'} | files={len(report['files_checked'])} errors={len(report['errors'])} warnings={len(report['warnings'])}")
        for err in report["errors"]:
            print(f"  ERROR: {err}")
        for warn in report["warnings"]:
            print(f"  WARN: {warn}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
