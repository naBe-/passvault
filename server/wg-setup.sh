#!/usr/bin/env bash
# WireGuard tunnel between the VPS and the Pi (the Pi dials out, so no port opens at home).
# Usage: wg-setup.sh vps|pi [--peer-pubkey KEY] [--out DIR] [--config FILE]
# Writes DIR/wg-passvault.key (0600, never overwritten) and DIR/wg-passvault.conf (0600),
# and prints this end's public key as the last line. With --peer-pubkey, as root and
# with the default DIR, it enables and starts wg-quick@wg-passvault.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
source "$here/lib.sh"

[[ "${1:-}" == vps || "${1:-}" == pi ]] || die "usage: wg-setup.sh vps|pi [--peer-pubkey KEY] [--out DIR] [--config FILE]"
end="$1"; shift
config="$here/passvault-sync.conf"; out=/etc/wireguard; peer=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --peer-pubkey) peer="$2"; shift 2 ;;
    --out) out="$2"; shift 2 ;;
    --config) config="$2"; shift 2 ;;
    *) die "unknown argument: $1" ;;
  esac
done
load_config "$config" VPS_WG_IP PI_WG_IP WG_PORT VPS_PUBLIC
[[ -z "$peer" || "$peer" =~ ^[A-Za-z0-9+/]{43}=$ ]] || die "--peer-pubkey is not a WireGuard public key"
command -v wg >/dev/null || die "wg not found (apt install wireguard-tools)"

umask 077
mkdir -p "$out"
key="$out/wg-passvault.key"
if [[ ! -s "$key" ]]; then
  wg genkey > "$key.tmp"
  mv -n "$key.tmp" "$key"
  rm -f "$key.tmp"
fi
chmod 600 "$key"
pub="$(wg pubkey < "$key")"

{
  echo "# passvault tunnel ($end end). Written by wg-setup.sh from $key (kept, never overwritten)."
  echo "[Interface]"
  if [[ $end == vps ]]; then
    echo "Address = $VPS_WG_IP/24"
    echo "ListenPort = $WG_PORT"
  else
    echo "Address = $PI_WG_IP/24"
  fi
  # In the (0600) config itself, so the interface has its key before it comes up.
  echo "PrivateKey = $(cat "$key")"
  echo
  echo "[Peer]"
  echo "PublicKey = ${peer:-PEER_PUBLIC_KEY}"
  if [[ $end == vps ]]; then
    echo "AllowedIPs = $PI_WG_IP/32"
  else
    echo "Endpoint = $VPS_PUBLIC:$WG_PORT"
    echo "AllowedIPs = $VPS_WG_IP/32"
    echo "PersistentKeepalive = 25"
  fi
} > "$out/wg-passvault.conf.tmp"
chmod 600 "$out/wg-passvault.conf.tmp"
mv "$out/wg-passvault.conf.tmp" "$out/wg-passvault.conf"

status=0
if [[ -z "$peer" ]]; then
  echo "peer key not set yet: run again with --peer-pubkey <the other end's key>" >&2
elif [[ $EUID -eq 0 && "$out" == /etc/wireguard ]]; then
  systemctl enable -q wg-quick@wg-passvault
  if ! systemctl restart wg-quick@wg-passvault; then
    echo "wg-quick@wg-passvault is enabled but did not start: journalctl -u wg-quick@wg-passvault" >&2
    status=1
  fi
fi
echo "$pub"
exit $status
