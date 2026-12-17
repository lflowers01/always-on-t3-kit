#!/usr/bin/env python3
"""Thread classification, topology routing, sibling contract validation, settlement planning, wave admission, reminder targeting, and morning reporting.

Usage:
  python ~/.agents/skills/overnight-watch/scripts/t3_watch_ledger.py classify --threads <path> [--json]
  python ~/.agents/skills/overnight-watch/scripts/t3_watch_ledger.py settle-plan --threads <path> [--json]
  python ~/.agents/skills/overnight-watch/scripts/t3_watch_ledger.py wave-gate [--telemetry-json <path>] [--no-ram-cap] [--json]
  python ~/.agents/skills/overnight-watch/scripts/t3_watch_ledger.py reminder-targets --threads <path> [--no-ram-cap] [--json]
  python ~/.agents/skills/overnight-watch/scripts/t3_watch_ledger.py morning-table --threads <path> [--json]
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import io
import json
import math
from pathlib import Path
import posixpath
import re
import sys
from typing import Any, Mapping, Sequence

sys.dont_write_bytecode = True

CATEGORIES: tuple[str, ...] = (
    "supervisor_self",
    "consolidated_watcher",
    "do_not_disturb",
    "redundant_watcher",
    "settleable_subagent",
    "running_subagent",
    "priority_existing",
    "local_spawned",
    "active_existing",
)

SWARM_TOPOLOGIES: tuple[str, ...] = (
    "scout_synth",
    "dag_swarm",
    "tournament",
    "synthesis_studio",
    "hierarchical_subswarm",
    "run_workflow_pipeline",
)

SENTINEL_TOPOLOGIES: tuple[str, ...] = (
    "none_do_not_disturb",
    "none_drain_and_settle",
    "leaf_worker_no_children",
)

ALL_TOPOLOGIES: tuple[str, ...] = SWARM_TOPOLOGIES + SENTINEL_TOPOLOGIES

HIERARCHICAL_SUBSWARM_PHRASES: tuple[str, ...] = (
    "sub-coordinator",
    "subswarm",
    "swarms inside",
    "mega coordinator",
    "multi-deliverable coordinator",
)

RUN_WORKFLOW_PHRASES: tuple[str, ...] = (
    "run_workflow",
    "workflow pipeline",
    "workflow script",
    "staged pipeline",
    "fan-out workflow",
)

TOURNAMENT_PHRASES: tuple[str, ...] = (
    "tournament",
    "lean",
    "certificates",
    "arbitrage",
    "sandbox game",
    "3d",
    "hillclimb",
    "ui redesign",
    "kernel",
    "solver",
)

SYNTHESIS_STUDIO_PHRASES: tuple[str, ...] = (
    "synthesis studio",
    "research report",
    "literature",
    "memo",
    "spec",
    "social growth",
    "follower growth",
    "open problem",
)

SCOUT_SYNTH_PHRASES: tuple[str, ...] = (
    "cost breakdown",
    "skill upgrade",
    "imu",
    "nowcast",
    "calibration",
    "shared-schema",
    "coupled",
    "fine-tune",
)

INTERACTIVE_MODES: frozenset[str] = frozenset(
    {"interactive", "study", "tutor", "grill-me", "plan"}
)

MODEL_POLICY: str = "emulated_antigravity_only_no_flash"
WRITE_SET_INVARIANT: str = "W(child) subseteq W(parent); pairwise-disjoint sibling writes"

DEFAULT_PRIORITY_PREFIXES: tuple[str, ...] = ()

TERMINAL_SUBAGENT_STATUSES: frozenset[str] = frozenset(
    {"idle", "completed", "stopped", "failed", "cancelled", "canceled", "done"}
)

PROTECTED_CATEGORIES: frozenset[str] = frozenset(
    {
        "supervisor_self",
        "consolidated_watcher",
        "do_not_disturb",
        "priority_existing",
        "local_spawned",
        "active_existing",
    }
)

SETTLE_ELIGIBLE_CATEGORIES: frozenset[str] = frozenset(
    {"redundant_watcher", "settleable_subagent"}
)

PRESERVE_IF_EMPTY_KEYS: frozenset[str] = frozenset(
    {
        "title",
        "createdBy",
        "creationSource",
        "projectId",
        "parentThreadId",
        "relationshipToParent",
        "link",
        "model",
        "providerInstanceId",
    }
)

ID_NAMESPACE_PREFIXES: tuple[str, ...] = (
    "mcp:launch:",
    "mcp:",
    "thread:subagent:",
    "thread:delegated-task:",
)

DIRECTOR_TITLE_RE = re.compile(
    r"(?:watch|monitor|batch)\s*(?:studio|controller)?\s*[\u00b7\-:|]\s*director",
    re.IGNORECASE,
)
REDUNDANT_CLOCK_RE = re.compile(
    r"(?:(?:watch|monitor|batch)\s*(?:studio|controller)?\s*[\u00b7\-:|]\s*clock|heartbeat\s+clock\s*:?|\b(?:clock|poller)\b)",
    re.IGNORECASE,
)
TUTOR_WORD_RE = re.compile(r"\btutor(?:ing|s)?\b", re.IGNORECASE)
COURSE_CODE_RE = re.compile(
    r"\b(?:CHM|CHEM|MA|MATH|PHYS|ENG|ENGR|COM|CS|ECE|ME|STAT|BIOL|BIO)\s*\d{3,4}[A-Z]?\b"
)
STUDY_EXTRA_RE = re.compile(
    r"\b(?:homework|coursework|midterm|grill-me|do[-\s]?not[-\s]?disturb|keep[-\s]?open|no[-\s]?settle)\b",
    re.IGNORECASE,
)
LOCAL_USER_PATH_RE = re.compile(
    r"(?:[A-Za-z]:[\\/]|(?<![A-Za-z0-9_.-])/)" + r"(?:Users|home)[\\/][A-Za-z0-9._-]+",
    re.IGNORECASE,
)
EM_DASH_CHAR = chr(0x2014)
EN_DASH_CHAR = chr(0x2013)


def _parse_csv_ids(raw: str | Sequence[str] | None) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, str):
        return [tok.strip() for tok in raw.split(",") if tok.strip()]
    out: list[str] = []
    for item in raw:
        if isinstance(item, str):
            out.extend(tok.strip() for tok in item.split(",") if tok.strip())
        elif item is not None:
            val = str(item).strip()
            if val:
                out.append(val)
    return out


def _first_finite_float(mapping: Mapping[str, Any], keys: Sequence[str]) -> float | None:
    for key in keys:
        val = mapping.get(key)
        if isinstance(val, bool) or val is None:
            continue
        if isinstance(val, (int, float)):
            fval = float(val)
            if math.isfinite(fval):
                return fval
        if isinstance(val, str) and val.strip():
            try:
                fval = float(val.strip().rstrip("%"))
                if math.isfinite(fval):
                    return fval
            except ValueError:
                continue
    return None


def _unwrap_json_payload(obj: Any, max_depth: int = 4) -> Any:
    current = obj
    for _ in range(max_depth):
        if isinstance(current, str):
            stripped = current.strip()
            if stripped and stripped[0] in "[{":
                try:
                    current = json.loads(stripped)
                    continue
                except json.JSONDecodeError:
                    break
            break
        if isinstance(current, dict):
            if "threads" in current or "items" in current or "contracts" in current:
                break
            if "output" in current and current["output"] is not None:
                inner = current["output"]
                if isinstance(inner, (dict, list)):
                    current = inner
                    continue
                if isinstance(inner, str) and inner.strip()[:1] in "[{":
                    try:
                        current = json.loads(inner.strip())
                        continue
                    except json.JSONDecodeError:
                        break
            if "result" in current and isinstance(current["result"], (dict, list, str)):
                inner_res = current["result"]
                if isinstance(inner_res, (dict, list)):
                    current = inner_res
                    continue
                if isinstance(inner_res, str) and inner_res.strip()[:1] in "[{":
                    try:
                        current = json.loads(inner_res.strip())
                        continue
                    except json.JSONDecodeError:
                        break
            content_list = current.get("content")
            if (
                isinstance(content_list, list)
                and len(content_list) == 1
                and isinstance(content_list[0], dict)
                and isinstance(content_list[0].get("text"), str)
            ):
                txt = content_list[0]["text"].strip()
                if txt[:1] in "[{":
                    try:
                        current = json.loads(txt)
                        continue
                    except json.JSONDecodeError:
                        break
        break
    return current


def load_json_file(path: Path) -> Any:
    raw_text = path.read_text(encoding="utf-8-sig")
    parsed = json.loads(raw_text)
    return _unwrap_json_payload(parsed)


def load_threads_payload(path: Path) -> tuple[list[dict[str, Any]], str | None]:
    payload = load_json_file(path)
    if isinstance(payload, list):
        threads = [item for item in payload if isinstance(item, dict)]
        return threads, None
    if isinstance(payload, dict):
        raw_list = payload.get("threads")
        if not isinstance(raw_list, list):
            raw_list = payload.get("items")
        if not isinstance(raw_list, list):
            raise ValueError(f"JSON object in {path} lacks a 'threads' or 'items' list.")
        curr_id_raw = payload.get("currentThreadId")
        curr_id = str(curr_id_raw).strip() if isinstance(curr_id_raw, str) and curr_id_raw.strip() else None
        return [item for item in raw_list if isinstance(item, dict)], curr_id
    raise ValueError(f"Unsupported thread payload root type {type(payload).__name__} in {path}.")


def _parse_iso_timestamp(value: Any) -> float:
    if not isinstance(value, str) or not value.strip():
        return -1.0
    norm = value.strip()
    if norm.endswith("Z"):
        norm = norm[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(norm).timestamp()
    except ValueError:
        return -1.0


def _entry_richness(entry: dict[str, Any]) -> tuple[int, int, int]:
    populated = 0
    for val in entry.values():
        if val is None or val == "" or val == []:
            continue
        populated += 1
    item_cnt = entry.get("itemCount")
    norm_items = int(item_cnt) if isinstance(item_cnt, int) and not isinstance(item_cnt, bool) else -1
    return (populated, norm_items, len(entry))


def _merge_thread_entries(existing: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    ts_existing = _parse_iso_timestamp(existing.get("updatedAt") or existing.get("createdAt"))
    ts_incoming = _parse_iso_timestamp(incoming.get("updatedAt") or incoming.get("createdAt"))
    rich_existing = _entry_richness(existing)
    rich_incoming = _entry_richness(incoming)

    if ts_incoming != ts_existing and ts_incoming >= 0 and ts_existing >= 0:
        incoming_wins = ts_incoming > ts_existing
    elif rich_incoming != rich_existing:
        incoming_wins = rich_incoming > rich_existing
    else:
        incoming_wins = ts_incoming >= ts_existing

    winner, loser = (incoming, existing) if incoming_wins else (existing, incoming)
    merged = dict(loser)
    for key, val in winner.items():
        if (val is None or val == "") and key in PRESERVE_IF_EMPTY_KEYS:
            prior = loser.get(key)
            if prior is not None and prior != "":
                merged[key] = prior
                continue
        merged[key] = val
    return merged


def merge_and_deduplicate_threads(
    primary_threads: Sequence[dict[str, Any]],
    extra_threads: Sequence[dict[str, Any]] = (),
) -> list[dict[str, Any]]:
    by_id: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for source in (primary_threads, extra_threads):
        for item in source:
            if not isinstance(item, dict):
                continue
            tid = str(item.get("threadId") or item.get("id") or "").strip()
            if not tid:
                continue
            normalized = dict(item)
            normalized["threadId"] = tid
            if tid not in by_id:
                by_id[tid] = normalized
                order.append(tid)
            else:
                by_id[tid] = _merge_thread_entries(by_id[tid], normalized)
    return [by_id[tid] for tid in order]


def _id_matches(tid: str, patterns: Sequence[str]) -> bool:
    if not tid or not patterns:
        return False
    tid_low = tid.lower()
    stripped_variants = [tid_low]
    for pfx in ID_NAMESPACE_PREFIXES:
        if tid_low.startswith(pfx):
            stripped_variants.append(tid_low[len(pfx) :])
    for raw_pat in patterns:
        pat = raw_pat.strip().lower()
        if not pat:
            continue
        if tid_low == pat or tid_low.startswith(pat):
            return True
        if len(pat) >= 6 and any(v == pat or v.startswith(pat) for v in stripped_variants[1:]):
            return True
    return False


def _ids_match_bidirectional(tid: str, candidate_id: str) -> bool:
    if not tid or not candidate_id:
        return False
    if _id_matches(tid, (candidate_id,)):
        return True
    if len(tid.strip()) >= 6 and _id_matches(candidate_id, (tid,)):
        return True
    return False


def _coerce_path_list(val: Any) -> list[str]:
    if val is None:
        return []
    if isinstance(val, str):
        stripped = val.strip()
        return [stripped] if stripped else []
    if isinstance(val, Sequence) and not isinstance(val, (bytes, bytearray)):
        out: list[str] = []
        for item in val:
            if item is None:
                continue
            sval = str(item).strip()
            if sval:
                out.append(sval)
        return out
    return []


def _normalize_contract_path(raw_path: Any) -> str:
    text = str(raw_path or "").strip().replace("\\", "/")
    if not text:
        return ""
    if text == "~" or text.startswith("~/"):
        text = Path(text).expanduser().as_posix()
    text = re.sub(r"/+", "/", text)
    if text != "/":
        text = text.rstrip("/")
    normed = posixpath.normpath(text)
    if normed != "/":
        normed = normed.rstrip("/")
    return normed.lower()


def _path_is_within(raw_child: Any, raw_parent: Any) -> bool:
    norm_child = _normalize_contract_path(raw_child)
    norm_parent = _normalize_contract_path(raw_parent)
    if not norm_child or not norm_parent:
        return False
    if norm_child == norm_parent:
        return True
    if norm_parent == "/" and norm_child.startswith("/"):
        return True
    child_is_rel = not norm_child.startswith("/") and ":" not in norm_child.split("/")[0]
    if norm_parent == "." and child_is_rel:
        return True
    return norm_child.startswith(norm_parent + "/")


def _paths_overlap(raw_a: Any, raw_b: Any) -> bool:
    norm_a = _normalize_contract_path(raw_a)
    norm_b = _normalize_contract_path(raw_b)
    if not norm_a or not norm_b:
        return False
    if norm_a == norm_b:
        return True
    if norm_a == "/" and norm_b.startswith("/"):
        return True
    if norm_b == "/" and norm_a.startswith("/"):
        return True
    a_is_rel = not norm_a.startswith("/") and ":" not in norm_a.split("/")[0]
    b_is_rel = not norm_b.startswith("/") and ":" not in norm_b.split("/")[0]
    if norm_a == "." and b_is_rel:
        return True
    if norm_b == "." and a_is_rel:
        return True
    return norm_b.startswith(norm_a + "/") or norm_a.startswith(norm_b + "/")


def load_sibling_contracts(
    source: Path | str | Mapping[str, Any] | Sequence[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    if source is None:
        return []
    if isinstance(source, str):
        stripped = source.strip()
        if not stripped:
            return []
        if stripped[0] in "[{":
            payload = _unwrap_json_payload(json.loads(stripped))
        else:
            payload = load_json_file(Path(stripped).expanduser())
    elif isinstance(source, Path):
        payload = load_json_file(source.expanduser())
    else:
        payload = source
    if isinstance(payload, Mapping):
        raw_contracts = payload.get("contracts")
        if not isinstance(raw_contracts, list):
            raise ValueError("Sibling contracts JSON object must contain a 'contracts' list.")
        return [dict(item) for item in raw_contracts if isinstance(item, Mapping)]
    if isinstance(payload, Sequence) and not isinstance(payload, (str, bytes, bytearray)):
        return [dict(item) for item in payload if isinstance(item, Mapping)]
    raise ValueError(f"Unsupported sibling contracts payload type: {type(payload).__name__}")


def validate_sibling_contracts(
    contracts_input: Path | str | Mapping[str, Any] | Sequence[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    contracts = load_sibling_contracts(contracts_input)
    overlaps: list[dict[str, Any]] = []
    enriched_contracts: list[dict[str, Any]] = []

    for idx, entry in enumerate(contracts):
        producer_id = str(
            entry.get("producer_id") or entry.get("producer_thread_id") or entry.get("producer") or ""
        ).strip()
        consumer_id = str(
            entry.get("consumer_id") or entry.get("consumer_thread_id") or entry.get("consumer") or ""
        ).strip()
        shared_export_dir = str(entry.get("shared_export_dir") or "").strip()
        producer_write_set = _coerce_path_list(
            entry.get("producer_write_set") if "producer_write_set" in entry else entry.get("producer_repo")
        )
        consumer_write_set = _coerce_path_list(
            entry.get("consumer_write_set") if "consumer_write_set" in entry else entry.get("consumer_repo")
        )
        artifact_desc_raw = entry.get("artifact_description")
        artifact_description = str(artifact_desc_raw).strip() if artifact_desc_raw is not None else ""

        contract_overlaps: list[dict[str, Any]] = []
        if (
            not producer_id
            or not consumer_id
            or _ids_match_bidirectional(producer_id, consumer_id)
            or not shared_export_dir
            or not producer_write_set
            or not consumer_write_set
        ):
            issue = {
                "contract_index": idx,
                "producer_id": producer_id,
                "consumer_id": consumer_id,
                "reason": "incomplete_sibling_contract",
            }
            contract_overlaps.append(issue)
            overlaps.append(issue)
        for p_path in producer_write_set:
            for c_path in consumer_write_set:
                if _paths_overlap(p_path, c_path):
                    issue = {
                        "contract_index": idx,
                        "producer_id": producer_id,
                        "consumer_id": consumer_id,
                        "reason": "producer_consumer_write_set_overlap",
                        "producer_path": p_path,
                        "consumer_path": c_path,
                        "normalized_producer_path": _normalize_contract_path(p_path),
                        "normalized_consumer_path": _normalize_contract_path(c_path),
                    }
                    contract_overlaps.append(issue)
                    overlaps.append(issue)

        if shared_export_dir:
            if producer_write_set and not any(_path_is_within(shared_export_dir, p_path) for p_path in producer_write_set):
                issue = {
                    "contract_index": idx,
                    "producer_id": producer_id,
                    "consumer_id": consumer_id,
                    "reason": "shared_export_dir_outside_producer_write_set",
                    "shared_export_dir": shared_export_dir,
                }
                contract_overlaps.append(issue)
                overlaps.append(issue)
            for c_path in consumer_write_set:
                if _paths_overlap(shared_export_dir, c_path):
                    issue = {
                        "contract_index": idx,
                        "producer_id": producer_id,
                        "consumer_id": consumer_id,
                        "reason": "consumer_writes_shared_export_dir",
                        "shared_export_dir": shared_export_dir,
                        "consumer_path": c_path,
                        "normalized_shared_export_dir": _normalize_contract_path(shared_export_dir),
                        "normalized_consumer_path": _normalize_contract_path(c_path),
                    }
                    contract_overlaps.append(issue)
                    overlaps.append(issue)

        is_disjoint = len(contract_overlaps) == 0
        enriched_entry = dict(entry)
        enriched_entry.update(
            {
                "producer_id": producer_id,
                "consumer_id": consumer_id,
                "shared_export_dir": shared_export_dir,
                "producer_write_set": producer_write_set,
                "consumer_write_set": consumer_write_set,
                "artifact_description": artifact_description,
                "producer_access_mode": "read_write_export",
                "consumer_access_mode": "read_only_import",
                "access_modes": {
                    "producer": "read_write_export",
                    "consumer": "read_only_import",
                },
                "write_sets_disjoint": is_disjoint,
                "valid": is_disjoint,
                "overlaps": contract_overlaps,
            }
        )
        enriched_contracts.append(enriched_entry)

    # Check pairwise cross-contract write-set overlaps across distinct threads.
    thread_writes: list[tuple[int, str, str]] = []
    for idx, entry in enumerate(enriched_contracts):
        p_id = entry["producer_id"]
        c_id = entry["consumer_id"]
        for p_path in entry["producer_write_set"]:
            if p_id:
                thread_writes.append((idx, p_id, p_path))
        if p_id and entry["shared_export_dir"]:
            thread_writes.append((idx, p_id, entry["shared_export_dir"]))
        for c_path in entry["consumer_write_set"]:
            if c_id:
                thread_writes.append((idx, c_id, c_path))
    for i in range(len(thread_writes)):
        idx_a, tid_a, path_a = thread_writes[i]
        for j in range(i + 1, len(thread_writes)):
            idx_b, tid_b, path_b = thread_writes[j]
            if idx_a == idx_b or _ids_match_bidirectional(tid_a, tid_b):
                continue
            if _paths_overlap(path_a, path_b):
                issue = {
                    "contract_index": idx_b,
                    "other_contract_index": idx_a,
                    "thread_a": tid_a,
                    "thread_b": tid_b,
                    "reason": "cross_contract_write_set_overlap",
                    "path_a": path_a,
                    "path_b": path_b,
                }
                overlaps.append(issue)
                for c_idx in (idx_a, idx_b):
                    enriched_contracts[c_idx]["overlaps"].append(issue)
                    enriched_contracts[c_idx]["write_sets_disjoint"] = False
                    enriched_contracts[c_idx]["valid"] = False

    return {
        "valid": len(overlaps) == 0,
        "contracts_checked": len(contracts),
        "overlaps": overlaps,
        "contracts": enriched_contracts,
    }


def _build_sibling_links_for_thread(
    tid: str,
    enriched_contracts: Sequence[dict[str, Any]],
) -> list[dict[str, Any]]:
    links: list[dict[str, Any]] = []
    if not tid:
        return links
    for contract in enriched_contracts:
        prod_id = contract["producer_id"]
        cons_id = contract["consumer_id"]
        if _ids_match_bidirectional(tid, prod_id):
            links.append(
                {
                    "role": "producer",
                    "access_mode": "read_write_export",
                    "producer_id": prod_id,
                    "consumer_id": cons_id,
                    "peer_thread_id": cons_id,
                    "shared_export_dir": contract["shared_export_dir"],
                    "producer_write_set": list(contract["producer_write_set"]),
                    "consumer_write_set": list(contract["consumer_write_set"]),
                    "artifact_description": contract["artifact_description"],
                    "write_sets_disjoint": bool(contract["write_sets_disjoint"]),
                    "overlaps": list(contract["overlaps"]),
                }
            )
        if _ids_match_bidirectional(tid, cons_id):
            links.append(
                {
                    "role": "consumer",
                    "access_mode": "read_only_import",
                    "producer_id": prod_id,
                    "consumer_id": cons_id,
                    "peer_thread_id": prod_id,
                    "shared_export_dir": contract["shared_export_dir"],
                    "producer_write_set": list(contract["producer_write_set"]),
                    "consumer_write_set": list(contract["consumer_write_set"]),
                    "artifact_description": contract["artifact_description"],
                    "write_sets_disjoint": bool(contract["write_sets_disjoint"]),
                    "overlaps": list(contract["overlaps"]),
                }
            )
    return links


def _parse_topology_overrides(
    raw: Path | Mapping[str, str] | Sequence[tuple[str, str] | str] | str | None,
) -> list[tuple[str, str]]:
    if raw is None:
        return []
    if isinstance(raw, Path):
        return _parse_topology_overrides(load_json_file(raw.expanduser()))
    pairs: list[tuple[str, str]] = []
    if isinstance(raw, str):
        stripped = raw.strip()
        if not stripped:
            return []
        if stripped[0] in "[{":
            return _parse_topology_overrides(_unwrap_json_payload(json.loads(stripped)))
        if "=" not in stripped:
            cand_path = Path(stripped).expanduser()
            if cand_path.is_file():
                return _parse_topology_overrides(load_json_file(cand_path))
        for tok in stripped.split(","):
            item = tok.strip()
            if not item:
                continue
            if "=" not in item:
                raise ValueError(
                    f"Invalid topology override '{item}'; expected <id_or_prefix>=<topology> or JSON."
                )
            pat, topo = item.split("=", 1)
            pat_clean = pat.strip()
            topo_clean = topo.strip().lower()
            if not pat_clean or topo_clean not in ALL_TOPOLOGIES:
                raise ValueError(f"Unsupported topology override '{item}'.")
            pairs.append((pat_clean, topo_clean))
        return pairs
    if isinstance(raw, Mapping):
        for key, val in raw.items():
            pat_clean = str(key).strip()
            topo_clean = str(val).strip().lower()
            if not pat_clean or topo_clean not in ALL_TOPOLOGIES:
                raise ValueError(f"Unsupported topology override '{key}={val}'.")
            pairs.append((pat_clean, topo_clean))
        return pairs
    for entry in raw:
        if isinstance(entry, str):
            pairs.extend(_parse_topology_overrides(entry))
        elif isinstance(entry, Mapping):
            pairs.extend(_parse_topology_overrides(entry))
        elif isinstance(entry, Sequence) and len(entry) == 2:
            pat_clean = str(entry[0]).strip()
            topo_clean = str(entry[1]).strip().lower()
            if not pat_clean or topo_clean not in ALL_TOPOLOGIES:
                raise ValueError(f"Unsupported topology override '{entry}'.")
            pairs.append((pat_clean, topo_clean))
        else:
            raise ValueError(f"Invalid topology override entry: {entry!r}")
    return pairs


def _first_matching_phrase(title_low: str, phrases: Sequence[str]) -> str | None:
    for phrase in phrases:
        if len(phrase) <= 4 and phrase.isalnum():
            if re.search(rf"\b{re.escape(phrase)}\b", title_low):
                return phrase
        elif phrase in title_low:
            return phrase
    return None


def _recommend_topology(
    *,
    tid: str,
    title: str,
    category: str,
    raw: Mapping[str, Any],
    override_pairs: Sequence[tuple[str, str]] = (),
) -> tuple[str, str]:
    if category == "do_not_disturb":
        return ("none_do_not_disturb", "sentinel_do_not_disturb")
    if category == "redundant_watcher":
        return ("none_drain_and_settle", "sentinel_redundant_watcher")
    if category in {"settleable_subagent", "running_subagent"}:
        return ("leaf_worker_no_children", f"sentinel_{category}")

    for pat, topo in override_pairs:
        if _id_matches(tid, (pat,)):
            return (topo, f"cli_topology_override:{pat}")

    for field_name in ("topologyOverride", "recommendedTopology"):
        raw_val = raw.get(field_name)
        if isinstance(raw_val, str):
            cand = raw_val.strip().lower()
            if cand in ALL_TOPOLOGIES:
                return (cand, f"thread_field:{field_name}")

    rho_val = _first_finite_float(raw, ("couplingRho", "rho_x"))
    if rho_val is not None:
        if rho_val >= 0.35:
            return ("scout_synth", f"coupling_rho_ge_0.35:{rho_val:.3f}")
        return ("dag_swarm", f"coupling_rho_lt_0.35:{rho_val:.3f}")

    title_low = title.lower()

    if category in {"supervisor_self", "consolidated_watcher"}:
        return ("hierarchical_subswarm", f"control_category:{category}")
    if bool(raw.get("hasSubcoordinators")):
        return ("hierarchical_subswarm", "flag:hasSubcoordinators")
    matched = _first_matching_phrase(title_low, HIERARCHICAL_SUBSWARM_PHRASES)
    if matched is not None:
        return ("hierarchical_subswarm", f"title_phrase:{matched}")

    if bool(raw.get("useRunWorkflow")):
        return ("run_workflow_pipeline", "flag:useRunWorkflow")
    matched = _first_matching_phrase(title_low, RUN_WORKFLOW_PHRASES)
    if matched is not None:
        return ("run_workflow_pipeline", f"title_phrase:{matched}")

    matched = _first_matching_phrase(title_low, TOURNAMENT_PHRASES)
    if matched is not None:
        return ("tournament", f"title_phrase:{matched}")

    matched = _first_matching_phrase(title_low, SYNTHESIS_STUDIO_PHRASES)
    if matched is not None:
        return ("synthesis_studio", f"title_phrase:{matched}")

    matched = _first_matching_phrase(title_low, SCOUT_SYNTH_PHRASES)
    if matched is not None:
        return ("scout_synth", f"title_phrase:{matched}")

    return ("dag_swarm", "default_disjoint_dag_swarm")


def _is_dnd_study_title(title: str) -> bool:
    low = title.lower()
    if "study exam" in low:
        return True
    if "exam " in low or low.endswith(" exam"):
        return True
    if TUTOR_WORD_RE.search(low):
        return True
    if "flashcard" in low:
        return True
    if "practice quiz" in low:
        return True
    if "lms study" in low or "course study" in low:
        return True
    if COURSE_CODE_RE.search(title) or STUDY_EXTRA_RE.search(low):
        return True
    return False


def _is_subagent_thread(tid: str, relationship_to_parent: str) -> bool:
    if relationship_to_parent.lower() == "subagent":
        return True
    low_tid = tid.lower()
    return low_tid.startswith(("thread:subagent:", "thread:delegated-task:"))


def _is_dormant_thread(item: Mapping[str, Any]) -> bool:
    return bool(item.get("settled") or item.get("snoozed") or item.get("archived"))


def _is_active_snooze(raw: Mapping[str, Any]) -> bool:
    until = raw.get("snoozedUntil")
    if isinstance(until, str) and until.strip():
        iso = until.strip()
        if iso.endswith("Z"):
            iso = iso[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(iso)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt > datetime.now(timezone.utc)
        except ValueError:
            return True
    return bool(raw.get("snoozed", False))


def _determine_category(
    tid: str,
    title: str,
    status: str,
    pinned: bool,
    created_by: str,
    is_subagent: bool,
    supervisor_ids: Sequence[str],
    watcher_ids: Sequence[str],
    dnd_ids: Sequence[str],
    priority_ids: Sequence[str],
    interaction_mode: str = "",
) -> str:
    title_low = title.lower()

    if _id_matches(tid, supervisor_ids) or (
        not is_subagent
        and ("overnight t3 thread supervision" in title_low or "overnight watch" in title_low)
    ):
        return "supervisor_self"

    if _id_matches(tid, watcher_ids) or (
        not is_subagent and bool(DIRECTOR_TITLE_RE.search(title)) and not _id_matches(tid, dnd_ids)
    ):
        return "consolidated_watcher"

    if (
        _id_matches(tid, dnd_ids)
        or pinned
        or interaction_mode in INTERACTIVE_MODES
        or (not is_subagent and _is_dnd_study_title(title))
    ):
        return "do_not_disturb"

    if is_subagent:
        if status in TERMINAL_SUBAGENT_STATUSES:
            return "settleable_subagent"
        return "running_subagent"

    if _id_matches(tid, priority_ids):
        return "priority_existing"

    if (
        created_by == "agent"
        and ("(local)" in title_low or "zerg mega cook" in title_low)
        and not (
            "(public)" in title_low
            or "open problem" in title_low
        )
    ):
        return "local_spawned"

    if not is_subagent and bool(REDUNDANT_CLOCK_RE.search(title)):
        return "redundant_watcher"

    return "active_existing"


def _compute_settle_blocker(
    category: str,
    settled: bool,
    status: str,
    pending_bg_count: int,
    can_settle_now: bool,
    settle_protected: bool = False,
) -> str | None:
    if can_settle_now:
        return None
    if settled:
        return "already_settled"
    if category == "do_not_disturb":
        return "do_not_disturb_protected"
    if category in ("supervisor_self", "consolidated_watcher"):
        return "supervisor_or_consolidated_watcher"
    if category in ("priority_existing", "local_spawned", "active_existing"):
        return "active_work_thread"
    if settle_protected:
        return "do_not_disturb_protected"
    if status == "running" or category == "running_subagent":
        return "running_turn_must_stop_or_complete_first"
    if pending_bg_count > 0:
        return "pending_background_tasks"
    return "running_turn_must_stop_or_complete_first"


def classify_thread(
    raw: dict[str, Any],
    *,
    supervisor_ids: Sequence[str] = (),
    watcher_ids: Sequence[str] = (),
    dnd_ids: Sequence[str] = (),
    priority_ids: Sequence[str] = DEFAULT_PRIORITY_PREFIXES,
    local_parent_ids: set[str] | None = None,
    topology_overrides: Path | Mapping[str, str] | Sequence[tuple[str, str] | str] | str | None = None,
    sibling_links: Sequence[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    tid = str(raw.get("threadId") or raw.get("id") or "").strip()
    title = str(raw.get("title") or "").strip()
    status = str(raw.get("status") or raw.get("runState") or raw.get("state") or "unknown").strip().lower()
    settled = bool(raw.get("settled", False))
    pinned = bool(raw.get("pinned", False))
    snoozed = _is_active_snooze(raw)
    archived = bool(raw.get("archived", False))
    auto_settle_disabled = bool(raw.get("auto_settle_disabled") or raw.get("autoSettleDisabled"))
    interaction_mode = str(raw.get("interactionMode") or "").strip().lower()
    created_by_raw = raw.get("createdBy")
    created_by = str(created_by_raw).strip().lower() if created_by_raw is not None else ""
    rel_raw = raw.get("relationshipToParent")
    rel_parent = str(rel_raw).strip() if rel_raw is not None else ""
    parent_tid_raw = raw.get("parentThreadId")
    parent_tid = str(parent_tid_raw).strip() if isinstance(parent_tid_raw, str) and parent_tid_raw.strip() else None
    pending_bg_raw = raw.get("pendingBackgroundTasks")
    pending_bg = list(pending_bg_raw) if isinstance(pending_bg_raw, list) else []

    is_subagent = _is_subagent_thread(tid, rel_parent)
    category = _determine_category(
        tid=tid,
        title=title,
        status=status,
        pinned=pinned,
        created_by=created_by,
        is_subagent=is_subagent,
        supervisor_ids=supervisor_ids,
        watcher_ids=watcher_ids,
        dnd_ids=dnd_ids,
        priority_ids=priority_ids,
        interaction_mode=interaction_mode,
    )

    is_local_descendant = bool(
        is_subagent
        and parent_tid is not None
        and local_parent_ids is not None
        and any(_ids_match_bidirectional(parent_tid, lp) for lp in local_parent_ids)
    )
    if category == "do_not_disturb":
        publicity_gate = "read_only_do_not_disturb"
    elif category == "local_spawned" or is_local_descendant:
        publicity_gate = "local_only_hold"
    else:
        publicity_gate = "preserve_existing_permissions"

    send_blocked = bool(
        category == "do_not_disturb"
        or interaction_mode in INTERACTIVE_MODES
        or snoozed
        or archived
    )
    steer_allowed = bool(status == "running" and not send_blocked)
    recommended_send_mode = "do_not_send" if send_blocked else "auto"
    settle_protected = bool(
        snoozed or archived or auto_settle_disabled or interaction_mode in INTERACTIVE_MODES
    )
    can_settle_now = bool(
        (not settled)
        and (not settle_protected)
        and (status != "running")
        and (len(pending_bg) == 0)
        and (category in SETTLE_ELIGIBLE_CATEGORIES)
    )
    settle_blocker = _compute_settle_blocker(
        category=category,
        settled=settled,
        status=status,
        pending_bg_count=len(pending_bg),
        can_settle_now=can_settle_now,
        settle_protected=settle_protected,
    )

    override_pairs = _parse_topology_overrides(topology_overrides)
    recommended_topology, topology_reason = _recommend_topology(
        tid=tid,
        title=title,
        category=category,
        raw=raw,
        override_pairs=override_pairs,
    )

    if sibling_links is not None:
        resolved_links = [dict(link) for link in sibling_links if isinstance(link, Mapping)]
    elif isinstance(raw.get("sibling_links"), list):
        resolved_links = [dict(link) for link in raw["sibling_links"] if isinstance(link, Mapping)]
    else:
        resolved_links = []

    enriched = dict(raw)
    enriched.update(
        {
            "threadId": tid,
            "title": title,
            "status": status,
            "settled": settled,
            "pinned": pinned,
            "snoozed": snoozed,
            "archived": archived,
            "auto_settle_disabled": auto_settle_disabled,
            "requires_settle_guard": bool(category in SETTLE_ELIGIBLE_CATEGORIES),
            "parentThreadId": parent_tid,
            "relationshipToParent": rel_parent or None,
            "pendingBackgroundTasks": pending_bg,
            "category": category,
            "publicity_gate": publicity_gate,
            "steer_allowed": steer_allowed,
            "recommended_send_mode": recommended_send_mode,
            "can_settle_now": can_settle_now,
            "settle_blocker": settle_blocker,
            "recommended_topology": recommended_topology,
            "topology_reason": topology_reason,
            "sibling_links": resolved_links,
        }
    )
    return enriched


def classify_ledger(
    threads_path: Path,
    *,
    all_threads_path: Path | None = None,
    priority_ids: Sequence[str] | None = None,
    supervisor_id: str | None = None,
    watcher_ids: Sequence[str] = (),
    dnd_ids: Sequence[str] = (),
    sibling_contracts_path: Path | str | None = None,
    sibling_contracts: Any = None,
    topology_overrides: Path | Mapping[str, str] | Sequence[tuple[str, str] | str] | str | None = None,
) -> dict[str, Any]:
    primary_list, primary_curr = load_threads_payload(threads_path)
    extra_list: list[dict[str, Any]] = []
    extra_curr: str | None = None
    if all_threads_path is not None:
        extra_list, extra_curr = load_threads_payload(all_threads_path)

    deduped = merge_and_deduplicate_threads(primary_list, extra_list)
    effective_curr = primary_curr or extra_curr

    sup_ids: list[str] = []
    if supervisor_id:
        sup_ids.extend(_parse_csv_ids(supervisor_id))
    if effective_curr and effective_curr not in sup_ids:
        sup_ids.append(effective_curr)

    eff_priority = tuple(_parse_csv_ids(priority_ids)) if priority_ids is not None else DEFAULT_PRIORITY_PREFIXES
    eff_watchers = _parse_csv_ids(watcher_ids)
    eff_dnd = _parse_csv_ids(dnd_ids)
    override_pairs = _parse_topology_overrides(topology_overrides)

    contracts_source = sibling_contracts if sibling_contracts is not None else sibling_contracts_path
    sibling_validation = validate_sibling_contracts(contracts_source)

    prelim = [
        classify_thread(
            item,
            supervisor_ids=sup_ids,
            watcher_ids=eff_watchers,
            dnd_ids=eff_dnd,
            priority_ids=eff_priority,
            topology_overrides=override_pairs,
        )
        for item in deduped
    ]
    local_parent_ids: set[str] = {t["threadId"] for t in prelim if t["category"] == "local_spawned"}
    changed = True
    while changed:
        changed = False
        for t in prelim:
            tid_p = t["threadId"]
            parent_p = t.get("parentThreadId")
            if (
                isinstance(parent_p, str)
                and parent_p.strip()
                and tid_p not in local_parent_ids
                and any(_ids_match_bidirectional(parent_p, lp) for lp in local_parent_ids)
            ):
                local_parent_ids.add(tid_p)
                changed = True

    classified: list[dict[str, Any]] = []
    for item in deduped:
        tid = str(item.get("threadId") or item.get("id") or "").strip()
        links_for_item = (
            _build_sibling_links_for_thread(tid, sibling_validation["contracts"])
            if contracts_source is not None
            else None
        )
        classified.append(
            classify_thread(
                item,
                supervisor_ids=sup_ids,
                watcher_ids=eff_watchers,
                dnd_ids=eff_dnd,
                priority_ids=eff_priority,
                local_parent_ids=local_parent_ids,
                topology_overrides=override_pairs,
                sibling_links=links_for_item,
            )
        )

    counts_by_category: dict[str, int] = {cat: 0 for cat in CATEGORIES}
    unsettled_counts_by_category: dict[str, int] = {cat: 0 for cat in CATEGORIES}
    counts_by_topology: dict[str, int] = {topo: 0 for topo in ALL_TOPOLOGIES}
    for item in classified:
        cat = item["category"]
        counts_by_category[cat] = counts_by_category.get(cat, 0) + 1
        if not _is_dormant_thread(item):
            unsettled_counts_by_category[cat] = unsettled_counts_by_category.get(cat, 0) + 1
        topo = item["recommended_topology"]
        counts_by_topology[topo] = counts_by_topology.get(topo, 0) + 1

    unsettled_count = sum(1 for item in classified if not _is_dormant_thread(item))
    settled_count = sum(1 for item in classified if item["settled"])
    settleable_now_count = sum(1 for item in classified if item["can_settle_now"])

    return {
        "command": "classify",
        "current_thread_id": effective_curr,
        "total": len(classified),
        "unsettled_count": unsettled_count,
        "settled_count": settled_count,
        "settleable_now_count": settleable_now_count,
        "counts_by_category": counts_by_category,
        "unsettled_counts_by_category": unsettled_counts_by_category,
        "counts_by_topology": counts_by_topology,
        "sibling_contract_validation": sibling_validation,
        "threads": classified,
    }


def build_settle_plan(
    threads_path: Path,
    *,
    all_threads_path: Path | None = None,
    priority_ids: Sequence[str] | None = None,
    supervisor_id: str | None = None,
    watcher_ids: Sequence[str] = (),
    dnd_ids: Sequence[str] = (),
    sibling_contracts_path: Path | str | None = None,
    sibling_contracts: Any = None,
    topology_overrides: Path | Mapping[str, str] | Sequence[tuple[str, str] | str] | str | None = None,
) -> dict[str, Any]:
    ledger = classify_ledger(
        threads_path,
        all_threads_path=all_threads_path,
        priority_ids=priority_ids,
        supervisor_id=supervisor_id,
        watcher_ids=watcher_ids,
        dnd_ids=dnd_ids,
        sibling_contracts_path=sibling_contracts_path,
        sibling_contracts=sibling_contracts,
        topology_overrides=topology_overrides,
    )
    settle_immediately: list[dict[str, Any]] = []
    blocked_running_must_drain_first: list[dict[str, Any]] = []
    protected_never_auto_settle: list[dict[str, Any]] = []

    for item in ledger["threads"]:
        if item["settled"]:
            continue
        if item["can_settle_now"]:
            settle_immediately.append(item)
        elif (
            item["category"] in PROTECTED_CATEGORIES
            or item.get("settle_blocker") == "do_not_disturb_protected"
        ):
            protected_never_auto_settle.append(item)
        else:
            blocked_running_must_drain_first.append(item)

    return {
        "command": "settle-plan",
        "settle_immediately": settle_immediately,
        "blocked_running_must_drain_first": blocked_running_must_drain_first,
        "protected_never_auto_settle": protected_never_auto_settle,
    }


def _sanitize_prose_text(value: Any) -> str:
    text = "" if value is None else str(value)
    text = text.replace(EM_DASH_CHAR, "-").replace(EN_DASH_CHAR, "-")
    text = LOCAL_USER_PATH_RE.sub("~", text)
    return text


TOPOLOGY_WORKFLOW_GUIDANCE: dict[str, str] = {
    "scout_synth": (
        "Topology workflow (scout_synth): fan out 3-5 parallel read-only L1 scouts to lock a concise ScoutBrief "
        "of shared schemas and metric keys, route coupled edits through 1 cohesive L2 pipeline writer "
        "(or K = 3..5 isolated full-slice candidates), and verify via cook_audit.py verify-deliverable plus 1 blind L5 skeptic."
    ),
    "dag_swarm": (
        "Topology workflow (dag_swarm): lock L1 bridge contracts first, dispatch 3-8+ concurrent L2 builders "
        "on pairwise-disjoint write sets, wire L3 exports with zerg_validate.py symbol-contract, "
        "run L4 integration suites, and close with zerg_validate.py orphans plus 1 blind L5 skeptic."
    ),
    "tournament": (
        "Topology workflow (tournament): lock immutable_harness_files in L1, run K = 3..5 isolated branch or worktree "
        "proposers in L2, filter candidates via deterministic test oracle and AST deduplication in L3 synthesis, "
        "and verify with 1 blind L5 skeptic."
    ),
    "synthesis_studio": (
        "Topology workflow (synthesis_studio): ground prior art with L0 scouts, lock the L1 rubric and quantitative checks, "
        "run K = 3..5 distinct lens proposers in L2, score anonymized Draft 1..K critiques in L3, "
        "render tables via cook_audit.py render-table and check-table-parity in L4, and pass cook_audit.py check-prose plus 1 blind L5 skeptic."
    ),
    "hierarchical_subswarm": (
        "Topology workflow (hierarchical_subswarm): partition multi-deliverable scopes across Depth 1 sub-coordinators "
        "(TypeName: \"self\") that manage Depth 2 leaf workers under strict W(child) subseteq W(parent) write containment, "
        "then integrate at Depth 1 and run 1 blind L5 skeptic."
    ),
    "run_workflow_pipeline": (
        "Topology workflow (run_workflow_pipeline): read the run-workflow skill and execute a Python run_workflow script "
        "using phase, parallel, pipeline, and agent(type_name=\"self\") to fan out across slices and aggregate structured outputs "
        "before blind L5 verification."
    ),
}


def _build_reminder_message(
    *,
    recommended_topology: str,
    publicity_gate: str,
    sibling_links: Sequence[dict[str, Any]],
    no_ram_cap: bool,
) -> str:
    topo_line = TOPOLOGY_WORKFLOW_GUIDANCE.get(
        recommended_topology,
        TOPOLOGY_WORKFLOW_GUIDANCE["dag_swarm"],
    )
    if publicity_gate == "local_only_hold":
        pub_line = (
            "Publicity gate (local_only_hold): keep all commits, branches, artifacts, and drafts strictly local; "
            "do not push public repositories, open external PRs, post publicly, or submit to external registries without explicit user approval."
        )
    else:
        pub_line = (
            f"Publicity gate ({publicity_gate}): preserve existing workspace permissions "
            "and do not expand external publishing scope without explicit user confirmation."
        )

    lines: list[str] = [
        "## INHERITED MODE: FULL ZERG COOK MODE (ACTIVE)",
        "",
        (
            "Keep Cook Mode active in clean normal-case prose without startup banners, and ensure every delegated worker "
            "calls read_file on ~/.agents/skills/zerg/SKILL.md and ~/.agents/skills/relentless-goal/SKILL.md before editing."
        ),
        topo_line,
        (
            "Hierarchical sub-swarms and scripted workflows: when a Depth 1 slice exceeds ~4,000 exploration tokens across 2+ disjoint sub-files, "
            "delegate Depth 1 -> Depth 2 sub-swarms via invoke_subagent (TypeName: \"self\", max_depth: 2, zero Depth 3 spawns) "
            "enforcing W(child) subseteq W(parent) and pairwise-disjoint sibling writes, or use run_workflow where scripted parallel/pipeline fan-out helps."
        ),
        (
            "Model policy (emulated_antigravity_only_no_flash): route 100% of workers to emulated_antigravity using "
            "gemini-4-neon by default, gemini-4-carbon for complex/L5 work, and gemini-4-hydrogen for fast/simple tasks "
            "(omit target.options on local emulated_antigravity if unsupported), with zero Flash or flash_lite models on any role."
        ),
        pub_line,
    ]

    if no_ram_cap:
        lines.append(
            "Uncapped fanout (--no-ram-cap): local RAM, commit, CPU, and wave concurrency caps are lifted so you can scale "
            "parallel disjoint worker fanout freely while respecting the 12.0 GB emergency free-disk floor."
        )
    else:
        lines.append(
            "Resource admission (gated): keep concurrent local worker waves within active RAM, commit, CPU, and free-disk hysteresis thresholds."
        )

    for link in sibling_links:
        role = str(link.get("role") or "sibling")
        access_mode = str(link.get("access_mode") or "")
        export_dir = _sanitize_prose_text(link.get("shared_export_dir") or "")
        peer_id = _sanitize_prose_text(link.get("peer_thread_id") or "")
        desc = _sanitize_prose_text(link.get("artifact_description") or "")
        desc_note = f" ({desc})" if desc else ""
        if role == "consumer" or access_mode == "read_only_import":
            c_writes = (
                ", ".join(_sanitize_prose_text(p) for p in link.get("consumer_write_set", []))
                or "consumer_write_set"
            )
            lines.append(
                f"Sibling contract (consumer, access_mode=read_only_import): treat shared_export_dir '{export_dir}' "
                f"from producer {peer_id}{desc_note} strictly as read-only input (producer exports via access_mode=read_write_export); "
                f"never write inside '{export_dir}' and restrict writes to [{c_writes}]."
            )
        else:
            p_writes = (
                ", ".join(_sanitize_prose_text(p) for p in link.get("producer_write_set", []))
                or "producer_write_set"
            )
            lines.append(
                f"Sibling contract (producer, access_mode=read_write_export): export handoff artifacts into shared_export_dir '{export_dir}' "
                f"for consumer {peer_id}{desc_note} (consumer imports shared_export_dir strictly read-only via access_mode=read_only_import); "
                f"restrict writes to [{p_writes}]."
            )

    lines.append(
        "Closeout verification: refine monotonically until real deliverable defects reach 0 and remaining_credible_improvements == [], "
        "run 1 blind Depth 1 read-only L5 skeptic pass (>= 3 runnable probes passing self-oracle sanity on baseline first), "
        "reconcile active_operations to [], and verify exit 0 from cook_audit.py stop-gate <goal.json> "
        "--require-complete --require-cook-mode --require-exhaustion."
    )
    return _sanitize_prose_text("\n".join(lines))


def _infer_cron_interval_minutes(cron_expression: str) -> int:
    match = re.match(r"^\*/(\d+)\s+", str(cron_expression or "").strip())
    if match:
        minutes = int(match.group(1))
        if minutes > 0:
            return minutes
    return 15



def build_reminder_targets(
    threads_path: Path,
    *,
    all_threads_path: Path | None = None,
    priority_ids: Sequence[str] | None = None,
    supervisor_id: str | None = None,
    watcher_ids: Sequence[str] = (),
    dnd_ids: Sequence[str] = (),
    sibling_contracts_path: str | Path | None = None,
    sibling_contracts: Any = None,
    topology_overrides: Mapping[str, str] | Sequence[tuple[str, str] | str] | str | None = None,
    verified_complete_ids: Sequence[str] | str | None = None,
    cron: str = "*/15 * * * *",
    no_ram_cap: bool = False,
) -> dict[str, Any]:
    ledger = classify_ledger(
        threads_path,
        all_threads_path=all_threads_path,
        priority_ids=priority_ids,
        supervisor_id=supervisor_id,
        watcher_ids=watcher_ids,
        dnd_ids=dnd_ids,
        sibling_contracts_path=sibling_contracts_path,
        sibling_contracts=sibling_contracts,
        topology_overrides=topology_overrides,
    )
    eff_verified_ids = _parse_csv_ids(verified_complete_ids)
    targets: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    for item in ledger["threads"]:
        tid = item["threadId"]
        title = item["title"]
        category = item["category"]
        status = item["status"]
        interaction_mode = str(item.get("interactionMode") or "").strip().lower()
        pending_bg = item.get("pendingBackgroundTasks") or []
        sibling_links = list(item.get("sibling_links") or [])

        skip_reason: str | None = None
        if bool(item["settled"]):
            skip_reason = "already_settled"
        elif bool(item.get("snoozed")) or bool(item.get("archived")):
            skip_reason = "snoozed_or_archived"
        elif category == "do_not_disturb" or interaction_mode in INTERACTIVE_MODES:
            skip_reason = "do_not_disturb_interactive"
        elif category in {"supervisor_self", "consolidated_watcher", "redundant_watcher"}:
            skip_reason = "supervisor_or_watcher_control_plane"
        elif category in {"settleable_subagent", "running_subagent"}:
            skip_reason = "subagent_read_only_thread"
        elif _id_matches(tid, eff_verified_ids) or bool(item.get("stopGateVerified")):
            skip_reason = "stop_gate_verified_complete"
        elif status == "waiting" or bool(item.get("blockedOnThreadWait")):
            skip_reason = "waiting_on_delegated_children"
        elif len(pending_bg) > 0:
            skip_reason = "reactive_pending_background_tasks"
        elif any(not bool(link.get("write_sets_disjoint", True)) for link in sibling_links):
            skip_reason = "sibling_write_set_overlap"
        elif status != "running":
            skip_reason = "not_running_turn"

        if skip_reason is not None:
            skipped.append(
                {
                    "threadId": tid,
                    "title": title,
                    "category": category,
                    "status": status,
                    "skip_reason": skip_reason,
                }
            )
            continue

        rec_topology = item["recommended_topology"]
        pub_gate = item["publicity_gate"]
        reminder_msg = _build_reminder_message(
            recommended_topology=rec_topology,
            publicity_gate=pub_gate,
            sibling_links=sibling_links,
            no_ram_cap=bool(no_ram_cap),
        )
        targets.append(
            {
                "threadId": tid,
                "title": title,
                "category": category,
                "status": status,
                "publicity_gate": pub_gate,
                "send_mode": "auto",
                "recommended_topology": rec_topology,
                "model_policy": MODEL_POLICY,
                "write_set_invariant": WRITE_SET_INVARIANT,
                "sibling_links": sibling_links,
                "reminder_message": reminder_msg,
            }
        )

    return {
        "command": "reminder-targets",
        "cron_expression": cron,
        "interval_minutes": _infer_cron_interval_minutes(cron),
        "ram_cap_mode": "uncapped" if no_ram_cap else "gated",
        "target_count": len(targets),
        "skipped_count": len(skipped),
        "sibling_contract_validation": ledger["sibling_contract_validation"],
        "targets": targets,
        "skipped": skipped,
    }


def load_telemetry_metrics(telemetry_path: Path | None) -> dict[str, Any]:
    if telemetry_path is None:
        return {
            "avail_ram_gb": None,
            "avail_commit_gb": None,
            "free_disk_gb": None,
            "cpu_pct": None,
            "ram_cap_mode": None,
        }
    payload = load_json_file(telemetry_path)
    if not isinstance(payload, dict):
        raise ValueError(f"Telemetry payload in {telemetry_path} must be a JSON object.")
    studio = payload.get("studio_status") if isinstance(payload.get("studio_status"), dict) else {}

    avail_ram = _first_finite_float(
        payload, ("avail_ram_gb", "memoryAvailableGb", "available_ram_gb", "free_ram_gb")
    )
    if avail_ram is None and studio:
        avail_ram = _first_finite_float(studio, ("avail_ram_gb", "memoryAvailableGb"))

    avail_commit = _first_finite_float(
        payload, ("avail_commit_gb", "commitAvailableGb", "available_commit_gb", "free_commit_gb")
    )
    if avail_commit is None and studio:
        avail_commit = _first_finite_float(studio, ("avail_commit_gb", "commitAvailableGb"))

    free_disk = _first_finite_float(
        payload, ("free_disk_gb", "diskFreeGb", "available_disk_gb")
    )
    if free_disk is None and studio:
        free_disk = _first_finite_float(studio, ("free_disk_gb", "diskFreeGb"))

    cpu_pct = _first_finite_float(
        payload, ("cpu_pct", "cpuUsedPercent", "cpu_used_percent", "cpuPercent", "cpu_percent")
    )
    if cpu_pct is None and studio:
        cpu_pct = _first_finite_float(studio, ("cpu_pct", "cpuUsedPercent", "cpu_used_percent"))

    raw_cap_mode = payload.get("ram_cap_mode")
    if raw_cap_mode is None and studio:
        raw_cap_mode = studio.get("ram_cap_mode")
    ram_cap_mode = (
        str(raw_cap_mode).strip().lower()
        if isinstance(raw_cap_mode, str) and raw_cap_mode.strip()
        else None
    )

    raw_sub_cap = payload.get("per_thread_subagent_cap")
    if raw_sub_cap is None and studio:
        raw_sub_cap = studio.get("per_thread_subagent_cap")
    per_thread_subagent_cap = (
        int(raw_sub_cap)
        if isinstance(raw_sub_cap, int) and not isinstance(raw_sub_cap, bool)
        else None
    )

    raw_max_sub = payload.get("max_subagents_per_wave")
    if raw_max_sub is None and isinstance(studio, dict):
        raw_max_sub = studio.get("max_subagents_per_wave")
    max_subagents_per_wave = (
        int(raw_max_sub)
        if isinstance(raw_max_sub, int) and not isinstance(raw_max_sub, bool)
        else None
    )

    raw_admit = payload.get("admission_allowed")
    admission_allowed = raw_admit if isinstance(raw_admit, bool) else None

    level_aliases = {
        "critical": "critical",
        "high": "tight",
        "tight": "tight",
        "elevated": "lean",
        "lean": "lean",
        "normal": "ok",
        "ok": "ok",
        "roomy": "roomy",
    }
    tier_rank = {"critical": 0, "tight": 1, "lean": 2, "ok": 3, "roomy": 4}
    tier_candidates: list[str] = []
    for src_obj in (payload, studio if isinstance(studio, dict) else {}):
        for k in ("tier", "effective_level", "pressure_band", "level"):
            rv = src_obj.get(k)
            if isinstance(rv, str) and rv.strip():
                mapped = level_aliases.get(rv.strip().lower())
                if mapped is not None:
                    tier_candidates.append(mapped)
    effective_tier = min(tier_candidates, key=lambda t: tier_rank[t]) if tier_candidates else None

    new_spawns_allowed = payload.get("new_spawns_allowed")
    if new_spawns_allowed is None and isinstance(studio, dict):
        new_spawns_allowed = studio.get("new_spawns_allowed")
    conn_obj = payload.get("connector") if isinstance(payload.get("connector"), dict) else None
    if conn_obj is None and isinstance(studio, dict) and isinstance(studio.get("connector"), dict):
        conn_obj = studio.get("connector")
    sso_reauth_needed = (
        bool(conn_obj.get("sso_reauth_needed")) if isinstance(conn_obj, dict) else False
    )

    return {
        "avail_ram_gb": avail_ram,
        "avail_commit_gb": avail_commit,
        "free_disk_gb": free_disk,
        "cpu_pct": cpu_pct,
        "ram_cap_mode": ram_cap_mode,
        "per_thread_subagent_cap": per_thread_subagent_cap,
        "max_subagents_per_wave": max_subagents_per_wave,
        "admission_allowed": admission_allowed,
        "effective_tier": effective_tier,
        "new_spawns_allowed": new_spawns_allowed,
        "sso_reauth_needed": sso_reauth_needed,
    }


def evaluate_wave_gate(
    *,
    telemetry_path: Path | None = None,
    avail_ram_gb: float | None = None,
    avail_commit_gb: float | None = None,
    free_disk_gb: float | None = None,
    cpu_pct: float | None = None,
    active_local_waves: int = 0,
    max_local_waves: int = 6,
    prev_paused: bool = False,
    no_ram_cap: bool = False,
) -> dict[str, Any]:
    tel = load_telemetry_metrics(telemetry_path)
    eff_ram = avail_ram_gb if avail_ram_gb is not None else tel["avail_ram_gb"]
    eff_commit = avail_commit_gb if avail_commit_gb is not None else tel["avail_commit_gb"]
    eff_disk = free_disk_gb if free_disk_gb is not None else tel["free_disk_gb"]
    eff_cpu = cpu_pct if cpu_pct is not None else tel["cpu_pct"]
    uncapped = bool(no_ram_cap or tel.get("ram_cap_mode") == "uncapped")
    ram_cap_mode = "uncapped" if uncapped else "gated"

    observed = {
        "avail_ram_gb": eff_ram,
        "avail_commit_gb": eff_commit,
        "free_disk_gb": eff_disk,
        "cpu_pct": eff_cpu,
        "active_local_waves": active_local_waves,
    }

    if uncapped:
        uncapped_reasons: list[str] = [
            "Uncapped mode enabled; RAM, commit, CPU, and local wave concurrency caps bypassed."
        ]
        uncapped_hints: list[str] = []
        if eff_disk is not None and eff_disk < 12.0:
            uncapped_reasons.append(
                f"Acute disk < 12.0 GB warning: free_disk_gb {eff_disk:.2f} < 12.00 emergency floor"
            )
            uncapped_hints.append("npm cache clean --force")
        return {
            "command": "wave-gate",
            "ram_cap_mode": "uncapped",
            "per_thread_subagent_cap": None,
            "action": "uncapped_admit_all",
            "admit_allowed": True,
            "admit_slots": 999,
            "next_paused_state": False,
            "thresholds_applied": {
                "mode": "uncapped",
                "ram_cap_mode": "uncapped",
                "per_thread_subagent_cap": None,
                "min_ram_gb": None,
                "min_commit_gb": None,
                "min_disk_gb": None,
                "max_cpu_pct": None,
                "emergency_min_disk_gb": 12.0,
                "max_local_waves": None,
            },
            "observed": observed,
            "reasons": uncapped_reasons,
            "remediation_hints": uncapped_hints,
        }

    min_ram = 4.2 if prev_paused else 3.5
    min_commit = 10.0 if prev_paused else 8.0
    min_disk = 16.5 if prev_paused else 15.0
    max_cpu = 85.0 if prev_paused else 92.0

    thresholds_applied: dict[str, Any] = {
        "mode": "hysteresis_recovery" if prev_paused else "normal_admission",
        "ram_cap_mode": "gated",
        "min_ram_gb": min_ram,
        "min_commit_gb": min_commit,
        "min_disk_gb": min_disk,
        "max_cpu_pct": max_cpu,
        "emergency_min_ram_gb": 2.5,
        "emergency_min_commit_gb": 5.0,
        "emergency_min_disk_gb": 12.0,
        "max_local_waves": max_local_waves,
    }

    reasons: list[str] = []
    remediation_hints: list[str] = []

    emergency_breaches: list[str] = []
    if eff_ram is not None and eff_ram < 2.5:
        emergency_breaches.append(f"avail_ram_gb {eff_ram:.2f} < emergency floor 2.50")
        remediation_hints.append(
            "Inspect top private-memory processes via overnight_preflight.py telemetry --top 10."
        )
    if eff_commit is not None and eff_commit < 5.0:
        emergency_breaches.append(f"avail_commit_gb {eff_commit:.2f} < emergency floor 5.00")
        remediation_hints.append(
            "Audit runaway commit allocations and pagefile expansion before starting new turns."
        )
    if eff_disk is not None and eff_disk < 12.0:
        emergency_breaches.append(f"free_disk_gb {eff_disk:.2f} < emergency floor 12.00")
        remediation_hints.append(
            "Clear safe package caches such as npm cache clean --force while preserving .lake caches and crash dumps."
        )

    if emergency_breaches:
        return {
            "command": "wave-gate",
            "ram_cap_mode": ram_cap_mode,
            "per_thread_subagent_cap": 0,
            "action": "pause_waves_and_inspect_hogs",
            "admit_allowed": False,
            "admit_slots": 0,
            "next_paused_state": True,
            "thresholds_applied": thresholds_applied,
            "observed": observed,
            "reasons": emergency_breaches,
            "remediation_hints": list(dict.fromkeys(remediation_hints)),
        }

    watchdog_blocks: list[str] = []
    has_metric_override = any(
        v is not None for v in (avail_ram_gb, avail_commit_gb, free_disk_gb)
    )
    if tel.get("new_spawns_allowed") is False:
        watchdog_blocks.append("watchdog new_spawns_allowed is false")
        remediation_hints.append("Wait for host watchdog pressure_band to recover before admitting waves.")
    if tel.get("sso_reauth_needed") is True:
        watchdog_blocks.append("watchdog connector.sso_reauth_needed is true")
        remediation_hints.append("Notify the operator to re-authenticate the local connector proxy instead of restart-looping it.")
    if tel.get("effective_tier") == "critical":
        watchdog_blocks.append("watchdog or telemetry tier is critical")
        remediation_hints.append("Wait for critical memory, commit, or disk pressure to recover before admitting waves.")
    if tel.get("max_subagents_per_wave") == 0:
        watchdog_blocks.append("watchdog max_subagents_per_wave is 0")
        remediation_hints.append("Wait for host watchdog wave subagent cap to recover.")
    if not has_metric_override and (
        tel.get("admission_allowed") is False or tel.get("per_thread_subagent_cap") == 0
    ):
        watchdog_blocks.append("telemetry admission_allowed is false or per_thread_subagent_cap is 0")
        remediation_hints.append("Resolve telemetry admission block before launching new local waves.")
    if watchdog_blocks:
        return {
            "command": "wave-gate",
            "ram_cap_mode": ram_cap_mode,
            "per_thread_subagent_cap": 0,
            "action": "hold_paused_until_hysteresis_recovery" if prev_paused else "hold_new_waves",
            "admit_allowed": False,
            "admit_slots": 0,
            "next_paused_state": bool(prev_paused),
            "thresholds_applied": thresholds_applied,
            "observed": observed,
            "reasons": watchdog_blocks,
            "remediation_hints": list(dict.fromkeys(remediation_hints)),
        }

    missing_fields = [
        name
        for name, val in (
            ("avail_ram_gb", eff_ram),
            ("avail_commit_gb", eff_commit),
            ("free_disk_gb", eff_disk),
        )
        if val is None
    ]
    if missing_fields:
        return {
            "command": "wave-gate",
            "ram_cap_mode": ram_cap_mode,
            "per_thread_subagent_cap": 0,
            "action": "telemetry_incomplete_hold",
            "admit_allowed": False,
            "admit_slots": 0,
            "next_paused_state": bool(prev_paused),
            "thresholds_applied": thresholds_applied,
            "observed": observed,
            "reasons": [f"Missing required telemetry field: {name}" for name in missing_fields],
            "remediation_hints": [
                "Pass --telemetry-json from overnight_preflight.py telemetry --json or provide explicit resource flags."
            ],
        }

    assert eff_ram is not None and eff_commit is not None and eff_disk is not None

    if eff_ram < min_ram:
        reasons.append(f"avail_ram_gb {eff_ram:.2f} < required {min_ram:.2f}")
        remediation_hints.append("Wait for active build or subagent turns to settle and release RAM.")
    if eff_commit < min_commit:
        reasons.append(f"avail_commit_gb {eff_commit:.2f} < required {min_commit:.2f}")
        remediation_hints.append("Allow active Python, Node, or Lean processes to release commit charge.")
    if eff_disk < min_disk:
        reasons.append(f"free_disk_gb {eff_disk:.2f} < required {min_disk:.2f}")
        remediation_hints.append("Clean temporary package caches or wait for scratch cleanup before admitting waves.")
    if eff_cpu is not None and eff_cpu > max_cpu:
        reasons.append(f"cpu_pct {eff_cpu:.2f} > allowed {max_cpu:.2f}")
        remediation_hints.append("Wait for CPU-bound compilation or test runs to subside.")

    if reasons:
        if prev_paused:
            action = "hold_paused_until_hysteresis_recovery"
            next_paused = True
        else:
            action = "hold_new_waves"
            next_paused = False
        return {
            "command": "wave-gate",
            "ram_cap_mode": ram_cap_mode,
            "per_thread_subagent_cap": 0,
            "action": action,
            "admit_allowed": False,
            "admit_slots": 0,
            "next_paused_state": next_paused,
            "thresholds_applied": thresholds_applied,
            "observed": observed,
            "reasons": reasons,
            "remediation_hints": list(dict.fromkeys(remediation_hints)),
        }

    if active_local_waves >= max_local_waves:
        return {
            "command": "wave-gate",
            "ram_cap_mode": ram_cap_mode,
            "per_thread_subagent_cap": 0,
            "action": "hold_at_wave_concurrency_cap",
            "admit_allowed": False,
            "admit_slots": 0,
            "next_paused_state": False,
            "thresholds_applied": thresholds_applied,
            "observed": observed,
            "reasons": [f"active_local_waves {active_local_waves} >= max_local_waves {max_local_waves}"],
            "remediation_hints": ["Wait for an active local wave thread to finish and free a concurrency slot."],
        }

    admit_slots = max(0, max_local_waves - active_local_waves)
    action = "resume_and_admit_wave" if prev_paused else "admit_wave"
    tier_caps = {"roomy": 6, "ok": 4, "lean": 2, "tight": 1}
    raw_cap = tel.get("per_thread_subagent_cap")
    raw_max_sub = tel.get("max_subagents_per_wave")
    if isinstance(raw_cap, int) and not isinstance(raw_cap, bool) and raw_cap > 0:
        gated_cap = raw_cap
    elif isinstance(raw_max_sub, int) and not isinstance(raw_max_sub, bool) and raw_max_sub > 0:
        gated_cap = raw_max_sub
    else:
        gated_cap = tier_caps.get(str(tel.get("effective_tier") or ""), 4)
    return {
        "command": "wave-gate",
        "ram_cap_mode": ram_cap_mode,
        "per_thread_subagent_cap": gated_cap,
        "action": action,
        "admit_allowed": True,
        "admit_slots": admit_slots,
        "next_paused_state": False,
        "thresholds_applied": thresholds_applied,
        "observed": observed,
        "reasons": ["Resource headroom and local wave concurrency satisfy admission criteria."],
        "remediation_hints": [],
    }


def _sanitize_md_cell(value: Any, *, quote_prose: bool = False, max_len: int = 140) -> str:
    text = "" if value is None else str(value)
    text = text.replace("\r", " ").replace("\n", " ")
    text = text.replace(EM_DASH_CHAR, "-").replace(EN_DASH_CHAR, "-")
    text = LOCAL_USER_PATH_RE.sub("~", text)
    text = " ".join(text.split())
    if len(text) > max_len:
        text = text[: max_len - 3].rstrip() + "..."
    if quote_prose:
        text = text.replace('"', "'").replace("|", "\\|")
        return f'"{text}"'
    return text.replace("|", "\\|")


METRIC_NOTES: dict[str, str] = {
    "total_unsettled_threads": "Deduplicated unsettled threads across ledger inputs",
    "priority_existing_threads": "Priority user threads retaining existing permissions",
    "active_existing_threads": "Existing top-level work threads kept active",
    "local_spawned_threads": "Agent-spawned local wave threads under local-only hold",
    "do_not_disturb_threads": "Protected pinned or study sessions left untouched",
    "redundant_watcher_threads": "Duplicate periodic clock or poller threads",
    "settleable_subagents": "Completed or idle subagent threads ready to settle",
    "running_subagents": "Active subagent turns currently executing",
    "avail_ram_gb": "Available physical memory in gigabytes",
    "avail_commit_gb": "Available system commit charge in gigabytes",
    "free_disk_gb": "Free disk space on target volume in gigabytes",
}


def render_morning_table(
    threads_path: Path,
    *,
    all_threads_path: Path | None = None,
    telemetry_path: Path | None = None,
    priority_ids: Sequence[str] | None = None,
    supervisor_id: str | None = None,
    watcher_ids: Sequence[str] = (),
    dnd_ids: Sequence[str] = (),
    sibling_contracts_path: str | Path | None = None,
    sibling_contracts: Any = None,
    topology_overrides: Mapping[str, str] | Sequence[tuple[str, str] | str] | str | None = None,
    metrics_out: Path | None = None,
    output_path: Path | None = None,
) -> dict[str, Any]:
    ledger = classify_ledger(
        threads_path,
        all_threads_path=all_threads_path,
        priority_ids=priority_ids,
        supervisor_id=supervisor_id,
        watcher_ids=watcher_ids,
        dnd_ids=dnd_ids,
        sibling_contracts_path=sibling_contracts_path,
        sibling_contracts=sibling_contracts,
        topology_overrides=topology_overrides,
    )
    uc = ledger["unsettled_counts_by_category"]
    metrics: dict[str, int | float] = {
        "total_unsettled_threads": int(ledger["unsettled_count"]),
        "priority_existing_threads": int(uc["priority_existing"]),
        "active_existing_threads": int(uc["active_existing"]),
        "local_spawned_threads": int(uc["local_spawned"]),
        "do_not_disturb_threads": int(uc["do_not_disturb"]),
        "redundant_watcher_threads": int(uc["redundant_watcher"]),
        "settleable_subagents": int(uc["settleable_subagent"]),
        "running_subagents": int(uc["running_subagent"]),
    }

    if telemetry_path is not None:
        tel = load_telemetry_metrics(telemetry_path)
        for tkey in ("avail_ram_gb", "avail_commit_gb", "free_disk_gb"):
            tval = tel.get(tkey)
            if tval is not None and math.isfinite(tval):
                metrics[tkey] = round(float(tval), 2)

    if metrics_out is not None:
        metrics_out.parent.mkdir(parents=True, exist_ok=True)
        metrics_out.write_text(json.dumps(metrics, indent=2) + "\n", encoding="utf-8")

    lines: list[str] = []
    lines.append("## Overnight Watch Summary Metrics")
    lines.append("")
    lines.append("| Metric | Value | Notes |")
    lines.append("| --- | --- | --- |")
    for key, val in metrics.items():
        val_str = str(val) if (isinstance(val, int) and not isinstance(val, bool)) else f"{val:.2f}"
        note = METRIC_NOTES.get(key, "Summary ledger count")
        lines.append(f"| `{key}` | {val_str} | {note} |")

    lines.append("")
    lines.append("## Classified Thread Ledger")
    lines.append("")
    lines.append(
        "| Thread ID | Category | Status | Publicity Gate | Send Mode | Steer Allowed | Can Settle Now | Settle Blocker | Title |"
    )
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")

    unsettled_threads = [t for t in ledger["threads"] if not _is_dormant_thread(t)]
    cat_rank = {name: idx for idx, name in enumerate(CATEGORIES)}
    ordered_threads = sorted(
        unsettled_threads,
        key=lambda item: (cat_rank.get(item["category"], 99), item["threadId"]),
    )

    if not ordered_threads:
        lines.append(
            '| `none` | `none` | `settled` | `preserve_existing_permissions` | `auto` | `false` | `false` | `already_settled` | "No unsettled threads" |'
        )
    else:
        for item in ordered_threads:
            tid_cell = _sanitize_md_cell(item["threadId"], max_len=96).replace("`", "'")
            cat_cell = _sanitize_md_cell(item["category"])
            st_cell = _sanitize_md_cell(item["status"])
            pub_cell = _sanitize_md_cell(item["publicity_gate"])
            send_cell = _sanitize_md_cell(item["recommended_send_mode"])
            steer_cell = "true" if item["steer_allowed"] else "false"
            settle_cell = "true" if item["can_settle_now"] else "false"
            blocker_cell = _sanitize_md_cell(item["settle_blocker"] or "none")
            title_cell = _sanitize_md_cell(item["title"], quote_prose=True, max_len=120)
            lines.append(
                f"| `{tid_cell}` | `{cat_cell}` | `{st_cell}` | `{pub_cell}` | `{send_cell}` | `{steer_cell}` | `{settle_cell}` | `{blocker_cell}` | {title_cell} |"
            )

    markdown_text = "\n".join(lines) + "\n"
    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(markdown_text, encoding="utf-8")

    return {
        "command": "morning-table",
        "metrics": metrics,
        "metrics_out": str(metrics_out) if metrics_out is not None else None,
        "output": str(output_path) if output_path is not None else None,
        "thread_count": len(ordered_threads),
        "markdown": markdown_text,
    }


def _add_common_thread_args(sub: argparse.ArgumentParser) -> None:
    sub.add_argument("--threads", required=True, type=Path, help="Path to primary threads JSON payload.")
    sub.add_argument("--all-threads", default=None, type=Path, help="Optional path to all-threads JSON payload.")
    sub.add_argument("--priority-ids", default=None, help="Comma-separated priority thread IDs or prefixes.")
    sub.add_argument("--supervisor-id", default=None, help="Supervisor thread ID or prefix.")
    sub.add_argument("--watcher-ids", default=None, help="Comma-separated consolidated watcher thread IDs.")
    sub.add_argument("--dnd-ids", default=None, help="Comma-separated do-not-disturb thread IDs.")
    sub.add_argument(
        "--sibling-contracts",
        default=None,
        type=str,
        help="Optional JSON file or inline JSON with sibling producer/consumer export contracts.",
    )
    sub.add_argument(
        "--topology-overrides",
        default=None,
        type=str,
        help="Optional JSON file, inline JSON, or comma-separated <id_or_prefix>=<topology> pairs.",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="t3_watch_ledger.py",
        description="Classify T3 threads, route topologies, plan settlements, gate waves, target reminders, and render morning tables.",
    )
    parser.add_argument("--json", dest="json_top", action="store_true", help="Emit JSON output to stdout.")
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    p_cls = subparsers.add_parser("classify", help="Classify threads across the 9 overnight ledger categories.")
    _add_common_thread_args(p_cls)
    p_cls.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_set = subparsers.add_parser("settle-plan", help="Partition threads into immediate, draining, and protected sets.")
    _add_common_thread_args(p_set)
    p_set.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_gate = subparsers.add_parser("wave-gate", help="Evaluate RAM, commit, disk, and CPU hysteresis gate for waves.")
    p_gate.add_argument("--telemetry-json", default=None, type=Path, help="Optional telemetry JSON file.")
    p_gate.add_argument("--avail-ram-gb", default=None, type=float, help="Available RAM in GB override.")
    p_gate.add_argument("--avail-commit-gb", default=None, type=float, help="Available commit in GB override.")
    p_gate.add_argument("--free-disk-gb", default=None, type=float, help="Free disk space in GB override.")
    p_gate.add_argument("--cpu-pct", default=None, type=float, help="CPU utilization percent override.")
    p_gate.add_argument("--active-local-waves", default=0, type=int, help="Currently active local wave count.")
    p_gate.add_argument("--max-local-waves", default=6, type=int, help="Maximum concurrent local waves (default: 6).")
    p_gate.add_argument("--prev-paused", action="store_true", help="Apply recovery hysteresis thresholds.")
    p_gate.add_argument(
        "--no-ram-cap",
        default=False,
        action="store_true",
        help="Bypass RAM, commit, CPU, and local wave caps while preserving acute low-disk warnings.",
    )
    p_gate.add_argument("--fail-on-blocked", action="store_true", help="Exit non-zero when admission is blocked.")
    p_gate.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_rem = subparsers.add_parser(
        "reminder-targets",
        help="Partition classified threads into active Cook Mode reminder targets and skipped entries.",
    )
    _add_common_thread_args(p_rem)
    p_rem.add_argument(
        "--verified-complete-ids",
        default=None,
        type=str,
        help="Optional comma-separated thread IDs or prefixes verified by stop-gate.",
    )
    p_rem.add_argument(
        "--cron",
        default="*/15 * * * *",
        type=str,
        help="Cron expression for periodic reminder cadence (default: */15 * * * *).",
    )
    p_rem.add_argument(
        "--no-ram-cap",
        action="store_true",
        default=False,
        help="Emit uncapped parallel fanout guidance in reminder messages.",
    )
    p_rem.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_morn = subparsers.add_parser("morning-table", help="Write flat metrics JSON and parity-checked Markdown tables.")
    _add_common_thread_args(p_morn)
    p_morn.add_argument("--telemetry-json", default=None, type=Path, help="Optional telemetry JSON file.")
    p_morn.add_argument("--metrics-out", default=None, type=Path, help="Optional path for flat numeric metrics.json.")
    p_morn.add_argument("--output", "-o", default=None, type=Path, help="Optional path for rendered Markdown table.")
    p_morn.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    return parser


def _configure_utf8_stdout() -> None:
    if isinstance(sys.stdout, io.TextIOWrapper):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError, ValueError):
            return


def main(argv: Sequence[str] | None = None) -> int:
    _configure_utf8_stdout()
    parser = build_parser()
    args = parser.parse_args(argv)
    as_json = bool(getattr(args, "json_top", False) or getattr(args, "json_sub", False))

    if args.subcommand == "classify":
        priority_list = _parse_csv_ids(args.priority_ids) if args.priority_ids is not None else None
        report = classify_ledger(
            args.threads,
            all_threads_path=args.all_threads,
            priority_ids=priority_list,
            supervisor_id=args.supervisor_id,
            watcher_ids=_parse_csv_ids(args.watcher_ids),
            dnd_ids=_parse_csv_ids(args.dnd_ids),
            sibling_contracts_path=args.sibling_contracts,
            topology_overrides=args.topology_overrides,
        )
        if as_json:
            print(json.dumps(report, indent=2))
        else:
            print(
                f"Classified {report['total']} threads (unsettled={report['unsettled_count']}, "
                f"settleable_now={report['settleable_now_count']})"
            )
            for cat in CATEGORIES:
                print(f"  {cat}: {report['counts_by_category'][cat]}")
        return 0

    if args.subcommand == "settle-plan":
        priority_list = _parse_csv_ids(args.priority_ids) if args.priority_ids is not None else None
        report = build_settle_plan(
            args.threads,
            all_threads_path=args.all_threads,
            priority_ids=priority_list,
            supervisor_id=args.supervisor_id,
            watcher_ids=_parse_csv_ids(args.watcher_ids),
            dnd_ids=_parse_csv_ids(args.dnd_ids),
            sibling_contracts_path=args.sibling_contracts,
            topology_overrides=args.topology_overrides,
        )
        if as_json:
            print(json.dumps(report, indent=2))
        else:
            print(
                f"Settle plan: immediate={len(report['settle_immediately'])}, "
                f"drain_first={len(report['blocked_running_must_drain_first'])}, "
                f"protected={len(report['protected_never_auto_settle'])}"
            )
        return 0

    if args.subcommand == "wave-gate":
        report = evaluate_wave_gate(
            telemetry_path=args.telemetry_json,
            avail_ram_gb=args.avail_ram_gb,
            avail_commit_gb=args.avail_commit_gb,
            free_disk_gb=args.free_disk_gb,
            cpu_pct=args.cpu_pct,
            active_local_waves=args.active_local_waves,
            max_local_waves=args.max_local_waves,
            prev_paused=args.prev_paused,
            no_ram_cap=args.no_ram_cap,
        )
        if as_json:
            print(json.dumps(report, indent=2))
        else:
            label = "ALLOW" if report["admit_allowed"] else "BLOCK"
            print(
                f"[{label}] mode={report['ram_cap_mode']} action={report['action']} "
                f"slots={report['admit_slots']} next_paused={report['next_paused_state']}"
            )
            for reason in report["reasons"]:
                print(f"  - {reason}")
        if args.fail_on_blocked and not report["admit_allowed"]:
            return 1
        return 0

    if args.subcommand == "reminder-targets":
        priority_list = _parse_csv_ids(args.priority_ids) if args.priority_ids is not None else None
        report = build_reminder_targets(
            args.threads,
            all_threads_path=args.all_threads,
            priority_ids=priority_list,
            supervisor_id=args.supervisor_id,
            watcher_ids=_parse_csv_ids(args.watcher_ids),
            dnd_ids=_parse_csv_ids(args.dnd_ids),
            sibling_contracts_path=args.sibling_contracts,
            topology_overrides=args.topology_overrides,
            verified_complete_ids=_parse_csv_ids(args.verified_complete_ids),
            cron=args.cron,
            no_ram_cap=args.no_ram_cap,
        )
        if as_json:
            print(json.dumps(report, indent=2))
        else:
            print(
                f"Reminder targets: targets={report['target_count']}, "
                f"skipped={report['skipped_count']}, mode={report['ram_cap_mode']}, "
                f"cron={report['cron_expression']}"
            )
            for target in report["targets"]:
                print(f"  [TARGET] {target['threadId']} ({target['recommended_topology']})")
        return 0

    if args.subcommand == "morning-table":
        priority_list = _parse_csv_ids(args.priority_ids) if args.priority_ids is not None else None
        report = render_morning_table(
            args.threads,
            all_threads_path=args.all_threads,
            telemetry_path=args.telemetry_json,
            priority_ids=priority_list,
            supervisor_id=args.supervisor_id,
            watcher_ids=_parse_csv_ids(args.watcher_ids),
            dnd_ids=_parse_csv_ids(args.dnd_ids),
            sibling_contracts_path=args.sibling_contracts,
            topology_overrides=args.topology_overrides,
            metrics_out=args.metrics_out,
            output_path=args.output,
        )
        if as_json:
            print(json.dumps(report, indent=2))
        else:
            print(report["markdown"], end="")
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
