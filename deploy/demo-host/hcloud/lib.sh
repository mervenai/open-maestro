#!/usr/bin/env bash
# Shared settings and helpers for the hcloud scripts (h1 H3, MAE-312).
# Sourced, not executed. Every hcloud call goes through hc() below.
#
# Credentials, one of:
#   - default: with-token.sh reads the single token line of `.secrets` and
#     exports it as HCLOUD_TOKEN for that one command;
#   - MAESTRO_HCLOUD_CONTEXT=<name>: use an hcloud context the operator
#     already has in ~/.config/hcloud/cli.toml. Every call then runs as
#     `hcloud --context "$MAESTRO_HCLOUD_CONTEXT" ...`, with-token.sh and
#     `.secrets` are not touched, and any HCLOUD_TOKEN in the environment is
#     dropped for the call (it would otherwise override the context's token).
#     Never run `hcloud context create` from an agent session: the token would
#     be typed into a persisted log.
# shellcheck disable=SC2034  # variables are used by the sourcing scripts

HCLOUD_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVER_NAME="${SERVER_NAME:-maestro-demo}"
FIREWALL_NAME="${FIREWALL_NAME:-maestro-demo-fw}"
SSH_KEY_NAME="${SSH_KEY_NAME:-maestro-demo-host}"
LOCATION="${LOCATION:-sin}"
FALLBACK_LOCATION="${FALLBACK_LOCATION:-hil}"
IMAGE="${IMAGE:-ubuntu-24.04}"
REBOOT_UTC="${REBOOT_UTC:-18:00}"
MIN_MEMORY_GB="${MIN_MEMORY_GB:-2}"
LABELS="${LABELS:-app=maestro-demo}"

MAESTRO_HCLOUD_CONTEXT="${MAESTRO_HCLOUD_CONTEXT:-}"

hc() {
  if [[ -n "$MAESTRO_HCLOUD_CONTEXT" ]]; then
    env -u HCLOUD_TOKEN hcloud --context "$MAESTRO_HCLOUD_CONTEXT" "$@"
  else
    "$HCLOUD_DIR/with-token.sh" hcloud "$@"
  fi
}

die() {
  printf '%s: %s\n' "${0##*/}" "$*" >&2
  exit 1
}

# Fail fast on a bad token or no network, so a later `describe` failure can
# safely mean "not found".
hc_preflight() { hc server list -o noheader >/dev/null || die "hcloud API call failed (token, context ${MAESTRO_HCLOUD_CONTEXT:-<.secrets>} or network)"; }

# Operator's current public IPv4 (the one allowed outbound lookup).
operator_ip() {
  local ip
  ip="$(curl -fsS --max-time 10 https://api.ipify.org)" || die "could not determine the public IPv4"
  [[ "$ip" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || die "unexpected public IPv4 answer"
  printf '%s\n' "$ip"
}

# 203.0.x.x style: never print a full operator address in logs or docs.
mask_ip() { printf '%s\n' "$1" | awk -F. '{ printf "%s.%s.x.x\n", $1, $2 }'; }

# Render firewall.json with the operator IP into a temp file; prints its path.
render_firewall_rules() {
  local ip="$1" out
  out="$(mktemp)"
  sed "s|OPERATOR_IP|$ip|" "$HCLOUD_DIR/firewall.json" >"$out"
  printf '%s\n' "$out"
}

server_ipv4() { hc server describe "$SERVER_NAME" -o json | jq -r '.public_net.ipv4.ip'; }

# --- demo host over SSH (h1 H3b: deploy.sh, remote-status.sh, rotate-password.sh) ---
# The demo is co-hosted on mervenops (docs/ops/demo-host-hetzner.md §2); the deploy
# user is `demo`, the stack lives in DEMO_ROOT on the host.
DEMO_SSH="${DEMO_SSH:-demo@178.156.160.20}"
DEMO_ROOT=/opt/maestro-demo
SSH_OPTS=(-o BatchMode=yes -o ConnectTimeout=15)

need_demo_ssh() { [[ "$DEMO_SSH" =~ ^demo@[A-Za-z0-9.-]+$ ]] || die "DEMO_SSH must be demo@<host or IPv4>"; }
need_demo_host() {
  [[ -n "${DEMO_HOST:-}" ]] || die "DEMO_HOST is required (e.g. DEMO_HOST=demo.merven.ai)"
  [[ "$DEMO_HOST" =~ ^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$ ]] ||
    die "DEMO_HOST must be a lower-case DNS name with a dot, no scheme or port"
}

# Run one remote.sh command on the host. The script is streamed over stdin, so the
# host runs exactly the operator's checked-out copy; arguments are pre-validated.
remote() { ssh "${SSH_OPTS[@]}" "$DEMO_SSH" bash -s -- "$@" <"$HCLOUD_DIR/remote.sh"; }

# Caddy may need 30-60 s for the first Let's Encrypt certificate (HTTP-01).
wait_healthy() {
  local i
  for i in $(seq 1 36); do
    curl -fsS --max-time 10 -o /dev/null "https://$DEMO_HOST/_demo/healthz" 2>/dev/null && {
      echo "healthy: https://$DEMO_HOST/_demo/healthz (attempt $i)"
      return 0
    }
    sleep 5
  done
  die "https://$DEMO_HOST/_demo/healthz not healthy after 3 min; see remote-status.sh"
}
