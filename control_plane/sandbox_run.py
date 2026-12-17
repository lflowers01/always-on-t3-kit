#!/usr/bin/env python3
"""Native Windows 11 isolated command runner primitives for always-on-t3-kit."""

from __future__ import annotations

import ctypes
import math
import os
from pathlib import Path
import shutil
import time
from typing import Any, Mapping

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
CREATE_SUSPENDED = 0x00000004 if os.name == "nt" else 0
CREATE_UNICODE_ENVIRONMENT = 0x00000400 if os.name == "nt" else 0

JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 0x00000008
JOB_OBJECT_LIMIT_PRIORITY_CLASS = 0x00000020
JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x00000100
JOB_OBJECT_LIMIT_JOB_MEMORY = 0x00000200
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9

TOKEN_ASSIGN_PRIMARY = 0x0001
TOKEN_DUPLICATE = 0x0002
TOKEN_QUERY = 0x0008
TOKEN_ADJUST_DEFAULT = 0x0080
TOKEN_ADJUST_SESSIONID = 0x0100
DISABLE_MAX_PRIVILEGE = 0x0001
TOKEN_INTEGRITY_LEVEL = 25
SE_GROUP_INTEGRITY = 0x00000020
LOW_INTEGRITY_SID = "S-1-16-4096"

SAFER_SCOPEID_USER = 2
SAFER_LEVELID_CONSTRAINED = 0x10000
SAFER_LEVEL_OPEN = 1

STARTF_USESTDHANDLES = 0x00000100
HANDLE_FLAG_INHERIT = 0x00000001
WAIT_TIMEOUT = 0x00000102

DEFAULT_MEM_MB = 2048
DEFAULT_TIMEOUT_S = 120.0
DEFAULT_MAX_PROCESSES = 32
MAX_OUTPUT_BYTES = 1024 * 1024

_SENSITIVE_SUBSTRS = (
    "SECRET", "TOKEN", "PASSWORD", "PASSWD", "API_KEY", "APIKEY", "PRIVATE_KEY",
    "ACCESS_KEY", "CREDENTIAL", "COOKIE", "SESSION", "AUTH_", "_AUTH",
    "SSH_AUTH_SOCK", "SSH_AGENT_PID", "GPG_AGENT_INFO",
    "GOOGLE_APPLICATION_CREDENTIALS", "T3_ACP_MCP_", "T3_KIT_",
)
_SENSITIVE_PREFIXES = (
    "AWS_", "AZURE_", "GCP_", "OPENAI_", "ANTHROPIC_", "GEMINI_",
    "GH_", "GITHUB_", "NPM_", "PYPI_", "STRIPE_", "TWILIO_",
    "SLACK_", "DISCORD_", "TELEGRAM_", "TWITTER_", "X_API_",
)


_SENSITIVE_EXACT = frozenset({"NTFY_URL", "DATABASE_URL", "REDIS_URL"})


def _is_sensitive_env_key(key: str, value: str | None = None) -> bool:
    u = key.upper()
    if u in _SENSITIVE_EXACT:
        return True
    if any(s in u for s in _SENSITIVE_SUBSTRS) or any(u.startswith(p) for p in _SENSITIVE_PREFIXES):
        return True
    if value is not None and u.endswith("_URL") and "@" in str(value):
        return True
    return False


