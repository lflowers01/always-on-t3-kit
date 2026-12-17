#!/usr/bin/env python3
"""Deterministic audit and stop-gate CLI for relentless-goal and ZERG workflows."""

from __future__ import annotations

import argparse
import ast
import collections
import colorsys
import copy
import fnmatch
import hashlib
import io
import json
import math
import os
import posixpath
import queue
import random
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import tokenize
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

sys.dont_write_bytecode = True
# self-clean import-time __pycache__
shutil.rmtree(Path(__file__).resolve().parent / "__pycache__", ignore_errors=True)
sys.path.insert(0, str(Path(__file__).resolve().parent))

import asset_and_keybind_audit  # noqa: E402
import backlog_guard
import l0_and_tools_guard  # noqa: E402
import check_benchmark  # noqa: E402
import check_formal_proof  # noqa: E402
import check_ml_quant  # noqa: E402
import check_spatial_3d  # noqa: E402
import check_visual_dom  # noqa: E402
import ecosystem_skill_lint  # noqa: E402
import host_and_port_preflight  # noqa: E402
import payload_and_patch_guard  # noqa: E402
import polyglot_and_orphans  # noqa: E402
import recite_and_decisions  # noqa: E402
import reconcile_and_encoding_gates  # noqa: E402
import settle_guard  # noqa: E402
import spec_anchor_check  # noqa: E402
import thermo_l5_audit  # noqa: E402
import tournament_fuse  # noqa: E402
import verify_notebook_claims  # noqa: E402
import verify_probe  # noqa: E402

VALID_GOAL_STATUSES = frozenset(
    {"active", "waiting", "needs_input", "paused", "complete"}
)
VALID_CRITERION_STATUSES = frozenset(
    {"proven", "contradicted", "partial", "unverified", "in_progress"}
)
VALID_STOP_OUTCOMES = frozenset(
    {"target_verified", "bounded_plateau", "optimal_under_assumptions"}
)
VALID_SCOPE_MODES = frozenset({"whole_project", "user_bounded"})
VALID_CONTEXT_MODES = frozenset({"zero_shot_grounded", "rich_context_provided"})
VALID_TASK_CRITICALITIES = frozenset({"critical", "non_critical"})
SKELETON_TOKEN_RE = re.compile(r"[0-9a-fA-F]{8,}(?:-[0-9a-fA-F]{4,}){1,}|-?\b\d+(?:\.\d+)?\b")
VALID_CANDIDATE_DISPOSITIONS = frozenset(
    {"tested", "ruled_out", "unresolved", "planned", "in_progress"}
)
RESOLVED_CANDIDATE_DISPOSITIONS = frozenset({"tested", "ruled_out"})
ROUND_DISCOVERY_LOG_KEYS = (
    "rounds",
    "improvement_discovery_log",
    "improvement_Discovery_log",
)
ROUND_METADATA_ONLY_KEYS = frozenset(
    {
        "round",
        "round_id",
        "round_number",
        "round_index",
        "pass",
        "pass_id",
        "pass_number",
        "iteration",
        "index",
        "step",
        "score_before",
        "score_after",
        "monotonic_score_check",
        "reverted",
        "disposition",
        "higher_is_better",
    }
)
VALID_SKEPTIC_MODELS = frozenset(
    {
        "gemini-4-neon",
        "gemini-4-hydrogen",
        "gemini-4-carbon",
        "inherit",
        "pro",
    }
)
VALID_SKEPTIC_THOUGHT_LEVELS = frozenset({"high", "xhigh"})
PROSE_EXTENSIONS = frozenset(
    {".md", ".markdown", ".mdx", ".txt", ".rst", ".html", ".htm", ".tsx", ".jsx", ".astro"}
)
BANNER_PATH_EXTENSIONS = (".md", ".txt", ".markdown")
GATE_RECEIPTS_FILENAME = ".gate_receipts.json"
CHECKPOINT_R1_FILENAME = ".checkpoint_r1.json"

IGNORED_DIRS = frozenset(
    {".git", "__pycache__", "node_modules", ".venv", "venv", ".mypy_cache", ".pytest_cache"}
)
BANNED_SLOP_WORDS = (
    "delve",
    "delves",
    "delved",
    "delving",
    "realm",
    "tapestry",
    "tapestries",
    "cutting-edge",
    "revolutionize",
    "revolutionizes",
    "revolutionized",
    "revolutionizing",
    "game-changer",
    "supercharge",
    "supercharges",
    "supercharged",
    "supercharging",
    "unleash",
    "unleashes",
    "unleashed",
    "unleashing",
    "seamless",
    "seamlessly",
    "synergy",
    "synergize",
    "paradigm-shifting",
    "future-proof",
    "groundbreaking",
    "trailblazing",
    "meticulously",
    "leverage",
    "leverages",
    "leveraged",
    "leveraging",
    "robust",
    "streamline",
    "streamlines",
    "streamlined",
    "streamlining",
    "crucial",
    "pivotal",
    "unlock",
    "unlocks",
    "unlocked",
    "unlocking",
    "scalable",
    "holistic",
    "empower",
    "empowers",
    "empowered",
    "empowering",
    "elevate",
    "elevates",
    "elevated",
    "elevating",
    "frictionless",
    "visionary",
    "disruptive",
    "reimagine",
    "unprecedented",
    "unparalleled",
    "testament",
    "commendable",
    "showcasing",
    "foster",
    "garner",
    "accentuate",
    "pioneering",
    "transformative",
    "redefine",
    "breakthrough",
    "mission-critical",
    "leading-edge",
    "democratize",
    "state-of-the-art",
    "turnkey",
    "plug-and-play",
    "captivate",
)

SLOP_WORD_RE = re.compile(
    r"\b(?:"
    + "|".join(re.escape(w) for w in sorted(BANNED_SLOP_WORDS, key=len, reverse=True))
    + r")\b",
    re.IGNORECASE,
)

NEGATIVE_PARALLELISM_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "this_isnt_this_is",
        re.compile(
            r"\b(?:this|it)(?:\s+isn't|'s\s+not|\s+is\s+not)\s+(?:just\s+)?(?:[^.!?;:\n]|\.(?=\S)){1,120}?[,.;:!]\s*(?:(?:this|it)\s+is|it's)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "not_about_its_about",
        re.compile(
            r"\bit(?:'s|\s+is)\s+not\s+(?:just\s+)?about\s+[^.!?;:\n]{1,120}?[,.;:]\s*it(?:'s|\s+is)\s+about\b",
            re.IGNORECASE,
        ),
    ),
    (
        "not_only_but_also",
        re.compile(r"\bnot\s+only\s+.+?,\s*but\s+also\b", re.IGNORECASE),
    ),
    (
        "less_x_more_y",
        re.compile(
            r"(?:(?:^|(?:^|\s)(?:#{1,6}|[-*+]|>|\d+\.)\s+|[.!?;:]\s+|\(\s*|\*+)less\s+(?!than\b)(?:about\s+)?[^,.;!?\n]{1,80},\s*more\s+(?:about\s+)?[A-Za-z]\w*"
            r"|\bless\s+about\s+[^,.;!?\n]{1,80},\s*more\s+about\s+[A-Za-z]\w*)",
            re.IGNORECASE,
        ),
    ),
    (
        "stop_thinking_start_thinking",
        re.compile(r"\bstop\s+thinking\s+.+?[,.;:!]\s*start\s+thinking\b", re.IGNORECASE),
    ),
    (
        "forget_x_this_is_y",
        re.compile(
            r"\bforget\s+[^.!?;:\n]{1,80}[.!?;:,]\s*(?:(?:this|it)\s+is|it's)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "no_x_no_y_just_z",
        re.compile(r"\bno\s+[^,.;!\n]{1,40},\s*no\s+[^,.;!\n]{1,40},\s*just\s+\w+", re.IGNORECASE),
    ),
    (
        "staccato_guesses_dont",
        re.compile(
            r"\b[A-Za-z]+\s+guesses\.\s+[A-Za-z]+\s+(?:don't|doesn't|do\s+not|does\s+not)\b",
            re.IGNORECASE,
        ),
    ),
)

FENCE_OPEN_RE = re.compile(r"^[ \t]{0,6}(`{3,}|~{3,})")
INLINE_CODE_RE = re.compile(r"(`+)(?!`)(.*?)(?<!`)\1(?!`)", re.DOTALL)
LOCAL_USER_PATH_RE = re.compile(
    r"(?:[A-Za-z]:[\\/]|(?<![A-Za-z0-9_.-])/)(?:Users|home)[\\/][A-Za-z0-9._-]+",
    re.IGNORECASE,
)
MD_LINK_RE = re.compile(
    r"\[([^\[\]\r\n]*)\]\((?:[ \t]*<[^>\r\n]*>(?:[ \t]+\"[^\"\r\n]*\")?[ \t]*|(?:[^()\r\n]|\([^()\r\n]*\))*)\)"
)
MD_LINK_TARGET_RE = re.compile(
    r"\]\((?:[ \t]*<[^>\r\n]*>(?:[ \t]+\"[^\"\r\n]*\")?[ \t]*|(?:[^()\r\n]|\([^()\r\n]*\))*)\)"
)
EXTENSIONLESS_REPO_FILES = (
    "Makefile",
    "GNUmakefile",
    "Dockerfile",
    "Containerfile",
    "LICENSE",
    "LICENCE",
    "COPYING",
    "NOTICE",
    "CODEOWNERS",
    "Procfile",
    "Justfile",
    "Vagrantfile",
    "Rakefile",
    "Gemfile",
    "Jenkinsfile",
)
FILENAME_LABEL_RE = re.compile(
    r"^(?:[A-Za-z0-9_./\\:-]+[/\\])?"
    r"(?:"
    r"(?:" + "|".join(re.escape(name) for name in EXTENSIONLESS_REPO_FILES) + r")"
    r"|(?:\.(?:gitignore|gitattributes|dockerignore|editorconfig|env(?:\.[A-Za-z0-9_-]+)?))"
    r"|(?:[A-Za-z0-9_-]+(?:\.(?:test|spec|min|d|config|module|schema|stories|types|bench|mock|e2e))?\."
    r"(?:md|markdown|mdx|py|json|jsonl|yaml|yml|toml|ts|tsx|js|jsx|mjs|cjs|sh|ps1|bat|cmd|txt|rst|html|htm|css|scss|sql|go|rs|java|c|cpp|h|hpp|rb|php|swift|kt|lock|xml|csv|ini|cfg|env|cmake|mk|proto|svg|tex|vue|svelte|lua|zig|nix|tf|hcl|mod|sum|ext))"
    r")"
    r"(?:#L\d+(?:-L?\d+)?|:\d+(?:-\d+)?(?::\d+)?)?$",
    re.IGNORECASE,
)
BARE_URL_RE = re.compile(
    r"(?:https?://|file:///|conversation://)[^\s<>\)\]\"]+",
    re.IGNORECASE,
)
WORD_TOKEN_RE = re.compile(r"[\w'-]+")
LIST_OR_HEADING_PREFIX_RE = re.compile(r"^\s*(?:#{1,6}|[-*+]|>|\d+\.)\s")
EXPLICIT_PATH_PREFIX_RE = re.compile(r"^(?:[A-Za-z]:[\\/]|\.{1,2}[\\/]|~[\\/]|[\\/])")
PROSE_SLASH_TOKEN_RE = re.compile(
    r"\b(?:I/O|W/O|N/A|AND/OR|YES/NO|TRUE/FALSE|PASS/FAIL|R/W|\d+/\d+)\b",
    re.IGNORECASE,
)

_APOSTROPHE_SENTINEL = "\x00"
_WORD_INTERNAL_APOS_RE = re.compile(r"(?<=\w)['\u2019](?=\w)")
_LEADING_CONTRACTION_APOS_RE = re.compile(
    r"(?<!\w)['\u2018\u2019](?=(?:\d{2}s?|tis|twas|twere|twill|twould|em|cause|til|bout|round|neath|scuse|gainst|tween|twixt|pon)\b(?!['\u2019]))",
    re.IGNORECASE,
)
_DOUBLE_QUOTE_SHORT_RE = re.compile(r'"[^"\r\n]{0,240}"')
_CURLY_DOUBLE_QUOTE_SHORT_RE = re.compile(r"\u201c[^\u201d\r\n]{0,240}\u201d")
_SINGLE_QUOTE_SHORT_RE = re.compile(
    r"(?<!\w)'(?:(?=\S)[^'\r\n]{0,160}?(?<=\S))?'(?!\w)"
)
_CURLY_SINGLE_QUOTE_SHORT_RE = re.compile(
    r"(?<!\w)\u2018(?:(?=\S)[^\u2018\u2019\r\n]{0,160}?(?<=\S))?\u2019(?!\w)"
)


def _reject_nonstandard_json_constant(token: str) -> Any:
    raise ValueError(f"Non-standard JSON constant {token!r} is forbidden")


def _contains_nonfinite_float(value: Any) -> bool:
    if isinstance(value, float):
        return math.isnan(value) or math.isinf(value)
    if isinstance(value, (list, tuple)):
        return any(_contains_nonfinite_float(item) for item in value)
    if isinstance(value, dict):
        return any(
            _contains_nonfinite_float(k) or _contains_nonfinite_float(v)
            for k, v in value.items()
        )
    return False


def _is_recorded(value: Any) -> bool:
    if value is None or isinstance(value, bool):
        return False
    if isinstance(value, float):
        return not (math.isnan(value) or math.isinf(value))
    if isinstance(value, int):
        return True
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple)):
        return len(value) > 0 and all(_is_recorded(item) for item in value)
    if isinstance(value, dict):
        if len(value) == 0 or _contains_nonfinite_float(value):
            return False
        return any(
            isinstance(k, str) and bool(k.strip()) and _is_recorded(v)
            for k, v in value.items()
        )
    return False


def _contains_substantive_text(value: Any) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple)):
        return _is_recorded(value) and any(_contains_substantive_text(item) for item in value)
    if isinstance(value, dict):
        return _is_recorded(value) and any(
            isinstance(k, str) and bool(k.strip()) and _contains_substantive_text(v)
            for k, v in value.items()
        )
    return False


def _is_valid_round_entry(entry: Any) -> bool:
    if not isinstance(entry, dict) or not _is_recorded(entry):
        return False
    for key, val in entry.items():
        if not isinstance(key, str) or not key.strip():
            continue
        if key.strip().lower() in ROUND_METADATA_ONLY_KEYS:
            continue
        if _contains_substantive_text(val):
            return True
    return False


def _is_valid_command_list(cmds: Any, min_len: int) -> bool:
    return (
        isinstance(cmds, list)
        and len(cmds) >= min_len
        and all(isinstance(c, str) and bool(c.strip()) for c in cmds)
    )


def _is_strict_int(value: Any) -> bool:
    return not isinstance(value, bool) and isinstance(value, int)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_path(path: Path) -> str | None:
    if path.is_file():
        return _sha256_bytes(path.read_bytes())
    if path.is_dir():
        h = hashlib.sha256()
        for root_str, dirs, filenames in os.walk(path):
            dirs[:] = sorted(d for d in dirs if d not in IGNORED_DIRS)
            for fname in sorted(filenames):
                if fname.endswith(".pyc") or fname in (GATE_RECEIPTS_FILENAME, CHECKPOINT_R1_FILENAME):
                    continue
                fp = Path(root_str) / fname
                rel = fp.relative_to(path).as_posix()
                h.update(f"{rel}\0{_sha256_bytes(fp.read_bytes())}\n".encode("utf-8"))
        return h.hexdigest()
    return None


