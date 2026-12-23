"""Tags and playlists (R22): one local SQLite file, no Qt.

``library.db`` sits next to settings.json. It holds:

- ``media``: files the app knows because they were tagged or put in a playlist
  (path, size, modified time, a content fingerprint, whether it was last seen);
- ``tag`` and ``media_tag``: any number of tags per file;
- ``playlist`` and ``playlist_item``: manual playlists (an ordered list of
  files; a file can be in many) and smart playlists (a saved tag rule such as
  ``keynote AND 2025`` whose contents follow the tags);
- per file, its own view settings: mirrored or not (``flip``), turned or not
  (``rotate``, clockwise degrees) and its bookmarks (seconds, as JSON). They
  follow the file like its tags do.

Every change goes through a small journal, so each user action is one
``Change`` that ``undo`` and ``redo`` replay row by row (one Ctrl+Z undoes
tagging 50 files). Files the app moves follow with ``moved``; files renamed
outside the app are found again by fingerprint (``reconcile``). A damaged
database file is set aside and replaced (``recovered_from`` says where it went).
"""

from __future__ import annotations

import colorsys
import hashlib
import json
import logging
import functools
import os
import re
import shutil
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from .playlist import media_kind, natural_key

log = logging.getLogger(__name__)

FILE_NAME = "library.db"
SCHEMA_VERSION = 4
FINGERPRINT_CHUNK = 1 << 20  # hash of the first and last 1 MB, plus the size
MANUAL, SMART = "manual", "smart"
FAVORITE = "Favorite"  # the built-in tag the ring's Favorite sets; always listed first
# New tags' colours: the first no tag has, else the least used. No red, orange
# or yellow: the plan keeps red for destructive actions and has no orange or
# yellow anywhere (2.14). Neighbours differ in hue, so tags made one after
# another never look alike.
TAG_COLORS = ["#64b5f6", "#81c784", "#4dd0e1", "#9575cd", "#4db6ac", "#7986cb",
              "#f06292", "#ba68c8", "#a1887f", "#90a4ae",
              "#1e88e5", "#9ccc65", "#00acc1", "#b39ddb", "#80cbc4", "#5c6bc0",
              "#f48fb1", "#ce93d8", "#8d6e63", "#78909c", "#43a047", "#7e57c2",
              "#ec407a", "#bcaaa4"]


