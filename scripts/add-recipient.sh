#!/usr/bin/env bash
# Add a recipient (e.g. the phone key) to the vault and re-encrypt every entry to it.
# Usage: add-recipient.sh FINGERPRINT
# Signs the key locally (gpg asks for your key's passphrase) so pass accepts it, runs
# `pass init` with all recipients (re-encrypts and commits), then verifies.
# Safe to run again: if the key is already listed, it only completes the re-encryption.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
source "$here/lib.sh"
[[ $# -eq 1 && "$1" =~ ^[0-9A-Fa-f]{40}$ ]] || die "usage: add-recipient.sh FINGERPRINT (40 hex digits)"
new="${1^^}"
s="$(store_dir)"
[[ -f "$s/.gpg-id" ]] || die "$s/.gpg-id not found"
refuse_nested_gpg_ids
[[ "$(resolve_fpr "$new")" == "$new" ]] || die "key $new is not in your keyring (import its public key first)"

mapfile -t current < <(gpg_id_fprs)
listed=no
for r in "${current[@]}"; do
  [[ "$(resolve_fpr "$r")" == "$new" ]] && listed=yes
done

if [[ $listed == yes ]]; then
  if "$here/verify-recipients.sh" >/dev/null 2>&1; then
    echo "$new is already a recipient and every entry is encrypted to it"
    exit 0
  fi
  echo "$new is already listed; completing the re-encryption"
  pass init "${current[@]}"
else
  gpg --batch --yes --quick-lsign-key "$new"
  pass init "${current[@]}" "$new"
fi
"$here/verify-recipients.sh"
