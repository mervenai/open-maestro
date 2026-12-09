# Hosted demo launcher image (h1 H2, MAE-311; docs/build-plan-h1-hosted-demo.md DN-h1.6/10/12).
#
# One container runs the front-door launcher and N `maestro --ui --demo` consoles.
# Build context: deploy/demo-host/. The open-maestro wheel comes from either
#   - a file in ./wheels/ (WHEEL_FILE=<name>; deploy.sh puts the CI `wheel` artifact
#     there, smoke.sh a local dist/*.whl), or
#   - a URL (WHEEL_URL=https://...; the file name is taken from the URL),
# and its sha256 must equal WHEEL_SHA256 or the build fails.
# Dependencies are pinned with hashes (requirements.txt from `uv export --frozen
# --extra ui --no-emit-project`); the wheel itself is installed with --no-deps.
# No Node, no claude CLI; the image runs as the non-root `demo` user.

ARG PYTHON_IMAGE=python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
FROM ${PYTHON_IMAGE}

ARG WHEEL_FILE=""
ARG WHEEL_URL=""
ARG WHEEL_SHA256
ARG GIT_SHA=unknown

LABEL org.opencontainers.image.title="open-maestro hosted demo launcher" \
      org.opencontainers.image.revision="${GIT_SHA}" \
      org.openmaestro.wheel.sha256="${WHEEL_SHA256}"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DEMO_INSTANCE_ROOT=/run/demo

# git: the demo fixture is a git repository; nothing else is added.
RUN apt-get update \
 && apt-get install -y --no-install-recommends git \
 && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /tmp/requirements.txt
RUN pip install --require-hashes --no-deps -r /tmp/requirements.txt && rm /tmp/requirements.txt

COPY wheels/ /tmp/wheels/
RUN set -eu; \
    test -n "${WHEEL_SHA256}" || { echo "WHEEL_SHA256 is required" >&2; exit 1; }; \
    if [ -n "${WHEEL_URL}" ]; then \
        WHEEL_FILE="$(basename "${WHEEL_URL%%\?*}")"; \
        python -c 'import sys, urllib.request; urllib.request.urlretrieve(sys.argv[1], sys.argv[2])' \
            "${WHEEL_URL}" "/tmp/wheels/${WHEEL_FILE}"; \
    fi; \
    test -n "${WHEEL_FILE}" || { echo "set WHEEL_FILE or WHEEL_URL" >&2; exit 1; }; \
    echo "${WHEEL_SHA256}  /tmp/wheels/${WHEEL_FILE}" | sha256sum -c -; \
    pip install --no-deps "/tmp/wheels/${WHEEL_FILE}"; \
    rm -rf /tmp/wheels; \
    python -c "import fastapi, uvicorn, httpx, sse_starlette, open_maestro.ui.app"; \
    maestro --help | grep -q -- --ui-public-origin \
        || { echo "this wheel lacks --ui-public-origin (h1 H1)" >&2; exit 1; }; \
    if command -v node || command -v claude; then echo "node/claude must not be here" >&2; exit 1; fi

RUN groupadd --system --gid 10001 demo \
 && useradd --system --uid 10001 --gid 10001 --create-home --home-dir /home/demo \
        --shell /usr/sbin/nologin demo \
 && install -d -o demo -g demo -m 0700 /run/demo

COPY launcher/ /opt/demo/demo_launcher/
WORKDIR /opt/demo
USER demo
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/_demo/healthz', timeout=4)"]

CMD ["uvicorn", "--factory", "demo_launcher.app:create_app", "--host", "0.0.0.0", "--port", "8080", "--no-access-log", "--no-server-header", "--no-proxy-headers", "--log-level", "warning", "--timeout-graceful-shutdown", "5"]
