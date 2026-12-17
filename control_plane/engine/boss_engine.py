#!/usr/bin/env python3
"""Persistent state engine for always-on-t3-kit: SQLite FTS5 memory, goal queue, and anti-spam heartbeat."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from typing import Any, Sequence

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from control_plane.kit_config import KitConfig, extract_config_arg, load_config  # noqa: E402

MEMORY_KINDS = ("fact", "preference", "decision", "episode", "account")
GOAL_STATUSES = ("active", "blocked", "paused", "done", "cancelled")
GOAL_PRIORITIES = ("P0", "P1", "P2", "P3")
PRIORITY_RANK = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}
CIRCUIT_STATES = ("CLOSED", "OPEN", "HALF_OPEN")
OUTBOX_STATUSES = ("queued", "sent", "failed")
SPAN_STATUSES = ("running", "ok", "error", "cancelled")

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000 if os.name == "nt" else 0)

_BEARER_TOKEN_RE = re.compile(r"(?i)\bBearer\s+([A-Za-z0-9._~+/=-]{6,})")
_TSKEY_RE = re.compile(r"\btskey-[A-Za-z0-9_-]{6,}\b")
_URL_CRED_RE = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*://)([^/\s:@]+):([^/\s@]+)@")
_SECRET_KV_RE = re.compile(
    r"(?i)(?:pairing[-_\s]*code|api[_-]?key|password|passwd|secret|token)\s*[:=]\s*([A-Za-z0-9._~+/=-]{6,})"
)
_SECRET_QUERY_RE = re.compile(r"([?&](?:code|token|pairingCode|api_key)=)([A-Za-z0-9._~+/=-]{6,})")


def _redact_secrets(text: str) -> str:
    if not text:
        return text
    out = _BEARER_TOKEN_RE.sub("Bearer [REDACTED]", text)
    out = _TSKEY_RE.sub("[REDACTED]", out)
    out = _URL_CRED_RE.sub(r"\1[REDACTED]:[REDACTED]@", out)
    out = _SECRET_KV_RE.sub(lambda m: m.group(0).replace(m.group(1), "[REDACTED]"), out)
    out = _SECRET_QUERY_RE.sub(r"\1[REDACTED]", out)
    return out


def _redact_obj(obj: Any) -> Any:
    if isinstance(obj, str):
        return _redact_secrets(obj)
    if isinstance(obj, dict):
        return {k: _redact_obj(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_redact_obj(v) for v in obj]
    return obj


def _open_readonly_sqlite(db_path: Path, timeout: float = 3.0) -> sqlite3.Connection:
    resolved = db_path.expanduser().resolve()
    conn = sqlite3.connect(resolved.as_uri() + "?mode=ro", uri=True, timeout=timeout)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON;")
    return conn


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _health_url(base_url: str) -> str:
    cleaned = (base_url or "").strip().rstrip("/")
    if not cleaned:
        return ""
    return cleaned if cleaned.endswith("/health") else f"{cleaned}/health"


def _default_peer_id(cfg: KitConfig | None = None) -> str:
    c = cfg or load_config()
    return (c.peer_name or c.peer_host or "peer").strip()


def connect_db(db_path: Path | None = None, *, cfg: KitConfig | None = None) -> sqlite3.Connection:
    c = cfg or load_config()
    resolved = Path(db_path) if db_path is not None else c.boss_db_path
    resolved.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(resolved), timeout=10.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    conn.execute("PRAGMA foreign_keys=ON;")
    init_schema(conn)
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS memories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL CHECK(kind IN ('fact','preference','decision','episode','account')),
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            tags TEXT NOT NULL DEFAULT '',
            pinned INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
            title,
            body,
            tags,
            content='memories',
            content_rowid='id',
            tokenize='porter unicode61'
        );

        CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
            INSERT INTO memories_fts(rowid, title, body, tags)
            VALUES (new.id, new.title, new.body, new.tags);
        END;

        CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
            INSERT INTO memories_fts(memories_fts, rowid, title, body, tags)
            VALUES ('delete', old.id, old.title, old.body, old.tags);
        END;

        CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE ON memories BEGIN
            INSERT INTO memories_fts(memories_fts, rowid, title, body, tags)
            VALUES ('delete', old.id, old.title, old.body, old.tags);
            INSERT INTO memories_fts(rowid, title, body, tags)
            VALUES (new.id, new.title, new.body, new.tags);
        END;

        CREATE TABLE IF NOT EXISTS goals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','blocked','paused','done','cancelled')),
            priority TEXT NOT NULL DEFAULT 'P2' CHECK(priority IN ('P0','P1','P2','P3')),
            thread_id TEXT NOT NULL DEFAULT '',
            acceptance_check TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            next_checkin_utc TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            completed_at TEXT NOT NULL DEFAULT ''
        );

        CREATE INDEX IF NOT EXISTS idx_goals_status_priority ON goals(status, priority);

        CREATE TABLE IF NOT EXISTS alert_dedup (
            fingerprint TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            severity TEXT NOT NULL,
            first_sent_at TEXT NOT NULL,
            last_sent_at TEXT NOT NULL,
            last_state TEXT NOT NULL DEFAULT '',
            hit_count INTEGER NOT NULL DEFAULT 1
        );

        CREATE TABLE IF NOT EXISTS heartbeat_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ran_at TEXT NOT NULL,
            summary_json TEXT NOT NULL,
            alerts_triggered INTEGER NOT NULL DEFAULT 0,
            alerts_sent INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS peer_outbox (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            peer_id TEXT NOT NULL DEFAULT 'peer',
            kind TEXT NOT NULL DEFAULT 'dispatch',
            payload_json TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'queued' CHECK(status IN ('queued','sent','failed')),
            attempts INTEGER NOT NULL DEFAULT 0,
            last_error TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            sent_at TEXT NOT NULL DEFAULT ''
        );

        CREATE INDEX IF NOT EXISTS idx_peer_outbox_peer_status ON peer_outbox(peer_id, status, id);

        CREATE TABLE IF NOT EXISTS peer_circuit_state (
            peer_id TEXT PRIMARY KEY,
            state TEXT NOT NULL DEFAULT 'CLOSED' CHECK(state IN ('CLOSED','OPEN','HALF_OPEN')),
            failure_count INTEGER NOT NULL DEFAULT 0,
            failure_threshold INTEGER NOT NULL DEFAULT 3,
            cooldown_seconds INTEGER NOT NULL DEFAULT 60,
            opened_at TEXT NOT NULL DEFAULT '',
            last_failure_at TEXT NOT NULL DEFAULT '',
            last_success_at TEXT NOT NULL DEFAULT '',
            last_error TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS agent_spans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            span_id TEXT NOT NULL UNIQUE,
            trace_id TEXT NOT NULL DEFAULT '',
            parent_span_id TEXT NOT NULL DEFAULT '',
            agent_name TEXT NOT NULL,
            operation TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'running' CHECK(status IN ('running','ok','error','cancelled')),
            started_at TEXT NOT NULL,
            ended_at TEXT NOT NULL DEFAULT '',
            duration_ms REAL NOT NULL DEFAULT 0.0,
            metadata_json TEXT NOT NULL DEFAULT '{}',
            error TEXT NOT NULL DEFAULT ''
        );

        CREATE INDEX IF NOT EXISTS idx_agent_spans_started_at ON agent_spans(started_at);
        CREATE INDEX IF NOT EXISTS idx_agent_spans_trace ON agent_spans(trace_id, started_at);
        """
    )
    conn.commit()


def _normalize_tags(tags: str | list[str] | None) -> str:
    if not tags:
        return ""
    if isinstance(tags, str):
        items = [t.strip().lower() for t in tags.split(",") if t.strip()]
    else:
        items = [str(t).strip().lower() for t in tags if str(t).strip()]
    seen: list[str] = []
    for item in items:
        if item not in seen:
            seen.append(item)
    return ",".join(seen)


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {k: row[k] for k in row.keys()}


