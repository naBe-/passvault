"""Read-only view of one entry: masked secret, fields, OTP, notes, file download."""

import os
from collections.abc import Callable

from gi.repository import Adw, Gio, GLib, Gtk, Pango

from .forms import TEMPLATES, VERBATIM
from .worker import Latest, run_async

MASK = "••••••••"


def _row(title: str, subtitle: str = "") -> Adw.ActionRow:
    r = Adw.ActionRow(title=title, subtitle=subtitle)
    r.set_use_markup(False)  # entry data is never markup
    r.set_subtitle_selectable(True)
    return r


def _icon_button(icon: str, tooltip: str, cb=None) -> Gtk.Button:
    b = Gtk.Button(icon_name=icon, tooltip_text=tooltip, valign=Gtk.Align.CENTER)
    b.add_css_class("flat")
    if cb:
        b.connect("clicked", lambda *_: cb())
    return b


def _text_view(text: str, monospace: bool) -> Gtk.TextView:
    tv = Gtk.TextView(editable=False, cursor_visible=False, monospace=monospace,
                      wrap_mode=Gtk.WrapMode.WORD_CHAR, top_margin=8, bottom_margin=8,
                      left_margin=8, right_margin=8)
    tv.get_buffer().set_text(text)
    tv.add_css_class("card")
    return tv


