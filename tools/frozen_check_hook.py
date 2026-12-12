"""PyInstaller runtime hook for the *test* build only (tools/check_frozen.py).

Loads the desktop guard (windows on virtual desktop 2, never focused), then,
DIVA_CHECK_SECONDS after the window opens, writes a report to DIVA_CHECK_REPORT
(diagnostics, frames drawn per tile, the DLLs the process has loaded) and quits.
Never part of the release build.
"""
import ctypes
import importlib
import json
import os
import sys
from ctypes import wintypes as w

if sys.stderr is None:  # a windowed exe has none: the guard's summary goes here
    sys.stderr = open(os.environ["DIVA_CHECK_REPORT"] + ".err", "w", encoding="utf-8",
                      buffering=1)

from mosaicplayer._bundle import use_bundled_libmpv

use_bundled_libmpv()  # the guard imports mpv
importlib.import_module("desktop_guard")  # windows on desktop 2, never focused
from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402


def _modules() -> list[str]:
    psapi = ctypes.WinDLL("psapi")
    kernel = ctypes.WinDLL("kernel32")
    kernel.GetCurrentProcess.restype = w.HANDLE
    proc = kernel.GetCurrentProcess()
    arr = (w.HMODULE * 2048)()
    need = w.DWORD()
    psapi.EnumProcessModulesEx.argtypes = [w.HANDLE, ctypes.c_void_p, w.DWORD,
                                           ctypes.POINTER(w.DWORD), w.DWORD]
    psapi.EnumProcessModulesEx(proc, arr, ctypes.sizeof(arr), ctypes.byref(need), 3)
    psapi.GetModuleFileNameExW.argtypes = [w.HANDLE, w.HMODULE, w.LPWSTR, w.DWORD]
    names = []
    for i in range(need.value // ctypes.sizeof(w.HMODULE)):
        buf = ctypes.create_unicode_buffer(1024)
        psapi.GetModuleFileNameExW(proc, arr[i], buf, 1024)
        names.append(buf.value)
    return names


def _report():
    from mosaicplayer import support
    app = QApplication.instance()
    win = next(x for x in app.topLevelWidgets() if hasattr(x, "canvas"))
    c = win.canvas
    out = {
        "diagnostics": support.diagnostics(c, win.cfg),
        "tiles": [{"name": os.path.basename(t.entry.path), "kind": t.entry.kind,
                   "frames": t.frames_drawn, "error": t.error} for t in c.tiles],
        "modules": _modules(),
    }
    with open(os.environ["DIVA_CHECK_REPORT"], "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1)
    win.close()
    app.quit()


_exec = QApplication.exec


def _exec_with_report(*_args):
    QTimer.singleShot(int(float(os.environ.get("DIVA_CHECK_SECONDS", "10")) * 1000), _report)
    return _exec()


QApplication.exec = _exec_with_report
