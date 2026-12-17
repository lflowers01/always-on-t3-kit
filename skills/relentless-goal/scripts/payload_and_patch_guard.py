"""THOUGHT-AUDIT Payload, Fence & Patch-ID Verifier."""

from __future__ import annotations

import hashlib
import json
import pathlib
import re
import subprocess
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

EMPIRICAL_THOUGHT_AUDIT_BASELINE: Dict[str, Union[int, float]] = {
    "total_tool_calls": 15673,
    "total_transcripts": 893,
    "oversized_write_inflation_ratio": 4.43,
    "max_chunk_bytes": 12288,
    "max_turn_write_bytes": 49152,
}

FENCE_STRIP_TRIGGER_SUBSTRING: str = chr(96) * 3 + "suggested" + "_questions"
_FENCE_STRIP_RE = re.compile(chr(96) + r"{3,}\s*suggested" + r"_questions\b")
_SECTION_TAG_RE = re.compile(r"\[\[" + r"section:[^\]\r\n]{1,120}\]\]")
_EDITS_ITEM_ORDER_CHECK = True

WRITE_TOOL_NAMES = frozenset({"write_file", "edit_file"})
PAYLOAD_BODY_KEYS = ("Content", "Replacement", "Edits")


def _validate_positive_int(value: Any, name: str) -> int:
    if not (isinstance(value, int) and not isinstance(value, bool)):
        raise TypeError(f"{name} must be a non-boolean int, got {type(value).__name__}")
    if value <= 0:
        raise ValueError(f"{name} must be > 0, got {value}")
    return value


def _utf8_len(text: Any) -> int:
    if isinstance(text, bytes):
        return len(text)
    if isinstance(text, str):
        return len(text.encode("utf-8"))
    return len(str(text).encode("utf-8"))


def _contains_fence_trigger(obj: Any) -> bool:
    trigger = FENCE_STRIP_TRIGGER_SUBSTRING
    if isinstance(obj, str):
        return bool(trigger in obj or _FENCE_STRIP_RE.search(obj) or _SECTION_TAG_RE.search(obj))
    if isinstance(obj, bytes):
        dec = obj.decode("utf-8", errors="replace")
        return bool(trigger.encode("utf-8") in obj or _FENCE_STRIP_RE.search(dec) or _SECTION_TAG_RE.search(dec))
    if isinstance(obj, dict):
        for k, v in obj.items():
            if _contains_fence_trigger(k) or _contains_fence_trigger(v):
                return True
        return False
    if isinstance(obj, (list, tuple, set, frozenset)):
        return any(_contains_fence_trigger(item) for item in obj)
    return False


def _extract_json_key_positions(raw_json: str) -> Dict[str, int]:
    positions: Dict[str, int] = {}
    for key in ("Path", "Content", "Replacement", "Edits"):
        pattern = re.compile(r'"' + re.escape(key) + r'"\s*:')
        match = pattern.search(raw_json)
        if match:
            positions[key] = match.start()
    return positions


def _check_pairs_key_order(pairs: Any) -> bool:
    if not isinstance(pairs, list):
        return False
    top_keys = [k for k, _ in pairs if isinstance(k, str)]
    if "Path" in top_keys:
        p_idx = top_keys.index("Path")
        for b_key in PAYLOAD_BODY_KEYS:
            if b_key in top_keys and top_keys.index(b_key) < p_idx:
                return True
    for k, v in pairs:
        if k == "Edits" and isinstance(v, list):
            for ed in v:
                if isinstance(ed, list):
                    ek = [ek_name for ek_name, _ in ed if isinstance(ek_name, str)]
                    if "Target" in ek and "Replacement" in ek and ek.index("Replacement") < ek.index("Target"):
                        return True
    return False


def _is_suboptimal_key_order(
    args: Dict[str, Any], raw_json: Optional[str] = None
) -> bool:
    if isinstance(raw_json, str) and raw_json.strip():
        try:
            parsed_pairs = json.loads(raw_json, object_pairs_hook=list)
            if isinstance(parsed_pairs, list):
                for k, v in parsed_pairs:
                    if k in {"args", "arguments", "parameters"} and isinstance(v, list):
                        if _check_pairs_key_order(v):
                            return True
                if _check_pairs_key_order(parsed_pairs):
                    return True
        except ValueError:
            pos = _extract_json_key_positions(raw_json)
            if "Path" in pos:
                for body_key in PAYLOAD_BODY_KEYS:
                    if body_key in pos and pos[body_key] < pos["Path"]:
                        return True
    if isinstance(args, dict):
        keys = list(args.keys())
        if "Path" in keys:
            path_idx = keys.index("Path")
            for body_key in PAYLOAD_BODY_KEYS:
                if body_key in keys and keys.index(body_key) < path_idx:
                    return True
        edits = args.get("Edits")
        if isinstance(edits, (list, tuple)):
            for ed in edits:
                if isinstance(ed, dict):
                    ek = list(ed.keys())
                    if "Target" in ek and "Replacement" in ek and ek.index("Replacement") < ek.index("Target"):
                        return True
    return False


