"""The library sidebar (plan 2.7): folder tree on top, files below in a Grid
(thumbnails) or List (details) view.

Listing, details and thumbnails all happen on background threads; the views
only ever show what has arrived, so a folder of thousands of files never
freezes the window. Both views share one model, so they always show the same
files in the same order.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import (QAbstractTableModel, QEvent, QFileSystemWatcher, QMimeData,
                            QModelIndex, QObject, QPointF, QRectF, QSize, Qt, QTimer, QUrl,
                            Signal)
from PySide6.QtGui import (QColor, QIcon, QFont, QFontMetrics, QKeySequence, QPainter, QPainterPath,
                           QPen, QPixmap)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QCheckBox,
                               QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QListView, QMenu, QSlider, QSplitter, QStackedWidget,
                               QStyle, QStyledItemDelegate, QTableView, QToolButton, QToolTip,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from . import library, librarydb, tagui
from .config import Config
from .librarydb import MANUAL, SMART
from .library import (KIND_BADGES, KIND_FILTERS, KIND_LABELS, PROBED_FIELDS, RECENT_WINDOWS,
                      SORT_FIELDS, FileItem)
from .playlist import VIDEO, media_kind
from .thumbs import ThumbService, file_key

log = logging.getLogger(__name__)

ACCENT = QColor(76, 141, 255)
PANEL = "#1c1c1e"
COLUMNS = ("name", "type", "duration", "resolution", "size", "modified", "created", "tags")
COLUMN_TITLES = {"name": "Name", "type": "Type", "duration": "Duration",
                 "resolution": "Resolution", "size": "Size", "modified": "Date modified",
                 "created": "Date created", "tags": "Tags"}
PIXMAP_CACHE = 600  # thumbnails kept in memory
WATCH_LIMIT = 200  # folders watched for changes at once (subfolder mode)
RECENT = "::recent"  # the tree's Recent entry
PLAYLIST = "::playlist:"  # + id: a playlist in the tree (R22)
TAG = "::tag:"  # + id: a tag in the tree
GROUP = "::group:"  # the Playlists and Tags headings
ITEMS_MIME = "application/x-diva-playlist-items"  # a drag inside a manual playlist
ROLE_PATH = Qt.UserRole + 1
ROLE_KIND = Qt.UserRole + 3  # a playlist's kind (manual or smart)

STYLE = f"""
QWidget#library {{ background: {PANEL}; color: #e8e8ea; }}
QWidget#library QLabel {{ color: #aeaeb2; }}
QWidget#library QLabel#title {{ color: #f5f5f7; font-weight: 600; }}
QWidget#library QTreeWidget, QWidget#library QListView, QWidget#library QTableView {{
    background: #161618; color: #e8e8ea; border: none; outline: 0;
    selection-background-color: rgba(76,141,255,0.30); selection-color: #ffffff; }}
QWidget#library QHeaderView::section {{ background: #1c1c1e; color: #aeaeb2; border: none;
    border-right: 1px solid #2c2c2e; padding: 3px 6px; }}
QWidget#library QLineEdit, QWidget#library QComboBox {{ background: #2c2c2e; color: #f5f5f7;
    border: 1px solid #3a3a3c; border-radius: 6px; padding: 3px 6px; }}
QWidget#library QLineEdit:focus {{ border-color: #4c8dff; }}
QWidget#library QToolButton {{ background: transparent; color: #e8e8ea; border: none;
    border-radius: 6px; padding: 3px 7px; }}
