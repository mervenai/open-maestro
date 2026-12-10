#!/usr/bin/env bash
# Local smoke of the hosted-demo stack (h1 H2, MAE-310/311; plan §5 step 3).
#
#   smoke.sh [--wheel PATH] [--measure N] [--keep]
#
# Builds the launcher image from a local wheel (default: the newest dist/*.whl;
# it must include the SPA and the h1 console flags), starts Caddy + launcher with
# DEMO_HOST=demo.localhost (the console refuses a single-label host such as
# localhost) and Caddy's internal CA, then checks through Caddy:
#   GET / -> 303 /_demo/; wrong password -> 401; right password -> /_demo/wait ->
#   303 /#t=...; /api/health through the proxy; an SSE stream stays open 25 s with
#   >= 1 heartbeat; the launcher and Caddy logs hold no password, hash, token,
#   session secret or ticket; docker inspect hardening; the egress gate
#   (egress_probe.py: any reachable target fails the smoke).
# Requires Docker Engine >= 26.0 (CVE-2024-29018) and refuses older engines.
# --measure N also runs step 0 (measure.py: N simultaneous consoles, RSS, disk).
# The password, token and session secret are never printed or put in argv.
# Ports 80 and 443 on this machine must be free. --keep leaves the stack running.
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
repo="$(cd "$here/../.." && pwd)"
wheel=""
measure=0
keep=0
while [ $# -gt 0 ]; do
	case "$1" in
	--wheel)
		wheel="$2"
		shift
		;;
	--measure)
		measure="$2"
		shift
		;;
	--keep) keep=1 ;;
	*)
		echo "usage: $(basename "$0") [--wheel PATH] [--measure N] [--keep]" >&2
		exit 2
		;;
	esac
	shift
done

step() { printf '== %s\n' "$*"; }
fail() {
	printf 'FAIL: %s\n' "$*" >&2
	exit 1
}

if [ -z "$wheel" ]; then
	# shellcheck disable=SC2012 # names are ours (dist/open_maestro-*.whl)
	wheel="$(ls -t "$repo"/dist/open_maestro-*.whl 2>/dev/null | head -1 || true)"
fi
[ -f "$wheel" ] || fail "no wheel: run 'npm --prefix ui ci && npm --prefix ui run build && uv build' or pass --wheel"
command -v docker >/dev/null || fail "docker is required"
engine="$(docker version --format '{{.Server.Version}}')" || fail "docker engine not reachable"
[ "${engine%%.*}" -ge 26 ] || fail "Docker Engine $engine < 26.0 (CVE-2024-29018: DNS exfiltration from internal networks)"

work="$(mktemp -d)"
chmod 700 "$work"
wheel_name="$(basename "$wheel")"
compose=(docker compose -p om-demo-smoke --project-directory "$here"
	-f "$here/docker-compose.yml" -f "$here/docker-compose.local.yml" --env-file "$work/.env")
cleanup() {
	rm -f "$here/wheels/$wheel_name"
	if [ "$keep" = 1 ]; then
		echo "stack left running; stop it with: ${compose[*]} down -v && rm -rf $work"
	else
		"${compose[@]}" down -v --remove-orphans >/dev/null 2>&1 || true
		rm -rf "$work"
	fi
}
trap cleanup EXIT

step "environment (DEMO_HOST=demo.localhost, generated password, hash only in a temp .env)"
printf 'DEMO_HOST=demo.localhost\nDEMO_MAX_INSTANCES=4\nDEMO_MAX_PER_IP=1\n' >"$work/.env"
# H3a's script, as on the VM: the QA password only (the first deploy's shape).
DEMO_ROOT="$work" HOME="$work" bash "$here/hcloud/new-password.sh" --qa >/dev/null
tr -d '\n' <"$work/.demo-password-qa" >"$work/password.raw"

step "build the launcher image from $wheel_name"
cp "$wheel" "$here/wheels/"
WHEEL_FILE="$wheel_name"
if command -v sha256sum >/dev/null; then sum=(sha256sum); else sum=(shasum -a 256); fi
WHEEL_SHA256="$("${sum[@]}" "$wheel" | cut -d' ' -f1)"
GIT_SHA="$(git -C "$repo" rev-parse --short HEAD)"
export WHEEL_FILE WHEEL_SHA256 GIT_SHA
"${compose[@]}" build --quiet launcher

