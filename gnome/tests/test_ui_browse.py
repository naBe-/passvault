from conftest import BACKEND_CMD, spin, spin_until

OTP = "otpauth://totp/x?secret=JBSWY3DPEHPK3PXP"


def login(secret, **fields):
    return {"type": "login", "secret": secret, "fields": fields, "body": "", "otp_uri": None}


def seed(client):
    client.put_entry("web/github.com/me", login("ghpw", login="me", url="https://github.com"))
    client.put_entry("notes/plain", {"type": "note", "secret": None, "fields": {}, "body": "hello\n", "otp_uri": None})
    client.put_entry("top", login("toppw"))


def reload(win):
    win.loaded = False
    win.load()
    assert spin_until(lambda: win.loaded)


def test_startup_lists_items(ui):
    app, win, client = ui
    seed(client)
    reload(win)
    assert win.visible_paths() == ["notes", "top", "web"]
    assert "3 entries" in win.title.get_subtitle()


def test_search_filters(ui):
    app, win, client = ui
    seed(client)
    reload(win)
    win.search.set_text("gh")
    assert spin_until(lambda: win.visible_paths()[:1] == ["web/github.com/me"])
    win.search.set_text("")
    assert spin_until(lambda: win.visible_paths() == ["notes", "top", "web"])


def test_select_path_expands_and_shows(ui):
    app, win, client = ui
    seed(client)
    reload(win)
    win.select_path("web/github.com/me")
    view = win.entry_view
    assert spin_until(lambda: view.entry is not None and view.entry["path"] == "web/github.com/me")
    assert "web/github.com/me" in win.visible_paths()


def test_view_masks_and_reveals(ui):
    app, win, client = ui
    seed(client)
    reload(win)
    view = win.entry_view
    win.select_path("top")
    assert spin_until(lambda: view.entry is not None and view.entry["path"] == "top")
    assert "toppw" not in view.secret_row.get_subtitle()
    view.reveal_button.set_active(True)
    assert view.secret_row.get_subtitle() == "toppw"
    win.select_path("web/github.com/me")
    assert spin_until(lambda: view.entry is not None and view.entry["path"] == "web/github.com/me")
    assert not view.reveal_button.get_active()
    assert "ghpw" not in view.secret_row.get_subtitle()


def test_markup_shown_literally(ui):
    app, win, client = ui
    client.put_entry("m", login("<b>pw</b>", login="<i>x</i>"))
    reload(win)
    view = win.entry_view
    win.select_path("m")
    assert spin_until(lambda: view.entry is not None and view.entry["path"] == "m")
    view.reveal_button.set_active(True)
    rows = view.rows()
    assert all(not r.get_use_markup() for r in rows)
    assert view.secret_row.get_subtitle() == "<b>pw</b>"
    assert any(r.get_subtitle() == "<i>x</i>" for r in rows)


def test_otp_row_counts_down(ui):
    app, win, client = ui
    body = login("pw")
    body["otp_uri"] = OTP
    client.put_entry("o", body)
    reload(win)
    view = win.entry_view
    win.select_path("o")
    assert spin_until(lambda: view.otp_code is not None)
    assert len(view.otp_code) == 6 and view.otp_code.isdigit()
    first = view.otp_remaining
    spin(2.2)
    assert view.otp_remaining != first
    assert view.otp_code in view.otp_row.get_subtitle()


def test_stale_entry_reply_ignored(ui):
    import time
    app, win, client = ui
    body = login("pwA")
    body["otp_uri"] = OTP
    client.put_entry("a", body)
    client.put_entry("b", login("pwB"))
    reload(win)
    real = client.get_entry

    def slow(path):
        if path == "a":
            time.sleep(1)
        return real(path)

    client.get_entry = slow
    view = win.entry_view
    view.show("a", "entry")
    view.show("b", "entry")
    spin(2)
    assert view.entry["path"] == "b"
    assert view.otp_source is None and view.otp_code is None


def test_copy_sets_clipboard(ui):
    from gi.repository import Gdk
    app, win, client = ui
    client.put_entry("c", login("copyme"))
    reload(win)
    view = win.entry_view
    win.select_path("c")
    assert spin_until(lambda: view.entry is not None and view.entry["path"] == "c")
    view.copy_secret_button.emit("clicked")
    out = []
    cb = Gdk.Display.get_default().get_clipboard()
    cb.read_text_async(None, lambda c, r: out.append(c.read_text_finish(r)))
    assert spin_until(lambda: out)
    assert out == ["copyme"]


def test_start_failure_page(display, store_env):
    from passvault_gnome.app import PassvaultApp
    from passvault_gnome.launcher import Backend
    app = PassvaultApp(Backend(cmd=["false"], start_timeout=1))
    app.register(None)
    app.activate()
    win = app.window
    assert spin_until(lambda: win.stack.get_visible_child_name() == "failed", 10)
    assert win.retry_button.get_visible()
    assert "Could not start" in win.failed_page.get_title()
    app.cleanup()
    win.destroy()
