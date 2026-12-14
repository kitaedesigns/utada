"""The footer strip under the wall (plan 2.14).

Left: the Library button (plan 2.7) and "All: Loop/Next/Stop" (plan 2.13).
Centre: play/pause every tile, then the master mute, volume and level (plan
2.5). Right: Close all, then the window buttons, Maximize and Full screen
(plan 2.6), and last the Details panel button. It stays visible in full screen,
so the buttons can undo it.

It follows the mode: in Browse, the window gives it the preview's info, in two
parts (``set_context``). Every control stays where it is on the Mosaic Wall
("All: Loop" and Close all are left out); the name and facts sit to the left of
the group, the file's buttons to its right, and play/pause acts on the preview."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QToolTip, QWidget

from . import hoverbar
from .audio import MasterAudio
from .winmode import FULLSCREEN, MAXIMIZED, NORMAL

HEIGHT = 40
PAD = 10
BTN = 28.0
SLIDER_W = 120.0
PLAY = 32.0  # the round play/pause-all button in the middle
GROUP_GAP = 22.0  # between the three groups (a faint divider sits in the middle)
WIDEST_LEVEL = "100% (muted)"  # the readout's box fits this
BACKGROUND = QColor(20, 20, 23)  # theme.PANEL
EDGE = QColor(255, 255, 255, 20)
ACTIVE = QColor(76, 141, 255, 70)  # the accent, as a soft tint behind an active toggle
WHEEL_STEP = 0.05

TIPS = {  # short; the volume slider and Close all say what they are
    "library": "Library (Ctrl+B)",
    "details": "Details (Ctrl+I)",
    "play": "Play all (Shift+Space)",
    "mute": "Mute all (Ctrl+M)",
    "volume": "",
    "maximize": "Maximize (F10)",
    "fullscreen": "Full screen (F11)",
    "clear": "",
    "mode": "At the end of each file",
    "tasks": "Tasks: copying and moving files",
    "notices": "Notifications",
}
CLEAR_LABEL = "Close all"
ACTIVE_TIPS = {
    "library": "Library (Ctrl+B)",
    "details": "Details (Ctrl+I)",
    "play": "Pause all (Shift+Space)",
    "maximize": "Restore (F10)",
    "fullscreen": "Leave full screen (F11)",
}


BROWSE_TIPS = {  # (inactive, active)
    "play": ("Play (Shift+Space)", "Pause (Shift+Space)"),
    "library": ("Back to the wall", "Back to the wall"),
}


class Footer(QWidget):
    maximize_clicked = Signal()
    fullscreen_clicked = Signal()
    library_clicked = Signal()
    details_clicked = Signal()
    clear_clicked = Signal()
    mode_clicked = Signal()  # cycle the end mode for all tiles (plan 2.13)
    play_clicked = Signal()  # pause every tile, or play them all if all are paused
    tasks_clicked = Signal()  # the Tasks button: the list of file tasks
    notices_clicked = Signal()  # the bell at the far left: the notifications

    def __init__(self, master: MasterAudio, parent=None):
        super().__init__(parent)
        self.master = master
        self.playing = False  # something on the wall plays (the button shows Pause)
        self.mode = NORMAL
        self.library_open = False
        self.details_open = False
        self.has_tiles = False  # "Clear all" is greyed out on an empty wall
        self.end_mode = hoverbar.LOOP
        self.context: tuple[QWidget, QWidget] | None = None  # Browse: the preview's info
        self.stats = ""  # Playback: the performance readout at the right
        # The Tasks button, after Details: None (no tasks this session), else the
        # running task's fraction (0-1), or -1 when they have all finished.
        self.tasks: float | None = None
        self.notices = 0  # notifications in the bell's list (its badge)
        self.setFixedHeight(HEIGHT)
        # Never so narrow that the controls overlap.
        self.setMinimumWidth(int(self._group_width() + 2 * PAD + 2 * (BTN + GROUP_GAP)))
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

    def _mode_width(self) -> float:
        return BTN + QFontMetricsF(self._font()).horizontalAdvance("All: Loop") + 12

    def _level_width(self) -> float:
        return QFontMetricsF(self._font()).horizontalAdvance(WIDEST_LEVEL) + 4

    def _centre_width(self) -> float:
        return PLAY + 14 + BTN + 4 + SLIDER_W + 6 + self._level_width()

    def _group_width(self) -> float:
        """Every control in one row: library, mode | play, volume | Close all, window."""
        return (BTN + 8 + self._mode_width() + GROUP_GAP + self._centre_width() + GROUP_GAP
                + self._clear_width() + 8 + BTN + 4 + BTN + 8 + BTN)

    def set_context(self, parts: tuple[QWidget, QWidget] | None):
        """Show the preview's info (left part, right part) beside the controls
        (Browse), or only the wall's own controls (None)."""
        if parts == self.context:
            return
        for w in self.context or ():
            w.hide()
        self.context = tuple(parts) if parts is not None else None
        for w in self.context or ():
            w.setParent(self)
            w.show()
        self._hot = None
        self._place_context()
        self.update()

    def _place_context(self):
        """Also when the context's contents change (another file)."""
        if self.context is not None:
            c = self.controls()
            for w, name in zip(self.context, ("context_left", "context_right")):
                w.setGeometry(c[name].toAlignedRect())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_context()

    def controls(self) -> dict[str, QRectF]:
        """name -> rect, all in one group in the bottom centre (2.14): "library",
        "mode"; "play", "mute", "volume" (the slider's hit area), "level"
        (readout); "clear", "maximize", "fullscreen", "details". With a context
        (Browse) the same places, without "mode" and "clear", and
        "context_left" / "context_right" filling the room on either side."""
        y = (HEIGHT - BTN) / 2
        bell = QRectF(PAD, y, BTN, BTN)  # the notifications, at the far left
        x = max(bell.right() + GROUP_GAP, (self.width() - self._group_width()) / 2)
        library = QRectF(x, y, BTN, BTN)
        mode = QRectF(library.right() + 8, y, self._mode_width(), BTN)
        play = QRectF(mode.right() + GROUP_GAP, (HEIGHT - PLAY) / 2, PLAY, PLAY)
        mute = QRectF(play.right() + 14, y, BTN, BTN)
        volume = QRectF(mute.right() + 4, y, SLIDER_W, BTN)
        level = QRectF(volume.right() + 6, y, self._level_width(), BTN)
        clear = QRectF(level.right() + GROUP_GAP, y, self._clear_width(), BTN)
        maximize = QRectF(clear.right() + 8, y, BTN, BTN)
        fullscreen = QRectF(maximize.right() + 4, y, BTN, BTN)
        details = QRectF(fullscreen.right() + 8, y, BTN, BTN)
        end = details.right()
        tasks = None
        if self.tasks is not None:
            tasks = QRectF(details.right() + 8, y, BTN, BTN)
            end = tasks.right()
        out = {"details": details, "library": library, "mode": mode, "clear": clear, "play": play,
               "mute": mute, "volume": volume, "level": level, "maximize": maximize,
               "fullscreen": fullscreen}
        out["notices"] = bell
        if tasks is not None:
            out["tasks"] = tasks
        if self.context is not None:
            del out["mode"], out["clear"]
            left = bell.right() + 8
            out["context_left"] = QRectF(left, 4, max(0.0, library.left() - GROUP_GAP - left),
                                         HEIGHT - 8)
            right = end + GROUP_GAP
            out["context_right"] = QRectF(right, 4, max(0.0, self.width() - PAD - right),
                                          HEIGHT - 8)
            return out
        if self.stats:  # bottom right, if there's room beside the controls
            w = QFontMetricsF(self._stats_font()).horizontalAdvance(self.stats) + 2
            stats = QRectF(self.width() - PAD - w, y, w, BTN)
            if stats.left() >= end + GROUP_GAP:
                out["stats"] = stats
        return out

    def set_notices(self, count: int):
        if count != self.notices:
            self.notices = count
            self.update()

    def set_tasks(self, value: float | None):
        """None: no Tasks button; a fraction: a task runs; -1: all finished."""
        if value != self.tasks:
            self.tasks = value
            self._hot = None
            self._place_context()
            self.update()

    def set_stats(self, text: str):
        """The performance readout at the right (Playback); "" hides it."""
        if text != self.stats:
            self.stats = text
            self.update()

    def _stats_font(self) -> QFont:
        f = self._font()
        if f.pointSizeF() > 0:
            f.setPointSizeF(f.pointSizeF() * 0.9)
        else:  # a font sized in pixels has no point size (-1)
            f.setPixelSize(max(8, round(f.pixelSize() * 0.9)))
        return f

    def set_playing(self, on: bool):
        if on != self.playing:
            self.playing = on
            self.update()

    def _clear_width(self) -> float:
        return QFontMetricsF(self._font()).horizontalAdvance(CLEAR_LABEL) + 18 + 16  # + the X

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
            if name not in ("level", "context_left", "context_right", "stats") and r.contains(pos) and (
                    name not in ("clear", "play") or self.has_tiles):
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

    def set_details_open(self, on: bool):
        if on != self.details_open:
            self.details_open = on
            self.update()

    def _is_active(self, name: str) -> bool:
        return ((name == "library" and self.library_open)
                or (name == "details" and self.details_open)
                or (name == "play" and self.playing)
                or (name == "maximize" and self.mode == MAXIMIZED)
                or (name == "fullscreen" and self.mode == FULLSCREEN))

    def tip(self, name: str) -> str:
        if self.context is not None and name in BROWSE_TIPS:
            return BROWSE_TIPS[name][self._is_active(name)]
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
        browsing = "context_left" in c
        pairs = ((("library", "play"), ("level", "maximize")) if browsing
                 else (("mode", "play"), ("level", "clear")))
        for a, b in pairs:  # dividers between the groups
            x = round((c[a].right() + c[b].left()) / 2) + 0.5
            p.fillRect(QRectF(x, (HEIGHT - 16) / 2, 1, 16), EDGE)
        self._paint_play(p, c["play"])
        for name in ("library", "mute", "mode", "clear", "maximize", "fullscreen", "details",
                     "tasks", "notices"):
            if name not in c:
                continue
            fill = (ACTIVE if self._is_active(name)
                    else hoverbar.HOVER_FILL if self._hot == name else None)
            if fill is not None:
                p.setPen(Qt.NoPen)
                p.setBrush(fill)
                p.drawRoundedRect(c[name], 6, 6)
        if not browsing:
            self._paint_wall_controls(p, c)
        _library_icon(p, c["library"])
        _library_icon(p, c["details"], right=True)
        _maximize_icon(p, c["maximize"], restore=self.mode == MAXIMIZED)
        hoverbar._icon(p, "unfocus" if self.mode == FULLSCREEN else "focus", c["fullscreen"])
        hoverbar._icon(p, "mute" if self.master.muted else "vol", c["mute"])
        hoverbar._slider(p, c["volume"].adjusted(4, 0, -4, 0), self.master.volume,
                         hoverbar.MUTED if self.master.muted else hoverbar.ACCENT_COLOR)
        p.setPen(hoverbar.MUTED if self.master.muted else hoverbar.TEXT)
        p.drawText(c["level"], Qt.AlignVCenter | Qt.AlignLeft, self.level_text())
        if "tasks" in c:
            _tasks_icon(p, c["tasks"], self.tasks)
        _bell_icon(p, c["notices"], self.notices)
        if "stats" in c:
            p.setFont(self._stats_font())
            p.setPen(hoverbar.MUTED)
            p.drawText(c["stats"], Qt.AlignVCenter | Qt.AlignRight, self.stats)
        p.end()

    def _paint_wall_controls(self, p: QPainter, c: dict):
        """Close all and "All: Loop" (Mosaic Wall only)."""
        color = hoverbar.TEXT if self.has_tiles else QColor(110, 110, 114)
        r = c["clear"]
        x, cy = r.left() + 13, r.center().y()  # a small X before the label
        p.setPen(QPen(color, 1.4))
        p.drawLine(QPointF(x - 3.5, cy - 3.5), QPointF(x + 3.5, cy + 3.5))
        p.drawLine(QPointF(x - 3.5, cy + 3.5), QPointF(x + 3.5, cy - 3.5))
        p.setPen(color)
        p.drawText(r.adjusted(22, 0, 0, 0), Qt.AlignVCenter | Qt.AlignLeft, CLEAR_LABEL)
        mode = self.end_mode if self.end_mode in hoverbar.MODES else hoverbar.LOOP
        r = c["mode"]
        hoverbar._icon(p, mode, QRectF(r.left() + 2, r.top(), BTN - 4, BTN))
        p.setPen(hoverbar.TEXT)
        p.drawText(QRectF(r.left() + BTN, r.top(), r.width() - BTN, r.height()),
                   Qt.AlignVCenter | Qt.AlignLeft, f"All: {hoverbar.MODE_LABELS[mode]}")

    def _paint_play(self, p: QPainter, r: QRectF):
        """A round button: white when it can act, with Pause while anything plays."""
        p.setPen(Qt.NoPen)
        if not self.has_tiles:
            p.setBrush(QColor(255, 255, 255, 30))
        else:
            p.setBrush(QColor(255, 255, 255) if self._hot == "play" else QColor(232, 232, 236))
        p.drawEllipse(r)
        p.setBrush(QColor(20, 20, 22) if self.has_tiles else QColor(110, 110, 114))
        x, y = r.center().x(), r.center().y()
        if self.playing:
            p.drawRoundedRect(QRectF(x - 5, y - 6, 3.6, 12), 1.2, 1.2)
            p.drawRoundedRect(QRectF(x + 1.4, y - 6, 3.6, 12), 1.2, 1.2)
        else:
            p.drawPolygon([QPointF(x - 3.5, y - 6.5), QPointF(x + 6.5, y), QPointF(x - 3.5, y + 6.5)])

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
        elif name == "details":
            self.details_clicked.emit()
        elif name == "play":
            self.play_clicked.emit()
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
        elif name == "tasks":
            self.tasks_clicked.emit()
        elif name == "notices":
            self.notices_clicked.emit()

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


