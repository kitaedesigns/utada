"""Playlist input/output.

Reads and writes GridPlayer's ``.gpls`` format so playlists move freely between
the two apps:

    #GRIDPLAYER
    #P:{playlist json}
    #V0:{video json}
    #V1:{video json}
    /path/to/video0.mp4
    /path/to/video1.mp4

Fields MosaicPlayer doesn't use are kept and written back unchanged.
"""

from __future__ import annotations

import functools
import itertools
import json
import os
import re
import stat
import tempfile
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path

VIDEO_EXTENSIONS = frozenset(
    ".3g2 .3gp .asf .avi .divx .dv .f4v .flv .gif .m2t .m2ts .m4v .mkv .mov .mp4"
    " .mpeg .mpg .mts .mxf .ogm .ogv .qt .rm .rmvb .ts .vob .webm .wmv".split()
)
# Still images (and animated WebP), shown by mpv's image decoders.
IMAGE_EXTENSIONS = frozenset(
    ".jpg .jpeg .jpe .jfif .png .webp .bmp .tif .tiff .heic .heif .avif".split()
)
MEDIA_EXTENSIONS = VIDEO_EXTENSIONS | IMAGE_EXTENSIONS
VIDEO, GIF, IMAGE = "video", "gif", "image"  # media item types
PLAYLIST_EXTENSIONS = frozenset({".gpls", ".m3u", ".m3u8"})
GPLS_HEADER = "#GRIDPLAYER"
MIN_WEIGHT, MAX_WEIGHT = 0.25, 6.0  # a little beyond the UI's 0.35–4 steps

_ids = itertools.count(1)


@dataclass
class Entry:
    """One media item on the wall (the wall's order is the order of its tiles).

    ``id`` is unique for the session and never saved; ``kind`` follows the path,
    so it stays right when a tile loads another file.
    """
    path: str
    muted: bool = True
    paused: bool = False
    volume: float = 1.0
    rate: float = 1.0
    start_random: bool = False
    position: float = 0.0  # seconds; GridPlayer stores milliseconds
    size_weight: float = 1.0  # relative tile area in puzzle layouts (MosaicPlayer only)
    rotate: int = 0  # extra clockwise turn, 0/90/180/270 (on top of the file's own)
    flip: bool = False  # mirrored left to right
    extra: dict = field(default_factory=dict)  # untouched GridPlayer fields
    id: int = field(default_factory=lambda: next(_ids), compare=False, repr=False)
    # Set by the player when an image file turns out to be animated (WebP, AVIF):
    # the path it was found for, so it no longer applies once the path changes.
    animated_path: str = field(default="", compare=False, repr=False)
    # "Play folder in a tile" (plan 2.7, 2.13): the files this tile steps through,
    # in the library's order. Empty: the tile's own folder. Not saved in playlists.
    queue: list = field(default_factory=list, compare=False, repr=False)
    # The tile's own Loop / Next / Stop (plan 2.13), kept in the session; "" =
    # the global default. Not written to .gpls files.
    end_action: str = field(default="", compare=False, repr=False)

    @property
    def kind(self) -> str:
        """VIDEO, GIF or IMAGE (anything not recognised is tried as a video).

        Animated images (WebP, AVIF) count as GIF: they play and loop like one.
        """
        kind = media_kind(self.path) or VIDEO
        if kind == IMAGE and self.animated_path == self.path:
            return GIF
        return kind

    def to_gpls_params(self, save_position=True, save_paused=True) -> dict:
        params = dict(self.extra)
        params.update(is_muted=self.muted, volume=self.volume, rate=self.rate,
                      is_start_random=self.start_random)
        if save_paused:
            params["is_paused"] = self.paused
        if save_position and self.position > 0:
            params["current_position"] = int(self.position * 1000)
        if self.size_weight != 1.0:
            params["gm_size_weight"] = round(self.size_weight, 3)
        if self.rotate:
            params["gm_rotate"] = self.rotate
        if self.flip:
            params["gm_flip"] = True
        return params


@dataclass
class Playlist:
    entries: list[Entry] = field(default_factory=list)
    params: dict = field(default_factory=dict)  # the #P: line, kept for round trips