step "validate the Caddyfile in the caddy image"
caddy_image="$("${compose[@]}" config --images | grep '^caddy')"
docker run --rm -e DEMO_HOST=demo.localhost -e DEMO_TLS_MODE=internal \
	-v "$here/Caddyfile:/etc/caddy/Caddyfile:ro" "$caddy_image" \
	caddy validate --adapter caddyfile --config /etc/caddy/Caddyfile >/dev/null 2>&1 ||
	fail "caddy validate"

step "start the stack"
"${compose[@]}" up -d --quiet-pull
base="https://demo.localhost"
c=(curl -ks --max-time 30 --resolve demo.localhost:443:127.0.0.1 -b "$work/jar" -c "$work/jar")
for _ in $(seq 1 90); do
	"${c[@]}" -o /dev/null -f "$base/_demo/healthz" && break
	sleep 2
done
"${c[@]}" -o /dev/null -f "$base/_demo/healthz" || fail "launcher not healthy through Caddy"

step "GET / without a sid -> 303 /_demo/"
got="$("${c[@]}" -o /dev/null -w '%{http_code} %{redirect_url}' "$base/")"
[ "$got" = "303 $base/_demo/" ] || fail "got '$got'"

step "headers: HSTS, no Server, CSP on /_demo/"
"${c[@]}" -D "$work/h" -o /dev/null "$base/_demo/"
grep -qi '^strict-transport-security: max-age=31536000' "$work/h" || fail "no HSTS"
grep -qi '^server:' "$work/h" && fail "Server header present"
grep -qi "^content-security-policy: default-src 'self'" "$work/h" || fail "no CSP"

step "POST without Origin -> 403; wrong password -> 401"
got="$("${c[@]}" -o /dev/null -w '%{http_code}' --data-urlencode "password=x" "$base/_demo/start")"
[ "$got" = 403 ] || fail "no-Origin got $got"
got="$("${c[@]}" -o /dev/null -w '%{http_code}' -H "Origin: $base" \
	--data-urlencode "password=not-the-password" "$base/_demo/start")"
[ "$got" = 401 ] || fail "wrong password got $got"

step "right password -> 303 /_demo/wait -> 303 /#t=<token> (not printed)"
t0=$(date +%s)
got="$("${c[@]}" -o /dev/null -w '%{http_code} %{redirect_url}' -H "Origin: $base" \
	--data-urlencode "password@$work/password.raw" "$base/_demo/start")"
[ "$got" = "303 $base/_demo/wait" ] || fail "start got '${got%%#*}'"
loc=""
for _ in $(seq 1 60); do
	loc="$("${c[@]}" -o /dev/null -w '%{http_code} %{redirect_url}' "$base/_demo/wait")"
	case "$loc" in
	"303 $base/#t="*) break ;;
	"200 "*) sleep 1 ;;
	*) fail "wait got '${loc%%#*}'" ;;
	esac
done
case "$loc" in "303 $base/#t="*) ;; *) fail "console not ready in 60 s" ;; esac
echo "   console ready in $(($(date +%s) - t0)) s"
printf '%s' "${loc#*#t=}" >"$work/token"

step "GET /api/health through Caddy and the launcher"
"${c[@]}" -f "$base/api/health" | python3 -c 'import json,sys; d=json.load(sys.stdin); assert d["status"]=="ok"; print("   version", d["version"])'

step "token -> session secret -> SSE ticket (all kept in files)"
python3 -c 'import json,sys; print(json.dumps({"token": open(sys.argv[1]).read()}))' "$work/token" >"$work/auth.json"
"${c[@]}" -f -H "Origin: $base" -H 'Content-Type: application/json' --data-binary "@$work/auth.json" \
	"$base/api/auth" | python3 -c 'import json,sys; print("X-Maestro-Session: " + json.load(sys.stdin)["session_secret"])' >"$work/session.hdr"
