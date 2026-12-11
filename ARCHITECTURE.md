# Architecture (Phase 1: candidate analysis)

**Decision (approved 2026-11-20): MosaicPlayer is the base.** Its history is merged into this repo at `004dd93` (see `NOTICE.md`); the app code lives in `mosaicplayer/`. The comparison below is kept as the record of why (`docs/phase1-decision.md`). Statements marked **(inferred)** come from reading code, not from running it on Windows.

| | MultipleVideoPlayer (primary) | MosaicPlayer (backup) |
|---|---|---|
| Repo / commit | github.com/alan52013141314/MultipleVideoPlayer @ `b11f76c` (2026-11-07) | github.com/itsui/mosaicplayer @ `004dd93` (2026-10-20) |
| History | 7 commits, 1 author. Rust rewrite landed 2026-11-06. No git tags. | 60 commits, 1 author. Tag `v0.3.0`. |
| Releases | None. `RustPlayer/native-components.json`: "No public binary release is published". README: repo holds no prebuilt binaries. `build.ps1` fails on Windows 10 (its `tar` cannot open `.7z`). | **None published** (checked 2026-11-20): README links lead to an empty releases page; `release.yml` only creates drafts. Building the portable zip locally with the workflow's steps works (98 MB). |
| License | GPL-3.0-or-later; credits GridPlayer (vzhd1701) | GPL-3.0-or-later; `THIRD-PARTY-NOTICES.md` |
| Language / UI | Rust 2021, **egui/eframe 0.31.1** (immediate-mode), `glow` OpenGL backend | Python ≥3.11, **PySide6 6.8.1** (Qt 6), one `QOpenGLWidget` canvas |
| UI GPU-backed? | Yes, egui draws through OpenGL | Yes for the video canvas (OpenGL); menus and dialogs are standard Qt widgets |
| mpv binding | Hand-written FFI, `libmpv-2.dll` loaded at runtime via `libloading` (`src/player.rs`) | `python-mpv` 1.0.7 (ctypes) |
| mpv build | shinchiro mpv-winbuild-cmake 20261106 (mpv `9028187538`, FFmpeg `9f690c6a4`), fetched by `build.ps1`, SHA-256 checked | System libmpv on Linux; Windows build bundles a libmpv DLL via PyInstaller (`packaging/mosaicplayer.spec`) **(inferred)** |
| Embedding | **mpv render API (OpenGL)** into an FBO per tile, shown as an egui texture | **mpv render API (OpenGL)** per tile in worker threads, composited on one GL canvas with GPU fences (`tile.py`, `render.py`) |
| Overlay "airspace" problem | Does not apply: video is a texture inside the app's own surface | Does not apply: same reason |
| `hwdec` | `auto-safe` for every tile. **Measured on the RTX 5070 Ti: resolves to `nvdec`** (zero-copy, CUDA to OpenGL) | Policy (`tile.py`, `config.py`): default `auto` = CPU decode for videos up to ~1080p30, GPU **copy** mode (`d3d11va-copy` on Windows) above, within a 1200 Mpx/s GPU budget; `gpu-copy`, `gpu-zero-copy`, `cpu` selectable. **Measured: `gpu-zero-copy` falls back to CPU on Windows** (no OpenGL interop for `d3d11va`) |
| Other mpv options | `vo=libmpv`, `keep-open=yes`, `pause=yes`, `hr-seek=yes`, `keepaspect=no` (app computes the rect in `view.rs`) | `keepaspect=yes`, **`panscan=1.0` (crops to fill)**, `loop-file=inf` for Loop, `cache=no`, small demuxer buffers, `vd-lavc-threads=2`, `hr-seek=no` |
| Tiles | Fixed cell count, **1 to 12 hard cap** (`model.rs:192`, `app.rs:127`). Default 6. | Unbounded; README shows 120 |
| Drag and drop | `app.rs:1573` (`dropped_files`) → `open_paths` | `window.py:442` `dropEvent`, filtered by `is_video` |
| Accepted types | Video extensions only (`model.rs:330`); **no GIF, no images** | Video extensions + `.gif` (`playlist.py:27`); **no still images** on drop |
| Hover controls | Per-cell egui control bar (`app.rs` ~900–1300) | Canvas-drawn overlays/stats (`canvas.py`) |
| Window modes | Fullscreen, borderless (`app.rs:622`) | Fullscreen (F/F11), stay on top (T) |
| Volume | Per tile (`v.volume`); no master | Per tile + mute-all (M); no master slider found |
| Zoom/pan | Wheel zoom toward cursor, middle-drag pan (`view.rs`) | Ctrl+wheel zoom via `video-zoom`/`video-pan-*` (`tile.py:420`) |
| End of media | AB loop only | Loop / Next in folder / Random / Stop (`options.py`) |
| Settings | JSON presets in `portable_data` next to exe | `QSettings` (`config.py`) + `.gpls`/`.m3u` playlists |
| Tests | Rust unit tests + `verify`/`seek_perf` binaries (Windows only) | 118 pytest tests, CI workflow |
| Out-of-scope features present | Speed, exact frame stepping, AB loops, brightness/contrast/gamma/hue, borderless | Speed (`set_all_speed`), random start, sync-all |

## The app as it stands (Phase 2, kept current)

The app is **Diva Video Player** (`mosaicplayer.APP_NAME`); the Python package keeps the upstream name `mosaicplayer`.

- **Layout:** the default is the auto grid (`layout.grid_layout`): each tile has its picture's shape inside an equal cell, and mpv letterboxes (`panscan=0`). Cropping (`max_crop > 0`, `panscan=1`) is opt-in.
- **Keyboard target:** `Canvas.current` picks the tile under the mouse, else the focused one, else the last one under the mouse, else the only one. Window actions go through `MainWindow._current`.

