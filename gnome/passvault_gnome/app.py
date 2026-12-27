"""Adw.Application: connects to (or starts) the backend and owns the window."""

import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib  # noqa: E402

from . import APP_ID  # noqa: E402
from .client import ApiClient, ApiError  # noqa: E402
from .clipboard import ClipboardGuard  # noqa: E402
from .launcher import Backend  # noqa: E402
from .worker import run_async  # noqa: E402

HEARTBEAT_SECONDS = 120  # backend idle-exits after 900 s without requests
DEFAULT_CLEAR_SECONDS = 45


class PassvaultApp(Adw.Application):
    def __init__(self, backend: Backend | None = None):
        super().__init__(application_id=APP_ID)
        self.backend = backend or Backend()
        self.client = ApiClient(self.backend.session, on_auth_lost=self.backend.invalidate)
        self.window = None
        self.clear_seconds = DEFAULT_CLEAR_SECONDS
        self._heartbeat = None
        self.clipboard = ClipboardGuard(self._clip_set, self._clip_read, self._schedule)
        self.set_accels_for_action("win.search", ["<Control>f"])
        self.set_accels_for_action("win.new", ["<Control>n"])

    # -- GApplication ---------------------------------------------------------------
    def do_activate(self):
        if self.window is not None:
            self.window.present()
            return
        from .window import MainWindow
        self.window = MainWindow(self, self.client, self.copy)
        self.window.retry_button.connect("clicked", lambda *_: self.connect_backend())
        self.window.present()
        self.connect_backend()

    def do_shutdown(self):
        self.cleanup()
        Adw.Application.do_shutdown(self)

    def cleanup(self) -> None:
        self.backend.close()
        if self._heartbeat is not None:
            GLib.source_remove(self._heartbeat)
            self._heartbeat = None
        self.clipboard.flush()
        # Let the async clipboard read/clear finish before the process goes.
        ctx = GLib.MainContext.default()
        for _ in range(50):
            if not ctx.iteration(False):
                break

    # -- backend --------------------------------------------------------------------
    def connect_backend(self) -> None:
        win = self.window
        win.show_starting()

        def ready(_session):
            run_async(self.client.health, self._got_health, lambda e: None)
            win.load()
            if self._heartbeat is None:
                self._heartbeat = GLib.timeout_add_seconds(HEARTBEAT_SECONDS, self._beat)

        run_async(self.backend.ensure, ready, win.show_failed)

    def _got_health(self, health: dict) -> None:
        self.clear_seconds = health.get("clipboard_clear_seconds", DEFAULT_CLEAR_SECONDS)

    def _beat(self) -> bool:
        def ok(_):
            if self.window:
                self.window.banner.set_revealed(False)

        def err(e):
            if self.window:
                self.window.show_error(e if isinstance(e, ApiError) else ApiError("offline", detail=str(e)))

        run_async(self.client.health, ok, err)
        return GLib.SOURCE_CONTINUE

    # -- clipboard ------------------------------------------------------------------
    def copy(self, value: str) -> None:
        self.clipboard.copy(value, self.clear_seconds)
        if self.window:
            self.window.toast(f"Copied · clears in {self.clear_seconds} s")

    @staticmethod
    def _clip():
        return Gdk.Display.get_default().get_clipboard()

    def _clip_set(self, text: str) -> None:
        self._clip().set(text)

    def _clip_read(self, cb) -> None:
        def done(c, res):
            try:
                cb(c.read_text_finish(res))
            except GLib.Error:
                cb(None)
        self._clip().read_text_async(None, done)

    @staticmethod
    def _schedule(seconds: float, fn):
        state = {"id": None}

        def fire():
            state["id"] = None
            fn()
            return GLib.SOURCE_REMOVE

        state["id"] = GLib.timeout_add(int(seconds * 1000), fire)

        def cancel():
            if state["id"] is not None:
                GLib.source_remove(state["id"])
                state["id"] = None
        return cancel


def main() -> int:
    return PassvaultApp().run(sys.argv)
