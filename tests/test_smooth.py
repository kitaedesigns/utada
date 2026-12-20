"""Smooth motion (smooth.py): finding VapourSynth and the RIFE plugin, the
filter script and mpv's vf value. No VapourSynth needed."""

import os

from mosaicplayer import smooth


def test_finds_the_plugin_and_model_in_the_user_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("DIVA_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("PATH", "")
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setattr(smooth, "_registry_vapoursynth", lambda: [])
    found = smooth.find()
    assert found.vsscript is None and "VapourSynth" in found.problem
    folder = tmp_path / "rife"
    folder.mkdir()
    (folder / "VSScript.dll").write_bytes(b"")
    found = smooth.find()
    assert found.vsscript == str(folder) and "RIFE plugin" in found.problem
    (folder / "librife_windows_x86-64.dll").write_bytes(b"")
    (folder / "models" / "rife-v4.7").mkdir(parents=True)
    (folder / "models" / "rife-v4.6").mkdir()
    found = smooth.find()
    assert found.problem is None
    assert os.path.basename(found.plugin) == "librife_windows_x86-64.dll"
    assert os.path.basename(found.model) == "rife-v4.6"  # preferred over newer ones


def test_make_ready_writes_the_script_and_gives_the_vf(tmp_path, monkeypatch):
    monkeypatch.setenv("DIVA_CONFIG_DIR", str(tmp_path / "my config"))
    found = smooth.Found(str(tmp_path), str(tmp_path / "librife.dll"),
                         str(tmp_path / "rife-v4.6"), None)
    vf = smooth.make_ready(found)
    script = tmp_path / "my config" / "smooth" / "smooth.vpy"
    text = script.read_text(encoding="utf-8")
    compile(text, "smooth.vpy", "exec")  # valid Python
    assert repr(str(tmp_path / "librife.dll")) in text and "display_fps" in text
    n = len(str(script).encode("utf-8"))
    assert vf == f"@smooth:vapoursynth=file=%{n}%{script}"  # mpv's %length% quoting
    assert os.environ["PATH"].split(os.pathsep)[0] == str(tmp_path)
    compile(smooth.script_text(None, None), "smooth.vpy", "exec")
