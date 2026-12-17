#!/usr/bin/env python3
"""Persistent warm Chromium/Edge CDP browser controller.

Strictly binds CDP to loopback (127.0.0.1:9222) and uses an isolated profile
under the configured browser root directory (never touching EmulatedAntigravity).
Zero third-party Python dependencies so every subcommand runs in <100ms under
`python -I -B`.
"""

from __future__ import annotations

import argparse
import base64
import glob
import hashlib
import importlib.util
import json
import math
import os
import re
import socket
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

APP_DIR = Path(__file__).resolve().parent
REPO_ROOT = APP_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _load_kit_config(config_path: str | Path | None = None) -> Any:
    """Load KitConfig if control_plane.kit_config is importable."""
    try:
        from control_plane.kit_config import load_config  # noqa: PLC0415

        return load_config(config_path)
    except Exception:
        return None


def _env_first(*keys: str) -> str | None:
    for key in keys:
        val = os.environ.get(key)
        if val is not None and val.strip() != "":
            return val.strip()
    return None


def resolve_browser_defaults(config_path: str | Path | None = None) -> dict[str, Any]:
    """Resolve browser root, port, and derived paths from KitConfig + env overrides."""
    cfg = _load_kit_config(config_path)
    cfg_root = getattr(cfg, "browser_root_dir", None)
    cfg_port = getattr(cfg, "browser_cdp_port", None)

    env_root = _env_first("T3_KIT_BROWSER_ROOT", "BOSS_BROWSER_ROOT")
    if env_root:
        root_dir = Path(os.path.expandvars(env_root)).expanduser()
    elif cfg_root is not None:
        root_dir = Path(cfg_root).expanduser()
    else:
        root_dir = APP_DIR

    env_port = _env_first("T3_KIT_BROWSER_PORT", "BOSS_BROWSER_PORT")
    port = 9222
    if env_port:
        try:
            port = int(env_port)
        except ValueError:
            port = int(cfg_port) if cfg_port is not None else 9222
    elif cfg_port is not None:
        try:
            port = int(cfg_port)
        except (TypeError, ValueError):
            port = 9222

    env_profile = _env_first("T3_KIT_BROWSER_PROFILE", "BOSS_BROWSER_PROFILE")
    env_state = _env_first("T3_KIT_BROWSER_STATE", "BOSS_BROWSER_STATE")
    env_accounts = _env_first("T3_KIT_BROWSER_ACCOUNTS", "BOSS_BROWSER_ACCOUNTS")
    env_shots = _env_first("T3_KIT_BROWSER_SCREENSHOTS", "BOSS_BROWSER_SCREENSHOTS")

    return {
        "root_dir": root_dir,
        "cdp_port": port,
        "profile_dir": Path(os.path.expandvars(env_profile)).expanduser() if env_profile else (root_dir / "profile"),
        "state_file": Path(os.path.expandvars(env_state)).expanduser() if env_state else (root_dir / "state.json"),
        "accounts_file": Path(os.path.expandvars(env_accounts)).expanduser() if env_accounts else (root_dir / "accounts.json"),
        "screenshots_dir": Path(os.path.expandvars(env_shots)).expanduser() if env_shots else (root_dir / "screenshots"),
    }


_INITIAL_DEFAULTS = resolve_browser_defaults()
DEFAULT_ROOT: Path = _INITIAL_DEFAULTS["root_dir"]
DEFAULT_PROFILE: Path = _INITIAL_DEFAULTS["profile_dir"]
DEFAULT_STATE: Path = _INITIAL_DEFAULTS["state_file"]
DEFAULT_ACCOUNTS: Path = _INITIAL_DEFAULTS["accounts_file"]
DEFAULT_SCREENSHOTS_DIR: Path = _INITIAL_DEFAULTS["screenshots_dir"]
DEFAULT_SCREENSHOT_KEEP = 50
DEFAULT_MAX_TABS = 6
MAX_FULL_PAGE_HEIGHT = 16384
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT: int = _INITIAL_DEFAULTS["cdp_port"]
BROWSER_CTL_VERSION = "1.3.0"
DOCS_ANNOTATE_INIT_SCRIPT = "window._docs_annotate_canvas_by_ext = 'always-on-t3-browser';"
INTERACTIVE_AX_ROLES = frozenset({
    "button", "link", "textbox", "searchbox", "combobox", "listbox", "option",
    "checkbox", "radio", "switch", "tab", "menuitem", "menuitemcheckbox",
    "menuitemradio", "slider", "spinbutton", "treeitem", "gridcell", "textarea",
    "heading", "img", "dialog", "alertdialog",
})

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
FORBIDDEN_PROFILE_SEGMENTS = ("emulatedantigravity",)

DEFAULT_ACCOUNT_CHECKS: list[dict[str, Any]] = []

CAPTCHA_URL_MARKERS = (
    "/cdn-cgi/challenge-platform",
    "challenges.cloudflare.com",
    "recaptcha/api",
    "hcaptcha.com",
    "arkoselabs.com",
    "funcaptcha",
    "/sorry/index",
)

CAPTCHA_TEXT_MARKERS = (
    "verify you are human",
    "i'm not a robot",
    "i am not a robot",
    "checking your browser",
    "just a moment...",
    "attention required! | cloudflare",
    "complete the security check",
    "solve this puzzle",
    "unusual traffic from your computer",
    "hcaptcha",
    "recaptcha",
    "cloudflare turnstile",
    "we are unable to process your request",
)

MFA_URL_MARKERS = (
    "duosecurity.com",
    "/challenge/totp",
    "/challenge/dp",
    "/sessions/two-factor",
    "/two-factor",
    "/checkpoint/challenge",
    "/mfa",
)

MFA_TEXT_MARKERS = (
    "two-factor authentication",
    "2-step verification",
    "enter the verification code",
    "authenticator app",
    "duo push",
    "approve sign in request",
    "check your phone",
    "verify it's you",
    "security key",
)

CAPTCHA_IFRAME_MARKERS = (
    "challenges.cloudflare.com",
    "turnstile",
    "google.com/recaptcha",
    "recaptcha.net",
    "hcaptcha.com",
    "arkoselabs.com",
    "funcaptcha",
    "geetest.com",
    "datadome.co",
    "captcha-delivery.com",
)

LOGIN_URL_MARKERS = (
    "/login",
    "/signin",
    "/sign-in",
    "/sign_in",
    "/auth/login",
    "/i/flow/login",
    "/uas/login",
    "/authwall",
    "/servicelogin",
    "/interactivelogin",
    "accounts.google.com/v3/signin",
    "login.microsoftonline.com",
    "github.com/session",
)

LOGIN_TEXT_MARKERS = (
    "sign in",
    "log in",
    "login",
    "enter your password",
    "forgot password",
    "welcome back",
)

CAPTCHA_SELECTOR_PATTERN = re.compile(
    r"(recaptcha|hcaptcha|turnstile|cf-challenge|captcha|arkose|funcaptcha)", re.IGNORECASE
)

_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class BrowserCtlError(RuntimeError):
    """Raised for recoverable controller errors."""


def validate_loopback_host(host: str) -> str:
    h = host.strip().lower()
    if h not in LOOPBACK_HOSTS:
        raise BrowserCtlError(
            f"Refusing non-loopback CDP host {host!r}; only {sorted(LOOPBACK_HOSTS)} are permitted."
        )
    return h


def validate_profile_dir(profile_dir: Path) -> Path:
    resolved = profile_dir.expanduser().resolve()
    lowered = str(resolved).replace("\\", "/").lower()
    for forbidden in FORBIDDEN_PROFILE_SEGMENTS:
        if forbidden in lowered:
            raise BrowserCtlError(
                f"Refusing profile path {resolved}: must stay strictly separate from {forbidden}."
            )
    return resolved


def format_host_port(host: str, port: int) -> str:
    """Format host:port for HTTP URLs and Host headers, bracketing IPv6 literals."""
    h = host.strip()
    if ":" in h and not (h.startswith("[") and h.endswith("]")):
        return f"[{h}]:{port}"
    return f"{h}:{port}"


def _build_gate_handoff(url: str, *, site: str | None = None) -> dict[str, Any]:
    _ = url
    resolved_site = (site or "").strip() or None
    return {
        "mode": "login-gui",
        "site": resolved_site,
        "url": None,
        "command": "python -I -B browser/browser_ctl.py login-gui --json",
        "hint": "Run `browser_ctl.py login-gui` over Tailscale RDP (:3389) to complete sign-in or challenge interactively.",
    }


def _make_gate(
    kind: str,
    reason: str,
    url: str,
    *,
    site: str | None = None,
) -> dict[str, Any]:
    handoff = _build_gate_handoff(url, site=site)
    action_hint = (
        f"Run `browser_ctl.py login-gui` over Tailscale RDP (:3389) to complete {kind} interactively."
    )
    return {
        "blocked": True,
        "kind": kind,
        "reason": reason,
        "needs_user_action": True,
        "action_hint": action_hint,
        "handoff": handoff,
    }


def detect_gate(
    url: str,
    title: str,
    text: str,
    *,
    iframes: list[Any] | None = None,
    captcha_dom: list[str] | bool | None = None,
    has_password_input: bool = False,
    has_otp_input: bool = False,
    site: str | None = None,
) -> dict[str, Any]:
    """Detect CAPTCHA / anti-bot, 2FA / MFA, or login gates without ever bypassing them."""
    url_l = (url or "").lower()
    title_l = (title or "").lower()
    text_l = (text or "")[:4000].lower()
    combined = f"{title_l}\n{text_l}"

    # Tier 1: CAPTCHA / anti-bot (URL, text, cross-origin iframes, DOM sitekey/challenge markers)
    for marker in CAPTCHA_URL_MARKERS:
        if marker in url_l:
            return _make_gate("captcha", f"CAPTCHA/anti-bot URL marker matched: {marker}", url, site=site)
    for marker in CAPTCHA_TEXT_MARKERS:
        if marker in combined:
            return _make_gate("captcha", f"CAPTCHA/anti-bot text marker matched: {marker}", url, site=site)
    for frame in (iframes or []):
        if isinstance(frame, dict):
            src_l = str(frame.get("src", "")).lower()
            ftitle_l = str(frame.get("title", "")).lower()
        else:
            src_l = str(frame).lower()
            ftitle_l = ""
        for marker in CAPTCHA_IFRAME_MARKERS:
            if marker in src_l or marker in ftitle_l:
                return _make_gate(
                    "captcha",
                    f"CAPTCHA/anti-bot iframe marker matched: {marker}",
                    url,
                    site=site,
                )
    if captcha_dom:
        detail = ", ".join(str(x) for x in captcha_dom[:5]) if isinstance(captcha_dom, list) else "dom-marker"
        return _make_gate("captcha", f"CAPTCHA/anti-bot DOM marker matched: {detail}", url, site=site)

    # Tier 2: 2FA / MFA
    for marker in MFA_URL_MARKERS:
        if marker in url_l:
            return _make_gate("2fa", f"2FA/MFA URL marker matched: {marker}", url, site=site)
    for marker in MFA_TEXT_MARKERS:
        if marker in combined:
            return _make_gate("2fa", f"2FA/MFA text marker matched: {marker}", url, site=site)
    if has_otp_input:
        return _make_gate("2fa", "2FA/MFA one-time-code input detected", url, site=site)

    # Tier 3: Login wall
    for marker in LOGIN_URL_MARKERS:
        if marker in url_l:
            return _make_gate("login", f"Login URL marker matched: {marker}", url, site=site)
    if has_password_input:
        for marker in LOGIN_TEXT_MARKERS:
            if marker in combined:
                return _make_gate(
                    "login",
                    f"Login form detected (password input + text marker: {marker})",
                    url,
                    site=site,
                )

    return {"blocked": False, "kind": None, "reason": None, "needs_user_action": False, "handoff": None}


def find_browser_binary(explicit: str | None = None) -> str:
    candidates: list[str] = []
    if explicit:
        candidates.append(explicit)
    env_bin = _env_first("T3_KIT_BROWSER_BIN", "BOSS_BROWSER_BIN")
    if env_bin:
        candidates.append(env_bin)
    candidates.extend([
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ])
    local_app = os.environ.get("LOCALAPPDATA", "")
    if local_app:
        for pattern in (
            os.path.join(local_app, "ms-playwright", "chromium-*", "chrome-win64", "chrome.exe"),
            os.path.join(local_app, "ms-playwright", "chromium-*", "chrome-win", "chrome.exe"),
        ):
            candidates.extend(sorted(glob.glob(pattern), reverse=True))

    for path in candidates:
        if path and os.path.isfile(path):
            return path
    raise BrowserCtlError("No Chromium/Chrome/Edge executable found. Pass --browser or set T3_KIT_BROWSER_BIN.")


def cdp_http_json(host: str, port: int, path: str, timeout: float = 2.0, method: str = "GET") -> Any:
    url = f"http://{format_host_port(host, port)}{path}"
    req = urllib.request.Request(url, method=method)
    try:
        with _NO_PROXY_OPENER.open(req, timeout=timeout) as resp:
            raw = resp.read()
            if not raw:
                return {}
            return json.loads(raw.decode("utf-8"))
    except urllib.error.URLError as exc:
        raise BrowserCtlError(f"CDP HTTP request failed ({url}): {exc}") from exc
    except json.JSONDecodeError as exc:
        raise BrowserCtlError(f"Invalid JSON from CDP ({url}): {exc}") from exc


def cdp_close_tab_http(host: str, port: int, tab_id: str, timeout: float = 2.0) -> bool:
    encoded = urllib.parse.quote(str(tab_id), safe="")
    url = f"http://{format_host_port(host, port)}/json/close/{encoded}"
    req = urllib.request.Request(url, method="GET")
    try:
        with _NO_PROXY_OPENER.open(req, timeout=timeout) as resp:
            resp.read()
            return 200 <= getattr(resp, "status", 200) < 300
    except urllib.error.URLError as exc:
        raise BrowserCtlError(f"CDP close tab failed ({url}): {exc}") from exc


class SimpleWSClient:
    """Minimal RFC 6455 WebSocket client over stdlib socket for sub-10ms local CDP."""

    def __init__(self, ws_url: str, timeout: float = 10.0) -> None:
        parsed = urllib.parse.urlparse(ws_url)
        if parsed.scheme != "ws":
            raise BrowserCtlError(f"Only ws:// loopback CDP URLs are supported, got: {ws_url}")
        host = validate_loopback_host(parsed.hostname or "")
        port = parsed.port or 80
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query

        self._sock = socket.create_connection((host, port), timeout=timeout)
        self._sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self._sock.settimeout(timeout)
        self._buf = bytearray()

        key = base64.b64encode(os.urandom(16)).decode("ascii")
        handshake = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {format_host_port(host, port)}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            "\r\n"
        ).encode("ascii")
        self._sock.sendall(handshake)

        while b"\r\n\r\n" not in self._buf:
            chunk = self._sock.recv(4096)
            if not chunk:
                self.close()
                raise BrowserCtlError("WebSocket closed during handshake.")
            self._buf.extend(chunk)

        header_end = self._buf.index(b"\r\n\r\n")
        header_bytes = bytes(self._buf[:header_end])
        del self._buf[: header_end + 4]
        status_line = header_bytes.split(b"\r\n", 1)[0].decode("latin1")
        if " 101 " not in status_line:
            self.close()
            raise BrowserCtlError(f"WebSocket handshake rejected: {status_line}")

        expected_accept = base64.b64encode(
            hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()
        ).decode("ascii")
        if expected_accept.encode("ascii") not in header_bytes:
            self.close()
            raise BrowserCtlError("WebSocket Sec-WebSocket-Accept mismatch.")

    def close(self) -> None:
        try:
            self._sock.close()
        except OSError:
            pass

    def __enter__(self) -> "SimpleWSClient":
        return self

    def __exit__(self, *_args: Any) -> None:
        self.close()

    def _recv_exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self._sock.recv(max(4096, n - len(self._buf)))
            if not chunk:
                raise BrowserCtlError("Unexpected EOF on CDP WebSocket.")
            self._buf.extend(chunk)
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        mask = os.urandom(4)
        length = len(payload)
        header = bytearray([0x80 | (opcode & 0x0F)])
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask)
        masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
        self._sock.sendall(bytes(header) + masked)

    def send_text(self, text: str) -> None:
        self._send_frame(0x1, text.encode("utf-8"))

    def recv_text(self, timeout: float | None = None) -> str:
        if timeout is not None:
            self._sock.settimeout(timeout)
        fragments: list[bytes] = []
        while True:
            b1, b2 = self._recv_exact(2)
            fin = bool(b1 & 0x80)
            opcode = b1 & 0x0F
            masked = bool(b2 & 0x80)
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._recv_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._recv_exact(8))[0]
            mask_key = self._recv_exact(4) if masked else b""
            payload = self._recv_exact(length) if length else b""
            if masked and payload:
                payload = bytes(b ^ mask_key[i & 3] for i, b in enumerate(payload))

            if opcode == 0x9:  # Ping
                self._send_frame(0xA, payload)
                continue
            if opcode == 0xA:  # Pong
                continue
            if opcode == 0x8:  # Close
                raise BrowserCtlError("CDP WebSocket closed by browser.")
            if opcode in (0x1, 0x2, 0x0):
                fragments.append(payload)
                if fin:
                    return b"".join(fragments).decode("utf-8", errors="replace")


