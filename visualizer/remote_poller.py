"""Tailscale SSH background poller for an optional remote peer T3 statev2.sqlite.

Pure Python 3.11+ stdlib only. Pipes state_reader.py plus a compact gzip+base64
entrypoint over SSH stdin (mode=ro, PRAGMA query_only=ON), decodes the snapshot,
and degrades gracefully when the remote peer is asleep or offline without ever
blocking local reads or waking any remote thread.
"""

from __future__ import annotations

import base64
import copy
import gzip
import json
import subprocess
import threading
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from state_reader import (
    build_offline_snapshot,
    compute_snapshot_hash,
)

DEFAULT_MACHINE_ID = "peer"
DEFAULT_OFFLINE_ERROR_MSG = "Remote peer offline or asleep"

_REMOTE_ENTRYPOINT_TEMPLATE = '''
if __name__ == "__main__":
    import base64 as _b64
    import gzip as _gz
    import json as _json
    import os as _os
    import sys as _sys
    from pathlib import Path as _Path

    _db_override = {remote_db_path}
    _env_override = {remote_env_id_path}
    _db_path = _Path(_db_override).expanduser() if _db_override else (_Path.home() / ".t3" / "userdata" / "statev2.sqlite")
    _env_path = _Path(_env_override).expanduser() if _env_override else (_Path.home() / ".t3" / "userdata" / "environment-id")
    _prev_sig = globals().get("_PREV_SIG", "")
    _db_str = str(_db_path)
    _sig_parts = []
    for _p in (_db_str, _db_str + "-wal", _db_str + "-shm"):
        try:
            _st = _os.stat(_p)
            _sig_parts.append([_st.st_mtime_ns, _st.st_size])
        except OSError:
            _sig_parts.append(None)
    _curr_sig = _json.dumps(_sig_parts, separators=(",", ":"))
    if _prev_sig and _sig_parts[0] is not None and _curr_sig == _prev_sig:
        _sys.stdout.write("UNCHANGED")
    else:
        _snap = read_machine_snapshot(
            db_path=_db_path,
            machine={machine_id},
            machine_label={machine_label},
            master_root_thread_id={master_root_thread_id},
            env_id_path=_env_path,
            prune_archived_days=14,
        )
        if _snap.get("online") is True and _sig_parts[0] is not None:
            _snap["_db_sig"] = _curr_sig
        _raw = _json.dumps(_snap, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        _sys.stdout.write(_b64.b64encode(_gz.compress(_raw)).decode("ascii"))
'''


def build_remote_extractor_script(
    *,
    machine_id: str = DEFAULT_MACHINE_ID,
    machine_label: str | None = None,
    remote_db_path: str | None = None,
    remote_env_id_path: str | None = None,
    master_root_thread_id: str | None = None,
) -> str:
    """Assemble the self-contained remote read-only extractor directly from state_reader.py."""
    reader_src = Path(__file__).with_name("state_reader.py").read_text(encoding="utf-8")
    reader_src = reader_src.replace("from __future__ import annotations\n", "", 1)
    entrypoint = _REMOTE_ENTRYPOINT_TEMPLATE.format(
        remote_db_path=json.dumps(str(remote_db_path or "")),
        remote_env_id_path=json.dumps(str(remote_env_id_path or "")),
        machine_id=json.dumps(str(machine_id or DEFAULT_MACHINE_ID)),
        machine_label=json.dumps(machine_label),
        master_root_thread_id=json.dumps(master_root_thread_id or ""),
    )
    return reader_src + "\n" + entrypoint


REMOTE_EXTRACTOR_SCRIPT = build_remote_extractor_script()


def decode_compressed_snapshot(payload_b64: str) -> dict[str, Any]:
    """Decode base64(gzip(json)) output from the remote extractor."""
    cleaned = "".join(payload_b64.split())
    if not cleaned:
        raise ValueError("Empty remote extractor payload")
    raw_gz = base64.b64decode(cleaned.encode("ascii"), validate=True)
    raw_json = gzip.decompress(raw_gz)
    parsed = json.loads(raw_json.decode("utf-8"))
    if not isinstance(parsed, dict):
        raise ValueError("Remote extractor payload did not decode to a JSON object")
    parsed["hash"] = compute_snapshot_hash(parsed)
    return parsed


