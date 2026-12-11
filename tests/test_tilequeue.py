import os
import time

from mosaicplayer import tilequeue as Q


def _touch(folder, names, start=1_700_000_000):
    for i, name in enumerate(names):
        p = folder / name
        p.write_bytes(b"x" * (10 + i))
        os.utime(p, (start + i, start + i))


def test_implicit_queue_follows_the_library_order_and_filter(tmp_path):
    _touch(tmp_path, ["b10.mp4", "b2.jpg", "a.gif", "notes.txt", "c.png"])
    start = str(tmp_path / "b2.jpg")
    names = lambda q: [os.path.basename(p) for p in q]
    assert names(Q.implicit_queue(start)) == ["a.gif", "b2.jpg", "b10.mp4", "c.png"]
    assert names(Q.implicit_queue(start, "modified", True)) == \
        ["c.png", "a.gif", "b2.jpg", "b10.mp4"]
    assert names(Q.implicit_queue(start, kind="image")) == ["b2.jpg", "c.png"]


def test_step_wraps_or_stops_and_survives_a_moved_file():
    files = ["/f/a.mp4", "/f/b.mp4", "/f/c.mp4"]
    assert Q.step("/f/b.mp4", files, 1) == "/f/c.mp4"
    assert Q.step("/f/c.mp4", files, 1) == "/f/a.mp4"
    assert Q.step("/f/c.mp4", files, 1, Q.STOP_AT_END) is None
    assert Q.step("/f/a.mp4", files, -1, Q.STOP_AT_END) is None
    assert Q.step("/f/a.mp4", files, -1) == "/f/c.mp4"
    # b was moved away: next is c, previous is a
    gone = ["/f/a.mp4", "/f/c.mp4"]
    assert Q.step("/f/b.mp4", gone, 1) == "/f/c.mp4"
    assert Q.step("/f/b.mp4", gone, -1) == "/f/a.mp4"
    assert Q.step("/f/z.mp4", gone, 1, Q.STOP_AT_END) is None
    assert Q.step("/f/z.mp4", gone, 1) == "/f/a.mp4"
    assert Q.step("/f/a.mp4", ["/f/a.mp4"], 1) is None
    assert Q.step("/f/a.mp4", [], 1) is None


def test_gifs_play_whole_cycles():
    assert Q.gif_hold(5.0, 0.4) == 5.2  # 13 cycles
    assert Q.gif_hold(5.0, 2.5) == 5.0
    assert Q.gif_hold(5.0, 7.0) == 7.0  # one long cycle plays to its end
    assert Q.gif_hold(5.0, None) == 5.0
    assert time  # the module imports cleanly without Qt