class CDPSession:
    """Thin synchronous CDP JSON-RPC client over SimpleWSClient."""

    def __init__(self, ws_url: str, timeout: float = 10.0) -> None:
        self._ws = SimpleWSClient(ws_url, timeout=timeout)
        self._next_id = 1
        self.events: list[dict[str, Any]] = []

    def __enter__(self) -> "CDPSession":
        return self

    def __exit__(self, *_args: Any) -> None:
        self._ws.close()

    def call(self, method: str, params: dict[str, Any] | None = None, timeout: float = 10.0) -> dict[str, Any]:
        msg_id = self._next_id
        self._next_id += 1
        payload = {"id": msg_id, "method": method}
        if params:
            payload["params"] = params
        self._ws.send_text(json.dumps(payload, separators=(",", ":")))
        deadline = time.monotonic() + timeout
        while True:
            remaining = max(0.05, deadline - time.monotonic())
            raw = self._ws.recv_text(timeout=remaining)
            msg = json.loads(raw)
            if msg.get("id") == msg_id:
                if "error" in msg:
                    raise BrowserCtlError(f"CDP {method} failed: {msg['error']}")
                return msg.get("result", {})
            if "method" in msg:
                self.events.append(msg)
            if time.monotonic() >= deadline:
                raise BrowserCtlError(f"CDP {method} timed out after {timeout}s")

    def wait_for_event(self, event_name: str, timeout: float = 5.0) -> dict[str, Any] | None:
        for idx, ev in enumerate(self.events):
            if ev.get("method") == event_name:
                return self.events.pop(idx)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            remaining = max(0.05, deadline - time.monotonic())
            try:
                raw = self._ws.recv_text(timeout=remaining)
            except (socket.timeout, TimeoutError):
                return None
            msg = json.loads(raw)
            if msg.get("method") == event_name:
                return msg
            if "method" in msg:
                self.events.append(msg)
        return None


def load_state(state_path: Path) -> dict[str, Any]:
    if not state_path.is_file():
        return {}
    try:
        return json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def save_state(state_path: Path, data: dict[str, Any]) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = state_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    tmp.replace(state_path)


def _build_ref_map(ax_nodes: list[dict[str, Any]], *, url: str, snapshot_epoch: int) -> dict[str, dict[str, Any]]:
    ref_map: dict[str, dict[str, Any]] = {}
    for node in ax_nodes:
        ref = node.get("ref")
        bid = node.get("backendDOMNodeId")
        if ref and isinstance(bid, int) and bid > 0:
            ref_map[str(ref)] = {
                "backendDOMNodeId": bid,
                "role": str(node.get("role", "")),
                "name": str(node.get("name", "")),
                "url": url,
                "snapshot_epoch": snapshot_epoch,
            }
    return ref_map


def _save_tab_refs(
    state_path: Path | None,
    tab_id: str | None,
    url: str,
    ax_nodes: list[dict[str, Any]],
) -> tuple[int, dict[str, dict[str, Any]]]:
    if state_path is None or not tab_id:
        ref_map = _build_ref_map(ax_nodes, url=url, snapshot_epoch=1)
        return 1, ref_map
    state = load_state(state_path)
    tab_refs = state.get("tab_refs")
    if not isinstance(tab_refs, dict):
        tab_refs = {}
        state["tab_refs"] = tab_refs
    prev = tab_refs.get(tab_id) if isinstance(tab_refs.get(tab_id), dict) else {}
    epoch = int(prev.get("snapshot_epoch", 0)) + 1
    ref_map = _build_ref_map(ax_nodes, url=url, snapshot_epoch=epoch)
    tab_refs[str(tab_id)] = {
        "url": url,
        "snapshot_epoch": epoch,
        "refs": ref_map,
    }
    save_state(state_path, state)
    return epoch, ref_map


def _invalidate_tab_refs(state_path: Path | None, tab_id: str | None) -> None:
    if state_path is None or not tab_id or not state_path.is_file():
        return
    state = load_state(state_path)
    tab_refs = state.get("tab_refs")
    if isinstance(tab_refs, dict) and str(tab_id) in tab_refs:
        tab_refs.pop(str(tab_id), None)
        save_state(state_path, state)


def build_launch_args(
    browser_bin: str,
    profile_dir: Path,
    host: str,
    port: int,
    headless: bool,
    urls: list[str] | None = None,
) -> list[str]:
    host = validate_loopback_host(host)
    profile_dir = validate_profile_dir(profile_dir)
    args = [
        browser_bin,
        f"--remote-debugging-address={host}",
        f"--remote-debugging-port={port}",
        f"--user-data-dir={profile_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-networking",
        "--disable-sync",
        "--disable-popup-blocking",
        "--disable-features=TranslateUI",
        "--metrics-recording-only",
        "--password-store=basic",
    ]
    if headless:
        args.extend(["--headless=new", "--disable-gpu", "--window-size=1440,900"])
    else:
        args.append("--start-maximized")
    if urls:
        args.extend(urls)
    elif headless:
        args.append("about:blank")
    return args


def probe_cdp(host: str, port: int, timeout: float = 1.0) -> dict[str, Any] | None:
    try:
        data = cdp_http_json(host, port, "/json/version", timeout=timeout)
        return data if isinstance(data, dict) else None
    except BrowserCtlError:
        return None


def _get_max_tabs() -> int:
    raw = _env_first("T3_KIT_BROWSER_MAX_TABS", "BOSS_BROWSER_MAX_TABS") or str(DEFAULT_MAX_TABS)
    try:
        val = int(raw)
        return max(1, val)
    except ValueError:
        return DEFAULT_MAX_TABS


def list_page_targets(host: str, port: int, timeout: float = 2.0) -> list[dict[str, Any]]:
    raw = cdp_http_json(host, port, "/json/list", timeout=timeout)
    if not isinstance(raw, list):
        return []
    return [t for t in raw if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]


def enforce_tab_cap(
    host: str,
    port: int,
    *,
    max_tabs: int | None = None,
    reserve_slots: int = 0,
    keep_ids: set[str] | None = None,
) -> list[str]:
    """Close the oldest excess non-active page tabs via /json/close/{id} to stay within max_tabs."""
    limit = max(1, int(max_tabs)) if max_tabs is not None else _get_max_tabs()
    reserve = max(0, int(reserve_slots))
    pages = list_page_targets(host, port)
    if not pages:
        return []
    keep = {str(k) for k in (keep_ids or set()) if k}
    # Target count of existing tabs to keep before opening `reserve` new tabs.
    # Always retain at least 1 tab before opening a new one so Chromium does not exit.
    target_keep = max(1 if reserve > 0 else 0, limit - reserve)
    excess = len(pages) - target_keep
    if excess <= 0:
        return []

    # /json/list places the active/most-recent tab at index 0 and oldest tabs at the tail.
    protected = set(keep)
    if pages[0].get("id") and target_keep >= 1:
        protected.add(str(pages[0]["id"]))
    candidates = [p for p in reversed(pages) if p.get("id") and str(p["id"]) not in protected]
    closed: list[str] = []
    for tab in candidates:
        if len(closed) >= excess:
            break
        tid = str(tab["id"])
        try:
            if cdp_close_tab_http(host, port, tid, timeout=2.0):
                closed.append(tid)
        except BrowserCtlError:
            continue
    return closed


def _open_new_tab_capped(host: str, port: int, *, max_tabs: int | None = None) -> tuple[dict[str, Any], list[str]]:
    limit = max(1, int(max_tabs)) if max_tabs is not None else _get_max_tabs()
    reaped = enforce_tab_cap(host, port, max_tabs=limit, reserve_slots=1)
    target = cdp_http_json(host, port, "/json/new?about:blank", method="PUT")
    if not isinstance(target, dict) or not target.get("webSocketDebuggerUrl"):
        raise BrowserCtlError("Failed to create new tab via CDP.")
    if limit == 1 and target.get("id"):
        reaped.extend(enforce_tab_cap(host, port, max_tabs=1, reserve_slots=0, keep_ids={str(target["id"])}))
    return target, reaped


def select_target(host: str, port: int, tab_id: str | None = None) -> dict[str, Any]:
    pages = list_page_targets(host, port)
    if not pages:
        created = cdp_http_json(host, port, "/json/new?about:blank", method="PUT")
        if isinstance(created, dict) and created.get("webSocketDebuggerUrl"):
            return created
        raise BrowserCtlError("No open page targets and failed to create one.")
    if tab_id:
        for page in pages:
            if page.get("id") == tab_id or str(page.get("id", "")).startswith(tab_id):
                return page
        raise BrowserCtlError(f"Tab not found: {tab_id}")
    return pages[0]


def _spawn_detached(cmd: list[str], headless: bool) -> subprocess.Popen[bytes]:
    kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if os.name == "nt":
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
        if headless:
            flags |= getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        kwargs["creationflags"] = flags
        kwargs["close_fds"] = True
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(cmd, **kwargs)


def _terminate_pid(pid: int) -> None:
    if pid <= 0:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=5,
        )
    else:
        try:
            os.kill(pid, 15)
        except OSError:
            pass


def cmd_status(args: argparse.Namespace) -> dict[str, Any]:
    host = validate_loopback_host(args.host)
    profile_dir = validate_profile_dir(Path(args.profile_dir))
    state_path = Path(args.state_file)
    state = load_state(state_path)
    version = probe_cdp(host, args.port, timeout=1.0)
    tabs = list_page_targets(host, args.port, timeout=1.0) if version else []
    return {
        "ok": True,
        "running": bool(version),
        "host": host,
        "port": args.port,
        "mode": state.get("mode") if version else None,
        "pid": state.get("pid") if version else None,
        "browser": state.get("browser"),
        "profile_dir": str(profile_dir),
        "version": version,
        "tabs_count": len(tabs),
        "ws_url": version.get("webSocketDebuggerUrl") if version else None,
    }


