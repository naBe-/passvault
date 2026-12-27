"""The runbook (docs/sync-server.md), rehearsed end to end in containers.

Every command run here is written exactly as in the runbook's fenced blocks (the
test fails if the doc drifts). Substitutions, all test-only and listed here:
  - the WireGuard tunnel is the podman network (PI_WG_IP = the Pi container's IP);
  - DNS is a resolve override (vault.test), and the Pi uses a self-signed certificate;
  - the desktop's ProxyJump through the VPS is the Pi's published SSH port;
  - "the phone" is a git clone plus a GNUPGHOME holding only the phone key;
  - the old remote (git.aibots.services) is a local bare repo.
"""
import importlib.util
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from server_harness import HOST, REPO_ROOT, git_env

RUNBOOK = REPO_ROOT / "docs" / "sync-server.md"
CONF = "/etc/passvault-sync.conf"
TAKES_CONFIG = {"vps-check.sh", "wg-setup.sh", "install-vps-forward.sh", "install-pi.sh"}

_spec = importlib.util.spec_from_file_location("desktop_harness", REPO_ROOT / "scripts/tests/desktop_harness.py")
sc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sc)


def run(args, env=None, **kw):
    return sc.run(args, env if env is not None else dict(os.environ), **kw)


def runbook_lines() -> set[str]:
    assert RUNBOOK.exists(), "docs/sync-server.md is missing"
    lines = set()
    for block in re.findall(r"```[a-z]*\n(.*?)```", RUNBOOK.read_text(), re.S):
        for line in block.splitlines():
            line = line.strip()
            if line.startswith("$ "):
                line = line[2:]
            if line:
                lines.add(line)
    return lines


class Runbook:
    def __init__(self):
        self.lines = runbook_lines()

    def check(self, template: str) -> None:
        assert template in self.lines, f"runbook has no line: {template}"

    def server(self, box, template: str, check=True, **subs):
        """Run a `sudo ./X.sh …` runbook line inside a container."""
        self.check(template)
        cmd = template
        for k, v in subs.items():
            cmd = cmd.replace(f"<{k}>", v)
        args = shlex.split(cmd)
        assert args[0] == "sudo" and args[1].startswith("./"), template
        script = args[1][2:]
        argv = [f"/opt/passvault/server/{script}", *args[2:]]
        if script in TAKES_CONFIG:
            argv += ["--config", CONF]
        if script == "install-pi.sh":
            argv += ["--tls", "internal"]  # no real ACME in tests
        return box.exec(*argv, check=check)

    def desktop(self, env, template: str, check=True, **subs):
        """Run a `scripts/X.sh …` runbook line on the (throwaway) desktop."""
        self.check(template)
        cmd = template
        for k, v in subs.items():
            cmd = cmd.replace(f"<{k}>", v)
        r = subprocess.run(shlex.split(cmd), cwd=REPO_ROOT, env=env, capture_output=True, text=True,
                           input="\n", timeout=300)
        if check:
            assert r.returncode == 0, f"{cmd}\n{r.stdout}\n{r.stderr}"
        return r


def bare(path: Path) -> Path:
    subprocess.run(["git", "init", "-q", "--bare", str(path)], check=True)
    return path


def has_entry(git_dir, env, path):
    return subprocess.run(["git", "--git-dir", str(git_dir), "cat-file", "-e", f"HEAD:{path}.gpg"],
                          env=env).returncode == 0