def _library_icon(p: QPainter, box: QRectF, right=False):
    """A panel with a bar on its left (the library) or right (the details panel)."""
    x, y = box.center().x(), box.center().y()
    p.setPen(QPen(hoverbar.TEXT, 1.4))
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(QRectF(x - 7, y - 5.5, 14, 11), 2, 2)
    bar = x + 2.5 if right else x - 2.5
    p.drawLine(QPointF(bar, y - 5.5), QPointF(bar, y + 5.5))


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


def _tasks_icon(p: QPainter, r: QRectF, value: float | None):
    """A ring that fills as the running task goes on; a tick when all are done."""
    p.save()
    box = r.adjusted(7, 7, -7, -7)
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor(255, 255, 255, 60), 2))
    p.drawEllipse(box)
    if value is not None and value >= 0:
        p.setPen(QPen(hoverbar.ACCENT_COLOR, 2, Qt.SolidLine, Qt.RoundCap))
        p.drawArc(box, 90 * 16, -round(360 * 16 * max(0.02, min(value, 1.0))))
    else:
        p.setPen(QPen(hoverbar.TEXT, 1.6, Qt.SolidLine, Qt.RoundCap))
        c = box.center()
        p.drawLine(QPointF(c.x() - 3.5, c.y()), QPointF(c.x() - 1, c.y() + 2.5))
        p.drawLine(QPointF(c.x() - 1, c.y() + 2.5), QPointF(c.x() + 3.5, c.y() - 2.5))
    p.restore()


