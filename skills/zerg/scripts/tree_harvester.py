#!/usr/bin/env python3
"""Recursive BFS transcript harvester for multi-depth ZERG subagent trees.

Pure Python 3.10+ standard library module walking Depth 1 -> Depth 2 -> Depth 3+
`transcript.jsonl` files via breadth-first search (BFS) to detect:
  - [DESCENDANT_STILL_RUNNING]
  - [DESCENDANT_SILENT_DROP]
  - [DESCENDANT_FLASH_LEAK]
  - [OVERSIZED_UPWARD_RELAY]
  - [UNREAPED_DESCENDANT_SUBAGENTS]
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable
import json
from pathlib import Path
import re
from typing import Any

TAG_DESCENDANT_STILL_RUNNING = "[DESCENDANT_STILL_RUNNING]"
TAG_DESCENDANT_SILENT_DROP = "[DESCENDANT_SILENT_DROP]"
TAG_DESCENDANT_FLASH_LEAK = "[DESCENDANT_FLASH_LEAK]"
TAG_OVERSIZED_UPWARD_RELAY = "[OVERSIZED_UPWARD_RELAY]"
TAG_UNREAPED_DESCENDANT_SUBAGENTS = "[UNREAPED_DESCENDANT_SUBAGENTS]"

FORBIDDEN_FLASH_MODELS = frozenset(
    {
        "flash",
        "flash_lite",
        "flash-lite",
        "gemini-auto",
        "gemini-3.8-flash",
        "gemini-3.7-flash",
        "gemini-3.6-flash",
        "gemini-3.5-flash",
        "gemini-2.5-flash",
        "gemini-2.0-flash",
    }
)

RUNNING_STATUS_TOKENS = frozenset(
    {
        "running",
        "in_progress",
        "in-progress",
        "in_flight",
        "in-flight",
        "active",
        "working",
        "pending",
        "executing",
        "subagent_state_alive",
        "alive",
    }
)

COMPLETED_STATUS_TOKENS = frozenset(
    {
        "done",
        "completed",
        "complete",
        "finished",
        "succeeded",
        "success",
        "ok",
        "idle",
        "stopped",
        "killed",
        "terminated",
        "subagent_state_killed",
        "subagent_state_done",
        "subagent_state_completed",
    }
)

CREATED_SUBAGENT_CID_RE = re.compile(
    r'Created the following subagent:\s*\{[^}]*?"conversationId"\s*:\s*"([^"]+)"',
    re.DOTALL,
)
GENERIC_CONVERSATION_ID_RE = re.compile(
    r'"(?:conversationId|child_cid|child_id|subagent_id)"\s*:\s*"([^"]+)"'
)
SENDER_CID_RE = re.compile(r"\[Message\][^\n]*?\bsender=([A-Za-z0-9_-]+)")


class HarvestResult(dict):
    """Dictionary result supporting both key indexing and attribute access."""

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _unwrap_json_scalar(value: Any) -> Any:
    """Unwrap stringified JSON values present in compact Antigravity transcripts."""
    if not isinstance(value, str):
        return value
    stripped = value.strip()
    if len(stripped) >= 2 and (
        (stripped[0] == '"' and stripped[-1] == '"')
        or (stripped[0] == "[" and stripped[-1] == "]")
        or (stripped[0] == "{" and stripped[-1] == "}")
    ):
        try:
            return json.loads(stripped)
        except ValueError:
            return value
    return value


def _normalize_args(raw_args: Any) -> dict[str, Any]:
    """Normalize tool call arguments into a plain dictionary with unwrapped values."""
    if isinstance(raw_args, str):
        unwrapped = _unwrap_json_scalar(raw_args)
        if isinstance(unwrapped, dict):
            raw_args = unwrapped
        else:
            return {}
    if not isinstance(raw_args, dict):
        return {}
    return {str(k): _unwrap_json_scalar(v) for k, v in raw_args.items()}


def _is_flash_model(model_val: Any) -> bool:
    """Return True if a model identifier represents a forbidden Flash/auto tier."""
    unwrapped = _unwrap_json_scalar(model_val)
    if not isinstance(unwrapped, str):
        return False
    cleaned = unwrapped.strip().strip('"').strip("'").lower()
    if not cleaned:
        return False
    if cleaned in FORBIDDEN_FLASH_MODELS:
        return True
    return "flash" in cleaned


def _resolve_transcript_path(brain_root: Path, cid: str) -> Path | None:
    """Locate transcript.jsonl for a conversation ID across standard and fixture paths."""
    candidates = (
        brain_root / cid / ".system_generated" / "logs" / "transcript.jsonl",
        brain_root / cid / "transcript.jsonl",
        brain_root / cid / "logs" / "transcript.jsonl",
        brain_root / f"{cid}.jsonl",
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _read_full_transcript_line(transcript_path: Path, line_number: int) -> dict[str, Any] | None:
    """Read a specific 1-based line from transcript_full.jsonl when truncated_fields is set."""
    full_path = transcript_path.with_name("transcript_full.jsonl")
    if not full_path.is_file():
        return None
    try:
        with full_path.open("r", encoding="utf-8", errors="replace") as handle:
            for idx, raw_line in enumerate(handle, start=1):
                if idx == line_number:
                    stripped = raw_line.strip()
                    if not stripped:
                        return None
                    parsed = json.loads(stripped)
                    return parsed if isinstance(parsed, dict) else None
    except (OSError, ValueError):
        return None
    return None


def _extract_tool_calls_from_event(event: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract normalized tool calls `{name, args, result, status}` from any transcript event."""
    extracted: list[dict[str, Any]] = []

    raw_calls = event.get("tool_calls")
    if isinstance(raw_calls, list):
        for item in raw_calls:
            if not isinstance(item, dict):
                continue
            fn_block = item.get("function") if isinstance(item.get("function"), dict) else {}
            name = (
                item.get("name")
                or item.get("tool")
                or item.get("tool_name")
                or fn_block.get("name")
            )
            name = _unwrap_json_scalar(name)
            if not isinstance(name, str) or not name.strip():
                continue
            raw_args = (
                item.get("args")
                if "args" in item
                else item.get(
                    "arguments",
                    item.get("input", item.get("parameters", fn_block.get("arguments", {}))),
                )
            )
            args = _normalize_args(raw_args)
            result = item.get("result", item.get("output", item.get("response")))
            status = item.get("status")
            extracted.append(
                {
                    "name": name.strip(),
                    "args": args,
                    "result": result,
                    "status": status,
                    "event": event,
                }
            )

    msg_obj = event.get("message")
    if isinstance(msg_obj, dict) and isinstance(msg_obj.get("tool_calls"), list):
        for item in msg_obj["tool_calls"]:
            if not isinstance(item, dict):
                continue
            fn_block = item.get("function") if isinstance(item.get("function"), dict) else {}
            name = item.get("name") or item.get("tool") or fn_block.get("name")
            name = _unwrap_json_scalar(name)
            if isinstance(name, str) and name.strip():
                raw_args = item.get("args", item.get("arguments", fn_block.get("arguments", {})))
                extracted.append(
                    {
                        "name": name.strip(),
                        "args": _normalize_args(raw_args),
                        "result": item.get("result", item.get("output")),
                        "status": item.get("status"),
                        "event": event,
                    }
                )

    direct_name = None
    for key in ("tool", "tool_name", "name", "function"):
        candidate = _unwrap_json_scalar(event.get(key))
        if isinstance(candidate, str) and candidate.strip():
            direct_name = candidate.strip()
            break

    if direct_name is None:
        ev_type = _unwrap_json_scalar(event.get("type") or event.get("event"))
        if isinstance(ev_type, str) and ev_type.strip() in {
            "invoke_subagent",
            "send_message",
            "manage_subagents",
            "spawn",
            "spawn_subagent",
        }:
            direct_name = (
                "invoke_subagent"
                if ev_type.strip() in {"spawn", "spawn_subagent"}
                else ev_type.strip()
            )

    if direct_name is not None and not extracted:
        raw_args = (
            event.get("args")
            if "args" in event
            else event.get("arguments", event.get("input", event.get("parameters")))
        )
        args = _normalize_args(raw_args) if raw_args is not None else {}
        for k, v in event.items():
            if k not in {
                "tool",
                "tool_name",
                "name",
                "function",
                "args",
                "arguments",
                "input",
                "parameters",
                "result",
                "output",
                "response",
            }:
                args.setdefault(k, _unwrap_json_scalar(v))
        extracted.append(
            {
                "name": direct_name,
                "args": args,
                "result": event.get("result", event.get("output", event.get("response"))),
                "status": event.get("status"),
                "event": event,
            }
        )

    return extracted