class RemotePoller:
    """Background Tailscale SSH poller for an optional remote peer with offline fallback."""

    def __init__(
        self,
        host: str,
        user: str,
        ssh_key: str | Path | None = None,
        machine_id: str = DEFAULT_MACHINE_ID,
        machine_label: str | None = None,
        remote_db_path: str | None = None,
        remote_env_id_path: str | None = None,
        master_root_thread_id: str | None = None,
        poll_interval_s: float = 8.0,
        connect_timeout_s: int = 3,
        exec_timeout_s: float = 8.0,
        executor: Callable[..., Any] | None = None,
    ) -> None:
        self.host = str(host or "").strip()
        self.user = str(user or "").strip()
        self.ssh_key = Path(ssh_key).expanduser() if ssh_key and str(ssh_key).strip() else None
        self.machine_id = str(machine_id or DEFAULT_MACHINE_ID).strip().lower()
        self.machine_label = str(machine_label or self.host or self.machine_id).strip()
        self.remote_db_path = str(remote_db_path or "").strip() or None
        self.remote_env_id_path = str(remote_env_id_path or "").strip() or None
        self.master_root_thread_id = str(master_root_thread_id or "").strip() or None
        self.offline_error_msg = f"{self.machine_label} offline or asleep"
        self.poll_interval_s = max(1.0, float(poll_interval_s))
        self.connect_timeout_s = max(1, int(connect_timeout_s))
        self.exec_timeout_s = max(1.0, float(exec_timeout_s))
        self._executor = executor
        self._script = build_remote_extractor_script(
            machine_id=self.machine_id,
            machine_label=self.machine_label,
            remote_db_path=self.remote_db_path,
            remote_env_id_path=self.remote_env_id_path,
            master_root_thread_id=self.master_root_thread_id,
        )
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._on_snapshot: Callable[[dict[str, Any]], None] | None = None
        self._last_seen_at: str | None = None
        self._last_remote_sig: str = ""
        self._cached_online_snapshot: dict[str, Any] | None = None
        self._latest_snapshot: dict[str, Any] = build_offline_snapshot(
            self.machine_id,
            machine_label=self.machine_label,
            error=self.offline_error_msg,
            last_seen_at=None,
        )

    def build_ssh_command(self) -> list[str]:
        if not self.user or self.user.startswith("-") or not self.host or self.host.startswith("-"):
            raise ValueError("Invalid SSH user or host")
        cmd = [
            "ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            f"ConnectTimeout={self.connect_timeout_s}",
            "-o",
            "StrictHostKeyChecking=accept-new",
            "-o",
            "ServerAliveInterval=5",
            "-o",
            "ServerAliveCountMax=2",
        ]
        if self.ssh_key:
            cmd.extend(["-i", str(self.ssh_key), "-o", "IdentitiesOnly=yes"])
        cmd.extend(["--", f"{self.user}@{self.host}", "python", "-I", "-B", "-"])
        return cmd

    def _default_executor(self, cmd: list[str], script: str, timeout_s: float) -> tuple[int, str, str]:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            cmd,
            input=script,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            creationflags=creationflags,
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr

    def _build_poll_script(self) -> str:
        with self._lock:
            prev_sig = self._last_remote_sig if self._cached_online_snapshot is not None else ""
        if prev_sig:
            return f"_PREV_SIG = {json.dumps(prev_sig)}\n{self._script}"
        return self._script

    def _decode_or_unchanged(self, out: str) -> dict[str, Any] | str:
        if out.strip() == "UNCHANGED":
            return "UNCHANGED"
        return decode_compressed_snapshot(out)

    def _invoke_executor(self, cmd: list[str], script: str) -> dict[str, Any] | str:
        if self._executor is None:
            rc, stdout, stderr = self._default_executor(cmd, script, self.exec_timeout_s)
            if rc != 0:
                raise RuntimeError(f"SSH exited with code {rc}: {stderr.strip()[:120]}")
            return self._decode_or_unchanged(stdout)

        res = self._executor(cmd, script, self.exec_timeout_s)
        if isinstance(res, dict):
            res["hash"] = compute_snapshot_hash(res)
            return res
        if isinstance(res, subprocess.CompletedProcess):
            if res.returncode != 0:
                raise RuntimeError(f"SSH exited with code {res.returncode}")
            out = res.stdout.decode("utf-8", errors="replace") if isinstance(res.stdout, bytes) else str(res.stdout or "")
            return self._decode_or_unchanged(out)
        if isinstance(res, tuple) and len(res) >= 2:
            rc = int(res[0])
            stdout = res[1]
            if rc != 0:
                raise RuntimeError(f"SSH exited with code {rc}")
            out = stdout.decode("utf-8", errors="replace") if isinstance(stdout, bytes) else str(stdout or "")
            return self._decode_or_unchanged(out)
        if isinstance(res, bytes):
            return self._decode_or_unchanged(res.decode("ascii", errors="strict"))
        if isinstance(res, str):
            return self._decode_or_unchanged(res)
        raise TypeError(f"Unsupported executor return type: {type(res).__name__}")

    def _build_degraded_snapshot(self) -> dict[str, Any]:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock:
            cached = copy.deepcopy(self._cached_online_snapshot)
            last_seen = self._last_seen_at

        if cached is not None:
            cached["online"] = False
            cached["error"] = self.offline_error_msg
            cached["generated_at"] = now_iso
            cached["last_seen_at"] = last_seen
            hs = dict(cached.get("host_status") or {})
            hs["online"] = False
            hs["pressure_band"] = "offline"
            cached["host_status"] = hs
            cached["hash"] = compute_snapshot_hash(cached)
            return cached

        return build_offline_snapshot(
            self.machine_id,
            machine_label=self.machine_label,
            error=self.offline_error_msg,
            last_seen_at=last_seen,
        )

    def poll_once(self) -> dict[str, Any]:
        cmd = self.build_ssh_command()
        script = self._build_poll_script()
        try:
            res = self._invoke_executor(cmd, script)
            if res == "UNCHANGED":
                now_iso = datetime.now(timezone.utc).isoformat()
                with self._lock:
                    cached = copy.deepcopy(self._cached_online_snapshot)
                if cached is None:
                    raise RuntimeError("Received UNCHANGED without cached online snapshot")
                cached["online"] = True
                cached["error"] = None
                cached["generated_at"] = now_iso
                cached["last_seen_at"] = now_iso
                with self._lock:
                    self._last_seen_at = now_iso
                    self._cached_online_snapshot = copy.deepcopy(cached)
                    self._latest_snapshot = cached
                return cached

            assert isinstance(res, dict)
            snap = res
            db_sig = snap.pop("_db_sig", None)
            snap["machine"] = self.machine_id
            snap["online"] = True
            snap["error"] = None
            seen = snap.get("generated_at") or datetime.now(timezone.utc).isoformat()
            snap["last_seen_at"] = seen
            if not snap.get("environment_id") and snap.get("env_id"):
                snap["environment_id"] = snap["env_id"]
            snap["hash"] = compute_snapshot_hash(snap)
            with self._lock:
                self._last_seen_at = seen
                self._last_remote_sig = db_sig if isinstance(db_sig, str) and db_sig else ""
                self._cached_online_snapshot = copy.deepcopy(snap)
                self._latest_snapshot = snap
            return snap
        except Exception:
            with self._lock:
                self._last_remote_sig = ""
            degraded = self._build_degraded_snapshot()
            with self._lock:
                self._latest_snapshot = degraded
            return degraded

    def get_snapshot(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._latest_snapshot)

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            snap = self.poll_once()
            cb = self._on_snapshot
            if cb is not None:
                try:
                    cb(snap)
                except Exception:
                    pass
            self._stop_event.wait(self.poll_interval_s)

    def start(self, on_snapshot: Callable[[dict[str, Any]], None] | None = None) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._on_snapshot = on_snapshot
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._loop,
                name="atv-remote-poller",
                daemon=True,
            )
            self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop_event.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
        self._thread = None
