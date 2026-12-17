#!/usr/bin/env python3
"""Fast, secure file/folder sync to a configured peer host over Tailscale SSH."""

from __future__ import annotations

from dataclasses import dataclass
import fnmatch
import gzip
import io
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import time
from typing import Any, Callable, Sequence

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from control_plane.kit_config import KitConfig, expand_path, load_config  # noqa: E402

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

DEFAULT_SSH_PORT = 22
DEFAULT_SSH_KEY_CANDIDATES = ("id_ed25519", "id_rsa")

DEFAULT_EXCLUDE_DIRS = frozenset({
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    "dist",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
})
DEFAULT_EXCLUDE_GLOBS: tuple[str, ...] = ("*.pyc", "*.pyo")
GIT_DIR_NAME = ".git"

HARD_BLOCK_FILENAMES = frozenset({
    "cookies.json",
    "storagestate.json",
    "accounts.json",
    "id_rsa",
    "id_ed25519",
})
HARD_BLOCK_EXTENSIONS = frozenset({".pem", ".key", ".pfx", ".p12", ".age", ".dpapi"})
HARD_BLOCK_GLOBS: tuple[str, ...] = ("*.sqlite", "*.sqlite*")

_WIN_ABS_PATH_RE = re.compile(r"^[A-Za-z]:[/\\]")
_UNSAFE_PATH_CHARS_RE = re.compile(r'[&|;$"`\'<>%\r\n]')

StreamExecutor = Callable[
    [Sequence[str], Callable[[io.BufferedIOBase], None], float],
    tuple[int, str, str, int],
]


class SecurityBlockError(ValueError):
    """Raised when a sync target itself violates a hard security block."""

    def __init__(self, path: str, reason: str) -> None:
        super().__init__(f"Security block ({reason}): {path}")
        self.path = path
        self.reason = reason


@dataclass(frozen=True)
class SyncEntry:
    abs_path: Path
    arcname: str
    size_bytes: int


@dataclass(frozen=True)
class SyncPlan:
    source: Path
    is_file: bool
    entries: tuple[SyncEntry, ...]
    total_bytes: int
    excluded_count: int
    blocked_paths: tuple[str, ...]


def check_security_block(
    rel_parts: Sequence[str],
    abs_parts: Sequence[str] | None = None,
    is_dir: bool = False,
) -> str | None:
    """Return a hard-block reason string if path is forbidden, else None."""
    if not rel_parts:
        return None
    leaf = rel_parts[-1].lower()
    if not is_dir:
        if leaf.startswith(".env"):
            return "blocked_env_file"
        if leaf in HARD_BLOCK_FILENAMES:
            return "blocked_secret_file"
        for ext in HARD_BLOCK_EXTENSIONS:
            if leaf.endswith(ext):
                return "blocked_key_or_cert"
        for pat in HARD_BLOCK_GLOBS:
            if fnmatch.fnmatch(leaf, pat):
                return "blocked_database_file"
    return None


def _matches_exclude(
    name: str,
    rel_posix: str,
    *,
    is_dir: bool,
    include_git: bool,
    extra_excludes: Sequence[str],
) -> bool:
    lower = name.lower()
    if is_dir:
        if not include_git and lower == GIT_DIR_NAME:
            return True
        if lower in DEFAULT_EXCLUDE_DIRS:
            return True
    else:
        for pat in DEFAULT_EXCLUDE_GLOBS:
            if fnmatch.fnmatch(lower, pat):
                return True
    for pat in extra_excludes:
        if fnmatch.fnmatch(name, pat) or fnmatch.fnmatch(rel_posix, pat):
            return True
    return False


