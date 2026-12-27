#!/usr/bin/env bash
# Remove a recipient (e.g. a lost phone) and re-encrypt every entry without it.
# Usage: remove-recipient.sh FINGERPRINT
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
source "$here/lib.sh"
[[ $# -eq 1 && "$1" =~ ^[0-9A-Fa-f]{40}$ ]] || die "usage: remove-recipient.sh FINGERPRINT (40 hex digits)"
gone="${1^^}"
s="$(store_dir)"
[[ -f "$s/.gpg-id" ]] || die "$s/.gpg-id not found"
refuse_nested_gpg_ids

mapfile -t current < <(gpg_id_fprs)
keep=(); found=no
for r in "${current[@]}"; do
  if [[ "${r^^}" == "$gone" || "$(resolve_fpr "$r")" == "$gone" ]]; then found=yes; else keep+=("$r"); fi
done
if [[ $found == no ]]; then
  # Already gone from .gpg-id: finish an interrupted earlier run if entries still use it.
  "$here/verify-recipients.sh" >/dev/null 2>&1 && die "$gone is not a recipient in .gpg-id"
  echo "$gone is no longer in .gpg-id; completing the re-encryption"
fi
[[ ${#keep[@]} -gt 0 ]] || die "refusing to remove the last recipient"

pass init "${keep[@]}"
"$here/verify-recipients.sh"
cat <<MSG

Removed $gone from the vault.
- If this was a device, also run on the Pi: remove-http-user.sh <that device's user>
- Old ciphertext stays in git history, encrypted to this key: rotate any secret that matters.
MSG
