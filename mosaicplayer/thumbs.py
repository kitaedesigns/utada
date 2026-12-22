"""Thumbnails and file details for the library (plan 2.7).

* A disk cache in %LOCALAPPDATA%\\Diva Video Player\\thumbs: one JPEG per file,
  keyed by path + modified time + size (an edited file gets a new one), with
  an index (SQLite) holding each file's duration and resolution. The cache
  has a size cap (default 1 GB); the least recently used thumbnails go first.
* ``ThumbService`` makes thumbnails and reads details on background threads,
  newest request first (the items on screen), and reports back with signals.
  Thumbnails already on disk are read by a thread of their own, so they show
  at once even while the makers are busy with new videos.

Thumbnails: video = a frame near 10 % (the first frame if that fails), GIF =
the first frame, image = a downscaled copy. Images Qt can read are scaled by
Qt (fast, and EXIF rotation is applied); everything else goes through libmpv
with its image output. Video thumbnails decode on the CPU: for one frame,
starting a hardware decoder costs more than it saves (measured 2026-12-10:
60-200 ms per video on the CPU, 380-850 ms with d3d11va-copy).
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import time

from PySide6.QtCore import QObject, QSize, Signal
from PySide6.QtGui import QImage, QImageIOHandler, QImageReader

from . import APP_NAME
from .playlist import GIF, IMAGE, VIDEO, media_kind

log = logging.getLogger(__name__)

THUMB_PX = 320  # long side of the stored thumbnail
DEFAULT_CAP_MB = 1024
JOB_TIMEOUT_S = 10.0
TRIM_EVERY = 100  # new thumbnails between checks of the size cap
MAX_PENDING = 400  # older requests (scrolled past) are dropped beyond this
STRIP_N = 8  # hover preview (2.14): frames across a video, made when it is hovered
FAILED = -1  # index "thumb" value: no thumbnail can be made (corrupt file)
_cache_dir_override: str | None = None


def cache_dir() -> str:
    """%LOCALAPPDATA%\\Diva Video Player\\thumbs (tests set DIVA_CACHE_DIR)."""
    if _cache_dir_override:
        return _cache_dir_override
    override = os.environ.get("DIVA_CACHE_DIR")
    if override:
        return os.path.join(override, "thumbs")
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, APP_NAME, "thumbs")


def file_key(path: str, modified: float, size: int) -> str:
    """Same file, same key; an edited, replaced or moved file gets a new one."""
    text = f"{os.path.normcase(os.path.abspath(path))}|{int(modified * 1e6)}|{size}"
    return hashlib.sha1(text.encode("utf-8", "surrogatepass")).hexdigest()


class ThumbCache:
    """The JPEG files plus the index. Thread-safe (one lock)."""

    def __init__(self, folder: str | None = None, cap_mb=DEFAULT_CAP_MB):
        self.folder = folder or cache_dir()
        self.cap_bytes = int(cap_mb) * 1024 * 1024
        os.makedirs(self.folder, exist_ok=True)
        self._lock = threading.Lock()
        self._db = self._open()
        self._used: dict[str, float] = {}  # last-used times not yet written

    def _open(self) -> sqlite3.Connection:
        path = os.path.join(self.folder, "index.db")
        try:
            db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""CREATE TABLE IF NOT EXISTS items (
                key TEXT PRIMARY KEY, duration REAL, width INTEGER, height INTEGER,
                thumb INTEGER DEFAULT 0, bytes INTEGER DEFAULT 0, used REAL DEFAULT 0)""")
            # Visual search (similar.py): each video's frame signatures, by file key.
            db.execute("CREATE TABLE IF NOT EXISTS fingerprints (key TEXT PRIMARY KEY, data TEXT)")
            return db
        except sqlite3.DatabaseError:
            # A damaged index: start a new cache (it is only a cache).
            log.warning("thumbnail index damaged; starting a new one")
            for name in os.listdir(self.folder):
                if name.startswith("index.db"):
                    os.remove(os.path.join(self.folder, name))
            return self._open()

    def jpg_path(self, key: str) -> str:
        return os.path.join(self.folder, key[:2], key + ".jpg")

    def strip_path(self, key: str, i: int) -> str:
        """Frame ``i`` of the hover filmstrip, next to the thumbnail (trimmed with it)."""
        return self.jpg_path(key)[:-4] + f".s{i}.jpg"

    def lookup(self, key: str):
        """(duration, width, height, thumb) or None if the file was never seen."""
        with self._lock:
            row = self._db.execute(
                "SELECT duration, width, height, thumb FROM items WHERE key=?", (key,)).fetchone()
        return row

    def lookup_many(self, keys: list[str]) -> dict:
        found = {}
        with self._lock:
            for start in range(0, len(keys), 500):
                chunk = keys[start:start + 500]
                marks = ",".join("?" * len(chunk))
                for row in self._db.execute(
                        f"SELECT key, duration, width, height, thumb FROM items WHERE key IN ({marks})",
                        chunk):
                    found[row[0]] = row[1:]
        return found

    def has_thumb(self, key: str) -> bool:
        row = self.lookup(key)
        return bool(row and row[3] == 1 and os.path.exists(self.jpg_path(key)))

    def failed(self, key: str) -> bool:
        """No thumbnail can be made for this version of the file (tried before)."""
        row = self.lookup(key)
        return bool(row and row[3] == FAILED)

    def touch(self, key: str):
        self._used[key] = time.time()

    def fingerprint(self, key: str) -> str | None:
        with self._lock:
            row = self._db.execute("SELECT data FROM fingerprints WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    def store_fingerprint(self, key: str, data: str):
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO fingerprints (key, data) VALUES (?,?)",
                             (key, data))

    def store_info(self, key: str, duration, width, height):
        with self._lock:
            self._db.execute(
                "INSERT INTO items (key, duration, width, height, used) VALUES (?,?,?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET duration=COALESCE(excluded.duration, duration), "
                "width=COALESCE(excluded.width, width), height=COALESCE(excluded.height, height)",
                (key, duration, width, height, time.time()))

    def store_thumb(self, key: str, made: bool, nbytes=0):
        with self._lock:
            self._db.execute(
                "INSERT INTO items (key, thumb, bytes, used) VALUES (?,?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET thumb=excluded.thumb, bytes=excluded.bytes, "
                "used=excluded.used", (key, 1 if made else FAILED, nbytes, time.time()))

    def total_bytes(self) -> int:
        with self._lock:
            return self._db.execute("SELECT COALESCE(SUM(bytes), 0) FROM items").fetchone()[0]

    def flush_used(self):
        used, self._used = self._used, {}
        if used:
            with self._lock:
                self._db.executemany("UPDATE items SET used=? WHERE key=?",
                                     [(t, k) for k, t in used.items()])

    def trim(self, target_fraction=0.9) -> int:
        """Delete least recently used thumbnails until the cache is under its cap
        (down to ``target_fraction`` of it). Returns the number deleted."""
        self.flush_used()
        total = self.total_bytes()
        if total <= self.cap_bytes:
            return 0
        goal = self.cap_bytes * target_fraction
        removed = 0
        with self._lock:
            rows = self._db.execute(
                "SELECT key, bytes FROM items WHERE bytes > 0 ORDER BY used ASC").fetchall()
        for key, nbytes in rows:
            if total <= goal:
                break
            for path in [self.jpg_path(key)] + [self.strip_path(key, i) for i in range(STRIP_N)]:
                try:
                    os.remove(path)
                except OSError:
                    pass
            with self._lock:
                self._db.execute("UPDATE items SET thumb=0, bytes=0 WHERE key=?", (key,))
            total -= nbytes
            removed += 1
        return removed

    def clear(self):
        """Delete every thumbnail and the index (settings: Clear thumbnail cache)."""
        with self._lock:
            self._db.execute("DELETE FROM items")
            for name in os.listdir(self.folder):
                full = os.path.join(self.folder, name)
                if os.path.isdir(full):
                    shutil.rmtree(full, ignore_errors=True)
        self._used.clear()

    def close(self):
        try:
            self.flush_used()
            with self._lock:
                self._db.close()
        except sqlite3.Error:
            pass


