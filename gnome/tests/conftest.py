import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

GNOME_DIR = Path(__file__).resolve().parents[1]
REPO = GNOME_DIR.parent
BACKEND_CMD = [str(REPO / "gui" / ".venv" / "bin" / "passvault-gui")]
sys.path.insert(0, str(GNOME_DIR))


_broadway = None
_session_tmp = None


def _stop(pid: int) -> None:
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    wait_exit(pid)


def _throwaway_session_env() -> None:
    """Point the whole session at throwaway dirs. Fixtures monkeypatch per-test dirs on
    top; when they restore the environment, it falls back to these, never to the real
    runtime dir, store or keyring (a backend started late would otherwise serve them)."""
    global _session_tmp
    import tempfile
    _session_tmp = Path(tempfile.mkdtemp(prefix="passvault-gnome-tests-"))
    for name, var in (("run", "XDG_RUNTIME_DIR"), ("store", "PASSWORD_STORE_DIR"), ("gnupg", "GNUPGHOME")):
        d = _session_tmp / name
        d.mkdir(mode=0o700)
        os.environ[var] = str(d)


def _free_display():
    import socket
    for n in range(20, 80):
        with socket.socket() as so:
            if so.connect_ex(("127.0.0.1", 8080 + n)) != 0:
                return n
    return None


def pytest_configure(config):
    """Headless GTK: a private broadway display, no session bus, no dconf.

    Must run before anything imports Gtk (Gtk opens the display at import).
    """
    global _broadway
    _throwaway_session_env()
    os.environ["DBUS_SESSION_BUS_ADDRESS"] = "disabled:"
    os.environ["GSETTINGS_BACKEND"] = "memory"
    os.environ.pop("WAYLAND_DISPLAY", None)
    os.environ.pop("DISPLAY", None)
    exe = shutil.which("gtk4-broadwayd")
    n = _free_display() if exe else None
    if n is None:
        return
    _broadway = subprocess.Popen([exe, f":{n}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    os.environ["GDK_BACKEND"] = "broadway"
    os.environ["BROADWAY_DISPLAY"] = f":{n}"
    sock = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / f"broadway{n + 1}.socket"
    end = time.monotonic() + 5
    while not sock.exists() and time.monotonic() < end:
        time.sleep(0.05)


def pytest_unconfigure(config):
    if _broadway is not None:
        _broadway.terminate()
        _broadway.wait(5)
    if _session_tmp is not None:
        # A backend that still got started against the session dirs: stop it, then clean up.
        from passvault_gnome.session import read_session
        s = read_session()
        if s is not None:
            _stop(s.pid)
        subprocess.run(["gpgconf", "--kill", "all"], capture_output=True)
        shutil.rmtree(_session_tmp, ignore_errors=True)


@pytest.fixture(scope="session")
def display():
    if _broadway is None:
        pytest.skip("gtk4-broadwayd not available")
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Gdk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Gdk, Gtk  # importing Gtk opens the display
    if not Gtk.init_check() or Gdk.Display.get_default() is None:
        pytest.fail("gtk4-broadwayd is running but GTK could not open its display")
    return True


def spin_until(cond, timeout=10.0):
    from gi.repository import GLib
    ctx = GLib.MainContext.default()
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        if not ctx.iteration(False):
            time.sleep(0.01)
    return bool(cond())


def spin(seconds):
    spin_until(lambda: False, seconds)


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
def store_env(gnupghome, tmp_path, monkeypatch):
    """Throwaway store + runtime dir; never the real ~/.password-store."""
    store = tmp_path / "store"
    runtime = tmp_path / "run"
    runtime.mkdir(mode=0o700)
    monkeypatch.setenv("GNUPGHOME", str(gnupghome[0]))
    monkeypatch.setenv("PASSWORD_STORE_DIR", str(store))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    for k, v in {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t.invalid",
                 "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t.invalid"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("PASSWORD_STORE_GPG_OPTS", raising=False)
    env = dict(os.environ)
    _run(["pass", "init", gnupghome[1]], env)
    _run(["pass", "git", "init"], env)
    return store


def wait_exit(pid, timeout=10):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.05)


@pytest.fixture
def backend(store_env):
    from passvault_gnome.session import read_session

    proc = subprocess.Popen(BACKEND_CMD + ["--no-browser"], stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    end = time.monotonic() + 10
    s = None
    while time.monotonic() < end:
        s = read_session()
        if s and s.pid == proc.pid:
            break
        time.sleep(0.05)
    else:
        proc.kill()
        pytest.fail("backend did not start")
    yield s, store_env
    if proc.poll() is None:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()


@pytest.fixture
def client(backend):
    from passvault_gnome.client import ApiClient

    s, _ = backend
    return ApiClient(lambda: s)


@pytest.fixture
def ui(display, backend):
    """The real app wired to the throwaway backend; yields (app, window, client)."""
    from passvault_gnome.app import PassvaultApp
    from passvault_gnome.launcher import Backend

    app = PassvaultApp(Backend(cmd=BACKEND_CMD))
    app.register(None)
    app.activate()
    win = app.window
    assert spin_until(lambda: win.loaded, 15), "window did not load"
    yield app, win, app.client
    app.cleanup()  # closes app.backend: it starts nothing from here on
    win.destroy()
    spin(0.05)
    for pid in app.backend.started:  # e.g. the replacement after a test stopped the backend
        _stop(pid)
