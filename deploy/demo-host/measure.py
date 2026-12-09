"""Step 0 sizing, run **inside** the launcher container (plan §H2 step 0, DN-h1.10).

    docker compose exec -T launcher python - <N> < measure.py

Starts N demo consoles at once with the launcher's argv and env allowlist, records
each cold start, authenticates to each and GETs every parameter-free API route
(a scripted stand-in for the walkthrough's reads), then samples per-console RSS
(process tree, from /proc), per-instance disk and the launcher RSS (uvicorn), prints
one JSON object and removes everything it started. It never prints a token.
"""

from __future__ import annotations

import http.cookiejar
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

LINE = re.compile(r"Maestro console: http://[^\s/]+:(\d+)/#t=")
HOST = os.environ.get("DEMO_HOST", "demo.localhost")
ROOT = Path(os.environ.get("DEMO_INSTANCE_ROOT", "/run/demo")) / "measure"


def rss_kib(pid: int, *, tree: bool = True) -> int:
    """VmRSS of ``pid`` (plus all its descendants when ``tree``), in KiB."""
    children: dict[int, list[int]] = {}
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            try:
                ppid = int((entry / "stat").read_text().rsplit(")", 1)[1].split()[1])
            except (OSError, IndexError, ValueError):
                continue
            children.setdefault(ppid, []).append(int(entry.name))
    total, stack = 0, [pid]
    while stack:
        current = stack.pop()
        if tree:
            stack.extend(children.get(current, []))
        try:
            status = Path(f"/proc/{current}/status").read_text()
        except OSError:
            continue
        match = re.search(r"VmRSS:\s+(\d+)", status)
        total += int(match.group(1)) if match else 0
    return total


def launcher_pid() -> int:
    """The uvicorn launcher (PID 1 is tini under compose ``init: true``)."""
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            try:
                cmdline = (entry / "cmdline").read_bytes()
            except OSError:
                continue
            if b"demo_launcher.app:create_app" in cmdline:
                return int(entry.name)
    return 1


def du_kib(path: Path) -> int:
    total = 0
    for dirpath, _, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(dirpath, name)).st_blocks * 512
            except OSError:
                pass
    return total // 1024


def exercise(port: int, token: str) -> int:
    """Authenticate like the SPA and GET every parameter-free /api route; returns the count."""
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    base = f"http://127.0.0.1:{port}"
    headers = {"Host": HOST, "Origin": f"https://{HOST}", "Content-Type": "application/json"}
    body = json.dumps({"token": token}).encode()
    auth = opener.open(urllib.request.Request(f"{base}/api/auth", body, headers), timeout=30)
    headers["X-Maestro-Session"] = json.load(auth)["session_secret"]
    spec = json.load(opener.open(urllib.request.Request(f"{base}/api/openapi.json", None, headers)))
    count = 0
    for path, ops in spec.get("paths", {}).items():
        if "get" in ops and "{" not in path and path not in ("/api/events", "/api/openapi.json"):
            try:
                request = urllib.request.Request(f"{base}{path}", None, headers)
                opener.open(request, timeout=30).read()
                count += 1
            except OSError:
                pass
    return count


def main() -> None:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ.get("DEMO_MAX_INSTANCES", "4"))
    idle_exit = str(int(os.environ.get("DEMO_IDLE_MINUTES", "30")) + 5)
    shutil.rmtree(ROOT, ignore_errors=True)
    ROOT.mkdir(mode=0o700, parents=True)
    argv = ["maestro", "--ui", "--demo", "--no-browser", "--no-memory", "--skip-sync"]
    argv += ["--ui-host", "127.0.0.1", "--ui-port", "0", "--ui-public-origin", f"https://{HOST}"]
    argv += ["--ui-idle-exit", idle_exit]
    consoles = []
    began = time.monotonic()
    for i in range(n):
        inst = ROOT / f"i{i}"
        (inst / "home").mkdir(parents=True)
        (inst / "tmp").mkdir()
        token = secrets.token_urlsafe(32)
        env = {k: os.environ[k] for k in ("PATH", "LANG") if k in os.environ}
        env.update(HOME=str(inst / "home"), TMPDIR=str(inst / "tmp"), OPEN_MAESTRO_UI_TOKEN=token)
        log = open(inst / "console.log", "wb")  # noqa: SIM115 - closed below
        proc = subprocess.Popen(
            argv, env=env, cwd=inst, stdout=log, stderr=log, start_new_session=True
        )
        consoles.append({"proc": proc, "dir": inst, "token": token, "log": log, "ready": None})
    deadline = began + 120
    while time.monotonic() < deadline and any(c["ready"] is None for c in consoles):
        for c in consoles:
            if c["ready"] is None:
                match = LINE.search((c["dir"] / "console.log").read_text(errors="replace"))
                if match:
                    c["ready"], c["port"] = time.monotonic() - began, int(match.group(1))
        time.sleep(0.1)
    try:
        routes = [exercise(c["port"], c["token"]) for c in consoles if c["ready"] is not None]
        time.sleep(2)
        result = {
            "consoles": n,
            "ready": sum(c["ready"] is not None for c in consoles),
            "cold_start_s": [round(c["ready"], 2) for c in consoles if c["ready"] is not None],
            "routes_exercised": routes,
            "console_rss_mib": [round(rss_kib(c["proc"].pid) / 1024, 1) for c in consoles],
            "instance_disk_kib": [du_kib(c["dir"]) for c in consoles],
            "launcher_rss_mib": round(rss_kib(launcher_pid(), tree=False) / 1024, 1),
        }
        print(json.dumps(result))
    finally:
        for c in consoles:
            try:
                os.killpg(c["proc"].pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        for c in consoles:
            try:
                c["proc"].wait(10)
            except subprocess.TimeoutExpired:
                os.killpg(c["proc"].pid, signal.SIGKILL)
            c["log"].close()
        shutil.rmtree(ROOT, ignore_errors=True)


if __name__ == "__main__":
    main()
