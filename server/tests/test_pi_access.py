import re

from server_harness import HOST, SERVER, USERS, git_env, run


def can_list(pi, user, password):
    r = run(["git", "ls-remote", f"https://{user}:{password}@{HOST}:{pi.https_port}/password-store.git"],
            env=git_env(pi))
    return r.returncode == 0


def add_user(pi, name, password=None):
    args = ["/opt/passvault/server/add-http-user.sh"] + (["--password-stdin"] if password else []) + [name]
    return pi.exec(*args, input=(password + "\n") if password else None, check=False)


def test_add_user_generates_password(pi):
    r = add_user(pi, "laptop")
    assert r.returncode == 0, r.stderr
    pw = re.search(r"password: (\S+)", r.stdout).group(1)
    assert re.fullmatch(r"[A-Za-z0-9]{32}", pw)
    assert can_list(pi, "laptop", pw)
    r2 = add_user(pi, "laptop")
    pw2 = re.search(r"password: (\S+)", r2.stdout).group(1)
    assert pw2 != pw
    assert not can_list(pi, "laptop", pw) and can_list(pi, "laptop", pw2)
    assert pi.sh(f"grep -c '^laptop:' {USERS}").stdout.strip() == "1"


def test_add_user_password_from_stdin(pi):
    r = add_user(pi, "tablet", "chosen-Pass_1")
    assert r.returncode == 0, r.stderr
    assert "chosen-Pass_1" not in r.stdout
    assert can_list(pi, "tablet", "chosen-Pass_1")


def test_password_not_in_process_args():
    text = (SERVER / "add-http-user.sh").read_text()
    assert "--plaintext" not in text
    assert "set -x" not in text
    # The password variable only ever feeds `openssl passwd -stdin` on stdin.
    uses = [l for l in text.splitlines() if "$password" in l or "${password}" in l]
    assert uses and all(("<<<" in l or "printf" in l or "[[" in l) for l in uses), uses


def test_remove_user_revokes(pi):
    add_user(pi, "old", "old-pass-123")
    assert can_list(pi, "old", "old-pass-123")
    r = pi.exec("/opt/passvault/server/remove-http-user.sh", "old", check=False)
    assert r.returncode == 0, r.stderr
    assert not can_list(pi, "old", "old-pass-123")


def test_invalid_names_refused(pi):
    before = pi.exec("cat", USERS).stdout
    for bad in ("Bad Name", "../x", "", "a" * 40, "x:y"):
        assert add_user(pi, bad, "pw-123456").returncode != 0, bad
    assert pi.exec("cat", USERS).stdout == before


def test_users_file_permissions(pi):
    add_user(pi, "perm", "pw-123456")
    assert pi.exec("stat", "-c", "%U:%G %a", USERS).stdout.strip() == "root:www-data 640"


def test_add_ssh_key_restricted(pi, tmp_path):
    run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(tmp_path / "k")])
    pub = (tmp_path / "k.pub").read_text().strip()
    r = pi.exec("/opt/passvault/server/add-ssh-key.sh", pub, check=False)
    assert r.returncode == 0, r.stderr
    line = [l for l in pi.exec("cat", "/srv/git/.ssh/authorized_keys").stdout.splitlines() if pub in l][0]
    assert line.startswith("no-port-forwarding,no-X11-forwarding,no-agent-forwarding,no-pty ")
    assert pi.exec("stat", "-c", "%U %a", "/srv/git/.ssh").stdout.strip() == "git 700"
    assert pi.exec("stat", "-c", "%U %a", "/srv/git/.ssh/authorized_keys").stdout.strip() == "git 600"
    again = pi.exec("/opt/passvault/server/add-ssh-key.sh", pub, check=False)
    assert again.returncode == 0
    n = pi.sh(f"grep -cF '{pub.split()[1]}' /srv/git/.ssh/authorized_keys").stdout.strip()
    assert n == "1"


def test_add_ssh_key_refuses_non_keys(pi):
    for bad in ("not a key", 'command="sh" ssh-ed25519 AAAA x', "ssh-ed25519 AAAA\nssh-rsa BBBB"):
        assert pi.exec("/opt/passvault/server/add-ssh-key.sh", bad, check=False).returncode != 0, bad
