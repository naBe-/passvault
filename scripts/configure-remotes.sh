#!/usr/bin/env bash
# Make the Pi the store's primary remote (`origin`) and keep the previous origin
# as `mirror`. Pushes the full history to an empty Pi. Safe to run again.
# Usage: configure-remotes.sh PI_URL [MIRROR_URL]
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
source "$here/lib.sh"

[[ $# -ge 1 && $# -le 2 ]] || die "usage: configure-remotes.sh PI_URL [MIRROR_URL]"
pi_url="$1"; mirror_url="${2:-}"
require_git_store
[[ -z "$(sgit status --porcelain)" ]] || die "the store has uncommitted changes; commit or remove them first"
branch="$(sgit symbolic-ref --short HEAD)" || die "the store is not on a branch"

# Check the Pi before changing anything.
pi_has_branch=no
if sgit ls-remote --exit-code --heads "$pi_url" "$branch" >/dev/null 2>&1; then
  pi_has_branch=yes
  sgit fetch -q "$pi_url" "$branch"
  sgit merge-base HEAD FETCH_HEAD >/dev/null 2>&1 \
    || die "the Pi's $branch has unrelated history; refusing to mix it with this store"
else
  sgit ls-remote "$pi_url" >/dev/null 2>&1 || die "cannot reach $pi_url"
fi

current_origin="$(sgit remote get-url origin 2>/dev/null || true)"
if [[ -n "$current_origin" && "$current_origin" != "$pi_url" ]]; then
  if sgit remote get-url mirror >/dev/null 2>&1; then
    sgit remote remove origin
  else
    sgit remote rename origin mirror
    echo "kept the previous origin as 'mirror': $current_origin"
  fi
fi
sgit remote get-url origin >/dev/null 2>&1 || sgit remote add origin "$pi_url"
if [[ -n "$mirror_url" ]]; then
  if sgit remote get-url mirror >/dev/null 2>&1; then
    sgit remote set-url mirror "$mirror_url"
  else
    sgit remote add mirror "$mirror_url"
  fi
fi

if [[ $pi_has_branch == no ]]; then
  echo "pushing the store's history to the Pi…"
  sgit push -q -u origin "$branch"
else
  sgit fetch -q origin "+refs/heads/$branch:refs/remotes/origin/$branch"
  sgit branch -q --set-upstream-to "origin/$branch" "$branch"
fi

remote_head="$(sgit ls-remote origin "refs/heads/$branch" | cut -f1)"
if [[ "$remote_head" == "$(sgit rev-parse HEAD)" ]]; then
  echo "origin/$branch matches the local store"
else
  echo "note: origin/$branch differs from the local store; sync from the app to bring them together"
fi
sgit remote -v
