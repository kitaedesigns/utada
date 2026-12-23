import os
import shutil
import sys
from pathlib import Path

import pytest

from mosaicplayer import fileops as F

# Another drive for cross-drive moves: the repository's (ignored) build folder,
# when it isn't on the same drive as the temporary folder.
REPO_BUILD = Path(__file__).resolve().parent.parent / "build" / "test-moves"


@pytest.fixture
def other_drive(tmp_path):
    REPO_BUILD.mkdir(parents=True, exist_ok=True)
    if os.stat(REPO_BUILD).st_dev == os.stat(tmp_path).st_dev:
        pytest.skip("the repository and the temp folder are on the same drive")
    folder = REPO_BUILD / tmp_path.name  # pytest reuses these names between runs
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir()
    yield folder
    shutil.rmtree(folder, ignore_errors=True)


def _file(path: Path, size=1000, byte=b"v"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(byte * size)
    return path


def test_names_never_overwrite_by_accident(tmp_path):
    src = _file(tmp_path / "a" / "clip.mp4")
    dest = tmp_path / "keep"
    dest.mkdir()
    assert F.target_for(str(src), str(dest)) == str(dest / "clip.mp4")
    _file(dest / "clip.mp4")
    _file(dest / "clip (2).mp4")
    assert F.target_for(str(src), str(dest), F.KEEP_BOTH) == str(dest / "clip (3).mp4")
    assert F.target_for(str(src), str(dest), F.SKIP) is None
    assert F.target_for(str(src), str(dest), F.REPLACE) == str(dest / "clip.mp4")


def test_move_on_the_same_drive_is_a_rename(tmp_path):
    src = _file(tmp_path / "a" / "clip.mp4", byte=b"x")
    dest = tmp_path / "keep"
    seen = []
    result = F.transfer(str(src), str(dest / "clip.mp4"), copy=False,
                        progress=lambda d, t: seen.append((d, t)))
    assert not src.exists() and (dest / "clip.mp4").read_bytes() == b"x" * 1000
    assert not result.copied and seen
    # copy leaves the original
    back = F.transfer(str(dest / "clip.mp4"), str(tmp_path / "a" / "clip.mp4"), copy=True)
    assert back.copied and (dest / "clip.mp4").exists() and src.exists()


def test_move_to_another_drive_copies_verifies_then_deletes(tmp_path, other_drive):
    src = _file(tmp_path / "big.mp4", size=9 * 1024 * 1024 + 7)  # over two chunks
    target = other_drive / "big.mp4"
    seen = []
    result = F.transfer(str(src), str(target), copy=False,
                        progress=lambda d, t: seen.append((d, t)))
    assert result.copied and not src.exists() and target.stat().st_size == 9 * 1024 * 1024 + 7
    assert seen[-1][0] == seen[-1][1] and len(seen) >= 3  # progress as it went
    assert not list(other_drive.glob("*.diva-partial"))


def test_a_failed_copy_leaves_the_original_and_no_partial_file(tmp_path, other_drive):
    src = _file(tmp_path / "big.mp4", size=6 * 1024 * 1024)
    with pytest.raises(F.OperationError, match="disk is full"):
        F.transfer(str(src), str(other_drive / "big.mp4"), copy=False,
                   fail_after=5 * 1024 * 1024)  # "disk full" half way
    assert src.exists() and src.stat().st_size == 6 * 1024 * 1024
    assert not list(other_drive.iterdir())


def test_checksum_mismatch_deletes_nothing(tmp_path, other_drive, monkeypatch):
    src = _file(tmp_path / "c.mp4")
    real = F._sha256
    monkeypatch.setattr(F, "_sha256", lambda p: real(p) + ("x" if "partial" in p else ""))
    with pytest.raises(F.OperationError, match="checksum"):
        F.transfer(str(src), str(other_drive / "c.mp4"), copy=False)
    assert src.exists() and not list(other_drive.iterdir())


@pytest.mark.skipif(sys.platform != "win32", reason="Windows file locking")
def test_a_locked_file_is_not_moved(tmp_path):
    import ctypes
    from ctypes import wintypes
    src = _file(tmp_path / "locked.mp4")
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    # Another program holding the file open without sharing delete/rename.
    handle = k32.CreateFileW(str(src), 0x80000000, 1, None, 3, 0, None)
    try:
        with pytest.raises(F.OperationError, match="in use"):
            F.transfer(str(src), str(tmp_path / "keep" / "locked.mp4"), copy=False)
    finally:
        k32.CloseHandle(handle)
    assert src.exists() and not (tmp_path / "keep" / "locked.mp4").exists()


def test_destination_checks(tmp_path):
    assert F.check_destination(str(tmp_path)) is None
    assert F.check_destination(str(tmp_path / "gone")) == "the folder is missing or offline"
    assert F.check_destination(str(tmp_path / "gone"), create_missing=True) is None
    assert F.check_destination("") == "no folder set"
    if sys.platform == "win32":
        assert F.check_destination(os.environ.get("SystemRoot", r"C:\Windows")) == \
            "it is a system folder"
    assert F.same_folder(str(tmp_path / "x.mp4"), str(tmp_path))
    assert not F.same_folder(str(tmp_path / "x.mp4"), str(tmp_path / "sub"))


def test_long_paths_work(tmp_path):
    deep = tmp_path
    for i in range(12):
        deep = deep / f"folder-with-a-fairly-long-name-{i:02d}"
    assert len(str(deep)) > 300
    os.makedirs(F.long_path(str(deep)))
    src = _file(tmp_path / "clip.mp4")
    result = F.transfer(str(src), str(deep / "clip.mp4"), copy=False)
    assert os.path.exists(F.long_path(result.target)) and not src.exists()
    assert F.target_for(str(src), str(deep)) == str(deep / "clip (2).mp4")


def test_sidecars_are_found(tmp_path):
    video = _file(tmp_path / "talk.mp4")
    for name in ("talk.srt", "talk.en.vtt", "talk.nfo", "talkshow.srt", "other.srt", "talk.mp3"):
        _file(tmp_path / name)
    assert [os.path.basename(p) for p in F.sidecars(str(video))] == \
        ["talk.en.vtt", "talk.nfo", "talk.srt"]


def test_send_and_undo_a_move_with_sidecars(tmp_path):
    src = _file(tmp_path / "in" / "talk.mp4", byte=b"m")
    _file(tmp_path / "in" / "talk.srt", byte=b"s")
    dest = tmp_path / "out"
    _file(dest / "talk.mp4", byte=b"o")  # a name collision
    with pytest.raises(F.OperationError, match="already in that folder"):
        F.send(str(src), str(tmp_path / "in"), copy=False)
    assert F.send(str(src), str(dest), copy=False, policy=F.SKIP) is None and src.exists()
    result = F.send(str(src), str(dest), copy=False, with_sidecars=True)
    assert result.target == str(dest / "talk (2).mp4")
    assert result.sidecars == [[str(tmp_path / "in" / "talk.srt"), str(dest / "talk (2).srt")]]
    assert not src.exists() and (dest / "talk (2).srt").exists()
    F.undo(result.source, result.target, False, result.sidecars)
    assert src.read_bytes() == b"m" * 1000 and (tmp_path / "in" / "talk.srt").exists()
    assert sorted(p.name for p in dest.iterdir()) == ["talk.mp4"]
    with pytest.raises(F.OperationError, match="no longer where"):
        F.undo(result.source, result.target, False)


def test_undo_refuses_when_the_name_came_back(tmp_path):
    src = _file(tmp_path / "in" / "a.mp4")
    result = F.send(str(src), str(tmp_path / "out"), copy=False)
    _file(src)  # a new file of the same name
    with pytest.raises(F.OperationError, match="back in the original folder"):
        F.undo(result.source, result.target, False)
    assert os.path.exists(result.target)


@pytest.mark.skipif(sys.platform != "win32", reason="Recycle Bin")
def test_replace_and_undoing_a_copy_use_the_recycle_bin(tmp_path, monkeypatch):
    from mosaicplayer import trash
    binned = []

    def fake_recycle(path):
        binned.append(path)
        os.remove(path)
        return None

    monkeypatch.setattr(trash, "recycle", fake_recycle)
    src = _file(tmp_path / "in" / "a.mp4", byte=b"n")
    old = _file(tmp_path / "out" / "a.mp4", byte=b"o")
    result = F.send(str(src), str(tmp_path / "out"), copy=True, policy=F.REPLACE)
    assert binned == [str(old)] and old.read_bytes() == b"n" * 1000 and src.exists()
    F.undo(result.source, result.target, True)
    assert binned[-1] == result.target and not old.exists() and src.exists()


def test_destinations_round_trip(tmp_path):
    from mosaicplayer import destinations as D
    raw = [{"label": "Keep", "path": str(tmp_path / "keep"), "color": "#30D158"},
           {"path": str(tmp_path / "later") + os.sep},  # label from the folder
           {"label": "broken"}, "junk", {"path": "  "}]
    items = D.parse(raw)
    assert [(d.label, d.color) for d in items] == [("Keep", "#30d158"), ("later", D.PALETTE[1])]
    assert items[0].problem() == "the folder is missing or offline"
    items[0].create_missing = True
    assert items[0].problem() is None
    D.save(items)
    assert D.load() == items
    out = tmp_path / "dest.json"
    D.export_json(str(out), items)
    assert D.import_json(str(out)) == items
    assert D.merge(items[:1], items) == items
    (tmp_path / "bad.json").write_text("{nope", encoding="utf-8")
    with pytest.raises(ValueError):
        D.import_json(str(tmp_path / "bad.json"))
    (tmp_path / "empty.json").write_text('{"items": [{"label": "x"}]}', encoding="utf-8")
    with pytest.raises(ValueError, match="none of the entries"):
        D.import_json(str(tmp_path / "empty.json"))
    moves = D.add_recent([], [D.Move("a", "b", False), D.Move("c", "d", True, True)])
    assert [m.source for m in moves] == ["c", "a"]
    D.save_recent(moves * 40)
    assert len(D.load_recent()) == D.RECENT_LIMIT and D.load_recent()[0].copied


def test_rename_keeps_the_extension_and_refuses_bad_names(tmp_path):
    from mosaicplayer.fileops import OperationError, rename_target
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"x")
    (tmp_path / "taken.mp4").write_bytes(b"y")
    assert rename_target(str(clip), "talk") == str(tmp_path / "talk.mp4")  # extension added
    assert rename_target(str(clip), " talk.MP4 ") == str(tmp_path / "talk.MP4")
    assert rename_target(str(clip), "talk.mkv") == str(tmp_path / "talk.mkv.mp4")  # kept
    assert rename_target(str(clip), "Clip.mp4") == str(tmp_path / "Clip.mp4")  # case only
    for bad in ("", "  ", "a/b", "a:b", "what?", "CON", "nul.mp4", "taken"):
        with pytest.raises(OperationError):
            rename_target(str(clip), bad)


