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
import subprocess
import sys
import tomllib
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


def _config_file() -> str:
    """VapourSynth's own runtime configuration (``vapoursynth config`` writes it)."""
    return os.path.join(os.environ.get("APPDATA", ""), "vapoursynth", "vapoursynth.toml")


def configured(vsscript: str) -> bool:
    """A pip-installed VapourSynth needs ``vapoursynth config`` once, telling its
    vsscript.dll which Python to use; without it libmpv's filter fails ("Python
    executable and library path couldn't be determined") and mpv plays on
    without it. Other installs (the installer, a portable one) need nothing."""
    package = _package_folder()
    if not package or os.path.normcase(os.path.dirname(vsscript)) != os.path.normcase(package):
        return True
    root = os.path.dirname(os.path.dirname(os.path.dirname(package)))  # (python.exe's folder)
    if os.path.isfile(os.path.join(root, "python.exe")) and os.path.isfile(
            os.path.join(root, "python3.dll")):
        return True  # VapourSynth's "implicit config": a plain (not venv) Python
    try:
        with open(_config_file(), "rb") as f:
            keys = tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError):
        return False
    return any(os.path.normcase(k) == os.path.normcase(vsscript) for k in keys)


def configure() -> bool:
    """Run ``python -m vapoursynth config`` for this Python (no console window)."""
    folder = os.path.dirname(sys.executable)
    python = os.path.join(folder, "python.exe")
    if not os.path.isfile(python):
        python = sys.executable
    try:
        subprocess.run([python, "-m", "vapoursynth", "config"], capture_output=True, timeout=60,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return False
    return True


_path_added: set[str] = set()


def make_ready(found: Found) -> str:
    """Let libmpv load VSScript.dll (it reads VSSCRIPT_PATH; the folder also
    goes on PATH, once) and write the filter script; returns the ``vf`` value
    for a tile."""
    if found.vsscript and not configured(found.vsscript):
        configure()
        if not configured(found.vsscript):
            raise OSError("VapourSynth isn't configured for this Python "
                          "(run: python -m vapoursynth config)")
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


RATE_VARIABLE = "DIVA_SMOOTH_FPS"
RIFE_MPX = 90  # megapixels of new frames a second RIFE keeps up with (RTX 5070 Ti: ~100)
MIN_HEIGHT = 540  # frames made no smaller than this (fewer of them instead)


def set_rate(fps: float):
    """The rate to make: the screen's refresh rate. mpv doesn't know it while
    it draws into the app (its ``display_fps`` stays 0), and the script runs
    in this process's Python, so it reads it from here (each file it opens)."""
    if fps and fps > 1:
        os.environ[RATE_VARIABLE] = f"{fps:.3f}"


def vf_value(script: str) -> str:
    # mpv's %length% quoting: the path's colon and backslashes stay as they are.
    return f"{LABEL}:vapoursynth=file=%{len(script.encode('utf-8'))}%{script}"


def script_text(plugin: str | None, model: str | None) -> str:
    """The VapourSynth script. mpv gives it ``video_in``, ``container_fps`` and
    ``display_fps``; the app gives the screen's rate (``set_rate``).

    The rate made is a whole multiple of the video's (no judder): as many
    times as fit the screen's rate (30 fps: 60 on a 60 Hz screen, 120 on a
    120 or 144 Hz one). RIFE can only make about RIFE_MPX megapixels of frames
    a second (measured: an RTX 5070 Ti makes ~50 fps of 1080p, ~100 of 720p),
    so the frames are made smaller when needed to keep up, never below
    MIN_HEIGHT lines (fewer multiples instead), and mpv scales them up as it
    draws. A video already at the screen's rate passes through."""
    return f'''# Written by Diva Video Player (smooth.py): RIFE frame interpolation.
import math
import os
import vapoursynth as vs
core = vs.core
PLUGIN = {plugin!r}
MODEL = {model!r}
RIFE_MPX = {RIFE_MPX}  # megapixels a second RIFE keeps up with
MIN_HEIGHT = {MIN_HEIGHT}
if not hasattr(core, "rife") and PLUGIN:
    core.std.LoadPlugin(PLUGIN)
clip = video_in
src = container_fps if container_fps and container_fps > 1 else 24000 / 1001
try:
    rate = float(os.environ.get("{RATE_VARIABLE}") or 0)  # the app's screen
except ValueError:
    rate = 0.0
if rate <= 1:
    rate = display_fps if display_fps and display_fps > 1 else 60.0
times = int(rate / src + 0.05)
w, h = clip.width, clip.height
low_h = min(h, MIN_HEIGHT)
low_px = w * low_h / h * low_h
while times > 2 and src * times * low_px / 1e6 > RIFE_MPX:
    times -= 1  # fewer in-between frames before a picture too small
if times >= 2:
    scale = min(1.0, math.sqrt(RIFE_MPX * 1e6 / (src * times * w * h)))
    if scale < 1.0:
        h2 = max(low_h, int(h * scale) // 8 * 8)
        w2 = max(16, int(w * h2 / h) // 8 * 8)
    else:
        w2, h2 = w, h
    clip = core.std.AssumeFPS(clip, fpsnum=round(src * 1000), fpsden=1000)
    matrix = "709" if h >= 720 else "170m"
    if hasattr(core, "misc"):
        clip = core.misc.SCDetect(clip, threshold=0.1)  # no blends across cuts
    rgb = core.resize.Bicubic(clip, width=w2, height=h2, format=vs.RGBS, matrix_in_s=matrix)
    args = dict(fps_num=round(src * times * 1000), fps_den=1000, gpu_id=0, gpu_thread=4,
                sc=hasattr(core, "misc"), tta=False, uhd=h2 > 1440)
    if MODEL:
        args["model_path"] = MODEL  # (supersedes model)
    rgb = core.rife.RIFE(rgb, model={MODEL_INDEX}, **args)
    clip = core.resize.Bicubic(rgb, format=video_in.format.id, matrix_s=matrix)
clip.set_output()
'''
