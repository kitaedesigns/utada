"""What a tile plays next (plan 2.13). Pure Python, unit-tested without Qt.

A tile always has a queue:
- "Play folder in a tile" gives it an explicit one (``Entry.queue``);
- otherwise it is implicit: the media files in the current file's folder, in
  the library's sort order and type filter, read fresh each time (so changing
  the sort changes what comes next, without touching what is playing).
"""

from __future__ import annotations

import math
import os

from . import library

WRAP, STOP_AT_END = "wrap", "stop"
STILL_SECONDS = 5.0  # images and GIFs in Next mode, by default


def _key(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def implicit_queue(path: str, sort="name", descending=False, kind="all") -> list[str]:
    """The media files next to ``path``, as the library would list them."""
    folder = os.path.dirname(os.path.abspath(path))
    items, _ = library.scan_folder(folder, recursive=False)
    items = library.filter_items(items, kind)
    return [i.path for i in library.sort_items(items, sort, descending)]


def step(path: str, files: list[str], step: int, at_end=WRAP) -> str | None:
    """The file ``step`` places from ``path`` in ``files``. Past either end: wrap
    around, or None with STOP_AT_END. A path no longer listed (moved, deleted)
    continues where it was: from the file that took its place, by name order
    when it is not there at all. None if there is no other file."""
    if not files:
        return None
    keys = [_key(f) for f in files]
    key = _key(path)
    if key in keys:
        index = keys.index(key) + step
    else:
        # Gone from the list: the next one is whatever sorted after it by name.
        from .playlist import natural_key
        name = natural_key(os.path.basename(path))
        names = [natural_key(os.path.basename(f)) for f in files]
        if step > 0:
            index = next((i for i, n in enumerate(names) if n > name), len(files)) + step - 1
        else:
            index = max((i for i, n in enumerate(names) if n < name), default=-1) + step + 1
    if not 0 <= index < len(files):
        if at_end == STOP_AT_END:
            return None
        index %= len(files)
    found = files[index]
    return None if _key(found) == key else found


def gif_hold(display_s: float, cycle_s: float | None) -> float:
    """How long a GIF shows in Next mode: whole cycles until at least
    ``display_s`` has passed (a very short GIF doesn't flicker past)."""
    if not cycle_s or cycle_s <= 0:
        return display_s
    return max(1, math.ceil(display_s / cycle_s - 1e-9)) * cycle_s
