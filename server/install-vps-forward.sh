#!/usr/bin/env bash
# On the VPS: pass raw TCP on HTTPS_PORT to the Pi's port 443 over WireGuard
# (systemd-socket-proxyd; TLS ends on the Pi, the VPS never sees inside), then print
# the port-80 snippet for your reverse proxy. Never edits the proxy's config.
# Usage: install-vps-forward.sh [--config FILE]
#        install-vps-forward.sh [--config FILE] --print-snippet nginx|caddy|traefik
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
source "$here/lib.sh"
config="$here/passvault-sync.conf"; only_snippet=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --config) config="$2"; shift 2 ;;
    --print-snippet) only_snippet="$2"; shift 2 ;;
    *) die "unknown argument: $1" ;;
  esac
done
load_config "$config" VAULT_HOST HTTPS_PORT PI_WG_IP

print_snippet() {
  local f
  case "$1" in
    nginx) f=port80-nginx.conf.in ;;
    caddy) f=port80-caddy.in ;;
    traefik) f=port80-traefik.yml.in ;;
    *) die "no snippet for proxy '$1' (nginx, caddy or traefik)" ;;
  esac
  render "$here/templates/$f" /dev/stdout
}
if [[ -n "$only_snippet" ]]; then
  print_snippet "$only_snippet"
  exit 0
fi

require_root
proxyd=/usr/lib/systemd/systemd-socket-proxyd
[[ -x "$proxyd" ]] || die "$proxyd not found (systemd too old?)"
who="$(port_user tcp "$HTTPS_PORT")"
if [[ -n "$who" ]] && ! systemctl is-active -q passvault-forward.socket; then
  die "port $HTTPS_PORT is taken by $who; pick another HTTPS_PORT"
fi

render "$here/templates/passvault-forward.socket.in" /etc/systemd/system/passvault-forward.socket
render "$here/templates/passvault-forward.service.in" /etc/systemd/system/passvault-forward.service
systemctl daemon-reload
systemctl enable -q passvault-forward.socket
systemctl stop passvault-forward.service 2>/dev/null || true
systemctl restart passvault-forward.socket
echo "forwarding tcp/$HTTPS_PORT -> $PI_WG_IP:443"

proxy="$(detect_proxy)"
echo
if [[ $proxy == nginx || $proxy == caddy || $proxy == traefik ]]; then
  echo "== add this to your $proxy config (then reload $proxy):"
  print_snippet "$proxy"
else
  echo "== proxy on port 80: $proxy. Adapt one of these:"
  for p in nginx caddy traefik; do echo "-- $p"; print_snippet "$p"; done
fi
