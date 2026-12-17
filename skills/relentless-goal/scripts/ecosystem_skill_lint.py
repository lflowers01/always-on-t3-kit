"""63-Skill Ecosystem, server.asar Frontmatter & Precedence Linter."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Iterable

FORBIDDEN_PSTACK_NAMES = frozenset({
    "poteto-mode",
    "setup-pstack",
    "worker.md",
    "poteto-agent.md",
    "session-start",
    "session-start.sh",
    "session-start-context.md",
    "session-start-agy.md",
    "pre-bash",
})

GPL_SKILL_NAMES = frozenset({
    "formal-verify",
    "setup",
    "agent-formal-verify",
})

_STRICT_FRONTMATTER_RE = re.compile(
    rb"^---(?:\r?\n)(?P<body>.*?)(?:\r?\n)---(?:\r?\n|$)",
    re.DOTALL,
)

_PONYTAIL_MARKER_RE = re.compile(
    r"(?:^|\s)(?:#|//)\s*ponytail:\s*(?P<content>\S.*?)$",
    re.MULTILINE,
)

_SOURCE_READ_AT_RE = re.compile(
    r"Source read at\s+(?P<sha>[0-9a-fA-F]{6,64})"
)


def _is_strict_bool(value: Any) -> bool:
    return isinstance(value, bool)


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _has_control_chars(text: str) -> bool:
    for ch in text:
        code = ord(ch)
        if code < 32 or code == 127:
            return True
    return False


def _record_violation(
    violations: list[dict[str, str]],
    code: str,
    skill: str,
    path: str,
    message: str,
) -> None:
    violations.append({
        "code": code,
        "skill": skill,
        "path": str(path),
        "message": message,
    })


def validate_protected_marker_comments(
    before_source: str,
    after_source: str,
) -> dict[str, Any]:
    """Verify that # ponytail: / // ponytail: debt markers and Source read at <sha> tokens are preserved."""
    if not isinstance(before_source, str) or not isinstance(after_source, str):
        raise TypeError("before_source and after_source must be strings")

    before_ponytail = [
        m.group("content").strip()
        for m in _PONYTAIL_MARKER_RE.finditer(before_source)
    ]
    after_ponytail_set = {
        m.group("content").strip()
        for m in _PONYTAIL_MARKER_RE.finditer(after_source)
    }

    before_shas = [
        f"Source read at {m.group('sha')}"
        for m in _SOURCE_READ_AT_RE.finditer(before_source)
    ]
    after_shas_set = {
        f"Source read at {m.group('sha')}"
        for m in _SOURCE_READ_AT_RE.finditer(after_source)
    }

    deleted_markers: list[str] = []
    violations: list[dict[str, str]] = []

    for marker in before_ponytail:
        if marker not in after_ponytail_set:
            label = f"ponytail: {marker}"
            deleted_markers.append(label)
            _record_violation(
                violations,
                "[PROTECTED_MARKER_COMMENT_DELETED]",
                "<source>",
                "<source>",
                f"Protected ponytail debt marker deleted: {label}",
            )

    for sha_marker in before_shas:
        if sha_marker not in after_shas_set:
            deleted_markers.append(sha_marker)
            _record_violation(
                violations,
                "[PROTECTED_MARKER_COMMENT_DELETED]",
                "<source>",
                "<source>",
                f"Protected formal verification sync header deleted: {sha_marker}",
            )

    return {
        "ok": len(violations) == 0,
        "passed": len(violations) == 0,
        "deleted_markers": deleted_markers,
        "violations": violations,
        "violation_codes": [v["code"] for v in violations],
    }


check_comment_preservation = validate_protected_marker_comments


