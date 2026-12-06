"""Shared console sign-in for the tests (MAE-179). Not collected (no ``test_`` prefix).

``POST /api/auth`` answers 200 ``{"session_secret"}`` besides the cookie, and
every ``/api/*`` call must send that secret as ``X-Maestro-Session``; this
helper does both for an ``httpx`` client so the tests keep one line per sign-in.
"""

from __future__ import annotations

import httpx


async def sign_in(client: httpx.AsyncClient, token: str) -> str:
    """Why: one place for the token exchange the console tests repeat (MAE-179).
    What: posts ``token`` to ``/api/auth``, asserts 200, stores the returned
    secret as the client's default ``X-Maestro-Session`` header, returns it.
    Test: after it, ``GET /api/project`` on the same client answers 200.
    """
    from open_maestro.ui.auth import SESSION_HEADER

    resp = await client.post("/api/auth", json={"token": token})
    assert resp.status_code == 200, resp.text
    secret = str(resp.json()["session_secret"])
    client.headers[SESSION_HEADER] = secret
    return secret
