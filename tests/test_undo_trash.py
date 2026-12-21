import os
import sys

import pytest

from mosaicplayer import trash
from mosaicplayer.undo import Step, UndoStack


def test_undo_and_redo_in_order():
    log = []
    stack = UndoStack(limit=3)
    for i in range(5):
        stack.push(Step(f"s{i}", lambda i=i: log.append(f"undo{i}"), lambda i=i: log.append(f"redo{i}")))
    assert stack.undo_label() == "s4"
    assert [stack.undo().label for _ in range(3)] == ["s4", "s3", "s2"]
    assert stack.undo() is None  # only the last 3 are kept
    assert stack.redo().label == "s2" and stack.redo_label() == "s3"
    stack.push(Step("new", lambda: None, lambda: None))
    assert not stack.can_redo()  # a new action ends the redo chain
    assert log == ["undo4", "undo3", "undo2", "redo2"]


def test_default_history_holds_at_least_20():
    stack = UndoStack()
    for i in range(25):
        stack.push(Step(str(i), lambda: None, lambda: None))
    assert sum(1 for _ in iter(stack.undo, None)) == 25


def test_delete_refuses_what_the_app_did_not_open(tmp_path):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"x" * 10)
    text = tmp_path / "notes.txt"
    text.write_text("hi")
    key = lambda p: os.path.normcase(os.path.abspath(p))  # noqa: E731
    opened = {key(video), key(text)}
    assert trash.check(str(video), opened) is None
    assert trash.check(str(video), set()).startswith("not shown in the app")
    assert trash.check(str(text), opened) == "not a video, GIF or image"
    gone = tmp_path / "gone.mp4"
    assert trash.check(str(gone), {key(gone)}) == "the file is gone"
    if sys.platform == "win32":
        system = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "Media", "x.mp4")
        assert trash.check(system, {key(system)}) == "in a system folder"
    assert "clip.mp4" in trash.file_info(str(video)) and "10 bytes" in trash.file_info(str(video))


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Recycle Bin")
def test_a_file_in_use_is_not_deleted(tmp_path):
    video = tmp_path / "busy.mp4"
    video.write_bytes(b"x" * 10)
    with open(video, "rb"):  # another program has it open
        assert trash.recycle(str(video)) == "the file is in use by another program"
    assert video.exists()
    assert trash.recycle(str(tmp_path / "nope.mp4")) == "the file is gone"


def _note(original: str, deleted: float, version: int = 2) -> bytes:
    """A $I file as Windows writes it (version 2: Windows 10; 1: Vista and 7)."""
    import struct
    filetime = int((deleted + 11_644_473_600) * 10_000_000)
    name = (original + "\0").encode("utf-16-le")
    if version == 1:
        return struct.pack("<qqq", 1, 10, filetime) + name.ljust(520, b"\0")
    return struct.pack("<qqqI", 2, 10, filetime, len(name) // 2) + name


def test_recycle_bin_notes_are_read_in_both_versions(tmp_path):
    for version in (1, 2):
        info = tmp_path / f"$IABC{version}.mp4"
        info.write_bytes(_note(r"D:\Videos\clip ü.mp4", 1_700_000_000.5, version))
        original, deleted = trash._read_note(str(info))
        assert original == r"D:\Videos\clip ü.mp4" and abs(deleted - 1_700_000_000.5) < 1e-3
    (tmp_path / "$Ibad.mp4").write_bytes(b"\x07" * 30)
    assert trash._read_note(str(tmp_path / "$Ibad.mp4")) is None
    assert trash._read_note(str(tmp_path / "$Inothing.mp4")) is None


def test_restore_puts_the_file_back_and_its_note_goes(tmp_path):
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    item, info = bin_ / "$R1A2B3C.mp4", bin_ / "$I1A2B3C.mp4"
    item.write_bytes(b"video")
    original = tmp_path / "gone folder" / "clip.mp4"  # its folder went too: made again
    info.write_bytes(_note(str(original), 0))
    kept = trash.Recycled(str(original), str(item), str(info))
    assert trash.restore(kept) is None
    assert original.read_bytes() == b"video" and not item.exists() and not info.exists()
    assert trash.restore(kept) == "a file with that name is there now"
    original.unlink()
    assert trash.restore(kept) == "it is no longer in the Recycle Bin"
    # never over a file that is there now
    item.write_bytes(b"old")
    original.write_bytes(b"new")
    assert trash.restore(kept) == "a file with that name is there now"
    assert original.read_bytes() == b"new" and item.exists()


@pytest.mark.skipif(sys.platform != "win32" or not os.environ.get("DIVA_REAL_RECYCLE"),
                    reason="uses the real Recycle Bin: set DIVA_REAL_RECYCLE=1")
def test_a_deleted_file_comes_back_from_the_real_recycle_bin(tmp_path):
    video = tmp_path / "diva-recycle-test.mp4"
    video.write_bytes(b"x" * 1000)
    kept, why = trash.recycle_kept(str(video))
    assert why is None and kept is not None and not video.exists()
    assert os.path.basename(kept.item).startswith("$R") and os.path.exists(kept.info)
    assert trash.restore(kept) is None
    assert video.read_bytes() == b"x" * 1000
    assert not os.path.exists(kept.item) and not os.path.exists(kept.info)
