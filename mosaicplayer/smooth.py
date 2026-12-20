"""Smooth motion: RIFE frame interpolation through mpv's VapourSynth filter.

The idea comes from mpv-RIFE (github.com/Lafourkad/mpv-RIFE, MIT): run RIFE
(the VapourSynth-RIFE-ncnn-Vulkan plugin, on the GPU through Vulkan) as a
``vapoursynth`` video filter, so a 24 or 30 fps video plays at the screen's
rate with made-up in-between frames. The script here is this app's own.

The app never downloads (no network, build plan rule 7): tools/get_smooth.ps1
installs VapourSynth (into the app's .venv) and the RIFE plugin and model (into
vendor/rife) once; see docs/SMOOTH-MOTION.md. This module finds them, writes the filter script with their paths, and gives the
``vf`` value a tile sets. RIFE is heavy, so the window only puts it on one
video at a time (Browse's preview, or the wall's focused or only video).
"""

from __future__ import annotations

import glob
import importlib.util
import os
import sys
from dataclasses import dataclass

from .settings_file import config_dir

LABEL = "@smooth"  # the filter's label in mpv's vf list
MODEL_INDEX = 23  # rife-v4.6 (ensemble off) in the plugin's model list, as mpv-RIFE uses
_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@dataclass
class Found:
    vsscript: str | None  # VSScript.dll (None: not found)
    plugin: str | None  # librife*.dll (None: not found)
    model: str | None  # a "rife-v4.6" folder given as model_path (None: the plugin's models)
    problem: str | None  # what is missing, in words; None when ready


def user_folder() -> str:
    """Where the person can put librife.dll and its models (or a portable
    VapourSynth): %APPDATA%\\Diva Video Player\\rife."""
    return str(config_dir() / "rife")


def _registry_vapoursynth() -> list[str]:
    if sys.platform != "win32":
        return []
    import winreg
    out = []
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (0, winreg.KEY_WOW64_64KEY):
            try:
                with winreg.OpenKey(root, r"SOFTWARE\VapourSynth", 0,
                                    winreg.KEY_READ | view) as key:
                    for name in ("VSScriptDLL", "Path"):
                        try:
                            value = winreg.QueryValueEx(key, name)[0]
                        except OSError:
                            continue
                        out.append(os.path.dirname(value) if value.lower().endswith(".dll")
                                   else value)
            except OSError:
                continue
    return out


def _package_folder() -> str | None:
    """The vapoursynth package in this Python (pip install vapoursynth; the
    tools/get_smooth.ps1 way): its vsscript.dll joins the interpreter already
    running here, so there is one Python in the process."""
    try:
        spec = importlib.util.find_spec("vapoursynth")
    except (ImportError, ValueError):
        return None
    if spec is None:
        return None
    if spec.submodule_search_locations:
        return list(spec.submodule_search_locations)[0]
    return os.path.dirname(spec.origin) if spec.origin else None


def _vsscript() -> str | None:
    """VSScript.dll: VSSCRIPT_PATH if set, this Python's vapoursynth package,
    the user folder, a registered install, then PATH."""
    named = os.environ.get("VSSCRIPT_PATH", "")
    if named and os.path.isfile(named):
        return named
    places = [_package_folder(), user_folder(), os.path.join(user_folder(), "vapoursynth"),
              *_registry_vapoursynth(), *os.environ.get("PATH", "").split(os.pathsep)]
    for folder in places:
        path = os.path.join(folder, "VSScript.dll") if folder else ""
        if path and os.path.isfile(path):  # (any case: vsscript.dll in the wheel)
            return path
    return None


def _plugin_folders(vsscript: str | None) -> list[str]:
    appdata = os.environ.get("APPDATA", "")
    places = [user_folder(), os.path.join(_REPO, "vendor", "rife"),
              os.path.join(appdata, "VapourSynth", "plugins64")]
    if vsscript:
        here = os.path.dirname(vsscript)
        places += [os.path.join(here, "plugins"), os.path.join(here, "vs-plugins"),
                   os.path.join(here, "vapoursynth64", "plugins")]
    return places