def _extract_cids_from_value(val: Any) -> list[str]:
    """Extract child conversation IDs from a result dict, list, or text payload."""
    val = _unwrap_json_scalar(val)
    cids: list[str] = []
    if isinstance(val, str):
        match = CREATED_SUBAGENT_CID_RE.search(val)
        if match:
            cids.append(match.group(1).strip())
        else:
            for m in GENERIC_CONVERSATION_ID_RE.finditer(val):
                cid = m.group(1).strip()
                if cid and cid not in cids:
                    cids.append(cid)
    elif isinstance(val, dict):
        for key in ("conversationId", "child_cid", "child_id", "subagent_id", "cid", "id"):
            raw_cid = _unwrap_json_scalar(val.get(key))
            if isinstance(raw_cid, str) and raw_cid.strip():
                cids.append(raw_cid.strip())
                break
        for list_key in ("child_cids", "children", "conversationIds", "ConversationIds"):
            raw_list = _unwrap_json_scalar(val.get(list_key))
            if isinstance(raw_list, list):
                for item in raw_list:
                    item_str = _unwrap_json_scalar(item)
                    if isinstance(item_str, str) and item_str.strip():
                        cids.append(item_str.strip())
    elif isinstance(val, list):
        for item in val:
            for cid in _extract_cids_from_value(item):
                if cid not in cids:
                    cids.append(cid)
    return cids


