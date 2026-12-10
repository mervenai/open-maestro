#!/usr/bin/env bash
# Deploy, update or roll back the hosted demo from the operator's Mac (h1 H3b, MAE-312;
# docs/ops/demo-host-hetzner.md §5, build plan DN-h1.12, X-h1-13).
#
#   DEMO_HOST=demo.merven.ai deploy.sh                      # newest green push-to-main wheel
#   DEMO_HOST=demo.merven.ai WHEEL_RUN_ID=<id> deploy.sh    # one specific CI run
#   DEMO_HOST=demo.merven.ai deploy.sh --rollback           # back to the release in dist.prev/
#   DEMO_HOST=demo.merven.ai DEPLOY_DRY_RUN=1 deploy.sh     # print the plan; contact nothing
#
# DEMO_SSH (default demo@178.156.160.20, mervenops) must log in as `demo`. The stack
# files are `git archive` of the wheel's own commit, so the image label, the wheel and
# the compose/Caddy/launcher files always describe one commit. Idempotent: a re-run with
# the same wheel keeps dist.prev/ and only re-applies. Prints no .env value, password
# or hash; the operator reads the password with the `ssh ... cat` printed last.
set +x
set -euo pipefail
# shellcheck source=SCRIPTDIR/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

usage() { echo "usage: DEMO_HOST=<name> [DEMO_SSH=demo@<ip>] [WHEEL_RUN_ID=<id>] ${0##*/} [--rollback]" >&2; }
mode=deploy
case "${1:-}" in
  "") ;;
  --rollback) mode=rollback ;;
  *)
    usage
    exit 64
    ;;
esac
need_demo_host
need_demo_ssh
WHEEL_RUN_ID="${WHEEL_RUN_ID:-}"
[[ -z "$WHEEL_RUN_ID" || "$WHEEL_RUN_ID" =~ ^[0-9]+$ ]] || die "WHEEL_RUN_ID must be a numeric GitHub run id"
DC="docker compose --env-file .env --env-file dist/release.env"
PROJECT_NAME=open-maestro-demo

