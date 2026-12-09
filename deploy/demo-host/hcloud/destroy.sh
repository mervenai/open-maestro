#!/usr/bin/env bash
# Delete the demo server, its firewall and its SSH key (h1 H3, MAE-312).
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

if hc server describe "$SERVER_NAME" >/dev/null 2>&1; then
  hc server delete "$SERVER_NAME"
else
  echo "server $SERVER_NAME: not found"
fi
# The firewall can only be deleted once no server uses it.
if hc firewall describe "$FIREWALL_NAME" >/dev/null 2>&1; then
  hc firewall delete "$FIREWALL_NAME"
else
  echo "firewall $FIREWALL_NAME: not found"
fi
if hc ssh-key describe "$SSH_KEY_NAME" >/dev/null 2>&1; then
  hc ssh-key delete "$SSH_KEY_NAME"
else
  echo "ssh-key $SSH_KEY_NAME: not found"
fi
echo "Done. Remove the DEMO_HOST A record at your DNS provider."
