"""The right-click radial menu (2.14): a ring of a few big actions in frosted
glass around the mouse, with the classic menu one click away in the middle.

It is a child widget laid over the window (no top-level popup: no focus
stealing, nothing outside the app). Hover highlights an item; a click, its
number key or Enter runs it; Esc, a click outside or a right-click closes.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from . import theme

RING = 96.0  # distance from the centre to an item's middle
BUBBLE = 27.0  # an item's radius
HUB = 30.0  # the middle button's radius
BADGE = 8.0  # the number key's badge radius
OUTER = RING + BUBBLE + 26.0  # the glass disc (labels sit inside it)
BLUR = 12  # backdrop: shrink by this much and back (a cheap, smooth blur)

GLASS = QColor(18, 18, 22, 150)  # dark frosted glass: labels stay legible on any video
GLASS_EDGE = QColor(255, 255, 255, 60)
BUBBLE_FILL = QColor(255, 255, 255, 26)
BUBBLE_HOT = QColor(255, 255, 255, 64)
BADGE_FILL = QColor(28, 28, 34, 235)
TEXT = QColor(244, 244, 245)
MUTED = QColor(212, 212, 216)
DANGER = QColor(theme.DANGER)


@dataclass
class Item:
    key: str
    label: str
    icon: str = ""  # a theme icon name, or "" with ``color`` for a swatch
    run: Callable | None = None  # called with the keyboard modifiers
    color: str = ""  # a destination's colour (drawn as a dot)
    danger: bool = False
    stay: bool = False  # keep the menu open after it runs (rotate, flip)
    enabled: bool = True
    tip: str = ""
    extra: dict = field(default_factory=dict)


class RadialMenu(QWidget):
    """Call ``popup(center, items, hub)``; ``chosen`` reports the item's key."""

    chosen = Signal(str)
    closed = Signal()

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.hide()
        self.items: list[Item] = []
        self.hub: Item | None = None
        self.center = QPointF()
        self.hot: int | None = None  # index into items, -1 = the hub
        self._backdrop: QPixmap | None = None
        self._font = QFont(self.font())
        self._font.setPointSizeF(8.5)
        self._badge_font = QFont(self.font())
        self._badge_font.setPointSizeF(7.0)
        self._badge_font.setWeight(QFont.DemiBold)
        self._hub_font = QFont(self.font())
        self._hub_font.setPointSizeF(9.0)
        self._hub_font.setWeight(QFont.DemiBold)
        parent.installEventFilter(self)  # a resized window closes it

    def eventFilter(self, obj, event):
        if obj is self.parentWidget() and event.type() == QEvent.Resize:
            self.dismiss()
        return False

    # --- showing ---------------------------------------------------------------

    def popup(self, center: QPoint, items: list[Item], hub: Item | None = None):
        parent = self.parentWidget()
        self.setGeometry(parent.rect())
        self.items, self.hub, self.hot = list(items), hub, None
        # Keep the whole ring on screen.
        m = self.outer + 4
        x = min(max(center.x(), m), max(m, self.width() - m))
        y = min(max(center.y(), m), max(m, self.height() - m))
        self.center = QPointF(x, y)
        self._backdrop = self._blurred(parent)
        self.raise_()
        self.show()
        self.setFocus(Qt.PopupFocusReason)
        self._hover(self.mapFromGlobal(self.cursor().pos()).toPointF())
        self.update()

    def _blurred(self, parent: QWidget) -> QPixmap | None:
        try:
            shot = parent.grab()
        except Exception:  # noqa: BLE001 - only a backdrop
            return None
        if shot.isNull():
            return None
        dpr = shot.devicePixelRatio()
        small = shot.scaled(max(1, shot.width() // BLUR), max(1, shot.height() // BLUR),
                            Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        big = small.scaled(shot.width(), shot.height(), Qt.IgnoreAspectRatio,
                           Qt.SmoothTransformation)
        big.setDevicePixelRatio(dpr)
        return big

    def dismiss(self):
        if not self.isHidden():
            self.hide()
            self._backdrop = None
            self.closed.emit()

    # --- geometry ----------------------------------------------------------------

    @property
    def ring(self) -> float:
        """RING, or wider when there are so many items that their bubbles would touch."""
        n = len(self.items)
        if n < 3:
            return RING
        return max(RING, (BUBBLE + 3) / math.sin(math.pi / n))

    @property
    def outer(self) -> float:
        return OUTER + self.ring - RING

    def item_center(self, i: int) -> QPointF:
        n = max(len(self.items), 1)
        angle = -math.pi / 2 + 2 * math.pi * i / n  # the first at the top, clockwise
        return QPointF(self.center.x() + self.ring * math.cos(angle),
                       self.center.y() + self.ring * math.sin(angle))

    def index_at(self, pos: QPointF) -> int | None:
        """The item under ``pos``: -1 the hub; anything in the ring's sector counts."""
        d = pos - self.center
        dist = math.hypot(d.x(), d.y())
        if dist <= HUB + 4:
            return -1 if self.hub is not None else None
        if dist > self.outer + 10 or not self.items:
            return None
        n = len(self.items)
        angle = (math.atan2(d.y(), d.x()) + math.pi / 2) % (2 * math.pi)
        return int((angle + math.pi / n) // (2 * math.pi / n)) % n

    # --- input ---------------------------------------------------------------------

    def _hover(self, pos: QPointF):
        hot = self.index_at(pos)
        if hot is not None and hot >= 0 and not self.items[hot].enabled:
            hot = None
        if hot != self.hot:
            self.hot = hot
            item = self._item(hot)
            self.setToolTip(item.tip if item is not None else "")
            self.update()

    def _item(self, index: int | None) -> Item | None:
        if index is None:
            return None
        return self.hub if index == -1 else self.items[index]

    def mouseMoveEvent(self, event):
        self._hover(event.position())

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            self.dismiss()
            return
        index = self.index_at(event.position())
        if index is None:
            self.dismiss()
            return
        self.activate(index, event.modifiers())

    def contextMenuEvent(self, event):
        event.accept()  # a right-click closes it (mousePressEvent); don't reopen

    def activate(self, index: int, modifiers=Qt.NoModifier):
        item = self._item(index)
        if item is None or not item.enabled:
            return
        if not item.stay:
            self.dismiss()
        self.chosen.emit(item.key)
        if item.run is not None:
            item.run(modifiers)
        if item.stay:
            self.update()

    def keyPressEvent(self, event):
        key = event.key()
        if key == Qt.Key_Escape:
            self.dismiss()
        elif Qt.Key_1 <= key <= Qt.Key_9 and key - Qt.Key_1 < len(self.items):
            self.activate(key - Qt.Key_1, event.modifiers())
        elif key == Qt.Key_0 and self.hub is not None:
            self.activate(-1, event.modifiers())
        elif key in (Qt.Key_Return, Qt.Key_Enter) and self.hot is not None:
            self.activate(self.hot, event.modifiers())
        else:
            super().keyPressEvent(event)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        if event.reason() in (Qt.ActiveWindowFocusReason, Qt.MouseFocusReason):
            self.dismiss()

    # --- painting ------------------------------------------------------------------

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor(0, 0, 0, 70))  # dim the rest a little
        c = self.center
        o = self.outer
        disc = QRectF(c.x() - o, c.y() - o, 2 * o, 2 * o)
        clip = QPainterPath()
        clip.addEllipse(disc)
        if self._backdrop is not None:
            p.save()
            p.setClipPath(clip)
            p.drawPixmap(0, 0, self._backdrop)
            p.restore()
        p.setPen(QPen(GLASS_EDGE, 1))
        p.setBrush(GLASS)
        p.drawEllipse(disc)
        p.setFont(self._font)
        for i, item in enumerate(self.items):
            self._paint_item(p, item, self.item_center(i), i == self.hot, str(i + 1))
        if self.hub is not None:
            hot = self.hot == -1
            p.setPen(QPen(GLASS_EDGE, 1))
            p.setBrush(BUBBLE_HOT if hot else QColor(20, 20, 24, 150))
            p.drawEllipse(c, HUB, HUB)
            p.setFont(self._hub_font)
            p.setPen(TEXT)
            p.drawText(QRectF(c.x() - HUB, c.y() - HUB, 2 * HUB, 2 * HUB), Qt.AlignCenter,
                       self.hub.label)
        p.end()

    def _paint_item(self, p: QPainter, item: Item, at: QPointF, hot: bool, number: str):
        alpha = 1.0 if item.enabled else 0.35
        p.setOpacity(alpha)
        fill = BUBBLE_HOT if hot else BUBBLE_FILL
        if hot and item.danger:
            fill = QColor(DANGER.red(), DANGER.green(), DANGER.blue(), 150)
        p.setPen(QPen(GLASS_EDGE, 1))
        p.setBrush(fill)
        p.drawEllipse(at, BUBBLE, BUBBLE)
        box = QRectF(at.x() - 10, at.y() - 10, 20, 20)
        if item.color:
            p.setPen(QPen(QColor(255, 255, 255, 140), 1))
            p.setBrush(QColor(item.color))
            p.drawEllipse(at, 8, 8)
        elif item.icon:
            theme.draw_icon(p, item.icon, box, DANGER if item.danger and not hot else TEXT)
        # The label under the bubble (inside the disc), and its number key.
        p.setPen(TEXT if hot else MUTED)
        fm = p.fontMetrics()
        text = fm.elidedText(item.label, Qt.ElideRight, 84)
        p.drawText(QRectF(at.x() - 46, at.y() + BUBBLE + 1, 92, fm.height()),
                   Qt.AlignHCenter | Qt.AlignTop, text)
        # The number key: a small badge pinned to the bubble's rim, on its upper
        # outer side (top right on the right half, top left on the left), clear
        # of the neighbours' labels.
        d = BUBBLE * math.sqrt(0.5)
        side = -1 if at.x() < self.center.x() - 1 else 1
        badge = QPointF(at.x() + side * d, at.y() - d)
        p.setPen(QPen(GLASS_EDGE, 1))
        p.setBrush(BADGE_FILL)
        p.drawEllipse(badge, BADGE, BADGE)
        p.setFont(self._badge_font)
        p.setPen(TEXT if hot else MUTED)
        p.drawText(QRectF(badge.x() - BADGE, badge.y() - BADGE, 2 * BADGE, 2 * BADGE),
                   Qt.AlignCenter, number)
        p.setFont(self._font)
        p.setOpacity(1.0)
