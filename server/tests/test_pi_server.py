import itertools
import subprocess

from server_harness import HOST, add_http_user_raw, git_env, run

_n = itertools.count()


def url(pi, cred="phone:pw1", port=None):
    return f"https://{cred + '@' if cred else ''}{HOST}:{port or pi.https_port}/password-store.git"


def fresh(pi, name):
    d = pi.tmp / f"{name}-{next(_n)}"
    return d


def commit(env, repo, fname, text):
    (repo / fname).write_text(text)
    assert run(["git", "-C", str(repo), "add", fname], env=env).returncode == 0
    assert run(["git", "-C", str(repo), "commit", "-qm", f"add {fname}"], env=env).returncode == 0


def ensure_user(pi):
    add_http_user_raw(pi, "phone", "pw1")


def test_https_clone_push_with_auth(pi):
    ensure_user(pi)
    env = git_env(pi)
    d = fresh(pi, "c")
    r = run(["git", "clone", "-q", url(pi), str(d)], env=env)
    assert r.returncode == 0, r.stderr
    commit(env, d, "https.txt", "x")
    r = run(["git", "-C", str(d), "push", "-q", "origin", "HEAD:main"], env=env)
    assert r.returncode == 0, r.stderr
    log = pi.exec("git", "-C", "/srv/git/password-store.git", "log", "--format=%s", "main", user="git").stdout
    assert "add https.txt" in log
    owners = pi.sh("find /srv/git/password-store.git -not -user git | head -3").stdout.strip()
    assert owners == ""


def test_https_rejects_anonymous_and_wrong_password(pi):
    ensure_user(pi)
    env = git_env(pi)
    refs = f"https://{HOST}:{pi.https_port}/password-store.git/info/refs?service=git-upload-pack"
    for auth in ([], ["-u", "phone:wrong"]):
        r = run(["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}", "--cacert", str(pi.ca_file),
                 "--resolve", f"{HOST}:{pi.https_port}:127.0.0.1", *auth, refs])
        assert r.stdout == "401", (auth, r.stdout)
    for cred in (None, "phone:wrong"):
        r = run(["git", "ls-remote", url(pi, cred)], env=env)
        assert r.returncode != 0, cred
        assert "502" not in r.stderr and ("401" in r.stderr or "Username" in r.stderr or "Authentication failed" in r.stderr), r.stderr


def test_https_only_serves_the_repo(pi):
    ensure_user(pi)
    for path in ("/", "/other.git/info/refs", "/srv/git/password-store.git/config"):
        r = run(["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}", "--cacert", str(pi.ca_file),
                 "--resolve", f"{HOST}:{pi.https_port}:127.0.0.1", "-u", "phone:pw1",
                 f"https://{HOST}:{pi.https_port}{path}"])
        assert r.stdout == "404", (path, r.stdout)


def test_http_never_serves_git(pi):
    ensure_user(pi)
    for auth in ([], ["-u", "phone:pw1"]):
        r = run(["curl", "-s", "-D", "-", "--resolve", f"{HOST}:{pi.http_port}:127.0.0.1", *auth,
                 f"http://{HOST}:{pi.http_port}/password-store.git/info/refs?service=git-upload-pack"])
        head, _, body = r.stdout.partition("\r\n\r\n")
        assert head.split()[1] == "308", head
        assert f"location: https://{HOST}:8443/password-store.git/info/refs" in head.lower()
        assert "git-upload-pack" not in body or body.strip() == ""


def _ssh_env(pi):
    key = pi.tmp / "id_ed25519"
    if not key.exists():
        run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)])
        pub = (pi.tmp / "id_ed25519.pub").read_text().strip()
        pi.sh(f"install -d -o git -g git -m 700 /srv/git/.ssh && echo '{pub}' >> /srv/git/.ssh/authorized_keys "
              "&& chown git:git /srv/git/.ssh/authorized_keys && chmod 600 /srv/git/.ssh/authorized_keys")
    env = git_env(pi)
    env["GIT_SSH_COMMAND"] = (f"ssh -i {key} -o IdentitiesOnly=yes -o StrictHostKeyChecking=no "
                              f"-o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -p {pi.ssh_port}")
    return env, key


def test_ssh_push_and_git_shell_only(pi):
    env, key = _ssh_env(pi)
    d = fresh(pi, "s")
    r = run(["git", "clone", "-q", "ssh://git@127.0.0.1/srv/git/password-store.git", str(d)], env=env)
    assert r.returncode == 0, r.stderr
    commit(env, d, "ssh.txt", "y")
    r = run(["git", "-C", str(d), "push", "-q", "origin", "HEAD:main"], env=env)
    assert r.returncode == 0, r.stderr
    r = run(["ssh", "-i", str(key), "-o", "IdentitiesOnly=yes", "-o", "StrictHostKeyChecking=no",
             "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR", "-p", str(pi.ssh_port),
             "git@127.0.0.1", "id"], timeout=30)
    assert r.returncode != 0
    assert "git-shell" in r.stderr or "fatal" in r.stderr.lower(), r.stderr


def test_https_and_ssh_see_same_history(pi):
    ensure_user(pi)
    env, _ = _ssh_env(pi)
    d = fresh(pi, "s2")
    assert run(["git", "clone", "-q", "ssh://git@127.0.0.1/srv/git/password-store.git", str(d)], env=env).returncode == 0
    commit(env, d, f"both-{next(_n)}.txt", "z")
    assert run(["git", "-C", str(d), "push", "-q", "origin", "HEAD:main"], env=env).returncode == 0
    head = run(["git", "-C", str(d), "rev-parse", "HEAD"], env=env).stdout.strip()
    r = run(["git", "ls-remote", url(pi), "refs/heads/main"], env=git_env(pi))
    assert r.returncode == 0 and r.stdout.split()[0] == head, r.stderr


