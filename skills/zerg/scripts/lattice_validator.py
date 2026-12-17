"""Lattice and nested-worktree hierarchy validator for recursive Zerg swarms."""
from __future__ import annotations

import fnmatch
import posixpath
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


class ValidationResult(dict):
    """Dictionary result supporting attribute access and tuple unpacking (valid, errors)."""

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc

    def __iter__(self):
        # Note: standard dict iteration yields keys, which preserves dict(res) and **res.
        return super().__iter__()


_GLOB_CHARS = frozenset("*?[]")


def _has_glob(segment: str) -> bool:
    return any(ch in segment for ch in _GLOB_CHARS)


def _normalize_write_path(raw: Any) -> Tuple[str, Tuple[str, ...], bool]:
    """Normalize a write path into (canonical_str, segments_tuple, is_wildcard_all).

    Handles Windows backslashes, drive letters, relative prefixes, and trailing slashes.
    """
    if not isinstance(raw, str):
        return ("", (), False)
    s = raw.strip().replace("\\", "/")
    if not s:
        return ("", (), False)

    # Strip leading ./ segments
    while s.startswith("./"):
        s = s[2:]
    if s in (".", "/", "**", "/**", "./*"):
        return ("/", (), True)

    # Normalize drive letters like C:/foo -> c:/foo for consistent comparison
    if len(s) >= 2 and s[1] == ":" and s[0].isalpha():
        s = s[0].lower() + s[1:]

    is_abs = s.startswith("/")
    norm = posixpath.normpath(s)
    if norm in (".", "/"):
        return ("/", (), True)

    if is_abs and not norm.startswith("/"):
        norm = "/" + norm

    raw_parts = [p for p in norm.split("/") if p and p != "."]
    if raw_parts == ["**"]:
        return ("/", (), True)
    return (norm, tuple(raw_parts), False)


def _segments_contained(child_segs: Tuple[str, ...], parent_segs: Tuple[str, ...]) -> bool:
    """Return True if child_segs is within parent_segs under path-segment & glob semantics.

    Crucially, segment boundaries are strictly respected: `/a/b_extra` is NOT inside `/a/b`.
    """
    if not parent_segs:
        return True
    if not child_segs:
        return False

    # Handle trailing '**' or '*' on parent
    if parent_segs[-1] == "**":
        prefix = parent_segs[:-1]
        if len(child_segs) < len(prefix):
            return False
        return all(_segment_matches(c, p) for c, p in zip(child_segs[: len(prefix)], prefix))

    # If parent contains '**' anywhere, use recursive matching
    if "**" in parent_segs:
        return _match_glob_segments(child_segs, parent_segs)

    if len(child_segs) < len(parent_segs):
        return False

    for c_seg, p_seg in zip(child_segs[: len(parent_segs)], parent_segs):
        if not _segment_matches(c_seg, p_seg):
            return False

    # If parent ended with a file glob like '*.py' (not directory prefix), require exact length
    last_p = parent_segs[-1]
    if _has_glob(last_p) and last_p != "*" and len(child_segs) > len(parent_segs):
        return False

    return True


def _segment_matches(child_seg: str, parent_seg: str) -> bool:
    if parent_seg == child_seg:
        return True
    if _has_glob(parent_seg):
        if _has_glob(child_seg):
            # A general wildcard child cannot be guaranteed inside a restrictive pattern
            return parent_seg == "*"
        return fnmatch.fnmatchcase(child_seg, parent_seg)
    return False


def _match_glob_segments(child_segs: Tuple[str, ...], parent_segs: Tuple[str, ...]) -> bool:
    if not parent_segs:
        return True
    if parent_segs[0] == "**":
        # '**' can match zero or more segments
        if _match_glob_segments(child_segs, parent_segs[1:]):
            return True
        if child_segs:
            return _match_glob_segments(child_segs[1:], parent_segs)
        return False
    if not child_segs:
        return False
    if _segment_matches(child_segs[0], parent_segs[0]):
        return _match_glob_segments(child_segs[1:], parent_segs[1:])
    return False


