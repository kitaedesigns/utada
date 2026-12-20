"""Send to folder, the Qt side (plan 2.11): the background worker, the
destinations manager, the name-collision question and the recent-moves list.
The file work itself is in fileops.py, the stored lists in destinations.py."""

from __future__ import annotations

import os
import threading
import time

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QColorDialog, QDialog,
                               QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
                               QPushButton, QStyle, QVBoxLayout)

from . import destinations as D
from . import fileops


class Cancelled(fileops.OperationError):
    pass


class Worker(QObject):
    """Runs file tasks one after another on a background thread.

    Each task is ``(name, callable(progress))``; the callable returns a result or
    raises fileops.OperationError. ``progress(index, count, fraction, name)`` and
    ``done(results)`` arrive on the UI thread; results line up with the tasks and
    hold the return value or the error message (a str).
    """

    progress = Signal(int, int, float, str)
    done = Signal(list)

    def __init__(self, tasks, parent=None):
        super().__init__(parent)
        self.tasks = tasks
        self.cancelled = False
        self._thread = threading.Thread(target=self._run, name="diva-files", daemon=True)

    def start(self):
        self._thread.start()

    def cancel(self):
        self.cancelled = True

    def wait(self, seconds: float):
        if self._thread.is_alive():
            self._thread.join(seconds)

    def _run(self):
        results = []
        count = len(self.tasks)
        last = [0.0]
        for i, (name, task) in enumerate(self.tasks):
            if self.cancelled:
                results.append("cancelled")
                continue

            def report(done_bytes, total, i=i, name=name):
                if self.cancelled:
                    raise Cancelled("cancelled")
                now = time.monotonic()
                if now - last[0] > 0.1 or done_bytes >= total:
                    last[0] = now
                    self.progress.emit(i, count, done_bytes / total if total else 1.0, name)

            self.progress.emit(i, count, 0.0, name)
            try:
                results.append(task(report))
            except fileops.OperationError as e:
                results.append(str(e))
            except Exception as e:  # never lose the batch's report to a bug
                results.append(f"unexpected error: {e}")
        self.done.emit(results)


def add_folder_sections(menu, recent: list[str], favorites: list[str], taken: list[str],
                        pick) -> None:
    """Move to's "Recent folders" and "Favorite folders": folders that aren't
    destinations, each once; ``pick(folder)`` sends the files there."""
    from . import theme  # (theme imports Qt GUI; kept out of this module's import)

    def key(p):
        return os.path.normcase(os.path.normpath(p))
    used = {key(p) for p in taken}
    sections = []
    for title, folders, icon in (("Recent folders", recent, "folder"),
                                 ("Favorite folders", favorites, "star")):
        shown = []
        for f in folders:
            if key(f) not in used:
                used.add(key(f))
                shown.append(f)
        if shown:
            sections.append((title, shown, icon))
    for title, folders, icon in sections:
        menu.addSeparator()
        heading = menu.addAction(title)
        heading.setEnabled(False)
        for f in folders:
            act = menu.addAction(theme.icon(icon, theme.MUTED),
                                 os.path.basename(f.rstrip("\\/")) or f,
                                 lambda f=f: pick(f))
            act.setToolTip(f)
    menu.setToolTipsVisible(True)


