"""The library sidebar (plan 2.7): folder tree on top, files below in a Grid
(thumbnails) or List (details) view.

Listing, details and thumbnails all happen on background threads; the views
only ever show what has arrived, so a folder of thousands of files never
freezes the window. Both views share one model, so they always show the same
files in the same order.
"""

from __future__ import annotations

import logging
import functools
import os
import subprocess
import sys
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

import shiboken6
from PySide6.QtCore import (QAbstractTableModel, QEvent, QFileSystemWatcher, QItemSelection,
                            QItemSelectionModel, QMimeData, QModelIndex, QObject, QPoint, QPointF,
                            QRect, QRectF, QSize, Qt, QTimer, QUrl,
                            Signal)
from PySide6.QtGui import (QColor, QDesktopServices, QDrag, QIcon, QFont, QFontMetrics, QKeySequence, QPainter,
                           QPainterPath, QLinearGradient, QPen, QPixmap)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup,
                               QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
                               QFrame, QLineEdit, QListView, QMenu, QSizePolicy, QSlider, QSplitter, QStackedWidget,
                               QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTableView, QToolButton, QToolTip,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from . import details, dropwork, library, librarydb, sendto, tagui, theme
from .config import Config
from .librarydb import MANUAL, SMART
from .library import (KIND_BADGES, KIND_FILTERS, KIND_LABELS, PROBED_FIELDS,
                      SORT_FIELDS, FOLDER, FileItem)
from .playlist import GIF, IMAGE, VIDEO, media_kind
from .thumbs import STRIP_N, ThumbService, file_key

log = logging.getLogger(__name__)

ACCENT = QColor(76, 141, 255)
PANEL = theme.PANEL
# (New columns go at the end, so saved widths keep their places; DEFAULT_ORDER
# is how they are shown until the columns are dragged.)
COLUMNS = ("name", "type", "duration", "resolution", "size", "modified", "created", "tags",
           "added")
DEFAULT_ORDER = ("name", "type", "duration", "resolution", "size", "modified", "added",
                 "created", "tags")
COLUMN_TITLES = {"name": "Name", "type": "Type", "duration": "Duration",
                 "resolution": "Resolution", "size": "Size", "modified": "Date modified",
                 "created": "Date created", "tags": "Tags", "added": "Date added"}
COLUMN_TIPS = {"added": "When the file came into this folder: moved, copied or saved here.\n"
                        "(Windows keeps no date added: a rename or an edit counts too.)"}
PIXMAP_CACHE = 600  # thumbnails kept in memory
SCALED_CACHE = 400  # of them, ready-scaled for the grid's cells (a few screens' worth)
PREFETCH_MS = 250  # how often the background asks for more off-screen thumbnails
PREFETCH_BATCH = 8  # and how many at a time
# Only this many files on from what's in view get thumbnails in the background: a
# folder listed with its subfolders can hold thousands, and making every one's
# thumbnail kept the disk and CPU busy for a long time (while videos played).
PREFETCH_AHEAD = 300
TREE_OPEN_MS = 700  # files dragged over a closed folder in Places: it opens
SEARCH_WAIT_ITEMS = 2000  # above this many files, a search waits for a pause in typing
SEARCH_WAIT_MS = 180
RELIST_MS, RELIST_DEEP_MS = 300, 3000  # after a change notice; with subfolders, longer
HISTORY = 50  # folders the mouse's Back button can go back through
WATCH_LIMIT = 200  # folders watched for changes at once (subfolder mode)
THIS_PC = "::thispc"  # the tree's This PC heading: your usual folders and the drives
PLAYLIST = "::playlist:"  # + id: a playlist in the tree (R22)
TAG = "::tag:"  # + id: a tag in the tree
GROUP = "::group:"  # the Playlists and Tags headings
TREE_KEPT = 300  # open folders remembered in Places
RESTORE_FOR_MS = 5000  # at start, how long the saved scroll and pane sizes are reapplied
WALL = "::wall:"  # + a saved wall's file: click to open it on the wall
SAVE_WALL = GROUP + "walls:save"  # the "Save current wall…" row
ITEMS_MIME = "application/x-diva-playlist-items"  # a drag inside a manual playlist
SOURCE_MIME = "application/x-diva-library-pane"  # the pane a drag started in
ROLE_PATH = Qt.UserRole + 1
ROLE_KIND = Qt.UserRole + 3  # a playlist's kind (manual or smart)
ROLE_GROUP = Qt.UserRole + 4  # a heading (Favorites, Playlists, Tags, Folders)
ROLE_COUNT = Qt.UserRole + 5  # files in a playlist or with a tag, drawn muted on the right
STAR = 16  # the favourite star at the right of a folder row
KIND_ICONS = {VIDEO: "film", GIF: "gif", IMAGE: "image"}  # the kind filter buttons

STYLE = f"""
QWidget#library {{ background: {PANEL}; color: {theme.TEXT}; }}
QWidget#treepanel {{ background: #111114; }}
QWidget#treepanel QTreeWidget {{ background: #111114; }}
QWidget#library QLabel {{ color: {theme.MUTED}; }}
QWidget#library QLabel#title {{ color: {theme.TEXT}; font-size: 15px; font-weight: 600; }}
QWidget#library QTreeWidget, QWidget#library QListView, QWidget#library QTableView {{
    background: {PANEL}; color: {theme.TEXT}; border: none; outline: 0; }}
QWidget#library QTreeWidget::item {{ height: 28px; padding-left: 2px; border-radius: 7px; }}
QWidget#library QTreeWidget::item:hover {{ background: rgba(255,255,255,0.05); }}
QWidget#library QTreeWidget::item:selected {{ background: {theme.ACCENT_SOFT}; color: #ffffff; }}
QWidget#library QTreeWidget {{ show-decoration-selected: 0; }}
QWidget#library QTreeWidget::branch, QWidget#library QTreeWidget::branch:selected,
QWidget#library QTreeWidget::branch:hover {{ background: transparent; }}
QWidget#library QLineEdit {{ padding-left: 8px; }}
QWidget#library QSplitter::handle {{ background: {theme.BORDER}; }}
QWidget#library QSplitter::handle:hover {{ background: {theme.ACCENT}; }}
"""


# --- model --------------------------------------------------------------------


class FileListModel(QAbstractTableModel):
    """The listed files, filtered and sorted; one row per file."""

    sort_requested = Signal(str, bool)  # field, descending (a header was clicked)
    reorder_requested = Signal(list, object)  # playlist item ids, before this item (None: end)
    files_dropped = Signal(list)  # files dragged in from outside (a manual playlist adds them)
    move_to_folder = Signal(list, str, bool)  # files dropped on a folder: paths, folder, copy
    samples_wanted = Signal(str)  # a folder cell is shown: find a few files for its preview

    def __init__(self, service: ThumbService, parent=None):
        super().__init__(parent)
        self.service = service
        self.folder_color = lambda path: None  # (the sidebar's: a folder's color)
        self.items: list[FileItem] = []  # everything listed
        self.rows: list[FileItem] = []  # shown: filtered and sorted
        self.keys: dict[str, str] = {}  # path -> cache key
        self._by_key: dict[str, list[FileItem]] = {}  # cache key -> listed items
        self._row_of: dict[str, int] = {}  # key -> row
        self._pixmaps: OrderedDict[str, QPixmap] = OrderedDict()
        self._prefetched: set[str] = set()  # thumbnails asked for ahead of time
        self._icons: dict[str, QIcon] = {}  # List view: the thumbnail in a fixed box
        self._no_thumb: set[str] = set()
        self._asked_thumb: set[str] = set()
        self._asked_info: set[str] = set()
        self._no_info: set[str] = set()  # files whose details can't be read
        self.sort_field, self.descending = "name", False
        self.kind, self.text, self.since = "all", "", None
        self.wants_thumbs = True  # Grid view (List view shows small ones too)
        self.tag_text: dict[str, str] = {}  # path key -> "tag, tag" (the Tags column)
        self.tag_colors: dict[str, list] = {}  # path key -> its tags' colors (a folder's dots)
        self.tag_keys: set[str] | None = None  # the tag filter: only these paths
        self.accepts_drops = False  # a manual playlist view
        self.drop_folder: str | None = None  # the folder shown: files dropped here move in
        self.folders_in_order = False  # This PC: the folders keep the order given
        self.reorder_enabled = False  # ... in its own order, unfiltered
        service.thumb_ready.connect(self._on_thumb)
        service.info_ready.connect(self._on_info)
        service.strip_frame.connect(self._on_strip)
        self.folders: list[FileItem] = []  # the location's subfolders, shown first
        # Folder previews: a few of each folder's files, (path, cache key, kind),
        # and which folder a sample's thumbnail belongs to.
        self._samples: dict[str, list[tuple[str, str, str]]] = {}
        self._sample_owner: dict[str, str] = {}
        self._samples_pending: set[str] = set()
        # Hover preview (2.14): the filmstrip frames of the hovered video, and
        # where the mouse is over it: (row, fraction 0..1) or None.
        self._strips: OrderedDict[str, list] = OrderedDict()
        self.hover: tuple[int, float] | None = None
        self._resort = QTimer(self, singleShot=True, interval=400)
        self._resort.timeout.connect(self.apply)

    # --- contents ---

    def set_items(self, items: list[FileItem]):
        """A new listing (another folder, or the same one after a change)."""
        self.items = items
        self.hover = None
        self.keys = {i.path: file_key(i.path, i.modified, i.size) for i in items}
        self._by_key: dict[str, list[FileItem]] = {}  # key -> its items (details arrive by key)
        for i in items:
            self._by_key.setdefault(self.keys[i.path], []).append(i)
        for f in self.folders:  # (they may have come first)
            self.keys[f.path] = "dir:" + _key(f.path)
        known = self.service.cache.lookup_many(list(self.keys.values()))
        for item in items:
            row = known.get(self.keys[item.path])
            if row is not None:
                item.duration, item.width, item.height = row[0], row[1], row[2]
                if row[3] == -1:
                    self._no_thumb.add(self.keys[item.path])
        self.apply()

    def configure(self, field: str, descending: bool, kind: str, text: str, since,
                  tag_keys: set[str] | None = None):
        self.sort_field, self.descending = field, descending
        self.kind, self.text, self.since = kind, text, since
        self.tag_keys = tag_keys
        self.apply()

    def set_tag_text(self, tags: dict[str, list[str]], colors: dict | None = None):
        self.tag_text = {k: ", ".join(v) for k, v in tags.items()}
        colors = colors or {}
        self.tag_colors = {k: [colors.get(librarydb.tag_key(n)) for n in v] for k, v in tags.items()}
        if self.rows:
            column = COLUMNS.index("tags")
            self.dataChanged.emit(self.index(0, column), self.index(len(self.rows) - 1, column))

    def set_folders(self, entries: list):
        """The location's subfolders, shown first like a directory: paths, or
        (path, modified, created) to sort them by date too."""
        entries = [(e, 0.0, 0.0) if isinstance(e, str) else tuple(e) for e in entries]
        if sorted(entries) == sorted((f.path, f.modified, f.created) for f in self.folders):
            return  # listed again, unchanged: leave the views alone
        self.folders = [FileItem(p, os.path.basename(p.rstrip("\\/")) or p, FOLDER, 0, m, c)
                        for p, m, c in entries]
        for f in self.folders:
            self.keys[f.path] = "dir:" + _key(f.path)
        self.apply()

    def apply(self):
        """Filter and sort again (keeps the views' selection by file)."""
        self.layoutAboutToBeChanged.emit()
        rows = library.filter_items(self.items, self.kind, self.text, self.since)
        terms = library.search_terms(self.text)
        folders = [f for f in self.folders
                   if self.tag_keys is None and library.name_matches(f.name, terms)]
        if self.tag_keys is not None:
            rows = [i for i in rows if _key(i.path) in self.tag_keys]
        if self.sort_field in PROBED_FIELDS:
            for item in rows:  # sorting by them needs every file's details
                if self._missing_info(item):
                    self._ask_info(item, urgent=False)
        # Selections and the current item follow their files to their new rows.
        old = self.persistentIndexList()
        paths = [self.rows[i.row()].path if 0 <= i.row() < len(self.rows) else None for i in old]
        if not self.folders_in_order:
            folders = library.sort_folders(folders, self.sort_field, self.descending)
        self.rows = (folders
                     + library.sort_items(rows, self.sort_field, self.descending))
        self._row_of = {self.keys[i.path]: n for n, i in enumerate(self.rows)}
        new = []
        for path, index in zip(paths, old):
            row = self.row_of_path(path) if path else -1
            new.append(self.index(row, index.column()) if row >= 0 else QModelIndex())
        self.changePersistentIndexList(old, new)
        self.layoutChanged.emit()

    def waiting_for_details(self) -> int:
        """Shown files still without the details the current sort needs."""
        if self.sort_field not in PROBED_FIELDS:
            return 0
        return sum(1 for i in self.rows if i.kind != FOLDER and self._missing_info(i))

    def _missing_info(self, item: FileItem) -> bool:
        return item.width is None and not item.missing and self.keys[item.path] not in self._no_info

    def item(self, row: int) -> FileItem | None:
        return self.rows[row] if 0 <= row < len(self.rows) else None

    def row_of_path(self, path: str) -> int:
        key = self.keys.get(path)
        return self._row_of.get(key, -1) if key else -1

    # --- background results ---

    def _on_thumb(self, key: str, image):
        self._asked_thumb.discard(key)
        if image is None:
            self._no_thumb.add(key)
        else:
            self._pixmaps[key] = QPixmap.fromImage(image)
            # Made ahead of time: first to go when memory is full (it stays on disk).
            self._pixmaps.move_to_end(key, last=key not in self._prefetched)
            self._icons.pop(key, None)
            while len(self._pixmaps) > PIXMAP_CACHE:
                self._icons.pop(self._pixmaps.popitem(last=False)[0], None)
        self._changed(key)

    def _on_strip(self, key: str, i: int, image):
        frames = self._strips.get(key)
        if frames is None:
            frames = self._strips[key] = [None] * STRIP_N
            while len(self._strips) > 24:  # a few recent films in memory
                self._strips.popitem(last=False)
        frames[i] = QPixmap.fromImage(image) if image is not None else False
        if self.hover is not None and self._row_of.get(key) == self.hover[0]:
            self._changed(key)

    def set_hover(self, row: int | None, fraction: float = 0.0):
        """The mouse is over ``row``'s picture at ``fraction`` of its width."""
        old = self.hover
        self.hover = None if row is None else (row, max(0.0, min(fraction, 0.999)))
        item = self.item(row) if row is not None else None
        if item is not None and item.kind == VIDEO and not item.missing:
            key = self.keys[item.path]
            if key not in self._strips:
                self._strips[key] = [None] * STRIP_N
                self.service.request_strip(key, item.path)
            self._strips.move_to_end(key)
        for state in (old, self.hover):
            if state is not None and 0 <= state[0] < len(self.rows):
                self.dataChanged.emit(self.index(state[0], 0), self.index(state[0], 0))

    def hover_frame(self, item: FileItem, row: int) -> QPixmap | None:
        """The filmstrip frame under the mouse for this item; None when not hovered
        (or that frame isn't made yet: the nearest made one stands in)."""
        if self.hover is None or self.hover[0] != row or item.kind != VIDEO:
            return None
        frames = self._strips.get(self.keys.get(item.path, ""))
        if not frames:
            return None
        want = int(self.hover[1] * STRIP_N)
        for i in sorted(range(STRIP_N), key=lambda n: abs(n - want)):
            if frames[i]:
                return frames[i]
        return None

    def _on_info(self, key: str, info):
        self._asked_info.discard(key)
        duration, width, height = info
        changed = False
        for item in self._by_key.get(key, ()):  # (not a pass over every file per answer)
            if width is None:
                self._no_info.add(key)  # unreadable: stop waiting for it
            else:
                item.duration, item.width, item.height = duration, width, height
            changed = True
        if not changed:
            return
        self._changed(key, ("name", "duration", "resolution"))
        if self.sort_field in PROBED_FIELDS:
            self._resort.start()  # re-sort once a batch has arrived, not per file

    def _changed(self, key: str, columns=("name",)):
        """Repaint the cells of ``key``'s row in ``columns``, one at a time: a
        range over several columns makes the views repaint their whole viewport,
        and thousands of thumbnails arriving did that thousands of times."""
        owner = self._sample_owner.get(key)
        if owner is not None and key not in self._row_of:
            key = self.keys.get(owner, "")  # a folder's preview: repaint the folder
        row = self._row_of.get(key)
        if row is not None:
            for name in columns:
                index = self.index(row, COLUMNS.index(name))
                self.dataChanged.emit(index, index)

    def _ask_thumb(self, item: FileItem):
        # Asked on every paint while it's missing: the queue keeps only the newest
        # requests, so a file scrolled past and back must be able to ask again;
        # asking again also moves it to the front.
        key = self.keys[item.path]
        if key in self._no_thumb or item.missing:
            return
        self._asked_thumb.add(key)
        self._prefetched.discard(key)
        self.service.request_thumb(key, item.path, item.kind)

    def folder_thumbs(self, folder: FileItem) -> list | None:
        """The folder's preview: a thumbnail (or None, not ready) for each of a
        few of its files; None until they're found, [] for an empty folder."""
        samples = self._samples.get(folder.path)
        if samples is None:
            self._samples[folder.path] = []  # asked once
            self._samples_pending.add(folder.path)
            self.samples_wanted.emit(folder.path)
            return None
        if folder.path in self._samples_pending:
            return None
        out = []
        for path, key, kind in samples:
            pixmap = self._pixmaps.get(key)
            if pixmap is None and key not in self._no_thumb:
                self.service.request_thumb(key, path, kind)
            out.append(pixmap if key not in self._no_thumb else False)
        return out

    def set_samples(self, folder: str, items: list):
        """A few files of ``folder`` (library.FileItem) were found for its preview."""
        self._samples_pending.discard(folder)
        samples = []
        for i in items:
            key = file_key(i.path, i.modified, i.size)
            samples.append((i.path, key, i.kind))
            self._sample_owner[key] = folder
        self._samples[folder] = samples
        self._changed(self.keys.get(folder, ""))

    def prefetch(self, item: FileItem) -> bool:
        """Make an off-screen file's thumbnail ahead of time, behind everything
        on screen. True if it was queued."""
        if item.kind == FOLDER or item.missing:
            return False
        key = self.keys.get(item.path)
        if (key is None or key in self._pixmaps or key in self._no_thumb
                or key in self._asked_thumb or key in self._prefetched):
            return False
        self._prefetched.add(key)
        # On disk already or not, the worker finds out (never the UI thread): one
        # read from the cache puts it in memory, so scrolling onto it shows it at once.
        self.service.request_thumb(key, item.path, item.kind, urgent=False)
        return True

    def _ask_info(self, item: FileItem, urgent=True):
        key = self.keys[item.path]
        if (key in self._asked_info and urgent is False) or item.missing:
            return
        self._asked_info.add(key)
        self.service.request_info(key, item.path, item.kind, urgent=urgent)

    def forget_requests(self):
        """The visible files changed completely: queued requests are stale."""
        self.service.cancel_all()
        self._asked_thumb.clear()
        self._prefetched.clear()
        self._samples.clear()  # folders' contents may have changed too
        self._samples_pending.clear()
        self._sample_owner.clear()
        self._asked_info.clear()

    _placeholder: QIcon | None = None

    def thumbnail(self, item: FileItem) -> QPixmap | None:
        """The thumbnail if it's ready; otherwise ask for it (visible items ask first)."""
        if item.kind == FOLDER:
            return None
        key = self.keys[item.path]
        pixmap = self._pixmaps.get(key)
        if pixmap is not None:
            self._pixmaps.move_to_end(key)
            return pixmap
        self._ask_thumb(item)
        return None

    def thumb_failed(self, item: FileItem) -> bool:
        return self.keys[item.path] in self._no_thumb

    # --- Qt model API ---

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return COLUMN_TITLES[COLUMNS[section]]
        if orientation == Qt.Horizontal and role == Qt.ToolTipRole:
            return COLUMN_TIPS.get(COLUMNS[section])
        return None

    def data(self, index, role=Qt.DisplayRole):
        item = self.item(index.row())
        if item is None:
            return None
        column = COLUMNS[index.column()]
        if role == Qt.DisplayRole:
            if column == "tags":
                return self.tag_text.get(_key(item.path), "")
            if item.kind == FOLDER:
                return item.name if column == "name" else ("Folder" if column == "type" else "")
            if column in ("duration", "resolution") and item.width is None and not item.missing:
                self._ask_info(item)  # List view: details for the rows on screen
            return _cell(item, column)
        if role == Qt.ForegroundRole and item.missing:
            return QColor(142, 142, 147)
        if role == Qt.DecorationRole and column == "name" and item.kind == FOLDER:
            return theme.icon("folder", self.folder_color(item.path) or theme.MUTED)
        if role == Qt.DecorationRole and column == "name":
            # An icon, not a pixmap: views draw a pixmap at its own size, an icon
            # at the table's icon size.
            # A placeholder keeps the names lined up until the thumbnail comes.
            pixmap = self.thumbnail(item)
            if pixmap is None:
                if self._placeholder is None:
                    self._placeholder = QIcon(_boxed(None))
                return self._placeholder
            key = self.keys[item.path]
            icon = self._icons.get(key)
            if icon is None:
                icon = self._icons[key] = QIcon(_boxed(pixmap))
            return icon
        if role == Qt.ToolTipRole:
            return "File not found" if item.missing else None  # (no path on hover)
        if role == ROLE_PATH:
            return item.path
        if role == Qt.TextAlignmentRole and column in ("duration", "size"):
            return int(Qt.AlignRight | Qt.AlignVCenter)
        return None

    def flags(self, index):
        if not index.isValid():
            return (Qt.ItemIsDropEnabled if self.accepts_drops or self.drop_folder
                    else Qt.NoItemFlags)
        flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsDragEnabled
        item = self.item(index.row())
        if self.accepts_drops or (item is not None and item.kind == FOLDER):
            flags |= Qt.ItemIsDropEnabled  # files dropped on a folder move into it
        return flags

    def mimeTypes(self):
        return ["text/uri-list", ITEMS_MIME]

    def mimeData(self, indexes):
        paths, ids = [], []
        for index in indexes:
            item = self.item(index.row())
            if item is not None and item.path not in paths:
                paths.append(item.path)
                if item.item_id is not None:
                    ids.append(str(item.item_id))
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(p) for p in paths])
        data.setData(SOURCE_MIME, str(id(self)).encode())  # which pane it came from
        if ids:
            data.setData(ITEMS_MIME, ",".join(ids).encode())
        return data

    def supportedDragActions(self):
        return Qt.CopyAction | Qt.MoveAction

    def supportedDropActions(self):
        return Qt.CopyAction | Qt.MoveAction

    def _drop_folder(self, data, row, parent) -> str | None:
        """The folder a drop lands on, if the drop holds files: a folder cell, or
        (files dragged from somewhere else, like the other pane) the folder shown."""
        if not data.hasUrls():
            return None
        item = self.item(parent.row()) if parent.isValid() else None
        if item is not None and item.kind == FOLDER:
            return item.path
        if (self.drop_folder and not self.accepts_drops
                and bytes(data.data(SOURCE_MIME)).decode() != str(id(self))):
            return self.drop_folder
        return None

    protected = staticmethod(lambda: ())  # keys of folders a drop never moves (Sidebar sets)

    def _files_for(self, data, folder: str) -> list[str]:
        """The dropped files and folders that can move into ``folder``."""
        return movable_into([u.toLocalFile() for u in data.urls() if u.isLocalFile()],
                            folder, self.protected())

    def canDropMimeData(self, data, action, row, column, parent):
        folder = self._drop_folder(data, row, parent)
        if folder is not None:
            return bool(self._files_for(data, folder))
        if not self.accepts_drops:
            return False
        if data.hasFormat(ITEMS_MIME):
            return self.reorder_enabled
        return data.hasUrls()

    def dropMimeData(self, data, action, row, column, parent):
        """A drag inside a manual playlist reorders it; files from elsewhere are added.
        Returns False: the playlist changes in the database, then the view lists it."""
        if not self.canDropMimeData(data, action, row, column, parent):
            return False
        folder = self._drop_folder(data, row, parent)
        if folder is not None:
            paths = self._files_for(data, folder)
            self.move_to_folder.emit(paths, folder, drop_copies(paths, folder))
            return False  # the files move on disk; the library relists by itself
        if data.hasFormat(ITEMS_MIME):
            ids = [int(x) for x in bytes(data.data(ITEMS_MIME)).decode().split(",") if x]
            target = parent.row() if parent.isValid() else row
            before = self.rows[target].item_id if 0 <= target < len(self.rows) else None
            while before in ids:  # dropped onto itself: the next one not moving
                target += 1
                before = self.rows[target].item_id if target < len(self.rows) else None
            self.reorder_requested.emit(ids, before)
        else:
            paths = [u.toLocalFile() for u in data.urls() if u.isLocalFile()]
            if paths:
                self.files_dropped.emit(paths)
        return False

    def sort(self, column, order=Qt.AscendingOrder):
        self.sort_requested.emit(COLUMNS[column], order == Qt.DescendingOrder)


