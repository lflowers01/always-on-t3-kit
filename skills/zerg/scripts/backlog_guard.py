#!/usr/bin/env python3
"""Append-only cumulative multi-request backlog and parallel max-swarm guard (v3.10)."""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import shutil
from typing import Any, Sequence

shutil.rmtree(Path(__file__).resolve().parent / "__pycache__", ignore_errors=True)

VALID_BACKLOG_STATUSES = frozenset(
    {"pending", "in_progress", "reopened", "blocked", "proven", "cancelled"}
)
OPEN_BACKLOG_STATUSES = frozenset({"pending", "in_progress", "reopened"})
VALID_PRIORITIES = frozenset({"P0", "P1", "P2"})
PRIORITY_RANK = {"P0": 0, "P1": 1, "P2": 2}
SMOKE_ONLY_KINDS = frozenset({"smoke", "smoke_only", "headless_only", "unit_only", "stub"})


def _extract_directives(goal: dict[str, Any]) -> list[tuple[str, str]]:
    raw = goal.get("user_directives")
    if not isinstance(raw, list):
        return []
    out: list[tuple[str, str]] = []
    for idx, entry in enumerate(raw, 1):
        if isinstance(entry, str) and entry.strip():
            t = entry.strip()
            out.append((f"TEXT:{t.lower()}", t))
        elif isinstance(entry, dict):
            did = str(entry.get("id", f"DIR-{idx:03d}")).strip()
            t = str(entry.get("text", entry.get("directive", entry.get("summary", "")))).strip()
            if did or t:
                out.append((did or f"TEXT:{t.lower()}", t or did))
    return out
LEDGER_CONTAINER_KEYS = ("request_ledger", "workstreams", "user_requirements")
STRICT_INT_FIELDS = frozenset(
    {
        "revision",
        "added_turn",
        "turn",
        "turn_index",
        "wave_index",
        "retries",
        "open_defect_count",
        "min_workers",
        "max_workers",
        "fanout",
        "depth",
    }
)
STRICT_BOOL_FIELDS = frozenset(
    {
        "requires_runtime_verification",
        "runtime_verified",
        "verified_by_l5",
        "skeptic_verified",
        "exhaustion_verified",
        "cancelled_by_user",
    }
)
VERIFICATION_ROLE_RE = re.compile(
    r"\b(?:l5|skeptic|verif\w*|qa|playtest\w*|audit\w*|falsif\w*|visual[-_\s]?check)\b",
    re.IGNORECASE,
)


def is_strict_int(value: Any) -> bool:
    """Return True iff value is an int and not a bool."""
    return isinstance(value, int) and not isinstance(value, bool)


def is_finite_number(value: Any) -> bool:
    """Return True iff value is a finite int or float and not a bool."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _reject_non_finite_constant(token: str) -> Any:
    raise ValueError(f"Non-finite JSON constant rejected: {token}")


def _find_numeric_hazards(obj: Any, path: str = "$") -> list[tuple[str, str]]:
    """Recursively detect bool-as-int, non-finite floats (NaN/inf), and invalid bool fields."""
    hazards: list[tuple[str, str]] = []
    if isinstance(obj, float):
        if not math.isfinite(obj):
            hazards.append(("[NON_FINITE_NUMBER]", f"Non-finite float {obj!r} at {path} is rejected."))
        return hazards
    if isinstance(obj, dict):
        for k, v in obj.items():
            child_path = f"{path}.{k}"
            if k == "priority" and isinstance(v, bool):
                hazards.append(("[INVALID_NUMERIC_TYPE]", f"Bool-as-int {v!r} at {child_path} is rejected."))
                continue
            if k in STRICT_INT_FIELDS and v is not None:
                if isinstance(v, bool):
                    hazards.append(("[INVALID_NUMERIC_TYPE]", f"Bool-as-int {v!r} at {child_path} is rejected."))
                    continue
                if isinstance(v, float) and not math.isfinite(v):
                    hazards.append(("[NON_FINITE_NUMBER]", f"Non-finite float {v!r} at {child_path} is rejected."))
                    continue
                if not is_strict_int(v):
                    hazards.append(("[INVALID_NUMERIC_TYPE]", f"Expected strict int at {child_path}, got {type(v).__name__} ({v!r})."))
                    continue
            elif k in STRICT_BOOL_FIELDS and v is not None and not isinstance(v, bool):
                hazards.append(("[INVALID_BOOLEAN_TYPE]", f"Expected strict bool at {child_path}, got {type(v).__name__} ({v!r})."))
                continue
            elif k == "unresolved_defects" and isinstance(v, bool):
                hazards.append(("[INVALID_NUMERIC_TYPE]", f"Bool-as-int {v!r} at {child_path} is rejected."))
                continue
            hazards.extend(_find_numeric_hazards(v, child_path))
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            hazards.extend(_find_numeric_hazards(item, f"{path}[{idx}]"))
    return hazards


def _load_json_obj(src: Path | str | dict[str, Any], label: str) -> tuple[dict[str, Any] | None, str | None]:
    if isinstance(src, dict):
        return dict(src), None
    p = Path(src)
    if not p.is_file():
        return None, f"[BACKLOG_FILE_NOT_FOUND] {label} file does not exist: {p}"
    try:
        raw = json.loads(p.read_text(encoding="utf-8-sig"), parse_constant=_reject_non_finite_constant)
    except (OSError, ValueError) as exc:
        if "Non-finite JSON constant" in str(exc):
            return None, f"[NON_FINITE_NUMBER] {label} JSON ({p}) contains non-finite constant: {exc}"
        return None, f"[BACKLOG_INVALID_JSON] Failed to parse {label} JSON ({p}): {exc}"
    if not isinstance(raw, dict):
        return None, f"[BACKLOG_INVALID_ROOT] {label} root must be a JSON object ({p})."
    return raw, None


def _load_wave_items(src: Path | str | dict[str, Any] | list[Any]) -> tuple[list[dict[str, Any]], bool, str | None]:
    if isinstance(src, list):
        return [x for x in src if isinstance(x, dict)], False, None
    if isinstance(src, dict):
        raw: Any = src
    else:
        p = Path(src)
        if not p.is_file():
            return [], False, f"[BACKLOG_FILE_NOT_FOUND] Wave file does not exist: {p}"
        try:
            raw = json.loads(p.read_text(encoding="utf-8-sig"), parse_constant=_reject_non_finite_constant)
        except (OSError, ValueError) as exc:
            if "Non-finite JSON constant" in str(exc):
                return [], False, f"[NON_FINITE_NUMBER] Wave JSON ({p}) contains non-finite constant: {exc}"
            return [], False, f"[BACKLOG_INVALID_JSON] Failed to parse wave JSON ({p}): {exc}"
    if isinstance(raw, list):
        return [x for x in raw if isinstance(x, dict)], False, None
    if isinstance(raw, dict):
        l5_only = bool(raw.get("l5_review_wave") is True or str(raw.get("phase", "")).strip().lower() == "l5")
        arr = raw.get("payloads") if isinstance(raw.get("payloads"), list) else raw.get("delegations")
        if isinstance(arr, list):
            return [x for x in arr if isinstance(x, dict)], l5_only, None
        return [raw], l5_only, None
    return [], False, "[BACKLOG_INVALID_ROOT] Wave JSON must be an object or array."


def extract_ledger_items(goal: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract cumulative request_ledger, workstreams, and user_requirements entries from goal.json."""
    collected: list[dict[str, Any]] = []
    seen_from_prior_keys: set[str] = set()
    for key in LEDGER_CONTAINER_KEYS:
        raw_list = goal.get(key)
        if not isinstance(raw_list, list):
            continue
        key_ids: set[str] = set()
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            raw_id = item.get("id")
            rid = raw_id.strip() if isinstance(raw_id, str) and raw_id.strip() else ""
            if rid and rid in seen_from_prior_keys:
                continue
            collected.append(item)
            if rid:
                key_ids.add(rid)
        seen_from_prior_keys.update(key_ids)
    return collected


