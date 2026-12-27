import os
import subprocess
from pathlib import Path

import pytest

from desktop_harness import SCRIPTS, import_phone_secret, keygen, phone_key, run

BINARY = bytes(range(256)) * 8  # every byte value, as a .p12 would have


def sh(name, env, *args):
    return run([str(SCRIPTS / name), *args], env)


@pytest.fixture
def vault(store, env, tmp_path):
    """The store fixture (3 text entries, one nested) plus a binary entry and a phone key."""
    (store / "certs").mkdir()
    enc = subprocess.run(["gpg", "--batch", "-e", "-r", env["PERSONAL_FPR"], "-o", str(store / "certs/c.p12.gpg")],
                         env=env, input=BINARY, capture_output=True)
    assert enc.returncode == 0, enc.stderr
    run(["pass", "git", "add", "certs/c.p12.gpg"], env, check=True)
    run(["pass", "git", "commit", "-qm", "binary"], env, check=True)
    # Fake adb mode keeps a copy of the phone's secret key (what the phone would import).
    p, fpr = phone_key(env, tmp_path)
    assert p.returncode == 0, p.stderr
    phone_home = tmp_path / "phone"
    phone_home.mkdir(mode=0o700)
    penv = {**env, "GNUPGHOME": str(phone_home)}
    assert import_phone_secret(penv, tmp_path / "pushed.asc") == fpr
    yield store, fpr, penv
    subprocess.run(["gpgconf", "--kill", "all"], env=penv)


def entries(store):
    return sorted(p for p in store.rglob("*.gpg") if ".git" not in p.parts)


def phone_decrypt(penv, path):
    return subprocess.run(["gpg", "--batch", "--pinentry-mode", "loopback", "--passphrase", "phone-pass",
                           "-d", str(path)], env=penv, capture_output=True)


def test_add_recipient_reencrypts_all(vault, env):
    store, fpr, penv = vault
    r = sh("add-recipient.sh", env, fpr)
    assert r.returncode == 0, r.stdout + r.stderr
    assert set((store / ".gpg-id").read_text().split()) == {env["PERSONAL_FPR"], fpr}
    assert sh("verify-recipients.sh", env).returncode == 0
    for e in entries(store):
        d = phone_decrypt(penv, e)
        assert d.returncode == 0, (e, d.stderr)
        if e.name == "c.p12.gpg":
            assert d.stdout == BINARY
        else:
            assert d.stdout.startswith(b"secret-")
    log = run(["git", "-C", str(store), "log", "-1", "--format=%s"], env).stdout
    assert "eencrypt" in log, log


def test_verify_lists_entries_missing_recipient(vault, env):
    store, fpr, penv = vault
    assert sh("add-recipient.sh", env, fpr).returncode == 0
    target = store / "tokens/hetzner.gpg"
    target.unlink()
    subprocess.run(["gpg", "--batch", "-e", "-r", env["PERSONAL_FPR"], "-o", str(target)], env=env,
                   input=b"secret-tokens/hetzner\n", check=True, capture_output=True)
    r = sh("verify-recipients.sh", env)
    assert r.returncode == 1
    missing = [l for l in r.stdout.splitlines() if l.startswith("MISSING")]
    assert missing == [f"MISSING tokens/hetzner {fpr}"], r.stdout


def test_add_recipient_rerun_completes(vault, env):
    store, fpr, penv = vault
    assert sh("add-recipient.sh", env, fpr).returncode == 0
    target = store / "tokens/hetzner.gpg"
    target.unlink()
    subprocess.run(["gpg", "--batch", "-e", "-r", env["PERSONAL_FPR"], "-o", str(target)], env=env,
                   input=b"secret-tokens/hetzner\n", check=True, capture_output=True)
    assert sh("verify-recipients.sh", env).returncode == 1
    r = sh("add-recipient.sh", env, fpr)
    assert r.returncode == 0, r.stdout + r.stderr
    assert sh("verify-recipients.sh", env).returncode == 0
    assert phone_decrypt(penv, target).returncode == 0


def test_add_recipient_refuses_unknown_key(vault, env):
    store, fpr, penv = vault
    before = (store / ".gpg-id").read_text()
    r = sh("add-recipient.sh", env, "A" * 40)
    assert r.returncode != 0 and "keyring" in r.stderr
    r = sh("add-recipient.sh", env, "not-a-fingerprint")
    assert r.returncode != 0
    assert (store / ".gpg-id").read_text() == before