def _discover_skill_dirs(
    skill_dirs: str | Path | Iterable[str | Path],
) -> list[tuple[Path, bool]]:
    """Return list of (skill_dir_path, parent_implies_codex)."""
    if isinstance(skill_dirs, (str, Path)):
        raw_items = [skill_dirs]
    elif isinstance(skill_dirs, Iterable):
        raw_items = list(skill_dirs)
    else:
        raise TypeError("skill_dirs must be a path or iterable of paths")

    discovered: list[tuple[Path, bool]] = []
    seen: set[str] = set()

    for item in raw_items:
        if not isinstance(item, (str, Path)):
            raise TypeError("Each entry in skill_dirs must be a str or Path")
        p = Path(item)
        p_str = str(p)
        parent_codex = ".codex" in p.parts or ".codex" in p_str.replace("\\", "/").split("/")

        if p.is_symlink():
            if p_str not in seen:
                seen.add(p_str)
                discovered.append((p, parent_codex))
            continue

        if not p.exists():
            if p_str not in seen:
                seen.add(p_str)
                discovered.append((p, parent_codex))
            continue

        skill_md = p / "SKILL.md"
        if skill_md.exists() or skill_md.is_symlink() or p.name in FORBIDDEN_PSTACK_NAMES:
            if p_str not in seen:
                seen.add(p_str)
                discovered.append((p, parent_codex))
            continue

        if p.is_dir():
            skills_sub = p / "skills"
            scan_dir = skills_sub if (skills_sub.is_dir() and not skills_sub.is_symlink() and not (skills_sub / "SKILL.md").exists()) else p
            children = sorted(scan_dir.iterdir(), key=lambda c: c.name)
            found_sub = False
            for child in children:
                if child.name.startswith(".") and child.name not in FORBIDDEN_PSTACK_NAMES:
                    continue
                if child.is_symlink() or child.is_dir() or child.name in FORBIDDEN_PSTACK_NAMES:
                    found_sub = True
                    c_str = str(child)
                    if c_str not in seen:
                        seen.add(c_str)
                        discovered.append((child, parent_codex))
            if not found_sub and p_str not in seen:
                seen.add(p_str)
                discovered.append((p, parent_codex))

    return discovered


def _check_symlinks_in_skill(skill_dir: Path, skill_name: str, violations: list[dict[str, str]]) -> bool:
    """Check if skill_dir or any child inside it is a symlink. Returns True if skill_dir itself is a broken/unreadable symlink."""
    found_symlink = False
    if skill_dir.is_symlink():
        _record_violation(
            violations,
            "[SYMLINKED_SKILL_PATH]",
            skill_name,
            str(skill_dir),
            f"Skill directory '{skill_name}' is a symlink.",
        )
        found_symlink = True

    if not skill_dir.exists() or not skill_dir.is_dir():
        return found_symlink

    stack = [skill_dir]
    while stack:
        current = stack.pop()
        try:
            entries = sorted(os.scandir(current), key=lambda e: e.name)
        except OSError as exc:
            _record_violation(
                violations,
                "[SYMLINKED_SKILL_PATH]",
                skill_name,
                str(current),
                f"Unable to scan skill directory '{current}': {exc}",
            )
            continue
        for entry in entries:
            entry_path = Path(entry.path)
            if entry.is_symlink():
                _record_violation(
                    violations,
                    "[SYMLINKED_SKILL_PATH]",
                    skill_name,
                    str(entry_path),
                    f"Symlinked file or directory inside skill '{skill_name}': {entry.name}",
                )
            elif entry.is_dir(follow_symlinks=False):
                stack.append(entry_path)

    return found_symlink


def _check_pstack_router_or_hook(
    skill_dir: Path,
    skill_name: str,
    skill_md_text: str | None,
    violations: list[dict[str, str]],
) -> None:
    if skill_name in FORBIDDEN_PSTACK_NAMES:
        _record_violation(
            violations,
            "[FORBIDDEN_PSTACK_ROUTER_OR_HOOK]",
            skill_name,
            str(skill_dir),
            f"Forbidden pstack router/hook entry '{skill_name}'.",
        )

    if skill_dir.exists() and skill_dir.is_dir():
        stack = [skill_dir]
        while stack:
            curr = stack.pop()
            try:
                entries = sorted(os.scandir(curr), key=lambda e: e.name)
            except OSError:
                continue
            for entry in entries:
                if entry.name in FORBIDDEN_PSTACK_NAMES:
                    _record_violation(
                        violations,
                        "[FORBIDDEN_PSTACK_ROUTER_OR_HOOK]",
                        skill_name,
                        entry.path,
                        f"Forbidden pstack file or hook '{entry.name}' inside '{skill_name}'.",
                    )
                if entry.is_dir(follow_symlinks=False):
                    stack.append(Path(entry.path))

    if skill_md_text is not None:
        forbidden_patterns = (
            "../poteto-mode/",
            "poteto-mode",
            "worker.md",
            "poteto-agent.md",
            "SessionStart",
            "session-start",
        )
        for pat in forbidden_patterns:
            if pat in skill_md_text:
                _record_violation(
                    violations,
                    "[FORBIDDEN_PSTACK_ROUTER_OR_HOOK]",
                    skill_name,
                    str(skill_dir / "SKILL.md"),
                    f"SKILL.md in '{skill_name}' contains forbidden pstack reference '{pat}'.",
                )
                break


