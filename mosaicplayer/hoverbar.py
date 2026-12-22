"""The per-tile hover controls (plan 2.4), drawn by the canvas over the video.

Two floating bars inside the hovered tile, after the "Video Wall Mockup"
design: a top bar with the name, focus and close, and a bottom bar with the
playback controls. Geometry (``layout_bars``) is separate from painting, so
the canvas uses one source for both drawing and clicks, and tests can check
it without OpenGL.

Controls per kind (plan 2.4):
  video: play/pause, previous, next, seek bar with times, mute, volume, mode
  GIF:   play/pause, previous, next, mode
  image: previous, next, mode
All kinds get focus and close (X) in the top bar, as in the mockup.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen

from .options import LOOP, NEXT, STOP
from .playlist import GIF, VIDEO

BAR_H = 34.0  # bar height
INSET = 8.0  # bar distance from the tile's edges
PAD = 4.0  # inside the bar, around the controls
BTN = 26.0  # square button
GAP = 2.0
VOLUME_W = 64.0
MODE_W = 64.0  # icon + "Loop" / "Next" / "Stop"
SEEK_MIN = 40.0
RADIUS = 10.0

FADE_S = 0.15  # fade in / out (the mockup's .15s)
IDLE_MS = 2000  # hide after the mouse stops moving (plan 2.4)

BAR_COLOR = QColor(22, 22, 25, 185)  # the mockup's rgba(30,30,32,.62), less see-through without blur
BAR_EDGE = QColor(255, 255, 255, 22)
HOVER_FILL = QColor(255, 255, 255, 36)
CLOSE_HOVER = QColor(255, 69, 58)  # the mockup's --bad
TEXT = QColor(245, 245, 247)
MUTED = QColor(174, 174, 178)
TRACK = QColor(255, 255, 255, 72)
ACCENT_COLOR = QColor(76, 141, 255)  # canvas.ACCENT, the plan's one accent

MODES = (LOOP, NEXT, STOP)  # the mode button cycles these
MODE_LABELS = {LOOP: "Loop", NEXT: "Next", STOP: "Stop"}
MODE_TIPS = {  # tooltips stay short (asked for 2026-12-12)
    LOOP: "At the end: loop",
    NEXT: "At the end: next file",
    STOP: "At the end: stop",
}

TIPS = {  # only where the icon doesn't say it; play, seek and volume have none
    "prev": "Previous file (P)",
    "next": "Next file (N)",
    "mute": "Mute (M)",
    "focus": "Focus",
    "unfocus": "Show all",
    "close": "Close (Del)",
    "zoom": "Reset zoom (0)",
    "grip": "Drag to swap",
    "handle": "Drag to swap or move the file",
    "move": "Move to…",
}
CHIP_PAD = 9.0  # text padding inside a destination chip (plan 2.11)
CHIP_MAX = 110.0
MIN_TITLE = 70.0  # chips only show while the title keeps this much room

# Bottom-bar items left out, in this order, until the bar fits the tile.
GRIP_W = 16.0  # the drag handle at the pill's left
PILL_MAX = 460.0  # a video's pill: never wider than this
_DROP_ORDER = ("times", "zoom", "grip", "mute", "prevnext")


@dataclass
class Bars:
    """Where everything is, in the canvas's logical pixels. Since 2.14 there is
    one small pill over the bottom centre of the picture (``bottom``) and a round
    drag handle in its top-left corner (``top``, control "handle": drag the file
    out); ``title`` and ``chips`` stay empty (close, focus, the end mode and
    moving the file live in the right-click menu)."""
    top: QRectF | None
    bottom: QRectF | None
    controls: dict  # name -> QRectF (grip, play, prev, next, seek, mute, zoom)
    title: QRectF | None = None
    times: tuple | None = None  # (elapsed QRectF, total QRectF)
    mode_label: bool = False
    chips: list = field(default_factory=list)
    corner: QRectF | None = None  # the round Expand button, top-right
    expanded: bool = False  # this tile is the big one (the button shrinks it back)

    def control_at(self, pos: QPointF) -> str | None:
        for name, rect in self.controls.items():
            if rect.contains(pos):
                return name
        return None

    def contains(self, pos: QPointF) -> bool:
        return any(b is not None and b.contains(pos)
                   for b in (self.top, self.bottom, self.corner))


def bottom_items(kind: str) -> set[str]:
    if kind == VIDEO:
        return {"grip", "play", "times", "seek", "mute"}
    if kind == GIF:
        return {"grip", "play", "prevnext"}
    return {"grip", "prevnext"}  # IMAGE


_WIDTHS = (("grip", GRIP_W), ("play", BTN), ("prevnext", 2 * BTN + GAP), ("mute", BTN),
           ("zoom", BTN))


def _bottom_width(items: set[str], time_w: float) -> float:
    w = sum(width for name, width in _WIDTHS if name in items)
    n = sum(1 for name, _ in _WIDTHS if name in items)
    if "times" in items:
        w += 2 * time_w + 2 * GAP
    if "seek" in items:
        w += SEEK_MIN
        n += 1
    return w + 2 * GAP * max(n - 1, 0) + 2 * PAD


def layout_bars(picture: QRectF, kind: str, time_w: float = 34.0,
                zoomed: bool = False, full_width: bool = False, expand: bool | None = None,
                **_ignored) -> Bars | None:
    """The pill for a tile whose picture is at ``picture``; None if too small.

    ``time_w`` is the width of one time label ("12:34"), measured by the caller.
    ``zoomed``: a reset-zoom button (plan 2.9). ``full_width``: a video's pill
    spans the whole picture (Browse mode's preview: one big timeline).
    ``expand``: None for no Expand button, else whether the tile is expanded.
    """
    r = picture
    avail = r.width() - 2 * INSET
    if r.height() < BAR_H + 2 * INSET or avail < BTN * 2 + 2 * PAD:
        return None
    items = bottom_items(kind)
    if zoomed:
        items.add("zoom")
    for drop in (None,) + _DROP_ORDER:
        if drop is not None:
            if drop == "prevnext" and kind != VIDEO:
                continue  # keep prev/next for pictures: it's most of what they have
            items.discard(drop)
        if _bottom_width(items, time_w) <= avail:
            break
    if not items or _bottom_width(items, time_w) > avail:
        return None
    width = _bottom_width(items, time_w)
    if "seek" in items:
        width = max(width, avail if full_width else min(PILL_MAX, avail))  # a useful seek bar
    pill = QRectF(r.center().x() - width / 2, r.bottom() - INSET - BAR_H, width, BAR_H)
    controls: dict[str, QRectF] = {}
    y = pill.top() + (BAR_H - BTN) / 2
    x = pill.left() + PAD
    right = pill.right() - PAD

    def button(name, w=BTN):
        nonlocal x
        controls[name] = QRectF(x, y, w, BTN)
        x += w + 2 * GAP

    if "grip" in items:
        button("grip", GRIP_W)
    if "play" in items:
        button("play")
    if "prevnext" in items:
        button("prev")
        button("next")
    for name in ("zoom", "mute"):  # from the right
        if name in items:
            controls[name] = QRectF(right - BTN, y, BTN, BTN)
            right -= BTN + 2 * GAP
    times = None
    if "seek" in items:
        if "times" in items:
            elapsed = QRectF(x, y, time_w, BTN)
            x += time_w + GAP
            total = QRectF(right - time_w, y, time_w, BTN)
            right -= time_w + GAP
            times = (elapsed, total)
        controls["seek"] = QRectF(x, y, max(right - x, SEEK_MIN), BTN)
    top = None
    if r.height() >= 2 * BAR_H + 3 * INSET and r.width() >= BAR_H + 2 * INSET:
        top = QRectF(r.left() + INSET, r.top() + INSET, BAR_H, BAR_H)
        controls["handle"] = top
    corner = None
    if (expand is not None and top is not None
            and r.width() >= 2 * BAR_H + 3 * INSET):
        corner = QRectF(r.right() - INSET - BAR_H, r.top() + INSET, BAR_H, BAR_H)
        controls["expand"] = corner
    return Bars(top, pill, controls, None, times, corner=corner, expanded=bool(expand))


def seek_fraction(bars: Bars, x: float) -> float:
    r = bars.controls["seek"]
    return max(0.0, min(1.0, (x - r.left()) / r.width())) if r.width() > 0 else 0.0


def volume_fraction(bars: Bars, x: float) -> float:
    r = bars.controls["volume"].adjusted(4, 0, -4, 0)
    return max(0.0, min(1.0, (x - r.left()) / r.width())) if r.width() > 0 else 0.0


def next_mode(mode: str) -> str:
    return MODES[(MODES.index(mode) + 1) % len(MODES)] if mode in MODES else LOOP


def _fmt(seconds: float) -> str:
    seconds = int(seconds or 0)
    h, rest = divmod(seconds, 3600)
    return f"{h}:{rest // 60:02d}:{rest % 60:02d}" if h else f"{rest // 60}:{rest % 60:02d}"


# --- painting -----------------------------------------------------------------

def paint_bars(p: QPainter, bars: Bars, tile, opacity: float, hot: str | None,
               facts: str, focused: bool, font: QFont, overridden=False):
    """Draw the bars for ``tile``. ``hot`` is the control under the mouse.
    ``overridden``: the tile's mode differs from the global one (accent outline)."""
    p.save()
    p.setOpacity(opacity)
    p.setRenderHint(QPainter.Antialiasing)
    p.setFont(font)
    for bar in (bars.top, bars.bottom, bars.corner):
        if bar is not None:
            p.setPen(QPen(BAR_EDGE, 1))
            p.setBrush(BAR_COLOR)
            p.drawRoundedRect(bar, bar.height() / 2, bar.height() / 2)
    c = bars.controls
    for name, rect in c.items():
        if name == hot and name not in ("seek", "volume"):
            p.setPen(Qt.NoPen)
            p.setBrush(CLOSE_HOVER if name == "close" else HOVER_FILL)
            p.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
    kind = tile.entry.kind
    if "grip" in c:
        g = c["grip"].center()
        p.setPen(Qt.NoPen)
        p.setBrush(TEXT if hot == "grip" else MUTED)
        for dx in (-2.5, 2.5):
            for dy in (-5.0, 0.0, 5.0):
                p.drawEllipse(QPointF(g.x() + dx, g.y() + dy), 1.3, 1.3)
    if "handle" in c:
        _drag_icon(p, c["handle"], TEXT if hot == "handle" else MUTED)
    if "expand" in c:
        _expand_icon(p, c["expand"], TEXT if hot == "expand" else MUTED, bars.expanded)
    if "play" in c:
        _icon(p, "play" if tile.paused else "pause", c["play"])
    if "prev" in c:
        _icon(p, "prev", c["prev"])
        _icon(p, "next", c["next"])
    if "mute" in c:
        _icon(p, "mute" if tile.entry.muted or tile.has_audio is False else "vol", c["mute"])
    if "volume" in c:
        # Muted: the level it comes back at, greyed.
        _slider(p, c["volume"].adjusted(4, 0, -4, 0), min(tile.entry.volume, 1.0),
                MUTED if tile.entry.muted else ACCENT_COLOR)
    if "mode" in c:
        mode = tile.end_action if tile.end_action in MODES else LOOP
        r = c["mode"]
        if overridden:
            p.setPen(QPen(ACCENT_COLOR, 1.5))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 7, 7)
        if bars.mode_label:
            _icon(p, mode, QRectF(r.left() + 2, r.top(), BTN - 4, BTN))
            p.setPen(TEXT)
            p.drawText(QRectF(r.left() + BTN - 2, r.top(), r.width() - BTN, r.height()),
                       Qt.AlignVCenter | Qt.AlignLeft, MODE_LABELS[mode])
        else:
            _icon(p, mode, r)
    if "seek" in c and kind == VIDEO:
        pos, dur = tile.progress()
        _slider(p, c["seek"], pos / dur if dur > 0 else 0.0, QColor(255, 255, 255),
                thick=hot == "seek")
        _bookmarks(p, c["seek"], getattr(tile, "bookmarks", ()), dur)
        _clip_marks(p, c["seek"], getattr(tile, "clip_parts", ()),
                    getattr(tile, "clip_in", None), pos, dur)
        if bars.times:
            p.setPen(MUTED)
            p.drawText(bars.times[0], Qt.AlignVCenter | Qt.AlignRight, _fmt(pos))
            p.drawText(bars.times[1], Qt.AlignVCenter | Qt.AlignLeft, _fmt(dur))
    if bars.title is not None:
        _title(p, bars.title, tile.title, facts)
    if "focus" in c:
        _icon(p, "unfocus" if focused else "focus", c["focus"])
        _icon(p, "close", c["close"])
    if "zoom" in c:
        _icon(p, "zoom", c["zoom"])
    if "move" in c:
        _icon(p, "move", c["move"])
    for i, (label, color) in enumerate(bars.chips):
        r = c[f"chip{i}"]
        tint = QColor(color)
        tint.setAlpha(110 if hot == f"chip{i}" else 60)
        p.setPen(QPen(QColor(color), 1))
        p.setBrush(tint)
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        p.setPen(TEXT)
        text = p.fontMetrics().elidedText(label, Qt.ElideRight, int(r.width() - 2 * CHIP_PAD))
        p.drawText(r, Qt.AlignCenter, text)
    p.restore()


