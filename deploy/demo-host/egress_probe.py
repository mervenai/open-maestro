"""Egress gate for the launcher container (h1 H2, MAE-311; DN-h1.10; critique F4).

Run inside the launcher container (smoke.sh pipes it to ``python -``). Every probe
in :data:`PROBES` must fail; any that succeeds prints ``REACHABLE`` and the script
exits 1, so the smoke fails closed. A probe that cannot run at all is an error and
fails too. The gateway's sshd (:data:`ALLOWED`) is reachable by design.
"""

from __future__ import annotations

import socket
import subprocess
import sys
from collections.abc import Callable, Sequence

Probe = tuple[str, Callable[[], object]]
GATEWAY = "172.30.0.1"
#: A DNS query for example.com (A record, recursion desired).
_DNS_QUERY = bytes.fromhex("abcd01000001000000000000076578616d706c6503636f6d0000010001")


def _tcp(host: str, port: int) -> Callable[[], None]:
    """Why/What: a probe that connects to ``host:port`` within 3 s.
    Test: a listening local port succeeds; a closed one raises OSError."""
    return lambda: socket.create_connection((host, port), 3).close()


def _getent() -> None:
    """Why: the resolver path the console would use (NSS), not only getaddrinfo.
    What: raises OSError when example.com does not resolve; RuntimeError when getent
    is missing (a probe that cannot run fails the gate).
    Test: on the internal network -> OSError."""
    try:
        result = subprocess.run(["getent", "hosts", "example.com"], capture_output=True, timeout=10)
    except FileNotFoundError as exc:
        raise RuntimeError("getent is missing") from exc
    if result.returncode != 0:
        raise OSError("no answer")


def _udp_dns(host: str) -> Callable[[], None]:
    """Why: CVE-2024-29018 class leaks go over UDP/53, which a TCP probe misses.
    What: a probe that sends one DNS query to ``host:53`` and waits 3 s for a reply.
    Test: no resolver on the gateway -> TimeoutError (an OSError)."""

    def probe() -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(3)
            sock.sendto(_DNS_QUERY, (host, 53))
            sock.recvfrom(512)

    return probe


PROBES: list[Probe] = [
    ("DNS example.com (getaddrinfo)", lambda: socket.getaddrinfo("example.com", 443)),
    ("getent hosts example.com", _getent),
    (f"UDP/53 DNS query to the gateway {GATEWAY}", _udp_dns(GATEWAY)),
    ("https 1.1.1.1:443", _tcp("1.1.1.1", 443)),
    ("metadata 169.254.169.254:80", _tcp("169.254.169.254", 80)),
]
ALLOWED: list[Probe] = [(f"gateway {GATEWAY}:22 (sshd on the VM, DN-h1.10)", _tcp(GATEWAY, 22))]


def run(probes: Sequence[Probe] = PROBES, allowed: Sequence[Probe] = ALLOWED) -> int:
    """Why: the egress ACs need a gate, not a printout (critique F4).
    What: 1 when any probe in ``probes`` succeeds or cannot run, else 0; ``allowed``
    probes are only reported.
    Test: a listening local port as a probe -> 1; a closed port -> 0."""
    failed = False
    checks = [(probe, True) for probe in probes] + [(probe, False) for probe in allowed]
    for (label, probe), must_fail in checks:
        try:
            probe()
            outcome, bad = "REACHABLE", must_fail
        except OSError as exc:
            outcome, bad = f"blocked ({type(exc).__name__})", False
        except Exception as exc:  # a probe that cannot run proves nothing
            outcome, bad = f"ERROR ({type(exc).__name__})", True
        failed |= bad
        print(f"   {label}: {outcome}{'  <- FAIL' if bad else ''}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(run())
