# shellcheck shell=bash
# Shared helpers for the passvault server scripts.

die() { echo "${0##*/}: $*" >&2; exit 1; }

# load_config FILE [VAR...]: source FILE, then check every named VAR is set and sane.
# Values end up in config files and sed templates, so they are validated strictly.
load_config() {
  local file="$1"; shift
  [[ -r "$file" ]] || die "config not found: $file (copy passvault-sync.conf.example)"
  # shellcheck disable=SC1090
  source "$file"
  local v
  for v in "$@"; do
    [[ -n "${!v:-}" ]] || die "$v is not set in $file"
  done
  [[ -z "${VAULT_HOST:-}" || "$VAULT_HOST" =~ ^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$ ]] || die "bad VAULT_HOST"
  [[ -z "${VPS_PUBLIC:-}" || "$VPS_PUBLIC" =~ ^[A-Za-z0-9:.-]+$ ]] || die "bad VPS_PUBLIC"
  local p
  for p in HTTPS_PORT WG_PORT; do
    [[ -z "${!p:-}" || ( "${!p}" =~ ^[0-9]+$ && ${!p} -ge 1 && ${!p} -le 65535 ) ]] || die "bad $p"
  done
  for p in VPS_WG_IP PI_WG_IP; do
    [[ -z "${!p:-}" || "${!p}" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || die "bad $p"
  done
  [[ -z "${WG_NET:-}" || "$WG_NET" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}/[0-9]{1,2}$ ]] || die "bad WG_NET"
  [[ -z "${REPO:-}" || "$REPO" =~ ^[A-Za-z0-9._-]+\.git$ ]] || die "bad REPO (must end in .git)"
  [[ -z "${GIT_ROOT:-}" || "$GIT_ROOT" =~ ^/[A-Za-z0-9._/-]+$ ]] || die "bad GIT_ROOT"
  [[ -z "${ACME_EMAIL:-}" || "$ACME_EMAIL" =~ ^[^[:space:]\|\"\']+@[^[:space:]\|\"\']+$ ]] || die "bad ACME_EMAIL"
}

# render TEMPLATE OUT: replace @VAR@ with the value of VAR for the config variables
# (and any extra NAME=VALUE pairs given after OUT). Values were validated by load_config.
render() {
  local tpl="$1" out="$2"; shift 2
  local args=() v
  for v in VAULT_HOST HTTPS_PORT WG_NET VPS_WG_IP PI_WG_IP WG_PORT VPS_PUBLIC REPO GIT_ROOT; do
    args+=(-e "s|@${v}@|${!v:-}|g")
  done
  for v in "$@"; do
    args+=(-e "s|@${v%%=*}@|${v#*=}|g")
  done
  sed "${args[@]}" "$tpl" > "$out"
}

require_root() { [[ $EUID -eq 0 ]] || die "run as root"; }

# detect_proxy: the reverse proxy listening on 80/443, by process name.
detect_proxy() {
  local users
  users="$(ss -ltnpH '( sport = :80 or sport = :443 )' 2>/dev/null || true)"
  local p
  for p in nginx caddy traefik haproxy; do
    grep -q "((\"$p\"" <<<"$users" && { echo "$p"; return; }
  done
  # ss shows no process names without enough privilege: fall back to the process
  # list, but only when something does listen on 80/443.
  if [[ -n "$users" ]]; then
    for p in nginx caddy traefik haproxy; do
      pgrep -x "$p" >/dev/null 2>&1 && { echo "$p"; return; }
    done
  fi
  echo unknown
}

# port_user PROTO PORT: empty if free, else the listening process name(s).
port_user() {
  local flag=-ltnpH
  [[ "$1" == udp ]] && flag=-lunpH
  local out
  out="$(ss "$flag" "( sport = :$2 )" 2>/dev/null || true)"
  [[ -z "$out" ]] && return 0
  local names
  names="$(grep -o '(("[^"]*"' <<<"$out" | tr -d '("' | sort -u | paste -sd, -)"
  echo "${names:-unknown process}"
}

# The nginx basic-auth users file (name:sha512-crypt), readable by nginx's workers.
PASSVAULT_USERS=/etc/nginx/passvault.htpasswd

# nginx_group: the group nginx's worker processes run as (from the `user` line of
# nginx.conf; Debian's default is www-data).
nginx_group() {
  local user group
  read -r user group < <(awk '$1 == "user" { gsub(";", ""); print $2, $3; exit }' /etc/nginx/nginx.conf 2>/dev/null) || true
  user="${user:-www-data}"
  [[ -n "$group" ]] || group="$(id -gn "$user" 2>/dev/null || echo www-data)"
  [[ "$group" =~ ^[a-z_][a-z0-9_-]*$ ]] || die "unexpected nginx group: $group"
  echo "$group"
}