def test_remove_recipient(vault, env):
    store, fpr, penv = vault
    assert sh("add-recipient.sh", env, fpr).returncode == 0
    r = sh("remove-recipient.sh", env, fpr)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (store / ".gpg-id").read_text().split() == [env["PERSONAL_FPR"]]
    assert sh("verify-recipients.sh", env).returncode == 0
    for e in entries(store):
        assert phone_decrypt(penv, e).returncode != 0, e
    assert "remove-http-user.sh" in r.stdout and "history" in r.stdout and "rotate" in r.stdout


def test_remove_last_recipient_refused(vault, env):
    store, fpr, penv = vault
    r = sh("remove-recipient.sh", env, env["PERSONAL_FPR"])
    assert r.returncode != 0 and "last" in r.stderr
    assert (store / ".gpg-id").read_text().split() == [env["PERSONAL_FPR"]]


def test_never_touches_real_store(env, tmp_path):
    """PASSWORD_STORE_DIR unset + HOME=tmp: the scripts use tmp/.password-store.

    GNUPGHOME stays set to the throwaway keyring on purpose: with it unset, gpg's
    default home shares the default agent socket (/run/user/UID/gnupg) with the
    real keyring. That the scripts never pick a gpg home of their own is checked
    statically below.
    """
    home = tmp_path / "fakehome"
    home.mkdir()
    phone = keygen(Path(env["GNUPGHOME"]), "second key")
    base = {k: v for k, v in env.items() if k != "PASSWORD_STORE_DIR"}
    base["HOME"] = str(home)
    run(["pass", "init", env["PERSONAL_FPR"]], base, check=True)
    run(["pass", "git", "init"], base, check=True)
    run(["pass", "insert", "-m", "x"], base, input="secret-x\n", check=True)
    assert sh("verify-recipients.sh", base).returncode == 0
    r = sh("add-recipient.sh", base, phone)
    assert r.returncode == 0, r.stdout + r.stderr
    assert phone in (home / ".password-store/.gpg-id").read_text()
    for name in ("add-recipient.sh", "remove-recipient.sh", "verify-recipients.sh", "lib.sh",
                 "phone-key.sh", "configure-remotes.sh"):
        # phone-key.sh's own throwaway keyring ($work/gnupg) is the one allowed gpg home.
        text = (SCRIPTS / name).read_text().replace('GNUPGHOME="$work/gnupg"', "")
        assert "/.gnupg" not in text and "GNUPGHOME=" not in text, name
        assert ".password-store" not in text.replace("${PASSWORD_STORE_DIR:-$HOME/.password-store}", ""), name


def _reencrypt_to(env, store, entry, *fprs):
    target = store / f"{entry}.gpg"
    target.unlink()
    args = ["gpg", "--batch", "--trust-model", "always", "-e", "-o", str(target)]
    for f in fprs:
        args += ["-r", f]
    subprocess.run(args, env=env, input=f"secret-{entry}\n".encode(), check=True, capture_output=True)


def test_verify_reports_entry_still_readable_by_removed_key(vault, env):
    """An interrupted remove-recipient leaves entries encrypted to the lost key."""
    store, fpr, penv = vault
    assert sh("add-recipient.sh", env, fpr).returncode == 0
    assert sh("remove-recipient.sh", env, fpr).returncode == 0
    _reencrypt_to(env, store, "tokens/hetzner", env["PERSONAL_FPR"], fpr)  # skipped by an interrupted run
    r = sh("verify-recipients.sh", env)
    assert r.returncode == 1, r.stdout
    extra = [l for l in r.stdout.splitlines() if l.startswith("EXTRA")]
    assert len(extra) == 1 and extra[0].startswith("EXTRA tokens/hetzner "), r.stdout


def test_remove_recipient_rerun_completes(vault, env):
    store, fpr, penv = vault
    assert sh("add-recipient.sh", env, fpr).returncode == 0
    assert sh("remove-recipient.sh", env, fpr).returncode == 0
    _reencrypt_to(env, store, "tokens/hetzner", env["PERSONAL_FPR"], fpr)
    r = sh("remove-recipient.sh", env, fpr)
    assert r.returncode == 0, r.stdout + r.stderr
    assert sh("verify-recipients.sh", env).returncode == 0
    assert phone_decrypt(penv, store / "tokens/hetzner.gpg").returncode != 0
