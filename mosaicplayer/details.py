"""The right-hand Details panel (plan 2.14).

Top to bottom: details of the current file (a still preview and its facts),
the file's actions (Remove/Add to wall, Delete file, Show in Explorer), Send to
(Move/Copy, the destinations with their Ctrl+N keys, Pin a folder, "After
moving, show the next file"), a short hotkey list and the last few moves.

"Current" is decided by the window: the hovered tile; once the mouse leaves
the wall, the last viewed tile; or the file chosen in the library. The panel
only shows what it is given and says where it came from.
"""

from __future__ import annotations

import datetime
import os
from dataclasses import dataclass, field

from PySide6.QtCore import QEvent, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QFrame, QGridLayout, QHBoxLayout,
                               QLabel, QPushButton, QScrollArea, QSizePolicy, QSplitter,
                               QSplitterHandle, QVBoxLayout, QWidget)

from . import theme, thumbs
from .library import format_duration, format_size, media_kind
from .playlist import GIF, IMAGE, VIDEO

MIN_W = 240
MAX_W = 400
DEFAULT_W = 300
RECENT_SHOWN = 5
SOURCES = {
    "hovered": "Hovered tile",
    "last": "Last viewed tile",
    "library": "Selected in the library",
}
HOTKEYS = (
    ("Del", "Remove from the wall"),
    ("Shift+Del", "Delete file (Recycle Bin)"),
    ("Ctrl+E", "Show in Explorer"),
    ("Ctrl+1…9", "Move to a destination"),
    ("Ctrl+Shift+1…9", "Copy to a destination"),
    ("Ctrl+Z", "Undo"),
    ("Space", "Play / pause the tile"),
    ("Ctrl+B / Ctrl+I", "Library / details panel"),
    ("Ctrl+Shift+E", "Browse mode"),
    ("Ctrl+K", "Search"),
    ("F11", "Full screen"),
)


@dataclass
class Current:
    """What the panel shows: a file, where "current" came from, and its facts."""
    path: str
    source: str  # a SOURCES key
    on_wall: bool
    facts: list = field(default_factory=list)  # (label, value) rows


def file_facts(path: str, width=None, height=None, duration=None) -> list[tuple[str, str]]:
    """Facts known without playing the file (a library item's probe, if any)."""
    rows = []
    kind = media_kind(path)
    if width and height:
        rows.append(("Resolution", f"{width}×{height}"))
    if kind in (VIDEO, GIF) and duration:
        rows.append(("Duration", format_duration(duration)))
    try:
        st = os.stat(path)
        rows.append(("Size", format_size(st.st_size)))
        rows.append(("Modified", _date(st.st_mtime)))
    except OSError:
        rows.append(("Size", "file not found"))
    ext = os.path.splitext(path)[1].lstrip(".").upper()
    if ext:
        rows.append(("Format", ext))
    rows.append(("Location", os.path.dirname(path)))
    return rows


KIND_NAMES = {VIDEO: "Video", GIF: "Animated GIF", IMAGE: "Image"}


def _resolution_name(w: int, h: int) -> str:
    short = min(w, h)
    for edge, name in ((4320, "8K"), (2160, "4K"), (1440, "1440p"), (1080, "1080p"),
                       (720, "720p"), (480, "480p")):
        if short >= edge * 0.95:
            return name
    return ""


def item_facts(item, tags=()) -> list[tuple[str, str]]:
    """Everything the library knows about a file, for the middle-click card."""
    rows = [("Type", KIND_NAMES.get(item.kind, item.kind.capitalize()))]
    if item.width and item.height:
        name = _resolution_name(item.width, item.height)
        mp = item.width * item.height / 1e6
        extra = f"{name} · " if name and item.kind != IMAGE else ""
        rows.append(("Resolution", f"{item.width}×{item.height}  ({extra}{mp:.1f} MP)"))
    if item.kind in (VIDEO, GIF) and item.duration:
        rows.append(("Duration", format_duration(item.duration)))
    try:
        st = os.stat(item.path)
        size, modified, created = st.st_size, st.st_mtime, st.st_ctime
    except OSError:
        size = modified = created = None
        rows.append(("Size", "file not found"))
    if size is not None:
        rows.append(("Size", f"{format_size(size)}  ({size:,} bytes)"))
        if item.kind == VIDEO and item.duration:
            rows.append(("Bit rate", f"{size * 8 / item.duration / 1e6:.1f} Mb/s (average)"))
    ext = os.path.splitext(item.path)[1].lstrip(".").upper()
    if ext:
        rows.append(("Format", ext))
    if modified is not None:
        rows.append(("Modified", _date(modified)))
        rows.append(("Created", _date(created)))
    if tags:
        rows.append(("Tags", ", ".join(tags)))
    rows.append(("Location", os.path.dirname(item.path)))
    return rows


