# Smooth motion (RIFE)

The **Smooth** button in the dock (right of the volume button) turns on frame
interpolation: RIFE, on the GPU, makes in-between frames so a 24 or 30 fps
video plays at a whole multiple of its rate that fits your screen (30 fps
becomes 60 on a 60 Hz screen, 120 on a 120 or 144 Hz one). A video already at
the screen's rate is left as it is.

RIFE only keeps up with about 100 megapixels of frames a second (measured on
an RTX 5070 Ti with the rife-v4.6 model: ~50 fps of 1080p, ~100 fps of 720p;
the "lite" v4.22 and v4.25 models were slower, 39 to 41 fps). So the in-between
frames are made smaller when needed and mpv scales them up as it draws: a
1080p 30 fps video becomes 60 fps at 1616×912, or 120 fps at 1152×648. Never
below 540 lines: then fewer in-between frames instead. In a tile, or Browse's
preview, the picture is usually drawn smaller than that anyway.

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

From source, run `tools\get_smooth.ps1` once. It downloads, checksum-checks and
installs:

- **VapourSynth R82**'s Python wheel into the app's own `.venv`. libmpv loads
  VapourSynth inside the app's process, and its `vsscript.dll` joins the
  Python already running there. A separate Python (the portable VapourSynth's
  own) in the same process would clash with the app's over `python3.dll`.
- `python -m vapoursynth config`, which tells that `vsscript.dll` which Python
  to use (VapourSynth's own `%APPDATA%\vapoursynth\vapoursynth.toml`). Without
  it libmpv can't start VapourSynth ("Python executable and library path
  couldn't be determined") and mpv plays on without the filter, so nothing
  looks different. The app also runs it by itself when it is missing.
- The **VapourSynth-RIFE-ncnn-Vulkan** plugin (r9_mod_v33, MIT) and its
  **rife-v4.6** model into `vendor\rife` (`models\rife-v4.6_ensembleFalse` next
  to the DLL, where the plugin looks).

You also need a GPU with a **Vulkan** driver (any recent NVIDIA, AMD or Intel
driver).

Other installs are found too: `VSSCRIPT_PATH`, a registered VapourSynth, or
`VSScript.dll` on PATH. The plugin can also go in
`%APPDATA%\Diva Video Player\rife` or `%APPDATA%\VapourSynth\plugins64`. If
something is missing, the notice says what, and its **Open folder** button
opens `%APPDATA%\Diva Video Player\rife`.

## How it works

`mosaicplayer/smooth.py` finds `VSScript.dll` and the plugin, sets
`VSSCRIPT_PATH` (libmpv reads it) and writes `%APPDATA%\Diva Video Player\smooth\smooth.vpy`
with their paths. A tile then sets mpv's `vf` to
`@smooth:vapoursynth=file=<that script>`. The script converts to RGB, marks
scene cuts (if VapourSynth's `misc` filters are there) so RIFE doesn't blend
across them, interpolates to the screen's rate (`display_fps`, given by mpv)
and converts back to the video's own format.

## Checked

Headless, with the app's libmpv (no window): a 720p 30 fps video comes out at
60 fps with no dropped frames; 1080p 30 fps comes out at 60 fps (9 frames
dropped while RIFE starts, none after) and at 120 fps for a 144 Hz screen (50
dropped in the first 4 seconds, none after).

## Not verified

Watching it in the app itself. VapourSynth R82 has no `misc` filters, so scene
cuts aren't marked: RIFE may blend a frame across a cut.
