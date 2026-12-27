#!/usr/bin/env bash
# Build browserpass from the pinned forks: native host, Chromium CRX and Firefox XPI.
#
#   build-browserpass.sh [--out DIR] [--sign-firefox]
#
# Builds in copies (git archive), so forks/ stays pristine. Our only changes:
#   - the Chromium manifest's "key" becomes our own public key (stable extension id),
#   - the Firefox add-on id becomes a per-user GUID (upstream's id is taken on AMO).
# Signing material lives in ~/.config/passvault/browserpass (0700): chrome-key.pem, firefox-id.
# --sign-firefox signs the XPI on AMO's unlisted channel; it needs AMO_JWT_ISSUER and
# AMO_JWT_SECRET (an API key from addons.mozilla.org) in the environment.
set -euo pipefail
die() { echo "${0##*/}: $*" >&2; exit 1; }

REPO="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$REPO/build/browserpass"
SIGN=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --out) OUT="$2"; shift 2 ;;
    --sign-firefox) SIGN=1; shift ;;
    *) die "unknown option $1" ;;
  esac
done
if [[ $SIGN == 1 ]]; then
  [[ -n "${AMO_JWT_ISSUER:-}" && -n "${AMO_JWT_SECRET:-}" ]] \
    || die "--sign-firefox needs AMO_JWT_ISSUER and AMO_JWT_SECRET (addons.mozilla.org › Developer Hub › API keys)"
fi
for t in git make jq openssl zip; do command -v "$t" >/dev/null || die "$t is required"; done
CHROME="${CHROME:-$(command -v google-chrome-stable || command -v google-chrome || command -v chromium || command -v chromium-browser || true)}"
[[ -n "$CHROME" ]] || die "Chrome or Chromium is needed to pack the CRX (set CHROME=...)"

CFG="$HOME/.config/passvault/browserpass"
mkdir -p "$CFG" && chmod 700 "$CFG"
umask 077
[[ -f "$CFG/chrome-key.pem" ]] || openssl genrsa -out "$CFG/chrome-key.pem" 2048 2>/dev/null
[[ -f "$CFG/firefox-id" ]] || printf '{%s}\n' "$(cat /proc/sys/kernel/random/uuid)" > "$CFG/firefox-id"
chmod 600 "$CFG/chrome-key.pem" "$CFG/firefox-id"
umask 022

PUBKEY="$(openssl rsa -in "$CFG/chrome-key.pem" -pubout -outform DER 2>/dev/null | base64 -w0)"
CHROME_ID="$(printf '%s' "$PUBKEY" | base64 -d | sha256sum | cut -c1-32 | tr '0-9a-f' 'a-p')"
FIREFOX_ID="$(cat "$CFG/firefox-id")"

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
for f in browserpass-native browserpass-extension; do
  [[ -e "$REPO/forks/$f/.git" ]] || git -C "$REPO" submodule update --init "forks/$f"
  mkdir -p "$WORK/$f"
  git -C "$REPO/forks/$f" archive HEAD | tar -x -C "$WORK/$f"
done

# yarn classic through corepack, without a global install
mkdir -p "$WORK/bin"
printf '#!/bin/sh\nexec corepack yarn@1.22.22 "$@"\n' > "$WORK/bin/yarn"
chmod +x "$WORK/bin/yarn"
export PATH="$WORK/bin:$PATH"

echo "Building native host…"
make -C "$WORK/browserpass-native" browserpass
echo "Building extension…"
make -C "$WORK/browserpass-extension" chromium firefox

EXT="$WORK/browserpass-extension"
VERSION="$(jq -r .version "$EXT/src/package.json")"
jq --arg k "$PUBKEY" '.key = $k' "$EXT/chromium/manifest.json" > "$WORK/m" && mv "$WORK/m" "$EXT/chromium/manifest.json"
jq --arg id "$FIREFOX_ID" '.browser_specific_settings.gecko.id = $id' "$EXT/firefox/manifest.json" > "$WORK/m" \
  && mv "$WORK/m" "$EXT/firefox/manifest.json"

echo "Packing CRX…"
"$CHROME" --headless=new --disable-gpu --no-first-run --user-data-dir="$WORK/chrome-profile" \
  --pack-extension="$EXT/chromium" --pack-extension-key="$CFG/chrome-key.pem" >/dev/null 2>&1 || true
[[ -f "$EXT/chromium.crx" ]] || die "Chrome did not produce a CRX"

mkdir -p "$OUT"
rm -rf "$OUT/chromium" "$OUT/firefox"
cp "$WORK/browserpass-native/browserpass" "$OUT/browserpass-native"
install -m 0644 "$EXT/chromium.crx" "$OUT/browserpass.crx"
cp -r "$EXT/chromium" "$EXT/firefox" "$OUT/"
rm -f "$OUT/browserpass-firefox-unsigned.xpi"
(cd "$EXT/firefox" && zip -qr -X "$OUT/browserpass-firefox-unsigned.xpi" .)

if [[ $SIGN == 1 ]]; then
  echo "Signing XPI on addons.mozilla.org (unlisted)…"
  WEB_EXT_API_KEY="$AMO_JWT_ISSUER" WEB_EXT_API_SECRET="$AMO_JWT_SECRET" \
    npx --yes web-ext@8 sign --channel unlisted --source-dir "$EXT/firefox" --artifacts-dir "$WORK/signed"
  signed="$(find "$WORK/signed" -name '*.xpi' | head -1)"
  [[ -n "$signed" ]] || die "web-ext produced no signed XPI"
  cp "$signed" "$OUT/browserpass-firefox.xpi"
fi

printf 'CHROME_EXTENSION_ID=%s\nFIREFOX_EXTENSION_ID=%s\nEXTENSION_VERSION=%s\n' \
  "$CHROME_ID" "$FIREFOX_ID" "$VERSION" > "$OUT/ids.env"
echo "Built into $OUT (Chrome id $CHROME_ID, Firefox id $FIREFOX_ID)."
