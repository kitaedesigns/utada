from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from mosaicplayer.sidebar import _accept_drop, move_cursor


class _Drop:
    """Enough of a QDropEvent for ``_accept_drop``."""

    def __init__(self, source, possible=Qt.CopyAction | Qt.MoveAction):
        self._source, self._possible = source, possible
        self.action, self.accepted = None, False

    def source(self):
        return self._source

    def possibleActions(self):
        return self._possible

    def setDropAction(self, action):
        self.action = action

    def accept(self):
        self.accepted = True

    def acceptProposedAction(self):
        self.action, self.accepted = "proposed", True


def test_a_drag_from_the_app_onto_a_folder_shows_a_move():
    drop = _Drop(source=object())
    _accept_drop(drop, moves=True)
    assert drop.accepted and drop.action == Qt.MoveAction


def test_a_drag_from_another_program_is_always_told_copied():
    """Explorer deletes the original after a "move": the app has moved it already."""
    drop = _Drop(source=None)
    _accept_drop(drop, moves=True)
    assert drop.accepted and drop.action == Qt.CopyAction


def test_a_copy_or_a_drag_that_only_copies_stays_a_copy():
    for drop, moves in ((_Drop(object()), False), (_Drop(object(), Qt.CopyAction), True)):
        _accept_drop(drop, moves=moves)
        assert drop.accepted and drop.action == Qt.CopyAction


def test_the_move_pointer_is_drawn():
    _ = QApplication.instance() or QApplication([])
    picture = move_cursor(2.0)
    assert not picture.isNull() and picture.width() == 68
    image = picture.toImage()
    assert image.pixelColor(4, 10).alpha() > 0  # the arrow
    assert image.pixelColor(46, 46).alpha() > 0  # the badge
    assert image.pixelColor(66, 2).alpha() == 0  # see-through around them
