#!/usr/bin/env bash
# Install (or update) the Password Store APK on the phone over adb.
#
#   install-android.sh [--apk FILE]
#
# Needs exactly one phone with USB debugging allowed (or ANDROID_SERIAL set).
set -euo pipefail
die() { echo "${0##*/}: $*" >&2; exit 1; }

REPO="$(cd "$(dirname "$0")/.." && pwd)"
APK="$REPO/build/android/passvault-aps-free.apk"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --apk) APK="$2"; shift 2 ;;
    *) die "unknown option $1" ;;
  esac
done
[[ -f "$APK" ]] || die "no APK at $APK: run scripts/build-android.sh first"
command -v adb >/dev/null || die "adb is required (Android SDK platform-tools)"

if [[ -z "${ANDROID_SERIAL:-}" ]]; then
  list="$(adb devices | tail -n +2)"
  if grep -q $'\tunauthorized' <<<"$list"; then
    die "the phone has not allowed this computer: unlock it and allow USB debugging"
  fi
  n="$(grep -c $'\tdevice$' <<<"$list" || true)"
  [[ "$n" -ge 1 ]] || die "no phone found: connect it by USB and enable USB debugging (Developer options)"
  [[ "$n" -eq 1 ]] || die "several devices connected: pick one with ANDROID_SERIAL=<serial> (see: adb devices)"
fi

out="$(adb install -r "$APK" 2>&1)" || {
  if grep -q INSTALL_FAILED_UPDATE_INCOMPATIBLE <<<"$out"; then
    die "the phone has a Password Store app signed with a different key (e.g. the Play Store build).
Export anything you need from it, uninstall it on the phone, then run this again."
  fi
  die "adb install failed: $out"
}
echo "Installed $(basename "$APK"). Next: docs/devices.md › Phone."
