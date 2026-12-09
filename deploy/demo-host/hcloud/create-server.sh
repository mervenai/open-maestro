#!/usr/bin/env bash
# Provision the hosted-demo VM (h1 H3, MAE-312; DN-h1.9, DN-h1.10).
#
#   deploy/demo-host/hcloud/create-server.sh
#
# Idempotent: an SSH key, firewall or server that already exists under its
# name is reused, never duplicated. Steps:
#   1. list existing servers (nothing unrelated is touched)
#   2. pick the cheapest shared x86 type with >= 2 GB in $LOCATION (sin),
#      falling back to $FALLBACK_LOCATION (hil)
#   3. upload the operator's public key as $SSH_KEY_NAME
#   4. create $FIREWALL_NAME: 22/tcp from the operator's IPv4 /32, 80 and 443
#      from 0.0.0.0/0, no IPv6 rules
#   5. create $SERVER_NAME with the rendered cloud-init and --without-ipv6
#   6. wait for cloud-init over SSH and print the checks, host key and Cost line
# Env overrides: see lib.sh (LOCATION, REBOOT_UTC, SSH_PUBKEY_FILE, ...).
set -euo pipefail
# shellcheck source=SCRIPTDIR/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

command -v hcloud >/dev/null || die "hcloud CLI missing (brew install hcloud)"
command -v jq >/dev/null || die "jq missing"
[[ "$REBOOT_UTC" =~ ^([01][0-9]|2[0-3]):[0-5][0-9]$ ]] || die "REBOOT_UTC must be HH:MM"

echo "== existing servers (not touched)"
hc server list -o columns=name,status,ipv4,location,type

# --- SSH key --------------------------------------------------------------
if [[ -z "${SSH_PUBKEY_FILE:-}" ]]; then
  if [[ -f "$HOME/.ssh/id_ed25519.pub" ]]; then
    SSH_PUBKEY_FILE="$HOME/.ssh/id_ed25519.pub"
  else
    SSH_PUBKEY_FILE="$HOME/.ssh/maestro-demo-host.pub"
    if [[ ! -f "$SSH_PUBKEY_FILE" ]]; then
      echo "== no ~/.ssh/id_ed25519.pub: generating a new key ~/.ssh/maestro-demo-host"
      ssh-keygen -q -t ed25519 -N '' -C maestro-demo-host -f "$HOME/.ssh/maestro-demo-host"
    fi
  fi
fi
SSH_IDENTITY="${SSH_PUBKEY_FILE%.pub}"
echo "== ssh key: $SSH_PUBKEY_FILE"
# Hetzner rejects a second key with the same fingerprint: if the operator's
# key is already in the project under another name, reference that one (it is
# not modified, and destroy.sh only deletes $SSH_KEY_NAME).
fp="$(ssh-keygen -E md5 -lf "$SSH_PUBKEY_FILE" | awk '{ sub(/^MD5:/, "", $2); print $2 }')"
same_fp="$(hc ssh-key list -o json | jq -r --arg fp "$fp" '[.[] | select(.fingerprint == $fp)][0].name // empty')"
if hc ssh-key describe "$SSH_KEY_NAME" >/dev/null 2>&1; then
  echo "   $SSH_KEY_NAME already registered, reusing"
elif [[ -n "$same_fp" ]]; then
  echo "   same key already registered as '$same_fp', referencing it (not modified)"
  SSH_KEY_NAME="$same_fp"
else
  hc ssh-key create --name "$SSH_KEY_NAME" --public-key-from-file "$SSH_PUBKEY_FILE" \
    --label "$LABELS"
fi

# --- Server type and location --------------------------------------------
if hc server describe "$SERVER_NAME" >/dev/null 2>&1; then
  echo "== server $SERVER_NAME already exists, skipping type selection and create"
  existing=1
