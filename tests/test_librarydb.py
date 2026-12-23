"""Tags and playlists database (R22), no Qt."""

import json
import os
import time

import pytest

from mosaicplayer.librarydb import (MANUAL, SMART, LibraryDB, RuleError, parse_rule,
                                    path_key)


@pytest.fixture
def files(tmp_path):
    folder = tmp_path / "talks"
    folder.mkdir()
    out = []
    for i in range(10):
        p = folder / f"talk{i}.mp4"
        p.write_bytes(os.urandom(2000 + i))
        out.append(str(p))
    return out


@pytest.fixture
def db(tmp_path):
    d = LibraryDB(tmp_path / "cfg" / "library.db")
    yield d
    d.close()


def names(items):
    return [os.path.basename(i.path) for i in items]


def test_tags_playlists_and_a_smart_rule(db, files):
    f = files[0]
    db.edit_tags([f], add=["keynote", "2025"])
    assert db.tags_of(f) == ["2025", "keynote"]
    a, _ = db.create_playlist("A", paths=[f, files[1]])
    b, _ = db.create_playlist("B", paths=[files[2], f])
    smart, _ = db.create_playlist("Best", SMART, "keynote AND 2025")
    assert names(db.items(a)) == ["talk0.mp4", "talk1.mp4"]
    assert names(db.items(b)) == ["talk2.mp4", "talk0.mp4"]
    assert names(db.items(smart)) == ["talk0.mp4"]
    first = db.items(a)[0]
    db.remove_items(a, [first.item_id])
    assert names(db.items(a)) == ["talk1.mp4"]
    assert "talk0.mp4" in names(db.items(b)) and db.tags_of(f) == ["2025", "keynote"]
    assert db.playlists_of(f) == ["B"]
    # the smart playlist follows tags at once
    db.edit_tags([files[3]], add=["Keynote", "2025"])  # any case: the same tag
    assert names(db.items(smart)) == ["talk0.mp4", "talk3.mp4"]
    db.edit_tags([f], remove=["2025"])
    assert names(db.items(smart)) == ["talk3.mp4"]
    assert [t.name for t in db.tags()] == ["2025", "keynote"]


def test_rules():
    assert parse_rule("a b") == ("and", ("tag", "a"), ("tag", "b"))
    assert parse_rule("best-of NOT draft") == ("and", ("tag", "best-of"),
                                               ("not", ("tag", "draft")))
    assert parse_rule('keynote or "Q&A panel"') == ("or", ("tag", "keynote"),
                                                    ("tag", "Q&A panel"))
    assert parse_rule("(a OR b) and not c")[0] == "and"
    for bad in ("", "(a", "a OR", "a )"):
        with pytest.raises(RuleError):
            parse_rule(bad)


def test_rule_results(db, files):
    db.edit_tags(files[:4], add=["keynote"])
    db.edit_tags(files[2:6], add=["panel"])
    db.edit_tags([files[3]], add=["draft"])
    ev = lambda rule: sorted(os.path.basename(db.path_of(m)) for m in db.evaluate(rule))  # noqa
    assert ev("keynote AND panel") == ["talk2.mp4", "talk3.mp4"]
    assert ev("keynote OR panel") == [f"talk{i}.mp4" for i in range(6)]
    assert ev("panel NOT draft") == ["talk2.mp4", "talk4.mp4", "talk5.mp4"]
    assert ev("NOT keynote") == ["talk4.mp4", "talk5.mp4"]  # among files the library knows
    assert ev("nosuchtag") == []


def test_order_persists_and_reorders(tmp_path, files):
    path = tmp_path / "library.db"
    db = LibraryDB(path)
    pid, _ = db.create_playlist("Ten", paths=files)
    items = db.items(pid)
    db.move_items(pid, [items[7].item_id, items[8].item_id], before=items[1].item_id)
    order = names(db.items(pid))
    assert order[:4] == ["talk0.mp4", "talk7.mp4", "talk8.mp4", "talk1.mp4"]
    db.close()
    again = LibraryDB(path)  # a restart
    assert names(again.items(pid)) == order
    assert again.add_to_playlist(pid, [files[0]]).ops == []  # no duplicates by default
    again.close()


