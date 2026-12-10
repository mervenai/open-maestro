"""Deploy scripts for the hosted demo (h1 H3b, MAE-312; docs/ops/demo-host-hetzner.md §5).

Nothing here contacts a server, GitHub or DNS. ``deploy.sh`` runs in ``DEPLOY_DRY_RUN=1``
mode with every network tool stubbed to fail, and end to end with ``ssh`` replaced by a
stub that runs the streamed ``bash -s`` locally against a temp "host" root, ``rsync``
pointed at local paths, and ``gh``, ``git``, ``dig``, ``curl``, ``openssl`` and
``docker`` stubbed. ``remote.sh`` is also run directly (streamed over stdin, as on the
host) for idempotency, release rotation, rollback, password handover, label checks and
the log filter. No test reads ``.secrets``.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
HCLOUD = REPO / "deploy" / "demo-host" / "hcloud"
DEPLOY = HCLOUD / "deploy.sh"
REMOTE = HCLOUD / "remote.sh"
NEW_SCRIPTS = ["deploy.sh", "remote.sh", "remote-status.sh", "rotate-password.sh"]
NETWORK_TOOLS = ["ssh", "scp", "rsync", "gh", "dig", "curl", "openssl", "hcloud"]
SENTINELS = ("scrypt:16384:8:1:5e17e1", "sentinel-password-5e17e1")

STUB = """#!/bin/sh
printf '%s %s\\n' "$(basename "$0")" "$*" >> "$STUB_LOG"
"""
# Host-side stubs: answers come from STUB_* variables so each test sets the scene.
HOST_STUBS = {
    "docker": STUB
    + """case "$1" in
  version) printf '%s\\n' "${STUB_DOCKER_VERSION:-29.8.1}" ;;
  ps) printf '%s' "${STUB_DOCKER_PS:-}" ;;
  image) printf '%s\\n' "${STUB_IMAGE_LABELS:-}" ;;
  network) printf '%s' "${STUB_NETWORKS:-}" ;;
  compose) case " $* " in
      *" logs "*) printf '%s\\n' "${STUB_LOGS:-}" ;;
      *" exec "*) printf '%s\\n' "${STUB_EXEC:-}" ;;
    esac ;;
esac
exit 0
""",
    "ss": STUB + 'printf "%s" "${STUB_SS:-}"\n',
    "id": STUB + 'printf "%s\\n" "${STUB_USER:-demo}"\n',
    "curl": STUB + 'printf "%s\\n" "${STUB_IPV4:-178.156.160.20}"\n',
    "free": STUB,
    "df": STUB,
}


def _stub_dir(tmp_path: Path, stubs: dict[str, str]) -> Path:
    """Why: tests must prove which external commands a script runs, offline.
    What: writes executable shell stubs into tmp_path/bin and returns the dir.
    Test: a stub called with args appends "<name> <args>" to $STUB_LOG.
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    for name, body in stubs.items():
        path = bin_dir / name
        path.write_text(body)
        path.chmod(0o755)
    return bin_dir


def _calls(tmp_path: Path) -> list[str]:
    log = tmp_path / "stub.log"
    return log.read_text().splitlines() if log.exists() else []


