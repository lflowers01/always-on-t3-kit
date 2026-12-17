"""Spec-to-code anchor and SHA-256 statements freeze verifier."""

from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path
import re
import subprocess
from typing import Any, Dict, List, Optional, Set, Tuple, Union

STALE_SPEC_ANCHOR_CODE = "[STALE_SPEC_ANCHOR]"
STATEMENTS_MISMATCH_TAG = "[STATEMENTS_HASH_MISMATCH]"

_SOURCE_READ_LINE_RE = re.compile(
    r"Source\s+read\s+at(?:\s+(?P<token>[^\s,;:)\]`\"']+))?",
    re.IGNORECASE,
)
_VALID_HEX_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")
_SHA256_HEX_RE = re.compile(r"\b([0-9a-fA-F]{64})\b")

_ALLOWED_CODE_EXTS = frozenset(
    {
        ".py",
        ".pyi",
        ".ts",
        ".tsx",
        ".js",
        ".jsx",
        ".mjs",
        ".cjs",
        ".rs",
        ".lean",
        ".tla",
        ".go",
        ".c",
        ".cc",
        ".cpp",
        ".h",
        ".hpp",
        ".java",
        ".kt",
        ".rb",
        ".sh",
        ".ps1",
        ".sql",
        ".toml",
        ".yaml",
        ".yml",
        ".json",
        ".md",
        ".txt",
    }
)

_ANCHOR_CANDIDATE_RE = re.compile(
    r"(?:"
    r"(?:@anchor|Anchor:)\s*`?(?P<explicit>[A-Za-z0-9_./\\-]+\.[A-Za-z0-9_]+(?::[A-Za-z_][A-Za-z0-9_.]*)?(?:#L\d+(?:-L?\d+)?)?)`?"
    r"|`(?P<backtick>[A-Za-z0-9_./\\-]+\.[A-Za-z0-9_]+(?::[A-Za-z_][A-Za-z0-9_.]*)?(?:#L\d+(?:-L?\d+)?)?)`"
    r"|\[(?P<bracket>[A-Za-z0-9_./\\-]+\.[A-Za-z0-9_]+(?::[A-Za-z_][A-Za-z0-9_.]*)?(?:#L\d+(?:-L?\d+)?)?)\](?!\()"
    r"|(?<![A-Za-z0-9_./\\:`\[-])(?P<bare>[A-Za-z0-9_./\\-]+\.[A-Za-z0-9_]+(?::[A-Za-z_][A-Za-z0-9_.]+(?:#L\d+(?:-L?\d+)?)?|#L\d+(?:-L?\d+)?))"
    r")"
)

_PARSED_ANCHOR_RE = re.compile(
    r"^(?P<path>[A-Za-z0-9_./\\-]+\.[A-Za-z0-9_]+)"
    r"(?::(?P<symbol>[A-Za-z_][A-Za-z0-9_.]*))?"
    r"(?:#L(?P<start>\d+)(?:-(?:L)?(?P<end>\d+))?)?$"
)

_STATEMENT_DECL_RE = re.compile(
    r"^\s*(?:pub\s+|private\s+|protected\s+|noncomputable\s+)*"
    r"(?P<kind>theorem|lemma|invariant|axiom|prop|property|definition|def)\s+"
    r"(?P<name>[A-Za-z_][A-Za-z0-9_'.]*)\s*(?P<rest>.*)$",
    re.IGNORECASE,
)

_TLA_INVARIANT_RE = re.compile(
    r"^\s*(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*==\s*(?P<rhs>.+)$"
)


