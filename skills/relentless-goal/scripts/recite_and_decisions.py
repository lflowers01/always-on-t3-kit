#!/usr/bin/env python3
"""Tail-window goal state recitation (`recite-state`) and append-only decision log (`log-decision`).

Pure Python 3.10+ stdlib implementation designed for `cook_audit.py`:
  - `recite_state`: emits a compact `<= 100`-token plain-text recency-window summary of
    active objective, unproven criteria, write fence, and next gate from `goal.json`.
  - `log_decision`: append-only TSV logger (`timestamp_utc`, `phase`, `decision`,
    `rationale`, `evidence_path`, `outcome`) writing to `<goalDir>/decisions.tsv` with
    strict schema validation and header/row integrity checks.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import posixpath
import re
import sys
from typing import Any, Sequence

DECISIONS_TSV_COLUMNS: tuple[str, ...] = (
    "timestamp_utc",
    "phase",
    "decision",
    "rationale",
    "evidence_path",
    "outcome",
)
DECISIONS_TSV_HEADER = "\t".join(DECISIONS_TSV_COLUMNS)

VALID_PHASES = frozenset(
    {
        "L0",
        "L1",
        "L2",
        "L2.5",
        "L3",
        "L4",
        "L5",
        "init",
        "kickoff",
        "scout",
        "synthesis",
        "tournament",
        "remediation",
        "exhaustion",
        "stop-gate",
        "close-goal",
    }
)
WAVE_PHASE_RE = re.compile(r"^(?:R|W)\d+-L(?:0|1|2(?:\.5)?|3|4|5)$")
VALID_OUTCOMES = frozenset(
    {
        "kept",
        "reverted",
        "rejected",
        "retained",
        "pruned",
        "accepted",
        "deferred",
        "blocked",
    }
)
ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|\+00:00)$")
TOKEN_UNIT_RE = re.compile(r"[A-Za-z0-9_]+|[^\sA-Za-z0-9_]")


def is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    lexical_units = len(TOKEN_UNIT_RE.findall(text))
    dense_char_bound = math.ceil(len(text) / 2.8)
    return max(lexical_units, dense_char_bound)


def _clean_plain_line(raw: str) -> str:
    cleaned = raw.replace("\u2014", ", ").replace("\u2013", "-")
    cleaned = re.sub(r"[\r\n\t]+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _clip_chars(text: str, budget: int) -> str:
    if budget <= 0:
        return ""
    if len(text) <= budget:
        return text
    if budget <= 3:
        return text[:budget]
    return text[: budget - 3].rstrip() + "..."


def _extract_write_fence(goal: dict[str, Any], goal_dir: Path | None) -> str:
    allowed: list[str] = []
    locked: list[str] = []

    raw_wf = goal.get("write_fence")
    if isinstance(raw_wf, str) and raw_wf.strip():
        allowed.append(_clean_plain_line(raw_wf))
    elif isinstance(raw_wf, list):
        allowed.extend(str(x).strip() for x in raw_wf if isinstance(x, str) and x.strip())
    elif isinstance(raw_wf, dict):
        for k_allow in ("allow", "owned_writes", "create", "modify"):
            vals = raw_wf.get(k_allow, [])
            if isinstance(vals, list):
                allowed.extend(str(x).strip() for x in vals if isinstance(x, str) and x.strip())
        for k_lock in ("lock", "immutable_harness_files", "deny"):
            vals = raw_wf.get(k_lock, [])
            if isinstance(vals, list):
                locked.extend(str(x).strip() for x in vals if isinstance(x, str) and x.strip())

    raw_owned = goal.get("owned_writes", [])
    if isinstance(raw_owned, list):
        allowed.extend(str(x).strip() for x in raw_owned if isinstance(x, str) and x.strip())

    active_ops = goal.get("active_operations", [])
    if isinstance(active_ops, list):
        for op in active_ops:
            if isinstance(op, dict):
                op_writes = op.get("owned_writes", [])
                if isinstance(op_writes, list):
                    allowed.extend(str(x).strip() for x in op_writes if isinstance(x, str) and x.strip())

    raw_imm = goal.get("immutable_harness_files", [])
    if isinstance(raw_imm, list):
        locked.extend(str(x).strip() for x in raw_imm if isinstance(x, str) and x.strip())

    tg_rel = goal.get("task_graph_path")
    if isinstance(tg_rel, str) and tg_rel.strip() and goal_dir is not None and not locked:
        tg_path = Path(tg_rel) if Path(tg_rel).is_absolute() else (goal_dir / tg_rel)
        if tg_path.is_file():
            try:
                tg_obj = json.loads(tg_path.read_text(encoding="utf-8-sig"))
            except (OSError, json.JSONDecodeError):
                tg_obj = None
            if isinstance(tg_obj, dict) and isinstance(tg_obj.get("immutable_harness_files"), list):
                locked.extend(
                    str(x).strip() for x in tg_obj["immutable_harness_files"] if isinstance(x, str) and x.strip()
                )

    if not allowed and isinstance(goal.get("user_scope_boundary"), str) and goal["user_scope_boundary"].strip():
        allowed.append(_clean_plain_line(goal["user_scope_boundary"]))

    dedup_allow = list(dict.fromkeys(allowed))
    dedup_lock = list(dict.fromkeys(locked))

    parts: list[str] = []
    if dedup_allow:
        shown_a = ", ".join(dedup_allow[:3])
        if len(dedup_allow) > 3:
            shown_a += f", +{len(dedup_allow) - 3}"
        parts.append(f"allow=[{shown_a}]")
    else:
        scope = str(goal.get("scope_mode", "workspace")).strip() or "workspace"
        parts.append(f"scope={scope}")

    if dedup_lock:
        shown_l = ", ".join(dedup_lock[:2])
        if len(dedup_lock) > 2:
            shown_l += f", +{len(dedup_lock) - 2}"
        parts.append(f"lock=[{shown_l}]")

    return "; ".join(parts)


def _derive_next_gate(goal: dict[str, Any], unproven_ids: list[str]) -> str:
    next_act = goal.get("next_action")
    if isinstance(next_act, str) and next_act.strip():
        return _clean_plain_line(next_act)

    active_ops = goal.get("active_operations", [])
    if isinstance(active_ops, list) and len(active_ops) > 0:
        return f"harvest {len(active_ops)} active worker(s) before synthesis"

    if unproven_ids:
        return f"prove {', '.join(unproven_ids[:3])} with clean-room evidence"

    deep_opt = goal.get("deep_optimize")
    if isinstance(deep_opt, dict):
        sk = deep_opt.get("skeptic_pass")
        if not isinstance(sk, dict) or not sk.get("independent"):
            return "dispatch independent L5 skeptic_pass"
        defects = sk.get("unresolved_defects")
        if not (is_strict_int(defects) and defects == 0):
            return "remediate L5 unresolved_defects to 0"
        exh = deep_opt.get("exhaustion_audit")
        if isinstance(exh, dict):
            rem = exh.get("remaining_credible_improvements")
            if isinstance(rem, list) and len(rem) > 0:
                return f"execute exhaustion pass ({len(rem)} improvements left)"

    if str(goal.get("status", "")).strip() == "complete":
        return "complete (sticky cook_mode active)"
    return "run cook_audit.py stop-gate --require-complete"


def recite_state(
    goal_source: dict[str, Any] | Path | str,
    *,
    max_tokens: int = 100,
    step_count: int | None = None,
    out_path: Path | None = None,
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    diagnostics: list[dict[str, Any]] = []

    def add_error(code: str, message: str, **meta: Any) -> None:
        errors.append(f"[{code}] {message}")
        diagnostics.append({"severity": "error", "code": code, "message": message, **meta})

    if not is_strict_int(max_tokens) or max_tokens <= 0 or max_tokens > 100:
        add_error("INVALID_MAX_TOKENS", "'max_tokens' must be a strict non-bool integer in 1..100.")
    if step_count is not None and (not is_strict_int(step_count) or step_count < 0):
        add_error("INVALID_STEP_COUNT", "'step_count' must be a non-negative non-bool integer.")

    goal_dir: Path | None = None
    goal_data: Any = None
    if isinstance(goal_source, (Path, str)):
        g_path = Path(goal_source).resolve()
        goal_dir = g_path.parent
        if not g_path.is_file():
            add_error("MISSING_GOAL_JSON", f"Goal file does not exist: {g_path}")
        else:
            try:
                goal_data = json.loads(g_path.read_text(encoding="utf-8-sig"))
            except (OSError, json.JSONDecodeError) as exc:
                add_error("INVALID_GOAL_JSON", f"Failed to parse goal JSON {g_path}: {exc}")
    else:
        goal_data = goal_source

    if goal_data is not None and not isinstance(goal_data, dict):
        add_error("INVALID_GOAL_SCHEMA", "goal.json root must be a JSON object.")
        goal_data = None

    if isinstance(goal_data, dict):
        raw_obj = goal_data.get("objective")
        if not isinstance(raw_obj, str) or not raw_obj.strip():
            add_error("INVALID_GOAL_SCHEMA", "goal.json requires a non-empty string 'objective'.")
        raw_crit = goal_data.get("criteria", [])
        if not isinstance(raw_crit, list):
            add_error("INVALID_GOAL_SCHEMA", "goal.json 'criteria' must be a list.")

    if errors or not isinstance(goal_data, dict):
        return {
            "ok": False,
            "valid": False,
            "subcommand": "recite-state",
            "goal_id": None,
            "status": None,
            "recitation_text": "",
            "token_count": 0,
            "max_tokens": max_tokens if is_strict_int(max_tokens) else 100,
            "unproven_criteria_ids": [],
            "open_backlog_by_priority": {"P0": [], "P1": [], "P2": []},
            "open_backlog_ids": [],
            "user_directives": [],
            "write_fence": "",
            "next_gate": "",
            "errors": errors,
            "warnings": warnings,
            "diagnostics": diagnostics,
        }

    goal_id = _clean_plain_line(str(goal_data.get("id", "goal"))) or "goal"
    status = _clean_plain_line(str(goal_data.get("status", "active"))) or "active"
    objective = _clean_plain_line(goal_data["objective"])

    unproven_ids: list[str] = []
    unproven_tokens: list[str] = []
    criteria_list = goal_data.get("criteria", [])
    for idx, crit in enumerate(criteria_list):
        if not isinstance(crit, dict):
            continue
        cid = _clean_plain_line(str(crit.get("id", f"C{idx + 1}")))
        cst = _clean_plain_line(str(crit.get("status", "unverified")))
        if cst != "proven":
            unproven_ids.append(cid)
            unproven_tokens.append(f"{cid}({cst})")

    if unproven_tokens:
        shown_u = ", ".join(unproven_tokens[:4])
        if len(unproven_tokens) > 4:
            shown_u += f", +{len(unproven_tokens) - 4}"
        unproven_summary = shown_u
    elif criteria_list:
        unproven_summary = f"none ({len(criteria_list)} proven)"
    else:
        unproven_summary = "none declared"

    open_backlog_by_priority: dict[str, list[str]] = {"P0": [], "P1": [], "P2": []}
    raw_ledger = goal_data.get("request_ledger")
    if isinstance(raw_ledger, list):
        for l_it in raw_ledger:
            if not isinstance(l_it, dict):
                continue
            lst = str(l_it.get("status", "")).strip().lower()
            if lst not in {"pending", "in_progress", "reopened"}:
                continue
            lid = _clean_plain_line(str(l_it.get("id", "")))
            if not lid:
                continue
            lprio = str(l_it.get("priority", "P1") or "P1").strip().upper()
            if lprio not in open_backlog_by_priority:
                lprio = "P1"
            open_backlog_by_priority[lprio].append(lid)
    open_backlog_ids = (
        open_backlog_by_priority["P0"]
        + open_backlog_by_priority["P1"]
        + open_backlog_by_priority["P2"]
    )
    backlog_parts = [
        f"{tier}[{','.join(open_backlog_by_priority[tier][:4])}]"
        for tier in ("P0", "P1", "P2")
        if open_backlog_by_priority[tier]
    ]
    backlog_summary = " ".join(backlog_parts)

    user_directives_out: list[str] = []
    raw_dirs = goal_data.get("user_directives")
    if isinstance(raw_dirs, list):
        for d_it in raw_dirs:
            if isinstance(d_it, str) and d_it.strip():
                user_directives_out.append(_clean_plain_line(d_it))
            elif isinstance(d_it, dict):
                did = _clean_plain_line(str(d_it.get("id", "")))
                dtxt = _clean_plain_line(str(d_it.get("text", d_it.get("directive", ""))))
                if did and dtxt:
                    user_directives_out.append(f"{did}:{dtxt}")
                elif dtxt or did:
                    user_directives_out.append(dtxt or did)
    directives_summary = "; ".join(user_directives_out[:3])
    if len(user_directives_out) > 3:
        directives_summary += f" (+{len(user_directives_out) - 3})"

    write_fence = _extract_write_fence(goal_data, goal_dir)
    next_gate = _derive_next_gate(goal_data, unproven_ids)
    step_tag = f" step={step_count}" if step_count is not None else ""

    # Progressively tighten field lengths until conservative token count <= max_tokens
    budgets = [
        (96, 56, 60, 60),
        (72, 44, 48, 48),
        (52, 34, 36, 36),
        (36, 24, 26, 26),
        (22, 16, 18, 18),
        (12, 10, 10, 10),
    ]
    recitation = ""
    for obj_b, unp_b, wf_b, ng_b in budgets:
        cand_lines = [
            f"objective [{_clip_chars(goal_id, 18)}|{status}{step_tag}]: {_clip_chars(objective, obj_b)}",
            f"unproven: {_clip_chars(unproven_summary, unp_b)}",
            f"fence: {_clip_chars(write_fence, wf_b)}",
            f"next: {_clip_chars(next_gate, ng_b)}",
        ]
        if backlog_summary:
            cand_lines.append(f"backlog: {_clip_chars(backlog_summary, unp_b)}")
        if directives_summary:
            cand_lines.append(f"directives: {_clip_chars(directives_summary, wf_b)}")
        cand_text = "\n".join(cand_lines)
        recitation = cand_text
        if estimate_tokens(cand_text) <= max_tokens:
            break

    if estimate_tokens(recitation) > max_tokens:
        hard_char_cap = max(1, int(max_tokens * 2.5))
        recitation = _clip_chars(_clean_plain_line(recitation), hard_char_cap)
        while recitation and estimate_tokens(recitation) > max_tokens:
            recitation = recitation[:-1].rstrip()

    tok_cnt = estimate_tokens(recitation)
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(recitation + "\n", encoding="utf-8")

    return {
        "ok": True,
        "valid": True,
        "subcommand": "recite-state",
        "goal_id": goal_id,
        "status": status,
        "recitation_text": recitation,
        "token_count": tok_cnt,
        "max_tokens": max_tokens,
        "unproven_criteria_ids": unproven_ids,
        "open_backlog_by_priority": open_backlog_by_priority,
        "open_backlog_ids": open_backlog_ids,
        "user_directives": user_directives_out,
        "write_fence": write_fence,
        "next_gate": next_gate,
        "errors": errors,
        "warnings": warnings,
        "diagnostics": diagnostics,
    }


def _resolve_decisions_tsv_path(goal_or_dir: Path | str) -> Path:
    p = Path(goal_or_dir).resolve()
    if p.suffix.lower() == ".tsv":
        return p
    if p.suffix.lower() == ".json" or p.is_file():
        return p.parent / "decisions.tsv"
    return p / "decisions.tsv"


def _validate_utc_timestamp(ts: str) -> bool:
    if not ISO_UTC_RE.match(ts):
        return False
    iso_norm = ts[:-1] + "+00:00" if ts.endswith("Z") else ts
    try:
        datetime.fromisoformat(iso_norm)
        return True
    except ValueError:
        return False


def _validate_existing_tsv(tsv_path: Path) -> tuple[bool, str, int]:
    if not tsv_path.exists():
        return True, "", 0
    try:
        raw = tsv_path.read_text(encoding="utf-8")
    except OSError as exc:
        return False, f"Cannot read {tsv_path}: {exc}", 0
    if not raw:
        return True, "", 0

    lines = raw.splitlines()
    if lines[0] != DECISIONS_TSV_HEADER:
        return (
            False,
            f"Header mismatch in {tsv_path.name}: expected {DECISIONS_TSV_HEADER!r}, got {lines[0]!r}",
            0,
        )
    for line_idx, row in enumerate(lines[1:], start=2):
        cols = row.split("\t")
        if len(cols) != len(DECISIONS_TSV_COLUMNS):
            return (
                False,
                f"Row {line_idx} in {tsv_path.name} has {len(cols)} columns (expected {len(DECISIONS_TSV_COLUMNS)})",
                0,
            )
    return True, "", len(lines) - 1


def log_decision(
    goal_or_dir: Path | str,
    *,
    phase: Any,
    decision: Any,
    rationale: Any,
    evidence_path: Any,
    outcome: Any,
    timestamp_utc: str | None = None,
    require_evidence_exists: bool = False,
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    diagnostics: list[dict[str, Any]] = []

    def add_error(code: str, message: str, **meta: Any) -> None:
        errors.append(f"[{code}] {message}")
        diagnostics.append({"severity": "error", "code": code, "message": message, **meta})

    tsv_path = _resolve_decisions_tsv_path(goal_or_dir)
    goal_dir = tsv_path.parent

    if timestamp_utc is None:
        ts_val = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    elif not isinstance(timestamp_utc, str) or not _validate_utc_timestamp(timestamp_utc.strip()):
        add_error(
            "INVALID_DECISION_TIMESTAMP",
            f"Invalid UTC ISO-8601 timestamp: {timestamp_utc!r}.",
        )
        ts_val = ""
    else:
        ts_val = timestamp_utc.strip()

    if not isinstance(phase, str) or not phase.strip() or any(c in phase for c in ("\t", "\r", "\n", "\x00")):
        add_error("INVALID_DECISION_PHASE", f"Invalid empty or control-character phase: {phase!r}.")
        phase_val = ""
    else:
        phase_val = phase.strip()
        if phase_val not in VALID_PHASES and not WAVE_PHASE_RE.match(phase_val):
            add_error(
                "INVALID_DECISION_PHASE",
                f"Unsupported phase {phase_val!r}; expected L0..L5, R<n>-L<k>, or lifecycle phase.",
            )

    if not isinstance(decision, str) or not decision.strip() or "\x00" in decision:
        add_error("INVALID_DECISION_FIELD", "'decision' must be a non-empty string without NUL bytes.")
        dec_val = ""
    else:
        dec_val = _clean_plain_line(decision)

    if not isinstance(rationale, str) or not rationale.strip() or "\x00" in rationale:
        add_error("INVALID_DECISION_FIELD", "'rationale' must be a non-empty string without NUL bytes.")
        rat_val = ""
    else:
        rat_val = _clean_plain_line(rationale)

    if (
        not isinstance(evidence_path, str)
        or not evidence_path.strip()
        or any(c in evidence_path for c in ("\t", "\r", "\n", "\x00"))
    ):
        add_error("INVALID_EVIDENCE_PATH", f"Invalid 'evidence_path': {evidence_path!r}.")
        ev_val = ""
    else:
        raw_ev = evidence_path.strip().replace("\\", "/")
        ev_val = posixpath.normpath(raw_ev) if not Path(raw_ev).is_absolute() else raw_ev
        if require_evidence_exists:
            ev_abs = Path(ev_val) if Path(ev_val).is_absolute() else (goal_dir / ev_val)
            if not ev_abs.is_file() or ev_abs.stat().st_size == 0:
                add_error("MISSING_EVIDENCE_ARTIFACT", f"Evidence path missing or empty: {ev_abs}")

    if not isinstance(outcome, str) or outcome.strip().lower() not in VALID_OUTCOMES:
        add_error(
            "INVALID_DECISION_OUTCOME",
            f"Invalid outcome {outcome!r}; allowed={sorted(VALID_OUTCOMES)}.",
        )
        out_val = ""
    else:
        out_val = outcome.strip().lower()

    tsv_ok, tsv_err, prior_rows = _validate_existing_tsv(tsv_path)
    if not tsv_ok:
        add_error("CORRUPT_DECISIONS_TSV_SCHEMA", tsv_err)

    if errors:
        return {
            "ok": False,
            "valid": False,
            "subcommand": "log-decision",
            "tsv_path": str(tsv_path),
            "row_index": None,
            "record": None,
            "errors": errors,
            "warnings": warnings,
            "diagnostics": diagnostics,
        }

    record = {
        "timestamp_utc": ts_val,
        "phase": phase_val,
        "decision": dec_val,
        "rationale": rat_val,
        "evidence_path": ev_val,
        "outcome": out_val,
    }
    row_line = "\t".join(record[col] for col in DECISIONS_TSV_COLUMNS)
    tsv_path.parent.mkdir(parents=True, exist_ok=True)

    write_header = not tsv_path.exists() or tsv_path.stat().st_size == 0
    needs_leading_nl = False
    if not write_header:
        with tsv_path.open("rb") as fh:
            fh.seek(-1, 2)
            needs_leading_nl = fh.read(1) != b"\n"

    with tsv_path.open("a", encoding="utf-8", newline="\n") as fh:
        if write_header:
            fh.write(DECISIONS_TSV_HEADER + "\n")
        elif needs_leading_nl:
            fh.write("\n")
        fh.write(row_line + "\n")

    return {
        "ok": True,
        "valid": True,
        "subcommand": "log-decision",
        "tsv_path": str(tsv_path),
        "row_index": prior_rows + 1,
        "record": record,
        "errors": errors,
        "warnings": warnings,
        "diagnostics": diagnostics,
    }


def read_decisions(goal_or_dir: Path | str) -> list[dict[str, str]]:
    tsv_path = _resolve_decisions_tsv_path(goal_or_dir)
    ok, err, _ = _validate_existing_tsv(tsv_path)
    if not ok:
        raise ValueError(f"[CORRUPT_DECISIONS_TSV_SCHEMA] {err}")
    if not tsv_path.is_file() or tsv_path.stat().st_size == 0:
        return []
    lines = tsv_path.read_text(encoding="utf-8").splitlines()
    return [dict(zip(DECISIONS_TSV_COLUMNS, row.split("\t"))) for row in lines[1:]]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="recite_and_decisions.py",
        description="Recency-window state recitation and append-only decisions.tsv logger.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_rec = sub.add_parser("recite-state", help="Emit <=100-token plain-text state recitation.")
    p_rec.add_argument("goal_json", type=Path, help="Path to goal.json.")
    p_rec.add_argument("--step-count", type=int, default=None, help="Optional step counter.")
    p_rec.add_argument("--max-tokens", type=int, default=100, help="Max token ceiling (1..100).")
    p_rec.add_argument("--out", type=Path, default=None, help="Optional output file path.")
    p_rec.add_argument("--json", action="store_true", help="Emit JSON output.")

    p_log = sub.add_parser("log-decision", help="Append validated row to <goalDir>/decisions.tsv.")
    p_log.add_argument("goal_path", type=Path, help="Path to goal.json or goal directory.")
    p_log.add_argument("--phase", required=True, help="Workflow phase (e.g., L1, L2.5, L3, L5).")
    p_log.add_argument("--decision", required=True, help="Concise summary of decision.")
    p_log.add_argument("--rationale", required=True, help="Evidence-grounded rationale.")
    p_log.add_argument("--evidence", required=True, help="Evidence file path.")
    p_log.add_argument("--outcome", required=True, help="Outcome (kept|reverted|rejected|...).")
    p_log.add_argument("--timestamp-utc", default=None, help="Optional explicit ISO-8601 UTC timestamp.")
    p_log.add_argument("--require-evidence-exists", action="store_true", help="Require evidence file on disk.")
    p_log.add_argument("--json", action="store_true", help="Emit JSON output.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "recite-state":
        res = recite_state(
            args.goal_json,
            max_tokens=args.max_tokens,
            step_count=args.step_count,
            out_path=args.out,
        )
        if args.json:
            print(json.dumps(res, indent=2))
        elif res["ok"]:
            print(res["recitation_text"])
        else:
            for err in res["errors"]:
                print(f"ERROR: {err}", file=sys.stderr)
        return 0 if res["ok"] else 1

    res = log_decision(
        args.goal_path,
        phase=args.phase,
        decision=args.decision,
        rationale=args.rationale,
        evidence_path=args.evidence,
        outcome=args.outcome,
        timestamp_utc=args.timestamp_utc,
        require_evidence_exists=args.require_evidence_exists,
    )
    if args.json:
        print(json.dumps(res, indent=2))
    else:
        status = "PASS" if res["ok"] else "FAIL"
        print(f"[log-decision] {status} row={res['row_index']} path={res['tsv_path']}")
        for err in res["errors"]:
            print(f"  ERROR: {err}")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
