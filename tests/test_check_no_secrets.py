"""Tests for scripts/check_no_secrets.py, the CI secret-shape guard (h1 DN-h1.9, MAE-312/AC5).

Only one token-shaped literal lives in this file (``SENTINEL_TOKEN``, marked
with the allowlist comment); every other value that must trip the guard is
built at run time, so the clean run over the real repository stays at zero.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "check_no_secrets.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_no_secrets", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_no_secrets"] = module  # dataclasses resolve annotations via sys.modules
    spec.loader.exec_module(module)
    return module


cns = _load()

# Synthetic, Hetzner-shaped (64 alphanumerics, not hex). Not a credential.
# secret-guard: test-sentinel
SENTINEL_TOKEN = "SyntheticHetznerShapedTokenForSecretGuardTestsOnlyNotARealKeyZz9"


def _token(seed: str = "Zq") -> str:
    """A fresh 64-char non-hex alphanumeric token, built at run time."""
    return (seed * 64)[:64]


def _rules(findings) -> list[str]:
    return [f.rule for f in findings]


def _git_repo(tmp_path: Path, files: dict[str, str]) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    subprocess.run(["git", "-C", str(root), "add", "-f", "--", *files], check=True)
    return root


# --- the real repository -------------------------------------------------------


def test_real_repo_has_zero_findings() -> None:
    assert cns.scan(REPO) == []


def test_main_on_real_repo_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    assert cns.main(["--root", str(REPO)]) == 0
    assert capsys.readouterr().out.strip() == "check_no_secrets: 0 finding(s)"


# --- rule B: token shape ------------------------------------------------------------


def test_sentinel_marker_skips_the_fixture_token() -> None:
    line = f'TOKEN = "{SENTINEL_TOKEN}"  # {cns.SENTINEL}'
    assert len(SENTINEL_TOKEN) == 64
    assert cns.scan_text("tests/x.py", line) == []


def test_sentinel_on_previous_line_also_skips() -> None:
    text = f"# {cns.SENTINEL}\nTOKEN = '{SENTINEL_TOKEN}'\nOTHER = '{_token()}'\n"
    findings = cns.scan_text("tests/x.py", text)
    assert [(f.rule, f.line) for f in findings] == [("B", 3)]


def test_token_is_found_once_the_marker_is_removed(tmp_path: Path) -> None:
    # Copy this test file into a temp repo with the marker stripped.
    source = Path(__file__).read_text().replace(cns.SENTINEL, "marker removed")
    root = _git_repo(tmp_path, {"tests/test_copy.py": source})
    findings = cns.scan(root)
    assert "B" in _rules(findings)
    assert all(f.path == "tests/test_copy.py" for f in findings)


def test_finding_never_prints_the_value(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    token = _token("Kp")
    root = _git_repo(tmp_path, {"cfg.txt": f"key: {token}\n"})
    assert cns.main(["--root", str(root)]) == 1
    out = capsys.readouterr().out
    assert "cfg.txt:1: rule B" in out
    assert token not in out


def test_sha256_hex_passes() -> None:
    digest = "ab12" * 16
    assert cns.scan_text("README.md", f"checksum {digest} wheel\n") == []


def test_token_inside_a_longer_base64_run_passes() -> None:
    blob = _token("Ab") + "Cd" * 20 + "+/=="
    assert cns.scan_text("doc.md", f"blob {blob}\n") == []
    assert cns.scan_text("doc.md", f"x{_token()}y\n") == []  # 66 chars, not line-bounded at 64


@pytest.mark.parametrize(
    "line",
    [
        '"integrity": "sha512-{t}"',
        "sha256 {t}",
        "url(data:image/png;base64,{t})",
    ],
)
def test_integrity_and_image_contexts_pass(line: str) -> None:
    assert cns.scan_text("ui/src/x.ts", line.format(t=_token()) + "\n") == []


@pytest.mark.parametrize(
    "path",
    [
        "ui/package-lock.json",
        "uv.lock",
        "ui/vendor/lib.min.js",
        "docs/requirements/spec.md",
        "docs/prototypes/operator-console-preview.html",
    ],
)
def test_path_skips(path: str) -> None:
    assert cns.scan_text(path, f"x {_token()} y\n") == []


def test_bare_token_line_fails() -> None:
    assert _rules(cns.scan_text("notes.txt", _token() + "\n")) == ["B"]


# --- rule A: forbidden tracked paths -------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        ".env",
        "deploy/demo-host/.env",
        ".env.production",
        ".secrets",
        ".secrets.bak",
        "k.pem",
        "home/.ssh/id_ed25519",
        "id_rsa.pub",
    ],
)
def test_forbidden_paths_fail(path: str) -> None:
    hit = cns.check_path(path)
    assert hit is not None and hit.rule == "A"


@pytest.mark.parametrize("path", [".env.example", "deploy/demo-host/.env.example", "src/ids.py"])
def test_allowed_paths_pass(path: str) -> None:
    assert cns.check_path(path) is None


def test_tracked_env_fails_in_a_repo(tmp_path: Path) -> None:
    root = _git_repo(tmp_path, {".env": "A=1\n", ".env.example": "A=\n"})
    assert [(f.path, f.rule) for f in cns.scan(root)] == [(".env", "A")]


# --- rule C: assignments -------------------------------------------------------------


def test_real_password_hash_fails() -> None:
    value = "scrypt:16384:8:1:" + "0a" * 16 + ":" + "1b" * 32
    line = "DEMO_PASSWORD_HASH" + "=" + value
    assert _rules(cns.scan_text(".env.example", line + "\n")) == ["C"]


@pytest.mark.parametrize(
    "name", ["HCLOUD_TOKEN", "DEMO_PASSWORD", "DEMO_QA_PASSWORD", "DEMO_QA_PASSWORD_HASH"]
)
def test_real_values_fail(name: str) -> None:
    assert _rules(cns.scan_text("x.sh", f"export {name}=s3cretValue42\n")) == ["C"]


@pytest.mark.parametrize(
    "line",
    [
        "DEMO_PASSWORD_HASH=",
        "DEMO_PASSWORD_HASH=<hash>",
        "DEMO_QA_PASSWORD_HASH=scrypt:16384:8:1:<salt hex>:<hash hex>",
        "DEMO_PASSWORD_HASH=scrypt:16384:8:1:<salt hex>:<hash hex>",
        'f"DEMO_PASSWORD_HASH=scrypt:{N}:{R}:{P}"',
        'HCLOUD_TOKEN="$(tr -d x)"',
        "HCLOUD_TOKEN=$TOKEN",
        "HCLOUD_TOKEN=… exec",
        "DEMO_PASSWORD=changeme",
        'ln.startswith("DEMO_PASSWORD_HASH=")',
        "MY_DEMO_PASSWORD=s3cretValue42",  # different variable
    ],
)
def test_placeholders_pass(line: str) -> None:
    assert cns.scan_text("x.md", line + "\n") == []


def test_sentinel_skips_rule_c_too() -> None:
    line = "DEMO_PASSWORD" + f"=s3cretValue42  # {cns.SENTINEL}"
    assert cns.scan_text("x.sh", line) == []


# --- rule D: the local .secrets token -------------------------------------------------


def test_rule_d_reports_path_only(tmp_path: Path) -> None:
    token = _token("Rt")
    root = _git_repo(tmp_path, {"leak.txt": f"pasted {token} here\n", "ok.txt": "fine\n"})
    secrets = tmp_path / "fake-secrets"
    secrets.write_text(f"hetzner-creds\r\nAPI token\r\n{token}\r\n")
    findings = cns.scan_local_secret(root, secrets)
    assert [(f.path, f.rule) for f in findings] == [("leak.txt", "D")]
    assert token not in "".join(str(f) for f in findings)


def test_rule_d_needs_exactly_one_token_line(tmp_path: Path) -> None:
    root = _git_repo(tmp_path, {"ok.txt": "fine\n"})
    secrets = tmp_path / "fake-secrets"
    secrets.write_text(f"{_token('Ab')}\n{_token('Cd')}\n")
    assert cns.scan_local_secret(root, secrets) is None