class InfoCard(QFrame):
    """A small popup with a file's picture and facts (middle-click in the library).
    Closes on any click elsewhere or Esc, like a menu."""

    WIDTH = 320

    def __init__(self, title: str, rows, pixmap: QPixmap | None = None, parent=None):
        super().__init__(parent, Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setObjectName("infocard")
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setStyleSheet(f"""
QFrame#infocard {{ background: {theme.RAISED}; border: 1px solid {theme.BORDER};
    border-radius: 10px; }}
QLabel {{ background: transparent; }}
QLabel#cardtitle {{ color: {theme.TEXT}; font-weight: 600; font-size: 13px; }}
QLabel#cardkey {{ color: {theme.FAINT}; }}
QLabel#cardvalue {{ color: {theme.TEXT}; }}
""")
        box = QVBoxLayout(self)
        box.setContentsMargins(12, 12, 12, 12)
        box.setSpacing(8)
        if pixmap is not None and not pixmap.isNull():
            picture = QLabel()
            picture.setAlignment(Qt.AlignCenter)
            w = self.WIDTH - 24
            picture.setPixmap(pixmap.scaled(w, int(w * 9 / 16), Qt.KeepAspectRatio,
                                            Qt.SmoothTransformation))
            box.addWidget(picture)
        heading = QLabel(title)
        heading.setObjectName("cardtitle")
        heading.setWordWrap(True)
        heading.setTextInteractionFlags(Qt.TextSelectableByMouse)
        box.addWidget(heading)
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(4)
        self.rows = list(rows)
        for i, (key, value) in enumerate(self.rows):
            k = QLabel(key)
            k.setObjectName("cardkey")
            k.setAlignment(Qt.AlignRight | Qt.AlignTop)
            v = QLabel(value)
            v.setObjectName("cardvalue")
            v.setWordWrap(True)
            v.setTextInteractionFlags(Qt.TextSelectableByMouse)
            grid.addWidget(k, i, 0)
            grid.addWidget(v, i, 1)
        grid.setColumnStretch(1, 1)
        box.addLayout(grid)
        self.setFixedWidth(self.WIDTH)

    def popup(self, at):
        """Show near ``at`` (global), kept on its screen."""
        self.adjustSize()
        screen = QGuiApplication.screenAt(at) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        x = min(max(at.x() + 12, area.left()), area.right() - self.width())
        y = min(max(at.y() + 12, area.top()), area.bottom() - self.height())
        self.move(x, y)
        self.show()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)


def tile_facts(tile) -> list[tuple[str, str]]:
    """Facts of a file playing on the wall: what mpv reports, plus the file's own."""
    e = tile.entry
    w, h = tile.size
    duration = getattr(tile, "duration", None)
    rows = file_facts(e.path, w, h, duration)
    fmt = next((i for i, (k, _) in enumerate(rows) if k == "Format"), None)
    codec = getattr(tile, "video_codec", None)
    if fmt is not None and codec:
        rows[fmt] = ("Format", f"{rows[fmt][1]} · {codec}")
    at = fmt + 1 if fmt is not None else len(rows) - 1
    extra = []
    fps = getattr(tile, "_fps", None)
    if e.kind in (VIDEO, GIF) and fps:
        extra.append(("Frame rate", f"{fps:.3g} fps"))
    if e.kind == VIDEO:
        has_audio = getattr(tile, "has_audio", None)
        if has_audio is False:
            extra.append(("Audio", "none"))
        elif has_audio:
            extra.append(("Audio", getattr(tile, "audio_codec", None) or "yes"))
        if tile.software_fallback:
            path = "software (the GPU could not decode it)"
        else:
            path = "hardware (GPU)" if tile.on_gpu else "software (CPU)"
        extra.append(("Decoding", path))
    return rows[:at] + extra + rows[at:]


