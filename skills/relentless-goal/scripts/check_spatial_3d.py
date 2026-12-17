#!/usr/bin/env python3
"""Pure-stdlib 3D geometry, Z-fighting, structural anchor, and PNG render-sheet verifier."""

from __future__ import annotations

import argparse
import ast
import io
import json
import math
import os
import re
import struct
import sys
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
DEFAULT_MIN_MEAN_Y = 55.0
DEFAULT_COPLANAR_EPS = 1e-3
DEFAULT_MIN_OVERLAP_AREA = 1e-2
DEFAULT_OPAQUE_MAX_TRANSPARENCY = 0.95

CONSTRAINT_CLASSES = frozenset({"weldconstraint", "hingeconstraint", "motor6d"})
IGNORED_SCAN_DIRS = frozenset(
    {".git", "__pycache__", "node_modules", ".venv", "venv", ".pytest_cache", ".mypy_cache"}
)

_STRUCTURAL_TOKEN_MAP: dict[str, str] = {
    "wall": "wall",
    "walls": "wall",
    "drywall": "wall",
    "sidewall": "wall",
    "backwall": "wall",
    "stonewall": "wall",
    "brickwall": "wall",
    "floor": "floor",
    "floors": "floor",
    "flooring": "floor",
    "subfloor": "floor",
    "floorboard": "floor",
    "ceiling": "ceiling",
    "ceilings": "ceiling",
    "doorframe": "doorframe",
    "doorframes": "doorframe",
    "frame": "frame",
    "frames": "frame",
    "framing": "frame",
    "windowframe": "frame",
    "archframe": "frame",
    "pillar": "pillar",
    "pillars": "pillar",
    "roof": "roof",
    "roofs": "roof",
    "roofing": "roof",
    "rooftop": "roof",
}

_BRICKCOLOR_ALIASES: dict[str, str] = {
    "white": "#f2f3f3",
    "institutional white": "#f8f8f8",
    "lily white": "#edeaea",
    "black": "#1b2a35",
    "really black": "#111111",
    "medium stone grey": "#a3a2a5",
    "dark stone grey": "#635f62",
    "light stone grey": "#e5e4df",
    "fossil": "#9fa1ac",
    "bright red": "#c4281c",
    "really red": "#ff0000",
    "crimson": "#970000",
    "maroon": "#750000",
    "bright blue": "#0d69ac",
    "really blue": "#0000ff",
    "navy blue": "#002060",
    "bright green": "#4b974b",
    "lime green": "#00ff00",
    "forest green": "#1f801d",
    "bright yellow": "#f5cd30",
    "new yeller": "#ffff00",
    "bright orange": "#da8541",
    "neon orange": "#d5733d",
    "reddish brown": "#694028",
    "PINE CONE".lower(): "#6c584b",
    "linen": "#af9483",
    "nougat": "#cc8e69",
    "terracotta": "#957977",
    "brick yellow": "#d7c59a",
}

Vec3 = tuple[float, float, float]
Mat3 = tuple[Vec3, Vec3, Vec3]


@dataclass
class FacePolygon:
    normal: Vec3
    offset: float
    vertices: list[Vec3]


@dataclass
class PartRecord:
    index: int
    part_id: str
    name: str
    var_name: str | None
    shape: str
    position: Vec3
    size: Vec3
    rotation_deg: Vec3
    rotation_order: str
    color: str | None
    material: str | None
    transparency: float
    anchored: bool | None
    has_inline_constraint: bool = False
    rot_matrix: Mat3 | None = None
    aabb_min: Vec3 = (0.0, 0.0, 0.0)
    aabb_max: Vec3 = (0.0, 0.0, 0.0)
    faces: list[FacePolygon] = field(default_factory=list)


def _reject_nonstandard_json_constant(token: str) -> Any:
    raise ValueError(f"Non-standard JSON constant {token!r} is forbidden")


