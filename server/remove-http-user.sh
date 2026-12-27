#!/usr/bin/env bash
# Revoke an HTTPS user of the sync remote. Usage: remove-http-user.sh NAME
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
source "$here/lib.sh"
require_root
[[ $# -eq 1 && "$1" =~ ^[a-z][a-z0-9_-]{0,31}$ ]] || die "usage: remove-http-user.sh NAME"
users="$PASSVAULT_USERS"
grep -q "^$1:" "$users" || die "no such user: $1"
tmp="$(mktemp "$users.XXXXXX")"
grep -v "^$1:" "$users" > "$tmp" || true
chown root:"$(nginx_group)" "$tmp"; chmod 640 "$tmp"
mv "$tmp" "$users"
echo "user $1 removed"