def _extract_workstream_refs(obj: dict[str, Any]) -> set[str]:
    refs: set[str] = set()
    for k in ("workstream_id", "request_id", "requirement_id", "backlog_id"):
        val = obj.get(k)
        if isinstance(val, str) and val.strip():
            refs.add(val.strip())
    for k in ("workstream_ids", "request_ids", "requirement_ids", "backlog_ids"):
        arr = obj.get(k)
        if isinstance(arr, list):
            for v in arr:
                if isinstance(v, str) and v.strip():
                    refs.add(v.strip())
    meta = obj.get("metadata")
    if isinstance(meta, dict):
        refs.update(_extract_workstream_refs(meta))
    for arg_k in ("Arguments", "arguments"):
        inner = obj.get(arg_k)
        if isinstance(inner, dict):
            refs.update(_extract_workstream_refs(inner))
    return refs


def _is_verifier_item(item: dict[str, Any]) -> bool:
    inner = item.get("Arguments") if isinstance(item.get("Arguments"), dict) else item.get("arguments")
    src = inner if isinstance(inner, dict) else item
    for k in ("role", "phase", "title", "Role", "task", "Prompt"):
        v = src.get(k, item.get(k))
        if isinstance(v, str) and VERIFICATION_ROLE_RE.search(v):
            return True
    return bool(src.get("l5_skeptic") is True or item.get("l5_skeptic") is True)


def _extract_cancel_evidence(item: dict[str, Any]) -> str:
    for key in ("cancel_evidence", "cancellation_evidence"):
        val = item.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _extract_open_defects(item: dict[str, Any]) -> list[Any]:
    found: list[Any] = []
    for key in ("open_defects", "defect_reports", "regressions"):
        val = item.get(key)
        if isinstance(val, list):
            found.extend(val)
    unres = item.get("unresolved_defects")
    if isinstance(unres, list):
        found.extend(unres)
    elif is_strict_int(unres) and unres > 0:
        found.append(f"unresolved_defects={unres}")
    return found


def _is_l5_verified(item: dict[str, Any]) -> bool:
    v_l5 = item.get("verified_by_l5")
    v_sk = item.get("skeptic_verified")
    v_ex = item.get("exhaustion_verified")
    if v_l5 is False or v_sk is False or v_ex is False:
        return False
    return v_l5 is True or (v_sk is True and v_ex is True)


def _is_criterion_proven(criterion: dict[str, Any]) -> bool:
    if criterion.get("status") == "proven":
        return True
    if criterion.get("proven") is True or criterion.get("passed") is True:
        return True
    return False



