"""Front door: cookie-routed proxy, SSE, per-visitor caps, reaper and resume
(deploy/demo-host/launcher; h1 H2, MAE-310). The harness is ``demo_launcher_support``.
"""

from __future__ import annotations

import gzip
import json
import logging
import os
import resource
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import httpx
import pytest
from demo_launcher_support import (
    HOST,
    ORIGIN,
    FakeClock,
    Launcher,
    Records,
    clock_fixture,  # noqa: F401  (fixture)
    cookie,
    instances,
    launcher_app,
    launcher_fixture,  # noqa: F401  (fixture)
    login,
    proxy_mod,
    records_fixture,  # noqa: F401  (fixture)
    sid_from,
    sid_from_or_none,
    start_demo,
    start_launcher_fixture,  # noqa: F401  (fixture)
    wait_for,
    wait_ready,
)

# -- proxy -------------------------------------------------------------------------


def test_proxy_routes_by_cookie_and_forwards_only_the_target_console_cookie(
    launcher: Launcher,
) -> None:
    sid_a, _, inst_a = start_demo(launcher, "203.0.113.1")
    sid_b, _, inst_b = start_demo(launcher, "203.0.113.2")
    assert inst_a.port != inst_b.port
    jar = cookie(sid_a, f"om_session_{inst_a.port}=mine", f"om_session_{inst_b.port}=theirs")
    with launcher.client("203.0.113.1") as client:
        response = client.get(
            "/api/echo",
            headers={
                **jar,
                "Origin": ORIGIN,
                "X-Forwarded-Host": "evil.test",
                "X-Forwarded-Proto": "http",
                "Forwarded": "for=1.2.3.4",
                "X-Real-IP": "1.2.3.4",
            },
        )
    assert response.status_code == 200
    body = response.json()
    assert body["port"] == inst_a.port
    seen = dict(body["headers"])
    assert seen["host"] == HOST and seen["origin"] == ORIGIN
    assert seen["cookie"] == f"om_session_{inst_a.port}=mine"
    for name in (
        "x-forwarded-for",
        "x-forwarded-host",
        "x-forwarded-proto",
        "forwarded",
        "x-real-ip",
    ):
        assert name not in seen


def test_headers_named_by_connection_are_hop_by_hop() -> None:
    raw = [
        (b"Connection", b"keep-alive, X-Secret-Hop"),
        (b"X-Secret-Hop", b"v"),
        (b"X-Forwarded-For", b"1.2.3.4"),
        (b"Host", b"demo.test"),
    ]
    assert proxy_mod._without(raw, proxy_mod._DROP_REQUEST) == [(b"Host", b"demo.test")]


def test_event_streams_are_capped_per_sid(launcher: Launcher) -> None:
    sid, _, inst = start_demo(launcher)
    cap = launcher_app.MAX_STREAMS_PER_SID
    with launcher.client() as client:
        streams = [
            client.stream("GET", "/api/events?tick=0.2", headers=cookie(sid)) for _ in range(cap)
        ]
        readers = []  # keep each iterator alive: a dropped one closes its response
        for stream in streams:
            response = stream.__enter__()
            assert response.status_code == 200
            readers.append(response.iter_raw())
            next(readers[-1])
        assert inst.streams == cap
        refused = client.get("/api/events?tick=0.2", headers=cookie(sid))
        assert refused.status_code == 429 and refused.json() == {"error": "too_many_streams"}
        streams[0].__exit__(None, None, None)
        wait_for(lambda: inst.streams == cap - 1)
        for stream in streams[1:]:
            stream.__exit__(None, None, None)
    wait_for(lambda: inst.streams == 0)


def test_request_without_a_live_sid(launcher: Launcher) -> None:
    with launcher.client() as client:
        assert client.get("/projects").headers["location"] == "/_demo/"
        assert client.get("/_demo").headers["location"] == "/_demo/"
        api = client.get("/api/project", headers=cookie("forged-sid"))
        assert api.status_code == 401 and api.json() == {"error": "no_demo_session"}
        assert client.get("/_demo/unknown").status_code == 404


