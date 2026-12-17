#!/usr/bin/env python3
"""Native Windows 11 isolated Antigravity (emulated_antigravity) ACP/CLI wrapper."""

from __future__ import annotations

import argparse
import ctypes
import fnmatch
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import uuid
from typing import Any, Mapping, Sequence

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from control_plane.kit_config import KitConfig, load_config  # noqa: E402
from control_plane.sandbox_run import (  # noqa: E402
    BELOW_NORMAL_PRIORITY_CLASS,
    CREATE_SUSPENDED,
    CREATE_UNICODE_ENVIRONMENT,
    DEFAULT_MAX_PROCESSES,
    DEFAULT_MEM_MB,
    HANDLE_FLAG_INHERIT,
    JOB_OBJECT_LIMIT_ACTIVE_PROCESS,
    JOB_OBJECT_LIMIT_JOB_MEMORY,
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    JOB_OBJECT_LIMIT_PRIORITY_CLASS,
    JOB_OBJECT_LIMIT_PROCESS_MEMORY,
    STARTF_USESTDHANDLES,
    _is_sensitive_env_key,
    _rmtree_retry,
    close_handle,
    create_restricted_sandbox_token,
    create_sandbox_job_object,
    query_job_limits,
    terminate_job_object,
)

ALLOWED_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost"})
_CMD_WRAPPER_META_RE = re.compile(r'[&|<>%"\r\n^!]')

# Exact filenames / globs always blocked from isolated access.
BLOCKED_FILE_PATTERNS = (
    ".env",
    ".env.*",
    "cookies.json",
    "storagestate.json",
    "*.pem",
    "*.key",
    "*.pfx",
    "*.p12",
    "id_rsa",
    "id_ed25519",
    "dashboard.token",
)


class WorkspaceScopeError(ValueError):
    """Raised when a workspace or target path violates isolation boundaries."""


def resolve_default_agy_bin(cfg: KitConfig | None = None) -> Path:
    c = cfg or load_config()
    bin_name = "agy.cmd" if os.name == "nt" else "agy"
    candidates = (
        c.connector_install_dir / "bin" / bin_name,
        c.connector_install_dir / bin_name,
        c.connector_install_dir / "bin" / "agy.cmd",
        c.connector_install_dir / "agy.cmd",
    )
    for cand in candidates:
        if cand.is_file():
            return cand
    for name in ("agy.cmd", "agy.exe", "agy"):
        found = shutil.which(name)
        if found:
            return Path(found)
    return candidates[0]


def _norm_path(path: str | Path) -> str:
    raw = str(path).strip()
    if raw.startswith("\\\\"):
        return os.path.normcase(raw)
    try:
        resolved = os.path.realpath(os.path.abspath(raw))
    except OSError:
        resolved = os.path.abspath(raw)
    return os.path.normcase(os.path.normpath(resolved))


def get_blocked_sensitive_paths(
    user_home: Path | None = None,
    *,
    cfg: KitConfig | None = None,
) -> tuple[Path, ...]:
    home = user_home if user_home is not None else Path.home()
    c = cfg or load_config()
    return (
        home / ".ssh",
        home / ".t3",
        home / ".aws",
        home / ".azure",
        home / ".gnupg",
        home / ".always-on-t3",
        c.connector_install_dir / "profile",
        c.connector_install_dir / "profile-chrome",
        c.connector_install_dir / "profile-chromium",
        c.connector_install_dir / "profile-edge",
        c.browser_root_dir,
    )


def _is_subpath(child_norm: str, parent_norm: str) -> bool:
    try:
        return os.path.commonpath([child_norm, parent_norm]) == parent_norm
    except ValueError:
        return False


def _is_device_or_unc_path(raw: str) -> bool:
    s = raw.strip()
    return s.startswith("\\\\") or s.startswith("//") or s.lower().startswith("pipe:")


