#!/usr/bin/env python3
"""Fail when a tracked file looks like it carries a secret (h1 DN-h1.9, MAE-312/AC5).

Used by the CI ``test`` job and by ``tests/test_check_no_secrets.py``::

    python scripts/check_no_secrets.py                  # scan the git-tracked files
    python scripts/check_no_secrets.py --local-secrets  # + rule D (operator only, never CI)

Rules, each finding reported as ``path:line: rule X: <what>``. A finding NEVER
prints the matched value, so the report itself is safe to paste and to log.

- **A**: a tracked path that should never be committed: ``.env``, ``.env.*``
  (``.env.example`` allowed), ``.secrets*``, ``*.pem``, ``id_*`` (SSH keys).
- **B**: a line-bounded 64-character alphanumeric run that is not hex (the shape
  of a Hetzner Cloud API token). Skipped on lines carrying lockfile or
  integrity context (``integrity``, ``sha512-``, ``sha256``, ``base64,``,
  ``data:image/``) and in lockfiles, minified files, ``docs/requirements/**``
  and the prototype HTML (embedded fonts and images).
- **C**: ``HCLOUD_TOKEN=``, ``DEMO_PASSWORD=``, ``DEMO_PASSWORD_HASH=`` or their
  ``DEMO_QA_`` forms with a real-looking value. Placeholders pass: empty or punctuation only,
  ``$VAR``/``$(...)``, anything containing ``<``, ``{`` or an ellipsis, and
  ``changeme``.
- **D** (``--local-secrets``): reads the token line of the untracked
  ``.secrets`` in memory and reports any tracked file containing it, by path only.

Allowlist: a line carrying the marker ``secret-guard: test-sentinel`` (on the
line itself or the line above) is skipped by rules B and C. Use it only for
synthetic tokens in tests.

Standard library only. Exit 0 when there are no findings, 1 otherwise, 2 on a
usage or git error.
"""

from __future__ import annotations

import argparse
import fnmatch
import re
import subprocess
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

SENTINEL = "secret-guard: test-sentinel"

# Rule A: basename patterns that must never be tracked.
FORBIDDEN_NAMES = (".env", ".env.*", ".secrets", ".secrets*", "*.pem", "id_*")
ALLOWED_NAMES = (".env.example",)

# Rule B.
TOKEN_RE = re.compile(r"(?<![A-Za-z0-9+/=_-])[A-Za-z0-9]{64}(?![A-Za-z0-9+/=_-])")
HEX_RE = re.compile(r"[0-9a-fA-F]{64}")
LINE_CONTEXT_SKIPS = ("integrity", "sha512-", "sha256", "base64,", "data:image/")
PATH_SKIPS = (
    "package-lock.json",
    "*/package-lock.json",
    "uv.lock",
    "*.min.*",
    "docs/requirements/*",
    "docs/prototypes/*.html",
)

# Rule C.
ASSIGN_RE = re.compile(r"(?<![A-Za-z0-9_])(HCLOUD_TOKEN|DEMO_(?:QA_)?PASSWORD(?:_HASH)?)=(\S*)")
PLACEHOLDER_WORDS = {"changeme"}

MAX_BYTES = 5 * 1024 * 1024


@dataclass(frozen=True)
class Finding:
    path: str
    line: int  # 0 for path-level findings
    rule: str
    what: str

    def __str__(self) -> str:
        where = f"{self.path}:{self.line}" if self.line else self.path
        return f"{where}: rule {self.rule}: {self.what}"


def _match_any(path: str, patterns: Iterable[str]) -> bool:
    return any(fnmatch.fnmatchcase(path, p) for p in patterns)


def check_path(path: str) -> Finding | None:
    """Rule A on one repo-relative POSIX path."""
    name = PurePosixPath(path).name
    if name in ALLOWED_NAMES:
        return None
    if _match_any(name, FORBIDDEN_NAMES):
        return Finding(path, 0, "A", "file type must never be tracked (keep it untracked)")
    return None