def sync_backlog(
    goal_path: Path | str,
    *,
    adds: Sequence[str] = (),
    reopens: Sequence[str] = (),
    proves: Sequence[str] = (),
    cancels: Sequence[str] = (),
    cancel_evidence: str | None = None,
    cancelled_by_user: bool = True,
    evidence_paths: Sequence[str] = (),
    depends_on: Sequence[str] = (),
    criteria_ids: Sequence[str] = (),
    requires_runtime: bool = False,
    runtime_verified: bool = False,
    l5_verified: bool = False,
    turn_index: int | None = None,
    baseline_goal_path: Path | str | None = None,
    priority: str | None = None,
    directives: Sequence[str] = (),
    subcommand: str = "backlog-sync",
) -> dict[str, Any]:
    """Append/update cumulative request_ledger entries in goal.json without dropping prior requests."""
    gp = Path(goal_path)
    goal, err = _load_json_obj(gp, "goal")
    if err or goal is None:
        msg = err or f"[BACKLOG_FILE_NOT_FOUND] Unable to load {gp}"
        code = msg.split()[0] if msg.startswith("[") else "[BACKLOG_FILE_NOT_FOUND]"
        return {
            "ok": False,
            "valid": False,
            "passed": False,
            "command": subcommand,
            "subcommand": subcommand,
            "errors": [msg],
            "violations": [{"code": code, "message": msg}],
            "violation_codes": [code],
            "warnings": [],
        }

    errors: list[str] = []
    violations: list[dict[str, Any]] = []

    def flag(code: str, msg: str) -> None:
        full = f"{code} {msg}" if not msg.startswith("[") else msg
        errors.append(full)
        violations.append({"code": code, "message": full})

    for h_code, h_msg in _find_numeric_hazards(goal, "goal"):
        flag(h_code, h_msg)

    if turn_index is not None:
        if isinstance(turn_index, bool):
            flag("[INVALID_NUMERIC_TYPE]", f"Bool-as-int turn_index={turn_index!r} is rejected.")
        elif isinstance(turn_index, float) and not math.isfinite(turn_index):
            flag("[NON_FINITE_NUMBER]", f"Non-finite turn_index={turn_index!r} is rejected.")
        elif not is_strict_int(turn_index):
            flag("[INVALID_NUMERIC_TYPE]", f"Expected strict int turn_index, got {type(turn_index).__name__} ({turn_index!r}).")

    for key in LEDGER_CONTAINER_KEYS:
        val = goal.get(key)
        if val is not None and not isinstance(val, list):
            flag("[INVALID_BACKLOG_SCHEMA]", f"goal.{key} must be a list when present.")

    ledger_raw = goal.get("request_ledger")
    if not isinstance(ledger_raw, list):
        ledger_raw = list(extract_ledger_items(goal))
        goal["request_ledger"] = ledger_raw
    by_id: dict[str, dict[str, Any]] = {}
    for entry in ledger_raw:
        if isinstance(entry, dict) and isinstance(entry.get("id"), str) and entry["id"].strip():
            by_id[entry["id"].strip()] = entry

    hist_raw = goal.get("ledger_history_ids")
    hist_ids: list[str] = (
        [str(x).strip() for x in hist_raw if isinstance(x, str) and str(x).strip()]
        if isinstance(hist_raw, list)
        else []
    )
    for eid in by_id:
        if eid not in hist_ids:
            hist_ids.append(eid)

    if baseline_goal_path is not None:
        base_obj, b_err = _load_json_obj(baseline_goal_path, "baseline_goal")
        if b_err or base_obj is None:
            code = b_err.split()[0] if b_err and b_err.startswith("[") else "[BACKLOG_FILE_NOT_FOUND]"
            flag(code, b_err or "Invalid baseline goal.")
        else:
            for h_code, h_msg in _find_numeric_hazards(base_obj, "baseline_goal"):
                flag(h_code, h_msg)
            cur_crit_ids = {
                str(c.get("id", "")).strip() for c in (goal.get("criteria") or []) if isinstance(c, dict)
            }
            for bc in base_obj.get("criteria") or []:
                if isinstance(bc, dict) and isinstance(bc.get("id"), str) and bc["id"].strip() not in cur_crit_ids:
                    goal.setdefault("criteria", []).append(dict(bc))
                    cur_crit_ids.add(bc["id"].strip())
            for bit in extract_ledger_items(base_obj):
                bid = bit.get("id")
                if isinstance(bid, str) and bid.strip() and bid.strip() not in by_id:
                    copied = dict(bit)
                    ledger_raw.append(copied)
                    by_id[bid.strip()] = copied
                    if bid.strip() not in hist_ids:
                        hist_ids.append(bid.strip())
            for bh in base_obj.get("ledger_history_ids") or []:
                if isinstance(bh, str) and bh.strip() and bh.strip() not in hist_ids:
                    hist_ids.append(bh.strip())

    now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    deps_clean = [d.strip() for d in depends_on if isinstance(d, str) and d.strip()]
    crit_clean = [c.strip() for c in criteria_ids if isinstance(c, str) and c.strip()]
    ev_clean = [e.strip() for e in evidence_paths if isinstance(e, str) and e.strip()]
    proving_ids = {p.strip() for p in proves if isinstance(p, str) and p.strip()}

    for rid, existing in by_id.items():
        if existing.get("status") == "proven" and _extract_open_defects(existing) and rid not in proving_ids:
            existing["status"] = "reopened"
            existing["verified_by_l5"] = False
            existing["skeptic_verified"] = False
            existing["exhaustion_verified"] = False
            existing["runtime_verified"] = False

    norm_priority: str | None = None
    if priority is not None:
        cand_p = str(priority).strip().upper()
        if cand_p not in VALID_PRIORITIES:
            flag("[INVALID_BACKLOG_PRIORITY]", f"Priority must be one of {sorted(VALID_PRIORITIES)} (got {priority!r}).")
        else:
            norm_priority = cand_p

    for spec in adds:
        if ":" in spec:
            raw_id, raw_sum = spec.split(":", 1)
        else:
            raw_id, raw_sum = f"REQ-{len(by_id) + 1:03d}", spec
        rid, rsum = raw_id.strip(), raw_sum.strip()
        if not rid or not rsum:
            flag("[INVALID_BACKLOG_ADD]", f"Add spec {spec!r} requires non-empty id and summary.")
            continue
        if rid in by_id:
            existing = by_id[rid]
            existing["summary"] = rsum
            if norm_priority is not None:
                existing["priority"] = norm_priority
            if deps_clean:
                existing["depends_on"] = sorted(set(existing.get("depends_on", [])) | set(deps_clean))
            if crit_clean:
                existing["criteria_ids"] = sorted(set(existing.get("criteria_ids", [])) | set(crit_clean))
            if requires_runtime:
                existing["requires_runtime_verification"] = True
        else:
            rec: dict[str, Any] = {
                "id": rid,
                "summary": rsum,
                "priority": norm_priority or "P1",
                "status": "pending",
                "added_at": now_iso,
                "depends_on": list(deps_clean),
                "criteria_ids": list(crit_clean),
                "requires_runtime_verification": bool(requires_runtime),
                "runtime_verified": False,
                "verified_by_l5": False,
                "open_defects": [],
                "evidence": [],
            }
            if is_strict_int(turn_index):
                rec["added_turn"] = turn_index
            ledger_raw.append(rec)
            by_id[rid] = rec
        if rid not in hist_ids:
            hist_ids.append(rid)

    dir_raw = goal.get("user_directives")
    if not isinstance(dir_raw, list):
        dir_raw = []
        goal["user_directives"] = dir_raw
    dir_hist_raw = goal.get("directive_history_ids")
    dir_hist_ids: list[str] = [str(x).strip() for x in dir_hist_raw if isinstance(x, str) and str(x).strip()] if isinstance(dir_hist_raw, list) else []
    existing_dir_keys: set[str] = set()
    for dk, _ in _extract_directives(goal):
        existing_dir_keys.add(dk)
        if dk not in dir_hist_ids:
            dir_hist_ids.append(dk)
    for dspec in directives:
        if not isinstance(dspec, str) or not dspec.strip():
            flag("[INVALID_DIRECTIVE]", "Directive text must be non-empty.")
            continue
        s_clean = dspec.strip()
        if ":" in s_clean and re.fullmatch(r"[A-Za-z0-9_-]{1,24}", s_clean.split(":", 1)[0].strip()):
            did, dtxt = s_clean.split(":", 1)[0].strip(), s_clean.split(":", 1)[1].strip()
        else:
            did, dtxt = f"DIR-{len(dir_raw) + 1:03d}", s_clean
        if not dtxt:
            flag("[INVALID_DIRECTIVE]", f"Directive {dspec!r} requires non-empty text.")
            continue
        if did not in existing_dir_keys:
            dir_raw.append({"id": did, "text": dtxt, "added_at": now_iso})
            existing_dir_keys.add(did)
        if did not in dir_hist_ids:
            dir_hist_ids.append(did)
    if dir_hist_ids:
        goal["directive_history_ids"] = dir_hist_ids

    for rspec in reopens:
        rid, note = (
            rspec.split(":", 1)
            if ":" in rspec
            else (rspec, "Reopened due to user-reported regression or defect.")
        )
        rid, note = rid.strip(), note.strip()
        if rid not in by_id:
            flag("[UNKNOWN_BACKLOG_ID]", f"Cannot reopen unknown backlog id {rid!r}.")
            continue
        target = by_id[rid]
        target["status"] = "reopened"
        target["verified_by_l5"] = False
        target["skeptic_verified"] = False
        target["exhaustion_verified"] = False
        target["runtime_verified"] = False
        defs = target.get("open_defects")
        if not isinstance(defs, list):
            defs = []
            target["open_defects"] = defs
        if note and note not in defs:
            defs.append(note)

    for pid in proves:
        clean_pid = pid.strip()
        if clean_pid not in by_id:
            flag("[UNKNOWN_BACKLOG_ID]", f"Cannot prove unknown backlog id {clean_pid!r}.")
            continue
        if not ev_clean and not by_id[clean_pid].get("evidence"):
            flag("[MISSING_BACKLOG_EVIDENCE]", f"Proving {clean_pid!r} requires at least one --evidence path.")
            continue
        target = by_id[clean_pid]
        merged_ev = list(dict.fromkeys(list(target.get("evidence") or []) + ev_clean))
        target["evidence"] = merged_ev
        target["open_defects"] = []
        if runtime_verified:
            target["runtime_verified"] = True
        if l5_verified:
            target["verified_by_l5"] = True
            target["skeptic_verified"] = True
            target["exhaustion_verified"] = True
        if target.get("requires_runtime_verification") and not target.get("runtime_verified"):
            flag(
                "[SMOKE_ONLY_VERIFICATION_REJECTED]",
                f"Backlog item {clean_pid!r} requires --runtime-verified before marking proven.",
            )
            continue
        target["status"] = "proven"

    for cid in cancels:
        clean_cid = cid.strip()
        if clean_cid not in by_id:
            flag("[UNKNOWN_BACKLOG_ID]", f"Cannot cancel unknown backlog id {clean_cid!r}.")
            continue
        if cancelled_by_user is not True or not isinstance(cancel_evidence, str) or not cancel_evidence.strip():
            flag(
                "[UNVERIFIED_BACKLOG_CANCEL]",
                f"Cancelling {clean_cid!r} requires cancelled_by_user=True and verbatim --cancel-evidence from user.",
            )
            continue
        quote = cancel_evidence.strip()
        by_id[clean_cid]["status"] = "cancelled"
        by_id[clean_cid]["cancelled_by_user"] = True
        by_id[clean_cid]["cancel_evidence"] = quote
        by_id[clean_cid]["cancellation_evidence"] = quote

    goal["ledger_history_ids"] = hist_ids
    if "revision" in goal and is_strict_int(goal.get("revision")):
        goal["revision"] = int(goal["revision"]) + 1
    if not errors:
        with gp.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(goal, indent=2) + "\n")

    ok = len(errors) == 0
    return {
        "ok": ok,
        "valid": ok,
        "passed": ok,
        "command": subcommand,
        "subcommand": subcommand,
        "ledger_count": len(by_id),
        "open_ids": [k for k, v in by_id.items() if v.get("status") in OPEN_BACKLOG_STATUSES],
        "errors": errors,
        "violations": violations,
        "violation_codes": list(dict.fromkeys(v["code"] for v in violations)),
        "warnings": [],
    }