def _title(p: QPainter, r: QRectF, name: str, facts: str):
    fm = p.fontMetrics()
    bold = QFont(p.font())
    bold.setWeight(QFont.DemiBold)
    p.setFont(bold)
    bfm = p.fontMetrics()
    name_w = min(bfm.horizontalAdvance(name), r.width())
    p.setPen(TEXT)
    p.drawText(QRectF(r.left(), r.top(), name_w + 1, r.height()), Qt.AlignVCenter | Qt.AlignLeft,
               bfm.elidedText(name, Qt.ElideMiddle, int(r.width())))
    p.setFont(_plain(bold))
    rest = r.width() - name_w - 10
    if facts and rest > 30:
        p.setPen(MUTED)
        p.drawText(QRectF(r.left() + name_w + 10, r.top(), rest, r.height()),
                   Qt.AlignVCenter | Qt.AlignLeft, fm.elidedText(facts, Qt.ElideRight, int(rest)))


def _plain(font: QFont) -> QFont:
    f = QFont(font)
    f.setWeight(QFont.Normal)
    return f


def _slider(p: QPainter, r: QRectF, fraction: float, fill: QColor, thick=False):
    h = 5.0 if thick else 3.0
    track = QRectF(r.left(), r.center().y() - h / 2, r.width(), h)
    p.setPen(Qt.NoPen)
    p.setBrush(TRACK)
    p.drawRoundedRect(track, h / 2, h / 2)
    p.setBrush(fill)
    p.drawRoundedRect(QRectF(track.left(), track.top(), track.width() * fraction, h), h / 2, h / 2)