def test_one_undo_for_fifty_files(db, tmp_path):
    many = []
    for i in range(50):
        p = tmp_path / f"m{i}.jpg"
        p.write_bytes(b"x" * (i + 1))
        many.append(str(p))
    change = db.edit_tags(many, add=["sorted", "batch"])
    assert change.label == "Tag 50 files"
    assert all(db.tags_of(p) == ["batch", "sorted"] for p in many)
    db.undo(change)
    assert all(db.tags_of(p) == [] for p in many)
    db.redo(change)
    assert all(db.tags_of(p) == ["batch", "sorted"] for p in many)


def test_manage_tags_and_playlists_undo(db, files):
    db.edit_tags(files[:3], add=["kenote"])
    db.edit_tags(files[2:4], add=["keynote"])
    typo, real = db.tag_id("kenote"), db.tag_id("keynote")
    merge = db.rename_tag(typo, "Keynote")  # renaming onto another tag merges them
    assert db.tag_id("kenote") is None
    assert len(db.media_with_tag(real)) == 4
    db.undo(merge)
    assert len(db.media_with_tag(typo)) == 3 and len(db.media_with_tag(real)) == 2
    delete = db.delete_tag(real)
    assert db.tags_of(files[3]) == []
    db.undo(delete)
    assert db.tags_of(files[3]) == ["keynote"]
    pid, _ = db.create_playlist("Keep", paths=files[:5])
    gone = db.delete_playlist(pid)
    assert db.playlist(pid) is None and all(os.path.exists(f) for f in files)
    db.undo(gone)
    assert names(db.items(pid)) == [f"talk{i}.mp4" for i in range(5)]
    copy, _ = db.duplicate_playlist(pid)
    assert db.playlist(copy).name == "Keep (copy)" and len(db.items(copy)) == 5
    db.undo(db.rename_playlist(pid, "Renamed"))
    assert db.playlist(pid).name == "Keep"


def test_moves_and_renames_outside(db, files, tmp_path):
    f = files[0]
    db.edit_tags([f], add=["keynote"])
    a, _ = db.create_playlist("A", paths=[f])
    b, _ = db.create_playlist("B", paths=[f])
    # moved by the app (Send to folder): follows, and back again on undo
    other = tmp_path / "sorted"
    other.mkdir()
    new = str(other / "talk0.mp4")
    os.replace(f, new)
    assert db.moved(f, new)
    assert db.items(a)[0].path == new and db.items(b)[0].path == new
    assert db.tags_of(new) == ["keynote"]
    os.replace(new, f)
    db.moved(new, f)
    assert db.items(a)[0].path == f
    # renamed in Explorer: found again by fingerprint when the folder is listed
    renamed = os.path.join(os.path.dirname(f), "renamed.mp4")
    os.replace(f, renamed)
    listed = [p for p in files if os.path.exists(p)] + [renamed]
    assert db.reconcile(os.path.dirname(f), listed) == 1
    assert db.items(a)[0].path == renamed and db.tags_of(renamed) == ["keynote"]
    # deleted in Explorer: still listed (shown as missing), never dropped
    os.remove(renamed)
    assert db.reconcile(os.path.dirname(f), [p for p in files if os.path.exists(p)]) == 0
    assert names(db.items(a)) == ["renamed.mp4"] and not os.path.exists(db.items(a)[0].path)
    # Locate…
    assert db.relocate(renamed, files[5])
    assert db.items(a)[0].path == files[5]


def test_export_import(db, files, tmp_path):
    db.edit_tags(files[:2], add=["keynote"])
    db.edit_tags([files[1]], add=["2025"])
    pid, _ = db.create_playlist("Mine", paths=[files[3], files[1], files[0]])
    m3u, js = tmp_path / "mine.m3u", tmp_path / "mine.json"
    db.export_m3u(pid, m3u)
    db.export_json(pid, js)
    order = names(db.items(pid))
    db.delete_playlist(pid)
    db.edit_tags(files[:2], remove=["keynote", "2025"])
    back, _ = db.import_file(str(m3u))
    assert names(db.items(back)) == order and db.playlist(back).name == "mine"
    assert db.tags_of(files[1]) == []
    back, _ = db.import_file(str(js))
    assert names(db.items(back)) == order and db.playlist(back).name == "Mine"
    assert db.tags_of(files[1]) == ["2025", "keynote"] and db.tags_of(files[0]) == ["keynote"]
    data = json.loads(js.read_text(encoding="utf-8"))
    assert data["items"][1]["tags"] == ["2025", "keynote"]
    bad = tmp_path / "bad.json"
    bad.write_text("{}")
    with pytest.raises(ValueError):
        db.import_file(str(bad))


