#!/usr/bin/env python3
"""Pure-stdlib telemetry, reconciliation, encoding, UV/PDF, and delegation isolation gates."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import re
import shutil
import struct
import sys
sys.dont_write_bytecode = True
from typing import Any, Sequence
import zlib

shutil.rmtree(Path(__file__).resolve().parent / "__pycache__", ignore_errors=True)
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import backlog_guard  # noqa: E402

TERMINAL_OPERATION_STATUSES = frozenset(
    {
        "completed",
        "complete",
        "stopped",
        "failed",
        "idle",
        "cancelled",
        "canceled",
        "error",
        "terminated",
        "done",
    }
)

ASCII_CONTROL_BYTE_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
ZERO_WIDTH_STRIP_RE = re.compile(r"[\s\u200b\u200c\u200d\u2060\ufeff]+")
WRITE_CAPABLE_ROLES = frozenset({"implementation", "test", "general"})


def is_strict_int(value: Any) -> bool:
    """Return True when value is an int and not a bool."""
    return isinstance(value, int) and not isinstance(value, bool)


def _load_json_payload(source: Any, label: str) -> tuple[Any, str | None]:
    if source is None:
        return None, None
    if isinstance(source, (dict, list)):
        return source, None
    if isinstance(source, (str, Path)):
        path_cand = Path(source)
        try:
            is_existing = path_cand.is_file()
        except OSError:
            is_existing = False
        if is_existing:
            try:
                raw = path_cand.read_text(encoding="utf-8-sig")
                return json.loads(raw), None
            except (OSError, json.JSONDecodeError, ValueError) as exc:
                return None, f"[INVALID_JSON] Failed to load {label} from {path_cand}: {exc}"
        if isinstance(source, str):
            stripped = source.strip()
            if stripped.startswith("{") or stripped.startswith("["):
                try:
                    return json.loads(stripped), None
                except (json.JSONDecodeError, ValueError) as exc:
                    return None, f"[INVALID_JSON] Failed to parse inline {label} JSON: {exc}"
            return None, f"[FILE_NOT_FOUND] {label} file does not exist: {source}"
    return None, f"[INVALID_INPUT] Unsupported {label} input type: {type(source).__name__}"


def _extract_Substantive_chars(text: str) -> str:
    return ZERO_WIDTH_STRIP_RE.sub("", text)


def _normalize_thread_records(raw: Any) -> dict[str, dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}
    items: list[Any] = []
    if isinstance(raw, list):
        items = raw
    elif isinstance(raw, dict):
        if isinstance(raw.get("threads"), list):
            items = raw["threads"]
        elif isinstance(raw.get("subagents"), list):
            items = raw["subagents"]
        elif isinstance(raw.get("items"), list):
            items = raw["items"]
        else:
            for k, v in raw.items():
                if isinstance(v, dict):
                    entry = dict(v)
                    entry.setdefault("id", str(k))
                    items.append(entry)
                elif isinstance(v, str):
                    items.append({"id": str(k), "status": v})
    for item in items:
        if not isinstance(item, dict):
            continue
        for key in ("id", "threadId", "conversationId", "task_id", "operation_id", "name", "slug"):
            val = item.get(key)
            if isinstance(val, str) and val.strip():
                records[val.strip()] = item
    return records


def _has_backlog_fields(goal_data: dict[str, Any]) -> bool:
    return any(
        key in goal_data and goal_data[key] is not None
        for key in ("request_ledger", "workstreams", "user_requirements", "ledger_history_ids")
    )


def audit_reconcile_ops(
    goal_path: str | Path,
    *,
    live_threads_json: Any = None,
    active_subagents_json: Any = None,
    fix_in_place: bool = False,
    baseline_goal_path: Any = None,
    task_graph_path: Any = None,
    wave_path: Any = None,
    require_complete: bool = False,
) -> dict[str, Any]:
    """Audit and optionally reconcile goal.json active_operations against live thread/subagent states."""
    errors: list[str] = []
    warnings: list[str] = []
    stale_ids: list[str] = []
    blank_completion_ids: list[str] = []
    gpath = Path(goal_path)

    result: dict[str, Any] = {
        "command": "reconcile-ops",
        "goal_path": str(gpath),
        "stale_operation_ids": stale_ids,
        "blank_completion_ids": blank_completion_ids,
        "untracked_wave_operations": False,
        "fixed_in_place": False,
        "passed": False,
        "errors": errors,
        "warnings": warnings,
    }

    goal_data, err = _load_json_payload(gpath, "goal_path")
    if err is not None or not isinstance(goal_data, dict):
        errors.append(err or "[INVALID_GOAL_ROOT] goal.json root must be a JSON object.")
        return result

    threads_raw, t_err = _load_json_payload(live_threads_json, "live_threads_json")
    if t_err is not None:
        errors.append(t_err)
        return result
    subs_raw, s_err = _load_json_payload(active_subagents_json, "active_subagents_json")
    if s_err is not None:
        errors.append(s_err)
        return result

    thread_map = _normalize_thread_records(threads_raw)
    sub_map = _normalize_thread_records(subs_raw)
    combined_live: dict[str, dict[str, Any]] = {**thread_map, **sub_map}

    active_ops = goal_data.get("active_operations", [])
    if not isinstance(active_ops, list):
        errors.append("[INVALID_ACTIVE_OPERATIONS] Field 'active_operations' must be a list.")
        return result

    kept_ops: list[Any] = []
    for idx, op in enumerate(active_ops):
        op_ids: list[str] = []
        op_status: str | None = None
        if isinstance(op, str) and op.strip():
            op_ids.append(op.strip())
        elif isinstance(op, dict):
            for k in ("id", "threadId", "conversationId", "task_id", "operation_id", "name", "slug"):
                v = op.get(k)
                if isinstance(v, str) and v.strip():
                    op_ids.append(v.strip())
            raw_st = op.get("status", op.get("state"))
            if isinstance(raw_st, str) and raw_st.strip():
                op_status = raw_st.strip().lower()

        matched_live: dict[str, Any] | None = None
        matched_id = op_ids[0] if op_ids else f"active_operations[{idx}]"
        for oid in op_ids:
            if oid in combined_live:
                matched_live = combined_live[oid]
                matched_id = oid
                break

        live_status: str | None = None
        if matched_live is not None:
            for st_key in ("status", "state", "runState", "lifecycle"):
                st_val = matched_live.get(st_key)
                if isinstance(st_val, str) and st_val.strip():
                    live_status = st_val.strip().lower()
                    break
            if matched_live.get("settled") is True and live_status is None:
                live_status = "completed"

        effective_status = live_status or op_status
        if effective_status in TERMINAL_OPERATION_STATUSES:
            stale_ids.append(matched_id)
            errors.append(
                f"[STALE_ACTIVE_OPERATION] Active operation {matched_id!r} has terminal status {effective_status!r}; "
                "reconcile goal.json active_operations."
            )
        else:
            kept_ops.append(op)

    for rec_id, rec in sorted(combined_live.items()):
        st_raw = rec.get("status", rec.get("state", rec.get("runState")))
        st_norm = str(st_raw).strip().lower() if isinstance(st_raw, str) else ""
        is_settled = rec.get("settled") is True or st_norm in TERMINAL_OPERATION_STATUSES
        for msg_key in ("lastMessage", "last_message", "message", "result", "output", "completion_text", "final_message"):
            if msg_key in rec and rec[msg_key] is not None:
                msg_val = rec[msg_key]
                if isinstance(msg_val, str) and is_settled:
                    substantive = _extract_Substantive_chars(msg_val)
                    has_zwsp_only = ("\u200b" in msg_val or "\ufeff" in msg_val) and len(substantive) < 16
                    if len(substantive) < 16 or has_zwsp_only:
                        if rec_id not in blank_completion_ids:
                            blank_completion_ids.append(rec_id)
                            errors.append(
                                f"[BLANK_CHILD_COMPLETION_RECOVERY_NEEDED] Completed child {rec_id!r} returned "
                                f"{len(substantive)} non-whitespace chars (or U+200B blank payload); "
                                "recover output via activity log before proceeding."
                            )
                break

    revision = goal_data.get("revision", 1)
    goal_status = str(goal_data.get("status", "") or "").strip().lower()
    running_live_ids = [
        rid
        for rid, r in sorted(combined_live.items())
        if str(r.get("status", r.get("state", "")) or "").strip().lower()
        in {"running", "working", "in_progress", "active"}
    ]
    waves_dispatched = goal_data.get("waves_dispatched", goal_data.get("current_wave", 0))
    has_multi_wave_signal = (
        (is_strict_int(waves_dispatched) and waves_dispatched >= 1)
        or len(running_live_ids) > 0
        or bool(goal_data.get("multi_wave_active") is True)
    )
    if (
        is_strict_int(revision)
        and revision == 1
        and len(active_ops) == 0
        and goal_status in {"active", "waiting", "in_progress"}
        and has_multi_wave_signal
    ):
        result["untracked_wave_operations"] = True
        errors.append(
            "[UNTRACKED_WAVE_OPERATIONS] goal.json remains at revision == 1 with active_operations == [] "
            "during active multi-wave execution; record dispatched worker handles at wave launch."
        )

    if fix_in_place and (stale_ids or result["untracked_wave_operations"]):
        goal_data["active_operations"] = kept_ops if stale_ids else running_live_ids
        cur_rev = goal_data.get("revision", 1)
        goal_data["revision"] = (cur_rev + 1) if is_strict_int(cur_rev) else 2
        gpath.write_text(json.dumps(goal_data, indent=2) + "\n", encoding="utf-8")
        result["fixed_in_place"] = True

    if (
        _has_backlog_fields(goal_data)
        or baseline_goal_path is not None
        or task_graph_path is not None
        or wave_path is not None
    ):
        cm_obj = goal_data.get("cook_mode")
        cm_active = bool(isinstance(cm_obj, dict) and cm_obj.get("active") is True)
        enforce_comp = bool(require_complete or goal_status == "complete")
        try:
            is_disk_file = gpath.is_file()
        except OSError:
            is_disk_file = False
        bg_src: Path | str | dict[str, Any] = gpath if is_disk_file else goal_data
        bg_res = backlog_guard.check_backlog(
            bg_src,
            baseline_goal_source=baseline_goal_path,
            task_graph_source=task_graph_path,
            wave_source=wave_path,
            require_complete=enforce_comp,
            cook_mode=cm_active,
        )
        result["backlog_checked"] = True
        result["open_unblocked_ids"] = bg_res.get("open_unblocked_ids", [])
        for bg_err in bg_res["errors"]:
            if bg_err not in errors:
                errors.append(bg_err)

    result["passed"] = len(errors) == 0
    return result

_ENCODING_IGNORE_DIRS = frozenset(
    {".git", "__pycache__", "node_modules", ".venv", "venv", ".mypy_cache", ".pytest_cache"}
)
_ENCODING_BINARY_EXTS = frozenset(
    {
        ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf", ".glb", ".zip",
        ".gz", ".tar", ".sqlite", ".sqlite3", ".db", ".pyc", ".pyo", ".exe", ".dll",
        ".so", ".dylib", ".woff", ".woff2", ".ttf", ".otf", ".mp3", ".mp4", ".wav", ".bin",
    }
)
_PATH_LIKE_EXT_RE = re.compile(r"\.[A-Za-z0-9]{1,10}$")
_EXPLICIT_PATH_START_RE = re.compile(r"^(?:[A-Za-z]:[/\\]|\.{1,2}[/\\]|~[/\\])")


def _str_looks_like_fs_path(raw_s: str) -> bool:
    if "\n" in raw_s or "\r" in raw_s or len(raw_s) > 260:
        return False
    s = raw_s.strip()
    if not s or "`" in s or "://" in s:
        return False
    if any(ord(ch) < 32 for ch in s):
        return False
    if _EXPLICIT_PATH_START_RE.match(s):
        return True
    if not any(ch.isspace() for ch in s):
        if "/" in s or "\\" in s or s in {".", ".."}:
            return True
        if _PATH_LIKE_EXT_RE.search(s) and not any(ch in s for ch in ":;!?\"'<>|*"):
            return True
    return False


def _scan_directory_encoding(dir_path: Path) -> dict[str, Any]:
    errors: list[str] = []
    control_hits: list[dict[str, Any]] = []
    files_scanned = 0
    stack = [dir_path]
    files_to_check: list[Path] = []
    while stack:
        cur = stack.pop()
        try:
            entries = sorted(cur.iterdir(), key=lambda p: p.name)
        except OSError:
            continue
        for ent in entries:
            if ent.is_symlink():
                continue
            if ent.is_dir():
                if ent.name not in _ENCODING_IGNORE_DIRS:
                    stack.append(ent)
            elif ent.is_file() and ent.suffix.lower() not in _ENCODING_BINARY_EXTS:
                files_to_check.append(ent)
    for fp in sorted(files_to_check):
        files_scanned += 1
        rel_lbl = fp.relative_to(dir_path).as_posix() if fp.is_relative_to(dir_path) else fp.name
        raw_fb = fp.read_bytes()
        try:
            txt_f = raw_fb.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            errors.append(f"[INVALID_UTF8_ENCODING] {rel_lbl}: invalid UTF-8 byte sequence at offset {exc.start} ({exc.reason}).")
            txt_f = raw_fb.decode("utf-8-sig", errors="replace")
        for lno, ln in enumerate(txt_f.splitlines(keepends=True), start=1):
            for m in ASCII_CONTROL_BYTE_RE.finditer(ln):
                cp = ord(m.group(0))
                col = m.start() + 1
                control_hits.append({"file": rel_lbl, "line": lno, "column": col, "byte_hex": f"0x{cp:02x}"})
                errors.append(
                    f"[ASCII_CONTROL_BYTE_CORRUPTION] {rel_lbl}:{lno}:{col} contains control byte 0x{cp:02x}."
                )
    return {
        "command": "encoding-hygiene",
        "source": str(dir_path),
        "source_type": "directory",
        "files_scanned": files_scanned,
        "control_byte_hits": control_hits,
        "empty_or_zero_width_message": False,
        "passed": len(errors) == 0,
        "errors": errors,
    }


def audit_encoding_and_turn_hygiene(
    target_path_or_text: str | Path,
    *,
    check_empty_turn: bool = False,
) -> dict[str, Any]:
    """Scan text/code files, directories, or strings for ASCII control bytes and empty/zero-width turns."""
    errors: list[str] = []
    control_hits: list[dict[str, Any]] = []
    empty_turn_detected = False

    is_file = False
    raw_text = ""
    source_label = "inline_text"

    if isinstance(target_path_or_text, Path):
        if target_path_or_text.is_dir():
            return _scan_directory_encoding(target_path_or_text)
        is_file = target_path_or_text.is_file()
        if not is_file:
            errors.append(f"[FILE_NOT_FOUND] Target file does not exist: {target_path_or_text}")
            return {
                "command": "encoding-hygiene",
                "source": str(target_path_or_text),
                "control_byte_hits": control_hits,
                "empty_or_zero_width_message": False,
                "passed": False,
                "errors": errors,
            }
        source_label = str(target_path_or_text)
        raw_bytes = target_path_or_text.read_bytes()
        try:
            raw_text = raw_bytes.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            errors.append(f"[INVALID_UTF8_ENCODING] {source_label}: invalid UTF-8 byte sequence at offset {exc.start} ({exc.reason}).")
            raw_text = raw_bytes.decode("utf-8-sig", errors="replace")
    elif isinstance(target_path_or_text, str):
        if "\n" not in target_path_or_text and "\r" not in target_path_or_text and len(target_path_or_text) <= 260 and target_path_or_text.strip():
            cand = Path(target_path_or_text)
            try:
                cand_is_dir = cand.is_dir()
                cand_is_file = cand.is_file() if not cand_is_dir else False
            except OSError:
                cand_is_dir = False
                cand_is_file = False
            if cand_is_dir:
                return _scan_directory_encoding(cand)
            if cand_is_file:
                is_file = True
                source_label = str(cand)
                raw_cb = cand.read_bytes()
                try:
                    raw_text = raw_cb.decode("utf-8-sig")
                except UnicodeDecodeError as exc:
                    errors.append(f"[INVALID_UTF8_ENCODING] {source_label}: invalid UTF-8 byte sequence at offset {exc.start} ({exc.reason}).")
                    raw_text = raw_cb.decode("utf-8-sig", errors="replace")
            elif _str_looks_like_fs_path(target_path_or_text):
                errors.append(f"[FILE_NOT_FOUND] Target path does not exist: {target_path_or_text}")
                return {
                    "command": "encoding-hygiene",
                    "source": target_path_or_text,
                    "control_byte_hits": control_hits,
                    "empty_or_zero_width_message": False,
                    "passed": False,
                    "errors": errors,
                }
            else:
                raw_text = target_path_or_text
        else:
            raw_text = target_path_or_text
    else:
        errors.append(f"[INVALID_INPUT] Expected str or Path, got {type(target_path_or_text).__name__}")
        return {
            "command": "encoding-hygiene",
            "source": source_label,
            "control_byte_hits": control_hits,
            "empty_or_zero_width_message": False,
            "passed": False,
            "errors": errors,
        }

    for line_no, line in enumerate(raw_text.splitlines(keepends=True), start=1):
        for match in ASCII_CONTROL_BYTE_RE.finditer(line):
            ch = match.group(0)
            code = ord(ch)
            col = match.start() + 1
            hit = {
                "line": line_no,
                "column": col,
                "byte_hex": f"0x{code:02x}",
            }
            control_hits.append(hit)
            errors.append(
                f"[ASCII_CONTROL_BYTE_CORRUPTION] {source_label}:{line_no}:{col} contains control byte "
                f"0x{code:02x} (likely unescaped backslash sequence such as \\b)."
            )

    substantive = _extract_Substantive_chars(raw_text)
    has_only_zwsp = len(substantive) == 0 and (
        len(raw_text) == 0
        or all(ch.isspace() or ch in {"\u200b", "\u200c", "\u200d", "\u2060", "\ufeff"} for ch in raw_text)
    )
    if (check_empty_turn or not is_file) and has_only_zwsp:
        if check_empty_turn or "\u200b" in raw_text or "\ufeff" in raw_text or raw_text == "" or raw_text.isspace():
            empty_turn_detected = True
            errors.append(
                "[EMPTY_OR_ZERO_WIDTH_MESSAGE] Message or turn contains zero substantive characters "
                "(empty, whitespace-only, or U+200B/U+FEFF zero-width payload)."
            )

    return {
        "command": "encoding-hygiene",
        "source": source_label,
        "control_byte_hits": control_hits,
        "empty_or_zero_width_message": empty_turn_detected,
        "passed": len(errors) == 0,
        "errors": errors,
    }


def _paeth_predictor(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def decode_png_8bit(png_source: str | Path | bytes) -> dict[str, Any]:
    """Decode an 8-bit grayscale, RGB, or RGBA PNG image using only Python stdlib (zlib + struct)."""
    if isinstance(png_source, (str, Path)):
        data = Path(png_source).read_bytes()
    elif isinstance(png_source, bytes):
        data = png_source
    else:
        raise TypeError(f"Unsupported PNG input type: {type(png_source).__name__}")

    if len(data) < 8 or data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("Invalid PNG signature")

    pos = 8
    width = 0
    height = 0
    bit_depth = 0
    color_type = 0
    interlace = 0
    plte: list[tuple[int, int, int]] = []
    idat_chunks: list[bytes] = []

    while pos + 8 <= len(data):
        length, chunk_type = struct.unpack(">I4s", data[pos : pos + 8])
        pos += 8
        if pos + length + 4 > len(data):
            raise ValueError("Truncated PNG chunk")
        chunk_data = data[pos : pos + length]
        pos += length + 4

        if chunk_type == b"IHDR":
            if len(chunk_data) < 13:
                raise ValueError("Invalid IHDR chunk length")
            width, height, bit_depth, color_type, comp, filt, interlace = struct.unpack(
                ">IIBBBBB", chunk_data[:13]
            )
            if comp != 0 or filt != 0:
                raise ValueError("Unsupported PNG compression or filter method")
        elif chunk_type == b"PLTE":
            for i in range(0, len(chunk_data) - 2, 3):
                plte.append((chunk_data[i], chunk_data[i + 1], chunk_data[i + 2]))
        elif chunk_type == b"IDAT":
            idat_chunks.append(chunk_data)
        elif chunk_type == b"IEND":
            break

    if width <= 0 or height <= 0:
        raise ValueError("PNG missing valid dimensions")
    if bit_depth != 8:
        raise ValueError(f"Only 8-bit PNGs are supported (got bit_depth={bit_depth})")
    if interlace != 0:
        raise ValueError("Interlaced PNGs are not supported")

    channels_by_type = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
    if color_type not in channels_by_type:
        raise ValueError(f"Unsupported PNG color_type={color_type}")
    channels = channels_by_type[color_type]
    bpp = channels
    stride = width * bpp

    raw = zlib.decompress(b"".join(idat_chunks))
    expected_len = height * (1 + stride)
    if len(raw) < expected_len:
        raise ValueError(f"Decompressed PNG data too short ({len(raw)} < {expected_len})")

    recon = bytearray(height * stride)
    in_pos = 0
    for y in range(height):
        f_type = raw[in_pos]
        in_pos += 1
        row_out = y * stride
        prev_out = (y - 1) * stride
        for x in range(stride):
            val = raw[in_pos + x]
            a = recon[row_out + x - bpp] if x >= bpp else 0
            b = recon[prev_out + x] if y > 0 else 0
            c = recon[prev_out + x - bpp] if (y > 0 and x >= bpp) else 0
            if f_type == 0:
                recon[row_out + x] = val
            elif f_type == 1:
                recon[row_out + x] = (val + a) & 0xFF
            elif f_type == 2:
                recon[row_out + x] = (val + b) & 0xFF
            elif f_type == 3:
                recon[row_out + x] = (val + ((a + b) >> 1)) & 0xFF
            elif f_type == 4:
                recon[row_out + x] = (val + _paeth_predictor(a, b, c)) & 0xFF
            else:
                raise ValueError(f"Invalid PNG scanline filter type: {f_type}")
        in_pos += stride

    rgb_rows: list[list[tuple[int, int, int]]] = []
    lum_rows: list[list[float]] = []
    for y in range(height):
        row_rgb: list[tuple[int, int, int]] = []
        row_lum: list[float] = []
        base = y * stride
        for x in range(width):
            px = base + x * bpp
            if color_type == 0:
                r = g = b_ch = recon[px]
            elif color_type == 2:
                r, g, b_ch = recon[px], recon[px + 1], recon[px + 2]
            elif color_type == 3:
                idx = recon[px]
                r, g, b_ch = plte[idx] if idx < len(plte) else (0, 0, 0)
            elif color_type == 4:
                r = g = b_ch = recon[px]
            else:
                r, g, b_ch = recon[px], recon[px + 1], recon[px + 2]
            row_rgb.append((r, g, b_ch))
            row_lum.append(0.2126 * r + 0.7152 * g + 0.0722 * b_ch)
        rgb_rows.append(row_rgb)
        lum_rows.append(row_lum)

    return {
        "width": width,
        "height": height,
        "bit_depth": bit_depth,
        "color_type": color_type,
        "rgb": rgb_rows,
        "luminance": lum_rows,
    }

def _parse_aabb(entry: dict[str, Any]) -> tuple[float, float, float, float, float, float] | None:
    bounds = entry.get("bounds", entry.get("bbox", entry.get("aabb")))
    if isinstance(bounds, dict):
        mn = bounds.get("min")
        mx = bounds.get("max")
        if isinstance(mn, (list, tuple)) and isinstance(mx, (list, tuple)) and len(mn) >= 3 and len(mx) >= 3:
            if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (*mn[:3], *mx[:3])):
                return (float(mn[0]), float(mn[1]), float(mn[2]), float(mx[0]), float(mx[1]), float(mx[2]))
        keys = ("min_x", "min_y", "min_z", "max_x", "max_y", "max_z")
        if all(k in bounds and isinstance(bounds[k], (int, float)) and not isinstance(bounds[k], bool) for k in keys):
            return tuple(float(bounds[k]) for k in keys)  # type: ignore[return-value]
    elif isinstance(bounds, (list, tuple)) and len(bounds) == 6:
        if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in bounds):
            return (float(bounds[0]), float(bounds[1]), float(bounds[2]), float(bounds[3]), float(bounds[4]), float(bounds[5]))
    pos = entry.get("position", entry.get("origin"))
    size = entry.get("size", entry.get("extents"))
    if isinstance(pos, (list, tuple)) and isinstance(size, (list, tuple)) and len(pos) >= 3 and len(size) >= 3:
        if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (*pos[:3], *size[:3])):
            hx, hy, hz = float(size[0]) / 2.0, float(size[1]) / 2.0, float(size[2]) / 2.0
            cx, cy, cz = float(pos[0]), float(pos[1]), float(pos[2])
            return (cx - hx, cy - hy, cz - hz, cx + hx, cy + hy, cz + hz)
    return None


def _aabbs_overlap(a: tuple[float, float, float, float, float, float], b: tuple[float, float, float, float, float, float], eps: float = 1e-6) -> bool:
    return (
        a[0] < b[3] - eps and a[3] > b[0] + eps
        and a[1] < b[4] - eps and a[4] > b[1] + eps
        and a[2] < b[5] - eps and a[5] > b[2] + eps
    )


def _local_patch_variance(lum: list[list[float]], x0: int, y0: int, w: int, h: int) -> float:
    vals: list[float] = []
    for y in range(y0, y0 + h):
        row = lum[y]
        for x in range(x0, x0 + w):
            vals.append(row[x])
    if len(vals) <= 1:
        return 0.0
    mean = sum(vals) / len(vals)
    return sum((v - mean) ** 2 for v in vals) / len(vals)


def audit_uv_texture_and_pdf_margins(
    *,
    texture_pngs: Sequence[str | Path | bytes] = (),
    contact_sheet_png: str | Path | bytes | None = None,
    spatial_manifest_json: Any = None,
    page_pngs: Sequence[str | Path | bytes] = (),
    border_px: int = 12,
) -> dict[str, Any]:
    """Validate 8-bit PNG texture resolution, contact-sheet UV variance, spatial manifest bounds/sockets, and PDF page margin ink bleed."""
    errors: list[str] = []
    stub_textures: list[str] = []
    flat_preview_detected = False
    spatial_manifest_issues: list[str] = []
    bleed_pages: list[str] = []

    if not is_strict_int(border_px) or border_px < 1:
        errors.append(f"[INVALID_BORDER_PX] border_px must be a positive integer (got {border_px!r}).")
        border_px = 12

    for idx, tex in enumerate(texture_pngs):
        label = str(tex) if isinstance(tex, (str, Path)) else f"texture_pngs[{idx}]"
        try:
            info = decode_png_8bit(tex)
        except (OSError, ValueError, TypeError, zlib.error, struct.error) as exc:
            errors.append(f"[INVALID_PNG] Failed to decode texture {label}: {exc}")
            continue
        w, h = info["width"], info["height"]
        if w <= 32 or h <= 32:
            stub_textures.append(label)
            errors.append(
                f"[STUB_LOW_RES_TEXTURE] Texture {label} has stub resolution {w}x{h} (must exceed 32x32)."
            )

    if contact_sheet_png is not None:
        cs_label = str(contact_sheet_png) if isinstance(contact_sheet_png, (str, Path)) else "contact_sheet_png"
        try:
            cs_info = decode_png_8bit(contact_sheet_png)
            w, h = cs_info["width"], cs_info["height"]
            lum = cs_info["luminance"]
            patch = max(2, min(8, w // 8, h // 8))
            non_bg_variances: list[float] = []
            bg_lum = lum[0][0]
            for y0 in range(0, h - patch + 1, patch):
                for x0 in range(0, w - patch + 1, patch):
                    sub_vals = [lum[y][x] for y in range(y0, y0 + patch) for x in range(x0, x0 + patch)]
                    mean_p = sum(sub_vals) / len(sub_vals)
                    var_p = _local_patch_variance(lum, x0, y0, patch, patch)
                    if abs(mean_p - bg_lum) > 3.0 or var_p > 0.5:
                        non_bg_variances.append(var_p)
            if not non_bg_variances:
                flat_preview_detected = True
                errors.append(
                    f"[FLAT_UNTEXTURED_PREVIEW] Contact sheet {cs_label} contains zero foreground detail (uniform blank/flat canvas)."
                )
            else:
                interior_vars = [v for v in non_bg_variances if v > 0.0]
                high_detail_patches = [v for v in non_bg_variances if v >= 12.0]
                median_var = sorted(non_bg_variances)[len(non_bg_variances) // 2]
                if median_var < 2.5 or len(high_detail_patches) < max(1, len(non_bg_variances) // 3):
                    flat_preview_detected = True
                    errors.append(
                        f"[FLAT_UNTEXTURED_PREVIEW] Contact sheet {cs_label} exhibits flat-shaded untextured polygon tiles "
                        f"(median local patch luminance variance={median_var:.2f})."
                    )
                elif len(interior_vars) == 0:
                    flat_preview_detected = True
                    errors.append(
                        f"[FLAT_UNTEXTURED_PREVIEW] Contact sheet {cs_label} has zero interior luminance variance across foreground patches."
                    )
        except (OSError, ValueError, TypeError, zlib.error, struct.error) as exc:
            errors.append(f"[INVALID_PNG] Failed to decode contact sheet {cs_label}: {exc}")

    if spatial_manifest_json is not None:
        manifest_data, m_err = _load_json_payload(spatial_manifest_json, "spatial_manifest_json")
        if m_err is not None or not isinstance(manifest_data, dict):
            msg = m_err or "[MISSING_OR_OVERLAPPING_SPATIAL_MANIFEST] Spatial manifest must be a JSON object."
            if "[MISSING_OR_OVERLAPPING_SPATIAL_MANIFEST]" not in msg:
                msg = f"[MISSING_OR_OVERLAPPING_SPATIAL_MANIFEST] {msg}"
            spatial_manifest_issues.append(msg)
            errors.append(msg)
        else:
            raw_entries = manifest_data.get(
                "sectors",
                manifest_data.get("objects", manifest_data.get("nodes", manifest_data.get("items", manifest_data.get("bounds")))),
            )
            if not isinstance(raw_entries, list) or len(raw_entries) == 0:
                msg = "[MISSING_OR_OVERLAPPING_SPATIAL_MANIFEST] Spatial manifest is missing non-empty sectors/objects/bounds list."
                spatial_manifest_issues.append(msg)
                errors.append(msg)
            else:
                parsed_boxes: list[tuple[str, tuple[float, float, float, float, float, float]]] = []
                seen_sockets: dict[str, str] = {}
                total_sockets = 0
                for idx, ent in enumerate(raw_entries):
                    if not isinstance(ent, dict):
                        msg = f"[MISSING_OR_OVERLAPPING_SPATIAL_MANIFEST] Entry {idx} must be an object."
                        spatial_manifest_issues.append(msg)
                        errors.append(msg)
                        continue
                    eid = str(ent.get("id", ent.get("name", f"item_{idx}"))).strip() or f"item_{idx}"
                    aabb = _parse_aabb(ent)
                    if aabb is None or aabb[0] >= aabb[3] or aabb[1] >= aabb[4] or aabb[2] >= aabb[5]:
                        msg = f"[MISSING_OR_OVERLAPPING_SPATIAL_MANIFEST] Entry {eid!r} has missing or degenerate 3D bounds."
                        spatial_manifest_issues.append(msg)
                        errors.append(msg)
                    else:
                        parsed_boxes.append((eid, aabb))
                    socks = ent.get("sockets", ent.get("attachments", []))
                    if isinstance(socks, list):
                        for s_item in socks:
                            s_id = (
                                str(s_item.get("id", s_item.get("name", ""))).strip()
                                if isinstance(s_item, dict)
                                else (str(s_item).strip() if isinstance(s_item, str) else "")
                            )
                            if s_id:
                                total_sockets += 1
                                if s_id in seen_sockets and seen_sockets[s_id] != eid:
                                    msg = (
                                        f"[MISSING_OR_OVERLAPPING_SPATIAL_MANIFEST] Duplicate/colliding socket {s_id!r} "
                                        f"across {seen_sockets[s_id]!r} and {eid!r}."
                                    )
                                    spatial_manifest_issues.append(msg)
                                    errors.append(msg)
                                else:
                                    seen_sockets[s_id] = eid
                top_sockets = manifest_data.get("sockets")
                if isinstance(top_sockets, list):
                    for s_item in top_sockets:
                        if isinstance(s_item, dict) and str(s_item.get("id", s_item.get("name", ""))).strip():
                            total_sockets += 1
                        elif isinstance(s_item, str) and s_item.strip():
                            total_sockets += 1
                if total_sockets == 0:
                    msg = "[MISSING_OR_OVERLAPPING_SPATIAL_MANIFEST] Spatial manifest defines zero attachment sockets."
                    spatial_manifest_issues.append(msg)
                    errors.append(msg)
                for i in range(len(parsed_boxes)):
                    id_a, box_a = parsed_boxes[i]
                    for j in range(i + 1, len(parsed_boxes)):
                        id_b, box_b = parsed_boxes[j]
                        if _aabbs_overlap(box_a, box_b):
                            msg = (
                                f"[MISSING_OR_OVERLAPPING_SPATIAL_MANIFEST] Overlapping 3D bounds between "
                                f"{id_a!r} {box_a} and {id_b!r} {box_b}."
                            )
                            spatial_manifest_issues.append(msg)
                            errors.append(msg)

    for idx, page in enumerate(page_pngs):
        p_label = str(page) if isinstance(page, (str, Path)) else f"page_pngs[{idx}]"
        try:
            p_info = decode_png_8bit(page)
        except (OSError, ValueError, TypeError, zlib.error, struct.error) as exc:
            errors.append(f"[INVALID_PNG] Failed to decode page PNG {p_label}: {exc}")
            continue
        w, h = p_info["width"], p_info["height"]
        lum = p_info["luminance"]
        bpx = min(border_px, max(1, min(w, h) // 2))
        dark_count = 0
        for y in range(h):
            in_top_or_bottom = y < bpx or y >= h - bpx
            row = lum[y]
            if in_top_or_bottom:
                for x in range(w):
                    if row[x] < 200.0:
                        dark_count += 1
            else:
                for x in range(bpx):
                    if row[x] < 200.0:
                        dark_count += 1
                for x in range(w - bpx, w):
                    if row[x] < 200.0:
                        dark_count += 1
        if dark_count > 0:
            bleed_pages.append(p_label)
            errors.append(
                f"[PDF_MARGIN_INK_BLEED] Page {p_label} has {dark_count} dark ink pixel(s) bleeding into outer {bpx}px margin."
            )

    return {
        "command": "uv-pdf-gates",
        "stub_textures": stub_textures,
        "flat_preview_detected": flat_preview_detected,
        "spatial_manifest_issues": spatial_manifest_issues,
        "bleed_pages": bleed_pages,
        "passed": len(errors) == 0,
        "errors": errors,
    }

def _normalize_write_path(raw: str) -> str:
    cleaned = raw.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.rstrip("/").lower()


def _extract_owned_writes(item: dict[str, Any], inner: dict[str, Any]) -> set[str]:
    writes: set[str] = set()
    for src in (item, inner):
        for key in ("owned_writes", "write_files", "writes"):
            val = src.get(key)
            if isinstance(val, list):
                for p in val:
                    if isinstance(p, str) and p.strip():
                        writes.add(_normalize_write_path(p))
        files_obj = src.get("files")
        if isinstance(files_obj, dict):
            for f_key in ("create", "modify", "write", "owned_writes"):
                f_val = files_obj.get(f_key)
                if isinstance(f_val, list):
                    for p in f_val:
                        if isinstance(p, str) and p.strip():
                            writes.add(_normalize_write_path(p))
    return writes


def validate_l5_and_builder_isolation(delegation_items: Any) -> dict[str, Any]:
    """Validate L5 review fanout/depth rules and reject concurrent Depth-1 shared-isolation builder collisions."""
    errors: list[str] = []
    raw_loaded, err = _load_json_payload(delegation_items, "delegation_items")
    if err is not None:
        errors.append(err)
        return {"command": "validate-isolation", "passed": False, "errors": errors}

    if isinstance(raw_loaded, dict):
        if isinstance(raw_loaded.get("payloads"), list):
            items = raw_loaded["payloads"]
        elif isinstance(raw_loaded.get("delegations"), list):
            items = raw_loaded["delegations"]
        else:
            items = [raw_loaded]
    elif isinstance(raw_loaded, list):
        items = raw_loaded
    else:
        errors.append("[INVALID_DELEGATION_ITEMS] delegation_items must be a list or object.")
        return {"command": "validate-isolation", "passed": False, "errors": errors}

    if len(items) == 0:
        errors.append("[EMPTY_DELEGATION_ITEMS] delegation_items cannot be empty.")
        return {"command": "validate-isolation", "passed": False, "errors": errors}

    review_items: list[tuple[int, dict[str, Any], dict[str, Any], int, set[str]]] = []
    d1_shared_builders: list[tuple[int, str, set[str]]] = []

    for idx, raw_item in enumerate(items):
        if not isinstance(raw_item, dict):
            errors.append(f"[INVALID_PAYLOAD_ITEM] Item {idx} must be a dict.")
            continue
        inner = raw_item
        if "target" not in inner and isinstance(inner.get("Arguments"), dict):
            inner = inner["Arguments"]
        elif "target" not in inner and isinstance(inner.get("arguments"), dict):
            inner = inner["arguments"]

        meta = inner.get("metadata") if isinstance(inner.get("metadata"), dict) else {}
        raw_depth = inner.get("depth", raw_item.get("depth", meta.get("depth", 1)))
        if raw_depth is None:
            raw_depth = 1
        if not is_strict_int(raw_depth) or raw_depth not in (1, 2):
            errors.append(f"[DELEGATION_DEPTH_EXCEEDED] Item {idx} has invalid depth={raw_depth!r} (must be 1 or 2).")
            depth = 1
        else:
            depth = raw_depth

        raw_role = inner.get("role", raw_item.get("role"))
        if raw_role is None and isinstance(inner.get("TypeName"), str):
            raw_role = "research" if inner["TypeName"].strip().lower() == "research" else "general"
        role = str(raw_role or "").strip().lower()

        raw_iso = inner.get(
            "isolation",
            raw_item.get(
                "isolation",
                inner.get("Workspace", raw_item.get("Workspace", meta.get("isolation", "shared"))),
            ),
        )
        iso_norm = str(raw_iso or "shared").strip().lower()
        is_shared_iso = iso_norm in {"shared", "share", "inherit", "default", ""}
        writes = _extract_owned_writes(raw_item, inner)

        if role == "review":
            review_items.append((idx, raw_item, inner, depth, writes))
        elif role in WRITE_CAPABLE_ROLES and depth == 1 and is_shared_iso:
            title = str(inner.get("title", raw_item.get("title", f"builder_{idx}"))).strip() or f"builder_{idx}"
            d1_shared_builders.append((idx, title, writes))

    if review_items:
        for idx, raw_item, inner, depth, writes in review_items:
            if len(writes) > 0:
                errors.append(
                    f"[L5_REVIEW_WRITE_VIOLATION] L5 review worker at index {idx} must be strictly read-only "
                    f"(found owned_writes={sorted(writes)})."
                )
        fanout = len(review_items)
        d1_reviews = [r for r in review_items if r[3] == 1]
        d2_reviews = [r for r in review_items if r[3] == 2]
        if d2_reviews:
            for idx, raw_item, inner, _, _ in d2_reviews:
                parent_id = inner.get("parent_task_id", raw_item.get("parent_task_id", inner.get("parent_id")))
                if not (isinstance(parent_id, str) and parent_id.strip()) and not d1_reviews:
                    errors.append(
                        f"[L5_ORPHAN_DEPTH2_SWARM] Depth-2 L5 review worker at index {idx} requires a Depth-1 L5 parent coordinator."
                    )
        else:
            if fanout != 1 and fanout < 3:
                errors.append(
                    f"[INVALID_L5_REVIEW_FANOUT] L5 review fanout={fanout} must be 1 (unified skeptic) "
                    "or >= 3 disjoint read-only shards."
                )
            if fanout >= 3:
                seen_shards: set[str] = set()
                for idx, raw_item, inner, _, _ in review_items:
                    shard_key = str(
                        inner.get(
                            "shard",
                            raw_item.get(
                                "shard",
                                inner.get("subsystem", raw_item.get("subsystem", inner.get("title", raw_item.get("title", "")))),
                            ),
                        )
                    ).strip().lower()
                    if shard_key and shard_key in seen_shards:
                        errors.append(
                            f"[DUPLICATE_L5_REVIEW_SHARD] L5 review shard {shard_key!r} is duplicated across parallel review items."
                        )
                    if shard_key:
                        seen_shards.add(shard_key)

    if len(d1_shared_builders) >= 2:
        missing_writes = [title for _, title, w in d1_shared_builders if len(w) == 0]
        if missing_writes:
            errors.append(
                f"[SHARED_ISOLATION_BUILDER_COLLISION] {len(d1_shared_builders)} concurrent Depth-1 builders "
                f"use shared isolation without explicit disjoint owned_writes (missing on: {missing_writes}); "
                "use isolation='worktree' or declare pairwise-disjoint owned_writes."
            )
        else:
            owners_by_file: dict[str, list[str]] = {}
            for _, title, w_set in d1_shared_builders:
                for fpath in sorted(w_set):
                    owners_by_file.setdefault(fpath, []).append(title)
            overlapping = {fp: own for fp, own in owners_by_file.items() if len(own) > 1}
            if overlapping:
                errors.append(
                    f"[SHARED_ISOLATION_BUILDER_COLLISION] Concurrent Depth-1 shared-isolation builders "
                    f"collide on owned_writes: {overlapping}."
                )

    return {
        "command": "validate-isolation",
        "review_count": len(review_items),
        "depth1_shared_builder_count": len(d1_shared_builders),
        "passed": len(errors) == 0,
        "errors": errors,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="reconcile_and_encoding_gates.py",
        description="Pure-stdlib telemetry, encoding, UV/PDF, and delegation isolation gates.",
    )
    sub = parser.add_subparsers(dest="subcommand", required=True)

    p_rec = sub.add_parser("reconcile-ops")
    p_rec.add_argument("goal_path")
    p_rec.add_argument("--live-threads", default=None)
    p_rec.add_argument("--active-subagents", default=None)
    p_rec.add_argument("--fix-in-place", action="store_true")
    p_rec.add_argument("--baseline-goal", "--prev-goal", dest="baseline_goal", default=None)
    p_rec.add_argument("--task-graph", default=None)
    p_rec.add_argument("--wave", default=None)
    p_rec.add_argument("--require-complete", action="store_true")

    p_enc = sub.add_parser("encoding-hygiene")
    p_enc.add_argument("target")
    p_enc.add_argument("--check-empty-turn", action="store_true")

    p_uv = sub.add_parser("uv-pdf-gates")
    p_uv.add_argument("--texture", action="append", default=[])
    p_uv.add_argument("--contact-sheet", default=None)
    p_uv.add_argument("--spatial-manifest", default=None)
    p_uv.add_argument("--page-png", action="append", default=[])
    p_uv.add_argument("--border-px", type=int, default=12)

    p_iso = sub.add_parser("validate-isolation")
    p_iso.add_argument("payloads_path")

    args = parser.parse_args(argv)
    if args.subcommand == "reconcile-ops":
        res = audit_reconcile_ops(
            args.goal_path,
            live_threads_json=args.live_threads,
            active_subagents_json=args.active_subagents,
            fix_in_place=args.fix_in_place,
            baseline_goal_path=args.baseline_goal,
            task_graph_path=args.task_graph,
            wave_path=args.wave,
            require_complete=args.require_complete,
        )
    elif args.subcommand == "encoding-hygiene":
        res = audit_encoding_and_turn_hygiene(
            args.target, check_empty_turn=args.check_empty_turn
        )
    elif args.subcommand == "uv-pdf-gates":
        res = audit_uv_texture_and_pdf_margins(
            texture_pngs=args.texture,
            contact_sheet_png=args.contact_sheet,
            spatial_manifest_json=args.spatial_manifest,
            page_pngs=args.page_png,
            border_px=args.border_px,
        )
    else:
        res = validate_l5_and_builder_isolation(args.payloads_path)

    print(json.dumps(res, indent=2))
    return 0 if res["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
