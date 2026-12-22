"""Ctrl+K search ranking (no window)."""

from mosaicplayer.quickopen import (COMMAND, FILE, FOLDER, PLAYLIST, TAG, Entry, file_entry,
                                    fold, parse, rank)


def _titles(results):
    return [e.title for e in results]


def _entries():
    return [
        file_entry(r"D:\talks\2025\Keynote_Opening.mp4", ["keynote", "2025"]),
        file_entry(r"D:\talks\2024\keynote closing.mp4", ["keynote"]),
        file_entry(r"D:\talks\misc\Panel Q&A.mp4", ["panel"]),
        file_entry(r"D:\photos\Café crowd.jpg"),
        file_entry(r"D:\gifs\reaction.gif", ["funny"]),
        Entry(TAG, "keynote", "2 files", (1, "#4c8dff"), icon="tag").prepare(),
        Entry(TAG, "funny", "1 file", (2, "#ff453a"), icon="tag").prepare(),
        Entry(PLAYLIST, "Best keynotes", "3 files", 7, icon="playlist").prepare(),
        Entry(FOLDER, "2025", r"D:\talks\2025", r"D:\talks\2025", icon="folder").prepare(),
        Entry(COMMAND, "Clear all…", "", None, icon="command", hint="Ctrl+Shift+Del").prepare(),
    ]


def test_fold_ignores_case_accents_and_separators():
    assert fold("Café_Crowd-2.JPG") == "cafe crowd 2 jpg"


def test_parse_splits_words_and_tag_filters():
    assert parse("keynote #2025 tag:Fun  x") == (["keynote", "x"], ["2025", "fun"])


def test_empty_query_keeps_the_given_order():
    entries = _entries()
    assert rank(entries, "") == entries


def test_words_match_in_any_order_and_whole_words_rank_first():
    got = _titles(rank(_entries(), "keynote"))
    assert got[0] == "keynote"  # the tag itself: a whole-word name match, shortest
    assert {"Keynote_Opening.mp4", "keynote closing.mp4", "Best keynotes"} <= set(got)
    assert _titles(rank(_entries(), "opening keynote")) == ["Keynote_Opening.mp4"]


def test_prefix_fuzzy_and_accent_free_matching():
    assert "Keynote_Opening.mp4" in _titles(rank(_entries(), "keyn open"))
    assert _titles(rank(_entries(), "cafe"))[0] == "Café crowd.jpg"
    assert "reaction.gif" in _titles(rank(_entries(), "rctn"))  # letters in order
    assert rank(_entries(), "zzzz") == []


def test_files_match_by_tag_and_folder_name():
    got = _titles(rank(_entries(), "funny"))
    assert got[0] == "funny" and "reaction.gif" in got  # the tag, then the file that has it
    got = _titles(rank(_entries(), "2025 keynote"))
    assert got[0] == "Keynote_Opening.mp4"  # tag + folder name


def test_hash_filters_to_files_with_that_tag():
    got = rank(_entries(), "#key")
    assert {e.kind for e in got} <= {FILE, TAG}
    assert set(_titles(got)) == {"Keynote_Opening.mp4", "keynote closing.mp4", "keynote"}
    assert _titles(rank(_entries(), "#keynote closing")) == ["keynote closing.mp4"]
    assert rank(_entries(), "#nosuchtag") == []


def test_commands_are_found_by_name():
    got = rank(_entries(), "clear")
    assert got and got[0].kind == COMMAND and got[0].hint == "Ctrl+Shift+Del"


def test_file_icons_follow_the_kind():
    assert file_entry("a.mp4").icon == "film"
    assert file_entry("a.gif").icon == "gif"
    assert file_entry("a.png").icon == "image"


def test_large_index_is_quick():
    import time
    entries = [file_entry(rf"D:\lib\folder {i % 50}\talk number {i}.mp4") for i in range(50_000)]
    t = time.perf_counter()
    got = rank(entries, "talk 4999")
    elapsed = time.perf_counter() - t
    assert got[0].title == "talk number 4999.mp4"
    assert elapsed < 1.5, elapsed


def test_two_letters_are_not_a_fuzzy_match():
    entries = [Entry(COMMAND, "About Diva Video Player").prepare(),
               file_entry(r"D:\x\vp9.webm")]
    assert _titles(rank(entries, "vp")) == ["vp9.webm"]
    assert _titles(rank(entries, "dvp")) == ["About Diva Video Player"]  # 3 letters, close


