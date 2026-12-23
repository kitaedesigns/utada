<h1 align="center">
  <img src="mosaicplayer/icons/mosaicplayer-128.png" width="96" alt="Diva Video Player icon"><br>
  Diva Video Player
</h1>

<p align="center"><b>Play up to 16 videos, GIFs and images at once on one wall, and browse your folders like a file browser.</b><br>
For Windows. Based on <a href="https://github.com/itsui/mosaicplayer">MosaicPlayer</a>.</p>

![Videos playing at once as a video mosaic](docs/screenshot-15-videos.jpg)

Open a folder and every clip, portrait and landscape mixed, is fitted into one
wall that fills the screen. Browse mode shows the library as big thumbnails
with the chosen file playing beside it; move, tag, favorite and delete files
as you watch.

## Features

- **Up to 16 videos at once, smooth.** Every video decodes on the graphics card.
  Past 8 videos the wall also watches the total resolution (about 8 4K
  videos' worth), so it never takes on more than the graphics card can play.
  New videos start playing with sound; one button in the footer pauses or plays
  them all, next to the master volume.
- **Automatic puzzle layout.** Vertical (phone) and horizontal videos fit
  together with almost no gaps. Choose equal sizes, balanced, or fill every
  pixel, or switch to rows, columns or a classic grid.
- **Zoom into any video** with the mouse wheel, toward where you point; the
  wall stays put. Alt+wheel makes a video bigger or smaller on the wall.
- **Drag a video by the handle in its top-left corner:** onto another tile
  to swap them (right there on the wall), or out of the wall: onto a folder
  in the library to move the file there, into Explorer to copy it.
- **Drag a video by its grip to swap it with another, double-click to focus** one
  video full screen, then come back to the exact same arrangement. The
  controls are one small bar at the bottom of the picture.
- **Right-click ring:** move the file to one of your folders, favorite it (a
  "Favorite" tag, so your favorites gather under Tags), tag it, rotate or
  flip it, open it in LosslessCut, or delete it (to the Recycle Bin, always
  asking first). "More" in the middle opens the full menu: play/pause,
  previous/next file, mute, when it ends, reset zoom, Move to / Copy to,
  Show in Explorer, Copy path, Close and Delete, with their keys.
- **Enhance** (E on a video): sharper upscaling on the graphics card for a
  video shown larger than it was made (an old 720p clip on a big screen),
  marked "ENHANCED". Standard or Sharp in Settings > Decoding, up to 2 videos
  at once by default, or automatically on the video you focus.
- **A library like a file browser:** every subfolder shows first in the grid
  (as a folder with a few of its files peeking out) and the list (double-click to open one; drag files onto a folder to move
  them there, Ctrl+drag to copy, Ctrl+Z to undo); a thumbnail's type and length show when you
  point at it. The wall starts empty each time you open the app (Settings can
  reopen the last videos instead).
- **Details panel** (Ctrl+I, the footer's right button, or the small tab on the
  wall's right edge): the file under the mouse (or the last one you looked at,
  or the one picked in the library) with its resolution, length, size, codec,
  frame rate, audio and decoder; buttons to remove it, delete it, show it in
  Explorer or send it to one of your folders; the keys; and your last moves.
  Full screen hides both side panels (a setting).
- **Browse mode** (the switch at the top, or Ctrl+Shift+E): big thumbnails on the
  left, the file you pick plays on the right. Hover a video's thumbnail to
  scrub through it; the preview's timeline spans the whole video. Switching
  between Playback and Browse pauses what you leave.
- **Random start times** so similar videos don't play in sync, or **sync
  them all** to one video.
- **Loop, Next or Stop** when a file ends: Next plays through the folder in the
  library's sort order (images and GIFs after a display time), for one tile or all.
- **Sort as you watch.** Move or copy the file you're watching to one of your
  folders with one key or click, safely (nothing is overwritten, moves to
  another drive are checked before the original goes) and undoable.
- **Tags and playlists.** Give any file as many tags as you like (`keynote`,
  `2025`, `best-of`), browse by tag, filter by tags, and keep playlists: one
  file can be in many. Smart playlists follow a tag rule such as
  `keynote AND 2025`. Tags and playlists follow files you move with the app.
- **Ctrl+F finds anything:** files by name (in any word order, typo-tolerant,
  accents ignored), tags (`#keynote`), playlists, folders and every command.
- **Ctrl+K goes to a folder:** type part of its name; the Move to destinations,
  favorite folders and recent folders come first.
- **A library that's easy on the eyes:** dark throughout, folder icons, and
  favorite folders (click the star).
- **Wall layouts** that remember positions, sizes and the layout. Opens
  GridPlayer `.gpls` and VLC `.m3u` files.
- **Free and open source.** No ads, no account, works offline.

## Use it for

- a **video wall** or **multiview** screen on a second monitor or TV
- watching a **folder of clips** at once instead of one by one
- **comparing** takes, angles or edits side by side, in sync
- **reference and practice** videos (dance, sports, music) playing together
- background visuals for parties, streams or shop windows

## Smooth with up to 16 videos

| | |
|---|---|
| ![5 videos playing at once, filling the screen](docs/screenshot-5-videos.jpg) | ![15 portrait and landscape videos in a video mosaic](docs/screenshot-15-videos.jpg) |
| **5 videos:** every video at its full frame rate | **15 videos:** full frame rate each |

Measured on an RTX 5070 Ti (16 GB): 16 × 1080p60 HEVC play at a full 60 fps
each, and 10 × 4K HEVC at a full 30 fps. At 12 × 4K the graphics card's
memory runs out and playback falls apart, so past 8 videos the wall only takes
more while their total resolution stays under about 8 × 4K. Settings >
Playback > "Videos playing at once" can also cap how many play together on a
slower PC (the rest wait, paused).

## Download and install

**Windows 10 and 11 (64-bit):** unpack `DivaVideoPlayer-portable.zip`
anywhere and run `DivaVideoPlayer.exe`. Nothing is installed; `README.txt`
in the zip has a quick start and the keys. Windows may say the publisher is
unknown: click *More info → Run anyway*. HEVC (H.265) plays without
Microsoft's HEVC Video Extensions.

To build the zip yourself, or to run from source, see
[For developers](#for-developers).

## How to use

1. Drag videos or a whole folder onto the window (or press **Ctrl+O**).
2. Point at a video and turn the mouse wheel to zoom in where you point; the
   middle button moves around. Alt+wheel makes the video bigger or smaller.
   Drag left or right to scrub.
3. Press **Alt+1–5** to switch layouts. Alt+drag a video onto another to swap them.
4. Sort files into folders: set up destinations in **Edit > Move to > Manage
   destinations**, then press **Ctrl+1–9** (or right-click the video and pick a
   destination in the ring) to move the file there. **Ctrl+Z** puts it back. With the tile in **Next**
   mode ("All" in the footer, or the Playback menu), the next file in
   the folder shows at once, so you can sort a folder one key at a time.
5. Press **T** to tag the file you're watching (or the files selected in the
   library), **Ctrl+P** to add it to a playlist. Your playlists and tags are in
   the library on the left; click one to see its files.
6. Press **Ctrl+S** to save the whole wall (layout, volumes, positions).

Right-click a video for the ring of main actions; Shift+right-click (or "More"
in the middle of the ring) for all options.

<details>
<summary><b>All keyboard and mouse shortcuts</b></summary>

| | |
|---|---|
| Click / double-click | pause one video (a click on the picture; one on the black bars around it does nothing) / show it full screen |
| Mouse wheel, Ctrl+wheel, +, − | zoom in or out where the mouse points (the wall stays put); while zoomed, a bar at the top centre has a zoom slider, − and +, the zoom in percent and Reset |
| Middle-drag, Shift+arrows | move around a zoomed video |
| 0 or Z, 1 | back to fit, 100 % (one video pixel per screen pixel) |
| Drag a video left or right | scrub forward or back (a sideways touchpad swipe too) |
| Wheel over the bottom third of a video | jump 5 s back or forward (the top two thirds zoom) |
| ← →, Shift+wheel | jump 5 s back or forward (a video with bookmarks: to the previous or next bookmark; Ctrl+← → still jump 5 s) |
| I, O, Shift+O, Shift+I | clip: I where a part starts, O where it ends (yellow on the seek bar); mark as many parts as you like, then Shift+O (or Browse's Save clip button with the scissors, or Save clip in the right-click ring) saves them one after another as one video beside the original ("Name clip 3 parts 1m05s.mp4"). Like LosslessCut, each part is copied out and the parts joined without re-encoding, so it takes seconds and loses nothing; a notice says when it's saved. You can mark and save the next clip while one is being cut, or save the parts of several videos at once (select them and use Save clips in the ring, or Edit > Clip: save every video's parts): two are cut at a time, the rest wait their turn, and each shows its progress, with Cancel, in the notifications (the footer's bell). Shift+I clears the parts. Ctrl+Z / Ctrl+Shift+Z undo and redo each I, O and Shift+I; right-click the In mark or a part on the seek bar to delete it. While you mark a clip the video stops at its end instead of starting over (or going to the next file), so you can mark the end with O. Needs FFmpeg (on PATH, or the one LosslessCut comes with). Each part starts at the keyframe at or just before its I |
| B | bookmark this moment of the video (a blue mark on its seek bar; right-click the mark to jump there or delete it; Ctrl+Z / Ctrl+Shift+Z undo and redo adding or deleting one). Bookmarks and Flip are kept for each file |
| Drag a video's grip (the dots on its bar, or Alt+drag the video) onto another | swap them |
| Right-click, Shift+right-click | the ring (move, tags, rotate, flip, LosslessCut, close), the full menu |
| Ctrl+Shift+E, the switch at the top | Mosaic Wall (the wall) or Browse (big thumbnails, preview on the right) |
| Ctrl+I, Ctrl+E | details panel on/off, show the current file in Explorer |
| Alt++, Alt+−, Alt+0, Alt+wheel | make the video bigger, smaller, normal size on the wall (the others move around it) |
| Space, M, ↑ ↓ | pause, mute, volume of the current tile |
| E | Enhance on or off for the current tile (sharper upscaling) |
| Shift+Space (or the round button in the footer), Shift+M | pause or play all, mute all |
| Ctrl+↑ ↓, Ctrl+M, Ctrl+Shift+M | master volume, master mute, hear only the current tile |
| S, Y, Home | random times, sync all to this video, restart all |
| PageDown or N, PageUp or P | next, previous file in the folder (library sort order) |
| Del or Backspace, Close in the ring | close it (or the selected tiles) |
| Ctrl+Z, Ctrl+Shift+Z | undo, redo closing tiles |
| Ctrl+click, Shift+click, Ctrl+A, Esc | select tiles, select all, clear selection |
| Ctrl+Shift+Del, "Close all" in the footer | close every tile (asks above 3; undoable) |
| Ctrl+1–9, Ctrl+Shift+1–9 | move, copy the file to destination 1–9 (undo with Ctrl+Z) |
| T, Ctrl+P | tags of the file (or the selected files), add to a playlist: the video under the mouse, or the library's selected files when the mouse is over the library. Tags open in a small picker above the footer's Tags button: type to filter, ↑/↓ to move, Enter ticks the highlighted tag (or makes the one typed) and clears the box for the next, Esc closes |
| Del in a playlist (library) | take the file out of the playlist (the file stays) |
| Shift+Del | send the file to the Recycle Bin (only if turned on in Settings; always asks) |
| Alt+1–5, B, R, C, [ ] | layout, tile sizes, reshuffle, crop, gap |
| F11 or F, F10, Ctrl+T, F3 or H | full screen, maximize, always on top, diagnostics |
| Ctrl+F | search files, tags (#tag), playlists, folders, commands; Enter adds a file, Ctrl+Enter shows it in the library |
| Ctrl+K | go to a folder by typing its name: destinations, favorite folders, recent folders, folders shown lately, library folders, then every folder in them; Enter shows it in the library |
| Ctrl+B, Ctrl+Shift+G, Ctrl+Shift+L | library on/off, thumbnails, details (drag column headings to reorder them) |
| Double-click or Enter in the library | add the selected files to the wall |
| Drag a folder in the library | onto another folder (in the list or in Places) to move it there with everything in it (Ctrl: copy); undoable; tags, tiles and the library follow it. Drives, library folders, favorites and Desktop, Downloads… are only ever copied |
| Right-click a folder > Color | color the folder (the grid shows it in that color, Places and the list its icon); Ctrl+Z undoes it |
| Right-click a folder > Tags… (or select folders and press T) | tag the whole folder; the grid shows a dot per tag on the folder, the Tags column lists them, the tag's view shows the folder (open it, or play the tag: its videos play) |
| F2, or right-click a folder in Places > Rename… | rename the file or folder (a folder's tags, favorites and tiles follow it); Ctrl+Z renames it back |
| Click the folder name at the top of the library | open that folder in Explorer; right-click: the folders it is in, from the drive down (click one to go there), Open in Explorer, Copy path |
| Drag from empty space in the library | draw a selection box (in List view, also from a column right of Name); Ctrl or Shift keeps what was selected; dragging a thumbnail or name still drags the files |
| Ctrl+O, Ctrl+Shift+O, Ctrl+L | open videos, folder, wall layout |
| Ctrl+N, Ctrl+S, Ctrl+Shift+S | new, save wall layout, save as |
| Ctrl+, , F1 | settings, help |

</details>

## Based on MosaicPlayer

Diva Video Player started from [MosaicPlayer](https://github.com/itsui/mosaicplayer)
by itsui (GPL-3.0), whose puzzle layout and GPU playback it keeps; its history
is in this repository's git log. See [NOTICE.md](NOTICE.md).

## FAQ

### How do I play multiple videos at the same time on Windows?

Unpack Diva Video Player, then drop a folder of videos onto its window. They
play at once (up to 16), arranged to fill the screen.

### Can I make a video wall or video mosaic for a second screen?

Yes. Move the window to that screen and press **F11** for full screen.
**Ctrl+T** keeps it on top of other windows.

### Does it work with vertical videos (phone, TikTok, Shorts, Reels)?

Yes. Vertical and horizontal videos are fitted together automatically.

### Which formats does it play?

Nearly every video: MP4, MKV, WebM, MOV, AVI, WMV and more (H.264, HEVC and
VP9 are tested), plus GIF, animated WebP and AVIF, and pictures (JPEG, PNG, WebP, BMP,
TIFF, AVIF, HEIC; HEIC was tested with a single-image file, not yet with an
iPhone photo).
Local files only.

### Do I need a powerful computer?

No. A few HD videos play on any recent PC. Dozens of HD videos or several 4K
videos at once need a modern processor or graphics card.

### Is it a GridPlayer fork?

No. It is based on MosaicPlayer, a separate app written from scratch and
inspired by GridPlayer. It opens and saves the same `.gpls` playlists.

### Is it free? Does it collect data?

It's free and open source. It doesn't collect or send anything, and it
never goes online: it plays local files only and has no update check.

### Where are my settings?

In `%APPDATA%\Diva Video Player\settings.json`, together with the videos
that were open when you closed it (they come back at the next start; turn
that off in Settings > Playlists). Delete the file to start over. If it ever
gets damaged, the app keeps a copy next to it and starts with defaults.
Thumbnails are in `%LOCALAPPDATA%\Diva Video Player\thumbs`.

## Help and feedback

*Help → Copy diagnostics* copies your graphics card, driver, versions, the
open videos and recent errors (your user folder shows as ~), and *Help → Open
log folder* has the log (`%LOCALAPPDATA%\Diva Video Player\logs\app.log`).
A video that can't play shows why, with Retry and Remove buttons.

## For developers

**Run from source** (Windows, Python 3.12):

```powershell
.\tools\dev.ps1 setup     # .venv with the app and dev dependencies, and libmpv in vendor\mpv
.\tools\dev.ps1 run       # start the app (add files or folders to open them)
.\tools\dev.ps1 test      # pyflakes, unit tests, then the app tests
```

The app tests open real windows; run them through the desktop guard so they
stay on virtual desktop 2 and never take focus or the mouse:
`$env:PYTHONPATH="tools"; python -m pytest -p desktop_guard tests/test_app_smoke.py`.
Set `DIVA_CONFIG_DIR` and `DIVA_CACHE_DIR` to temporary folders to keep a run
away from your own settings, library and log (the tests do this).

**Build the portable zip:** `python packaging/build_portable.py` (after
`setup`). It runs PyInstaller on `packaging/mosaicplayer.spec` and writes
`dist/DivaVideoPlayer/` and `dist/DivaVideoPlayer-portable.zip` (exe,
`libmpv-2.dll` with FFmpeg inside, LICENSE, NOTICE.md, LICENSES.md,
README.txt). `python tools/check_frozen.py` builds a test copy and runs it from
a temporary folder with a bare environment (no Python, no dev folders on PATH,
a fresh profile) on desktop 2, and reports what played and which decoder was
used.

**Project layout** (`mosaicplayer/`):

| File | What it does |
|---|---|
| `__main__.py`, `window.py` | start-up; the main window, menus, keys, panels, Playback/Browse |
| `canvas.py`, `tile.py`, `render.py` | the wall: one OpenGL canvas, one mpv player per tile, rendering on worker threads |
| `layout.py` | the puzzle and grid layouts |
| `hoverbar.py`, `footer.py`, `radial.py` | tile controls, the footer, the right-click ring |
| `sidebar.py`, `library.py`, `librarydb.py`, `thumbs.py` | the library: folders, grid and list, tags and playlists, thumbnails |
| `browse.py`, `details.py` | Browse mode's preview, the Details panel and the file card |
| `fileops.py`, `destinations.py`, `trash.py`, `undo.py` | moving, copying and deleting files, undo |
| `config.py`, `settings_file.py`, `settings_dialog.py` | settings |
| `theme.py` | the dark look: colours, style sheet, drawn icons |
| `support.py` | log file and Copy diagnostics |

[ARCHITECTURE.md](ARCHITECTURE.md) explains how the parts fit together and
[docs/TECHNICAL.md](docs/TECHNICAL.md) has the measurements.

**Adding a feature:** find the file above that owns the area, keep the change
small, add a test to `tests/` (unit tests for logic, `tests/test_app_smoke.py`
for anything with a window; it never opens real menus or dialogs, it patches
them), run `.\tools\dev.ps1 test`, then note it in PROGRESS.md and, for a new
part, in ARCHITECTURE.md. The app must not go online, collect anything or
update itself.

## License

Free software under the [GPL-3.0](LICENSE), based on MosaicPlayer (GPL-3.0).
It uses [mpv](https://mpv.io), FFmpeg and Qt; every bundled library and its
license is in [LICENSES.md](LICENSES.md) (short form:
[third-party notices](THIRD-PARTY-NOTICES.md)). Screenshots show
[Big Buck Bunny](https://peach.blender.org) and [Sintel](https://durian.blender.org)
© Blender Foundation, [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/).

Because the bundled libmpv and FFmpeg are GPL builds, the whole app is
GPL-3.0. That is fine for internal use. **Commercial distribution** would need
a different approach (an LGPL build of libmpv and FFmpeg) and a legal review
of HEVC and other codec patent royalties; don't attempt it without that review.
