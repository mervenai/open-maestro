#!/usr/bin/env bash
# Delete the demo server, its firewall and its SSH key (h1 H3, MAE-312).
# For a future DEDICATED demo VM only (the create-server.sh variant). The demo is
# co-hosted on mervenops, labelled app=maestro-demo-host, which this script never
# matches: it deletes only resources labelled app=maestro-demo (none exist since
# 2026-12-10). Taking the co-hosted demo down is `docker compose down` on the host
# (docs/ops/demo-host-hetzner.md §9), not this script.
# Destructive and billable-state changing: asks the operator to type the
# server name. The DNS A record is the operator's to remove by hand.
#
#   destroy.sh             # interactive confirmation
#   destroy.sh --yes-delete-maestro-demo   # non-interactive, exact flag only
set -euo pipefail
# shellcheck source=SCRIPTDIR/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
hc_preflight

echo "This deletes: server $SERVER_NAME, firewall $FIREWALL_NAME, ssh-key $SSH_KEY_NAME."
echo "Live demo sessions end and the Caddy certificate volume is lost."
if [[ "${1:-}" != "--yes-delete-$SERVER_NAME" ]]; then
  read -r -p "Type the server name ($SERVER_NAME) to confirm: " answer
  [[ "$answer" == "$SERVER_NAME" ]] || die "not confirmed; nothing deleted"
fi

# Delete only what carries our label: a pre-existing resource (another server,
# firewall or the operator's own key, which create-server.sh may reference) is
# never ours to delete, whatever the name overrides say.
delete_owned() { # <kind> <name>
  local json
  if ! json="$(hc "$1" describe "$2" -o json 2>/dev/null)"; then
    echo "$1 $2: not found"
  elif jq -e --arg k "${LABELS%%=*}" --arg v "${LABELS#*=}" '.labels[$k] == $v' <<<"$json" >/dev/null; then
    hc "$1" delete "$2"
  else
    echo "$1 $2: no label $LABELS, not created by these scripts; left alone"
  fi
}
delete_owned server "$SERVER_NAME"
delete_owned firewall "$FIREWALL_NAME" # only deletable once no server uses it
delete_owned ssh-key "$SSH_KEY_NAME"
echo "Done. Remove the DEMO_HOST A record at your DNS provider."
