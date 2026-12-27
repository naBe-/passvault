#!/usr/bin/env bash
# Read-only look at the VPS before installing the forward: what listens where, which
# reverse proxy runs, and whether HTTPS_PORT/tcp and WG_PORT/udp are free.
# Changes nothing. Exits 1 if one of those two ports is taken by something else.
# Usage: vps-check.sh [--config FILE]   (run as root to see process names)
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
source "$here/lib.sh"
config="$here/passvault-sync.conf"
[[ "${1:-}" == --config ]] && { config="$2"; shift 2; }
[[ $# -eq 0 ]] || die "usage: vps-check.sh [--config FILE]"
load_config "$config" HTTPS_PORT WG_PORT
[[ $EUID -eq 0 ]] || echo "note: not root, process names may be missing"

echo "== listeners on 80, 443, $HTTPS_PORT/tcp, $WG_PORT/udp"
ss -ltnupH "( sport = :80 or sport = :443 or sport = :$HTTPS_PORT or sport = :$WG_PORT )" 2>/dev/null || true
echo "== proxy: $(detect_proxy)"

status=0
check() {  # PROTO PORT ALLOWED_OWNER_UNIT
  local who; who="$(port_user "$1" "$2")"
  if [[ -z "$who" ]]; then
    echo "$2/$1: free"
  elif systemctl is-active -q "$3" 2>/dev/null; then
    echo "$2/$1: used by passvault ($3)"
  else
    echo "$2/$1: taken by $who"
    status=1
  fi
}
check tcp "$HTTPS_PORT" passvault-forward.socket
check udp "$WG_PORT" wg-quick@wg-passvault.service
[[ $status -eq 0 ]] || echo "pick another HTTPS_PORT / WG_PORT in the config, or free the port"
exit $status
