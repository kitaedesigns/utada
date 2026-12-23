"""Tags and playlists in the interface (R22): the actions and their dialogs.

``Tagging`` owns the database for the window. Every change it makes is one
undo step in the window's history, and ``changed`` tells the views to show the
new state. The sidebar and the wall both call it, so a tag added from a tile's
menu and one added in the library are the same action.
"""

from __future__ import annotations

import os

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (QColorDialog, QCompleter, QDialog, QDialogButtonBox,
                               QFileDialog, QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMenu, QMessageBox, QPushButton,
                               QVBoxLayout, QWidget)

from . import librarydb
from .librarydb import MANUAL, SMART, Change, LibraryDB, RuleError, path_key
from .undo import Step

NEW = -1  # "New playlist…" in the pickers
RULE_HELP = ("Tags joined with AND, OR, NOT and brackets, for example\n"
             "keynote AND 2025,  keynote OR panel,  best-of NOT draft.\n"
             "Put a tag with spaces in quotes: \"Q&A session\".")


def swatch(color: str | None, size=12) -> QIcon:
    pm = QPixmap(size, size)
    pm.fill(QColor(color or "#8e8e93"))
    return QIcon(pm)


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'s' * (n != 1)}"


class Tagging(QObject):
    changed = Signal()  # tags or playlists changed: views show the new state
    play_requested = Signal(list)  # one tile, these files as its queue
    open_requested = Signal(list)  # one tile per file

    def __init__(self, db: LibraryDB, history, parent: QWidget, toast=None):
        super().__init__(parent)
        self.db = db
        self.history = history  # the window's UndoStack
        self.parent_widget = parent
        self.toast = toast or (lambda text, ms=2500, action=None: None)
        self.show_picker = None  # (paths) -> None: the quick TagPicker

    # --- applying changes ---

    def apply(self, change: Change, quiet=False) -> Change:
        """A change that was made: one undo step, and the views update."""
        if change:
            def undo():
                self.db.undo(change)
                self.changed.emit()

            def redo():
                self.db.redo(change)
                self.changed.emit()
            self.history.push(Step(change.label, undo, redo))
            if not quiet:
                self.toast(change.label + ".", 2500)
        self.changed.emit()
        return change

    # --- tags ---

    def edit_tags(self, paths: list[str]) -> bool:
        """Tags for one or more files (T, Tags… in the menus): the quick picker
        (``show_picker``, set by the window), else the Tags dialog."""
        paths = [p for p in paths if "://" not in p]
        if not paths:
            self.toast("Choose a file to tag first.", 2500)
            return False
        if self.show_picker is not None:
            self.show_picker(paths)
            return True
        dlg = TagDialog(self.db, paths, self.parent_widget)
        if dlg.exec() != QDialog.Accepted:
            return False
        add, remove = dlg.result_tags()
        if add or remove:
            self.apply(self.db.edit_tags(paths, add, remove))
        return True

    def add_tags(self, paths, names):
        return self.apply(self.db.edit_tags(paths, add=names))

    def remove_tag(self, paths, name):
        return self.apply(self.db.edit_tags(paths, remove=[name]))

    def rename_tag(self, tag_id: int):
        tag = next((t for t in self.db.tags() if t.id == tag_id), None)
        if tag is None:
            return
        name, ok = QInputDialog.getText(self.parent_widget, "Rename tag",
                                        "New name (an existing tag's name merges them):",
                                        text=tag.name)
        if ok and name.strip() and name.strip() != tag.name:
            self.apply(self.db.rename_tag(tag_id, name))

    def recolor_tag(self, tag_id: int):
        tag = next((t for t in self.db.tags() if t.id == tag_id), None)
        if tag is None:
            return
        color = QColorDialog.getColor(QColor(tag.color or "#8e8e93"), self.parent_widget,
                                      f"Color of “{tag.name}”")
        if color.isValid():
            self.apply(self.db.recolor_tag(tag_id, color.name()))

    def merge_tag(self, source: int, target: int):
        self.apply(self.db.merge_tags(source, target))

    def delete_tag(self, tag_id: int):
        tag = next((t for t in self.db.tags() if t.id == tag_id), None)
        if tag is None:
            return
        if tag.count:
            box = QMessageBox(QMessageBox.Question, "Delete tag",
                              f"“{tag.name}” is on {_plural(tag.count, 'file')}. Delete the tag?",
                              QMessageBox.Yes | QMessageBox.Cancel, self.parent_widget)
            box.setInformativeText("The files stay. Ctrl+Z brings the tag back.")
            box.setDefaultButton(QMessageBox.Cancel)
            if box.exec() != QMessageBox.Yes:
                return
        self.apply(self.db.delete_tag(tag_id))

    def tag_menu(self, menu: QMenu, tag_id: int):
        """Rename, recolor, merge, delete (the sidebar's menu on a tag)."""
        menu.addAction("Rename…", lambda: self.rename_tag(tag_id))
        menu.addAction("Color…", lambda: self.recolor_tag(tag_id))
        others = [t for t in self.db.tags() if t.id != tag_id]
        merge = menu.addMenu("Merge into")
        merge.setEnabled(bool(others))
        for t in others:
            merge.addAction(swatch(t.color), t.name,
                            lambda t=t: self.merge_tag(tag_id, t.id))
        menu.addAction("Delete…", lambda: self.delete_tag(tag_id))

    # --- playlists ---

    def manual_playlists(self):
        return [p for p in self.db.playlists() if p.kind == MANUAL]

    def playlist_menu(self, menu: QMenu, paths):
        """"Add to playlist": every manual playlist, plus New playlist…
        ``paths``: a list, or a callable that gives it when an item is chosen."""
        get = paths if callable(paths) else (lambda: paths)
        for p in self.manual_playlists():
            menu.addAction(p.name, lambda p=p: self.add_to_playlist(get(), p.id))
        if menu.actions():
            menu.addSeparator()
        menu.addAction("New playlist…", lambda: self.add_to_playlist(get(), NEW))

    def add_to_playlist(self, paths, playlist_id: int) -> int | None:
        paths = [p for p in paths if "://" not in p]
        if not paths:
            return None
        if playlist_id == NEW:
            return self.new_playlist(paths)
        change = self.db.add_to_playlist(playlist_id, paths)
        if not change:
            self.toast("Already in that playlist.", 2500)
            return playlist_id
        self.apply(change)
        return playlist_id

    def pick_playlist(self, paths) -> int | None:
        """Ctrl+P: choose a playlist (type to filter) and add the files."""
        paths = [p for p in paths if "://" not in p]
        if not paths:
            self.toast("Choose a file first.", 2500)
            return None
        dlg = PlaylistPicker(self.manual_playlists(), len(paths), self.parent_widget)
        if dlg.exec() != QDialog.Accepted or dlg.chosen is None:
            return None
        return self.add_to_playlist(paths, dlg.chosen)

    def new_playlist(self, paths=()) -> int | None:
        name, ok = QInputDialog.getText(self.parent_widget, "New playlist", "Name:",
                                        text=_free_name(self.db, "Playlist"))
        if not ok or not name.strip():
            return None
        pid, change = self.db.create_playlist(name.strip(), MANUAL, paths=list(paths))
        self.apply(change)
        return pid

    def new_smart_playlist(self) -> int | None:
        name, ok = QInputDialog.getText(self.parent_widget, "New smart playlist", "Name:",
                                        text=_free_name(self.db, "Smart playlist"))
        if not ok or not name.strip():
            return None
        rule = self._ask_rule("")
        if rule is None:
            return None
        pid, change = self.db.create_playlist(name.strip(), SMART, rule)
        self.apply(change)
        return pid

    def _ask_rule(self, rule: str) -> str | None:
        note = ""
        while True:
            rule, ok = QInputDialog.getText(self.parent_widget, "Smart playlist rule",
                                            (note + "\n\n" if note else "") + RULE_HELP,
                                            text=rule)
            if not ok:
                return None
            try:
                librarydb.parse_rule(rule)
                return rule.strip()
            except RuleError as e:
                note = f"⚠ {e}"

    def edit_rule(self, playlist_id: int):
        info = self.db.playlist(playlist_id)
        rule = self._ask_rule(info.rule) if info else None
        if rule is not None and rule != info.rule:
            self.apply(self.db.set_rule(playlist_id, rule))

    def rename_playlist(self, playlist_id: int):
        info = self.db.playlist(playlist_id)
        if info is None:
            return
        name, ok = QInputDialog.getText(self.parent_widget, "Rename playlist", "Name:",
                                        text=info.name)
        if ok and name.strip() and name.strip() != info.name:
            self.apply(self.db.rename_playlist(playlist_id, name))

    def duplicate_playlist(self, playlist_id: int):
        _pid, change = self.db.duplicate_playlist(playlist_id)
        self.apply(change)

    def delete_playlist(self, playlist_id: int):
        info = self.db.playlist(playlist_id)
        if info is None:
            return
        box = QMessageBox(QMessageBox.Question, "Delete playlist",
                          f"Delete the playlist “{info.name}”?",
                          QMessageBox.Yes | QMessageBox.Cancel, self.parent_widget)
        box.setInformativeText("Its files stay where they are. Ctrl+Z brings the playlist back.")
        box.setDefaultButton(QMessageBox.Cancel)
        if box.exec() == QMessageBox.Yes:
            self.apply(self.db.delete_playlist(playlist_id))

    def remove_items(self, playlist_id: int, item_ids):
        if item_ids:
            self.apply(self.db.remove_items(playlist_id, item_ids))

    def move_items(self, playlist_id: int, item_ids, before):
        self.apply(self.db.move_items(playlist_id, item_ids, before), quiet=True)

    def export_playlist(self, playlist_id: int, start_dir: str = ""):
        info = self.db.playlist(playlist_id)
        if info is None:
            return
        start = os.path.join(start_dir or os.path.expanduser("~"), _safe_name(info.name))
        path, chosen = QFileDialog.getSaveFileName(
            self.parent_widget, "Export playlist", start + ".m3u",
            "M3U playlist, paths only (*.m3u);;Playlist with tags (*.json)")
        if not path:
            return
        if "json" in chosen and not path.lower().endswith(".json"):
            path += ".json"
        try:
            if path.lower().endswith(".json"):
                self.db.export_json(playlist_id, path)
            else:
                self.db.export_m3u(playlist_id, path)
        except OSError as e:
            self.toast(f"Not exported: {e.strerror or e}", 6000)
            return
        self.toast(f"Exported {os.path.basename(path)}.", 2500)

    def import_playlist(self, path: str | None = None, start_dir: str = "") -> int | None:
        if path is None:
            path, _ = QFileDialog.getOpenFileName(
                self.parent_widget, "Import playlist", start_dir or os.path.expanduser("~"),
                "Playlists (*.m3u *.m3u8 *.json)")
        if not path:
            return None
        try:
            pid, change = self.db.import_file(path)
        except (OSError, ValueError, KeyError, TypeError) as e:
            self.toast(f"Not imported: {e}", 6000)
            return None
        self.apply(change)
        return pid

    def playlist_items_menu(self, menu: QMenu, playlist_id: int, shown_paths):
        """The sidebar's menu on a playlist."""
        info = self.db.playlist(playlist_id)
        if info is None:
            return
        playable = lambda: [p for p in shown_paths() if os.path.exists(p)]  # noqa: E731
        menu.addAction("Play playlist in a tile",
                       lambda: self.play_requested.emit(playable()))
        menu.addAction("Open playlist on the wall",
                       lambda: self.open_requested.emit(playable()))
        menu.addSeparator()
        menu.addAction("Rename…", lambda: self.rename_playlist(playlist_id))
        if info.kind == SMART:
            menu.addAction("Edit rule…", lambda: self.edit_rule(playlist_id))
        menu.addAction("Duplicate", lambda: self.duplicate_playlist(playlist_id))
        menu.addAction("Export…", lambda: self.export_playlist(playlist_id))
        menu.addAction("Delete…", lambda: self.delete_playlist(playlist_id))


