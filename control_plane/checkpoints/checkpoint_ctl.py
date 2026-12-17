#!/usr/bin/env python3
"""Shadow-git undo snapshots, Letta memory_blocks, and crash-reconciling task_runs."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from control_plane.kit_config import KitConfig, load_config  # noqa: E402

SHADOW_EXCLUDES = (
    ".git/",
    "runtime/",
    ".env",
    ".env.*",
    "*.age",
    "*.dpapi",
    "*.key",
    "*.pem",
    "*.kdbx",
    "*cookie*",
    "*secret*",
    "*token*",
    "__pycache__/",
    ".venv/",
    "node_modules/",
)


def _default_blocks(cfg: KitConfig | None = None) -> tuple[tuple[str, str, int], ...]:
    c = cfg or load_config()
    return (
        ("persona", f"Always-On T3 supervisor on {c.host_name}. Direct dispatcher; zero blocking in main thread.", 2000),
        ("human", f"{c.operator_name} ({c.operator_handle}). Plain grounded voice; pick best option and execute.", 2000),
        ("active_context", f"Always-on T3 host ({c.host_name}) running in {c.mode} mode.", 2000),
    )


class CheckpointError(RuntimeError):
    """Raised on validation or shadow-git/SQLite operation errors."""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _check_int_range(val: Any, flag: str, lo: int, hi: int) -> int:
    if isinstance(val, bool) or not isinstance(val, int) or val < lo or val > hi:
        raise CheckpointError(f"{flag} must be an integer in {lo}..{hi}, got {val!r}")
    return val


def connect_db(db_path: Path | None = None, *, cfg: KitConfig | None = None) -> sqlite3.Connection:
    c = cfg or load_config()
    resolved = Path(db_path) if db_path is not None else c.boss_db_path
    resolved.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(resolved), timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS memory_blocks (
            label TEXT PRIMARY KEY,
            value TEXT NOT NULL DEFAULT '',
            char_limit INTEGER NOT NULL DEFAULT 2000,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS task_runs (
            run_id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            worker_ref TEXT NOT NULL DEFAULT '',
            pid INTEGER,
            status TEXT NOT NULL DEFAULT 'running',
            started_at_epoch REAL NOT NULL,
            heartbeat_at_epoch REAL NOT NULL,
            updated_at TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS shadow_checkpoints (
            checkpoint_id TEXT PRIMARY KEY,
            workspace_path TEXT NOT NULL,
            commit_sha TEXT NOT NULL,
            label TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        """
    )
    now = utc_now_iso()
    for label, default_val, limit_chars in _default_blocks(c):
        conn.execute(
            "INSERT OR IGNORE INTO memory_blocks (label, value, char_limit, updated_at) VALUES (?, ?, ?, ?)",
            (label, default_val, limit_chars, now),
        )
    conn.commit()
    return conn


def _shadow_git_dir(workspace: Path, shadow_root: Path) -> Path:
    norm = str(workspace.resolve()).replace("\\", "/").lower()
    digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]
    return shadow_root / f"{workspace.resolve().name}-{digest}.git"


