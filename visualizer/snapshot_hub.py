"""Snapshot hub coordinating local/remote pollers, diffing, and SSE pub/sub.

Pure Python 3.11+ stdlib only. Polls local statev2.sqlite every 2.0s in a
background daemon thread, optionally coordinates RemotePoller for a configured
peer in its own daemon thread, merges 'all' snapshots without ID collisions,
computes structural diffs, and fans out updates to SSE subscribers.
"""

from __future__ import annotations

import copy
import queue
import sys
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from remote_poller import RemotePoller
from state_reader import (
    DEFAULT_ENV_ID_PATH,
    DEFAULT_HOST_LABEL,
    DEFAULT_LOCAL_DB,
    DEFAULT_MASTER_ROOT_ID,
    DEFAULT_WATCHDOG_PATH,
    compute_snapshot_hash,
    read_machine_snapshot,
)

try:
    from control_plane.kit_config import KitConfig, load_config
except ImportError:  # pragma: no cover
    KitConfig = Any  # type: ignore[misc,assignment]
    load_config = None  # type: ignore[assignment]

ALLOWED_MACHINES = frozenset({"local", "peer", "all"})


def _machine_meta(snap: dict[str, Any]) -> dict[str, Any]:
    stats = snap.get("stats") or {}
    nodes = snap.get("nodes") or []
    active_count = sum(
        1
        for n in nodes
        if n.get("kind") not in {"root", "project"}
        and not n.get("archived")
        and (
            n.get("status") in {"running", "waiting"}
            or (
                not n.get("settled")
                and not n.get("snoozed")
                and n.get("status") not in {"settled", "snoozed"}
            )
        )
    )
    return {
        "online": bool(snap.get("online", False)),
        "error": snap.get("error"),
        "revision": int(snap.get("revision", 0)),
        "last_seen_at": snap.get("last_seen_at"),
        "host_status": snap.get("host_status"),
        "total_nodes": int(stats.get("total_nodes", len(nodes))),
        "active_count": active_count,
        "running": int(stats.get("running", 0)),
        "waiting": int(stats.get("waiting", 0)),
    }


