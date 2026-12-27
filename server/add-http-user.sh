#!/usr/bin/env bash
# Add (or reset) an HTTPS user for the sync remote, e.g. one per device.
# Usage: add-http-user.sh [--password-stdin] NAME
#   default: generate a 32-character password and print it once
#   --password-stdin: read the password from stdin instead
# The password only ever reaches `openssl passwd -stdin` on stdin (never argv). nginx
# reads the users file on each request, so no reload is needed.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
source "$here/lib.sh"
require_root

from_stdin=no
[[ "${1:-}" == --password-stdin ]] && { from_stdin=yes; shift; }
[[ $# -eq 1 ]] || die "usage: add-http-user.sh [--password-stdin] NAME"
name="$1"
[[ "$name" =~ ^[a-z][a-z0-9_-]{0,31}$ ]] || die "bad user name (a-z, 0-9, _ -, max 32, starts with a letter)"

if [[ $from_stdin == yes ]]; then
  IFS= read -r password || true
  [[ ${#password} -ge 8 ]] || die "password too short (min 8)"
else
  # 1 KiB of randomness gives ~250 alphanumerics; no early-closing pipe (pipefail).
  pool="$(head -c 1024 /dev/urandom | LC_ALL=C tr -dc 'A-Za-z0-9')"
  [[ ${#pool} -ge 32 ]] || die "not enough randomness"
  password="${pool:0:32}"
fi
hash="$(openssl passwd -6 -stdin <<<"$password")"
[[ "$hash" == \$6\$* ]] || die "hashing failed"

users="$PASSVAULT_USERS"
[[ -e "$users" ]] || die "run install-pi.sh first"
tmp="$(mktemp "$users.XXXXXX")"
{ grep -v "^${name}:" "$users" || true; echo "$name:$hash"; } > "$tmp"
chown root:"$(nginx_group)" "$tmp"; chmod 640 "$tmp"
mv "$tmp" "$users"

if [[ $from_stdin == no ]]; then
  printf 'user: %s\npassword: %s\n' "$name" "$password"
  echo "(shown once; store it in the device's app — it is not kept anywhere in clear)" >&2
else
  echo "user $name set"
fi