def _validate_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise TypeError(f"{name} must be a bool, got {type(value).__name__}")
    return value


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _load_spec_text_and_path(
    spec_path: Union[str, Path],
) -> Tuple[str, Optional[Path]]:
    if isinstance(spec_path, Path):
        if not spec_path.exists() or not spec_path.is_file():
            raise FileNotFoundError(f"Spec file does not exist: {spec_path}")
        return spec_path.read_text(encoding="utf-8", errors="replace"), spec_path
    if isinstance(spec_path, str):
        if "\n" not in spec_path and "\r" not in spec_path and len(spec_path) < 4096:
            candidate = Path(spec_path)
            if candidate.exists() and candidate.is_file():
                return candidate.read_text(encoding="utf-8", errors="replace"), candidate
            if not any(tok in spec_path for tok in ("Source read at", "#L", "@anchor", "Anchor:")):
                if candidate.suffix.lower() in {".tla", ".lean", ".md", ".txt", ".spec"}:
                    raise FileNotFoundError(f"Spec file does not exist: {spec_path}")
        return spec_path, None
    raise TypeError(f"spec_path must be str or Path, got {type(spec_path).__name__}")


def _run_git(repo_root: Path, *args: str) -> Tuple[int, str, str]:
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), *args],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, "", str(exc)


def _has_git_repo(repo_root: Path) -> bool:
    if (repo_root / ".git").exists():
        return True
    rc, out, _ = _run_git(repo_root, "rev-parse", "--is-inside-work-tree")
    return rc == 0 and out == "true"


def _verify_commit_sha(
    repo_root: Path,
    sha: str,
    *,
    check_git_head: bool,
    referenced_rel_paths: Sequence[str],
) -> Tuple[bool, str]:
    commits_json = repo_root / ".commits.json"
    if commits_json.is_file():
        try:
            meta = json.loads(commits_json.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            return False, f"Invalid .commits.json metadata: {exc}"
        valid_commits = meta.get("commits", [])
        head_commit = meta.get("head")
        modified_since = set(meta.get("modified_files", []))
        matched = [
            c for c in valid_commits if isinstance(c, str) and c.lower().startswith(sha.lower())
        ]
        if not matched:
            return False, f"Commit {sha} not found in repository metadata."
        resolved = matched[0]
        if check_git_head and head_commit and resolved.lower() != str(head_commit).lower():
            ancestors = [str(a).lower() for a in meta.get("ancestors_of_head", [head_commit])]
            if resolved.lower() not in ancestors:
                return False, f"Commit {sha} is not an ancestor of HEAD ({head_commit})."
        for rel in referenced_rel_paths:
            if rel in modified_since:
                return False, f"Tracked file '{rel}' modified since commit {sha}."
        return True, f"Resolved commit {resolved}"

    if not _has_git_repo(repo_root):
        return False, f"Repository root '{repo_root}' is not a git repository; cannot verify commit {sha}."

    rc, obj_type, _ = _run_git(repo_root, "cat-file", "-t", f"{sha}^{{commit}}")
    if rc != 0 or obj_type != "commit":
        return False, f"Commit {sha} does not resolve to a valid commit in {repo_root}."

    if check_git_head:
        rc_anc, _, _ = _run_git(repo_root, "merge-base", "--is-ancestor", sha, "HEAD")
        if rc_anc != 0:
            return False, f"Commit {sha} is not an ancestor of HEAD in {repo_root}."

    for rel in referenced_rel_paths:
        rc_diff, diff_out, _ = _run_git(repo_root, "diff", "--name-only", sha, "HEAD", "--", rel)
        if rc_diff == 0 and diff_out.strip():
            return False, f"Tracked file '{rel}' has drifted between {sha} and HEAD."
        rc_wt, wt_out, _ = _run_git(repo_root, "status", "--porcelain", "--", rel)
        if rc_wt == 0 and wt_out.strip():
            return False, f"Tracked file '{rel}' has uncommitted working-tree modifications since {sha}."

    return True, f"Verified git commit {sha}"


def _collect_python_symbols(source_text: str) -> Dict[str, Tuple[int, int]]:
    tree = ast.parse(source_text)
    symbols: Dict[str, Tuple[int, int]] = {}

    def _node_span(node: ast.AST) -> Tuple[int, int]:
        start = getattr(node, "lineno", 1)
        end = getattr(node, "end_lineno", start)
        decorator_list = getattr(node, "decorator_list", None)
        if decorator_list:
            dec_starts = [getattr(d, "lineno", start) for d in decorator_list]
            if dec_starts:
                start = min(start, min(dec_starts))
        return (start, max(start, end))

    def _visit_body(body: List[ast.stmt], prefix: str = "") -> None:
        for stmt in body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                qual = f"{prefix}.{stmt.name}" if prefix else stmt.name
                symbols[qual] = _node_span(stmt)
                if isinstance(stmt, ast.ClassDef):
                    _visit_body(stmt.body, qual)
                else:
                    _visit_body(stmt.body, qual)
            elif isinstance(stmt, ast.Assign):
                span = _node_span(stmt)
                for target in stmt.targets:
                    if isinstance(target, ast.Name):
                        qual = f"{prefix}.{target.id}" if prefix else target.id
                        symbols[qual] = span
            elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                qual = f"{prefix}.{stmt.target.id}" if prefix else stmt.target.id
                symbols[qual] = _node_span(stmt)

    _visit_body(tree.body)
    return symbols


def _verify_non_python_symbol(
    source_text: str,
    symbol: str,
    line_range: Optional[Tuple[int, int]],
) -> Tuple[bool, str]:
    lines = source_text.splitlines()
    total_lines = len(lines)
    leaf_symbol = symbol.split(".")[-1]
    pattern = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(leaf_symbol)}(?![A-Za-z0-9_])")

    if line_range is not None:
        start, end = line_range
        if start < 1 or end < start or end > total_lines:
            return (
                False,
                f"Line range #L{start}-L{end} out of bounds for file with {total_lines} lines.",
            )
        window = "\n".join(lines[start - 1 : end])
        if not pattern.search(window):
            return (
                False,
                f"Symbol '{symbol}' not found within anchored range #L{start}-L{end}.",
            )
        return True, f"Found symbol '{symbol}' in #L{start}-L{end}"

    if not pattern.search(source_text):
        return False, f"Symbol '{symbol}' not found in file."
    return True, f"Found symbol '{symbol}'"


