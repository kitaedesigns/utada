"""Window modes (plan 2.6): normal, maximized, full screen; plus always on top.

Qt's window state is the single source of truth (Windows can change it too: the
title bar, Win+arrows). There is no borderless mode.
"""

from __future__ import annotations

import logging
import sys

from PySide6.QtCore import Qt

log = logging.getLogger(__name__)

NORMAL = "normal"
MAXIMIZED = "maximized"
FULLSCREEN = "fullscreen"


def mode_of(state) -> str:
    """The mode in a Qt window state. A minimized window keeps its mode."""
    if state & Qt.WindowFullScreen:
        return FULLSCREEN
    if state & Qt.WindowMaximized:
        return MAXIMIZED
    return NORMAL


def toggled(current: str, button: str, before_fullscreen: str = NORMAL) -> str:
    """The mode after pressing ``button`` (MAXIMIZED or FULLSCREEN): its mode, or
    the previous one if it is the active button."""
    if button != current:
        return button
    return before_fullscreen if button == FULLSCREEN else NORMAL


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _user32 = ctypes.WinDLL("user32", use_last_error=True)  # our own copy: argtypes set below
    _user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.GetWindowLongW.restype = ctypes.c_long
    _user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                     ctypes.c_int, ctypes.c_int, wintypes.UINT]
    _user32.SetWindowPos.restype = wintypes.BOOL
    _GWL_EXSTYLE = -20
    _WS_EX_TOPMOST = 0x8
    _HWND_TOPMOST, _HWND_NOTOPMOST = -1, -2
    _NOSIZE_NOMOVE_NOACTIVATE = 0x1 | 0x2 | 0x10

    def is_topmost(hwnd: int) -> bool:
        return bool(_user32.GetWindowLongW(hwnd, _GWL_EXSTYLE) & _WS_EX_TOPMOST)

    def set_topmost(hwnd: int, on: bool) -> None:
        """Always on top, without Qt's window flag: changing that hides and re-shows
        the window, drops the maximized style (Restore then keeps the maximized
        size) and knocks a full-screen window out of full screen."""
        if is_topmost(hwnd) == on:
            return
        if not _user32.SetWindowPos(hwnd, _HWND_TOPMOST if on else _HWND_NOTOPMOST,
                                    0, 0, 0, 0, _NOSIZE_NOMOVE_NOACTIVATE):
            log.warning("could not change always on top (Windows error %s)",
                        ctypes.get_last_error())