def _cell(item: FileItem, column: str) -> str:
    if column == "name":
        return f"{item.name}  (missing)" if item.missing else item.name
    if column == "type":
        return KIND_LABELS.get(item.kind, "")
    if column == "duration":
        return library.format_duration(item.duration) if item.kind != "image" else ""
    if column == "resolution":
        return f"{item.width} × {item.height}" if item.width else ""
    if column == "size":
        return library.format_size(item.size)
    if column == "modified":
        return library.format_time(item.modified)
    if column == "created":
        return library.format_time(item.created)
    if column == "added":
        return library.format_time(item.added)
    return ""


# --- grid view painting ----------------------------------------------------------


FOLDER_BACK = QColor(196, 140, 40)
FOLDER_FRONT_TOP = QColor(246, 196, 82)
FOLDER_FRONT_BOTTOM = QColor(228, 168, 52)
# Folder colors (right-click a folder > Color), in the menu's order.
FOLDER_COLORS = (("Red", "#e5484d"), ("Orange", "#f76b15"), ("Yellow", "#f5c542"),
                 ("Green", "#30a46c"), ("Teal", "#12a594"), ("Blue", "#3e7bfa"),
                 ("Purple", "#8e4ec6"), ("Pink", "#d6409f"), ("Gray", "#8b8d98"))


FOLDER_NAME = QColor(236, 236, 240)  # a folder's name on its front (light gray)


def paint_folder(p: QPainter, box: QRectF, thumbs: list, color: str | None = None,
                 name: str = "", font: QFont | None = None, tags=None):
    """A solid folder filling ``box``: back with its tab, up to three of its
    files' thumbnails (None: not ready yet, False: none can be made) fanned
    out of it like papers, and the front over their lower part, in ``color``
    (else the usual yellow), with ``name`` written along its bottom and a dot
    for each of its ``tags`` (their colors) at the top right."""
    if color:
        tint = QColor(color)
        back_color, front_top, front_bottom = tint.darker(135), tint.lighter(108), tint
    else:
        back_color, front_top, front_bottom = FOLDER_BACK, FOLDER_FRONT_TOP, FOLDER_FRONT_BOTTOM
    fw = min(box.width() * 0.8, box.height() * 1.22)
    fh = fw * 0.76
    x, y = box.center().x() - fw / 2, box.center().y() - fh / 2 + fh * 0.02
    r = fw * 0.05
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    p.setPen(Qt.NoPen)
    back = QPainterPath()
    back.addRoundedRect(QRectF(x, y + fh * 0.1, fw, fh * 0.9), r, r)
    tab = QPainterPath()
    tab.addRoundedRect(QRectF(x, y, fw * 0.4, fh * 0.2), r, r)
    p.fillPath(back.united(tab), back_color)
    # The papers: back one first, each a little turned.
    papers = list(thumbs[:3])
    spots = {1: [(0.0, 0.0)], 2: [(-0.1, -4), (0.1, 4)],
             3: [(-0.15, -7), (0.0, 0), (0.15, 7)]}.get(len(papers), [])
    pw, ph = fw * 0.6, fw * 0.42
    for (dx, angle), pixmap in zip(spots, papers):
        p.save()
        p.translate(x + fw / 2 + dx * fw, y + fh * 0.04 + ph / 2 + abs(dx) * fh * 0.12)
        p.rotate(angle)
        paper = QRectF(-pw / 2, -ph / 2, pw, ph)
        p.setBrush(QColor(250, 250, 250))
        p.drawRoundedRect(paper.adjusted(-2, -2, 2, 2), 3, 3)
        if pixmap:
            # Fill the paper (cropped to its shape, like a photo print).
            src = QRectF(pixmap.rect())
            scale = max(pw / src.width(), ph / src.height())
            cut = QRectF(0, 0, pw / scale, ph / scale)
            cut.moveCenter(src.center())
            p.drawPixmap(paper, pixmap, cut)
        else:
            p.fillRect(paper, QColor(70, 70, 74) if pixmap is False else QColor(210, 210, 214))
        p.restore()
    # The front, over the papers' lower part.
    front = QPainterPath()
    top = y + fh * (0.56 if papers else 0.26)
    front.addRoundedRect(QRectF(x, top, fw, y + fh - top), r, r)
    shade = QLinearGradient(0, top, 0, y + fh)
    shade.setColorAt(0, front_top)
    shade.setColorAt(1, front_bottom)
    p.fillPath(front, shade)
    edge = QColor(front_top.lighter(130))
    edge.setAlpha(150)
    p.setPen(QPen(edge, 1))
    p.drawLine(QPointF(x + r, top + 0.5), QPointF(x + fw - r, top + 0.5))  # its lit edge
    if name:  # the name on the front, at the bottom: semi-bold, light gray
        semi = QFont(font if font is not None else p.font())
        semi.setWeight(QFont.DemiBold)
        p.setFont(semi)
        metrics = QFontMetrics(semi)
        line = QRectF(x + fw * 0.07, y + fh - metrics.height() - fh * 0.06,
                      fw * 0.86, metrics.height())
        if line.top() > top + 2:  # (only when the front is tall enough for it)
            text = metrics.elidedText(name, Qt.ElideMiddle, int(line.width()))
            p.setPen(QColor(0, 0, 0, 90))  # a soft shadow keeps it readable on light colors
            p.drawText(line.translated(0, 1), Qt.AlignHCenter | Qt.AlignVCenter, text)
            p.setPen(FOLDER_NAME)
            p.drawText(line, Qt.AlignHCenter | Qt.AlignVCenter, text)
    if tags:  # the folder's tags: a dot each, along the top right (four at most)
        d = max(6.0, fw * 0.06)
        p.setPen(QPen(QColor(0, 0, 0, 120), 1))
        for i, c in enumerate(tags[:4]):
            p.setBrush(QColor(c or "#8e8e93"))
            p.drawEllipse(QRectF(x + fw - r - (i + 1) * (d + 3), y + fh * 0.1 + 3, d, d))
    p.restore()


class ThumbDelegate(QStyledItemDelegate):
    """A Grid cell: thumbnail (or placeholder), type badge, duration, name below."""

    def __init__(self, model: FileListModel, parent=None):
        super().__init__(parent)
        self.model = model
        self.size = 128
        self.on_wall: set[str] = set()  # normcased paths of files shown in tiles
        # Thumbnails ready to blit: scaled to the box, corners rounded, at the
        # screen's pixel ratio; keyed by the pixmap's data, so a replaced one
        # is simply a new entry (SCALED_CACHE at most, least recently used out).
        self._scaled: OrderedDict[tuple, QPixmap] = OrderedDict()
        self._font_src: QFont | None = None
        self._small_font = self._name_font = self._name_metrics = None

    def _fonts(self, base: QFont):
        if self._font_src is None or base != self._font_src:
            self._font_src = QFont(base)
            small = QFont(base)
            small.setPixelSize(10)
            small.setBold(True)
            name = QFont(base)
            name.setPixelSize(11)
            self._small_font, self._name_font = small, name
            self._name_metrics = QFontMetrics(name)
        return self._small_font, self._name_font, self._name_metrics

    def scaled(self, pixmap: QPixmap, box: QRectF, dpr: float) -> QPixmap:
        """``pixmap`` fitted into ``box`` with the box's rounded corners, made once
        (smoothly) and then drawn as it is: scaling every visible thumbnail on
        every paint was most of a repaint's cost in a big folder."""
        w, h = int(box.width()), int(box.height())
        key = (pixmap.cacheKey(), w, h, dpr)
        out = self._scaled.get(key)
        if out is not None:
            self._scaled.move_to_end(key)
            return out
        fit = pixmap.size().scaled(QSize(w, h), Qt.KeepAspectRatio)
        picture = pixmap.scaled(QSize(round(fit.width() * dpr), round(fit.height() * dpr)),
                                Qt.KeepAspectRatio, Qt.SmoothTransformation)
        out = QPixmap(picture.size())
        out.fill(Qt.transparent)
        p = QPainter(out)
        p.setRenderHint(QPainter.Antialiasing)
        # The box's rounded corners, where the picture reaches them.
        clip = QPainterPath()
        corner = QRectF(-(w * dpr - picture.width()) / 2, -(h * dpr - picture.height()) / 2,
                        w * dpr, h * dpr)
        clip.addRoundedRect(corner, 4 * dpr, 4 * dpr)
        p.setClipPath(clip)
        p.drawPixmap(0, 0, picture)
        p.end()
        out.setDevicePixelRatio(dpr)
        self._scaled[key] = out
        while len(self._scaled) > SCALED_CACHE:
            self._scaled.popitem(last=False)
        return out

    def dot_rect(self, cell) -> QRectF:
        """Where the "on the wall" dot of a cell is (a click on it closes the tile)."""
        cell = QRectF(cell).adjusted(3, 3, -3, -3)
        return QRectF(cell.right() - 3 - DOT - 4, cell.top() + 3 + 4, DOT, DOT)

    def cell_size(self) -> QSize:
        return QSize(self.size + 12, round(self.size * 0.62) + 30)

    def sizeHint(self, option, index):
        return self.cell_size()

    def paint(self, p: QPainter, option, index):
        item = self.model.item(index.row())
        if item is None:
            return
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        cell = QRectF(option.rect).adjusted(3, 3, -3, -3)
        selected = bool(option.state & QStyle.State_Selected)
        hovered = bool(option.state & QStyle.State_MouseOver)
        if selected:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(76, 141, 255, 60))
            p.drawRoundedRect(cell, 6, 6)
        elif hovered:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 18))
            p.drawRoundedRect(cell, 6, 6)
        box = QRectF(cell.left() + 3, cell.top() + 3, cell.width() - 6, round(self.size * 0.62))
        path = QPainterPath()
        path.addRoundedRect(box, 4, 4)
        if item.kind == FOLDER:  # a solid folder with a few of its files peeking out
            # (on the list's own background: a box behind it looked selected);
            # its name on its front, at the bottom.
            _small, name_font, _metrics = self._fonts(option.font)
            paint_folder(p, box, self.model.folder_thumbs(item) or [],
                         self.model.folder_color(item.path), item.name, name_font,
                         self.model.tag_colors.get(_key(item.path)))
            p.restore()
            return
        p.fillPath(path, QColor(42, 42, 44))
        pixmap = self.model.thumbnail(item)
        frame = self.model.hover_frame(item, index.row())
        if frame is not None:
            pixmap = frame  # hover preview: the part of the video under the mouse
        if pixmap is not None and not pixmap.isNull():
            ready = self.scaled(pixmap, box, p.device().devicePixelRatioF())
            size = ready.deviceIndependentSize()
            p.drawPixmap(QPointF(box.center().x() - size.width() / 2,
                                 box.center().y() - size.height() / 2), ready)
        else:
            p.setPen(QColor(120, 120, 124))
            p.drawText(box, Qt.AlignCenter,
                       "Missing" if item.missing
                       else "No preview" if self.model.thumb_failed(item) else "…")
        small, _name_font, _metrics = self._fonts(option.font)
        p.setFont(small)
        if hovered:  # the type and length only while the mouse is on it (2.14)
            _pill(p, QPointF(box.left() + 4, box.top() + 4), KIND_BADGES.get(item.kind, ""),
                  top_left=True)
        hover = self.model.hover
        if item.kind == VIDEO and hover is not None and hover[0] == index.row():
            p.save()  # where in the video the preview is, along the bottom
            p.setClipPath(path)
            p.fillRect(QRectF(box.left(), box.bottom() - 3, box.width(), 3), QColor(0, 0, 0, 140))
            p.fillRect(QRectF(box.left(), box.bottom() - 3, box.width() * hover[1], 3),
                       QColor(76, 141, 255))
            p.restore()
        elif item.kind == VIDEO and item.duration and hovered:
            _pill(p, QPointF(box.right() - 4, box.bottom() - 4),
                  library.format_duration(item.duration), top_left=False)
        if _key(item.path) in self.on_wall:
            _dot(p, self.dot_rect(option.rect))
        self._name(p, option, item, cell, box, selected)
        p.restore()

    def _name(self, p, option, item, cell, box, selected):
        _small, name, metrics = self._fonts(option.font)
        p.setFont(name)
        p.setPen(QColor(245, 245, 247) if selected else QColor(200, 200, 204))
        text_rect = QRectF(cell.left() + 4, box.bottom() + 3, cell.width() - 8, 18)
        p.drawText(text_rect, Qt.AlignLeft | Qt.AlignVCenter,
                   metrics.elidedText(item.name, Qt.ElideMiddle, int(text_rect.width())))


DOT = 12.0
DOT_TIP = "Close its tile"


@functools.lru_cache(maxsize=1 << 16)
def _key(path: str) -> str:
    # Remembered: abspath asks Windows for the full path every time, and this
    # runs for every cell on every paint.
    return os.path.normcase(os.path.abspath(path))


def _dot(p: QPainter, r: QRectF):
    """The accent dot marking a file that is open in a tile (plan 2.10)."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(QPen(QColor(0, 0, 0, 160), 2))
    p.setBrush(QColor(76, 141, 255))
    p.drawEllipse(r)
    p.restore()


class NameDelegate(QStyledItemDelegate):
    """The List view's Name column, with the same "on the wall" dot at its right."""

    def __init__(self, model, parent=None):
        super().__init__(parent)
        self.model = model
        self.on_wall: set[str] = set()

    def dot_rect(self, cell) -> QRectF:
        cell = QRectF(cell)
        return QRectF(cell.right() - DOT - 6, cell.center().y() - DOT / 2, DOT, DOT)

    def paint(self, p: QPainter, option, index):
        super().paint(p, option, index)
        item = self.model.item(index.row())
        if item is not None and _key(item.path) in self.on_wall:
            _dot(p, self.dot_rect(option.rect))


class _DotClicks(QObject):
    """A click on an "on the wall" dot closes that tile instead of selecting."""

    def __init__(self, sidebar, view, delegate):
        super().__init__(view)
        self.sidebar, self.view, self.delegate = sidebar, view, delegate

    def _hover(self, pos):
        """Hover preview: which video picture the mouse is on, and how far across."""
        model = self.sidebar.model
        index = self.view.indexAt(pos)
        item = model.item(index.row()) if index.isValid() else None
        if item is None or item.kind != VIDEO:
            if model.hover is not None:
                model.set_hover(None)
            return
        r = QRectF(self.view.visualRect(index)).adjusted(6, 6, -6, -6)
        fraction = (pos.x() - r.left()) / r.width() if r.width() > 0 else 0.0
        if model.hover is None or model.hover[0] != index.row() \
                or int(model.hover[1] * STRIP_N * 4) != int(fraction * STRIP_N * 4):
            model.set_hover(index.row(), fraction)

    def _dot_at(self, pos):
        index = self.view.indexAt(pos)
        if not index.isValid() or (self.view is self.sidebar.table and index.column() != 0):
            return None
        item = self.sidebar.model.item(index.row())
        if item is None or _key(item.path) not in self.delegate.on_wall:
            return None
        if self.delegate.dot_rect(self.view.visualRect(index)).adjusted(-3, -3, 3, 3) \
                .contains(QPointF(pos)):
            return item.path
        return None

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick) \
                and event.button() == Qt.LeftButton:
            path = self._dot_at(event.position().toPoint())
            if path is not None:
                if kind == QEvent.MouseButtonPress:
                    self.sidebar.remove_from_wall_requested.emit(path)
                return True
        elif kind == QEvent.MouseMove and self.view is self.sidebar.grid:
            self._hover(event.position().toPoint())
        elif kind == QEvent.Leave and self.view is self.sidebar.grid:
            self.sidebar.model.set_hover(None)
        elif kind == QEvent.ToolTip:
            if self._dot_at(event.pos()) is not None:
                QToolTip.showText(event.globalPos(), DOT_TIP, self.view)
                return True
        return False


def _pill(p: QPainter, at, text: str, top_left: bool):
    if not text:
        return
    metrics = QFontMetrics(p.font())
    w, h = metrics.horizontalAdvance(text) + 8, metrics.height() + 2
    r = QRectF(at.x(), at.y(), w, h) if top_left else QRectF(at.x() - w, at.y() - h, w, h)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(0, 0, 0, 170))
    p.drawRoundedRect(r, 3, 3)
    p.setPen(QColor(245, 245, 247))
    p.drawText(r, Qt.AlignCenter, text)


# --- background listing ------------------------------------------------------------


def _same_files(old, new) -> bool:
    """The same files, sizes and dates (so the shown rows would not change)."""
    return len(old) == len(new) and {(i.path, i.size, i.modified) for i in old} == {
        (i.path, i.size, i.modified) for i in new}


class _Lister(QObject):
    """Lists folders and subfolders on worker threads; stale answers are dropped."""

    listed = Signal(int, object, bool)  # generation, items, complete
    children = Signal(str, object)  # folder, [its subfolders]
    samples = Signal(str, object)  # folder, a few of its files (its preview in the grid)
    watched = Signal(int, object)  # generation, folders to watch

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="library")
        # Places' subfolders on their own thread: at start a few hundred folders
        # left open are listed again, and the files shouldn't wait behind them.
        self._tree_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="library-tree")
        self.generation = 0
        self.db = None  # R22: tagged files renamed outside the app are found again

    def list(self, folders: list[str], recursive: bool) -> int:
        self.generation += 1
        gen = self.generation

        def work():
            items, complete = [], True
            dirs: list[str] = []
            for folder in folders:
                found, done = library.scan_folder(folder, recursive,
                                                  cancelled=lambda: gen != self.generation)
                items += found
                complete = complete and done
                if self.db is not None and done:
                    try:
                        self.db.reconcile(folder, [i.path for i in found], recursive,
                                          sizes={i.path: i.size for i in found})
                    except Exception:
                        log.exception("matching moved files in %s failed", folder)
                dirs.append(folder)
                if recursive:
                    dirs += _walk_dirs(folder, WATCH_LIMIT - len(dirs))
            if gen == self.generation:
                self.listed.emit(gen, items, complete)
                self.watched.emit(gen, dirs[:WATCH_LIMIT])
        self._pool.submit(_logged(work))
        return gen

    def list_items(self, load) -> int:
        """A playlist or tag view: ``load()`` gives its entries (librarydb.Item)."""
        self.generation += 1
        gen = self.generation

        def work():
            items = [_file_item(i) for i in load()]
            if gen == self.generation:
                self.listed.emit(gen, items, True)
                self.watched.emit(gen, [])
        self._pool.submit(_logged(work))
        return gen

    def folder_samples(self, folder: str):
        self._pool.submit(_logged(lambda: self.samples.emit(folder,
                                                           library.folder_samples(folder))))

    def subfolders(self, folder: str, urgent=False):
        """``urgent``: the folder shown (its subfolders lead the grid), with the
        files; otherwise a folder opened in Places, on Places' own thread."""
        def work():
            # Every subfolder, like a directory (also empty ones: files can be
            # dragged into them).
            self.children.emit(folder, library.subfolder_entries(folder))
        (self._pool if urgent else self._tree_pool).submit(_logged(work))

    def shutdown(self):
        self.generation += 1
        self._pool.shutdown(wait=False, cancel_futures=True)
        self._tree_pool.shutdown(wait=False, cancel_futures=True)


def _tagged_media(items) -> list[str]:
    """A tag's files to play: its files, and a tagged folder's own media files
    (in name order) where the folder is."""
    out = []
    for i in items:
        if os.path.isdir(i.path):
            found, _done = library.scan_folder(i.path)
            out += [f.path for f in library.sort_items(found, "name")]
        elif os.path.exists(i.path):
            out.append(i.path)
    return list(dict.fromkeys(out))


def _file_item(entry) -> FileItem:
    """A row for a playlist or tag entry; a file that's gone is kept, marked missing."""
    path = entry.path
    name = os.path.basename(path)
    kind = media_kind(path) or VIDEO
    try:
        st = os.stat(path)
        if os.path.isdir(path):  # a tagged folder
            kind = FOLDER
            name = os.path.basename(path.rstrip("\\/")) or path
        return FileItem(path, name, kind, st.st_size, st.st_mtime,
                        getattr(st, "st_birthtime", st.st_ctime),
                        position=entry.position, item_id=entry.item_id)
    except OSError:
        return FileItem(path, name, kind, 0, 0.0, 0.0, missing=True,
                        position=entry.position, item_id=entry.item_id)


def _ref(location) -> tuple[str, int] | None:
    """("playlist" | "tag", id) for a playlist or tag location."""
    for prefix, kind in ((PLAYLIST, "playlist"), (TAG, "tag")):
        if isinstance(location, str) and location.startswith(prefix):
            try:
                return kind, int(location[len(prefix):])
            except ValueError:
                return None
    return None


