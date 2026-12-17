#!/usr/bin/env python3
"""Headless weekly T3 Code update runner for always-on-t3-kit.

Wraps boss_ctl.apply_t3_update so a scheduled task:
- Compares installed T3 version against the latest release.
- Applies the update and restarts the configured T3 server task ONLY when zero active
  T3 threads/subagents are running (fail-closed guard from boss_ctl.py).
- Treats active-thread deferral as a clean exit 0 (not a scheduler error).
- Logs structured JSONL history and latest-status receipts under runtime/.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Sequence

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from control_plane import boss_ctl, fleet_ctl  # noqa: E402
from control_plane.kit_config import KitConfig, load_config  # noqa: E402

CLI_UPDATE_SPECS: tuple[dict[str, Any], ...] = (
    {
        "name": "codex",
        "check_bin": "codex",
        "check_args": ["--version"],
        "update_bin": "codex",
        "update_args": ["update"],
        "command": "codex update",
    },
    {
        "name": "claude",
        "check_bin": "claude",
        "check_args": ["--version"],
        "update_bin": "claude",
        "update_args": ["update"],
        "command": "claude update",
    },
    {
        "name": "opencode",
        "check_bin": "opencode",
        "check_args": ["--version"],
        "update_bin": "npm",
        "update_args": ["install", "-g", "@opencode/cli@latest"],
        "command": "npm install -g @opencode/cli@latest",
    },
)

_CLEAN_OUTCOMES = frozenset({"up_to_date", "applied", "deferred_active_threads"})
_NOTIFY_OUTCOMES = frozenset(
    {"applied", "update_failed", "restart_unverified", "check_error", "blocked_active_check_failed"}
)


def _classify_dry_run(check: dict[str, Any]) -> tuple[str, int]:
    if not check.get("ok"):
        return "check_error", 1
    if not check.get("update_available"):
        return "up_to_date", 0
    if not check.get("active_probe_ok"):
        return "would_block_active_check_failed", 1
    if int(check.get("active_thread_count") or 0) > 0:
        return "would_defer_active_threads", 0
    return "would_apply", 0


def _classify_apply(result: dict[str, Any]) -> tuple[str, int]:
    status = str(result.get("status") or "unknown")
    if status == "blocked_active_threads":
        return "deferred_active_threads", 0
    if status == "up_to_date":
        return "up_to_date", 0
    if status == "applied" and result.get("ok"):
        return "applied", 0
    return status, 1


def _send_ntfy(title: str, message: str, *, cfg: KitConfig | None = None) -> dict[str, Any]:
    c = cfg or load_config()
    if not c.ntfy_url:
        return {"sent": False, "error": "ntfy_url_not_configured"}
    try:
        res = fleet_ctl.send_notify(title=title, message=message, ntfy_url=c.ntfy_url, cfg=c)
        return {"sent": bool(res.get("ok")), "http_status": res.get("http_status")}
    except Exception as exc:
        return {"sent": False, "error": str(exc)}


def _write_receipt(summary: dict[str, Any], log_file: Path, status_file: Path) -> None:
    log_file.parent.mkdir(parents=True, exist_ok=True)
    status_file.parent.mkdir(parents=True, exist_ok=True)
    with log_file.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(summary, separators=(",", ":")) + "\n")
    status_file.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")


def _clip_text(text: str | None, limit: int = 240) -> str:
    cleaned = " ".join((text or "").strip().split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 3] + "..."


def _resolve_cli_bin(name: str, which_fn: Callable[[str], str | None] = shutil.which) -> str | None:
    if os.name == "nt" and name.lower() == "npm":
        found = which_fn("npm.cmd")
        if found:
            return found
    found = which_fn(name)
    if os.name == "nt" and found and found.lower().endswith(".ps1"):
        cmd_cand = which_fn(f"{name}.cmd")
        if cmd_cand:
            return cmd_cand
    return found


def _run_cli_updates(
    *,
    dry_run: bool,
    which_fn: Callable[[str], str | None] = shutil.which,
    run_fn: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    timeout_sec: float = 180.0,
) -> dict[str, dict[str, Any]]:
    results: dict[str, dict[str, Any]] = {}
    for spec in CLI_UPDATE_SPECS:
        name = spec["name"]
        check_path = _resolve_cli_bin(spec["check_bin"], which_fn)
        update_path = _resolve_cli_bin(spec["update_bin"], which_fn)
        entry: dict[str, Any] = {
            "command": spec["command"],
            "installed": bool(check_path),
            "path": check_path,
        }
        if spec["update_bin"] != spec["check_bin"]:
            entry["updater_path"] = update_path

        if dry_run:
            if check_path:
                try:
                    proc = run_fn(
                        [check_path, *spec["check_args"]],
                        capture_output=True,
                        text=True,
                        timeout=15.0,
                        check=False,
                    )
                    entry["version"] = _clip_text(proc.stdout or proc.stderr, 120)
                except Exception as exc:
                    entry["version"] = f"check_error: {exc}"
            if not update_path:
                entry["status"] = "missing_updater"
                entry["ok"] = False
            elif not check_path:
                entry["status"] = "would_install"
                entry["ok"] = True
            else:
                entry["status"] = "would_update"
                entry["ok"] = True
            results[name] = entry
            continue

        if not update_path:
            entry["status"] = "missing_updater"
            entry["ok"] = False
            entry["returncode"] = None
            entry["error"] = f"{spec['update_bin']} not found on PATH"
            results[name] = entry
            continue

        try:
            proc = run_fn(
                [update_path, *spec["update_args"]],
                capture_output=True,
                text=True,
                timeout=timeout_sec,
                check=False,
            )
            entry["returncode"] = proc.returncode
            entry["ok"] = proc.returncode == 0
            entry["status"] = "updated" if proc.returncode == 0 else "failed"
            out = _clip_text(proc.stdout or proc.stderr)
            if out:
                entry["output"] = out
            if proc.returncode != 0 and proc.stderr:
                entry["error"] = _clip_text(proc.stderr)
        except subprocess.TimeoutExpired:
            entry["returncode"] = None
            entry["ok"] = False
            entry["status"] = "timeout"
            entry["error"] = f"timed out after {int(timeout_sec)}s"
        except Exception as exc:
            entry["returncode"] = None
            entry["ok"] = False
            entry["status"] = "error"
            entry["error"] = _clip_text(str(exc))
        results[name] = entry
    return results


def run_weekly_update(
    *,
    dry_run: bool = False,
    channel: str = "stable",
    log_file: Path | None = None,
    status_file: Path | None = None,
    notify: bool = False,
    apply_fn: Callable[..., dict[str, Any]] = boss_ctl.apply_t3_update,
    notify_fn: Callable[[str, str], dict[str, Any]] | None = None,
    cli_update_fn: Callable[..., dict[str, dict[str, Any]]] = _run_cli_updates,
    cfg: KitConfig | None = None,
) -> tuple[dict[str, Any], int]:
    c = cfg or load_config()
    target_log = log_file or (c.runtime_dir / "t3_weekly_update.jsonl")
    target_status = status_file or (c.runtime_dir / "t3_weekly_update_status.json")
    raw = apply_fn(apply=(not dry_run), channel=channel, cfg=c)
    if dry_run:
        outcome, exit_code = _classify_dry_run(raw)
    else:
        outcome, exit_code = _classify_apply(raw)

    if (
        raw.get("status") == "blocked_active_threads"
        or outcome in ("deferred_active_threads", "would_defer_active_threads", "blocked_active_check_failed", "would_block_active_check_failed")
    ):
        cli_updates: dict[str, dict[str, Any]] = {}
    else:
        cli_updates = cli_update_fn(dry_run=dry_run)

    summary: dict[str, Any] = {
        "timestamp": raw.get("timestamp") or boss_ctl.utc_now_iso(),
        "dry_run": bool(dry_run),
        "channel": channel,
        "outcome": outcome,
        "raw_status": raw.get("status"),
        "installed_version": raw.get("installed_version"),
        "latest_version": raw.get("latest_version"),
        "update_available": bool(raw.get("update_available")),
        "active_probe_ok": bool(raw.get("active_probe_ok")),
        "active_thread_count": raw.get("active_thread_count"),
        "running_subagents": raw.get("running_subagents", 0),
        "safe_to_apply": bool(raw.get("safe_to_apply")),
        "applied": bool(raw.get("applied", False)),
        "refused": bool(raw.get("refused", False)),
        "new_version": raw.get("new_version"),
        "t3_reachable_after": raw.get("t3_reachable_after"),
        "runner": raw.get("runner"),
        "reason": raw.get("reason") or "",
        "error": raw.get("error") or "",
        "cli_updates": cli_updates,
        "exit_code": exit_code,
    }

    if not dry_run:
        _write_receipt(summary, log_file=target_log, status_file=target_status)
        if notify and outcome in _NOTIFY_OUTCOMES:
            msg = (
                f"T3 weekly update outcome={outcome} "
                f"(installed={summary['installed_version']}, "
                f"latest={summary['latest_version']}, "
                f"new={summary['new_version'] or 'n/a'})"
            )
            if summary["error"]:
                msg += f" error={summary['error'][:160]}"
            sender = notify_fn if notify_fn is not None else (lambda t, m: _send_ntfy(t, m, cfg=c))
            summary["notification"] = sender("T3 Code Weekly Update", msg)

    return summary, exit_code


def build_parser(cfg: KitConfig | None = None) -> argparse.ArgumentParser:
    c = cfg or load_config()
    parser = argparse.ArgumentParser(
        prog="t3_weekly_update.py",
        description="Weekly T3 Code update check/apply wrapper for scheduled tasks.",
    )
    parser.add_argument("--config", type=Path, default=None, help="Path to config.toml.")
    parser.add_argument("--dry-run", action="store_true", help="Check version and idle guard without applying or writing runtime logs.")
    parser.add_argument("--apply", action="store_true", help="Run check and apply only when zero active T3 threads/subagents are running (default).")
    parser.add_argument("--channel", default="stable", choices=["stable", "nightly", "preview"])
    parser.add_argument("--log-file", type=Path, default=c.runtime_dir / "t3_weekly_update.jsonl")
    parser.add_argument("--status-file", type=Path, default=c.runtime_dir / "t3_weekly_update_status.json")
    parser.add_argument("--notify", action="store_true", help="Send ntfy alert on applied update or error.")
    parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    return parser


def _extract_config_arg(argv_list: Sequence[str]) -> str | None:
    i = 0
    while i < len(argv_list):
        tok = argv_list[i]
        if tok == "--":
            break
        if tok == "--config" and i + 1 < len(argv_list):
            return argv_list[i + 1]
        if tok.startswith("--config="):
            return tok.split("=", 1)[1]
        i += 1
    return None


def main(argv: Sequence[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    cfg = load_config(_extract_config_arg(raw_argv))
    args = build_parser(cfg).parse_args(raw_argv)
    summary, exit_code = run_weekly_update(
        dry_run=bool(args.dry_run),
        channel=args.channel,
        log_file=args.log_file,
        status_file=args.status_file,
        notify=bool(args.notify),
        cfg=cfg,
    )
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print(
            f"T3 Weekly Update ({'dry-run' if summary['dry_run'] else 'scheduled'}): "
            f"{summary['outcome']} | installed={summary['installed_version']} "
            f"latest={summary['latest_version']} active={summary['active_thread_count']}"
        )
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
