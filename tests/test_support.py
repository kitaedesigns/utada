import sys
import threading
import time

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows COM")


def _in_ole_thread(work):
    """Run ``work`` on a fresh thread set up for OLE, as Qt sets up the GUI thread."""
    import ctypes
    out = {}

    def run():
        ctypes.windll.ole32.OleInitialize(None)
        try:
            out["result"] = work()
        except BaseException as e:  # noqa: BLE001
            out["error"] = e
    t = threading.Thread(target=run)
    t.start()
    t.join(60)
    if "error" in out:
        raise out["error"]
    return out["result"]


def test_closing_players_with_sound_keeps_the_threads_com():
    """mpv's WASAPI output ends with an unmatched CoUninitialize on the thread that
    closes the player: on the GUI thread that took Windows drag-and-drop away."""
    mpv = pytest.importorskip("mpv")
    from mosaicplayer import support

    def close_three():
        states = []
        for _ in range(3):
            p = mpv.MPV(vo="null", mute="yes", volume=0, terminal="no")
            p.play("av://lavfi:sine=frequency=440:duration=30")  # muted: nothing heard
            deadline = time.time() + 5
            while time.time() < deadline and p.time_pos is None:
                time.sleep(0.05)
            support.terminate_player(p)
            states.append(support.com_ready())
        return states
    assert _in_ole_thread(close_three) == [True, True, True]
