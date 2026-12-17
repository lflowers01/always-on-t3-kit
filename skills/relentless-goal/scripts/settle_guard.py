#!/usr/bin/env python3
"""Deterministic T3 Code + Emulated Antigravity settle-safety gate (v3.9).

Prevents premature t3_thread_organize(action='settle') calls on provider-native
subagents (thread:subagent:*), delegated tasks, and parent threads while
SQLite runs/provider_turns/subagents or connector HTTP/tool_call turns are live.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import sqlite3
import sys
import time
from typing import Any, Sequence
import urllib.error
import urllib.parse
import urllib.request

sys.dont_write_bytecode = True
# self-clean import-time __pycache__
import shutil as _zv_shutil
_zv_shutil.rmtree(Path(__file__).resolve().parent / "__pycache__", ignore_errors=True)

ACTIVE_LIFECYCLE_STATUSES: frozenset[str] = frozenset(
    {
        "running",
        "starting",
        "working",
        "in_progress",
        "active",
        "pending",
        "queued",
        "streaming",
    }
)

UUID_EXACT_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
AGY_INSTANCE_CID_RE = re.compile(
    r"provider-instance:(?:emulated_)?antigravity:([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})",
    re.IGNORECASE,
)
NATIVE_THREAD_CID_RE = re.compile(
    r"native-thread:([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})",
    re.IGNORECASE,
)
NATIVE_TURN_CID_RE = re.compile(
    r"^([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}):(?:turn|tool):",
    re.IGNORECASE,
)


def is_strict_int(value: Any) -> bool:
    """Return True iff value is an int and not a bool."""
    return isinstance(value, int) and not isinstance(value, bool)


def is_strict_number(value: Any) -> bool:
    """Return True iff value is a finite int or float and not a bool."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def default_state_db_path() -> Path:
    """Return the standard local T3 Code v2 SQLite path."""
    return Path.home() / ".t3" / "userdata" / "statev2.sqlite"


def parse_iso_epoch(raw_ts: Any) -> float | None:
    """Parse an ISO-8601 timestamp or numeric epoch into UTC epoch seconds."""
    if is_strict_number(raw_ts):
        val = float(raw_ts)
        return val if val > 0.0 else None
    if not isinstance(raw_ts, str):
        return None
    cleaned = raw_ts.strip()
    if not cleaned:
        return None
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _unquote_multi(raw_text: str, rounds: int = 3) -> str:
    cur = raw_text
    for _ in range(rounds):
        nxt = urllib.parse.unquote(cur)
        if nxt == cur:
            break
        cur = nxt
    return cur


def extract_antigravity_cids(raw_text: Any) -> list[str]:
    """Extract Antigravity conversation UUIDs from T3 node/provider identifiers."""
    if not isinstance(raw_text, str) or not raw_text.strip():
        return []
    decoded = _unquote_multi(raw_text.strip())
    found: list[str] = []
    for rx in (AGY_INSTANCE_CID_RE, NATIVE_THREAD_CID_RE, NATIVE_TURN_CID_RE):
        for m in rx.finditer(decoded):
            cid = m.group(1).lower()
            if cid not in found:
                found.append(cid)
    return found


def parse_json_dict(raw: Any) -> dict[str, Any]:
    """Safely decode a JSON object column or dict."""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            return {}
    return {}


def is_thread_marked_settled(payload: dict[str, Any]) -> tuple[bool, str | None]:
    """Determine effective settled state from orchestration_v2_projection_threads.payload_json."""
    override = payload.get("settledOverride")
    if override is False or (
        isinstance(override, str) and override.strip().lower() in {"false", "unsettled", "active"}
    ):
        return False, None
    if override is True or (
        isinstance(override, str) and override.strip().lower() in {"true", "settled"}
    ):
        s_at = payload.get("settledAt")
        return True, str(s_at).strip() if isinstance(s_at, str) and s_at.strip() else "settledOverride"
    settled_at = payload.get("settledAt")
    unsettled_at = payload.get("unsettledAt")
    has_s_at = isinstance(settled_at, str) and bool(settled_at.strip())
    has_u_at = isinstance(unsettled_at, str) and bool(unsettled_at.strip())
    if has_s_at and has_u_at:
        s_ep = parse_iso_epoch(settled_at)
        u_ep = parse_iso_epoch(unsettled_at)
        if s_ep is not None and u_ep is not None:
            if u_ep >= s_ep:
                return False, None
        elif str(unsettled_at).strip() >= str(settled_at).strip():
            return False, None
    elif has_u_at and not has_s_at:
        return False, None
    if has_s_at:
        return True, str(settled_at).strip()
    if payload.get("settled") is True:
        return True, "settled=true"
    return False, None


def fetch_connector_json(
    url: str,
    timeout_s: float = 3.5,
    retries: int = 1,
) -> tuple[dict[str, Any] | None, str | None]:
    """Fetch a JSON object from Emulated Antigravity (:48765/health or /inflight/<id>) with timeout retry."""
    eff_to = max(0.1, float(timeout_s)) if is_strict_number(timeout_s) else 3.5
    max_tries = max(1, int(retries) + 1) if is_strict_int(retries) else 2
    last_err = ""
    for attempt in range(max_tries):
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=eff_to) as resp:
                raw = resp.read(524288).decode("utf-8", errors="replace")
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed, None
            return None, f"Non-object JSON returned from {url}"
        except (OSError, urllib.error.URLError, ValueError) as exc:
            last_err = f"{type(exc).__name__}: {exc}"
            is_refused = isinstance(exc, ConnectionRefusedError) or (
                isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, ConnectionRefusedError)
            )
            if is_refused or attempt + 1 >= max_tries:
                return None, last_err
            time.sleep(0.15)
    return None, last_err


