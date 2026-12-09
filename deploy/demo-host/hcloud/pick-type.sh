#!/usr/bin/env bash
# Print the cheapest shared x86 server type with >= MIN_MEMORY_GB RAM that is
# orderable in a location (DN-h1.10: verified at provisioning, never assumed).
#
#   pick-type.sh [location]
#
# Output (TSV, one line): name cores memory_gb hourly_net hourly_gross
# monthly_net monthly_gross included_traffic_bytes location
# Exits 3 when no type qualifies in that location.
set -euo pipefail
# shellcheck source=SCRIPTDIR/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

loc="${1:-$LOCATION}"

# Type ids currently in stock in a datacenter of the location. `datacenter` is
# deprecated in recent hcloud releases; if it yields nothing, fall back to the
# per-type location list (supported, not necessarily in stock).
avail="$(hc datacenter list -o json 2>/dev/null |
  jq -c --arg loc "$loc" '[.[] | select(.location.name == $loc) | .server_types.available[]] | unique' \
    2>/dev/null || echo '[]')"
[[ -n "$avail" ]] || avail='[]'

row="$(hc server-type list -o json | jq -r --arg loc "$loc" --argjson avail "$avail" \
  --argjson min "$MIN_MEMORY_GB" '
  [ .[]
    | select(.cpu_type == "shared" and .architecture == "x86" and .memory >= $min)
    | select((.deprecation // null) == null and ((.deprecated // false) | not))
    | select(if ($avail | length) > 0 then (.id as $i | any($avail[]; . == $i))
             else any((.locations // [])[]; .name == $loc and (.deprecation // null) == null) end)
    | . as $t
    | ($t.prices[] | select(.location == $loc)) as $p
    | [ $t.name, $t.cores, $t.memory,
        $p.price_hourly.net, $p.price_hourly.gross,
        $p.price_monthly.net, $p.price_monthly.gross,
        ($p.included_traffic // 0), $loc ] ]
  | sort_by(.[6] | tonumber) | first // empty | @tsv')"

[[ -n "$row" ]] || exit 3
printf '%s\n' "$row"
