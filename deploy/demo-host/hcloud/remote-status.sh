#!/usr/bin/env bash
# Read-only look at the deployed demo (h1 H3b, MAE-312): compose ps, the release
# (run id, git SHA, wheel sha256), the last N launcher log lines and 20 Caddy lines
# with secret-bearing lines dropped, host memory and disk; with DEMO_HOST set, also
# the public /_demo/healthz status.
#
#   [DEMO_SSH=demo@<ip>] [DEMO_HOST=demo.merven.ai] remote-status.sh [N]
set +x
set -euo pipefail
# shellcheck source=SCRIPTDIR/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

lines="${1:-50}"
[[ "$lines" =~ ^[0-9]+$ ]] || die "usage: ${0##*/} [log lines]"
need_demo_ssh
out="$(remote status "$lines")" # a failed remote (or its die) stops here
# remote.sh drops these too; filtering again here costs nothing.
printf '%s\n' "$out" | grep -vE 'om_session|ticket=|#t=' || true
if [[ -n "${DEMO_HOST:-}" ]]; then
  need_demo_host
  code="$(curl -s --max-time 10 -o /dev/null -w '%{http_code}' "https://$DEMO_HOST/_demo/healthz" || true)"
  echo "== public: https://$DEMO_HOST/_demo/healthz -> ${code:-no answer}"
fi