def check_backlog(
    goal_source: Path | str | dict[str, Any],
    *,
    baseline_goal_source: Path | str | dict[str, Any] | None = None,
    task_graph_source: Path | str | dict[str, Any] | None = None,
    wave_source: Path | str | dict[str, Any] | list[Any] | None = None,
    require_complete: bool = False,
    require_verification_lane: bool = False,
    require_runtime_verification: bool = False,
    check_evidence_paths: bool = False,
    cook_mode: bool = False,
) -> dict[str, Any]:
    """Validate append-only cumulative backlog integrity, anti-pivot wave coverage, and L5 closure."""
    errors: list[str] = []
    violations: list[dict[str, Any]] = []

    def flag(code: str, msg: str) -> None:
        full = f"{code} {msg}" if not msg.startswith("[") else msg
        errors.append(full)
        violations.append({"code": code, "message": full})

    base_dir = Path(goal_source).resolve().parent if isinstance(goal_source, (str, Path)) else Path.cwd()
    goal, err = _load_json_obj(goal_source, "goal")
    if err or goal is None:
        code = err.split()[0] if err and err.startswith("[") else "[BACKLOG_FILE_NOT_FOUND]"
        flag(code, err or "Unable to load goal.json.")
        return {
            "ok": False,
            "valid": False,
            "passed": False,
            "command": "check-backlog",
            "subcommand": "check-backlog",
            "errors": errors,
            "violations": violations,
            "violation_codes": list(dict.fromkeys(v["code"] for v in violations)),
            "warnings": [],
        }

    for h_code, h_msg in _find_numeric_hazards(goal, "goal"):
        flag(h_code, h_msg)

    for key in LEDGER_CONTAINER_KEYS:
        val = goal.get(key)
        if val is not None and not isinstance(val, list):
            flag("[INVALID_BACKLOG_SCHEMA]", f"goal.{key} must be a list when present.")

    has_criteria_key = isinstance(goal.get("criteria"), list)
    criteria_by_id: dict[str, dict[str, Any]] = {}
    if has_criteria_key:
        for c in goal.get("criteria") or []:
            if isinstance(c, dict) and isinstance(c.get("id"), str) and c["id"].strip():
                criteria_by_id[c["id"].strip()] = c

    items = extract_ledger_items(goal)
    by_id: dict[str, dict[str, Any]] = {}
    for idx, it in enumerate(items):
        raw_id = it.get("id")
        if not isinstance(raw_id, str) or not raw_id.strip():
            flag("[INVALID_BACKLOG_ITEM]", f"request_ledger[{idx}] missing non-empty string 'id'.")
            continue
        rid = raw_id.strip()
        if rid in by_id:
            flag("[DUPLICATE_BACKLOG_ID]", f"Duplicate request_ledger id {rid!r}.")
            continue
        by_id[rid] = it
        st = it.get("status")
        if not isinstance(st, str) or st not in VALID_BACKLOG_STATUSES:
            flag("[INVALID_BACKLOG_STATUS]", f"Backlog item {rid!r} has invalid status {st!r}.")
        if "priority" in it and it["priority"] is not None:
            prio_val = it["priority"]
            if not isinstance(prio_val, str) or prio_val.strip().upper() not in VALID_PRIORITIES:
                flag("[INVALID_BACKLOG_PRIORITY]", f"Backlog item {rid!r} has invalid priority {prio_val!r}; expected P0, P1, or P2.")
        summ = it.get("summary", it.get("title", it.get("acceptance")))
        if not isinstance(summ, str) or not summ.strip():
            flag("[INVALID_BACKLOG_ITEM]", f"Backlog item {rid!r} missing non-empty summary.")

        cids = it.get("criteria_ids")
        if cids is not None:
            if not isinstance(cids, list) or not all(isinstance(x, str) and x.strip() for x in cids):
                flag("[INVALID_BACKLOG_ITEM]", f"Backlog item {rid!r} criteria_ids must be a list of non-empty strings.")
            elif has_criteria_key:
                for cid in cids:
                    clean_cid = cid.strip()
                    if clean_cid not in criteria_by_id:
                        flag("[BROKEN_CRITERIA_LINKAGE]", f"Backlog item {rid!r} references unknown criterion {clean_cid!r}.")
                    elif st == "proven" and not _is_criterion_proven(criteria_by_id[clean_cid]):
                        flag("[UNPROVEN_LINKED_CRITERION]", f"Backlog item {rid!r} is 'proven' while linked criterion {clean_cid!r} is not proven.")

        if st == "cancelled":
            ce = _extract_cancel_evidence(it)
            if it.get("cancelled_by_user") is not True or not ce:
                flag(
                    "[UNVERIFIED_BACKLOG_CANCEL]",
                    f"Backlog item {rid!r} is 'cancelled' without cancelled_by_user=True and verbatim cancel_evidence/cancellation_evidence.",
                )

        open_defs = _extract_open_defects(it)
        if open_defs and st == "proven":
            flag(
                "[DEFECT_REPORT_NOT_REOPENED]",
                f"Backlog item {rid!r} is marked 'proven' while open defects remain ({open_defs}).",
            )

        v_raw = it.get("verification_kind") or it.get("verification_mode") or it.get("verification_type") or ""
        v_kind = str(v_raw).strip().lower()
        req_rt = bool(it.get("requires_runtime_verification") is True or require_runtime_verification)
        if st == "proven":
            ev = it.get("evidence")
            if not isinstance(ev, list) or len(ev) == 0 or not all(isinstance(x, str) and x.strip() for x in ev):
                flag("[MISSING_BACKLOG_EVIDENCE]", f"Backlog item {rid!r} is marked 'proven' without non-empty evidence paths.")
            elif check_evidence_paths:
                for ep in ev:
                    rp = Path(ep) if Path(ep).is_absolute() else (base_dir / ep)
                    if not rp.is_file() or rp.stat().st_size == 0:
                        flag("[MISSING_BACKLOG_EVIDENCE]", f"Backlog item {rid!r} evidence file missing or 0 bytes: {rp}")
            if (req_rt and (it.get("runtime_verified") is not True or v_kind in SMOKE_ONLY_KINDS)) or (
                cook_mode and v_kind in SMOKE_ONLY_KINDS
            ):
                flag(
                    "[SMOKE_ONLY_VERIFICATION_REJECTED]",
                    f"Backlog item {rid!r} requires real runtime/visual verification (runtime_verified=True), not smoke/headless-only sign-off.",
                )

    hist_ids = goal.get("ledger_history_ids")
    if isinstance(hist_ids, list):
        for hid in hist_ids:
            if isinstance(hid, str) and hid.strip() and hid.strip() not in by_id:
                flag("[BACKLOG_ITEM_DROPPED]", f"Historical request_ledger item {hid.strip()!r} was dropped from goal.json.")

    cur_directives = _extract_directives(goal)
    cur_dir_keys = {dk for dk, _ in cur_directives}
    cur_dir_texts = {dt.lower() for _, dt in cur_directives}
    dir_hist = goal.get("directive_history_ids")
    if isinstance(dir_hist, list):
        for dhid in dir_hist:
            if isinstance(dhid, str) and dhid.strip() and dhid.strip() not in cur_dir_keys:
                flag("[DIRECTIVE_DROPPED]", f"Historical user_directive {dhid.strip()!r} was dropped from goal.json.")

    if baseline_goal_source is not None:
        base_goal, b_err = _load_json_obj(baseline_goal_source, "baseline_goal")
        if b_err or base_goal is None:
            code = b_err.split()[0] if b_err and b_err.startswith("[") else "[BACKLOG_FILE_NOT_FOUND]"
            flag(code, b_err or "Unable to load baseline_goal.")
        else:
            for h_code, h_msg in _find_numeric_hazards(base_goal, "baseline_goal"):
                flag(h_code, h_msg)
            for bit in extract_ledger_items(base_goal):
                bid = str(bit.get("id", "")).strip()
                if bid and bid not in by_id:
                    flag("[BACKLOG_ITEM_DROPPED]", f"Prior backlog item {bid!r} from baseline goal was overwritten or dropped.")
            for bhid in base_goal.get("ledger_history_ids") or []:
                if isinstance(bhid, str) and bhid.strip() and bhid.strip() not in by_id:
                    flag("[BACKLOG_ITEM_DROPPED]", f"Prior ledger_history_ids item {bhid.strip()!r} from baseline goal was dropped.")
            cur_cids = {str(c.get("id", "")).strip() for c in (goal.get("criteria") or []) if isinstance(c, dict)}
            for bc in base_goal.get("criteria") or []:
                if isinstance(bc, dict) and isinstance(bc.get("id"), str):
                    bcid = bc["id"].strip()
                    if bcid and bcid not in cur_cids:
                        flag("[BACKLOG_ITEM_DROPPED]", f"Prior criterion {bcid!r} from baseline goal was overwritten or dropped.")
            for bdk, bdt in _extract_directives(base_goal):
                if bdk not in cur_dir_keys and bdt.lower() not in cur_dir_texts:
                    flag("[DIRECTIVE_DROPPED]", f"Prior user_directive {bdk!r} ({bdt!r}) from baseline goal was overwritten or dropped.")

    open_unblocked: list[str] = []
    unverified_ready: list[str] = []
    for rid, it in by_id.items():
        st = it.get("status")
        deps = [str(d).strip() for d in (it.get("depends_on") or []) if isinstance(d, str) and str(d).strip()]
        deps_met = all(by_id.get(d, {}).get("status") in {"proven", "cancelled"} for d in deps)
        if st in OPEN_BACKLOG_STATUSES and deps_met:
            open_unblocked.append(rid)
        if st in {"in_progress", "reopened"} or (st == "proven" and not _is_l5_verified(it)):
            unverified_ready.append(rid)

    if task_graph_source is not None:
        tg, tg_err = _load_json_obj(task_graph_source, "task_graph")
        if tg_err or tg is None:
            code = tg_err.split()[0] if tg_err and tg_err.startswith("[") else "[BACKLOG_FILE_NOT_FOUND]"
            flag(code, tg_err or "Unable to load task_graph.")
        else:
            for h_code, h_msg in _find_numeric_hazards(tg, "task_graph"):
                flag(h_code, h_msg)
            tg_refs: set[str] = set(_extract_workstream_refs(tg))
            for list_key in ("tasks", "nodes", "workstreams"):
                for t in tg.get(list_key) or []:
                    if isinstance(t, dict):
                        tg_refs.update(_extract_workstream_refs(t))
            missing_in_tg = [rid for rid in open_unblocked if rid not in tg_refs]
            if missing_in_tg:
                flag("[STALE_TASK_GRAPH_BACKLOG]", f"Open unblocked backlog items missing from task_graph.json: {missing_in_tg}.")

    if wave_source is not None:
        w_items, l5_only_wave, w_err = _load_wave_items(wave_source)
        if w_err:
            code = w_err.split()[0] if w_err.startswith("[") else "[BACKLOG_FILE_NOT_FOUND]"
            flag(code, w_err)
        else:
            for idx, wi in enumerate(w_items):
                for h_code, h_msg in _find_numeric_hazards(wi, f"wave[{idx}]"):
                    flag(h_code, h_msg)
            covered: set[str] = set()
            verifier_cnt = 0
            for wi in w_items:
                covered.update(_extract_workstream_refs(wi))
                if _is_verifier_item(wi):
                    verifier_cnt += 1
            if not l5_only_wave:
                uncovered_all = [rid for rid in open_unblocked if rid not in covered]
                covered_known = [rid for rid in covered if rid in by_id]
                if uncovered_all and covered_known:
                    def _prio_rank(item_id: str) -> int:
                        raw_p = str(by_id.get(item_id, {}).get("priority", "P1") or "P1").strip().upper()
                        return PRIORITY_RANK.get(raw_p, 1)
                    min_uncov = min(_prio_rank(rid) for rid in uncovered_all)
                    max_cov = max(_prio_rank(rid) for rid in covered_known)
                    if min_uncov < max_cov:
                        higher_starved = [rid for rid in uncovered_all if _prio_rank(rid) < max_cov]
                        lower_running = [rid for rid in covered_known if _prio_rank(rid) > min_uncov]
                        flag("[PRIORITY_INVERSION_STARVATION]", f"Wave schedules lower-priority workstreams {sorted(lower_running)} while starving higher-priority open items {higher_starved}.")
            if len(open_unblocked) >= 2 and not l5_only_wave:
                uncovered = [rid for rid in open_unblocked if rid not in covered]
                if uncovered:
                    flag(
                        "[WORKSTREAM_PIVOT_STARVATION]",
                        f"Wave pivots onto {sorted(covered)} and starves open unblocked backlog items {uncovered}; advance all open tasks in parallel.",
                    )
            elif len(open_unblocked) == 1 and not l5_only_wave and covered and open_unblocked[0] not in covered:
                flag(
                    "[WORKSTREAM_PIVOT_STARVATION]",
                    f"Wave pivots onto {sorted(covered)} and starves open unblocked backlog item {open_unblocked}; advance open tasks.",
                )
            if (len(open_unblocked) >= 2 or (cook_mode and len(open_unblocked) >= 1)) and not l5_only_wave:
                min_req_w = max(3, len(open_unblocked))
                if len(w_items) < min_req_w:
                    flag(
                        "[UNDER_SWARMED_BACKLOG_WAVE]",
                        f"Wave size {len(w_items)} holds back below required max-swarm floor {min_req_w} across {len(open_unblocked)} open workstreams.",
                    )
            if (
                require_verification_lane
                or (cook_mode and len(unverified_ready) >= 1 and len(open_unblocked) >= 2)
            ) and verifier_cnt == 0 and not l5_only_wave:
                flag(
                    "[MISSING_PARALLEL_VERIFICATION_SWARM]",
                    "Wave schedules 0 verification/QA/L5 agents while workstreams require parallel verification.",
                )
            elif (require_verification_lane or cook_mode) and verifier_cnt == 2:
                flag(
                    "[INVALID_L5_FANOUT]",
                    "Wave schedules 2 verification/QA/L5 agents; schedule 1 single skeptic or >= 3 parallel shards.",
                )
            elif (require_verification_lane or cook_mode) and verifier_cnt == 2:
                flag(
                    "[INVALID_L5_FANOUT]",
                    "Wave schedules 2 verification/QA/L5 agents; schedule 1 single skeptic or >= 3 parallel shards.",
                )
            elif (require_verification_lane or cook_mode) and verifier_cnt == 2:
                flag(
                    "[INVALID_L5_FANOUT]",
                    "Wave schedules 2 verification/QA/L5 agents; schedule 1 single skeptic or >= 3 parallel shards.",
                )

    if require_complete:
        for rid, it in by_id.items():
            st = it.get("status")
            if st not in {"proven", "cancelled"}:
                flag(
                    "[UNPROVEN_BACKLOG_ITEM]",
                    f"Completion blocked: backlog item {rid!r} has status {st!r} (must be 'proven' or 'cancelled').",
                )
            elif st == "proven" and not _is_l5_verified(it):
                flag(
                    "[UNVERIFIED_WORKSTREAM_CLOSE]",
                    f"Completion blocked: backlog item {rid!r} lacks independent L5 verification (verified_by_l5=True or skeptic_verified+exhaustion_verified).",
                )

    ok = len(errors) == 0
    return {
        "ok": ok,
        "valid": ok,
        "passed": ok,
        "command": "check-backlog",
        "subcommand": "check-backlog",
        "ledger_count": len(by_id),
        "open_unblocked_ids": open_unblocked,
        "errors": errors,
        "violations": violations,
        "violation_codes": list(dict.fromkeys(v["code"] for v in violations)),
        "warnings": [],
    }


