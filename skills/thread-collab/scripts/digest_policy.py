#!/usr/bin/env python3
"""Policy constants, sanitization, and classification helpers for sibling_digest."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

IN_CHUNK_SIZE = 500
MIN_LIMIT = 1
MAX_LIMIT = 1000
MIN_SNIPPET_CHARS = 0
MAX_SNIPPET_CHARS = 4000

ACTIVE_RUN_STATUSES = frozenset({"preparing", "queued", "starting", "running", "pending", "in_progress"})
TERMINAL_BLOCKED_RUN_STATUSES = frozenset(
    {
        "failed",
        "cancelled",
        "canceled",
        "interrupted",
        "rolled_back",
        "errored",
        "stopped",
        "killed",
    }
)
TERMINAL_SUB_STATUSES = TERMINAL_BLOCKED_RUN_STATUSES | frozenset({"completed", "idle"})
TERMINAL_RUNTIME_REQ_STATUSES = frozenset(
    {
        "resolved",
        "completed",
        "cancelled",
        "canceled",
        "expired",
        "rejected",
        "denied",
        "approved",
        "failed",
    }
)

DND_STRONG_RE = re.compile(
    r"(?:do[-_\s]*not[-_\s]*disturb|keep[-_\s]*open|no[-_\s]*settle|grill[-_\s]*me)",
    re.IGNORECASE,
)
DND_BARE_RE = re.compile(r"(?<![a-z0-9_-])dnd(?![a-z0-9_-])", re.IGNORECASE)
DRAG_RE = re.compile(r"\bdrag\b", re.IGNORECASE)
COURSE_CODE_RE = re.compile(
    r"\b(?:CHM|CHEM|MA|MATH|PHYS|ENG|ENGR|COM|CS|ECE|ME|STAT|BIOL|BIO|ENGL|ECON|PSY|SOC|HIST|POL|"
    r"IE|MSE|BME|CE|CHE|EE|ASTR|MGMT)\s*\d{3,4}[A-Z]?\b"
)
STUDY_RE = re.compile(
    r"\b(?:coursework|exams?|midterms?|final\s+exams?|finals|quiz(?:zes)?|homework|hw\s*\d+|"
    r"psets?|recitations?|syllabus|rubrics?|assignments?|lab\s+reports?|"
    r"study\s+(?:guide|tool|site|app|prep|plan|session|notes)|studying|tutor(?:ing)?|flashcards?)\b",
    re.IGNORECASE,
)
LECTURE_RE = re.compile(r"\blectures?\b", re.IGNORECASE)
LMS_RE = re.compile(
    r"\b(?:blackboard|moodle|canvas\s+(?:lms|course|assignment|quiz|exam|grade|homework|syllabus|module|submission)s?)\b",
    re.IGNORECASE,
)
DEV_TOOL_EXCLUSION_RE = re.compile(
    r"\b(?:userscript|auto[-_\s]?login|mcp|connector|cli|(?:web)?extensions?|scraper|sdk|transcoder|bot|daemon)\b",
    re.IGNORECASE,
)
PINNED_TITLE_RE = re.compile(r"^\s*(?:\[pinned\]|\U0001f4cc)", re.IGNORECASE)

CONTROL_BIDI_RE = re.compile(r"[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2060\u2066-\u2069\ufeff]")
COLLAB_OPEN_RE = re.compile(r"\[THREAD-COLLAB\]", re.IGNORECASE)
COLLAB_CLOSE_RE = re.compile(r"\[/THREAD-COLLAB\]", re.IGNORECASE)

_SECRET_KEY = r"[A-Za-z0-9_.-]*(?:api[_-]?keys?|secrets?|tokens?|passwords?|passwds?|credentials?|cookies?|session[_-]?ids?)"
_Q = "[\"']"
_DQ_VAL = r'"(?:\\.|[^"\\])*"'
_SQ_VAL = r"'(?:\\.|[^'\\])*'"
_DQ_TAIL = r'"(?:\\.|[^"\\])*\\?'
_SQ_TAIL = r"'(?:\\.|[^'\\])*\\?"
_ESC_DQ_VAL = r'\\"(?:\\\\\\"|\\\\|\\[^"\\]|[^"\\])*\\"'
_ESC_DQ_TAIL = r'\\"(?:\\\\\\"|\\\\|\\[^"\\]|[^"\\])*\\?'
SECRET_REDACT_RE = re.compile(
    r"(?:"
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|$)"
    + rf'|(?i:\\"{_SECRET_KEY}\\"\s*:\s*{_ESC_DQ_VAL})'
    + rf"|(?i:{_Q}{_SECRET_KEY}{_Q}\s*:\s*(?:{_DQ_VAL}|{_SQ_VAL}))"
    + r"|\bsk-[A-Za-z0-9_-]{16,}"
    r"|\bgh[pousr]_[A-Za-z0-9]{20,}"
    r"|\bgithub_pat_[A-Za-z0-9_]{20,}"
    r"|\bAIza[0-9A-Za-z_-]{20,}"
    r"|\bAGE-SECRET-KEY-1[0-9A-Z]{20,}"
    r"|\bAKIA[0-9A-Z]{16}\b"
    r"|\bglpat-[A-Za-z0-9_-]{16,}"
    r"|\bxox[baprs]-[A-Za-z0-9-]{10,}"
    r"|\bhf_[A-Za-z0-9]{20,}"
    r"|(?i:\bBearer\s+[A-Za-z0-9._~+/=-]{8,})"
    r"|(?i:\bBasic\s+[A-Za-z0-9+/=]{8,})"
    r"|(?i:\bAuthorization\s*:\s*(?:Token|ApiKey)\s+\S+)"
    r"|\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
    r"|(?<=://)[^\s/@:]*:[^\s/@]+(?=@)"
    r"|(?i:[?&#][A-Za-z0-9_.-]*(?:code|token|pairingCode|api[_-]?key|secret)=[^&\s#]+)"
    r"|(?i:\b(?:set-)?cookie\s*:\s*[^\r\n]+)"
    + rf"|(?i:\b{_SECRET_KEY}\s*[:=]\s*(?:{_DQ_VAL}|{_SQ_VAL}|\S+))"
    + r")"
)
TRUNCATED_SECRET_TAIL_RE = re.compile(
    r"(?:"
    r"-----BEGIN [A-Z0-9 ]*(?:PRIVATE KEY)?[^\n]*$"
    + rf'|(?i:\\"{_SECRET_KEY}\\"\s*:\s*{_ESC_DQ_TAIL}$)'
    + rf"|(?i:{_Q}{_SECRET_KEY}{_Q}\s*:\s*(?:{_DQ_TAIL}|{_SQ_TAIL})$)"
    + r"|\b(?:sk-|gh[pousr]_|github_pat_|AIza|AGE-SECRET-KEY-1|AKIA|glpat-|xox[baprs]-|hf_|eyJ)[A-Za-z0-9._~+/=-]*$"
    r"|(?i:\b(?:Bearer|Basic)\s+[A-Za-z0-9._~+/=-]*$)"
    r"|(?i:\bAuthorization\s*:\s*(?:Token|ApiKey)\s+\S*$)"
    r"|(?<=://)[^\s/@:]*:[^\s/@]*$"
    r"|(?i:[?&#][A-Za-z0-9_.-]*(?:code|token|pairingCode|api[_-]?key|secret)=[^&\s#]*$)"
    r"|(?i:\b(?:set-)?cookie\s*:\s*[^\r\n]*$)"
    + rf"|(?i:\b{_SECRET_KEY}\s*[:=]\s*(?:{_DQ_TAIL}|{_SQ_TAIL}|[\S]*)$)"
    + r")"
)


@dataclass(slots=True)
class ThreadRecord:
    thread_id: str
    project_id: str | None
    project_title: str | None
    workspace_root: str | None
    title: str
    branch: str | None
    worktree_path: str | None
    interaction_mode: str
    updated_at: str | None
    updated_epoch: float
    pinned: bool
    auto_settle_disabled: bool
    coursework_or_study: bool
    dnd_explicit: bool
    is_subagent: bool
    departed_handoff: bool
    is_self: bool
    archived: bool
    settled: bool
    snoozed: bool
    pending_human_v1: int
    snippet_suppressed: bool
    active_provider_thread_id: str | None = None


def _py_casefold(val: Any) -> str:
    return unicodedata.normalize("NFC", val).casefold() if isinstance(val, str) else ""


def _parse_json_dict(raw: str | None) -> dict[str, Any]:
    if not raw or not isinstance(raw, str):
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        return {}


def _parse_utc_datetime(val: Any) -> datetime | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        ts = float(val) / 1000.0 if abs(float(val)) > 1e12 else float(val)
        try:
            return datetime.fromtimestamp(ts, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    if not isinstance(val, str):
        return None
    s = val.strip()
    if not s:
        return None
    s = re.sub(r"[Zz]$", "+00:00", s)
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _parse_utc_epoch(val: Any) -> float:
    dt = _parse_utc_datetime(val)
    return dt.timestamp() if dt is not None else float("-inf")


def _is_currently_snoozed(snoozed_at: Any, snoozed_until: Any, now_utc: datetime) -> bool:
    if snoozed_until is not None:
        if not (isinstance(snoozed_until, str) and not snoozed_until.strip()):
            dt = _parse_utc_datetime(snoozed_until)
            if dt is not None:
                return dt > now_utc
            if bool(snoozed_until):
                return True
    return bool(snoozed_at)


def _is_settled(settled_override: Any, settled_at: Any, unsettled_at: Any) -> bool:
    override = settled_override.strip().lower() if isinstance(settled_override, str) else ""
    if override == "active":
        return False
    if override == "settled":
        return True
    settled_dt = _parse_utc_datetime(settled_at)
    unsettled_dt = _parse_utc_datetime(unsettled_at)
    if settled_dt is not None and unsettled_dt is not None:
        return settled_dt > unsettled_dt
    return bool(settled_at)


def _sanitize_text(val: str) -> str:
    cleaned = CONTROL_BIDI_RE.sub(" ", val)
    cleaned = COLLAB_OPEN_RE.sub("[THREAD-COLLAB-LITERAL]", cleaned)
    cleaned = COLLAB_CLOSE_RE.sub("[/THREAD-COLLAB-LITERAL]", cleaned)
    return cleaned


_SECRET_HINT_RE = re.compile(
    r"(?:-----BEGIN|://|api|secret|token|password|passwd|credential|cookie|session|"
    r"sk-|gh[pousr]_|github_pat_|AIza|AGE-SECRET-KEY-1|AKIA|glpat-|xox[baprs]-|hf_|eyJ|"
    r"bearer|basic|authorization|code=|pairingcode=)",
    re.IGNORECASE,
)


def _sanitize_field(val: str) -> str:
    if _SECRET_HINT_RE.search(val):
        val = SECRET_REDACT_RE.sub("[REDACTED]", val)
        val = TRUNCATED_SECRET_TAIL_RE.sub("[REDACTED]", val)
    return _sanitize_text(val)


def _sanitize_optional_field(val: Any) -> str | None:
    if val is None:
        return None
    return _sanitize_field(str(val))


def _clean_snippet(raw_text: str | None, max_chars: int) -> str:
    if not raw_text or max_chars <= 0:
        return ""
    compact = " ".join(_sanitize_field(raw_text).split())
    if not compact:
        return ""
    if len(compact) > max_chars:
        return compact[: max(0, max_chars - 1)].rstrip() + "\u2026"
    return compact


def _matches_dnd(text: str) -> bool:
    if DND_STRONG_RE.search(text):
        return True
    if DND_BARE_RE.search(text) and not DRAG_RE.search(text):
        return True
    return False


def _is_coursework_or_study_text(text: str) -> bool:
    if not text:
        return False
    return bool(
        STUDY_RE.search(text)
        or COURSE_CODE_RE.search(text)
        or (
            (LMS_RE.search(text) or LECTURE_RE.search(text))
            and not DEV_TOOL_EXCLUSION_RE.search(text)
        )
    )


def _detect_protection_flags(
    title: str,
    proj_title: str | None,
    payload: dict[str, Any],
    proj: dict[str, Any],
    row_pinned_at: Any,
) -> tuple[bool, bool, bool]:
    fields = (title, proj_title or "")
    coursework_or_study = any(_is_coursework_or_study_text(p) for p in fields)
    raw_tags = payload.get("tags")
    tag_dnd = isinstance(raw_tags, list) and any(
        isinstance(tag, str) and _matches_dnd(tag) for tag in raw_tags
    )
    dnd_explicit = bool(
        any(_matches_dnd(p) for p in fields) or tag_dnd or payload.get("doNotDisturb") is True
    )
    pinned = bool(
        row_pinned_at
        or proj.get("pinned_at")
        or proj.get("pinned")
        or PINNED_TITLE_RE.search(title)
        or (isinstance(proj_title, str) and PINNED_TITLE_RE.search(proj_title))
    )
    return coursework_or_study, dnd_explicit, pinned


def _is_subagent_thread(tid: str, payload: dict[str, Any], child_subagent_ids: set[str]) -> bool:
    if tid.startswith(("thread:subagent:", "thread:delegated-task:")) or tid in child_subagent_ids:
        return True
    lineage = payload.get("lineage") if isinstance(payload.get("lineage"), dict) else {}
    rel = payload.get("relationshipToParent") or lineage.get("relationshipToParent")
    if rel == "subagent":
        return True
    if (
        payload.get("sideChat")
        or payload.get("workflowStep")
        or lineage.get("sideChat")
        or lineage.get("workflowStep")
    ):
        return True
    delegated_from = payload.get("delegatedFrom") or lineage.get("delegatedFrom")
    if isinstance(delegated_from, dict) or (isinstance(delegated_from, str) and delegated_from.strip()):
        return True
    return False


def _is_departed_handoff(payload: dict[str, Any]) -> bool:
    handoff = payload.get("handoff")
    return isinstance(handoff, dict) and str(handoff.get("state") or "").strip().lower() == "departed"


def _pick_v2_or_v1(
    col_val: Any,
    payload: dict[str, Any],
    key: str,
    prev: dict[str, Any],
    prev_key: str,
) -> Any:
    if col_val is not None:
        return col_val
    if key in payload:
        return payload[key]
    return prev.get(prev_key)


def _select_latest_run(runs: list[dict[str, Any]]) -> dict[str, Any]:
    live_runs = [
        r
        for r in runs
        if not (
            str(r.get("status") or "").strip().lower() in ("cancelled", "canceled")
            and not (r.get("started_at") or r.get("payload_started_at"))
        )
    ]
    if not live_runs:
        return {"status": "idle", "completed_at": None, "started_at": None}
    head = live_runs[0]
    head_st = str(head.get("status") or "").strip().lower()
    if head_st == "queued":
        in_flight = ACTIVE_RUN_STATUSES - {"queued"}
        for candidate in live_runs[1:]:
            if str(candidate.get("status") or "").strip().lower() in in_flight:
                return candidate
        return head
    return head


def _count_pending_bg_tasks(payload: dict[str, Any]) -> tuple[int, int]:
    pbt = payload.get("pendingBackgroundTasks")
    if isinstance(pbt, (list, dict)):
        entries = pbt.values() if isinstance(pbt, dict) else pbt
        non_sub = 0
        sub = 0
        for item in entries:
            if (
                isinstance(item, dict)
                and str(item.get("kind") or "").strip().lower() == "subagent"
            ):
                sub += 1
            else:
                non_sub += 1
        return non_sub, sub
    if isinstance(pbt, int) and not isinstance(pbt, bool) and pbt > 0:
        return pbt, 0
    return 0, 0


def _build_digest_item(
    rec: ThreadRecord,
    lrun: dict[str, Any],
    r_subs: int,
    pending_runtime_req: int,
    pending_bg: int,
    blocked_wait: bool,
    subagent_bg: int = 0,
) -> dict[str, Any]:
    status = (str(lrun.get("status") or "idle")).strip().lower() or "idle"
    pending_human = rec.pending_human_v1 + pending_runtime_req
    effective_subs = r_subs + subagent_bg
    if status in ("completed", "idle") and (
        pending_human > 0 or pending_bg > 0 or blocked_wait or effective_subs > 0
    ):
        status = "waiting"

    human_or_reactive_wait = (
        pending_human > 0
        or rec.interaction_mode == "plan"
        or blocked_wait
        or pending_bg > 0
        or (status == "waiting" and effective_subs == 0)
    )

    guard_codes: list[str] = []
    if rec.is_subagent or rec.is_self or rec.departed_handoff:
        guard_codes.append("SELF_OR_SUBAGENT")
    if rec.coursework_or_study or rec.dnd_explicit:
        guard_codes.append("PROTECTED_STUDY_DND")
    if rec.pinned or rec.auto_settle_disabled:
        guard_codes.append("PROTECTED_PINNED")
    if rec.snoozed or rec.archived:
        guard_codes.append("SNOOZED_OR_ARCHIVED")
    if human_or_reactive_wait:
        guard_codes.append("HUMAN_OR_REACTIVE_WAIT")
    if status in TERMINAL_BLOCKED_RUN_STATUSES:
        guard_codes.append("TERMINAL_RUN_BLOCKED")
    if rec.settled:
        guard_codes.append("SETTLED_DORMANT")

    auto_send_allowed = not bool(guard_codes)
    if not auto_send_allowed:
        recommended_send_mode = "none"
    elif status in ACTIVE_RUN_STATUSES or effective_subs > 0:
        recommended_send_mode = "queue"
    else:
        recommended_send_mode = "auto"

    return {
        "thread_id": rec.thread_id,
        "title": rec.title,
        "project_id": rec.project_id,
        "project_title": rec.project_title,
        "workspace_root": rec.workspace_root,
        "branch": rec.branch,
        "worktree_path": rec.worktree_path,
        "status": status,
        "interaction_mode": rec.interaction_mode,
        "running_subagents": r_subs,
        "recommended_send_mode": recommended_send_mode,
        "updated_at": rec.updated_at,
        "protection": {
            "protected": bool(
                rec.coursework_or_study
                or rec.dnd_explicit
                or rec.pinned
                or rec.auto_settle_disabled
            ),
            "auto_send_allowed": auto_send_allowed,
            "pinned": rec.pinned,
            "do_not_disturb": bool(rec.dnd_explicit),
            "coursework_or_study": rec.coursework_or_study,
            "snoozed": rec.snoozed,
            "settled": rec.settled,
            "archived": rec.archived,
            "auto_settle_disabled": rec.auto_settle_disabled,
            "human_or_reactive_wait": human_or_reactive_wait,
            "is_subagent": rec.is_subagent,
            "departed_handoff": rec.departed_handoff,
            "snippet_suppressed": rec.snippet_suppressed,
            "guard_codes": guard_codes,
        },
        "snippet": "",
    }


def _normalize_now_utc(now_utc: datetime | None) -> datetime:
    if now_utc is None:
        return datetime.now(timezone.utc)
    if now_utc.tzinfo is None:
        return now_utc.replace(tzinfo=timezone.utc)
    return now_utc.astimezone(timezone.utc)


def _build_thread_record(
    tid: str,
    row: dict[str, Any],
    proj: dict[str, Any],
    *,
    raw_title: str,
    pinned: bool,
    coursework_or_study: bool,
    dnd_explicit: bool,
    is_subagent: bool,
    departed_handoff: bool,
    is_self: bool,
    archived: bool,
    settled: bool,
    snoozed: bool,
    snippet_suppressed: bool,
) -> ThreadRecord:
    updated_at = row.get("updated_at")
    return ThreadRecord(
        thread_id=tid,
        project_id=row.get("project_id"),
        project_title=_sanitize_optional_field(proj.get("title")),
        workspace_root=_sanitize_optional_field(proj.get("workspace_root")),
        title=_sanitize_field(raw_title),
        branch=_sanitize_optional_field(row.get("branch")),
        worktree_path=_sanitize_optional_field(row.get("worktree_path")),
        interaction_mode=(str(row.get("interaction_mode") or "default")).strip().lower() or "default",
        updated_at=updated_at,
        updated_epoch=_parse_utc_epoch(updated_at),
        pinned=pinned,
        auto_settle_disabled=bool(row.get("auto_settle_disabled_at")),
        coursework_or_study=coursework_or_study,
        dnd_explicit=dnd_explicit,
        is_subagent=is_subagent,
        departed_handoff=departed_handoff,
        is_self=is_self,
        archived=archived,
        settled=settled,
        snoozed=snoozed,
        pending_human_v1=(
            int(row.get("pending_approval_count") or 0)
            + int(row.get("pending_user_input_count") or 0)
            + (1 if row.get("has_actionable_proposed_plan") else 0)
        ),
        snippet_suppressed=snippet_suppressed,
        active_provider_thread_id=row.get("active_provider_thread_id"),
    )
