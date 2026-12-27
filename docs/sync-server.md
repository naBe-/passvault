# Sync server runbook: Pi primary, VPS front door, phone key

This sets up the vault's sync remote on the Raspberry Pi and makes it reachable at
`https://vault.vgorata.com:8443` through the VPS, without opening any port at
home. It also adds the phone as a second recipient. The old remote,
`git.aibots.services`, stays as a mirror.

```
desktop ──ssh (ProxyJump via VPS)──┐
phone ──https :8443──> VPS ──raw TCP over WireGuard──> Pi (nginx TLS, git)
                       └─ :80 (your proxy) ──> Pi :80 (Let's Encrypt check, redirect)
```

- TLS ends on the Pi. The VPS only forwards TCP, so it never sees the git traffic
  or any password.
- The remotes hold only ciphertext. No private key goes to the Pi, the VPS, or any
  remote.
- Every step below was rehearsed end to end in containers
  (`server/tests/test_rehearsal.py`). That test runs each command exactly as it is
  written here.

**These steps change real machines.** Steps 1–5 and 9 change the VPS and the Pi,
and step 3 changes DNS. Steps 6–7 change your real password store and keyring,
and step 8 changes the phone. Run them yourself, or let the agent run them one
step at a time after you say yes to each. The agent never runs them on its own.
They are safe to run again.

## 0. Settings and copying the scripts

All settings live in one file. Copy `server/` to the VPS and to the Pi (`vps` and
`pi` are your ssh aliases), then create the config on each:

```bash
scp -r server vps:passvault-server
scp -r server pi:passvault-server
```

On each machine:

```bash
cd ~/passvault-server
cp passvault-sync.conf.example passvault-sync.conf
nano passvault-sync.conf
```

- Set `VAULT_HOST` to the vault's DNS name and `VPS_PUBLIC` to the VPS's public IP
  or DNS name (here `vault.vgorata.com` and `vgorata.com`).
- Keep the other defaults unless `vps-check.sh` reports a clash.
- `ACME_EMAIL` is optional; leave it empty to give Let's Encrypt no address.

To update the scripts on a machine later, keeping its config:

```bash
rsync -a --exclude passvault-sync.conf server/ pi:passvault-server/
```

The server commands below run from `~/passvault-server`. The desktop commands run
from this repository's root.

## 1. VPS: look before touching anything

Runs on: **VPS**. Changes nothing.

```bash
sudo ./vps-check.sh
```

Check that it worked:
- `8443/tcp: free` and `51820/udp: free` (exit code 0).
- `proxy: nginx|caddy|traefik` names your existing reverse proxy.

If a port is taken, change `HTTPS_PORT` or `WG_PORT` in the config on both
machines.

## 2. WireGuard tunnel (the Pi dials out to the VPS)

Runs on: **VPS**, then **Pi**, then **VPS**.

On the VPS, this prints the VPS's public key:

```bash
sudo ./wg-setup.sh vps
```

On the Pi, using the VPS key just printed. This prints the Pi's public key and
starts the tunnel:

```bash
sudo ./wg-setup.sh pi --peer-pubkey <VPS_PUBLIC_KEY>
```

Back on the VPS, using the Pi key:

```bash
sudo ./wg-setup.sh vps --peer-pubkey <PI_PUBLIC_KEY>
```

Open the WireGuard port and the vault port on the VPS firewall. Do the same in
your cloud provider's firewall, if it has one:

```bash
sudo ufw allow 51820/udp
sudo ufw allow 8443/tcp
```

Check that it worked: on the Pi, `ping -c 3 10.77.0.1` works. `sudo wg show`
shows a recent handshake on both ends.

Private keys stay in `/etc/wireguard/wg-passvault.key` (mode 0600, never
overwritten). A copy goes into `/etc/wireguard/wg-passvault.conf`, also 0600.

## 3. DNS

Runs at: **your DNS provider**.

Point `vault.vgorata.com` at the VPS with an `A` record (and `AAAA` if the
VPS has IPv6). Check that it worked: `dig +short vault.vgorata.com` prints the
VPS address.

## 4. VPS: forward the vault port to the Pi

Runs on: **VPS**.

```bash
sudo ./install-vps-forward.sh
```

This installs `passvault-forward.socket`, which forwards raw TCP from 8443 to
`10.77.0.2:443`. It also prints a port-80 snippet for your proxy. Add that snippet
to the proxy's config yourself, then reload the proxy (for example
`sudo nginx -t && sudo systemctl reload nginx`). The script never edits your
proxy's config.

Port 80 has to reach the Pi so that Let's Encrypt can check the domain
(HTTP-01). The Pi then redirects plain HTTP to `https://vault.vgorata.com:8443`.

Check that it worked: `systemctl status passvault-forward.socket` is active.
`sudo ./vps-check.sh` now says `8443/tcp: used by passvault`.

## 5. Pi: the git remote

Runs on: **Pi**.

```bash
sudo ./install-pi.sh
```

