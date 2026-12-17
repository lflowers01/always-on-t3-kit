"""Stdlib-only read-only HTTP + SSE server for Agent Tree Visualizer.

Dual-binds by default to 127.0.0.1 and the host's Tailscale CGNAT IPv4
(via kit_config or local interface scan fallback), sharing one AppState
across server threads.
"""

from __future__ import annotations

import argparse
import dataclasses
import importlib.util
import inspect
import ipaddress
import json
import mimetypes
import queue
import select
import signal
import socket
import sys
import threading
import time
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.parse import parse_qs, unquote, urlsplit

APP_DIR = Path(__file__).resolve().parent
REPO_ROOT = APP_DIR.parent
for _p in (str(APP_DIR), str(REPO_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

SERVICE_NAME = "agent-tree-visualizer"
DEFAULT_PORT = 8448
DEFAULT_SSE_PING_INTERVAL = 15.0
MAX_SSE_CLIENTS = 64

TAILSCALE_CGNAT_NET = ipaddress.IPv4Network("100.64.0.0/10")
LOOPBACK_V4 = ipaddress.IPv4Address("127.0.0.1")
LOOPBACK_V6 = ipaddress.IPv6Address("::1")

ALLOWED_MACHINES = frozenset({"local", "peer", "all"})

SECURITY_HEADERS: tuple[tuple[str, str], ...] = (
    (
        "Content-Security-Policy",
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; connect-src 'self'; font-src 'self'; "
        "object-src 'none'; frame-ancestors 'none'; base-uri 'self'",
    ),
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "no-referrer"),
    ("X-Frame-Options", "DENY"),
    ("Permissions-Policy", "camera=(), microphone=(), geolocation=()"),
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def is_tailscale_ipv4(host: str) -> bool:
    """Return True iff host is a valid IPv4 address in Tailscale CGNAT 100.64.0.0/10."""
    if not isinstance(host, str):
        return False
    cleaned = host.strip()
    if not cleaned:
        return False
    try:
        ip = ipaddress.ip_address(cleaned)
    except ValueError:
        return False
    return isinstance(ip, ipaddress.IPv4Address) and ip in TAILSCALE_CGNAT_NET


def validate_bind_host(host: str) -> str:
    """Allow ONLY loopback (127.0.0.1, ::1) or Tailscale CGNAT IPv4 (100.64.0.0/10).

    Explicitly rejects 0.0.0.0, ::, hostnames (including 'localhost'), empty
    strings, wildcards, and any LAN/public IP address with ValueError.
    """
    if not isinstance(host, str):
        raise ValueError(f"Invalid bind host type: {type(host).__name__}")
    cleaned = host.strip()
    if not cleaned or cleaned in {"*", "0.0.0.0", "::"}:
        raise ValueError(f"Disallowed bind host: {host!r}")
    try:
        ip = ipaddress.ip_address(cleaned)
    except ValueError as exc:
        raise ValueError(f"Bind host must be an allowed literal IP: {host!r}") from exc

    if ip == LOOPBACK_V4 or ip == LOOPBACK_V6:
        return str(ip)
    if isinstance(ip, ipaddress.IPv4Address) and ip in TAILSCALE_CGNAT_NET:
        return str(ip)
    raise ValueError(
        f"Bind host {host!r} is not allowed; only 127.0.0.1, ::1, or 100.64.0.0/10 permitted"
    )


def _load_kit_config(config_path: str | Path | None = None) -> Any:
    """Load KitConfig if control_plane.kit_config is importable."""
    try:
        from control_plane.kit_config import load_config  # noqa: PLC0415

        return load_config(config_path)
    except Exception:
        return None


def _load_config_tailscale(config_path: str | Path | None = None) -> dict[str, Any] | None:
    """Read configured Tailscale IPv4 from kit_config if available."""
    cfg = _load_kit_config(config_path)
    if cfg is not None and getattr(cfg, "tailscale_ip", ""):
        return {"tailscale_ip": cfg.tailscale_ip}
    return None


def _scan_local_tailscale_ipv4() -> str | None:
    """Fallback scan of local IPv4 addresses for a Tailscale CGNAT address."""
    candidates: list[str] = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            addr = info[4][0]
            if isinstance(addr, str):
                candidates.append(addr)
    except OSError:
        pass

    for candidate in candidates:
        if is_tailscale_ipv4(candidate):
            return validate_bind_host(candidate)
    return None


def discover_default_hosts(
    tailscale_checker: Callable[[], dict[str, Any] | None] | None = None,
    local_scanner: Callable[[], str | None] | None = None,
) -> list[str]:
    """Return ['127.0.0.1'] plus the host's Tailscale IPv4 if available."""
    hosts = [validate_bind_host("127.0.0.1")]
    checker = tailscale_checker or _load_config_tailscale
    try:
        info = checker()
    except Exception:
        info = None

    ts_ip: str | None = None
    if isinstance(info, dict):
        raw_ips = info.get("tailscale_ips")
        if isinstance(raw_ips, (list, tuple)):
            for candidate in raw_ips:
                if isinstance(candidate, str) and is_tailscale_ipv4(candidate):
                    ts_ip = validate_bind_host(candidate)
                    break
        if ts_ip is None:
            single = info.get("tailscale_ip")
            if isinstance(single, str) and is_tailscale_ipv4(single):
                ts_ip = validate_bind_host(single)

    if ts_ip is None:
        scanner = local_scanner or _scan_local_tailscale_ipv4
        try:
            scanned = scanner()
            if isinstance(scanned, str) and is_tailscale_ipv4(scanned):
                ts_ip = validate_bind_host(scanned)
        except Exception:
            ts_ip = None

    if ts_ip and ts_ip not in hosts:
        hosts.append(ts_ip)
    return hosts


def parse_hosts_arg(
    hosts_arg: str | None,
    tailscale_checker: Callable[[], dict[str, Any] | None] | None = None,
) -> list[str]:
    """Parse and validate a comma-separated --hosts list (or auto-discover if omitted)."""
    if hosts_arg is None:
        return discover_default_hosts(tailscale_checker=tailscale_checker)
    raw_items = [item.strip() for item in hosts_arg.split(",")]
    if not raw_items or any(not item for item in raw_items):
        raise ValueError("--hosts must contain one or more valid bind hosts")
    validated: list[str] = []
    for item in raw_items:
        host = validate_bind_host(item)
        if host not in validated:
            validated.append(host)
    return validated


@dataclasses.dataclass
class AppState:
    """Shared application state across all dual-bound HTTP server instances."""

    hub: Any
    static_dir: Path
    hosts: list[str]
    port: int
    started_at: float = dataclasses.field(default_factory=time.time)
    sse_ping_interval: float = DEFAULT_SSE_PING_INTERVAL
    shutdown_event: threading.Event = dataclasses.field(default_factory=threading.Event)
    _sse_lock: threading.Lock = dataclasses.field(default_factory=threading.Lock, repr=False)
    _sse_clients: int = dataclasses.field(default=0, repr=False)

    @property
    def sse_clients(self) -> int:
        with self._sse_lock:
            return self._sse_clients

    def try_acquire_sse_slot(self, max_clients: int) -> bool:
        with self._sse_lock:
            if self._sse_clients >= max_clients:
                return False
            self._sse_clients += 1
            return True

    def increment_sse_clients(self) -> int:
        with self._sse_lock:
            self._sse_clients += 1
            return self._sse_clients

    def decrement_sse_clients(self) -> int:
        with self._sse_lock:
            self._sse_clients = max(0, self._sse_clients - 1)
            return self._sse_clients

    def uptime_seconds(self) -> float:
        if self.started_at > 1_000_000_000:
            return round(max(0.0, time.time() - self.started_at), 3)
        return round(max(0.0, time.monotonic() - self.started_at), 3)


def _unpack_sse_item(item: Any) -> tuple[str, Any]:
    """Normalize a subscriber queue item into (event_name, payload)."""
    if isinstance(item, tuple) and len(item) == 2 and isinstance(item[0], str):
        event_name = item[0] if item[0] in {"snapshot", "diff", "ping"} else "diff"
        return event_name, item[1]
    if isinstance(item, dict):
        if "event" in item and "data" in item and isinstance(item["event"], str):
            event_name = item["event"] if item["event"] in {"snapshot", "diff", "ping"} else "diff"
            return event_name, item["data"]
        if item.get("event") == "snapshot" or item.get("type") == "snapshot":
            return "snapshot", item
        return "diff", item
    return "diff", item


def _subscribe_hub(hub: Any, machine: str) -> tuple[Any, queue.Queue[Any]]:
    """Subscribe to hub, supporting both subscribe(machine) and subscribe()."""
    subscribe_fn = hub.subscribe
    try:
        sig = inspect.signature(subscribe_fn)
        params = [p for p in sig.parameters.values() if p.kind != inspect.Parameter.VAR_KEYWORD]
        accepts_arg = any(
            p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.VAR_POSITIONAL)
            for p in params
        )
    except (TypeError, ValueError):
        accepts_arg = True

    if accepts_arg:
        return subscribe_fn(machine)
    return subscribe_fn()


class VisualizerHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer enforcing bind-host validation and shared AppState."""

    allow_reuse_address = sys.platform != "win32"
    daemon_threads = True

    def server_bind(self) -> None:
        if sys.platform == "win32" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def __init__(
        self,
        server_address: tuple[str, int],
        RequestHandlerClass: type[BaseHTTPRequestHandler],
        app_state: AppState,
    ) -> None:
        host = validate_bind_host(server_address[0])
        self.address_family = socket.AF_INET6 if ":" in host else socket.AF_INET
        self.app_state = app_state
        super().__init__((host, server_address[1]), RequestHandlerClass)


class VisualizerRequestHandler(BaseHTTPRequestHandler):
    """Read-only HTTP + SSE handler with strict security headers and path containment."""

    protocol_version = "HTTP/1.1"
    server_version = "AgentTreeVisualizer"
    sys_version = ""
    timeout = 15

    @property
    def app_state(self) -> AppState:
        return self.server.app_state  # type: ignore[attr-defined]

    def log_message(self, format: str, *args: Any) -> None:
        """Suppress noisy stderr request logs."""
        return

    def log_error(self, format: str, *args: Any) -> None:
        """Suppress noisy stderr error logs to avoid leaking request details."""
        return

    def end_headers(self) -> None:
        for header_name, header_value in SECURITY_HEADERS:
            self.send_header(header_name, header_value)
        super().end_headers()

    def send_error(
        self,
        code: int,
        message: str | None = None,
        explain: str | None = None,
    ) -> None:
        """Send minimal JSON error with security headers."""
        try:
            phrase = HTTPStatus(code).phrase
        except ValueError:
            phrase = "Error"
        self._send_json(code, {"ok": False, "error": message or phrase})

    def _send_bytes(
        self,
        status: int,
        body: bytes,
        content_type: str,
        extra_headers: Iterable[tuple[str, str]] = (),
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        for name, value in extra_headers:
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(
        self,
        status: int,
        payload: Any,
        extra_headers: Iterable[tuple[str, str]] = (),
    ) -> None:
        raw = json.dumps(payload, separators=(",", ":"), default=str).encode("utf-8")
        self._send_bytes(
            status,
            raw,
            "application/json; charset=utf-8",
            extra_headers=extra_headers,
        )

    def _method_not_allowed(self) -> None:
        self._send_json(
            HTTPStatus.METHOD_NOT_ALLOWED,
            {"ok": False, "error": "Method not allowed"},
            extra_headers=[("Allow", "GET, HEAD"), ("Cache-Control", "no-store")],
        )

    def do_POST(self) -> None:
        self._method_not_allowed()

    def do_PUT(self) -> None:
        self._method_not_allowed()

    def do_DELETE(self) -> None:
        self._method_not_allowed()

    def do_PATCH(self) -> None:
        self._method_not_allowed()

    def do_OPTIONS(self) -> None:
        self._method_not_allowed()

    def do_TRACE(self) -> None:
        self._method_not_allowed()

    def do_CONNECT(self) -> None:
        self._method_not_allowed()

    def _allowed_machines(self) -> frozenset[str]:
        allowed = getattr(self.app_state.hub, "allowed_machines", None)
        if isinstance(allowed, (set, frozenset)) and allowed:
            return frozenset(str(m).strip().lower() for m in allowed)
        return ALLOWED_MACHINES

    def _parse_machine_param(self, query_string: str) -> str | None:
        params = parse_qs(query_string, keep_blank_values=True)
        values = params.get("machine")
        allowed = self._allowed_machines()
        if not values:
            return "local" if "local" in allowed else "all"
        if len(values) != 1:
            return None
        machine = values[0].strip().lower()
        if machine not in allowed:
            return None
        return machine

    def _serve_static(self, raw_rel_path: str) -> None:
        lower_raw = raw_rel_path.lower()
        if (
            "\x00" in raw_rel_path
            or "%00" in lower_raw
            or ".." in raw_rel_path
            or "%2e" in lower_raw
            or "\\" in raw_rel_path
            or "%5c" in lower_raw
        ):
            self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "Forbidden"})
            return

        rel = unquote(raw_rel_path).lstrip("/")
        if not rel or "\x00" in rel or "\\" in rel:
            self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "Forbidden"})
            return

        parts = rel.split("/")
        if any(part in {"", ".", ".."} for part in parts):
            self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "Forbidden"})
            return

        static_root = self.app_state.static_dir.resolve(strict=False)
        candidate = (static_root / Path(*parts)).resolve(strict=False)
        try:
            is_contained = candidate.is_relative_to(static_root)
        except ValueError:
            is_contained = False

        if not is_contained or candidate == static_root:
            self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "Forbidden"})
            return

        if not candidate.is_file():
            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Not found"})
            return

        content_type, _ = mimetypes.guess_type(candidate.name)
        if not content_type:
            content_type = "application/octet-stream"
        elif content_type.startswith("text/") or content_type in {
            "application/javascript",
            "text/javascript",
            "application/json",
            "image/svg+xml",
        }:
            content_type = f"{content_type}; charset=utf-8"

        data = candidate.read_bytes()
        self._send_bytes(
            HTTPStatus.OK,
            data,
            content_type,
            extra_headers=[("Cache-Control", "no-cache, must-revalidate")],
        )

    def _handle_health(self) -> None:
        machines: Any = {}
        try:
            hub_health = self.app_state.hub.get_health()
            if isinstance(hub_health, dict):
                machines = hub_health.get("machines", hub_health)
        except Exception:
            machines = {}

        payload = {
            "ok": True,
            "service": SERVICE_NAME,
            "port": self.app_state.port,
            "hosts": list(self.app_state.hosts),
            "uptime_s": self.app_state.uptime_seconds(),
            "sse_clients": self.app_state.sse_clients,
            "machines": machines,
        }
        self._send_json(
            HTTPStatus.OK,
            payload,
            extra_headers=[("Cache-Control", "no-store")],
        )

    def _handle_config(self) -> None:
        get_cfg = getattr(self.app_state.hub, "get_config", None)
        payload: dict[str, Any] | None = None
        if callable(get_cfg):
            try:
                res = get_cfg()
                if isinstance(res, dict):
                    payload = res
            except Exception:
                payload = None
        if payload is None:
            payload = {
                "ok": True,
                "default_machine": "local",
                "has_peer": False,
                "machines": [{"id": "local", "label": socket.gethostname() or "local-host", "kind": "local"}],
            }
        self._send_json(
            HTTPStatus.OK,
            payload,
            extra_headers=[("Cache-Control", "no-store")],
        )

    def _handle_snapshot(self, query_string: str) -> None:
        machine = self._parse_machine_param(query_string)
        if machine is None:
            expected = ", ".join(sorted(self._allowed_machines()))
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"ok": False, "error": f"Invalid machine parameter; expected one of: {expected}"},
                extra_headers=[("Cache-Control", "no-store")],
            )
            return
        try:
            snapshot = self.app_state.hub.get_snapshot(machine)
        except ValueError as exc:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"ok": False, "error": str(exc)},
                extra_headers=[("Cache-Control", "no-store")],
            )
            return
        except Exception:
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"ok": False, "error": "Failed to fetch snapshot"},
                extra_headers=[("Cache-Control", "no-store")],
            )
            return
        self._send_json(
            HTTPStatus.OK,
            snapshot,
            extra_headers=[("Cache-Control", "no-store")],
        )

    def _write_sse_event(self, event_name: str, payload: Any) -> None:
        encoded = json.dumps(payload, separators=(",", ":"), default=str)
        frame = f"event: {event_name}\ndata: {encoded}\n\n".encode("utf-8")
        self.wfile.write(frame)
        self.wfile.flush()

    def _handle_events(self, query_string: str) -> None:
        machine = self._parse_machine_param(query_string)
        if machine is None:
            expected = ", ".join(sorted(self._allowed_machines()))
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"ok": False, "error": f"Invalid machine parameter; expected one of: {expected}"},
                extra_headers=[("Cache-Control", "no-store")],
            )
            return

        if self.command == "HEAD":
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache, no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Content-Length", "0")
            self.send_header("Connection", "close")
            self.close_connection = True
            self.end_headers()
            return

        if not self.app_state.try_acquire_sse_slot(MAX_SSE_CLIENTS):
            self._send_json(
                HTTPStatus.SERVICE_UNAVAILABLE,
                {"ok": False, "error": "Too many concurrent SSE connections"},
                extra_headers=[("Cache-Control", "no-store")],
            )
            return

        sub_id: Any = None
        sub_queue: queue.Queue[Any] | None = None
        try:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache, no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Connection", "keep-alive")
            # Explicitly close after SSE stream ends so BaseHTTPRequestHandler never loops on an aborted socket
            self.close_connection = True
            self.end_headers()

            sub_with_snap = getattr(self.app_state.hub, "subscribe_with_snapshot", None)
            if callable(sub_with_snap):
                sub_id, sub_queue, initial_snapshot = sub_with_snap(machine)
            else:
                sub_id, sub_queue = _subscribe_hub(self.app_state.hub, machine)
                initial_snapshot = self.app_state.hub.get_snapshot(machine)
            self._write_sse_event("snapshot", initial_snapshot)

            ping_interval = max(0.1, float(self.app_state.sse_ping_interval))
            deadline = time.monotonic() + ping_interval

            while not self.app_state.shutdown_event.is_set():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._write_sse_event("ping", {"ts": _utc_now_iso()})
                    deadline = time.monotonic() + ping_interval
                    continue

                wait_slice = min(0.5, remaining)
                try:
                    item = sub_queue.get(timeout=wait_slice)
                except queue.Empty:
                    try:
                        readable, _, _ = select.select([self.connection], [], [], 0)
                        if readable:
                            peek = self.connection.recv(1, socket.MSG_PEEK)
                            if not peek:
                                break
                    except (OSError, ValueError):
                        break
                    continue

                if item is None:
                    break

                event_name, payload = _unpack_sse_item(item)
                self._write_sse_event(event_name, payload)
                deadline = time.monotonic() + ping_interval
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            if sub_id is not None:
                try:
                    self.app_state.hub.unsubscribe(sub_id)
                except Exception:
                    pass
            self.app_state.decrement_sse_clients()

    def _route_read_request(self) -> None:
        parsed = urlsplit(self.path)
        path = parsed.path

        if path == "/":
            self._serve_static("index.html")
            return

        if path.startswith("/static/"):
            self._serve_static(path[len("/static/") :])
            return

        if path == "/health":
            self._handle_health()
            return

        if path == "/api/config":
            self._handle_config()
            return

        if path == "/api/snapshot":
            self._handle_snapshot(parsed.query)
            return

        if path == "/api/events":
            self._handle_events(parsed.query)
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Not found"})

    def do_GET(self) -> None:
        self._route_read_request()

    def do_HEAD(self) -> None:
        self._route_read_request()


class DualBindServer:
    """Runs one or more VisualizerHTTPServer instances sharing a single AppState."""

    def __init__(
        self,
        hosts: Iterable[str],
        port: int,
        app_state: AppState,
        *,
        allow_secondary_bind_fallback: bool = False,
        tailscale_checker: Any = None,
    ) -> None:
        validated_hosts: list[str] = []
        for host in hosts:
            clean = validate_bind_host(host)
            if clean not in validated_hosts:
                validated_hosts.append(clean)
        if not validated_hosts:
            raise ValueError("At least one allowed bind host is required")

        self.app_state = app_state
        self._port = port
        self._auto_discover_tailscale = bool(allow_secondary_bind_fallback)
        self._tailscale_checker = tailscale_checker
        self.servers: list[VisualizerHTTPServer] = []
        self._deferred_hosts: list[str] = []
        self._lock = threading.Lock()
        self._threads: list[threading.Thread] = []
        self._retry_thread: threading.Thread | None = None
        self._stop_event = threading.Event()

        try:
            for idx, host in enumerate(validated_hosts):
                try:
                    srv = VisualizerHTTPServer((host, port), VisualizerRequestHandler, app_state=app_state)
                except OSError:
                    if allow_secondary_bind_fallback and idx > 0 and self.servers:
                        self._deferred_hosts.append(host)
                        continue
                    raise
                self.servers.append(srv)
        except Exception:
            for srv in self.servers:
                srv.server_close()
            self.servers.clear()
            raise

        self.app_state.hosts = [str(srv.server_address[0]) for srv in self.servers]
        if self.servers and self.app_state.port == 0:
            self.app_state.port = int(self.servers[0].server_address[1])
            self._port = self.app_state.port

    def _has_tailscale_listener_locked(self) -> bool:
        return any(is_tailscale_ipv4(str(s.server_address[0])) for s in self.servers)

    def _retry_deferred_hosts(self) -> None:
        attempts = 0
        while not self._stop_event.is_set():
            with self._lock:
                pending_snapshot = list(self._deferred_hosts)
                needs_ts = self._auto_discover_tailscale and not self._has_tailscale_listener_locked()
                bound_hosts = {str(s.server_address[0]) for s in self.servers}
            if not pending_snapshot and not needs_ts:
                return
            delay = 5.0 if attempts < 12 else 15.0
            if self._stop_event.wait(delay):
                return
            attempts += 1
            if needs_ts:
                for cand in discover_default_hosts(tailscale_checker=self._tailscale_checker):
                    if is_tailscale_ipv4(cand) and cand not in bound_hosts and cand not in pending_snapshot:
                        pending_snapshot.append(cand)
            still_pending: list[str] = []
            for host in pending_snapshot:
                if self._stop_event.is_set():
                    return
                try:
                    srv = VisualizerHTTPServer((host, self._port), VisualizerRequestHandler, app_state=self.app_state)
                except OSError:
                    still_pending.append(host)
                    continue
                with self._lock:
                    if self._stop_event.is_set():
                        srv.server_close()
                        return
                    self.servers.append(srv)
                    self.app_state.hosts = [str(s.server_address[0]) for s in self.servers]
                    thread = threading.Thread(
                        target=srv.serve_forever,
                        kwargs={"poll_interval": 0.25},
                        name=f"atv-http-retry-{host}",
                        daemon=True,
                    )
                    thread.start()
                    self._threads.append(thread)
            with self._lock:
                self._deferred_hosts = still_pending

    @property
    def bound_addresses(self) -> list[tuple[str, int]]:
        with self._lock:
            return [(str(srv.server_address[0]), int(srv.server_address[1])) for srv in self.servers]

    def start(self) -> None:
        self._stop_event.clear()
        self.app_state.shutdown_event.clear()
        self._threads = []
        with self._lock:
            servers_snapshot = list(self.servers)
        for idx, srv in enumerate(servers_snapshot):
            thread = threading.Thread(
                target=srv.serve_forever,
                kwargs={"poll_interval": 0.25},
                name=f"atv-http-{idx}",
                daemon=True,
            )
            thread.start()
            self._threads.append(thread)
        with self._lock:
            need_retry = bool(self._deferred_hosts) or (
                self._auto_discover_tailscale and not self._has_tailscale_listener_locked()
            )
        if need_retry:
            self._retry_thread = threading.Thread(
                target=self._retry_deferred_hosts,
                name="atv-bind-retry",
                daemon=True,
            )
            self._retry_thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self.app_state.shutdown_event.set()
        with self._lock:
            servers_snapshot = list(self.servers)
            threads_snapshot = list(self._threads)
        for srv in servers_snapshot:
            try:
                srv.shutdown()
            finally:
                srv.server_close()
        for thread in threads_snapshot:
            thread.join(timeout=3.0)
        if self._retry_thread is not None:
            self._retry_thread.join(timeout=2.0)
            self._retry_thread = None
        self._threads.clear()

    def serve_forever(self) -> None:
        self.start()
        try:
            while not self._stop_event.is_set():
                self._stop_event.wait(0.5)
        except KeyboardInterrupt:
            pass
        finally:
            self.stop()

    def __enter__(self) -> DualBindServer:
        self.start()
        return self

    def __exit__(self, _exc_type: Any, _exc: Any, _tb: Any) -> None:
        self.stop()


def create_servers(
    hosts: Iterable[str],
    port: int,
    app_state: AppState,
    *,
    allow_secondary_bind_fallback: bool = False,
    tailscale_checker: Any = None,
) -> DualBindServer:
    """Create a DualBindServer for the validated hosts sharing app_state."""
    return DualBindServer(
        hosts=hosts,
        port=port,
        app_state=app_state,
        allow_secondary_bind_fallback=allow_secondary_bind_fallback,
        tailscale_checker=tailscale_checker,
    )


def build_default_app_state(
    hosts: list[str] | None = None,
    port: int | None = None,
    static_dir: Path | None = None,
    hub: Any = None,
    config: Any = None,
) -> AppState:
    """Build AppState, lazily importing SnapshotHub when no hub is injected."""
    cfg = config if config is not None else _load_kit_config()
    resolved_port = (
        int(port)
        if port is not None
        else int(getattr(cfg, "visualizer_port", DEFAULT_PORT) or DEFAULT_PORT)
    )
    cfg_path = getattr(cfg, "config_path", None)
    ts_checker = (lambda: _load_config_tailscale(cfg_path)) if cfg_path else None
    resolved_hosts = (
        list(hosts)
        if hosts is not None
        else discover_default_hosts(tailscale_checker=ts_checker)
    )
    resolved_static = Path(static_dir) if static_dir is not None else (APP_DIR / "static")
    if hub is None:
        from snapshot_hub import SnapshotHub  # noqa: PLC0415

        hub = SnapshotHub(config=cfg) if cfg is not None else SnapshotHub()
        start_fn = getattr(hub, "start", None)
        if callable(start_fn):
            start_fn()
    return AppState(
        hub=hub,
        static_dir=resolved_static,
        hosts=resolved_hosts,
        port=resolved_port,
        started_at=time.time(),
    )


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Agent Tree Visualizer read-only HTTP/SSE server")
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Optional path to config.toml (defaults to T3_KIT_CONFIG or ~/.always-on-t3/config.toml)",
    )
    parser.add_argument(
        "--hosts",
        default=None,
        help="Comma-separated bind hosts (default: 127.0.0.1 + Tailscale IPv4 if available)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help=f"TCP port (default: visualizer.port from config.toml or {DEFAULT_PORT})",
    )
    parser.add_argument(
        "--static-dir",
        type=Path,
        default=APP_DIR / "static",
        help="Static assets directory",
    )
    return parser


def resolve_port(cli_port: int | None, config: Any = None) -> int:
    """Resolve TCP port from CLI override, KitConfig.visualizer_port, or DEFAULT_PORT."""
    if cli_port is not None:
        return int(cli_port)
    cfg = config if config is not None else _load_kit_config()
    if cfg is not None:
        try:
            return int(cfg.visualizer_port)
        except (TypeError, ValueError, AttributeError):
            pass
    return DEFAULT_PORT


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    cfg = _load_kit_config(args.config)
    port = resolve_port(args.port, config=cfg)
    auto_hosts = args.hosts is None
    hosts = parse_hosts_arg(
        args.hosts,
        tailscale_checker=lambda: _load_config_tailscale(args.config),
    )
    app_state = build_default_app_state(
        hosts=hosts,
        port=port,
        static_dir=args.static_dir,
        config=cfg,
    )
    try:
        ts_checker = lambda: _load_config_tailscale(args.config)
        server = create_servers(
            hosts=hosts,
            port=port,
            app_state=app_state,
            allow_secondary_bind_fallback=auto_hosts,
            tailscale_checker=ts_checker,
        )

        def _handle_signal(_signum: int, _frame: Any) -> None:
            server._stop_event.set()
            app_state.shutdown_event.set()

        for sig_name in ("SIGINT", "SIGTERM"):
            sig = getattr(signal, sig_name, None)
            if sig is not None:
                signal.signal(sig, _handle_signal)

        server.serve_forever()
    finally:
        stop_fn = getattr(app_state.hub, "stop", None)
        if callable(stop_fn):
            try:
                stop_fn()
            except Exception:
                pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
