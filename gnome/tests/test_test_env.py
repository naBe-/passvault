"""The GNOME test session never points at the real runtime dir, store or keyring, so
nothing a test starts late (after monkeypatch restored the environment) can reach them."""
import os
from pathlib import Path


def test_session_environment_is_throwaway():
    home = Path.home()
    assert os.environ.get("XDG_RUNTIME_DIR") not in (None, f"/run/user/{os.getuid()}")
    store = os.environ.get("PASSWORD_STORE_DIR")
    assert store and Path(store) != home / ".password-store"
    gnupg = os.environ.get("GNUPGHOME")
    assert gnupg and Path(gnupg) != home / ".gnupg"


def test_app_cleanup_closes_its_backend(display, store_env):
    from passvault_gnome.app import PassvaultApp
    from passvault_gnome.launcher import Backend
    app = PassvaultApp(Backend(cmd=["false"], start_timeout=1))
    app.cleanup()
    assert app.backend.closed
