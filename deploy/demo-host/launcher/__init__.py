"""Hosted-demo front door (h1 slice H2, MAE-310; docs/build-plan-h1-hosted-demo.md).

A password page in front of one ``maestro --ui --demo`` console per visitor,
routed by the ``__Host-demo_sid`` cookie. Modules: :mod:`.settings` (env and
start-up checks), :mod:`.auth` (scrypt, rate limits, client IP), :mod:`.instances`
(spawn, registry, reaper, caps), :mod:`.proxy` (cookie-routed reverse proxy with
SSE), :mod:`.app` (routes and the uvicorn factory), :mod:`.logs` (secret-free
JSON lines) and ``pages/`` (static HTML, no script).
"""
