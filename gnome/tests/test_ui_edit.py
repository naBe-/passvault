import os
import signal

from conftest import spin, spin_until, wait_exit

OTP = "otpauth://totp/x?secret=JBSWY3DPEHPK3PXP"


def login(secret, **fields):
    return {"type": "login", "secret": secret, "fields": fields, "body": "", "otp_uri": None}


def reload(win, select=None):
    win.loaded = False
    win.load(select=select)
    assert spin_until(lambda: win.loaded)


def record_toasts(win):
    seen = []
    win.toast = seen.append
    return seen


def respond(dialog, response):
    dialog.emit("response", response)
    spin(0.05)


def open_editor(win, path):
    win.select_path(path)
    view = win.entry_view
    assert spin_until(lambda: view.entry is not None and view.entry["path"] == path)
    view.edit_button.emit("clicked")
    assert win.editor is not None
    return win.editor


def test_new_login_saves(ui):
    app, win, client = ui
    win.start_new()
    ed = win.editor
    assert ed.type == "login"
    ed.rows["secret"].set_text("pw1")
    ed.rows["login"].set_text("me")
    ed.rows["url"].set_text("https://ex.com")
    assert ed.path_row.get_text() == "web/ex.com/me"
    ed.save()
    assert spin_until(lambda: win.editor is None)
    e = client.get_entry("web/ex.com/me")
    assert e["fields"] == {"login": "me", "url": "https://ex.com"} and e["secret"] == "pw1"
    assert spin_until(lambda: "web/ex.com/me" in [i["path"] for i in win.items])


def test_new_entry_type_switch_keeps_shared_values(ui):
    app, win, client = ui
    win.start_new()
    ed = win.editor
    ed.rows["secret"].set_text("keep")
    ed.set_type("token")
    assert ed.rows["secret"].get_text() == "keep"


def test_new_entry_overwrite_asks(ui):
    app, win, client = ui
    client.put_entry("dup", login("old"))
    reload(win)
    win.start_new()
    ed = win.editor
    ed.rows["secret"].set_text("new")
    ed.path_row.set_text("dup.gpg")
    ed.save()
    assert win.active_dialog is not None
    respond(win.active_dialog, "cancel")
    spin(0.3)
    assert client.get_entry("dup")["secret"] == "old"
    ed.save()
    respond(win.active_dialog, "ok")
    assert spin_until(lambda: client.get_entry("dup")["secret"] == "new")


def test_unchanged_save_makes_no_commit(ui):
    app, win, client = ui
    content = f"pw\r\n{OTP}\r\nlogin: bob\r\ntype: ssh\r\nlogin: again\r\n"
    client.put_entry("u", {"content": content})
    reload(win)
    before = len(client.log(500))
    toasts = record_toasts(win)
    ed = open_editor(win, "u")
    ed.save()
    assert spin_until(lambda: win.editor is None)
    assert "No changes" in toasts
    assert len(client.log(500)) == before
    assert client.get_entry("u")["content"] == content


def test_edit_entry_with_type_field_saves(ui):
    app, win, client = ui
    client.put_entry("t", {"content": "pw\nlogin: bob\ntype: ssh\n"})
    reload(win)
    ed = open_editor(win, "t")
    ed.rows["secret"].set_text("pw2")
    ed.save()
    assert spin_until(lambda: win.editor is None)
    e = client.get_entry("t")
    assert e["secret"] == "pw2" and e["fields"] == {"login": "bob", "type": "ssh"}


def test_verbatim_crlf_preserved_on_edit(ui):
    app, win, client = ui
    pem = "-----BEGIN PRIVATE KEY-----\r\nAAAA\r\n-----END PRIVATE KEY-----\r\n"
    client.put_entry("k", {"content": pem})
    reload(win)
    ed = open_editor(win, "k")
    buf = ed.rows["body"].get_buffer()
    text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True)
    buf.set_text(text.replace("AAAA", "BBBB"))
    ed.save()
    assert spin_until(lambda: win.editor is None)
    assert client.get_entry("k")["content"] == pem.replace("AAAA", "BBBB")


def test_generator_fills_password(ui):
    app, win, client = ui
    win.start_new()
    ed = win.editor
    ed.generate_button.emit("clicked")
    gen = win.active_dialog
    gen.length_row.set_value(32)
    gen.symbols_row.set_active(False)
    gen.regenerate()
    assert spin_until(lambda: len(gen.preview.get_text()) == 32)
    gen.use_button.emit("clicked")
    pw = ed.rows["secret"].get_text()
    assert len(pw) == 32 and pw.isalnum()