def _is_folder(path) -> bool:
    return bool(path) and not str(path).startswith("::")


def _inside_key(key: str, folder_key: str) -> bool:
    return key == folder_key or key.startswith(folder_key.rstrip("\\/") + os.sep)


@functools.lru_cache(maxsize=1)
def _usual_keys() -> frozenset:
    """Folders a drop never moves: your home folder and its usual folders."""
    from PySide6.QtCore import QStandardPaths as SP
    kinds = (SP.HomeLocation, SP.DesktopLocation, SP.DocumentsLocation, SP.DownloadLocation,
             SP.MoviesLocation, SP.PicturesLocation, SP.MusicLocation)
    return frozenset(_key(p) for p in (SP.writableLocation(k) for k in kinds) if p)


def movable_into(paths: list[str], folder: str, protected=()) -> list[str]:
    """The dropped files and folders that can move into ``folder``: not already
    in it, and for a folder, not ``folder`` itself or a folder it is in, not a
    drive, your usual folders (Desktop, Downloads...) or ``protected`` (keys: the
    library folders and favorites)."""
    key = _key(folder)
    kept = set(protected) | _usual_keys()
    out = []
    for p in paths:
        if not p or p.startswith("::"):
            continue
        k = _key(p)
        if os.path.dirname(k) == key:
            continue  # already there
        if os.path.isfile(p):
            out.append(p)
        elif os.path.isdir(p):
            if (os.path.splitdrive(k)[1].strip("\\/") == "" or k in kept
                    or _inside_key(key, k)):
                continue
            out.append(p)
    return out


def drop_copies(paths: list[str], folder: str) -> bool:
    """Whether a drop copies (True) or moves, as in Explorer: Ctrl copies, Shift
    moves; otherwise files move within a drive and are copied to another one."""
    mods = QApplication.keyboardModifiers()
    if mods & Qt.ControlModifier:
        return True
    if mods & Qt.ShiftModifier:
        return False

    def drive(p):
        return os.path.splitdrive(os.path.abspath(p))[0].casefold()
    return any(drive(p) != drive(folder) for p in paths)


PLACES_CACHE = "places.json"  # beside the thumbnails: Places' open folders' subfolders
PLACES_KEPT = 400  # folders in it at most
FRESH_S = 5.0  # a folder listed this recently isn't listed again when Places is rebuilt
ASKED_S = 10.0  # a listing asked for this recently is still coming: not asked again


def _places_cache_path() -> str:
    from .thumbs import cache_dir
    return os.path.join(os.path.dirname(cache_dir()), PLACES_CACHE)


def _load_places_cache() -> dict:
    """The subfolders of the folders left open in Places, as listed last time:
    Places opens as it was at once (each is listed again in the background)."""
    import json
    try:
        with open(_places_cache_path(), encoding="utf-8") as f:
            data = json.load(f)
        return {str(folder): [(str(p), 0.0, 0.0) for p in subs if isinstance(p, str)]
                for folder, subs in data.items() if isinstance(subs, list)}
    except (OSError, ValueError, AttributeError):
        return {}


def _save_places_cache(children: dict, open_folders: set):
    import json
    keep = {folder: [p for p, *_t in subs] for folder, subs in children.items()
            if folder in open_folders}
    keep = dict(list(keep.items())[:PLACES_KEPT])
    path = _places_cache_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(keep, f)
        os.replace(path + ".tmp", path)
    except OSError:
        log.warning("couldn't keep Places for next time", exc_info=True)


def this_pc_folders() -> list[str]:
    """This PC: Desktop, Downloads, Videos, Pictures, then every drive."""
    from PySide6.QtCore import QStandardPaths as SP
    out, seen = [], set()
    for kind in (SP.DesktopLocation, SP.DownloadLocation, SP.MoviesLocation,
                 SP.PicturesLocation):
        path = SP.writableLocation(kind)
        if path and os.path.isdir(path) and os.path.normcase(path) not in seen:
            seen.add(os.path.normcase(path))
            out.append(os.path.normpath(path))
    drives = os.listdrives() if hasattr(os, "listdrives") else (
        [] if sys.platform == "win32" else ["/"])
    return out + list(drives)


# Settings each library pane keeps for itself; the second pane's are saved in
# Config.library_pane2 (the rest, like favourites, is shared).
PANE_STATE = ("library_folder", "library_view", "library_kind", "library_sort",
              "library_sort_desc", "library_subfolders", "library_thumb", "library_tree_open",
              "library_tree_width", "library_playlist_sort", "library_playlist_desc",
              "library_tag_filter", "library_column_widths", "library_column_order",
              "library_hidden_columns", "library_current")


class _PaneConfig:
    """The settings as the second pane sees them: its own place, view and sort;
    everything else is the app's ``Config``."""

    def __init__(self, base):
        from .config import _valid
        own = {k: getattr(base, k) for k in PANE_STATE}
        own["library_folder"] = THIS_PC
        for k, raw in (base.library_pane2 or {}).items():
            if k in own:
                value = _valid(k, raw, own[k])
                if value is not None:
                    own[k] = value
        own["library_tree_open"] = False  # no Places column: Back and Up move around
        object.__setattr__(self, "_base", base)
        object.__setattr__(self, "_own", own)

    def __getattr__(self, name):
        own = object.__getattribute__(self, "_own")
        if name in own:
            return own[name]
        return getattr(object.__getattribute__(self, "_base"), name)

    def __setattr__(self, name, value):
        if name in self._own:
            self._own[name] = value
        else:
            setattr(self._base, name, value)

    def sync(self):
        """Put this pane's settings into the app's Config (saved with it)."""
        self._base.library_pane2 = dict(self._own)

    def save(self):
        self.sync()
        self._base.save()


def _star_rect(row: QRectF) -> QRectF:
    return QRectF(row.right() - STAR - 8, row.center().y() - STAR / 2, STAR, STAR)


class _TreeDelegate(QStyledItemDelegate):
    """Headings as small captions; counts muted on the right; a star on folders
    (filled for favourites, an outline on hover)."""

    def __init__(self, is_favorite, parent=None):
        super().__init__(parent)
        self.is_favorite = is_favorite

    def paint(self, p: QPainter, option, index):
        if index.data(ROLE_GROUP):
            p.save()
            font = QFont(option.font)
            font.setPixelSize(11)
            font.setWeight(QFont.DemiBold)
            font.setLetterSpacing(QFont.AbsoluteSpacing, 0.6)
            p.setFont(font)
            p.setPen(QColor(theme.FAINT))
            r = QRectF(option.rect).adjusted(2, 6, -4, 0)
            p.drawText(r, Qt.AlignLeft | Qt.AlignVCenter, (index.data() or "").upper())
            p.restore()
            return
        path = index.data(ROLE_PATH)
        count = index.data(ROLE_COUNT)
        favorite = _is_folder(path) and self.is_favorite(path)
        hovered = bool(option.state & QStyle.State_MouseOver)
        star = _is_folder(path) and (favorite or hovered)
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        metrics = QFontMetrics(opt.font)
        reserve = (metrics.horizontalAdvance(str(count)) + 14 if count is not None
                   else STAR + 12 if star else 0)
        if reserve:
            room = opt.rect.width() - reserve - (opt.decorationSize.width() + 10)
            opt.text = metrics.elidedText(opt.text, Qt.ElideRight, max(room, 20))
        style = opt.widget.style() if opt.widget is not None else QApplication.style()
        style.drawControl(QStyle.CE_ItemViewItem, opt, p, opt.widget)
        row = QRectF(option.rect)
        if count is not None:
            p.save()
            p.setPen(QColor(theme.FAINT))
            p.drawText(row.adjusted(0, 0, -8, 0), Qt.AlignRight | Qt.AlignVCenter, str(count))
            p.restore()
        elif star:
            p.save()
            p.setRenderHint(QPainter.Antialiasing)
            color = QColor(theme.TEXT if favorite else theme.FAINT)
            theme.draw_icon(p, "star-filled" if favorite else "star", _star_rect(row), color)
            p.restore()


DRAG_THUMB = QSize(96, 60)
MIN_THUMB = 72  # the smallest grid thumbnail
CELL_PAD = 12  # a grid cell is this much wider than its thumbnail
GRID_COLUMNS = 2  # the library first opens wide enough for two columns in each pane
FILES_CHROME = 30  # a pane's margins, scroll bar and slack, before it's laid out
# Qt's grid starts a new row a few pixels before the cells reach the edge.
GRID_SLACK = 4
DRAG_OFFSET = QPoint(-18, -14)  # the drag's picture sits below right of the pointer


def drag_picture(pixmap: QPixmap | None, count: int, dpr: float = 1.0) -> QPixmap:
    """A small picture of what is dragged (its thumbnail; a count for several),
    drawn beside the pointer, so the folder under it stays in view."""
    w, h = DRAG_THUMB.width(), DRAG_THUMB.height()
    out = QPixmap(round((w + 12) * dpr), round((h + 12) * dpr))
    out.setDevicePixelRatio(dpr)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    p.setOpacity(0.9)
    box = QRectF(2, 2, w, h)
    path = QPainterPath()
    path.addRoundedRect(box, 5, 5)
    p.fillPath(path, QColor(42, 42, 44))
    if pixmap is not None and not pixmap.isNull():
        src = QRectF(pixmap.rect())
        scale = max(w / src.width(), h / src.height())
        cut = QRectF(0, 0, w / scale, h / scale)
        cut.moveCenter(src.center())
        p.save()
        p.setClipPath(path)
        p.drawPixmap(box, pixmap, cut)
        p.restore()
    p.setPen(QPen(QColor(255, 255, 255, 120), 1))
    p.setBrush(Qt.NoBrush)
    p.drawPath(path)
    if count > 1:
        p.setOpacity(1.0)
        font = QFont()
        font.setPixelSize(11)
        font.setBold(True)
        p.setFont(font)
        text = str(count)
        bw = max(20, QFontMetrics(font).horizontalAdvance(text) + 10)
        badge = QRectF(box.right() - bw + 6, box.top() - 2, bw, 18)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(theme.ACCENT))
        p.drawRoundedRect(badge, 9, 9)
        p.setPen(QColor("#fff"))
        p.drawText(badge, Qt.AlignCenter, text)
    p.end()
    return out


def move_cursor(dpr: float = 1.0) -> QPixmap:
    """The pointer while a drop would move the files: an arrow with a round badge
    holding the move icon (a folder with an arrow going in), not a copy's "+"."""
    size = 34
    out = QPixmap(round(size * dpr), round(size * dpr))
    out.setDevicePixelRatio(dpr)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing)
    arrow = QPainterPath(QPointF(1, 1))
    for x, y in ((1, 18), (5.5, 14), (8.5, 21), (11.5, 19.8), (8.6, 13), (14, 13)):
        arrow.lineTo(x, y)
    arrow.closeSubpath()
    p.setPen(QPen(QColor("#000"), 1.2))
    p.setBrush(QColor("#fff"))
    p.drawPath(arrow)
    badge = QRectF(13, 13, 20, 20)
    p.setPen(QPen(QColor("#fff"), 1.5))
    p.setBrush(QColor(theme.ACCENT))
    p.drawEllipse(badge)
    theme.icon("move", "#ffffff").paint(p, badge.adjusted(4, 4, -4, -4).toRect())
    p.end()
    return out


def paint_drop_target(p: QPainter, rect: QRectF, label: str):
    """The folder a drop would land in: filled and outlined in the accent colour,
    with what will happen ("Move here", "Copy here")."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    accent = QColor(theme.ACCENT)
    fill = QColor(accent)
    fill.setAlpha(70)
    p.setPen(QPen(accent, 2))
    p.setBrush(fill)
    r = rect.adjusted(2, 2, -2, -2)
    p.drawRoundedRect(r, 6, 6)
    if label:
        font = QFont(p.font())
        font.setPixelSize(11)
        font.setBold(True)
        p.setFont(font)
        tw = QFontMetrics(font).horizontalAdvance(label) + 14
        if r.height() >= 40:  # a grid cell: a pill in the middle
            pill = QRectF(r.center().x() - tw / 2, r.center().y() - 10, tw, 20)
        else:  # a row: at its right end
            pill = QRectF(r.right() - tw - 4, r.center().y() - 9, tw, 18)
        p.setPen(Qt.NoPen)
        p.setBrush(accent)
        p.drawRoundedRect(pill, pill.height() / 2, pill.height() / 2)
        p.setPen(QColor("#fff"))
        p.drawText(pill, Qt.AlignCenter, label)
    p.restore()


def _accept_drop(event, moves: bool = False):
    """Accept a drop of files the app moves (or copies) itself. A drag from this app
    is told which (``moves``), so the pointer shows a move or a copy. A drag from
    another program is always told "copied", so it never deletes the files too
    (Explorer would after a "move", and the app has moved them already)."""
    possible = event.possibleActions()
    if moves and event.source() is not None and possible & Qt.MoveAction:
        event.setDropAction(Qt.MoveAction)
        event.accept()
    elif possible & Qt.CopyAction:
        event.setDropAction(Qt.CopyAction)
        event.accept()
    else:
        event.acceptProposedAction()


def _drop_label(event, folder: str) -> str:
    paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
    return "Copy here" if drop_copies(paths, folder) else "Move here"


class _Elided(QLabel):
    """A title that ends in "…" when the pane is narrow (it can shrink to nothing)."""

    def __init__(self, text="", **kwargs):
        super().__init__(text, **kwargs)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())

    def paintEvent(self, event):
        p = QPainter(self)
        p.setPen(self.palette().color(self.foregroundRole()))
        p.setFont(self.font())
        text = self.fontMetrics().elidedText(self.text(), Qt.ElideMiddle, self.width())
        p.drawText(self.rect(), Qt.AlignVCenter | Qt.AlignLeft, text)
        p.end()


BAND_EDGE = 28  # px from the top or bottom where a selection box scrolls the list


def _runs(rows):
    """Sorted rows as (first, last) runs of neighbours."""
    out = []
    for r in rows:
        if out and r == out[-1][1] + 1:
            out[-1][1] = r
        else:
            out.append([r, r])
    return out


class _FileDrag:
    """For the library's file views (grid and list): a small drag picture beside
    the pointer, and the folder a drop would land in highlighted.

    Drag select (as in Explorer): a drag that starts on empty space (after the
    last file, or in the List view on a column right of Name) draws a selection
    box and selects the files it touches, scrolling near the top or bottom. With
    Ctrl or Shift held the files already selected stay selected. Dragging a
    thumbnail or a name still drags the files."""

    def _init_drag(self):
        self.drop_target: tuple[int, str] | None = None  # (row, label)
        self._band: dict | None = None  # the selection box being drawn
        self._band_scroll = QTimer(self, interval=30)
        self._band_scroll.timeout.connect(self._band_autoscroll)

    # --- drag select ---

    def _offset(self) -> QPoint:
        return QPoint(self.horizontalOffset(), self.verticalOffset())

    def starts_band(self, pos: QPoint) -> bool:
        """Whether a drag from ``pos`` (viewport) draws a selection box."""
        index = self.indexAt(pos)
        return not index.isValid() or (isinstance(self, QTableView) and index.column() != 0)

    def band_rect(self) -> QRect | None:
        """The selection box in viewport coordinates, while one is drawn."""
        b = self._band
        if b is None or not b["on"]:
            return None
        return QRect(b["from"] - self._offset(), b["at"]).normalized()

    def rows_in(self, rect: QRect) -> list[int]:
        """The rows whose cells (grid) or lines (list) ``rect`` touches."""
        model = self.model()
        n = model.rowCount() if model is not None else 0
        if not n or rect.isNull():
            return []
        if isinstance(self, QTableView):
            h = max(1, self.verticalHeader().defaultSectionSize())
            top = rect.top() + self.verticalOffset()
            bottom = rect.bottom() + self.verticalOffset()
            if bottom < 0:
                return []
            return list(range(max(0, top // h), min(n - 1, bottom // h) + 1))
        first = self.visualRect(model.index(0, 0))
        cols = 1
        while cols < n and self.visualRect(model.index(cols, 0)).top() == first.top():
            cols += 1
        w = (self.visualRect(model.index(1, 0)).left() - first.left() if cols > 1
             else self.gridSize().width() or first.width())
        h = (self.visualRect(model.index(cols, 0)).top() - first.top() if n > cols
             else self.gridSize().height() or first.height())
        w, h = max(1, w), max(1, h)
        c0 = (rect.left() - first.left()) // w
        c1 = (rect.right() - first.left()) // w
        r0 = (rect.top() - first.top()) // h
        r1 = (rect.bottom() - first.top()) // h
        if c1 < 0 or c0 >= cols or r1 < 0:
            return []
        c0, c1, r0 = max(0, c0), min(cols - 1, c1), max(0, r0)
        r1 = min(r1, (n - 1) // cols)
        return [r * cols + c for r in range(r0, r1 + 1) for c in range(c0, c1 + 1)
                if r * cols + c < n]

    def _band_select(self):
        b = self._band
        rows = self.rows_in(self.band_rect())
        if rows != b["rows"]:
            b["rows"] = rows
            model = self.model()
            last = model.columnCount() - 1
            sel = QItemSelection(b["base"])
            for first, end in _runs(rows):
                sel.select(model.index(first, 0), model.index(end, last))
            self.selectionModel().select(sel, QItemSelectionModel.ClearAndSelect)
        self.viewport().update()

    def _band_autoscroll(self):
        b = self._band
        if b is None or not b["on"]:
            self._band_scroll.stop()
            return
        y, h = b["at"].y(), self.viewport().height()
        over = y - (h - BAND_EDGE) if y > h - BAND_EDGE else y - BAND_EDGE if y < BAND_EDGE else 0
        if over:
            bar = self.verticalScrollBar()
            step = max(-80, min(80, over // 2 or (1 if over > 0 else -1)))
            before = bar.value()
            bar.setValue(before + step)
            if bar.value() != before:
                self._band_select()

    def mousePressEvent(self, event):
        pos = event.position().toPoint()
        band = event.button() == Qt.LeftButton and self.starts_band(pos)
        self._band = None
        super().mousePressEvent(event)
        if band:
            keep = event.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier)
            base = QItemSelection(self.selectionModel().selection()) if keep \
                else QItemSelection()
            self._band = {"from": pos + self._offset(), "at": pos, "base": base,
                          "rows": None, "on": False}

    def mouseMoveEvent(self, event):
        b = self._band
        if b is not None and not event.buttons() & Qt.LeftButton:
            self._band = None  # (the release went elsewhere)
            self._band_scroll.stop()
            self.viewport().update()
            b = None
        if b is None:
            super().mouseMoveEvent(event)
            return
        pos = event.position().toPoint()
        b["at"] = pos
        if not b["on"]:
            if (pos + self._offset() - b["from"]).manhattanLength() \
                    < QApplication.startDragDistance():
                return
            b["on"] = True
            self.setState(QAbstractItemView.NoState)  # (no file drag from here)
        self._band_select()
        if not self._band_scroll.isActive():
            self._band_scroll.start()

    def mouseReleaseEvent(self, event):
        b, self._band = self._band, None
        self._band_scroll.stop()
        if b is not None and b["on"]:
            self.setState(QAbstractItemView.NoState)
            self.viewport().update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def startDrag(self, actions):
        model = self.model()
        rows = sorted({i.row() for i in self.selectionModel().selectedIndexes()})
        if not rows:
            return
        items = [model.item(r) for r in rows]
        data = model.mimeData([model.index(r, 0) for r in rows])
        drag = QDrag(self)
        drag.setMimeData(data)
        first = next((i for i in items if i is not None and i.kind != FOLDER), None)
        drag.setPixmap(drag_picture(model.thumbnail(first) if first is not None else None,
                                    len(rows), self.devicePixelRatioF()))
        drag.setHotSpot(DRAG_OFFSET)
        # Over a folder the files will move to: the move pointer, not the copy "+".
        drag.setDragCursor(move_cursor(self.devicePixelRatioF()), Qt.MoveAction)
        with dropwork.dragging(f"library drag of {len(rows)}"):  # drops wait for it to end
            result = drag.exec(actions, self.defaultDropAction())
        log.info("library drag: %s", getattr(result, "name", result))
        self._set_drop_target(None)

    def _set_drop_target(self, target):
        if target != self.drop_target:
            self.drop_target = target
            self.setDropIndicatorShown(target is None)  # the highlight says it instead
            self.viewport().update()

    def _folder_under(self, event) -> tuple[int, str, list[str]] | None:
        """Files over a folder's cell: (row, folder, the files that can go in it).
        Handled here, not by Qt's item-view drops: those refused the cell's edges and,
        for a drag from this same grid, could take it for moving icons around, so a
        drop on a folder sometimes did nothing."""
        if not event.mimeData().hasUrls():
            return None
        index = self.indexAt(event.position().toPoint())
        item = self.model().item(index.row()) if index.isValid() else None
        if item is None or item.kind != FOLDER:
            return None
        paths = self.model()._files_for(event.mimeData(), item.path)
        return (index.row(), item.path, paths) if paths else None

    def dragEnterEvent(self, event):
        super().dragEnterEvent(event)
        if not event.isAccepted() and event.mimeData().hasUrls():
            event.acceptProposedAction()  # (the moves say where a drop can land)

    def dragMoveEvent(self, event):
        folder = self._folder_under(event)
        if folder is not None:
            row, path, _ = folder
            label = _drop_label(event, path)
            _accept_drop(event, moves=label == "Move here")
            self._set_drop_target((row, label))
            return
        super().dragMoveEvent(event)
        self._set_drop_target(None)
        model = self.model()
        if (event.isAccepted() and model.drop_folder and not model.accepts_drops
                and event.mimeData().hasUrls()):
            # Files from the other pane, into the folder this one shows.
            paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
            _accept_drop(event, moves=not drop_copies(paths, model.drop_folder))

    def dragLeaveEvent(self, event):
        super().dragLeaveEvent(event)
        self._set_drop_target(None)

    def dropEvent(self, event):
        folder = self._folder_under(event)
        self._set_drop_target(None)
        if folder is None:
            super().dropEvent(event)
            return
        _, path, paths = folder
        log.info("drop on a folder in the file list: %d file(s)", len(paths))
        copy = drop_copies(paths, path)
        _accept_drop(event, moves=not copy)
        self.stopAutoScroll()
        self.setState(QAbstractItemView.NoState)  # (what Qt's own drop would do)
        self.model().move_to_folder.emit(paths, path, copy)

    def paintEvent(self, event):
        super().paintEvent(event)
        band = self.band_rect()
        if band is not None:
            p = QPainter(self.viewport())
            accent = QColor(theme.ACCENT)
            fill = QColor(accent)
            fill.setAlpha(40)
            p.setPen(QPen(accent, 1))
            p.setBrush(fill)
            p.drawRect(QRectF(band).adjusted(0.5, 0.5, -0.5, -0.5))
            p.end()
        if self.drop_target is None:
            return
        row, label = self.drop_target
        rect = self.visualRect(self.model().index(row, 0))
        if isinstance(self, QTableView):  # the whole row
            last = self.model().index(row, self.model().columnCount() - 1)
            rect = rect.united(self.visualRect(last))
        p = QPainter(self.viewport())
        paint_drop_target(p, QRectF(rect), label)
        p.end()


class _FileGrid(_FileDrag, QListView):
    def __init__(self):
        super().__init__()
        self._init_drag()


class _FileTable(_FileDrag, QTableView):
    def __init__(self):
        super().__init__()
        self._init_drag()


class _Tree(QTreeWidget):
    """The folder tree; files dropped on a playlist are added to it, on a tag get
    it. A click on a folder's star makes it a favourite (or not)."""

    files_dropped = Signal(str, list)  # location, paths
    star_clicked = Signal(str)  # a folder

    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)
        self.setDragEnabled(True)  # a folder dragged onto the wall adds its media
        self.setDragDropMode(QAbstractItemView.DragDrop)
        self.setDefaultDropAction(Qt.CopyAction)
        self.setDropIndicatorShown(False)  # the target is highlighted instead (paintEvent)
        self.setMouseTracking(True)
        self.setIndentation(14)
        self.setIconSize(QSize(16, 16))
        # Dragging files over a closed folder opens it after a moment, so you can
        # drop deeper down (Qt's own opening needs its drag handling, replaced here).
        self._open_timer = QTimer(self, singleShot=True, interval=TREE_OPEN_MS)
        self._open_timer.timeout.connect(self._open_hovered)
        self._open_item = None
        self._drag_opened: list = []  # folders opened by hovering a drag: closed after it

    def mimeTypes(self):
        return ["text/uri-list"]

    def mimeData(self, items):
        """Folders as file URLs, like a folder dragged from Explorer."""
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(i.data(0, ROLE_PATH)) for i in items
                      if _is_folder(i.data(0, ROLE_PATH))])
        return data

    def supportedDropActions(self):
        return Qt.CopyAction

    kept = staticmethod(lambda: ())  # keys of folders a drop never moves (Sidebar sets)

    def startDrag(self, actions):
        """A folder dragged out: onto the wall (its media are added), into another
        folder here or in the file list (it moves there; Ctrl: copied), or to
        another program. A drive, a library folder, a favorite or a usual
        folder (Desktop...) is only ever copied by such a drag."""
        item = self.currentItem()
        path = item.data(0, ROLE_PATH) if item is not None else None
        if not _is_folder(path):
            return
        drag = QDrag(self)
        drag.setMimeData(self.mimeData([item]))
        drag.setPixmap(drag_picture(None, 1, self.devicePixelRatioF()))
        drag.setHotSpot(DRAG_OFFSET)
        k = _key(path)
        fixed = (os.path.splitdrive(k)[1].strip("\\/") == "" or k in set(self.kept())
                 or k in _usual_keys())
        allowed = Qt.CopyAction if fixed else Qt.CopyAction | Qt.MoveAction
        if not fixed:
            drag.setDragCursor(move_cursor(self.devicePixelRatioF()), Qt.MoveAction)
        with dropwork.dragging("library folder drag"):  # (never Qt's own: it would
            drag.exec(allowed, Qt.CopyAction)            # remove the row after a move)
        self._end_drag()

    def star_at(self, pos) -> str | None:
        item = self.itemAt(pos)
        path = item.data(0, ROLE_PATH) if item is not None else None
        if _is_folder(path) and _star_rect(QRectF(self.visualItemRect(item))).adjusted(
                -4, -4, 4, 4).contains(QPointF(pos)):
            return path
        return None

    def mousePressEvent(self, event):
        path = self.star_at(event.position().toPoint())
        if path is not None and event.button() == Qt.LeftButton:
            self.star_clicked.emit(path)
            return
        if event.button() == Qt.RightButton:
            event.accept()  # only the menu: the row isn't selected, nothing opens
            return
        super().mousePressEvent(event)

    def _target(self, event):
        item = self.itemAt(event.position().toPoint())
        location = item.data(0, ROLE_PATH) if item is not None else None
        if not location:
            return None
        if _ref(location) is None:
            # A folder: dropped files and folders move into it (Ctrl: copy).
            if not os.path.isdir(location):
                return None
            paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
            return location if movable_into(paths, location, self.kept()) else None
        if location.startswith(PLAYLIST) and item.data(0, ROLE_KIND) != MANUAL:
            return None  # a smart playlist follows its rule
        return location

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        super().dragMoveEvent(event)  # scrolls near the top and bottom edges
        item = self.itemAt(event.position().toPoint())
        if item is not self._open_item:
            self._open_item = item
            if item is not None and not item.isExpanded() and (
                    item.childCount() or item.childIndicatorPolicy()
                    == QTreeWidgetItem.ShowIndicator):
                self._open_timer.start()
            else:
                self._open_timer.stop()
        target = self._target(event) if event.mimeData().hasUrls() else None
        if target:
            item = self.itemAt(event.position().toPoint())
            ref = _ref(target)
            label = (_drop_label(event, target) if ref is None
                     else "Add" if ref[0] == "playlist" else "Tag")
            _accept_drop(event, moves=label == "Move here")
            self._set_drop_item((item, label))
        else:
            event.ignore()
            self._set_drop_item(None)

    def _open_hovered(self):
        if self._open_item is not None and getattr(self, "drop_item", None) is not None:
            self._drag_opened.append(self._open_item)
            self._open_item.setExpanded(True)  # lists its subfolders (itemExpanded)

    def _end_drag(self):
        self._open_timer.stop()
        self._open_item = None
        # Folders the drag opened on its way close again: a move never leaves
        # Places opened up (folders you opened yourself stay as they were).
        opened, self._drag_opened = self._drag_opened, []
        for item in reversed(opened):
            try:
                item.setExpanded(False)
            except RuntimeError:  # (the tree was rebuilt meanwhile)
                pass
        self.stopAutoScroll()
        self._set_drop_item(None)

    def _set_drop_item(self, target):
        if target != getattr(self, "drop_item", None):
            self.drop_item = target
            self.viewport().update()

    def dragLeaveEvent(self, event):
        super().dragLeaveEvent(event)
        self._end_drag()

    def paintEvent(self, event):
        super().paintEvent(event)
        target = getattr(self, "drop_item", None)
        if target is not None:
            item, label = target
            p = QPainter(self.viewport())
            paint_drop_target(p, QRectF(self.visualItemRect(item)), label)
            p.end()

    def dropEvent(self, event):
        self._end_drag()
        location = self._target(event)
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if location and _ref(location) is None:  # a folder: files and folders move in
            paths = movable_into(paths, location, self.kept())
        else:  # a tag or playlist: media files
            paths = [p for p in paths if librarydb.is_media(p)]
        log.info("drop on the folder tree: %d item(s)%s", len(paths),
                 "" if location else ", no folder there")
        if location and paths:
            _accept_drop(event, moves=_ref(location) is None
                         and not drop_copies(paths, location))
            self.files_dropped.emit(location, paths)
        else:
            event.ignore()


