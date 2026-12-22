"""Visual search: videos that share frames with a chosen one, at any resolution.

Each video gets a fingerprint: a signature of each of the hover filmstrip's
frames (thumbs.STRIP_N of them, spread over the video, 320 px, kept in the
thumbnail cache, so the hover preview and the search share them). A frame's
signature ignores size, letterboxing and encoding: black borders are cut off,
the picture is reduced to 9×8 and 8×9 grey squares, and each bit says
whether a square is brighter than its neighbour (a "difference hash", 128
bits). Two frames are the same when few bits differ, so a 4K original, its
720p copy and a re-encode all match; blank or faded frames are skipped.

A video is similar when enough of its frames match frames of the other (in
either direction: a clip cut from a longer video counts). Fingerprints are
stored by file key (path, size, time), so a second search over the same
folder only compares. ``Prefingerprinter`` makes them for the library's videos
in the background while nothing plays, so most searches only compare.
"""

from __future__ import annotations

import logging
import os
import threading
from dataclasses import dataclass

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QImage

from .playlist import VIDEO, media_kind
from .thumbs import STRIP_N, ThumbCache, _background_thread, _MpvWorker, file_key

log = logging.getLogger(__name__)

MATCH_BITS = 20  # of 128: frames this close are the same frame
MIN_SCORE = 0.25  # a quarter of the frames (2 of 8) must match
FLAT_SPREAD = 10  # grey levels: a frame flatter than this (black, a fade) isn't compared
CONTENT_LEVEL = 40  # a row or column brighter than this somewhere isn't a black border
WORKERS = 2  # videos read at once (each its own mpv)