def test_rename_takes_its_subtitles_along_and_undoes(tmp_path):
    from mosaicplayer.fileops import rename, rename_target, undo
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"video")
    (tmp_path / "clip.srt").write_text("1")
    (tmp_path / "clip.en.srt").write_text("2")
    (tmp_path / "other.srt").write_text("3")
    target = rename_target(str(clip), "keynote")
    result = rename(str(clip), target)
    names = sorted(os.listdir(tmp_path))
    assert names == ["keynote.en.srt", "keynote.mp4", "keynote.srt", "other.srt"]
    assert (tmp_path / "keynote.mp4").read_bytes() == b"video" and not result.copied
    undo(result.source, result.target, False, result.sidecars)
    assert sorted(os.listdir(tmp_path)) == ["clip.en.srt", "clip.mp4", "clip.srt", "other.srt"]


def test_destination_checks_never_wait_and_are_remembered(tmp_path, monkeypatch):
    import threading
    import time as _time
    from mosaicplayer import destinations
    release, calls = threading.Event(), []

    def slow(self):
        calls.append(self.path)
        release.wait(5)  # an offline network drive
        return "the folder is missing or offline"
    monkeypatch.setattr(destinations.Destination, "problem", slow)
    cache = destinations.StatusCache(max_age=60)
    dest = destinations.Destination("Far", str(tmp_path / "far"))
    started = _time.monotonic()
    assert cache.problem(dest) is None  # not known yet: usable, and no waiting
    assert cache.problem(dest) is None and _time.monotonic() - started < 0.5
    release.set()
    end = _time.monotonic() + 5
    while cache.problem(dest) is None and _time.monotonic() < end:
        _time.sleep(0.01)
    assert cache.problem(dest) == "the folder is missing or offline"
    assert len(calls) == 1  # asked once, then remembered