def _compute_expected_receipt_sha(rec: dict[str, Any]) -> str:
    core = {k: v for k, v in rec.items() if k != "receipt_sha256"}
    raw = json.dumps(core, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return _sha256_bytes(raw)


def _atomic_write_text(dest: Path, text: str) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".tmp", dir=str(dest.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, dest)
    except BaseException:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


def _record_gate_receipt(
    receipt_dir: Path | None,
    *,
    gate: str,
    target_path: Path | str,
    passed: bool,
    inline_text: str | None = None,
    seed_path: Path | None = None,
    argv: Sequence[str] | None = None,
) -> dict[str, Any] | None:
    if receipt_dir is None:
        return None
    receipt_dir.mkdir(parents=True, exist_ok=True)
    exit_code = 0 if passed else 1
    if inline_text is not None:
        target_str = "<inline>"
        target_sha: str | None = _sha256_bytes(inline_text.encode("utf-8"))
    else:
        tp = Path(target_path)
        target_str = str(tp.resolve()) if tp.exists() else str(tp)
        target_sha = _sha256_path(tp) if tp.exists() else None
    seed_sha = _sha256_path(seed_path) if (seed_path is not None and seed_path.exists()) else None
    ts_utc = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    core: dict[str, Any] = {
        "gate": gate,
        "target_path": target_str,
        "target_sha256": target_sha,
        "exit_code": exit_code,
        "timestamp_utc": ts_utc,
    }
    if seed_sha is not None:
        core["seed_sha256"] = seed_sha
    if argv is not None:
        core["argv"] = list(argv)
    entry = {**core, "receipt_sha256": _compute_expected_receipt_sha(core)}
    rfile = receipt_dir / GATE_RECEIPTS_FILENAME
    existing: list[dict[str, Any]] = []
    if rfile.is_file():
        try:
            loaded = json.loads(
                rfile.read_text(encoding="utf-8-sig"),
                parse_constant=_reject_nonstandard_json_constant,
            )
            if isinstance(loaded, list):
                existing = [item for item in loaded if isinstance(item, dict)]
            elif isinstance(loaded, dict) and isinstance(loaded.get("receipts"), list):
                existing = [item for item in loaded["receipts"] if isinstance(item, dict)]
        except (OSError, ValueError):
            existing = []
    existing.append(entry)
    _atomic_write_text(rfile, json.dumps(existing, indent=2) + "\n")
    return entry


def _resolve_goal_ref_path(raw_ref: str, base_dir: Path) -> Path:
    p = Path(raw_ref.strip())
    if p.is_absolute():
        return p
    cand = base_dir / p
    if cand.exists():
        return cand.resolve()
    if p.exists():
        return p.resolve()
    return cand


def _norm_path_key(path: Path) -> str:
    s = str(path.resolve()) if path.exists() else str(path)
    return s.replace("\\", "/").lower() if os.name == "nt" else s


def _extract_metric_number(obj: Any) -> float | None:
    if _is_finite_number(obj):
        return float(obj)
    if isinstance(obj, dict) and _is_finite_number(obj.get("value")):
        return float(obj["value"])
    return None


def _validate_skeptic_optional_fields(
    skeptic: dict[str, Any],
    label: str,
    errors: list[str],
) -> None:
    model_val = skeptic.get("model")
    has_model = "model" in skeptic
    if has_model:
        if not isinstance(model_val, str) or not model_val.strip():
            errors.append(f"{label} 'model' must be a non-empty string when present.")
        else:
            norm_model = model_val.strip()
            lower_model = norm_model.lower()
            if "flash" in lower_model:
                errors.append(
                    f"[FORBIDDEN_FLASH_MODEL] {label} forbids flash model {model_val!r} "
                    "(use gemini-4-neon, gemini-4-hydrogen, or gemini-4-carbon)."
                )
            elif lower_model in ("gemini-auto", "gemini-4-argon"):
                errors.append(
                    f"[FORBIDDEN_SKEPTIC_MODEL] {label} forbids model {model_val!r}; "
                    f"expected one of {sorted(VALID_SKEPTIC_MODELS)}."
                )
            elif norm_model not in VALID_SKEPTIC_MODELS:
                errors.append(
                    f"{label} has invalid or non-emulated model {model_val!r}; "
                    f"expected one of {sorted(VALID_SKEPTIC_MODELS)}."
                )

    if "thought_level" in skeptic:
        tl_val = skeptic.get("thought_level")
        if not isinstance(tl_val, str) or not tl_val.strip():
            errors.append(f"{label} 'thought_level' must be a non-empty string when present.")
        else:
            norm_tl = tl_val.strip()
            if norm_tl.lower() in ("low", "medium"):
                errors.append(
                    f"[FORBIDDEN_SKEPTIC_THOUGHT_LEVEL] {label} forbids thought_level {tl_val!r} "
                    "(use 'high' on gemini-4-carbon or 'xhigh' on gemini-4-neon/gemini-4-hydrogen)."
                )
            elif norm_tl not in VALID_SKEPTIC_THOUGHT_LEVELS:
                errors.append(
                    f"{label} has invalid thought_level {tl_val!r}; "
                    f"expected one of {sorted(VALID_SKEPTIC_THOUGHT_LEVELS)}."
                )
            elif (
                isinstance(model_val, str)
                and "carbon" in model_val.strip().lower()
                and norm_tl == "xhigh"
            ):
                errors.append(
                    f"{label} invalid model/thought_level combination: "
                    f"thought_level 'xhigh' is not supported on {model_val!r}."
                )

    errors.extend(thermo_l5_audit.validate_skeptic_model_aliases(label, skeptic, allowed_models=VALID_SKEPTIC_MODELS))

    if "mutation_kill_ratio" in skeptic and skeptic["mutation_kill_ratio"] is not None:
        mkr = skeptic["mutation_kill_ratio"]
        if not _is_finite_number(mkr) or not (0.0 <= float(mkr) <= 1.0):
            errors.append(
                f"[INVALID_MUTATION_KILL_RATIO] {label} 'mutation_kill_ratio' must be in [0.0, 1.0] (got {mkr!r})."
            )


def _validate_skeptic_pass(
    skeptic: Any,
    min_commands: int,
    label: str,
    errors: list[str],
) -> None:
    if not isinstance(skeptic, dict):
        errors.append(f"{label} must be an object.")
        return

    if skeptic.get("independent") is not True:
        errors.append(f"{label} requires 'independent': true.")
    if skeptic.get("provider") != "emulated_antigravity":
        errors.append(f"{label} requires 'provider': 'emulated_antigravity'.")

    cmds = skeptic.get("executed_commands")
    if not _is_valid_command_list(cmds, min_len=min_commands):
        if min_commands <= 1:
            errors.append(
                f"{label} requires non-empty 'executed_commands' "
                "(static passive LGTM reviews rejected)."
            )
        else:
            errors.append(
                f"{label} requires >= {min_commands} non-empty command strings in "
                "'executed_commands'."
            )

    defects = skeptic.get("unresolved_defects")
    if not _is_strict_int(defects) or defects != 0:
        errors.append(f"{label} requires 'unresolved_defects' == 0 (got {defects!r}).")

    errors.extend(thermo_l5_audit.validate_skeptic_container_status(label, skeptic))
    _validate_skeptic_optional_fields(skeptic, label=label, errors=errors)


def _is_finite_number(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return not (math.isnan(float(value)) or math.isinf(float(value)))


def _validate_exhaustion_audit(
    audit_obj: dict[str, Any],
    label: str,
    errors: list[str],
    require_monotonic_scores: bool = False,
    deep_opt_dict: dict[str, Any] | None = None,
) -> None:
    rounds_completed = audit_obj.get("rounds_completed")
    valid_rounds_completed = _is_strict_int(rounds_completed) and rounds_completed >= 1
    if not valid_rounds_completed:
        errors.append(
            f"Field '{label}.rounds_completed' must be an integer >= 1 (got {rounds_completed!r})."
        )

    opt_in_monotonic = False
    if "monotonic_score_check" in audit_obj:
        msc = audit_obj["monotonic_score_check"]
        if not isinstance(msc, bool):
            errors.append(f"Field '{label}.monotonic_score_check' must be a boolean")
        elif msc is True:
            opt_in_monotonic = True
        elif msc is False and require_monotonic_scores:
            errors.append(
                f"[MONOTONIC_CHECK_DISABLED] Flag --require-monotonic-scores forbids '{label}.monotonic_score_check' == false."
            )

    higher_is_better = True
    if "higher_is_better" in audit_obj:
        hib_raw = audit_obj["higher_is_better"]
        if not isinstance(hib_raw, bool):
            errors.append(f"Field '{label}.higher_is_better' must be a boolean.")
        else:
            higher_is_better = hib_raw
    elif deep_opt_dict is not None and isinstance(deep_opt_dict.get("higher_is_better"), bool):
        higher_is_better = deep_opt_dict["higher_is_better"]

    enforce_monotonic_scores = require_monotonic_scores or opt_in_monotonic

    present_log_keys = [k for k in ROUND_DISCOVERY_LOG_KEYS if k in audit_obj]
    if not present_log_keys:
        errors.append(
            f"Field '{label}' requires a non-empty 'rounds' list "
            "(or 'improvement_discovery_log' / 'improvement_Discovery_log')."
        )
    else:
        for log_key in present_log_keys:
            log_val = audit_obj[log_key]
            if not isinstance(log_val, list) or len(log_val) == 0:
                errors.append(
                    f"Field '{label}.{log_key}' must be a non-empty list of round objects."
                )
                continue
            if valid_rounds_completed and len(log_val) != rounds_completed:
                errors.append(
                    f"[ROUND_COUNT_MISMATCH] Field '{label}.{log_key}' length ({len(log_val)}) "
                    f"must match '{label}.rounds_completed' ({rounds_completed})."
                )

            prev_accepted_score_after: float | None = None
            accepted_rounds = 0
            scored_rounds = 0
            accepted_scored_rounds = 0
            for idx, entry in enumerate(log_val):
                if not isinstance(entry, dict):
                    errors.append(f"Field '{label}.{log_key}[{idx}]' must be an object.")
                    continue
                if not _is_valid_round_entry(entry):
                    errors.append(
                        f"Field '{label}.{log_key}[{idx}]' must record non-empty improvement "
                        "or falsification details beyond bare round metadata."
                    )

                is_reverted = (
                    entry.get("reverted") is True
                    or entry.get("disposition") in ("reverted", "ruled_out", "rejected")
                )
                if not is_reverted:
                    accepted_rounds += 1

                has_before = "score_before" in entry
                has_after = "score_after" in entry
                if enforce_monotonic_scores and (not has_before or not has_after):
                    errors.append(
                        f"[MISSING_MONOTONIC_ROUND_SCORES] Field '{label}.{log_key}[{idx}]' "
                        "must record both 'score_before' and 'score_after' when monotonic score check is enabled."
                    )
                if has_before or has_after:
                    if not has_before or not has_after:
                        errors.append(
                            f"[INVALID_ROUND_SCORE] Field '{label}.{log_key}[{idx}]' "
                            "must provide both 'score_before' and 'score_after' when either is present."
                        )
                    else:
                        sb_raw = entry["score_before"]
                        sa_raw = entry["score_after"]
                        if not _is_finite_number(sb_raw) or not _is_finite_number(sa_raw):
                            errors.append(
                                f"[INVALID_ROUND_SCORE] Field '{label}.{log_key}[{idx}]' "
                                f"requires finite numeric 'score_before' and 'score_after' (got {sb_raw!r}, {sa_raw!r})."
                            )
                        else:
                            scored_rounds += 1
                            sb = float(sb_raw)
                            sa = float(sa_raw)
                            if not is_reverted:
                                accepted_scored_rounds += 1
                                if higher_is_better and sa < sb - 1e-12:
                                    errors.append(
                                        f"[MONOTONIC_SCORE_REGRESSION] Field '{label}.{log_key}[{idx}]' "
                                        f"accepted regressed yardstick score ({sb} -> {sa}); revert or reject regressed rounds."
                                    )
                                elif (not higher_is_better) and sa > sb + 1e-12:
                                    errors.append(
                                        f"[MONOTONIC_SCORE_REGRESSION] Field '{label}.{log_key}[{idx}]' "
                                        f"accepted regressed yardstick score ({sb} -> {sa}) under higher_is_better=false."
                                    )
                                if prev_accepted_score_after is not None:
                                    if abs(sb - prev_accepted_score_after) > 1e-9:
                                        errors.append(
                                            f"[SCORE_CONTINUITY_GAP] [MONOTONIC_SCORE_REGRESSION] Field '{label}.{log_key}[{idx}]' "
                                            f"violates cross-round continuity from previous accepted score_after={prev_accepted_score_after} "
                                            f"to ({sb} -> {sa})."
                                        )
                                    elif (
                                        (higher_is_better and sa < prev_accepted_score_after - 1e-12)
                                        or ((not higher_is_better) and sa > prev_accepted_score_after + 1e-12)
                                    ):
                                        errors.append(
                                            f"[MONOTONIC_SCORE_REGRESSION] Field '{label}.{log_key}[{idx}]' "
                                            f"violates cross-round monotonic chain from previous accepted score_after={prev_accepted_score_after} "
                                            f"to ({sb} -> {sa})."
                                        )
                                prev_accepted_score_after = sa

            if len(log_val) > 0 and (
                accepted_rounds == 0
                or ((enforce_monotonic_scores or scored_rounds > 0) and accepted_scored_rounds == 0)
            ):
                errors.append(
                    f"[ALL_ROUNDS_REVERTED] [MONOTONIC_SCORE_REGRESSION] Field '{label}.{log_key}' "
                    "has 0 accepted (non-reverted) scored rounds; at least 1 accepted round is required."
                )

            consecutive_zero_findings = 0
            for entry in log_val:
                if isinstance(entry, dict) and "findings" in entry and entry["findings"] == []:
                    consecutive_zero_findings += 1
                    if consecutive_zero_findings >= 2:
                        errors.append(
                            f"[EXHAUSTION_SPIN_DETECTED] Field '{label}.{log_key}' has >= 2 consecutive "
                            "rounds with empty 'findings': [] - stop immediately once 0 real deliverable defects remain."
                        )
                        break
                else:
                    consecutive_zero_findings = 0

            consecutive_micro_overcook = 0
            for entry in log_val:
                if isinstance(entry, dict) and "findings" in entry and entry["findings"] == []:
                    r_delta: float | None = None
                    if "score_before" in entry and "score_after" in entry:
                        sb_v, sa_v = entry["score_before"], entry["score_after"]
                        if _is_finite_number(sb_v) and _is_finite_number(sa_v):
                            r_delta = (float(sa_v) - float(sb_v)) if higher_is_better else (float(sb_v) - float(sa_v))
                    elif "delta" in entry and _is_finite_number(entry["delta"]):
                        r_delta = float(entry["delta"])
                    elif "score_delta" in entry and _is_finite_number(entry["score_delta"]):
                        r_delta = float(entry["score_delta"])
                    if r_delta is not None and 0.0 < r_delta < 0.001:
                        consecutive_micro_overcook += 1
                        if consecutive_micro_overcook >= 2:
                            errors.append(
                                f"[SUPER_OVERCOOK_SPIN] Field '{label}.{log_key}' has >= 2 consecutive "
                                "rounds with negligible gain (0 < delta < 0.001) and empty 'findings': [] "
                                "- stop immediately instead of micro-polishing past exhaustion."
                            )
                            break
                    else:
                        consecutive_micro_overcook = 0
                else:
                    consecutive_micro_overcook = 0

    if "remaining_credible_improvements" not in audit_obj:
        errors.append(
            f"Field '{label}.remaining_credible_improvements' is required and must be []."
        )
    else:
        rem = audit_obj["remaining_credible_improvements"]
        if not isinstance(rem, list):
            errors.append(
                f"Field '{label}.remaining_credible_improvements' must be a list "
                f"(got {type(rem).__name__})."
            )
        elif len(rem) > 0:
            errors.append(
                f"Completion blocked: '{label}.remaining_credible_improvements' must be empty [] "
                f"({len(rem)} credible improvement(s) still open)."
            )


def _validate_candidates(
    candidates: Any,
    stop_outcome: Any,
    enforce_all_resolved: bool,
    errors: list[str],
) -> None:
    if not isinstance(candidates, list):
        errors.append("Deep Optimize 'candidates' must be a list when present.")
        return

    must_resolve = enforce_all_resolved or stop_outcome == "bounded_plateau"
    if must_resolve and stop_outcome == "bounded_plateau" and len(candidates) == 0:
        errors.append(
            "Deep Optimize 'bounded_plateau' requires a non-empty 'candidates' list."
        )
        return

    for idx, cand in enumerate(candidates):
        if not isinstance(cand, dict):
            errors.append(f"Deep Optimize candidates[{idx}] must be an object.")
            continue
        cand_id = cand.get("id")
        if not isinstance(cand_id, str) or not cand_id.strip():
            errors.append(f"Deep Optimize candidates[{idx}] missing non-empty 'id'.")
            cand_label: Any = idx
        else:
            cand_label = cand_id

        disp = cand.get("disposition")
        if not isinstance(disp, str) or disp not in VALID_CANDIDATE_DISPOSITIONS:
            errors.append(
                f"Deep Optimize candidate {cand_label!r} has invalid disposition {disp!r}; "
                f"expected one of {sorted(VALID_CANDIDATE_DISPOSITIONS)}."
            )
        elif must_resolve and disp not in RESOLVED_CANDIDATE_DISPOSITIONS:
            if stop_outcome == "bounded_plateau":
                errors.append(
                    f"Deep Optimize 'bounded_plateau' rejected: candidate {cand_label!r} "
                    f"has disposition {disp!r} (must be in {sorted(RESOLVED_CANDIDATE_DISPOSITIONS)})."
                )
            else:
                errors.append(
                    f"Deep Optimize completion rejected for outcome {stop_outcome!r}: "
                    f"candidate {cand_label!r} has unresolved disposition {disp!r} "
                    f"(must be in {sorted(RESOLVED_CANDIDATE_DISPOSITIONS)})."
                )


def _validate_deep_opt_endpoint_direction(deep_opt: dict[str, Any], errors: list[str]) -> None:
    hib = deep_opt.get("higher_is_better", True)
    if not isinstance(hib, bool):
        errors.append("Deep Optimize 'higher_is_better' must be a boolean when present.")
        return
    b_val = _extract_metric_number(deep_opt.get("baseline"))
    bv_val = _extract_metric_number(deep_opt.get("best_verified"))
    if b_val is not None and bv_val is not None:
        if hib and bv_val < b_val - 1e-12:
            errors.append(
                f"[MONOTONIC_SCORE_REGRESSION] Deep Optimize 'best_verified.value' ({bv_val}) "
                f"regressed below 'baseline.value' ({b_val})."
            )
        elif (not hib) and bv_val > b_val + 1e-12:
            errors.append(
                f"[MONOTONIC_SCORE_REGRESSION] Deep Optimize 'best_verified.value' ({bv_val}) "
                f"regressed above 'baseline.value' ({b_val}) when higher_is_better is false."
            )


def _verify_evidence_and_receipts(
    goal: dict[str, Any],
    goal_path: Path,
    *,
    check_evidence_paths: bool,
    require_receipts: bool,
    receipt_dir: Path | None,
    enforce_complete: bool,
    errors: list[str],
) -> None:
    base_dir = goal_path.parent
    evidence_paths: list[tuple[str, Path]] = []
    deliverable_paths: list[tuple[str, Path]] = []

    raw_delivs = goal.get("deliverables")
    if isinstance(raw_delivs, list):
        for idx, item in enumerate(raw_delivs):
            p_str = item.get("path") or item.get("file") if isinstance(item, dict) else item
            if isinstance(p_str, str) and p_str.strip():
                deliverable_paths.append((f"deliverables[{idx}]", _resolve_goal_ref_path(p_str, base_dir)))

    for crit in goal.get("criteria", []) if isinstance(goal.get("criteria"), list) else []:
        if not isinstance(crit, dict):
            continue
        cid = crit.get("id", "?")
        if not (crit.get("status") == "proven" or enforce_complete):
            continue
        ev_list = crit.get("evidence")
        if not isinstance(ev_list, list):
            continue
        crit_files_found = 0
        for e_idx, ev in enumerate(ev_list):
            p_str: str | None = None
            if isinstance(ev, str) and ev.strip():
                p_str = ev.strip()
            elif isinstance(ev, dict):
                for k in ("path", "file", "artifact"):
                    v = ev.get(k)
                    if isinstance(v, str) and v.strip():
                        p_str = v.strip()
                        break
            if p_str is not None:
                resolved = _resolve_goal_ref_path(p_str, base_dir)
                evidence_paths.append((f"criterion '{cid}' evidence[{e_idx}]", resolved))
                crit_files_found += 1
        if (check_evidence_paths or require_receipts) and len(ev_list) > 0 and crit_files_found == 0:
            errors.append(
                f"[MISSING_EVIDENCE_ARTIFACT] Criterion '{cid}' records no file path in 'evidence'."
            )

    prefs = goal.get("prior_art_refs")
    if isinstance(prefs, list):
        for p_idx, ref in enumerate(prefs):
            p_str = ref.get("path") or ref.get("file") if isinstance(ref, dict) else ref
            if isinstance(p_str, str) and p_str.strip() and not re.match(r"^https?://", p_str.strip(), re.I):
                evidence_paths.append((f"prior_art_refs[{p_idx}]", _resolve_goal_ref_path(p_str, base_dir)))

    if check_evidence_paths or require_receipts:
        for label_s, p_obj in deliverable_paths + evidence_paths:
            if not p_obj.exists():
                errors.append(
                    f"[MISSING_EVIDENCE_ARTIFACT] {label_s} path does not exist on disk: {p_obj}"
                )
            elif p_obj.is_file() and p_obj.stat().st_size == 0:
                errors.append(
                    f"[MISSING_EVIDENCE_ARTIFACT] {label_s} file is 0 bytes on disk: {p_obj}"
                )
            elif p_obj.is_dir() and _sha256_path(p_obj) == _sha256_bytes(b""):
                errors.append(
                    f"[MISSING_EVIDENCE_ARTIFACT] {label_s} directory contains no non-empty files: {p_obj}"
                )

    if not require_receipts:
        return

    rdir = receipt_dir if receipt_dir is not None else base_dir
    rfile = rdir / GATE_RECEIPTS_FILENAME
    if not rfile.is_file():
        errors.append(
            f"[MISSING_OR_STALE_GATE_RECEIPT] Gate receipts file not found: {rfile}"
        )
        return

    try:
        raw_receipts = json.loads(
            rfile.read_text(encoding="utf-8-sig"),
            parse_constant=_reject_nonstandard_json_constant,
        )
    except (OSError, ValueError) as exc:
        errors.append(f"[MISSING_OR_STALE_GATE_RECEIPT] Invalid JSON in {rfile}: {exc}")
        return

    records = (
        raw_receipts.get("receipts")
        if isinstance(raw_receipts, dict)
        else raw_receipts
    )
    if not isinstance(records, list) or len(records) == 0:
        errors.append(f"[MISSING_OR_STALE_GATE_RECEIPT] {rfile} contains zero gate receipts.")
        return

    latest_by_gate_target: dict[tuple[str, str], dict[str, Any]] = {}
    for idx, rec in enumerate(records):
        if not isinstance(rec, dict):
            errors.append(f"[MISSING_OR_STALE_GATE_RECEIPT] Receipt[{idx}] must be an object.")
            continue
        gate_name = rec.get("gate")
        tpath_raw = rec.get("target_path")
        r_sha = rec.get("receipt_sha256")
        if not isinstance(gate_name, str) or not gate_name.strip() or not isinstance(tpath_raw, str) or not tpath_raw.strip():
            errors.append(f"[MISSING_OR_STALE_GATE_RECEIPT] Receipt[{idx}] missing 'gate' or 'target_path'.")
            continue
        if not isinstance(r_sha, str) or r_sha != _compute_expected_receipt_sha(rec):
            errors.append(
                f"[MISSING_OR_STALE_GATE_RECEIPT] Receipt[{idx}] ({gate_name}) failed cryptographic receipt_sha256 integrity check."
            )
            continue
        tkey = "<inline>" if tpath_raw == "<inline>" else _norm_path_key(_resolve_goal_ref_path(tpath_raw, base_dir))
        latest_by_gate_target[(gate_name, tkey)] = rec

    fresh_target_keys: set[str] = set()
    for (gate_name, tkey), rec in latest_by_gate_target.items():
        ec = rec.get("exit_code")
        if not _is_strict_int(ec) or ec != 0:
            errors.append(
                f"[MISSING_OR_STALE_GATE_RECEIPT] Latest {gate_name!r} receipt for {rec.get('target_path')!r} failed (exit_code={ec!r})."
            )
            continue
        if tkey == "<inline>":
            fresh_target_keys.add(tkey)
            continue
        tp_obj = _resolve_goal_ref_path(str(rec["target_path"]), base_dir)
        if not tp_obj.exists() or (tp_obj.is_file() and tp_obj.stat().st_size == 0):
            errors.append(
                f"[MISSING_OR_STALE_GATE_RECEIPT] Target for {gate_name!r} is missing or 0 bytes: {tp_obj}"
            )
            continue
        live_sha = _sha256_path(tp_obj)
        if live_sha != rec.get("target_sha256"):
            errors.append(
                f"[MISSING_OR_STALE_GATE_RECEIPT] Stale {gate_name!r} receipt for {tp_obj}: "
                f"receipt sha256={rec.get('target_sha256')} != live sha256={live_sha}."
            )
            continue
        fresh_target_keys.add(tkey)

    if not fresh_target_keys:
        errors.append("[MISSING_OR_STALE_GATE_RECEIPT] Zero fresh passing gate receipts verified.")
        return

    if deliverable_paths:
        for d_label, d_path in deliverable_paths:
            if _norm_path_key(d_path) not in fresh_target_keys:
                errors.append(
                    f"[MISSING_OR_STALE_GATE_RECEIPT] {d_label} ({d_path}) has no fresh passing gate receipt."
                )
    elif evidence_paths:
        if not any(_norm_path_key(ep) in fresh_target_keys for _, ep in evidence_paths):
            errors.append(
                "[MISSING_OR_STALE_GATE_RECEIPT] None of the criterion evidence files has a fresh passing gate receipt."
            )


def _validate_cook_mode(
    cook_mode: Any,
    *,
    require_cook_mode: bool = False,
    errors: list[str],
) -> bool:
    cook_mode_active = False
    if not isinstance(cook_mode, dict):
        errors.append("Field 'cook_mode' must be an object.")
        return False
    if "active" in cook_mode:
        if not isinstance(cook_mode["active"], bool):
            errors.append("Field 'cook_mode.active' must be a boolean.")
        elif cook_mode["active"] is True:
            cook_mode_active = True
        else:
            if not (
                cook_mode.get("deactivated_by_user") is True
                and _is_recorded(cook_mode.get("deactivation_evidence"))
            ):
                errors.append(
                    "Sticky Cook Mode violation: 'cook_mode.active' cannot be false unless "
                    "'deactivated_by_user' is true and 'deactivation_evidence' is recorded."
                )
    elif require_cook_mode:
        errors.append("Flag --require-cook-mode requires boolean 'cook_mode.active'.")

    if "inherit_to_subagents" in cook_mode:
        if cook_mode["inherit_to_subagents"] is not True:
            errors.append("Field 'cook_mode.inherit_to_subagents' must be true.")
    elif require_cook_mode:
        errors.append(
            "Flag --require-cook-mode requires 'cook_mode.inherit_to_subagents' to be true."
        )

    if "max_recursion_depth" in cook_mode:
        mrd = cook_mode["max_recursion_depth"]
        if not _is_strict_int(mrd) or mrd < 2:
            errors.append(
                f"Field 'cook_mode.max_recursion_depth' must be an integer >= 2 (got {mrd!r})."
            )
    return cook_mode_active


def _extract_consecutive_clean_passes(goal: dict[str, Any], errors: list[str]) -> int:
    candidates: list[int] = []
    containers: list[tuple[str, dict[str, Any]]] = [("goal", goal)]
    deep_opt = goal.get("deep_optimize")
    if isinstance(deep_opt, dict):
        containers.append(("deep_optimize", deep_opt))
        if isinstance(deep_opt.get("exhaustion_audit"), dict):
            containers.append(("deep_optimize.exhaustion_audit", deep_opt["exhaustion_audit"]))
        if isinstance(deep_opt.get("skeptic_pass"), dict):
            containers.append(("deep_optimize.skeptic_pass", deep_opt["skeptic_pass"]))
    if isinstance(goal.get("exhaustion_audit"), dict):
        containers.append(("exhaustion_audit", goal["exhaustion_audit"]))
    if isinstance(goal.get("skeptic_pass"), dict):
        containers.append(("skeptic_pass", goal["skeptic_pass"]))

    for c_label, c_dict in containers:
        if "consecutive_clean_passes" in c_dict:
            raw_val = c_dict["consecutive_clean_passes"]
            if not _is_strict_int(raw_val) or raw_val < 0:
                errors.append(
                    f"[INVALID_CONSECUTIVE_CLEAN_PASSES] Field '{c_label}.consecutive_clean_passes' "
                    f"must be a non-negative integer (got {raw_val!r})."
                )
            else:
                candidates.append(int(raw_val))
        for list_key in ("clean_passes", "verification_passes"):
            if list_key in c_dict:
                raw_list = c_dict[list_key]
                if isinstance(raw_list, list):
                    streak = 0
                    for item in raw_list:
                        if isinstance(item, dict):
                            unresolved = item.get("unresolved_defects", 0)
                            findings_ok = (
                                "findings_count" not in item
                                or (_is_strict_int(item["findings_count"]) and item["findings_count"] == 0)
                            )
                            is_clean = (
                                (
                                    item.get("passed") is True
                                    or item.get("clean") is True
                                    or item.get("status") in ("pass", "passed", "clean")
                                )
                                and not (item.get("clean") is False or item.get("passed") is False)
                                and _is_strict_int(unresolved)
                                and unresolved == 0
                                and findings_ok
                            )
                            if is_clean:
                                streak += 1
                            else:
                                streak = 0
                        elif item is True:
                            streak += 1
                        else:
                            streak = 0
                    candidates.append(streak)
                elif not (list_key == "clean_passes" and _is_strict_int(raw_list) and raw_list >= 0):
                    errors.append(
                        f"[INVALID_CONSECUTIVE_CLEAN_PASSES] Field '{c_label}.{list_key}' "
                        f"must be a list (got {raw_list!r})."
                    )

    for _, c_dict in containers:
        for r_key in ROUND_DISCOVERY_LOG_KEYS:
            rounds_val = c_dict.get(r_key)
            if isinstance(rounds_val, list) and rounds_val:
                streak = 0
                for entry in rounds_val:
                    if isinstance(entry, dict):
                        is_rev = (
                            entry.get("reverted") is True
                            or entry.get("disposition") in ("reverted", "ruled_out", "rejected")
                        )
                        explicit_clean = (
                            entry.get("clean_pass") is True
                            or entry.get("passed") is True
                            or (
                                "unresolved_defects" in entry
                                and _is_strict_int(entry["unresolved_defects"])
                                and entry["unresolved_defects"] == 0
                            )
                        )
                        if not is_rev and explicit_clean:
                            streak += 1
                        elif is_rev or entry.get("clean_pass") is False or entry.get("passed") is False:
                            streak = 0
                if streak > 0:
                    candidates.append(streak)

    return max(candidates, default=0)


def _has_backlog_state(goal: dict[str, Any]) -> bool:
    return any(
        key in goal and goal[key] is not None
        for key in ("request_ledger", "workstreams", "user_requirements", "ledger_history_ids")
    )


def _validate_active_thermo_skeptic(
    goal: dict[str, Any],
    deep_opt_dict: dict[str, Any] | None,
    *,
    min_skeptic_cmds: int,
    skeptic_validated_in_deep_opt: bool,
    errors: list[str],
) -> None:
    if deep_opt_dict is not None and not skeptic_validated_in_deep_opt:
        skeptic_thermo_req = deep_opt_dict.get("skeptic_pass")
        if isinstance(skeptic_thermo_req, dict):
            _validate_skeptic_pass(
                skeptic_thermo_req,
                min_commands=min_skeptic_cmds,
                label="Deep Optimize skeptic_pass",
                errors=errors,
            )
        elif "skeptic_pass" in deep_opt_dict or "skeptic_pass" not in goal:
            errors.append("Deep Optimize requires a 'skeptic_pass' object.")
    elif deep_opt_dict is None and "skeptic_pass" not in goal:
        errors.append("Flag --require-thermo-l5 requires an L5 'skeptic_pass' object.")


def _run_stop_gate_thermo_and_streak(
    goal: dict[str, Any],
    deep_opt_dict: dict[str, Any] | None,
    result: dict[str, Any],
    errors: list[str],
    *,
    require_thermo_l5: bool,
    fast_mode: bool,
    require_consecutive_clean_passes: int,
    eff_min_clean_passes: int,
    min_skeptic_cmds: int,
    skeptic_validated_in_deep_opt: bool,
    is_non_critical: bool,
) -> None:
    observed_clean_passes = _extract_consecutive_clean_passes(goal, errors)
    result["consecutive_clean_passes"] = observed_clean_passes
    thermo_errs, thermo_summary = thermo_l5_audit.evaluate_goal_thermo_l5(
        goal,
        deep_opt_dict,
        require_thermo_l5=require_thermo_l5,
        fast_mode=fast_mode,
        require_consecutive_clean_passes=require_consecutive_clean_passes,
        is_non_critical=is_non_critical,
    )
    if (require_thermo_l5 or thermo_summary is not None) and not is_non_critical:
        _validate_active_thermo_skeptic(
            goal,
            deep_opt_dict,
            min_skeptic_cmds=min_skeptic_cmds,
            skeptic_validated_in_deep_opt=skeptic_validated_in_deep_opt,
            errors=errors,
        )
    if thermo_summary is not None:
        for t_err in thermo_errs:
            if t_err not in errors:
                errors.append(t_err)
        result["thermo_audit"] = thermo_summary
        result["consecutive_clean_passes"] = thermo_summary["consecutive_clean_passes"]
    elif eff_min_clean_passes > 0 and not is_non_critical and observed_clean_passes < eff_min_clean_passes:
        flag_label = (
            "--require-thermo-l5"
            if (require_thermo_l5 and require_consecutive_clean_passes < 2)
            else "--require-consecutive-clean-passes"
        )
        errors.append(
            f"[INSUFFICIENT_CONSECUTIVE_CLEAN_PASSES] Goal records {observed_clean_passes} consecutive clean pass(es), "
            f"but {flag_label} requires >= {eff_min_clean_passes}."
        )


def audit_stop_gate(
    goal_path: Path,
    require_complete: bool = False,
    require_deep_optimize: bool = False,
    require_cook_mode: bool = False,
    require_exhaustion: bool = False,
    monotonic_score_check: bool = False,
    require_monotonic_scores: bool = False,
    require_receipts: bool = False,
    check_evidence_paths: bool = False,
    receipt_dir: Path | None = None,
    require_consecutive_clean_passes: int = 0,
    baseline_goal_path: Path | None = None,
    require_thermo_l5: bool = False,
    fast_mode: bool = False,
) -> dict[str, Any]:
    errors: list[str] = []
    monotonic_score_check = bool(monotonic_score_check or require_monotonic_scores)
    effective_require_deep_optimize = require_deep_optimize or (
        require_complete and require_cook_mode
    )
    eff_min_clean_passes = (
        max(require_consecutive_clean_passes, 2 if require_thermo_l5 else 0)
        if _is_strict_int(require_consecutive_clean_passes)
        else require_consecutive_clean_passes
    )
    result: dict[str, Any] = {
        "command": "stop-gate",
        "file": str(goal_path),
        "require_complete": require_complete,
        "require_deep_optimize": effective_require_deep_optimize,
        "require_cook_mode": require_cook_mode,
        "require_exhaustion": require_exhaustion,
        "monotonic_score_check": monotonic_score_check,
        "require_receipts": require_receipts,
        "check_evidence_paths": check_evidence_paths,
        "require_thermo_l5": require_thermo_l5,
        "fast_mode": fast_mode,
        "require_consecutive_clean_passes": eff_min_clean_passes,
        "consecutive_clean_passes": 0,
        "passed": False,
        "errors": errors,
    }
    if not _is_strict_int(require_consecutive_clean_passes) or require_consecutive_clean_passes < 0:
        errors.append(
            f"[INVALID_CONSECUTIVE_CLEAN_PASSES] --require-consecutive-clean-passes must be a non-negative integer (got {require_consecutive_clean_passes!r})."
        )
        return result

    if not goal_path.is_file():
        errors.append(f"Goal file not found: {goal_path}")
        return result

    try:
        goal = json.loads(
            goal_path.read_text(encoding="utf-8-sig"),
            parse_constant=_reject_nonstandard_json_constant,
        )
    except (OSError, ValueError) as exc:
        errors.append(f"Invalid JSON in {goal_path}: {exc}")
        return result

    if not isinstance(goal, dict):
        errors.append("Root of goal.json must be a JSON object.")
        return result

    if _contains_nonfinite_float(goal):
        errors.append("Non-finite float (NaN/Infinity) is forbidden in goal.json.")

    required_keys = ("id", "objective", "status", "constraints", "criteria", "next_action")
    for key in required_keys:
        if key not in goal:
            errors.append(f"Missing required top-level field: '{key}'")

    if "id" in goal and (not isinstance(goal["id"], str) or not goal["id"].strip()):
        errors.append("Field 'id' must be a non-empty string.")
    if "objective" in goal and (
        not isinstance(goal["objective"], str) or not goal["objective"].strip()
    ):
        errors.append("Field 'objective' must be a non-empty string.")
    if "status" in goal:
        gstatus = goal["status"]
        if not isinstance(gstatus, str) or not gstatus.strip():
            errors.append("Field 'status' must be a non-empty string.")
        elif gstatus not in VALID_GOAL_STATUSES:
            errors.append(
                f"Field 'status' has invalid value {gstatus!r}; expected one of {sorted(VALID_GOAL_STATUSES)}."
            )
    if "constraints" in goal and not isinstance(goal["constraints"], list):
        errors.append("Field 'constraints' must be a list.")
    if "next_action" in goal:
        if not isinstance(goal["next_action"], str):
            errors.append("Field 'next_action' must be a string.")
        elif goal.get("status") != "complete" and not goal["next_action"].strip():
            errors.append("Field 'next_action' must be non-empty while goal is incomplete.")

    if "active_operations" in goal and not isinstance(goal["active_operations"], list):
        errors.append("Field 'active_operations' must be a list when present.")
    elif isinstance(goal.get("active_operations"), list):
        for op_idx, op_item in enumerate(goal["active_operations"]):
            if isinstance(op_item, dict):
                for m_key in ("model", "Model"):
                    op_m = op_item.get(m_key)
                    if isinstance(op_m, str):
                        low_m = op_m.strip().lower()
                        if "flash" in low_m:
                            errors.append(
                                f"[FORBIDDEN_FLASH_MODEL] active_operations[{op_idx}].{m_key}={op_m!r} forbids flash models; use gemini-4-carbon (high) or neon/hydrogen (xhigh)."
                            )
                        elif low_m == "gemini-auto" or (low_m == "gemini-4-argon" and not (goal.get("allow_argon") is True or goal.get("user_requested_argon") is True)):
                            errors.append(
                                f"[FORBIDDEN_SKEPTIC_MODEL] active_operations[{op_idx}].{m_key}={op_m!r} forbids deprecated/auto models."
                            )
    if isinstance(goal.get("deep_optimize"), dict) and isinstance(goal["deep_optimize"].get("candidates"), list):
        for c_idx, c_item in enumerate(goal["deep_optimize"]["candidates"]):
            if isinstance(c_item, dict):
                for m_key in ("model", "Model"):
                    c_m = c_item.get(m_key)
                    if isinstance(c_m, str):
                        low_cm = c_m.strip().lower()
                        if "flash" in low_cm:
                            errors.append(
                                f"[FORBIDDEN_FLASH_MODEL] deep_optimize.candidates[{c_idx}].{m_key}={c_m!r} forbids flash models."
                            )
                        elif low_cm == "gemini-auto" or (low_cm == "gemini-4-argon" and not (goal.get("allow_argon") is True or goal.get("user_requested_argon") is True)):
                            errors.append(
                                f"[FORBIDDEN_SKEPTIC_MODEL] deep_optimize.candidates[{c_idx}].{m_key}={c_m!r} forbids deprecated/auto models."
                            )

    if "scope_mode" in goal and goal["scope_mode"] is not None:
        smode = goal["scope_mode"]
        if not isinstance(smode, str) or smode not in VALID_SCOPE_MODES:
            errors.append(
                f"Field 'scope_mode' must be one of {sorted(VALID_SCOPE_MODES)} (got {smode!r})."
            )
        elif smode == "user_bounded" and not _is_recorded(goal.get("user_scope_boundary")):
            errors.append(
                "Field 'scope_mode': 'user_bounded' requires non-empty 'user_scope_boundary'."
            )

    if "project_dimensions_audited" in goal and goal["project_dimensions_audited"] is not None:
        pdims = goal["project_dimensions_audited"]
        if not isinstance(pdims, list) or not all(
            isinstance(d, str) and bool(d.strip()) for d in pdims
        ):
            errors.append(
                "Field 'project_dimensions_audited' must be a list of non-empty strings."
            )

    is_non_critical = False
    if "task_criticality" in goal and goal["task_criticality"] is not None:
        tcrit = goal["task_criticality"]
        if not isinstance(tcrit, str) or tcrit not in VALID_TASK_CRITICALITIES:
            errors.append(
                f"Field 'task_criticality' must be one of {sorted(VALID_TASK_CRITICALITIES)} (got {tcrit!r})."
            )
        elif tcrit == "non_critical":
            is_non_critical = True

    if "context_mode" in goal and goal["context_mode"] is not None:
        cmode = goal["context_mode"]
        if not isinstance(cmode, str) or cmode not in VALID_CONTEXT_MODES:
            errors.append(
                f"Field 'context_mode' must be one of {sorted(VALID_CONTEXT_MODES)} (got {cmode!r})."
            )

    if "prior_art_refs" in goal and goal["prior_art_refs"] is not None:
        prefs = goal["prior_art_refs"]
        if not isinstance(prefs, list) or not all(
            isinstance(r, (str, dict)) and _is_recorded(r) for r in prefs
        ):
            errors.append(
                "Field 'prior_art_refs' must be a list of non-empty reference paths or objects."
            )

    cook_mode_active = False
    if "cook_mode" not in goal:
        if require_cook_mode:
            errors.append("Flag --require-cook-mode requires a 'cook_mode' object in goal.json.")
    else:
        cook_mode_active = _validate_cook_mode(
            goal["cook_mode"],
            require_cook_mode=require_cook_mode,
            errors=errors,
        )

    if is_non_critical:
        effective_require_deep_optimize = False
        result["require_deep_optimize"] = False
    elif require_complete and (require_cook_mode or cook_mode_active):
        effective_require_deep_optimize = True
        result["require_deep_optimize"] = True

    criteria = goal.get("criteria")
    if "criteria" in goal:
        if not isinstance(criteria, list) or len(criteria) == 0:
            errors.append("Field 'criteria' must be a non-empty list.")
            criteria = []
    else:
        criteria = []

    seen_ids: set[str] = set()
    for idx, crit in enumerate(criteria):
        label = f"criteria[{idx}]"
        if not isinstance(crit, dict):
            errors.append(f"{label} must be an object.")
            continue
        cid = crit.get("id")
        if not isinstance(cid, str) or not cid.strip():
            errors.append(f"{label} missing non-empty 'id'.")
        else:
            label = f"criterion '{cid}'"
            if cid in seen_ids:
                errors.append(f"Duplicate criterion id '{cid}'.")
            seen_ids.add(cid)

        acceptance = crit.get("acceptance")
        if not isinstance(acceptance, str) or not acceptance.strip():
            errors.append(f"{label} missing non-empty 'acceptance'.")

        cstatus = crit.get("status")
        if not isinstance(cstatus, str) or cstatus not in VALID_CRITERION_STATUSES:
            errors.append(
                f"{label} has invalid status {cstatus!r}; expected one of {sorted(VALID_CRITERION_STATUSES)}."
            )

        if "evidence" not in crit or not isinstance(crit["evidence"], list):
            errors.append(f"{label} must have a list 'evidence' field.")
        else:
            ev_list = crit["evidence"]
            invalid_ev = [
                item
                for item in ev_list
                if not (isinstance(item, (str, dict)) and _is_recorded(item))
            ]
            if cstatus == "proven" and (len(ev_list) == 0 or len(invalid_ev) > 0):
                errors.append(f"{label} is marked 'proven' but lacks non-empty evidence.")
            elif len(invalid_ev) > 0:
                errors.append(f"{label} contains hollow or invalid evidence entry.")

    enforce_complete = goal.get("status") == "complete" or require_complete
    skeptic_validated_in_deep_opt = False
    min_skeptic_cmds = 2 if require_exhaustion else 1

    if enforce_complete:
        active_ops = goal.get("active_operations")
        if isinstance(active_ops, list) and len(active_ops) > 0:
            errors.append(
                f"Completion blocked: {len(active_ops)} active_operations still running (must be empty)."
            )
        if goal.get("scope_mode") == "whole_project" and not is_non_critical:
            pdims_done = goal.get("project_dimensions_audited")
            if (
                not isinstance(pdims_done, list)
                or len(pdims_done) < 2
                or not all(isinstance(d, str) and bool(d.strip()) for d in pdims_done)
            ):
                errors.append(
                    "Completion blocked: 'scope_mode': 'whole_project' requires >= 2 verified entries in 'project_dimensions_audited'."
                )
        if goal.get("context_mode") == "zero_shot_grounded" and not is_non_critical:
            prefs_done = goal.get("prior_art_refs")
            if (
                not isinstance(prefs_done, list)
                or len(prefs_done) < 1
                or not all(isinstance(r, (str, dict)) and _is_recorded(r) for r in prefs_done)
            ):
                errors.append(
                    "Completion blocked: 'context_mode': 'zero_shot_grounded' requires non-empty 'prior_art_refs' saved on disk."
                )

        if isinstance(goal.get("criteria"), list):
            for crit in criteria:
                if isinstance(crit, dict) and crit.get("status") != "proven":
                    errors.append(
                        f"Completion blocked: criterion {crit.get('id', '?')!r} has status {crit.get('status')!r} (must be 'proven')."
                    )

        if "deep_optimize" in goal and goal["deep_optimize"] is None:
            errors.append("Field 'deep_optimize' cannot be null when present on a completed goal.")
        elif effective_require_deep_optimize and "deep_optimize" not in goal:
            errors.append("Flag --require-deep-optimize requires a 'deep_optimize' object in goal.json.")

        if "deep_optimize" in goal and goal["deep_optimize"] is not None:
            deep_opt = goal["deep_optimize"]
            if not isinstance(deep_opt, dict):
                errors.append("Field 'deep_optimize' must be an object.")
            else:
                if not _is_recorded(deep_opt.get("baseline")):
                    errors.append("Deep Optimize requires 'baseline' to be recorded.")
                if not _is_recorded(deep_opt.get("best_verified")):
                    errors.append("Deep Optimize requires 'best_verified' to be recorded.")
                _validate_deep_opt_endpoint_direction(deep_opt, errors)
                if deep_opt.get("end_to_end_verified") is not True:
                    errors.append(
                        "Deep Optimize requires 'end_to_end_verified' to be true (isolated component microbenchmarks rejected)."
                    )

                skeptic = deep_opt.get("skeptic_pass")
                skeptic_validated_in_deep_opt = True
                if not isinstance(skeptic, dict):
                    errors.append("Deep Optimize requires a 'skeptic_pass' object.")
                else:
                    _validate_skeptic_pass(
                        skeptic,
                        min_commands=min_skeptic_cmds,
                        label="Deep Optimize skeptic_pass",
                        errors=errors,
                    )

                stop_outcome = deep_opt.get("stop_outcome")
                if not isinstance(stop_outcome, str) or stop_outcome not in VALID_STOP_OUTCOMES:
                    errors.append(
                        f"Deep Optimize 'stop_outcome' must be one of {sorted(VALID_STOP_OUTCOMES)} (got {stop_outcome!r})."
                    )

                if "candidates" in deep_opt:
                    _validate_candidates(
                        deep_opt["candidates"],
                        stop_outcome=stop_outcome,
                        enforce_all_resolved=True,
                        errors=errors,
                    )
                elif stop_outcome == "bounded_plateau":
                    errors.append(
                        "Deep Optimize 'bounded_plateau' requires a non-empty 'candidates' list."
                    )
    elif "deep_optimize" in goal and goal["deep_optimize"] is not None:
        deep_opt = goal["deep_optimize"]
        if not isinstance(deep_opt, dict):
            errors.append("Field 'deep_optimize' must be an object.")
        else:
            _validate_deep_opt_endpoint_direction(deep_opt, errors)
            if "candidates" in deep_opt:
                _validate_candidates(
                    deep_opt["candidates"],
                    stop_outcome=deep_opt.get("stop_outcome"),
                    enforce_all_resolved=False,
                    errors=errors,
                )
            if "skeptic_pass" in deep_opt and not (require_exhaustion and not is_non_critical) and not (require_thermo_l5 and not is_non_critical):
                skeptic_active = deep_opt["skeptic_pass"]
                if isinstance(skeptic_active, dict):
                    _validate_skeptic_pass(
                        skeptic_active,
                        min_commands=min_skeptic_cmds,
                        label="Deep Optimize skeptic_pass",
                        errors=errors,
                    )
                    skeptic_validated_in_deep_opt = True
                else:
                    errors.append("Deep Optimize 'skeptic_pass' must be an object.")

    deep_opt_obj = goal.get("deep_optimize")
    deep_opt_dict = deep_opt_obj if isinstance(deep_opt_obj, dict) else None

    has_goal_ea = "exhaustion_audit" in goal
    has_deep_ea = deep_opt_dict is not None and "exhaustion_audit" in deep_opt_dict

    if has_goal_ea:
        goal_ea = goal["exhaustion_audit"]
        if not isinstance(goal_ea, dict):
            errors.append("Field 'exhaustion_audit' must be an object.")
        else:
            _validate_exhaustion_audit(
                goal_ea,
                "exhaustion_audit",
                errors,
                require_monotonic_scores=monotonic_score_check,
                deep_opt_dict=deep_opt_dict,
            )

    if has_deep_ea and deep_opt_dict is not None:
        deep_ea = deep_opt_dict["exhaustion_audit"]
        if not isinstance(deep_ea, dict):
            errors.append("Field 'deep_optimize.exhaustion_audit' must be an object.")
        else:
            _validate_exhaustion_audit(
                deep_ea,
                "deep_optimize.exhaustion_audit",
                errors,
                require_monotonic_scores=monotonic_score_check,
                deep_opt_dict=deep_opt_dict,
            )

    if monotonic_score_check and not is_non_critical and not has_goal_ea and not has_deep_ea:
        errors.append(
            "Flag --require-monotonic-scores requires an 'exhaustion_audit' object "
            "in goal.json or deep_optimize."
        )

    if "skeptic_pass" in goal:
        top_skeptic = goal["skeptic_pass"]
        if not isinstance(top_skeptic, dict):
            errors.append("Field 'skeptic_pass' must be an object.")
        else:
            _validate_skeptic_pass(
                top_skeptic,
                min_commands=min_skeptic_cmds,
                label="Field 'skeptic_pass'",
                errors=errors,
            )

    if require_exhaustion and not is_non_critical:
        if not has_goal_ea and not has_deep_ea:
            errors.append(
                "Flag --require-exhaustion requires an 'exhaustion_audit' object "
                "in goal.json or deep_optimize."
            )

        if deep_opt_dict is not None:
            if not skeptic_validated_in_deep_opt:
                skeptic_req = deep_opt_dict.get("skeptic_pass")
                if not isinstance(skeptic_req, dict):
                    errors.append("Deep Optimize requires a 'skeptic_pass' object.")
                else:
                    _validate_skeptic_pass(
                        skeptic_req,
                        min_commands=2,
                        label="Deep Optimize skeptic_pass",
                        errors=errors,
                    )
                skeptic_validated_in_deep_opt = True
        elif "skeptic_pass" not in goal:
            errors.append(
                "Flag --require-exhaustion requires an L5 'skeptic_pass' object "
                "(e.g. deep_optimize.skeptic_pass) with >= 2 executed_commands."
            )

    if (check_evidence_paths or require_receipts) and not is_non_critical:
        _verify_evidence_and_receipts(
            goal,
            goal_path,
            check_evidence_paths=check_evidence_paths,
            require_receipts=require_receipts,
            receipt_dir=receipt_dir,
            enforce_complete=enforce_complete,
            errors=errors,
        )

    _run_stop_gate_thermo_and_streak(
        goal,
        deep_opt_dict,
        result,
        errors,
        require_thermo_l5=require_thermo_l5,
        fast_mode=fast_mode,
        require_consecutive_clean_passes=require_consecutive_clean_passes,
        eff_min_clean_passes=eff_min_clean_passes,
        min_skeptic_cmds=min_skeptic_cmds,
        skeptic_validated_in_deep_opt=skeptic_validated_in_deep_opt,
        is_non_critical=is_non_critical,
    )

    if _has_backlog_state(goal) or baseline_goal_path is not None:
        bg_report = backlog_guard.check_backlog(
            goal_path,
            baseline_goal_source=baseline_goal_path,
            require_complete=enforce_complete,
            check_evidence_paths=check_evidence_paths,
            cook_mode=bool(cook_mode_active or require_cook_mode),
        )
        result["backlog_checked"] = True
        result["open_unblocked_ids"] = bg_report.get("open_unblocked_ids", [])
        for bg_err in bg_report["errors"]:
            if bg_err not in errors:
                errors.append(bg_err)

    result["passed"] = len(errors) == 0
    _record_gate_receipt(receipt_dir, gate="stop-gate", target_path=goal_path, passed=result["passed"])
    return result


def audit_fixture_integrity(
    file_path: Path,
    max_duplicate_ratio: float = 0.20,
    min_lines: int = 200,
    min_skeletons: int = 1,
) -> dict[str, Any]:
    errors: list[str] = []
    result: dict[str, Any] = {
        "command": "fixture-integrity",
        "file": str(file_path),
        "line_count": 0,
        "raw_line_count": 0,
        "unique_line_count": 0,
        "skeleton_count": 0,
        "duplicate_ratio": 0.0,
        "min_lines": min_lines,
        "min_skeletons": min_skeletons,
        "max_duplicate_ratio": max_duplicate_ratio,
        "passed": False,
        "errors": errors,
    }

    if not file_path.is_file():
        errors.append(f"Fixture file not found: {file_path}")
        return result

    raw_lines = file_path.read_text(encoding="utf-8", errors="replace").splitlines()
    non_empty = [line.strip() for line in raw_lines if line.strip()]
    line_count = len(non_empty)
    unique_count = len(set(non_empty))
    skeleton_count = len({SKELETON_TOKEN_RE.sub("<NUM>", ln) for ln in non_empty})
    dup_ratio = ((line_count - unique_count) / line_count) if line_count > 0 else 0.0

    result["raw_line_count"] = len(raw_lines)
    result["line_count"] = line_count
    result["unique_line_count"] = unique_count
    result["skeleton_count"] = skeleton_count
    result["duplicate_ratio"] = round(dup_ratio, 6)

    if line_count < min_lines:
        errors.append(
            f"Non-empty line count {line_count} is below minimum required {min_lines}."
        )
    if dup_ratio > max_duplicate_ratio:
        errors.append(
            f"Duplicate line ratio {dup_ratio:.6f} exceeds maximum allowed {max_duplicate_ratio:.6f}."
        )
    if skeleton_count < min_skeletons:
        errors.append(
            f"Structural skeleton diversity {skeleton_count} is below minimum required {min_skeletons} (monotonic-ID clone fixture rejected)."
        )

    result["passed"] = len(errors) == 0
    return result


_COUNTEREXAMPLE_META_RE = re.compile(
    r"\b(?:avoid\s+writing|never\s+write|do\s+not\s+write|don't\s+write|forbid(?:s|den)?\s+writing|style\s+guide\s+note)\b",
    re.IGNORECASE,
)
_SPACED_DOUBLE_HYPHEN_RE = re.compile(r"(?:^|(?<=\s))--(?=\s|$)")
_SPACED_EN_DASH_RE = re.compile(r"(?:^|(?<=\s))\u2013(?=\s|$)")
_MD_TABLE_SEP_LINE_RE = re.compile(r"^\s*\|?(?:\s*:?-{2,}:?\s*\|)+\s*:?-{2,}:?\s*\|?\s*$")


def _strip_quotes_and_inline_code(line: str) -> str:
    cleaned = INLINE_CODE_RE.sub(" ", line)
    cleaned = MD_LINK_TARGET_RE.sub("] ", cleaned)
    cleaned = BARE_URL_RE.sub(" ", cleaned)
    is_heading = bool( re.match(r"^\s*#{1,6}\s", line) )
    has_html_tag = bool( re.search(r"<[A-Za-z][^>]*>", line) )
    if (not is_heading) and (not has_html_tag) and _COUNTEREXAMPLE_META_RE.search(cleaned):
        cleaned = _DOUBLE_QUOTE_SHORT_RE.sub(" ", cleaned)
        cleaned = _CURLY_DOUBLE_QUOTE_SHORT_RE.sub(" ", cleaned)
        cleaned = _CURLY_SINGLE_QUOTE_SHORT_RE.sub(" ", cleaned)
        cleaned = _WORD_INTERNAL_APOS_RE.sub(_APOSTROPHE_SENTINEL, cleaned)
        cleaned = _LEADING_CONTRACTION_APOS_RE.sub(_APOSTROPHE_SENTINEL, cleaned)
        cleaned = _SINGLE_QUOTE_SHORT_RE.sub(" ", cleaned)
        cleaned = cleaned.replace(_APOSTROPHE_SENTINEL, "'")
        return cleaned.replace("\u2019", "'")
    cleaned = _WORD_INTERNAL_APOS_RE.sub(_APOSTROPHE_SENTINEL, cleaned)
    cleaned = _LEADING_CONTRACTION_APOS_RE.sub(_APOSTROPHE_SENTINEL, cleaned)
    cleaned = re.sub(r'[\u201c\u201d"]', " ", cleaned)
    cleaned = re.sub(r"(?<!\w)['\u2018\u2019]|['\u2018\u2019](?!\w)", " ", cleaned)
    cleaned = cleaned.replace(_APOSTROPHE_SENTINEL, "'")
    return cleaned.replace("\u2019", "'")


BINARY_EXTENSIONS = frozenset(
    {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf", ".zip", ".gz", ".tar", ".exe", ".dll", ".so", ".dylib", ".pyc", ".woff", ".woff2"}
)


def _collect_scannable_files(target: Path) -> list[Path]:
    if target.is_file():
        return [target]
    files: list[Path] = []
    for root, dirs, filenames in os.walk(target):
        dirs[:] = sorted(d for d in dirs if d not in IGNORED_DIRS)
        for fname in sorted(filenames):
            candidate = Path(root) / fname
            if candidate.suffix.lower() not in BINARY_EXTENSIONS:
                files.append(candidate)
    return files


def audit_check_prose(
    target: Path,
    forbid_terms: Sequence[str] = (),
    allow_code_emdash: bool = False,
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    errors: list[str] = []
    violations: list[dict[str, Any]] = []
    result: dict[str, Any] = {
        "command": "check-prose",
        "target": str(target),
        "files_checked": 0,
        "violations": violations,
        "passed": False,
        "errors": errors,
    }

    if not target.exists():
        errors.append(f"Target path does not exist: {target}")
        _record_gate_receipt(receipt_dir, gate="check-prose", target_path=target, passed=False)
        return result

    files = _collect_scannable_files(target)
    result["files_checked"] = len(files)
    active_forbid = [t for t in forbid_terms if t]

    for file_path in files:
        is_prose_doc = target.is_file() or file_path.suffix.lower() in PROSE_EXTENSIONS
        is_unit_test_module = not is_prose_doc and (
            file_path.name.startswith("test_") or file_path.name.endswith("_test.py")
        )
        lines = file_path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
        in_fence = False
        fence_char = ""
        fence_len = 0
        prev_unquoted = ""

        for line_no, line in enumerate(lines, start=1):
            is_fence_delimiter = False
            if is_prose_doc:
                if not in_fence:
                    m_open = FENCE_OPEN_RE.match(line)
                    if m_open and m_open.group(1) not in line[m_open.end() :]:
                        in_fence = True
                        fence_char = m_open.group(1)[0]
                        fence_len = len(m_open.group(1))
                        is_fence_delimiter = True
                else:
                    close_re = re.compile(
                        rf"^[ \t]{{0,6}}{re.escape(fence_char)}{{{fence_len},}}[ \t]*$"
                    )
                    if close_re.match(line):
                        in_fence = False
                        fence_char = ""
                        fence_len = 0
                        is_fence_delimiter = True

            in_code_region = in_fence or is_fence_delimiter

            if is_prose_doc and "\u2014" in line and (not allow_code_emdash or not in_code_region):
                msg = f"{file_path}:{line_no}: em-dash (U+2014) is forbidden."
                errors.append(msg)
                violations.append({"file": str(file_path), "line": line_no, "rule": "em_dash"})

            if not is_unit_test_module and LOCAL_USER_PATH_RE.search(line):
                msg = f"{file_path}:{line_no}: local machine user path leak detected."
                errors.append(msg)
                violations.append({"file": str(file_path), "line": line_no, "rule": "local_path"})

            lower_line = line.lower()
            for term in active_forbid:
                if term.lower() in lower_line:
                    msg = f"{file_path}:{line_no}: forbidden term {term!r} detected."
                    errors.append(msg)
                    violations.append(
                        {"file": str(file_path), "line": line_no, "rule": "forbidden_term", "term": term}
                    )

            if is_prose_doc and not in_code_region:
                no_code_line = INLINE_CODE_RE.sub(" ", line)
                no_code_line = re.sub(r"<!--.*?-->", " ", no_code_line)
                no_code_line = MD_LINK_TARGET_RE.sub("] ", no_code_line)
                no_code_line = BARE_URL_RE.sub(" ", no_code_line)
                if not _MD_TABLE_SEP_LINE_RE.match(line):
                    if _SPACED_DOUBLE_HYPHEN_RE.search(no_code_line):
                        msg = f"{file_path}:{line_no}: space-flanked ASCII double-hyphen (' -- ') is forbidden in prose."
                        errors.append(msg)
                        violations.append({"file": str(file_path), "line": line_no, "rule": "spaced_double_hyphen"})
                    if _SPACED_EN_DASH_RE.search(no_code_line):
                        msg = f"{file_path}:{line_no}: space-flanked en-dash (U+2013) is forbidden in prose."
                        errors.append(msg)
                        violations.append({"file": str(file_path), "line": line_no, "rule": "spaced_en_dash"})

                unquoted = _strip_quotes_and_inline_code(line).strip()
                for slop_match in SLOP_WORD_RE.finditer(unquoted):
                    word = slop_match.group(0)
                    msg = f"{file_path}:{line_no}: banned AI-slop word {word!r}."
                    errors.append(msg)
                    violations.append(
                        {"file": str(file_path), "line": line_no, "rule": "ai_slop_word", "word": word}
                    )

                window = (
                    f"{prev_unquoted} {unquoted}".strip()
                    if prev_unquoted and unquoted
                    else unquoted
                )
                mid_clause_continuation = (
                    bool(prev_unquoted)
                    and bool(unquoted)
                    and prev_unquoted[-1] not in ".!?;:"
                    and not prev_unquoted.lstrip().startswith("#")
                    and not LIST_OR_HEADING_PREFIX_RE.match(line)
                )
                for rule_name, pattern in NEGATIVE_PARALLELISM_PATTERNS:
                    if rule_name == "less_x_more_y" and mid_clause_continuation:
                        matched = not pattern.search(prev_unquoted) and bool(pattern.search(window))
                    else:
                        matched = bool(pattern.search(unquoted)) or (
                            bool(prev_unquoted)
                            and bool(unquoted)
                            and not pattern.search(prev_unquoted)
                            and bool(pattern.search(window))
                        )
                    if matched:
                        msg = f"{file_path}:{line_no}: negative parallelism / reframe tic ({rule_name})."
                        errors.append(msg)
                        violations.append(
                            {"file": str(file_path), "line": line_no, "rule": rule_name}
                        )
                prev_unquoted = unquoted if unquoted else ""
            else:
                prev_unquoted = ""

    result["passed"] = len(errors) == 0
    _record_gate_receipt(receipt_dir, gate="check-prose", target_path=target, passed=result["passed"])
    return result


MEGA_COOK_BANNER_LINES = (
    "# Initializing ZERG MEGA COOK Mode.",
    "## `Status : ENABLED`",
    "# \U0001f479\U0001f479\U0001f479",
)
MEGA_COOK_BANNER = "\n\n".join(MEGA_COOK_BANNER_LINES)
MEGA_COOK_BANNER_EXACT_RE = re.compile(
    r"^\ufeff?(?:[ \t]*\r?\n)*"
    r"[ \t]*# Initializing ZERG MEGA COOK Mode\.[ \t]*\r?\n"
    r"[ \t]*\r?\n"
    r"## `Status : ENABLED`[ \t]*\r?\n"
    r"[ \t]*\r?\n"
    r"# \U0001f479\U0001f479\U0001f479[ \t]*(?:\r?\n|$)"
)


def _looks_like_file_path(text: str) -> bool:
    if "\n" in text or "\r" in text:
        return False
    if "`" in text or "://" in text or MD_LINK_RE.search(text):
        return False
    s = text.strip()
    if not s:
        return False
    lower_s = s.lower()
    if lower_s.endswith(BANNER_PATH_EXTENSIONS):
        body = s[2:] if len(s) >= 2 and s[1] == ":" else s
        if not any(ch in body for ch in ":;!?\"'<>|*"):
            return True
    if "\\" in s:
        return True
    if EXPLICIT_PATH_PREFIX_RE.match(s):
        return True
    if "/" in s:
        if PROSE_SLASH_TOKEN_RE.search(s):
            return False
        if not any(ch.isspace() for ch in s):
            return True
        if not any(ch in s for ch in ":;!?\"'<>|*,"):
            parts = [seg.strip() for seg in s.split("/")]
            if all(parts) and all(seg.count(" ") <= 1 for seg in parts):
                return True
    return False


def _strip_for_prose_case(text: str) -> tuple[str, bool]:
    raw_lines = text.splitlines()
    closed_ranges: list[tuple[int, int]] = []
    unclosed_fence = False
    idx = 0
    while idx < len(raw_lines):
        line = raw_lines[idx]
        m_open = FENCE_OPEN_RE.match(line)
        if m_open and m_open.group(1) not in line[m_open.end() :]:
            fence_char = m_open.group(1)[0]
            fence_len = len(m_open.group(1))
            close_re = re.compile(
                rf"^[ \t]{{0,6}}{re.escape(fence_char)}{{{fence_len},}}[ \t]*$"
            )
            close_idx = None
            for j in range(idx + 1, len(raw_lines)):
                if close_re.match(raw_lines[j]):
                    close_idx = j
                    break
            if close_idx is not None:
                closed_ranges.append((idx, close_idx))
                idx = close_idx + 1
                continue
            unclosed_fence = True
        idx += 1

    skip_indices = {k for start, end in closed_ranges for k in range(start, end + 1)}
    out_lines = [ln for i, ln in enumerate(raw_lines) if i not in skip_indices]

    cleaned = "\n".join(out_lines)
    cleaned = INLINE_CODE_RE.sub(" ", cleaned)

    def _replace_md_link(match: re.Match[str]) -> str:
        label = match.group(1).strip()
        if not label or FILENAME_LABEL_RE.match(label):
            return " "
        return f"[{label}]"

    cleaned = MD_LINK_RE.sub(_replace_md_link, cleaned)
    cleaned = BARE_URL_RE.sub(" ", cleaned)
    return cleaned, unclosed_fence


def audit_check_banner(
    text_or_file: str,
    optional_banner: bool = False,
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    errors: list[str] = []
    require_banner = False
    is_file = False
    if "\n" not in text_or_file and "\r" not in text_or_file:
        try:
            candidate = Path(text_or_file)
            is_file = candidate.is_file()
        except (OSError, ValueError):
            is_file = False

        if not is_file and _looks_like_file_path(text_or_file):
            _record_gate_receipt(
                receipt_dir,
                gate="check-banner",
                target_path=Path(text_or_file),
                passed=False,
            )
            return {
                "command": "check-banner",
                "source_type": "file",
                "banner_present": False,
                "require_banner": require_banner,
                "uppercase_chars": 0,
                "lowercase_chars": 0,
                "uppercase_ratio": 0.0,
                "passed": False,
                "errors": [f"Target file does not exist on disk: {text_or_file}"],
            }

    raw_source_text = (
        Path(text_or_file).read_bytes().decode("utf-8", errors="replace")
        if is_file
        else text_or_file
    )
    zero_width_set = frozenset({"​", "‌", "‍", "⁠", "﻿"})
    visible_non_zw = "".join(
        ch for ch in raw_source_text if (not ch.isspace()) and (ch not in zero_width_set)
    )
    source_text = raw_source_text[1:] if raw_source_text.startswith("﻿") else raw_source_text
    if not visible_non_zw:
        errors.append(
            "[EMPTY_OR_ZERO_WIDTH_MESSAGE] Coordinator message must contain non-empty normal-case body prose "
            "(empty, whitespace-only, or U+200B/U+FEFF-only messages are forbidden)."
        )
    banner_match = MEGA_COOK_BANNER_EXACT_RE.match(source_text)
    banner_present = banner_match is not None
    deprecated_hdr_re = re.compile(
        r"^[ \t]*#{1,3}[ \t]*(?:Initializing ZERG MEGA COOK Mode\.?|`?Status[ \t]*:[ \t]*ENABLED`?|\U0001f479{3})[ \t]*$",
        re.IGNORECASE,
    )
    fence_char = ""
    fence_len = 0
    has_unfenced_banner_heading = False
    for raw_ln in source_text.splitlines():
        if not fence_char:
            m_open = FENCE_OPEN_RE.match(raw_ln)
            if m_open and m_open.group(1) not in raw_ln[m_open.end() :]:
                fence_char = m_open.group(1)[0]
                fence_len = len(m_open.group(1))
                continue
            if deprecated_hdr_re.match(raw_ln):
                has_unfenced_banner_heading = True
                break
        elif re.match(rf"^[ \t]{{0,6}}{re.escape(fence_char)}{{{fence_len},}}[ \t]*$", raw_ln):
            fence_char = ""
            fence_len = 0

    if banner_present or has_unfenced_banner_heading:
        errors.append(
            "[DEPRECATED_KICKOFF_BANNER] Startup banner '# Initializing ZERG MEGA COOK Mode.' is deprecated and forbidden; start directly in normal-case prose."
        )

    body_text = source_text[banner_match.end() :] if banner_match is not None else source_text
    stripped, unclosed_fence = _strip_for_prose_case(body_text)
    if unclosed_fence:
        errors.append("Unclosed fenced code block detected in coordinator message.")

    upper_count = sum(1 for ch in stripped if ch.isupper())
    lower_count = sum(1 for ch in stripped if ch.islower())
    total_alpha = upper_count + lower_count

    if not optional_banner and total_alpha == 0 and visible_non_zw:
        errors.append(
            "[EMPTY_OR_ZERO_WIDTH_MESSAGE] Coordinator message must contain non-empty normal-case body prose."
        )

    if total_alpha >= 6 and lower_count == 0:
        errors.append(
            "All-caps coordinator prose is forbidden; write chat prose in normal case."
        )

    uppercase_ratio = round(upper_count / total_alpha, 6) if total_alpha > 0 else 0.0
    if total_alpha >= 20 and uppercase_ratio > 0.45:
        errors.append(
            f"[EXCESSIVE_UPPERCASE_SHOUTING] Coordinator prose uppercase_ratio={uppercase_ratio:.4f} exceeds 0.45 across {total_alpha} alpha chars; write chat prose in normal case."
        )

    passed = len(errors) == 0
    if is_file:
        _record_gate_receipt(receipt_dir, gate="check-banner", target_path=Path(text_or_file), passed=passed)
    else:
        _record_gate_receipt(receipt_dir, gate="check-banner", target_path="<inline>", passed=passed, inline_text=text_or_file)

    return {
        "command": "check-banner",
        "source_type": "file" if is_file else "text",
        "banner_present": banner_present,
        "require_banner": require_banner,
        "uppercase_chars": upper_count,
        "lowercase_chars": lower_count,
        "uppercase_ratio": uppercase_ratio,
        "passed": passed,
        "errors": errors,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cook_audit.py",
        description="Deterministic audit and stop-gate CLI for relentless-goal.",
    )
    parser.add_argument("--json", dest="json_top", action="store_true", help="Emit structured JSON report to stdout.")
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    p_gate = subparsers.add_parser("stop-gate", help="Validate canonical goal.json stop gate.")
    p_gate.add_argument("goal_path", type=Path, help="Path to goal.json checkpoint.")
    p_gate.add_argument("--require-complete", action="store_true")
    p_gate.add_argument("--require-deep-optimize", action="store_true")
    p_gate.add_argument("--require-cook-mode", action="store_true")
    p_gate.add_argument("--require-exhaustion", action="store_true")
    p_gate.add_argument("--require-monotonic-scores", action="store_true")
    p_gate.add_argument("--require-receipts", action="store_true")
    p_gate.add_argument("--check-evidence-paths", action="store_true")
    p_gate.add_argument("--require-consecutive-clean-passes", type=int, default=0)
    p_gate.add_argument("--require-thermo-l5", action="store_true")
    p_gate.add_argument("--fast", dest="fast_mode", action="store_true")
    p_gate.add_argument("--baseline-goal", "--prev-goal", dest="baseline_goal", type=Path, default=None)
    p_gate.add_argument("--receipt-dir", type=Path, default=None)
    p_gate.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_fix = subparsers.add_parser("fixture-integrity", help="Audit benchmark fixture line count and duplicate ratio.")
    p_fix.add_argument("file_path", type=Path)
    p_fix.add_argument("--max-duplicate-ratio", type=float, default=0.20)
    p_fix.add_argument("--min-lines", type=int, default=200)
    p_fix.add_argument("--min-skeletons", type=int, default=1)
    p_fix.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_prose = subparsers.add_parser("check-prose", help="Audit outward-facing prose for AI slop and path leaks.")
    p_prose.add_argument("target", type=Path)
    p_prose.add_argument("--forbid", nargs="+", action="extend", default=[], metavar="TERM")
    p_prose.add_argument("--allow-code-emdash", action="store_true")
    p_prose.add_argument("--receipt-dir", type=Path, default=None)
    p_prose.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_banner = subparsers.add_parser("check-banner", help="Verify normal-case coordinator prose and ban deprecated banners.")
    p_banner.add_argument("text_or_file")
    p_banner.add_argument("--optional-banner", action="store_true")
    p_banner.add_argument("--receipt-dir", type=Path, default=None)
    p_banner.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_tpar = subparsers.add_parser("check-table-parity", help="Verify numerical and inequality parity between Markdown tables and JSON.")
    p_tpar.add_argument("markdown_path", type=Path)
    p_tpar.add_argument("metrics_json", type=Path)
    p_tpar.add_argument("--rel-tol", type=float, default=0.005)
    p_tpar.add_argument("--abs-tol", type=float, default=1e-9)
    p_tpar.add_argument("--receipt-dir", type=Path, default=None)
    p_tpar.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_vdel = subparsers.add_parser("verify-deliverable", help="Extract deliverable blocks into a clean-room directory and run isolated tests.")
    p_vdel.add_argument("deliverable_path", type=Path)
    p_vdel.add_argument("--seed-dir", type=Path, default=None)
    p_vdel.add_argument("--default-filename", type=str, default="solution.py")
    p_vdel.add_argument("--single-file-name", type=str, default=None)
    p_vdel.add_argument("--test-cmd", dest="test_cmd", action="append", default=[])
    p_vdel.add_argument("--timeout", type=float, default=30.0)
    p_vdel.add_argument("--require-files", nargs="*", default=[])
    p_vdel.add_argument("--require-file", dest="require_file", action="append", default=[])
    p_vdel.add_argument("--immutable-glob", dest="immutable_glob", action="append", default=[])
    p_vdel.add_argument("--immutable-harness-file", dest="immutable_harness_file", action="append", default=[])
    p_vdel.add_argument("--immutable-manifest", type=Path, default=None)
    p_vdel.add_argument("--receipt-dir", type=Path, default=None)
    p_vdel.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_rtab = subparsers.add_parser("render-table", help="Render a deterministic Markdown summary table from metrics.json.")
    p_rtab.add_argument("metrics_json", type=Path)
    p_rtab.add_argument("--notes-json", type=Path, default=None)
    p_rtab.add_argument("--precision", type=int, default=None)
    p_rtab.add_argument("--output", "-o", type=Path, default=None)
    p_rtab.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_con = subparsers.add_parser("check-contrast", help="Audit WCAG 2.1 contrast ratios across CSS/HTML foreground and background pairs.")
    p_con.add_argument("target_path", type=Path)
    p_con.add_argument("--min-ratio", type=float, default=4.5)
    p_con.add_argument("--receipt-dir", type=Path, default=None)
    p_con.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_cmd = subparsers.add_parser("check-command", help="Audit shell commands against sleep polling and multiline python -c scripts.")
    p_cmd.add_argument("command_text")
    p_cmd.add_argument("--max-inline-py-chars", type=int, default=480)
    p_cmd.add_argument("--max-inline-py-stmts", type=int, default=3)
    p_cmd.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_init = subparsers.add_parser("init-goal", help="Initialize a schema-valid goal.json checkpoint with sticky Cook Mode armed.")
    p_init.add_argument("goal_path", type=Path)
    p_init.add_argument("--id", required=True, dest="goal_id")
    p_init.add_argument("--objective", required=True)
    p_init.add_argument("--scope-mode", choices=["whole_project", "user_bounded"], default="whole_project")
    p_init.add_argument("--user-scope-boundary", default=None)
    p_init.add_argument("--context-mode", choices=["rich_context_provided", "zero_shot_grounded"], default="rich_context_provided")
    p_init.add_argument("--criterion", action="append", default=[])
    p_init.add_argument("--max-recursion-depth", type=int, default=2)
    p_init.add_argument("--allow-reset", action="store_true", default=False)
    p_init.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_close = subparsers.add_parser("close-goal", help="Reconcile active_operations=[], populate skeptic_pass & exhaustion_audit, and verify stop-gate.")
    p_close.add_argument("goal_path", type=Path)
    p_close.add_argument("--baseline", required=True)
    p_close.add_argument("--best", required=True)
    p_close.add_argument("--skeptic-model", default="gemini-4-carbon")
    p_close.add_argument("--skeptic-thought", default="high")
    p_close.add_argument("--skeptic-cmd", action="append", required=True)
    p_close.add_argument("--round-summary", action="append", required=True)
    p_close.add_argument("--evidence", action="append", default=[])
    p_close.add_argument("--stop-outcome", choices=["target_verified", "bounded_plateau", "optimal_under_assumptions"], default="target_verified")
    p_close.add_argument("--require-receipts", action="store_true")
    p_close.add_argument("--check-evidence-paths", action="store_true")
    p_close.add_argument("--require-monotonic-scores", action="store_true")
    p_close.add_argument("--receipt-dir", type=Path, default=None)
    p_close.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_mut = subparsers.add_parser("mutation-check", help="AST micro-mutation spot-checker with self-oracle baseline precheck.")
    p_mut.add_argument("target_path", type=Path)
    p_mut.add_argument("--test-cmd", dest="test_cmd", action="append", default=[], required=True)
    p_mut.add_argument("--seed-dir", type=Path, default=None)
    p_mut.add_argument("--max-mutants", type=int, default=25)
    p_mut.add_argument("--min-kill-ratio", type=float, default=0.80)
    p_mut.add_argument("--timeout", type=float, default=15.0)
    p_mut.add_argument("--jobs", type=int, default=1)
    p_mut.add_argument("--receipt-dir", type=Path, default=None)
    p_mut.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_hyg = subparsers.add_parser("code-hygiene", aliases=["silent-hazard"], help="AST and token detector for silent quality hazards in Python code.")
    p_hyg.add_argument("target", type=Path)
    p_hyg.add_argument("--include-tests", action="store_true")
    p_hyg.add_argument("--ignore-rule", action="append", default=[])
    p_hyg.add_argument("--no-fail-on-todo", action="store_true")
    p_hyg.add_argument("--receipt-dir", type=Path, default=None)
    p_hyg.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_ckpt = subparsers.add_parser("checkpoint-deliverable", help="Verify staging deliverable and atomically promote to target path.")
    p_ckpt.add_argument("staging_path", type=Path)
    p_ckpt.add_argument("--target", dest="final_path", type=Path, required=True)
    p_ckpt.add_argument("--immutable-manifest", type=Path, default=None)
    p_ckpt.add_argument("--receipt-dir", type=Path, default=None)
    p_ckpt.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_prb = subparsers.add_parser("verify-l5-probes", help="Enforce interrogate survival rule on L5 counterexample probes.")
    p_prb.add_argument("probes_path", type=Path)
    p_prb.add_argument("--prune-invalid", action="store_true")
    p_prb.add_argument("--baseline-dir", type=Path, default=None)
    p_prb.add_argument("--deliverable-dir", type=Path, default=None)
    p_prb.add_argument("--timeout", type=float, default=15.0)
    p_prb.add_argument("--output", "-o", type=Path, default=None)
    p_prb.add_argument("--receipt-dir", type=Path, default=None)
    p_prb.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_bld = subparsers.add_parser("blind-drafts", help="Strip role/model headers and deterministically shuffle drafts for synthesis_studio.")
    p_bld.add_argument("draft_paths", nargs="+", type=Path)
    p_bld.add_argument("-o", "--output-dir", dest="out_dir", type=Path, required=True)
    p_bld.add_argument("--seed", type=int, default=0)
    p_bld.add_argument("--receipt-dir", type=Path, default=None)
    p_bld.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    # Pass 8 v3.8 subcommands
    p_vnc = subparsers.add_parser("verify-notebook-claims", help="Verify clean-room metric provenance, OAT elasticities, crossover disclosures, and conservation laws.")
    p_vnc.add_argument("script_pos", nargs="?", type=Path, default=None)
    p_vnc.add_argument("expected_metrics_pos", nargs="?", type=Path, default=None)
    p_vnc.add_argument("--script", dest="script_opt", type=Path, default=None)
    p_vnc.add_argument("--expected-metrics", dest="expected_metrics_opt", type=Path, default=None)
    p_vnc.add_argument("--deliverable", type=Path, default=None)
    p_vnc.add_argument("--manifest", type=Path, default=None)
    p_vnc.add_argument("--prior-art-manifest", type=Path, default=None)
    p_vnc.add_argument("--perturb-pct", type=float, default=0.20)
    p_vnc.add_argument("--abs-tol", type=float, default=1e-9)
    p_vnc.add_argument("--rel-tol", type=float, default=0.0)
    p_vnc.add_argument("--high-elasticity-threshold", type=float, default=1.5)
    p_vnc.add_argument("--require-crossover-disclosure", dest="require_crossover_disclosure", action="store_true", default=True)
    p_vnc.add_argument("--no-require-crossover-disclosure", dest="require_crossover_disclosure", action="store_false")
    p_vnc.add_argument("--timeout", type=float, default=20.0)
    p_vnc.add_argument("--receipt-dir", type=Path, default=None)
    p_vnc.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_vp = subparsers.add_parser("verify-probe", help="Verify L5 probe baseline self-oracle and mutation/defect discrimination.")
    p_vp.add_argument("baseline_dir_pos", nargs="?", type=Path, default=None)
    p_vp.add_argument("--probe-cmd", "--cmd", dest="probe_cmd", action="append", default=[])
    p_vp.add_argument("--baseline-dir", dest="baseline_dir_opt", type=Path, default=None)
    p_vp.add_argument("--mutant-dir", type=Path, default=None)
    p_vp.add_argument("--auto-mutate", default=None)
    p_vp.add_argument("--max-mutants", type=int, default=3)
    p_vp.add_argument("--timeout", type=float, default=15.0)
    p_vp.add_argument("--receipt-out", type=Path, default=None)
    p_vp.add_argument("--receipt-dir", type=Path, default=None)
    p_vp.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_cb = subparsers.add_parser("check-benchmark", help="Vet benchmark trials, Mann-Whitney U, CV/jitter, limiter, and work parity.")
    p_cb.add_argument("bench_path", nargs="?", type=Path, default=None)
    p_cb.add_argument("--bench-json", dest="bench_json_opt", type=Path, default=None)
    p_cb.add_argument("--baseline-cmd", default=None)
    p_cb.add_argument("--candidate-cmd", default=None)
    p_cb.add_argument("--cwd", type=Path, default=None)
    p_cb.add_argument("--min-trials", type=int, default=5)
    p_cb.add_argument("--trials", type=int, default=5)
    p_cb.add_argument("--limiter", default=None)
    p_cb.add_argument("--theoretical-ceiling", type=float, default=None)
    p_cb.add_argument("--work-units", type=int, default=None)
    p_cb.add_argument("--timeout", type=float, default=30.0)
    p_cb.add_argument("--out", "-o", type=Path, default=None)
    p_cb.add_argument("--receipt-dir", type=Path, default=None)
    p_cb.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_dd = subparsers.add_parser("diff-discriminate", help="Run clean-room differential witness generation across candidate dirs.")
    p_dd.add_argument("candidates_pos", nargs="*", default=[])
    p_dd.add_argument("--candidates", dest="candidates_opt", nargs="+", default=[])
    p_dd.add_argument("--target-module", "--module", dest="target_module", required=True)
    p_dd.add_argument("--callables", nargs="*", default=None)
    p_dd.add_argument("--seed-inputs", type=Path, default=None)
    p_dd.add_argument("--seed", type=int, default=0)
    p_dd.add_argument("--max-trials", type=int, default=48)
    p_dd.add_argument("--timeout", type=float, default=15.0)
    p_dd.add_argument("--out", "-o", type=Path, default=None)
    p_dd.add_argument("--receipt-dir", type=Path, default=None)
    p_dd.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_tf = subparsers.add_parser("tournament-fuse", help="Fuse orthogonal AST hunks from inspiration candidates into primary with DRA ablation.")
    p_tf.add_argument("primary_pos", nargs="?", default=None)
    p_tf.add_argument("--primary", dest="primary_opt", default=None)
    p_tf.add_argument("--inspirations", "--inspiration", dest="inspirations", nargs="+", required=True)
    p_tf.add_argument("--target", "--fused-target", dest="fused_target", required=True)
    p_tf.add_argument("--test-cmd", default=None)
    p_tf.add_argument("--ablate-hunks", action="store_true")
    p_tf.add_argument("--out-manifest", type=Path, default=None)
    p_tf.add_argument("--out-fused", type=Path, default=None)
    p_tf.add_argument("--timeout", type=float, default=20.0)
    p_tf.add_argument("--receipt-dir", type=Path, default=None)
    p_tf.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_rs = subparsers.add_parser("recite-state", help="Emit a compact <=100-token state recitation block from goal.json.")
    p_rs.add_argument("goal_pos", nargs="?", type=Path, default=None)
    p_rs.add_argument("--goal", dest="goal_opt", type=Path, default=None)
    p_rs.add_argument("--max-tokens", type=int, default=100)
    p_rs.add_argument("--step-count", type=int, default=None)
    p_rs.add_argument("--out", "-o", type=Path, default=None)
    p_rs.add_argument("--receipt-dir", type=Path, default=None)
    p_rs.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_ld = subparsers.add_parser("log-decision", help="Append a validated decision row to decisions.tsv.")
    p_ld.add_argument("goal_or_dir", nargs="?", type=Path, default=Path("."))
    p_ld.add_argument("--goal", dest="goal_opt", type=Path, default=None)
    p_ld.add_argument("--phase", required=True)
    p_ld.add_argument("--decision", required=True)
    p_ld.add_argument("--rationale", required=True)
    p_ld.add_argument("--evidence-path", "--evidence", dest="evidence_path", required=True)
    p_ld.add_argument("--outcome", required=True)
    p_ld.add_argument("--timestamp-utc", default=None)
    p_ld.add_argument("--require-evidence-exists", action="store_true")
    p_ld.add_argument("--receipt-dir", type=Path, default=None)
    p_ld.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_vdom = check_visual_dom.register_check_visual_dom_subparser(subparsers)
    p_vdom.add_argument("--receipt-dir", type=Path, default=None)

    p_fp = subparsers.add_parser("check-formal-proof", help="Audit Lean 4, TLA+, and Rust/Kani formal proof files.")
    p_fp.add_argument("target_path", type=Path)
    p_fp.add_argument("--allow-axiom", dest="allowed_axioms", action="append", default=[])
    p_fp.add_argument("--allow-native-decide", action="store_true")
    p_fp.add_argument("--build-cmd", default=None)
    p_fp.add_argument("--timeout", type=float, default=30.0)
    p_fp.add_argument("--receipt-dir", type=Path, default=None)
    p_fp.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_mlq = subparsers.add_parser("check-ml-quant", help="Audit ML, signal-processing, and quantitative backtest code/metrics.")
    p_mlq.add_argument("target_path", type=Path)
    p_mlq.add_argument("--metrics-json", type=Path, default=None)
    p_mlq.add_argument("--require-friction", action="store_true")
    p_mlq.add_argument("--receipt-dir", type=Path, default=None)
    p_mlq.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_s3d = subparsers.add_parser("check-spatial-3d", help="Audit 3D JSON/Luau scenes for coplanar Z-fighting, unanchored parts, and dark PNG renders.")
    p_s3d.add_argument("target_path", nargs="?", default=None, type=Path)
    p_s3d.add_argument("--reference-image", dest="reference_images", action="append", default=[], type=Path)
    p_s3d.add_argument("--render-sheet", dest="render_sheets", action="append", default=[], type=Path)
    p_s3d.add_argument("--min-mean-y", type=float, default=55.0)
    p_s3d.add_argument("--coplanar-eps", type=float, default=0.005)
    p_s3d.add_argument("--min-overlap-area", type=float, default=0.01)
    p_s3d.add_argument("--opaque-max-transparency", type=float, default=0.95)
    p_s3d.add_argument("--receipt-dir", type=Path, default=None)
    p_s3d.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_kb = subparsers.add_parser("check-keybindings", aliases=["check-assets"], help="Audit unwired media assets, GLTF/GLB PBR materials, and duplicate input keybindings.")
    p_kb.add_argument("root_dir", nargs="?", default=Path("."), type=Path)
    p_kb.add_argument("--asset-dir", dest="asset_dirs", action="append", default=[])
    p_kb.add_argument("--src-dir", dest="src_dirs", action="append", default=[])
    p_kb.add_argument("--no-require-pbr", action="store_true")
    p_kb.add_argument("--receipt-dir", type=Path, default=None)
    p_kb.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_uv = subparsers.add_parser("check-uv-pdf", help="Audit UV texture resolution, flat untextured contact sheets, spatial manifests, and PDF margin bleed.")
    p_uv.add_argument("--texture", dest="textures", action="append", default=[])
    p_uv.add_argument("--contact-sheet", default=None)
    p_uv.add_argument("--spatial-manifest", default=None)
    p_uv.add_argument("--page-png", dest="page_pngs", action="append", default=[])
    p_uv.add_argument("--border-px", type=int, default=12)
    p_uv.add_argument("--receipt-dir", type=Path, default=None)
    p_uv.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_hp = subparsers.add_parser("host-preflight", help="Run host disk (min_disk_gb=12.0 worktree-vs-shared guidance), MAX_PATH, port, pstack, and license preflight.")
    p_hp.add_argument("workspace_dir", nargs="?", default=Path("."), type=Path)
    p_hp.add_argument("--min-disk-gb", type=float, default=12.0)
    p_hp.add_argument("--max-path-limit", type=int, default=248)
    p_hp.add_argument("--check-port", type=int, default=None)
    p_hp.add_argument("--fallback-port-range", type=int, nargs=2, default=[8766, 8799], metavar=("START", "END"))
    p_hp.add_argument("--candidate-path", dest="candidate_paths", action="append", default=[])
    p_hp.add_argument("--skill-root", dest="skill_roots", action="append", default=[])
    p_hp.add_argument("--repo-license", default="MIT")
    p_hp.add_argument("--staged-file", dest="staged_files", action="append", default=[])
    p_hp.add_argument("--free-disk-gb-override", type=float, default=None)
    p_hp.add_argument("--clean-stale-probes", action="store_true", default=False)
    p_hp.add_argument("--probe-temp-dir", default=None)
    p_hp.add_argument("--probe-connector", action="store_true", default=False)
    p_hp.add_argument("--connector-health-url", default=None)
    p_hp.add_argument("--receipt-dir", type=Path, default=None)
    p_hp.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_pp = subparsers.add_parser("preflight-port", help="Probe a TCP port in <100ms and select a deterministic fallback port if occupied.")
    p_pp.add_argument("port", type=int)
    p_pp.add_argument("--fallback-port-range", type=int, nargs=2, default=[8766, 8799], metavar=("START", "END"))
    p_pp.add_argument("--host", default="127.0.0.1")
    p_pp.add_argument("--timeout-s", type=float, default=0.02)
    p_pp.add_argument("--receipt-dir", type=Path, default=None)
    p_pp.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_ro = subparsers.add_parser("reconcile-ops", help="Reconcile goal.json active_operations against live threads and subagents.")
    p_ro.add_argument("goal_path", type=Path)
    p_ro.add_argument("--live-threads", default=None)
    p_ro.add_argument("--active-subagents", default=None)
    p_ro.add_argument("--fix-in-place", action="store_true")
    p_ro.add_argument("--baseline-goal", "--prev-goal", dest="baseline_goal", type=Path, default=None)
    p_ro.add_argument("--task-graph", type=Path, default=None)
    p_ro.add_argument("--wave", type=Path, default=None)
    p_ro.add_argument("--require-complete", action="store_true")
    p_ro.add_argument("--receipt-dir", type=Path, default=None)
    p_ro.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_ce = subparsers.add_parser("check-encoding", help="Audit files or text for ASCII control-byte corruption and empty/zero-width messages.")
    p_ce.add_argument("target")
    p_ce.add_argument("--check-empty-turn", action="store_true")
    p_ce.add_argument("--receipt-dir", type=Path, default=None)
    p_ce.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_cp = subparsers.add_parser("check-payload", help="Audit write_file/edit_file payload chunk size, turn write budget, key order, and fence strip hazards.")
    p_cp.add_argument("payload_or_transcript")
    p_cp.add_argument("--max-chunk-bytes", type=int, default=12288)
    p_cp.add_argument("--max-turn-write-bytes", type=int, default=49152)
    p_cp.add_argument("--receipt-dir", type=Path, default=None)
    p_cp.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_pi = subparsers.add_parser("check-patch-id", help="Verify pure-stdlib git patch-id parity between author and verifier diffs.")
    p_pi.add_argument("author_patch")
    p_pi.add_argument("verifier_patch")
    p_pi.add_argument("--receipt-dir", type=Path, default=None)
    p_pi.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    p_ca = subparsers.add_parser("check-anchors", help="Audit Source read at <sha>, file:symbol#L-L anchors, and .statements hash freeze.")
    p_ca.add_argument("spec_path")
    p_ca.add_argument("repo_root", nargs="?", default=Path("."), type=Path)
    p_ca.add_argument("--repo-root", dest="repo_root_opt", type=Path, default=None)
    p_ca.add_argument("--statements", dest="statements_path", type=Path, default=None)
    p_ca.add_argument("--check-git-head", action="store_true")
    p_ca.add_argument("--require-anchors", action="store_true")
    p_ca.add_argument("--receipt-dir", type=Path, default=None)
    p_ca.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    settle_guard.register_settle_subparsers(subparsers, for_cook_audit=True)
    backlog_guard.register_backlog_subparsers(subparsers, for_cook_audit=True)
    p_l0c = subparsers.add_parser('l0-plan', help='Evaluate >=1%% L0 prior-art research gate and local-only skill/MCP matcher.')
    p_l0c.add_argument('plan_path', nargs='?', type=Path, default=None, help='Goal or plan JSON path.')
    p_l0c.add_argument('--repo', type=Path, default=None, help='Repo root for resolving prior_art_refs.')
    p_l0c.add_argument('--refs', nargs='*', default=None, help='Optional prior_art_refs to record on plan_path.')
    p_l0c.add_argument('--query', nargs='*', default=None, help='Optional research queries performed.')
    p_l0c.add_argument('--required', action='store_true', default=False, help='Force research_benefit_pct >= 1.')
    p_l0c.add_argument('--no-research-rationale', default=None, help='Explicit self-contained local rationale.')
    p_l0c.add_argument('--skills-dir', type=Path, default=None)
    p_l0c.add_argument('--mcp-dir', type=Path, default=None)
    p_l0c.add_argument('--task', default=None)
    p_l0c.add_argument('--receipt-dir', type=Path, default=None)
    p_l0c.add_argument('--json', dest='json_sub', action='store_true', help=argparse.SUPPRESS)

    p_mc = subparsers.add_parser("check-marker-comments", help="Verify protected marker comments (Source read at <sha>, ponytail:) are preserved across edits.")
    p_mc.add_argument("before_source")
    p_mc.add_argument("after_source")
    p_mc.add_argument("--receipt-dir", type=Path, default=None)
    p_mc.add_argument("--json", dest="json_sub", action="store_true", help=argparse.SUPPRESS)

    thermo_l5_audit.register_thermo_subparsers(subparsers, for_cook_audit=True)

    return parser


def _normalize_metric_key(key: str) -> str:
    return key.replace("|", "/").replace("`", "").strip()


_INEQ_OP_RE = re.compile(r"(<=|>=|<|>)\s*[-+]?\d")
_EXACT_INEQ_OPS = frozenset({"<", "<=", ">", ">="})


def _normalize_ineq_text(text: str) -> str:
    return (
        text.replace("\\<", "<")
        .replace("\\>", ">")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("\u2264", "<=")
        .replace("\u2265", ">=")
        .replace("`", "")
    )


def _extract_inequality_op(text: str) -> str | None:
    norm = _normalize_ineq_text(text).strip()
    if norm in _EXACT_INEQ_OPS:
        return norm
    m = _INEQ_OP_RE.search(norm)
    return m.group(1) if m else None


def audit_check_table_parity(
    markdown_path: Path,
    metrics_json_path: Path,
    rel_tol: float = 0.005,
    abs_tol: float = 1e-9,
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    errors: list[str] = []
    checked_keys: list[str] = []
    result: dict[str, Any] = {
        "command": "check-table-parity",
        "markdown_file": str(markdown_path),
        "metrics_file": str(metrics_json_path),
        "rel_tol": rel_tol,
        "abs_tol": abs_tol,
        "checked_count": 0,
        "passed": False,
        "errors": errors,
    }
    if not markdown_path.is_file():
        errors.append(f"Markdown file not found: {markdown_path}")
        _record_gate_receipt(receipt_dir, gate="check-table-parity", target_path=markdown_path, passed=False, seed_path=metrics_json_path)
        return result
    if not metrics_json_path.is_file():
        errors.append(f"Metrics JSON file not found: {metrics_json_path}")
        _record_gate_receipt(receipt_dir, gate="check-table-parity", target_path=markdown_path, passed=False, seed_path=metrics_json_path)
        return result
    try:
        raw_metrics = json.loads(
            metrics_json_path.read_text(encoding="utf-8-sig"),
            parse_constant=_reject_nonstandard_json_constant,
        )
    except (OSError, ValueError) as exc:
        errors.append(f"Invalid JSON in {metrics_json_path}: {exc}")
        _record_gate_receipt(receipt_dir, gate="check-table-parity", target_path=markdown_path, passed=False, seed_path=metrics_json_path)
        return result
    if not isinstance(raw_metrics, dict):
        errors.append("Metrics JSON root must be an object mapping metric names to numbers.")
        _record_gate_receipt(receipt_dir, gate="check-table-parity", target_path=markdown_path, passed=False, seed_path=metrics_json_path)
        return result

    md_text = markdown_path.read_text(encoding="utf-8", errors="replace")
    num_re = re.compile(r"(?<![A-Za-z0-9_])[-+]?\d+(?:,\d{3})*(?:\.\d+)?(?:[eE][-+]?\d+)?")
    sep_cell_re = re.compile(r"^:?-{2,}:?$")
    table_rows: list[list[str]] = []
    in_fence = False
    for ln in md_text.splitlines():
        if FENCE_OPEN_RE.match(ln):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        s = ln.strip()
        if "|" not in s:
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if len(cells) < 2 or all(sep_cell_re.match(c) for c in cells if c):
            continue
        table_rows.append(cells)

    for key, val in raw_metrics.items():
        expected_op: str | None = None
        if isinstance(val, dict):
            for op_key in ("op", "operator", "comparison", "inequality", "direction"):
                op_raw = val.get(op_key)
                if isinstance(op_raw, str):
                    parsed_op = _extract_inequality_op(op_raw)
                    if parsed_op:
                        expected_op = parsed_op
                        break
            num_val = val.get("value", val.get("threshold"))
            if isinstance(num_val, str):
                if expected_op is None:
                    expected_op = _extract_inequality_op(num_val)
                m_num = num_re.search(_normalize_ineq_text(num_val))
                if m_num is None:
                    continue
                num_val = float(m_num.group(0).replace(",", ""))
            elif expected_op is None and isinstance(val.get("threshold"), str):
                expected_op = _extract_inequality_op(val["threshold"])
        elif isinstance(val, str):
            expected_op = _extract_inequality_op(val)
            m_num = num_re.search(_normalize_ineq_text(val))
            if m_num is None:
                continue
            num_val = float(m_num.group(0).replace(",", ""))
        else:
            num_val = val

        if isinstance(num_val, bool):
            errors.append(f"Metric {key!r} has boolean value {num_val!r} (booleans are not valid numeric metrics).")
            continue
        if not isinstance(num_val, (int, float)):
            continue
        if math.isnan(float(num_val)) or math.isinf(float(num_val)):
            errors.append(f"Metric {key!r} has non-finite value {num_val!r}.")
            continue
        expected = float(num_val)
        checked_keys.append(key)
        norm_key = _normalize_metric_key(key)
        cand_keys = list(dict.fromkeys(k for k in (key, norm_key) if k))
        matched_rows: list[tuple[list[str], int]] = []
        for ck in cand_keys:
            key_pat = re.compile(r"(?<![A-Za-z0-9_])" + re.escape(ck) + r"(?![A-Za-z0-9_])", re.IGNORECASE)
            for cells in table_rows:
                for idx, c in enumerate(cells):
                    c_unquoted = c.replace("`", "").strip()
                    if key_pat.search(c) or c_unquoted.lower() == ck.lower():
                        matched_rows.append((cells, idx))
                        break
            if matched_rows:
                break
        if not matched_rows:
            errors.append(f"[MISSING_TABLE_METRIC] No Markdown table row found for metric {key!r}.")
            continue
        cells, key_idx = matched_rows[0]
        other_cells = [c for idx, c in enumerate(cells) if idx != key_idx]
        value_cell: str | None = None
        cleaned_val_cell = ""
        cell_nums: list[float] = []
        cell_toks: list[str] = []
        for oc in other_cells:
            cleaned = INLINE_CODE_RE.sub(lambda m: m.group(2), oc)
            toks = [tok.replace(",", "") for tok in num_re.findall(cleaned)]
            parsed = [float(t) for t in toks]
            if parsed:
                value_cell = oc
                cleaned_val_cell = cleaned
                cell_nums = parsed
                cell_toks = toks
                break
        if value_cell is None or not cell_nums:
            errors.append(f"[MISSING_TABLE_VALUE] Row for {key!r} contains no numeric value cell.")
            continue
        cell_op = _extract_inequality_op(cleaned_val_cell)
        if expected_op is not None and cell_op is not None and cell_op != expected_op:
            errors.append(
                f"[INEQUALITY_DIRECTION_MISMATCH] Metric {key!r}: table cell inequality {cell_op!r} in {value_cell!r} != expected {expected_op!r}."
            )
        tol = max(abs_tol, rel_tol * abs(expected))
        primary = cell_nums[0]
        primary_tok = cell_toks[0]
        exact_precision_match = False
        if "e" not in primary_tok.lower():
            if "." in primary_tok:
                dec_places = len(primary_tok.split(".", 1)[1])
                if 0 <= dec_places <= 15 and f"{expected:.{dec_places}f}" == primary_tok:
                    exact_precision_match = True
            elif f"{expected:.0f}" == primary_tok:
                exact_precision_match = True
        if abs(primary - expected) > tol and not exact_precision_match:
            errors.append(
                f"[TABLE_PARITY_MISMATCH] Metric {key!r}: first numeric cell value {primary} != expected {expected} (tol={tol:g})."
            )
        elif len(cell_nums) > 1 and any(abs(x - expected) > tol for x in cell_nums[1:]):
            errors.append(
                f"[AMBIGUOUS_CELL_NUMBERS] Metric {key!r}: value cell {value_cell!r} mixes primary value {primary} with secondary number(s) {cell_nums[1:]}; move notes/counts to a separate column."
            )

    if not checked_keys:
        errors.append("Metrics JSON contained zero numeric entries to check.")
    result["checked_count"] = len(checked_keys)
    result["passed"] = len(errors) == 0
    _record_gate_receipt(receipt_dir, gate="check-table-parity", target_path=markdown_path, passed=result["passed"], seed_path=metrics_json_path)
    return result


def _format_metric_number(val: int | float, precision: int | None) -> str:
    if _is_strict_int(val):
        return str(val)
    fval = float(val)
    if precision is not None:
        return f"{fval:.{precision}f}"
    return repr(fval)


def audit_render_table(
    metrics_json_path: Path,
    notes_json_path: Path | None = None,
    precision: int | None = None,
    output_path: Path | None = None,
) -> dict[str, Any]:
    errors: list[str] = []
    result: dict[str, Any] = {
        "command": "render-table",
        "metrics_file": str(metrics_json_path),
        "notes_file": str(notes_json_path) if notes_json_path else None,
        "precision": precision,
        "output_file": str(output_path) if output_path else None,
        "row_count": 0,
        "markdown": "",
        "passed": False,
        "errors": errors,
    }
    if precision is not None and (isinstance(precision, bool) or precision < 0 or precision > 15):
        errors.append(f"Invalid --precision {precision!r}; must be an integer between 0 and 15.")
        return result
    if not metrics_json_path.is_file():
        errors.append(f"Metrics JSON file not found: {metrics_json_path}")
        return result
    try:
        raw_metrics = json.loads(
            metrics_json_path.read_text(encoding="utf-8-sig"),
            parse_constant=_reject_nonstandard_json_constant,
        )
    except Exception as exc:
        errors.append(f"Invalid JSON in {metrics_json_path}: {exc}")
        return result
    if not isinstance(raw_metrics, dict):
        errors.append("Metrics JSON root must be an object mapping metric names to numbers.")
        return result

    notes_map: dict[str, str] = {}
    if notes_json_path is not None:
        if not notes_json_path.is_file():
            errors.append(f"Notes JSON file not found: {notes_json_path}")
            return result
        try:
            raw_notes = json.loads(
                notes_json_path.read_text(encoding="utf-8-sig"),
                parse_constant=_reject_nonstandard_json_constant,
            )
        except Exception as exc:
            errors.append(f"Invalid JSON in {notes_json_path}: {exc}")
            return result
        if not isinstance(raw_notes, dict):
            errors.append("Notes JSON root must be an object mapping metric names to strings.")
            return result
        for k, v in raw_notes.items():
            if v is not None:
                notes_map[str(k)] = str(v).replace("|", "/").replace("\n", " ").strip()

    rows: list[tuple[str, str, str]] = []
    for key, val in raw_metrics.items():
        if not isinstance(key, str) or not key.strip():
            errors.append("Metric key must be a non-empty string.")
            continue
        note_str = notes_map.get(key, "")
        if isinstance(val, dict):
            if "value" not in val:
                errors.append(f"Nested metric {key!r} is missing required 'value' field.")
                continue
            num_val = val["value"]
            unit = str(val.get("unit", "")).strip() if val.get("unit") is not None else ""
            if not note_str and val.get("notes") is not None:
                note_str = str(val["notes"]).replace("|", "/").replace("\n", " ").strip()
        else:
            num_val = val
            unit = ""
        if isinstance(num_val, bool):
            errors.append(f"Metric {key!r} has boolean value {num_val!r} (booleans are not valid numeric metrics).")
            continue
        if not isinstance(num_val, (int, float)):
            errors.append(f"Metric {key!r} has non-numeric value {num_val!r}.")
            continue
        if math.isnan(float(num_val)) or math.isinf(float(num_val)):
            errors.append(f"Metric {key!r} has non-finite value {num_val!r}.")
            continue
        formatted_val = _format_metric_number(num_val, precision)
        if unit:
            unit_clean = re.sub(r"[-+]?\d+(?:,\d{3})*(?:\.\d+)?(?:[eE][-+]?\d+)?", "", unit).replace("|", "/").strip()
            if unit_clean:
                formatted_val = f"{formatted_val} {unit_clean}"
        clean_key = _normalize_metric_key(key)
        rows.append((f"`{clean_key}`", formatted_val, note_str))

    if not rows and not errors:
        errors.append("Metrics JSON contained zero numeric entries to render.")
    if errors:
        return result

    has_notes = any(bool(r[2]) for r in rows) or notes_json_path is not None
    lines: list[str] = []
    if has_notes:
        lines.append("| Metric | Value | Notes |")
        lines.append("| --- | --- | --- |")
        for k_cell, v_cell, n_cell in rows:
            lines.append(f"| {k_cell} | {v_cell} | {n_cell} |")
    else:
        lines.append("| Metric | Value |")
        lines.append("| --- | --- |")
        for k_cell, v_cell, _ in rows:
            lines.append(f"| {k_cell} | {v_cell} |")

    md_out = "\n".join(lines) + "\n"
    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(md_out, encoding="utf-8")

    result["row_count"] = len(rows)
    result["markdown"] = md_out
    result["passed"] = True
    return result


_HEX_COLOR_RE = re.compile(r"#([0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})(?![0-9a-fA-F])")
_RGB_FUNC_RE = re.compile(r"rgba?\(([^)]+)\)", re.IGNORECASE)
_HSL_FUNC_RE = re.compile(r"hsla?\(([^)]+)\)", re.IGNORECASE)
_CSS_VAR_DEF_RE = re.compile(r"(--[A-Za-z0-9_-]+)\s*:\s*([^;}{]+)")
_CSS_VAR_USE_RE = re.compile(r"var\(\s*(--[A-Za-z0-9_-]+)(?:\s*,\s*([^)]+))?\)")
_CSS_BLOCK_RE = re.compile(r"([^{}/]+?)\{([^{}]*)\}", re.DOTALL)
_STYLE_ATTR_RE = re.compile(r"style\s*=\s*(['\"])(.*?)\1", re.IGNORECASE | re.DOTALL)
_FG_PROP_RE = re.compile(r"(?<![A-Za-z0-9_-])(?:color|fill|text-color|--[A-Za-z0-9_-]*(?:text|fg|foreground)[A-Za-z0-9_-]*)\s*:\s*([^;}{]+)", re.IGNORECASE)
_BG_PROP_RE = re.compile(r"(?<![A-Za-z0-9_-])(?:background(?:-color)?|bg|--[A-Za-z0-9_-]*(?:bg|background|surface|card|panel)[A-Za-z0-9_-]*)\s*:\s*([^;}{]+)", re.IGNORECASE)
_STD_FG_PROP_RE = re.compile(r"(?<![A-Za-z0-9_-])(?:color|fill|text-color)\s*:\s*([^;}{]+)", re.IGNORECASE)
_STD_BG_PROP_RE = re.compile(r"(?<![A-Za-z0-9_-])(?:background(?:-color)?|bg)\s*:\s*([^;}{]+)", re.IGNORECASE)

_CSS_NAMED_COLORS: dict[str, tuple[int, int, int, float]] = {
    "transparent": (0, 0, 0, 0.0),
    "white": (255, 255, 255, 1.0),
    "black": (0, 0, 0, 1.0),
    "red": (255, 0, 0, 1.0),
    "green": (0, 128, 0, 1.0),
    "blue": (0, 0, 255, 1.0),
    "yellow": (255, 255, 0, 1.0),
    "cyan": (0, 255, 255, 1.0),
    "aqua": (0, 255, 255, 1.0),
    "magenta": (255, 0, 255, 1.0),
    "fuchsia": (255, 0, 255, 1.0),
    "gray": (128, 128, 128, 1.0),
    "grey": (128, 128, 128, 1.0),
    "darkgray": (169, 169, 169, 1.0),
    "darkgrey": (169, 169, 169, 1.0),
    "lightgray": (211, 211, 211, 1.0),
    "lightgrey": (211, 211, 211, 1.0),
    "dimgray": (105, 105, 105, 1.0),
    "dimgrey": (105, 105, 105, 1.0),
    "slategray": (112, 128, 144, 1.0),
    "slategrey": (112, 128, 144, 1.0),
    "silver": (192, 192, 192, 1.0),
    "maroon": (128, 0, 0, 1.0),
    "olive": (128, 128, 0, 1.0),
    "lime": (0, 255, 0, 1.0),
    "teal": (0, 128, 128, 1.0),
    "navy": (0, 0, 128, 1.0),
    "purple": (128, 0, 128, 1.0),
    "orange": (255, 165, 0, 1.0),
    "rebeccapurple": (102, 51, 153, 1.0),
    "whitesmoke": (245, 245, 245, 1.0),
    "aliceblue": (240, 248, 255, 1.0),
    "ivory": (255, 255, 240, 1.0),
    "snow": (255, 250, 250, 1.0),
    "ghostwhite": (248, 248, 255, 1.0),
    "linen": (250, 240, 230, 1.0),
    "beige": (245, 245, 220, 1.0),
    "coral": (255, 127, 80, 1.0),
    "crimson": (220, 20, 60, 1.0),
    "darkblue": (0, 0, 139, 1.0),
    "darkgreen": (0, 100, 0, 1.0),
    "darkred": (139, 0, 0, 1.0),
    "gold": (255, 215, 0, 1.0),
    "indigo": (75, 0, 130, 1.0),
    "khaki": (240, 230, 140, 1.0),
    "lavender": (230, 230, 250, 1.0),
    "midnightblue": (25, 25, 112, 1.0),
    "pink": (255, 192, 203, 1.0),
    "plum": (221, 160, 221, 1.0),
    "salmon": (250, 128, 114, 1.0),
    "skyblue": (135, 206, 235, 1.0),
    "tan": (210, 180, 140, 1.0),
    "tomato": (255, 99, 71, 1.0),
    "turquoise": (64, 224, 208, 1.0),
    "violet": (238, 130, 238, 1.0),
    "wheat": (245, 222, 179, 1.0),
}

RGBA = tuple[int, int, int, float]


def _parse_alpha_token(tok: str) -> float | None:
    s = tok.strip()
    try:
        if s.endswith("%"):
            return max(0.0, min(1.0, float(s[:-1]) / 100.0))
        return max(0.0, min(1.0, float(s)))
    except ValueError:
        return None


def _parse_hex_rgba(hex_token: str) -> RGBA | None:
    h = hex_token.lstrip("#")
    try:
        if len(h) == 3:
            return int(h[0] * 2, 16), int(h[1] * 2, 16), int(h[2] * 2, 16), 1.0
        if len(h) == 4:
            return int(h[0] * 2, 16), int(h[1] * 2, 16), int(h[2] * 2, 16), int(h[3] * 2, 16) / 255.0
        if len(h) == 6:
            return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), 1.0
        if len(h) == 8:
            return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), int(h[6:8], 16) / 255.0
    except ValueError:
        return None
    return None


def _parse_hex_rgb(hex_token: str) -> tuple[int, int, int] | None:
    rgba = _parse_hex_rgba(hex_token)
    return (rgba[0], rgba[1], rgba[2]) if rgba is not None else None


def _split_css_color_args(inner: str) -> tuple[list[str], str | None]:
    if "/" in inner:
        left, alpha_s = inner.split("/", 1)
        parts = [p for p in re.split(r"[\s,]+", left.strip()) if p]
        return parts, alpha_s.strip()
    if "," in inner:
        parts = [p.strip() for p in inner.split(",") if p.strip()]
    else:
        parts = [p for p in inner.strip().split() if p]
    if len(parts) == 4:
        return parts[:3], parts[3]
    return parts, None


def _parse_rgb_func(inner: str) -> RGBA | None:
    chans, alpha_tok = _split_css_color_args(inner)
    if len(chans) != 3:
        return None
    rgb_vals: list[int] = []
    for ch in chans:
        try:
            if ch.endswith("%"):
                v = round(max(0.0, min(100.0, float(ch[:-1]))) * 2.55)
            else:
                v = round(max(0.0, min(255.0, float(ch))))
            rgb_vals.append(int(v))
        except ValueError:
            return None
    alpha = 1.0
    if alpha_tok is not None:
        a_val = _parse_alpha_token(alpha_tok)
        if a_val is None:
            return None
        alpha = a_val
    return rgb_vals[0], rgb_vals[1], rgb_vals[2], alpha


def _parse_hsl_func(inner: str) -> RGBA | None:
    chans, alpha_tok = _split_css_color_args(inner)
    if len(chans) != 3:
        return None
    h_raw, s_raw, l_raw = chans[0].lower(), chans[1], chans[2]
    try:
        if h_raw.endswith("turn"):
            hue_deg = float(h_raw[:-4]) * 360.0
        elif h_raw.endswith("rad"):
            hue_deg = float(h_raw[:-3]) * (180.0 / math.pi)
        elif h_raw.endswith("grad"):
            hue_deg = float(h_raw[:-4]) * 0.9
        elif h_raw.endswith("deg"):
            hue_deg = float(h_raw[:-3])
        else:
            hue_deg = float(h_raw)
        if not s_raw.endswith("%") or not l_raw.endswith("%"):
            return None
        sat = max(0.0, min(1.0, float(s_raw[:-1]) / 100.0))
        lig = max(0.0, min(1.0, float(l_raw[:-1]) / 100.0))
    except ValueError:
        return None
    alpha = 1.0
    if alpha_tok is not None:
        a_val = _parse_alpha_token(alpha_tok)
        if a_val is None:
            return None
        alpha = a_val
    h_norm = (hue_deg % 360.0) / 360.0
    r_f, g_f, b_f = colorsys.hls_to_rgb(h_norm, lig, sat)
    return round(r_f * 255.0), round(g_f * 255.0), round(b_f * 255.0), alpha


def _resolve_css_rgba(expr: str, css_vars: dict[str, str]) -> RGBA | None:
    resolved = expr.strip()
    for _ in range(5):
        m_var = _CSS_VAR_USE_RE.search(resolved)
        if not m_var:
            break
        vname = m_var.group(1)
        fallback = (m_var.group(2) or "").strip()
        repl = css_vars.get(vname, fallback)
        resolved = resolved[: m_var.start()] + repl + resolved[m_var.end() :]
    cleaned = re.sub(r"!important\b", "", resolved, flags=re.IGNORECASE).strip()
    m_hex = _HEX_COLOR_RE.search(cleaned)
    if m_hex:
        return _parse_hex_rgba(m_hex.group(0))
    m_rgb = _RGB_FUNC_RE.search(cleaned)
    if m_rgb:
        return _parse_rgb_func(m_rgb.group(1))
    m_hsl = _HSL_FUNC_RE.search(cleaned)
    if m_hsl:
        return _parse_hsl_func(m_hsl.group(1))
    for tok in re.findall(r"[A-Za-z]+", cleaned):
        low_tok = tok.lower()
        if low_tok in _CSS_NAMED_COLORS:
            return _CSS_NAMED_COLORS[low_tok]
    return None


def _format_rgba(c: RGBA) -> str:
    if c[3] >= 1.0 - 1e-6:
        return f"#{c[0]:02x}{c[1]:02x}{c[2]:02x}"
    return f"rgba({c[0]}, {c[1]}, {c[2]}, {c[3]:.3f})"


def _composite_over(fg: RGBA, bg_rgb: tuple[float, float, float]) -> tuple[float, float, float]:
    a = max(0.0, min(1.0, fg[3]))
    return (
        a * fg[0] + (1.0 - a) * bg_rgb[0],
        a * fg[1] + (1.0 - a) * bg_rgb[1],
        a * fg[2] + (1.0 - a) * bg_rgb[2],
    )


def _srgb_relative_luminance(rgb: tuple[float, float, float] | tuple[int, int, int]) -> float:
    channels: list[float] = []
    for c in rgb:
        v = max(0.0, min(255.0, float(c))) / 255.0
        channels.append(v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def _wcag_rgba_contrast(
    fg: RGBA,
    bg: RGBA,
    backdrop_rgb: tuple[float, float, float] = (255.0, 255.0, 255.0),
) -> tuple[float, str, str]:
    eff_bg = _composite_over(bg, backdrop_rgb)
    eff_fg = _composite_over(fg, eff_bg)
    lum_fg = _srgb_relative_luminance(eff_fg)
    lum_bg = _srgb_relative_luminance(eff_bg)
    lighter = max(lum_fg, lum_bg)
    darker = min(lum_fg, lum_bg)
    fg_hex = f"#{round(eff_fg[0]):02x}{round(eff_fg[1]):02x}{round(eff_fg[2]):02x}"
    bg_hex = f"#{round(eff_bg[0]):02x}{round(eff_bg[1]):02x}{round(eff_bg[2]):02x}"
    return (lighter + 0.05) / (darker + 0.05), fg_hex, bg_hex


def _is_root_or_body_selector(selector: str) -> bool:
    parts = [p.strip().lower() for p in selector.split(",")]
    return any(p in (":root", "html", "body", "html body") for p in parts)


def audit_check_contrast(
    target_path: Path,
    min_ratio: float = 4.5,
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    errors: list[str] = []
    pairs: list[dict[str, Any]] = []
    result: dict[str, Any] = {
        "command": "check-contrast",
        "file": str(target_path),
        "min_ratio": min_ratio,
        "pairs_checked": 0,
        "min_observed_ratio": None,
        "pairs": pairs,
        "passed": False,
        "errors": errors,
    }
    if math.isnan(min_ratio) or math.isinf(min_ratio) or min_ratio < 1.0 or min_ratio > 21.0:
        errors.append(f"Invalid --min-ratio {min_ratio!r}; must be in [1.0, 21.0].")
        _record_gate_receipt(receipt_dir, gate="check-contrast", target_path=target_path, passed=False)
        return result
    if not target_path.is_file():
        errors.append(f"Target file not found: {target_path}")
        _record_gate_receipt(receipt_dir, gate="check-contrast", target_path=target_path, passed=False)
        return result

    raw_text = target_path.read_text(encoding="utf-8-sig", errors="replace")
    clean_text = re.sub(r"/\*.*?\*/", " ", raw_text, flags=re.DOTALL)

    css_vars: dict[str, str] = {}
    for m_var in _CSS_VAR_DEF_RE.finditer(clean_text):
        css_vars[m_var.group(1)] = m_var.group(2).strip()

    def _extract_block_fgs_bgs(
        body: str, local_vars: dict[str, str], allow_var_props: bool = True
    ) -> tuple[list[RGBA], list[RGBA]]:
        merged_vars = {**css_vars, **local_vars}
        std_fgs = [c for m in _STD_FG_PROP_RE.finditer(body) if (c := _resolve_css_rgba(m.group(1), merged_vars))]
        std_bgs = [c for m in _STD_BG_PROP_RE.finditer(body) if (c := _resolve_css_rgba(m.group(1), merged_vars))]
        all_fgs = std_fgs or ([c for m in _FG_PROP_RE.finditer(body) if (c := _resolve_css_rgba(m.group(1), merged_vars))] if allow_var_props else [])
        all_bgs = std_bgs or ([c for m in _BG_PROP_RE.finditer(body) if (c := _resolve_css_rgba(m.group(1), merged_vars))] if allow_var_props else [])
        return list(dict.fromkeys(all_fgs)), list(dict.fromkeys(all_bgs))

    parsed_rules: list[tuple[str, list[RGBA], list[RGBA], list[RGBA], list[RGBA], bool]] = []
    for m_blk in _CSS_BLOCK_RE.finditer(clean_text):
        selector = " ".join(m_blk.group(1).strip().split())[-80:] or "rule"
        body = m_blk.group(2)
        local_vars = {m.group(1): m.group(2).strip() for m in _CSS_VAR_DEF_RE.finditer(body)}
        fgs, bgs = _extract_block_fgs_bgs(body, local_vars, allow_var_props=True)
        std_fgs, std_bgs = _extract_block_fgs_bgs(body, local_vars, allow_var_props=False)
        parsed_rules.append((selector, fgs, bgs, std_fgs, std_bgs, False))

    for idx, m_style in enumerate(_STYLE_ATTR_RE.finditer(clean_text), 1):
        body = m_style.group(2)
        local_vars = {m.group(1): m.group(2).strip() for m in _CSS_VAR_DEF_RE.finditer(body)}
        fgs, bgs = _extract_block_fgs_bgs(body, local_vars, allow_var_props=True)
        std_fgs, std_bgs = _extract_block_fgs_bgs(body, local_vars, allow_var_props=False)
        parsed_rules.append((f"inline-style[{idx}]", fgs, bgs, std_fgs, std_bgs, True))

    inherited_bg: tuple[str, RGBA] | None = None
    inherited_fg: tuple[str, RGBA] | None = None
    for sel, fgs, bgs, std_fgs, std_bgs, _ in parsed_rules:
        if sel.strip().lower() in ("body", "html", "html, body", "body, html"):
            if std_bgs and inherited_bg is None:
                inherited_bg = (sel, std_bgs[0])
            if std_fgs and inherited_fg is None:
                inherited_fg = (sel, std_fgs[0])
    for sel, fgs, bgs, std_fgs, std_bgs, _ in parsed_rules:
        if _is_root_or_body_selector(sel):
            if bgs and inherited_bg is None:
                inherited_bg = (sel, bgs[0])
            if (std_fgs or fgs) and inherited_fg is None:
                inherited_fg = (sel, (std_fgs or fgs)[0])
    if inherited_bg is None:
        for sel, _, bgs, _, _, _ in parsed_rules:
            if bgs:
                inherited_bg = (sel, bgs[0])
                break
    if inherited_fg is None:
        for sel, fgs, _, std_fgs, _, _ in parsed_rules:
            cand_fgs = std_fgs if sel.strip() == ":root" else fgs
            if cand_fgs:
                inherited_fg = (sel, cand_fgs[0])
                break

    backdrop_rgb: tuple[float, float, float] = (255.0, 255.0, 255.0)
    if inherited_bg is not None:
        backdrop_rgb = _composite_over(inherited_bg[1], (255.0, 255.0, 255.0))

    def _record_pair(context: str, fg_c: RGBA, bg_c: RGBA) -> None:
        ratio, fg_eff_hex, bg_eff_hex = _wcag_rgba_contrast(fg_c, bg_c, backdrop_rgb=backdrop_rgb)
        ratio_rounded = round(ratio, 4)
        passed_pair = ratio + 1e-9 >= min_ratio
        entry = {
            "context": context,
            "foreground": fg_eff_hex if fg_c[3] >= 1.0 - 1e-6 else f"{_format_rgba(fg_c)} -> {fg_eff_hex}",
            "background": bg_eff_hex if bg_c[3] >= 1.0 - 1e-6 else f"{_format_rgba(bg_c)} -> {bg_eff_hex}",
            "ratio": ratio_rounded,
            "passed": passed_pair,
        }
        pairs.append(entry)
        if not passed_pair:
            errors.append(
                f"[LOW_CONTRAST] {context}: foreground {entry['foreground']} on background {entry['background']} has WCAG contrast ratio {ratio_rounded:.2f}:1 (< required {min_ratio}:1)."
            )

    for sel, fgs, bgs, std_fgs, std_bgs, _ in parsed_rules:
        if fgs and bgs:
            for fg in fgs:
                for bg in bgs:
                    _record_pair(sel, fg, bg)
        elif fgs and not bgs:
            eff_fgs = std_fgs if sel.strip() == ":root" else fgs
            if inherited_bg is not None:
                for fg in eff_fgs:
                    _record_pair(f"{sel} vs {inherited_bg[0]}", fg, inherited_bg[1])
        elif std_bgs and not fgs and sel.strip() != ":root":
            if inherited_fg is not None:
                for bg in std_bgs:
                    _record_pair(f"{inherited_fg[0]} on {sel}", inherited_fg[1], bg)

    if not pairs:
        all_colors: list[RGBA] = []
        for m_tok in re.finditer(r"#[0-9a-fA-F]{3,8}(?![0-9a-fA-F])|rgba?\([^)]+\)|hsla?\([^)]+\)", clean_text, re.I):
            c_val = _resolve_css_rgba(m_tok.group(0), css_vars)
            if c_val is not None and c_val not in all_colors:
                all_colors.append(c_val)
        if len(all_colors) >= 2:
            for i in range(len(all_colors) - 1):
                _record_pair(f"color-pair[{i + 1}]", all_colors[i], all_colors[i + 1])
        else:
            errors.append(f"No foreground/background hex color pairs found in {target_path}.")

    result["pairs_checked"] = len(pairs)
    if pairs:
        result["min_observed_ratio"] = min(p["ratio"] for p in pairs)
    result["passed"] = len(errors) == 0 and len(pairs) > 0
    _record_gate_receipt(receipt_dir, gate="check-contrast", target_path=target_path, passed=result["passed"])
    return result


_POLL_LOOP_RE = re.compile(
    r"\b(?:while|until|for)\b[^\n]{0,240}\b(?:sleep|Start-Sleep|timeout\s+/t)\b",
    re.IGNORECASE | re.DOTALL,
)
_STANDALONE_SLEEP_RE = re.compile(
    r"(?:^|[;|&()\r\n]\s*|\b(?:then|do|else)\s+)(?:/usr/bin/|/bin/)?"
    r"(?:sleep\s+\d+(?:\.\d+)?[smhd]?|Start-Sleep\b(?:\s+-[A-Za-z]+|\s+\d+)|timeout(?:\.exe)?\s+/t\s+\d+)\b",
    re.IGNORECASE,
)
_INLINE_PY_C_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bpython(?:3(?:\.\d+)?)?(?:\.exe)?\b[^\n;|&]*?\s-c\s+@\"(.*?)\"@", re.I | re.DOTALL),
    re.compile(r"\bpython(?:3(?:\.\d+)?)?(?:\.exe)?\b[^\n;|&]*?\s-c\s+@'(.*?)'@", re.I | re.DOTALL),
    re.compile(r'\bpython(?:3(?:\.\d+)?)?(?:\.exe)?\b[^\n;|&]*?\s-c\s+"((?:\\.|[^"\\])*)"', re.I | re.DOTALL),
    re.compile(r"\bpython(?:3(?:\.\d+)?)?(?:\.exe)?\b[^\n;|&]*?\s-c\s+'((?:\\.|[^'\\])*)'", re.I | re.DOTALL),
)


def _count_python_c_statements(py_body: str) -> int:
    unquoted = re.sub(r"(['\"])(?:\\\\.|(?!\1).)*\1", "''", py_body)
    semi_count = len([s.strip() for s in unquoted.split(";") if s.strip()])
    dedented = textwrap.dedent(py_body).strip()
    if not dedented:
        return 0
    for candidate_src in (dedented, dedented.replace('\\"', '"').replace("\\'", "'")):
        try:
            tree = ast.parse(candidate_src)
            ast_stmts = sum(1 for node in ast.walk(tree) if isinstance(node, ast.stmt))
            return max(semi_count, ast_stmts)
        except SyntaxError:
            continue
    line_stmts = len([ln.strip() for ln in dedented.splitlines() if ln.strip() and not ln.strip().startswith("#")])
    return max(semi_count, line_stmts)


def audit_check_command(
    command_text: str,
    max_inline_py_chars: int = 480,
    max_inline_py_stmts: int = 3,
) -> dict[str, Any]:
    errors: list[str] = []
    p_maybe = Path(command_text)
    raw = (
        p_maybe.read_text(encoding="utf-8-sig", errors="replace")
        if len(command_text) < 260 and p_maybe.exists() and p_maybe.is_file()
        else command_text
    )
    if _POLL_LOOP_RE.search(raw):
        errors.append(
            "[POLLING_LOOP_FORBIDDEN] Foreground while/until + sleep polling loop detected; "
            "yield the turn for reactive wakeups or use schedule / NotificationTimeoutSeconds."
        )
    else:
        masked_quotes = re.sub(r"(['\"])(?:\\\\.|(?!\1).)*\1", "''", raw)
        if _STANDALONE_SLEEP_RE.search(masked_quotes):
            errors.append(
                "[STANDALONE_SLEEP_POLLING] Standalone sleep / Start-Sleep timer detected; "
                "use schedule or NotificationTimeoutSeconds instead of shell sleep."
            )

    seen_spans: list[tuple[int, int]] = []
    for pat in _INLINE_PY_C_PATTERNS:
        for m_py in pat.finditer(raw):
            sp = m_py.span()
            if any(not (sp[1] <= s0 or sp[0] >= s1) for s0, s1 in seen_spans):
                continue
            seen_spans.append(sp)
            py_body = m_py.group(1)
            stmt_count = _count_python_c_statements(py_body)
            if len(py_body) > max_inline_py_chars or stmt_count > max_inline_py_stmts:
                errors.append(
                    f"[FRAGILE_INLINE_PYTHON_C] Inline python -c payload has {len(py_body)} chars and "
                    f"{stmt_count} AST statements (limits: <={max_inline_py_chars} chars, "
                    f"<={max_inline_py_stmts} statements); write a standalone scratch .py script instead."
                )
    raw_low_b = raw.replace("\\", "/").lower()
    if "emulatedantigravity/blocked" in raw_low_b and re.search(
        r"(?:^|[;|&\s])(?:cat|type|get-content|gc|more|less|head|tail)\b",
        raw_low_b,
    ):
        errors.append(
            "[RAW_BLOCKED_DUMP_READ] Direct shell read of raw EmulatedAntigravity/blocked/ dump is forbidden; inspect via a redacted Python regex script."
        )
    return {
        "command": "check-command",
        "passed": len(errors) == 0,
        "errors": errors,
    }


def audit_init_goal(
    goal_path: Path,
    goal_id: str,
    objective: str,
    scope_mode: str = "whole_project",
    user_scope_boundary: str | None = None,
    context_mode: str = "rich_context_provided",
    criteria_texts: Sequence[str] = (),
    max_recursion_depth: int = 2,
    allow_reset: bool = False,
) -> dict[str, Any]:
    if not _is_strict_int(max_recursion_depth) or max_recursion_depth < 2:
        return {
            "command": "init-goal",
            "file": str(goal_path),
            "passed": False,
            "errors": [
                f"Field 'cook_mode.max_recursion_depth' must be an integer >= 2 (got {max_recursion_depth!r})."
            ],
        }

    existing_goal: dict[str, Any] | None = None
    if goal_path.is_file() and not allow_reset:
        try:
            loaded_existing = json.loads(
                goal_path.read_text(encoding="utf-8-sig"),
                parse_constant=_reject_nonstandard_json_constant,
            )
        except (OSError, ValueError) as exc:
            return {
                "command": "init-goal",
                "file": str(goal_path),
                "passed": False,
                "errors": [
                    f"Existing goal file {goal_path} contains invalid JSON ({exc}); pass --allow-reset to overwrite."
                ],
            }
        if not isinstance(loaded_existing, dict):
            return {
                "command": "init-goal",
                "file": str(goal_path),
                "passed": False,
                "errors": [
                    f"Existing goal file {goal_path} root must be a JSON object; pass --allow-reset to overwrite."
                ],
            }
        existing_goal = loaded_existing

    explicit_crits = [c.strip() for c in criteria_texts if isinstance(c, str) and c.strip()]
    merged_criteria: list[dict[str, Any]] = []
    used_cids: set[str] = set()
    preserved_existing = False

    if existing_goal is not None:
        has_ledger = _has_backlog_state(existing_goal) or len(backlog_guard.extract_ledger_items(existing_goal)) > 0
        raw_ec = existing_goal.get("criteria")
        has_crit = isinstance(raw_ec, list) and len(raw_ec) > 0
        has_dirs = isinstance(existing_goal.get("user_directives"), list) and len(existing_goal.get("user_directives")) > 0
        if has_ledger or has_crit or has_dirs:
            preserved_existing = True
            if isinstance(raw_ec, list):
                for idx_c, ec in enumerate(raw_ec, 1):
                    if not isinstance(ec, dict):
                        continue
                    ec_copy = copy.deepcopy(ec)
                    cid_val = ec_copy.get("id")
                    cid_str = cid_val.strip() if isinstance(cid_val, str) and cid_val.strip() else f"C{idx_c}"
                    while cid_str in used_cids:
                        cid_str = f"{cid_str}_{idx_c}"
                    used_cids.add(cid_str)
                    ec_copy["id"] = cid_str
                    acc_val = ec_copy.get("acceptance")
                    if not isinstance(acc_val, str) or not acc_val.strip():
                        ec_copy["acceptance"] = f"Preserved criterion {cid_str}"
                    st_val = ec_copy.get("status")
                    if not isinstance(st_val, str) or st_val not in VALID_CRITERION_STATUSES:
                        st_val = "in_progress"
                    ev_val = ec_copy.get("evidence")
                    valid_ev = (
                        isinstance(ev_val, list)
                        and len(ev_val) > 0
                        and all(isinstance(x, (str, dict)) and _is_recorded(x) for x in ev_val)
                    )
                    if st_val == "proven" and not valid_ev:
                        st_val = "in_progress"
                    ec_copy["status"] = st_val
                    if not isinstance(ev_val, list):
                        ec_copy["evidence"] = []
                    merged_criteria.append(ec_copy)

    existing_acceptances = {str(c.get("acceptance", "")).strip() for c in merged_criteria}
    next_idx = 1
    target_new_crits = (
        explicit_crits
        if merged_criteria
        else (explicit_crits or ["Deliverable verified end-to-end with zero unresolved L5 defects"])
    )
    for txt in target_new_crits:
        if txt in existing_acceptances:
            continue
        while f"C{next_idx}" in used_cids:
            next_idx += 1
        new_cid = f"C{next_idx}"
        used_cids.add(new_cid)
        existing_acceptances.add(txt)
        merged_criteria.append({"id": new_cid, "acceptance": txt, "status": "in_progress", "evidence": []})
        next_idx += 1

    revision_val = 1
    prior_refs: list[Any] = []
    if preserved_existing and existing_goal is not None:
        prev_rev = existing_goal.get("revision", 1)
        revision_val = (int(prev_rev) + 1) if _is_strict_int(prev_rev) and int(prev_rev) >= 1 else 2
        raw_prefs = existing_goal.get("prior_art_refs")
        if isinstance(raw_prefs, list) and all(isinstance(r, (str, dict)) and _is_recorded(r) for r in raw_prefs):
            prior_refs = copy.deepcopy(raw_prefs)

    goal_obj: dict[str, Any] = {
        "id": goal_id.strip(),
        "objective": objective.strip(),
        "revision": revision_val,
        "status": "active",
        "task_criticality": "critical",
        "scope_mode": scope_mode,
        "context_mode": context_mode,
        "prior_art_refs": prior_refs,
        "project_dimensions_audited": [
            "core_functional_correctness_and_boundaries",
            "cleanroom_runtime_and_output_parity",
        ],
        "cook_mode": {
            "active": True,
            "sticky_until_explicit_disable": True,
            "inherit_to_subagents": True,
            "max_recursion_depth": max_recursion_depth,
            "deactivated_by_user": False,
        },
        "constraints": [
            "Measure executed output quality, never speed; stop immediately once unresolved_defects == 0 and remaining_credible_improvements == [].",
            "Default swarm subagents to emulated_antigravity gemini-4-neon (xhigh); reserve gemini-4-carbon (high) for complex/perfection work (never urgent), use gemini-4-hydrogen (xhigh) for simple/fast tasks, never auto-select gemini-4-argon, and forbid flash models.",
        ],
        "criteria": merged_criteria,
        "active_operations": [],
        "next_action": "Execute L1 yardstick lock and worker waves",
    }
    if preserved_existing and existing_goal is not None:
        existing_items = [copy.deepcopy(it) for it in backlog_guard.extract_ledger_items(existing_goal)]
        merged_hist: list[str] = []
        raw_hist = existing_goal.get("ledger_history_ids")
        if isinstance(raw_hist, list):
            for hid in raw_hist:
                if isinstance(hid, str) and hid.strip() and hid.strip() not in merged_hist:
                    merged_hist.append(hid.strip())
        for it in existing_items:
            it_id = it.get("id")
            if isinstance(it_id, str) and it_id.strip() and it_id.strip() not in merged_hist:
                merged_hist.append(it_id.strip())
        if existing_items or any(k in existing_goal for k in ("request_ledger", "workstreams", "user_requirements")):
            goal_obj["request_ledger"] = existing_items
        if merged_hist or "ledger_history_ids" in existing_goal or "request_ledger" in goal_obj:
            goal_obj["ledger_history_ids"] = merged_hist
        raw_dirs = existing_goal.get("user_directives")
        if isinstance(raw_dirs, list) and len(raw_dirs) > 0:
            goal_obj["user_directives"] = copy.deepcopy(raw_dirs)
        merged_dhist: list[str] = []
        raw_dhist = existing_goal.get("directive_history_ids")
        if isinstance(raw_dhist, list):
            for dhid in raw_dhist:
                if isinstance(dhid, str) and dhid.strip() and dhid.strip() not in merged_dhist:
                    merged_dhist.append(dhid.strip())
        for d_k, _ in backlog_guard._extract_directives(existing_goal):
            if d_k not in merged_dhist:
                merged_dhist.append(d_k)
        if merged_dhist or "directive_history_ids" in existing_goal or "user_directives" in goal_obj:
            goal_obj["directive_history_ids"] = merged_dhist
        raw_dirs = existing_goal.get("user_directives")
        if isinstance(raw_dirs, list) and len(raw_dirs) > 0:
            goal_obj["user_directives"] = copy.deepcopy(raw_dirs)
        merged_dhist: list[str] = []
        raw_dhist = existing_goal.get("directive_history_ids")
        if isinstance(raw_dhist, list):
            for dhid in raw_dhist:
                if isinstance(dhid, str) and dhid.strip() and dhid.strip() not in merged_dhist:
                    merged_dhist.append(dhid.strip())
        for d_k, _ in backlog_guard._extract_directives(existing_goal):
            if d_k not in merged_dhist:
                merged_dhist.append(d_k)
        if merged_dhist or "directive_history_ids" in existing_goal or "user_directives" in goal_obj:
            goal_obj["directive_history_ids"] = merged_dhist
        raw_dirs = existing_goal.get("user_directives")
        if isinstance(raw_dirs, list) and len(raw_dirs) > 0:
            goal_obj["user_directives"] = copy.deepcopy(raw_dirs)
        merged_dhist: list[str] = []
        raw_dhist = existing_goal.get("directive_history_ids")
        if isinstance(raw_dhist, list):
            for dhid in raw_dhist:
                if isinstance(dhid, str) and dhid.strip() and dhid.strip() not in merged_dhist:
                    merged_dhist.append(dhid.strip())
        for d_k, _ in backlog_guard._extract_directives(existing_goal):
            if d_k not in merged_dhist:
                merged_dhist.append(d_k)
        if merged_dhist or "directive_history_ids" in existing_goal or "user_directives" in goal_obj:
            goal_obj["directive_history_ids"] = merged_dhist

    if scope_mode == "user_bounded" and user_scope_boundary:
        goal_obj["user_scope_boundary"] = user_scope_boundary
    goal_path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write_text(goal_path, json.dumps(goal_obj, indent=2) + "\n")
    gate = audit_stop_gate(goal_path, require_cook_mode=True)
    return {
        "command": "init-goal",
        "file": str(goal_path),
        "preserved_existing": preserved_existing,
        "passed": gate["passed"],
        "errors": gate["errors"],
    }

def audit_close_goal(
    goal_path: Path,
    baseline: str,
    best: str,
    skeptic_model: str,
    skeptic_thought: str,
    skeptic_cmds: Sequence[str],
    round_summaries: Sequence[str],
    default_evidence: Sequence[str] = (),
    stop_outcome: str = "target_verified",
    require_receipts: bool = False,
    check_evidence_paths: bool = False,
    require_monotonic_scores: bool = False,
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    if not goal_path.is_file():
        return {"command": "close-goal", "passed": False, "errors": [f"Goal file not found: {goal_path}"]}
    try:
        goal = json.loads(goal_path.read_text(encoding="utf-8-sig"), parse_constant=_reject_nonstandard_json_constant)
    except (OSError, ValueError) as exc:
        return {"command": "close-goal", "passed": False, "errors": [f"Invalid JSON in {goal_path}: {exc}"]}
    if not isinstance(goal, dict):
        return {"command": "close-goal", "passed": False, "errors": ["Root of goal.json must be an object."]}

    explicit_ev = [e for e in default_evidence if isinstance(e, str) and e.strip()]
    pre_errors: list[str] = []
    _validate_skeptic_optional_fields(
        {"model": skeptic_model, "thought_level": skeptic_thought},
        label="Deep Optimize skeptic_pass",
        errors=pre_errors,
    )
    criteria = goal.get("criteria", [])
    if not isinstance(criteria, list) or len(criteria) == 0:
        return {"command": "close-goal", "file": str(goal_path), "passed": False, "errors": ["Field 'criteria' must be a non-empty list."]}

    for idx, crit in enumerate(criteria):
        if not isinstance(crit, dict):
            pre_errors.append(f"criteria[{idx}] must be an object.")
            continue
        cid = crit.get("id", f"C{idx + 1}")
        if crit.get("status") == "contradicted":
            pre_errors.append(f"[CONTRADICTED_CRITERION] Criterion {cid!r} has status 'contradicted' and cannot be closed as 'proven'.")
            continue
        cur_ev = crit.get("evidence")
        has_valid_ev = (
            isinstance(cur_ev, list)
            and len(cur_ev) > 0
            and all(isinstance(item, (str, dict)) and _is_recorded(item) for item in cur_ev)
        )
        if not has_valid_ev:
            if explicit_ev:
                crit["evidence"] = list(explicit_ev)
                crit["status"] = "proven"
            else:
                pre_errors.append(
                    f"[MISSING_CRITERION_EVIDENCE] Criterion {cid!r} has empty or invalid 'evidence'; "
                    "record verified evidence on every criterion before closing goal."
                )
        else:
            crit["status"] = "proven"

    if _has_backlog_state(goal):
        bg_pre = backlog_guard.check_backlog(
            goal_path,
            require_complete=True,
            check_evidence_paths=check_evidence_paths,
            cook_mode=True,
        )
        if not bg_pre["passed"]:
            for bg_err in bg_pre["errors"]:
                if bg_err not in pre_errors:
                    pre_errors.append(bg_err)

    if pre_errors:
        _record_gate_receipt(receipt_dir, gate="close-goal", target_path=goal_path, passed=False)
        return {"command": "close-goal", "file": str(goal_path), "passed": False, "errors": pre_errors}

    goal["status"] = "complete"
    goal["active_operations"] = []
    goal["next_action"] = ""
    cur_rev = goal.get("revision", 1)
    goal["revision"] = (cur_rev + 1) if _is_strict_int(cur_rev) else 2
    deep_opt = goal.get("deep_optimize") if isinstance(goal.get("deep_optimize"), dict) else {}
    deep_opt["baseline"] = baseline
    deep_opt["best_verified"] = best
    deep_opt["end_to_end_verified"] = True
    deep_opt["stop_outcome"] = stop_outcome
    if stop_outcome == "bounded_plateau" and not deep_opt.get("candidates"):
        deep_opt["candidates"] = [{"id": "primary", "disposition": "tested"}]
    deep_opt["skeptic_pass"] = {
        "independent": True,
        "provider": "emulated_antigravity",
        "model": skeptic_model,
        "thought_level": skeptic_thought,
        "executed_commands": list(skeptic_cmds),
        "unresolved_defects": 0,
    }
    existing_ea = deep_opt.get("exhaustion_audit") if isinstance(deep_opt.get("exhaustion_audit"), dict) else None
    if existing_ea is None or not existing_ea.get("monotonic_score_check"):
        deep_opt["exhaustion_audit"] = {
            "rounds_completed": len(round_summaries),
            "rounds": [
                {"round": i, "improved": s, "falsifications": []}
                for i, s in enumerate(round_summaries, 1)
            ],
            "remaining_credible_improvements": [],
        }
    goal["deep_optimize"] = deep_opt
    _atomic_write_text(goal_path, json.dumps(goal, indent=2) + "\n")
    gate = audit_stop_gate(
        goal_path,
        require_complete=True,
        require_cook_mode=True,
        require_exhaustion=True,
        require_monotonic_scores=require_monotonic_scores,
        require_receipts=require_receipts,
        check_evidence_paths=check_evidence_paths,
        receipt_dir=receipt_dir,
    )
    return {
        "command": "close-goal",
        "file": str(goal_path),
        "passed": gate["passed"],
        "errors": gate["errors"],
    }


FILE_SECTION_HEADER_RE = re.compile(
    r"^[ \t]{0,3}#{2,4}[ \t]+FILE[ \t]*:[ \t]*(.+?)[ \t]*$",
    re.IGNORECASE,
)
STANDALONE_PY_LANGS = frozenset({"python", "py", "python3"})
CLEANROOM_IGNORE_DIRS = frozenset(
    {".git", "__pycache__", "node_modules", ".venv", "venv", ".mypy_cache", ".pytest_cache"}
)


def _normalize_relpath(raw_path: str) -> tuple[str | None, str | None]:
    cleaned = raw_path.strip().strip("`\"'").strip()
    if not cleaned:
        return None, f"[UNSAFE_FILE_PATH] Empty file path in header: {raw_path!r}"
    slash_norm = cleaned.replace("\\", "/")
    if (
        slash_norm.startswith("/")
        or slash_norm.startswith("~")
        or re.match(r"^[A-Za-z]:", slash_norm)
    ):
        return None, f"[UNSAFE_FILE_PATH] Absolute or drive path rejected: {raw_path!r}"
    parts = [p for p in slash_norm.split("/") if p and p != "."]
    if not parts or any(p == ".." for p in parts):
        return None, f"[UNSAFE_FILE_PATH] Path traversal or empty path rejected: {raw_path!r}"
    norm = posixpath.normpath("/".join(parts))
    if norm.startswith("..") or norm.startswith("/") or norm == ".":
        return None, f"[UNSAFE_FILE_PATH] Invalid normalized relative path: {raw_path!r}"
    return norm, None


def _extract_top_level_defs(code: str) -> set[str]:
    try:
        tree = ast.parse(code)
        names: set[str] = set()
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(node.name)
        return names
    except SyntaxError:
        return set(
            re.findall(r"^(?:async\s+def|def|class)\s+([A-Za-z_][A-Za-z0-9_]*)\b", code, flags=re.MULTILINE)
        )


def _split_cmd_tokens(cmd_str: str) -> list[str]:
    if os.name == "nt":
        tokens = shlex.split(cmd_str, posix=False)
        cleaned: list[str] = []
        for tok in tokens:
            if len(tok) >= 2 and ((tok[0] == '"' and tok[-1] == '"') or (tok[0] == "'" and tok[-1] == "'")):
                inner = tok[1:-1]
                if tok[0] == '"':
                    inner = inner.replace('\\"', '"')
                cleaned.append(inner)
            else:
                cleaned.append(tok)
        return cleaned
    return shlex.split(cmd_str, posix=True)


def _matches_immutable_glob(rel_posix: str, globs: Sequence[str]) -> bool:
    low_rel = rel_posix.lower()
    low_base = posixpath.basename(low_rel)
    for raw_pat in globs:
        pat = raw_pat.strip().replace("\\", "/").lower()
        if not pat:
            continue
        if pat.endswith("/**"):
            prefix = pat[:-3].rstrip("/")
            if low_rel == prefix or low_rel.startswith(prefix + "/"):
                return True
        if fnmatch.fnmatchcase(low_rel, pat) or fnmatch.fnmatchcase(low_base, pat):
            return True
    return False


def _is_seed_verifier_file(rel_posix: str, immutable_globs: Sequence[str]) -> bool:
    base = posixpath.basename(rel_posix).lower()
    if base.startswith("test_") and base.endswith(".py"):
        return True
    if base.endswith("_test.py") or base == "conftest.py":
        return True
    return _matches_immutable_glob(rel_posix, immutable_globs)


CMP_MUTATIONS: dict[type[ast.cmpop], tuple[type[ast.cmpop], str, int]] = {
    ast.Lt: (ast.LtE, "boundary_compare", 1),
    ast.LtE: (ast.Lt, "boundary_compare", 1),
    ast.Gt: (ast.GtE, "boundary_compare", 1),
    ast.GtE: (ast.Gt, "boundary_compare", 1),
    ast.Is: (ast.IsNot, "identity_check", 2),
    ast.IsNot: (ast.Is, "identity_check", 2),
    ast.Eq: (ast.NotEq, "equality_check", 3),
    ast.NotEq: (ast.Eq, "equality_check", 3),
    ast.In: (ast.NotIn, "membership_check", 4),
    ast.NotIn: (ast.In, "membership_check", 4),
}


MutationSite = collections.namedtuple(
    "MutationSite",
    (
        "preorder_idx",
        "kind",
        "sub_idx",
        "lineno",
        "col_offset",
        "scope",
        "category",
        "priority",
        "original_snippet",
        "mutated_snippet",
    ),
)

def _build_exec_args(tokens: list[str], cleanroom_dir: Path) -> list[str]:
    if tokens and tokens[0].lower() in ("python", "python3", "python.exe", "python3.exe"):
        rest = list(tokens[1:])
        while rest and rest[0] in ("-I", "-B", "-s", "-E"):
            rest = rest[1:]
        cr_str = str(cleanroom_dir)
        if len(rest) >= 2 and rest[0] == "-c":
            bootstrap = f"import sys; sys.path.insert(0, {cr_str!r}); {rest[1]}"
            return [sys.executable, "-I", "-B", "-c", bootstrap] + rest[2:]
        if len(rest) >= 2 and rest[0] == "-m":
            mod_name = rest[1]
            mod_argv = [mod_name] + rest[2:]
            bootstrap = (
                f"import runpy, sys; sys.path.insert(0, {cr_str!r}); "
                f"sys.argv = {mod_argv!r}; "
                f"runpy.run_module({mod_name!r}, run_name='__main__', alter_sys=True)"
            )
            return [sys.executable, "-I", "-B", "-c", bootstrap]
        if rest and not rest[0].startswith("-"):
            script_target = rest[0]
            bootstrap = (
                f"import runpy, sys; sys.path.insert(0, {cr_str!r}); "
                f"sys.argv = {rest!r}; "
                f"runpy.run_path({script_target!r}, run_name='__main__')"
            )
            return [sys.executable, "-I", "-B", "-c", bootstrap]
        return [sys.executable, "-I", "-B"] + rest
    return tokens


def _copy_workspace_tree(src_dir: Path, dst_dir: Path) -> None:
    for root_str, dirs, filenames in os.walk(src_dir):
        dirs[:] = [d for d in dirs if d not in CLEANROOM_IGNORE_DIRS]
        rel_dir = Path(root_str).relative_to(src_dir)
        target_sub = dst_dir / rel_dir
        target_sub.mkdir(parents=True, exist_ok=True)
        for fname in filenames:
            if fname.endswith(".pyc"):
                continue
            shutil.copy2(Path(root_str) / fname, target_sub / fname)


def _is_main_guard(node: ast.If) -> bool:
    test = node.test
    if isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.ops[0], ast.Eq):
        left_s = ast.unparse(test.left)
        right_s = ast.unparse(test.comparators[0])
        return (left_s == "__name__" and right_s in {"'__main__'", '"__main__"'}) or (
            right_s == "__name__" and left_s in {"'__main__'", '"__main__"'}
        )
    return False


def _is_type_checking_guard(node: ast.If) -> bool:
    s = ast.unparse(node.test)
    return s in {"TYPE_CHECKING", "typing.TYPE_CHECKING"}


def _is_non_numeric_literal(node: ast.expr) -> bool:
    if isinstance(node, (ast.JoinedStr, ast.List, ast.Tuple, ast.Dict, ast.Set)):
        return True
    if isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)):
        return True
    return False


def _discover_mutation_sites(tree: ast.Module) -> list[MutationSite]:
    sites: list[MutationSite] = []
    docstring_expr_ids: set[int] = set()
    annotation_ids: set[int] = set()
    skipped_subtree_ids: set[int] = set()

    def mark_subtree(root_node: ast.AST | None, bucket: set[int]) -> None:
        if root_node is None:
            return
        for sub in ast.walk(root_node):
            bucket.add(id(sub))

    for n in ast.walk(tree):
        if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if (
                n.body
                and isinstance(n.body[0], ast.Expr)
                and isinstance(n.body[0].value, ast.Constant)
                and isinstance(n.body[0].value.value, str)
            ):
                mark_subtree(n.body[0], docstring_expr_ids)
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            mark_subtree(n.returns, annotation_ids)
            for a in list(n.args.posonlyargs) + list(n.args.args) + list(n.args.kwonlyargs):
                mark_subtree(a.annotation, annotation_ids)
            if n.args.vararg:
                mark_subtree(n.args.vararg.annotation, annotation_ids)
            if n.args.kwarg:
                mark_subtree(n.args.kwarg.annotation, annotation_ids)
        elif isinstance(n, ast.AnnAssign):
            mark_subtree(n.annotation, annotation_ids)
        elif isinstance(n, ast.If) and (_is_main_guard(n) or _is_type_checking_guard(n)):
            mark_subtree(n, skipped_subtree_ids)

    counter = 0
    scope_stack: list[str] = []

    def visit(node: ast.AST) -> None:
        nonlocal counter
        cur_idx = counter
        counter += 1

        nid = id(node)
        eligible = (
            nid not in docstring_expr_ids
            and nid not in annotation_ids
            and nid not in skipped_subtree_ids
        )
        scope_name = ".".join(scope_stack) if scope_stack else "<module>"

        if eligible:
            if isinstance(node, ast.Compare):
                for op_i, op in enumerate(node.ops):
                    spec = CMP_MUTATIONS.get(type(op))
                    if spec is None:
                        continue
                    new_op_cls, cat, prio = spec
                    comp_node = node.comparators[op_i]
                    if isinstance(op, (ast.Is, ast.IsNot)) and (
                        isinstance(comp_node, ast.Constant) and comp_node.value is None
                    ):
                        cat = "null_identity"
                        prio = 1
                    orig_s = ast.unparse(node)
                    clone = copy.deepcopy(node)
                    clone.ops[op_i] = new_op_cls()
                    mut_s = ast.unparse(clone)
                    sites.append(
                        MutationSite(
                            preorder_idx=cur_idx,
                            kind="cmp",
                            sub_idx=op_i,
                            lineno=node.lineno,
                            col_offset=node.col_offset,
                            scope=scope_name,
                            category=cat,
                            priority=prio,
                            original_snippet=orig_s,
                            mutated_snippet=mut_s,
                        )
                    )
            elif isinstance(node, ast.BoolOp):
                new_bool_cls = ast.Or if isinstance(node.op, ast.And) else ast.And
                orig_s = ast.unparse(node)
                clone = copy.deepcopy(node)
                clone.op = new_bool_cls()
                mut_s = ast.unparse(clone)
                sites.append(
                    MutationSite(
                        preorder_idx=cur_idx,
                        kind="boolop",
                        sub_idx=0,
                        lineno=node.lineno,
                        col_offset=node.col_offset,
                        scope=scope_name,
                        category="boolean_logic",
                        priority=2,
                        original_snippet=orig_s,
                        mutated_snippet=mut_s,
                    )
                )
            elif isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub)):
                if not (_is_non_numeric_literal(node.left) or _is_non_numeric_literal(node.right)):
                    new_bin_cls = ast.Sub if isinstance(node.op, ast.Add) else ast.Add
                    orig_s = ast.unparse(node)
                    clone = copy.deepcopy(node)
                    clone.op = new_bin_cls()
                    mut_s = ast.unparse(clone)
                    sites.append(
                        MutationSite(
                            preorder_idx=cur_idx,
                            kind="binop",
                            sub_idx=0,
                            lineno=node.lineno,
                            col_offset=node.col_offset,
                            scope=scope_name,
                            category="arithmetic_sign",
                            priority=2,
                            original_snippet=orig_s,
                            mutated_snippet=mut_s,
                        )
                    )
            elif isinstance(node, ast.Constant) and isinstance(node.value, bool):
                orig_val = node.value
                sites.append(
                    MutationSite(
                        preorder_idx=cur_idx,
                        kind="boolconst",
                        sub_idx=0,
                        lineno=node.lineno,
                        col_offset=node.col_offset,
                        scope=scope_name,
                        category="boolean_constant",
                        priority=3,
                        original_snippet=repr(orig_val),
                        mutated_snippet=repr(not orig_val),
                    )
                )

        pushed = False
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            scope_stack.append(node.name)
            pushed = True
        try:
            for child in ast.iter_child_nodes(node):
                visit(child)
        finally:
            if pushed:
                scope_stack.pop()

    visit(tree)
    return sites