def signature(image: QImage) -> int | None:
    """The frame's 128-bit signature, or None for a blank one."""
    if image is None or image.isNull():
        return None
    grey = image.convertToFormat(QImage.Format_Grayscale8).scaled(
        96, 96, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    w, h, line = grey.width(), grey.height(), grey.bytesPerLine()
    data = bytes(grey.constBits())[:line * h]
    rows = [data[y * line:y * line + w] for y in range(h)]
    lit_rows = [y for y in range(h) if max(rows[y]) > CONTENT_LEVEL]
    lit_cols = [x for x in range(w) if any(r[x] > CONTENT_LEVEL for r in rows)]
    if not lit_rows or not lit_cols:
        return None
    top, bottom, left, right = lit_rows[0], lit_rows[-1], lit_cols[0], lit_cols[-1]
    if bottom - top < 8 or right - left < 8:
        return None
    picture = grey.copy(left, top, right - left + 1, bottom - top + 1)
    across = _cells(picture, 9, 8)
    down = _cells(picture, 8, 9)
    if max(across) - min(across) < FLAT_SPREAD:
        return None
    bits = 0
    for y in range(8):
        for x in range(8):
            bits = (bits << 1) | (across[y * 9 + x] < across[y * 9 + x + 1])
    for y in range(8):
        for x in range(8):
            bits = (bits << 1) | (down[y * 8 + x] < down[(y + 1) * 8 + x])
    return bits


def _cells(image: QImage, w: int, h: int) -> list[int]:
    small = image.scaled(w, h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    line = small.bytesPerLine()
    data = bytes(small.constBits())
    return [data[y * line + x] for y in range(h) for x in range(w)]


def score(a: list[int | None], b: list[int | None]) -> float:
    """How much two videos share: the larger of the two fractions of frames
    that have a match in the other (0 if fewer than two frames match)."""
    a = [s for s in a if s is not None]
    b = [s for s in b if s is not None]
    if not a or not b:
        return 0.0
    hits_a = sum(1 for s in a if any((s ^ t).bit_count() <= MATCH_BITS for t in b))
    hits_b = sum(1 for t in b if any((s ^ t).bit_count() <= MATCH_BITS for s in a))
    if max(hits_a, hits_b) < min(2, len(a), len(b)):
        return 0.0
    return max(hits_a / len(a), hits_b / len(b))


def encode(sigs: list[int | None]) -> str:
    return ",".join("" if s is None else format(s, "x") for s in sigs)


def decode(text: str) -> list[int | None]:
    return [int(part, 16) if part else None for part in text.split(",")]


def videos_in(folders: list[str], stop=lambda: False) -> list[str]:
    """Every video under ``folders`` (and their subfolders), once each."""
    seen, out = set(), []
    for folder in folders:
        for here, dirs, names in os.walk(folder):
            if stop():
                return out
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for name in names:
                path = os.path.join(here, name)
                key = os.path.normcase(os.path.abspath(path))
                if key not in seen and media_kind(path) == VIDEO:
                    seen.add(key)
                    out.append(path)
    return out


@dataclass
class Match:
    path: str
    score: float
    size: tuple[int, int] | None  # width, height (None: not known)


class Finder(QObject):
    """One search in the background: the chosen video's fingerprint, then
    every candidate's, compared as they come. Signals arrive on the UI thread."""

    progress = Signal(int, int)  # videos compared, videos in all
    found = Signal(object)  # a Match
    finished = Signal(str)  # "" when done; else why it stopped
    query_size = Signal(object)  # (width, height) of the chosen video, or None

    def __init__(self, cache: ThumbCache, parent=None):
        super().__init__(parent)
        self.cache = cache
        self._stop = False
        self._sizes: dict[str, tuple[int, int]] = {}

    def cancel(self):
        self._stop = True

    def start(self, query: str, folders: list[str]):
        threading.Thread(target=self._run, args=(query, folders), name="similar",
                         daemon=True).start()

    # --- background ------------------------------------------------------------

    def _run(self, query, folders):
        _background_thread()
        workers: list[_MpvWorker] = []
        try:
            first = _MpvWorker(thumbs=True)
            workers.append(first)
            mine = self.fingerprint(query, first)
            self.query_size.emit(self._sizes.get(query))
            if not any(s is not None for s in mine):
                self.finished.emit("No frames could be read from this video")
                return
            this = os.path.normcase(os.path.abspath(query))
            others = [p for p in videos_in(folders, lambda: self._stop)
                      if os.path.normcase(os.path.abspath(p)) != this]
            total = len(others)
            self.progress.emit(0, total)
            lock = threading.Lock()
            state = {"next": 0, "done": 0}

            def work(worker):
                while not self._stop:
                    with lock:
                        i = state["next"]
                        state["next"] += 1
                    if i >= total:
                        return
                    path = others[i]
                    try:
                        value = score(mine, self.fingerprint(path, worker))
                    except Exception:  # noqa: BLE001 - one bad file must not stop the search
                        log.exception("visual search: %s", path)
                        value = 0.0
                    if value >= MIN_SCORE:
                        self.found.emit(Match(path, value, self._sizes.get(path)))
                    with lock:
                        state["done"] += 1
                        done = state["done"]
                    self.progress.emit(done, total)

            threads = []
            for n in range(min(WORKERS, max(1, total))):
                worker = first if n == 0 else _MpvWorker(thumbs=True)
                if n:
                    workers.append(worker)
                t = threading.Thread(target=work, args=(worker,), daemon=True,
                                     name=f"similar-{n}")
                t.start()
                threads.append(t)
            for t in threads:
                t.join()
            self.finished.emit("Stopped" if self._stop else "")
        except Exception as e:  # noqa: BLE001
            log.exception("visual search failed")
            self.finished.emit(f"The search failed: {e}")
        finally:
            for w in workers:
                w.close()

    def fingerprint(self, path: str, worker: _MpvWorker) -> list[int | None]:
        sigs = fingerprint(self.cache, path, worker, lambda: self._stop, self._sizes)
        return sigs if sigs is not None else []


def fingerprint(cache: ThumbCache, path: str, worker: _MpvWorker, stop=lambda: False,
                sizes: dict | None = None, keep_frames=True) -> list[int | None] | None:
    """The video's frame signatures, from the cache or made now; None if
    ``stop()`` said so first (nothing stored). ``keep_frames``: the frames made
    go in the cache as its hover filmstrip; else only their signatures are kept
    (the background pass: a whole library's filmstrips would fill the disk)."""
    sizes = {} if sizes is None else sizes
    st = os.stat(path)
    key = file_key(path, st.st_mtime, st.st_size)
    row = cache.lookup(key)
    if row and row[1] and row[2]:
        sizes[path] = (row[1], row[2])
    stored = cache.fingerprint(key)
    if stored is not None:
        return decode(stored)
    sigs = []
    for i in range(STRIP_N):
        if stop():
            return None
        out = cache.strip_path(key, i)
        if not os.path.exists(out):
            try:
                info, made = worker.run(path, f"{(i + 0.5) * 100 / STRIP_N:.2f}%")
            except TimeoutError:
                sigs.append(None)
                continue
            if info.get("width") and path not in sizes:
                sizes[path] = (info["width"], info["height"])
                cache.store_info(key, info.get("duration"), info["width"], info["height"])
            if not made:
                sigs.append(None)
                continue
            if keep_frames:
                os.makedirs(os.path.dirname(out), exist_ok=True)
                os.replace(made, out)
            else:
                out = made  # in the worker's own folder, emptied before its next frame
        sigs.append(signature(QImage(out)))
    cache.store_fingerprint(key, encode(sigs))
    return sigs


class Prefingerprinter:
    """Fingerprints the library's videos ahead of time, one at a time on one
    low-priority thread, so a visual search over them only compares. It works
    only while ``paused`` is off (the window turns it on whenever something
    plays or a search runs) and stops between two frames when it comes on.
    Videos already done (by file key) are skipped, so each is read once."""

    def __init__(self, cache: ThumbCache):
        self.cache = cache
        self._cond = threading.Condition()
        self._paths: list[str] = []
        self._next = 0
        self._paused = True
        self._stop = False
        self._thread: threading.Thread | None = None
        self.made = 0  # videos fingerprinted (not found done), for the log and tests

    def set_paths(self, paths):
        """The library's files (the videos among them are done in this order)."""
        with self._cond:
            self._paths = [p for p in paths if media_kind(p) == VIDEO]
            self._next = 0
            self._cond.notify_all()
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="prefingerprint", daemon=True)
            self._thread.start()

    def set_paused(self, paused: bool):
        with self._cond:
            if paused != self._paused:
                self._paused = paused
                self._cond.notify_all()

    def remaining(self) -> int:
        with self._cond:
            return max(0, len(self._paths) - self._next)

    def stop(self, wait=2.0):
        with self._cond:
            self._stop = True
            self._cond.notify_all()
        if self._thread is not None:
            self._thread.join(wait)

    def _halted(self) -> bool:
        return self._stop or self._paused

    def _run(self):
        _background_thread()
        worker = None
        try:
            while True:
                with self._cond:
                    while not self._stop and (self._paused or self._next >= len(self._paths)):
                        self._cond.wait()
                    if self._stop:
                        return
                    paths, i = self._paths, self._next
                    self._next += 1
                    path = paths[i]
                try:
                    st = os.stat(path)
                    if self.cache.fingerprint(file_key(path, st.st_mtime, st.st_size)) is not None:
                        continue
                    if worker is None:
                        worker = _MpvWorker(thumbs=True)
                    sigs = fingerprint(self.cache, path, worker, self._halted, keep_frames=False)
                except OSError:
                    continue  # gone, or unreadable
                except Exception:  # noqa: BLE001 - one bad file must not stop the pass
                    log.exception("background fingerprint failed: %s", path)
                    if worker is not None:
                        worker.close()
                        worker = None
                    continue
                if sigs is None:  # paused (or stopped) mid-video: it is done again later
                    with self._cond:
                        if self._paths is paths:
                            self._next = min(self._next, i)
                    continue
                self.made += 1
                if self.made % 100 == 0:
                    log.info("background fingerprints: %d made, %d to look at",
                             self.made, self.remaining())
        finally:
            if worker is not None:
                worker.close()
