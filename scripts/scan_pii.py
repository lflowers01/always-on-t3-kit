#!/usr/bin/env python3
"""Two-layer PII, secret, and forbidden-file scanner for always-on-t3-kit.

Layer 1 (structural detectors):
- Real user home paths (Windows, JSON-escaped Windows, WSL/MSYS, macOS, Linux)
  excluding exact safe placeholders.
- Tailscale CGNAT IPv4 addresses (100.64.0.0/10) and node IPv6 ULAs
  (fd7a:115c:a1e0::/48) excluding doc examples.
- Non-example *.ts.net MagicDNS domains.
- Non-example email addresses (in files and optionally in git log).
- Private key headers, API/auth tokens, JWTs, URL credentials, and ntfy topics.
- Forbidden runtime/secret filenames and extensions.

Layer 2 (irreversible SHA-256 denylist):
- Matches lowercase tokens, hyphenated/dotted tokens, and word bigrams/trigrams
  against precomputed SHA-256 hex digests without storing plaintext identifiers.
"""

from __future__ import annotations

import argparse
import codecs
import fnmatch
import hashlib
import json
import os
import re
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable

REPO_ROOT = Path(__file__).resolve().parent.parent

SKIP_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "node_modules",
        ".venv",
        "venv",
        "dist",
        "build",
    }
)

SAFE_HOME_USERS: frozenset[str] = frozenset(
    {
        "you",
        "user",
        "username",
        "yourname",
        "your-name",
        "your_name",
        "your-user",
        "your_user",
        "operator",
        "dev",
        "runner",
        "example",
        "example-user",
        "example_user",
        "demo",
        "alice",
        "bob",
        "owner",
        "admin",
        "public",
        "default",
    }
)

SAFE_TS_TAILNETS: frozenset[str] = frozenset(
    {
        "example",
        "tailnet",
        "your-tailnet",
        "your_tailnet",
        "demo",
        "placeholder",
    }
)

SAFE_CGNAT_IPS: frozenset[str] = frozenset(
    {
        "100.64.0.0",
        "100.64.0.1",
        "100.100.100.100",
    }
)

SAFE_EMAIL_DOMAINS: frozenset[str] = frozenset(
    {
        "example.com",
        "example.org",
        "example.net",
        "localhost",
        "invalid",
        "users.noreply.github.com",
        "noreply.github.com",
    }
)

SAFE_NTFY_TOPICS: frozenset[str] = frozenset(
    {
        "example",
        "example-topic",
        "example_topic",
        "my-topic",
        "my_topic",
        "your-topic",
        "your_topic",
        "topic",
        "placeholder",
        "alerts",
        "my-alerts",
    }
)

SAFE_URL_CRED_TOKENS: frozenset[str] = frozenset(
    {
        "user",
        "username",
        "pass",
        "password",
        "secret",
        "token",
        "example",
    }
)

FORBIDDEN_EXACT_NAMES: frozenset[str] = frozenset(
    {
        ".env",
        "config.toml",
        "phone-pair-qr.png",
        "accounts.json",
        "cookies.json",
        "storagestate.json",
        "id_rsa",
        "id_ed25519",
    }
)

FORBIDDEN_GLOBS: tuple[str, ...] = (
    "*.age",
    "*.dpapi",
    "*.key",
    "*.pem",
    "*.pfx",
    "*.p12",
    "*.sqlite",
    "*.sqlite3",
    "*.sqlite3-wal",
    "*.sqlite3-shm",
    "*.sqlite-wal",
    "*.sqlite-shm",
    "*.kdbx",
    "*.db",
)