def _bell_icon(p: QPainter, r: QRectF, count: int):
    """A bell; with notifications, their number in an accent badge."""
    p.save()
    c = r.center()
    p.setPen(QPen(hoverbar.TEXT if count else hoverbar.MUTED, 1.4))
    p.setBrush(Qt.NoBrush)
    path = QPainterPath()
    path.moveTo(c.x() - 5.5, c.y() + 3.5)
    path.lineTo(c.x() + 5.5, c.y() + 3.5)
    path.lineTo(c.x() + 4.2, c.y() + 1.5)
    path.lineTo(c.x() + 4.2, c.y() - 1.5)
    path.cubicTo(c.x() + 4.2, c.y() - 7.0, c.x() - 4.2, c.y() - 7.0, c.x() - 4.2, c.y() - 1.5)
    path.lineTo(c.x() - 4.2, c.y() + 1.5)
    path.closeSubpath()
    p.drawPath(path)
    p.drawLine(QPointF(c.x() - 1.5, c.y() + 6), QPointF(c.x() + 1.5, c.y() + 6))
    if count:
        text = str(count) if count < 100 else "99+"
        font = QFont(p.font())
        font.setPixelSize(9)
        font.setBold(True)
        p.setFont(font)
        w = max(14.0, QFontMetricsF(font).horizontalAdvance(text) + 6)
        badge = QRectF(r.right() - w + 2, r.top() + 1, w, 14)
        p.setPen(Qt.NoPen)
        p.setBrush(hoverbar.ACCENT_COLOR)
        p.drawRoundedRect(badge, 7, 7)
        p.setPen(QColor("#fff"))
        p.drawText(badge, Qt.AlignCenter, text)
    p.restore()
