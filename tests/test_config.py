import json

from PySide6.QtCore import QSettings

from mosaicplayer import settings_file
from mosaicplayer.config import Config


def _fresh():
    """No settings.json: the next load starts from the defaults."""
    settings_file.settings_path().unlink(missing_ok=True)


def _store(**values):
    """settings.json with just these settings (as a hand-edited file might have)."""
    settings_file.write_section("settings", values)


def test_damaged_and_unknown_values_fall_back_to_defaults(isolated_settings):
    _store(gap="lots", layout_mode="spiral", max_crop=0.9, render_threads=0, titles="always",
           layout_effort="nan", recent_limit=-3, max_gpu_tiles=True, hide_cursor_ms=1e9,
           library_roots="D:/one", unknown_key={"from": "a newer version"},
           config_version="x")
    cfg = Config.load()
    defaults = Config()
    assert cfg.gap == defaults.gap
    assert cfg.layout_mode == defaults.layout_mode
    assert cfg.max_crop == 0.4  # clamped
    assert cfg.render_threads == 1
    assert cfg.titles == "always"  # valid values still load
    assert cfg.layout_effort == defaults.layout_effort  # NaN would pass a clamp
    assert (cfg.recent_limit, cfg.hide_cursor_ms) == (0, 60000)
    assert cfg.max_gpu_tiles == defaults.max_gpu_tiles  # true is not a number
    assert cfg.library_roots == ["D:/one"]  # a single value where a list goes


def test_save_and_load_round_trip(isolated_settings):
    _fresh()
    cfg = Config(gap=6, layout_mode="rows", recent_files=["/a.gpls"], start_muted=False)
    cfg.save()
    again = Config.load()
    assert (again.gap, again.layout_mode, again.recent_files, again.start_muted) == \
        (6, "rows", ["/a.gpls"], False)