def validate_proxy_url(proxy_url: str) -> str:
    url = str(proxy_url or "").strip().rstrip("/")
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "http" or (parsed.hostname or "").lower() not in ALLOWED_LOOPBACK_HOSTS:
        raise ValueError(
            f"Proxy URL must be an http:// loopback endpoint (127.0.0.1 or localhost), got: {proxy_url!r}"
        )
    if parsed.port is None or not (1 <= parsed.port <= 65535):
        raise ValueError(f"Proxy URL must specify an explicit port, got: {proxy_url!r}")
    return url


def validate_workspace_root(
    workspace: str | Path,
    *,
    user_home: Path | None = None,
    extra_blocked: Sequence[Path] = (),
    cfg: KitConfig | None = None,
) -> Path:
    """Ensure the workspace root is a real directory that does not expose sensitive directories."""
    raw = str(workspace).strip()
    if not raw or _is_device_or_unc_path(raw):
        raise WorkspaceScopeError(f"Invalid or UNC/device workspace path: {workspace!r}")
    resolved = Path(os.path.realpath(os.path.abspath(raw)))
    if not resolved.exists() or not resolved.is_dir():
        raise WorkspaceScopeError(f"Workspace directory does not exist: {resolved}")

    ws_norm = _norm_path(resolved)
    home = user_home if user_home is not None else Path.home()
    home_norm = _norm_path(home)
    drive_root = _norm_path(resolved.anchor) if resolved.anchor else ""

    if ws_norm == drive_root or ws_norm == home_norm:
        raise WorkspaceScopeError(
            f"Workspace root is too broad and exposes sensitive user/system paths: {resolved}"
        )

    blocked = list(get_blocked_sensitive_paths(home, cfg=cfg)) + list(extra_blocked)
    for b in blocked:
        b_norm = _norm_path(b)
        if _is_subpath(ws_norm, b_norm) or _is_subpath(b_norm, ws_norm):
            raise WorkspaceScopeError(
                f"Workspace {resolved} overlaps blocked sensitive path {b}"
            )
    return resolved


def validate_target_path(
    workspace: str | Path,
    candidate: str | Path,
    *,
    user_home: Path | None = None,
    extra_blocked: Sequence[Path] = (),
    cfg: KitConfig | None = None,
) -> Path:
    """Verify candidate resolves strictly inside workspace and hits no blocked paths or secret patterns."""
    raw_cand = str(candidate).strip()
    if not raw_cand or _is_device_or_unc_path(raw_cand):
        raise WorkspaceScopeError(f"Blocked UNC/device path: {candidate!r}")

    ws_path = Path(os.path.realpath(os.path.abspath(str(workspace))))
    ws_norm = _norm_path(ws_path)

    cand_path = Path(raw_cand)
    if not cand_path.is_absolute():
        cand_path = ws_path / cand_path
    resolved = Path(os.path.realpath(os.path.abspath(str(cand_path))))
    cand_norm = _norm_path(resolved)

    if not _is_subpath(cand_norm, ws_norm):
        raise WorkspaceScopeError(
            f"Path escapes workspace boundary: {candidate!r} -> {resolved} (workspace: {ws_path})"
        )

    home = user_home if user_home is not None else Path.home()
    for b in list(get_blocked_sensitive_paths(home, cfg=cfg)) + list(extra_blocked):
        if _is_subpath(cand_norm, _norm_path(b)):
            raise WorkspaceScopeError(f"Path targets blocked sensitive directory: {b}")

    name_lower = resolved.name.lower()
    for pat in BLOCKED_FILE_PATTERNS:
        if fnmatch.fnmatch(name_lower, pat):
            raise WorkspaceScopeError(f"Path matches blocked secret filename pattern ({pat}): {resolved.name}")

    return resolved