def _walk_dirs(folder: str, limit: int) -> list[str]:
    found: list[str] = []
    pending = [folder]
    while pending and len(found) < limit:
        for sub in library.subfolders(pending.pop()):
            found.append(sub)
            pending.append(sub)
    return found[:max(0, limit)]


def _logged(fn):
    def run():
        try:
            fn()
        except Exception:  # noqa: BLE001 - a worker must not die silently
            log.exception("library worker failed")
    return run


def path_chain(folder: str) -> list[str]:
    """The folders from the drive down to ``folder`` (itself last)."""
    out, here = [], os.path.normpath(folder)
    while True:
        out.append(here)
        parent = os.path.dirname(here)
        if not parent or parent == here:
            return out[::-1]
        here = parent


def reveal_in_explorer(path: str):
    """Show the file selected in Explorer (Finder / file manager elsewhere)."""
    if sys.platform == "win32":
        subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", path])
    else:
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(path)))


# --- the sidebar ------------------------------------------------------------------------


class _SmoothWheel(QObject):
    """The mouse wheel scrolls a file view smoothly, a little at a time: each
    notch glides about two thirds of a row (so you can follow where you are),
    instead of jumping three whole rows. Touchpads (pixel deltas) move it
    directly; Ctrl/Shift/Alt+wheel are left to the view."""

    DURATION_MS = 160

    def __init__(self, view, row_height, parent=None):
        super().__init__(parent)
        self.view = view
        self.row_height = row_height  # () -> pixels in one row now
        self.target = None
        self._from, self._t0 = 0, 0.0
        # Timed by the clock, not by ticks: it lands on time even if ticks come late.
        self._timer = QTimer(self, interval=12)
        self._timer.timeout.connect(self._tick)

    def _tick(self):
        bar = self.view.verticalScrollBar()
        if self.target is None:
            self._timer.stop()
            return
        f = min(1.0, (time.monotonic() - self._t0) * 1000 / self.DURATION_MS)
        eased = 1 - (1 - f) ** 3  # out-cubic
        bar.setValue(round(self._from + (self.target - self._from) * eased))
        if f >= 1.0:
            self._timer.stop()
            self.target = None

    def step(self) -> int:
        """Pixels per notch: two thirds of a row, never more than a third of the view."""
        return max(12, min(round(self.row_height() * 2 / 3),
                           self.view.viewport().height() // 3))

    def eventFilter(self, obj, event):
        if event.type() != QEvent.Wheel or event.modifiers() != Qt.NoModifier:
            return False
        bar = self.view.verticalScrollBar()
        pixels, angle = event.pixelDelta().y(), event.angleDelta().y()
        if not angle and not pixels:
            return False  # sideways
        if pixels and not event.angleDelta().isNull() and abs(angle) % 120:
            self._timer.stop()  # a touchpad: follow the finger
            self.target = None
            bar.setValue(bar.value() - pixels)
            return True
        start = bar.value() if self.target is None else self.target
        self.target = max(bar.minimum(), min(bar.maximum(),
                                             start - round(angle / 120 * self.step())))
        self._from, self._t0 = bar.value(), time.monotonic()
        self._timer.start()
        return True


class _OnResize(QObject):
    def __init__(self, callback, parent=None):
        super().__init__(parent)
        self.callback = callback

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Resize:
            self.callback()
        return False


class _Keys(QObject):
    """List keys go to the file views, not to the window's shortcuts (which would
    change a tile's volume on Up/Down). In Browse mode the grid lets the playing
    keys through (arrows seek and change volume, PageUp/PageDown change file, Home
    restarts), so they act on the preview the same as on the wall."""

    BROWSE_KEYS = {Qt.Key_Up, Qt.Key_Down, Qt.Key_Left, Qt.Key_Right, Qt.Key_Home,
                   Qt.Key_PageUp, Qt.Key_PageDown}
    KEYS = {Qt.Key_Up, Qt.Key_Down, Qt.Key_Left, Qt.Key_Right, Qt.Key_Home, Qt.Key_End,
            Qt.Key_PageUp, Qt.Key_PageDown, Qt.Key_Return, Qt.Key_Enter,
            Qt.Key_Delete, Qt.Key_Backspace, Qt.Key_F2}  # Del here never closes a tile

    def eventFilter(self, obj, event):
        if (event.type() == QEvent.KeyPress and event.key() == Qt.Key_F2
                and not event.modifiers() and obj is not self.parent().tree):
            chosen = [i for i in self.parent().selected_items() if i.kind != FOLDER]
            if len(chosen) == 1 and not chosen[0].missing:
                self.parent().rename_requested.emit(chosen[0].path)
            return True
        if (event.type() == QEvent.KeyPress and event.key() in (Qt.Key_Delete, Qt.Key_Backspace)
                and not event.modifiers() and obj is not self.parent().tree):
            return self.parent().remove_selected_from_playlist()
        if (event.type() == QEvent.KeyPress and event.key() == Qt.Key_Delete
                and event.modifiers() & Qt.ShiftModifier):
            sidebar = self.parent()
            paths = sidebar.selected_paths()
            if sidebar.disk_delete and paths and obj is not sidebar.tree:
                sidebar.delete_requested.emit(paths)
            return True
        if event.type() == QEvent.ShortcutOverride:
            sidebar = self.parent()
            if (sidebar.browsing and obj is not sidebar.tree
                    and event.key() in self.BROWSE_KEYS):
                return False  # the window's shortcut runs
            if event.key() in self.KEYS and not (event.modifiers() & Qt.ControlModifier):
                event.accept()
                return True
            if event.matches(QKeySequence.SelectAll):
                event.accept()
                return True
        return False


class _PaneGrab(QObject):
    """Dragging a pane's "Library" title moves the pane (when there are two):
    let go near an edge of the library and it sits there. A click on it (no
    drag) opens the folder in Explorer (``Sidebar.open_in_explorer``)."""

    def __init__(self, sidebar):
        super().__init__(sidebar)
        self.sidebar = sidebar
        self.start = None
        self.dragging = False

    MOUSE = (QEvent.MouseButtonPress, QEvent.MouseMove, QEvent.MouseButtonRelease)

    def eventFilter(self, obj, event):
        t = event.type()
        if t not in self.MOUSE:
            return False  # (also while the window closes and a pane is already gone)
        host = self.sidebar.host
        if not shiboken6.isValid(host):
            return False
        split = (host.pane is not None and shiboken6.isValid(host.pane)
                 and not host.pane.isHidden())
        if t == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            self.start, self.dragging = event.globalPosition().toPoint(), False
            if split:
                obj.setCursor(Qt.ClosedHandCursor)
            return True
        if t == QEvent.MouseMove and self.start is not None:
            if not split:
                return True  # one pane: nothing to drag
            at = event.globalPosition().toPoint()
            if (at - self.start).manhattanLength() >= QApplication.startDragDistance():
                self.dragging = True
            if self.dragging:
                host.show_drop_zone(at)
            return True
        if t == QEvent.MouseButtonRelease and self.start is not None:
            if self.dragging:
                host.drop_pane(event.globalPosition().toPoint(), self.sidebar)
            elif obj.rect().contains(event.position().toPoint()):
                QTimer.singleShot(0, self.sidebar.open_in_explorer)  # once this click is over
            self.start, self.dragging = None, False
            obj.setCursor(Qt.OpenHandCursor if split else Qt.PointingHandCursor)
            return True
        return False


class _Buttons(QObject):
    """Mouse Back/Forward move between the folders shown; a middle click on a file
    or folder shows its facts in a small card."""

    def __init__(self, sidebar, views):
        super().__init__(sidebar)
        self.sidebar = sidebar
        self.views = {view.viewport(): view for view in views}

    def eventFilter(self, obj, event):
        if event.type() not in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick):
            return False
        button = event.button()
        if button == Qt.BackButton:
            self.sidebar.go_back()
            return True
        if button == Qt.ForwardButton:
            self.sidebar.go_forward()
            return True
        view = self.views.get(obj)
        if button == Qt.MiddleButton and view is not None:
            index = view.indexAt(event.position().toPoint())
            if index.isValid():
                self.sidebar.show_card(index.row(), event.globalPosition().toPoint())
            return True
        return False


class Sidebar(QWidget):
    add_requested = Signal(list)  # paths to add as tiles
    play_folder_requested = Signal(list)  # one tile, these files as its queue
    remove_from_wall_requested = Signal(str)  # the dot on a file that is in a tile
    delete_requested = Signal(list)  # send to the Recycle Bin (only if turned on)
    rename_requested = Signal(str)  # a file to rename (F2)
    wall_action = Signal(str, str)  # saved walls: (open | save | update | rename | delete, path)
    favorite_requested = Signal(list, bool)  # paths, on (the Favorite tag)
    cut_requested = Signal(str)  # open in LosslessCut
    lucky_requested = Signal(list, int)  # the dice: this pane's videos, how many to add
    similar_requested = Signal(str)  # visual search: videos sharing this one's frames
    new_folder_requested = Signal(str)  # make a folder in this one
    recent_folders = staticmethod(lambda: [])  # the app sets it: Move to's Recent folders
    other_folder_requested = Signal(list, bool)  # paths, copy: to a folder picked now
    send_requested = Signal(list, int, bool)  # paths, destination index, copy (plan 2.11)
    move_to_folder_requested = Signal(list, str, bool)  # files dropped on a folder
    manage_destinations_requested = Signal()
    destination_toggled = Signal(str)  # a folder: make it a destination, or stop
    current_changed = Signal(object)  # the FileItem now current (None: none), for Browse
    close_requested = Signal()  # the second pane's ✕
    width_wanted = Signal(int)  # the library would like this width (panes side by side)
    # Forwarded from the second pane, so the window hears both the same way.
    FORWARDED = ("add_requested", "play_folder_requested", "remove_from_wall_requested",
                 "delete_requested", "rename_requested", "send_requested",
                 "move_to_folder_requested", "favorite_requested", "cut_requested",
                 "other_folder_requested", "lucky_requested", "similar_requested",
                 "new_folder_requested",
                 "manage_destinations_requested", "destination_toggled", "current_changed")

    def __init__(self, config: Config, parent=None, service: ThumbService | None = None,
                 secondary=False):
        super().__init__(parent)
        self.secondary = secondary  # the second pane (opened with the split button)
        self.walls: list[tuple[str, str]] = []  # saved walls: (name, file)
        self.pane: Sidebar | None = None  # the second pane, once opened
        self.host = self  # the first pane, which arranges both (set on the second)
        self.active = self  # the pane Places drives: the one you used last
        if not secondary and QApplication.instance() is not None:
            QApplication.instance().focusChanged.connect(self._focus_moved)
        self._width_alone: int | None = None  # the library's width before panes sat side by side
        self.setObjectName("library")
        self.setAttribute(Qt.WA_StyledBackground)
        self.setStyleSheet(STYLE)
        self.cfg = config
        self.service = service or ThumbService(parent=self)
        self.model = FileListModel(self.service, self)
        self.model.folder_color = self.folder_color
        self.model.sort_requested.connect(self._header_sort)
        self.model.reorder_requested.connect(self._reorder)
        self.model.files_dropped.connect(self._files_into_playlist)
        self.model.move_to_folder.connect(self.move_to_folder_requested)
        self.model.protected = self.kept_folders
        self.lister = _Lister(self)
        self.lister.listed.connect(self._on_listed)
        self.lister.children.connect(self._on_children)
        self.lister.samples.connect(self.model.set_samples)
        self.model.samples_wanted.connect(self.lister.folder_samples)
        self.lister.watched.connect(self._on_watched)
        self.location: str | None = None  # a folder, THIS_PC, a playlist or tag, or None
        self.complete = True
        self.on_wall: set[str] = set()  # normcased paths shown in tiles
        self.disk_delete = False  # Settings: "Enable delete-from-disk commands"
        self.destinations: list[tuple[str, str, str]] = []  # (label, color, path), plan 2.11
        self.tagging = None  # R22: tags and playlists (set_tagging)
        # 2.14: (paths, global pos, open_full_menu) -> shows the radial menu
        self.ring_handler = None
        self.favorite_check = None  # paths -> all are favourites (the menu's label)
        self.browsing = False  # Browse mode (set_browse): the playing keys pass the grid
        self._kept_view = ("grid", 100)
        self.db = None
        self._tag_keys: set[str] | None = None
        self._pills: list[QToolButton] = []
        self._listing_gen = 0
        self._relisting = False
        self._scroll_kept: list[int] = []
        self._watcher = QFileSystemWatcher(self)
        self._watcher.directoryChanged.connect(self._on_dir_changed)
        self._relist = QTimer(self, singleShot=True, interval=RELIST_MS)  # changes come in bursts
        self._relist.timeout.connect(lambda: self._list(keep=True))
        # Thumbnails of files out of sight are made in the background too, a few
        # at a time and only while nothing on screen is waiting.
        self._prefetch = QTimer(self, interval=PREFETCH_MS)
        self._prefetch.timeout.connect(self._prefetch_step)
        self._save = QTimer(self, singleShot=True, interval=400)
        self._save.timeout.connect(self.cfg.save)
        self._keys = _Keys(self)
        self._build()
        # Places scrolled as it was left, once it has its rows and its size.
        self._initial_tree_scroll = None if secondary else (self.cfg.library_tree_scroll or None)
        if self._initial_tree_scroll is not None:
            self.tree.installEventFilter(_OnResize(self._restore_tree_scroll, self))
            done = lambda *_: setattr(self, "_initial_tree_scroll", None)  # noqa: E731
            QTimer.singleShot(RESTORE_FOR_MS, done)
            self.tree.verticalScrollBar().actionTriggered.connect(done)  # you scrolled it
        self._load_tree()
        self._apply_view()
        # (No file is chosen at start: in Browse that would open the last video.)
        target = self.cfg.library_folder
        if target and os.path.isdir(target):
            self.show_location(target)
        elif _ref(target) is None:
            self.show_location(THIS_PC)  # (a playlist or tag is shown once the database is set)
        if not secondary and self.cfg.library_split:
            self.set_split(True)
            self._restore_pane_sizes()
            if self.cfg.library_active_pane == 2 and self.pane is not None:
                self.set_active(self.pane)

    # --- layout ---

    def _build(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        # The panes, one above the other (the second opens with the split button).
        self.panes = QSplitter(Qt.Vertical)
        self.panes.setChildrenCollapsible(False)
        self.panes.setHandleWidth(3)
        self.panes.setStyleSheet(f"QSplitter::handle {{ background: {theme.BORDER}; }}")
        outer.addWidget(self.panes)
        # Where a dragged pane would go, shown while dragging (a child of the
        # Sidebar: a splitter would take any child as a pane).
        self.drop_zone = QFrame(self)
        self.drop_zone.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.drop_zone.setStyleSheet("background: rgba(76,141,255,0.22); "
                                     "border: 2px solid rgb(76,141,255); border-radius: 6px;")
        self.drop_zone.hide()
        # Two columns: the folder tree (full height) and the files.
        self.split = QSplitter(Qt.Horizontal)
        self.split.setChildrenCollapsible(False)
        self.split.setHandleWidth(1)
        self.panes.addWidget(self.split)

        self.tree_panel = QWidget(objectName="treepanel")
        self.tree_panel.setAttribute(Qt.WA_StyledBackground)
        self.tree_panel.setMinimumWidth(150)
        tree_col = QVBoxLayout(self.tree_panel)
        tree_col.setContentsMargins(8, 10, 4, 8)
        tree_col.setSpacing(6)
        tree_head = QHBoxLayout()
        tree_head.addWidget(QLabel("Places", objectName="title"))
        tree_head.addStretch(1)
        self.add_folder_button = _tool("Open folder…", "Add folder", icon="plus")
        self.add_folder_button.clicked.connect(self.ask_folder)
        tree_head.addWidget(self.add_folder_button)
        tree_col.addLayout(tree_head)

        files_panel = self.files_panel = QWidget()
        column = QVBoxLayout(files_panel)
        column.setContentsMargins(8, 6, 6, 6)
        column.setSpacing(4)

        # The top: Back and Up, then where this pane is (its folder, playlist or
        # tag), which is also the handle to drag the pane by when there are two.
        head = QHBoxLayout()
        head.setSpacing(2)
        self.back_button = _tool("Back", "Back (mouse Back button)", icon="chevron-left")
        self.back_button.clicked.connect(self.go_back)
        self.up_button = _tool("Up", "Up to the folder it is in", icon="chevron-up")
        self.up_button.clicked.connect(self.go_up)
        head.addWidget(self.back_button)
        head.addWidget(self.up_button)
        self.title = _Elided("Library", objectName="title")
        self.title.setCursor(Qt.PointingHandCursor)  # a click opens it in Explorer
        # A right-click: the folders it is in (path_menu).
        self.title.setContextMenuPolicy(Qt.CustomContextMenu)
        self.title.customContextMenuRequested.connect(lambda _pos: self.show_path_menu())
        self._grab = _PaneGrab(self)
        self.title.installEventFilter(self._grab)
        head.addSpacing(4)
        head.addWidget(self.title, 1)
        # A tag or playlist on show: ✕ beside its name goes back to the folder.
        self.close_view_button = _tool("✕", "Close: back to the folder you were in")
        self.close_view_button.setStyleSheet(
            "QToolButton { background: rgba(76,141,255,0.28); border-radius: 9px; "
            "padding: 1px 6px; }")
        self.close_view_button.clicked.connect(self.close_view)
        self.close_view_button.hide()
        head.addWidget(self.close_view_button)
        head.addSpacing(6)
        self.open_button = self.add_folder_button  # (in the tree column's header)
        self.view_buttons = QButtonGroup(self)
        self.grid_button = _tool("Grid", "Grid (Ctrl+Shift+G)", checkable=True,
                                 icon="grid")
        self.list_button = _tool("List", "List (Ctrl+Shift+L)", checkable=True, icon="list")
        for b, view in ((self.grid_button, "grid"), (self.list_button, "list")):
            self.view_buttons.addButton(b)
            b.clicked.connect(lambda _=False, v=view: self.set_view(v))
            head.addWidget(b)
        self.view_buttons.setExclusive(True)
        if self.secondary:
            self.split_button = _tool("Close this pane", "Close pane", icon="x")
            self.split_button.clicked.connect(self.close_requested)
        else:
            self.split_button = _tool("Second pane", "Second pane", checkable=True,
                                      icon="split")
            self.split_button.clicked.connect(self.set_split)
        head.addWidget(self.split_button)
        column.addLayout(head)

        self.tree = _Tree()
        self.tree.kept = self.kept_folders
        self.tree.files_dropped.connect(self._tree_drop)
        self.tree.star_clicked.connect(lambda path: self.set_pinned(
            path, path not in self.cfg.library_pinned))
        self.tree.setItemDelegate(_TreeDelegate(lambda path: path in self.cfg.library_pinned,
                                                self.tree))
        self.tree.setHeaderHidden(True)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._tree_menu)
        # Folders left open and headings left closed: kept through a rebuild and
        # between sessions (Config.library_tree_expanded / library_tree_closed).
        # (The second pane's Places start closed: only the first pane's are kept,
        # and opening them all twice made the start slow.)
        self._open_keys: set[tuple] = (set() if self.secondary else
                                       {tuple(k.split("\n")) for k in self.cfg.library_tree_expanded})
        # Folder rows by path (``_items_for`` without walking the tree), and each
        # folder's subfolders as last listed: a rebuild fills open folders from
        # these at once, and a listing that brings nothing new changes nothing.
        self._tree_index: dict[str, list] = {}
        self._children: dict[str, list] = {} if self.secondary else _load_places_cache()
        self._listed_at: dict[str, float] = {}  # when each folder's subfolders came
        self._asked: dict[str, float] = {}  # Places' listings on their way (since when)
        self._closed_groups: set[str] = set(self.cfg.library_tree_closed)
        self._reopen_scroll: int | None = None
        self._reopening: set[str] = set()  # reopened folders whose subfolders are coming
        self.tree.itemExpanded.connect(self._expanded)
        self.tree.itemCollapsed.connect(self._collapsed)
        self.tree.currentItemChanged.connect(self._tree_selected)
        self.tree.itemClicked.connect(self._tree_clicked)
        self.tree.itemActivated.connect(self._tree_clicked)  # Enter on a saved wall
        self.tree.installEventFilter(self._keys)
        tree_col.addWidget(self.tree, 1)
        self.split.addWidget(self.tree_panel)
        self.split.addWidget(files_panel)

        files_col = column
        # Row 1: search, and the tag filter beside it.
        find = QHBoxLayout()
        find.setSpacing(4)
        self._listed_with_subfolders = False  # how the folder was last listed
        self.search = QLineEdit(placeholderText="Search names", clearButtonEnabled=True)
        self.search.setToolTip('Finds names holding every word, in any order, in this '
                               'folder and its subfolders. Put words in "quotes" to find '
                               'them side by side.')
        # A big list filters once you pause, not on every key (small ones at once).
        self._search_wait = QTimer(self, singleShot=True, interval=SEARCH_WAIT_MS)
        self._search_wait.timeout.connect(self._filters_changed)
        self.search.textChanged.connect(self._search_typed)
        find.addWidget(self.search, 1)
        self.tag_button = _tool("Tags", "Show only files with these tags", icon="tag",
                                beside=True)
        self.tag_button.clicked.connect(self._tag_filter_menu)
        self.tag_button.hide()
        find.addWidget(self.tag_button)
        files_col.addLayout(find)

        # Row 2: what kind, then sort, its order and subfolders.
        kinds = QHBoxLayout()
        kinds.setSpacing(2)
        self.kind_buttons = QButtonGroup(self)
        self.kind_buttons.setExclusive(True)
        self._kind_button = {}
        for key, label in KIND_FILTERS.items():
            b = _tool(label, label if key != "all" else "",
                      checkable=True, icon=KIND_ICONS.get(key))
            b.clicked.connect(lambda _=False, k=key: self.set_kind(k))
            self.kind_buttons.addButton(b)
            self._kind_button[key] = b
            kinds.addWidget(b)
        kinds.addStretch(1)
        self.sort_box = QComboBox()
        self.sort_box.setToolTip("Sort by")
        self.sort_box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.sort_box.setMinimumContentsLength(8)
        self.sort_box.setMinimumWidth(96)  # never just its arrow in a narrow pane
        for key, label in SORT_FIELDS.items():
            self.sort_box.addItem(label, key)
        self.sort_box.activated.connect(lambda _i: self.set_sort(self.sort_box.currentData(),
                                                                 self.cfg.library_sort_desc))
        self.order_button = _tool("↑", "Ascending", icon="sort-up")
        self.order_button.clicked.connect(lambda: self.set_sort(self.cfg.library_sort,
                                                                not self.cfg.library_sort_desc))
        kinds.addWidget(self.sort_box)
        kinds.addWidget(self.order_button)
        self.subfolders = _tool("Include subfolders", "Include subfolders", checkable=True,
                                icon="layers")
        self.subfolders.toggled.connect(self.set_subfolders)
        kinds.addWidget(self.subfolders)
        files_col.addLayout(kinds)

        # The tag filter's pills: a row only while some are on (R22).
        self.tag_bar = QWidget()
        self.tag_row = QHBoxLayout(self.tag_bar)
        self.tag_row.setContentsMargins(0, 0, 0, 0)
        self.tag_row.setSpacing(4)
        self.tag_row.addStretch(1)
        self.tag_bar.hide()
        files_col.addWidget(self.tag_bar)

        # Thumbnail size, as columns: every step is one column more or fewer,
        # the cells always filling the pane (right: bigger, fewer columns).
        self.size_slider = QSlider(Qt.Horizontal, minimum=1, maximum=1, singleStep=1,
                                   pageStep=1)
        self.size_slider.setInvertedAppearance(True)
        self.size_slider.setInvertedControls(True)
        self.size_slider.setFixedWidth(80)
        self.size_slider.setToolTip("Thumbnail size")
        self.size_slider.valueChanged.connect(self.set_columns)

        self.stack = QStackedWidget()
        self.grid = _FileGrid()
        # List mode wrapped left to right looks like icon mode, but with uniform
        # sizes it lays out 5,000 items at once in a few ms; icon mode took ~1 s.
        self.grid.setViewMode(QListView.ListMode)
        self.grid.setFlow(QListView.LeftToRight)
        self.grid.setWrapping(True)
        self.grid.setResizeMode(QListView.Adjust)
        self.grid.setMovement(QListView.Static)
        self.grid.setUniformItemSizes(True)  # only visible items are measured and painted
        # One pass (fast with uniform sizes): a batched layout shrank the scroll
        # range for a moment on every refresh, so the list jumped back up.
        self.grid.setLayoutMode(QListView.SinglePass)
        self.grid.setSpacing(0)
        self.grid.setMouseTracking(True)
        self.delegate = ThumbDelegate(self.model, self.grid)
        self.grid.setItemDelegate(self.delegate)
        # Re-sorts and refreshes keep the place you scrolled to.
        self.model.layoutAboutToBeChanged.connect(self._keep_scroll)
        self.model.layoutChanged.connect(self._restore_scroll)
        # Scrolling on: the background thumbnails follow (they stop PREFETCH_AHEAD on).
        self.grid.verticalScrollBar().valueChanged.connect(lambda _v: self._prefetch.start())
        self.table = _FileTable()
        self.table.verticalScrollBar().valueChanged.connect(lambda _v: self._prefetch.start())
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(30)
        self.table.setShowGrid(False)
        self.table.setIconSize(LIST_ICON)
        self.table.setSortingEnabled(True)
        self.table.setWordWrap(False)
        header = self.table.horizontalHeader()
        header.setSectionsMovable(True)  # drag a heading to reorder the columns
        header.setFirstSectionMovable(False)  # the name (with the thumbnail) stays first
        header.setStretchLastSection(False)
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setContextMenuPolicy(Qt.CustomContextMenu)
        header.customContextMenuRequested.connect(self._columns_menu)
        header.sectionResized.connect(lambda *_: self._remember_columns())
        header.sectionMoved.connect(lambda *_: self._remember_order())
        for view in (self.grid, self.table):
            view.setModel(self.model)
            view.setSelectionMode(QAbstractItemView.ExtendedSelection)
            view.setSelectionBehavior(QAbstractItemView.SelectRows)
            view.setDragEnabled(True)
            view.setDragDropMode(QAbstractItemView.DragOnly)
            view.setDefaultDropAction(Qt.CopyAction)
            view.setContextMenuPolicy(Qt.CustomContextMenu)
            view.customContextMenuRequested.connect(self._file_menu)
            view.activated.connect(self._activated)
            view.installEventFilter(self._keys)
            self.stack.addWidget(view)
        # Pixel scrolling, smoothed (a notch: part of a row, not three rows).
        self._smooth = []
        for view, height in ((self.grid, lambda: self.grid.gridSize().height()),
                             (self.table, lambda: self.table.verticalHeader().defaultSectionSize())):
            view.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
            view.verticalScrollBar().setSingleStep(16)
            smooth = _SmoothWheel(view, height, self)
            view.viewport().installEventFilter(smooth)
            self._smooth.append(smooth)
        # One selection for both views: switching views keeps it.
        self.table.setSelectionModel(self.grid.selectionModel())
        self._resized = _OnResize(self._fit_cells, self)
        self.grid.viewport().installEventFilter(self._resized)
        self.grid.selectionModel().currentChanged.connect(self._current_changed)
        self.name_delegate = NameDelegate(self.model, self.table)
        self.table.setItemDelegateForColumn(0, self.name_delegate)
        for view, delegate in ((self.grid, self.delegate), (self.table, self.name_delegate)):
            view.viewport().installEventFilter(_DotClicks(self, view, delegate))
        self._back: list[str] = []  # folders shown before (mouse Back / Forward)
        self._forward: list[str] = []
        self._navigating = False
        self._buttons = _Buttons(self, (self.grid, self.table))
        for widget in (self, self.grid.viewport(), self.table.viewport(), self.tree.viewport()):
            widget.installEventFilter(self._buttons)
        self.table.setColumnWidth(0, 160)
        files_col.addWidget(self.stack, 1)

        actions = QHBoxLayout()
        self.add_all_button = _tool("Add all", "Add all", icon="plus")
        self.add_all_button.clicked.connect(self.add_all)
        self.play_button = _tool("Play folder in a tile", "Play folder in a tile",
                                 icon="playlist")
        self.play_button.clicked.connect(self.play_folder)
        self.dice_button = _tool("Feeling lucky", "Feeling lucky: add 1 to 4 random videos "
                                 "from here to the wall", icon="dice")
        self.dice_button.clicked.connect(self.dice_menu)
        # The bottom row: how many files, what to do with them, thumbnail size.
        self.status = QLabel()
        self.status.setStyleSheet(f"color: {theme.MUTED};")
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        actions.setSpacing(2)
        actions.addWidget(self.status, 1)
        actions.addWidget(self.dice_button)
        actions.addWidget(self.add_all_button)
        actions.addWidget(self.play_button)
        actions.addWidget(self.size_slider)
        files_col.addLayout(actions)

        self.split.setStretchFactor(0, 0)
        self.split.setStretchFactor(1, 1)
        self.split.setSizes([self.cfg.library_tree_width, 10_000])
        self.split.splitterMoved.connect(self._tree_resized)
        self.tree_panel.setVisible(self.cfg.library_tree_open)

        self.model.modelReset.connect(self._update_status)
        self.model.layoutChanged.connect(self._update_status)
        self.model.dataChanged.connect(lambda *_: self._status_timer.start())
        self._status_timer = QTimer(self, singleShot=True, interval=250)
        self._status_timer.timeout.connect(self._update_status)

    # --- settings and view ---

    def _apply_view(self):
        c = self.cfg
        self.grid_button.setChecked(c.library_view == "grid")
        self.list_button.setChecked(c.library_view == "list")
        self.stack.setCurrentWidget(self.grid if c.library_view == "grid" else self.table)
        self._kind_button[c.library_kind].setChecked(True)
        self.sort_box.setCurrentIndex(self.sort_box.findData(self._sort()[0]))
        self.order_button.setText("↓" if c.library_sort_desc else "↑")
        self.order_button.setIcon(theme.icon("sort-down" if c.library_sort_desc else "sort-up",
                                             theme.TEXT))
        self.order_button.setToolTip("Descending" if c.library_sort_desc else "Ascending")
        self._sync_sort_box()
        self.subfolders.blockSignals(True)
        self.subfolders.setChecked(c.library_subfolders)
        self.subfolders.blockSignals(False)
        # On, it must be plain to see: the files of every subfolder are mixed in.
        self.subfolders.setIcon(theme.icon("layers", theme.ACCENT if c.library_subfolders
                                           else theme.TEXT))
        self.subfolders.setToolTip("Showing files in subfolders too: click to show only "
                                   "this folder's" if c.library_subfolders
                                   else "Include subfolders: show their files here too")
        self.subfolders.setEnabled(_is_folder(self.location) and _ref(self.location) is None)
        if not self.secondary:
            self.split_button.setChecked(self.pane is not None and not self.pane.isHidden())
        self.size_slider.setVisible(c.library_view == "grid")
        ref = _ref(self.location)
        if ref is None:
            self.add_all_button.setText("Add all")
            self.play_button.setText("Play folder in a tile")
        else:
            what = "playlist" if ref[0] == "playlist" else "these"
            self.add_all_button.setText("Open playlist on the wall" if what == "playlist"
                                        else "Add all")
            self.play_button.setText(f"Play {what} in a tile")
        for b in (self.add_all_button, self.play_button):  # icons; the words in the tip
            b.setToolTip(b.text())
        self._fit_cells()
        hidden = set(c.library_hidden_columns)
        for n, name in enumerate(COLUMNS):
            self.table.setColumnHidden(n, name in hidden and name != "name")
        self._apply_order()
        for n, width in enumerate(c.library_column_widths[:len(COLUMNS)]):
            try:
                width = int(width)  # the settings file keeps them as text
            except (TypeError, ValueError):
                continue
            if width > 20:
                self.table.setColumnWidth(n, width)
        self.table.horizontalHeader().setSortIndicator(
            COLUMNS.index(self._sort()[0]) if self._sort()[0] in COLUMNS else -1,
            Qt.DescendingOrder if self._sort()[1] else Qt.AscendingOrder)
        self._configure_model()

    def _sort(self):
        """(field, descending) in effect: a manual playlist has its own sort (its
        order, unless you choose another)."""
        if self._manual_view():
            return self.cfg.library_playlist_sort, self.cfg.library_playlist_desc
        return self.cfg.library_sort, self.cfg.library_sort_desc

    def _manual_view(self) -> bool:
        info = self.view_playlist()
        return info is not None and info.kind == MANUAL

    def view_playlist(self):
        """The playlist shown in the file pane, if one is (kept until it changes)."""
        ref = _ref(self.location)
        if ref is None or ref[0] != "playlist" or self.db is None:
            return None
        cached = getattr(self, "_view_info", None)
        if cached is None or cached[0] != ref[1]:
            cached = self._view_info = (ref[1], self.db.playlist(ref[1]))
        return cached[1]

    def _sync_sort_box(self):
        at = self.sort_box.findData("playlist")
        if self._manual_view() and at < 0:
            self.sort_box.insertItem(0, "Playlist order", "playlist")
        elif not self._manual_view() and at >= 0:
            self.sort_box.removeItem(at)

    def _configure_model(self):
        field, desc = self._sort()
        manual = self._manual_view()
        self.model.accepts_drops = manual
        self.model.drop_folder = self.location if os.path.isdir(self.location or "") else None
        self.model.folders_in_order = self.location == THIS_PC  # Desktop… first, then drives
        # Dragging reorders only what you see in the playlist's own order, unfiltered.
        self.model.reorder_enabled = (manual and field == "playlist" and not desc
                                      and self.cfg.library_kind == "all"
                                      and not self.search.text().strip()
                                      and self._tag_keys is None)
        for view in (self.grid, self.table):
            # Drops land on folders (move the files there) or in a manual playlist.
            view.setDragDropMode(QAbstractItemView.DragDrop)
            view.setDropIndicatorShown(True)
        self.model.configure(field, desc, self.cfg.library_kind, self.search.text(), None,
                             self._tag_keys)

    def _changed(self):
        self._save.start()
        self._apply_view()

    def set_view(self, view: str):
        self.cfg.library_view = view
        self._changed()

    def set_kind(self, kind: str):
        self.cfg.library_kind = kind
        self._changed()

    def set_sort(self, field: str, descending: bool):
        if self._manual_view():
            self.cfg.library_playlist_sort, self.cfg.library_playlist_desc = field, descending
        elif field == "playlist":
            return
        else:
            self.cfg.library_sort, self.cfg.library_sort_desc = field, descending
        self._changed()

    def _header_sort(self, field: str, descending: bool):
        if field not in SORT_FIELDS:
            self._apply_view()  # (the Tags column doesn't sort): put the indicator back
            return
        self.set_sort(field, descending)

    def set_subfolders(self, on: bool):
        self.cfg.library_subfolders = on
        self._save.start()
        self._apply_view()  # the button's colour and tip
        self._list()

    def _fit_cells(self):
        """Thumbnail cells about the chosen size, stretched so the columns fill the
        pane's width: no empty strip before the scroll bar, at any width (each
        pane on its own)."""
        size = self.cfg.library_thumb
        avail = self._grid_room()
        columns = 0
        if avail > 0:
            columns = max(1, avail // (size + CELL_PAD))
            size = max(MIN_THUMB, avail // columns - CELL_PAD)
        if size != self.delegate.size or self.grid.gridSize() != self.delegate.cell_size():
            self.delegate.size = size
            self.grid.setGridSize(self.delegate.cell_size())
        if columns:  # the slider: one step per column count that fits
            most = max(1, avail // (MIN_THUMB + CELL_PAD))
            self.size_slider.blockSignals(True)
            self.size_slider.setRange(1, most)
            self.size_slider.setValue(min(columns, most))
            self.size_slider.blockSignals(False)
            self.size_slider.setEnabled(most > 1)

    def _grid_room(self) -> int:
        """The width the grid's cells can fill. Qt wraps a little early, and
        without a scroll bar it still keeps the scroll bar's room free."""
        room = self.grid.viewport().width() - GRID_SLACK
        if not self.grid.verticalScrollBar().isVisible():
            room -= self.grid.style().pixelMetric(QStyle.PM_ScrollBarExtent, None, self.grid)
        return room

    def set_columns(self, columns: int):
        """The size slider: thumbnails just big enough for ``columns`` across."""
        avail = self._grid_room()
        if avail > 0:
            self.set_thumb_size(max(MIN_THUMB, avail // max(1, columns) - CELL_PAD))

    def files_width(self, columns: int = GRID_COLUMNS) -> int:
        """The width the files side of this pane needs for ``columns`` thumbnails
        at its size (2 by default: the library's first width)."""
        chrome = FILES_CHROME
        vp = self.grid.viewport().width()
        if self.files_panel.width() > vp > 0 and self.grid.isVisible():
            chrome = self.files_panel.width() - self._grid_room()  # as laid out
        need = columns * (self.cfg.library_thumb + CELL_PAD) + chrome
        return max(need, self.files_panel.minimumSizeHint().width())

    def fit_width(self) -> int:
        """The library's width that shows two columns in each pane: the Places
        column, then each pane's files."""
        width = self.files_width()
        if self.tree_panel.isVisibleTo(self) or (self.cfg.library_tree_open and not self.isVisible()):
            width += self.cfg.library_tree_width + self.split.handleWidth()
        if self.pane is not None and not self.pane.isHidden():
            other = self.pane.files_width()
            if self.panes.orientation() == Qt.Horizontal:
                width += other + self.panes.handleWidth()
            else:
                width = max(width, other)
        return width

    def fit_panes(self):
        """Side by side: the second pane at its two columns, the first the rest."""
        if self.pane is None or self.pane.isHidden() or self.panes.orientation() != Qt.Horizontal:
            return
        self._pending_first = None
        second = min(self.pane.files_width(), self.panes.width() // 2)
        sizes = [0, 0]
        sizes[self.panes.indexOf(self.split)] = max(1, self.panes.width() - second)
        sizes[self.panes.indexOf(self.pane)] = max(1, second)
        self.panes.setSizes(sizes)

    def _current_changed(self, current, _previous=None):
        row = current.row() if current is not None and current.isValid() else -1
        self.current_changed.emit(self.model.rows[row] if 0 <= row < len(self.model.rows)
                                  else None)

    def current_item(self) -> FileItem | None:
        index = self.grid.selectionModel().currentIndex()
        row = index.row() if index.isValid() else -1
        return self.model.rows[row] if 0 <= row < len(self.model.rows) else None

    def step_current(self, step: int) -> bool:
        """Make the next (+1) or previous (-1) file in the list current (Browse's
        next/previous file); False at either end."""
        rows = len(self.model.rows)
        index = self.grid.selectionModel().currentIndex()
        row = (index.row() + step) if index.isValid() else (0 if step > 0 else rows - 1)
        if not 0 <= row < rows:
            return False
        target = self.model.index(row, 0)
        self.grid.selectionModel().setCurrentIndex(target, QItemSelectionModel.ClearAndSelect)
        self.grid.scrollTo(target)
        return True

    def set_browse(self, on: bool):
        """Browse mode (2.14). The library looks the same as on the Mosaic Wall
        (your view, thumbnail size and width, asked for 2026-12-14); only its keys
        differ (``_Keys.BROWSE_KEYS``)."""
        self.browsing = on
        if self.pane is not None:
            self.pane.set_browse(on)  # every pane alike

    def set_thumb_size(self, px: int):
        self.cfg.library_thumb = px
        self._changed()

    def _search_typed(self, _text=""):
        if len(self.model.items) > SEARCH_WAIT_ITEMS:
            self._search_wait.start()
        else:
            self._search_wait.stop()
            self._filters_changed()

    def _filters_changed(self, _text=""):
        self._configure_model()
        # Searching looks in the subfolders too: list again when that changes
        # (typing more of a search only filters what is already listed).
        if (self.location not in (None, THIS_PC) and _ref(self.location) is None
                and self._with_subfolders() != self._listed_with_subfolders):
            self._list(keep=True)

    def _with_subfolders(self) -> bool:
        """Folders are listed with their subfolders when the button is on, or
        while searching."""
        return self.cfg.library_subfolders or bool(self.search.text().strip())

    def _remember_columns(self):
        self.cfg.library_column_widths = [self.table.columnWidth(n) for n in range(len(COLUMNS))]
        self._save.start()

    def _apply_order(self):
        """Put the columns in the saved order (names; unknown ones are skipped,
        columns not named keep their place after the named ones)."""
        header = self.table.horizontalHeader()
        names = [n for n in self.cfg.library_column_order if n in COLUMNS and n != "name"]
        order = ["name"] + names + [n for n in DEFAULT_ORDER if n not in names and n != "name"]
        header.blockSignals(True)
        for visual, name in enumerate(order):
            logical = COLUMNS.index(name)
            if header.visualIndex(logical) != visual:
                header.moveSection(header.visualIndex(logical), visual)
        header.blockSignals(False)

    def column_order(self) -> list[str]:
        header = self.table.horizontalHeader()
        return [COLUMNS[header.logicalIndex(v)] for v in range(len(COLUMNS))]

    def _remember_order(self):
        order = self.column_order()
        if order[0] != "name":  # dropped in front of the name: put the name back first
            self.cfg.library_column_order = [n for n in order if n != "name"]
            self._apply_order()
        self.cfg.library_column_order = [n for n in self.column_order() if n != "name"]
        self._save.start()

    def _columns_menu(self, pos):
        menu = QMenu(self)
        hidden = set(self.cfg.library_hidden_columns)
        for name in COLUMNS[1:]:
            act = menu.addAction(COLUMN_TITLES[name])
            act.setCheckable(True)
            act.setChecked(name not in hidden)
            act.toggled.connect(lambda on, n=name: self._show_column(n, on))
        menu.addSeparator()
        menu.addAction("Reset column order", self._reset_order).setEnabled(
            bool(self.cfg.library_column_order))
        menu.exec(self.table.horizontalHeader().mapToGlobal(pos))

    def _reset_order(self):
        self.cfg.library_column_order = []
        self._apply_order()
        self._save.start()

    def _show_column(self, name: str, on: bool):
        hidden = [c for c in self.cfg.library_hidden_columns if c != name]
        if not on:
            hidden.append(name)
        self.cfg.library_hidden_columns = hidden
        self._changed()

    # --- the folder tree column ---

    def set_tree_open(self, on: bool):
        """Show or hide the tree column (View > Folder tree, Ctrl+Shift+B)."""
        if on == self.tree_panel.isVisible():
            return
        if not on:
            self._tree_resized()
            if self.tree.hasFocus():
                self.setFocus()
        self.tree_panel.setVisible(on)
        if on:
            self.split.setSizes([self.cfg.library_tree_width, 10_000])
        self.cfg.library_tree_open = on
        self._save.start()

    def _tree_resized(self, *_):
        if self.tree_panel.isVisible() and self.tree_panel.width() >= 150:
            self.cfg.library_tree_width = self.tree_panel.width()
            self._save.start()

    # --- folders ---

    def _roots(self) -> list[str]:
        return [r for r in self.cfg.library_roots if os.path.isdir(r)]

    def _group(self, title: str, tip: str = "", path: str | None = None) -> QTreeWidgetItem:
        """A heading, drawn as a small caption."""
        group = QTreeWidgetItem([title])
        group.setFlags(Qt.ItemIsEnabled)
        group.setData(0, ROLE_GROUP, True)
        if path:
            group.setData(0, ROLE_PATH, path)
        if tip:
            group.setToolTip(0, tip)
        self.tree.addTopLevelItem(group)
        return group

    def _open_group(self, group: QTreeWidgetItem):
        """Open a heading (once its rows are in) unless it was left closed."""
        group.setExpanded(self._group_key(group) not in self._closed_groups)

    @staticmethod
    def _group_key(group: QTreeWidgetItem) -> str:
        return group.data(0, ROLE_PATH) or group.text(0)

    @staticmethod
    def _hint(group: QTreeWidgetItem, text: str):
        hint = QTreeWidgetItem([text])
        hint.setFlags(Qt.NoItemFlags)
        hint.setForeground(0, QColor(theme.FAINT))
        group.addChild(hint)

    def _load_tree(self):
        self._reopen_scroll = (self.tree.verticalScrollBar().value()
                               if self._initial_tree_scroll is None else self._initial_tree_scroll)
        self._tree_index = {}  # (clear() deletes the rows)
        self.tree.clear()
        # Favourite folders first (☆ on any folder row, or right-click it).
        group = self._group("Favorites")
        if self.db is not None:  # files you favourited (the Favorite tag), then folders
            fav = self.db.favorite_id()
            count = next((t.count for t in self.db.tags() if t.id == fav), 0)
            item = QTreeWidgetItem(["Favorite files"])
            item.setIcon(0, theme.icon("star-filled", theme.ACCENT))
            item.setData(0, ROLE_COUNT, count)
            item.setData(0, ROLE_PATH, f"{TAG}{fav}")
            item.setToolTip(0, "Files you favourited (right-click a file: Favorite)")
            group.addChild(item)
        pinned = [p for p in self.cfg.library_pinned if os.path.isdir(p)]
        for path in pinned:
            group.addChild(self._folder_item(path))
        if not pinned:
            self._hint(group, "Star a folder to add it")
        self._open_group(group)
        self._walls_tree()
        if self.db is not None:
            self._db_tree()
        self._destinations_tree()
        group = self._group("Folders")
        for path in self._roots():
            group.addChild(self._folder_item(path, full_name=True))
        if not self._roots():
            self._hint(group, "Open a folder to start")
        self._open_group(group)
        self._this_pc()  # at the very bottom
        for item in self._items_for(self.location)[:1]:  # keep showing where we are
            self.tree.blockSignals(True)
            self.tree.setCurrentItem(item)
            self.tree.blockSignals(False)
        for i in range(self.tree.topLevelItemCount()):
            self._reopen(self.tree.topLevelItem(i))
        self.tree.verticalScrollBar().setValue(self._reopen_scroll)
        if not self._reopening:
            self._reopen_scroll = None

    def _restore_tree_scroll(self):
        """At start: Places' scroll position as it was left, once the rows reach
        that far (open folders list their subfolders a moment after start)."""
        want = self._initial_tree_scroll
        if want is None:
            return
        self.tree.verticalScrollBar().setValue(want)

    def remember_layout(self):
        """Closing: what the library looks like, for the next start (folders,
        views, sorts, what is open in Places and the pane layout are saved as
        they change): Places' scroll position, the panes' sizes, the pane in
        use and each pane's current file."""
        c = self.cfg
        two = self.pane is not None and not self.pane.isHidden()
        if self._initial_tree_scroll is None:  # (still restoring: keep the old one)
            c.library_tree_scroll = self.tree.verticalScrollBar().value()
        c.library_pane_sizes = [str(n) for n in self.panes.sizes()] if two else []
        _save_places_cache(self._children, {k[-1] for k in self._open_keys})
        c.library_active_pane = 2 if two and self.active is self.pane else 1
        if two:
            self.pane.cfg.sync()

    def _restore_pane_sizes(self):
        """At start, with two panes: the divider where it was left (sizes in
        proportion, once the library has its width)."""
        try:
            sizes = [int(n) for n in self.cfg.library_pane_sizes]
        except ValueError:
            return
        if len(sizes) != 2 or min(sizes) <= 0:
            return
        self._saved_pane_sizes = sizes

        def apply():
            if getattr(self, "_saved_pane_sizes", None) is None or self.panes.width() <= 1:
                return
            self._pending_first = None  # (the saved sizes win over the first pane's width)
            self.panes.setSizes(self._saved_pane_sizes)

        done = lambda *_: setattr(self, "_saved_pane_sizes", None)  # noqa: E731
        self.panes.installEventFilter(_OnResize(apply, self))
        QTimer.singleShot(RESTORE_FOR_MS, done)  # (the window settles its size meanwhile)
        self.panes.splitterMoved.connect(done)  # you moved the divider
        apply()

    @staticmethod
    def _key(item: QTreeWidgetItem) -> tuple:
        """Where a row sits: its path (or title) and its parents', so a folder open under
        Folders stays open there and not also under Favorites."""
        key = []
        while item is not None:
            key.append(item.data(0, ROLE_PATH) or item.text(0))
            item = item.parent()
        return tuple(reversed(key))

    def _reopen(self, item: QTreeWidgetItem):
        """Open again the folders under ``item`` that were open before the tree was rebuilt
        or the folder's subfolders were listed again (moving a file into one does both)."""
        for i in range(item.childCount()):
            child = item.child(i)
            if self._key(child) in self._open_keys:
                self._reopening.add(child.data(0, ROLE_PATH))
                child.setExpanded(True)  # lists its subfolders, which reopen in turn

    def set_walls(self, items: list[tuple[str, str]]):
        """The saved walls: (name, file)."""
        if list(items) != self.walls:
            self.walls = list(items)
            if not self.secondary:
                self._load_tree()

    def _walls_tree(self):
        """Saved walls: a click puts that wall back, layout and all."""
        group = self._group("Saved walls", path=GROUP + "walls",
                            tip="The wall as it was saved: its videos, their sizes and the "
                                "layout. Click one to bring it back.")
        for name, path in self.walls:
            item = QTreeWidgetItem([name])
            item.setIcon(0, theme.icon("grid"))
            item.setData(0, ROLE_PATH, WALL + path)
            item.setToolTip(0, f"Open “{name}” on the wall (it replaces what is there; "
                               "Ctrl+Z brings that back)")
            group.addChild(item)
        save = QTreeWidgetItem(["Save current wall…"])
        save.setIcon(0, theme.icon("plus"))
        save.setData(0, ROLE_PATH, SAVE_WALL)
        save.setForeground(0, QColor(theme.MUTED))
        save.setToolTip(0, "Keep the wall as it is now, by name")
        group.addChild(save)
        self._open_group(group)

    def _wall_menu(self, menu: QMenu, path: str):
        """Right-click in Saved walls: on a wall, open, update, rename, delete it."""
        if path.startswith(WALL):
            wall = path[len(WALL):]
            menu.addAction(theme.icon("grid", theme.MUTED), "Open",
                           lambda: self.wall_action.emit("open", wall))
            menu.addAction("Save the current wall here",
                           lambda: self.wall_action.emit("update", wall))
            menu.addAction("Rename…", lambda: self.wall_action.emit("rename", wall))
            menu.addSeparator()
            menu.addAction(theme.icon("trash", theme.DANGER), "Delete",
                           lambda: self.wall_action.emit("delete", wall))
            menu.addSeparator()
        menu.addAction(theme.icon("plus", theme.MUTED), "Save current wall…",
                       lambda: self.wall_action.emit("save", ""))

    def _tree_clicked(self, item, _column=0):
        """Saved walls act on every click (not only when the row changes)."""
        path = item.data(0, ROLE_PATH) if item is not None else None
        if not isinstance(path, str):
            return
        if path == SAVE_WALL:
            self.wall_action.emit("save", "")
        elif path.startswith(WALL):
            self.wall_action.emit("open", path[len(WALL):])
        else:
            return
        self.tree.blockSignals(True)
        self.tree.setCurrentItem(None)  # (a wall isn't a place: nothing stays selected)
        for marked in self._items_for(self.location)[:1]:
            self.tree.setCurrentItem(marked)
        self.tree.blockSignals(False)

    def _destinations_tree(self):
        """The folders Ctrl+1…9 move files to (plan 2.11), in their colours."""
        group = self._group("Destinations", path=GROUP + "destinations")
        for i, (label, color, path) in enumerate(self.destinations):
            item = self._folder_item(path)
            item.setText(0, label)
            item.setIcon(0, tagui.swatch(color, 10))
            item.setToolTip(0, path + (f"\nCtrl+{i + 1} moves the file here, Ctrl+Shift+{i + 1} "
                                       "copies it" if i < 9 else ""))
            group.addChild(item)
        if not self.destinations:
            self._hint(group, "Right-click a folder: Use as a destination")
        self._open_group(group)

    def _this_pc(self):
        """Your usual folders and every drive, to browse to any folder."""
        group = self._group("This PC", path=THIS_PC)
        group.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)  # click: all of them as folders
        for path in this_pc_folders():
            group.addChild(self._folder_item(path))
        self._open_group(group)

    def _db_tree(self):
        """Playlists and Tags, above the folders (R22)."""
        group = self._group("Playlists", path=GROUP + "playlists")
        for p in self.db.playlists():
            smart = p.kind == SMART
            item = QTreeWidgetItem([p.name])
            item.setIcon(0, theme.icon("smart" if smart else "playlist"))
            item.setData(0, ROLE_COUNT, p.count)
            item.setData(0, ROLE_PATH, f"{PLAYLIST}{p.id}")
            item.setData(0, ROLE_KIND, p.kind)
            if smart:
                item.setToolTip(0, p.rule)  # the rule isn't shown anywhere else
            group.addChild(item)
        if not group.childCount():
            self._hint(group, "Right-click a file: Add to playlist")
        self._open_group(group)
        group = self._group("Tags", path=GROUP + "tags")
        for t in self.db.tags():
            if librarydb.tag_key(t.name) == librarydb.tag_key(librarydb.FAVORITE):
                continue  # under Favorites
            item = QTreeWidgetItem([t.name])
            item.setIcon(0, tagui.swatch(t.color, 10))
            item.setData(0, ROLE_COUNT, t.count)
            item.setData(0, ROLE_PATH, f"{TAG}{t.id}")
            group.addChild(item)
        if not group.childCount():
            self._hint(group, "Press T on a file to tag it")
        self._open_group(group)

    def _folder_item(self, path: str, full_name=False) -> QTreeWidgetItem:
        name = os.path.basename(path.rstrip("\\/")) or path
        item = QTreeWidgetItem([name])
        drive = os.path.splitdrive(path.rstrip("\\/"))[1] == ""
        color = self.folder_color(path)
        item.setIcon(0, theme.icon("drive" if drive else "folder", color or theme.MUTED))
        item.setData(0, ROLE_PATH, path)
        item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)  # children load on expand
        self._tree_index.setdefault(path, []).append(item)
        return item

    def _collapsed(self, item: QTreeWidgetItem):
        if item.data(0, ROLE_GROUP):
            self._closed_groups.add(self._group_key(item))
        else:
            self._open_keys.discard(self._key(item))
        self._keep_tree_state()

    def _keep_tree_state(self):
        """Remember what is open and closed in Places for next time."""
        if self.secondary:
            return
        keys = sorted("\n".join(map(str, k)) for k in self._open_keys)[:TREE_KEPT]
        closed = sorted(self._closed_groups)
        if keys != self.cfg.library_tree_expanded or closed != self.cfg.library_tree_closed:
            self.cfg.library_tree_expanded, self.cfg.library_tree_closed = keys, closed
            self._save.start()

    def _expanded(self, item: QTreeWidgetItem):
        if item.data(0, ROLE_GROUP):
            self._closed_groups.discard(self._group_key(item))
            self._keep_tree_state()
            if item.data(0, ROLE_PATH) != THIS_PC:
                return
        else:
            key = self._key(item)
            if key not in self._open_keys:  # (reopening one left open changes nothing)
                self._open_keys.add(key)
                self._keep_tree_state()
        path = item.data(0, ROLE_PATH)
        if (not path or path.startswith("::")
                or item.data(0, Qt.UserRole + 2)):
            return
        item.setData(0, Qt.UserRole + 2, True)  # loaded (or loading)
        known = self._children.get(path)
        if known is not None:  # listed before: its subfolders show at once
            self._fill(item, known)
        now = time.monotonic()
        waiting = now - self._asked.get(path, -ASKED_S) < ASKED_S  # (one that never came: ask again)
        if not waiting and (known is None or now - self._listed_at.get(path, -FRESH_S) >= FRESH_S):
            self._asked[path] = now
            self.lister.subfolders(path)  # (and again, in case they changed)

    def _fill(self, item: QTreeWidgetItem, children):
        """A folder row's subfolder rows; those left open open again."""
        item.takeChildren()
        for path, *_times in children:
            item.addChild(self._folder_item(path))
        item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator if children
                                     else QTreeWidgetItem.DontShowIndicator)
        self._reopen(item)

    def _on_children(self, folder: str, children: list[str]):
        if folder == self.location:
            self.model.set_folders(children)
            self._sync_tag_text()  # (its subfolders' tags)
            self._select_wanted()  # (a new folder: its row comes with the folders)
        self._children[folder] = children
        self._listed_at[folder] = time.monotonic()
        self._asked.pop(folder, None)
        paths = [path for path, *_times in children]
        for item in self._items_for(folder):
            if item.childCount() == len(paths) and all(
                    item.child(i).data(0, ROLE_PATH) == p for i, p in enumerate(paths)):
                continue  # the same subfolders (filled from what was known): leave them
            self._fill(item, children)
        if folder in self._reopening:  # (the rows come back a folder at a time)
            self._reopening.discard(folder)
            if self._reopen_scroll is not None:
                self.tree.verticalScrollBar().setValue(self._reopen_scroll)
            if not self._reopening:
                self._reopen_scroll = None

    def _items_for(self, folder: str):
        """The rows showing ``folder`` (a folder can be in Favorites, Folders and
        This PC at once), in the order the tree was always searched: from the
        bottom heading up."""
        if _is_folder(folder):
            alive = []
            for item in self._tree_index.get(folder, ()):
                try:
                    if item.treeWidget() is self.tree:
                        alive.append(item)
                except RuntimeError:  # (deleted with its parent)
                    pass
            if alive:
                self._tree_index[folder] = alive
            else:
                self._tree_index.pop(folder, None)
            return sorted(alive, key=self._walk_order)
        found = []
        stack = [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]
        while stack:
            item = stack.pop()
            if item.data(0, ROLE_PATH) == folder:
                found.append(item)
            stack += [item.child(i) for i in range(item.childCount())]
        return found

    def _walk_order(self, item: QTreeWidgetItem) -> tuple:
        """Where a row comes in the tree's search (last heading first, a row before
        its children, the last child first)."""
        at = []
        while item is not None:
            parent = item.parent()
            at.append(-(parent.indexOfChild(item) if parent is not None
                        else self.tree.indexOfTopLevelItem(item)))
            item = parent
        return tuple(reversed(at))

    def _tree_selected(self, item, _previous=None):
        if item is None:
            return
        path = item.data(0, ROLE_PATH)
        if path and path.startswith(WALL):
            return  # (a click opens it: _tree_clicked)
        if path and not path.startswith(GROUP):
            if self.active is not self and self.pane is not None and self.pane.isVisible():
                self.active.show_location(path)  # the second pane is the current one
            else:
                self.show_location(path, from_tree=True)

    def show_location(self, path: str, from_tree=False):
        """Show a folder (or This PC, a playlist or a tag) in the file pane."""
        if path != self.location and self.location is not None and not self._navigating:
            self._back.append(self.location)
            del self._back[:-HISTORY]
            self._forward.clear()
        self.location = path
        self.cfg.library_folder = path
        self._save.start()
        host = self.host if self.secondary else self
        if not from_tree and host is not None and host.active is self:
            host._mark_in_tree(path)  # Places shows where the current pane is
        self._apply_view()
        self._sync_close_view()
        self._list()

    def _mark_in_tree(self, path: str):
        items = self._items_for(path)
        self.tree.blockSignals(True)
        if items:
            self.tree.setCurrentItem(items[0])
        else:  # a folder not in the tree: nothing there is "where we are"
            self.tree.setCurrentItem(None)
            self.tree.clearSelection()
        self.tree.blockSignals(False)

    # With two panes, Places drives the one you used last (the "current" pane).

    def _focus_moved(self, _old, new):
        if new is None or not shiboken6.isValid(self):
            return
        pane = self.pane if self.pane is not None and shiboken6.isValid(self.pane) else None
        if pane is not None and pane.isVisible() and pane.isAncestorOf(new):
            self.set_active(pane)
        elif self.isAncestorOf(new) and not self.tree_panel.isAncestorOf(new):
            self.set_active(self)

    def set_active(self, pane):
        """``pane`` (this one or the second) is the one Places opens folders in;
        its name is in the accent colour while there are two."""
        if pane is self.active:
            return
        self.active = pane
        self._show_active()
        self._mark_in_tree(pane.location or "")

    def _show_active(self):
        two = self.pane is not None and self.pane.isVisible()
        for p in (self, self.pane):
            if p is not None:
                p.title.setStyleSheet(f"color: {theme.ACCENT};" if two and p is self.active
                                      else "")

    def close_view(self):
        """Leave the tag or playlist on show: back to the last folder (or This PC)."""
        if _ref(self.location) is None:
            return
        back = next((p for p in reversed(self._back) if _ref(p) is None
                     and (p == THIS_PC or os.path.isdir(p))), THIS_PC)
        self.show_location(back)

    def _sync_close_view(self):
        """The top: where this pane is (its name; the path in the tooltip), the
        ✕ for a tag or playlist, and Back only when there is somewhere to go."""
        loc = self.location
        ref = _ref(loc) if self.db is not None else None
        name = ""
        if ref is not None and ref[0] == "tag":
            fav = librarydb.tag_key(librarydb.FAVORITE)
            name = next(("Favorite files" if librarydb.tag_key(t.name) == fav else t.name
                         for t in self.db.tags() if t.id == ref[1]), "")
        elif ref is not None:
            info = self.db.playlist(ref[1])
            name = info.name if info is not None else ""
        self.close_view_button.setVisible(bool(name))
        if not name:
            name = ("This PC" if loc == THIS_PC else "Library" if not loc
                    else os.path.basename(loc.rstrip("\\/")) or loc)
        self.title.setText(name)
        folder = bool(loc) and loc != THIS_PC and ref is None
        self.title.setToolTip(f"{os.path.normpath(loc)}\nClick: open in Explorer\n"
                              "Right-click: the folders it is in" if folder else "")
        self.back_button.setEnabled(bool(self._back))
        self.up_button.setEnabled(bool(loc) and loc != THIS_PC)

    def go_back(self):
        """The folder shown before this one (the mouse's Back button)."""
        self._step(self._back, self._forward)

    def go_forward(self):
        self._step(self._forward, self._back)

    def path_menu(self) -> QMenu | None:
        """The menu under the title of a folder: This PC, the drive and each
        folder down to this one (a click goes there; this one is checked), then
        Open in Explorer and Copy path. None when no folder is shown."""
        loc = self.location
        if not loc or loc == THIS_PC or _ref(loc) is not None:
            return None
        menu = QMenu(self)
        menu.addAction(theme.icon("drive", theme.MUTED), "This PC",
                       lambda: self.show_location(THIS_PC))
        chain = path_chain(loc)
        for depth, folder in enumerate(chain):
            name = os.path.basename(folder.rstrip("\\/")) or folder
            icon = "drive" if depth == 0 else "folder"
            act = menu.addAction(theme.icon(icon, theme.MUTED), "    " * depth + name,
                                 lambda f=folder: self.show_location(f))
            if folder == chain[-1]:
                act.setCheckable(True)
                act.setChecked(True)
        menu.addSeparator()
        menu.addAction("Open in Explorer", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(loc)))
        menu.addAction("Copy path", lambda: QApplication.clipboard().setText(os.path.normpath(loc)))
        return menu

    def open_in_explorer(self) -> bool:
        """A click on the title: the folder shown, opened in Explorer (nothing
        for This PC, a tag or a playlist). True if it was."""
        loc = self.location
        if not loc or loc == THIS_PC or _ref(loc) is not None or not os.path.isdir(loc):
            return False
        QDesktopServices.openUrl(QUrl.fromLocalFile(loc))
        return True

    def show_path_menu(self):
        """A right-click on the title: the folders this one is in, under the title."""
        menu = self.path_menu()
        if menu is not None:
            menu.exec(self.title.mapToGlobal(self.title.rect().bottomLeft()))
            menu.deleteLater()

    def go_up(self):
        """The folder this one is in; from a drive, a playlist or a tag: This PC."""
        loc = self.location
        if not loc or loc == THIS_PC or _ref(loc) is not None:
            self.show_location(THIS_PC)
            return
        parent = os.path.dirname(os.path.normpath(loc))
        self.show_location(parent if parent and parent != os.path.normpath(loc)
                           and os.path.isdir(parent) else THIS_PC)

    def _step(self, source: list, other: list):
        while source:
            path = source.pop()
            if path == THIS_PC or _ref(path) is not None or os.path.isdir(path):
                if self.location is not None:
                    other.append(self.location)
                self._navigating = True
                try:
                    self.show_location(path)
                finally:
                    self._navigating = False
                return

    def show_card(self, row: int, at):
        """Middle click: a card with the file's (or folder's) facts."""
        item = self.model.item(row)
        if item is None:
            return
        if item.kind == FOLDER:
            rows = [("Type", "Folder"), ("Location", os.path.dirname(item.path.rstrip("\\/")))]
            try:
                rows.insert(1, ("Modified", details.date_text(os.stat(item.path).st_mtime)))
            except OSError:
                pass
        else:
            tags = self.db.tags_of(item.path) if self.db is not None else []
            rows = details.item_facts(item, tags)
        key = self.model.keys.get(item.path)
        pixmap = self.model._pixmaps.get(key) if key else None
        self._show_card(details.InfoCard(item.name, rows, pixmap, self), at)

    @staticmethod
    def _show_card(card, at):  # tests replace this (no real popups)
        card.popup(at)

    def _list(self, keep=False):
        """List the location again (``keep``: the same folder changed, keep the selection)."""
        self._relisting = keep and _ref(self.location) is None  # (playlists can reorder)
        if self.location is None:
            self.model.set_items([])
            return
        if not keep:
            self.model.forget_requests()
            self.grid.scrollToTop()
            self.table.scrollToTop()
        ref = _ref(self.location)
        if ref is not None or self.location == THIS_PC:
            self.model.folders = []  # (a playlist or tag shows only its files)
        if ref is not None:
            if self.db is None:
                self.model.set_items([])
                return
            kind, ident = ref
            load = ((lambda: self.db.items(ident)) if kind == "playlist"
                    else (lambda: self.db.tag_items(ident)))
            self._keep_selection = self.selected_paths() if keep else []
            self.status.setText("Listing…")
            self._listing_gen = self.lister.list_items(load)
            return
        if self.location == THIS_PC:
            # No files: your usual folders and the drives, as folders.
            self._listing_gen = self.lister.list([], False)  # (drops stale listings)
            self.model.set_folders(this_pc_folders())
            return
        folders, recursive = [self.location], self._with_subfolders()
        self._listed_with_subfolders = recursive
        self._keep_selection = self.selected_paths() if keep else []
        self.status.setText("Listing…")
        if not keep:
            self.model.folders = []
        self._listing_gen = self.lister.list(folders, recursive)
        self.lister.subfolders(self.location, urgent=True)  # shown first in the grid

    def _prefetch_step(self):
        """Queue the next few off-screen thumbnails, going on from what's in view
        (then wrapping round); stops once every file has one."""
        m = self.model
        if not self.isVisible() or not m.rows:
            return
        if self.service.pending() > PREFETCH_BATCH // 2:
            return  # busy with what's on screen (or the last batch)
        view = self._view()
        start = max(0, view.indexAt(QPoint(4, 4)).row())
        n, queued = len(m.rows), 0
        for k in range(min(n, PREFETCH_AHEAD)):
            if m.prefetch(m.rows[(start + k) % n]):
                queued += 1
                if queued >= PREFETCH_BATCH:
                    return
        if not queued:
            self._prefetch.stop()  # all done near the view (until it scrolls or the list changes)

    def _keep_scroll(self, *_):
        self._scroll_kept = [v.verticalScrollBar().value() for v in (self.grid, self.table)]

    def _restore_scroll(self, *_):
        kept = self._scroll_kept
        self._scroll_kept = []
        for view, value in zip((self.grid, self.table), kept):
            view.verticalScrollBar().setValue(value)
            # the view lays out after this; put it back once it has, too
            QTimer.singleShot(0, lambda v=view, x=value: v.verticalScrollBar().setValue(
                min(x, v.verticalScrollBar().maximum())))

    def _on_listed(self, gen: int, items, complete: bool):
        if gen != self._listing_gen:
            return
        if not getattr(self, "_logged_first", False) and not self.secondary:
            self._logged_first = True
            from . import STARTED
            log.info("start: library listed (%d files) after %.0f ms", len(items),
                     (time.monotonic() - STARTED) * 1000)
        self.complete = complete
        if self._relisting and _same_files(self.model.items, items):
            # The folder was listed again and nothing that we show changed
            # (another program touched it): keep the rows, the thumbnails and
            # the place you scrolled to.
            self._relisting = False
            self._update_status()
            return
        self._relisting = False
        # Keeping the selection: as it is now, not as it was when the listing began.
        # After a move the folder is listed again; a file pressed meanwhile (to drag
        # it next) lost its selection to the old one, the file that had just left,
        # so nothing was selected and the drag carried nothing.
        keep = self.selected_paths() if getattr(self, "_keep_selection", None) else []
        self._keep_selection = []
        if _ref(self.location) is not None:  # a tag's (or smart playlist's) folders: as folders
            folders = [i for i in items if i.kind == FOLDER]
            if folders:
                items = [i for i in items if i.kind != FOLDER]
                self.model.set_folders([(f.path, f.modified, f.created) for f in folders])
        self.model.set_items(items)
        self._prefetch.start()
        self._sync_tag_text()
        if keep:
            self.select_paths(keep)
        self._select_wanted()
        self._update_status()

    def _select_wanted(self):
        """Select the row asked for (``_select_next``: a renamed file, the file after
        a deleted one, a new folder) once the list shows it."""
        wanted = getattr(self, "_select_next", None)
        if wanted and self.model.row_of_path(wanted) >= 0:
            self._select_next = None
            row = self.model.row_of_path(wanted)
            self.select_paths([wanted])
            self._view().setCurrentIndex(self.model.index(row, 0))  # (Browse previews it)

    def files_changed(self):
        """Files were moved, copied, put back or deleted: every pane lists its
        place again. Windows' change notices alone missed some drives (network
        and some external ones), leaving moved files showing where they were."""
        for p in (self, self.pane):
            if p is not None:
                p._relist.start(RELIST_MS)

    def _on_dir_changed(self, _folder: str):
        """Windows says a watched folder changed. A tree listed with its
        subfolders is listed again less often: a busy subfolder (a download,
        another program's files) re-read the whole tree every few moments."""
        if not self._relist.isActive():
            self._relist.start(RELIST_DEEP_MS if self._listed_with_subfolders else RELIST_MS)

    def _on_watched(self, gen: int, folders):
        if gen != self._listing_gen:
            return
        current = self._watcher.directories()
        if current:
            self._watcher.removePaths(current)
        if folders:
            self._watcher.addPaths(list(folders))

    def ask_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Add a folder to the library",
                                                  self.location if _is_folder(self.location)
                                                  else os.path.expanduser("~"))
        if folder:
            self.add_root(folder)

    def add_root(self, folder: str, show=True):
        folder = os.path.normpath(folder)
        if folder not in self.cfg.library_roots:
            self.cfg.library_roots = [*self.cfg.library_roots, folder]
            self._save.start()
            self._load_tree()
        if show:
            self.show_location(folder)

    def remove_root(self, folder: str):
        self.cfg.library_roots = [r for r in self.cfg.library_roots if r != folder]
        self._save.start()
        self._load_tree()

    def set_pinned(self, folder: str, on: bool):
        pinned = [p for p in self.cfg.library_pinned if p != folder]
        if on:
            pinned.append(folder)
        self.cfg.library_pinned = pinned
        self._save.start()
        self._load_tree()

    # --- files ---

    def _view(self) -> QAbstractItemView:
        return self.stack.currentWidget()

    def selected_paths(self) -> list[str]:
        rows = sorted({i.row() for i in self.grid.selectionModel().selectedIndexes()})
        return [self.model.rows[r].path for r in rows if r < len(self.model.rows)]

    def shown_paths(self) -> list[str]:
        """Files shown, in order (a missing playlist entry can't be played)."""
        return [i.path for i in self.model.rows if not i.missing and i.kind != FOLDER]

    def selected_items(self) -> list[FileItem]:
        rows = sorted({i.row() for i in self.grid.selectionModel().selectedIndexes()})
        return [self.model.rows[r] for r in rows if r < len(self.model.rows)]

    # --- tags and playlists (R22) ---

    # --- folder colors ---

    def folder_color(self, path: str) -> str | None:
        return self.cfg.folder_colors.get(_key(path)) if _is_folder(path) else None

    def _color_menu(self, menu: QMenu, folders: list[str]):
        """Color ▸ the palette, and No color (for these folders)."""
        sub = menu.addMenu(tagui.swatch(self.folder_color(folders[0]) or FOLDER_FRONT_BOTTOM.name()),
                           "Color")
        now = {self.folder_color(f) for f in folders}
        for label, color in FOLDER_COLORS:
            act = sub.addAction(tagui.swatch(color), label,
                                lambda c=color: self.set_folder_color(folders, c))
            act.setCheckable(True)
            act.setChecked(now == {color})
        sub.addSeparator()
        sub.addAction("No color", lambda: self.set_folder_color(folders, None)).setEnabled(
            now != {None})

    def set_folder_color(self, folders: list[str], color: str | None, undoable=True):
        """Color these folders (None: the usual yellow); Ctrl+Z puts it back."""
        keys = [_key(f) for f in folders if _is_folder(f)]
        before = {k: self.cfg.folder_colors.get(k) for k in keys}
        if all(v == color for v in before.values()):
            return

        def put(colors: dict):
            table = dict(self.cfg.folder_colors)
            for k, c in colors.items():
                if c:
                    table[k] = c
                else:
                    table.pop(k, None)
            self.owner().cfg.folder_colors = table
            self.owner()._folder_colors_changed()

        put({k: color for k in keys})
        tagging = getattr(self.owner(), "tagging", None)
        if undoable and tagging is not None:
            from .undo import Step
            n = len(keys)
            what = (f"“{os.path.basename(os.path.normpath(folders[0])) or folders[0]}”" if n == 1
                    else f"{n} folders")
            tagging.history.push(Step(f"Colored {what}" if color else f"Took the color off {what}",
                                      lambda: put(before), lambda: put({k: color for k in keys})))

    def owner(self) -> "Sidebar":
        """The first pane (the second pane's settings are its, but shared)."""
        return getattr(self, "host", None) or self

    def _folder_colors_changed(self):
        """Show the colors everywhere: Places' icons, the grids and lists."""
        self._save.start()
        for p in (self, getattr(self, "pane", None)):
            if p is None:
                continue
            for item in p._tree_index_items():
                path = item.data(0, ROLE_PATH)
                drive = os.path.splitdrive(path.rstrip("\\/"))[1] == ""
                if not item.data(0, ROLE_GROUP) and p._is_plain_folder_row(item):
                    item.setIcon(0, theme.icon("drive" if drive else "folder",
                                               p.folder_color(path) or theme.MUTED))
            p.grid.viewport().update()
            p.table.viewport().update()

    def _tree_index_items(self):
        for items in list(self._tree_index.values()):
            for item in items:
                try:
                    if item.treeWidget() is self.tree:
                        yield item
                except RuntimeError:
                    pass

    @staticmethod
    def _is_plain_folder_row(item) -> bool:
        """A folder row with the folder icon (destinations keep their swatch)."""
        parent = item.parent()
        return parent is None or parent.data(0, ROLE_PATH) != GROUP + "destinations"

    def set_tagging(self, tagging):
        """Turn on the Playlists and Tags sections (the window's ``tagui.Tagging``)."""
        self.tagging = tagging
        self.db = self.lister.db = tagging.db
        tagging.changed.connect(self.refresh_db)
        self.tag_button.show()
        self._refresh_tag_filter()
        self._load_tree()
        target = self.cfg.library_folder
        if _ref(target) is not None and self._ref_exists(_ref(target)):
            self.show_location(target)
        else:
            self._apply_view()

    def _ref_exists(self, ref) -> bool:
        kind, ident = ref
        if kind == "playlist":
            return self.db.playlist(ident) is not None
        return any(t.id == ident for t in self.db.tags())

    def refresh_db(self):
        """Tags or playlists changed: the tree, the filter and the files shown."""
        if self.db is None:
            return
        self._view_info = None
        known = {librarydb.tag_key(t.name) for t in self.db.tags()}
        kept = [n for n in self.cfg.library_tag_filter if librarydb.tag_key(n) in known]
        if kept != list(self.cfg.library_tag_filter):
            self.cfg.library_tag_filter = kept
            self._save.start()
        self._refresh_tag_filter()
        ref = _ref(self.location)
        if ref is not None and not self._ref_exists(ref):
            self.location = None  # deleted: show This PC instead
            self._load_tree()
            self.show_location(THIS_PC)
            return
        self._load_tree()
        self._apply_view()
        self._sync_close_view()  # a renamed tag or playlist: its new name
        if ref is not None:
            self._list(keep=True)
        else:
            self._sync_tag_text()

    def _sync_tag_text(self):
        """The Tags column (and a tagged folder's dots): for the files and folders shown."""
        if self.db is None:
            return
        paths = [i.path for i in self.model.items] + [f.path for f in self.model.folders]
        colors = {librarydb.tag_key(t.name): t.color for t in self.db.tags()}
        self.model.set_tag_text(self.db.tags_for(paths), colors)

    def _refresh_tag_filter(self):
        names = list(self.cfg.library_tag_filter) if self.db is not None else []
        self._tag_keys = self.db.paths_with_tags(names) if names else None
        for pill in self._pills:
            self.tag_row.removeWidget(pill)
            pill.deleteLater()
        self._pills = []
        for n, name in enumerate(names):
            pill = _tool(f"{name}  ✕", "")
            pill.setStyleSheet("QToolButton { background: rgba(76,141,255,0.28); "
                               "border-radius: 9px; padding: 1px 8px; }")
            pill.clicked.connect(lambda _=False, name=name: self.set_tag_filter(
                [x for x in self.cfg.library_tag_filter if x != name]))
            self.tag_row.insertWidget(n, pill)
            self._pills.append(pill)
        self.tag_bar.setVisible(bool(self._pills))

    def set_tag_filter(self, names: list[str]):
        """Show only files that have every one of these tags (with the type
        filter and search)."""
        self.cfg.library_tag_filter = list(dict.fromkeys(names))
        self._save.start()
        self._refresh_tag_filter()
        self._configure_model()

    def _tag_filter_menu(self):
        menu = QMenu(self)
        chosen = {librarydb.tag_key(n) for n in self.cfg.library_tag_filter}
        tags = self.db.tags() if self.db is not None else []
        for t in tags:
            act = menu.addAction(tagui.swatch(t.color), f"{t.name}  ({t.count})")
            act.setCheckable(True)
            act.setChecked(librarydb.tag_key(t.name) in chosen)
            act.toggled.connect(lambda on, name=t.name: self.set_tag_filter(
                [*self.cfg.library_tag_filter, name] if on
                else [x for x in self.cfg.library_tag_filter
                      if librarydb.tag_key(x) != librarydb.tag_key(name)]))
        if not tags:
            menu.addAction("No tags yet: press T on a file").setEnabled(False)
        elif chosen:
            menu.addSeparator()
            menu.addAction("Show all files", lambda: self.set_tag_filter([]))
        menu.exec(self.tag_button.mapToGlobal(self.tag_button.rect().bottomLeft()))

    def kept_folders(self) -> list[str]:
        """Keys of the folders a drop never moves: the library folders and favorites."""
        return [_key(p) for p in self.cfg.library_roots + self.cfg.library_pinned if p]

    def let_go_of(self, folders: list[str]):
        """Before folders move: stop watching them and what is in them (Windows
        won't move a folder that is watched). The next listing watches again."""
        keys = [_key(f) for f in folders]
        for pane in (self, self.pane):
            if pane is None or not shiboken6.isValid(pane):
                continue
            gone = [d for d in pane._watcher.directories()
                    if any(_inside_key(_key(d), k) for k in keys)]
            if gone:
                pane._watcher.removePaths(gone)

    def follow_moved(self, moved: dict):
        """Folders moved (``moved``: key of the old place -> the new path): a pane
        showing one (or a folder in it) shows it at its new place, and Places
        lists the old and new parent folders again."""
        for pane in (self, self.pane):
            if pane is not None:
                pane._children.clear()  # (subfolders as known: some are gone or renamed)
                pane._listed_at.clear()
        for pane in (self, self.pane):
            if pane is None or not shiboken6.isValid(pane):
                continue
            loc = pane.location
            if not loc or _ref(loc) is not None or loc == THIS_PC:
                continue
            k = _key(loc)
            for old, new in moved.items():
                if _inside_key(k, old):
                    rest = os.path.abspath(loc)[len(old.rstrip("\\/")) + 1:]
                    pane.show_location(os.path.join(new, rest) if rest else new)
                    break
        # Folders left open in Places stay open at their new place.
        def follow(p):
            if not _is_folder(p):
                return p
            k = _key(p)
            for old, new in moved.items():
                if _inside_key(k, old):
                    rest = os.path.abspath(p)[len(old.rstrip("\\/")) + 1:]
                    return os.path.join(new, rest) if rest else new
            return p

        self._open_keys = {tuple(follow(p) for p in key) for key in self._open_keys}
        self._keep_tree_state()
        parents = set()
        for old, new in moved.items():
            parents.add(os.path.dirname(old.rstrip("\\/")))
            parents.add(_key(os.path.dirname(os.path.abspath(new).rstrip("\\/"))))
        stack = [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]
        reload = set()
        while stack:
            item = stack.pop()
            path = item.data(0, ROLE_PATH)
            if (_is_folder(path) and item.data(0, Qt.UserRole + 2)
                    and _key(path) in parents):
                reload.add(path)
            stack += [item.child(i) for i in range(item.childCount())]
        for path in reload:
            self.lister.subfolders(path)

    def _tree_drop(self, location: str, paths: list[str]):
        if _ref(location) is None:  # a folder
            paths = movable_into(paths, location, self.kept_folders())
            if paths:
                self.move_to_folder_requested.emit(paths, location,
                                                   drop_copies(paths, location))
            return
        if self.tagging is None:
            return
        kind, ident = _ref(location)
        if kind == "playlist":
            self.tagging.add_to_playlist(paths, ident)
        else:
            tag = next((t for t in self.db.tags() if t.id == ident), None)
            if tag is not None:
                self.tagging.add_tags(paths, [tag.name])

    def _files_into_playlist(self, paths: list[str]):
        info = self.view_playlist()
        paths = [p for p in paths if librarydb.is_media(p)]
        if info is not None and info.kind == MANUAL and paths and self.tagging is not None:
            self.tagging.add_to_playlist(paths, info.id)

    def _reorder(self, item_ids: list, before):
        info = self.view_playlist()
        if info is not None and self.tagging is not None:
            self.tagging.move_items(info.id, item_ids, before)

    def remove_selected_from_playlist(self) -> bool:
        """Del in a manual playlist: take the selected entries out (the files stay)."""
        info = self.view_playlist()
        if info is None or info.kind != MANUAL or self.tagging is None:
            return False
        ids = [i.item_id for i in self.selected_items() if i.item_id is not None]
        if ids:
            self.tagging.remove_items(info.id, ids)
        return True

    def locate(self, old: str):
        """Point a missing entry at the file where it is now (tags and playlists follow)."""
        folder = os.path.dirname(old)
        new, _ = QFileDialog.getOpenFileName(
            self, f"Locate {os.path.basename(old)}",
            folder if os.path.isdir(folder) else os.path.expanduser("~"))
        if new and self.db is not None:
            self.db.relocate(old, new)
            self.refresh_db()

    def folder_made(self, parent: str, folder: str | None):
        """A folder was made in ``parent`` (or taken away again: None): the panes
        list it, the tree shows it under its parent (opened), and it's selected."""
        for p in (self, self.pane):
            if p is None:
                continue
            if folder and _key(p.location or "") == _key(parent):
                p._select_next = folder  # (only where it will show)
            p._relist.start(RELIST_MS)
            items = [i for i in p._items_for(parent)
                     if i.parent() is None or i.parent().text(0) != "Favorites"]
            if items:
                p.lister.subfolders(parent)  # its rows in the tree, listed again
                if folder:
                    for item in items[:1]:
                        item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)
                        item.setExpanded(True)

    def select_after_listing(self, path: str):
        """Select ``path`` once a listing shows it (a renamed file, after the relist)."""
        for p in (self, self.pane):
            if p is not None:
                p._select_next = path

    def select_paths(self, paths: list[str]):
        selection = self.grid.selectionModel()
        selection.clearSelection()
        for path in paths:
            row = self.model.row_of_path(path)
            if row >= 0:
                selection.select(self.model.index(row, 0),
                                 selection.SelectionFlag.Select | selection.SelectionFlag.Rows)

    def _activated(self, index):
        item = self.model.item(index.row()) if index is not None and index.isValid() else None
        if item is not None and item.kind == FOLDER:
            self.show_location(item.path)  # open it, like a directory
            return
        paths = [i.path for i in self.selected_items() if i.kind != FOLDER]
        if paths:
            self.add_requested.emit(paths)

    def add_all(self):
        if self.model.rows:
            self.add_requested.emit(self.shown_paths())

    def dice_menu(self):
        """The dice at the bottom of this pane: how many random videos (1 to 4)
        from this pane's list to add to the wall, in a menu above the button."""
        menu = QMenu(self)
        for n in range(1, 5):
            menu.addAction(f"{n} random video{'s' * (n != 1)}", lambda n=n: self.feeling_lucky(n))
        b = self.dice_button
        self._show_menu(menu, b.mapToGlobal(QPoint(0, -menu.sizeHint().height() - 4)))

    def feeling_lucky(self, count: int):
        """Ask the window for ``count`` random videos from this pane's list (the
        folder, playlist or tag shown, as filtered)."""
        self.lucky_requested.emit([i.path for i in self.model.rows if i.kind == VIDEO], count)

    def play_folder(self):
        if self.model.rows:
            self.play_folder_requested.emit(self.shown_paths())

    def set_open_paths(self, paths):
        """Files currently on the wall: "Add to wall" is off for them, and they
        get a dot that closes their tile when clicked."""
        self.on_wall = {_key(p) for p in paths}
        self.delegate.on_wall = self.name_delegate.on_wall = self.on_wall
        self.grid.viewport().update()
        self.table.viewport().update()
        if self.pane is not None:
            self.pane.set_open_paths(paths)

    def set_disk_delete(self, on: bool):
        self.disk_delete = on
        if self.pane is not None:
            self.pane.set_disk_delete(on)

    def set_destinations(self, items: list[tuple[str, str, str]]):
        changed = list(items) != self.destinations
        self.destinations = list(items)
        if self.pane is not None:
            self.pane.set_destinations(items)
        if changed and not self.secondary:
            self._load_tree()  # the Destinations section

    def is_destination(self, path: str) -> bool:
        key = _key(path)
        return any(_key(d[2]) == key for d in self.destinations)

    def _destination_action(self, menu: QMenu, folder: str):
        """Right-click on a folder: make it a destination (Ctrl+1…9), or stop."""
        if self.is_destination(folder):
            menu.addAction("Remove from destinations",
                           lambda: self.destination_toggled.emit(folder))
        else:
            n = len(self.destinations)
            keys = f" (Ctrl+{n + 1})" if n < 9 else ""
            menu.addAction(f"Use as a destination{keys}",
                           lambda: self.destination_toggled.emit(folder))

    @property
    def ring_handler(self):
        return self._ring_handler

    @ring_handler.setter
    def ring_handler(self, handler):
        self._ring_handler = handler
        if getattr(self, "pane", None) is not None:
            self.pane.ring_handler = handler

    def set_split(self, on: bool):
        """Open (or close) a second library pane under this one, with its own
        folder: drag files between the two to move them (Ctrl: copy)."""
        was_open = self.pane is not None and not self.pane.isHidden()
        keep = self.split.width()  # the first pane's width: opening the second keeps it
        if on and self.pane is None:
            pane = Sidebar(_PaneConfig(self.cfg), self, service=self.service, secondary=True)
            pane.host = self
            for name in self.FORWARDED:
                getattr(pane, name).connect(getattr(self, name))
            pane.close_requested.connect(lambda: self.set_split(False))
            pane.ring_handler = self.ring_handler
            pane.favorite_check = self.favorite_check
            pane.set_disk_delete(self.disk_delete)
            pane.set_destinations(self.destinations)
            pane.set_browse(self.browsing)
            pane.on_wall = self.on_wall
            pane.delegate.on_wall = pane.name_delegate.on_wall = self.on_wall
            if self.tagging is not None:
                pane.set_tagging(self.tagging)
            self.pane = pane
            self.panes.addWidget(pane)
            self.arrange_panes(self.cfg.library_split_vertical, self.cfg.library_pane2_first,
                               save=False)
        if self.pane is not None:
            self.pane.setVisible(on)
            if on and not was_open and self.panes.orientation() == Qt.Horizontal:
                self._keep_first_width(keep)
        if not on:
            self.active = self
        self._show_active()
        if bool(on) != was_open and not self.panes.orientation() == Qt.Vertical:
            self._side_by_side_width(bool(on))
        for title in (self.title, self.pane.title if self.pane else None):
            if title is not None:
                title.setCursor(Qt.OpenHandCursor if on else Qt.PointingHandCursor)
                if on:
                    title.setToolTip("Drag to move the pane; click to open it in Explorer")
        if not on:
            self._sync_close_view()  # its own tooltip again
        if self.cfg.library_split != bool(on):
            self.cfg.library_split = bool(on)
            self._save.start()
        self.split_button.setChecked(bool(on))

    def _keep_first_width(self, width: int):
        """The first pane at ``width``; again once the library has grown for the
        second (until then the second's minimum width can squeeze it)."""
        self._pending_first = width
        if not getattr(self, "_panes_watch", None):
            self._panes_watch = _OnResize(self._apply_first_width, self)
            self.panes.installEventFilter(self._panes_watch)
            # Dragging the divider between the panes yourself: your sizes win.
            self.panes.splitterMoved.connect(lambda *_: setattr(self, "_pending_first", None))
        self._apply_first_width()

    def _apply_first_width(self):
        width = getattr(self, "_pending_first", None)
        if width is None or self.pane is None or self.pane.isHidden():
            return
        if self.panes.width() >= width + self.pane.minimumSizeHint().width():
            self._pending_first = None  # room for both: done
        sizes = [0, 0]
        first, second = self.panes.indexOf(self.split), self.panes.indexOf(self.pane)
        sizes[first] = max(1, width)
        sizes[second] = max(1, self.panes.width() - width)
        self.panes.setSizes(sizes)

    def _side_by_side_width(self, wide: bool):
        """Two panes side by side need about twice the room: ask the window for
        it, and give it back when they're one again."""
        if wide:  # room for the second's two columns, the first keeping its width
            self._width_alone = self.width()
            self.width_wanted.emit(self.width() + self.panes.handleWidth() + self.pane.files_width())
        elif self._width_alone:
            self.width_wanted.emit(self._width_alone)
            self._width_alone = None

    def arrange_panes(self, vertical: bool, pane_first: bool, save=True):
        """Side by side (or one above the other), the second pane first or last."""
        if self.pane is None:
            return
        was_vertical = self.panes.orientation() == Qt.Vertical
        self.panes.setOrientation(Qt.Vertical if vertical else Qt.Horizontal)
        self.panes.insertWidget(0 if pane_first else 1, self.pane)
        # The second pane takes any change in the library's size: resizing it (or
        # the library) never changes the first pane's width.
        first, second = self.panes.indexOf(self.split), self.panes.indexOf(self.pane)
        self.panes.setStretchFactor(first, 0)
        self.panes.setStretchFactor(second, 1)
        sizes = [0, 0]
        if vertical:
            sizes = [10_000, 10_000]
        else:  # the first keeps its width; the second gets the room the library gains
            sizes[first] = max(1, self.split.width())
            sizes[second] = max(1, self.panes.width() - self.split.width())
        self.panes.setSizes(sizes)
        if save:
            if was_vertical != vertical and not self.pane.isHidden():
                self._side_by_side_width(not vertical)
            self.cfg.library_split_vertical = vertical
            self.cfg.library_pane2_first = pane_first
            self._save.start()

    def pane_edge(self, global_pos) -> str | None:
        """The edge of the panes nearest the mouse (left, right, top, bottom), or
        None when it's outside the library."""
        p = self.panes.mapFromGlobal(global_pos)
        r = self.panes.rect()
        if self.pane is None or self.pane.isHidden() or not r.contains(p):
            return None
        x, y = p.x() / max(1, r.width()), p.y() / max(1, r.height())
        return min((x, "left"), (1 - x, "right"), (y, "top"), (1 - y, "bottom"))[1]

    def show_drop_zone(self, global_pos):
        edge = self.pane_edge(global_pos)
        if edge is None:
            self.drop_zone.hide()
            return
        r = self.panes.geometry()
        if edge in ("left", "right"):
            r.setWidth(r.width() // 2)
            if edge == "right":
                r.moveLeft(self.panes.geometry().center().x())
        else:
            r.setHeight(r.height() // 2)
            if edge == "bottom":
                r.moveTop(self.panes.geometry().center().y())
        self.drop_zone.setGeometry(r)
        self.drop_zone.show()
        self.drop_zone.raise_()

    def drop_pane(self, global_pos, dragged):
        """A pane dragged by its title was let go here: it goes to that edge."""
        self.drop_zone.hide()
        edge = self.pane_edge(global_pos)
        if edge is None:
            return
        dragged_first = edge in ("left", "top")
        self.arrange_panes(edge in ("top", "bottom"),
                           dragged_first if dragged is self.pane else not dragged_first)

    def library_selection(self) -> list[str]:
        """Selected files when a file view has the keyboard focus (Ctrl+1…9 act on
        them then), else nothing."""
        view = self._view()
        if view.hasFocus():
            return self.selected_paths()
        if self.pane is not None and self.pane.isVisible():
            return self.pane.library_selection()
        return []

    def _send_menu(self, menu: QMenu, paths: list[str], copy: bool):
        sub = menu.addMenu("Copy to" if copy else "Move to")
        for i, (label, color, _path) in enumerate(self.destinations):
            keys = f"\tCtrl+{'Shift+' if copy else ''}{i + 1}" if i < 9 else ""
            pm = QPixmap(12, 12)
            pm.fill(QColor(color))
            sub.addAction(QIcon(pm), f"{label}{keys}",
                          lambda i=i: self.send_requested.emit(paths, i, copy))
        owner = getattr(self, "host", None) or self  # (the second pane asks the first)
        sendto.add_folder_sections(
            sub, owner.recent_folders(),
            [p for p in owner.cfg.library_pinned if os.path.isdir(p)],
            [d[2] for d in self.destinations],
            lambda folder: self.move_to_folder_requested.emit(paths, folder, copy))
        if sub.actions():
            sub.addSeparator()
        sub.addAction("Other folder…", lambda: self.other_folder_requested.emit(paths, copy))
        sub.addAction("Manage destinations…", self.manage_destinations_requested.emit)
        sub.setEnabled(bool(paths))

    def sort_menu(self) -> QMenu:
        """Right-click on empty space in the files: sort by, and the order."""
        menu = QMenu(self)
        field, desc = self._sort()
        heading = menu.addAction("Sort by")
        heading.setEnabled(False)
        for i in range(self.sort_box.count()):
            key = self.sort_box.itemData(i)
            act = menu.addAction(self.sort_box.itemText(i),
                                 lambda k=key: self.set_sort(k, self._sort()[1]))
            act.setCheckable(True)
            act.setChecked(key == field)
            act.setEnabled(self.sort_box.isEnabled())
        menu.addSeparator()
        for label, value in (("Ascending", False), ("Descending", True)):
            act = menu.addAction(label, lambda v=value: self.set_sort(self._sort()[0], v))
            act.setCheckable(True)
            act.setChecked(desc == value)
            act.setEnabled(self.order_button.isEnabled())
        return menu

    def _file_menu(self, pos):
        view = self._view()
        index = view.indexAt(pos)
        if not index.isValid():
            menu = self.sort_menu()
            if _is_folder(self.location) and os.path.isdir(self.location):
                menu.addSeparator()
                folder = self.location
                menu.addAction(theme.icon("plus", theme.MUTED), "New folder…\tCtrl+Shift+N",
                               lambda: self.new_folder_requested.emit(folder))
            self._show_menu(menu, view.viewport().mapToGlobal(pos))
            return
        if index.isValid() and not view.selectionModel().isSelected(index):
            view.selectionModel().select(
                index, view.selectionModel().SelectionFlag.ClearAndSelect
                | view.selectionModel().SelectionFlag.Rows)
        chosen = self.selected_items()
        where = view.viewport().mapToGlobal(pos)
        folders = [i.path for i in chosen if i.kind == FOLDER]
        if folders:
            menu = QMenu(self)
            menu.addAction(theme.icon("folder", theme.MUTED), "Open",
                           lambda: self.show_location(folders[0]))
            menu.addAction(theme.icon("plus", theme.MUTED), "Add its videos to the wall",
                           lambda: self.add_requested.emit(folders[:1]))
            menu.addAction("New folder inside…",
                           lambda: self.new_folder_requested.emit(folders[0]))
            pinned = folders[0] in self.cfg.library_pinned
            menu.addAction(theme.icon("star", theme.MUTED),
                           "Remove from Favorites" if pinned else "Add to Favorites",
                           lambda: self.set_pinned(folders[0], not pinned))
            self._destination_action(menu, folders[0])
            if self.tagging is not None:
                menu.addAction(theme.icon("tag", theme.MUTED), "Tags…\tT",
                               lambda: self.tagging.edit_tags(folders))
            self._color_menu(menu, folders)
            menu.addAction("Show in Explorer", lambda: reveal_in_explorer(folders[0]))
            menu.exec(where)
            return
        # One plain menu for files (the ring's actions and the rest together).
        self._full_file_menu(chosen, where)

    def _full_file_menu(self, chosen, where):
        """The files' right-click menu: playing, organising, file actions, then
        the whole list's actions."""
        paths = [i.path for i in chosen]
        menu = QMenu(self)
        if paths:
            missing = [i.path for i in chosen if i.missing]
            present = [p for p in paths if p not in missing]
            fresh = [p for p in present if os.path.normcase(os.path.abspath(p)) not in self.on_wall]
            add = menu.addAction(theme.icon("plus", theme.MUTED), "Add to wall\tEnter",
                                 lambda: self.add_requested.emit(fresh))
            add.setEnabled(bool(fresh))
            if not fresh:
                add.setToolTip("Already on the wall")
            menu.addAction("Play these in one tile",
                           lambda: self.play_folder_requested.emit(paths)).setEnabled(len(paths) > 1)
            on_wall = [p for p in paths if _key(p) in self.on_wall]
            if on_wall:
                menu.addAction("Close on the wall", lambda: [
                    self.remove_from_wall_requested.emit(p) for p in on_wall])
            menu.addAction(theme.icon("folder", theme.MUTED), "Show in Explorer\tCtrl+E",
                           lambda: reveal_in_explorer(paths[0]))
            menu.addAction(theme.icon("search", theme.MUTED), "Find similar videos…\tCtrl+Shift+F",
                           lambda: self.similar_requested.emit(paths[0])).setEnabled(
                len(paths) == 1 and not missing and chosen[0].kind == VIDEO)
            if self.tagging is not None:
                menu.addSeparator()
                fav = bool(self.favorite_check and self.favorite_check(paths))
                menu.addAction(theme.icon("star-filled" if fav else "star", theme.MUTED),
                               "Remove from Favorites" if fav else "Add to Favorites",
                               lambda: self.favorite_requested.emit(paths, not fav))
                menu.addAction(theme.icon("tag", theme.MUTED), "Tags…\tT",
                               lambda: self.tagging.edit_tags(paths))
                self.tagging.playlist_menu(menu.addMenu("Add to playlist"), paths)
                info = self.view_playlist()
                if info is not None and info.kind == MANUAL:
                    menu.addAction("Remove from playlist\tDel", self.remove_selected_from_playlist)
                ref = _ref(self.location)
                if ref is not None and ref[0] == "tag":
                    tag = next((t for t in self.db.tags() if t.id == ref[1]), None)
                    if tag is not None:
                        menu.addAction(f"Remove tag “{tag.name}”",
                                       lambda: self.tagging.remove_tag(paths, tag.name))
            menu.addSeparator()
            self._send_menu(menu, present, copy=False)
            self._send_menu(menu, present, copy=True)
            menu.addAction("Rename…\tF2", lambda: self.rename_requested.emit(paths[0])).setEnabled(
                len(paths) == 1 and not missing)
            menu.addAction(theme.icon("external", theme.MUTED), "Open in LosslessCut",
                           lambda: self.cut_requested.emit(paths[0])).setEnabled(
                len(paths) == 1 and not missing)
            if len(missing) == 1:
                menu.addAction("Locate…", lambda: self.locate(missing[0]))
            menu.addSeparator()
            menu.addAction("Copy path", lambda: QApplication.clipboard().setText(
                "\n".join(os.path.normpath(p) for p in paths)))
            menu.addSeparator()
            # Always offered (plan 2.15); with deleting off it asks to turn it on.
            menu.addAction(theme.icon("trash", theme.DANGER), "Delete file…\tShift+Del",
                           lambda: self.delete_requested.emit(paths))
            menu.addSeparator()
        menu.addAction(self.play_button.text(), self.play_folder).setEnabled(bool(self.model.rows))
        menu.addAction("Add all to wall", self.add_all).setEnabled(bool(self.model.rows))
        self._show_menu(menu, where)

    def _show_menu(self, menu: QMenu, where):
        menu.exec(where)  # (one place, so tests can look at a menu without showing it)

    def _tree_menu(self, pos):
        item = self.tree.itemAt(pos)
        path = item.data(0, ROLE_PATH) if item is not None else None
        menu = QMenu(self)
        if path in (GROUP + "walls", SAVE_WALL) or (path or "").startswith(WALL):
            self._wall_menu(menu, path)
            menu.exec(self.tree.viewport().mapToGlobal(pos))
            return
        ref = _ref(path)
        if self.tagging is not None and (ref is not None or (path or "").startswith(GROUP)):
            if ref is not None and ref[0] == "playlist":
                pid = ref[1]
                self.tagging.playlist_items_menu(menu, pid,
                                                 lambda: [i.path for i in self.db.items(pid)])
            elif ref is not None:
                tid = ref[1]
                menu.addAction("Play in a tile", lambda: self.play_folder_requested.emit(
                    _tagged_media(self.db.tag_items(tid))))
                menu.addAction("Filter by this tag", lambda: self.set_tag_filter(
                    [t.name for t in self.db.tags() if t.id == tid]))
                menu.addSeparator()
                self.tagging.tag_menu(menu, tid)
            elif path == GROUP + "playlists":
                menu.addAction("New playlist…", self.tagging.new_playlist)
                menu.addAction("New smart playlist…", self.tagging.new_smart_playlist)
                menu.addAction("Import playlist…", self.tagging.import_playlist)
            else:
                menu.addAction("Tag files with T, or right-click a file > Tags…").setEnabled(False)
            menu.exec(self.tree.viewport().mapToGlobal(pos))
            return
        if _is_folder(path):
            menu.addAction("Show here", lambda: self.show_location(path))
            menu.addAction(theme.icon("plus", theme.MUTED), "New folder…",
                           lambda: self.new_folder_requested.emit(path))
            pinned = path in self.cfg.library_pinned
            menu.addAction("Remove from Favorites" if pinned else "Add to Favorites",
                           lambda: self.set_pinned(path, not pinned))
            self._destination_action(menu, path)
            if self.tagging is not None:
                menu.addAction(theme.icon("tag", theme.MUTED), "Tags…",
                               lambda: self.tagging.edit_tags([path]))
            self._color_menu(menu, [path])
            if path in self.cfg.library_roots:
                menu.addAction("Remove from library", lambda: self.remove_root(path))
            else:
                menu.addAction("Add as a library folder", lambda: self.add_root(path, show=False))
            menu.addAction("Show in Explorer", lambda: reveal_in_explorer(path))
            drive = os.path.splitdrive(path.rstrip("\\/"))[1] == ""
            menu.addAction("Rename…", lambda: self.rename_requested.emit(path)).setEnabled(
                not drive and os.path.isdir(path))
            menu.addSeparator()
        menu.addAction("Open folder…", self.ask_folder)
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    def _update_status(self):
        n = sum(1 for i in self.model.rows if i.kind != FOLDER)
        parts = []
        if self.location is None:
            parts.append("No folder chosen")
        elif self.location == THIS_PC:
            parts.append("This PC")
        else:
            parts.append(f"{n} file{'s' * (n != 1)}")
            if self._with_subfolders() and _ref(self.location) is None:
                parts[-1] += " (with subfolders)"
            if not self.complete:
                parts.append(f"listing stopped at {library.SCAN_LIMIT:,}")
            waiting = self.model.waiting_for_details()
            if waiting:
                parts.append(f"reading details: {n - waiting}/{n}")
        self.status.setText("  ·  ".join(parts))

    def shutdown(self):
        self._listing_gen += 1  # a listing still running must not reach the closed cache
        self._relist.stop()
        self.lister.shutdown()
        if self.pane is not None:
            self.pane.shutdown()
        if not self.secondary:
            self.service.shutdown()  # (shared with the second pane)


LIST_ICON = QSize(44, 26)


def _boxed(pixmap: QPixmap | None) -> QPixmap:
    """The thumbnail fitted into a fixed dark box, so names line up in List view."""
    box = QPixmap(LIST_ICON)
    box.fill(QColor(42, 42, 44))
    if pixmap is not None and not pixmap.isNull():
        scaled = pixmap.scaled(LIST_ICON, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        p = QPainter(box)
        p.drawPixmap((box.width() - scaled.width()) // 2, (box.height() - scaled.height()) // 2,
                     scaled)
        p.end()
    return box


def _tool(text: str, tip: str, checkable=False, icon: str | None = None,
          beside=False) -> QToolButton:
    """A flat button; with ``icon``, just the line icon (the text stays for tests
    and accessibility), or the icon and the text with ``beside``."""
    b = QToolButton(text=text, toolTip=tip, checkable=checkable)
    b.setAccessibleName(text)
    if icon:
        b.setIcon(theme.icon(icon, theme.TEXT))
        b.setIconSize(QSize(16, 16))
        b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon if beside else Qt.ToolButtonIconOnly)
    else:
        b.setToolButtonStyle(Qt.ToolButtonTextOnly)
    b.setCursor(Qt.PointingHandCursor)
    return b