def _background_thread():
    """Run the calling thread below normal priority (Windows): thumbnails and
    details are made while videos play, and the videos come first. (libmpv's own
    decode threads are not affected; one per worker keeps those modest.)"""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        kernel32.SetThreadPriority(kernel32.GetCurrentThread(), -1)  # THREAD_PRIORITY_BELOW_NORMAL
    except Exception:  # noqa: BLE001 - a nicety, never a failure
        pass


def _put_first(jobs: dict, key, value):
    """Put a job at the back of the line (taken last), changing ``jobs`` in place:
    the workers wait on this very dict, so it must not be replaced."""
    rest = list(jobs.items())
    jobs.clear()
    jobs[key] = value
    jobs.update(rest)


def _qt_can_read(path: str) -> bool:
    return bytes(QImageReader.imageFormat(path)).decode() != ""


def _rotated(reader: QImageReader) -> bool:
    """EXIF says the picture is turned a quarter: width and height swap."""
    rotate = QImageIOHandler.Transformation.TransformationRotate90
    return bool(reader.transformation() & rotate)


def _scaled_size(size: QSize) -> QSize:
    w, h = size.width(), size.height()
    if w <= 0 or h <= 0:
        return QSize()
    scale = min(1.0, THUMB_PX / max(w, h))
    return QSize(max(1, round(w * scale)), max(1, round(h * scale)))


