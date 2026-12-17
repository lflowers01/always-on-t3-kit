"""Host, port, MAX_PATH, pstack precedence, and license preflight gate.

Pure-stdlib implementation for cook_audit.py and Zerg/Relentless-Goal preflight checks.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence


BLOCKING_CODES: frozenset[str] = frozenset(
    {
        "[LOW_DISK_SPACE]",
        "[WINDOWS_MAX_PATH_RISK]",
        "[PSTACK_HOOK_CONFLICT]",
        "[GPL_IN_MIT_STAGE_LEAK]",
        "[PORT_EXHAUSTED]",
    }
)

_HIJACKER_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bpoteto[-_]mode\b", re.IGNORECASE),
    re.compile(r"\bsession[-_]start\b", re.IGNORECASE),
)

_GPL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bGPL-3\.0-only\b", re.IGNORECASE),
    re.compile(r"\bGPL-3\.0-or-later\b", re.IGNORECASE),
    re.compile(r"\bGNU\s+General\s+Public\s+License\b", re.IGNORECASE),
    re.compile(r"\bformal-verify\b.*[\s\S]{0,200}\bGPL-3\.0\b", re.IGNORECASE),
)

_SKILL_SCAN_SKIP_DIRS: frozenset[str] = frozenset(
    {".git", ".hg", ".svn", "__pycache__", "node_modules", ".venv", "venv", ".mypy_cache", ".pytest_cache"}
)
_PREFLIGHT_SKIP_DIRS: frozenset[str] = _SKILL_SCAN_SKIP_DIRS | frozenset(
    {
        "AppData", ".t3", ".gemini", ".claude", ".codex", ".cursor", ".opencode",
        ".config", ".cache", ".local", ".npm", ".pnpm-store", ".cargo", ".rustup",
        "wsl-crashes", "Library", "Downloads", "Music", "Videos", "Pictures", "OneDrive",
        "target", "dist", "build",
    }
)
_PREFLIGHT_BINARY_EXTS: frozenset[str] = frozenset(
    {
        ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf", ".glb", ".zip",
        ".gz", ".tar", ".sqlite", ".sqlite3", ".db", ".pyc", ".pyo", ".exe", ".dll",
        ".so", ".dylib", ".woff", ".woff2", ".ttf", ".otf", ".mp3", ".mp4", ".wav", ".bin",
    }
)


def is_strict_int(value: Any) -> bool:
    """Return True iff value is an int and not a bool."""
    return isinstance(value, int) and not isinstance(value, bool)


def is_strict_number(value: Any) -> bool:
    """Return True iff value is an int or float and not a bool."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _normalize_path_str(path_val: str | os.PathLike[str]) -> str:
    raw = os.fspath(path_val)
    normalized = os.path.normpath(os.path.abspath(raw))
    return normalized


def _default_port_occupied(port: int, host: str = "127.0.0.1", timeout_s: float = 0.02) -> bool:
    """Non-destructively probe whether `host:port` is occupied in <100ms.

    Checks both whether an active listener accepts a TCP connection and whether
    binding a local TCP socket on (host, port) fails with OSError.
    """
    if not is_strict_int(port) or port < 1 or port > 65535:
        raise ValueError(f"Invalid TCP port: {port!r}")

    bounded_timeout = max(0.001, min(float(timeout_s), 0.04))

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as conn_sock:
        conn_sock.settimeout(bounded_timeout)
        connect_rc = conn_sock.connect_ex((host, port))
        if connect_rc == 0:
            return True

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as bind_sock:
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            try:
                bind_sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            except OSError as exc:
                _ = exc
        try:
            bind_sock.bind((host, port))
        except OSError:
            return True

    return False


