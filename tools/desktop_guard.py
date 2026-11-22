"""Run the app tests on another Windows virtual desktop, out of the way (dev only).

    $env:PYTHONPATH = "tools"; $env:DIVA_TEST_DESKTOP = "2"   # 2 is the default
    python -m pytest -p desktop_guard tests/test_app_smoke.py

A script can ``import desktop_guard`` before it creates windows. libmpv must be on PATH.
While loaded, for this process only:

* windows are cloaked, moved to that desktop before they show, and uncloaked only
  once they have settled there. A watchdog cloaks and moves any that stray;
* no window can be activated, so Windows never switches desktops to follow one
  (``activateWindow`` makes a window active for Qt's shortcuts only);
* the real mouse is neither read nor moved, tooltips don't show, mpv plays to a null
  audio device.

Only documented APIs are used, on the process's own windows. A summary goes to
stderr at exit: ``seen_elsewhere`` and ``focus_taken`` must be 0.
"""

import atexit
import ctypes
import os
import sys
import threading
import time
import uuid
import warnings
import winreg
from ctypes import wintypes as w

import mpv
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QCursor, QMouseEvent, QWindow
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QToolTip, QWidget

HCBT_ACTIVATE = 5
WH_CBT = 5
DWMWA_CLOAK = 13
DWMWA_CLOAKED = 14
SETTLE_CHECKS = 8  # watchdog rounds on the target before a window is uncloaked
CHECK_S = 0.015

user = ctypes.WinDLL("user32", use_last_error=True)
kernel = ctypes.WinDLL("kernel32")
dwm = ctypes.WinDLL("dwmapi")
ole = ctypes.WinDLL("ole32")
user.GetForegroundWindow.restype = w.HWND

_HOOK = ctypes.WINFUNCTYPE(w.LPARAM, ctypes.c_int, w.WPARAM, w.LPARAM)
_ENUM = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
user.CallNextHookEx.argtypes = [w.HANDLE, ctypes.c_int, w.WPARAM, w.LPARAM]
user.CallNextHookEx.restype = w.LPARAM
user.SetWindowsHookExW.argtypes = [ctypes.c_int, _HOOK, w.HINSTANCE, w.DWORD]
user.SetWindowsHookExW.restype = w.HANDLE


def _desktop_id(number: int) -> bytes:
    path = r"Software\Microsoft\Windows\CurrentVersion\Explorer\VirtualDesktops"
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
        ids = bytes(winreg.QueryValueEx(key, "VirtualDesktopIDs")[0])
    if number < 1 or len(ids) < 16 * number:
        raise RuntimeError(f"There is no virtual desktop {number}")
    return ids[16 * (number - 1):16 * number]


TARGET = _desktop_id(int(os.environ.get("DIVA_TEST_DESKTOP", "2")))


class _Desktops:
    """IVirtualDesktopManager (one per thread)."""

    def __init__(self):
        ole.CoInitialize(None)
        self._it = ctypes.c_void_p()
        clsid = uuid.UUID("aa509086-5ca9-4c25-8f95-589d3c07b48a").bytes_le
        iid = uuid.UUID("a5cd92ff-29be-454c-8d04-d82879fb3f1b").bytes_le
        hr = ole.CoCreateInstance(clsid, None, 1 | 4, iid, ctypes.byref(self._it))
        if hr:
            raise ctypes.WinError(hr)
        table = ctypes.cast(self._it, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        method = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, w.HWND, ctypes.c_char_p)
        self._get, self._move = method(table[4]), method(table[5])

    def of(self, hwnd) -> bytes:
        found = ctypes.create_string_buffer(16)
        self._get(self._it, hwnd, found)
        return found.raw

    def move(self, hwnd):
        self._move(self._it, hwnd, TARGET)


def _cloak(hwnd, on: bool):
    value = w.BOOL(on)
    dwm.DwmSetWindowAttribute(w.HWND(hwnd), DWMWA_CLOAK, ctypes.byref(value), 4)


def _cloaked(hwnd) -> bool:
    value = w.DWORD()
    dwm.DwmGetWindowAttribute(w.HWND(hwnd), DWMWA_CLOAKED, ctypes.byref(value), 4)
    return bool(value.value)