def _extract_code_anchors(spec_text: str) -> List[Dict[str, Any]]:
    extracted: List[Dict[str, Any]] = []
    seen: Set[str] = set()

    for match in _ANCHOR_CANDIDATE_RE.finditer(spec_text):
        raw = (
            match.group("explicit")
            or match.group("backtick")
            or match.group("bracket")
            or match.group("bare")
        )
        if not raw:
            continue
        raw = raw.strip()
        if "://" in raw or raw.startswith(("http:", "https:", "file:")):
            continue
        parsed = _PARSED_ANCHOR_RE.match(raw)
        if parsed is None:
            continue
        rel_path = parsed.group("path").replace("\\", "/")
        symbol = parsed.group("symbol")
        start_s = parsed.group("start")
        end_s = parsed.group("end")

        suffix = Path(rel_path).suffix.lower()
        if suffix not in _ALLOWED_CODE_EXTS:
            continue
        if symbol is None and start_s is None and match.group("explicit") is None:
            continue

        line_range: Optional[Tuple[int, int]] = None
        if start_s is not None:
            start_i = int(start_s)
            end_i = int(end_s) if end_s is not None else start_i
            line_range = (start_i, end_i)

        key = f"{rel_path}:{symbol or ''}#{line_range or ''}"
        if key in seen:
            continue
        seen.add(key)
        extracted.append(
            {
                "raw": raw,
                "path": rel_path,
                "symbol": symbol,
                "line_range": line_range,
            }
        )
    return extracted