This creates the bare repo `/srv/git/password-store.git`. It is served over
HTTPS by nginx (TLS from Let's Encrypt via certbot, basic auth) and over SSH as
user `git`, who can only run git. If nginx already runs other sites on the Pi,
they are left alone: the vault is one more server block,
`/etc/nginx/conf.d/passvault.conf`, matched by its host name. If `nginx -t`
rejects the result, the script puts the previous file back and stops. certbot's
own timer renews the certificate and reloads nginx.

Allow your desktop's SSH key. Paste the whole line from `~/.ssh/id_ed25519.pub`:

```bash
sudo ./add-ssh-key.sh "<DESKTOP_SSH_PUBLIC_KEY>"
```

Create the phone's HTTPS user. This prints a generated password once; keep it
for step 8:

```bash
sudo ./add-http-user.sh phone
```

Check that it worked: from anywhere,
`curl -I https://vault.vgorata.com:8443/password-store.git/info/refs` answers
`401` with a valid certificate. The first certificate can take a minute.

## 6. Desktop: the Pi becomes `origin`, the old remote stays as `mirror`

Runs on: **desktop**. This changes your real store's git remotes.

Add this to `~/.ssh/config`, so SSH reaches the Pi through the tunnel:

```
Host passvault-vps
  HostName vgorata.com
  User root
  IdentityFile ~/.ssh/id_rsa
  IdentitiesOnly yes
  ConnectTimeout 10

Host passvault-pi
  HostName 10.77.0.2
  User git
  ProxyJump passvault-vps
  IdentityFile ~/.ssh/id_ed25519
  IdentitiesOnly yes
  ConnectTimeout 10
```

- `passvault-vps` is only a hop: any VPS account you can log in to works (use your
  own user and key in place of `root` and `id_rsa`). If you already have an alias
  for the VPS, point `ProxyJump` at it and skip this entry.
- `IdentityFile` is the key you gave `add-ssh-key.sh` in step 5. With
  `IdentitiesOnly`, SSH offers only that key; without it, a desktop with many keys
  hits `Too many authentication failures` before reaching the right one.
- `ConnectTimeout` keeps a sync quick when the Pi is down: it gives up on the Pi
  after 10 seconds and pushes to the mirror.

SSH has not seen the Pi under its tunnel address yet. Record its host key over
your home network, where you already trust the Pi (`pi` is your ssh alias for it),
instead of accepting whatever key answers through the tunnel:

```bash
echo "10.77.0.2 $(ssh pi cat /etc/ssh/ssh_host_ed25519_key.pub | cut -d' ' -f1,2)" >> ~/.ssh/known_hosts
```

Check that it worked: this prints nothing (the repo is still empty) and exits 0:

```bash
git ls-remote ssh://passvault-pi/srv/git/password-store.git
```

Then, from this repository:

```bash
scripts/configure-remotes.sh ssh://passvault-pi/srv/git/password-store.git
```

It pushes the full history to the empty Pi repo. It renames the current `origin` (on `git.aibots.services`) to `mirror`.
Check that it worked: it ends with `origin/main matches the local store` (or
your branch name), and `git -C ~/.password-store remote -v` lists `origin` and
`mirror`.

From now on, Sync in Passvault (web or GNOME) pulls from and pushes to both. It
still works when either one is down.

## 7. Phone key: the second recipient

Runs on: **desktop**, with the phone on USB and USB debugging allowed. Install the
phone app first (`docs/devices.md` › Phone, steps 1–2): this step hands the key to it.

```bash
scripts/phone-key.sh
```

- This generates the phone's own key, protected by its own passphrase.
- It imports only the public half into your keyring.
- It pushes the private half to the phone's `Download/` folder with `adb`.
- After you import it on the phone and press Enter, it deletes the file on the
  phone and shreds it here.
- The last line is `PHONE_FPR=<fingerprint>`.

Add that key as a recipient. This re-encrypts every entry and asks for your own
key's passphrase:

```bash
scripts/add-recipient.sh <PHONE_FPR>
```

Check that it worked. This must say that every entry is encrypted to both
recipients:

```bash
scripts/verify-recipients.sh
```

Then press Sync in Passvault.

The vault's `.gpg-id` now lists your personal key
`5853C3CD0309D9A1A9F64CF85A8ECE7D08AB9D67` and the phone key.

## 8. Phone app

Runs on: **phone**. Follow `docs/devices.md` › Phone, steps 4–6. The connection
settings are:

```
https://phone@vault.vgorata.com:8443/password-store.git
```

- Authentication Mode: username/password, with the `phone` password from step 5;
- the key imported in step 7.

## 9. Lost phone

Runs on: **Pi**, then **desktop**.

First cut off the phone's HTTPS access, so whoever holds it cannot push anything
while you re-encrypt:

```bash
sudo ./remove-http-user.sh phone
```

Then remove its key and re-encrypt every entry without it:

```bash
scripts/remove-recipient.sh <PHONE_FPR>
```

If this is interrupted, run it again: `scripts/verify-recipients.sh` lists every
entry still encrypted to the old key as `EXTRA`. Then press Sync. Your main key
is not rotated. Old entries in git history stay encrypted to the lost key, so
change any password that matters. Run step 7 again for a new phone.

## Troubleshooting

- **Sync says `unreachable: origin`.** The Pi or the tunnel is down. Sync still
  pushes to the mirror. On the Pi: `systemctl status wg-quick@wg-passvault nginx`.
- **An earlier Caddy install of passvault is on the Pi.** `install-pi.sh` points
  it out but leaves it alone. Caddy cannot start next to nginx anyway, so remove
  it (unless something else of yours uses it):
  `sudo systemctl disable --now caddy && sudo apt purge caddy`. Its HTTPS users
  do not carry over; create them again with `add-http-user.sh`.
- **`Host key verification failed` for `passvault-pi`.** Record the Pi's host key
  for `10.77.0.2` as in step 6.
- **The phone gets a certificate error.** Check that port 80 on the VPS reaches
  the Pi (step 4's snippet), then `sudo certbot certificates` and
  `/var/log/letsencrypt/letsencrypt.log` on the Pi.
- **`verify-recipients.sh` lists `MISSING` entries.** Run
  `scripts/add-recipient.sh <PHONE_FPR>` again. It finishes the re-encryption.
