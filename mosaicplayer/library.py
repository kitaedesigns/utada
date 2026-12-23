"""The library's file listing (plan 2.7): scanning, sorting and filtering.

Plain functions over ``FileItem`` rows, so both sidebar views (Grid and List)
show the same order, and the rules are unit-tested without any widgets.
Scanning runs on a background thread; nothing here touches Qt.
"""

from __future__ import annotations

import os
import re
import struct
import sys
import time
from dataclasses import dataclass

from .playlist import GIF, IMAGE, VIDEO, media_kind, natural_key

# Sort fields, in the order the sort menu lists them.
SORT_FIELDS = {
    "name": "Name",
    "modified": "Date modified",
    "added": "Date added",
    "created": "Date created",
    "size": "Size",
    "type": "Type",
    "duration": "Duration",
    "resolution": "Resolution",
}
KIND_FILTERS = {"all": "All", VIDEO: "Videos", GIF: "GIFs", IMAGE: "Images"}
KIND_LABELS = {VIDEO: "Video", GIF: "GIF", IMAGE: "Image"}
KIND_BADGES = {VIDEO: "VIDEO", GIF: "GIF", IMAGE: "IMG"}
_KIND_ORDER = {VIDEO: 0, GIF: 1, IMAGE: 2}
# Fields that need each file opened (not just listed): sorting by them waits
# for every file's details.
PROBED_FIELDS = frozenset({"duration", "resolution"})
SCAN_LIMIT = 50_000  # files listed per scan; beyond that, a notice says so


FOLDER = "folder"  # a subfolder shown in the file pane (2.14), not media


@dataclass
class FileItem:
    path: str
    name: str
    kind: str  # VIDEO, GIF or IMAGE
    size: int
    modified: float  # seconds since the epoch
    created: float
    duration: float | None = None  # seconds; None until probed (0 for stills)
    width: int | None = None  # as shown, after rotation
    height: int | None = None
    # Playlist and tag views (R22): a file that isn't there any more, and its
    # place in a manual playlist.
    missing: bool = False
    position: int | None = None
    item_id: int | None = None
    # When the file came into its folder (moved, copied or saved there); see
    # ``added_times``. Without it, the date it was created.
    added: float = 0.0

    def __post_init__(self):
        if not self.added:
            self.added = self.created

    @property
    def pixels(self) -> int | None:
        if self.width is None or self.height is None:
            return None
        return self.width * self.height


def added_times(folder: str) -> dict[str, float]:
    """When each entry of ``folder`` came into it, by name: NTFS's change time,
    which a move, copy or save into the folder sets (Windows keeps no "date
    added"; a rename or an edit sets it too). Read with the folder's listing in
    one call per 64 KB of entries, no file opened. Empty where it can't be read
    (then the date created stands in)."""
    if sys.platform != "win32":
        out = {}
        try:
            with os.scandir(folder) as it:
                for e in it:
                    try:
                        out[e.name] = e.stat(follow_symlinks=False).st_ctime  # (change time here)
                    except OSError:
                        pass
        except OSError:
            pass
        return out
    import ctypes
    from ctypes import wintypes as W
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = W.HANDLE
    k.CreateFileW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, ctypes.c_void_p, W.DWORD,
                              W.DWORD, W.HANDLE]
    k.GetFileInformationByHandleEx.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD]
    k.CloseHandle.argtypes = [W.HANDLE]
    # FILE_READ_ATTRIBUTES, share all, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS (a folder)
    h = k.CreateFileW(_long(folder), 0x80, 7, None, 3, 0x02000000, None)
    if h is None or h == W.HANDLE(-1).value:
        return {}
    out = {}
    try:
        buf = ctypes.create_string_buffer(64 * 1024)
        kind = 15  # FileFullDirectoryRestartInfo, then FileFullDirectoryInfo
        while k.GetFileInformationByHandleEx(h, kind, buf, len(buf)):
            kind = 14
            raw, at = buf.raw, 0
            while True:
                step, = struct.unpack_from("<I", raw, at)
                change, = struct.unpack_from("<q", raw, at + 32)
                size, = struct.unpack_from("<I", raw, at + 60)
                name = raw[at + 68:at + 68 + size].decode("utf-16-le", "replace")
                if change > 0:
                    out[name] = change / 1e7 - 11644473600  # (100 ns since 1601)
                if not step:
                    break
                at += step
    finally:
        k.CloseHandle(h)
    return out