def resolve_remote_dest(
    source: Path,
    dest: str | None = None,
    desktop_root: str = "",
) -> str:
    """Resolve and validate the target directory on the peer host."""
    root = (desktop_root or "").strip().replace("\\", "/").rstrip("/")
    is_win_root = bool(_WIN_ABS_PATH_RE.match(root))
    is_posix_root = root.startswith("/") and len(root) > 1
    if (not is_win_root and not is_posix_root) or _UNSAFE_PATH_CHARS_RE.search(root):
        raise ValueError(f"Invalid remote sync root: {desktop_root!r}")

    if is_win_root:
        root_drive = root[:2].lower()
        root_parts = [p for p in root[2:].split("/") if p not in ("", ".")]
        if any(p == ".." for p in root_parts):
            raise ValueError(f"Invalid remote sync root: {desktop_root!r}")
    else:
        root_drive = ""
        root_parts = [p for p in root.split("/") if p not in ("", ".")]
        if not root_parts or any(p == ".." for p in root_parts):
            raise ValueError(f"Invalid remote sync root: {desktop_root!r}")

    if dest is None or not str(dest).strip():
        if source.is_dir():
            name = source.name
            if not name or _UNSAFE_PATH_CHARS_RE.search(name):
                raise ValueError(f"Unsafe source directory name: {name!r}")
            return f"{root}/{name}"
        return root

    raw = str(dest).strip()
    if _UNSAFE_PATH_CHARS_RE.search(raw):
        raise ValueError(f"Unsafe characters in --dest: {dest!r}")
    norm = raw.replace("\\", "/")

    if _WIN_ABS_PATH_RE.match(norm):
        if not is_win_root:
            raise ValueError(f"Absolute --dest must be inside remote sync root {root!r}: {dest!r}")
        drive, rest = norm[:2], norm[2:]
        parts = [p for p in rest.split("/") if p not in ("", ".")]
        if any(p == ".." for p in parts):
            raise ValueError(f"Path traversal ('..') not allowed in --dest: {dest!r}")
        if drive.lower() != root_drive or [p.lower() for p in parts[: len(root_parts)]] != [p.lower() for p in root_parts]:
            raise ValueError(f"--dest escapes remote sync root {root!r}: {dest!r}")
        return f"{drive}/{'/'.join(parts)}" if parts else f"{drive}/"

    if norm.startswith("/"):
        if not is_posix_root:
            raise ValueError(f"Relative --dest must not start with '/': {dest!r}")
        parts = [p for p in norm.split("/") if p not in ("", ".")]
        if not parts or any(p == ".." for p in parts):
            raise ValueError(f"Invalid absolute --dest: {dest!r}")
        if parts[: len(root_parts)] != root_parts:
            raise ValueError(f"--dest escapes remote sync root {root!r}: {dest!r}")
        return "/" + "/".join(parts)

    parts = [p for p in norm.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts) or ":" in parts[0]:
        raise ValueError(f"Invalid relative --dest: {dest!r}")
    return f"{root}/{'/'.join(parts)}"


