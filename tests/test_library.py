"""Library sidebar back end (plan 2.7): folder scans, sorting, filters, the
thumbnail cache and the "Play folder in a tile" queue. No window."""

import os
import shutil
import subprocess
import time

import pytest

from mosaicplayer import library
from mosaicplayer.library import (FileItem, filter_items, scan_folder, sort_folders,
                               sort_items)
from mosaicplayer.playlist import GIF, IMAGE, VIDEO, step_in_queue
from mosaicplayer.thumbs import FAILED, ThumbCache, file_key


def _touch(path, size=1, mtime=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def _item(name, kind=VIDEO, size=1, modified=0.0, duration=None, w=None, h=None):
    return FileItem(f"/m/{name}", name, kind, size, modified, modified, duration, w, h)


# --- scanning -----------------------------------------------------------------

def test_scan_lists_media_only(tmp_path):
    for name in ("a.mp4", "b.gif", "c.jpg", "notes.txt", "._a.mp4"):
        _touch(tmp_path / name)
    _touch(tmp_path / "sub" / "deep.mkv")
    items, complete = scan_folder(str(tmp_path))
    assert complete
    assert sorted(i.name for i in items) == ["a.mp4", "b.gif", "c.jpg"]
    assert {i.name: i.kind for i in items} == {"a.mp4": VIDEO, "b.gif": GIF, "c.jpg": IMAGE}


def test_scan_subfolders_skips_hidden(tmp_path):
    _touch(tmp_path / "a.mp4")
    _touch(tmp_path / "sub" / "deep.mkv")
    _touch(tmp_path / ".hidden" / "secret.mp4")
    items, _ = scan_folder(str(tmp_path), recursive=True)
    assert sorted(i.name for i in items) == ["a.mp4", "deep.mkv"]


def test_scan_limit_and_cancel(tmp_path):
    for n in range(10):
        _touch(tmp_path / f"{n}.mp4")
    items, complete = scan_folder(str(tmp_path), limit=4)
    assert len(items) == 4 and not complete
    items, complete = scan_folder(str(tmp_path), cancelled=lambda: True)
    assert items == [] and not complete


def test_scan_missing_folder(tmp_path):
    assert scan_folder(str(tmp_path / "gone")) == ([], True)


def test_folders_with_media(tmp_path):
    _touch(tmp_path / "b" / "x" / "clip.mp4")
    _touch(tmp_path / "a" / "notes.txt")
    (tmp_path / "c10").mkdir()
    (tmp_path / "c2").mkdir()
    names = [os.path.basename(p) for p in library.subfolders(str(tmp_path))]
    assert names == ["a", "b", "c2", "c10"]  # natural order
    assert library.has_media(str(tmp_path / "b"))
    assert not library.has_media(str(tmp_path / "a"))


# --- sorting and filters --------------------------------------------------------

def test_name_sort_is_natural():
    items = [_item(n) for n in ("clip10.mp4", "Clip2.mp4", "clip1.mp4")]
    assert [i.name for i in sort_items(items, "name")] == ["clip1.mp4", "Clip2.mp4", "clip10.mp4"]
    assert [i.name for i in sort_items(items, "name", True)] == \
        ["clip10.mp4", "Clip2.mp4", "clip1.mp4"]


@pytest.mark.parametrize("field, attr", [("modified", "modified"), ("size", "size"),
                                         ("duration", "duration")])
def test_value_sorts_both_ways(field, attr):
    items = [_item("a", size=3, modified=30.0, duration=3.0),
             _item("b", size=1, modified=10.0, duration=1.0),
             _item("c", size=2, modified=20.0, duration=2.0)]
    up = [getattr(i, attr) for i in sort_items(items, field)]
    down = [getattr(i, attr) for i in sort_items(items, field, True)]
    assert up == sorted(up) and down == sorted(down, reverse=True)


def test_unprobed_files_sort_last_both_ways():
    items = [_item("a", duration=None), _item("b", duration=5.0), _item("c", duration=1.0)]
    assert [i.name for i in sort_items(items, "duration")] == ["c", "b", "a"]
    assert [i.name for i in sort_items(items, "duration", True)] == ["b", "c", "a"]


def test_resolution_sorts_by_pixels_then_name():
    items = [_item("b", w=1920, h=1080), _item("a", w=1080, h=1920), _item("c", w=3840, h=2160)]
    assert [i.name for i in sort_items(items, "resolution")] == ["a", "b", "c"]


def test_type_sort_keeps_name_order_within_a_type():
    items = [_item("z.jpg", IMAGE), _item("b.mp4"), _item("a.gif", GIF), _item("a.mp4")]
    assert [i.name for i in sort_items(items, "type")] == ["a.mp4", "b.mp4", "a.gif", "z.jpg"]


def test_filters():
    items = [_item("Holiday.mp4", modified=100.0), _item("work.gif", GIF, modified=50.0),
             _item("holiday.jpg", IMAGE, modified=10.0)]
    assert [i.name for i in filter_items(items, text="HOLI")] == ["Holiday.mp4", "holiday.jpg"]
    assert [i.name for i in filter_items(items, kind=GIF)] == ["work.gif"]
    assert [i.name for i in filter_items(items, since=40.0)] == ["Holiday.mp4", "work.gif"]


def test_search_finds_every_word_in_any_order():
    items = [_item("Beach trip 2024.mp4"), _item("2024_beach-sunset.mp4"),
             _item("beach.mp4"), _item("Trip home.mp4")]
    names = lambda text: [i.name for i in filter_items(items, text=text)]
    assert names("beach 2024") == ["Beach trip 2024.mp4", "2024_beach-sunset.mp4"]
    assert names("  2024   BEACH ") == ["Beach trip 2024.mp4", "2024_beach-sunset.mp4"]
    assert names('"beach trip"') == ["Beach trip 2024.mp4"]
    assert names('"beach trip') == ["Beach trip 2024.mp4"]  # an unclosed quote still counts
    assert names("beach nowhere") == []
    assert names('""') == names("") == [i.name for i in items]


def test_folders_sort_with_the_files():
    def folder(name, modified):
        return FileItem("/x/" + name, name, "folder", 0, modified, modified)
    folders = [folder("b", 30.0), folder("a10", 10.0), folder("a2", 20.0)]
    assert [f.name for f in sort_folders(folders, "name")] == ["a2", "a10", "b"]
    assert [f.name for f in sort_folders(folders, "name", True)] == ["b", "a10", "a2"]
    assert [f.name for f in sort_folders(folders, "modified")] == ["a10", "a2", "b"]
    assert [f.name for f in sort_folders(folders, "modified", True)] == ["b", "a2", "a10"]
    # Size or duration mean nothing for a folder: name order either way.
    assert [f.name for f in sort_folders(folders, "duration", True)] == ["a2", "a10", "b"]


# --- Play folder in a tile: the queue ------------------------------------------

def test_queue_steps_in_its_own_order_and_wraps(tmp_path):
    q = [str(tmp_path / n) for n in ("c.mp4", "a.mp4", "b.mp4")]  # e.g. sorted by date
    assert step_in_queue(q[0], q, 1) == q[1]
    assert step_in_queue(q[2], q, 1) == q[0]  # wraps
    assert step_in_queue(q[0], q, -1) == q[2]
    assert step_in_queue(str(tmp_path / "gone.mp4"), q, 1) == q[0]
    assert step_in_queue(q[0], [q[0]], 1) is None  # nothing else to play
    assert step_in_queue(q[0], [], 1) is None


# --- thumbnail cache ------------------------------------------------------------

def test_file_key_follows_path_time_and_size():
    k = file_key("/m/a.mp4", 100.0, 5)
    assert k == file_key("/m/a.mp4", 100.0, 5)
    assert len({k, file_key("/m/b.mp4", 100.0, 5), file_key("/m/a.mp4", 101.0, 5),
                file_key("/m/a.mp4", 100.0, 6)}) == 4


def _fake_thumb(cache, key, nbytes):
    path = cache.jpg_path(key)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"\0" * nbytes)
    cache.store_thumb(key, True, nbytes)