def compute_spec_statements_digest(spec_text: str) -> Tuple[str, List[str]]:
    """Extract formal theorem/lemma/invariant declarations from spec_text and return (sha256_hex, statements)."""
    if not isinstance(spec_text, str):
        raise TypeError("spec_text must be a str")
    statements: List[str] = []
    for line in spec_text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(("#", "//", "--", "\\*", "(*")):
            continue
        m_decl = _STATEMENT_DECL_RE.match(stripped)
        if m_decl is not None:
            kind = m_decl.group("kind").lower()
            name = m_decl.group("name")
            rest = m_decl.group("rest").strip()
            for sep in (":=", "where", "by"):
                if f" {sep}" in rest:
                    rest = rest.split(f" {sep}", 1)[0].strip()
                elif rest.endswith(sep):
                    rest = rest[: -len(sep)].strip()
            normalized = re.sub(r"\s+", " ", f"{kind} {name} {rest}".strip())
            statements.append(normalized)
            continue
        m_tla = _TLA_INVARIANT_RE.match(stripped)
        if m_tla is not None:
            name = m_tla.group("name")
            rhs = re.sub(r"\s+", " ", m_tla.group("rhs").strip())
            if name not in {"Init", "Next", "Spec", "Vars", "vars"}:
                statements.append(f"operator {name} == {rhs}")

    if statements:
        canonical = "\n".join(statements)
    else:
        canonical = "\n".join(
            re.sub(r"\s+", " ", ln.strip())
            for ln in spec_text.splitlines()
            if ln.strip()
        )
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return digest, statements