def load_json_or_fetch(
    source: Any,
    *,
    default_url: str | None = None,
    timeout_s: float = 3.5,
) -> tuple[dict[str, Any] | None, str | None]:
    """Load connector JSON from dict, inline JSON, file path, or HTTP URL."""
    if isinstance(source, dict):
        return source, None
    if isinstance(source, Path):
        if not source.is_file():
            return None, f"File not found: {source}"
        try:
            parsed = json.loads(source.read_text(encoding="utf-8-sig"))
            return (parsed, None) if isinstance(parsed, dict) else (None, "JSON root must be object")
        except (OSError, ValueError) as exc:
            return None, str(exc)
    if isinstance(source, str) and source.strip():
        s = source.strip()
        if s.startswith("{"):
            try:
                parsed = json.loads(s)
                return (parsed, None) if isinstance(parsed, dict) else (None, "JSON root must be object")
            except ValueError as exc:
                return None, str(exc)
        if s.startswith(("http://", "https://")):
            return fetch_connector_json(s, timeout_s=timeout_s)
        cand = Path(s)
        if cand.is_file():
            try:
                parsed = json.loads(cand.read_text(encoding="utf-8-sig"))
                return (parsed, None) if isinstance(parsed, dict) else (None, "JSON root must be object")
            except (OSError, ValueError) as exc:
                return None, str(exc)
        return None, f"Unrecognized connector source: {s}"
    if default_url:
        return fetch_connector_json(default_url, timeout_s=timeout_s)
    return None, None