def _long(path: str) -> str:
    path = os.path.abspath(path)
    if len(path) < 240 or path.startswith("\\\\"):
        return path
    return "\\\\?\\" + path


def _item(entry: os.DirEntry, added: dict | None = None) -> FileItem | None:
    kind = media_kind(entry.name)
    if kind is None or entry.name.startswith("._"):
        return None
    try:
        st = entry.stat()  # on Windows this comes with the listing: no extra disk access
    except OSError:
        return None
    created = getattr(st, "st_birthtime", st.st_ctime)
    return FileItem(entry.path, entry.name, kind, st.st_size, st.st_mtime, created,
                    added=(added or {}).get(entry.name, 0.0))


def scan_folder(folder: str, recursive=False, limit=SCAN_LIMIT, cancelled=lambda: False):
    """Media files in ``folder`` (and its subfolders with ``recursive``, skipping
    hidden ones), unsorted. Returns (items, complete): ``complete`` is False if
    ``limit`` was reached or the scan was cancelled."""
    items: list[FileItem] = []
    pending = [folder]
    while pending:
        if cancelled():
            return items, False
        current = pending.pop()
        added = added_times(current)
        try:
            with os.scandir(current) as it:
                for entry in it:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if recursive and not entry.name.startswith("."):
                                pending.append(entry.path)
                            continue
                    except OSError:
                        continue
                    item = _item(entry, added)
                    if item is not None:
                        items.append(item)
                        if len(items) >= limit:
                            return items, False
        except OSError:
            continue  # unreadable or gone: skip it
    return items, True


def subfolders(folder: str) -> list[str]:
    """Visible subfolders of ``folder``, in natural order."""
    try:
        with os.scandir(folder) as it:
            found = [e.path for e in it
                     if not e.name.startswith(".") and _is_dir(e)]
    except OSError:
        return []
    return sorted(found, key=lambda p: natural_key(os.path.basename(p)))


def folder_samples(folder: str, n=3, budget=5000) -> list[FileItem]:
    """The first ``n`` media files of ``folder`` in name order (its own, then the
    first subfolders' if it has none), for the folder's preview in the grid."""
    found: list[FileItem] = []
    subs: list[str] = []
    try:
        with os.scandir(folder) as it:
            for k, entry in enumerate(it):
                if k >= budget:
                    break
                if _is_dir(entry):
                    if not entry.name.startswith("."):
                        subs.append(entry.path)
                    continue
                item = _item(entry)
                if item is not None:
                    found.append(item)
    except OSError:
        return []
    if not found:
        for sub in sorted(subs, key=lambda p: natural_key(os.path.basename(p)))[:4]:
            found += folder_samples(sub, n, budget) if len(found) < n else []
        return found[:n]
    return sorted(found, key=lambda i: natural_key(i.name))[:n]


def _is_dir(entry: os.DirEntry) -> bool:
    try:
        return entry.is_dir(follow_symlinks=False)
    except OSError:
        return False


def has_media(folder: str, budget=20_000) -> bool:
    """True if ``folder`` or any folder under it holds a media file.

    Stops at the first one. Gives up after looking at ``budget`` entries and
    answers True then: a huge folder is shown rather than hidden by mistake.
    """
    pending = [folder]
    seen = 0
    while pending:
        try:
            with os.scandir(pending.pop()) as it:
                for entry in it:
                    seen += 1
                    if seen > budget:
                        return True
                    if entry.name.startswith("."):
                        continue
                    if _is_dir(entry):
                        pending.append(entry.path)
                    elif media_kind(entry.name) is not None and not entry.name.startswith("._"):
                        return True
        except OSError:
            continue
    return False


