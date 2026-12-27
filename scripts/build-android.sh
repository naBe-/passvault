#!/usr/bin/env bash
# Build Android-Password-Store (free flavour, release) from forks/, signed with your own key.
#
#   build-android.sh [--out DIR] [--low-memory]
#
# --low-memory: one Gradle worker, no parallel tasks, Kotlin compiled inside Gradle
#               (no separate daemon), one 2.5 GiB heap. Slower, for machines short on RAM.
#
# The first run creates ~/.config/passvault/android/release.jks and keystore.properties (0600).
# Back them up: an update must be signed with the same key, or the app has to be
# reinstalled (which wipes its settings and keys on the phone).
set -euo pipefail
die() { echo "${0##*/}: $*" >&2; exit 1; }

REPO="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$REPO/build/android"
LOW_MEM=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --out) OUT="$2"; shift 2 ;;
    --low-memory) LOW_MEM=1; shift ;;
    *) die "unknown option $1" ;;
  esac
done

export ANDROID_HOME="${ANDROID_HOME:-$HOME/Android/Sdk}"
[[ -d "$ANDROID_HOME" ]] || die "Android SDK not found at $ANDROID_HOME (set ANDROID_HOME)"
# Gradle 8.10 runs on JDK 17-23 and needs a full JDK (with javac), not a JRE. The app
# asks for a JDK 17 toolchain, which Gradle provisions into ~/.gradle/jdks if missing.
if [[ -z "${PASSVAULT_JAVA_HOME:-}" ]]; then
  for want in 21 17; do
    for root in ${PASSVAULT_JVM_DIRS:-/usr/lib/jvm ${GRADLE_USER_HOME:-$HOME/.gradle}/jdks}; do
      for j in "$root"/*; do
        [[ -x "$j/bin/javac" && -x "$j/bin/java" ]] || continue
        [[ "$(basename "$j")" =~ (^|[^0-9])$want([^0-9]|$) ]] || continue
        PASSVAULT_JAVA_HOME="$j"; break 3
      done
    done
  done
fi
[[ -n "${PASSVAULT_JAVA_HOME:-}" ]] \
  || die "a full JDK 21 or 17 is required (sudo apt install openjdk-21-jdk-headless), or set PASSVAULT_JAVA_HOME"
export JAVA_HOME="$PASSVAULT_JAVA_HOME"

CFG="$HOME/.config/passvault/android"
mkdir -p "$CFG" && chmod 700 "$CFG"
if [[ ! -f "$CFG/keystore.properties" ]]; then
  umask 077
  KS_PASS="$(openssl rand -hex 16)"
  export KS_PASS
  "$JAVA_HOME/bin/keytool" -genkeypair -keystore "$CFG/release.jks" -storetype PKCS12 -alias passvault \
    -keyalg RSA -keysize 4096 -validity 10000 -dname "CN=passvault" \
    -storepass:env KS_PASS -keypass:env KS_PASS >/dev/null 2>&1 || die "keytool failed"
  printf 'storeFile=%s\nstorePassword=%s\nkeyAlias=passvault\nkeyPassword=%s\n' \
    "$CFG/release.jks" "$KS_PASS" "$KS_PASS" > "$CFG/keystore.properties"
  unset KS_PASS
  umask 022
  echo "Created the signing key $CFG/release.jks — back up that folder."
fi
chmod 600 "$CFG/release.jks" "$CFG/keystore.properties"

APS="$REPO/forks/Android-Password-Store"
[[ -e "$APS/.git" ]] || git -C "$REPO" submodule update --init forks/Android-Password-Store
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
git -C "$APS" archive HEAD | tar -x -C "$WORK"
# passvault's own changes to the app, applied to the copy in name order (the fork stays
# pristine, so moving the pin needs no merge; a patch that stops applying stops the build).
PATCHES="${PASSVAULT_APS_PATCHES:-$REPO/patches/android-password-store}"
for p in "$PATCHES"/*.patch; do
  [[ -e "$p" ]] || continue
  (cd "$WORK" && git apply --whitespace=nowarn "$p") \
    || die "patch ${p##*/} no longer applies to forks/Android-Password-Store; update it for the new pin"
  echo "applied ${p##*/}"
done
install -m 0600 "$CFG/keystore.properties" "$WORK/keystore.properties"
if [[ $LOW_MEM == 1 ]]; then
  # Later keys win when Gradle reads gradle.properties; the fork's own file is untouched.
  cat >> "$WORK/gradle.properties" <<'PROPS'

# passvault build-android.sh --low-memory
org.gradle.parallel=false
org.gradle.workers.max=1
org.gradle.vfs.watch=false
kotlin.compiler.execution.strategy=in-process
org.gradle.jvmargs=-Xmx2560m -XX:MaxMetaspaceSize=768m -XX:+UseSerialGC -Dfile.encoding=UTF-8
PROPS
fi

echo "Building APK (the first build downloads Gradle, a JDK 17 and SDK parts; it takes a while)…"
(cd "$WORK" && "${GRADLEW:-./gradlew}" --no-daemon :app:assembleFreeRelease)
apk="$(find "$WORK/app/build/outputs/apk/free/release" -name '*.apk' | head -1)"
[[ -n "$apk" ]] || die "Gradle produced no APK"
mkdir -p "$OUT"
install -m 0644 "$apk" "$OUT/passvault-aps-free.apk"
(cd "$OUT" && sha256sum passvault-aps-free.apk > passvault-aps-free.apk.sha256)
echo "Built $OUT/passvault-aps-free.apk — install with scripts/install-android.sh"