def test_move_refuses_existing_folder(ui):
    app, win, client = ui
    client.put_entry("a/x", login("1"))
    client.put_entry("web/y", login("2"))
    reload(win)
    win.select_path("a/x")
    view = win.entry_view
    assert spin_until(lambda: view.entry is not None)
    view.move_button.emit("clicked")
    dlg = win.active_dialog
    dlg.path_row.set_text("web")
    dlg.submit()
    assert "folder" in dlg.error_label.get_text()
    spin(0.3)
    assert sorted(i["path"] for i in client.items()) == ["a/x", "web/y"]
    dlg.path_row.set_text("b/x")
    dlg.submit()
    assert spin_until(lambda: sorted(i["path"] for i in client.items()) == ["b/x", "web/y"])
    assert spin_until(lambda: view.entry is not None and view.entry["path"] == "b/x")


def test_delete_after_confirm(ui):
    app, win, client = ui
    client.put_entry("gone", login("1"))
    reload(win)
    win.select_path("gone")
    view = win.entry_view
    assert spin_until(lambda: view.entry is not None)
    view.delete_button.emit("clicked")
    respond(win.active_dialog, "ok")
    assert spin_until(lambda: "gone" not in [i["path"] for i in client.items()])
    assert spin_until(lambda: "gone" not in win.visible_paths())


def test_dirty_guard_keeps_edits(ui):
    app, win, client = ui
    client.put_entry("one", login("1"))
    client.put_entry("two", login("2"))
    reload(win)
    ed = open_editor(win, "one")
    ed.rows["secret"].set_text("edited")
    assert ed.dirty
    win.select_path("two")
    assert win.active_dialog is not None
    respond(win.active_dialog, "cancel")
    assert win.editor is ed and ed.rows["secret"].get_text() == "edited"
    win.select_path("two")
    respond(win.active_dialog, "ok")
    assert win.editor is None
    assert spin_until(lambda: win.entry_view.entry is not None and win.entry_view.entry["path"] == "two")


def test_editor_survives_failed_save(ui, backend):
    from passvault_gnome.launcher import BackendStartFailed
    app, win, client = ui
    client.put_entry("s", login("1"))
    reload(win)
    ed = open_editor(win, "s")
    ed.rows["secret"].set_text("unsaved")
    s, _ = backend
    os.kill(s.pid, signal.SIGTERM)
    wait_exit(s.pid)

    def down():
        raise BackendStartFailed("down")

    client._get_session = down
    ed.save()
    assert spin_until(lambda: win.banner.get_revealed())
    assert win.editor is ed and ed.rows["secret"].get_text() == "unsaved"


def test_upload_and_download_file(ui, tmp_path):
    from passvault_gnome.entry_view import save_bytes
    app, win, client = ui
    win.start_new()
    ed = win.editor
    ed.set_type("file")
    ed.path_row.set_text("certs/c.p12")
    ed.upload_bytes(b"\x00\x01\x02")
    assert spin_until(lambda: win.editor is None)
    assert client.get_file("certs/c.p12") == b"\x00\x01\x02"
    target = tmp_path / "out.p12"
    save_bytes(str(target), client.get_file("certs/c.p12"))
    assert target.read_bytes() == b"\x00\x01\x02" and (target.stat().st_mode & 0o777) == 0o600


def test_upload_too_large_refused(ui):
    app, win, client = ui
    toasts = record_toasts(win)
    win.start_new()
    ed = win.editor
    ed.set_type("file")
    ed.path_row.set_text("big.bin")
    ed.upload_bytes(b"\0" * (10 * 1024 * 1024 + 1))
    assert any("10 MiB" in t for t in toasts)
    assert win.editor is ed


def test_sync_reports_detail(ui):
    app, win, client = ui
    toasts = record_toasts(win)
    win.sync_button.emit("clicked")
    assert spin_until(lambda: any("no remote configured" in t for t in toasts))


def test_history_lists_commits(ui):
    app, win, client = ui
    client.put_entry("h1", login("1"))
    client.put_entry("h2", login("2"))
    n = len(client.log(50))
    win.activate_action("win.history", None)
    assert spin_until(lambda: win.active_dialog is not None and hasattr(win.active_dialog, "rows"))
    assert len(win.active_dialog.rows) == n