def preflight_port(
    check_port: int | None,
    fallback_port_range: tuple[int, int] = (8766, 8799),
    host: str = "127.0.0.1",
    timeout_s: float = 0.02,
    port_probe_fn: Callable[[int], Any] | None = None,
) -> dict[str, Any]:
    """Non-destructively check `check_port` and select a fallback port if occupied."""
    t0 = time.perf_counter()
    findings: list[dict[str, Any]] = []
    violations: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    codes: list[str] = []

    if check_port is None:
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return {
            "ok": True,
            "requested_port": None,
            "selected_port": None,
            "port_occupied": False,
            "elapsed_ms": elapsed_ms,
            "findings": findings,
            "violations": violations,
            "warnings": warnings,
            "codes": codes,
        }

    if not is_strict_int(check_port) or check_port < 1 or check_port > 65535:
        raise ValueError(f"check_port must be a valid int in 1..65535 (got {check_port!r})")

    if (
        not isinstance(fallback_port_range, (tuple, list))
        or len(fallback_port_range) != 2
        or not is_strict_int(fallback_port_range[0])
        or not is_strict_int(fallback_port_range[1])
        or fallback_port_range[0] > fallback_port_range[1]
    ):
        raise ValueError(f"Invalid fallback_port_range: {fallback_port_range!r}")

    def _is_occupied(p: int) -> bool:
        if port_probe_fn is None:
            return _default_port_occupied(p, host=host, timeout_s=timeout_s)
        res = port_probe_fn(p)
        if isinstance(res, dict):
            if "occupied" in res:
                return bool(res["occupied"])
            if "free" in res:
                return not bool(res["free"])
        fn_name = getattr(port_probe_fn, "__name__", "").lower()
        if getattr(port_probe_fn, "returns_free", False) or "free" in fn_name or "avail" in fn_name:
            return not bool(res)
        return bool(res)

    occupied = _is_occupied(check_port)
    if not occupied:
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return {
            "ok": True,
            "requested_port": check_port,
            "selected_port": check_port,
            "port_occupied": False,
            "elapsed_ms": elapsed_ms,
            "findings": findings,
            "violations": violations,
            "warnings": warnings,
            "codes": codes,
        }

    selected_port: int | None = None
    start_p, end_p = fallback_port_range[0], fallback_port_range[1]
    for candidate_port in range(start_p, end_p + 1):
        if candidate_port == check_port:
            continue
        if not _is_occupied(candidate_port):
            selected_port = candidate_port
            break

    if selected_port is not None:
        finding = {
            "code": "[PORT_IN_USE_FALLBACK]",
            "severity": "warning",
            "message": (
                f"[PORT_IN_USE_FALLBACK] Requested port {check_port} on {host} is occupied; "
                f"selected fallback port {selected_port}."
            ),
            "detail": {
                "host": host,
                "requested_port": check_port,
                "selected_port": selected_port,
                "fallback_port_range": [start_p, end_p],
            },
        }
        findings.append(finding)
        warnings.append(finding)
        codes.append("[PORT_IN_USE_FALLBACK]")
        ok = True
    else:
        finding = {
            "code": "[PORT_IN_USE_FALLBACK]",
            "severity": "error",
            "message": (
                f"[PORT_IN_USE_FALLBACK] Requested port {check_port} on {host} is occupied "
                f"and all fallback ports in {start_p}..{end_p} are exhausted."
            ),
            "detail": {
                "host": host,
                "requested_port": check_port,
                "selected_port": None,
                "fallback_port_range": [start_p, end_p],
            },
        }
        findings.append(finding)
        violations.append(finding)
        codes.append("[PORT_IN_USE_FALLBACK]")
        codes.append("[PORT_EXHAUSTED]")
        ok = False

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    return {
        "ok": ok,
        "requested_port": check_port,
        "selected_port": selected_port,
        "port_occupied": True,
        "elapsed_ms": elapsed_ms,
        "findings": findings,
        "violations": violations,
        "warnings": warnings,
        "codes": codes,
    }

def _read_text_safe(file_path: Path, max_bytes: int = 262144) -> str:
    try:
        with file_path.open("rb") as fh:
            raw = fh.read(max_bytes)
        return raw.decode("utf-8", errors="replace")
    except OSError:
        return ""


def _detect_repo_is_mit(workspace_path: Path, repo_license: str | None) -> bool:
    if isinstance(repo_license, str) and "MIT" in repo_license.upper():
        return True
    for lic_name in ("LICENSE", "LICENSE.md", "LICENSE.txt"):
        lic_file = workspace_path / lic_name
        if lic_file.is_file():
            text = _read_text_safe(lic_file, max_bytes=32768)
            if "MIT License" in text or "Permission is hereby granted, free of charge" in text:
                return True
    return False