def build_isolated_agy_env(
    sandbox_root: Path,
    *,
    workspace: Path,
    proxy_url: str | None = None,
    read_only: bool = False,
    no_network: bool = False,
    base_env: Mapping[str, str] | None = None,
    extra_env: Mapping[str, str] | None = None,
    cfg: KitConfig | None = None,
) -> tuple[dict[str, str], list[str]]:
    """Build a scrubbed environment with ephemeral TEMP/APPDATA and loopback-only gemproxy."""
    c = cfg or load_config()
    validated_proxy = validate_proxy_url(proxy_url if proxy_url is not None else c.gemproxy_url)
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

    overrides: dict[str, str] = {
        "TEMP": str(temp_dir),
        "TMP": str(temp_dir),
        "TMPDIR": str(temp_dir),
        "APPDATA": str(roaming),
        "LOCALAPPDATA": str(local),
        "XDG_CONFIG_HOME": str(xdg_cfg),
        "XDG_CACHE_HOME": str(xdg_cache),
        "XDG_DATA_HOME": str(xdg_data),
        "GOOGLE_GEMINI_BASE_URL": validated_proxy,
        "GEMINI_API_KEY": "local-proxy",
        "ISOLATED_AGY_SANDBOX": "1",
        "ISOLATED_AGY_WORKSPACE": str(workspace),
        "ISOLATED_AGY_READ_ONLY": "1" if read_only else "0",
        "ISOLATED_AGY_NO_NETWORK": "1" if no_network else "0",
    }
    if no_network:
        overrides.update({
            "HTTP_PROXY": "http://127.0.0.1:9",
            "HTTPS_PROXY": "http://127.0.0.1:9",
            "ALL_PROXY": "http://127.0.0.1:9",
            "http_proxy": "http://127.0.0.1:9",
            "https_proxy": "http://127.0.0.1:9",
            "all_proxy": "http://127.0.0.1:9",
            "NO_PROXY": "127.0.0.1,localhost",
            "no_proxy": "127.0.0.1,localhost",
            "GIT_HTTP_PROXY": "http://127.0.0.1:9",
            "PIP_NO_INDEX": "1",
            "NPM_CONFIG_OFFLINE": "true",
            "SANDBOX_NO_NETWORK_ENV": "1",
        })

    if os.name == "nt":
        upper_overrides = {k.upper() for k in overrides}
        for existing in list(cleaned):
            if existing.upper() in upper_overrides:
                del cleaned[existing]
    cleaned.update(overrides)

    if extra_env:
        for k, v in extra_env.items():
            cleaned[str(k)] = str(v)
    return cleaned, sorted(stripped)


def prepare_isolated_agy_dirs(
    sandbox_root: Path,
    *,
    workspace: Path,
    read_only: bool = False,
    no_network: bool = False,
) -> dict[str, Path]:
    """Create ephemeral app-data and gemini config directories with zero external MCP servers."""
    app_data_dir = sandbox_root / "app_data"
    gemini_dir = sandbox_root / "gemini"
    gemini_cfg_dir = gemini_dir / "config"
    for d in (app_data_dir, gemini_dir, gemini_cfg_dir):
        d.mkdir(parents=True, exist_ok=True)

    empty_mcp = {"mcpServers": {}}
    for mcp_path in (
        gemini_dir / "mcp_config.json",
        gemini_cfg_dir / "mcp_config.json",
        app_data_dir / "mcp_config.json",
    ):
        mcp_path.write_text(json.dumps(empty_mcp, indent=2) + "\n", encoding="utf-8")

    base_cfg = {"plugins": {}, "mcpServers": {}}
    (gemini_cfg_dir / "config.json").write_text(json.dumps(base_cfg, indent=2) + "\n", encoding="utf-8")

    settings_path = sandbox_root / "agy-settings.json"
    settings_payload = {
        "modelProvider": "gemini",
        "mcpServers": {},
        "isolation": {
            "workspace": str(workspace),
            "readOnly": bool(read_only),
            "noNetwork": bool(no_network),
        },
    }
    settings_path.write_text(json.dumps(settings_payload, indent=2) + "\n", encoding="utf-8")

    rules_lines = [
        "# Isolated Antigravity Session Policy",
        f"- Workspace root (strict boundary): `{workspace}`",
        "- Do NOT read, write, list, or traverse outside the workspace root.",
        "- Sensitive paths (`.ssh/`, `.t3/`, `.always-on-t3/`, `.env*`, keys, cookies) are strictly forbidden.",
        "- External MCP servers are disabled (zero MCP servers configured).",
    ]
    if read_only:
        rules_lines.append("- READ-ONLY MODE: Do NOT modify, create, or delete any workspace files.")
    if no_network:
        rules_lines.append("- NO-NETWORK MODE: Outbound internet/LAN access is disabled; only local gemproxy loopback is allowed.")
    (gemini_dir / "GEMINI.md").write_text("\n".join(rules_lines) + "\n", encoding="utf-8")

    return {
        "sandbox_root": sandbox_root,
        "app_data_dir": app_data_dir,
        "gemini_dir": gemini_dir,
        "settings_path": settings_path,
        "mcp_config_path": gemini_cfg_dir / "mcp_config.json",
    }