def test_ctrl_c_and_sigterm_close_cleanly(tmp_path):
    import os
    import shutil
    import signal
    import subprocess
    import sys
    import time

    import pytest
    if sys.platform == "win32":
        pytest.skip("POSIX signals (Windows can't send SIGINT/SIGTERM to a child this way)")
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")) or not shutil.which("ffmpeg"):
        pytest.skip("needs a display and ffmpeg")
    clip = tmp_path / "c.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i",
                    "testsrc2=size=320x180:rate=25:duration=3", "-pix_fmt", "yuv420p", str(clip)],
                   check=True)
    env = dict(os.environ, MOSAICPLAYER_NO_VSYNC="1", XDG_CONFIG_HOME=str(tmp_path / "config"),
               PYTHONPATH=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    for sig in (signal.SIGINT, signal.SIGTERM):
        proc = subprocess.Popen([sys.executable, "-m", "mosaicplayer", str(clip), "--no-save-config"],
                                env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        time.sleep(4)
        proc.send_signal(sig)
        out, _ = proc.communicate(timeout=10)
        assert proc.returncode == 0, (sig, out.decode()[-800:])
        assert b"Destroyed while thread" not in out


def test_command_line_overrides_are_not_saved(isolated_settings):
    from mosaicplayer.__main__ import apply_overrides
    _fresh()
    Config(layout_mode="puzzle", gap=2).save()
    cfg = Config.load()
    apply_overrides(cfg, {"layout_mode": "rows", "gap": 10})
    assert cfg.layout_mode == "rows" and cfg.gap == 10  # in effect for this run
    cfg.save()
    again = Config.load()
    assert again.layout_mode == "puzzle" and again.gap == 2  # not saved
    cfg.gap = 6  # changed in the app afterwards and saved as default
    cfg.save_as_default(["gap"])
    assert Config.load().gap == 6
    assert Config.load().layout_mode == "puzzle"
    apply_overrides(cfg, {"decoder_mode": "cpu"})
    cfg.save()
    assert Config.load().decoder_mode == "gpu-zero-copy"  # a global setting override isn't saved either


def test_settings_from_the_old_name_are_imported_once(isolated_settings):
    from mosaicplayer.config import import_old_settings
    _fresh()
    for name in ("mosaicplayer", "window"):
        QSettings("mosaicplayer", name).clear()
    old = QSettings("gridmosaic", "gridmosaic")
    old.setValue("max_crop", 0.0)
    old.setValue("gap", 6)
    old.sync()
    QSettings("gridmosaic", "window").setValue("last_dir", "/videos")
    import_old_settings()
    cfg = Config.load()
    assert (cfg.max_crop, cfg.gap) == (0.0, 6)
    assert settings_file.section("window")["last_dir"] == "/videos"
    cfg.gap = 8
    cfg.save_as_default()
    import_old_settings()  # already has settings: not overwritten again
    assert Config.load().gap == 8


def test_playlist_settings_stay_out_of_the_defaults(isolated_settings):
    _fresh()
    cfg = Config.load()
    cfg.layout_mode, cfg.gap, cfg.titles = "rows", 10, "always"  # from the menus
    assert not cfg.is_default()
    cfg.save()
    saved = Config.load()
    assert (saved.layout_mode, saved.gap) == ("grid", 2)  # playlist settings: not saved
    assert saved.titles == "always"  # global settings are saved as before
    cfg.use_defaults()
    assert (cfg.layout_mode, cfg.gap) == ("grid", 2) and cfg.is_default()
    cfg.layout_mode = "grid"
    cfg.save_as_default()
    assert Config.load().layout_mode == "grid"


def test_settings_from_a_playlist_are_checked():
    cfg = Config()
    cfg.apply_playlist_settings({"layout_mode": "columns", "gap": 999, "max_crop": "nan",
                                 "size_balance": "wobbly", "fixed_cols": True,
                                 "end_action": "next", "decoder_mode": "cpu"})
    assert cfg.layout_mode == "columns" and cfg.end_action == "next"
    assert cfg.gap == 40  # clamped
    assert cfg.max_crop == 0.0 and cfg.size_balance == "equal" and cfg.fixed_cols == 0
    assert cfg.decoder_mode == "gpu-zero-copy"  # not a playlist setting
    cfg.apply_playlist_settings("not a dict")


def test_v3_moves_old_decoder_defaults_to_the_gpu(isolated_settings):
    _store(decoder_mode="auto", gpu_budget_mpx=1200.0,  # MosaicPlayer's defaults, saved
           config_version=2)                             # by an earlier run
    cfg = Config.load()
    assert (cfg.decoder_mode, cfg.gpu_budget_mpx) == ("gpu-zero-copy", 6000.0)  # v3, then v5
    cfg.decoder_mode = "auto"  # chosen again in Settings: kept from now on
    cfg.save()
    assert Config.load().decoder_mode == "auto"
    _store(decoder_mode="cpu", config_version=2)  # a deliberate older choice is kept
    assert Config.load().decoder_mode == "cpu"


def test_v4_shows_whole_pictures_in_a_grid(isolated_settings):
    _store(layout_mode="puzzle", max_crop=0.15, config_version=3)  # MosaicPlayer's defaults
    cfg = Config.load()
    assert (cfg.layout_mode, cfg.max_crop) == ("grid", 0.0)
    assert cfg.is_default()  # and they are the defaults now, not playlist changes
    _store(layout_mode="rows", max_crop=0.2, config_version=3)  # your own choice stays
    assert (Config.load().layout_mode, Config.load().max_crop) == ("rows", 0.2)

def test_v5_moves_to_zero_copy_with_an_automatic_api(isolated_settings):
    import sys
    old_api = "d3d11va" if sys.platform == "win32" else "nvdec"
    _store(decoder_mode="gpu-copy", hwdec_api=old_api, config_version=4)  # v4 defaults
    cfg = Config.load()
    assert (cfg.decoder_mode, cfg.hwdec_api) == ("gpu-zero-copy", "auto")
    _store(decoder_mode="cpu", hwdec_api="vulkan", config_version=4)  # your own choices
    assert (Config.load().decoder_mode, Config.load().hwdec_api) == ("cpu", "vulkan")


def test_v6_new_tiles_are_heard(isolated_settings):
    assert Config().autoplay_audio == "all"
    _store(autoplay_audio="first", config_version=5)  # the old default
    assert Config.load().autoplay_audio == "all"
    _store(autoplay_audio="none", config_version=5)  # a deliberate choice stays
    assert Config.load().autoplay_audio == "none"
    _store(autoplay_audio="first", config_version=6)  # chosen after the change: kept
    assert Config.load().autoplay_audio == "first"


def test_v9_the_library_starts_at_a_third_of_the_window(isolated_settings):
    # (v7 widened it by the folder tree; v9 then starts it again at a third.)
    assert Config().library_width == 0  # 0: a third of the window
    _store(library_width=300, config_version=6)
    cfg = Config.load()
    assert cfg.library_width == 0 and cfg.library_tree_open
    _store(library_width=700, config_version=8)  # set before the change: a third, once
    assert Config.load().library_width == 0
    _store(library_width=700, config_version=10)  # dragged since: kept
    assert Config.load().library_width == 700


def test_v10_the_library_opens_at_two_columns_a_pane(isolated_settings):
    # (2026-12-14: as wide as two thumbnail columns in each pane, at a new size.)
    assert Config().library_width == 0 and Config().library_thumb == 120
    _store(library_width=700, library_thumb=200, library_tree_width=260,
           library_pane2={"library_thumb": 90, "library_folder": "C:\\x"}, config_version=9)
    cfg = Config.load()
    assert (cfg.library_width, cfg.library_thumb, cfg.library_tree_width) == (0, 120, 180)
    assert cfg.library_pane2 == {"library_thumb": 120, "library_folder": "C:\\x"}
    _store(library_width=700, library_thumb=200, config_version=10)  # chosen since: kept
    cfg = Config.load()
    assert (cfg.library_width, cfg.library_thumb) == (700, 200)


def test_v8_the_wall_starts_empty(isolated_settings):
    assert Config().restore_session is False
    _store(restore_session=True, config_version=7)  # on from before: off once
    assert Config.load().restore_session is False
    _store(restore_session=True, config_version=8)  # turned on again since: kept
    assert Config.load().restore_session is True


def test_details_panel_settings(isolated_settings):
    c = Config()
    assert (c.details_open, c.details_width, c.hide_panels_fullscreen) == (False, 300, True)
    _store(details_open=True, details_width=900, config_version=8)
    loaded = Config.load()
    assert loaded.details_open is True and loaded.details_width == 400  # 240-400 px
    _store(details_width=10, config_version=8)
    assert Config.load().details_width == 240


def test_decoder_policy_picks_zero_copy_only_where_opengl_takes_it(monkeypatch):
    import pytest
    import sys
    try:
        from mosaicplayer import tile as T
    except (ImportError, OSError):
        pytest.skip("needs libmpv")
    monkeypatch.setattr(T, "has_nvidia", lambda: True)
    p = T.DecoderPolicy(mode="gpu-zero-copy", hwdec_api="auto")
    if sys.platform == "win32":
        assert p.gpu_hwdec == "nvdec,d3d11va-copy" and p.interop == "auto"
    monkeypatch.setattr(T, "has_nvidia", lambda: False)
    if sys.platform == "win32":
        assert p.gpu_hwdec == "d3d11va-copy" and p.interop == "no"  # no D3D11-OpenGL interop
    assert T.DecoderPolicy(mode="gpu-copy", hwdec_api="nvdec").gpu_hwdec == "nvdec-copy"
    assert T.DecoderPolicy(mode="gpu-copy", hwdec_api="nvdec").interop == "no"


# --- settings.json (plan 2.8) ------------------------------------------------

def test_settings_file_is_versioned_json_and_keeps_unknown_sections(isolated_settings):
    _fresh()
    settings_file.write_section("from_a_newer_version", {"x": 1})
    Config(gap=7).save()
    data = json.loads(settings_file.settings_path().read_text(encoding="utf-8"))
    assert data["schema_version"] == settings_file.SCHEMA_VERSION
    assert data["settings"]["gap"] == 7 and data["from_a_newer_version"] == {"x": 1}
    assert not list(settings_file.config_dir().glob(".settings.*.tmp"))  # swapped in whole


def test_missing_settings_file_starts_clean(isolated_settings):
    _fresh()
    for name in ("mosaicplayer", "window"):
        QSettings("mosaicplayer", name).clear()
    assert Config.load() == Config()
    assert settings_file.take_problem() is None


def test_corrupt_settings_file_is_backed_up_and_replaced(isolated_settings):
    folder = settings_file.config_dir()
    for old in folder.glob("settings.corrupt-*.json"):
        old.unlink()
    for text in ('{"settings": {"gap": 9}', "[1, 2]", "\x00\xff garbage"):
        settings_file.settings_path().write_text(text, encoding="utf-8")
        assert Config.load() == Config()  # defaults
        assert "damaged" in settings_file.take_problem()
        assert settings_file.take_problem() is None  # said once
        assert not settings_file.settings_path().exists()
        backups = list(folder.glob("settings.corrupt-*.json"))
        assert backups and backups[0].read_text(encoding="utf-8") == text
        for b in backups:
            b.unlink()
        Config(gap=5).save()  # and a good file is written again
        assert Config.load().gap == 5


def test_qsettings_of_earlier_versions_are_imported_once(isolated_settings):
    from PySide6.QtCore import QByteArray
    from mosaicplayer.config import import_old_settings
    _fresh()
    store = QSettings("mosaicplayer", "mosaicplayer")
    store.clear()
    store.setValue("gap", "12")  # INI files give strings back
    store.setValue("library_roots", ["D:/a", "E:/b"])
    store.setValue("start_muted", "false")
    store.setValue("config_version", 4)
    store.sync()
    window = QSettings("mosaicplayer", "window")
    window.clear()
    window.setValue("geometry", QByteArray(b"\x01\xd9\xd0\xcb"))
    window.setValue("fullscreen", "true")
    window.sync()
    import_old_settings()
    cfg = Config.load()
    assert (cfg.gap, cfg.library_roots, cfg.start_muted) == (12, ["D:/a", "E:/b"], False)
    win = settings_file.section("window")
    assert win["fullscreen"] is True
    assert QByteArray.fromBase64(win["geometry"].encode()) == QByteArray(b"\x01\xd9\xd0\xcb")
    store.setValue("gap", "20")
    store.sync()
    import_old_settings()  # settings.json exists now: not imported again
    assert Config.load().gap == 12


def test_session_round_trip():
    from mosaicplayer.playlist import Entry, Playlist, session_from_dict, session_to_dict
    entries = [Entry("D:/v/a.mp4", muted=False, volume=0.5, position=12.5, paused=True),
               Entry("D:/v/b.gif", queue=["D:/v/b.gif", "D:/v/c.gif"])]
    data = session_to_dict(Playlist(entries, {"gm": {"gap": 4}}), save_positions=True)
    back = session_from_dict(json.loads(json.dumps(data)))
    assert [e.path for e in back.entries] == ["D:/v/a.mp4", "D:/v/b.gif"]
    a, b = back.entries
    assert (a.muted, a.volume, a.position, a.paused) == (False, 0.5, 12.5, True)
    assert b.queue == ["D:/v/b.gif", "D:/v/c.gif"] and back.params == {"gm": {"gap": 4}}
    no_pos = session_from_dict(session_to_dict(Playlist(entries), save_positions=False))
    assert no_pos.entries[0].position == 0
    damaged = session_from_dict({"tiles": [{"path": 3}, "x", {"path": "D:/ok.mp4",
                                                              "volume": "loud"}], "params": []})
    assert [e.path for e in damaged.entries] == ["D:/ok.mp4"]
    assert damaged.entries[0].volume == 1.0 and damaged.params == {}
    assert session_from_dict(None).entries == []