QWidget#library QToolButton:hover {{ background: rgba(255,255,255,0.10); }}
QWidget#library QToolButton:checked {{ background: rgba(76,141,255,0.28); color: #ffffff; }}
QWidget#library QCheckBox {{ color: #e8e8ea; }}
QWidget#library QSplitter::handle {{ background: #2c2c2e; }}
"""


# --- model --------------------------------------------------------------------


class FileListModel(QAbstractTableModel):
    """The listed files, filtered and sorted; one row per file."""

    sort_requested = Signal(str, bool)  # field, descending (a header was clicked)
    reorder_requested = Signal(list, object)  # playlist item ids, before this item (None: end)
    files_dropped = Signal(list)  # files dragged in from outside (a manual playlist adds them)

    def __init__(self, service: ThumbService, parent=None):
        super().__init__(parent)
        self.service = service
        self.items: list[FileItem] = []  # everything listed
        self.rows: list[FileItem] = []  # shown: filtered and sorted
        self.keys: dict[str, str] = {}  # path -> cache key
        self._row_of: dict[str, int] = {}  # key -> row
        self._pixmaps: OrderedDict[str, QPixmap] = OrderedDict()
        self._icons: dict[str, QIcon] = {}  # List view: the thumbnail in a fixed box
        self._no_thumb: set[str] = set()
        self._asked_thumb: set[str] = set()
        self._asked_info: set[str] = set()
        self._no_info: set[str] = set()  # files whose details can't be read
        self.sort_field, self.descending = "name", False
        self.kind, self.text, self.since = "all", "", None
        self.wants_thumbs = True  # Grid view (List view shows small ones too)
        self.tag_text: dict[str, str] = {}  # path key -> "tag, tag" (the Tags column)
        self.tag_keys: set[str] | None = None  # the tag filter: only these paths
        self.accepts_drops = False  # a manual playlist view
        self.reorder_enabled = False  # ... in its own order, unfiltered
        service.thumb_ready.connect(self._on_thumb)
        service.info_ready.connect(self._on_info)
        self._resort = QTimer(self, singleShot=True, interval=400)
        self._resort.timeout.connect(self.apply)

    # --- contents ---

    def set_items(self, items: list[FileItem]):
        """A new listing (another folder, or the same one after a change)."""
        self.items = items
        self.keys = {i.path: file_key(i.path, i.modified, i.size) for i in items}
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

    def set_tag_text(self, tags: dict[str, list[str]]):
        self.tag_text = {k: ", ".join(v) for k, v in tags.items()}
        if self.rows:
            column = COLUMNS.index("tags")
            self.dataChanged.emit(self.index(0, column), self.index(len(self.rows) - 1, column))

    def apply(self):
        """Filter and sort again (keeps the views' selection by file)."""
        self.layoutAboutToBeChanged.emit()
        rows = library.filter_items(self.items, self.kind, self.text, self.since)
        if self.tag_keys is not None:
            rows = [i for i in rows if _key(i.path) in self.tag_keys]
        if self.sort_field in PROBED_FIELDS:
            for item in rows:  # sorting by them needs every file's details
                if self._missing_info(item):
                    self._ask_info(item, urgent=False)
        # Selections and the current item follow their files to their new rows.
        old = self.persistentIndexList()
        paths = [self.rows[i.row()].path if 0 <= i.row() < len(self.rows) else None for i in old]
        self.rows = library.sort_items(rows, self.sort_field, self.descending)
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
        return sum(1 for i in self.rows if self._missing_info(i))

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
            self._pixmaps.move_to_end(key)
            self._icons.pop(key, None)
            while len(self._pixmaps) > PIXMAP_CACHE:
                self._icons.pop(self._pixmaps.popitem(last=False)[0], None)
        self._changed(key)

    def _on_info(self, key: str, info):
        self._asked_info.discard(key)
        duration, width, height = info
        changed = False
        for item in self.items:
            if self.keys.get(item.path) == key:
                if width is None:
                    self._no_info.add(key)  # unreadable: stop waiting for it
                else:
                    item.duration, item.width, item.height = duration, width, height
                changed = True
        if not changed:
            return
        self._changed(key)
        if self.sort_field in PROBED_FIELDS:
            self._resort.start()  # re-sort once a batch has arrived, not per file

    def _changed(self, key: str):
        row = self._row_of.get(key)
        if row is not None:
            self.dataChanged.emit(self.index(row, 0), self.index(row, len(COLUMNS) - 1))

    def _ask_thumb(self, item: FileItem):
        key = self.keys[item.path]
        if key in self._asked_thumb or key in self._no_thumb or item.missing:
            return
        self._asked_thumb.add(key)
        self.service.request_thumb(key, item.path, item.kind)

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
        self._asked_info.clear()

    _placeholder: QIcon | None = None

    def thumbnail(self, item: FileItem) -> QPixmap | None:
        """The thumbnail if it's ready; otherwise ask for it (visible items ask first)."""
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
        return None

    def data(self, index, role=Qt.DisplayRole):
        item = self.item(index.row())
        if item is None:
            return None
        column = COLUMNS[index.column()]
        if role == Qt.DisplayRole:
            if column == "tags":
                return self.tag_text.get(_key(item.path), "")
            if column in ("duration", "resolution") and item.width is None and not item.missing:
                self._ask_info(item)  # List view: details for the rows on screen
            return _cell(item, column)
        if role == Qt.ForegroundRole and item.missing:
            return QColor(142, 142, 147)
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
            return f"Not found: {item.path}" if item.missing else item.path
        if role == ROLE_PATH:
            return item.path
        if role == Qt.TextAlignmentRole and column in ("duration", "size"):
            return int(Qt.AlignRight | Qt.AlignVCenter)
        return None

    def flags(self, index):
        if not index.isValid():
            return Qt.ItemIsDropEnabled if self.accepts_drops else Qt.NoItemFlags
        flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsDragEnabled
        return flags | Qt.ItemIsDropEnabled if self.accepts_drops else flags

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
        if ids:
            data.setData(ITEMS_MIME, ",".join(ids).encode())
        return data

    def supportedDragActions(self):
        return Qt.CopyAction | Qt.MoveAction

    def supportedDropActions(self):
        return Qt.CopyAction | Qt.MoveAction

    def canDropMimeData(self, data, action, row, column, parent):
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
    return ""


# --- grid view painting ----------------------------------------------------------


class ThumbDelegate(QStyledItemDelegate):
    """A Grid cell: thumbnail (or placeholder), type badge, duration, name below."""

    def __init__(self, model: FileListModel, parent=None):
        super().__init__(parent)
        self.model = model
        self.size = 128
        self.on_wall: set[str] = set()  # normcased paths of files shown in tiles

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
        p.fillPath(path, QColor(42, 42, 44))
        pixmap = self.model.thumbnail(item)
        if pixmap is not None and not pixmap.isNull():
            scaled = pixmap.size().scaled(box.size().toSize(), Qt.KeepAspectRatio)
            target = QRectF(0, 0, scaled.width(), scaled.height())
            target.moveCenter(box.center())
            p.save()
            p.setClipPath(path)
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawPixmap(target, pixmap, QRectF(pixmap.rect()))
            p.restore()
        else:
            p.setPen(QColor(120, 120, 124))
            p.drawText(box, Qt.AlignCenter,
                       "Missing" if item.missing
                       else "No preview" if self.model.thumb_failed(item) else "…")
        small = QFont(option.font)
        small.setPixelSize(10)
        small.setBold(True)
        p.setFont(small)
        _pill(p, QPointF(box.left() + 4, box.top() + 4), KIND_BADGES.get(item.kind, ""),
              top_left=True)
        if item.kind == VIDEO and item.duration:
            _pill(p, QPointF(box.right() - 4, box.bottom() - 4),
                  library.format_duration(item.duration), top_left=False)
        if _key(item.path) in self.on_wall:
            _dot(p, self.dot_rect(option.rect))
        name = QFont(option.font)
        name.setPixelSize(11)
        p.setFont(name)
        p.setPen(QColor(245, 245, 247) if selected else QColor(200, 200, 204))
        text_rect = QRectF(cell.left() + 4, box.bottom() + 3, cell.width() - 8, 18)
        p.drawText(text_rect, Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetrics(name).elidedText(item.name, Qt.ElideMiddle, int(text_rect.width())))
        p.restore()


DOT = 12.0
DOT_TIP = "On the wall. Click the dot to close its tile."


def _key(path: str) -> str:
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


class _Lister(QObject):
    """Lists folders and subfolders on worker threads; stale answers are dropped."""

    listed = Signal(int, object, bool)  # generation, items, complete
    children = Signal(str, object)  # folder, [subfolders that hold media]
    watched = Signal(int, object)  # generation, folders to watch

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="library")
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
                        self.db.reconcile(folder, [i.path for i in found], recursive)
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

    def subfolders(self, folder: str):
        def work():
            shown = [d for d in library.subfolders(folder) if library.has_media(d)]
            self.children.emit(folder, shown)
        self._pool.submit(_logged(work))

    def shutdown(self):
        self.generation += 1
        self._pool.shutdown(wait=False, cancel_futures=True)


