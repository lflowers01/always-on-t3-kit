"""Read-only T3 SQLite graph reader and remote extractor builder.

Pure Python 3.11+ stdlib only. Opens statev2.sqlite strictly with mode=ro and
PRAGMA query_only = ON. Never writes to SQLite and never exposes user prompts
or secrets.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import socket
import sqlite3
from collections.abc import Iterator, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

_DEFAULT_T3_DIR = Path.home() / ".t3" / "userdata"
DEFAULT_LOCAL_DB = Path(
    os.environ.get("T3_STATE_DB")
    or os.environ.get("T3_KIT_T3_STATE_DB")
    or str(_DEFAULT_T3_DIR / "statev2.sqlite")
)
DEFAULT_ENV_ID_PATH = Path(
    os.environ.get("T3_ENV_ID_PATH")
    or os.environ.get("T3_KIT_T3_ENV_ID_PATH")
    or str(_DEFAULT_T3_DIR / "environment-id")
)
DEFAULT_LOCAL_ENV_ID = ""
_REPO_ROOT = Path(__file__).resolve().parent.parent if "__file__" in globals() else Path.cwd()
DEFAULT_WATCHDOG_PATH = Path(
    os.environ.get("T3_KIT_WATCHDOG_STATUS")
    or str(_REPO_ROOT / "runtime" / "watchdog_status.json")
)
DEFAULT_HOST_LABEL = os.environ.get("T3_KIT_HOST_NAME") or socket.gethostname() or "local-host"
DEFAULT_MASTER_ROOT_ID = os.environ.get("T3_KIT_MASTER_ROOT_THREAD_ID", "")

IN_CHUNK_SIZE = 500
DEFAULT_SNIPPET_CHARS = 180

# High-contrast dark-theme legible 16-color palette and clean emoji badges
PROJECT_PALETTE: tuple[str, ...] = (
    "#38BDF8",  # sky
    "#34D399",  # emerald
    "#F472B6",  # pink
    "#A78BFA",  # violet
    "#FBBF24",  # amber
    "#FB7185",  # rose
    "#2DD4BF",  # teal
    "#60A5FA",  # blue
    "#C084FC",  # purple
    "#4ADE80",  # green
    "#FB923C",  # orange
    "#22D3EE",  # cyan
    "#E879F9",  # fuchsia
    "#A3E635",  # lime
    "#F87171",  # red
    "#818CF8",  # indigo
)

PROJECT_EMOJIS: tuple[str, ...] = (
    "\u26a1",      # lightning
    "\U0001f527",  # wrench
    "\U0001f310",  # globe
    "\U0001f9e0",  # brain
    "\U0001f4ca",  # bar chart
    "\U0001f6e1\ufe0f",  # shield
    "\U0001f680",  # rocket
    "\U0001f4da",  # books
    "\U0001f3af",  # target
    "\U0001f52c",  # microscope
    "\U0001f9e9",  # puzzle
    "\u2699\ufe0f",  # gear
    "\U0001f6f0\ufe0f",  # satellite
    "\U0001f48e",  # gem
    "\U0001f52e",  # crystal ball
    "\U0001f9ea",  # test tube
)

RUNNING_STATUSES = frozenset({"running", "starting", "preparing", "queued", "pending", "in_progress"})
FAILED_STATUSES = frozenset({"failed", "errored", "error"})
WAITING_STATUSES = frozenset({"waiting", "awaiting_input", "awaiting_approval"})
COMPLETED_STATUSES = frozenset({"completed", "done", "succeeded"})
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

CONTROL_BIDI_RE = re.compile(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]")

SECRET_REDACT_RE = re.compile(
    r"(?:"
    r"\bsk-[A-Za-z0-9_-]{16,}"
    r"|\bgh[pousr]_[A-Za-z0-9]{20,}"
    r"|\bgithub_pat_[A-Za-z0-9_]{20,}"
    r"|\bAIza[0-9A-Za-z_-]{20,}"
    r"|\bAGE-SECRET-KEY-1[0-9A-Z]{20,}"
    r"|\bAKIA[0-9A-Z]{16}\b"
    r"|\bglpat-[A-Za-z0-9_-]{16,}"
    r"|\bxox[baprs]-[A-Za-z0-9-]{10,}"
    r"|\bhf_[A-Za-z0-9]{20,}"
    r"|\btskey-[A-Za-z0-9_-]{12,}"
    r"|-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"
    r"|\bBearer\s+[A-Za-z0-9._~+/=-]{8,}"
    r"|\bBasic\s+[A-Za-z0-9+/=]{8,}"
    r"|\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
    r"|(?<=://)[^\s/@:]+:[^\s/@]+(?=@)"
    r"|(?i:[?&](?:code|token|pairingCode|api_key|secret)=[^&\s#]+)"
    r"|(?i:\b(?:api_key|secret|token|password|passwd)\b\s*[:=]\s*['\"]?[^\s'\",;)}\]]+['\"]?)"
    r")"
)

MSG_BODY_EXPR = (
    "coalesce("
    "nullif(trim(search_text), ''), "
    "CASE WHEN json_valid(payload_json) THEN coalesce("
    "nullif(trim(json_extract(payload_json, '$.text')), ''), "
    "nullif(trim(json_extract(payload_json, '$.content')), '')"
    ") END)"
)


def _chunked(items: Sequence[str], size: int = IN_CHUNK_SIZE) -> Iterator[Sequence[str]]:
    for idx in range(0, len(items), size):
        yield items[idx : idx + size]


def open_readonly_db(db_path: str | Path) -> sqlite3.Connection:
    expanded = Path(db_path).expanduser()
    if not expanded.is_file():
        raise FileNotFoundError(f"SQLite database not found: {expanded}")
    uri = f"{expanded.resolve().as_uri()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=2.0)
    conn.row_factory = sqlite3.Row
    for pragma in (
        "PRAGMA query_only = ON",
        "PRAGMA busy_timeout = 2000",
        "PRAGMA temp_store = MEMORY",
    ):
        try:
            conn.execute(pragma)
        except sqlite3.Error:
            pass
    return conn


def read_env_id(env_id_path: str | Path | None = None, fallback: str = DEFAULT_LOCAL_ENV_ID) -> str:
    path = Path(env_id_path) if env_id_path is not None else DEFAULT_ENV_ID_PATH
    try:
        text = path.expanduser().read_text(encoding="utf-8").strip()
        return text or fallback
    except OSError:
        return fallback


def read_watchdog_status(watchdog_path: str | Path | None = None) -> dict[str, Any]:
    candidates = (
        [Path(watchdog_path)]
        if watchdog_path is not None
        else [DEFAULT_WATCHDOG_PATH]
    )
    path: Path | None = None
    for cand in candidates:
        expanded = cand.expanduser()
        if expanded.is_file():
            path = expanded
            break
    if path is None:
        return {
            "online": True,
            "ram_pct": None,
            "commit_pct": None,
            "avail_ram_gb": None,
            "avail_commit_gb": None,
            "free_disk_gb": None,
            "pressure_band": "unknown",
        }
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return {
                "online": True,
                "ram_pct": None,
                "commit_pct": None,
                "avail_ram_gb": None,
                "avail_commit_gb": None,
                "free_disk_gb": None,
                "pressure_band": "unknown",
            }
        ram_pct = raw.get("ram_pct")
        if ram_pct is None:
            ram_pct = raw.get("memory_pct") if raw.get("memory_pct") is not None else raw.get("ram_percent")
        commit_pct = raw.get("commit_pct")
        if commit_pct is None:
            commit_pct = raw.get("commit_percent") if raw.get("commit_percent") is not None else raw.get("pagefile_pct")
        pressure = raw.get("pressure_band") or raw.get("pressure") or "normal"
        return {
            "online": True,
            "ram_pct": ram_pct,
            "commit_pct": commit_pct,
            "avail_ram_gb": raw.get("avail_ram_gb"),
            "avail_commit_gb": raw.get("avail_commit_gb"),
            "free_disk_gb": raw.get("free_disk_gb"),
            "pressure_band": str(pressure),
            "new_spawns_allowed": raw.get("new_spawns_allowed", True),
            "updated_at": raw.get("updated_at") or raw.get("timestamp"),
        }
    except (OSError, json.JSONDecodeError):
        return {
            "online": True,
            "ram_pct": None,
            "commit_pct": None,
            "avail_ram_gb": None,
            "avail_commit_gb": None,
            "free_disk_gb": None,
            "pressure_band": "unknown",
        }


def _parse_json_dict(raw: Any) -> dict[str, Any]:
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


def _is_currently_snoozed(snoozed_at: Any, snoozed_until: Any, now_utc: datetime) -> bool:
    if snoozed_until is not None:
        if isinstance(snoozed_until, str):
            if snoozed_until.strip():
                dt = _parse_utc_datetime(snoozed_until)
                return True if dt is None else dt > now_utc
        elif isinstance(snoozed_until, (int, float)) and not isinstance(snoozed_until, bool):
            dt = _parse_utc_datetime(snoozed_until)
            return True if dt is None else dt > now_utc
        elif snoozed_until:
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


def sanitize_snippet(raw_text: str | None, max_chars: int = DEFAULT_SNIPPET_CHARS) -> str:
    if not raw_text or max_chars <= 0:
        return ""
    cleaned = CONTROL_BIDI_RE.sub(" ", str(raw_text))
    compact = " ".join(cleaned.split())
    if not compact:
        return ""
    compact = SECRET_REDACT_RE.sub("[REDACTED]", compact)
    if len(compact) > max_chars:
        return compact[: max(0, max_chars - 1)].rstrip() + "\u2026"
    return compact


def _sanitize_title(raw_text: Any, fallback: str = "Untitled") -> str:
    if raw_text is None:
        return fallback
    cleaned = " ".join(CONTROL_BIDI_RE.sub(" ", str(raw_text)).split())
    cleaned = SECRET_REDACT_RE.sub("[REDACTED]", cleaned)
    return cleaned or fallback


def project_visuals(project_id: str) -> tuple[str, str]:
    digest = hashlib.sha256(project_id.encode("utf-8")).digest()
    color = PROJECT_PALETTE[digest[0] % len(PROJECT_PALETTE)]
    emoji = PROJECT_EMOJIS[digest[1] % len(PROJECT_EMOJIS)]
    return color, emoji


def project_badge(title: str | None) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9\s_-]", " ", str(title or "")).strip()
    words = [w for w in re.split(r"[\s_-]+", cleaned) if w]
    if len(words) >= 2:
        return (words[0][0] + words[1][0]).upper()
    if len(words) == 1:
        return words[0][:2].upper().ljust(2, "X") if len(words[0]) == 1 else words[0][:2].upper()
    return "PR"


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f'PRAGMA table_info("{table}")').fetchall()}


def _node_id_for_thread(machine: str, raw_thread_id: str) -> str:
    if machine and machine != "local":
        return f"{machine}:{raw_thread_id}"
    return raw_thread_id


def _extract_model(payload: dict[str, Any], run_payload: dict[str, Any] | None = None) -> tuple[str | None, str | None]:
    for source in (run_payload or {}, payload):
        ms = source.get("modelSelection")
        if isinstance(ms, dict):
            model = ms.get("model")
            provider = ms.get("instanceId") or ms.get("provider")
            if model or provider:
                return (str(model) if model else None, str(provider) if provider else None)
        if source.get("model"):
            return (str(source["model"]), str(source.get("provider") or source.get("driver") or "") or None)
    return None, None


def _resolve_thread_status(
    *,
    run_status: str,
    pending_approval: int,
    pending_user_input: int,
    pending_runtime_reqs: int,
    snoozed: bool,
    settled: bool,
) -> str:
    st = run_status.strip().lower()
    if st in RUNNING_STATUSES:
        return "running"
    if st in WAITING_STATUSES or pending_approval > 0 or pending_user_input > 0 or pending_runtime_reqs > 0:
        return "waiting"
    if snoozed:
        return "snoozed"
    if settled:
        return "settled"
    if st in FAILED_STATUSES:
        return "failed"
    if st in COMPLETED_STATUSES:
        return "completed"
    return "idle"


def _resolve_subagent_status(raw_status: Any, completed_at: Any) -> str:
    st = str(raw_status or "").strip().lower()
    if st in RUNNING_STATUSES:
        return "running"
    if st in WAITING_STATUSES:
        return "waiting"
    if st in FAILED_STATUSES:
        return "failed"
    if st in COMPLETED_STATUSES or completed_at:
        return "completed"
    return "idle"


def _compute_duration_s(start_val: Any, end_val: Any, is_running: bool, now_utc: datetime) -> float | None:
    start_dt = _parse_utc_datetime(start_val)
    if start_dt is None:
        return None
    end_dt = now_utc if is_running else _parse_utc_datetime(end_val)
    if end_dt is None:
        return None
    delta = (end_dt - start_dt).total_seconds()
    return round(max(0.0, delta), 1)


def _load_projects(conn: sqlite3.Connection, tables: set[str]) -> dict[str, dict[str, Any]]:
    projects: dict[str, dict[str, Any]] = {}
    if "projection_projects" not in tables:
        return projects
    cols = _table_columns(conn, "projection_projects")
    select_cols = ["project_id", "title", "workspace_root"]
    for opt in ("pinned_at", "archived_at", "deleted_at", "pinned", "updated_at"):
        if opt in cols:
            select_cols.append(opt)
    sql = f"SELECT {', '.join(select_cols)} FROM projection_projects"
    if "deleted_at" in cols:
        sql += " WHERE deleted_at IS NULL"
    for r in conn.execute(sql).fetchall():
        projects[r["project_id"]] = dict(r)
    return projects


def _load_threads(conn: sqlite3.Connection, tables: set[str]) -> dict[str, dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}

    if "projection_threads" in tables:
        pt_cols = _table_columns(conn, "projection_threads")
        wanted = [
            "thread_id", "project_id", "title", "branch", "worktree_path",
            "interaction_mode", "pinned_at", "archived_at", "settled_at",
            "unsettled_at", "settled_override", "snoozed_at", "snoozed_until",
            "deleted_at", "pending_approval_count", "pending_user_input_count",
            "created_at", "updated_at",
        ]
        select_cols = [c for c in wanted if c in pt_cols]
        where = " WHERE deleted_at IS NULL" if "deleted_at" in pt_cols else ""
        for r in conn.execute(f"SELECT {', '.join(select_cols)} FROM projection_threads{where}").fetchall():
            d = dict(r)
            d["payload"] = {}
            merged[r["thread_id"]] = d

    if "orchestration_v2_projection_threads" in tables:
        v2_cols = _table_columns(conn, "orchestration_v2_projection_threads")
        wanted = [
            "thread_id", "project_id", "title", "default_provider", "interaction_mode",
            "created_at", "updated_at", "archived_at", "deleted_at", "payload_json",
        ]
        select_cols = [c for c in wanted if c in v2_cols]
        for r in conn.execute(
            f"SELECT {', '.join(select_cols)} FROM orchestration_v2_projection_threads"
        ).fetchall():
            payload = _parse_json_dict(r["payload_json"] if "payload_json" in v2_cols else None)
            tid = r["thread_id"]
            prev = merged.get(tid, {})
            merged[tid] = {
                "thread_id": tid,
                "project_id": r["project_id"] if r["project_id"] is not None else payload.get("projectId") or prev.get("project_id"),
                "title": r["title"] if r["title"] is not None else payload.get("title") or prev.get("title"),
                "default_provider": r["default_provider"] if "default_provider" in v2_cols else None,
                "branch": payload.get("branch") or prev.get("branch"),
                "worktree_path": payload.get("worktreePath") or prev.get("worktree_path"),
                "interaction_mode": (r["interaction_mode"] if "interaction_mode" in v2_cols else None) or payload.get("interactionMode") or prev.get("interaction_mode") or "default",
                "pinned_at": payload.get("pinnedAt") or prev.get("pinned_at"),
                "archived_at": (r["archived_at"] if "archived_at" in v2_cols and r["archived_at"] is not None else payload.get("archivedAt")) or prev.get("archived_at"),
                "settled_at": payload.get("settledAt") or prev.get("settled_at"),
                "unsettled_at": payload.get("unsettledAt") or prev.get("unsettled_at"),
                "settled_override": payload.get("settledOverride") or prev.get("settled_override"),
                "snoozed_at": payload.get("snoozedAt") or prev.get("snoozed_at"),
                "snoozed_until": payload.get("snoozedUntil") or prev.get("snoozed_until"),
                "deleted_at": (r["deleted_at"] if "deleted_at" in v2_cols and r["deleted_at"] is not None else payload.get("deletedAt")),
                "pending_approval_count": int(prev.get("pending_approval_count") or 0),
                "pending_user_input_count": int(prev.get("pending_user_input_count") or 0),
                "created_at": (r["created_at"] if "created_at" in v2_cols else None) or payload.get("createdAt") or prev.get("created_at"),
                "updated_at": (r["updated_at"] if "updated_at" in v2_cols else None) or payload.get("updatedAt") or prev.get("updated_at"),
                "payload": payload,
            }

    return {tid: row for tid, row in merged.items() if not row.get("deleted_at")}


def _load_latest_runs(
    conn: sqlite3.Connection, tables: set[str], thread_ids: Sequence[str]
) -> dict[str, dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    if not thread_ids or "orchestration_v2_projection_runs" not in tables:
        return latest
    for chunk in _chunked(thread_ids):
        ph = ",".join("?" for _ in chunk)
        rows = conn.execute(
            f"""
            SELECT thread_id, status, provider, requested_at, completed_at, payload_json
            FROM (
                SELECT thread_id, status, provider, requested_at, completed_at, payload_json,
                       ROW_NUMBER() OVER (
                           PARTITION BY thread_id
                           ORDER BY ordinal DESC
                       ) AS rn
                FROM orchestration_v2_projection_runs
                WHERE thread_id IN ({ph})
            )
            WHERE rn = 1
            """,
            tuple(chunk),
        ).fetchall()
        for r in rows:
            d = dict(r)
            d["payload"] = _parse_json_dict(d.pop("payload_json", None))
            latest[r["thread_id"]] = d
    return latest


def _load_subagents(conn: sqlite3.Connection, tables: set[str]) -> list[dict[str, Any]]:
    if "orchestration_v2_projection_subagents" not in tables:
        return []
    rows = conn.execute(
        """
        SELECT subagent_id, thread_id, child_thread_id, provider, origin,
               status, started_at, completed_at, updated_at, payload_json
        FROM orchestration_v2_projection_subagents
        """
    ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        d["payload"] = _parse_json_dict(d.pop("payload_json", None))
        out.append(d)
    return out


def _load_pending_runtime_requests(
    conn: sqlite3.Connection, tables: set[str], thread_ids: Sequence[str]
) -> dict[str, int]:
    pending: dict[str, int] = {}
    if not thread_ids or "orchestration_v2_projection_runtime_requests" not in tables:
        return pending
    cols = _table_columns(conn, "orchestration_v2_projection_runtime_requests")
    if "thread_id" not in cols:
        return pending
    sel = ["thread_id"]
    if "status" in cols:
        sel.append("status")
    if "resolved_at" in cols:
        sel.append("resolved_at")
    for chunk in _chunked(thread_ids):
        ph = ",".join("?" for _ in chunk)
        for r in conn.execute(
            f"SELECT {', '.join(sel)} FROM orchestration_v2_projection_runtime_requests WHERE thread_id IN ({ph})",
            tuple(chunk),
        ).fetchall():
            if "resolved_at" in cols and r["resolved_at"]:
                continue
            st = (r["status"] or "").strip().lower() if "status" in cols else ""
            if st in TERMINAL_RUNTIME_REQ_STATUSES:
                continue
            pending[r["thread_id"]] = pending.get(r["thread_id"], 0) + 1
    return pending


def _load_latest_assistant_snippets(
    conn: sqlite3.Connection,
    tables: set[str],
    thread_ids: Sequence[str],
    max_chars: int = DEFAULT_SNIPPET_CHARS,
) -> dict[str, str]:
    snippets: dict[str, str] = {}
    if not thread_ids or max_chars <= 0 or "orchestration_v2_projection_messages" not in tables:
        return snippets
    window = max(2048, max_chars + 512)
    for chunk in _chunked(thread_ids):
        ph = ",".join("?" for _ in chunk)
        rows = conn.execute(
            f"""
            SELECT thread_id, substr({MSG_BODY_EXPR}, 1, ?) AS msg_head
            FROM (
                SELECT thread_id, search_text, payload_json,
                       ROW_NUMBER() OVER (
                           PARTITION BY thread_id
                           ORDER BY created_at DESC, message_id DESC
                       ) AS rn
                FROM orchestration_v2_projection_messages
                WHERE thread_id IN ({ph})
                  AND lower(coalesce(role, '')) = 'assistant'
                  AND length(coalesce({MSG_BODY_EXPR}, '')) > 0
            )
            WHERE rn = 1
            """,
            (window, *chunk),
        ).fetchall()
        for r in rows:
            cleaned = sanitize_snippet(r["msg_head"], max_chars=max_chars)
            if cleaned:
                snippets[r["thread_id"]] = cleaned
    return snippets


def _normalize_node_for_hash(node: dict[str, Any]) -> dict[str, Any]:
    if node.get("status") == "running" and "duration_s" in node:
        copy_node = dict(node)
        copy_node["duration_s"] = None
        return copy_node
    return node


def compute_snapshot_hash(snapshot: dict[str, Any]) -> str:
    hs = snapshot.get("host_status")
    hs_canon = (
        {
            "online": hs.get("online"),
            "pressure_band": hs.get("pressure_band"),
            "new_spawns_allowed": hs.get("new_spawns_allowed"),
            "ram_pct": round(float(hs["ram_pct"]), 0) if isinstance(hs.get("ram_pct"), (int, float)) else None,
            "avail_ram_gb": round(float(hs["avail_ram_gb"]), 1) if isinstance(hs.get("avail_ram_gb"), (int, float)) else None,
        }
        if isinstance(hs, dict)
        else None
    )
    raw_nodes = snapshot.get("nodes") or []
    norm_nodes = [_normalize_node_for_hash(n) if isinstance(n, dict) else n for n in raw_nodes]
    canonical = {
        "machine": snapshot.get("machine"),
        "online": snapshot.get("online"),
        "error": snapshot.get("error"),
        "root_id": snapshot.get("root_id"),
        "host_status": hs_canon,
        "projects": snapshot.get("projects"),
        "nodes": norm_nodes,
        "edges": snapshot.get("edges"),
        "stats": snapshot.get("stats"),
    }
    raw = json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def build_offline_snapshot(
    machine: str,
    *,
    machine_label: str | None = None,
    env_id: str = "",
    error: str = "Machine offline or unreachable",
    last_seen_at: str | None = None,
) -> dict[str, Any]:
    now_iso = datetime.now(timezone.utc).isoformat()
    root_id = f"root:{machine}"
    title = machine_label or (DEFAULT_HOST_LABEL if machine == "local" else machine)
    root_node = {
        "id": root_id,
        "raw_id": root_id,
        "machine": machine,
        "kind": "root",
        "title": title,
        "status": "idle",
        "parent_id": None,
        "project_id": None,
        "project_color": "#64748B",
        "project_emoji": "\U0001f5a5\ufe0f",
        "project_badge": project_badge(title),
        "depth": 0,
        "child_count": 0,
        "model": None,
        "provider": None,
        "t3_link": None,
        "snippet": error,
        "duration_s": None,
        "updated_at": last_seen_at,
        "archived": False,
        "pinned": True,
    }
    snap: dict[str, Any] = {
        "machine": machine,
        "environment_id": env_id,
        "env_id": env_id,
        "online": False,
        "error": error,
        "generated_at": now_iso,
        "last_seen_at": last_seen_at,
        "host_status": {"online": False, "ram_pct": None, "commit_pct": None, "pressure_band": "offline"},
        "root_id": root_id,
        "projects": [],
        "nodes": [root_node],
        "edges": [],
        "stats": {
            "total_nodes": 1,
            "total_threads": 0,
            "total_subagents": 0,
            "total_projects": 0,
            "running": 0,
            "waiting": 0,
            "idle": 1,
            "completed": 0,
            "snoozed": 0,
            "settled": 0,
            "failed": 0,
            "archived": 0,
            "max_depth": 0,
        },
    }
    snap["hash"] = compute_snapshot_hash(snap)
    return snap


def _resolve_parent_raw_id(
    tid: str,
    payload: dict[str, Any],
    subagent_child_to_parent: dict[str, str],
) -> str | None:
    lineage = payload.get("lineage")
    if isinstance(lineage, dict):
        parent_tid = lineage.get("parentThreadId")
        if isinstance(parent_tid, str) and parent_tid.strip() and parent_tid.strip() != tid:
            return parent_tid.strip()
    fallback = subagent_child_to_parent.get(tid)
    if fallback and fallback != tid:
        return fallback
    return None


def _is_subagent_kind(
    tid: str,
    payload: dict[str, Any],
    parent_raw_id: str | None,
    subagent_child_to_parent: dict[str, str],
) -> bool:
    if tid.startswith(("thread:subagent:", "thread:delegated-task:")) or tid in subagent_child_to_parent:
        return True
    lineage = payload.get("lineage") if isinstance(payload.get("lineage"), dict) else {}
    rel = payload.get("relationshipToParent") or lineage.get("relationshipToParent")
    if rel == "subagent":
        return True
    if lineage.get("sideChat") or lineage.get("workflowStep"):
        return True
    delegated_from = payload.get("delegatedFrom") or lineage.get("delegatedFrom")
    if isinstance(delegated_from, dict) or (isinstance(delegated_from, str) and delegated_from.strip()):
        return True
    return parent_raw_id is not None


def read_machine_snapshot(
    db_path: str | Path = DEFAULT_LOCAL_DB,
    machine: str = "local",
    env_id: str | None = None,
    master_root_thread_id: str | None = None,
    watchdog_path: str | Path | None = None,
    prune_archived_days: int | None = None,
    env_id_path: str | Path | None = None,
    snippet_chars: int = DEFAULT_SNIPPET_CHARS,
    machine_label: str | None = None,
) -> dict[str, Any]:
    """Read a T3 statev2.sqlite database (strictly read-only) into a graph snapshot."""
    now_utc = datetime.now(timezone.utc)
    now_iso = now_utc.isoformat()
    resolved_label = machine_label or (DEFAULT_HOST_LABEL if machine == "local" else machine)
    if env_id is None:
        resolved_env_id = read_env_id(env_id_path, fallback=DEFAULT_LOCAL_ENV_ID)
    else:
        resolved_env_id = str(env_id)

    if master_root_thread_id is None:
        master_root_raw_id = DEFAULT_MASTER_ROOT_ID if machine == "local" else ""
    else:
        master_root_raw_id = master_root_thread_id

    if machine == "local" or watchdog_path is not None:
        host_status = read_watchdog_status(watchdog_path)
    else:
        host_status = {"online": True, "ram_pct": None, "commit_pct": None, "pressure_band": "unknown"}

    try:
        conn = open_readonly_db(db_path)
    except (FileNotFoundError, sqlite3.Error, OSError) as exc:
        return build_offline_snapshot(
            machine,
            machine_label=resolved_label,
            env_id=resolved_env_id,
            error=f"Failed to read SQLite DB ({type(exc).__name__})",
        )

    try:
        tables = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
            ).fetchall()
        }
        raw_projects = _load_projects(conn, tables)
        raw_threads = _load_threads(conn, tables)
        raw_subagents = _load_subagents(conn, tables)

        subagent_child_to_parent: dict[str, str] = {}
        subagent_by_child_tid: dict[str, dict[str, Any]] = {}
        leaf_subagents: list[dict[str, Any]] = []
        for sub in raw_subagents:
            parent_tid = sub.get("thread_id")
            child_tid = sub.get("child_thread_id")
            if child_tid:
                cid = str(child_tid)
                if parent_tid and cid != str(parent_tid):
                    subagent_child_to_parent.setdefault(cid, str(parent_tid))
                prev_sub = subagent_by_child_tid.get(cid)
                sub_st = str(sub.get("status") or "").strip().lower()
                prev_st = str(prev_sub.get("status") or "").strip().lower() if prev_sub else ""
                if prev_sub is None or (
                    sub_st in (RUNNING_STATUSES | WAITING_STATUSES)
                    and prev_st not in (RUNNING_STATUSES | WAITING_STATUSES)
                ) or str(sub.get("updated_at") or "") > str(prev_sub.get("updated_at") or ""):
                    subagent_by_child_tid[cid] = sub
            else:
                leaf_subagents.append(sub)

        all_tids = list(raw_threads.keys())
        latest_runs = _load_latest_runs(conn, tables, all_tids)
        pending_runtime_reqs = _load_pending_runtime_requests(conn, tables, all_tids)

        # Pre-compute parent mapping and status for pruning & graph construction
        parent_raw_map: dict[str, str | None] = {}
        thread_meta: dict[str, dict[str, Any]] = {}
        for tid, row in raw_threads.items():
            payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
            parent_raw = _resolve_parent_raw_id(tid, payload, subagent_child_to_parent)
            parent_raw_map[tid] = parent_raw

            run = latest_runs.get(tid) or {}
            run_payload = run.get("payload") if isinstance(run.get("payload"), dict) else {}
            run_status = str(run.get("status") or "")
            sub_row = subagent_by_child_tid.get(tid)
            if sub_row is not None and run_status.strip().lower() not in (RUNNING_STATUSES | WAITING_STATUSES):
                sub_st = str(sub_row.get("status") or "").strip().lower()
                if sub_st in (RUNNING_STATUSES | WAITING_STATUSES):
                    run_end_dt = _parse_utc_datetime(run.get("completed_at") or run_payload.get("completedAt"))
                    sub_ts_dt = _parse_utc_datetime(sub_row.get("updated_at") or sub_row.get("started_at"))
                    if run_end_dt is None or (sub_ts_dt is not None and sub_ts_dt >= run_end_dt):
                        run_status = sub_st
            snoozed = _is_currently_snoozed(row.get("snoozed_at"), row.get("snoozed_until"), now_utc)
            settled = _is_settled(row.get("settled_override"), row.get("settled_at"), row.get("unsettled_at"))
            status = _resolve_thread_status(
                run_status=run_status,
                pending_approval=int(row.get("pending_approval_count") or 0),
                pending_user_input=int(row.get("pending_user_input_count") or 0),
                pending_runtime_reqs=int(pending_runtime_reqs.get(tid, 0)),
                snoozed=snoozed,
                settled=settled,
            )
            proj_id = row.get("project_id")
            proj = raw_projects.get(proj_id) if proj_id else None
            archived = bool(row.get("archived_at") or (proj and proj.get("archived_at")))
            pinned = bool(row.get("pinned_at"))
            model, provider = _extract_model(payload, run_payload)
            if not provider:
                provider = run.get("provider") or row.get("default_provider")
            start_val = run_payload.get("startedAt") or run.get("requested_at") or (sub_row.get("started_at") if sub_row else None)
            end_val = run.get("completed_at") or run_payload.get("completedAt")
            duration_s = _compute_duration_s(start_val, end_val, status == "running", now_utc)
            thread_meta[tid] = {
                "status": status,
                "archived": archived,
                "pinned": pinned,
                "snoozed": snoozed,
                "settled": settled,
                "model": model,
                "provider": provider,
                "started_at": start_val,
                "duration_s": duration_s,
                "is_subagent": _is_subagent_kind(tid, payload, parent_raw, subagent_child_to_parent),
            }

        # Propagate ancestor settled/snoozed/archived flags to non-running/non-waiting
        # subagent threads so orphaned native/delegated subagents whose parent was settled
        # or archived do not linger as active workers or keep empty rooms visible.
        for tid, meta in thread_meta.items():
            if not meta["is_subagent"] or meta["status"] in {"running", "waiting"}:
                continue
            cur = parent_raw_map.get(tid)
            seen_anc: set[str] = {tid}
            anc_archived = False
            anc_settled = False
            anc_snoozed = False
            while cur and cur in thread_meta and cur not in seen_anc:
                seen_anc.add(cur)
                anc = thread_meta[cur]
                if anc["archived"]:
                    anc_archived = True
                if anc["settled"]:
                    anc_settled = True
                if anc["snoozed"]:
                    anc_snoozed = True
                cur = parent_raw_map.get(cur)
            if anc_archived:
                meta["archived"] = True
            if anc_snoozed:
                meta["snoozed"] = True
            if anc_settled:
                meta["settled"] = True
            if meta["snoozed"]:
                meta["status"] = "snoozed"
            elif meta["settled"]:
                meta["status"] = "settled"

        # Optional archive pruning while preserving ALL live/non-archived threads and full ancestor chains
        if prune_archived_days is not None and prune_archived_days >= 0:
            cutoff = now_utc - timedelta(days=prune_archived_days)
            kept_tids: set[str] = set()
            for tid, row in raw_threads.items():
                meta = thread_meta[tid]
                if (
                    tid == master_root_raw_id
                    or not meta["archived"]
                    or meta["status"] in {"running", "waiting"}
                    or meta["pinned"]
                ):
                    kept_tids.add(tid)
                    continue
                upd_dt = _parse_utc_datetime(row.get("updated_at") or row.get("created_at"))
                if upd_dt is not None and upd_dt >= cutoff:
                    kept_tids.add(tid)

            # Walk up ancestor chains with cycle protection so zero orphan edges exist
            for tid in list(kept_tids):
                cur = parent_raw_map.get(tid)
                seen: set[str] = {tid}
                while cur and cur in raw_threads and cur not in seen:
                    seen.add(cur)
                    kept_tids.add(cur)
                    cur = parent_raw_map.get(cur)
        else:
            kept_tids = set(raw_threads.keys())

        snippets = _load_latest_assistant_snippets(conn, tables, list(kept_tids), max_chars=snippet_chars)
    finally:
        conn.close()

    # Determine root node
    has_master_root = bool(master_root_raw_id and master_root_raw_id in kept_tids)
    if has_master_root:
        root_id = _node_id_for_thread(machine, master_root_raw_id)
        root_row = raw_threads[master_root_raw_id]
        root_meta = thread_meta[master_root_raw_id]
        root_t3_link = f"t3-thread://v2/{resolved_env_id}/{master_root_raw_id}" if resolved_env_id else None
        root_node: dict[str, Any] = {
            "id": root_id,
            "raw_id": master_root_raw_id,
            "machine": machine,
            "kind": "root",
            "title": _sanitize_title(root_row.get("title"), "Coordinator" if machine == "local" else resolved_label),
            "status": root_meta["status"],
            "parent_id": None,
            "project_id": None,
            "project_color": "#38BDF8",
            "project_emoji": "\u26a1",
            "project_badge": "CO" if machine == "local" else project_badge(resolved_label),
            "depth": 0,
            "child_count": 0,
            "model": root_meta["model"],
            "provider": root_meta["provider"],
            "t3_link": root_t3_link,
            "snippet": snippets.get(master_root_raw_id, ""),
            "duration_s": root_meta["duration_s"],
            "started_at": root_meta.get("started_at"),
            "updated_at": root_row.get("updated_at") or root_row.get("created_at"),
            "settled": bool(root_meta["settled"]),
            "snoozed": bool(root_meta["snoozed"]),
            "archived": False,
            "pinned": True,
        }
    else:
        root_id = f"root:{machine}"
        root_node = {
            "id": root_id,
            "raw_id": root_id,
            "machine": machine,
            "kind": "root",
            "title": resolved_label,
            "status": "idle",
            "parent_id": None,
            "project_id": None,
            "project_color": "#38BDF8",
            "project_emoji": "\U0001f5a5\ufe0f",
            "project_badge": project_badge(resolved_label),
            "depth": 0,
            "child_count": 0,
            "model": None,
            "provider": None,
            "t3_link": None,
            "snippet": "",
            "duration_s": None,
            "started_at": None,
            "updated_at": None,
            "archived": False,
            "pinned": True,
        }

    # Determine included projects (>=1 non-deleted kept thread or pinned)
    proj_thread_counts: dict[str, int] = {}
    proj_running_counts: dict[str, int] = {}
    for tid in kept_tids:
        if has_master_root and tid == master_root_raw_id:
            continue
        pid = raw_threads[tid].get("project_id")
        if pid and pid in raw_projects:
            proj_thread_counts[pid] = proj_thread_counts.get(pid, 0) + 1
            if thread_meta[tid]["status"] == "running":
                proj_running_counts[pid] = proj_running_counts.get(pid, 0) + 1

    included_projects: dict[str, dict[str, Any]] = {}
    projects_out: list[dict[str, Any]] = []
    nodes_by_id: dict[str, dict[str, Any]] = {root_id: root_node}

    for pid in sorted(raw_projects.keys(), key=lambda k: str(raw_projects[k].get("title") or k).lower()):
        p = raw_projects[pid]
        is_pinned = bool(p.get("pinned_at") or p.get("pinned"))
        t_count = proj_thread_counts.get(pid, 0)
        if t_count == 0 and not is_pinned:
            continue
        color, emoji = project_visuals(pid)
        title = _sanitize_title(p.get("title"), pid[:8])
        badge = project_badge(title)
        proj_node_id = f"proj:{machine}:{pid}"
        is_archived = bool(p.get("archived_at"))
        r_count = proj_running_counts.get(pid, 0)
        proj_entry = {
            "id": proj_node_id,
            "raw_project_id": pid,
            "project_id": pid,
            "machine": machine,
            "title": title,
            "workspace_root": p.get("workspace_root"),
            "color": color,
            "emoji": emoji,
            "badge": badge,
            "pinned": is_pinned,
            "archived": is_archived,
            "thread_count": t_count,
            "running_count": r_count,
        }
        included_projects[pid] = proj_entry
        projects_out.append(proj_entry)
        nodes_by_id[proj_node_id] = {
            "id": proj_node_id,
            "raw_id": pid,
            "machine": machine,
            "kind": "project",
            "title": title,
            "status": "running" if r_count > 0 else "idle",
            "parent_id": root_id,
            "project_id": proj_node_id,
            "raw_project_id": pid,
            "project_title": title,
            "project_color": color,
            "project_emoji": emoji,
            "project_badge": badge,
            "depth": 1,
            "child_count": 0,
            "model": None,
            "provider": None,
            "t3_link": None,
            "snippet": sanitize_snippet(str(p.get("workspace_root") or ""), max_chars=180),
            "duration_s": None,
            "started_at": None,
            "updated_at": p.get("updated_at"),
            "archived": is_archived,
            "pinned": is_pinned,
        }

    # Build thread and thread-backed subagent nodes
    for tid in sorted(kept_tids):
        if has_master_root and tid == master_root_raw_id:
            continue
        row = raw_threads[tid]
        meta = thread_meta[tid]
        pid = row.get("project_id")
        proj_entry = included_projects.get(pid) if pid else None
        color = proj_entry["color"] if proj_entry else "#94A3B8"
        emoji = proj_entry["emoji"] if proj_entry else "\U0001f4ac"
        badge = proj_entry["badge"] if proj_entry else "TH"

        parent_raw = parent_raw_map.get(tid)
        if parent_raw and parent_raw in kept_tids:
            parent_node_id = _node_id_for_thread(machine, parent_raw)
        elif proj_entry is not None:
            parent_node_id = proj_entry["id"]
        else:
            parent_node_id = root_id

        node_id = _node_id_for_thread(machine, tid)
        t3_link = f"t3-thread://v2/{resolved_env_id}/{tid}" if resolved_env_id else None
        nodes_by_id[node_id] = {
            "id": node_id,
            "raw_id": tid,
            "machine": machine,
            "kind": "subagent" if meta["is_subagent"] else "thread",
            "title": _sanitize_title(row.get("title"), "Untitled"),
            "status": meta["status"],
            "parent_id": parent_node_id,
            "project_id": proj_entry["id"] if proj_entry else None,
            "raw_project_id": pid if proj_entry else None,
            "project_title": proj_entry["title"] if proj_entry else None,
            "project_color": color,
            "project_emoji": emoji,
            "project_badge": badge,
            "depth": 0,
            "child_count": 0,
            "model": meta["model"],
            "provider": meta["provider"],
            "t3_link": t3_link,
            "snippet": snippets.get(tid, ""),
            "duration_s": meta["duration_s"],
            "started_at": meta.get("started_at"),
            "updated_at": row.get("updated_at") or row.get("created_at"),
            "settled": bool(meta["settled"]),
            "snoozed": bool(meta["snoozed"]),
            "archived": meta["archived"],
            "pinned": meta["pinned"],
        }

    # Build leaf subagent nodes (child_thread_id IS NULL); never expose prompt
    for sub in leaf_subagents:
        sub_id = str(sub.get("subagent_id") or "").strip()
        parent_raw = str(sub.get("thread_id") or "").strip()
        if not sub_id or not parent_raw or parent_raw not in kept_tids:
            continue
        parent_node_id = _node_id_for_thread(machine, parent_raw)
        parent_node = nodes_by_id.get(parent_node_id)
        if parent_node is None:
            continue
        sub_payload = sub.get("payload") if isinstance(sub.get("payload"), dict) else {}
        model, provider = _extract_model(sub_payload)
        if not model and sub_payload.get("executedModel"):
            model = str(sub_payload["executedModel"])
        if not provider:
            provider = sub.get("provider") or sub_payload.get("driver")
        started_at = sub.get("started_at") or sub_payload.get("startedAt")
        completed_at = sub.get("completed_at") or sub_payload.get("completedAt")
        updated_at = sub.get("updated_at") or sub_payload.get("updatedAt") or completed_at or started_at
        status = _resolve_subagent_status(sub.get("status") or sub_payload.get("status"), completed_at)
        parent_settled = bool(parent_node.get("settled", False))
        parent_snoozed = bool(parent_node.get("snoozed", False))
        if status not in {"running", "waiting"}:
            if parent_snoozed:
                status = "snoozed"
            elif parent_settled:
                status = "settled"
        duration_s = _compute_duration_s(started_at, completed_at, status == "running", now_utc)
        title = _sanitize_title(sub_payload.get("title") or sub.get("origin") or "Subagent", "Subagent")
        leaf_id = f"{machine}:sub:{sub_id}"
        nodes_by_id[leaf_id] = {
            "id": leaf_id,
            "raw_id": sub_id,
            "machine": machine,
            "kind": "subagent",
            "title": title,
            "status": status,
            "parent_id": parent_node_id,
            "project_id": parent_node.get("project_id"),
            "raw_project_id": parent_node.get("raw_project_id"),
            "project_title": parent_node.get("project_title"),
            "project_color": parent_node.get("project_color", "#94A3B8"),
            "project_emoji": parent_node.get("project_emoji", "\U0001f916"),
            "project_badge": parent_node.get("project_badge", "SB"),
            "depth": 0,
            "child_count": 0,
            "model": model,
            "provider": str(provider) if provider else None,
            "t3_link": None,
            "snippet": "",
            "started_at": started_at,
            "duration_s": duration_s,
            "updated_at": updated_at,
            "settled": parent_settled if status not in {"running", "waiting"} else False,
            "snoozed": parent_snoozed if status not in {"running", "waiting"} else False,
            "archived": bool(parent_node.get("archived", False)),
            "pinned": False,
        }

    # Cycle-breaking pass first so parent_id links form a strict tree before depth calculation
    for nid in sorted(nodes_by_id.keys()):
        if nid == root_id:
            continue
        visited: set[str] = set()
        cur: str | None = nid
        while cur is not None and cur != root_id:
            if cur in visited:
                node_obj = nodes_by_id[cur]
                proj_node_id = node_obj.get("project_id")
                fallback_parent = proj_node_id if (proj_node_id and proj_node_id in nodes_by_id) else root_id
                if fallback_parent == cur:
                    fallback_parent = root_id
                node_obj["parent_id"] = fallback_parent
                break
            visited.add(cur)
            node_obj = nodes_by_id.get(cur)
            if node_obj is None:
                break
            parent_id = node_obj.get("parent_id")
            if not parent_id or parent_id not in nodes_by_id or parent_id == cur:
                node_obj["parent_id"] = root_id
                break
            cur = parent_id

    depth_cache: dict[str, int] = {root_id: 0}

    def _compute_depth(nid: str) -> int:
        if nid in depth_cache:
            return depth_cache[nid]
        path: list[str] = []
        cur: str | None = nid
        while cur is not None and cur not in depth_cache:
            path.append(cur)
            node_obj = nodes_by_id.get(cur)
            if node_obj is None:
                break
            cur = node_obj.get("parent_id")
        base_depth = depth_cache.get(cur, 0) if cur is not None else 0
        for offset, ancestor_id in enumerate(reversed(path), start=1):
            depth_cache[ancestor_id] = base_depth + offset
        return depth_cache[nid]

    for nid in list(nodes_by_id.keys()):
        nodes_by_id[nid]["depth"] = _compute_depth(nid)

    child_counts: dict[str, int] = {}
    edges: list[dict[str, Any]] = []
    for nid, node in nodes_by_id.items():
        pid = node.get("parent_id")
        if pid and pid in nodes_by_id:
            child_counts[pid] = child_counts.get(pid, 0) + 1
            edges.append(
                {
                    "id": f"{pid}->{nid}",
                    "source": pid,
                    "target": nid,
                    "machine": machine,
                    "color": node.get("project_color", "#94A3B8"),
                    "status": node.get("status", "idle"),
                }
            )

    for nid, count in child_counts.items():
        nodes_by_id[nid]["child_count"] = count

    nodes_list = sorted(
        nodes_by_id.values(),
        key=lambda n: (n["depth"], n["kind"] != "root", n["kind"] != "project", n["id"]),
    )
    edges.sort(key=lambda e: e["id"])

    stats = {
        "total_nodes": len(nodes_list),
        "total_threads": sum(1 for n in nodes_list if n["kind"] == "thread"),
        "total_subagents": sum(1 for n in nodes_list if n["kind"] == "subagent"),
        "total_projects": len(projects_out),
        "running": sum(1 for n in nodes_list if n["status"] == "running"),
        "waiting": sum(1 for n in nodes_list if n["status"] == "waiting"),
        "idle": sum(1 for n in nodes_list if n["status"] == "idle"),
        "completed": sum(1 for n in nodes_list if n["status"] == "completed"),
        "snoozed": sum(1 for n in nodes_list if n["status"] == "snoozed"),
        "settled": sum(1 for n in nodes_list if n["status"] == "settled"),
        "failed": sum(1 for n in nodes_list if n["status"] == "failed"),
        "archived": sum(1 for n in nodes_list if n["archived"]),
        "max_depth": max((n["depth"] for n in nodes_list), default=0),
    }

    snap: dict[str, Any] = {
        "machine": machine,
        "environment_id": resolved_env_id,
        "env_id": resolved_env_id,
        "generated_at": now_iso,
        "last_seen_at": now_iso,
        "online": True,
        "error": None,
        "host_status": host_status,
        "root_id": root_id,
        "projects": projects_out,
        "nodes": nodes_list,
        "edges": edges,
        "stats": stats,
    }
    snap["hash"] = compute_snapshot_hash(snap)
    return snap