def test_body_over_64_kib_is_413_and_bodies_are_resent_with_a_length(
    launcher: Launcher, records: Records
) -> None:
    sid, _, _ = start_demo(launcher)
    limit = proxy_mod.MAX_BODY_BYTES
    with launcher.client() as client:
        assert (
            client.post("/api/echo", content=b"x" * (limit + 1), headers=cookie(sid)).status_code
            == 413
        )

        def chunks() -> Iterator[bytes]:
            yield b"a" * 1000
            yield b"b" * 1000

        ok = client.post("/api/echo", content=chunks(), headers=cookie(sid))
    assert ok.status_code == 200 and ok.json()["body_len"] == 2000
    seen = dict(ok.json()["headers"])
    assert seen["content-length"] == "2000" and "transfer-encoding" not in seen


def test_gzip_bytes_pass_through_unchanged(launcher: Launcher) -> None:
    sid, _, _ = start_demo(launcher)
    expected = gzip.compress(b"hello gzip " * 20, mtime=0)
    with launcher.client() as client:
        with client.stream("GET", "/api/gzip", headers=cookie(sid)) as response:
            raw = b"".join(response.iter_raw())
            assert response.headers["content-encoding"] == "gzip"
            assert response.headers["content-length"] == str(len(expected))
    assert raw == expected


def test_quiet_sse_stream_stays_open_25s_and_its_heartbeat_arrives(launcher: Launcher) -> None:
    """X-h1-9: silent for 20 s, then a heartbeat; httpx's 5 s default would cut it."""
    sid, _, _ = start_demo(launcher)
    received: list[tuple[float, bytes]] = []
    begin = time.monotonic()
    with launcher.client() as client:
        timeout = httpx.Timeout(5.0, read=30.0)
        with client.stream("GET", "/api/events?quiet=1", headers=cookie(sid), timeout=timeout) as r:
            assert r.status_code == 200
            assert r.headers["content-type"].startswith("text/event-stream")
            for chunk in r.iter_raw():
                received.append((time.monotonic() - begin, chunk))
                if time.monotonic() - begin >= 25:
                    break
    elapsed = time.monotonic() - begin
    assert elapsed >= 25, f"stream ended after {elapsed:.1f}s"
    assert any(b": heartbeat" in chunk for _, chunk in received)
    assert received[0][0] >= 19  # nothing was sent before the quiet period ended


def test_sse_frames_arrive_before_the_stream_ends_and_disconnect_closes_upstream(
    launcher: Launcher, records: Records
) -> None:
    sid, _, _ = start_demo(launcher)
    with launcher.client() as client:
        with client.stream("GET", "/api/events?tick=0.2", headers=cookie(sid)) as response:
            first = next(response.iter_raw())
            assert b"event: hello" in first
    wait_for(lambda: bool(records.all("sse_closed")))


def test_a_dead_child_is_dropped_before_proxying(launcher: Launcher) -> None:
    sid, _, inst = start_demo(launcher)
    directory = inst.directory
    os.kill(inst.proc.pid, signal.SIGKILL)
    wait_for(lambda: inst.proc.poll() is not None)
    with launcher.client() as client:
        response = client.get("/api/echo", headers=cookie(sid))
    assert response.status_code == 401
    assert launcher.registry.get(sid) is None
    assert not directory.exists()


# -- idle, reaper, caps ------------------------------------------------------------


def test_activity_rule() -> None:
    rule = proxy_mod.counts_as_activity
    assert rule("GET", "/api/project", 200)
    assert rule("POST", "/api/runs", 202)
    assert not rule("GET", "/api/events", 200)
    assert not rule("POST", "/api/events/ticket", 200)
    assert not rule("GET", "/api/health", 200)
    assert not rule("POST", "/api/auth", 200)
    assert not rule("GET", "/api/project", 401)
    assert not rule("GET", "/api/project", 403)
    assert not rule("GET", "/", 200)