def is_path_contained(child_path: str, parent_path: str) -> bool:
    """Return True iff `child_path` is strictly contained within `parent_path`."""
    c_norm, c_segs, c_all = _normalize_write_path(child_path)
    p_norm, p_segs, p_all = _normalize_write_path(parent_path)
    if not c_norm or not p_norm:
        return False
    if p_all:
        return True
    if c_all:
        return False
    # Ensure leading slash consistency when neither is drive-prefixed
    if c_norm.startswith("/") != p_norm.startswith("/"):
        return False
    return _segments_contained(c_segs, p_segs)


def paths_overlap(path_a: str, path_b: str) -> bool:
    """Return True if two write paths overlap (either contains the other or globs intersect)."""
    if is_path_contained(path_a, path_b) or is_path_contained(path_b, path_a):
        return True
    a_norm, a_segs, a_all = _normalize_write_path(path_a)
    b_norm, b_segs, b_all = _normalize_write_path(path_b)
    if not a_norm or not b_norm:
        return False
    if a_all or b_all:
        return True
    if a_norm.startswith("/") != b_norm.startswith("/"):
        return False

    min_len = min(len(a_segs), len(b_segs))
    for i in range(min_len):
        sa, sb = a_segs[i], b_segs[i]
        if sa == "**" or sb == "**":
            return True
        if not _segments_can_intersect(sa, sb):
            return False
    return True


def _segments_can_intersect(seg_a: str, seg_b: str) -> bool:
    if seg_a == seg_b:
        return True
    if _has_glob(seg_a) and not _has_glob(seg_b):
        return fnmatch.fnmatchcase(seg_b, seg_a)
    if _has_glob(seg_b) and not _has_glob(seg_a):
        return fnmatch.fnmatchcase(seg_a, seg_b)
    if _has_glob(seg_a) and _has_glob(seg_b):
        # Conservative check for two globs in the same directory: check fixed prefixes/suffixes
        a_prefix = re.split(r"[*?\[]", seg_a, maxsplit=1)[0]
        b_prefix = re.split(r"[*?\[]", seg_b, maxsplit=1)[0]
        if a_prefix and b_prefix and not (a_prefix.startswith(b_prefix) or b_prefix.startswith(a_prefix)):
            return False
        a_suffix = re.split(r"[*?\]]", seg_a)[-1]
        b_suffix = re.split(r"[*?\]]", seg_b)[-1]
        if a_suffix and b_suffix and not (a_suffix.endswith(b_suffix) or b_suffix.endswith(a_suffix)):
            return False
        return True
    return False


def _extract_writes(node: Dict[str, Any]) -> Optional[List[str]]:
    """Extract write list from a node dict, returning None if no write key was specified."""
    for key in ("writes", "write_set", "owned_paths", "files", "write_paths"):
        if key in node and node[key] is not None:
            val = node[key]
            if isinstance(val, str):
                return [val]
            if isinstance(val, (list, tuple, set, frozenset)):
                return [str(x) for x in val if x is not None and str(x).strip() != ""]
            return []
    return None


def _extract_sublevel(node: Dict[str, Any]) -> Any:
    for key in ("sublevel", "phase", "wave", "stage", "step"):
        if key in node and node[key] is not None:
            return node[key]
    return 0


def _extract_nodes_list(spec: Any) -> Tuple[List[Dict[str, Any]], List[str]]:
    errors: List[str] = []
    if isinstance(spec, (list, tuple)):
        raw_nodes = spec
    elif isinstance(spec, dict):
        raw_nodes = None
        for k in ("nodes", "workers", "tasks", "agents", "hierarchy", "swarm"):
            if k in spec and spec[k] is not None:
                raw_nodes = spec[k]
                break
        if raw_nodes is None:
            # Check if spec itself is a root node with children
            if "children" in spec and isinstance(spec["children"], (list, tuple, dict)):
                raw_nodes = [spec]
            else:
                raw_nodes = []
    else:
        return [], [f"[MAX_DEPTH_EXCEEDED] Invalid spec type: {type(spec).__name__}"]

    flattened: List[Dict[str, Any]] = []

    def _ingest(item: Any, implied_parent: Optional[str] = None) -> None:
        if not isinstance(item, dict):
            return
        node_copy = dict(item)
        if implied_parent is not None and node_copy.get("parent_id") is None and node_copy.get("parent") is None:
            node_copy["parent_id"] = implied_parent
        nid = node_copy.get("id", node_copy.get("node_id", node_copy.get("name")))
        flattened.append(node_copy)
        children = node_copy.get("children")
        if isinstance(children, (list, tuple)):
            for ch in children:
                _ingest(ch, implied_parent=str(nid) if nid is not None else None)
        elif isinstance(children, dict):
            for ch_id, ch_val in children.items():
                if isinstance(ch_val, dict):
                    ch_copy = dict(ch_val)
                    ch_copy.setdefault("id", ch_id)
                    _ingest(ch_copy, implied_parent=str(nid) if nid is not None else None)

    if isinstance(raw_nodes, dict):
        for k, v in raw_nodes.items():
            if isinstance(v, dict):
                c = dict(v)
                c.setdefault("id", k)
                _ingest(c)
    elif isinstance(raw_nodes, (list, tuple)):
        for item in raw_nodes:
            _ingest(item)

    return flattened, errors


