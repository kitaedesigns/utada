"""Saved destination folders and the recent-moves list (plan 2.11).

Stored in settings.json: section "destinations" ({"items": [...]}) and section
"recent_moves" ({"items": [...]}, newest first, at most RECENT_LIMIT). Pure
Python, unit-tested without Qt.
"""

from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import asdict, dataclass, field

from . import fileops, settings_file

RECENT_LIMIT = 50
MAX_HOTKEYS = 9  # Ctrl+1..9 / Ctrl+Shift+1..9
PALETTE = ("#4c8dff", "#30d158", "#ff9f0a", "#ff375f", "#bf5af2", "#64d2ff",
           "#ffd60a", "#ac8e68", "#8e8e93")


@dataclass
class Destination:
    label: str
    path: str
    color: str = PALETTE[0]
    create_missing: bool = False

    def problem(self) -> str | None:
        """Why the folder can't be used right now (shown with a warning icon)."""
        return fileops.check_destination(self.path, self.create_missing)


class StatusCache:
    """Destinations' problems (``Destination.problem``), checked on background
    threads and remembered for ``max_age`` seconds. A folder on an offline
    network drive can take seconds to answer, and the right-click ring and its
    menus must open at once. Until a folder's first answer it counts as usable;
    the move itself checks again before it starts."""

    def __init__(self, max_age: float = 5.0):
        self.max_age = max_age
        self._known: dict[tuple, tuple[float, str | None]] = {}
        self._pending: set[tuple] = set()
        self._lock = threading.Lock()

    def problem(self, dest: "Destination") -> str | None:
        key = (dest.path, dest.create_missing)
        with self._lock:
            hit = self._known.get(key)
            stale = hit is None or time.monotonic() - hit[0] > self.max_age
            start = stale and key not in self._pending
            if start:
                self._pending.add(key)
        if start:
            # A daemon thread each: a stuck network check never holds up closing.
            threading.Thread(target=self._check, args=(key, dest), name="dest-check",
                             daemon=True).start()
        return hit[1] if hit is not None else None

    def _check(self, key, dest):
        try:
            found = dest.problem()
        except Exception:  # noqa: BLE001 - unknown: let the move itself say
            found = None
        with self._lock:
            self._known[key] = (time.monotonic(), found)
            self._pending.discard(key)


def _valid_color(value) -> bool:
    return (isinstance(value, str) and len(value) == 7 and value.startswith("#")
            and all(c in "0123456789abcdefABCDEF" for c in value[1:]))


def from_dict(d, index=0) -> Destination | None:
    """One destination from JSON, or None if it isn't usable data."""
    if not isinstance(d, dict):
        return None
    path = d.get("path")
    if not isinstance(path, str) or not path.strip():
        return None
    path = os.path.normpath(path.strip())
    label = d.get("label")
    if not isinstance(label, str) or not label.strip():
        label = os.path.basename(path.rstrip("\\/")) or path
    color = d.get("color")
    if not _valid_color(color):
        color = PALETTE[index % len(PALETTE)]
    return Destination(label.strip()[:40], path, color.lower(), bool(d.get("create_missing")))


def parse(items) -> list[Destination]:
    out = []
    for i, d in enumerate(items if isinstance(items, list) else []):
        dest = from_dict(d, i)
        if dest is not None:
            out.append(dest)
    return out


def load() -> list[Destination]:
    return parse(settings_file.section("destinations").get("items"))


def save(items: list[Destination]) -> None:
    settings_file.update_section("destinations", items=[asdict(d) for d in items])


def export_json(path: str, items: list[Destination]) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"diva_destinations": 1, "items": [asdict(d) for d in items]}, f,
                  indent=2, ensure_ascii=False)
        f.write("\n")


def import_json(path: str) -> list[Destination]:
    """Destinations from an exported file. Raises ValueError if it isn't one."""
    with open(path, encoding="utf-8") as f:
        try:
            data = json.load(f)
        except ValueError as e:
            raise ValueError(f"not a JSON file ({e})") from None
    items = data.get("items") if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise ValueError("no list of destinations in the file")
    found = parse(items)
    if items and not found:
        raise ValueError("none of the entries has a folder")
    return found


def merge(current: list[Destination], new: list[Destination]) -> list[Destination]:
    """Imported destinations added after the current ones; same folder = skipped."""
    seen = {os.path.normcase(d.path) for d in current}
    out = list(current)
    for d in new:
        key = os.path.normcase(d.path)
        if key not in seen:
            seen.add(key)
            out.append(d)
    return out


# --- recent moves ---------------------------------------------------------------

@dataclass
class Move:
    """One finished move or copy, as the recent-moves list keeps it."""
    source: str
    target: str
    copy: bool
    copied: bool = False  # a copy exists at target (Copy, or a cross-drive move)
    sidecars: list = field(default_factory=list)  # [source, target] pairs
    when: float = field(default_factory=time.time)
    undone: bool = False


def load_recent() -> list[Move]:
    out = []
    for d in settings_file.section("recent_moves").get("items") or []:
        try:
            out.append(Move(**{k: d[k] for k in ("source", "target", "copy")},
                            copied=bool(d.get("copied")), when=float(d.get("when", 0)),
                            sidecars=[list(p) for p in d.get("sidecars") or []
                                      if isinstance(p, (list, tuple)) and len(p) == 2],
                            undone=bool(d.get("undone"))))
        except (KeyError, TypeError, ValueError):
            continue
    return out[:RECENT_LIMIT]


def save_recent(moves: list[Move]) -> None:
    settings_file.update_section("recent_moves",
                                 items=[asdict(m) for m in moves[:RECENT_LIMIT]])


RECENT_FOLDERS = 5  # folders offered under "Recent folders" in Move to


def recent_folders(moves: list[Move], limit: int = RECENT_FOLDERS) -> list[str]:
    """The folders files were last moved or copied to, newest first, each once."""
    seen, out = set(), []
    for m in moves:
        folder = os.path.dirname(m.target)
        key = os.path.normcase(os.path.normpath(folder))
        if folder and key not in seen:
            seen.add(key)
            out.append(folder)
            if len(out) >= limit:
                break
    return out


def add_recent(moves: list[Move], new: list[Move]) -> list[Move]:
    return (list(reversed(new)) + moves)[:RECENT_LIMIT]
