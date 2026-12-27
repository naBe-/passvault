#!/usr/bin/env bash
# Manage the forked upstream apps under forks/ (git submodules).
#
#   forks.sh status                 pin and remotes of every fork
#   forks.sh use-fork NAME URL      point forks/NAME at your fork; the old URL stays as `upstream`
#   forks.sh publish NAME [BRANCH]  push the pinned commit (and its tags) to your fork (default branch: passvault)
#   forks.sh pin NAME REF           move the pin to an upstream tag/commit and stage it for commit
#
# The fork sources are never edited: builds patch copies, so moving a pin needs no merge.
set -euo pipefail
die() { echo "${0##*/}: $*" >&2; exit 1; }

REPO="${PASSVAULT_REPO:-$(cd "$(dirname "$0")/.." && pwd)}"
cd "$REPO"

sub_path() {
  local p="forks/$1"
  git config -f .gitmodules --get "submodule.$p.path" >/dev/null 2>&1 || die "no fork named $1 (see: forks.sh status)"
  [[ -e "$p/.git" ]] || git submodule update --init -- "$p"
  printf '%s' "$p"
}

cmd_status() {
  local p
  for p in $(git config -f .gitmodules --get-regexp '^submodule\..*\.path$' | awk '{print $2}'); do
    printf '%s\n' "${p#forks/}"
    if [[ -e "$p/.git" ]]; then
      printf '  pin:      %s (%s)\n' "$(git -C "$p" rev-parse --short HEAD)" \
        "$(git -C "$p" describe --tags --always 2>/dev/null)"
      printf '  origin:   %s\n' "$(git -C "$p" remote get-url origin 2>/dev/null || echo -)"
      printf '  upstream: %s\n' "$(git -C "$p" remote get-url upstream 2>/dev/null || echo "- (origin is upstream)")"
    else
      printf '  not checked out (git submodule update --init %s)\n' "$p"
    fi
  done
}

cmd_use_fork() {
  [[ $# -eq 2 ]] || die "usage: use-fork NAME URL"
  local p; p="$(sub_path "$1")"
  if ! git -C "$p" remote get-url upstream >/dev/null 2>&1; then
    git -C "$p" remote rename origin upstream
  fi
  if git -C "$p" remote get-url origin >/dev/null 2>&1; then
    git -C "$p" remote set-url origin "$2"
  else
    git -C "$p" remote add origin "$2"
  fi
  git submodule set-url -- "$p" "$2"
  echo "forks/$1 now uses $2 (upstream kept). Commit .gitmodules to record it."
  echo "Push the pinned code there with: ${0##*/} publish $1"
}

cmd_publish() {
  [[ $# -ge 1 && $# -le 2 ]] || die "usage: publish NAME [BRANCH]"
  local p branch="${2:-passvault}"; p="$(sub_path "$1")"
  git -C "$p" remote get-url upstream >/dev/null 2>&1 || die "forks/$1 has no fork yet: run use-fork first"
  git -C "$p" push origin "HEAD:refs/heads/$branch"
  local tags; tags="$(git -C "$p" tag --points-at HEAD)"
  if [[ -n "$tags" ]]; then
    # shellcheck disable=SC2086
    git -C "$p" push origin $(printf 'refs/tags/%s ' $tags)
  fi
}

cmd_pin() {
  [[ $# -eq 2 ]] || die "usage: pin NAME REF"
  local p remote; p="$(sub_path "$1")"
  remote=upstream
  git -C "$p" remote get-url upstream >/dev/null 2>&1 || remote=origin
  git -C "$p" fetch --tags "$remote"
  git -C "$p" checkout -q --detach "$2"
  git add -- "$p"
  echo "forks/$1 pinned to $(git -C "$p" describe --tags --always). Rebuild, test, then commit."
}

[[ $# -ge 1 ]] || die "usage: status | use-fork NAME URL | publish NAME [BRANCH] | pin NAME REF"
c="$1"; shift
case "$c" in
  status) cmd_status ;;
  use-fork) cmd_use_fork "$@" ;;
  publish) cmd_publish "$@" ;;
  pin) cmd_pin "$@" ;;
  *) die "unknown command $c" ;;
esac
