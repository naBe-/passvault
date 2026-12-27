"""Tests for the final-review fixes (OTP single flight, private downloads, timeouts, late saves)."""
import os
import time

from conftest import spin, spin_until

OTP = "otpauth://totp/x?secret=JBSWY3DPEHPK3PXP"


def login(secret, **fields):
    return {"type": "login", "secret": secret, "fields": fields, "body": "", "otp_uri": None}


def reload(win):
    win.loaded = False
    win.load()
    assert spin_until(lambda: win.loaded)


def show(win, path):
    win.select_path(path)
    v = win.entry_view
    assert spin_until(lambda: v.entry is not None and v.entry["path"] == path)
    return v


def test_otp_refresh_single_flight(ui):
    """A refresh waiting (e.g. at pinentry) must not trigger one decrypt per second."""
    app, win, client = ui
    b = login("pw")
    b["otp_uri"] = OTP
    client.put_entry("o", b)
    reload(win)
    v = show(win, "o")
    assert spin_until(lambda: v.otp_code is not None)
    real, calls = client.otp, []

    def slow(path):
        calls.append(path)
        time.sleep(3)
        return real(path)

    client.otp = slow
    v.otp_remaining = 1  # next tick refreshes
    spin(3.5)
    assert len(calls) == 1


def test_switching_entries_stops_running_otp_timer(ui):
    from gi.repository import GLib
    app, win, client = ui
    b = login("pw")
    b["otp_uri"] = OTP
    client.put_entry("a", b)
    client.put_entry("b", login("pw"))
    reload(win)
    v = show(win, "a")
    assert spin_until(lambda: v.otp_source is not None)
    old = v.otp_source
    show(win, "b")
    assert v.otp_source is None
    assert GLib.MainContext.default().find_source_by_id(old) is None


def test_save_bytes_overwrite_is_private(tmp_path):
    from passvault_gnome.entry_view import save_bytes
    target = tmp_path / "client.p12"
    target.write_bytes(b"old")
    target.chmod(0o644)
    save_bytes(str(target), b"secret")
    assert target.read_bytes() == b"secret"
    assert (target.stat().st_mode & 0o777) == 0o600


def test_save_bytes_replaces_symlink_not_its_target(tmp_path):
    from passvault_gnome.entry_view import save_bytes
    elsewhere = tmp_path / "elsewhere"
    elsewhere.write_bytes(b"keep")
    link = tmp_path / "link.p12"
    link.symlink_to(elsewhere)
    save_bytes(str(link), b"secret")
    assert elsewhere.read_bytes() == b"keep"
    assert not link.is_symlink() and link.read_bytes() == b"secret"


def test_timeout_toasts_instead_of_banner(ui):
    from passvault_gnome.client import ApiError
    app, win, client = ui
    seen = []
    win.toast = seen.append
    win.show_error(ApiError("timeout", detail="timed out"))
    assert not win.banner.get_revealed()
    assert seen and "may still complete" in seen[0]


def test_late_save_does_not_close_newer_editor(ui):
    app, win, client = ui
    client.put_entry("s", login("1"))
    reload(win)
    v = show(win, "s")
    v.edit_button.emit("clicked")
    ed = win.editor
    real = client.put_entry

    def slow(path, body):
        time.sleep(1)
        return real(path, body)

    client.put_entry = slow
    ed.rows["secret"].set_text("2")
    ed.save()
    win.start_new()
    win.active_dialog.emit("response", "ok")  # discard the (saving) editor
    spin(0.1)
    new = win.editor
    assert new is not ed
    new.rows["secret"].set_text("typing")
    spin(1.5)
    assert win.editor is new and new.rows["secret"].get_text() == "typing"
    assert client.get_entry("s")["secret"] == "2"


def test_first_load_error_shows_retry(display, backend):
    from passvault_gnome.app import PassvaultApp
    from passvault_gnome.client import ApiError
    from passvault_gnome.launcher import Backend
    from conftest import BACKEND_CMD
    app = PassvaultApp(Backend(cmd=BACKEND_CMD))

    def broken():
        raise ApiError("internal", 500)

    app.client.items = broken
    app.register(None)
    app.activate()
    win = app.window
    try:
        assert spin_until(lambda: win.stack.get_visible_child_name() == "failed", 10)
        assert win.retry_button.get_visible()
    finally:
        app.cleanup()
        win.destroy()