def test_rehearsal_end_to_end(pi, vps, network, tmp_path, monkeypatch):
    rb = Runbook()
    pi_ip = pi.ip(network)
    vps.sh(f"sed -i 's/^PI_WG_IP=.*/PI_WG_IP={pi_ip}/' {CONF}")  # the tunnel → the container network
    # A fresh Pi repo: other tests of this session pushed to the shared one.
    pi.sh("rm -rf /srv/git/password-store.git")

    # 1. VPS check (port 8443 may already be held by passvault's forward from other tests).
    r = rb.server(vps, "sudo ./vps-check.sh")
    assert "8443/tcp" in r.stdout

    # 2. WireGuard keys, exchanged both ways. Starting the interface fails in rootless
    #    podman (no WireGuard module); being enabled at boot is what is checked.
    vps_key = rb.server(vps, "sudo ./wg-setup.sh vps").stdout.strip().splitlines()[-1]
    pi_key = rb.server(pi, "sudo ./wg-setup.sh pi --peer-pubkey <VPS_PUBLIC_KEY>", check=False,
                       VPS_PUBLIC_KEY=vps_key).stdout.strip().splitlines()[-1]
    rb.server(vps, "sudo ./wg-setup.sh vps --peer-pubkey <PI_PUBLIC_KEY>", check=False, PI_PUBLIC_KEY=pi_key)
    for box in (vps, pi):
        assert box.exec("systemctl", "is-enabled", "wg-quick@wg-passvault").stdout.strip() == "enabled"

    # 4. The VPS forward, which prints the port-80 snippet for the detected proxy.
    r = rb.server(vps, "sudo ./install-vps-forward.sh")
    assert f"http://{pi_ip}:80" in r.stdout

    # 5. The Pi: install, desktop SSH key, phone HTTPS user.
    rb.server(pi, "sudo ./install-pi.sh")
    home = tmp_path / "desktop-home"
    (home / ".ssh").mkdir(parents=True, mode=0o700)
    key = home / ".ssh" / "id_ed25519"
    run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "desktop", "-f", str(key)])
    rb.server(pi, 'sudo ./add-ssh-key.sh "<DESKTOP_SSH_PUBLIC_KEY>"',
              DESKTOP_SSH_PUBLIC_KEY=(home / ".ssh/id_ed25519.pub").read_text().strip())
    out = rb.server(pi, "sudo ./add-http-user.sh phone").stdout
    phone_pw = re.search(r"password: (\S+)", out).group(1)

    # 6. Desktop: the ssh config block, then move the store's history to the Pi.
    for line in ("Host passvault-vps", "Host passvault-pi", "User git", "ProxyJump passvault-vps",
                 "IdentitiesOnly yes", "ConnectTimeout 10",
                 "git ls-remote ssh://passvault-pi/srv/git/password-store.git"):
        rb.check(line)
    ssh_conf = home / ".ssh" / "config"
    ssh_conf.write_text(f"Host passvault-pi\n  HostName 127.0.0.1\n  Port {pi.ssh_port}\n  User git\n"
                        f"  IdentityFile {key}\n  IdentitiesOnly yes\n"
                        f"  UserKnownHostsFile {home / '.ssh/known_hosts'}\n  StrictHostKeyChecking accept-new\n")
    gh = tmp_path / "gnupg"
    gh.mkdir(mode=0o700)
    personal = sc.keygen(gh, "personal test")
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "adb").write_text(sc.FAKE_ADB)
    (bin_ / "adb").chmod(0o755)
    store = tmp_path / "store"
    env = {
        "PATH": f"{bin_}:{os.environ['PATH']}", "HOME": str(home), "GNUPGHOME": str(gh),
        "PASSWORD_STORE_DIR": str(store), "LANG": "C.UTF-8",
        "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t.invalid",
        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t.invalid",
        "GIT_SSH_COMMAND": f"ssh -F {ssh_conf} -o BatchMode=yes",
        "FAKE_ADB_LOG": str(tmp_path / "adb.log"), "FAKE_ADB_COPY": str(tmp_path / "pushed.asc"),
    }
    try:
        run(["pass", "init", personal], env, check=True)
        run(["pass", "git", "init"], env, check=True)
        for name in ("web/github.com/me", "tokens/hetzner", "top"):
            run(["pass", "insert", "-m", name], env, input=f"secret-{name}\n", check=True)
        old = bare(tmp_path / "aibots.git")  # stands in for git.aibots.services
        run(["git", "-C", str(store), "remote", "add", "origin", str(old)], env, check=True)
        branch = run(["git", "-C", str(store), "symbolic-ref", "--short", "HEAD"], env).stdout.strip()
        run(["git", "-C", str(store), "push", "-q", "-u", "origin", branch], env, check=True)

        rb.desktop(env, "scripts/configure-remotes.sh ssh://passvault-pi/srv/git/password-store.git")
        remotes = run(["git", "-C", str(store), "remote", "-v"], env).stdout
        assert "origin\tssh://passvault-pi/srv/git/password-store.git" in remotes
        assert f"mirror\t{old}" in remotes
        pi_head = pi.exec("git", "--git-dir", "/srv/git/password-store.git", "rev-parse", branch).stdout.strip()
        assert pi_head == run(["git", "-C", str(store), "rev-parse", "HEAD"], env).stdout.strip()

        # 7. The phone key, the second recipient, then a sync from the app's backend.
        rb.check("scripts/phone-key.sh")
        p, phone_fpr = sc.phone_key(env, tmp_path)
        assert p.returncode == 0 and phone_fpr, p.stderr
        rb.desktop(env, "scripts/add-recipient.sh <PHONE_FPR>", PHONE_FPR=phone_fpr)
        rb.desktop(env, "scripts/verify-recipients.sh")
        assert set((store / ".gpg-id").read_text().split()) == {personal, phone_fpr}

        sys.path.insert(0, str(REPO_ROOT / "gui"))
        from passvault.store import PassStore
        # The desktop env only around the sync: podman itself needs the real HOME.
        with monkeypatch.context() as m:
            for k, v in env.items():
                m.setenv(k, v)
            result = PassStore(store).sync()
        assert result.ok and "origin/" in result.detail and "mirror/" in result.detail, result.detail
        local = run(["git", "-C", str(store), "rev-parse", "HEAD"], env).stdout.strip()
        assert pi.exec("git", "--git-dir", "/srv/git/password-store.git", "rev-parse", branch).stdout.strip() \
            == local
        assert run(["git", "--git-dir", str(old), "rev-parse", branch], env).stdout.strip() == local

        # 8. The phone: HTTPS through the VPS forward as `phone`, then decrypt with its key only.
        rb.check("https://phone@vault.vgorata.com:8443/password-store.git")
        port = vps.port(8443)
        genv = git_env(pi, port=port, home=tmp_path / "phone-home")
        url = f"https://phone:{phone_pw}@{HOST}:{port}/password-store.git"
        clone = tmp_path / "phone-clone"
        # No -b: the app clones the default branch, whatever the store's branch is called.
        r = run(["git", "clone", "-q", url, str(clone)], env=genv)
        assert r.returncode == 0, r.stderr
        phone_gh = tmp_path / "phone-gnupg"
        phone_gh.mkdir(mode=0o700)
        penv = {**env, "GNUPGHOME": str(phone_gh)}
        assert sc.import_phone_secret(penv, tmp_path / "pushed.asc") == phone_fpr
        try:
            files = sorted(f for f in clone.rglob("*.gpg") if ".git" not in f.parts)
            assert len(files) == 3
            for f in files:
                d = run(["gpg", "--batch", "--pinentry-mode", "loopback", "--passphrase", "phone-pass",
                         "-d", str(f)], penv)
                assert d.returncode == 0 and d.stdout.startswith("secret-"), (f, d.stderr)
        finally:
            subprocess.run(["gpgconf", "--kill", "all"], env=penv)

        # 9. Lost phone: cut off its HTTPS access first, then remove its key.
        text = RUNBOOK.read_text()
        assert text.index("sudo ./remove-http-user.sh phone") < text.index("scripts/remove-recipient.sh <PHONE_FPR>")
        rb.server(pi, "sudo ./remove-http-user.sh phone")
        assert run(["git", "ls-remote", url], env=genv).returncode != 0
        r = rb.desktop(env, "scripts/remove-recipient.sh <PHONE_FPR>", PHONE_FPR=phone_fpr)
        assert (store / ".gpg-id").read_text().split() == [personal]
    finally:
        subprocess.run(["gpgconf", "--kill", "all"], env={**os.environ, "GNUPGHOME": str(gh)})
