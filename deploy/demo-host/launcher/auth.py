"""Password check, rate limits and client identity for the front door (DN-h1.8).

- The launcher only ever holds scrypt hashes (``DEMO_PASSWORD_HASH`` and the
  optional ``DEMO_QA_PASSWORD_HASH``), never a password. Comparison is
  ``hmac.compare_digest`` over **bytes** (the ``str`` form raises ``TypeError``
  on non-ASCII input, which would turn a wrong password into a 500).
- Limits are sliding windows in an LRU map capped at 10,000 keys, so a flood of
  distinct keys costs bounded memory and evicts the stalest entries.
- The client IP comes from Caddy's ``X-Forwarded-For`` **only** when the TCP
  peer is Caddy's fixed address; IPv6 clients are keyed by their /64.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import time
from collections import OrderedDict, deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass

#: Prefix of the only hash format the launcher accepts.
SCRYPT_PREFIX = "scrypt"
#: Longest password the launcher will hash; anything longer is simply wrong.
MAX_PASSWORD_CHARS = 256
#: Bounds on operator-supplied scrypt parameters (memory = 128 * n * r bytes).
_MIN_N, _MAX_N, _MAX_R, _MAX_P = 2**14, 2**17, 16, 4
_MIN_SALT_BYTES, _MIN_DIGEST_BYTES, _MAX_DIGEST_BYTES = 16, 32, 64
#: Size cap of every rate-limit map (plan §8 row 7). Sound only because the service
#: is IPv4-only (DN-h1.10): evicting needs 10,000 addresses. If IPv6 is ever opened,
#: key it by /48, not /64 (critique F8).
MAX_LIMITER_KEYS = 10_000

Clock = Callable[[], float]


class InvalidHashError(ValueError):
    """Why: a malformed ``DEMO_PASSWORD_HASH`` must stop the launcher, not lock everyone out.
    What: raised by :meth:`ScryptHash.parse` with a message that never echoes the value.
    Test: ScryptHash.parse("plain") raises it.
    """


@dataclass(frozen=True)
class ScryptHash:
    """One stored password: ``scrypt:<n>:<r>:<p>:<salt hex>:<digest hex>``.

    Why: the shape ``new-password.sh`` writes; no ``$`` so compose never interpolates it.
    What: parsed scrypt parameters, salt and expected digest.
    Test: parse(make_hash("pw")).matches(b"pw") is True; b"other" is False.
    """

    n: int
    r: int
    p: int
    salt: bytes
    digest: bytes

    @classmethod
    def parse(cls, value: str) -> ScryptHash:
        """Why: validate the operator's hash once at start-up (DN-h1.8 refusal rule).
        What: returns the parsed hash or raises :class:`InvalidHashError`.
        Test: a wrong prefix, a non-power-of-two n or a short salt each raise.
        """
        parts = value.strip().split(":")
        if len(parts) != 6 or parts[0] != SCRYPT_PREFIX:
            raise InvalidHashError("expected scrypt:<n>:<r>:<p>:<salt hex>:<hash hex>")
        try:
            n, r, p = (int(x) for x in parts[1:4])
            salt, digest = bytes.fromhex(parts[4]), bytes.fromhex(parts[5])
        except ValueError as exc:
            raise InvalidHashError("scrypt parameters must be integers and hex") from exc
        if not (_MIN_N <= n <= _MAX_N and n & (n - 1) == 0):
            raise InvalidHashError(f"scrypt n must be a power of two in [{_MIN_N}, {_MAX_N}]")
        if not (1 <= r <= _MAX_R and 1 <= p <= _MAX_P):
            raise InvalidHashError("scrypt r or p out of range")
        if len(salt) < _MIN_SALT_BYTES:
            raise InvalidHashError(f"salt must be at least {_MIN_SALT_BYTES} bytes")
        if not _MIN_DIGEST_BYTES <= len(digest) <= _MAX_DIGEST_BYTES:
            raise InvalidHashError("digest must be 32 to 64 bytes")
        return cls(n=n, r=r, p=p, salt=salt, digest=digest)

    def matches(self, candidate: bytes) -> bool:
        """Why: constant-time verification over bytes (DN-h1.8).
        What: scrypt(candidate) compared to the stored digest with hmac.compare_digest.
        Test: the right bytes -> True; any other bytes -> False.
        """
        derived = hashlib.scrypt(
            candidate,
            salt=self.salt,
            n=self.n,
            r=self.r,
            p=self.p,
            dklen=len(self.digest),
            maxmem=2 * 128 * self.n * self.r + (1 << 20),
        )
        return hmac.compare_digest(derived, self.digest)


def verify_password(password: str, hashes: Iterable[ScryptHash]) -> bool:
    """Why: the single password check behind ``POST /_demo/start``.
    What: True when ``password`` matches any stored hash. Empty or over-long
    input is False without hashing; every hash is tried so the work does not
    depend on which one matched. Non-ASCII input is encoded to UTF-8 bytes.
    Test: right -> True; wrong, "", 257 chars, "pässwörd" -> False (no exception).
    """
    if not password or len(password) > MAX_PASSWORD_CHARS:
        return False
    candidate = password.encode("utf-8", "replace")
    matched = False
    for stored in hashes:
        matched |= stored.matches(candidate)
    return matched


class SlidingWindow:
    """Per-key sliding-window counter with a bounded key map.

    Why: per-IP and global limits without a lockout (DN-h1.8, critique 4): a refused
    request is not recorded, so the window always drains.
    What: ``allow`` checks, ``record`` counts, ``hit`` does both. Keys are kept in
    least-recently-recorded order and the oldest is evicted above ``max_keys``.
    Test: limit=5 -> five hits pass, the sixth fails, and passes again after the window.
    """

    def __init__(
        self,
        limit: int,
        window: float = 60.0,
        *,
        clock: Clock = time.monotonic,
        max_keys: int = MAX_LIMITER_KEYS,
    ) -> None:
        self.limit, self.window, self.max_keys = limit, window, max_keys
        self._clock = clock
        self._hits: OrderedDict[str, deque[float]] = OrderedDict()

    def __len__(self) -> int:
        return len(self._hits)

    def _live(self, key: str, now: float) -> deque[float]:
        hits = self._hits.get(key)
        if hits is None:
            return deque()
        while hits and hits[0] <= now - self.window:
            hits.popleft()
        return hits

    def allow(self, key: str) -> bool:
        """Why: check a limit without spending it. What: True below the limit.
        Test: a fresh key is allowed."""
        return len(self._live(key, self._clock())) < self.limit

    def record(self, key: str) -> None:
        """Why: count one evaluated attempt. What: appends now, evicts the stalest keys.
        Test: max_keys=2 and three keys -> the first key is gone."""
        now = self._clock()
        hits = self._live(key, now)
        hits.append(now)
        self._hits[key] = hits
        self._hits.move_to_end(key)
        while len(self._hits) > self.max_keys:
            self._hits.popitem(last=False)
        while self._hits:
            oldest = next(iter(self._hits.values()))
            if oldest and oldest[-1] > now - self.window:
                break
            self._hits.popitem(last=False)

    def hit(self, key: str) -> bool:
        """Why: the common check-then-count. What: records and returns True when allowed.
        Test: see the class docstring."""
        if not self.allow(key):
            return False
        self.record(key)
        return True


def parse_ip(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """Why: peer and header addresses must compare as addresses, not strings.
    What: the parsed address, or None when ``value`` is not an IP literal.
    Test: "10.0.0.1" parses; "::ffff:10.0.0.1" parses; "x" -> None.
    """
    try:
        return ipaddress.ip_address(value.strip())
    except ValueError:
        return None


def ip_key(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> str:
    """Why: one IPv6 subscriber controls a whole /64, so keying by address is useless.
    What: the IPv4 address (IPv4-mapped IPv6 unwrapped) or the IPv6 /64 network.
    Test: 2001:db8::1 and 2001:db8::2 give the same key; 2001:db8:0:1:: differs.
    """
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None:
            return str(address.ipv4_mapped)
        return str(ipaddress.ip_network(f"{address}/64", strict=False))
    return str(address)


def client_key(
    peer: str | None,
    forwarded_for: str | None,
    trusted_proxy: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> str | None:
    """Why: rate limits need the real client, and only Caddy may tell us who it is.
    What: the :func:`ip_key` of the last ``X-Forwarded-For`` entry when the TCP
    peer is ``trusted_proxy``; None (the caller answers 403) for any other peer
    or a missing or malformed header. Caddy replaces a client-sent header (no
    ``trusted_proxies`` configured), so the last entry is the real peer.
    Test: peer == proxy and XFF "1.2.3.4" -> "1.2.3.4"; any other peer -> None.
    """
    peer_ip = parse_ip(peer or "")
    if peer_ip is None or peer_ip != trusted_proxy or not forwarded_for:
        return None
    client = parse_ip(forwarded_for.split(",")[-1])
    return ip_key(client) if client is not None else None