def _has_model(plugin: str) -> tuple[bool, str | None]:
    """(a model is there, the folder to give as model_path). The plugin's own
    layout is models/rife-v4.6_ensembleFalse next to it (model 23 finds it);
    mpv-RIFE's is a rife-v4.6 folder next to it (given as model_path)."""
    here = os.path.dirname(plugin)
    if os.path.isdir(os.path.join(here, "models", "rife-v4.6_ensembleFalse")):
        return True, None
    own = os.path.join(here, "rife-v4.6")
    if os.path.isdir(own):
        return True, own
    return False, None


def find() -> Found:
    vsscript = _vsscript()
    plugin = None
    for folder in _plugin_folders(vsscript):
        # librife.dll, or a release's own name (librife_windows_x86-64.dll)
        names = sorted(glob.glob(os.path.join(glob.escape(folder), "librife*.dll"))) if folder else []
        if names:
            plugin = names[0]
            break
    has_model, model = _has_model(plugin) if plugin else (False, None)
    problem = None
    if vsscript is None:
        problem = "VapourSynth isn't installed (VSScript.dll not found)"
    elif plugin is None:
        problem = "the RIFE plugin isn't installed (librife.dll not found)"
    elif not has_model:
        problem = ("the RIFE model isn't there (models\\rife-v4.6_ensembleFalse next to "
                   "the plugin)")
    return Found(vsscript, plugin, model, problem)


_path_added: set[str] = set()


def make_ready(found: Found) -> str:
    """Let libmpv load VSScript.dll (it reads VSSCRIPT_PATH; the folder also
    goes on PATH, once) and write the filter script; returns the ``vf`` value
    for a tile."""
    if found.vsscript:
        os.environ["VSSCRIPT_PATH"] = found.vsscript
        here = os.path.dirname(found.vsscript)
        if here not in _path_added:
            os.environ["PATH"] = here + os.pathsep + os.environ.get("PATH", "")
            _path_added.add(here)
    folder = config_dir() / "smooth"
    folder.mkdir(parents=True, exist_ok=True)
    script = folder / "smooth.vpy"
    text = script_text(found.plugin, found.model)
    if not script.exists() or script.read_text(encoding="utf-8") != text:
        script.write_text(text, encoding="utf-8")
    return vf_value(str(script))


def vf_value(script: str) -> str:
    # mpv's %length% quoting: the path's colon and backslashes stay as they are.
    return f"{LABEL}:vapoursynth=file=%{len(script.encode('utf-8'))}%{script}"


def script_text(plugin: str | None, model: str | None) -> str:
    """The VapourSynth script. mpv gives it ``video_in``, ``container_fps`` and
    ``display_fps``. The video goes up to the screen's rate (RIFE makes any
    rate: 24 fps becomes 60 on a 60 Hz screen); one already at or near the
    screen's rate passes through untouched."""
    return f'''# Written by Diva Video Player (smooth.py): RIFE frame interpolation.
import vapoursynth as vs
core = vs.core
PLUGIN = {plugin!r}
MODEL = {model!r}
if not hasattr(core, "rife") and PLUGIN:
    core.std.LoadPlugin(PLUGIN)
clip = video_in
src = container_fps if container_fps and container_fps > 1 else 24000 / 1001
target = display_fps if display_fps and display_fps > 1 else 60.0
if target > src * 1.05:
    clip = core.std.AssumeFPS(clip, fpsnum=round(src * 1000), fpsden=1000)
    matrix = "709" if clip.height >= 720 else "170m"
    if hasattr(core, "misc"):
        clip = core.misc.SCDetect(clip, threshold=0.1)  # no blends across cuts
    rgb = core.resize.Bicubic(clip, format=vs.RGBS, matrix_in_s=matrix)
    args = dict(fps_num=round(target * 1000), fps_den=1000, gpu_id=0, gpu_thread=2,
                sc=hasattr(core, "misc"), tta=False, uhd=clip.height > 1440)
    if MODEL:
        args["model_path"] = MODEL  # (supersedes model)
    rgb = core.rife.RIFE(rgb, model={MODEL_INDEX}, **args)
    clip = core.resize.Bicubic(rgb, format=video_in.format.id, matrix_s=matrix)
clip.set_output()
'''