def test_a_damaged_file_is_set_aside(tmp_path):
    path = tmp_path / "library.db"
    path.write_bytes(b"this is not a database" * 100)
    db = LibraryDB(path)
    assert db.recovered_from and os.path.exists(db.recovered_from)
    assert open(db.recovered_from, "rb").read().startswith(b"this is not")
    pid, _ = db.create_playlist("Works")
    assert db.playlist(pid).name == "Works"
    db.close()


def test_large_library_is_quick(tmp_path):
    """20,000 files, 200 tags, 100 playlists: a tag or playlist view's query."""
    db = LibraryDB(tmp_path / "library.db")
    con = db.con
    con.executemany("INSERT INTO media (id, path, key, size, mtime) VALUES (?, ?, ?, 1, 0)",
                    [(i, f"D:\\lib\\f{i}.mp4", path_key(f"D:\\lib\\f{i}.mp4"))
                     for i in range(1, 20001)])
    con.executemany("INSERT INTO tag (id, name, key, color) VALUES (?, ?, ?, NULL)",
                    [(t, f"tag{t}", f"tag{t}") for t in range(1, 201)])
    con.executemany("INSERT OR IGNORE INTO media_tag VALUES (?, ?)",
                    [(m, t) for m in range(1, 20001) for t in (m % 200 + 1, (m * 7) % 200 + 1)])
    con.executemany("INSERT INTO playlist (id, name, kind, rule, sort_order) VALUES "
                    "(?, ?, 'manual', '', 0)", [(p, f"list{p}") for p in range(1, 101)])
    con.executemany("INSERT INTO playlist_item (playlist_id, media_id, position) VALUES (?, ?, ?)",
                    [(p, m, k) for p in range(1, 101)
                     for k, m in enumerate(range(p * 37 % 20000 + 1, p * 37 % 20000 + 501))
                     if m <= 20000])
    con.commit()
    start = time.perf_counter()
    db.playlists()
    lists = time.perf_counter() - start
    start = time.perf_counter()
    db.items(50)
    playlist = time.perf_counter() - start
    start = time.perf_counter()
    db.tag_items(7)
    tag = time.perf_counter() - start
    print(f"\nplaylists list {lists*1000:.0f} ms, playlist {playlist*1000:.0f} ms, "
          f"tag {tag*1000:.0f} ms")
    assert max(lists, playlist, tag) < 0.3
    db.close()


def test_kinds_are_manual_or_smart(db):
    pid, _ = db.create_playlist("x")
    assert db.playlist(pid).kind == MANUAL
    with pytest.raises(RuleError):
        db.create_playlist("bad", SMART, "a AND")


def test_each_files_flip_and_bookmarks_follow_it(db, files, tmp_path):
    f = files[0]
    assert db.media_info(f) == (None, [])  # never set: the tile keeps its own
    db.set_flip(f, True)
    db.set_bookmarks(f, [12.5, 3.25])
    assert db.media_info(f) == (True, [3.25, 12.5])
    assert db.media_info(files[1]) == (None, [])
    other = tmp_path / "sorted"
    other.mkdir()
    new = str(other / "talk0.mp4")
    os.replace(f, new)
    assert db.moved(f, new)  # moved by the app
    assert db.media_info(new) == (True, [3.25, 12.5])
    db.set_flip(new, False)
    db.set_bookmarks(new, [])
    assert db.media_info(new) == (False, [])