def tag_color(i: int) -> str:
    """The ``i``-th tag color: TAG_COLORS, then as many more as needed, hues
    spread by the golden angle over green to pink (no red, orange or yellow)
    at three lightnesses, so no two tags ever need the same color."""
    if i < len(TAG_COLORS):
        return TAG_COLORS[i]
    i -= len(TAG_COLORS)
    hue = (75 + (i * 137.508) % 260) / 360  # 75°..335°: green, cyan, blue, purple, pink
    light = (0.62, 0.74, 0.50)[(i // 7) % 3]
    r, g, b = colorsys.hls_to_rgb(hue, light, 0.55)
    return "#%02x%02x%02x" % (round(r * 255), round(g * 255), round(b * 255))


def _spread_tag_colors(con):
    """Tags sharing a color (they took them in turn from a short list): the
    oldest keeps it, each other one takes the first color no tag has."""
    if not con.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'tag'") \
            .fetchone():
        return
    rows = con.execute("SELECT id, color FROM tag ORDER BY id").fetchall()
    used, again = set(), []
    for tag_id, color in rows:
        if not color:
            continue  # no color: left so
        if color.lower() in used:
            again.append(tag_id)
        used.add(color.lower())
    i = 0
    for tag_id in again:
        while tag_color(i) in used:
            i += 1
        used.add(tag_color(i))
        con.execute("UPDATE tag SET color = ? WHERE id = ?", (tag_color(i), tag_id))

_SCHEMA = """
CREATE TABLE media (
    id INTEGER PRIMARY KEY,
    path TEXT NOT NULL,
    key TEXT NOT NULL UNIQUE,
    size INTEGER,
    mtime REAL,
    fingerprint TEXT,
    last_seen REAL,
    flip INTEGER,
    bookmarks TEXT,
    rotate INTEGER
);
CREATE INDEX media_fingerprint ON media(fingerprint);
CREATE TABLE tag (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    key TEXT NOT NULL UNIQUE,
    color TEXT
);
CREATE TABLE media_tag (
    media_id INTEGER NOT NULL,
    tag_id INTEGER NOT NULL,
    PRIMARY KEY (media_id, tag_id)
);
CREATE INDEX media_tag_tag ON media_tag(tag_id);
CREATE TABLE playlist (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    rule TEXT,
    sort_order INTEGER,
    created REAL,
    modified REAL
);
CREATE TABLE playlist_item (
    id INTEGER PRIMARY KEY,
    playlist_id INTEGER NOT NULL,
    media_id INTEGER NOT NULL,
    position INTEGER NOT NULL
);
CREATE INDEX playlist_item_list ON playlist_item(playlist_id, position);
CREATE INDEX playlist_item_media ON playlist_item(media_id);
"""

# Columns that identify a row, per table (for the journal).
_KEYS = {"tag": ("id",), "playlist": ("id",), "playlist_item": ("id",),
         "media_tag": ("media_id", "tag_id"), "media": ("id",)}


@functools.lru_cache(maxsize=1 << 16)
def path_key(path: str) -> str:
    """How two spellings of one path compare (case and separators on Windows).
    Remembered: abspath asks Windows for the full path each time."""
    return os.path.normcase(os.path.abspath(path))


def tag_key(name: str) -> str:
    return " ".join(name.split()).casefold()


def tag_order(name: str):
    """Sort key for tags: Favorite first, then natural order."""
    return (tag_key(name) != tag_key(FAVORITE), natural_key(name))


def clean_tag(name: str) -> str:
    return " ".join(name.split())


def fingerprint(path: str) -> str | None:
    """Hash of the first and last 1 MB and the size; None if unreadable."""
    try:
        size = os.path.getsize(path)
        h = hashlib.sha256(str(size).encode())
        with open(path, "rb") as f:
            h.update(f.read(FINGERPRINT_CHUNK))
            if size > FINGERPRINT_CHUNK:
                f.seek(max(size - FINGERPRINT_CHUNK, FINGERPRINT_CHUNK))
                h.update(f.read(FINGERPRINT_CHUNK))
        return h.hexdigest()
    except OSError:
        return None


@dataclass
class Tag:
    id: int
    name: str
    color: str | None
    count: int = 0


@dataclass
class PlaylistInfo:
    id: int
    name: str
    kind: str
    rule: str = ""
    count: int = 0


@dataclass
class Item:
    """One entry of a playlist or tag view. ``item_id`` is the playlist row
    (None for tag and smart views); ``position`` is its place in a manual list."""
    path: str
    media_id: int
    item_id: int | None = None
    position: int | None = None


@dataclass
class Change:
    """What one action changed, row by row, so it can be undone and redone."""
    label: str
    ops: list = field(default_factory=list)

    def __bool__(self):
        return bool(self.ops)


class RuleError(ValueError):
    pass


# --- smart rules ------------------------------------------------------------------
#
# rule   := term (OR term)*
# term   := factor ((AND | NOT factor-as-"and not" | factor)*      adjacent = AND
# factor := NOT factor | "(" rule ")" | tag | "quoted tag"
#
# Words are case-insensitive. "best-of NOT draft" means best-of and not draft.

_TOKEN = re.compile(r'\s*(?:(\()|(\))|"([^"]*)"|([^\s()"]+))')


def _tokens(rule: str) -> list[tuple[str, str]]:
    out, pos = [], 0
    rule = rule.strip()
    while pos < len(rule):
        m = _TOKEN.match(rule, pos)
        if not m or m.end() == pos:
            raise RuleError(f"Can't read the rule near “{rule[pos:pos + 12]}”")
        pos = m.end()
        if m.group(1):
            out.append(("(", "("))
        elif m.group(2):
            out.append((")", ")"))
        elif m.group(3) is not None:
            out.append(("tag", m.group(3)))
        else:
            word = m.group(4)
            upper = word.upper()
            out.append((upper, word) if upper in ("AND", "OR", "NOT") else ("tag", word))
    return out


def parse_rule(rule: str):
    """A nested tuple: ("tag", name) | ("not", x) | ("and", a, b) | ("or", a, b)."""
    tokens = _tokens(rule)
    if not tokens:
        raise RuleError("The rule is empty")
    pos = 0

    def peek():
        return tokens[pos][0] if pos < len(tokens) else None

    def take():
        nonlocal pos
        pos += 1
        return tokens[pos - 1]

    def factor():
        kind = peek()
        if kind == "NOT":
            take()
            return ("not", factor())
        if kind == "(":
            take()
            inner = expr()
            if peek() != ")":
                raise RuleError("A bracket is not closed")
            take()
            return inner
        if kind == "tag":
            return ("tag", take()[1])
        raise RuleError("A tag name is missing" if kind is None
                        else f"Unexpected “{tokens[pos][1]}”")

    def term():
        node = factor()
        while peek() in ("AND", "NOT", "tag", "("):
            if peek() == "AND":
                take()
                node = ("and", node, factor())
            elif peek() == "NOT":
                take()
                node = ("and", node, ("not", factor()))
            else:
                node = ("and", node, factor())
        return node

    def expr():
        node = term()
        while peek() == "OR":
            take()
            node = ("or", node, term())
        return node

    tree = expr()
    if pos != len(tokens):
        raise RuleError(f"Unexpected “{tokens[pos][1]}”")
    return tree


def rule_tags(tree) -> set[str]:
    if tree[0] == "tag":
        return {tag_key(tree[1])}
    return set().union(*(rule_tags(t) for t in tree[1:]))


# --- the database -----------------------------------------------------------------

class LibraryDB:
    """The tag and playlist store. Safe to use from several threads (one lock)."""

    def __init__(self, path: str | os.PathLike | None = None, now=time.time):
        self.path = Path(path) if path is not None else None
        self.now = now
        self.recovered_from: str | None = None  # where a damaged file was moved to
        self._lock = threading.RLock()
        self._journal: list | None = None
        self.con = self._open()

    # opening, upgrading, recovering

    def _open(self) -> sqlite3.Connection:
        if self.path is None:
            return self._prepare(sqlite3.connect(":memory:", check_same_thread=False))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            con = sqlite3.connect(str(self.path), check_same_thread=False)
            return self._prepare(con)
        except sqlite3.DatabaseError as e:
            try:
                con.close()
            except Exception:
                pass
            backup = self.path.with_name(f"{self.path.stem}.damaged-{time.strftime('%Y%m%d-%H%M%S')}"
                                         f"{self.path.suffix}")
            log.error("library database unreadable (%s); moved to %s", e, backup)
            os.replace(self.path, backup)
            for extra in ("-wal", "-shm", "-journal"):
                try:
                    os.remove(str(self.path) + extra)
                except OSError:
                    pass
            self.recovered_from = str(backup)
            return self._prepare(sqlite3.connect(str(self.path), check_same_thread=False))

    def _prepare(self, con: sqlite3.Connection) -> sqlite3.Connection:
        con.row_factory = sqlite3.Row
        ok = con.execute("PRAGMA quick_check").fetchone()[0]
        if ok != "ok":
            raise sqlite3.DatabaseError(ok)
        version = con.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            if con.execute("SELECT count(*) FROM sqlite_master").fetchone()[0]:
                raise sqlite3.DatabaseError("not a library database")
            con.executescript(_SCHEMA)
            con.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            con.commit()
        elif version > SCHEMA_VERSION:
            raise sqlite3.DatabaseError(f"made by a newer version (schema {version})")
        elif version < SCHEMA_VERSION:
            if self.path is not None:  # keep a copy of the old file first
                shutil.copy2(self.path, self.path.with_name(f"{self.path.stem}.v{version}.bak"))
            if version < 2:  # v2: each file's flip and bookmarks
                con.execute("ALTER TABLE media ADD COLUMN flip INTEGER")
                con.execute("ALTER TABLE media ADD COLUMN bookmarks TEXT")
            if version < 3:  # v3: each file's rotation
                con.execute("ALTER TABLE media ADD COLUMN rotate INTEGER")
            if version < 4:  # v4: tags that share a color get colors of their own
                _spread_tag_colors(con)
            con.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            con.commit()
        con.execute("PRAGMA foreign_keys = OFF")
        return con

    def close(self):
        with self._lock:
            self.con.close()

    # the journal

    def _run(self, label: str, work) -> Change:
        """Run ``work()`` in one transaction, recording its row changes."""
        with self._lock:
            self._journal = []
            try:
                work()
                self.con.commit()
            except BaseException:
                self.con.rollback()
                raise
            finally:
                ops, self._journal = self._journal, None
            return Change(label, ops)

    def _insert(self, table: str, row: dict) -> int:
        cols = ", ".join(row)
        cur = self.con.execute(f"INSERT INTO {table} ({cols}) VALUES "
                               f"({', '.join('?' * len(row))})", list(row.values()))
        if "id" in _KEYS[table] and "id" not in row:
            row = {"id": cur.lastrowid, **row}
        if self._journal is not None:
            self._journal.append(("ins", table, dict(row)))
        return cur.lastrowid

    def _delete(self, table: str, where: str, args=()):
        rows = [dict(r) for r in self.con.execute(f"SELECT * FROM {table} WHERE {where}", args)]
        if rows:
            self.con.execute(f"DELETE FROM {table} WHERE {where}", args)
            if self._journal is not None:
                self._journal += [("del", table, r) for r in rows]
        return rows

    def _update(self, table: str, key: dict, values: dict):
        where = " AND ".join(f"{k} = ?" for k in key)
        old = self.con.execute(f"SELECT * FROM {table} WHERE {where}", list(key.values())).fetchone()
        if old is None:
            return
        old = {k: old[k] for k in values}
        if old == values:
            return
        self.con.execute(f"UPDATE {table} SET {', '.join(f'{k} = ?' for k in values)} "
                         f"WHERE {where}", [*values.values(), *key.values()])
        if self._journal is not None:
            self._journal.append(("upd", table, dict(key), old, dict(values)))

    def _apply(self, ops, forward: bool):
        for op in (ops if forward else reversed(ops)):
            kind, table = op[0], op[1]
            if kind == "upd":
                key, old, new = op[2], op[3], op[4]
                values = new if forward else old
                where = " AND ".join(f"{k} = ?" for k in key)
                self.con.execute(f"UPDATE {table} SET {', '.join(f'{k} = ?' for k in values)} "
                                 f"WHERE {where}", [*values.values(), *key.values()])
                continue
            row = op[2]
            if (kind == "ins") == forward:
                cols = ", ".join(row)
                self.con.execute(f"INSERT OR REPLACE INTO {table} ({cols}) VALUES "
                                 f"({', '.join('?' * len(row))})", list(row.values()))
            else:
                keys = _KEYS[table]
                self.con.execute(f"DELETE FROM {table} WHERE "
                                 + " AND ".join(f"{k} = ?" for k in keys),
                                 [row[k] for k in keys])

    def undo(self, change: Change):
        with self._lock:
            self._apply(change.ops, forward=False)
            self.con.commit()

    def redo(self, change: Change):
        with self._lock:
            self._apply(change.ops, forward=True)
            self.con.commit()

    # media

    def media_id(self, path: str, create=True) -> int | None:
        """The row for ``path``; with ``create``, adds it (with its fingerprint).
        Media rows are never undone: they only remember files, and keeping them
        lets a redo put tags back on the same row."""
        key = path_key(path)
        with self._lock:
            row = self.con.execute("SELECT id FROM media WHERE key = ?", (key,)).fetchone()
            if row is not None or not create:
                return row["id"] if row else None
            try:
                st = os.stat(path)
                size, mtime = st.st_size, st.st_mtime
            except OSError:
                size = mtime = None
            journal, self._journal = self._journal, None  # not part of the undo step
            try:
                cur = self.con.execute(
                    "INSERT INTO media (path, key, size, mtime, fingerprint, last_seen) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (os.path.abspath(path), key, size, mtime, fingerprint(path), self.now()))
            finally:
                self._journal = journal
            return cur.lastrowid

    def path_of(self, media_id: int) -> str | None:
        with self._lock:
            row = self.con.execute("SELECT path FROM media WHERE id = ?", (media_id,)).fetchone()
        return row["path"] if row else None

    def moved(self, old: str, new: str) -> bool:
        """The app moved or renamed a file: its tags and playlists follow."""
        with self._lock:
            row = self.con.execute("SELECT id FROM media WHERE key = ?",
                                   (path_key(old),)).fetchone()
            if row is None:
                return False
            target = self.con.execute("SELECT id FROM media WHERE key = ?",
                                      (path_key(new),)).fetchone()
            if target is not None and target["id"] != row["id"]:
                self._merge_media(row["id"], target["id"])
            self.con.execute("UPDATE media SET path = ?, key = ?, last_seen = ? WHERE id = ?",
                             (os.path.abspath(new), path_key(new), self.now(), row["id"]))
            self.con.commit()
            return True

    def moved_folder(self, old: str, new: str) -> bool:
        """The app moved a folder: the tags and playlists of every file in it
        (at any depth) follow."""
        prefix = path_key(old).rstrip("\\/") + os.sep
        with self._lock:
            rows = self.con.execute("SELECT path FROM media WHERE substr(key, 1, ?) = ?",
                                    (len(prefix), prefix)).fetchall()
        base = len(os.path.abspath(old).rstrip("\\/")) + 1
        changed = self.moved(old, new)  # the folder's own tags (folders can be tagged too)
        for row in rows:
            rest = os.path.abspath(row["path"])[base:]
            changed |= self.moved(row["path"], os.path.join(new, rest))
        return changed

    def _merge_media(self, keep: int, gone: int):
        """Fold row ``gone`` into ``keep`` (a file arrived where a known one was)."""
        self.con.execute("INSERT OR IGNORE INTO media_tag (media_id, tag_id) "
                         "SELECT ?, tag_id FROM media_tag WHERE media_id = ?", (keep, gone))
        self.con.execute("DELETE FROM media_tag WHERE media_id = ?", (gone,))
        self.con.execute("UPDATE media SET flip = coalesce(flip, (SELECT flip FROM media "
                         "WHERE id = ?)), bookmarks = coalesce(bookmarks, (SELECT bookmarks "
                         "FROM media WHERE id = ?)), rotate = coalesce(rotate, (SELECT rotate "
                         "FROM media WHERE id = ?)) WHERE id = ?", (gone, gone, gone, keep))
        self.con.execute("UPDATE playlist_item SET media_id = ? WHERE media_id = ?", (keep, gone))
        self.con.execute("DELETE FROM media WHERE id = ?", (gone,))

    # each file's view: flip, rotation and bookmarks (not undone: settings, not edits)

    def media_info(self, path: str) -> tuple[bool | None, list[float]]:
        """The file's flip (None: never set) and bookmarks, in time order."""
        with self._lock:
            row = self.con.execute("SELECT flip, bookmarks FROM media WHERE key = ?",
                                   (path_key(path),)).fetchone()
        if row is None:
            return None, []
        try:
            marks = sorted(float(t) for t in json.loads(row["bookmarks"] or "[]"))
        except (TypeError, ValueError):
            marks = []
        return (None if row["flip"] is None else bool(row["flip"])), marks

    def set_flip(self, path: str, flip: bool):
        self._set_media(path, flip=int(bool(flip)))

    def rotation(self, path: str) -> int | None:
        """The file's turn, clockwise: 0, 90, 180 or 270 (None: never set)."""
        with self._lock:
            row = self.con.execute("SELECT rotate FROM media WHERE key = ?",
                                   (path_key(path),)).fetchone()
        if row is None or row["rotate"] is None:
            return None
        return int(row["rotate"]) // 90 * 90 % 360

    def set_rotation(self, path: str, degrees: int):
        self._set_media(path, rotate=int(degrees) // 90 * 90 % 360)

    def set_bookmarks(self, path: str, seconds):
        self._set_media(path, bookmarks=json.dumps(sorted(round(float(t), 3) for t in seconds)))

    def copied(self, source: str, copy: str) -> bool:
        """The app copied a file: the copy gets the original's flip, rotation and
        bookmarks (its tags and playlists stay the original's own)."""
        flip, marks = self.media_info(source)
        turn = self.rotation(source)
        if flip is None and turn is None and not marks:
            return False
        values = {"bookmarks": json.dumps(marks)}
        if flip is not None:
            values["flip"] = int(flip)
        if turn is not None:
            values["rotate"] = turn
        self._set_media(copy, **values)
        return True

    def _set_media(self, path: str, **values):
        with self._lock:
            media = self.media_id(path)
            self.con.execute(f"UPDATE media SET {', '.join(f'{k} = ?' for k in values)} "
                             "WHERE id = ?", [*values.values(), media])
            self.con.commit()

    def reconcile(self, folder: str, present: list[str], recursive=False,
                  sizes: dict[str, int] | None = None) -> int:
        """A folder was listed: known files that vanished from it are looked for
        among the files that are new to the database (same size, then the same
        fingerprint). ``sizes`` (path -> bytes, from the listing) saves asking
        the disk for each new file's size. Returns how many were found again."""
        base = path_key(folder).rstrip("\\/") + os.sep
        present_keys = {path_key(p): p for p in present}
        with self._lock:
            rows = self.con.execute("SELECT id, key, size, fingerprint FROM media "
                                    "WHERE key LIKE ? ESCAPE '\\'",
                                    (_like_prefix(base),)).fetchall()
            known = {r["key"] for r in rows}
            if not recursive:
                rows = [r for r in rows if os.sep not in r["key"][len(base):]]
            gone = [r for r in rows if r["key"] not in present_keys and r["fingerprint"]]
            if not gone:
                return 0
            # (Every known file under the folder is in ``known``: no query per file.)
            fresh = [p for k, p in present_keys.items() if k not in known]
        wanted = {r["size"] for r in gone}
        by_size: dict[int, list[str]] = {}
        for p in fresh:
            try:
                size = sizes[p] if sizes is not None and p in sizes else os.path.getsize(p)
            except OSError:
                continue
            if size in wanted:  # only a vanished file's size can match
                by_size.setdefault(size, []).append(p)
        found = 0
        for r in gone:
            if os.path.exists(r["key"]):
                continue  # still there (listed differently): not moved
            for p in by_size.get(r["size"], []):
                if fingerprint(p) == r["fingerprint"]:
                    with self._lock:
                        self.con.execute("UPDATE media SET path = ?, key = ?, last_seen = ? "
                                         "WHERE id = ?", (os.path.abspath(p), path_key(p),
                                                          self.now(), r["id"]))
                        self.con.commit()
                    by_size[r["size"]].remove(p)
                    found += 1
                    break
        return found

    def relocate(self, old: str, new: str) -> bool:
        """Locate…: point a missing entry at the file the user picked."""
        return self.moved(old, new)

    # tags

    def tags(self) -> list[Tag]:
        with self._lock:
            rows = self.con.execute(
                "SELECT t.id, t.name, t.color, count(mt.media_id) AS n FROM tag t "
                "LEFT JOIN media_tag mt ON mt.tag_id = t.id GROUP BY t.id").fetchall()
        tags = [Tag(r["id"], r["name"], r["color"], r["n"]) for r in rows]
        return sorted(tags, key=lambda t: tag_order(t.name))

    def favorite_id(self) -> int:
        """The Favorite tag, made if it isn't there yet (not an undo step)."""
        with self._lock:
            journal, self._journal = self._journal, None
            try:
                tag = self._ensure_tag(FAVORITE)
                self.con.commit()
            finally:
                self._journal = journal
            return tag

    def tag_id(self, name: str) -> int | None:
        with self._lock:
            row = self.con.execute("SELECT id FROM tag WHERE key = ?", (tag_key(name),)).fetchone()
        return row["id"] if row else None

    def _ensure_tag(self, name: str) -> int:
        row = self.con.execute("SELECT id FROM tag WHERE key = ?", (tag_key(name),)).fetchone()
        if row:
            return row["id"]
        return self._insert("tag", {"name": clean_tag(name), "key": tag_key(name),
                                    "color": self._free_color()})

    def _free_color(self) -> str:
        """The first color (TAG_COLORS, then ``tag_color``'s) no tag has."""
        used = {row["color"].lower() for row in self.con.execute("SELECT color FROM tag")
                if row["color"]}
        i = 0
        while tag_color(i) in used:
            i += 1
        return tag_color(i)

    def tags_of(self, path: str) -> list[str]:
        return self.tags_for([path]).get(path_key(path), [])

    def tags_for(self, paths) -> dict[str, list[str]]:
        """Tag names per path key, for the paths that have any."""
        keys = list({path_key(p) for p in paths})
        out: dict[str, list[str]] = {}
        with self._lock:
            for start in range(0, len(keys), 500):  # SQLite's limit on ? per query
                chunk = keys[start:start + 500]
                rows = self.con.execute(
                    "SELECT m.key, t.name FROM media m JOIN media_tag mt ON mt.media_id = m.id "
                    f"JOIN tag t ON t.id = mt.tag_id WHERE m.key IN ({','.join('?' * len(chunk))})",
                    chunk).fetchall()
                for r in rows:
                    out.setdefault(r["key"], []).append(r["name"])
        for names in out.values():
            names.sort(key=natural_key)
        return out

    def edit_tags(self, paths, add=(), remove=()) -> Change:
        """Add and remove tags on files, as one undoable change."""
        add = [clean_tag(n) for n in add if clean_tag(n)]
        remove = {tag_key(n) for n in remove}
        paths = list(dict.fromkeys(paths))
        n = len(paths)

        def work():
            ids = [self.media_id(p) for p in paths]
            for name in add:
                tid = self._ensure_tag(name)
                for mid in ids:
                    if not self.con.execute("SELECT 1 FROM media_tag WHERE media_id = ? AND "
                                            "tag_id = ?", (mid, tid)).fetchone():
                        self._insert("media_tag", {"media_id": mid, "tag_id": tid})
            for key in remove:
                row = self.con.execute("SELECT id FROM tag WHERE key = ?", (key,)).fetchone()
                if row:
                    for mid in ids:
                        self._delete("media_tag", "media_id = ? AND tag_id = ?", (mid, row["id"]))
        what = "Tag" if add and not remove else "Untag" if remove and not add else "Edit tags of"
        folders = sum(1 for p in paths if os.path.isdir(p))
        noun = ("folder" if folders == n else "item") if folders else "file"
        return self._run(f"{what} {n} {noun}{'s' if n != 1 else ''}", work)

    def rename_tag(self, tag_id: int, name: str) -> Change:
        """Rename; renaming to another tag's name merges into that tag."""
        name = clean_tag(name)
        if not name:
            raise ValueError("A tag needs a name")
        with self._lock:
            other = self.con.execute("SELECT id FROM tag WHERE key = ? AND id != ?",
                                     (tag_key(name), tag_id)).fetchone()
        if other:
            return self.merge_tags(tag_id, other["id"])
        return self._run(f"Rename tag to {name}",
                         lambda: self._update("tag", {"id": tag_id},
                                              {"name": name, "key": tag_key(name)}))

    def recolor_tag(self, tag_id: int, color: str | None) -> Change:
        return self._run("Change tag color",
                         lambda: self._update("tag", {"id": tag_id}, {"color": color}))

    def merge_tags(self, source: int, target: int) -> Change:
        """Every file tagged ``source`` gets ``target``; ``source`` goes away."""
        def work():
            for r in self.con.execute("SELECT media_id FROM media_tag WHERE tag_id = ?",
                                      (source,)).fetchall():
                if not self.con.execute("SELECT 1 FROM media_tag WHERE media_id = ? AND "
                                        "tag_id = ?", (r["media_id"], target)).fetchone():
                    self._insert("media_tag", {"media_id": r["media_id"], "tag_id": target})
            self._delete("media_tag", "tag_id = ?", (source,))
            self._delete("tag", "id = ?", (source,))
        return self._run("Merge tags", work)

    def delete_tag(self, tag_id: int) -> Change:
        def work():
            self._delete("media_tag", "tag_id = ?", (tag_id,))
            self._delete("tag", "id = ?", (tag_id,))
        return self._run("Delete tag", work)

    def media_with_tag(self, tag_id: int) -> set[int]:
        with self._lock:
            return {r[0] for r in self.con.execute(
                "SELECT media_id FROM media_tag WHERE tag_id = ?", (tag_id,))}

    def paths_with_tags(self, names) -> set[str]:
        """Path keys of files that have every one of the tags (the sidebar's tag filter)."""
        sets = []
        for name in names:
            tid = self.tag_id(name)
            if tid is None:
                return set()
            sets.append(self.media_with_tag(tid))
        if not sets:
            return set()
        ids = set.intersection(*sets)
        return self._keys_of(ids)

    def all_tagged(self) -> dict[str, list[str]]:
        """Every tagged file: path -> its tag names (for Ctrl+K search)."""
        out: dict[str, list[str]] = {}
        with self._lock:
            rows = self.con.execute(
                "SELECT m.path, t.name FROM media_tag mt JOIN media m ON m.id = mt.media_id "
                "JOIN tag t ON t.id = mt.tag_id ORDER BY t.name").fetchall()
        for path, name in rows:
            out.setdefault(path, []).append(name)
        return out

    def _keys_of(self, ids) -> set[str]:
        if not ids:
            return set()
        with self._lock:
            rows = self.con.execute("SELECT id, key FROM media").fetchall()
        return {r["key"] for r in rows if r["id"] in ids}

    # playlists

    def playlists(self) -> list[PlaylistInfo]:
        with self._lock:
            rows = self.con.execute(
                "SELECT p.id, p.name, p.kind, p.rule, count(i.id) AS n FROM playlist p "
                "LEFT JOIN playlist_item i ON i.playlist_id = p.id GROUP BY p.id "
                "ORDER BY p.sort_order, p.id").fetchall()
        out = [PlaylistInfo(r["id"], r["name"], r["kind"], r["rule"] or "", r["n"]) for r in rows]
        for p in out:
            if p.kind == SMART:
                try:
                    p.count = len(self.evaluate(p.rule))
                except RuleError:
                    p.count = 0
        return sorted(out, key=lambda p: natural_key(p.name))

    def playlist(self, playlist_id: int) -> PlaylistInfo | None:
        with self._lock:
            r = self.con.execute("SELECT id, name, kind, rule FROM playlist WHERE id = ?",
                                 (playlist_id,)).fetchone()
            if r is None:
                return None
            n = self.con.execute("SELECT count(*) FROM playlist_item WHERE playlist_id = ?",
                                 (playlist_id,)).fetchone()[0]
        info = PlaylistInfo(r["id"], r["name"], r["kind"], r["rule"] or "", n)
        if info.kind == SMART:
            try:
                info.count = len(self.evaluate(info.rule))
            except RuleError:
                info.count = 0
        return info

    def create_playlist(self, name: str, kind=MANUAL, rule="", paths=()) -> tuple[int, Change]:
        name = name.strip() or "Playlist"
        if kind == SMART:
            parse_rule(rule)  # raises RuleError for a rule that can't be read
        made = []

        def work():
            now = self.now()
            pid = self._insert("playlist", {"name": name, "kind": kind, "rule": rule,
                                            "sort_order": 0, "created": now, "modified": now})
            made.append(pid)
            self._append_items(pid, paths)
        change = self._run(f"New playlist {name}", work)
        return made[0], change

    def rename_playlist(self, playlist_id: int, name: str) -> Change:
        name = name.strip()
        if not name:
            raise ValueError("A playlist needs a name")
        return self._run(f"Rename playlist to {name}", lambda: self._update(
            "playlist", {"id": playlist_id}, {"name": name, "modified": self.now()}))

    def set_rule(self, playlist_id: int, rule: str) -> Change:
        parse_rule(rule)
        return self._run("Change smart playlist rule", lambda: self._update(
            "playlist", {"id": playlist_id}, {"rule": rule, "modified": self.now()}))

    def duplicate_playlist(self, playlist_id: int) -> tuple[int, Change]:
        info = self.playlist(playlist_id)
        name = f"{info.name} (copy)"
        paths = [i.path for i in self.items(playlist_id)] if info.kind == MANUAL else []
        return self.create_playlist(name, info.kind, info.rule, paths)

    def delete_playlist(self, playlist_id: int) -> Change:
        """Deletes the list, never the files."""
        def work():
            self._delete("playlist_item", "playlist_id = ?", (playlist_id,))
            self._delete("playlist", "id = ?", (playlist_id,))
        return self._run("Delete playlist", work)

    def _append_items(self, playlist_id: int, paths, allow_duplicates=False) -> int:
        last = self.con.execute("SELECT max(position) FROM playlist_item WHERE playlist_id = ?",
                                (playlist_id,)).fetchone()[0]
        position = -1 if last is None else last
        have = {r[0] for r in self.con.execute(
            "SELECT media_id FROM playlist_item WHERE playlist_id = ?", (playlist_id,))}
        added = 0
        for p in paths:
            mid = self.media_id(p)
            if mid in have and not allow_duplicates:
                continue
            position += 1
            have.add(mid)
            self._insert("playlist_item", {"playlist_id": playlist_id, "media_id": mid,
                                           "position": position})
            added += 1
        if added:
            self._update("playlist", {"id": playlist_id}, {"modified": self.now()})
        return added

    def add_to_playlist(self, playlist_id: int, paths, allow_duplicates=False) -> Change:
        paths = list(paths)
        info = self.playlist(playlist_id)
        return self._run(f"Add {len(paths)} to {info.name if info else 'playlist'}",
                         lambda: self._append_items(playlist_id, paths, allow_duplicates))

    def remove_items(self, playlist_id: int, item_ids) -> Change:
        ids = list(item_ids)

        def work():
            for iid in ids:
                self._delete("playlist_item", "id = ? AND playlist_id = ?", (iid, playlist_id))
            self._renumber(playlist_id)
        return self._run(f"Remove {len(ids)} from playlist", work)

    def move_items(self, playlist_id: int, item_ids, before: int | None) -> Change:
        """Drag-reorder: put ``item_ids`` (in their current order) before the
        item ``before`` (None: at the end)."""
        moving = set(item_ids)

        def work():
            order = [r["id"] for r in self.con.execute(
                "SELECT id FROM playlist_item WHERE playlist_id = ? ORDER BY position",
                (playlist_id,))]
            picked = [i for i in order if i in moving]
            rest = [i for i in order if i not in moving]
            at = rest.index(before) if before in rest else len(rest)
            for pos, iid in enumerate(rest[:at] + picked + rest[at:]):
                self._update("playlist_item", {"id": iid}, {"position": pos})
        return self._run("Reorder playlist", work)

    def _renumber(self, playlist_id: int):
        rows = self.con.execute("SELECT id FROM playlist_item WHERE playlist_id = ? "
                                "ORDER BY position", (playlist_id,)).fetchall()
        for pos, r in enumerate(rows):
            self._update("playlist_item", {"id": r["id"]}, {"position": pos})

    def items(self, playlist_id: int) -> list[Item]:
        """A playlist's files: in order for a manual one, by name for a smart one."""
        info = self.playlist(playlist_id)
        if info is None:
            return []
        if info.kind == SMART:
            try:
                ids = self.evaluate(info.rule)
            except RuleError:
                return []
            return self._items_of(ids)
        with self._lock:
            rows = self.con.execute(
                "SELECT i.id, i.position, m.id AS mid, m.path FROM playlist_item i "
                "JOIN media m ON m.id = i.media_id WHERE i.playlist_id = ? ORDER BY i.position",
                (playlist_id,)).fetchall()
        return [Item(r["path"], r["mid"], r["id"], r["position"]) for r in rows]

    def tag_items(self, tag_id: int) -> list[Item]:
        return self._items_of(self.media_with_tag(tag_id))

    def _items_of(self, ids) -> list[Item]:
        if not ids:
            return []
        with self._lock:
            rows = self.con.execute("SELECT id, path FROM media").fetchall()
        items = [Item(r["path"], r["id"]) for r in rows if r["id"] in ids]
        return sorted(items, key=lambda i: natural_key(os.path.basename(i.path)))

    def playlists_of(self, path: str) -> list[str]:
        """Names of the manual playlists ``path`` is in."""
        mid = self.media_id(path, create=False)
        if mid is None:
            return []
        with self._lock:
            rows = self.con.execute("SELECT DISTINCT p.name FROM playlist p JOIN playlist_item i "
                                    "ON i.playlist_id = p.id WHERE i.media_id = ?",
                                    (mid,)).fetchall()
        return sorted((r["name"] for r in rows), key=natural_key)

    def evaluate(self, rule: str) -> set[int]:
        """Media ids matching a smart rule."""
        tree = parse_rule(rule)
        with self._lock:
            tag_ids = {r["key"]: r["id"] for r in self.con.execute("SELECT id, key FROM tag")}
            members: dict[int, set[int]] = {}
            for r in self.con.execute("SELECT media_id, tag_id FROM media_tag"):
                members.setdefault(r["tag_id"], set()).add(r["media_id"])
            everything = {r[0] for r in self.con.execute("SELECT id FROM media")}

        def ev(node) -> set[int]:
            op = node[0]
            if op == "tag":
                return members.get(tag_ids.get(tag_key(node[1]), -1), set())
            if op == "not":
                return everything - ev(node[1])
            if op == "and":
                return ev(node[1]) & ev(node[2])
            return ev(node[1]) | ev(node[2])
        return ev(tree)

    # import and export

    def export_m3u(self, playlist_id: int, path: str):
        lines = ["#EXTM3U"] + [i.path for i in self.items(playlist_id)]
        Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")

    def export_json(self, playlist_id: int, path: str):
        info = self.playlist(playlist_id)
        items = self.items(playlist_id)
        tags = self.tags_for([i.path for i in items])
        data = {"format": "diva-playlist", "version": 1, "name": info.name, "kind": info.kind,
                "rule": info.rule,
                "items": [{"path": i.path, "tags": tags.get(path_key(i.path), [])}
                          for i in items]}
        Path(path).write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")

    def import_file(self, path: str) -> tuple[int, Change]:
        """A new playlist from an .m3u (paths) or the app's .json (paths and tags)."""
        p = Path(path)
        if p.suffix.lower() == ".json":
            data = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("items"), list):
                raise ValueError("Not a playlist exported by this app")
            items = [(str(i["path"]), [str(t) for t in i.get("tags", [])])
                     for i in data["items"] if isinstance(i, dict) and i.get("path")]
            name = str(data.get("name") or p.stem)
            kind = SMART if data.get("kind") == SMART else MANUAL
            rule = str(data.get("rule") or "")
        else:
            items = []
            for line in p.read_text(encoding="utf-8-sig", errors="replace").splitlines():
                line = line.strip()
                if line and not line.startswith("#"):
                    full = line if os.path.isabs(line) else str(p.parent / line)
                    items.append((os.path.normpath(full), []))
            name, kind, rule = p.stem, MANUAL, ""
        if kind == SMART:
            parse_rule(rule)
        made = []

        def work():
            now = self.now()
            pid = self._insert("playlist", {"name": name, "kind": kind, "rule": rule,
                                            "sort_order": 0, "created": now, "modified": now})
            made.append(pid)
            if kind == MANUAL:
                self._append_items(pid, [path for path, _ in items])
            for item_path, names in items:
                if names:
                    mid = self.media_id(item_path)
                    for name_ in names:
                        tid = self._ensure_tag(name_)
                        if not self.con.execute("SELECT 1 FROM media_tag WHERE media_id = ? "
                                                "AND tag_id = ?", (mid, tid)).fetchone():
                            self._insert("media_tag", {"media_id": mid, "tag_id": tid})
        change = self._run(f"Import playlist {name}", work)
        return made[0], change


def _like_prefix(prefix: str) -> str:
    return prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def is_media(path: str) -> bool:
    return media_kind(path) is not None


def default_path() -> Path:
    """Next to settings.json (``DIVA_CONFIG_DIR`` moves both)."""
    from . import settings_file
    return settings_file.config_dir() / FILE_NAME