def check_pstack_and_license(
    workspace_dir: str | os.PathLike[str],
    *,
    skill_roots: Sequence[str | os.PathLike[str]] = (),
    repo_license: str | None = "MIT",
    staged_files: Sequence[str | os.PathLike[str]] = (),
) -> dict[str, Any]:
    """Audit workspace and skill roots for pstack hook conflicts and GPL leaks in MIT staging."""
    ws_path = Path(_normalize_path_str(workspace_dir))
    findings: list[dict[str, Any]] = []
    violations: list[dict[str, Any]] = []
    codes: list[str] = []

    roots_to_scan: list[Path] = []
    if skill_roots:
        for sr in skill_roots:
            roots_to_scan.append(Path(_normalize_path_str(sr)))
    else:
        for rel in (".agents/skills", ".claude/skills", ".claude/hooks", "hooks", ".agents/hooks"):
            candidate = ws_path / rel
            if candidate.exists():
                roots_to_scan.append(candidate)

    is_home_ws = False
    try:
        is_home_ws = ws_path.resolve() == Path.home().resolve()
    except OSError:
        is_home_ws = False
    explicit_skill_roots = bool(skill_roots)
    linter_self_files = frozenset({"ecosystem_skill_lint.py", "host_and_port_preflight.py"})

    conflict_paths: list[str] = []
    for root in roots_to_scan:
        if not root.exists():
            continue
        entries: list[Path] = []
        auto_home_skills = (not explicit_skill_roots) and is_home_ws and root.name.lower() == "skills"
        if root.is_file():
            entries.append(root)
        elif auto_home_skills:
            try:
                with os.scandir(root) as it_sk:
                    for dent in it_sk:
                        dl = dent.name.lower()
                        if "poteto-mode" in dl or "poteto_mode" in dl or "session-start" in dl or "session_start" in dl:
                            conflict_paths.append(dent.path)
                            continue
                        if dent.is_dir(follow_symlinks=False):
                            sk_p = Path(dent.path)
                            for h_rel in ("hooks", ".claude/hooks", "hooks.json", "plugin.json"):
                                h_cand = sk_p / h_rel
                                if h_cand.is_file():
                                    entries.append(h_cand)
                                elif h_cand.is_dir():
                                    for dp_h, _, fns_h in os.walk(h_cand):
                                        for fn_h in sorted(fns_h):
                                            entries.append(Path(dp_h) / fn_h)
            except OSError:
                entries = []
        else:
            entries.append(root)
            for dirpath, dirnames, filenames in os.walk(root, topdown=True):
                kept_dirs: list[str] = []
                for dname in sorted(dirnames):
                    dl = dname.lower()
                    if "poteto-mode" in dl or "poteto_mode" in dl or "session-start" in dl or "session_start" in dl:
                        conflict_paths.append(os.path.join(dirpath, dname))
                        continue
                    if dname not in _SKILL_SCAN_SKIP_DIRS:
                        kept_dirs.append(dname)
                dirnames[:] = kept_dirs
                for fname in sorted(filenames):
                    entries.append(Path(dirpath) / fname)
        for entry in entries:
            name_lower = entry.name.lower()
            rel_str = str(entry)
            norm_pos = rel_str.replace("\\", "/").lower()
            if "poteto-mode" in name_lower or "poteto_mode" in name_lower or "session-start" in name_lower or "session_start" in name_lower:
                conflict_paths.append(rel_str)
                continue
            if entry.name in linter_self_files or any(
                seg in norm_pos for seg in ("/zerg/scripts/", "/relentless-goal/scripts/", "/zerg/tests/", "/relentless-goal/tests/")
            ):
                continue
            if entry.name == "SKILL.md" and entry.parent.name == "figure-it-out" and not (entry.parent.parent / "poteto-mode").exists():
                continue
            if entry.is_file() and entry.suffix.lower() in {".md", ".json", ".py", ".sh", ".ps1", ".js", ".ts", ".yaml", ".yml", ""}:
                content = _read_text_safe(entry)
                if any(pat.search(content) for pat in _HIJACKER_PATTERNS):
                    conflict_paths.append(rel_str)

    if conflict_paths:
        unique_conflicts = sorted(set(conflict_paths))
        finding = {
            "code": "[PSTACK_HOOK_CONFLICT]",
            "severity": "error",
            "message": (
                "[PSTACK_HOOK_CONFLICT] Detected forbidden poteto-mode or session-start hook "
                f"hijacker in {len(unique_conflicts)} path(s): {', '.join(unique_conflicts[:5])}"
            ),
            "detail": {"conflicting_paths": unique_conflicts},
        }
        findings.append(finding)
        violations.append(finding)
        codes.append("[PSTACK_HOOK_CONFLICT]")

    is_mit = _detect_repo_is_mit(ws_path, repo_license)
    gpl_leak_paths: list[str] = []
    if is_mit:
        files_to_inspect: list[Path] = []
        for sf in staged_files:
            sf_path = Path(os.fspath(sf))
            if not sf_path.is_absolute():
                sf_path = ws_path / sf_path
            files_to_inspect.append(sf_path)

        if not files_to_inspect and ws_path.is_dir():
            is_bare_home = False
            try:
                is_bare_home = ws_path.resolve() == Path.home().resolve() and not any(
                    (ws_path / ln).is_file() for ln in ("LICENSE", "LICENSE.md", "LICENSE.txt")
                )
            except OSError:
                is_bare_home = False
            if not is_bare_home:
                max_auto_files = 2500
                for dirpath, dirnames, filenames in os.walk(ws_path, topdown=True):
                    rel_depth = len(Path(dirpath).relative_to(ws_path).parts) if Path(dirpath) != ws_path else 0
                    if rel_depth >= 6:
                        dirnames[:] = []
                    else:
                        dirnames[:] = [d for d in sorted(dirnames) if d not in _PREFLIGHT_SKIP_DIRS]
                    for fname in sorted(filenames):
                        cand_f = Path(dirpath) / fname
                        if cand_f.suffix.lower() not in _PREFLIGHT_BINARY_EXTS:
                            files_to_inspect.append(cand_f)
                            if len(files_to_inspect) >= max_auto_files:
                                break
                    if len(files_to_inspect) >= max_auto_files:
                        break

        for fpath in files_to_inspect:
            norm_str = str(fpath).replace("\\", "/").lower()
            if "formal-verify" in norm_str:
                if not fpath.exists():
                    gpl_leak_paths.append(str(fpath))
                    continue
            if fpath.is_file():
                text = _read_text_safe(fpath)
                if any(pat.search(text) for pat in _GPL_PATTERNS):
                    gpl_leak_paths.append(str(fpath))
            elif "gpl-3.0" in norm_str or "formal-verify" in norm_str:
                gpl_leak_paths.append(str(fpath))

    if gpl_leak_paths:
        unique_leaks = sorted(set(gpl_leak_paths))
        finding = {
            "code": "[GPL_IN_MIT_STAGE_LEAK]",
            "severity": "error",
            "message": (
                "[GPL_IN_MIT_STAGE_LEAK] GPL-3.0-only / formal-verify content detected in "
                f"MIT-licensed repository staging ({len(unique_leaks)} path(s)): {', '.join(unique_leaks[:5])}"
            ),
            "detail": {"leaked_paths": unique_leaks, "repo_license": repo_license or "MIT"},
        }
        findings.append(finding)
        violations.append(finding)
        codes.append("[GPL_IN_MIT_STAGE_LEAK]")

    return {
        "ok": len(violations) == 0,
        "findings": findings,
        "violations": violations,
        "codes": codes,
    }