def test_a_version_1_file_gets_flip_and_bookmarks(tmp_path, files):
    import sqlite3
    path = tmp_path / "library.db"
    con = sqlite3.connect(str(path))
    con.executescript("CREATE TABLE media (id INTEGER PRIMARY KEY, path TEXT NOT NULL, "
                      "key TEXT NOT NULL UNIQUE, size INTEGER, mtime REAL, fingerprint TEXT, "
                      "last_seen REAL); PRAGMA user_version = 1;")
    con.execute("INSERT INTO media (path, key) VALUES (?, ?)", (files[0], path_key(files[0])))
    con.commit()
    con.close()
    d = LibraryDB(path)
    try:
        assert d.media_info(files[0]) == (None, [])
        d.set_bookmarks(files[0], [7])
        assert d.media_info(files[0]) == (None, [7.0])
        assert (tmp_path / "library.v1.bak").exists()  # the old file is kept
    finally:
        d.close()


def test_each_files_rotation_follows_it_and_its_copies(db, files, tmp_path):
    f = files[0]
    assert db.rotation(f) is None  # never set: the tile keeps its own
    db.set_rotation(f, 450)
    assert db.rotation(f) == 90 and db.rotation(files[1]) is None
    other = tmp_path / "turned"
    other.mkdir()
    new = str(other / "talk0.mp4")
    os.replace(f, new)
    assert db.moved(f, new)
    assert db.rotation(new) == 90
    copy = str(tmp_path / "copy.mp4")
    assert db.copied(new, copy)  # a turn alone is worth carrying over
    assert db.rotation(copy) == 90 and db.media_info(copy) == (None, [])
    db.set_rotation(new, 0)
    assert db.rotation(new) == 0 and db.rotation(copy) == 90


def test_a_version_2_file_gets_rotation(tmp_path, files):
    import sqlite3
    path = tmp_path / "library.db"
    con = sqlite3.connect(str(path))
    con.executescript("CREATE TABLE media (id INTEGER PRIMARY KEY, path TEXT NOT NULL, "
                      "key TEXT NOT NULL UNIQUE, size INTEGER, mtime REAL, fingerprint TEXT, "
                      "last_seen REAL, flip INTEGER, bookmarks TEXT); PRAGMA user_version = 2;")
    con.execute("INSERT INTO media (path, key, flip) VALUES (?, ?, 1)",
                (files[0], path_key(files[0])))
    con.commit()
    con.close()
    d = LibraryDB(path)
    try:
        assert d.rotation(files[0]) is None and d.media_info(files[0]) == (True, [])
        d.set_rotation(files[0], 270)
        assert d.rotation(files[0]) == 270
        assert (tmp_path / "library.v2.bak").exists()  # the old file is kept
    finally:
        d.close()


def test_favorite_is_built_in_and_first(db, files):
    db.edit_tags([files[0]], add=["aardvark", "zebra"])
    fav = db.favorite_id()
    assert db.favorite_id() == fav  # made once
    assert [t.name for t in db.tags()] == ["Favorite", "aardvark", "zebra"]
    change = db.edit_tags([files[1]], add=["favorite"])  # any spelling: the same tag
    assert db.tags_of(files[1]) == ["Favorite"]
    db.undo(change)
    assert db.tags_of(files[1]) == [] and db.tag_id("Favorite") == fav  # the tag stays


def test_a_copy_gets_the_flip_and_bookmarks(db, files, tmp_path):
    copy = str(tmp_path / "copy.mp4")
    assert not db.copied(files[0], copy)  # nothing to carry over
    assert db.media_info(copy) == (None, [])
    db.set_bookmarks(files[0], [4.0, 2.0])
    assert db.copied(files[0], copy)
    assert db.media_info(copy) == (None, [2.0, 4.0])  # flip never set: still not set
    db.set_bookmarks(copy, [9.0])
    assert db.media_info(files[0]) == (None, [2.0, 4.0])  # each its own from then on


def test_tags_follow_the_files_of_a_moved_folder(db, tmp_path):
    folder = tmp_path / "talks" / "set"
    (folder / "sub").mkdir(parents=True)
    a, b = folder / "a.mp4", folder / "sub" / "b.mp4"
    outside = tmp_path / "talks" / "settled.mp4"  # (same start of name, not in the folder)
    for f in (a, b, outside):
        f.write_bytes(os.urandom(100))
    db.edit_tags([str(a), str(b), str(outside)], add=["keynote"])
    new = tmp_path / "keep" / "set"
    assert db.moved_folder(str(folder), str(new))
    assert db.tags_of(str(new / "a.mp4")) == ["keynote"]
    assert db.tags_of(str(new / "sub" / "b.mp4")) == ["keynote"]
    assert db.tags_of(str(outside)) == ["keynote"]
    assert sorted(os.path.basename(p) for p in db.all_tagged()) == ["a.mp4", "b.mp4",
                                                                    "settled.mp4"]
    assert not db.moved_folder(str(folder), str(new))  # nothing left at the old place


