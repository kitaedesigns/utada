"""Log file and diagnostics (for bug reports). The app makes no network calls
(build plan rule 7): nothing here leaves the PC unless you paste it somewhere."""

from __future__ import annotations

import collections
import logging
import logging.handlers
import os
import platform
import sys
import time
from pathlib import Path

from PySide6.QtCore import QStandardPaths

from . import APP_NAME, __version__

LOG_MAX_BYTES = 2_500_000  # app.log plus one older file: about 5 MB at most (plan Phase 3)


def log_dir() -> Path:
    """%LOCALAPPDATA%\\Diva Video Player\\logs on Windows (~/.local/share/... on Linux);
    inside ``DIVA_CONFIG_DIR`` when that is set (a separate profile, as in tests)."""
    override = os.environ.get("DIVA_CONFIG_DIR")
    if override:
        return Path(override) / "logs"
    base = QStandardPaths.writableLocation(QStandardPaths.GenericDataLocation)
    return Path(base) / APP_NAME / "logs"


class RecentProblems(logging.Handler):
    """The last warnings and errors, for "Copy diagnostics"."""

    def __init__(self, keep: int = 30):
        super().__init__(logging.WARNING)
        self.records: collections.deque[str] = collections.deque(maxlen=keep)
        self.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))

    def emit(self, record):
        try:
            self.records.append(self.format(record))
        except Exception:  # never let logging break the app
            pass


recent_problems = RecentProblems()
logging.getLogger("mosaicplayer").addHandler(recent_problems)