def rewrite_agy_args(
    agy_args: Sequence[str],
    *,
    workspace: Path,
    app_data_dir: Path,
    gemini_dir: Path,
    settings_path: Path,
    read_only: bool = False,
    user_home: Path | None = None,
) -> list[str]:
    """Rewrite agy/acp arguments to force isolated app-data/gemini dirs and reject outside --add-dir paths."""
    args = list(agy_args)
    is_probe = len(args) == 1 and args[0] in ("--version", "--help", "-h")
    is_acp = bool(args) and args[0] == "acp"

    cleaned: list[str] = []
    i = 0
    skip_value_flags = {
        "--app-data-dir",
        "--app_data_dir",
        "--gemini-dir",
        "--gemini_dir",
        "--settings",
    }
    while i < len(args):
        tok = args[i]
        if tok in skip_value_flags:
            i += 2
            continue
        if any(tok.startswith(f + "=") for f in skip_value_flags):
            i += 1
            continue
        if tok == "--add-dir":
            if i + 1 >= len(args):
                raise WorkspaceScopeError("--add-dir requires a path argument")
            target = validate_target_path(workspace, args[i + 1], user_home=user_home)
            cleaned.extend(["--add-dir", str(target)])
            i += 2
            continue
        if tok.startswith("--add-dir="):
            val = tok.split("=", 1)[1]
            target = validate_target_path(workspace, val, user_home=user_home)
            cleaned.append(f"--add-dir={target}")
            i += 1
            continue
        if read_only and tok == "--dangerously-skip-permissions":
            i += 1
            continue
        cleaned.append(tok)
        i += 1

    if is_probe:
        return cleaned

    if is_acp:
        injected = [
            "--app-data-dir", str(app_data_dir),
            "--gemini-dir", str(gemini_dir),
            "--disable-telemetry",
        ]
        if "--sandbox" not in cleaned:
            injected.append("--sandbox")
        return [cleaned[0], *injected, *cleaned[1:]]

    prefix = ["--settings", str(settings_path)]
    if "--sandbox" not in cleaned:
        prefix.append("--sandbox")
    if read_only and "--mode" not in cleaned:
        prefix.extend(["--mode", "plan"])
    return [*prefix, *cleaned]


def _build_windows_env_block(env: Mapping[str, str]) -> ctypes.Array[ctypes.c_wchar]:
    items = sorted(env.items(), key=lambda kv: kv[0].upper())
    joined = "\0".join(f"{k}={v}" for k, v in items) + "\0\0"
    return ctypes.create_unicode_buffer(joined)