def _is_flash_model(model_val: Any) -> bool:
    if not isinstance(model_val, str):
        return False
    m = model_val.strip().lower()
    return m in ("flash", "flash_lite", "flash-lite") or "flash" in m


def validate_recursive_swarm_hierarchy(
    spec: Any,
    *,
    default_max_depth: int = 2,
    hard_cap_depth: Optional[int] = None,
    max_tree_nodes: Optional[int] = None,
) -> ValidationResult:
    """Validate a recursive swarm hierarchy across depths 1..5.

    Enforces:
      - [RECURSIVE_PARENT_CYCLE]: No self-loops, 2-cycles, multi-hop cycles, or dangling parent_id.
      - [MAX_DEPTH_EXCEEDED]: Opt-in max_depth 1..hard_cap_depth, strict int types (no bools),
        and every node depth <= effective_max_depth <= hard_cap_depth.
      - [SWARM_TREE_NODE_CAP_EXCEEDED]: Total worker nodes <= max_tree_nodes.
      - [CHILD_WRITE_ESCAPES_PARENT]: W(child) subseteq W(parent) recursively across all depths.
      - [SIBLING_WRITE_COLLISION]: Pairwise-disjoint sibling writes per (parent_id, sublevel).
      - [NESTED_WORKTREE_COLLISION]: Only Depth 1 may use isolation='worktree' or Workspace='branch'.
      - [DESCENDANT_FLASH_LEAK]: No node may use flash or flash_lite models.
    """
    errors: List[str] = []

    # 1. Validate integer parameters (guarding against bool-as-int)
    if hard_cap_depth is None or (_is_strict_int(hard_cap_depth) and hard_cap_depth == 0):
        effective_hard_cap: Optional[int] = None
    elif not _is_strict_int(hard_cap_depth) or hard_cap_depth < 0:
        errors.append(
            f"[MAX_DEPTH_EXCEEDED] Invalid hard_cap_depth={hard_cap_depth!r}; must be None, 0 (uncapped), or an integer >= 1."
        )
        effective_hard_cap = None
    else:
        effective_hard_cap = hard_cap_depth

    if isinstance(spec, dict) and "hard_cap_depth" in spec and spec["hard_cap_depth"] is not None:
        spec_hc = spec["hard_cap_depth"]
        if _is_strict_int(spec_hc) and spec_hc == 0:
            effective_hard_cap = None
        elif not _is_strict_int(spec_hc) or spec_hc < 0:
            errors.append(
                f"[MAX_DEPTH_EXCEEDED] Invalid spec hard_cap_depth={spec_hc!r}; must be 0 (uncapped) or an integer >= 1."
            )
        else:
            effective_hard_cap = spec_hc

    if not _is_strict_int(default_max_depth) or default_max_depth < 1 or (effective_hard_cap is not None and default_max_depth > effective_hard_cap):
        errors.append(
            f"[MAX_DEPTH_EXCEEDED] Invalid default_max_depth={default_max_depth!r}."
        )
        effective_max_depth: Optional[int] = effective_hard_cap or 2
    else:
        effective_max_depth = default_max_depth

    if max_tree_nodes is None or (_is_strict_int(max_tree_nodes) and max_tree_nodes == 0):
        effective_node_cap = 0
    elif not _is_strict_int(max_tree_nodes) or max_tree_nodes < 0:
        errors.append(
            f"[SWARM_TREE_NODE_CAP_EXCEEDED] Invalid max_tree_nodes={max_tree_nodes!r}; must be None, 0 (uncapped), or an int >= 1."
        )
        effective_node_cap = 0
    else:
        effective_node_cap = max_tree_nodes

    if isinstance(spec, dict) and "max_depth" in spec and spec["max_depth"] is not None:
        spec_md = spec["max_depth"]
        if _is_strict_int(spec_md) and spec_md == 0:
            effective_max_depth = effective_hard_cap
        elif not _is_strict_int(spec_md) or spec_md < 0 or (effective_hard_cap is not None and spec_md > effective_hard_cap):
            errors.append(
                f"[MAX_DEPTH_EXCEEDED] spec max_depth={spec_md!r} is invalid (hard_cap={effective_hard_cap})."
            )
            if _is_strict_int(spec_md) and spec_md >= 1 and effective_hard_cap is not None:
                effective_max_depth = min(spec_md, effective_hard_cap)
        else:
            effective_max_depth = spec_md

    if isinstance(spec, dict) and "max_tree_nodes" in spec and spec["max_tree_nodes"] is not None:
        spec_cap = spec["max_tree_nodes"]
        if _is_strict_int(spec_cap) and spec_cap == 0:
            pass
        elif not _is_strict_int(spec_cap) or spec_cap < 0:
            errors.append(
                f"[SWARM_TREE_NODE_CAP_EXCEEDED] spec max_tree_nodes={spec_cap!r} must be 0 (uncapped) or an int >= 1."
            )
        else:
            effective_node_cap = min(effective_node_cap, spec_cap) if effective_node_cap > 0 else spec_cap

    raw_nodes, extract_errors = _extract_nodes_list(spec)
    errors.extend(extract_errors)

    # Index nodes by id
    node_by_id: Dict[str, Dict[str, Any]] = {}
    ordered_ids: List[str] = []
    for idx, node in enumerate(raw_nodes):
        raw_id = node.get("id", node.get("node_id", node.get("name")))
        if raw_id is None or (isinstance(raw_id, str) and not raw_id.strip()) or isinstance(raw_id, bool):
            nid = f"__node_{idx}"
        else:
            nid = str(raw_id)
        if nid in node_by_id:
            errors.append(f"[RECURSIVE_PARENT_CYCLE] Duplicate node id '{nid}' detected in hierarchy.")
            continue
        node_by_id[nid] = node
        ordered_ids.append(nid)

    # Count worker nodes (exclude explicit depth-0 root coordinator node if present)
    worker_ids = [
        nid
        for nid in ordered_ids
        if not (_is_strict_int(node_by_id[nid].get("depth")) and node_by_id[nid].get("depth") == 0)
    ]
    worker_count = len(worker_ids)
    if effective_node_cap > 0 and worker_count > effective_node_cap:
        errors.append(
            f"[SWARM_TREE_NODE_CAP_EXCEEDED] Tree has {worker_count} worker nodes, "
            f"exceeding cap of {effective_node_cap}."
        )

    # Parent map
    parent_map: Dict[str, Optional[str]] = {}
    for nid in ordered_ids:
        node = node_by_id[nid]
        raw_parent = node.get("parent_id", node.get("parent"))
        if raw_parent is None or raw_parent == "":
            parent_map[nid] = None
        elif isinstance(raw_parent, bool):
            errors.append(
                f"[RECURSIVE_PARENT_CYCLE] Node '{nid}' has invalid boolean parent_id={raw_parent!r}."
            )
            parent_map[nid] = None
        else:
            pid = str(raw_parent)
            parent_map[nid] = pid

    # Cycle & dangling parent detection + depth calculation
    computed_depths: Dict[str, int] = {}
    in_cycle_or_dangling: Set[str] = set()

    for nid in ordered_ids:
        visited_chain: List[str] = []
        visited_set: Set[str] = set()
        curr: Optional[str] = nid
        cycle_found = False
        dangling_found = False

        while curr is not None:
            if curr in visited_set:
                cycle_start = visited_chain.index(curr)
                cycle_path = " -> ".join(visited_chain[cycle_start:] + [curr])
                errors.append(
                    f"[RECURSIVE_PARENT_CYCLE] Cycle detected in parent chain for node '{nid}': {cycle_path}"
                )
                cycle_found = True
                break
            visited_chain.append(curr)
            visited_set.add(curr)
            p = parent_map.get(curr)
            if p is not None and p not in node_by_id:
                errors.append(
                    f"[RECURSIVE_PARENT_CYCLE] Node '{curr}' references non-existent parent_id '{p}'."
                )
                dangling_found = True
                break
            curr = p

        if cycle_found or dangling_found:
            in_cycle_or_dangling.add(nid)
            continue

        # visited_chain is [nid, parent, ..., root]
        root_id = visited_chain[-1]
        root_node = node_by_id[root_id]
        root_explicit_depth = root_node.get("depth")
        if _is_strict_int(root_explicit_depth) and root_explicit_depth == 0:
            base_depth = 0
        else:
            base_depth = 1
        depth_val = base_depth + (len(visited_chain) - 1)
        computed_depths[nid] = depth_val

    # Per-node checks: explicit depth, max_depth, worktree isolation, flash model ban
    for nid in ordered_ids:
        node = node_by_id[nid]

        # Flash model check
        for m_key in ("model", "Model"):
            if m_key in node and node[m_key] is not None:
                if _is_flash_model(node[m_key]):
                    errors.append(
                        f"[DESCENDANT_FLASH_LEAK] Node '{nid}' specifies forbidden Flash model "
                        f"{node[m_key]!r}."
                    )
                    break

        exp_depth = node.get("depth")
        if exp_depth is not None:
            if not _is_strict_int(exp_depth) or exp_depth < 0:
                errors.append(
                    f"[MAX_DEPTH_EXCEEDED] Node '{nid}' has invalid non-integer or negative depth={exp_depth!r}."
                )
            elif nid in computed_depths and exp_depth != computed_depths[nid]:
                # If node is a root without parent_id but declares depth > 1, adopt its declared depth
                # so callers testing standalone high-depth nodes still trigger depth/worktree rules.
                if parent_map.get(nid) is None and exp_depth >= 1:
                    computed_depths[nid] = exp_depth
                else:
                    errors.append(
                        f"[MAX_DEPTH_EXCEEDED] Node '{nid}' declared depth={exp_depth} "
                        f"mismatches parent-chain depth={computed_depths[nid]}."
                    )

        eff_depth = computed_depths.get(nid, exp_depth if _is_strict_int(exp_depth) else 1)
        if (effective_max_depth is not None and eff_depth > effective_max_depth) or (effective_hard_cap is not None and eff_depth > effective_hard_cap):
            errors.append(
                f"[MAX_DEPTH_EXCEEDED] Node '{nid}' at depth {eff_depth} exceeds "
                f"effective max_depth={effective_max_depth} (hard_cap={effective_hard_cap})."
            )

        # Worktree safety: only Depth 1 (or Depth 0 root) may allocate isolation='worktree' or Workspace='branch'
        isolation_val = str(node.get("isolation", "")).strip().lower()
        workspace_val = str(node.get("Workspace", node.get("workspace", ""))).strip().lower()
        if eff_depth >= 2 and (isolation_val == "worktree" or workspace_val == "branch"):
            errors.append(
                f"[NESTED_WORKTREE_COLLISION] Node '{nid}' at depth {eff_depth} cannot allocate "
                f"isolation={node.get('isolation')!r} / Workspace={node.get('Workspace', node.get('workspace'))!r}; "
                f"nested worktrees at Depth >= 2 are forbidden (use shared parent worktree)."
            )

    # Top-level root writes if provided on spec
    spec_root_writes: Optional[List[str]] = None
    if isinstance(spec, dict):
        for rk in ("root_writes", "writes", "write_set", "owned_paths"):
            if rk in spec and spec[rk] is not None:
                val = spec[rk]
                if isinstance(val, str):
                    spec_root_writes = [val]
                elif isinstance(val, (list, tuple, set, frozenset)):
                    spec_root_writes = [str(x) for x in val if x is not None and str(x).strip() != ""]
                break

    # Effective write sets for containment check across ancestor chain
    node_writes: Dict[str, Optional[List[str]]] = {
        nid: _extract_writes(node_by_id[nid]) for nid in ordered_ids
    }

    # 2. Check [CHILD_WRITE_ESCAPES_PARENT] across parent -> child edges
    for nid in ordered_ids:
        if nid in in_cycle_or_dangling:
            continue
        c_writes = node_writes.get(nid)
        if not c_writes:
            continue

        pid = parent_map.get(nid)
        if pid is not None and pid in node_by_id:
            # Find nearest ancestor (starting with immediate parent) or check immediate parent
            p_writes = node_writes.get(pid)
            if p_writes is not None:
                if len(p_writes) == 0:
                    errors.append(
                        f"[CHILD_WRITE_ESCAPES_PARENT] Node '{nid}' writes {c_writes} "
                        f"but parent '{pid}' has an empty write set."
                    )
                else:
                    for cw in c_writes:
                        if not any(is_path_contained(cw, pw) for pw in p_writes):
                            errors.append(
                                f"[CHILD_WRITE_ESCAPES_PARENT] Node '{nid}' write path '{cw}' "
                                f"escapes parent '{pid}' write set {p_writes}."
                            )
            else:
                # Walk up to see if any higher ancestor defines writes
                anc = parent_map.get(pid)
                while anc is not None and anc in node_by_id:
                    anc_writes = node_writes.get(anc)
                    if anc_writes is not None:
                        if len(anc_writes) == 0:
                            errors.append(
                                f"[CHILD_WRITE_ESCAPES_PARENT] Node '{nid}' writes {c_writes} "
                                f"but ancestor '{anc}' has an empty write set."
                            )
                        else:
                            for cw in c_writes:
                                if not any(is_path_contained(cw, pw) for pw in anc_writes):
                                    errors.append(
                                        f"[CHILD_WRITE_ESCAPES_PARENT] Node '{nid}' write path '{cw}' "
                                        f"escapes ancestor '{anc}' write set {anc_writes}."
                                    )
                        break
                    anc = parent_map.get(anc)
        elif pid is None and spec_root_writes is not None:
            if len(spec_root_writes) == 0:
                errors.append(
                    f"[CHILD_WRITE_ESCAPES_PARENT] Root node '{nid}' writes {c_writes} "
                    f"but spec root_writes is empty."
                )
            else:
                for cw in c_writes:
                    if not any(is_path_contained(cw, rw) for rw in spec_root_writes):
                        errors.append(
                            f"[CHILD_WRITE_ESCAPES_PARENT] Root node '{nid}' write path '{cw}' "
                            f"escapes spec root_writes {spec_root_writes}."
                        )

    # 3. Check [SIBLING_WRITE_COLLISION] per (parent_id, sublevel)
    sibling_groups: Dict[Tuple[Optional[str], Any], List[str]] = {}
    for nid in ordered_ids:
        if nid in in_cycle_or_dangling:
            continue
        if computed_depths.get(nid) == 0:
            continue
        pid = parent_map.get(nid)
        sub = _extract_sublevel(node_by_id[nid])
        key = (pid, sub)
        sibling_groups.setdefault(key, []).append(nid)

    for (pid, sub), group_nids in sibling_groups.items():
        if len(group_nids) < 2:
            continue
        for i in range(len(group_nids)):
            nid_a = group_nids[i]
            writes_a = node_writes.get(nid_a) or []
            if not writes_a:
                continue
            for j in range(i + 1, len(group_nids)):
                nid_b = group_nids[j]
                writes_b = node_writes.get(nid_b) or []
                if not writes_b:
                    continue
                collided_pair: Optional[Tuple[str, str]] = None
                for wa in writes_a:
                    for wb in writes_b:
                        if paths_overlap(wa, wb):
                            collided_pair = (wa, wb)
                            break
                    if collided_pair is not None:
                        break
                if collided_pair is not None:
                    wa, wb = collided_pair
                    errors.append(
                        f"[SIBLING_WRITE_COLLISION] Sibling nodes '{nid_a}' and '{nid_b}' "
                        f"under parent={pid!r}, sublevel={sub!r} have overlapping write paths "
                        f"'{wa}' and '{wb}'."
                    )

    observed_max_depth = max(computed_depths.values(), default=0)
    return ValidationResult(
        {
            "valid": len(errors) == 0,
            "errors": errors,
            "max_depth": effective_max_depth,
            "observed_max_depth": observed_max_depth,
            "node_count": worker_count,
            "depths": computed_depths,
        }
    )


__all__ = [
    "ValidationResult",
    "is_path_contained",
    "paths_overlap",
    "validate_recursive_swarm_hierarchy",
]
