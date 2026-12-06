#!/bin/sh
# e3 S3 QA seed (X-5, MAE-294): a LOCAL bare repo as an agents source, so Sync
# now runs with no network on a scratch console (plan §1.2).
#
#   sh tests/fixtures/e3-qa/s3-make-source.sh "$H"
#
# Creates "$H/qa-source.git" (one agent, qa-newbie, under agents/) and writes
# "$H/.open-maestro/sources.yaml" naming it as agents source "qa-team" (no
# default GitHub skill source, so nothing reaches the network). Prints the
# bare repo path. Re-running replaces both. Refuses an empty argument, a
# missing directory and the account's real home (critique #16).
set -eu
H="${1:?usage: s3-make-source.sh <scratch HOME>}"
H_REAL=$(cd "$H" 2>/dev/null && pwd -P) || { echo "s3-make-source: $H is not a directory" >&2; exit 2; }
for real in "$(eval echo "~$(id -un)")" "$HOME"; do
  if [ "$H_REAL" = "$(cd "$real" 2>/dev/null && pwd -P)" ] || [ "$H_REAL" = / ]; then
    echo "s3-make-source: refusing to write into $H (your real home); pass a scratch dir" >&2
    exit 2
  fi
done
work="$H/qa-source-work"
bare="$H/qa-source.git"
rm -rf "$work" "$bare"
mkdir -p "$work/agents" "$H/.open-maestro"
cat > "$work/agents/qa-newbie.md" <<'EOF'
---
id: qa-newbie
name: QA Newbie
role: analyst
description: Added by the X-5 local source; listed only after Sync now.
---

Answer briefly.
EOF
git -C "$work" init -q
git -C "$work" symbolic-ref HEAD refs/heads/main
git -C "$work" add .
git -C "$work" -c user.email=qa@example.invalid -c user.name=QA commit -qm "qa-newbie"
git clone -q --bare "$work" "$bare"
rm -rf "$work"
cat > "$H/.open-maestro/sources.yaml" <<EOF
sources:
- name: qa-team
  url: $bare
  kind: agents
  subdir: agents
EOF
echo "$bare"