def _spawn_in_job_windows(
    cmd: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
    job_handle: Any,
    token_handle: Any | None,
    token_method: str | None,
) -> tuple[int, dict[str, Any]]:
    from ctypes import wintypes as W
    from control_plane.sandbox_run import _ProcessInfo, _StartupInfoW

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)

    k32.GetStdHandle.argtypes = [W.DWORD]
    k32.GetStdHandle.restype = W.HANDLE
    k32.SetHandleInformation.argtypes = [W.HANDLE, W.DWORD, W.DWORD]
    k32.SetHandleInformation.restype = W.BOOL
    k32.AssignProcessToJobObject.argtypes = [W.HANDLE, W.HANDLE]
    k32.AssignProcessToJobObject.restype = W.BOOL
    k32.ResumeThread.argtypes = [W.HANDLE]
    k32.ResumeThread.restype = W.DWORD
    k32.WaitForSingleObject.argtypes = [W.HANDLE, W.DWORD]
    k32.WaitForSingleObject.restype = W.DWORD
    k32.GetExitCodeProcess.argtypes = [W.HANDLE, ctypes.POINTER(W.DWORD)]
    k32.GetExitCodeProcess.restype = W.BOOL
    k32.TerminateProcess.argtypes = [W.HANDLE, W.UINT]
    k32.TerminateProcess.restype = W.BOOL

    k32.CreateProcessW.argtypes = [
        W.LPCWSTR, W.LPWSTR, ctypes.c_void_p, ctypes.c_void_p,
        W.BOOL, W.DWORD, ctypes.c_void_p, W.LPCWSTR,
        ctypes.POINTER(_StartupInfoW), ctypes.POINTER(_ProcessInfo),
    ]
    k32.CreateProcessW.restype = W.BOOL

    advapi.CreateProcessAsUserW.argtypes = [
        W.HANDLE, W.LPCWSTR, W.LPWSTR, ctypes.c_void_p, ctypes.c_void_p,
        W.BOOL, W.DWORD, ctypes.c_void_p, W.LPCWSTR,
        ctypes.POINTER(_StartupInfoW), ctypes.POINTER(_ProcessInfo),
    ]
    advapi.CreateProcessAsUserW.restype = W.BOOL

    h_in = k32.GetStdHandle(W.DWORD(-10 & 0xFFFFFFFF))
    h_out = k32.GetStdHandle(W.DWORD(-11 & 0xFFFFFFFF))
    h_err = k32.GetStdHandle(W.DWORD(-12 & 0xFFFFFFFF))
    for h in (h_in, h_out, h_err):
        if h and h != W.HANDLE(-1 & 0xFFFFFFFF).value:
            k32.SetHandleInformation(h, HANDLE_FLAG_INHERIT, HANDLE_FLAG_INHERIT)

    si = _StartupInfoW()
    si.cb = ctypes.sizeof(_StartupInfoW)
    si.dwFlags = STARTF_USESTDHANDLES
    si.hStdInput = h_in
    si.hStdOutput = h_out
    si.hStdError = h_err
    pi = _ProcessInfo()

    if isinstance(cmd, str):
        cmdline = cmd
    elif (
        len(cmd) >= 4
        and str(cmd[1]).lower() == "/d"
        and str(cmd[2]).lower() == "/s"
        and str(cmd[3]).lower() == "/c"
    ):
        quoted = " ".join(f'"{tok}"' for tok in cmd[4:])
        cmdline = f'"{cmd[0]}" /d /s /c "{quoted}"'
    else:
        cmdline = subprocess.list2cmdline(list(cmd))
    cmdline_buf = ctypes.create_unicode_buffer(cmdline)
    env_block = _build_windows_env_block(env)
    flags = CREATE_SUSPENDED | CREATE_UNICODE_ENVIRONMENT

    token_applied = False
    token_fallback_reason: str | None = None
    created = False

    if token_handle:
        if advapi.CreateProcessAsUserW(
            token_handle, None, cmdline_buf, None, None, True, flags,
            ctypes.byref(env_block), str(cwd), ctypes.byref(si), ctypes.byref(pi),
        ):
            created = True
            token_applied = True
        else:
            err = ctypes.get_last_error()
            token_fallback_reason = f"CreateProcessAsUserW_winerr_{err}"
            cmdline_buf = ctypes.create_unicode_buffer(cmdline)

    if not created:
        if not k32.CreateProcessW(
            None, cmdline_buf, None, None, True, flags,
            ctypes.byref(env_block), str(cwd), ctypes.byref(si), ctypes.byref(pi),
        ):
            err = ctypes.get_last_error()
            raise OSError(f"CreateProcessW failed (winerr={err})")

    try:
        if job_handle:
            if not k32.AssignProcessToJobObject(job_handle, pi.hProcess):
                err = ctypes.get_last_error()
                k32.TerminateProcess(pi.hProcess, 1)
                raise OSError(f"AssignProcessToJobObject failed (winerr={err})")
        if k32.ResumeThread(pi.hThread) == 0xFFFFFFFF:
            err = ctypes.get_last_error()
            k32.TerminateProcess(pi.hProcess, 1)
            raise OSError(f"ResumeThread failed (winerr={err})")

        try:
            while True:
                wait_rc = k32.WaitForSingleObject(pi.hProcess, 250)
                if wait_rc == 0:
                    break
                if wait_rc == 0xFFFFFFFF:
                    raise OSError(f"WaitForSingleObject failed (winerr={ctypes.get_last_error()})")
        except KeyboardInterrupt:
            if job_handle:
                terminate_job_object(job_handle, 130)
            else:
                k32.TerminateProcess(pi.hProcess, 130)
            k32.WaitForSingleObject(pi.hProcess, 2000)
            return 130, {
                "pid": int(pi.dwProcessId),
                "token_method": token_method,
                "token_applied": token_applied,
                "token_fallback_reason": token_fallback_reason,
                "interrupted": True,
            }

        exit_code = W.DWORD(0)
        k32.GetExitCodeProcess(pi.hProcess, ctypes.byref(exit_code))
        return int(exit_code.value), {
            "pid": int(pi.dwProcessId),
            "token_method": token_method,
            "token_applied": token_applied,
            "token_fallback_reason": token_fallback_reason,
            "interrupted": False,
        }
    finally:
        close_handle(pi.hThread)
        close_handle(pi.hProcess)


