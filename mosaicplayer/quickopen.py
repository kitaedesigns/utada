"""Ctrl+F: one search box for files, tags, playlists, folders and commands.
(Ctrl+K uses the same overlay to go to a folder: see ``folder_entries``.)

A dimmed overlay inside the main window (no separate window, so nothing steals
focus from another desktop) with a search field and a ranked list.

Search (``rank``) is plain Python and tested on its own:

* Words match in any order, each anywhere in a result: the whole word, the start
  of a word, inside a word, or its letters in order ("kyn" finds "keynote").
  Initials work too ("dvp" finds "Diva Video Player"). Case and accents are
  ignored, and "_", "-", "." count as spaces.
* A file also matches by its tags and its folder's name, so "keynote 2025"
  finds files tagged keynote in a folder called 2025.
* ``#name`` or ``tag:name`` keeps only files with a tag starting with that
  name (and tags with that name).
* Better matches first: whole words over prefixes over fuzzy letters, names
  over folders, shorter names first among equals.

Enter opens the result: a file goes on the wall, a tag, playlist or folder opens
in the library, a command runs. Ctrl+Enter shows a file in the library instead.

Files are found in the library folders, the favorite (starred) folders and the
Move to destinations; each file row shows its thumbnail, from the library's
thumbnail cache (made in the background if it isn't there yet). Every result's
thumbnail is asked for as soon as the results change, top rows first, and the
previous search's unfinished ones are dropped.
"""

from __future__ import annotations

import os
import threading
import unicodedata
from collections import OrderedDict
from dataclasses import dataclass, field

from PySide6.QtCore import (QAbstractListModel, QEvent, QModelIndex, QObject, QRectF, QSize, Qt,
                            QTimer, Signal)
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QKeySequence, QPainter, QPixmap
from PySide6.QtWidgets import (QFrame, QLabel, QLineEdit, QListView, QStyle, QStyledItemDelegate,
                               QVBoxLayout, QWidget)

from . import library, theme
from .playlist import GIF, IMAGE, media_kind
from .thumbs import file_key

FILE, TAG, PLAYLIST, FOLDER, COMMAND = "file", "tag", "playlist", "folder", "command"
KIND_LABELS = {FILE: "File", TAG: "Tag", PLAYLIST: "Playlist", FOLDER: "Folder",
               COMMAND: "Command"}
MAX_RESULTS = 60
INDEX_LIMIT = 100_000  # files indexed across the library folders
PANEL_W = 680
ROW_H = 60
THUMB_W, THUMB_H = 88, 50  # a file's thumbnail in its row (16:9)
THUMBS_KEPT = 300  # thumbnails kept in memory between searches

# Scores per word (the best way it matches).
WORD, PREFIX, INSIDE, INITIALS, TAG_HIT, FOLDER_HIT, FUZZY = 100, 80, 55, 52, 50, 25, 12


def fold(text: str) -> str:
    """Lowercase, without accents, separators as spaces."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).casefold()
    for ch in "_-.,()[]{}":
        text = text.replace(ch, " ")
    return " ".join(text.split())


@dataclass
class Entry:
    kind: str
    title: str
    subtitle: str = ""
    payload: object = None  # path, tag id, playlist id, QAction…
    tags: list = field(default_factory=list)
    icon: str = ""
    hint: str = ""  # shown at the right (a command's shortcut)
    folder: str = ""  # a file's folder name
    key: str = ""  # a file's thumbnail cache key (thumbs.file_key), if known
    boost: int = 0  # added to a match's score (Go to folder: destinations first)
    _title: str = ""  # folded, filled by prepare()
    _words: tuple = ()
    _tags: tuple = ()
    _folder: str = ""

    def prepare(self) -> "Entry":
        self._title = fold(self.title)
        self._words = tuple(self._title.split())
        self._tags = tuple(fold(t) for t in self.tags)
        self._folder = fold(self.folder)
        return self


def _fuzzy(needle: str, hay: str) -> int:
    """Letters of ``needle`` (3 or more) in order in ``hay``, not too spread out:
    a score that prefers them close together, or 0."""
    if len(needle) < 3:
        return 0  # two letters in order match nearly anything
    at, gaps = -1, 0
    for ch in needle:
        found = hay.find(ch, at + 1)
        if found < 0:
            return 0
        if at >= 0:
            gaps += found - at - 1
        at = found
    if gaps > 2 * len(needle):
        return 0
    return max(1, FUZZY - min(gaps, FUZZY - 1))


def _word_score(word: str, e: Entry) -> int:
    best = 0
    for w in e._words:
        if w == word:
            return WORD
        if w.startswith(word):
            best = max(best, PREFIX)
    if best:
        return best
    if word in e._title:
        return INSIDE
    if len(word) >= 3 and word in "".join(w[0] for w in e._words):
        return INITIALS  # "dvp": Diva Video Player
    for t in e._tags:
        if t == word or t.startswith(word):
            return TAG_HIT
    if word in e._folder.split() or (len(word) >= 3 and word in e._folder):
        return FOLDER_HIT
    return _fuzzy(word, e._title.replace(" ", ""))


def parse(query: str) -> tuple[list[str], list[str]]:
    """(words, tag filters) from what was typed."""
    words, tags = [], []
    for raw in query.split():
        low = raw.casefold()
        if low.startswith("#") and len(raw) > 1:
            tags.append(fold(raw[1:]))
        elif low.startswith("tag:") and len(raw) > 4:
            tags.append(fold(raw[4:]))
        else:
            words += fold(raw).split()
    return words, [t for t in tags if t]


def score(entry: Entry, words: list[str], tags: list[str]) -> int:
    """0 if ``entry`` doesn't match, else higher for better matches."""
    total = 0
    for t in tags:
        if entry.kind == TAG:
            if not entry._title.startswith(t):
                return 0
            total += PREFIX
        elif entry.kind == FILE:
            if not any(x.startswith(t) for x in entry._tags):
                return 0
            total += TAG_HIT
        else:
            return 0  # a tag filter shows only files and tags
    for word in words:
        s = _word_score(word, entry)
        if not s:
            return 0
        total += s
    if words and entry._title.startswith(" ".join(words)):
        total += 30  # the name starts with what was typed
    return total