def is_video(path: str | os.PathLike) -> bool:
    name = Path(path).name
    # "._name.mp4" files are macOS metadata, not videos.
    return Path(path).suffix.lower() in VIDEO_EXTENSIONS and not name.startswith("._")


def media_kind(path: str | os.PathLike) -> str | None:
    """VIDEO, GIF or IMAGE by file extension; None for anything else."""
    if Path(path).name.startswith("._"):
        return None  # macOS metadata
    suffix = Path(path).suffix.lower()
    if suffix == ".gif":
        return GIF
    if suffix in VIDEO_EXTENSIONS:
        return VIDEO
    if suffix in IMAGE_EXTENSIONS:
        return IMAGE
    return None


def is_media(path: str | os.PathLike) -> bool:
    """A video, GIF or image the wall can show (by extension)."""
    return media_kind(path) is not None


def local_path(item: str) -> str:
    """``file://`` URIs (VLC writes them in .m3u files) as plain, decoded paths.

    Left as URLs they skipped the missing-file check, showed "%20" in titles
    and had no folder for "random from the same folder".
    """
    if not item.lower().startswith("file:"):
        return item
    parsed = urllib.parse.urlparse(item)
    if parsed.netloc not in ("", "localhost"):
        return item  # a file on another host: leave it to mpv
    # surrogateescape keeps file names that aren't UTF-8 as their bytes on disk.
    path = urllib.parse.unquote(parsed.path, errors="surrogateescape")
    if os.name == "nt":
        # file:///C:/a%20b.mp4 has the path "/C:/a b.mp4"; Windows needs "C:\a b.mp4".
        if re.match(r"/[A-Za-z]:", path):
            path = path[1:]
        path = os.path.normpath(path)
    return path


@functools.lru_cache(maxsize=1 << 17)
def natural_key(text: str):
    """Sort key that puts "clip 2" before "clip 10". Remembered: a big folder is
    sorted again on every filter change, and the names don't change."""
    return tuple(int(part) if i % 2 else part.casefold()
                 for i, part in enumerate(re.split(r"(\d+)", text)))


def read_gpls(path: str | os.PathLike) -> Playlist:
    # utf-8-sig: editors on Windows often add a byte-order mark.
    lines = [ln.strip() for ln in Path(path).read_text(encoding="utf-8-sig").splitlines()]
    lines = [ln for ln in lines if ln]
    if not lines or lines[0] != GPLS_HEADER:
        raise ValueError(f"{path} is not a GridPlayer playlist")

    params: dict = {}
    video_params: dict[int, dict] = {}
    uris: list[str] = []
    for ln in lines[1:]:
        if ln.startswith("#P:"):
            try:
                loaded = json.loads(ln[3:])
            except ValueError:
                loaded = {}
            params = loaded if isinstance(loaded, dict) else {}
        elif ln.startswith("#V"):
            idx, sep, data = ln[2:].partition(":")
            if not sep or not idx.isdigit():
                continue  # not a video-parameter line
            try:
                params_for_video = json.loads(data)
            except ValueError:
                continue  # a damaged line loses its settings, not the video
            if isinstance(params_for_video, dict):
                video_params[int(idx)] = params_for_video
        elif not ln.startswith("#"):
            uris.append(local_path(ln))

    base = Path(path).resolve().parent
    entries = []
    for idx, uri in enumerate(uris):
        vp = dict(video_params.get(idx, {}))
        if "://" not in uri and not Path(uri).is_absolute():
            uri = str((base / uri).resolve())  # relative to the playlist (GridPlayer #109)
        entries.append(entry_from_params(uri, vp))
    return Playlist(entries, params)


def entry_from_params(path: str, params: dict) -> Entry:
    """An Entry from GridPlayer-style per-video fields (checked; the rest kept in extra)."""
    vp = dict(params)
    return Entry(
        path=path,
        muted=bool(vp.pop("is_muted", True)),
        paused=bool(vp.pop("is_paused", False)),
        volume=_number(vp.pop("volume", 1.0), 1.0, 0.0, 1.5),
        rate=_number(vp.pop("rate", 1.0), 1.0, 0.1, 8.0),
        start_random=bool(vp.pop("is_start_random", False)),
        position=_number(vp.pop("current_position", 0), 0.0, 0.0, 1e12) / 1000,
        size_weight=_number(vp.pop("gm_size_weight", 1.0), 1.0, MIN_WEIGHT, MAX_WEIGHT),
        rotate=int(_number(vp.pop("gm_rotate", 0), 0, 0, 270)) // 90 * 90,
        flip=bool(vp.pop("gm_flip", False)),
        extra=vp,
    )


