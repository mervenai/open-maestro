#!/usr/bin/env bash
# Run one command with HCLOUD_TOKEN taken from the untracked `.secrets` file
# (h1 DN-h1.9, MAE-312/AC1).
#
#   deploy/demo-host/hcloud/with-token.sh hcloud server list
#
# The token is the single line of `.secrets` matching ^[A-Za-z0-9]{64}$ (CR
# stripped). It lives only in this process's environment and the exec'd
# command's: it is never echoed, logged, or written to disk (no
# `hcloud context create`). A missing file, or zero or several token lines,
# exits 2 with a message that never contains file content.
#
# File lookup: $MAESTRO_SECRETS_FILE (alias $OM_SECRETS_FILE), else
# `.secrets` beside the repository's common git dir, i.e. the root of the
# primary checkout, which also resolves from a subdirectory or a worktree.
set +x
set -euo pipefail

if [[ $# -eq 0 ]]; then
  printf 'usage: %s <command> [args...]\n' "${0##*/}" >&2
  exit 64
fi

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
secrets_file="${MAESTRO_SECRETS_FILE:-${OM_SECRETS_FILE:-}}"
if [[ -z "$secrets_file" ]]; then
  if ! common_dir="$(git -C "$script_dir" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)"; then
    printf 'with-token: not inside a git checkout; set MAESTRO_SECRETS_FILE\n' >&2
    exit 2
  fi
  secrets_file="$(dirname "$common_dir")/.secrets"
fi

if [[ ! -f "$secrets_file" || ! -r "$secrets_file" ]]; then
  printf 'with-token: secrets file not found or unreadable: %s\n' "$secrets_file" >&2
  exit 2
fi

# Count first, then extract into a variable: no step writes a matching line
# to a terminal or a file.
count="$(tr -d '\r' <"$secrets_file" | grep -cE '^[A-Za-z0-9]{64}$' || true)"
if [[ "$count" != "1" ]]; then
  printf 'with-token: expected one token line in %s, found %s\n' "$secrets_file" "${count:-0}" >&2
  exit 2
fi

HCLOUD_TOKEN="$(tr -d '\r' <"$secrets_file" | grep -E '^[A-Za-z0-9]{64}$')"
export HCLOUD_TOKEN
unset count secrets_file common_dir script_dir
exec "$@"