def _check_gpl_in_mit_stage(
    skill_dir: Path,
    skill_name: str,
    skill_md_text: str | None,
    is_mit_public_stage: bool,
    violations: list[dict[str, str]],
) -> None:
    if not is_mit_public_stage:
        return

    if skill_name in GPL_SKILL_NAMES:
        _record_violation(
            violations,
            "[GPL_SKILL_IN_MIT_REPO]",
            skill_name,
            str(skill_dir),
            f"GPL skill '{skill_name}' is not allowed in MIT public stage.",
        )
        return

    if skill_md_text is not None and ("GPL-3.0" in skill_md_text or "GPL-3.0-only" in skill_md_text):
        _record_violation(
            violations,
            "[GPL_SKILL_IN_MIT_REPO]",
            skill_name,
            str(skill_dir / "SKILL.md"),
            f"Skill '{skill_name}' declares GPL-3.0 in SKILL.md inside MIT public stage.",
        )
        return

    if skill_dir.exists() and skill_dir.is_dir():
        for lic_name in ("LICENSE", "LICENSE.md", "LICENSE.txt", "COPYING"):
            lic_path = skill_dir / lic_name
            if lic_path.exists() and lic_path.is_file():
                try:
                    lic_text = lic_path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                if "GPL-3.0" in lic_text or "GNU GENERAL PUBLIC LICENSE" in lic_text:
                    _record_violation(
                        violations,
                        "[GPL_SKILL_IN_MIT_REPO]",
                        skill_name,
                        str(lic_path),
                        f"Skill '{skill_name}' has a GPL-3.0 license file in MIT public stage.",
                    )
                    return


def _is_valid_single_line_quoted(raw_val: str) -> bool:
    val = raw_val.strip()
    if len(val) < 3:
        return False
    if "\n" in val or "\r" in val:
        return False
    quote = val[0]
    if quote not in ('"', "'"):
        return False
    if val[-1] != quote:
        return False
    inner = val[1:-1].strip()
    return len(inner) > 0


