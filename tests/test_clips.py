"""Clips (I and O): names, the FFmpeg command, and a real lossless cut when
FFmpeg is installed. No window."""

import os
import shutil
import subprocess
import time

import pytest

from mosaicplayer import clips


def test_stamps_have_no_colons():
    assert clips.stamp(12.7) == "0m12s"
    assert clips.stamp(125) == "2m05s"
    assert clips.stamp(3723) == "1h02m03s"


def test_the_clip_goes_beside_the_video_and_never_over_a_file(tmp_path):
    source = tmp_path / "Talk.mp4"
    source.write_bytes(b"x")
    first = clips.clip_path(str(source), 12, 45)
    assert first == str(tmp_path / "Talk clip 0m12s-0m45s.mp4")
    open(first, "wb").close()
    assert clips.clip_path(str(source), 12, 45) == str(tmp_path / "Talk clip 0m12s-0m45s (2).mp4")


def test_the_command_copies_the_streams_between_the_marks():
    cmd = clips.command("ffmpeg", "in.mkv", "out.mp4", 1.5, 4.0)
    assert cmd[cmd.index("-ss") + 1] == "1.500" and cmd.index("-ss") < cmd.index("-i")
    assert cmd[cmd.index("-t") + 1] == "2.500"
    assert cmd[cmd.index("-c") + 1] == "copy"
    assert "-n" in cmd and "+faststart" in cmd and cmd[-1] == "out.mp4"
    assert "0:s?" not in clips.command("ffmpeg", "in.mkv", "out.mkv", 0, 1, subtitles=False)
    assert "+faststart" not in clips.command("ffmpeg", "in.mkv", "out.mkv", 0, 1)


def test_an_ffmpeg_can_be_named(monkeypatch, tmp_path):
    exe = tmp_path / clips.EXE
    exe.write_bytes(b"")
    monkeypatch.setenv("DIVA_FFMPEG", str(exe))
    assert clips.find_ffmpeg() == str(exe)
    monkeypatch.delenv("DIVA_FFMPEG")
    lc = tmp_path / "LosslessCut" / "LosslessCut.exe"
    (lc.parent / "resources").mkdir(parents=True)
    lc.write_bytes(b"")
    (lc.parent / "resources" / clips.EXE).write_bytes(b"")
    monkeypatch.setattr(clips.shutil, "which", lambda name: None)
    assert clips.find_ffmpeg(str(lc)) == str(lc.parent / "resources" / clips.EXE)


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
                    reason="needs ffmpeg")
def test_a_clip_is_cut_without_touching_the_original(tmp_path):
    from PySide6.QtCore import QCoreApplication
    app = QCoreApplication.instance() or QCoreApplication([])
    source = tmp_path / "talk.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc2=size=320x180:rate=10", "-t", "6", "-g", "10", "-c:v", "libx264",
                    "-pix_fmt", "yuv420p", str(source)], check=True)
    before = source.read_bytes()
    job = clips.ClipJob(shutil.which("ffmpeg"), str(source), 2.0, 4.0)
    got, steps = [], []
    job.progress.connect(steps.append)
    job.finished.connect(lambda out, error: got.append((out, error)))
    job.start()
    end = time.monotonic() + 30
    while not got and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    out, error = got[0]
    assert error == "" and out == str(tmp_path / "talk clip 0m02s-0m04s.mp4")
    assert os.path.isfile(out) and not os.path.exists(clips._working_path(out))
    length = float(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", out],
        capture_output=True, text=True, check=True).stdout)
    assert 1.8 < length < 2.3  # keyframes every second: the cut lands on one
    assert source.read_bytes() == before