def test_the_index_gives_each_file_its_thumbnail_key(tmp_path):
    import os
    from mosaicplayer.quickopen import FileIndex
    from mosaicplayer.thumbs import file_key
    clip = tmp_path / "a.mp4"
    clip.write_bytes(b"x" * 10)
    index = FileIndex()
    index._scan([str(tmp_path)])  # (what refresh runs on its thread)
    st = os.stat(clip)
    [(_, entry)] = index.entries
    assert entry.key == file_key(str(clip), st.st_mtime, st.st_size)
    assert file_entry(str(clip), ["x"], entry.key).key == entry.key


def test_each_file_is_indexed_once_when_folders_overlap(tmp_path):
    import os
    from mosaicplayer.quickopen import FileIndex, distinct_roots
    talks = tmp_path / "Talks"
    (talks / "Best").mkdir(parents=True)
    (talks / "a.mp4").write_bytes(b"x")
    (talks / "Best" / "b.mp4").write_bytes(b"x")
    inner, outer = str(talks / "Best"), str(talks)
    spelled = str(talks).upper() + os.sep  # the same folder, spelled another way
    # A favorite inside a library folder, given before or after it; the same
    # folder twice; a folder that isn't there.
    roots = [inner, outer, spelled, str(tmp_path / "gone")]
    assert distinct_roots(roots) == [outer, str(tmp_path / "gone")]
    assert distinct_roots([outer, inner]) == [outer]
    index = FileIndex()
    index._scan(roots)
    assert sorted(os.path.basename(p) for p in index.paths) == ["a.mp4", "b.mp4"]
    assert len(index.entries) == 2 and len(set(k for k, _ in index.entries)) == 2
    assert len(index.folders) == 2


def test_go_to_folder_lists_each_folder_once_destinations_first(tmp_path):
    import os
    from mosaicplayer.quickopen import FOLDER, folder_entries, rank
    talks = str(tmp_path / "Talks")
    best = os.path.join(talks, "Best Talks")
    keep = str(tmp_path / "Keep")
    entries = folder_entries([
        ("Destination", "move", [(keep, "Keepers"), ("", "no path")]),
        ("Favorite", "star", [best, keep.upper() + os.sep]),  # Keep again, spelled otherwise
        ("Recent", "folder", [talks]),
        ("Folder", "folder", [best, talks, os.path.join(talks, "best of")]),
    ])
    assert [(e.title, e.hint) for e in entries] == [
        ("Keepers", "Destination"), ("Best Talks", "Favorite"), ("Talks", "Recent"),
        ("best of", "Folder")]
    assert all(e.kind == FOLDER and e.payload == e.subtitle for e in entries)
    # Equal matches: the earlier group first ("best" is a whole word in both)
    assert [e.title for e in rank(entries, "best")] == ["Best Talks", "best of"]
    assert [e.title for e in rank(entries, "keep")] == ["Keepers"]  # by its label
    assert rank(entries, "talks best")[0].title == "Best Talks"
    # A folder is found by its parent's name as well
    assert "best of" in [e.title for e in rank(entries, "talks")]


def test_search_asks_for_every_results_thumbnail_top_first_and_drops_the_last_ones():
    from PySide6.QtCore import QObject, Signal
    from PySide6.QtWidgets import QApplication, QWidget
    from mosaicplayer.quickopen import QuickOpen
    app = QApplication.instance() or QApplication([])
    assert app is not None

    class Service(QObject):
        thumb_ready = Signal(str, object)

        def __init__(self):
            super().__init__()
            self.asked, self.dropped = [], set()

        def request_thumb(self, key, path, kind, urgent=True):
            self.asked.append(key)

        def drop(self, keys):
            self.dropped |= set(keys)

    files = [file_entry(rf"D:\talks\{name}.mp4", (), key=name)
             for name in ("alpha one", "alpha two", "beta")]
    service = Service()
    window = QWidget()
    overlay = QuickOpen(lambda: list(files), window, service=service)
    overlay.open("alpha")
    assert service.asked == ["alpha two", "alpha one"]  # the top result asked last: made first
    service.asked.clear()
    overlay._search("beta")
    assert service.asked == ["beta"]
    assert service.dropped == {"alpha one", "alpha two"}  # the last search's, unfinished
    service.thumb_ready.emit("beta", None)
    overlay.close_overlay()
    assert service.dropped == {"alpha one", "alpha two"}  # nothing left to drop
    window.deleteLater()

