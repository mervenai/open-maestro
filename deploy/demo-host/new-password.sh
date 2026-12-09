#!/usr/bin/env bash
# Generate a demo password without ever printing it (h1 H2/H3; plan DN-h1.9).
#
#   new-password.sh [--qa] [--env-file PATH] <password-file>
#
# - Writes a fresh 32-character password (128 bits, hex) to <password-file>, mode 0600.
#   Read it in your own terminal and share it out of band, never with the link.
# - Writes only its scrypt hash to the env file (default: .env next to this script,
#   mode 0600) as DEMO_PASSWORD_HASH, or DEMO_QA_PASSWORD_HASH with --qa (the QA
#   password is accepted alongside the client one; remove it after H4).
# - Prints neither the password nor the hash. Restart the launcher afterwards:
#   docker compose up -d launcher   (this ends live demo sessions)
set -euo pipefail
umask 077

usage() {
	echo "usage: $(basename "$0") [--qa] [--env-file PATH] <password-file>" >&2
	exit 2
}

var=DEMO_PASSWORD_HASH
env_file="$(cd "$(dirname "$0")" && pwd)/.env"
out=""
while [ $# -gt 0 ]; do
	case "$1" in
	--qa) var=DEMO_QA_PASSWORD_HASH ;;
	--env-file)
		[ $# -ge 2 ] || usage
		env_file="$2"
		shift
		;;
	-h | --help) usage ;;
	-*) usage ;;
	*)
		[ -z "$out" ] || usage
		out="$1"
		;;
	esac
	shift
done
[ -n "$out" ] || usage
command -v python3 >/dev/null || {
	echo "python3 is required" >&2
	exit 1
}
mkdir -p "$(dirname "$out")"

# Everything secret stays inside python3: never in argv, the environment or stdout.
python3 - "$out" "$env_file" "$var" <<'PY'
import hashlib
import os
import secrets
import sys

out, env_file, var = sys.argv[1:]
def write_private(path, text):
    """Create a fresh 0600 file (O_EXCL: never an old mode or a symlink), then rename."""
    tmp = f"{path}.tmp-{os.getpid()}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(text)
    os.replace(tmp, path)


password = secrets.token_hex(16)
write_private(out, password + "\n")

salt = secrets.token_bytes(16)
digest = hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1, dklen=32)
line = f"{var}=scrypt:16384:8:1:{salt.hex()}:{digest.hex()}"

lines = []
if os.path.exists(env_file):
    with open(env_file) as fh:
        lines = fh.read().splitlines()
lines = [x for x in lines if not x.startswith(f"{var}=")] + [line]
write_private(env_file, "\n".join(lines) + "\n")
PY

echo "password written to ${out}; read it in your own terminal"
echo "${var} updated in ${env_file}; apply with: docker compose up -d launcher"