def session_to_dict(playlist: Playlist, save_positions=True, save_paused=True) -> dict:
    """The wall as JSON for settings.json (plan 2.8): like a .gpls, plus each
    tile's "Play folder" queue."""
    tiles = []
    for e in playlist.entries:
        item = {"path": e.path, **e.to_gpls_params(save_positions, save_paused)}
        if e.queue:
            item["queue"] = list(e.queue)
        if e.end_action:
            item["end_action"] = e.end_action
        tiles.append(item)
    return {"params": playlist.params, "tiles": tiles}


def session_from_dict(data) -> Playlist:
    """The saved wall back; damaged items are skipped (missing files are kept)."""
    if not isinstance(data, dict):
        return Playlist()
    params = data.get("params")
    entries = []
    tiles = data.get("tiles")
    for item in tiles if isinstance(tiles, list) else []:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            continue
        fields_ = dict(item)
        path = fields_.pop("path")
        queue = fields_.pop("queue", [])
        end_action = fields_.pop("end_action", "")
        entry = entry_from_params(path, fields_)
        if end_action in ("loop", "next", "random", "stop"):
            entry.end_action = end_action
        if isinstance(queue, list):
            entry.queue = [q for q in queue if isinstance(q, str)]
        entries.append(entry)
    return Playlist(entries, params if isinstance(params, dict) else {})


def write_gpls(path: str | os.PathLike, playlist: Playlist, save_positions=True,
               save_paused=True) -> None:
    lines = [GPLS_HEADER, "#P:" + json.dumps(playlist.params, separators=(",", ":"))]
    for idx, entry in enumerate(playlist.entries):
        params = entry.to_gpls_params(save_positions, save_paused)
        lines.append(f"#V{idx}:" + json.dumps(params, separators=(",", ":")))
    lines += [e.path for e in playlist.entries]
    # Write a temporary file and swap it in, so a crash or full disk can't leave
    # a half-written playlist behind.
    # Through a symlink, write the real file instead of replacing the link.
    target = Path(path).resolve()
    try:
        mode = stat.S_IMODE(target.stat().st_mode)
    except OSError:
        umask = os.umask(0)
        os.umask(umask)
        mode = 0o666 & ~umask
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        os.chmod(tmp, mode)  # mkstemp makes it private (0600)
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _number(value, default, lo, hi) -> float:
    """A numeric playlist field, clamped; anything unusable becomes ``default``."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number != number:  # NaN
        return default
    return min(max(number, lo), hi)


def read_m3u(path: str | os.PathLike) -> Playlist:
    base = Path(path).parent
    entries = []
    for ln in _m3u_lines(Path(path), base):
        ln = local_path(ln.strip())
        if not ln or ln.startswith("#"):
            continue
        p = ln if "://" in ln else str((base / ln).resolve())
        entries.append(Entry(p))
    return Playlist(entries)


def _m3u_lines(path: Path, base: Path) -> list[str]:
    """Lines of an .m3u in whatever encoding it uses.

    .m3u8 is UTF-8, but plain .m3u files are often Latin-1/Windows-1252. Lines
    that aren't UTF-8 are matched against the raw file-name bytes first (so they
    find the file as it is named on disk), then read as Windows-1252.
    """
    data = path.read_bytes().removeprefix(b"\xef\xbb\xbf")
    try:
        return data.decode("utf-8").splitlines()
    except UnicodeDecodeError:
        pass
    lines = []
    for raw in data.splitlines():
        try:
            lines.append(raw.decode("utf-8"))
            continue
        except UnicodeDecodeError:
            pass
        try:
            as_bytes = os.fsdecode(raw.strip())  # keeps undecodable bytes as-is (POSIX)
        except UnicodeDecodeError:
            # Windows file names are Unicode, never raw bytes: fsdecode raises there.
            as_bytes = None
        if as_bytes is not None and "://" not in as_bytes and (base / as_bytes).exists():
            lines.append(as_bytes)
        else:
            lines.append(raw.decode("cp1252", errors="replace"))
    return lines


def expand_inputs(inputs, recursive=True) -> tuple[list[Entry], dict]:
    """Turn files, folders and playlists into entries.

    Folders give their videos, GIFs and images in natural order, with their
    subfolders' too if ``recursive``. Files are taken as they are (callers
    check the type). Returns the entries and the params of the first .gpls
    seen, if any.
    """
    entries: list[Entry] = []
    params: dict = {}
    for item in inputs:
        item = local_path(str(item))
        if "://" in item:
            entries.append(Entry(item))
            continue
        p = Path(item).expanduser()
        if p.is_dir():
            entries += [Entry(f) for f in _scan(p, recursive)]
        elif p.suffix.lower() == ".gpls":
            pl = read_gpls(p)
            params = params or pl.params
            entries += pl.entries
        elif p.suffix.lower() in {".m3u", ".m3u8"}:
            entries += read_m3u(p).entries
        elif p.is_file():
            entries.append(Entry(str(p)))
    return entries, params


def _scan(folder: Path, recursive=True) -> list[str]:
    """Videos, GIFs and images in ``folder``, in natural order.

    With ``recursive``, subfolders too, skipping hidden ones: they hold things
    like .Trash-1000 (deleted videos on a drive) and thumbnail caches. The
    folder itself may be hidden if chosen directly.
    """
    found = []
    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if not d.startswith(".")] if recursive else []
        found += [os.path.join(root, f) for f in files if is_media(f)]
    return sorted(found, key=lambda f: natural_key(os.path.relpath(f, folder)))


def siblings(path: str) -> list[str]:
    """Other videos in the same folder, for "replace with random" in a tile."""
    folder = Path(path).parent
    try:
        return sorted((str(f) for f in folder.iterdir() if f.is_file() and is_video(f)),
                      key=natural_key)
    except OSError:
        return []


def folder_media(path: str, kinds) -> list[str]:
    """Files of the given kinds (VIDEO, GIF, IMAGE) in ``path``'s folder, natural order."""
    folder = Path(path).parent
    try:
        return sorted((str(f) for f in folder.iterdir()
                       if f.is_file() and media_kind(f) in kinds), key=natural_key)
    except OSError:
        return []