def rank(entries: list[Entry], query: str, limit: int = MAX_RESULTS) -> list[Entry]:
    words, tags = parse(query)
    if not words and not tags:
        return entries[:limit]
    found = []
    for e in entries:
        s = score(e, words, tags)
        if s:
            s += e.boost
            found.append((-s, len(e.title), e.title.casefold(), id(e), e))
    found.sort(key=lambda x: x[:4])
    return [x[-1] for x in found[:limit]]


def file_entry(path: str, tags=(), key: str = "") -> Entry:
    name = os.path.basename(path)
    folder = os.path.dirname(path)
    kind = media_kind(path)
    icon = "image" if kind == IMAGE else "gif" if kind == GIF else "film"
    return Entry(FILE, name, folder, path, list(tags), icon,
                 folder=os.path.basename(folder.rstrip("\\/")), key=key).prepare()


# --- the file index -----------------------------------------------------------------


def path_key(path: str) -> str:
    """One spelling per path (case, slashes, a trailing separator), to list each
    file and folder once."""
    return os.path.normcase(os.path.abspath(path))


def distinct_roots(roots: list[str]) -> list[str]:
    """The folders to scan, each once: the same folder spelled another way, or
    reached through a junction or link, counts once, and a folder inside another
    one is left out (scanning that one finds its files). Order kept."""
    kept: list[tuple[str, str]] = []  # (root as given, its real path, normcased)
    for root in roots:
        try:
            real = os.path.normcase(os.path.realpath(root))
        except (OSError, ValueError):
            continue
        inside = lambda a, b: a == b or a.startswith(b.rstrip("\\/") + os.sep)  # noqa: E731
        if any(inside(real, other) for _, other in kept):
            continue
        kept = [(r, other) for r, other in kept if not inside(other, real)]
        kept.append((root, real))
    return [r for r, _ in kept]



class FileIndex(QObject):
    """Media files in the library folders, listed on a background thread and
    kept between searches (each Ctrl+F or Ctrl+K refreshes it)."""

    updated = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.paths: list[str] = []
        self.folders: list[str] = []
        # (normcased path, Entry) per file, made on the scanning thread: building
        # them costs ~30 µs each, too much to redo on every search.
        self.entries: list[tuple[str, Entry]] = []
        self._running = False
        self._lock = threading.Lock()

    def refresh(self, roots: list[str]):
        with self._lock:
            if self._running:
                return
            self._running = True
        threading.Thread(target=self._scan, args=(list(roots),), daemon=True,
                         name="quickopen-index").start()

    def _scan(self, roots):
        paths, folders, entries, seen = [], set(), [], set()
        try:
            for root in distinct_roots(roots):
                if not os.path.isdir(root):
                    continue
                items, _ = library.scan_folder(root, recursive=True,
                                               limit=max(INDEX_LIMIT - len(paths), 1))
                for item in items:
                    known = path_key(item.path)
                    if known in seen:
                        continue  # each file once
                    seen.add(known)
                    paths.append(item.path)
                    folders.add(os.path.dirname(item.path))
                    key = file_key(item.path, item.modified, item.size)
                    entries.append((known, file_entry(item.path, (), key)))
                if len(paths) >= INDEX_LIMIT:
                    break
        finally:
            self.paths, self.folders, self.entries = paths, sorted(folders), entries
            with self._lock:
                self._running = False
            self.updated.emit()  # queued to the UI thread