def _is_placeholder(value: str) -> bool:
    v = value.strip("\"'`,;()[]")
    return (
        not any(ch.isalnum() for ch in v)
        or v.startswith("$")
        or "<" in v
        or "{" in v
        or "…" in v
        or "..." in v
        or v.lower() in PLACEHOLDER_WORDS
    )


def scan_text(path: str, text: str) -> list[Finding]:
    """Rules B and C over the text of one file."""
    findings: list[Finding] = []
    skip_tokens = _match_any(path, PATH_SKIPS)
    previous = ""
    for lineno, line in enumerate(text.splitlines(), start=1):
        allowed = SENTINEL in line or SENTINEL in previous
        previous = line
        if allowed:
            continue
        if not skip_tokens and not any(ctx in line for ctx in LINE_CONTEXT_SKIPS):
            for match in TOKEN_RE.finditer(line):
                if not HEX_RE.fullmatch(match.group(0)):
                    findings.append(
                        Finding(
                            path,
                            lineno,
                            "B",
                            f"64-char non-hex token shape at column {match.start() + 1}",
                        )
                    )
        for match in ASSIGN_RE.finditer(line):
            if not _is_placeholder(match.group(2)):
                findings.append(
                    Finding(path, lineno, "C", f"{match.group(1)}= has a non-placeholder value")
                )
    return findings


def _read_text(file: Path) -> str | None:
    try:
        if file.stat().st_size > MAX_BYTES:
            return None
        data = file.read_bytes()
    except OSError:
        return None
    if b"\0" in data[:8192]:
        return None  # binary
    return data.decode("utf-8", errors="replace")


def tracked_files(root: Path) -> list[str]:
    out = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z"],
        check=True,
        capture_output=True,
    ).stdout
    return [p for p in out.decode("utf-8", errors="surrogateescape").split("\0") if p]


def scan(root: Path, paths: Sequence[str] | None = None) -> list[Finding]:
    """Rules A-C over ``paths`` (default: every git-tracked file under ``root``)."""
    findings: list[Finding] = []
    for rel in paths if paths is not None else tracked_files(root):
        hit = check_path(rel)
        if hit:
            findings.append(hit)
            continue
        text = _read_text(root / rel)
        if text is not None:
            findings.extend(scan_text(rel, text))
    return findings


def local_secret_token(secrets_file: Path) -> str | None:
    """The single token line of ``.secrets``, or None. Never printed."""
    try:
        lines = secrets_file.read_text().replace("\r", "").splitlines()
    except OSError:
        return None
    tokens = [ln for ln in lines if re.fullmatch(r"[A-Za-z0-9]{64}", ln)]
    return tokens[0] if len(tokens) == 1 else None


def scan_local_secret(root: Path, secrets_file: Path) -> list[Finding] | None:
    """Rule D: tracked files containing the real token, by path only."""
    token = local_secret_token(secrets_file)
    if token is None:
        return None
    proc = subprocess.run(
        ["git", "-C", str(root), "grep", "-l", "-F", "-f", "-"],
        input=token.encode(),
        capture_output=True,
    )
    paths = proc.stdout.decode().splitlines() if proc.returncode == 0 else []
    return [Finding(p, 0, "D", "contains the local .secrets token") for p in paths]


def _default_secrets_file(root: Path) -> Path:
    common = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--path-format=absolute", "--git-common-dir"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    return Path(common).parent / ".secrets"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument(
        "--local-secrets",
        action="store_true",
        help="also run rule D against the untracked .secrets (operator machine only)",
    )
    parser.add_argument("--secrets-file", type=Path, default=None)
    args = parser.parse_args(argv)

    try:
        findings = scan(args.root)
        if args.local_secrets:
            secrets_file = args.secrets_file or _default_secrets_file(args.root)
            local = scan_local_secret(args.root, secrets_file)
            if local is None:
                print("check_no_secrets: rule D skipped: expected one token line", file=sys.stderr)
            else:
                findings.extend(local)
    except subprocess.CalledProcessError as exc:
        print(f"check_no_secrets: git failed ({exc.returncode})", file=sys.stderr)
        return 2

    for finding in findings:
        print(finding)
    print(f"check_no_secrets: {len(findings)} finding(s)")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
