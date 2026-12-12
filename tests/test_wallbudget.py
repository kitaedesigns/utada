"""The wall's resolution budget past FREE_TILES (decided 2026-12-11)."""
from types import SimpleNamespace

from mosaicplayer.canvas import FREE_TILES, MAX_TILES, MAX_WALL_PIXELS, Canvas

K4 = 3840 * 2160
HD = 1920 * 1080


class T:
    def __init__(self, size, title):
        self.size, self.title = size, title


def wall(*sizes):
    tiles = [T(s, f"t{i}") for i, s in enumerate(sizes)]
    fake = SimpleNamespace(tiles=tiles, _unchecked=set(), messages=[])
    fake.wall_pixels = lambda: Canvas.wall_pixels(fake)
    fake.message = SimpleNamespace(emit=fake.messages.append)
    fake.remove_tiles = lambda ts: [fake.tiles.remove(t) for t in ts]
    return fake


def test_budget_is_eight_4k_videos():
    assert MAX_WALL_PIXELS == 8 * K4 and FREE_TILES == 8 and MAX_TILES == 16


def test_sixteen_1080p_fit_but_a_ninth_4k_does_not():
    assert Canvas.admit(wall(), [HD] * 16) == 16
    assert Canvas.admit(wall(), [HD] * 17) == 16
    assert Canvas.admit(wall(*[(3840, 2160)] * 8), [K4]) == 0
    assert Canvas.admit(wall(*[(3840, 2160)] * 8), [HD]) == 0


def test_first_eight_always_fit_and_mixed_walls_fill_to_the_budget():
    assert Canvas.admit(wall(), [K4 * 2] * 8) == 8  # even bigger files: as before
    # 6 x 4K + 1080p ones: 6*8.3 + n*2.07 <= 66.4 -> 8 1080p fit, the 9th does not.
    assert Canvas.admit(wall(*[(3840, 2160)] * 6), [HD] * 10) == 8
    # 7 x 4K + 1080p: the 9th tile (2nd 1080p) still fits, a 4K 9th doesn't.
    assert Canvas.admit(wall(*[(3840, 2160)] * 7), [HD, HD, K4]) == 2


def test_unknown_sizes_are_let_in_then_checked_once_known():
    w = wall(*[(3840, 2160)] * 8, (0, 0))
    assert Canvas.admit(wall(*[(3840, 2160)] * 8), [None]) == 1
    late = w.tiles[-1]
    w._unchecked.add(late)
    late.size = (3840, 2160)  # it turned out to be 4K
    Canvas._check_budget(w, late)
    assert late not in w.tiles and len(w.tiles) == 8
    assert w.messages and "Not added: t8" in w.messages[0]


def test_a_small_late_file_stays():
    w = wall(*[(3840, 2160)] * 7)
    w.tiles.append(T((1920, 1080), "t8"))
    late = w.tiles[-1]
    w._unchecked.add(late)
    Canvas._check_budget(w, late)
    assert late in w.tiles and not w._unchecked and not w.messages
