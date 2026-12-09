#!/usr/bin/env bash
# Generate the demo password ON THE VM (h1 DN-h1.9, MAE-312/AC3).
#
#   ssh demo@<ip> 'bash -s' < deploy/demo-host/hcloud/new-password.sh          # client password
#   ssh demo@<ip> 'bash -s -- --qa' < deploy/demo-host/hcloud/new-password.sh  # QA password
#
# Writes the plaintext (32 hex chars) only to ~/.demo-password (or
# ~/.demo-password-qa with --qa), mode 0600, and the scrypt hash as
# DEMO_PASSWORD_HASH=scrypt:16384:8:1:<salt hex>:<hash hex> (with --qa:
# DEMO_QA_PASSWORD_HASH=...) into $DEMO_ROOT/.env (0600), replacing the
# previous line of that name and keeping every other line. The client form
# also drops any DEMO_QA_PASSWORD_HASH line, so rotating to a client password
# retires the QA password (DN-h1.9). Prints NEITHER the password NOR the hash: the
# operator reads the file in their own terminal and shares it out of band.
# deploy.sh (first run, --qa) and rotate-password.sh (client) call this and
# apply the hash; by hand, recreate the launcher (ends live sessions) with
# `docker compose --env-file .env --env-file dist/release.env up -d launcher`.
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
hash_key=DEMO_PASSWORD_HASH
if [[ "$mode" == qa ]]; then
  pw_file="$HOME/.demo-password-qa"
  hash_key=DEMO_QA_PASSWORD_HASH
fi
[[ -d "$demo_root" ]] || {
  echo "new-password: $demo_root does not exist" >&2
  exit 1
}

python3 - "$pw_file" "$demo_root/.env" "$hash_key" <<'PY'
import hashlib
import os
import secrets
import sys

pw_file, env_file, key = sys.argv[1:4]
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
line = f"{key}=scrypt:{N}:{R}:{P}:{salt.hex()}:{digest.hex()}\n"
# A client rotation also retires the QA password; --qa leaves the client hash.
drop = (f"{key}=", "DEMO_QA_PASSWORD_HASH=") if key == "DEMO_PASSWORD_HASH" else (f"{key}=",)

kept = []
if os.path.exists(env_file):
    with open(env_file) as fh:
        kept = [ln for ln in fh if not ln.startswith(drop)]
write_0600(pw_file, password + "\n")
write_0600(env_file, "".join(kept) + line)
PY

shown="~${USER:-demo}/${pw_file##*/}"
echo "password written to $shown; read it in your own terminal"
echo "$hash_key updated in $demo_root/.env; apply with: cd $demo_root && docker compose --env-file .env --env-file dist/release.env up -d launcher"
