import json
import os
import subprocess

from passvault_gnome.session import Session, read_session, session_path


def _write(monkeypatch, tmp_path, data, mode=0o600):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    p = session_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(data if isinstance(data, str) else json.dumps(data))
    p.chmod(mode)
    return p


def test_reads_valid_session(monkeypatch, tmp_path):
    _write(monkeypatch, tmp_path, {"port": 1, "token": "t", "pid": os.getpid()})
    assert read_session() == Session(1, "t", os.getpid())


def test_missing_or_bad_json_is_none(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    assert read_session() is None
    _write(monkeypatch, tmp_path, "{nope")
    assert read_session() is None
    _write(monkeypatch, tmp_path, {"port": "1", "token": "t", "pid": os.getpid()})
    assert read_session() is None
    _write(monkeypatch, tmp_path, [1, 2])
    assert read_session() is None


def test_dead_pid_is_none(monkeypatch, tmp_path):
    p = subprocess.Popen(["true"])
    p.wait()
    _write(monkeypatch, tmp_path, {"port": 1, "token": "t", "pid": p.pid})
    assert read_session() is None


def test_group_readable_is_none(monkeypatch, tmp_path):
    _write(monkeypatch, tmp_path, {"port": 1, "token": "t", "pid": os.getpid()}, mode=0o640)
    assert read_session() is None


def test_fallback_without_xdg_runtime_dir(monkeypatch, tmp_path):
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert session_path() == tmp_path / ".cache" / "passvault-runtime" / "passvault" / "session.json"
