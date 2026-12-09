#!/usr/bin/env bash
# Show the demo server, its firewall rules (operator IP masked) and the Cost
# line (h1 H3, MAE-312). Read-only.
set -euo pipefail
# shellcheck source=SCRIPTDIR/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
hc_preflight

echo "== resources labelled $LABELS"
hc server list -l "$LABELS" -o columns=name,status,ipv4,ipv6,type,location,age
hc firewall list -l "$LABELS" -o noheader
hc ssh-key list -l "$LABELS" -o noheader

if ! srv="$(hc server describe "$SERVER_NAME" -o json 2>/dev/null)"; then
  echo "== server $SERVER_NAME: not found"
  exit 0
fi

echo "== firewall $FIREWALL_NAME rules"
hc firewall describe "$FIREWALL_NAME" -o json | jq -r '
  .rules[] | "\(.direction) \(.protocol)/\(.port) from \(.source_ips | map(
    if test("^[0-9]+\\.[0-9]+\\.[0-9]+\\.[0-9]+/32$")
    then (split(".") | "\(.[0]).\(.[1]).x.x/32") else . end) | join(","))  # \(.description // "")"'

type="$(jq -r '.server_type.name' <<<"$srv")"
loc="$(jq -r '.location.name' <<<"$srv")"
hc server-type describe "$type" -o json | jq -r --arg loc "$loc" '
  . as $t | ($t.prices[] | select(.location == $loc)) as $p
  | "== Cost line: \($t.name) (\($t.cores) vCPU, \($t.memory) GB) in \($loc), " +
    "EUR \($p.price_hourly.net | tonumber * 10000 | round / 10000)/h net, " +
    "EUR \($p.price_monthly.net | tonumber * 100 | round / 100)/month net " +
    "(EUR \($p.price_monthly.gross | tonumber * 100 | round / 100) gross) " +
    "plus the primary IPv4, \(($p.included_traffic // 0) / 1e10 | round / 100) TB traffic included, " +
    (now | strftime("%Y-%m-%d"))'
