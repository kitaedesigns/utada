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

from . import library
from .config import Config
from .library import (KIND_BADGES, KIND_FILTERS, KIND_LABELS, PROBED_FIELDS, RECENT_WINDOWS,
                      SORT_FIELDS, FileItem)
from .playlist import VIDEO
from .thumbs import ThumbService, file_key

log = logging.getLogger(__name__)

ACCENT = QColor(76, 141, 255)
PANEL = "#1c1c1e"
COLUMNS = ("name", "type", "duration", "resolution", "size", "modified", "created")
COLUMN_TITLES = {"name": "Name", "type": "Type", "duration": "Duration",
                 "resolution": "Resolution", "size": "Size", "modified": "Date modified",
                 "created": "Date created"}
PIXMAP_CACHE = 600  # thumbnails kept in memory
WATCH_LIMIT = 200  # folders watched for changes at once (subfolder mode)
RECENT = "::recent"  # the tree's Recent entry
ROLE_PATH = Qt.UserRole + 1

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

    def configure(self, field: str, descending: bool, kind: str, text: str, since):
        self.sort_field, self.descending = field, descending
        self.kind, self.text, self.since = kind, text, since
        self.apply()

    def apply(self):
        """Filter and sort again (keeps the views' selection by file)."""
        self.layoutAboutToBeChanged.emit()
        rows = library.filter_items(self.items, self.kind, self.text, self.since)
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
        return item.width is None and self.keys[item.path] not in self._no_info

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
        if key in self._asked_thumb or key in self._no_thumb:
            return
        self._asked_thumb.add(key)
        self.service.request_thumb(key, item.path, item.kind)

    def _ask_info(self, item: FileItem, urgent=True):
        key = self.keys[item.path]
        if key in self._asked_info and urgent is False:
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
            if column in ("duration", "resolution") and item.width is None:
                self._ask_info(item)  # List view: details for the rows on screen
            return _cell(item, column)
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
            return item.path
        if role == ROLE_PATH:
            return item.path
        if role == Qt.TextAlignmentRole and column in ("duration", "size"):
            return int(Qt.AlignRight | Qt.AlignVCenter)
        return None

    def flags(self, index):
        if not index.isValid():
            return Qt.NoItemFlags
        return Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsDragEnabled

    def mimeTypes(self):
        return ["text/uri-list"]

    def mimeData(self, indexes):
        paths = []
        for index in indexes:
            item = self.item(index.row())
            if item is not None and item.path not in paths:
                paths.append(item.path)
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(p) for p in paths])
        return data

    def supportedDragActions(self):
        return Qt.CopyAction

    def sort(self, column, order=Qt.AscendingOrder):
        self.sort_requested.emit(COLUMNS[column], order == Qt.DescendingOrder)


def _cell(item: FileItem, column: str) -> str:
    if column == "name":
        return item.name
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
                       "No preview" if self.model.thumb_failed(item) else "…")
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
                dirs.append(folder)
                if recursive:
                    dirs += _walk_dirs(folder, WATCH_LIMIT - len(dirs))
            if gen == self.generation:
                self.listed.emit(gen, items, complete)
                self.watched.emit(gen, dirs[:WATCH_LIMIT])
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
        self.lister = _Lister(self)
        self.lister.listed.connect(self._on_listed)
        self.lister.children.connect(self._on_children)
        self.lister.watched.connect(self._on_watched)
        self.location: str | None = None  # a folder, RECENT, or None
        self.complete = True
        self.on_wall: set[str] = set()  # normcased paths shown in tiles
        self.disk_delete = False  # Settings: "Enable delete-from-disk commands"
        self.destinations: list[tuple[str, str]] = []  # (label, color), plan 2.11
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
        self.tree = QTreeWidget()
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
        self.sort_box.setCurrentIndex(self.sort_box.findData(c.library_sort))
        self.order_button.setText("↓" if c.library_sort_desc else "↑")
        self.order_button.setToolTip("Descending (click for ascending)" if c.library_sort_desc
                                     else "Ascending (click for descending)")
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
        self.subfolders.setEnabled(self.location != RECENT)
        self.size_slider.blockSignals(True)
        self.size_slider.setValue(c.library_thumb)
        self.size_slider.blockSignals(False)
        self.size_slider.setVisible(c.library_view == "grid")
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
        """(field, descending) in effect: Recent always sorts newest first."""
        if self.cfg.library_recent_on or self.location == RECENT:
            return "modified", True
        return self.cfg.library_sort, self.cfg.library_sort_desc

    def _configure_model(self):
        field, desc = self._sort()
        recent = self.cfg.library_recent_on or self.location == RECENT
        since = library.recent_since(self.cfg.library_recent) if recent else None
        self.model.configure(field, desc, self.cfg.library_kind, self.search.text(), since)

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
        self.cfg.library_sort, self.cfg.library_sort_desc = field, descending
        self.cfg.library_recent_on = False
        self._changed()

    def _header_sort(self, field: str, descending: bool):
        if self.location == RECENT:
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

    def _folder_item(self, path: str, full_name=False) -> QTreeWidgetItem:
        name = os.path.basename(path.rstrip("\\/")) or path
        item = QTreeWidgetItem([name])
        item.setData(0, ROLE_PATH, path)
        item.setToolTip(0, path)
        item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)  # children load on expand
        return item

    def _expanded(self, item: QTreeWidgetItem):
        path = item.data(0, ROLE_PATH)
        if not path or path == RECENT or item.data(0, Qt.UserRole + 2):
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
        if path:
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
        return [i.path for i in self.model.rows]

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
        paths = self.selected_paths()
        menu = QMenu(self)
        if paths:
            fresh = [p for p in paths if os.path.normcase(os.path.abspath(p)) not in self.on_wall]
            add = menu.addAction("Add to wall\tEnter", lambda: self.add_requested.emit(fresh))
            add.setEnabled(bool(fresh))
            if not fresh:
                add.setToolTip("Already on the wall")
            menu.addAction("Play these in one tile",
                           lambda: self.play_folder_requested.emit(paths)).setEnabled(len(paths) > 1)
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
        menu.addAction("Play folder in a tile", self.play_folder).setEnabled(bool(self.model.rows))
        menu.addAction("Add all to wall", self.add_all).setEnabled(bool(self.model.rows))
        menu.exec(view.viewport().mapToGlobal(pos))

    def _tree_menu(self, pos):
        item = self.tree.itemAt(pos)
        path = item.data(0, ROLE_PATH) if item is not None else None
        menu = QMenu(self)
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