def test_upstream_401_403_and_the_stream_do_not_reset_idle(
    launcher: Launcher, clock: FakeClock
) -> None:
    sid, _, inst = start_demo(launcher)
    stamped = inst.last_seen
    clock.advance(60)
    with launcher.client() as client:
        for path in ("/api/status/401", "/api/status/403", "/api/health", "/"):
            client.get(path, headers=cookie(sid))
        with client.stream("GET", "/api/events?tick=0.2", headers=cookie(sid)) as r:
            next(r.iter_raw())
        assert inst.last_seen == stamped
        client.get("/api/status/200", headers=cookie(sid))
    assert inst.last_seen == clock.now


def test_idle_reaper_sigterms_and_removes_the_instance_dir(
    launcher: Launcher, clock: FakeClock, records: Records
) -> None:
    sid, _, inst = start_demo(launcher)
    proc, directory = inst.proc, inst.directory
    clock.advance(29 * 60)
    launcher.call(launcher.registry.reap())
    assert launcher.registry.get(sid) is inst and proc.poll() is None
    clock.advance(60)
    launcher.call(launcher.registry.reap())
    assert launcher.registry.get(sid) is None
    assert proc.poll() is not None
    assert records.all("sigterm")
    assert not directory.exists()


def test_sigkill_after_the_grace_period(
    start_launcher: Callable[..., Launcher], clock: FakeClock, records: Records
) -> None:
    launcher = start_launcher("ignore-term", kill_grace=0.5)
    sid, _, inst = start_demo(launcher)
    proc = inst.proc
    clock.advance(31 * 60)
    launcher.call(launcher.registry.reap())
    assert records.all("sigterm")
    assert proc.returncode == -signal.SIGKILL
    assert not inst.directory or not inst.directory.exists()


def test_hard_cap_reaps_an_active_console_at_90_minutes(
    launcher: Launcher, clock: FakeClock
) -> None:
    sid, _, inst = start_demo(launcher)
    with launcher.client() as client:
        for _ in range(9):  # active every 10 minutes
            clock.advance(10 * 60 - 1)
            assert client.get("/api/echo", headers=cookie(sid)).status_code == 200
            launcher.call(launcher.registry.reap())
        assert launcher.registry.get(sid) is inst
        clock.advance(10)
        launcher.call(launcher.registry.reap())
    assert launcher.registry.get(sid) is None


def test_full_demo_is_503(start_launcher: Callable[..., Launcher]) -> None:
    launcher = start_launcher(max_instances=2)
    start_demo(launcher, "203.0.113.1")
    start_demo(launcher, "203.0.113.2")
    with launcher.client("203.0.113.3") as client:
        response = login(client)
    assert response.status_code == 503
    assert response.headers["Retry-After"] == "60"  # QA F-1
    assert "The demo is full; try again in a few minutes." in response.text


def test_max_per_ip(start_launcher: Callable[..., Launcher]) -> None:
    launcher = start_launcher()
    start_demo(launcher, "203.0.113.5")
    with launcher.client("203.0.113.5") as client:  # a second browser, no sid
        response = login(client)
    assert response.status_code == 429
    assert "already running from your network" in response.text
    two = start_launcher(max_per_ip=2)
    start_demo(two, "203.0.113.6")
    start_demo(two, "203.0.113.6")
    assert len(two.registry.active()) == 2


