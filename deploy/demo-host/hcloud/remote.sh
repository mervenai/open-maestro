#!/usr/bin/env bash
# Host side of deploy.sh, remote-status.sh and rotate-password.sh (h1 H3b, MAE-312).
#
#   ssh demo@<host> bash -s -- <command> [args] < remote.sh
#
#   preflight            user, $DEMO_ROOT, python3, Docker >= 26.0, public IPv4, ports 80/443
#   stage RUN_ID SHA     verify dist.new/ (wheel + SHA256SUMS), rotate dist -> dist.prev
#                        (only for a new wheel), write dist/release.env, copy the wheel
#                        into wheels/ (the Dockerfile's build input)
#   env-init DEMO_HOST   add missing .env settings; first run only: new-password.sh --qa
#   up | stop | report | status [N] | prev-sha | rollback | rotate
#
# Streamed over stdin, so the operator's checked-out copy is what runs. Never prints a
# value from .env, a password or a hash: key names, paths and states only. Everything
# is a function and `main "$@"` is the last line, so bash has read the whole script
# before anything runs; children get </dev/null so none can consume it.
set +x
set -euo pipefail

ROOT="${DEMO_ROOT:-/opt/maestro-demo}"
PROJECT=open-maestro-demo # `name:` in docker-compose.yml (H2)
IMAGE=open-maestro-demo-launcher
# Dropped from every log tail, whatever the launcher and Caddy already filter.
SECRET_LINES='om_session|ticket=|#t=|X-Maestro-Session|demo_sid'

die() {
  printf 'remote: %s\n' "$*" >&2
  exit 1
}

# Every compose command needs both files: .env (0600: DEMO_HOST, the hash) and the
# release's build inputs (WHEEL_FILE, WHEEL_SHA256, GIT_SHA), which also name the image.
dc() { docker compose --env-file .env --env-file dist/release.env "$@" </dev/null; }

sha256() { if command -v sha256sum >/dev/null; then sha256sum "$@"; else shasum -a 256 "$@"; fi; }
release_value() { sed -n "s/^$2=//p" "$1/release.env"; } # <dir> <key>

preflight() {
  local user version major ipv4 overlap ports=free
  user="$(id -un)"
  [[ "$user" == demo ]] || die "logged in as $user, expected demo"
  [[ -d "$ROOT" && -w "$ROOT" ]] || die "$ROOT is missing or not writable"
  command -v python3 >/dev/null || die "python3 is missing (new-password.sh needs it)"
  command -v rsync >/dev/null || die "rsync is missing (deploy.sh copies the stack with it)"
  version="$(docker version --format '{{.Server.Version}}' </dev/null)" || die "docker engine not reachable"
  major="${version%%.*}"
  if ! [[ "$major" =~ ^[0-9]+$ ]] || ((major < 26)); then
    die "Docker Engine $version < 26.0 (CVE-2024-29018: DNS exfiltration from internal networks)"
  fi
  ipv4="$(curl -fsS --max-time 10 https://api.ipify.org </dev/null || hostname -I | awk '{print $1}')"
  if [[ -n "$(docker ps -q --filter "label=com.docker.compose.project=$PROJECT" \
    --filter label=com.docker.compose.service=caddy </dev/null)" ]]; then
    ports=stack # our own Caddy holds 80/443: this run is an upgrade
  elif [[ -n "$(ss -Htln '( sport = :80 or sport = :443 )' </dev/null)" ]]; then
    die "ports 80/443 are held by something other than $PROJECT (ss -Htln)"
  fi
  # H2's `demo` network is 172.30.0.0/24; a shared host may already have a network
  # there (mervenops keeps a leftover `coolify` network), which would fail `up` halfway.
  overlap="$(docker network ls -q </dev/null |
    xargs docker network inspect --format '{{.Name}} {{range .IPAM.Config}}{{.Subnet}} {{end}}' |
    python3 -c 'import ipaddress, sys
demo = ipaddress.ip_network("172.30.0.0/24")
for line in sys.stdin:
    name, *subnets = line.split() or [""]
    nets = [ipaddress.ip_network(s, strict=False) for s in subnets]
    if name != "'"$PROJECT"'_demo" and any(n.version == 4 and n.overlaps(demo) for n in nets):
        print(name)')"
  [[ -z "$overlap" ]] || die "Docker network(s) $(echo "$overlap" | tr '\n' ' ')overlap 172.30.0.0/24 (the demo network)"
  printf 'docker=%s\nipv4=%s\nports=%s\n' "$version" "$ipv4" "$ports"
}