def _missing_last(value, descending: bool):
    """Sort key part: unknown values (None) go last in both directions."""
    if value is None:
        return (1, 0)
    return (0, -value if descending else value)


def sort_items(items: list[FileItem], field: str, descending=False) -> list[FileItem]:
    """A sorted copy. Ties (and the Name sort) use natural name order, so
    "clip2" comes before "clip10"; files not yet probed sort last."""
    by_name = sorted(items, key=lambda i: (natural_key(i.name), i.path.lower()))
    if field == "name":
        return by_name[::-1] if descending else by_name
    if field == "playlist":  # a manual playlist's own order
        ordered = sorted(by_name, key=lambda i: _missing_last(i.position, False))
        return ordered[::-1] if descending else ordered
    if field == "type":
        # Stable: within a type, name order.
        return sorted(by_name, key=lambda i: _KIND_ORDER.get(i.kind, 9), reverse=descending)
    value = {
        "modified": lambda i: i.modified,
        "created": lambda i: i.created,
        "added": lambda i: i.added,
        "size": lambda i: i.size,
        "duration": lambda i: i.duration,
        "resolution": lambda i: i.pixels,
    }.get(field)
    if value is None:
        return by_name
    return sorted(by_name, key=lambda i: _missing_last(value(i), descending))


def sort_folders(folders: list[FileItem], field: str, descending=False) -> list[FileItem]:
    """Subfolders (shown before the files) in the same order as the files where
    it means something: by name, date modified or date created. Size, type,
    duration and resolution don't apply to a folder: those keep name order."""
    by_name = sorted(folders, key=lambda i: (natural_key(i.name), i.path.lower()))
    if field == "name":
        return by_name[::-1] if descending else by_name
    if field in ("modified", "created", "added"):  # (a folder's date added: its date created)
        return sorted(by_name, key=lambda i: getattr(i, field), reverse=descending)
    return by_name


def subfolder_entries(folder: str) -> list[tuple[str, float, float]]:
    """Visible subfolders of ``folder`` as (path, modified, created), natural order.
    The times come with the listing on Windows (no extra disk access)."""
    out = []
    try:
        with os.scandir(folder) as it:
            for e in it:
                if e.name.startswith(".") or not _is_dir(e):
                    continue
                try:
                    st = e.stat(follow_symlinks=False)
                    out.append((e.path, st.st_mtime, getattr(st, "st_birthtime", st.st_ctime)))
                except OSError:
                    out.append((e.path, 0.0, 0.0))
    except OSError:
        return []
    return sorted(out, key=lambda t: natural_key(os.path.basename(t[0])))


def search_terms(text: str) -> list[str]:
    """The words of a search, any case; "quoted words" stay one phrase."""
    return [t.casefold() for quoted, word in re.findall(r'"([^"]*)"?|(\S+)', text)
            for t in [quoted.strip() if quoted else word] if t]


def name_matches(name: str, terms: list[str]) -> bool:
    """Whether the name holds every term, in any order and any case."""
    name = name.casefold()
    return all(t in name for t in terms)


def filter_items(items: list[FileItem], kind="all", text="", since: float | None = None):
    """Items of ``kind`` ("all" or VIDEO/GIF/IMAGE) whose name holds every word
    of ``text`` (any order, any case), modified at or after ``since``."""
    terms = search_terms(text)
    return [i for i in items
            if (kind == "all" or i.kind == kind)
            and name_matches(i.name, terms)
            and (since is None or i.modified >= since)]


def format_duration(seconds: float | None) -> str:
    if seconds is None or seconds <= 0:
        return ""
    s = int(round(seconds))
    h, rest = divmod(s, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def format_size(n: int) -> str:
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024
    return ""


def format_time(t: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t))