def _looks_like_raw_write_args(d: Dict[str, Any]) -> bool:
    if not isinstance(d, dict):
        return False
    if any(k in d for k in ("name", "tool", "tool_name", "function", "turns", "calls", "tool_calls", "messages")):
        return False
    return "Path" in d or any(k in d for k in PAYLOAD_BODY_KEYS)


def _normalize_tool_call(
    item: Any,
) -> Optional[Tuple[str, Dict[str, Any], Optional[str]]]:
    raw_json: Optional[str] = None
    if isinstance(item, str):
        raw_json = item
        stripped = item.strip()
        if not stripped:
            return None
        try:
            parsed = json.loads(stripped)
        except ValueError:
            return ("raw_text", {"Content": item}, raw_json)
        item = parsed

    if not isinstance(item, dict):
        return None

    if isinstance(item.get("raw_json"), str):
        raw_json = item["raw_json"]
    elif isinstance(item.get("raw_arguments"), str):
        raw_json = item["raw_arguments"]

    tool_name = (
        item.get("name")
        or item.get("tool")
        or item.get("tool_name")
        or (item.get("function", {}).get("name") if isinstance(item.get("function"), dict) else None)
    )
    args_val = (
        item.get("args")
        if "args" in item
        else item.get("arguments")
        if "arguments" in item
        else item.get("parameters")
        if "parameters" in item
        else (item.get("function", {}).get("arguments") if isinstance(item.get("function"), dict) else None)
    )

    if isinstance(args_val, str):
        if raw_json is None:
            raw_json = args_val
        try:
            parsed_args = json.loads(args_val)
            if isinstance(parsed_args, dict):
                args_val = parsed_args
            else:
                args_val = {"Content": args_val}
        except ValueError:
            args_val = {"Content": args_val}

    if tool_name is not None:
        if not isinstance(args_val, dict):
            args_val = {}
        return (str(tool_name), args_val, raw_json)

    if _looks_like_raw_write_args(item):
        inferred = "edit_file" if ("Replacement" in item or "Edits" in item or "Target" in item) else "write_file"
        return (inferred, item, raw_json)

    return None