- **Wall model:** `Canvas.tiles` (`mosaicplayer/canvas.py`) is the ordered list the wall draws from; at most `MAX_TILES = 6`. Each `Tile` (`tile.py`) owns one long-lived mpv player and its media item, `tile.entry` (`playlist.Entry`: `id`, `path`, `kind`, volume, muted, ...). `Tile.replace(path)` loads another file into the same player.
- **Adding media:** every way in goes through `MainWindow.load` (`window.py`): drops, File > Open, the command line and playlists. It filters by type (`playlist.media_kind`), existence and duplicates, enforces the 6-tile cap, and shows one notice for whatever it left out. On a full wall, a single file replaces a tile: the one it was dropped on, or the next one clicked (`Canvas.begin_pick`).
- **Drag-and-drop feedback** is painted by the canvas over the video (`Canvas.drop_hint`, `Canvas.pick`), in the plan's blue accent.
- **Tile shape** comes from mpv's `video-params`, swapped for 90°/270° rotation (EXIF orientation, phone videos).
- **Decoding:** `DecoderPolicy` (`tile.py`) now defaults to `gpu-copy` for every video (`d3d11va-copy` on Windows). GIFs and stills always decode on the CPU. Values that decoder decisions need (frame rate, tracks, decode path) come from mpv's property observers; the UI thread doesn't wait on the player for them.
- **Media kinds:** `Entry.kind` comes from the extension; an image that mpv reports as animated (WebP, AVIF) counts as a GIF (`Entry.animated_path`).
- **No network:** the update check, Open URL and yt-dlp are removed.
- **Global audio** (`audio.py`, `footer.py`): the canvas owns one `MasterAudio` (volume, mute, solo-audio tile) shared by every `Tile`. `Tile.apply_audio` sends `effective_volume(tile, master)` and the combined mute to mpv; the master's `changed` signal re-applies all tiles. The footer strip under the canvas paints the master controls with the hover bars' icon and slider helpers.
- **Window modes** (`winmode.py`): `MainWindow.set_mode` is the one way the app changes mode; `changeEvent` syncs the footer, menu and menu bar, whoever changed it. `_before_fullscreen` holds the geometry and mode full screen returns to; `closeEvent` saves that geometry with a separate full-screen flag, and `show_at_start` restores both. On Windows, always on top is `SetWindowPos`, never Qt's window flag (changing that breaks maximized and full-screen windows).
- **Library** (`library.py`, `thumbs.py`, `sidebar.py`): `Sidebar` sits left of the canvas in a `QSplitter`; hidden, it takes no width. Folder listing (`library.scan_folder`) runs on a thread pool (`_Lister`), with a generation number so a late result for an old folder is dropped. `FileListModel` holds the listed `FileItem`s, filters and sorts them (`library.filter_items`, `sort_items`), and serves both views, which share one selection model: the grid (`QListView` + `ThumbDelegate`, uniform sizes, so only visible cells are painted) and the details table. Thumbnails and details come from `ThumbService`: 3 thumbnail threads and 1 probe thread, each reusing one libmpv instance (software decode, `vo=image`), newest request first. Results arrive as signals keyed by `thumbs.file_key` (path + modified time + size). `ThumbCache` keeps the JPGs and a SQLite index in `%LOCALAPPDATA%\Diva Video Player\thumbs` (`DIVA_CACHE_DIR` overrides it; the tests set it), trims least-recently-used thumbnails above the cap at start and every 100 new ones. A `QFileSystemWatcher` relists the folder 300 ms after a change. "Play folder in a tile" puts the shown files in `Entry.queue`; `Canvas._step` and end-of-clip Next follow the queue (`playlist.step_in_queue`), and putting a file into the tile by hand clears it.
- **Testing out of the way** (`tools/desktop_guard.py`, dev only): `PYTHONPATH=tools python -m pytest -p desktop_guard tests/test_app_smoke.py` puts every test window on virtual desktop 2 (`DIVA_TEST_DESKTOP`), without activation, real mouse or sound. Scripts `import desktop_guard` before creating windows. Check its last line: `seen_elsewhere=0 focus_taken=0`. Run the time-budgeted unit tests without it; they open no windows.
- **Hover controls** (`hoverbar.py`): `layout_bars` gives the bars' and controls' rectangles for a tile on screen (pure geometry, unit-tested); `paint_bars` draws them. The canvas keeps one bar tile (`_bar_tile`) with its fade state, and uses the same geometry to route clicks and slider drags (`_live_bars`, `_bar_press`, `_bar_slide`), so drawing and hit-testing can't disagree.

## Implication for the target app

Both candidates render mpv into OpenGL textures, so hover bars, badges, and menus drawn by the app sit on top of video without the native-child-window problem. Neither has a file-browser sidebar, still-image support, move/copy/delete, or undo; those are new work in either base.

**Measured on the RTX 5070 Ti (2026-11-20, details in `PROGRESS.md`):** with an OpenGL render context on Windows there is no zero-copy interop for `d3d11va`, but `auto-safe` lands on zero-copy `nvdec`, so OpenGL rendering does not force copy back. The cost is memory: about 0.5 GB of GPU memory and 0.65 GB of process memory per 1080p tile in MultipleVideoPlayer (6 tiles: 3.0 GB / 3.9 GB), against about 0.17 / 0.23 GB per tile for MosaicPlayer's `d3d11va-copy` (6 tiles: 1.0 GB / 1.4 GB). With the 6-tile cap both fit easily in 16 GB of GPU memory, and both decode 6 × 1080p60 HEVC and 6 × 4K30 HEVC with no dropped frames.
