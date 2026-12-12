<h1 align="center">
  <img src="mosaicplayer/icons/mosaicplayer-128.png" width="96" alt="MosaicPlayer icon"><br>
  MosaicPlayer: multi video player
</h1>

<p align="center"><b>Play multiple videos at the same time, packed like a puzzle to fill your screen.</b><br>
A free video wall and split-screen video player for Windows and Linux. A fast GridPlayer alternative.</p>

<p align="center">
  <a href="https://github.com/itsui/mosaicplayer/releases/latest"><img alt="Download" src="https://img.shields.io/github/v/release/itsui/mosaicplayer?label=download"></a>
  <img alt="Windows and Linux" src="https://img.shields.io/badge/platform-Windows%20%7C%20Linux-blue">
  <a href="LICENSE"><img alt="License: GPL-3.0" src="https://img.shields.io/github/license/itsui/mosaicplayer"></a>
</p>

![MosaicPlayer playing 15 portrait and landscape videos at once as a video mosaic](docs/screenshot-15-videos.jpg)

Watch dozens of videos at once, side by side: open a folder and MosaicPlayer
arranges every clip, portrait and landscape mixed, into a video mosaic that
fills the screen, with a similar size for each video. No rows and columns to
set up.

Inspired by [GridPlayer](https://github.com/vzhd1701/gridplayer), MosaicPlayer
plays far more videos at once without stuttering: 60 or more, even in 4K
or at 60 fps.

**[⬇ Download for Windows or Linux](https://github.com/itsui/mosaicplayer/releases/latest)**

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
- **Ctrl+K finds anything:** files by name (in any word order, typo-tolerant,
  accents ignored), tags (`#keynote`), playlists, folders and every command.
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

Measured on an Intel Core i9-12900KF with an RTX 3090, using 480p–720p clips at
24 fps. Up to about 60 videos stay perfectly smooth on a PC like this.

## Download and install

**Windows 10 and 11:** download `MosaicPlayer-…-windows-setup.exe` from the
[latest release](https://github.com/itsui/mosaicplayer/releases/latest) and
run it. Or take the portable `.zip`, unpack it and run `MosaicPlayer.exe`.
Windows may say the publisher is unknown: click *More info → Run anyway*.

**Linux:** download `MosaicPlayer-…-x86_64.AppImage`, then make it executable
and run it (Ubuntu 24.04, Linux Mint 22, Fedora 40 or newer):

```bash
chmod +x MosaicPlayer-*-x86_64.AppImage
./MosaicPlayer-*-x86_64.AppImage
```

Prefer to run it from source? See the [technical notes](docs/TECHNICAL.md).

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
| Click / double-click | pause one video / show it full screen |
| Mouse wheel, Ctrl+wheel, +, − | zoom in or out where the mouse points (the wall stays put) |
| Middle-drag, Shift+arrows | move around a zoomed video |
| 0 or Z, 1 | back to fit, 100 % (one video pixel per screen pixel) |
| Drag a video left or right | scrub forward or back (a sideways touchpad swipe too) |
| ← →, Shift+wheel | jump 5 s back or forward |
| Drag a video's grip (the dots on its bar, or Alt+drag the video) onto another | swap them |
| Right-click, Shift+right-click | the ring (move, tags, rotate, flip, LosslessCut, close), the full menu |
| Ctrl+Shift+E, the switch at the top | Playback (the wall) or Browse (big thumbnails, preview on the right) |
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
| T, Ctrl+P | tags of the file (or the selected files), add to a playlist |
| Del in a playlist (library) | take the file out of the playlist (the file stays) |
| Shift+Del | send the file to the Recycle Bin (only if turned on in Settings; always asks) |
| Alt+1–5, B, R, C, [ ] | layout, tile sizes, reshuffle, crop, gap |
| F11 or F, F10, Ctrl+T, F3 or H | full screen, maximize, always on top, diagnostics |
| Ctrl+K or Ctrl+F | search files, tags (#tag), playlists, folders, commands; Enter adds a file, Ctrl+Enter shows it in the library |
| Ctrl+B, Ctrl+Shift+G, Ctrl+Shift+L | library on/off, thumbnails, details (drag column headings to reorder them) |
| Double-click or Enter in the library | add the selected files to the wall |
| Ctrl+O, Ctrl+Shift+O, Ctrl+L | open videos, folder, wall layout |
| Ctrl+N, Ctrl+S, Ctrl+Shift+S | new, save wall layout, save as |
| Ctrl+, , F1 | settings, help |

</details>

## MosaicPlayer and GridPlayer

[GridPlayer](https://github.com/vzhd1701/gridplayer) is a great app and the
inspiration for this one. MosaicPlayer focuses on large, mixed collections:

| | GridPlayer | MosaicPlayer |
|---|---|---|
| Many videos at once | stutters on 30+ videos | smooth with 60+ |
| Layout | grid, rows and columns set by hand | automatic puzzle, rows, columns or grid |
| Portrait and landscape mixed | leaves big gaps | fills the screen |
| Resize one video | no | yes |
| `.gpls` playlists | yes | yes, both ways |
| Systems | Windows, Linux, macOS | Windows, Linux |

Measured with 32 videos on the same PC: smooth playback, 1.2 GB of memory
instead of about 3 GB, and 97% of the screen used instead of 63%
([details](docs/TECHNICAL.md#whats-different-from-gridplayer)).

## FAQ

### How do I play multiple videos at the same time on Windows or Linux?

Install MosaicPlayer, then drop a folder of videos onto its window. All of
them play at once, arranged to fill the screen.

### Can I make a video wall or video mosaic for a second screen?

Yes. Move the window to that screen and press **F11** for full screen.
**Ctrl+T** keeps it on top of other windows.

### Does it work with vertical videos (phone, TikTok, Shorts, Reels)?

Yes. Vertical and horizontal videos are fitted together automatically.

### Which formats does it play?

Nearly everything: MP4, MKV, WebM, MOV, AVI, WMV, GIF and more, plus web
addresses (with [yt-dlp](https://github.com/yt-dlp/yt-dlp) installed).

### Do I need a powerful computer?

No. A few HD videos play on any recent PC. Dozens of HD videos or several 4K
videos at once need a modern processor or graphics card.

### Is it a GridPlayer fork?

No. MosaicPlayer is a separate app written from scratch, inspired by
GridPlayer. It opens and saves the same `.gpls` playlists, so you can use both.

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

Found a bug or have an idea? [Open an issue](https://github.com/itsui/mosaicplayer/issues).
*Help → Copy diagnostics* copies your graphics card, driver, versions, the
open videos and recent errors (your user folder shows as ~), and *Help → Open
log folder* has the log (`%LOCALAPPDATA%\Diva Video Player\logs\app.log`).
A video that can't play shows why, with Retry and Remove buttons.

## License

Free software under the [GPL-3.0](LICENSE). Uses [mpv](https://mpv.io) and
Qt; see [third-party notices](THIRD-PARTY-NOTICES.md). Screenshots show
[Big Buck Bunny](https://peach.blender.org) and [Sintel](https://durian.blender.org)
© Blender Foundation, [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/).
