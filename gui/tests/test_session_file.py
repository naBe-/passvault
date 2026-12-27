import json
import os
import stat

import pytest

from passvault import session_file


@pytest.fixture(autouse=True)
def runtime(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    return tmp_path


def test_write_permissions_and_read(runtime):
    p = session_file.write(8123, "t")
    assert p == runtime / "passvault" / "session.json"
    assert stat.S_IMODE(p.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(p.stat().st_mode) == 0o600
    d = session_file.read()
    assert d == {"port": 8123, "token": "t", "pid": os.getpid()}


def test_dead_pid_reads_none(runtime):
    p = session_file.write(8123, "t")
    p.write_text(json.dumps({"port": 1, "token": "x", "pid": 2**22 + 12345}))
    assert session_file.read() is None


def test_missing_or_corrupt_reads_none(runtime):
    assert session_file.read() is None
    p = session_file.write(1, "t")
    p.write_text("{not json")
    assert session_file.read() is None


def test_remove(runtime):
    p = session_file.write(1, "t")
    session_file.remove()
    assert not p.exists()
    session_file.remove()  # idempotent


def test_tightens_existing_dir(runtime):
    (runtime / "passvault").mkdir(mode=0o755)
    p = session_file.write(1, "t")
    assert stat.S_IMODE(p.parent.stat().st_mode) == 0o700