"${c[@]}" -f -H "Origin: $base" -H "@$work/session.hdr" --data-binary '' "$base/api/events/ticket" |
	python3 -c 'import json,sys; print("url = \"https://demo.localhost/api/events?ticket=" + json.load(sys.stdin)["ticket"] + "\"")' >"$work/sse.cfg"

step "SSE stays open 25 s through both proxies with >= 1 heartbeat"
set +e
"${c[@]}" -N --max-time 25 -K "$work/sse.cfg" -o "$work/sse.out"
rc=$?
set -e
[ "$rc" = 28 ] || fail "stream ended early (curl exit $rc)"
beats="$(grep -c '^:' "$work/sse.out" || true)"
[ "$beats" -ge 1 ] || fail "no heartbeat in 25 s"
echo "   open 25 s, $beats heartbeat comment(s)"

if [ "$measure" -gt 0 ]; then
	step "step 0: $measure simultaneous consoles inside the image"
	"${compose[@]}" exec -T launcher python - "$measure" <"$here/measure.py" | tee "$work/measure.json"
	cid="$("${compose[@]}" ps -q launcher)"
	docker stats --no-stream --format '   docker stats: {{.Name}} mem {{.MemUsage}} pids {{.PIDs}}' "$cid"
fi

step "docker inspect hardening"
for svc in launcher caddy; do
	cid="$("${compose[@]}" ps -q "$svc")"
	docker inspect "$cid" --format \
		"   $svc: user={{.Config.User}} capdrop={{.HostConfig.CapDrop}} capadd={{.HostConfig.CapAdd}} secopt={{.HostConfig.SecurityOpt}} ro={{.HostConfig.ReadonlyRootfs}} restart={{.HostConfig.RestartPolicy.Name}} mem={{.HostConfig.Memory}} pids={{.HostConfig.PidsLimit}}"
done
cid="$("${compose[@]}" ps -q launcher)"
docker inspect "$cid" --format '{{json .HostConfig.CapDrop}} {{.HostConfig.ReadonlyRootfs}} {{json .HostConfig.SecurityOpt}} {{.HostConfig.RestartPolicy.Name}}' |
	grep -q '\["ALL"\] true \["no-new-privileges:true"\] unless-stopped' || fail "launcher hardening"
docker image inspect "open-maestro-demo-launcher:$GIT_SHA" --format \
	'   labels: revision={{index .Config.Labels "org.opencontainers.image.revision"}} wheel.sha256={{index .Config.Labels "org.openmaestro.wheel.sha256"}}'

step "egress gate from the launcher container (any reachable target fails)"
"${compose[@]}" exec -T launcher python - <"$here/egress_probe.py" || fail "egress gate"

step "restart both services (fixed addresses survive any start order, critique F2)"
"${compose[@]}" restart >/dev/null
for _ in $(seq 1 60); do
	"${c[@]}" -o /dev/null -f "$base/_demo/healthz" && break
	sleep 2
done
"${c[@]}" -o /dev/null -f "$base/_demo/healthz" || fail "not healthy after restart"

step "logs hold no secret (launcher and Caddy)"
"${compose[@]}" logs --no-color >"$work/logs.txt" 2>&1
grep -h '^DEMO_QA_PASSWORD_HASH=' "$work/.env" | cut -d= -f2- >"$work/hash"
tr -d '\n' <"$work/session.hdr" | sed 's/^X-Maestro-Session: //' >"$work/secret"
python3 - "$work" <<'PY'
import sys
from pathlib import Path
work = Path(sys.argv[1])
logs = (work / "logs.txt").read_text(errors="replace")
needles = {
    "password": (work / "password.raw").read_text(),
    "password hash": (work / "hash").read_text().strip(),
    "launch token": (work / "token").read_text(),
    "session secret": (work / "secret").read_text(),
    "ticket=": "ticket=",
    "#t=": "#t=",
}
bad = [label for label, value in needles.items() if value and value in logs]
for label in needles:
    print(f"   {label}: {'FOUND' if label in bad else '0'}")
sys.exit(1 if bad else 0)
PY
grep -h '"event":"ready"' "$work/logs.txt" | tail -1 | sed 's/^/   /'

step "PASS"
