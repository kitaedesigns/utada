"""The visual search's window: videos that share frames with the chosen one.

A small window of its own (not modal): the chosen video at the top, where to
look (its folder, the library's folder, or every Places folder), then the
matches as they are found, best first, each with its thumbnail, how much it
shares and its size. Preview shows a match in Browse, Add to wall puts the
selected ones on the wall, Show in library selects it there.
"""

from __future__ import annotations

import bisect
import os

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHBoxLayout, QLabel, QListWidget,
                               QListWidgetItem, QProgressBar, QPushButton, QVBoxLayout, QWidget)

from . import theme
from .similar import Finder, Match
from .thumbs import STRIP_N, ThumbCache, file_key

ICON = QSize(176, 99)


def _size_text(size) -> str:
    return f"{size[0]}×{size[1]}" if size else ""


class SimilarWindow(QWidget):
    preview_requested = Signal(str)  # show it in Browse
    add_requested = Signal(list)  # put these on the wall
    reveal_requested = Signal(str)  # select it in the library

    def __init__(self, query: str, scopes: list[tuple[str, list[str]]], cache: ThumbCache,
                 parent=None):
        super().__init__(parent, Qt.Window)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.query, self.scopes, self.cache = query, scopes, cache
        self.finder: Finder | None = None
        self.matches: list[Match] = []
        self.finished_text = None  # set when a search ends ("" when it went through)
        name = os.path.basename(query)
        self.setWindowTitle(f"Similar to {name}")
        self.resize(640, 560)
        col = QVBoxLayout(self)
        col.setContentsMargins(12, 12, 12, 12)
        col.setSpacing(8)

        head = QHBoxLayout()
        self.query_icon = QLabel()
        self.query_icon.setFixedSize(ICON)
        head.addWidget(self.query_icon)
        about = QVBoxLayout()
        self.query_name = QLabel(name)
        self.query_name.setWordWrap(True)
        self.query_name.setStyleSheet("font-weight: 600;")
        about.addWidget(self.query_name)
        self.query_facts = QLabel("")
        self.query_facts.setStyleSheet(f"color: {theme.MUTED};")
        about.addWidget(self.query_facts)
        where = QHBoxLayout()
        where.addWidget(QLabel("Look in"))
        self.scope_box = QComboBox()
        for label, folders in scopes:
            self.scope_box.addItem(label, folders)
        self.scope_box.currentIndexChanged.connect(lambda _i: self.search())
        where.addWidget(self.scope_box, 1)
        about.addLayout(where)
        about.addStretch(1)
        head.addLayout(about, 1)
        col.addLayout(head)

        self.status = QLabel("")
        self.status.setStyleSheet(f"color: {theme.MUTED};")
        col.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(4)
        col.addWidget(self.bar)

        self.list = QListWidget()
        self.list.setViewMode(QListWidget.IconMode)
        self.list.setIconSize(ICON)
        self.list.setGridSize(QSize(ICON.width() + 16, ICON.height() + 52))
        self.list.setResizeMode(QListWidget.Adjust)
        self.list.setMovement(QListWidget.Static)
        self.list.setWordWrap(True)
        self.list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.list.itemDoubleClicked.connect(lambda item: self.preview_requested.emit(
            item.data(Qt.UserRole)))
        self.list.itemSelectionChanged.connect(self._sync_buttons)
        col.addWidget(self.list, 1)

        buttons = QHBoxLayout()
        self.preview_button = QPushButton("Preview")
        self.preview_button.clicked.connect(lambda: self._first(self.preview_requested.emit))
        self.add_button = QPushButton(theme.icon("plus", theme.TEXT), "Add to wall")
        self.add_button.clicked.connect(lambda: self.add_requested.emit(self.selected_paths()))
        self.reveal_button = QPushButton("Show in library")
        self.reveal_button.clicked.connect(lambda: self._first(self.reveal_requested.emit))
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        for b in (self.preview_button, self.add_button, self.reveal_button):
            buttons.addWidget(b)
        buttons.addStretch(1)
        buttons.addWidget(close)
        col.addLayout(buttons)
        self._sync_buttons()

    # --- the search ---------------------------------------------------------------

    def search(self):
        """Start (or start again, after the place to look changed)."""
        if self.finder is not None:
            self.finder.cancel()
            for signal in (self.finder.progress, self.finder.found, self.finder.finished,
                           self.finder.query_size):
                signal.disconnect()
        self.matches = []
        self.list.clear()
        self.finished_text = None
        self.bar.setRange(0, 0)  # busy until the count is known
        self.bar.show()
        self.status.setText("Reading the video…")
        self.finder = Finder(self.cache)  # (no parent: its thread may outlive this window)
        self.finder.progress.connect(self._progress)
        self.finder.found.connect(self._found)
        self.finder.finished.connect(self._finished)
        self.finder.query_size.connect(self._query_size)
        self.finder.start(self.query, self.scope_box.currentData() or [])

    def _query_size(self, size):
        self.query_facts.setText(_size_text(size))
        self.query_icon.setPixmap(self._thumb(self.query).pixmap(ICON))

    def _progress(self, done: int, total: int):
        self.bar.setRange(0, max(total, 1))
        self.bar.setValue(done)
        found = len(self.matches)
        self.status.setText(f"Comparing {done} of {total} videos…  {found} similar")

    def _found(self, match: Match):
        scores = [-m.score for m in self.matches]
        at = bisect.bisect_right(scores, -match.score)
        self.matches.insert(at, match)
        text = f"{os.path.basename(match.path)}\n{round(match.score * 100)}% the same"
        if match.size:
            text += f"  ·  {_size_text(match.size)}"
        item = QListWidgetItem(self._thumb(match.path), text)
        item.setData(Qt.UserRole, match.path)
        item.setToolTip(match.path)
        item.setTextAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.list.insertItem(at, item)

    def _finished(self, why: str):
        self.finished_text = why
        self.bar.hide()
        n = len(self.matches)
        if why:
            self.status.setText(why)
        elif n:
            self.status.setText(f"{n} similar video{'s' * (n != 1)}, best first")
        else:
            self.status.setText("No other video here shares its frames")

    def _thumb(self, path: str) -> QIcon:
        """The middle frame of its filmstrip (made by the search), else its thumbnail."""
        try:
            st = os.stat(path)
        except OSError:
            return QIcon()
        key = file_key(path, st.st_mtime, st.st_size)
        for candidate in (self.cache.strip_path(key, STRIP_N // 2), self.cache.jpg_path(key)):
            if os.path.exists(candidate):
                pm = QPixmap(candidate)
                if not pm.isNull():
                    return QIcon(pm.scaled(ICON, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        return QIcon()

    # --- buttons ------------------------------------------------------------------

    def selected_paths(self) -> list[str]:
        return [item.data(Qt.UserRole) for item in self.list.selectedItems()]

    def _first(self, emit):
        paths = self.selected_paths()
        if paths:
            emit(paths[0])

    def _sync_buttons(self):
        n = len(self.list.selectedItems())
        self.preview_button.setEnabled(n == 1)
        self.reveal_button.setEnabled(n == 1)
        self.add_button.setEnabled(n > 0)

    def closeEvent(self, event):
        if self.finder is not None:
            self.finder.cancel()
        super().closeEvent(event)
