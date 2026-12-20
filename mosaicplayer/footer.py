"""The footer strip under the wall (plan 2.14).

Left: the Library button, then the performance readout. Centre, under the
viewport (the wall, or Browse's preview), not the whole window: the layout
button (the Layout menu), the end mode (an icon:
Loop / Next / Stop), play/pause, and the volume button, which opens a
vertical slider above it (``VolumePopup``), then Smooth (RIFE frame
interpolation on/off; smooth.py). Right: the Tags button (a tag
icon and the current file's tags; a click opens ``tagui.TagPicker``), Close
all, the Tasks button while there are tasks, Details, Full screen and, at the
far right, the notifications bell.

It follows the mode: in Browse, the window gives it the preview's info, in two
parts (``set_context``): the name and facts between the Library button and the
centre, the file's buttons between the centre and the right. Close all and the
readout are left out; the mode button is the preview's Loop toggle, and
play/pause acts on the preview."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QToolTip, QWidget

from . import hoverbar
from .audio import MasterAudio
from .winmode import FULLSCREEN, NORMAL

HEIGHT = 40
PAD = 10
BTN = 28.0
PLAY = 32.0  # the round play/pause button in the middle
CENTRE_GAP = 10.0  # between mode, play and volume
GROUP_GAP = 22.0  # between the groups
TAGS_W = 170.0  # the Tags button: a tag icon and the current file's tags
BACKGROUND = QColor(20, 20, 23)  # theme.PANEL
EDGE = QColor(255, 255, 255, 20)
ACTIVE = QColor(76, 141, 255, 70)  # the accent, as a soft tint behind an active toggle
WHEEL_STEP = 0.05

TIPS = {  # short; Close all says what it is
    "library": "Library (Ctrl+B)",
    "details": "Details (Ctrl+I)",
    "play": "Play all (Shift+Space)",
    "fullscreen": "Full screen (F11)",
    "clear": "",
    "tasks": "Tasks: copying and moving files",
    "notices": "Notifications",
    "tags": "Tags of the current file",
    "layout": "Layout",
    "smooth": "Smooth motion off (RIFE)",
}
CLEAR_LABEL = "Close all"
ACTIVE_TIPS = {
    "library": "Library (Ctrl+B)",
    "details": "Details (Ctrl+I)",
    "play": "Pause all (Shift+Space)",
    "fullscreen": "Leave full screen (F11)",
    "smooth": "Smooth motion on (RIFE)",
}


BROWSE_TIPS = {  # (inactive, active)
    "play": ("Play (Shift+Space)", "Pause (Shift+Space)"),
    "library": ("Back to the wall", "Back to the wall"),
    "mode": ("Loop off", "Loop on"),
}


class Footer(QWidget):
    fullscreen_clicked = Signal()
    library_clicked = Signal()
    details_clicked = Signal()
    clear_clicked = Signal()
    mode_clicked = Signal()  # the wall: cycle the end mode (plan 2.13); Browse: Loop on/off
    play_clicked = Signal()  # pause every tile, or play them all if all are paused
    tasks_clicked = Signal()  # the Tasks button: the list of file tasks
    notices_clicked = Signal()  # the bell at the far right: the notifications
    tags_clicked = Signal()  # the current file's tags: the checklist
    layout_clicked = Signal()  # the Layout menu (modes, puzzle sizes, reshuffle)
    smooth_clicked = Signal()  # Smooth motion (RIFE frame interpolation) on/off

    def __init__(self, master: MasterAudio, parent=None):
        super().__init__(parent)
        self.master = master
        self.playing = False  # something on the wall plays (the button shows Pause)
        self.mode = NORMAL
        self.library_open = False
        self.details_open = False
        self.has_tiles = False  # "Clear all" is greyed out on an empty wall
        self.end_mode = hoverbar.LOOP
        self.browse_loop = False  # Browse: the preview loops (the mode button is lit)
        self.context: tuple[QWidget, QWidget] | None = None  # Browse: the preview's info
        self.stats = ""  # Playback: the performance readout at the left
        # The Tasks button: None (no tasks this session), else the running task's
        # fraction (0-1), or -1 when they have all finished.
        self.tasks: float | None = None
        self.notices = 0  # notifications in the bell's list (its badge)
        self.tag_names: list[str] | None = None  # the current file's tags; None: no file
        self.layout_name = ""  # the layout mode's name (the layout button's tooltip)
        self.smooth = False  # Smooth motion is on (the button is lit)
        # The viewport's left and right edges in this widget's coordinates (the
        # window keeps them up to date); None: the whole width.
        self.span: tuple[float, float] | None = None
        self.popup: VolumePopup | None = None
        self.setFixedHeight(HEIGHT)
        # Never so narrow that the controls overlap.
        self.setMinimumWidth(int(self._group_width() + 2 * PAD + 2 * GROUP_GAP))
        self.setMouseTracking(True)
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self._hot: str | None = None
        master.changed.connect(self._master_changed)

    # --- geometry -------------------------------------------------------------

    def _font(self) -> QFont:
        font = QFont(self.font())
        font.setPixelSize(12)
        return font

    def _centre_left(self) -> float:
        """From play's middle to the layout button's left edge."""
        return PLAY / 2 + CENTRE_GAP + BTN + 4 + BTN

    def _centre_right(self) -> float:
        """From play's middle to the Smooth button's right edge."""
        return PLAY / 2 + CENTRE_GAP + BTN + 4 + BTN

    def _centre_width(self) -> float:
        return self._centre_left() + self._centre_right()

    def _right_width(self) -> float:
        """Close all (on the wall), Tasks (if any), Details, Full screen, the bell."""
        w = 3 * BTN + 2 * 4 + 8 + TAGS_W + 8
        if self.context is None:
            w += self._clear_width() + 8
        if self.tasks is not None:
            w += BTN + 4
        return w

    def _group_width(self) -> float:
        return BTN + GROUP_GAP + self._centre_width() + GROUP_GAP + self._right_width()

    def set_span(self, left: float, right: float):
        """Centre the play group under ``left``..``right`` (the viewport)."""
        span = (float(left), float(right))
        if span != self.span:
            self.span = span
            self._hot = None
            self._place_context()
            self.update()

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
        """name -> rect. Left: "library", then "stats" (the readout, Playback,
        if it fits). Centre, under the viewport: "layout", "mode", "play", "volume" (the
        button that opens the slider). Right: "tags" (the current file's tags),
        "clear" (the wall only), "tasks"
        (if any), "details", "fullscreen", "notices" (far right). With a context
        (Browse): "context_left" / "context_right" fill the room either side of
        the centre."""
        y = (HEIGHT - BTN) / 2
        library = QRectF(PAD, y, BTN, BTN)
        out = {"library": library}
        # The right group, from the far right inwards.
        x = self.width() - PAD - BTN
        out["notices"] = QRectF(x, y, BTN, BTN)
        x -= 8 + BTN
        out["fullscreen"] = QRectF(x, y, BTN, BTN)
        x -= 4 + BTN
        out["details"] = QRectF(x, y, BTN, BTN)
        if self.tasks is not None:
            x -= 4 + BTN
            out["tasks"] = QRectF(x, y, BTN, BTN)
        if self.context is None:
            x -= 8 + self._clear_width()
            out["clear"] = QRectF(x, y, self._clear_width(), BTN)
        x -= 8 + TAGS_W
        out["tags"] = QRectF(x, y, TAGS_W, BTN)
        right_start = x
        # The centre group: play under the middle of the viewport, as far as the
        # other groups let it.
        left, right = self.span if self.span is not None else (0.0, float(self.width()))
        lo = library.right() + GROUP_GAP + self._centre_left()
        hi = right_start - GROUP_GAP - self._centre_right()
        mid = (left + right) / 2
        mid = max(lo, min(mid, hi)) if lo <= hi else (lo + hi) / 2
        play = QRectF(mid - PLAY / 2, (HEIGHT - PLAY) / 2, PLAY, PLAY)
        out["mode"] = QRectF(play.left() - CENTRE_GAP - BTN, y, BTN, BTN)
        out["layout"] = QRectF(out["mode"].left() - 4 - BTN, y, BTN, BTN)
        out["play"] = play
        out["volume"] = QRectF(play.right() + CENTRE_GAP, y, BTN, BTN)
        out["smooth"] = QRectF(out["volume"].right() + 4, y, BTN, BTN)
        if self.context is not None:
            start = library.right() + GROUP_GAP
            out["context_left"] = QRectF(start, 4, max(0.0, out["layout"].left() - GROUP_GAP - start),
                                         HEIGHT - 8)
            start = out["smooth"].right() + GROUP_GAP
            out["context_right"] = QRectF(start, 4, max(0.0, right_start - GROUP_GAP - start),
                                          HEIGHT - 8)
            return out
        if self.stats:  # after the Library button, if there's room before the centre
            w = QFontMetricsF(self._stats_font()).horizontalAdvance(self.stats) + 2
            stats = QRectF(library.right() + 12, y, w, BTN)
            if stats.right() <= out["layout"].left() - GROUP_GAP:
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
        """The performance readout at the left (Playback); "" hides it."""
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

    def set_tags(self, names: list[str] | None):
        """The current file's tags (None: there is no current file)."""
        names = list(names) if names is not None else None
        if names != self.tag_names:
            self.tag_names = names
            self.update()

    def tags_text(self) -> str:
        if self.tag_names is None:
            return "Tags"
        return ", ".join(self.tag_names) if self.tag_names else "No tags"

    def set_smooth(self, on: bool):
        if on != self.smooth:
            self.smooth = on
            self.update()

    def set_browse_loop(self, on: bool):
        if on != self.browse_loop:
            self.browse_loop = on
            self.update()

    def set_has_tiles(self, on: bool):
        if on != self.has_tiles:
            self.has_tiles = on
            self.update()

    def _control_at(self, pos: QPointF) -> str | None:
        for name, r in self.controls().items():
            if name not in ("context_left", "context_right", "stats") and r.contains(pos) and (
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
                or (name == "fullscreen" and self.mode == FULLSCREEN)
                or (name == "mode" and self.context is not None and self.browse_loop)
                or (name == "smooth" and self.smooth)
                or (name == "volume" and self.popup is not None and self.popup.isVisible()))

    def tip(self, name: str) -> str:
        if name == "volume":
            return f"Volume {self.level_text()}"
        if name == "layout" and self.layout_name:
            return f"Layout: {self.layout_name}"
        if name == "tags" and self.tag_names:
            return "Tags: " + ", ".join(self.tag_names)
        if self.context is not None and name in BROWSE_TIPS:
            return BROWSE_TIPS[name][self._is_active(name)]
        if name == "mode":
            mode = self.end_mode if self.end_mode in hoverbar.MODES else hoverbar.LOOP
            return f"End of file: {hoverbar.MODE_LABELS[mode]}"
        return (ACTIVE_TIPS if self._is_active(name) else TIPS)[name]

    def level_text(self) -> str:
        level = f"{round(self.master.volume * 100)}%"
        return f"{level} (muted)" if self.master.muted else level

    # --- painting -------------------------------------------------------------

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), BACKGROUND)
        p.fillRect(QRectF(0, 0, self.width(), 1), EDGE)
        p.setFont(self._font())
        c = self.controls()
        self._paint_play(p, c["play"])
        for name in ("library", "layout", "mode", "volume", "smooth", "tags", "clear", "fullscreen", "details", "tasks",
                     "notices"):
            if name not in c:
                continue
            fill = (ACTIVE if self._is_active(name)
                    else hoverbar.HOVER_FILL if self._hot == name else None)
            if fill is not None:
                p.setPen(Qt.NoPen)
                p.setBrush(fill)
                p.drawRoundedRect(c[name], 6, 6)
        if "clear" in c:
            self._paint_clear(p, c["clear"])
        self._paint_tags(p, c["tags"])
        if self.context is not None:
            mode = hoverbar.LOOP
        else:
            mode = self.end_mode if self.end_mode in hoverbar.MODES else hoverbar.LOOP
        hoverbar._icon(p, mode, c["mode"])
        _library_icon(p, c["library"])
        from . import theme
        r = c["layout"]
        theme.draw_icon(p, "grid", QRectF(r.center().x() - 8, r.center().y() - 8, 16, 16),
                        hoverbar.TEXT)
        _library_icon(p, c["details"], right=True)
        hoverbar._icon(p, "unfocus" if self.mode == FULLSCREEN else "focus", c["fullscreen"])
        hoverbar._icon(p, "mute" if self.master.muted else "vol", c["volume"])
        _smooth_icon(p, c["smooth"], self.smooth)
        if "tasks" in c:
            _tasks_icon(p, c["tasks"], self.tasks)
        _bell_icon(p, c["notices"], self.notices)
        if "stats" in c:
            p.setFont(self._stats_font())
            p.setPen(hoverbar.MUTED)
            p.drawText(c["stats"], Qt.AlignVCenter | Qt.AlignLeft, self.stats)
        p.end()

    def _paint_tags(self, p: QPainter, r: QRectF):
        """A tag icon, then the current file's tags (muted when there are none)."""
        from . import theme
        some = bool(self.tag_names)
        color = hoverbar.TEXT if some else hoverbar.MUTED
        theme.draw_icon(p, "tag", QRectF(r.left() + 6, r.center().y() - 8, 16, 16), color)
        text_box = r.adjusted(28, 0, -6, 0)
        p.setPen(color)
        p.setFont(self._font())
        p.drawText(text_box, Qt.AlignVCenter | Qt.AlignLeft,
                   QFontMetricsF(self._font()).elidedText(self.tags_text(), Qt.ElideRight,
                                                          text_box.width()))

    def _paint_clear(self, p: QPainter, r: QRectF):
        """Close all (Mosaic Wall only)."""
        color = hoverbar.TEXT if self.has_tiles else QColor(110, 110, 114)
        x, cy = r.left() + 13, r.center().y()  # a small X before the label
        p.setPen(QPen(color, 1.4))
        p.drawLine(QPointF(x - 3.5, cy - 3.5), QPointF(x + 3.5, cy + 3.5))
        p.drawLine(QPointF(x - 3.5, cy + 3.5), QPointF(x + 3.5, cy - 3.5))
        p.setPen(color)
        p.drawText(r.adjusted(22, 0, 0, 0), Qt.AlignVCenter | Qt.AlignLeft, CLEAR_LABEL)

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

    # --- the volume slider ------------------------------------------------------

    def show_volume(self):
        """Open the vertical slider above the volume button (or close it)."""
        if self.popup is not None and self.popup.isVisible():
            self.popup.hide()
            return
        if self.popup is None:
            self.popup = VolumePopup(self.master, self)
            self.popup.closed.connect(self.update)
        r = self.controls()["volume"]
        top = self.mapToGlobal(QPoint(round(r.center().x()), round(r.top())))
        self.popup.move(top.x() - self.popup.width() // 2, top.y() - self.popup.height() - 6)
        self.popup.show()
        self.update()

    def _master_changed(self):
        self.update()
        if self.popup is not None:
            self.popup.update()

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
        elif name == "volume":
            self.show_volume()
        elif name == "clear":
            self.clear_clicked.emit()
        elif name == "mode":
            self.mode_clicked.emit()
        elif name == "fullscreen":
            self.fullscreen_clicked.emit()
        elif name == "tasks":
            self.tasks_clicked.emit()
        elif name == "notices":
            self.notices_clicked.emit()
        elif name == "tags":
            self.tags_clicked.emit()
        elif name == "layout":
            self.layout_clicked.emit()
        elif name == "smooth":
            self.smooth_clicked.emit()

    def mouseMoveEvent(self, event):
        hot = self._control_at(event.position())
        if hot != self._hot:
            self._hot = hot
            self.update()
            if hot:
                QToolTip.showText(event.globalPosition().toPoint(), self.tip(hot), self)
            else:
                QToolTip.hideText()

    def mouseDoubleClickEvent(self, event):
        pass  # Qt already sent a press for the second click; acting again would undo it

    def leaveEvent(self, event):
        if self._hot is not None:
            self._hot = None
            self.update()

    def wheelEvent(self, event):
        if self._control_at(event.position()) != "volume":
            return
        steps = event.angleDelta().y() / 120
        if steps:
            self.master.set_volume(self.master.volume + steps * WHEEL_STEP)


class VolumePopup(QWidget):
    """The footer's volume: a vertical slider in a small panel above the button,
    with the level at the top and a mute button at the bottom. A click outside
    closes it (a Qt popup)."""

    closed = Signal()
    WIDTH, HEIGHT = 52, 190
    TRACK_TOP, TRACK_BOTTOM = 30.0, 150.0  # the slider's ends, from the top

    def __init__(self, master: MasterAudio, parent=None):
        super().__init__(parent, Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.master = master
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedSize(self.WIDTH, self.HEIGHT)
        self.setMouseTracking(True)
        self._dragging = False
        self._hot = False  # the mouse is on the mute button

    def mute_rect(self) -> QRectF:
        return QRectF((self.WIDTH - BTN) / 2, self.HEIGHT - BTN - 6, BTN, BTN)

    def track_rect(self) -> QRectF:
        x = self.WIDTH / 2
        return QRectF(x - 2, self.TRACK_TOP, 4, self.TRACK_BOTTOM - self.TRACK_TOP)

    def volume_at(self, y: float) -> float:
        span = self.TRACK_BOTTOM - self.TRACK_TOP
        return max(0.0, min((self.TRACK_BOTTOM - y) / span, 1.0))

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(EDGE, 1))
        p.setBrush(BACKGROUND)
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 8, 8)
        font = QFont(self.font())
        font.setPixelSize(11)
        p.setFont(font)
        p.setPen(hoverbar.MUTED if self.master.muted else hoverbar.TEXT)
        p.drawText(QRectF(0, 6, self.WIDTH, 18), Qt.AlignCenter,
                   f"{round(self.master.volume * 100)}%")
        track = self.track_rect()
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 40))
        p.drawRoundedRect(track, 2, 2)
        y = self.TRACK_BOTTOM - self.master.volume * (self.TRACK_BOTTOM - self.TRACK_TOP)
        p.setBrush(hoverbar.MUTED if self.master.muted else hoverbar.ACCENT_COLOR)
        p.drawRoundedRect(QRectF(track.left(), y, track.width(), self.TRACK_BOTTOM - y), 2, 2)
        p.setBrush(QColor(255, 255, 255))
        p.drawEllipse(QPointF(track.center().x(), y), 6, 6)
        m = self.mute_rect()
        if self._hot or self.master.muted:
            p.setBrush(ACTIVE if self.master.muted else hoverbar.HOVER_FILL)
            p.drawRoundedRect(m, 6, 6)
        hoverbar._icon(p, "mute" if self.master.muted else "vol", m)
        p.end()

    def _slide(self, y: float):
        if self.master.muted:
            self.master.set_muted(False)  # dragging the volume unmutes, like the tiles
        self.master.set_volume(self.volume_at(y))

    def mousePressEvent(self, event):
        if not self.rect().contains(event.position().toPoint()):
            super().mousePressEvent(event)  # outside: the popup closes
            return
        if event.button() != Qt.LeftButton:
            return
        pos = event.position()
        if self.mute_rect().contains(pos):
            self.master.set_muted(not self.master.muted)
        elif pos.y() < self.mute_rect().top() - 4:
            self._dragging = True
            self._slide(pos.y())

    def mouseMoveEvent(self, event):
        if self._dragging:
            self._slide(event.position().y())
            return
        hot = self.mute_rect().contains(event.position())
        if hot != self._hot:
            self._hot = hot
            self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._dragging:
            self._dragging = False
            self._slide(event.position().y())

    def wheelEvent(self, event):
        steps = event.angleDelta().y() / 120
        if steps:
            self.master.set_volume(self.master.volume + steps * WHEEL_STEP)

    def hideEvent(self, event):
        super().hideEvent(event)
        self._dragging = False
        self.closed.emit()


def _library_icon(p: QPainter, box: QRectF, right=False):
    """A panel with a bar on its left (the library) or right (the details panel)."""
    x, y = box.center().x(), box.center().y()
    p.setPen(QPen(hoverbar.TEXT, 1.4))
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(QRectF(x - 7, y - 5.5, 14, 11), 2, 2)
    bar = x + 2.5 if right else x - 2.5
    p.drawLine(QPointF(bar, y - 5.5), QPointF(bar, y + 5.5))


def _smooth_icon(p: QPainter, box: QRectF, on: bool):
    """A ball with motion lines behind it (accent-coloured while on)."""
    p.save()
    c = box.center()
    color = hoverbar.ACCENT_COLOR if on else hoverbar.TEXT
    p.setPen(QPen(color, 1.5, Qt.SolidLine, Qt.RoundCap))
    for dy, x0 in ((-3.5, -7.0), (0.0, -8.5), (3.5, -7.0)):
        p.drawLine(QPointF(c.x() + x0, c.y() + dy), QPointF(c.x() - 1.5, c.y() + dy))
    p.setPen(Qt.NoPen)
    p.setBrush(color)
    p.drawEllipse(QPointF(c.x() + 3.5, c.y()), 4.0, 4.0)
    p.restore()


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