def register_backlog_subparsers(
    subparsers: Any,
    *,
    parents: Sequence[argparse.ArgumentParser] = (),
    for_cook_audit: bool = False,
) -> None:
    """Register backlog-sync (alias sync-backlog) and check-backlog subcommands."""
    p_sync = subparsers.add_parser(
        "backlog-sync",
        aliases=["sync-backlog"],
        parents=list(parents),
        help="Append/reopen/prove cumulative request_ledger items in goal.json without dropping prior tasks.",
    )
    p_sync.add_argument("goal_path", type=Path, help="Path to goal.json.")
    p_sync.add_argument("--add", dest="adds", action="append", default=[], help="Append/update ID:Summary item.")
    p_sync.add_argument("--reopen", dest="reopens", action="append", default=[], help="Reopen ID[:DefectNote].")
    p_sync.add_argument("--prove", dest="proves", action="append", default=[], help="Mark ID proven with evidence.")
    p_sync.add_argument("--cancel", dest="cancels", action="append", default=[], help="Cancel ID with user quote.")
    p_sync.add_argument(
        "--cancel-evidence",
        "--cancellation-evidence",
        dest="cancel_evidence",
        default=None,
        help="Verbatim user cancellation quote.",
    )
    p_sync.add_argument("--evidence", dest="evidence_paths", action="append", default=[], help="Evidence file path.")
    p_sync.add_argument("--depends-on", dest="depends_on", action="append", default=[], help="Prerequisite ID.")
    p_sync.add_argument("--criteria-id", dest="criteria_ids", action="append", default=[], help="Linked criterion ID.")
    p_sync.add_argument("--requires-runtime", action="store_true", default=False, help="Require runtime/visual QA.")
    p_sync.add_argument("--runtime-verified", action="store_true", default=False, help="Record runtime/visual QA.")
    p_sync.add_argument("--l5-verified", action="store_true", default=False, help="Record independent L5 sign-off.")
    p_sync.add_argument("--priority", choices=("P0", "P1", "P2"), default=None, help="Priority tier (P0, P1, P2; default P1).")
    p_sync.add_argument("--directive", dest="directives", action="append", default=[], help="Append persistent user directive.")
    p_sync.add_argument("--turn", dest="turn_index", type=int, default=None, help="Optional turn/run ordinal.")
    p_sync.add_argument(
        "--baseline-goal",
        "--prev-goal",
        dest="baseline_goal",
        type=Path,
        default=None,
        help="Prior goal.json snapshot.",
    )
    if for_cook_audit:
        p_sync.add_argument("--receipt-dir", type=Path, default=None)
        p_sync.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_chk = subparsers.add_parser(
        "check-backlog",
        parents=list(parents),
        help="Verify append-only request_ledger integrity, parallel multi-workstream wave coverage, and L5 closure.",
    )
    p_chk.add_argument("goal_path", type=Path, help="Path to goal.json.")
    p_chk.add_argument(
        "--baseline-goal",
        "--prev-goal",
        dest="baseline_goal",
        type=Path,
        default=None,
        help="Prior goal.json to detect dropped items.",
    )
    p_chk.add_argument("--task-graph", type=Path, default=None, help="Task graph JSON to check open item coverage.")
    p_chk.add_argument("--wave", type=Path, default=None, help="Delegation wave JSON to detect pivot starvation.")
    p_chk.add_argument("--require-complete", action="store_true", default=False, help="Require all items proven.")
    p_chk.add_argument("--require-verification-lane", action="store_true", default=False, help="Require >=1 QA/L5 agent in wave.")
    p_chk.add_argument("--require-runtime-verification", action="store_true", default=False, help="Reject smoke-only sign-off.")
    p_chk.add_argument("--check-evidence-paths", action="store_true", default=False, help="Verify >0B evidence files exist.")
    p_chk.add_argument("--cook-mode", action="store_true", default=False, help="Enforce active Cook Mode swarm floors.")
    if for_cook_audit:
        p_chk.add_argument("--receipt-dir", type=Path, default=None)
        p_chk.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)


