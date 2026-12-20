"""Smooth motion: RIFE frame interpolation through mpv's VapourSynth filter.

The idea comes from mpv-RIFE (github.com/Lafourkad/mpv-RIFE, MIT): run RIFE
(the VapourSynth-RIFE-ncnn-Vulkan plugin, on the GPU through Vulkan) as a
``vapoursynth`` video filter, so a 24 or 30 fps video plays at the screen's
rate with made-up in-between frames. The script here is this app's own.

Nothing is bundled or downloaded (no network, build plan rule 7): the person
installs VapourSynth and the RIFE plugin once (docs/SMOOTH-MOTION.md). This
module finds them, writes the filter script with their paths, and gives the
``vf`` value a tile sets. RIFE is heavy, so the window only puts it on one
video at a time (Browse's preview, or the wall's focused or only video).
"""

from __future__ import annotations

import glob
import os
import sys
from dataclasses import dataclass

from .settings_file import config_dir

LABEL = "@smooth"  # the filter's label in mpv's vf list
MODEL_INDEX = 23  # rife-v4.6 in the plugin's model list (as mpv-RIFE uses it)
_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@dataclass
class Found:
    vsscript: str | None  # VSScript.dll's folder
    plugin: str | None  # librife.dll (None: not found)
    model: str | None  # a rife-v4* model folder (None: the plugin's default)
    problem: str | None  # what is missing, in words; None when ready


def user_folder() -> str:
    """Where the person can put librife.dll and its model folder (or a portable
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


def _vsscript_folder() -> str | None:
    places = [user_folder(), os.path.join(user_folder(), "vapoursynth"),
              os.path.join(_REPO, "vendor", "vapoursynth"), *_registry_vapoursynth(),
              *os.environ.get("PATH", "").split(os.pathsep)]
    for folder in places:
        if folder and os.path.isfile(os.path.join(folder, "VSScript.dll")):
            return folder
    return None


def _plugin_folders(vsscript: str | None) -> list[str]:
    appdata = os.environ.get("APPDATA", "")
    places = [user_folder(), os.path.join(_REPO, "vendor", "rife"),
              os.path.join(appdata, "VapourSynth", "plugins64")]
    if vsscript:
        places += [os.path.join(vsscript, "vs-plugins"),
                   os.path.join(vsscript, "vapoursynth64", "plugins"),
                   os.path.join(vsscript, "plugins")]
    return places


def _model_near(plugin: str) -> str | None:
    """A rife-v4* folder next to the plugin (or in its models folder): v4.6 if
    there, else the newest."""
    here = os.path.dirname(plugin)
    found = [d for pattern in ("rife-v4*", os.path.join("models", "rife-v4*"))
             for d in glob.glob(os.path.join(glob.escape(here), pattern)) if os.path.isdir(d)]
    if not found:
        return None
    for d in found:
        if os.path.basename(d) == "rife-v4.6":
            return d
    return sorted(found)[-1]


def find() -> Found:
    vsscript = _vsscript_folder()
    plugin = None
    for folder in _plugin_folders(vsscript):
        # librife.dll, or a release's own name (librife_windows_x86-64.dll)
        names = sorted(glob.glob(os.path.join(glob.escape(folder), "librife*.dll"))) if folder else []
        if names:
            plugin = names[0]
            break
    model = _model_near(plugin) if plugin else None
    problem = None
    if vsscript is None:
        problem = "VapourSynth isn't installed (VSScript.dll not found)"
    elif plugin is None:
        problem = "the RIFE plugin isn't installed (librife.dll not found)"
    return Found(vsscript, plugin, model, problem)


_path_added: set[str] = set()


def make_ready(found: Found) -> str:
    """Let libmpv load VSScript.dll (its folder goes on PATH, once) and write
    the filter script; returns the ``vf`` value for a tile."""
    if found.vsscript and found.vsscript not in _path_added:
        os.environ["PATH"] = found.vsscript + os.pathsep + os.environ.get("PATH", "")
        _path_added.add(found.vsscript)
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
    try:
        rgb = core.rife.RIFE(rgb, model={MODEL_INDEX}, model_path=MODEL, **args) if MODEL \\
            else core.rife.RIFE(rgb, model={MODEL_INDEX}, **args)
    except vs.Error:
        rgb = core.rife.RIFE(rgb, model_path=MODEL, **args) if MODEL else core.rife.RIFE(rgb, **args)
    clip = core.resize.Bicubic(rgb, format=video_in.format.id, matrix_s=matrix)
clip.set_output()
'''