def merge_all_snapshots(
    local_snap: dict[str, Any],
    peer_snap: dict[str, Any] | None = None,
    *,
    revision: int = 0,
    local_label: str | None = None,
    peer_label: str | None = None,
) -> dict[str, Any]:
    """Merge local (and optional peer) snapshots under a synthetic root:all node."""
    now_iso = datetime.now(timezone.utc).isoformat()
    snaps = [local_snap] + ([peer_snap] if peer_snap is not None else [])
    stable_updated_at = max((str(s.get("last_seen_at") or "") for s in snaps), default="") or None
    total_running = sum(int((s.get("stats") or {}).get("running", 0)) for s in snaps)
    if peer_snap is not None:
        fleet_snippet = f"Combined {local_label or 'local'} and {peer_label or 'peer'} fleet"
    else:
        fleet_snippet = f"{local_label or 'local'} host"

    root_id = "root:all"
    root_node: dict[str, Any] = {
        "id": root_id,
        "raw_id": root_id,
        "machine": "all",
        "kind": "root",
        "title": "All Machines",
        "status": "running" if total_running > 0 else "idle",
        "parent_id": None,
        "project_id": None,
        "project_color": "#38BDF8",
        "project_emoji": "\U0001f310",
        "project_badge": "AL",
        "depth": 0,
        "child_count": 0,
        "model": None,
        "provider": None,
        "t3_link": None,
        "snippet": fleet_snippet,
        "duration_s": None,
        "updated_at": stable_updated_at,
        "archived": False,
        "pinned": True,
    }

    merged_nodes: list[dict[str, Any]] = [root_node]
    merged_edges: list[dict[str, Any]] = []
    merged_projects: list[dict[str, Any]] = []
    seen_node_ids: set[str] = {root_id}
    seen_edge_ids: set[str] = set()

    for snap in snaps:
        snap_root_id = snap.get("root_id")
        for proj in snap.get("projects") or []:
            merged_projects.append(copy.deepcopy(proj))

        for node in snap.get("nodes") or []:
            nid = node.get("id")
            if not nid or nid in seen_node_ids:
                continue
            seen_node_ids.add(nid)
            n_copy = copy.deepcopy(node)
            n_copy["depth"] = int(n_copy.get("depth", 0)) + 1
            if nid == snap_root_id or n_copy.get("parent_id") is None:
                n_copy["parent_id"] = root_id
                root_node["child_count"] += 1
                edge_id = f"{root_id}->{nid}"
                if edge_id not in seen_edge_ids:
                    seen_edge_ids.add(edge_id)
                    merged_edges.append(
                        {
                            "id": edge_id,
                            "source": root_id,
                            "target": nid,
                            "machine": n_copy.get("machine", "all"),
                            "color": n_copy.get("project_color", "#38BDF8"),
                            "status": n_copy.get("status", "idle"),
                        }
                    )
            merged_nodes.append(n_copy)

        for edge in snap.get("edges") or []:
            eid = edge.get("id")
            if not eid or eid in seen_edge_ids:
                continue
            seen_edge_ids.add(eid)
            merged_edges.append(copy.deepcopy(edge))

    merged_nodes.sort(
        key=lambda n: (n["depth"], n["kind"] != "root", n["kind"] != "project", n["id"])
    )
    merged_edges.sort(key=lambda e: e["id"])

    stats = {
        "total_nodes": len(merged_nodes),
        "total_threads": sum(1 for n in merged_nodes if n["kind"] == "thread"),
        "total_subagents": sum(1 for n in merged_nodes if n["kind"] == "subagent"),
        "total_projects": len(merged_projects),
        "running": sum(1 for n in merged_nodes if n["status"] == "running"),
        "waiting": sum(1 for n in merged_nodes if n["status"] == "waiting"),
        "idle": sum(1 for n in merged_nodes if n["status"] == "idle"),
        "completed": sum(1 for n in merged_nodes if n["status"] == "completed"),
        "snoozed": sum(1 for n in merged_nodes if n["status"] == "snoozed"),
        "settled": sum(1 for n in merged_nodes if n["status"] == "settled"),
        "failed": sum(1 for n in merged_nodes if n["status"] == "failed"),
        "archived": sum(1 for n in merged_nodes if n["archived"]),
        "max_depth": max((n["depth"] for n in merged_nodes), default=0),
    }

    machines_summary: dict[str, Any] = {"local": _machine_meta(local_snap)}
    if peer_snap is not None:
        machines_summary["peer"] = _machine_meta(peer_snap)
    errors = [s.get("error") for s in snaps if s.get("error")]
    merged: dict[str, Any] = {
        "machine": "all",
        "environment_id": "all",
        "env_id": "all",
        "revision": revision,
        "generated_at": now_iso,
        "last_seen_at": now_iso,
        "online": any(bool(s.get("online")) for s in snaps),
        "error": "; ".join(errors) if errors else None,
        "host_status": local_snap.get("host_status"),
        "machines": machines_summary,
        "root_id": root_id,
        "projects": merged_projects,
        "nodes": merged_nodes,
        "edges": merged_edges,
        "stats": stats,
    }
    merged["hash"] = compute_snapshot_hash(merged)
    return merged