def test_new_tags_take_a_color_no_tag_has_and_never_repeat_one():
    from mosaicplayer.librarydb import TAG_COLORS
    db = LibraryDB(None)
    for i in range(len(TAG_COLORS)):
        db.edit_tags([f"C:/v/{i}.mp4"], add=[f"tag {i}"])
    colors = [t.color for t in db.tags()]
    assert len(TAG_COLORS) >= 24 and len(set(colors)) == len(colors) == len(TAG_COLORS)
    assert not {"#f44336", "#ff9800", "#ffeb3b"} & set(TAG_COLORS)  # (no red, orange, yellow)
    # A deleted tag's color is the next one's
    gone = next(t for t in db.tags() if t.name == "tag 5")
    db.delete_tag(gone.id)
    db.edit_tags(["C:/v/new.mp4"], add=["fresh"])
    assert next(t.color for t in db.tags() if t.name == "fresh") == gone.color
    # All 24 used: more colors, still none repeated, none red, orange or yellow
    import colorsys
    for i in range(60):
        db.edit_tags([f"C:/v/more {i}.mp4"], add=[f"more {i}"])
    colors = [t.color for t in db.tags()]
    assert len(colors) == len(TAG_COLORS) + 60 and len(set(colors)) == len(colors)
    for c in [t.color for t in db.tags() if t.name.startswith("more ")]:  # (the made ones)
        h, _l, _s = colorsys.rgb_to_hls(*(int(c[i:i + 2], 16) / 255 for i in (1, 3, 5)))
        assert not (h * 360 < 70 or h * 360 > 345), c


def test_tags_that_share_a_color_get_their_own_once(tmp_path):
    """A library from before: tags took colors in turn from 10, so they repeat."""
    import sqlite3
    from mosaicplayer import librarydb
    path = tmp_path / "library.db"
    db = LibraryDB(path)
    for i in range(14):
        db.edit_tags([f"C:/v/{i}.mp4"], add=[f"tag {i}"])
    db.close()
    con = sqlite3.connect(path)
    old = librarydb.TAG_COLORS[:10]
    for tag_id, in con.execute("SELECT id FROM tag ORDER BY id").fetchall():
        con.execute("UPDATE tag SET color = ? WHERE id = ?", (old[(tag_id - 1) % 10], tag_id))
    con.execute("UPDATE tag SET color = NULL WHERE name = 'tag 13'")
    con.execute("PRAGMA user_version = 3")
    con.commit()
    before = dict(con.execute("SELECT name, color FROM tag").fetchall())
    con.close()
    db = LibraryDB(path)
    after = {t.name: t.color for t in db.tags()}
    colored = [c for c in after.values() if c]
    assert len(set(colored)) == len(colored)  # none shared now
    assert after["tag 13"] is None  # no color stays so
    kept = [n for n in before if before[n] and after[n] == before[n]]
    assert len(kept) >= 10  # the first with each color kept it
    assert (tmp_path / "library.v3.bak").exists()


def test_a_folder_can_be_tagged_and_its_tags_follow_it(tmp_path):
    db = LibraryDB(None)
    folder = tmp_path / "Talks"
    folder.mkdir()
    (folder / "a.mp4").write_bytes(b"a")
    change = db.edit_tags([str(folder)], add=["keynote"])
    assert change.label == "Tag 1 folder"
    assert db.tags_of(str(folder)) == ["keynote"]
    assert [i.path for i in db.tag_items(db.tag_id("keynote"))] == [str(folder)]
    db.edit_tags([str(folder / "a.mp4")], add=["clip"])
    new = tmp_path / "Best talks"
    db.moved_folder(str(folder), str(new))  # (renamed by the app)
    assert db.tags_of(str(new)) == ["keynote"] and db.tags_of(str(folder)) == []
    assert db.tags_of(str(new / "a.mp4")) == ["clip"]
