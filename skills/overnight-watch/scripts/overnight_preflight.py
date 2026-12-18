#!/usr/bin/env python3
"""Preflight telemetry, workspace discovery, and git baseline CLI."""

from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
import csv
import ctypes
from ctypes import wintypes
from datetime import datetime, timezone
import fnmatch
import io
from itertools import combinations
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any

sys.dont_write_bytecode = True

CREATE_NO_WINDOW: int = 0x08000000 if os.name == "nt" else 0
BYTES_PER_MB: float = float(1024 * 1024)
BYTES_PER_GB: float = float(1024**3)
STUDIO_FRESHNESS_SECONDS: float = 120.0
MAX_SCAN_FILES_PER_PROJECT: int = 50000

SKIP_DESCENT_DIRS_LOWER: frozenset[str] = frozenset(
    {
        ".git",
        "node_modules",
        ".lake",
        ".venv",
        "venv",
        "__pycache__",
        "appdata",
        "$recycle.bin",
    }
)

PROJECT_FIXED_MARKERS: tuple[str, ...] = (
    ".git",
    "pyproject.toml",
    "package.json",
    "Cargo.toml",
    "lakefile.lean",
    "lakefile.toml",
    "CMakeLists.txt",
    "go.mod",
    "Makefile",
)

PROTECTED_CACHE_DIRS_LOWER: frozenset[str] = frozenset(
    {
        ".lake",
        "node_modules",
        ".venv",
        "venv",
        "__pycache__",
        ".pytest_cache",
    }
)

SCAN_SKIP_DIRS_LOWER: frozenset[str] = frozenset(
    {
        ".git",
        ".lake",
        "node_modules",
        ".venv",
        "venv",
        "__pycache__",
        ".pytest_cache",
    }
)

ALLOWED_ENV_TEMPLATES: frozenset[str] = frozenset(
    {
        ".env.example",
        ".env.sample",
        ".env.template",
    }
)

SECRET_SUFFIXES: frozenset[str] = frozenset(
    {
        ".pem",
        ".key",
        ".p12",
        ".pfx",
        ".jks",
        ".age",
    }
)

SECRET_EXACT_NAMES: frozenset[str] = frozenset(
    {
        ".env",
        "id_rsa",
        "id_ed25519",
        "id_ecdsa",
        "id_dsa",
        ".npmrc",
        ".netrc",
        ".pypirc",
    }
)

BASE_GITIGNORE_RULES: tuple[str, ...] = (
    ".env",
    ".env*",
    ".env.*",
    "!.env.example",
    "!.env.sample",
    "!.env.template",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.jks",
    "*.age",
    "*cookies*.json",
    "*credentials*.json",
    "*storageState*.json",
    "*storage_state*.json",
    ".cache",
    ".cache*",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    "id_dsa",
    ".npmrc",
    ".netrc",
    ".pypirc",
    ".lake/",
    "__pycache__/",
    ".pytest_cache/",
    "*.pyc",
    "node_modules/",
)


def run_subproc(
    cmd: list[str],
    cwd: Path | None = None,
    timeout: float = 30.0,
) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            cmd,
            cwd=str(cwd) if cwd is not None else None,
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=timeout,
            creationflags=CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return subprocess.CompletedProcess(cmd, 1, "", str(exc))


def run_git(cwd: Path, args: list[str], timeout: float = 30.0) -> subprocess.CompletedProcess[str]:
    git_cmd = ["git", "-c", "core.longpaths=true", *args] if os.name == "nt" else ["git", *args]
    return run_subproc(git_cmd, cwd=cwd, timeout=timeout)


if os.name == "nt":

    class _MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", wintypes.DWORD),
            ("dwMemoryLoad", wintypes.DWORD),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    class _WIN32_FIND_DATAW(ctypes.Structure):
        _fields_ = [
            ("dwFileAttributes", wintypes.DWORD),
            ("ftCreationTime", wintypes.FILETIME),
            ("ftLastAccessTime", wintypes.FILETIME),
            ("ftLastWriteTime", wintypes.FILETIME),
            ("nFileSizeHigh", wintypes.DWORD),
            ("nFileSizeLow", wintypes.DWORD),
            ("dwReserved0", wintypes.DWORD),
            ("dwReserved1", wintypes.DWORD),
            ("cFileName", wintypes.WCHAR * 260),
            ("cAlternateFileName", wintypes.WCHAR * 14),
        ]

    class _PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    class _PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
            ("PrivateUsage", ctypes.c_size_t),
        ]


def _win32_memory_stats() -> dict[str, float]:
    stat = _MEMORYSTATUSEX()
    stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
    kernel32 = ctypes.windll.kernel32
    kernel32.GlobalMemoryStatusEx.argtypes = [ctypes.POINTER(_MEMORYSTATUSEX)]
    kernel32.GlobalMemoryStatusEx.restype = wintypes.BOOL
    if not kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
        raise OSError("GlobalMemoryStatusEx failed")
    total_phys = int(stat.ullTotalPhys)
    avail_phys = int(stat.ullAvailPhys)
    total_commit = int(stat.ullTotalPageFile)
    avail_commit = int(stat.ullAvailPageFile)
    used_pct = (
        round(((total_phys - avail_phys) / total_phys) * 100.0, 1)
        if total_phys > 0
        else float(stat.dwMemoryLoad)
    )
    return {
        "avail_ram_gb": round(avail_phys / BYTES_PER_GB, 2),
        "total_ram_gb": round(total_phys / BYTES_PER_GB, 2),
        "ram_used_percent": used_pct,
        "avail_commit_gb": round(avail_commit / BYTES_PER_GB, 2),
        "total_commit_gb": round(total_commit / BYTES_PER_GB, 2),
        "commit_used_gb": round(max(0, total_commit - avail_commit) / BYTES_PER_GB, 2),
    }


def _posix_memory_stats() -> dict[str, float]:
    meminfo_path = Path("/proc/meminfo")
    fields_kb: dict[str, int] = {}
    if meminfo_path.exists():
        for line in meminfo_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if ":" not in line:
                continue
            key, rest = line.split(":", 1)
            tokens = rest.strip().split()
            if tokens and tokens[0].isdigit():
                fields_kb[key.strip()] = int(tokens[0])
    total_kb = fields_kb.get("MemTotal", 0)
    avail_kb = fields_kb.get(
        "MemAvailable",
        fields_kb.get("MemFree", 0) + fields_kb.get("Buffers", 0) + fields_kb.get("Cached", 0),
    )
    swap_total_kb = fields_kb.get("SwapTotal", 0)
    swap_free_kb = fields_kb.get("SwapFree", 0)
    total_commit_kb = total_kb + swap_total_kb
    avail_commit_kb = avail_kb + swap_free_kb
    total_bytes = total_kb * 1024
    avail_bytes = avail_kb * 1024
    total_commit_bytes = total_commit_kb * 1024
    avail_commit_bytes = avail_commit_kb * 1024
    used_pct = (
        round(((total_bytes - avail_bytes) / total_bytes) * 100.0, 1) if total_bytes > 0 else 0.0
    )
    return {
        "avail_ram_gb": round(avail_bytes / BYTES_PER_GB, 2),
        "total_ram_gb": round(total_bytes / BYTES_PER_GB, 2),
        "ram_used_percent": used_pct,
        "avail_commit_gb": round(avail_commit_bytes / BYTES_PER_GB, 2),
        "total_commit_gb": round(total_commit_bytes / BYTES_PER_GB, 2),
        "commit_used_gb": round(max(0, total_commit_bytes - avail_commit_bytes) / BYTES_PER_GB, 2),
    }


def _read_pagefile_gb(drive_target: Path) -> float | None:
    if os.name != "nt":
        return None
    kernel32 = ctypes.windll.kernel32
    find_first = kernel32.FindFirstFileW
    find_first.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(_WIN32_FIND_DATAW)]
    find_first.restype = ctypes.c_void_p
    find_close = kernel32.FindClose
    find_close.argtypes = [ctypes.c_void_p]
    find_close.restype = wintypes.BOOL
    invalid_handle = ctypes.c_void_p(-1).value

    candidates: list[str] = ["C:/pagefile.sys"]
    sys_drive = os.environ.get("SystemDrive", "C:").rstrip("\\/")
    sys_pf = f"{sys_drive}/pagefile.sys"
    if sys_pf.lower() not in {c.lower() for c in candidates}:
        candidates.insert(0, sys_pf)
    anchor = drive_target.anchor.rstrip("\\/")
    if anchor:
        drv_pf = f"{anchor}/pagefile.sys"
        if drv_pf.lower() not in {c.lower() for c in candidates}:
            candidates.append(drv_pf)

    for pf_path in candidates:
        data = _WIN32_FIND_DATAW()
        handle = find_first(pf_path, ctypes.byref(data))
        if handle is not None and handle != invalid_handle:
            try:
                size_bytes = (int(data.nFileSizeHigh) << 32) | int(data.nFileSizeLow)
                return round(size_bytes / BYTES_PER_GB, 2)
            finally:
                find_close(handle)
    return None


