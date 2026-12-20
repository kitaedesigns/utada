# Smooth motion (RIFE)

The **Smooth** button in the dock (right of the volume button) turns on frame
interpolation: a 24 or 30 fps video plays at your screen's refresh rate, with
the in-between frames made by RIFE on the GPU. A video that already plays at
or near the screen's rate is left as it is.

The approach follows [mpv-RIFE](https://github.com/Lafourkad/mpv-RIFE) (MIT):
mpv's `vapoursynth` video filter runs the
[VapourSynth-RIFE-ncnn-Vulkan](https://github.com/styler00dollar/VapourSynth-RIFE-ncnn-Vulkan)
plugin. The app's bundled libmpv is built with VapourSynth support, but
VapourSynth and the plugin are not bundled and the app never downloads them:
you install them once.

## Where it applies

RIFE costs a lot of GPU time per video, so it is on for one video at a time:

- **Browse:** the preview.
- **The wall:** the focused video (Enter or a double-click), or the wall's only
  video. On a wall of several videos with none focused it is off.

Hardware decoding switches to its copy-back form on that video while Smooth
is on (the filter needs the frames in memory).

## Installing what it needs (Windows, 64-bit)

1. **Python 3.12 or 3.13, 64-bit**, from python.org (the VapourSynth installer
   needs one).
2. **VapourSynth**: the installer from the
   [VapourSynth releases](https://github.com/vapoursynth/vapoursynth/releases).
   It registers `VSScript.dll`, which is how the app finds it. (A portable
   VapourSynth also works: put its folder's contents, with `VSScript.dll`, in
   `%APPDATA%\Diva Video Player\rife`.)
3. **The RIFE plugin**: the Windows build from the
   [VapourSynth-RIFE-ncnn-Vulkan releases](https://github.com/styler00dollar/VapourSynth-RIFE-ncnn-Vulkan/releases),
   with its models. Put the DLL (`librife*.dll`) and the `rife-v4.6` model
   folder (or its `models` folder holding it) in
   `%APPDATA%\Diva Video Player\rife`, or in VapourSynth's
   `%APPDATA%\VapourSynth\plugins64`.
4. A GPU with a **Vulkan** driver (any recent NVIDIA, AMD or Intel driver).

Then click **Smooth**. If something is missing, the notice says what, and its
**Open folder** button opens `%APPDATA%\Diva Video Player\rife`.

## How it works

`mosaicplayer/smooth.py` finds `VSScript.dll` (that folder, the registry's
`SOFTWARE\VapourSynth`, then PATH) and the plugin, puts VapourSynth's folder on
PATH so libmpv can load it, and writes `%APPDATA%\Diva Video Player\smooth\smooth.vpy`
with their paths. A tile then sets mpv's `vf` to
`@smooth:vapoursynth=file=<that script>`. The script converts to RGB, marks
scene cuts (if VapourSynth's `misc` filters are there) so RIFE doesn't blend
across them, interpolates to the screen's rate (`display_fps`, given by mpv)
and converts back to the video's own format.

## Not verified

None of this has been tried on a machine with VapourSynth installed yet: the
plugin's model numbering (`model=23` for rife-v4.6, as mpv-RIFE uses it; the
script falls back to the model folder alone), real-time speed, and what mpv
does if the filter fails at run time (it is expected to drop the filter and
keep playing).