# --- the overlay --------------------------------------------------------------------


class _Model(QAbstractListModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows: list[Entry] = []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        e = self.rows[index.row()]
        if role == Qt.DisplayRole:
            return e.title
        if role == Qt.UserRole:
            return e
        if role == Qt.ToolTipRole:
            return e.subtitle or None
        return None

    def set_rows(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()


class _Delegate(QStyledItemDelegate):
    def __init__(self, overlay: "QuickOpen", parent=None):
        super().__init__(parent)
        self.overlay = overlay

    def sizeHint(self, option, index):
        return QSize(PANEL_W - 16, ROW_H)

    def paint(self, p: QPainter, option, index):
        e: Entry = index.data(Qt.UserRole)
        r = QRectF(option.rect).adjusted(4, 1, -4, -1)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        if option.state & QStyle.State_Selected:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(76, 141, 255, 60))
            p.drawRoundedRect(r, 8, 8)
        icon_box = QRectF(r.left() + 10, r.center().y() - 9, 18, 18)
        thumb = self.overlay.thumb_for(e) if e.kind == FILE else None
        if e.kind == FILE and e.key:
            # The thumbnail (a dark box until it arrives), the type icon if none
            box = QRectF(r.left() + 6, r.center().y() - THUMB_H / 2, THUMB_W, THUMB_H)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 90))
            p.drawRoundedRect(box, 5, 5)
            if thumb:
                size = thumb.deviceIndependentSize()
                at = QRectF(0, 0, size.width(), size.height())
                at.moveCenter(box.center())
                p.drawPixmap(at.topLeft(), thumb)
            else:
                small_box = QRectF(0, 0, 18, 18)
                small_box.moveCenter(box.center())
                theme.draw_icon(p, e.icon or "file", small_box, QColor(theme.FAINT))
            icon_box = box
        elif e.kind == TAG and isinstance(e.payload, tuple) and e.payload[1]:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(e.payload[1]))
            p.drawEllipse(icon_box.adjusted(4, 4, -4, -4))
        else:
            theme.draw_icon(p, e.icon or "file", icon_box, QColor(theme.MUTED))
        font = QFont(option.font)
        font.setPixelSize(13)
        p.setFont(font)
        right = r.right() - 10
        label = e.hint or KIND_LABELS.get(e.kind, "")
        small = QFont(font)
        small.setPixelSize(11)
        p.setFont(small)
        label_w = QFontMetricsF(small).horizontalAdvance(label) + 14
        chip = QRectF(right - label_w, r.center().y() - 10, label_w, 20)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 14))
        p.drawRoundedRect(chip, 6, 6)
        p.setPen(QColor(theme.FAINT))
        p.drawText(chip, Qt.AlignCenter, label)
        text_left = icon_box.right() + 12
        text_w = chip.left() - 12 - text_left
        p.setFont(font)
        fm = QFontMetricsF(font)
        p.setPen(QColor(theme.TEXT))
        if e.subtitle:
            title_r = QRectF(text_left, r.top() + 5, text_w, 18)
            sub_r = QRectF(text_left, r.top() + 22, text_w, 16)
        else:
            title_r = QRectF(text_left, r.top(), text_w, r.height())
            sub_r = None
        p.drawText(title_r, Qt.AlignLeft | Qt.AlignVCenter,
                   fm.elidedText(e.title, Qt.ElideMiddle, text_w))
        if sub_r is not None:
            p.setFont(small)
            extra = e.subtitle
            if e.tags:
                extra = "#" + "  #".join(e.tags) + "   " + extra
            p.setPen(QColor(theme.FAINT))
            p.drawText(sub_r, Qt.AlignLeft | Qt.AlignVCenter,
                       QFontMetricsF(small).elidedText(extra, Qt.ElideMiddle, text_w))
        p.restore()


GO_TO_HINTS = "↵ open in the library    Esc close"


