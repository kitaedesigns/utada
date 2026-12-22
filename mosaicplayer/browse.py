"""Browse mode (2.14): the library fills the window as a big thumbnail grid and
the file you pick plays on the right. Mosaic Wall mode (``PLAYBACK``) is the video wall.

``ModeSwitch`` is the Mosaic Wall / Browse toggle in the middle of the menu bar.
``PreviewPane`` plays one file with its own canvas (the same GPU path as the
wall, so it costs one player), with its details and a few actions under it.
"""

from __future__ import annotations

import os

from PySide6.QtCore import QEvent, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout,
                               QWidget)

from . import theme
from .options import LOOP, STOP
from .playlist import VIDEO, Entry, media_kind

PLAYBACK = "playback"
BROWSE = "browse"
MODES = (PLAYBACK, BROWSE)
LABELS = {PLAYBACK: "Mosaic Wall", BROWSE: "Browse"}  # (renamed from "Playback", 2026-12-13)
ICONS = {PLAYBACK: "grid", BROWSE: "image"}


class ModeSwitch(QWidget):
    """A two-way segmented control: Mosaic Wall | Browse."""

    changed = Signal(str)

    SEG_W = 118
    H = 26

    def __init__(self, parent=None):
        super().__init__(parent)
        self.mode = PLAYBACK
        self._hot: str | None = None
        self.setMouseTracking(True)
        self.setFixedSize(2 * self.SEG_W + 4, self.H)
        self.setCursor(Qt.PointingHandCursor)
        self._font = QFont(self.font())
        self._font.setPointSizeF(9.0)
        self._font.setWeight(QFont.DemiBold)

    def set_mode(self, mode: str):
        if mode in MODES and mode != self.mode:
            self.mode = mode
            self.update()

    def segment(self, mode: str) -> QRectF:
        i = MODES.index(mode)
        return QRectF(2 + i * self.SEG_W, 2, self.SEG_W, self.H - 4)

    def mode_at(self, x: float) -> str:
        return MODES[0] if x < self.width() / 2 else MODES[1]

    def mouseMoveEvent(self, event):
        hot = self.mode_at(event.position().x())
        if hot != self._hot:
            self._hot = hot
            self.update()

    def leaveEvent(self, _event):
        self._hot = None
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            mode = self.mode_at(event.position().x())
            if mode != self.mode:
                self.set_mode(mode)
                self.changed.emit(mode)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        outer = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(QColor(theme.BORDER), 1))
        p.setBrush(QColor(theme.FIELD))
        p.drawRoundedRect(outer, outer.height() / 2, outer.height() / 2)
        p.setFont(self._font)
        for mode in MODES:
            r = self.segment(mode)
            on = mode == self.mode
            if on:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(theme.RAISED).lighter(150))
                p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
            elif mode == self._hot:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(theme.FIELD_HOVER))
                p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
            color = QColor(theme.TEXT if on else theme.MUTED)
            fm = p.fontMetrics()
            text = LABELS[mode]
            w = 14 + 6 + fm.horizontalAdvance(text)
            x = r.center().x() - w / 2
            theme.draw_icon(p, ICONS[mode], QRectF(x, r.center().y() - 7, 14, 14), color)
            p.setPen(color)
            p.drawText(QRectF(x + 20, r.top(), w, r.height()), Qt.AlignVCenter | Qt.AlignLeft,
                       text)
        p.end()


class ElidedLabel(QLabel):
    """One line that ends in "…" when it doesn't fit (it can shrink to nothing)."""

    def __init__(self, text="", parent=None, fill=True):
        super().__init__(text, parent)
        # fill: take the room left; else as wide as the text, shrinking when short of room.
        self.setSizePolicy(QSizePolicy.Ignored if fill else QSizePolicy.Preferred,
                           QSizePolicy.Preferred)

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())

    def paintEvent(self, event):
        p = QPainter(self)
        p.setPen(self.palette().color(self.foregroundRole()))
        text = self.fontMetrics().elidedText(self.text(), Qt.ElideMiddle, self.width())
        p.drawText(self.rect(), Qt.AlignVCenter | Qt.AlignLeft, text)
        p.end()