def image_thumb(path: str, out: str):
    """(width, height) of the image as shown, after writing ``out``; None if Qt can't."""
    reader = QImageReader(path)
    reader.setAutoTransform(True)
    size = reader.size()
    if not size.isValid():
        return None
    swapped = _rotated(reader)
    reader.setScaledSize(_scaled_size(size))
    image = reader.read()
    if image.isNull():
        return None
    if image.hasAlphaChannel():  # JPEG has no transparency: the sidebar's colour behind it
        flat = QImage(image.size(), QImage.Format_RGB32)
        flat.fill(0x2A2A2C)
        from PySide6.QtGui import QPainter
        p = QPainter(flat)
        p.drawImage(0, 0, image)
        p.end()
        image = flat
    os.makedirs(os.path.dirname(out), exist_ok=True)
    if not image.save(out + ".part", "JPG", 82):
        return None
    os.replace(out + ".part", out)
    w, h = size.width(), size.height()
    return (h, w) if swapped else (w, h)


class _MpvWorker:
    """One libmpv instance on a worker thread, reused for many files."""

    def __init__(self, thumbs: bool):
        import mpv  # loaded only once the library is used
        self._mpv = mpv
        self.thumbs = thumbs
        self.tmp = tempfile.mkdtemp(prefix="diva-thumb-") if thumbs else None
        # No read-ahead: mpv's demuxer otherwise reads up to 150 MB of every file
        # it opens, which for one frame (or just the header) is wasted disk time
        # that the playing videos need. One decode thread per worker: three
        # workers then take three cores at most, and the wall keeps the rest.
        common = dict(ao="null", aid="no", sid="no", idle="yes", keep_open="no", osc=False,
                      input_default_bindings=False, ytdl=False, load_scripts=False,
                      config=False, terminal=False, hwdec="no", vd_lavc_threads=1,
                      cache="no", demuxer_max_bytes="4MiB", demuxer_max_back_bytes="0")
        if thumbs:
            self.player = mpv.MPV(
                vo="image", frames=1, vo_image_format="jpg", vo_image_jpeg_quality=82,
                vf=f"scale=w={THUMB_PX}:h={THUMB_PX}:force_original_aspect_ratio=decrease",
                image_display_duration=0.01, hr_seek="no",
                vd_lavc_skiploopfilter="all",  # deblocking is invisible at 320 px
                **common)
        else:
            # Details only: the audio track is selected instead of the video one
            # (an audio decoder costs nothing to set up, a 4K video decoder does
            # not), and the demuxer alone gives the size and duration. A file
            # with no audio ends at once, unloaded; ``run(decode=True)`` then
            # selects the video after all.
            self.player = mpv.MPV(vo="null", pause="yes", vid="no",
                                  **dict(common, aid="auto"))
        self._loaded_event = threading.Event()
        self._end_event = threading.Event()
        self._info: dict = {}
        self._loaded = False
        self.player.event_callback("file-loaded")(self._on_loaded)
        self.player.event_callback("end-file")(self._on_end)

    def _on_end(self, _event):
        self._end_event.set()
        self._loaded_event.set()  # (a file that fails to load never says loaded)

    def _on_loaded(self, _event):
        self._loaded = True
        p = self.player
        try:
            tracks = p.track_list or []
            video = next((t for t in tracks if t.get("type") == "video"), None)
            w, h = (video or {}).get("demux-w"), (video or {}).get("demux-h")
            rotation = (video or {}).get("demux-rotation") or 0
            if w and h and rotation % 180 == 90:
                w, h = h, w
            self._info = dict(duration=p.duration, width=w, height=h)
        except Exception:  # noqa: BLE001 - a property read on a closing file
            self._info = {}
        if not self.thumbs:
            self._loaded_event.set()

    def run(self, path: str, start: str = "0", decode: bool = False):
        """Probe (or make a thumbnail of) ``path``. Returns (info, jpg or None).
        ``decode`` (details only): select the video track after all, for the
        odd file whose size the demuxer doesn't know (a raw stream)."""
        self._loaded_event.clear()
        self._end_event.clear()
        self._info = {}
        self._loaded = False
        p = self.player
        if self.thumbs:
            for name in os.listdir(self.tmp):
                os.remove(os.path.join(self.tmp, name))
            p["vo-image-outdir"] = self.tmp
            p["start"] = start
        else:
            p["vid"] = "auto" if decode else "no"
        p.command("loadfile", path)
        if self.thumbs:
            finished = self._end_event.wait(JOB_TIMEOUT_S)
        else:
            finished = self._loaded_event.wait(JOB_TIMEOUT_S)
            if finished and self._loaded and not self._end_event.is_set():
                # Stop it, and wait for that to end, so its end-file event can't
                # arrive during the next file. (With no track selected the file
                # ends by itself right after loading.)
                p.command("stop")
                self._end_event.wait(2.0)
        if not finished:
            raise TimeoutError(path)
        made = None
        if self.thumbs:
            names = sorted(os.listdir(self.tmp))
            made = os.path.join(self.tmp, names[0]) if names else None
        return dict(self._info), made

    def close(self):
        try:
            self.player.terminate()
        except Exception:  # noqa: BLE001
            pass
        if self.tmp:
            shutil.rmtree(self.tmp, ignore_errors=True)