@_HOOK
def _refuse_activation(code, wparam, lparam):
    if code == HCBT_ACTIVATE:
        return 1
    return user.CallNextHookEx(None, code, wparam, lparam)


if not user.SetWindowsHookExW(WH_CBT, _refuse_activation, None, kernel.GetCurrentThreadId()):
    raise ctypes.WinError(ctypes.get_last_error())

_desktops = _Desktops()
_settling: dict[int, int] = {}  # hwnd -> rounds seen on the target while cloaked
_lock = threading.Lock()  # cloaking by the UI thread vs. uncloaking by the watchdog
_stats = {"checks": 0, "seen_elsewhere": 0, "focus_taken": 0}


def _placed(original, shows=lambda args: True):
    def run(self, *args):
        if shows(args) and self.isWindow():
            self.setAttribute(Qt.WA_ShowWithoutActivating)
            hwnd = int(self.winId())
            if not self.isVisible():
                with _lock:
                    _cloak(hwnd, True)
                    _settling[hwnd] = 0
            _desktops.move(hwnd)
            result = original(self, *args)
            if _desktops.of(hwnd) != TARGET:
                _desktops.move(hwnd)
            return result
        return original(self, *args)
    return run


for _name in ("show", "showMaximized", "showFullScreen", "showNormal", "showMinimized"):
    setattr(QWidget, _name, _placed(getattr(QWidget, _name)))
QWidget.setVisible = _placed(QWidget.setVisible, lambda args: bool(args[0]))


def _activate_for_qt(self):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        QApplication.setActiveWindow(self.window())


def _click(widget, button, modifiers, pos, *_):
    point = QPointF(pos)
    for kind, held in ((QEvent.MouseButtonPress, button),
                       (QEvent.MouseButtonRelease, Qt.NoButton)):
        QApplication.sendEvent(widget, QMouseEvent(kind, point, widget.mapToGlobal(point),
                                                   button, held, modifiers))


QWidget.activateWindow = _activate_for_qt
QWindow.requestActivate = lambda self: None
QToolTip.showText = staticmethod(lambda *args, **kwargs: None)
QCursor.pos = staticmethod(lambda *args: QPoint(-30000, -30000))
QTest.mouseClick = staticmethod(_click)

_mpv_init = mpv.MPV.__init__


def _silent_player(self, *args, **kwargs):
    kwargs["ao"] = "null"
    _mpv_init(self, *args, **kwargs)


mpv.MPV.__init__ = _silent_player


def _watch():
    desktops = _Desktops()
    pid = kernel.GetCurrentProcessId()

    @_ENUM
    def check(hwnd, _):
        owner, box = w.DWORD(), w.RECT()
        handle = w.HWND(hwnd)
        user.GetWindowThreadProcessId(handle, ctypes.byref(owner))
        if owner.value != pid or not user.IsWindowVisible(handle):
            return True
        user.GetWindowRect(handle, ctypes.byref(box))
        if box.right <= box.left or box.bottom <= box.top:
            return True  # zero-size helper windows
        with _lock:
            if desktops.of(hwnd) != TARGET:
                if not user.IsWindowVisible(handle):
                    return True  # closed meanwhile
                if not _cloaked(hwnd):
                    _stats["seen_elsewhere"] += 1
                _cloak(hwnd, True)
                _settling[hwnd] = 0
                desktops.move(hwnd)
            elif hwnd in _settling:
                _settling[hwnd] += 1
                if _settling[hwnd] >= SETTLE_CHECKS:
                    del _settling[hwnd]
                    _cloak(hwnd, False)
        return True

    while True:
        user.EnumWindows(check, 0)
        owner = w.DWORD()
        user.GetWindowThreadProcessId(w.HWND(user.GetForegroundWindow()), ctypes.byref(owner))
        _stats["focus_taken"] += owner.value == pid
        _stats["checks"] += 1
        time.sleep(CHECK_S)


threading.Thread(target=_watch, name="desktop-guard", daemon=True).start()


@atexit.register
def report():
    print("desktop_guard: " + " ".join(f"{k}={v}" for k, v in _stats.items()),
          file=sys.__stderr__, flush=True)
