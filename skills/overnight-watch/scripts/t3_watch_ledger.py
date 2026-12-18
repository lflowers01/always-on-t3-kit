#!/usr/bin/env python3
"""Overnight watch thread ledger, topology router, circuit breakers, tick runner, and morning reporter."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import html
import io
import json
import math
import os
from pathlib import Path
import posixpath
import re
import sqlite3
import sys
import tempfile
from typing import Any, Callable, Mapping, Sequence
import urllib.error
import urllib.request

sys.dont_write_bytecode = True

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

_FALLBACK_ALIASES: dict[str, str] = {
    "critical": "critical", "high": "tight", "tight": "tight", "elevated": "lean",
    "lean": "lean", "normal": "ok", "ok": "ok", "roomy": "roomy", "mega": "roomy", "roomy_shared": "roomy",
}
_FALLBACK_WATCHDOG = Path(
    os.environ.get("T3_KIT_WATCHDOG_STATUS")
    or str(Path.home() / ".always-on-t3" / "runtime" / "watchdog_status.json")
)
_TIER_RANK: dict[str, int] = {"critical": 0, "tight": 1, "lean": 2, "ok": 3, "roomy": 4}

try:
    import overnight_preflight as _preflight
except Exception:
    _preflight = None  # type: ignore[assignment]

STUDIO_LEVEL_ALIASES: dict[str, str] = {**_FALLBACK_ALIASES, **(getattr(_preflight, "STUDIO_LEVEL_ALIASES", None) or {})}
STUDIO_LEVEL_ALIASES.setdefault("mega", "roomy")
STUDIO_LEVEL_ALIASES.setdefault("roomy_shared", "roomy")
DEFAULT_HOST_WATCHDOG_STATUS: Path = Path(getattr(_preflight, "DEFAULT_HOST_WATCHDOG_STATUS", _FALLBACK_WATCHDOG))
_PF_NORM_LEVEL = getattr(_preflight, "normalize_studio_level", None)
_PF_EXTRACT_TEL = getattr(_preflight, "extract_telemetry_metrics", None)


def normalize_studio_level(level: Any) -> str | None:
    if not isinstance(level, str) or not level.strip():
        return None
    low = level.strip().lower()
    if low in STUDIO_LEVEL_ALIASES:
        return STUDIO_LEVEL_ALIASES[low]
    if callable(_PF_NORM_LEVEL):
        res = _PF_NORM_LEVEL(level)
        if isinstance(res, str) and res.strip():
            return STUDIO_LEVEL_ALIASES.get(res.strip().lower(), res.strip().lower())
    return None


CATEGORIES: tuple[str, ...] = (
    "supervisor_self", "consolidated_watcher", "do_not_disturb", "redundant_watcher",
    "settleable_subagent", "running_subagent", "priority_existing", "local_spawned", "active_existing",
)
SWARM_TOPOLOGIES: tuple[str, ...] = (
    "scout_synth", "dag_swarm", "tournament", "synthesis_studio", "hierarchical_subswarm", "run_workflow_pipeline",
)
SENTINEL_TOPOLOGIES: tuple[str, ...] = ("none_do_not_disturb", "none_drain_and_settle", "leaf_worker_no_children")
ALL_TOPOLOGIES: tuple[str, ...] = SWARM_TOPOLOGIES + SENTINEL_TOPOLOGIES

TOPOLOGY_PHRASE_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("hierarchical_subswarm", ("sub-coordinator", "subswarm", "swarms inside", "mega coordinator", "multi-deliverable coordinator")),
    ("run_workflow_pipeline", ("run_workflow", "workflow pipeline", "workflow script", "staged pipeline", "fan-out workflow")),
    ("tournament", ("tournament", "lean", "certificates", "arbitrage", "3d", "hillclimb", "ui redesign", "kernel", "solver")),
    ("synthesis_studio", ("synthesis studio", "literature", "memo", "spec", "follower growth", "open problem")),
    ("scout_synth", ("cost breakdown", "skill upgrade", "imu", "nowcast", "calibration", "shared-schema", "coupled", "fine-tune")),
)

INTERACTIVE_MODES: frozenset[str] = frozenset({"interactive", "study", "tutor", "grill-me", "plan"})
MODEL_POLICY: str = "emulated_antigravity_only_no_flash"
WRITE_SET_INVARIANT: str = "W(child) subseteq W(parent); pairwise-disjoint sibling writes"
DEFAULT_PRIORITY_PREFIXES: tuple[str, ...] = ()
DEFAULT_PROXY_HEALTH_URL: str = "http://127.0.0.1:48765/health"
DEFAULT_T3_SQLITE_PATH: Path = Path.home() / ".t3" / "userdata" / "statev2.sqlite"
DEFAULT_OVERNIGHT_STATE_DIR: Path = Path.home() / ".t3" / "overnight-watch"
NIGHT_STATE_SCHEMA_VERSION: int = 1
STAGE7_MAX_CODE_QUALITY_ROUND: int = 2
DEFAULT_MAX_UPSTREAM_ROUND_RETRIES: int = 3

TERMINAL_SUBAGENT_STATUSES: frozenset[str] = frozenset({"idle", "completed", "stopped", "failed", "cancelled", "canceled", "done"})
PROTECTED_CATEGORIES: frozenset[str] = frozenset({"supervisor_self", "consolidated_watcher", "do_not_disturb", "priority_existing", "local_spawned", "active_existing"})
SETTLE_ELIGIBLE_CATEGORIES: frozenset[str] = frozenset({"redundant_watcher", "settleable_subagent"})
PRESERVE_IF_EMPTY_KEYS: frozenset[str] = frozenset({"title", "createdBy", "creationSource", "projectId", "parentThreadId", "relationshipToParent", "link", "model", "providerInstanceId"})
ID_NAMESPACE_PREFIXES: tuple[str, ...] = ("mcp:launch:", "mcp:", "thread:subagent:", "thread:delegated-task:")
UNHEALTHY_PROXY_STATES: frozenset[str] = frozenset({"signed_out", "unhealthy", "down", "error", "auth_required", "sso_required", "offline"})

DIRECTOR_TITLE_RE = re.compile(r"\bdirector\b", re.IGNORECASE)
REDUNDANT_CLOCK_RE = re.compile(r"\b(?:clock|poller)\b", re.IGNORECASE)
TUTOR_WORD_RE = re.compile(r"\btutor(?:ing|s)?\b", re.IGNORECASE)
COURSE_CODE_RE = re.compile(r"\b(?:MATH|CHEM|PHYS|ENG|COM|CS|ECE|ME|STAT|BIO)\s*\d{3,4}[A-Z]?\b")
STUDY_EXTRA_RE = re.compile(r"\b(?:homework|coursework|midterm|gradescope|grill-me|do[-\s]?not[-\s]?disturb|keep[-\s]?open|no[-\s]?settle)\b", re.IGNORECASE)
UPSTREAM_TIMEOUT_RE = re.compile(
    r"(?:10[-\s]minute|provider retry timeout|upstream\s+(?:provider\s+|proxy\s+)?timeout|"
    r"getaddrinfo|eai_again|econnreset|econnrefused|etimedout|socket hang up|"
    r"\b(?:502|503|504)\b|bad gateway|attempt exceeded \d+s|gemproxy[^\n]*timeout|"
    r"transient network|router drop|upstream[^\n]*(?:drop|reset|unavailable|timed out))",
    re.IGNORECASE,
)
HUMAN_DECISION_RE = re.compile(
    r"(?:sign[-\s]?off|go[-\s]?public|destructive approval|"
    r"awaiting (?:human|user|operator) (?:approval|decision|input|confirmation)|"
    r"waiting on (?:user|human|operator)|"
    r"need(?:s)? (?:your|human|user|operator) (?:approval|decision|input|sign[-\s]?off)|"
    r"\bmfa\b|\b2fa\b|captcha|recaptcha|turnstile|anti[-\s]?bot|verify you are human|"
    r"sso[-\s]?reauth|interactive (?:login|auth|reauth))",
    re.IGNORECASE,
)
LOCAL_USER_PATH_RE = re.compile(r"(?:[A-Za-z]:[\\/]|(?<![A-Za-z0-9_.-])/)" + r"(?:Users|home)[\\/][A-Za-z0-9._-]+", re.IGNORECASE)
STAGE7_CODE_QUALITY_RE = re.compile(
    r"(?:thermo[-_\s]*(?:nuclear[-_\s]*)?(?:code[-_\s]*)?qual(?:ity)?|thermo[-_\s]*qual)",
    re.IGNORECASE,
)
STAGE7_CONTEXT_RE = re.compile(
    r"(?:stage\s*7|\bs7\b|thermo[-_\s]*nuclear|thermo[-_\s]*qual|l5[-_\s]*skeptic|pstack\s+thermos)",
    re.IGNORECASE,
)
STAGE7_ROUND_RE = re.compile(r"(?:\bround\s*([0-9]+)\b|\br([0-9]+)\b)", re.IGNORECASE)
EM_DASH_CHAR, EN_DASH_CHAR = chr(0x2014), chr(0x2013)


def _now_iso(now_ts: float | None = None) -> str:
    return (datetime.fromtimestamp(now_ts, tz=timezone.utc) if now_ts is not None else datetime.now(timezone.utc)).isoformat()


def _parse_csv_ids(raw: str | Sequence[str] | None) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, str):
        return [t.strip() for t in raw.split(",") if t.strip()]
    out: list[str] = []
    for item in raw:
        if isinstance(item, str):
            out.extend(t.strip() for t in item.split(",") if t.strip())
        elif item is not None and str(item).strip():
            out.append(str(item).strip())
    return out


def _first_finite_float(mapping: Mapping[str, Any], keys: Sequence[str]) -> float | None:
    for key in keys:
        val = mapping.get(key)
        if isinstance(val, bool) or val is None:
            continue
        if isinstance(val, (int, float)) and math.isfinite(float(val)):
            return float(val)
        if isinstance(val, str) and val.strip():
            try:
                fval = float(val.strip().rstrip("%"))
                if math.isfinite(fval):
                    return fval
            except ValueError:
                continue
    return None


def _int_field(mapping: Mapping[str, Any], *keys: str) -> int:
    for key in keys:
        val = mapping.get(key)
        if isinstance(val, int) and not isinstance(val, bool):
            return val
    return 0


def _parse_iso_timestamp(value: Any) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value) if math.isfinite(float(value)) and float(value) >= 0 else -1.0
    if not isinstance(value, str) or not value.strip():
        return -1.0
    norm = value.strip()
    if norm.endswith("Z"):
        norm = norm[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(norm)
        return (dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)).timestamp()
    except ValueError:
        return -1.0


def _unwrap_json_payload(obj: Any, max_depth: int = 4) -> Any:
    cur = obj
    for _ in range(max_depth):
        if isinstance(cur, str):
            s = cur.strip()
            if s[:1] in "[{":
                try:
                    cur = json.loads(s)
                    continue
                except json.JSONDecodeError:
                    break
            break
        if isinstance(cur, dict):
            if any(k in cur for k in ("threads", "items", "contracts")):
                break
            unwrapped = False
            for key in ("output", "result"):
                inner = cur.get(key)
                if isinstance(inner, (dict, list)):
                    cur, unwrapped = inner, True
                    break
                if isinstance(inner, str) and inner.strip()[:1] in "[{":
                    try:
                        cur, unwrapped = json.loads(inner.strip()), True
                        break
                    except json.JSONDecodeError:
                        break
            if unwrapped:
                continue
            content = cur.get("content")
            if isinstance(content, list) and len(content) == 1 and isinstance(content[0], dict):
                txt = content[0].get("text")
                if isinstance(txt, str) and txt.strip()[:1] in "[{":
                    try:
                        cur = json.loads(txt.strip())
                        continue
                    except json.JSONDecodeError:
                        break
        break
    return cur


def load_json_file(path: Path) -> Any:
    resolved = path.expanduser()
    if not resolved.is_file():
        raise FileNotFoundError(f"Required JSON file not found: {resolved}")
    try:
        raw_text = resolved.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise FileNotFoundError(f"Unable to read JSON file {resolved}: {exc}") from exc
    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in {resolved}: {exc}") from exc
    return _unwrap_json_payload(parsed)


def _safe_json_loads(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str) or not raw.strip():
        return {}
    try:
        val = json.loads(raw)
        return val if isinstance(val, dict) else {}
    except json.JSONDecodeError:
        return {}


def load_sqlite_snapshot(sqlite_path: Path | str | None = None) -> dict[str, Any]:
    db_path = Path(sqlite_path).expanduser().resolve() if sqlite_path is not None else DEFAULT_T3_SQLITE_PATH.resolve()
    if not db_path.is_file():
        raise FileNotFoundError(f"T3 SQLite database not found: {db_path}")
    uri = f"file:{db_path.as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA query_only = ON")
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "orchestration_v2_projection_threads" not in tables:
            raise ValueError(f"SQLite database {db_path} lacks orchestration_v2_projection_threads table.")

        projects: list[dict[str, Any]] = []
        if "projection_projects" in tables:
            for row in conn.execute(
                "SELECT project_id, title, workspace_root, created_at, updated_at, archived_at, pinned_at "
                "FROM projection_projects WHERE deleted_at IS NULL ORDER BY updated_at DESC"
            ).fetchall():
                projects.append({
                    "projectId": row["project_id"],
                    "title": row["title"] or "",
                    "workspaceRoot": row["workspace_root"] or "",
                    "archived": row["archived_at"] is not None,
                    "pinned": row["pinned_at"] is not None,
                    "createdAt": row["created_at"],
                    "updatedAt": row["updated_at"],
                })

        latest_runs: dict[str, dict[str, Any]] = {}
        if "orchestration_v2_projection_runs" in tables:
            for row in conn.execute(
                "SELECT run_id, thread_id, ordinal, status, requested_at, completed_at, payload_json "
                "FROM orchestration_v2_projection_runs"
            ).fetchall():
                tid = str(row["thread_id"] or "").strip()
                if not tid:
                    continue
                ord_val = int(row["ordinal"] or 0)
                req_at = str(row["requested_at"] or "")
                prev = latest_runs.get(tid)
                if prev is None or (ord_val, req_at) > (prev["ordinal"], prev["requested_at"]):
                    latest_runs[tid] = {
                        "run_id": row["run_id"],
                        "ordinal": ord_val,
                        "status": str(row["status"] or "unknown").strip().lower(),
                        "requested_at": req_at,
                        "completed_at": row["completed_at"],
                        "payload": _safe_json_loads(row["payload_json"]),
                    }

        subagents_by_parent: dict[str, list[dict[str, Any]]] = {}
        child_to_parent: dict[str, str] = {}
        subagent_rows: list[dict[str, Any]] = []
        if "orchestration_v2_projection_subagents" in tables:
            for row in conn.execute(
                "SELECT subagent_id, thread_id, run_id, child_thread_id, status, started_at, completed_at, updated_at, payload_json "
                "FROM orchestration_v2_projection_subagents ORDER BY updated_at DESC"
            ).fetchall():
                pj = _safe_json_loads(row["payload_json"])
                p_tid = str(row["thread_id"] or "").strip()
                c_tid = str(row["child_thread_id"] or pj.get("childThreadId") or "").strip()
                st = str(row["status"] or pj.get("status") or "unknown").strip().lower()
                entry = {
                    "subagentId": row["subagent_id"],
                    "parentThreadId": p_tid,
                    "childThreadId": c_tid,
                    "title": str(pj.get("title") or "").strip(),
                    "status": st,
                    "model": str(pj.get("model") or (pj.get("modelSelection") or {}).get("model") or "").strip() or None,
                    "startedAt": row["started_at"],
                    "completedAt": row["completed_at"],
                    "updatedAt": row["updated_at"],
                }
                subagent_rows.append(entry)
                if p_tid:
                    subagents_by_parent.setdefault(p_tid, []).append(entry)
                if c_tid and p_tid:
                    child_to_parent[c_tid] = p_tid

        item_counts: dict[str, int] = {}
        if "orchestration_v2_projection_thread_item_counts" in tables:
            for row in conn.execute("SELECT thread_id, item_count FROM orchestration_v2_projection_thread_item_counts").fetchall():
                item_counts[str(row["thread_id"])] = int(row["item_count"] or 0)

        raw_threads = conn.execute(
            "SELECT thread_id, project_id, title, default_provider, runtime_mode, interaction_mode, "
            "created_at, updated_at, archived_at, deleted_at, provider_instance_id, payload_json "
            "FROM orchestration_v2_projection_threads WHERE deleted_at IS NULL ORDER BY updated_at DESC"
        ).fetchall()

        all_threads: list[dict[str, Any]] = []
        unsettled_ids: list[str] = []
        for row in raw_threads:
            tid = str(row["thread_id"] or "").strip()
            if not tid:
                continue
            pj = _safe_json_loads(row["payload_json"])
            settled_ov = pj.get("settledOverride")
            settled_at = pj.get("settledAt")
            unsettled_at = pj.get("unsettledAt")
            if isinstance(settled_ov, bool):
                settled = settled_ov
            elif settled_at:
                settled = not (isinstance(unsettled_at, str) and isinstance(settled_at, str) and unsettled_at > settled_at)
            else:
                settled = False
            archived = bool(row["archived_at"] is not None or pj.get("archivedAt") is not None)
            pinned = bool(pj.get("pinnedAt") is not None or pj.get("pinned") is True)
            snoozed_until = pj.get("snoozedUntil")
            snoozed = _is_active_snooze({"snoozedUntil": snoozed_until, "snoozed": bool(pj.get("snoozed", False))})
            auto_settle_disabled = bool(pj.get("autoSettleDisabledAt") is not None or pj.get("autoSettleDisabled"))
            lineage = pj.get("lineage") if isinstance(pj.get("lineage"), dict) else {}
            parent_tid = lineage.get("parentThreadId") or pj.get("parentThreadId") or child_to_parent.get(tid)
            rel_parent = lineage.get("relationshipToParent") or pj.get("relationshipToParent") or ("subagent" if tid in child_to_parent else None)
            msel = pj.get("modelSelection") if isinstance(pj.get("modelSelection"), dict) else {}
            run_info = latest_runs.get(tid)
            run_status = run_info["status"] if run_info else "idle"
            parent_subs = subagents_by_parent.get(tid, [])
            pending_bg = [
                {
                    "taskId": s["subagentId"],
                    "kind": "subagent",
                    "description": s["title"] or s["childThreadId"],
                    "childThreadId": s["childThreadId"],
                    "status": s["status"],
                }
                for s in parent_subs
                if s["status"] in {"running", "queued"}
            ]
            eff_status = "waiting" if (pending_bg and run_status in {"completed", "idle"}) else run_status
            run_payload = run_info["payload"] if run_info else {}
            last_err = run_payload.get("error") or run_payload.get("lastError") or run_payload.get("failureReason")
            t_obj: dict[str, Any] = {
                "threadId": tid,
                "projectId": row["project_id"] or pj.get("projectId"),
                "title": str(row["title"] or pj.get("title") or "").strip(),
                "createdBy": str(pj.get("createdBy") or "").strip() or None,
                "creationSource": str(pj.get("creationSource") or "").strip() or None,
                "status": eff_status,
                "latestRunId": run_info["run_id"] if run_info else None,
                "providerInstanceId": row["provider_instance_id"] or msel.get("instanceId") or pj.get("providerInstanceId"),
                "model": msel.get("model") or pj.get("model"),
                "runtimeMode": row["runtime_mode"] or pj.get("runtimeMode"),
                "interactionMode": row["interaction_mode"] or pj.get("interactionMode") or "default",
                "settled": settled,
                "settledAt": settled_at,
                "snoozed": snoozed,
                "snoozedUntil": snoozed_until,
                "pinned": pinned,
                "archived": archived,
                "autoSettleDisabled": auto_settle_disabled,
                "blockedOnThreadWait": bool(pj.get("blockedOnThreadWait", False)),
                "pendingBackgroundTasks": pending_bg,
                "subagents": parent_subs[:30],
                "parentThreadId": parent_tid,
                "relationshipToParent": rel_parent,
                "itemCount": item_counts.get(tid, 0),
                "createdAt": row["created_at"] or pj.get("createdAt"),
                "updatedAt": row["updated_at"] or pj.get("updatedAt"),
            }
            if last_err:
                t_obj["lastError"] = str(last_err)[:600]
            all_threads.append(t_obj)
            if not settled and not archived:
                unsettled_ids.append(tid)

        if unsettled_ids and "orchestration_v2_projection_messages" in tables:
            msg_by_tid: dict[str, str] = {}
            placeholders = ",".join("?" for _ in unsettled_ids)
            for row in conn.execute(
                f"SELECT thread_id, role, updated_at, payload_json, search_text "
                f"FROM orchestration_v2_projection_messages "
                f"WHERE thread_id IN ({placeholders}) ORDER BY updated_at DESC",
                unsettled_ids,
            ).fetchall():
                mtid = str(row["thread_id"] or "")
                if mtid in msg_by_tid:
                    continue
                stxt = row["search_text"]
                if isinstance(stxt, str) and stxt.strip():
                    msg_by_tid[mtid] = stxt.strip()[:600]
                else:
                    mpj = _safe_json_loads(row["payload_json"])
                    txt = mpj.get("text") or mpj.get("content")
                    if isinstance(txt, str) and txt.strip():
                        msg_by_tid[mtid] = txt.strip()[:600]
            for t_obj in all_threads:
                snippet = msg_by_tid.get(t_obj["threadId"])
                if snippet:
                    t_obj["lastMessage"] = snippet

        unsettled_threads = [t for t in all_threads if not t["settled"] and not t["archived"]]
        return {
            "source": "sqlite",
            "sqlite_path": str(db_path),
            "captured_at": _now_iso(),
            "projects": projects,
            "all_threads": all_threads,
            "unsettled_threads": unsettled_threads,
            "subagents_summary": {
                "total": len(subagent_rows),
                "running": sum(1 for s in subagent_rows if s["status"] == "running"),
                "completed": sum(1 for s in subagent_rows if s["status"] == "completed"),
                "failed": sum(1 for s in subagent_rows if s["status"] in {"failed", "interrupted"}),
            },
        }
    finally:
        conn.close()


def load_threads_payload(path: Path) -> tuple[list[dict[str, Any]], str | None]:
    payload = load_json_file(path)
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)], None
    if isinstance(payload, dict):
        raw = payload.get("threads") if isinstance(payload.get("threads"), list) else payload.get("items")
        if not isinstance(raw, list):
            raise ValueError(f"JSON object in {path} lacks a 'threads' or 'items' list.")
        curr = payload.get("currentThreadId")
        return [x for x in raw if isinstance(x, dict)], (curr.strip() if isinstance(curr, str) and curr.strip() else None)
    raise ValueError(f"Unsupported thread payload root type {type(payload).__name__} in {path}.")


def _merge_thread_entries(existing: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    def richness(e: dict[str, Any]) -> tuple[int, int, int]:
        cnt = e.get("itemCount")
        return (sum(1 for v in e.values() if v not in (None, "", [])), int(cnt) if isinstance(cnt, int) and not isinstance(cnt, bool) else -1, len(e))

    ta = _parse_iso_timestamp(existing.get("updatedAt") or existing.get("createdAt"))
    tb = _parse_iso_timestamp(incoming.get("updatedAt") or incoming.get("createdAt"))
    ra, rb = richness(existing), richness(incoming)
    inc_wins = (tb > ta) if (tb != ta and tb >= 0 and ta >= 0) else ((rb > ra) if rb != ra else (tb >= ta))
    winner, loser = (incoming, existing) if inc_wins else (existing, incoming)
    merged = dict(loser)
    for k, v in winner.items():
        merged[k] = loser[k] if (v in (None, "") and k in PRESERVE_IF_EMPTY_KEYS and loser.get(k) not in (None, "")) else v
    return merged


def merge_and_deduplicate_threads(primary_threads: Sequence[dict[str, Any]], extra_threads: Sequence[dict[str, Any]] = ()) -> list[dict[str, Any]]:
    by_id: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for src in (primary_threads, extra_threads):
        for item in src:
            if not isinstance(item, dict):
                continue
            tid = str(item.get("threadId") or item.get("id") or "").strip()
            if not tid:
                continue
            norm = {**item, "threadId": tid}
            if tid not in by_id:
                by_id[tid] = norm
                order.append(tid)
            else:
                by_id[tid] = _merge_thread_entries(by_id[tid], norm)
    return [by_id[tid] for tid in order]


def _id_matches(tid: str, patterns: Sequence[str]) -> bool:
    if not tid or not patterns:
        return False
    tid_low = tid.lower()
    stripped = [tid_low[len(p) :] for p in ID_NAMESPACE_PREFIXES if tid_low.startswith(p)]
    for raw_pat in patterns:
        pat = raw_pat.strip().lower()
        if pat and (tid_low == pat or tid_low.startswith(pat) or (len(pat) >= 6 and any(v == pat or v.startswith(pat) for v in stripped))):
            return True
    return False


def _ids_match_bidirectional(tid: str, candidate_id: str) -> bool:
    return bool(tid and candidate_id and (_id_matches(tid, (candidate_id,)) or (len(tid.strip()) >= 6 and _id_matches(candidate_id, (tid,)))))


def _coerce_path_list(val: Any) -> list[str]:
    if isinstance(val, str):
        return [val.strip()] if val.strip() else []
    if isinstance(val, Sequence) and not isinstance(val, (bytes, bytearray)):
        return [str(x).strip() for x in val if x is not None and str(x).strip()]
    return []


def _normalize_contract_path(raw_path: Any) -> str:
    text = str(raw_path or "").strip().replace("\\", "/")
    if not text:
        return ""
    if text == "~" or text.startswith("~/"):
        text = Path(text).expanduser().as_posix()
    text = re.sub(r"/+", "/", text)
    normed = posixpath.normpath(text.rstrip("/") if text != "/" else text)
    return (normed.rstrip("/") if normed != "/" else normed).lower()


def _path_is_within(raw_child: Any, raw_parent: Any) -> bool:
    c, p = _normalize_contract_path(raw_child), _normalize_contract_path(raw_parent)
    if not c or not p:
        return False
    is_rel = not c.startswith("/") and ":" not in c.split("/")[0]
    return c == p or (p == "/" and c.startswith("/")) or (p == "." and is_rel) or c.startswith(p + "/")


def _paths_overlap(raw_a: Any, raw_b: Any) -> bool:
    return _path_is_within(raw_a, raw_b) or _path_is_within(raw_b, raw_a)


def load_sibling_contracts(source: Path | str | Mapping[str, Any] | Sequence[dict[str, Any]] | None) -> list[dict[str, Any]]:
    if source is None:
        return []
    if isinstance(source, str):
        s = source.strip()
        if not s:
            return []
        payload = _unwrap_json_payload(json.loads(s)) if s[0] in "[{" else load_json_file(Path(s).expanduser())
    elif isinstance(source, Path):
        payload = load_json_file(source.expanduser())
    else:
        payload = source
    if isinstance(payload, Mapping):
        raw = payload.get("contracts")
        if not isinstance(raw, list):
            raise ValueError("Sibling contracts JSON object must contain a 'contracts' list.")
        return [dict(x) for x in raw if isinstance(x, Mapping)]
    if isinstance(payload, Sequence) and not isinstance(payload, (str, bytes, bytearray)):
        return [dict(x) for x in payload if isinstance(x, Mapping)]
    raise ValueError(f"Unsupported sibling contracts payload type: {type(payload).__name__}")


def validate_sibling_contracts(contracts_input: Any = None) -> dict[str, Any]:
    contracts = load_sibling_contracts(contracts_input)
    overlaps: list[dict[str, Any]] = []
    enriched: list[dict[str, Any]] = []
    for idx, entry in enumerate(contracts):
        pid = str(entry.get("producer_id") or entry.get("producer_thread_id") or entry.get("producer") or "").strip()
        cid = str(entry.get("consumer_id") or entry.get("consumer_thread_id") or entry.get("consumer") or "").strip()
        exp_dir = str(entry.get("shared_export_dir") or "").strip()
        p_writes = _coerce_path_list(entry.get("producer_write_set") if "producer_write_set" in entry else entry.get("producer_repo"))
        c_writes = _coerce_path_list(entry.get("consumer_write_set") if "consumer_write_set" in entry else entry.get("consumer_repo"))
        c_issues: list[dict[str, Any]] = []

        def add_issue(reason: str, **extra: Any) -> None:
            issue = {"contract_index": idx, "producer_id": pid, "consumer_id": cid, "reason": reason, **extra}
            c_issues.append(issue)
            overlaps.append(issue)

        if not pid or not cid or _ids_match_bidirectional(pid, cid) or not exp_dir or not p_writes or not c_writes:
            add_issue("incomplete_sibling_contract")
        for pp in p_writes:
            for cp in c_writes:
                if _paths_overlap(pp, cp):
                    add_issue("producer_consumer_write_set_overlap", producer_path=pp, consumer_path=cp)
        if exp_dir:
            if p_writes and not any(_path_is_within(exp_dir, pp) for pp in p_writes):
                add_issue("shared_export_dir_outside_producer_write_set", shared_export_dir=exp_dir)
            for cp in c_writes:
                if _paths_overlap(exp_dir, cp):
                    add_issue("consumer_writes_shared_export_dir", shared_export_dir=exp_dir, consumer_path=cp)
        disjoint = not c_issues
        enriched.append({
            **entry, "producer_id": pid, "consumer_id": cid, "shared_export_dir": exp_dir,
            "producer_write_set": p_writes, "consumer_write_set": c_writes,
            "artifact_description": str(entry.get("artifact_description") or "").strip(),
            "producer_access_mode": "read_write_export", "consumer_access_mode": "read_only_import",
            "access_modes": {"producer": "read_write_export", "consumer": "read_only_import"},
            "write_sets_disjoint": disjoint, "valid": disjoint, "overlaps": c_issues,
        })

    writes: list[tuple[int, str, str]] = []
    for idx, e in enumerate(enriched):
        if e["producer_id"]:
            writes.extend((idx, e["producer_id"], p) for p in (*e["producer_write_set"], *([e["shared_export_dir"]] if e["shared_export_dir"] else [])))
        if e["consumer_id"]:
            writes.extend((idx, e["consumer_id"], p) for p in e["consumer_write_set"])
    for i, (ia, ta, pa) in enumerate(writes):
        for ib, tb, pb in writes[i + 1 :]:
            if ia != ib and not _ids_match_bidirectional(ta, tb) and _paths_overlap(pa, pb):
                issue = {"contract_index": ib, "other_contract_index": ia, "thread_a": ta, "thread_b": tb, "reason": "cross_contract_write_set_overlap", "path_a": pa, "path_b": pb}
                overlaps.append(issue)
                for ci in (ia, ib):
                    enriched[ci]["overlaps"].append(issue)
                    enriched[ci]["write_sets_disjoint"] = enriched[ci]["valid"] = False
    return {"valid": not overlaps, "contracts_checked": len(contracts), "overlaps": overlaps, "contracts": enriched}


def _build_sibling_links_for_thread(tid: str, contracts: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    if not tid:
        return []
    links: list[dict[str, Any]] = []
    for c in contracts:
        base = {
            "producer_id": c["producer_id"], "consumer_id": c["consumer_id"], "shared_export_dir": c["shared_export_dir"],
            "producer_write_set": list(c["producer_write_set"]), "consumer_write_set": list(c["consumer_write_set"]),
            "artifact_description": c["artifact_description"], "write_sets_disjoint": bool(c["write_sets_disjoint"]), "overlaps": list(c["overlaps"]),
        }
        if _ids_match_bidirectional(tid, c["producer_id"]):
            links.append({**base, "role": "producer", "access_mode": "read_write_export", "peer_thread_id": c["consumer_id"]})
        if _ids_match_bidirectional(tid, c["consumer_id"]):
            links.append({**base, "role": "consumer", "access_mode": "read_only_import", "peer_thread_id": c["producer_id"]})
    return links


def _parse_topology_overrides(raw: Any) -> list[tuple[str, str]]:
    if raw is None:
        return []
    if isinstance(raw, Path):
        return _parse_topology_overrides(load_json_file(raw.expanduser()))
    pairs: list[tuple[str, str]] = []
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return []
        if s[0] in "[{":
            return _parse_topology_overrides(_unwrap_json_payload(json.loads(s)))
        if "=" not in s and Path(s).expanduser().is_file():
            return _parse_topology_overrides(load_json_file(Path(s).expanduser()))
        for tok in (t.strip() for t in s.split(",") if t.strip()):
            if "=" not in tok:
                raise ValueError(f"Invalid topology override '{tok}'; expected <id>=<topology> or JSON.")
            pat, topo = (p.strip() for p in tok.split("=", 1))
            if not pat or topo.lower() not in ALL_TOPOLOGIES:
                raise ValueError(f"Unsupported topology override '{tok}'.")
            pairs.append((pat, topo.lower()))
        return pairs
    if isinstance(raw, Mapping):
        for k, v in raw.items():
            pat, topo = str(k).strip(), str(v).strip().lower()
            if not pat or topo not in ALL_TOPOLOGIES:
                raise ValueError(f"Unsupported topology override '{k}={v}'.")
            pairs.append((pat, topo))
        return pairs
    for entry in raw:
        if isinstance(entry, (str, Mapping)):
            pairs.extend(_parse_topology_overrides(entry))
        elif isinstance(entry, Sequence) and len(entry) == 2:
            pat, topo = str(entry[0]).strip(), str(entry[1]).strip().lower()
            if not pat or topo not in ALL_TOPOLOGIES:
                raise ValueError(f"Unsupported topology override '{entry}'.")
            pairs.append((pat, topo))
        else:
            raise ValueError(f"Invalid topology override entry: {entry!r}")
    return pairs


def _recommend_topology(*, tid: str, title: str, category: str, raw: Mapping[str, Any], override_pairs: Sequence[tuple[str, str]] = ()) -> tuple[str, str]:
    if category == "do_not_disturb":
        return ("none_do_not_disturb", "sentinel_do_not_disturb")
    if category == "redundant_watcher":
        return ("none_drain_and_settle", "sentinel_redundant_watcher")
    if category in {"settleable_subagent", "running_subagent"}:
        return ("leaf_worker_no_children", f"sentinel_{category}")
    for pat, topo in override_pairs:
        if _id_matches(tid, (pat,)):
            return (topo, f"cli_topology_override:{pat}")
    for field in ("topologyOverride", "recommendedTopology"):
        val = raw.get(field)
        if isinstance(val, str) and val.strip().lower() in ALL_TOPOLOGIES:
            return (val.strip().lower(), f"thread_field:{field}")
    rho = _first_finite_float(raw, ("couplingRho", "rho_x"))
    if rho is not None:
        return ("scout_synth", f"coupling_rho_ge_0.35:{rho:.3f}") if rho >= 0.35 else ("dag_swarm", f"coupling_rho_lt_0.35:{rho:.3f}")
    if category in {"supervisor_self", "consolidated_watcher"}:
        return ("hierarchical_subswarm", f"control_category:{category}")
    if bool(raw.get("hasSubcoordinators")):
        return ("hierarchical_subswarm", "flag:hasSubcoordinators")
    if bool(raw.get("useRunWorkflow")):
        return ("run_workflow_pipeline", "flag:useRunWorkflow")
    tlow = title.lower()
    for topo, phrases in TOPOLOGY_PHRASE_RULES:
        for ph in phrases:
            if (len(ph) <= 4 and ph.isalnum() and re.search(rf"\b{re.escape(ph)}\b", tlow)) or (not (len(ph) <= 4 and ph.isalnum()) and ph in tlow):
                return (topo, f"title_phrase:{ph}")
    return ("dag_swarm", "default_disjoint_dag_swarm")


def _is_dnd_study_title(title: str) -> bool:
    low = title.lower()
    return bool(
        any(tok in low for tok in ("study exam", "exam ", "flashcard", "practice quiz", "lms study"))
        or low.endswith(" exam") or TUTOR_WORD_RE.search(low) or COURSE_CODE_RE.search(title) or STUDY_EXTRA_RE.search(low)
    )


def _is_dormant_thread(item: Mapping[str, Any]) -> bool:
    return bool(item.get("settled") or item.get("snoozed") or item.get("archived"))


def _is_active_snooze(raw: Mapping[str, Any]) -> bool:
    until = raw.get("snoozedUntil")
    if isinstance(until, str) and until.strip():
        ts = _parse_iso_timestamp(until)
        return True if ts < 0 else ts > datetime.now(timezone.utc).timestamp()
    return bool(raw.get("snoozed", False))


def _determine_category(
    tid: str, title: str, status: str, pinned: bool, created_by: str, is_subagent: bool,
    supervisor_ids: Sequence[str], watcher_ids: Sequence[str], dnd_ids: Sequence[str],
    priority_ids: Sequence[str], interaction_mode: str = "",
) -> str:
    tlow = title.lower()
    if _id_matches(tid, supervisor_ids) or (not is_subagent and ("overnight t3 thread supervision" in tlow or "overnight watch" in tlow)):
        return "supervisor_self"
    if _id_matches(tid, watcher_ids) or (not is_subagent and bool(DIRECTOR_TITLE_RE.search(title)) and not _id_matches(tid, dnd_ids)):
        return "consolidated_watcher"
    if _id_matches(tid, dnd_ids) or pinned or interaction_mode in INTERACTIVE_MODES or (not is_subagent and _is_dnd_study_title(title)):
        return "do_not_disturb"
    if is_subagent:
        return "settleable_subagent" if status in TERMINAL_SUBAGENT_STATUSES else "running_subagent"
    if _id_matches(tid, priority_ids):
        return "priority_existing"
    if created_by == "agent" and ("(local)" in tlow or "zerg mega cook" in tlow) and "open problem" not in tlow and "(public)" not in tlow:
        return "local_spawned"
    if not is_subagent and bool(REDUNDANT_CLOCK_RE.search(title)):
        return "redundant_watcher"
    return "active_existing"


def _compute_settle_blocker(category: str, settled: bool, status: str, pending_bg_count: int, can_settle_now: bool, settle_protected: bool = False) -> str | None:
    if can_settle_now:
        return None
    if settled:
        return "already_settled"
    if category == "do_not_disturb" or (settle_protected and category not in PROTECTED_CATEGORIES):
        return "do_not_disturb_protected"
    if category in ("supervisor_self", "consolidated_watcher"):
        return "supervisor_or_consolidated_watcher"
    if category in ("priority_existing", "local_spawned", "active_existing"):
        return "active_work_thread"
    if status == "running" or category == "running_subagent":
        return "running_turn_must_stop_or_complete_first"
    return "pending_background_tasks" if pending_bg_count > 0 else "running_turn_must_stop_or_complete_first"


def classify_thread(
    raw: dict[str, Any], *, supervisor_ids: Sequence[str] = (), watcher_ids: Sequence[str] = (),
    dnd_ids: Sequence[str] = (), priority_ids: Sequence[str] = DEFAULT_PRIORITY_PREFIXES,
    local_parent_ids: set[str] | None = None, topology_overrides: Any = None,
    sibling_links: Sequence[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    tid = str(raw.get("threadId") or raw.get("id") or "").strip()
    title = str(raw.get("title") or "").strip()
    status = str(raw.get("status") or raw.get("runState") or raw.get("state") or "unknown").strip().lower()
    settled, pinned, snoozed, archived = bool(raw.get("settled", False)), bool(raw.get("pinned", False)), _is_active_snooze(raw), bool(raw.get("archived", False))
    auto_settle_disabled = bool(raw.get("auto_settle_disabled") or raw.get("autoSettleDisabled"))
    interaction_mode = str(raw.get("interactionMode") or "").strip().lower()
    created_by = str(raw.get("createdBy") or "").strip().lower()
    rel_parent = str(raw.get("relationshipToParent") or "").strip()
    parent_raw = raw.get("parentThreadId")
    parent_tid = parent_raw.strip() if isinstance(parent_raw, str) and parent_raw.strip() else None
    pending_bg = list(raw["pendingBackgroundTasks"]) if isinstance(raw.get("pendingBackgroundTasks"), list) else []
    is_subagent = rel_parent.lower() == "subagent" or tid.lower().startswith(("thread:subagent:", "thread:delegated-task:"))
    category = _determine_category(tid, title, status, pinned, created_by, is_subagent, supervisor_ids, watcher_ids, dnd_ids, priority_ids, interaction_mode)
    is_local_desc = bool(is_subagent and parent_tid and local_parent_ids and any(_ids_match_bidirectional(parent_tid, lp) for lp in local_parent_ids))
    pub_gate = "read_only_do_not_disturb" if category == "do_not_disturb" else ("local_only_hold" if (category == "local_spawned" or is_local_desc) else "preserve_existing_permissions")
    send_blocked = bool(category == "do_not_disturb" or interaction_mode in INTERACTIVE_MODES or snoozed or archived)
    settle_protected = bool(snoozed or archived or auto_settle_disabled or interaction_mode in INTERACTIVE_MODES)
    can_settle_now = bool(not settled and not settle_protected and status != "running" and not pending_bg and category in SETTLE_ELIGIBLE_CATEGORIES)
    rec_topo, topo_reason = _recommend_topology(tid=tid, title=title, category=category, raw=raw, override_pairs=_parse_topology_overrides(topology_overrides))
    links = [dict(x) for x in (sibling_links if sibling_links is not None else (raw.get("sibling_links") if isinstance(raw.get("sibling_links"), list) else ())) if isinstance(x, Mapping)]
    return {
        **raw, "threadId": tid, "title": title, "status": status, "settled": settled, "pinned": pinned,
        "snoozed": snoozed, "archived": archived, "auto_settle_disabled": auto_settle_disabled,
        "requires_settle_guard": bool(category in SETTLE_ELIGIBLE_CATEGORIES), "parentThreadId": parent_tid,
        "relationshipToParent": rel_parent or None, "pendingBackgroundTasks": pending_bg, "category": category,
        "publicity_gate": pub_gate, "steer_allowed": bool(status == "running" and not send_blocked),
        "recommended_send_mode": "do_not_send" if send_blocked else "auto", "can_settle_now": can_settle_now,
        "settle_blocker": _compute_settle_blocker(category, settled, status, len(pending_bg), can_settle_now, settle_protected),
        "recommended_topology": rec_topo, "topology_reason": topo_reason, "sibling_links": links,
    }


def classify_ledger_from_threads(
    primary_list: Sequence[dict[str, Any]],
    *,
    extra_list: Sequence[dict[str, Any]] = (),
    effective_curr: str | None = None,
    priority_ids: Sequence[str] | None = None,
    supervisor_id: str | None = None,
    watcher_ids: Sequence[str] = (),
    dnd_ids: Sequence[str] = (),
    sibling_contracts_path: Path | str | None = None,
    sibling_contracts: Any = None,
    topology_overrides: Any = None,
) -> dict[str, Any]:
    deduped = merge_and_deduplicate_threads(primary_list, extra_list)
    sup_ids = _parse_csv_ids(supervisor_id)
    if effective_curr and effective_curr not in sup_ids:
        sup_ids.append(effective_curr)
    eff_prio = tuple(_parse_csv_ids(priority_ids)) if priority_ids is not None else DEFAULT_PRIORITY_PREFIXES
    eff_watch, eff_dnd, ov_pairs = _parse_csv_ids(watcher_ids), _parse_csv_ids(dnd_ids), _parse_topology_overrides(topology_overrides)
    contracts_src = sibling_contracts if sibling_contracts is not None else sibling_contracts_path
    sib_val = validate_sibling_contracts(contracts_src)
    prelim = [classify_thread(x, supervisor_ids=sup_ids, watcher_ids=eff_watch, dnd_ids=eff_dnd, priority_ids=eff_prio, topology_overrides=ov_pairs) for x in deduped]
    local_parents = {t["threadId"] for t in prelim if t["category"] == "local_spawned"}
    changed = True
    while changed:
        changed = False
        for t in prelim:
            pt = t.get("parentThreadId")
            if isinstance(pt, str) and pt.strip() and t["threadId"] not in local_parents and any(_ids_match_bidirectional(pt, lp) for lp in local_parents):
                local_parents.add(t["threadId"])
                changed = True
    classified = [
        classify_thread(
            x, supervisor_ids=sup_ids, watcher_ids=eff_watch, dnd_ids=eff_dnd, priority_ids=eff_prio,
            local_parent_ids=local_parents, topology_overrides=ov_pairs,
            sibling_links=_build_sibling_links_for_thread(str(x.get("threadId") or ""), sib_val["contracts"]) if contracts_src is not None else None,
        )
        for x in deduped
    ]
    counts_cat = {c: 0 for c in CATEGORIES}
    unsettled_cat = {c: 0 for c in CATEGORIES}
    counts_topo = {t: 0 for t in ALL_TOPOLOGIES}
    for item in classified:
        counts_cat[item["category"]] = counts_cat.get(item["category"], 0) + 1
        if not _is_dormant_thread(item):
            unsettled_cat[item["category"]] = unsettled_cat.get(item["category"], 0) + 1
        counts_topo[item["recommended_topology"]] = counts_topo.get(item["recommended_topology"], 0) + 1
    return {
        "command": "classify", "current_thread_id": effective_curr, "total": len(classified),
        "unsettled_count": sum(1 for x in classified if not _is_dormant_thread(x)),
        "settled_count": sum(1 for x in classified if x["settled"]),
        "settleable_now_count": sum(1 for x in classified if x["can_settle_now"]),
        "counts_by_category": counts_cat, "unsettled_counts_by_category": unsettled_cat,
        "counts_by_topology": counts_topo, "sibling_contract_validation": sib_val, "threads": classified,
    }


def classify_ledger(
    threads_path: Path, *, all_threads_path: Path | None = None, priority_ids: Sequence[str] | None = None,
    supervisor_id: str | None = None, watcher_ids: Sequence[str] = (), dnd_ids: Sequence[str] = (),
    sibling_contracts_path: Path | str | None = None, sibling_contracts: Any = None, topology_overrides: Any = None,
) -> dict[str, Any]:
    primary_list, primary_curr = load_threads_payload(threads_path)
    extra_list, extra_curr = load_threads_payload(all_threads_path) if all_threads_path is not None else ([], None)
    return classify_ledger_from_threads(
        primary_list, extra_list=extra_list, effective_curr=primary_curr or extra_curr,
        priority_ids=priority_ids, supervisor_id=supervisor_id, watcher_ids=watcher_ids, dnd_ids=dnd_ids,
        sibling_contracts_path=sibling_contracts_path, sibling_contracts=sibling_contracts,
        topology_overrides=topology_overrides,
    )


def build_settle_plan(threads_path: Path | None = None, *, ledger: Mapping[str, Any] | None = None, **kwargs: Any) -> dict[str, Any]:
    if ledger is None:
        if threads_path is None:
            raise ValueError("build_settle_plan requires threads_path or ledger.")
        led = classify_ledger(threads_path, **kwargs)
    else:
        led = ledger
    immediate, drain_first, protected = [], [], []
    for item in led["threads"]:
        if item["settled"]:
            continue
        if item["can_settle_now"]:
            immediate.append(item)
        elif item["category"] in PROTECTED_CATEGORIES or item.get("settle_blocker") == "do_not_disturb_protected":
            protected.append(item)
        else:
            drain_first.append(item)
    return {"command": "settle-plan", "settle_immediately": immediate, "blocked_running_must_drain_first": drain_first, "protected_never_auto_settle": protected}


def _sanitize_prose_text(value: Any) -> str:
    text = "" if value is None else str(value)
    return LOCAL_USER_PATH_RE.sub("~", text.replace(EM_DASH_CHAR, "-").replace(EN_DASH_CHAR, "-"))


def _is_inside_git_repo(path: Path) -> bool:
    resolved = path.expanduser().resolve()
    probe = resolved if resolved.is_dir() else resolved.parent
    return any((c / ".git").exists() for c in (probe, *probe.parents))


def resolve_state_path(state_path: str | Path | None = None) -> Path:
    if state_path is not None and str(state_path).strip():
        return Path(str(state_path).strip()).expanduser().resolve()
    env_path = os.environ.get("OVERNIGHT_WATCH_STATE_PATH", "").strip()
    if env_path:
        return Path(env_path).expanduser().resolve()
    return (Path(tempfile.gettempdir()) / "overnight-watch" / "night_state.json").resolve()


def default_night_state(now_ts: float | None = None) -> dict[str, Any]:
    return {
        "schema_version": NIGHT_STATE_SCHEMA_VERSION, "fence_epoch": 0, "prev_paused": False,
        "updated_at": _now_iso(now_ts), "global_breaker": {"state": "CLOSED", "reason": None, "tripped_at": None}, "threads": {},
    }


def load_night_state(state_path: Path) -> dict[str, Any]:
    base = default_night_state()
    if not state_path.exists():
        return base
    try:
        raw = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return base
    if not isinstance(raw, dict):
        return base
    gb = raw.get("global_breaker") if isinstance(raw.get("global_breaker"), dict) else {}
    gb_state = str(gb.get("state") or "CLOSED").upper()
    if gb_state not in {"CLOSED", "OPEN", "HALF_OPEN"}:
        gb_state = "CLOSED"
    norm_threads: dict[str, dict[str, Any]] = {}
    for tid, e in (raw.get("threads") if isinstance(raw.get("threads"), dict) else {}).items():
        if not isinstance(e, dict):
            continue
        bs = str(e.get("breaker_state") or "CLOSED").upper()
        norm_threads[str(tid)] = {
            "status": e.get("status"), "category": e.get("category"), "title": e.get("title"),
            "last_activity_ts": e.get("last_activity_ts"), "last_head_sha": e.get("last_head_sha"),
            "nudge_count": int(e.get("nudge_count") or 0), "consecutive_no_progress": int(e.get("consecutive_no_progress") or 0),
            "breaker_state": bs if bs in {"CLOSED", "OPEN", "HALF_OPEN"} else "CLOSED",
            "last_nudge_ts": e.get("last_nudge_ts"), "claimed_actions": list(e.get("claimed_actions") or []),
            "upstream_timeout_parked": bool(e.get("upstream_timeout_parked", False)),
            "upstream_parked_at": e.get("upstream_parked_at"),
            "upstream_recovery_count": int(e.get("upstream_recovery_count") or 0),
            "last_upstream_recovery_ts": e.get("last_upstream_recovery_ts"),
            "upstream_round_retries": int(e.get("upstream_round_retries") or 0),
            "upstream_round_key": e.get("upstream_round_key"),
            "stage7_round": int(e["stage7_round"]) if isinstance(e.get("stage7_round"), int) and not isinstance(e.get("stage7_round"), bool) else None,
            "stage7_advisory_churn": bool(e.get("stage7_advisory_churn", False)),
            "stage7_offending_subagents": list(e.get("stage7_offending_subagents") or []),
            "blocked_for_morning": bool(e.get("blocked_for_morning", False)),
            "block_reason": e.get("block_reason"),
            "skip_reason": e.get("skip_reason"),
            "last_seen_at": e.get("last_seen_at"),
        }
    return {
        "schema_version": int(raw.get("schema_version") or NIGHT_STATE_SCHEMA_VERSION),
        "fence_epoch": int(raw.get("fence_epoch") or 0), "prev_paused": bool(raw.get("prev_paused", False)),
        "updated_at": str(raw.get("updated_at") or base["updated_at"]),
        "global_breaker": {"state": gb_state, "reason": gb.get("reason"), "tripped_at": gb.get("tripped_at")},
        "threads": norm_threads,
    }


def _atomic_write_json(target_path: Path, payload: Any, *, forbid_git_repo: bool = False) -> Path:
    target = target_path.expanduser().resolve()
    if forbid_git_repo and _is_inside_git_repo(target):
        raise ValueError(f"Refusing to write {target.name} inside a git repository working tree: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, indent=2, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(str(tmp_path), str(target))
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return target


def save_night_state(state_path: Path, state: dict[str, Any]) -> None:
    _atomic_write_json(state_path, state, forbid_git_repo=True)


DEFAULT_PROXY_PROBE_MAX_BYTES = 4 * 1024 * 1024


def _default_proxy_probe(
    url: str,
    timeout: float = 2.0,
    max_bytes: int = DEFAULT_PROXY_PROBE_MAX_BYTES,
) -> tuple[bool, str | None]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            code = int(getattr(resp, "status", 200))
            raw = resp.read(max_bytes + 1)
            if code != 200:
                return False, f"proxy_http_{code}"
            if len(raw) > max_bytes:
                return False, "proxy_health_truncated"
            body = raw.decode("utf-8", errors="replace").strip()
            if body.startswith("{"):
                try:
                    data = json.loads(body)
                except json.JSONDecodeError:
                    return False, "proxy_health_invalid_json"
                if isinstance(data, dict):
                    if data.get("sso_reauth_needed") is True or data.get("signed_out") is True:
                        return False, "proxy_sso_reauth_needed"
                    if data.get("ok") is False or data.get("healthy") is False:
                        return False, "proxy_reported_unhealthy"
                    st = str(data.get("status") or data.get("state") or "").strip().lower()
                    if st in UNHEALTHY_PROXY_STATES:
                        return False, f"proxy_status_{st}"
            return True, None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return False, f"proxy_probe_failed:{type(exc).__name__}"


def check_global_provider_breaker(
    telemetry_metrics: Mapping[str, Any] | None = None,
    *, proxy_health_url: str = DEFAULT_PROXY_HEALTH_URL, skip_proxy_probe: bool = False,
    probe_fn: Callable[[str], tuple[bool, str | None]] | None = None,
    prev_breaker: Mapping[str, Any] | None = None, now_ts: float | None = None,
) -> dict[str, Any]:
    tel = telemetry_metrics or {}
    reasons: list[str] = []
    if tel.get("sso_reauth_needed") is True:
        reasons.append("telemetry_sso_reauth_needed")
    p_st = str(tel.get("proxy_status") or "").strip().lower()
    if p_st in UNHEALTHY_PROXY_STATES:
        reasons.append(f"telemetry_proxy_status:{p_st}")
    probe_ok: bool | None = None
    if not skip_proxy_probe:
        ok, p_reason = probe_fn(proxy_health_url) if probe_fn is not None else _default_proxy_probe(proxy_health_url)
        probe_ok = bool(ok)
        if not probe_ok:
            reasons.append(p_reason or "proxy_probe_unhealthy")
    prev_state = str((prev_breaker or {}).get("state") or "CLOSED").upper()
    now_iso = _now_iso(now_ts)
    if reasons:
        r_str = "; ".join(dict.fromkeys(reasons))
        tripped_at = str((prev_breaker or {}).get("tripped_at") or now_iso) if prev_state == "OPEN" else now_iso
        return {
            "state": "OPEN", "tripped": True, "reason": r_str, "tripped_at": tripped_at, "probe_ok": probe_ok,
            "alert": {
                "severity": "P0", "code": "GLOBAL_PROVIDER_BREAKER_OPEN", "reason": r_str, "proxy_health_url": proxy_health_url,
                "remediation": "Do not restart-loop gemproxy; inspect control_plane/boss_ctl.py status --json and alert the operator to re-authenticate if signed out.",
            },
        }
    return {"state": "HALF_OPEN" if prev_state == "OPEN" else "CLOSED", "tripped": False, "reason": None, "tripped_at": None, "probe_ok": probe_ok, "alert": None}


def _build_reminder_message(*, recommended_topology: str, publicity_gate: str, sibling_links: Sequence[dict[str, Any]], no_ram_cap: bool, stall_reason: str = "stalled_turn_recovery") -> str:
    topo = recommended_topology if recommended_topology in SWARM_TOPOLOGIES else "dag_swarm"
    fanout = "uncapped (--no-ram-cap, keep >=12 GB free disk)" if no_ram_cap else "gated headroom"
    if stall_reason.startswith("upstream_timeout_half_open"):
        l1 = f"Upstream timeout recovery ({stall_reason}): gemproxy is healthy again; resume execution under topology {topo} ({fanout}) from your last checkpoint."
    else:
        l1 = f"Stall recovery ({stall_reason}): resume active execution under topology {topo} ({fanout}) and advance verifiable deliverables."
    pub_note = "keep all commits and drafts strictly local" if publicity_gate == "local_only_hold" else "preserve existing permissions, no unapproved external publishing"
    l2 = f"Model policy ({MODEL_POLICY}): use emulated_antigravity non-Flash workers only (neon default, carbon for complex/L5, hydrogen for simple); publicity gate ({publicity_gate}): {pub_note}."
    if sibling_links:
        link = sibling_links[0]
        exp_dir, peer = _sanitize_prose_text(link.get("shared_export_dir") or ""), _sanitize_prose_text(link.get("peer_thread_id") or "")
        if str(link.get("role") or "") == "consumer" or link.get("access_mode") == "read_only_import":
            ws = ", ".join(_sanitize_prose_text(p) for p in link.get("consumer_write_set", [])) or "consumer_write_set"
            l3 = f"Sibling contract (consumer, read_only_import): read '{exp_dir}' from {peer} read-only and restrict writes to [{ws}]."
        else:
            ws = ", ".join(_sanitize_prose_text(p) for p in link.get("producer_write_set", [])) or "producer_write_set"
            l3 = f"Sibling contract (producer, read_write_export): export handoffs to '{exp_dir}' for {peer} and restrict writes to [{ws}]."
    else:
        l3 = f"Write discipline: enforce {WRITE_SET_INVARIANT}; keep changes minimal with zero bloat (ponytail) and do not spawn redundant subagents."
    l4 = "Closeout verification: pass 100% of deterministic tests and checks before 1 blind L5 skeptic pass, then clear active_operations and pass stop-gate."
    return _sanitize_prose_text("\n".join((l1, l2, l3, l4)))


def _infer_cron_interval_minutes(cron_expression: str) -> int:
    m = re.match(r"^\*/(\d+)\s+", str(cron_expression or "").strip())
    return int(m.group(1)) if m and int(m.group(1)) > 0 else 15


def _extract_activity_ts(item: Mapping[str, Any]) -> float:
    for k in ("lastEventAt", "lastActivityAt", "updatedAt", "createdAt"):
        ts = _parse_iso_timestamp(item.get(k))
        if ts >= 0:
            return ts
    return -1.0


def _extract_head_sha(item: Mapping[str, Any]) -> str | None:
    for k in ("head_sha", "headSha", "gitHeadSha"):
        v = item.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return None


def _is_human_wait_thread(item: Mapping[str, Any], status: str, interaction_mode: str) -> bool:
    return bool(status == "waiting" or interaction_mode == "plan" or bool(item.get("hasActionableProposedPlan")) or _int_field(item, "pending_human", "pendingApprovalCount", "pendingUserInputCount") > 0)


def _extract_thread_text(item: Mapping[str, Any]) -> str:
    parts: list[str] = []
    for k in ("lastError", "error", "errorMessage", "lastTurnError", "lastMessage", "lastAssistantMessage", "latestMessage", "snippet", "summary", "statusReason", "haltReason", "parkReason", "failureReason"):
        v = item.get(k)
        if isinstance(v, str) and v.strip():
            parts.append(v.strip())
        elif isinstance(v, Mapping):
            for sk in ("message", "text", "content", "reason", "error"):
                sv = v.get(sk)
                if isinstance(sv, str) and sv.strip():
                    parts.append(sv.strip())
    msgs = item.get("messages")
    if isinstance(msgs, list) and msgs:
        last = msgs[-1]
        if isinstance(last, str) and last.strip():
            parts.append(last.strip())
        elif isinstance(last, Mapping):
            for sk in ("text", "content", "message"):
                sv = last.get(sk)
                if isinstance(sv, str) and sv.strip():
                    parts.append(sv.strip())
    return "\n".join(parts)


def _has_upstream_timeout_signal(item: Mapping[str, Any], text: str) -> bool:
    return bool(item.get("upstreamTimeoutParked") or item.get("upstream_timeout_parked") or (text and UPSTREAM_TIMEOUT_RE.search(text)))


def _has_human_decision_wait(text: str) -> bool:
    return bool(text and HUMAN_DECISION_RE.search(text))


def _parse_stage7_round(text: str) -> int | None:
    if not text:
        return None
    nums = [int(a or b) for a, b in STAGE7_ROUND_RE.findall(text) if (a or b).isdigit()]
    return max(nums) if nums else None


def _detect_stage7_churn(
    item: Mapping[str, Any],
    child_threads: Sequence[Mapping[str, Any]] = (),
    *,
    max_quality_round: int = STAGE7_MAX_CODE_QUALITY_ROUND,
) -> tuple[int | None, list[dict[str, Any]]]:
    seen: set[str] = set()
    candidates: list[dict[str, Any]] = []
    for task in item.get("pendingBackgroundTasks") or []:
        if not isinstance(task, Mapping):
            continue
        cid = str(task.get("childThreadId") or task.get("taskId") or "").strip()
        desc = str(task.get("description") or task.get("title") or "").strip()
        key = cid or desc
        if not key or key in seen:
            continue
        seen.add(key)
        candidates.append({"threadId": cid, "title": desc, "status": str(task.get("status") or "running").lower(), "active": True})
    for sub in item.get("subagents") or []:
        if not isinstance(sub, Mapping):
            continue
        cid = str(sub.get("childThreadId") or sub.get("subagentId") or "").strip()
        title = str(sub.get("title") or "").strip()
        st = str(sub.get("status") or "unknown").lower()
        key = cid or title
        if not key or key in seen:
            continue
        seen.add(key)
        candidates.append({"threadId": cid, "title": title, "status": st, "active": st in {"running", "queued"}})
    for ch in child_threads:
        cid = str(ch.get("threadId") or "").strip()
        title = str(ch.get("title") or "").strip()
        st = str(ch.get("status") or "unknown").lower()
        settled = bool(ch.get("settled", False))
        key = cid or title
        if not key or key in seen:
            continue
        seen.add(key)
        candidates.append({"threadId": cid, "title": title, "status": st, "active": (not settled and st not in {"cancelled", "canceled"})})

    highest_round: int | None = None
    offending: list[dict[str, Any]] = []
    for cand in candidates:
        blob = f"{cand['threadId']} {cand['title']}".strip()
        is_s7 = bool(STAGE7_CONTEXT_RE.search(blob))
        is_qual = bool(STAGE7_CODE_QUALITY_RE.search(blob))
        if not (is_s7 or is_qual):
            continue
        r_num = _parse_stage7_round(blob)
        if r_num is not None:
            highest_round = r_num if highest_round is None else max(highest_round, r_num)
        if is_qual and cand["active"] and r_num is not None and r_num > int(max_quality_round):
            offending.append({
                "threadId": cand["threadId"],
                "title": _sanitize_prose_text(cand["title"]),
                "status": cand["status"],
                "round": r_num,
            })
    return highest_round, offending


def _build_stage7_churn_message(stage7_round: int, offending: Sequence[Mapping[str, Any]]) -> str:
    names = ", ".join(str(x.get("title") or x.get("threadId") or "thermo-qual") for x in offending[:3])
    return _sanitize_prose_text(
        f"Stage-7 churn guard (Round {stage7_round}): drop advisory-only thermo-nuclear-code-quality-review ({names}) "
        "on Round 2+ per WORKFLOW.md Stage 7. Re-run only Zerg L5 Skeptic + thermo-nuclear-review against clean final HEAD "
        "until zero P0/P1 blockers remain, then report non-critical warnings and move to Stage 8."
    )


def build_reminder_targets(
    threads_path: Path | None = None, *, all_threads_path: Path | None = None, priority_ids: Sequence[str] | None = None,
    supervisor_id: str | None = None, watcher_ids: Sequence[str] = (), dnd_ids: Sequence[str] = (),
    sibling_contracts_path: str | Path | None = None, sibling_contracts: Any = None, topology_overrides: Any = None,
    verified_complete_ids: Sequence[str] | str | None = None, cron: str = "*/15 * * * *", no_ram_cap: bool = False,
    stall_minutes: float = 30.0, no_progress_ticks: int = 3, max_nudges: int = 3, force_all_running: bool = False,
    upstream_recovery_cooldown_minutes: float = 30.0, max_upstream_recoveries: int = 2,
    max_upstream_round_retries: int = DEFAULT_MAX_UPSTREAM_ROUND_RETRIES,
    stage7_max_code_quality_round: int = STAGE7_MAX_CODE_QUALITY_ROUND,
    night_state: dict[str, Any] | None = None, state_path: Path | None = None, now_ts: float | None = None,
    global_breaker: Mapping[str, Any] | None = None, prev_global_open: bool = False, ledger: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    if ledger is None:
        if threads_path is None:
            raise ValueError("build_reminder_targets requires threads_path or ledger.")
        led = classify_ledger(
            threads_path, all_threads_path=all_threads_path, priority_ids=priority_ids, supervisor_id=supervisor_id,
            watcher_ids=watcher_ids, dnd_ids=dnd_ids, sibling_contracts_path=sibling_contracts_path,
            sibling_contracts=sibling_contracts, topology_overrides=topology_overrides,
        )
    else:
        led = ledger
    eff_now = float(now_ts) if now_ts is not None else datetime.now(timezone.utc).timestamp()
    eff_now_iso = _now_iso(eff_now)
    eff_verified = _parse_csv_ids(verified_complete_ids)
    state = night_state if night_state is not None else (load_night_state(state_path) if state_path else default_night_state(eff_now))
    t_state = state.setdefault("threads", {})
    global_open = str((global_breaker or state.get("global_breaker") or {}).get("state") or "CLOSED").upper() == "OPEN"
    cooldown_sec = max(0.0, float(upstream_recovery_cooldown_minutes) * 60.0)
    max_up_rec = max(0, int(max_upstream_recoveries))
    max_up_round = max(1, int(max_upstream_round_retries))
    targets, skipped, blocked_for_morning, upstream_recoveries, stage7_churn_alerts = [], [], [], [], []

    children_by_parent: dict[str, list[dict[str, Any]]] = {}
    for entry in led["threads"]:
        pt = entry.get("parentThreadId")
        if isinstance(pt, str) and pt.strip():
            children_by_parent.setdefault(pt.strip(), []).append(entry)

    def _save_entry(
        tid_k: str, *, status: str, category: str, title: str, saved_ts: Any, saved_sha: Any,
        nudge_cnt: int, consec: int, bstate: str, last_nudge_ts: Any, claimed: list[str],
        up_parked: bool, up_parked_at: Any, up_rec_cnt: int, last_up_rec_ts: Any,
        up_round_retries: int = 0, up_round_key: str | None = None,
        s7_round: int | None = None, s7_churn: bool = False, s7_offending: Sequence[str] = (),
        blocked_morning: bool = False, block_reason: str | None = None, skip_reason: str | None = None,
    ) -> None:
        t_state[tid_k] = {
            "status": status, "category": category, "title": _sanitize_prose_text(title)[:120],
            "last_activity_ts": saved_ts, "last_head_sha": saved_sha, "nudge_count": nudge_cnt,
            "consecutive_no_progress": consec, "breaker_state": bstate, "last_nudge_ts": last_nudge_ts,
            "claimed_actions": claimed[-10:], "upstream_timeout_parked": up_parked,
            "upstream_parked_at": up_parked_at, "upstream_recovery_count": up_rec_cnt,
            "last_upstream_recovery_ts": last_up_rec_ts,
            "upstream_round_retries": up_round_retries, "upstream_round_key": up_round_key,
            "stage7_round": s7_round, "stage7_advisory_churn": s7_churn,
            "stage7_offending_subagents": list(s7_offending)[:10],
            "blocked_for_morning": blocked_morning, "block_reason": block_reason,
            "skip_reason": skip_reason, "last_seen_at": eff_now_iso,
        }

    settled_or_archived_ids: set[str] = set()
    for item in led["threads"]:
        tid, title, cat, status = item["threadId"], item["title"], item["category"], item["status"]
        imode = str(item.get("interactionMode") or "").strip().lower()
        pbg, slinks = item.get("pendingBackgroundTasks") or [], list(item.get("sibling_links") or [])
        t_text = _extract_thread_text(item)
        is_dormant = bool(item["settled"]) or bool(item.get("archived"))
        if is_dormant:
            settled_or_archived_ids.add(tid)
        is_sub = cat in {"settleable_subagent", "running_subagent"}
        s7_round, s7_offending = (None, []) if (is_dormant or is_sub) else _detect_stage7_churn(
            item, children_by_parent.get(tid, ()), max_quality_round=stage7_max_code_quality_round,
        )
        s7_offending_ids = [str(o.get("threadId") or o.get("title") or "") for o in s7_offending]
        s7_churn = bool(s7_offending)

        act_ts, head_sha = _extract_activity_ts(item), _extract_head_sha(item)
        prev = t_state.get(tid) if isinstance(t_state.get(tid), dict) else None
        has_up_sig = _has_upstream_timeout_signal(item, t_text)
        prev_up_parked = bool(prev and prev.get("upstream_timeout_parked"))
        prev_up_parked_at = prev.get("upstream_parked_at") if prev else None
        up_rec_cnt = int(prev.get("upstream_recovery_count") or 0) if prev else 0
        last_up_rec_ts = prev.get("last_upstream_recovery_ts") if prev else None
        round_key = f"stage7_r{s7_round}" if s7_round is not None else "default"
        prev_round_key = prev.get("upstream_round_key") if prev else None
        up_round_retries = int(prev.get("upstream_round_retries") or 0) if (prev and prev_round_key == round_key) else 0
        saved_ts = act_ts if act_ts >= 0 else (prev.get("last_activity_ts") if prev else None)
        saved_sha = head_sha or (prev.get("last_head_sha") if prev else None)
        prev_bstate = str(prev.get("breaker_state") or "CLOSED").upper() if prev else "CLOSED"
        prev_claimed = list(prev.get("claimed_actions") or []) if prev else []
        prev_nudge_cnt = int(prev.get("nudge_count") or 0) if prev else 0
        prev_consec = int(prev.get("consecutive_no_progress") or 0) if prev else 0
        prev_last_nudge = prev.get("last_nudge_ts") if prev else None
        prev_blocked = bool(prev.get("blocked_for_morning", False)) if prev else False
        prev_block_reason = prev.get("block_reason") if prev else None

        def _persist_passive(skip_r: str) -> None:
            if is_dormant or is_sub:
                return
            _save_entry(
                tid, status=status, category=cat, title=title, saved_ts=saved_ts, saved_sha=saved_sha,
                nudge_cnt=prev_nudge_cnt, consec=prev_consec, bstate=prev_bstate, last_nudge_ts=prev_last_nudge,
                claimed=prev_claimed, up_parked=prev_up_parked, up_parked_at=prev_up_parked_at,
                up_rec_cnt=up_rec_cnt, last_up_rec_ts=last_up_rec_ts,
                up_round_retries=up_round_retries, up_round_key=round_key,
                s7_round=s7_round, s7_churn=s7_churn, s7_offending=s7_offending_ids,
                blocked_morning=prev_blocked, block_reason=prev_block_reason, skip_reason=skip_r,
            )

        hard_skip: str | None = None
        if bool(item["settled"]):
            hard_skip = "already_settled"
        elif bool(item.get("snoozed")) or bool(item.get("archived")):
            hard_skip = "snoozed_or_archived"
        elif bool(item.get("pinned")) or cat == "do_not_disturb" or imode in INTERACTIVE_MODES:
            hard_skip = "do_not_disturb_interactive"
        elif cat in {"supervisor_self", "consolidated_watcher", "redundant_watcher"}:
            hard_skip = "supervisor_or_watcher_control_plane"
        elif is_sub:
            hard_skip = "subagent_read_only_thread"
        elif _id_matches(tid, eff_verified) or bool(item.get("stopGateVerified")):
            hard_skip = "stop_gate_verified_complete"
        if hard_skip is not None:
            _persist_passive(hard_skip)
            skipped.append({"threadId": tid, "title": title, "category": cat, "status": status, "skip_reason": hard_skip})
            continue

        if s7_churn and not global_open:
            churn_round = max(int(o["round"]) for o in s7_offending)
            churn_action = {
                "action": "stage7_churn_steer", "threadId": tid, "title": title, "category": cat,
                "status": status, "publicity_gate": item["publicity_gate"], "send_mode": "auto",
                "recommended_topology": item["recommended_topology"], "model_policy": MODEL_POLICY,
                "write_set_invariant": WRITE_SET_INVARIANT, "stall_reason": f"stage7_advisory_quality_churn_r{churn_round}",
                "stage7_round": churn_round, "stage7_max_code_quality_round": int(stage7_max_code_quality_round),
                "offending_subagents": s7_offending, "sibling_links": slinks,
                "reminder_message": _build_stage7_churn_message(churn_round, s7_offending),
            }
            targets.append(churn_action)
            stage7_churn_alerts.append(churn_action)
            prev_claimed.append(f"stage7_churn_steer:{int(eff_now)}:r{churn_round}")
            _save_entry(
                tid, status=status, category=cat, title=title, saved_ts=saved_ts, saved_sha=saved_sha,
                nudge_cnt=prev_nudge_cnt, consec=prev_consec, bstate=prev_bstate, last_nudge_ts=eff_now,
                claimed=prev_claimed, up_parked=prev_up_parked, up_parked_at=prev_up_parked_at,
                up_rec_cnt=up_rec_cnt, last_up_rec_ts=last_up_rec_ts,
                up_round_retries=up_round_retries, up_round_key=round_key,
                s7_round=churn_round, s7_churn=True, s7_offending=s7_offending_ids,
                blocked_morning=prev_blocked, block_reason=prev_block_reason, skip_reason=None,
            )
            continue

        soft_skip: str | None = None
        if bool(item.get("blockedOnThreadWait")) or _is_human_wait_thread(item, status, imode):
            soft_skip = "waiting_on_delegated_children"
        elif _has_human_decision_wait(t_text):
            soft_skip = "human_decision_wait"
        elif len(pbg) > 0:
            soft_skip = "reactive_pending_background_tasks"
        elif any(not bool(link.get("write_sets_disjoint", True)) for link in slinks):
            soft_skip = "sibling_write_set_overlap"
        if soft_skip is not None:
            _persist_passive(soft_skip)
            skipped.append({"threadId": tid, "title": title, "category": cat, "status": status, "skip_reason": soft_skip})
            continue

        if status != "running" and not (has_up_sig or prev_up_parked):
            _persist_passive("not_running_turn")
            skipped.append({"threadId": tid, "title": title, "category": cat, "status": status, "skip_reason": "not_running_turn"})
            continue
        if global_open:
            if has_up_sig or prev_up_parked or (status != "running"):
                parked_at = prev_up_parked_at if isinstance(prev_up_parked_at, (int, float)) else (act_ts if act_ts >= 0 else eff_now)
                _save_entry(
                    tid, status=status, category=cat, title=title, saved_ts=saved_ts, saved_sha=saved_sha,
                    nudge_cnt=prev_nudge_cnt, consec=prev_consec, bstate=prev_bstate, last_nudge_ts=prev_last_nudge,
                    claimed=prev_claimed, up_parked=True, up_parked_at=parked_at,
                    up_rec_cnt=up_rec_cnt, last_up_rec_ts=last_up_rec_ts,
                    up_round_retries=up_round_retries, up_round_key=round_key,
                    s7_round=s7_round, s7_churn=s7_churn, s7_offending=s7_offending_ids,
                    blocked_morning=prev_blocked, block_reason=prev_block_reason, skip_reason="global_provider_breaker_open",
                )
            else:
                _persist_passive("global_provider_breaker_open")
            skipped.append({"threadId": tid, "title": title, "category": cat, "status": status, "skip_reason": "global_provider_breaker_open"})
            continue

        def _try_upstream_half_open(*, base_nudge: int, base_consec: int, base_last_nudge: Any, base_claimed: list[str]) -> bool:
            nonlocal up_rec_cnt, last_up_rec_ts, up_round_retries
            parked_at = prev_up_parked_at if isinstance(prev_up_parked_at, (int, float)) else (act_ts if act_ts >= 0 else eff_now)
            if up_round_retries >= max_up_round:
                _save_entry(
                    tid, status=status, category=cat, title=title, saved_ts=saved_ts, saved_sha=saved_sha,
                    nudge_cnt=base_nudge, consec=base_consec, bstate="OPEN", last_nudge_ts=base_last_nudge,
                    claimed=base_claimed, up_parked=True, up_parked_at=parked_at,
                    up_rec_cnt=up_rec_cnt, last_up_rec_ts=last_up_rec_ts,
                    up_round_retries=up_round_retries, up_round_key=round_key,
                    s7_round=s7_round, s7_churn=s7_churn, s7_offending=s7_offending_ids,
                    blocked_morning=True, block_reason="upstream_round_retry_cap_reached",
                    skip_reason="upstream_round_retry_cap_reached",
                )
                blocked_for_morning.append({
                    "threadId": tid, "title": title, "category": cat, "status": status,
                    "status_tag": "BLOCKED_FOR_MORNING", "breaker_state": "OPEN",
                    "block_reason": "upstream_round_retry_cap_reached", "nudge_count": base_nudge,
                    "consecutive_no_progress": base_consec, "upstream_recovery_count": up_rec_cnt,
                    "upstream_round_retries": up_round_retries, "max_upstream_round_retries": max_up_round,
                    "upstream_round_key": round_key,
                })
                skipped.append({"threadId": tid, "title": title, "category": cat, "status": status, "skip_reason": "upstream_round_retry_cap_reached"})
                return True
            if up_rec_cnt >= max_up_rec:
                _save_entry(
                    tid, status=status, category=cat, title=title, saved_ts=saved_ts, saved_sha=saved_sha,
                    nudge_cnt=base_nudge, consec=base_consec, bstate="OPEN", last_nudge_ts=base_last_nudge,
                    claimed=base_claimed, up_parked=True, up_parked_at=parked_at,
                    up_rec_cnt=up_rec_cnt, last_up_rec_ts=last_up_rec_ts,
                    up_round_retries=up_round_retries, up_round_key=round_key,
                    s7_round=s7_round, s7_churn=s7_churn, s7_offending=s7_offending_ids,
                    blocked_morning=True, block_reason="upstream_recovery_cap_reached",
                    skip_reason="upstream_recovery_cap_reached",
                )
                blocked_for_morning.append({"threadId": tid, "title": title, "category": cat, "status": status, "status_tag": "BLOCKED_FOR_MORNING", "breaker_state": "OPEN", "block_reason": "upstream_recovery_cap_reached", "nudge_count": base_nudge, "consecutive_no_progress": base_consec, "upstream_recovery_count": up_rec_cnt, "upstream_round_retries": up_round_retries})
                skipped.append({"threadId": tid, "title": title, "category": cat, "status": status, "skip_reason": "upstream_recovery_cap_reached"})
                return True
            ref_ts = float(last_up_rec_ts) if isinstance(last_up_rec_ts, (int, float)) else float(parked_at)
            if act_ts >= 0 and act_ts > ref_ts and isinstance(last_up_rec_ts, (int, float)):
                ref_ts = act_ts
            elapsed = max(0.0, eff_now - ref_ts)
            if elapsed < cooldown_sec:
                _save_entry(
                    tid, status=status, category=cat, title=title, saved_ts=saved_ts, saved_sha=saved_sha,
                    nudge_cnt=base_nudge, consec=base_consec, bstate="OPEN", last_nudge_ts=base_last_nudge,
                    claimed=base_claimed, up_parked=True, up_parked_at=parked_at,
                    up_rec_cnt=up_rec_cnt, last_up_rec_ts=last_up_rec_ts,
                    up_round_retries=up_round_retries, up_round_key=round_key,
                    s7_round=s7_round, s7_churn=s7_churn, s7_offending=s7_offending_ids,
                    blocked_morning=False, block_reason=None, skip_reason="upstream_recovery_cooldown_pending",
                )
                skipped.append({"threadId": tid, "title": title, "category": cat, "status": status, "skip_reason": "upstream_recovery_cooldown_pending"})
                return True
            up_rec_cnt += 1
            up_round_retries += 1
            last_up_rec_ts = eff_now
            stall_r = f"upstream_timeout_half_open_retry_{up_rec_cnt}_of_{max_up_rec}"
            base_claimed.append(f"upstream_recovery:{int(eff_now)}:{up_rec_cnt}/{max_up_rec}:round_{up_round_retries}/{max_up_round}")
            _save_entry(
                tid, status=status, category=cat, title=title, saved_ts=saved_ts, saved_sha=saved_sha,
                nudge_cnt=0, consec=0, bstate="HALF_OPEN", last_nudge_ts=eff_now,
                claimed=base_claimed, up_parked=True, up_parked_at=parked_at,
                up_rec_cnt=up_rec_cnt, last_up_rec_ts=eff_now,
                up_round_retries=up_round_retries, up_round_key=round_key,
                s7_round=s7_round, s7_churn=s7_churn, s7_offending=s7_offending_ids,
                blocked_morning=False, block_reason=None, skip_reason=None,
            )
            rec_topo, pub_gate = item["recommended_topology"], item["publicity_gate"]
            action_obj = {
                "action": "upstream_half_open_recovery", "threadId": tid, "title": title, "category": cat,
                "status": status, "publicity_gate": pub_gate, "send_mode": "auto", "recommended_topology": rec_topo,
                "model_policy": MODEL_POLICY, "write_set_invariant": WRITE_SET_INVARIANT, "stall_reason": stall_r,
                "idle_seconds": round(elapsed, 1), "nudge_count": 0, "consecutive_no_progress": 0,
                "breaker_state": "HALF_OPEN", "upstream_recovery_count": up_rec_cnt,
                "max_upstream_recoveries": max_up_rec, "upstream_round_retries": up_round_retries,
                "max_upstream_round_retries": max_up_round, "upstream_round_key": round_key, "sibling_links": slinks,
                "reminder_message": _build_reminder_message(recommended_topology=rec_topo, publicity_gate=pub_gate, sibling_links=slinks, no_ram_cap=bool(no_ram_cap), stall_reason=stall_r),
            }
            targets.append(action_obj)
            upstream_recoveries.append(action_obj)
            return True

        if status != "running":
            _try_upstream_half_open(base_nudge=prev_nudge_cnt, base_consec=prev_consec, base_last_nudge=prev_last_nudge, base_claimed=prev_claimed)
            continue

        if prev:
            progressed = (act_ts >= 0 and isinstance(prev.get("last_activity_ts"), (int, float)) and act_ts > float(prev["last_activity_ts"])) or (
                head_sha is not None and isinstance(prev.get("last_head_sha"), str) and bool(prev["last_head_sha"]) and head_sha != prev["last_head_sha"]
            )
            bstate = prev_bstate
            if progressed:
                consec, nudge_cnt, bstate = 0, 0, ("HALF_OPEN" if bstate == "OPEN" else "CLOSED")
                if not has_up_sig:
                    prev_up_parked, prev_up_parked_at, up_round_retries = False, None, 0
            else:
                consec, nudge_cnt = prev_consec + 1, prev_nudge_cnt
            last_nudge_ts, claimed = prev_last_nudge, prev_claimed
        else:
            consec, nudge_cnt, bstate, last_nudge_ts, claimed = 0, 0, "CLOSED", None, []

        idle_sec = max(0.0, eff_now - act_ts) if act_ts >= 0 else None
        is_stalled = idle_sec is not None and idle_sec >= float(stall_minutes) * 60.0
        is_thrashing = consec >= int(no_progress_ticks)

        if bstate == "OPEN" or nudge_cnt >= int(max_nudges):
            if has_up_sig or prev_up_parked or (bstate == "OPEN" and prev_global_open):
                _try_upstream_half_open(base_nudge=nudge_cnt, base_consec=consec, base_last_nudge=last_nudge_ts, base_claimed=claimed)
                continue
            _save_entry(
                tid, status=status, category=cat, title=title, saved_ts=saved_ts, saved_sha=saved_sha,
                nudge_cnt=nudge_cnt, consec=consec, bstate="OPEN", last_nudge_ts=last_nudge_ts,
                claimed=claimed, up_parked=False, up_parked_at=None, up_rec_cnt=up_rec_cnt, last_up_rec_ts=last_up_rec_ts,
                up_round_retries=up_round_retries, up_round_key=round_key,
                s7_round=s7_round, s7_churn=s7_churn, s7_offending=s7_offending_ids,
                blocked_morning=True, block_reason="max_nudges_without_progress",
                skip_reason="circuit_breaker_open_blocked_for_morning",
            )
            blocked_for_morning.append({"threadId": tid, "title": title, "category": cat, "status": status, "status_tag": "BLOCKED_FOR_MORNING", "breaker_state": "OPEN", "block_reason": "max_nudges_without_progress", "nudge_count": nudge_cnt, "consecutive_no_progress": consec})
            skipped.append({"threadId": tid, "title": title, "category": cat, "status": status, "skip_reason": "circuit_breaker_open_blocked_for_morning"})
            continue
        if not force_all_running and not (is_stalled or is_thrashing):
            _save_entry(
                tid, status=status, category=cat, title=title, saved_ts=saved_ts, saved_sha=saved_sha,
                nudge_cnt=nudge_cnt, consec=consec, bstate=bstate, last_nudge_ts=last_nudge_ts,
                claimed=claimed, up_parked=prev_up_parked, up_parked_at=prev_up_parked_at,
                up_rec_cnt=up_rec_cnt, last_up_rec_ts=last_up_rec_ts,
                up_round_retries=up_round_retries, up_round_key=round_key,
                s7_round=s7_round, s7_churn=s7_churn, s7_offending=s7_offending_ids,
                blocked_morning=False, block_reason=None, skip_reason="active_not_stalled",
            )
            skipped.append({"threadId": tid, "title": title, "category": cat, "status": status, "skip_reason": "active_not_stalled"})
            continue

        stall_reason = f"idle_{int((idle_sec or 0) // 60)}m_and_{consec}_no_progress_ticks" if (is_stalled and is_thrashing) else (f"idle_{int((idle_sec or 0) // 60)}m" if is_stalled else (f"no_progress_{consec}_ticks" if is_thrashing else "forced_running_check"))
        nudge_cnt += 1
        claimed.append(f"nudge:{int(eff_now)}:{stall_reason}")
        _save_entry(
            tid, status=status, category=cat, title=title, saved_ts=saved_ts, saved_sha=saved_sha,
            nudge_cnt=nudge_cnt, consec=consec, bstate=bstate, last_nudge_ts=eff_now,
            claimed=claimed, up_parked=bool(prev_up_parked or has_up_sig),
            up_parked_at=(prev_up_parked_at or (eff_now if has_up_sig else None)),
            up_rec_cnt=up_rec_cnt, last_up_rec_ts=last_up_rec_ts,
            up_round_retries=up_round_retries, up_round_key=round_key,
            s7_round=s7_round, s7_churn=s7_churn, s7_offending=s7_offending_ids,
            blocked_morning=False, block_reason=None, skip_reason=None,
        )
        rec_topo, pub_gate = item["recommended_topology"], item["publicity_gate"]
        targets.append({
            "action": "stall_nudge", "threadId": tid, "title": title, "category": cat, "status": status,
            "publicity_gate": pub_gate, "send_mode": "auto", "recommended_topology": rec_topo,
            "model_policy": MODEL_POLICY, "write_set_invariant": WRITE_SET_INVARIANT, "stall_reason": stall_reason,
            "idle_seconds": round(idle_sec, 1) if idle_sec is not None else None, "nudge_count": nudge_cnt,
            "consecutive_no_progress": consec, "breaker_state": bstate, "sibling_links": slinks,
            "reminder_message": _build_reminder_message(recommended_topology=rec_topo, publicity_gate=pub_gate, sibling_links=slinks, no_ram_cap=bool(no_ram_cap), stall_reason=stall_reason),
        })

    for stale_tid in list(t_state.keys()):
        if stale_tid in settled_or_archived_ids and not bool((t_state.get(stale_tid) or {}).get("blocked_for_morning")):
            t_state.pop(stale_tid, None)

    return {
        "command": "reminder-targets", "cron_expression": cron, "interval_minutes": _infer_cron_interval_minutes(cron),
        "ram_cap_mode": "uncapped" if no_ram_cap else "gated", "stall_minutes": float(stall_minutes),
        "no_progress_ticks": int(no_progress_ticks), "max_nudges": int(max_nudges),
        "upstream_recovery_cooldown_minutes": float(upstream_recovery_cooldown_minutes),
        "max_upstream_recoveries": max_up_rec, "max_upstream_round_retries": max_up_round,
        "stage7_max_code_quality_round": int(stage7_max_code_quality_round),
        "upstream_recovery_count": len(upstream_recoveries), "upstream_recoveries": upstream_recoveries,
        "stage7_churn_count": len(stage7_churn_alerts), "stage7_churn_alerts": stage7_churn_alerts,
        "target_count": len(targets), "skipped_count": len(skipped), "blocked_for_morning_count": len(blocked_for_morning),
        "blocked_for_morning": blocked_for_morning, "sibling_contract_validation": led["sibling_contract_validation"],
        "targets": targets, "skipped": skipped,
    }


def extract_telemetry_metrics(payload: Mapping[str, Any] | None) -> dict[str, Any]:
    empty = {
        "avail_ram_gb": None, "avail_commit_gb": None, "free_disk_gb": None, "cpu_pct": None,
        "ram_cap_mode": None, "per_thread_subagent_cap": None, "max_subagents_per_wave": None,
        "admission_allowed": None, "effective_tier": None, "new_spawns_allowed": None,
        "sso_reauth_needed": False, "proxy_status": None,
    }
    if not isinstance(payload, Mapping):
        return empty
    studio = payload.get("studio_status") if isinstance(payload.get("studio_status"), Mapping) else {}
    pick_f = lambda ks: _first_finite_float(payload, ks) if _first_finite_float(payload, ks) is not None else (_first_finite_float(studio, ks) if studio else None)
    pick_r = lambda k: payload.get(k) if payload.get(k) is not None else (studio.get(k) if studio else None)
    tiers = [m for src in (payload, studio) for k in ("tier", "effective_level", "pressure_band", "level", "studio_level") if (m := normalize_studio_level(src.get(k))) in _TIER_RANK]
    conn = payload.get("connector") if isinstance(payload.get("connector"), Mapping) else (studio.get("connector") if isinstance(studio.get("connector"), Mapping) else None)
    p_obj = payload.get("proxy") if isinstance(payload.get("proxy"), Mapping) else (studio.get("proxy") if isinstance(studio.get("proxy"), Mapping) else None)
    raw_cap, raw_sub, raw_max = pick_r("ram_cap_mode"), pick_r("per_thread_subagent_cap"), pick_r("max_subagents_per_wave")
    local = {
        "avail_ram_gb": pick_f(("avail_ram_gb", "memoryAvailableGb", "available_ram_gb", "free_ram_gb")),
        "avail_commit_gb": pick_f(("avail_commit_gb", "commitAvailableGb", "available_commit_gb", "free_commit_gb")),
        "free_disk_gb": pick_f(("free_disk_gb", "diskFreeGb", "available_disk_gb")),
        "cpu_pct": pick_f(("cpu_pct", "cpuUsedPercent", "cpu_used_percent", "cpuPercent", "cpu_percent")),
        "ram_cap_mode": raw_cap.strip().lower() if isinstance(raw_cap, str) and raw_cap.strip() else None,
        "per_thread_subagent_cap": int(raw_sub) if isinstance(raw_sub, int) and not isinstance(raw_sub, bool) else None,
        "max_subagents_per_wave": int(raw_max) if isinstance(raw_max, int) and not isinstance(raw_max, bool) else None,
        "admission_allowed": payload.get("admission_allowed") if isinstance(payload.get("admission_allowed"), bool) else None,
        "effective_tier": min(tiers, key=lambda t: _TIER_RANK[t]) if tiers else None,
        "new_spawns_allowed": pick_r("new_spawns_allowed"),
        "sso_reauth_needed": bool(conn.get("sso_reauth_needed")) if isinstance(conn, Mapping) else bool(pick_r("sso_reauth_needed")),
        "proxy_status": str(pick_r("proxy_status") or (conn.get("status") if conn else "") or (p_obj.get("status") if p_obj else "")).strip().lower() or None,
    }
    if callable(_PF_EXTRACT_TEL):
        ext = _PF_EXTRACT_TEL(payload)
        if isinstance(ext, Mapping):
            for k, v in ext.items():
                if v is not None and (k not in local or local[k] is None):
                    local[k] = v
            if local["effective_tier"] is None:
                local["effective_tier"] = normalize_studio_level(ext.get("tier") or ext.get("studio_level"))
    return local


def load_telemetry_metrics(telemetry_path: Path | None) -> dict[str, Any]:
    if telemetry_path is None:
        return extract_telemetry_metrics(None)
    payload = load_json_file(telemetry_path)
    if not isinstance(payload, dict):
        raise ValueError(f"Telemetry payload in {telemetry_path} must be a JSON object.")
    return extract_telemetry_metrics(payload)


def evaluate_wave_gate(
    *, telemetry_path: Path | None = None, telemetry_metrics: Mapping[str, Any] | None = None,
    avail_ram_gb: float | None = None, avail_commit_gb: float | None = None, free_disk_gb: float | None = None,
    cpu_pct: float | None = None, active_local_waves: int = 0, max_local_waves: int = 6,
    prev_paused: bool = False, no_ram_cap: bool = False, global_breaker: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    tel = dict(telemetry_metrics) if telemetry_metrics is not None else load_telemetry_metrics(telemetry_path)
    eff_ram = avail_ram_gb if avail_ram_gb is not None else tel.get("avail_ram_gb")
    eff_commit = avail_commit_gb if avail_commit_gb is not None else tel.get("avail_commit_gb")
    eff_disk = free_disk_gb if free_disk_gb is not None else tel.get("free_disk_gb")
    eff_cpu = cpu_pct if cpu_pct is not None else tel.get("cpu_pct")
    uncapped = bool(no_ram_cap or tel.get("ram_cap_mode") == "uncapped")
    mode = "uncapped" if uncapped else "gated"
    observed = {"avail_ram_gb": eff_ram, "avail_commit_gb": eff_commit, "free_disk_gb": eff_disk, "cpu_pct": eff_cpu, "active_local_waves": active_local_waves}
    min_ram, min_commit, min_disk, max_cpu = (4.2, 10.0, 16.5, 85.0) if prev_paused else (3.5, 8.0, 15.0, 92.0)
    thresholds = {
        "mode": "uncapped" if uncapped else ("hysteresis_recovery" if prev_paused else "normal_admission"), "ram_cap_mode": mode,
        "min_ram_gb": None if uncapped else min_ram, "min_commit_gb": None if uncapped else min_commit,
        "min_disk_gb": None if uncapped else min_disk, "max_cpu_pct": None if uncapped else max_cpu,
        "emergency_min_ram_gb": 2.5, "emergency_min_commit_gb": 5.0, "emergency_min_disk_gb": 12.0, "max_local_waves": None if uncapped else max_local_waves,
    }
    res = lambda act, ok, slots, nxt, cap, rs, hs: {"command": "wave-gate", "ram_cap_mode": mode, "per_thread_subagent_cap": cap, "action": act, "admit_allowed": ok, "admit_slots": slots, "next_paused_state": nxt, "thresholds_applied": thresholds, "observed": observed, "reasons": rs, "remediation_hints": list(dict.fromkeys(hs))}

    if global_breaker and str(global_breaker.get("state") or "").upper() == "OPEN":
        return res("hold_global_provider_breaker_open", False, 0, True, 0, [f"global_breaker OPEN: {global_breaker.get('reason') or 'provider_unhealthy'}"], ["Resolve proxy/SSO health before admitting any new waves."])
    if uncapped:
        ur, uh = ["Uncapped mode enabled; RAM, commit, CPU, and local wave concurrency caps bypassed."], []
        if eff_disk is not None and eff_disk < 12.0:
            ur.append(f"Acute disk < 12.0 GB warning: free_disk_gb {eff_disk:.2f} < 12.00 emergency floor")
            uh.append("npm cache clean --force")
        return res("uncapped_admit_all", True, 999, False, None, ur, uh)

    emerg, hints = [], []
    if eff_ram is not None and eff_ram < 2.5:
        emerg.append(f"avail_ram_gb {eff_ram:.2f} < emergency floor 2.50"); hints.append("Inspect top private-memory processes via overnight_preflight.py telemetry --top 10.")
    if eff_commit is not None and eff_commit < 5.0:
        emerg.append(f"avail_commit_gb {eff_commit:.2f} < emergency floor 5.00"); hints.append("Audit runaway commit allocations before starting new turns.")
    if eff_disk is not None and eff_disk < 12.0:
        emerg.append(f"free_disk_gb {eff_disk:.2f} < emergency floor 12.00"); hints.append("Clear safe package caches such as npm cache clean --force while preserving .lake caches.")
    if emerg:
        return res("pause_waves_and_inspect_hogs", False, 0, True, 0, emerg, hints)

    wd_blocks = []
    has_ov = any(v is not None for v in (avail_ram_gb, avail_commit_gb, free_disk_gb))
    if tel.get("new_spawns_allowed") is False:
        wd_blocks.append("watchdog new_spawns_allowed is false"); hints.append("Wait for host watchdog pressure_band to recover.")
    if tel.get("sso_reauth_needed") is True:
        wd_blocks.append("watchdog connector.sso_reauth_needed is true"); hints.append("Inspect control_plane/boss_ctl.py status --json and alert the operator to re-authenticate the connector.")
    if tel.get("effective_tier") == "critical":
        wd_blocks.append("watchdog or telemetry tier is critical"); hints.append("Wait for critical resource pressure to recover.")
    if tel.get("max_subagents_per_wave") == 0:
        wd_blocks.append("watchdog max_subagents_per_wave is 0"); hints.append("Wait for host watchdog wave subagent cap to recover.")
    if not has_ov and (tel.get("admission_allowed") is False or tel.get("per_thread_subagent_cap") == 0):
        wd_blocks.append("telemetry admission_allowed is false or per_thread_subagent_cap is 0"); hints.append("Resolve telemetry admission block before launching new waves.")
    if wd_blocks:
        return res("hold_paused_until_hysteresis_recovery" if prev_paused else "hold_new_waves", False, 0, bool(prev_paused), 0, wd_blocks, hints)

    missing = [n for n, v in (("avail_ram_gb", eff_ram), ("avail_commit_gb", eff_commit), ("free_disk_gb", eff_disk)) if v is None]
    if missing:
        return res("telemetry_incomplete_hold", False, 0, bool(prev_paused), 0, [f"Missing required telemetry field: {n}" for n in missing], ["Pass --telemetry-json or explicit resource flags."])

    reasons = []
    if eff_ram < min_ram:
        reasons.append(f"avail_ram_gb {eff_ram:.2f} < required {min_ram:.2f}"); hints.append("Wait for active turns to release RAM.")
    if eff_commit < min_commit:
        reasons.append(f"avail_commit_gb {eff_commit:.2f} < required {min_commit:.2f}"); hints.append("Allow active processes to release commit charge.")
    if eff_disk < min_disk:
        reasons.append(f"free_disk_gb {eff_disk:.2f} < required {min_disk:.2f}"); hints.append("Clean temporary package caches before admitting waves.")
    if eff_cpu is not None and eff_cpu > max_cpu:
        reasons.append(f"cpu_pct {eff_cpu:.2f} > allowed {max_cpu:.2f}"); hints.append("Wait for CPU-bound work to subside.")
    if reasons:
        return res("hold_paused_until_hysteresis_recovery" if prev_paused else "hold_new_waves", False, 0, bool(prev_paused), 0, reasons, hints)
    if active_local_waves >= max_local_waves:
        return res("hold_at_wave_concurrency_cap", False, 0, False, 0, [f"active_local_waves {active_local_waves} >= max_local_waves {max_local_waves}"], ["Wait for an active local wave to finish."])

    raw_cap, raw_max = tel.get("per_thread_subagent_cap"), tel.get("max_subagents_per_wave")
    cap = raw_cap if (isinstance(raw_cap, int) and not isinstance(raw_cap, bool) and raw_cap > 0) else (raw_max if (isinstance(raw_max, int) and not isinstance(raw_max, bool) and raw_max > 0) else {"roomy": 6, "ok": 4, "lean": 2, "tight": 1}.get(str(tel.get("effective_tier") or ""), 4))
    return res("resume_and_admit_wave" if prev_paused else "admit_wave", True, max(0, max_local_waves - active_local_waves), False, cap, ["Resource headroom and local wave concurrency satisfy admission criteria."], [])


def _collect_live_telemetry(*, no_ram_cap: bool = False) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    if _preflight is not None and callable(getattr(_preflight, "cmd_telemetry", None)):
        ns = argparse.Namespace(
            drive=None, top=10, studio_status=None, no_studio_status=False,
            min_ram_gb=3.5, min_commit_gb=8.0, min_disk_gb=15.0,
            no_ram_cap=bool(no_ram_cap), fail_on_blocked=False,
        )
        try:
            raw_payload, _ = _preflight.cmd_telemetry(ns)
            if isinstance(raw_payload, dict):
                return raw_payload, extract_telemetry_metrics(raw_payload)
        except Exception:
            pass
    fallback_path = DEFAULT_HOST_WATCHDOG_STATUS if DEFAULT_HOST_WATCHDOG_STATUS.is_file() else None
    if fallback_path is not None:
        raw = load_json_file(fallback_path)
        return (raw if isinstance(raw, dict) else None), extract_telemetry_metrics(raw if isinstance(raw, Mapping) else None)
    return None, extract_telemetry_metrics(None)


def run_tick(
    threads_path: Path | None = None, *, all_threads_path: Path | None = None, telemetry_path: Path | None = None,
    state_path: str | Path | None = None, priority_ids: Sequence[str] | None = None, supervisor_id: str | None = None,
    watcher_ids: Sequence[str] = (), dnd_ids: Sequence[str] = (), sibling_contracts_path: str | Path | None = None,
    sibling_contracts: Any = None, topology_overrides: Any = None, verified_complete_ids: Sequence[str] | str | None = None,
    stall_minutes: float = 30.0, no_progress_ticks: int = 3, max_nudges: int = 3, force_all_running: bool = False,
    upstream_recovery_cooldown_minutes: float = 30.0, max_upstream_recoveries: int = 2,
    max_upstream_round_retries: int = DEFAULT_MAX_UPSTREAM_ROUND_RETRIES,
    stage7_max_code_quality_round: int = STAGE7_MAX_CODE_QUALITY_ROUND,
    active_local_waves: int | None = None, max_local_waves: int = 6, no_ram_cap: bool = False,
    allow_new_projects: bool = False, proxy_health_url: str = DEFAULT_PROXY_HEALTH_URL, skip_proxy_probe: bool = False,
    probe_fn: Callable[[str], tuple[bool, str | None]] | None = None, now_ts: float | None = None, dry_run: bool = False,
    from_sqlite: bool = False, sqlite_path: Path | str | None = None, snapshot_dir: Path | str | None = None,
    refresh_snapshots: bool | None = None,
) -> dict[str, Any]:
    if not from_sqlite and threads_path is None:
        raise ValueError("tick requires either --threads <path> or --sqlite/--from-sqlite.")
    eff_now = float(now_ts) if now_ts is not None else datetime.now(timezone.utc).timestamp()
    r_state = resolve_state_path(state_path)
    state = load_night_state(r_state)
    prev_paused = bool(state.get("prev_paused", False))
    prev_global_open = str((state.get("global_breaker") or {}).get("state") or "CLOSED").upper() == "OPEN"
    raw_telemetry_payload: dict[str, Any] | None = None
    if telemetry_path is not None:
        tel = load_telemetry_metrics(telemetry_path)
    elif from_sqlite:
        raw_telemetry_payload, tel = _collect_live_telemetry(no_ram_cap=no_ram_cap)
    else:
        eff_tel = DEFAULT_HOST_WATCHDOG_STATUS if DEFAULT_HOST_WATCHDOG_STATUS.is_file() else None
        tel = load_telemetry_metrics(eff_tel)
    gb = check_global_provider_breaker(tel, proxy_health_url=proxy_health_url, skip_proxy_probe=skip_proxy_probe, probe_fn=probe_fn, prev_breaker=state.get("global_breaker"), now_ts=eff_now)
    state["global_breaker"] = {"state": gb["state"], "reason": gb["reason"], "tripped_at": gb["tripped_at"]}
    sqlite_snap: dict[str, Any] | None = None
    if from_sqlite:
        sqlite_snap = load_sqlite_snapshot(sqlite_path)
        ledger = classify_ledger_from_threads(
            sqlite_snap["all_threads"], priority_ids=priority_ids, supervisor_id=supervisor_id,
            watcher_ids=watcher_ids, dnd_ids=dnd_ids, sibling_contracts_path=sibling_contracts_path,
            sibling_contracts=sibling_contracts, topology_overrides=topology_overrides,
        )
    else:
        assert threads_path is not None
        ledger = classify_ledger(threads_path, all_threads_path=all_threads_path, priority_ids=priority_ids, supervisor_id=supervisor_id, watcher_ids=watcher_ids, dnd_ids=dnd_ids, sibling_contracts_path=sibling_contracts_path, sibling_contracts=sibling_contracts, topology_overrides=topology_overrides)
    settle = build_settle_plan(threads_path, ledger=ledger)
    rem = build_reminder_targets(
        threads_path, verified_complete_ids=verified_complete_ids, no_ram_cap=no_ram_cap, stall_minutes=stall_minutes,
        no_progress_ticks=no_progress_ticks, max_nudges=max_nudges, force_all_running=force_all_running,
        upstream_recovery_cooldown_minutes=upstream_recovery_cooldown_minutes, max_upstream_recoveries=max_upstream_recoveries,
        max_upstream_round_retries=max_upstream_round_retries, stage7_max_code_quality_round=stage7_max_code_quality_round,
        night_state=state, now_ts=eff_now, global_breaker=gb, prev_global_open=prev_global_open, ledger=ledger,
    )
    eff_waves = int(active_local_waves) if active_local_waves is not None else int(ledger["unsettled_counts_by_category"].get("local_spawned", 0))
    wg = evaluate_wave_gate(telemetry_metrics=tel, active_local_waves=eff_waves, max_local_waves=max_local_waves, prev_paused=prev_paused, no_ram_cap=no_ram_cap, global_breaker=gb)
    no_new = not bool(allow_new_projects)
    new_allowed = bool(allow_new_projects and not gb["tripped"] and wg["admit_allowed"])
    if no_new:
        wg["new_projects_suppressed"] = True
    state["fence_epoch"] = int(state.get("fence_epoch") or 0) + 1
    state["prev_paused"] = bool(wg["next_paused_state"])
    state["updated_at"] = _now_iso(eff_now)
    snapshots_refreshed: list[str] = []
    if not dry_run:
        save_night_state(r_state, state)
        should_refresh = (refresh_snapshots is True) or (refresh_snapshots is None and from_sqlite)
        if should_refresh and sqlite_snap is not None:
            snap_root = Path(snapshot_dir).expanduser().resolve() if snapshot_dir is not None else r_state.parent
            if not _is_inside_git_repo(snap_root):
                captured = state["updated_at"]
                for fname, payload in (
                    ("unsettled_threads.json", {"source": "sqlite", "captured_at": captured, "total": len(sqlite_snap["unsettled_threads"]), "threads": sqlite_snap["unsettled_threads"]}),
                    ("all_threads.json", {"source": "sqlite", "captured_at": captured, "total": len(sqlite_snap["all_threads"]), "threads": sqlite_snap["all_threads"]}),
                    ("all_projects.json", {"source": "sqlite", "captured_at": captured, "total": len(sqlite_snap["projects"]), "projects": sqlite_snap["projects"]}),
                    ("telemetry.json", {**(raw_telemetry_payload or tel), "captured_at": captured, "source": "sqlite_tick", "global_breaker": gb}),
                ):
                    written = _atomic_write_json(snap_root / fname, payload, forbid_git_repo=True)
                    snapshots_refreshed.append(str(written))
    alerts = (
        ([gb["alert"]] if gb.get("alert") else [])
        + [{"severity": "P1", "code": "THREAD_BLOCKED_FOR_MORNING", "threadId": b["threadId"], "title": b["title"], "block_reason": b.get("block_reason"), "nudge_count": b["nudge_count"]} for b in rem["blocked_for_morning"]]
        + [{"severity": "P1", "code": "STAGE7_ADVISORY_QUALITY_CHURN", "threadId": s["threadId"], "title": s["title"], "stage7_round": s["stage7_round"], "offending_subagents": s["offending_subagents"]} for s in rem["stage7_churn_alerts"]]
    )
    return {
        "command": "tick", "source": "sqlite" if from_sqlite else "json", "fence_epoch": state["fence_epoch"],
        "state_path": str(r_state), "state_persisted": not dry_run, "tracked_thread_count": len(state.get("threads") or {}),
        "snapshots_refreshed": snapshots_refreshed, "updated_at": state["updated_at"],
        "no_new_projects": no_new, "new_projects_allowed": new_allowed,
        "projects_count": len(sqlite_snap["projects"]) if sqlite_snap is not None else None,
        "subagents_summary": sqlite_snap["subagents_summary"] if sqlite_snap is not None else None,
        "global_breaker": gb, "alerts": alerts, "telemetry": tel, "wave_gate": wg,
        "settle_plan": {
            "settle_immediately_count": len(settle["settle_immediately"]),
            "blocked_running_count": len(settle["blocked_running_must_drain_first"]),
            "protected_count": len(settle["protected_never_auto_settle"]),
            "settle_immediately": settle["settle_immediately"],
            "blocked_running_must_drain_first": settle["blocked_running_must_drain_first"],
            "protected_never_auto_settle": settle["protected_never_auto_settle"],
        },
        "reminders": rem, "upstream_recoveries": rem["upstream_recoveries"],
        "stage7_churn_alerts": rem["stage7_churn_alerts"], "blocked_for_morning": rem["blocked_for_morning"],
        "classification_summary": {k: ledger[k] for k in ("total", "unsettled_count", "settled_count", "settleable_now_count", "counts_by_category", "unsettled_counts_by_category")},
    }


def _sanitize_md_cell(value: Any, *, quote_prose: bool = False, max_len: int = 140) -> str:
    text = " ".join(_sanitize_prose_text(value).replace("\r", " ").replace("\n", " ").split())
    if len(text) > max_len:
        text = text[: max_len - 3].rstrip() + "..."
    if quote_prose:
        return f'"{text.replace(chr(34), chr(39)).replace(chr(124), chr(92) + chr(124))}"'
    return text.replace("|", "\\|")


METRIC_NOTES: dict[str, str] = {
    "total_unsettled_threads": "Deduplicated unsettled threads across ledger inputs",
    "priority_existing_threads": "Priority user threads retaining existing permissions",
    "active_existing_threads": "Existing top-level work threads kept active",
    "local_spawned_threads": "Agent-spawned local wave threads under local-only hold",
    "do_not_disturb_threads": "Protected pinned or study sessions left untouched",
    "redundant_watcher_threads": "Duplicate periodic clock or poller threads",
    "settleable_subagents": "Completed or idle subagent threads ready to settle",
    "running_subagents": "Active subagent turns currently executing",
    "avail_ram_gb": "Available physical memory in gigabytes",
    "avail_commit_gb": "Available system commit charge in gigabytes",
    "free_disk_gb": "Free disk space on target volume in gigabytes",
}


def render_morning_table(threads_path: Path, *, telemetry_path: Path | None = None, metrics_out: Path | None = None, output_path: Path | None = None, html_out: Path | None = None, **kwargs: Any) -> dict[str, Any]:
    ledger = classify_ledger(threads_path, **kwargs)
    uc = ledger["unsettled_counts_by_category"]
    metrics: dict[str, int | float] = {
        "total_unsettled_threads": int(ledger["unsettled_count"]), "priority_existing_threads": int(uc["priority_existing"]),
        "active_existing_threads": int(uc["active_existing"]), "local_spawned_threads": int(uc["local_spawned"]),
        "do_not_disturb_threads": int(uc["do_not_disturb"]), "redundant_watcher_threads": int(uc["redundant_watcher"]),
        "settleable_subagents": int(uc["settleable_subagent"]), "running_subagents": int(uc["running_subagent"]),
    }
    if telemetry_path is not None:
        tel = load_telemetry_metrics(telemetry_path)
        for tk in ("avail_ram_gb", "avail_commit_gb", "free_disk_gb"):
            if tel.get(tk) is not None and math.isfinite(tel[tk]):
                metrics[tk] = round(float(tel[tk]), 2)
    if metrics_out is not None:
        metrics_out.parent.mkdir(parents=True, exist_ok=True)
        metrics_out.write_text(json.dumps(metrics, indent=2) + "\n", encoding="utf-8")
    lines = [
        "## Overnight Watch Summary Metrics", "", "| Metric | Value | Notes |", "| --- | --- | --- |",
        *[f"| `{k}` | {v if isinstance(v, int) and not isinstance(v, bool) else f'{v:.2f}'} | {METRIC_NOTES.get(k, 'Summary ledger count')} |" for k, v in metrics.items()],
        "", "## Classified Thread Ledger", "",
        "| Thread ID | Category | Status | Publicity Gate | Send Mode | Steer Allowed | Can Settle Now | Settle Blocker | Title |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    cat_rank = {n: i for i, n in enumerate(CATEGORIES)}
    ordered = sorted((t for t in ledger["threads"] if not _is_dormant_thread(t)), key=lambda x: (cat_rank.get(x["category"], 99), x["threadId"]))
    if not ordered:
        lines.append('| `none` | `none` | `settled` | `preserve_existing_permissions` | `auto` | `false` | `false` | `already_settled` | "No unsettled threads" |')
    else:
        for it in ordered:
            lines.append(
                f"| `{_sanitize_md_cell(it['threadId'], max_len=96).replace(chr(96), chr(39))}` | `{_sanitize_md_cell(it['category'])}` "
                f"| `{_sanitize_md_cell(it['status'])}` | `{_sanitize_md_cell(it['publicity_gate'])}` | `{_sanitize_md_cell(it['recommended_send_mode'])}` "
                f"| `{'true' if it['steer_allowed'] else 'false'}` | `{'true' if it['can_settle_now'] else 'false'}` "
                f"| `{_sanitize_md_cell(it['settle_blocker'] or 'none')}` | {_sanitize_md_cell(it['title'], quote_prose=True, max_len=120)} |"
            )
    md = "\n".join(lines) + "\n"
    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(md, encoding="utf-8")
    if html_out is not None:
        render_morning_html_from_text(md, metrics=metrics, output_path=html_out)
    return {"command": "morning-table", "metrics": metrics, "metrics_out": str(metrics_out) if metrics_out else None, "output": str(output_path) if output_path else None, "html_out": str(html_out) if html_out else None, "thread_count": len(ordered), "markdown": md}


_SAFE_URL_PREFIXES: tuple[str, ...] = ("t3-thread://", "https://", "http://")
_INLINE_MD_RE = re.compile(
    r"`([^`]+)`"
    r"|\[([^\]]+)\]\(([^)\s]+)\)"
    r"|\*\*((?:[^*]|\*(?!\*))+)\*\*"
)
_TABLE_SEP_RE = re.compile(r"^[\s|:-]+$")
_BOLD_LEAD_RE = re.compile(r"^\*\*((?:[^*]|\*(?!\*))+)\*\*\s*:?\s*(.*)$")
_REC_SPLIT_RE = re.compile(r"(?:\*\*Recommendation:\*\*|\bRecommendation:)\s*(.+)$", re.IGNORECASE)
_INCIDENT_TAG_RE = re.compile(r"^(.*?)\s*\(`?([A-Za-z0-9_-]{3,40})`?\)\s*$")

_MORNING_HTML_CSS = """  :root {
    color-scheme: light dark;
    --bg: #f7f8fa;
    --surface: #ffffff;
    --surface-alt: #f1f3f7;
    --border: #d8dee6;
    --text: #18202c;
    --muted: #526071;
    --accent: #1d5fd1;
    --accent-soft: #e8f0fe;
    --warn-bg: #fef7e0;
    --warn-border: #d99b00;
    --warn-text: #7a5200;
    --ok-bg: #e7f6ec;
    --ok-border: #1e874b;
    --ok-text: #136535;
    --block-bg: #fdecec;
    --block-border: #c93b3b;
    --block-text: #8c1d1d;
    --code-bg: #eef1f6;
    --sans: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
    --mono: ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace;
  }
  @media (prefers-color-scheme: dark) {
    :root {
      --bg: #0f1318;
      --surface: #161c24;
      --surface-alt: #1d2530;
      --border: #2b3544;
      --text: #e7edf5;
      --muted: #9aa7b8;
      --accent: #6ea8fe;
      --accent-soft: #1a2b44;
      --warn-bg: #2c230d;
      --warn-border: #c9941a;
      --warn-text: #f6cf65;
      --ok-bg: #112a1d;
      --ok-border: #3fb977;
      --ok-text: #6cd99a;
      --block-bg: #2e1518;
      --block-border: #cf5151;
      --block-text: #f59b9b;
      --code-bg: #222b38;
    }
  }
  * { box-sizing: border-box; }
  body { margin: 0; background: var(--bg); color: var(--text); font-family: var(--sans); font-size: 15px; line-height: 1.55; }
  main { max-width: 1040px; margin: 0 auto; padding: 28px 20px 44px; }
  a { color: var(--accent); text-decoration: none; }
  a:hover { text-decoration: underline; }
  code { font-family: var(--mono); font-size: 0.88em; background: var(--code-bg); padding: 1px 5px; border-radius: 4px; }
  header { background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 20px 22px; margin-bottom: 24px; }
  .header-top { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 10px; }
  h1 { margin: 0; font-size: 1.45rem; letter-spacing: -0.01em; }
  h2 { margin: 26px 0 12px; font-size: 1.12rem; letter-spacing: -0.01em; }
  .status-pill { display: inline-flex; align-items: center; gap: 6px; padding: 4px 10px; border-radius: 999px; font-size: 0.82rem; font-weight: 700; letter-spacing: 0.03em; background: var(--warn-bg); color: var(--warn-text); border: 1px solid var(--warn-border); }
  .status-pill.ok { background: var(--ok-bg); color: var(--ok-text); border-color: var(--ok-border); }
  .status-pill.block { background: var(--block-bg); color: var(--block-text); border-color: var(--block-border); }
  .summary-strip { display: flex; flex-wrap: wrap; gap: 8px; margin: 10px 0 14px; }
  .chip { font-size: 0.83rem; padding: 3px 9px; border-radius: 6px; background: var(--surface-alt); border: 1px solid var(--border); color: var(--text); }
  .chip.ok { background: var(--ok-bg); color: var(--ok-text); border-color: transparent; }
  .chip.warn { background: var(--warn-bg); color: var(--warn-text); border-color: transparent; }
  .chip.block { background: var(--block-bg); color: var(--block-text); border-color: transparent; }
  .lead { margin: 0; color: var(--muted); font-size: 0.94rem; }
  .lead + .lead { margin-top: 8px; }
  .cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(290px, 1fr)); gap: 14px; }
  .card { background: var(--surface); border: 1px solid var(--border); border-top: 3px solid var(--warn-border); border-radius: 9px; padding: 16px 18px; display: flex; flex-direction: column; gap: 10px; }
  .card-title { margin: 0; font-size: 0.98rem; font-weight: 650; }
  .card p { margin: 0; font-size: 0.92rem; color: var(--text); }
  .rec { margin-top: auto; padding: 9px 11px; border-radius: 6px; background: var(--accent-soft); font-size: 0.88rem; }
  .table-wrap { background: var(--surface); border: 1px solid var(--border); border-radius: 10px; overflow-x: auto; }
  table { width: 100%; border-collapse: collapse; font-size: 0.91rem; }
  th, td { text-align: left; vertical-align: top; padding: 11px 14px; border-bottom: 1px solid var(--border); }
  th { background: var(--surface-alt); font-size: 0.82rem; text-transform: uppercase; letter-spacing: 0.03em; color: var(--muted); }
  tr:last-child td { border-bottom: none; }
  .incident-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 14px; }
  .incident { background: var(--surface); border: 1px solid var(--border); border-left: 4px solid var(--block-border); border-radius: 8px; padding: 14px 16px; }
  .incident.healthy { border-left-color: var(--ok-text); }
  .incident h3 { margin: 0 0 6px; font-size: 0.95rem; }
  .incident p { margin: 0; font-size: 0.91rem; }
  .tag-block { display: inline-block; font-family: var(--mono); font-size: 0.78rem; padding: 1px 6px; border-radius: 4px; background: var(--block-bg); color: var(--block-text); margin-left: 6px; }
  .plain-list { margin: 0; padding-left: 20px; }
  .plain-list li { margin-bottom: 6px; }
  footer { margin-top: 28px; background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 16px 18px; }
  footer h2 { margin: 0 0 12px; font-size: 1rem; }
  .kpi-row { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; margin-bottom: 14px; }
  .kpi { background: var(--surface-alt); border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; }
  .kpi-label { font-size: 0.78rem; color: var(--muted); font-family: var(--mono); }
  .kpi-val { font-size: 1.15rem; font-weight: 700; margin-top: 2px; }
  .kpi-sub { font-size: 0.78rem; color: var(--muted); }
  .compact-table th, .compact-table td { padding: 7px 10px; font-size: 0.85rem; }
  .compact-table td.num { font-family: var(--mono); font-weight: 600; white-space: nowrap; }"""


def _is_safe_url(url: str) -> bool:
    clean = url.strip()
    if not clean or any(ord(ch) < 32 or ord(ch) == 127 for ch in clean):
        return False
    return clean.lower().startswith(_SAFE_URL_PREFIXES)


def _render_inline_html(text: str, *, allow_links: bool = True, link_counter: list[int] | None = None) -> str:
    clean = _sanitize_prose_text(text)
    out: list[str] = []
    pos = 0
    for m in _INLINE_MD_RE.finditer(clean):
        if m.start() > pos:
            out.append(html.escape(clean[pos : m.start()], quote=True))
        code_txt, link_label, link_url, bold_txt = m.group(1), m.group(2), m.group(3), m.group(4)
        if code_txt is not None:
            out.append(f"<code>{html.escape(code_txt, quote=True)}</code>")
        elif link_label is not None and link_url is not None:
            if allow_links and _is_safe_url(link_url):
                if link_counter is not None:
                    link_counter[0] += 1
                inner = _render_inline_html(link_label, allow_links=False, link_counter=link_counter)
                out.append(f'<a href="{html.escape(link_url.strip(), quote=True)}">{inner}</a>')
            else:
                out.append(html.escape(link_label, quote=True))
        elif bold_txt is not None:
            inner = _render_inline_html(bold_txt, allow_links=allow_links, link_counter=link_counter)
            out.append(f"<strong>{inner}</strong>")
        pos = m.end()
    if pos < len(clean):
        out.append(html.escape(clean[pos:], quote=True))
    return "".join(out)


def _split_md_table_row(line: str) -> list[str]:
    raw_cells = re.split(r"(?<!\\)\|", line.strip())
    if raw_cells and raw_cells[0].strip() == "":
        raw_cells = raw_cells[1:]
    if raw_cells and raw_cells[-1].strip() == "":
        raw_cells = raw_cells[:-1]
    return [c.strip().replace("\\|", "|") for c in raw_cells]


def _parse_md_table(lines: Sequence[str]) -> tuple[list[str], list[list[str]]]:
    table_lines = [ln.strip() for ln in lines if ln.strip().startswith("|") and "|" in ln.strip()[1:]]
    if len(table_lines) < 2:
        return [], []
    headers = _split_md_table_row(table_lines[0])
    rows: list[list[str]] = []
    for ln in table_lines[1:]:
        if _TABLE_SEP_RE.match(ln):
            continue
        cells = _split_md_table_row(ln)
        if cells:
            rows.append(cells)
    return headers, rows


def _extract_bullets(lines: Sequence[str]) -> list[str]:
    items: list[str] = []
    for raw in lines:
        s = raw.strip()
        if s.startswith(("- ", "* ")):
            items.append(s[2:].strip())
        elif items and s and not s.startswith(("#", "|")):
            items[-1] = f"{items[-1]} {s}"
    return items


def _slugify_heading(title: str, idx: int) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return f"{slug or 'section'}-{idx}"


def _classify_chip(text: str) -> str:
    low = text.lower()
    if "p0" in low and not re.search(r"\b0\s+p0\b", low):
        return "block"
    if any(tok in low for tok in ("0 p0", "verified", "healthy", "clean", "0 blocked", "0 waiting")):
        return "ok"
    if any(tok in low for tok in ("waiting", "blocked", "clash", "warning", "tripped")):
        return "warn"
    return ""


def _parse_status_line(line: str) -> tuple[str, list[tuple[str, str]]]:
    body = re.sub(r"^\*\*Status:\*\*\s*|^Status:\s*", "", line.strip(), flags=re.IGNORECASE)
    parts = [p.strip() for p in re.split(r"(?<!\\)\|", body) if p.strip()]
    if not parts:
        return "YELLOW", []
    status_raw = parts[0].strip("`* ").upper()
    status = status_raw if status_raw in {"GREEN", "YELLOW", "RED"} else "YELLOW"
    chips: list[tuple[str, str]] = []
    for tok in parts[1:]:
        cleaned = _sanitize_prose_text(tok.replace("`", "")).strip()
        if cleaned:
            chips.append((cleaned, _classify_chip(cleaned)))
    return status, chips


def _render_decisions_section(heading: str, sec_id: str, lines: Sequence[str], link_counter: list[int]) -> str:
    bullets = _extract_bullets(lines)
    if not bullets:
        return ""
    cards: list[str] = []
    for item in bullets:
        m_lead = _BOLD_LEAD_RE.match(item)
        if m_lead:
            title_md = m_lead.group(1).rstrip(":").strip()
            rest_md = m_lead.group(2).strip()
        else:
            title_md, rest_md = "Decision", item
        rec_md = ""
        m_rec = _REC_SPLIT_RE.search(rest_md)
        if m_rec:
            rec_md = m_rec.group(1).strip()
            rest_md = rest_md[: m_rec.start()].strip()
        title_html = _render_inline_html(title_md, link_counter=link_counter)
        body_html = f"        <p>{_render_inline_html(rest_md, link_counter=link_counter)}</p>\n" if rest_md else ""
        rec_html = (
            f'        <div class="rec"><strong>Recommendation:</strong> {_render_inline_html(rec_md, link_counter=link_counter)}</div>\n'
            if rec_md
            else ""
        )
        cards.append(
            '      <article class="card">\n'
            f'        <h3 class="card-title">{title_html}</h3>\n'
            f"{body_html}{rec_html}"
            "      </article>"
        )
    return (
        f'  <section aria-labelledby="{sec_id}">\n'
        f'    <h2 id="{sec_id}">{_render_inline_html(heading, link_counter=link_counter)}</h2>\n'
        '    <div class="cards">\n'
        + "\n".join(cards)
        + "\n    </div>\n  </section>"
    )


def _render_incidents_section(heading: str, sec_id: str, lines: Sequence[str], link_counter: list[int]) -> str:
    bullets = _extract_bullets(lines)
    if not bullets:
        return ""
    items_html: list[str] = []
    for item in bullets:
        m_lead = _BOLD_LEAD_RE.match(item)
        if m_lead:
            title_md = m_lead.group(1).rstrip(":").strip()
            rest_md = m_lead.group(2).strip()
        else:
            title_md, rest_md = "Incident", item
        tag_html = ""
        m_tag = _INCIDENT_TAG_RE.match(title_md)
        if m_tag:
            title_md = m_tag.group(1).strip()
            tag_html = f' <span class="tag-block">{html.escape(_sanitize_prose_text(m_tag.group(2)), quote=True)}</span>'
        low_title, low_rest = title_md.lower(), rest_md.lower()
        is_healthy = (
            not tag_html
            and any(k in low_title or k in low_rest for k in ("host services", "healthy", "zero p0", "http 200 ready"))
            and not any(k in low_title for k in ("blocked", "timeout", "clash", "tripped", "p0 alert", "failed"))
        )
        cls = "incident healthy" if is_healthy else "incident"
        body_html = f"        <p>{_render_inline_html(rest_md, link_counter=link_counter)}</p>\n" if rest_md else ""
        items_html.append(
            f'      <div class="{cls}">\n'
            f"        <h3>{_render_inline_html(title_md, link_counter=link_counter)}{tag_html}</h3>\n"
            f"{body_html}"
            "      </div>"
        )
    return (
        f'  <section aria-labelledby="{sec_id}">\n'
        f'    <h2 id="{sec_id}">{_render_inline_html(heading, link_counter=link_counter)}</h2>\n'
        '    <div class="incident-grid">\n'
        + "\n".join(items_html)
        + "\n    </div>\n  </section>"
    )


def _render_table_html(headers: Sequence[str], rows: Sequence[Sequence[str]], link_counter: list[int], *, compact: bool = False) -> str:
    cls_attr = ' class="compact-table"' if compact else ""
    th_html = "".join(f"<th>{_render_inline_html(h, link_counter=link_counter)}</th>" for h in headers)
    tr_list: list[str] = []
    for row in rows:
        tds: list[str] = []
        for idx, cell in enumerate(row):
            if compact and idx == 0:
                key_clean = _sanitize_prose_text(cell.strip("` "))
                tds.append(f"<td><code>{html.escape(key_clean, quote=True)}</code></td>")
            elif compact and idx == 1:
                tds.append(f'<td class="num">{_render_inline_html(cell, link_counter=link_counter)}</td>')
            else:
                tds.append(f"<td>{_render_inline_html(cell, link_counter=link_counter)}</td>")
        tr_list.append(f"          <tr>{''.join(tds)}</tr>")
    return (
        '    <div class="table-wrap">\n'
        f"      <table{cls_attr}>\n"
        f"        <thead><tr>{th_html}</tr></thead>\n"
        "        <tbody>\n"
        + "\n".join(tr_list)
        + "\n        </tbody>\n      </table>\n    </div>"
    )


def _render_telemetry_footer(heading: str, sec_id: str, lines: Sequence[str], metrics: Mapping[str, Any] | None, link_counter: list[int]) -> str:
    headers, rows = _parse_md_table(lines)
    row_map: dict[str, tuple[str, str]] = {}
    ordered_rows: list[list[str]] = []
    for r in rows:
        if len(r) >= 2:
            key = r[0].strip("` ")
            val = r[1].strip("` ")
            note = r[2].strip() if len(r) >= 3 else METRIC_NOTES.get(key, "")
            row_map[key] = (val, note)
            ordered_rows.append([key, val, note])
    if isinstance(metrics, Mapping):
        for k, v in metrics.items():
            ks = str(k).strip()
            if not ks or ks in row_map:
                continue
            vs = str(v) if isinstance(v, int) and not isinstance(v, bool) else (f"{float(v):.2f}" if isinstance(v, float) else str(v))
            note = METRIC_NOTES.get(ks, "Summary ledger metric")
            row_map[ks] = (vs, note)
            ordered_rows.append([ks, vs, note])
    if not ordered_rows:
        return ""
    if not headers:
        headers = ["Metric", "Value", "Notes"]
    kpi_specs = (
        ("avail_ram_gb", " GB"),
        ("avail_commit_gb", " GB"),
        ("free_disk_gb", " GB"),
        ("total_unsettled_threads", ""),
    )
    kpis: list[str] = []
    for k_name, suffix in kpi_specs:
        if k_name not in row_map:
            continue
        val_str, note_str = row_map[k_name]
        disp_val = val_str if (not suffix or val_str.upper().endswith("GB")) else f"{val_str}{suffix}"
        sub_clean = _sanitize_prose_text(note_str.replace("`", ""))[:64]
        kpis.append(
            '      <div class="kpi">'
            f'<div class="kpi-label">{html.escape(k_name, quote=True)}</div>'
            f'<div class="kpi-val">{html.escape(_sanitize_prose_text(disp_val), quote=True)}</div>'
            f'<div class="kpi-sub">{html.escape(sub_clean, quote=True)}</div>'
            "</div>"
        )
    kpi_block = ('    <div class="kpi-row">\n' + "\n".join(kpis) + "\n    </div>\n") if kpis else ""
    tbl_html = _render_table_html(headers, ordered_rows, link_counter, compact=True)
    return (
        f'  <footer aria-labelledby="{sec_id}">\n'
        f'    <h2 id="{sec_id}">{_render_inline_html(heading, link_counter=link_counter)}</h2>\n'
        f"{kpi_block}{tbl_html}\n"
        "  </footer>"
    )


def _render_generic_section(heading: str, sec_id: str, lines: Sequence[str], link_counter: list[int]) -> str:
    blocks: list[str] = []
    headers, rows = _parse_md_table(lines)
    if headers and rows:
        blocks.append(_render_table_html(headers, rows, link_counter, compact=False))
    non_table = [ln for ln in lines if not (ln.strip().startswith("|") and "|" in ln.strip()[1:])]
    bullets = _extract_bullets(non_table)
    if bullets:
        li_html = "\n".join(f"      <li>{_render_inline_html(b, link_counter=link_counter)}</li>" for b in bullets)
        blocks.append(f'    <ul class="plain-list">\n{li_html}\n    </ul>')
    paras: list[str] = []
    cur: list[str] = []
    for ln in non_table:
        s = ln.strip()
        if not s or s.startswith(("- ", "* ")):
            if cur:
                paras.append(" ".join(cur))
                cur = []
            continue
        if not bullets:
            cur.append(s)
    if cur:
        paras.append(" ".join(cur))
    for p in paras:
        blocks.append(f"    <p>{_render_inline_html(p, link_counter=link_counter)}</p>")
    if not blocks:
        return ""
    return (
        f'  <section aria-labelledby="{sec_id}">\n'
        f'    <h2 id="{sec_id}">{_render_inline_html(heading, link_counter=link_counter)}</h2>\n'
        + "\n".join(blocks)
        + "\n  </section>"
    )


def render_morning_html_from_text(
    markdown_text: str,
    *,
    metrics: Mapping[str, Any] | None = None,
    title_override: str | None = None,
    output_path: Path | None = None,
) -> dict[str, Any]:
    raw_lines = markdown_text.splitlines()
    title = "Overnight Watch Morning Report"
    status = "YELLOW"
    chips: list[tuple[str, str]] = []
    lead_paras: list[str] = []
    sections: list[tuple[str, list[str]]] = []
    cur_sec_title: str | None = None
    cur_sec_lines: list[str] = []
    cur_lead: list[str] = []

    for raw in raw_lines:
        s = raw.strip()
        if cur_sec_title is None:
            if s.startswith("# ") and title == "Overnight Watch Morning Report":
                title = _sanitize_prose_text(s[2:].strip()) or title
                continue
            if s.startswith("## "):
                if cur_lead:
                    lead_paras.append(" ".join(cur_lead))
                    cur_lead = []
                cur_sec_title = _sanitize_prose_text(s[3:].strip())
                cur_sec_lines = []
                continue
            if re.match(r"^(?:\*\*Status:\*\*|Status:)", s, re.IGNORECASE):
                status, chips = _parse_status_line(s)
                continue
            if not s:
                if cur_lead:
                    lead_paras.append(" ".join(cur_lead))
                    cur_lead = []
            else:
                cur_lead.append(s)
        else:
            if s.startswith("## "):
                sections.append((cur_sec_title, cur_sec_lines))
                cur_sec_title = _sanitize_prose_text(s[3:].strip())
                cur_sec_lines = []
            else:
                cur_sec_lines.append(raw)
    if cur_lead:
        lead_paras.append(" ".join(cur_lead))
    if cur_sec_title is not None:
        sections.append((cur_sec_title, cur_sec_lines))

    if title_override and title_override.strip():
        title = _sanitize_prose_text(title_override.strip())

    link_counter = [0]
    pill_cls = "status-pill ok" if status == "GREEN" else ("status-pill block" if status == "RED" else "status-pill")
    chip_html = ""
    if chips:
        chip_spans = "\n".join(
            f'      <span class="chip{(" " + cls) if cls else ""}">{html.escape(txt, quote=True)}</span>'
            for txt, cls in chips
        )
        chip_html = f'    <div class="summary-strip">\n{chip_spans}\n    </div>\n'
    lead_html = "\n".join(
        f'    <p class="lead">{_render_inline_html(p, link_counter=link_counter)}</p>'
        for p in lead_paras
    )
    if lead_html:
        lead_html += "\n"

    body_sections: list[str] = []
    footer_html = ""
    for idx, (sec_title, sec_lines) in enumerate(sections, start=1):
        sec_id = _slugify_heading(sec_title, idx)
        low = sec_title.lower()
        if any(k in low for k in ("telemetry", "sidebar", "summary metrics")):
            rendered = _render_telemetry_footer(sec_title, sec_id, sec_lines, metrics, link_counter)
            if rendered:
                footer_html = rendered
        elif "decision" in low:
            rendered = _render_decisions_section(sec_title, sec_id, sec_lines, link_counter)
            if rendered:
                body_sections.append(rendered)
        elif "blocked" in low or "incident" in low:
            rendered = _render_incidents_section(sec_title, sec_id, sec_lines, link_counter)
            if rendered:
                body_sections.append(rendered)
        else:
            rendered = _render_generic_section(sec_title, sec_id, sec_lines, link_counter)
            if rendered:
                body_sections.append(rendered)

    if not footer_html and isinstance(metrics, Mapping) and metrics:
        footer_html = _render_telemetry_footer("Telemetry & Sidebar Footer", "telemetry-footer", [], metrics, link_counter)

    escaped_title = html.escape(title, quote=True)
    parts = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{escaped_title}</title>",
        "<style>",
        _MORNING_HTML_CSS,
        "</style>",
        "</head>",
        "<body>",
        "<main>",
        "  <header>",
        '    <div class="header-top">',
        f"      <h1>{escaped_title}</h1>",
        f'      <span class="{pill_cls}">STATUS: {html.escape(status, quote=True)}</span>',
        "    </div>",
        f"{chip_html}{lead_html}  </header>",
        *body_sections,
        *([footer_html] if footer_html else []),
        "</main>",
        "</body>",
        "</html>",
    ]
    doc = "\n".join(parts) + "\n"
    doc = doc.replace(EM_DASH_CHAR, "-").replace(EN_DASH_CHAR, "-")
    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(doc, encoding="utf-8")
    return {
        "command": "morning-html",
        "title": title,
        "status": status,
        "section_count": len(body_sections) + (1 if footer_html else 0),
        "link_count": link_counter[0],
        "output": str(output_path) if output_path else None,
        "bytes_written": len(doc.encode("utf-8")),
        "html": doc,
    }


def render_morning_html(
    markdown_path: Path,
    *,
    metrics_path: Path | None = None,
    title_override: str | None = None,
    output_path: Path | None = None,
) -> dict[str, Any]:
    if not markdown_path.expanduser().is_file():
        raise FileNotFoundError(f"Morning handoff Markdown file not found: {markdown_path}")
    md_text = markdown_path.expanduser().read_text(encoding="utf-8-sig")
    metrics_obj: Mapping[str, Any] | None = None
    if metrics_path is not None:
        loaded = load_json_file(metrics_path)
        if not isinstance(loaded, Mapping):
            raise ValueError(f"Metrics JSON in {metrics_path} must be a flat JSON object.")
        metrics_obj = loaded
    rep = render_morning_html_from_text(
        md_text, metrics=metrics_obj, title_override=title_override, output_path=output_path
    )
    rep["markdown"] = str(markdown_path)
    rep["metrics_json"] = str(metrics_path) if metrics_path else None
    return rep


def _add_common_thread_args(sub: argparse.ArgumentParser, *, threads_required: bool = True) -> None:
    sub.add_argument("--threads", required=threads_required, default=None, type=Path, help="Path to primary threads JSON payload.")
    sub.add_argument("--all-threads", default=None, type=Path, help="Optional path to all-threads JSON payload.")
    sub.add_argument("--priority-ids", default=None, help="Comma-separated priority thread IDs or prefixes.")
    sub.add_argument("--supervisor-id", default=None, help="Supervisor thread ID or prefix.")
    sub.add_argument("--watcher-ids", default=None, help="Comma-separated consolidated watcher thread IDs.")
    sub.add_argument("--dnd-ids", default=None, help="Comma-separated do-not-disturb thread IDs.")
    sub.add_argument("--sibling-contracts", default=None, type=str, help="Optional JSON file or inline JSON with sibling contracts.")
    sub.add_argument("--topology-overrides", default=None, type=str, help="Optional JSON file, inline JSON, or <id>=<topology> pairs.")


def _add_nudge_args(sub: argparse.ArgumentParser) -> None:
    sub.add_argument("--verified-complete-ids", default=None, type=str, help="Comma-separated stop-gate verified thread IDs.")
    sub.add_argument("--stall-minutes", default=30.0, type=float, help="Idle minutes before nudging a running thread (default: 30.0).")
    sub.add_argument("--no-progress-ticks", default=3, type=int, help="Consecutive no-progress ticks before nudging (default: 3).")
    sub.add_argument("--max-nudges", default=3, type=int, help="Max nudges without progress before tripping thread breaker (default: 3).")
    sub.add_argument("--upstream-recovery-cooldown-minutes", default=30.0, type=float, help="Cooldown minutes before HALF_OPEN retry of an upstream-timeout-parked thread (default: 30.0).")
    sub.add_argument("--max-upstream-recoveries", default=2, type=int, help="Max HALF_OPEN upstream-timeout recovery retries per thread per night (default: 2).")
    sub.add_argument("--max-upstream-round-retries", default=DEFAULT_MAX_UPSTREAM_ROUND_RETRIES, type=int, help="Max upstream-timeout retries per round before marking BLOCKED_FOR_MORNING (default: 3).")
    sub.add_argument("--stage7-max-code-quality-round", default=STAGE7_MAX_CODE_QUALITY_ROUND, type=int, help="Highest Stage-7 round allowed to run thermo-nuclear-code-quality-review before churn guard flags it (default: 2).")
    sub.add_argument("--force-all-running", action="store_true", default=False, help="Bypass stall/thrash filter and target all running eligible threads.")
    sub.add_argument("--state-path", default=None, type=str, help="Path to outside-repo night_state.json.")
    sub.add_argument("--no-ram-cap", action="store_true", default=False, help="Emit uncapped parallel fanout guidance.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="t3_watch_ledger.py", description="Overnight watch ledger, breakers, wave-gate, tick, and morning-table CLI.")
    parser.add_argument("--json", dest="json_top", action="store_true", help="Emit JSON output to stdout.")
    sub = parser.add_subparsers(dest="subcommand", required=True)

    for name, hlp in (("classify", "Classify threads across the 9 overnight ledger categories."), ("settle-plan", "Partition threads into immediate, draining, and protected sets.")):
        p = sub.add_parser(name, help=hlp)
        _add_common_thread_args(p)
        p.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_gate = sub.add_parser("wave-gate", help="Evaluate RAM, commit, disk, and CPU hysteresis gate for waves.")
    p_gate.add_argument("--telemetry-json", default=None, type=Path)
    p_gate.add_argument("--avail-ram-gb", default=None, type=float)
    p_gate.add_argument("--avail-commit-gb", default=None, type=float)
    p_gate.add_argument("--free-disk-gb", default=None, type=float)
    p_gate.add_argument("--cpu-pct", default=None, type=float)
    p_gate.add_argument("--active-local-waves", default=0, type=int)
    p_gate.add_argument("--max-local-waves", default=6, type=int)
    p_gate.add_argument("--prev-paused", action="store_true")
    p_gate.add_argument("--no-ram-cap", default=False, action="store_true")
    p_gate.add_argument("--fail-on-blocked", action="store_true")
    p_gate.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_rem = sub.add_parser("reminder-targets", help="Evaluate stall/thrash nudge targets and per-thread circuit breakers.")
    _add_common_thread_args(p_rem); _add_nudge_args(p_rem)
    p_rem.add_argument("--cron", default="*/15 * * * *", type=str)
    p_rem.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_morn = sub.add_parser("morning-table", help="Write flat metrics JSON and parity-checked Markdown tables.")
    _add_common_thread_args(p_morn)
    p_morn.add_argument("--telemetry-json", default=None, type=Path)
    p_morn.add_argument("--metrics-out", default=None, type=Path)
    p_morn.add_argument("--output", "-o", default=None, type=Path)
    p_morn.add_argument("--html-out", default=None, type=Path, help="Optional path to also write a self-contained HTML report.")
    p_morn.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_html = sub.add_parser("morning-html", help="Convert morning handoff Markdown and optional metrics JSON into a self-contained HTML report.")
    p_html.add_argument("--markdown", "-i", required=True, type=Path, help="Path to morning handoff Markdown file.")
    p_html.add_argument("--metrics-json", default=None, type=Path, help="Optional flat morning_metrics.json file.")
    p_html.add_argument("--title", default=None, type=str, help="Optional HTML document title override.")
    p_html.add_argument("--output", "-o", default=None, type=Path, help="Optional output .html path.")
    p_html.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_tick = sub.add_parser("tick", help="Run one full overnight supervision tick with breakers and atomic state persistence.")
    _add_common_thread_args(p_tick, threads_required=False); _add_nudge_args(p_tick)
    p_tick.add_argument("--sqlite", "--from-sqlite", dest="from_sqlite", action="store_true", default=False, help="Read unsettled threads, projects, subagents, and live telemetry directly from read-only statev2.sqlite.")
    p_tick.add_argument("--sqlite-path", default=None, type=Path, help="Optional override path to T3 statev2.sqlite (opened read-only).")
    p_tick.add_argument("--snapshot-dir", default=None, type=Path, help="Optional directory for atomic snapshot JSON refresh (defaults to state_path parent in --sqlite mode).")
    p_tick.add_argument("--no-refresh-snapshots", dest="refresh_snapshots", action="store_false", default=None, help="Skip writing refreshed snapshot JSON files in --sqlite mode.")
    p_tick.add_argument("--telemetry-json", default=None, type=Path)
    p_tick.add_argument("--active-local-waves", default=None, type=int)
    p_tick.add_argument("--max-local-waves", default=6, type=int)
    p_tick.add_argument("--no-new-projects", dest="allow_new_projects", action="store_false", default=False, help="Suppress new project spawns (default).")
    p_tick.add_argument("--allow-new-projects", dest="allow_new_projects", action="store_true", help="Opt in to allowing new project spawns.")
    p_tick.add_argument("--proxy-health-url", default=DEFAULT_PROXY_HEALTH_URL, type=str)
    p_tick.add_argument("--skip-proxy-probe", action="store_true", default=False)
    p_tick.add_argument("--dry-run", action="store_true", default=False)
    p_tick.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)
    return parser


def _common_ledger_kwargs(args: argparse.Namespace) -> dict[str, Any]:
    return {
        "all_threads_path": args.all_threads,
        "priority_ids": _parse_csv_ids(args.priority_ids) if args.priority_ids is not None else None,
        "supervisor_id": args.supervisor_id, "watcher_ids": _parse_csv_ids(args.watcher_ids),
        "dnd_ids": _parse_csv_ids(args.dnd_ids), "sibling_contracts_path": args.sibling_contracts,
        "topology_overrides": args.topology_overrides,
    }


def cmd_tick(args: argparse.Namespace) -> dict[str, Any]:
    return run_tick(
        args.threads, **_common_ledger_kwargs(args), telemetry_path=args.telemetry_json, state_path=args.state_path,
        verified_complete_ids=_parse_csv_ids(args.verified_complete_ids), stall_minutes=args.stall_minutes,
        no_progress_ticks=args.no_progress_ticks, max_nudges=args.max_nudges, force_all_running=args.force_all_running,
        upstream_recovery_cooldown_minutes=args.upstream_recovery_cooldown_minutes, max_upstream_recoveries=args.max_upstream_recoveries,
        max_upstream_round_retries=args.max_upstream_round_retries, stage7_max_code_quality_round=args.stage7_max_code_quality_round,
        active_local_waves=args.active_local_waves, max_local_waves=args.max_local_waves, no_ram_cap=args.no_ram_cap,
        allow_new_projects=args.allow_new_projects, proxy_health_url=args.proxy_health_url,
        skip_proxy_probe=args.skip_proxy_probe, dry_run=args.dry_run,
        from_sqlite=args.from_sqlite, sqlite_path=args.sqlite_path,
        snapshot_dir=args.snapshot_dir, refresh_snapshots=args.refresh_snapshots,
    )


def _configure_utf8_stdout() -> None:
    if isinstance(sys.stdout, io.TextIOWrapper):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError, ValueError):
            return


def main(argv: Sequence[str] | None = None) -> int:
    _configure_utf8_stdout()
    args = build_parser().parse_args(argv)
    as_json = bool(getattr(args, "json_top", False) or getattr(args, "json_sub", False))

    try:
        if args.subcommand == "classify":
            rep = classify_ledger(args.threads, **_common_ledger_kwargs(args))
            print(json.dumps(rep, indent=2) if as_json else f"Classified {rep['total']} threads (unsettled={rep['unsettled_count']}, settleable_now={rep['settleable_now_count']})")
            return 0
        if args.subcommand == "settle-plan":
            rep = build_settle_plan(args.threads, **_common_ledger_kwargs(args))
            print(json.dumps(rep, indent=2) if as_json else f"Settle plan: immediate={len(rep['settle_immediately'])}, drain_first={len(rep['blocked_running_must_drain_first'])}, protected={len(rep['protected_never_auto_settle'])}")
            return 0
        if args.subcommand == "wave-gate":
            rep = evaluate_wave_gate(
                telemetry_path=args.telemetry_json, avail_ram_gb=args.avail_ram_gb, avail_commit_gb=args.avail_commit_gb,
                free_disk_gb=args.free_disk_gb, cpu_pct=args.cpu_pct, active_local_waves=args.active_local_waves,
                max_local_waves=args.max_local_waves, prev_paused=args.prev_paused, no_ram_cap=args.no_ram_cap,
            )
            print(json.dumps(rep, indent=2) if as_json else f"[{'ALLOW' if rep['admit_allowed'] else 'BLOCK'}] mode={rep['ram_cap_mode']} action={rep['action']} slots={rep['admit_slots']} next_paused={rep['next_paused_state']}")
            return 1 if (args.fail_on_blocked and not rep["admit_allowed"]) else 0
        if args.subcommand == "reminder-targets":
            rep = build_reminder_targets(
                args.threads, **_common_ledger_kwargs(args), verified_complete_ids=_parse_csv_ids(args.verified_complete_ids),
                cron=args.cron, no_ram_cap=args.no_ram_cap, stall_minutes=args.stall_minutes,
                no_progress_ticks=args.no_progress_ticks, max_nudges=args.max_nudges, force_all_running=args.force_all_running,
                upstream_recovery_cooldown_minutes=args.upstream_recovery_cooldown_minutes, max_upstream_recoveries=args.max_upstream_recoveries,
                max_upstream_round_retries=args.max_upstream_round_retries, stage7_max_code_quality_round=args.stage7_max_code_quality_round,
                state_path=resolve_state_path(args.state_path) if args.state_path else None,
            )
            print(json.dumps(rep, indent=2) if as_json else f"Reminder targets: targets={rep['target_count']}, skipped={rep['skipped_count']}, blocked_for_morning={rep['blocked_for_morning_count']}")
            return 0
        if args.subcommand == "morning-table":
            rep = render_morning_table(args.threads, **_common_ledger_kwargs(args), telemetry_path=args.telemetry_json, metrics_out=args.metrics_out, output_path=args.output, html_out=args.html_out)
            print(json.dumps(rep, indent=2) if as_json else rep["markdown"], end="" if not as_json else "\n")
            return 0
        if args.subcommand == "morning-html":
            rep = render_morning_html(args.markdown, metrics_path=args.metrics_json, title_override=args.title, output_path=args.output)
            if as_json:
                print(json.dumps(rep, indent=2))
            elif args.output is not None:
                print(f"Wrote morning HTML report ({rep['bytes_written']} bytes, status={rep['status']}) to {args.output}")
            else:
                print(rep["html"], end="")
            return 0
        if args.subcommand == "tick":
            rep = cmd_tick(args)
            print(json.dumps(rep, indent=2) if as_json else f"Tick epoch={rep['fence_epoch']} source={rep['source']} tracked={rep['tracked_thread_count']} breaker={rep['global_breaker']['state']} nudges={rep['reminders']['target_count']} stage7_churn={len(rep['stage7_churn_alerts'])} blocked_for_morning={len(rep['blocked_for_morning'])}")
            return 0
        return 1
    except (FileNotFoundError, OSError, json.JSONDecodeError, ValueError, sqlite3.Error) as exc:
        err_payload: dict[str, Any] = {
            "ok": False,
            "command": getattr(args, "subcommand", None),
            "error_type": type(exc).__name__,
            "error": _sanitize_prose_text(str(exc)),
        }
        if isinstance(exc, FileNotFoundError) and getattr(exc, "filename", None):
            err_payload["path"] = _sanitize_prose_text(str(exc.filename))
        if as_json:
            print(json.dumps(err_payload, indent=2))
        else:
            print(f"ERROR [{err_payload['error_type']}]: {err_payload['error']}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