def _free_name(db: LibraryDB, base: str) -> str:
    taken = {p.name.casefold() for p in db.playlists()}
    if base.casefold() not in taken:
        return base
    n = 2
    while f"{base} {n}".casefold() in taken:
        n += 1
    return f"{base} {n}"


def _safe_name(name: str) -> str:
    return "".join("_" if c in '<>:"/\\|?*' else c for c in name).strip() or "playlist"


class TagDialog(QDialog):
    """Tags of the chosen files: ticked = on every file, half-ticked = on some
    (left as they are), unticked = not on them. Every existing tag is listed (the
    files' own first), so one is a tick away; typing filters the list, and Enter
    ticks the tag typed, making it if it is new."""

    def __init__(self, db: LibraryDB, paths: list[str], parent=None):
        super().__init__(parent)
        self.db = db
        self.paths = paths
        n = len(paths)
        self.setWindowTitle("Tags")
        col = QVBoxLayout(self)
        what = (f"“{os.path.basename(paths[0])}”" if n == 1 else _plural(n, "file"))
        col.addWidget(QLabel(f"Tags of {what}"))
        row = QHBoxLayout()
        self.entry = QLineEdit(placeholderText="Find or add a tag, then press Enter")
        names = [t.name for t in db.tags()]
        completer = QCompleter(names, self)
        completer.setCaseSensitivity(Qt.CaseInsensitive)
        completer.setFilterMode(Qt.MatchContains)
        self.entry.setCompleter(completer)
        self.entry.returnPressed.connect(self.add_from_entry)
        self.entry.textChanged.connect(self._filter)
        row.addWidget(self.entry, 1)
        add = QPushButton("Add")
        add.setAutoDefault(False)
        add.clicked.connect(self.add_from_entry)
        row.addWidget(add)
        col.addLayout(row)
        self.list = QListWidget()
        # A click on the name ticks it too (a click on the box already does).
        self._pressed = None
        self.list.itemPressed.connect(lambda item: setattr(
            self, "_pressed", (item, item.checkState())))
        self.list.itemClicked.connect(self._clicked)
        col.addWidget(self.list, 1)
        hint = QLabel("Tick a tag to add it, untick to take it off. "
                      "A half tick means some of the files have it.")
        hint.setWordWrap(True)
        col.addWidget(hint)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        for b in buttons.buttons():
            b.setAutoDefault(False)
        col.addWidget(buttons)
        colors = {librarydb.tag_key(t.name): t.color for t in db.tags()}
        have = db.tags_for(paths)
        counts: dict[str, list] = {}
        for p in paths:
            for name in have.get(path_key(p), []):
                counts.setdefault(librarydb.tag_key(name), [name, 0])[1] += 1
        self.before: dict[str, Qt.CheckState] = {}
        for key, (name, count) in sorted(counts.items(), key=lambda kv: librarydb.tag_order(kv[1][0])):
            state = Qt.Checked if count == n else Qt.PartiallyChecked
            self._add_row(name, state, colors.get(key), tristate=state == Qt.PartiallyChecked)
            self.before[key] = state
        for name in sorted(names, key=librarydb.tag_order):  # the rest of the library's tags
            if librarydb.tag_key(name) not in self.before:
                self._add_row(name, Qt.Unchecked, colors.get(librarydb.tag_key(name)))
        self.resize(360, 360)

    def _clicked(self, item):
        pressed, self._pressed = self._pressed, None
        if pressed is not None and pressed[0] is item and item.checkState() == pressed[1]:
            item.setCheckState(Qt.Unchecked if item.checkState() == Qt.Checked else Qt.Checked)

    def _filter(self, text: str):
        needle = text.strip().casefold()
        for i in range(self.list.count()):
            item = self.list.item(i)
            item.setHidden(bool(needle) and needle not in item.text().casefold())

    def _add_row(self, name, state, color=None, tristate=False):
        item = QListWidgetItem(swatch(color), name)
        flags = item.flags() | Qt.ItemIsUserCheckable
        if tristate:
            flags |= Qt.ItemIsUserTristate
        item.setFlags(flags)
        item.setCheckState(state)
        self.list.addItem(item)
        return item

    def add_from_entry(self):
        name = librarydb.clean_tag(self.entry.text())
        self.entry.clear()  # also shows the whole list again
        if not name:
            return
        key = librarydb.tag_key(name)
        for i in range(self.list.count()):
            item = self.list.item(i)
            if librarydb.tag_key(item.text()) == key:
                item.setCheckState(Qt.Checked)
                return
        tag = self.db.tag_id(name)
        color = next((t.color for t in self.db.tags() if t.id == tag), None) if tag else None
        self._add_row(name, Qt.Checked, color)

    def result_tags(self) -> tuple[list[str], list[str]]:
        add, remove = [], []
        for i in range(self.list.count()):
            item = self.list.item(i)
            key, state = librarydb.tag_key(item.text()), item.checkState()
            before = self.before.get(key, Qt.Unchecked)
            if state == Qt.Checked and before != Qt.Checked:
                add.append(item.text())
            elif state == Qt.Unchecked and before != Qt.Unchecked:
                remove.append(item.text())
        return add, remove

    def accept(self):
        if self.entry.text().strip():  # typed but not added yet: add it
            self.add_from_entry()
        super().accept()