class EntryView(Gtk.Box):
    """`client`, `copy(value)` and `on_error(exc)` come from the window."""

    def __init__(self, client, copy: Callable[[str], None], on_error: Callable[[Exception], None]):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.client, self._copy, self._on_error = client, copy, on_error
        self._latest = Latest()
        self.entry: dict | None = None
        self.current_path: str | None = None
        self.current_kind: str | None = None
        self.otp_code: str | None = None
        self.otp_remaining = 0
        self.otp_source: int | None = None
        self._otp_in_flight = False
        self.otp_row: Adw.ActionRow | None = None
        self.secret_row: Adw.ActionRow | None = None
        self.reveal_button: Gtk.ToggleButton | None = None
        self.copy_secret_button: Gtk.Button | None = None
        self.download_button: Gtk.Button | None = None
        self._rows: list[Adw.ActionRow] = []
        # Wired by the window (Task 5): called with the current path.
        self.on_edit: Callable[[dict], None] | None = None
        self.on_move: Callable[[str], None] | None = None
        self.on_delete: Callable[[str], None] | None = None

        self.actions = Gtk.Box(spacing=6, halign=Gtk.Align.END, margin_top=12)
        self.edit_button = Gtk.Button(label="Edit")
        self.move_button = Gtk.Button(label="Move")
        self.delete_button = Gtk.Button(label="Delete")
        self.delete_button.add_css_class("destructive-action")
        self.edit_button.connect("clicked", lambda *_: self.on_edit and self.entry and self.on_edit(self.entry))
        self.move_button.connect("clicked", lambda *_: self.on_move and self.current_path and self.on_move(self.current_path))
        self.delete_button.connect("clicked", lambda *_: self.on_delete and self.current_path and self.on_delete(self.current_path))
        for b in (self.edit_button, self.move_button, self.delete_button):
            self.actions.append(b)

        self.heading = Gtk.Label(xalign=0, wrap=True, selectable=True)
        self.heading.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.heading.add_css_class("title-2")
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=18,
                        margin_bottom=18, margin_start=12, margin_end=12)
        inner.append(self.heading)
        inner.append(self.body)
        inner.append(self.actions)
        clamp = Adw.Clamp(maximum_size=720, child=inner)
        self.append(Gtk.ScrolledWindow(child=clamp, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER))

    # -- public -----------------------------------------------------------------
    def rows(self) -> list[Adw.ActionRow]:
        return list(self._rows)

    def clear(self) -> None:
        self._latest.next()
        self._stop_otp()
        self.entry = self.current_path = self.current_kind = None
        self._reset_body()
        self.heading.set_text("")

    def show(self, path: str, kind: str = "entry") -> None:
        n = self._latest.next()
        self._stop_otp()
        self.entry = None
        self.current_path, self.current_kind = path, kind
        self._reset_body()
        self.heading.set_text(path)
        if kind == "file":
            self._show_file(path)
            return
        self.body.append(Adw.Spinner() if hasattr(Adw, "Spinner") else Gtk.Spinner(spinning=True))
        run_async(lambda: self.client.get_entry(path),
                  lambda e: self._latest.is_current(n) and self._render(e, n),
                  lambda exc: self._latest.is_current(n) and self._failed(exc))

    # -- rendering --------------------------------------------------------------
    def _reset_body(self) -> None:
        self._rows = []
        self.otp_row = self.secret_row = self.reveal_button = self.copy_secret_button = None
        self.download_button = None
        while (c := self.body.get_first_child()) is not None:
            self.body.remove(c)
        self.actions.set_visible(True)
        self.edit_button.set_visible(True)

    def _failed(self, exc: Exception) -> None:
        self._reset_body()
        self._on_error(exc)

    def _group(self) -> Adw.PreferencesGroup:
        g = Adw.PreferencesGroup()
        self.body.append(g)
        return g

    def _add(self, group, row) -> Adw.ActionRow:
        self._rows.append(row)
        group.add(row)
        return row

    def _render(self, e: dict, n: int) -> None:
        self._reset_body()
        self.entry = e
        t = e["type"]
        if t in VERBATIM:
            self.body.append(Gtk.Label(label=t.upper(), xalign=0, css_classes=["dim-label", "caption-heading"]))
            self.body.append(_text_view(e["content"], monospace=True))
            copy = Gtk.Button(label="Copy content", halign=Gtk.Align.START)
            copy.connect("clicked", lambda *_: self._copy(e["content"]))
            self.body.append(copy)
            return
        g = self._group()
        if t != "note":
            label = next(f.label for f in TEMPLATES[t] if f.name == "secret")
            self.secret_row = self._add(g, _row(label, MASK))
            self.reveal_button = Gtk.ToggleButton(icon_name="view-reveal-symbolic",
                                                  tooltip_text="Reveal", valign=Gtk.Align.CENTER)
            self.reveal_button.add_css_class("flat")
            self.reveal_button.connect("toggled", self._on_reveal)
            self.copy_secret_button = _icon_button("edit-copy-symbolic", "Copy",
                                                   lambda: self._copy(e["secret"] or ""))
            self.secret_row.add_suffix(self.reveal_button)
            self.secret_row.add_suffix(self.copy_secret_button)
            labels = {f.name: f.label for f in TEMPLATES[t]}
            for k, v in e["fields"].items():
                row = self._add(g, _row(labels.get(k, k), v))
                if k == "url" and v.lower().startswith(("https://", "http://")):
                    row.add_suffix(_icon_button("web-browser-symbolic", "Open",
                                                lambda v=v: Gtk.UriLauncher.new(v).launch(self.get_root(), None, None)))
                row.add_suffix(_icon_button("edit-copy-symbolic", "Copy", lambda v=v: self._copy(v)))
        if e.get("otp"):
            self.otp_row = self._add(g, _row("2FA code", "…"))
            self.otp_row.add_suffix(_icon_button("edit-copy-symbolic", "Copy code",
                                                 lambda: self.otp_code and self._copy(self.otp_code)))
            self._fetch_otp(n)
        if e["body"]:
            self.body.append(Gtk.Label(label="Note" if t == "note" else "Notes", xalign=0,
                                       css_classes=["dim-label", "caption-heading"]))
            self.body.append(_text_view(e["body"], monospace=False))

    def _on_reveal(self, button) -> None:
        if self.entry and self.secret_row:
            self.secret_row.set_subtitle((self.entry["secret"] or "") if button.get_active() else MASK)

    # -- OTP --------------------------------------------------------------------
    def _fetch_otp(self, n: int) -> None:
        if self._otp_in_flight:
            return  # one refresh at a time (it may be waiting at pinentry)
        self._otp_in_flight = True
        path = self.current_path

        def ok(r):
            if self._latest.is_current(n):
                self._otp_in_flight = False
                self._got_otp(r, n)

        def err(exc):
            if self._latest.is_current(n):
                self._otp_in_flight = False
                self._otp_failed(exc)

        run_async(lambda: self.client.otp(path), ok, err)

    def _got_otp(self, r: dict, n: int) -> None:
        self.otp_code, self.otp_remaining = r["code"], int(r["remaining"])
        self._paint_otp()
        if self.otp_source is None:
            self.otp_source = GLib.timeout_add_seconds(1, self._tick, n)

    def _tick(self, n: int) -> bool:
        if not self._latest.is_current(n):
            return GLib.SOURCE_REMOVE  # _stop_otp already cleared the id
        self.otp_remaining -= 1
        if self.otp_remaining <= 0:
            self._fetch_otp(n)
        else:
            self._paint_otp()
        return GLib.SOURCE_CONTINUE

    def _paint_otp(self) -> None:
        if self.otp_row:
            self.otp_row.set_subtitle(f"{self.otp_code}  ·  {self.otp_remaining}s")

    def _otp_failed(self, exc: Exception) -> None:
        self._stop_otp()
        if self.otp_row:
            self.otp_row.set_subtitle("unavailable")
        self._on_error(exc)

    def _stop_otp(self) -> None:
        if self.otp_source is not None:
            GLib.source_remove(self.otp_source)
        self.otp_source = None
        self.otp_code = None
        self.otp_remaining = 0
        self._otp_in_flight = False

    # -- files ------------------------------------------------------------------
    def _show_file(self, path: str) -> None:
        self.edit_button.set_visible(False)
        g = self._group()
        row = self._add(g, _row("Encrypted file", os.path.basename(path)))
        self.download_button = Gtk.Button(label="Download…", valign=Gtk.Align.CENTER)
        self.download_button.connect("clicked", lambda *_: self._download(path))
        row.add_suffix(self.download_button)

    def _download(self, path: str) -> None:
        dialog = Gtk.FileDialog(initial_name=os.path.basename(path))

        def chosen(d, res):
            try:
                gfile = d.save_finish(res)
            except GLib.Error:
                return  # cancelled
            target = gfile.get_path()
            run_async(lambda: save_bytes(target, self.client.get_file(path)),
                      lambda _: None, self._on_error)

        dialog.save(self.get_root(), None, chosen)


def save_bytes(target: str, data: bytes) -> None:
    """Write a decrypted file readable only by the user.

    A fresh 0600 temp file in the same folder is renamed over the target, so an
    existing file's loose mode is not inherited and a symlink is replaced, not followed.
    """
    import tempfile
    folder = os.path.dirname(os.path.abspath(target))
    fd, tmp = tempfile.mkstemp(prefix=".passvault-", dir=folder)  # O_EXCL, mode 0600
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, target)
    except BaseException:
        os.unlink(tmp)
        raise