def test_cache_remembers_details_and_failures(tmp_path):
    cache = ThumbCache(str(tmp_path / "thumbs"))
    cache.store_info("k1", 12.5, 1920, 1080)
    _fake_thumb(cache, "k1", 100)
    cache.store_thumb("k2", False)
    assert cache.lookup("k1") == (12.5, 1920, 1080, 1)
    assert cache.has_thumb("k1") and not cache.failed("k1")
    assert cache.failed("k2") and cache.lookup("k2")[3] == FAILED
    assert cache.lookup("k3") is None
    assert set(cache.lookup_many(["k1", "k2", "k3"])) == {"k1", "k2"}
    cache.close()
    again = ThumbCache(str(tmp_path / "thumbs"))  # kept on disk
    assert again.has_thumb("k1") and again.total_bytes() == 100
    again.close()


def test_cache_trims_least_recently_used(tmp_path):
    cache = ThumbCache(str(tmp_path / "thumbs"), cap_mb=1)
    cap = cache.cap_bytes
    keys = [f"{n:02x}key" for n in range(6)]
    for n, key in enumerate(keys):
        _fake_thumb(cache, key, cap // 4)
        cache._db.execute("UPDATE items SET used=? WHERE key=?", (1000 + n, key))
    cache.touch(keys[0])  # seen just now: kept
    assert cache.total_bytes() > cap
    removed = cache.trim()
    assert removed > 0 and cache.total_bytes() <= cap
    assert cache.has_thumb(keys[0])
    assert not cache.has_thumb(keys[1])  # the oldest go first
    assert not os.path.exists(cache.jpg_path(keys[1]))
    cache.close()


def test_cache_clear(tmp_path):
    cache = ThumbCache(str(tmp_path / "thumbs"))
    _fake_thumb(cache, "abkey", 10)
    cache.clear()
    assert cache.total_bytes() == 0 and not cache.has_thumb("abkey")
    assert not os.path.exists(cache.jpg_path("abkey"))
    cache.close()


def test_cache_folder_comes_from_the_environment(monkeypatch, tmp_path):
    from mosaicplayer import thumbs
    monkeypatch.setenv("DIVA_CACHE_DIR", str(tmp_path))
    assert thumbs.cache_dir() == os.path.join(str(tmp_path), "thumbs")


# --- thumbnail service (real libmpv) -------------------------------------------

def _have_mpv():
    try:
        __import__("mpv")  # loads libmpv: fails without it
    except (OSError, ImportError):
        return False
    return True


@pytest.mark.skipif(not shutil.which("ffmpeg") or not _have_mpv(), reason="needs ffmpeg and libmpv")
def test_service_makes_thumbnails_once(tmp_path):
    from PySide6.QtWidgets import QApplication
    from mosaicplayer.thumbs import ThumbService
    app = QApplication.instance() or QApplication([])  # (a full one: later files make widgets)
    media = tmp_path / "media"
    media.mkdir()
    for name, args in (("clip.mp4", ["-t", "3", "-c:v", "libx264", "-pix_fmt", "yuv420p"]),
                       ("still.png", ["-frames:v", "1"]),
                       ("anim.gif", ["-t", "1", "-r", "10"])):
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        "testsrc2=size=320x180:rate=10", *args, str(media / name)], check=True)
    (media / "broken.mp4").write_bytes(b"not a video")
    items, _ = scan_folder(str(media))

    def run(folder):
        service = ThumbService(ThumbCache(str(folder)), workers=2)
        got, info = {}, {}
        service.thumb_ready.connect(got.__setitem__)  # delivered on this thread
        service.info_ready.connect(info.__setitem__)
        for i in items:
            service.request_thumb(file_key(i.path, i.modified, i.size), i.path, i.kind)
        end = time.monotonic() + 60
        while len(got) < len(items) and time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)
        assert len(got) == len(items), "thumbnails did not arrive"
        made = service.made
        service.shutdown()
        return got, info, made

    folder = tmp_path / "thumbs"
    got, info, made = run(folder)
    by_name = {i.name: got[file_key(i.path, i.modified, i.size)] for i in items}
    assert by_name["broken.mp4"] is None
    for name in ("clip.mp4", "still.png", "anim.gif"):
        assert by_name[name] is not None and not by_name[name].isNull(), name
    clip = next(i for i in items if i.name == "clip.mp4")
    duration, w, h = info[file_key(clip.path, clip.modified, clip.size)]
    assert (w, h) == (320, 180) and 2.5 < duration < 3.5
    assert made == 3
    _, _, made_again = run(folder)
    assert made_again == 0  # the second visit reads the cache