def _select_stratified_sites(sites: list[MutationSite], max_mutants: int) -> list[MutationSite]:
    if max_mutants <= 0 or len(sites) <= max_mutants:
        return sorted(sites, key=lambda s: (s.priority, s.lineno, s.col_offset, s.preorder_idx, s.sub_idx))

    buckets: dict[str, list[MutationSite]] = {}
    scope_order: list[str] = []
    for site in sites:
        if site.scope not in buckets:
            buckets[site.scope] = []
            scope_order.append(site.scope)
        buckets[site.scope].append(site)

    for sc in scope_order:
        buckets[sc].sort(key=lambda s: (s.priority, s.lineno, s.col_offset, s.preorder_idx, s.sub_idx))

    selected: list[MutationSite] = []
    cursor_by_scope = {sc: 0 for sc in scope_order}
    while len(selected) < max_mutants:
        progressed = False
        for sc in scope_order:
            idx = cursor_by_scope[sc]
            if idx < len(buckets[sc]):
                selected.append(buckets[sc][idx])
                cursor_by_scope[sc] = idx + 1
                progressed = True
                if len(selected) >= max_mutants:
                    break
        if not progressed:
            break
    return selected


def _materialize_mutant_source(base_tree: ast.Module, site: MutationSite) -> str:
    tree = copy.deepcopy(base_tree)
    counter = 0

    def walk_and_mutate(node: ast.AST) -> bool:
        nonlocal counter
        cur_idx = counter
        counter += 1
        if cur_idx == site.preorder_idx:
            if site.kind == "cmp" and isinstance(node, ast.Compare):
                new_cls = CMP_MUTATIONS[type(node.ops[site.sub_idx])][0]
                node.ops[site.sub_idx] = new_cls()
            elif site.kind == "boolop" and isinstance(node, ast.BoolOp):
                node.op = ast.Or() if isinstance(node.op, ast.And) else ast.And()
            elif site.kind == "binop" and isinstance(node, ast.BinOp):
                node.op = ast.Sub() if isinstance(node.op, ast.Add) else ast.Add()
            elif site.kind == "boolconst" and isinstance(node, ast.Constant):
                node.value = not bool(node.value)
            return True
        for child in ast.iter_child_nodes(node):
            if walk_and_mutate(child):
                return True
        return False

    walk_and_mutate(tree)
    ast.fix_missing_locations(tree)
    return ast.unparse(tree) + "\n"