class PreviewPane(QWidget):
    """One file, playing. Its name and facts (``info_left``) and its actions
    (``info_right``) go in the footer, either side of the controls
    that the window shows in the footer while browsing."""

    add_requested = Signal(list)
    info_changed = Signal()  # the name or facts changed (the footer lays them out)
    cut_requested = Signal(str)  # open in LosslessCut
    clip_requested = Signal()  # save the clip's parts (I/O) as one video
    delete_requested = Signal(list)

    def __init__(self, config, parent=None):
        super().__init__(parent)
        from .canvas import Canvas
        self.setObjectName("preview")
        self.setStyleSheet(f"#preview {{ background: {theme.BG}; }}")
        self.path = ""
        self.config = config
        self.canvas = Canvas(config, self)
        self.canvas.full_width_bars = True  # the timeline spans the whole video
        self.canvas.never_crop = True  # the whole picture, even with cropping on for the wall
        self.canvas.sticky_bars = True  # its controls stay at the bottom centre
        self.canvas.setMinimumSize(QSize(200, 150))
        self.info_left = QWidget()  # name and facts, ending next to the controls
        self.info_right = QWidget()  # the file's buttons, after the controls
        self.info_right.setObjectName("previewinfo")
        self.info_right.setStyleSheet(
            "#previewinfo QPushButton { padding: 3px 10px; min-height: 16px; }")
        self.info_parts = (self.info_left, self.info_right)
        self.name = ElidedLabel("Pick a file to preview it here", fill=False)
        bold = QFont(self.name.font())
        bold.setWeight(QFont.DemiBold)
        self.name.setFont(bold)
        self.details = ElidedLabel("", fill=False)
        self.details.setStyleSheet(f"color: {theme.MUTED};")
        self.loop_button = QPushButton(theme.icon("repeat", theme.TEXT), "Loop")
        self.loop_button.setCheckable(True)
        self.loop_button.setChecked(bool(config.browse_loop))
        self.loop_button.setToolTip("On: the video plays again from the start. Off: it stops "
                                    "at the end.")
        self.loop_button.toggled.connect(self.set_loop)
        self.add_button = QPushButton(theme.icon("plus", theme.TEXT), "Add to wall")
        self.add_button.clicked.connect(lambda: self.path and self.add_requested.emit([self.path]))
        # The clip marked with I and O (its parts), saved beside the video.
        self.clip_button = QPushButton(theme.icon("scissors", theme.TEXT), "Save clip")
        self.clip_button.setToolTip("Mark the parts to keep with I (start) and O (end), then "
                                    "save them as one video beside this one (Shift+O). "
                                    "Nothing is re-encoded.")
        self.clip_button.clicked.connect(lambda: self.path and self.clip_requested.emit())
        self.cut_button = QPushButton(theme.icon("external", theme.TEXT), "LosslessCut")
        self.cut_button.setToolTip("Open this file in LosslessCut")
        self.cut_button.clicked.connect(lambda: self.path and self.cut_requested.emit(self.path))
        self.delete_button = QPushButton(theme.icon("trash", theme.DANGER), "Delete")
        self.delete_button.clicked.connect(
            lambda: self.path and self.delete_requested.emit([self.path]))
        row = QHBoxLayout(self.info_left)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        row.addStretch(1)
        row.addWidget(self.name)
        row.addSpacing(8)
        row.addWidget(self.details)
        row = QHBoxLayout(self.info_right)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        # Loop is the footer's mode button in Browse; this one only keeps the state.
        self.loop_button.setParent(self)
        self.loop_button.hide()
        self._buttons = (self.add_button, self.clip_button, self.cut_button, self.delete_button)
        self._labels = {b: b.text() for b in self._buttons}
        self._tips = {b: b.toolTip() for b in self._buttons}
        for b in self._buttons:
            row.addWidget(b)
        row.addStretch(1)
        self.info_right.installEventFilter(self)  # narrow: icons only (see eventFilter)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(self.canvas, 1)
        self._set_buttons()

    def eventFilter(self, obj, event):
        if obj is self.info_right and event.type() == QEvent.Resize:
            self._fit_buttons(event.size().width())
        return False

    def _fit_buttons(self, width: int):
        """With their names when they fit beside the controls; else icons only
        (the name moves to the tooltip)."""
        for b in self._buttons:
            b.setText(self._labels[b])
        needed = sum(b.sizeHint().width() for b in self._buttons) + 8 * (len(self._buttons) - 1)
        compact = needed > width
        for b in self._buttons:
            label, tip = self._labels[b], self._tips[b]
            b.setText("" if compact else label)
            b.setToolTip((f"{label}\n\n{tip}" if tip else label) if compact else tip)

    def _set_buttons(self):
        for b in self._buttons:
            b.setEnabled(bool(self.path))
        self.clip_button.setVisible(media_kind(self.path) == VIDEO if self.path else True)

    def set_clip_parts(self, count: int):
        """How many parts the clip has so far (on the Save clip button)."""
        label = f"Save clip ({count} part{'s' * (count != 1)})" if count else "Save clip"
        if self._labels[self.clip_button] != label:
            self._labels[self.clip_button] = label
            self._fit_buttons(self.info_right.width())
            self.info_changed.emit()

    def show_file(self, path: str, details: str = ""):
        """Play ``path`` here (replacing what was shown); "" clears the pane."""
        c = self.canvas
        if path == self.path:
            self.details.setText(details or self.details.text())
            self.info_changed.emit()
            return
        self.path = path
        self.set_clip_parts(0)  # (a new file: no parts marked)
        if not path:
            c.remove_tiles(list(c.tiles))
            self.name.setText("Pick a file to preview it here")
            self.details.setText("")
        else:
            self.name.setText(os.path.basename(path))
            self.details.setText(details)
            if c.tiles:
                c.replace_tile(c.tiles[0], path)
                c.tiles[0].set_paused(False)  # a file you pick plays, even after a pause
            else:
                # Heard, like a new tile (unless new tiles start muted).
                c.add_entries([Entry(path, muted=self.config.autoplay_audio == "none")])
            self._apply_loop()
            if c.tiles:
                c.show_bar(c.tiles[0])  # and stay up (sticky_bars)
        self._set_buttons()
        self.info_changed.emit()

    def set_loop(self, on: bool):
        """The Loop toggle: loop the preview, or stop at its end (remembered)."""
        if self.loop_button.isChecked() != on:
            self.loop_button.setChecked(on)  # comes back here through toggled
            return
        self.config.browse_loop = on
        self.config.save()
        self._apply_loop()

    def _apply_loop(self):
        for t in self.canvas.tiles:
            t.set_end_action(LOOP if self.config.browse_loop else STOP)
        self.canvas.update()

    def stop(self):
        """Leaving Browse mode: close the player."""
        self.show_file("")

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.EnabledChange:
            self._set_buttons()