# Irreversible SHA-256 hex digests of normalized personal/host identifiers.
DENYLIST_SHA256: frozenset[str] = frozenset(
    {
        "02a21424c3153cad11fd1409a795fa4f1cb1c587db9add54413ba9b25d13a5e9",
        "031283a69efa64d5a22433134a4cd75c285ccea8a77b9aef2d6503c2579b57d2",
        "033ed2e10d524323493b91bc147edce694d205e66b0564859992ec8475c92435",
        "0a47b6ae49ee160489fec61ab4cd24f1ece090478680246f0739e6c42148e10e",
        "0c2b5fa45f85558c1384dd6f095d592dda106c1ce4e8906b2a2464fc9fdd00b8",
        "111972a1b3aa01cc7a6356447fe574deb1ac36becc7dd9b45506eeb614d47480",
        "1fcc08bf5c3d166e9b02ac7299679e21998215f4bfdcf3663ee4dc83d39c1d1e",
        "2525a04b1a1c038fca0bde582d3cf960d40b87d33c95fbce04a22bab9a5fcdaf",
        "2cedbec177b88be4452593f85a30dd0a7c942092bff27fdd121bad836b15b1b6",
        "33bf8233f1346823e37c4c866e27d8b4e9718151c4bfbbba1a474efb693469f9",
        "34676bf3dfe26117f3d19b7774687e3cb6a47bc2f8ff0fdf9fa7a7911b384f0e",
        "34adaeae608b79142a288556a7cd98776526ca0ddc2f91f42110ea83bf6c30a9",
        "36222a4fcdf7e59ebc13e9b9eb8413bf954239399912c3fbd8cd61b4b08bb176",
        "383f05459de21fc640262c6910eddf35c4e908266968b291bfd63f89693293f7",
        "3f0d1acfd20c68936a49f56850e6902bb7ff0b65f74a9d28363a2cdced60c79a",
        "469d0196010a46608cc2b7964d90cdb2b211f8b78681a14d5de704beb46a4581",
        "4b61101c360322d24d4093a4d72b9176c6b140368e299c29b5c77553494a54e4",
        "532b99afede8a9e15779e0cf2f7fb001d2c8f5cfd86d2f84b34714126ee258a8",
        "5b6a67f53685b19536388aa7409d6e8f5cac755510e6d83e285faa4d08e03a6a",
        "5c9faedb8eed002146850c9f087354677dada3a05beace9ea88e019071c68f58",
        "605c1e2c688259ed29e42e1de6240558b3a8e89b21586bb5045bbe7ef4e3c6ce",
        "6619462c729cdd030d559c7d2210e5a69cff583226e47c641b21f5cd07bc090a",
        "66eafc7842f7ac6d1395ec3f0a5f31ce7a2206727606c7645f3e9abbdd627ba3",
        "68790a0d918aa3bc5164ade9a2a7f89f74e63e46484510ba4473f530df0f8a51",
        "6ddb7aeaed38ed3a0f4742a08fc84318c7bf416e3e4be29415985585fcfdb470",
        "70b583708f173a4e21c2a1224819852da532afcdea35ca4eb1ede4e34467f917",
        "714ae6eab2af302931385785872ea389e66ccf7020ada6e59ae3c3b873362fd4",
        "7cadab457ad8d811f134612436daaa5e5914b20dc2502865f714035b0f267680",
        "7f692bc6ed45931699f6cd8cfaa923bd8537be0bb29fa0f3c5951aa43549e341",
        "80dc755905b7d8de04baa6905a0ffe0b60fee6ac1376de23a0510d07acbc4e22",
        "846d124b6785689c70bc65cf99e0ea2e896349ffeb38cf1b1224b88b3982fe94",
        "889b17742f515889ec2926424998c22302be323926669e979222397f9863d060",
        "8aa34abae5bb630f2c58fcb6b25c8970bbce28a807d2e61a0ce5026329e54b13",
        "8bee569effff17714a7478210fa1f4be983f4157da39f05f032f725ae5b1c6d3",
        "8f79ff3191870379f068cf8f5c8d0a4fd7ca8808c52e69b3da85f8383bed3fc7",
        "938a2a0ca34e94622e9b8fba00c3aa17cab440586f81473f95723dff004ee994",
        "9d911ce1b02d16fe9bce39e6cb0b3098e8be1d1e8c029e4e3b8f7cb16f774368",
        "a8080350e8c403414c870ed58e8e728a876c872879563a46f078f1eaa07397b8",
        "a935714d097bd06420364133ea760350b08bd22253803d3a58ea1321e49ed3ca",
        "af4417c67db4242eba59efa05eee07571b2f1abe6658b5994f3b02d2ebe7a98c",
        "af95eeaa731176821d91998f6804a2a5f135275c25e755f29f9b74c843414bf2",
        "b064bbfa28ec04400367d89b746f2630023657c2f42db5fe6d6ff645d8430c7a",
        "b0b5626f57e3829422faa98c3ce6a9750d2783785840f8ba1f1abbbdce5e971f",
        "b790e06610998f869b436ae341a2b36f7421351244a4ee8b26238b081fb66b24",
        "c70e6873ef34905524b7a3a626801ed51b6747390d2571f0542c0d914f22546e",
        "deed2ed0c2de53acf93cddd0fc7872360282bddcfa944aa286896f3f737212e9",
        "edc77514bc31eb00c891d8edcd74eb50a55677ab5547f89ea7bb9c93db463333",
        "f11cd99e022b7c1ceaccb32dfdeba9f1bf4bca6322dc77a8f356657d92b871a7",
        "f5eade6eaeaab2711c731257e148916e1c92159f7faa29e1b5c82a1d5bd9fa9a",
    }
)