def _run_test_suite(
    parsed_cmds: list[tuple[str, list[str]]],
    cleanroom_dir: Path,
    per_cmd_timeout: float,
    stop_on_first_failure: bool,
) -> tuple[bool, bool, str, float]:
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONNOUSERSITE"] = "1"
    env["PYTHONHASHSEED"] = "0"
    env["PYTHONPATH"] = str(cleanroom_dir)

    t0 = time.perf_counter()
    for raw_cmd, tokens in parsed_cmds:
        exec_args = _build_exec_args(tokens, cleanroom_dir)
        try:
            proc = subprocess.run(
                exec_args,
                cwd=str(cleanroom_dir),
                env=env,
                capture_output=True,
                text=True,
                timeout=per_cmd_timeout,
                shell=False,
                check=False,
            )
            if proc.returncode != 0:
                detail = (proc.stderr or proc.stdout).strip()[:240]
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                return False, False, f"Command {raw_cmd!r} exited {proc.returncode}: {detail}", elapsed_ms
        except subprocess.TimeoutExpired:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            return False, True, f"Command {raw_cmd!r} timed out after {per_cmd_timeout:.2f}s", elapsed_ms
        except OSError as exc:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            return False, False, f"Command {raw_cmd!r} failed to start: {exc}", elapsed_ms
        if stop_on_first_failure:
            continue
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return True, False, "", elapsed_ms