def run_isolated_agy(
    agy_args: Sequence[str],
    *,
    workspace: str | Path | None = None,
    agy_bin: str | Path | None = None,
    proxy_url: str | None = None,
    mem_mb: float = DEFAULT_MEM_MB,
    max_procs: int = DEFAULT_MAX_PROCESSES,
    read_only: bool = False,
    no_network: bool = False,
    use_restricted_token: bool = True,
    low_integrity: bool = False,
    keep_sandbox: bool = False,
    dry_run: bool = False,
    telemetry_file: str | Path | None = None,
    base_env: Mapping[str, str] | None = None,
    cfg: KitConfig | None = None,
) -> tuple[int, dict[str, Any]]:
    """Execute agy inside a native Windows 11 isolated sandbox and return (exit_code, telemetry)."""
    c = cfg or load_config()
    ws_candidate = workspace if workspace is not None else os.getcwd()
    ws_path = validate_workspace_root(ws_candidate, cfg=c)
    validated_proxy = validate_proxy_url(proxy_url if proxy_url is not None else c.gemproxy_url)
    agy_path = Path(agy_bin) if agy_bin is not None else resolve_default_agy_bin(c)

    sandbox_root = Path(tempfile.mkdtemp(prefix=f"isolated-agy-{uuid.uuid4().hex[:8]}-"))
    job_handle = None
    token_handle = None
    started = time.monotonic()
    try:
        dirs = prepare_isolated_agy_dirs(
            sandbox_root,
            workspace=ws_path,
            read_only=read_only,
            no_network=no_network,
        )
        env, stripped_keys = build_isolated_agy_env(
            sandbox_root,
            workspace=ws_path,
            proxy_url=validated_proxy,
            read_only=read_only,
            no_network=no_network,
            base_env=base_env,
            cfg=c,
        )
        rewritten_args = rewrite_agy_args(
            agy_args,
            workspace=ws_path,
            app_data_dir=dirs["app_data_dir"],
            gemini_dir=dirs["gemini_dir"],
            settings_path=dirs["settings_path"],
            read_only=read_only,
        )

        if agy_path.suffix.lower() in (".cmd", ".bat"):
            gemproxy_candidates = (
                agy_path.parent / "gemproxy.py",
                agy_path.parent.parent / "gemproxy.py",
            )
            gemproxy_py = next((p for p in gemproxy_candidates if p.is_file()), None)
            if gemproxy_py is not None:
                cmd = [sys.executable, str(gemproxy_py), "agy", *rewritten_args]
            else:
                for tok in (str(agy_path), *rewritten_args):
                    if _CMD_WRAPPER_META_RE.search(tok):
                        raise ValueError(f"Unsafe cmd.exe metacharacter in argument for .cmd wrapper: {tok!r}")
                cmd = [os.environ.get("ComSpec", "cmd.exe"), "/d", "/s", "/c", str(agy_path), *rewritten_args]
        else:
            cmd = [str(agy_path), *rewritten_args]

        job_handle = create_sandbox_job_object(
            mem_mb=mem_mb,
            max_processes=max_procs,
            priority_class=BELOW_NORMAL_PRIORITY_CLASS,
        )
        job_limits = query_job_limits(job_handle)

        token_method: str | None = None
        token_note: str | None = None
        if use_restricted_token:
            token_handle, token_method, token_note = create_restricted_sandbox_token(
                low_integrity=low_integrity
            )
        else:
            token_note = "disabled_by_flag"

        telemetry: dict[str, Any] = {
            "workspace": str(ws_path),
            "agy_bin": str(agy_path),
            "proxy_url": validated_proxy,
            "read_only": bool(read_only),
            "no_network": bool(no_network),
            "sandbox_root": str(sandbox_root),
            "app_data_dir": str(dirs["app_data_dir"]),
            "gemini_dir": str(dirs["gemini_dir"]),
            "mcp_servers": [],
            "stripped_env_count": len(stripped_keys),
            "stripped_env_keys": stripped_keys,
            "command": cmd,
            "job_object": {
                "enabled": bool(job_handle),
                "limits": job_limits,
                "expected_flags": (
                    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                    | JOB_OBJECT_LIMIT_PROCESS_MEMORY
                    | JOB_OBJECT_LIMIT_JOB_MEMORY
                    | JOB_OBJECT_LIMIT_ACTIVE_PROCESS
                    | JOB_OBJECT_LIMIT_PRIORITY_CLASS
                ),
            },
            "token": {
                "requested": bool(use_restricted_token),
                "low_integrity_requested": bool(low_integrity),
                "method": token_method,
                "note": token_note,
                "applied": False,
                "fallback_reason": None,
            },
            "dry_run": bool(dry_run),
        }

        if dry_run:
            telemetry["exit_code"] = 0
            telemetry["duration_s"] = round(time.monotonic() - started, 4)
            if telemetry_file:
                Path(telemetry_file).write_text(json.dumps(telemetry, indent=2) + "\n", encoding="utf-8")
            return 0, telemetry

        if not agy_path.exists():
            raise FileNotFoundError(f"Target agy binary not found: {agy_path}")

        if os.name == "nt":
            rc, proc_info = _spawn_in_job_windows(
                cmd,
                cwd=ws_path,
                env=env,
                job_handle=job_handle,
                token_handle=token_handle,
                token_method=token_method,
            )
            telemetry["pid"] = proc_info["pid"]
            telemetry["token"]["applied"] = proc_info["token_applied"]
            telemetry["token"]["fallback_reason"] = proc_info["token_fallback_reason"]
            telemetry["job_object"]["peak_limits"] = query_job_limits(job_handle)
        else:
            proc = subprocess.run(cmd, cwd=str(ws_path), env=env, check=False)
            rc = proc.returncode

        telemetry["exit_code"] = rc
        telemetry["duration_s"] = round(time.monotonic() - started, 4)
        if telemetry_file:
            Path(telemetry_file).write_text(json.dumps(telemetry, indent=2) + "\n", encoding="utf-8")
        return rc, telemetry
    finally:
        if job_handle:
            terminate_job_object(job_handle, 0)
            close_handle(job_handle)
        if token_handle:
            close_handle(token_handle)
        if not keep_sandbox:
            _rmtree_retry(sandbox_root)