def _extract_turns(
    payload_or_transcript: Any,
) -> Tuple[List[List[Tuple[str, Dict[str, Any], Optional[str]]]], bool]:
    fence_found = _contains_fence_trigger(payload_or_transcript)

    if isinstance(payload_or_transcript, str):
        raw_str = payload_or_transcript
        stripped = raw_str.strip()
        if stripped:
            try:
                parsed = json.loads(stripped)
                turns, inner_fence = _extract_turns(parsed)
                if turns and len(turns) == 1 and len(turns[0]) == 1:
                    t_name, t_args, t_raw = turns[0][0]
                    if t_raw is None:
                        turns[0][0] = (t_name, t_args, raw_str)
                return turns, (fence_found or inner_fence)
            except ValueError:
                lines = [ln.strip() for ln in stripped.splitlines() if ln.strip()]
                if len(lines) > 1:
                    turns_acc: List[List[Tuple[str, Dict[str, Any], Optional[str]]]] = []
                    for ln in lines:
                        try:
                            obj = json.loads(ln)
                            sub_turns, sub_fence = _extract_turns(obj)
                            fence_found = fence_found or sub_fence
                            turns_acc.extend(sub_turns)
                        except ValueError:
                            pass
                    if turns_acc:
                        return turns_acc, fence_found
        return [], fence_found

    if isinstance(payload_or_transcript, dict):
        for container_key in ("turns", "messages"):
            if isinstance(payload_or_transcript.get(container_key), (list, tuple)):
                turns_list: List[List[Tuple[str, Dict[str, Any], Optional[str]]]] = []
                for turn_entry in payload_or_transcript[container_key]:
                    sub_turns, sub_fence = _extract_turns(turn_entry)
                    fence_found = fence_found or sub_fence
                    if sub_turns:
                        flat = [c for st in sub_turns for c in st]
                        turns_list.append(flat)
                return turns_list, fence_found

        for call_list_key in ("calls", "tool_calls"):
            if isinstance(payload_or_transcript.get(call_list_key), (list, tuple)):
                return _extract_turns(payload_or_transcript[call_list_key])[0], fence_found

        norm = _normalize_tool_call(payload_or_transcript)
        if norm is not None:
            return [[norm]], fence_found
        return [], fence_found

    if isinstance(payload_or_transcript, (list, tuple)):
        if not payload_or_transcript:
            return [], fence_found
        has_turn_containers = any(
            isinstance(el, dict)
            and any(k in el for k in ("calls", "tool_calls", "turns", "messages"))
            and not _looks_like_raw_write_args(el)
            and "name" not in el
            and "tool" not in el
            for el in payload_or_transcript
        )
        if has_turn_containers:
            turns_out: List[List[Tuple[str, Dict[str, Any], Optional[str]]]] = []
            for el in payload_or_transcript:
                sub_t, sub_f = _extract_turns(el)
                fence_found = fence_found or sub_f
                for st in sub_t:
                    turns_out.append(st)
            return turns_out, fence_found

        has_turn_ids = any(
            isinstance(el, dict) and ("turn_id" in el or "turn_index" in el or "turn" in el)
            for el in payload_or_transcript
        )
        if has_turn_ids:
            grouped: Dict[Any, List[Tuple[str, Dict[str, Any], Optional[str]]]] = {}
            order: List[Any] = []
            for idx, el in enumerate(payload_or_transcript):
                t_key = (
                    el.get("turn_id", el.get("turn_index", el.get("turn", f"_default_{idx}")))
                    if isinstance(el, dict)
                    else f"_default_{idx}"
                )
                norm = _normalize_tool_call(el)
                if norm is not None:
                    if t_key not in grouped:
                        grouped[t_key] = []
                        order.append(t_key)
                    grouped[t_key].append(norm)
            return [grouped[k] for k in order], fence_found

        single_turn: List[Tuple[str, Dict[str, Any], Optional[str]]] = []
        for el in payload_or_transcript:
            norm = _normalize_tool_call(el)
            if norm is not None:
                single_turn.append(norm)
        return ([single_turn] if single_turn else []), fence_found

    return [], fence_found


def _compute_write_call_bytes(tool_name: str, args: Dict[str, Any], raw_json: Optional[str]) -> int:
    has_body_key = False
    total = 0
    if "Content" in args and args["Content"] is not None:
        has_body_key = True
        total += _utf8_len(args["Content"])
    if "Replacement" in args and args["Replacement"] is not None:
        has_body_key = True
        total += _utf8_len(args["Replacement"])
    if "Edits" in args and isinstance(args["Edits"], (list, tuple)):
        has_body_key = True
        for edit in args["Edits"]:
            if isinstance(edit, dict) and "Replacement" in edit and edit["Replacement"] is not None:
                total += _utf8_len(edit["Replacement"])
    if has_body_key:
        return total
    if isinstance(raw_json, str) and raw_json:
        return _utf8_len(raw_json)
    return _utf8_len(json.dumps(args, ensure_ascii=False))