def cmd_start(args: argparse.Namespace, *, force_gui: bool = False) -> dict[str, Any]:
    host = validate_loopback_host(args.host)
    profile_dir = validate_profile_dir(Path(args.profile_dir))
    state_path = Path(args.state_file)
    headless = False if force_gui else (not getattr(args, "headed", False))
    desired_mode = "gui" if not headless else "headless"

    existing = probe_cdp(host, args.port, timeout=1.0)
    if existing:
        state = load_state(state_path)
        if not force_gui or state.get("mode") == "gui":
            return {
                "ok": True,
                "already_running": True,
                "host": host,
                "port": args.port,
                "mode": state.get("mode", desired_mode),
                "pid": state.get("pid"),
                "profile_dir": str(profile_dir),
                "version": existing,
            }
        # Switching from headless to interactive GUI requires releasing profile lock.
        cmd_stop(args)

    profile_dir.mkdir(parents=True, exist_ok=True)
    browser_bin = find_browser_binary(getattr(args, "browser", None))
    urls: list[str] = list(getattr(args, "urls", None) or [])
    if force_gui and not urls and getattr(args, "open_defaults", False):
        urls = [item["url"] for item in load_account_checks(DEFAULT_ACCOUNTS) if isinstance(item, dict) and item.get("url")]

    cmd = build_launch_args(browser_bin, profile_dir, host, args.port, headless=headless, urls=urls)
    proc = _spawn_detached(cmd, headless=headless)

    deadline = time.monotonic() + float(getattr(args, "timeout", 15.0))
    version: dict[str, Any] | None = None
    while time.monotonic() < deadline:
        version = probe_cdp(host, args.port, timeout=0.5)
        if version:
            break
        if proc.poll() is not None:
            raise BrowserCtlError(f"Browser exited early with code {proc.returncode}.")
        time.sleep(0.15)

    if not version:
        _terminate_pid(proc.pid)
        raise BrowserCtlError(f"Timed out waiting for CDP on {host}:{args.port}.")

    state = {
        "pid": proc.pid,
        "host": host,
        "port": args.port,
        "mode": desired_mode,
        "browser": browser_bin,
        "profile_dir": str(profile_dir),
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    save_state(state_path, state)
    result: dict[str, Any] = {
        "ok": True,
        "already_running": False,
        **state,
        "version": version,
    }
    if force_gui:
        result["rdp_hint"] = (
            "Connect over Tailscale RDP (:3389) to sign into your configured accounts. "
            "Sessions persist in profile_dir; run `browser_ctl.py start` "
            "afterward if you want to return to headless mode."
        )
    return result


def cmd_stop(args: argparse.Namespace) -> dict[str, Any]:
    host = validate_loopback_host(args.host)
    state_path = Path(args.state_file)
    state = load_state(state_path)
    version = probe_cdp(host, args.port, timeout=1.0)
    stopped_via = "not_running"

    if version and version.get("webSocketDebuggerUrl"):
        try:
            with CDPSession(version["webSocketDebuggerUrl"], timeout=3.0) as cdp:
                cdp.call("Browser.close", timeout=3.0)
            stopped_via = "cdp_browser_close"
        except Exception:
            stopped_via = "taskkill"

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if not probe_cdp(host, args.port, timeout=0.4):
                break
            time.sleep(0.15)

    if probe_cdp(host, args.port, timeout=0.5) and state.get("pid"):
        _terminate_pid(int(state["pid"]))
        stopped_via = "taskkill"
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            if not probe_cdp(host, args.port, timeout=0.4):
                break
            time.sleep(0.15)

    if state_path.exists():
        try:
            state_path.unlink()
        except OSError:
            pass

    still_up = bool(probe_cdp(host, args.port, timeout=0.5))
    return {"ok": not still_up, "stopped": not still_up, "method": stopped_via, "host": host, "port": args.port}


def cmd_tabs(args: argparse.Namespace) -> dict[str, Any]:
    host = validate_loopback_host(args.host)
    pages = list_page_targets(host, args.port)
    tabs = [
        {"id": p.get("id"), "title": p.get("title", ""), "url": p.get("url", "")}
        for p in pages
    ]
    return {"ok": True, "count": len(tabs), "tabs": tabs}


def _eval_page_meta(cdp: CDPSession, max_chars: int = 2000) -> dict[str, Any]:
    expr = (
        "(() => { "
        "const iframes = Array.from(document.querySelectorAll('iframe')).slice(0, 40).map(f => ({ "
        "src: (f.getAttribute('src') || f.src || '').slice(0, 500), "
        "title: (f.getAttribute('title') || '').slice(0, 120) "
        "})); "
        "const captchaMarkers = []; "
        "for (const s of ['[data-sitekey]', '.g-recaptcha', '.h-captcha', '.cf-turnstile', "
        "'#cf-challenge-running', '#challenge-form', 'input[name=\"cf-turnstile-response\"]', "
        "'textarea[name=\"g-recaptcha-response\"]', 'textarea[name=\"h-captcha-response\"]', '#arkose']) { "
        "if (document.querySelector(s)) captchaMarkers.push(s); } "
        "return { "
        "url: location.href, "
        "title: document.title || '', "
        f"text: (document.body ? document.body.innerText : '').slice(0, {int(max_chars)}), "
        "iframes, "
        "captcha_dom: captchaMarkers, "
        "has_password_input: Boolean(document.querySelector('input[type=\"password\"]')), "
        "has_otp_input: Boolean(document.querySelector('input[autocomplete=\"one-time-code\"], input[name*=\"totp\" i], input[name*=\"otp\" i], input[name*=\"2fa\" i], input[id*=\"totp\" i], input[id*=\"otp\" i]')) "
        "}; })()"
    )
    res = cdp.call("Runtime.evaluate", {"expression": expr, "returnByValue": True})
    val = res.get("result", {}).get("value")
    if isinstance(val, dict):
        return val
    return {"url": "", "title": "", "text": "", "iframes": [], "captcha_dom": [], "has_password_input": False, "has_otp_input": False}


def _detect_gate_from_meta(
    meta: dict[str, Any],
    *,
    fallback_url: str = "",
    site: str | None = None,
) -> dict[str, Any]:
    return detect_gate(
        meta.get("url") or fallback_url,
        meta.get("title", ""),
        meta.get("text", ""),
        iframes=meta.get("iframes"),
        captcha_dom=meta.get("captcha_dom"),
        has_password_input=bool(meta.get("has_password_input", False)),
        has_otp_input=bool(meta.get("has_otp_input", False)),
        site=site,
    )


def _gate_stop_result(
    meta: dict[str, Any],
    gate: dict[str, Any],
    *,
    tab_id: str | None = None,
    t0: float | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    res: dict[str, Any] = {
        "ok": False,
        "tab_id": tab_id,
        "url": meta.get("url", ""),
        "title": meta.get("title", ""),
        "gate": gate,
        "error": f"Stopped at {gate.get('kind')} gate: {gate.get('reason')}",
    }
    if extra:
        res.update(extra)
    if t0 is not None:
        res["elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 2)
    return res


def _get_screenshots_dir() -> Path:
    raw = _env_first("T3_KIT_BROWSER_SCREENSHOTS", "BOSS_BROWSER_SCREENSHOTS")
    if raw:
        return Path(os.path.expandvars(raw)).expanduser().resolve()
    return resolve_browser_defaults()["screenshots_dir"].expanduser().resolve()


def _get_screenshot_keep() -> int:
    raw = _env_first("T3_KIT_BROWSER_SCREENSHOT_KEEP", "BOSS_BROWSER_SCREENSHOT_KEEP") or str(DEFAULT_SCREENSHOT_KEEP)
    try:
        val = int(raw)
        return max(1, val)
    except ValueError:
        return DEFAULT_SCREENSHOT_KEEP


def _slugify_for_screenshot(url: str = "", title: str = "") -> str:
    candidate = ""
    if url:
        parsed = urllib.parse.urlparse(url)
        host = (parsed.hostname or "").strip().lower()
        path = (parsed.path or "").strip("/").lower()
        candidate = f"{host}-{path}" if path else host
    if not candidate and title:
        candidate = title.lower()
    slug = re.sub(r"[^a-z0-9]+", "-", candidate).strip("-")[:32].strip("-")
    return slug or "page"


def _resolve_screenshot_path(out: str | None, *, url: str = "", title: str = "") -> tuple[Path, bool]:
    shots_dir = _get_screenshots_dir()
    if not out or str(out).strip().lower() == "auto":
        ts = time.strftime("%Y%m%d-%H%M%S", time.localtime())
        slug = _slugify_for_screenshot(url=url, title=title)
        suffix = os.urandom(2).hex()
        return shots_dir / f"{ts}-{slug}-{suffix}.png", True
    resolved = Path(out).expanduser().resolve()
    should_prune = resolved.parent == shots_dir
    return resolved, should_prune


def _prune_screenshots(directory: Path, keep: int) -> int:
    if keep < 1 or not directory.is_dir():
        return 0
    pngs = list(directory.glob("*.png"))
    if len(pngs) <= keep:
        return 0
    def _sort_key(p: Path) -> tuple[int, str]:
        try:
            return (p.stat().st_mtime_ns, p.name)
        except OSError:
            return (0, p.name)
    pngs.sort(key=_sort_key, reverse=True)
    removed = 0
    for old in pngs[keep:]:
        try:
            old.unlink()
            removed += 1
        except OSError:
            pass
    return removed


def _format_screenshot_markdown(path: Path, *, title: str = "", url: str = "") -> str:
    label_raw = (title or url or path.stem).replace("\r", " ").replace("\n", " ")
    label = re.sub(r"[\[\]]", "", label_raw).strip()[:120] or path.stem
    return f"![{label}]({path.as_posix()})"


def _parse_viewport(viewport: str) -> tuple[int, int]:
    m = re.fullmatch(r"\s*(\d+)\s*[xX]\s*(\d+)\s*", viewport or "")
    if not m:
        raise BrowserCtlError(f"--viewport must be in WxH format (e.g. 1280x720), got {viewport!r}")
    w, h = int(m.group(1)), int(m.group(2))
    if w < 100 or w > 7680 or h < 100 or h > 4320:
        raise BrowserCtlError(f"--viewport dimensions out of range (100..7680 x 100..4320), got {w}x{h}")
    return w, h


def _cdp_screenshot(
    cdp: CDPSession,
    *,
    out: str | None = None,
    full_page: bool = False,
    selector: str | None = None,
    viewport: str | None = None,
    meta: dict[str, Any] | None = None,
    gate: dict[str, Any] | None = None,
    site: str | None = None,
) -> dict[str, Any]:
    override_active = False
    try:
        if viewport is not None:
            vw, vh = _parse_viewport(viewport)
            cdp.call(
                "Emulation.setDeviceMetricsOverride",
                {"width": vw, "height": vh, "deviceScaleFactor": 1, "mobile": False},
            )
            override_active = True
        if meta is None:
            meta = _eval_page_meta(cdp, max_chars=2500)
        if gate is None:
            gate = _detect_gate_from_meta(meta, site=site)

        params: dict[str, Any] = {"format": "png"}
        if selector:
            sel_json = json.dumps(selector)
            expr = (
                f"(() => {{ const el = document.querySelector({sel_json}); "
                "if (!el) return {found: false}; "
                "el.scrollIntoView({block: 'center', inline: 'center'}); "
                "const r = el.getBoundingClientRect(); "
                "return {found: true, x: Math.max(0, r.left + window.scrollX), "
                "y: Math.max(0, r.top + window.scrollY), "
                "width: Math.max(1, r.width), height: Math.max(1, r.height)}; })()"
            )
            rect_res = cdp.call("Runtime.evaluate", {"expression": expr, "returnByValue": True})
            rect = rect_res.get("result", {}).get("value") or {}
            if not rect.get("found"):
                raise BrowserCtlError(f"Selector not found: {selector}")
            params["captureBeyondViewport"] = True
            params["clip"] = {
                "x": float(rect["x"]),
                "y": float(rect["y"]),
                "width": float(rect["width"]),
                "height": min(float(MAX_FULL_PAGE_HEIGHT), float(rect["height"])),
                "scale": 1,
            }
        elif full_page:
            metrics = cdp.call("Page.getLayoutMetrics")
            size = metrics.get("cssContentSize") or metrics.get("contentSize") or {}
            width = max(1, math.ceil(float(size.get("width", 1440))))
            height = min(MAX_FULL_PAGE_HEIGHT, max(1, math.ceil(float(size.get("height", 900)))))
            params["captureBeyondViewport"] = True
            params["clip"] = {"x": 0, "y": 0, "width": width, "height": height, "scale": 1}

        res = cdp.call("Page.captureScreenshot", params, timeout=15.0)
        raw = base64.b64decode(res.get("data", ""))
        out_path, should_prune = _resolve_screenshot_path(out, url=meta.get("url", ""), title=meta.get("title", ""))
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(raw)
        if should_prune:
            _prune_screenshots(out_path.parent, _get_screenshot_keep())
        posix_path = out_path.as_posix()
        markdown = _format_screenshot_markdown(out_path, title=meta.get("title", ""), url=meta.get("url", ""))
        return {
            "ok": not gate["blocked"],
            "url": meta.get("url", ""),
            "title": meta.get("title", ""),
            "path": posix_path,
            "markdown": markdown,
            "bytes": len(raw),
            "gate": gate,
        }
    finally:
        if override_active:
            try:
                cdp.call("Emulation.clearDeviceMetricsOverride", timeout=3.0)
            except BrowserCtlError:
                pass


def _validate_port(port: Any) -> int:
    if isinstance(port, bool) or not isinstance(port, int) or port < 1 or port > 65535:
        raise BrowserCtlError(f"--port must be an integer in 1..65535, got {port!r}")
    return port


def _validate_wait(wait: Any, flag: str = "--wait") -> float:
    if isinstance(wait, bool) or not isinstance(wait, (int, float)) or not math.isfinite(wait) or wait < 0.0 or wait > 300.0:
        raise BrowserCtlError(f"{flag} must be a finite number in 0..300, got {wait!r}")
    return float(wait)


def _validate_timeout(timeout: Any, flag: str = "--timeout") -> float:
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout < 0.0 or timeout > 300.0:
        raise BrowserCtlError(f"{flag} must be a finite number in 0..300, got {timeout!r}")
    return float(timeout)


_validate_positive_timeout = _validate_timeout


def _validate_positive_int(val: Any, flag: str, upper: int = 1000000) -> int:
    if isinstance(val, bool) or not isinstance(val, int) or val < 1 or val > upper:
        raise BrowserCtlError(f"{flag} must be an integer in 1..{upper}, got {val!r}")
    return val


def _validate_cli_numeric_args(args: argparse.Namespace) -> None:
    _validate_port(getattr(args, "port", DEFAULT_PORT))
    if hasattr(args, "wait"):
        _validate_wait(args.wait, "--wait")
    if hasattr(args, "timeout"):
        _validate_timeout(args.timeout, "--timeout")
    if hasattr(args, "max_nodes"):
        _validate_positive_int(args.max_nodes, "--max-nodes", upper=50000)
    if hasattr(args, "max_chars"):
        _validate_positive_int(args.max_chars, "--max-chars", upper=1000000)
    if hasattr(args, "limit"):
        _validate_positive_int(args.limit, "--limit", upper=10000)
    if hasattr(args, "ttl"):
        _validate_positive_int(args.ttl, "--ttl", upper=3600)
    if hasattr(args, "viewport") and args.viewport is not None:
        _parse_viewport(args.viewport)


_LOCATOR_REF_RE = re.compile(r"^(?:@|ref=@?)([a-zA-Z0-9_-]+)$", re.IGNORECASE)
_LOCATOR_ROLE_RE = re.compile(
    r'^role=([a-zA-Z0-9_-]+)(?:\[name=(?:"((?:\\.|[^"\\])*)"|\'((?:\\.|[^\'\\])*)\'|([^\]]*))\])?$',
    re.IGNORECASE,
)
_LOCATOR_LABEL_RE = re.compile(r'^label=(?:"((?:\\.|[^"\\])*)"|\'((?:\\.|[^\'\\])*)\'|(.*))$', re.IGNORECASE)
_LOCATOR_TEXT_RE = re.compile(r'^text=(?:"((?:\\.|[^"\\])*)"|\'((?:\\.|[^\'\\])*)\'|(.*))$', re.IGNORECASE)


def _unescape_locator_value(val: str) -> str:
    return val.replace('\\"', '"').replace("\\'", "'").replace("\\\\", "\\")


def _parse_locator(raw: str) -> dict[str, Any]:
    """Parse a multi-strategy locator: @eN, role=..., label=..., text=..., css=..., or bare CSS."""
    text = (raw or "").strip()
    if not text:
        raise BrowserCtlError("Locator/selector must be a non-empty string.")
    m = _LOCATOR_REF_RE.match(text)
    if m:
        return {"strategy": "ref", "ref": m.group(1), "raw": text}
    m = _LOCATOR_ROLE_RE.match(text)
    if m:
        role_val = m.group(1).strip().lower()
        raw_name = m.group(2) if m.group(2) is not None else (m.group(3) if m.group(3) is not None else m.group(4))
        name_val = _unescape_locator_value(raw_name.strip()) if raw_name is not None else None
        return {"strategy": "role", "role": role_val, "name": name_val, "raw": text}
    m = _LOCATOR_LABEL_RE.match(text)
    if m:
        raw_lbl = m.group(1) if m.group(1) is not None else (m.group(2) if m.group(2) is not None else m.group(3))
        return {"strategy": "label", "label": _unescape_locator_value((raw_lbl or "").strip()), "raw": text}
    m = _LOCATOR_TEXT_RE.match(text)
    if m:
        raw_txt = m.group(1) if m.group(1) is not None else (m.group(2) if m.group(2) is not None else m.group(3))
        return {"strategy": "text", "text": _unescape_locator_value((raw_txt or "").strip()), "raw": text}
    if text.lower().startswith("css="):
        css_val = text[4:].strip()
        if not css_val:
            raise BrowserCtlError("css= locator requires a non-empty CSS selector.")
        return {"strategy": "css", "css": css_val, "raw": text}
    return {"strategy": "css", "css": text, "raw": text}


_JS_SHADOW_HELPERS = (
    "function _allEls(root) { "
    "  const out = []; "
    "  const stack = [root]; "
    "  while (stack.length) { "
    "    const cur = stack.pop(); "
    "    if (!cur || !cur.querySelectorAll) continue; "
    "    const kids = cur.querySelectorAll('*'); "
    "    for (let i = 0; i < kids.length; i++) { "
    "      const el = kids[i]; "
    "      out.push(el); "
    "      if (el.shadowRoot) stack.push(el.shadowRoot); "
    "    } "
    "  } "
    "  return out; "
    "} "
    "function _queryCssDeep(sel) { "
    "  try { const direct = document.querySelector(sel); if (direct) return direct; } catch (_) {} "
    "  const stack = [document]; "
    "  while (stack.length) { "
    "    const cur = stack.pop(); "
    "    if (!cur || !cur.querySelectorAll) continue; "
    "    const kids = cur.querySelectorAll('*'); "
    "    for (let i = 0; i < kids.length; i++) { "
    "      const sr = kids[i].shadowRoot; "
    "      if (sr) { "
    "        try { const hit = sr.querySelector(sel); if (hit) return hit; } catch (_) {} "
    "        stack.push(sr); "
    "      } "
    "    } "
    "  } "
    "  return null; "
    "} "
    "function _queryAllCssDeep(sel) { "
    "  const out = []; "
    "  try { out.push(...Array.from(document.querySelectorAll(sel))); } catch (_) {} "
    "  if (out.length) return out; "
    "  const stack = [document]; "
    "  while (stack.length) { "
    "    const cur = stack.pop(); "
    "    if (!cur || !cur.querySelectorAll) continue; "
    "    const kids = cur.querySelectorAll('*'); "
    "    for (let i = 0; i < kids.length; i++) { "
    "      const sr = kids[i].shadowRoot; "
    "      if (sr) { "
    "        try { out.push(...Array.from(sr.querySelectorAll(sel))); } catch (_) {} "
    "        stack.push(sr); "
    "      } "
    "    } "
    "  } "
    "  return out; "
    "} "
    "function _labelForEl(el) { "
    "  const parts = []; "
    "  const al = el.getAttribute && el.getAttribute('aria-label'); "
    "  if (al) parts.push(al); "
    "  const alb = el.getAttribute && el.getAttribute('aria-labelledby'); "
    "  if (alb) { "
    "    const rn = el.getRootNode ? el.getRootNode() : document; "
    "    const txt = alb.split(/\\s+/).map(id => { const t = rn.getElementById ? rn.getElementById(id) : document.getElementById(id); return t ? (t.innerText || t.textContent || '').trim() : ''; }).filter(Boolean).join(' '); "
    "    if (txt) parts.push(txt); "
    "  } "
    "  if (el.labels && el.labels.length) { "
    "    for (const lb of Array.from(el.labels)) { const t = (lb.innerText || lb.textContent || '').trim(); if (t) parts.push(t); } "
    "  } "
    "  if (el.id) { "
    "    const rn = el.getRootNode ? el.getRootNode() : document; "
    "    const lbs = rn.querySelectorAll ? Array.from(rn.querySelectorAll('label[for]')).filter(lb => lb.getAttribute('for') === el.id) : []; "
    "    for (const lb of lbs) { const t = (lb.innerText || lb.textContent || '').trim(); if (t) parts.push(t); } "
    "  } "
    "  const wrap = el.closest && el.closest('label'); "
    "  if (wrap) { const t = (wrap.innerText || wrap.textContent || '').trim(); if (t) parts.push(t); } "
    "  const ph = el.getAttribute && el.getAttribute('placeholder'); "
    "  if (ph) parts.push(ph); "
    "  return parts.map(s => s.trim()).filter(Boolean); "
    "} "
    "function _findByLabel(target) { "
    "  const needle = String(target || '').trim().toLowerCase(); "
    "  if (!needle) return null; "
    "  const els = _allEls(document); "
    "  const isCtrl = e => ['INPUT','TEXTAREA','SELECT','BUTTON'].includes(e.tagName) || e.isContentEditable || e.getAttribute('contenteditable') === 'true' || e.getAttribute('contenteditable') === '' || ['textbox','searchbox','combobox','button','checkbox','radio','switch'].includes((e.getAttribute('role') || '').toLowerCase()); "
    "  let subMatch = null; "
    "  for (const el of els) { "
    "    if (!isCtrl(el)) continue; "
    "    const labels = _labelForEl(el); "
    "    for (const lb of labels) { "
    "      const low = lb.toLowerCase(); "
    "      if (low === needle) return el; "
    "      if (!subMatch && low.includes(needle)) subMatch = el; "
    "    } "
    "  } "
    "  return subMatch; "
    "} "
    "function _findByText(target) { "
    "  const needle = String(target || '').trim().toLowerCase(); "
    "  if (!needle) return null; "
    "  const els = _allEls(document); "
    "  const skip = new Set(['SCRIPT','STYLE','NOSCRIPT','TEMPLATE','HEAD','META','LINK']); "
    "  let exactBest = null; let exactLen = Infinity; "
    "  let subBest = null; let subLen = Infinity; "
    "  for (const el of els) { "
    "    if (skip.has(el.tagName)) continue; "
    "    const st = window.getComputedStyle(el); "
    "    if (st && (st.display === 'none' || st.visibility === 'hidden')) continue; "
    "    const t = (el.innerText || el.textContent || '').trim(); "
    "    if (!t) continue; "
    "    const low = t.toLowerCase(); "
    "    if (low === needle) { "
    "      if (t.length <= exactLen) { exactBest = el; exactLen = t.length; } "
    "    } else if (low.includes(needle)) { "
    "      if (t.length < subLen) { subBest = el; subLen = t.length; } "
    "    } "
    "  } "
    "  return exactBest || subBest; "
    "} "
)


def _resolve_locator_object_id(
    cdp: CDPSession,
    locator: dict[str, Any],
    *,
    tab_id: str | None = None,
    state_path: Path | None = None,
    ref_store: dict[str, Any] | None = None,
    current_url: str = "",
) -> dict[str, Any]:
    strategy = locator["strategy"]
    if strategy == "ref":
        ref_key = locator["ref"]
        stored_entry: dict[str, Any] | None = None
        stored_url = ""
        if isinstance(ref_store, dict) and isinstance(ref_store.get("refs"), dict) and ref_store.get("refs"):
            stored_url = str(ref_store.get("url", ""))
            if current_url and stored_url and stored_url != current_url:
                ref_store["refs"] = {}
                _invalidate_tab_refs(state_path, tab_id)
                raise BrowserCtlError(
                    f"Ref @{ref_key} is stale (page navigated from {stored_url!r} to {current_url!r}); run `snapshot` again."
                )
            stored_entry = ref_store["refs"].get(ref_key)
        if stored_entry is None and state_path is not None and tab_id:
            state = load_state(state_path)
            tab_entry = (state.get("tab_refs") or {}).get(str(tab_id))
            if isinstance(tab_entry, dict):
                stored_url = str(tab_entry.get("url", ""))
                if current_url and stored_url and stored_url != current_url:
                    _invalidate_tab_refs(state_path, tab_id)
                    raise BrowserCtlError(
                        f"Ref @{ref_key} is stale (page navigated from {stored_url!r} to {current_url!r}); run `snapshot` again."
                    )
                refs_dict = tab_entry.get("refs")
                if isinstance(refs_dict, dict):
                    stored_entry = refs_dict.get(ref_key)
        if not isinstance(stored_entry, dict) or not stored_entry.get("backendDOMNodeId"):
            raise BrowserCtlError(f"Unknown ref @{ref_key}; run `snapshot` first.")
        bid = int(stored_entry["backendDOMNodeId"])
        try:
            res = cdp.call("DOM.resolveNode", {"backendNodeId": bid}, timeout=5.0)
        except BrowserCtlError:
            return {"found": False, "strategy": "ref", "object_id": None, "backend_node_id": bid}
        obj_id = (res.get("object") or {}).get("objectId")
        return {"found": bool(obj_id), "strategy": "ref", "object_id": obj_id, "backend_node_id": bid}

    if strategy == "role":
        target_role = locator["role"]
        target_name = locator.get("name")
        ax_res = cdp.call("Accessibility.getFullAXTree", {"depth": 8}, timeout=5.0)
        nodes = ax_res.get("nodes", [])
        exact_bid: int | None = None
        sub_bid: int | None = None
        for node in nodes:
            if node.get("ignored"):
                continue
            role = str((node.get("role") or {}).get("value", "")).lower()
            if role != target_role:
                continue
            bid = node.get("backendDOMNodeId")
            if not isinstance(bid, int) or bid <= 0:
                continue
            if target_name is None:
                exact_bid = bid
                break
            name = str((node.get("name") or {}).get("value", "")).strip()
            if name.lower() == target_name.lower():
                exact_bid = bid
                break
            if sub_bid is None and target_name.lower() in name.lower():
                sub_bid = bid
        chosen = exact_bid or sub_bid
        if not chosen:
            return {"found": False, "strategy": "role", "object_id": None, "backend_node_id": None}
        try:
            res = cdp.call("DOM.resolveNode", {"backendNodeId": chosen}, timeout=5.0)
        except BrowserCtlError:
            return {"found": False, "strategy": "role", "object_id": None, "backend_node_id": chosen}
        obj_id = (res.get("object") or {}).get("objectId")
        return {"found": bool(obj_id), "strategy": "role", "object_id": obj_id, "backend_node_id": chosen}

    if strategy == "label":
        arg_json = json.dumps(locator["label"])
        expr = f"(() => {{ {_JS_SHADOW_HELPERS} return _findByLabel({arg_json}); }})()"
    elif strategy == "text":
        arg_json = json.dumps(locator["text"])
        expr = f"(() => {{ {_JS_SHADOW_HELPERS} return _findByText({arg_json}); }})()"
    else:
        arg_json = json.dumps(locator["css"])
        expr = f"(() => {{ {_JS_SHADOW_HELPERS} return _queryCssDeep({arg_json}); }})()"

    res = cdp.call("Runtime.evaluate", {"expression": expr, "returnByValue": False}, timeout=5.0)
    if "exceptionDetails" in res:
        return {"found": False, "strategy": strategy, "object_id": None, "backend_node_id": None}
    obj = res.get("result") or {}
    obj_id = obj.get("objectId") if obj.get("subtype") not in ("null", "error") else None
    return {"found": bool(obj_id), "strategy": strategy, "object_id": obj_id, "backend_node_id": None}


_JS_CHECK_ACTIONABLE = (
    "function() { "
    "const attached = this.isConnected !== false; "
    "const st = window.getComputedStyle(this); "
    "const r = this.getBoundingClientRect(); "
    "const visible = attached && r.width > 0 && r.height > 0 && st.visibility !== 'hidden' && st.display !== 'none' && parseFloat(st.opacity || '1') > 0; "
    "const enabled = !this.disabled && this.getAttribute('aria-disabled') !== 'true'; "
    "const ce = Boolean(this.isContentEditable || this.getAttribute('contenteditable') === 'true' || this.getAttribute('contenteditable') === ''); "
    "return { "
    "  attached, visible, enabled, tag: this.tagName || '', isContentEditable: ce, "
    "  rect: {left: r.left, top: r.top, width: r.width, height: r.height, x: r.left + r.width / 2, y: r.top + r.height / 2} "
    "}; }"
)


def _wait_for_actionable(
    cdp: CDPSession,
    selector: str,
    *,
    timeout: float = 10.0,
    tab_id: str | None = None,
    state_path: Path | None = None,
    ref_store: dict[str, Any] | None = None,
    site: str | None = None,
) -> dict[str, Any]:
    """Poll until locator resolves to an attached, visible, enabled, position-stable element or gate triggers."""
    timeout = _validate_timeout(timeout, "--timeout")
    locator = _parse_locator(selector)
    deadline = time.monotonic() + timeout
    last_reason = f"Selector not found: {selector}"
    while True:
        meta = _eval_page_meta(cdp, max_chars=2500)
        gate = _detect_gate_from_meta(meta, site=site)
        if gate["blocked"]:
            return {"blocked": True, "meta": meta, "gate": gate, "strategy": locator["strategy"]}
        resolved = _resolve_locator_object_id(
            cdp,
            locator,
            tab_id=tab_id,
            state_path=state_path,
            ref_store=ref_store,
            current_url=meta.get("url", ""),
        )
        if resolved.get("found") and resolved.get("object_id"):
            obj_id = resolved["object_id"]
            chk1 = cdp.call(
                "Runtime.callFunctionOn",
                {"objectId": obj_id, "functionDeclaration": _JS_CHECK_ACTIONABLE, "returnByValue": True},
                timeout=5.0,
            )
            info1 = (chk1.get("result") or {}).get("value") or {}
            if not info1.get("attached"):
                last_reason = f"Element detached: {selector}"
            elif not info1.get("visible"):
                last_reason = f"Element not visible: {selector}"
            elif not info1.get("enabled"):
                last_reason = f"Element disabled: {selector}"
            else:
                time.sleep(0.05)
                chk2 = cdp.call(
                    "Runtime.callFunctionOn",
                    {"objectId": obj_id, "functionDeclaration": _JS_CHECK_ACTIONABLE, "returnByValue": True},
                    timeout=5.0,
                )
                info2 = (chk2.get("result") or {}).get("value") or {}
                r1 = info1.get("rect") or {}
                r2 = info2.get("rect") or {}
                stable = (
                    bool(info2.get("attached"))
                    and bool(info2.get("visible"))
                    and bool(info2.get("enabled"))
                    and abs(float(r1.get("left", 0)) - float(r2.get("left", 0))) < 1.0
                    and abs(float(r1.get("top", 0)) - float(r2.get("top", 0))) < 1.0
                    and abs(float(r1.get("width", 0)) - float(r2.get("width", 0))) < 1.0
                    and abs(float(r1.get("height", 0)) - float(r2.get("height", 0))) < 1.0
                )
                if stable:
                    return {
                        "blocked": False,
                        "meta": meta,
                        "gate": gate,
                        "object_id": obj_id,
                        "backend_node_id": resolved.get("backend_node_id"),
                        "info": info2,
                        "strategy": locator["strategy"],
                    }
                last_reason = f"Element position unstable: {selector}"
        else:
            last_reason = f"Selector not found: {selector}"
        if time.monotonic() >= deadline:
            raise BrowserCtlError(f"Actionability timeout after {timeout}s ({last_reason})")
        time.sleep(min(0.1, max(0.01, deadline - time.monotonic())))


def _cdp_wait(
    cdp: CDPSession,
    *,
    selector: str | None = None,
    text: str | None = None,
    timeout: float = 10.0,
    tab_id: str | None = None,
    state_path: Path | None = None,
    ref_store: dict[str, Any] | None = None,
    site: str | None = None,
) -> dict[str, Any]:
    if not selector and not text:
        raise BrowserCtlError("wait requires --selector and/or --text.")
    timeout = _validate_positive_timeout(timeout, "--timeout")
    t0 = time.perf_counter()
    deadline = time.monotonic() + timeout
    locator = _parse_locator(selector) if selector else None
    txt_json = json.dumps(text) if text else "null"
    if locator is None or locator["strategy"] == "css":
        sel_json = json.dumps(locator["css"]) if locator else "null"
        check_expr = (
            "(() => { "
            f"{_JS_SHADOW_HELPERS} "
            f"const sel = {sel_json}; const txt = {txt_json}; "
            "const selOk = !sel || Boolean(_queryCssDeep(sel)); "
            "const bodyTxt = document.body ? (document.body.innerText || '') : ''; "
            "const txtOk = !txt || bodyTxt.includes(txt); "
            "return {matched: selOk && txtOk, selOk, txtOk}; })()"
        )
    elif locator["strategy"] == "label":
        lbl_json = json.dumps(locator["label"])
        check_expr = (
            "(() => { "
            f"{_JS_SHADOW_HELPERS} "
            f"const txt = {txt_json}; "
            f"const selOk = Boolean(_findByLabel({lbl_json})); "
            "const bodyTxt = document.body ? (document.body.innerText || '') : ''; "
            "const txtOk = !txt || bodyTxt.includes(txt); "
            "return {matched: selOk && txtOk, selOk, txtOk}; })()"
        )
    elif locator["strategy"] == "text":
        loc_txt_json = json.dumps(locator["text"])
        check_expr = (
            "(() => { "
            f"{_JS_SHADOW_HELPERS} "
            f"const txt = {txt_json}; "
            f"const selOk = Boolean(_findByText({loc_txt_json})); "
            "const bodyTxt = document.body ? (document.body.innerText || '') : ''; "
            "const txtOk = !txt || bodyTxt.includes(txt); "
            "return {matched: selOk && txtOk, selOk, txtOk}; })()"
        )
    else:
        check_expr = None

    while True:
        meta = _eval_page_meta(cdp, max_chars=2500)
        gate = _detect_gate_from_meta(meta, site=site)
        if gate["blocked"]:
            return _gate_stop_result(meta, gate, t0=t0, extra={"matched": False, "selector": selector, "text": text})
        if check_expr is not None:
            res = cdp.call("Runtime.evaluate", {"expression": check_expr, "returnByValue": True})
            val = res.get("result", {}).get("value")
            matched = isinstance(val, dict) and bool(val.get("matched"))
        else:
            assert locator is not None
            resolved = _resolve_locator_object_id(
                cdp,
                locator,
                tab_id=tab_id,
                state_path=state_path,
                ref_store=ref_store,
                current_url=meta.get("url", ""),
            )
            sel_ok = bool(resolved.get("found"))
            txt_ok = True if not text else (text in (meta.get("text") or ""))
            matched = sel_ok and txt_ok
        if matched:
            return {
                "ok": True,
                "matched": True,
                "selector": selector,
                "text": text,
                "url": meta.get("url", ""),
                "title": meta.get("title", ""),
                "gate": gate,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
            }
        if time.monotonic() >= deadline:
            parts = []
            if selector:
                parts.append(f"selector={selector!r}")
            if text:
                parts.append(f"text={text!r}")
            raise BrowserCtlError(f"Timed out after {timeout}s waiting for {', '.join(parts)}")
        time.sleep(min(0.1, max(0.01, deadline - time.monotonic())))


def cmd_open(args: argparse.Namespace) -> dict[str, Any]:
    _validate_port(args.port)
    wait_val = _validate_wait(getattr(args, "wait", 3.0), "--wait")
    args.wait = wait_val
    wait_selector = getattr(args, "wait_selector", None)
    screenshot_arg = getattr(args, "screenshot", None)
    docs_annotate = bool(getattr(args, "docs_annotate", False))
    init_script = getattr(args, "init_script", None)
    state_path = Path(args.state_file)
    t0 = time.perf_counter()
    host = validate_loopback_host(args.host)
    url = args.url.strip()
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https", "about", "data", "file"):
        raise BrowserCtlError(f"Unsupported URL scheme in {url!r}")

    reaped_tabs: list[str] = []
    resolved_tab = getattr(args, "tab", None)
    if getattr(args, "new_tab", False):
        target, reaped_tabs = _open_new_tab_capped(host, args.port)
    else:
        target = select_target(host, args.port, resolved_tab)

    tab_id = target.get("id")
    _invalidate_tab_refs(state_path, tab_id)
    shot_info: dict[str, Any] | None = None
    with CDPSession(target["webSocketDebuggerUrl"], timeout=max(8.0, args.wait + 3.0)) as cdp:
        cdp.call("Page.enable")
        _inject_init_scripts(cdp, docs_annotate=docs_annotate, init_script=init_script)
        nav = cdp.call("Page.navigate", {"url": url})
        if nav.get("errorText"):
            raise BrowserCtlError(f"Navigation failed: {nav['errorText']}")
        if args.wait > 0:
            cdp.wait_for_event("Page.loadEventFired", timeout=args.wait)
        if wait_selector:
            wres = _cdp_wait(
                cdp,
                selector=wait_selector,
                timeout=max(5.0, args.wait),
                tab_id=tab_id,
                state_path=state_path,
            )
            if not wres.get("ok", True):
                meta = _eval_page_meta(cdp)
                gate = wres["gate"]
                if screenshot_arg:
                    shot_res = _cdp_screenshot(cdp, out=screenshot_arg, meta=meta, gate=gate)
                    shot_info = {"path": shot_res["path"], "markdown": shot_res["markdown"], "bytes": shot_res["bytes"]}
                extra = {"screenshot": shot_info} if shot_info else None
                return _gate_stop_result(meta, gate, tab_id=tab_id, t0=t0, extra=extra)
        meta = _eval_page_meta(cdp)
        gate = _detect_gate_from_meta(meta, fallback_url=url)
        if screenshot_arg:
            shot_res = _cdp_screenshot(cdp, out=screenshot_arg, meta=meta, gate=gate)
            shot_info = {"path": shot_res["path"], "markdown": shot_res["markdown"], "bytes": shot_res["bytes"]}

    result: dict[str, Any] = {
        "ok": not gate["blocked"],
        "tab_id": tab_id,
        "url": meta.get("url", url),
        "title": meta.get("title", ""),
        "gate": gate,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
    }
    if gate["blocked"]:
        result["error"] = f"Stopped at {gate['kind']} gate: {gate['reason']}"
    if shot_info:
        result["screenshot"] = shot_info
    if reaped_tabs:
        result["reaped_tabs"] = reaped_tabs
    return result


def _extract_ax_disabled(node: dict[str, Any]) -> bool:
    if node.get("disabled") is True:
        return True
    props = node.get("properties")
    if isinstance(props, list):
        for prop in props:
            if isinstance(prop, dict) and prop.get("name") == "disabled":
                val = (prop.get("value") or {}).get("value")
                if val is True:
                    return True
    return False


def _compact_ax_tree(raw_nodes: list[dict[str, Any]], max_nodes: int = 200) -> list[dict[str, Any]]:
    ignored_roles = {"none", "generic", "InlineTextBox", "StaticText"}
    out: list[dict[str, Any]] = []
    ref_idx = 0
    for node in raw_nodes:
        if node.get("ignored"):
            continue
        role = (node.get("role") or {}).get("value", "")
        name = (node.get("name") or {}).get("value", "")
        value = (node.get("value") or {}).get("value", "")
        if role in ignored_roles and not name:
            continue
        if not role and not name:
            continue
        entry: dict[str, Any] = {"role": role}
        if name:
            entry["name"] = str(name)[:200]
        if value != "":
            entry["value"] = str(value)[:200]
        if _extract_ax_disabled(node):
            entry["disabled"] = True
        backend_id = node.get("backendDOMNodeId")
        if isinstance(backend_id, int) and backend_id > 0:
            entry["backendDOMNodeId"] = backend_id
        frame_id = node.get("frameId")
        if frame_id:
            entry["frameId"] = str(frame_id)
        role_l = str(role).lower()
        if (
            isinstance(backend_id, int)
            and backend_id > 0
            and role_l != "rootwebarea"
            and (role_l in INTERACTIVE_AX_ROLES or bool(name))
        ):
            ref_idx += 1
            entry["ref"] = f"e{ref_idx}"
        out.append(entry)
        if len(out) >= max_nodes:
            break
    return out


def _extract_storage_state_origins(storage_state: Any) -> list[dict[str, Any]]:
    if not isinstance(storage_state, dict):
        return []
    raw_origins = storage_state.get("origins")
    if not isinstance(raw_origins, list):
        return []
    out: list[dict[str, Any]] = []
    for entry in raw_origins:
        if not isinstance(entry, dict):
            continue
        origin = str(entry.get("origin", "")).strip()
        raw_ls = entry.get("localStorage")
        if not origin or not isinstance(raw_ls, list):
            continue
        items: list[dict[str, str]] = []
        for kv in raw_ls:
            if not isinstance(kv, dict):
                continue
            k = kv.get("name")
            v = kv.get("value")
            if k is not None and v is not None:
                items.append({"name": str(k), "value": str(v)})
        if items:
            out.append({"origin": origin, "localStorage": items})
    return out


def _build_local_storage_init_script(origins: list[dict[str, Any]]) -> tuple[str | None, int, int]:
    if not origins:
        return None, 0, 0
    total_keys = sum(len(o.get("localStorage", [])) for o in origins)
    if total_keys == 0:
        return None, 0, 0
    payload_json = json.dumps(origins, ensure_ascii=True)
    script = (
        "(() => { "
        f"const entries = {payload_json}; "
        "const cur = location.origin; "
        "for (const item of entries) { "
        "if (item && item.origin === cur && Array.isArray(item.localStorage)) { "
        "for (const kv of item.localStorage) { "
        "try { window.localStorage.setItem(kv.name, kv.value); } catch (_) {} "
        "} } } "
        "})();"
    )
    return script, len(origins), total_keys


def _inject_init_scripts(
    page_cdp: CDPSession,
    *,
    origins: list[dict[str, Any]] | None = None,
    docs_annotate: bool = False,
    init_script: str | None = None,
) -> dict[str, int]:
    ls_script, origins_count, keys_count = _build_local_storage_init_script(origins or [])
    scripts: list[str] = []
    if ls_script:
        scripts.append(ls_script)
    if docs_annotate:
        scripts.append(DOCS_ANNOTATE_INIT_SCRIPT)
    if init_script and str(init_script).strip():
        scripts.append(str(init_script))
    if scripts:
        page_cdp.call("Page.enable")
        for src in scripts:
            page_cdp.call("Page.addScriptToEvaluateOnNewDocument", {"source": src})
    return {
        "origins_injected": origins_count,
        "keys_injected": keys_count,
        "scripts_injected": len(scripts),
    }


def _normalize_cdp_cookies(cookies: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normalize Playwright/storage_state cookies into CDP Network.CookieParam dicts in RAM."""
    out: list[dict[str, Any]] = []
    for raw in cookies:
        if not isinstance(raw, dict):
            continue
        name = raw.get("name")
        value = raw.get("value")
        if not name or value is None:
            continue
        item: dict[str, Any] = {"name": str(name), "value": str(value)}
        if raw.get("domain"):
            item["domain"] = str(raw["domain"])
        if raw.get("path"):
            item["path"] = str(raw["path"])
        if raw.get("url"):
            item["url"] = str(raw["url"])
        if "secure" in raw:
            item["secure"] = bool(raw["secure"])
        if "httpOnly" in raw:
            item["httpOnly"] = bool(raw["httpOnly"])
        same_site = raw.get("sameSite")
        if same_site in ("Strict", "Lax", "None"):
            item["sameSite"] = same_site
        expires = raw.get("expires")
        if isinstance(expires, (int, float)) and expires > 0:
            item["expires"] = expires
        out.append(item)
    return out


def cmd_snapshot(args: argparse.Namespace) -> dict[str, Any]:
    screenshot_arg = getattr(args, "screenshot", None)
    t0 = time.perf_counter()
    host = validate_loopback_host(args.host)
    _validate_port(args.port)
    max_nodes = _validate_positive_int(getattr(args, "max_nodes", 150), "--max-nodes", upper=50000)
    max_chars = _validate_positive_int(getattr(args, "max_chars", 4000), "--max-chars", upper=1000000)
    state_path = Path(args.state_file)
    target = select_target(host, args.port, getattr(args, "tab", None))
    tab_id = target.get("id")
    ax_nodes: list[dict[str, Any]] = []
    shot_info: dict[str, Any] | None = None
    snapshot_epoch: int | None = None
    refs_count = 0
    with CDPSession(target["webSocketDebuggerUrl"], timeout=8.0) as cdp:
        meta = _eval_page_meta(cdp, max_chars=max_chars)
        gate = _detect_gate_from_meta(meta)
        if screenshot_arg:
            shot_res = _cdp_screenshot(cdp, out=screenshot_arg, meta=meta, gate=gate)
            shot_info = {"path": shot_res["path"], "markdown": shot_res["markdown"], "bytes": shot_res["bytes"]}
        if not gate["blocked"]:
            try:
                ax_res = cdp.call("Accessibility.getFullAXTree", {"depth": 6}, timeout=5.0)
                ax_nodes = _compact_ax_tree(ax_res.get("nodes", []), max_nodes=max_nodes)
            except BrowserCtlError:
                ax_nodes = []
            snapshot_epoch, ref_map = _save_tab_refs(state_path, tab_id, meta.get("url", ""), ax_nodes)
            refs_count = len(ref_map)
    result: dict[str, Any] = {
        "ok": not gate["blocked"],
        "tab_id": tab_id,
        "url": meta.get("url", ""),
        "title": meta.get("title", ""),
        "text": meta.get("text", ""),
        "ax_tree": ax_nodes,
        "refs_count": refs_count,
        "gate": gate,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
    }
    if snapshot_epoch is not None:
        result["snapshot_epoch"] = snapshot_epoch
    if gate["blocked"]:
        result["error"] = f"Stopped at {gate['kind']} gate: {gate['reason']}"
    if shot_info:
        result["screenshot"] = shot_info
    return result


_SPECIAL_KEYS: dict[str, tuple[str, str, int, str]] = {
    "enter": ("Enter", "Enter", 13, "\r"),
    "return": ("Enter", "Enter", 13, "\r"),
    "tab": ("Tab", "Tab", 9, ""),
    "escape": ("Escape", "Escape", 27, ""),
    "esc": ("Escape", "Escape", 27, ""),
    "backspace": ("Backspace", "Backspace", 8, ""),
    "delete": ("Delete", "Delete", 46, ""),
    "space": (" ", "Space", 32, " "),
    "arrowup": ("ArrowUp", "ArrowUp", 38, ""),
    "up": ("ArrowUp", "ArrowUp", 38, ""),
    "arrowdown": ("ArrowDown", "ArrowDown", 40, ""),
    "down": ("ArrowDown", "ArrowDown", 40, ""),
    "arrowleft": ("ArrowLeft", "ArrowLeft", 37, ""),
    "left": ("ArrowLeft", "ArrowLeft", 37, ""),
    "arrowright": ("ArrowRight", "ArrowRight", 39, ""),
    "right": ("ArrowRight", "ArrowRight", 39, ""),
    "home": ("Home", "Home", 36, ""),
    "end": ("End", "End", 35, ""),
    "pageup": ("PageUp", "PageUp", 33, ""),
    "pagedown": ("PageDown", "PageDown", 34, ""),
}


def _check_captcha_selector(selector: str) -> None:
    if CAPTCHA_SELECTOR_PATTERN.search(selector or ""):
        raise BrowserCtlError(
            f"Refusing to interact with CAPTCHA/anti-bot selector {selector!r}. "
            "Complete challenges interactively via `browser_ctl.py login-gui`."
        )


def _scroll_object_into_view(cdp: CDPSession, object_id: str, backend_node_id: int | None = None) -> None:
    params: dict[str, Any] = {"backendNodeId": backend_node_id} if backend_node_id else {"objectId": object_id}
    try:
        cdp.call("DOM.scrollIntoViewIfNeeded", params, timeout=5.0)
    except BrowserCtlError:
        try:
            cdp.call(
                "Runtime.callFunctionOn",
                {
                    "objectId": object_id,
                    "functionDeclaration": "function() { this.scrollIntoView({block: 'center', inline: 'center'}); }",
                    "returnByValue": True,
                },
                timeout=5.0,
            )
        except BrowserCtlError:
            pass


def _cdp_click(
    cdp: CDPSession,
    selector: str,
    *,
    cdp_mouse: bool = True,
    timeout: float = 10.0,
    tab_id: str | None = None,
    state_path: Path | None = None,
    ref_store: dict[str, Any] | None = None,
    site: str | None = None,
) -> dict[str, Any]:
    _check_captcha_selector(selector)
    ready = _wait_for_actionable(
        cdp,
        selector,
        timeout=timeout,
        tab_id=tab_id,
        state_path=state_path,
        ref_store=ref_store,
        site=site,
    )
    if ready["blocked"]:
        return _gate_stop_result(ready["meta"], ready["gate"], extra={"selector": selector})
    obj_id = ready["object_id"]
    bid = ready.get("backend_node_id")
    _scroll_object_into_view(cdp, obj_id, backend_node_id=bid)
    rect_res = cdp.call(
        "Runtime.callFunctionOn",
        {
            "objectId": obj_id,
            "functionDeclaration": (
                "function() { const r = this.getBoundingClientRect(); "
                "return {tag: this.tagName || '', x: r.left + r.width / 2, y: r.top + r.height / 2}; }"
            ),
            "returnByValue": True,
        },
        timeout=5.0,
    )
    val = (rect_res.get("result") or {}).get("value") or {}
    tag = val.get("tag") or (ready.get("info") or {}).get("tag")
    rect_fallback = (ready.get("info") or {}).get("rect") or {}
    x = float(val.get("x", rect_fallback.get("x", 0)))
    y = float(val.get("y", rect_fallback.get("y", 0)))
    cdp.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
    cdp.call("Input.dispatchMouseEvent", {"type": "mousePressed", "x": x, "y": y, "button": "left", "clickCount": 1})
    cdp.call("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": x, "y": y, "button": "left", "clickCount": 1})
    return {
        "ok": True,
        "selector": selector,
        "strategy": ready.get("strategy"),
        "tag": tag,
        "x": x,
        "y": y,
        "cdp_mouse": True,
        "gate": ready["gate"],
    }


def _cdp_fill(
    cdp: CDPSession,
    selector: str,
    text: str,
    *,
    timeout: float = 10.0,
    tab_id: str | None = None,
    state_path: Path | None = None,
    ref_store: dict[str, Any] | None = None,
    site: str | None = None,
) -> dict[str, Any]:
    _check_captcha_selector(selector)
    ready = _wait_for_actionable(
        cdp,
        selector,
        timeout=timeout,
        tab_id=tab_id,
        state_path=state_path,
        ref_store=ref_store,
        site=site,
    )
    if ready["blocked"]:
        return _gate_stop_result(ready["meta"], ready["gate"], extra={"selector": selector})
    obj_id = ready["object_id"]
    bid = ready.get("backend_node_id")
    info = ready.get("info") or {}
    is_ce = bool(info.get("isContentEditable"))
    _scroll_object_into_view(cdp, obj_id, backend_node_id=bid)
    if is_ce:
        cdp.call(
            "Runtime.callFunctionOn",
            {
                "objectId": obj_id,
                "functionDeclaration": (
                    "function() { this.focus(); "
                    "try { const range = document.createRange(); range.selectNodeContents(this); "
                    "const sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(range); "
                    "document.execCommand('delete', false, null); } catch (_) { this.textContent = ''; } "
                    "return {tag: this.tagName || ''}; }"
                ),
                "returnByValue": True,
            },
            timeout=5.0,
        )
        cdp.call("Input.insertText", {"text": text})
        len_res = cdp.call(
            "Runtime.callFunctionOn",
            {
                "objectId": obj_id,
                "functionDeclaration": "function() { return {tag: this.tagName || '', length: (this.innerText || this.textContent || '').length}; }",
                "returnByValue": True,
            },
            timeout=5.0,
        )
        lval = (len_res.get("result") or {}).get("value") or {}
        return {
            "ok": True,
            "selector": selector,
            "strategy": ready.get("strategy"),
            "tag": lval.get("tag") or info.get("tag"),
            "length": lval.get("length", len(text)),
            "contenteditable": True,
            "gate": ready["gate"],
        }

    val_json = json.dumps(text)
    fn_decl = (
        "function() { "
        "this.focus(); "
        "const proto = this.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype; "
        "const desc = Object.getOwnPropertyDescriptor(proto, 'value'); "
        f"if (desc && desc.set) desc.set.call(this, {val_json}); else this.value = {val_json}; "
        "this.dispatchEvent(new Event('input', {bubbles: true})); "
        "this.dispatchEvent(new Event('change', {bubbles: true})); "
        "return {tag: this.tagName || '', length: String(this.value || '').length}; }"
    )
    res = cdp.call(
        "Runtime.callFunctionOn",
        {"objectId": obj_id, "functionDeclaration": fn_decl, "returnByValue": True},
        timeout=5.0,
    )
    val = (res.get("result") or {}).get("value") or {}
    return {
        "ok": True,
        "selector": selector,
        "strategy": ready.get("strategy"),
        "tag": val.get("tag") or info.get("tag"),
        "length": val.get("length", len(text)),
        "contenteditable": False,
        "gate": ready["gate"],
    }


def _dispatch_key_events(cdp: CDPSession, key_spec: str) -> None:
    raw = (key_spec or "").strip()
    if not raw:
        raise BrowserCtlError("key must be a non-empty string.")
    parts = [p.strip() for p in raw.split("+") if p.strip()]
    modifiers = 0
    mod_map = {"alt": 1, "control": 2, "ctrl": 2, "meta": 4, "cmd": 4, "win": 4, "shift": 8}
    while len(parts) > 1 and parts[0].lower() in mod_map:
        modifiers |= mod_map[parts.pop(0).lower()]
    key_token = parts[0] if parts else raw
    low = key_token.lower()
    if low in _SPECIAL_KEYS:
        key_name, code, vk, text = _SPECIAL_KEYS[low]
    elif len(key_token) == 1:
        key_name = key_token
        code = f"Key{key_token.upper()}" if key_token.isalpha() else (f"Digit{key_token}" if key_token.isdigit() else "")
        vk = ord(key_token.upper())
        text = key_token if not (modifiers & (2 | 4)) else ""
    else:
        key_name = key_token
        code = key_token
        vk = 0
        text = ""
    down_params: dict[str, Any] = {
        "type": "keyDown",
        "key": key_name,
        "code": code,
        "windowsVirtualKeyCode": vk,
        "nativeVirtualKeyCode": vk,
        "modifiers": modifiers,
    }
    if text:
        down_params["text"] = text
        down_params["unmodifiedText"] = text
    up_params: dict[str, Any] = {
        "type": "keyUp",
        "key": key_name,
        "code": code,
        "windowsVirtualKeyCode": vk,
        "nativeVirtualKeyCode": vk,
        "modifiers": modifiers,
    }
    cdp.call("Input.dispatchKeyEvent", down_params)
    cdp.call("Input.dispatchKeyEvent", up_params)


def _cdp_type(
    cdp: CDPSession,
    selector: str,
    text: str,
    *,
    submit: bool = False,
    timeout: float = 10.0,
    tab_id: str | None = None,
    state_path: Path | None = None,
    ref_store: dict[str, Any] | None = None,
    site: str | None = None,
) -> dict[str, Any]:
    _check_captcha_selector(selector)
    ready = _wait_for_actionable(
        cdp,
        selector,
        timeout=timeout,
        tab_id=tab_id,
        state_path=state_path,
        ref_store=ref_store,
        site=site,
    )
    if ready["blocked"]:
        return _gate_stop_result(ready["meta"], ready["gate"], extra={"selector": selector})
    obj_id = ready["object_id"]
    bid = ready.get("backend_node_id")
    info = ready.get("info") or {}
    is_ce = bool(info.get("isContentEditable"))
    _scroll_object_into_view(cdp, obj_id, backend_node_id=bid)
    cdp.call(
        "Runtime.callFunctionOn",
        {
            "objectId": obj_id,
            "functionDeclaration": (
                "function() { this.focus(); "
                "if (this.isContentEditable || this.getAttribute('contenteditable') === 'true' || this.getAttribute('contenteditable') === '') { "
                "  try { const r = document.createRange(); r.selectNodeContents(this); r.collapse(false); "
                "    const s = window.getSelection(); s.removeAllRanges(); s.addRange(r); } catch (_) {} "
                "} "
                "return {tag: this.tagName || ''}; }"
            ),
            "returnByValue": True,
        },
        timeout=5.0,
    )
    cdp.call("Input.insertText", {"text": text})
    if submit:
        _dispatch_key_events(cdp, "Enter")
    return {
        "ok": True,
        "selector": selector,
        "strategy": ready.get("strategy"),
        "tag": info.get("tag"),
        "length": len(text),
        "contenteditable": is_ce,
        "submitted": bool(submit),
        "gate": ready["gate"],
    }


def _cdp_press(
    cdp: CDPSession,
    key: str,
    *,
    site: str | None = None,
) -> dict[str, Any]:
    meta = _eval_page_meta(cdp, max_chars=2500)
    gate = _detect_gate_from_meta(meta, site=site)
    if gate["blocked"]:
        return _gate_stop_result(meta, gate, extra={"key": key})
    _dispatch_key_events(cdp, key)
    return {"ok": True, "key": key, "gate": gate}


def _cdp_extract(
    cdp: CDPSession,
    *,
    selector: str = "body",
    mode: str = "text",
    attr: str | None = None,
    limit: int = 100,
    max_chars: int = 20000,
    tab_id: str | None = None,
    state_path: Path | None = None,
    ref_store: dict[str, Any] | None = None,
    site: str | None = None,
) -> dict[str, Any]:
    if mode not in ("text", "html", "links", "table", "attr"):
        raise BrowserCtlError(f"Unsupported extract mode {mode!r}; expected text|html|links|table|attr")
    if mode == "attr" and not attr:
        raise BrowserCtlError("extract --mode attr requires --attr <name>.")
    limit = _validate_positive_int(limit, "--limit", upper=10000)
    max_chars = _validate_positive_int(max_chars, "--max-chars", upper=1000000)
    meta = _eval_page_meta(cdp, max_chars=2500)
    gate = _detect_gate_from_meta(meta, site=site)
    if gate["blocked"]:
        return _gate_stop_result(meta, gate, extra={"selector": selector, "mode": mode})
    locator = _parse_locator(selector)
    mode_json = json.dumps(mode)
    attr_json = json.dumps(attr or "")
    extract_body = (
        f"const mode = {mode_json}; const attr = {attr_json}; "
        f"const limit = {limit}; const maxChars = {max_chars}; "
        "if (!els.length) return {found: false, mode, count: 0, data: null}; "
        "if (mode === 'text') { "
        "  const items = els.slice(0, limit).map(e => (e.innerText || e.textContent || '').trim()); "
        "  const joined = items.join('\\n').slice(0, maxChars); "
        "  return {found: true, mode, count: items.length, data: joined}; "
        "} "
        "if (mode === 'html') { "
        "  const items = els.slice(0, limit).map(e => e.outerHTML || ''); "
        "  return {found: true, mode, count: items.length, data: items.join('\\n').slice(0, maxChars)}; "
        "} "
        "if (mode === 'links') { "
        "  const anchors = []; "
        "  for (const el of els) { "
        "    if (el.tagName === 'A' && el.href) anchors.push(el); "
        "    else anchors.push(...Array.from(el.querySelectorAll('a[href]'))); "
        "    if (anchors.length >= limit) break; "
        "  } "
        "  const out = anchors.slice(0, limit).map(a => ({text: (a.innerText || a.textContent || '').trim().slice(0, 200), href: a.href})); "
        "  return {found: true, mode, count: out.length, data: out}; "
        "} "
        "if (mode === 'table') { "
        "  const tbl = els[0].tagName === 'TABLE' ? els[0] : els[0].querySelector('table'); "
        "  if (!tbl) return {found: false, mode, count: 0, data: null}; "
        "  const allRows = Array.from(tbl.querySelectorAll('tr')).slice(0, limit); "
        "  const headers = Array.from(tbl.querySelectorAll('thead th, tr:first-child th')).map(c => (c.innerText || '').trim()); "
        "  const rows = allRows.map(r => Array.from(r.querySelectorAll('th, td')).map(c => (c.innerText || '').trim())); "
        "  return {found: true, mode, count: rows.length, data: {headers, rows}}; "
        "} "
        "const attrs = els.slice(0, limit).map(e => e.getAttribute(attr)); "
        "return {found: true, mode, count: attrs.length, data: attrs}; "
    )
    if locator["strategy"] in ("ref", "role"):
        resolved = _resolve_locator_object_id(
            cdp,
            locator,
            tab_id=tab_id,
            state_path=state_path,
            ref_store=ref_store,
            current_url=meta.get("url", ""),
        )
        if not resolved.get("found") or not resolved.get("object_id"):
            raise BrowserCtlError(f"Selector not found for extract ({mode}): {selector}")
        res = cdp.call(
            "Runtime.callFunctionOn",
            {
                "objectId": resolved["object_id"],
                "functionDeclaration": f"function() {{ const els = [this]; {extract_body} }}",
                "returnByValue": True,
            },
            timeout=5.0,
        )
    elif locator["strategy"] == "label":
        arg_json = json.dumps(locator["label"])
        expr = f"(() => {{ {_JS_SHADOW_HELPERS} const _e = _findByLabel({arg_json}); const els = _e ? [_e] : []; {extract_body} }})()"
        res = cdp.call("Runtime.evaluate", {"expression": expr, "returnByValue": True})
    elif locator["strategy"] == "text":
        arg_json = json.dumps(locator["text"])
        expr = f"(() => {{ {_JS_SHADOW_HELPERS} const _e = _findByText({arg_json}); const els = _e ? [_e] : []; {extract_body} }})()"
        res = cdp.call("Runtime.evaluate", {"expression": expr, "returnByValue": True})
    else:
        sel_json = json.dumps(locator["css"])
        expr = f"(() => {{ {_JS_SHADOW_HELPERS} const sel = {sel_json}; const els = _queryAllCssDeep(sel); {extract_body} }})()"
        res = cdp.call("Runtime.evaluate", {"expression": expr, "returnByValue": True})
    val = res.get("result", {}).get("value") or {}
    if not val.get("found"):
        raise BrowserCtlError(f"Selector not found for extract ({mode}): {selector}")
    return {
        "ok": True,
        "url": meta.get("url", ""),
        "title": meta.get("title", ""),
        "selector": selector,
        "strategy": locator["strategy"],
        "mode": mode,
        "count": val.get("count", 0),
        "data": val.get("data"),
        "gate": gate,
    }


def cmd_click(args: argparse.Namespace) -> dict[str, Any]:
    t0 = time.perf_counter()
    _check_captcha_selector(args.selector)
    host = validate_loopback_host(args.host)
    state_path = Path(args.state_file)
    timeout = _validate_timeout(getattr(args, "timeout", 10.0), "--timeout")
    target = select_target(host, args.port, getattr(args, "tab", None))
    tab_id = target.get("id")
    with CDPSession(target["webSocketDebuggerUrl"], timeout=max(8.0, timeout + 3.0)) as cdp:
        out = _cdp_click(
            cdp,
            args.selector,
            cdp_mouse=True,
            timeout=timeout,
            tab_id=tab_id,
            state_path=state_path,
        )
    out["tab_id"] = tab_id
    out["elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 2)
    return out


def cmd_fill(args: argparse.Namespace) -> dict[str, Any]:
    t0 = time.perf_counter()
    _check_captcha_selector(args.selector)
    host = validate_loopback_host(args.host)
    state_path = Path(args.state_file)
    timeout = _validate_timeout(getattr(args, "timeout", 10.0), "--timeout")
    target = select_target(host, args.port, getattr(args, "tab", None))
    tab_id = target.get("id")
    with CDPSession(target["webSocketDebuggerUrl"], timeout=max(8.0, timeout + 3.0)) as cdp:
        out = _cdp_fill(
            cdp,
            args.selector,
            args.text,
            timeout=timeout,
            tab_id=tab_id,
            state_path=state_path,
        )
    out["tab_id"] = tab_id
    out["elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 2)
    return out


def cmd_type(args: argparse.Namespace) -> dict[str, Any]:
    t0 = time.perf_counter()
    _check_captcha_selector(args.selector)
    host = validate_loopback_host(args.host)
    state_path = Path(args.state_file)
    timeout = _validate_timeout(getattr(args, "timeout", 10.0), "--timeout")
    target = select_target(host, args.port, getattr(args, "tab", None))
    tab_id = target.get("id")
    with CDPSession(target["webSocketDebuggerUrl"], timeout=max(8.0, timeout + 3.0)) as cdp:
        out = _cdp_type(
            cdp,
            args.selector,
            args.text,
            submit=bool(getattr(args, "submit", False)),
            timeout=timeout,
            tab_id=tab_id,
            state_path=state_path,
        )
    out["tab_id"] = tab_id
    out["elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 2)
    return out


def cmd_press(args: argparse.Namespace) -> dict[str, Any]:
    t0 = time.perf_counter()
    host = validate_loopback_host(args.host)
    target = select_target(host, args.port, getattr(args, "tab", None))
    with CDPSession(target["webSocketDebuggerUrl"], timeout=8.0) as cdp:
        out = _cdp_press(cdp, args.key)
    out["tab_id"] = target.get("id")
    out["elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 2)
    return out


def cmd_wait(args: argparse.Namespace) -> dict[str, Any]:
    t0 = time.perf_counter()
    host = validate_loopback_host(args.host)
    state_path = Path(args.state_file)
    target = select_target(host, args.port, getattr(args, "tab", None))
    tab_id = target.get("id")
    timeout = _validate_positive_timeout(getattr(args, "timeout", 10.0), "--timeout")
    with CDPSession(target["webSocketDebuggerUrl"], timeout=max(8.0, timeout + 3.0)) as cdp:
        out = _cdp_wait(
            cdp,
            selector=getattr(args, "selector", None),
            text=getattr(args, "text", None),
            timeout=timeout,
            tab_id=tab_id,
            state_path=state_path,
        )
    out["tab_id"] = tab_id
    out["elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 2)
    return out


def cmd_extract(args: argparse.Namespace) -> dict[str, Any]:
    t0 = time.perf_counter()
    host = validate_loopback_host(args.host)
    state_path = Path(args.state_file)
    target = select_target(host, args.port, getattr(args, "tab", None))
    tab_id = target.get("id")
    with CDPSession(target["webSocketDebuggerUrl"], timeout=10.0) as cdp:
        out = _cdp_extract(
            cdp,
            selector=getattr(args, "selector", "body") or "body",
            mode=getattr(args, "mode", "text") or "text",
            attr=getattr(args, "attr", None),
            limit=int(getattr(args, "limit", 100)),
            max_chars=int(getattr(args, "max_chars", 20000)),
            tab_id=tab_id,
            state_path=state_path,
        )
    out["tab_id"] = tab_id
    out["elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 2)
    return out


def cmd_close_tab(args: argparse.Namespace) -> dict[str, Any]:
    t0 = time.perf_counter()
    host = validate_loopback_host(args.host)
    state_path = Path(args.state_file)
    target = select_target(host, args.port, getattr(args, "tab", None))
    tab_id = str(target.get("id", ""))
    closed = cdp_close_tab_http(host, args.port, tab_id, timeout=2.0)
    _invalidate_tab_refs(state_path, tab_id)
    return {
        "ok": closed,
        "closed": closed,
        "tab_id": tab_id,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
    }


def cmd_eval(args: argparse.Namespace) -> dict[str, Any]:
    t0 = time.perf_counter()
    host = validate_loopback_host(args.host)
    target = select_target(host, args.port, getattr(args, "tab", None))
    with CDPSession(target["webSocketDebuggerUrl"], timeout=10.0) as cdp:
        res = cdp.call(
            "Runtime.evaluate",
            {"expression": args.js, "returnByValue": True, "awaitPromise": True},
        )
        if "exceptionDetails" in res:
            raise BrowserCtlError(f"JS exception: {res['exceptionDetails'].get('text', res['exceptionDetails'])}")
        result_obj = res.get("result", {})
        value = result_obj.get("value", result_obj.get("description"))
    return {
        "ok": True,
        "tab_id": target.get("id"),
        "value": value,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
    }


def cmd_screenshot(args: argparse.Namespace) -> dict[str, Any]:
    t0 = time.perf_counter()
    host = validate_loopback_host(args.host)
    target = select_target(host, args.port, getattr(args, "tab", None))
    out_arg = getattr(args, "out_flag", None) or getattr(args, "out", None)
    with CDPSession(target["webSocketDebuggerUrl"], timeout=15.0) as cdp:
        out = _cdp_screenshot(
            cdp,
            out=out_arg,
            full_page=bool(getattr(args, "full_page", False)),
            selector=getattr(args, "selector", None),
            viewport=getattr(args, "viewport", None),
        )
    out["tab_id"] = target.get("id")
    if not out["ok"] and out.get("gate", {}).get("blocked"):
        out["error"] = f"Stopped at {out['gate']['kind']} gate: {out['gate']['reason']}"
    out["elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 2)
    return out


def _load_run_steps(args: argparse.Namespace) -> list[dict[str, Any]]:
    steps_json = getattr(args, "steps_json", None)
    steps_file = getattr(args, "steps_file", None)
    raw: str | None = None
    if steps_json is not None:
        raw = sys.stdin.read() if steps_json == "-" else steps_json
    elif steps_file is not None:
        if steps_file == "-":
            raw = sys.stdin.read()
        else:
            p = Path(steps_file).expanduser().resolve()
            if not p.is_file():
                raise BrowserCtlError(f"Steps file not found: {p}")
            raw = p.read_text(encoding="utf-8")
    else:
        if not sys.stdin.isatty():
            raw = sys.stdin.read()
    if not raw or not raw.strip():
        raise BrowserCtlError("run requires --steps-json, --steps-file <path|->, or JSON steps on stdin.")
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise BrowserCtlError(f"Invalid steps JSON: {exc}") from exc
    if isinstance(parsed, dict) and isinstance(parsed.get("steps"), list):
        parsed = parsed["steps"]
    if not isinstance(parsed, list) or not parsed:
        raise BrowserCtlError("run steps must be a non-empty JSON array of step objects.")
    for idx, step in enumerate(parsed):
        if not isinstance(step, dict):
            raise BrowserCtlError(f"Step {idx} must be a JSON object.")
    return parsed


def _exec_run_step(
    cdp: CDPSession,
    step: dict[str, Any],
    *,
    default_wait: float,
    site: str | None = None,
    tab_id: str | None = None,
    state_path: Path | None = None,
    ref_store: dict[str, Any] | None = None,
    persist_refs: bool = False,
) -> dict[str, Any]:
    op = str(step.get("op") or step.get("action") or step.get("cmd") or "").strip().lower()
    if not op:
        raise BrowserCtlError("Each step must specify an 'op' (e.g. open, wait, click, fill, type, press, extract, snapshot, screenshot, eval).")
    if op == "open":
        url = str(step.get("url", "")).strip()
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in ("http", "https", "about", "data", "file"):
            raise BrowserCtlError(f"Unsupported URL scheme in {url!r}")
        wait_val = _validate_wait(step.get("wait", default_wait), "wait")
        if isinstance(ref_store, dict):
            ref_store["refs"] = {}
            ref_store["url"] = url
        if persist_refs:
            _invalidate_tab_refs(state_path, tab_id)
        cdp.call("Page.enable")
        _inject_init_scripts(
            cdp,
            docs_annotate=bool(step.get("docs_annotate", False)),
            init_script=step.get("init_script"),
        )
        cdp.events.clear()
        nav = cdp.call("Page.navigate", {"url": url})
        if nav.get("errorText"):
            raise BrowserCtlError(f"Navigation failed: {nav['errorText']}")
        if wait_val > 0:
            cdp.wait_for_event("Page.loadEventFired", timeout=wait_val)
        wait_sel = step.get("wait_selector")
        if wait_sel:
            wres = _cdp_wait(
                cdp,
                selector=str(wait_sel),
                timeout=max(5.0, wait_val),
                tab_id=tab_id,
                state_path=state_path if persist_refs else None,
                ref_store=ref_store,
                site=site,
            )
            if not wres.get("ok", True):
                return wres
        meta = _eval_page_meta(cdp)
        gate = _detect_gate_from_meta(meta, fallback_url=url, site=site)
        out: dict[str, Any] = {
            "ok": not gate["blocked"],
            "op": "open",
            "url": meta.get("url", url),
            "title": meta.get("title", ""),
            "gate": gate,
        }
        if gate["blocked"]:
            out["error"] = f"Stopped at {gate['kind']} gate: {gate['reason']}"
        if step.get("screenshot"):
            s_arg = "auto" if step["screenshot"] is True else str(step["screenshot"])
            s_res = _cdp_screenshot(cdp, out=s_arg, meta=meta, gate=gate, site=site)
            out["screenshot"] = {"path": s_res["path"], "markdown": s_res["markdown"], "bytes": s_res["bytes"]}
        return out
    if op == "wait":
        res = _cdp_wait(
            cdp,
            selector=step.get("selector"),
            text=step.get("text"),
            timeout=_validate_timeout(step.get("timeout", 10.0), "timeout"),
            tab_id=tab_id,
            state_path=state_path if persist_refs else None,
            ref_store=ref_store,
            site=site,
        )
        res["op"] = "wait"
        return res
    if op == "click":
        res = _cdp_click(
            cdp,
            str(step.get("selector", "")),
            cdp_mouse=True,
            timeout=_validate_timeout(step.get("timeout", 10.0), "timeout"),
            tab_id=tab_id,
            state_path=state_path if persist_refs else None,
            ref_store=ref_store,
            site=site,
        )
        res["op"] = "click"
        return res
    if op == "fill":
        res = _cdp_fill(
            cdp,
            str(step.get("selector", "")),
            str(step.get("text", "")),
            timeout=_validate_timeout(step.get("timeout", 10.0), "timeout"),
            tab_id=tab_id,
            state_path=state_path if persist_refs else None,
            ref_store=ref_store,
            site=site,
        )
        res["op"] = "fill"
        return res
    if op == "type":
        res = _cdp_type(
            cdp,
            str(step.get("selector", "")),
            str(step.get("text", "")),
            submit=bool(step.get("submit", False)),
            timeout=_validate_timeout(step.get("timeout", 10.0), "timeout"),
            tab_id=tab_id,
            state_path=state_path if persist_refs else None,
            ref_store=ref_store,
            site=site,
        )
        res["op"] = "type"
        return res
    if op == "press":
        res = _cdp_press(cdp, str(step.get("key", "")), site=site)
        res["op"] = "press"
        return res
    if op == "extract":
        res = _cdp_extract(
            cdp,
            selector=str(step.get("selector", "body") or "body"),
            mode=str(step.get("mode", "text") or "text"),
            attr=step.get("attr"),
            limit=_validate_positive_int(step.get("limit", 100), "limit", upper=10000),
            max_chars=_validate_positive_int(step.get("max_chars", 20000), "max_chars", upper=1000000),
            tab_id=tab_id,
            state_path=state_path if persist_refs else None,
            ref_store=ref_store,
            site=site,
        )
        res["op"] = "extract"
        return res
    if op == "snapshot":
        max_nodes = _validate_positive_int(step.get("max_nodes", 150), "max_nodes", upper=50000)
        max_chars = _validate_positive_int(step.get("max_chars", 4000), "max_chars", upper=1000000)
        meta = _eval_page_meta(cdp, max_chars=max_chars)
        gate = _detect_gate_from_meta(meta, site=site)
        ax_nodes: list[dict[str, Any]] = []
        snapshot_epoch: int | None = None
        refs_count = 0
        if not gate["blocked"]:
            try:
                ax_res = cdp.call("Accessibility.getFullAXTree", {"depth": 6}, timeout=5.0)
                ax_nodes = _compact_ax_tree(ax_res.get("nodes", []), max_nodes=max_nodes)
            except BrowserCtlError:
                ax_nodes = []
            cur_url = meta.get("url", "")
            if persist_refs:
                snapshot_epoch, ref_map = _save_tab_refs(state_path, tab_id, cur_url, ax_nodes)
            else:
                prev_epoch = int(ref_store.get("snapshot_epoch", 0)) if isinstance(ref_store, dict) else 0
                snapshot_epoch = prev_epoch + 1
                ref_map = _build_ref_map(ax_nodes, url=cur_url, snapshot_epoch=snapshot_epoch)
            if isinstance(ref_store, dict):
                ref_store["url"] = cur_url
                ref_store["snapshot_epoch"] = snapshot_epoch
                ref_store["refs"] = ref_map
            refs_count = len(ref_map)
        out = {
            "ok": not gate["blocked"],
            "op": "snapshot",
            "url": meta.get("url", ""),
            "title": meta.get("title", ""),
            "text": meta.get("text", ""),
            "ax_tree": ax_nodes,
            "refs_count": refs_count,
            "gate": gate,
        }
        if snapshot_epoch is not None:
            out["snapshot_epoch"] = snapshot_epoch
        if gate["blocked"]:
            out["error"] = f"Stopped at {gate['kind']} gate: {gate['reason']}"
        return out
    if op == "screenshot":
        res = _cdp_screenshot(
            cdp,
            out=step.get("out"),
            full_page=bool(step.get("full_page", False)),
            selector=step.get("selector"),
            viewport=step.get("viewport"),
            site=site,
        )
        res["op"] = "screenshot"
        if not res["ok"] and res.get("gate", {}).get("blocked"):
            res["error"] = f"Stopped at {res['gate']['kind']} gate: {res['gate']['reason']}"
        return res
    if op == "eval":
        js = str(step.get("js", ""))
        ev = cdp.call("Runtime.evaluate", {"expression": js, "returnByValue": True, "awaitPromise": True})
        if "exceptionDetails" in ev:
            raise BrowserCtlError(f"JS exception: {ev['exceptionDetails'].get('text', ev['exceptionDetails'])}")
        r_obj = ev.get("result", {})
        return {"ok": True, "op": "eval", "value": r_obj.get("value", r_obj.get("description"))}
    raise BrowserCtlError(f"Unsupported run step op: {op!r}")


def cmd_run(args: argparse.Namespace) -> dict[str, Any]:
    t0 = time.perf_counter()
    host = validate_loopback_host(args.host)
    port = _validate_port(args.port)
    default_wait = _validate_wait(getattr(args, "wait", 3.0), "--wait")
    docs_annotate = bool(getattr(args, "docs_annotate", False))
    init_script = getattr(args, "init_script", None)
    state_path = Path(args.state_file)
    steps = _load_run_steps(args)

    step_results: list[dict[str, Any]] = []
    stopped_gate: dict[str, Any] | None = None
    stopped_at: int | None = None
    tab_id: str | None = None
    reaped_tabs: list[str] = []
    run_ref_store: dict[str, Any] = {"url": "", "snapshot_epoch": 0, "refs": {}}

    def _run_loop(page_cdp: CDPSession, *, persist_refs: bool) -> None:
        nonlocal stopped_gate, stopped_at
        for idx, step in enumerate(steps):
            res = _exec_run_step(
                page_cdp,
                step,
                default_wait=default_wait,
                tab_id=tab_id,
                state_path=state_path,
                ref_store=run_ref_store,
                persist_refs=persist_refs,
            )
            res["step"] = idx
            step_results.append(res)
            if not res.get("ok", True):
                stopped_gate = res.get("gate")
                stopped_at = idx
                break

    resolved_tab = getattr(args, "tab", None)
    if getattr(args, "new_tab", False):
        target, reaped_tabs = _open_new_tab_capped(host, port)
    else:
        target = select_target(host, port, resolved_tab)
    tab_id = target.get("id")
    with CDPSession(target["webSocketDebuggerUrl"], timeout=max(10.0, default_wait + 5.0)) as page_cdp:
        _inject_init_scripts(page_cdp, docs_annotate=docs_annotate, init_script=init_script)
        _run_loop(page_cdp, persist_refs=True)

    ok = stopped_at is None
    result: dict[str, Any] = {
        "ok": ok,
        "tab_id": tab_id,
        "completed_steps": len(step_results) if ok else stopped_at,
        "total_steps": len(steps),
        "results": step_results,
        "gate": stopped_gate or {"blocked": False, "kind": None, "reason": None, "needs_user_action": False, "handoff": None},
        "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
    }
    if stopped_at is not None:
        result["stopped_at_step"] = stopped_at
        if stopped_gate and stopped_gate.get("blocked"):
            result["error"] = f"Stopped at step {stopped_at} ({stopped_gate.get('kind')} gate): {stopped_gate.get('reason')}"
    if reaped_tabs:
        result["reaped_tabs"] = reaped_tabs
    return result


def load_account_checks(config_path: Path) -> list[dict[str, Any]]:
    if config_path.is_file():
        data = json.loads(config_path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return data
        if isinstance(data, dict) and isinstance(data.get("accounts"), list):
            return data["accounts"]
    return list(DEFAULT_ACCOUNT_CHECKS)


def classify_account_state(spec: dict[str, Any], url: str, title: str, text: str) -> dict[str, Any]:
    gate = detect_gate(url, title, text)
    if gate["blocked"] and gate["kind"] in ("captcha", "2fa"):
        return {
            "name": spec["name"],
            "probe_url": spec["url"],
            "final_url": url,
            "title": title,
            "state": f"blocked_{gate['kind']}",
            "signed_in": False,
            "needs_user_action": True,
            "gate": gate,
        }
    url_l = (url or "").lower()
    combined_l = f"{title or ''}\n{(text or '')[:3000]}".lower()
    for pat in spec.get("signed_out_url_patterns", []):
        if pat.lower() in url_l:
            return {
                "name": spec["name"],
                "probe_url": spec["url"],
                "final_url": url,
                "title": title,
                "state": "signed_out",
                "signed_in": False,
                "needs_user_action": True,
                "gate": gate,
            }
    for pat in spec.get("signed_in_text_patterns", []):
        if pat.lower() in combined_l:
            return {
                "name": spec["name"],
                "probe_url": spec["url"],
                "final_url": url,
                "title": title,
                "state": "signed_in",
                "signed_in": True,
                "needs_user_action": False,
                "gate": gate,
            }
    for pat in spec.get("signed_out_text_patterns", []):
        if pat.lower() in combined_l:
            return {
                "name": spec["name"],
                "probe_url": spec["url"],
                "final_url": url,
                "title": title,
                "state": "signed_out",
                "signed_in": False,
                "needs_user_action": True,
                "gate": gate,
            }
    for pat in spec.get("signed_in_url_patterns", []):
        if pat.lower() in url_l:
            return {
                "name": spec["name"],
                "probe_url": spec["url"],
                "final_url": url,
                "title": title,
                "state": "signed_in",
                "signed_in": True,
                "needs_user_action": False,
                "gate": gate,
            }
    return {
        "name": spec["name"],
        "probe_url": spec["url"],
        "final_url": url,
        "title": title,
        "state": "unknown",
        "signed_in": False,
        "needs_user_action": False,
        "gate": gate,
    }


def cmd_accounts_check(args: argparse.Namespace) -> dict[str, Any]:
    t0 = time.perf_counter()
    host = validate_loopback_host(args.host)
    checks = load_account_checks(Path(args.config))
    if getattr(args, "domains", None):
        wanted = {d.strip().lower() for d in args.domains.split(",") if d.strip()}
        checks = [c for c in checks if str(c.get("name", "")).lower() in wanted]

    if not checks:
        return {
            "ok": True,
            "accounts": [],
            "summary": {"total": 0, "signed_in": 0, "signed_out": 0, "blocked": 0},
            "needs_user_action": False,
            "note": "No accounts configured. Copy browser/accounts.example.json to browser/accounts.json to enable checks.",
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
        }

    results: list[dict[str, Any]] = []
    temp, _ = _open_new_tab_capped(host, args.port)
    temp_id = temp.get("id")
    try:
        with CDPSession(temp["webSocketDebuggerUrl"], timeout=max(8.0, args.wait + 3.0)) as cdp:
            cdp.call("Page.enable")
            for spec in checks:
                try:
                    cdp.events.clear()
                    cdp.call("Page.navigate", {"url": spec["url"]})
                    cdp.wait_for_event("Page.loadEventFired", timeout=args.wait)
                    meta = _eval_page_meta(cdp, max_chars=3000)
                    results.append(classify_account_state(spec, meta.get("url", ""), meta.get("title", ""), meta.get("text", "")))
                except Exception as exc:
                    results.append({
                        "name": spec.get("name"),
                        "probe_url": spec.get("url"),
                        "state": "error",
                        "signed_in": False,
                        "needs_user_action": False,
                        "error": str(exc),
                    })
    finally:
        if temp_id:
            try:
                cdp_close_tab_http(host, args.port, str(temp_id), timeout=2.0)
            except BrowserCtlError:
                pass

    blocked = [r for r in results if str(r.get("state", "")).startswith("blocked_")]
    return {
        "ok": len(blocked) == 0,
        "accounts": results,
        "summary": {
            "total": len(results),
            "signed_in": sum(1 for r in results if r.get("state") == "signed_in"),
            "signed_out": sum(1 for r in results if r.get("state") == "signed_out"),
            "blocked": len(blocked),
        },
        "needs_user_action": any(r.get("needs_user_action") for r in results),
        "action_hint": (
            "Run `browser_ctl.py login-gui` over Tailscale RDP (:3389) to sign in or complete 2FA/CAPTCHA."
            if any(r.get("needs_user_action") for r in results)
            else None
        ),
        "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
    }


class _JSONAwareArgumentParser(argparse.ArgumentParser):
    """ArgumentParser that raises BrowserCtlError on parse failures when JSON mode is requested."""

    json_mode: bool = False

    def error(self, message: str) -> Any:
        if self.json_mode:
            raise BrowserCtlError(message)
        return super().error(message)


def build_parser(*, json_mode: bool = False) -> argparse.ArgumentParser:
    common = _JSONAwareArgumentParser(add_help=False)
    common.json_mode = json_mode
    common.add_argument("--json", dest="as_json", action="store_true", default=argparse.SUPPRESS, help="Emit JSON output")
    common.add_argument("--host", default=argparse.SUPPRESS, help=f"Loopback CDP host (default: {DEFAULT_HOST})")
    common.add_argument("--port", type=int, default=argparse.SUPPRESS, help=f"CDP port (default: {DEFAULT_PORT})")
    common.add_argument("--profile-dir", default=argparse.SUPPRESS, help=f"Persistent profile dir (default: {DEFAULT_PROFILE})")
    common.add_argument("--state-file", default=argparse.SUPPRESS, help=f"State file path (default: {DEFAULT_STATE})")

    parser = _JSONAwareArgumentParser(prog="browser_ctl.py", description="Persistent warm CDP browser controller", parents=[common])
    parser.json_mode = json_mode
    parser.add_argument("--version", action="version", version=f"always-on-t3-browser {BROWSER_CTL_VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)
    _orig_add_parser = sub.add_parser

    def _add_parser(*p_args: Any, **p_kwargs: Any) -> argparse.ArgumentParser:
        sp = _orig_add_parser(*p_args, **p_kwargs)
        if isinstance(sp, _JSONAwareArgumentParser):
            sp.json_mode = json_mode
        return sp

    sub.add_parser = _add_parser  # type: ignore[method-assign]

    p_start = sub.add_parser("start", parents=[common], help="Start warm background browser on loopback CDP")
    p_start.add_argument("--browser", default=None, help="Explicit browser executable path")
    p_start.add_argument("--headed", action="store_true", help="Launch visible browser instead of headless")
    p_start.add_argument("--timeout", type=float, default=15.0, help="Startup wait timeout in seconds")

    p_login = sub.add_parser("login-gui", parents=[common], help="Launch visible browser for interactive RDP sign-in")
    p_login.add_argument("--browser", default=None, help="Explicit browser executable path")
    p_login.add_argument("--open-defaults", action="store_true", help="Open default account portals")
    p_login.add_argument("--timeout", type=float, default=15.0, help="Startup wait timeout in seconds")
    p_login.add_argument("urls", nargs="*", help="Optional URLs to open in the GUI window")

    sub.add_parser("stop", parents=[common], help="Stop warm browser")
    sub.add_parser("status", parents=[common], help="Show warm browser status")
    sub.add_parser("tabs", parents=[common], help="List open page tabs")

    p_open = sub.add_parser("open", parents=[common], help="Navigate to a URL")
    p_open.add_argument("url", help="Target URL")
    p_open.add_argument("--tab", default=None, help="Target tab id or prefix")
    p_open.add_argument("--new-tab", action="store_true", help="Open in a new tab")
    p_open.add_argument("--wait", type=float, default=3.0, help="Seconds to wait for loadEventFired (0 = immediate)")
    p_open.add_argument("--wait-selector", default=None, help="Wait until locator/selector is present after navigation")
    p_open.add_argument("--screenshot", nargs="?", const="auto", default=None, help="Capture PNG screenshot (path or 'auto')")
    p_open.add_argument("--docs-annotate", action="store_true", help="Inject Google Docs canvas accessibility annotation hook before navigation")
    p_open.add_argument("--init-script", default=None, help="JavaScript source to inject via Page.addScriptToEvaluateOnNewDocument before navigation")

    p_snap = sub.add_parser("snapshot", parents=[common], help="Capture compact accessibility + text tree")
    p_snap.add_argument("--tab", default=None, help="Target tab id or prefix")
    p_snap.add_argument("--max-nodes", type=int, default=150, help="Max AX nodes")
    p_snap.add_argument("--max-chars", type=int, default=4000, help="Max body text chars")
    p_snap.add_argument("--screenshot", nargs="?", const="auto", default=None, help="Capture PNG screenshot (path or 'auto')")

    p_click = sub.add_parser("click", parents=[common], help="Click element matching locator (@eN, role=, label=, text=, css=)")
    p_click.add_argument("selector", help="Locator (@eN, role=, label=, text=, css=, or CSS selector)")
    p_click.add_argument("--tab", default=None, help="Target tab id or prefix")
    p_click.add_argument("--timeout", type=float, default=10.0, help="Actionability auto-wait timeout in seconds")
    p_click.add_argument("--cdp-mouse", action="store_true", help="Dispatch real CDP mouse events (default in v1.3)")

    p_fill = sub.add_parser("fill", parents=[common], help="Fill input/textarea/contenteditable matching locator")
    p_fill.add_argument("selector", help="Locator (@eN, role=, label=, text=, css=, or CSS selector)")
    p_fill.add_argument("text", help="Text to fill")
    p_fill.add_argument("--timeout", type=float, default=10.0, help="Actionability auto-wait timeout in seconds")
    p_fill.add_argument("--tab", default=None, help="Target tab id or prefix")

    p_type = sub.add_parser("type", parents=[common], help="Focus locator and type via CDP Input.insertText")
    p_type.add_argument("selector", help="Locator (@eN, role=, label=, text=, css=, or CSS selector)")
    p_type.add_argument("text", help="Text to type")
    p_type.add_argument("--submit", action="store_true", help="Press Enter after typing")
    p_type.add_argument("--timeout", type=float, default=10.0, help="Actionability auto-wait timeout in seconds")
    p_type.add_argument("--tab", default=None, help="Target tab id or prefix")

    p_press = sub.add_parser("press", parents=[common], help="Dispatch keyboard key via CDP Input.dispatchKeyEvent")
    p_press.add_argument("key", help="Key name or combo (e.g. Enter, Tab, Escape, Control+a)")
    p_press.add_argument("--tab", default=None, help="Target tab id or prefix")

    p_wait = sub.add_parser("wait", parents=[common], help="Wait until selector and/or text appears on page")
    p_wait.add_argument("--selector", default=None, help="CSS selector to wait for")
    p_wait.add_argument("--text", default=None, help="Substring to wait for in page text")
    p_wait.add_argument("--timeout", type=float, default=10.0, help="Wait timeout in seconds")
    p_wait.add_argument("--tab", default=None, help="Target tab id or prefix")

    p_extract = sub.add_parser("extract", parents=[common], help="Extract structured content from page")
    p_extract.add_argument("--selector", default="body", help="CSS selector (default: body)")
    p_extract.add_argument("--mode", default="text", choices=["text", "html", "links", "table", "attr"], help="Extraction mode")
    p_extract.add_argument("--attr", default=None, help="Attribute name when --mode attr")
    p_extract.add_argument("--limit", type=int, default=100, help="Max items/rows")
    p_extract.add_argument("--max-chars", type=int, default=20000, help="Max characters for text/html")
    p_extract.add_argument("--tab", default=None, help="Target tab id or prefix")

    p_close = sub.add_parser("close-tab", parents=[common], help="Close a browser tab")
    p_close.add_argument("--tab", default=None, help="Target tab id or prefix (default: first tab)")

    p_run = sub.add_parser("run", parents=[common], help="Run a batch of steps in one CDP session")
    p_run.add_argument("--steps-json", default=None, help="JSON array of steps (or '-' for stdin)")
    p_run.add_argument("--steps-file", default=None, help="Path to JSON steps file (or '-' for stdin)")
    p_run.add_argument("--tab", default=None, help="Target tab id or prefix")
    p_run.add_argument("--new-tab", action="store_true", help="Open a new tab for the batch")
    p_run.add_argument("--wait", type=float, default=3.0, help="Default navigation load wait in seconds")
    p_run.add_argument("--docs-annotate", action="store_true", help="Inject Google Docs canvas accessibility annotation hook")
    p_run.add_argument("--init-script", default=None, help="JavaScript source to inject via Page.addScriptToEvaluateOnNewDocument")

    p_eval = sub.add_parser("eval", parents=[common], help="Evaluate JavaScript in page")
    p_eval.add_argument("js", help="JavaScript expression")
    p_eval.add_argument("--tab", default=None, help="Target tab id or prefix")

    p_shot = sub.add_parser("screenshot", parents=[common], help="Save PNG screenshot of page")
    p_shot.add_argument("out", nargs="?", default=None, help="Output PNG path (default: auto-named in screenshots dir)")
    p_shot.add_argument("--out", dest="out_flag", default=None, help="Output PNG path override")
    p_shot.add_argument("--tab", default=None, help="Target tab id or prefix")
    p_shot.add_argument("--full-page", action="store_true", help="Capture full scrollable page")
    p_shot.add_argument("--selector", default=None, help="Capture bounding box of CSS selector")
    p_shot.add_argument("--viewport", default=None, help="Temporary viewport WxH override (e.g. 1280x720)")

    p_acct = sub.add_parser("accounts-check", parents=[common], help="Probe login state across configured domains")
    p_acct.add_argument("--config", default=str(DEFAULT_ACCOUNTS), help="Optional JSON config file")
    p_acct.add_argument("--domains", default=None, help="Comma-separated subset of account names")
    p_acct.add_argument("--wait", type=float, default=5.0, help="Per-domain load timeout in seconds")
    return parser


def _print_result(data: dict[str, Any], as_json: bool) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    if as_json:
        print(json.dumps(data, ensure_ascii=True))
        return
    for k, v in data.items():
        if isinstance(v, (dict, list)):
            print(f"{k}: {json.dumps(v, ensure_ascii=True)}")
        else:
            print(f"{k}: {v}")


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    json_requested = "--json" in raw_argv
    parser = build_parser(json_mode=json_requested)
    try:
        args = parser.parse_args(raw_argv)
    except BrowserCtlError as exc:
        _print_result({"ok": False, "error": str(exc), "command": None}, True)
        return 1
    defaults = resolve_browser_defaults()
    for key, default_val in (
        ("as_json", False),
        ("host", DEFAULT_HOST),
        ("port", defaults["cdp_port"]),
        ("profile_dir", str(defaults["profile_dir"])),
        ("state_file", str(defaults["state_file"])),
    ):
        if not hasattr(args, key):
            setattr(args, key, default_val)
    handlers = {
        "start": lambda a: cmd_start(a, force_gui=False),
        "login-gui": lambda a: cmd_start(a, force_gui=True),
        "stop": cmd_stop,
        "status": cmd_status,
        "tabs": cmd_tabs,
        "open": cmd_open,
        "snapshot": cmd_snapshot,
        "click": cmd_click,
        "fill": cmd_fill,
        "type": cmd_type,
        "press": cmd_press,
        "wait": cmd_wait,
        "extract": cmd_extract,
        "close-tab": cmd_close_tab,
        "run": cmd_run,
        "eval": cmd_eval,
        "screenshot": cmd_screenshot,
        "accounts-check": cmd_accounts_check,
    }
    try:
        _validate_cli_numeric_args(args)
        result = handlers[args.command](args)
        _print_result(result, bool(getattr(args, "as_json", False)))
        return 0 if result.get("ok", True) else 2
    except BrowserCtlError as exc:
        err = {"ok": False, "error": str(exc), "command": args.command}
        _print_result(err, bool(getattr(args, "as_json", False)))
        return 1


if __name__ == "__main__":
    sys.exit(main())
