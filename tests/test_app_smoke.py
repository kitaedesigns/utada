"""End-to-end smoke test: drives the real window through its menu actions.

Needs a display (X11/Wayland) and ffmpeg; skipped otherwise. Uses tiny
generated clips only.
"""

import locale
import os
import shutil
import subprocess
import sys
import time

import pytest
from PySide6.QtCore import QPoint, QPointF, QRect, Qt

from mosaicplayer import hoverbar, settings_file

HAS_DISPLAY = sys.platform == "win32" or os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
pytestmark = pytest.mark.skipif(not HAS_DISPLAY or not shutil.which("ffmpeg"),
                                reason="needs a display and ffmpeg")


@pytest.fixture(scope="module")
def clips(tmp_path_factory):
    folder = tmp_path_factory.mktemp("clips")
    for i, size in enumerate(["320x180", "180x320", "320x180", "240x180", "180x320", "320x180"]):
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        f"testsrc2=size={size}:rate=25:duration=2", "-c:v", "libx264", "-preset",
                        "ultrafast", "-pix_fmt", "yuv420p", str(folder / f"c{i}.mp4")], check=True)
    return folder


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    application = QApplication.instance() or QApplication([])
    locale.setlocale(locale.LC_NUMERIC, "C")
    yield application


def pump(app, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)


@pytest.fixture
def window(app, tmp_path, monkeypatch):
    from mosaicplayer.config import Config
    from mosaicplayer.window import MainWindow
    cfg = Config(autoplay_audio="none")  # tests stay silent (the default hears every tile)
    monkeypatch.setattr(cfg, "save", lambda: None)
    settings_file.write_section("window", {})  # not the mode the last test closed in
    (settings_file.config_dir() / "library.db").unlink(missing_ok=True)  # no tags from before
    win = MainWindow(cfg)
    win.resize(900, 600)
    win.show()
    yield win
    win.close()
    pump(app, 0.2)
    # Free this window (its OpenGL wall and players) now, not at some moment
    # during the next test, where it showed as a ~1 s pause.
    import gc
    from PySide6.QtCore import QCoreApplication, QEvent
    win.deleteLater()
    del win
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    gc.collect()
    pump(app, 0.1)


def test_full_session(app, window, clips, tmp_path):
    from mosaicplayer.layout import LAYOUT_MODES
    from mosaicplayer.playlist import read_gpls
    from mosaicplayer.options import END_ACTIONS

    c = window.canvas
    window.load([clips])
    pump(app, 2.5)
    assert len(c.tiles) == 6
    assert all(t.aspect_known for t in c.tiles), "every tile reported its video size"
    assert len(c.rects) == 6

    # Every packing mode lays out all tiles inside the canvas.
    for mode in LAYOUT_MODES:
        window.set_layout_mode(mode)
        pump(app, 0.4)
        assert len(c.rects) == 6, mode
    window.set_layout_mode("rows")
    pump(app, 0.3)

    # Frames are actually rendered and composited.
    assert c.tile_fps() >= 0
    pump(app, 1.0)
    assert sum(t.frames_drawn for t in c.tiles) > 30
    image = c.grabFramebuffer()
    assert not image.isNull()

    # Playback controls.
    c.set_all_paused(True)
    pump(app, 0.3)
    assert c.all_paused()
    c.set_all_paused(False)
    window.toggle_mute_all()
    for tile in c.tiles:
        tile.seek(1)
    c.sync_to(c.tiles[0])
    assert all(t.player.speed == 1.0 for t in c.tiles)  # no speed controls
    for action in END_ACTIONS:
        c.set_all_end_action(action)
    c.set_all_end_action("loop")

    # Arrange: swap, shuffle, sort, focus.
    first, second = c.tiles[0], c.tiles[1]
    c.swap(first, second)
    assert c.tiles[0] is second
    c.shuffle_order()
    c.sort_by_name()
    c.set_solo(c.tiles[2])
    pump(app, 0.3)
    assert len(c.rects) == 1
    c.set_solo(None)
    pump(app, 0.3)
    assert len(c.rects) == 6

    # Save and reload the playlist.
    out = tmp_path / "session.gpls"
    window._playlist_path = str(out)
    window.save_playlist()
    saved = read_gpls(out)
    assert len(saved.entries) == 6

    # Remove one, reload players (as after a decoder change), clear.
    c.remove_tile(c.tiles[-1])
    pump(app, 0.3)
    assert len(c.tiles) == 5
    c.reload_all()
    pump(app, 1.5)
    assert len(c.tiles) == 5
    window.close_all()
    pump(app, 0.3)
    assert not c.tiles

    window.load([str(out)])
    pump(app, 1.5)
    assert len(c.tiles) == 6


def test_focus_mode_and_merged_playlists(app, window, clips, tmp_path):
    from mosaicplayer.playlist import Entry, Playlist, write_gpls
    c = window.canvas
    window.load([clips])
    pump(app, 2.5)
    # Pause/play all only touches the focused video; the hidden ones stay paused.
    c.set_solo(c.tiles[0])
    pump(app, 0.3)
    c.set_all_paused(False)
    pump(app, 0.3)
    assert not c.tiles[0].paused
    assert all(t.paused for t in c.tiles[1:])
    c.set_solo(None)
    pump(app, 0.3)
    assert not any(t.paused for t in c.tiles)
    # Adding a playlist to videos already open must not make it the save target.
    extra = tmp_path / "extra.gpls"
    write_gpls(extra, Playlist([Entry(str(next(clips.iterdir())))]))
    window.load([str(extra)])
    pump(app, 0.5)
    assert window._playlist_path is None


def test_removed_tile_is_gone_at_once(app, window, clips):
    c = window.canvas
    window.load([clips])
    pump(app, 2.5)
    victim = c.tiles[2]
    rect = c._logical(c.rects[c._layout_tiles.index(victim)])
    c.remove_tile(victim)
    assert victim not in c._layout_tiles  # not drawn or clickable, even before relayout
    assert c.tile_at(rect.center()) is not victim
    assert len(c._layout_tiles) == len(c.rects) == 5


def test_stop_at_end_then_play_restarts(app, window, clips):
    c = window.canvas
    window.load([next(clips.iterdir())])
    pump(app, 2.0)
    tile = c.tiles[0]
    c.set_all_end_action("stop")
    tile.seek_to(1.9, exact=True)
    pump(app, 1.5)
    assert tile._at_end and tile.paused
    tile.set_paused(False)
    pump(app, 0.6)
    pos, _ = tile.progress()
    assert not tile.paused and pos < 1.5


def test_closed_tiles_are_freed(app, window, clips):
    import gc
    from PySide6.QtCore import QCoreApplication, QEvent
    from mosaicplayer.tile import Tile
    c = window.canvas
    for _ in range(3):
        window.load([clips])
        pump(app, 1.5)
        window.close_all()
        pump(app, 0.3)
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    gc.collect()
    assert not c.findChildren(Tile)
    assert sum(isinstance(o, Tile) for o in gc.get_objects()) <= 6  # not 18


def test_wheel_acts_once_per_notch(app, window, clips):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtGui import QWheelEvent
    c = window.canvas
    window.load([clips])
    pump(app, 2.5)
    tile = c._layout_tiles[0]
    pos = c._logical(c.rects[0]).center()

    def wheel(delta, mods=Qt.NoModifier):
        app.sendEvent(c, QWheelEvent(pos, c.mapToGlobal(pos), QPoint(0, 0), QPoint(0, delta),
                                     Qt.NoButton, mods, Qt.NoScrollPhase, False))

    for _ in range(8):  # one notch from a touchpad / high-resolution wheel
        wheel(15, Qt.AltModifier)
    assert tile.entry.size_weight == 1.41  # one step, not eight
    wheel(-120, Qt.AltModifier)
    assert tile.entry.size_weight == 1.0


def test_the_top_centre_of_a_video_shows_its_name(app, window, clips):
    c = window.canvas
    window.resize(1400, 800)
    window.load([str(clips / "c0.mp4"), str(clips / "c2.mp4")])
    assert _wait(app, lambda: len(c.tiles) == 2 and all(t.frames_drawn for t in c.tiles))
    for x in c.tiles:
        x.set_paused(True)
    pump(app, 0.5)
    t = c.tiles[0]
    vr = c.video_rect(t)
    at = (QPointF(vr.center().x(), vr.top() + 8 + 3) * c.devicePixelRatioF()).toPoint()
    _mouse(c, "move", QPointF(vr.center().x(), vr.top() + 80))  # lower: no name
    assert c.name_tile is None
    pump(app, 0.2)
    plain = c.grabFramebuffer().pixelColor(at)
    _mouse(c, "move", QPointF(vr.center().x(), vr.top() + 20))  # the top 50 px, centre
    assert c.name_tile is t
    pump(app, 0.2)
    assert c.grabFramebuffer().pixelColor(at) != plain  # the name's pill is drawn there
    _mouse(c, "move", QPointF(vr.left() + 10, vr.top() + 20))  # the corner (the handle)
    assert c.name_tile is None


def test_wheel_zooms_the_top_and_scrubs_the_bottom_third(app, window, clips):
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent
    c = window.canvas
    window.load([str(clips / "c0.mp4")])
    assert _wait(app, lambda: c.tiles and c.tiles[0].frames_drawn)
    pump(app, 0.5)
    tile = c.tiles[0]
    vr = c.video_rect(tile)
    seeks = []
    tile.seek = seeks.append

    def wheel(fy, delta=120):
        pos = QPointF(vr.center().x(), vr.top() + vr.height() * fy)
        app.sendEvent(c, QWheelEvent(pos, c.mapToGlobal(pos), QPoint(0, 0), QPoint(0, delta),
                                     Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False))
    c.hide_bar()
    wheel(0.9)  # the bottom third: seeks
    assert seeks == [5] and not tile.zoomed
    wheel(0.3)  # the top two thirds: zoom
    assert tile.zoomed and seeks == [5]
    del tile.seek


def test_a_folder_becomes_a_destination_from_the_library(app, window, talks, monkeypatch):
    from PySide6.QtWidgets import QMenu
    monkeypatch.setattr("mosaicplayer.destinations.save", lambda items: None)
    s = window.sidebar
    out = talks / "keep"
    out.mkdir()
    window.destinations = []
    window._sync_send()

    def menu_for(folder):
        menu = QMenu(window)
        s._destination_action(menu, folder)
        return {a.text(): a for a in menu.actions()}
    acts = menu_for(str(out))
    assert list(acts) == ["Use as a destination (Ctrl+1)"]
    acts["Use as a destination (Ctrl+1)"].trigger()
    assert [d.path for d in window.destinations] == [str(out)]
    tops = {s.tree.topLevelItem(i).text(0): s.tree.topLevelItem(i)
            for i in range(s.tree.topLevelItemCount())}
    group = tops["Destinations"]
    assert group.childCount() == 1 and group.child(0).text(0) == "keep"
    assert "Ctrl+1" in group.child(0).toolTip(0)
    s.tree.setCurrentItem(group.child(0))  # a click opens it
    assert s.location == str(out)
    menu_for(str(out))["Remove from destinations"].trigger()
    assert window.destinations == []
    tops = {s.tree.topLevelItem(i).text(0): s.tree.topLevelItem(i)
            for i in range(s.tree.topLevelItemCount())}
    assert tops["Destinations"].child(0).flags() == Qt.NoItemFlags  # the hint


def test_keyboard_shortcuts(app, window, clips, monkeypatch):
    import time
    from PySide6.QtTest import QTest
    c = window.canvas
    cfg = window.cfg
    window.activateWindow()
    window.load([clips])
    pump(app, 2.5)
    c.setFocus()

    def key(k, mod=Qt.NoModifier):
        # Shortcuts only reach the active window. While someone is using the
        # desktop, the window manager may keep focus elsewhere: skip, don't fail.
        deadline = time.monotonic() + 3
        while app.activeWindow() is not window and time.monotonic() < deadline:
            window.activateWindow()
            pump(app, 0.05)
        if app.activeWindow() is not window:
            pytest.skip("the window manager did not give the test window keyboard focus")
        QTest.keyClick(c, k, mod)
        pump(app, 0.2)

    key(Qt.Key_Space, Qt.ShiftModifier)  # Shift+Space: all (Space alone: the current tile)
    assert c.all_paused()
    key(Qt.Key_Space, Qt.ShiftModifier)
    for i, mode in enumerate(["puzzle", "rows", "columns", "grid", "fixed-grid"], 1):
        key(getattr(Qt, f"Key_{i}"), Qt.AltModifier)  # plan 2.9 needs bare 0 and 1 for zoom
        assert cfg.layout_mode == mode
    key(Qt.Key_1, Qt.AltModifier)
    c.hovered = tile = c._layout_tiles[0]
    key(Qt.Key_Equal, Qt.AltModifier)
    assert tile.entry.size_weight == 1.41
    key(Qt.Key_0, Qt.AltModifier)
    assert tile.entry.size_weight == 1.0
    # Zoom keys (plan 2.9): + / - step, Shift+arrows pan, 0 fits.
    key(Qt.Key_Plus)
    assert tile.zoomed and not tile.entry.size_weight != 1.0
    key(Qt.Key_Minus)
    assert not tile.zoomed
    key(Qt.Key_Plus)
    key(Qt.Key_Plus)
    key(Qt.Key_Right, Qt.ShiftModifier)
    assert tile.pan_x < 0  # looking further right: the picture moves left
    key(Qt.Key_Down, Qt.ShiftModifier)
    assert tile.pan_y < 0
    key(Qt.Key_0)
    assert (tile.zoom, tile.pan_x, tile.pan_y) == (0, 0, 0)
    assert cfg.layout_mode == "puzzle"  # 0 and 1 no longer change the layout
    gap = cfg.gap
    key(Qt.Key_BracketRight)
    assert cfg.gap == gap + 2
    key(Qt.Key_N, Qt.ControlModifier)  # File > New clears everything
    assert not c.tiles
    window.load([clips])
    deadline = time.monotonic() + 4  # the layout waits for the videos' sizes
    while not c._layout_tiles and time.monotonic() < deadline:
        pump(app, 0.05)
    c.hovered = c._layout_tiles[0]
    key(Qt.Key_M, Qt.ControlModifier)  # master mute (plan 2.5)
    assert c.master.muted and all(t.player.mute for t in c.tiles)
    key(Qt.Key_M, Qt.ControlModifier)
    assert not c.master.muted
    key(Qt.Key_Down, Qt.ControlModifier)
    assert c.master.volume == 0.9 and cfg.master_volume == 0.9
    key(Qt.Key_Up, Qt.ControlModifier)
    assert c.master.volume == 1.0
    heard = c.current
    key(Qt.Key_M, Qt.ControlModifier | Qt.ShiftModifier)  # hear only the current tile
    assert [t.audible for t in c.tiles] == [t is heard for t in c.tiles]
    key(Qt.Key_T)  # bare T is for tags (R22): the quick picker for the current tile
    assert window._tag_picker is not None
    window._tag_picker.close()
    pump(app, 0.05)
    assert not cfg.stay_on_top
    # Off Windows, always on top re-shows the window: it must get focus back.
    key(Qt.Key_T, Qt.ControlModifier)
    deadline = time.monotonic() + 5
    while app.activeWindow() is not window and time.monotonic() < deadline:
        pump(app, 0.05)
    assert cfg.stay_on_top
    key(Qt.Key_Space, Qt.ShiftModifier)
    assert c.all_paused()
    key(Qt.Key_T, Qt.ControlModifier)
    assert not cfg.stay_on_top
    key(Qt.Key_F10)
    assert window.mode == "maximized"
    key(Qt.Key_F11)
    assert window.mode == "fullscreen"
    key(Qt.Key_Escape)
    assert window.mode == "maximized"
    key(Qt.Key_F10)
    assert window.mode == "normal"


def test_toasts_show_file_names_literally(app, window):
    window.toast("<i>clip</i> & co")
    assert window._toast.textFormat() == Qt.PlainText


def test_overlay_timer_idles(app, window, clips):
    c = window.canvas
    window.load([clips])
    pump(app, 2.0)
    c.hovered = None
    c._sync_overlay_timer()
    assert not c._overlay_timer.isActive()
    c.set_hud(True)
    assert c._overlay_timer.isActive()
    c.set_hud(False)
    assert not c._overlay_timer.isActive()


def test_settings_dialog_round_trip(app, window):
    from dataclasses import replace
    from mosaicplayer.settings_dialog import SettingsDialog
    dialog = SettingsDialog(window.cfg, window)
    dialog.gap.setValue(6)
    dialog.layout_mode.setCurrentIndex(dialog.layout_mode.findData("columns"))
    dialog._accept()
    assert dialog.result_config.gap == 6
    assert dialog.result_config.layout_mode == "columns"
    window._replace_config(replace(dialog.result_config, titles="always"))
    assert window.cfg.layout_mode == "columns"
    # Menus show the new values.
    assert window.mode_actions["columns"].isChecked()
    assert window.title_actions["always"].isChecked()


def test_crop_toggle_keeps_custom_amount(app, window):
    window.cfg.max_crop = 0.25  # set in Settings
    window.set_crop(False)
    assert window.cfg.max_crop == 0.0
    window.set_crop(True)
    assert window.cfg.max_crop == 0.25


def test_fullscreen_returns_to_maximized(app, window):
    def wait_for(condition, seconds=4):
        end = time.monotonic() + seconds
        while not condition() and time.monotonic() < end:
            pump(app, 0.05)
        return condition()

    window.showMaximized()
    if not wait_for(window.isMaximized):
        pytest.skip("window manager did not maximize")
    window.toggle_fullscreen()
    assert wait_for(window.isFullScreen)
    window.toggle_fullscreen()
    assert wait_for(lambda: window.isMaximized() and not window.isFullScreen())


def test_settings_restore_defaults_waits_for_ok(app, window):
    from dataclasses import fields, replace
    from mosaicplayer.config import Config
    from mosaicplayer.settings_dialog import SettingsDialog
    changed = replace(window.cfg, gap=12, max_crop=0.35, decoder_mode="cpu", start_muted=True,
                      background="#123456", recent_files=["a.gpls", "b.gpls"], recent_limit=5)
    dialog = SettingsDialog(changed, window)
    assert dialog.max_crop.value() == 35  # not clamped to a lower maximum
    dialog._defaults()
    assert dialog.result_config is None  # nothing applied until OK
    dialog._accept()
    defaults = Config()
    for f in fields(Config):
        # Recent playlists and the library's state (folders, view) are not settings
        # the window shows: Restore defaults keeps them.
        kept = f.name == "recent_files" or f.name.startswith("library_")
        expected = getattr(changed if kept else defaults, f.name)
        assert getattr(dialog.result_config, f.name) == expected, f.name


def test_settings_trims_recent_playlists(app, window):
    from dataclasses import replace
    from mosaicplayer.settings_dialog import SettingsDialog
    dialog = SettingsDialog(replace(window.cfg, recent_files=list("abcdef")), window)
    dialog.recent_limit.setValue(2)
    dialog._accept()
    assert dialog.result_config.recent_files == ["a", "b"]


def test_saving_at_once_keeps_saved_positions(app, window, clips, tmp_path):
    from mosaicplayer.playlist import Entry, Playlist, read_gpls, write_gpls
    source = tmp_path / "positions.gpls"
    paths = sorted(str(p) for p in clips.iterdir())[:3]
    write_gpls(source, Playlist([Entry(p, position=1.25) for p in paths]))
    window.load([str(source)])
    window.save_playlist()  # before the videos have loaded
    assert [e.position for e in read_gpls(source).entries] == [1.25] * 3


def test_layout_in_flight_cannot_bring_back_closed_tiles(app, window, clips):
    c = window.canvas
    window.load([clips])
    pump(app, 2.5)
    old_tiles, old_result, generation = list(c._layout_tiles), c.layout_info, c._layout_generation
    window.close_all()
    # A refine thread that started before the close delivers its result now.
    c._layout_done.emit(generation, (old_tiles, old_result, None))
    pump(app, 0.05)
    assert not c._layout_tiles and c.tile_at(c.rect().center()) is None


def test_playlists_keep_their_settings(app, window, clips, tmp_path):
    import json
    from mosaicplayer.playlist import Entry, Playlist, write_gpls
    c, cfg = window.canvas, window.cfg
    defaults = cfg.playlist_settings()
    window.load([clips])
    pump(app, 1.0)
    # Changed from the menus and keys: this playlist only.
    window.set_layout_mode("rows")
    window.set_gap(8)
    cfg.max_crop = 0.25
    c.set_all_end_action("next")
    c.set_seed(3)
    out = tmp_path / "with-settings.gpls"
    window._playlist_path = str(out)
    window.save_playlist()
    saved = json.loads(next(ln for ln in out.read_text().splitlines() if ln.startswith("#P:"))[3:])
    assert saved["mosaicplayer"] == {**cfg.playlist_settings(), "seed": 3}
    assert cfg._defaults == defaults  # the defaults didn't change

    window.close_all()
    assert cfg.playlist_settings() == defaults and c.layout_seed == 0
    window.load([str(out)])
    assert (cfg.layout_mode, cfg.gap, cfg.max_crop, cfg.end_action) == ("rows", 8, 0.25, "next")
    assert c.layout_seed == 3
    assert window.mode_actions["rows"].isChecked() and window.crop_action.isChecked()
    pump(app, 1.0)
    assert all(t.end_action == "next" for t in c.tiles)

    # A playlist without settings (say, from GridPlayer) opens with the defaults.
    plain = tmp_path / "plain.gpls"
    write_gpls(plain, Playlist([Entry(str(next(clips.iterdir())))]))
    window.close_all()
    window.load([str(out)])
    window.close_all()
    window.load([str(plain)])
    assert cfg.playlist_settings() == defaults

    # Save as default.
    window.set_layout_mode("columns")
    window.save_settings_as_default()
    assert cfg._defaults["layout_mode"] == "columns" and cfg.is_default()
    window.set_layout_mode("grid")
    window.use_default_settings()
    assert cfg.layout_mode == "columns" and window.mode_actions["columns"].isChecked()


def test_random_positions_are_not_snapped_to_keyframes(app, window, tmp_path):
    # One keyframe in the whole clip: keyframe seeks would all land on 0.
    clip = tmp_path / "one_keyframe.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc2=size=320x180:rate=25:duration=8", "-c:v", "libx264", "-g", "1000",
                    "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(clip)], check=True)
    c = window.canvas
    window.cfg.allow_duplicates = True  # the same clip in four tiles
    window.load([str(clip)] * 4)
    pump(app, 2.0)
    c.set_all_paused(True)
    for tile in c.tiles:
        tile.seek_random()
    pump(app, 1.0)
    positions = [tile.progress()[0] for tile in c.tiles]
    assert len({round(p, 1) for p in positions}) >= 3, positions
    assert max(positions) > 1.0


# --- Phase 2.1: drag and drop, media types, duplicates, the 6-tile wall ---------


@pytest.fixture(scope="module")
def media(tmp_path_factory, clips):
    """Two clips, a JPG, a GIF, a text file, and a clip in a subfolder."""
    folder = tmp_path_factory.mktemp("media")
    shutil.copy(clips / "c0.mp4", folder / "clip 10.mp4")
    shutil.copy(clips / "c1.mp4", folder / "clip 2.mp4")
    for name, args in (("still.jpg", ["-frames:v", "1"]),
                       ("anim.gif", ["-t", "1", "-r", "10"])):
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        "testsrc2=size=320x240:rate=10", *args, str(folder / name)], check=True)
    (folder / "notes.txt").write_text("not media")
    (folder / "sub").mkdir()
    shutil.copy(clips / "c2.mp4", folder / "sub" / "deep.mp4")
    return folder


def _drop(window, paths, at=None):
    """Drag ``paths`` over the window and drop them at ``at`` (window coordinates).

    Returns the drop-zone hint that was showing just before the drop.
    """
    from PySide6.QtCore import QMimeData, QUrl
    from PySide6.QtGui import QDragEnterEvent, QDropEvent
    from PySide6.QtWidgets import QApplication
    mime = QMimeData()
    mime.setUrls([QUrl(p) if "://" in str(p) else QUrl.fromLocalFile(str(p)) for p in paths])
    c = window.canvas  # by default, the middle of the wall (not of the window:
    pos = at or c.mapTo(window, c.rect().center()).toPointF()  # the library is wide)
    window.dragEnterEvent(QDragEnterEvent(pos.toPoint(), Qt.CopyAction, mime, Qt.LeftButton,
                                          Qt.NoModifier))
    hint = window.canvas.drop_hint
    window.dropEvent(QDropEvent(pos, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
    QApplication.processEvents()  # the drop's work runs just after it (dropwork)
    return hint


def _tile_center(window, tile):
    """The middle of ``tile`` in window coordinates."""
    c = window.canvas
    return c.mapTo(window, c._rect_of(tile).center().toPoint()).toPointF()


def _names(c):
    return [os.path.basename(t.entry.path) for t in c.tiles]


def test_drop_mixed_media_skips_the_rest(app, window, media):
    c = window.canvas
    hint = _drop(window, [media / n for n in
                          ("clip 10.mp4", "notes.txt", "still.jpg", "clip 2.mp4", "anim.gif")])
    assert hint[0].startswith("Drop to add") and hint[1] is None
    assert c.drop_hint is None  # the overlay goes away on drop
    # Sorted by name, whatever order Explorer lists them in.
    assert _names(c) == ["anim.gif", "clip 2.mp4", "clip 10.mp4", "still.jpg"]
    assert [t.entry.kind for t in c.tiles] == ["gif", "video", "video", "image"]
    assert len({t.entry.id for t in c.tiles}) == 4
    assert window._toast.isVisible() and "notes.txt" in window._toast.text()
    pump(app, 2.5)
    for tile in c.tiles:
        assert tile.error is None and tile.aspect_known and tile.frames_drawn > 0, tile.title
    still = c.tiles[3]
    assert not still._at_end  # a still image stays up (no 1 s timeout)
    assert not window._empty.isVisible()


def test_drop_folder_one_level_unless_set(app, window, media):
    c = window.canvas
    _drop(window, [media])
    assert _names(c) == ["anim.gif", "clip 2.mp4", "clip 10.mp4", "still.jpg"]
    window.close_all()
    window.cfg.recursive_folders = True
    _drop(window, [media])
    assert _names(c)[-1] == "deep.mp4"
    assert len(c.tiles) == 5


def test_duplicates_need_the_setting(app, window, media):
    c = window.canvas
    _drop(window, [media / "clip 2.mp4"])
    _drop(window, [media / "clip 2.mp4"])
    assert len(c.tiles) == 1
    assert "Already on the wall: clip 2.mp4" in window._toast.text()
    # The same file spelled differently is still the same file.
    window.load([str(media / "sub" / ".." / "CLIP 2.mp4") if sys.platform == "win32"
                 else str(media / "sub" / ".." / "clip 2.mp4")])
    assert len(c.tiles) == 1
    window.cfg.allow_duplicates = True
    _drop(window, [media / "clip 2.mp4"])
    assert len(c.tiles) == 2


def test_rejects_non_media_missing_and_web(app, window, media, tmp_path):
    c = window.canvas
    _drop(window, [media / "notes.txt"])
    assert not c.tiles and "Not a video, GIF or image: notes.txt" in window._toast.text()
    window.load([str(tmp_path / "gone.mp4")])
    assert not c.tiles and "Not found: gone.mp4" in window._toast.text()
    _drop(window, ["https://example.com/talk.mp4"])
    assert not c.tiles and "Only local files play" in window._toast.text()
    empty = tmp_path / "empty"
    empty.mkdir()
    window.load([empty])
    assert "No videos, GIFs or images in: empty" in window._toast.text()
    assert window._empty.isVisible()


def test_corrupt_file_gets_an_error_tile(app, window, clips, tmp_path):
    broken = tmp_path / "corrupt.mp4"
    broken.write_bytes((clips / "c0.mp4").read_bytes()[:1500])  # truncated
    junk = tmp_path / "junk.mp4"
    junk.write_bytes(b"this is not a video" * 100)
    window.load([broken, junk, clips / "c1.mp4"])
    pump(app, 2.5)
    c = window.canvas
    errors = {t.title: t.error for t in c.tiles}
    assert errors["corrupt"] and errors["junk"] and errors["c1"] is None


def test_wall_holds_twenty_and_full_wall_replaces(app, window, clips, media, tmp_path):
    c = window.canvas
    many = tmp_path / "many"
    many.mkdir()
    for i in range(28):
        shutil.copy(clips / f"c{i % 6}.mp4", many / f"talk {i + 1}.mp4")
    _drop(window, [many])
    assert _names(c) == [f"talk {i}.mp4" for i in range(1, 21)]
    assert "The wall holds 20 tiles. Not added: talk 21.mp4, talk 22.mp4, talk 23.mp4 and 5 more" \
        in window._toast.text()
    assert _wait(app, lambda: len(c._layout_tiles) == 20, timeout=15)
    pump(app, 2.0)

    # Full: one file dropped on a tile replaces that tile, reusing its player.
    third = c.tiles[2]
    player = third.player
    hint = _drop(window, [media / "still.jpg"], at=_tile_center(window, third))
    assert hint == ("Replace “talk 3”", third)
    assert c.tiles[2] is third and third.player is player
    assert _names(c)[2] == "still.jpg" and len(c.tiles) == 20

    # Opened another way (or dropped on no tile): click the tile to replace.
    window.load([media / "anim.gif"])
    assert c.pick is not None and len(c.tiles) == 20
    from PySide6.QtTest import QTest
    first = c.tiles[0]
    QTest.mouseClick(c, Qt.LeftButton, Qt.NoModifier, c._rect_of(first).center().toPoint())
    assert c.pick is None and _names(c)[0] == "anim.gif"
    assert not first.paused  # the click chose a tile; it did not also pause it

    # Esc (or a right-click) cancels; nothing changes.
    before = _names(c)
    window.load([media / "clip 2.mp4"])
    assert c.pick is not None
    window.escape()
    assert c.pick is None and _names(c) == before

    # Several files onto a full wall: nothing added, and the notice says why.
    hint = _drop(window, [media / "clip 2.mp4", media / "clip 10.mp4"])
    assert "full" in hint[0] and hint[1] is None
    assert _names(c) == before and "The wall is full" in window._toast.text()
    pump(app, 1.5)
    assert all(t.error is None for t in c.tiles)

    # Closing a tile makes room again.
    c.remove_tile(c.tiles[-1])
    _drop(window, [media / "clip 2.mp4"])
    assert len(c.tiles) == 20 and _names(c)[-1] == "clip 2.mp4"


def test_drag_leave_clears_the_overlay(app, window, media):
    from PySide6.QtCore import QMimeData, QPoint, QUrl
    from PySide6.QtGui import QDragEnterEvent, QDragLeaveEvent
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(media / "still.jpg"))])
    window.dragEnterEvent(QDragEnterEvent(QPoint(50, 50), Qt.CopyAction, mime, Qt.LeftButton,
                                          Qt.NoModifier))
    assert window.canvas.drop_hint is not None and not window._empty.isVisible()
    window.dragLeaveEvent(QDragLeaveEvent())
    assert window.canvas.drop_hint is None and window._empty.isVisible()


def test_trimmed_playlist_is_not_a_save_target(app, window, clips, tmp_path):
    from mosaicplayer.playlist import Entry, Playlist, write_gpls
    big = tmp_path / "many.gpls"
    paths = [str(clips / f"c{i % 6}.mp4") for i in range(24)]
    write_gpls(big, Playlist([Entry(p) for p in paths]))
    window.cfg.allow_duplicates = True
    window.load([str(big)])
    assert len(window.canvas.tiles) == 20
    assert window._playlist_path is None  # Ctrl+S must not overwrite it with 20 of 24
    window.close_all()
    small = tmp_path / "three.gpls"
    write_gpls(small, Playlist([Entry(p) for p in paths[:3]]))
    window.load([str(small)])
    assert window._playlist_path == str(small)


def test_rotated_video_gets_a_tile_of_its_shown_shape(app, window, clips, tmp_path):
    # A landscape clip tagged "rotate 90" (as phones record portrait video) shows portrait.
    rotated = tmp_path / "phone.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-display_rotation", "90",
                    "-i", str(clips / "c0.mp4"), "-c", "copy", str(rotated)], check=True)
    window.load([rotated])
    pump(app, 2.0)
    tile = window.canvas.tiles[0]
    assert tile.aspect_known and abs(tile.aspect - 180 / 320) < 0.01, tile.aspect


# --- Phase 2.2: media handling -------------------------------------------------------


@pytest.fixture(scope="module")
def media22(tmp_path_factory):
    """Stills to flip through, a clip with sound, and an animated WebP if ffmpeg can."""
    folder = tmp_path_factory.mktemp("media22")

    def ff(*args):
        return subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", *args],
                              capture_output=True).returncode == 0

    for name in ("a 1.jpg", "a 2.png", "a 10.jpg"):
        assert ff("-f", "lavfi", "-i", "testsrc2=size=320x240", "-frames:v", "1",
                  str(folder / name))
    assert ff("-f", "lavfi", "-i", "testsrc2=size=320x240:rate=10:duration=1",
              str(folder / "a 3.gif"))
    assert ff("-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25:duration=2", "-f", "lavfi",
              "-i", "sine=frequency=440:duration=2", "-c:v", "libx264", "-preset", "ultrafast",
              "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(folder / "sound.mp4"))
    (folder / "anim").mkdir()  # its own folder: the flip test counts the files above
    ff("-f", "lavfi", "-i", "testsrc2=size=320x240:rate=10:duration=1", "-loop", "0",
       str(folder / "anim" / "moving.webp"))  # needs libwebp; the test using it skips without
    return folder


def test_images_stay_up_and_do_not_pause(app, window, media22):
    c = window.canvas
    window.load([media22 / "a 1.jpg"])
    pump(app, 2.5)  # mpv's own default would end a still after 1 s
    tile = c.tiles[0]
    assert tile.entry.kind == "image" and not tile._at_end and tile.frames_drawn > 0
    tile.toggle_pause()
    assert not tile.paused  # a still has nothing to pause
    assert not tile.uses_gpu  # and never takes a GPU decoder


def test_gif_loops_and_takes_no_gpu_decoder(app, window, media22):
    c = window.canvas
    window.load([media22 / "a 3.gif"])  # 1 s long
    pump(app, 2.5)
    tile = c.tiles[0]
    assert tile.entry.kind == "gif" and not tile._at_end and not tile.uses_gpu
    assert tile.frames_drawn > 15  # still animating after it ended once


def test_audio_is_detected(app, window, clips, media22):
    c = window.canvas
    window.load([media22 / "sound.mp4", clips / "c0.mp4"])
    pump(app, 2.0)
    by_name = {t.title: t for t in c.tiles}
    assert by_name["sound"].has_audio is True
    assert by_name["c0"].has_audio is False


def test_hover_facts_per_type(app, window, clips, media22):
    from mosaicplayer.canvas import _tile_facts
    c = window.canvas
    window.load([media22 / "a 1.jpg", media22 / "a 3.gif", clips / "c0.mp4"])
    pump(app, 2.0)
    facts = {t.title: _tile_facts(t) for t in c.tiles}
    assert facts["a 1"][:3] == ["a 1", "IMG", "320×240"]
    assert not any("/" in f for f in facts["a 1"])  # no timeline for a still
    assert facts["a 3"][1] == "GIF" and any(" / " in f for f in facts["a 3"])
    video = facts["c0"]
    assert video[1:3] == ["VIDEO", "320×180"] and "no audio" in video
    assert any(f in video for f in ("GPU decode", "CPU decode", "SW decode"))


def test_left_right_flip_through_pictures(app, window, media22):
    c = window.canvas
    window.load([media22 / "a 2.png"])
    pump(app, 1.0)
    tile = c.tiles[0]
    names = []
    for step in (1, 1, 1, -1):
        window._left_right(tile, step)
        names.append(os.path.basename(tile.entry.path))
    # Natural order: a 1, a 2, a 3 (GIF), a 10; wrapping; the same player throughout.
    assert names == ["a 3.gif", "a 10.jpg", "a 1.jpg", "a 10.jpg"]
    assert c.tiles == [tile]


def test_transparency_setting_reaches_the_players(app, window, media22):
    window.load([media22 / "a 2.png"])
    pump(app, 1.0)
    tile = window.canvas.tiles[0]
    assert tile.player.background == "color"
    window.cfg.transparency = "checker"
    window._settings_changed()
    assert tile.player.background == "tiles"


def test_animated_webp_plays_like_a_gif(app, window, media22):
    if not (media22 / "anim" / "moving.webp").exists():
        pytest.skip("ffmpeg without libwebp")
    window.load([media22 / "anim" / "moving.webp"])
    pump(app, 2.0)
    tile = window.canvas.tiles[0]
    assert tile.entry.kind == "gif"
    tile.toggle_pause()
    assert tile.paused


# --- Phase 2.3: tile layout ---------------------------------------------------------------


def test_default_layout_is_a_grid_of_whole_pictures(app, window, clips):
    c, cfg = window.canvas, window.cfg
    assert (cfg.layout_mode, cfg.max_crop) == ("grid", 0.0)
    window.load([clips])
    pump(app, 2.5)
    assert len(c.rects) == 6
    assert all(t.player.panscan == 0.0 for t in c.tiles)  # letterbox, never crop
    for tile, rect in zip(c._layout_tiles, c.rects):
        assert abs(rect.w / rect.h - tile.aspect) < 0.02  # each tile has its picture's shape
    window.set_crop(True)  # the opt-in "allow cropping"
    assert all(t.player.panscan == 1.0 for t in c.tiles)
    window.set_crop(False)
    assert all(t.player.panscan == 0.0 for t in c.tiles)


def test_keys_act_on_the_current_tile(app, window, clips):
    c = window.canvas
    window.load([clips / "c0.mp4"])
    pump(app, 1.0)
    only = c.tiles[0]
    assert c.hovered is None and c.current is only  # one tile: that tile
    window.load([clips / "c1.mp4", clips / "c2.mp4"])
    pump(app, 1.0)
    a, b, d = c.tiles
    assert c.current is None  # several tiles, none hovered or focused yet
    c.last_hovered = b  # the mouse was over b, then left the window
    assert c.current is b
    c.set_solo(d)
    assert c.current is d  # the focused tile wins over the last hovered one
    c.hovered = a
    assert c.current is a  # the tile under the mouse wins over everything
    c.hovered = None
    c.set_solo(None)
    window._current(c.remove_tile)()  # what Del does
    assert b not in c.tiles and c.current is None


def test_one_file_at_a_time(app, window, clips, media22):
    c, cfg = window.canvas, window.cfg
    cfg.one_at_a_time = True
    window.load([clips / "c0.mp4"])
    pump(app, 1.0)
    tile = c.tiles[0]
    tile.set_volume(0.4)
    window.load([media22 / "a 1.jpg"])  # replaces, reusing the tile, its volume and mode
    assert c.tiles == [tile] and tile.entry.path.endswith("a 1.jpg")
    assert tile.entry.volume == 0.4
    assert not window._toast.isVisible()  # opening is just opening: no "Replaced" notice
    window.load([clips])  # a folder: its first file
    assert c.tiles == [tile] and tile.entry.path.endswith("c0.mp4")
    assert "One file at a time is on. Not added" in window._toast.text()
    cfg.one_at_a_time = False
    window.load([clips / "c1.mp4"])
    assert len(c.tiles) == 2


def test_focus_mode_round_trip_and_pausing_others(app, window, clips):
    c, cfg = window.canvas, window.cfg
    window.load([clips])
    pump(app, 2.5)
    before = list(c.rects)
    focused = c.tiles[1]
    c.set_solo(focused)
    pump(app, 0.5)
    assert len(c.rects) == 1 and c._layout_tiles == [focused]
    assert all(t.player.pause for t in c.tiles if t is not focused)  # default: others pause
    cfg.pause_others_when_focused = False
    window._settings_changed()
    pump(app, 0.3)
    assert not any(t.player.pause for t in c.tiles)  # the setting off: all keep playing
    window.escape()  # Esc leaves focus mode
    pump(app, 0.5)
    assert c.solo is None and c.rects == before  # back to the same layout


# --- Phase 2.4: hover controls --------------------------------------------------------------


def _mouse(c, kind, point, buttons=Qt.NoButton, button=Qt.NoButton):
    """Send a mouse event straight to the canvas (QTest moves the real cursor on Windows,
    and the event then goes to whatever window is under it)."""
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication
    types = {"move": QEvent.MouseMove, "press": QEvent.MouseButtonPress,
             "release": QEvent.MouseButtonRelease, "double": QEvent.MouseButtonDblClick}
    point = QPointF(point)
    event = QMouseEvent(types[kind], point, c.mapToGlobal(point), button, buttons,
                        Qt.NoModifier)
    QApplication.sendEvent(c, event)


def _hover(app, c, tile):
    """Move the mouse onto ``tile`` and wait for its controls to fade in."""
    _mouse(c, "move", c._rect_of(tile).center())
    pump(app, 0.4)
    return c._bars_for(tile)


def _click(app, c, point, double=False):
    _mouse(c, "move", point)
    _mouse(c, "press", point, Qt.LeftButton, Qt.LeftButton)
    _mouse(c, "release", point, Qt.NoButton, Qt.LeftButton)
    if double:  # Qt sends the second click as a press, then a double-click event
        _mouse(c, "press", point, Qt.LeftButton, Qt.LeftButton)
        _mouse(c, "double", point, Qt.LeftButton, Qt.LeftButton)
        _mouse(c, "release", point, Qt.NoButton, Qt.LeftButton)
    pump(app, 0.2)


def test_hover_controls_fade_in_act_and_fade_out(app, window, media22):
    c = window.canvas
    window.load([media22 / "sound.mp4"])
    pump(app, 1.5)
    tile = c.tiles[0]
    assert not c._bars_shown()
    bars = _hover(app, c, tile)
    assert c._bar_tile is tile and c._bar_opacity == 1.0 and c._overlay_timer.isActive()
    paused = tile.paused
    _click(app, c, bars.controls["play"].center())
    assert tile.paused is not paused
    _click(app, c, bars.bottom.topLeft() + QPointF(bars.controls["play"].width() * 2.5, 2))
    assert tile.paused is not paused  # a click on the bar itself doesn't pause the video
    muted = tile.entry.muted
    _click(app, c, bars.controls["mute"].center())
    assert tile.entry.muted is not muted
    volume = tile.entry.volume
    _wheel(c, bars.controls["mute"].center(), dy=-120)  # the wheel on mute: volume
    assert tile.entry.volume == pytest.approx(volume - 0.05)
    assert bars.top == bars.controls["handle"]  # only the drag handle up there
    assert not {"close", "focus", "mode", "volume"} & set(bars.controls)
    assert bars.bottom.width() <= hoverbar.PILL_MAX + 1  # one small pill
    vr = c.video_rect(tile)
    assert vr.contains(bars.bottom)  # on the picture, at the bottom centre
    assert abs(bars.bottom.center().x() - vr.center().x()) < 1
    seek = bars.controls["seek"]
    _click(app, c, QPointF(seek.left() + seek.width() * 0.75, seek.center().y()))
    pump(app, 0.3)
    pos, dur = tile.progress()
    assert abs(pos - dur * 0.75) < 0.3
    # Idle: the controls fade out (2 s in the app; shortened here).
    c._bar_idle.setInterval(200)
    _mouse(c, "move", c._rect_of(tile).center())
    pump(app, 0.8)
    assert c._bar_opacity == 0.0 and not c._bars_shown()
    assert not c._overlay_timer.isActive()  # idle: nothing repaints for the controls
    c._bar_idle.setInterval(2000)
    c.remove_tiles([tile])
    assert not c.tiles and c._bar_tile is None


def test_hover_controls_per_kind_and_quick_clicks(app, window, media22):
    c = window.canvas
    window.load([media22 / "a 1.jpg", media22 / "a 3.gif"])
    pump(app, 1.5)
    image, gif = c.tiles
    assert set(_hover(app, c, gif).controls) >= {"play", "prev", "next"}
    assert "seek" not in c._bars_for(gif).controls
    bars = _hover(app, c, image)
    assert "play" not in bars.controls and "volume" not in bars.controls
    # Two quick clicks on Next are two steps, not a double-click that focuses.
    _click(app, c, bars.controls["next"].center(), double=True)
    assert os.path.basename(image.entry.path) == "a 10.jpg"  # a 1 -> a 2 -> (a 3 shown) -> a 10
    assert c.solo is None


def test_space_m_and_arrows_act_on_the_current_tile_only(app, window, clips):
    c = window.canvas
    window.load([clips / "c0.mp4", clips / "c1.mp4"])
    pump(app, 1.5)
    a, b = c.tiles
    c.hovered = a
    run = {act.shortcut().toString(): act for act in window.actions() if not act.shortcut().isEmpty()}
    run["Space"].trigger()
    assert a.paused and not b.paused
    run["M"].trigger()
    assert a.entry.muted is not b.entry.muted
    a.set_muted(True)
    a.set_volume(0.5)
    run["Up"].trigger()
    assert a.entry.volume == 0.6 and not a.entry.muted  # louder also unmutes
    run["Down"].trigger()
    run["Down"].trigger()
    assert a.entry.volume == 0.4 and b.entry.volume == 1.0
    assert c._bar_tile is a  # the key brought up that tile's controls
    run["PgDown"].trigger()  # next file in the folder (c1 is on the wall: skipped)
    assert os.path.basename(a.entry.path) == "c2.mp4"
    run["Shift+Space"].trigger()
    assert c.all_paused()


def test_master_volume_scales_every_tile(app, window, clips, media22):
    """Plan 2.5: effective volume = tile x master; mutes combine; solo audio."""
    c = window.canvas
    m = c.master
    window.load([media22 / "sound.mp4", clips / "c0.mp4", clips / "c1.mp4"])
    pump(app, 1.5)
    a, b, d = c.tiles
    for t in (a, b, d):
        t.set_muted(False)
    a.set_volume(0.5)
    m.set_volume(0.6)
    assert abs(a.player.volume - 30) < 0.01 and abs(b.player.volume - 60) < 0.01
    assert a.entry.volume == 0.5 and window.cfg.master_volume == 0.6  # own level kept
    b.set_volume(0.25)  # a tile change affects that tile only
    assert abs(b.player.volume - 15) < 0.01 and abs(d.player.volume - 60) < 0.01
    # Mutes combine: the master silences all; unmuting it keeps a tile's own mute.
    d.set_muted(True)
    m.set_muted(True)
    assert all(t.player.mute for t in (a, b, d)) and not a.entry.muted
    assert window.cfg.master_muted
    m.set_muted(False)
    assert not a.player.mute and not b.player.mute and d.player.mute
    # Ctrl+Shift+M: only the current tile is heard, even with the master muted.
    m.set_muted(True)
    c.hovered = b
    run = {act.shortcut().toString(): act for act in window.actions()
           if not act.shortcut().isEmpty()}
    run["Ctrl+Shift+M"].trigger()
    assert [t.audible for t in (a, b, d)] == [False, True, False] and not m.muted
    # Solo audio: only the tile under the mouse is heard, and it follows the mouse.
    for t in (a, b, d):
        t.set_muted(False)
    c.set_solo_audio(True)
    assert [t.player.mute for t in (a, b, d)] == [True, False, True]
    _mouse(c, "move", c._rect_of(d).center())
    assert [t.audible for t in (a, b, d)] == [False, False, True]
    c.set_solo_audio(False)
    assert all(t.audible for t in (a, b, d))


def test_footer_master_controls(app, window, clips):
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication
    f = window.footer
    m = window.canvas.master
    window.load([clips / "c0.mp4"])
    pump(app, 1.0)
    assert f.isVisible() and f.geometry().top() >= window.canvas.geometry().bottom()

    def send(kind, point, buttons):
        point = QPointF(point)
        QApplication.sendEvent(f, QMouseEvent(kind, point, f.mapToGlobal(point), Qt.LeftButton,
                                              buttons, Qt.NoModifier))

    # The volume button opens the vertical slider above it (no real popup here:
    # the slider is tested on its own widget, never shown).
    from mosaicplayer.footer import VolumePopup
    assert "%" in f.tip("volume")
    pop = VolumePopup(m)

    def pop_send(kind, point, buttons):
        point = QPointF(point)
        QApplication.sendEvent(pop, QMouseEvent(kind, point, point, Qt.LeftButton, buttons,
                                                Qt.NoModifier))
    mute = pop.mute_rect().center()
    pop_send(QEvent.MouseButtonPress, mute, Qt.LeftButton)
    assert m.muted and f.level_text().endswith("(muted)")
    track = pop.track_rect()
    pop_send(QEvent.MouseButtonPress, track.center(), Qt.LeftButton)  # dragging unmutes
    assert not m.muted and abs(m.volume - 0.5) < 0.02
    pop_send(QEvent.MouseMove, QPointF(track.center().x(), track.top() - 50), Qt.LeftButton)
    pop_send(QEvent.MouseButtonRelease, QPointF(track.center().x(), track.top() - 50), Qt.NoButton)
    assert m.volume == 1.0 and f.level_text() == "100%"
    pop.deleteLater()
    assert abs(window.canvas.tiles[0].player.volume - 100 * window.canvas.tiles[0].entry.volume) < 0.01


def _native(window):
    """(outer rect, style) of the window, from Windows itself."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32")
    hwnd, r = wintypes.HWND(int(window.winId())), wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    return (r.left, r.top, r.right, r.bottom), user32.GetWindowLongW(hwnd, -16)


def _monitor(window):
    g, scale = window.screen().geometry(), window.screen().devicePixelRatio()
    left, top = g.left(), g.top()  # Qt keeps a screen's origin in physical pixels
    return (left, top, left + round(g.width() * scale), top + round(g.height() * scale))


@pytest.mark.skipif(sys.platform != "win32", reason="checks Windows' own window rectangles")
def test_every_window_transition_is_exact(app, window):
    from mosaicplayer.winmode import FULLSCREEN, MAXIMIZED, NORMAL
    window.setGeometry(200, 150, 900, 600)
    pump(app, 0.5)
    start = _native(window)[0]

    def go(mode):
        window.set_mode(mode)
        pump(app, 0.5)
        rect, style = _native(window)
        assert window.mode == mode == window.footer.mode
        if mode == NORMAL:
            assert rect == start  # the exact previous size and position
            assert style & 0x00C00000 == 0x00C00000 and style & 0x00040000  # title bar, edges
        elif mode == FULLSCREEN:
            assert rect == _monitor(window)  # all of it, taskbar included
            assert not window.menuBar().isVisible()
            assert window.footer.isVisible()
        else:
            assert style & 0x01000000  # Windows' own maximize
        assert window.maximize_action.isChecked() == (mode == MAXIMIZED)
        assert window.fullscreen_action.isChecked() == (mode == FULLSCREEN)

    # Each of the six transitions, both ways.
    for mode in (MAXIMIZED, NORMAL, FULLSCREEN, NORMAL, MAXIMIZED, FULLSCREEN, MAXIMIZED, NORMAL):
        go(mode)
    assert window.menuBar().isVisible()


@pytest.mark.skipif(sys.platform != "win32", reason="checks Windows' own topmost style")
@pytest.mark.parametrize("mode", ["normal", "maximized", "fullscreen"])
def test_always_on_top_keeps_the_mode(app, window, mode):
    from mosaicplayer import winmode
    window.setGeometry(200, 150, 900, 600)
    pump(app, 0.4)
    start = _native(window)[0]
    window.set_mode(mode)
    pump(app, 0.5)
    before = _native(window)
    window.set_stay_on_top(True)
    pump(app, 0.4)
    assert winmode.is_topmost(int(window.winId()))
    assert _native(window) == before and window.mode == mode
    window.set_mode("normal")
    pump(app, 0.5)
    assert _native(window)[0] == start and winmode.is_topmost(int(window.winId()))
    window.set_mode("fullscreen")
    pump(app, 0.5)
    assert winmode.is_topmost(int(window.winId()))  # carried through a mode change
    window.set_stay_on_top(False)
    pump(app, 0.4)
    assert not winmode.is_topmost(int(window.winId())) and window.mode == "fullscreen"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows sends F10 as a system key")
@pytest.mark.parametrize("menubar", [True, False])
def test_native_f10_maximizes_instead_of_opening_the_menu(app, window, menubar):
    import ctypes
    from ctypes import wintypes
    window.cfg.show_menubar = menubar
    window._apply_window_config()
    window.activateWindow()
    pump(app, 0.3)
    if app.activeWindow() is not window:
        pytest.skip("the window manager did not give the test window keyboard focus")
    post = ctypes.WinDLL("user32").PostMessageW
    post.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]

    def f10():
        post(int(window.winId()), 0x104, 0x79, 0x00440001)  # WM_SYSKEYDOWN, VK_F10
        post(int(window.winId()), 0x105, 0x79, 0xC0440001)  # WM_SYSKEYUP
        pump(app, 0.5)

    f10()
    assert window.mode == "maximized" and window.menuBar().activeAction() is None
    window.activateWindow()
    f10()
    assert window.mode == "normal"


def test_footer_window_buttons(app, window):
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication
    f = window.footer

    def click(name):
        point = f.controls()[name].center()
        QApplication.sendEvent(f, QMouseEvent(QEvent.MouseButtonPress, point, f.mapToGlobal(point),
                                              Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
        pump(app, 0.5)
        return window.mode

    assert "maximize" not in f.controls()  # F10 and the menu still maximize
    assert click("fullscreen") == "fullscreen" and "Leave" in f.tip("fullscreen")
    assert click("fullscreen") == "normal"  # the active one: back to the previous state
    window.resize(1, window.height())  # as narrow as the window gets
    pump(app, 0.3)
    k = f.controls()
    assert k["volume"].right() < k["clear"].left() and k["library"].right() < k["mode"].left()


@pytest.mark.parametrize("mode, minimized", [
    ("normal", False), ("maximized", False), ("fullscreen", False),
    ("maximized+fullscreen", False),
    ("normal", True), ("maximized", True), ("fullscreen", True),
])
def test_window_state_survives_restarts(app, monkeypatch, mode, minimized):
    from mosaicplayer.config import Config
    from mosaicplayer.window import MainWindow
    settings_file.write_section("window", {})

    def start(**kw):
        cfg = Config()
        monkeypatch.setattr(cfg, "save", lambda: None)
        win = MainWindow(cfg)
        win.show_at_start(**kw)
        pump(app, 0.5)
        return win

    def stop(win):
        win.close()
        pump(app, 0.3)

    win = start()
    win.setGeometry(240, 170, 880, 560)
    pump(app, 0.4)
    size = win.geometry()
    for part in mode.split("+"):
        win.set_mode(part)
        pump(app, 0.4)
    last = win.mode
    if minimized:
        win.showMinimized()
        pump(app, 0.4)
    stop(win)
    for _ in range(2):  # and again, without touching it
        win = start()
        assert win.mode == last and not win.isMinimized()
        stop(win)
    win = start()
    if last == "fullscreen":
        win.toggle_fullscreen()
        pump(app, 0.5)
        assert win.mode == ("maximized" if "maximized" in mode else "normal")
    win.set_mode("normal")
    pump(app, 0.5)
    assert win.geometry() == size
    stop(win)
    # Full screen asked for at start (setting, --fullscreen) is not remembered by itself.
    win = start(fullscreen=True)
    assert win.mode == "fullscreen"
    stop(win)
    win = start()
    assert win.mode == "normal" and win.geometry() == size
    stop(win)


# --- Phase 2.7: library sidebar ---------------------------------------------------------------


def _library(app, window, folder, timeout=10.0):
    """Show ``folder`` in the library and wait until it is listed."""
    s = window.sidebar
    s.add_root(str(folder))
    s.show_location(str(folder))
    inside = os.path.normcase(os.path.normpath(str(folder))) + os.sep
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        pump(app, 0.05)
        paths = s.shown_paths()
        if paths and all(os.path.normcase(p).startswith(inside) for p in paths):
            break  # this folder's files, not the previous folder's
    return s


def _wait(app, condition, timeout=5.0):
    end = time.monotonic() + timeout
    while not condition() and time.monotonic() < end:
        pump(app, 0.05)
    return condition()


def test_library_toggle_gives_the_width_back(app, window):
    s, c = window.sidebar, window.canvas
    window.resize(1200, 700)
    pump(app, 0.3)
    assert s.isVisible() and window.footer.library_open
    open_width = s.width()
    assert c.width() < window.width() - open_width + 10
    window.library_action.trigger()  # Ctrl+B
    pump(app, 0.3)
    assert not s.isVisible() and not window.cfg.library_open
    assert c.width() == window.width()  # no gap left behind
    assert not window.footer.library_open and not window.library_action.isChecked()
    # The footer button opens it again at the same width.
    point = window.footer.controls()["library"].center()
    _mouse(window.footer, "press", point, Qt.LeftButton, Qt.LeftButton)
    _mouse(window.footer, "release", point, Qt.NoButton, Qt.LeftButton)
    pump(app, 0.3)
    assert s.isVisible() and abs(s.width() - open_width) <= 3
    assert window.cfg.library_open and window.library_action.isChecked()


def test_library_views_and_settings_persist(app, window, media):
    s = _library(app, window, media)
    window.set_library_open(False)
    for view, key in (("list", "Ctrl+Shift+L"), ("grid", "Ctrl+Shift+G")):
        action = next(a for a in window.findChildren(type(window.library_action))
                      if key in [k.toString() for k in a.shortcuts()])
        action.trigger()
        pump(app, 0.1)
        assert s.isVisible()  # the view keys open the library
        assert window.cfg.library_view == view
        assert s.stack.currentWidget() is (s.table if view == "list" else s.grid)
    s.set_sort("size", True)
    s.set_kind("video")
    s.set_thumb_size(160)
    s._show_column("created", True)
    # Saved and read back (the settings file of this test run).
    from mosaicplayer.config import Config
    saved = Config(**{f: getattr(window.cfg, f) for f in (
        "library_view", "library_sort", "library_sort_desc", "library_kind", "library_thumb",
        "library_hidden_columns", "library_roots", "library_folder", "library_open",
        "library_width")})
    saved.library_column_widths = [120, 60]
    saved.save()
    back = Config.load()
    for name in ("library_view", "library_sort", "library_sort_desc", "library_kind",
                 "library_thumb", "library_hidden_columns", "library_roots", "library_folder",
                 "library_open", "library_width"):
        assert getattr(back, name) == getattr(saved, name), name
    assert [int(w) for w in back.library_column_widths] == [120, 60]


def test_library_adds_by_double_click_enter_and_drag(app, window, media):
    from PySide6.QtTest import QTest
    s, c = _library(app, window, media), window.canvas
    assert [os.path.basename(p) for p in s.shown_paths()] == \
        ["anim.gif", "clip 2.mp4", "clip 10.mp4", "still.jpg"]  # natural name order
    # Double-click a thumbnail (the "sub" folder shows first, like a directory).
    assert s.model.rows[0].name == "sub" and s.model.rows[0].kind == "folder"
    index = s.model.index(s.model.row_of_path(str(media / "clip 2.mp4")), 0)
    s.grid.scrollTo(index)
    point = s.grid.visualRect(index).center()
    vp = s.grid.viewport()
    for kind, buttons in (("press", Qt.LeftButton), ("release", Qt.NoButton),
                          ("press", Qt.LeftButton), ("double", Qt.LeftButton),
                          ("release", Qt.NoButton)):
        _mouse(vp, kind, point, buttons, Qt.LeftButton)
    pump(app, 0.5)
    assert _names(c) == ["clip 2.mp4"]
    assert _wait(app, lambda: os.path.normcase(os.path.abspath(str(media / "clip 2.mp4")))
                 in s.on_wall)
    # Enter on the selection (Shift+click: a range).
    s.select_paths([str(media / "clip 10.mp4"), str(media / "still.jpg")])
    QTest.keyClick(s.grid, Qt.Key_Return)
    pump(app, 0.5)
    assert _names(c) == ["clip 2.mp4", "clip 10.mp4", "still.jpg"]
    # Drag: what the library puts on the drag, dropped on the wall.
    mime = s.model.mimeData([s.model.index(s.model.row_of_path(str(media / "anim.gif")), 0)])
    assert [u.toLocalFile() for u in mime.urls()] == [str(media / "anim.gif").replace("\\", "/")]
    _drop(window, [media / "anim.gif"], at=QPointF(window.sidebar.width() / 2, 200))
    pump(app, 0.3)
    assert len(c.tiles) == 3  # dropped back on the library: nothing happens
    _drop(window, [media / "anim.gif"])
    pump(app, 0.3)
    assert _names(c)[-1] == "anim.gif"


def test_library_updates_live(app, window, tmp_path, clips):
    folder = tmp_path / "live"
    folder.mkdir()
    shutil.copy(clips / "c0.mp4", folder / "first.mp4")
    s = _library(app, window, folder)
    assert len(s.model.rows) == 1
    start = time.monotonic()
    shutil.copy(clips / "c1.mp4", folder / "second.mp4")
    assert _wait(app, lambda: len(s.model.rows) == 2, 2.5), "new file not listed"
    added = time.monotonic() - start
    start = time.monotonic()
    os.replace(folder / "first.mp4", folder / "renamed.mp4")
    assert _wait(app, lambda: sorted(os.path.basename(p) for p in s.shown_paths())
                 == ["renamed.mp4", "second.mp4"], 2.5), "rename not shown"
    os.remove(folder / "second.mp4")
    assert _wait(app, lambda: len(s.model.rows) == 1, 2.5), "deleted file still listed"
    print(f"live update: added after {added:.2f} s, renamed and deleted after "
          f"{time.monotonic() - start:.2f} s")


def test_library_big_folder_keeps_the_ui_responsive(app, window, tmp_path, clips, media):
    folder = tmp_path / "big"
    folder.mkdir()
    data = (clips / "c0.mp4").read_bytes()
    for n in range(5000):
        (folder / f"clip {n}.mp4").write_bytes(data)
    window.resize(1200, 800)
    _library(app, window, media)
    pump(app, 0.5)
    # The library's own work on the UI thread: re-sorting and painting cells.
    model, delegate = window.sidebar.model, window.sidebar.delegate
    spent = {"apply": [], "paint": []}

    def timed(obj, name, key):
        original = getattr(obj, name)

        def run(*args):
            start = time.monotonic()
            try:
                return original(*args)
            finally:
                spent[key].append(time.monotonic() - start)
        setattr(obj, name, run)

    timed(model, "apply", "apply")
    timed(delegate, "paint", "paint")
    gaps, last, phase, where = [], [time.monotonic()], ["listing"], []

    def tick():
        now = time.monotonic()
        gaps.append(now - last[0])
        where.append(phase[0])
        last[0] = now

    from PySide6.QtCore import QTimer
    timer = QTimer(interval=10)
    timer.timeout.connect(tick)
    timer.start()
    s = _library(app, window, folder, timeout=20)
    assert len(s.model.rows) == 5000
    names = [os.path.basename(p) for p in s.shown_paths()[:3]]
    assert names == ["clip 0.mp4", "clip 1.mp4", "clip 2.mp4"]
    for view in ("grid", "list", "grid"):
        phase[0] = view
        s.set_view(view)
        bar = s._view().verticalScrollBar()
        for step in range(0, 21):
            bar.setValue(bar.maximum() * step // 20)
            pump(app, 0.05)
    phase[0] = "sort"
    s.set_sort("size", True)
    pump(app, 0.2)
    s.set_sort("name", False)
    pump(app, 0.5)
    timer.stop()
    worst = max(gaps)
    print(f"5000 files: longest UI pause {worst * 1000:.0f} ms ({where[gaps.index(worst)]}), "
          f"longest re-sort {max(spent['apply']) * 1000:.0f} ms, longest cell paint "
          f"{max(spent['paint']) * 1000:.0f} ms, thumbnails made {s.service.made}")
    assert max(spent["apply"]) < 0.15 and max(spent["paint"]) < 0.05
    # On desktop 2, Qt's own paint-and-present of this OpenGL window sometimes
    # takes ~1 s whatever is painted (PROGRESS.md, 2.7, open item): catch a real
    # freeze, not that.
    assert worst < 2.0
    assert s.service.made < 400  # only what was on screen, not the whole folder


def test_play_folder_in_a_tile(app, window, media):
    s, c = _library(app, window, media), window.canvas
    s.set_kind("video")
    pump(app, 0.2)
    queue = s.shown_paths()
    assert [os.path.basename(p) for p in queue] == ["clip 2.mp4", "clip 10.mp4"]
    s.play_button.click()
    pump(app, 0.5)
    assert len(c.tiles) == 1
    tile = c.tiles[0]
    assert tile.entry.queue == queue and tile.end_action == "next"
    c._on_reached_end(tile)  # the clip ended: the next in the queue
    pump(app, 0.3)
    assert os.path.basename(tile.entry.path) == "clip 10.mp4"
    c._on_reached_end(tile)  # and round again
    pump(app, 0.3)
    assert os.path.basename(tile.entry.path) == "clip 2.mp4"
    c.step_file(tile, -1)  # PageUp, in the queue's order
    pump(app, 0.3)
    assert os.path.basename(tile.entry.path) == "clip 10.mp4"
    # A file put in that tile by hand ends the queue.
    from mosaicplayer.playlist import Entry
    window._replace(tile, Entry(str(media / "still.jpg")), quiet=True)
    assert tile.entry.queue == []
    s.set_kind("all")


def test_last_session_comes_back(app, monkeypatch, clips, tmp_path):
    """Plan 2.8: quit and start again: the same files, per-tile volume and the
    layout come back; a file deleted in between shows as an error tile."""
    import shutil as sh

    from mosaicplayer.config import Config
    from mosaicplayer.window import MainWindow
    files = []
    for i in range(3):
        files.append(tmp_path / f"s{i}.mp4")
        sh.copy(clips / f"c{i}.mp4", files[-1])

    def start(restore=True):
        cfg = Config()
        monkeypatch.setattr(cfg, "save", lambda: None)
        win = MainWindow(cfg)
        win.resize(900, 600)
        win.show()
        count = win.restore_session(restore=restore)
        pump(app, 0.3)
        return win, count

    def stop(win):
        win.close()
        pump(app, 0.3)
        win.deleteLater()
        pump(app, 0.2)

    settings_file.write_section("session", {})
    win, count = start()
    assert count == 0
    win.load([str(f) for f in files])
    assert _wait(app, lambda: all(t.aspect_known for t in win.canvas.tiles))
    first = win.canvas.tiles[0]
    first.set_muted(False)
    first.set_volume(0.4)
    win.set_gap(9)
    # Saved a moment after the wall changes, not only on closing (a crash loses little).
    assert _wait(app, lambda: len(settings_file.section("session").get("tiles", [])) == 3)
    stop(win)

    win, count = start()
    c = win.canvas
    assert count == 3 and [t.entry.path for t in c.tiles] == [str(f) for f in files]
    assert (c.tiles[0].entry.muted, c.tiles[0].entry.volume) == (False, 0.4)
    assert win.cfg.gap == 9
    assert _wait(app, lambda: all(t.aspect_known for t in c.tiles))
    assert all(t.error is None for t in c.tiles)
    stop(win)

    files[1].unlink()
    win, count = start()
    c = win.canvas
    assert count == 3
    gone = c.tiles[1]
    assert gone.error == "file not found" and gone.entry.path == str(files[1])
    assert _wait(app, lambda: c.tiles[0].aspect_known and c.tiles[2].aspect_known)
    assert c.tiles[0].error is None and c.tiles[2].error is None
    c.remove_tile(gone)  # closed like any tile
    pump(app, 0.2)
    stop(win)

    win, count = start()
    assert [t.entry.path for t in win.canvas.tiles] == [str(files[0]), str(files[2])]
    stop(win)

    win, count = start(restore=False)  # the setting off (or files given at start)
    assert count == 0 and not win.canvas.tiles
    stop(win)
    assert settings_file.section("session").get("tiles") == []


# --- Phase 2.9: zoom, pan and scrub ------------------------------------------------------------


def _wheel(c, point, dy=0, dx=0, mods=Qt.NoModifier):
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtWidgets import QApplication
    point = QPointF(point)
    QApplication.sendEvent(c, QWheelEvent(point, c.mapToGlobal(point), QPoint(0, 0),
                                          QPoint(dx, dy), Qt.NoButton, mods,
                                          Qt.NoScrollPhase, False))


def _drag(app, c, start, end, button=Qt.LeftButton, steps=6, release=True):
    start, end = QPointF(start), QPointF(end)
    _mouse(c, "move", start)
    _mouse(c, "press", start, button, button)
    for i in range(1, steps + 1):
        p = start + (end - start) * (i / steps)
        _mouse(c, "move", p, button)
        pump(app, 0.03)
    if release:
        _mouse(c, "release", end, Qt.NoButton, button)
    pump(app, 0.2)


@pytest.fixture
def zoom_wall(app, window, media22, clips):
    """A video, a GIF and an image, laid out (big enough for every control)."""
    window.resize(1500, 700)
    window.load([clips / "c0.mp4", media22 / "a 3.gif", media22 / "a 1.jpg"])
    c = window.canvas
    assert _wait(app, lambda: len(c._layout_tiles) == 3 and all(t.aspect_known for t in c.tiles))
    pump(app, 0.5)
    kinds = {t.entry.kind: t for t in c.tiles}
    return c, kinds["video"], kinds["gif"], kinds["image"]


def test_ctrl_wheel_zooms_the_tile_under_the_mouse_toward_the_cursor(app, window, zoom_wall):
    from mosaicplayer import zoom as Z
    c, video, gif, image = zoom_wall
    ctrl = Qt.ControlModifier
    vr = c.video_rect(video)
    _wheel(c, vr.center(), dy=120)  # the plain wheel zooms too
    assert video.zoom == pytest.approx(Z.WHEEL_STEP)
    video.reset_zoom()
    for tile in (video, gif, image):
        vr = c.video_rect(tile)
        point = QPointF(vr.left() + vr.width() * 0.3, vr.top() + vr.height() * 0.6)
        _mouse(c, "move", point)
        _wheel(c, point, dy=120, mods=ctrl)
        assert tile.zoom == pytest.approx(Z.WHEEL_STEP), tile.entry.kind
        for _ in range(8):  # a touchpad: small steps, smooth
            _wheel(c, point, dy=15, mods=ctrl)
        assert tile.zoom == pytest.approx(2 * Z.WHEEL_STEP)
        # the picture point under the cursor stays there (pure-math check of the state)
        s = 2 ** tile.zoom
        u = (0.3 - 0.5) / s + 0.5 - tile.pan_x
        assert u == pytest.approx(0.3)
        others = [t for t in c.tiles if t is not tile]
        assert all(not t.zoomed for t in others)  # zooming A never zooms B
        assert c._badge_live()
        pump(app, 0.3)
        assert "zoom" in c._bars_for(tile).controls  # the reset button shows while zoomed
        tile.player.pause = True
        tile.seek_to(0.5)
        pump(app, 0.3)
        assert tile.zoomed  # pausing and seeking keep the zoom
        for _ in range(4):
            _wheel(c, point, dy=-120, mods=ctrl)
        assert (tile.zoom, tile.pan_x, tile.pan_y) == (0, 0, 0)  # never below fit
        assert "zoom" not in (c._bars_for(tile) or hoverbar_controls_none()).controls


def test_alt_wheel_makes_the_tile_bigger_and_the_wheel_zooms_in_place(app, window, clips):
    c = window.canvas
    _hide_library(app, window)
    window.resize(1200, 760)
    assert window.cfg.layout_mode == "grid"  # the default layout
    window.load([str(clips / f"c{i}.mp4") for i in (0, 2, 3, 5)])
    assert _wait(app, lambda: len(c._layout_tiles) == 4 and all(t.aspect_known for t in c.tiles))
    pump(app, 0.5)
    tile = c.tiles[1]
    before = c._rect_of(tile)
    area = before.width() * before.height()
    point = before.center()
    _mouse(c, "move", point)
    # The plain wheel zooms the video under the mouse; the wall doesn't move.
    rects = [c._rect_of(t) for t in c.tiles]
    _wheel(c, point, dy=120)
    pump(app, 0.3)
    assert tile.zoomed and tile.entry.size_weight == 1.0
    assert [c._rect_of(t) for t in c.tiles] == rects
    assert not any(t.zoomed for t in c.tiles if t is not tile)
    tile.reset_zoom()
    alt = Qt.AltModifier
    _wheel(c, point, dy=120, mods=alt)
    assert tile.entry.size_weight == 1.41 and not tile.zoomed  # no magnifying inside the frame
    _wheel(c, c._rect_of(tile).center(), dy=120, mods=alt)
    assert tile.entry.size_weight == 2.0
    assert _wait(app, lambda: c._rect_of(tile) is not None and
                 c._rect_of(tile).width() * c._rect_of(tile).height() > area * 1.3)
    vr, r = c.video_rect(tile), c._rect_of(tile)
    assert vr.width() <= r.width() + 1 and vr.height() <= r.height() + 1  # whole picture
    others = [t for t in c.tiles if t is not tile]
    assert all(c._rect_of(t) is not None for t in others)  # the rest still on the wall
    for _ in range(2):
        _wheel(c, c._rect_of(tile).center(), dy=-120, mods=alt)
    assert tile.entry.size_weight == 1.0


def hoverbar_controls_none():
    class _B:
        controls = {}
    return _B()


def test_wheel_on_the_controls_does_not_zoom(app, window, zoom_wall):
    c, video, _, _ = zoom_wall
    bars = _hover(app, c, video)
    volume = bars.controls["mute"].center()
    _mouse(c, "move", volume)
    pump(app, 0.2)
    before = video.entry.volume
    _wheel(c, volume, dy=-120)
    assert not video.zoomed and video.entry.volume == pytest.approx(before - 0.05)
    seek = bars.controls["seek"].center()
    _mouse(c, "move", seek)
    _wheel(c, seek, dy=120)
    assert not video.zoomed
    grip = bars.controls["grip"].center()
    _mouse(c, "move", grip)
    _wheel(c, grip, dy=120)
    assert not video.zoomed and video.entry.size_weight == 1.0


def test_middle_drag_pans_only_when_zoomed(app, window, zoom_wall):
    from mosaicplayer import zoom as Z
    c, video, gif, image = zoom_wall
    for tile in (video, gif, image):
        center = c._rect_of(tile).center()
        _drag(app, c, center, center + QPointF(60, 30), Qt.MiddleButton)
        assert (tile.pan_x, tile.pan_y) == (0, 0)  # at fit: nothing
        assert tile.entry.muted  # middle-click no longer mutes (it is for panning)
        c.hovered = tile
        tile.zoom_to(1.0)  # 200 %
        vr = c.video_rect(tile)
        _drag(app, c, center, center + QPointF(-40, 20), Qt.MiddleButton)
        assert tile.pan_x * 2 * vr.width() == pytest.approx(-40, abs=1)  # follows the cursor
        assert tile.pan_y * 2 * vr.height() == pytest.approx(20, abs=1)
        _drag(app, c, center, center + QPointF(-4000, 4000), Qt.MiddleButton)
        assert (tile.pan_x, tile.pan_y) == (-Z.pan_limit(1.0), Z.pan_limit(1.0))  # clamped
        assert c.cursor().shape() != Qt.ClosedHandCursor  # the grab cursor ends with the drag
        c.reset_zoom(tile)


def test_left_drag_scrubs_videos_and_a_click_pauses(app, window, zoom_wall):
    c, video, gif, image = zoom_wall
    video.player.pause = True
    video.seek_to(1.0, exact=True)
    assert _wait(app, lambda: abs((video.player.time_pos or 0) - 1.0) < 0.1)
    r = c._rect_of(video)
    center = r.center()
    # drag left = forward (natural direction); 2/3 of the tile = the whole 2 s clip
    _drag(app, c, center, center - QPointF(r.width() / 6, 0), release=False)
    assert c._scrub is not None and c._scrub["target"] == pytest.approx(1.5, abs=0.05)
    assert not c._bars_shown()  # the controls get out of the way
    line, chip, text = c.scrub_marks()  # time on the bottom edge, not over the middle
    assert not chip.contains(center) and chip.bottom() <= line.top() and "/" in text
    assert line.bottom() <= r.bottom() + 0.5
    _mouse(c, "release", center - QPointF(r.width() / 6, 0), Qt.NoButton, Qt.LeftButton)
    assert _wait(app, lambda: abs((video.player.time_pos or 0) - 1.5) < 0.1)
    assert video.paused  # play state unchanged
    _drag(app, c, center, center + QPointF(r.width() / 6, 0))  # right = back
    assert _wait(app, lambda: abs((video.player.time_pos or 0) - 1.0) < 0.1)
    assert video.paused and c._scrub is None
    # a click without moving (under 4 px) toggles play/pause
    _drag(app, c, center, center + QPointF(2, 1), steps=1)
    assert not video.paused
    # GIFs and images: a left-drag does nothing (no seek, no pause, no swap)
    order = list(c.tiles)
    for tile in (gif, image):
        was = tile.paused
        rc = c._rect_of(tile).center()
        _drag(app, c, rc, rc - QPointF(80, 0))
        assert tile.paused == was and c._scrub is None and c.tiles == order
    # a sideways touchpad swipe scrubs too
    video.player.pause = True
    pump(app, 0.2)
    start = video.player.time_pos or 0
    for _ in range(4):
        _wheel(c, center, dx=-60)
    assert c._scrub is not None and c._scrub["target"] > start
    assert _wait(app, lambda: c._scrub is None)  # ends shortly after the swipe
    assert not video.zoomed


def test_alt_drag_still_swaps_tiles(app, window, zoom_wall):
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication
    c, video, gif, _ = zoom_wall
    a, b = c._rect_of(video).center(), c._rect_of(gif).center()
    order = list(c.tiles)
    for kind, point, button, buttons in (
            (QEvent.MouseButtonPress, a, Qt.LeftButton, Qt.LeftButton),
            (QEvent.MouseMove, (a + b) / 2, Qt.NoButton, Qt.LeftButton),
            (QEvent.MouseMove, b, Qt.NoButton, Qt.LeftButton),
            (QEvent.MouseButtonRelease, b, Qt.LeftButton, Qt.NoButton)):
        QApplication.sendEvent(c, QMouseEvent(kind, QPointF(point), c.mapToGlobal(QPointF(point)),
                                              button, buttons, Qt.AltModifier))
        pump(app, 0.05)
    i, j = order.index(video), order.index(gif)
    assert c.tiles[i] is gif and c.tiles[j] is video


def test_new_file_starts_at_fit_and_zoom_can_be_remembered(app, window, zoom_wall, clips):
    c, video, _, _ = zoom_wall
    video.zoom_to(1.0, 0.2, 0.2)
    c.step_file(video, 1)  # next file in the folder: starts at fit
    assert _wait(app, lambda: video.entry.path.endswith("c1.mp4"))
    assert not video.zoomed
    # "Remember zoom and pan for each file" (off by default)
    window.cfg.remember_zoom = True
    c.zoom_step(video, 1.0)
    remembered = (video.zoom, video.pan_x, video.pan_y)
    path = video.entry.path
    c.remove_tile(video)
    c._save_zoom_memory()
    window.load([path])
    assert _wait(app, lambda: any(t.entry.path == path and t.aspect_known for t in c.tiles))
    again = next(t for t in c.tiles if t.entry.path == path)
    assert _wait(app, lambda: again.zoomed)
    assert (again.zoom, again.pan_x, again.pan_y) == pytest.approx(remembered)
    window.cfg.remember_zoom = False


# --- Phase 2.10: remove, undo, select, delete ------------------------------------------------


def _click_mods(app, c, point, mods):
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication
    point = QPointF(point)
    for kind, button, buttons in ((QEvent.MouseButtonPress, Qt.LeftButton, Qt.LeftButton),
                                  (QEvent.MouseButtonRelease, Qt.LeftButton, Qt.NoButton)):
        QApplication.sendEvent(c, QMouseEvent(kind, point, c.mapToGlobal(point), button, buttons,
                                              mods))
    pump(app, 0.05)


@pytest.fixture
def six(app, window, clips):
    window.resize(1500, 800)
    window.load([clips])
    c = window.canvas
    assert _wait(app, lambda: len(c._layout_tiles) == 6 and all(t.aspect_known for t in c.tiles))
    pump(app, 0.3)
    return c


def test_x_and_delete_remove_and_ctrl_z_restores_state(app, window, six):
    c = six
    tile = c.tiles[2]
    path = tile.entry.path
    tile.set_muted(False)
    tile.set_volume(0.35)
    tile.zoom_to(1.0, 0.3, 0.3)
    tile.player.pause = True
    tile.seek_to(1.2, exact=True)
    assert _wait(app, lambda: abs((tile.player.time_pos or 0) - 1.2) < 0.05)
    zoom = (tile.zoom, tile.pan_x, tile.pan_y)
    _ring_pick(app, window, tile, "close")  # Close in the right-click ring
    assert path not in [t.entry.path for t in c.tiles] and len(c.tiles) == 5
    assert window._toast.isVisible() and "Removed" in window._toast.text()
    assert window._toast_action.isVisible() and window._toast_action.text() == "Undo"
    window._toast_action.click()  # the notice's Undo
    pump(app, 0.3)
    back = c.tiles[2]
    assert back.entry.path == path and len(c.tiles) == 6  # same place
    assert (back.entry.muted, back.entry.volume) == (False, 0.35)
    assert (back.zoom, back.pan_x, back.pan_y) == pytest.approx(zoom)
    assert _wait(app, lambda: back.player.time_pos is not None
                 and abs(back.player.time_pos - 1.2) < 0.1)
    assert back.paused
    window.redo()
    assert path not in [t.entry.path for t in c.tiles]
    window.undo()
    assert c.tiles[2].entry.path == path
    # Del (and Backspace) on the current tile
    c.hovered = c.tiles[0]
    first = c.tiles[0].entry.path
    window.remove_targets()
    assert first not in [t.entry.path for t in c.tiles]
    window.undo()
    assert c.tiles[0].entry.path == first
    keys = [s.toString() for a in window.edit_menu.actions() for s in a.shortcuts()]
    assert "Del" in keys and "Backspace" in keys and "Ctrl+Z" in keys and "Ctrl+Shift+Z" in keys


def test_multi_select_removes_as_one_step(app, window, six):
    c = six
    names = [t.entry.path for t in c.tiles]
    _click_mods(app, c, c._rect_of(c.tiles[1]).center(), Qt.ControlModifier)
    _click_mods(app, c, c._rect_of(c.tiles[3]).center(), Qt.ShiftModifier)  # 1..3
    assert c.selected == c.tiles[1:4]
    _click_mods(app, c, c._rect_of(c.tiles[2]).center(), Qt.ControlModifier)  # toggle off
    assert c.selected == [c.tiles[1], c.tiles[3]]
    assert not any(t.paused for t in c.tiles)  # selecting is not pausing
    pump(app, 0.1)
    assert set(c._selection_bar) == {"remove", "clear"}  # "2 selected: Remove, Clear selection"
    c.hovered = c.tiles[5]  # Del takes the selection, not the tile under the mouse
    window.remove_targets()
    assert [t.entry.path for t in c.tiles] == [names[i] for i in (0, 2, 4, 5)]
    window.undo()  # one step brings both back, in place
    assert [t.entry.path for t in c.tiles] == names
    window.select_all()
    assert c.selected == c.tiles
    window.escape()
    assert not c.selected
    window.select_all()
    _click(app, c, c._selection_bar["clear"].center())
    assert not c.selected
    window.select_all()
    pump(app, 0.1)
    _click(app, c, c._selection_bar["remove"].center())
    assert not c.tiles
    window.undo()
    assert [t.entry.path for t in c.tiles] == names


def test_clear_all_asks_above_three_and_undoes(app, window, six, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    c = six
    names = [t.entry.path for t in c.tiles]
    answers = []
    monkeypatch.setattr(QMessageBox, "exec", lambda self: answers.append(self.text())
                        or QMessageBox.Cancel)
    window.clear_all()
    assert answers and "6" in answers[0] and len(c.tiles) == 6  # cancelled
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.Yes)
    point = window.footer.controls()["clear"].center()  # the footer button
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication
    f = window.footer
    QApplication.sendEvent(f, QMouseEvent(QEvent.MouseButtonPress, point, f.mapToGlobal(point),
                                          Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
    pump(app, 0.2)
    assert not c.tiles and not window.footer.has_tiles
    window.undo()
    assert [t.entry.path for t in c.tiles] == names and window.footer.has_tiles


def test_twenty_removals_and_undos_free_their_players(app, window, six):
    import gc
    from PySide6.QtCore import QCoreApplication, QEvent
    from mosaicplayer.tile import Tile
    c = six
    names = [t.entry.path for t in c.tiles]
    for i in range(20):
        window.remove_tiles([c.tiles[i % len(c.tiles)]])
        if i % 4 == 3:
            for _ in range(4):
                window.undo()
        pump(app, 0.05)
    while window.history.can_undo() and window.history.undo_label().startswith("Removed"):
        window.undo()  # (not the step that added the six: adding is undoable too)
    # A just-opened tile's decoder check holds it for 1.5 s (also the previous test's).
    pump(app, 1.6)
    assert sorted(t.entry.path for t in c.tiles) == sorted(names)
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    gc.collect()
    live = [o for o in gc.get_objects() if isinstance(o, Tile)]
    assert len(live) <= 6  # closed players are gone
    assert len(c.findChildren(Tile)) == 6


def test_disk_delete_is_off_by_default_and_safe_when_on(app, window, six, tmp_path, monkeypatch):
    import shutil as sh
    from PySide6.QtWidgets import QMessageBox
    from mosaicplayer import trash
    c = six
    assert not window.cfg.allow_disk_delete
    assert not window.disk_delete_action.isVisible() and not window.disk_delete_action.isEnabled()
    calls = []
    monkeypatch.setattr(trash, "recycle", lambda p: calls.append(p))
    c.hovered = c.tiles[0]
    window.delete_targets_from_disk()  # Shift+Del: nothing while off
    assert not calls and len(c.tiles) == 6
    # On: a copy of a clip, so the real test clips stay
    victim = tmp_path / "victim.mp4"
    sh.copy(c.tiles[0].entry.path, victim)
    window.cfg.allow_disk_delete = True
    window._settings_changed()
    assert window.disk_delete_action.isEnabled()
    window.remove_tiles([c.tiles[5]])  # room for it
    window.load([str(victim)])
    assert _wait(app, lambda: any(t.entry.path == str(victim) for t in c.tiles))
    seen = []

    def answer(box, result):
        seen.append(box.informativeText())
        assert box.defaultButton() is box.button(QMessageBox.Cancel)
        return result

    monkeypatch.setattr(QMessageBox, "exec", lambda self: answer(self, QMessageBox.Cancel))
    window.delete_from_disk([str(victim)])
    assert not calls and any(t.entry.path == str(victim) for t in c.tiles)  # cancel: untouched
    assert "victim.mp4" in seen[0] and os.path.normpath(str(victim)) in seen[0]
    assert "Recycle Bin" in seen[0] and "Ctrl+Z puts it back" in seen[0]
    monkeypatch.setattr(QMessageBox, "exec", lambda self: answer(self, QMessageBox.Yes))
    window.delete_from_disk([str(victim)])
    assert calls == [str(victim)]
    assert not any(t.entry.path == str(victim) for t in c.tiles)  # its tile closed first
    # A file Windows refuses: the tile stays (comes back) and the reason shows
    calls.clear()
    monkeypatch.setattr(trash, "recycle", lambda p: "the file is in use by another program")
    window.load([str(victim)])
    pump(app, 0.5)
    window.delete_from_disk([str(victim)])
    assert any(t.entry.path == str(victim) for t in c.tiles)
    assert "in use by another program" in window._toast.text()
    # never a file the app didn't open
    other = tmp_path / "other.mp4"
    other.write_bytes(b"x")
    window.delete_from_disk([str(other)])
    assert "not shown in the app" in window._toast.text() and other.exists()
    window.cfg.allow_disk_delete = False
    window._settings_changed()


def test_undo_puts_deleted_files_back_from_the_recycle_bin(app, window, clips, tmp_path,
                                                          monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from mosaicplayer import trash
    c = window.canvas
    bin_, folder = tmp_path / "bin", tmp_path / "vids"
    bin_.mkdir()
    folder.mkdir()
    a, b = folder / "a.mp4", folder / "b.mp4"
    shutil.copy(clips / "c0.mp4", a)
    shutil.copy(clips / "c1.mp4", b)
    sent = []

    def recycle_kept(p):  # a stand-in Recycle Bin (putting back is the real trash.restore)
        n = len(sent)
        item, info = bin_ / f"$R{n}.mp4", bin_ / f"$I{n}.mp4"
        os.rename(p, item)  # (the file must be free by now)
        info.write_bytes(b"note")
        sent.append(os.path.basename(p))
        return trash.Recycled(os.path.abspath(p), str(item), str(info)), None

    monkeypatch.setattr(trash, "recycle_kept", recycle_kept)
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.Yes)
    window.cfg.allow_disk_delete = True
    window._settings_changed()
    shown = lambda: sorted(os.path.basename(t.entry.path) for t in c.tiles)  # noqa: E731
    try:
        window.load([str(a), str(b)])
        assert _wait(app, lambda: shown() == ["a.mp4", "b.mp4"])
        window.delete_from_disk([str(a), str(b)])
        assert _wait(app, lambda: sent == ["a.mp4", "b.mp4"])
        assert not c.tiles and not a.exists() and not b.exists()
        assert "Ctrl+Z puts it back" in window._toast.text()
        assert window.history.undo_label() == "Deleted 2 files"
        window.undo()  # both files back where they were, and their tiles
        assert a.exists() and b.exists() and not any(bin_.iterdir())
        assert shown() == ["a.mp4", "b.mp4"]
        assert _wait(app, lambda: "Put back 2 files" in window._toast.text())
        window.redo()  # to the Recycle Bin again
        assert _wait(app, lambda: len(sent) == 4)
        assert not c.tiles and not a.exists() and not b.exists()
        window.undo()
        assert a.exists() and b.exists() and shown() == ["a.mp4", "b.mp4"]
        # A file of that name came back meanwhile: it is never overwritten
        window.redo()
        assert _wait(app, lambda: len(sent) == 6)
        a.write_bytes(b"new")
        window.undo()
        assert a.read_bytes() == b"new" and b.exists() and shown() == ["b.mp4"]
        assert _wait(app, lambda: "Couldn't put back a.mp4" in window._toast.text())
        # One file: its name in the step
        window.delete_from_disk([str(b)])
        assert _wait(app, lambda: len(sent) == 7)
        assert window.history.undo_label() == "Deleted “b.mp4”"
    finally:
        window.cfg.allow_disk_delete = False
        window._settings_changed()


def test_library_dot_closes_the_tile(app, window, clips):
    s, c = window.sidebar, window.canvas
    window.set_library_open(True)
    s.set_view("list")
    _library(app, window, clips)
    path = next(p for p in s.shown_paths() if p.endswith("c1.mp4"))
    window.load([path])
    pump(app, 0.5)
    row = s.model.row_of_path(path)
    assert row >= 0
    index = s.model.index(row, 0)
    rect = s.table.visualRect(index)
    dot = s.name_delegate.dot_rect(rect).center().toPoint()
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication
    vp = s.table.viewport()
    QApplication.sendEvent(vp, QMouseEvent(QEvent.MouseButtonPress, QPointF(dot),
                                           vp.mapToGlobal(QPointF(dot)), Qt.LeftButton,
                                           Qt.LeftButton, Qt.NoModifier))
    pump(app, 0.2)
    assert not c.tiles
    window.undo()
    assert len(c.tiles) == 1


# --- Phase 2.11: send to folder ----------------------------------------------------

REPO_BUILD = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "build", "test-moves")


@pytest.fixture
def sendwall(app, window, clips, tmp_path):
    """Three copies of clips on the wall, a destination on the same drive and,
    when the repository is on another drive than the temp folder, one there."""
    from types import SimpleNamespace
    from mosaicplayer import destinations as D
    src = tmp_path / "src"
    src.mkdir()
    for i in range(3):
        shutil.copy(clips / f"c{i}.mp4", src / f"s{i}.mp4")
    out = tmp_path / "out"
    out.mkdir()
    window.destinations = [D.Destination("Keep", str(out), "#30d158")]
    os.makedirs(REPO_BUILD, exist_ok=True)
    other = None
    if os.stat(REPO_BUILD).st_dev != os.stat(tmp_path).st_dev:
        other = os.path.join(REPO_BUILD, tmp_path.name)
        shutil.rmtree(other, ignore_errors=True)  # pytest reuses these names between runs
        os.makedirs(other)
        window.destinations.append(D.Destination("Other drive", other, "#ff9f0a"))
    window._sync_send()
    window.resize(1500, 800)
    window.load([str(src)])
    c = window.canvas
    assert _wait(app, lambda: len(c._layout_tiles) == 3 and all(t.aspect_known for t in c.tiles))
    pump(app, 0.3)
    yield SimpleNamespace(c=c, src=src, out=out, other=other)
    if window._job is not None:
        window._job.cancel()
        window._job.wait(10)
    if other:
        shutil.rmtree(other, ignore_errors=True)
    settings_file.write_section("destinations", {})
    settings_file.write_section("recent_moves", {})


def _ring_pick(app, window, tile, key, mods=Qt.NoModifier):
    """Right-click ``tile`` (the radial menu) and choose ``key``."""
    c = window.canvas
    window.tile_ring(tile, c.mapToGlobal(c._rect_of(tile).center().toPoint()))
    ring = window.radial
    assert ring.isVisible()
    index = next(i for i, item in enumerate(ring.items) if item.key == key)
    ring.activate(index, mods)
    pump(app, 0.1)
    return ring


def _tile_for(c, name):
    return next((t for t in c.tiles if os.path.basename(t.entry.path) == name), None)


def _run(window, key):
    return next(a for a in window.actions() if key in [k.toString() for k in a.shortcuts()])


def test_a_file_task_shows_bottom_right_and_minimizes_into_the_footer(app, window):
    import time as _time
    window.resize(1400, 800)
    pump(app, 0.2)
    gate = {"go": False}

    def slow(report):
        for step in range(1, 5):
            while not gate["go"] and step == 3:
                _time.sleep(0.02)  # holds at half way until the test lets it go
            _time.sleep(0.15)  # (progress is reported at most every 0.1 s)
            report(step * 25, 100)
        return True  # (a str would be an error message)
    finished = []
    window._run_job([("clip.mp4", slow)], "Copying", finished.append)
    card, f = window.task_card, window.footer
    assert _wait(app, lambda: card.isVisible() and window.tasks[0].fraction >= 0.5)
    # Bottom right, just above the footer.
    g = card.geometry()
    assert window.width() - g.right() < 30 and g.left() > window.width() / 2
    assert 0 < f.mapTo(window, QPoint(0, 0)).y() - g.bottom() < 30
    assert card.title.text() == "Copying" and "clip.mp4" in card.name.text()
    assert "50%" in card.percent.text()
    # Minimize: into the footer's Tasks button (a ring), and its list.
    card.minimize_button.click()
    assert not card.isVisible() and 0 < f.tasks < 1 and "tasks" in f.controls()
    texts = [a.text() for a in window.tasks_menu().actions()]
    assert texts[0].startswith("Copying clip.mp4") and texts[1] == "Cancel"
    gate["go"] = True
    assert _wait(app, lambda: finished)
    assert window.footer.tasks == -1 and not card.isVisible()
    texts = [a.text() for a in window.tasks_menu().actions() if a.text()]
    assert texts == ["Copied 1 file", "Clear finished"]
    window.clear_finished_tasks()
    assert window.footer.tasks is None and "tasks" not in f.controls()
    window.set_tasks_minimized(False)


def test_a_copy_keeps_the_bookmarks_and_flip(app, window, sendwall):
    s, db = sendwall, window.library_db
    src = str(s.src / "s1.mp4")
    db.set_bookmarks(src, [1.25, 0.5])
    db.set_flip(src, True)
    window.send_paths([src], 0, True)  # Ctrl+Shift+1: copy to Keep
    target = str(s.out / "s1.mp4")
    assert _wait(app, lambda: window._job is None and os.path.exists(target))
    assert db.media_info(target) == (True, [0.5, 1.25])
    assert db.media_info(src) == (True, [0.5, 1.25])  # the original keeps its own
    assert db.tags_of(target) == []  # (tags stay the original's)


def test_notices_show_bottom_left_and_stay_in_the_bells_list(app, window, clips):
    from PySide6.QtWidgets import QPushButton, QToolButton
    window.resize(1400, 800)
    window.load([str(clips / "c0.mp4"), str(clips / "c1.mp4")])
    c = window.canvas
    assert _wait(app, lambda: len(c.tiles) == 2)
    f = window.footer
    window.clear_notices()
    window.toast("First notice")
    t = window._toast
    assert t.isVisible() and t.x() < 40  # bottom left
    assert 0 < f.mapTo(window, QPoint(0, 0)).y() - t.geometry().bottom() < 30
    assert window._toast_close.isVisible()
    window._toast_close.click()  # off the screen, still in the list
    assert not t.isVisible() and [n.text for n in window.notices] == ["First notice"]
    assert f.notices == 1 and "notices" in f.controls()
    window.remove_tiles([c.tiles[0]])  # "Closed …" with Undo
    assert len(window.notices) == 2 and window.notices[0].can_act()
    panel = window.notices_panel()
    undo = [b for b in panel.findChildren(QPushButton) if b.text() == "Undo"]
    assert len(undo) == 1
    undo[0].click()  # from the list: undone, and the notice goes
    assert _wait(app, lambda: len(c.tiles) == 2)
    texts = [n.text for n in window.notices]
    assert texts[0].startswith("Undone") and texts[1:] == ["First notice"]  # its own went
    # An Undo whose step isn't the last any more has no button in the list.
    window.remove_tiles([c.tiles[0]])
    stale = window.notices[0]
    window.remove_tiles([c.tiles[0]])
    assert not stale.can_act() and window.notices[0].can_act()
    panel = window.notices_panel()
    assert len([b for b in panel.findChildren(QPushButton) if b.text() == "Undo"]) == 1
    # Close one with its ✕; Clear all.
    n = len(window.notices)
    next(b for b in panel.findChildren(QToolButton) if b.toolTip() == "Close").click()
    assert len(window.notices) == n - 1 and f.notices == n - 1
    panel.clear_button.click()
    assert window.notices == [] and f.notices == 0


def test_chip_moves_a_playing_file_and_ctrl_z_puts_it_back(app, window, sendwall):
    s, c = sendwall, sendwall.c
    ring = _ring_pick(app, window, _tile_for(c, "s0.mp4"), "dest0")  # first destination
    assert [i.label for i in ring.items][:1] == ["Keep"] and not ring.isVisible()
    assert _wait(app, lambda: window._job is None and (s.out / "s0.mp4").exists())
    assert not (s.src / "s0.mp4").exists()
    assert _tile_for(c, "s0.mp4") is None and len(c.tiles) == 2  # default: the tile goes
    assert "Moved “s0.mp4” to Keep" in window._toast.text()
    assert window._toast_action.text() == "Undo"
    assert window.recent_moves[0].target == str(s.out / "s0.mp4")
    # The task is in the footer's Tasks list, finished; its card has gone.
    assert window.tasks[0].state == "done" and window.tasks[0].line() == "Moved 1 file"
    assert window.footer.tasks == -1 and not window.task_card.isVisible()
    window.undo()  # Ctrl+Z
    assert _wait(app, lambda: window._job is None and (s.src / "s0.mp4").exists())
    assert not (s.out / "s0.mp4").exists()
    assert _wait(app, lambda: _tile_for(c, "s0.mp4") is not None)
    assert len(c.tiles) == 3 and window.recent_moves[0].undone
    window.redo()
    assert _wait(app, lambda: window._job is None and (s.out / "s0.mp4").exists())
    assert _tile_for(c, "s0.mp4") is None
    from PySide6.QtWidgets import QMenu
    menu = QMenu(window)
    window._fill_send_menu(menu, lambda: [], True)
    texts = [a.text() for a in menu.actions()]
    assert texts[0] == "Keep\tCtrl+Shift+1" and "Manage destinations…" in texts


def test_keys_move_across_drives_and_copy_keep_the_tile_playing(app, window, sendwall):
    s, c = sendwall, sendwall.c
    window.cfg.after_move = "keep"
    c.hovered = tile = _tile_for(c, "s0.mp4")
    if s.other:  # Ctrl+2: the other drive (copy, verify, delete)
        _run(window, "Ctrl+2").trigger()
        target = os.path.join(s.other, "s0.mp4")
        assert _wait(app, lambda: window._job is None and os.path.exists(target), 15)
        assert not (s.src / "s0.mp4").exists()
        assert not [n for n in os.listdir(s.other) if n.endswith(".diva-partial")]
        moved = next(t for t in c.tiles if t.entry.path == target)  # kept, new path
        t0 = moved.player.time_pos or 0
        assert _wait(app, lambda: (moved.player.time_pos or 0) != t0 and not moved.error)
        c.hovered = tile = moved
    # Ctrl+Shift+1: copy; the original and its tile stay as they are
    before = tile.entry.path
    _run(window, "Ctrl+Shift+1").trigger()
    name = os.path.basename(before)
    assert _wait(app, lambda: window._job is None and (s.out / name).exists())
    assert os.path.exists(before) and tile in c.tiles and tile.entry.path == before
    assert "Copied" in window._toast.text()
    window.undo()  # the copy goes to the Recycle Bin
    assert _wait(app, lambda: window._job is None and not (s.out / name).exists())
    assert os.path.exists(before)
    # a key without a destination says so
    _run(window, "Ctrl+5").trigger()
    assert "There is no destination 5" in window._toast.text()


def test_name_collisions_and_failures_change_nothing(app, window, sendwall, monkeypatch):
    from mosaicplayer import fileops, sendto
    s, c = sendwall, sendwall.c
    (s.out / "s2.mp4").write_bytes(b"already here")
    answers = [(fileops.SKIP, False)]
    monkeypatch.setattr(sendto, "ask_collision", lambda *a, **k: answers.pop(0))
    window.send_paths([str(s.src / "s2.mp4")], 0, False)
    assert _wait(app, lambda: window._job is None and _tile_for(c, "s2.mp4") is not None)
    assert "Skipped 1" in window._toast.text() and (s.src / "s2.mp4").exists()
    assert (s.out / "s2.mp4").read_bytes() == b"already here"
    answers.append((fileops.KEEP_BOTH, False))
    window.send_paths([str(s.src / "s2.mp4")], 0, False)
    assert _wait(app, lambda: window._job is None and (s.out / "s2 (2).mp4").exists())
    assert (s.out / "s2.mp4").read_bytes() == b"already here"
    window.undo()
    assert _wait(app, lambda: window._job is None and (s.src / "s2.mp4").exists())
    # A failure (a locked file, a full disk): the file and its tile stay
    monkeypatch.setattr(fileops, "transfer", lambda *a, **k: (_ for _ in ()).throw(
        fileops.OperationError("the file is in use by another program")))
    window.send_paths([str(s.src / "s0.mp4")], 0, False)
    assert _wait(app, lambda: window._job is None and _tile_for(c, "s0.mp4") is not None)
    assert "in use by another program" in window._toast.text()
    assert (s.src / "s0.mp4").exists() and len(c.tiles) == 3
    # same folder: nothing happens
    from mosaicplayer import destinations as D
    window.destinations.append(D.Destination("Here", str(s.src)))
    window.send_paths([str(s.src / "s0.mp4")], len(window.destinations) - 1, False)
    assert "already in “Here”" in window._toast.text() and window._job is None


def test_recent_moves_and_the_destinations_dialog(app, window, sendwall, monkeypatch):
    from mosaicplayer import destinations as D, sendto
    s, c = sendwall, sendwall.c
    window.send_paths([str(s.src / "s0.mp4"), str(s.src / "s1.mp4")], 0, False)
    assert _wait(app, lambda: window._job is None and (s.out / "s1.mp4").exists())
    assert "Moved 2 files to Keep" in window._toast.text()

    def pick_first(dlg):
        assert dlg.list.count() == 2
        dlg.list.item(1).setSelected(True)  # the older one: s0
        dlg._undo()
        return dlg.result()

    monkeypatch.setattr(sendto.RecentMovesDialog, "exec", pick_first)
    window.show_recent_moves()
    assert _wait(app, lambda: window._job is None and (s.src / "s0.mp4").exists())
    assert (s.out / "s1.mp4").exists()
    assert _wait(app, lambda: _tile_for(c, "s0.mp4") is not None)
    # The manager: a missing folder is flagged; reorder; saved on OK
    dlg = sendto.DestinationsDialog(window.destinations + [
        D.Destination("Gone", str(s.out / "missing"))], window)
    assert "⚠ the folder is missing or offline" in dlg.list.item(dlg.list.count() - 1).text()
    dlg.list.setCurrentRow(dlg.list.count() - 1)
    dlg._move(-1)
    assert dlg.items[-2].label == "Gone"
    monkeypatch.setattr(sendto.DestinationsDialog, "exec", lambda self: 1)
    monkeypatch.setattr(sendto, "DestinationsDialog", lambda items, parent: dlg)
    window.manage_destinations()
    assert [d.label for d in D.load()][-2] == "Gone"
    assert _wait(app, lambda: len(c._layout_tiles) == len(c.tiles) == 2)
    wide = _tile_for(c, "s2.mp4")
    ring = _ring_pick(app, window, wide, "flip")  # (flip stays open; flip back)
    assert [i.label for i in ring.items if i.key.startswith("dest")] == \
        [d.label for d in dlg.items[:3]]
    ring.activate(next(i for i, it in enumerate(ring.items) if it.key == "flip"))
    ring.dismiss()
    window.cfg.send_chips = False
    window._settings_changed()
    window.tile_ring(wide, c.mapToGlobal(c._rect_of(wide).center().toPoint()))
    assert not any(i.key.startswith("dest") for i in window.radial.items)
    window.radial.dismiss()


# --- Phase 2.12: switching, autoplay, diagnostics ----------------------------------------

def test_autoplay_hears_only_the_first_new_tile(app, window, clips, media):
    c = window.canvas
    window.cfg.autoplay_audio = "first"
    window.load([str(clips / f"c{i}.mp4") for i in range(3)])
    assert _wait(app, lambda: len(c.tiles) == 3 and all(t.frames_drawn for t in c.tiles))
    assert [t.entry.muted for t in c.tiles] == [False, True, True]
    assert not any(t.paused for t in c.tiles)  # all play at once
    window.load([str(clips / "c3.mp4")])  # something is heard already: this one is muted
    assert _wait(app, lambda: len(c.tiles) == 4)
    assert c.tiles[3].entry.muted
    window.cfg.autoplay = False  # off: open paused on the first frame; images just show
    window.load([str(clips / "c4.mp4"), str(media / "still.jpg")])
    assert _wait(app, lambda: len(c.tiles) == 6 and all(t.frames_drawn for t in c.tiles))
    assert c.tiles[4].paused and c.tiles[4].frames_drawn >= 1
    for t in c.tiles:
        t.set_muted(True)  # quiet again before the next test


def test_switching_files_keeps_the_old_frame_and_reports_latency(app, window, clips, media):
    c = window.canvas
    window.load([str(clips / "c0.mp4")])
    assert _wait(app, lambda: c.tiles and c.tiles[0].frames_drawn > 0)
    tile = c.tiles[0]
    # (mpv's playback-restart can arrive just after the first frame is drawn)
    assert _wait(app, lambda: tile.last_switch_ms is not None, timeout=3)
    assert tile.last_switch_cold
    shown = []
    real_swap = tile.swap_buffers

    def swap(*a, **k):
        shown.append(tile.hold_decision)  # what the render decided this frame on
        return real_swap(*a, **k)

    tile.swap_buffers = swap
    # 20 quick requests in a row: no freeze, and the last one wins
    files = [str(clips / f"c{i % 6}.mp4") for i in range(1, 21)] + [str(media / "still.jpg")]
    for f in files:
        c.replace_tile(tile, f)
        pump(app, 0.02)
    assert _wait(app, lambda: tile._switch_started is None and tile.entry.path == files[-1])
    assert tile.last_switch_ms is not None and not tile.last_switch_cold and not tile.error
    # nothing was shown while a switch waited for its first frame (no black flash)
    assert all(restarted for switching, restarted in shown if switching)
    window.set_hud(True)  # the diagnostics overlay draws without errors
    pump(app, 0.3)
    window.set_hud(False)


# --- Phase 2.13: Loop / Next / Stop and queues ---------------------------------------

@pytest.fixture
def mixed(tmp_path, clips, media):
    """A folder of 5 mixed files, by name: video, GIF, image, video, image."""
    folder = tmp_path / "mixed"
    folder.mkdir()
    shutil.copy(clips / "c0.mp4", folder / "a1.mp4")
    shutil.copy(media / "anim.gif", folder / "b2.gif")
    shutil.copy(media / "still.jpg", folder / "c3.jpg")
    shutil.copy(clips / "c3.mp4", folder / "d4.mp4")
    shutil.copy(media / "still.jpg", folder / "e5.jpg")
    return folder


def test_next_mode_plays_through_a_mixed_folder_and_wraps(app, window, mixed):
    c = window.canvas
    window.cfg.still_seconds = 1.0
    window.load([str(mixed / "a1.mp4")])
    assert _wait(app, lambda: c.tiles and c.tiles[0].frames_drawn > 0)
    tile = c.tiles[0]
    tile.set_end_action("next")
    tile.set_volume(0.37)
    tile.set_view(1.0, 0.2, 0.0)
    seen = [os.path.basename(tile.entry.path)]
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and len(seen) < 6:
        app.processEvents()
        name = os.path.basename(tile.entry.path)
        if name != seen[-1]:
            seen.append(name)
        time.sleep(0.005)
    assert seen == ["a1.mp4", "b2.gif", "c3.jpg", "d4.mp4", "e5.jpg", "a1.mp4"]
    # volume and mute carry over; a new file starts at fit (plan 2.9)
    assert tile.entry.volume == 0.37 and tile.entry.muted and tile.zoom == 0.0
    # "Stop" at the end of the queue
    window.cfg.queue_end = "stop"
    c.replace_tile(tile, str(mixed / "e5.jpg"))
    pump(app, 2.0)
    assert os.path.basename(tile.entry.path) == "e5.jpg"
    # the library's sort order decides what comes next, without restarting
    window.cfg.queue_end = "wrap"
    window.cfg.library_sort, window.cfg.library_sort_desc = "name", True
    assert os.path.basename(c.next_for(tile, 1)) == "d4.mp4"


def test_footer_sets_every_tile_and_overrides_are_marked(app, window, clips):
    c = window.canvas
    window.load([str(clips / f"c{i}.mp4") for i in range(3)])
    assert _wait(app, lambda: len(c.tiles) == 3)
    window.footer.mode_clicked.emit()  # Loop -> Next for all
    assert window.cfg.end_action == "next" and all(t.end_action == "next" for t in c.tiles)
    assert window.footer.end_mode == "next"
    c.tiles[1].set_end_action("loop")  # this tile's own choice
    assert c._overridden(c.tiles[1]) and not c._overridden(c.tiles[0])
    window.cfg.gap = 4  # another setting changing keeps the override
    window._settings_changed()
    assert c.tiles[1].end_action == "loop"
    window.footer.mode_clicked.emit()  # Next -> Stop: every tile again
    assert all(t.end_action == "stop" for t in c.tiles) and not c._overridden(c.tiles[1])
    # the session keeps a tile's own mode
    c.tiles[2].set_end_action("next")
    from mosaicplayer.playlist import Playlist, session_from_dict, session_to_dict
    back = session_from_dict(session_to_dict(Playlist(c.entries())))
    assert [e.end_action for e in back.entries] == ["", "", "next"]


def test_holding_page_down_lands_on_the_last_request(app, window, mixed):
    c = window.canvas
    window.load([str(mixed / "a1.mp4")])
    assert _wait(app, lambda: c.tiles and c.tiles[0].frames_drawn > 0)
    tile = c.tiles[0]
    c.hovered = tile
    action = _run(window, "PgDown")
    for _ in range(20):
        action.trigger()
        pump(app, 0.03)
    assert _wait(app, lambda: tile._switch_started is None)
    order = ["a1.mp4", "b2.gif", "c3.jpg", "d4.mp4", "e5.jpg"]
    assert os.path.basename(tile.entry.path) == order[20 % 5] and not tile.error


def test_next_mode_ctrl_1_moves_and_shows_the_next_file(app, window, mixed, tmp_path):
    from mosaicplayer import destinations as D
    c = window.canvas
    out = tmp_path / "sorted"
    out.mkdir()
    window.destinations = [D.Destination("Sorted", str(out))]
    window._sync_send()
    window.load([str(mixed / "a1.mp4")])
    assert _wait(app, lambda: c.tiles and c.tiles[0].frames_drawn > 0)
    tile = c.tiles[0]
    tile.set_end_action("next")
    c.hovered = tile
    try:
        _run(window, "Ctrl+1").trigger()
        assert _wait(app, lambda: window._job is None and (out / "a1.mp4").exists())
        assert not (mixed / "a1.mp4").exists()
        assert tile in c.tiles and os.path.basename(tile.entry.path) == "b2.gif"
        window.undo()  # the file comes back and shows again in the same tile
        assert _wait(app, lambda: window._job is None and (mixed / "a1.mp4").exists())
        assert _wait(app, lambda: os.path.basename(tile.entry.path) == "a1.mp4")
        assert len(c.tiles) == 1
    finally:
        settings_file.write_section("destinations", {})
        settings_file.write_section("recent_moves", {})


def test_library_files_can_be_deleted_without_being_opened(app, window, talks, monkeypatch):
    """A file listed in either library pane (or Browse's preview) can go to the
    Recycle Bin, though it was never played."""
    from PySide6.QtWidgets import QMessageBox
    from mosaicplayer import browse, trash
    gone = []
    monkeypatch.setattr(trash, "recycle", lambda p: gone.append(os.path.basename(p)))
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.Yes)
    window.cfg.allow_disk_delete = True
    window._settings_changed()
    s = window.sidebar
    window.resize(1500, 800)
    sub = talks / "sub"
    sub.mkdir()
    shutil.copy(talks / "t0.mp4", sub / "only-here.mp4")
    try:
        s.add_root(str(talks))
        s.show_location(str(talks))
        assert _wait(app, lambda: len([r for r in s.model.rows if r.kind == "video"]) == 10)
        assert not window.canvas.tiles
        window.delete_files([str(talks / "t3.mp4")])  # the first pane
        assert gone == ["t3.mp4"], window._toast.text()
        s.set_split(True)
        s.pane.show_location(str(sub))  # only the second pane lists it
        assert _wait(app, lambda: [r.name for r in s.pane.model.rows] == ["only-here.mp4"])
        window.delete_files([str(sub / "only-here.mp4")])
        assert gone[-1] == "only-here.mp4", window._toast.text()
        s.set_split(False)
        # Browse: the file in the preview (dropped there, not listed)
        window.set_app_mode(browse.BROWSE)
        dropped = talks / "sub" / "dropped.mp4"
        shutil.copy(talks / "t1.mp4", dropped)
        s.show_location(str(talks))
        window.preview.show_file(str(dropped))
        window.delete_files([str(dropped)])
        assert _wait(app, lambda: gone[-1] == "dropped.mp4"), window._toast.text()
        window.set_app_mode(browse.PLAYBACK)
    finally:
        window.cfg.allow_disk_delete = False
        window._settings_changed()


def test_next_mode_delete_shows_the_next_file(app, window, mixed, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from mosaicplayer import trash
    c = window.canvas
    gone = []

    def recycle(p):  # stands in for the Recycle Bin: the file must be free by now
        os.remove(p)
        gone.append(os.path.basename(p))

    monkeypatch.setattr(trash, "recycle", recycle)
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.Yes)
    window.cfg.allow_disk_delete = True
    window._settings_changed()
    window.load([str(mixed / "d4.mp4")])
    assert _wait(app, lambda: c.tiles and c.tiles[0].frames_drawn > 0)
    tile = c.tiles[0]
    tile.set_end_action("next")
    try:
        window.delete_from_disk([str(mixed / "d4.mp4")])
        assert _wait(app, lambda: gone == ["d4.mp4"])
        assert tile in c.tiles and os.path.basename(tile.entry.path) == "e5.jpg"
    finally:
        window.cfg.allow_disk_delete = False
        window._settings_changed()


# --- R22: tags and playlists ---------------------------------------------------------

@pytest.fixture
def talks(tmp_path, clips):
    """A library folder of 10 short clips."""
    folder = tmp_path / "talks"
    folder.mkdir()
    for i in range(10):
        shutil.copy(clips / f"c{i % 6}.mp4", folder / f"t{i}.mp4")
    return folder


def _answers(monkeypatch, *texts):
    """QInputDialog.getText answers these, in turn."""
    from PySide6.QtWidgets import QInputDialog
    queue = list(texts)
    monkeypatch.setattr(QInputDialog, "getText",
                        staticmethod(lambda *a, **k: (queue.pop(0), True)))


def _rows(s):
    return [os.path.basename(i.path) for i in s.model.rows]


def _show(app, s, location):
    s.show_location(location)
    assert _wait(app, lambda: s.status.text() != "Listing…" and s.location == location)
    pump(app, 0.1)
    return _rows(s)


def test_tags_playlists_and_a_smart_playlist(app, window, talks, monkeypatch):
    from PySide6.QtWidgets import QDialog
    from mosaicplayer import tagui
    from mosaicplayer.sidebar import PLAYLIST, ROLE_COUNT, TAG
    s, db = window.sidebar, window.library_db
    f = str(talks / "t0.mp4")
    # T on the current tile opens the Tags dialog; type two tags
    window.load([f])
    assert _wait(app, lambda: window.canvas.tiles)
    window.canvas.hovered = window.canvas.tiles[0]

    def tag_dialog(dlg):
        for name in ("keynote", "2025"):
            dlg.entry.setText(name)
            dlg.add_from_entry()
        return QDialog.Accepted

    monkeypatch.setattr(tagui.TagDialog, "exec", tag_dialog)
    _run(window, "T").trigger()
    assert db.tags_of(f) == ["2025", "keynote"]
    # Another file's Tags dialog lists the existing tags, unticked; typing filters them
    dlg = tagui.TagDialog(db, [str(talks / "t1.mp4")], window)
    rows = [dlg.list.item(i) for i in range(dlg.list.count())]
    assert [(r.text(), r.checkState()) for r in rows] == [  # Favorite: built in, first
        ("Favorite", Qt.Unchecked), ("2025", Qt.Unchecked), ("keynote", Qt.Unchecked)]
    dlg.entry.setText("key")
    assert [r.text() for r in rows if not r.isHidden()] == ["keynote"]
    rows[2].setCheckState(Qt.Checked)
    assert dlg.result_tags() == (["keynote"], [])
    dlg.deleteLater()
    # Add to playlists A and B (what the tile's and the library's menus call)
    _answers(monkeypatch, "A", "B", "Best", "keynote AND 2025")
    a = window.tagging.add_to_playlist([f, str(talks / "t1.mp4")], tagui.NEW)
    b = window.tagging.add_to_playlist([str(talks / "t2.mp4"), f], tagui.NEW)
    smart = window.tagging.new_smart_playlist()
    texts = [s.tree.topLevelItem(i).text(0) for i in range(s.tree.topLevelItemCount())]
    assert texts[:3] == ["Favorites", "Playlists", "Tags"]
    playlists = s.tree.topLevelItem(1)
    assert [(playlists.child(i).text(0), playlists.child(i).data(0, ROLE_COUNT))
            for i in range(playlists.childCount())] == [("A", 2), ("B", 2), ("Best", 1)]
    assert _show(app, s, f"{PLAYLIST}{a}") == ["t0.mp4", "t1.mp4"]
    assert _show(app, s, f"{PLAYLIST}{b}") == ["t2.mp4", "t0.mp4"]  # its own order
    assert s.play_button.text() == "Play playlist in a tile"
    assert _show(app, s, f"{PLAYLIST}{smart}") == ["t0.mp4"]
    # Del in playlist A takes the file out of A only; its tags stay
    _show(app, s, f"{PLAYLIST}{a}")
    s.select_paths([f])
    assert s.remove_selected_from_playlist()
    assert _wait(app, lambda: _rows(s) == ["t1.mp4"])
    assert db.playlists_of(f) == ["B"] and db.tags_of(f) == ["2025", "keynote"]
    window.undo()
    assert _wait(app, lambda: len(s.model.rows) == 2)
    # the smart playlist follows a new tag within a second
    _show(app, s, f"{PLAYLIST}{smart}")
    start = time.monotonic()
    window.tagging.add_tags([str(talks / "t5.mp4")], ["Keynote", "2025"])
    assert _wait(app, lambda: len(s.model.rows) == 2)
    assert time.monotonic() - start < 1.0
    # a tag view, the Tags column and the tag filter
    tid = db.tag_id("keynote")
    assert _show(app, s, f"{TAG}{tid}") == ["t0.mp4", "t5.mp4"]
    s.show_location(str(talks))
    assert _wait(app, lambda: len(s.model.rows) == 10)
    assert s.model.tag_text[os.path.normcase(os.path.abspath(f))] == "2025, keynote"
    s.set_tag_filter(["keynote"])
    assert _rows(s) == ["t0.mp4", "t5.mp4"]
    assert [p.text() for p in s._pills] == ["keynote  ✕"]
    s.search.setText("t5")
    assert _rows(s) == ["t5.mp4"]
    s.search.setText("")
    s._pills[0].click()
    assert len(s.model.rows) == 10 and not s._pills


def test_manual_order_drag_and_restart(app, window, talks, monkeypatch):
    from PySide6.QtCore import QMimeData, QModelIndex, QUrl
    from mosaicplayer import tagui
    from mosaicplayer.librarydb import LibraryDB, default_path
    from mosaicplayer.sidebar import PLAYLIST
    s, db = window.sidebar, window.library_db
    files = [str(talks / f"t{i}.mp4") for i in range(10)]
    _answers(monkeypatch, "Ten")
    pid = window.tagging.add_to_playlist(files, tagui.NEW)
    assert _show(app, s, f"{PLAYLIST}{pid}") == [f"t{i}.mp4" for i in range(10)]
    assert s.sort_box.currentData() == "playlist" and s.model.reorder_enabled
    # drag t7 and t8 before t1 (what the views do on a drop)
    s.select_paths(files[7:9])
    rows = sorted({i.row() for i in s.grid.selectionModel().selectedIndexes()})
    data = s.model.mimeData([s.model.index(r, 0) for r in rows])
    s.model.dropMimeData(data, Qt.MoveAction, 1, 0, QModelIndex())
    order = ["t0.mp4", "t7.mp4", "t8.mp4", "t1.mp4", "t2.mp4", "t3.mp4", "t4.mp4", "t5.mp4",
             "t6.mp4", "t9.mp4"]
    assert _wait(app, lambda: _rows(s) == order)
    again = LibraryDB(default_path())  # what a restart reads
    assert [os.path.basename(i.path) for i in again.items(pid)] == order
    again.close()
    # another sort can't reorder by dragging, and the playlist keeps its order
    s.set_sort("name", True)
    assert not s.model.reorder_enabled
    assert [os.path.basename(i.path) for i in db.items(pid)] == order
    s.set_sort("playlist", False)
    window.undo()  # the drag is one step
    assert _wait(app, lambda: _rows(s) == [f"t{i}.mp4" for i in range(10)])
    # files dropped from outside onto the view, and onto the playlist in the tree
    extra = talks / "extra.mp4"
    shutil.copy(files[0], extra)
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(extra))])
    s.model.dropMimeData(mime, Qt.CopyAction, -1, 0, QModelIndex())
    assert _wait(app, lambda: len(s.model.rows) == 11)
    s._tree_drop(f"{PLAYLIST}{pid}", [str(extra)])  # already in it: nothing doubles
    assert len(db.items(pid)) == 11


def test_moved_renamed_and_missing_files_keep_their_place(app, window, talks, tmp_path,
                                                          monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    from mosaicplayer import destinations as D, tagui
    from mosaicplayer.sidebar import PLAYLIST
    s, db, c = window.sidebar, window.library_db, window.canvas
    f = str(talks / "t3.mp4")
    window.tagging.add_tags([f], ["keynote"])
    _answers(monkeypatch, "A", "B")
    a = window.tagging.add_to_playlist([f], tagui.NEW)
    b = window.tagging.add_to_playlist([str(talks / "t0.mp4"), f], tagui.NEW)
    out = tmp_path / "sorted"
    out.mkdir()
    window.destinations = [D.Destination("Sorted", str(out))]
    window._sync_send()
    window.load([f])
    assert _wait(app, lambda: c.tiles and c.tiles[0].frames_drawn > 0)
    c.hovered = c.tiles[0]
    try:
        _run(window, "Ctrl+1").trigger()
        new = str(out / "t3.mp4")
        assert _wait(app, lambda: window._job is None and os.path.exists(new))
        assert db.items(a)[0].path == new and db.items(b)[1].path == new
        assert db.tags_of(new) == ["keynote"]
        window.undo()
        assert _wait(app, lambda: window._job is None and os.path.exists(f))
        assert db.items(a)[0].path == f and db.tags_of(f) == ["keynote"]
    finally:
        settings_file.write_section("destinations", {})
        settings_file.write_section("recent_moves", {})
    window.remove_tiles(list(c.tiles))
    pump(app, 0.5)
    # renamed outside the app: listing its folder finds it again
    renamed = str(talks / "renamed.mp4")
    os.replace(f, renamed)
    s.show_location(str(talks))
    assert _wait(app, lambda: db.items(a)[0].path == renamed)
    assert db.tags_of(renamed) == ["keynote"]
    # deleted outside the app: shown as missing, not dropped
    os.remove(renamed)
    assert _show(app, s, f"{PLAYLIST}{b}") == ["t0.mp4", "renamed.mp4"]
    gone = s.model.rows[1]
    assert gone.missing and s.model.data(s.model.index(1, 0)) == "renamed.mp4  (missing)"
    assert s.shown_paths() == [str(talks / "t0.mp4")]  # nothing to play there
    # Locate…
    monkeypatch.setattr(QFileDialog, "getOpenFileName",
                        staticmethod(lambda *a, **k: (str(talks / "t9.mp4"), "")))
    s.locate(gone.path)
    assert _wait(app, lambda: len(s.model.rows) == 2 and not s.model.rows[1].missing)
    assert os.path.basename(s.model.rows[1].path) == "t9.mp4"


def test_tag_fifty_files_one_undo(app, window, tmp_path, media, monkeypatch):
    s, db = window.sidebar, window.library_db
    folder = tmp_path / "many"
    folder.mkdir()
    for i in range(50):
        shutil.copy(media / "still.jpg", folder / f"p{i:02d}.jpg")
    s.show_location(str(folder))
    assert _wait(app, lambda: len(s.model.rows) == 50)
    s.select_paths(s.shown_paths())
    window.tagging.edit_tags(s.selected_paths())  # (Tags…: the quick picker)
    picker = window._tag_picker
    assert picker.title.text() == "Tags of 50 files"
    picker.entry.setText("batch")
    picker.add_from_entry()  # a new tag: Enter makes it
    picker.close()
    paths = s.shown_paths()
    assert all(db.tags_of(p) == ["batch"] for p in paths)
    assert window.history.undo_label() == "Tag 50 files"
    window.undo()
    assert all(db.tags_of(p) == [] for p in paths)
    window.redo()
    assert all(db.tags_of(p) == ["batch"] for p in paths)


def test_playing_exporting_and_managing(app, window, talks, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog, QMessageBox
    from mosaicplayer import tagui
    from mosaicplayer.sidebar import PLAYLIST
    s, db, c = window.sidebar, window.library_db, window.canvas
    files = [str(talks / f"t{i}.mp4") for i in (4, 2, 8)]
    window.tagging.add_tags(files[:2], ["panel"])
    _answers(monkeypatch, "Mine")
    pid = window.tagging.add_to_playlist(files, tagui.NEW)
    # Play playlist in a tile: one tile, the playlist as its queue
    _show(app, s, f"{PLAYLIST}{pid}")
    s.play_folder()
    assert _wait(app, lambda: len(c.tiles) == 1)
    assert c.tiles[0].entry.queue == files
    window.remove_tiles(list(c.tiles))
    # Open playlist on the wall: one tile per file
    s.add_all()
    assert _wait(app, lambda: len(c.tiles) == 3)
    window.remove_tiles(list(c.tiles))
    # export both ways, delete, import back
    for name in ("mine.m3u", "mine.json"):
        monkeypatch.setattr(QFileDialog, "getSaveFileName",
                            staticmethod(lambda *a, n=name, **k: (str(tmp_path / n), "")))
        window.tagging.export_playlist(pid)
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.Yes)
    window.tagging.delete_playlist(pid)
    assert db.playlist(pid) is None and all(os.path.exists(f) for f in files)
    db.edit_tags(files, remove=["panel"])
    back = window.tagging.import_playlist(str(tmp_path / "mine.json"))
    assert [i.path for i in db.items(back)] == files and db.tags_of(files[0]) == ["panel"]
    back2 = window.tagging.import_playlist(str(tmp_path / "mine.m3u"))
    assert [i.path for i in db.items(back2)] == files
    # rename and delete a tag; each undoable
    _answers(monkeypatch, "Panels")
    tid = db.tag_id("panel")
    window.tagging.rename_tag(tid)
    assert db.tags_of(files[0]) == ["Panels"]
    window.undo()
    assert db.tags_of(files[0]) == ["panel"]
    window.tagging.delete_tag(tid)
    assert db.tags_of(files[0]) == []
    window.undo()
    assert db.tags_of(files[0]) == ["panel"]


def test_a_damaged_library_file_is_replaced_with_a_notice(app, tmp_path, monkeypatch):
    from mosaicplayer.config import Config
    from mosaicplayer.window import MainWindow
    path = settings_file.config_dir() / "library.db"
    path.write_bytes(b"not a database at all" * 50)
    cfg = Config(autoplay_audio="none", library_open=False)
    monkeypatch.setattr(cfg, "save", lambda: None)
    settings_file.write_section("window", {})
    win = MainWindow(cfg)
    win.resize(900, 600)
    win.show()
    try:
        backup = win.library_db.recovered_from
        assert backup and os.path.exists(backup)
        assert _wait(app, lambda: "damaged" in win._toast.text())
        win.tagging.add_tags([__file__], ["works"])
        assert win.library_db.tags_of(__file__) == ["works"]
    finally:
        win.close()
        pump(app, 0.2)
        win.deleteLater()
        pump(app, 0.1)
        os.remove(backup)


# --- Phase 2.14 (first part): footer play/pause, bars outside the picture, look ----------

def test_footer_play_pauses_and_plays_every_tile(app, window, clips):
    c, f = window.canvas, window.footer
    assert not f.has_tiles and not f.playing
    window.load([str(clips / f"c{i}.mp4") for i in range(3)])
    assert _wait(app, lambda: len(c.tiles) == 3 and all(t.frames_drawn for t in c.tiles))
    assert _wait(app, lambda: f.playing)  # something plays: the button shows Pause
    play = f.controls()["play"]
    # Library at the left, the bell at the right, play under the wall's middle.
    k = f.controls()
    order = ["library", "layout", "mode", "play", "volume", "smooth", "tags", "clear", "details",
             "fullscreen", "notices"]
    assert all(k[a].right() < k[b].left() for a, b in zip(order, order[1:]))
    assert k["library"].left() < 20 and f.width() - k["notices"].right() < 20
    wall = c.mapTo(window, QPoint(0, 0)).x() - f.mapTo(window, QPoint(0, 0)).x() + c.width() / 2
    assert abs(play.center().x() - wall) < 1.5
    _mouse(f, "press", play.center(), Qt.LeftButton, Qt.LeftButton)
    _mouse(f, "release", play.center(), Qt.NoButton, Qt.LeftButton)
    assert _wait(app, lambda: c.all_paused() and not f.playing)
    c.tiles[1].set_paused(False)  # one plays again: the button follows
    assert _wait(app, lambda: f.playing)
    _mouse(f, "press", play.center(), Qt.LeftButton, Qt.LeftButton)
    assert _wait(app, lambda: c.all_paused())
    window.toggle_play_all()  # Shift+Space does the same
    assert _wait(app, lambda: not any(t.paused for t in c.tiles) and f.playing)


def test_new_tiles_are_heard_by_default(app, window, clips):
    c = window.canvas
    window.cfg.autoplay_audio = "all"  # the default since settings v6
    window.load([str(clips / f"c{i}.mp4") for i in range(2)])
    assert _wait(app, lambda: len(c.tiles) == 2)
    assert [t.entry.muted for t in c.tiles] == [False, False]
    for t in c.tiles:
        t.set_muted(True)  # quiet again


def _hide_library(app, window):
    if window.sidebar.isVisible():
        window.library_action.trigger()
        pump(app, 0.3)


def test_hover_pill_sits_on_the_picture_bottom_centre(app, window, clips):
    c = window.canvas
    _hide_library(app, window)
    window.resize(900, 820)  # one 16:9 tile, letterboxed top and bottom
    window.load([str(clips / "c0.mp4")])
    assert _wait(app, lambda: c.tiles and c.tiles[0].frames_drawn and c.tiles[0].aspect_known)
    pump(app, 0.3)
    tile = c.tiles[0]
    _mouse(c, "move", c._rect_of(tile).center())
    pump(app, 0.4)
    vr, bars = c.video_rect(tile), c._bars_for(tile)
    assert bars.top == bars.controls["handle"]  # no top bar, only the drag handle
    assert vr.contains(bars.bottom) and bars.bottom.bottom() >= vr.bottom() - 20
    assert abs(bars.bottom.center().x() - vr.center().x()) < 1
    # The controls work there: a click on play pauses this tile.
    _mouse(c, "move", bars.controls["play"].center())
    pump(app, 0.2)
    _mouse(c, "press", bars.controls["play"].center(), Qt.LeftButton, Qt.LeftButton)
    _mouse(c, "release", bars.controls["play"].center(), Qt.NoButton, Qt.LeftButton)
    assert _wait(app, lambda: tile.paused)


def test_ring_rotates_flips_and_more_opens_the_full_menu(app, window, clips, monkeypatch):
    from mosaicplayer import losslesscut
    c = window.canvas
    _hide_library(app, window)
    window.resize(1000, 700)
    window.load([str(clips / "c0.mp4")])
    assert _wait(app, lambda: c.tiles and c.tiles[0].aspect_known and c._layout_tiles)
    tile = c.tiles[0]
    assert tile.aspect > 1
    ring = _ring_pick(app, window, tile, "rotate")
    assert ring.isVisible()  # rotate keeps the ring up for another turn
    assert tile.entry.rotate == 90
    assert _wait(app, lambda: tile.aspect < 1)  # the wall lays out the turned shape
    ring.activate(next(i for i, it in enumerate(ring.items) if it.key == "rotate"),
                  Qt.ShiftModifier)
    assert tile.entry.rotate == 0 and _wait(app, lambda: tile.aspect > 1)
    ring.activate(next(i for i, it in enumerate(ring.items) if it.key == "flip"))
    assert tile.entry.flip
    pump(app, 0.3)
    shot = c.grabFramebuffer()
    assert not shot.isNull()
    ring.dismiss()
    # Saved with the session: the turn and the mirror come back.
    from mosaicplayer.playlist import entry_from_params
    params = tile.entry.to_gpls_params()
    assert params["gm_flip"] is True and "gm_rotate" not in params
    assert entry_from_params("x.mp4", {"gm_rotate": 270, "gm_flip": True}).rotate == 270
    # LosslessCut: started with the file (the program is faked here).
    started = []
    monkeypatch.setattr(losslesscut, "find", lambda saved="": "C:/LC/LosslessCut.exe")
    monkeypatch.setattr(losslesscut, "launch", lambda exe, path: started.append((exe, path)))
    monkeypatch.setattr(window.cfg, "save", lambda: None)
    _ring_pick(app, window, tile, "cut")
    assert started == [("C:/LC/LosslessCut.exe", tile.entry.path)]
    # The middle: the full classic menu (not shown here).
    opened = []
    monkeypatch.setattr(window, "_show_menu", lambda menu, where: opened.append(
        [x.text() for x in menu.actions()]))
    window.tile_ring(tile, c.mapToGlobal(c._rect_of(tile).center().toPoint()))
    window.radial.activate(-1)
    assert opened and "Copy path" in opened[0] and not window.radial.isVisible()
    # Esc closes it.
    from PySide6.QtTest import QTest
    window.tile_ring(tile, c.mapToGlobal(c._rect_of(tile).center().toPoint()))
    QTest.keyClick(window.radial, Qt.Key_Escape)
    assert not window.radial.isVisible()
    c.remove_tiles(list(c.tiles))


def test_favourite_folders_icons_and_menus(app, window, talks):
    from mosaicplayer import theme
    from mosaicplayer.sidebar import ROLE_GROUP, _star_rect
    s = window.sidebar
    s.add_root(str(talks))
    pump(app, 0.3)
    texts = [s.tree.topLevelItem(i).text(0) for i in range(s.tree.topLevelItemCount())]
    assert texts[0] == "Favorites" and texts[-2:] == ["Folders", "This PC"]
    favorites, folders = s.tree.topLevelItem(0), s.tree.topLevelItem(len(texts) - 2)
    this_pc = s.tree.topLevelItem(len(texts) - 1)
    assert this_pc.childCount() >= 1  # drives (and Desktop, Downloads… where they exist)
    assert favorites.data(0, ROLE_GROUP) and folders.data(0, ROLE_GROUP)
    assert favorites.child(0).text(0) == "Favorite files"  # then the starred folders
    assert favorites.child(1).flags() == Qt.NoItemFlags  # the hint
    row = next(folders.child(i) for i in range(folders.childCount())
               if folders.child(i).data(0, Qt.UserRole + 1) == str(talks))
    assert not row.icon(0).isNull()
    # Click the star at the right of the folder row: it becomes a favourite.
    rect = s.tree.visualItemRect(row)
    star = _star_rect(rect.toRectF() if hasattr(rect, "toRectF") else rect).center()
    assert s.tree.star_at(star.toPoint()) == str(talks)
    _mouse(s.tree.viewport(), "press", star, Qt.LeftButton, Qt.LeftButton)
    pump(app, 0.2)
    assert window.cfg.library_pinned == [str(talks)]
    favorites = s.tree.topLevelItem(0)
    assert favorites.child(1).data(0, Qt.UserRole + 1) == str(talks)
    s.set_pinned(str(talks), False)  # what "Remove from Favorites" calls
    assert window.cfg.library_pinned == []
    assert theme.icon("folder") is theme.icon("folder")  # drawn once, then cached
    # Drag a folder from the tree onto the wall: its media is added (up to 20).
    folders = s.tree.topLevelItem(s.tree.topLevelItemCount() - 1)  # the tree was rebuilt
    row = next(folders.child(i) for i in range(folders.childCount())
               if folders.child(i).data(0, Qt.UserRole + 1) == str(talks))
    mime = s.tree.mimeData([row])
    assert [os.path.normcase(u.toLocalFile()) for u in mime.urls()] == [
        os.path.normcase(str(talks).replace("\\", "/"))]
    _drop(window, [talks])
    assert _wait(app, lambda: len(window.canvas.tiles) == 10)  # all ten fit
    for t in window.canvas.tiles:
        t.set_muted(True)


def test_folder_tree_is_its_own_column(app, window):
    s = window.sidebar
    _show_library = not s.isVisible()
    if _show_library:
        window.library_action.trigger()
    window.resize(1400, 800)
    pump(app, 0.3)
    tree, files = s.tree_panel, s.stack
    assert tree.isVisible() and tree.geometry().right() < files.mapTo(s, files.rect().topLeft()).x()
    assert tree.height() > s.height() * 0.8  # full height, not a strip above the files
    before = (s.width(), files.width())
    _run(window, "Ctrl+Shift+B").trigger()
    pump(app, 0.3)
    assert not tree.isVisible() and not window.cfg.library_tree_open
    assert s.width() < before[0] and abs(files.width() - before[1]) <= 12  # files keep their width
    _run(window, "Ctrl+Shift+B").trigger()
    pump(app, 0.3)
    assert tree.isVisible() and window.cfg.library_tree_open
    assert abs(s.width() - before[0]) <= 12


def test_open_folders_stay_open_when_the_tree_is_rebuilt(app, window, talks):
    """Moving a file into a folder rebuilds the tree: the folders left open stay open."""
    inner = talks / "Session B" / "Day 2"
    inner.mkdir(parents=True)
    s = window.sidebar
    s.add_root(str(talks))

    def row(path):
        return next((i for i in s._items_for(str(path))
                     if i.parent() is not None and i.parent().text(0) != "Favorites"), None)

    assert _wait(app, lambda: row(talks) is not None)
    row(talks).setExpanded(True)
    assert _wait(app, lambda: row(talks / "Session B") is not None)
    row(talks / "Session B").setExpanded(True)
    assert _wait(app, lambda: row(inner) is not None)
    s._load_tree()  # what a move does (the library changed)
    assert _wait(app, lambda: row(inner) is not None)
    assert row(talks).isExpanded() and row(talks / "Session B").isExpanded()
    assert not row(inner).isExpanded()  # (never opened)
    row(talks / "Session B").setExpanded(False)
    s._load_tree()
    assert _wait(app, lambda: row(talks / "Session B") is not None)
    pump(app, 0.3)
    assert row(talks).isExpanded() and not row(talks / "Session B").isExpanded()


def test_new_folder_in_the_library_is_made_shown_and_undoable(app, window, talks, monkeypatch):
    s = window.sidebar
    s.add_root(str(talks))
    assert _wait(app, lambda: any(i.name == "t0.mp4" for i in s.model.rows))
    asked = []
    monkeypatch.setattr(window, "_ask_name", lambda title, label, text, select=False: (
        asked.append(text) or ("Clips", True)))
    shown = []
    monkeypatch.setattr(type(s), "_show_menu", lambda self, menu, where: shown.append(
        [a.text() for a in menu.actions()]))
    s._file_menu(QPoint(-5, -5))  # empty space: sort, and New folder
    assert any(t.startswith("New folder") for t in shown[-1])
    _run(window, "Ctrl+Shift+N").trigger()
    assert asked == ["New folder"] and (talks / "Clips").is_dir()
    assert _wait(app, lambda: any(i.name == "Clips" and i.kind == "folder" for i in s.model.rows))
    assert _wait(app, lambda: any(os.path.normcase(p) == os.path.normcase(str(talks / "Clips"))
                                  for p in s.selected_paths()))
    window.undo()
    assert not (talks / "Clips").exists()
    (talks / "Clips").mkdir(exist_ok=True)
    window.new_folder(str(talks))  # the name is taken: refused, nothing else made
    assert sorted(p.name for p in talks.iterdir() if p.is_dir()) == ["Clips"]


def _drag_to_folder_cell(app, window, name, folder_name, pause=0.6):
    """Select ``name`` in the library's grid (Browse previews it) and drop it on the
    folder ``folder_name``'s cell, as the grid's own drag does (inside dropwork.dragging)."""
    from PySide6.QtCore import QItemSelectionModel
    from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
    from mosaicplayer import dropwork
    s = window.sidebar
    row = next(k for k, i in enumerate(s.model.rows) if i.name == name)
    s.grid.selectionModel().setCurrentIndex(s.model.index(row, 0),
                                            QItemSelectionModel.ClearAndSelect)
    pump(app, pause)
    rows = sorted({i.row() for i in s.grid.selectionModel().selectedIndexes()})
    data = s.model.mimeData([s.model.index(k, 0) for k in rows])
    cell = next(k for k, i in enumerate(s.model.rows) if i.name == folder_name)
    rect = s.grid.visualRect(s.model.index(cell, 0))
    at = QPointF(rect.center().x(), rect.top() + 2)  # the cell's edge counts too
    acts = Qt.CopyAction | Qt.MoveAction
    with dropwork.dragging("test drag"):
        s.grid.dragEnterEvent(QDragEnterEvent(at.toPoint(), acts, data, Qt.LeftButton,
                                              Qt.NoModifier))
        move = QDragMoveEvent(at.toPoint(), acts, data, Qt.LeftButton, Qt.NoModifier)
        s.grid.dragMoveEvent(move)
        assert move.isAccepted() and s.grid.drop_target is not None  # highlighted
        drop = QDropEvent(at, acts, data, Qt.LeftButton, Qt.NoModifier)
        s.grid.dropEvent(drop)
        # Told "copied": the app moves the file itself, the drag's source must not.
        assert drop.isAccepted() and drop.dropAction() == Qt.CopyAction


def _browse_library(app, window, talks):
    from mosaicplayer import browse
    (talks / "A").mkdir()
    s = window.sidebar
    s.add_root(str(talks))
    window.set_app_mode(browse.BROWSE)
    assert _wait(app, lambda: any(i.name == "t1.mp4" for i in s.model.rows)
                 and any(i.name == "A" for i in s.model.rows))
    return s


def test_a_file_pressed_while_the_folder_is_listed_again_stays_selected(app, window, talks):
    """After a move the folder is listed again; the file pressed meanwhile (to drag it
    next) lost its selection to the one remembered when the listing began, so the next
    drag carried nothing."""
    from PySide6.QtCore import QItemSelectionModel
    s = _browse_library(app, window, talks)

    def pick(name):
        row = next(k for k, i in enumerate(s.model.rows) if i.name == name)
        s.grid.selectionModel().setCurrentIndex(s.model.index(row, 0),
                                                QItemSelectionModel.ClearAndSelect)
    pick("t9.mp4")
    pump(app, 0.3)
    window.preview.show_file("")  # (the player lets go of it)
    pump(app, 0.3)
    os.remove(talks / "t9.mp4")  # it leaves the folder, as a moved file does
    s._list(keep=True)  # the listing begins, with t9 selected
    pick("t8.mp4")  # pressed meanwhile
    assert _wait(app, lambda: not any(i.name == "t9.mp4" for i in s.model.rows), timeout=8)
    pump(app, 0.3)
    assert [os.path.basename(p) for p in s.selected_paths()] == ["t8.mp4"]


def test_drops_on_a_folder_move_one_after_another_even_during_a_move(app, window, talks,
                                                                     monkeypatch):
    from mosaicplayer import fileops
    _browse_library(app, window, talks)
    _drag_to_folder_cell(app, window, "t1.mp4", "A")
    assert _wait(app, lambda: (talks / "A" / "t1.mp4").exists(), timeout=8)
    real_send = fileops.send

    def slow(*args, **kwargs):
        time.sleep(1.2)
        return real_send(*args, **kwargs)
    monkeypatch.setattr(fileops, "send", slow)
    _drag_to_folder_cell(app, window, "t2.mp4", "A", pause=0.3)
    assert _wait(app, lambda: window._job is not None, timeout=3)
    _drag_to_folder_cell(app, window, "t3.mp4", "A", pause=0.3)  # while t2 is moving
    assert _wait(app, lambda: len(window._send_queue) == 1, timeout=3)  # it waits, not refused
    assert _wait(app, lambda: (talks / "A" / "t2.mp4").exists()
                 and (talks / "A" / "t3.mp4").exists(), timeout=12)
    assert _wait(app, lambda: window._job is None and not window._send_queue)


def test_a_file_open_in_another_program_is_named_and_the_preview_shows_it_again(
        app, window, talks, monkeypatch):
    from mosaicplayer import fileops
    _browse_library(app, window, talks)
    real_replace = os.replace

    def held(source, target):
        if source.endswith("t5.mp4"):
            error = OSError("in use")
            error.winerror = 32
            raise error
        return real_replace(source, target)
    monkeypatch.setattr(fileops.os, "replace", held)
    monkeypatch.setattr(fileops, "holders", lambda path: ["Other App"])
    monkeypatch.setattr(fileops, "OTHER_PROGRAM_WAIT_S", 0.2)
    _drag_to_folder_cell(app, window, "t5.mp4", "A")
    assert _wait(app, lambda: "open in Other App" in window._toast.text(), timeout=8)
    assert (talks / "t5.mp4").exists() and not (talks / "A" / "t5.mp4").exists()
    assert _wait(app, lambda: os.path.basename(window.preview.path or "") == "t5.mp4")
    _drag_to_folder_cell(app, window, "t6.mp4", "A")  # the next one still moves
    assert _wait(app, lambda: (talks / "A" / "t6.mp4").exists(), timeout=8)


def test_rotation_is_remembered_per_file_not_per_tile(app, window, talks):
    """Turning one video leaves the next file a tile (or Browse's preview) shows as it
    is; the turn comes back with its file, in any tile."""
    from mosaicplayer import browse
    c, db = window.canvas, window.library_db
    a, b = str(talks / "t0.mp4"), str(talks / "t1.mp4")
    window.load([a])
    assert _wait(app, lambda: len(c.tiles) == 1)
    t = c.tiles[0]
    turned = lambda tile, deg: _wait(app, lambda: tile.player.video_rotate == deg)
    t.rotate_by(90)
    assert db.rotation(a) == 90 and turned(t, 90)
    c.replace_tile(t, b)
    assert t.entry.rotate == 0 and turned(t, 0)  # the next file: not turned
    c.replace_tile(t, a)
    assert t.entry.rotate == 90 and turned(t, 90)  # back with its file
    from mosaicplayer.playlist import Entry
    c.add_entries([Entry(a)])  # the same file in a new tile
    assert _wait(app, lambda: len(c.tiles) == 2)
    assert c.tiles[1].entry.rotate == 90 and turned(c.tiles[1], 90)
    # Browse's preview reuses one player for every file it shows.
    window.set_app_mode(browse.BROWSE)
    pv = window.preview
    pv.show_file(b)
    assert _wait(app, lambda: len(pv.canvas.tiles) == 1)
    p = pv.canvas.tiles[0]
    p.rotate_by(-90)
    assert db.rotation(b) == 270
    pv.show_file(a)
    assert _wait(app, lambda: p.entry.path == a) and p.entry.rotate == 90 and turned(p, 90)
    pv.show_file(b)
    assert p.entry.rotate == 270 and turned(p, 270)


def test_list_columns_can_be_reordered_and_the_order_is_kept(app, window):
    from mosaicplayer.sidebar import COLUMNS
    s = window.sidebar
    s.set_view("list")
    header = s.table.horizontalHeader()
    assert header.sectionsMovable()
    header.moveSection(header.visualIndex(COLUMNS.index("size")), 1)  # drag Size next to Name
    pump(app, 0.1)
    assert s.column_order()[:2] == ["name", "size"]
    assert window.cfg.library_column_order[0] == "size"
    header.moveSection(header.visualIndex(COLUMNS.index("size")), 0)  # in front of the name
    pump(app, 0.1)
    assert s.column_order()[0] == "name"  # the name stays first
    # A restart puts them back in the saved order.
    header.blockSignals(True)  # a fresh header: default order, nothing saved
    for v in range(1, len(COLUMNS)):
        header.moveSection(header.visualIndex(v), v)
    header.blockSignals(False)
    assert s.column_order() == list(COLUMNS)
    s._apply_view()
    assert s.column_order()[:2] == ["name", "size"]
    s._reset_order()
    assert s.column_order() == list(COLUMNS)


def test_dark_theme_menus_and_title_bar(app, window):
    from PySide6.QtWidgets import QMenu
    from mosaicplayer import theme
    assert theme._installed  # Fusion under one style sheet (Qt wraps it, so no name)
    assert app.palette().window().color().lightness() < 40  # dark
    assert "QMenu" in app.styleSheet() and "QScrollBar" in app.styleSheet()
    menu = QMenu(window)
    menu.addAction("One")
    menu.ensurePolished()
    assert menu.testAttribute(Qt.WA_TranslucentBackground)  # rounded corners
    assert menu.windowFlags() & Qt.FramelessWindowHint
    if sys.platform == "win32":
        assert theme.dark_title_bar(window)
        assert window.property("_diva_dark")


def test_drag_a_tile_by_its_grip_to_swap(app, window, clips):
    c = window.canvas
    _hide_library(app, window)
    window.resize(1200, 700)
    window.load([str(clips / f"c{i}.mp4") for i in (0, 2, 3)])
    assert _wait(app, lambda: len(c.tiles) == 3 and all(t.frames_drawn for t in c.tiles))
    pump(app, 0.5)
    first, last = c.tiles[0], c.tiles[2]
    _mouse(c, "move", c._rect_of(first).center())
    pump(app, 0.4)
    bars = c._bars_for(first)
    grip = bars.controls["grip"].center()
    _mouse(c, "move", grip)
    assert c.cursor().shape() == Qt.OpenHandCursor  # the grip is a handle
    paused = first.paused
    _mouse(c, "press", grip, Qt.LeftButton, Qt.LeftButton)
    _mouse(c, "release", grip, Qt.NoButton, Qt.LeftButton)
    assert first.paused == paused and c.tiles[0] is first  # a click there does nothing
    _mouse(c, "move", grip)
    pump(app, 0.2)
    _mouse(c, "press", grip, Qt.LeftButton, Qt.LeftButton)
    target = c._rect_of(last).center()
    _mouse(c, "move", (grip + target) / 2, Qt.LeftButton)
    _mouse(c, "move", target, Qt.LeftButton)
    _mouse(c, "release", target, Qt.NoButton, Qt.LeftButton)
    pump(app, 0.3)
    assert c.tiles[0] is last and c.tiles[2] is first
    assert first.paused == paused


def test_ctrl_f_finds_files_tags_playlists_and_commands(app, window, talks):
    from PySide6.QtTest import QTest
    from mosaicplayer import quickopen
    s, c, q = window.sidebar, window.canvas, window.quick_open
    s.add_root(str(talks))
    window.tagging.add_tags([str(talks / "t3.mp4")], ["keynote"])
    window.library_db.create_playlist("Openers", "manual", None, [str(talks / "t1.mp4")])
    _run(window, "Ctrl+F").trigger()
    assert q.isVisible()
    assert _wait(app, lambda: len(window.file_index.paths) == 10)  # the background index
    QTest.keyClicks(q.field, "t3")
    assert _wait(app, lambda: q.results() and q.results()[0].title == "t3.mp4")
    assert q.results()[0].tags == ["keynote"]
    q.field.setText("#keynote")
    assert _wait(app, lambda: [e.title for e in q.results()] == ["keynote", "t3.mp4"])
    q.field.setText("openers")
    assert _wait(app, lambda: q.results() and q.results()[0].kind == quickopen.PLAYLIST)
    q.field.setText("clear all")
    assert _wait(app, lambda: q.results() and q.results()[0].kind == quickopen.COMMAND)
    # Enter on a file puts it on the wall and closes the search.
    q.field.setText("t5")
    QTest.keyClick(q.field, Qt.Key_Return)
    assert not q.isVisible()
    assert _wait(app, lambda: [os.path.basename(t.entry.path) for t in c.tiles] == ["t5.mp4"])
    # Ctrl+Enter on a file shows it in the library, selected.
    window.show_quick_open("t7")
    QTest.keyClick(q.field, Qt.Key_Return, Qt.ControlModifier)
    assert _wait(app, lambda: s.selected_paths() == [str(talks / "t7.mp4")])
    assert len(c.tiles) == 1
    # A tag opens its view; Esc closes without doing anything.
    window.show_quick_open("#keynote")
    QTest.keyClick(q.field, Qt.Key_Return)
    assert _wait(app, lambda: s.location and s.location.startswith("::tag:"))
    window.show_quick_open("t9")
    QTest.keyClick(q.field, Qt.Key_Escape)
    assert not q.isVisible() and len(c.tiles) == 1
    for t in c.tiles:
        t.set_muted(True)


def test_search_covers_destinations_and_shows_thumbnails(app, window, talks, tmp_path):
    from mosaicplayer import destinations, quickopen
    q = window.quick_open
    keep = tmp_path / "keepers"
    keep.mkdir()
    kept = keep / "kept clip.mp4"
    shutil.copy(talks / "t2.mp4", kept)
    window.destinations = [destinations.Destination("Keepers", str(keep))]
    window.show_quick_open("keepers")
    assert _wait(app, lambda: str(kept) in window.file_index.paths)  # a destination's files
    assert _wait(app, lambda: q.results() and q.results()[0].title == "Keepers")
    folder = q.results()[0]
    assert folder.kind == quickopen.FOLDER and folder.hint == "Destination"
    assert folder.payload == str(keep)
    q.field.setText("kept clip")
    assert _wait(app, lambda: q.results() and q.results()[0].title == "kept clip.mp4")
    found = q.results()[0]
    assert found.key  # its thumbnail's cache key, made by the index
    q.grab()  # painting the row asks for the thumbnail
    assert _wait(app, lambda: q.thumb_for(found) is not None, timeout=15)
    size = q.thumb_for(found).deviceIndependentSize()
    assert 0 < size.width() <= quickopen.THUMB_W + 0.5
    assert 0 < size.height() <= quickopen.THUMB_H + 0.5
    q.grab()  # and drawn with it
    q.close_overlay()
    # Each file and folder once, though the folders overlap: a favorite and a
    # destination inside a library folder, the same folder spelled differently
    window.sidebar.add_root(str(tmp_path))
    window.cfg.library_pinned = [str(keep).upper(), str(talks) + os.sep]
    window.destinations.append(destinations.Destination("Talks", str(talks)))
    window.tagging.add_tags([str(kept).upper()], ["best"])  # tagged under another spelling
    window.show_quick_open("")
    assert _wait(app, lambda: len(window.file_index.paths) == 11)
    keys = [quickopen.path_key(e.payload) for e in window._quick_entries()
            if e.kind in (quickopen.FILE, quickopen.FOLDER)]
    assert len(keys) == len(set(keys))
    files = [e for e in window._quick_entries() if e.kind == quickopen.FILE]
    assert len(files) == 11
    assert [e.tags for e in files if e.title.lower() == "kept clip.mp4"] == [["best"]]
    q.close_overlay()


def test_ctrl_f_puts_the_cursor_in_the_search_box(app, window, talks):
    from PySide6.QtTest import QTest
    from mosaicplayer import browse
    q, s = window.quick_open, window.sidebar
    window.show()
    s.add_root(str(talks))
    window.load([str(talks / "t0.mp4")])
    assert _wait(app, lambda: len(window.canvas.tiles) == 1)
    for start in (window.canvas, s._view()):
        start.setFocus()
        pump(app, 0.1)
        for keys in ("Ctrl+F",):
            QTest.keySequence(app.focusWidget() or window, keys)
            pump(app, 0.2)
            assert q.isVisible() and app.focusWidget() is q.field, (start, keys)
            assert q.field.text() == ""  # (not "False": the action's checked flag)
            QTest.keyClicks(app.focusWidget(), "t3")  # typing goes straight in
            assert q.field.text() == "t3"
            q.close_overlay()
            pump(app, 0.1)
    window.set_app_mode(browse.BROWSE)
    pump(app, 0.3)
    QTest.keySequence(app.focusWidget() or window, "Ctrl+F")
    pump(app, 0.2)
    assert app.focusWidget() is q.field
    q.close_overlay()
    window.set_app_mode(browse.PLAYBACK)
    for t in window.canvas.tiles:
        t.set_muted(True)


def test_a_search_result_opens_in_the_mode_shown(app, window, talks):
    from PySide6.QtTest import QTest
    from mosaicplayer import browse
    q, s, c = window.quick_open, window.sidebar, window.canvas
    window.show()
    s.add_root(str(talks))
    window.show_quick_open("")
    assert _wait(app, lambda: len(window.file_index.paths) == 10)
    q.close_overlay()

    def pick(text, row=0):
        window.show_quick_open(text)
        assert _wait(app, lambda: q.results() and q.results()[0].title == text + ".mp4")
        QTest.mouseClick(q.list.viewport(), Qt.LeftButton, pos=q.list.visualRect(
            q.model.index(row)).center())  # a click opens it, as Enter does
        assert not q.isVisible()

    # The wall (mosaic): the file plays there, and the library shows it selected
    pick("t4")
    assert _wait(app, lambda: [os.path.basename(t.entry.path) for t in c.tiles] == ["t4.mp4"])
    assert _wait(app, lambda: s.selected_paths() == [str(talks / "t4.mp4")])
    pick("t4")  # already on the wall: its tile is selected, not added again
    pump(app, 0.3)
    assert len(c.tiles) == 1 and c.selected == c.tiles[:1]
    # Browse: previewed, selected in the library, whose list has the keys; the
    # library's own filters that would hide it are cleared
    window.set_app_mode(browse.BROWSE)
    s.search.setText("t1")
    s._filters_changed()
    pick("t7")
    assert _wait(app, lambda: window.preview.path == str(talks / "t7.mp4"))
    assert s.selected_paths() == [str(talks / "t7.mp4")] and s.search.text() == ""
    assert app.focusWidget() is s._view()
    assert [os.path.basename(t.entry.path) for t in c.tiles] == ["t4.mp4"]  # wall unchanged
    window.set_app_mode(browse.PLAYBACK)
    for t in c.tiles:
        t.set_muted(True)


def test_ctrl_k_goes_to_a_folder_by_its_name(app, window, talks, tmp_path):
    from PySide6.QtTest import QTest
    from mosaicplayer import browse, destinations as D
    g, s = window.go_to_folder, window.sidebar
    window.show()
    sub = talks / "Best of"
    sub.mkdir()
    (sub / "b.mp4").write_bytes((talks / "t0.mp4").read_bytes())
    keep, fav = tmp_path / "Keep", tmp_path / "Starred"
    keep.mkdir()
    fav.mkdir()
    s.add_root(str(talks))
    window.cfg.library_pinned = [str(fav)]
    window.destinations = [D.Destination("Keepers", str(keep), "#30d158")]
    window.recent_moves = []
    s.show_location(str(talks))
    s._view().setFocus()
    pump(app, 0.1)
    QTest.keySequence(app.focusWidget() or window, "Ctrl+K")
    pump(app, 0.2)
    assert g.isVisible() and not window.quick_open.isVisible()
    assert app.focusWidget() is g.field and g.field.text() == ""
    # Before typing: destinations, favorites, the folders shown lately, the library
    assert _wait(app, lambda: any(e.title == "Best of" for e in g.results()))  # the index
    hints = [(e.title, e.hint) for e in g.results()]
    assert hints[:3] == [("Keepers", "Destination"), ("Starred", "Favorite"),
                         ("talks", "Visited")], hints
    assert all(e.kind == "folder" for e in g.results())
    assert len({e.payload.casefold() for e in g.results()}) == len(g.results())  # each once
    QTest.keyClicks(g.field, "best")
    assert _wait(app, lambda: g.results() and g.results()[0].title == "Best of")
    QTest.keyClick(g.field, Qt.Key_Return)
    assert not g.isVisible()
    assert _wait(app, lambda: s.active.location == str(sub))
    assert app.focusWidget() is s.active._view()
    # In Browse too, and Ctrl+F still opens the full search
    window.set_app_mode(browse.BROWSE)
    pump(app, 0.3)
    window.show_go_to_folder("keepers")
    assert _wait(app, lambda: g.results() and g.results()[0].title == "Keepers")
    QTest.keyClick(g.field, Qt.Key_Return)
    assert _wait(app, lambda: s.active.location == str(keep))
    QTest.keySequence(app.focusWidget() or window, "Ctrl+F")
    pump(app, 0.2)
    assert window.quick_open.isVisible() and app.focusWidget() is window.quick_open.field
    window.quick_open.close_overlay()
    window.set_app_mode(browse.PLAYBACK)


def test_drag_select_in_the_library_grid_and_list(app, window, talks):
    from PySide6.QtCore import QEvent, QPointF
    from PySide6.QtGui import QMouseEvent
    s = window.sidebar
    window.resize(1200, 800)
    window.show()
    window.set_library_open(True)
    s.add_root(str(talks))
    s.show_location(str(talks))
    assert _wait(app, lambda: len(s.model.rows) == 10)

    def mouse(view, kind, pos, held=True, mods=Qt.NoModifier):
        button = Qt.NoButton if kind == QEvent.MouseMove else Qt.LeftButton
        buttons = Qt.LeftButton if held and kind != QEvent.MouseButtonRelease else Qt.NoButton
        app.sendEvent(view.viewport(), QMouseEvent(kind, QPointF(pos), QPointF(
            view.viewport().mapToGlobal(pos)), button, buttons, mods))

    def drag(view, start, end, mods=Qt.NoModifier):
        mouse(view, QEvent.MouseButtonPress, start, mods=mods)
        mid = (start + end) / 2
        mouse(view, QEvent.MouseMove, mid, mods=mods)
        assert view.band_rect() is not None  # the box is drawn
        mouse(view, QEvent.MouseMove, end, mods=mods)
        mouse(view, QEvent.MouseButtonRelease, end, held=False, mods=mods)
        pump(app, 0.1)
        assert view.band_rect() is None

    def chosen():
        return sorted(os.path.basename(p) for p in s.selected_paths())

    # List view: from the Size column (right of Name) of one row down to another
    s.set_view("list")
    pump(app, 0.2)
    t = s.table
    names = [s.model.item(r).name for r in range(10)]
    col = next(c for c in range(1, s.model.columnCount()) if not t.isColumnHidden(c))
    a = t.visualRect(s.model.index(1, col)).center()
    b = t.visualRect(s.model.index(4, col)).center()
    assert t.starts_band(a) and not t.starts_band(t.visualRect(s.model.index(1, 0)).center())
    drag(t, a, b)
    assert chosen() == sorted(names[1:5])
    # Ctrl keeps what was selected
    c = t.visualRect(s.model.index(7, col)).center()
    d = t.visualRect(s.model.index(8, col)).center()
    drag(t, c, d, Qt.ControlModifier)
    assert chosen() == sorted(names[1:5] + names[7:9])
    # Without Ctrl a new box starts a new selection
    drag(t, d, c)
    assert chosen() == sorted(names[7:9])

    # Grid: from the empty space after the last cell, up and left over the last few
    s.set_view("grid")
    pump(app, 0.3)
    g = s.grid
    last = g.visualRect(s.model.index(9, 0))
    empty = QPoint(last.right() + 4, last.bottom() + 4) \
        if last.right() + 8 < g.viewport().width() else QPoint(4, last.bottom() + 8)
    assert empty.y() < g.viewport().height(), "the grid should fit (window too small?)"
    assert g.starts_band(empty) and not g.starts_band(last.center())
    target = g.visualRect(s.model.index(8, 0)).center()
    drag(g, empty, target)
    touched = g.rows_in(QRect(target, empty).normalized())
    assert touched and set(chosen()) == {s.model.item(r).name for r in touched}
    assert names[9] in chosen() and names[8] in chosen()
    s.set_view("list")


def test_a_folder_dropped_on_a_folder_moves_with_its_tiles_tags_and_undo(app, window, talks,
                                                                         tmp_path):
    from mosaicplayer import fileops
    s, c = window.sidebar, window.canvas
    window.cfg.after_move = "keep"
    window.show()
    talk_set = talks / "set"
    (talk_set / "deep").mkdir(parents=True)
    shutil.copy(talks / "t0.mp4", talk_set / "a.mp4")
    shutil.copy(talks / "t1.mp4", talk_set / "deep" / "b.mp4")
    window.tagging.add_tags([str(talk_set / "deep" / "b.mp4")], ["keynote"])
    keep = talks / "keep"
    keep.mkdir()
    s.add_root(str(talks))
    s.show_location(str(talk_set))  # the library shows the folder that moves
    window.load([str(talk_set / "deep" / "b.mp4")])
    assert _wait(app, lambda: len(c.tiles) == 1)
    # The drop rules: the folder goes into "keep", not into itself or where it is
    paths = s.model._files_for(_urls([str(talk_set)]), str(keep))
    assert paths == [str(talk_set)]
    assert s.model._files_for(_urls([str(talk_set)]), str(talk_set / "deep")) == []
    assert s.model._files_for(_urls([str(talks)]), str(keep)) == []  # a library folder
    window.move_into_folder(paths, str(keep))
    moved = keep / "set" / "deep" / "b.mp4"
    assert _wait(app, lambda: moved.exists() and window._job is None, 15)
    assert not talk_set.exists()
    # The tile closed for the move and came back on the file at its new place
    assert _wait(app, lambda: [t.entry.path for t in c.tiles] == [str(moved)])
    assert window.library_db.tags_of(str(moved)) == ["keynote"]
    assert s.location == str(keep / "set")  # the library followed the folder
    window.undo()
    assert _wait(app, lambda: (talk_set / "deep" / "b.mp4").exists() and window._job is None, 15)
    assert not (keep / "set").exists()
    assert window.library_db.tags_of(str(talk_set / "deep" / "b.mp4")) == ["keynote"]
    assert _wait(app, lambda: [fileops.long_path(t.entry.path) for t in c.tiles]
                 == [fileops.long_path(str(talk_set / "deep" / "b.mp4"))])
    for t in c.tiles:
        t.set_muted(True)


def _urls(paths):
    from PySide6.QtCore import QMimeData, QUrl
    data = QMimeData()
    data.setUrls([QUrl.fromLocalFile(p) for p in paths])
    return data


def test_browse_mode_previews_the_chosen_file_and_pauses_the_wall(app, window, talks):
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QMouseEvent
    from mosaicplayer import browse
    c, s, pv = window.canvas, window.sidebar, window.preview
    window.resize(1400, 800)
    window.load([str(talks / "t0.mp4"), str(talks / "t1.mp4")])
    assert _wait(app, lambda: len(c.tiles) == 2 and all(t.frames_drawn for t in c.tiles))
    c.tiles[1].set_paused(True)  # one was paused already: it stays paused after
    s.add_root(str(talks))
    assert _wait(app, lambda: len(s.model.rows) == 10)
    thumb, view, cell = window.cfg.library_thumb, window.cfg.library_view, s.grid.gridSize()
    width = s.width()
    window.mode_switch.mousePressEvent(QMouseEvent(
        QEvent.MouseButtonPress, QPointF(window.mode_switch.width() - 10, 10),
        window.mode_switch.mapToGlobal(QPointF(window.mode_switch.width() - 10, 10)),
        Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
    assert window.app_mode == browse.BROWSE and window.cfg.app_mode == "browse"
    assert not c.isVisible() and pv.isVisible() and s.isVisible()
    assert window.browse_action.isChecked() and all(t.paused for t in c.tiles)
    pump(app, 0.3)
    # The library looks just as it did on the Mosaic Wall: view, size, width.
    assert window.cfg.library_view == view and window.cfg.library_thumb == thumb
    assert s.grid.gridSize() == cell and abs(s.width() - width) < 4
    # The current file plays on the right; another one reuses the player.
    row = s.model.row_of_path(str(talks / "t3.mp4"))
    s.grid.setCurrentIndex(s.model.index(row, 0))
    assert _wait(app, lambda: pv.canvas.tiles and pv.canvas.tiles[0].frames_drawn)
    assert pv.path == str(talks / "t3.mp4") and "t3.mp4" in pv.name.text()
    first = pv.canvas.tiles[0]
    s.grid.setCurrentIndex(s.model.index(s.model.row_of_path(str(talks / "t4.mp4")), 0))
    assert _wait(app, lambda: pv.canvas.tiles[0].entry.path == str(talks / "t4.mp4"))
    assert pv.canvas.tiles == [first]
    pv.add_button.click()  # Add to wall
    assert _wait(app, lambda: len(c.tiles) == 3)
    assert window.app_mode == browse.BROWSE  # still browsing
    # A file dragged onto the preview plays there.
    from PySide6.QtCore import QMimeData, QUrl
    from PySide6.QtGui import QDropEvent
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(talks / "t6.mp4"))])
    at = QPointF(pv.mapTo(window, pv.rect().center()))
    window.dropEvent(QDropEvent(at, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
    assert _wait(app, lambda: pv.path == str(talks / "t6.mp4"))
    assert len(c.tiles) == 3  # not added to the wall
    # The keys act on the preview, not on the hidden wall.
    t = pv.canvas.tiles[0]
    wall = [x.paused for x in c.tiles]
    _run(window, "Space").trigger()
    assert t.paused and [x.paused for x in c.tiles] == wall
    _run(window, "Space").trigger()
    assert not t.paused
    pump(app, 0.3)  # mpv's late report of the first press doesn't undo the second
    assert not t.paused and not t.player.pause
    # Paused, then another file picked in the library: it plays.
    _run(window, "Space").trigger()
    assert t.paused
    s.grid.setCurrentIndex(s.model.index(s.model.row_of_path(str(talks / "t5.mp4")), 0))
    assert _wait(app, lambda: pv.path == str(talks / "t5.mp4"))
    assert not t.paused and _wait(app, lambda: not t.player.pause)
    muted = t.entry.muted
    _run(window, "M").trigger()
    assert t.entry.muted is not muted
    _run(window, "M").trigger()
    # The arrows seek and change volume here too: the grid lets them through.
    from PySide6.QtGui import QKeyEvent
    for k in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down, Qt.Key_PageDown, Qt.Key_Home):
        assert s._keys.eventFilter(s.grid, QKeyEvent(QEvent.ShortcutOverride, k,
                                                     Qt.NoModifier)) is False
    seeks = []
    t.seek = seeks.append
    _run(window, "Left").trigger()
    _run(window, "Right").trigger()
    del t.seek
    assert seeks == [-5, 5]
    t.set_volume(0.5)
    _run(window, "Down").trigger()
    assert t.entry.volume == 0.4
    _run(window, "Up").trigger()
    assert t.entry.volume == 0.5
    # N / PageDown, P / PageUp: the library's next or previous file, and the grid follows.
    row = s.grid.currentIndex().row()
    _run(window, "N").trigger()
    assert s.grid.currentIndex().row() == row + 1
    assert _wait(app, lambda: pv.path == s.model.rows[row + 1].path)
    _run(window, "PgUp").trigger()
    assert _wait(app, lambda: pv.path == s.model.rows[row].path)
    assert pv.canvas.tiles == [t]
    # Loop on (the default) or off: stop at the end; remembered.
    assert pv.loop_button.isChecked() and t.end_action == "loop"
    pv.loop_button.click()
    assert t.end_action == "stop" and window.cfg.browse_loop is False
    pv.loop_button.click()
    assert t.end_action == "loop" and window.cfg.browse_loop
    # Right-click on the preview: the file ring, with Rotate and Flip for the preview.
    from PySide6.QtGui import QContextMenuEvent
    mid = pv.rect().center()
    window.contextMenuEvent(QContextMenuEvent(QContextMenuEvent.Mouse, mid, pv.mapToGlobal(mid)))
    ring = window.radial
    assert ring.isVisible()
    keys = [i.key for i in ring.items]
    assert keys[0] == "add" and {"tags", "move", "rotate", "flip"} <= set(keys)
    ring.activate(keys.index("rotate"))
    assert t.entry.rotate == 90 and ring.isVisible()  # stays open to turn again
    ring.dismiss()
    t.rotate_by(-90)
    # Elsewhere in Browse (the hidden wall is not there): no wall menu.
    window.contextMenuEvent(QContextMenuEvent(QContextMenuEvent.Mouse, QPoint(5, 5),
                                              window.mapToGlobal(QPoint(5, 5))))
    assert not ring.isVisible()
    # Ctrl+Shift+E: back to the wall, which stays paused until you play it.
    _run(window, "Ctrl+Shift+E").trigger()
    assert window.app_mode == browse.PLAYBACK and c.isVisible() and not pv.isVisible()
    assert not pv.canvas.tiles and window.cfg.library_thumb == thumb
    assert all(t.paused for t in c.tiles)
    # Back on the wall, the library's list keeps its arrow keys.
    assert s._keys.eventFilter(s.grid, QKeyEvent(QEvent.ShortcutOverride, Qt.Key_Left,
                                                 Qt.NoModifier)) is True
    window.toggle_play_all()
    assert not any(t.paused for t in c.tiles)


def test_browse_preview_never_crops_and_zooms_into_the_whole_pane(app, window, clips, monkeypatch):
    from mosaicplayer import browse
    window.cfg.max_crop = 0.15  # cropping on for the wall
    window.resize(1400, 800)
    window.set_app_mode(browse.BROWSE)
    pv = window.preview
    pv.show_file(str(clips / "c1.mp4"))  # a tall video in a wide pane
    assert _wait(app, lambda: pv.canvas.tiles and pv.canvas.tiles[0].frames_drawn)
    pump(app, 0.5)
    c, t = pv.canvas, pv.canvas.tiles[0]
    assert not c._crop() and t.player.panscan == 0.0 and window.canvas._crop()
    rect, vr = c._rect_of(t), c.video_rect(t)
    assert abs(rect.width() - c.width()) < 2 and abs(rect.height() - c.height()) < 2  # the pane
    assert vr.width() < rect.width() - 20 and abs(vr.height() - rect.height()) < 2  # letterboxed
    window.set_app_mode(browse.PLAYBACK)


def test_browse_preview_controls_stay_at_the_bottom_centre(app, window, clips):
    from mosaicplayer import browse, hoverbar
    window.resize(1400, 800)
    window.set_app_mode(browse.BROWSE)
    pv = window.preview
    pv.show_file(str(clips / "c1.mp4"))  # a tall video: its picture is narrower than the pane
    assert _wait(app, lambda: pv.canvas.tiles and pv.canvas.tiles[0].frames_drawn)
    c, t = pv.canvas, pv.canvas.tiles[0]
    bars = c._bars_for(t)
    assert bars is not None
    assert abs(bars.bottom.center().x() - c.width() / 2) < 2  # the pane's centre
    assert abs(bars.bottom.bottom() - (c.height() - hoverbar.INSET)) < 2  # its bottom
    c.hide_bar()  # the mouse leaves, the idle time passes: they stay
    pump(app, hoverbar.FADE_S + 0.3)
    assert c._bars_shown() and c._bar_opacity == 1.0
    window.set_app_mode(browse.PLAYBACK)


def test_a_middle_click_on_a_video_shows_its_name_and_facts(app, window, clips, monkeypatch):
    from PySide6.QtWidgets import QLabel
    from mosaicplayer import browse
    cards = []
    monkeypatch.setattr(type(window.sidebar), "_show_card",
                        staticmethod(lambda card, at: cards.append(card)))
    c = window.canvas
    path = str(clips / "c0.mp4")
    window.load([path])
    assert _wait(app, lambda: c.tiles and c.tiles[0].frames_drawn)
    t = c.tiles[0]
    window.library_db.edit_tags([path], add=["keynote"])
    at = c.video_rect(t).center()

    def middle_click(canvas, point, move=QPointF(0, 0)):
        _mouse(canvas, "press", point, Qt.MiddleButton, Qt.MiddleButton)
        _mouse(canvas, "release", point + move, Qt.NoButton, Qt.MiddleButton)
    middle_click(c, at)
    assert len(cards) == 1
    card = cards[0]
    texts = " ".join(w.text() for w in card.findChildren(QLabel))
    assert "c0.mp4" in texts and "keynote" in texts and "Format" in texts
    middle_click(c, at, QPointF(40, 0))  # a middle-drag (panning): no card
    assert len(cards) == 1
    # In Browse, the preview does the same.
    window.set_app_mode(browse.BROWSE)
    pv = window.preview
    pv.show_file(path)
    assert _wait(app, lambda: pv.canvas.tiles and pv.canvas.tiles[0].frames_drawn)
    pump(app, 0.3)
    middle_click(pv.canvas, pv.canvas.video_rect(pv.canvas.tiles[0]).center())
    assert len(cards) == 2
    window.set_app_mode(browse.PLAYBACK)


def test_bookmarks_flip_per_file_and_keys_follow_the_mouse(app, window, talks, tmp_path):
    from PySide6.QtCore import QPoint
    long = tmp_path / "long.mp4"  # long enough to jump about in
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc2=size=320x180:rate=25:duration=12", "-c:v", "libx264", "-preset",
                    "ultrafast", "-pix_fmt", "yuv420p", str(long)], check=True)
    c, s, db = window.canvas, window.sidebar, window.library_db
    window.resize(1400, 800)
    window.load([str(long), str(talks / "t0.mp4")])
    assert _wait(app, lambda: len(c.tiles) == 2 and all(t.frames_drawn for t in c.tiles))
    t = next(x for x in c.tiles if x.entry.path == str(long))
    t.set_paused(True)
    c.hovered = t
    at = lambda: t.progress()[0]

    def go(seconds):
        t.seek_to(seconds, exact=True)
        assert _wait(app, lambda: abs(at() - seconds) < 0.1)
    # Flip is the file's: kept in the library, back when the file comes back.
    t.toggle_flip()
    assert db.media_info(str(long))[0] is True
    c.replace_tile(t, str(talks / "t1.mp4"))
    assert not t.entry.flip  # another file: not mirrored
    c.replace_tile(t, str(long))
    assert t.entry.flip
    assert _wait(app, lambda: t.progress()[1] > 10)
    t.set_paused(True)
    # B: bookmarks; Left/Right jump between them; Ctrl+Left/Right still seek.
    go(3.0)
    _run(window, "B").trigger()
    go(8.0)
    _run(window, "B").trigger()
    _run(window, "B").trigger()  # not twice at the same moment
    marks = t.bookmarks
    assert [round(b) for b in marks] == [3, 8] and db.media_info(str(long))[1] == marks
    go(0.0)
    _run(window, "Right").trigger()
    assert _wait(app, lambda: abs(at() - marks[0]) < 0.1)
    _run(window, "Right").trigger()
    assert _wait(app, lambda: abs(at() - marks[1]) < 0.1)
    _run(window, "Left").trigger()
    assert _wait(app, lambda: abs(at() - marks[0]) < 0.1)
    seeks = []
    t.seek = seeks.append
    _run(window, "Ctrl+Left").trigger()
    _run(window, "Right").trigger()  # (jumps, doesn't seek)
    del t.seek
    assert seeks == [-5]
    # Right-click a bookmark's mark: its menu (jump, delete, delete all).
    c.show_bar(t)
    seek = c._bars_for(t).controls["seek"]
    mark = QPoint(round(seek.left() + seek.width() * marks[1] / t.progress()[1]),
                  round(seek.center().y()))
    assert window.bookmark_menu(c.mapToGlobal(QPoint(5, 5))) is None  # not on a mark
    menu = window.bookmark_menu(c.mapToGlobal(mark))
    acts = {a.text(): a for a in menu.actions()}
    assert set(acts) == {f"Jump to 0:0{int(marks[1])}", "Delete bookmark",
                         "Delete all 2 bookmarks"}
    acts["Delete bookmark"].trigger()
    assert t.bookmarks == marks[:1] and db.media_info(str(long))[1] == marks[:1]
    # T, Ctrl+P and the destinations act on what the mouse is over.
    s.add_root(str(talks))
    assert _wait(app, lambda: len(s.model.rows) == 10)
    s.grid.setCurrentIndex(s.model.index(s.model.row_of_path(str(talks / "t5.mp4")), 0))
    centre = lambda w: w.mapToGlobal(w.rect().center())
    window._mouse_pos = lambda: centre(s)
    assert window._send_paths_now() == [str(talks / "t5.mp4")]
    window._mouse_pos = lambda: centre(c)
    assert window._send_paths_now() == [str(long)]
    # The library: two thumbnail columns wide, and as wide in Browse as in Playback.
    pump(app, 0.3)
    total = sum(window.body.sizes())
    assert window.cfg.library_width == 0 and abs(s.width() - s.fit_width()) < 12
    window.body.setSizes([500, total - 500, 0, 0])
    window._library_resized()
    assert window.cfg.library_width == s.width() == 500
    window.set_app_mode("browse")
    pump(app, 0.3)
    assert abs(s.width() - 500) < 4
    window.body.setSizes([450, 0, total - 450, 0])
    window._library_resized()
    window.set_app_mode("playback")
    pump(app, 0.3)
    assert abs(s.width() - 450) < 4 and window.cfg.library_width == 450
    window.set_app_mode("browse")
    pv, f = window.preview, window.footer
    s.grid.setCurrentIndex(s.model.index(s.model.row_of_path(str(talks / "t2.mp4")), 0))
    assert _wait(app, lambda: pv.path == str(talks / "t2.mp4"))
    # Browse: T on the preview is its file; the footer's controls are centred.
    window._mouse_pos = lambda: centre(pv)
    pv.show_file(str(long))  # (dropped on the preview: not the library's selection)
    assert window._send_paths_now() == [str(long)]
    window._mouse_pos = lambda: centre(s)
    assert window._send_paths_now() == [str(talks / "t2.mp4")]
    ctl = f.controls()
    # Either side of the centre group, which sits under the preview's middle.
    assert ctl["library"].right() < ctl["context_left"].left()
    assert ctl["context_left"].right() < ctl["layout"].left()
    assert ctl["volume"].right() < ctl["context_right"].left()
    assert ctl["context_right"].right() < ctl["details"].left()
    window.set_app_mode("playback")


def test_a_click_on_a_tags_name_ticks_it(app, window, talks):
    from PySide6.QtTest import QTest
    from mosaicplayer import tagui
    db = window.library_db
    db.edit_tags([str(talks / "t0.mp4")], add=["keynote", "panel"])
    dlg = tagui.TagDialog(db, [str(talks / "t1.mp4")], window)
    dlg.show()
    pump(app, 0.1)
    row = next(dlg.list.item(i) for i in range(dlg.list.count())
               if dlg.list.item(i).text() == "keynote")
    r = dlg.list.visualItemRect(row)
    name = QPoint(r.right() - 20, r.center().y())  # on the name, not the box
    QTest.mouseClick(dlg.list.viewport(), Qt.LeftButton, Qt.NoModifier, name)
    assert row.checkState() == Qt.Checked
    QTest.mouseClick(dlg.list.viewport(), Qt.LeftButton, Qt.NoModifier, name)
    assert row.checkState() == Qt.Unchecked
    box = QPoint(r.left() + 10, r.center().y())  # the box: one tick, not two
    QTest.mouseClick(dlg.list.viewport(), Qt.LeftButton, Qt.NoModifier, box)
    assert row.checkState() == Qt.Checked
    assert dlg.result_tags() == (["keynote"], [])
    dlg.close()


def test_hovering_a_video_thumbnail_previews_its_content(app, window, talks):
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QMouseEvent as ME
    from mosaicplayer.thumbs import STRIP_N
    s = window.sidebar
    window.resize(1200, 760)
    s.add_root(str(talks))
    s.set_view("grid")
    assert _wait(app, lambda: len(s.model.rows) == 10)
    pump(app, 0.5)
    m = s.model
    row = m.row_of_path(str(talks / "t2.mp4"))
    r = s.grid.visualRect(m.index(row, 0))
    vp = s.grid.viewport()

    def hover(fraction):
        pt = QPointF(r.left() + 6 + (r.width() - 12) * fraction, r.top() + r.height() * 0.3)
        app.sendEvent(vp, ME(QEvent.MouseMove, pt, vp.mapToGlobal(pt), Qt.NoButton,
                             Qt.NoButton, Qt.NoModifier))

    hover(0.8)
    assert m.hover[0] == row and m.hover[1] == pytest.approx(0.8, abs=0.02)
    key = m.keys[str(talks / "t2.mp4")]
    assert _wait(app, lambda: all(m._strips.get(key) or [None]))  # the filmstrip is made
    assert len(m._strips[key]) == STRIP_N
    frame = m.hover_frame(m.rows[row], row)
    assert frame is m._strips[key][int(0.8 * STRIP_N)]
    hover(0.1)
    assert m.hover_frame(m.rows[row], row) is m._strips[key][0]
    cache = s.model.service.cache
    assert all(os.path.exists(cache.strip_path(key, i)) for i in range(STRIP_N))  # on disk
    app.sendEvent(vp, QEvent(QEvent.Leave))
    assert m.hover is None and m.hover_frame(m.rows[row], row) is None


def test_subfolders_show_first_in_the_grid_like_a_directory(app, window, talks):
    sub = talks / "Session B"
    sub.mkdir()
    shutil.copy(talks / "t0.mp4", sub / "b0.mp4")
    (talks / "empty").mkdir()  # every subfolder shows, empty ones too (drop targets)
    s = window.sidebar
    s.add_root(str(talks))
    assert _wait(app, lambda: len(s.model.rows) == 12 and s.model.rows[1].kind == "folder")
    assert [i.name for i in s.model.rows][:3] == ["empty", "Session B", "t0.mp4"]
    assert len(s.shown_paths()) == 10 and s.status.text().startswith("10 files")
    assert s.model.thumbnail(s.model.rows[1]) is None  # no thumbnail work for a folder
    # "Include subfolders" lists their files too, and still shows the folders.
    s.subfolders.setChecked(True)
    assert _wait(app, lambda: len(s.shown_paths()) == 11 and s.model.rows[0].kind == "folder")
    s.subfolders.setChecked(False)
    assert _wait(app, lambda: len(s.shown_paths()) == 10 and len(s.model.rows) == 12)
    s._activated(s.model.index(1, 0))  # double-click or Enter: open it
    assert _wait(app, lambda: os.path.normcase(s.location) == os.path.normcase(str(sub))
                 and [i.name for i in s.model.rows] == ["b0.mp4"])
    assert not window.canvas.tiles  # opening a folder adds nothing to the wall



def test_dropping_files_on_a_library_folder_moves_them(app, window, talks):
    from PySide6.QtCore import QMimeData, QUrl
    sub = talks / "Keep"
    sub.mkdir()
    s = window.sidebar
    s.add_root(str(talks))
    assert _wait(app, lambda: s.model.rows and s.model.rows[0].name == "Keep")
    m = s.model
    folder = m.index(0, 0)
    data = QMimeData()
    data.setUrls([QUrl.fromLocalFile(str(talks / "t1.mp4")), QUrl.fromLocalFile(str(sub))])
    assert m.flags(folder) & Qt.ItemIsDropEnabled
    assert not m.flags(m.index(1, 0)) & Qt.ItemIsDropEnabled  # a file is no drop target
    assert m.canDropMimeData(data, Qt.MoveAction, -1, -1, folder)
    m.dropMimeData(data, Qt.MoveAction, -1, -1, folder)
    assert _wait(app, lambda: (sub / "t1.mp4").exists() and not (talks / "t1.mp4").exists())
    assert _wait(app, lambda: "t1.mp4" not in [i.name for i in m.rows])  # relisted
    # A file already in that folder can't be dropped there again.
    again = QMimeData()
    again.setUrls([QUrl.fromLocalFile(str(sub / "t1.mp4"))])
    assert not m.canDropMimeData(again, Qt.MoveAction, -1, -1, m.index(0, 0))
    window.undo()  # Ctrl+Z puts it back
    assert _wait(app, lambda: (talks / "t1.mp4").exists() and not (sub / "t1.mp4").exists())
    settings_file.write_section("recent_moves", {})



def test_library_starts_on_this_pc_sorts_folders_and_has_no_recent(app, window, talks):
    from mosaicplayer.sidebar import THIS_PC, this_pc_folders
    s = window.sidebar
    texts = [s.tree.topLevelItem(i).text(0) for i in range(s.tree.topLevelItemCount())]
    assert "Recent" not in texts and not hasattr(s, "recent_button")
    assert s.location == THIS_PC  # a fresh profile opens on This PC
    assert _wait(app, lambda: [i.path for i in s.model.rows] == this_pc_folders())
    assert s.status.text() == "This PC"
    # Folders follow the sort (name either way; dates too), and are never
    # counted as files waiting for their details.
    for name, age in (("Old", 3000), ("Mid", 2000), ("New", 1000)):
        (talks / name).mkdir()
        os.utime(talks / name, (time.time() - age, time.time() - age))
    s.add_root(str(talks))
    assert _wait(app, lambda: [i.name for i in s.model.rows[:3]] == ["Mid", "New", "Old"])
    s.set_sort("name", True)
    assert [i.name for i in s.model.rows[:3]] == ["Old", "New", "Mid"]
    s.set_sort("modified", True)
    assert [i.name for i in s.model.rows[:3]] == ["New", "Mid", "Old"]
    s.set_sort("duration", False)
    assert [i.name for i in s.model.rows[:3]] == ["Mid", "New", "Old"]
    assert "reading details" not in s.status.text() or "-" not in s.status.text()
    assert s.model.waiting_for_details() <= sum(1 for i in s.model.rows if i.kind != "folder")
    s.set_sort("name", False)


def test_second_library_pane_moves_and_copies_by_drag(app, window, talks, tmp_path,
                                                      monkeypatch):
    from PySide6.QtCore import QMimeData, QModelIndex, QUrl
    from mosaicplayer import sidebar as sidebar_module
    s = window.sidebar
    other = talks / "Other"
    other.mkdir()
    s.add_root(str(talks))
    assert _wait(app, lambda: any(i.name == "t1.mp4" for i in s.model.rows))
    window.resize(2100, 850)
    window.cfg.library_width = 620  # (each pane above its minimum width)
    window._apply_panel_sizes()
    pump(app, 0.2)
    before, first = s.width(), s.split.width()
    s.split_button.click()
    pane = s.pane
    assert pane is not None and pane.isVisible() and window.cfg.library_split
    # Side by side, and the library gets wider for it: the room goes to the new pane.
    assert s.panes.orientation() == Qt.Horizontal and s.panes.indexOf(pane) == 1
    assert _wait(app, lambda: s.width() > before * 1.5)
    pump(app, 0.2)
    assert abs(s.split.width() - first) < 8 and pane.width() > before * 0.5
    # The library made wider: only the second pane changes.
    total, wide = sum(window.body.sizes()), pane.width()
    window.body.setSizes([s.width() + 150, total - s.width() - 150, 0, 0])
    pump(app, 0.2)
    assert abs(s.split.width() - first) < 8 and pane.width() > wide + 100
    # Each pane's grid fills its width: no empty strip before the scroll bar.
    for p in (s, pane):
        room, cell = p._grid_room(), p.grid.gridSize().width()
        if p.cfg.library_view == "grid" and room > cell:
            assert room - (room // cell) * cell < 12, (room, cell)
    # Drag the second pane by its title to the top: one above the other, it first.
    r = s.panes.rect()
    top = s.panes.mapToGlobal(QPoint(r.center().x(), 5))
    t = pane.title
    _mouse(t, "press", QPointF(5, 5), Qt.LeftButton, Qt.LeftButton)
    _mouse(t, "move", QPointF(t.mapFromGlobal(top)), Qt.LeftButton)
    assert s.drop_zone.isVisible() and s.drop_zone.height() < s.panes.height()
    _mouse(t, "release", QPointF(t.mapFromGlobal(top)), Qt.NoButton, Qt.LeftButton)
    assert not s.drop_zone.isVisible()
    assert s.panes.orientation() == Qt.Vertical and s.panes.indexOf(pane) == 0
    assert window.cfg.library_split_vertical and window.cfg.library_pane2_first
    assert _wait(app, lambda: s.width() < before * 1.3)  # stacked: the width back
    # The first pane dragged to the left: side by side again, the second on the right.
    s.drop_pane(s.panes.mapToGlobal(QPoint(3, r.center().y())), s)
    assert s.panes.orientation() == Qt.Horizontal and s.panes.indexOf(pane) == 1
    assert not window.cfg.library_split_vertical and not window.cfg.library_pane2_first
    assert pane.location == sidebar_module.THIS_PC  # its own place, not the first pane's
    # No Places column in the second pane: Back and Up move around instead.
    assert not pane.tree_panel.isVisible() and s.tree_panel.isVisible()
    pane.show_location(str(other))
    assert _wait(app, lambda: pane.status.text() == "0 files")
    pane.up_button.click()
    assert pane.location == os.path.dirname(str(other))
    pane.back_button.click()
    assert pane.location == str(other)
    assert _wait(app, lambda: pane.status.text() == "0 files")
    assert s.location == str(talks) and window.cfg.library_folder == str(talks)
    # Each pane's top says where it is (in place of "Library"), with Back beside it.
    assert pane.title.text() == os.path.basename(str(other))
    assert s.title.text() == os.path.basename(str(talks))
    assert pane.back_button.isVisible() and s.back_button.isVisible()
    # Places opens folders in the pane you used last; that pane's name is in the accent.
    s.set_active(pane)
    assert "color" in pane.title.styleSheet() and not s.title.styleSheet()
    folders_group = s.tree.topLevelItem(s.tree.topLevelItemCount() - 1)
    talks_row = next(folders_group.child(i) for i in range(folders_group.childCount())
                     if folders_group.child(i).data(0, Qt.UserRole + 1) == str(talks))
    s.tree.setCurrentItem(talks_row)
    assert pane.location == str(talks) and s.location == str(talks)
    pane.go_back()
    assert pane.location == str(other)
    s.set_active(s)
    assert "color" in s.title.styleSheet() and not pane.title.styleSheet()
    # Browse gives every pane the same keys.
    s.set_browse(True)
    assert pane.browsing
    s.set_browse(False)
    # Files dragged from the first pane onto the second pane's files move there.
    data = s.model.mimeData([s.model.index(s.model.row_of_path(str(talks / "t1.mp4")), 0)])
    m = pane.model
    assert m.flags(QModelIndex()) & Qt.ItemIsDropEnabled
    assert m.canDropMimeData(data, Qt.MoveAction, -1, -1, QModelIndex())
    assert not s.model.canDropMimeData(data, Qt.MoveAction, -1, -1, QModelIndex())  # (itself)
    m.dropMimeData(data, Qt.MoveAction, -1, -1, QModelIndex())
    assert _wait(app, lambda: (other / "t1.mp4").exists() and not (talks / "t1.mp4").exists())
    assert _wait(app, lambda: [i.name for i in m.rows] == ["t1.mp4"])  # both relist
    assert _wait(app, lambda: "t1.mp4" not in [i.name for i in s.model.rows])
    assert _wait(app, lambda: window._job is None)
    # Ctrl held: a copy.
    monkeypatch.setattr(sidebar_module.QApplication, "keyboardModifiers",
                        staticmethod(lambda: Qt.ControlModifier))
    data = QMimeData()
    data.setUrls([QUrl.fromLocalFile(str(talks / "t2.mp4"))])
    m.dropMimeData(data, Qt.CopyAction, -1, -1, QModelIndex())
    assert _wait(app, lambda: (other / "t2.mp4").exists() and (talks / "t2.mp4").exists())
    assert _wait(app, lambda: window._job is None)
    monkeypatch.setattr(sidebar_module.QApplication, "keyboardModifiers",
                        staticmethod(lambda: Qt.NoModifier))
    # Another drive copies, as in Explorer.
    assert sidebar_module.drop_copies(["C:\\a.mp4"], "D:\\x")
    assert not sidebar_module.drop_copies(["D:\\a.mp4"], "D:\\x")
    # The second pane's files go to the wall the same way; closing it is remembered.
    assert _wait(app, lambda: m.row_of_path(str(other / "t2.mp4")) >= 0)
    pane.select_paths([str(other / "t2.mp4")])
    pane._activated(m.index(m.row_of_path(str(other / "t2.mp4")), 0))
    assert _wait(app, lambda: len(window.canvas.tiles) == 1)
    pane.split_button.click()
    assert not pane.isVisible() and not window.cfg.library_split
    assert window.cfg.library_pane2["library_folder"] == str(other)
    window.canvas.remove_tiles(list(window.canvas.tiles))
    settings_file.write_section("recent_moves", {})


def test_tile_handle_drags_the_file_to_a_folder_or_swaps_tiles(app, window, talks,
                                                               monkeypatch):
    from PySide6.QtGui import QDropEvent
    from mosaicplayer import canvas as canvas_module
    c, s = window.canvas, window.sidebar
    window.resize(1400, 800)
    keep = talks / "Keep"
    keep.mkdir()
    window.load([str(talks / "t1.mp4"), str(talks / "t2.mp4")])
    assert _wait(app, lambda: len(c._layout_tiles) == 2 and all(t.aspect_known for t in c.tiles))
    pump(app, 0.3)
    first, second = _tile_for(c, "t1.mp4"), _tile_for(c, "t2.mp4")
    bars = _hover(app, c, first)
    handle = bars.controls["handle"]
    assert handle.top() < c._rect_of(first).center().y()  # the top-left corner
    # Dragging the handle starts a file drag (the real one would follow the mouse).
    started = []

    class FakeDrag:
        def __init__(self, source):
            self.data = None

        def setMimeData(self, data):
            self.data = data

        def setPixmap(self, pix):
            pass

        def setHotSpot(self, at):
            pass

        def exec(self, *actions):
            started.append((self.data, c.dragging_tile))
            return Qt.IgnoreAction

    monkeypatch.setattr(canvas_module, "QDrag", FakeDrag)
    # Inside the wall the handle rearranges: dropped on the other tile, they swap
    # (no system drag, so it follows the mouse exactly).
    before = list(c.tiles)
    other = c._rect_of(second).center()
    _mouse(c, "move", handle.center())
    _mouse(c, "press", handle.center(), Qt.LeftButton, Qt.LeftButton)
    _mouse(c, "move", handle.center() + QPointF(40, 30), Qt.LeftButton)
    _mouse(c, "move", other, Qt.LeftButton)
    assert c._press_mode == "handle" and c._dragging and not started
    _mouse(c, "release", other, Qt.NoButton, Qt.LeftButton)
    assert c.tiles == before[::-1] and not started and not first.paused
    assert _wait(app, lambda: c._rect_of(first) is not None
                 and abs(c._rect_of(first).center().x() - other.x()) < 2)
    # Dragged out of the wall, it becomes a file drag (library folders, Explorer).
    bars = _hover(app, c, first)
    handle = bars.controls["handle"]
    _mouse(c, "move", handle.center())
    _mouse(c, "press", handle.center(), Qt.LeftButton, Qt.LeftButton)
    _mouse(c, "move", handle.center() + QPointF(40, 30), Qt.LeftButton)
    _mouse(c, "move", QPointF(-30, handle.center().y()), Qt.LeftButton)
    assert len(started) == 1
    data, dragged = started[0]
    assert dragged is first and [os.path.normcase(os.path.normpath(u.toLocalFile()))
                                 for u in data.urls()] == [os.path.normcase(first.entry.path)]
    assert data.hasFormat(canvas_module.TILE_MIME) and not first.paused  # no click-pause
    # A file drag that comes back onto the other tile swaps them too.
    before = list(c.tiles)
    c.dragging_tile = first
    at = c.mapTo(window, c._rect_of(second).center().toPoint())
    window.dropEvent(QDropEvent(QPointF(at), Qt.CopyAction, data, Qt.LeftButton, Qt.NoModifier))
    c.dragging_tile = None
    app.processEvents()  # the drop's work runs just after it (dropwork)
    assert c.tiles == before[::-1] and len(c.tiles) == 2  # swapped, nothing added
    # Onto a folder in the library: the file moves there (its tile lets go first).
    s.add_root(str(talks))
    assert _wait(app, lambda: s.model.rows and s.model.rows[0].name == "Keep")
    s.model.dropMimeData(data, Qt.CopyAction, -1, -1, s.model.index(0, 0))
    assert _wait(app, lambda: (keep / "t1.mp4").exists() and not (talks / "t1.mp4").exists())
    assert _wait(app, lambda: window._job is None)  # one move at a time
    # Onto a folder in Places: the same.
    s._tree_drop(str(talks), [str(keep / "t1.mp4")])
    assert _wait(app, lambda: (talks / "t1.mp4").exists() and not (keep / "t1.mp4").exists())
    settings_file.write_section("recent_moves", {})


# --- 2.14 part 2: the Details panel ------------------------------------------------

def test_details_panel_follows_the_hovered_tile_then_the_library(app, window, clips, media,
                                                                 monkeypatch):
    from PySide6.QtCore import QEvent
    from mosaicplayer import window as window_module
    c, dp = window.canvas, window.details_panel
    window.resize(1400, 800)
    pump(app, 0.2)
    assert not dp.isVisible() and not window.footer.details_open  # closed at first
    window.details_action.trigger()  # Ctrl+I
    pump(app, 0.3)
    assert dp.isVisible() and window.cfg.details_open
    assert window.footer.details_open and window.details_tab.open
    assert dp.width() == window.cfg.details_width == 300
    window.load([str(clips / "c0.mp4"), str(clips / "c1.mp4")])
    assert _wait(app, lambda: len(c._layout_tiles) == 2 and all(t.frames_drawn for t in c.tiles))
    tile = _tile_for(c, "c1.mp4")
    _hover(app, c, tile)
    # Straight away (the hover signal), not on the next refresh.
    assert dp.source.text() == "Hovered tile" and dp.name.text() == "c1.mp4"
    assert _wait(app, lambda: dp.fact("Decoding") and dp.fact("Resolution"))
    assert dp.fact("Location") == str(clips) and dp.fact("Duration")
    assert dp.wall_button.text_label.text() == "Remove from wall"
    other = _tile_for(c, "c0.mp4")
    _hover(app, c, other)
    assert dp.name.text() == "c0.mp4"
    app.sendEvent(c, QEvent(QEvent.Leave))  # off the wall: the last viewed tile stays
    pump(app, 0.1)
    assert dp.source.text() == "Last viewed tile" and dp.name.text() == "c0.mp4"
    # Ctrl+E shows the current file in Explorer.
    shown = []
    monkeypatch.setattr(window_module, "reveal_in_explorer", shown.append)
    _run(window, "Ctrl+E").trigger()
    assert shown == [other.entry.path]
    # A file chosen in the library: Add to wall, then Remove from wall.
    s = _library(app, window, media)
    s.grid.setCurrentIndex(s.model.index(s.model.row_of_path(str(media / "still.jpg")), 0))
    assert _wait(app, lambda: dp.source.text() == "Selected in the library")
    assert dp.name.text() == "still.jpg" and dp.fact("Size")
    assert dp.wall_button.text_label.text() == "Add to wall"
    assert dp.wall_button.badge.text() == "Enter"
    dp.wall_button.click()
    assert _wait(app, lambda: _tile_for(c, "still.jpg") is not None)
    assert _wait(app, lambda: dp.wall_button.text_label.text() == "Remove from wall")
    dp.wall_button.click()
    assert _wait(app, lambda: _tile_for(c, "still.jpg") is None)
    # Right-click on a tile makes it the current file.
    window.tile_ring(tile, c.mapToGlobal(c._rect_of(tile).center().toPoint()))
    assert dp.name.text() == "c1.mp4"
    window.radial.dismiss()


def test_details_panel_actions_send_to_and_pin(app, window, clips, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    c, dp = window.canvas, window.details_panel
    window.resize(1400, 800)
    window.set_details_open(True)
    window.load([str(clips / "c2.mp4")])
    assert _wait(app, lambda: len(c._layout_tiles) == 1)
    window._make_current(("tile", c.tiles[0]))
    path = c.tiles[0].entry.path
    # Delete works with deleting off in Settings: it asks to turn it on first.
    from PySide6.QtWidgets import QMessageBox
    from mosaicplayer import window as window_module
    assert dp.delete_button.isVisible() and dp.delete_button.isEnabled()
    assert "off in Settings" in dp.delete_button.toolTip()
    deleted, answers = [], [QMessageBox.No, QMessageBox.Yes]
    monkeypatch.setattr(window, "delete_from_disk", deleted.append)  # its own tests elsewhere
    monkeypatch.setattr(window_module.QMessageBox, "question", lambda *a, **k: answers.pop(0))
    dp.delete_button.click()  # No: nothing happens
    assert deleted == [] and not window.cfg.allow_disk_delete
    dp.delete_button.click()  # Yes: turned on, then the usual confirmed delete
    assert deleted == [[path]] and window.cfg.allow_disk_delete
    assert window.disk_delete_action.isVisible() or window.disk_delete_action.isEnabled()
    # The ring has Delete too.
    ring_keys = [i.key for i in window._file_ring_items([path])]
    assert ring_keys[-1] == "delete"
    window._file_ring_items([path])[-1].run(Qt.NoModifier)
    assert deleted == [[path], [path]]
    # Only what the panel asks for below (the real move is tested elsewhere).
    dp.send_requested.disconnect(window.send_paths)
    # Pin a folder: it becomes destination 1, with its key on the row.
    folder = tmp_path / "Pinned"
    folder.mkdir()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **k: str(folder))
    try:
        dp.pin_button.click()
        assert [d.path for d in window.destinations] == [str(folder)]
        row = dp._dest_buttons[0]
        assert row.badge.text() == "Ctrl+1"
        sent = []
        dp.send_requested.connect(lambda *a: sent.append(a))
        row.click()
        dp.copy_mode.click()  # Copy: the keys and the line follow
        assert row.badge.text() == "Ctrl+Shift+1" and dp.send_line.text().startswith("Copy")
        row.click()
        assert sent == [([path], 0, False), ([path], 0, True)]
        dp.advance.click()
        assert window.cfg.advance_after_move is False
    finally:
        settings_file.write_section("destinations", {})


def test_panel_widths_persist_reset_and_hide_in_full_screen(app, window):
    from mosaicplayer.winmode import FULLSCREEN, NORMAL
    s, c, dp, body = window.sidebar, window.canvas, window.details_panel, window.body
    window.resize(1400, 800)
    window.set_details_open(True)
    pump(app, 0.3)
    # Drag the divider: the width is kept, within 240-400 px.
    handle = body.handle(3)
    body.moveSplitter(handle.pos().x() - 200, 3)
    pump(app, 0.1)
    assert dp.width() == window.cfg.details_width == 400
    window.set_details_open(False)
    pump(app, 0.2)
    assert c.width() == window.width() - s.width() - body.handleWidth()  # no gap
    window.set_details_open(True)
    pump(app, 0.2)
    assert dp.width() == 400
    # Double-click the divider: back to the first width.
    _mouse(body.handle(3), "double", QPointF(1, 50), Qt.LeftButton, Qt.LeftButton)
    pump(app, 0.2)
    assert dp.width() == window.cfg.details_width == 300
    # Chevron tabs on the wall's edges point the way the panel will move.
    assert window.details_tab.pointing() == "right" and window.library_tab.pointing() == "left"
    assert window.details_tab.x() + window.details_tab.width() == c.width()
    window.details_tab.clicked.emit()
    pump(app, 0.2)
    assert not dp.isVisible() and window.details_tab.pointing() == "left"
    window.details_tab.clicked.emit()
    pump(app, 0.2)
    # Full screen hides both panels and keeps their saved state; leaving restores them.
    window.set_mode(FULLSCREEN)
    assert _wait(app, lambda: window.isFullScreen())
    assert not s.isVisible() and not dp.isVisible()
    assert window.cfg.library_open and window.cfg.details_open
    assert window.footer.isVisible()
    window.set_mode(NORMAL)
    assert _wait(app, lambda: not window.isFullScreen())
    pump(app, 0.3)
    assert s.isVisible() and dp.isVisible() and dp.width() == 300
    # The setting off: full screen keeps them.
    window.cfg.hide_panels_fullscreen = False
    window.set_mode(FULLSCREEN)
    assert _wait(app, lambda: window.isFullScreen())
    assert s.isVisible() and dp.isVisible()
    window.set_mode(NORMAL)
    assert _wait(app, lambda: not window.isFullScreen())


def _menu_texts(menu):
    return [a.text() if not a.isSeparator() or a.text() else "-" for a in menu.actions()]


def test_full_menus_for_a_tile_and_a_library_file(app, window, talks, media, monkeypatch):
    """Plan 2.15: the tile menu's items in order, each doing what it says; the
    library file menu; right-click makes that file the current one."""
    c, s = window.canvas, window.sidebar
    window.resize(1400, 800)
    window.load([str(talks / "t0.mp4"), str(media / "still.jpg")])
    assert _wait(app, lambda: len(c._layout_tiles) == 2 and all(t.aspect_known for t in c.tiles))
    video, still = c.tiles
    menus = []
    monkeypatch.setattr(window, "_show_menu", lambda menu, where: menus.append(menu))
    window.classic_menu(video, QPoint(5, 5))
    menu = menus.pop()
    texts = _menu_texts(menu)
    assert texts[0] == "t0"  # the caption
    tile_part = texts[1:texts.index("Delete file…\tShift+Del") + 1]
    assert tile_part == ["Pause\tSpace", "Previous file\tP", "Next file\tN", "Unmute\tM",
                         "When it ends", "Reset zoom\t0", "Enhance\tE", "Move to", "Copy to",
                         "Show in Explorer\tCtrl+E", "Copy path", "More", "-",
                         "Close tile\tDel", "Delete file…\tShift+Del"]
    acts = {a.text(): a for a in menu.actions()}
    assert not acts["Reset zoom\t0"].isEnabled()  # at fit
    assert window.details_current().path == video.entry.path  # right-click made it current
    # When it ends: the tile's own choice is marked, and choosing one sets it.
    ends = {a.text(): a for a in acts["When it ends"].menu().actions()}
    assert list(ends) == ["Loop", "Next file", "Stop"]
    assert sum(a.isChecked() for a in ends.values()) <= 1
    ends["Stop"].trigger()
    assert video.end_action == "stop"
    # Move to / Copy to list the destinations with their hotkeys.
    from mosaicplayer import destinations
    monkeypatch.setattr(window, "destinations", [destinations.Destination("Keep", str(talks))])
    window.classic_menu(video, QPoint(5, 5))
    acts = {a.text(): a for a in menus.pop().actions()}
    assert acts["Move to"].menu().actions()[0].text() == "Keep\tCtrl+1"
    assert acts["Copy to"].menu().actions()[0].text() == "Keep\tCtrl+Shift+1"
    # Each action does its job.
    acts["Pause\tSpace"].trigger()
    assert _wait(app, lambda: video.paused)
    revealed, deleted = [], []
    from mosaicplayer import window as window_module
    monkeypatch.setattr(window_module, "reveal_in_explorer", revealed.append)
    monkeypatch.setattr(window, "delete_files", deleted.append)
    copied = []
    monkeypatch.setattr(window_module, "_copy", copied.append)  # not your real clipboard
    acts["Show in Explorer\tCtrl+E"].trigger()
    acts["Copy path"].trigger()
    acts["Delete file…\tShift+Del"].trigger()
    assert revealed == [video.entry.path] and deleted == [[video.entry.path]]
    assert copied == [video.entry.path]
    acts["Next file\tN"].trigger()
    assert _wait(app, lambda: os.path.basename(video.entry.path) == "t1.mp4")
    acts["Previous file\tP"].trigger()
    assert _wait(app, lambda: os.path.basename(video.entry.path) == "t0.mp4")
    # An image: no play/pause, mute or "when it ends".
    window.classic_menu(still, QPoint(5, 5))
    texts = _menu_texts(menus.pop())
    assert texts[0] == "still" and texts[1] == "Previous file\tP"
    assert not any(t.startswith(("Pause", "Play", "Mute", "Unmute", "When it ends")) for t in texts)
    acts = None
    # Close tile (undoable).
    window.classic_menu(still, QPoint(5, 5))
    {a.text(): a for a in menus.pop().actions()}["Close tile\tDel"].trigger()
    assert c.tiles == [video]
    window.undo()
    assert len(c.tiles) == 2
    # The library file menu: Add to wall (off when open), Move/Copy to, Explorer,
    # Copy path, Delete file last of the file's items.
    s.add_root(str(talks))
    s.show_location(str(talks))
    assert _wait(app, lambda: len([i for i in s.model.rows if i.path.endswith(".mp4")]) == 10)
    rows = {os.path.basename(i.path): i for i in s.model.rows}
    lib = []
    monkeypatch.setattr(s, "_show_menu", lambda menu, where: lib.append(menu))
    s._full_file_menu([rows["t0.mp4"]], QPoint(5, 5))
    texts = _menu_texts(lib[-1])
    acts = {a.text(): a for a in lib[-1].actions()}
    assert not acts["Add to wall\tEnter"].isEnabled()  # already on the wall
    for name in ("Move to", "Copy to", "Show in Explorer", "Copy path"):
        assert any(t.startswith(name) for t in texts), name
    file_part = texts[:texts.index("Delete file…\tShift+Del") + 1]
    assert file_part[-1] == "Delete file…\tShift+Del" and texts[len(file_part)] == "-"
    s._full_file_menu([rows["t7.mp4"]], QPoint(5, 5))
    acts = {a.text(): a for a in lib[-1].actions()}
    assert acts["Add to wall\tEnter"].isEnabled()
    # Delete asks first (deleting is off: "turn it on?" is answered No here).
    asked, lib_deleted = [], []
    s.delete_requested.connect(lib_deleted.append)
    monkeypatch.setattr(window_module.QMessageBox, "question",
                        lambda *a, **k: asked.append(a) or window_module.QMessageBox.No)
    acts["Delete file…\tShift+Del"].trigger()
    assert lib_deleted == [[rows["t7.mp4"].path]] and (asked or deleted[-1] == lib_deleted[0])
    assert os.path.exists(rows["t7.mp4"].path)
    acts["Add to wall\tEnter"].trigger()
    assert _wait(app, lambda: len(c.tiles) == 3)
    c.remove_tiles(list(c.tiles))


def test_favorite_in_the_ring_tags_the_file(app, window, talks):
    path = str(talks / "t3.mp4")

    def item():
        return next(i for i in window._file_ring_items([path]) if i.key == "favorite")

    assert item().label == "Favorite" and not window.is_favorite([path])
    item().run(Qt.NoModifier)
    assert window.is_favorite([path]) and window.library_db.tags_of(path) == ["Favorite"]
    assert item().label == "Unfavorite" and item().icon == "star-filled"
    # Favorites: the favourite files first (the Favorite tag), and the tag tops every list.
    from mosaicplayer.sidebar import ROLE_COUNT
    s, db = window.sidebar, window.library_db
    db.edit_tags([str(talks / "t1.mp4")], add=["aardvark"])
    s.refresh_db()
    assert [t.name for t in db.tags()] == ["Favorite", "aardvark"]
    tops = {s.tree.topLevelItem(i).text(0): s.tree.topLevelItem(i)
            for i in range(s.tree.topLevelItemCount())}
    fav_row = tops["Favorites"].child(0)
    assert fav_row.text(0) == "Favorite files" and fav_row.data(0, ROLE_COUNT) == 1
    tags = tops["Tags"]
    assert [tags.child(i).text(0) for i in range(tags.childCount())] == ["aardvark"]
    # Open it: the favourite files, and a pill with ✕ that goes back to the folder.
    s.add_root(str(talks))
    s.show_location(str(talks))
    assert _wait(app, lambda: len(s.model.rows) == 10)
    assert not s.close_view_button.isVisible()
    fav_row = s.tree.topLevelItem(0).child(0)  # (the tree was rebuilt)
    s.tree.setCurrentItem(fav_row)
    assert _wait(app, lambda: [os.path.basename(r.path) for r in s.model.rows] == ["t3.mp4"])
    assert s.close_view_button.isVisible() and s.title.text() == "Favorite files"
    s.close_view_button.click()
    assert s.location == str(talks) and not s.close_view_button.isVisible()
    assert _wait(app, lambda: len(s.model.rows) == 10)
    item().run(Qt.NoModifier)
    assert not window.is_favorite([path]) and window.library_db.tags_of(path) == []


def test_folders_have_no_box_behind_them(app, window, talks):
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtWidgets import QStyleOptionViewItem
    s = window.sidebar
    (talks / "sub").mkdir()
    s.add_root(str(talks))
    s.show_location(str(talks))
    assert _wait(app, lambda: {"folder", "video"} <= {r.kind for r in s.model.rows})
    pump(app, 0.5)  # (the listing settles: no refresh between finding a row and painting it)
    assert {"folder", "video"} <= {r.kind for r in s.model.rows}
    d = s.delegate
    size = d.cell_size()
    for kind in ("folder", "video"):
        row = next(i for i, r in enumerate(s.model.rows) if r.kind == kind)
        image = QImage(size, QImage.Format_ARGB32)
        image.fill(0)
        option = QStyleOptionViewItem()
        option.rect = QRect(0, 0, size.width(), size.height())
        option.font = s.grid.font()
        p = QPainter(image)
        d.paint(p, option, s.model.index(row, 0))
        p.end()
        corner = image.pixelColor(12, 12)  # inside the thumbnail box, outside the folder
        assert (corner.alpha() == 0) == (kind == "folder"), kind


def test_library_keeps_its_scroll_position_when_the_list_refreshes(app, window, tmp_path):
    """Refreshes (a changed folder, its subfolders listed again, a re-sort) must
    not jump the library back to the top or leave it half laid out."""
    s = window.sidebar
    window.resize(1400, 800)
    big = tmp_path / "big"
    big.mkdir()
    (big / "Sub").mkdir()
    for i in range(600):
        (big / f"v{i:03}.mp4").write_bytes(b"")
    s.add_root(str(big))
    s.show_location(str(big))
    assert _wait(app, lambda: len(s.model.rows) == 601, timeout=10)
    pump(app, 0.5)
    for view in (s.grid, s.table):
        if not view.isVisible():
            continue
        bar = view.verticalScrollBar()
        assert bar.maximum() > 0
        bar.setValue(bar.maximum() // 2)
        pump(app, 0.2)
        mark = bar.value()
        s.model.set_folders([str(big / "Sub")])  # the subfolders listed again
        pump(app, 0.3)
        assert abs(bar.value() - mark) <= 2, ("subfolders", bar.value(), mark)
        items = s.model.items
        s._list(keep=True)  # the folder changed on disk (another program touched it)
        assert _wait(app, lambda: s.status.text() != "Listing…", timeout=10)
        pump(app, 0.5)
        assert abs(bar.value() - mark) <= 2, ("relist", bar.value(), mark)
        assert s.model.items is items  # nothing changed: the rows were left alone
        (big / "v999.mp4").write_bytes(b"")  # a real change is picked up
        s._list(keep=True)
        assert _wait(app, lambda: len(s.model.rows) == 602, timeout=10)
        pump(app, 0.3)
        assert abs(bar.value() - mark) <= 2, ("changed", bar.value(), mark)
        (big / "v999.mp4").unlink()
        s._list(keep=True)
        assert _wait(app, lambda: len(s.model.rows) == 601, timeout=10)
        s.model.apply()  # a re-sort once details arrive
        pump(app, 0.3)
        assert abs(bar.value() - mark) <= 2, ("apply", bar.value(), mark)


def _wheel_scroll(app, view, notches, seconds=2.0):
    """Wheel down ``notches`` times over ``seconds``; returns the scroll values seen."""
    from PySide6.QtGui import QWheelEvent
    vp = view.viewport()
    at = QPointF(vp.width() / 2, vp.height() / 2)
    seen = []
    for _ in range(notches):
        event = QWheelEvent(at, QPointF(vp.mapToGlobal(at.toPoint())), QPoint(0, 0),
                            QPoint(0, -120), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase,
                            False)
        app.sendEvent(vp, event)
        pump(app, seconds / notches)
        seen.append(view.verticalScrollBar().value())
    return seen


@pytest.mark.parametrize("mode", ["playback", "browse"])
def test_wheel_scrolling_the_library_only_goes_down(app, window, tmp_path, clips, mode):
    """Thumbnails and details arrive while you scroll: the list must not jump back."""
    from mosaicplayer import browse
    s = window.sidebar
    window.resize(1400, 800)
    lots = tmp_path / "lots"
    lots.mkdir()
    for i in range(240):
        shutil.copy(clips / f"c{i % 6}.mp4", lots / f"clip {i:03}.mp4")
    s.add_root(str(lots))
    s.show_location(str(lots))
    if mode == "browse":
        window.set_app_mode(browse.BROWSE)
    assert _wait(app, lambda: len(s.model.rows) == 240, timeout=10)
    pump(app, 0.5)
    seen = _wheel_scroll(app, s.grid, 25, seconds=5.0)
    drops = [(a, b) for a, b in zip(seen, seen[1:]) if b < a]
    assert seen[-1] > 0 and not drops, seen
    if mode == "browse":
        window.set_app_mode(browse.PLAYBACK)


def test_library_wheel_glides_part_of_a_row_per_notch(app, window, tmp_path, clips):
    from mosaicplayer import browse
    from PySide6.QtGui import QWheelEvent
    s = window.sidebar
    window.resize(1400, 800)
    lots = tmp_path / "glide"
    lots.mkdir()
    for i in range(60):
        shutil.copy(clips / f"c{i % 6}.mp4", lots / f"clip {i:03}.mp4")
    s.add_root(str(lots))
    s.show_location(str(lots))
    window.set_app_mode(browse.BROWSE)  # the big thumbnails
    assert _wait(app, lambda: len(s.model.rows) == 60, timeout=10)
    pump(app, 0.5)
    bar, vp = s.grid.verticalScrollBar(), s.grid.viewport()
    row = s.grid.gridSize().height()
    at = QPointF(vp.width() / 2, vp.height() / 2)

    def notch():
        app.sendEvent(vp, QWheelEvent(at, QPointF(vp.mapToGlobal(at.toPoint())), QPoint(0, 0),
                                      QPoint(0, -120), Qt.NoButton, Qt.NoModifier,
                                      Qt.NoScrollPhase, False))
    start = bar.value()
    notch()
    target = s._smooth[0].target
    assert target is not None and bar.value() < target  # it hasn't jumped: it glides there
    assert _wait(app, lambda: bar.value() == target)  # (later if thumbnails keep the UI busy)
    moved = bar.value() - start
    assert 0 < moved < row  # part of a row, not three rows
    notch()
    notch()  # quick notches add up
    assert _wait(app, lambda: abs(bar.value() - start - 3 * moved) <= 2)
    window.set_app_mode(browse.PLAYBACK)


def test_a_drag_highlights_the_folder_it_would_land_in(app, window, talks):
    from PySide6.QtGui import QDragEnterEvent, QDragLeaveEvent, QDragMoveEvent
    from mosaicplayer.sidebar import DRAG_THUMB, drag_picture
    s = window.sidebar
    window.resize(1400, 800)
    (talks / "sorted").mkdir()
    s.add_root(str(talks))
    s.show_location(str(talks))
    assert _wait(app, lambda: {"folder", "video"} <= {r.kind for r in s.model.rows})
    pump(app, 0.5)
    rows = s.model.rows
    folder = next(i for i, r in enumerate(rows) if r.kind == "folder")
    video = next(i for i, r in enumerate(rows) if r.kind == "video")
    mime = s.model.mimeData([s.model.index(video, 0)])
    vp = s.grid.viewport()
    over = QPointF(s.grid.visualRect(s.model.index(folder, 0)).center())
    away = QPointF(s.grid.visualRect(s.model.index(video, 0)).center())

    def move(view, at):
        vp = view.viewport()
        app.sendEvent(vp, QDragEnterEvent(at.toPoint(), Qt.CopyAction | Qt.MoveAction, mime,
                                          Qt.LeftButton, Qt.NoModifier))
        app.sendEvent(vp, QDragMoveEvent(at.toPoint(), Qt.CopyAction | Qt.MoveAction, mime,
                                         Qt.LeftButton, Qt.NoModifier))
    move(s.grid, over)
    assert s.grid.drop_target == (folder, "Move here")  # same drive: a move
    assert not s.grid.showDropIndicator()  # the highlight instead of Qt's outline
    image = vp.grab().toImage()
    corner = s.grid.visualRect(s.model.index(folder, 0)).topLeft() + QPoint(6, 6)
    tint = image.pixelColor(corner * vp.devicePixelRatioF())
    assert tint.blue() > tint.red() + 40  # filled with the accent
    move(s.grid, away)  # over a file: no folder to land in
    assert s.grid.drop_target is None
    move(s.grid, over)
    app.sendEvent(vp, QDragLeaveEvent())
    assert s.grid.drop_target is None
    # The tree's folders light up the same way.
    tree = s.tree
    row = next(it for it in (tree.topLevelItem(tree.topLevelItemCount() - 1).child(i)
                             for i in range(tree.topLevelItem(tree.topLevelItemCount() - 1)
                                            .childCount()))
               if it.data(0, Qt.UserRole + 1) == str(talks / "sorted")
               or it.data(0, Qt.UserRole + 1) == str(talks))
    move(tree, QPointF(tree.visualItemRect(row).center()))
    assert tree.drop_item is not None and tree.drop_item[0] is row
    app.sendEvent(tree.viewport(), QDragLeaveEvent())
    assert tree.drop_item is None
    # The drag's own picture is small (it sits beside the pointer), with a count.
    pic = drag_picture(None, 3)
    assert pic.width() <= DRAG_THUMB.width() + 12 and pic.height() <= DRAG_THUMB.height() + 12


def test_videos_dragged_from_the_library_land_on_the_wall(app, window, talks):
    from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
    s, c = window.sidebar, window.canvas
    window.resize(1400, 800)
    s.add_root(str(talks))
    s.show_location(str(talks))
    assert _wait(app, lambda: len(s.model.rows) == 10)
    rows = [s.model.row_of_path(str(talks / n)) for n in ("t2.mp4", "t5.mp4")]
    mime = s.model.mimeData([s.model.index(r, 0) for r in rows])  # what the library's drag carries
    at = c.mapTo(window, c.rect().center())  # over the wall (the window takes the drop)
    actions = Qt.CopyAction | Qt.MoveAction
    enter = QDragEnterEvent(at, actions, mime, Qt.LeftButton, Qt.NoModifier)
    app.sendEvent(window, enter)
    move = QDragMoveEvent(at, actions, mime, Qt.LeftButton, Qt.NoModifier)
    app.sendEvent(window, move)
    assert enter.isAccepted() and move.isAccepted()
    app.sendEvent(window, QDropEvent(QPointF(at), actions, mime, Qt.LeftButton, Qt.NoModifier))
    assert _wait(app, lambda: sorted(os.path.basename(t.entry.path) for t in c.tiles)
                 == ["t2.mp4", "t5.mp4"])
    assert os.path.exists(talks / "t2.mp4")  # added, never moved


def test_browse_footer_volume_reaches_the_preview_and_subfolders_show_when_on(app, window,
                                                                             talks):
    from mosaicplayer import browse
    s = window.sidebar
    window.resize(1600, 900)
    (talks / "Inner").mkdir()
    shutil.copy(talks / "t1.mp4", talks / "Inner" / "deep.mp4")
    s.add_root(str(talks))
    s.show_location(str(talks))
    assert _wait(app, lambda: len(s.model.rows) == 11)
    window.set_app_mode(browse.BROWSE)
    s.grid.setCurrentIndex(s.model.index(s.model.row_of_path(str(talks / "t3.mp4")), 0))
    pv = window.preview
    assert _wait(app, lambda: pv.path == str(talks / "t3.mp4") and pv.canvas.tiles)
    tile = pv.canvas.tiles[0]
    # The footer's volume slider (its popup's widget, not shown), a quarter of the
    # way up: the preview's level.
    from mosaicplayer.footer import VolumePopup
    pop = VolumePopup(window.canvas.master)
    r = pop.track_rect()
    at = QPointF(r.center().x(), r.bottom() - r.height() * 0.25)
    _mouse(pop, "press", at, Qt.LeftButton, Qt.LeftButton)
    _mouse(pop, "release", at, Qt.NoButton, Qt.LeftButton)
    assert abs(pv.canvas.master.volume - 0.25) < 0.05
    assert abs(tile._effective_volume() - window.canvas.master.volume * tile.entry.volume) < 0.01
    mute = pop.mute_rect().center()
    _mouse(pop, "press", mute, Qt.LeftButton, Qt.LeftButton)
    assert pv.canvas.master.muted and tile._silent()
    _mouse(pop, "press", mute, Qt.LeftButton, Qt.LeftButton)
    assert not pv.canvas.master.muted
    pop.deleteLater()
    window.canvas.master.set_volume(1.0)
    window.set_app_mode(browse.PLAYBACK)
    # Include subfolders: when on, the status and the button say so.
    s.subfolders.click()
    assert window.cfg.library_subfolders
    assert _wait(app, lambda: any(i.name == "deep.mp4" for i in s.model.rows))
    assert "subfolders" in s.status.text() and "only this folder" in s.subfolders.toolTip()
    s.subfolders.click()
    assert not window.cfg.library_subfolders
    assert _wait(app, lambda: not any(i.name == "deep.mp4" for i in s.model.rows))
    assert "subfolders" not in s.status.text()


def test_the_dice_adds_one_to_four_random_videos_from_the_library(app, window, talks,
                                                                  tmp_path, monkeypatch):
    from mosaicplayer import browse, sidebar as sidebar_module
    c, s, f = window.canvas, window.sidebar, window.footer
    menus = []
    monkeypatch.setattr(sidebar_module.Sidebar, "_show_menu",
                        lambda self, menu, where: menus.append(menu))
    s.add_root(str(talks))
    s.show_location(str(talks))
    assert _wait(app, lambda: len(s.model.rows) == 10)
    assert "dice" not in f.controls()  # not in the dock: at the bottom of each pane
    window.set_app_mode(browse.BROWSE)
    s.dice_button.click()  # a menu: how many
    assert [a.text() for a in menus[-1].actions()] == [
        "1 random video", "2 random videos", "3 random videos", "4 random videos"]
    menus[-1].actions()[1].trigger()  # two, from Browse: back to the wall
    assert window.app_mode == browse.PLAYBACK
    assert _wait(app, lambda: len(c.tiles) == 2)
    c.remove_tiles(list(c.tiles))
    s.dice_button.click()
    menus[-1].actions()[3].trigger()
    assert _wait(app, lambda: len(c.tiles) == 4)
    first = {t.entry.path for t in c.tiles}
    assert first <= {str(talks / n) for n in os.listdir(talks)}
    picks = window.feeling_lucky()  # never one that is already on the wall
    assert len(picks) == 4 and not set(picks) & first
    assert _wait(app, lambda: len(c.tiles) == 8)
    c.remove_tiles(list(c.tiles))  # (Close all would ask first)
    # The second pane's dice picks from that pane's folder, not the first's.
    other = tmp_path / "other"
    other.mkdir()
    shutil.copy(talks / "t0.mp4", other / "x0.mp4")
    shutil.copy(talks / "t1.mp4", other / "x1.mp4")
    s.set_split(True)
    s.pane.show_location(str(other))
    assert _wait(app, lambda: len(s.pane.model.rows) == 2)
    s.pane.dice_button.click()
    menus[-1].actions()[3].trigger()  # four asked, two there
    assert _wait(app, lambda: len(c.tiles) == 2)
    assert {t.entry.path for t in c.tiles} == {str(other / "x0.mp4"), str(other / "x1.mp4")}
    c.remove_tiles(list(c.tiles))
    s.set_split(False)


def test_footer_tags_button_shows_and_ticks_the_current_files_tags(app, window, talks):
    from PySide6.QtCore import Qt as _Qt
    from mosaicplayer import tagui
    c, f, db = window.canvas, window.footer, window.library_db
    path = str(talks / "t0.mp4")
    db.edit_tags([str(talks / "t1.mp4")], add=["panel"])  # a tag in the library
    window.load([path])
    assert _wait(app, lambda: c.tiles and c.tiles[0].frames_drawn)
    window._make_current(("tile", c.tiles[0]))
    assert f.tag_names == [] and f.tags_text() == "No tags"
    k = f.controls()
    assert k["volume"].right() < k["tags"].left() < k["tags"].right() < k["clear"].left()
    window.tagging.add_tags([path], ["keynote"])
    assert f.tag_names == ["keynote"]  # follows the change
    # The checklist (not shown): every tag, the file's own ticked first.
    picker = tagui.TagPicker(window.tagging, window._tag_paths())
    rows = {picker.list.item(i).text(): picker.list.item(i) for i in range(picker.list.count())}
    assert picker.list.item(0).text() == "keynote"
    assert rows["keynote"].checkState() == _Qt.Checked
    assert rows["panel"].checkState() == _Qt.Unchecked
    rows["panel"].setCheckState(_Qt.Checked)  # a tick applies at once
    assert sorted(f.tag_names) == ["keynote", "panel"]
    rows["keynote"].setCheckState(_Qt.Unchecked)
    assert f.tag_names == ["panel"]
    picker.entry.setText("brand new")
    picker.add_from_entry()  # a new tag, made and ticked
    assert sorted(f.tag_names) == ["brand new", "panel"]
    window.undo()  # each tick was one step
    assert f.tag_names == ["panel"]
    picker.deleteLater()
    window._details_from = ("none", None)
    window._sync_tag_button()
    assert f.tag_names is None and f.tags_text() == "Tags"
    c.remove_tiles(list(c.tiles))


def test_saved_walls_keep_the_wall_and_bring_it_back(app, window, talks, monkeypatch):
    from mosaicplayer import walls
    from mosaicplayer import sidebar as sidebar_module
    from mosaicplayer import window as window_module
    c, s = window.canvas, window.sidebar
    for name, path in walls.list_walls():  # (DIVA_CONFIG_DIR: the test's own folder)
        os.remove(path)
    window._sync_walls()
    first = [str(talks / f"t{i}.mp4") for i in range(3)]
    window.load(first)
    assert _wait(app, lambda: len(c.tiles) == 3)
    c.tiles[0].entry.size_weight = 2.0  # a bigger tile: kept with the wall
    window.cfg.gap = 6
    monkeypatch.setattr(window, "_ask_name", lambda *a: ("Keynotes", True))
    window.wall_action("save", "")
    saved = walls.path_for("Keynotes")
    assert os.path.isfile(saved) and s.walls == [("Keynotes", saved)]
    # The section lists it; a click on it opens it.
    group = next(s.tree.topLevelItem(i) for i in range(s.tree.topLevelItemCount())
                 if s.tree.topLevelItem(i).text(0) == "Saved walls")
    texts = [group.child(i).text(0) for i in range(group.childCount())]
    assert texts == ["Keynotes", "Save current wall…"]
    opened = []
    s.wall_action.connect(lambda action, path: opened.append((action, path)))
    s._tree_clicked(group.child(0))
    assert opened[-1] == ("open", saved)
    # Something else on the wall, then the saved one back: files, size, layout.
    c.remove_tiles(list(c.tiles))
    window.cfg.gap = 0
    window.load([str(talks / "t9.mp4")])
    assert _wait(app, lambda: len(c.tiles) == 1)
    window.open_wall(saved)
    assert _wait(app, lambda: [t.entry.path for t in c.tiles] == first)
    assert c.tiles[0].entry.size_weight == 2.0 and window.cfg.gap == 6
    window.undo()  # the wall before it comes back
    assert _wait(app, lambda: [t.entry.path for t in c.tiles] == [str(talks / "t9.mp4")])
    assert window.cfg.gap == 0
    # Rename and delete.
    monkeypatch.setattr(window, "_ask_name", lambda *a: ("Best of", True))
    window.wall_action("rename", saved)
    assert [n for n, _ in s.walls] == ["Best of"]
    deleted = []
    monkeypatch.setattr(window_module.trash, "recycle",
                        lambda p: deleted.append(p) or os.remove(p))
    window.wall_action("delete", walls.path_for("Best of"))
    assert s.walls == [] and deleted
    assert sidebar_module.SAVE_WALL.startswith(sidebar_module.GROUP)
    c.remove_tiles(list(c.tiles))


def test_adding_videos_and_the_dice_are_undoable(app, window, talks, monkeypatch):
    c, s = window.canvas, window.sidebar
    c.remove_tiles(list(c.tiles))
    window.load([str(talks / "t0.mp4"), str(talks / "t1.mp4")])
    assert _wait(app, lambda: len(c.tiles) == 2)
    assert window.history.undo_label() == "Added 2 videos"
    window.undo()
    assert not c.tiles
    window.redo()  # Ctrl+Shift+Z: back, in their places
    assert [t.entry.path for t in c.tiles] == [str(talks / "t0.mp4"), str(talks / "t1.mp4")]
    s.add_root(str(talks))
    s.show_location(str(talks))
    assert _wait(app, lambda: len(s.model.rows) == 10)
    picks = window.feeling_lucky(3)
    assert len(picks) == 3 and len(c.tiles) == 5
    assert window.history.undo_label() == "Added 3 random videos"
    window.undo()  # the roll goes; the two from before stay
    assert len(c.tiles) == 2
    assert "Ctrl+Shift+Z" in [s.toString() for s in window.redo_action.shortcuts()]
    assert "dice" not in window.footer.controls()  # it lives in the library now
    menus = []
    monkeypatch.setattr(window, "_show_menu", lambda menu, where: menus.append(menu))
    window.show_layout_menu()
    assert menus == [window.layout_menu]
    c.remove_tiles(list(c.tiles))


def test_browse_wheel_zooms_the_top_two_thirds_scrubs_the_bottom_and_keeps_the_file(app, window,
                                                                                     talks):
    from mosaicplayer import browse
    s, pv = window.sidebar, window.preview
    window.resize(1400, 800)
    s.add_root(str(talks))
    s.show_location(str(talks))
    assert _wait(app, lambda: len(s.model.rows) == 10)
    window.set_app_mode(browse.BROWSE)
    s.grid.setCurrentIndex(s.model.index(s.model.row_of_path(str(talks / "t1.mp4")), 0))
    assert _wait(app, lambda: pv.path == str(talks / "t1.mp4") and pv.canvas.tiles
                 and pv.canvas.tiles[0].frames_drawn)  # a tall video: black either side
    c = pv.canvas
    tile = c.tiles[0]
    vr = c.video_rect(tile)
    c.hide_bar()
    seeks = []
    tile.seek = seeks.append
    # The bottom third of the preview scrubs: over the black and over the picture
    low = c.height() * 0.8
    _wheel(c, QPointF(vr.left() / 2, low), dy=-120)
    _wheel(c, QPointF(vr.center().x(), low), dy=120)
    pump(app, 0.3)
    assert seeks == [-5, 5] and not tile.zoomed
    # The top two thirds zoom (over the black too), and the file never changes
    _wheel(c, QPointF(vr.left() / 2, c.height() * 0.3), dy=-120)
    _wheel(c, QPointF(vr.center().x(), c.height() * 0.3), dy=120)
    pump(app, 0.3)
    assert tile.zoomed and seeks == [-5, 5]
    assert pv.path == str(talks / "t1.mp4")
    del tile.seek
    window.set_app_mode(browse.PLAYBACK)


def test_browse_click_on_a_gif_or_image_goes_to_the_next_file(app, window, media):
    from mosaicplayer import browse
    s, pv = window.sidebar, window.preview
    s.add_root(str(media))
    s.show_location(str(media))
    assert _wait(app, lambda: any(i.path.endswith("still.jpg") for i in s.model.rows))
    window.set_app_mode(browse.BROWSE)
    paths = [i.path for i in s.model.rows]
    for name in ("anim.gif", "still.jpg"):
        here = str(media / name)
        s.grid.setCurrentIndex(s.model.index(s.model.row_of_path(here), 0))
        assert _wait(app, lambda: pv.path == here and pv.canvas.tiles
                     and pv.canvas.tiles[0].frames_drawn)
        c = pv.canvas
        _click(app, c, c.video_rect(c.tiles[0]).center())
        at = paths.index(here)
        if at + 1 < len(paths):  # the library's next file
            assert _wait(app, lambda: pv.path == paths[at + 1])
    # A video still pauses on a click.
    clip = str(media / "clip 2.mp4")
    s.grid.setCurrentIndex(s.model.index(s.model.row_of_path(clip), 0))
    assert _wait(app, lambda: pv.path == clip and pv.canvas.tiles
                 and pv.canvas.tiles[0].frames_drawn)
    c = pv.canvas
    _click(app, c, c.video_rect(c.tiles[0]).center())
    pump(app, 0.3)
    assert pv.path == clip and c.tiles[0].paused
    window.set_app_mode(browse.PLAYBACK)


def test_browse_delete_shows_the_next_file(app, window, talks, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from mosaicplayer import browse, trash
    s, pv = window.sidebar, window.preview
    gone = []

    def recycle(p):  # stands in for the Recycle Bin: the file must be free by now
        os.remove(p)
        gone.append(os.path.basename(p))

    monkeypatch.setattr(trash, "recycle", recycle)
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.Yes)
    window.cfg.allow_disk_delete = True
    window._settings_changed()
    s.add_root(str(talks))
    s.show_location(str(talks))
    assert _wait(app, lambda: len(s.model.rows) == 10)
    window.set_app_mode(browse.BROWSE)
    try:
        for name, following in (("t3.mp4", "t4.mp4"), ("t9.mp4", "t8.mp4")):  # last: the one before
            here = str(talks / name)
            s.grid.setCurrentIndex(s.model.index(s.model.row_of_path(here), 0))
            assert _wait(app, lambda: pv.path == here and pv.canvas.tiles
                         and pv.canvas.tiles[0].frames_drawn)
            window.delete_files([here])
            assert _wait(app, lambda: name in gone)
            assert _wait(app, lambda: pv.path == str(talks / following))
            assert s.current_item().path == str(talks / following)
    finally:
        window.cfg.allow_disk_delete = False
        window._settings_changed()
        window.set_app_mode(browse.PLAYBACK)


def test_f_in_browse_finds_the_previewed_file_in_the_library(app, window, talks, monkeypatch):
    from PySide6.QtGui import QKeySequence
    from mosaicplayer import browse
    s, pv = window.sidebar, window.preview
    f_actions = [a for a in window.actions() if QKeySequence("F") in a.shortcuts()]
    assert len(f_actions) == 1 and f_actions[0] is not window.fullscreen_action
    s.add_root(str(talks))
    s.show_location(str(talks))
    assert _wait(app, lambda: len(s.model.rows) == 10)
    window.set_app_mode(browse.BROWSE)
    here = str(talks / "t7.mp4")
    s.grid.setCurrentIndex(s.model.index(s.model.row_of_path(here), 0))
    assert _wait(app, lambda: pv.path == here)
    s.grid.selectionModel().clearSelection()
    s.grid.scrollToTop()
    pv.canvas.setFocus()
    f_actions[0].trigger()
    assert s.selected_paths() == [here]
    assert s.current_item().path == here and pv.path == here  # the same file, not reloaded
    assert s._view().visualRect(s.model.index(s.model.row_of_path(here), 0)).intersects(
        s._view().viewport().rect())  # in sight
    window.set_app_mode(browse.PLAYBACK)
    toggled = []
    monkeypatch.setattr(window, "toggle_fullscreen", lambda: toggled.append(1))
    f_actions[0].trigger()  # on the wall: full screen, as before
    assert toggled == [1]


def test_smooth_button_puts_rife_on_one_video(app, window, talks, tmp_path, monkeypatch):
    from mosaicplayer import browse, smooth
    c, f, s, pv = window.canvas, window.footer, window.sidebar, window.preview
    k = f.controls()
    assert k["volume"].right() < k["smooth"].left() < k["smooth"].right() < k["tags"].left()
    # Not installed: a notice says what is missing; the button stays off.
    monkeypatch.setattr(smooth, "find", lambda: smooth.Found(None, None, None, "VapourSynth "
                                                             "isn't installed"))
    window.toggle_smooth()
    assert not f.smooth and not window.cfg.smooth_motion
    assert any("VapourSynth" in n.text for n in window.notices)
    # Installed (pretend): on for the wall's only video, then the focused one.
    monkeypatch.setattr(smooth, "find", lambda: smooth.Found(str(tmp_path), "librife.dll",
                                                             None, None))
    window.load([str(talks / "t0.mp4")])
    assert _wait(app, lambda: c.tiles and c.tiles[0].frames_drawn)
    window.toggle_smooth()
    assert f.smooth and window.cfg.smooth_motion
    assert c.tiles[0].smooth and c.tiles[0].smooth.startswith("@smooth:vapoursynth=file=")
    window.load([str(talks / "t1.mp4")])
    assert _wait(app, lambda: len(c.tiles) == 2)
    assert not any(t.smooth for t in c.tiles)  # two videos, none focused: off
    c.set_solo(c.tiles[1])
    assert [bool(t.smooth) for t in c.tiles] == [False, True]
    c.set_solo(None)
    # Browse: the preview only.
    s.add_root(str(talks))
    s.show_location(str(talks))
    assert _wait(app, lambda: len(s.model.rows) == 10)
    window.set_app_mode(browse.BROWSE)
    s.grid.setCurrentIndex(s.model.index(s.model.row_of_path(str(talks / "t2.mp4")), 0))
    assert _wait(app, lambda: pv.canvas.tiles and pv.canvas.tiles[0].frames_drawn)
    assert pv.canvas.tiles[0].smooth and not any(t.smooth for t in c.tiles)
    window.set_app_mode(browse.PLAYBACK)
    window.toggle_smooth()  # off everywhere
    assert not f.smooth and not window.cfg.smooth_motion
    assert not any(t.smooth for t in [*c.tiles, *pv.canvas.tiles])
    c.remove_tiles(list(c.tiles))


@pytest.fixture
def lookalikes(tmp_path):
    """One video, a smaller re-encode of it, a letterboxed copy, and two others."""
    folder = tmp_path / "lookalikes"
    folder.mkdir()

    def ffmpeg(*args):
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", *args], check=True)
    ffmpeg("-f", "lavfi", "-i", "mandelbrot=size=640x360:rate=25", "-t", "4", "-c:v", "libx264",
           "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(folder / "a.mp4"))
    ffmpeg("-i", str(folder / "a.mp4"), "-vf", "scale=256:144", "-c:v", "libx264", "-crf", "30",
           str(folder / "a small.mp4"))
    ffmpeg("-i", str(folder / "a.mp4"), "-vf", "pad=640:480:0:60", "-c:v", "libx264",
           str(folder / "a boxed.mp4"))
    ffmpeg("-f", "lavfi", "-i", "life=size=320x180:mold=10:rate=25:ratio=0.1", "-t", "4",
           "-c:v", "libx264", "-pix_fmt", "yuv420p", str(folder / "b.mp4"))
    ffmpeg("-f", "lavfi", "-i", "smptehdbars=size=640x360:rate=25", "-t", "4", "-c:v", "libx264",
           "-pix_fmt", "yuv420p", str(folder / "c.mp4"))
    return folder


def test_find_similar_finds_copies_at_other_sizes(app, window, lookalikes, monkeypatch):
    from mosaicplayer import browse
    query = str(lookalikes / "a.mp4")
    win = window.find_similar(query)
    assert win is not None and win.isVisible()
    assert _wait(app, lambda: win.finished_text is not None, timeout=60)
    assert win.finished_text == ""
    found = {os.path.basename(m.path): m.score for m in win.matches}
    assert set(found) == {"a small.mp4", "a boxed.mp4"}, found
    assert all(s >= 0.75 for s in found.values())
    assert win.list.count() == 2
    # A second search reads the stored fingerprints: done at once.
    win.search()
    assert _wait(app, lambda: win.finished_text is not None, timeout=10)
    assert len(win.matches) == 2
    # Preview: Browse shows it; Add to wall puts the picked ones there.
    win.list.item(0).setSelected(True)
    picked = win.selected_paths()
    win.preview_button.click()
    assert window.app_mode == browse.BROWSE
    assert _wait(app, lambda: window.preview.path == picked[0])
    win.add_button.click()
    assert window.app_mode == browse.PLAYBACK
    assert _wait(app, lambda: [t.entry.path for t in window.canvas.tiles] == picked)
    window.canvas.remove_tiles(list(window.canvas.tiles))
    win.close()
    # Not a video: a notice instead of a window.
    assert window.find_similar(str(lookalikes / "missing.mp4")) is None


def test_rename_from_the_library_follows_tiles_tags_and_undoes(app, window, talks,
                                                                monkeypatch):
    c, s = window.canvas, window.sidebar
    s.add_root(str(talks))
    s.show_location(str(talks))
    assert _wait(app, lambda: len(s.model.rows) == 10)
    path = str(talks / "t3.mp4")
    window.load([path])
    assert _wait(app, lambda: c.tiles and c.tiles[0].frames_drawn)
    window.library_db.edit_tags([path], add=["keynote"])
    # The menu offers it for one file.
    menus = []
    monkeypatch.setattr(type(s), "_show_menu", lambda self, menu, where: menus.append(menu))
    item = s.model.rows[s.model.row_of_path(path)]
    s._full_file_menu([item], QPoint(0, 0))
    rename = next(a for a in menus[-1].actions() if a.text().startswith("Rename"))
    assert rename.isEnabled()
    monkeypatch.setattr(window, "_ask_name", lambda *a: ("opening talk", True))
    rename.trigger()
    new = str(talks / "opening talk.mp4")
    assert _wait(app, lambda: os.path.exists(new) and not os.path.exists(path))
    assert _wait(app, lambda: window._job is None)
    assert _wait(app, lambda: c.tiles and c.tiles[0].entry.path == new)  # the tile follows
    assert "keynote" in window.library_db.tags_for([new]).get(
        os.path.normcase(os.path.abspath(new)), [])
    assert _wait(app, lambda: any(i.path == new for i in s.model.rows))
    assert _wait(app, lambda: s.selected_paths() == [new])  # selected after the relist
    # A name that is taken is refused, and nothing changes.
    monkeypatch.setattr(window, "_ask_name", lambda *a: ("t4", True))
    window.rename_file(new)
    assert os.path.exists(new) and window._job is None
    window.undo()
    assert _wait(app, lambda: os.path.exists(path) and not os.path.exists(new))
    assert _wait(app, lambda: window._job is None and c.tiles
                 and c.tiles[0].entry.path == path)
    c.remove_tiles(list(c.tiles))


def test_library_right_click_is_one_plain_menu_with_the_rings_actions(app, window, talks,
                                                                     monkeypatch):
    s = window.sidebar
    s.add_root(str(talks))
    s.show_location(str(talks))
    assert _wait(app, lambda: len(s.model.rows) == 10)
    rings, menus = [], []
    monkeypatch.setattr(window, "file_ring", lambda *a, **k: rings.append(a))
    s.ring_handler = window.file_ring
    monkeypatch.setattr(type(s), "_show_menu", lambda self, menu, where: menus.append(menu))
    row = s.model.row_of_path(str(talks / "t2.mp4"))
    s.grid.setCurrentIndex(s.model.index(row, 0))
    s._file_menu(s.grid.visualRect(s.model.index(row, 0)).center())
    assert not rings and len(menus) == 1  # no ring: the menu straight away
    texts = _menu_texts(menus[0])
    for name in ("Add to wall", "Add to Favorites", "Tags…", "Move to", "Copy to", "Rename…",
                 "Open in LosslessCut", "Show in Explorer", "Delete file…"):
        assert any(t.startswith(name) for t in texts), name
    acts = {a.text(): a for a in menus[0].actions()}
    move = acts["Move to"].menu()
    assert any(a.text() == "Other folder…" for a in move.actions())
    picked = []
    s.other_folder_requested.connect(lambda paths, copy: picked.append((paths, copy)))
    next(a for a in move.actions() if a.text() == "Other folder…").trigger()
    assert picked == [([str(talks / "t2.mp4")], False)]
    favs = []
    monkeypatch.setattr(window, "set_favorite", lambda paths, on: favs.append((paths, on)))
    s.favorite_requested.disconnect()
    s.favorite_requested.connect(window.set_favorite)
    acts["Add to Favorites"].trigger()
    assert favs == [([str(talks / "t2.mp4")], True)]


def test_dragging_files_over_places_opens_folders_and_drops_move(app, window, talks):
    from PySide6.QtCore import QMimeData, QUrl
    from PySide6.QtGui import QDragMoveEvent, QDropEvent
    from mosaicplayer import sidebar as sidebar_module
    s = window.sidebar
    (talks / "Inner" / "Deeper").mkdir(parents=True)
    s.add_root(str(talks))
    tree = s.tree

    def find(parent, path):
        for k in range(parent.childCount()):
            child = parent.child(k)
            if os.path.normcase(child.data(0, sidebar_module.ROLE_PATH) or "") == \
                    os.path.normcase(path):
                return child
            found = find(child, path)
            if found is not None:
                return found
        return None
    top = find(tree.invisibleRootItem(), str(talks))
    assert top is not None
    top.setExpanded(True)  # its subfolders are listed when it opens
    assert _wait(app, lambda: find(top, str(talks / "Inner")) is not None)
    item = find(top, str(talks / "Inner"))
    item.setExpanded(False)
    tree.scrollToItem(item)
    pump(app, 0.1)
    data = QMimeData()
    data.setUrls([QUrl.fromLocalFile(str(talks / "t5.mp4"))])
    at = QPointF(tree.visualItemRect(item).center())
    move = QDragMoveEvent(at.toPoint(), Qt.CopyAction | Qt.MoveAction, data, Qt.LeftButton,
                          Qt.NoModifier)
    tree.dragMoveEvent(move)
    assert move.isAccepted() and tree.drop_item is not None  # highlighted: "Move here"
    assert _wait(app, lambda: item.isExpanded(), timeout=3)  # opened after a moment
    drop = QDropEvent(at, Qt.CopyAction | Qt.MoveAction, data, Qt.LeftButton, Qt.NoModifier)
    tree.dropEvent(drop)
    app.processEvents()  # the move runs just after the drop (dropwork)
    assert _wait(app, lambda: (talks / "Inner" / "t5.mp4").exists()
                 and not (talks / "t5.mp4").exists())
    assert _wait(app, lambda: window._job is None)
    assert tree.drop_item is None and not tree._open_timer.isActive()
    settings_file.write_section("recent_moves", {})


def test_searching_looks_in_subfolders_without_the_button(app, window, talks):
    from mosaicplayer import library
    s = window.sidebar
    (talks / "Inner" / "Deeper").mkdir(parents=True)
    shutil.copy(talks / "t1.mp4", talks / "Inner" / "Deeper" / "deep clip.mp4")
    s.add_root(str(talks))
    s.show_location(str(talks))
    assert _wait(app, lambda: len(s.model.rows) == 11)
    assert not window.cfg.library_subfolders
    s.search.setText("clip deep")  # every word, any order, two folders down
    assert _wait(app, lambda: [i.name for i in s.model.rows if i.kind != library.FOLDER]
                 == ["deep clip.mp4"])
    assert "subfolders" in s.status.text() and not window.cfg.library_subfolders
    s.search.setText("clip dee")  # typing on only filters: no new listing
    gen = s._listing_gen
    app.processEvents()
    assert s._listing_gen == gen
    s.search.clear()  # back to this folder's own files
    assert _wait(app, lambda: len(s.model.rows) == 11
                 and not any(i.name == "deep clip.mp4" for i in s.model.rows))
    assert "subfolders" not in s.status.text()


def test_closing_after_browse_ends_the_app_cleanly(tmp_path, clips):
    """Closing used to end the app in a Qt fatal error ("QThread: Destroyed while
    thread is still running": Browse's render threads were never stopped),
    which Windows logged as a crash in Qt6Core.dll. A separate app process,
    on desktop 2 like every window here."""
    script = tmp_path / "close_after_browse.py"
    script.write_text(f"""
import os, sys, tempfile, time
import desktop_guard  # noqa: F401 - desktop 2, never your screen
import PySide6.QtCore
from PySide6.QtCore import QSettings, QTimer
ini = tempfile.mkdtemp(prefix="diva-close-")  # never your real settings
for fmt in (QSettings.NativeFormat, QSettings.IniFormat):
    QSettings.setPath(fmt, QSettings.UserScope, ini)
class _Ini(QSettings):
    def __init__(self, *a, **k):
        if a and isinstance(a[0], str):
            super().__init__(QSettings.IniFormat, QSettings.UserScope, *a, **k)
        else:
            super().__init__(*a, **k)
PySide6.QtCore.QSettings = _Ini
from PySide6.QtWidgets import QApplication
from mosaicplayer import browse
from mosaicplayer.config import Config
from mosaicplayer.window import MainWindow
app = QApplication(sys.argv)
folder = {str(clips)!r}
cfg = Config(library_roots=[folder], library_folder=folder, library_open=True)
win = MainWindow(cfg)
win.resize(1400, 800)
win.show()
def pump(sec):
    end = time.monotonic() + sec
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
pump(1.5)
win.load([os.path.join(folder, "c0.mp4"), os.path.join(folder, "c1.mp4")])
pump(1.5)
win.set_app_mode(browse.BROWSE)
win.preview.show_file(os.path.join(folder, "c2.mp4"), folder)
pump(1.5)
QTimer.singleShot(0, win.close)
QTimer.singleShot(800, app.quit)
app.exec()
print("closed")
""", encoding="utf-8")
    env = dict(os.environ)
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env["PYTHONPATH"] = os.pathsep.join([root, os.path.join(root, "tools")])
    env["DIVA_CONFIG_DIR"] = str(tmp_path / "config")
    env["DIVA_CACHE_DIR"] = str(tmp_path / "cache")
    env["DIVA_FRESH_PROFILE"] = "1"
    run = subprocess.run([sys.executable, str(script)], env=env, capture_output=True,
                         text=True, timeout=120)
    out = run.stdout + run.stderr
    assert "QThread: Destroyed" not in out, out[-2000:]
    assert run.returncode == 0 and "closed" in out, (run.returncode, out[-2000:])


def _columns(p):
    """How many thumbnails the pane's grid really shows across."""
    g, m = p.grid, p.model
    return len({g.visualRect(m.index(i, 0)).x() for i in range(min(m.rowCount(), 30))
                if not g.isRowHidden(i)})


def test_library_opens_two_full_columns_a_pane_and_the_slider_steps_by_column(app, window,
                                                                               talks):
    s = window.sidebar
    window.resize(1920, 1000)
    s.add_root(str(talks))
    s.show_location(str(talks))
    assert _wait(app, lambda: len(s.model.rows) == 10)
    window.cfg.library_width = 0  # the first width
    window._apply_panel_sizes()
    pump(app, 0.4)
    assert abs(s.width() - s.fit_width()) < 12
    assert _wait(app, lambda: _columns(s) == 2)  # two, and never one left for a wrap
    s.split_button.click()
    pane = s.pane
    pane.show_location(str(talks))
    assert _wait(app, lambda: len(pane.model.rows) == 10)
    window.cfg.library_width = 0
    window._apply_panel_sizes()
    pump(app, 0.4)
    assert abs(s.width() - s.fit_width()) < 12
    assert _wait(app, lambda: _columns(s) == 2 and _columns(pane) == 2)
    # Whatever the width, the cells fill the row without Qt wrapping one early.
    for width in range(560, 1100, 45):
        total = sum(window.body.sizes())
        window.body.setSizes([width, total - width, 0, 0])
        pump(app, 0.15)
        for p in (s, pane):
            assert _columns(p) == p._grid_room() // p.grid.gridSize().width(), width
    # The size slider: each step is one column more or fewer.
    slider = pane.size_slider
    assert slider.maximum() >= 3 and slider.value() == _columns(pane)
    for cols in (3, 1, 2):
        slider.setValue(cols)
        assert _wait(app, lambda: _columns(pane) == cols), cols
    s.split_button.click()
    window.cfg.library_width = 0


def test_browse_drags_library_files_into_folders_and_across_panes(app, window, talks):
    from PySide6.QtCore import QItemSelectionModel
    from mosaicplayer import browse
    from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
    s = window.sidebar
    window.resize(1920, 1000)
    (talks / "Keep").mkdir()
    other = talks / "Other"
    other.mkdir()
    s.add_root(str(talks))
    s.show_location(str(talks))
    assert _wait(app, lambda: len(s.model.rows) == 12)
    window.set_app_mode(browse.BROWSE)
    m = s.model
    s._watcher.blockSignals(True)  # a drive that sends no change notices (network, some USB)

    def pick(name):  # Browse plays it in the preview
        index = m.index(m.row_of_path(str(talks / name)), 0)
        s.grid.selectionModel().setCurrentIndex(index, QItemSelectionModel.ClearAndSelect)
        assert _wait(app, lambda: window.preview.path == str(talks / name))
        return index

    def drop(index, view, at):
        mime, vp = m.mimeData([index]), view.viewport()
        actions = Qt.CopyAction | Qt.MoveAction
        app.sendEvent(vp, QDragEnterEvent(at, actions, mime, Qt.LeftButton, Qt.NoModifier))
        move = QDragMoveEvent(at, actions, mime, Qt.LeftButton, Qt.NoModifier)
        app.sendEvent(vp, move)
        assert move.isAccepted()
        app.sendEvent(vp, QDropEvent(QPointF(at), actions, mime, Qt.LeftButton, Qt.NoModifier))

    keep = s.grid.visualRect(m.index(m.row_of_path(str(talks / "Keep")), 0)).center()
    drop(pick("t1.mp4"), s.grid, keep)  # onto a folder in the same pane
    assert _wait(app, lambda: (talks / "Keep" / "t1.mp4").exists()
                 and not (talks / "t1.mp4").exists())
    assert _wait(app, lambda: window._job is None)
    assert _wait(app, lambda: "t1.mp4" not in [i.name for i in m.rows])  # gone from its folder
    s.split_button.click()
    pane = s.pane
    pane._watcher.blockSignals(True)
    pane.show_location(str(other))
    assert _wait(app, lambda: pane.status.text() == "0 files")
    vp = pane.grid.viewport()
    drop(pick("t2.mp4"), pane.grid, QPoint(vp.width() // 2, vp.height() // 2))  # the other pane
    assert _wait(app, lambda: (other / "t2.mp4").exists() and not (talks / "t2.mp4").exists())
    assert _wait(app, lambda: [i.name for i in pane.model.rows] == ["t2.mp4"])
    assert _wait(app, lambda: window._job is None)
    assert _wait(app, lambda: "t2.mp4" not in [i.name for i in m.rows])
    window.undo()  # put back: listed where it was again
    assert _wait(app, lambda: (talks / "t2.mp4").exists() and window._job is None)
    assert _wait(app, lambda: "t2.mp4" in [i.name for i in m.rows]
                 and not pane.model.rows)
    s._watcher.blockSignals(False)
    pane._watcher.blockSignals(False)
    s.split_button.click()
    window.set_app_mode(browse.PLAYBACK)
    settings_file.write_section("recent_moves", {})


def test_off_screen_thumbnails_are_made_in_the_background(app, window, tmp_path, clips):
    """Files you haven't scrolled to get their thumbnails too, behind the ones
    on screen, so scrolling down finds them ready."""
    s = window.sidebar
    window.resize(1400, 800)
    lots = tmp_path / "ahead"
    lots.mkdir()
    for i in range(120):
        shutil.copy(clips / f"c{i % 6}.mp4", lots / f"clip {i:03}.mp4")
    s.add_root(str(lots))
    s.show_location(str(lots))
    assert _wait(app, lambda: len(s.model.rows) == 120, timeout=10)
    m = s.model
    last = m.rows[-1]
    vp = s.grid.viewport()
    assert not vp.rect().intersects(s.grid.visualRect(m.index(len(m.rows) - 1, 0)))  # off screen
    cache = s.service.cache
    assert _wait(app, lambda: cache.has_thumb(m.keys[last.path]), timeout=60)
    assert _wait(app, lambda: all(cache.has_thumb(m.keys[i.path]) for i in m.rows), timeout=60)
    assert _wait(app, lambda: not s._prefetch.isActive(), timeout=5)  # stops when all are made
    assert s.grid.verticalScrollBar().value() == 0  # nothing scrolled


def test_folders_in_the_grid_preview_a_few_of_their_files(app, window, tmp_path, clips):
    s = window.sidebar
    window.resize(1400, 800)
    root = tmp_path / "shelf"
    (root / "Talks").mkdir(parents=True)
    (root / "Empty").mkdir()
    (root / "Deep" / "inner").mkdir(parents=True)
    for i in range(5):
        shutil.copy(clips / f"c{i}.mp4", root / "Talks" / f"t{i}.mp4")
    shutil.copy(clips / "c5.mp4", root / "Deep" / "inner" / "d.mp4")
    s.add_root(str(root))
    s.show_location(str(root))
    m = s.model
    assert _wait(app, lambda: len(m.rows) == 3, timeout=10)
    folders = {r.name: r for r in m.rows}

    def thumbs(name):
        return m.folder_thumbs(folders[name])

    # Three of its files, in name order; then their thumbnails, made as usual.
    assert _wait(app, lambda: thumbs("Talks") is not None, timeout=10)
    assert [os.path.basename(p) for p, _, _ in m._samples[folders["Talks"].path]] == [
        "t0.mp4", "t1.mp4", "t2.mp4"]
    assert _wait(app, lambda: all(thumbs("Talks")), timeout=30)
    assert _wait(app, lambda: thumbs("Empty") == [], timeout=10)  # a plain folder
    # A folder holding only folders shows what's in the first of them.
    assert _wait(app, lambda: thumbs("Deep") is not None and len(thumbs("Deep")) == 1,
                 timeout=10)
    shot = s.grid.viewport().grab()
    assert not shot.isNull()


def test_enhance_toggles_per_tile_within_the_limit(app, window, clips, media, monkeypatch):
    """Plan 2.16: E sharpens one tile's upscaling and shows ENHANCED; at most
    "Enhance at most" tiles; off clears the shaders; GIFs are left alone; a
    tile drawn no larger than its source keeps Enhance on but runs nothing."""
    c = window.canvas
    said = []
    monkeypatch.setattr(window, "toast", lambda text, *a, **k: said.append(text))
    window.resize(1200, 800)
    window.load([clips / "c0.mp4", clips / "c2.mp4", clips / "c5.mp4", media / "anim.gif"])
    assert _wait(app, lambda: len(c._layout_tiles) == 4 and all(t.size[0] for t in c.tiles),
                 timeout=10)
    a, b, d, gif = c.tiles
    assert window.cfg.enhance_preset == "off" and not any(t.enhance for t in c.tiles)

    window.toggle_enhance(a)  # Off in Settings: E turns on the lighter preset
    assert a.enhance == "standard" and window.cfg.enhance_preset == "standard"
    assert said[-1].startswith("Enhance on (Standard)") and "Settings > Decoding" in said[-1]
    assert _wait(app, a.enhancing)  # 320x180 drawn larger: the shaders run
    assert c.enhance_badge_rect(a) is not None and c.enhance_badge_rect(b) is None

    window.toggle_enhance(b)
    assert b.enhance == "standard" and said[-1] == "Enhance on (Standard)"
    window.toggle_enhance(d)  # the default limit is 2
    assert d.enhance is None and "the most at once" in said[-1]

    window.toggle_enhance(gif)
    assert gif.enhance is None and said[-1] == "Enhance isn't used on GIFs"

    window.toggle_enhance(b)
    assert b.enhance is None and said[-1] == "Enhance off"
    assert _wait(app, lambda: not b.enhancing())

    # The menu item shows and changes the state.
    menus = []
    monkeypatch.setattr(window, "_show_menu", lambda menu, where: menus.append(menu))
    window.classic_menu(a, QPoint(5, 5))
    item = next(x for x in menus[-1].actions() if x.text().startswith("Enhance"))
    assert item.isCheckable() and item.isChecked()
    window.classic_menu(gif, QPoint(5, 5))
    assert not any(x.text().startswith("Enhance") for x in menus[-1].actions())

    # Small: Enhance stays on, but nothing is upscaled, so nothing runs.
    window.resize(420, 300)
    assert _wait(app, lambda: not a.enhancing(), timeout=5)
    assert a.enhance == "standard"
    window.resize(1200, 800)
    assert _wait(app, a.enhancing, timeout=5)

    # Settings to Off turns it off everywhere.
    window.cfg.enhance_preset = "off"
    window._apply_enhance_settings()
    assert not any(t.enhance for t in c.tiles)
    assert _wait(app, lambda: not a.enhancing())


def test_enhance_follows_the_focused_tile_when_asked(app, window, clips):
    c = window.canvas
    window.cfg.enhance_preset = "sharp"
    window.cfg.enhance_auto_focus = True
    window.load([clips / "c0.mp4", clips / "c2.mp4"])
    assert _wait(app, lambda: len(c._layout_tiles) == 2 and all(t.size[0] for t in c.tiles),
                 timeout=10)
    a, b = c.tiles
    c.set_solo(a)
    assert a.enhance == "sharp" and b.enhance is None
    assert _wait(app, a.enhancing)
    c.set_solo(b)
    assert a.enhance is None and b.enhance == "sharp"
    c.set_solo(None)
    assert not any(t.enhance for t in c.tiles)
    # One turned on by hand stays on after focus moves away.
    window.toggle_enhance(a)
    c.set_solo(b)
    c.set_solo(None)
    assert a.enhance == "sharp" and b.enhance is None


# --- Phase 3: performance and robustness ----------------------------------------

def test_videos_playing_at_once_limit(app, window, talks):
    """Over "Videos playing at once", new videos wait paused with "Paused (limit)";
    playing one more is refused with a notice until another is paused."""
    c = window.canvas
    said = []
    c.message.connect(said.append)
    window.cfg.max_playing = 2
    window.load([str(talks / f"t{i}.mp4") for i in range(4)])
    assert _wait(app, lambda: len(c._layout_tiles) == 4)
    pump(app, 0.3)
    a, b, d, e = c.tiles
    assert not a.paused and not b.paused
    assert d.paused and d.limited and e.paused and e.limited
    assert len([s for s in said if "At most 2 videos" in s]) == 1  # one notice for the batch
    d.set_paused(False)
    assert d.paused and d.limited
    a.set_paused(True)
    assert not a.limited
    d.set_paused(False)
    assert not d.paused and not d.limited
    c.set_all_paused(True)
    assert not any(t.limited for t in c.tiles)
    c.set_all_paused(False)  # play all: the first two, the rest wait
    assert [t.paused for t in c.tiles] == [False, False, True, True]
    window.cfg.max_playing = 0  # Auto: no count
    e.set_paused(False)
    assert not e.paused


def test_failed_tile_offers_retry_and_remove(app, window, tmp_path, clips):
    from PySide6.QtTest import QTest
    c = window.canvas
    window.resize(1000, 700)
    bad = tmp_path / "broken.mp4"
    bad.write_bytes(b"not a video at all" * 100)
    window.load([str(bad), str(clips / "c0.mp4")])
    assert _wait(app, lambda: len(c.tiles) == 2 and c.tiles[0].error, timeout=10)
    tile = c.tiles[0]
    assert _wait(app, lambda: c.error_buttons(tile))
    (_, retry), (_, remove) = c.error_buttons(tile)
    QTest.mouseClick(c, Qt.LeftButton, Qt.NoModifier, retry.center().toPoint())
    assert _wait(app, lambda: tile.error == "cannot play this file", timeout=10)
    shutil.copy(clips / "c2.mp4", bad)  # the file is fine now: Retry plays it
    QTest.mouseClick(c, Qt.LeftButton, Qt.NoModifier, retry.center().toPoint())
    assert _wait(app, lambda: tile.error is None and tile.frames_drawn > 0, timeout=10)
    assert c.error_buttons(tile) == []
    bad.unlink()  # gone: Retry says so
    tile.error = "cannot play this file"
    c.retry_tile(tile)
    assert tile.error == "file not found"
    c._layout_tiles and pump(app, 0.2)
    (_, retry), (_, remove) = c.error_buttons(tile)
    QTest.mouseClick(c, Qt.LeftButton, Qt.NoModifier, remove.center().toPoint())
    assert tile not in c.tiles and len(c.tiles) == 1
    window.undo()
    assert len(c.tiles) == 2  # Remove is undoable like any close


def test_hidden_tiles_decode_no_video(app, window, clips, tmp_path):
    """With "pause the others while focused" off, the hidden tiles keep playing
    (and are heard) but decode no video; shown again, they do. A silent one keeps
    its video (without it mpv would have nothing to play)."""
    c = window.canvas
    window.cfg.pause_others_when_focused = False
    voiced = []
    for i in range(2):
        out = tmp_path / f"voiced{i}.mp4"
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        "testsrc2=size=320x180:rate=25:duration=4", "-f", "lavfi", "-i",
                        "sine=frequency=440:duration=4", "-c:v", "libx264", "-preset",
                        "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
                        str(out)], check=True)
        voiced.append(out)
    window.load(voiced + [clips / "c0.mp4"])
    assert _wait(app, lambda: len(c._layout_tiles) == 3 and all(t.frames_drawn for t in c.tiles))
    a, b, silent = c.tiles
    c.set_solo(a)
    assert not silent._video_hidden  # no sound: it keeps its picture
    assert b._video_hidden and not b.paused and not a._video_hidden
    pump(app, 0.5)
    frames = b.frames_drawn
    pump(app, 0.8)
    assert b.frames_drawn == frames  # nothing rendered while hidden
    assert b.player["vid"] in (False, "no")
    c.set_solo(None)
    assert not b._video_hidden
    assert _wait(app, lambda: b.frames_drawn > frames + 3)
    # Minimised (pausing turned off): every playing tile stops decoding video.
    window.cfg.pause_when_minimized = False
    window.showMinimized()
    assert _wait(app, lambda: a._video_hidden and b._video_hidden, timeout=3)
    window.showNormal()
    assert _wait(app, lambda: not a._video_hidden and not b._video_hidden, timeout=3)


def test_copy_diagnostics(app, window, clips, monkeypatch):
    import logging
    from pathlib import Path
    from mosaicplayer import APP_NAME
    from mosaicplayer import window as window_module
    from mosaicplayer.support import log_dir
    # The tests' own profile (DIVA_CONFIG_DIR) keeps its log; a normal run uses
    # %LOCALAPPDATA%\\Diva Video Player\\logs.
    assert log_dir() == Path(os.environ["DIVA_CONFIG_DIR"]) / "logs"
    window.load([clips / "c0.mp4"])
    assert _wait(app, lambda: window.canvas.tiles and window.canvas.tiles[0].frames_drawn)
    logging.getLogger("mosaicplayer.test").warning("problem with %s", Path.home() / "x.mp4")
    copied = []
    monkeypatch.setattr(window_module, "_copy", copied.append)  # not your real clipboard
    window.copy_diagnostics()
    text = copied[0]
    for part in (APP_NAME, "GPU: ", "mpv: ", "c0.mp4: video", "Recent warnings and errors:",
                 "problem with ~"):
        assert part in text, part
    assert str(Path.home()) not in text


# --- Phase 4 requests: icons, mouse Back/Forward, middle-click card, sorting, handle ---


def test_styled_controls_have_ticks_and_arrows(app, window):
    from mosaicplayer import theme
    sheet = app.styleSheet()
    for name in ("check", "arrow-down", "branch-closed", "branch-open", "menu-check"):
        url = theme.ui_url(name)
        assert url in sheet
        path = url[len("url("):-1]
        assert os.path.isfile(path) and os.path.isfile(path.replace(".png", "@2x.png"))


def _press(widget, point, button):
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication
    point = QPointF(point)
    for kind in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease):
        QApplication.sendEvent(widget, QMouseEvent(kind, point, widget.mapToGlobal(point),
                                                   button, button if kind ==
                                                   QEvent.MouseButtonPress else Qt.NoButton,
                                                   Qt.NoModifier))


def test_mouse_back_and_forward_move_between_folders(app, window, talks):
    sub = talks / "Keep"
    sub.mkdir()
    s = window.sidebar
    s.add_root(str(talks))
    assert _wait(app, lambda: s.model.rows and s.model.rows[0].name == "Keep")
    s.show_location(str(sub))  # as a double-click on the folder does
    assert s.location == str(sub)
    _press(s.grid.viewport(), QPointF(5, 5), Qt.BackButton)
    assert s.location == str(talks)
    _press(s.tree.viewport(), QPointF(5, 5), Qt.ForwardButton)
    assert s.location == str(sub)
    _press(s, QPointF(2, 2), Qt.BackButton)  # anywhere on the library
    assert s.location == str(talks)
    s.show_location(str(sub))
    _press(s.grid.viewport(), QPointF(5, 5), Qt.ForwardButton)  # nothing ahead: stays
    assert s.location == str(sub)


def test_middle_click_shows_a_file_card(app, window, talks, monkeypatch):
    from mosaicplayer import sidebar as sidebar_module
    s = window.sidebar
    s.add_root(str(talks))
    s.set_view("grid")
    assert _wait(app, lambda: len(s.model.rows) == 10)
    assert _wait(app, lambda: s.model.rows[0].width is not None)
    shown = []
    monkeypatch.setattr(sidebar_module.Sidebar, "_show_card",
                        staticmethod(lambda card, at: shown.append(card)))
    s.grid.scrollToTop()
    pump(app, 0.2)
    rect = s.grid.visualRect(s.model.index(0, 0))
    _press(s.grid.viewport(), rect.center(), Qt.MiddleButton)
    assert len(shown) == 1
    facts = dict(shown[0].rows)
    first = s.model.rows[0]
    assert facts["Resolution"].startswith(f"{first.width}×{first.height}")
    assert "bytes" in facts["Size"] and facts["Type"] == "Video" and "Duration" in facts
    assert "Bit rate" in facts
    shown[0].deleteLater()
    # No full path on hover any more.
    assert s.model.data(s.model.index(0, 0), Qt.ToolTipRole) is None


def test_sort_menu_on_empty_space(app, window, talks):
    s = window.sidebar
    s.add_root(str(talks))
    assert _wait(app, lambda: len(s.model.rows) == 10)
    menu = s.sort_menu()
    acts = {a.text(): a for a in menu.actions() if a.text()}
    assert acts["Name"].isChecked() and acts["Ascending"].isChecked()
    acts["Size"].trigger()
    assert window.cfg.library_sort == "size"
    menu.deleteLater()
    menu = s.sort_menu()
    acts = {a.text(): a for a in menu.actions() if a.text()}
    acts["Descending"].trigger()
    assert window.cfg.library_sort == "size" and window.cfg.library_sort_desc
    menu.deleteLater()
    s.set_sort("name", False)


def test_tile_handle_grabs_even_while_the_controls_fade(app, window, talks):
    c = window.canvas
    window.resize(1400, 800)
    window.load([str(talks / "t1.mp4"), str(talks / "t2.mp4")])
    assert _wait(app, lambda: len(c._layout_tiles) == 2 and all(t.aspect_known for t in c.tiles))
    first = _tile_for(c, "t1.mp4")
    bars = _hover(app, c, first)
    handle = bars.controls["handle"].center()
    c.hide_bar()
    c._bar_opacity = 0.0  # faded out, as after resting the mouse
    _mouse(c, "move", handle)
    c._bar_opacity = 0.0  # (the move starts fading them in again)
    _mouse(c, "press", handle, Qt.LeftButton, Qt.LeftButton)
    assert c._press_mode == "handle"
    _mouse(c, "release", handle, Qt.NoButton, Qt.LeftButton)
    assert not first.paused  # a click on the handle never pauses


def test_footer_follows_playback_and_browse(app, window, talks):
    from mosaicplayer import browse
    c, s, pv, f = window.canvas, window.sidebar, window.preview, window.footer
    window.resize(1400, 800)
    window.load([str(talks / "t0.mp4")])
    assert _wait(app, lambda: c.tiles and c.tiles[0].frames_drawn)
    assert f.context is None and "clear" in f.controls() and "mode" in f.controls()
    wall = f.controls()
    s.add_root(str(talks))
    assert _wait(app, lambda: len(s.model.rows) == 10)
    window.set_app_mode(browse.BROWSE)
    assert f.context == pv.info_parts and all(w.isVisible() for w in pv.info_parts)
    assert "clear" not in f.controls() and "context_left" in f.controls()
    # The side buttons stay where they are on the Mosaic Wall; play goes under the
    # preview's middle.
    for name in ("library", "fullscreen", "details", "notices"):
        assert f.controls()[name] == wall[name], name
    pump(app, 0.2)
    middle = (pv.mapTo(window, QPoint(0, 0)).x() - f.mapTo(window, QPoint(0, 0)).x()
              + pv.width() / 2)
    assert abs(f.controls()["play"].center().x() - middle) < 1.5
    # The mode button is the preview's Loop toggle there.
    looping = bool(window.cfg.browse_loop)
    assert f.browse_loop == looping and f.tip("mode").startswith("Loop")
    point = f.controls()["mode"].center()
    _mouse(f, "press", point, Qt.LeftButton, Qt.LeftButton)
    assert window.cfg.browse_loop == (not looping) and f.browse_loop == (not looping)
    assert pv.loop_button.isChecked() == (not looping) and not pv.loop_button.isVisible()
    _mouse(f, "press", point, Qt.LeftButton, Qt.LeftButton)
    assert window.cfg.browse_loop == looping
    row = s.model.row_of_path(str(talks / "t3.mp4"))
    s.grid.setCurrentIndex(s.model.index(row, 0))
    assert _wait(app, lambda: pv.canvas.tiles and pv.canvas.tiles[0].frames_drawn)
    # One row: the name, its facts (no folder path), and the buttons, inside the footer.
    assert pv.name.text() == "t3.mp4" and "\n" not in pv.details.text()
    assert str(talks) not in pv.details.text()
    ctl = f.controls()
    assert pv.info_left.geometry() == ctl["context_left"].toAlignedRect()
    assert pv.info_right.geometry() == ctl["context_right"].toAlignedRect()
    assert pv.info_left.isAncestorOf(pv.name) and pv.info_left.isAncestorOf(pv.details)
    for b in (pv.add_button, pv.cut_button, pv.delete_button):
        assert b.isVisible() and pv.info_right.isAncestorOf(b)
    # No room for their names beside the controls: icons only, the name in the tooltip.
    pv._fit_buttons(120)
    assert pv.add_button.text() == "" and pv.add_button.toolTip() == "Add to wall"
    pv._fit_buttons(2000)
    assert pv.add_button.text() == "Add to wall" and pv.add_button.toolTip() == ""
    # Play/pause acts on the preview, not the (paused) wall.
    pump(app, 0.4)
    assert f.has_tiles and f.playing
    window.toggle_play_all()
    assert pv.canvas.tiles[0].paused and c.tiles[0].paused
    pump(app, 0.4)
    assert not f.playing
    window.toggle_play_all()
    assert not pv.canvas.tiles[0].paused and c.tiles[0].paused
    window.set_app_mode(browse.PLAYBACK)
    assert f.context is None and not any(w.isVisible() for w in pv.info_parts)
    assert "clear" in f.controls()


def test_no_speed_controls_anywhere(app, window, clips, monkeypatch):
    """Plan: playback speed, frame stepping and other advanced-player controls are
    out of scope. Searches every menu (the menu bar and a tile's full menu)."""
    c = window.canvas
    window.load([str(clips / "c0.mp4")])
    assert _wait(app, lambda: c.tiles and c.tiles[0].frames_drawn)

    def texts(menu):
        out = []
        for a in menu.actions():
            out.append(a.text().lower())
            if a.menu() is not None:
                out += texts(a.menu())
        return out
    shown = []
    monkeypatch.setattr(window, "_show_menu", lambda menu, at: shown.append(menu))
    window.classic_menu(c.tiles[0], QPoint(10, 10))  # it holds the menu bar's menus too
    assert shown
    found = texts(shown[0])
    assert "file" in " ".join(found) and len(found) > 60
    banned = ("speed", "frame step", "next frame", "previous frame", "subtitle", "equalizer")
    assert found and not [t for t in found if any(b in t for b in banned)]
    assert c.tiles[0].player.speed == 1.0


def test_expand_puts_one_tile_big_and_the_rest_in_a_strip(app, window, talks):
    c = window.canvas
    window.resize(1400, 800)
    window.load([str(talks / f"t{i}.mp4") for i in range(4)])
    assert _wait(app, lambda: len(c._layout_tiles) == 4 and all(t.aspect_known for t in c.tiles))
    second = _tile_for(c, "t1.mp4")
    bars = _hover(app, c, second)
    assert bars.corner is not None and not bars.expanded
    _click(app, c, bars.controls["expand"].center())
    assert c.featured is second
    assert _wait(app, lambda: c.layout_info is not None and c.layout_info.method == "filmstrip")
    rects = {id(t): c._rect_of(t) for t in c.tiles}
    big = rects[id(second)]
    others = [rects[id(t)] for t in c.tiles if t is not second]
    assert all(big.width() * big.height() > r.width() * r.height() for r in others)
    assert all(r.left() >= big.right() for r in others)  # one column on the right
    assert len({round(r.center().x()) for r in others}) <= 3  # (centred in the column)
    pump(app, 0.5)
    assert not any(t.paused for t in c.tiles)  # the strip keeps playing
    bars = _hover(app, c, second)
    assert bars.expanded
    _click(app, c, bars.controls["expand"].center())  # back to the wall
    assert c.featured is None
    assert _wait(app, lambda: c.layout_info.method != "filmstrip")
    # Closing the big one also ends it.
    c.set_featured(second)
    c.remove_tile(second)
    assert c.featured is None
    # Browse's preview has no Expand button.
    assert window.preview.canvas.full_width_bars


def test_adding_from_browse_carries_on_at_the_preview_time(app, window, tmp_path):
    from mosaicplayer import browse
    c, s, pv = window.canvas, window.sidebar, window.preview
    folder = tmp_path / "long"
    folder.mkdir()
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc2=size=320x180:rate=25:duration=10", "-c:v", "libx264", "-preset",
                    "ultrafast", "-pix_fmt", "yuv420p", str(folder / "ten.mp4")], check=True)
    window.resize(1400, 800)
    s.add_root(str(folder))
    assert _wait(app, lambda: len(s.model.rows) == 1)
    window.set_app_mode(browse.BROWSE)
    s.grid.setCurrentIndex(s.model.index(0, 0))
    assert _wait(app, lambda: pv.canvas.tiles and pv.canvas.tiles[0].frames_drawn)
    shown = pv.canvas.tiles[0]
    shown.set_paused(True)
    shown.seek_to(5.0, exact=True)
    assert _wait(app, lambda: abs(shown.progress()[0] - 5.0) < 0.1)
    pv.add_button.click()
    # The wall is hidden while browsing; the silent clip still loads (it used to
    # fail: no video track while hidden and no sound = nothing to play).
    assert _wait(app, lambda: len(c.tiles) == 1 and c.tiles[0].progress()[1] > 0)
    new = c.tiles[0]
    assert not new.error and new.entry.position == pytest.approx(5.0, abs=0.1)
    window.set_app_mode(browse.PLAYBACK)
    assert _wait(app, lambda: new.frames_drawn > 0 and new.progress()[0] > 0)
    assert not new.error
    assert 4.8 <= new.progress()[0] < 8  # started there, not at the beginning
    # Added again while it is on the wall: that tile goes to the preview's point.
    window.set_app_mode(browse.BROWSE)
    s.grid.setCurrentIndex(s.model.index(0, 0))
    assert _wait(app, lambda: pv.canvas.tiles and pv.canvas.tiles[0].frames_drawn)
    shown = pv.canvas.tiles[0]
    shown.set_paused(True)
    shown.seek_to(2.0, exact=True)
    assert _wait(app, lambda: abs(shown.progress()[0] - 2.0) < 0.1)
    pv.add_button.click()
    assert len(c.tiles) == 1
    assert _wait(app, lambda: abs(new.progress()[0] - 2.0) < 0.3)
    # One file at a time: the file replaces the tile's, from the preview's point.
    shutil.copy(folder / "ten.mp4", folder / "other.mp4")
    assert _wait(app, lambda: len(s.model.rows) == 2)
    window.cfg.one_at_a_time = True
    try:
        row = s.model.row_of_path(str(folder / "other.mp4"))
        s.grid.setCurrentIndex(s.model.index(row, 0))
        assert _wait(app, lambda: pv.path == str(folder / "other.mp4") and pv.canvas.tiles
                     and pv.canvas.tiles[0].frames_drawn)
        shown = pv.canvas.tiles[0]
        shown.set_paused(True)
        shown.seek_to(6.0, exact=True)
        assert _wait(app, lambda: abs(shown.progress()[0] - 6.0) < 0.1)
        pv.add_button.click()
        assert _wait(app, lambda: c.tiles[0].entry.path == str(folder / "other.mp4"))
        window.set_app_mode(browse.PLAYBACK)
        assert _wait(app, lambda: 5.8 <= c.tiles[0].progress()[0] < 9)
    finally:
        window.cfg.one_at_a_time = False
    window.set_app_mode(browse.PLAYBACK)

def test_footer_shows_performance_at_the_left(app, window, talks):
    from mosaicplayer import browse
    c, f = window.canvas, window.footer
    window.resize(1600, 800)
    window.load([str(talks / "t0.mp4"), str(talks / "t1.mp4")])
    assert _wait(app, lambda: all(t.frames_drawn for t in c.tiles))
    assert _wait(app, lambda: "CPU" in f.stats, timeout=4)  # needs two samples
    text = f.stats
    assert "fps" in text and "GPU" in text and "/2" in text and "dropped" in text and "GB" in text
    r = f.controls()["stats"]
    k = f.controls()
    assert k["library"].right() < r.left() and r.right() < k["layout"].left()  # bottom left
    assert f._control_at(r.center()) is None  # just a readout
    window.set_app_mode(browse.BROWSE)
    window._update_stats()
    assert f.stats == "" and "stats" not in f.controls()
    window.set_app_mode(browse.PLAYBACK)
    window.resize(500, 800)  # no room beside the controls: left out
    pump(app, 0.2)
    window._update_stats()
    assert "stats" not in f.controls()


def test_a_click_on_the_library_title_opens_explorer_a_right_click_shows_its_folders(app, window, talks, monkeypatch):
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication
    from mosaicplayer.sidebar import THIS_PC, path_chain
    s = window.sidebar
    window.show()
    sub = talks / "Best of"
    sub.mkdir()
    s.add_root(str(talks))
    s.show_location(str(sub))
    pump(app, 0.2)
    # The menu (never opened here: built and its actions triggered)
    menu = s.path_menu()
    texts = [a.text().strip() for a in menu.actions() if not a.isSeparator()]
    names = [os.path.basename(p.rstrip("\\/")) or p for p in path_chain(str(sub))]
    assert texts[0] == "This PC" and texts[1:-2] == names
    assert texts[-2:] == ["Open in Explorer", "Copy path"]
    current = [a for a in menu.actions() if a.isChecked()]
    assert [a.text().strip() for a in current] == ["Best of"]
    next(a for a in menu.actions() if a.text().strip() == "talks").trigger()
    assert _wait(app, lambda: os.path.normcase(s.location) == os.path.normcase(str(talks)))
    menu.deleteLater()
    # A click on the title opens the folder in Explorer (a drag would move the
    # pane instead); a right-click asks for the menu
    shown, opened = [], []
    monkeypatch.setattr(s, "show_path_menu", lambda: shown.append(s.location))
    monkeypatch.setattr(s, "open_in_explorer", lambda: opened.append(s.location))
    title = s.title
    point = QPointF(title.rect().center())
    for kind, buttons in ((QEvent.MouseButtonPress, Qt.LeftButton),
                          (QEvent.MouseButtonRelease, Qt.NoButton)):
        QApplication.sendEvent(title, QMouseEvent(kind, point, title.mapToGlobal(point),
                                                  Qt.LeftButton, buttons, Qt.NoModifier))
    pump(app, 0.1)
    assert opened == [s.location] and shown == []
    s.title.customContextMenuRequested.emit(QPoint(4, 4))
    assert shown == [s.location]
    # Nothing to show for This PC
    s.show_location(THIS_PC)
    pump(app, 0.1)
    assert s.path_menu() is None


def test_i_and_o_mark_parts_and_shift_o_saves_them_as_one_clip(app, window, clips, monkeypatch):
    from mosaicplayer import clips as C, tasks
    c = window.canvas
    window.resize(1400, 800)
    window.show()
    window.load([str(clips / "c0.mp4")])
    assert _wait(app, lambda: len(c.tiles) == 1)
    t = c.tiles[0]
    c.hovered = t
    at = [1.0]
    monkeypatch.setattr(t, "progress", lambda: (at[0], 10.0))

    def key(k, mods=Qt.NoModifier):
        # (the action bound to the key: offscreen the window is never active, so
        # its shortcuts don't fire from key presses)
        name = {Qt.Key_I: "I", Qt.Key_O: "O"}[k]
        _run(window, ("Shift+" if mods & Qt.ShiftModifier else "") + name).trigger()

    key(Qt.Key_I)
    assert t.clip_in == 1.0
    at[0] = 0.5
    key(Qt.Key_O)  # before the In mark: no part
    assert t.clip_in == 1.0 and t.clip_parts == []
    at[0] = 3.25
    key(Qt.Key_O)
    assert t.clip_parts == [(1.0, 3.25)] and t.clip_in is None
    assert window.notices[0].action[0] == "Save clip"
    key(Qt.Key_O)  # no In mark for a second part
    assert t.clip_parts == [(1.0, 3.25)]
    at[0] = 6.0
    key(Qt.Key_I)
    at[0] = 7.5
    key(Qt.Key_O)
    assert t.clip_parts == [(1.0, 3.25), (6.0, 7.5)]
    assert not window._clip_jobs  # nothing cut until Shift+O
    # Shift+O: the job (stood in for by one that finishes at once) gets both parts
    made = []

    class Job(C.ClipJob):
        def start(self):
            made.append((self.source, self.segments))
            open(self.out, "wb").close()
            self.finished.emit(self.out, "")

    monkeypatch.setattr(C, "ClipJob", Job)
    monkeypatch.setattr(C, "find_ffmpeg", lambda *a: "ffmpeg")
    key(Qt.Key_O, Qt.ShiftModifier)
    assert made == [(str(clips / "c0.mp4"), [(1.0, 3.25), (6.0, 7.5)])]
    out = str(clips / "c0 clip 2 parts 0m03s.mp4")
    assert os.path.isfile(out)
    assert t.clip_parts == [] and t.clip_in is None and not window._clip_jobs
    assert window.tasks[0].state == tasks.DONE and "c0 clip" in window.tasks[0].summary
    assert window.notices[0].text.startswith("Clip saved") and window.notices[0].action[0] == "Show"
    os.remove(out)
    # Shift+I clears; without FFmpeg Shift+O says how to get it
    key(Qt.Key_I)
    at[0] = 9.0
    key(Qt.Key_O)
    key(Qt.Key_I, Qt.ShiftModifier)
    assert t.clip_parts == [] and t.clip_in is None
    key(Qt.Key_I)
    at[0] = 9.5
    key(Qt.Key_O)
    monkeypatch.setattr(C, "find_ffmpeg", lambda *a: "")
    key(Qt.Key_O, Qt.ShiftModifier)
    assert "FFmpeg" in window.notices[0].text and t.clip_parts == [(9.0, 9.5)]


def test_places_keeps_what_is_open_and_a_drag_leaves_nothing_opened(app, window, talks):
    from mosaicplayer.sidebar import GROUP, THIS_PC
    s, tree = window.sidebar, window.sidebar.tree
    deep = talks / "A" / "B"
    deep.mkdir(parents=True)
    s.add_root(str(talks))
    pump(app, 0.3)

    def groups():
        return {tree.topLevelItem(i).text(0): tree.topLevelItem(i)
                for i in range(tree.topLevelItemCount())}

    order = [tree.topLevelItem(i).text(0) for i in range(tree.topLevelItemCount())]
    assert order[-2:] == ["Folders", "This PC"]  # This PC at the very bottom
    g = groups()
    assert not g["Tags"].isExpanded() and g["Folders"].isExpanded()  # Tags starts closed
    # Open Tags, close This PC: kept through a rebuild and in the settings
    g["Tags"].setExpanded(True)
    g["This PC"].setExpanded(False)
    s._load_tree()
    g = groups()
    assert g["Tags"].isExpanded() and not g["This PC"].isExpanded()
    assert window.cfg.library_tree_closed == [THIS_PC]
    assert GROUP + "tags" not in window.cfg.library_tree_closed
    # A folder you open stays open (and is remembered)
    root = g["Folders"].child(0)  # the library folder
    root.setExpanded(True)
    assert _wait(app, lambda: root.childCount() and root.child(0).text(0) == "A")
    assert any(k.endswith(str(talks)) for k in window.cfg.library_tree_expanded)
    # Folders a drag opened on its way close again when it ends
    a = root.child(0)
    tree._open_item = a
    tree.drop_item = (a, "Move here")
    tree._open_hovered()
    assert a.isExpanded()
    tree._end_drag()
    assert not a.isExpanded() and root.isExpanded()
    assert not any(k.endswith(os.sep + "A") for k in window.cfg.library_tree_expanded)


def test_the_library_comes_back_as_it_was_left(app, talks, monkeypatch):
    import copy
    from mosaicplayer.config import Config
    from mosaicplayer.window import MainWindow
    sub = talks / "Best of"
    sub.mkdir()
    (sub / "b.mp4").write_bytes((talks / "t0.mp4").read_bytes())
    settings_file.write_section("window", {})

    def open_window(cfg):
        monkeypatch.setattr(cfg, "save", lambda: None)
        win = MainWindow(cfg)
        win.resize(1600, 800)
        win.show()
        pump(app, 0.3)
        return win

    def close(win):
        win.close()
        pump(app, 0.2)
        win.deleteLater()
        pump(app, 0.1)

    cfg = Config(autoplay_audio="none")
    win = open_window(cfg)
    s = win.sidebar
    s.add_root(str(talks))
    s.show_location(str(talks))
    assert _wait(app, lambda: s.model.row_of_path(str(talks / "t3.mp4")) >= 0)
    s._view().setCurrentIndex(s.model.index(s.model.row_of_path(str(talks / "t3.mp4")), 0))
    s.set_split(True)
    pane = s.pane
    pane.show_location(str(sub))
    assert _wait(app, lambda: pane.model.row_of_path(str(sub / "b.mp4")) >= 0)
    pane._view().setCurrentIndex(pane.model.index(pane.model.row_of_path(str(sub / "b.mp4")), 0))
    s.set_active(pane)
    s.panes.setSizes([300, 700])
    pump(app, 0.2)
    left = s.panes.sizes()
    tops = {s.tree.topLevelItem(i).text(0): s.tree.topLevelItem(i)
            for i in range(s.tree.topLevelItemCount())}
    tops["Destinations"].setExpanded(False)
    close(win)
    saved = copy.deepcopy(cfg)
    assert saved.library_split and saved.library_active_pane == 2
    assert saved.library_pane2["library_folder"] == str(sub)
    # The next start: two panes, each in its folder, the second in use, the divider
    # where it was and Places as it was; no file is chosen (no video reopens)
    win = open_window(saved)
    try:
        s = win.sidebar
        assert s.pane is not None and s.pane.isVisible()
        assert s.location == str(talks) and s.pane.location == str(sub)
        assert s.active is s.pane
        assert _wait(app, lambda: s.model.rowCount() > 0 and s.pane.model.rowCount() > 0)
        pump(app, 0.3)
        assert s.model.item(s._view().currentIndex().row()) is None
        assert s.pane.model.item(s.pane._view().currentIndex().row()) is None
        assert not win.canvas.tiles and not win.preview.canvas.tiles
        now = s.panes.sizes()
        assert abs(now[0] / sum(now) - left[0] / sum(left)) < 0.05
        tops = {s.tree.topLevelItem(i).text(0): s.tree.topLevelItem(i)
                for i in range(s.tree.topLevelItemCount())}
        assert not tops["Destinations"].isExpanded() and not tops["Tags"].isExpanded()
        assert tops["Folders"].isExpanded()
    finally:
        close(win)


def test_browse_save_clip_button_saves_the_parts_and_losslesscut_is_its_own(app, window, talks,
                                                                             monkeypatch):
    from mosaicplayer import browse
    s, pv = window.sidebar, window.preview
    s.add_root(str(talks))
    s.show_location(str(talks))
    assert _wait(app, lambda: len(s.model.rows) == 10)
    window.set_app_mode(browse.BROWSE)
    here = str(talks / "t1.mp4")
    s.grid.setCurrentIndex(s.model.index(s.model.row_of_path(here), 0))
    assert _wait(app, lambda: pv.path == here and pv.canvas.tiles)
    tile = pv.canvas.tiles[0]
    assert pv.clip_button.isEnabled() and pv.cut_button.isEnabled()
    assert pv._labels[pv.clip_button] == "Save clip" and pv._labels[pv.cut_button] == "LosslessCut"
    at = [0.5]
    monkeypatch.setattr(tile, "progress", lambda: (at[0], 4.0))
    window.mark_clip_in(tile)
    at[0] = 1.5
    window.mark_clip_out(tile)
    assert pv._labels[pv.clip_button] == "Save clip (1 part)"
    saved, opened = [], []
    monkeypatch.setattr(window, "save_clip", lambda t: saved.append(t))
    monkeypatch.setattr(window, "open_in_losslesscut", lambda p: opened.append(p))
    window.preview.clip_requested.disconnect()
    window.preview.clip_requested.connect(lambda: window.save_clip(pv.canvas.tiles[0]))
    pv.clip_button.click()
    assert saved == [tile] and opened == []
    window.preview.cut_requested.disconnect()
    window.preview.cut_requested.connect(window.open_in_losslesscut)
    pv.cut_button.click()
    assert opened == [here]
    assert [i.label for i in window._clip_items([tile])] == ["Save clip (1 part)"]
    window.clear_clip(tile)
    assert pv._labels[pv.clip_button] == "Save clip" and window._clip_items([tile]) == []
    window.set_app_mode(browse.PLAYBACK)


def test_marking_a_clip_stops_the_video_at_its_end_instead_of_looping(app, window, clips):
    from mosaicplayer.options import LOOP, NEXT
    c = window.canvas
    window.load([str(clips / "c0.mp4")])
    assert _wait(app, lambda: len(c.tiles) == 1)
    t = c.tiles[0]
    t.set_end_action(LOOP)
    assert t.player.loop_file == "inf"
    window.mark_clip_in(t)
    assert t.player.loop_file in (False, "no")  # held at the end while marking
    ends = []
    t.reached_end.connect(lambda: ends.append(1))
    t.set_end_action(NEXT)
    t._on_eof("eof-reached", True)
    assert ends == []  # no next file either
    t.set_end_action(LOOP)
    assert t.player.loop_file in (False, "no")
    window.clear_clip(t)
    assert t.player.loop_file == "inf"  # back to looping once the clip is done


def test_the_zoom_dock_shows_while_zoomed_and_its_slider_and_reset_work(app, window, clips):
    from mosaicplayer import zoom as zoommath
    c, dock = window.canvas, window.canvas.zoom_dock
    window.resize(1200, 700)
    window.load([str(clips / "c0.mp4")])
    assert _wait(app, lambda: len(c.tiles) == 1)
    t = c.tiles[0]
    assert not dock.isVisible()
    t.zoom_to(1.0)
    c._zoom_changed(t)  # (as the wheel and the keys do)
    assert dock.isVisible() and dock.label.text() == "200 %"
    assert abs(dock.geometry().center().x() - c.width() / 2) <= 2 and dock.y() <= 12  # top centre
    dock.slider.setValue(int(2 * 100))  # the slider: 400 %
    assert abs(t.zoom - 2.0) < 1e-6 and dock.label.text() == "400 %"
    dock.out_button.click()
    assert abs(t.zoom - (2.0 - zoommath.KEY_STEP)) < 1e-6
    dock.reset_button.click()
    assert not t.zoomed and not dock.isVisible()
    # Gone with the tile, too
    t.zoom_to(1.0)
    c._zoom_changed(t)
    assert dock.isVisible()
    window.remove_tiles([t])
    assert _wait(app, lambda: not dock.isVisible())


def test_a_folder_is_renamed_from_places_and_right_click_doesnt_open_it(app, window, talks,
                                                                         monkeypatch):
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication
    s, tree, db = window.sidebar, window.sidebar.tree, window.library_db
    sub = talks / "Best of"
    sub.mkdir()
    clip = sub / "b.mp4"
    clip.write_bytes((talks / "t0.mp4").read_bytes())
    db.edit_tags([str(clip)], add=["keeper"])
    s.add_root(str(talks))
    window.cfg.library_pinned = [str(sub)]
    s._load_tree()
    s.show_location(str(talks))
    pump(app, 0.3)
    # A right-click on a folder in Places: its menu only, the pane stays where it is
    fav = s._items_for(str(sub))[0]  # (under Favorites)
    point = QPointF(tree.visualItemRect(fav).center())
    for kind, buttons in ((QEvent.MouseButtonPress, Qt.RightButton),
                          (QEvent.MouseButtonRelease, Qt.NoButton)):
        QApplication.sendEvent(tree.viewport(), QMouseEvent(
            kind, point, tree.viewport().mapToGlobal(point), Qt.RightButton, buttons,
            Qt.NoModifier))
    pump(app, 0.2)
    assert s.location == str(talks)
    # Rename it: the folder, its tags, the favorite and a pane showing it follow; undo
    monkeypatch.setattr(window, "_ask_name", lambda *a, **k: ("Greatest", True))
    s.show_location(str(sub))
    pump(app, 0.2)
    window.rename_file(str(sub))  # (Rename… in Places' menu sends the folder here)
    new = talks / "Greatest"
    assert _wait(app, lambda: window._job is None and new.is_dir())
    assert not sub.exists()
    assert db.tags_of(str(new / "b.mp4")) == ["keeper"]
    assert window.cfg.library_pinned == [str(new)]
    assert _wait(app, lambda: s.location == str(new))
    window.undo()
    assert _wait(app, lambda: window._job is None and sub.is_dir() and not new.exists())
    assert db.tags_of(str(clip)) == ["keeper"]
    assert window.cfg.library_pinned == [str(sub)]


def test_several_clips_are_cut_at_once_each_with_its_progress_in_the_notices(app, window, clips,
                                                                           monkeypatch):
    from mosaicplayer import clips as C, tasks
    from mosaicplayer import window as W
    c = window.canvas
    window.resize(1400, 800)
    window.show()
    window.load([str(clips / f"c{i}.mp4") for i in range(3)])
    assert _wait(app, lambda: len(c.tiles) == 3)
    for t in c.tiles:
        t.clip_parts = [(0.5, 1.5)]
    started = []

    class Job(C.ClipJob):  # (stood in for: runs until the test finishes it)
        def start(self):
            started.append(self)

    monkeypatch.setattr(C, "ClipJob", Job)
    monkeypatch.setattr(C, "find_ffmpeg", lambda *a: "ffmpeg")
    ring = window._clip_items(c.tiles)
    assert [i.label for i in ring] == ["Save clips (3 videos)"]
    window.save_all_clips()
    assert all(not t.clip_parts for t in c.tiles)
    assert len(window._clip_jobs) == 3 and len(started) == W.CLIPS_AT_ONCE == 2
    assert len(window._clip_queue) == 1
    # Each has its notice with a bar and Cancel; the card shows one, "+2 more"
    cutting = [n for n in window.notices if n.text.startswith("Cutting")]
    assert len(cutting) == 3 and all(n.fraction == 0.0 and n.can_act() for n in cutting)
    assert "+2 more" in window.task_card.title.text()
    menu = [a.text() for a in window.tasks_menu().actions() if a.text()]
    assert menu.count("Cancel") == 3
    window.show_notices()
    panel = window._notice_panel
    pump(app, 0.1)
    started[0].progress.emit(0.5)
    pump(app, 0.1)
    job0_notice = next(n for n in window.notices if n.fraction == 0.5)
    text, bar, _act = panel._live[id(job0_notice)]
    assert bar.isVisibleTo(panel) and bar.value() == 500
    # One done: its notice becomes "Clip saved" and the waiting one starts
    first = started[0]
    open(first.out, "wb").close()
    first.finished.emit(first.out, "")
    pump(app, 0.1)
    assert window.notices[0].text.startswith("Clip saved") and len(started) == 3
    assert job0_notice not in window.notices and id(job0_notice) not in panel._live
    assert not window._clip_queue
    # Cancel from the bell's list ends one; the rest go on
    other = next(n for n in window.notices if n.text.startswith("Cutting"))
    window._notice_action(other)
    cancelled = [j for j in started if j.cancelled]
    assert len(cancelled) == 1
    cancelled[0].finished.emit("", "cancelled")
    pump(app, 0.1)
    last = next(j for j in started[1:] if not j.cancelled)
    open(last.out, "wb").close()
    last.finished.emit(last.out, "")
    pump(app, 0.1)
    assert not window._clip_jobs and window.footer.tasks == -1
    assert not window.task_card.isVisible()
    states = sorted(t.state for t in window.tasks[:3])
    assert states == sorted([tasks.DONE, tasks.DONE, tasks.CANCELLED])
    assert len({j.out for j in started}) == 3
    panel.close()
    for j in started:
        if os.path.exists(j.out):
            os.remove(j.out)


def test_the_quick_tag_picker_is_narrow_opens_at_the_bottom_and_works_from_the_keys(
        app, window, talks):
    from PySide6.QtCore import Qt as _Qt
    from PySide6.QtTest import QTest
    db, c = window.library_db, window.canvas
    path = str(talks / "t2.mp4")
    db.edit_tags([str(talks / "t1.mp4")], add=["panel", "keynote", "q&a"])
    window.load([path])
    assert _wait(app, lambda: c.tiles and c.tiles[0].frames_drawn)
    window._make_current(("tile", c.tiles[0]))
    # Tags… (menus, T) opens the same picker as the footer's button, above it
    window.tagging.edit_tags([path])
    picker = window._tag_picker
    assert picker is not None and picker.width() <= tagui_width_max()
    button = window.footer.controls()["tags"]
    top = window.footer.mapToGlobal(button.topLeft().toPoint()).y()
    assert picker.geometry().bottom() <= top
    # Nothing typed: nothing highlighted, Enter does nothing
    assert picker.list.currentItem() is None
    QTest.keyClick(picker.entry, _Qt.Key_Return)
    assert db.tags_of(path) == []
    # Type part of a name: the first match is highlighted; Enter ticks it, the box clears
    QTest.keyClicks(picker.entry, "key")
    assert picker.list.currentItem().text() == "keynote"
    QTest.keyClick(picker.entry, _Qt.Key_Return)
    assert db.tags_of(path) == ["keynote"] and picker.entry.text() == ""
    # Down moves; Enter on a ticked tag takes it off
    QTest.keyClick(picker.entry, _Qt.Key_Down)
    assert picker.list.currentItem().text() == "keynote"  # (the file's own come first)
    QTest.keyClick(picker.entry, _Qt.Key_Return)
    assert db.tags_of(path) == []
    # A new name: "Create …" is highlighted, Enter makes it
    QTest.keyClicks(picker.entry, "best of")
    assert picker.list.currentItem() is picker.create
    assert "Create" in picker.create.text()
    QTest.keyClick(picker.entry, _Qt.Key_Return)
    assert db.tags_of(path) == ["best of"]
    picker.close()
    c.remove_tiles(list(c.tiles))


def tagui_width_max():
    from mosaicplayer import tagui
    return tagui.TagPicker.MAX_WIDTH


def test_notices_go_after_two_seconds_and_wait_while_the_mouse_is_on_them(app, window):
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QEnterEvent
    from PySide6.QtWidgets import QApplication
    from mosaicplayer import window as W
    window.show()
    window.toast("Moved 3 files", 15000, action=("Undo", lambda: None))
    t = window._toast_timer
    assert window._toast.isVisible() and t.isActive() and t.interval() == W.TOAST_MS == 2000
    # At the top right, under the menu bar
    g = window._toast_close.geometry()
    assert window.width() - g.right() < 30 and window._toast.geometry().top() < window.height() / 3
    QApplication.sendEvent(window._toast, QEnterEvent(QPointF(5, 5), QPointF(5, 5), QPointF(5, 5)))
    assert not t.isActive()  # held while the mouse is on it
    QApplication.sendEvent(window._toast, QEvent(QEvent.Leave))
    assert t.isActive() and t.interval() == W.TOAST_LEAVE_MS
    assert window.notices[0].text == "Moved 3 files"  # (the bell's list keeps it)
    window._hide_toast()


def test_places_opens_at_once_from_what_was_listed_last_time(app, tmp_path, monkeypatch):
    from mosaicplayer import sidebar as S
    from mosaicplayer.config import Config
    from mosaicplayer.window import MainWindow
    root = tmp_path / "Library"
    for a in ("A", "B"):
        (root / a / "inner").mkdir(parents=True)
    calls = []

    def build(cfg):
        monkeypatch.setattr(cfg, "save", lambda: None)
        win = MainWindow(cfg)
        win.resize(1400, 800)
        return win

    cfg = Config(autoplay_audio="none", library_roots=[str(root)])
    win = build(cfg)
    win.show()
    s = win.sidebar
    folder = s._items_for(str(root))[0]
    folder.setExpanded(True)
    assert _wait(app, lambda: folder.childCount() == 2)
    a = next(folder.child(i) for i in range(2) if folder.child(i).text(0) == "A")
    a.setExpanded(True)
    assert _wait(app, lambda: a.childCount() == 1)
    win.close()
    pump(app, 0.2)
    win.deleteLater()
    pump(app, 0.1)
    assert os.path.isfile(S._places_cache_path())
    # The next start: the open folders have their subfolders before anything is listed
    orig = S._Lister.subfolders
    monkeypatch.setattr(S._Lister, "subfolders",
                        lambda self, folder, urgent=False: (calls.append(folder),
                                                            orig(self, folder, urgent))[1])
    win = build(cfg)
    try:
        s = win.sidebar
        folder = s._items_for(str(root))[0]
        assert folder.isExpanded() and folder.childCount() == 2  # (no event loop yet)
        a = next(folder.child(i) for i in range(2) if folder.child(i).text(0) == "A")
        assert a.isExpanded() and a.child(0).text(0) == "inner"
        # Each is listed again once, in the background (a rebuild doesn't ask twice)
        win.show()
        pump(app, 0.5)
        assert calls.count(str(root)) == 1 and calls.count(str(root / "A")) == 1
        # A folder made meanwhile shows when the listing comes
        (root / "C").mkdir()
        s._listed_at.clear()
        s._load_tree()
        folder = s._items_for(str(root))[0]
        assert _wait(app, lambda: folder.childCount() == 3)
    finally:
        win.close()
        pump(app, 0.2)
        win.deleteLater()
        pump(app, 0.1)


def test_bookmarks_undo_and_redo(app, window, talks):
    c, db = window.canvas, window.library_db
    path = str(talks / "t2.mp4")
    window.load([path])
    assert _wait(app, lambda: len(c.tiles) == 1)  # (no frame needed: the time is set below)
    t = c.tiles[0]
    t.progress = lambda: (0.5, 2.0)
    c.add_bookmark(t)
    t.progress = lambda: (1.5, 2.0)
    c.add_bookmark(t)
    assert t.bookmarks == [0.5, 1.5]
    assert window.history.undo_label().startswith("Bookmark at")
    window.undo()  # the second one goes
    assert t.bookmarks == [0.5] and db.media_info(path)[1] == [0.5]
    window.redo()
    assert t.bookmarks == [0.5, 1.5]
    c.remove_bookmark(t, 0.5)  # (its menu's Delete bookmark): with Undo in its notice
    assert t.bookmarks == [1.5] and window._toast_action.text() == "Undo"
    c.remove_bookmark(t)  # all of them
    assert t.bookmarks == []
    window.undo()
    assert t.bookmarks == [1.5]
    window.undo()
    assert t.bookmarks == [0.5, 1.5] and db.media_info(path)[1] == [0.5, 1.5]
    # The tile gone (closed without an undo step here): undo puts them back in the library
    window.redo()
    assert t.bookmarks == [1.5] and db.media_info(path)[1] == [1.5]
    c.remove_tiles([t])
    window.undo()
    assert db.media_info(path)[1] == [0.5, 1.5]


def test_folders_can_be_colored_undone_and_the_color_follows_a_rename(app, window, talks,
                                                                       monkeypatch):
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtWidgets import QMenu
    from mosaicplayer import sidebar as S
    s = window.sidebar
    sub = talks / "Colored"
    sub.mkdir()
    s.add_root(str(talks))
    s.show_location(str(talks))
    assert _wait(app, lambda: any(f.path == str(sub) for f in s.model.folders))
    # The menu: Color with the palette and No color
    menu = QMenu(s)
    s._color_menu(menu, [str(sub)])
    acts = {a.text(): a for a in menu.actions()}
    color_menu = acts["Color"].menu()
    labels = [a.text() for a in color_menu.actions() if a.text()]
    assert labels == [name for name, _c in S.FOLDER_COLORS] + ["No color"]
    red = S.FOLDER_COLORS[0][1]
    next(a for a in color_menu.actions() if a.text() == "Red").trigger()
    assert s.folder_color(str(sub)) == red and s.model.folder_color(str(sub)) == red
    assert window.history.undo_label() == "Colored “Colored”"
    window.undo()
    assert s.folder_color(str(sub)) is None
    window.redo()
    assert s.folder_color(str(sub)) == red
    # Renamed: the color goes with it
    monkeypatch.setattr(window, "_ask_name", lambda *a, **k: ("Red ones", True))
    window.rename_file(str(sub))
    new = talks / "Red ones"
    assert _wait(app, lambda: window._job is None and new.is_dir())
    assert s.folder_color(str(new)) == red and s.folder_color(str(sub)) is None
    # A colored folder with its name on the front draws (the grid's cell)
    img = QImage(200, 160, QImage.Format_ARGB32)
    img.fill(0)
    p = QPainter(img)
    S.paint_folder(p, QRectF(0, 0, 200, 160), [], red, "Red ones")
    p.end()
    front = img.pixelColor(40, 110)  # (the front, left of the name)
    assert front.red() > 150 and front.green() < 120  # red, not the usual yellow
    s.set_folder_color([str(new)], None, undoable=False)


def test_clip_marks_undo_redo_and_delete_from_their_right_click(app, window, clips):
    c = window.canvas
    window.resize(1400, 800)
    window.show()
    window.load([str(clips / "c0.mp4")])
    assert _wait(app, lambda: len(c.tiles) == 1 and c._bars_for(c.tiles[0]) is not None)
    t = c.tiles[0]
    at = [1.0]
    t.progress = lambda: (at[0], 10.0)
    window.mark_clip_in(t)  # I
    at[0] = 3.0
    window.mark_clip_out(t)  # O
    at[0] = 6.0
    window.mark_clip_in(t)
    assert t.clip_parts == [(1.0, 3.0)] and t.clip_in == 6.0
    # Undo and redo, one mark at a time
    window.undo()
    assert t.clip_in is None and t.clip_parts == [(1.0, 3.0)]
    window.undo()
    assert t.clip_in == 1.0 and t.clip_parts == []
    window.redo()
    window.redo()
    assert t.clip_parts == [(1.0, 3.0)] and t.clip_in == 6.0
    # Shift+I clears: undoable too
    window.clear_clip(t)
    assert t.clip_parts == [] and t.clip_in is None
    window.undo()
    assert t.clip_parts == [(1.0, 3.0)] and t.clip_in == 6.0
    # A right-click on the seek bar finds the mark under it
    seek = c._bars_for(t).controls["seek"]

    def x(sec):
        return seek.left() + seek.width() * sec / 10.0

    y = seek.center().y()
    assert c.clip_mark_at(t, QPointF(x(6.0), y)) == ("in", None)
    assert c.clip_mark_at(t, QPointF(x(2.0), y)) == ("part", 0)
    assert c.clip_mark_at(t, QPointF(x(8.5), y)) is None
    menu = window.clip_mark_menu(c.mapToGlobal(QPointF(x(2.0), y).toPoint()))
    texts = [a.text() for a in menu.actions() if a.text()]
    assert texts == ["Jump to 0:01", "Delete part 1 (0:01–0:03)", "Clear all clip parts"]
    next(a for a in menu.actions() if a.text().startswith("Delete part")).trigger()
    assert t.clip_parts == [] and t.clip_in == 6.0
    assert window._toast_action.text() == "Undo"
    window.delete_clip_mark(t, "in")
    assert t.clip_in is None
    window.undo()
    window.undo()
    assert t.clip_parts == [(1.0, 3.0)] and t.clip_in == 6.0
    window.clear_clip(t)
    c.remove_tiles(list(c.tiles))


def test_a_folder_is_tagged_shows_in_its_tag_and_plays_its_videos(app, window, talks,
                                                                  monkeypatch):
    from mosaicplayer import sidebar as S
    s, db = window.sidebar, window.library_db
    sub = talks / "Tagged"
    sub.mkdir()
    for n in ("b.mp4", "a.mp4"):
        (sub / n).write_bytes((talks / "t0.mp4").read_bytes())
    s.add_root(str(talks))
    s.show_location(str(talks))
    assert _wait(app, lambda: any(f.path == str(sub) for f in s.model.folders))
    # Tags… on a folder: the quick picker, for the folder
    window.tagging.edit_tags([str(sub)])
    picker = window._tag_picker
    assert picker.title.text() == "Tags of “Tagged”"
    picker.entry.setText("best of")
    picker.add_from_entry()
    picker.close()
    assert db.tags_of(str(sub)) == ["best of"]
    assert window.history.undo_label() == "Tag 1 folder"
    # The Tags column and the grid's dots
    assert _wait(app, lambda: s.model.tag_text.get(S._key(str(sub))) == "best of")
    assert len(s.model.tag_colors[S._key(str(sub))]) == 1
    # The tag's view: the folder, as a folder
    tid = db.tag_id("best of")
    s.show_location(f"{S.TAG}{tid}")
    assert _wait(app, lambda: [f.path for f in s.model.folders] == [str(sub)])
    assert all(i.kind != S.FOLDER for i in s.model.items)
    # Playing the tag plays the folder's videos
    assert S._tagged_media(db.tag_items(tid)) == [str(sub / "a.mp4"), str(sub / "b.mp4")]
    # Renamed: the tag goes with it
    s.show_location(str(talks))
    monkeypatch.setattr(window, "_ask_name", lambda *a, **k: ("Still tagged", True))
    window.rename_file(str(sub))
    new = talks / "Still tagged"
    assert _wait(app, lambda: window._job is None and new.is_dir())
    assert db.tags_of(str(new)) == ["best of"]


def test_a_click_on_the_black_bars_does_not_pause_only_one_on_the_picture(app, window, clips):
    window.resize(1500, 700)
    window.load([clips / "c0.mp4"])
    c = window.canvas
    assert _wait(app, lambda: len(c._layout_tiles) == 1)
    video = c.tiles[0]
    r = c._rect_of(video)
    video.aspect = 4.0  # a wide picture: black bars above and below it
    c.update()
    vr = c.video_rect(video)
    assert vr.top() > r.top() + 10
    bar = QPointF(r.center().x(), (r.top() + vr.top()) / 2)
    assert not c.on_picture(video, bar) and c.on_picture(video, r.center())
    was = video.paused
    _drag(app, c, bar, bar + QPointF(1, 0), steps=1)  # a click on the bar
    assert video.paused == was
    _drag(app, c, r.center(), r.center() + QPointF(1, 0), steps=1)  # on the picture
    assert video.paused != was
    # A double-click on the bar still goes solo, and doesn't toggle play either
    was = video.paused
    for kind, buttons in (("press", Qt.LeftButton), ("release", Qt.NoButton),
                          ("double", Qt.LeftButton), ("release", Qt.NoButton)):
        _mouse(c, kind, bar, buttons, Qt.LeftButton)  # what Qt sends for a double-click
    assert video.paused == was and c.solo is video
    c.set_solo(None)
    # A double-click on the picture: the first click's pause is undone, and solo
    for kind, buttons in (("press", Qt.LeftButton), ("release", Qt.NoButton),
                          ("double", Qt.LeftButton), ("release", Qt.NoButton)):
        _mouse(c, kind, r.center(), buttons, Qt.LeftButton)
    assert video.paused == was and c.solo is video
    c.set_solo(None)
    # Zoomed in, the picture covers the bars: a click there pauses
    video.set_view(2.0, badge=False)
    assert c.on_picture(video, bar)
    video.set_view(0.0, badge=False)