def test_twenty_concurrent_starts_never_exceed_the_cap(
    start_launcher: Callable[..., Launcher], records: Records
) -> None:
    launcher = start_launcher(max_instances=3)

    def attempt(i: int) -> int:
        with launcher.client(f"198.18.0.{i + 1}") as client:
            return login(client).status_code

    with ThreadPoolExecutor(max_workers=20) as pool:
        codes = list(pool.map(attempt, range(20)))
    # the rest are 503 (full) or 429 (the password queue is bounded, critique F1)
    assert codes.count(303) == 3 and set(codes) <= {303, 503, 429}
    wait_for(lambda: len(launcher.registry.children()) == 3)
    time.sleep(0.5)
    assert len(records.all("start")) == 3
    assert len(launcher.registry.active()) == 3


def test_resume_replaces_the_console_in_the_same_slot(
    start_launcher: Callable[..., Launcher], records: Records
) -> None:
    launcher = start_launcher(max_instances=1)
    sid, token, inst = start_demo(launcher)
    old_pid, old_dir = inst.proc.pid, inst.directory
    with launcher.client() as client:
        assert "Continue your demo" in client.get("/_demo/", headers=cookie(sid)).text
        response = client.post("/_demo/resume", headers={**cookie(sid), "Origin": ORIGIN})
        assert response.status_code == 303 and response.headers["location"] == "/_demo/wait"
        ready = wait_ready(client, sid)
        new_token = ready.headers["location"].removeprefix("/#t=")
        assert new_token and new_token != token
        assert inst.proc.pid != old_pid and not old_dir.exists()
        assert len(launcher.registry.active()) == 1  # the cap of 1 still holds
        # the password with a live sid (the email-link case) does the same
        again = login(client, sid=sid)
        assert again.status_code == 303 and sid_from_or_none(again) is None
        third = wait_ready(client, sid).headers["location"].removeprefix("/#t=")
    assert third not in (token, new_token)
    assert [r["env"]["OPEN_MAESTRO_UI_TOKEN"] for r in records.all("start")] == [
        token,
        new_token,
        third,
    ]


def test_password_less_resume_keeps_the_90_minute_clock(
    launcher: Launcher, clock: FakeClock
) -> None:
    sid, _, inst = start_demo(launcher)
    started = inst.started
    with launcher.client() as client:
        clock.advance(60 * 60)
        client.post("/_demo/resume", headers={**cookie(sid), "Origin": ORIGIN})
        wait_ready(client, sid)
        assert inst.started == started  # resume did not extend the session
        clock.advance(30 * 60)
        response = client.post("/_demo/resume", headers={**cookie(sid), "Origin": ORIGIN})
        assert response.status_code == 200 and "time limit" in response.text
        assert launcher.registry.get(sid) is None
        assert login(client, sid=sid).status_code == 303  # the password starts afresh


def test_spawn_timeout_shows_the_failed_page_and_frees_the_slot(
    start_launcher: Callable[..., Launcher],
) -> None:
    launcher = start_launcher("silent", spawn_timeout=1.0, kill_grace=0.5)
    with launcher.client() as client:
        sid = sid_from(login(client))
        response = wait_ready(client, sid)
    assert response.status_code == 503 and "did not start" in response.text
    assert launcher.registry.active() == []
    assert list((launcher.registry.settings.instance_root).iterdir()) == []


def test_wrong_token_in_the_console_line_fails_the_spawn(
    start_launcher: Callable[..., Launcher],
) -> None:
    launcher = start_launcher("wrong-token", kill_grace=0.5)
    with launcher.client() as client:
        sid = sid_from(login(client))
        assert wait_ready(client, sid).status_code == 503


def test_shutdown_stops_every_console(start_launcher: Callable[..., Launcher]) -> None:
    launcher = start_launcher()
    _, _, inst = start_demo(launcher)
    launcher.stop()
    assert inst.proc.poll() is not None
    assert list(launcher.registry.settings.instance_root.iterdir()) == []


# -- critique fixes: stream race, per-visitor pool share, passthrough ---------------