def _env_bool(name: str, default: bool = False) -> bool:
    val = os.environ.get(name)
    if val is None:
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


def _parse_cli(argv: Sequence[str], cfg: KitConfig) -> tuple[argparse.Namespace, list[str]]:
    default_bin = str(resolve_default_agy_bin(cfg))
    parser = argparse.ArgumentParser(
        prog="isolated_agy.py",
        description="Native Windows 11 isolated Antigravity (emulated_antigravity) wrapper for T3 Code.",
        add_help=False,
    )
    parser.add_argument("--isolated-help", action="store_true")
    parser.add_argument("--workspace", default=os.environ.get("ISOLATED_AGY_WORKSPACE"))
    parser.add_argument("--agy-bin", default=os.environ.get("ISOLATED_AGY_BIN", default_bin))
    parser.add_argument("--proxy-url", default=os.environ.get("ISOLATED_AGY_PROXY_URL", cfg.gemproxy_url))
    parser.add_argument("--mem-mb", type=float, default=float(os.environ.get("ISOLATED_AGY_MEM_MB", DEFAULT_MEM_MB)))
    parser.add_argument("--max-procs", type=int, default=int(os.environ.get("ISOLATED_AGY_MAX_PROCS", DEFAULT_MAX_PROCESSES)))
    parser.add_argument("--read-only", action="store_true", default=_env_bool("ISOLATED_AGY_READ_ONLY", False))
    parser.add_argument("--no-network", action="store_true", default=_env_bool("ISOLATED_AGY_NO_NETWORK", False))
    parser.add_argument("--low-integrity", action="store_true", default=_env_bool("ISOLATED_AGY_LOW_INTEGRITY", False))
    parser.add_argument("--no-restricted-token", action="store_true", default=False)
    parser.add_argument("--keep-sandbox", action="store_true", default=False)
    parser.add_argument("--dry-run", action="store_true", default=False)
    parser.add_argument("--print-telemetry", action="store_true", default=False)
    parser.add_argument("--telemetry-file", default=os.environ.get("ISOLATED_AGY_TELEMETRY_FILE"))

    raw = list(argv)
    if "--" in raw:
        idx = raw.index("--")
        ns = parser.parse_args(raw[:idx])
        rest = raw[idx + 1:]
    else:
        ns, rest = parser.parse_known_args(raw)
    return ns, rest