def audit_host_preflight(
    workspace_dir: str | os.PathLike[str],
    *,
    min_disk_gb: float = 12.0,
    max_path_limit: int = 248,
    check_port: int | None = None,
    fallback_port_range: tuple[int, int] = (8766, 8799),
    candidate_paths: Iterable[str | os.PathLike[str]] = (),
    skill_roots: Sequence[str | os.PathLike[str]] = (),
    repo_license: str | None = "MIT",
    staged_files: Sequence[str | os.PathLike[str]] = (),
    free_disk_gb_override: float | None = None,
    port_probe_fn: Callable[[int], Any] | None = None,
    clean_stale_probes: bool = False,
    probe_temp_dir: str | os.PathLike[str] | None = None,
    stale_probe_max_age_s: float = 900.0,
    probe_connector: bool = False,
    connector_health_url: str | None = None,
) -> dict[str, Any]:
    """Run full host, disk, Windows MAX_PATH, port, pstack, and license preflight gate."""
    if not is_strict_number(min_disk_gb) or float(min_disk_gb) < 0.0:
        raise ValueError(f"min_disk_gb must be a non-negative number (got {min_disk_gb!r})")
    if not is_strict_int(max_path_limit) or max_path_limit < 1:
        raise ValueError(f"max_path_limit must be a positive int (got {max_path_limit!r})")
    if free_disk_gb_override is not None and not is_strict_number(free_disk_gb_override):
        raise ValueError(
            f"free_disk_gb_override must be a number or None (got {free_disk_gb_override!r})"
        )

    ws_norm = _normalize_path_str(workspace_dir)
    ws_path = Path(ws_norm)

    findings: list[dict[str, Any]] = []
    violations: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    codes: list[str] = []

    if free_disk_gb_override is not None:
        free_disk_gb = round(float(free_disk_gb_override), 4)
    else:
        probe_dir = ws_path
        while not probe_dir.exists() and probe_dir.parent != probe_dir:
            probe_dir = probe_dir.parent
        usage = shutil.disk_usage(probe_dir if probe_dir.exists() else Path.cwd())
        free_disk_gb = round(usage.free / (1024.0**3), 4)

    worktree_min_disk_gb = 12.0
    recommended_isolation = (
        "worktree"
        if free_disk_gb >= max(float(min_disk_gb), worktree_min_disk_gb)
        else "shared"
    )
    isolation_guidance = (
        "Sufficient disk space (>= 12.0 GB): git worktree isolation is safe for parallel builders."
        if recommended_isolation == "worktree"
        else "Free disk space is below 12.0 GB: use shared isolation with disjoint owned_writes instead of git worktrees."
    )

    if free_disk_gb < float(min_disk_gb):
        disk_finding = {
            "code": "[LOW_DISK_SPACE]",
            "severity": "error",
            "message": (
                f"[LOW_DISK_SPACE] Free disk space {free_disk_gb:.2f} GB is below "
                f"required minimum {float(min_disk_gb):.2f} GB; "
                "use shared isolation with disjoint owned_writes instead of git worktrees when free disk is below 12.0 GB."
            ),
            "detail": {
                "workspace_dir": ws_norm,
                "free_disk_gb": free_disk_gb,
                "min_disk_gb": float(min_disk_gb),
                "recommended_isolation": recommended_isolation,
            },
        }
        findings.append(disk_finding)
        violations.append(disk_finding)
        codes.append("[LOW_DISK_SPACE]")

    paths_to_check: list[str] = [ws_norm]
    for cp in candidate_paths:
        cp_str = os.fspath(cp)
        if os.path.isabs(cp_str):
            paths_to_check.append(_normalize_path_str(cp_str))
        else:
            paths_to_check.append(_normalize_path_str(os.path.join(ws_norm, cp_str)))

    max_observed_path_len = max((len(p) for p in paths_to_check), default=len(ws_norm))
    over_limit_paths = [p for p in paths_to_check if len(p) > max_path_limit]
    if over_limit_paths:
        path_finding = {
            "code": "[WINDOWS_MAX_PATH_RISK]",
            "severity": "error",
            "message": (
                f"[WINDOWS_MAX_PATH_RISK] {len(over_limit_paths)} path(s) exceed Windows "
                f"MAX_PATH limit of {max_path_limit} chars (max observed: {max_observed_path_len})."
            ),
            "detail": {
                "max_path_limit": max_path_limit,
                "max_observed_path_len": max_observed_path_len,
                "over_limit_paths": over_limit_paths,
            },
        }
        findings.append(path_finding)
        violations.append(path_finding)
        codes.append("[WINDOWS_MAX_PATH_RISK]")

    port_result = preflight_port(
        check_port,
        fallback_port_range=fallback_port_range,
        port_probe_fn=port_probe_fn,
    )
    findings.extend(port_result["findings"])
    violations.extend(port_result["violations"])
    warnings.extend(port_result["warnings"])
    for code in port_result["codes"]:
        if code not in codes:
            codes.append(code)

    pstack_res = check_pstack_and_license(
        ws_norm,
        skill_roots=skill_roots,
        repo_license=repo_license,
        staged_files=staged_files,
    )
    findings.extend(pstack_res["findings"])
    violations.extend(pstack_res["violations"])
    for code in pstack_res["codes"]:
        if code not in codes:
            codes.append(code)

    cleaned_probe_dirs: list[str] = []
    reclaimed_probe_bytes = 0
    if clean_stale_probes:
        tmp_base = Path(probe_temp_dir) if probe_temp_dir is not None else Path(tempfile.gettempdir())
        if tmp_base.is_dir():
            now_s = time.time()
            matched_entries: list[Path] = []
            try:
                with os.scandir(tmp_base) as it:
                    for dent in it:
                        if dent.name.startswith(("cook_mut_", "verify_probe_", "zerg_probe_")):
                            try:
                                if dent.is_dir(follow_symlinks=False):
                                    matched_entries.append(Path(dent.path))
                            except OSError:
                                continue
            except OSError:
                matched_entries = []
            for child in sorted(matched_entries)[:64]:
                try:
                    age_s = now_s - child.stat().st_mtime
                except OSError:
                    continue
                if age_s >= float(stale_probe_max_age_s):
                    sz = 0
                    sampled = 0
                    for dirpath_c, dirnames_c, filenames_c in os.walk(child, topdown=True):
                        if sampled >= 256:
                            dirnames_c[:] = []
                            break
                        for fn_c in filenames_c:
                            sampled += 1
                            try:
                                sz += (Path(dirpath_c) / fn_c).stat().st_size
                            except OSError:
                                sz += 0
                            if sampled >= 256:
                                break
                    shutil.rmtree(child, ignore_errors=True)
                    if not child.exists():
                        cleaned_probe_dirs.append(str(child))
                        reclaimed_probe_bytes += sz

    connector_health: dict[str, Any] | None = None
    eff_h_url = connector_health_url or ("http://127.0.0.1:48765/health" if probe_connector else None)
    if eff_h_url:
        last_h_err = ""
        for attempt_h in range(2):
            try:
                req = urllib.request.Request(eff_h_url, headers={"Accept": "application/json"})
                with urllib.request.urlopen(req, timeout=3.5) as resp:
                    h_data = json.loads(resp.read(262144).decode("utf-8", errors="replace"))
                if isinstance(h_data, dict):
                    connector_health = {
                        "reachable": True,
                        "status": h_data.get("status"),
                        "version": h_data.get("version"),
                        "busy": h_data.get("busy", 0),
                        "busy_subagents": h_data.get("busy_subagents"),
                        "warm_sessions": h_data.get("warm_sessions"),
                        "reuse_pct": h_data.get("reuse_pct"),
                        "prep_ms_p50": h_data.get("prep_ms_p50"),
                    }
                break
            except (OSError, urllib.error.URLError, ValueError) as exc:
                last_h_err = str(exc)
                is_refused = isinstance(exc, ConnectionRefusedError) or (
                    isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, ConnectionRefusedError)
                )
                if is_refused or attempt_h >= 1:
                    connector_health = {"reachable": False, "error": last_h_err}
                    break
                time.sleep(0.15)

    ok = len(violations) == 0

    return {
        "command": "host-preflight",
        "cleaned_stale_probe_dirs": cleaned_probe_dirs,
        "reclaimed_probe_bytes": reclaimed_probe_bytes,
        "connector_health": connector_health,
        "ok": ok,
        "passed": ok,
        "workspace_dir": ws_norm,
        "free_disk_gb": free_disk_gb,
        "min_disk_gb": float(min_disk_gb),
        "worktree_min_disk_gb": worktree_min_disk_gb,
        "recommended_isolation": recommended_isolation,
        "isolation_guidance": isolation_guidance,
        "max_path_limit": max_path_limit,
        "max_observed_path_len": max_observed_path_len,
        "requested_port": port_result["requested_port"],
        "selected_port": port_result["selected_port"],
        "port_occupied": port_result["port_occupied"],
        "port_probe_elapsed_ms": port_result["elapsed_ms"],
        "findings": findings,
        "violations": violations,
        "warnings": warnings,
        "codes": codes,
        "errors": [v["message"] for v in violations],
    }