def _audit_frontmatter(
    skill_dir: Path,
    skill_name: str,
    raw_bytes: bytes,
    max_frontmatter_bytes: int,
    is_mit_public_stage: bool,
    violations: list[dict[str, str]],
) -> None:
    skill_md_path = str(skill_dir / "SKILL.md")
    match = _STRICT_FRONTMATTER_RE.match(raw_bytes)
    if match is None:
        _record_violation(
            violations,
            "[MISSING_OR_MALFORMED_FRONTMATTER]",
            skill_name,
            skill_md_path,
            f"SKILL.md in '{skill_name}' is missing strict --- YAML frontmatter.",
        )
        return

    fm_bytes = match.group(0)
    body_bytes = match.group("body")
    if len(fm_bytes) > max_frontmatter_bytes or len(body_bytes) > max_frontmatter_bytes:
        _record_violation(
            violations,
            "[FRONTMATTER_TOO_LARGE]",
            skill_name,
            skill_md_path,
            f"SKILL.md frontmatter in '{skill_name}' exceeds {max_frontmatter_bytes} bytes ({len(fm_bytes)} bytes).",
        )

    try:
        body_text = body_bytes.decode("utf-8")
    except UnicodeDecodeError:
        _record_violation(
            violations,
            "[MISSING_OR_MALFORMED_FRONTMATTER]",
            skill_name,
            skill_md_path,
            f"SKILL.md frontmatter in '{skill_name}' is not valid UTF-8.",
        )
        return

    lines = body_text.splitlines()
    fields: dict[str, str] = {}
    multiline_keys: set[str] = set()
    current_key: str | None = None

    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if line[0] in (" ", "\t"):
            if current_key is not None:
                multiline_keys.add(current_key)
            continue
        if ":" not in line:
            _record_violation(
                violations,
                "[MISSING_OR_MALFORMED_FRONTMATTER]",
                skill_name,
                skill_md_path,
                f"Malformed frontmatter line in '{skill_name}': {line!r}",
            )
            return
        key_part, val_part = line.split(":", 1)
        key = key_part.strip()
        val = val_part.strip()
        if not key:
            _record_violation(
                violations,
                "[MISSING_OR_MALFORMED_FRONTMATTER]",
                skill_name,
                skill_md_path,
                f"Empty key in frontmatter of '{skill_name}'.",
            )
            return
        fields[key] = val
        current_key = key
        if val in ("|", ">", "|-", ">-", "|+", ">+", ""):
            multiline_keys.add(key)

    if "user-invocable" in fields:
        ui_val = fields["user-invocable"].strip("'\"").lower()
        if ui_val == "false":
            _record_violation(
                violations,
                "[FORBIDDEN_USER_INVOCABLE_FALSE]",
                skill_name,
                skill_md_path,
                f"SKILL.md in '{skill_name}' sets forbidden user-invocable: false.",
            )

    if "disable-model-invocation" in fields:
        dmi_val = fields["disable-model-invocation"].strip("'\"").lower()
        if dmi_val == "true":
            _record_violation(
                violations,
                "[FORBIDDEN_DISABLE_MODEL_INVOCATION]",
                skill_name,
                skill_md_path,
                f"SKILL.md in '{skill_name}' sets forbidden disable-model-invocation: true.",
            )

    if is_mit_public_stage and "license" in fields:
        lic_val = fields["license"].strip("'\"").upper()
        if "GPL" in lic_val:
            _record_violation(
                violations,
                "[GPL_SKILL_IN_MIT_REPO]",
                skill_name,
                skill_md_path,
                f"SKILL.md frontmatter in '{skill_name}' declares GPL license '{fields['license']}'.",
            )

    raw_name = fields.get("name")
    if raw_name is None:
        _record_violation(
            violations,
            "[SKILL_NAME_MISMATCH]",
            skill_name,
            skill_md_path,
            f"SKILL.md in '{skill_name}' is missing required 'name' field.",
        )
    else:
        parsed_name = raw_name.strip("'\"")
        name_bytes_len = len(parsed_name.encode("utf-8"))
        if (
            not parsed_name
            or name_bytes_len > 256
            or "/" in parsed_name
            or "\\" in parsed_name
            or _has_control_chars(parsed_name)
            or parsed_name != skill_name
        ):
            _record_violation(
                violations,
                "[SKILL_NAME_MISMATCH]",
                skill_name,
                skill_md_path,
                f"SKILL.md name '{parsed_name}' is invalid or does not match folder '{skill_name}'.",
            )

    raw_desc = fields.get("description")
    if (
        raw_desc is None
        or "description" in multiline_keys
        or not _is_valid_single_line_quoted(raw_desc)
    ):
        _record_violation(
            violations,
            "[INVALID_SKILL_DESCRIPTION]",
            skill_name,
            skill_md_path,
            f"SKILL.md in '{skill_name}' must have a non-empty single-line quoted description.",
        )


def _check_openai_yaml(
    skill_dir: Path,
    skill_name: str,
    require_openai_yaml: bool,
    parent_implies_codex: bool,
    violations: list[dict[str, str]],
) -> None:
    openai_yaml = skill_dir / "agents" / "openai.yaml"
    exists = openai_yaml.exists() and openai_yaml.is_file()
    must_check = exists or require_openai_yaml or parent_implies_codex

    if not must_check:
        return

    if not exists:
        _record_violation(
            violations,
            "[MISSING_OR_INVALID_OPENAI_YAML]",
            skill_name,
            str(openai_yaml),
            f"Required agents/openai.yaml is missing in '{skill_name}'.",
        )
        return

    try:
        content = openai_yaml.read_text(encoding="utf-8")
    except OSError as exc:
        _record_violation(
            violations,
            "[MISSING_OR_INVALID_OPENAI_YAML]",
            skill_name,
            str(openai_yaml),
            f"Unable to read agents/openai.yaml in '{skill_name}': {exc}",
        )
        return

    has_true = False
    has_false = False
    for line in content.splitlines():
        stripped = line.split("#", 1)[0].strip()
        if not stripped:
            continue
        if stripped.startswith("allow_implicit_invocation:"):
            val = stripped.split(":", 1)[1].strip().strip("'\"").lower()
            if val == "true":
                has_true = True
            elif val == "false":
                has_false = True

    if has_false or not has_true:
        _record_violation(
            violations,
            "[MISSING_OR_INVALID_OPENAI_YAML]",
            skill_name,
            str(openai_yaml),
            f"agents/openai.yaml in '{skill_name}' must set allow_implicit_invocation: true.",
        )