def main(argv: Sequence[str] | None = None) -> int:
    cfg = load_config()
    ns, agy_args = _parse_cli(sys.argv[1:] if argv is None else argv, cfg)
    if ns.isolated_help:
        print(
            "Usage: isolated_agy.py [--workspace DIR] [--read-only] [--no-network] "
            "[--mem-mb N] [--max-procs N] [--low-integrity] [--dry-run] [--print-telemetry] "
            "[--telemetry-file PATH] [--] <agy args...>"
        )
        return 0
    try:
        rc, telemetry = run_isolated_agy(
            agy_args,
            workspace=ns.workspace,
            agy_bin=ns.agy_bin,
            proxy_url=ns.proxy_url,
            mem_mb=ns.mem_mb,
            max_procs=ns.max_procs,
            read_only=ns.read_only,
            no_network=ns.no_network,
            use_restricted_token=not ns.no_restricted_token,
            low_integrity=ns.low_integrity,
            keep_sandbox=ns.keep_sandbox,
            dry_run=ns.dry_run,
            telemetry_file=ns.telemetry_file,
            cfg=cfg,
        )
    except (WorkspaceScopeError, ValueError, FileNotFoundError, OSError) as exc:
        sys.stderr.write(f"[isolated_agy] ERROR: {exc}\n")
        return 2
    if ns.print_telemetry or ns.dry_run:
        print(json.dumps(telemetry, indent=2))
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
