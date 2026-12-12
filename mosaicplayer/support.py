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


def _private(text: str) -> str:
    """Your home folder (and so your user name) shows as ~."""
    home = str(Path.home())
    for form in {home, home.replace("\\", "/")}:
        text = text.replace(form, "~")
    return text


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
