"""Launcher configuration from the environment, and the start-up refusals (DN-h1.7/8).

The launcher refuses to start (``ConfigError``, a ``SystemExit`` so uvicorn's
factory exits non-zero) when ``DEMO_HOST`` or ``DEMO_TRUSTED_PROXY`` is missing
or malformed, when neither ``DEMO_PASSWORD_HASH`` nor ``DEMO_QA_PASSWORD_HASH`` is
set (the first deploy sets only the QA one), when a hash is not a valid scrypt string, when
``DEMO_MAX_PER_IP`` is above 2, or when the installed ``maestro --help`` does
not list ``--ui-public-origin`` and ``--ui-idle-exit`` (the functional gate on
the h1 console flags; there is deliberately no version check, DN-h1.12).
"""

from __future__ import annotations

import ipaddress
import os
import shlex
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from open_maestro.ui.launch import parse_public_origin

from .auth import InvalidHashError, ScryptHash

#: Console flags the launcher passes and therefore requires (DN-h1.2, DN-h1.4).
REQUIRED_CONSOLE_FLAGS = ("--ui-public-origin", "--ui-idle-exit")
#: Hard ceiling on ``DEMO_MAX_PER_IP`` (DN-h1.8).
MAX_PER_IP_CEILING = 2
#: The console exits by itself this many minutes after the launcher's idle limit,
#: so the launcher's reaper is the normal path and the console the backstop (DN-h1.4).
CONSOLE_IDLE_MARGIN_MINUTES = 5


class ConfigError(SystemExit):
    """Why: a misconfigured front door must not start at all (fail closed).
    What: SystemExit carrying a one-line reason that never includes a secret value.
    Test: Settings.from_env({}) raises it mentioning DEMO_HOST.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(f"demo launcher: refusing to start: {reason}")


@dataclass(frozen=True)
class Settings:
    """Everything the launcher needs, injected into :func:`app.create_app`.

    Why: one immutable object makes the app testable with a fake console and clock.
    What: env values plus timing knobs that tests shorten (kill grace, reap interval).
    Test: Settings.from_env(minimal env) has the documented defaults.
    """

    host: str
    password_hashes: tuple[ScryptHash, ...]
    trusted_proxy: ipaddress.IPv4Address | ipaddress.IPv6Address
    qa_password: bool = False
    instance_root: Path = Path("/run/demo")
    console_cmd: tuple[str, ...] = ("maestro",)
    max_instances: int = 4
    max_per_ip: int = 1
    idle_minutes: int = 30
    max_minutes: int = 90
    spawn_timeout: float = 30.0
    #: Bytes one instance directory may hold (critique F6); the reaper stops it above.
    instance_max_bytes: int = 12 << 20
    kill_grace: float = 10.0
    #: Short, because the reaper also ends unredeemed tokens (critique F5).
    reap_interval: float = 10.0

    @property
    def origin(self) -> str:
        """Why: the one Origin every ``POST /_demo/*`` must carry and the console accepts.
        What: ``https://<host>``. Test: host "demo.test" -> "https://demo.test"."""
        return f"https://{self.host}"

    @property
    def console_idle_exit(self) -> int:
        """Why/What: the console's ``--ui-idle-exit`` minutes (DN-h1.4).
        Test: idle_minutes 30 -> 35."""
        return self.idle_minutes + CONSOLE_IDLE_MARGIN_MINUTES

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        """Why: the container is configured only through named ``DEMO_*`` variables.
        What: parses ``DEMO_*`` variables, applying defaults and every refusal rule
        except the console check (:func:`check_console`).
        Test: DEMO_MAX_PER_IP=3 raises ConfigError; a bad hash raises ConfigError.
        """
        env = os.environ if env is None else env
        host = env.get("DEMO_HOST", "").strip().lower()
        try:  # the console's own rule (h1 H1): a DNS name of two or more labels
            valid = ":" not in host and parse_public_origin(f"https://{host}") == f"https://{host}"
        except ValueError:
            valid = False
        if not valid:
            raise ConfigError(
                "DEMO_HOST must be a bare DNS name of two or more labels, such as "
                "demo.example.com (the console refuses localhost and IP literals)"
            )
        hashes = {}
        for name in ("DEMO_PASSWORD_HASH", "DEMO_QA_PASSWORD_HASH"):
            value = env.get(name, "").strip()
            if value:
                try:
                    hashes[name] = ScryptHash.parse(value)
                except InvalidHashError as exc:
                    raise ConfigError(f"{name} is not a valid scrypt hash: {exc}") from None
        if not hashes:
            raise ConfigError(
                "set DEMO_PASSWORD_HASH or DEMO_QA_PASSWORD_HASH (run hcloud/new-password.sh)"
            )
        proxy = env.get("DEMO_TRUSTED_PROXY", "").strip()
        try:
            trusted_proxy = ipaddress.ip_address(proxy)
        except ValueError:
            raise ConfigError("DEMO_TRUSTED_PROXY must be Caddy's fixed IP address") from None
        settings = cls(
            host=host,
            password_hashes=tuple(hashes.values()),
            trusted_proxy=trusted_proxy,
            qa_password="DEMO_QA_PASSWORD_HASH" in hashes,
            instance_root=Path(env.get("DEMO_INSTANCE_ROOT", "/run/demo")),
            console_cmd=tuple(shlex.split(env.get("DEMO_CONSOLE_CMD", "maestro"))),
            max_instances=_int(env, "DEMO_MAX_INSTANCES", 4, low=1, high=32),
            max_per_ip=_int(env, "DEMO_MAX_PER_IP", 1, low=1, high=MAX_PER_IP_CEILING),
            idle_minutes=_int(env, "DEMO_IDLE_MINUTES", 30, low=1, high=24 * 60),
            max_minutes=_int(env, "DEMO_MAX_MINUTES", 90, low=1, high=24 * 60),
            spawn_timeout=float(_int(env, "DEMO_SPAWN_TIMEOUT", 30, low=5, high=300)),
            instance_max_bytes=_int(env, "DEMO_INSTANCE_MAX_MB", 12, low=4, high=1024) << 20,
        )
        if not settings.console_cmd:
            raise ConfigError("DEMO_CONSOLE_CMD is empty")
        return settings


def _int(env: Mapping[str, str], name: str, default: int, *, low: int, high: int) -> int:
    """Why/What: one bounded integer env variable, ``default`` when unset.
    Test: "3" with high=2 raises ConfigError; "" -> default."""
    raw = env.get(name, "").strip()
    if not raw:
        return default
    if not raw.isdigit() or not low <= int(raw) <= high:
        raise ConfigError(f"{name} must be an integer in [{low}, {high}]")
    return int(raw)


def check_console(console_cmd: tuple[str, ...], timeout: float = 60.0) -> None:
    """Why: proxying to a console without the h1 flags would expose a console that
    rejects the public Host (or, worse, one that never idles out) (DN-h1.7).
    What: runs ``<console_cmd> --help`` with a minimal env and raises
    :class:`ConfigError` unless every :data:`REQUIRED_CONSOLE_FLAGS` entry is listed.
    Test: a fake console whose help lacks --ui-public-origin -> ConfigError.
    """
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "C.UTF-8"}
    try:
        result = subprocess.run(
            [*console_cmd, "--help"],
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ConfigError(f"cannot run '{console_cmd[0]} --help': {type(exc).__name__}") from None
    missing = [flag for flag in REQUIRED_CONSOLE_FLAGS if flag not in result.stdout]
    if missing:
        raise ConfigError(
            f"the installed console lacks {', '.join(missing)}; install an open-maestro "
            "wheel that includes h1 slice H1"
        )