def setup_logging(debug: bool) -> None:
    """Log to the terminal and to app.log (rotated, about 5 MB at most)."""
    terminal = logging.StreamHandler()
    terminal.setLevel(logging.DEBUG if debug else logging.WARNING)
    handlers: list[logging.Handler] = [terminal]
    try:
        folder = log_dir()
        folder.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.handlers.RotatingFileHandler(
            folder / "app.log", maxBytes=LOG_MAX_BYTES, backupCount=1, encoding="utf-8"))
    except OSError:
        pass  # read-only home or similar: terminal only
    logging.basicConfig(level=logging.DEBUG if debug else logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("mosaicplayer").info("%s %s on %s", APP_NAME, __version__, sys.platform)

    def log_uncaught(kind, value, tb):
        logging.getLogger("mosaicplayer").error("Unexpected error", exc_info=(kind, value, tb))

    sys.excepthook = log_uncaught  # errors in Qt callbacks end up in the log too
    # Qt's own warnings, and above all a fatal one (Qt then ends the app at once,
    # which Windows records only as a crash in Qt6Core.dll), go to app.log.
    # (Not faulthandler: mpv's Lua throws and catches Windows exceptions all the
    # time, and dumping every thread for each of those crashed the app itself.)
    from PySide6.QtCore import QtMsgType, qInstallMessageHandler
    qt_log = logging.getLogger("mosaicplayer.qt")
    levels = {QtMsgType.QtDebugMsg: logging.DEBUG, QtMsgType.QtInfoMsg: logging.INFO,
              QtMsgType.QtWarningMsg: logging.WARNING, QtMsgType.QtCriticalMsg: logging.ERROR,
              QtMsgType.QtFatalMsg: logging.CRITICAL}

    seen: dict[str, int] = {}

    def qt_message(kind, _context, message):
        seen[message] = seen.get(message, 0) + 1
        if seen[message] > 3 and kind != QtMsgType.QtFatalMsg:
            return  # the same warning again (a paint bug repeats every frame)
        qt_log.log(levels.get(kind, logging.WARNING), "%s", message)
        if kind == QtMsgType.QtFatalMsg:
            for handler in logging.getLogger().handlers:
                handler.flush()

    qInstallMessageHandler(qt_message)


def _private(text: str) -> str:
    """Your home folder (and so your user name) shows as ~."""
    home = str(Path.home())
    for form in {home, home.replace("\\", "/")}:
        text = text.replace(form, "~")
    return text


def com_ready() -> bool:
    """Whether this thread still has COM set up (Windows; always True elsewhere)."""
    if sys.platform != "win32":
        return True
    import ctypes
    kind, qualifier = ctypes.c_int(), ctypes.c_int()
    return ctypes.windll.ole32.CoGetApartmentType(ctypes.byref(kind),
                                                  ctypes.byref(qualifier)) == 0


def terminate_player(player) -> None:
    """Close an mpv player on this thread without undoing this thread's COM setup.

    mpv's Windows audio output (WASAPI) ends with a CoUninitialize() on whichever
    thread closes the player, with no CoInitialize there to match it. Closed on
    the GUI thread, two or three players took that thread's COM away, and with it
    Windows drag-and-drop: every drop was refused, and a later drag crashed in
    combase.dll (seen 2026-12-20). One extra CoInitializeEx first keeps the count
    balanced; a player without sound leaves it one higher, which does no harm."""
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.ole32.CoInitializeEx(None, 0x2)  # COINIT_APARTMENTTHREADED
    player.terminate()
    if not com_ready():
        logging.getLogger(__name__).error("COM was undone on this thread by closing a "
                                          "player: drag-and-drop will fail until restart")


def mpv_version() -> str:
    try:
        import mpv
        player = mpv.MPV(vo="null", ao="null", video=False, audio=False)
        try:
            return f"{player.mpv_version}, {player.ffmpeg_version}"
        finally:
            player.terminate()
    except Exception as e:  # noqa: BLE001
        return f"unknown ({e.__class__.__name__})"


def process_usage() -> tuple[float, int] | None:
    """(CPU seconds used so far, working-set bytes) of this process; None off Windows
    or if Windows won't say. For the footer's performance readout."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    class _Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]

    try:
        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        k32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        psapi = ctypes.windll.psapi
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
        me = k32.GetCurrentProcess()
        times = [wintypes.FILETIME() for _ in range(4)]
        if not k32.GetProcessTimes(me, *[ctypes.byref(t) for t in times]):
            return None
        kernel, user = ((t.dwHighDateTime << 32 | t.dwLowDateTime) / 1e7 for t in times[2:])
        counters = _Counters()
        counters.cb = ctypes.sizeof(counters)
        if not psapi.GetProcessMemoryInfo(me, ctypes.byref(counters), counters.cb):
            return None
        return kernel + user, counters.WorkingSetSize
    except (OSError, AttributeError, ctypes.ArgumentError):
        return None


def stats_text(tiles, fps: float, cpu: float | None, ram: int | None) -> str:
    """The footer's readout: "60 fps · GPU 4/4 · 0 dropped · CPU 12% · 1.4 GB"."""
    videos = [t for t in tiles if t.entry.kind == "video" and not t.error]
    parts = [f"{fps:.0f} fps"]
    if videos:
        parts.append(f"GPU {sum(1 for t in videos if t.on_gpu)}/{len(videos)}")
        parts.append(f"{sum(t.dropped_frames for t in videos)} dropped")
    if cpu is not None:
        parts.append(f"CPU {cpu:.0f}%")
    if ram is not None:
        parts.append(f"{ram / 1024 ** 3:.1f} GB")
    return "  ·  ".join(parts)


def diagnostics(canvas, cfg) -> str:
    """Text for Help > Copy diagnostics."""
    import PySide6
    from PySide6.QtCore import qVersion
    gl = getattr(canvas, "gl_info", {})
    lines = [
        f"{APP_NAME} {__version__}",
        f"Time: {time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"Windows: {platform.platform()}" if sys.platform == "win32" else f"OS: {platform.platform()}",
        f"Python {platform.python_version()}, Qt {qVersion()}, PySide6 {PySide6.__version__}",
        f"mpv: {mpv_version()}",
        f"GPU: {gl.get('renderer', '?')} ({gl.get('vendor', '?')})",
        f"OpenGL / driver: {gl.get('version', '?')}",
        f"Settings: decoder {cfg.decoder_mode}, GPU API {cfg.hwdec_api}, "
        f"videos playing at once {cfg.max_playing or 'Auto'}, enhance {cfg.enhance_preset}",
        f"Wall: {len(canvas.tiles)} tile(s)",
    ]
    for t in canvas.tiles:
        w, h = t.size
        state = t.error or ("paused" if t.paused else "playing")
        dec = "-" if t.entry.kind != "video" else (t._hwdec_current if t.on_gpu else "CPU")
        lines.append(f"  {os.path.basename(t.entry.path)}: {t.entry.kind}, {w}x{h}, "
                     f"decoding {dec}, {state}")
    lines.append("Recent warnings and errors:")
    lines += [f"  {r}" for r in recent_problems.records] or ["  (none)"]
    return _private("\n".join(lines))