def _drop(layout, widget: QWidget):
    """Out of the layout and out of sight now (deleteLater waits for the loop)."""
    layout.removeWidget(widget)
    widget.hide()
    widget.deleteLater()


def _date(t: float) -> str:
    return datetime.datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M")


date_text = _date


def _heading(text: str) -> QLabel:
    label = QLabel(text.upper())
    font = QFont(label.font())
    font.setPixelSize(11)
    font.setWeight(QFont.DemiBold)
    font.setLetterSpacing(QFont.AbsoluteSpacing, 0.6)
    label.setFont(font)
    label.setStyleSheet(f"color: {theme.FAINT}; padding-top: 14px;")
    return label


def _hairline() -> QFrame:
    line = QFrame()
    line.setFixedHeight(1)
    line.setStyleSheet(f"background: {theme.BORDER};")
    return line


def _key_badge(text: str) -> QLabel:
    badge = QLabel(text)
    badge.setStyleSheet(f"color: {theme.MUTED}; background: {theme.FIELD};"
                        " border-radius: 4px; padding: 1px 5px; font-size: 11px;")
    badge.setAttribute(Qt.WA_TransparentForMouseEvents)
    return badge


class _ActionButton(QPushButton):
    """An icon, a label and the hotkey on the right."""

    def __init__(self, icon: str, text: str, key: str, danger=False):
        super().__init__()
        self.setCursor(Qt.PointingHandCursor)
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 0, 8, 0)
        row.setSpacing(8)
        self.icon_label = QLabel()
        self.icon_label.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.text_label = QLabel(text)
        self.text_label.setAttribute(Qt.WA_TransparentForMouseEvents)
        row.addWidget(self.icon_label)
        row.addWidget(self.text_label, 1)
        self.badge = _key_badge(key)
        row.addWidget(self.badge)
        self._icon = icon
        self._danger = danger
        self.setFixedHeight(32)
        self.setStyleSheet("text-align: left;")
        self._paint_icon()

    def set_text(self, text: str, icon: str | None = None, key: str | None = None):
        self.text_label.setText(text)
        if key is not None:
            self.badge.setText(key)
        if icon:
            self._icon = icon
            self._paint_icon()

    def _paint_icon(self):
        color = theme.DANGER if self._danger and self.isEnabled() else (
            theme.TEXT if self.isEnabled() else theme.FAINT)
        self.icon_label.setPixmap(theme.icon(self._icon, color).pixmap(16, 16))
        self.text_label.setStyleSheet(f"color: {color};")

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.EnabledChange:
            self._paint_icon()