def test_a_move_waits_while_the_file_is_in_use(tmp_path, monkeypatch):
    """A file just pressed to drag it is opening in Browse's preview: Windows refuses
    the rename for a moment (WinError 32); the move tries again instead of failing."""
    source = tmp_path / "a.mp4"
    source.write_bytes(b"x")
    real, refused = os.replace, []

    def busy(a, b):
        if len(refused) < 3:
            refused.append(a)
            error = OSError("in use")
            error.winerror = 32
            raise error
        return real(a, b)
    monkeypatch.setattr(F.os, "replace", busy)
    monkeypatch.setattr(F.time, "sleep", lambda s: None)
    monkeypatch.setattr(F, "holders", lambda path: [])  # (this app's own player has it)
    result = F.transfer(str(source), str(tmp_path / "in" / "a.mp4"), copy=False)
    assert len(refused) == 3 and (tmp_path / "in" / "a.mp4").exists() and not source.exists()
    assert not result.copied


def test_a_move_gives_up_on_a_file_that_stays_in_use(tmp_path, monkeypatch):
    source = tmp_path / "a.mp4"
    source.write_bytes(b"x")

    def busy(a, b):
        error = OSError("in use")
        error.winerror = 32
        raise error
    monkeypatch.setattr(F.os, "replace", busy)
    monkeypatch.setattr(F, "IN_USE_WAIT_S", 0.05)
    monkeypatch.setattr(F, "holders", lambda path: [])
    with pytest.raises(F.OperationError, match="in use"):
        F.transfer(str(source), str(tmp_path / "in" / "a.mp4"), copy=False)
    assert source.exists()