def plan_sync(
    source_path: str | Path,
    *,
    include_git: bool = False,
    extra_excludes: Sequence[str] = (),
) -> SyncPlan:
    """Walk source_path, applying default excludes and hard security blocks."""
    src = Path(source_path).expanduser().resolve()
    if not src.exists():
        raise FileNotFoundError(f"Source path does not exist: {src}")

    src_reason = check_security_block(
        (src.name,),
        abs_parts=src.parts,
        is_dir=src.is_dir(),
    )
    if src_reason is not None:
        raise SecurityBlockError(str(src), src_reason)

    if src.is_file():
        size = src.stat().st_size
        entry = SyncEntry(abs_path=src, arcname=src.name, size_bytes=size)
        return SyncPlan(
            source=src,
            is_file=True,
            entries=(entry,),
            total_bytes=size,
            excluded_count=0,
            blocked_paths=(),
        )

    entries: list[SyncEntry] = []
    blocked_paths: list[str] = []
    excluded_count = 0
    total_bytes = 0

    for dirpath, dirnames, filenames in os.walk(src, topdown=True, followlinks=False):
        cur_dir = Path(dirpath)
        rel_dir = cur_dir.relative_to(src)
        rel_dir_parts = () if rel_dir == Path(".") else rel_dir.parts

        kept_dirs: list[str] = []
        for dname in sorted(dirnames):
            d_rel_parts = (*rel_dir_parts, dname)
            d_rel_posix = "/".join(d_rel_parts)
            d_abs = cur_dir / dname
            if d_abs.is_symlink():
                excluded_count += 1
                continue
            reason = check_security_block(d_rel_parts, abs_parts=d_abs.parts, is_dir=True)
            if reason is not None:
                blocked_paths.append(d_rel_posix + "/")
                continue
            if _matches_exclude(
                dname,
                d_rel_posix,
                is_dir=True,
                include_git=include_git,
                extra_excludes=extra_excludes,
            ):
                excluded_count += 1
                continue
            kept_dirs.append(dname)
        dirnames[:] = kept_dirs

        for fname in sorted(filenames):
            f_rel_parts = (*rel_dir_parts, fname)
            f_rel_posix = "/".join(f_rel_parts)
            f_abs = cur_dir / fname
            if f_abs.is_symlink():
                excluded_count += 1
                continue
            reason = check_security_block(f_rel_parts, abs_parts=f_abs.parts, is_dir=False)
            if reason is not None:
                blocked_paths.append(f_rel_posix)
                continue
            if _matches_exclude(
                fname,
                f_rel_posix,
                is_dir=False,
                include_git=include_git,
                extra_excludes=extra_excludes,
            ):
                excluded_count += 1
                continue
            try:
                size = f_abs.stat().st_size
            except OSError:
                excluded_count += 1
                continue
            entries.append(SyncEntry(abs_path=f_abs, arcname=f_rel_posix, size_bytes=size))
            total_bytes += size

    return SyncPlan(
        source=src,
        is_file=False,
        entries=tuple(entries),
        total_bytes=total_bytes,
        excluded_count=excluded_count,
        blocked_paths=tuple(blocked_paths),
    )


def resolve_default_ssh_key(
    explicit: Path | str | None = None,
    home: Path | None = None,
    *,
    cfg: KitConfig | None = None,
) -> Path | None:
    if explicit is not None and str(explicit).strip():
        return expand_path(explicit)
    c = cfg or load_config()
    if c.peer_ssh_key:
        cand = expand_path(c.peer_ssh_key)
        if cand.is_file():
            return cand
    base_home = home or Path.home()
    ssh_dir = base_home / ".ssh"
    for name in DEFAULT_SSH_KEY_CANDIDATES:
        cand = ssh_dir / name
        if cand.is_file():
            return cand
    return None


def build_ssh_extract_cmd(
    *,
    host: str,
    user: str | None,
    remote_dest: str,
    ssh_port: int = DEFAULT_SSH_PORT,
    ssh_key: Path | None = None,
    connect_timeout_s: int = 10,
) -> list[str]:
    """Build the OpenSSH command that ensures remote_dest exists and extracts a gzipped tar from stdin."""
    clean_host = (host or "").strip()
    clean_user = (user or "").strip() if user else ""
    if not clean_host or clean_host.startswith("-") or re.search(r"[\s;&|`$<>'\"\r\n]", clean_host):
        raise ValueError(f"Invalid SSH host: {host!r}")
    if clean_user and (clean_user.startswith("-") or re.search(r"[\s;&|`$<>'\"\r\n@]", clean_user)):
        raise ValueError(f"Invalid SSH user: {user!r}")
    if _UNSAFE_PATH_CHARS_RE.search(remote_dest):
        raise ValueError(f"Unsafe characters in remote_dest: {remote_dest!r}")
    target = f"{clean_user}@{clean_host}" if clean_user and "@" not in clean_host else clean_host
    remote_script = (
        "import os,subprocess,sys; "
        "d=sys.argv[1]; "
        "os.makedirs(d,exist_ok=True); "
        "sys.exit(subprocess.call(['tar','-xzf','-','-C',d]))"
    )
    remote_cmd = f'python -c "{remote_script}" "{remote_dest}"'
    cmd = [
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        f"ConnectTimeout={connect_timeout_s}",
        "-o",
        "StrictHostKeyChecking=accept-new",
        "-p",
        str(ssh_port),
    ]
    if ssh_key is not None and ssh_key.is_file():
        cmd.extend(["-i", str(ssh_key), "-o", "IdentitiesOnly=yes"])
    cmd.extend(["--", target, remote_cmd])
    return cmd