plan() {
  local run_src="gh run list --workflow ci.yml --branch main --event push --status success --limit 1"
  [[ -z "$WHEEL_RUN_ID" ]] || run_src="WHEEL_RUN_ID=$WHEEL_RUN_ID"
  cat <<EOF
deploy.sh plan: mode=$mode, host=$DEMO_SSH:$DEMO_ROOT/, DEMO_HOST=$DEMO_HOST
1. preflight
   - local tools: gh git ssh rsync dig curl jq shasum openssl tar
   - ssh ${SSH_OPTS[*]} $DEMO_SSH works and 'id -un' = demo; $DEMO_ROOT writable; python3, rsync present
   - remote docker version --format '{{.Server.Version}}' >= 26.0 (CVE-2024-29018)
   - server IPv4 from 'curl https://api.ipify.org' on the host (else 'hostname -I')
   - dig +short A $DEMO_HOST == that IPv4; no AAAA record (IPv4 only, DN-h1.10)
   - ss -Htln shows nothing on 80/443, unless $PROJECT_NAME's caddy holds them (upgrade)
EOF
  if [[ "$mode" == deploy ]]; then
    cat <<EOF
2. wheel (X-h1-13): run id from: $run_src
   - gh run view ${WHEEL_RUN_ID:-<id>}: require event == push && headBranch == main && conclusion == success, workflow CI
   - gh run download <id> -n wheel -D <fresh temp dir>; shasum -a 256 -c SHA256SUMS; exactly one wheel
3. files
   - git archive <headSha> deploy/demo-host | rsync -rlt --delete (excluding .env, *.hdr, dist*/,
     wheels/*.whl) -> $DEMO_SSH:$DEMO_ROOT/
   - wheel + SHA256SUMS -> $DEMO_ROOT/dist.new/; remote.sh stage: re-verify, rotate
     $DEMO_ROOT/dist/ -> dist.prev/ (one kept; not on a same-wheel re-run), write dist/release.env
     (WHEEL_FILE, WHEEL_SHA256, GIT_SHA, WHEEL_RUN_ID), copy the wheel into wheels/,
     modes a+rX on the stack files (never .env or dist*), $DEMO_ROOT back to 0750
4. .env (0600; key names printed, never values): add if absent DEMO_HOST=$DEMO_HOST,
   DEMO_MAX_INSTANCES=4, DEMO_MAX_PER_IP=1, DEMO_IDLE_MINUTES=30, DEMO_MAX_MINUTES=90,
   DEMO_PROXY_ADDR=172.30.0.2, DEMO_TLS_MODE=acme; first run only (no password hash yet):
   new-password.sh --qa on the host (hash -> .env, plaintext -> ~demo/.demo-password-qa 0600)
5. build and start: $DC build launcher
   (labels org.opencontainers.image.revision=<headSha>, org.openmaestro.wheel.sha256=<sha256>,
   checked with docker image inspect); $DC up -d --remove-orphans
EOF
  else
    cat <<EOF
2. rollback: remote.sh prev-sha (GIT_SHA of $DEMO_ROOT/dist.prev/; fails if there is none)
3. $DC down --remove-orphans (with the current files), then
   git archive <that sha> deploy/demo-host | rsync -rlt --delete -> $DEMO_SSH:$DEMO_ROOT/
4. swap dist/ <-> dist.prev/; wheel -> wheels/;
   $DC up -d --remove-orphans (rebuilds the old image only if it is gone)
EOF
  fi
  cat <<EOF
6. live: curl -fsS https://$DEMO_HOST/_demo/healthz (36 tries, 5 s apart: ACME takes 30-60 s);
   $DC ps; Caddy's certificate log line; GET https://$DEMO_HOST/_demo/ headers
   (Strict-Transport-Security present, without includeSubDomains; Set-Cookie not printed);
   certificate issuer and expiry (openssl s_client)
7. last line: the ssh ... cat command for the active password file (never its content)
EOF
}

plan
if [[ "${DEPLOY_DRY_RUN:-0}" == 1 ]]; then
  echo "DEPLOY_DRY_RUN=1: nothing was contacted"
  exit 0
fi

step() { printf '\n== %s\n' "$*"; }
for tool in gh git ssh rsync dig curl jq shasum openssl tar; do
  command -v "$tool" >/dev/null || die "$tool is required"
done
repo="$(git -C "$HCLOUD_DIR" rev-parse --show-toplevel)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
RSYNC_SSH="ssh ${SSH_OPTS[*]}"

step "preflight"
facts="$(remote preflight)"
printf '%s\n' "$facts"
ipv4="$(sed -n 's/^ipv4=//p' <<<"$facts")"
[[ "$ipv4" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || die "could not determine the server's IPv4"
# Addresses only: `dig +short` also prints CNAME targets.
a_record="$(dig +short A "$DEMO_HOST" | grep -E '^[0-9.]+$' || true)"
[[ "$a_record" == "$ipv4" ]] || die "dig A $DEMO_HOST = '${a_record:-none}', expected exactly $ipv4"
[[ -z "$(dig +short AAAA "$DEMO_HOST" | grep -E '^[0-9a-fA-F:]+$' || true)" ]] ||
  die "$DEMO_HOST has an AAAA record; the demo is IPv4 only (DN-h1.10)"
echo "dns: $DEMO_HOST A $ipv4, no AAAA"

sync_tree() { # <git sha>: the stack files exactly as they were at that commit
  git -C "$repo" cat-file -e "$1^{commit}" 2>/dev/null || git -C "$repo" fetch --quiet origin "$1" ||
    die "commit $1 is not available locally or from origin"
  rm -rf "$work/tree" && mkdir "$work/tree"
  git -C "$repo" archive --format=tar "$1" deploy/demo-host | tar -x -C "$work/tree"
  [[ -f "$work/tree/deploy/demo-host/docker-compose.yml" ]] ||
    die "commit $1 has no deploy/demo-host/docker-compose.yml (is H2 merged there?)"
  rsync -rlt --delete -e "$RSYNC_SSH" \
    --exclude=.env --exclude='*.hdr' --exclude=__pycache__/ --exclude=/dist/ --exclude=/dist.prev/ \
    --exclude=/dist.new/ --exclude=/dist.swap/ --exclude='/wheels/*.whl' \
    "$work/tree/deploy/demo-host/" "$DEMO_SSH:$DEMO_ROOT/"
  echo "files: deploy/demo-host at $1 -> $DEMO_SSH:$DEMO_ROOT/"
}

live_checks() {
  local headers hsts
  wait_healthy
  step "live checks"
  headers="$(curl -sS --max-time 15 -D - -o /dev/null "https://$DEMO_HOST/_demo/")"
  printf '%s\n' "$headers" | tr -d '\r' | grep -viE '^set-cookie:' || true
  hsts="$(printf '%s\n' "$headers" | grep -i '^strict-transport-security:')" || die "no Strict-Transport-Security header"
  if grep -qi includesubdomains <<<"$hsts"; then die "HSTS must not carry includeSubDomains"; fi
  echo | openssl s_client -connect "$DEMO_HOST:443" -servername "$DEMO_HOST" 2>/dev/null |
    openssl x509 -noout -issuer -enddate || echo "(could not read the certificate)"
}

if [[ "$mode" == rollback ]]; then
  step "rollback"
  prev="$(remote prev-sha)"
  [[ "$prev" =~ ^[0-9a-f]{40}$ ]] || die "dist.prev/release.env has no valid GIT_SHA"
  remote stop # with the files that started the current stack
  sync_tree "$prev"
  remote rollback
  live_checks
  step "stack"
  remote report
  echo "rolled back to $prev; run deploy.sh again to return to the newest wheel"
  exit 0
fi

step "wheel"
run="$WHEEL_RUN_ID"
if [[ -z "$run" ]]; then
  run="$(gh run list --workflow ci.yml --branch main --event push --status success --limit 1 \
    --json databaseId --jq '.[0].databaseId // empty')"
fi
[[ "$run" =~ ^[0-9]+$ ]] || die "no successful push-to-main CI run found"
meta="$(gh run view "$run" --json event,headBranch,conclusion,headSha,workflowName,updatedAt)"
jq -e '.event == "push" and .headBranch == "main" and .conclusion == "success" and .workflowName == "CI"' \
  <<<"$meta" >/dev/null || die "run $run is not a successful push to main of the CI workflow"
sha="$(jq -r .headSha <<<"$meta")"
[[ "$sha" =~ ^[0-9a-f]{40}$ ]] || die "run $run has no head SHA"
mkdir "$work/dist.new"
gh run download "$run" -n wheel -D "$work/dist.new"
(cd "$work/dist.new" && shasum -a 256 -c SHA256SUMS) || die "SHA256SUMS does not verify"
wheels=("$work"/dist.new/*.whl)
[[ ${#wheels[@]} -eq 1 && -f "${wheels[0]}" && "$(grep -c . "$work/dist.new/SHA256SUMS")" == 1 ]] ||
  die "the wheel artifact must hold exactly one wheel"
sum="$(awk '{print $1}' "$work/dist.new/SHA256SUMS")"
echo "wheel: run $run, commit $sha, built $(jq -r .updatedAt <<<"$meta"), sha256 $sum, ${wheels[0]##*/}"

step "files"
sync_tree "$sha"
rsync -rt --delete -e "$RSYNC_SSH" "$work/dist.new/" "$DEMO_SSH:$DEMO_ROOT/dist.new/"
remote stage "$run" "$sha"

step ".env and password"
env_out="$(remote env-init "$DEMO_HOST")"
printf '%s\n' "$env_out"
pw_file=.demo-password
if [[ "$(tail -n 1 <<<"$env_out")" == active=qa ]]; then pw_file=.demo-password-qa; fi

step "build and start"
remote up
live_checks
step "stack"
remote report
echo
echo "Deployed commit $sha (run $run) to https://$DEMO_HOST/_demo/"
echo "Read the password in your own terminal; send it out of band, never with the link:"
printf "ssh %s 'cat ~/%s'\n" "$DEMO_SSH" "$pw_file"