def _audit_mutation_check_core(
    target_path: Path,
    test_cmds: Sequence[str],
    *,
    seed_dir: Path | None = None,
    max_mutants: int = 25,
    min_kill_ratio: float = 0.80,
    timeout: float = 15.0,
    jobs: int = 1,
) -> dict[str, Any]:
    errors: list[str] = []
    surviving: list[dict[str, Any]] = []
    mutant_outcomes: list[dict[str, Any]] = []

    result: dict[str, Any] = {
        "command": "mutation-check",
        "target_file": str(target_path),
        "seed_dir": str(seed_dir) if seed_dir else None,
        "max_mutants": max_mutants,
        "min_kill_ratio": min_kill_ratio,
        "jobs": jobs,
        "baseline_passed": False,
        "baseline_duration_ms": 0.0,
        "total_sites_discovered": 0,
        "mutants_evaluated": 0,
        "mutants_killed": 0,
        "mutants_timed_out": 0,
        "mutants_survived": 0,
        "mutation_kill_ratio": 0.0,
        "surviving_mutants": surviving,
        "mutant_outcomes": mutant_outcomes,
        "passed": False,
        "errors": errors,
    }

    if isinstance(max_mutants, bool) or max_mutants < 1:
        errors.append(f"[INVALID_ARG] --max-mutants must be an integer >= 1 (got {max_mutants!r}).")
        return result
    if isinstance(min_kill_ratio, bool) or math.isnan(min_kill_ratio) or not (0.0 <= min_kill_ratio <= 1.0):
        errors.append(f"[INVALID_ARG] --min-kill-ratio must be in [0.0, 1.0] (got {min_kill_ratio!r}).")
        return result
    if isinstance(jobs, bool) or jobs < 1 or jobs > 16:
        errors.append(f"[INVALID_ARG] --jobs must be an integer in [1, 16] (got {jobs!r}).")
        return result
    if not target_path.is_file():
        errors.append(f"[FILE_NOT_FOUND] Target Python file not found: {target_path}")
        return result

    cleaned_cmds = [c.strip() for c in test_cmds if c and c.strip()]
    if not cleaned_cmds:
        errors.append("[MISSING_TEST_CMD] At least one non-empty --test-cmd is required for mutation checking.")
        return result

    parsed_cmds: list[tuple[str, list[str]]] = []
    for cmd_s in cleaned_cmds:
        try:
            toks = _split_cmd_tokens(cmd_s)
        except ValueError as exc:
            errors.append(f"[INVALID_TEST_CMD] Unable to parse --test-cmd {cmd_s!r}: {exc}")
            return result
        if not toks:
            continue
        parsed_cmds.append((cmd_s, toks))

    source = target_path.read_text(encoding="utf-8-sig", errors="replace")
    try:
        base_tree = ast.parse(source, filename=target_path.name)
    except SyntaxError as exc:
        errors.append(f"[SYNTAX_ERROR] {target_path.name}:{exc.lineno}: {exc.msg}")
        return result

    resolved_target = target_path.resolve()
    if seed_dir is not None:
        if not seed_dir.is_dir():
            errors.append(f"[INVALID_SEED_DIR] --seed-dir is not a directory: {seed_dir}")
            return result
        resolved_root = seed_dir.resolve()
    else:
        resolved_root = resolved_target.parent

    rel_target = (
        resolved_target.relative_to(resolved_root)
        if resolved_target.is_relative_to(resolved_root)
        else Path(resolved_target.name)
    )

    all_sites = _discover_mutation_sites(base_tree)
    result["total_sites_discovered"] = len(all_sites)
    if not all_sites:
        errors.append(f"[NO_MUTATION_SITES] Zero eligible AST mutation sites found in {target_path.name}.")
        return result

    selected_sites = _select_stratified_sites(all_sites, max_mutants=max_mutants)
    prepared_mutants: list[tuple[str, MutationSite, str]] = []
    for idx, site in enumerate(selected_sites, start=1):
        mid = f"M{idx:02d}"
        mut_code = _materialize_mutant_source(base_tree, site)
        prepared_mutants.append((mid, site, mut_code))

    with tempfile.TemporaryDirectory(prefix="cook_mut_") as tmp_root_str:
        tmp_root = Path(tmp_root_str)
        base_slot = tmp_root / "slot_0"
        _copy_workspace_tree(resolved_root, base_slot)
        clean_target_0 = base_slot / rel_target
        clean_target_0.parent.mkdir(parents=True, exist_ok=True)
        clean_target_0.write_text(source, encoding="utf-8")

        # Self-oracle baseline precheck: unmodified target MUST pass first!
        base_ok, base_to, base_msg, base_ms = _run_test_suite(
            parsed_cmds, base_slot, per_cmd_timeout=timeout, stop_on_first_failure=True
        )
        result["baseline_duration_ms"] = round(base_ms, 3)
        if not base_ok:
            tag = "[BASELINE_TIMEOUT]" if base_to else "[BASELINE_TEST_FAILED]"
            errors.append(f"{tag} Self-oracle precheck failed on unmodified target ({base_msg}).")
            return result
        result["baseline_passed"] = True

        mutant_timeout = min(timeout, max(1.5, (base_ms / 1000.0) * 5.0 + 1.0))
        worker_count = min(jobs, len(prepared_mutants))
        slot_queue: queue.Queue[Path] = queue.Queue()
        slot_queue.put(base_slot)
        for w_idx in range(1, worker_count):
            w_slot = tmp_root / f"slot_{w_idx}"
            shutil.copytree(base_slot, w_slot)
            slot_queue.put(w_slot)

        def eval_one(item: tuple[str, MutationSite, str]) -> dict[str, Any]:
            mid, site, mut_code = item
            slot_dir = slot_queue.get()
            try:
                slot_target = slot_dir / rel_target
                slot_target.write_text(mut_code, encoding="utf-8")
                suite_passed, timed_out, _, dur_ms = _run_test_suite(
                    parsed_cmds,
                    slot_dir,
                    per_cmd_timeout=mutant_timeout,
                    stop_on_first_failure=True,
                )
                killed = not suite_passed
                return {
                    "id": mid,
                    "lineno": site.lineno,
                    "scope": site.scope,
                    "category": site.category,
                    "original": site.original_snippet,
                    "mutated": site.mutated_snippet,
                    "killed": killed,
                    "timed_out": timed_out,
                    "duration_ms": round(dur_ms, 3),
                }
            finally:
                (slot_dir / rel_target).write_text(source, encoding="utf-8")
                slot_queue.put(slot_dir)

        if worker_count == 1:
            raw_outcomes = [eval_one(m) for m in prepared_mutants]
        else:
            with ThreadPoolExecutor(max_workers=worker_count) as pool:
                raw_outcomes = list(pool.map(eval_one, prepared_mutants))

    raw_outcomes.sort(key=lambda r: r["id"])
    mutant_outcomes.extend(raw_outcomes)

    killed_count = sum(1 for r in raw_outcomes if r["killed"])
    timeout_count = sum(1 for r in raw_outcomes if r["timed_out"])
    evaluated_count = len(raw_outcomes)
    for r in raw_outcomes:
        if not r["killed"]:
            surviving.append(
                {
                    "id": r["id"],
                    "lineno": r["lineno"],
                    "scope": r["scope"],
                    "category": r["category"],
                    "original": r["original"],
                    "mutated": r["mutated"],
                }
            )

    kill_ratio = round(killed_count / evaluated_count, 4) if evaluated_count > 0 else 0.0
    result["mutants_evaluated"] = evaluated_count
    result["mutants_killed"] = killed_count
    result["mutants_timed_out"] = timeout_count
    result["mutants_survived"] = len(surviving)
    result["mutation_kill_ratio"] = kill_ratio

    if kill_ratio + 1e-9 < min_kill_ratio:
        errors.append(
            f"[LOW_MUTATION_KILL_RATIO] Killed {killed_count}/{evaluated_count} mutants "
            f"(ratio={kill_ratio:.4f} < required {min_kill_ratio:.4f})."
        )
        for s in surviving[:10]:
            errors.append(
                f"[SURVIVING_MUTANT] {s['id']} {target_path.name}:{s['lineno']} ({s['scope']}, {s['category']}): "
                f"{s['original']!r} -> {s['mutated']!r} was not caught by tests."
            )

    result["passed"] = len(errors) == 0
    return result