def _file_item(entry) -> FileItem:
    """A row for a playlist or tag entry; a file that's gone is kept, marked missing."""
    path = entry.path
    name = os.path.basename(path)
    kind = media_kind(path) or VIDEO
    try:
        st = os.stat(path)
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


class _Tree(QTreeWidget):
    """The folder tree; files dropped on a playlist are added to it, on a tag get it."""

    files_dropped = Signal(str, list)  # location, paths

    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)

    def _target(self, event):
        item = self.itemAt(event.position().toPoint())
        location = item.data(0, ROLE_PATH) if item is not None else None
        if _ref(location) is None:
            return None
        if location.startswith(PLAYLIST) and item.data(0, ROLE_KIND) != MANUAL:
            return None  # a smart playlist follows its rule
        return location

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls() and self._target(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        location = self._target(event)
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        paths = [p for p in paths if librarydb.is_media(p)]
        if location and paths:
            event.acceptProposedAction()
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


class _Keys(QObject):
    """List keys go to the file views, not to the window's shortcuts (which would
    change a tile's volume on Up/Down)."""

    KEYS = {Qt.Key_Up, Qt.Key_Down, Qt.Key_Left, Qt.Key_Right, Qt.Key_Home, Qt.Key_End,
            Qt.Key_PageUp, Qt.Key_PageDown, Qt.Key_Return, Qt.Key_Enter,
            Qt.Key_Delete, Qt.Key_Backspace}  # Del here never closes a tile

    def eventFilter(self, obj, event):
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
            if event.key() in self.KEYS and not (event.modifiers() & Qt.ControlModifier):
                event.accept()
                return True
            if event.matches(QKeySequence.SelectAll):
                event.accept()
                return True
        return False


class Sidebar(QWidget):
    add_requested = Signal(list)  # paths to add as tiles
    play_folder_requested = Signal(list)  # one tile, these files as its queue
    remove_from_wall_requested = Signal(str)  # the dot on a file that is in a tile
    delete_requested = Signal(list)  # send to the Recycle Bin (only if turned on)
    send_requested = Signal(list, int, bool)  # paths, destination index, copy (plan 2.11)
    manage_destinations_requested = Signal()

    def __init__(self, config: Config, parent=None, service: ThumbService | None = None):
        super().__init__(parent)
        self.setObjectName("library")
        self.setAttribute(Qt.WA_StyledBackground)
        self.setStyleSheet(STYLE)
        self.cfg = config
        self.service = service or ThumbService(parent=self)
        self.model = FileListModel(self.service, self)
        self.model.sort_requested.connect(self._header_sort)
        self.model.reorder_requested.connect(self._reorder)
        self.model.files_dropped.connect(self._files_into_playlist)
        self.lister = _Lister(self)
        self.lister.listed.connect(self._on_listed)
        self.lister.children.connect(self._on_children)
        self.lister.watched.connect(self._on_watched)
        self.location: str | None = None  # a folder, RECENT, or None
        self.complete = True
        self.on_wall: set[str] = set()  # normcased paths shown in tiles
        self.disk_delete = False  # Settings: "Enable delete-from-disk commands"
        self.destinations: list[tuple[str, str]] = []  # (label, color), plan 2.11
        self.tagging = None  # R22: tags and playlists (set_tagging)
        self.db = None
        self._tag_keys: set[str] | None = None
        self._pills: list[QToolButton] = []
        self._listing_gen = 0
        self._watcher = QFileSystemWatcher(self)
        self._watcher.directoryChanged.connect(lambda _d: self._relist.start())
        self._relist = QTimer(self, singleShot=True, interval=300)  # changes come in bursts
        self._relist.timeout.connect(lambda: self._list(keep=True))
        self._save = QTimer(self, singleShot=True, interval=400)
        self._save.timeout.connect(self.cfg.save)
        self._keys = _Keys(self)
        self._build()
        self._load_tree()
        self._apply_view()
        target = self.cfg.library_folder
        if target == RECENT or (target and os.path.isdir(target)):
            self.show_location(target)
        elif self._roots():
            self.show_location(self._roots()[0])

    # --- layout ---

    def _build(self):
        column = QVBoxLayout(self)
        column.setContentsMargins(8, 8, 8, 6)
        column.setSpacing(6)

        head = QHBoxLayout()
        title = QLabel("Library", objectName="title")
        head.addWidget(title)
        head.addStretch(1)
        self.open_button = _tool("Open folder…", "Add a folder to the library")
        self.open_button.clicked.connect(self.ask_folder)
        head.addWidget(self.open_button)
        self.view_buttons = QButtonGroup(self)
        self.grid_button = _tool("Grid", "Thumbnails (Ctrl+Shift+G)", checkable=True)
        self.list_button = _tool("List", "Details (Ctrl+Shift+L)", checkable=True)
        for b, view in ((self.grid_button, "grid"), (self.list_button, "list")):
            self.view_buttons.addButton(b)
            b.clicked.connect(lambda _=False, v=view: self.set_view(v))
            head.addWidget(b)
        self.view_buttons.setExclusive(True)
        column.addLayout(head)

        self.split = QSplitter(Qt.Vertical)
        self.split.setChildrenCollapsible(False)
        self.tree = _Tree()
        self.tree.files_dropped.connect(self._tree_drop)
        self.tree.setHeaderHidden(True)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._tree_menu)
        self.tree.itemExpanded.connect(self._expanded)
        self.tree.currentItemChanged.connect(self._tree_selected)
        self.tree.installEventFilter(self._keys)
        self.split.addWidget(self.tree)

        files = QWidget()
        files_col = QVBoxLayout(files)
        files_col.setContentsMargins(0, 0, 0, 0)
        files_col.setSpacing(5)
        self.search = QLineEdit(placeholderText="Search names", clearButtonEnabled=True)
        self.search.textChanged.connect(self._filters_changed)
        files_col.addWidget(self.search)

        kinds = QHBoxLayout()
        kinds.setSpacing(2)
        self.kind_buttons = QButtonGroup(self)
        self.kind_buttons.setExclusive(True)
        self._kind_button = {}
        for key, label in KIND_FILTERS.items():
            b = _tool(label, f"Show {label.lower()}" if key != "all" else "Show every type",
                      checkable=True)
            b.clicked.connect(lambda _=False, k=key: self.set_kind(k))
            self.kind_buttons.addButton(b)
            self._kind_button[key] = b
            kinds.addWidget(b)
        kinds.addStretch(1)
        files_col.addLayout(kinds)

        self.tag_row = QHBoxLayout()  # R22: the tag filter, as pills
        self.tag_row.setSpacing(4)
        self.tag_button = _tool("Tags ▾", "Show only files that have these tags")
        self.tag_button.clicked.connect(self._tag_filter_menu)
        self.tag_row.addWidget(self.tag_button)
        self.tag_row.addStretch(1)
        self.tag_button.hide()
        files_col.addLayout(self.tag_row)

        sorting = QHBoxLayout()
        self.sort_box = QComboBox()
        for key, label in SORT_FIELDS.items():
            self.sort_box.addItem(label, key)
        self.sort_box.activated.connect(lambda _i: self.set_sort(self.sort_box.currentData(),
                                                                 self.cfg.library_sort_desc))
        self.order_button = _tool("↑", "Ascending / descending")
        self.order_button.clicked.connect(lambda: self.set_sort(self.cfg.library_sort,
                                                                not self.cfg.library_sort_desc))
        self.recent_button = _tool("Recent", "Newest first, within a time window", checkable=True)
        self.recent_button.clicked.connect(self.toggle_recent)
        self.recent_box = QComboBox()
        for key, label in RECENT_WINDOWS.items():
            self.recent_box.addItem(label, key)
        self.recent_box.activated.connect(lambda _i: self.set_recent_window(
            self.recent_box.currentData()))
        sorting.addWidget(QLabel("Sort"))
        sorting.addWidget(self.sort_box, 1)
        sorting.addWidget(self.order_button)
        sorting.addWidget(self.recent_button)
        sorting.addWidget(self.recent_box)
        files_col.addLayout(sorting)

        options = QHBoxLayout()
        self.subfolders = QCheckBox("Include subfolders")
        self.subfolders.toggled.connect(self.set_subfolders)
        options.addWidget(self.subfolders)
        options.addStretch(1)
        self.size_slider = QSlider(Qt.Horizontal, minimum=72, maximum=240, singleStep=8,
                                   pageStep=24)
        self.size_slider.setFixedWidth(90)
        self.size_slider.setToolTip("Thumbnail size")
        self.size_slider.valueChanged.connect(self.set_thumb_size)
        options.addWidget(self.size_slider)
        files_col.addLayout(options)

        self.stack = QStackedWidget()
        self.grid = QListView()
        # List mode wrapped left to right looks like icon mode, but with uniform
        # sizes it lays out 5,000 items at once in a few ms; icon mode took ~1 s.
        self.grid.setViewMode(QListView.ListMode)
        self.grid.setFlow(QListView.LeftToRight)
        self.grid.setWrapping(True)
        self.grid.setResizeMode(QListView.Adjust)
        self.grid.setMovement(QListView.Static)
        self.grid.setUniformItemSizes(True)  # only visible items are measured and painted
        self.grid.setLayoutMode(QListView.Batched)
        self.grid.setBatchSize(300)
        self.grid.setSpacing(0)
        self.grid.setMouseTracking(True)
        self.delegate = ThumbDelegate(self.model, self.grid)
        self.grid.setItemDelegate(self.delegate)
        self.table = QTableView()
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(30)
        self.table.setShowGrid(False)
        self.table.setIconSize(LIST_ICON)
        self.table.setSortingEnabled(True)
        self.table.setWordWrap(False)
        header = self.table.horizontalHeader()
        header.setSectionsMovable(False)
        header.setStretchLastSection(False)
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setContextMenuPolicy(Qt.CustomContextMenu)
        header.customContextMenuRequested.connect(self._columns_menu)
        header.sectionResized.connect(lambda *_: self._remember_columns())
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
        # One selection for both views: switching views keeps it.
        self.table.setSelectionModel(self.grid.selectionModel())
        self.name_delegate = NameDelegate(self.model, self.table)
        self.table.setItemDelegateForColumn(0, self.name_delegate)
        for view, delegate in ((self.grid, self.delegate), (self.table, self.name_delegate)):
            view.viewport().installEventFilter(_DotClicks(self, view, delegate))
        self.table.setColumnWidth(0, 160)
        files_col.addWidget(self.stack, 1)

        actions = QHBoxLayout()
        self.add_all_button = _tool("Add all", "Add every file shown to the wall")
        self.add_all_button.clicked.connect(self.add_all)
        self.play_button = _tool("Play folder in a tile",
                                 "One tile that plays these files in this order")
        self.play_button.clicked.connect(self.play_folder)
        actions.addWidget(self.add_all_button)
        actions.addWidget(self.play_button)
        actions.addStretch(1)
        files_col.addLayout(actions)
        self.status = QLabel()
        self.status.setWordWrap(True)
        files_col.addWidget(self.status)

        self.split.addWidget(files)
        self.split.setStretchFactor(0, 1)
        self.split.setStretchFactor(1, 3)
        self.split.setSizes([150, 450])
        column.addWidget(self.split, 1)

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
        self.order_button.setToolTip("Descending (click for ascending)" if c.library_sort_desc
                                     else "Ascending (click for descending)")
        self._sync_sort_box()
        recent = c.library_recent_on or self.location == RECENT
        self.recent_button.setChecked(recent)
        self.recent_button.setEnabled(self.location != RECENT)
        self.recent_box.setVisible(recent)
        self.recent_box.setCurrentIndex(self.recent_box.findData(c.library_recent))
        self.sort_box.setEnabled(not recent)
        self.order_button.setEnabled(not recent)
        self.subfolders.blockSignals(True)
        self.subfolders.setChecked(c.library_subfolders)
        self.subfolders.blockSignals(False)
        self.subfolders.setEnabled(self.location != RECENT and _ref(self.location) is None)
        self.size_slider.blockSignals(True)
        self.size_slider.setValue(c.library_thumb)
        self.size_slider.blockSignals(False)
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
        self.delegate.size = c.library_thumb
        self.grid.setGridSize(self.delegate.cell_size())
        hidden = set(c.library_hidden_columns)
        for n, name in enumerate(COLUMNS):
            self.table.setColumnHidden(n, name in hidden and name != "name")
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
        """(field, descending) in effect: Recent always sorts newest first; a
        manual playlist has its own sort (its order, unless you choose another)."""
        if self.cfg.library_recent_on or self.location == RECENT:
            return "modified", True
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
        recent = self.cfg.library_recent_on or self.location == RECENT
        since = library.recent_since(self.cfg.library_recent) if recent else None
        manual = self._manual_view()
        self.model.accepts_drops = manual
        # Dragging reorders only what you see in the playlist's own order, unfiltered.
        self.model.reorder_enabled = (manual and field == "playlist" and not desc and not recent
                                      and self.cfg.library_kind == "all"
                                      and not self.search.text().strip()
                                      and self._tag_keys is None)
        for view in (self.grid, self.table):
            view.setDragDropMode(QAbstractItemView.DragDrop if manual
                                 else QAbstractItemView.DragOnly)
            view.setDropIndicatorShown(manual)
        self.model.configure(field, desc, self.cfg.library_kind, self.search.text(), since,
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
        self.cfg.library_recent_on = False
        self._changed()

    def _header_sort(self, field: str, descending: bool):
        if self.location == RECENT or field not in SORT_FIELDS:
            self._apply_view()  # Recent keeps its order; put the indicator back
            return
        self.set_sort(field, descending)

    def toggle_recent(self, on: bool):
        self.cfg.library_recent_on = on
        self._changed()

    def set_recent_window(self, window: str):
        self.cfg.library_recent = window
        self._changed()

    def set_subfolders(self, on: bool):
        self.cfg.library_subfolders = on
        self._save.start()
        self._list()

    def set_thumb_size(self, px: int):
        self.cfg.library_thumb = px
        self._changed()

    def _filters_changed(self, _text=""):
        self._configure_model()

    def _remember_columns(self):
        self.cfg.library_column_widths = [self.table.columnWidth(n) for n in range(len(COLUMNS))]
        self._save.start()

    def _columns_menu(self, pos):
        menu = QMenu(self)
        hidden = set(self.cfg.library_hidden_columns)
        for name in COLUMNS[1:]:
            act = menu.addAction(COLUMN_TITLES[name])
            act.setCheckable(True)
            act.setChecked(name not in hidden)
            act.toggled.connect(lambda on, n=name: self._show_column(n, on))
        menu.exec(self.table.horizontalHeader().mapToGlobal(pos))

    def _show_column(self, name: str, on: bool):
        hidden = [c for c in self.cfg.library_hidden_columns if c != name]
        if not on:
            hidden.append(name)
        self.cfg.library_hidden_columns = hidden
        self._changed()

    # --- folders ---

    def _roots(self) -> list[str]:
        return [r for r in self.cfg.library_roots if os.path.isdir(r)]

    def _load_tree(self):
        self.tree.clear()
        recent = QTreeWidgetItem(["Recent"])
        recent.setData(0, ROLE_PATH, RECENT)
        recent.setToolTip(0, "Recently modified media in all library folders")
        self.tree.addTopLevelItem(recent)
        if self.db is not None:
            self._db_tree()
        pinned = [p for p in self.cfg.library_pinned if os.path.isdir(p)]
        if pinned:
            group = QTreeWidgetItem(["Pinned"])
            group.setFlags(Qt.ItemIsEnabled)
            self.tree.addTopLevelItem(group)
            for path in pinned:
                group.addChild(self._folder_item(path))
            group.setExpanded(True)
        group = QTreeWidgetItem(["Folders"])
        group.setFlags(Qt.ItemIsEnabled)
        self.tree.addTopLevelItem(group)
        for path in self._roots():
            group.addChild(self._folder_item(path, full_name=True))
        group.setExpanded(True)
        if not self._roots():
            hint = QTreeWidgetItem(["Open a folder to start"])
            hint.setFlags(Qt.NoItemFlags)
            group.addChild(hint)
        for item in self._items_for(self.location)[:1]:  # keep showing where we are
            self.tree.blockSignals(True)
            self.tree.setCurrentItem(item)
            self.tree.blockSignals(False)

    def _db_tree(self):
        """Playlists and Tags, above the folders (R22)."""
        group = QTreeWidgetItem(["Playlists"])
        group.setFlags(Qt.ItemIsEnabled)
        group.setData(0, ROLE_PATH, GROUP + "playlists")
        group.setToolTip(0, "Right-click for a new playlist or to import one")
        self.tree.addTopLevelItem(group)
        for p in self.db.playlists():
            smart = p.kind == SMART
            item = QTreeWidgetItem([f"{'⚡ ' if smart else ''}{p.name}  ({p.count})"])
            item.setData(0, ROLE_PATH, f"{PLAYLIST}{p.id}")
            item.setData(0, ROLE_KIND, p.kind)
            item.setToolTip(0, f"Smart playlist: {p.rule}" if smart
                            else f"{p.count} files. Drop files here to add them.")
            group.addChild(item)
        if not group.childCount():
            hint = QTreeWidgetItem(["Right-click a file: Add to playlist"])
            hint.setFlags(Qt.NoItemFlags)
            group.addChild(hint)
        group.setExpanded(True)
        group = QTreeWidgetItem(["Tags"])
        group.setFlags(Qt.ItemIsEnabled)
        group.setData(0, ROLE_PATH, GROUP + "tags")
        self.tree.addTopLevelItem(group)
        for t in self.db.tags():
            item = QTreeWidgetItem([f"{t.name}  ({t.count})"])
            item.setIcon(0, tagui.swatch(t.color, 10))
            item.setData(0, ROLE_PATH, f"{TAG}{t.id}")
            item.setToolTip(0, f"Files tagged “{t.name}”. Drop files here to tag them.")
            group.addChild(item)
        if not group.childCount():
            hint = QTreeWidgetItem(["Press T on a file to tag it"])
            hint.setFlags(Qt.NoItemFlags)
            group.addChild(hint)
        group.setExpanded(True)

    def _folder_item(self, path: str, full_name=False) -> QTreeWidgetItem:
        name = os.path.basename(path.rstrip("\\/")) or path
        item = QTreeWidgetItem([name])
        item.setData(0, ROLE_PATH, path)
        item.setToolTip(0, path)
        item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)  # children load on expand
        return item

    def _expanded(self, item: QTreeWidgetItem):
        path = item.data(0, ROLE_PATH)
        if (not path or path == RECENT or path.startswith("::")
                or item.data(0, Qt.UserRole + 2)):
            return
        item.setData(0, Qt.UserRole + 2, True)  # loaded (or loading)
        self.lister.subfolders(path)

    def _on_children(self, folder: str, children: list[str]):
        for item in self._items_for(folder):
            item.takeChildren()
            for path in children:
                item.addChild(self._folder_item(path))
            if not children:
                item.setChildIndicatorPolicy(QTreeWidgetItem.DontShowIndicator)

    def _items_for(self, folder: str):
        found = []
        stack = [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]
        while stack:
            item = stack.pop()
            if item.data(0, ROLE_PATH) == folder:
                found.append(item)
            stack += [item.child(i) for i in range(item.childCount())]
        return found

    def _tree_selected(self, item, _previous=None):
        if item is None:
            return
        path = item.data(0, ROLE_PATH)
        if path and not path.startswith(GROUP):
            self.show_location(path, from_tree=True)

    def show_location(self, path: str, from_tree=False):
        """Show a folder (or RECENT) in the file pane."""
        self.location = path
        self.cfg.library_folder = path
        self._save.start()
        if not from_tree:
            for item in self._items_for(path)[:1]:
                self.tree.blockSignals(True)
                self.tree.setCurrentItem(item)
                self.tree.blockSignals(False)
        self._apply_view()
        self._list()

    def _list(self, keep=False):
        """List the location again (``keep``: the same folder changed, keep the selection)."""
        if self.location is None:
            self.model.set_items([])
            return
        if not keep:
            self.model.forget_requests()
            self.grid.scrollToTop()
            self.table.scrollToTop()
        ref = _ref(self.location)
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
        if self.location == RECENT:
            folders, recursive = self._roots(), True
        else:
            folders, recursive = [self.location], self.cfg.library_subfolders
        self._keep_selection = self.selected_paths() if keep else []
        self.status.setText("Listing…")
        self._listing_gen = self.lister.list(folders, recursive)

    def _on_listed(self, gen: int, items, complete: bool):
        if gen != self._listing_gen:
            return
        self.complete = complete
        self.model.set_items(items)
        if self.db is not None:
            self.model.set_tag_text(self.db.tags_for([i.path for i in items]))
        if getattr(self, "_keep_selection", None):
            self.select_paths(self._keep_selection)
        self._update_status()

    def _on_watched(self, gen: int, folders):
        if gen != self._listing_gen:
            return
        current = self._watcher.directories()
        if current:
            self._watcher.removePaths(current)
        if self.location != RECENT and folders:
            self._watcher.addPaths(list(folders))

    def ask_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Add a folder to the library",
                                                  self.location if self.location not in
                                                  (None, RECENT) else os.path.expanduser("~"))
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
        return [i.path for i in self.model.rows if not i.missing]

    def selected_items(self) -> list[FileItem]:
        rows = sorted({i.row() for i in self.grid.selectionModel().selectedIndexes()})
        return [self.model.rows[r] for r in rows if r < len(self.model.rows)]

    # --- tags and playlists (R22) ---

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
            self.location = None  # deleted: show the first folder instead
            self._load_tree()
            roots = self._roots()
            self.show_location(roots[0] if roots else RECENT)
            return
        self._load_tree()
        self._apply_view()
        if ref is not None:
            self._list(keep=True)
        else:
            self.model.set_tag_text(self.db.tags_for([i.path for i in self.model.items]))

    def _refresh_tag_filter(self):
        names = list(self.cfg.library_tag_filter) if self.db is not None else []
        self._tag_keys = self.db.paths_with_tags(names) if names else None
        for pill in self._pills:
            self.tag_row.removeWidget(pill)
            pill.deleteLater()
        self._pills = []
        for n, name in enumerate(names):
            pill = _tool(f"{name}  ✕", "Stop filtering by this tag")
            pill.setStyleSheet("QToolButton { background: rgba(76,141,255,0.28); "
                               "border-radius: 9px; padding: 1px 8px; }")
            pill.clicked.connect(lambda _=False, name=name: self.set_tag_filter(
                [x for x in self.cfg.library_tag_filter if x != name]))
            self.tag_row.insertWidget(1 + n, pill)
            self._pills.append(pill)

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

    def _tree_drop(self, location: str, paths: list[str]):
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

    def select_paths(self, paths: list[str]):
        selection = self.grid.selectionModel()
        selection.clearSelection()
        for path in paths:
            row = self.model.row_of_path(path)
            if row >= 0:
                selection.select(self.model.index(row, 0),
                                 selection.SelectionFlag.Select | selection.SelectionFlag.Rows)

    def _activated(self, _index):
        paths = self.selected_paths()
        if paths:
            self.add_requested.emit(paths)

    def add_all(self):
        if self.model.rows:
            self.add_requested.emit(self.shown_paths())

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

    def set_disk_delete(self, on: bool):
        self.disk_delete = on

    def set_destinations(self, items: list[tuple[str, str]]):
        self.destinations = list(items)

    def library_selection(self) -> list[str]:
        """Selected files when a file view has the keyboard focus (Ctrl+1…9 act on
        them then), else nothing."""
        view = self._view()
        return self.selected_paths() if view.hasFocus() else []

    def _send_menu(self, menu: QMenu, paths: list[str], copy: bool):
        sub = menu.addMenu("Copy to" if copy else "Move to")
        for i, (label, color) in enumerate(self.destinations):
            keys = f"\tCtrl+{'Shift+' if copy else ''}{i + 1}" if i < 9 else ""
            pm = QPixmap(12, 12)
            pm.fill(QColor(color))
            sub.addAction(QIcon(pm), f"{label}{keys}",
                          lambda i=i: self.send_requested.emit(paths, i, copy))
        if self.destinations:
            sub.addSeparator()
        sub.addAction("Manage destinations…", self.manage_destinations_requested.emit)

    def _file_menu(self, pos):
        view = self._view()
        index = view.indexAt(pos)
        if index.isValid() and not view.selectionModel().isSelected(index):
            view.selectionModel().select(
                index, view.selectionModel().SelectionFlag.ClearAndSelect
                | view.selectionModel().SelectionFlag.Rows)
        chosen = self.selected_items()
        paths = [i.path for i in chosen]
        menu = QMenu(self)
        if paths:
            missing = [i.path for i in chosen if i.missing]
            fresh = [p for p in paths if os.path.normcase(os.path.abspath(p)) not in self.on_wall
                     and p not in missing]
            add = menu.addAction("Add to wall\tEnter", lambda: self.add_requested.emit(fresh))
            add.setEnabled(bool(fresh))
            if not fresh:
                add.setToolTip("Already on the wall")
            menu.addAction("Play these in one tile",
                           lambda: self.play_folder_requested.emit(paths)).setEnabled(len(paths) > 1)
            if self.tagging is not None:
                menu.addSeparator()
                menu.addAction("Tags…\tT", lambda: self.tagging.edit_tags(paths))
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
                if len(missing) == 1:
                    menu.addAction("Locate…", lambda: self.locate(missing[0]))
            menu.addSeparator()
            menu.addAction("Show in Explorer", lambda: reveal_in_explorer(paths[0]))
            menu.addAction("Copy path", lambda: QApplication.clipboard().setText(
                "\n".join(os.path.normpath(p) for p in paths)))
            on_wall = [p for p in paths if _key(p) in self.on_wall]
            if on_wall:
                menu.addAction("Close on the wall", lambda: [
                    self.remove_from_wall_requested.emit(p) for p in on_wall])
            self._send_menu(menu, paths, copy=False)
            self._send_menu(menu, paths, copy=True)
            if self.disk_delete:
                menu.addAction("Delete file…\tShift+Del", lambda: self.delete_requested.emit(paths))
            menu.addSeparator()
        menu.addAction(self.play_button.text(), self.play_folder).setEnabled(bool(self.model.rows))
        menu.addAction("Add all to wall", self.add_all).setEnabled(bool(self.model.rows))
        menu.exec(view.viewport().mapToGlobal(pos))

    def _tree_menu(self, pos):
        item = self.tree.itemAt(pos)
        path = item.data(0, ROLE_PATH) if item is not None else None
        menu = QMenu(self)
        ref = _ref(path)
        if self.tagging is not None and (ref is not None or (path or "").startswith(GROUP)):
            if ref is not None and ref[0] == "playlist":
                pid = ref[1]
                self.tagging.playlist_items_menu(menu, pid,
                                                 lambda: [i.path for i in self.db.items(pid)])
            elif ref is not None:
                tid = ref[1]
                menu.addAction("Play in a tile", lambda: self.play_folder_requested.emit(
                    [i.path for i in self.db.tag_items(tid) if os.path.exists(i.path)]))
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
        if path and path != RECENT:
            menu.addAction("Show here", lambda: self.show_location(path))
            pinned = path in self.cfg.library_pinned
            menu.addAction("Unpin" if pinned else "Pin", lambda: self.set_pinned(path, not pinned))
            if path in self.cfg.library_roots:
                menu.addAction("Remove from library", lambda: self.remove_root(path))
            else:
                menu.addAction("Add as a library folder", lambda: self.add_root(path, show=False))
            menu.addAction("Show in Explorer", lambda: reveal_in_explorer(path))
            menu.addSeparator()
        menu.addAction("Open folder…", self.ask_folder)
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    def _update_status(self):
        n = len(self.model.rows)
        parts = []
        if self.location is None:
            parts.append("No folder chosen")
        else:
            parts.append(f"{n} file{'s' * (n != 1)}")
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
        self.service.shutdown()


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


def _tool(text: str, tip: str, checkable=False) -> QToolButton:
    b = QToolButton(text=text, toolTip=tip, checkable=checkable)
    b.setToolButtonStyle(Qt.ToolButtonTextOnly)
    b.setCursor(Qt.PointingHandCursor)
    return b

