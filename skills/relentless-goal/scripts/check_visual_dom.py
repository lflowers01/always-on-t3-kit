#!/usr/bin/env python3
"""Visual DOM, static HTML/JSX/SVG/CSS, and PNG luminance verifier for cook_audit.py."""

from __future__ import annotations

import argparse
import io
import json
import math
import os
import re
import struct
import sys
import zlib
from pathlib import Path
from typing import Any, Sequence

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

ERR_UNESCAPED_DOM = "[UNESCAPED_DOM_INTERPOLATION]"
ERR_MISSING_TH = "[MISSING_SEMANTIC_TABLE_HEADER]"
ERR_MOBILE_OVERFLOW = "[FIXED_WIDTH_MOBILE_OVERFLOW]"
ERR_TOUCH_TARGET = "[UNDERSIZED_TOUCH_TARGET]"
ERR_SVG_COLLISION = "[SVG_TEXT_COLLISION]"
ERR_CRUSHED_LUMINANCE = "[CRUSHED_FRAME_LUMINANCE]"
ERR_BLANK_FRAME = "[BLANK_SINGLE_COLOR_FRAME]"
ERR_DOM_OVERLAP = "[DOM_AABB_OVERLAP]"
ERR_TEXT_CLIPPING = "[TEXT_CONTAINER_CLIPPING]"
ERR_VIEWPORT_OVERFLOW = "[VIEWPORT_HORIZONTAL_OVERFLOW]"
ERR_RUNTIME_CONSOLE = "[RUNTIME_CONSOLE_OR_PAGE_ERROR]"
ERR_UNRESOLVED_SELECTOR = "[UNRESOLVED_TARGET_SELECTOR]"
ERR_NO_EFFECT_MUTATION = "[NO_EFFECT_CSS_MUTATION]"
ERR_OUTSIDE_REFLOW = "[OUTSIDE_BBOX_REFLOW_LEAK]"
WARN_PLAYWRIGHT_UNAVAILABLE = "[PLAYWRIGHT_UNAVAILABLE]"

STATIC_UI_EXTENSIONS = frozenset(
    {".html", ".htm", ".jsx", ".tsx", ".svg", ".css", ".vue", ".svelte"}
)
SCRIPT_EXTENSIONS = frozenset({".js", ".ts", ".mjs", ".cjs"})
IGNORED_DIRS = frozenset(
    {".git", "__pycache__", "node_modules", ".venv", "venv", ".mypy_cache", ".pytest_cache"}
)
DEFAULT_VIEWPORTS: tuple[str, ...] = ("1440x900", "768x1024", "390x844")


def _is_valid_number(val: Any) -> bool:
    return (
        isinstance(val, (int, float))
        and not isinstance(val, bool)
        and not math.isnan(float(val))
        and not math.isinf(float(val))
    )


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def encode_png_rgba(width: int, height: int, rgba_bytes: bytes) -> bytes:
    """Encode raw RGBA8 pixel bytes into a valid non-interlaced 8-bit PNG."""
    if not (isinstance(width, int) and not isinstance(width, bool) and width > 0):
        raise ValueError(f"Invalid PNG width: {width!r}")
    if not (isinstance(height, int) and not isinstance(height, bool) and height > 0):
        raise ValueError(f"Invalid PNG height: {height!r}")
    expected = width * height * 4
    if len(rgba_bytes) != expected:
        raise ValueError(f"Expected {expected} RGBA bytes, got {len(rgba_bytes)}")
    stride = width * 4
    raw_rows = bytearray(height * (1 + stride))
    out_off = 0
    in_off = 0
    for _ in range(height):
        raw_rows[out_off] = 0
        raw_rows[out_off + 1 : out_off + 1 + stride] = rgba_bytes[in_off : in_off + stride]
        out_off += 1 + stride
        in_off += stride
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    compressed = zlib.compress(bytes(raw_rows), level=6)
    return (
        PNG_SIGNATURE
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", compressed)
        + _png_chunk(b"IEND", b"")
    )


def encode_png_rgb(width: int, height: int, rgb_bytes: bytes) -> bytes:
    """Encode raw RGB8 pixel bytes into a valid non-interlaced 8-bit PNG (color_type=2)."""
    if not (isinstance(width, int) and not isinstance(width, bool) and width > 0):
        raise ValueError(f"Invalid PNG width: {width!r}")
    if not (isinstance(height, int) and not isinstance(height, bool) and height > 0):
        raise ValueError(f"Invalid PNG height: {height!r}")
    expected = width * height * 3
    if len(rgb_bytes) != expected:
        raise ValueError(f"Expected {expected} RGB bytes, got {len(rgb_bytes)}")
    stride = width * 3
    raw_rows = bytearray(height * (1 + stride))
    out_off = 0
    in_off = 0
    for _ in range(height):
        raw_rows[out_off] = 0
        raw_rows[out_off + 1 : out_off + 1 + stride] = rgb_bytes[in_off : in_off + stride]
        out_off += 1 + stride
        in_off += stride
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    compressed = zlib.compress(bytes(raw_rows), level=6)
    return (
        PNG_SIGNATURE
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", compressed)
        + _png_chunk(b"IEND", b"")
    )


