"""Zoom, pan and scrub math for one tile (plan 2.9). Pure functions, unit-tested.

mpv's units: ``video-zoom`` is log2 (0 = fit, 1 = 200 %), and ``video-pan-x/y``
are fractions of the *scaled* video's size. With scale s = 2**zoom, a point
u (0..1 across the video) is shown at

    f = 0.5 + (u - 0.5 + pan) * s

where f is the fraction across the unzoomed video rectangle (the picture as
fitted in the tile, letterbox bars excluded).
"""

from __future__ import annotations

import math

ZOOM_MAX = 3.0  # log2: 800 %
WHEEL_STEP = math.log2(1.125)  # 12.5 % per wheel notch
KEY_STEP = math.log2(1.25)  # + / - keys
PAN_KEY_FRACTION = 0.1  # Shift+arrow moves a tenth of the tile
SCRUB_TILE_FRACTION = 2 / 3  # dragging this much of the tile's width = the whole clip
SCRUB_MAX_SPAN_S = 180.0  # ... but never more than 3 minutes per such drag
CLICK_SLOP_PX = 4  # less movement than this is a click, not a drag


def video_rect(x: float, y: float, w: float, h: float, aspect: float, cover=False):
    """The picture fitted (letterboxed) inside the tile rectangle: (x, y, w, h).

    ``cover``: cropping is on, so the picture fills the tile and overhangs it.
    """
    if w <= 0 or h <= 0 or not aspect or aspect <= 0 or not math.isfinite(aspect):
        return x, y, w, h
    if cover:
        if w / h > aspect:  # cut top and bottom
            vh = w / aspect
            return x, y + (h - vh) / 2, w, vh
        vw = h * aspect
        return x + (w - vw) / 2, y, vw, h
    if w / h > aspect:  # bars left and right
        vw = h * aspect
        return x + (w - vw) / 2, y, vw, h
    vh = w / aspect
    return x, y + (h - vh) / 2, w, vh


def clamp_zoom(zoom: float) -> float:
    if not math.isfinite(zoom):
        return 0.0
    return max(0.0, min(zoom, ZOOM_MAX))


def pan_limit(zoom: float) -> float:
    """How far pan may go either way: the zoomed picture always covers the
    picture's own rectangle, so it never leaves the tile (0 at fit)."""
    s = 2.0 ** clamp_zoom(zoom)
    return 0.5 - 0.5 / s


def clamp_pan(zoom: float, pan: float) -> float:
    limit = pan_limit(zoom)
    if not math.isfinite(pan):
        return 0.0
    return max(-limit, min(pan, limit))


def zoom_about(zoom: float, pan_x: float, pan_y: float, new_zoom: float,
               fx: float, fy: float) -> tuple[float, float, float]:
    """Zoom to ``new_zoom`` keeping the picture point under (fx, fy) where it is.

    fx, fy: the cursor as fractions of the unzoomed video rectangle. Returns
    (zoom, pan_x, pan_y), clamped. Near the edges the clamp can move the point
    a little (the picture never leaves the tile, which wins).
    """
    zoom, new_zoom = clamp_zoom(zoom), clamp_zoom(new_zoom)
    if new_zoom == 0.0:
        return 0.0, 0.0, 0.0
    s, s2 = 2.0 ** zoom, 2.0 ** new_zoom
    pans = []
    for pan, f in ((pan_x, fx), (pan_y, fy)):
        u = (f - 0.5) / s + 0.5 - pan  # the picture point under the cursor
        pans.append(clamp_pan(new_zoom, (f - 0.5) / s2 + 0.5 - u))
    return new_zoom, pans[0], pans[1]


def pan_by(zoom: float, pan: float, d_px: float, video_px: float) -> float:
    """Pan after the content moved ``d_px`` screen pixels (it follows the cursor)."""
    if video_px <= 0:
        return pan
    s = 2.0 ** clamp_zoom(zoom)
    return clamp_pan(zoom, pan + d_px / (video_px * s))


def native_zoom(source_px: float, shown_px: float) -> float:
    """The zoom that shows the picture at 100 % (one video pixel per screen
    pixel), within fit..800 %. A picture smaller than its tile stays at fit."""
    if source_px <= 0 or shown_px <= 0:
        return 0.0
    return clamp_zoom(math.log2(source_px / shown_px))


def percent(zoom: float) -> int:
    """The zoom as the badge shows it (fit = 100 %)."""
    return round(100 * 2.0 ** clamp_zoom(zoom))


def scrub_time(start: float, dx_px: float, width_px: float, duration: float) -> float:
    """Where a drag of ``dx_px`` (from where it started at ``start`` s) lands.

    Natural direction: dragging left (dx < 0) moves forward in time.
    """
    if not duration or duration <= 0 or width_px <= 0 or not math.isfinite(duration):
        return start
    span = min(duration, SCRUB_MAX_SPAN_S)
    t = start - dx_px / (width_px * SCRUB_TILE_FRACTION) * span
    return max(0.0, min(t, duration))


def clock(seconds: float) -> str:
    """1:05, 12:00, 1:02:03."""
    seconds = max(0, int(seconds)) if math.isfinite(seconds) else 0
    h, rest = divmod(seconds, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"