IGNORED_WALK_DIRS = frozenset(
    {
        ".git",
        "__pycache__",
        "node_modules",
        ".venv",
        "venv",
        "env",
        "dist",
        "build",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
    }
)
TEST_DIR_NAMES = frozenset({"test", "tests", "__tests__", "fixtures"})
MUTABLE_CALL_NAMES = frozenset(
    {"list", "dict", "set", "defaultdict", "OrderedDict", "Counter", "deque", "bytearray"}
)
ABSTRACT_DECORATORS = frozenset(
    {
        "abstractmethod",
        "abstractclassmethod",
        "abstractstaticmethod",
        "abstractproperty",
        "overload",
    }
)
ABSTRACT_BASE_NAMES = frozenset({"ABC", "ABCMeta", "Protocol", "Exception", "BaseException"})
NOOP_DUNDER_ALLOWLIST = frozenset(
    {"__init__", "__enter__", "__exit__", "__aenter__", "__aexit__", "__del__", "close"}
)
BROAD_EXC_NAMES = frozenset({"Exception", "BaseException"})
PRAGMA_IGNORE_RE = re.compile(r"#\s*(?:hygiene\s*:\s*ignore|noqa)\b", re.IGNORECASE)
UPPER_MARKER_RE = re.compile(r"(?<!`)\b(TODO|FIXME|XXX)\b(?!`)")
COLON_MARKER_RE = re.compile(r"(?<!`)\b(todo|fixme|xxx)\s*[:(\[]", re.IGNORECASE)


def _is_test_file(path: Path, root: Path | None = None) -> bool:
    name = path.name.lower()
    if name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py":
        return True
    rel_parts = path.relative_to(root).parts[:-1] if root and path.is_relative_to(root) else ()
    return any(p.lower() in TEST_DIR_NAMES for p in rel_parts)


def _iter_python_files(target: Path, include_tests: bool) -> list[Path]:
    if target.is_file():
        return [target] if target.suffix.lower() == ".py" else []
    found: list[Path] = []
    for root_str, dirs, files in os.walk(target):
        dirs[:] = sorted(
            d
            for d in dirs
            if d not in IGNORED_WALK_DIRS and (include_tests or d.lower() not in TEST_DIR_NAMES)
        )
        for fname in sorted(files):
            fpath = Path(root_str) / fname
            if fpath.suffix.lower() != ".py":
                continue
            if not include_tests and _is_test_file(fpath, root=target):
                continue
            found.append(fpath)
    return found


def _decorator_name(node: ast.expr) -> str:
    if isinstance(node, ast.Call):
        node = node.func
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _base_name(node: ast.expr) -> str:
    if isinstance(node, ast.Subscript):
        node = node.value
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _is_trivial_swallow_body(stmts: list[ast.stmt]) -> bool:
    if not stmts:
        return True
    for stmt in stmts:
        if isinstance(stmt, ast.Pass):
            continue
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant):
            if stmt.value.value is Ellipsis or isinstance(stmt.value.value, str):
                continue
        return False
    return True


def _body_reraises(stmts: list[ast.stmt]) -> bool:
    for stmt in stmts:
        for child in ast.walk(stmt):
            if isinstance(child, ast.Raise):
                return True
    return False


def _catches_broad_exception(exc_type: ast.expr | None) -> bool:
    if exc_type is None:
        return True
    if isinstance(exc_type, ast.Name):
        return exc_type.id in BROAD_EXC_NAMES
    if isinstance(exc_type, ast.Tuple):
        return any(_catches_broad_exception(elt) for elt in exc_type.elts)
    return False


def _extract_type_names(type_expr: ast.expr) -> set[str]:
    if isinstance(type_expr, ast.Name):
        return {type_expr.id}
    if isinstance(type_expr, ast.Tuple):
        out: set[str] = set()
        for elt in type_expr.elts:
            out.update(_extract_type_names(elt))
        return out
    if isinstance(type_expr, ast.BinOp) and isinstance(type_expr.op, ast.BitOr):
        return _extract_type_names(type_expr.left) | _extract_type_names(type_expr.right)
    return set()


def _is_isinstance_bool_call(node: ast.AST) -> str | None:
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "isinstance"
        and len(node.args) == 2
        and _extract_type_names(node.args[1]) == {"bool"}
    ):
        return ast.unparse(node.args[0])
    if isinstance(node, ast.Compare) and len(node.ops) == 1 and len(node.comparators) == 1:
        if isinstance(node.ops[0], ast.Is):
            left_s = ast.unparse(node.left)
            right_s = ast.unparse(node.comparators[0])
            if left_s.startswith("type(") and left_s.endswith(")") and right_s == "bool":
                return left_s[5:-1].strip()
    return None


def _bool_excluded_when_true(expr: ast.expr) -> set[str]:
    """Targets guaranteed NOT to be bool when `expr` evaluates to True."""
    if isinstance(expr, ast.UnaryOp) and isinstance(expr.op, ast.Not):
        return _bool_excluded_when_false(expr.operand)
    if isinstance(expr, ast.BoolOp) and isinstance(expr.op, ast.And):
        out: set[str] = set()
        for v in expr.values:
            out.update(_bool_excluded_when_true(v))
        return out
    if isinstance(expr, ast.Compare) and len(expr.ops) == 1 and len(expr.comparators) == 1:
        left_s = ast.unparse(expr.left)
        right_s = ast.unparse(expr.comparators[0])
        if left_s.startswith("type(") and left_s.endswith(")"):
            inner = left_s[5:-1].strip()
            if isinstance(expr.ops[0], ast.IsNot) and right_s == "bool":
                return {inner}
            if isinstance(expr.ops[0], ast.Is) and right_s == "int":
                return {inner}
    return set()


def _bool_excluded_when_false(expr: ast.expr) -> set[str]:
    """Targets guaranteed NOT to be bool when `expr` evaluates to False."""
    direct = _is_isinstance_bool_call(expr)
    if direct is not None:
        return {direct}
    if isinstance(expr, ast.UnaryOp) and isinstance(expr.op, ast.Not):
        return _bool_excluded_when_true(expr.operand)
    if isinstance(expr, ast.BoolOp) and isinstance(expr.op, ast.Or):
        out: set[str] = set()
        for v in expr.values:
            out.update(_bool_excluded_when_false(v))
        return out
    return set()


def _expr_guards_bool_for_call(ancestors: list[ast.AST], call_node: ast.Call, target_s: str) -> bool:
    for idx, anc in enumerate(ancestors):
        if isinstance(anc, ast.BoolOp) and isinstance(anc.op, ast.And):
            if target_s in _bool_excluded_when_true(anc):
                return True
        elif isinstance(anc, ast.BoolOp) and isinstance(anc.op, ast.Or):
            # Safe if `call_node` is negated inside an `or` that also tests `isinstance(x, bool)`
            later = ancestors[idx + 1 :] + [call_node]
            is_negated = any(isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.Not) for n in later)
            if is_negated and target_s in _bool_excluded_when_false(anc):
                return True
        elif isinstance(anc, ast.IfExp):
            if target_s in _bool_excluded_when_false(anc.test) or target_s in _bool_excluded_when_true(anc.test):
                return True
    return False


def _block_unconditionally_exits(stmts: list[ast.stmt]) -> bool:
    if not stmts:
        return False
    last = stmts[-1]
    if isinstance(last, (ast.Return, ast.Raise, ast.Continue, ast.Break)):
        return True
    if isinstance(last, ast.If):
        return _block_unconditionally_exits(last.body) and _block_unconditionally_exits(last.orelse)
    return False


def _is_mutable_default(node: ast.expr | None) -> str | None:
    if node is None:
        return None
    if isinstance(node, (ast.List, ast.ListComp)):
        return "list literal"
    if isinstance(node, (ast.Dict, ast.DictComp)):
        return "dict literal"
    if isinstance(node, (ast.Set, ast.SetComp)):
        return "set literal"
    if isinstance(node, ast.Call):
        cname = _decorator_name(node.func)
        if cname in MUTABLE_CALL_NAMES:
            return f"{cname}() call"
    return None


def _is_not_implemented_raise(stmt: ast.stmt) -> bool:
    if not isinstance(stmt, ast.Raise) or stmt.exc is None:
        return False
    exc = stmt.exc
    if isinstance(exc, ast.Call):
        exc = exc.func
    return isinstance(exc, ast.Name) and exc.id == "NotImplementedError"


class _HygieneVisitor(ast.NodeVisitor):
    def __init__(self, rel_file: str, lines: list[str], ignore_rules: set[str], fail_on_todo: bool) -> None:
        self.rel_file = rel_file
        self.lines = lines
        self.ignore_rules = ignore_rules
        self.fail_on_todo = fail_on_todo
        self.findings: list[dict[str, Any]] = []
        self.scope_stack: list[str] = []
        self.class_is_abstract_stack: list[bool] = []
        self.expr_ancestors: list[ast.AST] = []
        self.stmt_Dominated_bool_guards: list[set[str]] = [set()]

    def _line_ignored(self, lineno: int) -> bool:
        if 1 <= lineno <= len(self.lines):
            return bool(PRAGMA_IGNORE_RE.search(self.lines[lineno - 1]))
        return False

    def _record(self, rule: str, lineno: int, col: int, message: str) -> None:
        if rule in self.ignore_rules or self._line_ignored(lineno):
            return
        scope = ".".join(self.scope_stack) if self.scope_stack else "<module>"
        self.findings.append(
            {
                "rule": rule,
                "file": self.rel_file,
                "line": lineno,
                "col": col,
                "scope": scope,
                "message": message,
            }
        )

    def _visit_stmt_block(self, stmts: list[ast.stmt]) -> None:
        inherited = set(self.stmt_Dominated_bool_guards[-1])
        self.stmt_Dominated_bool_guards.append(inherited)
        try:
            for stmt in stmts:
                self.visit(stmt)
                if isinstance(stmt, ast.If) and _block_unconditionally_exits(stmt.body):
                    self.stmt_Dominated_bool_guards[-1].update(_bool_excluded_when_false(stmt.test))
        finally:
            self.stmt_Dominated_bool_guards.pop()

    def visit_Module(self, node: ast.Module) -> None:
        self._visit_stmt_block(node.body)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        is_abs = any(_base_name(b) in ABSTRACT_BASE_NAMES for b in node.bases) or any(
            kw.arg == "metaclass" and _base_name(kw.value) in ABSTRACT_BASE_NAMES
            for kw in node.keywords
        )
        self.scope_stack.append(node.name)
        self.class_is_abstract_stack.append(is_abs)
        try:
            for dec in node.decorator_list:
                self.visit(dec)
            self._visit_stmt_block(node.body)
        finally:
            self.class_is_abstract_stack.pop()
            self.scope_stack.pop()

    def _visit_func(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        pos_args = list(node.args.posonlyargs) + list(node.args.args)
        defaults_offset = len(pos_args) - len(node.args.defaults)
        for idx, default_node in enumerate(node.args.defaults):
            mut_kind = _is_mutable_default(default_node)
            if mut_kind:
                arg_name = pos_args[defaults_offset + idx].arg
                self._record(
                    "MUTABLE_DEFAULT_ARG",
                    default_node.lineno,
                    default_node.col_offset,
                    f"Function '{node.name}' parameter '{arg_name}' uses mutable default ({mut_kind}); default to None and initialize inside body.",
                )
        for kw_arg, kw_def in zip(node.args.kwonlyargs, node.args.kw_defaults):
            mut_kind = _is_mutable_default(kw_def)
            if mut_kind and kw_def is not None:
                self._record(
                    "MUTABLE_DEFAULT_ARG",
                    kw_def.lineno,
                    kw_def.col_offset,
                    f"Function '{node.name}' kw-only parameter '{kw_arg.arg}' uses mutable default ({mut_kind}); default to None and initialize inside body.",
                )

        decs = {_decorator_name(d) for d in node.decorator_list}
        in_abs_class = bool(self.class_is_abstract_stack and self.class_is_abstract_stack[-1])
        if not (decs & ABSTRACT_DECORATORS) and not in_abs_class and node.name not in NOOP_DUNDER_ALLOWLIST:
            body_wo_doc = list(node.body)
            if (
                body_wo_doc
                and isinstance(body_wo_doc[0], ast.Expr)
                and isinstance(body_wo_doc[0].value, ast.Constant)
                and isinstance(body_wo_doc[0].value.value, str)
            ):
                body_wo_doc = body_wo_doc[1:]
            if len(body_wo_doc) == 1:
                only = body_wo_doc[0]
                if isinstance(only, ast.Pass) or (
                    isinstance(only, ast.Expr)
                    and isinstance(only.value, ast.Constant)
                    and only.value.value is Ellipsis
                ):
                    self._record(
                        "UNFINISHED_STUB",
                        only.lineno,
                        only.col_offset,
                        f"Non-abstract function '{node.name}' has a no-op stub body.",
                    )
                elif _is_not_implemented_raise(only):
                    self._record(
                        "UNFINISHED_STUB",
                        only.lineno,
                        only.col_offset,
                        f"Non-abstract function '{node.name}' raises NotImplementedError without @abstractmethod.",
                    )

        self.scope_stack.append(node.name)
        self.stmt_Dominated_bool_guards.append(set())
        try:
            for dec in node.decorator_list:
                self.visit(dec)
            self._visit_stmt_block(node.body)
        finally:
            self.stmt_Dominated_bool_guards.pop()
            self.scope_stack.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_func(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_func(node)

    def visit_If(self, node: ast.If) -> None:
        self.expr_ancestors.append(node.test)
        self.visit(node.test)
        self.expr_ancestors.pop()

        # Propagate polarity-sound bool exclusions into body (test True) and orelse (test False)
        neg_bool_targets = _bool_excluded_when_true(node.test)
        pos_bool_targets = _bool_excluded_when_false(node.test)

        base_guards = set(self.stmt_Dominated_bool_guards[-1])
        self.stmt_Dominated_bool_guards.append(base_guards | neg_bool_targets)
        try:
            self._visit_stmt_block(node.body)
        finally:
            self.stmt_Dominated_bool_guards.pop()

        if node.orelse:
            self.stmt_Dominated_bool_guards.append(base_guards | pos_bool_targets)
            try:
                self._visit_stmt_block(node.orelse)
            finally:
                self.stmt_Dominated_bool_guards.pop()

    def visit_For(self, node: ast.For) -> None:
        self.visit(node.target)
        self.visit(node.iter)
        self._visit_stmt_block(node.body)
        self._visit_stmt_block(node.orelse)

    def visit_AsyncFor(self, node: ast.AsyncFor) -> None:
        self.visit(node.target)
        self.visit(node.iter)
        self._visit_stmt_block(node.body)
        self._visit_stmt_block(node.orelse)

    def visit_While(self, node: ast.While) -> None:
        self.expr_ancestors.append(node.test)
        self.visit(node.test)
        self.expr_ancestors.pop()
        self._visit_stmt_block(node.body)
        self._visit_stmt_block(node.orelse)

    def visit_With(self, node: ast.With) -> None:
        for item in node.items:
            self.visit(item)
        self._visit_stmt_block(node.body)

    def visit_AsyncWith(self, node: ast.AsyncWith) -> None:
        for item in node.items:
            self.visit(item)
        self._visit_stmt_block(node.body)

    def visit_Try(self, node: ast.Try) -> None:
        self._visit_stmt_block(node.body)
        for handler in node.handlers:
            if handler.type is None and not _body_reraises(handler.body):
                self._record(
                    "BARE_EXCEPT",
                    handler.lineno,
                    handler.col_offset,
                    "Bare 'except:' catches SystemExit/KeyboardInterrupt and masks failures; catch specific exceptions or re-raise.",
                )
            elif (
                handler.type is not None
                and _catches_broad_exception(handler.type)
                and _is_trivial_swallow_body(handler.body)
                and not self._line_ignored(handler.body[0].lineno if handler.body else handler.lineno)
            ):
                self._record(
                    "SILENT_EXCEPTION_SWALLOW",
                    handler.lineno,
                    handler.col_offset,
                    f"Broad 'except {ast.unparse(handler.type)}:' silently swallows errors with no-op body.",
                )
            self._visit_stmt_block(handler.body)
        self._visit_stmt_block(node.orelse)
        self._visit_stmt_block(node.finalbody)

    def visit_Assert(self, node: ast.Assert) -> None:
        if isinstance(node.test, ast.Tuple) and len(node.test.elts) > 0:
            self._record(
                "ASSERT_ALWAYS_TRUE",
                node.lineno,
                node.col_offset,
                "'assert (cond, msg)' tests a non-empty tuple which is always truthy; remove outer parentheses.",
            )
        self.expr_ancestors.append(node.test)
        self.generic_visit(node)
        self.expr_ancestors.pop()

    def visit_BoolOp(self, node: ast.BoolOp) -> None:
        self.expr_ancestors.append(node)
        self.generic_visit(node)
        self.expr_ancestors.pop()

    def visit_IfExp(self, node: ast.IfExp) -> None:
        self.expr_ancestors.append(node)
        self.generic_visit(node)
        self.expr_ancestors.pop()

    def visit_UnaryOp(self, node: ast.UnaryOp) -> None:
        self.expr_ancestors.append(node)
        self.generic_visit(node)
        self.expr_ancestors.pop()

    def visit_Call(self, node: ast.Call) -> None:
        if isinstance(node.func, ast.Name) and node.func.id == "isinstance" and len(node.args) == 2:
            checked_types = _extract_type_names(node.args[1])
            if "int" in checked_types and "bool" not in checked_types:
                target_s = ast.unparse(node.args[0])
                guarded_in_expr = _expr_guards_bool_for_call(
                    self.expr_ancestors, node, target_s
                )
                guarded_in_flow = target_s in self.stmt_Dominated_bool_guards[-1]
                if not guarded_in_expr and not guarded_in_flow:
                    self._record(
                        "BOOL_UNSAFE_ISINSTANCE_INT",
                        node.lineno,
                        node.col_offset,
                        f"isinstance({target_s}, {ast.unparse(node.args[1])}) accepts booleans because bool subclasses int; pair with 'not isinstance({target_s}, bool)'.",
                    )
        self.generic_visit(node)


def _scan_todo_comments(
    source: str,
    rel_file: str,
    lines: list[str],
    ignore_rules: set[str],
) -> list[dict[str, Any]]:
    if "TODO_COMMENT" in ignore_rules:
        return []
    out: list[dict[str, Any]] = []
    try:
        tokens = tokenize.generate_tokens(io.StringIO(source).readline)
        for tok in tokens:
            if tok.type != tokenize.COMMENT:
                continue
            lineno, col = tok.start
            if 1 <= lineno <= len(lines) and PRAGMA_IGNORE_RE.search(lines[lineno - 1]):
                continue
            comment_text = tok.string
            m = UPPER_MARKER_RE.search(comment_text) or COLON_MARKER_RE.search(comment_text)
            if m:
                marker = m.group(1).upper()
                out.append(
                    {
                        "rule": "TODO_COMMENT",
                        "file": rel_file,
                        "line": lineno,
                        "col": col,
                        "scope": "<comment>",
                        "message": f"Unresolved {marker} comment left in shipped Python file: {comment_text.strip()[:90]}",
                    }
                )
    except tokenize.TokenError:
        pass
    return out


def _audit_code_hygiene_core(
    target_path: Path,
    *,
    include_tests: bool = False,
    ignore_rules: Sequence[str] = (),
    fail_on_todo: bool = True,
    command_name: str = "code-hygiene",
) -> dict[str, Any]:
    errors: list[str] = []
    findings: list[dict[str, Any]] = []
    counts_by_rule: dict[str, int] = {}
    ignored = {r.strip().upper() for r in ignore_rules if r and r.strip()}
    if not fail_on_todo:
        ignored.add("TODO_COMMENT")

    result: dict[str, Any] = {
        "command": command_name,
        "target": str(target_path),
        "files_scanned": 0,
        "lines_scanned": 0,
        "hazard_count": 0,
        "counts_by_rule": counts_by_rule,
        "findings": findings,
        "passed": False,
        "errors": errors,
    }

    if not target_path.exists():
        errors.append(f"[FILE_NOT_FOUND] Target path does not exist: {target_path}")
        return result

    py_files = _iter_python_files(target_path, include_tests=include_tests)
    if not py_files:
        errors.append(f"[NO_PYTHON_FILES] No Python files found to scan under: {target_path}")
        return result

    base_dir = target_path if target_path.is_dir() else target_path.parent
    total_lines = 0

    for fpath in py_files:
        rel = fpath.relative_to(base_dir).as_posix() if fpath.is_relative_to(base_dir) else fpath.name
        source = fpath.read_text(encoding="utf-8-sig", errors="replace")
        lines = source.splitlines()
        total_lines += len(lines)
        try:
            tree = ast.parse(source, filename=rel)
        except SyntaxError as exc:
            finding = {
                "rule": "SYNTAX_ERROR",
                "file": rel,
                "line": exc.lineno or 1,
                "col": exc.offset or 0,
                "scope": "<module>",
                "message": f"SyntaxError: {exc.msg}",
            }
            findings.append(finding)
            continue

        visitor = _HygieneVisitor(rel, lines, ignored, fail_on_todo=fail_on_todo)
        visitor.visit(tree)
        file_findings = visitor.findings + _scan_todo_comments(source, rel, lines, ignored)
        file_findings.sort(key=lambda item: (item["line"], item["col"], item["rule"]))
        findings.extend(file_findings)

    for f in findings:
        rule = f["rule"]
        counts_by_rule[rule] = counts_by_rule.get(rule, 0) + 1
        errors.append(f"[{rule}] {f['file']}:{f['line']} ({f['scope']}): {f['message']}")

    result["files_scanned"] = len(py_files)
    result["lines_scanned"] = total_lines
    result["hazard_count"] = len(findings)
    result["passed"] = len(errors) == 0
    return result




def _scan_ascii_control_bytes(
    rel_path: str,
    text: str,
    control_byte_hits: list[dict[str, Any]],
    errors: list[str],
) -> None:
    for lno, ln in enumerate(text.splitlines(keepends=True), start=1):
        for col, ch in enumerate(ln, start=1):
            code_pt = ord(ch)
            if 0x00 <= code_pt <= 0x1F and code_pt not in (0x09, 0x0A, 0x0D):
                control_byte_hits.append(
                    {"file": rel_path, "line": lno, "col": col, "byte_hex": f"0x{code_pt:02X}"}
                )
                errors.append(
                    f"[ASCII_CONTROL_BYTE_CORRUPTION] Illegal ASCII control byte 0x{code_pt:02X} in {rel_path}:{lno}:{col}."
                )


def audit_verify_deliverable(
    deliverable_path: Path,
    seed_dir: Path | None = None,
    default_filename: str = "solution.py",
    test_cmds: Sequence[str] = (),
    timeout: float = 30.0,
    require_files: Sequence[str] = (),
    immutable_globs: Sequence[str] = (),
    receipt_dir: Path | None = None,
    *,
    single_file_name: str | None = None,
    immutable_harness_files: Sequence[str] = (),
    immutable_manifest: Path | None = None,
) -> dict[str, Any]:
    errors: list[str] = []
    duplicate_files: list[str] = []
    test_results: list[dict[str, Any]] = []
    control_byte_hits: list[dict[str, Any]] = []
    extracted_map: dict[str, str] = {}
    seen_casefolded: dict[str, str] = {}

    all_immutable_globs: list[str] = list(immutable_globs) + list(immutable_harness_files)

    result: dict[str, Any] = {
        "command": "verify-deliverable",
        "deliverable_file": str(deliverable_path),
        "seed_dir": str(seed_dir) if seed_dir is not None else None,
        "single_file_name": single_file_name,
        "extracted_files": [],
        "duplicate_files": duplicate_files,
        "control_byte_hits": control_byte_hits,
        "unclosed_fence": False,
        "test_results": test_results,
        "passed": False,
        "errors": errors,
    }

    def _finish() -> dict[str, Any]:
        result["passed"] = len(errors) == 0
        _record_gate_receipt(
            receipt_dir,
            gate="verify-deliverable",
            target_path=deliverable_path,
            passed=result["passed"],
            seed_path=seed_dir,
        )
        return result

    if not deliverable_path.exists():
        errors.append(f"Deliverable path does not exist: {deliverable_path}")
        return _finish()

    effective_default = single_file_name if single_file_name is not None else default_filename
    norm_default, def_err = _normalize_relpath(effective_default)
    if def_err or norm_default is None:
        errors.append(def_err or f"[UNSAFE_FILE_PATH] Invalid default filename: {effective_default!r}")
        return _finish()

    if deliverable_path.is_dir():
        for root, dirs, filenames in os.walk(deliverable_path):
            dirs[:] = sorted(d for d in dirs if d not in CLEANROOM_IGNORE_DIRS)
            for fname in sorted(filenames):
                fpath = Path(root) / fname
                rel = fpath.relative_to(deliverable_path).as_posix()
                if fpath.suffix.lower() not in BINARY_EXTENSIONS:
                    extracted_map[rel] = fpath.read_text(encoding="utf-8-sig", errors="replace")
        if not extracted_map:
            errors.append("[NO_EXTRACTABLE_CODE] Directory contained no extractable files.")
            return _finish()
    elif deliverable_path.suffix.lower() in polyglot_and_orphans.DIRECT_SOURCE_EXTS:
        if single_file_name is not None:
            target_name = norm_default
        elif default_filename != "solution.py":
            target_name = norm_default
        else:
            target_name = deliverable_path.name
        extracted_map[target_name] = deliverable_path.read_text(encoding="utf-8-sig", errors="replace")
    else:
        raw_text = deliverable_path.read_text(encoding="utf-8-sig", errors="replace")
        lines = raw_text.splitlines()
        in_fence = False
        fence_char = ""
        open_fence_len = 0
        fence_lang = ""
        fence_buf: list[str] = []

        current_section_raw: str | None = None
        current_section_norm: str | None = None
        current_section_blocks: list[str] = []
        saw_any_file_header = False
        standalone_blocks: list[tuple[str, str]] = []

        for line_no, line in enumerate(lines, start=1):
            if not in_fence:
                m_hdr = FILE_SECTION_HEADER_RE.match(line)
                if m_hdr:
                    if saw_any_file_header and current_section_norm is not None and len(current_section_blocks) == 0:
                        errors.append(
                            f"[EMPTY_FILE_SECTION] Section {current_section_raw!r} had no fenced code block before line {line_no}."
                        )
                    saw_any_file_header = True
                    raw_rel = m_hdr.group(1)
                    norm_rel, err_msg = _normalize_relpath(raw_rel)
                    current_section_raw = raw_rel
                    current_section_blocks = []
                    if err_msg or norm_rel is None:
                        errors.append(err_msg or f"[UNSAFE_FILE_PATH] Invalid path {raw_rel!r}")
                        current_section_norm = None
                    else:
                        cf_key = norm_rel.lower()
                        if cf_key in seen_casefolded:
                            if norm_rel not in duplicate_files:
                                duplicate_files.append(norm_rel)
                            prior = seen_casefolded[cf_key]
                            errors.append(
                                f"[DUPLICATE_FILE_BLOCK] Duplicate or case-colliding ### FILE: section {norm_rel!r} (collides with {prior!r}) at line {line_no}."
                            )
                        else:
                            seen_casefolded[cf_key] = norm_rel
                        current_section_norm = norm_rel
                    continue

                m_open = FENCE_OPEN_RE.match(line)
                if m_open and m_open.group(1) not in line[m_open.end() :]:
                    in_fence = True
                    fence_char = m_open.group(1)[0]
                    open_fence_len = len(m_open.group(1))
                    info_str = line[m_open.end() :].strip()
                    fence_lang = info_str.split()[0].lower() if info_str else ""
                    fence_buf = []
            else:
                if open_fence_len < 4 and FILE_SECTION_HEADER_RE.match(line):
                    result["unclosed_fence"] = True
                    errors.append(
                        f"[UNCLOSED_CODE_FENCE] Code fence opened before line {line_no} was not closed before new ### FILE: header."
                    )
                    return _finish()
                close_re = re.compile(
                    rf"^[ \t]{{0,6}}{re.escape(fence_char)}{{{open_fence_len},}}[ \t]*$"
                )
                if close_re.match(line):
                    block_text = "\n".join(fence_buf) + ("\n" if fence_buf else "")
                    if saw_any_file_header:
                        if current_section_norm is not None:
                            if not block_text.strip() and posixpath.basename(current_section_norm) != "__init__.py":
                                errors.append(
                                    f"[EMPTY_CODE_BLOCK] Fenced code block for {current_section_norm!r} is empty/whitespace-only at line {line_no}."
                                )
                            if len(current_section_blocks) == 0:
                                current_section_blocks.append(block_text)
                                if current_section_norm not in extracted_map:
                                    extracted_map[current_section_norm] = block_text
                            else:
                                current_section_blocks.append(block_text)
                                if current_section_norm not in duplicate_files:
                                    duplicate_files.append(current_section_norm)
                                errors.append(
                                    f"[MULTIPLE_BLOCKS_IN_FILE_SECTION] Section {current_section_norm!r} contains multiple fenced code blocks (second block closed at line {line_no})."
                                )
                    else:
                        standalone_blocks.append((fence_lang, block_text))
                    in_fence = False
                    fence_char = ""
                    open_fence_len = 0
                    fence_lang = ""
                    fence_buf = []
                else:
                    fence_buf.append(line)

        if in_fence:
            result["unclosed_fence"] = True
            errors.append("[UNCLOSED_CODE_FENCE] Unclosed fenced code block at end of deliverable.")
            return _finish()

        if saw_any_file_header:
            if any(lang in polyglot_and_orphans.LANG_TAG_TO_EXT and code.strip() for lang, code in standalone_blocks):
                errors.append(
                    "[ORPHAN_CODE_BLOCK_BEFORE_FILE_HEADER] Deliverable contains standalone code block(s) before the first ### FILE: header."
                )
            if current_section_norm is not None and len(current_section_blocks) == 0:
                errors.append(
                    f"[EMPTY_FILE_SECTION] Section {current_section_raw!r} had no fenced code block before EOF."
                )
            if errors:
                result["extracted_files"] = sorted(extracted_map.keys())
                return _finish()
        else:
            non_empty_standalone = [(lang, code) for lang, code in standalone_blocks if code.strip()]
            polyglot_blocks: list[tuple[str, str]] = []
            for lang, code in non_empty_standalone:
                if lang in polyglot_and_orphans.LANG_TAG_TO_EXT:
                    polyglot_blocks.append((polyglot_and_orphans.LANG_TAG_TO_EXT[lang], code))
                elif lang == "" and (single_file_name is not None or default_filename != "solution.py"):
                    ext_guess = posixpath.splitext(norm_default)[1].lower() or ".py"
                    polyglot_blocks.append((ext_guess, code))
            if not polyglot_blocks:
                errors.append(
                    "[NO_EXTRACTABLE_CODE] Deliverable contained no ### FILE: sections or standalone polyglot code blocks."
                )
                return _finish()

            first_ext = polyglot_blocks[0][0]
            if single_file_name is not None or default_filename != "solution.py":
                target_rel = norm_default
                target_ext = posixpath.splitext(target_rel)[1].lower() or first_ext
                matching_codes = [
                    code
                    for ext, code in polyglot_blocks
                    if ext == target_ext or len(polyglot_blocks) == 1
                ]
                if not matching_codes:
                    matching_codes = [code for _, code in polyglot_blocks]
                polyglot_and_orphans._merge_or_reject_standalone_blocks(
                    matching_codes,
                    target_rel,
                    target_ext,
                    extracted_map,
                    duplicate_files,
                    errors,
                )
            else:
                by_ext: dict[str, list[str]] = {}
                for ext, code in polyglot_blocks:
                    by_ext.setdefault(ext, []).append(code)
                for ext, codes in sorted(by_ext.items()):
                    inferred_name = polyglot_and_orphans.LANG_TAG_DEFAULT_FILENAME.get(ext, f"solution{ext}")
                    polyglot_and_orphans._merge_or_reject_standalone_blocks(
                        codes,
                        inferred_name,
                        ext,
                        extracted_map,
                        duplicate_files,
                        errors,
                    )
            if errors:
                return _finish()

    result["extracted_files"] = sorted(extracted_map.keys())
    if not deliverable_path.is_dir() and deliverable_path.suffix.lower() not in BINARY_EXTENSIONS:
        raw_deliv_txt = deliverable_path.read_text(encoding="utf-8-sig", errors="replace")
        _scan_ascii_control_bytes(deliverable_path.name, raw_deliv_txt, control_byte_hits, errors)
    for rel_p, content_str in sorted(extracted_map.items()):
        if not control_byte_hits:
            _scan_ascii_control_bytes(rel_p, content_str, control_byte_hits, errors)
    if errors:
        return _finish()

    if immutable_manifest is not None:
        man_map, man_err = polyglot_and_orphans._load_immutable_manifest(immutable_manifest)
        if man_err:
            errors.append(man_err)
            return _finish()

    if seed_dir is not None:
        if not seed_dir.exists() or not seed_dir.is_dir():
            errors.append(f"[INVALID_SEED_DIR] Seed directory does not exist or is not a directory: {seed_dir}")
            return _finish()

    with tempfile.TemporaryDirectory(prefix="cook_cleanroom_") as cleanroom_str:
        cleanroom_dir = Path(cleanroom_str)
        protected_seed_hashes: dict[str, tuple[str, str]] = {}
        if seed_dir is not None:
            for root, dirs, filenames in os.walk(seed_dir):
                dirs[:] = [d for d in dirs if d not in CLEANROOM_IGNORE_DIRS]
                rel_dir = Path(root).relative_to(seed_dir)
                target_dir = cleanroom_dir / rel_dir
                target_dir.mkdir(parents=True, exist_ok=True)
                for fname in filenames:
                    if fname.endswith(".pyc"):
                        continue
                    src_f = Path(root) / fname
                    dst_f = target_dir / fname
                    shutil.copy2(src_f, dst_f)
                    rel_p = src_f.relative_to(seed_dir).as_posix()
                    if _is_seed_verifier_file(rel_p, all_immutable_globs):
                        protected_seed_hashes[rel_p.lower()] = (rel_p, _sha256_bytes(src_f.read_bytes()))

        for rel_path, content in sorted(extracted_map.items()):
            cf_rel = rel_path.lower()
            if cf_rel in protected_seed_hashes:
                orig_seed_rel, orig_sha = protected_seed_hashes[cf_rel]
                if not deliverable_path.is_dir() or _sha256_bytes(content.encode("utf-8")) != orig_sha:
                    errors.append(
                        f"[IMMUTABLE_VERIFIER_OVERWRITE] Candidate attempted to overwrite protected seed verifier file {orig_seed_rel!r}."
                    )
                    continue
            elif all_immutable_globs and _matches_immutable_glob(rel_path, all_immutable_globs):
                errors.append(
                    f"[IMMUTABLE_VERIFIER_OVERWRITE] Candidate attempted to write protected --immutable-glob path {rel_path!r}."
                )
                continue

            dest = cleanroom_dir / rel_path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(content, encoding="utf-8")
            sfx = dest.suffix.lower()
            if sfx == ".py":
                try:
                    ast.parse(content, filename=rel_path)
                except SyntaxError as exc:
                    errors.append(f"[SYNTAX_ERROR] {rel_path}:{exc.lineno}: {exc.msg}")
            elif sfx == ".json":
                try:
                    json.loads(content, parse_constant=_reject_nonstandard_json_constant)
                except ValueError as exc:
                    errors.append(f"[INVALID_JSON] [SYNTAX_ERROR] {rel_path}: invalid JSON ({exc})")

        for req in require_files:
            norm_req, req_err = _normalize_relpath(req)
            if req_err or norm_req is None:
                errors.append(req_err or f"[UNSAFE_FILE_PATH] Invalid required file path: {req!r}")
                continue
            if not (cleanroom_dir / norm_req).is_file():
                errors.append(f"[MISSING_REQUIRED_FILE] Required file missing in clean-room: {norm_req}")

        if errors:
            return _finish()

        env = os.environ.copy()
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONNOUSERSITE"] = "1"
        env["PYTHONHASHSEED"] = "0"
        env["PYTHONPATH"] = str(cleanroom_dir)

        for cmd_str in test_cmds:
            stripped_cmd = cmd_str.strip()
            if not stripped_cmd:
                continue
            try:
                tokens = _split_cmd_tokens(stripped_cmd)
            except ValueError as exc:
                errors.append(f"[TEST_CMD_FAILED] Unable to parse command {cmd_str!r}: {exc}")
                test_results.append({"command": cmd_str, "returncode": -1, "stdout": "", "stderr": str(exc), "timed_out": False})
                continue

            exec_args = _build_exec_args(tokens, cleanroom_dir)
            try:
                proc = subprocess.run(
                    exec_args,
                    cwd=str(cleanroom_dir),
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=timeout,
                    shell=False,
                    check=False,
                )
                test_results.append({
                    "command": cmd_str,
                    "returncode": proc.returncode,
                    "stdout": proc.stdout,
                    "stderr": proc.stderr,
                    "timed_out": False,
                })
                if proc.returncode != 0:
                    errors.append(
                        f"[TEST_CMD_FAILED] Command {cmd_str!r} exited with code {proc.returncode}: {(proc.stderr or proc.stdout).strip()[:240]}"
                    )
            except subprocess.TimeoutExpired as exc:
                out_s = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
                err_s = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
                test_results.append({"command": cmd_str, "returncode": -1, "stdout": out_s, "stderr": err_s, "timed_out": True})
                errors.append(f"[TEST_CMD_FAILED] Command {cmd_str!r} timed out after {timeout}s.")
            except OSError as exc:
                test_results.append({"command": cmd_str, "returncode": -1, "stdout": "", "stderr": str(exc), "timed_out": False})
                errors.append(f"[TEST_CMD_FAILED] Command {cmd_str!r} failed to execute: {exc}")

        for orig_seed_rel, orig_sha in protected_seed_hashes.values():
            cr_seed = cleanroom_dir / orig_seed_rel
            if not cr_seed.is_file() or _sha256_bytes(cr_seed.read_bytes()) != orig_sha:
                errors.append(
                    f"[IMMUTABLE_VERIFIER_OVERWRITE] Protected seed verifier file {orig_seed_rel!r} was modified or deleted during clean-room execution."
                )

    return _finish()


def _check_markdown_fence_balance(text: str) -> str | None:
    in_fence = False
    fence_char = ""
    open_fence_len = 0
    for line_no, line in enumerate(text.splitlines(), start=1):
        if not in_fence:
            m_open = FENCE_OPEN_RE.match(line)
            if m_open and m_open.group(1) not in line[m_open.end() :]:
                in_fence = True
                fence_char = m_open.group(1)[0]
                open_fence_len = len(m_open.group(1))
        else:
            if open_fence_len < 4 and FILE_SECTION_HEADER_RE.match(line):
                return f"[UNCLOSED_CODE_FENCE] Code fence opened before line {line_no} was not closed before ### FILE: header."
            close_re = re.compile(rf"^[ \t]{{0,6}}{re.escape(fence_char)}{{{open_fence_len},}}[ \t]*$")
            if close_re.match(line):
                in_fence = False
                fence_char = ""
                open_fence_len = 0
    if in_fence:
        return "[UNCLOSED_CODE_FENCE] Unclosed fenced code block at end of staging deliverable."
    return None


def _verify_immutable_manifest_file(manifest_path: Path, errors: list[str]) -> int:
    if not manifest_path.is_file():
        errors.append(f"[INVALID_IMMUTABLE_MANIFEST] Manifest file not found: {manifest_path}")
        return 0
    try:
        raw = json.loads(
            manifest_path.read_text(encoding="utf-8-sig"),
            parse_constant=_reject_nonstandard_json_constant,
        )
    except (OSError, ValueError) as exc:
        errors.append(f"[INVALID_IMMUTABLE_MANIFEST] Invalid JSON in {manifest_path}: {exc}")
        return 0
    if not isinstance(raw, dict):
        errors.append("[INVALID_IMMUTABLE_MANIFEST] Manifest root must be a JSON object.")
        return 0

    base_dir = Path(raw["base_dir"]) if isinstance(raw.get("base_dir"), str) and raw["base_dir"].strip() else manifest_path.parent
    entries: list[tuple[str, str]] = []
    if isinstance(raw.get("files"), dict):
        for k, v in raw["files"].items():
            if isinstance(k, str) and isinstance(v, str):
                entries.append((k, v))
            else:
                errors.append(f"[INVALID_IMMUTABLE_MANIFEST] Invalid entry {k!r}: {v!r}")
    elif isinstance(raw.get("immutable_files"), list):
        for item in raw["immutable_files"]:
            if isinstance(item, dict) and isinstance(item.get("path"), str) and isinstance(item.get("sha256"), str):
                entries.append((item["path"], item["sha256"]))
            else:
                errors.append(f"[INVALID_IMMUTABLE_MANIFEST] Invalid immutable_files item: {item!r}")
    else:
        for k, v in raw.items():
            if k == "base_dir":
                continue
            if isinstance(k, str) and isinstance(v, str):
                entries.append((k, v))
            else:
                errors.append(f"[INVALID_IMMUTABLE_MANIFEST] Invalid hash mapping for {k!r}.")

    checked = 0
    for raw_p, exp_sha in entries:
        resolved = _resolve_goal_ref_path(raw_p, base_dir)
        checked += 1
        if not resolved.is_file():
            errors.append(f"[IMMUTABLE_FILE_MODIFIED] Immutable file missing on disk: {resolved}")
            continue
        actual_sha = _sha256_bytes(resolved.read_bytes())
        if actual_sha.lower() != exp_sha.strip().lower():
            errors.append(
                f"[IMMUTABLE_FILE_MODIFIED] Immutable file {resolved} SHA-256 mismatch (expected {exp_sha.strip()}, got {actual_sha})."
            )
    return checked


def audit_checkpoint_deliverable(
    staging_path: Path,
    final_path: Path,
    *,
    immutable_manifest: Path | None = None,
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    errors: list[str] = []
    result: dict[str, Any] = {
        "command": "checkpoint-deliverable",
        "staging_file": str(staging_path),
        "target_file": str(final_path),
        "size_bytes": 0,
        "sha256": None,
        "immutable_checked": 0,
        "checkpoint_file": None,
        "passed": False,
        "errors": errors,
    }
    if not staging_path.is_file():
        errors.append(f"[STAGE_FILE_NOT_FOUND] Staging deliverable not found: {staging_path}")
        _record_gate_receipt(receipt_dir, gate="checkpoint-deliverable", target_path=staging_path, passed=False)
        return result

    raw_bytes = staging_path.read_bytes()
    size_bytes = len(raw_bytes)
    result["size_bytes"] = size_bytes
    if size_bytes == 0:
        errors.append(f"[EMPTY_STAGE_DELIVERABLE] Staging deliverable is 0 bytes: {staging_path}")
        _record_gate_receipt(receipt_dir, gate="checkpoint-deliverable", target_path=staging_path, passed=False)
        return result

    sfx = staging_path.suffix.lower()
    if sfx not in BINARY_EXTENSIONS:
        text = raw_bytes.decode("utf-8-sig", errors="replace")
        if sfx in (".md", ".markdown", ".mdx", ".txt", ".rst"):
            fence_err = _check_markdown_fence_balance(text)
            if fence_err:
                errors.append(fence_err)
        elif sfx == ".py":
            try:
                ast.parse(text, filename=staging_path.name)
            except SyntaxError as exc:
                errors.append(f"[SYNTAX_ERROR] {staging_path.name}:{exc.lineno}: {exc.msg}")
        elif sfx == ".json":
            try:
                json.loads(text, parse_constant=_reject_nonstandard_json_constant)
            except ValueError as exc:
                errors.append(f"[INVALID_JSON] {staging_path.name}: {exc}")

    if immutable_manifest is not None:
        result["immutable_checked"] = _verify_immutable_manifest_file(immutable_manifest, errors)

    if errors:
        _record_gate_receipt(receipt_dir, gate="checkpoint-deliverable", target_path=staging_path, passed=False)
        return result

    final_path.parent.mkdir(parents=True, exist_ok=True)
    if staging_path.resolve() != final_path.resolve():
        fd, tmp_name = tempfile.mkstemp(prefix=f".{final_path.name}.", suffix=".ckpt", dir=str(final_path.parent))
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(raw_bytes)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, final_path)
        except BaseException:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            raise

    final_sha = _sha256_bytes(final_path.read_bytes())
    ts_utc = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    ckpt_obj = {
        "staging_path": str(staging_path.resolve()),
        "target_path": str(final_path.resolve()),
        "size_bytes": size_bytes,
        "sha256": final_sha,
        "immutable_checked": result["immutable_checked"],
        "timestamp_utc": ts_utc,
    }
    ckpt_json = json.dumps(ckpt_obj, indent=2) + "\n"
    ckpt_primary = final_path.parent / CHECKPOINT_R1_FILENAME
    _atomic_write_text(ckpt_primary, ckpt_json)
    if receipt_dir is not None and receipt_dir.resolve() != final_path.parent.resolve():
        receipt_dir.mkdir(parents=True, exist_ok=True)
        _atomic_write_text(receipt_dir / CHECKPOINT_R1_FILENAME, ckpt_json)

    result["sha256"] = final_sha
    result["checkpoint_file"] = str(ckpt_primary)
    result["passed"] = True
    _record_gate_receipt(receipt_dir, gate="checkpoint-deliverable", target_path=final_path, passed=True)
    return result


_NOOP_SHELL_PROBE_RE = re.compile(r"^\s*(?:true|false|:|echo(?:\s+.*)?|rem(?:\s+.*)?)\s*$", re.IGNORECASE)


def _is_runnable_probe_cmd(cmd_str: Any) -> tuple[bool, list[str], str]:
    if not isinstance(cmd_str, str) or not cmd_str.strip():
        return False, [], "Probe command is missing or empty."
    s = cmd_str.strip()
    if _NOOP_SHELL_PROBE_RE.match(s) or re.search(r"\|\|\s*true\b", s, re.I) or "--collect-only" in s:
        return False, [], f"Tautological or no-op probe command rejected: {s!r}"
    try:
        tokens = _split_cmd_tokens(s)
    except ValueError as exc:
        return False, [], f"Malformed command syntax {s!r}: {exc}"
    if not tokens:
        return False, [], "Probe command parsed to zero tokens."
    if tokens[0].lower() in ("python", "python3", "python.exe", "python3.exe") and "-c" in tokens:
        c_idx = tokens.index("-c")
        if c_idx + 1 >= len(tokens) or not tokens[c_idx + 1].strip():
            return False, [], "Empty python -c probe rejected."
        try:
            tree = ast.parse(textwrap.dedent(tokens[c_idx + 1]))
            meaningful = [
                n for n in tree.body
                if not isinstance(n, ast.Pass)
                and not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))
            ]
            if not meaningful:
                return False, [], f"No-op python -c probe rejected: {s!r}"
        except SyntaxError as exc:
            return False, [], f"SyntaxError in python -c probe: {exc.msg}"
    return True, tokens, ""


