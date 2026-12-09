#!/usr/bin/env bash
# Point the firewall's SSH rule at the operator's current public IPv4 after it
# changed (h1 H3, MAE-312). 80/443 stay open to 0.0.0.0/0; no IPv6 rules.
#
#   update-ssh-ip.sh            # uses https://api.ipify.org
#   update-ssh-ip.sh 203.0.113.7
set -euo pipefail
# shellcheck source=SCRIPTDIR/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

ip="${1:-$(operator_ip)}"
[[ "$ip" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || die "not an IPv4 address"
rules="$(render_firewall_rules "$ip")"
trap 'rm -f "$rules"' EXIT
hc firewall replace-rules "$FIREWALL_NAME" --rules-file "$rules"
echo "ssh rule now allows $(mask_ip "$ip")/32"
