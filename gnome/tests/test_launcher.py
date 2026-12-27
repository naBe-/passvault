import os
import signal
import subprocess
import time

import pytest

from conftest import BACKEND_CMD, wait_exit
from passvault_gnome import launcher
from passvault_gnome.client import ApiClient, ApiError
from passvault_gnome.launcher import Backend, BackendStartFailed, default_backend_cmd


@pytest.fixture
def owned():
    """Kill backends a test started through Backend."""
    pids = []
    yield pids
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            continue
        wait_exit(pid)


def test_starts_backend_when_none(store_env, owned):
    b = Backend(cmd=BACKEND_CMD)
    s = b.ensure()
    owned.append(s.pid)
    assert ApiClient(lambda: s).health()["api"] == 1


def test_reuses_running_backend(backend, monkeypatch):
    s, _ = backend

    def no_popen(*a, **k):
        raise AssertionError("spawned a second backend")

    monkeypatch.setattr(launcher.subprocess, "Popen", no_popen)
    assert Backend(cmd=BACKEND_CMD).ensure().pid == s.pid


def test_start_failure_times_out(store_env):
    t = time.monotonic()
    with pytest.raises(BackendStartFailed):
        Backend(cmd=["false"], start_timeout=1).ensure()
    assert time.monotonic() - t < 3


def test_default_cmd_env_override(monkeypatch):
    monkeypatch.setenv("PASSVAULT_GUI_CMD", "/x/y --flag")
    assert default_backend_cmd() == ["/x/y", "--flag"]


def test_default_cmd_finds_repo_venv(monkeypatch):
    monkeypatch.delenv("PASSVAULT_GUI_CMD", raising=False)
    assert default_backend_cmd() == BACKEND_CMD


def test_client_recovers_after_backend_restart(store_env, owned):
    b = Backend(cmd=BACKEND_CMD)
    c = ApiClient(b.session, on_auth_lost=b.invalidate)
    assert c.items() == []
    first = b.session().pid
    owned.append(first)
    os.kill(first, signal.SIGTERM)
    wait_exit(first)
    assert c.items() == []
    second = b.session().pid
    owned.append(second)
    assert second != first


def test_retry_after_token_change(backend):
    """A 401 (e.g. a backend replaced behind our back) re-reads the session once."""
    s, _ = backend
    from passvault_gnome.session import Session
    sessions = [Session(s.port, "stale", s.pid), s]
    calls = []
    c = ApiClient(lambda: sessions[0], on_auth_lost=lambda: (calls.append(1), sessions.pop(0)))
    assert c.items() == []
    assert calls == [1]


def test_no_retry_on_404(backend):
    s, _ = backend
    n = []

    def get():
        n.append(1)
        return s

    lost = []
    c = ApiClient(get, on_auth_lost=lambda: lost.append(1))
    with pytest.raises(ApiError) as ei:
        c.get_entry("nope")
    assert ei.value.code == "not_found"
    assert len(n) == 1 and lost == []


def test_retry_after_connection_refused(backend):
    """A session that points at a dead port (backend crashed) is refreshed once."""
    import socket
    from passvault_gnome.session import Session
    s, _ = backend
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    dead = sock.getsockname()[1]
    sock.close()
    sessions = [Session(dead, s.token, s.pid), s]
    lost = []
    c = ApiClient(lambda: sessions[0], on_auth_lost=lambda: (lost.append(1), sessions.pop(0)))
    assert c.items() == []
    assert lost == [1]


def test_closed_backend_never_starts_one(store_env, monkeypatch):
    # A shutting-down app must not leave a backend behind (one started after a test's
    # teardown ran with the real environment and served the real store).
    def no_popen(*a, **k):
        raise AssertionError("started a backend after close()")

    monkeypatch.setattr(launcher.subprocess, "Popen", no_popen)
    b = Backend(cmd=BACKEND_CMD)
    b.close()
    with pytest.raises(BackendStartFailed):
        b.ensure()
    with pytest.raises(BackendStartFailed):
        b.session()


def test_backend_remembers_what_it_started(store_env, owned):
    b = Backend(cmd=BACKEND_CMD)
    s = b.ensure()
    owned.append(s.pid)
    assert b.started == [s.pid]
    assert Backend(cmd=BACKEND_CMD).ensure().pid == s.pid  # reused, not started
