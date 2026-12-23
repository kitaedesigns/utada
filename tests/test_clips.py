"""Clips (I, O, Shift+O): names, the FFmpeg commands, and real lossless cuts
(one part, and several joined) when FFmpeg is installed. No window."""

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
    first = clips.clip_path(str(source), [(12, 45)])
    assert first == str(tmp_path / "Talk clip 0m12s-0m45s.mp4")
    open(first, "wb").close()
    assert clips.clip_path(str(source), [(12, 45)]) == str(tmp_path / "Talk clip 0m12s-0m45s (2).mp4")
    assert clips.clip_path(str(source), [(0, 30), (60, 95)]) == str(
        tmp_path / "Talk clip 2 parts 1m05s.mp4")


def test_the_command_copies_the_streams_between_the_marks():
    cmd = clips.command("ffmpeg", "in.mkv", "out.mp4", 1.5, 4.0)
    assert cmd[cmd.index("-ss") + 1] == "1.500" and cmd.index("-ss") < cmd.index("-i")
    assert cmd[cmd.index("-t") + 1] == "2.500"
    assert cmd[cmd.index("-c") + 1] == "copy"
    assert "-n" in cmd and "+faststart" in cmd and cmd[-1] == "out.mp4"
    assert "0:s?" not in clips.command("ffmpeg", "in.mkv", "out.mkv", 0, 1, subtitles=False)
    assert "+faststart" not in clips.command("ffmpeg", "in.mkv", "out.mkv", 0, 1)
    join = clips.join_command("ffmpeg", "parts.txt", "out.mp4")
    assert join[join.index("-f") + 1] == "concat" and join[join.index("-i") + 1] == "parts.txt"
    assert join[join.index("-c") + 1] == "copy" and join[-1] == "out.mp4"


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
def test_clips_are_cut_and_joined_without_touching_the_original(tmp_path):
    from PySide6.QtCore import QCoreApplication
    app = QCoreApplication.instance() or QCoreApplication([])
    source = tmp_path / "talk.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc2=size=320x180:rate=10", "-f", "lavfi", "-i", "sine=f=440:r=44100",
                    "-t", "10", "-g", "10", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", str(source)], check=True)
    before = source.read_bytes()

    def cut(parts):
        job = clips.ClipJob(shutil.which("ffmpeg"), str(source), parts)
        got, steps = [], []
        job.progress.connect(steps.append)
        job.finished.connect(lambda out, error: got.append((out, error)))
        job.start()
        end = time.monotonic() + 60
        while not got and time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)
        out, error = got[0]
        assert error == "", error
        assert os.path.isfile(out) and not os.path.exists(clips._working_path(out))
        assert steps == sorted(steps)  # forward only
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type",
             "-of", "default=nw=1", out], capture_output=True, text=True, check=True).stdout
        assert "codec_type=video" in probe and "codec_type=audio" in probe
        length = float(probe.split("duration=")[1].split()[0])
        return out, length

    out, length = cut([(2.0, 4.0)])
    assert out == str(tmp_path / "talk clip 0m02s-0m04s.mp4")
    assert 1.8 < length < 2.4  # keyframes every second: the cut lands on one
    # Three parts, out of order on purpose: joined in the order marked
    out, length = cut([(6.0, 8.0), (1.0, 2.0), (4.0, 5.0)])
    assert out == str(tmp_path / "talk clip 3 parts 0m04s.mp4")
    assert 3.6 < length < 4.6
    assert not [n for n in os.listdir(tmp_path) if n.startswith(".diva-clip-")]  # parts gone
    assert source.read_bytes() == before


def test_a_clip_name_still_being_cut_is_taken(tmp_path):
    src = str(tmp_path / "Talk.mp4")
    first = clips.clip_path(src, [(1, 2)])
    second = clips.clip_path(src, [(1, 2)], taken=[first])
    assert first != second and second.endswith("(2).mp4")
