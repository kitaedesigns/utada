# Enhance shaders (plan 2.16)

mpv user shaders that `tile.py` (`ENHANCE_PRESETS`) adds to a tile's
`glsl-shaders` while Enhance is on and the tile is drawn larger than its source.

| File | Source | Revision | License |
|---|---|---|---|
| `ravu-lite-ar-r3.hook` | bjin/mpv-prescalers (RAVU-lite, anti-ringing, radius 3) | commit b3f0a59, 2024-01-11, unchanged | LGPL-3.0-or-later (`LICENSE-mpv-prescalers.txt`) |
| `CAS.glsl` | agyild's mpv port of AMD FidelityFX CAS (GitHub gist) | revision 10e4ca1, 2022-02-21 | MIT (AMD), see the file's header |

Presets: Standard = RAVU-lite; Sharp = RAVU-lite then CAS.

## Changes

- `CAS.glsl`: its two `//!WHEN` lines are removed. They ran it only at 1:1
  size; the app decides when it runs instead (only while upscaling). A note
  in the header says so. Nothing else is changed (`SHARPENING 0.0`).
- The newer CAS revisions use `//!PARAM ... CONSTANT`, which mpv's `gpu`
  renderer (the one libmpv's render API uses) rejects, so the 2022 one is kept.