def test_concurrent_stream_opens_admit_exactly_the_cap(launcher: Launcher) -> None:
    """Critique F3: the slot is reserved before the upstream call, so a burst of
    10 opens gets exactly MAX_STREAMS_PER_SID streams."""
    sid, _, inst = start_demo(launcher)
    cap = launcher_app.MAX_STREAMS_PER_SID
    barrier = threading.Barrier(10)
    opened: list[tuple[httpx.Client, Any]] = []

    def open_one(_: int) -> int:
        client = launcher.client()
        barrier.wait()
        stream = client.stream("GET", "/api/events?tick=0.2", headers=cookie(sid))
        response = stream.__enter__()
        opened.append((client, stream))
        return response.status_code

    with ThreadPoolExecutor(max_workers=10) as pool:
        codes = list(pool.map(open_one, range(10)))
    assert sorted(codes) == [200] * cap + [429] * (10 - cap)
    assert inst.streams == cap
    for client, stream in opened:
        stream.__exit__(None, None, None)
        client.close()
    wait_for(lambda: inst.streams == 0 and inst.requests == 0)


def test_one_visitor_cannot_take_every_upstream_connection(
    start_launcher: Callable[..., Launcher],
) -> None:
    """Critique F3: a per-visitor cap on in-flight requests, and a pool sized for every
    visitor's cap, so visitor A's slow requests never delay visitor B."""
    launcher = start_launcher(max_instances=2)
    sid_a, _, inst_a = start_demo(launcher, "203.0.113.1")
    sid_b, _, _ = start_demo(launcher, "203.0.113.2")
    cap = launcher_app.MAX_REQUESTS_PER_SID
    assert launcher.app.state.proxy.max_connections >= 2 * cap

    def slow(_: int) -> int:
        with launcher.client("203.0.113.1") as client:
            return client.get("/api/sleep?s=2", headers=cookie(sid_a)).status_code

    with ThreadPoolExecutor(max_workers=cap + 4) as pool:
        futures = [pool.submit(slow, i) for i in range(cap + 4)]
        wait_for(lambda: inst_a.requests == cap and sum(f.done() for f in futures) == 4)
        begin = time.monotonic()
        with launcher.client("203.0.113.2") as client:
            other = client.get("/api/echo", headers=cookie(sid_b))
        other_took = time.monotonic() - begin
        codes = [f.result(30) for f in futures]
    assert other.status_code == 200 and other_took < 1.0
    assert codes.count(200) == cap and codes.count(429) == 4
    wait_for(lambda: inst_a.requests == 0)


def test_host_and_x_maestro_session_pass_through_unchanged(
    start_launcher: Callable[..., Launcher],
) -> None:
    """Caddy sends ``Host: demo.merven.ai`` (no port over 443); the launcher forwards
    it verbatim and strips ``:443`` nowhere."""
    launcher = start_launcher(host="demo.merven.ai")
    sid, _, _ = start_demo(launcher)
    with launcher.client() as client:
        plain = client.get("/api/echo", headers={**cookie(sid), "X-Maestro-Session": "s-test"})
        with_port = client.get("/api/echo", headers={**cookie(sid), "Host": "demo.merven.ai:443"})
    seen = dict(plain.json()["headers"])
    assert seen["host"] == "demo.merven.ai"
    assert seen["x-maestro-session"] == "s-test"
    assert dict(with_port.json()["headers"])["host"] == "demo.merven.ai:443"


def test_console_session_cookie_keeps_secure_through_the_proxy(launcher: Launcher) -> None:
    """Critique F9: H1's console sets ``Secure`` behind a public origin; the proxy
    relays the Set-Cookie byte for byte."""
    sid, token, inst = start_demo(launcher, redeem=False)
    with launcher.client() as client:
        response = client.post("/api/auth", json={"token": token}, headers=cookie(sid))
    assert response.status_code == 200
    assert response.headers["set-cookie"] == (
        f"om_session_{inst.port}=s; HttpOnly; Path=/; SameSite=strict; Secure"
    )
    assert inst.session_opened


