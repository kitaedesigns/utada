"""Window-mode rules (plan 2.6); no windows needed."""

from PySide6.QtCore import Qt

from mosaicplayer.winmode import FULLSCREEN, MAXIMIZED, NORMAL, mode_of, toggled


def test_a_button_goes_to_its_mode_and_back():
    assert toggled(NORMAL, MAXIMIZED) == MAXIMIZED
    assert toggled(MAXIMIZED, MAXIMIZED) == NORMAL
    assert toggled(FULLSCREEN, MAXIMIZED) == MAXIMIZED  # not the active button
    assert toggled(NORMAL, FULLSCREEN) == FULLSCREEN
    assert toggled(MAXIMIZED, FULLSCREEN, MAXIMIZED) == FULLSCREEN
    assert toggled(FULLSCREEN, FULLSCREEN, NORMAL) == NORMAL
    assert toggled(FULLSCREEN, FULLSCREEN, MAXIMIZED) == MAXIMIZED


def test_minimized_windows_keep_their_mode():
    low = Qt.WindowMinimized
    assert mode_of(Qt.WindowNoState) == mode_of(low) == NORMAL
    assert mode_of(low | Qt.WindowMaximized) == MAXIMIZED
    assert mode_of(low | Qt.WindowFullScreen) == FULLSCREEN
