"""Front door: password gate, hash admission, request guard, start and settings
(deploy/demo-host/launcher; h1 H2, MAE-310). The harness (fake console, launcher on
a real uvicorn, fake clock) is ``demo_launcher_support``.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import sys
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from demo_launcher_support import (
    HOST,
    ORIGIN,
    PASSWORD,
    PASSWORD_HASH,
    SALT,
    FakeClock,
    Launcher,
    Records,
    auth,
    base_env,
    clock_fixture,  # noqa: F401  (fixture)
    cookie,
    launcher_app,
    launcher_fixture,  # noqa: F401  (fixture)
    login,
    make_hash,
    make_settings,
    records_fixture,  # noqa: F401  (fixture)
    settings_mod,
    sid_from,
    start_demo,
    start_launcher_fixture,  # noqa: F401  (fixture)
    wait_ready,
)

# -- password and rate limits ------------------------------------------------------


def test_wrong_password_is_401_and_non_ascii_is_not_500(launcher: Launcher) -> None:
    with launcher.client() as client:
        assert login(client, "wrong-password").status_code == 401
        response = login(client, "pässwörd-ünïcode")
    assert response.status_code == 401
    assert "not right" in response.text
    assert launcher.registry.active() == []


def test_compare_digest_is_called_on_bytes(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[type, type]] = []
    real = auth.hmac.compare_digest

    def spy(a: Any, b: Any) -> bool:
        seen.append((type(a), type(b)))
        return real(a, b)

    monkeypatch.setattr(auth.hmac, "compare_digest", spy)
    stored = (auth.ScryptHash.parse(PASSWORD_HASH),)
    assert auth.verify_password(PASSWORD, stored)
    assert not auth.verify_password("ünïcode", stored)
    assert not auth.verify_password("", stored)
    assert not auth.verify_password("x" * 257, stored)
    assert seen == [(bytes, bytes), (bytes, bytes)]


def test_sixth_attempt_per_ip_is_429_until_the_window_passes(
    launcher: Launcher, clock: FakeClock
) -> None:
    with launcher.client("198.51.100.7") as client:
        assert [login(client, "nope").status_code for _ in range(5)] == [401] * 5
        refused = login(client, PASSWORD)
        assert refused.status_code == 429
        with launcher.client("198.51.100.8") as other:
            assert login(other, "nope").status_code == 401  # other IPs unaffected
        clock.advance(61)
        assert login(client, PASSWORD).status_code == 303


def test_ipv6_clients_in_one_slash64_share_a_key(launcher: Launcher) -> None:
    for i in range(5):
        with launcher.client(f"2001:db8:1:2::{i + 1}") as client:
            assert login(client, "nope").status_code == 401
    with launcher.client("2001:db8:1:2:ffff::9") as client:
        assert login(client, "nope").status_code == 429
    with launcher.client("2001:db8:1:3::1") as client:  # the next /64
        assert login(client, "nope").status_code == 401


def test_global_rate_refuses_single_requests_without_a_lockout(
    launcher: Launcher, clock: FakeClock
) -> None:
    """DN-h1.8 / critique 4: a sustained wrong-password flood from many IPs keeps the
    global window full, yet a correct password is never refused by it."""
    for i in range(30):  # 30 failures from 6 IPs (5 each, the per-IP limit)
        clock.advance(0.1)  # under the hash budget (F1)
        with launcher.client(f"192.0.2.{i // 5 + 1}") as client:
            assert login(client, "nope").status_code == 401
    with launcher.client("203.0.113.98") as other:
        assert login(other, "nope").status_code == 429  # above the global rate
        assert login(other, "nope").status_code == 429  # refusals are not counted
    with launcher.client("203.0.113.99") as fresh:
        assert login(fresh, PASSWORD).status_code == 303  # no lockout, even now
    clock.advance(61)  # the window drains
    with launcher.client("203.0.113.97") as later:
        assert login(later, "nope").status_code == 401


def test_limiter_map_is_capped_and_evicts_the_stalest_key(clock: FakeClock) -> None:
    window = auth.SlidingWindow(1, clock=clock, max_keys=3)
    for key in ("a", "b", "c", "d"):
        assert window.hit(key)
    assert len(window) == 3
    assert window.allow("a")  # evicted, so fresh again
    assert not window.allow("d")
    assert auth.MAX_LIMITER_KEYS == 10_000


# -- request guard -----------------------------------------------------------------


def test_x_forwarded_for_is_trusted_only_from_the_configured_proxy(
    start_launcher: Callable[..., Launcher],
) -> None:
    proxy = ipaddress.ip_address("172.30.0.2")
    assert auth.client_key("172.30.0.2", "1.2.3.4", proxy) == "1.2.3.4"
    assert auth.client_key("172.30.0.2", "6.6.6.6, 1.2.3.4", proxy) == "1.2.3.4"
    assert auth.client_key("172.30.0.3", "1.2.3.4", proxy) is None
    assert auth.client_key("172.30.0.2", None, proxy) is None
    assert auth.client_key("172.30.0.2", "not-an-ip", proxy) is None
    assert auth.client_key("172.30.0.2", "::ffff:1.2.3.4", proxy) == "1.2.3.4"
    launcher = start_launcher(trusted_proxy=ipaddress.ip_address("10.9.9.9"))
    with launcher.client() as client:
        assert client.get("/_demo/").status_code == 403  # the peer is not "Caddy"
        assert login(client).status_code == 403


def test_wrong_host_and_missing_xff_are_403(launcher: Launcher) -> None:
    with launcher.client(Host="evil.test") as client:
        assert client.get("/_demo/").status_code == 403
    with launcher.client() as client:
        assert client.get("/_demo/", headers={"X-Forwarded-For": ""}).status_code == 403
        assert client.get("/_demo/", headers={"Host": f"{HOST}:443"}).status_code == 200


@pytest.mark.parametrize("origin", [None, "https://evil.test", "http://demo.test", "null"])
def test_post_without_the_exact_origin_is_403(launcher: Launcher, origin: str | None) -> None:
    headers = {"Origin": origin} if origin else {}
    with launcher.client() as client:
        for path in ("/_demo/start", "/_demo/resume"):
            response = client.post(path, data={"password": PASSWORD}, headers=headers)
            assert response.status_code == 403
    assert launcher.registry.active() == []


def test_demo_pages_carry_the_security_headers(launcher: Launcher) -> None:
    with launcher.client() as client:
        page = client.get("/_demo/")
        root = client.get("/")
    assert page.status_code == 200
    assert 'action="/_demo/start"' in page.text and "<script" not in page.text
    assert root.status_code == 303 and root.headers["location"] == "/_demo/"
    for response in (page, root):
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["x-frame-options"] == "DENY"
        assert response.headers["referrer-policy"] == "same-origin"
        csp = response.headers["content-security-policy"]
        assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp


def test_demo_pages_do_not_strip_the_referrer(launcher: Launcher) -> None:
    """Why: live QA LQ-1 — under ``Referrer-Policy: no-referrer`` (header or meta) a
    real browser serialises ``Origin: null`` on the form POST to ``/_demo/start``,
    and the guard answers 403, so no real browser could pass the password gate.
    What: the pages send ``same-origin`` and carry no ``no-referrer`` meta; the
    guard still refuses an explicit ``Origin: null``.
    Test: header value, no meta, ``Origin: null`` 403 (also covered above)."""
    with launcher.client() as client:
        page = client.get("/_demo/")
        null_origin = client.post(
            "/_demo/start", data={"password": PASSWORD}, headers={"Origin": "null"}
        )
    assert page.status_code == 200
    assert page.headers["referrer-policy"] == "same-origin"
    assert "no-referrer" not in page.text
    assert null_origin.status_code == 403
    assert launcher.registry.active() == []


# -- start, token, env -------------------------------------------------------------


def test_start_spawns_a_console_and_hands_the_token_out_once(
    launcher: Launcher, records: Records
) -> None:
    with launcher.client() as client:
        response = login(client)
        assert response.status_code == 303
        assert response.headers["location"] == "/_demo/wait"
        set_cookie = response.headers["set-cookie"].lower()
        for attribute in ("secure", "httponly", "samesite=strict", "path=/"):
            assert attribute in set_cookie
        assert "domain=" not in set_cookie
        sid = sid_from(response)
        ready = wait_ready(client, sid)
        token = ready.headers["location"].removeprefix("/#t=")
        again = client.get("/_demo/wait", headers=cookie(sid))
        assert again.status_code == 303 and again.headers["location"] == "/"
        port = launcher.registry.get(sid).port
        # the token is the one the console got, and it is one-shot there
        assert (
            client.post("/api/auth", json={"token": token}, headers=cookie(sid)).status_code == 200
        )
        assert (
            client.post("/api/auth", json={"token": token}, headers=cookie(sid)).status_code == 401
        )
    (start,) = records.all("start")
    assert start["env"]["OPEN_MAESTRO_UI_TOKEN"] == token
    argv = start["argv"]
    assert argv[argv.index("--ui-public-origin") + 1] == ORIGIN
    assert argv[argv.index("--ui-idle-exit") + 1] == "35"
    for flag in ("--ui", "--demo", "--no-browser", "--no-memory", "--skip-sync"):
        assert flag in argv
    assert argv[argv.index("--ui-host") + 1] == "127.0.0.1"
    assert argv[argv.index("--ui-port") + 1] == "0"
    assert port and port != launcher.port


def test_child_env_is_an_allowlist(launcher: Launcher, records: Records, tmp_path: Path) -> None:
    start_demo(launcher)
    env = records.all("start")[0]["env"]
    for secret in ("DEMO_PASSWORD_HASH", "HCLOUD_TOKEN", "OLLAMA_HOST", "OPENAI_BASE_URL"):
        assert secret not in env
    run = tmp_path / "run"
    assert Path(env["HOME"]).parent.parent == run and env["HOME"].endswith("/home")
    assert Path(env["TMPDIR"]).parent == Path(env["HOME"]).parent
    assert records.all("start")[0]["cwd"] == str(Path(env["HOME"]).parent)
    extras = set(env) - {"PATH", "LANG", "HOME", "TMPDIR", "OPEN_MAESTRO_UI_TOKEN"}
    assert extras <= {"PWD", "SHLVL", "_", "__CF_USER_TEXT_ENCODING", "LC_CTYPE"}  # set by the OS
    inst_dir = Path(env["HOME"]).parent
    assert oct(inst_dir.stat().st_mode & 0o777) == "0o700"
    assert oct((inst_dir / "console.log").stat().st_mode & 0o777) == "0o600"


def test_console_log_no_longer_holds_the_token_once_ready(launcher: Launcher) -> None:
    sid, token, inst = start_demo(launcher)
    log = inst.directory / "console.log"
    assert token not in log.read_text()
    assert log.stat().st_size == 0


def test_logs_hold_no_secret(
    launcher: Launcher, records: Records, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    sid, token, inst = start_demo(launcher)
    with launcher.client() as client:
        client.get("/api/echo?ticket=planted-ticket-value", headers=cookie(sid, "om_session_1=x"))
        login(client, "a-wrong-password-attempt")
    text = caplog.text
    events = [json.loads(r.getMessage()) for r in caplog.records if r.name == "demo_launcher"]
    assert {"start", "spawn", "ready"} <= {e["event"] for e in events}
    for needle in (PASSWORD, PASSWORD_HASH, SALT.hex(), token, sid, "#t=", "ticket", "om_session"):
        assert needle not in text
    assert "a-wrong-password-attempt" not in text


# -- start-up refusals -------------------------------------------------------------


def test_settings_defaults_and_refusals() -> None:
    settings = settings_mod.Settings.from_env(base_env())
    assert (settings.max_instances, settings.max_per_ip) == (4, 1)
    assert (settings.idle_minutes, settings.max_minutes, settings.spawn_timeout) == (30, 90, 30.0)
    assert settings.console_idle_exit == 35 and settings.origin == ORIGIN
    qa = settings_mod.Settings.from_env(
        {**base_env(), "DEMO_QA_PASSWORD_HASH": make_hash("qa-test-only", bytes(16))}
    )
    assert auth.verify_password("qa-test-only", qa.password_hashes)
    assert auth.verify_password(PASSWORD, qa.password_hashes)
    bad = [
        {"DEMO_MAX_PER_IP": "3"},
        {"DEMO_MAX_PER_IP": "0"},
        {"DEMO_PASSWORD_HASH": ""},
        {"DEMO_PASSWORD_HASH": "plaintext-password"},
        {"DEMO_PASSWORD_HASH": PASSWORD_HASH.replace("16384", "1000")},
        {"DEMO_QA_PASSWORD_HASH": "scrypt:16384:8:1:00:00"},
        {"DEMO_HOST": "https://demo.test"},
        {"DEMO_HOST": ""},
        {"DEMO_HOST": "localhost"},  # the console refuses it (h1 H1), so must we
        {"DEMO_HOST": "127.0.0.1"},
        {"DEMO_HOST": "demo.test:8443"},
        {"DEMO_TRUSTED_PROXY": "caddy"},
        {"DEMO_MAX_INSTANCES": "many"},
    ]
    for override in bad:
        with pytest.raises(settings_mod.ConfigError) as excinfo:
            settings_mod.Settings.from_env({**base_env(), **override})
        assert "plaintext-password" not in str(excinfo.value)


def test_refuses_to_start_without_the_h1_console_flags(tmp_path: Path, records: Records) -> None:
    fake = tmp_path / "fake_console.py"
    with pytest.raises(settings_mod.ConfigError, match="--ui-public-origin"):
        settings_mod.check_console((sys.executable, str(fake), "--old"))
    with pytest.raises(settings_mod.ConfigError, match="cannot run"):
        settings_mod.check_console((str(tmp_path / "no-such-maestro"),))
    settings_mod.check_console((sys.executable, str(fake)))  # the new flags: accepted
    settings = make_settings(tmp_path, records)
    old = settings_mod.Settings(
        **{**settings.__dict__, "console_cmd": (sys.executable, str(fake), "--old")}
    )
    with pytest.raises(settings_mod.ConfigError):
        launcher_app.create_app(old)


def test_settings_accept_either_hash_or_both() -> None:
    """H3a: the first deploy sets only DEMO_QA_PASSWORD_HASH (new-password.sh --qa)."""
    qa_hash = make_hash("qa-test-only", bytes(16))
    only_qa = settings_mod.Settings.from_env(
        {**base_env(), "DEMO_PASSWORD_HASH": "", "DEMO_QA_PASSWORD_HASH": qa_hash}
    )
    assert only_qa.qa_password and len(only_qa.password_hashes) == 1
    assert auth.verify_password("qa-test-only", only_qa.password_hashes)
    assert not auth.verify_password(PASSWORD, only_qa.password_hashes)
    assert not settings_mod.Settings.from_env(base_env()).qa_password
    with pytest.raises(settings_mod.ConfigError, match="DEMO_QA_PASSWORD_HASH"):
        settings_mod.Settings.from_env({**base_env(), "DEMO_PASSWORD_HASH": ""})


def test_scrypt_parameters_and_key_length_come_from_the_stored_hash() -> None:
    salt = bytes(range(32))
    digest = hashlib.scrypt(b"pw-test-only", salt=salt, n=2**15, r=8, p=2, dklen=64, maxmem=1 << 26)
    stored = auth.ScryptHash.parse(f"scrypt:32768:8:2:{salt.hex()}:{digest.hex()}")
    assert (stored.n, stored.r, stored.p, len(stored.digest)) == (2**15, 8, 2, 64)
    assert auth.verify_password("pw-test-only", (stored,))
    assert not auth.verify_password("pw-test-onlY", (stored,))


def test_qa_password_is_announced_at_start_up(
    start_launcher: Callable[..., Launcher], caplog: pytest.LogCaptureFixture
) -> None:
    """Critique F7: a QA hash left in place after H4 shows up in the logs."""
    caplog.set_level(logging.INFO)
    start_launcher(qa_password=True)
    events = [
        json.loads(r.getMessage())["event"] for r in caplog.records if r.name == "demo_launcher"
    ]
    assert "qa_password_enabled" in events


# -- hash admission (critique F1) ----------------------------------------------------


def _spy_hashes(monkeypatch: pytest.MonkeyPatch, gate: threading.Event | None = None) -> list[str]:
    """Count (and optionally hold) every password the launcher hashes."""
    calls: list[str] = []
    real = launcher_app.verify_password

    def spy(password: str, hashes: Any) -> bool:
        calls.append(password)
        if gate is not None:
            gate.wait(20)
        return bool(real(password, hashes))

    monkeypatch.setattr(launcher_app, "verify_password", spy)
    return calls


def test_hash_queue_is_bounded_and_overflow_is_429_before_hashing(
    launcher: Launcher, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = threading.Event()
    calls = _spy_hashes(monkeypatch, gate)
    bound = launcher_app.MAX_HASH_QUEUE

    def attempt(i: int) -> tuple[int, str | None, float]:
        begin = time.monotonic()
        with launcher.client(f"192.0.2.{i // 5 + 1}") as client:
            response = login(client, "nope")
        return response.status_code, response.headers.get("retry-after"), time.monotonic() - begin

    with ThreadPoolExecutor(max_workers=50) as pool:
        futures = [pool.submit(attempt, i) for i in range(50)]
        deadline = time.monotonic() + 10
        while sum(f.done() for f in futures) < 50 - bound:
            assert time.monotonic() < deadline, "overflow requests were not refused at once"
            time.sleep(0.02)
        early = [f.result() for f in futures if f.done()]
        assert len(calls) <= launcher_app.MAX_CONCURRENT_HASHES  # the rest wait, unhashed
        gate.set()
        results = [f.result(30) for f in futures]
    assert all(code == 429 and retry == "5" and took < 2 for code, retry, took in early)
    codes = [code for code, _, _ in results]
    assert codes.count(401) == bound and codes.count(429) == 50 - bound
    assert len(calls) == bound


def test_global_hash_budget_is_checked_before_hashing(
    launcher: Launcher, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _spy_hashes(monkeypatch)
    budget = launcher_app.HASHES_PER_SECOND
    codes = []
    for i in range(budget + 3):  # the fake clock stands still: one second's budget
        with launcher.client(f"198.51.100.{i // 5 + 1}") as client:
            response = login(client, "nope")
            codes.append(response.status_code)
    assert codes == [401] * budget + [429] * 3
    assert response.headers["retry-after"] == "5"
    assert len(calls) == budget
    clock.advance(1.1)
    with launcher.client("198.51.100.99") as client:
        assert login(client, "nope").status_code == 401
    with launcher.client("198.51.100.98") as client:  # budget refusals did not cost attempts
        assert [login(client, "nope").status_code for _ in range(5)] == [401] * 5


def test_correct_password_succeeds_within_2s_under_a_50_request_flood(launcher: Launcher) -> None:
    """Critique F1 / DN-h1.8 "no lockout", with real scrypt: 50 wrong passwords from 10
    addresses at once, and a visitor who presses the button again when told to wait."""

    def attack(i: int) -> int:
        with launcher.client(f"192.0.2.{i // 5 + 1}") as client:
            return login(client, "wrong-password-in-a-flood").status_code

    def visitor() -> tuple[int, float, int]:
        begin, tries = time.monotonic(), 0
        with launcher.client("203.0.113.200") as client:
            while True:
                tries += 1
                response = login(client)
                if response.status_code != 429:
                    return response.status_code, time.monotonic() - begin, tries
                time.sleep(0.1)

    with ThreadPoolExecutor(max_workers=51) as pool:
        attacks = [pool.submit(attack, i) for i in range(50)]
        time.sleep(0.05)  # the flood is in flight first
        status, elapsed, tries = pool.submit(visitor).result(10)
        codes = [f.result(30) for f in attacks]
    assert status == 303, status
    assert elapsed < 2.0, f"correct password took {elapsed:.2f}s ({tries} tries)"
    assert set(codes) <= {401, 429} and codes.count(429) > 0


def test_a_live_sid_resumes_without_hashing(
    launcher: Launcher, monkeypatch: pytest.MonkeyPatch
) -> None:
    sid, _, inst = start_demo(launcher)
    calls = _spy_hashes(monkeypatch)
    old_pid = inst.proc.pid
    with launcher.client() as client:
        response = login(client, "not-even-the-password", sid=sid)
        assert response.status_code == 303 and response.headers["location"] == "/_demo/wait"
        assert "set-cookie" not in response.headers
        assert wait_ready(client, sid).status_code == 303
    assert calls == [] and inst.proc.pid != old_pid
