#!/usr/bin/env bash
# Check that every entry is encrypted to exactly the recipients in .gpg-id. Reads only
# the packet headers (no decryption, no passphrase). Prints "MISSING <entry> <recipient>"
# per missing recipient and "EXTRA <entry> <keyid>" per key that is not (or no longer)
# in .gpg-id, e.g. a removed phone; exits 1 if there is any.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
source "$here/lib.sh"
s="$(store_dir)"
[[ -f "$s/.gpg-id" ]] || die "$s/.gpg-id not found"
refuse_nested_gpg_ids

declare -A ids=()   # recipient line -> space-separated encryption key ids
mapfile -t recipients < <(gpg_id_fprs)
for r in "${recipients[@]}"; do
  fpr="$(resolve_fpr "$r")"
  [[ -n "$fpr" ]] || die "recipient $r from .gpg-id is not in your keyring"
  ids[$r]="$(enc_keyids "$fpr" | tr '\n' ' ')"
  [[ -n "${ids[$r]// /}" ]] || die "recipient $r has no encryption key"
done
allowed=" ${ids[*]} "

missing=0; count=0
while IFS= read -r -d '' f; do
  count=$((count + 1))
  rel="${f#"$s"/}"; rel="${rel%.gpg}"
  have="$(gpg --batch --pinentry-mode cancel --list-packets -- "$f" 2>/dev/null \
          | sed -n 's/^:pubkey enc packet:.* keyid \([0-9A-Fa-f]\{16\}\).*/\1/p' | tr 'a-f' 'A-F' || true)"
  for r in "${recipients[@]}"; do
    ok=no
    for k in ${ids[$r]}; do
      grep -qx "$k" <<<"$have" && { ok=yes; break; }
    done
    if [[ $ok == no ]]; then
      echo "MISSING $rel $r"
      missing=$((missing + 1))
    fi
  done
  for k in $have; do
    if [[ "$allowed" != *" $k "* ]]; then
      echo "EXTRA $rel $k"
      missing=$((missing + 1))
    fi
  done
done < <(find "$s" -name '*.gpg' -not -path '*/.git/*' -print0 | sort -z)

if [[ $missing -gt 0 ]]; then
  echo "$missing gap(s) in $count entries; fix with: pass init $(echo "${recipients[@]}")" >&2
  exit 1
fi
echo "all $count entries are encrypted to all ${#recipients[@]} recipient(s)"