def _run_shadow_git(
    git_dir: Path,
    work_tree: Path,
    args: list[str],
    *,
    host_name: str | None = None,
) -> subprocess.CompletedProcess[str]:
    host = (host_name or load_config().host_name or "local-host").strip().lower()
    env = os.environ.copy()
    env["GIT_DIR"] = str(git_dir)
    env["GIT_WORK_TREE"] = str(work_tree)
    env["GIT_AUTHOR_NAME"] = "AlwaysOnT3 Shadow"
    env["GIT_AUTHOR_EMAIL"] = f"shadow@{host}.local"
    env["GIT_COMMITTER_NAME"] = "AlwaysOnT3 Shadow"
    env["GIT_COMMITTER_EMAIL"] = f"shadow@{host}.local"
    return subprocess.run(
        ["git", *args],
        env=env,
        cwd=str(work_tree),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=30,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _ensure_shadow_repo(workspace: Path, shadow_root: Path) -> Path:
    if not workspace.is_dir():
        raise CheckpointError(f"Workspace directory does not exist: {workspace}")
    git_dir = _shadow_git_dir(workspace, shadow_root)
    if not (git_dir / "HEAD").exists():
        git_dir.parent.mkdir(parents=True, exist_ok=True)
        init = subprocess.run(
            ["git", "init", "--bare", str(git_dir)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if init.returncode != 0:
            raise CheckpointError(f"Shadow git init failed: {init.stderr.strip()}")
        _run_shadow_git(git_dir, workspace, ["config", "core.autocrlf", "false"])
    excl = git_dir / "info" / "exclude"
    excl.parent.mkdir(parents=True, exist_ok=True)
    excl.write_text("\n".join(SHADOW_EXCLUDES) + "\n", encoding="utf-8")
    return git_dir


def checkpoint_save(conn: sqlite3.Connection, workspace: Path, shadow_root: Path, label: str) -> dict[str, Any]:
    clean_label = (label or "snapshot").strip() or "snapshot"
    ws = workspace.resolve()
    git_dir = _ensure_shadow_repo(ws, shadow_root)
    add_res = _run_shadow_git(git_dir, ws, ["add", "-A"])
    if add_res.returncode != 0:
        raise CheckpointError(f"Shadow git add failed: {add_res.stderr.strip()}")
    commit_res = _run_shadow_git(git_dir, ws, ["commit", "--allow-empty", "-m", clean_label])
    if commit_res.returncode != 0:
        raise CheckpointError(f"Shadow git commit failed: {commit_res.stderr.strip()}")
    rev = _run_shadow_git(git_dir, ws, ["rev-parse", "HEAD"])
    if rev.returncode != 0:
        raise CheckpointError(f"Shadow git rev-parse failed: {rev.stderr.strip()}")
    sha = rev.stdout.strip()
    cp_id = f"cp-{sha[:12]}"
    now = utc_now_iso()
    conn.execute(
        "INSERT OR REPLACE INTO shadow_checkpoints (checkpoint_id, workspace_path, commit_sha, label, created_at) VALUES (?, ?, ?, ?, ?)",
        (cp_id, str(ws), sha, clean_label, now),
    )
    conn.commit()
    return {"ok": True, "checkpoint_id": cp_id, "commit_sha": sha, "workspace": str(ws), "label": clean_label, "created_at": now}


def checkpoint_list(conn: sqlite3.Connection, workspace: Path | None, limit: int = 20) -> dict[str, Any]:
    _check_int_range(limit, "--limit", 1, 10000)
    if workspace is not None:
        rows = conn.execute(
            "SELECT * FROM shadow_checkpoints WHERE workspace_path = ? ORDER BY created_at DESC, rowid DESC LIMIT ?",
            (str(workspace.resolve()), limit),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM shadow_checkpoints ORDER BY created_at DESC, rowid DESC LIMIT ?",
            (limit,),
        ).fetchall()
    items = [dict(r) for r in rows]
    return {"ok": True, "count": len(items), "checkpoints": items}


def _resolve_ref(conn: sqlite3.Connection, workspace: Path, ref: str | None) -> str:
    ws = str(workspace.resolve())
    if ref:
        row = conn.execute(
            "SELECT commit_sha FROM shadow_checkpoints WHERE (checkpoint_id = ? OR commit_sha LIKE ?) AND workspace_path = ?",
            (ref, f"{ref}%", ws),
        ).fetchone()
        return str(row["commit_sha"]) if row else ref
    row = conn.execute(
        "SELECT commit_sha FROM shadow_checkpoints WHERE workspace_path = ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (ws,),
    ).fetchone()
    if not row:
        raise CheckpointError(f"No checkpoints recorded for {ws}")
    return str(row["commit_sha"])


def checkpoint_diff(conn: sqlite3.Connection, workspace: Path, shadow_root: Path, ref: str | None) -> dict[str, Any]:
    ws = workspace.resolve()
    git_dir = _ensure_shadow_repo(ws, shadow_root)
    sha = _resolve_ref(conn, ws, ref)
    res = _run_shadow_git(git_dir, ws, ["diff", sha, "--stat"])
    if res.returncode != 0:
        raise CheckpointError(f"Shadow git diff failed: {res.stderr.strip()}")
    return {"ok": True, "workspace": str(ws), "target_sha": sha, "diff_stat": res.stdout.strip()}


def checkpoint_undo(conn: sqlite3.Connection, workspace: Path, shadow_root: Path, ref: str | None) -> dict[str, Any]:
    ws = workspace.resolve()
    git_dir = _ensure_shadow_repo(ws, shadow_root)
    target_sha = _resolve_ref(conn, ws, ref)
    pre = checkpoint_save(conn, ws, shadow_root, label=f"pre-undo-backup->{target_sha[:8]}")
    co = _run_shadow_git(git_dir, ws, ["checkout", target_sha, "--", "."])
    if co.returncode != 0:
        raise CheckpointError(f"Shadow git undo failed: {co.stderr.strip()}")
    return {"ok": True, "restored_sha": target_sha, "backup_checkpoint_id": pre["checkpoint_id"], "workspace": str(ws)}


def block_list(conn: sqlite3.Connection) -> dict[str, Any]:
    rows = [dict(r) for r in conn.execute("SELECT * FROM memory_blocks ORDER BY label ASC").fetchall()]
    return {"ok": True, "count": len(rows), "blocks": rows}


def block_set(conn: sqlite3.Connection, label: str, value: str, char_limit: int = 2000) -> dict[str, Any]:
    clean_label = (label or "").strip()
    if not clean_label:
        raise CheckpointError("Block label must be non-empty.")
    _check_int_range(char_limit, "--char-limit", 64, 20000)
    if len(value) > char_limit:
        raise CheckpointError(f"Block {clean_label!r} length {len(value)} exceeds char_limit {char_limit}.")
    now = utc_now_iso()
    conn.execute(
        "INSERT INTO memory_blocks (label, value, char_limit, updated_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(label) DO UPDATE SET value=excluded.value, char_limit=excluded.char_limit, updated_at=excluded.updated_at",
        (clean_label, value, char_limit, now),
    )
    conn.commit()
    return {"ok": True, "label": clean_label, "chars": len(value), "char_limit": char_limit, "updated_at": now}


def block_replace(conn: sqlite3.Connection, label: str, old_text: str, new_text: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM memory_blocks WHERE label = ?", ((label or "").strip(),)).fetchone()
    if not row:
        raise CheckpointError(f"Block {label!r} not found.")
    if not old_text or old_text not in row["value"]:
        raise CheckpointError(f"Target substring not found in block {label!r}.")
    updated = str(row["value"]).replace(old_text, new_text, 1)
    return block_set(conn, str(row["label"]), updated, int(row["char_limit"]))


def task_upsert(
    conn: sqlite3.Connection,
    run_id: str,
    title: str,
    status: str,
    worker_ref: str = "",
    pid: int | None = None,
    notes: str = "",
) -> dict[str, Any]:
    rid = (run_id or "").strip()
    if not rid:
        raise CheckpointError("run_id must be non-empty.")
    if status not in ("running", "completed", "failed", "cancelled", "interrupted_stale"):
        raise CheckpointError(f"Unsupported task status: {status!r}")
    now_ep = time.time()
    now_iso = utc_now_iso()
    existing = conn.execute("SELECT started_at_epoch FROM task_runs WHERE run_id = ?", (rid,)).fetchone()
    started = float(existing["started_at_epoch"]) if existing else now_ep
    conn.execute(
        "INSERT OR REPLACE INTO task_runs (run_id, title, worker_ref, pid, status, started_at_epoch, heartbeat_at_epoch, updated_at, notes) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (rid, title or rid, worker_ref, pid, status, started, now_ep, now_iso, notes),
    )
    conn.commit()
    return {"ok": True, "run_id": rid, "status": status, "updated_at": now_iso}


def task_reconcile(conn: sqlite3.Connection, stale_seconds: int = 900) -> dict[str, Any]:
    _check_int_range(stale_seconds, "--stale-seconds", 1, 604800)
    cutoff = time.time() - stale_seconds
    now_iso = utc_now_iso()
    rows = conn.execute("SELECT * FROM task_runs WHERE status = 'running'").fetchall()
    reconciled: list[str] = []
    for r in rows:
        if float(r["heartbeat_at_epoch"]) < cutoff:
            conn.execute(
                "UPDATE task_runs SET status = 'interrupted_stale', updated_at = ?, notes = ? WHERE run_id = ?",
                (now_iso, f"Reconciled stale after {stale_seconds}s", r["run_id"]),
            )
            reconciled.append(str(r["run_id"]))
    conn.commit()
    return {"ok": True, "reconciled_count": len(reconciled), "reconciled_runs": reconciled}


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", default=argparse.SUPPRESS)
    common.add_argument("--json", dest="as_json", action="store_true", default=argparse.SUPPRESS)
    common.add_argument("--db", default=argparse.SUPPRESS)
    common.add_argument("--shadow-root", default=argparse.SUPPRESS)
    common.add_argument("--repo", default=argparse.SUPPRESS)

    p = argparse.ArgumentParser(prog="checkpoint_ctl.py", parents=[common])
    sub = p.add_subparsers(dest="cmd", required=True)

    s_save = sub.add_parser("save", parents=[common])
    s_save.add_argument("--label", default="snapshot")

    s_list = sub.add_parser("list", parents=[common])
    s_list.add_argument("--all-workspaces", action="store_true")
    s_list.add_argument("--limit", type=int, default=20)

    s_diff = sub.add_parser("diff", parents=[common])
    s_diff.add_argument("ref", nargs="?", default=None)

    s_undo = sub.add_parser("undo", parents=[common])
    s_undo.add_argument("ref", nargs="?", default=None)

    b_p = sub.add_parser("block", parents=[common])
    b_sub = b_p.add_subparsers(dest="block_cmd", required=True)
    b_sub.add_parser("list", parents=[common])
    b_set = b_sub.add_parser("set", parents=[common])
    b_set.add_argument("label")
    b_set.add_argument("--value", required=True)
    b_set.add_argument("--char-limit", type=int, default=2000)
    b_rep = b_sub.add_parser("replace", parents=[common])
    b_rep.add_argument("label")
    b_rep.add_argument("--old", required=True)
    b_rep.add_argument("--new", required=True)

    t_p = sub.add_parser("task", parents=[common])
    t_sub = t_p.add_subparsers(dest="task_cmd", required=True)
    t_st = t_sub.add_parser("start", parents=[common])
    t_st.add_argument("run_id")
    t_st.add_argument("--title", default="")
    t_st.add_argument("--worker-ref", default="")
    t_st.add_argument("--pid", type=int, default=None)
    t_fin = t_sub.add_parser("finish", parents=[common])
    t_fin.add_argument("run_id")
    t_fin.add_argument("--status", default="completed", choices=["completed", "failed", "cancelled"])
    t_fin.add_argument("--notes", default="")
    t_ls = t_sub.add_parser("list", parents=[common])
    t_ls.add_argument("--limit", type=int, default=20)
    t_rec = t_sub.add_parser("reconcile", parents=[common])
    t_rec.add_argument("--stale-seconds", type=int, default=900)
    return p


def main(argv: list[str] | None = None, *, cfg: KitConfig | None = None) -> int:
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
    parser = build_parser()
    args = parser.parse_args(raw_argv)
    cfg = resolved_cfg
    as_json = bool(getattr(args, "as_json", False))
    db_path = Path(getattr(args, "db", str(cfg.boss_db_path)))
    shadow_root = Path(getattr(args, "shadow_root", str(cfg.runtime_dir / "shadow_git")))
    repo_path = Path(getattr(args, "repo", str(cfg.kit_root)))
    conn = connect_db(db_path, cfg=cfg)
    try:
        if args.cmd == "save":
            res = checkpoint_save(conn, repo_path, shadow_root, args.label)
        elif args.cmd == "list":
            ws = None if args.all_workspaces else repo_path
            res = checkpoint_list(conn, ws, limit=args.limit)
        elif args.cmd == "diff":
            res = checkpoint_diff(conn, repo_path, shadow_root, args.ref)
        elif args.cmd == "undo":
            res = checkpoint_undo(conn, repo_path, shadow_root, args.ref)
        elif args.cmd == "block":
            if args.block_cmd == "list":
                res = block_list(conn)
            elif args.block_cmd == "set":
                res = block_set(conn, args.label, args.value, char_limit=args.char_limit)
            else:
                res = block_replace(conn, args.label, args.old, args.new)
        else:
            if args.task_cmd == "start":
                res = task_upsert(conn, args.run_id, args.title or args.run_id, "running", args.worker_ref, args.pid)
            elif args.task_cmd == "finish":
                res = task_upsert(conn, args.run_id, args.run_id, args.status, notes=args.notes)
            elif args.task_cmd == "list":
                _check_int_range(args.limit, "--limit", 1, 10000)
                rows = [dict(r) for r in conn.execute("SELECT * FROM task_runs ORDER BY heartbeat_at_epoch DESC LIMIT ?", (args.limit,)).fetchall()]
                res = {"ok": True, "count": len(rows), "tasks": rows}
            else:
                res = task_reconcile(conn, stale_seconds=args.stale_seconds)
        print(json.dumps(res, indent=2) if as_json else json.dumps(res))
        return 0
    except CheckpointError as exc:
        if as_json:
            print(json.dumps({"ok": False, "error": str(exc), "command": args.cmd}, indent=2))
        else:
            print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
