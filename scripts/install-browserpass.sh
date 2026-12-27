#!/usr/bin/env bash
# Install the browserpass build for this user (no sudo unless --chrome-system).
#
#   install-browserpass.sh [--build DIR] [--chrome-system] [--open-firefox]
#
#   - native host -> ~/.local/lib/passvault/browserpass-native
#   - native-messaging manifests for Chrome, Chromium (deb) and Firefox (deb or snap,
#     via ~/.mozilla), allowing only our own extension ids
#   - CRX/XPI copies -> ~/.local/share/passvault/
#   --chrome-system  write /usr/share/google-chrome/extensions/<id>.json through sudo, so
#                    Chrome installs the CRX itself (Linux external extension)
#   --open-firefox   open the signed XPI in Firefox, which asks you to add it
set -euo pipefail
die() { echo "${0##*/}: $*" >&2; exit 1; }

REPO="$(cd "$(dirname "$0")/.." && pwd)"
BUILD="$REPO/build/browserpass"
CHROME_SYSTEM=0 OPEN_FF=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --build) BUILD="$2"; shift 2 ;;
    --chrome-system) CHROME_SYSTEM=1; shift ;;
    --open-firefox) OPEN_FF=1; shift ;;
    *) die "unknown option $1" ;;
  esac
done
[[ -f "$BUILD/ids.env" && -x "$BUILD/browserpass-native" ]] \
  || die "no build in $BUILD: run scripts/build-browserpass.sh first"
CHROME_EXTENSION_ID="" FIREFOX_EXTENSION_ID="" EXTENSION_VERSION=""
while IFS='=' read -r k v; do
  case "$k" in CHROME_EXTENSION_ID|FIREFOX_EXTENSION_ID|EXTENSION_VERSION) printf -v "$k" '%s' "$v" ;; esac
done < "$BUILD/ids.env"
[[ "$CHROME_EXTENSION_ID" =~ ^[a-p]{32}$ ]] || die "bad Chrome extension id in $BUILD/ids.env"
[[ -n "$FIREFOX_EXTENSION_ID" && -n "$EXTENSION_VERSION" ]] || die "incomplete $BUILD/ids.env"

LIB="$HOME/.local/lib/passvault"
SHARE="$HOME/.local/share/passvault"
BIN="$LIB/browserpass-native"
NAME=com.github.browserpass.native
install -d "$LIB" "$SHARE"
install -m 0755 "$BUILD/browserpass-native" "$BIN"
install -m 0644 "$BUILD/browserpass.crx" "$SHARE/browserpass.crx"

chromium_manifest() {
  install -d "$1"
  jq -n --arg p "$BIN" --arg o "chrome-extension://$CHROME_EXTENSION_ID/" \
    '{name: "com.github.browserpass.native", description: "Browserpass native host (passvault build)",
      path: $p, type: "stdio", allowed_origins: [$o]}' > "$1/$NAME.json"
  echo "  $1/$NAME.json"
}
echo "Native host manifests:"
chromium_manifest "$HOME/.config/google-chrome/NativeMessagingHosts"
[[ -d "$HOME/.config/chromium" ]] && chromium_manifest "$HOME/.config/chromium/NativeMessagingHosts"
install -d "$HOME/.mozilla/native-messaging-hosts"
jq -n --arg p "$BIN" --arg id "$FIREFOX_EXTENSION_ID" \
  '{name: "com.github.browserpass.native", description: "Browserpass native host (passvault build)",
    path: $p, type: "stdio", allowed_extensions: [$id]}' > "$HOME/.mozilla/native-messaging-hosts/$NAME.json"
echo "  $HOME/.mozilla/native-messaging-hosts/$NAME.json"

EXT_DIR="${CHROME_EXTERNAL_DIR:-/usr/share/google-chrome/extensions}"
if [[ $CHROME_SYSTEM == 1 ]]; then
  tmp="$(mktemp)"
  trap 'rm -f "$tmp"' EXIT
  jq -n --arg c "$SHARE/browserpass.crx" --arg v "$EXTENSION_VERSION" \
    '{external_crx: $c, external_version: $v}' > "$tmp"
  ${SUDO-sudo} install -D -m 0644 "$tmp" "$EXT_DIR/$CHROME_EXTENSION_ID.json"
  echo "Chrome: wrote $EXT_DIR/$CHROME_EXTENSION_ID.json; restart Chrome to install the extension."
else
  echo "Chrome: to let Chrome install the extension, re-run with --chrome-system (writes one file with sudo),"
  echo "        or load $BUILD/chromium as an unpacked extension (chrome://extensions, Developer mode)."
fi

if [[ $OPEN_FF == 1 ]]; then
  [[ -f "$BUILD/browserpass-firefox.xpi" ]] \
    || die "no signed XPI: build with scripts/build-browserpass.sh --sign-firefox (Firefox release runs signed add-ons only)"
  install -m 0644 "$BUILD/browserpass-firefox.xpi" "$SHARE/browserpass-firefox.xpi"
  firefox "$SHARE/browserpass-firefox.xpi" &
  echo "Firefox: confirm 'Add' in the window that opens."
else
  echo "Firefox: re-run with --open-firefox after a --sign-firefox build."
fi