def _validate_pos_num(value: Any, name: str, hi: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a positive number")
    v = float(value)
    if not math.isfinite(v) or v <= 0.0 or v > hi:
        raise ValueError(f"{name} must be in (0, {hi}]")
    return v


def _validate_pos_int(value: Any, name: str, hi: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1 or value > hi:
        raise ValueError(f"{name} must be an int in 1..{hi}")
    return value


def build_sandbox_env(
    sandbox_root: Path,
    *,
    base_env: Mapping[str, str] | None = None,
    no_network_env: bool = False,
    extra_env: Mapping[str, str] | None = None,
) -> tuple[dict[str, str], list[str]]:
    source = dict(os.environ if base_env is None else base_env)
    cleaned: dict[str, str] = {}
    stripped: list[str] = []
    for k, v in source.items():
        if _is_sensitive_env_key(k, v):
            stripped.append(k)
        else:
            cleaned[k] = v

    temp_dir = sandbox_root / "temp"
    roaming = sandbox_root / "appdata" / "roaming"
    local = sandbox_root / "appdata" / "local"
    xdg_cfg = sandbox_root / "xdg" / "config"
    xdg_cache = sandbox_root / "xdg" / "cache"
    xdg_data = sandbox_root / "xdg" / "data"
    for d in (temp_dir, roaming, local, xdg_cfg, xdg_cache, xdg_data):
        d.mkdir(parents=True, exist_ok=True)

    redirect = {
        "TEMP": str(temp_dir), "TMP": str(temp_dir), "TMPDIR": str(temp_dir),
        "APPDATA": str(roaming), "LOCALAPPDATA": str(local),
        "XDG_CONFIG_HOME": str(xdg_cfg), "XDG_CACHE_HOME": str(xdg_cache),
        "XDG_DATA_HOME": str(xdg_data), "T3_KIT_SANDBOX": "1",
    }
    if no_network_env:
        redirect.update({
            "HTTP_PROXY": "http://127.0.0.1:9", "HTTPS_PROXY": "http://127.0.0.1:9",
            "ALL_PROXY": "http://127.0.0.1:9", "http_proxy": "http://127.0.0.1:9",
            "https_proxy": "http://127.0.0.1:9", "all_proxy": "http://127.0.0.1:9",
            "NO_PROXY": "", "no_proxy": "", "GIT_HTTP_PROXY": "http://127.0.0.1:9",
            "PIP_NO_INDEX": "1", "NPM_CONFIG_OFFLINE": "true", "SANDBOX_NO_NETWORK_ENV": "1",
        })
    if os.name == "nt":
        uppers = {k.upper() for k in redirect}
        for existing in list(cleaned):
            if existing.upper() in uppers:
                del cleaned[existing]
    cleaned.update(redirect)
    if extra_env:
        for k, v in extra_env.items():
            cleaned[str(k)] = str(v)
    return cleaned, sorted(stripped)


def _rmtree_retry(path: Path, attempts: int = 8, delay_s: float = 0.1) -> bool:
    if not path.exists():
        return True
    for i in range(attempts):
        try:
            shutil.rmtree(path)
            return True
        except OSError:
            if i + 1 < attempts:
                time.sleep(delay_s)
    return not path.exists()


if os.name == "nt":
    from ctypes import wintypes as W

    class _BasicLimitInfo(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", W.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", W.DWORD),
            ("Affinity", ctypes.c_size_t), ("PriorityClass", W.DWORD), ("SchedulingClass", W.DWORD),
        ]

    class _IoCounters(ctypes.Structure):
        _fields_ = [(n, ctypes.c_ulonglong) for n in ("r_op", "w_op", "o_op", "r_tr", "w_tr", "o_tr")]

    class _ExtendedLimitInfo(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _BasicLimitInfo), ("IoInfo", _IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    class _SecurityAttributes(ctypes.Structure):
        _fields_ = [("nLength", W.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p), ("bInheritHandle", W.BOOL)]

    class _StartupInfoW(ctypes.Structure):
        _fields_ = [
            ("cb", W.DWORD), ("lpReserved", W.LPWSTR), ("lpDesktop", W.LPWSTR), ("lpTitle", W.LPWSTR),
            ("dwX", W.DWORD), ("dwY", W.DWORD), ("dwXSize", W.DWORD), ("dwYSize", W.DWORD),
            ("dwXCountChars", W.DWORD), ("dwYCountChars", W.DWORD), ("dwFillAttribute", W.DWORD),
            ("dwFlags", W.DWORD), ("wShowWindow", W.WORD), ("cbReserved2", W.WORD),
            ("lpReserved2", ctypes.c_void_p), ("hStdInput", W.HANDLE), ("hStdOutput", W.HANDLE), ("hStdError", W.HANDLE),
        ]

    class _ProcessInfo(ctypes.Structure):
        _fields_ = [("hProcess", W.HANDLE), ("hThread", W.HANDLE), ("dwProcessId", W.DWORD), ("dwThreadId", W.DWORD)]

    class _SidAndAttributes(ctypes.Structure):
        _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", W.DWORD)]

    class _TokenMandatoryLabel(ctypes.Structure):
        _fields_ = [("Label", _SidAndAttributes)]


def close_handle(handle: Any) -> None:
    if os.name == "nt" and handle:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CloseHandle.argtypes = [W.HANDLE]
        k32.CloseHandle.restype = W.BOOL
        k32.CloseHandle(handle)


def create_sandbox_job_object(
    mem_mb: float = DEFAULT_MEM_MB,
    max_processes: int = DEFAULT_MAX_PROCESSES,
    priority_class: int = BELOW_NORMAL_PRIORITY_CLASS,
) -> Any:
    mem_val = _validate_pos_num(mem_mb, "mem_mb", 65536.0)
    proc_cap = _validate_pos_int(max_processes, "max_processes", 1024)
    prio = _validate_pos_int(priority_class, "priority_class", 0x00100000)
    if os.name != "nt":
        return None
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, W.LPCWSTR]
    k32.CreateJobObjectW.restype = W.HANDLE
    k32.SetInformationJobObject.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD]
    k32.SetInformationJobObject.restype = W.BOOL
    job = k32.CreateJobObjectW(None, None)
    if not job:
        raise OSError(f"CreateJobObjectW failed (winerr={ctypes.get_last_error()})")
    mem_bytes = int(mem_val * 1024 * 1024)
    info = _ExtendedLimitInfo()
    info.BasicLimitInformation.LimitFlags = (
        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_PROCESS_MEMORY
        | JOB_OBJECT_LIMIT_JOB_MEMORY | JOB_OBJECT_LIMIT_ACTIVE_PROCESS | JOB_OBJECT_LIMIT_PRIORITY_CLASS
    )
    info.BasicLimitInformation.ActiveProcessLimit = proc_cap
    info.BasicLimitInformation.PriorityClass = prio
    info.ProcessMemoryLimit = mem_bytes
    info.JobMemoryLimit = mem_bytes
    if not k32.SetInformationJobObject(job, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION, ctypes.byref(info), ctypes.sizeof(info)):
        err = ctypes.get_last_error()
        close_handle(job)
        raise OSError(f"SetInformationJobObject failed (winerr={err})")
    return job


