import os
import subprocess
from pathlib import Path

import pytest


def _run(args, env, **kw):
    return subprocess.run(args, env=env, check=True, capture_output=True, text=True, **kw)


@pytest.fixture(scope="session")
def gnupghome(tmp_path_factory):
    # Short path: gpg-agent sockets have a path length limit.
    home = Path(tmp_path_factory.mktemp("g"))
    home.chmod(0o700)
    env = {**os.environ, "GNUPGHOME": str(home)}
    batch = (
        "%no-protection\nKey-Type: eddsa\nKey-Curve: ed25519\nKey-Usage: sign\n"
        "Subkey-Type: ecdh\nSubkey-Curve: cv25519\nSubkey-Usage: encrypt\n"
        "Name-Real: passvault test\nName-Email: test@passvault.invalid\nExpire-Date: 0\n%commit\n"
    )
    _run(["gpg", "--batch", "--gen-key"], env, input=batch)
    out = _run(["gpg", "--batch", "--with-colons", "--list-secret-keys"], env).stdout
    fpr = next(l.split(":")[9] for l in out.splitlines() if l.startswith("fpr:"))
    yield home, fpr
    subprocess.run(["gpgconf", "--kill", "all"], env=env)


@pytest.fixture
def gpg_fpr(gnupghome):
    return gnupghome[1]


@pytest.fixture
def store_env(gnupghome, tmp_path, monkeypatch):
    store = tmp_path / "store"
    monkeypatch.setenv("GNUPGHOME", str(gnupghome[0]))
    monkeypatch.setenv("PASSWORD_STORE_DIR", str(store))
    monkeypatch.setenv("GIT_AUTHOR_NAME", "t")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "t@t.invalid")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "t")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "t@t.invalid")
    monkeypatch.delenv("PASSWORD_STORE_GPG_OPTS", raising=False)
    return store


@pytest.fixture
def store(store_env, gpg_fpr):
    env = dict(os.environ)
    _run(["pass", "init", gpg_fpr], env)
    _run(["pass", "git", "init"], env)
    return store_env