class DetailsPanel(QScrollArea):
    add_requested = Signal(list)
    remove_requested = Signal(str)
    delete_requested = Signal(list)
    reveal_requested = Signal(str)
    send_requested = Signal(list, int, bool)  # paths, destination index, copy
    pin_requested = Signal()
    recent_requested = Signal()
    advance_changed = Signal(bool)

    def __init__(self, config, service: thumbs.ThumbService | None = None, parent=None):
        super().__init__(parent)
        self.cfg = config
        self.service = service
        self.current: Current | None = None
        self._thumb_key = ""
        self.setObjectName("details")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setMinimumWidth(MIN_W)
        self.setMaximumWidth(MAX_W)
        self.setStyleSheet(f"#details, #details > QWidget > QWidget {{ background: {theme.PANEL}; }}")
        body = QWidget()
        body.setObjectName("detailsBody")
        self.setWidget(body)
        col = self.column = QVBoxLayout(body)
        col.setContentsMargins(16, 10, 16, 16)
        col.setSpacing(6)

        # 1. details
        top = QHBoxLayout()
        top.addWidget(_heading("Details"))
        top.addStretch(1)
        self.source = QLabel("")
        self.source.setStyleSheet(f"color: {theme.ACCENT}; padding-top: 14px; font-size: 11px;")
        top.addWidget(self.source)
        col.addLayout(top)
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setMinimumHeight(120)
        self.preview.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.preview.setStyleSheet(f"background: {theme.BG}; border-radius: 8px;"
                                   f" color: {theme.FAINT};")
        col.addWidget(self.preview)
        self.name = QLabel("")
        self.name.setWordWrap(True)
        self.name.setTextInteractionFlags(Qt.TextSelectableByMouse)
        bold = QFont(self.name.font())
        bold.setPixelSize(14)
        bold.setWeight(QFont.DemiBold)
        self.name.setFont(bold)
        col.addWidget(self.name)
        self.facts = QGridLayout()
        self.facts.setHorizontalSpacing(12)
        self.facts.setVerticalSpacing(3)
        self.facts.setColumnStretch(1, 1)
        col.addLayout(self.facts)
        self._fact_labels: list[QLabel] = []
        self._rows: list = []

        # 2. actions
        col.addSpacing(6)
        self.wall_button = _ActionButton("x", "Remove from wall", "Del")
        self.wall_button.clicked.connect(self._wall_clicked)
        self.delete_button = _ActionButton("trash", "Delete file", "Shift+Del", danger=True)
        self.delete_button.clicked.connect(
            lambda: self.current and self.delete_requested.emit([self.current.path]))
        self.reveal_button = _ActionButton("folder", "Show in Explorer", "Ctrl+E")
        self.reveal_button.clicked.connect(
            lambda: self.current and self.reveal_requested.emit(self.current.path))
        for b in (self.wall_button, self.delete_button, self.reveal_button):
            col.addWidget(b)

        # 3. send to
        col.addWidget(_hairline())
        head = QHBoxLayout()
        head.addWidget(_heading("Send to"))
        head.addStretch(1)
        self.move_mode = QPushButton("Move")
        self.copy_mode = QPushButton("Copy")
        group = QButtonGroup(self)
        for i, b in enumerate((self.move_mode, self.copy_mode)):
            b.setCheckable(True)
            b.setFixedHeight(24)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton { padding: 0 10px; border-radius: 6px; margin-top: 12px; }"
                f"QPushButton:checked {{ background: {theme.ACCENT_SOFT}; color: {theme.TEXT}; }}")
            group.addButton(b, i)
            head.addWidget(b)
        self.move_mode.setChecked(True)
        group.idToggled.connect(lambda *_: self._sync_send_labels())
        col.addLayout(head)
        self.send_line = QLabel("")
        self.send_line.setWordWrap(True)
        self.send_line.setStyleSheet(f"color: {theme.MUTED};")
        col.addWidget(self.send_line)
        self.dest_box = QVBoxLayout()
        self.dest_box.setSpacing(2)
        col.addLayout(self.dest_box)
        self._dest_buttons: list[QPushButton] = []
        self.pin_button = QPushButton(theme.icon("plus", theme.TEXT), "Pin a folder…")
        self.pin_button.setCursor(Qt.PointingHandCursor)
        self.pin_button.clicked.connect(self.pin_requested)
        col.addWidget(self.pin_button, 0, Qt.AlignLeft)
        self.advance = QCheckBox("After moving, show the next file")
        self.advance.setToolTip("In Next mode, a tile whose file was moved or deleted "
                                "goes on to the next file in its folder.")
        self.advance.setChecked(config.advance_after_move)
        self.advance.toggled.connect(self.advance_changed)
        col.addWidget(self.advance)

        # 4. hotkeys
        col.addWidget(_hairline())
        col.addWidget(_heading("Hotkeys"))
        keys = QGridLayout()
        keys.setHorizontalSpacing(10)
        keys.setVerticalSpacing(3)
        for i, (key, what) in enumerate(HOTKEYS):
            keys.addWidget(_key_badge(key), i, 0, Qt.AlignLeft)
            label = QLabel(what)
            label.setStyleSheet(f"color: {theme.MUTED};")
            keys.addWidget(label, i, 1)
        keys.setColumnStretch(1, 1)
        col.addLayout(keys)

        # 5. recent moves
        col.addWidget(_hairline())
        col.addWidget(_heading("Recent moves"))
        self.recent = QLabel("")
        self.recent.setWordWrap(True)
        self.recent.setTextFormat(Qt.PlainText)
        self.recent.setStyleSheet(f"color: {theme.MUTED};")
        col.addWidget(self.recent)
        self.recent_button = QPushButton("All recent moves…")
        self.recent_button.setCursor(Qt.PointingHandCursor)
        self.recent_button.clicked.connect(self.recent_requested)
        col.addWidget(self.recent_button, 0, Qt.AlignLeft)
        col.addStretch(1)

        self._dests: list = []
        self._disk_delete = False
        if service is not None:
            service.thumb_ready.connect(self._on_thumb)
        self.show_current(None)

    # --- what is shown -----------------------------------------------------------

    @property
    def copy(self) -> bool:
        return self.copy_mode.isChecked()

    def show_current(self, current: Current | None):
        same = (current is not None and self.current is not None
                and current.path == self.current.path)
        self.current = current
        has = current is not None
        self.source.setText(SOURCES.get(current.source, "") if has else "")
        self.name.setText(os.path.basename(current.path) if has else
                          "Hover a tile or pick a file in the library")
        self._set_facts(current.facts if has else [])
        if not same:
            self._set_preview(current.path if has else "")
        on_wall = not has or current.on_wall
        self.wall_button.set_text("Remove from wall" if on_wall else "Add to wall",
                                  "x" if on_wall else "plus", "Del" if on_wall else "Enter")
        self.wall_button.setEnabled(has)
        self.reveal_button.setEnabled(has)
        self._sync_delete()
        self._sync_send_labels()

    def _set_facts(self, rows):
        if rows == self._rows:
            return  # refreshed every second: rebuild only on a change
        self._rows = list(rows)
        for label in self._fact_labels:
            _drop(self.facts, label)
        self._fact_labels = []
        for i, (k, v) in enumerate(rows):
            key = QLabel(k)
            key.setStyleSheet(f"color: {theme.FAINT};")
            value = QLabel(v)
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextSelectableByMouse)
            value.setStyleSheet(f"color: {theme.TEXT};")
            self.facts.addWidget(key, i, 0, Qt.AlignTop)
            self.facts.addWidget(value, i, 1)
            self._fact_labels += [key, value]

    def fact(self, label: str) -> str | None:
        """The value shown for ``label`` (for tests)."""
        for k, v in zip(self._fact_labels[::2], self._fact_labels[1::2]):
            if k.text() == label:
                return v.text()
        return None

    def _set_preview(self, path: str):
        self._thumb_key = ""
        self.preview.setPixmap(QPixmap())
        self.preview.setText("")
        if not path:
            return
        try:
            st = os.stat(path)
        except OSError:
            self.preview.setText("Not found")
            return
        kind = media_kind(path)
        key = thumbs.file_key(path, st.st_mtime, st.st_size)
        self._thumb_key = key
        if self.service is None or kind is None:
            return
        cache = self.service.cache
        if cache.has_thumb(key) and os.path.isfile(cache.jpg_path(key)):
            self._show_image(QImage(cache.jpg_path(key)))
        else:
            self.preview.setText("…")
            self.service.request_thumb(key, path, kind)

    def _on_thumb(self, key: str, image):
        if key == self._thumb_key:
            if image is None or image.isNull():
                self.preview.setText("No preview")
            else:
                self._show_image(image)

    def _show_image(self, image: QImage):
        if image.isNull():
            return
        ratio = self.devicePixelRatioF()
        w = max(1, self.viewport().width() - 32)
        h = min(int(w * image.height() / max(1, image.width())), 260)
        self.preview.setFixedHeight(max(120, h))
        pix = QPixmap.fromImage(image).scaled(
            QSize(int(w * ratio), int(h * ratio)), Qt.KeepAspectRatio,
            Qt.SmoothTransformation)
        pix.setDevicePixelRatio(ratio)
        self.preview.setText("")
        self.preview.setPixmap(pix)

    # --- actions -----------------------------------------------------------------

    def _wall_clicked(self):
        c = self.current
        if c is None:
            return
        if c.on_wall:
            self.remove_requested.emit(c.path)
        else:
            self.add_requested.emit([c.path])

    def set_disk_delete(self, on: bool):
        self._disk_delete = on
        self._sync_delete()

    def _sync_delete(self):
        self.delete_button.setEnabled(self.current is not None)
        self.delete_button.setToolTip(
            "Send the file to the Recycle Bin (asks first)" if self._disk_delete else
            "Send the file to the Recycle Bin. Deleting is off in Settings: "
            "you'll be asked to turn it on.")

    def set_destinations(self, dests: list):
        """``dests``: (label, color, path, problem) for each pinned folder."""
        self._dests = list(dests)
        for b in self._dest_buttons:
            _drop(self.dest_box, b)
        self._dest_buttons = []
        for i, (label, color, path, problem) in enumerate(self._dests):
            b = QPushButton()
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedHeight(30)
            b.setToolTip(f"{path} ({problem})" if problem else path)
            row = QHBoxLayout(b)
            row.setContentsMargins(10, 0, 8, 0)
            row.setSpacing(8)
            dot = QLabel()
            dot.setFixedSize(10, 10)
            dot.setStyleSheet(f"background: {color}; border-radius: 5px;")
            text = QLabel(label + ("  ⚠" if problem else ""))
            for w in (dot, text):
                w.setAttribute(Qt.WA_TransparentForMouseEvents)
            row.addWidget(dot)
            row.addWidget(text, 1)
            if i < 9:
                b.badge = _key_badge("")
                row.addWidget(b.badge)
            b.clicked.connect(lambda _=False, i=i: self._send(i))
            self.dest_box.addWidget(b)
            self._dest_buttons.append(b)
        if not self._dests:
            empty = QLabel("No folders pinned yet.")
            empty.setStyleSheet(f"color: {theme.FAINT};")
            self.dest_box.addWidget(empty)
            self._dest_buttons.append(empty)
        self._sync_send_labels()

    def _send(self, index: int):
        if self.current is not None:
            self.send_requested.emit([self.current.path], index, self.copy)

    def _sync_send_labels(self):
        verb = "Copy" if self.copy else "Move"
        self.send_line.setText(f"{verb} {os.path.basename(self.current.path)} to:"
                               if self.current else f"{verb} the current file to:")
        for i, b in enumerate(self._dest_buttons):
            if hasattr(b, "badge"):
                b.badge.setText(f"Ctrl+{'Shift+' if self.copy else ''}{i + 1}")
            b.setEnabled(self.current is not None)

    def set_recent(self, moves: list):
        lines = []
        for m in moves[:RECENT_SHOWN]:
            verb = "copied" if m.copy else "moved"
            mark = " (undone)" if m.undone else ""
            lines.append(f"{os.path.basename(m.source)} {verb} to "
                         f"{os.path.basename(os.path.dirname(m.target)) or m.target}{mark}")
        self.recent.setText("\n".join(lines) or "Nothing moved yet.")
        self.recent_button.setVisible(bool(moves))