def compute_diff(prev_snap: dict[str, Any] | None, curr_snap: dict[str, Any]) -> dict[str, Any]:
    """Compute structural diff between two snapshots for incremental SSE updates."""
    prev_nodes = {n["id"]: n for n in (prev_snap.get("nodes") or []) if "id" in n} if prev_snap else {}
    curr_nodes = {n["id"]: n for n in (curr_snap.get("nodes") or []) if "id" in n}

    added_nodes: list[dict[str, Any]] = []
    updated_nodes: list[dict[str, Any]] = []
    for nid, node in curr_nodes.items():
        prev_node = prev_nodes.get(nid)
        if prev_node is None:
            added_nodes.append(copy.deepcopy(node))
        elif prev_node != node:
            updated_nodes.append(copy.deepcopy(node))

    removed_node_ids = sorted(nid for nid in prev_nodes if nid not in curr_nodes)

    prev_edges = {e["id"]: e for e in (prev_snap.get("edges") or []) if "id" in e} if prev_snap else {}
    curr_edges = {e["id"]: e for e in (curr_snap.get("edges") or []) if "id" in e}

    added_edges: list[dict[str, Any]] = []
    for eid, edge in curr_edges.items():
        prev_edge = prev_edges.get(eid)
        if prev_edge is None or prev_edge != edge:
            added_edges.append(copy.deepcopy(edge))

    removed_edge_ids = sorted(eid for eid in prev_edges if eid not in curr_edges)

    return {
        "machine": curr_snap.get("machine"),
        "revision": int(curr_snap.get("revision", 0)),
        "hash": curr_snap.get("hash", ""),
        "generated_at": curr_snap.get("generated_at"),
        "last_seen_at": curr_snap.get("last_seen_at"),
        "root_id": curr_snap.get("root_id"),
        "online": bool(curr_snap.get("online", False)),
        "error": curr_snap.get("error"),
        "host_status": copy.deepcopy(curr_snap.get("host_status")),
        "machines": copy.deepcopy(curr_snap.get("machines")),
        "projects": copy.deepcopy(curr_snap.get("projects") or []),
        "stats": copy.deepcopy(curr_snap.get("stats") or {}),
        "added_nodes": added_nodes,
        "updated_nodes": updated_nodes,
        "removed_node_ids": removed_node_ids,
        "added_edges": added_edges,
        "removed_edge_ids": removed_edge_ids,
    }