def step_in_folder(path: str, files: list[str], step: int) -> str | None:
    """The file ``step`` places after (or before) ``path`` in ``files``, wrapping.

    Matched by name, like next_in_folder, so a renamed or deleted current
    file still has neighbours. None if there is no other file.
    """
    if not files:
        return None
    key = natural_key(Path(path).name)
    keys = [natural_key(Path(f).name) for f in files]
    if key in keys:
        index = keys.index(key) + step
    elif step > 0:
        index = next((i for i, k in enumerate(keys) if k > key), len(files))
    else:
        index = max((i for i, k in enumerate(keys) if k < key), default=-1)
    found = files[index % len(files)]
    return None if natural_key(Path(found).name) == key else found


def step_in_queue(path: str, queue: list[str], step: int) -> str | None:
    """The file ``step`` places after (or before) ``path`` in ``queue``, wrapping.

    A path no longer in the queue continues from its start (or end). None if
    the queue has no other file.
    """
    keys = [os.path.normcase(os.path.abspath(f)) for f in queue]
    key = os.path.normcase(os.path.abspath(path))
    if key in keys:
        found = queue[(keys.index(key) + step) % len(queue)]
    elif queue:
        found = queue[0 if step > 0 else -1]
    else:
        return None
    return None if os.path.normcase(os.path.abspath(found)) == key else found


def next_in_folder(path: str) -> str | None:
    """The video after ``path`` in its folder (natural order, wrapping around).

    Matched by name, so a path spelled differently ("a//b.mp4") or a video
    renamed or deleted since it was opened still has a next one.
    """
    folder = siblings(path)
    if not folder:
        return None
    key = natural_key(Path(path).name)
    later = [f for f in folder if natural_key(Path(f).name) > key]
    return later[0] if later else folder[0]
