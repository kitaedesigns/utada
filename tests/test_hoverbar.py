"""Geometry of the hover controls (plan 2.4); no OpenGL or players needed."""

from PySide6.QtCore import QPointF, QRectF

from mosaicplayer import hoverbar
from mosaicplayer.options import LOOP, NEXT, RANDOM, STOP

BIG = QRectF(0, 0, 640, 360)


def names(bars):
    return set(bars.controls)


def test_controls_per_kind():
    video = hoverbar.layout_bars(BIG, "video")
    assert names(video) == {"handle", "grip", "play", "seek", "mute"}
    assert video.times is not None and video.title is None
    # The drag handle: a round button in the picture's top-left corner.
    h = video.controls["handle"]
    assert video.top == h and h.topLeft() == QPointF(hoverbar.INSET, hoverbar.INSET)
    gif = hoverbar.layout_bars(BIG, "gif")
    assert names(gif) == {"handle", "grip", "play", "prev", "next"}
    image = hoverbar.layout_bars(BIG, "image")
    assert names(image) == {"handle", "grip", "prev", "next"}
    # Too short for both: the pill stays, the handle goes.
    low = hoverbar.layout_bars(QRectF(0, 0, 640, 80), "video")
    assert "handle" not in names(low) and low.top is None
    assert "zoom" in names(hoverbar.layout_bars(BIG, "video", zoomed=True))


def test_one_small_pill_at_the_bottom_centre():
    for kind in ("video", "gif", "image"):
        for width in (200, 320, 640, 1600):
            rect = QRectF(10, 20, width, 300)
            bars = hoverbar.layout_bars(rect, kind)
            pill = bars.bottom
            assert rect.contains(pill) and abs(pill.center().x() - rect.center().x()) < 1e-6
            assert pill.bottom() == rect.bottom() - hoverbar.INSET
            assert pill.width() <= hoverbar.PILL_MAX + 1e-6
            rects = [(n, r) for n, r in bars.controls.items() if n != "handle"]
            assert rect.contains(bars.controls["handle"])
            for i, (a, ra) in enumerate(rects):
                assert pill.contains(ra), (kind, width, a)
                for b, rb in rects[i + 1:]:
                    assert not ra.intersects(rb), (kind, width, a, b)
    assert hoverbar.layout_bars(QRectF(0, 0, 1600, 300), "gif").bottom.width() < 200  # snug


def test_narrow_tiles_drop_the_least_needed_first():
    narrow = hoverbar.layout_bars(QRectF(0, 0, 180, 200), "video")
    assert narrow.times is None and {"play", "seek"} <= names(narrow)
    tighter = hoverbar.layout_bars(QRectF(0, 0, 120, 200), "video")
    assert {"play", "seek"} <= names(tighter) and "grip" not in names(tighter)
    assert hoverbar.layout_bars(QRectF(0, 0, 40, 200), "video") is None  # nothing fits
    picture = hoverbar.layout_bars(QRectF(0, 0, 90, 200), "image")
    assert {"prev", "next"} <= names(picture)  # pictures keep prev / next


def test_short_pictures():
    assert hoverbar.layout_bars(QRectF(0, 0, 640, 60), "video") is not None
    assert hoverbar.layout_bars(QRectF(0, 0, 640, 40), "video") is None


def test_slider_positions_and_hit_testing():
    bars = hoverbar.layout_bars(BIG, "video")
    seek = bars.controls["seek"]
    assert hoverbar.seek_fraction(bars, seek.left()) == 0.0
    assert hoverbar.seek_fraction(bars, seek.right()) == 1.0
    assert abs(hoverbar.seek_fraction(bars, seek.center().x()) - 0.5) < 1e-6
    assert hoverbar.seek_fraction(bars, -100) == 0.0  # dragged past the end: clamped
    assert bars.control_at(bars.controls["play"].center()) == "play"
    assert bars.control_at(QPointF(320, 180)) is None  # the middle of the picture
    assert bars.contains(bars.controls["mute"].center())
    assert not bars.contains(QPointF(320, 180))


def test_mode_button_cycles_loop_next_stop():
    assert [hoverbar.next_mode(m) for m in (LOOP, NEXT, STOP)] == [NEXT, STOP, LOOP]
    assert hoverbar.next_mode(RANDOM) == LOOP  # an older mode joins the cycle at Loop
    assert hoverbar._fmt(3725) == "1:02:05" and hoverbar._fmt(65) == "1:05"


def test_full_width_pill_spans_the_picture():
    from PySide6.QtCore import QRectF
    from mosaicplayer.hoverbar import INSET, PILL_MAX, layout_bars
    from mosaicplayer.playlist import VIDEO
    wide = QRectF(0, 0, 1600, 900)
    assert layout_bars(wide, VIDEO).bottom.width() == PILL_MAX
    full = layout_bars(wide, VIDEO, full_width=True)
    assert full.bottom.width() == wide.width() - 2 * INSET
    assert full.controls["seek"].width() > PILL_MAX


def test_expand_button_sits_top_right_when_asked():
    assert "expand" not in names(hoverbar.layout_bars(BIG, "video"))
    for expanded in (False, True):
        bars = hoverbar.layout_bars(BIG, "video", expand=expanded)
        r = bars.controls["expand"]
        assert bars.corner == r and bars.expanded is expanded
        assert r.right() == BIG.right() - hoverbar.INSET and r.top() == BIG.top() + hoverbar.INSET
        assert bars.control_at(r.center()) == "expand" and bars.contains(r.center())
        assert not r.intersects(bars.controls["handle"])
    tiny = hoverbar.layout_bars(QRectF(0, 0, 100, 90), "video", expand=False)
    assert tiny is None or "expand" not in tiny.controls
