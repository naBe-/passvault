"""Main window: sidebar tree + search, entry pane, status/failure pages, banner, toasts."""

from gi.repository import Adw, Gio, GLib, GObject, Gtk

from .client import ApiError
from .dialogs import GeneratorDialog, HistoryDialog, MoveDialog, confirm
from .editor import Editor
from .entry_view import EntryView
from .launcher import BackendNotFound, BackendStartFailed
from .model import Node, build_tree, filter_items
from .worker import run_async


class Row(GObject.Object):
    """One sidebar row: a tree node, or a search hit (flat=True, full path shown)."""

    def __init__(self, node: Node, flat: bool = False):
        super().__init__()
        self.node, self.flat = node, flat


def error_message(exc: Exception) -> str:
    if isinstance(exc, ApiError):
        if exc.code == "gpg_failed":
            return "Decryption failed or was cancelled" + (f": {exc.detail}" if exc.detail else "")
        if exc.code == "timeout":
            return "Timed out; the action may still complete. Reload to check."
        if exc.code == "not_found":
            return "Not found (changed elsewhere?)"
        return f"Error: {exc.code}" + (f" ({exc.detail})" if exc.detail else "")
    return f"Error: {exc}"


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, app, client, copy):
        super().__init__(application=app, title="Passvault", default_width=980, default_height=640)
        self.client = client
        self.loaded = False
        self.items: list[dict] = []
        self.store_dir = ""
        self._tree_root = Node("", "")
        self.editor: Editor | None = None
        self.active_dialog = None
        self._closing = False

        # -- sidebar --------------------------------------------------------------
        self.new_button = Gtk.Button(icon_name="list-add-symbolic", tooltip_text="New entry (Ctrl+N)")
        self.sync_button = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Sync")
        menu = Gio.Menu()
        menu.append("History", "win.history")
        self.menu_button = Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu,
                                          tooltip_text="Menu")
        side_header = Adw.HeaderBar()
        side_header.pack_start(self.new_button)
        side_header.pack_end(self.menu_button)
        side_header.pack_end(self.sync_button)
        self.title = Adw.WindowTitle(title="Passvault", subtitle="")
        side_header.set_title_widget(self.title)

        self.search = Gtk.SearchEntry(placeholder_text="Search", margin_start=8, margin_end=8,
                                      margin_bottom=6)
        self.search.connect("search-changed", lambda *_: self._refresh_list())
        self.search.connect("activate", lambda *_: self._activate_first())

        self._flat = Gio.ListStore(item_type=Row)
        self._selection = Gtk.SingleSelection(autoselect=False, can_unselect=True)
        self._selection.connect("notify::selected", self._on_selected)
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._setup_row)
        factory.connect("bind", self._bind_row)
        self.list_view = Gtk.ListView(model=self._selection, factory=factory, single_click_activate=False)
        self.list_view.add_css_class("navigation-sidebar")
        self.list_view.connect("activate", self._on_row_activate)

        side_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        side_box.append(self.search)
        side_box.append(Gtk.ScrolledWindow(child=self.list_view, vexpand=True))
        side_tv = Adw.ToolbarView(content=side_box)
        side_tv.add_top_bar(side_header)
        sidebar = Adw.NavigationPage(title="Passvault", child=side_tv)

        # -- content --------------------------------------------------------------
        self.toasts = Adw.ToastOverlay()
        self.entry_view = EntryView(client, copy, self.show_error)
        self.content_stack = Gtk.Stack()
        self.content_stack.add_named(Adw.StatusPage(icon_name="dialog-password-symbolic",
                                                    title="Select an entry"), "empty")
        self.content_stack.add_named(self.entry_view, "view")
        content_tv = Adw.ToolbarView(content=self.content_stack)
        content_tv.add_top_bar(Adw.HeaderBar(show_title=False))
        self.content_page = Adw.NavigationPage(title="Entry", child=content_tv)

        self.split = Adw.NavigationSplitView(sidebar=sidebar, content=self.content_page,
                                             min_sidebar_width=260, max_sidebar_width=380)

        # -- startup / failure pages and the offline banner --------------------------
        starting = Adw.StatusPage(title="Starting passvault…")
        starting.set_child(Adw.Spinner())
        self.retry_button = Gtk.Button(label="Retry", halign=Gtk.Align.CENTER)
        self.retry_button.add_css_class("pill")
        self.retry_button.add_css_class("suggested-action")
        self.failed_page = Adw.StatusPage(icon_name="dialog-error-symbolic",
                                          title="Could not start passvault-gui", child=self.retry_button)
        self.stack = Gtk.Stack()
        self.stack.add_named(starting, "starting")
        self.stack.add_named(self.failed_page, "failed")
        self.stack.add_named(self.split, "main")

        self.banner = Adw.Banner(title="passvault stopped. Retrying…", button_label="Retry")
        self.banner.connect("button-clicked", lambda *_: self.load())
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        outer.append(self.banner)
        self.toasts.set_child(self.stack)
        self.toasts.set_vexpand(True)
        outer.append(self.toasts)
        self.set_content(outer)

        for name, cb in (("search", lambda *_: self.search.grab_focus()),
                         ("new", lambda *_: self.start_new()),
                         ("history", lambda *_: self.show_history())):
            action = Gio.SimpleAction(name=name)
            action.connect("activate", cb)
            self.add_action(action)
        self.new_button.connect("clicked", lambda *_: self.start_new())
        self.sync_button.connect("clicked", lambda *_: self.sync())
        self.entry_view.on_edit = self.start_edit
        self.entry_view.on_move = self.start_move
        self.entry_view.on_delete = self.start_delete
        self.connect("close-request", self._on_close_request)

    # -- states -------------------------------------------------------------------
    def show_starting(self) -> None:
        self.stack.set_visible_child_name("starting")

    def show_failed(self, exc: Exception) -> None:
        self.failed_page.set_description(GLib.markup_escape_text(str(exc)))
        self.stack.set_visible_child_name("failed")

    def show_error(self, exc: Exception) -> None:
        if isinstance(exc, (BackendNotFound, BackendStartFailed)) or \
                (isinstance(exc, ApiError) and exc.code == "offline"):
            self.banner.set_revealed(True)
            return
        self.toast(error_message(exc))

    def toast(self, text: str) -> None:
        self.toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(text), timeout=5))

    # -- loading ------------------------------------------------------------------
    def load(self, select: str | None = None) -> None:
        def fetch():
            return self.client.health(), self.client.items()

        def done(result):
            health, items = result
            self.banner.set_revealed(False)
            self.store_dir = health.get("store", "")
            self.set_items(items)
            self.stack.set_visible_child_name("main")
            self.loaded = True
            if select:
                self.select_path(select)

        def failed(exc):
            if not self.loaded and not (isinstance(exc, ApiError) and exc.code == "offline"):
                self.show_failed(exc)  # first load: never leave the spinner up
            else:
                self.show_error(exc)

        run_async(fetch, done, failed)

    def set_items(self, items: list[dict]) -> None:
        self.items = items
        self._tree_root = build_tree(items)
        self.title.set_subtitle(f"{len(items)} entries · {self.store_dir}")
        self._refresh_list()

    def _children(self, node: Node) -> Gio.ListStore:
        store = Gio.ListStore(item_type=Row)
        # Same order as the web UI: by path (build_tree inserts sorted).
        for c in node.children.values():
            store.append(Row(c))
        return store

    def _refresh_list(self) -> None:
        query = self.search.get_text()
        if query.strip():
            self._flat.remove_all()
            for item in filter_items(self.items, query):
                self._flat.append(Row(Node(item["path"], item["path"], item=item), flat=True))
            self._selection.set_model(self._flat)
        else:
            self._tree = Gtk.TreeListModel.new(self._children(self._tree_root), False, False,
                                               lambda row: self._children(row.node) if row.node.children else None)
            self._selection.set_model(self._tree)
        self._selection.set_selected(Gtk.INVALID_LIST_POSITION)

    def _setup_row(self, _f, li) -> None:
        expander = Gtk.TreeExpander()
        label = Gtk.Label(xalign=0, ellipsize=3)  # Pango.EllipsizeMode.END
        expander.set_child(label)
        li.set_child(expander)

    def _bind_row(self, _f, li) -> None:
        expander, item = li.get_child(), li.get_item()
        if isinstance(item, Gtk.TreeListRow):
            row = item.get_item()
            expander.set_list_row(item)
            expander.set_hide_expander(not row.node.children)
            expander.get_child().set_text(row.node.name)
        else:
            expander.set_list_row(None)
            expander.get_child().set_text(item.node.path)

    def _row_at(self, i: int) -> tuple[Row, Gtk.TreeListRow | None]:
        item = self._selection.get_model().get_item(i)
        if isinstance(item, Gtk.TreeListRow):
            return item.get_item(), item
        return item, None

    def visible_paths(self) -> list[str]:
        model = self._selection.get_model()
        if model is None:
            return []
        return [self._row_at(i)[0].node.path for i in range(model.get_n_items())]

    def select_path(self, path: str) -> None:
        if not self.search.get_text().strip():
            # Expand each ancestor folder so the row exists.
            parts = path.split("/")
            for depth in range(1, len(parts)):
                prefix = "/".join(parts[:depth])
                for i in range(self._selection.get_model().get_n_items()):
                    row, tlr = self._row_at(i)
                    if row.node.path == prefix and tlr is not None:
                        tlr.set_expanded(True)
                        break
        for i in range(self._selection.get_model().get_n_items()):
            row, _ = self._row_at(i)
            if row.node.path == path and row.node.item is not None:
                self._selection.set_selected(i)
                self.list_view.scroll_to(i, Gtk.ListScrollFlags.NONE, None)
                return

    def _activate_first(self) -> None:
        if self._selection.get_model().get_n_items():
            self._selection.set_selected(0)

    def _on_row_activate(self, _lv, pos: int) -> None:
        row, tlr = self._row_at(pos)
        if tlr is not None and row.node.children and row.node.item is None:
            tlr.set_expanded(not tlr.get_expanded())

    def _on_selected(self, *_):
        pos = self._selection.get_selected()
        if pos == Gtk.INVALID_LIST_POSITION:
            return
        row, _ = self._row_at(pos)
        if row.node.item is None:
            return
        self.navigate(row.node.item["path"], row.node.item.get("kind", "entry"))

    def navigate(self, path: str, kind: str = "entry") -> None:
        def go():
            self._close_editor()
            self.content_stack.set_visible_child_name("view")
            self.entry_view.show(path, kind)
            self.split.set_show_content(True)

        self.guard(go, on_cancel=lambda: self._selection.set_selected(Gtk.INVALID_LIST_POSITION))

    # -- unsaved-changes guard -------------------------------------------------------
    def guard(self, proceed, on_cancel=None) -> None:
        if self.editor is not None and self.editor.dirty:
            self.confirm("Discard changes?", "Your edits to this entry are not saved.",
                         "Discard", True, proceed, on_cancel)
        else:
            proceed()

    def _on_close_request(self, _win) -> bool:
        if self._closing or self.editor is None or not self.editor.dirty:
            return False

        def close():
            self._closing = True
            self.close()

        self.confirm("Discard changes?", "Your edits to this entry are not saved.", "Discard", True, close)
        return True  # keep the window until answered

    def confirm(self, heading, body, action_label, destructive, on_yes, on_no=None):
        self.active_dialog = confirm(self, heading, body, action_label, destructive, on_yes, on_no)
        return self.active_dialog

    # -- editing ---------------------------------------------------------------------
    def _show_editor(self, editor: Editor) -> None:
        self._close_editor()
        self.editor = editor
        self.content_stack.add_named(editor, "editor")
        self.content_stack.set_visible_child_name("editor")
        self.split.set_show_content(True)

    def _close_editor(self) -> None:
        if self.editor is not None:
            self.content_stack.remove(self.editor)
            self.editor = None

    def start_new(self) -> None:
        def go():
            self.entry_view.clear()
            self._selection.set_selected(Gtk.INVALID_LIST_POSITION)
            self._show_editor(Editor(self))

        self.guard(go)

    def start_edit(self, entry: dict) -> None:
        self._show_editor(Editor(self, entry))

    def editor_saved(self, path: str) -> None:
        self._close_editor()
        self.load(select=path)
        kind = "file" if any(i["path"] == path and i.get("kind") == "file" for i in self.items) else "entry"
        self.content_stack.set_visible_child_name("view")
        self.entry_view.show(path, kind)

    def editor_cancelled(self) -> None:
        def go():
            path = self.editor.entry["path"] if self.editor and self.editor.entry else None
            self._close_editor()
            if path:
                self.content_stack.set_visible_child_name("view")
                self.entry_view.show(path)
            else:
                self.content_stack.set_visible_child_name("empty")

        self.guard(go)

    def open_generator(self, on_pick) -> None:
        self.active_dialog = GeneratorDialog(self.client, on_pick, self.show_error)
        self.active_dialog.present(self)

    def start_move(self, path: str) -> None:
        def moved(to: str):
            run_async(lambda: self.client.move(path, to), lambda new: self._after_move(new), self.show_error)

        self.active_dialog = MoveDialog(self, path, self.items, moved)
        self.active_dialog.present(self)

    def _after_move(self, new: str) -> None:
        self.toast(f"Moved to {new}")
        kind = "file" if self.entry_view.current_kind == "file" else "entry"
        self.load(select=new)
        self.entry_view.show(new, kind)

    def start_delete(self, path: str) -> None:
        def delete():
            run_async(lambda: self.client.delete(path), lambda _: self._after_delete(path), self.show_error)

        self.confirm(f"Delete {path}?", "This removes the entry from the store (git history keeps it).",
                     "Delete", True, delete)

    def _after_delete(self, path: str) -> None:
        self.toast(f"Deleted {path}")
        self.entry_view.clear()
        self.content_stack.set_visible_child_name("empty")
        self.load()

    # -- sync and history ------------------------------------------------------------
    def sync(self) -> None:
        self.sync_button.set_sensitive(False)

        def done(r: dict):
            self.sync_button.set_sensitive(True)
            self.toast("Synced" if r.get("ok") else f"Sync failed: {r.get('detail', '')}")
            self.load()

        def failed(e):
            self.sync_button.set_sensitive(True)
            self.show_error(e)

        run_async(self.client.sync, done, failed)

    def show_history(self) -> None:
        def show(commits):
            self.active_dialog = HistoryDialog(commits)
            self.active_dialog.present(self)

        run_async(lambda: self.client.log(50), show, self.show_error)