def folder_entries(groups) -> list[Entry]:
    """Go to folder (Ctrl+K): ``groups`` is (hint, icon, folders) in the order
    they are listed before anything is typed (destinations, favorites, recent,
    ...); each folder once, in its first group. A folder is found by its name or
    its parent folder's name; earlier groups win among equal matches."""
    out, seen = [], set()
    n = len(groups)
    for i, (hint, icon, folders) in enumerate(groups):
        for item in folders:
            folder, title = item if isinstance(item, tuple) else (item, "")
            if not folder:
                continue
            key = path_key(folder)
            if key in seen:
                continue
            seen.add(key)
            name = os.path.basename(folder.rstrip("\\/")) or folder
            parent = os.path.basename(os.path.dirname(folder.rstrip("\\/")))
            out.append(Entry(FOLDER, title or name, folder, folder, icon=icon, hint=hint,
                             folder=parent, boost=4 * (n - i)).prepare())
    return out


class QuickOpen(QWidget):
    """The Ctrl+F overlay (and Ctrl+K's, with folder entries only).
    ``sources()`` returns the entries to search (the window
    builds them: files from the index plus tags, playlists, folders, commands);
    ``activated(entry, alt)`` is emitted on Enter (alt: Ctrl+Enter)."""

    activated = Signal(object, bool)

    def __init__(self, sources, parent: QWidget, service=None,
                 placeholder="Search files, tags, playlists, folders, commands…",
                 hints="↵ open    Ctrl+↵ show in library    #tag to filter    Esc close"):
        super().__init__(parent)
        self.sources = sources
        self.entries: list[Entry] = []
        # Thumbnails of file results, from the library's ThumbService (shared
        # cache); None: rows show the type icon only.
        self.service = service
        self._thumbs: OrderedDict[str, QPixmap] = OrderedDict()
        self._asked: set[str] = set()  # keys this overlay asked for
        self._queued: set[str] = set()  # ... for the current results, not yet arrived
        self._no_thumb: set[str] = set()
        if service is not None:
            service.thumb_ready.connect(self._on_thumb)
        self.setAttribute(Qt.WA_StyledBackground)
        self.setStyleSheet("QuickOpen { background: rgba(0,0,0,110); }")
        self.panel = QFrame(self)
        self.panel.setObjectName("quickopen")
        self.panel.setStyleSheet(
            f"QFrame#quickopen {{ background: {theme.RAISED}; border: 1px solid {theme.BORDER};"
            " border-radius: 14px; }"
            f"QFrame#quickopen QLineEdit {{ background: transparent; border: none;"
            f" border-bottom: 1px solid {theme.BORDER}; border-radius: 0; padding: 12px 8px;"
            " font-size: 15px; }"
            "QFrame#quickopen QListView { background: transparent; border: none; }"
            f"QFrame#quickopen QLabel {{ color: {theme.FAINT}; font-size: 11px; }}")
        column = QVBoxLayout(self.panel)
        column.setContentsMargins(8, 4, 8, 8)
        column.setSpacing(4)
        self.field = QLineEdit(placeholderText=placeholder)
        self.field.addAction(theme.icon("search", theme.FAINT), QLineEdit.LeadingPosition)
        # Search a moment after typing stops (a 50,000-file library takes ~0.1 s).
        self._typing = QTimer(self, singleShot=True, interval=60)
        self._typing.timeout.connect(lambda: self._search(self.field.text()))
        self.field.textChanged.connect(lambda _t: self._typing.start())
        self.field.installEventFilter(self)
        column.addWidget(self.field)
        self.model = _Model(self)
        self.list = QListView()
        self.list.setModel(self.model)
        self.list.setItemDelegate(_Delegate(self, self.list))
        self.list.setUniformItemSizes(True)
        self.list.setFocusPolicy(Qt.NoFocus)
        self.list.clicked.connect(lambda index: self._activate(index, False))
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        column.addWidget(self.list, 1)
        parent.installEventFilter(self)  # follow the window's size
        self.hints = QLabel(hints)
        column.addWidget(self.hints)
        self.hide()

    # --- open / close ---

    def open(self, text: str = ""):
        self.entries = self.sources()
        self.setGeometry(self.parent().rect())
        self._place()
        self.show()
        self.raise_()
        self.field.setText(text)
        self._typing.stop()
        self._search(text)
        self.field.setFocus(Qt.ShortcutFocusReason)
        self.field.selectAll()

    def refresh_entries(self):
        """New files arrived from the index: search again, keeping the selection row."""
        if self.isVisible():
            self.entries = self.sources()
            self._search(self.field.text())

    def _place(self):
        """Centred near the top; as tall as the results (up to 8 rows)."""
        w = min(PANEL_W, self.width() - 32)
        rows = max(1, min(len(self.model.rows), 8))
        h = min(rows * ROW_H + 110, max(self.height() - 120, 200))
        self.panel.setGeometry(int((self.width() - w) / 2), int(min(96, self.height() * 0.12)),
                               int(w), int(h))

    def resizeEvent(self, event):
        self._place()

    def mousePressEvent(self, event):
        if not self.panel.geometry().contains(event.position().toPoint()):
            self.close_overlay()

    def close_overlay(self):
        self.hide()
        self._unqueue()
        if self.parent() is not None:
            self.parent().setFocus()

    # --- thumbnails ---

    def thumb_for(self, e: Entry) -> QPixmap | None:
        """A file result's thumbnail, scaled to fit its box; None while it is
        being made (asked for again on each paint, so it comes first) or if none
        can be made."""
        if self.service is None or not e.key:
            return None
        pixmap = self._thumbs.get(e.key)
        if pixmap is not None:
            self._thumbs.move_to_end(e.key)
            return pixmap
        if e.key not in self._no_thumb:
            self._asked.add(e.key)
            self.service.request_thumb(e.key, e.payload, media_kind(e.payload) or "video")
        return None

    def _ask_thumbs(self, rows):
        """Ask for the thumbnails of all the results at once, the last first so
        the top rows are made first (rows on screen ask again as they paint);
        the previous results' unfinished ones are forgotten."""
        if self.service is None:
            return
        wanted = [e for e in rows if e.kind == FILE and e.key and e.key not in self._thumbs
                  and e.key not in self._no_thumb]
        self._unqueue({e.key for e in wanted})
        for e in reversed(wanted):
            self._asked.add(e.key)
            self._queued.add(e.key)
            self.service.request_thumb(e.key, e.payload, media_kind(e.payload) or "video")

    def _unqueue(self, keep=frozenset()):
        if self.service is not None:
            self.service.drop(self._queued - keep)
        self._queued &= keep

    def _on_thumb(self, key: str, image):
        self._queued.discard(key)
        if key not in self._asked:
            return  # the library's, not ours
        if image is None or image.isNull():
            self._no_thumb.add(key)
        else:
            ratio = self.devicePixelRatioF()
            pixmap = QPixmap.fromImage(image).scaled(
                int(THUMB_W * ratio), int(THUMB_H * ratio), Qt.KeepAspectRatio,
                Qt.SmoothTransformation)
            pixmap.setDevicePixelRatio(ratio)
            self._thumbs[key] = pixmap
            while len(self._thumbs) > THUMBS_KEPT:
                self._thumbs.popitem(last=False)
        if self.isVisible():
            self.list.viewport().update()

    # --- search ---

    def _search(self, text: str):
        self.model.set_rows(rank(self.entries, text))
        self._ask_thumbs(self.model.rows)
        if self.model.rows:
            self.list.setCurrentIndex(self.model.index(0))
        self._place()

    def results(self) -> list[Entry]:
        return list(self.model.rows)

    def _activate(self, index, alt: bool):
        if not index.isValid():
            return
        entry = self.model.rows[index.row()]
        self.close_overlay()
        self.activated.emit(entry, alt)

    def eventFilter(self, obj, event):
        if obj is self.parent() and event.type() == QEvent.Resize and self.isVisible():
            self.setGeometry(self.parent().rect())
            return False
        if obj is self.field and event.type() == QEvent.KeyPress:
            key = event.key()
            row = self.list.currentIndex().row()
            n = len(self.model.rows)
            if key in (Qt.Key_Down, Qt.Key_Up, Qt.Key_PageDown, Qt.Key_PageUp) and n:
                step = {Qt.Key_Down: 1, Qt.Key_Up: -1, Qt.Key_PageDown: 8,
                        Qt.Key_PageUp: -8}[key]
                self.list.setCurrentIndex(self.model.index(max(0, min(n - 1, row + step))))
                return True
            if key in (Qt.Key_Return, Qt.Key_Enter):
                if self._typing.isActive():  # Enter right after typing: use the new results
                    self._typing.stop()
                    self._search(self.field.text())
                self._activate(self.list.currentIndex(),
                               bool(event.modifiers() & Qt.ControlModifier))
                return True
            if key == Qt.Key_Escape:
                self.close_overlay()
                return True
        if obj is self.field and event.type() == QEvent.ShortcutOverride:
            if event.key() in (Qt.Key_Escape, Qt.Key_Up, Qt.Key_Down, Qt.Key_Return,
                               Qt.Key_Enter, Qt.Key_Space) or event.matches(
                    QKeySequence.SelectAll):
                event.accept()  # the window's shortcuts don't fire while typing
                return True
            if event.text() and event.text().isprintable() and not (
                    event.modifiers() & (Qt.ControlModifier | Qt.AltModifier)):
                event.accept()
                return True
        return False
