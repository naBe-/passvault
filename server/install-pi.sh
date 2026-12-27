#!/usr/bin/env bash
# Set up this host (the Pi) as the passvault sync remote: a bare git repo served
#   - over HTTPS by nginx (TLS here, certificate from certbot; basic auth)
#     -> fcgiwrap -> git-http-backend
#   Existing nginx sites are left alone: ours is one more server block, by name.
#   - over SSH as user `git` restricted to git-shell.
# Idempotent: safe to run again. Usage: install-pi.sh [--config FILE] [--tls internal]
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib.sh
source "$here/lib.sh"

config="$here/passvault-sync.conf"
tls=acme
while [[ $# -gt 0 ]]; do
  case "$1" in
    --config) config="$2"; shift 2 ;;
    --tls) [[ "$2" == internal ]] || die "--tls only accepts 'internal' (tests)"; tls=internal; shift 2 ;;
    *) die "unknown argument: $1" ;;
  esac
done
require_root
load_config "$config" VAULT_HOST HTTPS_PORT REPO GIT_ROOT

pkgs=(nginx openssl fcgiwrap git openssh-server)
[[ $tls == acme ]] && pkgs+=(certbot)
missing=()
for p in "${pkgs[@]}"; do dpkg -s "$p" >/dev/null 2>&1 || missing+=("$p"); done
if [[ ${#missing[@]} -gt 0 ]]; then
  apt-get update -q
  DEBIAN_FRONTEND=noninteractive apt-get install -y -q "${missing[@]}"
fi

# -- git user and bare repo -------------------------------------------------------
shell=/usr/bin/git-shell
grep -qx "$shell" /etc/shells || echo "$shell" >> /etc/shells
if ! id git >/dev/null 2>&1; then
  useradd --system --user-group --home-dir "$GIT_ROOT" --create-home --shell "$shell" git
fi
install -d -o git -g git -m 755 "$GIT_ROOT"
repo="$GIT_ROOT/$REPO"
if [[ ! -d "$repo" ]]; then
  runuser -u git -- git init -q --bare -b main "$repo"
fi
runuser -u git -- git -C "$repo" config http.receivepack true
runuser -u git -- git -C "$repo" config receive.denyNonFastForwards true
install -o git -g git -m 755 "$here/templates/post-receive" "$repo/hooks/post-receive"
# An existing repo whose HEAD dangles but holds exactly one branch: point HEAD at it.
if ! runuser -u git -- git -C "$repo" rev-parse -q --verify HEAD >/dev/null; then
  mapfile -t heads < <(runuser -u git -- git -C "$repo" for-each-ref --format='%(refname)' refs/heads/)
  [[ ${#heads[@]} -eq 1 ]] && runuser -u git -- git -C "$repo" symbolic-ref HEAD "${heads[0]}"
fi

# -- git smart HTTP backend (fcgiwrap as user git) ----------------------------------
web_group="$(nginx_group)"
render "$here/templates/passvault-git-http.socket.in" /etc/systemd/system/passvault-git-http.socket \
  "WEB_GROUP=${web_group}"
render "$here/templates/passvault-git-http.service.in" /etc/systemd/system/passvault-git-http.service
systemctl daemon-reload
systemctl enable --now passvault-git-http.socket
sock=/run/passvault-git-http.sock
if [[ -S $sock && "$(stat -c %G "$sock")" != "$web_group" ]]; then
  # The socket predates this group (an earlier install): recreate it.
  systemctl stop passvault-git-http.service passvault-git-http.socket
  systemctl start passvault-git-http.socket
fi

# -- nginx --------------------------------------------------------------------------
conf=/etc/nginx/conf.d/passvault.conf
webroot=/var/lib/passvault/acme
install -d -m 755 /var/lib/passvault "$webroot"

if [[ ! -e "$PASSVAULT_USERS" ]]; then
  : > "$PASSVAULT_USERS"  # no users yet: every request gets 401
fi
chown root:"$web_group" "$PASSVAULT_USERS"
chmod 640 "$PASSVAULT_USERS"

if [[ $tls == internal ]]; then
  # Tests: a self-signed certificate (its own trust anchor), made once.
  tls_dir=/etc/nginx/passvault-tls
  cert="$tls_dir/fullchain.pem" key="$tls_dir/privkey.pem"
  if [[ ! -s "$cert" ]]; then
    install -d -m 700 "$tls_dir"
    openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 825 \
      -subj "/CN=passvault internal ${VAULT_HOST}" -addext "subjectAltName=DNS:${VAULT_HOST}" \
      -keyout "$key" -out "$cert" 2>/dev/null || die "could not create the test certificate"
    chmod 600 "$key"
  fi
else
  cert="/etc/letsencrypt/live/${VAULT_HOST}/fullchain.pem"
  key="/etc/letsencrypt/live/${VAULT_HOST}/privkey.pem"
fi

# write_conf: our server blocks (the https one only once a certificate exists), checked
# by `nginx -t`. If nginx rejects the result, the previous file comes back.
write_conf() {
  local new backup=""
  new="$(mktemp)"
  render "$here/templates/passvault-nginx-http.conf.in" "$new" "WEBROOT=${webroot}"
  if [[ -s "$cert" ]]; then
    render "$here/templates/passvault-nginx-https.conf.in" "$new.https" \
      "CERT=${cert}" "KEY=${key}" "USERS=${PASSVAULT_USERS}"
    cat "$new.https" >> "$new"
    rm -f "$new.https"
  fi
  if [[ -e "$conf" ]]; then backup="$(mktemp)"; cp -p "$conf" "$backup"; fi
  install -m 644 "$new" "$conf"
  rm -f "$new"
  local err=""
  if ! err="$(nginx -t 2>&1)"; then
    :  # err holds nginx's complaint
  elif ! nginx -T 2>/dev/null | grep -qxF "# configuration file ${conf}:"; then
    err="nginx does not read ${conf}: add 'include /etc/nginx/conf.d/*.conf;' inside http { } in nginx.conf"
  else
    err=""
  fi
  if [[ -n "$err" ]]; then
    if [[ -n "$backup" ]]; then mv "$backup" "$conf"; else rm -f "$conf"; fi
    echo "$err" >&2
    die "nginx rejected the passvault config; restored the previous one"
  fi
  rm -f "$backup"
  systemctl enable --now nginx
  systemctl reload nginx
}

write_conf
if [[ $tls == acme && ! -s "$cert" ]]; then
  email=(--register-unsafely-without-email)
  [[ -n "${ACME_EMAIL:-}" ]] && email=(--email "$ACME_EMAIL")
  # HTTP-01 through the VPS proxy's port-80 rule for VAULT_HOST (step 4). Renewals run
  # from certbot's own timer and reload nginx through the saved deploy hook.
  certbot certonly --webroot -w "$webroot" -d "$VAULT_HOST" --cert-name "$VAULT_HOST" \
    --non-interactive --agree-tos "${email[@]}" --deploy-hook "systemctl reload nginx" \
    || die "certbot failed: check that http://${VAULT_HOST}/ reaches this Pi (the VPS port-80 snippet)"
  write_conf
fi

if [[ -e /etc/caddy/passvault.caddy ]]; then
  cat >&2 <<NOTE
note: an earlier Caddy setup of passvault is still here (/etc/caddy/passvault.caddy).
      nginx serves the vault now. To remove it: delete /etc/caddy/passvault.caddy and
      /etc/caddy/passvault-users.caddy, remove the 'import /etc/caddy/passvault.caddy'
      line from /etc/caddy/Caddyfile, and if nothing else uses Caddy: apt purge caddy
      (then re-add the HTTPS users with add-http-user.sh).
NOTE
fi

echo "passvault sync remote ready:"
echo "  HTTPS  https://${VAULT_HOST}:${HTTPS_PORT}/${REPO}   (add users: add-http-user.sh NAME)"
echo "  SSH    ssh://git@<this host>${repo}   (add keys: add-ssh-key.sh 'ssh-ed25519 ...')"