def _exec_probe_tokens(tokens: list[str], cwd_dir: Path, timeout: float) -> tuple[int, str]:
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONNOUSERSITE"] = "1"
    env["PYTHONHASHSEED"] = "0"
    env["PYTHONPATH"] = str(cwd_dir)
    exec_args = _build_exec_args(tokens, cwd_dir)
    try:
        proc = subprocess.run(
            exec_args,
            cwd=str(cwd_dir),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=False,
            check=False,
        )
        detail = (proc.stderr or proc.stdout).strip()[:200]
        return proc.returncode, detail
    except subprocess.TimeoutExpired:
        return -9, f"Timed out after {timeout}s"
    except OSError as exc:
        return -8, str(exc)


def audit_verify_l5_probes(
    probes_path: Path,
    *,
    prune_invalid: bool = False,
    baseline_dir: Path | None = None,
    deliverable_dir: Path | None = None,
    timeout: float = 15.0,
    output_path: Path | None = None,
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    errors: list[str] = []
    surviving: list[dict[str, Any]] = []
    pruned: list[dict[str, Any]] = []
    result: dict[str, Any] = {
        "command": "verify-l5-probes",
        "file": str(probes_path),
        "prune_invalid": prune_invalid,
        "total_probes": 0,
        "surviving_count": 0,
        "pruned_count": 0,
        "surviving_probes": surviving,
        "pruned_probes": pruned,
        "passed": False,
        "errors": errors,
    }
    if not probes_path.is_file():
        errors.append(f"Probes JSON file not found: {probes_path}")
        _record_gate_receipt(receipt_dir, gate="verify-l5-probes", target_path=probes_path, passed=False)
        return result
    try:
        raw_data = json.loads(
            probes_path.read_text(encoding="utf-8-sig"),
            parse_constant=_reject_nonstandard_json_constant,
        )
    except (OSError, ValueError) as exc:
        errors.append(f"Invalid JSON in {probes_path}: {exc}")
        _record_gate_receipt(receipt_dir, gate="verify-l5-probes", target_path=probes_path, passed=False)
        return result

    base_parent = probes_path.parent
    top_bdir = baseline_dir
    top_ddir = deliverable_dir
    if isinstance(raw_data, dict):
        probes_list = raw_data.get("probes")
        if top_bdir is None and isinstance(raw_data.get("baseline_dir"), str):
            top_bdir = _resolve_goal_ref_path(raw_data["baseline_dir"], base_parent)
        for dk in ("deliverable_dir", "target_dir", "mutant_dir", "candidate_dir"):
            if top_ddir is None and isinstance(raw_data.get(dk), str):
                top_ddir = _resolve_goal_ref_path(raw_data[dk], base_parent)
                break
    elif isinstance(raw_data, list):
        probes_list = raw_data
    else:
        errors.append("Probes JSON must be an object with 'probes' list or a JSON array.")
        _record_gate_receipt(receipt_dir, gate="verify-l5-probes", target_path=probes_path, passed=False)
        return result

    if not isinstance(probes_list, list) or len(probes_list) == 0:
        errors.append("[ZERO_SURVIVING_PROBES] Probes list must be a non-empty array.")
        _record_gate_receipt(receipt_dir, gate="verify-l5-probes", target_path=probes_path, passed=False)
        return result

    result["total_probes"] = len(probes_list)
    probe_errors: list[str] = []

    for idx, p_item in enumerate(probes_list, start=1):
        if not isinstance(p_item, dict):
            msg = f"[NON_RUNNABLE_PROBE] Probe[{idx}] must be an object."
            probe_errors.append(msg)
            pruned.append({"index": idx, "reason": msg})
            continue
        pid = str(p_item.get("id") or p_item.get("name") or f"P{idx}")
        cmd_raw = p_item.get("command", p_item.get("cmd", p_item.get("probe_cmd")))
        ok_cmd, cmd_tokens, cmd_err = _is_runnable_probe_cmd(cmd_raw)
        if not ok_cmd:
            msg = f"[NON_RUNNABLE_PROBE] Probe {pid!r}: {cmd_err}"
            probe_errors.append(msg)
            pruned.append({"id": pid, "reason": msg})
            continue

        p_bdir = _resolve_goal_ref_path(p_item["baseline_dir"], base_parent) if isinstance(p_item.get("baseline_dir"), str) else top_bdir
        p_ddir = None
        for dk in ("deliverable_dir", "target_dir", "mutant_dir", "candidate_dir"):
            if isinstance(p_item.get(dk), str):
                p_ddir = _resolve_goal_ref_path(p_item[dk], base_parent)
                break
        if p_ddir is None:
            p_ddir = top_ddir

        base_cmd_override = p_item.get("baseline_cmd", p_item.get("self_oracle_cmd"))
        if isinstance(base_cmd_override, str) and base_cmd_override.strip():
            ok_b, b_toks, b_err = _is_runnable_probe_cmd(base_cmd_override)
            if not ok_b:
                msg = f"[NON_RUNNABLE_PROBE] Probe {pid!r} baseline_cmd invalid: {b_err}"
                probe_errors.append(msg)
                pruned.append({"id": pid, "reason": msg})
                continue
            run_bdir = p_bdir if (p_bdir is not None and p_bdir.is_dir()) else base_parent
            base_rc, base_detail = _exec_probe_tokens(b_toks, run_bdir, timeout)
        elif p_bdir is not None:
            if not p_bdir.is_dir():
                msg = f"[MISSING_BASELINE_ORACLE] Probe {pid!r} baseline_dir does not exist: {p_bdir}"
                probe_errors.append(msg)
                pruned.append({"id": pid, "reason": msg})
                continue
            base_rc, base_detail = _exec_probe_tokens(cmd_tokens, p_bdir, timeout)
        elif "baseline_exit_code" in p_item or "self_oracle_exit_code" in p_item:
            raw_brc = p_item.get("baseline_exit_code", p_item.get("self_oracle_exit_code"))
            if not _is_strict_int(raw_brc):
                msg = f"[BROKEN_PROBE_SELF_ORACLE_FAIL] Probe {pid!r} baseline_exit_code must be integer (got {raw_brc!r})."
                probe_errors.append(msg)
                pruned.append({"id": pid, "reason": msg})
                continue
            base_rc, base_detail = raw_brc, "recorded"
        else:
            msg = f"[MISSING_BASELINE_ORACLE] Probe {pid!r} lacks baseline_dir, baseline_cmd, or baseline_exit_code."
            probe_errors.append(msg)
            pruned.append({"id": pid, "reason": msg})
            continue

        if base_rc != 0:
            msg = f"[BROKEN_PROBE_SELF_ORACLE_FAIL] Probe {pid!r} failed baseline self-oracle (exit {base_rc}: {base_detail})."
            probe_errors.append(msg)
            pruned.append({"id": pid, "reason": msg})
            continue

        deliv_cmd_override = p_item.get("deliverable_cmd", p_item.get("target_cmd", p_item.get("repro_cmd")))
        if isinstance(deliv_cmd_override, str) and deliv_cmd_override.strip():
            ok_d, d_toks, d_err = _is_runnable_probe_cmd(deliv_cmd_override)
            if not ok_d:
                msg = f"[NON_RUNNABLE_PROBE] Probe {pid!r} deliverable_cmd invalid: {d_err}"
                probe_errors.append(msg)
                pruned.append({"id": pid, "reason": msg})
                continue
            run_ddir = p_ddir if (p_ddir is not None and p_ddir.is_dir()) else base_parent
            deliv_rc, _ = _exec_probe_tokens(d_toks, run_ddir, timeout)
        elif p_ddir is not None:
            if not p_ddir.is_dir():
                msg = f"[MISSING_DELIVERABLE_TARGET] Probe {pid!r} deliverable_dir does not exist: {p_ddir}"
                probe_errors.append(msg)
                pruned.append({"id": pid, "reason": msg})
                continue
            deliv_rc, _ = _exec_probe_tokens(cmd_tokens, p_ddir, timeout)
        elif any(k in p_item for k in ("deliverable_exit_code", "target_exit_code", "mutant_exit_code")):
            raw_drc = p_item.get("deliverable_exit_code", p_item.get("target_exit_code", p_item.get("mutant_exit_code")))
            if not _is_strict_int(raw_drc):
                msg = f"[PROBE_DID_NOT_FAIL_DELIVERABLE] Probe {pid!r} deliverable_exit_code must be integer (got {raw_drc!r})."
                probe_errors.append(msg)
                pruned.append({"id": pid, "reason": msg})
                continue
            deliv_rc = raw_drc
        else:
            msg = f"[MISSING_DELIVERABLE_TARGET] Probe {pid!r} lacks deliverable_dir, deliverable_cmd, or deliverable_exit_code."
            probe_errors.append(msg)
            pruned.append({"id": pid, "reason": msg})
            continue

        if deliv_rc == 0:
            msg = f"[PROBE_DID_NOT_FAIL_DELIVERABLE] Probe {pid!r} exited 0 on deliverable (did not reproduce defect)."
            probe_errors.append(msg)
            pruned.append({"id": pid, "reason": msg})
            continue

        enriched = dict(p_item)
        enriched.setdefault("id", pid)
        surviving.append(enriched)

    result["surviving_count"] = len(surviving)
    result["pruned_count"] = len(pruned)

    if prune_invalid:
        dest_p = output_path if output_path is not None else probes_path
        if isinstance(raw_data, dict):
            updated_obj: Any = {**raw_data, "probes": surviving}
        else:
            updated_obj = surviving
        _atomic_write_text(dest_p, json.dumps(updated_obj, indent=2) + "\n")
        if len(surviving) == 0:
            errors.extend(probe_errors)
            errors.append("[ZERO_SURVIVING_PROBES] Zero valid probes survived after --prune-invalid.")
    else:
        errors.extend(probe_errors)
        if len(surviving) == 0 and not errors:
            errors.append("[ZERO_SURVIVING_PROBES] Zero valid probes survived.")

    result["passed"] = len(errors) == 0 and len(surviving) > 0
    _record_gate_receipt(receipt_dir, gate="verify-l5-probes", target_path=output_path or probes_path, passed=result["passed"])
    return result


_META_KEY_LINE_RE = re.compile(
    r"^\s*(?:[-*+]\s+|>\s*)?\*{0,2}(?:model|role|author|proposer|candidate(?:\s*[_-]?id)?|"
    r"lens|agent|worker|provider|thought[ _-]?level|subagent(?:\s*[_-]?id)?|conversation[ _-]?id)"
    r"\*{0,2}\s*:\s*.*$",
    re.IGNORECASE,
)
_PURE_ATTR_HEADING_RE = re.compile(
    r"^\s*#{1,6}\s*(?:candidate\s+[A-Za-z0-9_-]+|proposer\s+[A-Za-z0-9_-]+|draft\s+[A-Za-z0-9_-]+|"
    r"lens\s*:\s*.+|role\s*:\s*.+|model\s*:\s*.+)\s*$",
    re.IGNORECASE,
)
_HEADING_PREFIX_ATTR_RE = re.compile(
    r"^(\s*#{1,6}\s+)(?:candidate\s+[A-Za-z0-9_-]+|proposer\s+[A-Za-z0-9_-]+|draft\s+[A-Za-z0-9_-]+)\s*[:\u2014\u2013-]\s*",
    re.IGNORECASE,
)
_HEADING_SUFFIX_ATTR_RE = re.compile(
    r"\s*[\(\[](?:[^\)\]]*\b(?:gemini-[A-Za-z0-9._-]+|claude-[A-Za-z0-9._-]+|gpt-[A-Za-z0-9._-]+|"
    r"emulated_antigravity|role\s*:|model\s*:|lens\s*:)[^\)\]]*)[\)\]]\s*$",
    re.IGNORECASE,
)
_HTML_ATTR_COMMENT_RE = re.compile(
    r"<!--[^>]*(?:model|role|author|proposer|candidate|lens|agent|provider|gemini-|claude|gpt-)[^>]*-->",
    re.IGNORECASE | re.DOTALL,
)


def _strip_draft_identity_headers(raw_text: str) -> str:
    text = _HTML_ATTR_COMMENT_RE.sub("", raw_text)
    lines = text.splitlines()
    idx = 0
    if lines and lines[0].strip() == "---":
        end_fm = None
        for j in range(1, min(len(lines), 40)):
            if lines[j].strip() in ("---", "..."):
                end_fm = j
                break
        if end_fm is not None:
            kept_fm = [ln for ln in lines[1:end_fm] if not _META_KEY_LINE_RE.match(ln)]
            if kept_fm:
                lines = ["---"] + kept_fm + ["---"] + lines[end_fm + 1 :]
                idx = len(kept_fm) + 2
            else:
                lines = lines[end_fm + 1 :]
                idx = 0

    out_lines: list[str] = []
    in_fence = False
    fence_char = ""
    fence_len = 0
    for i, ln in enumerate(lines):
        if i < idx:
            out_lines.append(ln)
            continue
        if not in_fence:
            m_open = FENCE_OPEN_RE.match(ln)
            if m_open and m_open.group(1) not in ln[m_open.end() :]:
                in_fence = True
                fence_char = m_open.group(1)[0]
                fence_len = len(m_open.group(1))
                out_lines.append(ln)
                continue
            if _META_KEY_LINE_RE.match(ln) or _PURE_ATTR_HEADING_RE.match(ln):
                continue
            if re.match(r"^\s*#{1,6}\s+", ln):
                ln = _HEADING_PREFIX_ATTR_RE.sub(r"\1", ln)
                ln = _HEADING_SUFFIX_ATTR_RE.sub("", ln)
            out_lines.append(ln)
        else:
            if re.match(rf"^[ \t]{{0,6}}{re.escape(fence_char)}{{{fence_len},}}[ \t]*$", ln):
                in_fence = False
                fence_char = ""
                fence_len = 0
            out_lines.append(ln)

    cleaned = "\n".join(out_lines).strip()
    return (cleaned + "\n") if cleaned else ""


def audit_blind_drafts(
    draft_paths: Sequence[Path],
    out_dir: Path,
    *,
    seed: int = 0,
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    errors: list[str] = []
    blind_files: list[str] = []
    result: dict[str, Any] = {
        "command": "blind-drafts",
        "output_dir": str(out_dir),
        "seed": seed,
        "count": 0,
        "blind_files": blind_files,
        "blind_key_file": None,
        "passed": False,
        "errors": errors,
    }
    if not draft_paths:
        errors.append("[MISSING_DRAFTS] At least one draft path is required.")
        return result

    seen_resolved: set[str] = set()
    valid_inputs: list[tuple[Path, str, str]] = []
    for p in draft_paths:
        if not p.is_file():
            errors.append(f"[DRAFT_NOT_FOUND] Draft file not found: {p}")
            continue
        rkey = _norm_path_key(p)
        if rkey in seen_resolved:
            errors.append(f"[DUPLICATE_DRAFT_INPUT] Duplicate draft path provided: {p}")
            continue
        seen_resolved.add(rkey)
        raw_bytes = p.read_bytes()
        if len(raw_bytes) == 0:
            errors.append(f"[EMPTY_DRAFT_FILE] Draft file is 0 bytes: {p}")
            continue
        stripped = _strip_draft_identity_headers(raw_bytes.decode("utf-8-sig", errors="replace"))
        if not stripped.strip():
            errors.append(f"[EMPTY_DRAFT_AFTER_BLINDING] Draft contained only attribution headers: {p}")
            continue
        valid_inputs.append((p, _sha256_bytes(raw_bytes), stripped))

    if errors:
        _record_gate_receipt(receipt_dir, gate="blind-drafts", target_path=out_dir, passed=False)
        return result

    shuffled = list(valid_inputs)
    rng = random.Random(seed)
    rng.shuffle(shuffled)

    out_dir.mkdir(parents=True, exist_ok=True)
    mapping: dict[str, dict[str, Any]] = {}
    order_list: list[dict[str, Any]] = []
    for idx, (src_p, src_sha, blind_body) in enumerate(shuffled, start=1):
        blind_id = f"blind_{idx}"
        blind_name = f"{blind_id}.md"
        dest_f = out_dir / blind_name
        _atomic_write_text(dest_f, blind_body)
        b_sha = _sha256_bytes(dest_f.read_bytes())
        blind_files.append(str(dest_f))
        rec = {
            "blind_id": blind_id,
            "blind_file": blind_name,
            "source_path": str(src_p.resolve()),
            "source_name": src_p.name,
            "source_sha256": src_sha,
            "blind_sha256": b_sha,
        }
        mapping[blind_id] = rec
        order_list.append(rec)

    key_path = out_dir / "blind_key.json"
    key_payload = {
        "seed": seed,
        "count": len(shuffled),
        "mapping": mapping,
        "order": order_list,
    }
    _atomic_write_text(key_path, json.dumps(key_payload, indent=2) + "\n")
    result["count"] = len(shuffled)
    result["blind_key_file"] = str(key_path)
    result["passed"] = True
    _record_gate_receipt(receipt_dir, gate="blind-drafts", target_path=out_dir, passed=True)
    return result


def audit_mutation_check(
    target_path: Path,
    test_cmds: Sequence[str],
    *,
    seed_dir: Path | None = None,
    max_mutants: int = 25,
    min_kill_ratio: float = 0.80,
    timeout: float = 15.0,
    jobs: int = 1,
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    report = _audit_mutation_check_core(
        target_path,
        test_cmds,
        seed_dir=seed_dir,
        max_mutants=max_mutants,
        min_kill_ratio=min_kill_ratio,
        timeout=timeout,
        jobs=jobs,
    )
    _record_gate_receipt(
        receipt_dir,
        gate="mutation-check",
        target_path=target_path,
        passed=report["passed"],
        seed_path=seed_dir,
    )
    return report


def audit_code_hygiene(
    target_path: Path,
    *,
    include_tests: bool = False,
    ignore_rules: Sequence[str] = (),
    fail_on_todo: bool = True,
    command_name: str = "code-hygiene",
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    report = _audit_code_hygiene_core(
        target_path,
        include_tests=include_tests,
        ignore_rules=ignore_rules,
        fail_on_todo=fail_on_todo,
        command_name=command_name,
    )
    _record_gate_receipt(
        receipt_dir,
        gate="code-hygiene",
        target_path=target_path,
        passed=report["passed"],
    )
    return report


def audit_verify_notebook_claims(
    script_path: Path,
    expected_metrics_path: Path,
    *,
    deliverable_path: Path | None = None,
    manifest_path: Path | None = None,
    prior_art_manifest_path: Path | None = None,
    perturb_pct: float = 0.20,
    abs_tol: float = 1e-9,
    rel_tol: float = 0.0,
    high_elasticity_threshold: float = 1.5,
    require_crossover_disclosure: bool = True,
    timeout: float = 20.0,
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    report = verify_notebook_claims.audit_verify_notebook_claims(
        script_path,
        expected_metrics_path,
        deliverable_path=deliverable_path,
        manifest_path=manifest_path,
        prior_art_manifest_path=prior_art_manifest_path,
        perturb_pct=perturb_pct,
        abs_tol=abs_tol,
        rel_tol=rel_tol,
        high_elasticity_threshold=high_elasticity_threshold,
        require_crossover_disclosure=require_crossover_disclosure,
        timeout=timeout,
    )
    _record_gate_receipt(
        receipt_dir,
        gate="verify-notebook-claims",
        target_path=expected_metrics_path,
        passed=report["passed"],
        seed_path=script_path,
    )
    return report


def audit_verify_probe(
    probe_cmd: str | Sequence[str],
    baseline_dir: Path,
    *,
    mutant_dir: Path | None = None,
    auto_mutate: str | Path | None = None,
    max_mutants: int = 3,
    timeout: float = 15.0,
    receipt_out: Path | None = None,
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    report = verify_probe.audit_verify_probe(
        probe_cmd,
        baseline_dir,
        mutant_dir=mutant_dir,
        auto_mutate=auto_mutate,
        max_mutants=max_mutants,
        timeout=timeout,
        receipt_out=receipt_out,
    )
    _record_gate_receipt(
        receipt_dir,
        gate="verify-probe",
        target_path=baseline_dir,
        passed=report["passed"],
        seed_path=mutant_dir,
    )
    return report


def audit_check_benchmark(
    bench_path: Path | dict[str, Any] | None = None,
    *,
    baseline_cmd: str | None = None,
    candidate_cmd: str | None = None,
    cwd: Path | None = None,
    min_trials: int = 5,
    trials: int = 5,
    limiter: str | None = None,
    theoretical_ceiling: float | None = None,
    work_units: int | None = None,
    timeout: float = 30.0,
    out_path: Path | None = None,
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    report = check_benchmark.audit_check_benchmark(
        bench_path,
        baseline_cmd=baseline_cmd,
        candidate_cmd=candidate_cmd,
        cwd=cwd,
        min_trials=min_trials,
        trials=trials,
        limiter=limiter,
        theoretical_ceiling=theoretical_ceiling,
        work_units=work_units,
        timeout=timeout,
        out_path=out_path,
    )
    target_p: Path | str = bench_path if isinstance(bench_path, Path) else (cwd or "<inline>")
    _record_gate_receipt(
        receipt_dir,
        gate="check-benchmark",
        target_path=target_p,
        passed=report["passed"],
    )
    return report


def audit_diff_discriminate(
    candidates: Sequence[str | Path | dict[str, Any]],
    target_module: str,
    *,
    callables: Sequence[str | dict[str, Any]] | None = None,
    seed_inputs: Sequence[dict[str, Any]] | None = None,
    seed: int = 0,
    max_trials_per_callable: int = 48,
    timeout: float = 15.0,
    out_path: Path | None = None,
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    report = tournament_fuse.diff_discriminate(
        candidates,
        target_module,
        callables=callables,
        seed_inputs=seed_inputs,
        seed=seed,
        max_trials_per_callable=max_trials_per_callable,
        timeout=timeout,
        out_path=out_path,
    )
    report["command"] = "diff-discriminate"
    report["passed"] = bool(report.get("ok"))
    first_cand = Path(str(candidates[0])) if candidates and isinstance(candidates[0], (str, Path)) else "<inline>"
    _record_gate_receipt(receipt_dir, gate="diff-discriminate", target_path=first_cand, passed=report["passed"])
    return report


def audit_tournament_fuse(
    primary_dir: str | Path,
    inspiration_dirs: Sequence[str | Path],
    fused_target: str,
    *,
    test_cmd: str | None = None,
    ablate_hunks: bool = False,
    out_manifest_path: Path | None = None,
    out_fused_path: Path | None = None,
    timeout: float = 20.0,
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    report = tournament_fuse.tournament_fuse(
        primary_dir,
        inspiration_dirs,
        fused_target,
        test_cmd=test_cmd,
        ablate_hunks=ablate_hunks,
        out_manifest_path=out_manifest_path,
        out_fused_path=out_fused_path,
        timeout=timeout,
    )
    report["command"] = "tournament-fuse"
    report["passed"] = bool(report.get("ok"))
    _record_gate_receipt(receipt_dir, gate="tournament-fuse", target_path=Path(primary_dir), passed=report["passed"])
    return report


def audit_recite_state(
    goal_source: dict[str, Any] | Path | str,
    *,
    max_tokens: int = 100,
    step_count: int | None = None,
    out_path: Path | None = None,
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    report = recite_and_decisions.recite_state(
        goal_source,
        max_tokens=max_tokens,
        step_count=step_count,
        out_path=out_path,
    )
    report["command"] = "recite-state"
    report["passed"] = bool(report.get("ok"))
    target_p: Path | str = Path(goal_source) if isinstance(goal_source, (str, Path)) else "<inline>"
    _record_gate_receipt(receipt_dir, gate="recite-state", target_path=target_p, passed=report["passed"])
    return report


def audit_log_decision(
    goal_or_dir: Path | str,
    *,
    phase: Any,
    decision: Any,
    rationale: Any,
    evidence_path: Any,
    outcome: Any,
    timestamp_utc: str | None = None,
    require_evidence_exists: bool = False,
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    report = recite_and_decisions.log_decision(
        goal_or_dir,
        phase=phase,
        decision=decision,
        rationale=rationale,
        evidence_path=evidence_path,
        outcome=outcome,
        timestamp_utc=timestamp_utc,
        require_evidence_exists=require_evidence_exists,
    )
    report["command"] = "log-decision"
    report["passed"] = bool(report.get("ok"))
    tsv_p = Path(report["tsv_path"]) if isinstance(report.get("tsv_path"), str) and report["tsv_path"] else Path(goal_or_dir)
    _record_gate_receipt(receipt_dir, gate="log-decision", target_path=tsv_p, passed=report["passed"])
    return report


def audit_check_visual_dom(
    target: Path | str | None = None,
    *,
    receipt_dir: Path | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    report = check_visual_dom.audit_check_visual_dom(target, **kwargs)
    target_p: Path | str = Path(target) if isinstance(target, (str, Path)) and Path(target).exists() else "<inline>"
    _record_gate_receipt(receipt_dir, gate="check-visual-dom", target_path=target_p, passed=report["passed"])
    return report


def audit_check_formal_proof(
    target_path: str | Path,
    *,
    allowed_axioms: Sequence[str] = (),
    allow_native_decide: bool = False,
    build_cmd: str | None = None,
    timeout: float = 30.0,
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    report = check_formal_proof.audit_check_formal_proof(
        target_path,
        allowed_axioms=allowed_axioms,
        allow_native_decide=allow_native_decide,
        build_cmd=build_cmd,
        timeout=timeout,
    )
    _record_gate_receipt(receipt_dir, gate="check-formal-proof", target_path=Path(target_path), passed=report["passed"])
    return report


def audit_check_ml_quant(
    target_path: str | Path,
    *,
    metrics_json: str | Path | dict[str, Any] | None = None,
    require_friction: bool = False,
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    report = check_ml_quant.audit_check_ml_quant(
        target_path,
        metrics_json=metrics_json,
        require_friction=require_friction,
    )
    _record_gate_receipt(receipt_dir, gate="check-ml-quant", target_path=Path(target_path), passed=report["passed"])
    return report


def audit_check_spatial_3d(
    target_path: Path | str | None = None,
    *,
    reference_images: Sequence[Path | str] = (),
    render_sheets: Sequence[Path | str] = (),
    min_mean_y: float = 55.0,
    coplanar_eps: float = 0.005,
    min_overlap_area: float = 0.01,
    opaque_max_transparency: float = 0.95,
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    report = check_spatial_3d.audit_check_spatial_3d(
        target_path,
        reference_images=reference_images,
        render_sheets=render_sheets,
        min_mean_y=min_mean_y,
        coplanar_eps=coplanar_eps,
        min_overlap_area=min_overlap_area,
        opaque_max_transparency=opaque_max_transparency,
    )
    target_p: Path | str = Path(target_path) if target_path is not None else "<inline>"
    _record_gate_receipt(receipt_dir, gate="check-spatial-3d", target_path=target_p, passed=report["passed"])
    return report


def audit_check_keybindings(
    root_dir: str | os.PathLike[str],
    *,
    asset_dirs: Sequence[str | os.PathLike[str]] = (),
    src_dirs: Sequence[str | os.PathLike[str]] = (),
    require_pbr: bool = True,
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    report = asset_and_keybind_audit.audit_assets_and_keybinds(
        root_dir,
        asset_dirs=asset_dirs,
        src_dirs=src_dirs,
        require_pbr=require_pbr,
    )
    report["command"] = "check-keybindings"
    report["passed"] = bool(report.get("ok"))
    report["errors"] = [v.get("message", str(v)) for v in report.get("violations", [])]
    _record_gate_receipt(receipt_dir, gate="check-keybindings", target_path=Path(root_dir), passed=report["passed"])
    return report


def audit_check_uv_pdf(
    *,
    texture_pngs: Sequence[str | Path | bytes] = (),
    contact_sheet_png: str | Path | bytes | None = None,
    spatial_manifest_json: Any = None,
    page_pngs: Sequence[str | Path | bytes] = (),
    border_px: int = 12,
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    report = reconcile_and_encoding_gates.audit_uv_texture_and_pdf_margins(
        texture_pngs=texture_pngs,
        contact_sheet_png=contact_sheet_png,
        spatial_manifest_json=spatial_manifest_json,
        page_pngs=page_pngs,
        border_px=border_px,
    )
    report["command"] = "check-uv-pdf"
    _record_gate_receipt(receipt_dir, gate="check-uv-pdf", target_path="<inline>", passed=report["passed"])
    return report


def audit_host_preflight(
    workspace_dir: str | os.PathLike[str],
    *,
    min_disk_gb: float = 12.0,
    max_path_limit: int = 248,
    check_port: int | None = None,
    fallback_port_range: tuple[int, int] = (8766, 8799),
    candidate_paths: Sequence[str | os.PathLike[str]] = (),
    skill_roots: Sequence[str | os.PathLike[str]] = (),
    repo_license: str | None = "MIT",
    staged_files: Sequence[str | os.PathLike[str]] = (),
    free_disk_gb_override: float | None = None,
    clean_stale_probes: bool = False,
    probe_temp_dir: str | os.PathLike[str] | None = None,
    probe_connector: bool = False,
    connector_health_url: str | None = None,
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    report = host_and_port_preflight.audit_host_preflight(
        workspace_dir,
        min_disk_gb=min_disk_gb,
        max_path_limit=max_path_limit,
        check_port=check_port,
        fallback_port_range=fallback_port_range,
        candidate_paths=candidate_paths,
        skill_roots=skill_roots,
        repo_license=repo_license,
        staged_files=staged_files,
        free_disk_gb_override=free_disk_gb_override,
        clean_stale_probes=clean_stale_probes,
        probe_temp_dir=probe_temp_dir,
        probe_connector=probe_connector,
        connector_health_url=connector_health_url,
    )
    report["command"] = "host-preflight"
    report["passed"] = bool(report.get("ok"))
    report.setdefault("errors", [v.get("message", str(v)) for v in report.get("violations", [])])
    _record_gate_receipt(receipt_dir, gate="host-preflight", target_path=Path(workspace_dir), passed=report["passed"])
    return report


def audit_preflight_port(
    check_port: int | None,
    *,
    fallback_port_range: tuple[int, int] = (8766, 8799),
    host: str = "127.0.0.1",
    timeout_s: float = 0.02,
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    report = host_and_port_preflight.preflight_port(
        check_port,
        fallback_port_range=fallback_port_range,
        host=host,
        timeout_s=timeout_s,
    )
    report["command"] = "preflight-port"
    report["passed"] = bool(report.get("ok"))
    report["errors"] = [v.get("message", str(v)) for v in report.get("violations", [])]
    _record_gate_receipt(receipt_dir, gate="preflight-port", target_path="<inline>", passed=report["passed"], inline_text=str(check_port))
    return report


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
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    report = reconcile_and_encoding_gates.audit_reconcile_ops(
        goal_path,
        live_threads_json=live_threads_json,
        active_subagents_json=active_subagents_json,
        fix_in_place=fix_in_place,
        baseline_goal_path=baseline_goal_path,
        task_graph_path=task_graph_path,
        wave_path=wave_path,
        require_complete=require_complete,
    )
    report["command"] = "reconcile-ops"
    _record_gate_receipt(receipt_dir, gate="reconcile-ops", target_path=Path(goal_path), passed=report["passed"])
    return report


def audit_backlog_sync(
    goal_path: Path | str,
    *,
    adds: Sequence[str] = (),
    reopens: Sequence[str] = (),
    proves: Sequence[str] = (),
    cancels: Sequence[str] = (),
    cancel_evidence: str | None = None,
    evidence_paths: Sequence[str] = (),
    depends_on: Sequence[str] = (),
    requires_runtime: bool = False,
    runtime_verified: bool = False,
    l5_verified: bool = False,
    turn_index: int | None = None,
    baseline_goal_path: Path | str | None = None,
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    report = backlog_guard.sync_backlog(
        goal_path,
        adds=adds,
        reopens=reopens,
        proves=proves,
        cancels=cancels,
        cancel_evidence=cancel_evidence,
        evidence_paths=evidence_paths,
        depends_on=depends_on,
        requires_runtime=requires_runtime,
        runtime_verified=runtime_verified,
        l5_verified=l5_verified,
        turn_index=turn_index,
        baseline_goal_path=baseline_goal_path,
    )
    report["command"] = "backlog-sync"
    report["passed"] = bool(report.get("ok"))
    seed_p = Path(baseline_goal_path) if baseline_goal_path is not None else None
    _record_gate_receipt(
        receipt_dir,
        gate="backlog-sync",
        target_path=Path(goal_path),
        passed=report["passed"],
        seed_path=seed_p,
    )
    return report


def audit_check_backlog(
    goal_path: Path | str,
    *,
    baseline_goal_path: Path | str | None = None,
    task_graph_path: Path | str | None = None,
    wave_path: Path | str | None = None,
    require_complete: bool = False,
    require_verification_lane: bool = False,
    require_runtime_verification: bool = False,
    check_evidence_paths: bool = False,
    cook_mode: bool = False,
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    report = backlog_guard.check_backlog(
        goal_path,
        baseline_goal_source=baseline_goal_path,
        task_graph_source=task_graph_path,
        wave_source=wave_path,
        require_complete=require_complete,
        require_verification_lane=require_verification_lane,
        require_runtime_verification=require_runtime_verification,
        check_evidence_paths=check_evidence_paths,
        cook_mode=cook_mode,
    )
    report["command"] = "check-backlog"
    report["passed"] = bool(report.get("ok"))
    seed_p = Path(baseline_goal_path) if baseline_goal_path is not None else None
    _record_gate_receipt(
        receipt_dir,
        gate="check-backlog",
        target_path=Path(goal_path),
        passed=report["passed"],
        seed_path=seed_p,
    )
    return report


def audit_check_encoding(
    target_path_or_text: str | Path,
    *,
    check_empty_turn: bool = False,
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    report = reconcile_and_encoding_gates.audit_encoding_and_turn_hygiene(
        target_path_or_text,
        check_empty_turn=check_empty_turn,
    )
    report["command"] = "check-encoding"
    is_file = False
    if isinstance(target_path_or_text, Path):
        is_file = target_path_or_text.is_file()
    elif "\n" not in target_path_or_text and "\r" not in target_path_or_text:
        try:
            is_file = Path(target_path_or_text).is_file()
        except OSError:
            is_file = False
    t_path: Path | str = Path(target_path_or_text) if is_file else "<inline>"
    _record_gate_receipt(
        receipt_dir,
        gate="check-encoding",
        target_path=t_path,
        passed=report["passed"],
        inline_text=None if is_file else str(target_path_or_text),
    )
    return report


def audit_check_payload(
    payload_or_transcript: Any,
    *,
    max_chunk_bytes: int = 12288,
    max_turn_write_bytes: int = 49152,
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    actual_input: Any = payload_or_transcript
    target_p: Path | str = "<inline>"
    if isinstance(payload_or_transcript, (str, Path)):
        s_val = str(payload_or_transcript)
        if "\n" not in s_val and "\r" not in s_val and not s_val.lstrip().startswith(("{ ", "{", "[")):
            try:
                cand_p = Path(s_val)
                if cand_p.is_file():
                    actual_input = cand_p
                    target_p = cand_p
            except OSError:
                pass
    report = payload_and_patch_guard.audit_tool_payload_hygiene(
        actual_input,
        max_chunk_bytes=max_chunk_bytes,
        max_turn_write_bytes=max_turn_write_bytes,
    )
    report["command"] = "check-payload"
    report["errors"] = [f"{v['code']} {v['message']}" for v in report.get("violations", [])]
    _record_gate_receipt(
        receipt_dir,
        gate="check-payload",
        target_path=target_p,
        passed=report["passed"],
        inline_text=str(payload_or_transcript) if target_p == "<inline>" else None,
    )
    return report


def audit_check_patch_id(
    author_patch: str | bytes | Path,
    verifier_patch: str | bytes | Path,
    *,
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    def _coerce_patch(val: str | bytes | Path) -> str | bytes | Path:
        if isinstance(val, str) and "\n" not in val and "\r" not in val:
            try:
                cp = Path(val)
                if cp.is_file():
                    return cp
            except OSError:
                pass
        return val

    a_in = _coerce_patch(author_patch)
    v_in = _coerce_patch(verifier_patch)
    report = payload_and_patch_guard.verify_git_patch_id_parity(a_in, v_in)
    report["command"] = "check-patch-id"
    report["errors"] = [f"{v['code']} {v['message']}" for v in report.get("violations", [])]
    t_path: Path | str = a_in if isinstance(a_in, Path) else "<inline>"
    _record_gate_receipt(
        receipt_dir,
        gate="check-patch-id",
        target_path=t_path,
        passed=report["passed"],
        inline_text=str(author_patch) if t_path == "<inline>" else None,
    )
    return report


def audit_check_anchors(
    spec_path: str | Path,
    repo_root: str | Path,
    *,
    statements_path: str | Path | None = None,
    check_git_head: bool = False,
    require_anchors: bool = False,
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    report = spec_anchor_check.audit_spec_code_anchors(
        spec_path,
        repo_root,
        statements_path=statements_path,
        check_git_head=check_git_head,
        require_anchors=require_anchors,
    )
    report["command"] = "check-anchors"
    report["errors"] = [
        f"{v.get('code', '[STALE_SPEC_ANCHOR]')} {v.get('reason', str(v))}"
        for v in report.get("violations", [])
    ]
    t_path: Path | str = Path(spec_path) if isinstance(spec_path, (str, Path)) and Path(spec_path).is_file() else Path(repo_root)
    _record_gate_receipt(receipt_dir, gate="check-anchors", target_path=t_path, passed=report["passed"])
    return report


def audit_check_marker_comments(
    before_source: str | Path,
    after_source: str | Path,
    *,
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    def _load_src(val: str | Path) -> tuple[str, Path | None]:
        if isinstance(val, Path):
            return val.read_text(encoding="utf-8-sig", errors="replace"), val
        if "\n" not in val and "\r" not in val:
            try:
                cp = Path(val)
                if cp.is_file():
                    return cp.read_text(encoding="utf-8-sig", errors="replace"), cp
            except OSError:
                pass
        return val, None

    b_txt, _ = _load_src(before_source)
    a_txt, a_path = _load_src(after_source)
    report = ecosystem_skill_lint.validate_protected_marker_comments(b_txt, a_txt)
    report["command"] = "check-marker-comments"
    report["errors"] = [f"{v['code']} {v['message']}" for v in report.get("violations", [])]
    _record_gate_receipt(
        receipt_dir,
        gate="check-marker-comments",
        target_path=a_path if a_path is not None else "<inline>",
        passed=report["passed"],
        inline_text=a_txt if a_path is None else None,
    )
    return report


def audit_check_settle(
    thread_ids: Sequence[str],
    *,
    state_db: Path | None = None,
    health_source: Any = None,
    probe_live_connector: bool = True,
    require_connector: bool = False,
    cids: Sequence[str] = (),
    tags: Sequence[str] = (),
    tool_call_ttl_s: float = 600.0,
    quiescence_s: float = 5.0,
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    report = settle_guard.check_settle_safety(
        thread_ids,
        state_db=state_db,
        health_source=health_source,
        probe_live_connector=probe_live_connector,
        require_connector=require_connector,
        cids=cids,
        tags=tags,
        tool_call_ttl_s=tool_call_ttl_s,
        quiescence_s=quiescence_s,
    )
    _record_gate_receipt(
        receipt_dir,
        gate="check-settle",
        target_path=state_db if state_db is not None else "<inline>",
        passed=report["passed"],
        inline_text=",".join(thread_ids),
    )
    return report


def audit_settled_fleet(
    *,
    state_db: Path | None = None,
    health_source: Any = None,
    probe_live_connector: bool = True,
    require_connector: bool = False,
    tool_call_ttl_s: float = 600.0,
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    report = settle_guard.audit_settled_threads(
        state_db=state_db,
        health_source=health_source,
        probe_live_connector=probe_live_connector,
        require_connector=require_connector,
        tool_call_ttl_s=tool_call_ttl_s,
    )
    _record_gate_receipt(
        receipt_dir,
        gate="audit-settled",
        target_path=state_db if state_db is not None else "<inline>",
        passed=report["passed"],
        inline_text="audit-settled",
    )
    return report


def _emit(report: dict[str, Any], as_json: bool) -> int:
    if isinstance(sys.stdout, io.TextIOWrapper):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError, LookupError, AttributeError):
            pass

    if as_json:
        print(json.dumps(report, indent=2))
    else:
        status = "PASS" if report["passed"] else "FAIL"
        print(f"[{status}] {report['command']}")
        if report["command"] == "fixture-integrity":
            print(
                f"  lines={report['line_count']} unique={report['unique_line_count']} "
                f"duplicate_ratio={report['duplicate_ratio']:.6f}"
            )
        elif report["command"] == "check-table-parity":
            print(f"  checked_count={report['checked_count']}")
        elif report["command"] == "verify-deliverable":
            print(
                f"  extracted={len(report['extracted_files'])} "
                f"duplicates={len(report['duplicate_files'])} "
                f"tests={len(report['test_results'])}"
            )
        elif report["command"] == "mutation-check":
            print(
                f"  killed={report['mutants_killed']}/{report['mutants_evaluated']} "
                f"ratio={report['mutation_kill_ratio']:.4f}"
            )
        elif report["command"] == "code-hygiene":
            print(f"  files={report['files_scanned']} hazards={report['hazard_count']}")
        elif report["command"] == "checkpoint-deliverable":
            print(f"  size_bytes={report['size_bytes']} sha256={report['sha256']}")
        elif report["command"] == "verify-l5-probes":
            print(f"  surviving={report['surviving_count']}/{report['total_probes']}")
        elif report["command"] == "blind-drafts":
            print(f"  count={report['count']} output_dir={report['output_dir']}")
        elif report["command"] == "recite-state" and report.get("recitation_text"):
            print(report["recitation_text"])
        for err in report.get("errors", []):
            print(f"  - {err}")
    return 0 if report["passed"] else 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    as_json = bool(getattr(args, "json_top", False) or getattr(args, "json_sub", False))

    if args.subcommand == "stop-gate":
        report = audit_stop_gate(
            args.goal_path,
            require_complete=args.require_complete,
            require_deep_optimize=args.require_deep_optimize,
            require_cook_mode=args.require_cook_mode,
            require_exhaustion=args.require_exhaustion,
            require_monotonic_scores=args.require_monotonic_scores,
            require_receipts=args.require_receipts,
            check_evidence_paths=args.check_evidence_paths,
            receipt_dir=args.receipt_dir,
            require_consecutive_clean_passes=args.require_consecutive_clean_passes,
            baseline_goal_path=args.baseline_goal,
            require_thermo_l5=args.require_thermo_l5,
            fast_mode=args.fast_mode,
        )
    elif args.subcommand == "fixture-integrity":
        report = audit_fixture_integrity(
            args.file_path,
            max_duplicate_ratio=args.max_duplicate_ratio,
            min_lines=args.min_lines,
            min_skeletons=args.min_skeletons,
        )
    elif args.subcommand == "check-prose":
        report = audit_check_prose(
            args.target,
            forbid_terms=args.forbid,
            allow_code_emdash=args.allow_code_emdash,
            receipt_dir=args.receipt_dir,
        )
    elif args.subcommand == "check-banner":
        report = audit_check_banner(
            args.text_or_file,
            optional_banner=args.optional_banner,
            receipt_dir=args.receipt_dir,
        )
    elif args.subcommand == "check-table-parity":
        report = audit_check_table_parity(
            args.markdown_path,
            args.metrics_json,
            rel_tol=args.rel_tol,
            abs_tol=args.abs_tol,
            receipt_dir=args.receipt_dir,
        )
    elif args.subcommand == "verify-deliverable":
        combined_req = list(args.require_files) + list(getattr(args, "require_file", []))
        report = audit_verify_deliverable(
            args.deliverable_path,
            seed_dir=args.seed_dir,
            default_filename=args.default_filename,
            test_cmds=args.test_cmd,
            timeout=args.timeout,
            require_files=combined_req,
            immutable_globs=args.immutable_glob,
            receipt_dir=args.receipt_dir,
            single_file_name=args.single_file_name,
            immutable_harness_files=args.immutable_harness_file,
            immutable_manifest=args.immutable_manifest,
        )
    elif args.subcommand == "render-table":
        report = audit_render_table(
            args.metrics_json,
            notes_json_path=args.notes_json,
            precision=args.precision,
            output_path=args.output,
        )
        if not as_json and report["passed"]:
            if isinstance(sys.stdout, io.TextIOWrapper):
                try:
                    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
                except (OSError, ValueError, LookupError, AttributeError):
                    pass
            print(report["markdown"], end="")
            return 0
    elif args.subcommand == "check-contrast":
        report = audit_check_contrast(
            args.target_path,
            min_ratio=args.min_ratio,
            receipt_dir=args.receipt_dir,
        )
    elif args.subcommand == "check-command":
        report = audit_check_command(
            args.command_text,
            max_inline_py_chars=args.max_inline_py_chars,
            max_inline_py_stmts=args.max_inline_py_stmts,
        )
    elif args.subcommand == "init-goal":
        report = audit_init_goal(
            args.goal_path,
            goal_id=args.goal_id,
            objective=args.objective,
            scope_mode=args.scope_mode,
            user_scope_boundary=args.user_scope_boundary,
            context_mode=args.context_mode,
            criteria_texts=args.criterion,
            max_recursion_depth=args.max_recursion_depth,
            allow_reset=args.allow_reset,
        )
    elif args.subcommand == "close-goal":
        report = audit_close_goal(
            args.goal_path,
            baseline=args.baseline,
            best=args.best,
            skeptic_model=args.skeptic_model,
            skeptic_thought=args.skeptic_thought,
            skeptic_cmds=args.skeptic_cmd,
            round_summaries=args.round_summary,
            default_evidence=args.evidence,
            stop_outcome=args.stop_outcome,
            require_receipts=args.require_receipts,
            check_evidence_paths=args.check_evidence_paths,
            require_monotonic_scores=args.require_monotonic_scores,
            receipt_dir=args.receipt_dir,
        )
    elif args.subcommand == "mutation-check":
        report = audit_mutation_check(
            args.target_path,
            args.test_cmd,
            seed_dir=args.seed_dir,
            max_mutants=args.max_mutants,
            min_kill_ratio=args.min_kill_ratio,
            timeout=args.timeout,
            jobs=args.jobs,
            receipt_dir=args.receipt_dir,
        )
    elif args.subcommand in ("code-hygiene", "silent-hazard"):
        report = audit_code_hygiene(
            args.target,
            include_tests=args.include_tests,
            ignore_rules=args.ignore_rule,
            fail_on_todo=not args.no_fail_on_todo,
            command_name="code-hygiene",
            receipt_dir=args.receipt_dir,
        )
    elif args.subcommand == "checkpoint-deliverable":
        report = audit_checkpoint_deliverable(
            args.staging_path,
            args.final_path,
            immutable_manifest=args.immutable_manifest,
            receipt_dir=args.receipt_dir,
        )
    elif args.subcommand == "verify-l5-probes":
        report = audit_verify_l5_probes(
            args.probes_path,
            prune_invalid=args.prune_invalid,
            baseline_dir=args.baseline_dir,
            deliverable_dir=args.deliverable_dir,
            timeout=args.timeout,
            output_path=args.output,
            receipt_dir=args.receipt_dir,
        )
    elif args.subcommand == "blind-drafts":
        report = audit_blind_drafts(
            args.draft_paths,
            args.out_dir,
            seed=args.seed,
            receipt_dir=args.receipt_dir,
        )
    elif args.subcommand == "verify-notebook-claims":
        s_path = args.script_opt or args.script_pos
        m_path = args.expected_metrics_opt or args.expected_metrics_pos
        if s_path is None or m_path is None:
            parser.error("verify-notebook-claims requires --script and --expected-metrics (or positional script and metrics paths).")
            return 1
        report = audit_verify_notebook_claims(
            s_path,
            m_path,
            deliverable_path=args.deliverable,
            manifest_path=args.manifest,
            prior_art_manifest_path=args.prior_art_manifest,
            perturb_pct=args.perturb_pct,
            abs_tol=args.abs_tol,
            rel_tol=args.rel_tol,
            high_elasticity_threshold=args.high_elasticity_threshold,
            require_crossover_disclosure=args.require_crossover_disclosure,
            timeout=args.timeout,
            receipt_dir=args.receipt_dir,
        )
    elif args.subcommand == "verify-probe":
        b_dir = args.baseline_dir_opt or args.baseline_dir_pos
        if b_dir is None or not args.probe_cmd:
            parser.error("verify-probe requires --probe-cmd and --baseline-dir (or positional baseline_dir).")
            return 1
        report = audit_verify_probe(
            args.probe_cmd,
            b_dir,
            mutant_dir=args.mutant_dir,
            auto_mutate=args.auto_mutate,
            max_mutants=args.max_mutants,
            timeout=args.timeout,
            receipt_out=args.receipt_out,
            receipt_dir=args.receipt_dir,
        )
    elif args.subcommand == "check-benchmark":
        b_path = args.bench_json_opt or args.bench_path
        report = audit_check_benchmark(
            b_path,
            baseline_cmd=args.baseline_cmd,
            candidate_cmd=args.candidate_cmd,
            cwd=args.cwd,
            min_trials=args.min_trials,
            trials=args.trials,
            limiter=args.limiter,
            theoretical_ceiling=args.theoretical_ceiling,
            work_units=args.work_units,
            timeout=args.timeout,
            out_path=args.out,
            receipt_dir=args.receipt_dir,
        )
    elif args.subcommand == "diff-discriminate":
        cands = list(args.candidates_opt) + list(args.candidates_pos)
        seed_in = None
        if args.seed_inputs is not None and args.seed_inputs.is_file():
            seed_in = json.loads(args.seed_inputs.read_text(encoding="utf-8-sig"))
        report = audit_diff_discriminate(
            cands,
            args.target_module,
            callables=args.callables,
            seed_inputs=seed_in,
            seed=args.seed,
            max_trials_per_callable=args.max_trials,
            timeout=args.timeout,
            out_path=args.out,
            receipt_dir=args.receipt_dir,
        )
    elif args.subcommand == "tournament-fuse":
        prim = args.primary_opt or args.primary_pos
        if prim is None:
            parser.error("tournament-fuse requires --primary (or positional primary_dir).")
            return 1
        report = audit_tournament_fuse(
            prim,
            args.inspirations,
            args.fused_target,
            test_cmd=args.test_cmd,
            ablate_hunks=args.ablate_hunks,
            out_manifest_path=args.out_manifest,
            out_fused_path=args.out_fused,
            timeout=args.timeout,
            receipt_dir=args.receipt_dir,
        )
    elif args.subcommand == "recite-state":
        g_src = args.goal_opt or args.goal_pos or Path("goal.json")
        report = audit_recite_state(
            g_src,
            max_tokens=args.max_tokens,
            step_count=args.step_count,
            out_path=args.out,
            receipt_dir=args.receipt_dir,
        )
    elif args.subcommand == "log-decision":
        g_dir = args.goal_opt or args.goal_or_dir
        report = audit_log_decision(
            g_dir,
            phase=args.phase,
            decision=args.decision,
            rationale=args.rationale,
            evidence_path=args.evidence_path,
            outcome=args.outcome,
            timestamp_utc=args.timestamp_utc,
            require_evidence_exists=args.require_evidence_exists,
            receipt_dir=args.receipt_dir,
        )
    elif args.subcommand == "check-visual-dom":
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
            receipt_dir=args.receipt_dir,
        )
    elif args.subcommand == "check-formal-proof":
        report = audit_check_formal_proof(
            args.target_path,
            allowed_axioms=args.allowed_axioms,
            allow_native_decide=args.allow_native_decide,
            build_cmd=args.build_cmd,
            timeout=args.timeout,
            receipt_dir=args.receipt_dir,
        )
    elif args.subcommand == "check-ml-quant":
        report = audit_check_ml_quant(
            args.target_path,
            metrics_json=args.metrics_json,
            require_friction=args.require_friction,
            receipt_dir=args.receipt_dir,
        )
    elif args.subcommand == "check-spatial-3d":
        report = audit_check_spatial_3d(
            args.target_path,
            reference_images=args.reference_images,
            render_sheets=args.render_sheets,
            min_mean_y=args.min_mean_y,
            coplanar_eps=args.coplanar_eps,
            min_overlap_area=args.min_overlap_area,
            opaque_max_transparency=args.opaque_max_transparency,
            receipt_dir=args.receipt_dir,
        )
    elif args.subcommand in ("check-keybindings", "check-assets"):
        report = audit_check_keybindings(
            args.root_dir,
            asset_dirs=args.asset_dirs,
            src_dirs=args.src_dirs,
            require_pbr=not args.no_require_pbr,
            receipt_dir=args.receipt_dir,
        )
    elif args.subcommand == "check-uv-pdf":
        report = audit_check_uv_pdf(
            texture_pngs=args.textures,
            contact_sheet_png=args.contact_sheet,
            spatial_manifest_json=args.spatial_manifest,
            page_pngs=args.page_pngs,
            border_px=args.border_px,
            receipt_dir=args.receipt_dir,
        )
    elif args.subcommand == "host-preflight":
        report = audit_host_preflight(
            args.workspace_dir,
            min_disk_gb=args.min_disk_gb,
            max_path_limit=args.max_path_limit,
            check_port=args.check_port,
            fallback_port_range=(args.fallback_port_range[0], args.fallback_port_range[1]),
            candidate_paths=args.candidate_paths,
            skill_roots=args.skill_roots,
            repo_license=args.repo_license,
            staged_files=args.staged_files,
            free_disk_gb_override=args.free_disk_gb_override,
            clean_stale_probes=args.clean_stale_probes,
            probe_temp_dir=args.probe_temp_dir,
            probe_connector=args.probe_connector,
            connector_health_url=args.connector_health_url,
            receipt_dir=args.receipt_dir,
        )
    elif args.subcommand == "preflight-port":
        report = audit_preflight_port(
            args.port,
            fallback_port_range=(args.fallback_port_range[0], args.fallback_port_range[1]),
            host=args.host,
            timeout_s=args.timeout_s,
            receipt_dir=args.receipt_dir,
        )
    elif args.subcommand == "reconcile-ops":
        report = audit_reconcile_ops(
            args.goal_path,
            live_threads_json=args.live_threads,
            active_subagents_json=args.active_subagents,
            fix_in_place=args.fix_in_place,
            baseline_goal_path=args.baseline_goal,
            task_graph_path=args.task_graph,
            wave_path=args.wave,
            require_complete=args.require_complete,
            receipt_dir=args.receipt_dir,
        )
    elif args.subcommand == "check-encoding":
        report = audit_check_encoding(
            args.target,
            check_empty_turn=args.check_empty_turn,
            receipt_dir=args.receipt_dir,
        )
    elif args.subcommand == "check-payload":
        report = audit_check_payload(
            args.payload_or_transcript,
            max_chunk_bytes=args.max_chunk_bytes,
            max_turn_write_bytes=args.max_turn_write_bytes,
            receipt_dir=args.receipt_dir,
        )
    elif args.subcommand == "check-patch-id":
        report = audit_check_patch_id(
            args.author_patch,
            args.verifier_patch,
            receipt_dir=args.receipt_dir,
        )
    elif args.subcommand == "check-anchors":
        r_root = args.repo_root_opt if args.repo_root_opt is not None else args.repo_root
        report = audit_check_anchors(
            args.spec_path,
            r_root,
            statements_path=args.statements_path,
            check_git_head=args.check_git_head,
            require_anchors=args.require_anchors,
            receipt_dir=args.receipt_dir,
        )
    elif args.subcommand == "check-marker-comments":
        report = audit_check_marker_comments(
            args.before_source,
            args.after_source,
            receipt_dir=args.receipt_dir,
        )
    elif args.subcommand == "check-settle":
        report = audit_check_settle(
            list(args.thread_ids) + list(args.thread_ids_opt),
            state_db=args.state_db,
            health_source=args.health_json,
            probe_live_connector=not bool(args.no_connector),
            require_connector=bool(args.require_connector),
            cids=list(args.cids or []),
            tags=list(args.tags or []),
            tool_call_ttl_s=float(args.tool_call_ttl_s),
            quiescence_s=float(args.quiescence_s),
            receipt_dir=args.receipt_dir,
        )
    elif args.subcommand == "audit-settled":
        db_arg = args.state_db_opt if args.state_db_opt is not None else args.state_db_pos
        report = audit_settled_fleet(
            state_db=db_arg,
            health_source=args.health_json,
            probe_live_connector=not bool(args.no_connector),
            require_connector=bool(args.require_connector),
            tool_call_ttl_s=float(args.tool_call_ttl_s),
            receipt_dir=args.receipt_dir,
        )
    elif args.subcommand in ("backlog-sync", "sync-backlog"):
        report = backlog_guard.sync_backlog(
            args.goal_path,
            adds=list(args.adds or ()),
            priority=getattr(args, "priority", None),
            directives=list(getattr(args, "directives", None) or ()),
            reopens=list(args.reopens or ()),
            proves=list(args.proves or ()),
            cancels=list(args.cancels or ()),
            cancel_evidence=args.cancel_evidence,
            evidence_paths=list(args.evidence_paths or ()),
            depends_on=list(args.depends_on or ()),
            criteria_ids=list(getattr(args, "criteria_ids", None) or ()),
            requires_runtime=bool(args.requires_runtime),
            runtime_verified=bool(args.runtime_verified),
            l5_verified=bool(args.l5_verified),
            turn_index=args.turn_index,
            baseline_goal_path=args.baseline_goal,
            subcommand=args.subcommand,
        )
        _record_gate_receipt(args.receipt_dir, gate="backlog-sync", target_path=args.goal_path, passed=bool(report.get("passed")))
    elif args.subcommand == "check-backlog":
        report = audit_check_backlog(
            args.goal_path,
            baseline_goal_path=args.baseline_goal,
            task_graph_path=args.task_graph,
            wave_path=args.wave,
            require_complete=args.require_complete,
            require_verification_lane=args.require_verification_lane,
            require_runtime_verification=args.require_runtime_verification,
            check_evidence_paths=args.check_evidence_paths,
            cook_mode=args.cook_mode,
            receipt_dir=args.receipt_dir,
        )
    elif args.subcommand == "l0-plan":
        if args.task and args.plan_path is None:
            tm = l0_and_tools_guard.match_local_skills_and_mcp(args.task, skills_dir=args.skills_dir, mcp_dir=args.mcp_dir)
            report = {"command": "l0-plan", "passed": True, **tm, "errors": []}
        elif args.plan_path is None or not args.plan_path.is_file():
            report = {"command": "l0-plan", "passed": False, "errors": [f"[MISSING_PLAN_PATH] File not found: {args.plan_path}"]}
        else:
            pdata = json.loads(args.plan_path.read_text(encoding="utf-8-sig"))
            mutated = False
            if args.refs:
                pdata["prior_art_refs"] = list(dict.fromkeys([*(pdata.get("prior_art_refs") or []), *args.refs]))
                mutated = True
            if args.query:
                pdata["l0_queries"] = list(dict.fromkeys([*(pdata.get("l0_queries") or []), *args.query]))
                mutated = True
            if args.required:
                pdata["research_benefit_pct"] = max(int(pdata.get("research_benefit_pct", 1) or 1), 1)
                mutated = True
            if args.no_research_rationale:
                pdata["self_contained_local"] = True
                pdata["no_research_rationale"] = str(args.no_research_rationale)
                mutated = True
            if mutated:
                _atomic_write_text(args.plan_path, json.dumps(pdata, indent=2) + "\n")
            l0r = l0_and_tools_guard.evaluate_l0_research_gate(pdata, repo_root=args.repo or args.plan_path.parent, skills_dir=args.skills_dir, mcp_dir=args.mcp_dir)
            _record_gate_receipt(args.receipt_dir, gate="l0-plan", target_path=args.plan_path, passed=l0r["passed"])
            report = {"command": "l0-plan", **l0r}
    elif args.subcommand == "thermo-audit":
        report = thermo_l5_audit.run_thermo_subcommand(args, for_cook_audit=True)
        rec_target, _ = thermo_l5_audit.resolve_thermo_target(args)
        _record_gate_receipt(
            args.receipt_dir,
            gate="thermo-audit",
            target_path=rec_target if rec_target is not None else Path("."),
            passed=bool(report["passed"]),
        )
    else:
        parser.error(f"Unknown subcommand: {args.subcommand}")
        return 1

    return _emit(report, as_json=as_json)


if __name__ == "__main__":
    sys.exit(main())
