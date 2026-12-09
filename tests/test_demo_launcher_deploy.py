"""Front door deploy files: the Dockerfile CMD's logs, new-password.sh (H3a), compose,
Caddyfile, ignore rules and the egress probe (deploy/demo-host; h1 H2, MAE-311).

``docker compose config`` needs only the CLI (no daemon, no images). The Caddyfile
validate tests skip without a ``caddy`` binary; CI does not install one, so the
static Caddyfile assertions below always run and H3b validates inside the pinned
caddy image on the VM (smoke.sh does it before ``up``).
"""

from __future__ import annotations

import importlib.util
import ipaddress
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from demo_launcher_support import (
    DEMO_HOST_DIR,
    HOST,
    LAUNCHER_DIR,
    PASSWORD,
    PASSWORD_HASH,
    REAL_HOME,
    SALT,
    Records,
    _up,
    auth,
    base_env,
    cookie,
    login,
    records_fixture,  # noqa: F401  (fixture)
    settings_mod,
    sid_from,
    wait_for,
    wait_ready,
)


def test_uvicorn_with_the_dockerfile_flags_logs_no_secret(tmp_path: Path, records: Records) -> None:
    """The real CMD (``--no-access-log`` etc.) in a subprocess: grep its whole stderr."""
    pkg_root = tmp_path / "pkg"
    pkg_root.mkdir()
    (pkg_root / "demo_launcher").symlink_to(LAUNCHER_DIR, target_is_directory=True)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    env = {
        **base_env(),
        "PATH": os.environ["PATH"],
        "PYTHONPATH": str(pkg_root),
        "DEMO_TRUSTED_PROXY": "127.0.0.1",
        "DEMO_INSTANCE_ROOT": str(tmp_path / "run"),
        "DEMO_CONSOLE_CMD": f"{sys.executable} {tmp_path / 'fake_console.py'} "
        f"--record {records.path}",
    }
    cmd = [
        sys.executable, "-m", "uvicorn", "--factory", "demo_launcher.app:create_app",
        "--host", "127.0.0.1", "--port", str(port),
        "--no-access-log", "--no-server-header", "--no-proxy-headers", "--log-level", "warning",
    ]  # fmt: skip
    proc = subprocess.Popen(cmd, env=env, stderr=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        base = f"http://127.0.0.1:{port}"
        headers = {"Host": HOST, "X-Forwarded-For": "203.0.113.4"}
        with httpx.Client(base_url=base, headers=headers, trust_env=False, timeout=30) as client:
            wait_for(lambda: _up(client), timeout=20)
            assert "server" not in client.get("/_demo/").headers
            assert login(client, "wrong-password-in-log-test").status_code == 401
            response = login(client)
            sid = sid_from(response)
            ready = wait_ready(client, sid)
            token = ready.headers["location"].removeprefix("/#t=")
            client.get("/api/echo?ticket=planted-ticket-value", headers=cookie(sid))
            client.get(
                "/api/events/ticket?ticket=x", headers={"X-Maestro-Session": "planted-session"}
            )
    finally:
        proc.send_signal(signal.SIGTERM)
        out, err = proc.communicate(timeout=30)
    log = (out + err).decode()
    assert '"event":"start"' in log and '"event":"ready"' in log
    for needle in (PASSWORD, PASSWORD_HASH, SALT.hex(), token, sid, "#t=", "ticket", "planted",
                   "wrong-password-in-log-test", "om_session", "X-Maestro-Session"):  # fmt: skip
        assert needle not in log, needle
    assert list((tmp_path / "run").iterdir()) == []  # consoles died with the launcher


# -- deploy files ------------------------------------------------------------------


def _new_password(tmp_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run H3a's hcloud/new-password.sh with a temp DEMO_ROOT and HOME."""
    script = DEMO_HOST_DIR / "hcloud" / "new-password.sh"
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "DEMO_ROOT": str(tmp_path)}
    return subprocess.run(
        ["bash", str(script), *args], capture_output=True, text=True, check=True, env=env
    )


def _env_file(path: Path) -> dict[str, str]:
    return dict(line.split("=", 1) for line in path.read_text().splitlines() if "=" in line)


def test_hashes_from_new_password_sh_start_the_launcher(tmp_path: Path) -> None:
    """H3a integration: the first deploy runs only ``new-password.sh --qa``, so the
    launcher must start on DEMO_QA_PASSWORD_HASH alone; scrypt n/r/p and the key
    length are read from the stored string."""
    env_file = tmp_path / ".env"
    env_file.write_text("DEMO_HOST=demo.test\n")
    qa_run = _new_password(tmp_path, "--qa")
    qa_password = (tmp_path / ".demo-password-qa").read_text().strip()
    stored = _env_file(env_file)
    assert "DEMO_PASSWORD_HASH" not in stored and stored["DEMO_HOST"] == "demo.test"
    qa_hash = stored["DEMO_QA_PASSWORD_HASH"]
    assert qa_password not in qa_run.stdout + qa_run.stderr
    assert qa_hash not in qa_run.stdout + qa_run.stderr
    assert oct(env_file.stat().st_mode & 0o777) == "0o600"
    settings = settings_mod.Settings.from_env({**stored, "DEMO_TRUSTED_PROXY": "172.30.0.2"})
    assert settings.qa_password
    (parsed,) = settings.password_hashes
    assert (parsed.n, parsed.r, parsed.p, len(parsed.digest)) == (16384, 8, 1, 32)
    assert auth.verify_password(qa_password, settings.password_hashes)
    assert not auth.verify_password(qa_password[:-1], settings.password_hashes)
    _new_password(tmp_path)  # the client password retires the QA one (DN-h1.9)
    password = (tmp_path / ".demo-password").read_text().strip()
    rotated = settings_mod.Settings.from_env(
        {**_env_file(env_file), "DEMO_TRUSTED_PROXY": "172.30.0.2"}
    )
    assert not rotated.qa_password
    assert auth.verify_password(password, rotated.password_hashes)
    assert not auth.verify_password(qa_password, rotated.password_hashes)


@pytest.mark.parametrize("script", ["smoke.sh", "hcloud/new-password.sh"])
def test_shell_scripts_parse(script: str) -> None:
    subprocess.run(["bash", "-n", str(DEMO_HOST_DIR / script)], check=True)


def _docker_compose() -> list[str] | None:
    if shutil.which("docker") is None:
        return None
    probe = subprocess.run(
        ["docker", "compose", "version"],
        capture_output=True,
        check=False,
        env={**os.environ, "HOME": REAL_HOME},
    )
    return ["docker", "compose"] if probe.returncode == 0 else None


def _compose_config(*files: str, **env: str) -> dict:
    compose = _docker_compose()
    if compose is None:
        pytest.skip("docker compose is not installed here; H3b validates on the VM")
    example = DEMO_HOST_DIR / ".env.example"
    args = [arg for f in files for arg in ("-f", str(DEMO_HOST_DIR / f))]
    result = subprocess.run(
        [*compose, "--env-file", str(example), *args, "config", "--format", "json"],
        capture_output=True, text=True, check=False, cwd=DEMO_HOST_DIR,
        env={**os.environ, "HOME": REAL_HOME, **env},
    )  # fmt: skip
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.parametrize(
    "files", [("docker-compose.yml",), ("docker-compose.yml", "docker-compose.local.yml")]
)
def test_compose_config_validates(files: tuple[str, ...]) -> None:
    config = _compose_config(*files)
    services = config["services"]
    for name in ("caddy", "launcher"):
        service = services[name]
        assert service["restart"] == "unless-stopped"
        assert service["cap_drop"] == ["ALL"]
        assert "no-new-privileges:true" in service["security_opt"]
        assert service["read_only"] is True
        assert service["pids_limit"] and service["mem_limit"]
    launcher, caddy = services["launcher"], services["caddy"]
    assert set(launcher["networks"]) == {"demo"} and "ports" not in launcher
    assert launcher["user"] == "10001:10001"
    assert any(t.startswith("/run/demo:") for t in launcher["tmpfs"])
    assert config["networks"]["demo"]["internal"] is True
    assert caddy["cap_add"] == ["NET_BIND_SERVICE"]
    assert {p["target"] for p in caddy["ports"]} == {80, 443}
    assert all(p["protocol"] == "tcp" for p in caddy["ports"])
    assert "@sha256:" in caddy["image"]
    mode = "internal" if len(files) == 2 else "acme"
    assert caddy["environment"]["DEMO_TLS_MODE"] == mode


def test_compose_fixes_both_addresses_outside_the_dynamic_range() -> None:
    """Critique F2: Docker hands out dynamic addresses only from ip_range, so neither
    fixed address can be taken first; the launcher trusts only Caddy's."""
    config = _compose_config("docker-compose.yml")
    (ipam,) = config["networks"]["demo"]["ipam"]["config"]
    subnet, dynamic = ipaddress.ip_network(ipam["subnet"]), ipaddress.ip_network(ipam["ip_range"])
    assert dynamic.subnet_of(subnet) and dynamic != subnet
    services = config["services"]
    caddy_ip = ipaddress.ip_address(services["caddy"]["networks"]["demo"]["ipv4_address"])
    launcher_ip = ipaddress.ip_address(services["launcher"]["networks"]["demo"]["ipv4_address"])
    for fixed in (caddy_ip, launcher_ip):
        assert fixed in subnet and fixed not in dynamic
    assert caddy_ip != launcher_ip
    assert services["launcher"]["environment"]["DEMO_TRUSTED_PROXY"] == str(caddy_ip)
    moved = _compose_config("docker-compose.yml", DEMO_PROXY_ADDR="172.30.0.9")["services"]
    assert moved["caddy"]["networks"]["demo"]["ipv4_address"] == "172.30.0.9"
    assert moved["launcher"]["environment"]["DEMO_TRUSTED_PROXY"] == "172.30.0.9"


def test_launcher_gets_only_named_demo_variables() -> None:
    """Critique F5: no env_file, so nothing else in .env reaches the launcher's /proc."""
    text = (DEMO_HOST_DIR / "docker-compose.yml").read_text()
    assert "env_file" not in text
    launcher = _compose_config("docker-compose.yml")["services"]["launcher"]
    assert all(name.startswith("DEMO_") for name in launcher["environment"])
    assert {"DEMO_HOST", "DEMO_PASSWORD_HASH", "DEMO_QA_PASSWORD_HASH"} <= set(
        launcher["environment"]
    )


@pytest.mark.parametrize("tls_mode", ["acme", "internal"])
def test_caddyfile_validates(tls_mode: str) -> None:
    caddy = shutil.which("caddy")
    if caddy is None:
        pytest.skip("caddy is not installed here; smoke.sh validates it inside the caddy image")
    env = {**os.environ, "DEMO_HOST": "demo.example.com", "DEMO_TLS_MODE": tls_mode}
    config = str(DEMO_HOST_DIR / "Caddyfile")
    result = subprocess.run(
        [caddy, "validate", "--adapter", "caddyfile", "--config", config],
        capture_output=True, text=True, check=False, env=env,
    )  # fmt: skip
    assert result.returncode == 0, result.stderr
    adapted = subprocess.run(
        [caddy, "adapt", "--adapter", "caddyfile", "--config", config],
        capture_output=True, text=True, check=True, env=env,
    )  # fmt: skip
    text = adapted.stdout
    assert '"protocols":["h1","h2"]' in text
    assert '"parameter":"ticket","type":"delete"' in text
    assert '"flush_interval":-1' in text
    assert "max-age=31536000" in text
    assert ('"module":"internal"' in text) is (tls_mode == "internal")


def test_dockerfile_pins_and_hardening() -> None:
    text = (DEMO_HOST_DIR / "Dockerfile").read_text()
    assert "python:3.12-slim@sha256:" in text
    assert "--require-hashes" in text and "sha256sum -c" in text and "--no-deps" in text
    assert "USER demo" in text and "--uid 10001" in text
    for flag in ("--no-access-log", "--no-server-header", "--no-proxy-headers"):
        assert flag in text
    assert "HEALTHCHECK" in text and "/_demo/healthz" in text
    requirements = (DEMO_HOST_DIR / "requirements.txt").read_text()
    assert "--hash=sha256:" in requirements
    for package in ("fastapi==", "uvicorn==", "httpx==", "sse-starlette=="):
        assert package in requirements
    pins = [line for line in requirements.splitlines() if line and line[0].isalnum()]
    assert not [line for line in pins if line.startswith(("open-maestro", "-e", "."))]


def test_caddyfile_edge_hardening() -> None:
    """Critique F10 (static, so it runs without caddy)."""
    text = (DEMO_HOST_DIR / "Caddyfile").read_text()
    for needle in (
        "admin off",
        "max_size 1MB",
        "read_header 10s",
        "idle 2m",
        "?X-Content-Type-Options nosniff",
        "?Referrer-Policy no-referrer",
        "flush_interval -1",
        "delete ticket",
    ):
        assert needle in text, needle
    directives = [line.strip() for line in text.splitlines()]
    for cut in ("read_body ", "write "):  # either timeout would cut the event stream
        assert not any(line.startswith(cut) for line in directives), cut


def test_ignore_rules_cover_env_variants_and_header_files() -> None:
    """Critique F11."""
    for name in (".gitignore", ".dockerignore"):
        rules = (DEMO_HOST_DIR / name).read_text().splitlines()
        assert {".env", ".env.*", "*.env", "!.env.example", "*.hdr"} <= set(rules), name


def _egress_probe() -> object:
    spec = importlib.util.spec_from_file_location("egress_probe", DEMO_HOST_DIR / "egress_probe.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_egress_probe_fails_closed(capsys: pytest.CaptureFixture[str]) -> None:
    """Critique F4: any reachable target fails the smoke (exit 1); only the
    gateway's sshd is allowed."""
    probe = _egress_probe()
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    port = listener.getsockname()[1]
    try:
        reachable = [
            ("local tcp", lambda: socket.create_connection(("127.0.0.1", port), 2).close())
        ]
        assert probe.run(reachable) == 1
        assert "local tcp: REACHABLE" in capsys.readouterr().out
        allowed = [("gateway", lambda: socket.create_connection(("127.0.0.1", port), 2).close())]
        assert probe.run([], allowed) == 0
    finally:
        listener.close()
    closed = [("closed tcp", lambda: socket.create_connection(("127.0.0.1", port), 2).close())]
    assert probe.run(closed) == 0
    assert "closed tcp: blocked" in capsys.readouterr().out
    labels = [label for label, _ in probe.PROBES]
    for needle in ("DNS", "getent", "UDP/53", "169.254.169.254", "1.1.1.1"):
        assert any(needle in label for label in labels), needle
