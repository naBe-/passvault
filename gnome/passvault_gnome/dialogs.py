"""Dialogs: confirm, password generator, move, history."""

from collections.abc import Callable

from gi.repository import Adw, Gtk

from .forms import normalize_path, validate_path
from .worker import Latest, run_async


def confirm(parent, heading: str, body: str, action_label: str, destructive: bool,
            on_yes: Callable[[], None], on_no: Callable[[], None] | None = None) -> Adw.AlertDialog:
    d = Adw.AlertDialog(heading=heading, body=body)
    d.set_body_use_markup(False)
    d.add_response("cancel", "Cancel")
    d.add_response("ok", action_label)
    d.set_response_appearance("ok", Adw.ResponseAppearance.DESTRUCTIVE if destructive
                              else Adw.ResponseAppearance.SUGGESTED)
    d.set_default_response("cancel" if destructive else "ok")
    d.set_close_response("cancel")
    done = []

    def on_response(dialog, response):
        if done:  # one answer per dialog
            return
        done.append(response)
        dialog.force_close()
        if response == "ok":
            on_yes()
        elif on_no:
            on_no()

    d.connect("response", on_response)
    d.present(parent)
    return d


def _dialog_box(d: Adw.Dialog, title: str, content: Gtk.Widget) -> None:
    tv = Adw.ToolbarView(content=content)
    tv.add_top_bar(Adw.HeaderBar())
    d.set_title(title)
    d.set_child(tv)


class GeneratorDialog(Adw.Dialog):
    def __init__(self, client, on_pick: Callable[[str], None], on_error: Callable[[Exception], None]):
        super().__init__(content_width=420)
        self.client, self._on_pick, self._on_error = client, on_pick, on_error
        self._latest = Latest()
        self.length_row = Adw.SpinRow.new_with_range(8, 256, 1)
        self.length_row.set_title("Length")
        self.length_row.set_value(24)
        self.symbols_row = Adw.SwitchRow(title="Symbols", active=True)
        group = Adw.PreferencesGroup()
        group.add(self.length_row)
        group.add(self.symbols_row)
        self.preview = Gtk.Label(selectable=True, wrap=True, xalign=0)
        self.preview.set_wrap_mode(2)  # Pango.WrapMode.CHAR
        self.preview.add_css_class("monospace")
        self.preview.add_css_class("card")
        regen = Gtk.Button(label="Regenerate")
        regen.connect("clicked", lambda *_: self.regenerate())
        self.use_button = Gtk.Button(label="Use")
        self.use_button.add_css_class("suggested-action")
        self.use_button.connect("clicked", lambda *_: self._use())
        buttons = Gtk.Box(spacing=6, halign=Gtk.Align.END)
        buttons.append(regen)
        buttons.append(self.use_button)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=12,
                      margin_bottom=12, margin_start=12, margin_end=12)
        for w in (group, self.preview, buttons):
            box.append(w)
        _dialog_box(self, "Generate password", box)
        self.length_row.connect("notify::value", lambda *_: self.regenerate())
        self.symbols_row.connect("notify::active", lambda *_: self.regenerate())
        self.set_default_widget(self.use_button)
        self.regenerate()

    def regenerate(self) -> None:
        n = self._latest.next()
        length, symbols = int(self.length_row.get_value()), self.symbols_row.get_active()
        self.preview.set_text("")
        run_async(lambda: self.client.generate(length, symbols),
                  lambda pw: self._latest.is_current(n) and self.preview.set_text(pw),
                  lambda e: self._latest.is_current(n) and self._on_error(e))

    def _use(self) -> None:
        pw = self.preview.get_text()
        if pw:
            self._latest.next()  # drop any late reply
            self.force_close()
            self._on_pick(pw)


class MoveDialog(Adw.Dialog):
    """Ask for a new path; refuses folders and invalid paths, confirms overwrites."""

    def __init__(self, parent, path: str, items: list[dict], on_move: Callable[[str], None]):
        super().__init__(content_width=460)
        self._parent, self._path, self._items, self._on_move = parent, path, items, on_move
        self.path_row = Adw.EntryRow(title="New path", text=path)
        self.path_row.connect("entry-activated", lambda *_: self.submit())
        group = Adw.PreferencesGroup()
        group.add(self.path_row)
        self.error_label = Gtk.Label(xalign=0, wrap=True)
        self.error_label.add_css_class("error")
        self.move_button = Gtk.Button(label="Move")
        self.move_button.add_css_class("suggested-action")
        self.move_button.connect("clicked", lambda *_: self.submit())
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=12,
                      margin_bottom=12, margin_start=12, margin_end=12)
        for w in (group, self.error_label, self.move_button):
            box.append(w)
        _dialog_box(self, f"Move {path}", box)

    def submit(self) -> None:
        raw = self.path_row.get_text()
        problem = validate_path(raw)
        if problem:
            self.error_label.set_text(problem)
            return
        to = normalize_path(raw)
        paths = {i["path"] for i in self._items}
        if to == self._path:
            self.error_label.set_text("That is the current path")
            return
        if any(p.startswith(to + "/") for p in paths):
            self.error_label.set_text(f"{to} is a folder: give the full new path, e.g. {to}/{self._path.rsplit('/', 1)[-1]}")
            return
        self.error_label.set_text("")
        if to in paths:
            confirm(self._parent, f"Overwrite {to}?", "The existing entry will be replaced.",
                    "Overwrite", True, lambda: self._go(to))
            return
        self._go(to)

    def _go(self, to: str) -> None:
        self.force_close()
        self._on_move(to)


class HistoryDialog(Adw.Dialog):
    def __init__(self, commits: list[dict]):
        super().__init__(content_width=560, content_height=480)
        group = Adw.PreferencesGroup()
        self.rows = []
        for c in commits:
            r = Adw.ActionRow(title=c["message"], subtitle=f"{c['date']} · {c['hash'][:8]}")
            r.set_use_markup(False)
            group.add(r)
            self.rows.append(r)
        if not commits:
            group.add(Adw.ActionRow(title="No history (store is not a git repository?)"))
        page = Adw.PreferencesPage()
        page.add(group)
        _dialog_box(self, "History", page)