def _unfilter_scanlines(
    decompressed: bytes, width: int, height: int, bpp: int
) -> list[bytearray]:
    stride = width * bpp
    needed = height * (1 + stride)
    if len(decompressed) < needed:
        raise ValueError(
            f"Truncated PNG IDAT stream: got {len(decompressed)} bytes, need {needed}"
        )
    rows: list[bytearray] = []
    prev = bytearray(stride)
    offset = 0
    for _ in range(height):
        ftype = decompressed[offset]
        scan = decompressed[offset + 1 : offset + 1 + stride]
        offset += 1 + stride
        if ftype == 0:
            recon = bytearray(scan)
        elif ftype == 1:
            recon = bytearray(stride)
            for i in range(stride):
                a = recon[i - bpp] if i >= bpp else 0
                recon[i] = (scan[i] + a) & 0xFF
        elif ftype == 2:
            recon = bytearray(stride)
            for i in range(stride):
                recon[i] = (scan[i] + prev[i]) & 0xFF
        elif ftype == 3:
            recon = bytearray(stride)
            for i in range(stride):
                a = recon[i - bpp] if i >= bpp else 0
                b = prev[i]
                recon[i] = (scan[i] + ((a + b) >> 1)) & 0xFF
        elif ftype == 4:
            recon = bytearray(stride)
            for i in range(stride):
                a = recon[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa = abs(p - a)
                pb = abs(p - b)
                pc = abs(p - c)
                if pa <= pb and pa <= pc:
                    pr = a
                elif pb <= pc:
                    pr = b
                else:
                    pr = c
                recon[i] = (scan[i] + pr) & 0xFF
        else:
            raise ValueError(f"Unsupported PNG scanline filter type: {ftype}")
        rows.append(recon)
        prev = recon
    return rows


def _decode_png_pillow_fallback(raw: bytes) -> tuple[int, int, bytes, dict[str, Any]]:
    try:
        from PIL import Image  # type: ignore[import-not-found]
    except ImportError as exc:
        raise ValueError(
            "Exotic PNG format requires Pillow (PIL), which is not installed"
        ) from exc
    with Image.open(io.BytesIO(raw)) as img:
        rgba_img = img.convert("RGBA")
        w, h = rgba_img.size
        return w, h, rgba_img.tobytes(), {"decoder": "pillow", "mode": img.mode}


def decode_png_rgba(
    source: bytes | Path | str,
) -> tuple[int, int, bytes, dict[str, Any]]:
    """Decode PNG bytes or file path into (width, height, rgba_bytes, metadata)."""
    raw = source if isinstance(source, bytes) else Path(source).read_bytes()
    if len(raw) < 24 or raw[:8] != PNG_SIGNATURE:
        raise ValueError("Invalid PNG signature")

    pos = 8
    ihdr: bytes | None = None
    plte: bytes | None = None
    trns: bytes | None = None
    idat_parts: list[bytes] = []
    saw_iend = False

    while pos < len(raw):
        if pos + 12 > len(raw):
            raise ValueError("Truncated PNG chunk header")
        length = struct.unpack(">I", raw[pos : pos + 4])[0]
        ctype = raw[pos + 4 : pos + 8]
        end_data = pos + 8 + length
        if end_data + 4 > len(raw):
            raise ValueError(f"Truncated PNG chunk {ctype!r}")
        cdata = raw[pos + 8 : end_data]
        expected_crc = struct.unpack(">I", raw[end_data : end_data + 4])[0]
        actual_crc = zlib.crc32(raw[pos + 4 : end_data]) & 0xFFFFFFFF
        if actual_crc != expected_crc:
            raise ValueError(f"PNG CRC mismatch in chunk {ctype.decode('latin1')}")
        pos = end_data + 4

        if ctype == b"IHDR":
            if len(cdata) != 13:
                raise ValueError("Invalid IHDR length")
            ihdr = cdata
        elif ctype == b"PLTE":
            plte = cdata
        elif ctype == b"tRNS":
            trns = cdata
        elif ctype == b"IDAT":
            idat_parts.append(cdata)
        elif ctype == b"IEND":
            saw_iend = True
            break

    if ihdr is None or not saw_iend or not idat_parts:
        raise ValueError("Incomplete PNG stream (missing IHDR, IDAT, or IEND)")

    width, height, bit_depth, color_type, comp_m, filt_m, interlace = struct.unpack(
        ">IIBBBBB", ihdr
    )
    if width == 0 or height == 0:
        raise ValueError("Zero-dimension PNG image")

    meta: dict[str, Any] = {
        "bit_depth": bit_depth,
        "color_type": color_type,
        "interlace": interlace,
        "decoder": "stdlib",
    }
    if comp_m != 0 or filt_m != 0 or interlace != 0 or bit_depth != 8 or color_type not in (0, 2, 3, 4, 6):
        w, h, rgba, pil_meta = _decode_png_pillow_fallback(raw)
        meta.update(pil_meta)
        return w, h, rgba, meta

    decompressed = zlib.decompress(b"".join(idat_parts))
    bpp_map = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
    rows = _unfilter_scanlines(decompressed, width, height, bpp_map[color_type])
    out = bytearray(width * height * 4)
    dst = 0

    if color_type == 6:
        for row in rows:
            n = len(row)
            out[dst : dst + n] = row
            dst += n
    elif color_type == 2:
        key_rgb: tuple[int, int, int] | None = None
        if trns and len(trns) >= 6:
            key_rgb = (trns[1], trns[3], trns[5])
        for row in rows:
            for i in range(0, len(row), 3):
                r, g, b = row[i], row[i + 1], row[i + 2]
                out[dst] = r
                out[dst + 1] = g
                out[dst + 2] = b
                out[dst + 3] = 0 if (key_rgb is not None and (r, g, b) == key_rgb) else 255
                dst += 4
    elif color_type == 0:
        key_g = trns[1] if (trns and len(trns) >= 2) else None
        for row in rows:
            for g in row:
                out[dst] = g
                out[dst + 1] = g
                out[dst + 2] = g
                out[dst + 3] = 0 if (key_g is not None and g == key_g) else 255
                dst += 4
    elif color_type == 4:
        for row in rows:
            for i in range(0, len(row), 2):
                g, a = row[i], row[i + 1]
                out[dst] = g
                out[dst + 1] = g
                out[dst + 2] = g
                out[dst + 3] = a
                dst += 4
    elif color_type == 3:
        if plte is None or len(plte) < 3 or len(plte) % 3 != 0:
            raise ValueError("Indexed PNG missing valid PLTE chunk")
        n_entries = len(plte) // 3
        for row in rows:
            for idx_val in row:
                if idx_val >= n_entries:
                    raise ValueError(f"Palette index {idx_val} out of range ({n_entries})")
                p_off = idx_val * 3
                out[dst] = plte[p_off]
                out[dst + 1] = plte[p_off + 1]
                out[dst + 2] = plte[p_off + 2]
                out[dst + 3] = trns[idx_val] if (trns and idx_val < len(trns)) else 255
                dst += 4

    return width, height, bytes(out), meta

def save_anomaly_crop_png(
    width: int,
    height: int,
    rgba_bytes: bytes,
    bbox: tuple[int, int, int, int],
    out_path: Path | str,
    pad: int = 16,
) -> Path:
    """Write a padded PNG crop around bbox=(x, y, w, h) with a 2px red border."""
    bx, by, bw, bh = bbox
    bx_clamped = max(0, min(width - 1, bx))
    by_clamped = max(0, min(height - 1, by))
    x0 = max(0, min(width - 1, bx_clamped - pad))
    y0 = max(0, min(height - 1, by_clamped - pad))
    x1 = min(width, max(x0 + 1, bx + max(1, bw) + pad))
    y1 = min(height, max(y0 + 1, by + max(1, bh) + pad))
    cw = x1 - x0
    ch = y1 - y0
    crop = bytearray(cw * ch * 4)
    for cy in range(ch):
        src_y = y0 + cy
        src_start = (src_y * width + x0) * 4
        dst_start = cy * cw * 4
        crop[dst_start : dst_start + cw * 4] = rgba_bytes[src_start : src_start + cw * 4]

    rx0 = max(0, min(cw - 1, bx - x0))
    ry0 = max(0, min(ch - 1, by - y0))
    rx1 = max(rx0, min(cw - 1, bx - x0 + max(1, bw) - 1))
    ry1 = max(ry0, min(ch - 1, by - y0 + max(1, bh) - 1))
    for thickness in (0, 1):
        top_y = min(ch - 1, ry0 + thickness)
        bot_y = max(0, ry1 - thickness)
        for cx in range(rx0, rx1 + 1):
            for py in (top_y, bot_y):
                off = (py * cw + cx) * 4
                crop[off : off + 4] = b"\xff\x30\x30\xff"
        left_x = min(cw - 1, rx0 + thickness)
        right_x = max(0, rx1 - thickness)
        for cy in range(ry0, ry1 + 1):
            for px in (left_x, right_x):
                off = (cy * cw + px) * 4
                crop[off : off + 4] = b"\xff\x30\x30\xff"

    dest = Path(out_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(encode_png_rgba(cw, ch, bytes(crop)))
    return dest


def analyze_png_luminance(
    image_source: Path | str | bytes,
    *,
    min_mean_y: float = 20.0,
    min_p95_y: float = 15.0,
    max_blank_ratio: float | None = None,
    label: str | None = None,
) -> dict[str, Any]:
    """Compute Rec. 709 luminance Y (0..255), p95_y, and single-color blank ratio."""
    errors: list[str] = []
    warnings: list[str] = []
    img_label = label or ("<bytes>" if isinstance(image_source, bytes) else str(image_source))
    report: dict[str, Any] = {
        "image": img_label,
        "width": 0,
        "height": 0,
        "mean_y": None,
        "p95_y": None,
        "min_y": None,
        "max_y": None,
        "blank_frame_ratio": None,
        "min_mean_y": min_mean_y,
        "min_p95_y": min_p95_y,
        "decoder": None,
        "passed": False,
        "warnings": warnings,
        "errors": errors,
    }
    if not _is_valid_number(min_mean_y) or min_mean_y < 0.0 or min_mean_y > 255.0:
        errors.append(f"Invalid min_mean_y={min_mean_y!r}; expected number in [0, 255].")
        return report
    if not _is_valid_number(min_p95_y) or min_p95_y < 0.0 or min_p95_y > 255.0:
        errors.append(f"Invalid min_p95_y={min_p95_y!r}; expected number in [0, 255].")
        return report
    if max_blank_ratio is not None and (
        not _is_valid_number(max_blank_ratio) or max_blank_ratio < 0.0 or max_blank_ratio > 1.0
    ):
        errors.append(f"Invalid max_blank_ratio={max_blank_ratio!r}; expected number in [0, 1].")
        return report

    if not isinstance(image_source, bytes):
        p = Path(image_source)
        if not p.is_file():
            errors.append(f"{ERR_CRUSHED_LUMINANCE} Image file not found: {img_label}")
            return report

    try:
        width, height, rgba, meta = decode_png_rgba(image_source)
    except Exception as exc:
        errors.append(f"{ERR_CRUSHED_LUMINANCE} Failed to decode PNG {img_label}: {exc}")
        return report

    n_pixels = width * height
    lum_values: list[float] = [0.0] * n_pixels
    color_counts: dict[int, int] = {}
    idx = 0
    lum_sum = 0.0
    for p_idx in range(n_pixels):
        r = rgba[idx]
        g = rgba[idx + 1]
        b = rgba[idx + 2]
        a = rgba[idx + 3]
        idx += 4
        packed = (r << 24) | (g << 16) | (b << 8) | a
        color_counts[packed] = color_counts.get(packed, 0) + 1
        if a == 255:
            y_val = 0.2126 * r + 0.7152 * g + 0.0722 * b
        elif a == 0:
            y_val = 0.0
        else:
            y_val = (0.2126 * r + 0.7152 * g + 0.0722 * b) * (a / 255.0)
        lum_values[p_idx] = y_val
        lum_sum += y_val

    mean_y = lum_sum / n_pixels
    lum_values.sort()
    pos95 = 0.95 * (n_pixels - 1)
    lo = int(math.floor(pos95))
    hi = int(math.ceil(pos95))
    frac = pos95 - lo
    p95_y = lum_values[lo] + frac * (lum_values[hi] - lum_values[lo])
    dominant_count = max(color_counts.values()) if color_counts else 0
    blank_ratio = dominant_count / n_pixels

    report["width"] = width
    report["height"] = height
    report["mean_y"] = round(mean_y, 4)
    report["p95_y"] = round(p95_y, 4)
    report["min_y"] = round(lum_values[0], 4)
    report["max_y"] = round(lum_values[-1], 4)
    report["blank_frame_ratio"] = round(blank_ratio, 6)
    report["decoder"] = meta.get("decoder", "stdlib")

    reasons: list[str] = []
    if mean_y < min_mean_y:
        reasons.append(f"mean_y={mean_y:.2f} < min_mean_y={min_mean_y:.2f}")
    if p95_y < min_p95_y:
        reasons.append(f"p95_y={p95_y:.2f} < min_p95_y={min_p95_y:.2f}")
    if reasons:
        errors.append(
            f"{ERR_CRUSHED_LUMINANCE} {img_label} ({width}x{height}): "
            f"{', '.join(reasons)} (blank_frame_ratio={blank_ratio:.4f})."
        )
    if max_blank_ratio is not None and blank_ratio > max_blank_ratio:
        errors.append(
            f"{ERR_BLANK_FRAME} {img_label}: single-color blank_frame_ratio={blank_ratio:.4f} "
            f"> max_blank_ratio={max_blank_ratio:.4f}."
        )
    elif max_blank_ratio is None and blank_ratio >= 0.999 and n_pixels >= 64 and not reasons:
        warnings.append(
            f"{img_label}: single-color frame detected (blank_frame_ratio={blank_ratio:.4f}, mean_y={mean_y:.2f})."
        )

    report["passed"] = len(errors) == 0
    return report


def evaluate_diffspot_locality(
    baseline_rgba: bytes,
    candidate_rgba: bytes,
    width: int,
    height: int,
    bboxes: Sequence[tuple[int, int, int, int]],
    *,
    resolved_selector_count: int | None = None,
    allow_outside_reflow: bool = False,
    outside_reflow_max_ratio: float = 0.005,
    pixel_diff_threshold: int = 3,
) -> dict[str, Any]:
    """Verify DiffSpot selector resolution, inside-bbox effectiveness, and outside-bbox locality."""
    errors: list[str] = []
    n_pixels = width * height
    expected_len = n_pixels * 4
    if len(baseline_rgba) != expected_len or len(candidate_rgba) != expected_len:
        raise ValueError("Baseline/candidate RGBA buffer dimensions do not match width*height*4")

    effective_count = len(bboxes) if resolved_selector_count is None else resolved_selector_count
    if effective_count < 1:
        errors.append(
            f"{ERR_UNRESOLVED_SELECTOR} Target selector resolved 0 elements in viewport."
        )

    norm_boxes: list[tuple[int, int, int, int]] = []
    for bx, by, bw, bh in bboxes:
        x0 = max(0, min(width, int(bx)))
        y0 = max(0, min(height, int(by)))
        x1 = max(x0, min(width, int(bx + bw)))
        y1 = max(y0, min(height, int(by + bh)))
        if x1 > x0 and y1 > y0:
            norm_boxes.append((x0, y0, x1, y1))

    inside_pixels = 0
    outside_pixels = 0
    inside_l1_sum = 0
    inside_changed = 0
    outside_changed = 0

    for py in range(height):
        row_base = py * width * 4
        active_x_spans = [(x0, x1) for (x0, y0, x1, y1) in norm_boxes if y0 <= py < y1]
        for px in range(width):
            off = row_base + px * 4
            l1 = (
                abs(candidate_rgba[off] - baseline_rgba[off])
                + abs(candidate_rgba[off + 1] - baseline_rgba[off + 1])
                + abs(candidate_rgba[off + 2] - baseline_rgba[off + 2])
                + abs(candidate_rgba[off + 3] - baseline_rgba[off + 3])
            )
            in_box = any(x0 <= px < x1 for (x0, x1) in active_x_spans)
            if in_box:
                inside_pixels += 1
                inside_l1_sum += l1
                if l1 > pixel_diff_threshold:
                    inside_changed += 1
            else:
                outside_pixels += 1
                if l1 > pixel_diff_threshold:
                    outside_changed += 1

    outside_ratio = outside_changed / max(1, outside_pixels)
    inside_mean_l1 = inside_l1_sum / max(1, inside_pixels)

    if norm_boxes and inside_l1_sum == 0:
        errors.append(
            f"{ERR_NO_EFFECT_MUTATION} Targeted selector bbox had inside_bbox_pixel_l1 == 0 after edit."
        )
    if not allow_outside_reflow and outside_pixels > 0 and outside_ratio > outside_reflow_max_ratio:
        errors.append(
            f"{ERR_OUTSIDE_REFLOW} outside_bbox_changed_pixel_ratio={outside_ratio:.6f} "
            f"> max={outside_reflow_max_ratio:.6f} ({outside_changed}/{outside_pixels} pixels)."
        )

    return {
        "resolved_selector_count": effective_count,
        "bbox_count": len(norm_boxes),
        "inside_pixels": inside_pixels,
        "inside_bbox_pixel_l1": inside_l1_sum,
        "inside_mean_pixel_l1": round(inside_mean_l1, 4),
        "inside_changed_pixels": inside_changed,
        "outside_pixels": outside_pixels,
        "outside_changed_pixels": outside_changed,
        "outside_bbox_changed_pixel_ratio": round(outside_ratio, 6),
        "passed": len(errors) == 0,
        "errors": errors,
    }

def _build_line_starts(text: str) -> list[int]:
    starts = [0]
    for idx, ch in enumerate(text):
        if ch == "\n":
            starts.append(idx + 1)
    return starts


def _offset_to_line(line_starts: Sequence[int], offset: int) -> int:
    lo, hi = 0, len(line_starts) - 1
    while lo <= hi:
        mid = (lo + hi) // 2
        if line_starts[mid] <= offset:
            lo = mid + 1
        else:
            hi = mid - 1
    return max(1, lo)


def _preserve_newlines_blank(span: str) -> str:
    return "".join("\n" if ch == "\n" else " " for ch in span)


def _mask_html_comments(text: str) -> str:
    return re.sub(r"<!--.*?-->", lambda m: _preserve_newlines_blank(m.group(0)), text, flags=re.DOTALL)


def _mask_css_comments(text: str) -> str:
    return re.sub(r"/\*.*?\*/", lambda m: _preserve_newlines_blank(m.group(0)), text, flags=re.DOTALL)


def _mask_js_comments(text: str) -> str:
    """Mask JS /* ... */ and // ... comments outside string and template literals."""
    out = list(text)
    n = len(text)
    i = 0
    quote: str | None = None
    while i < n:
        ch = text[i]
        if quote is not None:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            end = text.find("*/", i + 2)
            stop = n if end == -1 else end + 2
            for k in range(i, stop):
                if out[k] != "\n":
                    out[k] = " "
            i = stop
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            end = text.find("\n", i + 2)
            stop = n if end == -1 else end
            for k in range(i, stop):
                out[k] = " "
            i = stop
            continue
        i += 1
    return "".join(out)


_SAFE_SANITIZER_CALL_RE = re.compile(
    r"^(?:window\.|globalThis\.)?(?:DOMPurify\.sanitize|sanitizeHtml|sanitize_html|"
    r"sanitize|escapeHtml|escape_html|htmlEscape|html_escape|html\.escape|"
    r"encodeURIComponent|Number|parseInt|parseFloat|Boolean|Math\.[A-Za-z0-9_]+)\s*\(",
    re.DOTALL,
)
_NUMERIC_OR_BOOL_LITERAL_RE = re.compile(
    r"^(?:true|false|null|undefined|-?\d+(?:\.\d+)?(?:e[+-]?\d+)?)$", re.IGNORECASE
)
_MAP_JOIN_RE = re.compile(
    r"\.map\s*\(\s*(?:\([^)]*\)|[A-Za-z_$][A-Za-z0-9_$]*)\s*=>\s*(.*)\)\s*\.join\s*\([^)]*\)\s*$",
    re.DOTALL,
)


def _matching_delim(text: str, open_idx: int, open_ch: str, close_ch: str) -> int:
    depth = 0
    i = open_idx
    n = len(text)
    quote: str | None = None
    while i < n:
        ch = text[i]
        if quote is not None:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if quote == "`" and ch == "$" and i + 1 < n and text[i + 1] == "{":
                end_interp = _matching_delim(text, i + 1, "{", "}")
                if end_interp == -1:
                    return -1
                i = end_interp + 1
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            i += 1
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _matching_quote(text: str, open_idx: int) -> int:
    q = text[open_idx]
    i = open_idx + 1
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if q == "`" and ch == "$" and i + 1 < n and text[i + 1] == "{":
            end_interp = _matching_delim(text, i + 1, "{", "}")
            if end_interp == -1:
                return -1
            i = end_interp + 1
            continue
        if ch == q:
            return i
        i += 1
    return -1


def _extract_template_placeholders(tpl_literal: str) -> list[str]:
    placeholders: list[str] = []
    i = 1
    n = len(tpl_literal) - 1
    while i < n:
        ch = tpl_literal[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == "$" and i + 1 < n and tpl_literal[i + 1] == "{":
            end_b = _matching_delim(tpl_literal, i + 1, "{", "}")
            if end_b == -1:
                placeholders.append(tpl_literal[i + 2 : n])
                break
            placeholders.append(tpl_literal[i + 2 : end_b])
            i = end_b + 1
            continue
        i += 1
    return placeholders


def _split_top_level_char(expr: str, sep: str) -> list[str]:
    parts: list[str] = []
    start = 0
    depth_p = depth_b = depth_k = 0
    quote: str | None = None
    i = 0
    n = len(expr)
    while i < n:
        ch = expr[i]
        if quote is not None:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if quote == "`" and ch == "$" and i + 1 < n and expr[i + 1] == "{":
                end_i = _matching_delim(expr, i + 1, "{", "}")
                i = (n if end_i == -1 else end_i + 1)
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            i += 1
            continue
        if ch == "(":
            depth_p += 1
        elif ch == ")":
            depth_p = max(0, depth_p - 1)
        elif ch == "{":
            depth_b += 1
        elif ch == "}":
            depth_b = max(0, depth_b - 1)
        elif ch == "[":
            depth_k += 1
        elif ch == "]":
            depth_k = max(0, depth_k - 1)
        elif depth_p == 0 and depth_b == 0 and depth_k == 0 and ch == sep:
            if sep == "+" and (
                (i + 1 < n and expr[i + 1] in ("+", "="))
                or (i > 0 and expr[i - 1] == "+")
            ):
                i += 1
                continue
            parts.append(expr[start:i])
            start = i + 1
        i += 1
    parts.append(expr[start:])
    return parts


def _is_safe_html_expr(raw_expr: str, depth: int = 0) -> bool:
    if depth > 8:
        return False
    expr = raw_expr.strip()
    while expr.startswith("(") and _matching_delim(expr, 0, "(", ")") == len(expr) - 1:
        expr = expr[1:-1].strip()
    if not expr or _NUMERIC_OR_BOOL_LITERAL_RE.match(expr):
        return True

    m_san = _SAFE_SANITIZER_CALL_RE.match(expr)
    if m_san:
        open_p = expr.find("(", m_san.start())
        if open_p != -1 and _matching_delim(expr, open_p, "(", ")") == len(expr) - 1:
            return True

    if expr[0] in ("'", '"') and _matching_quote(expr, 0) == len(expr) - 1:
        return True

    if expr[0] == "`" and _matching_quote(expr, 0) == len(expr) - 1:
        placeholders = _extract_template_placeholders(expr)
        if not placeholders:
            return True
        return all(_is_safe_interpolated_value(ph, depth + 1) for ph in placeholders)

    q_parts = _split_top_level_char(expr, "?")
    if len(q_parts) == 2:
        c_parts = _split_top_level_char(q_parts[1], ":")
        if len(c_parts) == 2:
            return _is_safe_html_expr(c_parts[0], depth + 1) and _is_safe_html_expr(
                c_parts[1], depth + 1
            )

    plus_parts = [p.strip() for p in _split_top_level_char(expr, "+") if p.strip()]
    if len(plus_parts) > 1:
        return all(_is_safe_html_expr(p, depth + 1) for p in plus_parts)

    m_map = _MAP_JOIN_RE.search(expr)
    if m_map:
        body = m_map.group(1).strip()
        if body.startswith("{") and body.endswith("}"):
            m_ret = re.search(r"\breturn\s+(.+?);?\s*$", body[1:-1].strip(), re.DOTALL)
            if m_ret:
                return _is_safe_html_expr(m_ret.group(1), depth + 1)
            return False
        return _is_safe_html_expr(body, depth + 1)

    return False


def _is_safe_interpolated_value(ph_expr: str, depth: int = 0) -> bool:
    expr = ph_expr.strip()
    if not expr or _NUMERIC_OR_BOOL_LITERAL_RE.match(expr):
        return True
    or_parts = expr.split("||")
    if len(or_parts) == 2 and or_parts[1].strip() in ("''", '""', "``", "0"):
        return _is_safe_html_expr(or_parts[0], depth + 1)
    null_parts = expr.split("??")
    if len(null_parts) == 2 and null_parts[1].strip() in ("''", '""', "``", "0"):
        return _is_safe_html_expr(null_parts[0], depth + 1)
    return _is_safe_html_expr(expr, depth + 1)


def _extract_js_rhs(code: str, start_idx: int) -> str:
    n = len(code)
    i = start_idx
    depth_p = depth_b = depth_k = 0
    quote: str | None = None
    while i < n:
        ch = code[i]
        if quote is not None:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if quote == "`" and ch == "$" and i + 1 < n and code[i + 1] == "{":
                end_i = _matching_delim(code, i + 1, "{", "}")
                i = n if end_i == -1 else end_i + 1
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            i += 1
            continue
        if ch == "(":
            depth_p += 1
        elif ch == ")":
            if depth_p == 0:
                break
            depth_p -= 1
        elif ch == "{":
            depth_b += 1
        elif ch == "}":
            if depth_b == 0:
                break
            depth_b -= 1
        elif ch == "[":
            depth_k += 1
        elif ch == "]":
            if depth_k == 0:
                break
            depth_k -= 1
        elif depth_p == 0 and depth_b == 0 and depth_k == 0:
            if ch == ";":
                break
            if ch == "\n":
                prev_s = code[start_idx:i].rstrip()
                next_s = code[i + 1 :].lstrip()
                if prev_s and not prev_s.endswith(("+", "?", ":", "=", "(", "&&", "||", "??")) and not next_s.startswith(("+ ", "+", "?", ":", ".")):
                    break
        i += 1
    return code[start_idx:i].strip()

_INNER_HTML_ASSIGN_RE = re.compile(
    r"\.(innerHTML|outerHTML)\s*(\+?=)(?!=)"
)
_INSERT_ADJ_HTML_RE = re.compile(r"\.insertAdjacentHTML\s*\(")
_DOC_WRITE_RE = re.compile(r"\bdocument\.(?:write|writeln)\s*\(")
_DANGEROUS_JSX_RE = re.compile(r"\bdangerouslySetInnerHTML\s*=\s*\{")
_VUE_VHTML_RE = re.compile(r"\bv-html\s*=\s*(['\"])(.*?)\1", re.DOTALL)
_SVELTE_HTML_RE = re.compile(r"\{@html\s+(.+?)\}", re.DOTALL)
_SCRIPT_BLOCK_RE = re.compile(
    r"<script\b[^>]*>(.*?)</script\s*>", re.IGNORECASE | re.DOTALL
)
_STYLE_BLOCK_RE = re.compile(
    r"<style\b[^>]*>(.*?)</style\s*>", re.IGNORECASE | re.DOTALL
)
_INLINE_HANDLER_RE = re.compile(
    r"\bon[a-zA-Z]+\s*=\s*(['\"])(.*?)\1", re.DOTALL
)


def _scan_js_dom_sinks(
    js_code: str,
    base_offset: int,
    line_starts: Sequence[int],
    file_label: str,
    findings: list[dict[str, Any]],
) -> None:
    masked = _mask_js_comments(js_code)
    for m in _INNER_HTML_ASSIGN_RE.finditer(masked):
        rhs = _extract_js_rhs(masked, m.end())
        if not _is_safe_html_expr(rhs):
            line = _offset_to_line(line_starts, base_offset + m.start())
            findings.append(
                {
                    "code": ERR_UNESCAPED_DOM,
                    "file": file_label,
                    "line": line,
                    "message": (
                        f"{ERR_UNESCAPED_DOM} {file_label}:{line}: unescaped assignment to "
                        f".{m.group(1)} without HTML sanitization ({rhs[:80]})."
                    ),
                }
            )

    for m in _INSERT_ADJ_HTML_RE.finditer(masked):
        open_p = masked.find("(", m.start())
        close_p = _matching_delim(masked, open_p, "(", ")") if open_p != -1 else -1
        if close_p != -1:
            args = _split_top_level_char(masked[open_p + 1 : close_p], ",")
            if len(args) >= 2 and not _is_safe_html_expr(args[1]):
                line = _offset_to_line(line_starts, base_offset + m.start())
                findings.append(
                    {
                        "code": ERR_UNESCAPED_DOM,
                        "file": file_label,
                        "line": line,
                        "message": (
                            f"{ERR_UNESCAPED_DOM} {file_label}:{line}: unescaped HTML passed "
                            f"to insertAdjacentHTML ({args[1].strip()[:80]})."
                        ),
                    }
                )

    for m in _DOC_WRITE_RE.finditer(masked):
        open_p = masked.find("(", m.start())
        close_p = _matching_delim(masked, open_p, "(", ")") if open_p != -1 else -1
        if close_p != -1:
            args = _split_top_level_char(masked[open_p + 1 : close_p], ",")
            if any(not _is_safe_html_expr(arg) for arg in args):
                line = _offset_to_line(line_starts, base_offset + m.start())
                findings.append(
                    {
                        "code": ERR_UNESCAPED_DOM,
                        "file": file_label,
                        "line": line,
                        "message": (
                            f"{ERR_UNESCAPED_DOM} {file_label}:{line}: unescaped HTML passed "
                            f"to document.write ({masked[open_p + 1 : close_p].strip()[:80]})."
                        ),
                    }
                )

    for m in _DANGEROUS_JSX_RE.finditer(masked):
        open_b = masked.find("{", m.start())
        close_b = _matching_delim(masked, open_b, "{", "}") if open_b != -1 else -1
        if close_b != -1:
            inner = masked[open_b + 1 : close_b].strip()
            if inner.startswith("{") and inner.endswith("}"):
                inner = inner[1:-1].strip()
            m_html = re.search(r"__html\s*:\s*(.+)$", inner, re.DOTALL)
            html_expr = m_html.group(1).strip().rstrip(",") if m_html else inner
            if not _is_safe_html_expr(html_expr):
                line = _offset_to_line(line_starts, base_offset + m.start())
                findings.append(
                    {
                        "code": ERR_UNESCAPED_DOM,
                        "file": file_label,
                        "line": line,
                        "message": (
                            f"{ERR_UNESCAPED_DOM} {file_label}:{line}: dangerouslySetInnerHTML "
                            f"lacks sanitizer wrapper ({html_expr[:80]})."
                        ),
                    }
                )


def _check_unescaped_dom_sinks(
    raw_text: str,
    ext: str,
    file_label: str,
    line_starts: Sequence[int],
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    clean_html = _mask_html_comments(raw_text)

    if ext in (".html", ".htm", ".svg"):
        for m in _SCRIPT_BLOCK_RE.finditer(clean_html):
            _scan_js_dom_sinks(m.group(1), m.start(1), line_starts, file_label, findings)
        for m in _INLINE_HANDLER_RE.finditer(clean_html):
            _scan_js_dom_sinks(m.group(2), m.start(2), line_starts, file_label, findings)
    elif ext in (".jsx", ".tsx", ".js", ".ts", ".mjs", ".cjs"):
        _scan_js_dom_sinks(raw_text, 0, line_starts, file_label, findings)
    elif ext in (".vue", ".svelte"):
        for m in _SCRIPT_BLOCK_RE.finditer(clean_html):
            _scan_js_dom_sinks(m.group(1), m.start(1), line_starts, file_label, findings)
        for m in _VUE_VHTML_RE.finditer(clean_html):
            if not _is_safe_html_expr(m.group(2)):
                line = _offset_to_line(line_starts, m.start())
                findings.append(
                    {
                        "code": ERR_UNESCAPED_DOM,
                        "file": file_label,
                        "line": line,
                        "message": f"{ERR_UNESCAPED_DOM} {file_label}:{line}: unescaped v-html directive ({m.group(2)[:60]}).",
                    }
                )
        for m in _SVELTE_HTML_RE.finditer(clean_html):
            if not _is_safe_html_expr(m.group(1)):
                line = _offset_to_line(line_starts, m.start())
                findings.append(
                    {
                        "code": ERR_UNESCAPED_DOM,
                        "file": file_label,
                        "line": line,
                        "message": f"{ERR_UNESCAPED_DOM} {file_label}:{line}: unescaped {{@html}} tag ({m.group(1)[:60]}).",
                    }
                )
    return findings


def _camel_to_kebab(name: str) -> str:
    return re.sub(r"([a-z0-9])([A-Z])", r"\1-\2", name).lower()


def _parse_css_decls(block_body: str) -> dict[str, str]:
    decls: dict[str, str] = {}
    for item in _split_top_level_char(block_body, ";"):
        if ":" not in item:
            continue
        prop, val = item.split(":", 1)
        p_clean = prop.strip().lower()
        v_clean = val.strip()
        if p_clean and v_clean:
            decls[p_clean] = v_clean
    return decls


_JSX_UNITLESS_NON_PX = frozenset(
    {"opacity", "z-index", "flex", "flex-grow", "flex-shrink", "line-height", "font-weight", "order", "zoom", "scale"}
)


def _parse_jsx_style_decls(jsx_inner: str) -> dict[str, str]:
    body = jsx_inner.strip()
    if body.startswith("{") and body.endswith("}"):
        body = body[1:-1].strip()
    decls: dict[str, str] = {}
    for entry in _split_top_level_char(body, ","):
        if ":" not in entry:
            continue
        raw_k, raw_v = entry.split(":", 1)
        k = _camel_to_kebab(raw_k.strip().strip("'\""))
        v = raw_v.strip()
        if (v.startswith("'") and v.endswith("'")) or (v.startswith('"') and v.endswith('"')):
            decls[k] = v[1:-1].strip()
        elif re.match(r"^-?\d+(?:\.\d+)?$", v):
            decls[k] = v if k in _JSX_UNITLESS_NON_PX else f"{v}px"
        else:
            decls[k] = v
    return decls


def _parse_css_rules(
    css_text: str,
    base_offset: int,
    line_starts: Sequence[int],
    media_cond: str | None = None,
) -> list[dict[str, Any]]:
    cleaned = _mask_css_comments(css_text)
    rules: list[dict[str, Any]] = []
    i = 0
    n = len(cleaned)
    while i < n:
        brace_open = cleaned.find("{", i)
        if brace_open == -1:
            break
        header_raw = cleaned[i:brace_open]
        semi_idx = header_raw.rfind(";")
        if semi_idx != -1:
            rule_start = i + semi_idx + 1
            header = cleaned[rule_start:brace_open].strip()
        else:
            rule_start = i
            header = header_raw.strip()
        brace_close = _matching_delim(cleaned, brace_open, "{", "}")
        if brace_close == -1:
            break
        body = cleaned[brace_open + 1 : brace_close]
        h_low = header.lower()
        if h_low.startswith("@media"):
            cond = header[6:].strip()
            combined_media = f"{media_cond} and {cond}" if media_cond else cond
            rules.extend(
                _parse_css_rules(body, base_offset + brace_open + 1, line_starts, combined_media)
            )
        elif h_low.startswith(("@supports", "@layer", "@container")):
            cond = header if h_low.startswith("@container") else media_cond
            rules.extend(
                _parse_css_rules(body, base_offset + brace_open + 1, line_starts, cond)
            )
        elif h_low.startswith(("@keyframes", "@-webkit-keyframes", "@font-face", "@page")):
            pass
        elif header:
            decls = _parse_css_decls(body)
            if decls:
                rules.append(
                    {
                        "selector": " ".join(header.split()),
                        "decls": decls,
                        "media": media_cond,
                        "line": _offset_to_line(line_starts, base_offset + rule_start),
                    }
                )
        i = brace_close + 1
    return rules


def _css_len_to_px(val: str) -> float | None:
    m = re.match(r"^\s*(-?\d+(?:\.\d+)?)\s*(px|rem|em)\s*(?:!important)?\s*$", val, re.IGNORECASE)
    if not m:
        return None
    num = float(m.group(1))
    unit = m.group(2).lower()
    return num if unit == "px" else num * 16.0


def _bare_px_value(val: str) -> float | None:
    m = re.match(r"^\s*(-?\d+(?:\.\d+)?)\s*px\s*(?:!important)?\s*$", val, re.IGNORECASE)
    return float(m.group(1)) if m else None


def _media_applies_at_390(media_cond: str | None) -> bool:
    if not media_cond:
        return True
    low = media_cond.lower()
    if low.startswith("@container"):
        return False
    for m_min in re.finditer(r"min-width\s*:\s*([0-9.]+\s*(?:px|rem|em))", low):
        px = _css_len_to_px(m_min.group(1))
        if px is not None and px > 390.0:
            return False
    for m_w in re.finditer(r"width\s*>\s*=\s*([0-9.]+\s*(?:px|rem|em))", low):
        px = _css_len_to_px(m_w.group(1))
        if px is not None and px > 390.0:
            return False
    for m_max in re.finditer(r"max-width\s*:\s*([0-9.]+\s*(?:px|rem|em))", low):
        px = _css_len_to_px(m_max.group(1))
        if px is not None and px < 390.0:
            return False
    return True


def _media_is_mobile_override(media_cond: str | None) -> bool:
    if not media_cond:
        return False
    low = media_cond.lower()
    if "max-width" in low or "width <" in low or "width<" in low:
        return _media_applies_at_390(media_cond)
    return False

def _selector_keys(selector: str) -> set[str]:
    keys: set[str] = set()
    for part in selector.split(","):
        s = " ".join(part.strip().split())
        if not s:
            continue
        keys.add(s)
        tail = re.split(r"[\s>+~]+", s)[-1]
        tail_clean = re.sub(r":+[A-Za-z0-9_-]+(?:\([^)]*\))?", "", tail).strip()
        if tail_clean:
            keys.add(tail_clean)
            for tok in re.findall(r"[.#][A-Za-z0-9_-]+|^[A-Za-z][A-Za-z0-9_-]*", tail_clean):
                keys.add(tok)
    return keys


def _is_responsive_max_w(val: str, mobile_px: float = 390.0) -> bool:
    low = val.strip().lower()
    if any(u in low for u in ("%", "vw", "dvw", "svw", "lvw", "vmin")):
        return True
    if low.startswith(("min(", "clamp(", "fit-content")):
        return True
    px = _css_len_to_px(low)
    return px is not None and px <= mobile_px


def _rule_is_responsive_override(decls: dict[str, str], for_min_width: bool) -> bool:
    if for_min_width:
        mw = decls.get("min-width", "").strip().lower()
        if mw in ("0", "0px", "auto", "initial", "unset") or _is_responsive_max_w(mw):
            return True
        return False
    w = decls.get("width", "").strip().lower()
    if w in ("auto", "initial", "unset") or _is_responsive_max_w(w):
        return True
    if "max-width" in decls and _is_responsive_max_w(decls["max-width"]):
        return True
    if "flex" in decls:
        fl = decls["flex"].strip().lower()
        if fl in ("auto", "1", "initial") or "%" in fl:
            return True
    return False


def _extract_fixed_overflow_px(decls: dict[str, str], threshold_px: float) -> tuple[str, float] | None:
    if "min-width" in decls:
        px = _bare_px_value(decls["min-width"])
        if px is not None and px > threshold_px:
            return ("min-width", px)
    if "width" in decls:
        px = _bare_px_value(decls["width"])
        if px is not None and px > threshold_px:
            if not ("max-width" in decls and _is_responsive_max_w(decls["max-width"])):
                return ("width", px)
    if "flex" in decls:
        m_fl = re.match(
            r"^\s*\d+(?:\.\d+)?\s+0(?:\.0+)?\s+(\d+(?:\.\d+)?)px\s*(?:!important)?\s*$",
            decls["flex"],
            re.IGNORECASE,
        )
        if m_fl:
            px = float(m_fl.group(1))
            if px > threshold_px and not ("max-width" in decls and _is_responsive_max_w(decls["max-width"])):
                return ("flex-basis", px)
    return None


_TAG_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9:._-]*")
_ATTR_NAME_RE = re.compile(r"^[A-Za-z_:][A-Za-z0-9_.:-]*")


def _parse_tag_attributes(attr_src: str) -> tuple[dict[str, str], dict[str, str]]:
    attrs: dict[str, str] = {}
    jsx_style: dict[str, str] = {}
    i = 0
    n = len(attr_src)
    while i < n:
        while i < n and attr_src[i].isspace():
            i += 1
        if i >= n or attr_src[i] in ("/", ">"):
            break
        if attr_src[i] == "{":
            end_b = _matching_delim(attr_src, i, "{", "}")
            i = n if end_b == -1 else end_b + 1
            continue
        m_name = _ATTR_NAME_RE.match(attr_src[i:])
        if not m_name:
            i += 1
            continue
        name = m_name.group(0)
        i += len(name)
        while i < n and attr_src[i].isspace():
            i += 1
        if i < n and attr_src[i] == "=":
            i += 1
            while i < n and attr_src[i].isspace():
                i += 1
            if i < n and attr_src[i] in ("'", '"'):
                end_q = _matching_quote(attr_src, i)
                if end_q == -1:
                    val = attr_src[i + 1 :]
                    i = n
                else:
                    val = attr_src[i + 1 : end_q]
                    i = end_q + 1
                attrs[name] = val
            elif i < n and attr_src[i] == "{":
                end_b = _matching_delim(attr_src, i, "{", "}")
                raw_expr = attr_src[i + 1 : n if end_b == -1 else end_b].strip()
                i = n if end_b == -1 else end_b + 1
                attrs[name] = f"{{{raw_expr}}}"
                if name == "style":
                    jsx_style = _parse_jsx_style_decls(raw_expr)
                elif re.match(r"^['\"].*['\"]$", raw_expr):
                    attrs[name] = raw_expr[1:-1]
                elif re.match(r"^-?\d+(?:\.\d+)?$", raw_expr):
                    attrs[name] = raw_expr
            else:
                start_v = i
                while i < n and not attr_src[i].isspace() and attr_src[i] not in (">", "/"):
                    i += 1
                attrs[name] = attr_src[start_v:i]
        else:
            attrs[name] = ""
    return attrs, jsx_style


def _scan_markup_tokens(raw_text: str, line_starts: Sequence[int]) -> list[dict[str, Any]]:
    text = _mask_html_comments(raw_text)
    tokens: list[dict[str, Any]] = []
    i = 0
    n = len(text)
    while i < n:
        lt = text.find("<", i)
        if lt == -1:
            if i < n:
                tokens.append({"kind": "text", "text": text[i:], "line": _offset_to_line(line_starts, i)})
            break
        if lt > i:
            tokens.append({"kind": "text", "text": text[i:lt], "line": _offset_to_line(line_starts, i)})
        if lt + 1 >= n:
            break
        nxt = text[lt + 1]
        if nxt in ("!", "?"):
            gt = text.find(">", lt + 2)
            i = n if gt == -1 else gt + 1
            continue
        is_close = nxt == "/"
        name_pos = lt + 2 if is_close else lt + 1
        m_tag = _TAG_NAME_RE.match(text[name_pos:])
        if not m_tag:
            i = lt + 1
            continue
        tag_raw = m_tag.group(0)
        tag_low = tag_raw.lower()
        scan_pos = name_pos + len(tag_raw)
        quote: str | None = None
        brace_depth = 0
        gt_pos = -1
        j = scan_pos
        while j < n:
            ch = text[j]
            if quote is not None:
                if ch == "\\" and j + 1 < n:
                    j += 2
                    continue
                if ch == quote:
                    quote = None
                j += 1
                continue
            if ch in ("'", '"', "`"):
                quote = ch
            elif ch == "{":
                brace_depth += 1
            elif ch == "}":
                brace_depth = max(0, brace_depth - 1)
            elif ch == ">" and brace_depth == 0:
                gt_pos = j
                break
            j += 1
        if gt_pos == -1:
            break
        attr_chunk = text[scan_pos:gt_pos]
        self_closing = (not is_close) and attr_chunk.rstrip().endswith("/")
        if self_closing:
            attr_chunk = attr_chunk.rstrip()[:-1]
        line = _offset_to_line(line_starts, lt)
        if is_close:
            tokens.append({"kind": "close", "tag": tag_low, "raw_tag": tag_raw, "line": line})
            i = gt_pos + 1
            continue

        attrs, jsx_style = _parse_tag_attributes(attr_chunk)
        tokens.append(
            {
                "kind": "open",
                "tag": tag_low,
                "raw_tag": tag_raw,
                "attrs": attrs,
                "jsx_style": jsx_style,
                "self_closing": self_closing,
                "line": line,
            }
        )
        i = gt_pos + 1
        if not self_closing and tag_low in ("script", "style"):
            m_end = re.search(rf"</{tag_low}\s*>", text[i:], re.IGNORECASE)
            if m_end:
                close_line = _offset_to_line(line_starts, i + m_end.start())
                tokens.append({"kind": "close", "tag": tag_low, "raw_tag": tag_raw, "line": close_line})
                i = i + m_end.end()
            else:
                break
    return tokens


Affine2D = tuple[float, float, float, float, float, float]
_IDENTITY_AFFINE: Affine2D = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def _affine_mul(m1: Affine2D, m2: Affine2D) -> Affine2D:
    a1, b1, c1, d1, e1, f1 = m1
    a2, b2, c2, d2, e2, f2 = m2
    return (
        a1 * a2 + c1 * b2,
        b1 * a2 + d1 * b2,
        a1 * c2 + c1 * d2,
        b1 * c2 + d1 * d2,
        a1 * e2 + c1 * f2 + e1,
        b1 * e2 + d1 * f2 + f1,
    )


def _affine_apply(m: Affine2D, x: float, y: float) -> tuple[float, float]:
    a, b, c, d, e, f = m
    return (a * x + c * y + e, b * x + d * y + f)


def _parse_svg_transform(transform_str: str) -> Affine2D:
    cur = _IDENTITY_AFFINE
    for m in re.finditer(r"([A-Za-z]+)\s*\(([^)]*)\)", transform_str):
        fn = m.group(1).lower()
        nums = [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?(?:e[+-]?\d+)?", m.group(2))]
        if fn == "translate" and len(nums) >= 1:
            tx = nums[0]
            ty = nums[1] if len(nums) >= 2 else 0.0
            cur = _affine_mul(cur, (1.0, 0.0, 0.0, 1.0, tx, ty))
        elif fn == "scale" and len(nums) >= 1:
            sx = nums[0]
            sy = nums[1] if len(nums) >= 2 else sx
            cur = _affine_mul(cur, (sx, 0.0, 0.0, sy, 0.0, 0.0))
        elif fn == "rotate" and len(nums) >= 1:
            rad = math.radians(nums[0])
            cs, sn = math.cos(rad), math.sin(rad)
            if len(nums) >= 3:
                cx, cy = nums[1], nums[2]
                cur = _affine_mul(cur, (1.0, 0.0, 0.0, 1.0, cx, cy))
                cur = _affine_mul(cur, (cs, sn, -sn, cs, 0.0, 0.0))
                cur = _affine_mul(cur, (1.0, 0.0, 0.0, 1.0, -cx, -cy))
            else:
                cur = _affine_mul(cur, (cs, sn, -sn, cs, 0.0, 0.0))
        elif fn == "matrix" and len(nums) >= 6:
            cur = _affine_mul(cur, (nums[0], nums[1], nums[2], nums[3], nums[4], nums[5]))
    return cur

_HTML_VOID_TAGS = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
)
_SVG_HIDDEN_CONTAINERS = frozenset(
    {"defs", "clippath", "mask", "symbol", "pattern", "marker", "metadata", "title", "desc"}
)
_INTERACTIVE_TAGS = frozenset({"button", "a", "input", "select", "textarea"})
_INTERACTIVE_ROLES = frozenset({"button", "link", "checkbox", "radio", "switch", "tab", "menuitem"})
_FLOW_BOX_TAGS = frozenset(
    {"div", "section", "main", "table", "canvas", "iframe", "img", "article", "aside", "header", "footer", "form", "nav", "ul", "ol", "p"}
)
_PSEUDO_ELEMENT_RE = re.compile(r"::?(?:before|after|marker|placeholder|backdrop|selection)\b", re.IGNORECASE)


def _selector_targets_interactive_directly(selector: str) -> bool:
    for raw_part in selector.split(","):
        part = raw_part.strip()
        if not part or _PSEUDO_ELEMENT_RE.search(part):
            continue
        if re.search(r"input\s*\[\s*type\s*=\s*['\"]?hidden['\"]?\s*\]", part, re.IGNORECASE):
            continue
        tail = re.split(r"[\s>+~]+", part)[-1]
        tail_no_pseudo = re.sub(r":+[A-Za-z0-9_-]+(?:\([^)]*\))?", "", tail).strip().lower()
        m_tag = re.match(r"^([a-z][a-z0-9_-]*)", tail_no_pseudo)
        if m_tag and m_tag.group(1) in _INTERACTIVE_TAGS:
            return True
        if re.search(
            r"\[\s*role\s*=\s*['\"]?(?:button|link|checkbox|radio|switch|tab|menuitem)['\"]?\s*\]",
            tail,
            re.IGNORECASE,
        ):
            return True
        if re.search(
            r"\[\s*type\s*=\s*['\"]?(?:button|submit|reset)['\"]?\s*\]",
            tail,
            re.IGNORECASE,
        ):
            return True
    return False


def _undersized_dim_check(
    decls: dict[str, str], min_touch_px: float
) -> list[tuple[str, float]]:
    disp = decls.get("display", "").strip().lower()
    if disp == "none":
        return []
    violations: list[tuple[str, float]] = []
    for axis, main_k, min_k, max_k in (
        ("width", "width", "min-width", "max-width"),
        ("height", "height", "min-height", "max-height"),
    ):
        eff: float | None = None
        if main_k in decls:
            eff = _css_len_to_px(decls[main_k])
        if min_k in decls:
            min_v = _css_len_to_px(decls[min_k])
            if min_v is not None and (eff is None or min_v > eff):
                eff = min_v
        if max_k in decls:
            max_v = _css_len_to_px(decls[max_k])
            if max_v is not None and (eff is None or max_v < eff):
                eff = max_v
        if eff is not None and 0.0 <= eff < min_touch_px:
            violations.append((axis, eff))
    return violations


def _svg_len_val(
    attrs: dict[str, str],
    decls: dict[str, str],
    attr_names: Sequence[str],
    css_name: str | None = None,
    ref_span: float | None = None,
) -> float | None:
    raw: str | None = None
    for aname in attr_names:
        if aname in attrs and attrs[aname].strip():
            raw = attrs[aname].strip()
            break
    if raw is None and css_name and css_name in decls:
        raw = decls[css_name].strip()
    if not raw:
        return None
    first_tok = re.split(r"[\s,]+", raw)[0]
    m = re.match(r"^(-?\d+(?:\.\d+)?)(px|%|pt|em|rem)?$", first_tok, re.IGNORECASE)
    if not m:
        return None
    val = float(m.group(1))
    unit = (m.group(2) or "").lower()
    if unit == "%":
        return (val * 0.01 * ref_span) if ref_span is not None else None
    if unit == "pt":
        return val * (4.0 / 3.0)
    if unit in ("em", "rem"):
        return val * 14.0
    return val


def audit_static_ui_file(
    file_path: Path,
    *,
    mobile_overflow_px: float = 420.0,
    min_touch_px: float = 24.0,
    external_css_rules: Sequence[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Run zero-dependency static HTML/JSX/SVG/CSS checks on a single file."""
    raw_text = file_path.read_text(encoding="utf-8-sig", errors="replace")
    ext = file_path.suffix.lower()
    file_label = str(file_path)
    line_starts = _build_line_starts(raw_text)
    findings: list[dict[str, Any]] = []

    findings.extend(_check_unescaped_dom_sinks(raw_text, ext, file_label, line_starts))

    local_css_rules: list[dict[str, Any]] = []
    if ext == ".css":
        local_css_rules.extend(_parse_css_rules(raw_text, 0, line_starts))
    elif ext in (".html", ".htm", ".vue", ".svelte", ".svg"):
        clean_html = _mask_html_comments(raw_text)
        for m_st in _STYLE_BLOCK_RE.finditer(clean_html):
            local_css_rules.extend(
                _parse_css_rules(m_st.group(1), m_st.start(1), line_starts)
            )

    all_css_rules: list[dict[str, Any]] = list(external_css_rules or []) + local_css_rules

    mobile_override_keys_width: set[str] = set()
    mobile_override_keys_min_w: set[str] = set()
    unconditional_resp_keys_width: set[str] = set()
    for rule in all_css_rules:
        r_keys = _selector_keys(rule["selector"])
        if _media_is_mobile_override(rule["media"]):
            if _rule_is_responsive_override(rule["decls"], for_min_width=False):
                mobile_override_keys_width.update(r_keys)
            if _rule_is_responsive_override(rule["decls"], for_min_width=True):
                mobile_override_keys_min_w.update(r_keys)
        elif rule["media"] is None:
            if _rule_is_responsive_override(rule["decls"], for_min_width=False):
                unconditional_resp_keys_width.update(r_keys)

    reported_rule_touch_lines: set[int] = set()
    for rule in local_css_rules:
        if not _media_applies_at_390(rule["media"]):
            continue
        sel = rule["selector"]
        decls = rule["decls"]
        r_keys = _selector_keys(sel)
        ov = _extract_fixed_overflow_px(decls, mobile_overflow_px)
        if ov is not None:
            prop_name, px_val = ov
            is_min = prop_name == "min-width"
            covered = bool(
                r_keys & (mobile_override_keys_min_w if is_min else (mobile_override_keys_width | unconditional_resp_keys_width))
            )
            if not covered:
                findings.append(
                    {
                        "code": ERR_MOBILE_OVERFLOW,
                        "file": file_label,
                        "line": rule["line"],
                        "message": (
                            f"{ERR_MOBILE_OVERFLOW} {file_label}:{rule['line']}: selector '{sel}' "
                            f"sets fixed {prop_name}: {px_val:g}px (> {mobile_overflow_px:g}px) "
                            f"without responsive max-width or @media mobile override."
                        ),
                    }
                )
        if _selector_targets_interactive_directly(sel):
            rule_touch_dims = _undersized_dim_check(decls, min_touch_px)
            if rule_touch_dims:
                reported_rule_touch_lines.add(rule["line"])
                dims_desc = ", ".join(f"{ax}={dpx:g}px" for ax, dpx in rule_touch_dims)
                findings.append(
                    {
                        "code": ERR_TOUCH_TARGET,
                        "file": file_label,
                        "line": rule["line"],
                        "message": (
                            f"{ERR_TOUCH_TARGET} {file_label}:{rule['line']}: interactive selector "
                            f"'{sel}' sets {dims_desc} (< {min_touch_px:g}px)."
                        ),
                    }
                )

    if ext in (".css", ".js", ".ts", ".mjs", ".cjs"):
        return findings

    tokens = _scan_markup_tokens(raw_text, line_starts)
    table_stack: list[dict[str, Any]] = []
    svg_stack: list[dict[str, Any]] = []

    for tok in tokens:
        kind = tok["kind"]
        if kind == "open":
            tag = tok["tag"]
            attrs: dict[str, str] = tok["attrs"]
            inline_decls: dict[str, str] = {}
            if "style" in attrs and not tok["jsx_style"]:
                inline_decls.update(_parse_css_decls(attrs["style"]))
            if tok["jsx_style"]:
                inline_decls.update(tok["jsx_style"])
            is_void = tok["self_closing"] or (tag in _HTML_VOID_TAGS and not svg_stack)
            role_val = attrs.get("role", "").strip().lower()

            if tag == "table":
                if not is_void:
                    table_stack.append({"line": tok["line"], "role": role_val, "has_th": False})
                elif role_val not in ("presentation", "none"):
                    findings.append(
                        {
                            "code": ERR_MISSING_TH,
                            "file": file_label,
                            "line": tok["line"],
                            "message": f"{ERR_MISSING_TH} {file_label}:{tok['line']}: <table> lacks semantic <th> header cells.",
                        }
                    )
            elif table_stack and (tag == "th" or role_val in ("columnheader", "rowheader")):
                table_stack[-1]["has_th"] = True

            cls_raw = attrs.get("class") or attrs.get("className") or ""
            cls_tokens = [f".{c}" for c in cls_raw.split() if c and not c.startswith("{")]
            id_raw = attrs.get("id", "").strip()
            elem_keys: set[str] = {tag, *cls_tokens}
            if id_raw and not id_raw.startswith("{"):
                elem_keys.add(f"#{id_raw}")

            if not svg_stack and tag in _FLOW_BOX_TAGS:
                elem_decls = dict(inline_decls)
                if "width" not in elem_decls and "width" in attrs:
                    w_attr = attrs["width"].strip()
                    if re.match(r"^\d+(?:\.\d+)?(?:px)?$", w_attr, re.IGNORECASE):
                        num_w = float(re.sub(r"px$", "", w_attr, flags=re.IGNORECASE))
                        elem_decls["width"] = f"{num_w}px"
                ov_el = _extract_fixed_overflow_px(elem_decls, mobile_overflow_px)
                if ov_el is not None:
                    p_name, px_v = ov_el
                    has_inline_style = p_name in inline_decls
                    css_rescued = (not has_inline_style) and bool(
                        elem_keys & (mobile_override_keys_width | unconditional_resp_keys_width)
                    )
                    if not css_rescued:
                        findings.append(
                            {
                                "code": ERR_MOBILE_OVERFLOW,
                                "file": file_label,
                                "line": tok["line"],
                                "message": (
                                    f"{ERR_MOBILE_OVERFLOW} {file_label}:{tok['line']}: <{tag}> sets "
                                    f"fixed {p_name}={px_v:g}px (> {mobile_overflow_px:g}px) without responsive max-width."
                                ),
                            }
                        )

            input_type = attrs.get("type", "").strip().lower()
            is_hidden_el = (
                "hidden" in attrs
                or attrs.get("aria-hidden", "").strip().lower() == "true"
                or (tag == "input" and input_type == "hidden")
            )
            is_interactive = (not svg_stack) and (not is_hidden_el) and (
                tag in _INTERACTIVE_TAGS or role_val in _INTERACTIVE_ROLES
            )
            if is_interactive:
                merged_touch_decls: dict[str, str] = {}
                matched_only_reported_rule = True
                saw_unreported_source = False
                for rule in all_css_rules:
                    if not _media_applies_at_390(rule["media"]) or _PSEUDO_ELEMENT_RE.search(rule["selector"]):
                        continue
                    if elem_keys & _selector_keys(rule["selector"]):
                        merged_touch_decls.update(rule["decls"])
                        if rule.get("line") not in reported_rule_touch_lines:
                            matched_only_reported_rule = False
                            saw_unreported_source = True
                for dim_attr in ("width", "height"):
                    if dim_attr in attrs and re.match(r"^\d+(?:\.\d+)?(?:px)?$", attrs[dim_attr].strip(), re.IGNORECASE):
                        v_num = float(re.sub(r"px$", "", attrs[dim_attr].strip(), flags=re.IGNORECASE))
                        merged_touch_decls[dim_attr] = f"{v_num}px"
                        saw_unreported_source = True
                if inline_decls:
                    merged_touch_decls.update(inline_decls)
                    saw_unreported_source = True
                if saw_unreported_source or not matched_only_reported_rule:
                    el_touch_dims = _undersized_dim_check(merged_touch_decls, min_touch_px)
                    if el_touch_dims:
                        dims_desc = ", ".join(f"{ax}={dpx:g}px" for ax, dpx in el_touch_dims)
                        findings.append(
                            {
                                "code": ERR_TOUCH_TARGET,
                                "file": file_label,
                                "line": tok["line"],
                                "message": (
                                    f"{ERR_TOUCH_TARGET} {file_label}:{tok['line']}: <{tag}> has "
                                    f"explicit {dims_desc} (< {min_touch_px:g}px minimum touch target)."
                                ),
                            }
                        )

            if tag == "svg":
                vb_nums = [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", attrs.get("viewBox", ""))]
                vb_w = vb_nums[2] if len(vb_nums) == 4 else _svg_len_val(attrs, inline_decls, ("width",), "width")
                vb_h = vb_nums[3] if len(vb_nums) == 4 else _svg_len_val(attrs, inline_decls, ("height",), "height")
                tf_init = _parse_svg_transform(attrs.get("transform", ""))
                parent_tf = svg_stack[-1]["tf_stack"][-1][1] if svg_stack else _IDENTITY_AFFINE
                svg_ctx = {
                    "line": tok["line"],
                    "vb_w": vb_w,
                    "vb_h": vb_h,
                    "tf_stack": [("svg", _affine_mul(parent_tf, tf_init))],
                    "hidden_stack": [],
                    "active_text": None,
                    "items": [],
                }
                if not is_void:
                    svg_stack.append(svg_ctx)
            elif svg_stack:
                sctx = svg_stack[-1]
                el_hidden = (
                    tag in _SVG_HIDDEN_CONTAINERS
                    or inline_decls.get("display", "").strip().lower() == "none"
                    or inline_decls.get("visibility", "").strip().lower() == "hidden"
                    or attrs.get("display", "").strip().lower() == "none"
                    or attrs.get("visibility", "").strip().lower() == "hidden"
                    or attrs.get("opacity", "").strip() == "0"
                )
                if not is_void:
                    sctx["hidden_stack"].append((tag, el_hidden))
                    cur_tf = sctx["tf_stack"][-1][1]
                    next_tf = (
                        _affine_mul(cur_tf, _parse_svg_transform(attrs["transform"]))
                        if "transform" in attrs
                        else cur_tf
                    )
                    sctx["tf_stack"].append((tag, next_tf))

                in_hidden = el_hidden or any(h for _, h in sctx["hidden_stack"])
                if not in_hidden and tag == "text" and not is_void:
                    tx = _svg_len_val(attrs, inline_decls, ("x",), None, sctx["vb_w"]) or 0.0
                    ty = _svg_len_val(attrs, inline_decls, ("y",), None, sctx["vb_h"]) or 0.0
                    dx = _svg_len_val(attrs, inline_decls, ("dx",), None, sctx["vb_w"]) or 0.0
                    dy = _svg_len_val(attrs, inline_decls, ("dy",), None, sctx["vb_h"]) or 0.0
                    fs = _svg_len_val(attrs, inline_decls, ("font-size", "fontSize"), "font-size") or 14.0
                    anchor = (
                        attrs.get("text-anchor")
                        or attrs.get("textAnchor")
                        or inline_decls.get("text-anchor", "start")
                    ).strip().lower()
                    baseline = (
                        attrs.get("dominant-baseline")
                        or attrs.get("dominantBaseline")
                        or attrs.get("alignment-baseline")
                        or inline_decls.get("dominant-baseline", "alphabetic")
                    ).strip().lower()
                    sctx["active_text"] = {
                        "tf": sctx["tf_stack"][-1][1],
                        "font_size": fs,
                        "anchor": anchor,
                        "baseline": baseline,
                        "segments": [
                            {
                                "x": tx + dx,
                                "y": ty + dy,
                                "font_size": fs,
                                "anchor": anchor,
                                "baseline": baseline,
                                "line": tok["line"],
                                "parts": [],
                            }
                        ],
                    }
                elif not in_hidden and tag == "tspan" and sctx["active_text"] is not None:
                    atxt = sctx["active_text"]
                    prev_seg = atxt["segments"][-1]
                    new_x = _svg_len_val(attrs, inline_decls, ("x",), None, sctx["vb_w"])
                    new_y = _svg_len_val(attrs, inline_decls, ("y",), None, sctx["vb_h"])
                    dx_v = _svg_len_val(attrs, inline_decls, ("dx",), None, sctx["vb_w"])
                    dy_v = _svg_len_val(attrs, inline_decls, ("dy",), None, sctx["vb_h"])
                    if new_x is not None or new_y is not None or (dy_v is not None and abs(dy_v) > 0.1):
                        seg_fs = _svg_len_val(attrs, inline_decls, ("font-size", "fontSize"), "font-size") or prev_seg["font_size"]
                        atxt["segments"].append(
                            {
                                "x": (new_x if new_x is not None else prev_seg["x"]) + (dx_v or 0.0),
                                "y": (new_y if new_y is not None else prev_seg["y"]) + (dy_v or 0.0),
                                "font_size": seg_fs,
                                "anchor": prev_seg["anchor"],
                                "baseline": prev_seg["baseline"],
                                "line": tok["line"],
                                "parts": [],
                            }
                        )

        elif kind == "text":
            if svg_stack and svg_stack[-1]["active_text"] is not None:
                in_hidden = any(h for _, h in svg_stack[-1]["hidden_stack"])
                if not in_hidden:
                    svg_stack[-1]["active_text"]["segments"][-1]["parts"].append(tok["text"])

        elif kind == "close":
            tag = tok["tag"]
            if tag == "table" and table_stack:
                t_frame = table_stack.pop()
                if t_frame["role"] not in ("presentation", "none") and not t_frame["has_th"]:
                    findings.append(
                        {
                            "code": ERR_MISSING_TH,
                            "file": file_label,
                            "line": t_frame["line"],
                            "message": (
                                f"{ERR_MISSING_TH} {file_label}:{t_frame['line']}: <table> block "
                                f"is missing semantic <th> header elements."
                            ),
                        }
                    )
            if svg_stack:
                sctx = svg_stack[-1]
                if tag == "text" and sctx["active_text"] is not None:
                    atxt = sctx["active_text"]
                    sctx["active_text"] = None
                    tf = atxt["tf"]
                    for seg in atxt["segments"]:
                        txt_clean = " ".join("".join(seg["parts"]).split())
                        if not txt_clean:
                            continue
                        fs = max(4.0, float(seg["font_size"]))
                        adv_w = max(fs * 0.5, len(txt_clean) * fs * 0.54)
                        sx, sy = float(seg["x"]), float(seg["y"])
                        anc = seg["anchor"]
                        if anc == "middle":
                            lx0, lx1 = sx - adv_w * 0.5, sx + adv_w * 0.5
                        elif anc == "end":
                            lx0, lx1 = sx - adv_w, sx
                        else:
                            lx0, lx1 = sx, sx + adv_w
                        bl = seg["baseline"]
                        if bl in ("middle", "central"):
                            ly0, ly1 = sy - fs * 0.45, sy + fs * 0.45
                        elif bl in ("hanging", "text-before-edge"):
                            ly0, ly1 = sy, sy + fs * 0.9
                        else:
                            ly0, ly1 = sy - fs * 0.78, sy + fs * 0.18
                        pts = [
                            _affine_apply(tf, lx0, ly0),
                            _affine_apply(tf, lx1, ly0),
                            _affine_apply(tf, lx1, ly1),
                            _affine_apply(tf, lx0, ly1),
                        ]
                        xs = [p[0] for p in pts]
                        ys = [p[1] for p in pts]
                        sctx["items"].append(
                            {
                                "text": txt_clean,
                                "line": seg["line"],
                                "x0": min(xs),
                                "y0": min(ys),
                                "x1": max(xs),
                                "y1": max(ys),
                            }
                        )
                if tag == "svg":
                    finished_svg = svg_stack.pop()
                    items = finished_svg["items"]
                    for idx_a in range(len(items)):
                        a = items[idx_a]
                        area_a = max(1e-6, (a["x1"] - a["x0"]) * (a["y1"] - a["y0"]))
                        for idx_b in range(idx_a + 1, len(items)):
                            b = items[idx_b]
                            ix0 = max(a["x0"], b["x0"])
                            iy0 = max(a["y0"], b["y0"])
                            ix1 = min(a["x1"], b["x1"])
                            iy1 = min(a["y1"], b["y1"])
                            if ix1 > ix0 and iy1 > iy0:
                                inter = (ix1 - ix0) * (iy1 - iy0)
                                area_b = max(1e-6, (b["x1"] - b["x0"]) * (b["y1"] - b["y0"]))
                                ratio = inter / min(area_a, area_b)
                                if ratio > 0.15:
                                    findings.append(
                                        {
                                            "code": ERR_SVG_COLLISION,
                                            "file": file_label,
                                            "line": b["line"],
                                            "message": (
                                                f"{ERR_SVG_COLLISION} {file_label}:{b['line']}: SVG <text> "
                                                f"'{b['text'][:32]}' overlaps '{a['text'][:32]}' (line {a['line']}, "
                                                f"overlap={ratio:.2f})."
                                            ),
                                        }
                                    )
                else:
                    if len(sctx["tf_stack"]) > 1 and sctx["tf_stack"][-1][0] == tag:
                        sctx["tf_stack"].pop()
                    if sctx["hidden_stack"] and sctx["hidden_stack"][-1][0] == tag:
                        sctx["hidden_stack"].pop()

    while table_stack:
        t_frame = table_stack.pop()
        if t_frame["role"] not in ("presentation", "none") and not t_frame["has_th"]:
            findings.append(
                {
                    "code": ERR_MISSING_TH,
                    "file": file_label,
                    "line": t_frame["line"],
                    "message": (
                        f"{ERR_MISSING_TH} {file_label}:{t_frame['line']}: unclosed <table> block "
                        f"is missing semantic <th> header elements."
                    ),
                }
            )

    return findings

def _parse_viewport_spec(spec: str | tuple[int, int]) -> tuple[int, int]:
    if isinstance(spec, tuple) and len(spec) == 2:
        w, h = spec
        if isinstance(w, int) and not isinstance(w, bool) and isinstance(h, int) and not isinstance(h, bool) and w > 0 and h > 0:
            return (w, h)
        raise ValueError(f"Invalid viewport tuple: {spec!r}")
    m = re.match(r"^\s*(\d+)\s*[xX]\s*(\d+)\s*$", str(spec))
    if not m:
        raise ValueError(f"Invalid viewport spec {spec!r}; expected WIDTHxHEIGHT (e.g. 1440x900).")
    w, h = int(m.group(1)), int(m.group(2))
    if w <= 0 or h <= 0:
        raise ValueError(f"Viewport dimensions must be positive: {spec!r}")
    return (w, h)


_DOM_SNAPSHOT_JS = r"""() => {
  const interactiveTags = new Set(['BUTTON', 'A', 'INPUT', 'SELECT', 'TEXTAREA']);
  const interactiveRoles = new Set(['button', 'link', 'checkbox', 'radio', 'switch', 'tab', 'menuitem']);
  const all = Array.from(document.querySelectorAll('body *'));
  const parentIds = new Map();
  let nextPid = 1;
  const getPid = (node) => {
    if (!node) return 0;
    if (!parentIds.has(node)) parentIds.set(node, nextPid++);
    return parentIds.get(node);
  };
  const elements = [];
  for (const el of all) {
    const cs = window.getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity || '1') === 0) continue;
    const r = el.getBoundingClientRect();
    if (r.width <= 0 && r.height <= 0) continue;
    const tag = el.tagName.toUpperCase();
    if (tag === 'INPUT' && (el.getAttribute('type') || '').toLowerCase() === 'hidden') continue;
    const role = (el.getAttribute('role') || '').toLowerCase();
    let hasDirectText = false;
    for (const child of el.childNodes) {
      if (child.nodeType === Node.TEXT_NODE && child.textContent.trim().length > 0) {
        hasDirectText = true;
        break;
      }
    }
    const idPart = el.id ? '#' + el.id : '';
    const clsPart = (typeof el.className === 'string' && el.className.trim())
      ? '.' + el.className.trim().split(/\s+/).slice(0, 2).join('.')
      : '';
    elements.push({
      selector: tag.toLowerCase() + idPart + clsPart,
      tag: tag.toLowerCase(),
      parent_id: getPid(el.parentElement),
      position: cs.position || 'static',
      z_index: cs.zIndex || 'auto',
      pointer_events: cs.pointerEvents || 'auto',
      overflow_x: cs.overflowX || 'visible',
      overflow_y: cs.overflowY || 'visible',
      text_overflow: cs.textOverflow || 'clip',
      white_space: cs.whiteSpace || 'normal',
      line_clamp: cs.webkitLineClamp || 'none',
      x: r.left,
      y: r.top,
      width: r.width,
      height: r.height,
      scroll_width: el.scrollWidth,
      client_width: el.clientWidth,
      scroll_height: el.scrollHeight,
      client_height: el.clientHeight,
      has_direct_text: hasDirectText,
      is_interactive: interactiveTags.has(tag) || interactiveRoles.has(role),
    });
  }
  const docEl = document.documentElement;
  const bodyEl = document.body;
  const docScrollWidth = Math.max(
    docEl ? docEl.scrollWidth : 0,
    bodyEl ? bodyEl.scrollWidth : 0
  );
  return {
    inner_width: window.innerWidth,
    inner_height: window.innerHeight,
    doc_scroll_width: docScrollWidth,
    elements,
    unhandled_rejections: window.__cvdUnhandledRejections || [],
  };
}"""


def _aabb_iou(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
) -> float:
    ax0, ay0, aw, ah = a
    bx0, by0, bw, bh = b
    ax1, ay1 = ax0 + aw, ay0 + ah
    bx1, by1 = bx0 + bw, by0 + bh
    ix0, iy0 = max(ax0, bx0), max(ay0, by0)
    ix1, iy1 = min(ax1, bx1), min(ay1, by1)
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    union = aw * ah + bw * bh - inter
    return inter / union if union > 1e-9 else 0.0


def evaluate_dom_snapshot(
    snapshot: dict[str, Any],
    *,
    viewport_label: str = "1440x900",
    aabb_iou_threshold: float = 0.02,
    min_touch_px: float = 24.0,
) -> list[dict[str, Any]]:
    """Evaluate a live DOM geometry & runtime error snapshot for a single viewport."""
    findings: list[dict[str, Any]] = []
    inner_w = float(snapshot.get("inner_width", 0))
    doc_sw = float(snapshot.get("doc_scroll_width", 0))
    if inner_w > 0 and doc_sw > inner_w + 1.0:
        findings.append(
            {
                "code": ERR_VIEWPORT_OVERFLOW,
                "viewport": viewport_label,
                "bbox": (int(inner_w), 0, int(max(1.0, doc_sw - inner_w)), int(snapshot.get("inner_height", 100))),
                "message": (
                    f"{ERR_VIEWPORT_OVERFLOW} [{viewport_label}]: document scrollWidth={doc_sw:g}px "
                    f"> innerWidth={inner_w:g}px."
                ),
            }
        )

    for err_msg in list(snapshot.get("runtime_errors", [])) + list(snapshot.get("unhandled_rejections", [])):
        findings.append(
            {
                "code": ERR_RUNTIME_CONSOLE,
                "viewport": viewport_label,
                "bbox": None,
                "message": f"{ERR_RUNTIME_CONSOLE} [{viewport_label}]: {str(err_msg)[:200]}",
            }
        )

    elements: list[dict[str, Any]] = list(snapshot.get("elements", []))
    by_parent: dict[tuple[Any, str], list[dict[str, Any]]] = {}
    for el in elements:
        sel = el.get("selector", el.get("tag", "element"))
        w = float(el.get("width", 0.0))
        h = float(el.get("height", 0.0))
        x = float(el.get("x", 0.0))
        y = float(el.get("y", 0.0))
        if el.get("is_interactive") and (w < min_touch_px or h < min_touch_px):
            findings.append(
                {
                    "code": ERR_TOUCH_TARGET,
                    "viewport": viewport_label,
                    "bbox": (int(max(0.0, x)), int(max(0.0, y)), int(max(1.0, w)), int(max(1.0, h))),
                    "message": (
                        f"{ERR_TOUCH_TARGET} [{viewport_label}]: interactive '{sel}' rendered at "
                        f"{w:.1f}x{h:.1f}px (< {min_touch_px:g}px)."
                    ),
                }
            )

        ov_x = str(el.get("overflow_x", "visible")).lower()
        ov_y = str(el.get("overflow_y", "visible")).lower()
        if el.get("has_direct_text") and (ov_x in ("hidden", "clip") or ov_y in ("hidden", "clip")):
            sw = float(el.get("scroll_width", 0.0))
            cw = float(el.get("client_width", 0.0))
            sh = float(el.get("scroll_height", 0.0))
            ch = float(el.get("client_height", 0.0))
            t_ov = str(el.get("text_overflow", "clip")).lower()
            clamp = str(el.get("line_clamp", "none")).lower()
            horiz_clip = ov_x in ("hidden", "clip") and cw > 0 and sw > cw + 2.0 and t_ov != "ellipsis"
            vert_clip = ov_y in ("hidden", "clip") and ch > 0 and sh > ch + 2.0 and clamp in ("none", "0", "")
            if horiz_clip or vert_clip:
                findings.append(
                    {
                        "code": ERR_TEXT_CLIPPING,
                        "viewport": viewport_label,
                        "bbox": (int(max(0.0, x)), int(max(0.0, y)), int(max(1.0, w)), int(max(1.0, h))),
                        "message": (
                            f"{ERR_TEXT_CLIPPING} [{viewport_label}]: '{sel}' clips text "
                            f"(scroll={sw:.0f}x{sh:.0f} vs client={cw:.0f}x{ch:.0f}, overflow={ov_x}/{ov_y})."
                        ),
                    }
                )

        if str(el.get("pointer_events", "auto")).lower() == "none":
            continue
        pos = str(el.get("position", "static")).lower()
        if pos in ("fixed", "sticky"):
            continue
        z_key = str(el.get("z_index", "auto"))
        group_key = (el.get("parent_id", 0), z_key)
        by_parent.setdefault(group_key, []).append(el)

    for siblings in by_parent.values():
        for i in range(len(siblings)):
            a = siblings[i]
            rect_a = (float(a["x"]), float(a["y"]), float(a["width"]), float(a["height"]))
            for j in range(i + 1, len(siblings)):
                b = siblings[j]
                rect_b = (float(b["x"]), float(b["y"]), float(b["width"]), float(b["height"]))
                iou = _aabb_iou(rect_a, rect_b)
                if iou > aabb_iou_threshold:
                    bx = int(max(0.0, min(rect_a[0], rect_b[0])))
                    by = int(max(0.0, min(rect_a[1], rect_b[1])))
                    bw = int(max(1.0, max(rect_a[0] + rect_a[2], rect_b[0] + rect_b[2]) - bx))
                    bh = int(max(1.0, max(rect_a[1] + rect_a[3], rect_b[1] + rect_b[3]) - by))
                    findings.append(
                        {
                            "code": ERR_DOM_OVERLAP,
                            "viewport": viewport_label,
                            "bbox": (bx, by, bw, bh),
                            "message": (
                                f"{ERR_DOM_OVERLAP} [{viewport_label}]: sibling '{a.get('selector')}' "
                                f"overlaps '{b.get('selector')}' (IoU={iou:.3f} > {aabb_iou_threshold:.3f})."
                            ),
                        }
                    )
    return findings

_SELECTOR_BBOX_JS = """(selectors) => {
  const bboxes = [];
  let resolvedCount = 0;
  for (const sel of selectors) {
    if (!sel) continue;
    const nodes = Array.from(document.querySelectorAll(sel));
    resolvedCount += nodes.length;
    for (const n of nodes) {
      const r = n.getBoundingClientRect();
      if (r.width > 0 && r.height > 0) {
        bboxes.push([Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)]);
      }
    }
  }
  return { resolved_count: resolvedCount, bboxes };
}"""


def _load_sync_playwright() -> Any:
    from playwright.sync_api import sync_playwright  # type: ignore[import-not-found]

    return sync_playwright


def _resolve_live_target_url(target: Path | str | None) -> str | None:
    if target is None:
        return None
    s = str(target).strip()
    if s.lower().startswith(("http://", "https://", "file://")):
        return s
    p = Path(s)
    if p.is_file():
        return p.resolve().as_uri()
    if p.is_dir():
        idx = p / "index.html"
        if idx.is_file():
            return idx.resolve().as_uri()
    return None


def _run_playwright_audit(
    target: Path | str | None,
    *,
    parsed_viewports: Sequence[tuple[int, int]],
    min_mean_y: float,
    min_p95_y: float,
    aabb_iou_threshold: float,
    min_touch_px: float,
    baseline_html: Path | str | None,
    selector_list: Sequence[str],
    allow_outside_reflow: bool,
    outside_reflow_max_ratio: float,
    crop_dir: Path | None,
    timeout_ms: int,
    playwright_factory: Any = None,
) -> dict[str, Any]:
    vp_labels = [f"{w}x{h}" for w, h in parsed_viewports]
    live_info: dict[str, Any] = {
        "requested": True,
        "available": False,
        "executed": False,
        "status": "not_run",
        "warning_code": None,
        "message": None,
        "viewports_requested": vp_labels,
        "viewports_checked": [],
        "dom_findings": [],
        "luminance_reports": [],
        "diffspot": None,
        "crops": [],
        "errors": [],
        "warnings": [],
    }
    target_url = _resolve_live_target_url(target)
    if target_url is None:
        live_info["status"] = "no_target_url"
        live_info["errors"].append(
            "Live browser audit requested without a valid URL or HTML file target."
        )
        return live_info

    try:
        pw_cm = playwright_factory() if playwright_factory is not None else _load_sync_playwright()()
    except ImportError as exc:
        msg = (
            f"{WARN_PLAYWRIGHT_UNAVAILABLE} Playwright is not installed ({exc}); "
            f"skipping live 3-viewport DOM geometry audit."
        )
        live_info["status"] = "skipped_unavailable"
        live_info["warning_code"] = WARN_PLAYWRIGHT_UNAVAILABLE
        live_info["message"] = msg
        live_info["warnings"].append(msg)
        return live_info

    try:
        with pw_cm as pw:
            try:
                browser = pw.chromium.launch(headless=True)
            except Exception as launch_exc:
                exc_txt = str(launch_exc)
                if "Executable doesn't exist" in exc_txt or "playwright install" in exc_txt.lower():
                    msg = (
                        f"{WARN_PLAYWRIGHT_UNAVAILABLE} Chromium headless binary is unavailable "
                        f"({exc_txt.splitlines()[0][:140]}); skipping live 3-viewport audit."
                    )
                    live_info["status"] = "skipped_unavailable"
                    live_info["warning_code"] = WARN_PLAYWRIGHT_UNAVAILABLE
                    live_info["message"] = msg
                    live_info["warnings"].append(msg)
                    return live_info
                raise

            live_info["available"] = True
            try:
                context = browser.new_context(device_scale_factor=1)
                context.add_init_script(
                    "window.__cvdUnhandledRejections = []; "
                    "window.addEventListener('unhandledrejection', (e) => { "
                    "window.__cvdUnhandledRejections.push(String(e.reason || 'UnhandledRejection')); });"
                )
                crop_counter = 0
                for vw, vh in parsed_viewports:
                    vp_label = f"{vw}x{vh}"
                    page = context.new_page()
                    runtime_errs: list[str] = []
                    page.on("pageerror", lambda err, sink=runtime_errs: sink.append(f"pageerror: {err}"))
                    page.on(
                        "console",
                        lambda msg, sink=runtime_errs: (
                            sink.append(f"console.error: {msg.text}") if msg.type == "error" else None
                        ),
                    )
                    page.set_viewport_size({"width": vw, "height": vh})
                    page.goto(target_url, wait_until="load", timeout=timeout_ms)
                    snap = page.evaluate(_DOM_SNAPSHOT_JS)
                    snap["runtime_errors"] = runtime_errs
                    vp_findings = evaluate_dom_snapshot(
                        snap,
                        viewport_label=vp_label,
                        aabb_iou_threshold=aabb_iou_threshold,
                        min_touch_px=min_touch_px,
                    )
                    live_info["dom_findings"].extend(vp_findings)
                    for f_item in vp_findings:
                        live_info["errors"].append(f_item["message"])

                    shot_bytes = page.screenshot(type="png")
                    lum_rep = analyze_png_luminance(
                        shot_bytes,
                        min_mean_y=min_mean_y,
                        min_p95_y=min_p95_y,
                        label=f"viewport:{vp_label}",
                    )
                    live_info["luminance_reports"].append(lum_rep)
                    live_info["errors"].extend(lum_rep["errors"])

                    if crop_dir is not None and vp_findings:
                        sw_w, sw_h, sw_rgba, _ = decode_png_rgba(shot_bytes)
                        for f_item in vp_findings:
                            if f_item.get("bbox"):
                                crop_counter += 1
                                c_path = save_anomaly_crop_png(
                                    sw_w,
                                    sw_h,
                                    sw_rgba,
                                    f_item["bbox"],
                                    crop_dir / f"crop_{vp_label}_{crop_counter:02d}.png",
                                )
                                live_info["crops"].append(str(c_path))

                    if baseline_html is not None and selector_list and live_info["diffspot"] is None:
                        sel_info = page.evaluate(_SELECTOR_BBOX_JS, list(selector_list))
                        base_page = context.new_page()
                        base_page.set_viewport_size({"width": vw, "height": vh})
                        base_url = _resolve_live_target_url(baseline_html)
                        if base_url:
                            base_page.goto(base_url, wait_until="load", timeout=timeout_ms)
                            base_bytes = base_page.screenshot(type="png")
                            bw, bh, base_rgba, _ = decode_png_rgba(base_bytes)
                            cw, ch, cand_rgba, _ = decode_png_rgba(shot_bytes)
                            if (bw, bh) == (cw, ch):
                                bboxes_t = [tuple(b) for b in sel_info.get("bboxes", [])]
                                ds_rep = evaluate_diffspot_locality(
                                    base_rgba,
                                    cand_rgba,
                                    cw,
                                    ch,
                                    bboxes_t,
                                    resolved_selector_count=int(sel_info.get("resolved_count", 0)),
                                    allow_outside_reflow=allow_outside_reflow,
                                    outside_reflow_max_ratio=outside_reflow_max_ratio,
                                )
                                live_info["diffspot"] = ds_rep
                                live_info["errors"].extend(ds_rep["errors"])
                        base_page.close()

                    live_info["viewports_checked"].append(vp_label)
                    page.close()
                context.close()
            finally:
                browser.close()
            live_info["executed"] = True
            live_info["status"] = "completed"
    except Exception as exc:
        live_info["status"] = "error"
        live_info["errors"].append(f"{ERR_RUNTIME_CONSOLE} Live browser probe failed: {exc}")

    return live_info


def _parse_bbox_arg(spec: str | Sequence[int]) -> tuple[int, int, int, int]:
    if isinstance(spec, (tuple, list)) and len(spec) == 4:
        return (int(spec[0]), int(spec[1]), int(spec[2]), int(spec[3]))
    parts = [int(p.strip()) for p in str(spec).split(",")]
    if len(parts) != 4:
        raise ValueError(f"Invalid bbox {spec!r}; expected x,y,w,h")
    return (parts[0], parts[1], parts[2], parts[3])


_ERROR_CODE_EXTRACT_RE = re.compile(r"\[[A-Z0-9_]+\]")


def audit_check_visual_dom(
    target: Path | str | None = None,
    *,
    image: Path | str | Sequence[Path | str] | None = None,
    min_mean_y: float = 20.0,
    min_p95_y: float = 15.0,
    max_blank_ratio: float | None = None,
    live_browser: bool = False,
    require_live_browser: bool = False,
    viewports: Sequence[str | tuple[int, int]] | str = DEFAULT_VIEWPORTS,
    baseline_html: Path | str | None = None,
    baseline_image: Path | str | None = None,
    target_selectors: Sequence[str] | str | None = None,
    target_bboxes: Sequence[tuple[int, int, int, int] | str] | None = None,
    allow_outside_reflow: bool = False,
    outside_reflow_max_ratio: float = 0.005,
    aabb_iou_threshold: float = 0.02,
    min_touch_px: float = 24.0,
    mobile_overflow_px: float = 420.0,
    crop_dir: Path | str | None = None,
    out_path: Path | str | None = None,
    timeout_ms: int = 15000,
    _playwright_factory: Any = None,
) -> dict[str, Any]:
    """Run static HTML/JSX/SVG/CSS checks, stdlib PNG luminance checks, and optional Playwright DOM checks."""
    errors: list[str] = []
    warnings: list[str] = []
    static_findings: list[dict[str, Any]] = []
    image_metrics: list[dict[str, Any]] = []
    files_checked: list[str] = []
    images_checked: list[str] = []

    result: dict[str, Any] = {
        "command": "check-visual-dom",
        "target": str(target) if target is not None else None,
        "files_checked": files_checked,
        "images_checked": images_checked,
        "static_findings": static_findings,
        "image_metrics": image_metrics,
        "diffspot": None,
        "live_browser": {
            "requested": bool(live_browser),
            "available": None,
            "executed": False,
            "status": "not_requested",
            "viewports_checked": [],
            "dom_findings": [],
            "crops": [],
        },
        "warnings": warnings,
        "errors": errors,
        "error_codes": [],
        "passed": False,
    }

    if not _is_valid_number(min_mean_y) or min_mean_y < 0.0 or min_mean_y > 255.0:
        errors.append(f"Invalid --min-mean-y {min_mean_y!r}; must be in [0.0, 255.0].")
        return result
    if not _is_valid_number(min_p95_y) or min_p95_y < 0.0 or min_p95_y > 255.0:
        errors.append(f"Invalid --min-p95-y {min_p95_y!r}; must be in [0.0, 255.0].")
        return result

    vp_raw_list: list[str | tuple[int, int]] = (
        [s.strip() for s in viewports.split(",") if s.strip()]
        if isinstance(viewports, str)
        else list(viewports)
    )
    try:
        parsed_viewports = [_parse_viewport_spec(v) for v in vp_raw_list]
    except ValueError as exc:
        errors.append(str(exc))
        return result

    image_list: list[Path | str] = []
    if image is not None:
        if isinstance(image, (str, Path)):
            image_list.append(image)
        else:
            image_list.extend(image)

    is_url_target = isinstance(target, str) and target.strip().lower().startswith(
        ("http://", "https://", "file://")
    )
    if target is not None and not is_url_target:
        t_path = Path(target)
        if not t_path.exists():
            errors.append(f"Target path not found: {t_path}")
            return result
        if t_path.is_file():
            if t_path.suffix.lower() == ".png":
                image_list.append(t_path)
            else:
                files_checked.append(str(t_path))
                for f_item in audit_static_ui_file(
                    t_path,
                    mobile_overflow_px=mobile_overflow_px,
                    min_touch_px=min_touch_px,
                ):
                    static_findings.append(f_item)
                    errors.append(f_item["message"])
        elif t_path.is_dir():
            discovered: list[Path] = []
            for root, dirs, fnames in os.walk(t_path):
                dirs[:] = sorted(d for d in dirs if d not in IGNORED_DIRS)
                for fn in sorted(fnames):
                    cand = Path(root) / fn
                    if cand.suffix.lower() in STATIC_UI_EXTENSIONS:
                        discovered.append(cand)
            shared_css: list[dict[str, Any]] = []
            for c_file in discovered:
                if c_file.suffix.lower() == ".css":
                    c_txt = c_file.read_text(encoding="utf-8-sig", errors="replace")
                    shared_css.extend(_parse_css_rules(c_txt, 0, _build_line_starts(c_txt)))
            for ui_file in discovered:
                files_checked.append(str(ui_file))
                ext_css = shared_css if ui_file.suffix.lower() != ".css" else None
                for f_item in audit_static_ui_file(
                    ui_file,
                    mobile_overflow_px=mobile_overflow_px,
                    min_touch_px=min_touch_px,
                    external_css_rules=ext_css,
                ):
                    static_findings.append(f_item)
                    errors.append(f_item["message"])

    crop_path = Path(crop_dir) if crop_dir is not None else None
    for img_item in image_list:
        images_checked.append(str(img_item))
        lum_rep = analyze_png_luminance(
            img_item,
            min_mean_y=min_mean_y,
            min_p95_y=min_p95_y,
            max_blank_ratio=max_blank_ratio,
        )
        image_metrics.append(lum_rep)
        errors.extend(lum_rep["errors"])
        warnings.extend(lum_rep["warnings"])

    if baseline_image is not None and image_list and target_bboxes:
        try:
            bw, bh, b_rgba, _ = decode_png_rgba(baseline_image)
            cw, ch, c_rgba, _ = decode_png_rgba(image_list[0])
            if (bw, bh) != (cw, ch):
                errors.append(
                    f"Baseline image ({bw}x{bh}) and candidate image ({cw}x{ch}) dimensions differ."
                )
            else:
                parsed_boxes = [_parse_bbox_arg(b) for b in target_bboxes]
                ds = evaluate_diffspot_locality(
                    b_rgba,
                    c_rgba,
                    cw,
                    ch,
                    parsed_boxes,
                    allow_outside_reflow=allow_outside_reflow,
                    outside_reflow_max_ratio=outside_reflow_max_ratio,
                )
                result["diffspot"] = ds
                errors.extend(ds["errors"])
                if crop_path is not None and not ds["passed"] and parsed_boxes:
                    c_out = save_anomaly_crop_png(
                        cw, ch, c_rgba, parsed_boxes[0], crop_path / "crop_diffspot_01.png"
                    )
                    result["live_browser"]["crops"].append(str(c_out))
        except Exception as exc:
            errors.append(f"Offline DiffSpot image comparison failed: {exc}")

    sel_list: list[str] = []
    if isinstance(target_selectors, str):
        sel_list = [s.strip() for s in target_selectors.split(",") if s.strip()]
    elif target_selectors is not None:
        sel_list = [str(s).strip() for s in target_selectors if str(s).strip()]

    if live_browser:
        live_rep = _run_playwright_audit(
            target,
            parsed_viewports=parsed_viewports,
            min_mean_y=min_mean_y,
            min_p95_y=min_p95_y,
            aabb_iou_threshold=aabb_iou_threshold,
            min_touch_px=min_touch_px,
            baseline_html=baseline_html,
            selector_list=sel_list,
            allow_outside_reflow=allow_outside_reflow,
            outside_reflow_max_ratio=outside_reflow_max_ratio,
            crop_dir=crop_path,
            timeout_ms=timeout_ms,
            playwright_factory=_playwright_factory,
        )
        result["live_browser"] = {
            k: v for k, v in live_rep.items() if k not in ("errors", "warnings")
        }
        if live_rep.get("diffspot") is not None:
            result["diffspot"] = live_rep["diffspot"]
        errors.extend(live_rep["errors"])
        warnings.extend(live_rep["warnings"])
        if require_live_browser and not live_rep.get("available", False):
            errors.append(
                f"{WARN_PLAYWRIGHT_UNAVAILABLE} --require-live-browser set and Playwright is unavailable."
            )

    if not files_checked and not images_checked and not live_browser:
        errors.append("No target UI files, --image screenshots, or --live-browser checks specified.")

    seen_codes: list[str] = []
    for err in errors:
        for code_tok in _ERROR_CODE_EXTRACT_RE.findall(err):
            if code_tok not in seen_codes:
                seen_codes.append(code_tok)
    result["error_codes"] = seen_codes
    result["passed"] = len(errors) == 0

    if out_path is not None:
        dest = Path(out_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(result, indent=2), encoding="utf-8")

    return result


def _configure_visual_dom_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("target_pos", nargs="?", default=None, help="HTML/JSX/SVG/CSS file, directory, or URL.")
    p.add_argument("--target", dest="target_opt", default=None, help="Optional alias for target path or URL.")
    p.add_argument("--image", action="append", default=None, help="PNG screenshot path to audit for black-crush luminance.")
    p.add_argument("--min-mean-y", type=float, default=20.0, help="Minimum mean Rec. 709 luminance Y (default 20.0; use 55.0 for 3D sheets).")
    p.add_argument("--min-p95-y", type=float, default=15.0, help="Minimum p95 Rec. 709 luminance Y (default 15.0).")
    p.add_argument("--max-blank-ratio", type=float, default=None, help="Optional maximum single-color pixel ratio (0..1).")
    p.add_argument("--live-browser", action="store_true", help="Run optional headless Playwright 3-viewport DOM geometry audit.")
    p.add_argument("--require-live-browser", action="store_true", help="Fail if Playwright is unavailable when --live-browser is set.")
    p.add_argument("--viewports", default="1440x900,768x1024,390x844", help="Comma-separated WIDTHxHEIGHT list.")
    p.add_argument("--baseline-html", default=None, help="Baseline HTML path/URL for live DiffSpot locality gating.")
    p.add_argument("--baseline-image", default=None, help="Baseline PNG path for offline DiffSpot locality gating.")
    p.add_argument("--target-selectors", default=None, help="Comma-separated CSS selectors for DiffSpot gating.")
    p.add_argument("--target-bbox", action="append", default=None, help="Target bbox x,y,w,h for offline DiffSpot gating.")
    p.add_argument("--allow-outside-reflow", action="store_true", help="Allow outside-bbox pixel ratio above 0.005.")
    p.add_argument("--crop-dir", default=None, help="Directory to save red-boxed anomaly crops.")
    p.add_argument("--out", default=None, help="Optional JSON output file path.")
    p.add_argument("--json", dest="json_sub", action="store_true", help="Emit structured JSON output.")


def register_check_visual_dom_subparser(subparsers: Any) -> argparse.ArgumentParser:
    """Register `check-visual-dom` on cook_audit.py's argparse subparsers."""
    sub = subparsers.add_parser(
        "check-visual-dom",
        help="Verify static HTML/JSX/SVG/CSS rules, PNG luminance, and optional Playwright DOM geometry.",
    )
    _configure_visual_dom_args(sub)
    return sub


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Deterministic HTML/JSX/SVG/CSS, PNG luminance, and Playwright DOM verifier."
    )
    _configure_visual_dom_args(parser)
    return parser


def _emit(report: dict[str, Any], as_json: bool) -> int:
    if isinstance(sys.stdout, io.TextIOWrapper):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            sys.stderr.write("")
    if as_json:
        print(json.dumps(report, indent=2))
    else:
        status = "PASS" if report["passed"] else "FAIL"
        print(f"[{status}] {report['command']}")
        print(
            f"  files={len(report['files_checked'])} "
            f"images={len(report['images_checked'])} "
            f"live_executed={report['live_browser'].get('executed', False)}"
        )
        for w in report.get("warnings", []):
            print(f"  ! {w}")
        for err in report.get("errors", []):
            print(f"  - {err}")
    return 0 if report["passed"] else 1


def main(argv: Sequence[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if raw_argv and raw_argv[0] == "check-visual-dom":
        raw_argv = raw_argv[1:]
    parser = build_parser()
    args = parser.parse_args(raw_argv)
    chosen_target = args.target_opt if args.target_opt is not None else args.target_pos
    report = audit_check_visual_dom(
        chosen_target,
        image=args.image,
        min_mean_y=args.min_mean_y,
        min_p95_y=args.min_p95_y,
        max_blank_ratio=args.max_blank_ratio,
        live_browser=args.live_browser,
        require_live_browser=args.require_live_browser,
        viewports=args.viewports,
        baseline_html=args.baseline_html,
        baseline_image=args.baseline_image,
        target_selectors=args.target_selectors,
        target_bboxes=args.target_bbox,
        allow_outside_reflow=args.allow_outside_reflow,
        crop_dir=args.crop_dir,
        out_path=args.out,
    )
    return _emit(report, as_json=bool(args.json_sub))


if __name__ == "__main__":
    sys.exit(main())
