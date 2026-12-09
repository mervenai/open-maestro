#!/usr/bin/env bash
# Generate the demo password ON THE VM (h1 DN-h1.9, MAE-312/AC3).
#
#   ssh demo@<ip> 'bash -s' < deploy/demo-host/hcloud/new-password.sh          # client password
#   ssh demo@<ip> 'bash -s -- --qa' < deploy/demo-host/hcloud/new-password.sh  # QA password
#
# Writes the plaintext (32 hex chars) only to ~/.demo-password (or
# ~/.demo-password-qa with --qa), mode 0600, and the scrypt hash as
# DEMO_PASSWORD_HASH=scrypt:16384:8:1:<salt hex>:<hash hex> into
# $DEMO_ROOT/.env (0600), replacing any previous DEMO_PASSWORD_HASH line and
# keeping every other line. Prints NEITHER the password NOR the hash: the
# operator reads the file in their own terminal and shares it out of band.
# The new hash becomes active on `docker compose up -d launcher` (ends live
# sessions).
set +x
set -euo pipefail
umask 077

mode=client
case "${1:-}" in
  "") ;;
  --qa) mode=qa ;;
  *)
    echo "usage: new-password.sh [--qa]" >&2
    exit 64
    ;;
esac

demo_root="${DEMO_ROOT:-/opt/maestro-demo}"
pw_file="$HOME/.demo-password"
[[ "$mode" == qa ]] && pw_file="$HOME/.demo-password-qa"
[[ -d "$demo_root" ]] || {
  echo "new-password: $demo_root does not exist" >&2
  exit 1
}

python3 - "$pw_file" "$demo_root/.env" <<'PY'
import hashlib
import os
import secrets
import sys

pw_file, env_file = sys.argv[1], sys.argv[2]
N, R, P = 16384, 8, 1


def write_0600(path: str, text: str) -> None:
    tmp = f"{path}.tmp-{os.getpid()}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(text)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


password = secrets.token_hex(16)  # 32 chars, no +/=
salt = secrets.token_bytes(16)
digest = hashlib.scrypt(password.encode(), salt=salt, n=N, r=R, p=P, dklen=32)
line = f"DEMO_PASSWORD_HASH=scrypt:{N}:{R}:{P}:{salt.hex()}:{digest.hex()}\n"

kept = []
if os.path.exists(env_file):
    with open(env_file) as fh:
        kept = [ln for ln in fh if not ln.startswith("DEMO_PASSWORD_HASH=")]
write_0600(pw_file, password + "\n")
write_0600(env_file, "".join(kept) + line)
PY

shown="~${USER:-demo}/${pw_file##*/}"
echo "password written to $shown; read it in your own terminal"
echo "hash updated in $demo_root/.env; apply with: cd $demo_root && docker compose up -d launcher"