def audit_skill_ecosystem(
    skill_dirs: str | Path | Iterable[str | Path],
    *,
    is_mit_public_stage: bool = False,
    require_openai_yaml: bool = False,
    max_frontmatter_bytes: int = 65536,
    before_source: str | None = None,
    after_source: str | None = None,
    only_skills: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Audit a skill directory or collection of skill directories against SKILLS-4 and P-stack rules."""
    if not _is_strict_bool(is_mit_public_stage):
        raise TypeError("is_mit_public_stage must be a strict bool")
    if not _is_strict_bool(require_openai_yaml):
        raise TypeError("require_openai_yaml must be a strict bool")
    if not _is_strict_int(max_frontmatter_bytes) or max_frontmatter_bytes <= 0:
        raise TypeError("max_frontmatter_bytes must be a positive strict int (not bool)")

    discovered = _discover_skill_dirs(skill_dirs)
    if only_skills:
        allow_s = {s.strip() for s in only_skills if isinstance(s, str) and s.strip()}
        if allow_s:
            discovered = [(d, pc) for d, pc in discovered if d.name in allow_s]
    checked_skills: list[str] = []
    violations: list[dict[str, str]] = []

    for skill_dir, parent_implies_codex in discovered:
        skill_name = skill_dir.name
        checked_skills.append(skill_name)

        _check_symlinks_in_skill(skill_dir, skill_name, violations)

        if skill_name in FORBIDDEN_PSTACK_NAMES and (not skill_dir.exists() or skill_dir.is_file()):
            _check_pstack_router_or_hook(skill_dir, skill_name, None, violations)
            continue

        skill_md = skill_dir / "SKILL.md"
        raw_bytes: bytes | None = None
        skill_md_text: str | None = None

        if skill_md.exists() and skill_md.is_file():
            try:
                raw_bytes = skill_md.read_bytes()
                skill_md_text = raw_bytes.decode("utf-8", errors="replace")
            except OSError as exc:
                _record_violation(
                    violations,
                    "[MISSING_OR_MALFORMED_FRONTMATTER]",
                    skill_name,
                    str(skill_md),
                    f"Failed to read SKILL.md in '{skill_name}': {exc}",
                )
        else:
            _record_violation(
                violations,
                "[MISSING_OR_MALFORMED_FRONTMATTER]",
                skill_name,
                str(skill_md),
                f"SKILL.md is missing in skill directory '{skill_name}'.",
            )

        _check_pstack_router_or_hook(skill_dir, skill_name, skill_md_text, violations)
        _check_gpl_in_mit_stage(skill_dir, skill_name, skill_md_text, is_mit_public_stage, violations)

        if raw_bytes is not None:
            _audit_frontmatter(
                skill_dir,
                skill_name,
                raw_bytes,
                max_frontmatter_bytes,
                is_mit_public_stage,
                violations,
            )

        _check_openai_yaml(
            skill_dir,
            skill_name,
            require_openai_yaml,
            parent_implies_codex,
            violations,
        )

    if before_source is not None or after_source is not None:
        if before_source is None or after_source is None:
            raise ValueError("Both before_source and after_source must be provided together")
        comment_res = validate_protected_marker_comments(before_source, after_source)
        violations.extend(comment_res["violations"])

    return {
        "ok": len(violations) == 0,
        "passed": len(violations) == 0,
        "checked_skills_count": len(checked_skills),
        "checked_skills": checked_skills,
        "violations": violations,
        "violation_codes": [v["code"] for v in violations],
    }