class SnapshotHub:
    """Thread-safe snapshot cache, poller coordinator, diff engine, and SSE pub/sub."""

    def __init__(
        self,
        local_db_path: str | Path | None = None,
        watchdog_path: str | Path | None = None,
        env_id_path: str | Path | None = None,
        local_poll_interval_s: float = 2.0,
        remote_poller: RemotePoller | None = None,
        enable_remote: bool = True,
        max_queue_size: int = 32,
        config: KitConfig | None = None,
        local_label: str | None = None,
        peer_label: str | None = None,
        master_root_thread_id: str | None = None,
    ) -> None:
        cfg = config if config is not None else (load_config() if callable(load_config) else None)

        if local_db_path is not None:
            self.local_db_path = Path(local_db_path)
        elif cfg is not None:
            self.local_db_path = Path(cfg.t3_state_db)
        else:
            self.local_db_path = DEFAULT_LOCAL_DB

        if watchdog_path is not None:
            self.watchdog_path: Path | None = Path(watchdog_path)
        elif cfg is not None:
            self.watchdog_path = Path(cfg.watchdog_status_path)
        else:
            self.watchdog_path = DEFAULT_WATCHDOG_PATH

        if env_id_path is not None:
            self.env_id_path: Path | None = Path(env_id_path)
        elif cfg is not None:
            self.env_id_path = Path(cfg.t3_env_id_path)
        else:
            self.env_id_path = DEFAULT_ENV_ID_PATH

        self.local_label = str(
            local_label or (cfg.host_name if cfg is not None and cfg.host_name else DEFAULT_HOST_LABEL)
        ).strip()
        self.master_root_thread_id = (
            master_root_thread_id
            if master_root_thread_id is not None
            else (cfg.visualizer_master_root_thread_id if cfg is not None else DEFAULT_MASTER_ROOT_ID)
        )
        self.local_poll_interval_s = max(0.2, float(local_poll_interval_s))
        self.enable_remote = bool(enable_remote)
        self._max_queue_size = max(1, int(max_queue_size))

        if remote_poller is not None:
            self.remote_poller: RemotePoller | None = remote_poller
            self.peer_label = str(peer_label or getattr(remote_poller, "machine_label", "") or "peer").strip()
        elif self.enable_remote and cfg is not None and cfg.peer_host and cfg.peer_user:
            resolved_peer_label = str(peer_label or cfg.peer_name or cfg.peer_host).strip()
            self.peer_label = resolved_peer_label
            self.remote_poller = RemotePoller(
                host=cfg.peer_host,
                user=cfg.peer_user,
                ssh_key=cfg.peer_ssh_key or None,
                machine_id="peer",
                machine_label=resolved_peer_label,
                remote_db_path=cfg.peer_remote_state_db or None,
                remote_env_id_path=cfg.peer_remote_env_id_path or None,
            )
        else:
            self.remote_poller = None
            self.peer_label = ""

        self.has_peer = self.remote_poller is not None
        if self.has_peer:
            self.allowed_machines: frozenset[str] = frozenset({"local", "peer", "all"})
            self.machine_configs: list[dict[str, str]] = [
                {"id": "local", "label": self.local_label, "kind": "local"},
                {"id": "peer", "label": self.peer_label, "kind": "peer"},
                {"id": "all", "label": "All", "kind": "all"},
            ]
        else:
            self.allowed_machines = frozenset({"local", "all"})
            self.machine_configs = [
                {"id": "local", "label": self.local_label, "kind": "local"},
            ]

        self._lock = threading.Lock()
        self._sub_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._local_thread: threading.Thread | None = None
        self._subscribers: dict[str, tuple[str, queue.Queue[Any]]] = {}

        self._revisions: dict[str, int] = {"local": 0, "all": 0}
        if self.has_peer:
            self._revisions["peer"] = 0
        self._last_local_sig = self._local_files_signature()

        initial_local = read_machine_snapshot(
            db_path=self.local_db_path,
            machine="local",
            machine_label=self.local_label,
            master_root_thread_id=self.master_root_thread_id,
            watchdog_path=self.watchdog_path,
            env_id_path=self.env_id_path,
        )
        self._revisions["local"] = 1
        initial_local["revision"] = 1

        self._snapshots: dict[str, dict[str, Any]] = {"local": initial_local}
        initial_peer: dict[str, Any] | None = None
        if self.remote_poller is not None:
            initial_peer = self.remote_poller.get_snapshot()
            initial_peer["revision"] = 0
            self._snapshots["peer"] = initial_peer

        self._revisions["all"] = 1
        self._snapshots["all"] = merge_all_snapshots(
            initial_local,
            initial_peer,
            revision=1,
            local_label=self.local_label,
            peer_label=self.peer_label or None,
        )
        self._attach_machines_summary_locked()

    def get_config(self) -> dict[str, Any]:
        return {
            "ok": True,
            "default_machine": "local",
            "has_peer": self.has_peer,
            "machines": copy.deepcopy(self.machine_configs),
        }

    def _attach_machines_summary_locked(self) -> None:
        summary: dict[str, Any] = {"local": _machine_meta(self._snapshots["local"])}
        keys = ["local", "all"]
        if self.has_peer and "peer" in self._snapshots:
            summary["peer"] = _machine_meta(self._snapshots["peer"])
            keys.append("peer")
        for key in keys:
            self._snapshots[key]["machines"] = copy.deepcopy(summary)

    def _update_machine_snapshot(self, machine: str, new_snap: dict[str, Any]) -> bool:
        """Store a new snapshot for local/peer, compute diffs, and notify subscribers."""
        if machine not in self._snapshots:
            return False
        diffs_to_send: list[tuple[str, dict[str, Any], dict[str, Any]]] = []

        with self._lock:
            prev_snap = self._snapshots[machine]
            new_hash = new_snap.get("hash") or compute_snapshot_hash(new_snap)
            new_snap["hash"] = new_hash

            if new_hash == prev_snap.get("hash") and prev_snap.get("revision", 0) > 0:
                prev_snap["generated_at"] = new_snap.get("generated_at") or prev_snap.get("generated_at")
                if new_snap.get("last_seen_at"):
                    prev_snap["last_seen_at"] = new_snap["last_seen_at"]
                prev_snap["host_status"] = new_snap.get("host_status", prev_snap.get("host_status"))
                prev_snap["nodes"] = new_snap.get("nodes", prev_snap.get("nodes"))
                all_snap = self._snapshots["all"]
                all_snap["generated_at"] = prev_snap["generated_at"]
                if machine == "local":
                    all_snap["host_status"] = copy.deepcopy(prev_snap["host_status"])
                dur_by_id = {
                    n["id"]: n.get("duration_s")
                    for n in (prev_snap.get("nodes") or [])
                    if isinstance(n, dict) and "id" in n
                }
                for an in all_snap.get("nodes") or []:
                    if isinstance(an, dict) and an.get("id") in dur_by_id:
                        an["duration_s"] = dur_by_id[an["id"]]
                self._attach_machines_summary_locked()
                return False

            self._revisions[machine] += 1
            new_snap["revision"] = self._revisions[machine]
            self._snapshots[machine] = new_snap

            prev_all = self._snapshots["all"]
            candidate_all = merge_all_snapshots(
                self._snapshots["local"],
                self._snapshots.get("peer") if self.has_peer else None,
                revision=self._revisions["all"] + 1,
                local_label=self.local_label,
                peer_label=self.peer_label or None,
            )
            all_changed = candidate_all.get("hash") != prev_all.get("hash")
            if all_changed:
                self._revisions["all"] += 1
                candidate_all["revision"] = self._revisions["all"]
                self._snapshots["all"] = candidate_all

            self._attach_machines_summary_locked()

            diffs_to_send.append((machine, compute_diff(prev_snap, self._snapshots[machine]), self._snapshots[machine]))
            if all_changed:
                diffs_to_send.append(("all", compute_diff(prev_all, self._snapshots["all"]), self._snapshots["all"]))

            for target_machine, diff_payload, current_snap in diffs_to_send:
                self._broadcast_locked(target_machine, ("diff", diff_payload), current_snap)
        return True

    def _broadcast_locked(self, machine: str, item: Any, current_snap: dict[str, Any]) -> None:
        with self._sub_lock:
            targets = [q for sub_machine, q in self._subscribers.values() if sub_machine == machine]
        if not targets:
            return
        full_snap_item: tuple[str, dict[str, Any]] | None = None
        for q in targets:
            try:
                q.put_nowait(item)
            except queue.Full:
                while True:
                    try:
                        q.get_nowait()
                    except queue.Empty:
                        break
                if full_snap_item is None:
                    full_snap_item = ("snapshot", copy.deepcopy(current_snap))
                try:
                    q.put_nowait(full_snap_item)
                except queue.Full:
                    pass

    def _local_files_signature(
        self,
    ) -> tuple[
        tuple[int, int] | None,
        tuple[int, int] | None,
        tuple[int, int] | None,
        tuple[int, int] | None,
    ]:
        """Return (st_mtime_ns, st_size) tuples for local SQLite, WAL/SHM, and watchdog files."""
        paths: tuple[Path | None, ...] = (
            self.local_db_path,
            Path(f"{self.local_db_path}-wal"),
            Path(f"{self.local_db_path}-shm"),
            self.watchdog_path,
        )
        sig: list[tuple[int, int] | None] = []
        for path in paths:
            if path is None:
                sig.append(None)
                continue
            try:
                st = path.stat()
                sig.append((st.st_mtime_ns, st.st_size))
            except OSError:
                sig.append(None)
        return (sig[0], sig[1], sig[2], sig[3])

    def poll_local_once(self, *, force: bool = False) -> dict[str, Any]:
        curr_sig = self._local_files_signature()
        if not force:
            with self._lock:
                if curr_sig == self._last_local_sig and self._revisions.get("local", 0) > 0:
                    return copy.deepcopy(self._snapshots["local"])
        snap = read_machine_snapshot(
            db_path=self.local_db_path,
            machine="local",
            machine_label=self.local_label,
            master_root_thread_id=self.master_root_thread_id,
            watchdog_path=self.watchdog_path,
            env_id_path=self.env_id_path,
        )
        self._update_machine_snapshot("local", snap)
        with self._lock:
            self._last_local_sig = curr_sig
        return self.get_snapshot("local")

    def _on_remote_snapshot(self, snap: dict[str, Any]) -> None:
        self._update_machine_snapshot("peer", snap)

    def _local_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.poll_local_once()
            except Exception:
                pass
            self._stop_event.wait(self.local_poll_interval_s)

    def start(self) -> None:
        if self._local_thread is None or not self._local_thread.is_alive():
            self._stop_event.clear()
            self._local_thread = threading.Thread(
                target=self._local_loop,
                name="atv-local-poller",
                daemon=True,
            )
            self._local_thread.start()
        if self.enable_remote and self.remote_poller is not None:
            self.remote_poller.start(on_snapshot=self._on_remote_snapshot)

    def stop(self, timeout: float = 2.0) -> None:
        self._stop_event.set()
        if self.remote_poller is not None:
            self.remote_poller.stop(timeout=timeout)
        thread = self._local_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
        self._local_thread = None

        with self._sub_lock:
            queues = [q for _, q in self._subscribers.values()]
        for q in queues:
            try:
                q.put_nowait(None)
            except queue.Full:
                try:
                    q.get_nowait()
                except queue.Empty:
                    pass
                try:
                    q.put_nowait(None)
                except queue.Full:
                    pass

    def _validate_machine(self, machine: str, default: str) -> str:
        key = str(machine or default).strip().lower()
        if key not in self.allowed_machines:
            allowed_str = ", ".join(sorted(self.allowed_machines))
            raise ValueError(f"Invalid machine {machine!r}; expected one of: {allowed_str}")
        return key

    def get_snapshot(self, machine: str = "local") -> dict[str, Any]:
        key = self._validate_machine(machine, "local")
        with self._lock:
            return copy.deepcopy(self._snapshots[key])

    def subscribe(self, machine: str = "local") -> tuple[str, queue.Queue[Any]]:
        key = self._validate_machine(machine, "local")
        sub_id = uuid.uuid4().hex
        q: queue.Queue[Any] = queue.Queue(maxsize=self._max_queue_size)
        with self._sub_lock:
            self._subscribers[sub_id] = (key, q)
        return sub_id, q

    def subscribe_with_snapshot(self, machine: str = "local") -> tuple[str, queue.Queue[Any], dict[str, Any]]:
        key = self._validate_machine(machine, "local")
        sub_id = uuid.uuid4().hex
        q: queue.Queue[Any] = queue.Queue(maxsize=self._max_queue_size)
        with self._lock:
            with self._sub_lock:
                self._subscribers[sub_id] = (key, q)
            snap = copy.deepcopy(self._snapshots[key])
        return sub_id, q, snap

    def unsubscribe(self, sub_id: str) -> None:
        with self._sub_lock:
            self._subscribers.pop(sub_id, None)

    def get_health(self) -> dict[str, Any]:
        with self._lock:
            machines: dict[str, Any] = {}
            for key in ("local", "peer"):
                if key not in self._snapshots:
                    continue
                snap = self._snapshots[key]
                meta = _machine_meta(snap)
                meta["nodes"] = len(snap.get("nodes") or [])
                machines[key] = meta
        with self._sub_lock:
            sse_clients = len(self._subscribers)
        return {"machines": machines, "sse_clients": sse_clients}
