import math

import pytest

from mosaicplayer import zoom as Z


def shown_at(u, zoom, pan):
    """Where picture point u is shown (fraction of the unzoomed video rectangle)."""
    return 0.5 + (u - 0.5 + pan) * 2.0 ** zoom


def test_point_under_the_cursor_stays_put():
    zoom, px, py = 0.0, 0.0, 0.0
    fx, fy = 0.3, 0.6
    ux, uy = fx, fy  # at fit the cursor is over the same picture point
    for step in [Z.WHEEL_STEP] * 8 + [-Z.WHEEL_STEP] * 3:
        zoom, px, py = Z.zoom_about(zoom, px, py, zoom + step, fx, fy)
        assert shown_at(ux, zoom, px) == pytest.approx(fx)
        assert shown_at(uy, zoom, py) == pytest.approx(fy)
    # moving the cursor and zooming again keeps the new point
    fx2 = 0.8
    u2 = (fx2 - 0.5) / 2.0 ** zoom + 0.5 - px
    zoom, px, py = Z.zoom_about(zoom, px, py, zoom + Z.WHEEL_STEP, fx2, fy)
    assert shown_at(u2, zoom, px) == pytest.approx(fx2)


def test_zoom_range_is_fit_to_800_percent():
    assert Z.zoom_about(0.0, 0, 0, -1.0, 0.5, 0.5) == (0.0, 0.0, 0.0)  # never below fit
    z, _, _ = Z.zoom_about(2.9, 0, 0, 9.0, 0.5, 0.5)
    assert z == Z.ZOOM_MAX and Z.percent(z) == 800
    assert Z.percent(0.0) == 100 and Z.percent(2 * Z.WHEEL_STEP) == 127
    assert Z.clamp_zoom(float("nan")) == 0.0
    # 10-15 % per notch, as the plan asks
    assert 1.10 <= 2 ** Z.WHEEL_STEP <= 1.15


def test_back_to_fit_resets_pan():
    z, px, py = Z.zoom_about(0.0, 0, 0, 1.0, 0.9, 0.1)
    assert px != 0 and py != 0
    assert Z.zoom_about(z, px, py, 0.0, 0.9, 0.1) == (0.0, 0.0, 0.0)


@pytest.mark.parametrize("zoom", [0.0, 0.5, 1.0, 2.0, 3.0])
def test_pan_never_lets_the_picture_leave_the_tile(zoom):
    limit = Z.pan_limit(zoom)
    for pan in (-5.0, -limit, 0.0, limit, 5.0, float("inf"), float("nan")):
        p = Z.clamp_pan(zoom, pan)
        s = 2.0 ** zoom
        left, right = shown_at(0.0, zoom, p), shown_at(1.0, zoom, p)
        assert left <= 1e-9 and right >= 1 - 1e-9  # the picture still covers its rectangle
        assert right - left == pytest.approx(s)
    assert Z.pan_limit(0.0) == 0.0  # at fit there is nothing to pan


def test_pan_follows_the_cursor():
    zoom = 1.0  # 200 %: the picture is 2x the 400 px rectangle
    p = Z.pan_by(zoom, 0.0, 40, 400)
    # content moved right by 40 px = 0.1 of the rectangle
    assert (shown_at(0.5, zoom, p) - shown_at(0.5, zoom, 0.0)) * 400 == pytest.approx(40)
    assert Z.pan_by(zoom, 0.0, 10_000, 400) == Z.pan_limit(zoom)
    assert Z.pan_by(0.0, 0.0, 50, 400) == 0.0  # at fit, panning does nothing
    assert Z.pan_by(zoom, 0.1, 5, 0) == 0.1


def test_video_rect_letterboxes():
    assert Z.video_rect(0, 0, 400, 200, 2.0) == (0, 0, 400, 200)
    assert Z.video_rect(0, 0, 400, 400, 2.0) == (0, 100, 400, 200)  # bars top and bottom
    assert Z.video_rect(10, 0, 400, 200, 1.0) == (110, 0, 200, 200)  # bars left and right
    assert Z.video_rect(0, 0, 400, 200, 0) == (0, 0, 400, 200)
    assert Z.video_rect(0, 0, 400, 400, 2.0, cover=True) == (-200, 0, 800, 400)  # cropping on
    assert Z.video_rect(0, 0, 400, 100, 2.0, cover=True) == (0, -50, 400, 200)


def test_native_size():
    assert Z.native_zoom(1920, 960) == pytest.approx(1.0)  # 200 %
    assert Z.native_zoom(320, 640) == 0.0  # small picture: stays at fit
    assert Z.native_zoom(10_000, 100) == Z.ZOOM_MAX
    assert Z.native_zoom(0, 100) == 0.0


def test_scrub_is_natural_and_scaled_to_the_tile():
    # 2/3 of a 600 px tile (400 px) is the whole of a 60 s clip
    assert Z.scrub_time(30, -200, 600, 60) == pytest.approx(60)  # drag left: forward
    assert Z.scrub_time(30, 200, 600, 60) == pytest.approx(0)  # drag right: back
    assert Z.scrub_time(30, -100, 600, 60) == pytest.approx(45)
    assert Z.scrub_time(30, -10_000, 600, 60) == 60  # clamped
    # a 2-hour film: a 400 px drag is at most 3 minutes
    assert Z.scrub_time(3600, -400, 600, 7200) == pytest.approx(3600 + Z.SCRUB_MAX_SPAN_S)
    assert Z.scrub_time(5, -50, 600, 0) == 5  # no duration (still loading)
    assert Z.scrub_time(5, -50, 600, math.inf) == 5


def test_clock():
    assert [Z.clock(s) for s in (0, 5.9, 65, 600, 3723, -3, math.nan)] == \
        ["0:00", "0:05", "1:05", "10:00", "1:02:03", "0:00", "0:00"]
