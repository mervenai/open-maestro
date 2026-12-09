#!/usr/bin/env bash
# Point the firewall's SSH rule at the operator's current public IPv4 after it
# changed (h1 H3, MAE-312). Only the source of the inbound 22/tcp rule changes;
# every other rule is sent back as the API returned it.
#
#   update-ssh-ip.sh            # uses https://api.ipify.org
#   update-ssh-ip.sh 203.0.113.7
set -euo pipefail
# shellcheck source=SCRIPTDIR/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

ip="${1:-$(operator_ip)}"
[[ "$ip" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || die "not an IPv4 address"
rules="$(mktemp)"
trap 'rm -f "$rules"' EXIT
hc firewall describe "$FIREWALL_NAME" -o json | jq --arg src "$ip/32" '
  [.rules[] | with_entries(select(.value != null))]
  | if map(select(.direction == "in" and .protocol == "tcp" and .port == "22")) | length == 1
    then map(if .direction == "in" and .protocol == "tcp" and .port == "22" then .source_ips = [$src] else . end)
    else error("expected exactly one inbound 22/tcp rule") end' >"$rules" ||
  die "could not read $FIREWALL_NAME or it has no single inbound 22/tcp rule; nothing changed"
hc firewall replace-rules "$FIREWALL_NAME" --rules-file "$rules"
echo "ssh rule now allows $(mask_ip "$ip")/32"