def query_job_limits(job_handle: Any) -> dict[str, Any] | None:
    if os.name != "nt" or not job_handle:
        return None
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.QueryInformationJobObject.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD, ctypes.POINTER(W.DWORD)]
    k32.QueryInformationJobObject.restype = W.BOOL
    info = _ExtendedLimitInfo()
    ret_len = W.DWORD(0)
    if not k32.QueryInformationJobObject(job_handle, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION, ctypes.byref(info), ctypes.sizeof(info), ctypes.byref(ret_len)):
        return None
    return {
        "limit_flags": int(info.BasicLimitInformation.LimitFlags),
        "active_process_limit": int(info.BasicLimitInformation.ActiveProcessLimit),
        "priority_class": int(info.BasicLimitInformation.PriorityClass),
        "process_memory_limit_bytes": int(info.ProcessMemoryLimit),
        "job_memory_limit_bytes": int(info.JobMemoryLimit),
        "peak_process_memory_bytes": int(info.PeakProcessMemoryUsed),
        "peak_job_memory_bytes": int(info.PeakJobMemoryUsed),
    }


def terminate_job_object(job_handle: Any, exit_code: int = 124) -> bool:
    if os.name != "nt" or not job_handle:
        return False
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.TerminateJobObject.argtypes = [W.HANDLE, W.UINT]
    k32.TerminateJobObject.restype = W.BOOL
    return bool(k32.TerminateJobObject(job_handle, int(exit_code)))


