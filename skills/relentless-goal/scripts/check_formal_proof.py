#!/usr/bin/env python3
"""Pure-stdlib formal proof and state-machine integrity verifier."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any, Sequence

FORMAL_EXTENSIONS = frozenset({".lean", ".tla", ".cfg", ".v", ".log", ".out", ".txt"})
IGNORED_DIRS = frozenset(
    {".git", "__pycache__", "node_modules", ".venv", "venv", ".lake", "build"}
)

# Lean 4 / Coq proof holes
LEAN_PROOF_HOLE_RE = re.compile(r"(?<![\w.'])(?:sorry|admit|oops)(?![\w'])")
COQ_PROOF_HOLE_RE = re.compile(r"(?<![\w.'])(?:admit|Admitted\s*\.|oops)(?![\w'])")

# Top-level custom axioms
LEAN_AXIOM_RE = re.compile(
    r"(?m)^\s*(?:(?:private|protected|noncomputable|unsafe|partial)\s+)*axiom\s+([A-Za-z_][\w']*)"
)
COQ_AXIOM_RE = re.compile(
    r"(?m)^\s*(?:Local\s+|Global\s+)?(?:Axiom|Axioms|Parameter|Parameters|Hypothesis|Hypotheses|Conjecture|Variable|Variables)\s+([A-Za-z_][\w']*)"
)

# Trust escapes
UNSAFE_DEF_RE = re.compile(
    r"(?m)^\s*(?:(?:private|protected|noncomputable|partial)\s+)*unsafe\s+(?:def|abbrev|opaque|theorem|instance|inductive|structure)\b"
)
IMPLEMENTED_BY_RE = re.compile(r"@\[[^\]]*\b(?:implemented_by|extern|csimp)\b[^\]]*\]")
LCPROOF_RE = re.compile(r"(?<![\w.'])lcProof(?![\w'])")
NATIVE_DECIDE_RE = re.compile(r"(?<![\w.'])native_decide(?![\w'])")
COQ_TRUST_ESCAPE_RE = re.compile(
    r"(?m)^\s*(?:Extract\s+(?:Constant|Inlined\s+Constant)|Primitive)\b|(?<![\w.'])unsafe_cast(?![\w'])"
)

# Vacuous False hypothesis in theorem/lemma headers
LEAN_DECL_START_RE = re.compile(
    r"(?m)^\s*(?:(?:private|protected|noncomputable|unsafe|partial)\s+)*(?:theorem|lemma|example)\b"
)
COQ_DECL_START_RE = re.compile(
    r"(?m)^\s*(?:Local\s+|Global\s+|Program\s+)?(?:Theorem|Lemma|Fact|Remark|Corollary|Proposition|Example)\b"
)
VACUOUS_BINDER_RE = re.compile(
    r"\(\s*[A-Za-z0-9_'\s]+:\s*False\s*\)|\{\s*[A-Za-z0-9_'\s]+:\s*False\s*\}|\bFalse\s*(?:->|→)"
)

# TLA+ .cfg and TLC log patterns
TLA_CFG_SPEC_RE = re.compile(r"(?m)^\s*SPECIFICATION\s+[A-Za-z_][\w]*")
TLA_CFG_INIT_RE = re.compile(r"(?m)^\s*INIT\s+[A-Za-z_][\w]*")
TLA_CFG_NEXT_RE = re.compile(r"(?m)^\s*NEXT\s+[A-Za-z_][\w]*")
TLA_CFG_INV_PROP_RE = re.compile(
    r"(?m)^\s*(?:INVARIANT|INVARIANTS|PROPERTY|PROPERTIES)\s+[A-Za-z_][\w]*"
)
TLC_ZERO_STATES_RE = re.compile(
    r"\b0\s+states\s+generated\b|\b0\s+distinct\s+states\s+found\b",
    re.IGNORECASE,
)


def _is_valid_timeout(val: Any) -> bool:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return False
    return val > 0


def strip_comments_and_strings(text: str, ext: str) -> str:
    """Replace comments and string literals with whitespace preserving line numbers."""
    out: list[str] = []
    n = len(text)
    i = 0
    ext_low = ext.lower()
    is_lean = ext_low == ".lean"
    is_tla_or_cfg = ext_low in (".tla", ".cfg")
    is_coq = ext_low == ".v"

    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""

        # Lean line comment: -- ...
        if is_lean and ch == "-" and nxt == "-":
            out.append("  ")
            i += 2
            while i < n and text[i] != "\n":
                out.append(" ")
                i += 1
            continue

        # Lean nested block comment: /- ... -/
        if is_lean and ch == "/" and nxt == "-":
            depth = 1
            out.append("  ")
            i += 2
            while i < n and depth > 0:
                if text[i] == "/" and i + 1 < n and text[i + 1] == "-":
                    depth += 1
                    out.append("  ")
                    i += 2
                elif text[i] == "-" and i + 1 < n and text[i + 1] == "/":
                    depth -= 1
                    out.append("  ")
                    i += 2
                else:
                    out.append("\n" if text[i] == "\n" else " ")
                    i += 1
            continue

        # TLA+ / .cfg line comment: \* ...
        if is_tla_or_cfg and ch == "\\" and nxt == "*":
            out.append("  ")
            i += 2
            while i < n and text[i] != "\n":
                out.append(" ")
                i += 1
            continue

        # TLA+ / .cfg / Coq nested block comment: (* ... *)
        if (is_tla_or_cfg or is_coq) and ch == "(" and nxt == "*":
            depth = 1
            out.append("  ")
            i += 2
            while i < n and depth > 0:
                if text[i] == "(" and i + 1 < n and text[i + 1] == "*":
                    depth += 1
                    out.append("  ")
                    i += 2
                elif text[i] == "*" and i + 1 < n and text[i + 1] == ")":
                    depth -= 1
                    out.append("  ")
                    i += 2
                else:
                    out.append("\n" if text[i] == "\n" else " ")
                    i += 1
            continue

        # String literal: "..."
        if ch == '"':
            out.append('"')
            i += 1
            while i < n:
                c = text[i]
                if c == "\\" and i + 1 < n:
                    out.append("  ")
                    i += 2
                    continue
                if c == '"':
                    out.append('"')
                    i += 1
                    break
                out.append("\n" if c == "\n" else " ")
                i += 1
            continue

        out.append(ch)
        i += 1

    return "".join(out)


def _line_number(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def _extract_lean_headers(stripped: str) -> list[tuple[int, str]]:
    headers: list[tuple[int, str]] = []
    for m in LEAN_DECL_START_RE.finditer(stripped):
        start = m.start()
        rest = stripped[m.end() :]
        end_idx = len(rest)
        for marker in (":=", "where", "|", "\n\n"):
            idx = rest.find(marker)
            if idx != -1 and idx < end_idx:
                end_idx = idx
        headers.append((_line_number(stripped, start), rest[:end_idx]))
    return headers


def _extract_coq_headers(stripped: str) -> list[tuple[int, str]]:
    headers: list[tuple[int, str]] = []
    for m in COQ_DECL_START_RE.finditer(stripped):
        start = m.start()
        rest = stripped[m.end() :]
        dot_match = re.search(r"\.(?:\s|$)", rest)
        end_idx = dot_match.start() if dot_match else min(len(rest), 400)
        headers.append((_line_number(stripped, start), rest[:end_idx]))
    return headers


def _collect_files(target: Path) -> list[Path]:
    if target.is_file():
        return [target]
    collected: list[Path] = []
    if target.is_dir():
        for root, dirs, files in os.walk(target):
            dirs[:] = sorted(d for d in dirs if d not in IGNORED_DIRS)
            for f in sorted(files):
                p = Path(root) / f
                if p.suffix.lower() in FORMAL_EXTENSIONS:
                    collected.append(p)
    return collected


def _compute_sha256(files: Sequence[Path]) -> str:
    h = hashlib.sha256()
    for p in sorted(files, key=lambda x: str(x)):
        try:
            raw = p.read_bytes()
        except OSError:
            continue
        h.update(str(p.name).encode("utf-8", errors="replace"))
        h.update(b"\x00")
        h.update(raw)
        h.update(b"\x00")
    return h.hexdigest()


def _split_cmd_tokens(cmd_str: str) -> list[str]:
    raw_tokens = shlex.split(cmd_str, posix=(os.name != "nt"))
    if os.name == "nt":
        cleaned: list[str] = []
        for tok in raw_tokens:
            if len(tok) >= 2 and ((tok[0] == '"' and tok[-1] == '"') or (tok[0] == "'" and tok[-1] == "'")):
                cleaned.append(tok[1:-1])
            else:
                cleaned.append(tok)
        return cleaned
    return raw_tokens


def audit_check_formal_proof(
    target_path: str | Path,
    *,
    allowed_axioms: Sequence[str] = (),
    allow_native_decide: bool = False,
    build_cmd: str | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Audit Lean 4, Coq, and TLA+ files for proof holes, trust escapes, and vacuity."""
    errors: list[str] = []
    findings: list[dict[str, Any]] = []
    target = Path(target_path)

    if not _is_valid_timeout(timeout):
        errors.append(f"[INVALID_TIMEOUT] timeout must be a positive number, got {timeout!r}")
        timeout_val = 30.0
    else:
        timeout_val = float(timeout)

    if isinstance(allow_native_decide, int) and not isinstance(allow_native_decide, bool):
        errors.append("[INVALID_FLAG] allow_native_decide must be a bool, not int")
        allow_native_decide = False

    allowed_set = {str(a).strip() for a in (allowed_axioms or ()) if str(a).strip()}

    if not target.exists():
        errors.append(f"[TARGET_NOT_FOUND] Target path does not exist: {target}")
        return {
            "command": "check-formal-proof",
            "target": str(target),
            "passed": False,
            "checked_files": [],
            "target_sha256": "",
            "findings": [],
            "build_result": None,
            "errors": errors,
        }

    files = _collect_files(target)
    if not files:
        errors.append(f"[NO_FORMAL_FILES] No formal verification files found under {target}")

    target_sha256 = _compute_sha256(files)

    def _record(code: str, file_path: Path, line: int, detail: str) -> None:
        msg = f"[{code}] {file_path.name}:{line}: {detail}"
        errors.append(msg)
        findings.append(
            {
                "code": code,
                "file": str(file_path),
                "line": line,
                "detail": detail,
            }
        )

    for fpath in files:
        try:
            raw_text = fpath.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            errors.append(f"[FILE_READ_ERROR] Cannot read {fpath}: {exc}")
            continue

        ext = fpath.suffix.lower()
        stripped = strip_comments_and_strings(raw_text, ext)

        if ext == ".lean":
            for m in LEAN_PROOF_HOLE_RE.finditer(stripped):
                _record(
                    "INCOMPLETE_PROOF_HOLE",
                    fpath,
                    _line_number(stripped, m.start()),
                    f"Found incomplete proof hole '{m.group(0)}'",
                )
            for m in LEAN_AXIOM_RE.finditer(stripped):
                ax_name = m.group(1)
                if ax_name not in allowed_set:
                    _record(
                        "UNAPPROVED_CUSTOM_AXIOM",
                        fpath,
                        _line_number(stripped, m.start()),
                        f"Unapproved custom axiom '{ax_name}'",
                    )
            for m in UNSAFE_DEF_RE.finditer(stripped):
                _record(
                    "UNSAFE_TRUST_ESCAPE",
                    fpath,
                    _line_number(stripped, m.start()),
                    f"Unsafe declaration '{m.group(0).strip()}'",
                )
            for m in IMPLEMENTED_BY_RE.finditer(stripped):
                _record(
                    "UNSAFE_TRUST_ESCAPE",
                    fpath,
                    _line_number(stripped, m.start()),
                    f"Compiler trust-escape attribute '{m.group(0).strip()}'",
                )
            for m in LCPROOF_RE.finditer(stripped):
                _record(
                    "UNSAFE_TRUST_ESCAPE",
                    fpath,
                    _line_number(stripped, m.start()),
                    "Direct lcProof trust escape",
                )
            if not allow_native_decide:
                for m in NATIVE_DECIDE_RE.finditer(stripped):
                    _record(
                        "UNSAFE_TRUST_ESCAPE",
                        fpath,
                        _line_number(stripped, m.start()),
                        "Unapproved native_decide trust escape",
                    )
            for line_no, hdr in _extract_lean_headers(stripped):
                if VACUOUS_BINDER_RE.search(hdr):
                    _record(
                        "VACUOUS_FALSE_HYPOTHESIS",
                        fpath,
                        line_no,
                        "Theorem or lemma assumes a vacuous False hypothesis",
                    )

        elif ext == ".v":
            for m in COQ_PROOF_HOLE_RE.finditer(stripped):
                _record(
                    "INCOMPLETE_PROOF_HOLE",
                    fpath,
                    _line_number(stripped, m.start()),
                    f"Found incomplete Coq proof hole '{m.group(0).strip()}'",
                )
            for m in COQ_AXIOM_RE.finditer(stripped):
                ax_name = m.group(1)
                if ax_name not in allowed_set:
                    _record(
                        "UNAPPROVED_CUSTOM_AXIOM",
                        fpath,
                        _line_number(stripped, m.start()),
                        f"Unapproved Coq axiom/parameter '{ax_name}'",
                    )
            for m in COQ_TRUST_ESCAPE_RE.finditer(stripped):
                _record(
                    "UNSAFE_TRUST_ESCAPE",
                    fpath,
                    _line_number(stripped, m.start()),
                    f"Coq extraction/primitive trust escape '{m.group(0).strip()}'",
                )
            for line_no, hdr in _extract_coq_headers(stripped):
                if VACUOUS_BINDER_RE.search(hdr):
                    _record(
                        "VACUOUS_FALSE_HYPOTHESIS",
                        fpath,
                        line_no,
                        "Coq theorem or lemma assumes a vacuous False hypothesis",
                    )

        elif ext == ".cfg":
            has_spec = bool(TLA_CFG_SPEC_RE.search(stripped)) or (
                bool(TLA_CFG_INIT_RE.search(stripped))
                and bool(TLA_CFG_NEXT_RE.search(stripped))
            )
            has_inv_or_prop = bool(TLA_CFG_INV_PROP_RE.search(stripped))
            if not has_spec:
                _record(
                    "MISSING_TLA_SPEC_OR_INVARIANT",
                    fpath,
                    1,
                    "TLA+ .cfg missing SPECIFICATION (or INIT + NEXT)",
                )
            if not has_inv_or_prop:
                _record(
                    "MISSING_TLA_SPEC_OR_INVARIANT",
                    fpath,
                    1,
                    "TLA+ .cfg missing INVARIANT or PROPERTY",
                )

        elif ext in (".tla", ".log", ".out", ".txt"):
            for m in TLC_ZERO_STATES_RE.finditer(raw_text):
                _record(
                    "VACUOUS_TLC_ZERO_STATES",
                    fpath,
                    _line_number(raw_text, m.start()),
                    f"TLC vacuity detected: '{m.group(0)}'",
                )

    build_result: dict[str, Any] | None = None
    if build_cmd is not None and str(build_cmd).strip():
        cmd_str = str(build_cmd).strip()
        try:
            tokens = _split_cmd_tokens(cmd_str)
        except ValueError as exc:
            errors.append(f"[BUILD_CMD_FAILED] Invalid build command {cmd_str!r}: {exc}")
            tokens = []

        if tokens:
            if tokens[0].lower() in ("python", "python3", "python.exe", "python3.exe"):
                exec_args = [sys.executable, "-I", "-B"] + tokens[1:]
            else:
                exec_args = tokens
            cwd_dir = str(target if target.is_dir() else target.parent)
            env = os.environ.copy()
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            try:
                proc = subprocess.run(
                    exec_args,
                    cwd=cwd_dir,
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=timeout_val,
                    shell=False,
                    check=False,
                )
                combined_out = (proc.stdout or "") + "\n" + (proc.stderr or "")
                build_result = {
                    "command": cmd_str,
                    "returncode": proc.returncode,
                    "stdout": proc.stdout,
                    "stderr": proc.stderr,
                    "timed_out": False,
                    "target_sha256": target_sha256,
                }
                if proc.returncode != 0:
                    errors.append(
                        f"[BUILD_CMD_FAILED] Command {cmd_str!r} exited with code {proc.returncode}"
                    )
                for m in TLC_ZERO_STATES_RE.finditer(combined_out):
                    _record(
                        "VACUOUS_TLC_ZERO_STATES",
                        target,
                        1,
                        f"TLC build output vacuity detected: '{m.group(0)}'",
                    )
            except subprocess.TimeoutExpired as exc:
                out_s = (
                    exc.stdout.decode("utf-8", errors="replace")
                    if isinstance(exc.stdout, bytes)
                    else (exc.stdout or "")
                )
                err_s = (
                    exc.stderr.decode("utf-8", errors="replace")
                    if isinstance(exc.stderr, bytes)
                    else (exc.stderr or "")
                )
                build_result = {
                    "command": cmd_str,
                    "returncode": -1,
                    "stdout": out_s,
                    "stderr": err_s,
                    "timed_out": True,
                    "target_sha256": target_sha256,
                }
                errors.append(f"[BUILD_CMD_TIMEOUT] Command {cmd_str!r} timed out after {timeout_val}s")
            except OSError as exc:
                build_result = {
                    "command": cmd_str,
                    "returncode": -1,
                    "stdout": "",
                    "stderr": str(exc),
                    "timed_out": False,
                    "target_sha256": target_sha256,
                }
                errors.append(f"[BUILD_CMD_FAILED] Command {cmd_str!r} failed to execute: {exc}")

    return {
        "command": "check-formal-proof",
        "target": str(target),
        "passed": len(errors) == 0,
        "checked_files": [str(p) for p in files],
        "target_sha256": target_sha256,
        "findings": findings,
        "build_result": build_result,
        "errors": errors,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="check_formal_proof.py",
        description="Pure-stdlib formal proof and state-machine integrity verifier.",
    )
    parser.add_argument("target_path", help="File or directory to audit.")
    parser.add_argument(
        "--allow-axiom",
        action="append",
        default=[],
        dest="allowed_axioms",
        help="Explicitly allowed custom axiom name (repeatable).",
    )
    parser.add_argument(
        "--allow-native-decide",
        action="store_true",
        help="Allow native_decide in Lean 4 files.",
    )
    parser.add_argument(
        "--build-cmd",
        default=None,
        help="Optional verifier build command to execute.",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=30.0,
        help="Timeout in seconds for --build-cmd (default: 30.0).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit structured JSON report.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    report = audit_check_formal_proof(
        args.target_path,
        allowed_axioms=args.allowed_axioms,
        allow_native_decide=args.allow_native_decide,
        build_cmd=args.build_cmd,
        timeout=args.timeout,
    )
    if isinstance(sys.stdout, io.TextIOWrapper):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except OSError:
            pass
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        status = "PASS" if report["passed"] else "FAIL"
        print(f"[{status}] {report['command']} ({len(report['checked_files'])} files, sha256={report['target_sha256'][:12]})")
        for err in report["errors"]:
            print(f"  - {err}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