class TagPicker(QFrame):
    """The quick tag picker (T, the footer's Tags button, Tags… in the menus):
    a small popup listing every tag, the files' own ticked first, sized to the
    tags. Type to filter; Up and Down move; Enter ticks or unticks the tag
    highlighted (or makes the one typed: "Create …") and clears the box for the
    next one (with nothing typed, Down highlights the first); a click ticks too;
    Esc closes. Each tick applies at once (one undo step each); a half tick
    means some of the files have it."""

    MIN_WIDTH, MAX_WIDTH = 180, 280
    ROWS = 10  # rows shown before it scrolls

    def __init__(self, tagging: "Tagging", paths: list[str], parent=None):
        super().__init__(parent, Qt.Popup)
        self.setObjectName("tagpicker")
        self.setStyleSheet("#tagpicker { border: 1px solid rgba(255,255,255,0.12); "
                           "border-radius: 8px; }")
        self.tagging, self.db, self.paths = tagging, tagging.db, paths
        col = QVBoxLayout(self)
        col.setContentsMargins(8, 8, 8, 8)
        col.setSpacing(6)
        n = len(paths)
        self._title_text = (f"Tags of “{os.path.basename(paths[0])}”" if n == 1
                            else f"Tags of {_plural(n, 'file')}")
        self.title = QLabel(self._title_text)
        self.title.setStyleSheet("color: #aeaeb2;")
        self.title.setToolTip(self._title_text)
        col.addWidget(self.title)
        self.entry = QLineEdit(placeholderText="Find or add a tag")
        self.entry.textChanged.connect(self._filter)
        self.entry.returnPressed.connect(self.add_from_entry)
        self.entry.installEventFilter(self)
        col.addWidget(self.entry)
        self.list = QListWidget()
        self.list.setUniformItemSizes(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._pressed = None
        self.list.itemPressed.connect(lambda item: setattr(
            self, "_pressed", (item, item.checkState())))
        self.list.itemClicked.connect(self._clicked)
        self.list.itemChanged.connect(self._changed)
        col.addWidget(self.list, 1)
        self.hint = QLabel("Enter: tick  ·  ↑↓: move  ·  Esc: close")
        self.hint.setStyleSheet("color: #8e8e93; font-size: 11px;")
        col.addWidget(self.hint)
        self._building = False
        self.create = None  # the "Create …" row while the typed name is new
        self.fill()
        self._fit()

    def _fit(self):
        """As wide as the longest tag (tags are short), as tall as ROWS rows."""
        fm = self.list.fontMetrics()
        names = [self.list.item(i).text() for i in range(self.list.count())]
        widest = max([fm.horizontalAdvance(t) for t in names] +
                     [fm.horizontalAdvance("Find or add a tag") + 16])
        # (a tick box, a swatch, the gaps, a scroll bar, the margins)
        width = min(self.MAX_WIDTH, max(self.MIN_WIDTH, widest + 92))
        row = max(18, self.list.sizeHintForRow(0) if self.list.count() else fm.height() + 6)
        rows = min(self.ROWS, max(3, self.list.count()))
        self.list.setFixedHeight(rows * row + 6)
        self.title.setText(self.title.fontMetrics().elidedText(
            self._title_text, Qt.ElideMiddle, width - 18))
        self.setFixedWidth(width)
        self.adjustSize()

    def fill(self):
        """List every tag: the files' own first (ticked or half-ticked)."""
        self._building = True
        self.list.clear()
        self.create = None
        n = len(self.paths)
        tags = self.db.tags()
        colors = {librarydb.tag_key(t.name): t.color for t in tags}
        have = self.db.tags_for(self.paths)
        counts: dict[str, list] = {}
        for p in self.paths:
            for name in have.get(path_key(p), []):
                counts.setdefault(librarydb.tag_key(name), [name, 0])[1] += 1
        self.state: dict[str, Qt.CheckState] = {}
        for key, (name, count) in sorted(counts.items(),
                                         key=lambda kv: librarydb.tag_order(kv[1][0])):
            state = Qt.Checked if count == n else Qt.PartiallyChecked
            self._add_row(name, state, colors.get(key))
        for name in sorted((t.name for t in tags), key=librarydb.tag_order):
            if librarydb.tag_key(name) not in self.state:
                self._add_row(name, Qt.Unchecked, colors.get(librarydb.tag_key(name)))
        self.create = QListWidgetItem("")
        self.create.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        self.create.setHidden(True)
        self.list.addItem(self.create)
        self._filter(self.entry.text())
        self._building = False

    def _add_row(self, name, state, color=None):
        item = QListWidgetItem(swatch(color), name)
        item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
        item.setCheckState(state)
        self.state[librarydb.tag_key(name)] = state
        self.list.addItem(item)

    def _tag_rows(self):
        return [self.list.item(i) for i in range(self.list.count())
                if self.list.item(i) is not self.create]

    def _filter(self, text: str):
        """Show the tags holding the text; the first one is highlighted (Enter
        ticks it). A name no tag has: "Create …" at the end."""
        needle = text.strip().casefold()
        first, exact = None, False
        for item in self._tag_rows():
            hide = bool(needle) and needle not in item.text().casefold()
            item.setHidden(hide)
            if not hide and first is None and needle:  # (nothing typed: nothing highlighted)
                first = item
            exact |= bool(needle) and librarydb.tag_key(item.text()) == librarydb.tag_key(text)
        if self.create is not None:
            name = librarydb.clean_tag(text)
            show = bool(name) and not exact
            self.create.setHidden(not show)
            self.create.setText(f"+  Create “{name}”" if show else "")
            if first is None and show:
                first = self.create
            # (an exact match goes first: Enter ticks it rather than a longer one)
        if exact:
            first = next(i for i in self._tag_rows() if not i.isHidden()
                         and librarydb.tag_key(i.text()) == librarydb.tag_key(text))
        self.list.setCurrentItem(first)

    def eventFilter(self, obj, event):
        if obj is self.entry and event.type() == QEvent.KeyPress:
            if event.key() in (Qt.Key_Down, Qt.Key_Up):
                self._move(1 if event.key() == Qt.Key_Down else -1)
                return True
        return super().eventFilter(obj, event)

    def _move(self, step: int):
        shown = [self.list.item(i) for i in range(self.list.count())
                 if not self.list.item(i).isHidden()]
        if not shown:
            return
        current = self.list.currentItem()
        at = shown.index(current) if current in shown else (-1 if step > 0 else 0)
        self.list.setCurrentItem(shown[(at + step) % len(shown)])

    def _clicked(self, item):
        """A click on the name ticks it too (a click on the box already does)."""
        if item is self.create:
            self.add_from_entry()
            return
        pressed, self._pressed = self._pressed, None
        if pressed is not None and pressed[0] is item and item.checkState() == pressed[1]:
            item.setCheckState(Qt.Unchecked if item.checkState() == Qt.Checked else Qt.Checked)

    def _changed(self, item):
        if self._building or item is self.create:
            return
        key, state = librarydb.tag_key(item.text()), item.checkState()
        before = self.state.get(key, Qt.Unchecked)
        if state == Qt.PartiallyChecked:  # (Qt's cycle): a half tick goes to a full one
            self._building = True
            item.setCheckState(Qt.Checked)
            self._building = False
            state = Qt.Checked
        if state == before:
            return
        self.state[key] = state
        if state == Qt.Checked:
            self.tagging.add_tags(self.paths, [item.text()])
        else:
            self.tagging.remove_tag(self.paths, item.text())

    def add_from_entry(self):
        """Enter: the highlighted tag ticked (or unticked if it was ticked), or
        the typed one made; the box clears for the next."""
        current = self.list.currentItem()
        typed = librarydb.clean_tag(self.entry.text())
        if current is not None and current is not self.create and not current.isHidden():
            on = current.checkState() == Qt.Checked
            self.entry.clear()
            current.setCheckState(Qt.Unchecked if on else Qt.Checked)
            return
        self.entry.clear()
        if not typed:
            return
        key = librarydb.tag_key(typed)
        for item in self._tag_rows():
            if librarydb.tag_key(item.text()) == key:
                item.setCheckState(Qt.Checked)
                return
        self.tagging.add_tags(self.paths, [typed])  # a new tag: made and ticked
        self.fill()
        self._fit()


class PlaylistPicker(QDialog):
    """Ctrl+P: type to filter the playlists, Enter adds the files to the one shown first."""

    def __init__(self, playlists, count: int, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Add to playlist")
        self.chosen: int | None = None
        col = QVBoxLayout(self)
        col.addWidget(QLabel(f"Add {_plural(count, 'file')} to:"))
        self.filter = QLineEdit(placeholderText="Type to find a playlist")
        self.filter.textChanged.connect(self._filter)
        self.filter.returnPressed.connect(self._enter)
        col.addWidget(self.filter)
        self.list = QListWidget()
        for p in playlists:
            item = QListWidgetItem(f"{p.name}  ({p.count})")
            item.setData(Qt.UserRole, p.id)
            item.setData(Qt.UserRole + 1, p.name)
            self.list.addItem(item)
        new = QListWidgetItem("New playlist…")
        new.setData(Qt.UserRole, NEW)
        new.setData(Qt.UserRole + 1, "")
        self.list.addItem(new)
        self.list.itemActivated.connect(self._pick)
        col.addWidget(self.list, 1)
        self.list.setCurrentRow(0)
        self.resize(320, 360)

    def _filter(self, text):
        needle = text.strip().casefold()
        first = None
        for i in range(self.list.count()):
            item = self.list.item(i)
            name = item.data(Qt.UserRole + 1)
            hide = bool(needle) and item.data(Qt.UserRole) != NEW and needle not in name.casefold()
            item.setHidden(hide)
            if not hide and first is None:
                first = item
        self.list.setCurrentItem(first)

    def _enter(self):
        item = self.list.currentItem()
        if item is not None and not item.isHidden():
            self._pick(item)

    def _pick(self, item):
        self.chosen = item.data(Qt.UserRole)
        self.accept()