# --- the panels' edges ------------------------------------------------------------

class EdgeTab(QWidget):
    """A small chevron tab on an inner edge of the wall: faint until hovered,
    pointing the way its panel will move when clicked."""

    clicked = Signal()
    W, H = 14, 44

    def __init__(self, side: str, parent=None):
        super().__init__(parent)
        self.side = side  # "left" (the library) or "right" (the details panel)
        self.open = False
        self.hot = False
        self.setFixedSize(self.W, self.H)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self._sync_tip()

    def set_open(self, on: bool):
        if on != self.open:
            self.open = on
            self._sync_tip()
            self.update()

    def _sync_tip(self):
        what = "library (Ctrl+B)" if self.side == "left" else "details panel (Ctrl+I)"
        self.setToolTip(("Hide the " if self.open else "Show the ") + what)

    def pointing(self) -> str:
        """"left" or "right": an open left panel moves left to close, and so on."""
        if self.side == "left":
            return "left" if self.open else "right"
        return "right" if self.open else "left"

    def place(self):
        parent = self.parentWidget()
        if parent is None:
            return
        y = (parent.height() - self.H) // 2
        self.move(0 if self.side == "left" else parent.width() - self.W, y)
        self.raise_()

    def enterEvent(self, event):
        self.hot = True
        self.update()

    def leaveEvent(self, event):
        self.hot = False
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect())
        # Rounded on the wall's side only: it grows out of the edge.
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(40, 40, 46, 230 if self.hot else 90))
        p.drawRoundedRect(r.adjusted(-6 if self.side == "left" else 0, 0,
                                     6 if self.side == "right" else 0, 0), 6, 6)
        color = QColor(244, 244, 245, 255 if self.hot else 120)
        theme.draw_icon(p, f"chevron-{self.pointing()}",
                        QRectF(0, (self.H - self.W) / 2, self.W, self.W), color)
        p.end()


class _Handle(QSplitterHandle):
    def mouseDoubleClickEvent(self, event):
        self.splitter().handle_reset.emit(self.splitter().indexOf(self))


class PanelSplitter(QSplitter):
    """The body's splitter; double-clicking a divider asks for its default width."""

    handle_reset = Signal(int)  # the index of the widget right of the handle

    def createHandle(self):
        return _Handle(self.orientation(), self)