def query_sqlite_snapshot(db_path: Path) -> tuple[dict[str, Any] | None, str | None]:
    """Read-only query of T3 v2 projection tables via short-lived URI mode=ro connection."""
    if not db_path.is_file():
        return None, f"SQLite database not found: {db_path}"
    uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
    try:
        con = sqlite3.connect(uri, uri=True, timeout=3.0)
    except sqlite3.Error as exc:
        return None, f"sqlite3 connect error: {exc}"
    try:
        cur = con.cursor()
        tables = {
            r[0]
            for r in cur.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        snap: dict[str, Any] = {
            "threads": {},
            "runs_by_thread": {},
            "pturns_by_thread": {},
            "pthreads_by_thread": {},
            "subagents_by_parent": {},
            "subagents_by_child": {},
            "requests_by_thread": {},
        }
        if "orchestration_v2_projection_threads" in tables:
            for tid, title, act_ptid, pjson in cur.execute(
                "SELECT thread_id, title, active_provider_thread_id, payload_json "
                "FROM orchestration_v2_projection_threads WHERE deleted_at IS NULL"
            ).fetchall():
                if isinstance(tid, str) and tid:
                    snap["threads"][tid] = {
                        "thread_id": tid,
                        "title": title,
                        "active_provider_thread_id": act_ptid,
                        "payload": parse_json_dict(pjson),
                    }
        if "orchestration_v2_projection_runs" in tables:
            for run_id, tid, status, req_at, comp_at in cur.execute(
                "SELECT run_id, thread_id, status, requested_at, completed_at "
                "FROM orchestration_v2_projection_runs"
            ).fetchall():
                if isinstance(tid, str) and tid:
                    snap["runs_by_thread"].setdefault(tid, []).append(
                        {
                            "run_id": run_id,
                            "status": str(status or "").strip().lower(),
                            "requested_at": req_at,
                            "completed_at": comp_at,
                        }
                    )
        if "orchestration_v2_projection_provider_threads" in tables:
            for ptid, tid, pstatus, pjson in cur.execute(
                "SELECT provider_thread_id, thread_id, status, payload_json "
                "FROM orchestration_v2_projection_provider_threads"
            ).fetchall():
                if isinstance(tid, str) and tid:
                    snap["pthreads_by_thread"].setdefault(tid, []).append(
                        {
                            "provider_thread_id": ptid,
                            "status": str(pstatus or "").strip().lower(),
                            "payload": parse_json_dict(pjson),
                        }
                    )
        if "orchestration_v2_projection_provider_turns" in tables:
            for pturn_id, tid, ptid, pstatus, st_at, comp_at, pjson in cur.execute(
                "SELECT provider_turn_id, thread_id, provider_thread_id, status, "
                "started_at, completed_at, payload_json "
                "FROM orchestration_v2_projection_provider_turns"
            ).fetchall():
                if isinstance(tid, str) and tid:
                    snap["pturns_by_thread"].setdefault(tid, []).append(
                        {
                            "provider_turn_id": pturn_id,
                            "provider_thread_id": ptid,
                            "status": str(pstatus or "").strip().lower(),
                            "started_at": st_at,
                            "completed_at": comp_at,
                            "payload": parse_json_dict(pjson),
                        }
                    )
        if "orchestration_v2_projection_subagents" in tables:
            for sub_id, tid, child_tid, ptid, sstatus, st_at, comp_at in cur.execute(
                "SELECT subagent_id, thread_id, child_thread_id, provider_thread_id, "
                "status, started_at, completed_at "
                "FROM orchestration_v2_projection_subagents"
            ).fetchall():
                rec = {
                    "subagent_id": sub_id,
                    "thread_id": tid,
                    "child_thread_id": child_tid,
                    "provider_thread_id": ptid,
                    "status": str(sstatus or "").strip().lower(),
                    "started_at": st_at,
                    "completed_at": comp_at,
                }
                if isinstance(tid, str) and tid:
                    snap["subagents_by_parent"].setdefault(tid, []).append(rec)
                if isinstance(child_tid, str) and child_tid:
                    snap["subagents_by_child"].setdefault(child_tid, []).append(rec)
                if isinstance(sub_id, str) and sub_id:
                    snap["subagents_by_child"].setdefault(sub_id, []).append(rec)
        if "orchestration_v2_projection_runtime_requests" in tables:
            for req_id, tid, rstatus, res_at in cur.execute(
                "SELECT runtime_request_id, thread_id, status, resolved_at "
                "FROM orchestration_v2_projection_runtime_requests"
            ).fetchall():
                if isinstance(tid, str) and tid:
                    snap["requests_by_thread"].setdefault(tid, []).append(
                        {
                            "runtime_request_id": req_id,
                            "status": str(rstatus or "").strip().lower(),
                            "resolved_at": res_at,
                        }
                    )
        return snap, None
    except sqlite3.Error as exc:
        return None, f"sqlite3 query error: {exc}"
    finally:
        con.close()

def _collect_thread_cids(
    tid: str,
    snap: dict[str, Any] | None,
    explicit_cids: Sequence[str] = (),
) -> list[str]:
    cids: list[str] = []

    def _add(cand: str) -> None:
        low = cand.strip().lower()
        if UUID_EXACT_RE.match(low) and low not in cids:
            cids.append(low)

    for ec in explicit_cids:
        if isinstance(ec, str):
            _add(ec)
    for c in extract_antigravity_cids(tid):
        _add(c)
    if snap is None:
        if UUID_EXACT_RE.match(tid.strip()):
            _add(tid)
        return cids

    t_row = snap.get("threads", {}).get(tid)
    if isinstance(t_row, dict):
        for c in extract_antigravity_cids(t_row.get("active_provider_thread_id")):
            _add(c)
    for pt in snap.get("pthreads_by_thread", {}).get(tid, ()):
        for c in extract_antigravity_cids(pt.get("provider_thread_id")):
            _add(c)
        nref = pt.get("payload", {}).get("nativeThreadRef")
        if isinstance(nref, dict) and isinstance(nref.get("nativeId"), str):
            _add(nref["nativeId"])
    for pturn in snap.get("pturns_by_thread", {}).get(tid, ()):
        for c in extract_antigravity_cids(pturn.get("provider_thread_id")):
            _add(c)
        ntref = pturn.get("payload", {}).get("nativeTurnRef")
        if isinstance(ntref, dict) and isinstance(ntref.get("nativeId"), str):
            raw_nid = ntref["nativeId"].split(":", 1)[0]
            _add(raw_nid)
    for bucket in ("subagents_by_parent", "subagents_by_child"):
        for srec in snap.get(bucket, {}).get(tid, ()):
            for c in extract_antigravity_cids(srec.get("subagent_id")):
                _add(c)
            for c in extract_antigravity_cids(srec.get("provider_thread_id")):
                _add(c)
    if UUID_EXACT_RE.match(tid.strip()) and tid not in snap.get("threads", {}):
        _add(tid)
    return cids


def _evaluate_single_thread(
    tid: str,
    *,
    snap: dict[str, Any] | None,
    health_obj: dict[str, Any] | None,
    inflight_map: dict[str, dict[str, Any]],
    explicit_cids: Sequence[str] = (),
    explicit_tags: Sequence[str] = (),
    tool_call_ttl_s: float = 600.0,
    quiescence_s: float = 5.0,
    now_ts: float,
) -> dict[str, Any]:
    violations: list[dict[str, str]] = []
    codes: list[str] = []
    latest_comp_ep: float | None = None

    def _flag(code: str, message: str) -> None:
        if code not in codes:
            codes.append(code)
        violations.append({"code": code, "thread_id": tid, "message": f"{code} {message}"})

    def _track_comp(raw_val: Any) -> None:
        nonlocal latest_comp_ep
        ep = parse_iso_epoch(raw_val)
        if ep is not None and (latest_comp_ep is None or ep > latest_comp_ep):
            latest_comp_ep = ep

    is_native_sub = tid.startswith("thread:subagent:")
    if snap is not None:
        child_subs = snap.get("subagents_by_child", {}).get(tid, [])
        parent_subs = snap.get("subagents_by_parent", {}).get(tid, [])
        runs = snap.get("runs_by_thread", {}).get(tid, [])
        pturns = snap.get("pturns_by_thread", {}).get(tid, [])
        pthreads = snap.get("pthreads_by_thread", {}).get(tid, [])
        reqs = snap.get("requests_by_thread", {}).get(tid, [])

        if is_native_sub:
            if len(child_subs) == 0:
                _flag(
                    "[UNVERIFIED_NATIVE_SUBAGENT_SETTLE]",
                    f"Native subagent {tid!r} has zero subagent projection rows; never settle on status=='idle' alone.",
                )
            else:
                open_native = [
                    s for s in child_subs
                    if not s.get("completed_at") or s.get("status") in ACTIVE_LIFECYCLE_STATUSES
                ]
                for s in child_subs:
                    _track_comp(s.get("completed_at"))
                if open_native:
                    _flag(
                        "[NATIVE_SUBAGENT_IDLE_ILLUSION]",
                        f"Native subagent {tid!r} reports 0 runs / idle provider_thread while {len(open_native)} subagent projection row(s) have completed_at=NULL or active status.",
                    )

        for s in [*child_subs, *parent_subs]:
            _track_comp(s.get("completed_at"))
            if not s.get("completed_at") or s.get("status") in ACTIVE_LIFECYCLE_STATUSES:
                _flag(
                    "[OPEN_SUBAGENT_PROJECTION]",
                    f"Thread {tid!r} has unfinished subagent projection {s.get('child_thread_id') or s.get('subagent_id')!r} (status={s.get('status')!r}, completed_at={s.get('completed_at')!r}).",
                )

        for r in runs:
            _track_comp(r.get("completed_at"))
            if not r.get("completed_at") or r.get("status") in ACTIVE_LIFECYCLE_STATUSES:
                _flag(
                    "[OPEN_THREAD_RUN]",
                    f"Thread {tid!r} has active/uncompleted run {r.get('run_id')!r} (status={r.get('status')!r}).",
                )

        for pt in pturns:
            _track_comp(pt.get("completed_at"))
            if not pt.get("completed_at") or pt.get("status") in ACTIVE_LIFECYCLE_STATUSES:
                _flag(
                    "[OPEN_PROVIDER_TURN]",
                    f"Thread {tid!r} has open provider turn {pt.get('provider_turn_id')!r} (status={pt.get('status')!r}).",
                )

        for pth in pthreads:
            if pth.get("status") in ACTIVE_LIFECYCLE_STATUSES:
                _flag(
                    "[ACTIVE_PROVIDER_THREAD]",
                    f"Thread {tid!r} has active provider_thread {pth.get('provider_thread_id')!r} (status={pth.get('status')!r}).",
                )

        for rq in reqs:
            if not rq.get("resolved_at") or rq.get("status") in ACTIVE_LIFECYCLE_STATUSES:
                _flag(
                    "[OPEN_RUNTIME_REQUEST]",
                    f"Thread {tid!r} has unresolved runtime request {rq.get('runtime_request_id')!r}.",
                )
    elif is_native_sub and not explicit_cids and not explicit_tags:
        _flag(
            "[UNVERIFIED_NATIVE_SUBAGENT_SETTLE]",
            f"Cannot verify native subagent {tid!r} without SQLite snapshot or explicit cid/shim_tag telemetry.",
        )

    cids = _collect_thread_cids(tid, snap, explicit_cids)
    tags: list[str] = [t.strip() for t in explicit_tags if isinstance(t, str) and t.strip()]

    inflight_convs: dict[str, dict[str, Any]] = {}
    recent_convs: dict[str, dict[str, Any]] = {}
    inflight_tags: dict[str, Any] = {}
    tag_convs: dict[str, list[str]] = {}

    if isinstance(health_obj, dict):
        raw_ic = health_obj.get("inflight_conversations")
        if isinstance(raw_ic, dict):
            for k, v in raw_ic.items():
                if isinstance(k, str) and isinstance(v, dict):
                    inflight_convs[k.strip().lower()] = v
        raw_rc = health_obj.get("recent_conversations")
        if isinstance(raw_rc, dict):
            for k, v in raw_rc.items():
                if isinstance(k, str) and isinstance(v, dict):
                    recent_convs[k.strip().lower()] = v
        if isinstance(health_obj.get("inflight_tags"), dict):
            inflight_tags = health_obj["inflight_tags"]
        raw_tc = health_obj.get("tag_conversations")
        if isinstance(raw_tc, dict):
            for tk, tv in raw_tc.items():
                if isinstance(tk, str) and isinstance(tv, list):
                    norm_list = [str(x).strip().lower() for x in tv if isinstance(x, str)]
                    tag_convs[tk.strip()] = norm_list
                    if any(c in norm_list for c in cids) and tk.strip() not in tags:
                        tags.append(tk.strip())

    for cid in list(cids):
        for cmap in (inflight_convs, recent_convs, inflight_map):
            rec = cmap.get(cid)
            if isinstance(rec, dict) and isinstance(rec.get("tag"), str) and rec["tag"].strip():
                t_val = rec["tag"].strip()
                if t_val not in tags:
                    tags.append(t_val)

    for tag in list(tags):
        for sib_cid in tag_convs.get(tag, ()):
            if sib_cid not in cids:
                cids.append(sib_cid)

    for cid in cids:
        for rec_src in (inflight_convs.get(cid), recent_convs.get(cid), inflight_map.get(cid)):
            if not isinstance(rec_src, dict):
                continue
            busy_v = rec_src.get("busy", 0)
            stop_k = str(rec_src.get("last_stop_kind", "") or "").strip().lower()
            last_act = parse_iso_epoch(rec_src.get("last_activity_ts", rec_src.get("since")))
            if busy_v is True or (is_strict_number(busy_v) and float(busy_v) > 0) or stop_k == "streaming":
                _flag(
                    "[CONNECTOR_STREAM_INFLIGHT]",
                    f"Conversation {cid} for {tid!r} is actively streaming on connector (busy={busy_v!r}, last_stop_kind={stop_k!r}).",
                )
            elif stop_k == "tool_call":
                age = (now_ts - last_act) if last_act is not None else 0.0
                if last_act is None or (0.0 <= age < float(tool_call_ttl_s)):
                    _flag(
                        "[CONNECTOR_INTERSTEP_TOOL_CALL_ACTIVE]",
                        f"Conversation {cid} for {tid!r} ended last HTTP step with tool_call ({age:.1f}s ago < {tool_call_ttl_s:.0f}s TTL); local tool execution is still active.",
                    )
            elif quiescence_s > 0.0 and last_act is not None and 0.0 <= (now_ts - last_act) < float(quiescence_s):
                _flag(
                    "[SETTLE_QUIESCENCE_WINDOW]",
                    f"Conversation {cid} for {tid!r} finished {now_ts - last_act:.2f}s ago (< {quiescence_s:.1f}s quiescence window).",
                )

    for tag in tags:
        tag_cnt = inflight_tags.get(tag, 0)
        tag_rec = inflight_map.get(tag, {})
        t_busy = tag_rec.get("busy", 0) if isinstance(tag_rec, dict) else 0
        t_tbusy = tag_rec.get("tag_busy", 0) if isinstance(tag_rec, dict) else 0
        tag_stop_k = str(tag_rec.get("last_stop_kind", "") or "").strip().lower() if isinstance(tag_rec, dict) else ""
        if (
            tag_cnt is True
            or t_busy is True
            or t_tbusy is True
            or (is_strict_number(tag_cnt) and float(tag_cnt) > 0)
            or (is_strict_number(t_busy) and float(t_busy) > 0)
            or (is_strict_number(t_tbusy) and float(t_tbusy) > 0)
            or tag_stop_k == "streaming"
        ):
            _flag(
                "[CONNECTOR_TAG_INFLIGHT]",
                f"ACP shim tag {tag!r} for {tid!r} still has active connector requests (inflight={tag_cnt!r}, busy={t_busy!r}, last_stop_kind={tag_stop_k!r}).",
            )
        if isinstance(tag_rec, dict) and str(tag_rec.get("last_stop_kind", "")).strip().lower() == "tool_call":
            t_act = parse_iso_epoch(tag_rec.get("last_activity_ts"))
            age = (now_ts - t_act) if t_act is not None else 0.0
            if t_act is None or (0.0 <= age < float(tool_call_ttl_s)):
                _flag(
                    "[CONNECTOR_INTERSTEP_TOOL_CALL_ACTIVE]",
                    f"ACP shim tag {tag!r} for {tid!r} is in inter-step tool_call window ({age:.1f}s ago).",
                )

    if quiescence_s > 0.0 and latest_comp_ep is not None and 0.0 <= (now_ts - latest_comp_ep) < float(quiescence_s):
        _flag(
            "[SETTLE_QUIESCENCE_WINDOW]",
            f"Thread {tid!r} completed {now_ts - latest_comp_ep:.2f}s ago (< {quiescence_s:.1f}s quiescence window).",
        )

    return {
        "thread_id": tid,
        "safe_to_settle": len(violations) == 0,
        "cids": cids,
        "tags": tags,
        "violations": violations,
        "codes": codes,
    }

def _resolve_sources(
    *,
    state_db: Path | str | None,
    sqlite_snapshot: dict[str, Any] | None,
    health_source: Any,
    health_url: str = "http://127.0.0.1:48765/health",
    probe_live_connector: bool = True,
    require_connector: bool = False,
    inflight_payloads: dict[str, dict[str, Any]] | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, dict[str, dict[str, Any]], list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    snap: dict[str, Any] | None = sqlite_snapshot

    if snap is None:
        if state_db is not None:
            db_p = Path(state_db)
            snap, db_err = query_sqlite_snapshot(db_p)
            if db_err is not None:
                errors.append(f"[STATE_DB_UNAVAILABLE] {db_err}")
        else:
            def_db = default_state_db_path()
            if def_db.is_file():
                snap, db_err = query_sqlite_snapshot(def_db)
                if db_err is not None:
                    warnings.append(f"[STATE_DB_WARNING] {db_err}")

    health_obj: dict[str, Any] | None = None
    if health_source is not None:
        health_obj, h_err = load_json_or_fetch(health_source)
        if h_err is not None:
            errors.append(f"[CONNECTOR_HEALTH_INVALID] {h_err}")
    elif probe_live_connector and health_url:
        health_obj, h_err = fetch_connector_json(health_url, timeout_s=3.5, retries=1)
        if h_err is not None:
            if require_connector:
                errors.append(f"[CONNECTOR_REQUIRED_UNAVAILABLE] {h_err}")
            else:
                warnings.append(f"[CONNECTOR_UNREACHABLE] {h_err}")
    elif require_connector:
        errors.append("[CONNECTOR_REQUIRED_UNAVAILABLE] Connector health required but disabled.")

    if isinstance(health_obj, dict) and "inflight_conversations" not in health_obj and "recent_conversations" not in health_obj:
        leg_msg = f"[CONNECTOR_TELEMETRY_LEGACY] Connector /health (version={health_obj.get('version')!r}) lacks v0.8.0-beta inflight_conversations/recent_conversations maps."
        if require_connector:
            errors.append(leg_msg)
        else:
            warnings.append(leg_msg)

    norm_inflight: dict[str, dict[str, Any]] = {}
    if isinstance(inflight_payloads, dict):
        for k, v in inflight_payloads.items():
            if isinstance(k, str) and isinstance(v, dict):
                norm_inflight[k.strip().lower()] = v
                norm_inflight[k.strip()] = v

    return snap, health_obj, norm_inflight, errors, warnings


def check_settle_safety(
    thread_ids: Sequence[str],
    *,
    state_db: Path | str | None = None,
    sqlite_snapshot: dict[str, Any] | None = None,
    health_source: Any = None,
    health_url: str = "http://127.0.0.1:48765/health",
    probe_live_connector: bool = True,
    require_connector: bool = False,
    inflight_payloads: dict[str, dict[str, Any]] | None = None,
    cids: Sequence[str] = (),
    tags: Sequence[str] = (),
    tool_call_ttl_s: float = 600.0,
    quiescence_s: float = 5.0,
    now_epoch: float | None = None,
) -> dict[str, Any]:
    """Verify that every target thread/subagent is quiescent before t3_thread_organize(action='settle')."""
    cleaned_ids = [t.strip() for t in thread_ids if isinstance(t, str) and t.strip()]
    if not cleaned_ids:
        msg = "[MISSING_THREAD_IDS] At least one non-empty thread_id is required for check-settle."
        return {
            "ok": False,
            "valid": False,
            "passed": False,
            "command": "check-settle",
            "subcommand": "check-settle",
            "safe_to_settle": False,
            "checked_count": 0,
            "threads": [],
            "violations": [{"code": "[MISSING_THREAD_IDS]", "message": msg}],
            "violation_codes": ["[MISSING_THREAD_IDS]"],
            "errors": [msg],
            "warnings": [],
        }

    if not is_strict_number(tool_call_ttl_s) or float(tool_call_ttl_s) < 0.0:
        msg = f"[INVALID_TOOL_CALL_TTL] tool_call_ttl_s must be >= 0 (got {tool_call_ttl_s!r})."
        return {
            "ok": False,
            "valid": False,
            "passed": False,
            "command": "check-settle",
            "subcommand": "check-settle",
            "safe_to_settle": False,
            "checked_count": 0,
            "threads": [],
            "violations": [{"code": "[INVALID_TOOL_CALL_TTL]", "message": msg}],
            "violation_codes": ["[INVALID_TOOL_CALL_TTL]"],
            "errors": [msg],
            "warnings": [],
        }

    if not is_strict_number(quiescence_s) or float(quiescence_s) < 0.0:
        msg = f"[INVALID_QUIESCENCE_WINDOW] quiescence_s must be >= 0 (got {quiescence_s!r})."
        return {
            "ok": False,
            "valid": False,
            "passed": False,
            "command": "check-settle",
            "subcommand": "check-settle",
            "safe_to_settle": False,
            "checked_count": 0,
            "threads": [],
            "violations": [{"code": "[INVALID_QUIESCENCE_WINDOW]", "message": msg}],
            "violation_codes": ["[INVALID_QUIESCENCE_WINDOW]"],
            "errors": [msg],
            "warnings": [],
        }

    snap, health_obj, norm_inflight, errors, warnings = _resolve_sources(
        state_db=state_db,
        sqlite_snapshot=sqlite_snapshot,
        health_source=health_source,
        health_url=health_url,
        probe_live_connector=probe_live_connector,
        require_connector=require_connector,
        inflight_payloads=inflight_payloads,
    )
    if snap is None and health_obj is None and not norm_inflight and not errors:
        errors.append(
            "[SETTLE_SOURCE_UNAVAILABLE] Neither statev2.sqlite nor connector /health telemetry was available."
        )

    now_ts = float(now_epoch) if is_strict_number(now_epoch) else time.time()
    thread_reports: list[dict[str, Any]] = []
    all_violations: list[dict[str, Any]] = []
    unique_codes: list[str] = []
    for e_pre in errors:
        m_c = re.match(r"^(\[[A-Z0-9_]+\])", e_pre)
        if m_c:
            c_tok = m_c.group(1)
            all_violations.append({"code": c_tok, "message": e_pre})
            if c_tok not in unique_codes:
                unique_codes.append(c_tok)

    for tid in cleaned_ids:
        ev = _evaluate_single_thread(
            tid,
            snap=snap,
            health_obj=health_obj,
            inflight_map=norm_inflight,
            explicit_cids=cids,
            explicit_tags=tags,
            tool_call_ttl_s=float(tool_call_ttl_s),
            quiescence_s=float(quiescence_s),
            now_ts=now_ts,
        )
        thread_reports.append(ev)
        for v in ev["violations"]:
            all_violations.append(v)
            errors.append(v["message"])
            if v["code"] not in unique_codes:
                unique_codes.append(v["code"])

    ok = len(errors) == 0
    return {
        "ok": ok,
        "valid": ok,
        "passed": ok,
        "command": "check-settle",
        "subcommand": "check-settle",
        "safe_to_settle": ok,
        "checked_count": len(thread_reports),
        "threads": thread_reports,
        "violations": all_violations,
        "violation_codes": unique_codes,
        "errors": errors,
        "warnings": warnings,
    }


def audit_settled_threads(
    *,
    state_db: Path | str | None = None,
    sqlite_snapshot: dict[str, Any] | None = None,
    health_source: Any = None,
    health_url: str = "http://127.0.0.1:48765/health",
    probe_live_connector: bool = True,
    require_connector: bool = False,
    inflight_payloads: dict[str, dict[str, Any]] | None = None,
    tool_call_ttl_s: float = 600.0,
    now_epoch: float | None = None,
) -> dict[str, Any]:
    """Audit all settled T3 threads for active runs, turns, subagents, or connector activity."""
    if not is_strict_number(tool_call_ttl_s) or float(tool_call_ttl_s) < 0.0:
        msg = f"[INVALID_TOOL_CALL_TTL] tool_call_ttl_s must be >= 0 (got {tool_call_ttl_s!r})."
        return {
            "ok": False,
            "valid": False,
            "passed": False,
            "command": "audit-settled",
            "subcommand": "audit-settled",
            "total_threads": 0,
            "settled_count": 0,
            "settled_while_thinking_count": 0,
            "settled_while_thinking": [],
            "unsettle_thread_ids": [],
            "idle_illusion_count": 0,
            "idle_illusion_threads": [],
            "violations": [{"code": "[INVALID_TOOL_CALL_TTL]", "message": msg}],
            "violation_codes": ["[INVALID_TOOL_CALL_TTL]"],
            "errors": [msg],
            "warnings": [],
        }
    snap, health_obj, norm_inflight, errors, warnings = _resolve_sources(
        state_db=state_db,
        sqlite_snapshot=sqlite_snapshot,
        health_source=health_source,
        health_url=health_url,
        probe_live_connector=probe_live_connector,
        require_connector=require_connector,
        inflight_payloads=inflight_payloads,
    )
    if snap is None:
        if not errors:
            errors.append("[STATE_DB_UNAVAILABLE] statev2.sqlite is required for audit-settled.")
        return {
            "ok": False,
            "valid": False,
            "passed": False,
            "command": "audit-settled",
            "subcommand": "audit-settled",
            "total_threads": 0,
            "settled_count": 0,
            "settled_while_thinking_count": 0,
            "settled_while_thinking": [],
            "unsettle_thread_ids": [],
            "idle_illusion_count": 0,
            "idle_illusion_threads": [],
            "violations": [{"code": m.group(1), "message": e} for e in errors for m in [re.match(r"^(\[[A-Z0-9_]+\])", e)] if m],
            "violation_codes": list(dict.fromkeys([m.group(1) for e in errors for m in [re.match(r"^(\[[A-Z0-9_]+\])", e)] if m] or ["[STATE_DB_UNAVAILABLE]"])),
            "errors": errors,
            "warnings": warnings,
        }

    now_ts = float(now_epoch) if is_strict_number(now_epoch) else time.time()
    threads_map = snap.get("threads", {})
    settled_count = 0
    settled_bad: list[dict[str, Any]] = []
    unsettle_ids: list[str] = []
    idle_illusions: list[dict[str, Any]] = []
    violations: list[dict[str, Any]] = []
    unique_codes: list[str] = []
    for e_pre in errors:
        m_c = re.match(r"^(\[[A-Z0-9_]+\])", e_pre)
        if m_c:
            c_tok = m_c.group(1)
            violations.append({"code": c_tok, "message": e_pre})
            if c_tok not in unique_codes:
                unique_codes.append(c_tok)

    all_candidate_ids = sorted(
        set(threads_map.keys()) | set(snap.get("subagents_by_child", {}).keys())
    )
    for tid in all_candidate_ids:
        if not tid.startswith("thread:") and tid not in threads_map:
            continue
        t_info = threads_map.get(tid)
        payload = t_info.get("payload", {}) if isinstance(t_info, dict) else {}
        marked_settled, settled_marker = is_thread_marked_settled(payload)
        ev = _evaluate_single_thread(
            tid,
            snap=snap,
            health_obj=health_obj,
            inflight_map=norm_inflight,
            tool_call_ttl_s=float(tool_call_ttl_s),
            quiescence_s=0.0,
            now_ts=now_ts,
        )
        if marked_settled:
            settled_count += 1
            if not ev["safe_to_settle"]:
                unsettle_ids.append(tid)
                entry = {
                    "thread_id": tid,
                    "settled_at": settled_marker,
                    "cids": ev["cids"],
                    "codes": ev["codes"],
                    "violations": ev["violations"],
                }
                settled_bad.append(entry)
                msg = (
                    f"[SETTLED_WHILE_THINKING] Settled thread {tid!r} (settled_at={settled_marker!r}) "
                    f"is still active: {', '.join(ev['codes'])}."
                )
                violations.append({"code": "[SETTLED_WHILE_THINKING]", "thread_id": tid, "message": msg})
                errors.append(msg)
                if "[SETTLED_WHILE_THINKING]" not in unique_codes:
                    unique_codes.append("[SETTLED_WHILE_THINKING]")
                for c in ev["codes"]:
                    if c not in unique_codes:
                        unique_codes.append(c)
        elif not ev["safe_to_settle"]:
            pthreads = snap.get("pthreads_by_thread", {}).get(tid, [])
            runs = snap.get("runs_by_thread", {}).get(tid, [])
            pthreads_look_idle = all(
                p.get("status") not in ACTIVE_LIFECYCLE_STATUSES for p in pthreads
            )
            runs_look_done = all(
                bool(r.get("completed_at")) and r.get("status") not in ACTIVE_LIFECYCLE_STATUSES
                for r in runs
            )
            if pthreads_look_idle and runs_look_done:
                idle_illusions.append(
                    {
                        "thread_id": tid,
                        "cids": ev["cids"],
                        "codes": ev["codes"],
                    }
                )

    ok = len(errors) == 0
    return {
        "ok": ok,
        "valid": ok,
        "passed": ok,
        "command": "audit-settled",
        "subcommand": "audit-settled",
        "total_threads": len(threads_map),
        "settled_count": settled_count,
        "settled_while_thinking_count": len(settled_bad),
        "settled_while_thinking": settled_bad,
        "unsettle_thread_ids": unsettle_ids,
        "idle_illusion_count": len(idle_illusions),
        "idle_illusion_threads": idle_illusions,
        "violations": violations,
        "violation_codes": unique_codes,
        "errors": errors,
        "warnings": warnings,
    }


def register_settle_subparsers(
    subparsers: Any,
    *,
    parents: Sequence[argparse.ArgumentParser] = (),
    for_cook_audit: bool = False,
) -> None:
    """Register check-settle and audit-settled subparsers on zerg_validate or cook_audit."""
    parent_list = list(parents)
    p_cs = subparsers.add_parser(
        "check-settle",
        parents=parent_list,
        help="Verify SQLite projection and :48765/health quiescence before settling a thread or subagent.",
    )
    p_cs.add_argument("thread_ids", nargs="*", default=[], help="Thread or subagent ID(s) to check.")
    p_cs.add_argument("--thread-id", dest="thread_ids_opt", action="append", default=[])
    p_cs.add_argument("--state-db", type=Path, default=None)
    p_cs.add_argument("--health-json", default=None)
    p_cs.add_argument("--no-connector", action="store_true", default=False)
    p_cs.add_argument("--require-connector", action="store_true", default=False)
    p_cs.add_argument("--cid", dest="cids", action="append", default=[])
    p_cs.add_argument("--shim-tag", dest="tags", action="append", default=[])
    p_cs.add_argument("--tool-call-ttl-s", type=float, default=600.0)
    p_cs.add_argument("--quiescence-s", type=float, default=5.0)
    if for_cook_audit:
        p_cs.add_argument("--receipt-dir", type=Path, default=None)
        p_cs.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_as = subparsers.add_parser(
        "audit-settled",
        parents=parent_list,
        help="Audit statev2.sqlite and :48765/health for settled-while-thinking violations and idle illusions.",
    )
    p_as.add_argument("state_db_pos", nargs="?", type=Path, default=None)
    p_as.add_argument("--state-db", dest="state_db_opt", type=Path, default=None)
    p_as.add_argument("--health-json", default=None)
    p_as.add_argument("--no-connector", action="store_true", default=False)
    p_as.add_argument("--require-connector", action="store_true", default=False)
    p_as.add_argument("--tool-call-ttl-s", type=float, default=600.0)
    if for_cook_audit:
        p_as.add_argument("--receipt-dir", type=Path, default=None)
        p_as.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)


def main(argv: Sequence[str] | None = None) -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", dest="as_json", action="store_true", default=False)
    parser = argparse.ArgumentParser(prog="settle_guard.py", parents=[common])
    sub = parser.add_subparsers(dest="subcommand", required=True)
    register_settle_subparsers(sub, parents=[common], for_cook_audit=False)
    args = parser.parse_args(argv)
    if args.subcommand == "check-settle":
        tids = list(args.thread_ids) + list(args.thread_ids_opt)
        rep = check_settle_safety(
            tids,
            state_db=args.state_db,
            health_source=args.health_json,
            probe_live_connector=not args.no_connector,
            require_connector=args.require_connector,
            cids=args.cids,
            tags=args.tags,
            tool_call_ttl_s=args.tool_call_ttl_s,
            quiescence_s=args.quiescence_s,
        )
    else:
        db_arg = args.state_db_opt if args.state_db_opt is not None else args.state_db_pos
        rep = audit_settled_threads(
            state_db=db_arg,
            health_source=args.health_json,
            probe_live_connector=not args.no_connector,
            require_connector=args.require_connector,
            tool_call_ttl_s=args.tool_call_ttl_s,
        )
    print(json.dumps(rep, indent=2))
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
