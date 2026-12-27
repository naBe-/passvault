import json
import os
import subprocess
import sys
import time
import urllib.request

import pytest

from passvault.server import idle_expired


def test_idle_expired():
    assert idle_expired(0, 899, 900) is False
    assert idle_expired(0, 900, 900) is True


@pytest.fixture
def runtime(tmp_path, store, monkeypatch):
    rt = tmp_path / "rt"
    rt.mkdir(mode=0o700)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(rt))
    return rt


def launch(*args):
    return subprocess.Popen([sys.executable, "-m", "passvault.server", *args], env=dict(os.environ),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def wait_for(cond, timeout=15):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.1)
    return False


def health(sess):
    req = urllib.request.Request(f"http://127.0.0.1:{sess['port']}/api/v1/health",
                                 headers={"Authorization": f"Bearer {sess['token']}"})
    with urllib.request.urlopen(req, timeout=5) as r:
        return r.status, json.load(r)


def test_end_to_end_idle_exit(runtime):
    sf = runtime / "passvault" / "session.json"
    p = launch("--no-browser", "--idle-minutes", "0.05", "--check-seconds", "0.5")
    try:
        assert wait_for(sf.exists), p.stderr.read1().decode() if p.poll() is not None else "no session file"
        sess = json.loads(sf.read_text())
        assert sess["pid"] == p.pid
        assert wait_for(lambda: _ok(sess))
        assert p.wait(timeout=20) == 0
        assert not sf.exists()
    finally:
        if p.poll() is None:
            p.kill()


def _ok(sess):
    try:
        return health(sess)[0] == 200
    except OSError:
        return False


def test_second_launch_reuses_and_sigterm_cleans_up(runtime):
    sf = runtime / "passvault" / "session.json"
    p = launch("--no-browser")
    try:
        assert wait_for(sf.exists)
        before = sf.read_text()
        assert wait_for(lambda: _ok(json.loads(before)))
        q = launch("--no-browser")
        assert q.wait(timeout=10) == 0
        assert sf.read_text() == before
        p.terminate()
        assert p.wait(timeout=10) == 0
        assert not sf.exists()
    finally:
        if p.poll() is None:
            p.kill()


def test_binds_loopback_only(runtime):
    sf = runtime / "passvault" / "session.json"
    p = launch("--no-browser")
    try:
        assert wait_for(sf.exists)
        port = json.loads(sf.read_text())["port"]
        out = subprocess.run(["ss", "-ltnH", f"sport = :{port}"], capture_output=True, text=True).stdout
        local = [line.split()[3] for line in out.splitlines()]
        assert local == [f"127.0.0.1:{port}"]
    finally:
        p.terminate()
        p.wait(timeout=10)
