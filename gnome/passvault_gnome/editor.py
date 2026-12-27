"""Add/edit form built from the entry-type templates."""

from gi.repository import Adw, GLib, Gtk

from .forms import (TEMPLATES, TYPES, VERBATIM, Form, entry_to_form, form_to_body, is_unchanged,
                    normalize_path, suggest_path, validate_extra_key, validate_path)

MAX_FILE_BYTES = 10 * 1024 * 1024


def _buffer_text(tv: Gtk.TextView) -> str:
    b = tv.get_buffer()
    return b.get_text(b.get_start_iter(), b.get_end_iter(), True)


class Editor(Gtk.Box):
    """`win` supplies client, items, toast(), show_error(), confirm(), open_generator(),
    editor_saved(path) and editor_cancelled()."""

    def __init__(self, win, entry: dict | None = None, type_: str = "login"):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.win, self.entry = win, entry
        self.is_new = entry is None
        self.form: Form = entry_to_form(entry) if entry else entry_to_form({"type": type_})
        self.type = self.form.type
        self.rows: dict[str, Gtk.Widget] = {}
        self.extra_rows: list[tuple[Adw.EntryRow, Adw.EntryRow, Gtk.Widget]] = []
        self.generate_button: Gtk.Button | None = None
        self.path_row: Adw.EntryRow | None = None
        self._path_edited = False
        self._suggesting = False
        self._saving = False

        self.inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=18,
                             margin_bottom=18, margin_start=12, margin_end=12)
        heading = Gtk.Label(label="New entry" if self.is_new else f"Edit {entry['path']}",
                            xalign=0, wrap=True)
        heading.add_css_class("title-2")
        self.inner.append(heading)

        top = Adw.PreferencesGroup()
        if self.is_new:
            self.type_row = Adw.ComboRow(title="Type", model=Gtk.StringList.new(TYPES))
            self.type_row.set_selected(TYPES.index(self.type))
            self.type_row.connect("notify::selected", lambda r, _p: self.set_type(TYPES[r.get_selected()]))
            top.add(self.type_row)
            self.path_row = Adw.EntryRow(title="Path")
            self.path_row.connect("changed", self._on_path_changed)
            top.add(self.path_row)
        else:
            info = Adw.ActionRow(title=entry["path"], subtitle=f"type: {self.type}")
            info.set_use_markup(False)
            top.add(info)
        self.inner.append(top)

        self.fields_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.inner.append(self.fields_box)

        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda *_: self.win.editor_cancelled())
        self.save_button = Gtk.Button(label="Save")
        self.save_button.add_css_class("suggested-action")
        self.save_button.connect("clicked", lambda *_: self.save())
        buttons = Gtk.Box(spacing=6, halign=Gtk.Align.END)
        buttons.append(cancel)
        buttons.append(self.save_button)
        self.inner.append(buttons)

        self.append(Gtk.ScrolledWindow(child=Adw.Clamp(maximum_size=720, child=self.inner),
                                       vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER))
        self._build_fields()

    # -- building -------------------------------------------------------------------
    def set_type(self, type_: str) -> None:
        if not self.is_new or type_ == self.type:
            return
        self.collect()
        values = dict(self.form.values)  # keep what was typed in fields both types share
        self.form = entry_to_form({"type": type_})
        self.form.values.update({k: v for k, v in values.items() if k in self.form.values})
        self.type = type_
        if self.type_row.get_selected() != TYPES.index(type_):
            self.type_row.set_selected(TYPES.index(type_))
        self._build_fields()

    def _build_fields(self) -> None:
        while (c := self.fields_box.get_first_child()) is not None:
            self.fields_box.remove(c)
        self.rows, self.extra_rows, self.generate_button = {}, [], None
        if self.type == "file":
            upload = Gtk.Button(label="Choose file to upload…", halign=Gtk.Align.START)
            upload.connect("clicked", lambda *_: self._pick_file())
            self.fields_box.append(upload)
            self.save_button.set_visible(False)
            return
        self.save_button.set_visible(True)
        group = Adw.PreferencesGroup()
        self.fields_box.append(group)
        for f in TEMPLATES[self.type]:
            value = self.form.values.get(f.name, "")
            if f.kind == "multiline":
                self.fields_box.append(Gtk.Label(label=f.label, xalign=0, css_classes=["heading"]))
                tv = Gtk.TextView(monospace=self.type in VERBATIM, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                                  top_margin=8, bottom_margin=8, left_margin=8, right_margin=8,
                                  height_request=200 if self.type in VERBATIM else 100)
                tv.get_buffer().set_text(value)
                tv.add_css_class("card")
                self.fields_box.append(tv)
                self.rows[f.name] = tv
                continue
            row = Adw.PasswordEntryRow(title=f.label) if f.kind == "secret" else Adw.EntryRow(title=f.label)
            row.set_text(value)
            group.add(row)
            self.rows[f.name] = row
            if f.name == "secret":
                self.generate_button = Gtk.Button(icon_name="dialog-password-symbolic",
                                                  tooltip_text="Generate", valign=Gtk.Align.CENTER)
                self.generate_button.add_css_class("flat")
                self.generate_button.connect("clicked", lambda _b, r=row: self.win.open_generator(r.set_text))
                row.add_suffix(self.generate_button)
            if f.name in ("url", "login"):
                row.connect("changed", lambda *_: self._suggest())
        if self.type in ("login", "token"):
            self.extras_group = Adw.PreferencesGroup(title="Extra fields")
            add = Gtk.Button(icon_name="list-add-symbolic", tooltip_text="Add field")
            add.add_css_class("flat")
            add.connect("clicked", lambda *_: self._add_extra("", ""))
            self.extras_group.set_header_suffix(add)
            self.fields_box.insert_child_after(self.extras_group, group)
            for k, v in self.form.extra_fields:
                self._add_extra(k, v)

    def _add_extra(self, key: str, value: str) -> None:
        k = Adw.EntryRow(title="Name", text=key)
        v = Adw.EntryRow(title="Value", text=value)
        box = Gtk.Box(spacing=6)
        k.set_hexpand(True)
        v.set_hexpand(True)
        remove = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Remove", valign=Gtk.Align.CENTER)
        remove.add_css_class("flat")
        box.append(k)
        box.append(v)
        box.append(remove)
        entry = (k, v, box)
        remove.connect("clicked", lambda *_: (self.extras_group.remove(box), self.extra_rows.remove(entry)))
        self.extras_group.add(box)
        self.extra_rows.append(entry)

    # -- path suggestion ------------------------------------------------------------
    def _on_path_changed(self, _row) -> None:
        if not self._suggesting:
            self._path_edited = bool(self.path_row.get_text())

    def _suggest(self) -> None:
        if not self.is_new or self._path_edited:
            return
        self.collect()
        s = suggest_path(self.type, self.form.values)
        self._suggesting = True
        self.path_row.set_text(s)
        self._suggesting = False

    # -- state ------------------------------------------------------------------------
    def collect(self) -> Form:
        for name, w in self.rows.items():
            self.form.values[name] = _buffer_text(w) if isinstance(w, Gtk.TextView) else w.get_text()
        if self.type in ("login", "token"):
            self.form.extra_fields = [(k.get_text().strip(), v.get_text()) for k, v, _ in self.extra_rows]
        return self.form

    @property
    def dirty(self) -> bool:
        form = self.collect()
        if self.is_new:
            return any(form.values.values()) or any(k or v for k, v in form.extra_fields) or self._path_edited
        return not is_unchanged(self.entry, form)

    def _target_path(self) -> str | None:
        raw = self.path_row.get_text()
        problem = validate_path(raw)
        if problem:
            self.win.toast(problem)
            return None
        return normalize_path(raw)

    # -- saving -----------------------------------------------------------------------
    def save(self) -> None:
        if self._saving:
            return
        form = self.collect()
        keys = [k for k, _ in form.extra_fields]
        # Keys the entry already had came from the parser and round-trip as they
        # are (e.g. a `type: ssh` line); only keys the user typed are checked.
        original = set(self.entry["fields"]) if self.entry else set()
        for i, k in enumerate(keys):
            if not k and not form.extra_fields[i][1]:
                continue  # an empty extra row is ignored
            if k in original and k not in keys[:i]:
                continue
            problem = validate_extra_key(k, self.type, keys[:i])
            if problem:
                self.win.toast(problem)
                return
        if not self.is_new:
            if is_unchanged(self.entry, form):
                self.win.toast("No changes")
                self.win.editor_saved(self.entry["path"])
                return
            self._put(self.entry["path"], form)
            return
        path = self._target_path()
        if path is None:
            return
        if path in {i["path"] for i in self.win.items}:
            self.win.confirm(f"Overwrite {path}?", "The existing entry will be replaced.",
                             "Overwrite", True, lambda: self._put(path, form))
            return
        self._put(path, form)

    def _put(self, path: str, form: Form) -> None:
        body = form_to_body(form)
        payload = {"content": body["content"]} if body["kind"] == "content" else body["body"]
        self._send(path, lambda: self.win.client.put_entry(path, payload))

    def _send(self, path: str, fn) -> None:
        self._saving = True

        def ok(_):
            self._saving = False
            self.win.toast("Saved")
            if self.win.editor is self:
                self.win.editor_saved(path)
            else:
                self.win.load()  # the user moved on: refresh the list only

        def err(e):
            self._saving = False
            self.win.show_error(e)

        from .worker import run_async
        run_async(fn, ok, err)

    # -- files ------------------------------------------------------------------------
    def _pick_file(self) -> None:
        dialog = Gtk.FileDialog()

        def chosen(d, res):
            try:
                gfile = d.open_finish(res)
            except GLib.Error:
                return
            if not self.path_row.get_text().strip():
                self.path_row.set_text(gfile.get_basename())
            try:
                size = gfile.query_info("standard::size", 0, None).get_size()
                if size > MAX_FILE_BYTES:
                    self.win.toast("File is larger than 10 MiB")
                    return
                ok, data, _etag = gfile.load_contents(None)
            except GLib.Error as e:
                self.win.toast(f"Cannot read file: {e.message}")
                return
            self.upload_bytes(bytes(data))

        dialog.open(self.get_root(), None, chosen)

    def upload_bytes(self, data: bytes) -> None:
        if len(data) > MAX_FILE_BYTES:
            self.win.toast("File is larger than 10 MiB")
            return
        path = self._target_path()
        if path is None:
            return
        if path in {i["path"] for i in self.win.items}:
            self.win.confirm(f"Overwrite {path}?", "The existing file will be replaced.", "Overwrite",
                             True, lambda: self._send(path, lambda: self.win.client.put_file(path, data)))
            return
        self._send(path, lambda: self.win.client.put_file(path, data))
