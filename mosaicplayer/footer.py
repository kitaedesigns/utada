"""The footer strip under the wall (plan 2.14). So far it holds the Library
button (plan 2.7), the master volume (plan 2.5) and, on the right, the window
buttons: Maximize and Full screen (plan 2.6). It stays visible in full screen, so the buttons can undo it."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen
from PySide6.QtWidgets import QToolTip, QWidget

from . import hoverbar
from .audio import MasterAudio
from .winmode import FULLSCREEN, MAXIMIZED, NORMAL

HEIGHT = 40
PAD = 10
BTN = 28.0
SLIDER_W = 120.0
LABEL = "Master"
WIDEST_LEVEL = "100% (muted)"  # the readout's box fits this
BACKGROUND = QColor(22, 22, 24)
EDGE = QColor(255, 255, 255, 20)
ACTIVE = QColor(76, 141, 255, 70)  # the accent, as a soft tint behind an active toggle
WHEEL_STEP = 0.05

TIPS = {
    "library": "Show the library (Ctrl+B)",
    "mute": "Mute all sound (Ctrl+M)",
    "volume": "Master volume: scales every tile (Ctrl+Up / Ctrl+Down)",
    "maximize": "Maximize (F10)",
    "fullscreen": "Full screen (F11)",
    "clear": "Close every tile (Ctrl+Shift+Del); Ctrl+Z brings them back",
    "mode": "When files end, in every tile: Loop, Next or Stop (click to change). "
            "A tile's own mode button overrides it.",
}
CLEAR_LABEL = "Clear all"
ACTIVE_TIPS = {
    "library": "Hide the library (Ctrl+B)",
    "maximize": "Restore the previous size (F10)",
    "fullscreen": "Leave full screen (F11 or Esc)",
}


class Footer(QWidget):
    maximize_clicked = Signal()
    fullscreen_clicked = Signal()
    library_clicked = Signal()
    clear_clicked = Signal()
    mode_clicked = Signal()  # cycle the end mode for all tiles (plan 2.13)

    def __init__(self, master: MasterAudio, parent=None):
        super().__init__(parent)
        self.master = master
        self.mode = NORMAL
        self.library_open = False
        self.has_tiles = False  # "Clear all" is greyed out on an empty wall
        self.end_mode = hoverbar.LOOP
        self.setFixedHeight(HEIGHT)
        # Never so narrow that the window buttons cover the readout.
        self.setMinimumWidth(int(self.controls()["mode"].right() + 2 * BTN + 4 + 2 * PAD
                                 + self._clear_width() + 12))
        self.setMouseTracking(True)
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self._hot: str | None = None
        self._dragging = False
        master.changed.connect(self.update)

    # --- geometry -------------------------------------------------------------

    def _font(self) -> QFont:
        font = QFont(self.font())
        font.setPixelSize(12)
        return font

    def controls(self) -> dict[str, QRectF]:
        """name -> rect: "library", "label", "mute", "volume" (the slider's hit
        area), "level" (readout), "maximize", "fullscreen"."""
        metrics = QFontMetricsF(self._font())
        y = (HEIGHT - BTN) / 2
        library = QRectF(PAD, y, BTN, BTN)
        label = QRectF(library.right() + 12, 0, metrics.horizontalAdvance(LABEL) + 2, HEIGHT)
        x = label.right() + 8
        mute = QRectF(x, y, BTN, BTN)
        volume = QRectF(mute.right() + 4, y, SLIDER_W, BTN)
        level = QRectF(volume.right() + 6, y, metrics.horizontalAdvance(WIDEST_LEVEL) + 4, BTN)
        mode = QRectF(level.right() + 12, y, BTN + metrics.horizontalAdvance("All: Loop") + 12,
                      BTN)
        fullscreen = QRectF(self.width() - PAD - BTN, y, BTN, BTN)
        maximize = QRectF(fullscreen.left() - 4 - BTN, y, BTN, BTN)
        width = self._clear_width()
        clear = QRectF(maximize.left() - 12 - width, y, width, BTN)
        return {"library": library, "label": label, "mute": mute, "volume": volume, "level": level,
                "mode": mode, "clear": clear, "maximize": maximize, "fullscreen": fullscreen}

    def _clear_width(self) -> float:
        return QFontMetricsF(self._font()).horizontalAdvance(CLEAR_LABEL) + 18

    def set_end_mode(self, mode: str):
        if mode != self.end_mode:
            self.end_mode = mode
            self.update()

    def set_has_tiles(self, on: bool):
        if on != self.has_tiles:
            self.has_tiles = on
            self.update()

    def _control_at(self, pos: QPointF) -> str | None:
        for name, r in self.controls().items():
            if name not in ("level", "label") and r.contains(pos) and (
                    name != "clear" or self.has_tiles):
                return name
        return None

    def set_mode(self, mode: str):
        if mode != self.mode:
            self.mode = mode
            self._hot = None  # the buttons moved away from under the mouse
            self.update()

    def set_library_open(self, on: bool):
        if on != self.library_open:
            self.library_open = on
            self.update()

    def _is_active(self, name: str) -> bool:
        return ((name == "library" and self.library_open)
                or (name == "maximize" and self.mode == MAXIMIZED)
                or (name == "fullscreen" and self.mode == FULLSCREEN))

    def tip(self, name: str) -> str:
        return (ACTIVE_TIPS if self._is_active(name) else TIPS)[name]

    def volume_at(self, x: float) -> float:
        r = self.controls()["volume"].adjusted(4, 0, -4, 0)
        return max(0.0, min((x - r.left()) / r.width(), 1.0))

    # --- painting -------------------------------------------------------------

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), BACKGROUND)
        p.fillRect(QRectF(0, 0, self.width(), 1), EDGE)
        p.setFont(self._font())
        c = self.controls()
        p.setPen(hoverbar.MUTED)
        p.drawText(c["label"], Qt.AlignVCenter | Qt.AlignLeft, LABEL)
        for name in ("library", "mute", "mode", "clear", "maximize", "fullscreen"):
            fill = (ACTIVE if self._is_active(name)
                    else hoverbar.HOVER_FILL if self._hot == name else None)
            if fill is not None:
                p.setPen(Qt.NoPen)
                p.setBrush(fill)
                p.drawRoundedRect(c[name], 6, 6)
        p.setPen(hoverbar.TEXT if self.has_tiles else QColor(110, 110, 114))
        p.drawText(c["clear"], Qt.AlignCenter, CLEAR_LABEL)
        mode = self.end_mode if self.end_mode in hoverbar.MODES else hoverbar.LOOP
        r = c["mode"]
        hoverbar._icon(p, mode, QRectF(r.left() + 2, r.top(), BTN - 4, BTN))
        p.setPen(hoverbar.TEXT)
        p.drawText(QRectF(r.left() + BTN, r.top(), r.width() - BTN, r.height()),
                   Qt.AlignVCenter | Qt.AlignLeft, f"All: {hoverbar.MODE_LABELS[mode]}")
        _library_icon(p, c["library"])
        _maximize_icon(p, c["maximize"], restore=self.mode == MAXIMIZED)
        hoverbar._icon(p, "unfocus" if self.mode == FULLSCREEN else "focus", c["fullscreen"])
        hoverbar._icon(p, "mute" if self.master.muted else "vol", c["mute"])
        hoverbar._slider(p, c["volume"].adjusted(4, 0, -4, 0), self.master.volume,
                         hoverbar.MUTED if self.master.muted else hoverbar.ACCENT_COLOR)
        p.setPen(hoverbar.MUTED if self.master.muted else hoverbar.TEXT)
        p.drawText(c["level"], Qt.AlignVCenter | Qt.AlignLeft, self.level_text())
        p.end()

    def level_text(self) -> str:
        level = f"{round(self.master.volume * 100)}%"
        return f"{level} (muted)" if self.master.muted else level

    # --- mouse ----------------------------------------------------------------

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        name = self._control_at(event.position())
        if name == "library":
            self.library_clicked.emit()
        elif name == "mute":
            self.master.set_muted(not self.master.muted)
        elif name == "volume":
            self._dragging = True
            self._slide(event.position().x())
        elif name == "clear":
            self.clear_clicked.emit()
        elif name == "mode":
            self.mode_clicked.emit()
        elif name == "maximize":
            self.maximize_clicked.emit()
        elif name == "fullscreen":
            self.fullscreen_clicked.emit()

    def mouseMoveEvent(self, event):
        pos = event.position()
        if self._dragging:
            self._slide(pos.x())
            return
        hot = self._control_at(pos)
        if hot != self._hot:
            self._hot = hot
            self.update()
            if hot:
                QToolTip.showText(event.globalPosition().toPoint(), self.tip(hot), self)
            else:
                QToolTip.hideText()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._dragging:
            self._dragging = False
            self._slide(event.position().x())

    def mouseDoubleClickEvent(self, event):
        pass  # Qt already sent a press for the second click; acting again would undo it

    def leaveEvent(self, event):
        if self._hot is not None:
            self._hot = None
            self.update()

    def wheelEvent(self, event):
        if self._control_at(event.position()) not in ("mute", "volume"):
            return
        steps = event.angleDelta().y() / 120
        if steps:
            self.master.set_volume(self.master.volume + steps * WHEEL_STEP)

    def _slide(self, x: float):
        if self.master.muted:
            self.master.set_muted(False)  # dragging the volume unmutes, like the tiles
        self.master.set_volume(self.volume_at(x))


def _library_icon(p: QPainter, box: QRectF):
    """A panel with a bar on its left: the sidebar."""
    x, y = box.center().x(), box.center().y()
    p.setPen(QPen(hoverbar.TEXT, 1.4))
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(QRectF(x - 7, y - 5.5, 14, 11), 2, 2)
    p.drawLine(QPointF(x - 2.5, y - 5.5), QPointF(x - 2.5, y + 5.5))


def _maximize_icon(p: QPainter, box: QRectF, restore: bool):
    """One square; two overlapping ones for Restore (as on a Windows title bar)."""
    x, y = box.center().x(), box.center().y()
    p.setPen(QPen(hoverbar.TEXT, 1.4))
    p.setBrush(Qt.NoBrush)
    if restore:
        p.drawPolyline([QPointF(x - 2, y - 3), QPointF(x - 2, y - 5.5), QPointF(x + 5.5, y - 5.5),
                        QPointF(x + 5.5, y + 2), QPointF(x + 3, y + 2)])
        p.drawRect(QRectF(x - 5.5, y - 2.5, 8, 8))
    else:
        p.drawRect(QRectF(x - 5.5, y - 5.5, 11, 11))