def _tasklist_fallback_processes(limit: int) -> list[dict[str, Any]]:
    res = run_subproc(["tasklist", "/FO", "CSV", "/NH"], timeout=10.0)
    if res.returncode != 0 or not res.stdout.strip():
        return []
    rows: list[dict[str, Any]] = []
    reader = csv.reader(io.StringIO(res.stdout))
    for row in reader:
        if len(row) < 5:
            continue
        name = row[0].strip()
        pid_str = row[1].strip()
        mem_raw = row[4].upper().replace("K", "").replace(",", "").replace(" ", "").strip()
        if not pid_str.isdigit() or not mem_raw.isdigit():
            continue
        ws_mb = round((int(mem_raw) * 1024) / BYTES_PER_MB, 1)
        rows.append(
            {
                "name": name,
                "pid": int(pid_str),
                "private_mb": ws_mb,
                "working_set_mb": ws_mb,
            }
        )
    rows.sort(key=lambda r: (-r["private_mb"], -r["working_set_mb"], r["pid"]))
    return rows[: max(0, limit)]


def _win32_top_processes(limit: int) -> list[dict[str, Any]]:
    if limit <= 0:
        return []
    try:
        kernel32 = ctypes.windll.kernel32
        psapi = ctypes.windll.psapi

        snap_fn = kernel32.CreateToolhelp32Snapshot
        snap_fn.argtypes = [wintypes.DWORD, wintypes.DWORD]
        snap_fn.restype = ctypes.c_void_p

        first_fn = kernel32.Process32FirstW
        first_fn.argtypes = [ctypes.c_void_p, ctypes.POINTER(_PROCESSENTRY32W)]
        first_fn.restype = wintypes.BOOL

        next_fn = kernel32.Process32NextW
        next_fn.argtypes = [ctypes.c_void_p, ctypes.POINTER(_PROCESSENTRY32W)]
        next_fn.restype = wintypes.BOOL

        open_fn = kernel32.OpenProcess
        open_fn.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        open_fn.restype = ctypes.c_void_p

        close_fn = kernel32.CloseHandle
        close_fn.argtypes = [ctypes.c_void_p]
        close_fn.restype = wintypes.BOOL

        mem_fn = psapi.GetProcessMemoryInfo
        mem_fn.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(_PROCESS_MEMORY_COUNTERS_EX),
            wintypes.DWORD,
        ]
        mem_fn.restype = wintypes.BOOL

        invalid_handle = ctypes.c_void_p(-1).value
        h_snap = snap_fn(0x00000002, 0)
        if h_snap is None or h_snap == invalid_handle:
            return _tasklist_fallback_processes(limit)

        rows: list[dict[str, Any]] = []
        try:
            pe = _PROCESSENTRY32W()
            pe.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
            has_item = bool(first_fn(h_snap, ctypes.byref(pe)))
            pmc_size = ctypes.sizeof(_PROCESS_MEMORY_COUNTERS_EX)
            while has_item:
                pid = int(pe.th32ProcessID)
                name = str(pe.szExeFile)
                if pid not in (0, 4):
                    h_proc = open_fn(0x1000, False, pid)
                    if h_proc:
                        try:
                            pmc = _PROCESS_MEMORY_COUNTERS_EX()
                            pmc.cb = pmc_size
                            if mem_fn(h_proc, ctypes.byref(pmc), pmc_size):
                                rows.append(
                                    {
                                        "name": name,
                                        "pid": pid,
                                        "ppid": int(pe.th32ParentProcessID),
                                        "private_mb": round(int(pmc.PrivateUsage) / BYTES_PER_MB, 1),
                                        "working_set_mb": round(
                                            int(pmc.WorkingSetSize) / BYTES_PER_MB, 1
                                        ),
                                    }
                                )
                        finally:
                            close_fn(h_proc)
                has_item = bool(next_fn(h_snap, ctypes.byref(pe)))
        finally:
            close_fn(h_snap)

        if not rows:
            return _tasklist_fallback_processes(limit)
        rows.sort(key=lambda r: (-r["private_mb"], -r["working_set_mb"], r["pid"]))
        return rows[:limit]
    except Exception:
        return _tasklist_fallback_processes(limit)


def _posix_top_processes(limit: int) -> list[dict[str, Any]]:
    if limit <= 0:
        return []
    res = run_subproc(["ps", "-eo", "pid=,rss=,vsz=,comm="], timeout=10.0)
    if res.returncode != 0 or not res.stdout.strip():
        return []
    rows: list[dict[str, Any]] = []
    for line in res.stdout.splitlines():
        parts = line.strip().split(None, 3)
        if len(parts) < 4:
            continue
        pid_s, rss_s, vsz_s, comm = parts
        if not (pid_s.isdigit() and rss_s.isdigit() and vsz_s.isdigit()):
            continue
        ws_mb = round((int(rss_s) * 1024) / BYTES_PER_MB, 1)
        priv_mb = ws_mb if ws_mb > 0 else round((int(vsz_s) * 1024) / BYTES_PER_MB, 1)
        rows.append(
            {
                "name": Path(comm).name or comm,
                "pid": int(pid_s),
                "private_mb": priv_mb,
                "working_set_mb": ws_mb,
            }
        )
    rows.sort(key=lambda r: (-r["private_mb"], -r["working_set_mb"], r["pid"]))
    return rows[:limit]


STUDIO_LEVEL_ALIASES: dict[str, str] = {
    "critical": "critical",
    "high": "tight",
    "tight": "tight",
    "elevated": "lean",
    "lean": "lean",
    "normal": "ok",
    "ok": "ok",
    "roomy": "roomy",
    "mega": "roomy",
    "roomy_shared": "roomy",
}

DEFAULT_HOST_WATCHDOG_STATUS: Path = Path(
    os.environ.get("T3_KIT_WATCHDOG_STATUS")
    or str(Path.home() / ".always-on-t3" / "runtime" / "watchdog_status.json")
)

_TIER_RANK: dict[str, int] = {"critical": 0, "tight": 1, "lean": 2, "ok": 3, "roomy": 4}


def normalize_studio_level(raw_level: str | None) -> str:
    if not isinstance(raw_level, str):
        return "unknown"
    cleaned = raw_level.strip().lower()
    if not cleaned:
        return "unknown"
    return STUDIO_LEVEL_ALIASES.get(cleaned, cleaned)


def _first_finite_float(mapping: Mapping[str, Any], keys: Sequence[str]) -> float | None:
    for key in keys:
        val = mapping.get(key)
        if isinstance(val, bool) or val is None:
            continue
        if isinstance(val, (int, float)):
            fval = float(val)
            if math.isfinite(fval):
                return fval
        elif isinstance(val, str) and val.strip():
            try:
                fval = float(val.strip().rstrip("%"))
                if math.isfinite(fval):
                    return fval
            except ValueError:
                continue
    return None