def swatch(color: str, warn=False, size=14) -> QIcon:
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(color))
    p.drawRoundedRect(1, 1, size - 2, size - 2, 3, 3)
    if warn:
        p.setBrush(QColor(255, 159, 10))
        p.drawEllipse(size // 2, size // 2, size // 2, size // 2)
    p.end()
    return QIcon(pm)


def describe(dest: D.Destination, index: int | None = None) -> str:
    key = f"   Ctrl+{index + 1}" if index is not None and index < D.MAX_HOTKEYS else ""
    return f"{dest.label}{key}"


# --- the collision question ------------------------------------------------------

def ask_collision(parent, name: str, folder: str, more: bool) -> tuple[str | None, bool]:
    """(policy or None for Cancel, apply to all)."""
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Question)
    box.setWindowTitle("A file with that name is there")
    box.setText(f"“{name}” is already in {folder}.")
    box.setInformativeText("Keep both adds a number to the new file's name. Replace sends "
                           "the file that is there to the Recycle Bin.")
    keep = box.addButton("Keep both", QMessageBox.AcceptRole)
    replace = box.addButton("Replace…", QMessageBox.DestructiveRole)
    skip = box.addButton("Skip", QMessageBox.RejectRole)
    box.addButton(QMessageBox.Cancel)
    box.setDefaultButton(keep)
    every = QCheckBox("Do this for the other files with the same problem")
    if more:
        box.setCheckBox(every)
    box.exec()
    clicked = box.clickedButton()
    if clicked is keep:
        return fileops.KEEP_BOTH, every.isChecked()
    if clicked is skip:
        return fileops.SKIP, every.isChecked()
    if clicked is replace:
        sure = QMessageBox.warning(
            parent, "Replace",
            f"Replace “{name}” in {folder}? The file there goes to the Recycle Bin.",
            QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
        if sure == QMessageBox.Yes:
            return fileops.REPLACE, every.isChecked()
    return None, False


# --- the destinations manager -------------------------------------------------------

class EditDestination(QDialog):
    def __init__(self, dest: D.Destination, parent=None, title="Destination"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.dest = dest
        self.label = QLineEdit(dest.label)
        self.label.setMaxLength(40)
        self.path = QLineEdit(dest.path)
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        row = QHBoxLayout()
        row.addWidget(self.path, 1)
        row.addWidget(browse)
        self._color = dest.color
        self.color = QPushButton()
        self.color.clicked.connect(self._pick)
        self._show_color()
        self.create = QCheckBox("Create the folder if it is missing", checked=dest.create_missing)
        self.warning = QLabel()
        self.warning.setStyleSheet("color: #ff9f0a")
        self.path.textChanged.connect(self._check)
        self.create.toggled.connect(self._check)
        form = QFormLayout()
        form.addRow("Name", self.label)
        form.addRow("Folder", row)
        form.addRow("Color", self.color)
        form.addRow(self.create)
        form.addRow(self.warning)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        self._ok = buttons.button(QDialogButtonBox.Ok)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)
        self.resize(520, self.sizeHint().height())
        self._check()

    def _browse(self):
        folder = QFileDialog.getExistingDirectory(self, "Destination folder", self.path.text())
        if folder:
            self.path.setText(os.path.normpath(folder))
            if not self.label.text().strip():
                self.label.setText(os.path.basename(folder.rstrip("\\/")))

    def _pick(self):
        color = QColorDialog.getColor(QColor(self._color), self, "Destination color")
        if color.isValid():
            self._color = color.name()
            self._show_color()

    def _show_color(self):
        self.color.setIcon(swatch(self._color, size=16))
        self.color.setText(self._color)

    def _check(self):
        path = self.path.text().strip()
        problem = fileops.check_destination(path, self.create.isChecked()) if path else None
        self.warning.setText(f"⚠ {problem}" if problem else "")
        self._ok.setEnabled(bool(path) and problem != "it is a system folder")

    def _accept(self):
        dest = D.from_dict({"label": self.label.text(), "path": self.path.text(),
                            "color": self._color, "create_missing": self.create.isChecked()})
        if dest is None:
            return
        self.dest = dest
        self.accept()


class DestinationsDialog(QDialog):
    """Add, edit, remove and reorder destinations; import and export them."""

    def __init__(self, items: list[D.Destination], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Destinations")
        self.items = list(items)
        self.list = QListWidget()
        self.list.setDragDropMode(QAbstractItemView.InternalMove)
        self.list.model().rowsMoved.connect(self._reordered)
        self.list.itemDoubleClicked.connect(lambda _: self._edit())
        self.setAcceptDrops(True)
        side = QVBoxLayout()
        for text, slot in (("Add…", self._add), ("Edit…", self._edit), ("Remove", self._remove),
                           ("Move up", lambda: self._move(-1)),
                           ("Move down", lambda: self._move(1)), (None, None),
                           ("Import…", self._import), ("Export…", self._export)):
            if text is None:
                side.addSpacing(12)
                continue
            b = QPushButton(text)
            b.clicked.connect(slot)
            side.addWidget(b)
        side.addStretch(1)
        row = QHBoxLayout()
        row.addWidget(self.list, 1)
        row.addLayout(side)
        note = QLabel("The first nine get Ctrl+1…9 (move) and Ctrl+Shift+1…9 (copy); the first "
                      "three can show as buttons on a tile's bar. Drop folders here to add them.")
        note.setWordWrap(True)
        note.setStyleSheet("color: gray")
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(row)
        layout.addWidget(note)
        layout.addWidget(buttons)
        self.resize(640, 380)
        self._refill()

    def _refill(self, select: int | None = None):
        self.list.clear()
        for i, dest in enumerate(self.items):
            problem = dest.problem()
            text = f"{describe(dest, i)}\n    {dest.path}"
            if problem:
                text += f"   ⚠ {problem}"
            item = QListWidgetItem(swatch(dest.color, warn=bool(problem)), text)
            item.setData(Qt.UserRole, i)
            if problem:
                item.setToolTip(problem)
            self.list.addItem(item)
        if select is not None and 0 <= select < self.list.count():
            self.list.setCurrentRow(select)

    def _reordered(self, *_):
        order = [self.list.item(r).data(Qt.UserRole) for r in range(self.list.count())]
        self.items = [self.items[i] for i in order]
        self._refill(self.list.currentRow())

    def _add(self, path: str = ""):
        start = D.Destination(os.path.basename(path.rstrip("\\/")) if path else "", path,
                              D.PALETTE[len(self.items) % len(D.PALETTE)])
        dlg = EditDestination(start, self, "Add destination")
        if dlg.exec() == QDialog.Accepted:
            self.items.append(dlg.dest)
            self._refill(len(self.items) - 1)

    def _edit(self):
        row = self.list.currentRow()
        if row < 0:
            return
        dlg = EditDestination(self.items[row], self, "Edit destination")
        if dlg.exec() == QDialog.Accepted:
            self.items[row] = dlg.dest
            self._refill(row)

    def _remove(self):
        row = self.list.currentRow()
        if row >= 0:
            del self.items[row]
            self._refill(min(row, len(self.items) - 1))

    def _move(self, step: int):
        row = self.list.currentRow()
        new = row + step
        if row < 0 or not 0 <= new < len(self.items):
            return
        self.items[row], self.items[new] = self.items[new], self.items[row]
        self._refill(new)

    def _import(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import destinations", "",
                                              "Destinations (*.json)")
        if not path:
            return
        try:
            new = D.import_json(path)
        except (OSError, ValueError) as e:
            QMessageBox.warning(self, "Import destinations", f"Couldn't import: {e}")
            return
        before = len(self.items)
        self.items = D.merge(self.items, new)
        self._refill()
        QMessageBox.information(self, "Import destinations",
                                f"Added {len(self.items) - before} of {len(new)} "
                                "(folders already in the list were skipped).")

    def _export(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export destinations", "destinations.json",
                                              "Destinations (*.json)")
        if path:
            try:
                D.export_json(path, self.items)
            except OSError as e:
                QMessageBox.warning(self, "Export destinations", f"Couldn't save: {e}")

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        added = False
        for url in event.mimeData().urls():
            path = url.toLocalFile()
            if path and os.path.isdir(path):
                self.items = D.merge(self.items, [D.from_dict(
                    {"path": path}, len(self.items))])
                added = True
        if added:
            self._refill(len(self.items) - 1)
            event.acceptProposedAction()


# --- recent moves -----------------------------------------------------------------

class RecentMovesDialog(QDialog):
    """The last 50 moves and copies; Undo takes the selected ones back."""

    def __init__(self, moves: list[D.Move], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Recent moves")
        self.moves = moves
        self.chosen: list[D.Move] = []
        self.list = QListWidget()
        self.list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        for m in moves:
            verb = "Copied" if m.copy else "Moved"
            when = time.strftime("%d %b %H:%M", time.localtime(m.when))
            text = (f"{when}   {verb} {os.path.basename(m.target)}\n"
                    f"    {os.path.dirname(m.source)}  →  {os.path.dirname(m.target)}")
            item = QListWidgetItem(text)
            if m.undone:
                item.setText(text + "   (undone)")
                item.setFlags(item.flags() & ~Qt.ItemIsSelectable & ~Qt.ItemIsEnabled)
            self.list.addItem(item)
        empty = QLabel("Nothing moved or copied yet.")
        empty.setVisible(not moves)
        self.undo = QPushButton(self.style().standardIcon(QStyle.SP_ArrowBack), "Undo selected")
        self.undo.setEnabled(False)
        self.undo.clicked.connect(self._undo)
        self.list.itemSelectionChanged.connect(
            lambda: self.undo.setEnabled(bool(self.list.selectedItems())))
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.undo)
        row.addWidget(close)
        layout = QVBoxLayout(self)
        layout.addWidget(empty)
        layout.addWidget(self.list, 1)
        layout.addLayout(row)
        self.resize(640, 420)

    def _undo(self):
        rows = sorted(self.list.row(i) for i in self.list.selectedItems())
        self.chosen = [self.moves[r] for r in rows]
        self.accept()