else
  existing=0
  if ! pick="$("$HCLOUD_DIR/pick-type.sh" "$LOCATION")"; then
    echo "== no qualifying type in $LOCATION, falling back to $FALLBACK_LOCATION"
    pick="$("$HCLOUD_DIR/pick-type.sh" "$FALLBACK_LOCATION")" ||
      die "no shared x86 type with >= ${MIN_MEMORY_GB} GB in $LOCATION or $FALLBACK_LOCATION"
  fi
  IFS=$'\t' read -r TYPE CORES MEM HNET HGROSS MNET MGROSS TRAFFIC LOC <<<"$pick"
  printf '== type %s: %s vCPU, %s GB, EUR %.4f/h net (%.4f gross), EUR %.2f/month net (%.2f gross), traffic %s TB, location %s\n' \
    "$TYPE" "$CORES" "$MEM" "$HNET" "$HGROSS" "$MNET" "$MGROSS" \
    "$(awk -v b="$TRAFFIC" 'BEGIN { printf "%.2f", b / 1e12 }')" "$LOC"
fi

# --- Firewall ------------------------------------------------------------
if hc firewall describe "$FIREWALL_NAME" >/dev/null 2>&1; then
  echo "== firewall $FIREWALL_NAME already exists, reusing (update-ssh-ip.sh changes the SSH rule)"
else
  ip="$(operator_ip)"
  echo "== firewall $FIREWALL_NAME: 22 from $(mask_ip "$ip")/32, 80/443 from 0.0.0.0/0"
  rules="$(render_firewall_rules "$ip")"
  hc firewall create --name "$FIREWALL_NAME" --rules-file "$rules" --label "$LABELS"
  rm -f "$rules"
fi

# --- Server --------------------------------------------------------------
if [[ "$existing" == 0 ]]; then
  user_data="$(mktemp)"
  pubkey="$(cat "$SSH_PUBKEY_FILE")"
  sed -e "s|__SSH_PUBKEY__|$pubkey|" -e "s|__REBOOT_UTC__|$REBOOT_UTC|" \
    "$HCLOUD_DIR/cloud-init.yaml" >"$user_data"
  grep -q '__[A-Z_]*__' "$user_data" && die "unrendered placeholder in cloud-init"
  hc server create --name "$SERVER_NAME" --type "$TYPE" --image "$IMAGE" --location "$LOC" \
    --ssh-key "$SSH_KEY_NAME" --firewall "$FIREWALL_NAME" \
    --user-data-from-file "$user_data" --without-ipv6 --label "$LABELS"
  rm -f "$user_data"
fi

echo "== server"
hc server describe "$SERVER_NAME" -o json |
  jq -r '"name=\(.name) status=\(.status) ipv4=\(.public_net.ipv4.ip) ipv6=\(if (.public_net.ipv6.ip // "") == "" then "none" else .public_net.ipv6.ip end) type=\(.server_type.name) location=\(.location.name)"'
IP="$(server_ipv4)"

# --- Verify over SSH (cloud-init can take a few minutes) ------------------
ssh_opts=(-i "$SSH_IDENTITY" -o StrictHostKeyChecking=accept-new -o ConnectTimeout=10
  -o BatchMode=yes)
check='cloud-init status --wait >/dev/null; docker --version && docker compose version &&
  (cat /etc/timezone 2>/dev/null || timedatectl show -p Timezone --value) &&
  systemctl is-enabled docker && stat -c "%U %a %n" /opt/maestro-demo &&
  grep -h Automatic-Reboot-Time /etc/apt/apt.conf.d/52maestro-demo-reboot'
echo "== waiting for SSH and cloud-init on demo@$IP (<= 5 min)"
deadline=$((SECONDS + 300))
# shellcheck disable=SC2029  # $check is a fixed remote command string
until ssh "${ssh_opts[@]}" "demo@$IP" "$check"; do
  ((SECONDS < deadline)) || die "VM not ready after 5 minutes; retry: ssh demo@$IP"
  sleep 15
done

echo "== host key fingerprints (record in the runbook)"
ssh-keygen -F "$IP" -l | grep -v '^#' || true

if [[ "$existing" == 0 ]]; then
  printf '== Cost line: %s (%s vCPU, %s GB) in %s, EUR %.4f/h net, EUR %.2f/month net (EUR %.2f gross) plus the primary IPv4 (billed separately, see Console > Pricing), %s TB traffic included, %s\n' \
    "$TYPE" "$CORES" "$MEM" "$LOC" "$HNET" "$MNET" "$MGROSS" \
    "$(awk -v b="$TRAFFIC" 'BEGIN { printf "%.2f", b / 1e12 }')" "$(date -u +%F)"
fi
echo "== next: create the DNS A record DEMO_HOST -> $IP (TTL 300); see docs/ops/demo-host-hetzner.md"