def memory_add(
    conn: sqlite3.Connection,
    *,
    kind: str,
    title: str,
    body: str,
    tags: str | list[str] = "",
    pinned: bool = False,
) -> dict[str, Any]:
    if kind not in MEMORY_KINDS:
        raise ValueError(f"Invalid memory kind: {kind}")
    now = utc_now_iso()
    norm_tags = _normalize_tags(tags)
    cur = conn.execute(
        """
        INSERT INTO memories (kind, title, body, tags, pinned, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (kind, title.strip(), body.strip(), norm_tags, 1 if pinned else 0, now, now),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM memories WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _row_to_dict(row)


def _sanitize_fts_query(raw: str) -> str:
    tokens = re.findall(r"[A-Za-z0-9_]+", raw)
    if not tokens:
        return ""
    return " OR ".join(f'"{t}"' for t in tokens)


def memory_search(
    conn: sqlite3.Connection,
    query: str,
    *,
    limit: int = 10,
    kind: str | None = None,
) -> dict[str, Any]:
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1 or limit > 10000:
        raise ValueError(f"--limit must be an integer in 1..10000, got {limit!r}")
    t0 = time.perf_counter()
    fts_query = _sanitize_fts_query(query)
    rows: list[sqlite3.Row] = []
    if fts_query:
        sql = """
            SELECT m.*, bm25(memories_fts, 2.0, 1.0, 1.5) AS bm25_score
            FROM memories_fts
            JOIN memories m ON m.id = memories_fts.rowid
            WHERE memories_fts MATCH ?
        """
        params: list[Any] = [fts_query]
        if kind:
            sql += " AND m.kind = ?"
            params.append(kind)
        sql += " ORDER BY bm25_score ASC, m.pinned DESC, m.updated_at DESC LIMIT ?"
        params.append(limit)
        try:
            rows = conn.execute(sql, params).fetchall()
        except sqlite3.OperationalError:
            rows = []
    if not rows and query.strip():
        escaped = query.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like_pat = f"%{escaped}%"
        sql = """
            SELECT m.*, 0.0 AS bm25_score
            FROM memories m
            WHERE (m.title LIKE ? ESCAPE '\\' OR m.body LIKE ? ESCAPE '\\' OR m.tags LIKE ? ESCAPE '\\')
        """
        params = [like_pat, like_pat, like_pat]
        if kind:
            sql += " AND m.kind = ?"
            params.append(kind)
        sql += " ORDER BY m.pinned DESC, m.updated_at DESC LIMIT ?"
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    return {
        "query": query,
        "elapsed_ms": elapsed_ms,
        "count": len(rows),
        "results": [_row_to_dict(r) for r in rows],
    }


def memory_recent(conn: sqlite3.Connection, *, limit: int = 10, kind: str | None = None) -> list[dict[str, Any]]:
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1 or limit > 10000:
        raise ValueError(f"--limit must be an integer in 1..10000, got {limit!r}")
    sql = "SELECT * FROM memories"
    params: list[Any] = []
    if kind:
        sql += " WHERE kind = ?"
        params.append(kind)
    sql += " ORDER BY updated_at DESC, id DESC LIMIT ?"
    params.append(limit)
    return [_row_to_dict(r) for r in conn.execute(sql, params).fetchall()]


def memory_set_pinned(conn: sqlite3.Connection, memory_id: int, pinned: bool) -> dict[str, Any]:
    now = utc_now_iso()
    cur = conn.execute(
        "UPDATE memories SET pinned = ?, updated_at = ? WHERE id = ?",
        (1 if pinned else 0, now, memory_id),
    )
    conn.commit()
    if cur.rowcount == 0:
        raise KeyError(f"Memory id {memory_id} not found")
    row = conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
    return _row_to_dict(row)


def memory_pinned_context(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM memories WHERE pinned = 1 ORDER BY kind ASC, updated_at DESC, id ASC"
    ).fetchall()
    return [_row_to_dict(r) for r in rows]


def _atomic_write_text(path: Path, content: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, path)


def render_goals_markdown(conn: sqlite3.Connection) -> str:
    rows = conn.execute("SELECT * FROM goals ORDER BY id ASC").fetchall()
    goals = [_row_to_dict(r) for r in rows]
    goals.sort(key=lambda g: (PRIORITY_RANK.get(g["priority"], 9), g["id"]))
    active = [g for g in goals if g["status"] in ("active", "blocked", "paused")]
    done = [g for g in goals if g["status"] in ("done", "cancelled")]

    lines = [
        "# GOALS.md - Standing Goals",
        "",
        "Synced automatically from `runtime/boss_state.sqlite3`. Keep entries plain and direct.",
        "",
        "## Active and Queued",
        "",
    ]
    if not active:
        lines.append("No active goals.")
    else:
        lines.append("| ID | Pri | Status | Title | Thread | Next Check-in (UTC) | Acceptance Check |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- |")
        for g in active:
            tid = g["thread_id"] or "none"
            due = g["next_checkin_utc"] or "none"
            chk = (g["acceptance_check"] or "none").replace("|", "/")
            ttl = g["title"].replace("|", "/")
            lines.append(f"| {g['id']} | {g['priority']} | {g['status']} | {ttl} | {tid} | {due} | {chk} |")

    lines.extend(["", "## Completed and Closed", ""])
    if not done:
        lines.append("No completed goals yet.")
    else:
        lines.append("| ID | Pri | Status | Title | Completed (UTC) |")
        lines.append("| --- | --- | --- | --- | --- |")
        for g in done:
            ttl = g["title"].replace("|", "/")
            comp = g["completed_at"] or g["updated_at"]
            lines.append(f"| {g['id']} | {g['priority']} | {g['status']} | {ttl} | {comp} |")
    lines.append("")
    return "\n".join(lines)


def sync_goals_markdown(conn: sqlite3.Connection, goals_md_path: Path | None = None, *, cfg: KitConfig | None = None) -> None:
    c = cfg or load_config()
    _atomic_write_text(goals_md_path or c.goals_md_path, render_goals_markdown(conn))


def goal_add(
    conn: sqlite3.Connection,
    *,
    title: str,
    priority: str = "P2",
    status: str = "active",
    thread_id: str = "",
    acceptance_check: str = "",
    notes: str = "",
    next_checkin_utc: str = "",
    goals_md_path: Path | None = None,
    cfg: KitConfig | None = None,
) -> dict[str, Any]:
    if priority not in GOAL_PRIORITIES:
        raise ValueError(f"Invalid priority: {priority}")
    if status not in GOAL_STATUSES:
        raise ValueError(f"Invalid status: {status}")
    now = utc_now_iso()
    comp = now if status == "done" else ""
    cur = conn.execute(
        """
        INSERT INTO goals (
            title, status, priority, thread_id, acceptance_check,
            notes, next_checkin_utc, created_at, updated_at, completed_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            title.strip(),
            status,
            priority,
            thread_id.strip(),
            acceptance_check.strip(),
            notes.strip(),
            next_checkin_utc.strip(),
            now,
            now,
            comp,
        ),
    )
    conn.commit()
    sync_goals_markdown(conn, goals_md_path, cfg=cfg)
    row = conn.execute("SELECT * FROM goals WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _row_to_dict(row)


def goal_list(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    due_only: bool = False,
    now_utc: str | None = None,
) -> list[dict[str, Any]]:
    sql = "SELECT * FROM goals"
    clauses: list[str] = []
    params: list[Any] = []
    if status:
        clauses.append("status = ?")
        params.append(status)
    if due_only:
        now_str = now_utc or utc_now_iso()
        clauses.append("status = 'active' AND next_checkin_utc != '' AND next_checkin_utc <= ?")
        params.append(now_str)
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    rows = [_row_to_dict(r) for r in conn.execute(sql, params).fetchall()]
    rows.sort(key=lambda g: (0 if g["status"] == "active" else 1, PRIORITY_RANK.get(g["priority"], 9), g["id"]))
    return rows


def goal_update(
    conn: sqlite3.Connection,
    goal_id: int,
    *,
    title: str | None = None,
    status: str | None = None,
    priority: str | None = None,
    thread_id: str | None = None,
    acceptance_check: str | None = None,
    notes: str | None = None,
    next_checkin_utc: str | None = None,
    goals_md_path: Path | None = None,
    cfg: KitConfig | None = None,
) -> dict[str, Any]:
    existing = conn.execute("SELECT * FROM goals WHERE id = ?", (goal_id,)).fetchone()
    if not existing:
        raise KeyError(f"Goal id {goal_id} not found")
    updates: dict[str, Any] = {"updated_at": utc_now_iso()}
    if title is not None:
        updates["title"] = title.strip()
    if status is not None:
        if status not in GOAL_STATUSES:
            raise ValueError(f"Invalid status: {status}")
        updates["status"] = status
        if status == "done" and not existing["completed_at"]:
            updates["completed_at"] = updates["updated_at"]
    if priority is not None:
        if priority not in GOAL_PRIORITIES:
            raise ValueError(f"Invalid priority: {priority}")
        updates["priority"] = priority
    if thread_id is not None:
        updates["thread_id"] = thread_id.strip()
    if acceptance_check is not None:
        updates["acceptance_check"] = acceptance_check.strip()
    if notes is not None:
        updates["notes"] = notes.strip()
    if next_checkin_utc is not None:
        updates["next_checkin_utc"] = next_checkin_utc.strip()
    assigns = ", ".join(f"{k} = ?" for k in updates)
    vals = list(updates.values()) + [goal_id]
    conn.execute(f"UPDATE goals SET {assigns} WHERE id = ?", vals)
    conn.commit()
    sync_goals_markdown(conn, goals_md_path, cfg=cfg)
    row = conn.execute("SELECT * FROM goals WHERE id = ?", (goal_id,)).fetchone()
    return _row_to_dict(row)


def goal_complete(
    conn: sqlite3.Connection,
    goal_id: int,
    *,
    notes: str | None = None,
    goals_md_path: Path | None = None,
    cfg: KitConfig | None = None,
) -> dict[str, Any]:
    return goal_update(conn, goal_id, status="done", notes=notes, goals_md_path=goals_md_path, cfg=cfg)


def goal_next(conn: sqlite3.Connection, *, now_utc: str | None = None) -> dict[str, Any] | None:
    now_str = now_utc or utc_now_iso()
    active = goal_list(conn, status="active")
    if not active:
        return None
    def sort_key(g: dict[str, Any]) -> tuple[int, int, str, int]:
        due = 0 if (g["next_checkin_utc"] and g["next_checkin_utc"] <= now_str) else 1
        return (due, PRIORITY_RANK.get(g["priority"], 9), g["next_checkin_utc"] or "9999", g["id"])
    active.sort(key=sort_key)
    return active[0]


def _http_get_json(url: str, timeout: float = 2.0) -> tuple[bool, int, Any, str]:
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            status = getattr(resp, "status", 200)
            try:
                parsed = json.loads(raw) if raw.strip() else None
            except json.JSONDecodeError:
                parsed = raw[:200]
            return True, status, parsed, ""
    except urllib.error.HTTPError as exc:
        return False, exc.code, None, str(exc)
    except Exception as exc:
        return False, 0, None, str(exc)


def _restart_browser(
    browser_ctl: Path,
    *,
    python_exe: str | None = None,
    timeout: float = 20.0,
) -> bool:
    ctl = Path(browser_ctl)
    if not ctl.is_file():
        return False
    try:
        res = subprocess.run(
            [python_exe or sys.executable, "-I", "-B", str(ctl), "start", "--json"],
            creationflags=CREATE_NO_WINDOW,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        if res.returncode != 0:
            return False
        raw = (res.stdout or "").strip()
        if raw:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict) and parsed.get("ok") is False:
                    return False
            except json.JSONDecodeError:
                pass
        return True
    except Exception:
        return False


def _build_protected_regex(patterns: Sequence[str]) -> re.Pattern[str] | None:
    cleaned = [p.strip() for p in patterns if p and p.strip()]
    if not cleaned:
        return None
    return re.compile("|".join(re.escape(p) for p in cleaned), re.IGNORECASE)


def is_protected_thread(
    title: str,
    *,
    pinned_at: Any = None,
    pinned: Any = None,
    tags: Any = None,
    do_not_disturb: Any = None,
    protected_patterns: Sequence[str] | None = None,
    cfg: KitConfig | None = None,
) -> tuple[bool, str]:
    if do_not_disturb not in (None, "", 0, False, "0", "false", "False"):
        return True, "do_not_disturb"
    patterns = protected_patterns if protected_patterns is not None else (cfg or load_config()).protected_title_patterns
    prot_re = _build_protected_regex(patterns)
    tag_text = ""
    if isinstance(tags, (list, tuple, set)):
        tag_text = " ".join(str(t) for t in tags)
    elif tags is not None:
        tag_text = str(tags)
    if tag_text and prot_re is not None and prot_re.search(tag_text):
        return True, "protected_tag"
    if pinned_at is not None and str(pinned_at).strip():
        return True, "pinned"
    if pinned not in (None, "", 0, False, "0", "false", "False"):
        return True, "pinned"
    clean_title = str(title or "").strip()
    if clean_title:
        if clean_title.lower().startswith("[pinned]") or clean_title.startswith("\U0001f4cc"):
            return True, "pinned"
        if prot_re is not None and prot_re.search(clean_title):
            return True, "protected_title"
    return False, ""


def probe_t3_threads(
    state_db: Path | None = None,
    *,
    cfg: KitConfig | None = None,
) -> dict[str, Any]:
    c = cfg or load_config()
    resolved_db = Path(state_db) if state_db is not None else c.t3_state_db
    if not resolved_db.exists():
        return {"available": False, "active_count": 0, "failed": [], "error": "statev2.sqlite missing"}
    try:
        rconn = _open_readonly_sqlite(resolved_db, timeout=3.0)
        try:
            tables = {r[0] for r in rconn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            normalized_rows: list[dict[str, Any]] = []
            if "orchestration_v2_projection_threads" in tables:
                t_rows = rconn.execute(
                    """
                    SELECT thread_id, title, archived_at, deleted_at, updated_at, payload_json
                    FROM orchestration_v2_projection_threads
                    WHERE deleted_at IS NULL AND archived_at IS NULL
                    ORDER BY updated_at DESC
                    LIMIT 50
                    """
                ).fetchall()
                latest_runs: dict[str, dict[str, Any]] = {}
                if "orchestration_v2_projection_runs" in tables:
                    r_cols = {r[1] for r in rconn.execute("PRAGMA table_info(orchestration_v2_projection_runs)").fetchall()}
                    err_col = next((col for col in ("last_error", "error", "error_message") if col in r_cols), None)
                    err_expr = f"COALESCE(r.{err_col}, '') AS last_error" if err_col else "'' AS last_error"
                    run_rows = rconn.execute(
                        f"""
                        SELECT r.thread_id, r.status, r.completed_at, {err_expr}
                        FROM orchestration_v2_projection_runs r
                        INNER JOIN (
                            SELECT thread_id, MAX(ordinal) AS max_ord
                            FROM orchestration_v2_projection_runs
                            GROUP BY thread_id
                        ) m ON r.thread_id = m.thread_id AND r.ordinal = m.max_ord
                        """
                    ).fetchall()
                    for rr in run_rows:
                        latest_runs[rr["thread_id"]] = dict(rr)
                sessions: dict[str, dict[str, Any]] = {}
                if "projection_thread_sessions" in tables:
                    for sr in rconn.execute("SELECT thread_id, status, last_error FROM projection_thread_sessions").fetchall():
                        sessions[sr["thread_id"]] = dict(sr)
                for tr in t_rows:
                    payload: dict[str, Any] = {}
                    if tr["payload_json"]:
                        try:
                            parsed = json.loads(tr["payload_json"])
                            if isinstance(parsed, dict):
                                payload = parsed
                        except json.JSONDecodeError:
                            payload = {}
                    if payload.get("deletedAt") or payload.get("archivedAt"):
                        continue
                    tid = tr["thread_id"]
                    lrun = latest_runs.get(tid)
                    sess = sessions.get(tid)
                    if lrun is not None:
                        st_val = lrun.get("status") or ("running" if not lrun.get("completed_at") else "unknown")
                        err_val = lrun.get("last_error") or (sess.get("last_error") if sess else "") or ""
                    elif sess is not None:
                        st_val = sess.get("status") or "unknown"
                        err_val = sess.get("last_error") or ""
                    else:
                        st_val = "unknown"
                        err_val = ""
                    normalized_rows.append({
                        "thread_id": tid,
                        "title": tr["title"] or "",
                        "pinned_at": payload.get("pinnedAt"),
                        "pinned": payload.get("pinned"),
                        "tags": payload.get("tags"),
                        "do_not_disturb": payload.get("doNotDisturb"),
                        "session_status": st_val,
                        "last_error": err_val,
                    })
            elif "projection_threads" in tables and "projection_thread_sessions" in tables:
                t_tbl, s_tbl = "projection_threads", "projection_thread_sessions"
                t_cols = {r[1] for r in rconn.execute(f"PRAGMA table_info({t_tbl})").fetchall()}
                pinned_at_expr = "t.pinned_at" if "pinned_at" in t_cols else "NULL AS pinned_at"
                pinned_expr = "t.pinned" if "pinned" in t_cols else "NULL AS pinned"
                tags_expr = "t.tags" if "tags" in t_cols else "NULL AS tags"
                dnd_expr = "t.do_not_disturb" if "do_not_disturb" in t_cols else "NULL AS do_not_disturb"
                rows = rconn.execute(
                    f"""
                    SELECT t.thread_id, t.title, t.updated_at,
                           {pinned_at_expr}, {pinned_expr}, {tags_expr}, {dnd_expr},
                           COALESCE(s.status, 'unknown') AS session_status,
                           COALESCE(s.last_error, '') AS last_error
                    FROM {t_tbl} t
                    LEFT JOIN {s_tbl} s ON s.thread_id = t.thread_id
                    WHERE t.deleted_at IS NULL AND t.archived_at IS NULL
                    ORDER BY t.updated_at DESC
                    LIMIT 50
                    """
                ).fetchall()
                normalized_rows = [dict(r) for r in rows]
            elif "threads" in tables and "thread_sessions" in tables:
                t_tbl, s_tbl = "threads", "thread_sessions"
                t_cols = {r[1] for r in rconn.execute(f"PRAGMA table_info({t_tbl})").fetchall()}
                pinned_at_expr = "t.pinned_at" if "pinned_at" in t_cols else "NULL AS pinned_at"
                pinned_expr = "t.pinned" if "pinned" in t_cols else "NULL AS pinned"
                tags_expr = "t.tags" if "tags" in t_cols else "NULL AS tags"
                dnd_expr = "t.do_not_disturb" if "do_not_disturb" in t_cols else "NULL AS do_not_disturb"
                rows = rconn.execute(
                    f"""
                    SELECT t.thread_id, t.title, t.updated_at,
                           {pinned_at_expr}, {pinned_expr}, {tags_expr}, {dnd_expr},
                           COALESCE(s.status, 'unknown') AS session_status,
                           COALESCE(s.last_error, '') AS last_error
                    FROM {t_tbl} t
                    LEFT JOIN {s_tbl} s ON s.thread_id = t.thread_id
                    WHERE t.deleted_at IS NULL AND t.archived_at IS NULL
                    ORDER BY t.updated_at DESC
                    LIMIT 50
                    """
                ).fetchall()
                normalized_rows = [dict(r) for r in rows]
            else:
                return {"available": False, "active_count": 0, "failed": [], "error": "thread tables missing"}
        finally:
            rconn.close()

        failed: list[dict[str, Any]] = []
        skipped_protected: list[dict[str, Any]] = []
        active_count = 0
        for r in normalized_rows:
            prot, reason = is_protected_thread(
                r["title"] or "",
                pinned_at=r["pinned_at"],
                pinned=r["pinned"],
                tags=r["tags"],
                do_not_disturb=r["do_not_disturb"],
                cfg=c,
            )
            if prot:
                skipped_protected.append({
                    "thread_id": r["thread_id"],
                    "title": r["title"],
                    "reason": reason,
                })
                continue
            st = str(r["session_status"] or "").lower()
            err = _redact_secrets(str(r["last_error"] or "").strip())
            if st in ("running", "working", "ready", "waiting", "queued", "pending", "in_progress", "starting"):
                active_count += 1
            if st in ("error", "failed", "blocked", "errored") or err:
                failed.append({
                    "thread_id": r["thread_id"],
                    "title": r["title"],
                    "status": r["session_status"],
                    "last_error": err[:200],
                })
        return {
            "available": True,
            "total_open": len(normalized_rows),
            "active_count": active_count,
            "failed": failed,
            "protected_skipped": len(skipped_protected),
            "skipped_protected": skipped_protected,
        }
    except Exception as exc:
        return {"available": False, "active_count": 0, "failed": [], "error": str(exc)}


def probe_missing_project_icons(
    state_db: Path | None = None,
    *,
    include_favicons: bool = False,
    cfg: KitConfig | None = None,
) -> list[dict[str, Any]]:
    c = cfg or load_config()
    resolved_db = Path(state_db) if state_db is not None else c.t3_state_db
    if not resolved_db.exists():
        return []
    try:
        rconn = _open_readonly_sqlite(resolved_db, timeout=3.0)
        try:
            tables = {r[0] for r in rconn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            if "projection_projects" not in tables:
                return []
            rows = rconn.execute(
                """
                SELECT project_id, title, project_icon_json, favicon_path
                FROM projection_projects
                WHERE deleted_at IS NULL AND archived_at IS NULL
                ORDER BY project_id ASC
                """
            ).fetchall()
        finally:
            rconn.close()
        missing: list[dict[str, Any]] = []
        for r in rows:
            raw_icon = r["project_icon_json"]
            if raw_icon is not None and str(raw_icon).strip():
                continue
            favicon = r["favicon_path"]
            if (not include_favicons) and (favicon is not None and str(favicon).strip()):
                continue
            missing.append({"project_id": r["project_id"], "title": r["title"]})
        return missing
    except Exception:
        return []


def probe_watchdog(status_path: Path | None = None, *, cfg: KitConfig | None = None) -> dict[str, Any]:
    c = cfg or load_config()
    resolved = Path(status_path) if status_path is not None else c.watchdog_status_path
    if not resolved.exists():
        return {"available": False, "pressure_band": "UNKNOWN"}
    try:
        data = json.loads(resolved.read_text(encoding="utf-8"))
        return {"available": True, **data}
    except Exception as exc:
        return {"available": False, "pressure_band": "ERROR", "error": str(exc)}


def compute_alert_fingerprint(
    kind: str,
    key: str,
    _ignored_summary: str = "",
    *,
    state: str = "",
) -> str:
    norm_kind = str(kind).strip()
    norm_key = str(key).strip()
    norm_state = str(state).strip()
    payload_str = f"{norm_kind}|{norm_key}|{norm_state}" if norm_state else f"{norm_kind}|{norm_key}"
    return hashlib.sha256(payload_str.encode("utf-8")).hexdigest()


def push_ntfy(
    ntfy_url: str,
    title: str,
    body: str,
    *,
    priority: str = "default",
    tags: str = "robot",
    timeout: float = 3.0,
) -> tuple[bool, str]:
    if not (ntfy_url or "").strip():
        return False, "ntfy_not_configured"
    req = urllib.request.Request(
        ntfy_url,
        data=body.encode("utf-8"),
        method="POST",
        headers={
            "Title": title,
            "Priority": priority,
            "Tags": tags,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return True, f"http={getattr(resp, 'status', 200)}"
    except Exception as exc:
        return False, str(exc)


def dispatch_alert_with_dedup(
    conn: sqlite3.Connection,
    *,
    kind: str,
    key: str,
    title: str,
    body: str,
    state: str = "",
    severity: str = "high",
    ntfy_url: str | None = None,
    cooldown_seconds: int = 3600,
    dry_run: bool = False,
    sender=push_ntfy,
    cfg: KitConfig | None = None,
) -> dict[str, Any]:
    c = cfg or load_config()
    target_ntfy = (ntfy_url if ntfy_url is not None else c.ntfy_url).strip()
    fp = compute_alert_fingerprint(kind, key, state=state)
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    row = conn.execute("SELECT * FROM alert_dedup WHERE fingerprint = ?", (fp,)).fetchone()
    if row is not None:
        last_dt = datetime.strptime(row["last_sent_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        elapsed = (now_dt - last_dt).total_seconds()
        if elapsed < cooldown_seconds:
            conn.execute(
                "UPDATE alert_dedup SET body = ?, hit_count = hit_count + 1 WHERE fingerprint = ?",
                (body, fp),
            )
            conn.commit()
            return {"fingerprint": fp, "sent": False, "suppressed": True, "cooldown_remaining_s": int(cooldown_seconds - elapsed)}

    sent = False
    detail = "dry_run"
    if not dry_run:
        if not target_ntfy:
            detail = "ntfy_not_configured"
        else:
            sent, detail = sender(target_ntfy, title, body, priority=severity)
    if row is None:
        conn.execute(
            """
            INSERT INTO alert_dedup (fingerprint, kind, title, body, severity, first_sent_at, last_sent_at, last_state, hit_count)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
            """,
            (fp, kind, title, body, severity, now_iso, now_iso, detail),
        )
    else:
        conn.execute(
            """
            UPDATE alert_dedup
            SET title = ?, body = ?, severity = ?, last_sent_at = ?, last_state = ?, hit_count = hit_count + 1
            WHERE fingerprint = ?
            """,
            (title, body, severity, now_iso, detail, fp),
        )
    conn.commit()
    return {"fingerprint": fp, "sent": sent, "suppressed": False, "detail": detail}


def collect_snapshot(
    conn: sqlite3.Connection,
    *,
    t3_url: str | None = None,
    gemproxy_url: str | None = None,
    gemproxy_fast_url: str | None = None,
    browser_enabled: bool | None = None,
    browser_url: str | None = None,
    browser_ctl: Path | None = None,
    watchdog_path: Path | None = None,
    state_db: Path | None = None,
    auto_restart_browser: bool = False,
    http_getter=_http_get_json,
    browser_restarter=_restart_browser,
    cfg: KitConfig | None = None,
) -> dict[str, Any]:
    c = cfg or load_config()
    target_t3 = (t3_url if t3_url is not None else c.t3_server_url).rstrip("/") + "/"
    target_gp = _health_url(gemproxy_url if gemproxy_url is not None else c.gemproxy_url)
    target_gpf = _health_url(gemproxy_fast_url if gemproxy_fast_url is not None else c.gemproxy_fast_url)
    br_enabled = c.browser_enabled if browser_enabled is None else bool(browser_enabled)
    target_br = browser_url if browser_url is not None else f"http://127.0.0.1:{c.browser_cdp_port}/json/version"
    target_br_ctl = Path(browser_ctl) if browser_ctl is not None else (c.browser_root_dir / "browser_ctl.py")

    t3_ok, t3_code, _, t3_err = http_getter(target_t3, 2.0)
    gp_ok, gp_code, gp_data, gp_err = http_getter(target_gp, 2.0) if target_gp else (False, 0, None, "not_configured")

    services: dict[str, Any] = {
        "t3": {"up": t3_ok, "code": t3_code, "error": t3_err},
    }
    watchdog = probe_watchdog(watchdog_path, cfg=c)
    threads = probe_t3_threads(state_db, cfg=c)
    missing_project_icons = probe_missing_project_icons(state_db, cfg=c)
    due_goals = goal_list(conn, due_only=True)
    active_goals = goal_list(conn, status="active")
    pinned_memories = memory_pinned_context(conn)

    gp_auth = "unknown"
    gp_auth_err = None
    if isinstance(gp_data, dict):
        gp_auth = str(gp_data.get("auth_state") or gp_data.get("status") or "unknown")
        gp_auth_err = gp_data.get("last_auth_error")
    if isinstance(watchdog.get("connector"), dict) and watchdog["connector"].get("sso_reauth_needed"):
        gp_auth = "signed_out"
    services["gemproxy"] = {
        "up": gp_ok,
        "code": gp_code,
        "auth_state": gp_auth,
        "last_auth_error": gp_auth_err,
        "error": gp_err,
    }

    if target_gpf:
        gpf_ok, gpf_code, gpf_data, gpf_err = http_getter(target_gpf, 2.0)
        gpf_auth = "unknown"
        gpf_auth_err = None
        if isinstance(gpf_data, dict):
            gpf_auth = str(gpf_data.get("auth_state") or gpf_data.get("status") or "unknown")
            gpf_auth_err = gpf_data.get("last_auth_error")
        services["gemproxy_fast"] = {
            "enabled": True,
            "up": gpf_ok,
            "code": gpf_code,
            "auth_state": gpf_auth,
            "last_auth_error": gpf_auth_err,
            "error": gpf_err,
        }

    if br_enabled:
        br_ok, br_code, _, br_err = http_getter(target_br, 2.0)
        browser_restarted = False
        if not br_ok and auto_restart_browser and target_br_ctl.is_file():
            browser_restarted = browser_restarter(target_br_ctl)
            if browser_restarted:
                time.sleep(1.5)
                br_ok, br_code, _, br_err = http_getter(target_br, 2.0)
        services["browser"] = {
            "enabled": True,
            "up": br_ok,
            "code": br_code,
            "restarted": browser_restarted,
            "error": br_err,
        }

    return {
        "timestamp_utc": utc_now_iso(),
        "host_name": c.host_name,
        "services": services,
        "watchdog": watchdog,
        "threads": threads,
        "missing_project_icons": missing_project_icons,
        "missing_project_icons_count": len(missing_project_icons),
        "goals": {
            "active_count": len(active_goals),
            "due_count": len(due_goals),
            "due": due_goals,
            "top_active": active_goals[:5],
        },
        "pinned_memories": pinned_memories,
    }


def run_heartbeat(
    conn: sqlite3.Connection,
    *,
    ntfy_url: str | None = None,
    cooldown_seconds: int = 3600,
    dry_run: bool = False,
    auto_restart_browser: bool = True,
    acute_disk_gb: float = 5.0,
    sender=push_ntfy,
    cfg: KitConfig | None = None,
    **probe_kwargs: Any,
) -> dict[str, Any]:
    c = cfg or load_config()
    snap = collect_snapshot(conn, auto_restart_browser=auto_restart_browser, cfg=c, **probe_kwargs)
    alerts: list[dict[str, Any]] = []

    svcs = snap["services"]
    if not svcs["t3"]["up"]:
        alerts.append({"kind": "service_down", "key": "t3", "title": f"{c.host_name}: T3 Code down", "body": f"T3 unreachable ({svcs['t3']['error']})", "severity": "urgent"})
    if not svcs["gemproxy"]["up"]:
        alerts.append({"kind": "service_down", "key": "gemproxy", "title": f"{c.host_name}: gemproxy down", "body": f"gemproxy unreachable ({svcs['gemproxy']['error']})", "severity": "high"})
    elif svcs["gemproxy"]["auth_state"] == "signed_out" or svcs["gemproxy"]["last_auth_error"]:
        alerts.append({"kind": "sso_reauth", "key": "gemproxy", "title": f"{c.host_name}: SSO re-auth needed", "body": f"gemproxy auth_state={svcs['gemproxy']['auth_state']} err={svcs['gemproxy']['last_auth_error']}", "severity": "urgent"})
    if "gemproxy_fast" in svcs:
        gpf = svcs["gemproxy_fast"]
        if not gpf["up"]:
            alerts.append({"kind": "service_down", "key": "gemproxy_fast", "title": f"{c.host_name}: gemproxy fast-lane down", "body": f"gemproxy fast-lane unreachable ({gpf['error']})", "severity": "high"})
        elif gpf["auth_state"] == "signed_out" or gpf["last_auth_error"]:
            alerts.append({"kind": "sso_reauth", "key": "gemproxy_fast", "title": f"{c.host_name}: fast-lane SSO re-auth needed", "body": f"gemproxy fast-lane auth_state={gpf['auth_state']} err={gpf['last_auth_error']}", "severity": "urgent"})
    if "browser" in svcs and not svcs["browser"]["up"]:
        alerts.append({"kind": "service_down", "key": "browser", "title": f"{c.host_name}: browser CDP down", "body": f"CDP :{c.browser_cdp_port} unreachable ({svcs['browser']['error']})", "severity": "high"})

    wd = snap["watchdog"]
    if "free_disk_gb" in wd:
        free_gb = float(wd["free_disk_gb"])
        if free_gb < acute_disk_gb:
            alerts.append({"kind": "acute_disk", "key": "system", "title": f"{c.host_name}: Disk low", "body": f"System drive: {free_gb:.2f} GB free", "severity": "urgent"})
    for disk in wd.get("disks", []):
        free_gb = float(disk.get("free_gb", 999.0))
        if free_gb < acute_disk_gb:
            drive_id = str(disk.get("drive", "disk"))
            alerts.append({"kind": "acute_disk", "key": drive_id, "title": f"{c.host_name}: Disk {drive_id} low", "body": f"Drive {drive_id}: {free_gb:.2f} GB free", "severity": "urgent"})

    for thr in snap["threads"].get("failed", []):
        safe_err = _redact_secrets(str(thr.get("last_error") or "")) or "check thread"
        alerts.append({"kind": "thread_failed", "key": thr["thread_id"], "title": f"{c.host_name}: T3 thread failed", "body": f"{thr['title']} ({thr['status']}): {safe_err}", "severity": "high"})

    for g in snap["goals"]["due"]:
        alerts.append({"kind": "goal_due", "key": str(g["id"]), "title": f"{c.host_name}: Goal {g['priority']} due", "body": f"#{g['id']} {g['title']} (due {g['next_checkin_utc']})", "severity": "default"})

    dispatched: list[dict[str, Any]] = []
    sent_count = 0
    for a in alerts:
        a["body"] = _redact_secrets(str(a["body"]))
        res = dispatch_alert_with_dedup(
            conn,
            kind=a["kind"],
            key=a["key"],
            title=a["title"],
            body=a["body"],
            severity=a["severity"],
            ntfy_url=ntfy_url,
            cooldown_seconds=cooldown_seconds,
            dry_run=dry_run,
            sender=sender,
            cfg=c,
        )
        if res.get("sent"):
            sent_count += 1
        dispatched.append({**a, **res})

    redacted_snap = _redact_obj(snap)
    conn.execute(
        "INSERT INTO heartbeat_runs (ran_at, summary_json, alerts_triggered, alerts_sent) VALUES (?, ?, ?, ?)",
        (redacted_snap["timestamp_utc"], json.dumps(redacted_snap), len(alerts), sent_count),
    )
    conn.commit()
    return {"snapshot": redacted_snap, "alerts_triggered": len(alerts), "alerts_sent": sent_count, "dispatched": dispatched}


def render_briefing_markdown(snap: dict[str, Any]) -> str:
    wd = snap["watchdog"]
    ram_str = f"{wd['avail_ram_gb']} GB avail" if "avail_ram_gb" in wd else f"{wd.get('ram', {}).get('used_pct', '?')}% used"
    disk_str = f"{wd['free_disk_gb']} GB free" if "free_disk_gb" in wd else "? GB free"
    svcs = snap["services"]
    host = snap.get("host_name") or "local-host"
    t3_s = "UP" if svcs["t3"]["up"] else "DOWN"
    gp_s = f"UP ({svcs['gemproxy']['auth_state']})" if svcs["gemproxy"]["up"] else "DOWN"
    svc_parts = [f"T3 `{t3_s}`", f"gemproxy `{gp_s}`"]
    if "gemproxy_fast" in svcs:
        gpf = svcs["gemproxy_fast"]
        gpf_s = f"UP ({gpf['auth_state']})" if gpf["up"] else "DOWN"
        svc_parts.append(f"fast `{gpf_s}`")
    if "browser" in svcs:
        br_s = "UP" if svcs["browser"]["up"] else "DOWN"
        svc_parts.append(f"browser `{br_s}`")
    svc_parts.append(f"Threads: {snap['threads'].get('active_count', 0)} open, {len(snap['threads'].get('failed', []))} failed")
    lines = [
        f"# Always-On T3 Briefing ({snap['timestamp_utc']})",
        f"Host: `{host}` | Pressure: **{wd.get('pressure_band', 'UNKNOWN')}** | RAM: {ram_str} | Disk: {disk_str}",
        "Services: " + " | ".join(svc_parts),
        "",
        f"## Goals ({snap['goals']['active_count']} active, {snap['goals']['due_count']} due)",
    ]
    for g in snap["goals"]["top_active"]:
        due_tag = f" [due {g['next_checkin_utc']}]" if g["next_checkin_utc"] else ""
        lines.append(f"- [{g['priority']}] #{g['id']} {g['title']}{due_tag}")
    if not snap["goals"]["top_active"]:
        lines.append("- None")
    if snap["pinned_memories"]:
        lines.extend(["", "## Pinned Context"])
        for m in snap["pinned_memories"][:5]:
            lines.append(f"- **{m['title']}**: {m['body']}")
    return "\n".join(lines)


def _parse_utc_iso(ts: str) -> datetime:
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def peer_circuit_get(
    conn: sqlite3.Connection,
    peer_id: str | None = None,
    *,
    failure_threshold: int = 3,
    cooldown_seconds: int = 60,
    now_dt: datetime | None = None,
    cfg: KitConfig | None = None,
) -> dict[str, Any]:
    pid = (peer_id or _default_peer_id(cfg)).strip() or "peer"
    now = now_dt or datetime.now(timezone.utc)
    now_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    row = conn.execute("SELECT * FROM peer_circuit_state WHERE peer_id = ?", (pid,)).fetchone()
    if row is None:
        conn.execute(
            """
            INSERT INTO peer_circuit_state (
                peer_id, state, failure_count, failure_threshold, cooldown_seconds, updated_at
            ) VALUES (?, 'CLOSED', 0, ?, ?, ?)
            """,
            (pid, int(failure_threshold), int(cooldown_seconds), now_iso),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM peer_circuit_state WHERE peer_id = ?", (pid,)).fetchone()
    data = _row_to_dict(row)
    if data["state"] == "OPEN" and data["opened_at"]:
        opened = _parse_utc_iso(data["opened_at"])
        if (now - opened).total_seconds() >= int(data["cooldown_seconds"]):
            conn.execute(
                "UPDATE peer_circuit_state SET state = 'HALF_OPEN', updated_at = ? WHERE peer_id = ?",
                (now_iso, pid),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM peer_circuit_state WHERE peer_id = ?", (pid,)).fetchone()
            data = _row_to_dict(row)
    return data


def peer_circuit_record_success(
    conn: sqlite3.Connection,
    peer_id: str | None = None,
    *,
    now_dt: datetime | None = None,
    cfg: KitConfig | None = None,
) -> dict[str, Any]:
    pid = (peer_id or _default_peer_id(cfg)).strip() or "peer"
    now = now_dt or datetime.now(timezone.utc)
    now_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    peer_circuit_get(conn, pid, now_dt=now, cfg=cfg)
    conn.execute(
        """
        UPDATE peer_circuit_state
        SET state = 'CLOSED', failure_count = 0, opened_at = '',
            last_success_at = ?, last_error = '', updated_at = ?
        WHERE peer_id = ?
        """,
        (now_iso, now_iso, pid),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM peer_circuit_state WHERE peer_id = ?", (pid,)).fetchone()
    return _row_to_dict(row)


def peer_circuit_record_failure(
    conn: sqlite3.Connection,
    peer_id: str | None = None,
    error: str = "",
    *,
    failure_threshold: int = 3,
    cooldown_seconds: int = 60,
    now_dt: datetime | None = None,
    cfg: KitConfig | None = None,
) -> dict[str, Any]:
    pid = (peer_id or _default_peer_id(cfg)).strip() or "peer"
    now = now_dt or datetime.now(timezone.utc)
    now_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    cur_state = peer_circuit_get(
        conn,
        pid,
        failure_threshold=failure_threshold,
        cooldown_seconds=cooldown_seconds,
        now_dt=now,
        cfg=cfg,
    )
    threshold = int(cur_state["failure_threshold"] or failure_threshold)
    new_failures = int(cur_state["failure_count"]) + 1
    if cur_state["state"] == "HALF_OPEN" or new_failures >= threshold:
        new_state = "OPEN"
        opened_at = now_iso
    else:
        new_state = "CLOSED"
        opened_at = ""
    conn.execute(
        """
        UPDATE peer_circuit_state
        SET state = ?, failure_count = ?, opened_at = ?, last_failure_at = ?, last_error = ?, updated_at = ?
        WHERE peer_id = ?
        """,
        (new_state, new_failures, opened_at, now_iso, str(error)[:500], now_iso, pid),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM peer_circuit_state WHERE peer_id = ?", (pid,)).fetchone()
    return _row_to_dict(row)


def peer_circuit_reset(
    conn: sqlite3.Connection,
    peer_id: str | None = None,
    *,
    now_dt: datetime | None = None,
    cfg: KitConfig | None = None,
) -> dict[str, Any]:
    pid = (peer_id or _default_peer_id(cfg)).strip() or "peer"
    now = now_dt or datetime.now(timezone.utc)
    now_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    peer_circuit_get(conn, pid, now_dt=now, cfg=cfg)
    conn.execute(
        """
        UPDATE peer_circuit_state
        SET state = 'CLOSED', failure_count = 0, opened_at = '', last_error = '', updated_at = ?
        WHERE peer_id = ?
        """,
        (now_iso, pid),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM peer_circuit_state WHERE peer_id = ?", (pid,)).fetchone()
    return _row_to_dict(row)


def peer_outbox_enqueue(
    conn: sqlite3.Connection,
    *,
    peer_id: str | None = None,
    kind: str = "dispatch",
    payload: dict[str, Any] | str,
    cfg: KitConfig | None = None,
) -> dict[str, Any]:
    pid = (peer_id or _default_peer_id(cfg)).strip() or "peer"
    if isinstance(payload, str):
        try:
            parsed = json.loads(payload)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON payload: {exc}") from exc
        payload_json = json.dumps(parsed, separators=(",", ":"))
    else:
        payload_json = json.dumps(payload, separators=(",", ":"))
    now = utc_now_iso()
    cur = conn.execute(
        """
        INSERT INTO peer_outbox (peer_id, kind, payload_json, status, attempts, last_error, created_at, updated_at, sent_at)
        VALUES (?, ?, ?, 'queued', 0, '', ?, ?, '')
        """,
        (pid, kind.strip() or "dispatch", payload_json, now, now),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM peer_outbox WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _row_to_dict(row)


def peer_outbox_list(
    conn: sqlite3.Connection,
    *,
    peer_id: str | None = None,
    status: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1 or limit > 10000:
        raise ValueError(f"--limit must be an integer in 1..10000, got {limit!r}")
    if status is not None and status not in OUTBOX_STATUSES:
        raise ValueError(f"Invalid outbox status: {status}")
    sql = "SELECT * FROM peer_outbox"
    clauses: list[str] = []
    params: list[Any] = []
    if peer_id:
        clauses.append("peer_id = ?")
        params.append(peer_id)
    if status:
        clauses.append("status = ?")
        params.append(status)
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY id ASC LIMIT ?"
    params.append(limit)
    return [_row_to_dict(r) for r in conn.execute(sql, params).fetchall()]


def _http_post_peer(peer_url: str, item: dict[str, Any], timeout: float = 3.0) -> tuple[bool, str]:
    body = json.dumps({
        "id": item["id"],
        "peer_id": item["peer_id"],
        "kind": item["kind"],
        "payload": json.loads(item["payload_json"]),
    }, separators=(",", ":")).encode("utf-8")
    req = urllib.request.Request(
        peer_url,
        data=body,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return True, f"http={getattr(resp, 'status', 200)}"
    except Exception as exc:
        return False, str(exc)


def peer_outbox_drain(
    conn: sqlite3.Connection,
    *,
    peer_id: str | None = None,
    peer_url: str | None = None,
    sender=_http_post_peer,
    probe=_http_get_json,
    limit: int = 50,
    max_attempts: int = 5,
    failure_threshold: int = 3,
    cooldown_seconds: int = 60,
    now_dt: datetime | None = None,
    cfg: KitConfig | None = None,
) -> dict[str, Any]:
    pid = (peer_id or _default_peer_id(cfg)).strip() or "peer"
    target_url = (peer_url if peer_url is not None else os.environ.get("T3_KIT_PEER_URL", "")).strip()
    if not target_url:
        raise ValueError("peer_url is required; pass --peer-url or set T3_KIT_PEER_URL.")
    now = now_dt or datetime.now(timezone.utc)
    now_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    circuit = peer_circuit_get(
        conn,
        pid,
        failure_threshold=failure_threshold,
        cooldown_seconds=cooldown_seconds,
        now_dt=now,
        cfg=cfg,
    )
    queued_count = int(
        conn.execute(
            "SELECT COUNT(*) FROM peer_outbox WHERE peer_id = ? AND status = 'queued'",
            (pid,),
        ).fetchone()[0]
    )
    if circuit["state"] == "OPEN":
        return {
            "peer_id": pid,
            "circuit": circuit,
            "drained": 0,
            "failed": 0,
            "skipped_open": True,
            "remaining": queued_count,
        }

    items = peer_outbox_list(conn, peer_id=pid, status="queued", limit=limit)
    if not items:
        if circuit["state"] == "HALF_OPEN":
            ok, _, _, err = probe(target_url, 2.0)
            if ok:
                circuit = peer_circuit_record_success(conn, pid, now_dt=now, cfg=cfg)
            else:
                circuit = peer_circuit_record_failure(
                    conn,
                    pid,
                    error=err,
                    failure_threshold=failure_threshold,
                    cooldown_seconds=cooldown_seconds,
                    now_dt=now,
                    cfg=cfg,
                )
        return {
            "peer_id": pid,
            "circuit": circuit,
            "drained": 0,
            "failed": 0,
            "skipped_open": False,
            "remaining": 0,
        }

    drained = 0
    failed = 0
    for item in items:
        ok, detail = sender(target_url, item)
        if ok:
            conn.execute(
                """
                UPDATE peer_outbox
                SET status = 'sent', attempts = attempts + 1, last_error = '', updated_at = ?, sent_at = ?
                WHERE id = ?
                """,
                (now_iso, now_iso, item["id"]),
            )
            conn.commit()
            circuit = peer_circuit_record_success(conn, pid, now_dt=now, cfg=cfg)
            drained += 1
        else:
            new_attempts = int(item["attempts"]) + 1
            new_status = "failed" if new_attempts >= max_attempts else "queued"
            conn.execute(
                """
                UPDATE peer_outbox
                SET status = ?, attempts = ?, last_error = ?, updated_at = ?
                WHERE id = ?
                """,
                (new_status, new_attempts, str(detail)[:500], now_iso, item["id"]),
            )
            conn.commit()
            circuit = peer_circuit_record_failure(
                conn,
                pid,
                error=str(detail),
                failure_threshold=failure_threshold,
                cooldown_seconds=cooldown_seconds,
                now_dt=now,
                cfg=cfg,
            )
            failed += 1
            if circuit["state"] == "OPEN":
                break

    remaining = int(
        conn.execute(
            "SELECT COUNT(*) FROM peer_outbox WHERE peer_id = ? AND status = 'queued'",
            (pid,),
        ).fetchone()[0]
    )
    return {
        "peer_id": pid,
        "circuit": circuit,
        "drained": drained,
        "failed": failed,
        "skipped_open": False,
        "remaining": remaining,
    }


def span_record(
    conn: sqlite3.Connection,
    *,
    agent_name: str,
    operation: str,
    status: str = "ok",
    span_id: str | None = None,
    trace_id: str = "",
    parent_span_id: str = "",
    started_at: str | None = None,
    ended_at: str = "",
    duration_ms: float = 0.0,
    metadata: dict[str, Any] | str | None = None,
    error: str = "",
) -> dict[str, Any]:
    if status not in SPAN_STATUSES:
        raise ValueError(f"Invalid span status: {status}")
    sid = (span_id or f"span-{uuid.uuid4().hex[:12]}").strip()
    start_iso = started_at or utc_now_iso()
    if metadata is None:
        meta_json = "{}"
    elif isinstance(metadata, str):
        meta_json = json.dumps(json.loads(metadata), separators=(",", ":"))
    else:
        meta_json = json.dumps(metadata, separators=(",", ":"))
    conn.execute(
        """
        INSERT INTO agent_spans (
            span_id, trace_id, parent_span_id, agent_name, operation, status,
            started_at, ended_at, duration_ms, metadata_json, error
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(span_id) DO UPDATE SET
            status = excluded.status,
            ended_at = excluded.ended_at,
            duration_ms = excluded.duration_ms,
            metadata_json = excluded.metadata_json,
            error = excluded.error
        """,
        (
            sid,
            trace_id.strip(),
            parent_span_id.strip(),
            agent_name.strip(),
            operation.strip(),
            status,
            start_iso,
            ended_at,
            float(duration_ms),
            meta_json,
            str(error)[:500],
        ),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM agent_spans WHERE span_id = ?", (sid,)).fetchone()
    return _row_to_dict(row)


def span_finish(
    conn: sqlite3.Connection,
    span_id: str,
    *,
    status: str = "ok",
    ended_at: str | None = None,
    duration_ms: float | None = None,
    metadata: dict[str, Any] | None = None,
    error: str = "",
) -> dict[str, Any]:
    if status not in SPAN_STATUSES:
        raise ValueError(f"Invalid span status: {status}")
    existing = conn.execute("SELECT * FROM agent_spans WHERE span_id = ?", (span_id,)).fetchone()
    if existing is None:
        raise KeyError(f"Span {span_id!r} not found")
    end_iso = ended_at or utc_now_iso()
    if duration_ms is None:
        try:
            dur = max(0.0, (_parse_utc_iso(end_iso) - _parse_utc_iso(existing["started_at"])).total_seconds() * 1000.0)
        except Exception:
            dur = 0.0
    else:
        dur = float(duration_ms)
    meta_json = existing["metadata_json"] if metadata is None else json.dumps(metadata, separators=(",", ":"))
    conn.execute(
        """
        UPDATE agent_spans
        SET status = ?, ended_at = ?, duration_ms = ?, metadata_json = ?, error = ?
        WHERE span_id = ?
        """,
        (status, end_iso, dur, meta_json, str(error)[:500], span_id),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM agent_spans WHERE span_id = ?", (span_id,)).fetchone()
    return _row_to_dict(row)


def span_list(
    conn: sqlite3.Connection,
    *,
    trace_id: str | None = None,
    agent_name: str | None = None,
    status: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1 or limit > 10000:
        raise ValueError(f"--limit must be an integer in 1..10000, got {limit!r}")
    sql = "SELECT * FROM agent_spans"
    clauses: list[str] = []
    params: list[Any] = []
    if trace_id:
        clauses.append("trace_id = ?")
        params.append(trace_id)
    if agent_name:
        clauses.append("agent_name = ?")
        params.append(agent_name)
    if status:
        clauses.append("status = ?")
        params.append(status)
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY started_at DESC, id DESC LIMIT ?"
    params.append(limit)
    return [_row_to_dict(r) for r in conn.execute(sql, params).fetchall()]


def span_prune(
    conn: sqlite3.Connection,
    *,
    retention_days: int = 30,
    now_dt: datetime | None = None,
) -> dict[str, Any]:
    if isinstance(retention_days, bool) or not isinstance(retention_days, int) or retention_days < 1:
        raise ValueError(f"retention_days must be >= 1, got {retention_days!r}")
    now = now_dt or datetime.now(timezone.utc)
    cutoff_iso = (now - timedelta(days=retention_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    cur = conn.execute("DELETE FROM agent_spans WHERE started_at < ?", (cutoff_iso,))
    conn.commit()
    return {"deleted": cur.rowcount, "cutoff_utc": cutoff_iso, "retention_days": retention_days}


def build_parser(cfg: KitConfig | None = None) -> argparse.ArgumentParser:
    c = cfg or load_config()
    default_peer = _default_peer_id(c)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", default=argparse.SUPPRESS, help="Optional path to config.toml")

    parser = argparse.ArgumentParser(description="Always-On T3 persistent state engine", parents=[common])
    parser.add_argument("--db", default=str(c.boss_db_path), help="Path to boss_state.sqlite3")
    parser.add_argument("--goals-md", default=str(c.goals_md_path), help="Path to GOALS.md")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    sub = parser.add_subparsers(dest="command", required=True)

    mem_p = sub.add_parser("memory", parents=[common], help="Persistent FTS5 memory")
    mem_p.add_argument("--json", action="store_true", dest="sub_json")
    mem_sub = mem_p.add_subparsers(dest="mem_cmd", required=True)

    m_add = mem_sub.add_parser("add", parents=[common])
    m_add.add_argument("--kind", required=True, choices=MEMORY_KINDS)
    m_add.add_argument("--title", required=True)
    m_add.add_argument("--body", required=True)
    m_add.add_argument("--tags", default="")
    m_add.add_argument("--pin", action="store_true")
    m_add.add_argument("--json", action="store_true", dest="leaf_json")

    m_search = mem_sub.add_parser("search", parents=[common])
    m_search.add_argument("query")
    m_search.add_argument("--limit", type=int, default=10)
    m_search.add_argument("--kind", choices=MEMORY_KINDS)
    m_search.add_argument("--json", action="store_true", dest="leaf_json")

    m_recent = mem_sub.add_parser("recent", parents=[common])
    m_recent.add_argument("--limit", type=int, default=10)
    m_recent.add_argument("--kind", choices=MEMORY_KINDS)
    m_recent.add_argument("--json", action="store_true", dest="leaf_json")

    m_pin = mem_sub.add_parser("pin", parents=[common])
    m_pin.add_argument("id", type=int)
    m_pin.add_argument("--json", action="store_true", dest="leaf_json")

    m_unpin = mem_sub.add_parser("unpin", parents=[common])
    m_unpin.add_argument("id", type=int)
    m_unpin.add_argument("--json", action="store_true", dest="leaf_json")

    goal_p = sub.add_parser("goal", parents=[common], help="Standing goals and task queue")
    goal_p.add_argument("--json", action="store_true", dest="sub_json")
    goal_sub = goal_p.add_subparsers(dest="goal_cmd", required=True)

    g_add = goal_sub.add_parser("add", parents=[common])
    g_add.add_argument("--title", required=True)
    g_add.add_argument("--priority", default="P2", choices=GOAL_PRIORITIES)
    g_add.add_argument("--status", default="active", choices=GOAL_STATUSES)
    g_add.add_argument("--thread-id", default="")
    g_add.add_argument("--acceptance-check", default="")
    g_add.add_argument("--notes", default="")
    g_add.add_argument("--next-checkin-utc", default="")
    g_add.add_argument("--json", action="store_true", dest="leaf_json")

    g_list = goal_sub.add_parser("list", parents=[common])
    g_list.add_argument("--status", choices=GOAL_STATUSES)
    g_list.add_argument("--due", action="store_true")
    g_list.add_argument("--json", action="store_true", dest="leaf_json")

    g_upd = goal_sub.add_parser("update", parents=[common])
    g_upd.add_argument("id", type=int)
    g_upd.add_argument("--title")
    g_upd.add_argument("--priority", choices=GOAL_PRIORITIES)
    g_upd.add_argument("--status", choices=GOAL_STATUSES)
    g_upd.add_argument("--thread-id")
    g_upd.add_argument("--acceptance-check")
    g_upd.add_argument("--notes")
    g_upd.add_argument("--next-checkin-utc")
    g_upd.add_argument("--json", action="store_true", dest="leaf_json")

    g_comp = goal_sub.add_parser("complete", parents=[common])
    g_comp.add_argument("id", type=int)
    g_comp.add_argument("--notes")
    g_comp.add_argument("--json", action="store_true", dest="leaf_json")

    g_next = goal_sub.add_parser("next", parents=[common])
    g_next.add_argument("--json", action="store_true", dest="leaf_json")

    hb_p = sub.add_parser("heartbeat", parents=[common], help="Run autonomous heartbeat")
    hb_p.add_argument("--run", action="store_true", help="Execute heartbeat checks")
    hb_p.add_argument("--dry-run", action="store_true", help="Do not push ntfy alerts")
    hb_p.add_argument("--no-browser-restart", action="store_true")
    hb_p.add_argument("--cooldown-seconds", type=int, default=3600)
    hb_p.add_argument("--ntfy-url", default=c.ntfy_url)
    hb_p.add_argument("--json", action="store_true", dest="sub_json")

    br_p = sub.add_parser("briefing", parents=[common], help="1-screen mobile briefing")
    br_p.add_argument("--markdown", action="store_true")
    br_p.add_argument("--json", action="store_true", dest="sub_json")

    peer_p = sub.add_parser("peer", parents=[common], help="Peer outbox and circuit breaker")
    peer_p.add_argument("--json", action="store_true", dest="sub_json")
    peer_sub = peer_p.add_subparsers(dest="peer_cmd", required=True)

    p_st = peer_sub.add_parser("status", parents=[common])
    p_st.add_argument("--peer-id", default=default_peer)
    p_st.add_argument("--json", action="store_true", dest="leaf_json")

    p_enq = peer_sub.add_parser("enqueue", parents=[common])
    p_enq.add_argument("--peer-id", default=default_peer)
    p_enq.add_argument("--kind", default="dispatch")
    p_enq.add_argument("--payload", required=True)
    p_enq.add_argument("--json", action="store_true", dest="leaf_json")

    p_ls = peer_sub.add_parser("list", parents=[common])
    p_ls.add_argument("--peer-id", default=default_peer)
    p_ls.add_argument("--status", choices=OUTBOX_STATUSES)
    p_ls.add_argument("--limit", type=int, default=50)
    p_ls.add_argument("--json", action="store_true", dest="leaf_json")

    p_dr = peer_sub.add_parser("drain", parents=[common])
    p_dr.add_argument("--peer-id", default=default_peer)
    p_dr.add_argument("--peer-url", default=os.environ.get("T3_KIT_PEER_URL", ""), help="Peer HTTP endpoint URL (or set T3_KIT_PEER_URL)")
    p_dr.add_argument("--limit", type=int, default=50)
    p_dr.add_argument("--json", action="store_true", dest="leaf_json")

    p_rst = peer_sub.add_parser("reset", parents=[common])
    p_rst.add_argument("--peer-id", default=default_peer)
    p_rst.add_argument("--json", action="store_true", dest="leaf_json")

    span_p = sub.add_parser("span", parents=[common], help="Background run audit spans")
    span_p.add_argument("--json", action="store_true", dest="sub_json")
    span_sub = span_p.add_subparsers(dest="span_cmd", required=True)

    s_add = span_sub.add_parser("add", parents=[common])
    s_add.add_argument("--agent", required=True)
    s_add.add_argument("--operation", required=True)
    s_add.add_argument("--status", default="ok", choices=SPAN_STATUSES)
    s_add.add_argument("--trace-id", default="")
    s_add.add_argument("--duration-ms", type=float, default=0.0)
    s_add.add_argument("--metadata", default="{}")
    s_add.add_argument("--error", default="")
    s_add.add_argument("--json", action="store_true", dest="leaf_json")

    s_ls = span_sub.add_parser("list", parents=[common])
    s_ls.add_argument("--trace-id")
    s_ls.add_argument("--agent")
    s_ls.add_argument("--status", choices=SPAN_STATUSES)
    s_ls.add_argument("--limit", type=int, default=50)
    s_ls.add_argument("--json", action="store_true", dest="leaf_json")

    s_pr = span_sub.add_parser("prune", parents=[common])
    s_pr.add_argument("--retention-days", type=int, default=30)
    s_pr.add_argument("--json", action="store_true", dest="leaf_json")
    return parser


def main(argv: list[str] | None = None, *, cfg: KitConfig | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    resolved_cfg = cfg if cfg is not None else load_config(extract_config_arg(raw_argv))
    parser = build_parser(resolved_cfg)
    args = parser.parse_args(raw_argv)
    cfg = resolved_cfg
    as_json = bool(args.json or getattr(args, "sub_json", False) or getattr(args, "leaf_json", False))
    conn = connect_db(Path(args.db), cfg=cfg)
    goals_md = Path(args.goals_md)
    try:
        if hasattr(args, "limit") and (args.limit < 1 or args.limit > 10000):
            raise ValueError(f"--limit must be in 1..10000, got {args.limit!r}")
        if hasattr(args, "cooldown_seconds") and (args.cooldown_seconds < 0 or args.cooldown_seconds > 604800):
            raise ValueError(f"--cooldown-seconds must be in 0..604800, got {args.cooldown_seconds!r}")
        if hasattr(args, "id") and args.id < 1:
            raise ValueError(f"id must be >= 1, got {args.id!r}")
        result: Any = None
        if args.command == "memory":
            if args.mem_cmd == "add":
                result = memory_add(conn, kind=args.kind, title=args.title, body=args.body, tags=args.tags, pinned=args.pin)
            elif args.mem_cmd == "search":
                result = memory_search(conn, args.query, limit=args.limit, kind=args.kind)
            elif args.mem_cmd == "recent":
                result = memory_recent(conn, limit=args.limit, kind=args.kind)
            elif args.mem_cmd == "pin":
                result = memory_set_pinned(conn, args.id, True)
            elif args.mem_cmd == "unpin":
                result = memory_set_pinned(conn, args.id, False)
        elif args.command == "goal":
            if args.goal_cmd == "add":
                result = goal_add(
                    conn,
                    title=args.title,
                    priority=args.priority,
                    status=args.status,
                    thread_id=args.thread_id,
                    acceptance_check=args.acceptance_check,
                    notes=args.notes,
                    next_checkin_utc=args.next_checkin_utc,
                    goals_md_path=goals_md,
                    cfg=cfg,
                )
            elif args.goal_cmd == "list":
                result = goal_list(conn, status=args.status, due_only=args.due)
            elif args.goal_cmd == "update":
                result = goal_update(
                    conn,
                    args.id,
                    title=args.title,
                    priority=args.priority,
                    status=args.status,
                    thread_id=args.thread_id,
                    acceptance_check=args.acceptance_check,
                    notes=args.notes,
                    next_checkin_utc=args.next_checkin_utc,
                    goals_md_path=goals_md,
                    cfg=cfg,
                )
            elif args.goal_cmd == "complete":
                result = goal_complete(conn, args.id, notes=args.notes, goals_md_path=goals_md, cfg=cfg)
            elif args.goal_cmd == "next":
                result = goal_next(conn)
        elif args.command == "heartbeat":
            result = run_heartbeat(
                conn,
                ntfy_url=args.ntfy_url,
                cooldown_seconds=args.cooldown_seconds,
                dry_run=args.dry_run,
                auto_restart_browser=not args.no_browser_restart,
                cfg=cfg,
            )
        elif args.command == "briefing":
            snap = collect_snapshot(conn, auto_restart_browser=False, cfg=cfg)
            if as_json:
                result = snap
            else:
                print(render_briefing_markdown(snap))
                return 0
        elif args.command == "peer":
            if args.peer_cmd == "status":
                circuit = peer_circuit_get(conn, args.peer_id, cfg=cfg)
                queued = len(peer_outbox_list(conn, peer_id=args.peer_id, status="queued", limit=10000))
                result = {"peer_id": args.peer_id, "circuit": circuit, "queued_count": queued}
            elif args.peer_cmd == "enqueue":
                result = peer_outbox_enqueue(conn, peer_id=args.peer_id, kind=args.kind, payload=args.payload, cfg=cfg)
            elif args.peer_cmd == "list":
                result = peer_outbox_list(conn, peer_id=args.peer_id, status=args.status, limit=args.limit)
            elif args.peer_cmd == "drain":
                result = peer_outbox_drain(conn, peer_id=args.peer_id, peer_url=args.peer_url, limit=args.limit, cfg=cfg)
            elif args.peer_cmd == "reset":
                result = peer_circuit_reset(conn, args.peer_id, cfg=cfg)
        elif args.command == "span":
            if args.span_cmd == "add":
                result = span_record(
                    conn,
                    agent_name=args.agent,
                    operation=args.operation,
                    status=args.status,
                    trace_id=args.trace_id,
                    duration_ms=args.duration_ms,
                    metadata=args.metadata,
                    error=args.error,
                )
            elif args.span_cmd == "list":
                result = span_list(conn, trace_id=args.trace_id, agent_name=args.agent, status=args.status, limit=args.limit)
            elif args.span_cmd == "prune":
                result = span_prune(conn, retention_days=args.retention_days)

        if as_json:
            print(json.dumps(result, indent=2))
        else:
            print(json.dumps(result, indent=2) if isinstance(result, (dict, list)) else str(result))
        return 0
    except (ValueError, KeyError) as exc:
        if as_json:
            print(json.dumps({"ok": False, "error": str(exc), "command": args.command}, indent=2))
        else:
            print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