def test_a_file_open_in_another_program_is_named_and_not_waited_for(tmp_path, monkeypatch):
    """Seen: a file dropped into Topaz Video AI stays open there; no wait helps."""
    source = tmp_path / "a.mp4"
    source.write_bytes(b"x")
    tries = []

    def busy(a, b):
        tries.append(a)
        error = OSError("in use")
        error.winerror = 32
        raise error
    monkeypatch.setattr(F.os, "replace", busy)
    monkeypatch.setattr(F, "OTHER_PROGRAM_WAIT_S", 0.0)
    monkeypatch.setattr(F, "holders", lambda path: ["Topaz Video AI"])
    with pytest.raises(F.OperationError, match="open in Topaz Video AI"):
        F.transfer(str(source), str(tmp_path / "in" / "a.mp4"), copy=False)
    assert len(tries) == 1 and source.exists()


def test_holders_names_nobody_for_a_file_that_is_free(tmp_path):
    source = tmp_path / "a.mp4"
    source.write_bytes(b"x")
    assert F.holders(str(source)) == []
    assert F.holders(str(tmp_path / "missing.mp4")) == []


def test_move_to_offers_recent_folders_newest_first_each_once():
    from mosaicplayer import destinations as D
    moves = [D.Move(f"C:/src/{n}.mp4", f"{folder}/{n}.mp4", False)
             for n, folder in enumerate(["D:/b", "D:/a", "d:/B", "D:/c", "D:/d", "D:/e", "D:/f"])]
    assert D.recent_folders(moves) == ["D:/b", "D:/a", "D:/c", "D:/d", "D:/e"]
    assert D.recent_folders([]) == []


