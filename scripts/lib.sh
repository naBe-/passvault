# shellcheck shell=bash
# Shared helpers for the desktop scripts. They follow PASSWORD_STORE_DIR and
# GNUPGHOME like `pass` and `gpg` do, so tests (and you) can point them elsewhere.

die() { echo "${0##*/}: $*" >&2; exit 1; }

store_dir() { printf '%s' "${PASSWORD_STORE_DIR:-$HOME/.password-store}"; }

require_git_store() {
  local s; s="$(store_dir)"
  [[ -d "$s/.git" ]] || die "$s is not a git repository (run: pass git init)"
}

sgit() { git -C "$(store_dir)" "$@"; }

gpg_id_fprs() {  # the recipients listed in the store's top-level .gpg-id
  grep -v '^[[:space:]]*$' "$(store_dir)/.gpg-id"
}

# resolve_fpr ID: the primary fingerprint for a .gpg-id line (fingerprint, key id or email).
resolve_fpr() {
  gpg --batch --with-colons --list-keys -- "$1" 2>/dev/null | awk -F: '/^fpr/{print $10; exit}'
}

# enc_keyids FPR: the long key ids of the key's encryption-capable (sub)keys, one per line.
enc_keyids() {
  gpg --batch --with-colons --list-keys -- "$1" 2>/dev/null \
    | awk -F: '($1=="pub"||$1=="sub") && $12 ~ /e/ {print $5}'
}

# Only one .gpg-id (at the top) is supported by the recipient scripts.
refuse_nested_gpg_ids() {
  local nested
  nested="$(find "$(store_dir)" -mindepth 2 -name .gpg-id -not -path '*/.git/*' | head -5)"
  [[ -z "$nested" ]] || die "folders with their own .gpg-id are not supported here: $nested"
}
