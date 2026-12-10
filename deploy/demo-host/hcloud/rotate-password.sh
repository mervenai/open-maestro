#!/usr/bin/env bash
# Rotate to a fresh CLIENT demo password (h1 H3b, MAE-312, DN-h1.9): after H4, and
# after every client engagement.
#
#   [DEMO_SSH=demo@<ip>] [DEMO_HOST=demo.merven.ai] rotate-password.sh [--yes]
#
# On the host: new-password.sh (client form) writes DEMO_PASSWORD_HASH and drops
# DEMO_QA_PASSWORD_HASH from .env, ~/.demo-password-qa is deleted, and the launcher is
# recreated (`docker compose up -d launcher`; a `restart` would keep the old
# environment). Live demo sessions end. Prints neither the password nor the hash, only
# the command with which the operator reads it in their own terminal.
set +x
set -euo pipefail
# shellcheck source=SCRIPTDIR/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

need_demo_ssh
case "${1:-}" in
  --yes) ;;
  "")
    read -r -p "Rotate to a new client password on $DEMO_SSH now? Live demo sessions end. [y/N] " answer || answer=""
    [[ "$answer" == y || "$answer" == Y ]] || die "not confirmed; nothing changed"
    ;;
  *) die "usage: ${0##*/} [--yes]" ;;
esac
remote rotate
if [[ -n "${DEMO_HOST:-}" ]]; then
  need_demo_host
  wait_healthy
fi
echo "Send it out of band, never in the same message as the link; rotate again after each engagement."
printf "ssh %s 'cat ~/.demo-password'\n" "$DEMO_SSH"
