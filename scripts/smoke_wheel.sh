#!/usr/bin/env bash
# Install a built wheel into clean venvs and smoke-test it (MAE-131, build plan X-5, X-6).
# Used by the CI `package` job after scripts/check_wheel.py; runs the same way locally:
#
#   scripts/smoke_wheel.sh dist/open_maestro-*.whl
#
# 1. Bare install (no extras): `maestro --help`, `--version`, `--list-runtimes` exit 0;
#    `maestro --ui --no-browser` exits 1 with the `pip install 'open-maestro[ui]'` hint;
#    the `[ui]` dependencies are absent (`import fastapi` fails; `open_maestro.ui.app`
#    itself imports FastAPI lazily, so importing it proves nothing).
# 2. `[ui]` install: `ensure_ui_extra()` passes; `maestro --ui --demo --no-browser
#    --ui-port 0` prints its URL, GET /api/health answers 200 within 10 s, and SIGINT
#    stops it with exit 0.
# Needs uv and curl. Python defaults to 3.12 (override with SMOKE_PYTHON).
set -euo pipefail

wheel="${1:?usage: smoke_wheel.sh <wheel>}"
wheel="$(cd "$(dirname "$wheel")" && pwd)/$(basename "$wheel")"
python="${SMOKE_PYTHON:-3.12}"
work="$(mktemp -d)"
cleanup() {
  if [[ -n "${console_pid:-}" ]] && kill -0 "$console_pid" 2>/dev/null; then kill -9 "$console_pid" || true; fi
  rm -rf "$work"
}
trap cleanup EXIT
# Run from an empty directory so nothing resolves against the source tree.
cd "$work"

echo "== bare install (no extras)"
uv venv --quiet --python "$python" "$work/bare"
uv pip install --quiet --python "$work/bare/bin/python" "$wheel"
"$work/bare/bin/maestro" --help >/dev/null
"$work/bare/bin/maestro" --version
"$work/bare/bin/maestro" --list-runtimes >/dev/null
set +e
hint="$("$work/bare/bin/maestro" --ui --no-browser 2>&1)"
code=$?
set -e
echo "maestro --ui --no-browser -> exit $code: $hint"
test "$code" -eq 1
grep -qF "pip install 'open-maestro[ui]'" <<<"$hint"
if "$work/bare/bin/python" -c "import fastapi" 2>/dev/null; then
  echo "fastapi is installed without the [ui] extra (a core dependency pulls it in)" >&2
  exit 1
fi

echo "== [ui] install"
uv venv --quiet --python "$python" "$work/ui"
uv pip install --quiet --python "$work/ui/bin/python" "${wheel}[ui]"
"$work/ui/bin/python" -c "from open_maestro.ui.launch import ensure_ui_extra; ensure_ui_extra()"
"$work/ui/bin/maestro" --ui --demo --no-browser --ui-port 0 2>"$work/console.err" &
console_pid=$!
deadline=$((SECONDS + 10))
url=""
status=""
while ((SECONDS < deadline)); do
  if [[ -z "$url" ]]; then
    url="$(grep -oE 'http://127\.0\.0\.1:[0-9]+' "$work/console.err" | head -1 || true)"
  fi
  if [[ -n "$url" ]]; then
    status="$(curl -s -o /dev/null -w '%{http_code}' "$url/api/health" || true)"
    [[ "$status" == "200" ]] && break
  fi
  sleep 0.2
done
cat "$work/console.err"
if [[ "$status" != "200" ]]; then
  echo "console health not 200 within 10 s (url=${url:-none}, status=${status:-none})" >&2
  exit 1
fi
echo "GET $url/api/health -> 200"
kill -INT "$console_pid"
stop_deadline=$((SECONDS + 20))
while kill -0 "$console_pid" 2>/dev/null && ((SECONDS < stop_deadline)); do sleep 0.2; done
if kill -0 "$console_pid" 2>/dev/null; then
  echo "console still running 20 s after SIGINT" >&2
  exit 1 # the EXIT trap kills it
fi
set +e
wait "$console_pid"
code=$?
set -e
echo "SIGINT -> exit $code"
test "$code" -eq 0
console_pid=""
echo "smoke_wheel: ok"
