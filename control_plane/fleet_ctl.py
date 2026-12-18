#!/usr/bin/env python3
"""Read-only T3 fleet, schedule, settle-gate, and ntfy CLI for always-on-t3-kit.

Subcommands (all support --json):
  fleet         Read-only SQLite join across projects, threads, and latest runs
  schedules     Summary of T3 scheduled_tasks
  check-settle  Verify safe-to-settle invariants for a thread_id
  notify        POST a notification to the configured ntfy topic URL
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Sequence

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from control_plane.kit_config import KitConfig, load_config  # noqa: E402

ACTIVE_STATUSES = frozenset({"running", "queued", "pending", "in_progress", "starting"})
TERMINAL_STATUSES = frozenset({"completed", "failed", "cancelled", "canceled", "stopped", "killed", "errored"})
VALID_PRIORITIES = ("min", "low", "default", "high", "urgent", "max", "1", "2", "3", "4", "5")

_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class FleetCtlError(RuntimeError):
    """Raised for recoverable fleet_ctl errors."""


def _health_url(base_url: str) -> str:
    cleaned = (base_url or "").strip().rstrip("/")
    if not cleaned:
        return ""
    return cleaned if cleaned.endswith("/health") else f"{cleaned}/health"


def _build_protected_regex(patterns: Sequence[str]) -> re.Pattern[str] | None:
    cleaned = [p.strip() for p in patterns if p and p.strip()]
    if not cleaned:
        return None
    return re.compile("|".join(re.escape(p) for p in cleaned), re.IGNORECASE)


def _open_readonly_db(db_path: Path) -> sqlite3.Connection:
    resolved = db_path.expanduser().resolve()
    if not resolved.is_file():
        raise FleetCtlError(f"SQLite database not found: {resolved}")
    uri = resolved.as_uri() + "?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=5.0)
        conn.execute("PRAGMA query_only = ON;")
    except sqlite3.Error as exc:
        raise FleetCtlError(f"Failed to open read-only SQLite DB {resolved}: {exc}") from exc
    conn.row_factory = sqlite3.Row
    return conn


def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table_name,),
    ).fetchone()
    return row is not None


def _is_subagent_active(status: str | None, completed_at: str | None) -> bool:
    st = (status or "").strip().lower()
    if st in ACTIVE_STATUSES:
        return True
    if st in TERMINAL_STATUSES:
        return False
    return not bool((completed_at or "").strip())


def probe_gemproxy_ready(url: str | None = None, timeout: float = 2.0, *, cfg: KitConfig | None = None) -> dict[str, Any]:
    c = cfg or load_config()
    target = _health_url(url if url is not None else c.gemproxy_url)
    if not target:
        return {"passed": False, "url": "", "error": "gemproxy_url_not_configured"}
    req = urllib.request.Request(target, method="GET")
    try:
        with _NO_PROXY_OPENER.open(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            parsed: Any = None
            try:
                parsed = json.loads(body)
            except json.JSONDecodeError:
                parsed = None
            svc_status = parsed.get("status") if isinstance(parsed, dict) else None
            ready = resp.status == 200 and svc_status == "ready"
            return {
                "passed": ready,
                "url": target,
                "http_status": resp.status,
                "service_status": svc_status,
            }
    except urllib.error.HTTPError as exc:
        return {"passed": False, "url": target, "http_status": exc.code, "error": f"HTTP {exc.code}"}
    except Exception as exc:
        return {"passed": False, "url": target, "error": str(exc)}


def _parse_json_obj(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        val = json.loads(raw)
        return val if isinstance(val, dict) else {}
    except json.JSONDecodeError:
        return {}


def _load_unified_threads(conn: sqlite3.Connection, thread_id: str | None = None) -> list[dict[str, Any]]:
    """Load threads from orchestration_v2_projection_threads and/or projection_threads joined with projection_projects."""
    projects: dict[str, dict[str, Any]] = {}
    if _table_exists(conn, "projection_projects"):
        for p in conn.execute("SELECT project_id, title, workspace_root, deleted_at FROM projection_projects").fetchall():
            projects[p["project_id"]] = dict(p)

    merged: dict[str, dict[str, Any]] = {}
    if _table_exists(conn, "projection_threads"):
        sql = (
            "SELECT thread_id, project_id, title, branch, worktree_path, pinned_at, archived_at, "
            "settled_at, deleted_at, auto_settle_disabled_at, updated_at FROM projection_threads"
        )
        params: tuple[Any, ...] = ()
        if thread_id is not None:
            sql += " WHERE thread_id = ?"
            params = (thread_id,)
        for r in conn.execute(sql, params).fetchall():
            merged[r["thread_id"]] = dict(r)

    if _table_exists(conn, "orchestration_v2_projection_threads"):
        sql = (
            "SELECT thread_id, project_id, title, archived_at, deleted_at, updated_at, payload_json "
            "FROM orchestration_v2_projection_threads"
        )
        params = ()
        if thread_id is not None:
            sql += " WHERE thread_id = ?"
            params = (thread_id,)
        for r in conn.execute(sql, params).fetchall():
            payload = _parse_json_obj(r["payload_json"])
            prev = merged.get(r["thread_id"], {})
            merged[r["thread_id"]] = {
                "thread_id": r["thread_id"],
                "project_id": r["project_id"],
                "title": r["title"],
                "branch": payload.get("branch") if "branch" in payload else prev.get("branch"),
                "worktree_path": payload.get("worktreePath") if "worktreePath" in payload else prev.get("worktree_path"),
                "pinned_at": payload.get("pinnedAt") or prev.get("pinned_at"),
                "archived_at": r["archived_at"] or payload.get("archivedAt") or prev.get("archived_at"),
                "settled_at": payload.get("settledAt") or prev.get("settled_at"),
                "deleted_at": r["deleted_at"] or payload.get("deletedAt") or prev.get("deleted_at"),
                "auto_settle_disabled_at": payload.get("autoSettleDisabledAt") or prev.get("auto_settle_disabled_at"),
                "updated_at": r["updated_at"] or prev.get("updated_at"),
            }

    out: list[dict[str, Any]] = []
    for item in merged.values():
        proj = projects.get(item["project_id"])
        item["project_title"] = proj["title"] if proj else None
        item["workspace_root"] = proj["workspace_root"] if proj else None
        item["project_deleted_at"] = proj["deleted_at"] if proj else None
        out.append(item)
    out.sort(key=lambda x: str(x.get("updated_at") or ""), reverse=True)
    return out


def get_fleet(
    db_path: Path | None = None,
    *,
    include_archived: bool = False,
    include_settled: bool = False,
    project_filter: str | None = None,
    cfg: KitConfig | None = None,
) -> dict[str, Any]:
    c = cfg or load_config()
    resolved_db = Path(db_path) if db_path is not None else c.t3_state_db
    conn = _open_readonly_db(resolved_db)
    try:
        has_runs = _table_exists(conn, "orchestration_v2_projection_runs")
        has_subs = _table_exists(conn, "orchestration_v2_projection_subagents")

        latest_runs: dict[str, dict[str, Any]] = {}
        if has_runs:
            run_rows = conn.execute(
                """
                SELECT r.run_id, r.thread_id, r.ordinal, r.provider, r.status, r.requested_at, r.completed_at
                FROM orchestration_v2_projection_runs r
                INNER JOIN (
                    SELECT thread_id, MAX(ordinal) AS max_ord
                    FROM orchestration_v2_projection_runs
                    GROUP BY thread_id
                ) m ON r.thread_id = m.thread_id AND r.ordinal = m.max_ord
                """
            ).fetchall()
            for r in run_rows:
                latest_runs[r["thread_id"]] = dict(r)

        running_subs: dict[str, int] = {}
        if has_subs:
            sub_rows = conn.execute(
                "SELECT thread_id, status, completed_at FROM orchestration_v2_projection_subagents"
            ).fetchall()
            for s in sub_rows:
                if _is_subagent_active(s["status"], s["completed_at"]):
                    tid = s["thread_id"]
                    running_subs[tid] = running_subs.get(tid, 0) + 1

        rows = [
            r
            for r in _load_unified_threads(conn)
            if not r.get("deleted_at") and not r.get("project_deleted_at")
        ]

        threads: list[dict[str, Any]] = []
        project_ids: set[str] = set()
        pf = (project_filter or "").strip().lower()
        for row in rows:
            if not include_archived and row["archived_at"]:
                continue
            if not include_settled and row["settled_at"]:
                continue
            if pf:
                pid_l = (row["project_id"] or "").lower()
                pt_l = (row["project_title"] or "").lower()
                if pf not in pid_l and pf not in pt_l:
                    continue
            tid = row["thread_id"]
            lrun = latest_runs.get(tid)
            rsub = running_subs.get(tid, 0)
            project_ids.add(row["project_id"])
            threads.append({
                "thread_id": tid,
                "title": row["title"],
                "project_id": row["project_id"],
                "project_title": row["project_title"],
                "workspace_root": row["workspace_root"],
                "branch": row["branch"],
                "worktree_path": row["worktree_path"],
                "pinned": bool(row["pinned_at"]),
                "archived": bool(row["archived_at"]),
                "settled": bool(row["settled_at"]),
                "auto_settle_disabled": bool(row["auto_settle_disabled_at"]),
                "updated_at": row["updated_at"],
                "latest_run": lrun,
                "running_subagents": rsub,
            })

        active_runs = sum(
            1
            for t in threads
            if t["latest_run"]
            and (
                (t["latest_run"].get("status") or "").lower() in ACTIVE_STATUSES
                or not t["latest_run"].get("completed_at")
            )
        )
        return {
            "ok": True,
            "db_path": str(resolved_db),
            "summary": {
                "projects": len(project_ids),
                "threads": len(threads),
                "active_runs": active_runs,
                "running_subagents": sum(t["running_subagents"] for t in threads),
                "pinned": sum(1 for t in threads if t["pinned"]),
                "settled": sum(1 for t in threads if t["settled"]),
            },
            "threads": threads,
        }
    finally:
        conn.close()


def get_schedules(
    db_path: Path | None = None,
    *,
    enabled_only: bool = False,
    cfg: KitConfig | None = None,
) -> dict[str, Any]:
    c = cfg or load_config()
    resolved_db = Path(db_path) if db_path is not None else c.t3_state_db
    conn = _open_readonly_db(resolved_db)
    try:
        if not _table_exists(conn, "scheduled_tasks"):
            return {
                "ok": True,
                "db_path": str(resolved_db),
                "summary": {"total": 0, "enabled": 0, "disabled": 0},
                "tasks": [],
            }
        has_projects = _table_exists(conn, "projection_projects")
        if has_projects:
            sql = (
                "SELECT s.task_id, s.title, s.enabled, s.schedule_json, s.project_id, "
                "p.title AS project_title, s.thread_id, s.thread_mode, s.runtime_mode, "
                "s.next_run_at, s.last_run_at, s.last_run_status, s.last_run_error, s.run_count "
                "FROM scheduled_tasks s "
                "LEFT JOIN projection_projects p ON p.project_id = s.project_id "
                "ORDER BY s.enabled DESC, s.next_run_at ASC, s.title ASC"
            )
        else:
            sql = (
                "SELECT task_id, title, enabled, schedule_json, project_id, NULL AS project_title, "
                "thread_id, thread_mode, runtime_mode, next_run_at, last_run_at, "
                "last_run_status, last_run_error, run_count "
                "FROM scheduled_tasks ORDER BY enabled DESC, next_run_at ASC, title ASC"
            )
        rows = conn.execute(sql).fetchall()
        tasks: list[dict[str, Any]] = []
        for r in rows:
            enabled = bool(r["enabled"])
            if enabled_only and not enabled:
                continue
            try:
                sched = json.loads(r["schedule_json"]) if r["schedule_json"] else None
            except json.JSONDecodeError:
                sched = r["schedule_json"]
            tasks.append({
                "task_id": r["task_id"],
                "title": r["title"],
                "enabled": enabled,
                "schedule": sched,
                "project_id": r["project_id"],
                "project_title": r["project_title"],
                "thread_id": r["thread_id"],
                "thread_mode": r["thread_mode"],
                "runtime_mode": r["runtime_mode"],
                "next_run_at": r["next_run_at"],
                "last_run_at": r["last_run_at"],
                "last_run_status": r["last_run_status"],
                "last_run_error": r["last_run_error"],
                "run_count": r["run_count"],
            })
        enabled_cnt = sum(1 for t in tasks if t["enabled"])
        return {
            "ok": True,
            "db_path": str(resolved_db),
            "summary": {
                "total": len(tasks),
                "enabled": enabled_cnt,
                "disabled": len(tasks) - enabled_cnt,
            },
            "tasks": tasks,
        }
    finally:
        conn.close()


def check_settle(
    thread_id: str,
    db_path: Path | None = None,
    gemproxy_url: str | None = None,
    *,
    protected_patterns: Sequence[str] | None = None,
    cfg: KitConfig | None = None,
) -> dict[str, Any]:
    c = cfg or load_config()
    tid = (thread_id or "").strip()
    if not tid:
        raise FleetCtlError("thread_id must be non-empty.")
    resolved_db = Path(db_path) if db_path is not None else c.t3_state_db
    patterns = protected_patterns if protected_patterns is not None else c.protected_title_patterns
    protected_re = _build_protected_regex(patterns)

    conn = _open_readonly_db(resolved_db)
    try:
        matches = _load_unified_threads(conn, thread_id=tid)
        trow = matches[0] if matches else None

        blockers: list[str] = []
        thread_found = bool(trow and not trow.get("deleted_at"))
        if not thread_found:
            blockers.append(f"Thread {tid!r} not found or deleted.")

        latest_run: dict[str, Any] | None = None
        if _table_exists(conn, "orchestration_v2_projection_runs"):
            rrow = conn.execute(
                """
                SELECT run_id, ordinal, provider, status, requested_at, completed_at
                FROM orchestration_v2_projection_runs
                WHERE thread_id = ?
                ORDER BY ordinal DESC
                LIMIT 1
                """,
                (tid,),
            ).fetchone()
            if rrow:
                latest_run = dict(rrow)

        subagent_state: dict[str, Any] | None = None
        subagent_any_active = False
        if tid.startswith("thread:subagent:") and _table_exists(conn, "orchestration_v2_projection_subagents"):
            sub_cols = {
                r[1] for r in conn.execute("PRAGMA table_info(orchestration_v2_projection_subagents)").fetchall()
            }
            if "child_thread_id" in sub_cols:
                order_expr = "updated_at DESC, rowid DESC" if "updated_at" in sub_cols else "rowid DESC"
                select_cols = [
                    col
                    for col in (
                        "subagent_id",
                        "thread_id",
                        "child_thread_id",
                        "origin",
                        "provider",
                        "status",
                        "started_at",
                        "completed_at",
                        "updated_at",
                    )
                    if col in sub_cols
                ]
                s_self_rows = conn.execute(
                    f"SELECT {', '.join(select_cols)} FROM orchestration_v2_projection_subagents "
                    f"WHERE child_thread_id = ? ORDER BY {order_expr}",
                    (tid,),
                ).fetchall()
                if s_self_rows:
                    subagent_state = dict(s_self_rows[0])
                    subagent_any_active = any(
                        _is_subagent_active(r["status"], r["completed_at"]) for r in s_self_rows
                    )

        if latest_run is not None:
            completed_ok = bool(
                (latest_run.get("completed_at") or "").strip()
                and (latest_run.get("status") or "").strip().lower() not in ACTIVE_STATUSES
                and not subagent_any_active
            )
        elif subagent_state is not None:
            completed_ok = bool(
                not subagent_any_active
                and (subagent_state.get("completed_at") or "").strip()
                and (subagent_state.get("status") or "").strip().lower() not in ACTIVE_STATUSES
            )
        else:
            completed_ok = False
        if not completed_ok:
            if subagent_state is not None and latest_run is None:
                blockers.append("Native subagent is missing completed_at or still active.")
            else:
                blockers.append("Latest run is missing completed_at or still active.")

        running_subagent_ids: list[str] = []
        if _table_exists(conn, "orchestration_v2_projection_subagents"):
            srows = conn.execute(
                "SELECT subagent_id, status, completed_at FROM orchestration_v2_projection_subagents WHERE thread_id = ?",
                (tid,),
            ).fetchall()
            for s in srows:
                if _is_subagent_active(s["status"], s["completed_at"]):
                    running_subagent_ids.append(s["subagent_id"])
        zero_subs_ok = len(running_subagent_ids) == 0
        if not zero_subs_ok:
            blockers.append(f"{len(running_subagent_ids)} running child subagent(s): {running_subagent_ids}")

        protection_reasons: list[str] = []
        if trow:
            if trow["pinned_at"]:
                protection_reasons.append("pinned")
            if trow["auto_settle_disabled_at"]:
                protection_reasons.append("auto_settle_disabled")
            if protected_re is not None:
                for label, val in (("thread_title", trow.get("title")), ("project_title", trow.get("project_title"))):
                    m = protected_re.search(val or "")
                    if m:
                        protection_reasons.append(f"{label} matches protected pattern '{m.group(0)}'")
        not_protected_ok = len(protection_reasons) == 0
        if not not_protected_ok:
            blockers.append("Thread is protected: " + ", ".join(protection_reasons))
    finally:
        conn.close()

    target_gp = gemproxy_url if gemproxy_url is not None else c.gemproxy_url
    gemproxy = probe_gemproxy_ready(target_gp, cfg=c)
    if not gemproxy["passed"]:
        blockers.append(f"gemproxy not ready at {gemproxy['url']}: {gemproxy.get('service_status') or gemproxy.get('error')}")

    latest_run_check: dict[str, Any] = {"passed": completed_ok, "latest_run": latest_run}
    if subagent_state is not None:
        latest_run_check["subagent"] = subagent_state

    safe = len(blockers) == 0
    return {
        "ok": safe,
        "safe_to_settle": safe,
        "thread_id": tid,
        "checks": {
            "thread_found": {"passed": thread_found},
            "latest_run_completed": latest_run_check,
            "zero_running_subagents": {"passed": zero_subs_ok, "running_subagents": running_subagent_ids},
            "not_protected": {"passed": not_protected_ok, "reasons": protection_reasons},
            "gemproxy_ready": gemproxy,
        },
        "blockers": blockers,
    }


def send_notify(
    *,
    title: str,
    message: str,
    priority: str = "default",
    tags: str | None = None,
    ntfy_url: str | None = None,
    timeout: float = 5.0,
    cfg: KitConfig | None = None,
) -> dict[str, Any]:
    c = cfg or load_config()
    target_url = (ntfy_url if ntfy_url is not None else c.ntfy_url).strip()
    if not target_url:
        raise FleetCtlError("ntfy_url is not configured; set [notifications].ntfy_url or pass --ntfy-url.")
    prio = (priority or "default").strip().lower()
    if prio not in VALID_PRIORITIES:
        raise FleetCtlError(f"Unsupported priority {priority!r}; expected one of {VALID_PRIORITIES}")
    headers: dict[str, str] = {
        "Title": title,
        "Priority": prio,
        "Content-Type": "text/plain; charset=utf-8",
    }
    if tags:
        headers["Tags"] = tags
    req = urllib.request.Request(
        target_url,
        data=message.encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with _NO_PROXY_OPENER.open(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                parsed: Any = json.loads(raw) if raw.strip() else {}
            except json.JSONDecodeError:
                parsed = raw
            return {
                "ok": 200 <= resp.status < 300,
                "url": target_url,
                "http_status": resp.status,
                "title": title,
                "priority": prio,
                "response": parsed,
            }
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise FleetCtlError(f"ntfy POST {target_url} failed with HTTP {exc.code}: {body[:200]}") from exc
    except Exception as exc:
        raise FleetCtlError(f"ntfy POST {target_url} failed: {exc}") from exc


def build_parser(cfg: KitConfig | None = None) -> argparse.ArgumentParser:
    c = cfg or load_config()
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", default=argparse.SUPPRESS, help="Optional path to config.toml")
    common.add_argument("--json", dest="as_json", action="store_true", default=argparse.SUPPRESS, help="Emit JSON output")
    common.add_argument("--db", default=argparse.SUPPRESS, help=f"Read-only statev2.sqlite path (default: {c.t3_state_db})")
    common.add_argument("--gemproxy-url", default=argparse.SUPPRESS, help=f"gemproxy health URL (default: {_health_url(c.gemproxy_url)})")
    common.add_argument("--ntfy-url", default=argparse.SUPPRESS, help="ntfy topic URL override")

    parser = argparse.ArgumentParser(prog="fleet_ctl.py", description="Always-On T3 fleet and notify CLI", parents=[common])
    sub = parser.add_subparsers(dest="command", required=True)

    p_fleet = sub.add_parser("fleet", parents=[common], help="Read-only SQLite join of projects, threads, and latest runs")
    p_fleet.add_argument("--include-archived", action="store_true", help="Include archived threads")
    p_fleet.add_argument("--include-settled", action="store_true", help="Include settled threads")
    p_fleet.add_argument("--project", default=None, help="Filter by project id or title substring")

    p_sched = sub.add_parser("schedules", parents=[common], help="Summarize scheduled_tasks from statev2.sqlite")
    p_sched.add_argument("--enabled-only", action="store_true", help="Show only enabled schedules")

    p_settle = sub.add_parser("check-settle", parents=[common], help="Verify safe-to-settle invariants for a thread")
    p_settle.add_argument("thread_id", help="T3 thread_id to check")

    p_notify = sub.add_parser("notify", parents=[common], help="POST notification to configured ntfy URL")
    p_notify.add_argument("--title", required=True, help="Notification title")
    p_notify.add_argument("--message", required=True, help="Notification message body")
    p_notify.add_argument("--priority", default="default", choices=list(VALID_PRIORITIES), help="ntfy priority")
    p_notify.add_argument("--tags", default=None, help="Optional comma-separated ntfy tags")
    return parser


def _print_result(data: dict[str, Any], as_json: bool) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    if as_json:
        print(json.dumps(data, indent=2, ensure_ascii=True))
        return
    for k, v in data.items():
        if isinstance(v, (dict, list)):
            print(f"{k}: {json.dumps(v, ensure_ascii=True)}")
        else:
            print(f"{k}: {v}")


def main(argv: Sequence[str] | None = None, *, cfg: KitConfig | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    cfg_arg: str | None = None
    for idx, tok in enumerate(raw_argv):
        if tok == "--":
            break
        if tok == "--config" and idx + 1 < len(raw_argv):
            cfg_arg = raw_argv[idx + 1]
            break
        if tok.startswith("--config="):
            cfg_arg = tok.split("=", 1)[1]
            break
    resolved_cfg = cfg if cfg is not None else load_config(cfg_arg)
    parser = build_parser(resolved_cfg)
    args = parser.parse_args(raw_argv)
    cfg = resolved_cfg
    as_json = bool(getattr(args, "as_json", False))
    db_path = Path(getattr(args, "db", str(cfg.t3_state_db)))
    gemproxy_url = getattr(args, "gemproxy_url", cfg.gemproxy_url)
    ntfy_url = getattr(args, "ntfy_url", cfg.ntfy_url)

    try:
        if args.command == "fleet":
            result = get_fleet(
                db_path,
                include_archived=args.include_archived,
                include_settled=args.include_settled,
                project_filter=args.project,
                cfg=cfg,
            )
        elif args.command == "schedules":
            result = get_schedules(db_path, enabled_only=args.enabled_only, cfg=cfg)
        elif args.command == "check-settle":
            result = check_settle(args.thread_id, db_path=db_path, gemproxy_url=gemproxy_url, cfg=cfg)
        elif args.command == "notify":
            result = send_notify(
                title=args.title,
                message=args.message,
                priority=args.priority,
                tags=args.tags,
                ntfy_url=ntfy_url,
                cfg=cfg,
            )
        else:
            parser.error(f"Unknown command: {args.command}")
            return 2
    except FleetCtlError as exc:
        _print_result({"ok": False, "error": str(exc), "command": args.command}, as_json)
        return 1

    _print_result(result, as_json)
    return 0 if result.get("ok", True) else 2


if __name__ == "__main__":
    raise SystemExit(main())
