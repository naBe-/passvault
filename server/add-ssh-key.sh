#!/usr/bin/env bash
# Allow an SSH public key to push/pull as user `git` (git-shell only, no forwarding).
# Usage: add-ssh-key.sh "ssh-ed25519 AAAA... comment"
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
source "$here/lib.sh"
require_root
[[ $# -eq 1 ]] || die 'usage: add-ssh-key.sh "ssh-ed25519 AAAA... comment"'
key="$1"
[[ "$key" != *$'\n'* ]] || die "one key line only"
[[ "$key" =~ ^(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp(256|384|521))\ [A-Za-z0-9+/=]+(\ [^[:cntrl:]]*)?$ ]] \
  || die "not an SSH public key line (options are added by this script, not accepted)"
read -r _ blob _ <<<"$key"
home="$(getent passwd git | cut -d: -f6)"
[[ -n "$home" ]] || die "user git does not exist (run install-pi.sh first)"
install -d -o git -g git -m 700 "$home/.ssh"
ak="$home/.ssh/authorized_keys"
touch "$ak"; chown git:git "$ak"; chmod 600 "$ak"
if grep -qF " $blob" "$ak"; then
  echo "key already present"
  exit 0
fi
echo "no-port-forwarding,no-X11-forwarding,no-agent-forwarding,no-pty $key" >> "$ak"
echo "key added"