def _deploy(tmp_path: Path, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
    """Why: deploy.sh must be runnable in tests without touching the network.
    What: runs deploy.sh with every network tool stubbed to log and fail (exit 97).
    Test: with DEPLOY_DRY_RUN=1 the stub log stays empty.
    """
    bin_dir = _stub_dir(tmp_path, {t: STUB + "exit 97\n" for t in NETWORK_TOOLS})
    base = {
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "HOME": str(tmp_path),
        "STUB_LOG": str(tmp_path / "stub.log"),
    }
    return subprocess.run(
        ["bash", str(DEPLOY), *args], capture_output=True, text=True, check=False,
        env={**base, **env}, cwd=tmp_path,
    )  # fmt: skip


@pytest.fixture
def host(tmp_path: Path) -> Path:
    """A fake /opt/maestro-demo with the tree deploy.sh rsyncs (hcloud/ and a Caddyfile)."""
    root = tmp_path / "opt"
    (root / "hcloud").mkdir(parents=True)
    shutil.copy(HCLOUD / "new-password.sh", root / "hcloud" / "new-password.sh")
    (root / "Caddyfile").write_text("{$DEMO_HOST} {\n}\n")
    (root / "Caddyfile").chmod(0o600)
    (tmp_path / "home").mkdir()
    return root


def _remote(tmp_path: Path, root: Path, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
    """Why: remote.sh reaches the host as `ssh host bash -s -- <cmd> < remote.sh`, so a
    child that read stdin would eat the rest of the script; test that exact form.
    What: streams remote.sh into `bash -s -- <args>` with DEMO_ROOT=root, HOME=tmp/home
    and the host stubs first on PATH.
    Test: `env-init` on an empty root creates a 0600 .env.
    """
    bin_dir = _stub_dir(tmp_path, HOST_STUBS)
    base = {
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "HOME": str(tmp_path / "home"),
        "DEMO_ROOT": str(root),
        "STUB_LOG": str(tmp_path / "stub.log"),
    }
    with REMOTE.open() as script:
        return subprocess.run(
            ["bash", "-s", "--", *args], stdin=script, capture_output=True, text=True,
            check=False, env={**base, **env},
        )  # fmt: skip


def _env(root: Path) -> list[str]:
    return (root / ".env").read_text().splitlines()


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def _put_release(root: Path, name: str, content: bytes) -> str:
    """Put a wheel and SHA256SUMS into dist.new/ as deploy.sh's rsync does; return its sha256."""
    new = root / "dist.new"
    new.mkdir(exist_ok=True)
    (new / name).write_bytes(content)
    digest = hashlib.sha256(content).hexdigest()
    (new / "SHA256SUMS").write_text(f"{digest}  {name}\n")
    return digest


def _release(directory: Path) -> dict[str, str]:
    lines = (directory / "release.env").read_text().splitlines()
    return dict(line.split("=", 1) for line in lines)


# -- syntax and lint ------------------------------------------------------------------


@pytest.mark.parametrize("script", sorted(p.name for p in HCLOUD.glob("*.sh")))
def test_scripts_parse(script: str) -> None:
    subprocess.run(["bash", "-n", str(HCLOUD / script)], check=True)


def test_new_scripts_exist() -> None:
    assert all((HCLOUD / name).is_file() for name in NEW_SCRIPTS)


@pytest.mark.skipif(shutil.which("shellcheck") is None, reason="shellcheck not installed")
def test_shellcheck_clean() -> None:
    scripts = sorted(p.name for p in HCLOUD.glob("*.sh"))
    result = subprocess.run(
        ["shellcheck", "-x", *scripts], capture_output=True, text=True, cwd=HCLOUD, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_no_xtrace_and_strict_mode() -> None:
    for name in NEW_SCRIPTS:
        text = (HCLOUD / name).read_text()
        assert "set -euo pipefail" in text, name
        assert "set -x" not in text.replace("set +x", ""), name


# -- deploy.sh dry run ----------------------------------------------------------------


def test_dry_run_prints_the_plan_and_contacts_nothing(tmp_path: Path) -> None:
    result = _deploy(tmp_path, DEPLOY_DRY_RUN="1", DEMO_HOST="demo.example.com")
    assert result.returncode == 0, result.stderr
    assert _calls(tmp_path) == []
    out = result.stdout
    for expected in (
        "demo@178.156.160.20",  # DEMO_SSH default
        "dig +short A demo.example.com",
        "api.ipify.org",
        "id -un",
        "docker version --format '{{.Server.Version}}' >= 26.0",
        "ss -Htln",
        "no AAAA record",
        "gh run list --workflow ci.yml --branch main --event push --status success",
        "event == push && headBranch == main && conclusion == success",
        "gh run download",
        "shasum -a 256 -c SHA256SUMS",
        "rsync -rlt --delete",
        "/opt/maestro-demo/dist/",
        "dist.prev/",
        "new-password.sh --qa",
        "DEMO_MAX_INSTANCES=4",
        "DEMO_TLS_MODE=acme",
        "docker compose --env-file .env --env-file dist/release.env build launcher",
        "org.opencontainers.image.revision",
        "https://demo.example.com/_demo/healthz",
        "Strict-Transport-Security",
    ):
        assert expected in out, expected
    assert out.rstrip().splitlines()[-1].startswith("DEPLOY_DRY_RUN=1")


def test_dry_run_names_a_given_run_and_ssh_target(tmp_path: Path) -> None:
    result = _deploy(
        tmp_path, DEPLOY_DRY_RUN="1", DEMO_HOST="demo.example.com",
        WHEEL_RUN_ID="48396965178", DEMO_SSH="demo@203.0.113.7",
    )  # fmt: skip
    assert result.returncode == 0, result.stderr
    assert "gh run view 48396965178" in result.stdout
    assert "demo@203.0.113.7:/opt/maestro-demo/" in result.stdout
    assert _calls(tmp_path) == []


def test_dry_run_never_echoes_env_values(tmp_path: Path) -> None:
    # Built from names so the repo's secret guard (rule C) sees no NAME=value literal.
    leaked = dict.fromkeys(("DEMO_PASSWORD_HASH", "DEMO_QA_PASSWORD_HASH"), SENTINELS[0])
    leaked["DEMO_PASSWORD"] = SENTINELS[1]
    result = _deploy(tmp_path, DEPLOY_DRY_RUN="1", DEMO_HOST="demo.example.com", **leaked)
    assert result.returncode == 0, result.stderr
    for value in SENTINELS:
        assert value not in result.stdout + result.stderr


def test_dry_run_rollback_plan(tmp_path: Path) -> None:
    result = _deploy(tmp_path, "--rollback", DEPLOY_DRY_RUN="1", DEMO_HOST="demo.example.com")
    assert result.returncode == 0, result.stderr
    assert "docker compose --env-file .env --env-file dist/release.env down" in result.stdout
    assert "dist.prev" in result.stdout
    assert "gh run download" not in result.stdout
    assert _calls(tmp_path) == []


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({}, "DEMO_HOST is required"),
        ({"DEMO_HOST": "https://demo.example.com"}, "DEMO_HOST"),
        ({"DEMO_HOST": "demo"}, "DEMO_HOST"),
        ({"DEMO_HOST": "demo.example.com", "WHEEL_RUN_ID": "1;id"}, "WHEEL_RUN_ID"),
        ({"DEMO_HOST": "demo.example.com", "DEMO_SSH": "root@178.156.160.20"}, "DEMO_SSH"),
        ({"DEMO_HOST": "demo.example.com", "DEMO_SSH": "demo@h;id"}, "DEMO_SSH"),
    ],
)
def test_bad_parameters_fail_before_anything_runs(
    tmp_path: Path, env: dict[str, str], message: str
) -> None:
    result = _deploy(tmp_path, DEPLOY_DRY_RUN="1", **env)
    assert result.returncode != 0
    assert message in result.stderr
    assert _calls(tmp_path) == []


def test_unknown_argument_fails(tmp_path: Path) -> None:
    result = _deploy(tmp_path, "--force", DEPLOY_DRY_RUN="1", DEMO_HOST="demo.example.com")
    assert result.returncode != 0
    assert "usage" in result.stderr


# -- remote.sh preflight --------------------------------------------------------------


def test_preflight_on_a_fresh_host(tmp_path: Path, host: Path) -> None:
    result = _remote(tmp_path, host, "preflight")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == ["docker=29.8.1", "ipv4=178.156.160.20", "ports=free"]


def test_preflight_refuses_an_old_engine(tmp_path: Path, host: Path) -> None:
    result = _remote(tmp_path, host, "preflight", STUB_DOCKER_VERSION="25.0.3")
    assert result.returncode != 0
    assert "25.0.3 < 26.0" in result.stderr


def test_preflight_refuses_another_user(tmp_path: Path, host: Path) -> None:
    result = _remote(tmp_path, host, "preflight", STUB_USER="root")
    assert result.returncode != 0
    assert "expected demo" in result.stderr


def test_preflight_refuses_ports_held_by_something_else(tmp_path: Path, host: Path) -> None:
    result = _remote(tmp_path, host, "preflight", STUB_SS="LISTEN 0 4096 0.0.0.0:443 0.0.0.0:*\n")
    assert result.returncode != 0
    assert "80/443" in result.stderr


def test_preflight_refuses_a_network_overlapping_the_demo_subnet(
    tmp_path: Path, host: Path
) -> None:
    networks = "bridge 172.17.0.0/16 \ncoolify 172.30.0.0/16 fd00::/64 \n"
    result = _remote(tmp_path, host, "preflight", STUB_NETWORKS=networks)
    assert result.returncode != 0
    assert "coolify" in result.stderr and "bridge" not in result.stderr


def test_preflight_accepts_our_own_demo_network(tmp_path: Path, host: Path) -> None:
    networks = "bridge 172.17.0.0/16 \nopen-maestro-demo_demo 172.30.0.0/24 \nhost \n"
    result = _remote(tmp_path, host, "preflight", STUB_NETWORKS=networks)
    assert result.returncode == 0, result.stderr


def test_preflight_treats_our_own_caddy_as_an_upgrade(tmp_path: Path, host: Path) -> None:
    result = _remote(
        tmp_path, host, "preflight",
        STUB_SS="LISTEN 0 4096 0.0.0.0:443 0.0.0.0:*\n", STUB_DOCKER_PS="3f2a9c1b\n",
    )  # fmt: skip
    assert result.returncode == 0, result.stderr
    assert "ports=stack" in result.stdout
    assert any("label=com.docker.compose.project=open-maestro-demo" in c for c in _calls(tmp_path))


# -- remote.sh env-init (first-run password handover) ---------------------------------


def test_env_init_first_run_writes_settings_and_a_qa_password(tmp_path: Path, host: Path) -> None:
    result = _remote(tmp_path, host, "env-init", "demo.example.com")
    assert result.returncode == 0, result.stderr
    lines = _env(host)
    for kv in (
        "DEMO_HOST=demo.example.com", "DEMO_MAX_INSTANCES=4", "DEMO_MAX_PER_IP=1",
        "DEMO_IDLE_MINUTES=30", "DEMO_MAX_MINUTES=90", "DEMO_PROXY_ADDR=172.30.0.2",
        "DEMO_TLS_MODE=acme",
    ):  # fmt: skip
        assert kv in lines
    (qa_hash,) = [ln.split("=", 1)[1] for ln in lines if ln.startswith("DEMO_QA_PASSWORD_HASH=")]
    pw_file = tmp_path / "home" / ".demo-password-qa"
    password = pw_file.read_text().strip()
    assert _mode(host / ".env") == 0o600 and _mode(pw_file) == 0o600
    out = result.stdout + result.stderr
    assert password not in out and qa_hash not in out
    assert "demo.example.com" not in out  # key names only, never values
    assert result.stdout.rstrip().splitlines()[-1] == "active=qa"


def test_env_init_is_idempotent(tmp_path: Path, host: Path) -> None:
    _remote(tmp_path, host, "env-init", "demo.example.com")
    before = (host / ".env").read_text()
    again = _remote(tmp_path, host, "env-init", "demo.example.com")
    assert again.returncode == 0, again.stderr
    assert (host / ".env").read_text() == before
    assert "added nothing" in again.stdout


def test_env_init_refuses_a_different_demo_host(tmp_path: Path, host: Path) -> None:
    (host / ".env").write_text("DEMO_HOST=other.example.org\n")
    result = _remote(tmp_path, host, "env-init", "demo.example.com")
    assert result.returncode != 0
    assert "DEMO_HOST" in result.stderr and "other.example.org" not in result.stderr
    assert (host / ".env").read_text() == "DEMO_HOST=other.example.org\n"


def test_env_init_keeps_an_existing_client_password(tmp_path: Path, host: Path) -> None:
    (host / ".env").write_text(f"DEMO_PASSWORD_HASH={SENTINELS[0]}")  # no trailing newline
    result = _remote(tmp_path, host, "env-init", "demo.example.com")
    assert result.returncode == 0, result.stderr
    lines = _env(host)
    assert f"DEMO_PASSWORD_HASH={SENTINELS[0]}" in lines and "DEMO_HOST=demo.example.com" in lines
    assert not any(ln.startswith("DEMO_QA_PASSWORD_HASH=") for ln in lines)
    assert not (tmp_path / "home" / ".demo-password-qa").exists()
    assert SENTINELS[0] not in result.stdout + result.stderr
    assert result.stdout.rstrip().splitlines()[-1] == "active=client"


# -- remote.sh stage / rollback -------------------------------------------------------


def test_stage_rotates_once_per_new_wheel(tmp_path: Path, host: Path) -> None:
    (host / ".env").write_text("DEMO_HOST=demo.example.com\n")
    (host / ".env").chmod(0o600)
    (host / "launcher").mkdir()
    (host / "launcher" / "app.py").write_text("")
    (host / "launcher" / "app.py").chmod(0o600)  # an operator umask of 077
    first = _put_release(host, "open_maestro-1.0-py3-none-any.whl", b"one")
    assert _remote(tmp_path, host, "stage", "11", "a" * 40).returncode == 0
    assert _release(host / "dist") == {
        "WHEEL_FILE": "open_maestro-1.0-py3-none-any.whl", "WHEEL_SHA256": first,
        "GIT_SHA": "a" * 40, "WHEEL_RUN_ID": "11",
    }  # fmt: skip
    assert [p.name for p in (host / "wheels").glob("*.whl")] == [
        "open_maestro-1.0-py3-none-any.whl"
    ]
    assert _mode(host) == 0o750 and _mode(host / "Caddyfile") == 0o644
    assert _mode(host / "launcher" / "app.py") == 0o644 and _mode(host / ".env") == 0o600
    assert not (host / "dist.new").exists() and not (host / "dist.prev").exists()

    second = _put_release(host, "open_maestro-1.1-py3-none-any.whl", b"two")
    assert _remote(tmp_path, host, "stage", "12", "b" * 40).returncode == 0
    assert _release(host / "dist")["WHEEL_SHA256"] == second
    assert _release(host / "dist.prev")["WHEEL_SHA256"] == first
    assert [p.name for p in (host / "wheels").glob("*.whl")] == [
        "open_maestro-1.1-py3-none-any.whl"
    ]

    _put_release(host, "open_maestro-1.1-py3-none-any.whl", b"two")  # re-run, same wheel
    again = _remote(tmp_path, host, "stage", "12", "b" * 40)
    assert again.returncode == 0, again.stderr
    assert "unchanged" in again.stdout
    assert _release(host / "dist.prev")["WHEEL_SHA256"] == first  # previous release kept


def test_stage_rejects_a_bad_checksum(tmp_path: Path, host: Path) -> None:
    _put_release(host, "open_maestro-1.0-py3-none-any.whl", b"one")
    assert _remote(tmp_path, host, "stage", "11", "a" * 40).returncode == 0
    _put_release(host, "open_maestro-1.1-py3-none-any.whl", b"two")
    (host / "dist.new" / "open_maestro-1.1-py3-none-any.whl").write_bytes(b"tampered")
    result = _remote(tmp_path, host, "stage", "12", "b" * 40)
    assert result.returncode != 0
    assert "checksum" in result.stderr
    assert _release(host / "dist")["WHEEL_RUN_ID"] == "11"
    assert not (host / "dist.prev").exists()


def test_rollback_swaps_releases_and_restarts(tmp_path: Path, host: Path) -> None:
    (host / ".env").write_text("DEMO_HOST=demo.example.com\n")
    _put_release(host, "open_maestro-1.0-py3-none-any.whl", b"one")
    _remote(tmp_path, host, "stage", "11", "a" * 40)
    _put_release(host, "open_maestro-1.1-py3-none-any.whl", b"two")
    _remote(tmp_path, host, "stage", "12", "b" * 40)
    assert _remote(tmp_path, host, "prev-sha").stdout.strip() == "a" * 40

    result = _remote(tmp_path, host, "rollback")
    assert result.returncode == 0, result.stderr
    assert _release(host / "dist")["WHEEL_RUN_ID"] == "11"
    assert _release(host / "dist.prev")["WHEEL_RUN_ID"] == "12"
    assert [p.name for p in (host / "wheels").glob("*.whl")] == [
        "open_maestro-1.0-py3-none-any.whl"
    ]
    compose = [c for c in _calls(tmp_path) if c.startswith("docker compose")]
    prefix = "docker compose --env-file .env --env-file dist/release.env"
    assert compose[0].startswith(f"{prefix} down") and compose[-1].startswith(f"{prefix} up -d")


def test_rollback_without_a_previous_release_fails(tmp_path: Path, host: Path) -> None:
    _put_release(host, "open_maestro-1.0-py3-none-any.whl", b"one")
    _remote(tmp_path, host, "stage", "11", "a" * 40)
    result = _remote(tmp_path, host, "rollback")
    assert result.returncode != 0
    assert "dist.prev" in result.stderr
    assert not [c for c in _calls(tmp_path) if " down" in c]


# -- remote.sh rotate / status ---------------------------------------------------------


def test_rotate_retires_the_qa_password_and_recreates_the_launcher(
    tmp_path: Path, host: Path
) -> None:
    _put_release(host, "open_maestro-1.0-py3-none-any.whl", b"one")
    _remote(tmp_path, host, "stage", "11", "a" * 40)
    _remote(tmp_path, host, "env-init", "demo.example.com")
    assert (tmp_path / "home" / ".demo-password-qa").exists()

    result = _remote(tmp_path, host, "rotate")
    assert result.returncode == 0, result.stderr
    lines = _env(host)
    (client_hash,) = [ln.split("=", 1)[1] for ln in lines if ln.startswith("DEMO_PASSWORD_HASH=")]
    assert not any(ln.startswith("DEMO_QA_PASSWORD_HASH=") for ln in lines)
    assert "DEMO_HOST=demo.example.com" in lines
    pw_file = tmp_path / "home" / ".demo-password"
    assert _mode(pw_file) == 0o600
    assert not (tmp_path / "home" / ".demo-password-qa").exists()
    out = result.stdout + result.stderr
    assert pw_file.read_text().strip() not in out and client_hash not in out
    # `restart` would keep the old environment; only a recreate loads the new hash.
    assert any(c.endswith("up -d launcher") for c in _calls(tmp_path))
    assert not any(" restart" in c for c in _calls(tmp_path))


def test_status_drops_secret_bearing_log_lines(tmp_path: Path, host: Path) -> None:
    _put_release(host, "open_maestro-1.0-py3-none-any.whl", b"one")
    _remote(tmp_path, host, "stage", "11", "a" * 40)
    logs = "\n".join(
        [
            '{"event":"start","ip":"1a2b3c4d"}',
            "Cookie: om_session_41234=leak",
            "GET /api/events?ticket=leak",
            "redirect /#t=leak",
        ]
    )
    result = _remote(tmp_path, host, "status", "20", STUB_LOGS=logs)
    assert result.returncode == 0, result.stderr
    assert '"event":"start"' in result.stdout
    assert "leak" not in result.stdout


# -- remote.sh up ---------------------------------------------------------------------


def _staged(tmp_path: Path, host: Path) -> str:
    (host / ".env").write_text("DEMO_HOST=demo.example.com\n")
    digest = _put_release(host, "open_maestro-1.0-py3-none-any.whl", b"one")
    assert _remote(tmp_path, host, "stage", "11", "a" * 40).returncode == 0
    return digest


def test_up_builds_starts_and_checks_the_image_labels(tmp_path: Path, host: Path) -> None:
    digest = _staged(tmp_path, host)
    result = _remote(tmp_path, host, "up", STUB_IMAGE_LABELS=f"{'a' * 40} {digest}")
    assert result.returncode == 0, result.stderr
    prefix = "docker compose --env-file .env --env-file dist/release.env"
    calls = _calls(tmp_path)
    assert f"{prefix} build launcher" in calls and f"{prefix} up -d --remove-orphans" in calls
    image = f"docker image inspect open-maestro-demo-launcher:{'a' * 40}"
    assert any(c.startswith(image) for c in calls)
    assert f"org.openmaestro.wheel.sha256={digest}" in result.stdout
    assert not any("--force-recreate" in c for c in calls)


def test_up_fails_when_the_labels_do_not_match(tmp_path: Path, host: Path) -> None:
    _staged(tmp_path, host)
    result = _remote(tmp_path, host, "up", STUB_IMAGE_LABELS=f"{'a' * 40} {'0' * 64}")
    assert result.returncode != 0
    assert "labels do not match" in result.stderr


def test_up_recreates_caddy_when_its_caddyfile_changed(tmp_path: Path, host: Path) -> None:
    digest = _staged(tmp_path, host)
    result = _remote(
        tmp_path, host, "up", STUB_IMAGE_LABELS=f"{'a' * 40} {digest}",
        STUB_EXEC=f"{'0' * 64}  /etc/caddy/Caddyfile",
    )  # fmt: skip
    assert result.returncode == 0, result.stderr
    assert any(c.endswith("up -d --force-recreate --no-deps caddy") for c in _calls(tmp_path))


# -- deploy.sh end to end (every remote and network tool stubbed) ----------------------

E2E_SHA = "c" * 40
E2E_STUBS = {
    # `ssh <opts> demo@host bash -s -- <cmd>`: run the streamed remote.sh locally.
    "ssh": STUB + 'while [ $# -gt 0 ] && [ "$1" != bash ]; do shift; done\n'
    'DEMO_ROOT="$FAKE_ROOT" HOME="$FAKE_HOME" exec "$@"\n',
    "rsync": """#!/usr/bin/env bash
printf 'rsync %s\\n' "$*" >> "$STUB_LOG"
args=()
while [ $# -gt 0 ]; do
  case "$1" in
    -e) shift ;;
    demo@*:*) a="${1#*:}"; args+=("$FAKE_ROOT${a#/opt/maestro-demo}") ;;
    *) args+=("$1") ;;
  esac
  shift
done
exec "$REAL_RSYNC" "${args[@]}"
""",
    "git": STUB
    + """case " $* " in
  *" rev-parse "*) echo "$FAKE_TREE" ;;
  *" cat-file "*) ;;
  *" archive "*) exec tar -cf - -C "$FAKE_TREE" deploy/demo-host ;;
  *) exit 1 ;;
esac
""",
    "gh": STUB
    + """case "$1 $2" in
  "run list") echo 777 ;;
  "run view") printf '%s\\n' "$STUB_RUN_JSON" ;;
  "run download") while [ $# -gt 0 ]; do [ "$1" = -D ] && dir="$2"; shift; done
    mkdir -p "$dir" && cp "$FAKE_ARTIFACT"/* "$dir"/ ;;
esac
""",
    # A CNAME in front of the A record: only address lines may count.
    "dig": STUB
    + """case "$2" in
  A) printf 'alias.example.net.\\n178.156.160.20\\n' ;;
  AAAA) printf 'alias.example.net.\\n' ;;
esac
""",
    "curl": STUB
    + """case " $* " in
  *api.ipify.org*) echo 178.156.160.20 ;;
  *" -D - "*) printf 'HTTP/2 200\\r\\nstrict-transport-security: max-age=31536000\\r\\n'
    printf 'set-cookie: __Host-demo_sid=leakcookie\\r\\n\\r\\n' ;;
esac
exit 0
""",
    "openssl": STUB + 'case "$1" in x509) echo "issuer=CN=R11";; esac\ncat >/dev/null\n',
    **{k: v for k, v in HOST_STUBS.items() if k != "curl"},
}


def _run_json(**over: str) -> str:
    meta = {
        "event": "push", "headBranch": "main", "conclusion": "success", "workflowName": "CI",
        "headSha": E2E_SHA, "updatedAt": "2026-12-10T00:00:00Z", **over,
    }  # fmt: skip
    return json.dumps(meta)


def _e2e(
    tmp_path: Path, *args: str, sha: str = E2E_SHA, payload: bytes = b"wheel", **env: str
) -> subprocess.CompletedProcess[str]:
    """Why: the steps a first real deploy depends on (run gate, artifact check, file
    sync, staging, password handover, build, label check, live checks) need one test.
    What: runs deploy.sh for real with ssh, rsync, git, gh, dig, curl, openssl and the
    host tools stubbed; the "host" is tmp/opt and the "repo" a fake deploy/demo-host tree.
    Test: exits 0 and leaves a staged release, a QA hash and a 0750 root.
    """
    real_rsync = shutil.which("rsync")
    if real_rsync is None or shutil.which("jq") is None:
        pytest.skip("rsync and jq are needed for the end-to-end deploy test")
    tree = tmp_path / "tree" / "deploy" / "demo-host"
    if not tree.exists():
        (tree / "hcloud").mkdir(parents=True)
        (tree / "launcher").mkdir()
        shutil.copy(HCLOUD / "new-password.sh", tree / "hcloud" / "new-password.sh")
        for name in ("docker-compose.yml", "Caddyfile", "Dockerfile", "launcher/app.py"):
            (tree / name).write_text("# fake\n")
    artifact = tmp_path / "artifact"
    artifact.mkdir(exist_ok=True)
    wheel = artifact / "open_maestro-4.4.0-py3-none-any.whl"
    wheel.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()
    (artifact / "SHA256SUMS").write_text(f"{digest}  {wheel.name}\n")
    root, home = tmp_path / "opt", tmp_path / "home"
    root.mkdir(exist_ok=True)
    home.mkdir(exist_ok=True)
    bin_dir = _stub_dir(tmp_path, E2E_STUBS)
    base = {
        "PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(tmp_path),
        "STUB_LOG": str(tmp_path / "stub.log"), "REAL_RSYNC": real_rsync,
        "FAKE_ROOT": str(root), "FAKE_HOME": str(home), "FAKE_TREE": str(tmp_path / "tree"),
        "FAKE_ARTIFACT": str(artifact), "STUB_RUN_JSON": _run_json(headSha=sha),
        "STUB_IMAGE_LABELS": f"{sha} {digest}", "DEMO_HOST": "demo.example.com",
    }  # fmt: skip
    return subprocess.run(
        ["bash", str(DEPLOY), *args], capture_output=True, text=True, check=False,
        env={**base, **env}, cwd=tmp_path,
    )  # fmt: skip


def test_first_deploy_end_to_end(tmp_path: Path) -> None:
    result = _e2e(tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    root, home = tmp_path / "opt", tmp_path / "home"
    last = result.stdout.rstrip().splitlines()[-1]
    assert last == "ssh demo@178.156.160.20 'cat ~/.demo-password-qa'"
    assert _release(root / "dist")["GIT_SHA"] == E2E_SHA
    assert (root / "docker-compose.yml").exists() and (root / "launcher" / "app.py").exists()
    wheels = [p.name for p in (root / "wheels").glob("*.whl")]
    assert wheels == ["open_maestro-4.4.0-py3-none-any.whl"]
    assert _mode(root) == 0o750 and _mode(root / ".env") == 0o600
    (qa_hash,) = [ln.split("=", 1)[1] for ln in _env(root) if ln.startswith("DEMO_QA_")]
    password = (home / ".demo-password-qa").read_text().strip()
    out = result.stdout + result.stderr
    assert password not in out and qa_hash not in out
    assert "leakcookie" not in out  # Set-Cookie is never printed
    assert "strict-transport-security: max-age=31536000" in out
    calls = _calls(tmp_path)
    assert any(c.startswith("gh run download 777 -n wheel") for c in calls)
    assert "docker compose --env-file .env --env-file dist/release.env build launcher" in calls

    again = _e2e(tmp_path)  # idempotent re-run with the same wheel
    assert again.returncode == 0, again.stdout + again.stderr
    assert "release: unchanged" in again.stdout and "added nothing" in again.stdout
    assert not (root / "dist.prev").exists()
    assert (home / ".demo-password-qa").read_text().strip() == password


@pytest.mark.parametrize(
    "over", [{"event": "pull_request"}, {"headBranch": "feature"}, {"conclusion": "failure"}]
)
def test_deploy_refuses_a_run_that_is_not_a_green_push_to_main(
    tmp_path: Path, over: dict[str, str]
) -> None:
    result = _e2e(tmp_path, STUB_RUN_JSON=_run_json(**over))
    assert result.returncode != 0
    assert "not a successful push to main" in result.stderr
    assert not any(c.startswith(("rsync", "gh run download")) for c in _calls(tmp_path))


def test_upgrade_then_rollback_end_to_end(tmp_path: Path) -> None:
    assert _e2e(tmp_path).returncode == 0
    newer = "d" * 40
    upgrade = _e2e(tmp_path, sha=newer, payload=b"wheel-2")
    assert upgrade.returncode == 0, upgrade.stdout + upgrade.stderr
    root = tmp_path / "opt"
    assert _release(root / "dist")["GIT_SHA"] == newer
    assert _release(root / "dist.prev")["GIT_SHA"] == E2E_SHA
    (tmp_path / "stub.log").unlink()

    back = _e2e(tmp_path, "--rollback")
    assert back.returncode == 0, back.stdout + back.stderr
    assert _release(root / "dist")["GIT_SHA"] == E2E_SHA
    assert _release(root / "dist.prev")["GIT_SHA"] == newer
    calls = _calls(tmp_path)
    down = next(i for i, c in enumerate(calls) if c.endswith("down --remove-orphans"))
    archive = next(i for i, c in enumerate(calls) if " archive " in c)
    assert down < archive  # the running stack is stopped with the files that started it
    assert f"archive --format=tar {E2E_SHA} deploy/demo-host" in calls[archive]
    assert not any(c.startswith("gh ") for c in calls)