def _build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="host_and_port_preflight",
        description="Host, Port, Windows MAX_PATH, and pstack/license preflight gate.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    hp = subparsers.add_parser("host-preflight", help="Run full host preflight check.")
    hp.add_argument("workspace_dir", nargs="?", default=".", help="Workspace root directory.")
    hp.add_argument("--min-disk-gb", type=float, default=12.0, help="Minimum required free disk GB.")
    hp.add_argument("--max-path-limit", type=int, default=248, help="Maximum allowed path length.")
    hp.add_argument("--check-port", type=int, default=None, help="Optional port to probe.")
    hp.add_argument(
        "--fallback-port-range",
        type=int,
        nargs=2,
        default=[8766, 8799],
        metavar=("START", "END"),
        help="Fallback port range inclusive.",
    )
    hp.add_argument(
        "--candidate-path",
        action="append",
        default=[],
        dest="candidate_paths",
        help="Candidate path(s) to validate against MAX_PATH.",
    )
    hp.add_argument(
        "--skill-root",
        action="append",
        default=[],
        dest="skill_roots",
        help="Skill/hook root directory to scan for pstack conflicts.",
    )
    hp.add_argument("--repo-license", default="MIT", help="Repository license (default: MIT).")
    hp.add_argument(
        "--staged-file",
        action="append",
        default=[],
        dest="staged_files",
        help="Staged file path(s) to scan for license compliance.",
    )
    hp.add_argument("--clean-stale-probes", action="store_true", default=False)
    hp.add_argument("--probe-temp-dir", default=None)
    hp.add_argument("--probe-connector", action="store_true", default=False)
    hp.add_argument("--connector-health-url", default=None)

    pp = subparsers.add_parser("preflight-port", help="Probe a port and select a fallback if needed.")
    pp.add_argument("port", type=int, help="Port to check.")
    pp.add_argument(
        "--fallback-port-range",
        type=int,
        nargs=2,
        default=[8766, 8799],
        metavar=("START", "END"),
        help="Fallback port range inclusive.",
    )
    pp.add_argument("--host", default="127.0.0.1", help="Host interface to probe.")
    pp.add_argument("--timeout-s", type=float, default=0.02, help="Probe timeout in seconds.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_cli_parser()
    args = parser.parse_args(argv)
    if args.command == "host-preflight":
        res = audit_host_preflight(
            args.workspace_dir,
            min_disk_gb=args.min_disk_gb,
            max_path_limit=args.max_path_limit,
            check_port=args.check_port,
            fallback_port_range=(args.fallback_port_range[0], args.fallback_port_range[1]),
            candidate_paths=args.candidate_paths,
            skill_roots=args.skill_roots,
            repo_license=args.repo_license,
            staged_files=args.staged_files,
            clean_stale_probes=args.clean_stale_probes,
            probe_temp_dir=args.probe_temp_dir,
            probe_connector=args.probe_connector,
            connector_health_url=args.connector_health_url,
        )
        print(json.dumps(res, indent=2))
        return 0 if res["ok"] else 1
    if args.command == "preflight-port":
        res = preflight_port(
            args.port,
            fallback_port_range=(args.fallback_port_range[0], args.fallback_port_range[1]),
            host=args.host,
            timeout_s=args.timeout_s,
        )
        print(json.dumps(res, indent=2))
        return 0 if res["ok"] else 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