def build_parser() -> argparse.ArgumentParser:
    """Build standalone CLI parser for backlog_guard."""
    parser = argparse.ArgumentParser(description="Append-only cumulative backlog guard CLI.")
    parser.add_argument("--json", action="store_true", default=False, help="Emit JSON output.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    register_backlog_subparsers(subparsers)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Standalone CLI entrypoint for backlog_guard."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.command in {"backlog-sync", "sync-backlog"}:
        res = sync_backlog(
            args.goal_path,
            adds=args.adds,
            reopens=args.reopens,
            proves=args.proves,
            cancels=args.cancels,
            cancel_evidence=args.cancel_evidence,
            evidence_paths=args.evidence_paths,
            depends_on=args.depends_on,
            criteria_ids=args.criteria_ids,
            requires_runtime=args.requires_runtime,
            runtime_verified=args.runtime_verified,
            l5_verified=args.l5_verified,
            turn_index=args.turn_index,
            baseline_goal_path=args.baseline_goal,
            priority=args.priority,
            directives=args.directives,
            subcommand=args.command,
        )
    else:
        res = check_backlog(
            args.goal_path,
            baseline_goal_source=args.baseline_goal,
            task_graph_source=args.task_graph,
            wave_source=args.wave,
            require_complete=args.require_complete,
            require_verification_lane=args.require_verification_lane,
            require_runtime_verification=args.require_runtime_verification,
            check_evidence_paths=args.check_evidence_paths,
            cook_mode=args.cook_mode,
        )
    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print(json.dumps(res))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
