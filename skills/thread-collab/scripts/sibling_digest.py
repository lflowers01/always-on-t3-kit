#!/usr/bin/env python3
"""Fast read-only SQLite digest of local T3 sibling threads (<50ms).

Queries statev2.sqlite strictly with mode=ro so threads can cheaply triage
sibling projects, branches, status, protection flags, and recent snippets
before calling t3_thread_read or t3_thread_send.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import json
import os
import sqlite3
import time
from collections.abc import Iterator, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

from digest_policy import (
    ACTIVE_RUN_STATUSES,
    IN_CHUNK_SIZE,
    MAX_LIMIT,
    MAX_SNIPPET_CHARS,
    MIN_LIMIT,
    MIN_SNIPPET_CHARS,
    TERMINAL_RUNTIME_REQ_STATUSES,
    TERMINAL_SUB_STATUSES,
    ThreadRecord,
    _build_digest_item,
    _build_thread_record,
    _clean_snippet,
    _count_pending_bg_tasks,
    _detect_protection_flags,
    _is_currently_snoozed,
    _is_departed_handoff,
    _is_settled,
    _is_subagent_thread,
    _normalize_now_utc,
    _parse_json_dict,
    _pick_v2_or_v1,
    _py_casefold,
    _select_latest_run,
)

DEFAULT_DB_PATH = Path(os.environ.get("T3_STATE_DB", Path.home() / ".t3" / "userdata" / "statev2.sqlite"))

MSG_SEARCH_EXPR = (
    "coalesce(nullif(trim(m.search_text), ''), '') || ' ' || "
    "coalesce(CASE WHEN json_valid(m.payload_json) THEN json_extract(m.payload_json, '$.text') END, '') || ' ' || "
    "coalesce(CASE WHEN json_valid(m.payload_json) THEN json_extract(m.payload_json, '$.content') END, '')"
)


class DigestError(RuntimeError):
    """Raised when the read-only T3 SQLite database cannot be queried."""


def _chunked(items: Sequence[Any], size: int = IN_CHUNK_SIZE) -> Iterator[Sequence[Any]]:
    for idx in range(0, len(items), size):
        yield items[idx : idx + size]


def _normalize_db_path(db_path: Path) -> Path:
    raw = str(db_path)
    if raw.startswith("\\\\?\\UNC\\") or raw.startswith("\\\\?\\unc\\"):
        return Path("\\\\" + raw[8:])
    if raw.startswith("\\\\?\\"):
        return Path(raw[4:])
    return db_path


def open_readonly_db(db_path: Path) -> sqlite3.Connection:
    try:
        expanded = _normalize_db_path(db_path).expanduser()
        if not expanded.is_file():
            raise DigestError(f"SQLite database not found: {expanded}")
        uri = f"{_normalize_db_path(expanded.resolve()).as_uri()}?mode=ro"
    except DigestError:
        raise
    except (OSError, ValueError) as exc:
        raise DigestError(f"Invalid SQLite database path {db_path}: {exc}") from exc
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=0.06)
    except sqlite3.Error as exc:
        raise DigestError(f"Failed to open read-only SQLite DB {expanded}: {exc}") from exc
    conn.row_factory = sqlite3.Row
    for pragma in (
        "PRAGMA query_only = ON",
        "PRAGMA busy_timeout = 60",
        "PRAGMA temp_store = MEMORY",
        "PRAGMA mmap_size = 268435456",
    ):
        try:
            conn.execute(pragma)
        except sqlite3.OperationalError as exc:
            conn.close()
            raise DigestError(f"Failed to configure SQLite DB {expanded} ({pragma}): {exc}") from exc
        except sqlite3.Error:
            pass
    try:
        conn.create_function("py_casefold", 1, _py_casefold, deterministic=True)
    except sqlite3.Error:
        pass
    return conn


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f'PRAGMA table_info("{table}")').fetchall()}


def _load_projects(conn: sqlite3.Connection, tables: set[str]) -> dict[str, dict[str, Any]]:
    projects: dict[str, dict[str, Any]] = {}
    if "projection_projects" not in tables:
        return projects
    proj_cols = _table_columns(conn, "projection_projects")
    select_cols = ["project_id", "title", "workspace_root", "pinned_at", "archived_at", "deleted_at"]
    if "pinned" in proj_cols:
        select_cols.append("pinned")
    for p in conn.execute(f"SELECT {', '.join(select_cols)} FROM projection_projects").fetchall():
        projects[p["project_id"]] = dict(p)
    return projects


def _load_merged_threads(
    conn: sqlite3.Connection,
    tables: set[str],
    *,
    target_thread_id: str | None,
    include_archived: bool = False,
    include_subagents: bool = False,
) -> dict[str, dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}

    if "projection_threads" in tables:
        pt_cols = _table_columns(conn, "projection_threads")
        pt_where = " WHERE thread_id = ?" if target_thread_id else ""
        pt_params: tuple[Any, ...] = (target_thread_id,) if target_thread_id else ()
        base_cols = [
            "thread_id", "project_id", "title", "branch", "worktree_path", "interaction_mode",
            "pinned_at", "archived_at", "settled_at", "snoozed_at", "snoozed_until", "deleted_at",
            "auto_settle_disabled_at", "pending_approval_count", "pending_user_input_count", "updated_at",
        ]
        for opt_col in ("settled_override", "unsettled_at", "has_actionable_proposed_plan"):
            if opt_col in pt_cols:
                base_cols.append(opt_col)
        for r in conn.execute(f"SELECT {', '.join(base_cols)} FROM projection_threads{pt_where}", pt_params).fetchall():
            row_dict = dict(r)
            row_dict["payload"] = {}
            merged[r["thread_id"]] = row_dict

    if "orchestration_v2_projection_threads" in tables:
        v2_cols = _table_columns(conn, "orchestration_v2_projection_threads")
        has_active_pt = "active_provider_thread_id" in v2_cols
        v2_select = [
            "thread_id", "project_id", "title", "interaction_mode",
            "archived_at", "deleted_at", "updated_at", "payload_json",
        ]
        if has_active_pt:
            v2_select.append("active_provider_thread_id")
        v2_where = " WHERE thread_id = ?" if target_thread_id else ""
        v2_params: tuple[Any, ...] = (target_thread_id,) if target_thread_id else ()
        for r in conn.execute(
            f"SELECT {', '.join(v2_select)} FROM orchestration_v2_projection_threads{v2_where}", v2_params
        ).fetchall():
            tid = r["thread_id"]
            prev = merged.get(tid, {})
            skip_payload = (
                bool(r["deleted_at"])
                or (bool(r["archived_at"]) and not include_archived and not target_thread_id)
                or (
                    not include_subagents
                    and not target_thread_id
                    and tid.startswith(("thread:subagent:", "thread:delegated-task:"))
                )
            )
            payload = {} if skip_payload else _parse_json_dict(r["payload_json"])
            active_pt_id = (
                r["active_provider_thread_id"]
                if (has_active_pt and r["active_provider_thread_id"] is not None)
                else payload.get("activeProviderThreadId")
            )
            merged[tid] = {
                "thread_id": tid,
                "project_id": _pick_v2_or_v1(r["project_id"], payload, "projectId", prev, "project_id"),
                "title": _pick_v2_or_v1(r["title"], payload, "title", prev, "title"),
                "branch": _pick_v2_or_v1(None, payload, "branch", prev, "branch"),
                "worktree_path": _pick_v2_or_v1(None, payload, "worktreePath", prev, "worktree_path"),
                "interaction_mode": (
                    _pick_v2_or_v1(r["interaction_mode"], payload, "interactionMode", prev, "interaction_mode")
                    or "default"
                ),
                "pinned_at": _pick_v2_or_v1(None, payload, "pinnedAt", prev, "pinned_at"),
                "archived_at": _pick_v2_or_v1(r["archived_at"], payload, "archivedAt", prev, "archived_at"),
                "settled_at": _pick_v2_or_v1(None, payload, "settledAt", prev, "settled_at"),
                "unsettled_at": _pick_v2_or_v1(None, payload, "unsettledAt", prev, "unsettled_at"),
                "settled_override": _pick_v2_or_v1(None, payload, "settledOverride", prev, "settled_override"),
                "snoozed_at": _pick_v2_or_v1(None, payload, "snoozedAt", prev, "snoozed_at"),
                "snoozed_until": _pick_v2_or_v1(None, payload, "snoozedUntil", prev, "snoozed_until"),
                "deleted_at": _pick_v2_or_v1(r["deleted_at"], payload, "deletedAt", prev, "deleted_at"),
                "auto_settle_disabled_at": _pick_v2_or_v1(
                    None, payload, "autoSettleDisabledAt", prev, "auto_settle_disabled_at"
                ),
                "pending_approval_count": prev.get("pending_approval_count") or 0,
                "pending_user_input_count": prev.get("pending_user_input_count") or 0,
                "has_actionable_proposed_plan": prev.get("has_actionable_proposed_plan") or 0,
                "active_provider_thread_id": active_pt_id,
                "updated_at": _pick_v2_or_v1(r["updated_at"], payload, "updatedAt", prev, "updated_at"),
                "payload": payload,
            }
    return merged


def _load_child_subagent_ids(
    conn: sqlite3.Connection, tables: set[str], candidate_tids: Sequence[str]
) -> set[str]:
    child_ids: set[str] = set()
    if not candidate_tids or "orchestration_v2_projection_subagents" not in tables:
        return child_ids
    for chunk in _chunked(candidate_tids):
        ph = ",".join("?" for _ in chunk)
        for s in conn.execute(
            f"SELECT child_thread_id FROM orchestration_v2_projection_subagents WHERE child_thread_id IN ({ph})",
            tuple(chunk),
        ).fetchall():
            if s["child_thread_id"]:
                child_ids.add(s["child_thread_id"])
    return child_ids


def _matching_message_threads(
    conn: sqlite3.Connection, tables: set[str], query: str, candidate_ids: list[str]
) -> set[str]:
    raw_q = (query or "").strip()
    query_cf = _py_casefold(raw_q)
    if not query_cf or not candidate_ids or "orchestration_v2_projection_messages" not in tables:
        return set()
    hits: set[str] = set()
    if len(raw_q) >= 3 and "orchestration_v2_message_search" in tables:
        fts_norm = raw_q.replace("\u2018", "'").replace("\u2019", "'")
        fts_phrase = '"' + fts_norm.replace('"', '""') + '"'
        try:
            for chunk in _chunked(candidate_ids):
                ph = ",".join("?" for _ in chunk)
                rows = conn.execute(
                    f"SELECT DISTINCT m.thread_id FROM orchestration_v2_message_search s "
                    f"INNER JOIN orchestration_v2_projection_messages m ON m.rowid = s.rowid "
                    f"WHERE s.text MATCH ? AND m.thread_id IN ({ph})",
                    (fts_phrase, *chunk),
                ).fetchall()
                hits.update(r["thread_id"] for r in rows if r["thread_id"])
        except sqlite3.Error:
            pass

    remaining = [tid for tid in candidate_ids if tid not in hits]
    if not remaining:
        return hits

    use_ascii_fastpath = raw_q.isascii() and "ss" not in query_cf and len(query_cf) >= 3
    fold_fn = "lower" if use_ascii_fastpath else "py_casefold"
    for chunk in _chunked(remaining):
        ph = ",".join("?" for _ in chunk)
        rows = conn.execute(
            f"SELECT DISTINCT m.thread_id FROM orchestration_v2_projection_messages m "
            f"WHERE m.thread_id IN ({ph}) "
            f"AND instr({fold_fn}({MSG_SEARCH_EXPR}), ?) > 0",
            (*chunk, query_cf),
        ).fetchall()
        hits.update(r["thread_id"] for r in rows if r["thread_id"])
    return hits


def _hydrate_latest_runs(
    conn: sqlite3.Connection, tables: set[str], thread_ids: Sequence[str]
) -> dict[str, dict[str, Any]]:
    latest_runs: dict[str, dict[str, Any]] = {}
    if not thread_ids or "orchestration_v2_projection_runs" not in tables:
        return latest_runs
    run_cols = _table_columns(conn, "orchestration_v2_projection_runs")
    order_col = "ordinal DESC, rowid DESC" if "ordinal" in run_cols else "rowid DESC"
    inner_cols = ["thread_id", "status", "completed_at"]
    outer_cols = ["thread_id", "status", "completed_at"]
    if "started_at" in run_cols:
        inner_cols.append("started_at")
        outer_cols.append("started_at")
    if "payload_json" in run_cols:
        inner_cols.append(
            "CASE WHEN json_valid(payload_json) THEN json_extract(payload_json, '$.startedAt') END AS payload_started_at"
        )
        outer_cols.append("payload_started_at")

    grouped: dict[str, list[dict[str, Any]]] = {}
    for chunk in _chunked(thread_ids):
        ph = ",".join("?" for _ in chunk)
        rows = conn.execute(
            f"SELECT {', '.join(outer_cols)} FROM ("
            f"SELECT {', '.join(inner_cols)}, ROW_NUMBER() OVER (PARTITION BY thread_id ORDER BY {order_col}) AS rn "
            f"FROM orchestration_v2_projection_runs WHERE thread_id IN ({ph})"
            f") WHERE rn <= 20 ORDER BY thread_id, rn ASC",
            tuple(chunk),
        ).fetchall()
        for r in rows:
            grouped.setdefault(r["thread_id"], []).append(dict(r))

    for tid, runs in grouped.items():
        latest_runs[tid] = _select_latest_run(runs)
    return latest_runs


def _hydrate_running_subagents(
    conn: sqlite3.Connection, tables: set[str], thread_ids: Sequence[str]
) -> dict[str, int]:
    running_subs: dict[str, int] = {}
    if not thread_ids or "orchestration_v2_projection_subagents" not in tables:
        return running_subs
    for chunk in _chunked(thread_ids):
        ph = ",".join("?" for _ in chunk)
        for s in conn.execute(
            f"SELECT thread_id, status, completed_at FROM orchestration_v2_projection_subagents WHERE thread_id IN ({ph})",
            tuple(chunk),
        ).fetchall():
            st = (s["status"] or "").strip().lower()
            if st in ACTIVE_RUN_STATUSES or (st not in TERMINAL_SUB_STATUSES and not s["completed_at"]):
                running_subs[s["thread_id"]] = running_subs.get(s["thread_id"], 0) + 1
    return running_subs


def _hydrate_pending_runtime_requests(
    conn: sqlite3.Connection, tables: set[str], thread_ids: Sequence[str]
) -> dict[str, int]:
    pending: dict[str, int] = {}
    if not thread_ids or "orchestration_v2_projection_runtime_requests" not in tables:
        return pending
    cols = _table_columns(conn, "orchestration_v2_projection_runtime_requests")
    if "thread_id" not in cols:
        return pending
    select_cols = ["thread_id"] + [c for c in ("status", "resolved_at") if c in cols]
    for chunk in _chunked(thread_ids):
        ph = ",".join("?" for _ in chunk)
        for r in conn.execute(
            f"SELECT {', '.join(select_cols)} FROM orchestration_v2_projection_runtime_requests WHERE thread_id IN ({ph})",
            tuple(chunk),
        ).fetchall():
            if "resolved_at" in cols and r["resolved_at"]:
                continue
            if "status" in cols and (r["status"] or "").strip().lower() in TERMINAL_RUNTIME_REQ_STATUSES:
                continue
            pending[r["thread_id"]] = pending.get(r["thread_id"], 0) + 1
    return pending


def _hydrate_provider_thread_waits(
    conn: sqlite3.Connection,
    tables: set[str],
    thread_ids: Sequence[str],
    active_provider_thread_ids: dict[str, str | None] | None = None,
) -> tuple[dict[str, int], dict[str, int], set[str]]:
    pending_bg: dict[str, int] = {}
    pending_sub_bg: dict[str, int] = {}
    blocked_wait: set[str] = set()
    if not thread_ids:
        return pending_bg, pending_sub_bg, blocked_wait

    if "orchestration_v2_projection_provider_threads" in tables:
        cols = _table_columns(conn, "orchestration_v2_projection_provider_threads")
        if "thread_id" in cols and "payload_json" in cols:
            has_ptid = "provider_thread_id" in cols
            order_col = "updated_at DESC, rowid DESC" if "updated_at" in cols else "rowid DESC"
            active_map = active_provider_thread_ids or {}
            known_pairs = [(tid, active_map[tid]) for tid in thread_ids if has_ptid and active_map.get(tid)]
            fallback_tids = [tid for tid in thread_ids if not (has_ptid and active_map.get(tid))]
            selected_rows: list[sqlite3.Row] = []
            for chunk in _chunked(known_pairs, size=IN_CHUNK_SIZE // 2):
                vals = ",".join("(?, ?)" for _ in chunk)
                params = [val for pair in chunk for val in pair]
                selected_rows.extend(
                    conn.execute(
                        f"SELECT thread_id, payload_json FROM orchestration_v2_projection_provider_threads "
                        f"WHERE (thread_id, provider_thread_id) IN (VALUES {vals})",
                        params,
                    ).fetchall()
                )
            for chunk in _chunked(fallback_tids):
                ph = ",".join("?" for _ in chunk)
                selected_rows.extend(
                    conn.execute(
                        f"SELECT thread_id, payload_json FROM ("
                        f"SELECT thread_id, payload_json, ROW_NUMBER() OVER (PARTITION BY thread_id ORDER BY {order_col}) AS rn "
                        f"FROM orchestration_v2_projection_provider_threads WHERE thread_id IN ({ph})"
                        f") WHERE rn = 1",
                        tuple(chunk),
                    ).fetchall()
                )
            for r in selected_rows:
                tid = r["thread_id"]
                if not tid:
                    continue
                payload = _parse_json_dict(r["payload_json"])
                non_sub_bg, sub_bg = _count_pending_bg_tasks(payload)
                if non_sub_bg > 0:
                    pending_bg[tid] = pending_bg.get(tid, 0) + non_sub_bg
                if sub_bg > 0:
                    pending_sub_bg[tid] = pending_sub_bg.get(tid, 0) + sub_bg
                if payload.get("blockedOnThreadWait"):
                    blocked_wait.add(tid)

    if "orchestration_v2_projection_turn_items" in tables:
        ti_cols = _table_columns(conn, "orchestration_v2_projection_turn_items")
        if {"thread_id", "type", "status"}.issubset(ti_cols):
            for chunk in _chunked(thread_ids):
                ph = ",".join("?" for _ in chunk)
                for r in conn.execute(
                    f"SELECT DISTINCT thread_id FROM orchestration_v2_projection_turn_items "
                    f"WHERE thread_id IN ({ph}) AND type IN ('link_request', 'LINK_REQUEST') "
                    f"AND status IN ('waiting', 'WAITING')",
                    tuple(chunk),
                ).fetchall():
                    if r["thread_id"]:
                        blocked_wait.add(r["thread_id"])
    return pending_bg, pending_sub_bg, blocked_wait


def _hydrate_snippets(
    conn: sqlite3.Connection, tables: set[str], items: list[dict[str, Any]], snippet_chars: int
) -> None:
    if not items or snippet_chars <= 0 or "orchestration_v2_projection_messages" not in tables:
        return
    eligible: list[dict[str, Any]] = []
    for item in items:
        if item["protection"]["snippet_suppressed"]:
            item["snippet"] = ""
        else:
            eligible.append(item)
    if not eligible:
        return
    msg_cols = _table_columns(conn, "orchestration_v2_projection_messages")
    if "created_at" in msg_cols and "message_id" in msg_cols:
        order_clause = "ORDER BY created_at DESC, message_id DESC"
    elif "created_at" in msg_cols:
        order_clause = "ORDER BY created_at DESC, rowid DESC"
    else:
        order_clause = "ORDER BY rowid DESC"
    window = max(2048, snippet_chars + 512)
    sql = (
        f"SELECT substr(search_text, 1, ?) AS st, payload_json "
        f"FROM orchestration_v2_projection_messages "
        f"WHERE thread_id = ? {order_clause} LIMIT 5"
    )
    for item in eligible:
        for mrow in conn.execute(sql, (window, item["thread_id"])):
            cleaned = _clean_snippet(mrow["st"], snippet_chars)
            if not cleaned:
                payload = _parse_json_dict(mrow["payload_json"])
                for key in ("text", "content"):
                    val = payload.get(key)
                    if val is not None and not isinstance(val, (dict, list, bool)):
                        cleaned = _clean_snippet(str(val)[:window], snippet_chars)
                        if cleaned:
                            break
            if cleaned:
                item["snippet"] = cleaned
                break


def build_digest(
    db_path: Path = DEFAULT_DB_PATH,
    *,
    project_filter: str | None = None,
    query: str | None = None,
    thread_id: str | None = None,
    exclude_thread: str | None = None,
    include_settled: bool = False,
    include_snoozed: bool = False,
    include_archived: bool = False,
    include_subagents: bool = False,
    limit: int = 25,
    snippet_chars: int = 160,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    if isinstance(limit, bool) or not isinstance(limit, int) or not (MIN_LIMIT <= limit <= MAX_LIMIT):
        raise DigestError(f"Invalid limit {limit!r}: must be between {MIN_LIMIT} and {MAX_LIMIT}")
    if isinstance(snippet_chars, bool) or not isinstance(snippet_chars, int) or not (MIN_SNIPPET_CHARS <= snippet_chars <= MAX_SNIPPET_CHARS):
        raise DigestError(f"Invalid snippet_chars {snippet_chars!r}: must be between {MIN_SNIPPET_CHARS} and {MAX_SNIPPET_CHARS}")

    if thread_id is not None and (not isinstance(thread_id, str) or not thread_id.strip()):
        raise DigestError("Invalid thread_id: must be a non-empty string")
    target_tid = thread_id.strip() if thread_id is not None else None
    if exclude_thread is not None and (not isinstance(exclude_thread, str) or not exclude_thread.strip()):
        raise DigestError("Invalid exclude_thread: must be a non-empty string")
    clean_exclude = exclude_thread.strip() if exclude_thread is not None else None
    t0 = time.perf_counter()
    effective_now = _normalize_now_utc(now_utc)
    conn = open_readonly_db(db_path)
    try:
        tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'view')").fetchall()
        }
        projects = _load_projects(conn, tables)
        merged = _load_merged_threads(
            conn, tables, target_thread_id=target_tid,
            include_archived=include_archived, include_subagents=include_subagents,
        )
        child_subagent_ids = _load_child_subagent_ids(conn, tables, list(merged.keys()))

        pf = _py_casefold((project_filter or "").strip())
        raw_query = (query or "").strip()
        qf = _py_casefold(raw_query)

        records: list[ThreadRecord] = []
        unmatched_query_tids: list[str] = []
        for tid, row in merged.items():
            is_self = bool(clean_exclude and tid == clean_exclude)
            if is_self and not target_tid:
                continue
            proj = projects.get(row.get("project_id") or "") or {}
            if row.get("deleted_at") or proj.get("deleted_at"):
                continue

            payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
            is_subagent = _is_subagent_thread(tid, payload, child_subagent_ids)
            if is_subagent and not include_subagents and not target_tid:
                continue
            departed_handoff = _is_departed_handoff(payload)
            if departed_handoff and not target_tid:
                continue
            archived = bool(row.get("archived_at") or proj.get("archived_at"))
            if archived and not include_archived and not target_tid:
                continue
            settled = _is_settled(row.get("settled_override"), row.get("settled_at"), row.get("unsettled_at"))
            if settled and not include_settled and not target_tid:
                continue
            snoozed = _is_currently_snoozed(row.get("snoozed_at"), row.get("snoozed_until"), effective_now)
            if snoozed and not include_snoozed and not target_tid:
                continue

            raw_title = str(row.get("title") or "")
            proj_title = proj.get("title")
            ws_root = proj.get("workspace_root")
            if pf and not target_tid:
                if pf not in _py_casefold(f"{row.get('project_id') or ''} {proj_title or ''} {ws_root or ''}"):
                    continue

            coursework_or_study, dnd_explicit, pinned = _detect_protection_flags(
                raw_title, proj_title, payload, proj, row.get("pinned_at")
            )
            snippet_suppressed = bool(coursework_or_study or dnd_explicit or is_subagent or departed_handoff)

            if qf and not target_tid:
                hay_meta = _py_casefold(
                    f"{tid} {raw_title} {proj_title or ''} {ws_root or ''} "
                    f"{row.get('branch') or ''} {row.get('worktree_path') or ''}"
                )
                if qf not in hay_meta:
                    if snippet_suppressed:
                        continue
                    unmatched_query_tids.append(tid)

            records.append(
                _build_thread_record(
                    tid, row, proj, raw_title=raw_title, pinned=pinned,
                    coursework_or_study=coursework_or_study, dnd_explicit=dnd_explicit,
                    is_subagent=is_subagent, departed_handoff=departed_handoff, is_self=is_self,
                    archived=archived, settled=settled, snoozed=snoozed,
                    snippet_suppressed=snippet_suppressed,
                )
            )

        if qf and not target_tid and unmatched_query_tids:
            msg_hits = _matching_message_threads(conn, tables, raw_query, unmatched_query_tids)
            unmatched_set = set(unmatched_query_tids)
            records = [r for r in records if r.thread_id not in unmatched_set or r.thread_id in msg_hits]

        records.sort(key=lambda r: (r.updated_epoch, str(r.updated_at or "")), reverse=True)
        total_matching = len(records)
        sliced_records = records[:limit]
        sliced_tids = [r.thread_id for r in sliced_records]
        active_pt_ids = {r.thread_id: r.active_provider_thread_id for r in sliced_records}

        latest_runs = _hydrate_latest_runs(conn, tables, sliced_tids)
        running_subs = _hydrate_running_subagents(conn, tables, sliced_tids)
        pending_runtime_reqs = _hydrate_pending_runtime_requests(conn, tables, sliced_tids)
        pending_bg_tasks, pending_sub_bg, blocked_thread_waits = _hydrate_provider_thread_waits(
            conn, tables, sliced_tids, active_pt_ids
        )

        items = [
            _build_digest_item(
                rec, latest_runs.get(rec.thread_id) or {}, running_subs.get(rec.thread_id, 0),
                pending_runtime_reqs.get(rec.thread_id, 0), pending_bg_tasks.get(rec.thread_id, 0),
                rec.thread_id in blocked_thread_waits, pending_sub_bg.get(rec.thread_id, 0),
            )
            for rec in sliced_records
        ]
        _hydrate_snippets(conn, tables, items, snippet_chars)

        return {
            "ok": True,
            "db_path": str(db_path),
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "total_matching": total_matching,
            "returned": len(items),
            "threads": items,
        }
    except sqlite3.Error as exc:
        raise DigestError(f"SQLite query failed on {db_path}: {exc}") from exc
    finally:
        conn.close()


class _DigestArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> Any:
        raise DigestError(message)


def build_parser() -> argparse.ArgumentParser:
    parser = _DigestArgumentParser(description="Read-only local T3 sibling thread digest (<50ms).")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH, help="Path to statev2.sqlite")
    parser.add_argument("--project", default=None, help="Substring filter on project id, title, or path")
    parser.add_argument("--query", default=None, help="Keyword filter across thread metadata and messages")
    parser.add_argument("--thread-id", default=None, help="Target a single exact threadId without pre-dropping")
    parser.add_argument(
        "--exclude-thread", "--current-thread", dest="exclude_thread", default=None,
        help="Caller threadId to exclude (or mark SELF_OR_SUBAGENT with --thread-id)",
    )
    parser.add_argument("--include-settled", action="store_true", help="Include settled threads")
    parser.add_argument("--include-snoozed", action="store_true", help="Include snoozed threads")
    parser.add_argument("--include-archived", action="store_true", help="Include archived threads")
    parser.add_argument("--include-subagents", action="store_true", help="Include subagent child threads")
    parser.add_argument("--limit", type=int, default=25, help="Max threads to return (1..1000, default: 25)")
    parser.add_argument("--snippet-chars", type=int, default=160, help="Max snippet length (0..4000, default: 160)")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass

    raw_argv = list(sys.argv[1:] if argv is None else argv)
    want_json = "--json" in raw_argv
    parser = build_parser()
    try:
        args = parser.parse_args(raw_argv)
        want_json = bool(args.json)
        result = build_digest(
            args.db, project_filter=args.project, query=args.query, thread_id=args.thread_id,
            exclude_thread=args.exclude_thread, include_settled=args.include_settled,
            include_snoozed=args.include_snoozed, include_archived=args.include_archived,
            include_subagents=args.include_subagents, limit=args.limit, snippet_chars=args.snippet_chars,
        )
    except DigestError as exc:
        if want_json:
            print(json.dumps({"ok": False, "error": str(exc)}))
        else:
            print(f"error: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"threads={result['returned']}/{result['total_matching']} elapsed_ms={result['elapsed_ms']}")
        for t in result["threads"]:
            guards = ",".join(t["protection"]["guard_codes"]) or "NONE"
            print(
                f"- [{t['status']}] {t['title']} ({t['project_title'] or 'no-project'}) "
                f"id={t['thread_id']} mode={t['recommended_send_mode']} guards={guards}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
