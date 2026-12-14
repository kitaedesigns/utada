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