class ThumbService(QObject):
    """Background thumbnails and details. Request from the UI thread; results
    arrive on the UI thread through the signals (keyed by ``file_key``)."""

    thumb_ready = Signal(str, object)  # key, QImage (None if none can be made)
    info_ready = Signal(str, object)  # key, (duration, width, height)
    strip_frame = Signal(str, int, object)  # key, frame index, QImage (None: can't)

    def __init__(self, cache: ThumbCache | None = None, workers=3, parent=None):
        super().__init__(parent)
        QImageReader.supportedImageFormats()  # load Qt's image plugins here, not on 3 threads at once
        self.cache = cache or ThumbCache()
        self._lock = threading.Condition()
        self._thumb_jobs: dict[str, tuple] = {}  # key -> (path, kind); insertion = age
        self._info_jobs: dict[str, str] = {}
        self._busy: set[str] = set()
        self._strip_job: tuple | None = None  # (key, path): only the hovered file
        self._checked: set[str] = set()  # queued keys the hit reader found not on disk
        self._stop = False
        self.made = 0  # thumbnails generated (not read from the cache), for tests
        self.probed = 0
        self._threads = [threading.Thread(target=self._thumb_loop, name=f"thumbs-{i}", daemon=True)
                         for i in range(workers)]
        self._threads.append(threading.Thread(target=self._hit_loop, name="thumb-hits", daemon=True))
        self._threads.append(threading.Thread(target=self._info_loop, name="probe", daemon=True))
        self._threads.append(threading.Thread(target=self._strip_loop, name="strip", daemon=True))
        for t in self._threads:
            t.start()

    # --- requests (UI thread) ----------------------------------------------

    def request_thumb(self, key: str, path: str, kind: str, urgent=True):
        """``urgent``: a file on screen, made next. Otherwise (files scrolled out
        of sight, made ahead of time) it waits behind everything else."""
        with self._lock:
            if key in self._busy:
                return
            if not urgent:
                if key in self._thumb_jobs or len(self._thumb_jobs) >= MAX_PENDING:
                    return
                _put_first(self._thumb_jobs, key, (path, kind))
                self._lock.notify_all()
                return
            self._thumb_jobs.pop(key, None)
            self._thumb_jobs[key] = (path, kind)  # newest last: taken first
            while len(self._thumb_jobs) > MAX_PENDING:
                self._thumb_jobs.pop(next(iter(self._thumb_jobs)))
            self._lock.notify_all()

    def request_info(self, key: str, path: str, kind: str, urgent=True):
        with self._lock:
            if key in self._info_jobs and not urgent:
                return
            self._info_jobs.pop(key, None)
            if urgent:
                self._info_jobs[key] = path
            else:  # behind everything else (a whole folder for sorting)
                _put_first(self._info_jobs, key, path)
            self._lock.notify_all()

    def request_strip(self, key: str, path: str):
        """Make the hover filmstrip of ``path`` (STRIP_N frames), replacing any
        unfinished one: only the file under the mouse is worth the work."""
        with self._lock:
            self._strip_job = (key, path)
            self._lock.notify_all()

    def drop(self, keys):
        """Forget these queued thumbnails (a search's results, replaced by the
        next one's); any being made finish."""
        with self._lock:
            for key in keys:
                self._thumb_jobs.pop(key, None)

    def cancel_all(self):
        """Forget queued work (the folder changed); jobs already running finish."""
        with self._lock:
            self._thumb_jobs.clear()
            self._info_jobs.clear()
            self._checked.clear()

    def pending(self) -> int:
        with self._lock:
            return len(self._thumb_jobs) + len(self._info_jobs) + len(self._busy)

    def shutdown(self):
        with self._lock:
            self._stop = True
            self._thumb_jobs.clear()
            self._info_jobs.clear()
            self._lock.notify_all()
        deadline = time.monotonic() + 3.0  # closing the app must not wait for a slow file
        for t in self._threads:
            t.join(timeout=max(0.0, deadline - time.monotonic()))
        if not any(t.is_alive() for t in self._threads):
            self.cache.close()

    # --- workers ------------------------------------------------------------

    def _take(self, jobs: dict):
        with self._lock:
            while not self._stop and not jobs:
                self._lock.wait()
            if self._stop:
                return None
            key = next(reversed(jobs))
            value = jobs.pop(key)
            self._busy.add(key)
            return key, value

    def _done(self, key):
        with self._lock:
            self._busy.discard(key)
            self._checked.discard(key)  # made now: the hit reader may serve it next time

    def _next_unchecked(self):
        """The newest queued thumbnail not yet looked for on disk (lock held)."""
        for key in reversed(self._thumb_jobs):
            if key not in self._checked:
                return key
        return None

    def _hit_loop(self):
        """Serve thumbnails that are already on disk straight away. Making one
        takes 60-200 ms per video, and a cached one (a few ms to read) must not
        wait in line behind those. Looks through the queue newest first, as the
        makers take it; what isn't on disk is left for them."""
        while True:
            with self._lock:
                while not self._stop and (key := self._next_unchecked()) is None:
                    self._lock.wait()
                if self._stop:
                    return
                self._checked.add(key)
                if len(self._checked) > 5000:  # keys long gone from the queue
                    self._checked = {k for k in self._checked if k in self._thumb_jobs}
            try:
                image = QImage(self.cache.jpg_path(key)) if self.cache.has_thumb(key) else None
            except Exception:  # noqa: BLE001 - the makers try it again
                log.exception("reading a cached thumbnail failed")
                image = None
            if image is None or image.isNull():
                continue
            with self._lock:
                self._checked.discard(key)
                if self._thumb_jobs.pop(key, None) is None:
                    continue  # a maker took it meanwhile (it reads the same file), or dropped
            self.cache.touch(key)
            self.thumb_ready.emit(key, image)

    def _thumb_loop(self):
        _background_thread()
        worker = None
        while True:
            job = self._take(self._thumb_jobs)
            if job is None:
                break
            key, (path, kind) = job
            try:
                if self.cache.has_thumb(key):
                    self.cache.touch(key)
                    image = QImage(self.cache.jpg_path(key))  # decoded here, not on the UI thread
                    if not image.isNull():
                        self.thumb_ready.emit(key, image)
                        continue
                out = self.cache.jpg_path(key)
                size = None
                if kind == IMAGE and _qt_can_read(path):
                    size = image_thumb(path, out)
                if size is not None:
                    self.cache.store_info(key, 0.0, *size)
                    self.info_ready.emit(key, (0.0, *size))
                else:
                    if worker is None:
                        worker = _MpvWorker(thumbs=True)
                    starts = ("10%", "0") if kind == VIDEO else ("0",)
                    made, info = None, {}
                    for start in starts:
                        info, made = worker.run(path, start)
                        if made:
                            break
                    if made:
                        os.makedirs(os.path.dirname(out), exist_ok=True)
                        os.replace(made, out)
                    if info.get("width"):
                        duration = 0.0 if kind == IMAGE else info.get("duration")
                        self.cache.store_info(key, duration, info["width"], info["height"])
                        self.info_ready.emit(key, (duration, info["width"], info["height"]))
                    if not made:
                        out = ""
                image = QImage(out) if out and os.path.exists(out) else QImage()
                if not image.isNull():
                    self.cache.store_thumb(key, True, os.path.getsize(out))
                    self.made += 1
                    if self.made % TRIM_EVERY == 0:
                        self.cache.trim()  # stays under its cap during a long session
                    self.thumb_ready.emit(key, image)
                else:
                    self.cache.store_thumb(key, False)
                    self.thumb_ready.emit(key, None)
            except TimeoutError:
                log.warning("thumbnail timed out: %s", path)
                if worker is not None:
                    worker.close()
                    worker = None  # a stuck player is replaced
                self.thumb_ready.emit(key, None)
            except Exception:  # noqa: BLE001 - one bad file must not stop the worker
                log.exception("thumbnail failed: %s", path)
                self.thumb_ready.emit(key, None)
            finally:
                self._done(key)
        if worker is not None:
            worker.close()

    def _strip_loop(self):
        _background_thread()
        worker = None
        while True:
            with self._lock:
                while not self._stop and self._strip_job is None:
                    self._lock.wait()
                if self._stop:
                    break
                key, path = job = self._strip_job
            for i in range(STRIP_N):
                with self._lock:
                    if self._stop or self._strip_job != job:
                        break  # another file is hovered now
                out = self.cache.strip_path(key, i)
                try:
                    if not os.path.exists(out):
                        if worker is None:
                            worker = _MpvWorker(thumbs=True)
                        _info, made = worker.run(path, f"{(i + 0.5) * 100 / STRIP_N:.2f}%")
                        if not made:
                            self.strip_frame.emit(key, i, None)
                            continue
                        os.makedirs(os.path.dirname(out), exist_ok=True)
                        os.replace(made, out)
                    image = QImage(out)
                    self.strip_frame.emit(key, i, None if image.isNull() else image)
                except TimeoutError:
                    if worker is not None:
                        worker.close()
                        worker = None
                    self.strip_frame.emit(key, i, None)
                except Exception:  # noqa: BLE001 - a bad file must not stop the thread
                    log.exception("hover preview failed: %s", path)
                    self.strip_frame.emit(key, i, None)
            with self._lock:
                if self._strip_job == job:
                    self._strip_job = None
        if worker is not None:
            worker.close()

    def _info_loop(self):
        _background_thread()
        worker = None
        try:
            self.cache.trim()  # at start, off the UI thread
        except Exception:  # noqa: BLE001 - a damaged index must not stop probing
            log.exception("thumbnail cache trim failed")
        while True:
            job = self._take(self._info_jobs)
            if job is None:
                break
            key, path = job
            try:
                row = self.cache.lookup(key)
                if row and row[1] is not None:
                    self.info_ready.emit(key, row[:3])
                    continue
                kind = media_kind(path)
                info = None
                if kind == IMAGE and _qt_can_read(path):
                    reader = QImageReader(path)
                    reader.setAutoTransform(True)
                    size = reader.size()
                    if size.isValid():
                        w, h = size.width(), size.height()
                        if _rotated(reader):
                            w, h = h, w
                        info = (0.0, w, h)
                if info is None:
                    if worker is None:
                        worker = _MpvWorker(thumbs=False)
                    found, _ = worker.run(path)
                    if not found.get("width"):
                        found, _ = worker.run(path, decode=True)  # (the demuxer didn't know)
                    if found.get("width"):
                        duration = 0.0 if kind == IMAGE else found.get("duration")
                        if kind == GIF and duration is None:
                            duration = 0.0
                        info = (duration, found["width"], found["height"])
                if info is not None:
                    self.cache.store_info(key, *info)
                    self.probed += 1
                    self.info_ready.emit(key, info)
                else:
                    self.info_ready.emit(key, (None, None, None))
            except TimeoutError:
                log.warning("reading details timed out: %s", path)
                if worker is not None:
                    worker.close()
                    worker = None
                self.info_ready.emit(key, (None, None, None))
            except Exception:  # noqa: BLE001
                log.exception("reading details failed: %s", path)
                self.info_ready.emit(key, (None, None, None))
            finally:
                self._done(key)
        if worker is not None:
            worker.close()
