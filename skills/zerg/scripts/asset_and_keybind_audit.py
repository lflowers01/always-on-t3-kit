"""Pure-stdlib asset wiring, GLTF/GLB PBR material, and keybind collision auditor."""

from __future__ import annotations

import json
import os
import re
import struct
from pathlib import Path
from typing import Any, Iterable, Sequence


ASSET_EXTENSIONS: frozenset[str] = frozenset({
    ".fbx",
    ".glb",
    ".gltf",
    ".obj",
    ".rbxm",
    ".png",
    ".ogg",
    ".mp3",
    ".wav",
})

SOURCE_EXTENSIONS: frozenset[str] = frozenset({
    ".py",
    ".luau",
    ".lua",
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".json",
    ".toml",
    ".yaml",
    ".yml",
    ".xml",
    ".rbxlx",
    ".rbxmx",
    ".html",
    ".css",
    ".md",
})

DEFAULT_ASSET_DIR_NAMES: tuple[str, ...] = (
    "assets",
    "exports",
    "models",
    "audio",
    "textures",
    "sounds",
    "meshes",
)

IGNORED_DIR_NAMES: frozenset[str] = frozenset({
    ".git",
    "__pycache__",
    "node_modules",
    ".venv",
    "venv",
})

GLTF_MAGIC: int = 0x46546C67
GLTF_JSON_CHUNK_TYPE: int = 0x4E4F534A


def _is_valid_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _is_valid_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def _resolve_dirs(
    root: Path,
    dirs: Sequence[str | os.PathLike[str]],
    *,
    default_subdirs: Sequence[str] = (),
) -> list[Path]:
    if dirs:
        resolved: list[Path] = []
        for d in dirs:
            p = Path(d)
            cand = p if p.is_absolute() else (root / p)
            if cand.exists():
                resolved.append(cand.resolve())
        return resolved
    if default_subdirs:
        found: list[Path] = []
        for name in default_subdirs:
            cand = root / name
            if cand.is_dir():
                found.append(cand.resolve())
        if found:
            return found
    return [root.resolve()]


def _iter_files(base_dirs: Iterable[Path], allowed_exts: frozenset[str]) -> list[Path]:
    seen: set[Path] = set()
    results: list[Path] = []
    for base in base_dirs:
        if base.is_file():
            if base.suffix.lower() in allowed_exts:
                rp = base.resolve()
                if rp not in seen:
                    seen.add(rp)
                    results.append(rp)
            continue
        if not base.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(d for d in dirnames if d not in IGNORED_DIR_NAMES)
            for fname in sorted(filenames):
                fpath = Path(dirpath) / fname
                if fpath.suffix.lower() in allowed_exts:
                    rp = fpath.resolve()
                    if rp not in seen:
                        seen.add(rp)
                        results.append(rp)
    return results


