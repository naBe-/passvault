import os
import re
import subprocess
from pathlib import Path

from desktop_harness import REPO_ROOT, SCRIPTS, import_phone_secret, phone_key, run


def secret_fprs(env):
    out = run(["gpg", "--batch", "--with-colons", "--list-secret-keys"], env).stdout
    return [l.split(":")[9] for l in out.splitlines() if l.startswith("fpr:")]


def public_fprs(env):
    out = run(["gpg", "--batch", "--with-colons", "--list-keys"], env).stdout
    return [l.split(":")[9] for l in out.splitlines() if l.startswith("fpr:")]


def workdir(stderr):
    m = re.search(r"working in (\S+)", stderr)
    return Path(m.group(1)) if m else None


def test_phone_key_generates_and_imports_public_only(env, tmp_path):
    p, fpr = phone_key(env, tmp_path)
    assert p.returncode == 0, p.stderr
    assert fpr and re.fullmatch(r"[0-9A-F]{40}", fpr)
    assert fpr in public_fprs(env)
    assert fpr not in secret_fprs(env)
    log = (tmp_path / "adb.log").read_text().splitlines()
    assert log[0].startswith("push ") and log[0].endswith(" /sdcard/Download/passvault-phone.asc")
    assert log[-1] == "shell rm -f /sdcard/Download/passvault-phone.asc"
    wd = workdir(p.stderr)
    assert wd is not None and not wd.exists()


def test_phone_key_secret_matches_public(env, tmp_path):
    p, fpr = phone_key(env, tmp_path)
    assert p.returncode == 0, p.stderr
    phone_home = tmp_path / "phone"
    phone_home.mkdir(mode=0o700)
    penv = {**env, "GNUPGHOME": str(phone_home)}
    assert import_phone_secret(penv, tmp_path / "pushed.asc") == fpr
    assert fpr in secret_fprs(penv)
    msg = tmp_path / "msg.asc"
    run(["gpg", "--batch", "--trust-model", "always", "-ea", "-r", fpr, "-o", str(msg)], env, input="hello phone")
    try:
        # Fresh agent, nothing cached: the key really is passphrase-protected.
        for wrong in ("", "nope"):
            r = run(["gpg", "--batch", "--pinentry-mode", "loopback", "--passphrase", wrong, "-d", str(msg)], penv)
            assert r.returncode != 0, wrong
        dec = run(["gpg", "--batch", "--pinentry-mode", "loopback", "--passphrase", "phone-pass", "-d", str(msg)],
                  penv)
        assert dec.returncode == 0 and dec.stdout == "hello phone", dec.stderr
    finally:
        subprocess.run(["gpgconf", "--kill", "all"], env=penv)


def test_phone_key_name_in_uid(env, tmp_path):
    p, fpr = phone_key(env, tmp_path, extra=("--name", "Tab S9"))
    assert p.returncode == 0, p.stderr
    uid = run(["gpg", "--batch", "--with-colons", "--list-keys", fpr], env).stdout
    assert "passvault phone (Tab S9)" in uid and "@" not in uid


def test_transfer_failure_still_deletes_secret(env, tmp_path):
    p, fpr = phone_key(env, tmp_path, fake_exit=1)
    assert p.returncode != 0
    assert "adb push failed" in p.stderr and "--no-adb" in p.stderr
    wd = workdir(p.stderr)
    assert wd is not None and not wd.exists()


def test_no_adb_mode(env, tmp_path):
    p, fpr = phone_key(env, tmp_path, extra=("--no-adb",))
    assert p.returncode == 0, p.stderr
    assert not (tmp_path / "adb.log").exists()
    assert fpr in public_fprs(env)
    assert not workdir(p.stderr).exists()


def test_empty_passphrase_refused(env, tmp_path):
    p, fpr = phone_key(env, tmp_path, passphrase="")
    assert p.returncode != 0 and "passphrase" in p.stderr.lower()
    assert fpr is None


def test_phone_key_never_writes_to_repo(env, tmp_path):
    before = subprocess.run(["git", "-C", str(REPO_ROOT), "status", "--porcelain"], capture_output=True, text=True).stdout
    phone_key(env, tmp_path)
    after = subprocess.run(["git", "-C", str(REPO_ROOT), "status", "--porcelain"], capture_output=True, text=True).stdout
    assert before == after


def test_abort_after_push_deletes_key_on_phone(env, tmp_path):
    """Ctrl+C / closed terminal at the 'press Enter' prompt: the phone copy goes too."""
    import signal
    import time
    r_fd, w_fd = os.pipe()
    os.write(w_fd, b"phone-pass\n")
    os.close(w_fd)
    e = {**env, "PHONE_KEY_PASSPHRASE_FD": str(r_fd)}
    p = subprocess.Popen([str(SCRIPTS / "phone-key.sh")], env=e, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True, pass_fds=(r_fd,))
    os.close(r_fd)
    log = tmp_path / "adb.log"
    end = time.monotonic() + 60
    while not (log.exists() and "push " in log.read_text()) and time.monotonic() < end:
        time.sleep(0.1)
    time.sleep(0.3)
    p.send_signal(signal.SIGINT)
    out, err = p.communicate(timeout=30)
    assert p.returncode != 0
    assert log.read_text().splitlines()[-1] == "shell rm -f /sdcard/Download/passvault-phone.asc"
    wd = workdir(err)
    assert wd is not None and not wd.exists()
    assert "passvault phone" not in run(["gpg", "--batch", "--list-keys"], env).stdout  # no orphan key


def test_failed_handover_leaves_no_orphan_public_key(env, tmp_path):
    p, fpr = phone_key(env, tmp_path, fake_exit=1)
    assert p.returncode != 0
    assert "passvault phone" not in run(["gpg", "--batch", "--list-keys"], env).stdout
    assert "shell rm -f /sdcard/Download/passvault-phone.asc" in (tmp_path / "adb.log").read_text()