class _CountingStream:
    """File-like write wrapper that counts compressed wire bytes sent to SSH stdin."""

    def __init__(self, wrapped: Any) -> None:
        self._wrapped = wrapped
        self.bytes_written = 0

    def write(self, data: bytes | bytearray | memoryview) -> int:
        n = self._wrapped.write(data)
        self.bytes_written += len(data) if n is None else n
        return len(data) if n is None else n

    def flush(self) -> None:
        self._wrapped.flush()


def write_plan_tar_gz(
    plan: SyncPlan,
    stream: Any,
    *,
    compresslevel: int = 1,
) -> None:
    """Stream all entries in plan as a gzip-compressed tar archive."""
    with gzip.GzipFile(fileobj=stream, mode="wb", compresslevel=compresslevel) as gz:
        with tarfile.open(fileobj=gz, mode="w|") as tf:
            for entry in plan.entries:
                tf.add(str(entry.abs_path), arcname=entry.arcname, recursive=False)


def default_stream_executor(
    cmd: Sequence[str],
    writer: Callable[[Any], None],
    timeout_s: float,
) -> tuple[int, str, str, int]:
    proc = subprocess.Popen(
        list(cmd),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=CREATE_NO_WINDOW,
    )
    assert proc.stdin is not None
    counter = _CountingStream(proc.stdin)
    write_error = ""
    try:
        writer(counter)
    except BrokenPipeError as exc:
        write_error = f"BrokenPipeError: {exc}"
    finally:
        try:
            proc.stdin.close()
        except OSError:
            pass

    try:
        out_b, err_b = proc.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        proc.kill()
        out_b, err_b = proc.communicate()
        return 124, out_b.decode("utf-8", errors="replace"), f"Timed out after {timeout_s}s", counter.bytes_written

    stdout = out_b.decode("utf-8", errors="replace")
    stderr = err_b.decode("utf-8", errors="replace")
    if write_error and proc.returncode == 0:
        stderr = f"{stderr}\n{write_error}".strip()
    return int(proc.returncode), stdout, stderr, counter.bytes_written