def _parse_node_transcript(
    cid: str,
    transcript_path: Path | None,
    parent_cid: str | None,
    bfs_depth: int,
    max_relay_chars: int,
) -> dict[str, Any]:
    """Parse a single node's transcript.jsonl and return structured node telemetry."""
    node_info: dict[str, Any] = {
        "cid": cid,
        "parent_cid": parent_cid,
        "depth": bfs_depth,
        "transcript_path": str(transcript_path) if transcript_path else None,
        "exists": transcript_path is not None and transcript_path.is_file(),
        "event_count": 0,
        "spawned_children": [],
        "reaped_children": set(),
        "kill_all_called": False,
        "messages_sent": [],
        "reported_to_parent": False,
        "still_running": False,
        "flash_models_detected": [],
        "oversized_relays": [],
        "explicit_killed": False,
        "caller_sender_cid": None,
    }

    if transcript_path is None or not transcript_path.is_file():
        return node_info

    pending_spawn_indices: deque[int] = deque()
    last_event_status: str | None = None
    explicit_running_flag: bool | None = None
    explicit_reported_flag: bool | None = None
    unresolved_pending_call = False

    try:
        raw_lines = transcript_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        node_info["exists"] = False
        return node_info

    for line_idx, raw_line in enumerate(raw_lines, start=1):
        stripped = raw_line.strip()
        if not stripped:
            continue
        try:
            event = json.loads(stripped)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue

        if event.get("truncated_fields"):
            full_event = _read_full_transcript_line(transcript_path, line_idx)
            if isinstance(full_event, dict):
                event = full_event

        node_info["event_count"] += 1

        raw_depth = event.get("depth")
        if _is_strict_int(raw_depth) and raw_depth >= 0:
            node_info["depth"] = raw_depth

        for model_key in ("model", "Model", "agent_model"):
            if model_key in event and _is_flash_model(event.get(model_key)):
                m_val = str(_unwrap_json_scalar(event.get(model_key)))
                if m_val not in node_info["flash_models_detected"]:
                    node_info["flash_models_detected"].append(m_val)

        if isinstance(event.get("still_running"), bool):
            explicit_running_flag = event["still_running"]
        if isinstance(event.get("is_running"), bool):
            explicit_running_flag = event["is_running"]
        if isinstance(event.get("running"), bool):
            explicit_running_flag = event["running"]

        if isinstance(event.get("reported_to_parent"), bool):
            explicit_reported_flag = event["reported_to_parent"]
        if isinstance(event.get("reported"), bool):
            explicit_reported_flag = event["reported"]

        if isinstance(event.get("killed"), bool) and event["killed"]:
            node_info["explicit_killed"] = True
        if isinstance(event.get("reaped"), bool) and event["reaped"]:
            node_info["kill_all_called"] = True

        ev_status = _unwrap_json_scalar(event.get("status") or event.get("state"))
        if isinstance(ev_status, str) and ev_status.strip():
            last_event_status = ev_status.strip().lower()
            if last_event_status in {"killed", "subagent_state_killed", "terminated"}:
                node_info["explicit_killed"] = True
            if last_event_status in COMPLETED_STATUS_TOKENS:
                unresolved_pending_call = False

        content_str = event.get("content")
        if isinstance(content_str, str):
            if node_info["caller_sender_cid"] is None:
                sender_match = SENDER_CID_RE.search(content_str)
                if sender_match:
                    node_info["caller_sender_cid"] = sender_match.group(1).strip()

            match = CREATED_SUBAGENT_CID_RE.search(content_str)
            if match:
                spawned_cid = match.group(1).strip()
                if pending_spawn_indices:
                     pending_spawn_indices.popleft()
                if spawned_cid and spawned_cid not in node_info["spawned_children"]:
                    node_info["spawned_children"].append(spawned_cid)

        if str(event.get("type", "")).lower() in {"tool_result", "generic"}:
            for res_key in ("result", "output", "content", "data"):
                if res_key in event:
                    for found_cid in _extract_cids_from_value(event[res_key]):
                        if pending_spawn_indices:
                            pending_spawn_indices.popleft()
                        if found_cid not in node_info["spawned_children"]:
                            node_info["spawned_children"].append(found_cid)

        for list_key in ("children", "child_cids", "spawned_children", "subagents"):
            raw_children = event.get(list_key)
            if isinstance(raw_children, list):
                for child_item in raw_children:
                    for found_cid in _extract_cids_from_value(child_item):
                        if found_cid not in node_info["spawned_children"]:
                            node_info["spawned_children"].append(found_cid)
                    if isinstance(child_item, str) and child_item.strip():
                        c_str = child_item.strip()
                        if c_str not in node_info["spawned_children"]:
                            node_info["spawned_children"].append(c_str)

        tool_calls = _extract_tool_calls_from_event(event)
        for tc in tool_calls:
            tc_name = tc["name"]
            tc_args = tc["args"]
            tc_result = tc["result"]
            tc_status = _unwrap_json_scalar(tc.get("status"))
            if isinstance(tc_status, str) and tc_status.strip().lower() in RUNNING_STATUS_TOKENS:
                unresolved_pending_call = True

            if tc_name in {"invoke_subagent", "spawn_subagent", "spawn"}:
                for m_key in ("Model", "model", "target_model"):
                    if m_key in tc_args and _is_flash_model(tc_args.get(m_key)):
                        m_val = str(_unwrap_json_scalar(tc_args.get(m_key)))
                        if m_val not in node_info["flash_models_detected"]:
                            node_info["flash_models_detected"].append(m_val)

                found_cids: list[str] = []
                for arg_cid_key in (
                    "conversationId",
                    "child_cid",
                    "child_id",
                    "subagent_id",
                    "cid",
                    "id",
                ):
                    raw_cid = _unwrap_json_scalar(tc_args.get(arg_cid_key))
                    if isinstance(raw_cid, str) and raw_cid.strip():
                        found_cids.append(raw_cid.strip())
                for cid_from_res in _extract_cids_from_value(tc_result):
                    if cid_from_res not in found_cids:
                        found_cids.append(cid_from_res)

                if found_cids:
                    for f_cid in found_cids:
                        if f_cid not in node_info["spawned_children"]:
                            node_info["spawned_children"].append(f_cid)
                else:
                    pending_spawn_indices.append(len(node_info["spawned_children"]))

            elif tc_name == "send_message":
                recipient = _unwrap_json_scalar(
                    tc_args.get(
                        "Recipient",
                        tc_args.get(
                            "recipient",
                            tc_args.get("to", tc_args.get("target", tc_args.get("parent_id"))),
                        ),
                    )
                )
                message = _unwrap_json_scalar(
                    tc_args.get(
                        "Message",
                        tc_args.get(
                            "message",
                            tc_args.get("content", tc_args.get("text", tc_args.get("body", ""))),
                        ),
                    )
                )
                if not isinstance(message, str):
                    message = str(message) if message is not None else ""
                recipient_str = (
                    str(recipient).strip()
                    if isinstance(recipient, str) and recipient.strip()
                    else None
                )
                msg_len = len(message)
                node_info["messages_sent"].append(
                    {"recipient": recipient_str, "length": msg_len}
                )
                if msg_len > max_relay_chars:
                    node_info["oversized_relays"].append(
                        {"recipient": recipient_str, "length": msg_len}
                    )

                is_upward = False
                if parent_cid is not None and recipient_str == parent_cid:
                    is_upward = True
                elif (
                    node_info["caller_sender_cid"] is not None
                    and recipient_str == node_info["caller_sender_cid"]
                ):
                    is_upward = True
                elif recipient_str in {None, "parent", "caller", "coordinator", "root"}:
                    is_upward = True
                elif recipient_str not in node_info["spawned_children"]:
                    is_upward = True

                if is_upward:
                    node_info["reported_to_parent"] = True

            elif tc_name == "manage_subagents":
                action = _unwrap_json_scalar(
                    tc_args.get("Action", tc_args.get("action", tc_args.get("command")))
                )
                if isinstance(action, str):
                    action_clean = action.strip().lower()
                    if action_clean == "kill_all":
                        node_info["kill_all_called"] = True
                        node_info["reaped_children"].update(node_info["spawned_children"])
                    elif action_clean == "kill":
                        raw_ids = _unwrap_json_scalar(
                            tc_args.get(
                                "ConversationIds",
                                tc_args.get(
                                    "conversationIds",
                                    tc_args.get(
                                        "conversation_ids",
                                        tc_args.get("cids", tc_args.get("ids", [])),
                                    ),
                                ),
                            )
                        )
                        if isinstance(raw_ids, str) and raw_ids.strip():
                            node_info["reaped_children"].add(raw_ids.strip())
                        elif isinstance(raw_ids, list):
                            for cid_item in raw_ids:
                                cid_str = _unwrap_json_scalar(cid_item)
                                if isinstance(cid_str, str) and cid_str.strip():
                                    node_info["reaped_children"].add(cid_str.strip())

    if explicit_reported_flag is not None:
        node_info["reported_to_parent"] = explicit_reported_flag

    if explicit_running_flag is not None:
        node_info["still_running"] = explicit_running_flag
    elif last_event_status is not None and last_event_status in RUNNING_STATUS_TOKENS:
        node_info["still_running"] = True
    elif unresolved_pending_call:
        node_info["still_running"] = True

    if node_info["kill_all_called"]:
        node_info["reaped_children"].update(node_info["spawned_children"])

    return node_info