def extract_telemetry_metrics(payload: Mapping[str, Any]) -> dict[str, Any]:
    studio_raw = payload.get("studio_status")
    studio: Mapping[str, Any] = studio_raw if isinstance(studio_raw, Mapping) else {}

    def _pick_float(keys: Sequence[str]) -> float | None:
        val = _first_finite_float(payload, keys)
        return val if val is not None else _first_finite_float(studio, keys)

    avail_ram_gb = _pick_float(("avail_ram_gb", "memoryAvailableGb", "available_ram_gb", "free_ram_gb"))
    avail_commit_gb = _pick_float(
        ("avail_commit_gb", "commitAvailableGb", "available_commit_gb", "free_commit_gb")
    )
    free_disk_gb = _pick_float(
        ("free_disk_gb", "diskFreeGb", "available_disk_gb", "free_disk_c_gb")
    )
    pagefile_gb = _pick_float(("pagefile_gb", "pagefileGb", "pagefile_size_gb"))
    cpu_pct = _pick_float(
        ("cpu_pct", "cpuUsedPercent", "cpu_used_percent", "cpuPercent", "cpu_percent")
    )

    raw_studio_level: str | None = None
    for src in (studio, payload):
        for key in ("effective_level", "reported_level", "level", "pressure_band"):
            val = src.get(key)
            if isinstance(val, str) and val.strip():
                raw_studio_level = val
                break
        if raw_studio_level is not None:
            break
    studio_level = normalize_studio_level(raw_studio_level)

    studio_fresh: bool | None = None
    for src in (studio, payload):
        val = src.get("fresh")
        if isinstance(val, bool):
            studio_fresh = val
            break

    conn_obj = payload.get("connector") if isinstance(payload.get("connector"), Mapping) else None
    if conn_obj is None and isinstance(studio.get("connector"), Mapping):
        conn_obj = studio.get("connector")
    proxy_obj = payload.get("proxy") if isinstance(payload.get("proxy"), Mapping) else None
    if proxy_obj is None and isinstance(studio.get("proxy"), Mapping):
        proxy_obj = studio.get("proxy")

    sso_reauth_needed = bool(
        (conn_obj.get("sso_reauth_needed") if isinstance(conn_obj, Mapping) else False)
        or payload.get("sso_reauth_needed")
        or studio.get("sso_reauth_needed")
    )

    proxy_status: str | None = None
    for cand in (
        conn_obj.get("status") if isinstance(conn_obj, Mapping) else None,
        conn_obj.get("proxy_status") if isinstance(conn_obj, Mapping) else None,
        proxy_obj.get("status") if isinstance(proxy_obj, Mapping) else None,
        payload.get("proxy_status"),
        studio.get("proxy_status"),
    ):
        if isinstance(cand, str) and cand.strip():
            proxy_status = cand.strip()
            break

    new_spawns_allowed: bool | None = None
    for src in (payload, studio):
        val = src.get("new_spawns_allowed")
        if isinstance(val, bool):
            new_spawns_allowed = val
            break

    tier_candidates: list[str] = []
    for src in (payload, studio):
        for key in ("tier", "effective_level", "pressure_band", "level"):
            val = src.get(key)
            if isinstance(val, str) and val.strip():
                norm = normalize_studio_level(val)
                if norm in _TIER_RANK:
                    tier_candidates.append(norm)
    tier = min(tier_candidates, key=lambda t: _TIER_RANK[t]) if tier_candidates else None

    warnings: list[str] = []
    seen_warnings: set[str] = set()
    for src in (payload, studio):
        raw_w = src.get("warnings")
        if isinstance(raw_w, list):
            for item in raw_w:
                if isinstance(item, str) and item and item not in seen_warnings:
                    seen_warnings.add(item)
                    warnings.append(item)

    return {
        "avail_ram_gb": avail_ram_gb,
        "avail_commit_gb": avail_commit_gb,
        "free_disk_gb": free_disk_gb,
        "pagefile_gb": pagefile_gb,
        "cpu_pct": cpu_pct,
        "studio_level": studio_level,
        "studio_fresh": studio_fresh,
        "sso_reauth_needed": sso_reauth_needed,
        "proxy_status": proxy_status,
        "new_spawns_allowed": new_spawns_allowed,
        "tier": tier,
        "warnings": warnings,
    }


def _parse_studio_status(status_path_str: str | None) -> tuple[dict[str, Any] | None, list[str]]:
    if not status_path_str:
        return None, []
    p = Path(status_path_str).expanduser()
    warnings: list[str] = []
    if not p.exists():
        warnings.append(f"studio_status file not found: {p.name}")
        return (
            {
                "path": str(p),
                "exists": False,
                "time": None,
                "age_seconds": None,
                "fresh": False,
                "reported_level": None,
                "effective_level": "tight",
            },
            warnings,
        )
    try:
        raw_data = json.loads(p.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError) as exc:
        warnings.append(f"studio_status parse failure: {exc}")
        return (
            {
                "path": str(p),
                "exists": True,
                "time": None,
                "age_seconds": None,
                "fresh": False,
                "reported_level": None,
                "effective_level": "tight",
            },
            warnings,
        )
    if not isinstance(raw_data, dict):
        warnings.append("studio_status JSON root is not an object")
        return (
            {
                "path": str(p),
                "exists": True,
                "time": None,
                "age_seconds": None,
                "fresh": False,
                "reported_level": None,
                "effective_level": "tight",
            },
            warnings,
        )

    raw_time = raw_data.get("time") or raw_data.get("timestamp")
    reported_level = str(raw_data.get("level") or raw_data.get("pressure_band") or "unknown")
    age_seconds: float | None = None
    fresh = False
    if isinstance(raw_time, str) and raw_time.strip():
        try:
            iso_str = raw_time.strip()
            if iso_str.endswith("Z"):
                iso_str = iso_str[:-1] + "+00:00"
            parsed_dt = datetime.fromisoformat(iso_str)
            if parsed_dt.tzinfo is None:
                now_dt = datetime.now()
            else:
                now_dt = datetime.now(timezone.utc)
                parsed_dt = parsed_dt.astimezone(timezone.utc)
            age_seconds = round((now_dt - parsed_dt).total_seconds(), 1)
            fresh = 0.0 <= age_seconds <= STUDIO_FRESHNESS_SECONDS
        except ValueError:
            warnings.append(f"studio_status invalid timestamp: {raw_time}")
    else:
        warnings.append("studio_status missing time field")

    aliased_reported = normalize_studio_level(reported_level)
    if aliased_reported == "critical":
        effective_level = "critical"
        if not fresh:
            warnings.append("studio_status is stale (>120s); preserving critical effective_level")
    else:
        effective_level = reported_level if fresh else "tight"
        if not fresh:
            warnings.append("studio_status is stale (>120s); effective_level downgraded to tight")

    merged = dict(raw_data)
    merged.update(
        {
            "path": str(p),
            "exists": True,
            "time": raw_time,
            "age_seconds": age_seconds,
            "fresh": fresh,
            "reported_level": reported_level,
            "effective_level": effective_level,
        }
    )
    return merged, warnings


def _compute_tier(
    avail_ram: float,
    avail_commit: float,
    free_disk: float,
    min_ram: float,
    min_commit: float,
    min_disk: float,
) -> str:
    crit_ram = min(2.5, min_ram * 0.75)
    crit_commit = min(5.0, min_commit * 0.65)
    crit_disk = min(12.0, min_disk * 0.8)
    if avail_ram < crit_ram or avail_commit < crit_commit or free_disk < crit_disk:
        return "critical"
    if avail_ram < min_ram or avail_commit < min_commit or free_disk < min_disk:
        return "tight"
    if (
        avail_ram < min_ram + 1.5
        or avail_commit < min_commit + 2.5
        or free_disk < min_disk + 5.0
    ):
        return "lean"
    if (
        avail_ram < min_ram + 4.5
        or avail_commit < min_commit + 8.0
        or free_disk < min_disk + 15.0
    ):
        return "ok"
    return "roomy"


