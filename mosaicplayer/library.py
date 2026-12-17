"""The library's file listing (plan 2.7): scanning, sorting and filtering.

Plain functions over ``FileItem`` rows, so both sidebar views (Grid and List)
show the same order, and the rules are unit-tested without any widgets.
Scanning runs on a background thread; nothing here touches Qt.
"""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass

from .playlist import GIF, IMAGE, VIDEO, media_kind, natural_key

# Sort fields, in the order the sort menu lists them.
SORT_FIELDS = {
    "name": "Name",
    "modified": "Date modified",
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

    @property
    def pixels(self) -> int | None:
        if self.width is None or self.height is None:
            return None
        return self.width * self.height


def _item(entry: os.DirEntry) -> FileItem | None:
    kind = media_kind(entry.name)
    if kind is None or entry.name.startswith("._"):
        return None
    try:
        st = entry.stat()  # on Windows this comes with the listing: no extra disk access
    except OSError:
        return None
    created = getattr(st, "st_birthtime", st.st_ctime)
    return FileItem(entry.path, entry.name, kind, st.st_size, st.st_mtime, created)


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
                    item = _item(entry)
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
    if field in ("modified", "created"):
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