def _parse_gltf_or_glb_json(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    ext = path.suffix.lower()
    try:
        raw = path.read_bytes()
    except OSError as exc:
        return None, f"Failed to read file: {exc}"

    if ext == ".gltf":
        try:
            text = raw.decode("utf-8")
            data = json.loads(text)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            return None, f"Invalid GLTF JSON: {exc}"
        if not isinstance(data, dict):
            return None, "GLTF root must be a JSON object"
        return data, None

    if ext == ".glb":
        if len(raw) < 20:
            return None, f"GLB file too short ({len(raw)} bytes < 20 bytes minimum)"
        magic, version, total_length = struct.unpack_from("<III", raw, 0)
        if magic != GLTF_MAGIC:
            return None, f"Invalid GLB magic: 0x{magic:08X} (expected 0x{GLTF_MAGIC:08X})"
        if version != 2:
            return None, f"Unsupported GLB version: {version} (expected 2)"
        if total_length > len(raw) or total_length < 20:
            return None, f"Invalid GLB total_length {total_length} for file of {len(raw)} bytes"
        chunk_length, chunk_type = struct.unpack_from("<II", raw, 12)
        if chunk_type != GLTF_JSON_CHUNK_TYPE:
            return None, f"Invalid GLB chunk 0 type: 0x{chunk_type:08X} (expected JSON 0x{GLTF_JSON_CHUNK_TYPE:08X})"
        if 20 + chunk_length > len(raw):
            return None, f"GLB JSON chunk length {chunk_length} exceeds file size {len(raw)}"
        json_bytes = raw[20 : 20 + chunk_length]
        try:
            data = json.loads(json_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            return None, f"Invalid GLB JSON chunk payload: {exc}"
        if not isinstance(data, dict):
            return None, "GLB JSON root must be a JSON object"
        return data, None

    return None, f"Unsupported GLTF/GLB extension: {ext}"


def inspect_gltf_pbr(
    path: str | os.PathLike[str],
    *,
    require_textures: bool = True,
) -> dict[str, Any]:
    """Inspect a .gltf or .glb file for valid header structure and PBR material compliance."""
    fpath = Path(path)
    doc, err = _parse_gltf_or_glb_json(fpath)
    issues: list[str] = []
    if err is not None or doc is None:
        issues.append(err or "Unknown GLTF/GLB parse error")
        return {
            "path": fpath.as_posix(),
            "ok": False,
            "code": "[NON_PBR_GLTF_ASSET]",
            "issues": issues,
            "material_count": 0,
            "mesh_count": 0,
        }

    asset_meta = doc.get("asset")
    if not isinstance(asset_meta, dict) or not isinstance(asset_meta.get("version"), str):
        issues.append("Missing or invalid 'asset.version' metadata")

    materials = doc.get("materials")
    meshes = doc.get("meshes")
    if not isinstance(materials, list) or len(materials) == 0:
        issues.append("Missing or empty 'materials' array")
        materials_list: list[Any] = []
    else:
        materials_list = materials

    if not isinstance(meshes, list) or len(meshes) == 0:
        issues.append("Missing or empty 'meshes' array")
        meshes_list: list[Any] = []
    else:
        meshes_list = meshes

    for m_idx, mesh in enumerate(meshes_list):
        if not isinstance(mesh, dict):
            issues.append(f"Mesh[{m_idx}] is not a dict")
            continue
        primitives = mesh.get("primitives")
        if not isinstance(primitives, list) or len(primitives) == 0:
            issues.append(f"Mesh[{m_idx}] has no primitives")
            continue
        for p_idx, prim in enumerate(primitives):
            if not isinstance(prim, dict):
                issues.append(f"Mesh[{m_idx}].primitives[{p_idx}] is not a dict")
                continue
            mat_idx = prim.get("material")
            if not _is_valid_int(mat_idx):
                issues.append(f"Mesh[{m_idx}].primitives[{p_idx}] is missing a valid integer material index")
            elif mat_idx < 0 or mat_idx >= len(materials_list):
                issues.append(
                    f"Mesh[{m_idx}].primitives[{p_idx}] references out-of-range material index {mat_idx}"
                )

    for idx, mat in enumerate(materials_list):
        if not isinstance(mat, dict):
            issues.append(f"Material[{idx}] is not a JSON object")
            continue
        pbr = mat.get("pbrMetallicRoughness")
        if not isinstance(pbr, dict):
            issues.append(f"Material[{idx}] lacks 'pbrMetallicRoughness' object")
            continue

        has_base_tex = isinstance(pbr.get("baseColorTexture"), dict) and _is_valid_int(
            pbr["baseColorTexture"].get("index")
        )
        has_mr_tex = isinstance(pbr.get("metallicRoughnessTexture"), dict) and _is_valid_int(
            pbr["metallicRoughnessTexture"].get("index")
        )
        has_norm_tex = isinstance(mat.get("normalTexture"), dict) and _is_valid_int(
            mat["normalTexture"].get("index")
        )
        has_occ_tex = isinstance(mat.get("occlusionTexture"), dict) and _is_valid_int(
            mat["occlusionTexture"].get("index")
        )
        has_roughness_factor = _is_valid_number(pbr.get("roughnessFactor"))
        has_metallic_factor = _is_valid_number(pbr.get("metallicFactor"))

        if require_textures:
            if not (has_mr_tex or has_norm_tex or has_occ_tex):
                issues.append(
                    f"Material[{idx}] lacks PBR detail textures (metallicRoughnessTexture/normalTexture/occlusionTexture)"
                )
        else:
            if not (
                has_mr_tex
                or has_norm_tex
                or has_base_tex
                or (has_roughness_factor and has_metallic_factor)
            ):
                issues.append(
                    f"Material[{idx}] pbrMetallicRoughness has neither PBR textures nor explicit metallic/roughness factors"
                )

    ok = len(issues) == 0
    return {
        "path": fpath.as_posix(),
        "ok": ok,
        "code": None if ok else "[NON_PBR_GLTF_ASSET]",
        "issues": issues,
        "material_count": len(materials_list),
        "mesh_count": len(meshes_list),
    }

def _normalize_key_token(raw_key: str) -> str:
    token = raw_key.strip().strip("\"'")
    if token.startswith("Enum.KeyCode."):
        token = token[len("Enum.KeyCode.") :]
    lower = token.lower()
    if lower.startswith("key") and len(token) == 4 and token[3].isalpha():
        return token[3].upper()
    if lower.startswith("digit") and len(token) == 6 and token[5].isdigit():
        return token[5]
    alias_map = {
        " ": "SPACE",
        "spacebar": "SPACE",
        "space": "SPACE",
        "esc": "ESCAPE",
        "escape": "ESCAPE",
        "return": "ENTER",
        "enter": "ENTER",
        "leftshift": "LSHIFT",
        "shiftleft": "LSHIFT",
        "rightshift": "RSHIFT",
        "shiftright": "RSHIFT",
        "leftcontrol": "LCTRL",
        "controlleft": "LCTRL",
        "rightcontrol": "RCTRL",
        "controlright": "RCTRL",
        "arrowup": "UP",
        "up": "UP",
        "arrowdown": "DOWN",
        "down": "DOWN",
        "arrowleft": "LEFT",
        "left": "LEFT",
        "arrowright": "RIGHT",
        "right": "RIGHT",
    }
    if lower in alias_map:
        return alias_map[lower]
    if len(token) == 1:
        return token.upper()
    return token.upper()


_LUA_BIND_ACTION_RE = re.compile(
    r"BindAction(?:AtPriority)?\s*\(\s*([\"'][^\"']+[\"']|[A-Za-z_][A-Za-z0-9_.]*)"
    r"\s*,\s*([^,]+?)\s*,\s*(?:true|false)\s*,([^)]+)\)",
    re.DOTALL,
)
_LUA_ENUM_KEY_RE = re.compile(r"Enum\.KeyCode\.([A-Za-z0-9_]+)")
_LUA_TABLE_BIND_RE = re.compile(
    r"(?:\[\s*[\"'](?P<bkey>[A-Za-z0-9_ -]+)[\"']\s*\]|(?P<ident>[A-Za-z_][A-Za-z0-9_]*))"
    r"\s*=\s*[^,\n{};]*?Enum\.KeyCode\.(?P<keycode>[A-Za-z0-9_]+)"
)
_LUA_IF_KEY_RE = re.compile(
    r"(?P<var>[A-Za-z_][A-Za-z0-9_.]*\.KeyCode)\s*==\s*Enum\.KeyCode\.(?P<keycode>[A-Za-z0-9_]+)"
)

_JS_KEY_CMP_RE = re.compile(
    r"(?P<ev>[A-Za-z_$][A-Za-z0-9_$]*)\.(?P<prop>key|code)\s*===?\s*(?P<quote>[\"'])(?P<val>[^\"']+)(?P=quote)"
)
_JS_CASE_KEY_RE = re.compile(
    r"case\s+(?P<quote>[\"'])(?P<val>Key[A-Za-z]|Digit[0-9]|Space|Escape|Enter|Arrow(?:Up|Down|Left|Right)|[A-Za-z])(?P=quote)\s*:"
)
_JS_OBJ_KEYBIND_RE = re.compile(
    r"(?P<action>[A-Za-z_][A-Za-z0-9_]*)\s*:\s*(?P<quote>[\"'])(?P<val>Key[A-Za-z]|Digit[0-9]|Space|Escape|Enter)(?P=quote)"
)


def _extract_action_signature(lines: list[str], line_idx: int) -> str:
    """Extract a concise handler signature from the lines immediately following a key check."""
    window: list[str] = []
    for idx in range(line_idx, min(len(lines), line_idx + 4)):
        stripped = lines[idx].strip()
        if idx == line_idx:
            if "then" in stripped:
                after = stripped.split("then", 1)[1].strip()
                if after and not after.startswith("--"):
                    window.append(after)
                    break
            elif ")" in stripped and "{" in stripped:
                after = stripped.split("{", 1)[1].strip().rstrip("}").strip()
                if after and not after.startswith("//"):
                    window.append(after)
                    break
            continue
        if not stripped or stripped.startswith("--") or stripped.startswith("//"):
            continue
        if stripped in ("end", "}", "break;", "break", "return", "return;"):
            break
        if re.match(r"^(?:elseif|else|case\b)", stripped):
            break
        window.append(stripped)
        break
    return window[0] if window else f"line_{line_idx + 1}"


def scan_keybind_collisions_in_text(text: str, rel_path: str, ext: str) -> list[dict[str, Any]]:
    """Scan Luau/Lua or JS/TS source text for duplicate keybind assignments."""
    lines = text.splitlines()
    bindings: dict[tuple[str, str], list[dict[str, Any]]] = {}

    def _record(scope: str, raw_key: str, action: str, line_no: int) -> None:
        norm = _normalize_key_token(raw_key)
        bucket = bindings.setdefault((scope, norm), [])
        bucket.append({
            "action": action.strip(),
            "line": line_no,
            "raw_key": raw_key,
            "normalized_key": norm,
        })

    if ext in (".lua", ".luau"):
        for match in _LUA_BIND_ACTION_RE.finditer(text):
            action_raw = match.group(1).strip().strip("\"'")
            keys_tail = match.group(3)
            line_no = text.count("\n", 0, match.start()) + 1
            for km in _LUA_ENUM_KEY_RE.finditer(keys_tail):
                _record("ContextActionService", f"Enum.KeyCode.{km.group(1)}", action_raw, line_no)

        for idx, line in enumerate(lines):
            code_line = line.split("--", 1)[0]
            if "BindAction" in code_line:
                continue
            for m in _LUA_IF_KEY_RE.finditer(code_line):
                keycode = m.group("keycode")
                action_sig = _extract_action_signature(lines, idx)
                _record("InputBegan", f"Enum.KeyCode.{keycode}", action_sig, idx + 1)
            for m in _LUA_TABLE_BIND_RE.finditer(code_line):
                act = m.group("bkey") or m.group("ident") or "unknown"
                if act.lower() in ("key", "keycode", "defaultkey", "primary", "secondary"):
                    continue
                keycode = m.group("keycode")
                _record("KeybindTable", f"Enum.KeyCode.{keycode}", act, idx + 1)

    elif ext in (".js", ".jsx", ".ts", ".tsx"):
        for idx, line in enumerate(lines):
            code_line = line.split("//", 1)[0]
            for m in _JS_KEY_CMP_RE.finditer(code_line):
                val = m.group("val")
                action_sig = _extract_action_signature(lines, idx)
                _record("DOMKeyListener", val, action_sig, idx + 1)
            for m in _JS_CASE_KEY_RE.finditer(code_line):
                val = m.group("val")
                action_sig = _extract_action_signature(lines, idx)
                _record("DOMKeySwitch", val, action_sig, idx + 1)
            for m in _JS_OBJ_KEYBIND_RE.finditer(code_line):
                act = m.group("action")
                if act.lower() in ("key", "code", "keycode", "defaultkey"):
                    continue
                val = m.group("val")
                _record("KeybindConfigObject", val, act, idx + 1)

    duplicates: list[dict[str, Any]] = []
    for (scope, norm_key), entries in sorted(bindings.items()):
        if len(entries) < 2:
            continue
        distinct_actions: list[str] = []
        for e in entries:
            if e["action"] not in distinct_actions:
                distinct_actions.append(e["action"])
        if len(distinct_actions) >= 2 or len(entries) >= 2:
            duplicates.append({
                "code": "[DUPLICATE_INPUT_KEYBIND]",
                "path": rel_path,
                "scope": scope,
                "key": norm_key,
                "actions": distinct_actions,
                "lines": [e["line"] for e in entries],
                "bindings": entries,
                "message": (
                    f"Duplicate keybind '{norm_key}' in {rel_path} ({scope}) "
                    f"bound across lines {[e['line'] for e in entries]} to actions {distinct_actions}"
                ),
            })
    return duplicates


def audit_assets_and_keybinds(
    root_dir: str | os.PathLike[str],
    *,
    asset_dirs: Sequence[str | os.PathLike[str]] = (),
    src_dirs: Sequence[str | os.PathLike[str]] = (),
    require_pbr: bool = True,
) -> dict[str, Any]:
    """Audit a project directory for unwired assets, non-PBR GLTF/GLB models, and duplicate keybinds."""
    root = Path(root_dir).resolve()
    resolved_asset_dirs = _resolve_dirs(root, asset_dirs, default_subdirs=DEFAULT_ASSET_DIR_NAMES)
    resolved_src_dirs = _resolve_dirs(root, src_dirs, default_subdirs=())

    asset_files = _iter_files(resolved_asset_dirs, ASSET_EXTENSIONS)
    src_files = _iter_files(resolved_src_dirs, SOURCE_EXTENSIONS)

    src_contents: list[tuple[Path, str]] = []
    combined_src_blobs: list[str] = []
    for sf in src_files:
        try:
            txt = sf.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        src_contents.append((sf, txt))
        combined_src_blobs.append(txt.replace("\\", "/"))

    all_src_text = "\n".join(combined_src_blobs)
    all_src_text_lower = all_src_text.lower()

    def _is_asset_referenced_in_sources(asset_path: Path) -> bool:
        try:
            rel_posix = asset_path.relative_to(root).as_posix()
        except ValueError:
            rel_posix = asset_path.name
        fname = asset_path.name
        stem = asset_path.stem
        if rel_posix.lower() in all_src_text_lower:
            return True
        if fname.lower() in all_src_text_lower:
            return True
        stem_pattern = re.compile(r"(?<![A-Za-z0-9_])" + re.escape(stem) + r"(?![A-Za-z0-9_])", re.IGNORECASE)
        return bool(stem_pattern.search(all_src_text))

    gltf_referenced_uris: set[str] = set()
    for af in asset_files:
        if af.suffix.lower() in (".gltf", ".glb") and _is_asset_referenced_in_sources(af):
            doc, err = _parse_gltf_or_glb_json(af)
            if err is None and isinstance(doc, dict):
                for img in doc.get("images", []) if isinstance(doc.get("images"), list) else []:
                    if isinstance(img, dict) and isinstance(img.get("uri"), str):
                        uri = img["uri"].replace("\\", "/")
                        gltf_referenced_uris.add(Path(uri).name.lower())
                        gltf_referenced_uris.add((af.parent / uri).resolve().as_posix().lower())

    findings: list[dict[str, Any]] = []
    unwired_assets: list[str] = []
    non_pbr_assets: list[str] = []
    duplicate_keybinds: list[dict[str, Any]] = []

    for af in asset_files:
        try:
            rel_posix = af.relative_to(root).as_posix()
        except ValueError:
            rel_posix = af.as_posix()

        wired = _is_asset_referenced_in_sources(af)
        if not wired:
            if (
                af.name.lower() in gltf_referenced_uris
                or af.resolve().as_posix().lower() in gltf_referenced_uris
            ):
                wired = True

        if not wired:
            unwired_assets.append(rel_posix)
            findings.append({
                "code": "[UNWIRED_ASSET_FILE]",
                "path": rel_posix,
                "message": f"Asset '{rel_posix}' is not referenced in any source or manifest file",
            })

        if require_pbr and af.suffix.lower() in (".gltf", ".glb"):
            pbr_report = inspect_gltf_pbr(af, require_textures=True)
            if not pbr_report["ok"]:
                non_pbr_assets.append(rel_posix)
                findings.append({
                    "code": "[NON_PBR_GLTF_ASSET]",
                    "path": rel_posix,
                    "issues": pbr_report["issues"],
                    "message": f"GLTF/GLB asset '{rel_posix}' failed PBR check: {'; '.join(pbr_report['issues'])}",
                })

    for sf, txt in src_contents:
        ext = sf.suffix.lower()
        if ext not in (".lua", ".luau", ".js", ".jsx", ".ts", ".tsx"):
            continue
        try:
            rel_posix = sf.relative_to(root).as_posix()
        except ValueError:
            rel_posix = sf.as_posix()
        dups = scan_keybind_collisions_in_text(txt, rel_posix, ext)
        for d in dups:
            duplicate_keybinds.append(d)
            findings.append(d)

    codes: list[str] = []
    for f in findings:
        c = f["code"]
        if c not in codes:
            codes.append(c)

    return {
        "ok": len(findings) == 0,
        "codes": codes,
        "findings": findings,
        "violations": list(findings),
        "unwired_assets": unwired_assets,
        "non_pbr_assets": non_pbr_assets,
        "duplicate_keybinds": duplicate_keybinds,
    }
