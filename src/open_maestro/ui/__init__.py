"""Local Operator Console (``maestro --ui``; design §7).

The FastAPI app lives in :mod:`open_maestro.ui.app` and needs the optional
``[ui]`` extra. This package marker imports nothing from FastAPI, uvicorn or
sse-starlette, so pure-Python helpers in this package load without the extra.
"""