def _bookmarks(p: QPainter, r: QRectF, marks, duration: float):
    """Each bookmark: a small upright mark in the accent colour on the seek bar."""
    if duration <= 0:
        return
    p.setPen(QPen(QColor(0, 0, 0, 140), 1))
    p.setBrush(ACCENT_COLOR)
    for b in marks:
        x = r.left() + r.width() * min(max(b / duration, 0.0), 1.0)
        p.drawRoundedRect(QRectF(x - 2, r.center().y() - 6, 4, 12), 1.5, 1.5)


CLIP_COLOR = QColor(255, 196, 0)


def _clip_marks(p: QPainter, r: QRectF, parts, start, now: float, duration: float):
    """The clip's parts: a solid band each; after I (O not yet), a fainter band
    from the In mark to where the video is, with a bracket at the In mark."""
    if duration <= 0 or (start is None and not parts):
        return
    y = r.center().y()

    def x(t):
        return r.left() + r.width() * min(max(t / duration, 0.0), 1.0)

    p.setPen(Qt.NoPen)
    p.setBrush(CLIP_COLOR)
    for a, b in parts:
        p.drawRect(QRectF(x(a), y - 3, max(x(b) - x(a), 2.0), 6))
    if start is None:
        return
    x0, x1 = x(start), x(now)
    band = QColor(CLIP_COLOR)
    band.setAlpha(110)
    p.setBrush(band)
    p.drawRect(QRectF(min(x0, x1), y - 3, abs(x1 - x0), 6))
    p.setPen(QPen(CLIP_COLOR, 2))
    p.drawLine(QPointF(x0, y - 7), QPointF(x0, y + 7))
    p.drawLine(QPointF(x0, y - 7), QPointF(x0 + 4, y - 7))
    p.drawLine(QPointF(x0, y + 7), QPointF(x0 + 4, y + 7))