def test_a_folder_moves_with_everything_in_it_and_undoes(tmp_path):
    src = tmp_path / "talks" / "Best.of"
    _file(src / "a.mp4")
    _file(src / "deep" / "b.mp4", byte=b"b")
    keep = tmp_path / "keep"
    keep.mkdir()
    r = F.send(str(src), str(keep), copy=False)
    assert r.target == str(keep / "Best.of") and not r.copied
    assert not src.exists() and (keep / "Best.of" / "deep" / "b.mp4").read_bytes() == b"b" * 1000
    F.undo(r.source, r.target, False)
    assert (src / "deep" / "b.mp4").exists() and not (keep / "Best.of").exists()
    F.redo(r.source, r.target, False)
    assert (keep / "Best.of" / "a.mp4").exists() and not src.exists()


def test_a_folder_never_merges_and_never_goes_inside_itself(tmp_path):
    src = tmp_path / "talks" / "Best.of"
    _file(src / "a.mp4")
    keep = tmp_path / "keep"
    _file(keep / "Best.of" / "other.mp4")  # a folder of that name is there
    r = F.send(str(src), str(keep), copy=False, policy=F.REPLACE)  # (never replaces a folder)
    assert r.target == str(keep / "Best.of (2)")  # the name taken: "(2)", no merge
    assert (keep / "Best.of" / "other.mp4").exists() and (keep / "Best.of (2)" / "a.mp4").exists()
    inner = keep / "Best.of (2)" / "inner"
    inner.mkdir()
    with pytest.raises(F.OperationError, match="inside itself"):
        F.send(str(keep / "Best.of (2)"), str(inner), copy=False)
    assert (keep / "Best.of (2)" / "a.mp4").exists()


def test_a_folder_copy_is_whole_and_undoing_it_recycles_the_copy(tmp_path, monkeypatch):
    from mosaicplayer import trash
    src = tmp_path / "talks" / "set"
    _file(src / "a.mp4")
    _file(src / "sub" / "b.mp4")
    keep = tmp_path / "keep"
    keep.mkdir()
    r = F.send(str(src), str(keep), copy=True)
    assert r.copied and (src / "sub" / "b.mp4").exists()
    assert (keep / "set" / "sub" / "b.mp4").exists()
    binned = []
    monkeypatch.setattr(trash, "recycle", lambda p: binned.append(p) or shutil.rmtree(p))
    F.undo(r.source, r.target, True)
    assert binned == [r.target] and not (keep / "set").exists() and src.exists()


def test_a_folder_moves_to_another_drive(tmp_path, other_drive):
    src = tmp_path / "set"
    _file(src / "a.mp4")
    _file(src / "sub" / "b.mp4")
    r = F.send(str(src), str(other_drive), copy=False)
    assert r.copied and not src.exists()
    assert (other_drive / "set" / "sub" / "b.mp4").stat().st_size == 1000


def test_a_folder_is_renamed_with_everything_in_it(tmp_path):
    folder = tmp_path / "Talks"
    (folder / "sub").mkdir(parents=True)
    (folder / "sub" / "a.mp4").write_bytes(b"a")
    (tmp_path / "Taken").mkdir()
    target = F.rename_folder_target(str(folder), "Best talks. ")
    assert target == str(tmp_path / "Best talks")  # (Windows drops trailing dots and spaces)
    with pytest.raises(F.OperationError):
        F.rename_folder_target(str(folder), "Taken")
    with pytest.raises(F.OperationError):
        F.rename_folder_target(str(folder), "bad:name")
    with pytest.raises(F.OperationError):
        F.rename_folder_target(str(folder), "CON")
    with pytest.raises(F.OperationError):
        F.rename_folder_target(os.path.splitdrive(str(tmp_path))[0] + "\\", "X")
    result = F.rename_folder(str(folder), target)
    assert (tmp_path / "Best talks" / "sub" / "a.mp4").read_bytes() == b"a"
    assert not folder.exists() and not result.copied
    F.undo(result.source, result.target, False)
    assert (folder / "sub" / "a.mp4").exists()
    # Only the case of its name: allowed
    target = F.rename_folder_target(str(folder), "TALKS")
    F.rename_folder(str(folder), target)
    assert os.listdir(tmp_path).count("TALKS") == 1 and "Talks" not in os.listdir(tmp_path)