def test_cached_thumbnails_never_wait_behind_new_ones(tmp_path):
    """A thumbnail already on disk is read by its own thread: it arrives even
    with no maker free (here: none at all), and dropped requests are forgotten."""
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QApplication
    from mosaicplayer.thumbs import ThumbService
    app = QApplication.instance() or QApplication([])
    cache = ThumbCache(str(tmp_path / "thumbs"))
    cached = [f"{n:040x}" for n in range(1, 4)]
    for key in cached:
        out = cache.jpg_path(key)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        image = QImage(64, 36, QImage.Format_RGB32)
        image.fill(0x336699)
        assert image.save(out, "JPG")
        cache.store_thumb(key, True, os.path.getsize(out))
    service = ThumbService(cache, workers=0)
    got = {}
    service.thumb_ready.connect(got.__setitem__)
    service.request_thumb("f" * 40, str(tmp_path / "new.mp4"), VIDEO)  # not on disk: waits
    for key in cached:
        service.request_thumb(key, str(tmp_path / "old.mp4"), VIDEO)
    end = time.monotonic() + 10
    while len(got) < len(cached) and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    assert sorted(got) == sorted(cached)
    assert all(not got[k].isNull() for k in cached)
    assert service.pending() == 1  # the new one, left for a maker
    service.drop(["f" * 40])
    assert service.pending() == 0
    service.shutdown()


def test_date_added_is_when_a_file_came_into_its_folder(tmp_path):
    other, here = tmp_path / "other", tmp_path / "here"
    other.mkdir()
    here.mkdir()
    (other / "old.mp4").write_bytes(b"o")  # made first, moved in last
    (here / "new.mp4").write_bytes(b"n")
    time.sleep(1.2)
    before = time.time()
    os.replace(other / "old.mp4", here / "old.mp4")
    added = library.added_times(str(here))
    assert added["old.mp4"] >= before - 0.5
    assert added["new.mp4"] < before
    items, _done = scan_folder(str(here))
    by_name = {i.name: i for i in items}
    assert by_name["old.mp4"].added > by_name["old.mp4"].created  # (created stays the first one)
    assert [i.name for i in library.sort_items(items, "added", descending=True)] == [
        "old.mp4", "new.mp4"]
    assert "added" in library.SORT_FIELDS
    # Rows made without it (playlists, tags) use the date created
    assert FileItem("x", "x", VIDEO, 1, 5.0, 7.0).added == 7.0