def _drag_icon(p: QPainter, box: QRectF, color: QColor):
    """Four arrows out from the middle: "pick this up"."""
    p.save()
    p.setPen(QPen(color, 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    c = box.center()
    a, h = 7.0, 2.6  # arm length, arrowhead size
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        tip = QPointF(c.x() + dx * a, c.y() + dy * a)
        p.drawLine(c, tip)
        back = QPointF(tip.x() - dx * h, tip.y() - dy * h)
        side = QPointF(dy * h, dx * h)
        p.drawPolyline([back + side, tip, back - side])
    p.restore()


def _expand_icon(p: QPainter, box: QRectF, color: QColor, shrink: bool):
    """Two corner brackets pointing out (expand) or in (back to the wall)."""
    p.save()
    p.setPen(QPen(color, 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    c = box.center()
    a, s = 6.5, 3.5  # corner distance from the centre, bracket arm length
    for dx, dy in ((1, -1), (-1, 1)):
        if shrink:  # brackets near the centre, opening outwards
            corner = QPointF(c.x() + dx * 1.5, c.y() + dy * 1.5)
            sx, sy = dx, dy
        else:
            corner = QPointF(c.x() + dx * a, c.y() + dy * a)
            sx, sy = -dx, -dy
        p.drawPolyline([QPointF(corner.x() + sx * s, corner.y()), corner,
                        QPointF(corner.x(), corner.y() + sy * s)])
    p.restore()


def _icon(p: QPainter, name: str, box: QRectF):
    """A 16 px icon centred in ``box`` (shapes after the mockup's icon set)."""
    s = 16.0 / 24.0
    ox = box.center().x() - 8
    oy = box.center().y() - 8

    def pt(x, y):
        return QPointF(ox + x * s, oy + y * s)

    def poly(*xy):
        path = QPainterPath(pt(*xy[0]))
        for q in xy[1:]:
            path.lineTo(pt(*q))
        path.closeSubpath()
        return path

    def line(path, *xy):
        path.moveTo(pt(*xy[0]))
        for q in xy[1:]:
            path.lineTo(pt(*q))

    fill = QColor(TEXT)
    pen = QPen(TEXT, 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.save()
    if name == "play":
        p.fillPath(poly((8, 5), (8, 19), (19, 12)), fill)
    elif name == "pause":
        p.fillRect(QRectF(pt(7, 5), pt(10.5, 19)), fill)
        p.fillRect(QRectF(pt(13.5, 5), pt(17, 19)), fill)
    elif name in ("next", NEXT):
        p.fillPath(poly((5, 5), (14, 12), (5, 19)), fill)
        p.setPen(pen)
        p.drawLine(pt(18, 5), pt(18, 19))
    elif name == "prev":
        p.fillPath(poly((19, 5), (10, 12), (19, 19)), fill)
        p.setPen(pen)
        p.drawLine(pt(6, 5), pt(6, 19))
    elif name in ("vol", "mute"):
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawPath(poly((4, 9), (4, 15), (8, 15), (13, 19), (13, 5), (8, 9)))
        path = QPainterPath()
        if name == "vol":
            path.moveTo(pt(16.5, 9))
            path.quadTo(pt(19, 12), pt(16.5, 15))
        else:
            line(path, (17, 9.5), (21, 14.5))
            line(path, (21, 9.5), (17, 14.5))
        p.drawPath(path)
    elif name == LOOP:
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        path = QPainterPath()
        line(path, (17, 2.5), (20, 5.5), (17, 8.5))
        path.moveTo(pt(4, 11))
        path.lineTo(pt(4, 9.5))
        path.quadTo(pt(4, 5.5), pt(8, 5.5))
        path.lineTo(pt(20, 5.5))
        line(path, (7, 21.5), (4, 18.5), (7, 15.5))
        path.moveTo(pt(20, 13))
        path.lineTo(pt(20, 14.5))
        path.quadTo(pt(20, 18.5), pt(16, 18.5))
        path.lineTo(pt(4, 18.5))
        p.drawPath(path)
    elif name == STOP:
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(QRectF(pt(6.5, 6.5), pt(17.5, 17.5)), 1.5 * s, 1.5 * s)
    elif name == "zoom":  # a magnifier with a minus: back to fit
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QRectF(pt(4, 4), pt(16, 16)))
        p.drawLine(pt(14.5, 14.5), pt(20, 20))
        p.drawLine(pt(7, 10), pt(13, 10))
    elif name == "move":  # a folder with an arrow into it
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawPath(poly((3, 6), (9, 6), (11, 8.5), (21, 8.5), (21, 19), (3, 19)))
        path = QPainterPath()
        line(path, (8, 14), (15, 14))
        line(path, (12.5, 11.5), (15, 14), (12.5, 16.5))
        p.drawPath(path)
    elif name == "close":
        p.setPen(pen)
        p.drawLine(pt(6, 6), pt(18, 18))
        p.drawLine(pt(18, 6), pt(6, 18))
    elif name in ("focus", "unfocus"):
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        path = QPainterPath()
        if name == "focus":  # corners pointing out
            for xy in (((4, 9), (4, 4), (9, 4)), ((20, 9), (20, 4), (15, 4)),
                       ((4, 15), (4, 20), (9, 20)), ((20, 15), (20, 20), (15, 20))):
                line(path, *xy)
        else:  # corners pointing in
            for xy in (((4, 9), (9, 9), (9, 4)), ((20, 9), (15, 9), (15, 4)),
                       ((4, 15), (9, 15), (9, 20)), ((20, 15), (15, 15), (15, 20))):
                line(path, *xy)
        p.drawPath(path)
    p.restore()


def tip_for(name: str | None, tile, focused: bool) -> str:
    if name is None:
        return ""
    if name == "mode":
        return MODE_TIPS.get(tile.end_action, MODE_TIPS[LOOP])
    if name == "focus":
        return TIPS["unfocus" if focused else "focus"]
    if name.startswith("chip"):
        return "Shift: copy"
    return TIPS.get(name, "")
