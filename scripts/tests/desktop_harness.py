"""Throwaway GNUPGHOME / store / HOME and a fake adb. Never the real keyring or vault."""
import os
import subprocess
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
REPO_ROOT = SCRIPTS.parent

FAKE_ADB = """#!/usr/bin/env bash
echo "$*" >> "$FAKE_ADB_LOG"
if [[ "$1" == push ]]; then
  [[ "${FAKE_ADB_EXIT:-0}" == 0 ]] || exit "$FAKE_ADB_EXIT"
  cp "$2" "$FAKE_ADB_COPY"
fi
exit 0
"""


def run(args, env, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    return subprocess.run(args, env=env, **kw)


def keygen(home: Path, name: str, passphrase: str | None = None) -> str:
    env = {**os.environ, "GNUPGHOME": str(home)}
    prot = f"Passphrase: {passphrase}\n" if passphrase else "%no-protection\n"
    batch = (f"{prot}Key-Type: eddsa\nKey-Curve: ed25519\nKey-Usage: sign\nSubkey-Type: ecdh\n"
             f"Subkey-Curve: cv25519\nSubkey-Usage: encrypt\nName-Real: {name}\nExpire-Date: 0\n%commit\n")
    subprocess.run(["gpg", "--batch", "--pinentry-mode", "loopback", "--gen-key"], env=env, input=batch,
                   text=True, check=True, capture_output=True)
    out = run(["gpg", "--batch", "--with-colons", "--list-secret-keys", name], env).stdout
    return next(l.split(":")[9] for l in out.splitlines() if l.startswith("fpr:"))


@pytest.fixture
def env(tmp_path):
    """Isolated environment: HOME, GNUPGHOME (with a 'personal' key), store, fake adb."""
    home = tmp_path / "home"
    gh = tmp_path / "g"
    bin_ = tmp_path / "bin"
    for d in (home, gh, bin_):
        d.mkdir(mode=0o700)
    (bin_ / "adb").write_text(FAKE_ADB)
    (bin_ / "adb").chmod(0o755)
    e = {
        "PATH": f"{bin_}:{os.environ['PATH']}", "HOME": str(home), "GNUPGHOME": str(gh),
        "PASSWORD_STORE_DIR": str(tmp_path / "store"), "LANG": "C.UTF-8",
        "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t.invalid",
        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t.invalid",
        "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1",
        "FAKE_ADB_LOG": str(tmp_path / "adb.log"), "FAKE_ADB_COPY": str(tmp_path / "pushed.asc"),
    }
    e["PERSONAL_FPR"] = keygen(gh, "personal test")
    yield e
    subprocess.run(["gpgconf", "--kill", "all"], env={**os.environ, "GNUPGHOME": str(gh)})


@pytest.fixture
def store(env):
    run(["pass", "init", env["PERSONAL_FPR"]], env, check=True)
    run(["pass", "git", "init"], env, check=True)
    for name in ("web/github.com/me", "tokens/hetzner", "top"):
        run(["pass", "insert", "-m", name], env, input=f"secret-{name}\n", check=True)
    return Path(env["PASSWORD_STORE_DIR"])


def git(cwd, *args, env=None):
    return run(["git", "-C", str(cwd), *args], env or os.environ).stdout


def phone_key(env, tmp_path, passphrase="phone-pass", extra=(), stdin="\n", fake_exit=0):
    """Run phone-key.sh with the passphrase on a pipe fd; returns (CompletedProcess, fpr|None)."""
    r_fd, w_fd = os.pipe()
    os.write(w_fd, (passphrase + "\n").encode())
    os.close(w_fd)
    e = {**env, "PHONE_KEY_PASSPHRASE_FD": str(r_fd), "FAKE_ADB_EXIT": str(fake_exit)}
    try:
        p = subprocess.run([str(SCRIPTS / "phone-key.sh"), *extra], env=e, input=stdin, text=True,
                           capture_output=True, pass_fds=(r_fd,), timeout=120)
    finally:
        os.close(r_fd)
    fpr = None
    lines = p.stdout.strip().splitlines()
    if lines and lines[-1].startswith("PHONE_FPR="):
        fpr = lines[-1].split("=", 1)[1]
    return p, fpr


def import_phone_secret(penv, asc: Path, passphrase="phone-pass"):
    """Import the phone's secret key into a throwaway keyring, ready to decrypt.

    gpg 2.4's agent converts an imported protected key on first use, and in loopback
    mode that first use often fails with "Bad passphrase" (always, when the data
    comes on stdin). So: decrypt a probe file with the right passphrase, up to three
    tries; once one works the key is converted for good. A key protected with any
    other passphrase never decrypts here, however many tries. Then restart the agent
    so no passphrase stays cached.
    """
    home = Path(penv["GNUPGHOME"])
    run(["gpg", "--batch", "--import", str(asc)], penv, check=True)
    fpr = next(l.split(":")[9] for l in run(["gpg", "--batch", "--with-colons", "--list-keys"], penv).stdout
               .splitlines() if l.startswith("fpr:"))
    probe = home / "probe.asc"
    run(["gpg", "--batch", "--trust-model", "always", "-ea", "-r", fpr, "-o", str(probe)], penv, input="probe",
        check=True)
    for _ in range(3):
        dec = run(["gpg", "--batch", "--pinentry-mode", "loopback", "--passphrase", passphrase, "-d", str(probe)],
                  penv)
        if dec.returncode == 0:
            break
    assert dec.returncode == 0 and dec.stdout == "probe", dec.stderr
    subprocess.run(["gpgconf", "--kill", "all"], env=penv)
    return fpr