def cmd_telemetry(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    warnings: list[str] = []
    default_drive = Path(Path.home().anchor or "/")
    drive_target = Path(args.drive).expanduser() if args.drive else default_drive
    if not drive_target.exists():
        warnings.append(f"Requested drive path missing ({drive_target}); using {default_drive}")
        drive_target = default_drive

    mem = _win32_memory_stats() if os.name == "nt" else _posix_memory_stats()
    usage = shutil.disk_usage(drive_target)
    free_disk_gb = round(usage.free / BYTES_PER_GB, 2)
    total_disk_gb = round(usage.total / BYTES_PER_GB, 2)
    pagefile_gb = _read_pagefile_gb(drive_target)
    top_procs = (
        _win32_top_processes(args.top) if os.name == "nt" else _posix_top_processes(args.top)
    )
    no_studio_status = bool(getattr(args, "no_studio_status", False))
    studio_status_arg = args.studio_status
    if studio_status_arg is None and not no_studio_status:
        if DEFAULT_HOST_WATCHDOG_STATUS.exists():
            studio_status_arg = str(DEFAULT_HOST_WATCHDOG_STATUS)
    studio_info, studio_warnings = _parse_studio_status(studio_status_arg)
    warnings.extend(studio_warnings)

    min_ram = float(args.min_ram_gb)
    min_commit = float(args.min_commit_gb)
    min_disk = float(args.min_disk_gb)
    no_ram_cap = bool(getattr(args, "no_ram_cap", False))

    avail_ram = mem["avail_ram_gb"]
    avail_commit = mem["avail_commit_gb"]
    tier = _compute_tier(avail_ram, avail_commit, free_disk_gb, min_ram, min_commit, min_disk)
    eff_lvl: str | None = None
    if isinstance(studio_info, dict) and studio_info.get("exists"):
        eff_lvl = normalize_studio_level(studio_info.get("effective_level"))
        if eff_lvl in _TIER_RANK and _TIER_RANK[eff_lvl] < _TIER_RANK.get(tier, 4):
            tier = eff_lvl

    if free_disk_gb < 12.0:
        warnings.append(
            f"Acute low disk warning (< 12.0 GB): free disk is {free_disk_gb} GB"
        )

    if no_ram_cap:
        ram_cap_mode = "uncapped"
        per_thread_subagent_cap: int | None = None
        admission_allowed = True
    else:
        ram_cap_mode = "gated"
        if avail_ram < min_ram:
            warnings.append(f"Available RAM {avail_ram} GB is below minimum {min_ram} GB")
        if avail_commit < min_commit:
            warnings.append(f"Available commit {avail_commit} GB is below minimum {min_commit} GB")
        if free_disk_gb < min_disk:
            warnings.append(f"Free disk {free_disk_gb} GB is below minimum {min_disk} GB")
        watchdog_blocks = False
        if isinstance(studio_info, dict) and studio_info.get("exists"):
            if studio_info.get("new_spawns_allowed") is False:
                watchdog_blocks = True
                warnings.append("Watchdog status reports new_spawns_allowed=false")
            conn_info = studio_info.get("connector")
            if isinstance(conn_info, dict) and conn_info.get("sso_reauth_needed") is True:
                watchdog_blocks = True
                warnings.append("Watchdog status reports connector.sso_reauth_needed=true")
            if eff_lvl == "critical":
                watchdog_blocks = True
                warnings.append("Watchdog status reports critical pressure")
        admission_allowed = (
            avail_ram >= min_ram
            and avail_commit >= min_commit
            and free_disk_gb >= min_disk
            and not watchdog_blocks
        )
        per_thread_subagent_cap = (
            {"roomy": 6, "ok": 4, "lean": 2, "tight": 1}.get(tier, 1) if admission_allowed else 0
        )

    payload: dict[str, Any] = {
        "command": "telemetry",
        "avail_ram_gb": avail_ram,
        "total_ram_gb": mem["total_ram_gb"],
        "ram_used_percent": mem["ram_used_percent"],
        "avail_commit_gb": avail_commit,
        "total_commit_gb": mem["total_commit_gb"],
        "commit_used_gb": mem["commit_used_gb"],
        "pagefile_gb": pagefile_gb,
        "free_disk_gb": free_disk_gb,
        "total_disk_gb": total_disk_gb,
        "tier": tier,
        "ram_cap_mode": ram_cap_mode,
        "per_thread_subagent_cap": per_thread_subagent_cap,
        "admission_allowed": admission_allowed,
        "thresholds": {
            "min_ram_gb": min_ram,
            "min_commit_gb": min_commit,
            "min_disk_gb": min_disk,
        },
        "studio_status": studio_info,
        "top_processes": top_procs,
        "warnings": warnings,
    }
    rc = 2 if (args.fail_on_blocked and not admission_allowed) else 0
    return payload, rc


def is_secret_relpath(rel_posix: str) -> bool:
    clean = rel_posix.replace("\\", "/").strip("/")
    if not clean:
        return False
    parts = [p for p in clean.split("/") if p and p != "."]
    if not parts:
        return False
    if any(p.lower() == ".cache" or p.lower().startswith(".cache") for p in parts):
        return True
    name_lower = parts[-1].lower()
    if name_lower in ALLOWED_ENV_TEMPLATES:
        return False
    if name_lower in SECRET_EXACT_NAMES:
        return True
    if name_lower.startswith(".env"):
        return True
    if Path(name_lower).suffix in SECRET_SUFFIXES:
        return True
    if len(parts) >= 2 and parts[0].lower() == "vault" and parts[1].lower() == "protected":
        return True
    if (
        fnmatch.fnmatch(name_lower, "*cookies*.json")
        or fnmatch.fnmatch(name_lower, "*credentials*.json")
        or fnmatch.fnmatch(name_lower, "*storagestate*.json")
        or fnmatch.fnmatch(name_lower, "*storage_state*.json")
    ):
        return True
    return False


def inspect_project_tree(
    root: Path,
    max_file_bytes: int,
) -> tuple[list[str], list[str], list[str]]:
    protected_caches: set[str] = set()
    secret_or_oversize: set[str] = set()
    oversize_only: set[str] = set()
    scanned_files = 0

    for dirpath, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
        cur_dir = Path(dirpath)
        kept_dirs: list[str] = []
        for d in sorted(dirnames):
            d_low = d.lower()
            if d_low == ".git":
                continue
            if d_low == "worktrees" and cur_dir.name.lower() == ".t3":
                continue
            rel_dir = (cur_dir / d).relative_to(root).as_posix()
            if d_low in PROTECTED_CACHE_DIRS_LOWER:
                protected_caches.add(rel_dir)
                continue
            if d_low == ".cache" or d_low.startswith(".cache"):
                secret_or_oversize.add(rel_dir)
                continue
            kept_dirs.append(d)
        dirnames[:] = kept_dirs

        for fn in sorted(filenames):
            scanned_files += 1
            if scanned_files > MAX_SCAN_FILES_PER_PROJECT:
                break
            fp = cur_dir / fn
            rel_file = fp.relative_to(root).as_posix()
            is_sec = is_secret_relpath(rel_file)
            is_big = False
            try:
                st = fp.lstat()
                if st.st_size > max_file_bytes:
                    is_big = True
            except OSError:
                pass
            if is_big:
                oversize_only.add(rel_file)
                secret_or_oversize.add(rel_file)
            elif is_sec:
                secret_or_oversize.add(rel_file)
        if scanned_files > MAX_SCAN_FILES_PER_PROJECT:
            break

    return (
        sorted(protected_caches),
        sorted(secret_or_oversize),
        sorted(oversize_only),
    )


def _load_threads_list(threads_json_path: str | None) -> list[dict[str, Any]]:
    if not threads_json_path:
        return []
    p = Path(threads_json_path).expanduser()
    if not p.exists():
        return []
    try:
        raw: Any = json.loads(p.read_text(encoding="utf-8", errors="replace").strip())
        if isinstance(raw, dict) and isinstance(raw.get("output"), str):
            raw = json.loads(raw["output"])
        if isinstance(raw, dict):
            items = raw.get("threads", [])
            return [t for t in items if isinstance(t, dict)] if isinstance(items, list) else []
        if isinstance(raw, list):
            return [t for t in raw if isinstance(t, dict)]
    except (OSError, json.JSONDecodeError):
        return []
    return []


def _project_is_threaded(proj: Path, threads: list[dict[str, Any]]) -> bool:
    if not threads:
        return False
    proj_resolved = proj.resolve()
    proj_norm = os.path.normcase(str(proj_resolved)).rstrip("\\/")
    home_norm = os.path.normcase(str(Path.home().resolve())).rstrip("\\/")
    proj_name_low = proj.name.lower()

    path_keys = (
        "cwd",
        "workspacePath",
        "projectPath",
        "worktreePath",
        "directory",
        "rootPath",
        "repoPath",
        "projectRoot",
    )

    for t in threads:
        if bool(t.get("settled", False)):
            continue
        candidate_paths: list[str] = []
        for k in path_keys:
            val = t.get(k)
            if isinstance(val, str) and val.strip():
                candidate_paths.append(val.strip())
        for nested_key in ("workspace", "project"):
            nested = t.get(nested_key)
            if isinstance(nested, str) and nested.strip():
                candidate_paths.append(nested.strip())
            elif isinstance(nested, dict):
                for sub_k in ("path", "cwd", "rootPath"):
                    sub_v = nested.get(sub_k)
                    if isinstance(sub_v, str) and sub_v.strip():
                        candidate_paths.append(sub_v.strip())

        for raw_p in candidate_paths:
            try:
                t_norm = os.path.normcase(str(Path(raw_p).expanduser().resolve())).rstrip("\\/")
            except OSError:
                continue
            if t_norm == proj_norm:
                return True
            if t_norm.startswith(proj_norm + os.sep):
                return True
            if t_norm != home_norm and proj_norm.startswith(t_norm + os.sep):
                return True

        proj_field = t.get("projectName")
        if isinstance(proj_field, str) and proj_field.strip().lower() == proj_name_low:
            return True
        if len(proj_name_low) >= 4:
            title = t.get("title")
            if isinstance(title, str) and re.search(
                rf"(?<![a-z0-9]){re.escape(proj_name_low)}(?![a-z0-9])", title.lower()
            ):
                return True
    return False


def _detect_project_markers(directory: Path) -> list[str]:
    markers: list[str] = []
    for name in PROJECT_FIXED_MARKERS:
        try:
            if (directory / name).exists():
                markers.append(name)
        except OSError:
            continue
    try:
        for item in sorted(directory.iterdir(), key=lambda p: p.name.lower()):
            if item.name.lower().endswith(".sln") and item.is_file():
                markers.append(item.name)
    except OSError:
        pass
    return markers


def _detect_git_state(proj: Path) -> tuple[str, str | None]:
    resolved_proj = proj.resolve()
    norm_proj = os.path.normcase(str(resolved_proj)).rstrip("\\/")
    res = run_git(proj, ["rev-parse", "--show-toplevel"])
    if res.returncode == 0 and res.stdout.strip():
        try:
            top = Path(res.stdout.strip()).resolve()
            norm_top = os.path.normcase(str(top)).rstrip("\\/")
            if norm_proj == norm_top:
                return "standalone_git", None
            if norm_proj.startswith(norm_top + os.sep):
                return "parent_git_collision", str(top)
        except OSError:
            pass
    if (proj / ".git").exists():
        return "corrupt_git", None
    return "unversioned", None


def _inspect_project(
    proj: Path,
    markers: list[str],
    max_file_bytes: int,
    threads: list[dict[str, Any]],
) -> dict[str, Any]:
    resolved = proj.resolve()
    git_state, colliding_root = _detect_git_state(resolved)
    has_head = False
    dirty_count = 0
    if git_state == "standalone_git":
        head_res = run_git(resolved, ["rev-parse", "--verify", "HEAD"])
        has_head = head_res.returncode == 0
        st_res = run_git(resolved, ["status", "--porcelain"])
        if st_res.returncode == 0:
            dirty_count = sum(1 for ln in st_res.stdout.splitlines() if ln.strip())

    protected_caches, secret_or_oversize, _ = inspect_project_tree(resolved, max_file_bytes)
    has_lean_lake = bool(
        (resolved / ".lake").exists()
        or "lakefile.lean" in markers
        or "lakefile.toml" in markers
        or (resolved / "lean-toolchain").exists()
    )
    return {
        "path": str(resolved),
        "name": resolved.name,
        "markers": markers,
        "git_state": git_state,
        "colliding_git_root": colliding_root,
        "has_head": has_head,
        "dirty_count": dirty_count,
        "has_lean_lake": has_lean_lake,
        "protected_caches": protected_caches,
        "secret_or_oversize_files": secret_or_oversize,
        "already_threaded": _project_is_threaded(resolved, threads),
    }


def _walk_for_projects(
    current: Path,
    depth: int,
    max_depth: int,
    seen_resolved: set[str],
    found: list[tuple[Path, list[str]]],
) -> int:
    try:
        resolved = current.resolve()
    except OSError:
        return 0
    norm_key = os.path.normcase(str(resolved)).rstrip("\\/")
    home_norm = os.path.normcase(str(Path.home().resolve())).rstrip("\\/")
    markers = _detect_project_markers(resolved)
    non_git_markers = [m for m in markers if m != ".git"]

    is_container_root = (depth == 0 or norm_key == home_norm) and not non_git_markers
    if markers and not is_container_root:
        if norm_key not in seen_resolved:
            seen_resolved.add(norm_key)
            found.append((resolved, markers))
        return 1

    child_count = 0
    if depth < max_depth:
        try:
            entries = sorted(resolved.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            entries = []
        for child in entries:
            try:
                if not child.is_dir() or child.is_symlink():
                    continue
            except OSError:
                continue
            c_low = child.name.lower()
            if c_low in SKIP_DESCENT_DIRS_LOWER:
                continue
            if c_low == "worktrees" and resolved.name.lower() == ".t3":
                continue
            child_count += _walk_for_projects(
                child, depth + 1, max_depth, seen_resolved, found
            )

    if markers and child_count == 0 and norm_key not in seen_resolved:
        seen_resolved.add(norm_key)
        found.append((resolved, markers))
        return 1
    return child_count


def cmd_scan_projects(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    max_file_bytes = int(float(args.max_file_mb) * BYTES_PER_MB)
    threads = _load_threads_list(args.threads_json)
    seen_resolved: set[str] = set()
    discovered: list[tuple[Path, list[str]]] = []

    for raw_root in args.roots:
        root_path = Path(raw_root).expanduser()
        if not root_path.exists() or not root_path.is_dir():
            continue
        _walk_for_projects(root_path, 0, int(args.max_depth), seen_resolved, discovered)

    projects = [
        _inspect_project(proj_path, markers, max_file_bytes, threads)
        for proj_path, markers in discovered
    ]
    return {
        "command": "scan-projects",
        "count": len(projects),
        "projects": projects,
    }, 0


def _escape_gitignore_literal(rel_posix: str) -> str:
    out: list[str] = []
    for idx, ch in enumerate(rel_posix):
        if idx == 0 and ch in ("#", "!"):
            out.append("\\" + ch)
        elif ch in ("*", "?", "[", "]"):
            out.append("\\" + ch)
        else:
            out.append(ch)
    res = "".join(out)
    if res.endswith(" "):
        res = res[:-1] + "\\ "
    return res


def _merge_gitignore_content(
    existing_text: str,
    extra_ignores: list[str],
    oversize_relpaths: list[str],
) -> str:
    lines = existing_text.splitlines() if existing_text else []
    seen: set[str] = {
        ln.strip() for ln in lines if ln.strip() and not ln.strip().startswith("#")
    }
    merged = list(lines)

    desired: list[str] = list(BASE_GITIGNORE_RULES)
    for pat in extra_ignores:
        if pat.strip():
            desired.append(pat.strip())
    for rel_p in oversize_relpaths:
        if rel_p.strip():
            cleaned_rel = rel_p.strip().lstrip("/")
            desired.append("/" + _escape_gitignore_literal(cleaned_rel))

    for entry in desired:
        if entry not in seen:
            merged.append(entry)
            seen.add(entry)

    last_env_wildcard = -1
    for idx, ln in enumerate(merged):
        if ln.strip() in (".env", ".env*", ".env.*"):
            last_env_wildcard = idx
    if last_env_wildcard >= 0:
        for tmpl_rule in ("!.env.example", "!.env.sample", "!.env.template"):
            last_tmpl = -1
            for idx, ln in enumerate(merged):
                if ln.strip() == tmpl_rule:
                    last_tmpl = idx
            if last_tmpl < last_env_wildcard:
                merged.append(tmpl_rule)

    return "\n".join(merged).rstrip() + "\n"


def _ensure_local_git_identity(root: Path) -> None:
    if os.name == "nt":
        run_git(root, ["config", "--local", "core.longpaths", "true"])
    name_res = run_git(root, ["config", "user.name"])
    if name_res.returncode != 0 or not name_res.stdout.strip():
        run_git(root, ["config", "--local", "user.name", "Overnight Preflight"])
    email_res = run_git(root, ["config", "user.email"])
    if email_res.returncode != 0 or not email_res.stdout.strip():
        run_git(root, ["config", "--local", "user.email", "overnight-preflight@localhost"])


def _find_unsafe_staged_paths(
    root: Path,
    rel_paths: list[str],
    max_file_bytes: int,
) -> list[str]:
    unsafe: list[str] = []
    for raw_p in rel_paths:
        rel_posix = raw_p.replace("\\", "/").strip("/")
        if not rel_posix:
            continue
        if is_secret_relpath(rel_posix):
            unsafe.append(rel_posix)
            continue
        fp = root / rel_posix
        try:
            if fp.exists() and fp.lstat().st_size > max_file_bytes:
                unsafe.append(rel_posix)
        except OSError:
            pass
    return sorted(set(unsafe))


def _verify_head_tree(root: Path, max_file_bytes: int) -> list[str]:
    res = run_git(root, ["ls-tree", "-r", "-l", "-z", "HEAD"])
    if res.returncode != 0:
        return ["git_ls_tree_failed"]
    unsafe: list[str] = []
    for entry in res.stdout.split("\0"):
        if not entry or "\t" not in entry:
            continue
        meta, rel_path = entry.split("\t", 1)
        rel_posix = rel_path.replace("\\", "/").strip("/")
        if is_secret_relpath(rel_posix):
            unsafe.append(rel_posix)
            continue
        meta_parts = meta.split()
        if len(meta_parts) >= 4 and meta_parts[3].isdigit():
            if int(meta_parts[3]) > max_file_bytes:
                unsafe.append(rel_posix)
    return sorted(set(unsafe))


def cmd_baseline_git(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    raw_dir = Path(args.project_dir).expanduser()
    dry_run = not bool(args.apply)
    date_str = str(args.date).strip() if args.date else datetime.now().strftime("%Y%m%d")
    tag_prefix = str(args.tag_prefix).strip().rstrip("-")
    tag_name = f"{tag_prefix}-{date_str}"
    max_file_bytes = int(float(args.max_file_mb) * BYTES_PER_MB)
    extra_ignores: list[str] = list(args.extra_ignore or [])
    errors: list[str] = []

    if not raw_dir.exists() or not raw_dir.is_dir():
        errors.append(f"Project directory does not exist: {raw_dir}")
        return {
            "command": "baseline-git",
            "path": str(raw_dir),
            "dry_run": dry_run,
            "parent_git_collision": False,
            "colliding_git_root": None,
            "initialized_git": False,
            "had_prior_head": False,
            "prior_head_sha": None,
            "dirty_before": False,
            "excluded_secrets_and_blobs": [],
            "protected_caches_preserved": [],
            "created_commit": False,
            "head_sha": None,
            "tag_name": tag_name,
            "tag_created": False,
            "tag_exists": False,
            "safety_verified": False,
            "errors": errors,
        }, 1

    root = raw_dir.resolve()
    git_state, colliding_root = _detect_git_state(root)
    parent_git_collision = git_state == "parent_git_collision"
    had_own_git = git_state == "standalone_git"
    if (root / ".git").exists() and not had_own_git:
        errors.append(
            f"Invalid or partial .git entry at {root / '.git'} (git_state={git_state}); refusing to mutate ancestor or corrupt repo."
        )
        return {
            "command": "baseline-git",
            "path": str(root),
            "dry_run": dry_run,
            "parent_git_collision": parent_git_collision,
            "colliding_git_root": colliding_root,
            "initialized_git": False,
            "had_prior_head": False,
            "prior_head_sha": None,
            "dirty_before": False,
            "excluded_secrets_and_blobs": [],
            "protected_caches_preserved": [],
            "created_commit": False,
            "head_sha": None,
            "tag_name": tag_name,
            "tag_created": False,
            "tag_exists": False,
            "safety_verified": False,
            "errors": errors,
        }, 1

    had_prior_head = False
    prior_head_sha: str | None = None
    dirty_before = False
    tag_exists = False

    if had_own_git:
        head_res = run_git(root, ["rev-parse", "--verify", "HEAD"])
        if head_res.returncode == 0 and head_res.stdout.strip():
            had_prior_head = True
            prior_head_sha = head_res.stdout.strip()
        st_res = run_git(root, ["status", "--porcelain"])
        if st_res.returncode == 0:
            dirty_before = bool(st_res.stdout.strip())
        if not had_prior_head and not dirty_before:
            try:
                dirty_before = any(p.name != ".git" for p in root.iterdir())
            except OSError:
                dirty_before = False
        tag_res = run_git(root, ["rev-parse", "-q", "--verify", f"refs/tags/{tag_name}"])
        tag_exists = tag_res.returncode == 0
    else:
        try:
            dirty_before = any(True for _ in root.iterdir())
        except OSError:
            dirty_before = False

    protected_caches, excluded_secrets_and_blobs, oversize_only = inspect_project_tree(
        root, max_file_bytes
    )

    if dry_run:
        safety_ok = True
        if had_own_git and had_prior_head:
            unsafe_existing = _verify_head_tree(root, max_file_bytes)
            if unsafe_existing:
                safety_ok = False
                errors.append(
                    f"Existing HEAD tracks forbidden files: {', '.join(unsafe_existing)}"
                )
        return {
            "command": "baseline-git",
            "path": str(root),
            "dry_run": True,
            "parent_git_collision": parent_git_collision,
            "colliding_git_root": colliding_root,
            "initialized_git": False,
            "had_prior_head": had_prior_head,
            "prior_head_sha": prior_head_sha,
            "dirty_before": dirty_before,
            "excluded_secrets_and_blobs": excluded_secrets_and_blobs,
            "protected_caches_preserved": protected_caches,
            "created_commit": False,
            "head_sha": prior_head_sha,
            "tag_name": tag_name,
            "tag_created": False,
            "tag_exists": tag_exists,
            "safety_verified": safety_ok,
            "errors": errors,
        }, (0 if safety_ok and not errors else 1)

    initialized_git = False
    created_commit = False
    tag_created = False

    if not had_own_git:
        init_res = run_git(root, ["init"])
        if init_res.returncode != 0 or not (root / ".git").exists():
            errors.append(f"git init failed: {init_res.stderr.strip() or init_res.stdout.strip()}")
            return {
                "command": "baseline-git",
                "path": str(root),
                "dry_run": False,
                "parent_git_collision": parent_git_collision,
                "colliding_git_root": colliding_root,
                "initialized_git": False,
                "had_prior_head": had_prior_head,
                "prior_head_sha": prior_head_sha,
                "dirty_before": dirty_before,
                "excluded_secrets_and_blobs": excluded_secrets_and_blobs,
                "protected_caches_preserved": protected_caches,
                "created_commit": False,
                "head_sha": prior_head_sha,
                "tag_name": tag_name,
                "tag_created": False,
                "tag_exists": tag_exists,
                "safety_verified": False,
                "errors": errors,
            }, 1
        initialized_git = True

    _ensure_local_git_identity(root)

    gi_path = root / ".gitignore"
    existing_gi = (
        gi_path.read_text(encoding="utf-8", errors="replace") if gi_path.exists() else ""
    )
    if had_prior_head:
        pre_unsafe_head = _verify_head_tree(root, max_file_bytes)
        if pre_unsafe_head:
            errors.append(f"Forbidden files already tracked in HEAD: {', '.join(pre_unsafe_head)}")
            return {
                "command": "baseline-git",
                "path": str(root),
                "dry_run": False,
                "parent_git_collision": parent_git_collision,
                "colliding_git_root": colliding_root,
                "initialized_git": initialized_git,
                "had_prior_head": had_prior_head,
                "prior_head_sha": prior_head_sha,
                "dirty_before": dirty_before,
                "excluded_secrets_and_blobs": excluded_secrets_and_blobs,
                "protected_caches_preserved": protected_caches,
                "created_commit": False,
                "head_sha": prior_head_sha,
                "tag_name": tag_name,
                "tag_created": False,
                "tag_exists": tag_exists,
                "safety_verified": False,
                "errors": errors,
            }, 1

    merged_gi = _merge_gitignore_content(existing_gi, extra_ignores, oversize_only)
    if not gi_path.exists() or merged_gi != existing_gi:
        gi_path.write_text(merged_gi, encoding="utf-8")

    post_st = run_git(root, ["status", "--porcelain"])
    has_changes = bool(post_st.stdout.strip()) if post_st.returncode == 0 else True

    if not had_prior_head or has_changes:
        add_res = run_git(root, ["add", "-A"])
        if add_res.returncode != 0:
            errors.append(f"git add failed: {add_res.stderr.strip() or add_res.stdout.strip()}")

        cached_res = run_git(root, ["diff", "--cached", "--name-only", "-z"])
        staged_paths = [p for p in cached_res.stdout.split("\0") if p]
        unsafe_staged = _find_unsafe_staged_paths(root, staged_paths, max_file_bytes)
        if unsafe_staged:
            if had_prior_head:
                run_git(root, ["reset", "HEAD"])
            else:
                run_git(root, ["rm", "-r", "--cached", "-f", "--", "."])
            errors.append(
                f"Blocked staging of forbidden secret or oversize files: {', '.join(unsafe_staged)}"
            )
            return {
                "command": "baseline-git",
                "path": str(root),
                "dry_run": False,
                "parent_git_collision": parent_git_collision,
                "colliding_git_root": colliding_root,
                "initialized_git": initialized_git,
                "had_prior_head": had_prior_head,
                "prior_head_sha": prior_head_sha,
                "dirty_before": dirty_before,
                "excluded_secrets_and_blobs": excluded_secrets_and_blobs,
                "protected_caches_preserved": protected_caches,
                "created_commit": False,
                "head_sha": prior_head_sha,
                "tag_name": tag_name,
                "tag_created": False,
                "tag_exists": tag_exists,
                "safety_verified": False,
                "errors": errors,
            }, 1

        if staged_paths and not errors:
            commit_res = run_git(
                root,
                ["commit", "-m", "chore(baseline): snapshot pre-overnight state for rollback"],
            )
            if commit_res.returncode != 0:
                errors.append(
                    f"git commit failed: {commit_res.stderr.strip() or commit_res.stdout.strip()}"
                )
            else:
                created_commit = True

    head_after = run_git(root, ["rev-parse", "--verify", "HEAD"])
    head_sha = head_after.stdout.strip() if head_after.returncode == 0 else None

    safety_verified = False
    if head_sha and not errors:
        unsafe_head = _verify_head_tree(root, max_file_bytes)
        if unsafe_head:
            errors.append(f"Forbidden files detected in HEAD: {', '.join(unsafe_head)}")
        else:
            safety_verified = True
    elif not head_sha:
        errors.append("Repository has no HEAD commit after baseline apply")

    for cache_rel in protected_caches:
        if not (root / cache_rel).exists():
            safety_verified = False
            errors.append(f"Protected cache missing after baseline: {cache_rel}")

    if head_sha and safety_verified:
        tag_chk = run_git(root, ["rev-parse", "-q", "--verify", f"refs/tags/{tag_name}"])
        if tag_chk.returncode == 0:
            tag_exists = True
            tag_created = False
        else:
            mk_tag = run_git(root, ["tag", tag_name])
            if mk_tag.returncode == 0:
                tag_created = True
                tag_exists = True
            else:
                errors.append(
                    f"git tag failed: {mk_tag.stderr.strip() or mk_tag.stdout.strip()}"
                )

    payload: dict[str, Any] = {
        "command": "baseline-git",
        "path": str(root),
        "dry_run": False,
        "parent_git_collision": parent_git_collision,
        "colliding_git_root": colliding_root,
        "initialized_git": initialized_git,
        "had_prior_head": had_prior_head,
        "prior_head_sha": prior_head_sha,
        "dirty_before": dirty_before,
        "excluded_secrets_and_blobs": excluded_secrets_and_blobs,
        "protected_caches_preserved": protected_caches,
        "created_commit": created_commit,
        "head_sha": head_sha,
        "tag_name": tag_name,
        "tag_created": tag_created,
        "tag_exists": tag_exists,
        "safety_verified": safety_verified,
        "errors": errors,
    }
    return payload, (0 if safety_verified and not errors else 1)


def verify_receipt(
    repo_path: Path,
    *,
    baseline_ref: str | None = None,
    require_delta: bool = True,
) -> dict[str, Any]:
    raw_root = Path(repo_path).expanduser()
    reasons: list[str] = []
    if not raw_root.exists() or not raw_root.is_dir():
        reasons.append(f"Repository path does not exist: {raw_root}")
        return {
            "command": "verify-receipt",
            "repo": str(raw_root),
            "head_sha": None,
            "clean_tree": False,
            "dirty_files": [],
            "baseline_ref_requested": baseline_ref,
            "baseline_ref": None,
            "require_delta": require_delta,
            "commit_count": 0,
            "has_commit_delta": False,
            "changed_files": [],
            "verified": False,
            "reasons": reasons,
        }

    root = raw_root.resolve()
    head_res = run_git(root, ["rev-parse", "HEAD"])
    head_sha = head_res.stdout.strip() if head_res.returncode == 0 and head_res.stdout.strip() else None
    if not head_sha:
        err = (head_res.stderr or head_res.stdout or "unknown git error").strip()
        reasons.append(f"Could not resolve HEAD: {err}")

    st_res = run_git(root, ["status", "--short"])
    if st_res.returncode != 0:
        dirty_files: list[str] = []
        clean_tree = False
        err = (st_res.stderr or st_res.stdout or "unknown git error").strip()
        reasons.append(f"git status --short failed: {err}")
    else:
        dirty_files = [ln.rstrip() for ln in st_res.stdout.splitlines() if ln.strip()]
        clean_tree = len(dirty_files) == 0
        if not clean_tree:
            reasons.append(f"Working tree is dirty ({len(dirty_files)} file(s))")

    baseline_ref_resolved: str | None = None
    baseline_missing = False
    if baseline_ref:
        chk = run_git(root, ["rev-parse", "--verify", f"{baseline_ref}^{{commit}}"])
        if chk.returncode == 0:
            baseline_ref_resolved = baseline_ref
        else:
            baseline_missing = True
            reasons.append(f"Requested baseline ref not found: {baseline_ref}")
    else:
        tag_res = run_git(root, ["tag", "--list", "backup/pre-overnight-*", "--sort=-creatordate"])
        if tag_res.returncode == 0:
            tags = [ln.strip() for ln in tag_res.stdout.splitlines() if ln.strip()]
            if tags:
                baseline_ref_resolved = tags[0]

    commit_count = 0
    changed_files: list[str] = []
    has_commit_delta = False
    if head_sha and baseline_ref_resolved:
        cnt_res = run_git(root, ["rev-list", "--count", f"{baseline_ref_resolved}..HEAD"])
        if cnt_res.returncode == 0 and cnt_res.stdout.strip().isdigit():
            commit_count = int(cnt_res.stdout.strip())
            has_commit_delta = commit_count > 0
        else:
            err = (cnt_res.stderr or cnt_res.stdout or "unknown git error").strip()
            reasons.append(f"git rev-list failed for {baseline_ref_resolved}..HEAD: {err}")
        diff_res = run_git(root, ["diff", "--name-only", f"{baseline_ref_resolved}..HEAD"])
        if diff_res.returncode == 0:
            changed_files = [ln.strip() for ln in diff_res.stdout.splitlines() if ln.strip()]
        if require_delta and not has_commit_delta:
            reasons.append(
                f"No commits since baseline {baseline_ref_resolved} (commit_count=0)"
            )

    verified = (
        bool(head_sha)
        and clean_tree
        and (not baseline_missing if require_delta else True)
        and (has_commit_delta if (require_delta and baseline_ref_resolved) else True)
    )
    return {
        "command": "verify-receipt",
        "repo": str(root),
        "head_sha": head_sha,
        "clean_tree": clean_tree,
        "dirty_files": dirty_files,
        "baseline_ref_requested": baseline_ref,
        "baseline_ref": baseline_ref_resolved,
        "require_delta": require_delta,
        "commit_count": commit_count,
        "has_commit_delta": has_commit_delta,
        "changed_files": changed_files,
        "verified": verified,
        "reasons": reasons,
    }


def cmd_verify_receipt(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    payload = verify_receipt(
        Path(args.repo),
        baseline_ref=args.baseline_ref,
        require_delta=not bool(args.no_require_delta),
    )
    return payload, (0 if payload["verified"] else 2)


def _parse_merge_tree_conflicts(output: str) -> list[str]:
    files: set[str] = set()
    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not line.startswith("CONFLICT ("):
            continue
        if "Merge conflict in " in line:
            path = line.split("Merge conflict in ", 1)[1].strip()
            if path:
                files.add(path)
            continue
        if " in the way of " in line:
            tail = line.split(" in the way of ", 1)[1]
            path = tail.split(" from ", 1)[0].strip()
            if path:
                files.add(path)
            continue
        if "): " in line:
            rest = line.split("): ", 1)[1].strip()
            match = re.match(r"^(.+?)\s+(?:deleted|modified|renamed|added)\b", rest)
            files.add(match.group(1).strip() if match else rest)
    return sorted(files)


def _normalize_branch_args(raw_branches: Sequence[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for item in raw_branches:
        for part in str(item).split(","):
            name = part.strip()
            if name and name not in seen:
                seen.add(name)
                out.append(name)
    return out


def check_clashes(repo_path: Path, branches: Sequence[str]) -> dict[str, Any]:
    raw_root = Path(repo_path).expanduser()
    branch_list = _normalize_branch_args(branches)
    warnings: list[str] = []
    clashes: list[dict[str, Any]] = []

    if not raw_root.exists() or not raw_root.is_dir():
        warnings.append(f"Repository path does not exist: {raw_root}")
        return {
            "command": "check-clashes",
            "repo": str(raw_root),
            "branches": branch_list,
            "pairs_checked": 0,
            "has_clashes": True,
            "clashes": clashes,
            "warnings": warnings,
        }

    root = raw_root.resolve()
    pairs_checked = 0
    has_clashes = False
    for b_a, b_b in combinations(branch_list, 2):
        pairs_checked += 1
        res = run_git(root, ["merge-tree", "--write-tree", b_a, b_b])
        if res.returncode == 0:
            continue
        if res.returncode == 1:
            combined = f"{res.stdout}\n{res.stderr}"
            conflicted_files = _parse_merge_tree_conflicts(combined)
            if not conflicted_files and res.stderr.strip():
                first_err = res.stderr.strip().splitlines()[0]
                warnings.append(f"git merge-tree error for {b_a} vs {b_b} (rc=1): {first_err}")
            clashes.append(
                {
                    "branch_a": b_a,
                    "branch_b": b_b,
                    "conflicted_files": conflicted_files,
                    "exit_code": 1,
                }
            )
            has_clashes = True
        else:
            err_text = (res.stderr or res.stdout or f"exit code {res.returncode}").strip()
            first_line = err_text.splitlines()[0] if err_text else f"exit code {res.returncode}"
            warnings.append(
                f"git merge-tree failed for {b_a} vs {b_b} (rc={res.returncode}): {first_line}"
            )
            clashes.append(
                {
                    "branch_a": b_a,
                    "branch_b": b_b,
                    "conflicted_files": [],
                    "exit_code": res.returncode,
                }
            )
            has_clashes = True

    return {
        "command": "check-clashes",
        "repo": str(root),
        "branches": branch_list,
        "pairs_checked": pairs_checked,
        "has_clashes": has_clashes,
        "clashes": clashes,
        "warnings": warnings,
    }


def cmd_check_clashes(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    payload = check_clashes(Path(args.repo), args.branches)
    return payload, (2 if payload["has_clashes"] or payload["warnings"] else 0)


def _render_human_output(payload: dict[str, Any]) -> str:
    cmd = payload.get("command")
    if cmd == "telemetry":
        lines = [
            (
                f"Telemetry [{payload['tier']}] mode={payload['ram_cap_mode']} "
                f"admission_allowed={payload['admission_allowed']}"
            ),
            (
                f"  RAM: {payload['avail_ram_gb']} / {payload['total_ram_gb']} GB "
                f"({payload['ram_used_percent']}% used)"
            ),
            (
                f"  Commit: {payload['avail_commit_gb']} / {payload['total_commit_gb']} GB "
                f"(pagefile={payload['pagefile_gb']} GB)"
            ),
            f"  Disk: {payload['free_disk_gb']} / {payload['total_disk_gb']} GB free",
        ]
        for w in payload.get("warnings", []):
            lines.append(f"  WARNING: {w}")
        return "\n".join(lines)
    if cmd == "scan-projects":
        lines = [f"Discovered {payload['count']} project(s):"]
        for p in payload.get("projects", []):
            lines.append(
                f"  - {p['name']} [{p['git_state']}] dirty={p['dirty_count']} path={p['path']}"
            )
        return "\n".join(lines)
    if cmd == "baseline-git":
        mode = "DRY-RUN" if payload.get("dry_run") else "APPLY"
        lines = [
            f"Baseline [{mode}] {payload.get('path')}",
            (
                f"  collision={payload.get('parent_git_collision')} "
                f"init={payload.get('initialized_git')} "
                f"commit={payload.get('created_commit')} "
                f"tag={payload.get('tag_name')} (exists={payload.get('tag_exists')}) "
                f"safe={payload.get('safety_verified')}"
            ),
        ]
        for err in payload.get("errors", []):
            lines.append(f"  ERROR: {err}")
        return "\n".join(lines)
    if cmd == "verify-receipt":
        status = "VERIFIED" if payload.get("verified") else "FAILED"
        lines = [
            f"Verify Receipt [{status}] {payload.get('repo')}",
            (
                f"  head={payload.get('head_sha')} clean={payload.get('clean_tree')} "
                f"baseline={payload.get('baseline_ref')} commits={payload.get('commit_count')}"
            ),
        ]
        for reason in payload.get("reasons", []):
            lines.append(f"  REASON: {reason}")
        return "\n".join(lines)
    if cmd == "check-clashes":
        status = "CLASHES" if payload.get("has_clashes") else "CLEAN"
        lines = [
            f"Check Clashes [{status}] {payload.get('repo')} (pairs={payload.get('pairs_checked')})"
        ]
        for clash in payload.get("clashes", []):
            files_str = ", ".join(clash.get("conflicted_files", [])) or "<none>"
            lines.append(
                f"  CLASH: {clash['branch_a']} vs {clash['branch_b']} "
                f"(rc={clash['exit_code']}): {files_str}"
            )
        for w in payload.get("warnings", []):
            lines.append(f"  WARNING: {w}")
        return "\n".join(lines)
    return json.dumps(payload, indent=2)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="overnight_preflight.py",
        description="Overnight preflight telemetry, project scanner, and git baseline guard.",
    )
    parser.add_argument(
        "--json",
        dest="_top_json",
        action="store_true",
        default=False,
        help="Output machine-readable JSON.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    p_tel = subparsers.add_parser("telemetry", help="Gather RAM, commit, disk, and top hogs.")
    p_tel.add_argument("--studio-status", default=None, help="Path to studio status.json.")
    p_tel.add_argument(
        "--no-studio-status",
        action="store_true",
        default=False,
        help="Disable automatic watchdog status.json detection.",
    )
    p_tel.add_argument("--drive", default=None, help="Drive or path to check disk space on.")
    p_tel.add_argument("--top", type=int, default=10, help="Number of top memory processes.")
    p_tel.add_argument("--min-ram-gb", type=float, default=3.5, help="Minimum available RAM GB.")
    p_tel.add_argument(
        "--min-commit-gb", type=float, default=8.0, help="Minimum available commit GB."
    )
    p_tel.add_argument("--min-disk-gb", type=float, default=15.0, help="Minimum free disk GB.")
    p_tel.add_argument(
        "--no-ram-cap",
        action="store_true",
        default=False,
        help="Uncap RAM/commit admission while keeping acute < 12.0 GB disk warning.",
    )
    p_tel.add_argument(
        "--fail-on-blocked",
        action="store_true",
        default=False,
        help="Exit non-zero when admission is blocked.",
    )
    p_tel.add_argument("--json", dest="_sub_json", action="store_true", default=False)

    p_scan = subparsers.add_parser("scan-projects", help="Scan workspace roots for projects.")
    p_scan.add_argument(
        "--roots",
        nargs="+",
        action="extend",
        required=True,
        help="Workspace root directories to scan.",
    )
    p_scan.add_argument("--max-depth", type=int, default=3, help="Maximum directory depth.")
    p_scan.add_argument("--threads-json", default=None, help="Optional T3 threads JSON path.")
    p_scan.add_argument(
        "--max-file-mb", type=float, default=25.0, help="Oversize file threshold in MB."
    )
    p_scan.add_argument("--json", dest="_sub_json", action="store_true", default=False)

    p_base = subparsers.add_parser(
        "baseline-git",
        help="Create or verify a safe rollback git baseline with secret/blob exclusion.",
    )
    p_base.add_argument("project_dir", help="Target project directory.")
    p_base.add_argument("--date", default=None, help="YYYYMMDD tag suffix override.")
    p_base.add_argument(
        "--tag-prefix",
        default="backup/pre-overnight",
        help="Git tag prefix before -YYYYMMDD.",
    )
    p_base.add_argument(
        "--max-file-mb", type=float, default=25.0, help="Oversize file cutoff in MB."
    )
    p_base.add_argument(
        "--extra-ignore",
        nargs="+",
        action="extend",
        default=[],
        help="Extra .gitignore entries to merge.",
    )
    mode_group = p_base.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Inspect only without modifying files or git state (default).",
    )
    mode_group.add_argument(
        "--apply",
        action="store_true",
        default=False,
        help="Apply git init/gitignore/commit/tag changes safely.",
    )
    p_base.add_argument("--json", dest="_sub_json", action="store_true", default=False)

    p_rec = subparsers.add_parser(
        "verify-receipt",
        help="Verify repo HEAD, clean working tree, and commit delta against night baseline.",
    )
    p_rec.add_argument("repo", help="Target git repository directory.")
    p_rec.add_argument(
        "--baseline-ref",
        default=None,
        help="Explicit baseline ref/tag (defaults to latest backup/pre-overnight-* tag).",
    )
    p_rec.add_argument(
        "--no-require-delta",
        action="store_true",
        default=False,
        help="Allow zero commits since baseline when verifying receipt.",
    )
    p_rec.add_argument("--json", dest="_sub_json", action="store_true", default=False)

    p_clash = subparsers.add_parser(
        "check-clashes",
        help="Check pairwise branch merge conflicts read-only via git merge-tree --write-tree.",
    )
    p_clash.add_argument("repo", help="Target git repository directory.")
    p_clash.add_argument(
        "--branches",
        action="append",
        required=True,
        help="Branch names to check pairwise (comma-separated or repeatable).",
    )
    p_clash.add_argument("--json", dest="_sub_json", action="store_true", default=False)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    emit_json = bool(getattr(args, "_top_json", False) or getattr(args, "_sub_json", False))

    if args.command == "telemetry":
        payload, rc = cmd_telemetry(args)
    elif args.command == "scan-projects":
        payload, rc = cmd_scan_projects(args)
    elif args.command == "baseline-git":
        payload, rc = cmd_baseline_git(args)
    elif args.command == "verify-receipt":
        payload, rc = cmd_verify_receipt(args)
    elif args.command == "check-clashes":
        payload, rc = cmd_check_clashes(args)
    else:
        parser.error(f"Unknown command: {args.command}")
        return 2

    if emit_json:
        print(json.dumps(payload, indent=2))
    else:
        print(_render_human_output(payload))
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