def _is_finite_num(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return not (math.isnan(float(value)) or math.isinf(float(value)))


def _contains_nonfinite_float(value: Any) -> bool:
    if isinstance(value, float):
        return math.isnan(value) or math.isinf(value)
    if isinstance(value, (list, tuple)):
        return any(_contains_nonfinite_float(v) for v in value)
    if isinstance(value, dict):
        return any(_contains_nonfinite_float(k) or _contains_nonfinite_float(v) for k, v in value.items())
    return False


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def encode_png(
    width: int,
    height: int,
    pixels: bytes | bytearray | Sequence[int],
    *,
    rgba: bool = False,
    filter_type: int = 0,
) -> bytes:
    """Encode raw 8-bit RGB or RGBA scanlines into a valid PNG byte stream using pure stdlib."""
    if width <= 0 or height <= 0:
        raise ValueError("PNG width and height must be positive integers.")
    bpp = 4 if rgba else 3
    color_type = 6 if rgba else 2
    raw_pixels = bytes(pixels)
    expected = width * height * bpp
    if len(raw_pixels) != expected:
        raise ValueError(f"Expected {expected} pixel bytes for {width}x{height}x{bpp}, got {len(raw_pixels)}.")
    if filter_type not in (0, 1, 2, 3, 4):
        raise ValueError(f"Unsupported PNG filter_type {filter_type}; must be in 0..4.")

    stride = width * bpp
    scanlines = bytearray()
    prev = bytes(stride)
    for y in range(height):
        row = raw_pixels[y * stride : (y + 1) * stride]
        scanlines.append(filter_type)
        if filter_type == 0:
            scanlines.extend(row)
        elif filter_type == 1:
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                scanlines.append((row[i] - left) & 0xFF)
        elif filter_type == 2:
            for i in range(stride):
                scanlines.append((row[i] - prev[i]) & 0xFF)
        elif filter_type == 3:
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                scanlines.append((row[i] - ((left + prev[i]) >> 1)) & 0xFF)
        elif filter_type == 4:
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                up = prev[i]
                up_left = prev[i - bpp] if i >= bpp else 0
                p = left + up - up_left
                pa, pb, pc = abs(p - left), abs(p - up), abs(p - up_left)
                pr = left if (pa <= pb and pa <= pc) else (up if pb <= pc else up_left)
                scanlines.append((row[i] - pr) & 0xFF)
        prev = row

    ihdr = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    compressed = zlib.compress(bytes(scanlines), level=6)
    return PNG_SIGNATURE + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", compressed) + _png_chunk(b"IEND", b"")


def inspect_png_luminance(png_path: Path) -> dict[str, Any]:
    """Parse an 8-bit PNG in pure stdlib (zlib + struct) and compute mean Rec. 709 luminance Y on [0, 255]."""
    data = png_path.read_bytes()
    if len(data) < 8 or data[:8] != PNG_SIGNATURE:
        raise ValueError("Invalid PNG signature.")

    pos = 8
    ihdr_parsed: tuple[int, int, int, int, int, int, int] | None = None
    palette: list[tuple[int, int, int]] | None = None
    trns_alpha: bytes | None = None
    idat_parts: list[bytes] = []
    saw_iend = False

    while pos < len(data):
        if pos + 8 > len(data):
            raise ValueError("Truncated PNG chunk header.")
        length, chunk_type = struct.unpack(">I4s", data[pos : pos + 8])
        pos += 8
        if pos + length + 4 > len(data):
            raise ValueError(f"Truncated PNG chunk {chunk_type!r}.")
        chunk_data = data[pos : pos + length]
        (expected_crc,) = struct.unpack(">I", data[pos + length : pos + length + 4])
        pos += length + 4
        actual_crc = zlib.crc32(chunk_type + chunk_data) & 0xFFFFFFFF
        if actual_crc != expected_crc:
            raise ValueError(f"CRC mismatch in PNG chunk {chunk_type.decode('latin1', errors='replace')}.")

        if chunk_type == b"IHDR":
            if ihdr_parsed is not None or len(chunk_data) != 13:
                raise ValueError("Invalid or duplicate PNG IHDR chunk.")
            ihdr_parsed = struct.unpack(">IIBBBBB", chunk_data)
        elif chunk_type == b"PLTE":
            if len(chunk_data) == 0 or len(chunk_data) % 3 != 0:
                raise ValueError("Invalid PNG PLTE chunk length.")
            palette = [(chunk_data[i], chunk_data[i + 1], chunk_data[i + 2]) for i in range(0, len(chunk_data), 3)]
        elif chunk_type == b"tRNS":
            trns_alpha = chunk_data
        elif chunk_type == b"IDAT":
            idat_parts.append(chunk_data)
        elif chunk_type == b"IEND":
            saw_iend = True
            break

    if ihdr_parsed is None or not idat_parts or not saw_iend:
        raise ValueError("Incomplete PNG stream (missing IHDR, IDAT, or IEND).")

    width, height, bit_depth, color_type, compression, filter_method, interlace = ihdr_parsed
    if width <= 0 or height <= 0:
        raise ValueError(f"Invalid PNG dimensions {width}x{height}.")
    if bit_depth != 8:
        raise ValueError(f"Unsupported PNG bit depth {bit_depth}; expected 8-bit PNG.")
    if compression != 0 or filter_method != 0:
        raise ValueError("Unsupported PNG compression or filter method.")
    if interlace != 0:
        raise ValueError("Interlaced Adam7 PNG is not supported; export non-interlaced 8-bit PNG.")

    channel_map = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
    if color_type not in channel_map:
        raise ValueError(f"Unsupported PNG color_type {color_type}; expected 8-bit RGB (2) or RGBA (6).")
    if color_type == 3 and not palette:
        raise ValueError("Indexed-color PNG (color_type=3) missing PLTE chunk.")

    bpp = channel_map[color_type]
    stride = width * bpp
    raw = zlib.decompress(b"".join(idat_parts))
    expected_raw_len = height * (1 + stride)
    if len(raw) != expected_raw_len:
        raise ValueError(f"Decompressed PNG size mismatch: got {len(raw)}, expected {expected_raw_len}.")

    recon_all = bytearray(height * stride)
    prev = bytearray(stride)
    in_off = 0
    out_off = 0
    for _y in range(height):
        ftype = raw[in_off]
        in_off += 1
        cur = raw[in_off : in_off + stride]
        in_off += stride
        if ftype == 0:
            row_buf = bytearray(cur)
        elif ftype == 1:
            row_buf = bytearray(stride)
            for i in range(stride):
                left = row_buf[i - bpp] if i >= bpp else 0
                row_buf[i] = (cur[i] + left) & 0xFF
        elif ftype == 2:
            row_buf = bytearray(stride)
            for i in range(stride):
                row_buf[i] = (cur[i] + prev[i]) & 0xFF
        elif ftype == 3:
            row_buf = bytearray(stride)
            for i in range(stride):
                left = row_buf[i - bpp] if i >= bpp else 0
                row_buf[i] = (cur[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:
            row_buf = bytearray(stride)
            for i in range(stride):
                left = row_buf[i - bpp] if i >= bpp else 0
                up = prev[i]
                up_left = prev[i - bpp] if i >= bpp else 0
                p = left + up - up_left
                pa, pb, pc = abs(p - left), abs(p - up), abs(p - up_left)
                pr = left if (pa <= pb and pa <= pc) else (up if pb <= pc else up_left)
                row_buf[i] = (cur[i] + pr) & 0xFF
        else:
            raise ValueError(f"Invalid PNG scanline filter type {ftype}.")
        recon_all[out_off : out_off + stride] = row_buf
        prev = row_buf
        out_off += stride

    n_pixels = width * height
    if color_type == 2:
        mean_r = sum(recon_all[0::3]) / n_pixels
        mean_g = sum(recon_all[1::3]) / n_pixels
        mean_b = sum(recon_all[2::3]) / n_pixels
        mean_y = 0.2126 * mean_r + 0.7152 * mean_g + 0.0722 * mean_b
    elif color_type == 6:
        alphas = recon_all[3::4]
        if alphas == b"\xff" * n_pixels:
            mean_r = sum(recon_all[0::4]) / n_pixels
            mean_g = sum(recon_all[1::4]) / n_pixels
            mean_b = sum(recon_all[2::4]) / n_pixels
            mean_y = 0.2126 * mean_r + 0.7152 * mean_g + 0.0722 * mean_b
        else:
            total_y = 0.0
            for r_c, g_c, b_c, a_c in zip(recon_all[0::4], recon_all[1::4], recon_all[2::4], alphas):
                total_y += (0.2126 * r_c + 0.7152 * g_c + 0.0722 * b_c) * (a_c / 255.0)
            mean_y = total_y / n_pixels
    elif color_type == 0:
        mean_y = sum(recon_all) / n_pixels
    elif color_type == 4:
        total_y = sum(g_c * (a_c / 255.0) for g_c, a_c in zip(recon_all[0::2], recon_all[1::2]))
        mean_y = total_y / n_pixels
    else:
        assert palette is not None
        pal_y = [
            (0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2])
            * ((trns_alpha[idx] / 255.0) if (trns_alpha is not None and idx < len(trns_alpha)) else 1.0)
            for idx, rgb in enumerate(palette)
        ]
        total_y = 0.0
        for idx_byte in recon_all:
            if idx_byte >= len(pal_y):
                raise ValueError(f"Palette index {idx_byte} out of bounds for PLTE size {len(pal_y)}.")
            total_y += pal_y[idx_byte]
        mean_y = total_y / n_pixels

    return {
        "width": width,
        "height": height,
        "bit_depth": bit_depth,
        "color_type": color_type,
        "channels": bpp,
        "mean_y": mean_y,
        "mean_y_normalized": mean_y / 255.0,
    }

def _dot3(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross3(a: Vec3, b: Vec3) -> Vec3:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _norm3(v: Vec3) -> Vec3:
    length = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    if length <= 1e-15:
        return (0.0, 0.0, 0.0)
    return (v[0] / length, v[1] / length, v[2] / length)


def _snap_cos_sin_deg(deg: float) -> tuple[float, float]:
    q = round(deg / 90.0)
    if abs(deg - q * 90.0) < 1e-9:
        mod = int(q) % 4
        if mod == 0:
            return 1.0, 0.0
        if mod == 1:
            return 0.0, 1.0
        if mod == 2:
            return -1.0, 0.0
        return 0.0, -1.0
    rad = math.radians(deg)
    return math.cos(rad), math.sin(rad)


def _matmul3(a: Mat3, b: Mat3) -> Mat3:
    return tuple(
        tuple(sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3))
        for i in range(3)
    )  # type: ignore[return-value]


def _matvec3(m: Mat3, v: Vec3) -> Vec3:
    return (
        m[0][0] * v[0] + m[0][1] * v[1] + m[0][2] * v[2],
        m[1][0] * v[0] + m[1][1] * v[1] + m[1][2] * v[2],
        m[2][0] * v[0] + m[2][1] * v[1] + m[2][2] * v[2],
    )


def _euler_matrix_deg(rot_deg: Vec3, order: str = "yxz") -> Mat3:
    cx, sx = _snap_cos_sin_deg(rot_deg[0])
    cy, sy = _snap_cos_sin_deg(rot_deg[1])
    cz, sz = _snap_cos_sin_deg(rot_deg[2])
    rx: Mat3 = ((1.0, 0.0, 0.0), (0.0, cx, -sx), (0.0, sx, cx))
    ry: Mat3 = ((cy, 0.0, sy), (0.0, 1.0, 0.0), (-sy, 0.0, cy))
    rz: Mat3 = ((cz, -sz, 0.0), (sz, cz, 0.0), (0.0, 0.0, 1.0))
    if order.lower() == "xyz":
        return _matmul3(_matmul3(rx, ry), rz)
    return _matmul3(_matmul3(ry, rx), rz)


def _populate_part_geometry(part: PartRecord) -> None:
    sx, sy, sz = part.size
    hx, hy, hz = sx * 0.5, sy * 0.5, sz * 0.5
    px, py, pz = part.position
    rot_mat = part.rot_matrix if part.rot_matrix is not None else _euler_matrix_deg(part.rotation_deg, part.rotation_order)

    def to_world(local_pt: Vec3) -> Vec3:
        rv = _matvec3(rot_mat, local_pt)
        return (px + rv[0], py + rv[1], pz + rv[2])

    local_faces: list[tuple[Vec3, list[Vec3]]] = []
    shape_norm = part.shape.strip().lower()
    if "wedge" in shape_norm and sx > 0.0 and sy > 0.0 and sz > 0.0:
        hypot_yz = math.hypot(sy, sz)
        slope_n: Vec3 = (0.0, sz / hypot_yz, -sy / hypot_yz)
        local_faces = [
            ((0.0, -1.0, 0.0), [(-hx, -hy, -hz), (hx, -hy, -hz), (hx, -hy, hz), (-hx, -hy, hz)]),
            ((0.0, 0.0, 1.0), [(-hx, -hy, hz), (hx, -hy, hz), (hx, hy, hz), (-hx, hy, hz)]),
            ((-1.0, 0.0, 0.0), [(-hx, -hy, -hz), (-hx, -hy, hz), (-hx, hy, hz)]),
            ((1.0, 0.0, 0.0), [(hx, -hy, -hz), (hx, hy, hz), (hx, -hy, hz)]),
            (slope_n, [(-hx, -hy, -hz), (hx, -hy, -hz), (hx, hy, hz), (-hx, hy, hz)]),
        ]
    else:
        if sy > 0.0 and sz > 0.0:
            local_faces.append(((1.0, 0.0, 0.0), [(hx, -hy, -hz), (hx, hy, -hz), (hx, hy, hz), (hx, -hy, hz)]))
            local_faces.append(((-1.0, 0.0, 0.0), [(-hx, -hy, -hz), (-hx, -hy, hz), (-hx, hy, hz), (-hx, hy, -hz)]))
        if sx > 0.0 and sz > 0.0:
            local_faces.append(((0.0, 1.0, 0.0), [(-hx, hy, -hz), (-hx, hy, hz), (hx, hy, hz), (hx, hy, -hz)]))
            local_faces.append(((0.0, -1.0, 0.0), [(-hx, -hy, -hz), (hx, -hy, -hz), (hx, -hy, hz), (-hx, -hy, hz)]))
        if sx > 0.0 and sy > 0.0:
            local_faces.append(((0.0, 0.0, 1.0), [(-hx, -hy, hz), (hx, -hy, hz), (hx, hy, hz), (-hx, hy, hz)]))
            local_faces.append(((0.0, 0.0, -1.0), [(-hx, -hy, -hz), (-hx, hy, -hz), (hx, hy, -hz), (hx, -hy, -hz)]))

    all_world_pts: list[Vec3] = []
    built_faces: list[FacePolygon] = []
    for loc_n, loc_verts in local_faces:
        wn = _norm3(_matvec3(rot_mat, loc_n))
        wverts = [to_world(v) for v in loc_verts]
        all_world_pts.extend(wverts)
        offset = _dot3(wn, wverts[0])
        built_faces.append(FacePolygon(normal=wn, offset=offset, vertices=wverts))

    if not all_world_pts:
        corners = [
            to_world((sx_s * hx, sy_s * hy, sz_s * hz))
            for sx_s in (-1.0, 1.0)
            for sy_s in (-1.0, 1.0)
            for sz_s in (-1.0, 1.0)
        ]
        all_world_pts = corners

    part.aabb_min = (
        min(p[0] for p in all_world_pts),
        min(p[1] for p in all_world_pts),
        min(p[2] for p in all_world_pts),
    )
    part.aabb_max = (
        max(p[0] for p in all_world_pts),
        max(p[1] for p in all_world_pts),
        max(p[2] for p in all_world_pts),
    )
    part.faces = built_faces


def _signed_area_2d(poly: Sequence[tuple[float, float]]) -> float:
    n = len(poly)
    if n < 3:
        return 0.0
    acc = 0.0
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        acc += x1 * y2 - x2 * y1
    return 0.5 * acc


def _clip_convex_polygons_2d(
    subject: list[tuple[float, float]],
    clipper: list[tuple[float, float]],
) -> list[tuple[float, float]]:
    if _signed_area_2d(subject) < 0.0:
        subject = list(reversed(subject))
    if _signed_area_2d(clipper) < 0.0:
        clipper = list(reversed(clipper))
    if abs(_signed_area_2d(subject)) <= 1e-12 or abs(_signed_area_2d(clipper)) <= 1e-12:
        return []

    output = list(subject)
    eps = 1e-11
    for idx in range(len(clipper)):
        if not output:
            break
        cp1 = clipper[idx]
        cp2 = clipper[(idx + 1) % len(clipper)]
        dx = cp2[0] - cp1[0]
        dy = cp2[1] - cp1[1]

        def inside(pt: tuple[float, float]) -> bool:
            return (dx * (pt[1] - cp1[1]) - dy * (pt[0] - cp1[0])) >= -eps

        def intersect(s: tuple[float, float], e: tuple[float, float]) -> tuple[float, float]:
            sx_d = e[0] - s[0]
            sy_d = e[1] - s[1]
            denom = dx * sy_d - dy * sx_d
            if abs(denom) <= 1e-15:
                return e
            t = (dx * (cp1[1] - s[1]) - dy * (cp1[0] - s[0])) / denom
            t = max(0.0, min(1.0, t))
            return (s[0] + t * sx_d, s[1] + t * sy_d)

        input_list = output
        output = []
        prev_pt = input_list[-1]
        prev_in = inside(prev_pt)
        for cur_pt in input_list:
            cur_in = inside(cur_pt)
            if cur_in:
                if not prev_in:
                    output.append(intersect(prev_pt, cur_pt))
                output.append(cur_pt)
            elif prev_in:
                output.append(intersect(prev_pt, cur_pt))
            prev_pt = cur_pt
            prev_in = cur_in
    return output


def _face_label(normal: Vec3) -> str:
    axes = (("+X", (1.0, 0.0, 0.0)), ("-X", (-1.0, 0.0, 0.0)), ("+Y", (0.0, 1.0, 0.0)), ("-Y", (0.0, -1.0, 0.0)), ("+Z", (0.0, 0.0, 1.0)), ("-Z", (0.0, 0.0, -1.0)))
    for name, ref in axes:
        if _dot3(normal, ref) > 0.9995:
            return name
    return f"normal({normal[0]:.3f},{normal[1]:.3f},{normal[2]:.3f})"


def _coplanar_face_overlap(
    face_a: FacePolygon,
    face_b: FacePolygon,
    coplanar_eps: float,
    min_area: float,
) -> tuple[str, float, float] | None:
    if _dot3(face_a.normal, face_b.normal) < 1.0 - 1e-4:
        return None
    delta = abs(face_a.offset - _dot3(face_a.normal, face_b.vertices[0]))
    if delta >= coplanar_eps:
        return None

    n = face_a.normal
    ref: Vec3 = (1.0, 0.0, 0.0) if abs(n[0]) < 0.9 else (0.0, 1.0, 0.0)
    u = _norm3(_cross3(n, ref))
    v = _cross3(n, u)
    poly_a = [(_dot3(pt, u), _dot3(pt, v)) for pt in face_a.vertices]
    poly_b = [(_dot3(pt, u), _dot3(pt, v)) for pt in face_b.vertices]
    clipped = _clip_convex_polygons_2d(poly_a, poly_b)
    area = abs(_signed_area_2d(clipped))
    if area <= min_area:
        return None
    return (_face_label(n), delta, area)


def _aabbs_could_coplanar_overlap(a: PartRecord, b: PartRecord, eps: float) -> bool:
    return (
        a.aabb_min[0] <= b.aabb_max[0] + eps
        and b.aabb_min[0] <= a.aabb_max[0] + eps
        and a.aabb_min[1] <= b.aabb_max[1] + eps
        and b.aabb_min[1] <= a.aabb_max[1] + eps
        and a.aabb_min[2] <= b.aabb_max[2] + eps
        and b.aabb_min[2] <= a.aabb_max[2] + eps
    )


def _normalize_color(val: Any) -> str | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, int) and 0 <= val <= 0xFFFFFF:
        return f"#{val:06x}"
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return None
        m_hex = re.fullmatch(r"#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})", s)
        if m_hex and (s.startswith("#") or len(m_hex.group(1)) == 6):
            h = m_hex.group(1).lower()
            if len(h) == 3:
                h = "".join(ch * 2 for ch in h)
            elif len(h) == 8:
                h = h[:6]
            return f"#{h}"
        m_rgb = re.fullmatch(
            r"rgba?\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})(?:\s*,\s*[^)]+)?\s*\)",
            s,
            flags=re.IGNORECASE,
        )
        if m_rgb:
            r, g, b = (max(0, min(255, int(m_rgb.group(i)))) for i in (1, 2, 3))
            return f"#{r:02x}{g:02x}{b:02x}"
        bc_clean = re.sub(r"^brickcolor\.new\(\s*['\"](.*?)['\"]\s*\)$", r"\1", s, flags=re.IGNORECASE)
        bc_key = " ".join(bc_clean.lower().split())
        if bc_key in _BRICKCOLOR_ALIASES:
            return _BRICKCOLOR_ALIASES[bc_key]
        return bc_key
    if isinstance(val, (list, tuple)) and len(val) in (3, 4) and all(_is_finite_num(x) for x in val[:3]):
        c0, c1, c2 = float(val[0]), float(val[1]), float(val[2])
        if 0.0 <= min(c0, c1, c2) and max(c0, c1, c2) <= 1.0 and (
            any(isinstance(x, float) for x in val[:3]) or max(c0, c1, c2) <= 1.0
        ):
            r, g, b = round(c0 * 255.0), round(c1 * 255.0), round(c2 * 255.0)
        else:
            r, g, b = round(c0), round(c1), round(c2)
        r, g, b = max(0, min(255, r)), max(0, min(255, g)), max(0, min(255, b))
        return f"#{r:02x}{g:02x}{b:02x}"
    if isinstance(val, dict):
        for keys in (("r", "g", "b"), ("R", "G", "B")):
            if all(k in val and _is_finite_num(val[k]) for k in keys):
                return _normalize_color([val[k] for k in keys])
    return str(val).strip().lower() or None


def _normalize_material(val: Any) -> str | None:
    if val is None or isinstance(val, bool):
        return None
    s = str(val).strip()
    if not s:
        return None
    s = re.sub(r"^enum\.material\.", "", s, flags=re.IGNORECASE)
    s = re.sub(r"[\s_-]+", "", s).lower()
    return s or None


def _match_structural_keyword(name: str) -> str | None:
    cleaned = name.strip()
    if not cleaned:
        return None
    raw_segments = [seg for seg in re.split(r"[^A-Za-z]+", cleaned) if seg]
    tokens: list[str] = []
    for seg in raw_segments:
        if seg.lower() == "cframe":
            continue
        camel_split = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", seg)
        camel_split = re.sub(r"([a-z])([A-Z])", r"\1 \2", camel_split)
        for sub in camel_split.split():
            tokens.append(sub.lower())
    for i in range(len(tokens) - 1):
        if tokens[i] == "door" and tokens[i + 1] in ("frame", "frames"):
            return "doorframe"
    for tok in tokens:
        if tok in _STRUCTURAL_TOKEN_MAP:
            return _STRUCTURAL_TOKEN_MAP[tok]
    return None


def _parse_vec3(val: Any) -> Vec3 | None:
    if isinstance(val, (list, tuple)) and len(val) == 3 and all(_is_finite_num(x) for x in val):
        return (float(val[0]), float(val[1]), float(val[2]))
    if isinstance(val, dict):
        for keys in (("x", "y", "z"), ("X", "Y", "Z")):
            if all(k in val and _is_finite_num(val[k]) for k in keys):
                return (float(val[keys[0]]), float(val[keys[1]]), float(val[keys[2]]))
    return None

def _get_ci(d: dict[str, Any], *candidates: str) -> tuple[bool, Any]:
    lower_map = {str(k).lower(): v for k, v in d.items()}
    for cand in candidates:
        cl = cand.lower()
        if cl in lower_map:
            return True, lower_map[cl]
    return False, None


def _parse_json_scene(
    raw_text: str,
    source_label: str,
    errors: list[str],
) -> tuple[list[PartRecord], set[str]]:
    try:
        data = json.loads(raw_text, parse_constant=_reject_nonstandard_json_constant)
    except Exception as exc:
        errors.append(f"[INVALID_JSON] Invalid JSON in {source_label}: {exc}")
        return [], set()

    if _contains_nonfinite_float(data):
        errors.append(f"[INVALID_JSON] Non-finite float (NaN/Infinity) in {source_label}.")
        return [], set()

    parts: list[PartRecord] = []
    constrained_refs: set[str] = set()
    attachment_host: dict[str, str] = {}
    deferred_constraints: list[tuple[dict[str, Any], str | None]] = []

    def mark_ref(ref_val: Any) -> None:
        if isinstance(ref_val, str) and ref_val.strip():
            s = ref_val.strip()
            constrained_refs.add(s)
            constrained_refs.add(s.lower())
            if "." in s:
                prefix = s.split(".", 1)[0].strip()
                if prefix:
                    constrained_refs.add(prefix)
                    constrained_refs.add(prefix.lower())
            if "/" in s:
                prefix = s.split("/", 1)[0].strip()
                if prefix:
                    constrained_refs.add(prefix)
                    constrained_refs.add(prefix.lower())
        elif isinstance(ref_val, dict):
            for k in ("part", "parent", "name", "id", "target"):
                found, sub = _get_ci(ref_val, k)
                if found and isinstance(sub, str) and sub.strip():
                    mark_ref(sub)

    def visit_node(node: Any, parent_part_key: str | None = None) -> None:
        if isinstance(node, list):
            for item in node:
                visit_node(item, parent_part_key)
            return
        if not isinstance(node, dict):
            return

        _, cls_raw = _get_ci(node, "class_name", "className", "class", "type")
        cls_norm = str(cls_raw).strip().lower() if isinstance(cls_raw, str) else ""
        _, name_raw = _get_ci(node, "name", "id", "label")
        node_name = str(name_raw).strip() if isinstance(name_raw, str) and str(name_raw).strip() else ""
        _, id_raw = _get_ci(node, "id", "uid", "uuid")
        node_id = str(id_raw).strip() if isinstance(id_raw, str) and str(id_raw).strip() else node_name

        if cls_norm == "attachment":
            _, p_explicit = _get_ci(node, "parent", "part", "host")
            host = str(p_explicit).strip() if isinstance(p_explicit, str) and p_explicit.strip() else parent_part_key
            if host:
                for key_alias in {node_name, node_id}:
                    if key_alias:
                        attachment_host[key_alias] = host
                        attachment_host[key_alias.lower()] = host
            return

        if cls_norm in CONSTRAINT_CLASSES:
            deferred_constraints.append((node, parent_part_key))
            return

        for list_key in ("constraints", "joints", "welds"):
            has_c, c_list = _get_ci(node, list_key)
            if has_c and isinstance(c_list, list):
                for c_item in c_list:
                    if isinstance(c_item, dict):
                        deferred_constraints.append((c_item, node_id or node_name or parent_part_key))
                    elif isinstance(c_item, str) and c_item.strip().lower() in CONSTRAINT_CLASSES:
                        if node_name:
                            mark_ref(node_name)
                        if node_id:
                            mark_ref(node_id)

        has_pos, pos_raw = _get_ci(node, "position", "location", "cframe_position", "center")
        has_size, size_raw = _get_ci(node, "size", "dimensions", "scale", "extents")
        has_bbox, bbox_raw = _get_ci(node, "aabb", "bbox", "bounds")

        pos_vec: Vec3 | None = _parse_vec3(pos_raw) if has_pos else None
        size_vec: Vec3 | None = _parse_vec3(size_raw) if has_size else None

        if (pos_vec is None or size_vec is None) and has_bbox:
            bmin: Vec3 | None = None
            bmax: Vec3 | None = None
            if isinstance(bbox_raw, dict):
                _, raw_min = _get_ci(bbox_raw, "min")
                _, raw_max = _get_ci(bbox_raw, "max")
                bmin, bmax = _parse_vec3(raw_min), _parse_vec3(raw_max)
            elif isinstance(bbox_raw, (list, tuple)) and len(bbox_raw) == 2:
                bmin, bmax = _parse_vec3(bbox_raw[0]), _parse_vec3(bbox_raw[1])
            if bmin is not None and bmax is not None:
                pos_vec = ((bmin[0] + bmax[0]) * 0.5, (bmin[1] + bmax[1]) * 0.5, (bmin[2] + bmax[2]) * 0.5)
                size_vec = (bmax[0] - bmin[0], bmax[1] - bmin[1], bmax[2] - bmin[2])

        current_part_key = parent_part_key
        if has_pos or has_size or has_bbox:
            part_idx = len(parts)
            eff_name = node_name or f"Part_{part_idx}"
            eff_id = node_id or eff_name
            if pos_vec is None or size_vec is None:
                errors.append(
                    f"[INVALID_PART_GEOMETRY] Part {eff_name!r} in {source_label} has invalid position or size."
                )
            elif any(d < 0.0 for d in size_vec):
                errors.append(
                    f"[INVALID_PART_GEOMETRY] Part {eff_name!r} in {source_label} has negative size {size_vec}."
                )
            else:
                has_rot, rot_raw = _get_ci(node, "orientation", "rotation", "euler_deg", "angles_deg")
                rot_vec = _parse_vec3(rot_raw) if has_rot else None
                rot_order = "yxz" if _get_ci(node, "orientation")[0] else "xyz"
                _, shape_raw = _get_ci(node, "shape", "mesh_type", "geometry")
                shape_str = str(shape_raw or cls_raw or "block")

                has_tr, tr_raw = _get_ci(node, "transparency")
                has_op, op_raw = _get_ci(node, "opacity")
                if has_tr and _is_finite_num(tr_raw):
                    transparency = float(tr_raw)
                elif has_op and _is_finite_num(op_raw):
                    transparency = 1.0 - float(op_raw)
                else:
                    transparency = 0.0

                _, col_raw = _get_ci(node, "color", "brick_color", "brickColor", "albedo")
                _, mat_raw = _get_ci(node, "material", "shader")

                has_anc, anc_raw = _get_ci(node, "anchored", "is_anchored", "static")
                anchored_val: bool | None = anc_raw if (has_anc and isinstance(anc_raw, bool)) else None

                inline_con = False
                for flag_key in ("welded", "hinged", "motor6d", "has_weld", "has_hinge"):
                    has_f, f_val = _get_ci(node, flag_key)
                    if has_f and f_val is True:
                        inline_con = True
                has_cs, cs_val = _get_ci(node, "constraint", "joint_type")
                if has_cs and isinstance(cs_val, str) and cs_val.strip().lower() in CONSTRAINT_CLASSES:
                    inline_con = True

                rec = PartRecord(
                    index=part_idx,
                    part_id=eff_id,
                    name=eff_name,
                    var_name=None,
                    shape=shape_str,
                    position=pos_vec,
                    size=size_vec,
                    rotation_deg=rot_vec or (0.0, 0.0, 0.0),
                    rotation_order=rot_order,
                    color=_normalize_color(col_raw),
                    material=_normalize_material(mat_raw),
                    transparency=transparency,
                    anchored=anchored_val,
                    has_inline_constraint=inline_con,
                )
                _populate_part_geometry(rec)
                parts.append(rec)
                current_part_key = eff_id

        for container_key in ("parts", "objects", "meshes", "instances", "children", "nodes"):
            has_sub, sub_nodes = _get_ci(node, container_key)
            if has_sub and isinstance(sub_nodes, (list, dict)):
                visit_node(sub_nodes, current_part_key)

    visit_node(data, None)

    for c_node, owner_part in deferred_constraints:
        _, c_type = _get_ci(c_node, "type", "class_name", "className", "class", "constraint")
        if c_type is not None:
            c_norm = str(c_type).strip().lower()
            if c_norm and c_norm not in CONSTRAINT_CLASSES:
                continue
        referenced_any = False
        for pk in ("part0", "part1", "part_a", "part_b", "from", "to", "target", "parent"):
            found, pval = _get_ci(c_node, pk)
            if found and pval is not None:
                mark_ref(pval)
                referenced_any = True
        for ak in ("attachment0", "attachment1", "att0", "att1"):
            found, aval = _get_ci(c_node, ak)
            if found and aval is not None:
                referenced_any = True
                if isinstance(aval, str) and aval.strip():
                    host = attachment_host.get(aval.strip()) or attachment_host.get(aval.strip().lower())
                    if host:
                        mark_ref(host)
                    else:
                        mark_ref(aval)
                else:
                    mark_ref(aval)
        if owner_part and (referenced_any or _get_ci(c_node, "part0")[0] is False):
            mark_ref(owner_part)

    return parts, constrained_refs


def _strip_luau_comments(src: str) -> str:
    out: list[str] = []
    n = len(src)
    i = 0
    while i < n:
        if src[i : i + 2] == "--":
            m_long = re.match(r"\[(=*)\[", src[i + 2 :])
            if m_long:
                close_tok = f"]{m_long.group(1)}]"
                start_body = i + 2 + m_long.end()
                end_idx = src.find(close_tok, start_body)
                if end_idx == -1:
                    nl_count = src[i:].count("\n")
                    out.append("\n" * nl_count)
                    break
                nl_count = src[i : end_idx + len(close_tok)].count("\n")
                out.append("\n" * nl_count if nl_count else " ")
                i = end_idx + len(close_tok)
                continue
            nl_pos = src.find("\n", i + 2)
            if nl_pos == -1:
                break
            out.append("\n")
            i = nl_pos + 1
            continue
        if src[i] in ("'", '"'):
            quote = src[i]
            out.append(quote)
            i += 1
            while i < n:
                ch = src[i]
                out.append(ch)
                i += 1
                if ch == "\\" and i < n:
                    out.append(src[i])
                    i += 1
                elif ch == quote:
                    break
            continue
        if src[i] == "[":
            m_str = re.match(r"\[(=*)\[", src[i:])
            if m_str:
                close_tok = f"]{m_str.group(1)}]"
                end_idx = src.find(close_tok, i + m_str.end())
                if end_idx == -1:
                    out.append(src[i:])
                    break
                out.append(src[i : end_idx + len(close_tok)])
                i = end_idx + len(close_tok)
                continue
        out.append(src[i])
        i += 1
    return "".join(out)

def _split_top_level(expr: str, seps: str = ",") -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    depth_paren = 0
    depth_brace = 0
    depth_brack = 0
    i = 0
    n = len(expr)
    while i < n:
        ch = expr[i]
        if ch in ("'", '"'):
            quote = ch
            buf.append(ch)
            i += 1
            while i < n:
                c2 = expr[i]
                buf.append(c2)
                i += 1
                if c2 == "\\" and i < n:
                    buf.append(expr[i])
                    i += 1
                elif c2 == quote:
                    break
            continue
        if ch == "(":
            depth_paren += 1
        elif ch == ")":
            depth_paren = max(0, depth_paren - 1)
        elif ch == "{":
            depth_brace += 1
        elif ch == "}":
            depth_brace = max(0, depth_brace - 1)
        elif ch == "[":
            depth_brack += 1
        elif ch == "]":
            depth_brack = max(0, depth_brack - 1)
        if depth_paren == 0 and depth_brace == 0 and depth_brack == 0 and ch in seps:
            parts.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def _eval_luau_num(expr: str, consts: dict[str, float]) -> float | None:
    s = expr.strip()
    if not s:
        return None
    s = re.sub(r"\bmath\.pi\b", repr(math.pi), s)
    s = re.sub(r"\bmath\.rad\b", "_rad", s)
    s = re.sub(r"\bmath\.deg\b", "_deg", s)
    s = re.sub(r"\bmath\.abs\b", "_abs", s)
    s = re.sub(r"\bmath\.sqrt\b", "_sqrt", s)
    try:
        tree = ast.parse(s, mode="eval")
    except SyntaxError:
        return None

    def _eval_node(node: ast.AST) -> float | None:
        if isinstance(node, ast.Expression):
            return _eval_node(node.body)
        if isinstance(node, ast.Constant) and _is_finite_num(node.value):
            return float(node.value)
        if isinstance(node, ast.Name):
            return consts.get(node.id)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            val = _eval_node(node.operand)
            if val is None:
                return None
            return val if isinstance(node.op, ast.UAdd) else -val
        if isinstance(node, ast.BinOp):
            lv = _eval_node(node.left)
            rv = _eval_node(node.right)
            if lv is None or rv is None:
                return None
            if isinstance(node.op, ast.Add):
                res = lv + rv
            elif isinstance(node.op, ast.Sub):
                res = lv - rv
            elif isinstance(node.op, ast.Mult):
                res = lv * rv
            elif isinstance(node.op, ast.Div):
                if abs(rv) <= 1e-15:
                    return None
                res = lv / rv
            elif isinstance(node.op, ast.Mod):
                if abs(rv) <= 1e-15:
                    return None
                res = lv % rv
            elif isinstance(node.op, ast.Pow):
                if abs(rv) > 16:
                    return None
                res = float(lv**rv)
            else:
                return None
            return res if _is_finite_num(res) else None
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and len(node.args) == 1 and not node.keywords:
            arg_v = _eval_node(node.args[0])
            if arg_v is None:
                return None
            fn = node.func.id
            if fn == "_rad":
                return math.radians(arg_v)
            if fn == "_deg":
                return math.degrees(arg_v)
            if fn == "_abs":
                return abs(arg_v)
            if fn == "_sqrt" and arg_v >= 0.0:
                return math.sqrt(arg_v)
        return None

    out = _eval_node(tree)
    return out if (out is not None and _is_finite_num(out)) else None


def _eval_luau_vec3(
    expr: str,
    consts: dict[str, float],
    vec_consts: dict[str, Vec3],
) -> Vec3 | None:
    s = expr.strip()
    if s in vec_consts:
        return vec_consts[s]
    builtins: dict[str, Vec3] = {
        "Vector3.zero": (0.0, 0.0, 0.0),
        "Vector3.one": (1.0, 1.0, 1.0),
        "Vector3.xAxis": (1.0, 0.0, 0.0),
        "Vector3.yAxis": (0.0, 1.0, 0.0),
        "Vector3.zAxis": (0.0, 0.0, 1.0),
    }
    if s in builtins:
        return builtins[s]
    m_v = re.match(r"^Vector3\.new\s*\((.*)\)$", s, flags=re.DOTALL)
    inner = m_v.group(1) if m_v else (s[1:-1] if (s.startswith("{") and s.endswith("}")) else None)
    if inner is None:
        return None
    args = _split_top_level(inner, ",")
    if len(args) == 0 and m_v:
        return (0.0, 0.0, 0.0)
    if len(args) != 3:
        return None
    vals = [_eval_luau_num(a, consts) for a in args]
    if any(v is None for v in vals):
        return None
    return (float(vals[0]), float(vals[1]), float(vals[2]))  # type: ignore[arg-type]


def _eval_luau_cframe(
    expr: str,
    consts: dict[str, float],
    vec_consts: dict[str, Vec3],
) -> tuple[Vec3 | None, Vec3 | None, str, Mat3 | None]:
    factors = _split_top_level(expr.strip(), "*")
    pos: Vec3 | None = None
    rot_deg: Vec3 | None = None
    rot_order = "xyz"
    rot_mat: Mat3 | None = None
    for fac in factors:
        f = fac.strip()
        m_cf = re.match(r"^CFrame\.new\s*\((.*)\)$", f, flags=re.DOTALL)
        if m_cf:
            args = _split_top_level(m_cf.group(1), ",")
            if len(args) == 1:
                pos = _eval_luau_vec3(args[0], consts, vec_consts)
            elif len(args) == 12:
                vals12 = [_eval_luau_num(a, consts) for a in args]
                if all(v is not None for v in vals12):
                    fv = [float(v) for v in vals12]  # type: ignore[arg-type]
                    pos = (fv[0], fv[1], fv[2])
                    rot_mat = (
                        (fv[3], fv[4], fv[5]),
                        (fv[6], fv[7], fv[8]),
                        (fv[9], fv[10], fv[11]),
                    )
            elif len(args) >= 3:
                vals = [_eval_luau_num(a, consts) for a in args[:3]]
                if all(v is not None for v in vals):
                    pos = (float(vals[0]), float(vals[1]), float(vals[2]))  # type: ignore[arg-type]
            continue
        m_ang = re.match(
            r"^CFrame\.(Angles|fromEulerAnglesXYZ|fromOrientation|fromEulerAnglesYXZ)\s*\((.*)\)$",
            f,
            flags=re.DOTALL,
        )
        if m_ang:
            kind = m_ang.group(1)
            args = _split_top_level(m_ang.group(2), ",")
            if len(args) == 3:
                vals = [_eval_luau_num(a, consts) for a in args]
                if all(v is not None for v in vals):
                    rot_deg = (
                        math.degrees(float(vals[0])),  # type: ignore[arg-type]
                        math.degrees(float(vals[1])),  # type: ignore[arg-type]
                        math.degrees(float(vals[2])),  # type: ignore[arg-type]
                    )
                    rot_order = "yxz" if kind in ("fromOrientation", "fromEulerAnglesYXZ") else "xyz"
                    next_m = _euler_matrix_deg(rot_deg, rot_order)
                    rot_mat = _matmul3(rot_mat, next_m) if rot_mat is not None else next_m
    return pos, rot_deg, rot_order, rot_mat


def _unquote_luau_str(expr: str) -> str | None:
    s = expr.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"'):
        return s[1:-1]
    return None


def _eval_luau_color(expr: str, consts: dict[str, float]) -> str | None:
    s = expr.strip()
    uq = _unquote_luau_str(s)
    if uq is not None:
        return _normalize_color(uq)
    m_rgb = re.match(r"^Color3\.fromRGB\s*\((.*)\)$", s, flags=re.DOTALL)
    if m_rgb:
        args = _split_top_level(m_rgb.group(1), ",")
        if len(args) == 3:
            vals = [_eval_luau_num(a, consts) for a in args]
            if all(v is not None for v in vals):
                r, g, b = (max(0, min(255, round(float(v)))) for v in vals)  # type: ignore[arg-type]
                return f"#{r:02x}{g:02x}{b:02x}"
    m_c3 = re.match(r"^Color3\.new\s*\((.*)\)$", s, flags=re.DOTALL)
    if m_c3:
        args = _split_top_level(m_c3.group(1), ",")
        if len(args) == 3:
            vals = [_eval_luau_num(a, consts) for a in args]
            if all(v is not None for v in vals):
                r, g, b = (max(0, min(255, round(float(v) * 255.0))) for v in vals)  # type: ignore[arg-type]
                return f"#{r:02x}{g:02x}{b:02x}"
    m_hex = re.match(r"^Color3\.fromHex\s*\((.*)\)$", s, flags=re.DOTALL)
    if m_hex:
        h_str = _unquote_luau_str(m_hex.group(1))
        if h_str is not None:
            return _normalize_color(h_str if h_str.startswith("#") else f"#{h_str}")
    m_bc = re.match(r"^BrickColor\.new\s*\((.*)\)$", s, flags=re.DOTALL)
    if m_bc:
        bc_str = _unquote_luau_str(m_bc.group(1))
        if bc_str is not None:
            return _normalize_color(bc_str)
    return None


def _eval_luau_material(expr: str) -> str | None:
    s = expr.strip()
    uq = _unquote_luau_str(s)
    if uq is not None:
        return _normalize_material(uq)
    m_mat = re.match(r"^Enum\.Material\.([A-Za-z0-9_]+)$", s)
    if m_mat:
        return _normalize_material(m_mat.group(1))
    return None


def _iter_luau_braces(clean_src: str) -> list[tuple[int, int, str]]:
    spans: list[tuple[int, int, str]] = []
    stack: list[int] = []
    i = 0
    n = len(clean_src)
    while i < n:
        ch = clean_src[i]
        if ch in ("'", '"'):
            quote = ch
            i += 1
            while i < n:
                c2 = clean_src[i]
                i += 1
                if c2 == "\\" and i < n:
                    i += 1
                elif c2 == quote:
                    break
            continue
        if ch == "{":
            stack.append(i)
        elif ch == "}" and stack:
            start = stack.pop()
            spans.append((start, i + 1, clean_src[start + 1 : i]))
        i += 1
    spans.sort(key=lambda item: item[0])
    return spans


def _parse_luau_kv_fields(body: str) -> dict[str, str]:
    kv: dict[str, str] = {}
    for item in _split_top_level(body, ",;"):
        m_kv = re.match(
            r"^(?:\[\s*['\"]([A-Za-z0-9_]+)['\"]\s*\]|([A-Za-z_][A-Za-z0-9_]*))\s*=\s*(.+)$",
            item,
            flags=re.DOTALL,
        )
        if m_kv:
            key = (m_kv.group(1) or m_kv.group(2)).strip()
            kv[key] = m_kv.group(3).strip()
    return kv

_LUAU_PART_CLASSES = frozenset(
    {"part", "wedgepart", "cornerwedgepart", "meshpart", "trusspart", "spawnlocation", "unionoperation", "partoperation"}
)


def _parse_luau_scene(
    raw_text: str,
    source_label: str,
    errors: list[str],
) -> tuple[list[PartRecord], set[str]]:
    clean = _strip_luau_comments(raw_text)
    consts: dict[str, float] = {}
    vec_consts: dict[str, Vec3] = {}

    scalar_assign_re = re.compile(r"^[ \t]*(?:local[ \t]+)?([A-Za-z_][A-Za-z0-9_]*)[ \t]*=[ \t]*([^\n;,]+)", re.MULTILINE)
    for _pass in range(2):
        for m_sc in scalar_assign_re.finditer(clean):
            vname, rhs = m_sc.group(1), m_sc.group(2).strip()
            num_v = _eval_luau_num(rhs, consts)
            if num_v is not None:
                consts[vname] = num_v
            else:
                vec_v = _eval_luau_vec3(rhs, consts, vec_consts)
                if vec_v is not None:
                    vec_consts[vname] = vec_v

    parts: list[PartRecord] = []
    var_to_part: dict[str, PartRecord] = {}
    constrained_refs: set[str] = set()
    attachment_parent: dict[str, str] = {}
    constraint_vars: dict[str, dict[str, str]] = {}
    inst_builders: dict[str, dict[str, Any]] = {}

    def mark_luau_ref(raw_ref: str) -> None:
        r = raw_ref.strip().strip("'\"")
        if not r or r.lower() in ("nil", "workspace", "script", "parent"):
            return
        if r in attachment_parent:
            r = attachment_parent[r]
        segs = [s.strip() for s in r.split(".") if s.strip() and s.strip().lower() not in ("workspace", "script", "game", "parent")]
        for candidate in [r] + segs:
            c = candidate.strip()
            if c:
                constrained_refs.add(c)
                constrained_refs.add(c.lower())
                if c in var_to_part:
                    p_rec = var_to_part[c]
                    constrained_refs.add(p_rec.name)
                    constrained_refs.add(p_rec.name.lower())
                    constrained_refs.add(p_rec.part_id)

    inst_re = re.compile(
        r"(?:local[ \t]+)?([A-Za-z_][A-Za-z0-9_]*)[ \t]*=[ \t]*Instance\.new\([ \t]*['\"]([A-Za-z0-9_]+)['\"](?:[ \t]*,[ \t]*([A-Za-z0-9_.]+))?[ \t]*\)"
    )
    for m_inst in inst_re.finditer(clean):
        var_n = m_inst.group(1)
        cls_n = m_inst.group(2).strip()
        cls_low = cls_n.lower()
        opt_parent = (m_inst.group(3) or "").strip()
        if cls_low in _LUAU_PART_CLASSES:
            inst_builders[var_n] = {
                "var_name": var_n,
                "name": var_n,
                "shape": "wedge" if "wedge" in cls_low else "block",
                "position": None,
                "size": None,
                "rotation_deg": (0.0, 0.0, 0.0),
                "rotation_order": "yxz",
                "rot_matrix": None,
                "color": None,
                "material": None,
                "transparency": 0.0,
                "anchored": None,
            }
        elif cls_low == "attachment":
            attachment_parent[var_n] = opt_parent
        elif cls_low in CONSTRAINT_CLASSES:
            constraint_vars[var_n] = {"parent": opt_parent}

    for start_idx, _end_idx, body in _iter_luau_braces(clean):
        kv = _parse_luau_kv_fields(body)
        if not kv:
            continue
        kv_low = {k.lower(): v for k, v in kv.items()}
        prefix = clean[max(0, start_idx - 160) : start_idx]
        m_bind = re.search(
            r"(?:local[ \t]+)?([A-Za-z_][A-Za-z0-9_]*)[ \t]*=[ \t]*(?:[A-Za-z0-9_.:]+[ \t]*\([ \t]*)?$",
            prefix,
        )
        bound_var = m_bind.group(1) if m_bind else None

        cls_expr = kv_low.get("classname") or kv_low.get("class_name") or kv_low.get("class") or kv_low.get("type")
        cls_uq = (_unquote_luau_str(cls_expr) or cls_expr or "").strip().lower() if cls_expr else ""
        if cls_uq in CONSTRAINT_CLASSES:
            c_entry = {k: v for k, v in kv_low.items()}
            constraint_vars[bound_var or f"_tbl_con_{start_idx}"] = c_entry
            continue

        has_size_k = any(k in kv_low for k in ("size", "dimensions", "scale"))
        has_pos_k = any(k in kv_low for k in ("position", "cframe", "location", "center"))
        if not (has_size_k and has_pos_k):
            continue

        size_expr = kv_low.get("size") or kv_low.get("dimensions") or kv_low.get("scale") or ""
        size_vec = _eval_luau_vec3(size_expr, consts, vec_consts)
        pos_vec: Vec3 | None = None
        rot_deg: Vec3 = (0.0, 0.0, 0.0)
        rot_order = "yxz"
        rot_mat_tbl: Mat3 | None = None
        if "position" in kv_low or "location" in kv_low or "center" in kv_low:
            p_expr = kv_low.get("position") or kv_low.get("location") or kv_low.get("center") or ""
            pos_vec = _eval_luau_vec3(p_expr, consts, vec_consts)
        if "cframe" in kv_low:
            cf_pos, cf_rot, cf_ord, cf_mat = _eval_luau_cframe(kv_low["cframe"], consts, vec_consts)
            if pos_vec is None:
                pos_vec = cf_pos
            if cf_rot is not None:
                rot_deg, rot_order = cf_rot, cf_ord
            if cf_mat is not None:
                rot_mat_tbl = cf_mat
        if "orientation" in kv_low or "rotation" in kv_low:
            r_expr = kv_low.get("orientation") or kv_low.get("rotation") or ""
            rv = _eval_luau_vec3(r_expr, consts, vec_consts)
            if rv is not None:
                rot_deg = rv
                rot_order = "yxz" if "orientation" in kv_low else "xyz"

        name_expr = kv_low.get("name") or kv_low.get("id")
        part_name = (_unquote_luau_str(name_expr) if name_expr else None) or bound_var or f"Part_{len(parts)}"
        if size_vec is None or pos_vec is None:
            errors.append(f"[INVALID_PART_GEOMETRY] Unable to evaluate Vector3 Size/Position for {part_name!r} in {source_label}.")
            continue
        if any(d < 0.0 for d in size_vec):
            errors.append(f"[INVALID_PART_GEOMETRY] Part {part_name!r} in {source_label} has negative Size {size_vec}.")
            continue

        tr_val = 0.0
        if "transparency" in kv_low:
            tn = _eval_luau_num(kv_low["transparency"], consts)
            if tn is not None:
                tr_val = tn
        anc_val: bool | None = None
        if "anchored" in kv_low:
            anc_s = kv_low["anchored"].strip().lower()
            if anc_s in ("true", "false"):
                anc_val = anc_s == "true"

        col_expr = kv_low.get("color") or kv_low.get("brickcolor") or kv_low.get("brick_color")
        mat_expr = kv_low.get("material")
        shape_expr = kv_low.get("shape") or cls_expr
        shape_str = (_unquote_luau_str(shape_expr) if shape_expr else None) or (shape_expr or "block")
        if "enum.parttype.wedge" in shape_str.lower():
            shape_str = "wedge"

        inline_con = False
        for ck in ("welded", "hinged", "motor6d"):
            if kv_low.get(ck, "").strip().lower() == "true":
                inline_con = True
        if "constraint" in kv_low:
            cuq = (_unquote_luau_str(kv_low["constraint"]) or kv_low["constraint"]).strip().lower()
            if cuq in CONSTRAINT_CLASSES:
                inline_con = True

        rec = PartRecord(
            index=len(parts),
            part_id=bound_var or part_name,
            name=part_name,
            var_name=bound_var,
            shape=shape_str,
            position=pos_vec,
            size=size_vec,
            rotation_deg=rot_deg,
            rotation_order=rot_order,
            color=_eval_luau_color(col_expr, consts) if col_expr else None,
            material=_eval_luau_material(mat_expr) if mat_expr else None,
            transparency=tr_val,
            anchored=anc_val,
            has_inline_constraint=inline_con,
            rot_matrix=rot_mat_tbl,
        )
        _populate_part_geometry(rec)
        parts.append(rec)
        if bound_var:
            var_to_part[bound_var] = rec

    prop_re = re.compile(r"^[ \t]*([A-Za-z_][A-Za-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_]*)[ \t]*=[ \t]*([^\n;]+)", re.MULTILINE)
    for m_pr in prop_re.finditer(clean):
        obj_var, prop_name, rhs_raw = m_pr.group(1), m_pr.group(2), m_pr.group(3).strip()
        rhs = rhs_raw.rstrip(",").strip()
        prop_low = prop_name.lower()

        if obj_var in attachment_parent and prop_low == "parent":
            attachment_parent[obj_var] = rhs
            continue
        if obj_var in constraint_vars:
            constraint_vars[obj_var][prop_low] = rhs
            continue
        if obj_var in inst_builders:
            b = inst_builders[obj_var]
            if prop_low == "name":
                uq = _unquote_luau_str(rhs)
                if uq:
                    b["name"] = uq
            elif prop_low == "size":
                b["size"] = _eval_luau_vec3(rhs, consts, vec_consts)
            elif prop_low == "position":
                b["position"] = _eval_luau_vec3(rhs, consts, vec_consts)
            elif prop_low == "cframe":
                cf_p, cf_r, cf_o, cf_m = _eval_luau_cframe(rhs, consts, vec_consts)
                if cf_p is not None:
                    b["position"] = cf_p
                if cf_r is not None:
                    b["rotation_deg"] = cf_r
                    b["rotation_order"] = cf_o
                if cf_m is not None:
                    b["rot_matrix"] = cf_m
            elif prop_low in ("orientation", "rotation"):
                rv = _eval_luau_vec3(rhs, consts, vec_consts)
                if rv is not None:
                    b["rotation_deg"] = rv
                    b["rotation_order"] = "yxz" if prop_low == "orientation" else "xyz"
            elif prop_low in ("color", "brickcolor"):
                b["color"] = _eval_luau_color(rhs, consts)
            elif prop_low == "material":
                b["material"] = _eval_luau_material(rhs)
            elif prop_low == "transparency":
                tn = _eval_luau_num(rhs, consts)
                if tn is not None:
                    b["transparency"] = tn
            elif prop_low == "anchored":
                if rhs.lower() in ("true", "false"):
                    b["anchored"] = rhs.lower() == "true"
            elif prop_low == "shape" and "wedge" in rhs.lower():
                b["shape"] = "wedge"
        elif obj_var in var_to_part:
            rec_existing = var_to_part[obj_var]
            if prop_low == "anchored" and rhs.lower() in ("true", "false"):
                rec_existing.anchored = rhs.lower() == "true"
            elif prop_low == "name":
                uq = _unquote_luau_str(rhs)
                if uq:
                    rec_existing.name = uq

    any_inst_anchored_true = any(b["anchored"] is True for b in inst_builders.values())
    for var_n, b in inst_builders.items():
        has_geom = b["size"] is not None and b["position"] is not None
        size_v: Vec3 = b["size"] if b["size"] is not None else (0.0, 0.0, 0.0)
        pos_v: Vec3 = b["position"] if b["position"] is not None else (0.0, 0.0, 0.0)
        if has_geom and any(d < 0.0 for d in size_v):
            errors.append(f"[INVALID_PART_GEOMETRY] Part {b['name']!r} in {source_label} has negative Size {size_v}.")
            continue
        eff_anchored = b["anchored"]
        if eff_anchored is None and any_inst_anchored_true:
            eff_anchored = False
        rec = PartRecord(
            index=len(parts),
            part_id=var_n,
            name=b["name"],
            var_name=var_n,
            shape=b["shape"],
            position=pos_v,
            size=size_v,
            rotation_deg=b["rotation_deg"],
            rotation_order=b["rotation_order"],
            color=b["color"],
            material=b["material"],
            transparency=float(b["transparency"]),
            anchored=eff_anchored,
            rot_matrix=b["rot_matrix"],
        )
        if has_geom:
            _populate_part_geometry(rec)
        parts.append(rec)
        var_to_part[var_n] = rec

    for _cvar, cfields in constraint_vars.items():
        referenced = False
        for key in ("part0", "part1", "part_a", "part_b", "attachment0", "attachment1", "att0", "att1"):
            if key in cfields and cfields[key]:
                mark_luau_ref(cfields[key])
                referenced = True
        if referenced and cfields.get("parent"):
            mark_luau_ref(cfields["parent"])

    helper_con_re = re.compile(
        r"(?<!Instance\.)\b([A-Za-z0-9_]*(?:weld|hinge|motor6d)[A-Za-z0-9_]*)\s*\(([^()\n]*)\)",
        re.IGNORECASE,
    )
    for m_hc in helper_con_re.finditer(clean):
        for arg_tok in _split_top_level(m_hc.group(2), ","):
            mark_luau_ref(arg_tok)

    return parts, constrained_refs


def _audit_single_scene(
    scene_path: Path,
    *,
    coplanar_eps: float,
    min_overlap_area: float,
    opaque_max_transparency: float,
    errors: list[str],
    z_hazards: list[dict[str, Any]],
    unanchored_parts: list[dict[str, Any]],
) -> tuple[int, int]:
    raw_text = scene_path.read_text(encoding="utf-8-sig", errors="replace")
    sfx = scene_path.suffix.lower()
    if sfx == ".json" or (sfx not in (".lua", ".luau") and raw_text.lstrip().startswith(("{", "["))):
        parts, constrained_refs = _parse_json_scene(raw_text, str(scene_path), errors)
    else:
        parts, constrained_refs = _parse_luau_scene(raw_text, str(scene_path), errors)

    opaque_parts = [p for p in parts if p.transparency < opaque_max_transparency and bool(p.faces)]

    for i in range(len(opaque_parts)):
        pa = opaque_parts[i]
        for j in range(i + 1, len(opaque_parts)):
            pb = opaque_parts[j]
            if pa.color == pb.color and pa.material == pb.material:
                continue
            if not _aabbs_could_coplanar_overlap(pa, pb, coplanar_eps):
                continue
            matched_faces: list[str] = []
            max_area = 0.0
            min_delta = float("inf")
            for fa in pa.faces:
                for fb in pb.faces:
                    hit = _coplanar_face_overlap(fa, fb, coplanar_eps, min_overlap_area)
                    if hit is not None:
                        lbl, delta, area = hit
                        if lbl not in matched_faces:
                            matched_faces.append(lbl)
                        if area > max_area:
                            max_area = area
                        if delta < min_delta:
                            min_delta = delta
            if matched_faces:
                hazard = {
                    "scene": str(scene_path),
                    "part_a": pa.name,
                    "part_b": pb.name,
                    "faces": matched_faces,
                    "max_overlap_area": round(max_area, 6),
                    "min_face_delta": round(min_delta, 6),
                    "color_a": pa.color,
                    "color_b": pb.color,
                    "material_a": pa.material,
                    "material_b": pb.material,
                }
                z_hazards.append(hazard)
                errors.append(
                    f"[COPLANAR_Z_FIGHTING_HAZARD] {scene_path.name}: parts {pa.name!r} and {pb.name!r} "
                    f"share coplanar face(s) {matched_faces} (delta={min_delta:.6f} < {coplanar_eps:g}, "
                    f"area={max_area:.4f} > {min_overlap_area:g}) with differing appearance "
                    f"(color: {pa.color!r} vs {pb.color!r}, material: {pa.material!r} vs {pb.material!r})."
                )

    for p in parts:
        kw = _match_structural_keyword(p.name)
        if kw is None or p.anchored is not False:
            continue
        aliases = {p.name, p.name.lower(), p.part_id, p.part_id.lower()}
        if p.var_name:
            aliases.add(p.var_name)
            aliases.add(p.var_name.lower())
        is_constrained = p.has_inline_constraint or bool(aliases.intersection(constrained_refs))
        if not is_constrained:
            entry = {
                "scene": str(scene_path),
                "name": p.name,
                "matched_keyword": kw,
                "anchored": p.anchored,
            }
            unanchored_parts.append(entry)
            errors.append(
                f"[UNANCHORED_STRUCTURAL_PART] {scene_path.name}: structural {kw} part {p.name!r} "
                "has Anchored == False without a WeldConstraint, HingeConstraint, or Motor6D attachment."
            )

    return len(parts), len(opaque_parts)


def audit_check_spatial_3d(
    target_path: Path | str | None = None,
    *,
    reference_images: Sequence[Path | str] = (),
    render_sheets: Sequence[Path | str] = (),
    min_mean_y: float = DEFAULT_MIN_MEAN_Y,
    coplanar_eps: float = DEFAULT_COPLANAR_EPS,
    min_overlap_area: float = DEFAULT_MIN_OVERLAP_AREA,
    opaque_max_transparency: float = DEFAULT_OPAQUE_MAX_TRANSPARENCY,
) -> dict[str, Any]:
    errors: list[str] = []
    z_hazards: list[dict[str, Any]] = []
    unanchored_parts: list[dict[str, Any]] = []
    ref_results: list[dict[str, Any]] = []
    sheet_results: list[dict[str, Any]] = []

    result: dict[str, Any] = {
        "command": "check-spatial-3d",
        "file": str(target_path) if target_path is not None else None,
        "min_mean_y": min_mean_y,
        "parts_checked": 0,
        "opaque_parts_checked": 0,
        "z_fighting_hazards": z_hazards,
        "unanchored_structural_parts": unanchored_parts,
        "reference_images_checked": ref_results,
        "render_sheets_checked": sheet_results,
        "passed": False,
        "errors": errors,
    }

    if not _is_finite_num(min_mean_y) or float(min_mean_y) < 0.0 or float(min_mean_y) > 255.0:
        errors.append(f"Invalid min_mean_y={min_mean_y!r}; must be a finite number in [0.0, 255.0].")
        return result

    effective_min_y = float(min_mean_y) * 255.0 if 0.0 < float(min_mean_y) < 1.0 else float(min_mean_y)
    result["min_mean_y"] = round(effective_min_y, 6)

    if target_path is None and not reference_images and not render_sheets:
        errors.append("No target_path, reference_images, or render_sheets provided to check-spatial-3d.")
        return result

    total_parts = 0
    total_opaque = 0
    if target_path is not None:
        tpath = Path(target_path)
        if not tpath.exists():
            errors.append(f"Target path not found: {tpath}")
        elif tpath.is_file():
            np_c, no_c = _audit_single_scene(
                tpath,
                coplanar_eps=coplanar_eps,
                min_overlap_area=min_overlap_area,
                opaque_max_transparency=opaque_max_transparency,
                errors=errors,
                z_hazards=z_hazards,
                unanchored_parts=unanchored_parts,
            )
            total_parts += np_c
            total_opaque += no_c
        elif tpath.is_dir():
            scene_files: list[Path] = []
            for root, dirs, filenames in os.walk(tpath):
                dirs[:] = sorted(d for d in dirs if d not in IGNORED_SCAN_DIRS)
                for fn in sorted(filenames):
                    fp = Path(root) / fn
                    if fp.suffix.lower() in (".json", ".lua", ".luau"):
                        scene_files.append(fp)
            if not scene_files:
                errors.append(f"No .json, .lua, or .luau scene files found in directory: {tpath}")
            for sf in scene_files:
                np_c, no_c = _audit_single_scene(
                    sf,
                    coplanar_eps=coplanar_eps,
                    min_overlap_area=min_overlap_area,
                    opaque_max_transparency=opaque_max_transparency,
                    errors=errors,
                    z_hazards=z_hazards,
                    unanchored_parts=unanchored_parts,
                )
                total_parts += np_c
                total_opaque += no_c

    result["parts_checked"] = total_parts
    result["opaque_parts_checked"] = total_opaque

    for ref_raw in reference_images:
        rpath = Path(ref_raw)
        exists_file = rpath.exists() and rpath.is_file()
        sz = rpath.stat().st_size if exists_file else 0
        ok = exists_file and sz > 0
        ref_results.append({"path": str(rpath), "exists": exists_file, "size_bytes": sz, "passed": ok})
        if not ok:
            reason = "does not exist or is not a file" if not exists_file else "is empty (0 bytes)"
            errors.append(f"[MISSING_3D_REFERENCE_IMAGE] Reference image {rpath} {reason}.")

    for sheet_raw in render_sheets:
        spath = Path(sheet_raw)
        exists_file = spath.exists() and spath.is_file()
        sz = spath.stat().st_size if exists_file else 0
        if not exists_file or sz == 0:
            sheet_results.append({"path": str(spath), "exists": exists_file, "size_bytes": sz, "passed": False})
            reason = "does not exist or is not a file" if not exists_file else "is empty (0 bytes)"
            errors.append(f"[MISSING_3D_REFERENCE_IMAGE] Render sheet {spath} {reason}.")
            continue
        try:
            info = inspect_png_luminance(spath)
        except Exception as exc:
            sheet_results.append({"path": str(spath), "exists": True, "size_bytes": sz, "passed": False, "error": str(exc)})
            errors.append(f"[INVALID_PNG_RENDER_SHEET] Render sheet {spath} failed PNG decode: {exc}")
            continue

        mean_y = float(info["mean_y"])
        passed_sheet = mean_y + 1e-9 >= effective_min_y
        sheet_results.append(
            {
                "path": str(spath),
                "width": info["width"],
                "height": info["height"],
                "channels": info["channels"],
                "color_type": info["color_type"],
                "mean_y": round(mean_y, 4),
                "mean_y_normalized": round(mean_y / 255.0, 6),
                "min_mean_y": round(effective_min_y, 4),
                "passed": passed_sheet,
            }
        )
        if not passed_sheet:
            errors.append(
                f"[DARK_CRUSHED_3D_RENDER] Render sheet {spath} has mean Rec. 709 luminance "
                f"Y={mean_y:.2f}/255 ({mean_y / 255.0:.4f}) < required min_mean_y={effective_min_y:.2f}/255."
            )

    result["passed"] = len(errors) == 0
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="check_spatial_3d.py",
        description="Audit 3D JSON/Luau scenes for coplanar Z-fighting, unanchored structural parts, and dark PNG renders.",
    )
    parser.add_argument("target_path", nargs="?", default=None, type=Path, help="Path to JSON scene, Luau script, or directory.")
    parser.add_argument("--reference-image", dest="reference_images", action="append", default=[], type=Path, help="Required 3D reference image path (repeatable).")
    parser.add_argument("--render-sheet", dest="render_sheets", action="append", default=[], type=Path, help="8-bit PNG render sheet to inspect for crushed luminance (repeatable).")
    parser.add_argument("--min-mean-y", type=float, default=DEFAULT_MIN_MEAN_Y, help="Minimum Rec. 709 mean luminance Y on [0, 255] (default: 55.0).")
    parser.add_argument("--json", dest="as_json", action="store_true", help="Emit structured JSON report.")
    return parser


def _emit(report: dict[str, Any], *, as_json: bool) -> int:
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
            f"  parts={report['parts_checked']} opaque={report['opaque_parts_checked']} "
            f"z_hazards={len(report['z_fighting_hazards'])} "
            f"unanchored={len(report['unanchored_structural_parts'])} "
            f"refs={len(report['reference_images_checked'])} "
            f"renders={len(report['render_sheets_checked'])}"
        )
        for err in report["errors"]:
            print(f"  - {err}")
    return 0 if report["passed"] else 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    report = audit_check_spatial_3d(
        args.target_path,
        reference_images=args.reference_images,
        render_sheets=args.render_sheets,
        min_mean_y=args.min_mean_y,
    )
    return _emit(report, as_json=args.as_json)


if __name__ == "__main__":
    sys.exit(main())