def _apply_low_integrity(token_handle: Any) -> tuple[bool, str]:
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi.ConvertStringSidToSidW.argtypes = [W.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
    advapi.ConvertStringSidToSidW.restype = W.BOOL
    advapi.GetLengthSid.argtypes = [ctypes.c_void_p]
    advapi.GetLengthSid.restype = W.DWORD
    advapi.SetTokenInformation.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD]
    advapi.SetTokenInformation.restype = W.BOOL
    k32.LocalFree.argtypes = [ctypes.c_void_p]
    k32.LocalFree.restype = ctypes.c_void_p
    sid_ptr = ctypes.c_void_p()
    if not advapi.ConvertStringSidToSidW(LOW_INTEGRITY_SID, ctypes.byref(sid_ptr)):
        return False, f"ConvertStringSidToSidW_winerr_{ctypes.get_last_error()}"
    try:
        tml = _TokenMandatoryLabel()
        tml.Label.Sid = sid_ptr
        tml.Label.Attributes = SE_GROUP_INTEGRITY
        size = ctypes.sizeof(_TokenMandatoryLabel) + int(advapi.GetLengthSid(sid_ptr))
        if not advapi.SetTokenInformation(token_handle, TOKEN_INTEGRITY_LEVEL, ctypes.byref(tml), size):
            return False, f"SetTokenInformation_winerr_{ctypes.get_last_error()}"
        return True, "low_integrity"
    finally:
        k32.LocalFree(sid_ptr)


def create_restricted_sandbox_token(low_integrity: bool = False) -> tuple[Any | None, str | None, str | None]:
    if os.name != "nt":
        return None, None, "non_windows"
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    k32.GetCurrentProcess.restype = W.HANDLE
    advapi.OpenProcessToken.argtypes = [W.HANDLE, W.DWORD, ctypes.POINTER(W.HANDLE)]
    advapi.OpenProcessToken.restype = W.BOOL
    advapi.CreateRestrictedToken.argtypes = [
        W.HANDLE, W.DWORD, W.DWORD, ctypes.c_void_p, W.DWORD, ctypes.c_void_p, W.DWORD, ctypes.c_void_p, ctypes.POINTER(W.HANDLE),
    ]
    advapi.CreateRestrictedToken.restype = W.BOOL

    proc_token = W.HANDLE()
    access = TOKEN_DUPLICATE | TOKEN_ASSIGN_PRIMARY | TOKEN_QUERY | TOKEN_ADJUST_DEFAULT | TOKEN_ADJUST_SESSIONID
    if not advapi.OpenProcessToken(k32.GetCurrentProcess(), access, ctypes.byref(proc_token)):
        return None, None, f"OpenProcessToken_winerr_{ctypes.get_last_error()}"

    restricted = W.HANDLE()
    method: str | None = None
    notes: list[str] = []
    try:
        if advapi.CreateRestrictedToken(proc_token, DISABLE_MAX_PRIVILEGE, 0, None, 0, None, 0, None, ctypes.byref(restricted)):
            method = "restricted_token"
        else:
            notes.append(f"CreateRestrictedToken_winerr_{ctypes.get_last_error()}")
            advapi.SaferCreateLevel.argtypes = [W.DWORD, W.DWORD, W.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
            advapi.SaferCreateLevel.restype = W.BOOL
            advapi.SaferComputeTokenFromLevel.argtypes = [ctypes.c_void_p, W.HANDLE, ctypes.POINTER(W.HANDLE), W.DWORD, ctypes.c_void_p]
            advapi.SaferComputeTokenFromLevel.restype = W.BOOL
            advapi.SaferCloseLevel.argtypes = [ctypes.c_void_p]
            advapi.SaferCloseLevel.restype = W.BOOL
            lvl = ctypes.c_void_p()
            if advapi.SaferCreateLevel(SAFER_SCOPEID_USER, SAFER_LEVELID_CONSTRAINED, SAFER_LEVEL_OPEN, ctypes.byref(lvl), None):
                try:
                    if advapi.SaferComputeTokenFromLevel(lvl, proc_token, ctypes.byref(restricted), 0, None):
                        method = "safer_token"
                    else:
                        notes.append(f"SaferComputeTokenFromLevel_winerr_{ctypes.get_last_error()}")
                finally:
                    advapi.SaferCloseLevel(lvl)
            else:
                notes.append(f"SaferCreateLevel_winerr_{ctypes.get_last_error()}")
    finally:
        close_handle(proc_token)

    if not restricted or not method:
        return None, None, "; ".join(notes) or "token_creation_failed"
    if low_integrity:
        ok_li, detail = _apply_low_integrity(restricted)
        if ok_li:
            method = f"{method}+low_integrity"
        else:
            notes.append(detail)
    return restricted, method, ("; ".join(notes) if notes else None)