# Copy the current release's wheel into the build context and fix modes: Caddy runs as
# root without DAC override (reads its bind-mounted Caddyfile as "other") and the image
# COPYs launcher/ for uid 10001, so the stack files must be world-readable whatever the
# operator's umask (macOS openrsync rejects or ignores --chmod). .env and dist* keep theirs.
use_release() {
  local wheel
  wheel="$(release_value dist WHEEL_FILE)"
  mkdir -p wheels
  rm -f wheels/*.whl
  cp "dist/$wheel" wheels/
  find "$ROOT" -mindepth 1 -maxdepth 1 ! -name .env ! -name 'dist*' -exec chmod -R a+rX {} +
  chmod 750 "$ROOT"
}

stage() { # <run id> <git sha>
  [[ $# -eq 2 && "$1" =~ ^[0-9]+$ && "$2" =~ ^[0-9a-f]{40}$ ]] || die "usage: stage RUN_ID GIT_SHA"
  local run="$1" sha="$2" sum wheel
  cd "$ROOT"
  [[ -f dist.new/SHA256SUMS ]] || die "dist.new/SHA256SUMS is missing"
  [[ "$(grep -c . dist.new/SHA256SUMS)" == 1 ]] || die "expected exactly one wheel in SHA256SUMS"
  (cd dist.new && sha256 -c SHA256SUMS >/dev/null 2>&1) || die "checksum mismatch in dist.new"
  read -r sum wheel <dist.new/SHA256SUMS
  wheel="${wheel#\*}"
  [[ "$wheel" =~ ^[A-Za-z0-9._+-]+\.whl$ && "$sum" =~ ^[0-9a-f]{64}$ ]] || die "unexpected SHA256SUMS line"
  printf 'WHEEL_FILE=%s\nWHEEL_SHA256=%s\nGIT_SHA=%s\nWHEEL_RUN_ID=%s\n' "$wheel" "$sum" "$sha" "$run" \
    >dist.new/release.env
  if [[ -f dist/release.env && "$(release_value dist WHEEL_SHA256)" == "$sum" &&
    "$(release_value dist GIT_SHA)" == "$sha" ]]; then
    rm -rf dist.new # same wheel again: keep dist.prev as the real previous release
    echo "release: unchanged ($wheel)"
  else
    rm -rf dist.prev
    if [[ -d dist ]]; then mv dist dist.prev; fi
    mv dist.new dist
    echo "release: staged $wheel (previous release, if any, in dist.prev/)"
  fi
  use_release
}

env_init() { # <demo host>
  [[ $# -eq 1 && "$1" =~ ^[a-z0-9.-]+$ ]] || die "usage: env-init DEMO_HOST"
  local host="$1" kv key added=""
  cd "$ROOT"
  (umask 077 && touch .env)
  chmod 600 .env
  if grep -q '^DEMO_HOST=' .env && ! grep -qxF "DEMO_HOST=$host" .env; then
    die ".env has a different DEMO_HOST; fix it by hand (nothing changed)"
  fi
  if [[ -s .env && -n "$(tail -c 1 .env)" ]]; then echo >>.env; fi
  for kv in "DEMO_HOST=$host" DEMO_MAX_INSTANCES=4 DEMO_MAX_PER_IP=1 DEMO_IDLE_MINUTES=30 \
    DEMO_MAX_MINUTES=90 DEMO_PROXY_ADDR=172.30.0.2 DEMO_TLS_MODE=acme; do
    key="${kv%%=*}"
    if ! grep -q "^$key=" .env; then
      printf '%s\n' "$kv" >>.env
      added="$added $key"
    fi
  done
  echo "env: added${added:- nothing}"
  if ! grep -qE '^DEMO_(QA_)?PASSWORD_HASH=.' .env; then
    DEMO_ROOT="$ROOT" bash "$ROOT/hcloud/new-password.sh" --qa >/dev/null </dev/null
    echo "password: first run, QA password generated (hash in .env, plaintext in ~/.demo-password-qa)"
  fi
  if grep -q '^DEMO_QA_PASSWORD_HASH=.' .env; then echo active=qa; else echo active=client; fi
}

check_labels() {
  local sha sum got
  sha="$(release_value dist GIT_SHA)"
  sum="$(release_value dist WHEEL_SHA256)"
  got="$(docker image inspect "$IMAGE:$sha" --format \
    '{{index .Config.Labels "org.opencontainers.image.revision"}} {{index .Config.Labels "org.openmaestro.wheel.sha256"}}' </dev/null)"
  [[ "$got" == "$sha $sum" ]] || die "image $IMAGE:$sha labels do not match the release"
  echo "image: $IMAGE:$sha org.opencontainers.image.revision=$sha org.openmaestro.wheel.sha256=$sum"
}

up() {
  cd "$ROOT"
  [[ -f dist/release.env ]] || die "no staged release in dist/"
  dc build launcher
  dc up -d --remove-orphans
  # A changed Caddyfile is not a config change to compose, and rsync's rename leaves
  # the running Caddy's single-file mount on the old inode: compare what it sees.
  local want live
  want="$(sha256 Caddyfile | awk '{print $1}')"
  live="$(dc exec -T caddy sha256sum /etc/caddy/Caddyfile 2>/dev/null | awk '{print $1}')" || live=""
  if [[ -n "$live" && "$live" != "$want" ]]; then
    echo "caddy: Caddyfile changed, recreating caddy"
    dc up -d --force-recreate --no-deps caddy
  fi
  check_labels
}

stop() {
  cd "$ROOT"
  [[ -f dist/release.env ]] || die "nothing deployed yet (no dist/release.env)"
  dc down --remove-orphans
}

report() {
  cd "$ROOT"
  dc ps
  echo "== caddy certificate"
  dc logs --no-color caddy 2>&1 | grep -E 'certificate obtained successfully|obtaining certificate' |
    grep -vE "$SECRET_LINES" | tail -n 2 ||
    echo "(no issuance line in this container's log: certificate reused from the caddy_data volume)"
}

status() { # [log lines]
  local n="${1:-50}"
  [[ "$n" =~ ^[0-9]+$ ]] || die "status takes a line count"
  cd "$ROOT"
  [[ -f dist/release.env ]] || die "nothing deployed yet (no dist/release.env)"
  dc ps
  sed 's/^/release: /' dist/release.env
  echo "== launcher log, last $n lines (secret-bearing lines dropped)"
  dc logs --no-color --tail "$n" launcher 2>&1 | grep -vE "$SECRET_LINES" || true
  echo "== caddy log, last 20 lines"
  dc logs --no-color --tail 20 caddy 2>&1 | grep -vE "$SECRET_LINES" || true
  echo "== host"
  free -m
  df -h /
}

prev_sha() {
  [[ -f "$ROOT/dist.prev/release.env" ]] || die "no dist.prev/ release to roll back to"
  release_value "$ROOT/dist.prev" GIT_SHA
}

rollback() {
  cd "$ROOT"
  [[ -f dist.prev/release.env ]] || die "no dist.prev/ release to roll back to"
  dc down --remove-orphans
  mv dist dist.swap
  mv dist.prev dist
  mv dist.swap dist.prev # a second rollback returns to the newer release
  use_release
  dc up -d --remove-orphans # builds the old image only if it is gone
  echo "rolled back to GIT_SHA=$(release_value dist GIT_SHA) (newer release kept in dist.prev/)"
}

rotate() {
  cd "$ROOT"
  [[ -f dist/release.env ]] || die "nothing deployed yet (no dist/release.env)"
  DEMO_ROOT="$ROOT" bash "$ROOT/hcloud/new-password.sh" >/dev/null </dev/null
  if grep -q '^DEMO_QA_PASSWORD_HASH=' .env; then die "DEMO_QA_PASSWORD_HASH is still in .env"; fi
  # Recreate, not `restart`: a restarted container keeps its old environment.
  dc up -d launcher
  rm -f "$HOME/.demo-password-qa" # only once the launcher no longer accepts it
  echo "password: client password active; QA hash and ~/.demo-password-qa removed"
}

main() {
  local cmd="${1:-}"
  shift || true
  case "$cmd" in
    preflight) preflight ;;
    stage) stage "$@" ;;
    env-init) env_init "$@" ;;
    up) up ;;
    stop) stop ;;
    report) report ;;
    status) status "$@" ;;
    prev-sha) prev_sha ;;
    rollback) rollback ;;
    rotate) rotate ;;
    *) die "usage: remote.sh preflight|stage RUN SHA|env-init HOST|up|stop|report|status [N]|prev-sha|rollback|rotate" ;;
  esac
}

main "$@"