def sync_to_desktop(
    source_path: str | Path,
    *,
    dest: str | None = None,
    include_git: bool = False,
    extra_excludes: Sequence[str] = (),
    dry_run: bool = False,
    host: str | None = None,
    user: str | None = None,
    desktop_root: str | None = None,
    ssh_port: int = DEFAULT_SSH_PORT,
    ssh_key: Path | None = None,
    compresslevel: int = 1,
    timeout_s: float = 180.0,
    executor: StreamExecutor = default_stream_executor,
    home: Path | None = None,
    cfg: KitConfig | None = None,
) -> dict[str, Any]:
    """Sync a file or directory to the configured peer host via streaming tar-over-SSH."""
    c = cfg or load_config()
    target_host = (host if host is not None else c.peer_host).strip()
    target_user = (user if user is not None else c.peer_user).strip() or None
    target_root = (desktop_root if desktop_root is not None else c.peer_remote_sync_root).strip()
    if not target_host:
        raise ValueError("Peer host is not configured; set [peer].host in config.toml or pass --host.")
    if not target_root:
        raise ValueError("Peer remote_sync_root is not configured; set [peer].remote_sync_root or pass --desktop-root.")

    plan = plan_sync(source_path, include_git=include_git, extra_excludes=extra_excludes)
    remote_dest = resolve_remote_dest(plan.source, dest=dest, desktop_root=target_root)
    resolved_key = resolve_default_ssh_key(explicit=ssh_key, home=home, cfg=c)
    ssh_cmd = build_ssh_extract_cmd(
        host=target_host,
        user=target_user,
        remote_dest=remote_dest,
        ssh_port=ssh_port,
        ssh_key=resolved_key,
    )

    base_payload: dict[str, Any] = {
        "ok": True,
        "transport": "tar-over-ssh",
        "dry_run": bool(dry_run),
        "source": str(plan.source),
        "remote_host": target_host,
        "remote_user": target_user,
        "remote_dest": remote_dest,
        "include_git": bool(include_git),
        "file_count": len(plan.entries),
        "total_bytes": plan.total_bytes,
        "excluded_count": plan.excluded_count,
        "blocked_count": len(plan.blocked_paths),
        "blocked_paths": list(plan.blocked_paths),
    }

    if dry_run:
        base_payload["files"] = [e.arcname for e in plan.entries[:200]]
        base_payload["files_truncated"] = len(plan.entries) > 200
        base_payload["ssh_command"] = ssh_cmd
        return base_payload

    t0 = time.perf_counter()
    rc, stdout, stderr, wire_bytes = executor(
        ssh_cmd,
        lambda s: write_plan_tar_gz(plan, s, compresslevel=compresslevel),
        timeout_s,
    )
    elapsed_s = max(time.perf_counter() - t0, 1e-6)
    elapsed_ms = round(elapsed_s * 1000.0, 2)
    raw_mb_s = round((plan.total_bytes / (1024.0 * 1024.0)) / elapsed_s, 3)
    wire_mb_s = round((wire_bytes / (1024.0 * 1024.0)) / elapsed_s, 3)

    base_payload.update({
        "ok": rc == 0,
        "returncode": rc,
        "compressed_bytes": wire_bytes,
        "elapsed_ms": elapsed_ms,
        "raw_mb_per_s": raw_mb_s,
        "wire_mb_per_s": wire_mb_s,
        "stdout": stdout.strip()[:500],
        "stderr": stderr.strip()[:500],
    })
    return base_payload


def format_sync_human(data: dict[str, Any]) -> str:
    mode = "DRY-RUN" if data.get("dry_run") else ("OK" if data.get("ok") else "FAILED")
    remote_user = data.get("remote_user")
    remote_prefix = f"{remote_user}@" if remote_user else ""
    lines = [
        f"Sync to Peer ({data.get('transport', 'tar-over-ssh')}): {mode}",
        f"  Source     : {data.get('source')}",
        f"  Remote     : {remote_prefix}{data.get('remote_host')}:{data.get('remote_dest')}",
        f"  Files      : {data.get('file_count')} files ({data.get('total_bytes')} bytes), excluded={data.get('excluded_count')}, security_blocked={data.get('blocked_count')}",
    ]
    if not data.get("dry_run"):
        lines.append(
            f"  Transfer   : {data.get('compressed_bytes')} wire bytes in {data.get('elapsed_ms')} ms "
            f"(raw {data.get('raw_mb_per_s')} MB/s, wire {data.get('wire_mb_per_s')} MB/s)"
        )
    if data.get("blocked_paths"):
        preview = ", ".join(data["blocked_paths"][:10])
        more = f" (+{len(data['blocked_paths']) - 10} more)" if len(data["blocked_paths"]) > 10 else ""
        lines.append(f"  Blocked    : {preview}{more}")
    if data.get("stderr"):
        lines.append(f"  Stderr     : {data.get('stderr')}")
    if data.get("error"):
        lines.append(f"  Error      : {data.get('error')}")
    return "\n".join(lines)