def test_services_enabled_at_boot(pi):
    out = pi.exec("systemctl", "is-enabled", "nginx", "passvault-git-http.socket").stdout.split()
    assert out == ["enabled", "enabled"]


def test_install_is_idempotent(pi):
    before = pi.exec("git", "-C", "/srv/git/password-store.git", "rev-parse", "main", user="git", check=False).stdout
    pi.exec("/opt/passvault/server/install-pi.sh", "--config", "/etc/passvault-sync.conf", "--tls", "internal")
    after = pi.exec("git", "-C", "/srv/git/password-store.git", "rev-parse", "main", user="git", check=False).stdout
    assert before == after
    n = pi.sh("nginx -T 2>/dev/null | grep -c '^# configuration file /etc/nginx/conf.d/passvault.conf:$'").stdout.strip()
    assert n == "1"
    assert pi.sh("ls /etc/nginx/conf.d").stdout.split() == ["passvault.conf"]


def test_existing_nginx_site_keeps_working(pi):
    # The image's packaged default site stands in for the user's own sites.
    r = run(["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}", "-H", "Host: other.test",
             f"http://127.0.0.1:{pi.http_port}/"])
    assert r.stdout == "200", r.stdout


def test_rejected_config_is_rolled_back(pi):
    conf = "/etc/nginx/conf.d/passvault.conf"
    before = pi.exec("cat", conf).stdout
    pi.sh("sed 's/^HTTPS_PORT=.*/HTTPS_PORT=9443/' /etc/passvault-sync.conf > /tmp/other.conf")
    pi.sh("echo 'this is not nginx;' > /etc/nginx/conf.d/zz-broken.conf")
    try:
        r = pi.exec("/opt/passvault/server/install-pi.sh", "--config", "/tmp/other.conf",
                    "--tls", "internal", check=False)
        assert r.returncode != 0
        assert "restored" in r.stderr, r.stderr
        assert pi.exec("cat", conf).stdout == before
    finally:
        pi.exec("rm", "-f", "/etc/nginx/conf.d/zz-broken.conf", "/tmp/other.conf")
    assert pi.exec("systemctl", "is-active", "nginx").stdout.strip() == "active"


STUB_CERTBOT = r"""#!/bin/bash
# Test stand-in for certbot: records its arguments, proves the webroot is served on
# port 80 for the vault host, then writes a self-signed "Let's Encrypt" certificate.
printf '%s
' "$@" > /tmp/certbot-args
webroot=""; prev=""
for a in "$@"; do [[ $prev == -w ]] && webroot="$a"; prev="$a"; done
mkdir -p "$webroot/.well-known/acme-challenge"
echo stub-token > "$webroot/.well-known/acme-challenge/t1"
curl -s -H 'Host: vault.test' http://127.0.0.1/.well-known/acme-challenge/t1 > /tmp/certbot-challenge
rm "$webroot/.well-known/acme-challenge/t1"
d=/etc/letsencrypt/live/vault.test
mkdir -p "$d"
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj "/CN=stub acme"   -addext "subjectAltName=DNS:vault.test" -keyout "$d/privkey.pem" -out "$d/fullchain.pem" 2>/dev/null
"""


def test_acme_path_uses_certbot_webroot(pi):
    install = ["/opt/passvault/server/install-pi.sh", "--config", "/etc/passvault-sync.conf"]
    pi.exec("bash", "-c", "cat > /usr/local/bin/certbot && chmod 755 /usr/local/bin/certbot", input=STUB_CERTBOT)
    try:
        r = pi.exec(*install, check=False)
        assert r.returncode == 0, r.stdout + r.stderr
        args = pi.exec("cat", "/tmp/certbot-args").stdout.splitlines()
        assert args[0] == "certonly"
        for want in ("--webroot", "--non-interactive", "--agree-tos", "--register-unsafely-without-email"):
            assert want in args, (want, args)
        assert args[args.index("-d") + 1] == "vault.test"
        assert args[args.index("--deploy-hook") + 1] == "systemctl reload nginx"
        assert pi.exec("cat", "/tmp/certbot-challenge").stdout.strip() == "stub-token"
        cert = run(["bash", "-c", f"openssl s_client -connect 127.0.0.1:{pi.https_port} -servername vault.test "
                    "</dev/null 2>/dev/null | openssl x509 -noout -issuer"]).stdout
        assert "stub acme" in cert, cert
        # Once the certificate exists, a re-run leaves renewal to certbot's timer.
        pi.exec("rm", "/tmp/certbot-args")
        assert pi.exec(*install, check=False).returncode == 0
        assert pi.exec("test", "-e", "/tmp/certbot-args", check=False).returncode != 0
    finally:
        pi.exec("rm", "-rf", "/usr/local/bin/certbot", "/etc/letsencrypt/live/vault.test")
        pi.exec(*install, "--tls", "internal")


def test_leftover_caddy_setup_is_pointed_out(pi):
    pi.sh("mkdir -p /etc/caddy && touch /etc/caddy/passvault.caddy")
    try:
        r = pi.exec("/opt/passvault/server/install-pi.sh", "--config", "/etc/passvault-sync.conf", "--tls", "internal")
        assert "/etc/caddy/passvault.caddy" in r.stderr
    finally:
        pi.exec("rm", "-rf", "/etc/caddy")
