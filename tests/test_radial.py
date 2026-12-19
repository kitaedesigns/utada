"""The radial menu's geometry and the LosslessCut lookup; no window is shown."""

import math

import pytest
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QApplication, QWidget

from mosaicplayer import losslesscut, radial


@pytest.fixture(scope="module")
def ring():
    app = QApplication.instance() or QApplication([])
    parent = QWidget()
    parent.app = app  # keep Qt alive while the widget lives
    parent.resize(800, 600)
    menu = radial.RadialMenu(parent)
    menu.items = [radial.Item(str(i), f"Item {i}") for i in range(6)]
    menu.hub = radial.Item("more", "More")
    menu.center = QPointF(400, 300)
    yield menu
    parent.deleteLater()


def test_items_go_round_clockwise_from_the_top(ring):
    top = ring.item_center(0)
    assert top.x() == pytest.approx(400) and top.y() == pytest.approx(300 - radial.RING)
    right = ring.item_center(1)
    assert right.x() > 400 and right.y() < 300  # the next one is to the right
    for i in range(6):
        assert ring.index_at(ring.item_center(i)) == i


def test_the_whole_sector_counts_and_the_middle_is_the_hub(ring):
    assert ring.index_at(QPointF(400, 300)) == -1
    assert ring.index_at(QPointF(400, 300 - radial.HUB - 20)) == 0  # between hub and bubble
    # Just inside the border between items 0 and 1 (30° from the top):
    a = math.radians(-90 + 29)
    assert ring.index_at(QPointF(400 + 120 * math.cos(a), 300 + 120 * math.sin(a))) == 0
    a = math.radians(-90 + 31)
    assert ring.index_at(QPointF(400 + 120 * math.cos(a), 300 + 120 * math.sin(a))) == 1
    assert ring.index_at(QPointF(5, 5)) is None  # far outside


def test_choosing_runs_the_item_and_closes_unless_it_stays(ring):
    ran = []
    ring.items[2].run = lambda mods: ran.append("go")
    ring.items[3].run = lambda mods: ran.append("again")
    ring.items[3].stay = True
    ring.items[4].enabled = False
    ring.items[4].run = lambda mods: ran.append("never")
    ring.show()
    ring.activate(3)
    assert ran == ["again"] and not ring.isHidden()
    ring.activate(4)
    assert ran == ["again"]  # disabled
    ring.activate(2)
    assert ran == ["again", "go"] and ring.isHidden()


def test_losslesscut_is_found_where_it_was_chosen_or_installed(tmp_path, monkeypatch):
    exe = tmp_path / "LosslessCut.exe"
    exe.write_bytes(b"")
    assert losslesscut.find(str(exe)) == str(exe)
    monkeypatch.setattr(losslesscut, "candidates", lambda: [str(tmp_path / "nope.exe"), str(exe)])
    assert losslesscut.find(str(tmp_path / "gone.exe")) == str(exe)
    monkeypatch.setattr(losslesscut, "candidates", lambda: [])
    assert losslesscut.find("") == ""


def test_many_items_widen_the_ring_so_bubbles_never_touch(ring):
    six = ring.items
    ring.items = [radial.Item(f"k{i}", f"Item {i}") for i in range(11)]
    assert ring.ring > radial.RING and ring.outer > radial.OUTER
    a, b = ring.item_center(0), ring.item_center(1)
    assert math.hypot(a.x() - b.x(), a.y() - b.y()) >= 2 * radial.BUBBLE
    assert ring.index_at(ring.item_center(10)) == 10
    ring.items = six
    assert ring.ring == radial.RING  # six fit at the usual size


def test_opening_draws_the_disc_once_and_hover_repaints_only_it(ring, monkeypatch):
    """No window shown: no backdrop can be copied, so the glass is plain."""
    from PySide6.QtCore import QPoint
    parent = ring.parentWidget()
    items = [radial.Item(f"k{i}", f"Item {i}") for i in range(6)]
    ring.popup(QPoint(400, 300), items, radial.Item("more", "More"))
    try:
        disc = ring._disc
        assert disc is not None and not disc.isNull()
        side = 2 * ring.outer
        assert abs(disc.deviceIndependentSize().width() - side) < 4
        assert ring._backdrop(parent) is None  # (hidden: nothing to copy)
        regions = []
        monkeypatch.setattr(ring, "update", lambda *a: regions.append(a))
        ring._hover(ring.item_center(2))
        assert ring.hot == 2 and regions
        r = regions[-1][0]  # a rectangle: the disc's square, not the whole window
        assert r.width() < parent.width() and r.width() <= side + 6
        assert ring._disc is disc  # hovering doesn't draw the glass again
    finally:
        ring.dismiss()
    assert ring._disc is None
