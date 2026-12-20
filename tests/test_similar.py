"""Visual search (similar.py): frame signatures that ignore size, borders and
encoding, and the score between two videos. No video files needed."""

import os

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter

from mosaicplayer import similar


def _picture(w, h, seed=0, bars=0):
    """A frame with shapes (``seed`` changes them), ``bars`` px of black top and bottom."""
    img = QImage(w, h, QImage.Format_RGB32)
    img.fill(Qt.black)
    p = QPainter(img)
    area = QRectF(0, bars, w, h - 2 * bars)
    g = QLinearGradient(area.topLeft(), area.bottomRight())
    g.setColorAt(0, QColor(40 + 30 * seed, 90, 160))
    g.setColorAt(1, QColor(230, (200 - 40 * seed) % 256, 60))
    p.fillRect(area, g)
    p.setPen(Qt.NoPen)
    for i in range(5):
        p.setBrush(QColor(255 if (i + seed) % 2 else 20, 255 - 40 * i, 40 * i))
        x = area.left() + area.width() * ((i * 0.17 + seed * 0.31) % 0.8)
        y = area.top() + area.height() * ((i * 0.23 + seed * 0.13) % 0.7)
        p.drawEllipse(QRectF(x, y, area.width() * 0.18, area.height() * 0.25))
    p.end()
    return img


def _apart(a, b):
    return (a ^ b).bit_count()


def test_the_same_frame_at_other_sizes_and_with_black_bars_matches():
    big = similar.signature(_picture(1920, 1080))
    small = similar.signature(_picture(320, 180))
    boxed = similar.signature(_picture(1920, 1440, bars=180))  # letterboxed: 1920x1080 inside
    other = similar.signature(_picture(1920, 1080, seed=1))
    assert big is not None and big.bit_length() <= 128
    assert _apart(big, small) <= similar.MATCH_BITS
    assert _apart(big, boxed) <= similar.MATCH_BITS
    assert _apart(big, other) > similar.MATCH_BITS


def test_blank_frames_have_no_signature():
    black = QImage(640, 360, QImage.Format_RGB32)
    black.fill(Qt.black)
    grey = QImage(640, 360, QImage.Format_RGB32)
    grey.fill(QColor(128, 128, 128))
    assert similar.signature(black) is None
    assert similar.signature(grey) is None
    assert similar.signature(QImage()) is None


def test_score_counts_shared_frames_either_way():
    frames = [similar.signature(_picture(640, 360, seed=s)) for s in range(4)]
    others = [similar.signature(_picture(640, 360, seed=s)) for s in range(4, 8)]
    assert similar.score(frames, frames) == 1.0
    assert similar.score(frames, others) == 0.0
    clip = frames[1:3]  # cut from the longer one: all of its frames are there
    assert similar.score(frames, clip) == 1.0
    assert similar.score(frames, [frames[0], *others[:3]]) == 0.0  # one frame in common isn't enough
    assert similar.score(frames, [None, None]) == 0.0


def test_fingerprints_round_trip_and_videos_are_found(tmp_path):
    sigs = [similar.signature(_picture(320, 180)), None, 5]
    assert similar.decode(similar.encode(sigs)) == sigs
    (tmp_path / "sub").mkdir()
    for name in ("a.mp4", "sub/b.mkv", "c.jpg", "notes.txt"):
        (tmp_path / name).write_bytes(b"")
    found = similar.videos_in([str(tmp_path), str(tmp_path / "sub")])  # (b once)
    assert sorted(os.path.basename(p) for p in found) == ["a.mp4", "b.mkv"]