def audit_tool_payload_hygiene(
    payload_or_transcript: Any,
    *,
    max_chunk_bytes: int = 12288,
    max_turn_write_bytes: int = 49152,
) -> Dict[str, Any]:
    _validate_positive_int(max_chunk_bytes, "max_chunk_bytes")
    _validate_positive_int(max_turn_write_bytes, "max_turn_write_bytes")

    if isinstance(payload_or_transcript, pathlib.Path):
        if not payload_or_transcript.is_file():
            return {
                "ok": False,
                "passed": False,
                "violations": [{"code": "[PAYLOAD_FILE_NOT_FOUND]", "message": f"Payload file does not exist: {payload_or_transcript}", "call_index": 0, "turn_index": 0, "bytes": 0}],
                "violation_codes": ["[PAYLOAD_FILE_NOT_FOUND]"],
                "total_write_bytes": 0,
                "max_single_write_bytes": 0,
                "turn_write_bytes": [],
                "write_call_count": 0,
            }
        payload_or_transcript = payload_or_transcript.read_text(encoding="utf-8-sig", errors="replace")
    elif payload_or_transcript is None or not isinstance(
        payload_or_transcript, (dict, list, tuple, str)
    ):
        raise TypeError(
            f"payload_or_transcript must be dict, list, tuple, str, or Path; got {type(payload_or_transcript).__name__}"
        )

    turns, global_fence_hazard = _extract_turns(payload_or_transcript)
    violations: List[Dict[str, Any]] = []
    total_write_bytes = 0
    max_single_write_bytes = 0
    turn_write_bytes_list: List[int] = []
    write_call_count = 0
    global_call_index = 0
    fence_flagged = False

    for turn_idx, turn_calls in enumerate(turns):
        turn_bytes = 0
        turn_write_calls = 0
        for tool_name, args, raw_json in turn_calls:
            call_idx = global_call_index
            global_call_index += 1

            call_has_fence = _contains_fence_trigger(args) or (
                isinstance(raw_json, str) and _contains_fence_trigger(raw_json)
            )
            if call_has_fence and not fence_flagged:
                fence_flagged = True
                violations.append(
                    {
                        "code": "[UPSTREAM_FENCE_STRIP_HAZARD]",
                        "message": "Payload contains upstream fence-strip trigger substring.",
                        "call_index": call_idx,
                        "turn_index": turn_idx,
                        "bytes": 0,
                    }
                )

            if tool_name in WRITE_TOOL_NAMES:
                write_call_count += 1
                turn_write_calls += 1
                w_bytes = _compute_write_call_bytes(tool_name, args, raw_json)
                total_write_bytes += w_bytes
                turn_bytes += w_bytes
                if w_bytes > max_single_write_bytes:
                    max_single_write_bytes = w_bytes

                if w_bytes > max_chunk_bytes:
                    violations.append(
                        {
                            "code": "[OVERSIZED_SINGLE_WRITE_PAYLOAD]",
                            "message": (
                                f"{tool_name} payload of {w_bytes} bytes exceeds "
                                f"max_chunk_bytes ({max_chunk_bytes})."
                            ),
                            "call_index": call_idx,
                            "turn_index": turn_idx,
                            "bytes": w_bytes,
                        }
                    )

                if _is_suboptimal_key_order(args, raw_json):
                    violations.append(
                        {
                            "code": "[SUBOPTIMAL_WRITE_KEY_ORDER]",
                            "message": (
                                f"{tool_name} serializes body key before Path, risking "
                                "unrecoverable path loss on stream truncation."
                            ),
                            "call_index": call_idx,
                            "turn_index": turn_idx,
                            "bytes": w_bytes,
                        }
                    )

        turn_write_bytes_list.append(turn_bytes)
        if turn_write_calls >= 2 and turn_bytes > max_turn_write_bytes:
            violations.append(
                {
                    "code": "[MULTI_WRITE_CUTOFF_RISK]",
                    "message": (
                        f"Turn {turn_idx} contains {turn_write_calls} write/edit calls "
                        f"totalling {turn_bytes} bytes (> {max_turn_write_bytes})."
                    ),
                    "call_index": global_call_index - 1,
                    "turn_index": turn_idx,
                    "bytes": turn_bytes,
                }
            )

    if global_fence_hazard and not fence_flagged:
        violations.append(
            {
                "code": "[UPSTREAM_FENCE_STRIP_HAZARD]",
                "message": "Input contains upstream fence-strip trigger substring.",
                "call_index": 0,
                "turn_index": 0,
                "bytes": 0,
            }
        )

    return {
        "ok": len(violations) == 0,
        "passed": len(violations) == 0,
        "violations": violations,
        "violation_codes": [v["code"] for v in violations],
        "total_write_bytes": total_write_bytes,
        "max_single_write_bytes": max_single_write_bytes,
        "turn_write_bytes": turn_write_bytes_list,
        "write_call_count": write_call_count,
    }


def _read_patch_Input(patch_input: Union[str, bytes, pathlib.Path]) -> str:
    if isinstance(patch_input, pathlib.Path):
        return patch_input.read_text(encoding="utf-8")
    if isinstance(patch_input, bytes):
        return patch_input.decode("utf-8", errors="replace")
    if isinstance(patch_input, str):
        if "\n" not in patch_input and len(patch_input) < 4096:
            candidate = pathlib.Path(patch_input)
            if candidate.is_file():
                return candidate.read_text(encoding="utf-8")
        return patch_input
    raise TypeError(
        f"Patch input must be str, bytes, or Path; got {type(patch_input).__name__}"
    )


_HUNK_HEADER_RE = re.compile(r"^@@\s+-\d+(?:,\d+)?\s+\+\d+(?:,\d+)?\s+@@")