# -- critique fixes: token window, quota, OOM order, second tab ----------------------


def test_a_console_whose_token_is_never_redeemed_is_reaped_after_the_spawn_timeout(
    launcher: Launcher, clock: FakeClock
) -> None:
    """Critique F5: an undelivered or unredeemed token lives at most spawn_timeout."""
    sid, _, inst = start_demo(launcher, redeem=False)
    proc, directory = inst.proc, inst.directory
    sid_used, _, used = start_demo(launcher, "203.0.113.11")
    clock.advance(launcher.registry.settings.spawn_timeout - 1)
    launcher.call(launcher.registry.reap())
    assert launcher.registry.get(sid) is inst
    clock.advance(1)
    launcher.call(launcher.registry.reap())
    assert launcher.registry.get(sid) is None
    assert proc.poll() is not None and not directory.exists()
    assert launcher.registry.get(sid_used) is used  # a redeemed one stays


def test_an_instance_over_its_byte_quota_is_stopped(
    start_launcher: Callable[..., Launcher], caplog: pytest.LogCaptureFixture
) -> None:
    """Critique F6: one visitor cannot fill the shared tmpfs."""
    caplog.set_level(logging.INFO)
    quota = 256 * 1024
    launcher = start_launcher(instance_max_bytes=quota)
    sid, _, inst = start_demo(launcher)
    directory = inst.directory
    launcher.call(launcher.registry.reap())
    assert launcher.registry.get(sid) is inst
    (directory / "tmp" / "fill.bin").write_bytes(b"x" * (quota + 1))
    launcher.call(launcher.registry.reap())
    assert launcher.registry.get(sid) is None and not directory.exists()
    events = [json.loads(r.getMessage()) for r in caplog.records if r.name == "demo_launcher"]
    assert any(e["event"] == "stop" and e.get("reason") == "quota" for e in events)


def test_consoles_are_confined_for_the_oom_killer_and_file_size(tmp_path: Path) -> None:
    """Critique F6: the OOM killer prefers a console (500) to the launcher (0), and a
    console cannot write one file larger than its quota."""
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        proc_dir = tmp_path / str(child.pid)
        proc_dir.mkdir()
        (proc_dir / "oom_score_adj").write_text("0\n")
        instances.confine(child.pid, 1 << 20, proc_root=tmp_path)
        assert (proc_dir / "oom_score_adj").read_text() == "500"
        assert instances.CONSOLE_OOM_SCORE_ADJ == 500
        if hasattr(resource, "prlimit"):  # Linux (the image); macOS has no prlimit
            assert resource.prlimit(child.pid, resource.RLIMIT_FSIZE) == (1 << 20, 1 << 20)
    finally:
        child.kill()
        child.wait()


def test_continue_with_the_demo_open_in_another_tab_asks_first(launcher: Launcher) -> None:
    """Critique F12: a second tab does not silently kill the first one's console."""
    sid, _, inst = start_demo(launcher)
    old_pid = inst.proc.pid
    resume = {**cookie(sid), "Origin": ORIGIN}
    with launcher.client() as client:
        with client.stream("GET", "/api/events?tick=0.2", headers=cookie(sid)) as stream:
            reader = stream.iter_raw()  # kept alive: a dropped iterator closes the stream
            next(reader)
            ask = client.post("/_demo/resume", headers=resume)
            assert ask.status_code == 200 and "other tab" in ask.text
            assert 'name="confirm"' in ask.text and inst.proc.pid == old_pid
            again = login(client, sid=sid)  # the password page path asks too
            assert again.status_code == 200 and "other tab" in again.text
            go = client.post("/_demo/resume", data={"confirm": "1"}, headers=resume)
            assert go.status_code == 303 and go.headers["location"] == "/_demo/wait"
        assert wait_ready(client, sid).status_code == 303
    assert inst.proc.pid != old_pid