# Regex patterns constructed cleanly so this file does not trigger itself.
WIN_HOME_RE = re.compile(
    r"(?<![A-Za-z0-9_])[A-Za-z]:(?:\\{1,4}|/)Users(?:\\{1,4}|/)([A-Za-z0-9._-]+)",
    re.IGNORECASE,
)
WSL_MSYS_HOME_RE = re.compile(
    r"(?<![A-Za-z0-9_./:\\])/(?:mnt/)?[A-Za-z]/Users/([A-Za-z0-9._-]+)(?=/|\b)",
    re.IGNORECASE,
)
UNIX_HOME_RE = re.compile(
    r"(?<![A-Za-z0-9_./:\\])/(?:Users|home)/([A-Za-z0-9._-]+)(?=/|\b)",
)
CGNAT_IP_RE = re.compile(
    r"(?<![0-9.])(100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.(?:25[0-5]|2[0-4]\d|1?\d?\d)\.(?:25[0-5]|2[0-4]\d|1?\d?\d))(?:/(\d{1,2}))?(?![0-9.])"
)
TS_IPV6_RE = re.compile(
    r"(?<![0-9A-Fa-f:])(fd7a:115c:a1e0:[0-9A-Fa-f:]+)(?:/(\d{1,3}))?(?![0-9A-Fa-f:])",
    re.IGNORECASE,
)
TS_DOMAIN_RE = re.compile(
    r"(?<![A-Za-z0-9_.-])((?:[A-Za-z0-9-]+\.)+ts\.net)(?![A-Za-z0-9_-])",
    re.IGNORECASE,
)
EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9._%+-])([A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+))(?![A-Za-z0-9._%+-])"
)
URL_CRED_RE = re.compile(
    r"\b[a-zA-Z][a-zA-Z0-9+.-]*://([^/\s:@]+):([^/\s@]+)@([^/\s:]+)"
)
NTFY_URL_RE = re.compile(
    r"(?<![A-Za-z0-9_.-])ntfy\.sh/([A-Za-z0-9._-]+)",
    re.IGNORECASE,
)
PRIVATE_KEY_RE = re.compile(
    r"-{5}BEGIN " + r"[A-Z0-9 ]*PRIVATE KEY-{5}"
)
API_TOKEN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("github_classic_token", re.compile(r"\bgh" + r"p_[A-Za-z0-9]{20,}\b")),
    ("github_token", re.compile(r"\bgh" + r"[ousr]_[A-Za-z0-9]{20,}\b")),
    ("github_pat_token", re.compile(r"\bgithub_" + r"pat_[A-Za-z0-9_]{20,}\b")),
    ("api_sk_token", re.compile(r"(?<![A-Za-z0-9_-])sk" + r"-[A-Za-z0-9_-]{20,}\b")),
    ("aws_access_key", re.compile(r"\bAK" + r"IA[0-9A-Z]{16}\b")),
    ("slack_bot_token", re.compile(r"\bxo" + r"xb-[0-9A-Za-z-]{20,}\b")),
    ("tailscale_key", re.compile(r"\bts" + r"key-[A-Za-z0-9_-]{12,}\b")),
    ("google_api_key", re.compile(r"\bAI" + r"za[0-9A-Za-z_-]{20,}\b")),
    ("age_secret_key", re.compile(r"\bAGE-SECRET-" + r"KEY-1[0-9A-Z]{20,}\b")),
    ("jwt_token", re.compile(r"\bey" + r"J[A-Za-z0-9_-]{10,}\.ey" + r"J[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
)

TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*[A-Za-z0-9]|[A-Za-z0-9]+")
SUBTOKEN_SPLIT_RE = re.compile(r"[._/\\-]+")
WORD_RE = re.compile(r"[A-Za-z0-9]+")


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    rule: str
    detail: str


def _sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _extract_candidates(text: str) -> Iterable[str]:
    seen: set[str] = set()
    for match in TOKEN_RE.finditer(text):
        raw = match.group(0).strip("._-").lower()
        if not raw:
            continue
        if raw not in seen:
            seen.add(raw)
            yield raw
        for part in SUBTOKEN_SPLIT_RE.split(raw):
            if part and part not in seen:
                seen.add(part)
                yield part
    words = [w.lower() for w in WORD_RE.findall(text)]
    for idx in range(len(words) - 1):
        bigram = f"{words[idx]} {words[idx + 1]}"
        if bigram not in seen:
            seen.add(bigram)
            yield bigram
    for idx in range(len(words) - 2):
        trigram = f"{words[idx]} {words[idx + 1]} {words[idx + 2]}"
        if trigram not in seen:
            seen.add(trigram)
            yield trigram


def _is_safe_home_user(user: str) -> bool:
    return user.strip().lower() in SAFE_HOME_USERS


def _is_safe_ts_domain(domain: str) -> bool:
    labels = domain.lower().split(".")
    if len(labels) < 3:
        return True
    tailnet_label = labels[-3]
    return tailnet_label in SAFE_TS_TAILNETS


def _is_safe_email(domain: str) -> bool:
    low = domain.lower()
    if low in SAFE_EMAIL_DOMAINS:
        return True
    if low.endswith((".example.com", ".example.org", ".example.net", ".localhost", ".invalid")):
        return True
    return False


def _is_safe_url_cred(user: str, password: str, host: str) -> bool:
    def _is_placeholder(val: str) -> bool:
        return (
            (val.startswith("<") and val.endswith(">")) or
            (val.startswith("{{") and val.endswith("}}"))
        )

    if _is_placeholder(user) and _is_placeholder(password):
        return True
    if _is_safe_email(host) and user.lower() in SAFE_URL_CRED_TOKENS and password.lower() in SAFE_URL_CRED_TOKENS:
        return True
    return False


def _is_printable_ascii_byte(b: int) -> bool:
    return b in (9, 10, 13) or 32 <= b <= 126


def decode_text_bytes(raw_bytes: bytes) -> str | None:
    if not raw_bytes:
        return ""
    if raw_bytes.startswith(codecs.BOM_UTF16_LE) or raw_bytes.startswith(codecs.BOM_UTF16_BE):
        return raw_bytes.decode("utf-16", errors="replace")
    if raw_bytes.startswith(codecs.BOM_UTF8):
        try:
            return raw_bytes.decode("utf-8-sig")
        except UnicodeDecodeError:
            return raw_bytes[len(codecs.BOM_UTF8) :].decode("cp1252", errors="replace")

    if b"\x00" in raw_bytes:
        sample = raw_bytes[:4096]
        even_len = len(sample) - (len(sample) % 2)
        if even_len >= 4:
            evens = sample[0:even_len:2]
            odds = sample[1:even_len:2]
            half = len(evens)
            if odds.count(0) / half >= 0.8 and sum(1 for b in evens if _is_printable_ascii_byte(b)) / half >= 0.7:
                return raw_bytes[: len(raw_bytes) - (len(raw_bytes) % 2)].decode("utf-16-le", errors="replace")
            if evens.count(0) / half >= 0.8 and sum(1 for b in odds if _is_printable_ascii_byte(b)) / half >= 0.7:
                return raw_bytes[: len(raw_bytes) - (len(raw_bytes) % 2)].decode("utf-16-be", errors="replace")
        return None

    try:
        return raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return raw_bytes.decode("cp1252", errors="replace")


def scan_line(
    rel_path: str,
    line_no: int,
    line: str,
    denylist_hashes: frozenset[str] = DENYLIST_SHA256,
) -> list[Finding]:
    findings: list[Finding] = []

    for match in WIN_HOME_RE.finditer(line):
        user = match.group(1)
        if not _is_safe_home_user(user):
            findings.append(
                Finding(rel_path, line_no, "home_path", f"Windows user path detected ({user})")
            )

    for match in WSL_MSYS_HOME_RE.finditer(line):
        user = match.group(1)
        if not _is_safe_home_user(user):
            findings.append(
                Finding(rel_path, line_no, "home_path", f"WSL/MSYS user path detected ({user})")
            )

    for match in UNIX_HOME_RE.finditer(line):
        user = match.group(1)
        if not _is_safe_home_user(user):
            findings.append(
                Finding(rel_path, line_no, "home_path", f"Unix user path detected ({user})")
            )

    for match in CGNAT_IP_RE.finditer(line):
        ip = match.group(1)
        cidr = match.group(2)
        if ip == "100.64.0.0" and cidr == "10":
            continue
        if ip in SAFE_CGNAT_IPS:
            continue
        findings.append(
            Finding(rel_path, line_no, "tailscale_ip", "Tailscale CGNAT IPv4 literal detected")
        )

    for match in TS_IPV6_RE.finditer(line):
        addr = match.group(1).lower()
        cidr = match.group(2)
        if addr == ("fd7a:115c:" + "a1e0::") and cidr == "48":
            continue
        findings.append(
            Finding(rel_path, line_no, "tailscale_ipv6", "Tailscale IPv6 ULA literal detected")
        )

    for match in TS_DOMAIN_RE.finditer(line):
        domain = match.group(1)
        if not _is_safe_ts_domain(domain):
            findings.append(
                Finding(rel_path, line_no, "tailscale_domain", "Non-example *.ts.net domain detected")
            )

    for match in URL_CRED_RE.finditer(line):
        user, password, host = match.group(1), match.group(2), match.group(3)
        if not _is_safe_url_cred(user, password, host):
            findings.append(
                Finding(rel_path, line_no, "url_credentials", f"Embedded URL credentials detected for host ({host})")
            )

    for match in NTFY_URL_RE.finditer(line):
        topic = match.group(1)
        if topic.lower() not in SAFE_NTFY_TOPICS:
            findings.append(
                Finding(rel_path, line_no, "ntfy_topic", "Non-example ntfy.sh topic detected")
            )

    for match in EMAIL_RE.finditer(line):
        domain = match.group(2)
        tld = domain.rsplit(".", 1)[-1]
        if not tld.isalpha() or len(tld) < 2:
            continue
        if not _is_safe_email(domain):
            findings.append(
                Finding(rel_path, line_no, "email_address", f"Non-example email domain ({domain})")
            )

    if PRIVATE_KEY_RE.search(line):
        findings.append(
            Finding(rel_path, line_no, "private_key", "Private key header detected")
        )

    for rule_name, pattern in API_TOKEN_PATTERNS:
        if pattern.search(line):
            findings.append(
                Finding(rel_path, line_no, rule_name, "Potential secret/token detected")
            )

    for cand in _extract_candidates(line):
        digest = _sha256_hex(cand)
        if digest in denylist_hashes:
            findings.append(
                Finding(
                    rel_path,
                    line_no,
                    "denylist_hash",
                    f"Blocked identifier hash matched ({digest[:12]})",
                )
            )

    return findings


def _is_forbidden_filename(name: str) -> bool:
    low = name.lower()
    if low in FORBIDDEN_EXACT_NAMES:
        return True
    if low.startswith(".env.") and low != ".env.example":
        return True
    for pattern in FORBIDDEN_GLOBS:
        if fnmatch.fnmatch(low, pattern):
            return True
    return False


def scan_git_log(root: Path, denylist: frozenset[str] = DENYLIST_SHA256) -> list[Finding]:
    root = root.resolve()
    if not (root / ".git").exists():
        return []
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), "log", "--all", "--format=%H%x09%an%x09%ae%x09%cn%x09%ce%x09%s"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError:
        return []
    if proc.returncode != 0:
        return []

    findings: list[Finding] = []
    seen: set[tuple[str, str, str]] = set()
    for raw_line in proc.stdout.splitlines():
        parts = raw_line.split("\t")
        if len(parts) < 6:
            continue
        sha, author_name, author_email, committer_name, committer_email, subject = (
            parts[0],
            parts[1].strip(),
            parts[2].strip(),
            parts[3].strip(),
            parts[4].strip(),
            parts[5].strip(),
        )
        for email in (author_email, committer_email):
            if "@" not in email:
                continue
            domain = email.rsplit("@", 1)[-1].lower()
            if _is_safe_email(domain):
                continue
            key = (sha[:12], "git_log_email", domain)
            if key in seen:
                continue
            seen.add(key)
            findings.append(
                Finding(
                    ".git/log",
                    0,
                    "git_log_email",
                    f"Commit {sha[:12]} uses non-example/non-noreply email domain ({domain})",
                )
            )
        for meta_text in (author_name, committer_name, subject):
            for hit in scan_line(".git/log", 0, meta_text, denylist):
                key = (sha[:12], hit.rule, hit.detail)
                if key in seen:
                    continue
                seen.add(key)
                findings.append(
                    Finding(
                        ".git/log",
                        0,
                        f"git_log_{hit.rule}",
                        f"Commit {sha[:12]} metadata: {hit.detail}",
                    )
                )

    try:
        patch_proc = subprocess.run(
            ["git", "-C", str(root), "log", "--all", "-p", "--no-color", "--unified=0", "--format=COMMIT:%H"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError:
        return findings
    if patch_proc.returncode == 0:
        cur_sha = ""
        cur_file = ".git/log"
        for pline in patch_proc.stdout.splitlines():
            if pline.startswith("COMMIT:"):
                cur_sha = pline[7:19]
                continue
            if pline.startswith("+++ b/"):
                cur_file = pline[6:]
                continue
            if not pline.startswith("+") or pline.startswith("+++"):
                continue
            for hit in scan_line(cur_file, 0, pline[1:], denylist):
                key = (cur_sha, hit.rule, f"{cur_file}:{hit.detail}")
                if key in seen:
                    continue
                seen.add(key)
                findings.append(
                    Finding(
                        f".git/log:{cur_file}",
                        0,
                        f"git_log_{hit.rule}",
                        f"Commit {cur_sha}: {hit.detail}",
                    )
                )
    return findings


def scan_directory(
    root: Path,
    extra_denylist_hashes: Iterable[str] = (),
    check_git_log: bool = False,
) -> list[Finding]:
    root = root.resolve()
    denylist = DENYLIST_SHA256 | frozenset(extra_denylist_hashes)
    findings: list[Finding] = []

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for filename in sorted(filenames):
            full_path = Path(dirpath) / filename
            rel_path = full_path.relative_to(root).as_posix()

            if _is_forbidden_filename(filename):
                findings.append(
                    Finding(rel_path, 0, "forbidden_file", f"Forbidden file present ({filename})")
                )

            for cand in _extract_candidates(rel_path):
                digest = _sha256_hex(cand)
                if digest in denylist:
                    findings.append(
                        Finding(
                            rel_path,
                            0,
                            "denylist_path_hash",
                            f"Blocked identifier hash in path ({digest[:12]})",
                        )
                    )

            try:
                raw_bytes = full_path.read_bytes()
            except OSError:
                continue

            text = decode_text_bytes(raw_bytes)
            if text is None:
                continue

            for line_no, line in enumerate(text.splitlines(), start=1):
                findings.extend(scan_line(rel_path, line_no, line, denylist))

    if check_git_log:
        findings.extend(scan_git_log(root, denylist))

    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Scan repository for PII, secrets, and forbidden files.")
    parser.add_argument("--root", type=Path, default=REPO_ROOT, help="Directory to scan.")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")
    parser.add_argument(
        "--check-git-log",
        action="store_true",
        dest="check_git_log",
        default=None,
        help="Check git commit author/committer emails (enabled by default when .git exists).",
    )
    parser.add_argument(
        "--no-git-log",
        action="store_false",
        dest="check_git_log",
        help="Skip git log email checks.",
    )
    args = parser.parse_args(argv)

    run_git_log = args.check_git_log
    if run_git_log is None:
        run_git_log = (args.root.resolve() / ".git").exists()

    findings = scan_directory(args.root, check_git_log=run_git_log)
    if args.as_json:
        payload = {
            "root": str(args.root.resolve()),
            "finding_count": len(findings),
            "findings": [asdict(f) for f in findings],
        }
        print(json.dumps(payload, indent=2))
    else:
        if not findings:
            print(f"CLEAN: 0 findings under {args.root.resolve()}")
        else:
            print(f"FAIL: {len(findings)} finding(s) under {args.root.resolve()}")
            for item in findings:
                loc = f"{item.path}:{item.line}" if item.line else item.path
                print(f"  [{item.rule}] {loc} - {item.detail}")

    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
