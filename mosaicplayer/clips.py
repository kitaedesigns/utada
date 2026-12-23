"""Cut a clip out of a video without re-encoding (I, O and Shift+O).

The way LosslessCut does it: each part (I to O) is copied out by FFmpeg
without decoding it (``-ss`` before ``-i``, ``-c copy``, ``-avoid_negative_ts
make_zero``), and several parts are then joined in the order they were marked
with FFmpeg's concat demuxer, again copying. Nothing is re-encoded, so it takes
seconds and loses nothing. As with LosslessCut's keyframe cut, each part starts
at the keyframe at or just before its In mark.

FFmpeg is not bundled: the one on PATH, a ``DIVA_FFMPEG`` override, one next to
the app (``vendor/ffmpeg``), or the one LosslessCut ships with. Runs only on
this PC; nothing goes over the network.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import tempfile
import threading

from PySide6.QtCore import QObject, Signal

log = logging.getLogger(__name__)

MIN_CLIP_S = 0.1
EXE = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
FASTSTART = {".mp4", ".m4v", ".mov"}  # the index at the front: plays before it has all loaded
JOIN_SHARE = 0.1  # of the progress bar: joining the parts (copying them all once more)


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


def total(segments) -> float:
    return sum(max(0.0, b - a) for a, b in segments)


def clip_path(source: str, segments, taken=()) -> str:
    """Beside the video: "Name clip 0m12s-0m45s.mp4" for one part, "Name clip
    3 parts 1m05s.mp4" for several; "... (2)" if that is taken (on disk, or in
    ``taken``: clips still being cut)."""
    folder, name = os.path.split(source)
    stem, ext = os.path.splitext(name)
    if len(segments) == 1:
        (a, b), = segments
        base = f"{stem} clip {stamp(a)}-{stamp(b)}"
    else:
        base = f"{stem} clip {len(segments)} parts {stamp(total(segments))}"
    out, n = os.path.join(folder, base + ext), 2
    taken = {os.path.normcase(p) for p in taken}
    while (os.path.exists(out) or os.path.exists(_working_path(out))
           or os.path.normcase(out) in taken):
        out = os.path.join(folder, f"{base} ({n}){ext}")
        n += 1
    return out


def _tail(cmd: list[str], out: str) -> list[str]:
    if os.path.splitext(out)[1].lower() in FASTSTART:
        cmd += ["-movflags", "+faststart"]
    return cmd + [out]


def _head(ffmpeg: str) -> list[str]:
    return [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-nostats",
            "-progress", "pipe:1", "-n"]


def command(ffmpeg: str, source: str, out: str, start: float, end: float,
            subtitles=True) -> list[str]:
    """One part, copied out of ``source``."""
    cmd = _head(ffmpeg) + ["-ss", f"{start:.3f}", "-i", source, "-t", f"{end - start:.3f}",
                           "-map", "0:v?", "-map", "0:a?"]
    if subtitles:
        cmd += ["-map", "0:s?"]
    cmd += ["-dn", "-c", "copy", "-avoid_negative_ts", "make_zero",
            "-map_metadata", "0", "-map_chapters", "-1"]
    return _tail(cmd, out)


def join_command(ffmpeg: str, listing: str, out: str) -> list[str]:
    """The parts listed in ``listing`` (concat demuxer), one after another."""
    return _tail(_head(ffmpeg) + ["-f", "concat", "-safe", "0", "-i", listing, "-map", "0",
                                  "-c", "copy", "-avoid_negative_ts", "make_zero"], out)


def _working_path(out: str) -> str:
    """Where FFmpeg writes until it has finished (same extension: it picks the
    format from it); renamed to ``out`` at the end."""
    stem, ext = os.path.splitext(out)
    return f"{stem}.cutting{ext}"


def _hide(path: str):
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.kernel32.SetFileAttributesW(path, 0x2)  # FILE_ATTRIBUTE_HIDDEN
        except Exception:  # noqa: BLE001 - a nicety
            pass


class ClipJob(QObject):
    """One clip (one or more parts) on a background thread. Signals arrive on
    the UI thread: ``progress(fraction)``, then ``finished(path, error)`` (path
    "" on failure; error "" on success, "cancelled" when cancelled)."""

    progress = Signal(float)
    finished = Signal(str, str)

    def __init__(self, ffmpeg: str, source: str, segments, parent=None, taken=()):
        super().__init__(parent)
        self.ffmpeg, self.source = ffmpeg, source
        self.segments = [(float(a), float(b)) for a, b in segments]
        self.out = clip_path(source, self.segments, taken)
        self.cancelled = False
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()

    def start(self):
        threading.Thread(target=self._run, name="clip", daemon=True).start()

    def cancel(self):
        """Stop it (one not started yet won't start: ``finished`` says cancelled)."""
        with self._lock:
            self.cancelled = True
            if self._proc is not None and self._proc.poll() is None:
                self._proc.kill()

    def _ffmpeg(self, cmd: list[str], out: str, length: float, base: float, share: float) -> str:
        """Run FFmpeg; its error text, "" when ``out`` was made. Progress goes
        from ``base`` to ``base + share`` as it gets through ``length`` seconds."""
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0  # no console flash
        with self._lock:
            if self.cancelled:
                return "cancelled"
            self._proc = subprocess.Popen(
                cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                creationflags=flags, text=True, encoding="utf-8", errors="replace")
        proc = self._proc
        length = max(length, MIN_CLIP_S)
        errors: list[str] = []
        reader = threading.Thread(target=lambda: errors.append(proc.stderr.read()), daemon=True)
        reader.start()
        for line in proc.stdout:
            key, _, value = line.strip().partition("=")
            if key == "out_time_us" and value.lstrip("-").isdigit():
                done = min(max(int(value) / 1e6 / length, 0.0), 1.0)
                self.progress.emit(base + share * done)
        proc.wait()
        reader.join(5)
        if self.cancelled:
            return "cancelled"
        if proc.returncode == 0 and os.path.isfile(out) and os.path.getsize(out) > 0:
            return ""
        return ("".join(errors).strip().splitlines() or [f"FFmpeg stopped ({proc.returncode})"])[-1]

    def _part(self, out: str, start: float, end: float, base: float, share: float) -> str:
        error = self._ffmpeg(command(self.ffmpeg, self.source, out, start, end), out,
                             end - start, base, share)
        if error and error != "cancelled":
            # Subtitles that can't go into this container: without them.
            _remove(out)
            error = self._ffmpeg(command(self.ffmpeg, self.source, out, start, end, False), out,
                                 end - start, base, share)
        return error

    def _run(self):
        work = _working_path(self.out)
        parts_dir = None
        error = ""
        try:
            if len(self.segments) == 1:
                (a, b), = self.segments
                error = self._part(work, a, b, 0.0, 1.0)
            else:
                # The parts go in a hidden folder beside the video (same drive:
                # no copying across; the library skips folders starting with ".").
                parts_dir = tempfile.mkdtemp(prefix=".diva-clip-", dir=os.path.dirname(self.out))
                _hide(parts_dir)
                ext = os.path.splitext(self.source)[1]
                length, base, names = total(self.segments) or 1.0, 0.0, []
                for i, (a, b) in enumerate(self.segments):
                    name = f"part{i:03d}{ext}"
                    share = (1 - JOIN_SHARE) * (b - a) / length
                    error = self._part(os.path.join(parts_dir, name), a, b, base, share)
                    if error:
                        break
                    names.append(name)
                    base += share
                if not error:
                    listing = os.path.join(parts_dir, "parts.txt")
                    with open(listing, "w", encoding="utf-8") as f:
                        f.writelines(f"file '{n}'\n" for n in names)  # plain names: nothing to escape
                    error = self._ffmpeg(join_command(self.ffmpeg, listing, work), work,
                                         total(self.segments), 1 - JOIN_SHARE, JOIN_SHARE)
            if not error:
                if os.path.exists(self.out):  # (appeared meanwhile)
                    self.out = clip_path(self.source, self.segments)
                os.replace(work, self.out)
                log.info("clip made: %d part(s), %.1f s", len(self.segments), total(self.segments))
        except OSError as e:
            error = str(e)
        finally:
            if parts_dir is not None:
                shutil.rmtree(parts_dir, ignore_errors=True)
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
