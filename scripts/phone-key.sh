#!/usr/bin/env bash
# Generate the dedicated phone key and hand its private half to the phone.
#  - generated in a throwaway keyring, protected by its own passphrase (pinentry);
#  - only the public key is imported into your keyring;
#  - the private key goes to the phone with `adb push`, then is deleted from the
#    phone's Download folder and shredded here, also when anything fails.
# Usage: phone-key.sh [--name NAME] [--no-adb]
# Prints PHONE_FPR=<fingerprint> as the last line.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
source "$here/lib.sh"

name="S24"; use_adb=yes
while [[ $# -gt 0 ]]; do
  case "$1" in
    --name) name="$2"; shift 2 ;;
    --no-adb) use_adb=no; shift ;;
    *) die "unknown argument: $1" ;;
  esac
done
[[ "$name" =~ ^[A-Za-z0-9\ ._-]{1,40}$ ]] || die "bad --name"
phone_path=/sdcard/Download/passvault-phone.asc

work="$(mktemp -d)"   # 0700
chmod 700 "$work"
secret="$work/phone-secret.asc"
pushed=no; done_ok=no; fpr=""
cleanup() {
  [[ -f "$secret" ]] && shred -u "$secret" 2>/dev/null || rm -f "$secret"
  if [[ $pushed == yes ]]; then  # also after Ctrl+C, a closed terminal or a partial push
    adb shell rm -f "$phone_path" >/dev/null 2>&1 \
      || echo "warning: could not delete $phone_path on the phone; delete it by hand" >&2
  fi
  if [[ $done_ok == no && -n "$fpr" ]]; then  # no orphan "passvault phone" keys after a failure
    gpg --batch --yes --delete-keys "$fpr" >/dev/null 2>&1 || true
  fi
  GNUPGHOME="$work/gnupg" gpgconf --kill all 2>/dev/null || true
  rm -rf "$work"
}
trap cleanup EXIT
trap 'exit 130' INT TERM HUP
echo "working in $work" >&2
mkdir -m 700 "$work/gnupg"
pgpg() { gpg --homedir "$work/gnupg" "$@"; }

# Passphrase: pinentry normally; tests pass it on a file descriptor.
pass_args=()
if [[ -n "${PHONE_KEY_PASSPHRASE_FD:-}" ]]; then
  IFS= read -r passphrase <&"$PHONE_KEY_PASSPHRASE_FD" || true
  [[ -n "$passphrase" ]] || die "the phone key needs a passphrase"
  pass_args=(--batch --pinentry-mode loopback --passphrase-fd 0)
  pgpg_p() { pgpg "${pass_args[@]}" "$@" <<<"$passphrase"; }
else
  pgpg_p() { pgpg "$@"; }
  echo "You will be asked for a NEW passphrase for the phone key (it stays on the phone)." >&2
fi

uid="passvault phone ($name)"
pgpg_p --quiet --quick-gen-key "$uid" ed25519 sign never
fpr="$(pgpg --batch --with-colons --list-keys "$uid" | awk -F: '/^fpr/{print $10; exit}')"
[[ "$fpr" =~ ^[0-9A-F]{40}$ ]] || die "key generation failed"
pgpg_p --quiet --quick-add-key "$fpr" cv25519 encr never

pgpg --armor --export "$fpr" | gpg --batch --quiet --import
( umask 077; pgpg_p --armor --export-secret-keys "$fpr" > "$secret" )
[[ -s "$secret" ]] || die "exporting the secret key failed"
# The phone key must be passphrase-protected (pinentry lets you confirm an empty one).
packets="$(pgpg --list-packets "$secret" 2>/dev/null)"
if grep -q 'checksum:' <<<"$packets" || ! grep -q 'protected' <<<"$packets"; then
  die "the phone key has no passphrase; run again and set one"
fi

if [[ $use_adb == yes ]]; then
  pushed=yes
  adb push "$secret" "$phone_path" >/dev/null \
    || die "adb push failed (phone connected, USB debugging allowed?). The key was deleted; re-run, or use --no-adb to copy it another way."
  echo "On the phone: Password Store app → Settings → import OpenPGP key → Download/passvault-phone.asc" >&2
  echo "Press Enter once it is imported (the file is then deleted from the phone)." >&2
  read -r _ || true
else
  echo "Private key file: $secret" >&2
  echo "Copy it to the phone yourself and import it, then press Enter (it is then shredded here)." >&2
  read -r _ || true
fi

done_ok=yes
echo "Phone key: $fpr"
echo "Next: scripts/add-recipient.sh $fpr"
echo "PHONE_FPR=$fpr"