def harvest_subagent_tree(
    root_cids: str | Iterable[str],
    brain_root: str | Path,
    *,
    require_killed: bool = False,
    max_relay_chars: int = 2400,
) -> HarvestResult:
    """Walk Depth 1 -> Depth 2 -> Depth 3+ transcript.jsonl files via BFS and audit health."""
    if not isinstance(require_killed, bool):
        raise TypeError("require_killed must be a bool")
    if not _is_strict_int(max_relay_chars) or max_relay_chars < 1:
        raise ValueError("max_relay_chars must be a positive integer (bool is not allowed)")

    if isinstance(root_cids, str):
        normalized_roots = [root_cids.strip()] if root_cids.strip() else []
    elif isinstance(root_cids, Iterable):
        normalized_roots = []
        for item in root_cids:
            if not isinstance(item, str) or not item.strip():
                raise ValueError(f"Invalid root conversation ID: {item!r}")
            cid_clean = item.strip()
            if cid_clean not in normalized_roots:
                normalized_roots.append(cid_clean)
    else:
        raise TypeError("root_cids must be a string or iterable of strings")

    brain_path = Path(brain_root)
    errors: list[str] = []
    visited_cids: list[str] = []
    nodes: dict[str, dict[str, Any]] = {}
    max_depth_observed = 0

    def add_error(tag: str, detail: str) -> None:
        msg = f"{tag} {detail}"
        if msg not in errors:
            errors.append(msg)

    queue: deque[tuple[str, str | None, int]] = deque(
        (rcid, None, 1) for rcid in normalized_roots
    )
    seen: set[str] = set(normalized_roots)

    while queue:
        current_cid, parent_cid, bfs_depth = queue.popleft()
        visited_cids.append(current_cid)

        transcript_path = _resolve_transcript_path(brain_path, current_cid)
        node_info = _parse_node_transcript(
            cid=current_cid,
            transcript_path=transcript_path,
            parent_cid=parent_cid,
            bfs_depth=bfs_depth,
            max_relay_chars=max_relay_chars,
        )

        effective_depth = node_info["depth"]
        if effective_depth > max_depth_observed:
            max_depth_observed = effective_depth

        if parent_cid is not None:
            subagent_meta_path = (
                brain_path / parent_cid / ".system_generated" / "subagents" / f"{current_cid}.json"
            )
            if subagent_meta_path.is_file():
                try:
                    meta = json.loads(
                        subagent_meta_path.read_text(encoding="utf-8", errors="replace")
                    )
                    if isinstance(meta, dict):
                        state_str = str(meta.get("state", "")).strip().lower()
                        if state_str in {"subagent_state_killed", "killed"}:
                            node_info["explicit_killed"] = True
                        elif (
                            state_str == "subagent_state_alive"
                            and not node_info["reported_to_parent"]
                        ):
                            node_info["still_running"] = True
                        desc = meta.get("subagentDescriptor")
                        if isinstance(desc, dict) and _is_flash_model(
                            desc.get("model") or desc.get("Model")
                        ):
                            m_name = str(desc.get("model") or desc.get("Model"))
                            if m_name not in node_info["flash_models_detected"]:
                                node_info["flash_models_detected"].append(m_name)
                except (OSError, ValueError) as exc:
                    node_info.setdefault("parse_warnings", []).append(str(exc))

        for flash_model in node_info["flash_models_detected"]:
            add_error(
                TAG_DESCENDANT_FLASH_LEAK,
                f"Node {current_cid!r} (depth {effective_depth}) used forbidden Flash model {flash_model!r}.",
            )

        for relay in node_info["oversized_relays"]:
            add_error(
                TAG_OVERSIZED_UPWARD_RELAY,
                f"Node {current_cid!r} (depth {effective_depth}) sent message of {relay['length']} chars "
                f"(exceeds max_relay_chars={max_relay_chars}).",
            )

        if not node_info["exists"] or node_info["event_count"] == 0:
            add_error(
                TAG_DESCENDANT_SILENT_DROP,
                f"Node {current_cid!r} (depth {effective_depth}) has a missing or empty transcript.jsonl.",
            )
        else:
            if node_info["still_running"]:
                add_error(
                    TAG_DESCENDANT_STILL_RUNNING,
                    f"Node {current_cid!r} (depth {effective_depth}) is still running.",
                )
            else:
                is_descendant = parent_cid is not None or effective_depth >= 2
                is_standalone_leaf_root = (
                    parent_cid is None
                    and len(normalized_roots) == 1
                    and len(node_info["spawned_children"]) == 0
                )
                if (is_descendant or is_standalone_leaf_root) and not node_info[
                    "reported_to_parent"
                ]:
                    add_error(
                        TAG_DESCENDANT_SILENT_DROP,
                        f"Node {current_cid!r} (depth {effective_depth}) exited without calling "
                        f"send_message to report back to parent {parent_cid!r}.",
                    )

        spawned_children: list[str] = node_info["spawned_children"]
        reaped_children: set[str] = node_info["reaped_children"]
        unreaped = [c for c in spawned_children if c not in reaped_children]
        node_info["unreaped_children"] = unreaped
        node_info["reaped_children"] = sorted(reaped_children)

        if unreaped:
            add_error(
                TAG_UNREAPED_DESCENDANT_SUBAGENTS,
                f"Node {current_cid!r} (depth {effective_depth}) failed to reap spawned subagents: {unreaped!r}.",
            )
        elif (
            require_killed
            and parent_cid is None
            and not spawned_children
            and not node_info["explicit_killed"]
        ):
            add_error(
                TAG_UNREAPED_DESCENDANT_SUBAGENTS,
                f"Root node {current_cid!r} (depth {effective_depth}) was not reaped (require_killed=True).",
            )

        nodes[current_cid] = node_info

        for child_cid in spawned_children:
            if child_cid not in seen:
                seen.add(child_cid)
                queue.append((child_cid, current_cid, effective_depth + 1))

    return HarvestResult(
        {
            "valid": len(errors) == 0,
            "errors": errors,
            "visited_cids": visited_cids,
            "nodes": nodes,
            "max_depth_observed": max_depth_observed,
            "max_depth": max_depth_observed,
            "node_count": len(visited_cids),
        }
    )


__all__ = [
    "HarvestResult",
    "TAG_DESCENDANT_FLASH_LEAK",
    "TAG_DESCENDANT_SILENT_DROP",
    "TAG_DESCENDANT_STILL_RUNNING",
    "TAG_OVERSIZED_UPWARD_RELAY",
    "TAG_UNREAPED_DESCENDANT_SUBAGENTS",
    "harvest_subagent_tree",
]