def _verify_statements_freeze(
    spec_text: str,
    statements_file: Path,
) -> Tuple[bool, str]:
    try:
        raw_content = statements_file.read_text(encoding="utf-8", errors="replace").strip()
    except OSError as exc:
        return False, f"{STATEMENTS_MISMATCH_TAG} Unable to read statements file '{statements_file}': {exc}"

    if not raw_content:
        return False, f"{STATEMENTS_MISMATCH_TAG} Statements file '{statements_file}' is empty."

    computed_digest, extracted_stmts = compute_spec_statements_digest(spec_text)
    full_spec_digest = hashlib.sha256(spec_text.encode("utf-8")).hexdigest()
    normalized_spec_digest = hashlib.sha256(
        "\n".join(ln.strip() for ln in spec_text.splitlines() if ln.strip()).encode("utf-8")
    ).hexdigest()

    if raw_content.startswith("{"):
        try:
            data = json.loads(raw_content)
        except ValueError as exc:
            return False, f"{STATEMENTS_MISMATCH_TAG} Malformed JSON in '{statements_file}': {exc}"
        expected_hash = (
            data.get("sha256")
            or data.get("hash")
            or data.get("digest")
            or data.get("statements_sha256")
        )
        expected_stmts = data.get("statements")
        if isinstance(expected_stmts, list):
            norm_expected = [re.sub(r"\s+", " ", str(s).strip()) for s in expected_stmts]
            if norm_expected != extracted_stmts:
                return (
                    False,
                    f"{STATEMENTS_MISMATCH_TAG} Frozen statements list in '{statements_file.name}' "
                    f"({norm_expected}) does not match spec declarations ({extracted_stmts}).",
                )
        if isinstance(expected_hash, str):
            eh = expected_hash.strip().lower()
            if eh not in {
                computed_digest.lower(),
                full_spec_digest.lower(),
                normalized_spec_digest.lower(),
            }:
                return (
                    False,
                    f"{STATEMENTS_MISMATCH_TAG} Frozen SHA-256 '{eh}' in '{statements_file.name}' "
                    f"does not match spec digest '{computed_digest}'.",
                )
        return True, f"Verified .statements JSON freeze ({computed_digest[:12]})"

    sha_matches = _SHA256_HEX_RE.findall(raw_content)
    non_comment_lines = [
        ln.strip()
        for ln in raw_content.splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    if sha_matches:
        valid_digests = {
            computed_digest.lower(),
            full_spec_digest.lower(),
            normalized_spec_digest.lower(),
        }
        for line_stmt in extracted_stmts:
            valid_digests.add(hashlib.sha256(line_stmt.encode("utf-8")).hexdigest().lower())
        if not all(h.lower() in valid_digests for h in sha_matches):
            return (
                False,
                f"{STATEMENTS_MISMATCH_TAG} Recorded SHA-256 {sha_matches[0]} in '{statements_file.name}' "
                f"mismatches current spec statements digest {computed_digest}.",
            )
        return True, f"Verified .statements SHA-256 digest ({sha_matches[0][:12]})"

    norm_file_lines = [re.sub(r"\s+", " ", ln) for ln in non_comment_lines]
    if norm_file_lines != extracted_stmts:
        return (
            False,
            f"{STATEMENTS_MISMATCH_TAG} Frozen declarations in '{statements_file.name}' "
            f"({norm_file_lines}) mismatch current spec declarations ({extracted_stmts}).",
        )
    return True, f"Verified .statements declarations ({len(extracted_stmts)} items)"


def audit_spec_code_anchors(
    spec_path: Union[str, Path],
    repo_root: Union[str, Path],
    *,
    statements_path: Optional[Union[str, Path]] = None,
    check_git_head: bool = False,
    require_anchors: bool = False,
) -> Dict[str, Any]:
    """Verify Source read at <sha> headers, file:symbol#Lstart-Lend anchors, and .statements SHA-256 freezes."""
    _validate_bool(check_git_head, "check_git_head")
    _validate_bool(require_anchors, "require_anchors")

    if not isinstance(repo_root, (str, Path)):
        raise TypeError(f"repo_root must be str or Path, got {type(repo_root).__name__}")
    root_path = Path(repo_root).resolve()
    if not root_path.exists() or not root_path.is_dir():
        raise FileNotFoundError(f"repo_root directory does not exist: {repo_root}")

    spec_text, resolved_spec_file = _load_spec_text_and_path(spec_path)

    checked_anchors: List[str] = []
    violations: List[Dict[str, str]] = []

    code_anchors = _extract_code_anchors(spec_text)
    referenced_rel_paths: List[str] = []

    for anchor_info in code_anchors:
        raw_anchor = anchor_info["raw"]
        rel_path_str = anchor_info["path"]
        symbol = anchor_info["symbol"]
        line_range = anchor_info["line_range"]
        checked_anchors.append(raw_anchor)

        rel_parts = Path(rel_path_str).parts
        if ".." in rel_parts or rel_path_str.startswith(("/", "\\")):
            violations.append(
                {
                    "code": STALE_SPEC_ANCHOR_CODE,
                    "anchor": raw_anchor,
                    "reason": f"Anchor path '{rel_path_str}' attempts path traversal outside repo_root.",
                }
            )
            continue

        candidate_file = (root_path / rel_path_str).resolve()
        try:
            candidate_file.relative_to(root_path)
        except ValueError:
            violations.append(
                {
                    "code": STALE_SPEC_ANCHOR_CODE,
                    "anchor": raw_anchor,
                    "reason": f"Resolved path '{candidate_file}' escapes repo_root '{root_path}'.",
                }
            )
            continue

        if not candidate_file.exists() or not candidate_file.is_file():
            violations.append(
                {
                    "code": STALE_SPEC_ANCHOR_CODE,
                    "anchor": raw_anchor,
                    "reason": f"Target file '{rel_path_str}' does not exist in repo_root.",
                }
            )
            continue

        referenced_rel_paths.append(rel_path_str)
        try:
            file_text = candidate_file.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            violations.append(
                {
                    "code": STALE_SPEC_ANCHOR_CODE,
                    "anchor": raw_anchor,
                    "reason": f"Unable to read '{rel_path_str}': {exc}",
                }
            )
            continue

        file_lines = file_text.splitlines()
        total_lines = len(file_lines)

        if line_range is not None:
            start_line, end_line = line_range
            if start_line < 1 or end_line < start_line or end_line > total_lines:
                violations.append(
                    {
                        "code": STALE_SPEC_ANCHOR_CODE,
                        "anchor": raw_anchor,
                        "reason": (
                            f"Line range #L{start_line}-L{end_line} is out of bounds "
                            f"for '{rel_path_str}' ({total_lines} lines)."
                        ),
                    }
                )
                continue

        if symbol is not None:
            if candidate_file.suffix.lower() in {".py", ".pyi"}:
                try:
                    py_symbols = _collect_python_symbols(file_text)
                except SyntaxError as exc:
                    violations.append(
                        {
                            "code": STALE_SPEC_ANCHOR_CODE,
                            "anchor": raw_anchor,
                            "reason": f"SyntaxError parsing Python file '{rel_path_str}': {exc}",
                        }
                    )
                    continue

                if symbol not in py_symbols:
                    violations.append(
                        {
                            "code": STALE_SPEC_ANCHOR_CODE,
                            "anchor": raw_anchor,
                            "reason": f"Python AST symbol '{symbol}' not found in '{rel_path_str}'.",
                        }
                    )
                    continue

                sym_start, sym_end = py_symbols[symbol]
                if line_range is not None:
                    req_start, req_end = line_range
                    if sym_end < req_start or sym_start > req_end:
                        violations.append(
                            {
                                "code": STALE_SPEC_ANCHOR_CODE,
                                "anchor": raw_anchor,
                                "reason": (
                                    f"Python symbol '{symbol}' spans lines {sym_start}-{sym_end}, "
                                    f"drifted outside anchored #L{req_start}-L{req_end}."
                                ),
                            }
                        )
                        continue
            else:
                ok_sym, reason_sym = _verify_non_python_symbol(file_text, symbol, line_range)
                if not ok_sym:
                    violations.append(
                        {
                            "code": STALE_SPEC_ANCHOR_CODE,
                            "anchor": raw_anchor,
                            "reason": reason_sym,
                        }
                    )
                    continue

    for m_src in _SOURCE_READ_LINE_RE.finditer(spec_text):
        token = (m_src.group("token") or "").strip()
        anchor_label = f"Source read at {token}".strip()
        checked_anchors.append(anchor_label)
        if not token or not _VALID_HEX_SHA_RE.match(token):
            violations.append(
                {
                    "code": STALE_SPEC_ANCHOR_CODE,
                    "anchor": anchor_label,
                    "reason": f"Malformed or non-hex commit SHA in '{anchor_label}'.",
                }
            )
            continue

        ok_sha, sha_reason = _verify_commit_sha(
            root_path,
            token,
            check_git_head=check_git_head,
            referenced_rel_paths=referenced_rel_paths,
        )
        if not ok_sha:
            violations.append(
                {
                    "code": STALE_SPEC_ANCHOR_CODE,
                    "anchor": anchor_label,
                    "reason": sha_reason,
                }
            )

    resolved_statements_path: Optional[Path] = None
    if statements_path is not None:
        if not isinstance(statements_path, (str, Path)):
            raise TypeError("statements_path must be str or Path")
        resolved_statements_path = Path(statements_path)
    elif resolved_spec_file is not None:
        sidecar_1 = Path(f"{resolved_spec_file}.statements")
        sidecar_2 = resolved_spec_file.with_suffix(".statements")
        if sidecar_1.exists() and sidecar_1.is_file():
            resolved_statements_path = sidecar_1
        elif sidecar_2.exists() and sidecar_2.is_file():
            resolved_statements_path = sidecar_2

    if resolved_statements_path is not None:
        stmt_label = f"statements:{resolved_statements_path.name}"
        checked_anchors.append(stmt_label)
        if not resolved_statements_path.exists() or not resolved_statements_path.is_file():
            violations.append(
                {
                    "code": STALE_SPEC_ANCHOR_CODE,
                    "anchor": stmt_label,
                    "reason": f"{STATEMENTS_MISMATCH_TAG} Statements file '{resolved_statements_path}' does not exist.",
                }
            )
        else:
            ok_stmt, stmt_reason = _verify_statements_freeze(spec_text, resolved_statements_path)
            if not ok_stmt:
                violations.append(
                    {
                        "code": STALE_SPEC_ANCHOR_CODE,
                        "anchor": stmt_label,
                        "reason": stmt_reason,
                    }
                )

    if require_anchors and len(checked_anchors) == 0:
        violations.append(
            {
                "code": STALE_SPEC_ANCHOR_CODE,
                "anchor": "<spec>",
                "reason": "Spec contains zero verifiable commit, code, or .statements anchors.",
            }
        )

    return {
        "ok": len(violations) == 0,
        "passed": len(violations) == 0,
        "anchors_checked": len(checked_anchors),
        "checked_anchors": checked_anchors,
        "violations": violations,
        "violation_codes": [v["code"] for v in violations],
    }
