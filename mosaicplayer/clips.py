"""Cut a clip out of a video without re-encoding (I and O keys).

The way LosslessCut cuts: FFmpeg copies the streams between the two marks
(``-ss`` before ``-i``, ``-c copy``, ``-avoid_negative_ts make_zero``), so it
takes seconds and loses nothing. As with LosslessCut's keyframe cut, the clip
starts at the keyframe at or just before the In mark.

FFmpeg is not bundled: the one on PATH, a ``DIVA_FFMPEG`` override, one next to
the app (``vendor/ffmpeg``), or the one LosslessCut ships with. Runs only on
this PC; nothing goes over the network.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import threading

from PySide6.QtCore import QObject, Signal

log = logging.getLogger(__name__)

MIN_CLIP_S = 0.1
EXE = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
FASTSTART = {".mp4", ".m4v", ".mov"}  # the index at the front: plays before it has all loaded


def find_ffmpeg(losslesscut_exe: str = "") -> str:
    """The FFmpeg to cut with; "" if there is none."""
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    places = [os.environ.get("DIVA_FFMPEG", ""),
              os.path.join(here, "vendor", "ffmpeg", EXE),
              os.path.join(here, "vendor", "ffmpeg", "bin", EXE)]
    if losslesscut_exe:
        places.append(os.path.join(os.path.dirname(losslesscut_exe), "resources", EXE))
    places.append(shutil.which("ffmpeg") or "")
    if not losslesscut_exe:
        from . import losslesscut
        found = losslesscut.find()
        if found:
            places.append(os.path.join(os.path.dirname(found), "resources", EXE))
    return next((p for p in places if p and os.path.isfile(p)), "")


def stamp(seconds: float) -> str:
    """12 s -> "0m12s", 1 h 2 min 3 s -> "1h02m03s" (for a file name: no colons)."""
    s = int(seconds)
    h, m, s = s // 3600, s % 3600 // 60, s % 60
    return f"{h}h{m:02d}m{s:02d}s" if h else f"{m}m{s:02d}s"


def clip_path(source: str, start: float, end: float) -> str:
    """Beside the video: "Name clip 0m12s-0m45s.mp4", "... (2)" if that is taken."""
    folder, name = os.path.split(source)
    stem, ext = os.path.splitext(name)
    base = f"{stem} clip {stamp(start)}-{stamp(end)}"
    out, n = os.path.join(folder, base + ext), 2
    while os.path.exists(out):
        out = os.path.join(folder, f"{base} ({n}){ext}")
        n += 1
    return out


def command(ffmpeg: str, source: str, out: str, start: float, end: float,
            subtitles=True) -> list[str]:
    ext = os.path.splitext(out)[1].lower()
    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-nostats",
           "-progress", "pipe:1", "-n",
           "-ss", f"{start:.3f}", "-i", source, "-t", f"{end - start:.3f}",
           "-map", "0:v?", "-map", "0:a?"]
    if subtitles:
        cmd += ["-map", "0:s?"]
    cmd += ["-dn", "-c", "copy", "-avoid_negative_ts", "make_zero",
            "-map_metadata", "0", "-map_chapters", "-1"]
    if ext in FASTSTART:
        cmd += ["-movflags", "+faststart"]
    return cmd + [out]


def _working_path(out: str) -> str:
    """Where FFmpeg writes until it has finished (same extension: it picks the
    format from it); renamed to ``out`` at the end."""
    stem, ext = os.path.splitext(out)
    return f"{stem}.cutting{ext}"


class ClipJob(QObject):
    """One cut on a background thread. Signals arrive on the UI thread:
    ``progress(fraction)``, then ``finished(path, error)`` (path "" on failure;
    error "" on success, "cancelled" when cancelled)."""

    progress = Signal(float)
    finished = Signal(str, str)

    def __init__(self, ffmpeg: str, source: str, start: float, end: float, parent=None):
        super().__init__(parent)
        self.ffmpeg, self.source, self.start_s, self.end_s = ffmpeg, source, start, end
        self.out = clip_path(source, start, end)
        self.cancelled = False
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()

    def start(self):
        threading.Thread(target=self._run, name="clip", daemon=True).start()

    def cancel(self):
        with self._lock:
            self.cancelled = True
            if self._proc is not None and self._proc.poll() is None:
                self._proc.kill()

    def _cut(self, work: str, subtitles: bool) -> str:
        """FFmpeg's error text, "" when it worked."""
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0  # no console flash
        with self._lock:
            if self.cancelled:
                return "cancelled"
            self._proc = subprocess.Popen(
                command(self.ffmpeg, self.source, work, self.start_s, self.end_s, subtitles),
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                creationflags=flags, text=True, encoding="utf-8", errors="replace")
        proc = self._proc
        length = max(self.end_s - self.start_s, MIN_CLIP_S)
        errors: list[str] = []
        reader = threading.Thread(target=lambda: errors.append(proc.stderr.read()), daemon=True)
        reader.start()
        for line in proc.stdout:
            key, _, value = line.strip().partition("=")
            if key == "out_time_us" and value.lstrip("-").isdigit():
                self.progress.emit(min(max(int(value) / 1e6 / length, 0.0), 1.0))
        proc.wait()
        reader.join(5)
        if self.cancelled:
            return "cancelled"
        if proc.returncode == 0 and os.path.isfile(work) and os.path.getsize(work) > 0:
            return ""
        return ("".join(errors).strip().splitlines() or [f"FFmpeg stopped ({proc.returncode})"])[-1]

    def _run(self):
        work = _working_path(self.out)
        error = ""
        try:
            error = self._cut(work, subtitles=True)
            if error and error != "cancelled":
                # Subtitles that can't go into this container: without them.
                _remove(work)
                error = self._cut(work, subtitles=False)
            if not error:
                if os.path.exists(self.out):  # (appeared meanwhile)
                    self.out = clip_path(self.source, self.start_s, self.end_s)
                os.replace(work, self.out)
                log.info("clip made (%.1f s)", self.end_s - self.start_s)
        except OSError as e:
            error = str(e)
        finally:
            if error:
                _remove(work)
                if error != "cancelled":
                    log.warning("clip failed: %s", error)
        self.finished.emit("" if error else self.out, error)


def _remove(path: str):
    try:
        os.remove(path)
    except OSError:
        pass