def _canonicalize_patch_stdlib(patch_text: str) -> Optional[str]:
    lines = patch_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    canonical_parts: List[str] = []
    hunk_count = 0
    in_hunk = False

    for line in lines:
        if line.startswith("diff --git "):
            in_hunk = False
            parts = line.split()
            if len(parts) >= 4:
                canonical_parts.append(f"diff {parts[-2]} {parts[-1]}")
            else:
                canonical_parts.append(re.sub(r"\s+", " ", line.strip()))
            continue
        if line.startswith("index ") or line.startswith("similarity index "):
            continue
        if line.startswith("--- "):
            in_hunk = False
            path_part = line[4:].split("\t")[0].strip()
            canonical_parts.append(f"--- {path_part}")
            continue
        if line.startswith("+++ "):
            in_hunk = False
            path_part = line[4:].split("\t")[0].strip()
            canonical_parts.append(f"+++ {path_part}")
            continue
        if _HUNK_HEADER_RE.match(line):
            in_hunk = True
            hunk_count += 1
            canonical_parts.append("@@")
            continue
        if in_hunk:
            if line.startswith(("+", "-", " ")):
                prefix = line[0]
                body = re.sub(r"\s+", "", line[1:])
                canonical_parts.append(f"{prefix}{body}")
            elif line.startswith("\\ No newline at end of file"):
                continue
            elif line.strip() == "":
                canonical_parts.append(" ")
            else:
                in_hunk = False

    if hunk_count == 0:
        return None
    return hashlib.sha1("\n".join(canonical_parts).encode("utf-8")).hexdigest()


def _compute_git_patch_id(patch_text: str) -> Optional[str]:
    stdlib_id = _canonicalize_patch_stdlib(patch_text)
    if stdlib_id is None:
        return None
    try:
        proc = subprocess.run(
            ["git", "patch-id", "--stable"],
            input=patch_text.encode("utf-8"),
            capture_output=True,
            timeout=5,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout:
            out = proc.stdout.decode("utf-8", errors="replace").strip()
            if out:
                git_id = out.split()[0]
                if len(git_id) == 40:
                    return f"{git_id}:{stdlib_id}"
    except (OSError, subprocess.SubprocessError):
        pass
    return stdlib_id


def verify_git_patch_id_parity(
    author_patch: Union[str, bytes, pathlib.Path],
    verifier_patch: Union[str, bytes, pathlib.Path],
) -> Dict[str, Any]:
    author_text = _read_patch_Input(author_patch)
    verifier_text = _read_patch_Input(verifier_patch)

    if not author_text or not author_text.strip() or not verifier_text or not verifier_text.strip():
        return {
            "ok": False,
            "passed": False,
            "match": False,
            "author_patch_id": None,
            "verifier_patch_id": None,
            "violation_codes": ["[EMPTY_OR_INVALID_PATCH]"],
            "violations": [
                {
                    "code": "[EMPTY_OR_INVALID_PATCH]",
                    "message": "Author or verifier patch is empty or whitespace-only.",
                }
            ],
        }

    author_stdlib = _canonicalize_patch_stdlib(author_text)
    verifier_stdlib = _canonicalize_patch_stdlib(verifier_text)

    if author_stdlib is None or verifier_stdlib is None:
        return {
            "ok": False,
            "passed": False,
            "match": False,
            "author_patch_id": author_stdlib,
            "verifier_patch_id": verifier_stdlib,
            "violation_codes": ["[EMPTY_OR_INVALID_PATCH]"],
            "violations": [
                {
                    "code": "[EMPTY_OR_INVALID_PATCH]",
                    "message": "Author or verifier patch contains zero valid unified diff hunks.",
                }
            ],
        }

    author_full = _compute_git_patch_id(author_text)
    verifier_full = _compute_git_patch_id(verifier_text)

    author_git = author_full.split(":")[0] if author_full and ":" in author_full else author_stdlib
    verifier_git = verifier_full.split(":")[0] if verifier_full and ":" in verifier_full else verifier_stdlib

    is_match = (author_stdlib == verifier_stdlib) and (author_git == verifier_git)
    if is_match:
        return {
            "ok": True,
            "passed": True,
            "match": True,
            "author_patch_id": author_git,
            "verifier_patch_id": verifier_git,
            "violation_codes": [],
            "violations": [],
        }

    return {
        "ok": False,
        "passed": False,
        "match": False,
        "author_patch_id": author_git,
        "verifier_patch_id": verifier_git,
        "violation_codes": ["[PATCH_ID_PARITY_MISMATCH]"],
        "violations": [
            {
                "code": "[PATCH_ID_PARITY_MISMATCH]",
                "message": (
                    f"Canonical patch-id mismatch between author ({author_git}) "
                    f"and verifier ({verifier_git})."
                ),
            }
        ],
    }
