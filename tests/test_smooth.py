"""Smooth motion (smooth.py): finding VapourSynth and the RIFE plugin, the
filter script and mpv's vf value. No VapourSynth needed."""

import os

from mosaicplayer import smooth


def test_finds_vapoursynth_the_plugin_and_its_model(tmp_path, monkeypatch):
    monkeypatch.setenv("DIVA_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("PATH", "")
    monkeypatch.delenv("VSSCRIPT_PATH", raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setattr(smooth, "_registry_vapoursynth", lambda: [])
    monkeypatch.setattr(smooth, "_package_folder", lambda: None)
    monkeypatch.setattr(smooth, "_REPO", str(tmp_path / "repo"))
    found = smooth.find()
    assert found.vsscript is None and "VapourSynth" in found.problem
    folder = tmp_path / "rife"
    folder.mkdir()
    (folder / "vsscript.dll").write_bytes(b"")
    found = smooth.find()
    assert os.path.normcase(found.vsscript) == os.path.normcase(str(folder / "VSScript.dll"))
    assert "RIFE plugin" in found.problem
    (folder / "librife_windows_x86-64.dll").write_bytes(b"")
    found = smooth.find()
    assert os.path.basename(found.plugin) == "librife_windows_x86-64.dll"
    assert "model" in found.problem
    (folder / "rife-v4.6").mkdir()  # mpv-RIFE's layout: given as model_path
    found = smooth.find()
    assert found.problem is None and found.model == str(folder / "rife-v4.6")
    (folder / "models" / "rife-v4.6_ensembleFalse").mkdir(parents=True)  # the plugin's own
    found = smooth.find()
    assert found.problem is None and found.model is None  # model 23 finds it
    monkeypatch.setenv("VSSCRIPT_PATH", str(tmp_path / "elsewhere.dll"))
    (tmp_path / "elsewhere.dll").write_bytes(b"")
    assert smooth.find().vsscript == str(tmp_path / "elsewhere.dll")  # named first


def test_make_ready_writes_the_script_and_gives_the_vf(tmp_path, monkeypatch):
    monkeypatch.setenv("DIVA_CONFIG_DIR", str(tmp_path / "my config"))
    monkeypatch.setenv("PATH", os.environ.get("PATH", ""))  # (restored afterwards)
    monkeypatch.setenv("VSSCRIPT_PATH", "")
    found = smooth.Found(str(tmp_path), str(tmp_path / "librife.dll"),
                         str(tmp_path / "rife-v4.6"), None)
    vf = smooth.make_ready(found)
    script = tmp_path / "my config" / "smooth" / "smooth.vpy"
    text = script.read_text(encoding="utf-8")
    compile(text, "smooth.vpy", "exec")  # valid Python
    assert repr(str(tmp_path / "librife.dll")) in text and "display_fps" in text
    n = len(str(script).encode("utf-8"))
    assert vf == f"@smooth:vapoursynth=file=%{n}%{script}"  # mpv's %length% quoting
    assert os.environ["PATH"].split(os.pathsep)[0] == str(tmp_path.parent)
    assert os.environ["VSSCRIPT_PATH"] == str(tmp_path)
    compile(smooth.script_text(None, None), "smooth.vpy", "exec")


def test_a_pip_vapoursynth_needs_its_config(tmp_path, monkeypatch):
    package = tmp_path / "venv" / "Lib" / "site-packages" / "vapoursynth"
    package.mkdir(parents=True)
    dll = str(package / "vsscript.dll")
    monkeypatch.setattr(smooth, "_package_folder", lambda: str(package))
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    assert not smooth.configured(dll)  # a venv: no python.exe next to Lib
    assert smooth.configured(str(tmp_path / "VSScript.dll"))  # another install: nothing needed
    conf = tmp_path / "appdata" / "vapoursynth" / "vapoursynth.toml"
    conf.parent.mkdir(parents=True)
    conf.write_text(f'"{dll.lower()}" = ["python.exe","python312.dll",1]\n'.replace("\\", "\\\\"),
                    encoding="utf-8")
    assert smooth.configured(dll)
