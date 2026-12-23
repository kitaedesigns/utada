"""Main window: menus, shortcuts, drag and drop, open/save."""

from __future__ import annotations

import logging
import os
import random
import sys
import time
from dataclasses import fields
from pathlib import Path
from types import SimpleNamespace

import shiboken6
from PySide6.QtCore import QByteArray, QEvent, QPoint, QPointF, Qt, QTimer, QUrl
from PySide6.QtGui import (QAction, QActionGroup, QCursor, QDesktopServices, QGuiApplication,
                           QKeySequence)
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QDialog, QFileDialog, QInputDialog, QLabel, QLineEdit,
                               QMainWindow, QMenu, QMessageBox, QPushButton,
                               QVBoxLayout, QWidget)

from . import (APP_NAME, __version__, browse, destinations, details, dropwork, fileops, hoverbar, librarydb, sendto, settings_file,
               clips, losslesscut, notices, quickopen, radial, smooth, tagui, tasks, theme, trash, walls,
               winmode)
from .canvas import FREE_TILES, MAX_TILES, TILE_MIME, WALL_FULL_TEXT, Canvas
from .undo import Step, UndoStack
from .zoom import KEY_STEP as ZOOM_KEY_STEP
from .audio import MASTER_STEP
from .config import PLAYLIST_FIELDS, Config
from .footer import Footer
from .layout import BALANCE_MODES, LAYOUT_MODES
from .playlist import (GIF, IMAGE, MEDIA_EXTENSIONS, VIDEO, PLAYLIST_EXTENSIONS, Entry, Playlist, media_kind,
                       expand_inputs, is_media, local_path, natural_key, session_from_dict,
                       session_to_dict, write_gpls)
from .tile import Tile
from .settings_dialog import RELOAD_FIELDS, SettingsDialog
from .sidebar import FOLDER as LIBRARY_FOLDER, PLAYLIST as LIBRARY_PLAYLIST, TAG as LIBRARY_TAG, Sidebar, reveal_in_explorer
from .thumbs import ThumbCache, ThumbService, file_key
from .support import log_dir, process_usage, stats_text
from .options import END_ACTIONS, LOOP, NEXT, STOP
from .winmode import FULLSCREEN, MAXIMIZED, NORMAL

HELP = f"""<h3>{APP_NAME} keys</h3><table cellspacing=4>
<tr><td><b>Space</b></td><td>pause / play current tile</td><td><b>Click</b></td><td>pause one</td></tr>
<tr><td><b>M</b></td><td>mute / unmute current tile</td><td><b>Drag</b> a video</td><td>scrub (left = forward)</td></tr>
<tr><td><b>↑ ↓</b></td><td>volume of current tile</td><td><b>Shift+Space</b>, <b>Shift+M</b></td><td>pause, mute all</td></tr>
<tr><td><b>Ctrl+↑ ↓</b></td><td>master volume</td><td><b>Ctrl+M</b></td><td>master mute</td></tr>
<tr><td><b>Ctrl+Shift+M</b></td><td>hear only the current tile</td><td><b>Ctrl+F</b></td><td>search files, #tags, playlists, folders, commands</td></tr>
<tr><td><b>Ctrl+K</b></td><td>go to a folder by typing its name (destinations, favorites, recent folders)</td><td></td><td></td></tr>
<tr><td><b>Right-click</b>, <b>Shift+right-click</b></td><td>the ring (move, tags, rotate, flip, LosslessCut), the full menu</td><td><b>Ctrl+Shift+E</b></td><td>Mosaic Wall or Browse mode</td></tr>
<tr><td><b>Ctrl+B</b>, <b>Ctrl+I</b></td><td>library, details panel</td><td><b>Ctrl+E</b></td><td>show the current file in Explorer</td></tr>
<tr><td><b>PgDn</b>, <b>N</b></td><td>next file in the folder</td><td><b>PgUp</b>, <b>P</b></td><td>previous file in the folder</td></tr>
<tr><td><b>Wheel</b>, <b>Ctrl+wheel</b></td><td>zoom the video under the mouse, toward it</td><td><b>← →</b></td><td>seek current video; with bookmarks, jump between them (GIF, image: previous / next in folder)</td></tr>
<tr><td><b>B</b></td><td>bookmark this moment of the video (right-click its mark to delete)</td><td><b>Ctrl+← →</b></td><td>seek ±5 s, bookmarks or not</td></tr>
<tr><td><b>+ / −</b></td><td>zoom in / out</td><td><b>0</b>, <b>Z</b></td><td>reset zoom (fit); <b>1</b>: 100 %</td></tr>
<tr><td><b>Middle-drag</b>, <b>Shift+arrows</b></td><td>pan a zoomed tile</td><td><b>Shift+wheel</b></td><td>seek ±5 s</td></tr>
<tr><td><b>Double-click</b>, <b>Enter</b></td><td>focus one video</td><td><b>Esc</b></td><td>show all / leave fullscreen</td></tr>
<tr><td><b>Drag the handle</b>, <b>Alt+drag</b> a tile</td><td>swap it with another</td><td><b>Del</b>, <b>Backspace</b></td><td>close the current (or selected) tiles</td></tr>
<tr><td><b>Ctrl+Z</b>, <b>Ctrl+Shift+Z</b></td><td>undo, redo (closing tiles, moves, deletes)</td><td><b>Ctrl+Shift+Del</b></td><td>clear all (asks above 3)</td></tr>
<tr><td><b>Ctrl+click</b>, <b>Shift+click</b></td><td>select tiles</td><td><b>Ctrl+A</b>, <b>Esc</b></td><td>select all, clear selection</td></tr>
<tr><td><b>Ctrl+1</b>–<b>Ctrl+9</b></td><td>move the file to destination 1–9</td><td><b>Ctrl+Shift+1</b>–<b>9</b></td><td>copy it there</td></tr>
<tr><td><b>T</b></td><td>tags of the file (or the selected files)</td><td><b>Ctrl+P</b></td><td>add to a playlist</td></tr>
<tr><td><b>Alt+1</b>–<b>Alt+5</b></td><td>puzzle, rows, columns, grid, fixed grid</td><td><b>R</b></td><td>reshuffle puzzle</td></tr>
<tr><td><b>C</b></td><td>allow cropping on / off</td><td><b>[ ]</b></td><td>gap smaller / bigger</td></tr>
<tr><td><b>Shift+B</b></td><td>puzzle tile sizes: equal / balanced / fill</td><td><b>E</b></td><td>Enhance: sharper upscaling on the current tile</td></tr>
<tr><td><b>Alt++ / Alt+−</b>, <b>Alt+wheel</b></td><td>make current tile bigger / smaller</td><td><b>Alt+0</b></td><td>normal size</td></tr>
<tr><td><b>S</b></td><td>random positions for all</td><td><b>Ctrl+Shift+F</b></td><td>find similar videos (the same frames, any size)</td></tr>
<tr><td><b>Y</b></td><td>sync all to current video's time</td><td><b>Home</b></td><td>restart all</td></tr>
<tr><td><b>F</b>, <b>F11</b></td><td>full screen (F in Browse: find the file in the library)</td><td><b>F10</b></td><td>maximize / restore</td></tr>
<tr><td><b>Ctrl+T</b></td><td>always on top</td><td><b>F3</b>, <b>H</b></td><td>diagnostics (GPU, decoders, drops, switch times)</td></tr>
<tr><td><b>Ctrl+O</b></td><td>open videos</td><td><b>Ctrl+Shift+O</b></td><td>add folder (with subfolders)</td></tr>
<tr><td><b>Ctrl+L</b></td><td>open a wall layout</td><td><b>Ctrl+Shift+N</b></td><td>new folder in the library's folder</td></tr>
<tr><td><b>Ctrl+S</b></td><td>save the wall layout</td><td><b>Ctrl+Shift+S</b></td><td>save the wall layout as</td></tr>
<tr><td><b>Ctrl+N</b>, <b>Ctrl+W</b></td><td>new: clear all videos</td><td><b>Ctrl+Q</b></td><td>quit</td></tr>
<tr><td colspan=4><i>Current tile: the one under the mouse, else the focused one, else the last one under the mouse, else the only one.</i></td></tr>
<tr><td><b>Ctrl+,</b></td><td>settings</td><td><b>F1</b>, <b>?</b></td><td>this help</td></tr>
</table>"""

PLAYLIST_SETTINGS_KEY = "mosaicplayer"  # in the playlist's #P: line (GridPlayer ignores it)
PLAYLIST_FILTER = "Playlists (*.gpls *.m3u *.m3u8)"
FAVORITE_TAG = librarydb.FAVORITE  # the radial menu's Favorite is this tag
VIDEO_FILTER = ("Videos, GIFs, images and playlists ("
                + " ".join(f"*{x}" for x in sorted(MEDIA_EXTENSIONS | PLAYLIST_EXTENSIONS))
                + ");;All files (*)")
NOTICE_MS = 6000  # how long notices about skipped files stay up
CLIPS_AT_ONCE = 2  # clips cut at the same time (stream copy: the disk is the limit)
TOAST_MS = 2000  # a notice stays on screen this long at most (then it's in the bell's list)
TOAST_LEAVE_MS = 1000  # after the mouse leaves a notice it was holding
log = logging.getLogger(__name__)


class _Skipped:
    """What a load left out, grouped by reason, for one notice."""

    def __init__(self):
        self.groups: dict[str, list[str]] = {}

    def add(self, reason: str, name: str):
        self.groups.setdefault(reason, []).append(name)

    def __bool__(self):
        return bool(self.groups)

    def text(self) -> str:
        lines = []
        for reason, names in self.groups.items():
            shown = ", ".join(names[:3])
            if len(names) > 3:
                shown += f" and {len(names) - 3} more"
            lines.append(f"{reason}: {shown}")
        return "\n".join(lines)


def _path_key(path: str) -> str:
    """The same file however its path is spelled (case and separators on Windows)."""
    return os.path.normcase(os.path.abspath(path))


class MainWindow(QMainWindow):
    def __init__(self, config: Config):
        super().__init__()
        self.cfg = config
        self.setWindowTitle(APP_NAME)
        self.resize(1600, 900)
        self.setAcceptDrops(True)
        self._store = settings_file.section("window")  # geometry, full screen, last folder
        self._playlist_params: dict = {}
        self._playlist_path: str | None = None
        self._paused_by_minimize = False
        self._crop_when_on = config.max_crop or 0.15  # what C turns cropping back on to
        self._before_fullscreen = (None, NORMAL)  # geometry, mode: what full screen returns to
        self._forced_fullscreen = False  # full screen only because this start asked for it
        self._syncing_menus = False  # True while menus are updated from the settings
        self._drag_single_file = False  # what is being dragged over the window

        theme.apply()  # the one dark look (plan 2.14), before the widgets are made
        self.canvas = Canvas(config, self)
        self.footer = Footer(self.canvas.master, self)
        self.footer.fullscreen_clicked.connect(self.toggle_fullscreen)
        self.footer.library_clicked.connect(self.toggle_library)
        self.footer.details_clicked.connect(self.toggle_details)
        # The library (plan 2.7) left of the wall. Hidden, it takes no room at all:
        # the splitter gives its width back to the wall.
        service = ThumbService(ThumbCache(cap_mb=config.thumb_cache_mb), parent=self)
        self.sidebar = Sidebar(config, self, service=service)
        self.sidebar.setMinimumWidth(180)
        self.sidebar.add_requested.connect(self._add_from_preview)
        self.sidebar.similar_requested.connect(self.find_similar)
        self._similar = None  # the visual search's window, while open
        self._clip_jobs: set = set()  # clips being cut (I/O), kept alive until done
        self.sidebar.lucky_requested.connect(lambda paths, n: self.feeling_lucky(n, paths))
        self.sidebar.play_folder_requested.connect(self.play_queue)
        self.sidebar.remove_from_wall_requested.connect(self._remove_path_from_wall)
        self.sidebar.delete_requested.connect(self.delete_files)
        self.sidebar.rename_requested.connect(self.rename_file)
        self.sidebar.new_folder_requested.connect(self.new_folder)
        self.sidebar.recent_folders = lambda: destinations.recent_folders(self.recent_moves)
        self.sidebar.send_requested.connect(self.send_paths)
        self.sidebar.move_to_folder_requested.connect(self.move_into_folder)
        self.sidebar.manage_destinations_requested.connect(self.manage_destinations)
        self.sidebar.destination_toggled.connect(self.toggle_destination)
        self.sidebar.width_wanted.connect(self._library_width_wanted)
        self.body = details.PanelSplitter(Qt.Horizontal)
        self.body.setChildrenCollapsible(False)
        self.body.setHandleWidth(3)
        self.body.setStyleSheet(f"QSplitter::handle {{ background: {theme.BORDER}; }}")
        self.body.addWidget(self.sidebar)
        self.body.addWidget(self.canvas)
        # Browse mode (2.14): the library wide on the left, one file playing here.
        self.preview = browse.PreviewPane(config, self)
        self.preview.hide()
        self.preview.add_requested.connect(self._add_from_preview)
        self.preview.cut_requested.connect(self.open_in_losslesscut)
        self.preview.clip_requested.connect(
            lambda: self.preview.canvas.tiles and self.save_clip(self.preview.canvas.tiles[0]))
        self.preview.delete_requested.connect(self.delete_files)
        self.preview.canvas.message.connect(self.toast)
        self.preview.canvas.bookmarks_edited.connect(self._bookmarks_edited)
        self.preview.canvas.info_requested.connect(self.show_tile_card)
        self.body.addWidget(self.preview)
        # The Details panel (2.14) right of the wall: the current file, its
        # actions, Send to, hotkeys and the last moves.
        self.details_panel = details.DetailsPanel(config, service, self)
        dp = self.details_panel
        dp.add_requested.connect(self.load)
        dp.remove_requested.connect(self._remove_path_from_wall)
        dp.delete_requested.connect(self.delete_files)
        dp.reveal_requested.connect(reveal_in_explorer)
        dp.send_requested.connect(self.send_paths)
        dp.pin_requested.connect(self.pin_folder)
        dp.recent_requested.connect(self.show_recent_moves)
        dp.advance_changed.connect(self._set_advance_after_move)
        self.body.addWidget(dp)
        self.body.setStretchFactor(0, 0)
        self.body.setStretchFactor(1, 1)
        self.body.setStretchFactor(2, 1)
        self.body.setStretchFactor(3, 0)
        self.body.handle_reset.connect(self._reset_panel_width)
        dp.setVisible(config.details_open)
        # What the panel shows: ("tile", tile), ("library", item), ("path", path).
        self._details_from: tuple = (None, None)
        self._panels_hidden_fs = False  # both panels hidden for full screen
        self.canvas.hover_changed.connect(self._on_hover_changed)
        self.canvas.solo_changed.connect(self._on_solo_changed)
        self.canvas.tiles_changed.connect(self._refresh_details)
        # Resolution, codecs and the decode path arrive after a file opens.
        self._details_timer = QTimer(self, interval=1000)
        self._details_timer.timeout.connect(self._refresh_details)
        self._details_timer.start()
        # Performance readout at the footer's right (Playback, with tiles).
        self._usage_mark = None  # (time, CPU seconds) at the last update
        self._stats_timer = QTimer(self, interval=1000)
        self._stats_timer.timeout.connect(self._update_stats)
        self._stats_timer.start()
        # The chevron tabs on the wall's inner edges.
        self.library_tab = details.EdgeTab("left", self.canvas)
        self.library_tab.clicked.connect(self.toggle_library)
        self.details_tab = details.EdgeTab("right", self.canvas)
        self.details_tab.clicked.connect(self.toggle_details)
        self.canvas.installEventFilter(self)
        self.preview.installEventFilter(self)  # the footer's centre follows it
        # The wheel over Browse's preview scrubs the video (never another file).
        self.preview.canvas.wheel_seeks = True
        self.preview.canvas.click_still = self._step_file  # click a GIF or image: next
        self.app_mode = browse.PLAYBACK
        self._browse_paused: list[Tile] = []  # wall tiles paused for Browse mode
        self._auto_enhanced: Tile | None = None  # enhanced because it was focused
        self.sidebar.current_changed.connect(self._browse_current)
        self.sidebar.current_changed.connect(self._on_library_current)
        self.body.splitterMoved.connect(self._library_resized)
        self.sidebar.setVisible(config.library_open)
        self.body.setSizes([(config.library_width or 5_000) if config.library_open else 0,
                            10_000, 0, config.details_width if config.details_open else 0])
        central = QWidget(self)
        column = QVBoxLayout(central)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(self.body, 1)
        column.addWidget(self.footer)
        self.setCentralWidget(central)
        self.footer.set_library_open(config.library_open)
        self.footer.set_details_open(config.details_open)
        # The master level is saved shortly after it stops changing (a slider drag
        # would otherwise write the settings file many times a second).
        self._save_audio = QTimer(self, singleShot=True, interval=500)
        self._save_audio.timeout.connect(self.cfg.save)
        self.canvas.master.changed.connect(self._master_changed)
        self.canvas.tiles_changed.connect(self._update_title)
        self.canvas.tiles_changed.connect(
            lambda: self.sidebar.set_open_paths([t.entry.path for t in self.canvas.tiles]))
        self.canvas.message.connect(self.toast)
        self.canvas.bookmarks_edited.connect(self._bookmarks_edited)
        self.canvas.info_requested.connect(self.show_tile_card)
        # Plan 2.10: closing tiles (X, Del, Clear all) can be undone; one history
        # for every undoable action (2.11's moves join it).
        self.history = UndoStack()
        self.canvas.remove_handler = self.remove_tiles
        self._ask_before_disk_delete = True  # "Don't ask again this session"
        # Plan 2.11: destination folders, the recent moves, the running file job.
        self.destinations = destinations.load()
        self.dest_status = destinations.StatusCache()
        for dest in self.destinations[:3]:
            self.dest_status.problem(dest)  # checked now, in the background
        self.recent_moves = destinations.load_recent()
        self._send_queue: list[tuple] = []  # moves asked for while one was running
        self._send_starting = False  # a move is letting go of its files, about to run
        self._preview_let_go: str | None = None  # the file Browse's preview gave up for a move
        self._job: sendto.Worker | None = None
        self.canvas.send_handler = lambda tiles, i, copy: self.send_paths(
            [t.entry.path for t in tiles], i, copy)
        self.canvas.move_menu_handler = self._move_menu_at
        self.footer.clear_clicked.connect(self.clear_all)
        # R22: tags and playlists, in library.db next to settings.json; their
        # changes are steps in the same undo history.
        self.library_db = librarydb.LibraryDB(librarydb.default_path())
        self.canvas.store = self.preview.canvas.store = self.library_db  # flip, bookmarks
        self.preview.info_changed.connect(lambda: (self.footer._place_context(),
                                                   self.footer.update()))
        self.tagging = tagui.Tagging(self.library_db, self.history, self, toast=self.toast)
        # The footer's Tags button: the current file's tags, and their checklist.
        self.tagging.changed.connect(self._sync_tag_button)
        self.footer.tags_clicked.connect(self.show_tag_picker)
        self.canvas.tiles_changed.connect(self._sync_tag_button)
        self._tag_picker = None
        self.tagging.show_picker = self.show_tag_picker  # T and Tags…: the quick picker
        self.tagging.play_requested.connect(self.play_queue)
        self.tagging.open_requested.connect(self.load)
        self.sidebar.set_tagging(self.tagging)
        if self.library_db.recovered_from:
            QTimer.singleShot(500, lambda: self.toast(
                "The tags and playlists file was damaged, so a new one was started. "
                f"The old one was kept as {self.library_db.recovered_from}.", 15000))
        self.footer.mode_clicked.connect(self.cycle_all_end_action)
        self.footer.layout_clicked.connect(self.show_layout_menu)
        self._sync_layout_button()
        # Smooth motion (RIFE): on again at start if it was, and still installed.
        self._smooth_vf: str | None = None
        self.footer.smooth_clicked.connect(self.toggle_smooth)
        for canvas in (self.canvas, self.preview.canvas):
            canvas.tiles_changed.connect(self._sync_smooth)
            canvas.solo_changed.connect(self._sync_smooth)
        if self.cfg.smooth_motion:
            self._smooth_on(quiet=True)
        self.footer.play_clicked.connect(self.toggle_play_all)
        # Ctrl+F: search files, tags, playlists, folders and commands.
        self.file_index = quickopen.FileIndex(self)
        self.quick_open = quickopen.QuickOpen(self._quick_entries, self,
                                              service=self.sidebar.service)
        self.quick_open.activated.connect(self._quick_activated)
        # Ctrl+K: go to a folder (destinations, favorites, recent folders...).
        self.go_to_folder = quickopen.QuickOpen(
            self._go_to_entries, self,
            placeholder="Go to folder: destinations, favorites, recent folders…",
            hints=quickopen.GO_TO_HINTS)
        self.go_to_folder.activated.connect(lambda entry, _alt: self._go_to(entry.payload))
        # Right-click: a ring of the main actions (moving, tags, turning the picture).
        self.radial = radial.RadialMenu(self)
        self.sidebar.ring_handler = self.file_ring
        # The library's right-click menu (a plain menu, not the ring).
        for pane in (self.sidebar, self.sidebar.pane):
            if pane is not None:
                pane.favorite_check = self.is_favorite
        self.sidebar.favorite_requested.connect(self.set_favorite)
        self.sidebar.cut_requested.connect(self.open_in_losslesscut)
        self.sidebar.other_folder_requested.connect(self.send_to_folder)
        # Saved walls (the library's section): the wall kept by name, layout and all.
        self.sidebar.wall_action.connect(self.wall_action)
        self._sync_walls()
        self.file_index.updated.connect(self.quick_open.refresh_entries)
        # Visual search: the library's videos are fingerprinted in the background
        # while nothing plays (similar.Prefingerprinter), from the file index,
        # which is also listed once a little after start.
        from .similar import Prefingerprinter
        self.prefingerprint = Prefingerprinter(self.sidebar.service.cache)
        self.file_index.updated.connect(lambda: self.prefingerprint.set_paths(self.file_index.paths))
        self._idle_check = QTimer(self, interval=BACKGROUND_CHECK_MS)
        self._idle_check.timeout.connect(
            lambda: self.prefingerprint.set_paused(self._busy_for_background()))
        self._idle_check.start()
        QTimer.singleShot(INDEX_AFTER_START_MS, self, self._refresh_file_index)
        self.file_index.updated.connect(self.go_to_folder.refresh_entries)
        # The footer's play/pause shows whether anything plays; tiles pause and
        # play from many places (keys, bars, ends of clips), so it looks often.
        self._play_state = QTimer(self, interval=250)
        self._play_state.timeout.connect(self._sync_play_button)
        self._play_state.start()
        self.canvas.tiles_changed.connect(
            lambda: self.footer.set_has_tiles(bool(self.canvas.tiles)))
        # The wall is saved a moment after it changes as well as on closing, so
        # a crash or power cut loses little (plan 2.8).
        self._save_session_timer = QTimer(self, singleShot=True, interval=2000)
        self._save_session_timer.timeout.connect(self.save_session)
        self._session_ready = False  # nothing is saved before the last one is restored
        self.canvas.tiles_changed.connect(self._session_changed)

        self._toast = QLabel(self)
        self._toast.setTextFormat(Qt.PlainText)  # file names may contain "<", "&", …
        self._toast.setStyleSheet(
            f"background: {theme.RAISED}; color: {theme.TEXT}; padding: 10px 16px;"
            f" border: 1px solid {theme.BORDER}; border-radius: 10px;")
        self._toast.hide()
        # An action next to the notice ("Undo"), shown only with notices that have one.
        self._toast_action = QPushButton(self)
        self._toast_action.setCursor(Qt.PointingHandCursor)
        self._toast_action.setStyleSheet(
            "QPushButton { background: rgba(76,141,255,230); color: white; border: none;"
            " padding: 9px 14px; border-radius: 8px; font-weight: 600; }"
            "QPushButton:hover { background: rgb(100,160,255); }")
        self._toast_action.hide()
        self._toast_action_slot = None
        self._toast_action.clicked.connect(self._run_toast_action)
        self._toast_timer = QTimer(self, singleShot=True)
        self._toast_timer.timeout.connect(self._hide_toast)
        self._toast.installEventFilter(self)  # (the mouse on a notice holds it)
        # ✕ on the notice: off the screen (it stays in the bell's list).
        self._toast_close = QPushButton(self)
        self._toast_close.setIcon(theme.icon("x", theme.MUTED))
        self._toast_close.setToolTip("Close (it stays in Notifications, in the footer)")
        self._toast_close.setCursor(Qt.PointingHandCursor)
        self._toast_close.setStyleSheet(
            f"QPushButton {{ background: {theme.RAISED}; border: 1px solid {theme.BORDER};"
            " border-radius: 8px; padding: 6px; }"
            f"QPushButton:hover {{ background: {theme.FIELD_HOVER}; }}")
        self._toast_close.clicked.connect(self._hide_toast)
        self._toast_close.hide()
        for w in (self._toast_action, self._toast_close):
            w.installEventFilter(self)
        # Every notice also goes in the footer bell's list, until you close it there.
        self.notices: list[notices.Notice] = []
        self.footer.notices_clicked.connect(self.show_notices)
        # File tasks (copying, moving): a card at the bottom right while one runs;
        # minimized, the footer's Tasks button lists them.
        self.tasks: list[tasks.Task] = []
        self._tasks_minimized = False
        self._card_task = None  # the task the card shows (several can run at once)
        self._clip_queue: list = []  # clips waiting their turn (CLIPS_AT_ONCE run at once)
        self._notice_panel = None  # the bell's list while it's open
        self.task_card = tasks.TaskCard(self)
        self.task_card.minimize_clicked.connect(lambda: self.set_tasks_minimized(True))
        self.task_card.cancel_clicked.connect(self.cancel_task)
        self.footer.tasks_clicked.connect(self.show_tasks_menu)
        self.footer.installEventFilter(self)  # the card stays above it

        self._empty = QLabel(
            "Drag videos here\n\n"
            f"Videos, GIFs, images or folders, up to {MAX_TILES} at a time\n"
            "Ctrl+O to open  •  F1 for keys  •  Ctrl+, for settings", self.canvas)
        self._empty.setAlignment(Qt.AlignCenter)
        self._empty.setStyleSheet("color: #888; font-size: 20px; background: transparent;")
        self._empty.setAttribute(Qt.WA_TransparentForMouseEvents)
        QVBoxLayout(self.canvas).addWidget(self._empty)  # always fills the canvas

        self._build_menus()
        self._sync_library()
        self._sync_details()
        # Playback | Browse, in the middle of the menu bar.
        self.mode_switch = browse.ModeSwitch(self.menuBar())
        self.mode_switch.changed.connect(self.set_app_mode)
        self.menuBar().installEventFilter(self)
        QTimer.singleShot(0, self._place_mode_switch)
        if config.app_mode == browse.BROWSE:
            QTimer.singleShot(0, lambda: self.set_app_mode(browse.BROWSE))
        self._apply_window_config()
        geometry = self._store.get("geometry")
        if isinstance(geometry, str) and geometry:
            # Size, position and monitor (restoreGeometry keeps it on a screen
            # that is still there).
            geometry = QByteArray.fromBase64(geometry.encode("ascii", "ignore"))
            if self.restoreGeometry(geometry):
                self._before_fullscreen = (geometry, self.mode)
        # Closed in full screen: show_at_start() goes back to it.
        self._saved_fullscreen = self._store.get("fullscreen") is True
        self.footer.set_mode(self.mode)

    # --- menus --------------------------------------------------------------

    def _act(self, menu: QMenu | None, text, slot, shortcuts=(), checkable=False, checked=False,
             icon: str | None = None):
        act = QAction(text, self)
        if icon:  # a line icon in the menu and in Ctrl+F
            act.setIcon(theme.icon(icon, theme.MUTED))
            act.setProperty("icon_name", icon)
        if shortcuts:
            act.setShortcuts([QKeySequence(s) for s in shortcuts])
            # Main window only: in dialogs, Space/M/Del must reach the dialog.
            act.setShortcutContext(Qt.WindowShortcut)
        act.setCheckable(checkable)
        if checkable:
            act.setChecked(checked)
            act.toggled.connect(slot)
        else:
            act.triggered.connect(slot)
        self.addAction(act)  # shortcuts keep working with the menu bar hidden
        if menu is not None:
            menu.addAction(act)
        return act

    def _left_right(self, tile: Tile, step: int):
        # GIFs and images have no timeline (plan 2.2, 2.4): flip through the folder.
        # A video with bookmarks jumps between them; Ctrl+Left/Right still seek.
        if tile.entry.kind in (GIF, IMAGE):
            self._active_canvas().step_image(tile, step)
        elif not self._active_canvas().jump_bookmark(tile, step):
            tile.seek(5 * step)

    def _current(self, fn):
        """An action on the current tile (Canvas.current: plan 2.3's rule), if any.

        The tile's hover controls come up, so the key's effect is visible.
        """
        def run(*_):
            c = self._active_canvas()
            tile = c.current
            if tile is not None:
                fn(tile)
                c.show_bar(tile)
                c.update()
        return run

    def _step_file(self, step: int):
        """Next/previous file: on the wall, the current tile's; in Browse, the
        library's next/previous file (it drives the preview, so the two agree)."""
        if self.app_mode == browse.BROWSE:
            if not self.sidebar.step_current(step):
                self.toast("End of the list")
            return
        self._current(lambda t: self.canvas.step_file(t, step))()

    def _active_canvas(self) -> Canvas:
        """The canvas the keys act on: the wall, or in Browse mode the preview."""
        return self.preview.canvas if self.app_mode == browse.BROWSE else self.canvas

    @staticmethod
    def _volume_step(tile: Tile, step: float):
        if step > 0 and tile.entry.muted:
            tile.set_muted(False)  # turning it up makes it heard
        tile.set_volume(max(0.0, min(1.0, round(tile.entry.volume + step, 2))))

    def _build_menus(self):
        c = self.canvas
        on = self._active_canvas  # what the keys act on: the wall, or Browse's preview
        bar = self.menuBar()

        m = self.file_menu = bar.addMenu("&File")
        self._act(m, "New (clear all videos)", self.close_all, ["Ctrl+N"])
        m.addSeparator()
        self._act(m, "Open videos…", self.open_files, ["Ctrl+O"], icon="film")
        self._act(m, "Add folder (with subfolders)…", self.open_folder, ["Ctrl+Shift+O"],
                  icon="folder")
        # The wall's own file (layout, volumes, positions; GridPlayer's .gpls).
        # Playlists of files are the library's (R22): one playlist concept.
        self._act(m, "Open wall layout…", self.open_playlist, ["Ctrl+L"])
        self.recent_menu = m.addMenu("Recent wall layouts")
        self.recent_menu.aboutToShow.connect(self._fill_recent)
        m.addSeparator()
        self._act(m, "Save wall layout", self.save_playlist, ["Ctrl+S"])
        self._act(m, "Save wall layout as…", lambda: self.save_playlist(ask=True),
                  ["Ctrl+Shift+S"])
        self._act(m, "Save to Saved walls…", self.save_wall)  # (the library's section)
        self._act(m, "Save wall as playlist…", self.save_wall_as_playlist)
        self._act(m, "Import playlist…", lambda: self.tagging.import_playlist(
            start_dir=self._last_dir()))
        m.addSeparator()
        self._act(m, "Close all videos", self.close_all, ["Ctrl+W"])
        self._act(m, "Quit", self.close, ["Ctrl+Q"])

        m = self.edit_menu = bar.addMenu("&Edit")
        self.undo_action = self._act(m, "Undo", self.undo, ["Ctrl+Z"])
        self.redo_action = self._act(m, "Redo", self.redo, ["Ctrl+Shift+Z", "Ctrl+Y"])
        m.aboutToShow.connect(self._update_undo_actions)
        m.addSeparator()
        # (A lambda: triggered() passes "checked", which would become the search text.)
        self._act(m, "Search…", lambda: self.show_quick_open(), ["Ctrl+F"], icon="search")
        self._act(m, "Go to folder…", lambda: self.show_go_to_folder(), ["Ctrl+K"],
                  icon="folder")
        m.addSeparator()
        self._act(m, "Remove tile (or the selected tiles)", self.remove_targets,
                  ["Del", "Backspace"])
        self._act(m, "Remove all others", self._current(self.remove_others))
        self._act(m, "Clear all…", self.clear_all, ["Ctrl+Shift+Del"])
        m.addSeparator()
        self._act(m, "Select all tiles", self.select_all, ["Ctrl+A"])
        self._act(m, "Clear selection", c.clear_selection)
        # Opt-in (Settings > Interface); hidden and inactive while it is off.
        self.disk_delete_separator = m.addSeparator()
        self.disk_delete_action = self._act(m, "Delete file to the Recycle Bin…",
                                            self.delete_targets_from_disk, ["Shift+Del"])
        self._sync_disk_delete()
        # Plan 2.11: send to folder. The menus are filled when shown; the keys
        # live on the window so they work with the menu bar hidden.
        m.addSeparator()
        for copy in (False, True):
            sub = m.addMenu("Copy to" if copy else "Move to")
            # What it acts on is taken as the menu opens (focus moves to the menu).
            sub.aboutToShow.connect(lambda sub=sub, copy=copy: self._fill_send_menu(
                sub, (lambda paths: lambda: paths)(self._send_paths_now()), copy))
        self._act(m, "Recent moves…", self.show_recent_moves)
        m.addSeparator()
        self._act(m, "Show in Explorer", self.reveal_current, ["Ctrl+E"], icon="folder")
        self._act(m, "Find similar videos…", lambda: self.find_similar(), ["Ctrl+Shift+F"],
                  icon="search")
        self._act(m, "New folder…", lambda: self.new_folder(), ["Ctrl+Shift+N"], icon="plus")
        self._act(m, "Tags…", lambda: self.tagging.edit_tags(self._send_paths_now()), ["T"],
                  icon="tag")
        self._act(m, "Add to playlist…", lambda: self.tagging.pick_playlist(
            self._send_paths_now()), ["Ctrl+P"], icon="playlist")
        for n in range(1, destinations.MAX_HOTKEYS + 1):
            self._act(None, f"Move to destination {n}",
                      lambda _=False, i=n - 1: self.send_targets(i, False), [f"Ctrl+{n}"])
            self._act(None, f"Copy to destination {n}",
                      lambda _=False, i=n - 1: self.send_targets(i, True), [f"Ctrl+Shift+{n}"])
        self._sync_send()

        m = self.play_menu = bar.addMenu("&Playback")
        # Space and M act on the current tile (plan 2.4); with Shift, on all.
        self._act(m, "Pause / play current tile", self._current(lambda t: t.toggle_pause()),
                  ["Space"])
        self._act(m, "Mute / unmute current tile",
                  self._current(lambda t: t.set_muted(not t.entry.muted)), ["M"])
        self._act(m, "Current tile louder", self._current(lambda t: self._volume_step(t, 0.1)),
                  ["Up"])
        self._act(m, "Current tile quieter",
                  self._current(lambda t: self._volume_step(t, -0.1)), ["Down"])
        self._act(m, "Pause / play all", self.toggle_play_all,
                  ["Shift+Space"])
        self._act(m, "Mute / unmute all", self.toggle_mute_all, ["Shift+M"])
        m.addSeparator()
        master = c.master
        self._act(m, "Master louder", lambda: self._master_step(MASTER_STEP), ["Ctrl+Up"])
        self._act(m, "Master quieter", lambda: self._master_step(-MASTER_STEP), ["Ctrl+Down"])
        self._act(m, "Master mute / unmute", lambda: master.set_muted(not master.muted),
                  ["Ctrl+M"])
        self._act(m, "Hear only the current tile", self._current(lambda t: on().mute_all_but(t)),
                  ["Ctrl+Shift+M"])
        m.addSeparator()
        self._act(m, "Restart all", lambda: on().restart_all(), ["Home"])
        self._act(m, "Random positions for all", lambda: [t.seek_random() for t in on().tiles], ["S"])
        self._act(m, "Sync all to the current video", self._current(lambda t: on().sync_to(t)), ["Y"])
        ends = m.addMenu("When a video ends")
        group = QActionGroup(self)
        self.end_actions = {}
        for key, label in END_ACTIONS.items():
            act = self._act(ends, label, lambda on, k=key: on and self._set_end_action(k),
                            checkable=True, checked=self.cfg.end_action == key)
            group.addAction(act)
            self.end_actions[key] = act
        m.addSeparator()
        # On a GIF or image tile, Left/Right flip through the folder instead.
        self._act(m, "Seek back 5 s (GIF, image: previous in folder)",
                  self._current(lambda t: self._left_right(t, -1)), ["Left"])
        self._act(m, "Seek forward 5 s (GIF, image: next in folder)",
                  self._current(lambda t: self._left_right(t, 1)), ["Right"])
        self._act(m, "Seek back 5 s (also with bookmarks)",
                  self._current(lambda t: t.seek(-5)), ["Ctrl+Left"])
        self._act(m, "Seek forward 5 s (also with bookmarks)",
                  self._current(lambda t: t.seek(5)), ["Ctrl+Right"])
        self._act(m, "Bookmark this moment (Left/Right jump between bookmarks)",
                  self._current(lambda t: on().add_bookmark(t)), ["B"], icon="bookmark")
        self._act(m, "Delete the current video's bookmarks",
                  self._current(lambda t: on().remove_bookmark(t)))
        self._act(m, "Clip: a part starts here (In)",
                  self._current(self.mark_clip_in), ["I"], icon="scissors")
        self._act(m, "Clip: the part ends here (Out)",
                  self._current(self.mark_clip_out), ["O"])
        self._act(m, "Clip: save the parts as one video beside it (no re-encoding)",
                  self._current(self.save_clip), ["Shift+O"])
        self._act(m, "Clip: clear the parts", self._current(self.clear_clip), ["Shift+I"])
        self._act(m, "Clip: save every video's parts (each its own clip, at the same time)",
                  self.save_all_clips)
        self._act(m, "Next file in the current tile's folder",
                  lambda: self._step_file(1), ["PgDown", "N"])
        self._act(m, "Previous file in the current tile's folder",
                  lambda: self._step_file(-1), ["PgUp", "P"])
        self._act(m, "Replace current with random from its folder",
                  self._current(lambda t: on().replace_with_random(t)))
        self._act(m, "Enhance current tile (sharper upscaling)",
                  self._current(self.toggle_enhance), ["E"])
        # Zoom and pan the current tile (plan 2.9); the wheel and middle-drag do too.
        zoom = m.addMenu("Zoom")
        self._act(zoom, "Zoom in", self._current(lambda t: on().zoom_step(t, ZOOM_KEY_STEP)),
                  ["+", "=", "Shift+="])
        self._act(zoom, "Zoom out", self._current(lambda t: on().zoom_step(t, -ZOOM_KEY_STEP)),
                  ["-"])
        self._act(zoom, "Reset zoom and pan (fit)", self._current(lambda t: on().reset_zoom(t)), ["0", "Z"])
        self._act(zoom, "100 % (native size)", self._current(lambda t: on().zoom_native(t)), ["1"])
        for label, key, x, y in (("left", "Left", -1, 0), ("right", "Right", 1, 0),
                                 ("up", "Up", 0, -1), ("down", "Down", 0, 1)):
            self._act(zoom, f"Pan {label}",
                      self._current(lambda t, x=x, y=y: on().pan_step(t, x, y)), [f"Shift+{key}"])
        self._act(m, "Make current tile bigger", self._current(lambda t: on().resize_tile(t, 1)),
                  ["Alt+=", "Alt++"])
        self._act(m, "Make current tile smaller", self._current(lambda t: on().resize_tile(t, -1)),
                  ["Alt+-"])
        self._act(m, "Normal size for current tile", self._current(lambda t: on().reset_tile_size(t)), ["Alt+0"])

        m = self.layout_menu = bar.addMenu("&Layout")
        group = QActionGroup(self)
        self.mode_actions = {}
        for i, (key, label) in enumerate(LAYOUT_MODES.items(), start=1):
            act = self._act(m, label, lambda on, k=key: on and self.set_layout_mode(k), [f"Alt+{i}"],
                            checkable=True, checked=self.cfg.layout_mode == key)
            group.addAction(act)
            self.mode_actions[key] = act
        sizes = m.addMenu("Puzzle tile sizes")
        group = QActionGroup(self)
        self.balance_actions = {}
        for key, label in BALANCE_MODES.items():
            act = self._act(sizes, label, lambda on, k=key: on and self.set_balance(k),
                            checkable=True, checked=self.cfg.size_balance == key)
            group.addAction(act)
            self.balance_actions[key] = act
        self._act(None, "Cycle tile sizes", self.cycle_balance, ["Shift+B"])
        m.addSeparator()
        self._act(m, "Reshuffle puzzle", lambda: c.schedule_relayout(reshuffle=True), ["R"])
        self._act(m, "Reset all video sizes", c.reset_all_sizes)
        self._act(m, "Shuffle playlist order", c.shuffle_order)
        self._act(m, "Sort by name", c.sort_by_name)
        self._act(m, "Fixed grid size…", self.ask_fixed_grid)
        m.addSeparator()
        self.crop_action = self._act(m, "Allow cropping to fill gaps", self.set_crop, ["C"],
                                     checkable=True, checked=self.cfg.max_crop > 0)
        self._act(m, "Smaller gap", lambda: self.set_gap(self.cfg.gap - 2), ["["])
        self._act(m, "Bigger gap", lambda: self.set_gap(self.cfg.gap + 2), ["]"])
        m.addSeparator()
        self._act(m, "Focus current tile", self._current(lambda t: on().set_solo(t)), ["Return", "Enter"])
        self._act(m, "Show all", lambda: c.set_solo(None))

        m = self.view_menu = bar.addMenu("&View")
        # Checkable, but on "triggered": only a click or key runs them, not the check
        # mark following a change made in the footer or by Windows.
        self.maximize_action = self._act(m, "Maximize", self.toggle_maximized, ["F10"])
        self.maximize_action.setCheckable(True)
        self.fullscreen_action = self._act(m, "Full screen", self.toggle_fullscreen, ["F11"])
        # F: full screen on the wall; in Browse, the previewed file in the library.
        self._act(None, "Find in library (Browse) / Full screen", self._f_key, ["F"])
        self.fullscreen_action.setCheckable(True)
        # Bare T is kept free for tags (R22).
        self.top_action = self._act(m, "Always on top", self.set_stay_on_top, ["Ctrl+T"],
                                    checkable=True, checked=self.cfg.stay_on_top)
        self.menubar_action = self._act(m, "Show menu bar", self.set_menubar,
                                        checkable=True, checked=self.cfg.show_menubar)
        self._act(m, "Diagnostics overlay", self.set_hud, ["F3", "H"], checkable=True)
        m.addSeparator()
        self.browse_action = self._act(m, "Browse mode", self.toggle_app_mode, ["Ctrl+Shift+E"],
                                       icon="image")
        self.browse_action.setCheckable(True)
        self.library_action = self._act(m, "Library", self.toggle_library, ["Ctrl+B"])
        self.library_action.setCheckable(True)
        self.library_action.setChecked(self.cfg.library_open)
        self.details_action = self._act(m, "Details panel", self.toggle_details, ["Ctrl+I"])
        self.details_action.setCheckable(True)
        self.details_action.setChecked(self.cfg.details_open)
        self.tree_action = self._act(m, "Folder tree", self.toggle_folder_tree,
                                     ["Ctrl+Shift+B"], icon="folder")
        self.tree_action.setCheckable(True)
        self.tree_action.setChecked(self.cfg.library_tree_open)
        self._act(m, "Library: thumbnails", lambda: self.library_view("grid"), ["Ctrl+Shift+G"])
        self._act(m, "Library: details", lambda: self.library_view("list"), ["Ctrl+Shift+L"])
        titles = m.addMenu("Titles")
        group = QActionGroup(self)
        self.title_actions = {}
        for key, label in (("hover", "On hover"), ("always", "Always"), ("never", "Never")):
            act = self._act(titles, label, lambda on, k=key: on and self._set_titles(k),
                            checkable=True, checked=self.cfg.titles == key)
            group.addAction(act)
            self.title_actions[key] = act
        self._act(None, "Leave", self.escape, ["Esc"])

        m = self.settings_menu = bar.addMenu("&Settings")
        self._act(m, "Settings…", self.open_settings, ["Ctrl+,"])
        m.addSeparator()
        self.save_default_action = self._act(m, "Save current settings as default",
                                             self.save_settings_as_default)
        self.use_default_action = self._act(m, "Reset to default settings",
                                            self.use_default_settings)
        m.aboutToShow.connect(self._update_default_actions)

        m = self.help_menu = bar.addMenu("&Help")
        self._act(m, "Keyboard and mouse", self.show_help, ["F1", "?", "Shift+?"])
        self._act(m, "Open log folder", self.open_log_folder)
        self._act(m, "Copy diagnostics", self.copy_diagnostics)
        self._act(m, f"About {APP_NAME}", self.show_about)

    def _fill_recent(self):
        self.recent_menu.clear()
        recent = [p for p in self.cfg.recent_files if Path(p).exists()]
        if not recent:
            self.recent_menu.addAction("(none)").setEnabled(False)
        for path in recent:
            self.recent_menu.addAction(Path(path).name, lambda p=path: self.open_playlist_path(p))
        if recent:
            self.recent_menu.addSeparator()
            self.recent_menu.addAction("Clear list", self._clear_recent)

    def _clear_recent(self):
        self.cfg.recent_files = []
        self.cfg.save()

    def contextMenuEvent(self, event):
        c = self.canvas
        if c.cancel_pick():
            return  # right-click while choosing a tile to replace: cancel
        menu = self.bookmark_menu(event.globalPos()) or self.clip_mark_menu(event.globalPos())
        if menu is not None:
            menu.exec(event.globalPos())
            return
        if self.app_mode == browse.BROWSE:
            # Browse: the preview's file has the ring (with rotate and flip); the
            # wall is hidden, so nowhere else opens the wall's menus.
            pv = self.preview
            if pv.path and pv.rect().contains(pv.mapFromGlobal(event.globalPos())):
                where = event.globalPos()
                self.file_ring([pv.path], where, lambda: self.sidebar._full_file_menu(
                    [i for i in [self.sidebar.current_item()] if i], where),
                    tiles=pv.canvas.tiles[:1])
            return
        tile = c.tile_at(c.mapFromGlobal(event.globalPos()).toPointF())
        if tile is None or event.modifiers() & Qt.ShiftModifier:
            self.classic_menu(tile, event.globalPos())  # Shift+right-click: the full menu
            return
        self.tile_ring(tile, event.globalPos())

    def _bookmarks_edited(self, path: str, before, after, label: str):
        """A bookmark added or deleted: one undo step (Ctrl+Z, Ctrl+Shift+Z). It
        puts the bookmarks back on every tile showing the video, or in the
        library if none is showing it any more."""
        before, after = list(before), list(after)

        def put(marks):
            tiles = [t for c in (self.canvas, self.preview.canvas) for t in c.tiles
                     if t.entry.path == path]
            for t in tiles:
                t.set_bookmarks(marks)  # (each saves them to the library too)
            if not tiles and "://" not in path:
                self.library_db.set_bookmarks(path, marks)
            self.canvas.update()
            self.preview.canvas.update()
            self._refresh_details()

        self.history.push(Step(label, lambda: put(before), lambda: put(after)))
        if len(after) < len(before):  # (adding says so already)
            self.toast(f"{label}.", action=("Undo", self.undo))

    def bookmark_menu(self, where) -> QMenu | None:
        """Right-click on a bookmark's mark on a seek bar: jump there, delete it,
        or delete them all. None when ``where`` (global) is not on a mark."""
        on = self._active_canvas()
        pos = on.mapFromGlobal(where).toPointF()
        tile = on.tile_at(pos)
        at = on.bookmark_at(tile, pos) if tile is not None else None
        if at is None:
            return None
        menu = QMenu(self)
        menu.addAction(f"Jump to {hoverbar._fmt(at)}", lambda: tile.seek_to(at, exact=True))
        menu.addAction(theme.icon("trash", theme.DANGER), "Delete bookmark",
                       lambda: on.remove_bookmark(tile, at))
        if len(tile.bookmarks) > 1:
            menu.addAction(f"Delete all {len(tile.bookmarks)} bookmarks",
                           lambda: on.remove_bookmark(tile))
        return menu

    def clip_mark_menu(self, where) -> QMenu | None:
        """Right-click on an In mark or a marked part (I/O) on a seek bar: jump
        there, delete it, or clear them all. None when not on one."""
        on = self._active_canvas()
        pos = on.mapFromGlobal(where).toPointF()
        tile = on.tile_at(pos)
        mark = on.clip_mark_at(tile, pos) if tile is not None else None
        if mark is None:
            return None
        menu = QMenu(self)
        kind, i = mark
        if kind == "in":
            at = tile.clip_in
            menu.addAction(f"Jump to {_clock(at)}", lambda: tile.seek_to(at, exact=True))
            menu.addAction(theme.icon("trash", theme.DANGER), "Delete the In mark",
                           lambda: self.delete_clip_mark(tile, "in"))
        else:
            a, b = tile.clip_parts[i]
            menu.addAction(f"Jump to {_clock(a)}", lambda: tile.seek_to(a, exact=True))
            menu.addAction(theme.icon("trash", theme.DANGER),
                           f"Delete part {i + 1} ({_clock(a)}–{_clock(b)})",
                           lambda: self.delete_clip_mark(tile, "part", i))
        marks = len(tile.clip_parts) + (tile.clip_in is not None)
        if marks > 1:
            menu.addAction("Clear all clip parts", lambda: self.clear_clip(tile))
        return menu

    def delete_clip_mark(self, tile, kind: str, i: int | None = None):
        """Delete the In mark, or one marked part (Ctrl+Z brings it back)."""
        before = self._clip_marks(tile)
        if kind == "in":
            if tile.clip_in is None:
                return
            label = f"Deleted the In mark at {_clock(tile.clip_in)}"
            tile.clip_in = None
        else:
            if i is None or not 0 <= i < len(tile.clip_parts):
                return
            a, b = tile.clip_parts[i]
            label = f"Deleted clip part {i + 1} ({_clock(a)}–{_clock(b)})"
            tile.clip_parts = [p for n, p in enumerate(tile.clip_parts) if n != i]
        self._clip_changed(tile)
        self._clip_step(tile, label, before)
        self.canvas.update()
        self.preview.canvas.update()
        self.toast(label + ".", 2000, action=("Undo", self.undo))

    def show_tile_card(self, tile: Tile, where):
        """Middle click on a video (the wall or Browse's preview): its name and facts,
        the same card as a middle click in the library."""
        rows = details.tile_facts(tile)
        if "://" not in tile.entry.path:
            tags = self.library_db.tags_of(tile.entry.path)
            if tags:
                rows.append(("Tags", ", ".join(tags)))
            if tile.bookmarks:
                rows.append(("Bookmarks", "  ".join(hoverbar._fmt(b) for b in tile.bookmarks)))
        name = os.path.basename(tile.entry.path) or tile.entry.path
        self.sidebar._show_card(details.InfoCard(name, rows, None, self), where)

    def tile_ring(self, tile: Tile, where):
        """The radial menu for ``tile`` (and the selection it belongs to)."""
        c = self.canvas
        self._make_current(("tile", tile))
        targets = list(c.selected) if tile in c.selected else [tile]
        paths = [t.entry.path for t in targets if "://" not in t.entry.path]
        items = self._clip_items([tile]) + self._file_ring_items(paths)
        items += self._turn_items(targets)
        items += [
            radial.Item("focus", "Show all" if c.solo is tile else "Focus", "focus",
                        run=lambda m: c.set_solo(None if c.solo is tile else tile)),
            radial.Item("close", "Close" if len(targets) == 1 else f"Close {len(targets)}",
                        "x", danger=True, run=lambda m: self.remove_tiles(targets)),
        ]
        hub = radial.Item("more", "More", run=lambda m: self.classic_menu(tile, where))
        self.radial.popup(self.mapFromGlobal(where), items, hub)

    def file_ring(self, paths: list[str], where, full_menu, tiles=()):
        """The radial menu for files chosen in the library (``tiles``: the
        preview's tile in Browse mode, which can be rotated and flipped)."""
        if paths:
            self._make_current(("path", paths[0]))
        fresh = [p for p in paths if not self._tiles_showing([p])]
        items = [radial.Item("add", "Add to wall", "plus", enabled=bool(fresh),
                             run=lambda m: self._add_from_preview(fresh),
                             tip="" if fresh else "Already on the wall")]
        items += self._clip_items(list(tiles)) + self._file_ring_items(paths)
        items += self._turn_items(list(tiles))
        hub = radial.Item("more", "More", run=lambda m: full_menu())
        self.radial.popup(self.mapFromGlobal(where), items, hub)

    def _turn_items(self, tiles) -> list[radial.Item]:
        """Rotate and Flip for these tiles (the ring stays open to turn again)."""
        if not tiles:
            return []

        def flip(_m):
            for t in tiles:
                t.toggle_flip()
            self._active_canvas().update()
        return [radial.Item("rotate", "Rotate", "rotate", stay=True,
                            run=lambda m: [t.rotate_by(-90 if m & Qt.ShiftModifier else 90)
                                           for t in tiles],
                            tip="Shift: anticlockwise"),
                radial.Item("flip", "Flip", "flip", stay=True, run=flip)]

    def _clip_items(self, tiles) -> list[radial.Item]:
        """Save clip, for a video with parts marked (I and O); several selected
        videos with parts: Save clips, each its own clip, cut at the same time."""
        marked = [t for t in tiles if t.clip_parts]
        if len(marked) > 1:
            return [radial.Item("clip", f"Save clips ({len(marked)} videos)", "scissors",
                                run=lambda m: self.save_clips(marked),
                                tip="Each video's parts as one video beside it, "
                                    "without re-encoding")]
        out = []
        for tile in marked[:1]:
            n = len(tile.clip_parts)
            out.append(radial.Item("clip", f"Save clip ({n} part{'s' * (n != 1)})", "scissors",
                                   run=lambda m, tile=tile: self.save_clip(tile),
                                   tip="One video beside this one, without re-encoding"))
        return out

    def _file_ring_items(self, paths: list[str]) -> list[radial.Item]:
        """Ring items for files: the first destinations, Move to…, Tags, LosslessCut."""
        if not paths:
            return []
        items = []
        for i, dest in enumerate(self.destinations[:3] if self.cfg.send_chips else []):
            problem = self.dest_status.problem(dest)  # (never waits on a slow drive)
            items.append(radial.Item(
                f"dest{i}", dest.label, color=dest.color, enabled=not problem,
                run=lambda m, i=i: self.send_paths(paths, i, bool(m & Qt.ShiftModifier)),
                tip=problem or "Shift: copy"))
        fav = self.is_favorite(paths)
        items.append(radial.Item("favorite", "Unfavorite" if fav else "Favorite",
                                 "star-filled" if fav else "star",
                                 run=lambda m: self.set_favorite(paths, not fav)))
        items.append(radial.Item("move", "Move to…", "move",
                                 run=lambda m: self._move_paths_menu(paths)))
        items.append(radial.Item("tags", "Tags", "tag",
                                 run=lambda m: self.tagging.edit_tags(paths)))
        items.append(radial.Item("cut", "LosslessCut", "external",
                                 run=lambda m: self.open_in_losslesscut(paths[0])))
        items.append(radial.Item("delete", "Delete", "trash", danger=True,
                                 run=lambda m: self.delete_files(paths)))
        return items

    def is_favorite(self, paths: list[str]) -> bool:
        """Every one of these files has the Favorite tag."""
        key = librarydb.tag_key(FAVORITE_TAG)
        found = self.library_db.tags_for(paths)
        return bool(paths) and all(
            any(librarydb.tag_key(n) == key for n in found.get(librarydb.path_key(p), []))
            for p in paths)

    def set_favorite(self, paths: list[str], on: bool):
        """Favorite a file: the "Favorite" tag (R22), so favourites gather under
        Tags in the library and Ctrl+Z takes it back."""
        if on:
            self.tagging.add_tags(paths, [FAVORITE_TAG])
        else:
            self.tagging.remove_tag(paths, FAVORITE_TAG)
        self._refresh_details()

    def _move_paths_menu(self, paths: list[str]):
        from PySide6.QtGui import QCursor
        menu = QMenu(self)
        other = QAction("Other folder…", menu)
        other.triggered.connect(lambda: self.send_to_folder(paths))
        self._fill_send_menu(menu, lambda: paths, False)
        menu.insertAction(menu.actions()[0], other)
        if self.destinations:
            self._fill_send_menu(menu.addMenu("Copy to"), lambda: paths, True)
        self._show_menu(menu, QCursor.pos())

    def move_into_folder(self, paths: list[str], folder: str, copy: bool = False):
        """Files dragged onto a folder in the library: moved (Ctrl: copied) there,
        safely and undoably, like Send to."""
        if paths:
            label = os.path.basename(folder.rstrip("\\/")) or folder
            # After the drag: inside Windows' drag loop this crashed (dropwork).
            dropwork.later(lambda: self.send_paths(paths, -1, copy,
                                                   dest=destinations.Destination(label, folder)))

    def send_to_folder(self, paths: list[str], copy: bool = False):
        """Move (or copy) to a folder picked now, not one of the destinations."""
        folder = QFileDialog.getExistingDirectory(self, "Copy to folder" if copy else
                                                  "Move to folder")
        if folder:
            label = os.path.basename(folder.rstrip("/\\")) or folder
            self.send_paths(paths, -1, copy, dest=destinations.Destination(label, folder))

    # --- clips: I and O cut a copy without re-encoding (clips.py) ---------------------

    def _clip_ready(self, tile) -> bool:
        if tile.entry.kind != VIDEO or "://" in tile.entry.path:
            self.toast("Clips are cut from video files", 2500)
            return False
        return True

    def mark_clip_in(self, tile):
        """I: a part of the clip starts where the video is now."""
        if not self._clip_ready(tile):
            return
        before = self._clip_marks(tile)
        tile.clip_in = round(tile.progress()[0], 3)
        self._clip_changed(tile)
        self._clip_step(tile, f"In mark at {_clock(tile.clip_in)}", before)
        self.toast(f"Part {len(tile.clip_parts) + 1} from {_clock(tile.clip_in)}: "
                   "press O where it ends", 3000)

    def clear_clip(self, tile):
        """Shift+I: forget the parts and the In mark."""
        before = self._clip_marks(tile)
        tile.clip_in, tile.clip_parts = None, []
        self._clip_changed(tile)
        if before != self._clip_marks(tile):
            self._clip_step(tile, "Cleared the clip parts", before)
            self.toast("Clip parts cleared", 1500, action=("Undo", self.undo))

    @staticmethod
    def _clip_marks(tile) -> tuple:
        return tile.clip_in, list(tile.clip_parts)

    def _clip_step(self, tile, label: str, before: tuple):
        """I, O and Shift+I are undo steps (Ctrl+Z, Ctrl+Shift+Z): the marks go
        back as they were, while the tile still shows that video."""
        after = self._clip_marks(tile)
        path = tile.entry.path

        def put(marks):
            if tile.closed or tile.entry.path != path or not any(
                    tile in c.tiles for c in (self.canvas, self.preview.canvas)):
                return  # (another file now, or closed: its marks went with it)
            tile.clip_in, tile.clip_parts = marks[0], list(marks[1])
            self._clip_changed(tile)
            self.canvas.update()
            self.preview.canvas.update()

        self.history.push(Step(label, lambda: put(before), lambda: put(after)))

    def _clip_changed(self, tile):
        """While a clip is marked the video stops at its end (no loop, no next
        file); the preview's Save clip button shows how many parts there are."""
        tile.set_clip_hold(tile.clip_in is not None or bool(tile.clip_parts))
        if tile in self.preview.canvas.tiles:
            self.preview.set_clip_parts(len(tile.clip_parts))

    def mark_clip_out(self, tile):
        """O: the part ends here (from the In mark; the first part without one:
        from the start). Parts add up; Shift+O saves them as one video."""
        if not self._clip_ready(tile):
            return
        if tile.clip_in is None and tile.clip_parts:
            self.toast("Press I where the next part starts, then O where it ends", 3000)
            return
        start = tile.clip_in or 0.0
        end = round(tile.progress()[0], 3)
        if end - start < clips.MIN_CLIP_S:
            self.toast("The Out mark must come after the In mark (I)", 3000)
            return
        before = self._clip_marks(tile)
        tile.clip_parts = [*tile.clip_parts, (start, end)]
        tile.clip_in = None
        self._clip_changed(tile)
        self._clip_step(tile, f"Out mark at {_clock(end)}", before)
        n = len(tile.clip_parts)
        self.toast(f"Part {n} added ({_clock(start)}–{_clock(end)}; {_clock(clips.total(tile.clip_parts))} "
                   "in all). I and O for another part, Shift+O to save the clip",
                   NOTICE_MS, action=("Save clip", lambda: self.save_clip(tile)))

    def save_clip(self, tile):
        """Shift+O: the parts, one after another in the order marked, saved as
        one video beside the original, without re-encoding (clips.ClipJob).
        Another clip can be marked and saved while this one is cut."""
        if not tile.clip_parts:
            self.toast("No parts yet: I where a part starts, O where it ends", 3000)
            return
        self.save_clips([tile])

    def save_all_clips(self):
        """Every video on the wall (and in Browse) with parts marked: each its own clip."""
        tiles = [t for c in (self.canvas, self.preview.canvas) for t in c.tiles if t.clip_parts]
        if not tiles:
            self.toast("No parts yet: I where a part starts, O where it ends", 3000)
            return
        self.save_clips(tiles)

    def save_clips(self, tiles):
        """Each tile's parts as its own clip; they're cut CLIPS_AT_ONCE at a time
        (the rest wait their turn), each with its progress in the bell's list."""
        tiles = [t for t in tiles if t.clip_parts and t.entry is not None]
        if not tiles:
            return
        ffmpeg = clips.find_ffmpeg(self.cfg.losslesscut_path)
        if not ffmpeg:
            self.toast("Cutting a clip needs FFmpeg: install it (for example winget install "
                       "Gyan.FFmpeg) or LosslessCut, then press Shift+O again", NOTICE_MS)
            return
        for tile in tiles:
            parts = tile.clip_parts
            tile.clip_in, tile.clip_parts = None, []
            self._clip_changed(tile)
            self.cut_clip(ffmpeg, tile.entry.path, parts)

    def cut_clip(self, ffmpeg: str, path: str, parts):
        waiting = self._clips_running() >= CLIPS_AT_ONCE  # (before this one counts)
        job = clips.ClipJob(ffmpeg, path, parts, self,
                            taken=[j.out for j in self._clip_jobs])
        self._clip_jobs.add(job)
        task = tasks.Task("Cutting", 1, name=os.path.basename(job.out),
                          cancel=lambda: self._cancel_clip(job))
        self.tasks.insert(0, task)
        self._show_task(task)
        what = (f"{_clock(parts[0][0])}–{_clock(parts[0][1])}" if len(parts) == 1
                else f"{len(parts)} parts")
        verb = "Waiting to cut" if waiting else "Cutting"
        # Its notice (the toast and the bell's list) shows its progress, with Cancel.
        self.toast(f"{verb} {what} of {os.path.basename(path)}…", 2500,
                   action=("Cancel", lambda: self._cancel_clip(job)))
        notice = self.notices[0]
        notice.fraction = 0.0
        notice.valid = lambda: task.state == tasks.RUNNING
        notice.text = f"Cutting {what} of {os.path.basename(path)}"

        def progress(fraction):
            if task.state == tasks.RUNNING:
                task.fraction = notice.fraction = fraction
                self._show_task(task)
                self._refresh_notice(notice)

        def finished(out, error):
            self._clip_jobs.discard(job)
            if job in self._clip_queue:
                self._clip_queue.remove(job)
            task.cancel = None
            task.fraction = 1.0
            self._take_notice(notice)  # (the result takes its place)
            if out:
                task.state, task.summary = tasks.DONE, f"Clip saved: {os.path.basename(out)}"
                self.toast(f"Clip saved: {os.path.basename(out)}", NOTICE_MS,
                           action=("Show", lambda: reveal_in_explorer(out)))
                self.sidebar.files_changed()
            elif error == "cancelled":
                task.state, task.summary = tasks.CANCELLED, "Clip cancelled"
                self.toast(f"Clip of {os.path.basename(path)} cancelled", 2500)
            else:
                task.state, task.summary = tasks.FAILED, "Clip failed"
                self.toast(f"Couldn't cut the clip: {error}", NOTICE_MS)
            del self.tasks[tasks.KEEP:]
            self._task_finished()
            self._start_queued_clips()

        job.progress.connect(progress)
        job.finished.connect(finished)
        if waiting:
            self._clip_queue.append(job)
        else:
            job.start()
        return job

    def _cancel_clip(self, job):
        job.cancel()
        if job in self._clip_queue:  # (waiting its turn: it ends now)
            self._clip_queue.remove(job)
            job.finished.emit("", "cancelled")

    def _clips_running(self) -> int:
        return len(self._clip_jobs) - len(self._clip_queue)

    def _start_queued_clips(self):
        while self._clip_queue and self._clips_running() < CLIPS_AT_ONCE:
            job = self._clip_queue.pop(0)
            job.start()

    def _refresh_notice(self, notice):
        panel = self._notice_panel
        if panel is not None and shiboken6.isValid(panel):  # (open or not: it shows it next time)
            panel.refresh(notice)

    def _take_notice(self, notice):
        """A notice the app replaces (a clip's progress, when it's done)."""
        if notice in self.notices:
            self.notices = [n for n in self.notices if n is not notice]
            self.footer.set_notices(len(self.notices))
        panel = self._notice_panel
        if panel is not None and shiboken6.isValid(panel):  # (open or not: it shows it next time)
            panel.drop(notice)

    def open_in_losslesscut(self, path: str):
        exe = losslesscut.find(self.cfg.losslesscut_path)
        if not exe:
            exe, _ = QFileDialog.getOpenFileName(
                self, "Where is LosslessCut?", os.environ.get("ProgramFiles", ""),
                "LosslessCut (LosslessCut.exe);;Programs (*.exe)")
            if not exe:
                return
        if exe != self.cfg.losslesscut_path:
            self.cfg.losslesscut_path = exe
            self.cfg.save()
        try:
            losslesscut.launch(exe, path)
        except OSError as e:
            self.toast(f"Couldn't start LosslessCut: {e}", NOTICE_MS)
            return
        self.toast(f"Opened {os.path.basename(path)} in LosslessCut.", 2500)

    def classic_menu(self, tile: Tile | None, where):
        """The full menu (More in the ring, Shift+right-click). For a tile it
        follows plan 2.15: name, playback, when it ends, zoom, Move/Copy to,
        Explorer, path, Close, then Delete file (red, last of the tile's)."""
        c = self.canvas
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        if tile:
            self._make_current(("tile", tile))
            targets = c.selected if tile in c.selected else [tile]
            paths = [t.entry.path for t in targets if "://" not in t.entry.path]
            menu.addSection(tile.title)
            kind = tile.entry.kind
            if kind != IMAGE:
                menu.addAction(("Play" if tile.paused else "Pause") + "\tSpace", tile.toggle_pause)
            menu.addAction("Previous file\tP", lambda: c.step_file(tile, -1))
            menu.addAction("Next file\tN", lambda: c.step_file(tile, 1))
            if kind == VIDEO:
                menu.addAction(("Unmute" if tile.entry.muted else "Mute") + "\tM",
                               lambda: (tile.set_muted(not tile.entry.muted), c.update()))
            if kind != IMAGE:
                ends = menu.addMenu("When it ends")
                group = QActionGroup(ends)
                for key, label in ((LOOP, "Loop"), (NEXT, "Next file"), (STOP, "Stop")):
                    act = ends.addAction(label, lambda k=key: (tile.set_end_action(k), c.update()))
                    act.setCheckable(True)
                    act.setChecked(tile.end_action == key)
                    group.addAction(act)
            menu.addAction("Reset zoom\t0", lambda: c.reset_zoom(tile)).setEnabled(tile.zoomed)
            if kind != GIF:
                enhance = menu.addAction("Enhance\tE", lambda: self.toggle_enhance(tile))
                enhance.setCheckable(True)
                enhance.setChecked(bool(tile.enhance))
            if paths:
                for copy in (False, True):
                    self._fill_send_menu(menu.addMenu("Copy to" if copy else "Move to"),
                                         lambda paths=paths: paths, copy)
                menu.addAction("Show in Explorer\tCtrl+E", lambda: reveal_in_explorer(paths[0]))
                if kind == VIDEO:
                    menu.addAction("Find similar videos…\tCtrl+Shift+F",
                                   lambda: self.find_similar(tile.entry.path))
            menu.addAction("Copy path", lambda: _copy(tile.entry.path))
            more = menu.addMenu("More")
            more.addAction("Restart", lambda: tile.seek_to(0))
            more.addAction("Jump to random position", tile.seek_random)
            more.addAction("100 % (native size)\t1", lambda: c.zoom_native(tile))
            size = more.addMenu(f"Size (×{tile.entry.size_weight:g})")
            size.addAction("Bigger\tAlt++", lambda: c.resize_tile(tile, 1))
            size.addAction("Smaller\tAlt+−", lambda: c.resize_tile(tile, -1))
            size.addAction("Normal\tAlt+0", lambda: c.reset_tile_size(tile))
            more.addAction("Sync all to this video", lambda: c.sync_to(tile))
            more.addAction("Replace with random from folder", lambda: c.replace_with_random(tile))
            volume = more.addMenu("Volume")
            for v in (0.25, 0.5, 0.75, 1.0, 1.25):
                volume.addAction(f"{int(v * 100)}%", lambda v=v: tile.set_volume(v))
            more.addAction("Focus" if c.solo is None else "Show all",
                           lambda: c.set_solo(None if c.solo else tile))
            turn = more.addMenu("Rotate / flip")
            turn.addAction("Rotate clockwise", lambda: tile.rotate_by(90))
            turn.addAction("Rotate anticlockwise", lambda: tile.rotate_by(-90))
            flip = turn.addAction("Flip horizontally", lambda: (tile.toggle_flip(), c.update()))
            flip.setCheckable(True)
            flip.setChecked(tile.entry.flip)
            if paths:
                more.addAction("Tags…\tT", lambda: self.tagging.edit_tags(paths))
                self.tagging.playlist_menu(more.addMenu("Add to playlist"), paths)
            more.addAction("Remove all others", lambda: self.remove_others(tile)).setEnabled(
                len(c.tiles) > 1)
            menu.addSeparator()
            menu.addAction("Close tile\tDel" if len(targets) == 1 else
                           f"Close {len(targets)} selected tiles\tDel",
                           lambda: self.remove_tiles(targets))
            if paths:
                menu.addAction(theme.icon("trash", theme.DANGER), "Delete file…\tShift+Del",
                               lambda: self.delete_files(paths))
            menu.addSeparator()
        if c.tiles:
            menu.addAction("Clear all…\tCtrl+Shift+Del", self.clear_all)
        menu.addAction(self.undo_action)
        self._update_undo_actions()
        menu.addSeparator()
        for sub in (self.file_menu, self.edit_menu, self.play_menu, self.layout_menu, self.view_menu,
                    self.settings_menu, self.help_menu):
            menu.addMenu(sub)
        self._show_menu(menu, where)

    def _show_menu(self, menu: QMenu, where):
        menu.exec(where)  # (one place, so tests can look at a menu without showing it)

    # --- open / save --------------------------------------------------------

    def _known_pixels(self, path: str) -> int | None:
        """Picture pixels of a file the library has already looked at, else None."""
        try:
            st = os.stat(path)
            row = self.sidebar.service.cache.lookup(file_key(path, st.st_mtime, st.st_size))
        except (OSError, AttributeError):
            return None
        if row and row[1] and row[2]:
            return int(row[1]) * int(row[2])
        return None

    def _add_from_preview(self, paths):
        """Add from the library or Browse: a file playing in the preview carries on
        on the wall from where the preview is (others start as usual)."""
        tiles = self.preview.canvas.tiles
        start = {}
        if self.app_mode == browse.BROWSE and tiles and tiles[0].entry.kind == VIDEO:
            pos, _ = tiles[0].progress()
            if pos > 0.5:
                start[_path_key(tiles[0].entry.path)] = pos
        self.load(paths, start_at=start)

    def load(self, inputs, recursive: bool | None = None, target: Tile | None = None,
             start_at: dict | None = None, undo_label: str | None = None, record=True):
        """Add files, folders and playlists as tiles; the wall holds at most MAX_TILES.

        Videos, GIFs and images are added in the order given (folders in natural
        name order). Anything else, missing files, files already on the wall
        (unless duplicates are allowed) and files beyond the wall's room are
        left out and listed in one notice. ``recursive`` (default: the setting)
        includes the subfolders of folders. When the wall is full, a single
        file replaces ``target`` (the tile it was dropped on) or else the tile
        clicked next. ``start_at``: {path key: seconds} to start those files at.
        The tiles added are one undo step (``undo_label``, or "Added …"), unless
        ``record`` is False (a caller with its own step, such as opening a wall).
        """
        c = self.canvas
        c.cancel_pick()
        if recursive is None:
            recursive = self.cfg.recursive_folders
        was_empty = not c.tiles
        playlists = []
        entries: list[Entry] = []
        new_files: list[Entry] = []  # not from playlists: autoplay rules apply
        skipped = _Skipped()
        for item in inputs:
            path = local_path(str(item))
            if "://" in path:
                skipped.add("Only local files play", path)
                continue
            p = Path(path)
            name = p.name or path
            is_playlist = p.suffix.lower() in PLAYLIST_EXTENSIONS
            if not p.exists():
                skipped.add("Not found", name)
                continue
            if p.is_file() and not is_playlist and not is_media(p):
                skipped.add("Not a video, GIF or image", name)
                continue
            try:
                found, params = expand_inputs([path], recursive=recursive)
            except (OSError, ValueError, UnicodeError) as e:
                skipped.add("Could not open", f"{name} ({e})")
                continue
            if is_playlist:
                playlists.append(path)
                if params and was_empty:
                    self._playlist_params = params
            else:
                if p.is_dir() and not found:
                    skipped.add("No videos, GIFs or images in", name)
                for e in found:
                    e.start_random = self.cfg.start_random
                    at = (start_at or {}).get(_path_key(e.path))
                    if at:
                        e.position, e.start_random = at, False
                new_files += found
            entries += found
        # Playlists may name web addresses or files that are gone.
        complete = True  # every playlist entry makes it onto the wall
        usable = []
        for e in entries:
            if "://" in e.path:
                skipped.add("Only local files play", e.path)
            elif not os.path.isfile(e.path):
                skipped.add("Not found", Path(e.path).name)
            else:
                usable.append(e)
                continue
            complete = False
        entries = usable
        self._autoplay([e for e in entries if any(e is f for f in new_files)])
        if not self.cfg.allow_duplicates:
            seen = {_path_key(t.entry.path) for t in c.tiles}
            fresh = []
            for e in entries:
                key = _path_key(e.path)
                if key in seen:
                    at = (start_at or {}).get(key)
                    tile = next((t for t in c.tiles if _path_key(t.entry.path) == key), None)
                    if at and tile is not None:
                        # From Browse: the tile already there goes to the preview's point.
                        tile.seek_to(at, exact=True)
                        skipped.add("Already on the wall, now at the preview's point",
                                    Path(e.path).name)
                    else:
                        skipped.add("Already on the wall", Path(e.path).name)
                    complete = False
                else:
                    seen.add(key)
                    fresh.append(e)
            entries = fresh
        if self.cfg.one_at_a_time and entries:
            # "Open one file at a time" (plan 2.3, R20): like a single-file media
            # player, a new file takes the place of the current one.
            for e in entries[1:]:
                skipped.add("One file at a time is on. Not added", Path(e.path).name)
            complete = complete and len(entries) == 1
            current = target if target in c.tiles else c.current
            if current is None and c.tiles:
                current = c.tiles[0]
            if current is not None:
                self._replace(current, entries[0], skipped.text() if skipped else "",
                              quiet=True)
                return
            entries = entries[:1]
        replacement = None
        room = c.room
        if 0 < room and len(c.tiles) + len(entries) > FREE_TILES:
            # Past FREE_TILES the wall also has a resolution budget; sizes come
            # from the library's cache (unknown ones are checked once they load).
            fit = c.admit([self._known_pixels(e.path) for e in entries[:room]])
            if fit < min(room, len(entries)):
                complete = False
                for e in entries[fit:]:
                    skipped.add(f"{WALL_FULL_TEXT}. Not added", Path(e.path).name)
                entries = entries[:fit]
                room = fit
        if len(entries) > room:
            complete = False
            if room == 0 and len(entries) == 1:
                replacement, entries = entries[0], []
            else:
                reason = (f"The wall is full ({MAX_TILES} tiles); close a tile, or drop one "
                          "file on a tile to replace it. Not added" if room == 0 else
                          f"The wall holds {MAX_TILES} tiles. Not added")
                for e in entries[room:]:
                    skipped.add(reason, Path(e.path).name)
                entries = entries[:room]
        if replacement is not None:
            self._ask_replace(replacement, target, skipped.text() if skipped else "")
            return
        if skipped:
            self.toast(skipped.text(), NOTICE_MS)
        if not entries:
            if not skipped:
                self.toast("No videos, GIFs or images found")
            return
        opened_alone = was_empty and len(playlists) == 1 and len(inputs) == 1
        for path in playlists:
            # Ctrl+S saves back to a playlist only when it was opened on its own
            # (after merging it into other videos it would overwrite it with more)
            # and all of it is on the wall (else it would overwrite it with less).
            self._remember_playlist(path, save_target=opened_alone and complete)
        if opened_alone:
            # The playlist's own layout settings, on top of the defaults (a
            # GridPlayer playlist has none, so it opens with the defaults).
            saved = self._playlist_params.get(PLAYLIST_SETTINGS_KEY)
            self.cfg.use_defaults()
            self.cfg.apply_playlist_settings(saved)
            seed = saved.get("seed", 0) if isinstance(saved, dict) else 0
            self.canvas.set_seed(seed if isinstance(seed, int) and not isinstance(seed, bool) else 0)
            self._settings_changed()
        before = set(map(id, self.canvas.tiles))
        self.canvas.add_entries(entries)
        added = [t for t in self.canvas.tiles if id(t) not in before]
        if record and added:
            self._record_added(added, undo_label)

    def _record_added(self, tiles: list[Tile], label: str | None = None):
        """Adding tiles as one undo step: undo closes them, redo brings them back
        (where they were, at the same point)."""
        label = label or (f"Added “{tiles[0].title}”" if len(tiles) == 1
                          else f"Added {len(tiles)} videos")
        held = {"tiles": tiles, "states": []}

        def undo():
            held["states"] = self.canvas.remove_tiles(
                [t for t in held["tiles"] if t in self.canvas.tiles])

        def redo():
            held["tiles"] = self.canvas.restore_tiles(held["states"]) or []

        self.history.push(Step(label, undo, redo))

    def _ask_replace(self, entry: Entry, target: Tile | None, note: str = ""):
        """The wall is full: show ``entry`` in ``target``, or in the tile clicked next.

        ``note`` (what else the load left out) goes in the same notice.
        """
        if target is not None and target in self.canvas.tiles:
            self._replace(target, entry, note)
            return
        if note:
            self.toast(note, NOTICE_MS)
        else:
            self._toast.hide()  # an older notice would compete with the question
        self.canvas.begin_pick(
            f"The wall is full. Click the tile to replace with “{Path(entry.path).name}”"
            "  •  Esc cancels", lambda tile: self._replace(tile, entry))

    def _replace(self, tile: Tile, entry: Entry, note: str = "", quiet=False):
        """Show ``entry`` in ``tile``. ``quiet``: no "Replaced" notice (one file at
        a time, where replacing is simply how opening works)."""
        old = tile.title
        tile.entry.queue = list(entry.queue)  # a file put in by hand leaves the old queue
        if entry.queue:
            tile.set_end_action(NEXT)  # Play folder in a tile: go through the queue
        # (A position: Add from Browse carries on where the preview is.)
        start = entry.position if entry.position and not entry.start_random else 0.0
        self.canvas.replace_tile(tile, entry.path, start)
        text = "" if quiet else f"Replaced {old} with {Path(entry.path).name}"
        text = "\n".join(t for t in (text, note) if t)
        if text:
            self.toast(text, NOTICE_MS if note else 3500)

    def _remember_playlist(self, path: str, save_target=True):
        if save_target and Path(path).suffix.lower() == ".gpls":
            self._playlist_path = path
        self.cfg.add_recent(str(Path(path).resolve()))
        self.cfg.save()

    def _last_dir(self) -> str:
        last = self._store.get("last_dir")
        return last if isinstance(last, str) and last else str(Path.home())

    def _set_last_dir(self, folder: str):
        self._store["last_dir"] = folder
        settings_file.update_section("window", last_dir=folder)

    def open_files(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Open videos or playlist", self._last_dir(),
                                                VIDEO_FILTER)
        if files:
            self._set_last_dir(str(Path(files[0]).parent))
            self.load(files)

    def open_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Add folder (includes subfolders)",
                                                  self._last_dir())
        if folder:
            self._set_last_dir(folder)
            self.load([folder], recursive=True)  # the menu item says "with subfolders"

    def open_playlist(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open playlist", self._last_dir(),
                                              PLAYLIST_FILTER)
        if path:
            self.open_playlist_path(path)

    def open_playlist_path(self, path: str):
        if self.canvas.tiles:
            answer = QMessageBox.question(
                self, "Open playlist", "Replace the videos that are open now?",
                QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel, QMessageBox.Yes)
            if answer == QMessageBox.Cancel:
                return
            if answer == QMessageBox.Yes:
                self.canvas.clear()
        self.load([path])

    def save_playlist(self, ask=False):
        if not self.canvas.tiles:
            self.toast("Nothing to save")
            return
        path = self._playlist_path
        if ask or not path:
            start = path or str(Path(self._last_dir()) / "mosaic.gpls")
            path, _ = QFileDialog.getSaveFileName(self, "Save playlist", start,
                                                  "GridPlayer playlist (*.gpls)")
            if not path:
                return
            if not path.endswith(".gpls"):
                path += ".gpls"
        self.canvas.snapshot_positions()
        self._playlist_params[PLAYLIST_SETTINGS_KEY] = {**self.cfg.playlist_settings(),
                                                        "seed": self.canvas.layout_seed}
        write_gpls(path, Playlist(self.canvas.entries(), self._playlist_params),
                   save_positions=self.cfg.save_positions, save_paused=self.cfg.save_paused)
        self._remember_playlist(path)
        self.toast(f"Saved {Path(path).name}")

    # --- saved walls ---------------------------------------------------------------

    def _sync_walls(self):
        self.sidebar.set_walls(walls.list_walls())

    def wall_action(self, action: str, path: str):
        """The library's Saved walls: open | save | update | rename | delete."""
        {"open": lambda: self.open_wall(path), "save": lambda: self.save_wall(),
         "update": lambda: self.save_wall(path), "rename": lambda: self.rename_wall(path),
         "delete": lambda: self.delete_wall(path)}.get(action, lambda: None)()

    def _wall_playlist(self) -> Playlist:
        """The wall as it is: files, each tile's settings and position, layout."""
        self.canvas.snapshot_positions()
        params = dict(self._playlist_params)
        params[PLAYLIST_SETTINGS_KEY] = {**self.cfg.playlist_settings(),
                                         "seed": self.canvas.layout_seed}
        return Playlist(self.canvas.entries(), params)

    def save_wall(self, path: str | None = None):
        """Save the wall under a name (asked), or into the saved wall ``path``."""
        if not self.canvas.tiles:
            self.toast("Nothing on the wall to save yet.", 3000)
            return
        if path is None:
            n = len(walls.list_walls()) + 1
            name, ok = self._ask_name("Save wall", "Name:", f"Wall {n}")
            if not ok:
                return
            try:
                path = walls.path_for(name)
            except fileops.OperationError as e:
                self.toast(f"Can't use that name: {e}.", NOTICE_MS)
                return
            if os.path.exists(path) and QMessageBox.question(
                    self, "Save wall", f"Replace the saved wall “{walls.name_of(path)}”?",
                    QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel) != QMessageBox.Yes:
                return
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            write_gpls(path, self._wall_playlist(), save_positions=True,
                       save_paused=self.cfg.save_paused)
        except OSError as e:
            self.toast(f"Couldn't save the wall: {e}", NOTICE_MS)
            return
        self._sync_walls()
        self.toast(f"Saved the wall as “{walls.name_of(path)}”.", 3000)

    def open_wall(self, path: str):
        """Put a saved wall back (it replaces the wall; one undo step brings the
        previous wall and its layout settings back)."""
        if not os.path.isfile(path):
            self.toast(f"“{walls.name_of(path)}” is no longer saved.", 3000)
            self._sync_walls()
            return
        if self.app_mode == browse.BROWSE:
            self.set_app_mode(browse.PLAYBACK)
        name = walls.name_of(path)
        before: dict = {}

        def do():  # (also the redo)
            before.update(states=self.canvas.remove_tiles(list(self.canvas.tiles)),
                          settings=self.cfg.playlist_settings(), seed=self.canvas.layout_seed,
                          params=dict(self._playlist_params), path=self._playlist_path)
            self._playlist_path, self._playlist_params = None, {}
            self.load([path], record=False)  # an empty wall and one playlist: its settings too
            self._playlist_path = None  # (a saved wall updates from its own menu)

        def undo():
            self.canvas.remove_tiles(list(self.canvas.tiles))
            self.cfg.use_defaults()
            self.cfg.apply_playlist_settings(before["settings"])
            self.canvas.set_seed(before["seed"])
            self._playlist_params, self._playlist_path = before["params"], before["path"]
            self._settings_changed()
            self.canvas.restore_tiles(before["states"])

        do()
        self.history.push(Step(f"Opened the wall “{name}”", undo, do))
        self.toast(f"Opened the wall “{name}”.", 3000, action=("Undo", self.undo))

    def rename_wall(self, path: str):
        old = walls.name_of(path)
        name, ok = self._ask_name("Rename wall", "Name:", old)
        if not ok or name.strip() == old:
            return
        try:
            walls.rename(path, name)
        except (fileops.OperationError, OSError) as e:
            self.toast(f"Can't rename “{old}”: {e}.", NOTICE_MS)
            return
        self._sync_walls()

    def delete_wall(self, path: str):
        """To the Recycle Bin (it can be put back from there)."""
        reason = trash.recycle(path)
        if reason:
            self.toast(f"Couldn't delete “{walls.name_of(path)}”: {reason}.", NOTICE_MS)
            return
        self._sync_walls()
        self.toast(f"Deleted the saved wall “{walls.name_of(path)}” (it is in the Recycle Bin).",
                   NOTICE_MS)

    # --- last session (plan 2.8) ----------------------------------------------

    def _session_changed(self):
        if self._session_ready:
            self._save_session_timer.start()

    def save_session(self):
        """Keep the wall (files, per-tile volume and mute, positions if that
        setting is on, layout settings) in settings.json for the next start."""
        if not self._session_ready:
            return
        self._save_session_timer.stop()
        self.canvas.snapshot_positions()
        params = dict(self._playlist_params)
        params[PLAYLIST_SETTINGS_KEY] = {**self.cfg.playlist_settings(),
                                         "seed": self.canvas.layout_seed}
        data = session_to_dict(Playlist(self.canvas.entries(), params),
                               save_positions=self.cfg.save_positions,
                               save_paused=self.cfg.save_paused)
        data["playlist_path"] = self._playlist_path
        settings_file.write_section("session", data)

    def restore_session(self, restore=True) -> int:
        """Bring back the wall as it was closed; returns the number of tiles.

        Files that are gone come back as tiles that say "file not found", so
        nothing disappears without notice; close them like any tile.
        ``restore=False``: start empty (the saved session is replaced on the next save).
        """
        self._session_ready = True
        if not restore or self.canvas.tiles:
            return 0
        data = settings_file.section("session")
        playlist = session_from_dict(data)
        entries = playlist.entries[:MAX_TILES]
        if not entries:
            return 0
        self._playlist_params = playlist.params
        path = data.get("playlist_path")
        self._playlist_path = path if isinstance(path, str) and path else None
        saved = playlist.params.get(PLAYLIST_SETTINGS_KEY)
        self.cfg.use_defaults()
        self.cfg.apply_playlist_settings(saved)
        seed = saved.get("seed", 0) if isinstance(saved, dict) else 0
        self.canvas.set_seed(seed if isinstance(seed, int) and not isinstance(seed, bool) else 0)
        self._settings_changed()
        self.canvas.add_entries(entries, keep_missing=True)
        missing = sum(1 for e in entries if not os.path.isfile(e.path))
        if missing:
            self.toast(f"{missing} file{'s' * (missing > 1)} from the last session "
                       f"{'were' if missing > 1 else 'was'} not found: shown as "
                       "“file not found” tiles (close each one with its X or the Del key).", NOTICE_MS)
        return len(entries)

    def close_all(self):
        """File > New: an empty wall (undoable: Ctrl+Z brings the tiles back)."""
        self._remove_with_undo(list(self.canvas.tiles), "Cleared the wall")
        self._playlist_path = None
        self._playlist_params = {}
        if not self.cfg.is_default() or self.canvas.layout_seed:
            self.cfg.use_defaults()  # the closed playlist's settings go with it
            self.canvas.set_seed(0)
            self._settings_changed()

    # --- removing, undo, deleting (plan 2.10) ---------------------------------------

    def remove_tiles(self, tiles: list[Tile]):
        """Close tiles (X, Del, the menus); a notice offers Undo, as does Ctrl+Z."""
        tiles = [t for t in tiles if t in self.canvas.tiles]
        if not tiles:
            return
        label = (f"Removed “{tiles[0].title}”" if len(tiles) == 1
                 else f"Removed {len(tiles)} tiles")
        self._remove_with_undo(tiles, label)

    def _remove_with_undo(self, tiles: list[Tile], label: str):
        states = self.canvas.remove_tiles(tiles)
        if not states:
            return
        held = {"states": states, "ids": {s.entry.id for s in states}}

        def undo():
            made = self.canvas.restore_tiles(held["states"])
            held["ids"] = {t.entry.id for t in made}

        def redo():
            again = [t for t in self.canvas.tiles if t.entry.id in held["ids"]]
            held["states"] = self.canvas.remove_tiles(again)

        self.history.push(Step(label, undo, redo))
        self.toast(f"{label}.", NOTICE_MS, action=("Undo", self.undo))

    def _remove_path_from_wall(self, path: str):
        key = os.path.normcase(os.path.abspath(path))
        self.remove_tiles([t for t in self.canvas.tiles
                           if os.path.normcase(os.path.abspath(t.entry.path)) == key])

    def remove_targets(self):
        """Del: the selected tiles, else the current one."""
        self.remove_tiles(self.canvas.targets)

    def remove_others(self, keep: Tile):
        others = [t for t in self.canvas.tiles if t is not keep]
        if others:
            self._remove_with_undo(others, f"Removed {len(others)} other tile"
                                           f"{'s' * (len(others) > 1)}")

    def clear_all(self):
        """Clear all (footer, menus, Ctrl+Shift+Del): asks first above 3 tiles; undoable."""
        n = len(self.canvas.tiles)
        if not n:
            return
        if n > 3:
            box = QMessageBox(QMessageBox.Question, "Clear all",
                              f"Close all {n} tiles?\n\nCtrl+Z brings them back.",
                              QMessageBox.Yes | QMessageBox.Cancel, self)
            box.setDefaultButton(QMessageBox.Cancel)
            if box.exec() != QMessageBox.Yes:
                return
        self.close_all()

    def select_all(self):
        """Ctrl+A: every tile (in the library's views, its files: they take the key first)."""
        self.canvas.select_all()

    def undo(self):
        if self._job is not None or self._send_starting:
            self.toast("Wait for the files being moved first.", 2500)
            return
        step = self.history.undo()
        self.toast(f"Undone: {step.label}" if step else "Nothing to undo", 2500)

    def redo(self):
        if self._job is not None or self._send_starting:
            self.toast("Wait for the files being moved first.", 2500)
            return
        step = self.history.redo()
        self.toast(f"Redone: {step.label}" if step else "Nothing to redo", 2500)

    def _update_undo_actions(self):
        self.undo_action.setText(f"Undo {self.history.undo_label()}".strip()
                                 if self.history.can_undo() else "Undo")
        self.undo_action.setEnabled(self.history.can_undo())
        self.redo_action.setText(f"Redo {self.history.redo_label()}".strip()
                                 if self.history.can_redo() else "Redo")
        self.redo_action.setEnabled(self.history.can_redo())

    def _sync_disk_delete(self):
        on = self.cfg.allow_disk_delete
        self.disk_delete_action.setVisible(on)
        self.disk_delete_action.setEnabled(on)  # a hidden action's key still works otherwise
        self.disk_delete_separator.setVisible(on)
        self.sidebar.set_disk_delete(on)
        self.details_panel.set_disk_delete(on)

    def delete_targets_from_disk(self):
        if self.cfg.allow_disk_delete:
            self.delete_from_disk([t.entry.path for t in self.canvas.targets])

    def _opened_paths(self) -> set[str]:
        """Files the app shows: on the wall, in Browse's preview, or listed in
        either library pane (played or not). Only these can be deleted."""
        paths = {t.entry.path for t in self.canvas.tiles + self.preview.canvas.tiles}
        paths |= set(self.sidebar.shown_paths())
        pane = self.sidebar.pane
        if pane is not None and shiboken6.isValid(pane) and pane.isVisible():
            paths |= set(pane.shown_paths())
        return {os.path.normcase(os.path.abspath(p)) for p in paths if "://" not in p}

    def delete_files(self, paths: list[str]):
        """The Delete buttons (ring, Details panel, Browse): while deleting is off
        in Settings, ask to turn it on first; then the usual confirmation."""
        if not paths:
            return
        if not self.cfg.allow_disk_delete:
            answer = QMessageBox.question(
                self, "Delete file",
                "Deleting files is turned off. Turn it on?\n\nFiles go to the Recycle Bin, "
                "and the app always asks before deleting. (Settings > Interface turns it "
                "off again.)", QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                return
            self.cfg.allow_disk_delete = True
            self.cfg.save()
            self._sync_disk_delete()
        self.delete_from_disk(paths)

    def delete_from_disk(self, paths: list[str]):
        """Send files to the Recycle Bin (opt-in; plan 2.10 B). Always asks first
        (unless "don't ask again" this session); removes their tiles; a file that
        can't be recycled keeps its tile and says why."""
        if not self.cfg.allow_disk_delete or not paths:
            return
        paths = list(dict.fromkeys(paths))
        opened = self._opened_paths()
        refused = [(p, trash.check(p, opened)) for p in paths]
        allowed = [p for p, why in refused if why is None]
        refused = [(p, why) for p, why in refused if why is not None]
        if not allowed:
            self.toast("Not deleted:\n" + "\n".join(
                f"{os.path.basename(p)}: {why}" for p, why in refused), NOTICE_MS)
            return
        if self._ask_before_disk_delete or len(allowed) > trash.BATCH_CONFIRM:
            if not self._confirm_disk_delete(allowed, refused):
                return
        if len(allowed) > trash.BATCH_CONFIRM:
            answer = QMessageBox.warning(
                self, "Delete many files",
                f"This sends {len(allowed)} files to the Recycle Bin at once. Are you sure?",
                QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
            if answer != QMessageBox.Yes:
                return
        # Windows won't recycle a file that is open: its tiles let go first (in
        # Next mode they show the next file; plan 2.13).
        after = self._browse_next_after(allowed)  # (before the preview lets go)
        states, advanced = self._free_files(allowed)
        self._after_release([t for t, _ in advanced],
                            lambda: self._recycle(allowed, refused, states, advanced, after))

    def _browse_next_after(self, paths):
        """Browse, deleting the file it shows: (the library pane, the file to show
        next): the one after it in that pane's list that isn't going too, else
        the one before. None otherwise."""
        if self.app_mode != browse.BROWSE or not self.preview.path:
            return None
        shown = _key(self.preview.path)
        going = {_key(p) for p in paths}
        if shown not in going:
            return None
        panes = [self.sidebar.active, self.sidebar, self.sidebar.pane]
        for pane in dict.fromkeys(p for p in panes if p is not None):
            rows = [i.path for i in pane.model.rows if i.kind != LIBRARY_FOLDER]
            keys = [_key(p) for p in rows]
            if shown not in keys:
                continue
            at = keys.index(shown)
            for i in [*range(at + 1, len(rows)), *range(at - 1, -1, -1)]:
                if keys[i] not in going:
                    return pane, rows[i], shown
            return None
        return None

    def _recycle(self, allowed, refused, states, advanced, after=None, record=None):
        """Send the files to the Recycle Bin. Those found there afterwards are one
        undo step (Ctrl+Z puts them back, and their tiles); ``record`` is that
        step's when it is being redone."""
        failed, kept = [], []
        for p in allowed:
            entry, why = trash.recycle_kept(p)
            if why is not None:
                failed.append((p, why))
            elif entry is not None:
                kept.append(entry)
        if failed:
            keys_failed = {os.path.normcase(os.path.abspath(p)) for p, _ in failed}
            self.canvas.restore_tiles(
                [s for s in states
                 if os.path.normcase(os.path.abspath(s.entry.path)) in keys_failed])
            self._put_back_advanced(advanced, keys_failed)
        done = len(allowed) - len(failed)
        lines = []
        if done:
            lines.append(f"Sent {done} file{'s' * (done > 1)} to the Recycle Bin"
                         + (" (Ctrl+Z puts it back)." if kept else "."))
        lost = done - len(kept)
        if lost:
            them = "it" if lost == 1 else "them"
            lines.append(f"{lost} couldn't be found in the Recycle Bin afterwards: Ctrl+Z "
                         f"can't put {them} back (look for {them} there in Explorer).")
        lines += [f"Not deleted: {os.path.basename(p)}: {why}" for p, why in failed + refused]
        if kept:
            keys = {_key(k.path) for k in kept}
            if record is None:
                record = SimpleNamespace()
                label = (f"Deleted “{os.path.basename(kept[0].path)}”" if len(kept) == 1
                         else f"Deleted {len(kept)} files")
                self.history.push(Step(label, lambda: self._restore_deleted(record),
                                       lambda: self._delete_again(record)))
            record.kept = kept
            record.states = [s for s in states if _key(s.entry.path) in keys]
            record.advanced = [(t, old) for t, old in advanced if _key(old) in keys]
        self.toast("\n".join(lines), NOTICE_MS, action=("Undo", self.undo) if kept else None)
        if after is not None and self.app_mode == browse.BROWSE:
            pane, following, shown = after  # Browse: the next file, once the list has it
            if shown not in {_key(p) for p, _ in failed}:
                pane._select_next = following
        self.sidebar.files_changed()

    def _restore_deleted(self, record):
        """Undo a delete: the files come back from the Recycle Bin to where they
        were, and so do their tiles."""
        back, bad = [], []
        for k in record.kept:
            why = trash.restore(k)
            if why is None:
                back.append(k)
            else:
                bad.append((k, why))
        keys = {_key(k.path) for k in back}
        states = [s for s in record.states if _key(s.entry.path) in keys]
        if states:
            self.canvas.restore_tiles(states)
        self._put_back_advanced(record.advanced, keys)
        record.restored = [k.path for k in back]
        self.sidebar.files_changed()
        if len(back) == 1:
            self.sidebar.select_after_listing(back[0].path)
        lines = ([f"Put back {len(back)} file{'s' * (len(back) != 1)} from the Recycle Bin."]
                 if back else [])
        lines += [f"Couldn't put back {os.path.basename(k.path)}: {why}" for k, why in bad]
        text = "\n".join(lines)  # (after Undo's own "Undone: …", not hidden by it)
        QTimer.singleShot(0, lambda: self.toast(text, NOTICE_MS))

    def _delete_again(self, record):
        """Redo a delete that was undone: the same files to the Recycle Bin again."""
        paths = [p for p in getattr(record, "restored", [])
                 if os.path.isfile(fileops.long_path(p))]
        record.kept, record.states, record.advanced = [], [], []
        if not paths:
            self.toast("Nothing to delete again: the files are gone.", NOTICE_MS)
            return
        after = self._browse_next_after(paths)
        states, advanced = self._free_files(paths)
        self._after_release([t for t, _ in advanced],
                            lambda: self._recycle(paths, [], states, advanced, after, record))

    def _confirm_disk_delete(self, paths: list[str], refused) -> bool:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("Delete file" if len(paths) == 1 else "Delete files")
        listed = "\n\n".join(trash.file_info(p) for p in paths[:10])
        more = f"\n\n… and {len(paths) - 10} more" if len(paths) > 10 else ""
        skipped = ("\n\nNot deleted (" + "; ".join(
            f"{os.path.basename(p)}: {why}" for p, why in refused) + ")") if refused else ""
        box.setText(f"Send {'this file' if len(paths) == 1 else f'these {len(paths)} files'} "
                    "to the Recycle Bin?")
        box.setInformativeText(
            f"{listed}{more}{skipped}\n\nCtrl+Z puts it back from the Recycle Bin.")
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.Cancel)
        box.setDefaultButton(QMessageBox.Cancel)
        box.button(QMessageBox.Yes).setText("Delete")
        again = QCheckBox("Don't ask again until I close the app")
        box.setCheckBox(again)
        if box.exec() != QMessageBox.Yes:
            return False
        if again.isChecked():
            self._ask_before_disk_delete = False
        return True

    # --- send to folder (plan 2.11) --------------------------------------------------

    def _sync_send(self):
        chips = self.destinations[:3] if self.cfg.send_chips else []
        self.canvas.chips = [(d.label, d.color) for d in chips]
        self.sidebar.set_destinations([(d.label, d.color, d.path) for d in self.destinations])
        self.details_panel.set_destinations(
            [(d.label, d.color, d.path, d.problem()) for d in self.destinations])
        self.canvas.update()

    def _mouse_pos(self) -> QPoint:
        return QCursor.pos()  # (tests give their own)

    def _under_mouse(self, widget) -> bool:
        return (widget is not None and widget.isVisible()
                and widget.rect().contains(widget.mapFromGlobal(self._mouse_pos())))

    def _send_paths_now(self) -> list[str]:
        """What T, Ctrl+P, Move to and Copy to act on: what the mouse is over
        (the library's selected files, or the video: the wall's selected or
        current tiles, Browse's preview); away from both, the library's
        selection when it has the keyboard, else the tiles."""
        on = self._active_canvas()
        tiles = [t.entry.path for t in on.targets if "://" not in t.entry.path]
        pane = self.sidebar.pane
        for lib in (self.sidebar, pane if pane is not None and shiboken6.isValid(pane) else None):
            if self._under_mouse(lib):
                return lib.selected_paths()
        if self._under_mouse(on):
            return tiles
        return self.sidebar.library_selection() or tiles

    def _fill_send_menu(self, menu: QMenu, paths, copy: bool):
        """``paths``: a callable giving the files, asked when an item is chosen."""
        menu.clear()
        for i, dest in enumerate(self.destinations):
            problem = self.dest_status.problem(dest)  # (never waits on a slow drive)
            keys = (f"\tCtrl+{'Shift+' if copy else ''}{i + 1}"
                    if i < destinations.MAX_HOTKEYS else "")
            act = menu.addAction(sendto.swatch(dest.color, warn=bool(problem)),
                                 f"{dest.label}{keys}",
                                 lambda i=i: self.send_paths(paths(), i, copy))
            act.setToolTip(problem or "")
        menu.setToolTipsVisible(True)
        sendto.add_folder_sections(
            menu, destinations.recent_folders(self.recent_moves), self._favorite_folders(),
            [d.path for d in self.destinations],
            lambda folder: self.move_into_folder(paths(), folder, copy))
        if self.destinations or menu.actions():
            menu.addSeparator()
        menu.addAction("Manage destinations…", self.manage_destinations)
        menu.addAction("Recent moves…", self.show_recent_moves)

    def _favorite_folders(self) -> list[str]:
        return [p for p in self.cfg.library_pinned if os.path.isdir(p)]

    def _move_menu_at(self, tiles: list[Tile], where):
        """The tile bar's Move button: a menu of destinations (Shift: copy)."""
        paths = [t.entry.path for t in tiles if "://" not in t.entry.path]
        menu = QMenu(self)
        self._fill_send_menu(menu, lambda: paths, False)
        if self.destinations:
            self._fill_send_menu(menu.addMenu("Copy to"), lambda: paths, True)
        menu.exec(where)

    def manage_destinations(self):
        dlg = sendto.DestinationsDialog(self.destinations, self)
        if dlg.exec() == QDialog.Accepted:
            self.destinations = dlg.items
            destinations.save(self.destinations)
            self._sync_send()

    def show_recent_moves(self):
        dlg = sendto.RecentMovesDialog(self.recent_moves, self)
        if dlg.exec() == QDialog.Accepted and dlg.chosen:
            self._undo_moves(dlg.chosen)

    def send_targets(self, index: int, copy: bool):
        """Ctrl+1…9 (move), Ctrl+Shift+1…9 (copy)."""
        self.send_paths(self._send_paths_now(), index, copy)

    def send_paths(self, paths: list[str], index: int, copy: bool, dest=None):
        """Move or copy files to destination ``index`` in the background; tiles
        showing a moved file close first (Windows won't move an open file). Asked
        for while another move runs, it waits its turn (it was refused before: a
        drop during a slow move did nothing)."""
        if self._job is not None or self._send_starting:
            self._send_queue.append((list(paths), index, copy, dest))
            log.info("move waits for the one running (%d waiting)", len(self._send_queue))
            self.toast("It moves next, after the files being moved now.", 2500)
            return
        if dest is None and not 0 <= index < len(self.destinations):
            self.toast(f"There is no destination {index + 1}: add folders in "
                       "Edit > Move to > Manage destinations.", NOTICE_MS)
            return
        dest = dest or self.destinations[index]
        problem = dest.problem()
        if problem:
            self.toast(f"Can't use “{dest.label}”: {problem}.", NOTICE_MS)
            return
        paths = list(dict.fromkeys(p for p in paths if p and "://" not in p))
        notes = [f"{os.path.basename(p)} is already in “{dest.label}”."
                 for p in paths if fileops.same_folder(p, dest.path)]
        paths = [p for p in paths if not fileops.same_folder(p, dest.path)]
        notes += [f"{os.path.basename(p)}: the file is gone." for p in paths
                  if not os.path.exists(fileops.long_path(p))]
        paths = [p for p in paths if os.path.exists(fileops.long_path(p))]  # files, folders
        if not paths:
            self.toast("\n".join(notes) or "Nothing to move.", NOTICE_MS)
            return
        verb = "Copy" if copy else "Move"
        if len(paths) > trash.BATCH_CONFIRM:
            answer = QMessageBox.question(
                self, f"{verb} files", f"{verb} {len(paths)} files to “{dest.label}”?\n\n"
                f"{dest.path}", QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
            if answer != QMessageBox.Yes:
                return
        policies, every = {}, None
        # (A folder whose name is taken goes in as "Name (2)": never merged or replaced.)
        clashes = [p for p in paths if not os.path.isdir(fileops.long_path(p))
                   and os.path.exists(fileops.long_path(
                       os.path.join(dest.path, os.path.basename(p))))]
        for n, p in enumerate(clashes):
            if every is None:
                policy, apply_all = sendto.ask_collision(self, os.path.basename(p), dest.path,
                                                         more=n < len(clashes) - 1)
                if policy is None:
                    return
                if apply_all:
                    every = policy
            policies[p] = every or policy
        states, advanced = ([], []) if copy else self._free_files(paths)
        options = (self.cfg.move_sidecars, self.cfg.verify_mb * 1024 * 1024)
        folder = dest.path
        tasks = [(os.path.basename(p),
                  lambda progress, p=p: fileops.send(p, folder, copy,
                                                     policies.get(p, fileops.KEEP_BOTH),
                                                     options[0], progress, options[1]))
                 for p in paths]
        self._send_starting = True

        def start():
            self._send_starting = False
            self._run_job(tasks, "Copying" if copy else "Moving",
                          lambda results: self._send_done(paths, results, states, dest, copy,
                                                          notes, advanced))
        self._after_release([t for t, _ in advanced], start)

    def _next_send(self):
        """A file job ended: the next move that was waiting for it, if any. (One that
        ends without starting a job, its file gone say, hands on to the one after.)"""
        while self._send_queue and self._job is None and not self._send_starting:
            self.send_paths(*self._send_queue.pop(0))

    def _free_files(self, paths) -> tuple[list, list]:
        """Before moving or deleting files: their tiles let go of them. A tile in
        Next mode shows its next file (plan 2.13, "after move/delete in a queue");
        the others close. Returns (closed TileStates, [(tile, old path)])."""
        advanced = []
        exact = {_key(p) for p in paths}
        folders = [p for p in paths if os.path.isdir(fileops.long_path(p))]
        if folders:
            self.sidebar.let_go_of(folders)  # (Windows won't move a watched folder)
        if self.cfg.advance_after_move:
            for t in self._tiles_showing(paths):
                # (a tile in a moved folder closes: its next file is going too)
                if t.end_action == NEXT and _key(t.entry.path) in exact:
                    following = self.canvas.next_for(t, 1, skip=paths)
                    if following is not None:
                        advanced.append((t, t.entry.path))
                        self.canvas.replace_tile(t, following)
        moved_on = {id(t) for t, _ in advanced}
        closing = [t for t in self._tiles_showing(paths) if id(t) not in moved_on]
        self._preview_let_go = None
        if self.preview.path and any(_within(_key(self.preview.path), k)
                                     for k in {_key(p) for p in paths}):
            self._preview_let_go = self.preview.path
            self.preview.show_file("")  # Browse's preview lets go of it too
        return self.canvas.remove_tiles(closing), advanced

    def _after_release(self, tiles, then, waited=0):
        """Run ``then`` once these tiles' players have closed their old file (the
        new one is showing), or after 2 s."""
        busy = [t for t in tiles if t in self.canvas.tiles and t._switch_started is not None
                and not t._restarted and not t.error]
        if not busy or waited >= 2000:
            then()
            return
        QTimer.singleShot(20, lambda: self._after_release(busy, then, waited + 20))

    def _tiles_showing(self, paths) -> list[Tile]:
        """Tiles showing one of ``paths``, or a file in one of them (a folder)."""
        keys = {_key(p) for p in paths}
        return [t for t in self.canvas.tiles
                if any(_within(_key(t.entry.path), k) for k in keys)]

    def _run_job(self, work, verb: str, on_done):
        job = self._job = sendto.Worker(work, self)
        count = len(work)
        task = tasks.Task(verb, count, name=work[0][0] if work else "", cancel=job.cancel)
        self.tasks.insert(0, task)
        self._show_task(task)

        def progress(i, n, fraction, name):
            if job.cancelled or self._job is not job:
                return
            task.index, task.count, task.fraction, task.name = i, n, fraction, name
            self._show_task(task)

        def done(results):
            self._job = None
            task.cancel = None
            failed = [r for r in results if isinstance(r, str) and r != "cancelled"]
            ok = sum(1 for r in results if not isinstance(r, str))
            task.state = (tasks.CANCELLED if job.cancelled else tasks.FAILED if failed and not ok
                          else tasks.DONE)
            past = {"Copying": "Copied", "Moving": "Moved", "Putting back": "Put back"}.get(
                verb, "Done:")
            task.summary = (f"{past} {ok} file{'s' * (ok != 1)}"
                            + (f", {len(failed)} failed" if failed else "")
                            + (" (cancelled)" if job.cancelled else ""))
            task.fraction = 1.0
            del self.tasks[tasks.KEEP:]
            self._task_finished()
            self.sidebar.files_changed()  # moved files leave their old folder's list
            try:
                on_done(results)
            finally:
                QTimer.singleShot(0, self._next_send)  # moves that waited for this one

        job.progress.connect(progress)
        job.done.connect(done)
        if count:
            job.start()
        else:
            done([])

    # --- file tasks: the card and the footer's Tasks list ------------------------------

    def _show_task(self, task):
        """A task started or moved on. Several can run at once (moves, clips): the
        footer's ring shows them together, the card keeps showing the one it
        shows until that one ends, with how many more are running."""
        running = [t for t in self.tasks if t.state == tasks.RUNNING]
        self.footer.set_tasks(sum(t.fraction for t in running) / len(running) if running
                              else task.fraction)
        shown = self._card_task
        if shown is None or shown.state != tasks.RUNNING or shown not in self.tasks:
            shown = self._card_task = task
        if self._tasks_minimized:
            return
        self.task_card.show_task(shown, max(0, len(running) - 1))
        self._place_task_card()
        self.task_card.show()
        self.task_card.raise_()

    def _place_task_card(self):
        card, foot = self.task_card, self.footer
        top = foot.mapTo(self, QPoint(0, 0)).y() if foot.isVisible() else self.height()
        card.move(self.width() - card.width() - 16, top - card.height() - 12)

    def _running_task(self):
        return next((t for t in self.tasks if t.state == tasks.RUNNING), None)

    def _task_finished(self):
        """A task ended: the card goes on to another running one, or goes."""
        running = self._running_task()
        if running is None:
            self._card_task = None
            self.task_card.hide()
            self.footer.set_tasks(-1)
        else:
            self._card_task = running
            self._show_task(running)

    def set_tasks_minimized(self, on: bool):
        """Minimized: the card goes into the footer's Tasks button (and stays there
        for the next tasks until you show it again)."""
        self._tasks_minimized = on
        running = self._running_task()
        if on or running is None:
            self.task_card.hide()
        else:
            self._show_task(running)

    def cancel_task(self):
        """The card's Cancel: the task it shows."""
        shown = self._card_task
        running = (shown if shown is not None and shown.state == tasks.RUNNING
                   else self._running_task())
        if running is not None and running.cancel is not None:
            running.cancel()

    def tasks_menu(self) -> QMenu:
        """The footer's Tasks button: the running task (show it, cancel it), then
        the finished ones, newest first."""
        menu = QMenu(self)
        running = [t for t in self.tasks if t.state == tasks.RUNNING]
        for t in running:  # (each running task, with its own Cancel)
            menu.addAction(t.line(), lambda t=t: self._show_card_for(t))
            act = menu.addAction(theme.icon("x", theme.DANGER), "Cancel",
                                 lambda t=t: t.cancel and t.cancel())
            act.setEnabled(t.cancel is not None)
        finished = [t for t in self.tasks if t.state != tasks.RUNNING]
        if finished:
            if running:
                menu.addSeparator()
            for t in finished:
                act = menu.addAction(theme.icon("check" if t.state == tasks.DONE else "x",
                                                theme.MUTED), t.line())
                act.setEnabled(False)
            menu.addSeparator()
            menu.addAction("Clear finished", self.clear_finished_tasks)
        return menu

    def _show_card_for(self, task):
        self._card_task = task
        self.set_tasks_minimized(False)

    def show_tasks_menu(self):
        menu = self.tasks_menu()
        r = self.footer.controls().get("tasks")
        if r is None:
            return
        at = self.footer.mapToGlobal(r.topRight().toPoint())
        size = menu.sizeHint()
        menu.exec(at - QPoint(size.width(), size.height() + 4))  # above the button

    def clear_finished_tasks(self):
        self.tasks = [t for t in self.tasks if t.state == tasks.RUNNING]
        running = self._running_task()
        self.footer.set_tasks(running.fraction if running is not None else None)

    def _place_tiles(self, states, new_paths: dict, follow: bool) -> list:
        """After files moved: tiles whose file didn't move come back where they
        were; those whose file moved come back at the new place when ``follow``.
        Returns the states left off the wall (undo brings them back)."""
        back, left = [], []
        for s in states:
            new = _follow(s.entry.path, new_paths)
            if new is None:
                back.append(s)
            elif follow:
                s.entry.path = new
                back.append(s)
            else:
                left.append(s)
        if back:
            self.canvas.restore_tiles(back)
        return left

    def rename_file(self, path: str):
        """The library's Rename (F2): a new name for one file, in its folder. Its
        tiles close and come back on the renamed file; tags, playlists and
        subtitle files follow; undoable like a move."""
        if self._job is not None:
            self.toast("Wait for the files being moved first.", 2500)
            return
        if os.path.isdir(fileops.long_path(path)):
            self.rename_folder(path)
            return
        old = os.path.basename(path)
        if not os.path.isfile(fileops.long_path(path)):
            self.toast(f"{old}: the file is gone.", NOTICE_MS)
            return
        name, ok = self._ask_name("Rename", "New name:", old)
        if not ok or name.strip() == old:
            return
        try:
            target = fileops.rename_target(path, name)
        except fileops.OperationError as e:
            self.toast(f"Can't rename “{old}”: {e}.", NOTICE_MS)
            return
        if _key(target) == _key(path) and os.path.basename(target) == old:
            return
        closed = self.canvas.remove_tiles(self._tiles_showing([path]))
        if self.preview.path and _key(self.preview.path) == _key(path):
            self.preview.show_file("")  # Browse's preview lets go of it too
        self._run_job([(old, lambda progress: fileops.rename(path, target, progress))],
                      "Renaming", lambda results: self._rename_done(path, results, closed))

    def rename_folder(self, path: str):
        """Rename a folder (Places' or the library's Rename): tiles of files in it
        close and come back from the renamed folder; tags, playlists, favorites,
        library folders, destinations and the panes follow; undoable."""
        old = os.path.basename(path.rstrip("\\/")) or path
        name, ok = self._ask_name("Rename folder", "New name:", old, select=True)
        if not ok or name.strip() == old:
            return
        try:
            target = fileops.rename_folder_target(path, name)
        except fileops.OperationError as e:
            self.toast(f"Can't rename “{old}”: {e}.", NOTICE_MS)
            return
        if os.path.basename(target) == old:
            return
        closed, _advanced = self._free_files([path])
        self._run_job([(old, lambda progress: fileops.rename_folder(path, target, progress))],
                      "Renaming", lambda results: self._rename_done(path, results, closed))

    def _follow_folder_settings(self, folders: dict) -> bool:
        """Folders moved or renamed (key of the old place -> new path): library
        folders, favorites and destinations in them follow. True if any did."""
        changed = False

        def follow(paths):
            nonlocal changed
            out = []
            for p in paths:
                new = _follow(p, folders)
                changed |= new is not None
                out.append(new or p)
            return out

        self.cfg.library_roots = follow(self.cfg.library_roots)
        self.cfg.library_pinned = follow(self.cfg.library_pinned)
        colors = {}  # folder colors (keys: the folders' keys)
        for k, color in self.cfg.folder_colors.items():
            new = _follow(k, folders)
            changed |= new is not None
            colors[_key(new) if new else k] = color
        self.cfg.folder_colors = colors
        moved_dest = False
        for d in self.destinations:
            new = d.path and _follow(d.path, folders)
            if new:
                d.path, moved_dest, changed = new, True, True
        if moved_dest:
            destinations.save(self.destinations)
            self._sync_send()
        if changed:
            self.cfg.save()
        return changed

    def new_folder(self, parent: str | None = None):
        """Make a folder: in ``parent``, or in the folder the library shows. It shows
        in the library selected; Ctrl+Z takes it away again while it's empty."""
        if parent is None:
            parent = self.sidebar.active.location
        if not parent or parent.startswith("::") or not os.path.isdir(parent):
            self.toast("Open a folder in the library first: the new folder goes in it.",
                       NOTICE_MS)
            return
        name, n = "New folder", 1
        while os.path.exists(fileops.long_path(os.path.join(parent, name))):
            n += 1
            name = f"New folder ({n})"
        name, ok = self._ask_name("New folder", "Name:", name, select=True)
        if not ok:
            return
        try:
            name = fileops.valid_name(name)
            folder = os.path.join(parent, name)
            if os.path.exists(fileops.long_path(folder)):
                raise fileops.OperationError("something with that name is already there")
            os.mkdir(fileops.long_path(folder))
        except fileops.OperationError as e:
            self.toast(f"Can't make “{name.strip()}”: {e}.", NOTICE_MS)
            return
        except OSError as e:
            self.toast(f"Can't make “{name}”: {e.strerror or e}.", NOTICE_MS)
            return
        log.info("folder made")
        self.sidebar.folder_made(parent, folder)

        def undo():
            try:
                os.rmdir(fileops.long_path(folder))
            except OSError:
                self.toast(f"“{name}” isn't empty any more: it stays.", NOTICE_MS)
                return
            self.sidebar.folder_made(parent, None)

        def redo():
            try:
                os.mkdir(fileops.long_path(folder))
            except OSError as e:
                self.toast(f"Can't make “{name}”: {e.strerror or e}.", NOTICE_MS)
                return
            self.sidebar.folder_made(parent, folder)
        self.history.push(Step(f"New folder “{name}”", undo, redo))

    def _ask_name(self, title: str, label: str, text: str,
                  select: bool = False) -> tuple[str, bool]:
        """A name box twice the usual width, showing the start of the name (the
        cursor at the beginning, nothing selected), so a long file name reads
        from its first word. (One place, so tests can answer without a dialog.)"""
        dlg = QInputDialog(self)
        dlg.setInputMode(QInputDialog.TextInput)
        dlg.setWindowTitle(title)
        dlg.setLabelText(label)
        dlg.setTextValue(text)
        width = 2 * dlg.sizeHint().width()
        dlg.setMinimumWidth(width)
        dlg.resize(width, dlg.sizeHint().height())
        edit = dlg.findChild(QLineEdit)

        def to_start():
            if edit is not None:
                edit.deselect()
                edit.setCursorPosition(0)
        if not select:  # (a new name to type: all of it selected, as Qt does)
            QTimer.singleShot(0, to_start)  # after Qt selects it all on showing
        ok = dlg.exec() == QDialog.Accepted
        name = dlg.textValue()
        dlg.deleteLater()
        return name, ok

    def _rename_done(self, path, results, closed):
        r = results[0] if results else "cancelled"
        if not isinstance(r, fileops.Result):
            self._place_tiles(closed, {}, True)  # back as they were
            self.toast(f"Not renamed: {os.path.basename(path)}: {r}", NOTICE_MS)
            return
        move = destinations.Move(r.source, r.target, False, r.copied,
                                 [list(s) for s in r.sidecars])
        move.rename = True
        self._db_follow([(r.source, r.target)])
        self._place_tiles(closed, {_key(r.source): r.target}, True)
        move.closed_tiles, move.advanced_tiles = [], []
        label = f"Renamed “{os.path.basename(r.source)}” to “{os.path.basename(r.target)}”"
        self.history.push(Step(label, lambda: self._undo_moves([move]),
                               lambda: self._redo_moves([move])))
        self.sidebar.select_after_listing(r.target)
        self.toast(label + ".", NOTICE_MS, action=("Undo", self.undo))

    def _send_done(self, paths, results, states, dest, copy, notes, advanced=()):
        moves, failed, skipped = [], [], []
        for p, r in zip(paths, results):
            if isinstance(r, fileops.Result):
                moves.append(destinations.Move(r.source, r.target, copy, r.copied,
                                               [list(s) for s in r.sidecars]))
            elif r is None:
                skipped.append(p)
            else:
                failed.append((p, r))
        new_paths = {_key(m.source): m.target for m in moves}
        shown, self._preview_let_go = self._preview_let_go, None
        stayed = {_key(p) for p, _ in failed} | {_key(p) for p in skipped}
        if (shown and _key(shown) in stayed and not self.preview.path
                and self.app_mode == browse.BROWSE and os.path.isfile(shown)):
            # Not moved after all (open in another program, say): the preview that
            # let go of it shows it again.
            self.preview.show_file(shown, os.path.dirname(shown))
        self._db_follow([(m.source, m.target) for m in moves if not m.copy],
                        [(m.source, m.target) for m in moves if m.copy])
        left = self._place_tiles(states, new_paths, self.cfg.after_move == "keep")
        self._keep_advanced(moves, advanced)
        self._put_back_advanced(advanced, {_key(p) for p, _ in failed} | {_key(p) for p in skipped})
        verb = "Copied" if copy else "Moved"
        lines = []
        if moves:
            self.recent_moves = destinations.add_recent(self.recent_moves, moves)
            destinations.save_recent(self.recent_moves)
            n = len(moves)
            label = (f"{verb} “{os.path.basename(moves[0].source)}” to {dest.label}" if n == 1
                     else f"{verb} {n} files to {dest.label}")
            self._keep_states(moves, left)
            self.history.push(Step(label, lambda: self._undo_moves(moves),
                                   lambda: self._redo_moves(moves)))
            lines.append(label + ".")
        if skipped:
            lines.append(f"Skipped {len(skipped)} (a file of that name is there).")
        lines += notes
        cancelled = [p for p, why in failed if why == "cancelled"]
        if cancelled:
            lines.append(f"Cancelled: {len(cancelled)} file{'s' * (len(cancelled) != 1)} "
                         f"not {verb.lower()} (left where {'they were' if len(cancelled) > 1 else 'it was'}).")
        lines += [f"Not {verb.lower()}: {os.path.basename(p)}: {why}" for p, why in failed
                  if why != "cancelled"]
        self.toast("\n".join(lines), NOTICE_MS, action=("Undo", self.undo) if moves else None)

    def _db_follow(self, pairs, copies=()):
        """Files the app moved keep their tags and playlists (R22); copies get the
        original's flip and bookmarks."""
        for source, copy in copies:
            if not os.path.isdir(copy):
                self.library_db.copied(source, copy)
        changed, folders = [], {}
        for old, new in pairs:
            if os.path.isdir(new):  # a folder: every file in it
                changed.append(self.library_db.moved_folder(old, new))
                folders[_key(old)] = new
            else:
                changed.append(self.library_db.moved(old, new))
        if folders:
            settings = self._follow_folder_settings(folders)
            self.sidebar.follow_moved(folders)
            if settings:
                self.sidebar._load_tree()  # (renamed library folders, favorites, destinations)
        if any(changed):
            self.tagging.changed.emit()

    def save_wall_as_playlist(self):
        paths = [t.entry.path for t in self.canvas.tiles if "://" not in t.entry.path]
        if not paths:
            self.toast("Nothing on the wall to save")
            return
        self.tagging.add_to_playlist(paths, tagui.NEW)

    @staticmethod
    def _keep_advanced(moves, advanced):
        """Remember which tile moved on from each file (undo shows it there again)."""
        for m in moves:
            m.advanced_tiles = [t.entry.id for t, old in advanced
                                if _within(_key(old), _key(m.source))]

    def _put_back_advanced(self, advanced, keys):
        """Files that didn't go after all: their tiles show them again."""
        for t, old in advanced:
            if any(_within(_key(old), k) for k in keys) and t in self.canvas.tiles:
                self.canvas.replace_tile(t, old)

    @staticmethod
    def _keep_states(moves, states):
        """Each move holds the tiles that closed with it (undo brings them back,
        from the history or from Recent moves)."""
        for m in moves:
            m.closed_tiles = [s for s in states if _within(_key(s.entry.path), _key(m.source))]

    def _undo_moves(self, moves):
        """Put moved files back (copies go to the Recycle Bin), and their tiles."""
        if self._job is not None:
            self.toast("Wait for the files being moved first.", 2500)
            return
        moves = [m for m in moves if not m.undone]
        if not moves:
            self.toast("Already undone.", 2500)
            return
        # Tiles playing a moved file at its new place close, then come back at the old.
        moved_targets = [m.target for m in moves if not m.copy]
        closed = self.canvas.remove_tiles(self._tiles_showing(moved_targets))
        folders = [p for p in moved_targets if os.path.isdir(fileops.long_path(p))]
        if folders:
            self.sidebar.let_go_of(folders)
        tasks = [(os.path.basename(m.target),
                  lambda progress, m=m: fileops.undo(m.source, m.target, m.copy, m.sidecars))
                 for m in moves]

        def done(results):
            ok = [m for m, r in zip(moves, results) if not isinstance(r, str)]
            bad = [(m, r) for m, r in zip(moves, results) if isinstance(r, str)]
            for m in ok:
                m.undone = True
            destinations.save_recent(self.recent_moves)
            self._db_follow([(m.target, m.source) for m in ok if not m.copy])
            back_paths = {_key(m.target): m.source for m in ok}
            self._place_tiles(closed, back_paths, True)
            states = [s for m in ok for s in getattr(m, "closed_tiles", [])]
            for m in ok:
                m.closed_tiles = []
            if states:
                self.canvas.restore_tiles(states)
            for m in ok:  # Next mode moved on from it: show it there again
                for t in self.canvas.tiles:
                    if t.entry.id in getattr(m, "advanced_tiles", ()):
                        self.canvas.replace_tile(t, m.source)
            lines = [f"Put back {len(ok)} file{'s' * (len(ok) != 1)}."] if ok else []
            lines += [f"Couldn't undo {os.path.basename(m.target)}: {why}" for m, why in bad]
            self.toast("\n".join(lines), NOTICE_MS)

        self._run_job(tasks, "Putting back", done)

    def _redo_moves(self, moves):
        if self._job is not None:
            self.toast("Wait for the files being moved first.", 2500)
            return
        moves = [m for m in moves if m.undone]
        if not moves:
            return
        closed, advanced = self._free_files([m.source for m in moves if not m.copy])
        tasks = [(os.path.basename(m.source),
                  lambda progress, m=m: fileops.redo(m.source, m.target, m.copy, m.sidecars,
                                                     progress))
                 for m in moves]

        def done(results):
            ok = [m for m, r in zip(moves, results) if not isinstance(r, str)]
            for m in ok:
                m.undone = False
            destinations.save_recent(self.recent_moves)
            self._db_follow([(m.source, m.target) for m in ok if not m.copy],
                            [(m.source, m.target) for m in ok if m.copy])
            follow = self.cfg.after_move == "keep" or all(getattr(m, "rename", False)
                                                          for m in ok)
            left = self._place_tiles(closed, {_key(m.source): m.target for m in ok}, follow)
            self._keep_states(ok, left)
            self._keep_advanced(ok, advanced)
            self._put_back_advanced(advanced, {_key(m.source) for m, r in zip(moves, results)
                                               if isinstance(r, str)})
            lines = [f"Moved {len(ok)} file{'s' * (len(ok) != 1)} again."] if ok else []
            lines += [f"Couldn't redo {os.path.basename(m.source)}: {why}"
                      for m, why in zip(moves, results) if isinstance(why, str)]
            self.toast("\n".join(lines), NOTICE_MS)

        self._run_job(tasks, "Moving", done)

    # --- drag and drop ------------------------------------------------------

    # Anything with URLs is accepted; load() explains what it leaves out.

    def _over_library(self, event) -> bool:
        """Dropping on the library itself adds nothing (a drag from it would come back)."""
        s = self.sidebar
        return s.isVisible() and s.rect().contains(s.mapFrom(self, event.position().toPoint()))

    def _tile_drag(self, event) -> Tile | None:
        """The tile whose handle is being dragged, if this drag is one."""
        tile = self.canvas.dragging_tile
        return tile if event.mimeData().hasFormat(TILE_MIME) and tile in self.canvas.tiles else None

    def _preview_drop(self, event) -> str | None:
        """Browse mode: one media file over the preview plays there."""
        pv = self.preview
        if self.app_mode != browse.BROWSE or not pv.isVisible():
            return None
        if not pv.rect().contains(pv.mapFrom(self, event.position().toPoint())):
            return None
        files = [os.path.normpath(u.toLocalFile()) for u in event.mimeData().urls()
                 if u.isLocalFile()]
        files = [f for f in files if os.path.isfile(f) and is_media(f)]
        return files[0] if files else None

    def dragEnterEvent(self, event):
        if not event.mimeData().hasUrls():
            return
        if self._tile_drag(event) is not None:
            event.acceptProposedAction()  # over the wall it swaps; elsewhere it moves
            return
        urls = event.mimeData().urls()
        self._drag_single_file = len(urls) == 1 and os.path.isfile(urls[0].toLocalFile())
        event.acceptProposedAction()
        self._show_drop_hint(event)

    def dragMoveEvent(self, event):
        if not event.mimeData().hasUrls():
            return
        if self._over_library(event):
            event.ignore()
            self._end_drag()
            return
        if self.app_mode == browse.BROWSE:
            if self._preview_drop(event):
                event.acceptProposedAction()
            else:
                event.ignore()
            return
        source = self._tile_drag(event)
        if source is not None:
            # Back on the wall: onto another tile swaps them, anywhere else does nothing.
            target = self._tile_under(event)
            if target is not None and target is not source:
                event.acceptProposedAction()
                self.canvas.set_drop_hint(("Swap with “" + target.title + "”", target))
            else:
                event.ignore()
                self.canvas.set_drop_hint(None)
            return
        event.acceptProposedAction()
        self._show_drop_hint(event)

    def dragLeaveEvent(self, event):
        self._end_drag()

    def dropEvent(self, event):
        if self._over_library(event):
            self._end_drag()
            event.ignore()
            return
        if self.app_mode == browse.BROWSE:
            self._end_drag()
            path = self._preview_drop(event)
            if path:
                event.acceptProposedAction()
                dropwork.later(lambda: self.preview.show_file(path, os.path.dirname(path)))
            else:
                event.ignore()
            return
        target = self._tile_under(event)
        self._end_drag()
        source = self._tile_drag(event)
        if source is not None:
            if target is not None and target is not source:
                event.acceptProposedAction()
                dropwork.later(lambda: self.canvas.swap(source, target))
            else:
                event.ignore()
            return
        # Explorer lists a multi-selection starting with the item dragged, not in
        # folder order: sort by name so the order on the wall is predictable.
        paths = sorted((u.toLocalFile() or u.toString() for u in event.mimeData().urls()),
                       key=lambda p: natural_key(Path(p).name))
        if paths:
            event.acceptProposedAction()
            dropwork.later(lambda: self.load(paths, target=target))

    def _tile_under(self, event) -> Tile | None:
        c = self.canvas
        return c.tile_at(QPointF(c.mapFrom(self, event.position().toPoint())))

    def _show_drop_hint(self, event):
        """The drop-zone overlay: what letting go here will do."""
        c = self.canvas
        if c.room:
            more = f" (room for {c.room} more)" if c.tiles else ""
            hint = (f"Drop to add to the wall{more}", None)
        else:
            tile = self._tile_under(event)
            if self._drag_single_file and tile is not None:
                hint = (f"Replace “{tile.title}”", tile)
            elif self._drag_single_file:
                hint = ("The wall is full: drop on a tile to replace it", None)
            else:
                hint = (f"The wall is full ({MAX_TILES} tiles): close a tile first", None)
        c.set_drop_hint(hint)
        self._empty.hide()

    def _end_drag(self):
        self.canvas.set_drop_hint(None)
        self._empty.setVisible(not self.canvas.tiles)

    # --- settings -----------------------------------------------------------

    def open_settings(self):
        dialog = SettingsDialog(self.cfg, self, thumb_cache=self.sidebar.service.cache)
        if dialog.exec() != QDialog.Accepted or dialog.result_config is None:
            return
        new = dialog.result_config
        reload = any(getattr(new, f) != getattr(self.cfg, f) for f in RELOAD_FIELDS)
        # Playlist settings changed in the settings window become the defaults
        # too; ones left as they were keep their saved defaults.
        changed = [f for f in PLAYLIST_FIELDS if getattr(new, f) != getattr(self.cfg, f)]
        self._replace_config(new)
        self.cfg.save_as_default(changed)
        self.sidebar.service.cache.cap_bytes = self.cfg.thumb_cache_mb * 1024 * 1024
        self._apply_enhance_settings()
        if reload and self.canvas.tiles:
            self.toast("Reloading videos with the new decoder settings…")
            self.canvas.reload_all()

    # --- Enhance (plan 2.16) --------------------------------------------------

    def toggle_enhance(self, tile: Tile):
        """E: sharper GPU upscaling on this tile, or off again. At most
        "Enhance at most" tiles at once; GIFs are left alone."""
        if tile not in self.canvas.tiles and tile not in self.preview.canvas.tiles:
            return
        if tile.entry.kind == GIF:
            self.toast("Enhance isn't used on GIFs")
            return
        if tile.enhance:
            tile.set_enhance(None)
            self._auto_enhanced = None if self._auto_enhanced is tile else self._auto_enhanced
            self.toast("Enhance off")
        else:
            c = self.cfg
            if not self._room_to_enhance():
                return
            first = c.enhance_preset == "off"
            if first:  # Settings had it off: E turns it on, with the lighter preset
                c.enhance_preset = "standard"
                c.save()
            tile.set_enhance(c.enhance_preset)
            self.toast(f"Enhance on ({c.enhance_preset.title()})"
                       + ("; Settings > Decoding chooses Standard or Sharp" if first else ""))
        self.canvas.update()

    def _room_to_enhance(self) -> bool:
        n = sum(1 for t in self.canvas.tiles if t.enhance)
        if n >= self.cfg.enhance_max_tiles:
            self.toast(f"Enhance is on for {n} tile{'s' * (n > 1)} already, the most at once "
                       "(Settings > Decoding). Turn it off on one first.", NOTICE_MS)
            return False
        return True

    def _on_solo_changed(self):
        """"Enhance the focused tile automatically": on while focused, off after."""
        c = self.canvas
        auto = self._auto_enhanced
        if auto is not None and auto is not c.solo:
            if auto in c.tiles and auto.enhance:
                auto.set_enhance(None)
            self._auto_enhanced = None
        tile = c.solo
        if (tile is not None and self.cfg.enhance_auto_focus and self.cfg.enhance_preset != "off"
                and not tile.enhance and tile.entry.kind != GIF and self._room_to_enhance()):
            tile.set_enhance(self.cfg.enhance_preset)
            self._auto_enhanced = tile
        c.update()

    def _apply_enhance_settings(self):
        """After Settings: the new preset on every enhanced tile; Off turns all off;
        a lower limit turns off the newest beyond it."""
        preset = self.cfg.enhance_preset
        on = [t for t in self.canvas.tiles if t.enhance]
        for i, t in enumerate(on):
            t.set_enhance(None if preset == "off" or i >= self.cfg.enhance_max_tiles else preset)
        self.canvas.update()

    # --- library (plan 2.7) ---------------------------------------------------

    # --- Playback / Browse (2.14) ------------------------------------------------

    def _place_mode_switch(self):
        bar = self.menuBar()
        sw = self.mode_switch
        menus = [bar.actionGeometry(a).right() for a in bar.actions() if a.isVisible()]
        x = max((bar.width() - sw.width()) // 2, max(menus, default=0) + 16)
        sw.move(x, max(0, (bar.height() - sw.height()) // 2))
        sw.setVisible(x + sw.width() <= bar.width() - 4)  # never over the menus
        sw.raise_()

    def toggle_app_mode(self, *_):
        self.set_app_mode(browse.PLAYBACK if self.app_mode == browse.BROWSE else browse.BROWSE)

    def _update_stats(self):
        c = self.canvas
        if self.app_mode != browse.PLAYBACK or not c.tiles:
            self.footer.set_stats("")
            return
        cpu = ram = None
        usage = process_usage()
        now = time.monotonic()
        if usage is not None:
            used, ram = usage
            if self._usage_mark is not None and now > self._usage_mark[0]:
                cores = os.cpu_count() or 1
                cpu = max(0.0, (used - self._usage_mark[1]) / (now - self._usage_mark[0])
                          / cores * 100)
            self._usage_mark = (now, used)
        self.footer.set_stats(stats_text(c.tiles, c.tile_fps(), cpu, ram))

    def set_app_mode(self, mode: str):
        """Playback: the wall (and the library if open). Browse: the library's
        big thumbnails on the left, the chosen file playing on the right.
        Switching either way pauses what you leave (asked for 2026-12-11): the
        wall waits, paused where it was, until you play it again."""
        if mode == self.app_mode or mode not in browse.MODES:
            self._sync_mode_controls()
            return
        c, s = self.canvas, self.sidebar
        if mode == browse.BROWSE:
            self._remember_library_width()
            self._browse_paused = [t for t in c.tiles if not t.paused]
            for t in self._browse_paused:
                t.set_paused(True)
            self.app_mode = mode
            c.hide()
            s.show()
            s.set_browse(True)
            self.preview.show()
            self.footer.set_context(self.preview.info_parts)  # the preview's info, below
            self.footer.set_browse_loop(bool(self.cfg.browse_loop))
            self._remember_details_width()
            self.details_panel.hide()
            self._apply_panel_sizes()  # the library as wide as in Playback
            item = s.current_item()
            if item is not None:
                self._browse_current(item)
            s.setFocus()
        else:
            self._remember_library_width()  # dragged in Browse: Playback has it too
            self.app_mode = mode
            self.preview.stop()
            self.preview.hide()
            self.footer.set_context(None)
            s.set_browse(False)
            c.show()
            s.setVisible(self.cfg.library_open and not self._panels_hidden_fs)
            self.details_panel.setVisible(self.cfg.details_open and not self._panels_hidden_fs)
            self._apply_panel_sizes()
            self._refresh_details()
            for t in c.tiles:  # also any added from Browse meanwhile
                t.set_paused(True)
            self._browse_paused = []
            self._sync_play_button()
            c.setFocus()
        self.cfg.app_mode = mode
        self._sync_tag_button()
        self._save_audio.start()
        self._sync_mode_controls()
        self._sync_library()
        self._sync_details()
        self._sync_smooth()

    def _sync_mode_controls(self):
        browsing = self.app_mode == browse.BROWSE
        self.mode_switch.set_mode(self.app_mode)
        self.browse_action.setChecked(browsing)
        self.footer.setEnabled(True)

    def _browse_current(self, item):
        """The library's current file changed: in Browse mode, preview it."""
        if self.app_mode != browse.BROWSE:
            return
        if item is None or item.missing or item.kind == "folder":
            self.preview.show_file("")
            self._sync_tag_button()
            return
        from .library import format_duration, format_size
        facts = []
        if item.width and item.height:
            facts.append(f"{item.width}×{item.height}")
        if item.kind == "video" and item.duration:
            facts.append(format_duration(item.duration))
        facts.append(format_size(item.size))
        tags = self.library_db.tags_of(item.path)
        if tags:
            facts.append("  ".join(f"#{t}" for t in tags))
        self.preview.show_file(item.path, "  •  ".join(facts))  # one row, in the footer
        self._sync_tag_button()

    def toggle_library(self, *_):
        if self.app_mode == browse.BROWSE:
            self.set_app_mode(browse.PLAYBACK)  # the library button: back to the wall
            return
        self.set_library_open(not self.sidebar.isVisible())

    def set_library_open(self, on: bool):
        if self.app_mode == browse.BROWSE:
            self._sync_library()
            return
        if on == self.sidebar.isVisible():
            self._sync_library()
            return
        if not on:
            self._remember_library_width()
            if self.sidebar.isAncestorOf(self.focusWidget()):
                self.canvas.setFocus()  # keys go back to the wall
        self.sidebar.setVisible(on)
        if on:
            self._apply_panel_sizes()
        self.cfg.library_open = on
        self._save_audio.start()  # the same short delay before saving
        self._sync_library()

    def toggle_folder_tree(self, *_):
        """Ctrl+Shift+B: the folder tree column; the library gets narrower or
        wider by its width, so the files and the wall don't jump."""
        s = self.sidebar
        on = not (s.tree_panel.isVisible() and s.isVisible())
        if on and not s.isVisible():
            self.set_library_open(True)
        sizes = self.body.sizes()
        tree_w = s.tree_panel.width() if s.tree_panel.isVisible() else self.cfg.library_tree_width
        s.set_tree_open(on)
        if s.isVisible():
            delta = tree_w if on else -tree_w
            width = max(s.minimumWidth(), sizes[0] + delta)
            self.body.setSizes([width, max(1, sum(sizes) - width)])
            self._remember_library_width()
        self.tree_action.setChecked(on)

    def _sync_library(self):
        on = not self.sidebar.isHidden()  # also before the window is shown
        self.library_action.setChecked(on)
        self.footer.set_library_open(on)
        self.library_tab.set_open(on)

    def library_view(self, view: str):
        """Ctrl+Shift+G / Ctrl+Shift+L: thumbnails or details (opens the library)."""
        self.set_library_open(True)
        self.sidebar.set_view(view)

    def _library_resized(self, *_):
        self._remember_library_width()
        self._remember_details_width()
        self._save_audio.start()

    def _library_width_wanted(self, width: int):
        """The library asked for a width (its two panes went side by side, or
        back): as much as fits, keeping the wall at least 30 % of the window."""
        if self.app_mode == browse.BROWSE or not self.sidebar.isVisible():
            return
        total = sum(self.body.sizes())
        width = max(180, min(int(width), 4000, int(total * 0.7)))
        self.cfg.library_width = width
        self._apply_panel_sizes()
        self._save_audio.start()

    # --- the Details panel (2.14) ----------------------------------------------------

    def _library_px(self, total: int) -> int:
        """The library's width: the saved one, else two thumbnail columns in each
        pane (``Sidebar.fit_width``)."""
        return min(self.cfg.library_width or self.sidebar.fit_width(), int(total * 0.8))

    def _apply_panel_sizes(self):
        """The open panels at their saved widths; the wall (Browse: the
        preview) gets the rest."""
        total = max(2, sum(self.body.sizes()))
        lib = self._library_px(total) if self.sidebar.isVisible() else 0
        if self.app_mode == browse.BROWSE:
            self.body.setSizes([lib, 0, max(1, total - lib), 0])
        else:
            det = self.cfg.details_width if self.details_panel.isVisible() else 0
            self.body.setSizes([lib, max(1, total - lib - det), 0, det])
        if lib and not self.cfg.library_width:  # the first width: two columns each
            QTimer.singleShot(0, self.sidebar.fit_panes)

    def _remember_details_width(self):
        if self.app_mode == browse.BROWSE:
            return
        dp = self.details_panel
        if dp.isVisible() and details.MIN_W <= dp.width() <= details.MAX_W:
            self.cfg.details_width = dp.width()

    def _reset_panel_width(self, index: int):
        """Double-click on a divider: that panel goes back to its first width."""
        if self.app_mode == browse.BROWSE and index != 1:
            return
        if index == 1 and self.sidebar.isVisible():
            self.cfg.library_width = Config().library_width
        elif index == 3 and self.details_panel.isVisible():
            self.cfg.details_width = details.DEFAULT_W
        else:
            return
        self._apply_panel_sizes()
        self._save_audio.start()

    def toggle_details(self, *_):
        self.set_details_open(not self.details_panel.isVisible())

    def set_details_open(self, on: bool):
        dp = self.details_panel
        if self.app_mode == browse.BROWSE or on == dp.isVisible():
            self._sync_details()
            return
        if not on:
            self._remember_details_width()
            if dp.isAncestorOf(self.focusWidget()):
                self.canvas.setFocus()  # keys go back to the wall
        dp.setVisible(on)
        if on:
            self._apply_panel_sizes()
            self._refresh_details()
        self.cfg.details_open = on
        self._save_audio.start()
        self._sync_details()

    def _sync_details(self):
        on = not self.details_panel.isHidden()
        self.details_action.setChecked(on)
        self.footer.set_details_open(on)
        self.details_tab.set_open(on)

    def _make_current(self, source: tuple):
        self._details_from = source
        self._refresh_details()
        self._sync_tag_button()

    def _tag_paths(self) -> list[str]:
        """The files the footer's Tags button is about: Browse's preview; on the
        wall the hovered (else last viewed) tile, or its selection; else the
        library's current file."""
        if self.app_mode == browse.BROWSE:
            return [self.preview.path] if self.preview.path else []
        kind, obj = self._details_from
        if kind == "tile":
            tile = self.canvas.hovered or (obj if obj in self.canvas.tiles else None)
            if tile is None:
                return []
            group = list(self.canvas.selected) if tile in self.canvas.selected else [tile]
            return [t.entry.path for t in group if "://" not in t.entry.path]
        current = self.details_current()
        return [current.path] if current is not None else []

    def _sync_tag_button(self):
        """The Tags button shows the current file's tags (for several files, the
        ones they all have)."""
        if not hasattr(self, "footer") or not hasattr(self, "library_db"):
            return
        paths = self._tag_paths()
        if not paths:
            self.footer.set_tags(None)
            return
        have = self.library_db.tags_for(paths)
        lists = [have.get(librarydb.path_key(p), []) for p in paths]
        common = {librarydb.tag_key(n) for n in lists[0]}
        for names in lists[1:]:
            common &= {librarydb.tag_key(n) for n in names}
        self.footer.set_tags(sorted((n for n in lists[0] if librarydb.tag_key(n) in common),
                                    key=librarydb.tag_order))

    def show_tag_picker(self, paths: list[str] | None = None):
        """The quick tag picker (the footer's Tags button, T, Tags… in the menus):
        every tag as a checklist for the files (the current file's when none are
        given), above the footer's Tags button (ticks apply at once)."""
        paths = self._tag_paths() if paths is None else paths
        if not paths:
            self.toast("Hover a tile or pick a file in the library to tag it.", 3000)
            return
        if self._tag_picker is not None:
            self._tag_picker.close()
        picker = self._tag_picker = tagui.TagPicker(self.tagging, paths, self)
        picker.setAttribute(Qt.WA_DeleteOnClose)
        picker.destroyed.connect(lambda *_: setattr(self, "_tag_picker", None))
        r = self.footer.controls().get("tags") if self.footer.isVisible() else None
        if r is not None:  # above the Tags button, at the bottom
            at = self.footer.mapToGlobal(r.topLeft().toPoint())
        else:  # (no footer: at the bottom left of the window)
            at = self.mapToGlobal(QPoint(16, self.height() - 12))
        screen = self.screen().availableGeometry()
        x = max(screen.left(), min(at.x(), screen.right() - picker.width()))
        picker.move(x, max(screen.top(), at.y() - picker.height() - 6))
        picker.show()
        picker.entry.setFocus()

    def _on_hover_changed(self):
        tile = self.canvas.hovered
        if tile is not None:
            self._make_current(("tile", tile))
        elif self._details_from[0] == "tile":
            self._refresh_details()  # the same tile, now "last viewed"
            self._sync_tag_button()

    def _on_library_current(self, item):
        if item is not None and not item.missing and item.kind != "folder":
            self._make_current(("library", item))

    def details_current(self) -> details.Current | None:
        """The panel's file: the hovered tile, else the last viewed tile, else
        the file chosen in the library (whichever was most recent)."""
        kind, obj = self._details_from
        if kind == "tile":
            tile = self.canvas.hovered or (obj if obj in self.canvas.tiles else None)
            if tile is None or "://" in tile.entry.path:
                return None
            source = "hovered" if self.canvas.hovered is tile else "last"
            return details.Current(tile.entry.path, source, True, details.tile_facts(tile))
        if kind in ("library", "path"):
            path = obj.path if kind == "library" else obj
            w = h = dur = None
            if kind == "library":
                w, h, dur = obj.width, obj.height, obj.duration
            return details.Current(path, "library", bool(self._tiles_showing([path])),
                                   details.file_facts(path, w, h, dur))
        return None

    def _refresh_details(self):
        dp = self.details_panel
        if dp.isVisible():
            dp.show_current(self.details_current())
            dp.set_recent(self.recent_moves)

    def reveal_current(self):
        """Ctrl+E: the current file (the panel's, the current tile's, or the
        library's selection) in Explorer."""
        current = self.details_current()
        if current is not None:
            path = current.path
        else:
            tile = self.canvas.current
            paths = ([tile.entry.path] if tile is not None and "://" not in tile.entry.path
                     else self.sidebar.library_selection())
            path = paths[0] if paths else ""
        if path:
            reveal_in_explorer(path)

    def pin_folder(self):
        """The panel's "Pin a folder": add a destination (Ctrl+N goes to it)."""
        folder = QFileDialog.getExistingDirectory(self, "Pin a folder", self._last_dir())
        if not folder:
            return
        self.add_destination(folder)

    def toggle_destination(self, folder: str):
        """The library's right-click on a folder: a destination, or not any more."""
        key = _path_key(os.path.normpath(folder))
        kept = [d for d in self.destinations if _path_key(d.path) != key]
        if len(kept) == len(self.destinations):
            self.add_destination(folder)
            return
        self.destinations = kept
        destinations.save(self.destinations)
        self._sync_send()
        self.toast(f"“{os.path.basename(folder.rstrip(chr(92) + '/')) or folder}” is no longer "
                   "a destination.")

    def add_destination(self, folder: str):
        folder = os.path.normpath(folder)
        if any(_path_key(d.path) == _path_key(folder) for d in self.destinations):
            self.toast("That folder is already pinned.")
            return
        n = len(self.destinations)
        self.destinations.append(destinations.Destination(
            os.path.basename(folder.rstrip("\\/")) or folder, folder,
            destinations.PALETTE[n % len(destinations.PALETTE)]))
        destinations.save(self.destinations)
        self._sync_send()
        if n < destinations.MAX_HOTKEYS:
            self.toast(f"Pinned: Ctrl+{n + 1} moves the current file there.")

    def _set_advance_after_move(self, on: bool):
        self.cfg.advance_after_move = on
        self.cfg.save()

    def _remember_library_width(self):
        """The library's width, the same in Playback and Browse."""
        width = self.sidebar.width()
        if self.isVisible() and self.sidebar.isVisible() and width >= self.sidebar.minimumWidth():
            self.cfg.library_width = width

    def play_queue(self, paths: list[str]):
        """"Play folder in a tile": one tile that goes through ``paths`` in order."""
        paths = [p for p in paths if os.path.isfile(p)]
        if not paths:
            self.toast("No videos, GIFs or images to play")
            return
        first = paths[0]
        if not self.cfg.allow_duplicates:
            shown = {_path_key(t.entry.path) for t in self.canvas.tiles}
            first = next((p for p in paths if _path_key(p) not in shown), None)
            if first is None:
                self.toast("Every file in this list is already on the wall")
                return
        entry = Entry(first, start_random=self.cfg.start_random, queue=paths)
        self._autoplay([entry])
        if self.canvas.room:
            self.canvas.add_entries([entry])
            self.toast(f"Playing {len(paths)} file{'s' * (len(paths) > 1)} in one tile")
        else:
            self._ask_replace(entry, None)

    def _autoplay(self, entries: list[Entry]):
        """Plan 2.12 C: new tiles play at once (or open paused), and with "first
        tile only" just the first of them is heard, and only if nothing on the
        wall is heard already."""
        heard = any(not t.entry.muted for t in self.canvas.tiles)
        mode = self.cfg.autoplay_audio
        for i, e in enumerate(entries):
            e.paused = not self.cfg.autoplay and e.kind != IMAGE
            e.muted = not (mode == "all" or (mode == "first" and i == 0 and not heard))

    def _replace_config(self, new: Config):
        for f in fields(Config):
            setattr(self.cfg, f.name, getattr(new, f.name))
        self.cfg.save()
        self._settings_changed()

    def _settings_changed(self):
        """Show the current settings in the menus and apply them."""
        # Checking a menu item runs its action as if clicked (turning crop on
        # would reset its amount): only update the check marks here.
        self._sync_layout_button()
        self._syncing_menus = True
        try:
            self.mode_actions[self.cfg.layout_mode].setChecked(True)
            self.end_actions[self.cfg.end_action].setChecked(True)
            self.crop_action.setChecked(self.cfg.max_crop > 0)
            self.balance_actions[self.cfg.size_balance].setChecked(True)
            self.title_actions[self.cfg.titles].setChecked(True)
        finally:
            self._syncing_menus = False
        # Only a changed global mode resets the tiles' own modes (plan 2.13).
        if self.cfg.end_action != getattr(self, "_applied_end_action", None):
            self._applied_end_action = self.cfg.end_action
            self.canvas.set_all_end_action(self.cfg.end_action)
        self.footer.set_end_mode(self.cfg.end_action)
        self.canvas.set_solo_audio(self.cfg.solo_audio)
        self._sync_disk_delete()
        self._sync_send()
        self.canvas.apply_look()
        if self.canvas.solo is not None and not self._paused_by_minimize:
            self.canvas.resume_after_minimize()  # "pause others while focused" may have changed
        self._apply_window_config()
        self.canvas.schedule_relayout()
        self.canvas.update()

    def _update_default_actions(self):
        differs = not self.cfg.is_default()
        self.save_default_action.setEnabled(differs)
        self.use_default_action.setEnabled(differs)

    def save_settings_as_default(self):
        self.cfg.save_as_default()
        self.toast("These layout and playback settings are now the default")

    def use_default_settings(self):
        self.cfg.use_defaults()
        self._settings_changed()
        self.toast("Back to the default settings (Ctrl+S saves them in the playlist)")

    def _apply_window_config(self):
        self._sync_window_mode()
        self.menubar_action.setChecked(self.cfg.show_menubar)
        self.top_action.setChecked(self.cfg.stay_on_top)
        if sys.platform == "win32":
            if self.isVisible():  # showEvent does it for a window not shown yet
                winmode.set_topmost(int(self.winId()), self.cfg.stay_on_top)
            return
        on_top = bool(self.windowFlags() & Qt.WindowStaysOnTopHint)
        if on_top != self.cfg.stay_on_top:
            visible = self.isVisible()
            self.setWindowFlag(Qt.WindowStaysOnTopHint, self.cfg.stay_on_top)
            if visible:
                # Changing a window flag recreates the native window, which comes
                # back hidden and inactive: show it, and take back keyboard focus
                # so shortcuts keep working without a click.
                self.show()
                self.raise_()
                self.activateWindow()
                self.canvas.setFocus()

    def _sync_window_mode(self):
        """Menu bar, footer and check marks follow the mode, however it was changed."""
        mode = self.mode
        self.menuBar().setVisible(self.cfg.show_menubar and mode != FULLSCREEN)
        self.maximize_action.setChecked(mode == MAXIMIZED)
        self.fullscreen_action.setChecked(mode == FULLSCREEN)
        self.footer.set_mode(mode)
        self._panels_for_fullscreen(mode == FULLSCREEN)

    def _panels_for_fullscreen(self, full: bool):
        """"Hide panels in full screen": entering collapses both (their saved
        state is kept), leaving brings back the ones that were open."""
        if full and self.cfg.hide_panels_fullscreen and not self._panels_hidden_fs:
            self._panels_hidden_fs = True
            self._remember_library_width()
            self._remember_details_width()
            focus = self.focusWidget()
            if self.app_mode == browse.PLAYBACK:
                self.sidebar.hide()
            self.details_panel.hide()
            if focus is not None and not focus.isVisible():
                self.canvas.setFocus()
        elif not full and self._panels_hidden_fs:
            self._panels_hidden_fs = False
            if self.app_mode == browse.PLAYBACK:
                self.sidebar.setVisible(self.cfg.library_open)
                self.details_panel.setVisible(self.cfg.details_open)
                self._apply_panel_sizes()
                self._refresh_details()
        else:
            return
        self._sync_library()
        self._sync_details()

    def eventFilter(self, obj, event):
        # (Events come in while the window is still being built: before the notice
        # exists, nothing here is about it.)
        toast = self._toast if "_toast_close" in self.__dict__ else None
        if (toast is not None and obj in (toast, self._toast_action, self._toast_close)
                and obj.isVisible()):
            # The mouse on a notice keeps it up (to read it, or press Undo).
            if event.type() == QEvent.Enter:
                self._toast_timer.stop()
            elif event.type() == QEvent.Leave:
                self._toast_timer.start(TOAST_LEAVE_MS)
            return False
        if obj is self.menuBar() and event.type() in (QEvent.Resize, QEvent.Show):
            self._place_mode_switch()
        elif obj is self.canvas and event.type() in (QEvent.Resize, QEvent.Show, QEvent.Move):
            self.library_tab.place()
            self.details_tab.place()
            self._place_footer_span()
        elif obj is self.preview and event.type() in (QEvent.Resize, QEvent.Show, QEvent.Move):
            self._place_footer_span()
        elif obj is self.footer and event.type() in (QEvent.Resize, QEvent.Move):
            self._place_task_card()
            self._place_footer_span()
        return super().eventFilter(obj, event)

    def _place_footer_span(self):
        """The footer's play group sits under the middle of the viewport: the
        wall, or Browse's preview."""
        view = self.preview if self.app_mode == browse.BROWSE else self.canvas
        if not view.isVisible():
            return
        left = view.mapTo(self, QPoint(0, 0)).x() - self.footer.mapTo(self, QPoint(0, 0)).x()
        self.footer.set_span(left, left + view.width())

    def showEvent(self, event):
        super().showEvent(event)
        if not self.cfg.library_width:  # two columns per pane, once it has its size
            QTimer.singleShot(0, self._apply_panel_sizes)
        if sys.platform == "win32":
            winmode.set_topmost(int(self.winId()), self.cfg.stay_on_top)

    def set_layout_mode(self, mode: str):
        if self._syncing_menus:
            return
        self.cfg.layout_mode = mode
        self.cfg.save()
        self.canvas.schedule_relayout()
        self._sync_layout_button()
        self.toast(LAYOUT_MODES[mode])

    def _sync_layout_button(self):
        label = LAYOUT_MODES.get(self.cfg.layout_mode, "")
        self.footer.layout_name = label.split(" — ")[0]

    def toggle_smooth(self):
        """The dock's Smooth button: RIFE frame interpolation on or off."""
        if self._smooth_vf is not None:
            self._smooth_vf = None
            self.cfg.smooth_motion = False
            self.cfg.save()
            self.footer.set_smooth(False)
            self._sync_smooth()
            self.toast("Smooth motion off", 2500)
            return
        if self._smooth_on():
            self.toast("Smooth motion on: Browse's preview, or the focused (or only) video "
                       "on the wall", 4000)

    def _smooth_on(self, quiet=False) -> bool:
        found = smooth.find()
        vf = None
        if found.problem is None:
            try:
                vf = smooth.make_ready(found)
            except OSError as e:
                found.problem = str(e) if "VapourSynth" in str(e) else \
                    f"its script couldn't be written ({e})"
        if vf is None:
            log.warning("Smooth motion unavailable: %s", found.problem)
            if self.cfg.smooth_motion:
                self.cfg.smooth_motion = False
                self.cfg.save()
            if not quiet:
                self.toast(f"Smooth motion needs VapourSynth and the RIFE plugin: "
                           f"{found.problem}. See docs/SMOOTH-MOTION.md; the plugin and its "
                           f"rife-v4.6 folder can go in {smooth.user_folder()}.", NOTICE_MS,
                           action=("Open folder", self._open_smooth_folder))
            return False
        self._smooth_vf = vf
        if not self.cfg.smooth_motion:
            self.cfg.smooth_motion = True
            self.cfg.save()
        self.footer.set_smooth(True)
        self._sync_smooth()
        return True

    def _open_smooth_folder(self):
        folder = smooth.user_folder()
        os.makedirs(folder, exist_ok=True)
        if sys.platform == "win32":
            os.startfile(folder)

    def _smooth_tiles(self) -> list[Tile]:
        """The videos Smooth motion is on for: RIFE is heavy, so one at a time."""
        if self._smooth_vf is None:
            return []
        if self.app_mode == browse.BROWSE:
            return [t for t in self.preview.canvas.tiles if t.entry.kind == VIDEO][:1]
        c = self.canvas
        if c.solo is not None:
            return [c.solo] if c.solo.entry.kind == VIDEO else []
        videos = [t for t in c.tiles if t.entry.kind == VIDEO]
        return videos if len(videos) == 1 else []

    def _sync_smooth(self, *_):
        if not hasattr(self, "_smooth_vf"):
            return  # (signals during start-up)
        want = self._smooth_tiles()
        screen = self.screen() or QGuiApplication.primaryScreen()
        smooth.set_rate(screen.refreshRate() if screen is not None else 0.0)
        for t in [*self.canvas.tiles, *self.preview.canvas.tiles]:
            t.set_smooth(self._smooth_vf if t in want else None)

    def show_layout_menu(self):
        """The footer's layout button: the Layout menu, above the button."""
        if self.app_mode == browse.BROWSE:
            self.set_app_mode(browse.PLAYBACK)  # (the layout is the wall's)
        menu = self.layout_menu
        r = self.footer.controls()["layout"]
        at = self.footer.mapToGlobal(r.topLeft().toPoint())
        self._show_menu(menu, at - QPoint(0, menu.sizeHint().height() + 4))

    def set_balance(self, balance: str):
        if self._syncing_menus:
            return
        self.cfg.size_balance = balance
        self.cfg.save()
        self.balance_actions[balance].setChecked(True)
        if self.cfg.layout_mode != "puzzle":
            self.mode_actions["puzzle"].setChecked(True)
            self.cfg.layout_mode = "puzzle"
        self.canvas.schedule_relayout()
        self.toast(BALANCE_MODES[balance])

    def cycle_balance(self):
        keys = list(BALANCE_MODES)
        self.set_balance(keys[(keys.index(self.cfg.size_balance) + 1) % len(keys)])

    def ask_fixed_grid(self):
        cols, ok = QInputDialog.getInt(self, "Fixed grid", "Columns (0 = automatic):",
                                       self.cfg.fixed_cols, 0, 20)
        if not ok:
            return
        rows, ok = QInputDialog.getInt(self, "Fixed grid", "Rows (0 = automatic):",
                                       self.cfg.fixed_rows, 0, 20)
        if not ok:
            return
        self.cfg.fixed_cols, self.cfg.fixed_rows = cols, rows
        self.mode_actions["fixed-grid"].setChecked(True)
        self.set_layout_mode("fixed-grid")

    def set_crop(self, on: bool):
        if self._syncing_menus:
            return
        # Keep a crop amount chosen in Settings when toggling with C.
        if self.cfg.max_crop > 0:
            self._crop_when_on = self.cfg.max_crop
        self.cfg.max_crop = self._crop_when_on if on else 0.0
        self.cfg.save()
        self.canvas.apply_look()  # the players crop (or letterbox) to match
        self.canvas.schedule_relayout()
        self.toast(f"Cropping up to {self.cfg.max_crop:.0%} to fill gaps" if on
                   else "No cropping (may leave gaps)")

    def set_gap(self, gap: int):
        self.cfg.gap = max(0, min(gap, 40))
        self.cfg.save()
        self.canvas.schedule_relayout()

    def _set_end_action(self, action: str):
        if self._syncing_menus:
            return
        self.canvas.set_all_end_action(action)
        self._applied_end_action = action
        self.footer.set_end_mode(action)
        self.cfg.save()

    def feeling_lucky(self, count: int = 4, paths=None):
        """The library's dice (at the bottom of each pane): ``count`` random videos
        from ``paths`` (that pane's list, as filtered; by default the first
        pane's), not ones already on the wall, are added to the wall. From
        Browse, it goes back to the wall first."""
        shown = {os.path.normcase(t.entry.path) for t in self.canvas.tiles}
        if paths is None:
            paths = [i.path for i in self.sidebar.model.rows if i.kind == VIDEO]
        videos = [p for p in paths if os.path.normcase(p) not in shown]
        if not videos:
            self.toast("No videos to pick from: open a folder in the library first.")
            return []
        picks = random.sample(videos, min(count, len(videos)))
        if self.app_mode == browse.BROWSE:
            self.set_app_mode(browse.PLAYBACK)
        n = len(picks)
        label = f"Added {n} random video{'s' * (n != 1)}"
        self.load(picks, undo_label=label)
        self.toast(f"{label}.", 3000, action=("Undo", self.undo))
        return picks

    def cycle_all_end_action(self):
        """The footer's end-mode button: Loop / Next / Stop for every tile (plan
        2.13); in Browse, the preview's Loop on or off."""
        if self.app_mode == browse.BROWSE:
            self.preview.set_loop(not self.cfg.browse_loop)
            self.footer.set_browse_loop(bool(self.cfg.browse_loop))
            return
        modes = (LOOP, NEXT, STOP)
        current = self.cfg.end_action if self.cfg.end_action in modes else STOP
        new = modes[(modes.index(current) + 1) % len(modes)]
        self.end_actions[new].setChecked(True)  # runs _set_end_action via the menu
        self.toast(f"All tiles: {END_ACTIONS[new]}", 2500)

    def _set_titles(self, mode: str):
        if self._syncing_menus:
            return
        self.cfg.titles = mode
        self.cfg.save()
        self.canvas.update()

    def set_stay_on_top(self, on: bool):
        changed = on != self.cfg.stay_on_top
        self.cfg.stay_on_top = on
        self.cfg.save()
        self._apply_window_config()
        if changed:
            self.toast("Always on top" if on else "No longer always on top")

    def set_menubar(self, on: bool):
        self.cfg.show_menubar = on
        self.cfg.save()
        self._apply_window_config()
        if not on:
            self.toast("Menu bar hidden: right-click brings it back")

    def set_hud(self, on: bool):
        self.canvas.set_hud(on)

    # --- misc ---------------------------------------------------------------

    # --- Ctrl+F (search) and Ctrl+K (go to folder) ------------------------------

    def _busy_for_background(self) -> bool:
        """Something plays (on the wall or in Browse) or a visual search runs:
        background work waits."""
        for c in (self.canvas, self.preview.canvas):
            if any(not t.paused and t.entry.kind != IMAGE for t in c.tiles):
                return True
        similar = self._similar
        return similar is not None and shiboken6.isValid(similar) and similar.isVisible()

    def _refresh_file_index(self):
        roots = list(dict.fromkeys(self.cfg.library_roots + self.cfg.library_pinned
                                   + [d.path for d in self.destinations]))
        self.file_index.refresh(roots)  # in the background; results update when it's done

    def show_quick_open(self, text: str = ""):
        if not isinstance(text, str):
            text = ""  # (a signal's argument, not text)
        self.go_to_folder.hide()
        self._refresh_file_index()
        self.quick_open.open(text)

    def show_go_to_folder(self, text: str = ""):
        if not isinstance(text, str):
            text = ""
        self.quick_open.hide()
        self._refresh_file_index()
        self.go_to_folder.open(text)

    def _go_to_entries(self) -> list:
        """What Ctrl+K lists, in this order before anything is typed: the Move to
        destinations, the favorite folders, the folders files were last moved to,
        the folders the library showed lately, the library folders, then every
        folder in them."""
        visited = []
        for pane in (self.sidebar.active, self.sidebar, self.sidebar.pane):
            if pane is not None and shiboken6.isValid(pane):
                visited += [p for p in reversed(pane._back + [pane.location or ""])
                            if p and not p.startswith("::")]
        return quickopen.folder_entries([
            ("Destination", "move", [(d.path, d.label) for d in self.destinations]),
            ("Favorite", "star", self.cfg.library_pinned),
            ("Recent", "folder", destinations.recent_folders(self.recent_moves, limit=10)),
            ("Visited", "folder", visited[:10]),
            ("Library", "folder", self.cfg.library_roots),
            ("Folder", "folder", self.file_index.folders),
        ])

    def _go_to(self, folder: str):
        """Show ``folder`` in the library (in the pane in use) and give its list
        the keys."""
        self.set_library_open(True)
        s = self.sidebar
        pane = s.active if s.active is not None and shiboken6.isValid(s.active) else s
        if not pane.isVisible():
            pane = s
        pane.show_location(folder)
        pane._view().setFocus()

    def _quick_entries(self) -> list:
        """What Ctrl+F searches, in the order shown before anything is typed."""
        Q = quickopen
        db = self.library_db
        tagged = db.all_tagged()
        tags_by_key = {Q.path_key(p): t for p, t in tagged.items()}
        entries = []
        for t in db.tags():
            entries.append(Q.Entry(Q.TAG, t.name, f"{t.count} file{'s' * (t.count != 1)}",
                                   (t.id, t.color), icon="tag").prepare())
        for pl in db.playlists():
            smart = pl.kind == librarydb.SMART
            entries.append(Q.Entry(Q.PLAYLIST, pl.name,
                                   f"Smart: {pl.rule}" if smart else f"{pl.count} files",
                                   pl.id, icon="smart" if smart else "playlist").prepare())
        seen_folders = set()
        for dest in self.destinations:  # Move to destinations, by their names
            key = Q.path_key(dest.path) if dest.path else ""
            if dest.path and key not in seen_folders:
                seen_folders.add(key)
                entries.append(Q.Entry(Q.FOLDER, dest.label or dest.path, dest.path, dest.path,
                                       icon="move", hint="Destination").prepare())
        for folder in (self.cfg.library_pinned + self.cfg.library_roots
                       + self.file_index.folders):
            key = Q.path_key(folder)
            if key in seen_folders:
                continue
            seen_folders.add(key)
            star = folder in self.cfg.library_pinned
            entries.append(Q.Entry(Q.FOLDER, os.path.basename(folder.rstrip("\\/")) or folder,
                                   folder, folder, icon="star" if star else "folder").prepare())
        seen = set()
        for key, entry in self.file_index.entries:  # made once, on the index's thread
            if key in seen:
                continue  # each file once
            seen.add(key)
            tags = tags_by_key.get(key)
            entries.append(Q.file_entry(entry.payload, tags, entry.key) if tags else entry)
        for path, tags in tagged.items():  # tagged files outside the library folders
            if Q.path_key(path) not in seen:
                seen.add(Q.path_key(path))
                entries.append(Q.file_entry(path, tags))
        for act in self.actions():
            text = act.text().replace("&", "").strip()
            if not text or act.isSeparator() or not act.isVisible() or act.menu() is not None:
                continue
            keys = act.shortcut().toString(QKeySequence.NativeText)
            entries.append(Q.Entry(Q.COMMAND, text, "", act, icon=act.property("icon_name")
                                   or "command", hint=keys).prepare())
        return entries

    def _quick_activated(self, entry, alt: bool):
        Q = quickopen
        if entry.kind == Q.COMMAND:
            if entry.payload.isEnabled():
                entry.payload.trigger()
            return
        if entry.kind == Q.FILE and not alt:
            self._open_found_file(entry.payload)
            return
        self.set_library_open(True)
        s = self.sidebar
        if entry.kind == Q.FILE:
            self._reveal_in_library(entry.payload)
        elif entry.kind == Q.TAG:
            s.show_location(f"{LIBRARY_TAG}{entry.payload[0]}")
        elif entry.kind == Q.PLAYLIST:
            s.show_location(f"{LIBRARY_PLAYLIST}{entry.payload}")
        elif entry.kind == Q.FOLDER:
            s.show_location(entry.payload)

    def _f_key(self):
        if self.app_mode == browse.BROWSE:
            self.find_in_library()
        else:
            self.toggle_fullscreen()

    def find_in_library(self) -> bool:
        """F in Browse: select the previewed file in the library pane that lists
        it, scroll it to the middle and give that list the keys. If no pane
        lists it, its folder is opened and it is selected there."""
        path = self.preview.path
        if not path:
            return False
        s = self.sidebar
        s.setVisible(True)
        panes = [s.active, s, s.pane]
        for pane in dict.fromkeys(p for p in panes if p is not None and not p.isHidden()):
            row = pane.model.row_of_path(path)
            if row < 0:
                continue
            view = pane._view()
            index = pane.model.index(row, 0)
            if view.currentIndex().row() != row:
                view.setCurrentIndex(index)  # (the preview shows it already: no reload)
            pane.select_paths([path])
            view.scrollTo(index, QAbstractItemView.PositionAtCenter)
            view.setFocus()
            return True
        self._reveal_in_library(path)
        return True

    def find_similar(self, path: str | None = None):
        """Visual search (similar.py): a window of the videos that share frames
        with ``path`` (by default what the keys act on), at any resolution."""
        if path is None:
            paths = self._send_paths_now()
            path = paths[0] if paths else None
        if not path or media_kind(path) != VIDEO or not os.path.isfile(path):
            self.toast("Pick a video first: the visual search compares videos", 3000)
            return None
        from .similarui import SimilarWindow
        folder = os.path.dirname(path)
        scopes = [(f"Its folder and subfolders ({os.path.basename(folder) or folder})", [folder])]
        shown = self.sidebar.active.location
        if shown and os.path.isdir(shown) and _key(shown) != _key(folder):
            scopes.append((f"The library's folder ({os.path.basename(shown) or shown})", [shown]))
        roots = self.sidebar._roots()
        if roots:
            scopes.append(("Every folder in Places", roots))
        if self._similar is not None and shiboken6.isValid(self._similar):
            self._similar.close()
        win = SimilarWindow(path, scopes, self.sidebar.service.cache, self)
        win.preview_requested.connect(self._similar_preview)
        win.add_requested.connect(self._similar_add)
        win.reveal_requested.connect(self._similar_reveal)
        self._similar = win
        win.show()
        win.search()
        return win

    def _similar_preview(self, path: str):
        if self.app_mode != browse.BROWSE:
            self.set_app_mode(browse.BROWSE)
        self._reveal_in_library(path)  # its current file: Browse previews it

    def _similar_add(self, paths: list[str]):
        if self.app_mode == browse.BROWSE:
            self.set_app_mode(browse.PLAYBACK)
        self.load(paths)

    def _similar_reveal(self, path: str):
        if self.app_mode != browse.BROWSE:
            self.set_library_open(True)
        self._reveal_in_library(path)

    def _open_found_file(self, path: str):
        """A file chosen in the search (Enter or a click): in Browse it is
        previewed, selected in the library, whose list keeps the keys; on the
        wall it plays (or, already there, its tile is selected) and the library
        shows it selected."""
        if self.app_mode == browse.BROWSE:
            self.set_library_open(True)
            self._reveal_in_library(path, focus=True)
            return
        on_wall = [t for t in self.canvas.tiles if _path_key(t.entry.path) == _path_key(path)]
        if on_wall:
            self.canvas.set_selected(on_wall[:1])
        else:
            self.load([path])
        self._reveal_in_library(path)

    def _reveal_in_library(self, path: str, tries: int = 20, focus: bool = False):
        """Show the file's folder in the library and make it the current file
        (selected, in view) once it is listed. The library's search, type and
        tag filters are cleared if they hide it. ``focus``: its list takes the keys."""
        s = self.sidebar
        if tries == 20:
            s.show_location(os.path.dirname(path))
        key = _path_key(path)
        listed = next((i.path for i in s.model.items if _path_key(i.path) == key), None)
        if listed is not None and s.model.row_of_path(listed) < 0:
            # Listed but filtered out: show everything, so it can be shown
            s.search.clear()
            if s.cfg.library_kind != "all":
                s.set_kind("all")
            if s.cfg.library_tag_filter:
                s.set_tag_filter([])
            s._filters_changed()
        row = s.model.row_of_path(listed) if listed is not None else -1
        if row >= 0:
            s._view().setCurrentIndex(s.model.index(row, 0))
            s.select_paths([listed])
            s._view().scrollTo(s.model.index(row, 0))
            if focus:
                s._view().setFocus()
        elif tries > 0:
            QTimer.singleShot(100, lambda: self._reveal_in_library(path, tries - 1, focus))

    def toggle_play_all(self):
        """Footer play/pause and Shift+Space: pause everything that plays, or
        play every tile when all are paused."""
        c = self._active_canvas()
        c.set_all_paused(not c.all_paused())
        self._sync_play_button()

    def _sync_play_button(self):
        c = self.canvas
        c.sync_hidden_video()  # every 250 ms: cheap, and catches every way a tile plays
        if self.app_mode == browse.BROWSE:
            c = self.preview.canvas  # Browse: the footer plays and pauses the preview
        self.footer.set_has_tiles(bool(c.tiles))
        self.footer.set_playing(bool(c.tiles) and not c.all_paused())

    def _master_step(self, step: float):
        master = self.canvas.master
        if step > 0 and master.muted:
            master.set_muted(False)  # turning it up makes it heard
        master.set_volume(master.volume + step)

    def _master_changed(self):
        master = self.canvas.master
        # The footer's volume is for both modes: Browse's preview follows it.
        preview = self.preview.canvas.master
        preview.set_volume(master.volume)
        preview.set_muted(master.muted)
        self.cfg.master_volume = master.volume
        self.cfg.master_muted = master.muted
        self._save_audio.start()

    def toggle_mute_all(self):
        c = self._active_canvas()
        c.set_all_muted(any(not t.entry.muted for t in c.tiles))

    @property
    def mode(self) -> str:
        return winmode.mode_of(self.windowState())

    def set_mode(self, mode: str):
        """Go to NORMAL, MAXIMIZED or FULLSCREEN (plan 2.6)."""
        self._forced_fullscreen = False
        if mode == FULLSCREEN:
            # Not shown yet: what was read from the settings is already right.
            if self.mode != FULLSCREEN and (self.isVisible() or not self._before_fullscreen[0]):
                self._before_fullscreen = (self.saveGeometry(), self.mode)
            self.showFullScreen()
        elif mode == MAXIMIZED:
            self.showMaximized()
        else:
            self.showNormal()
        self._sync_window_mode()

    def toggle_maximized(self):
        self.set_mode(winmode.toggled(self.mode, MAXIMIZED))

    def toggle_fullscreen(self):
        # showFullScreen() drops the maximized state: go back to it explicitly.
        self.set_mode(winmode.toggled(self.mode, FULLSCREEN, self._before_fullscreen[1]))

    def show_at_start(self, fullscreen=False):
        """Show the window as it was closed. ``fullscreen``: in full screen this
        time (the setting or --fullscreen), which is not remembered by itself."""
        if fullscreen or self._saved_fullscreen:
            self.set_mode(FULLSCREEN)
            self._forced_fullscreen = not self._saved_fullscreen
        else:
            self.show()

    def escape(self):
        if self.canvas.cancel_pick():
            return
        if self.canvas.selected:
            self.canvas.clear_selection()
            return
        if self.canvas.solo:
            self.canvas.set_solo(None)
        elif self.isFullScreen():
            self.toggle_fullscreen()

    def show_help(self):
        QMessageBox.information(self, "Keyboard and mouse", HELP)

    def open_log_folder(self):
        folder = log_dir()
        folder.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def copy_diagnostics(self):
        """Help > Copy diagnostics: GPU, driver, versions, the wall and recent
        errors, for a bug report (your home folder shows as ~)."""
        from .support import diagnostics
        _copy(diagnostics(self.canvas, self.cfg))
        self.toast("Diagnostics copied to the clipboard")

    def show_about(self):
        QMessageBox.about(
            self, f"About {APP_NAME}",
            f"<h3>{APP_NAME} {__version__}</h3>"
            f"<p>Up to {MAX_TILES} videos, GIFs and images at once.</p>"
            "<p>Based on MosaicPlayer by itsui. Built with mpv and Qt. "
            "License: GPL-3.0-or-later.</p>")

    def toast(self, text: str, ms: int = 3500, action: tuple[str, object] | None = None):
        """A notice at the top right, under the menu bar, with a ✕ (and ``action``:
        (button text, callback), e.g. Undo). It also goes in the footer bell's
        list, where it stays until you close it."""
        if self.notices and self.notices[0].text == text and action is None:
            self.notices[0].at = notices.Notice(text).at  # the same again: one entry
        else:
            notice = notices.Notice(text, action)
            if action is not None and action[1] == self.undo:
                # From the list later, Undo only while this is still the last step.
                step = self.history.last()
                notice.valid = lambda: step is not None and self.history.last() is step
            self.notices.insert(0, notice)
            del self.notices[notices.KEEP:]
            panel = self._notice_panel
            if panel is not None and shiboken6.isValid(panel):  # (open or not: it shows it next time)
                panel.add(notice)
        self.footer.set_notices(len(self.notices))
        self._toast.setText(text)
        self._toast.adjustSize()
        button, close = self._toast_action, self._toast_close
        self._toast_action_slot = action[1] if action else None
        h = self._toast.height()
        # At the top right, under the menu bar: off the library and the footer.
        if action:
            button.setText(action[0])
            button.adjustSize()
            button.setFixedHeight(h)
        width = self._toast.width() + 8 + (button.width() + 8 if action else 0) + h
        x = max(16, self.width() - 16 - width)
        y = self.centralWidget().mapTo(self, QPoint(0, 0)).y() + 12
        self._toast.move(x, y)
        self._toast.show()
        self._toast.raise_()
        right = x + self._toast.width() + 8
        if action:
            button.move(right, y)
            button.show()
            button.raise_()
            right += button.width() + 8
        else:
            button.hide()
        close.setFixedSize(h, h)
        close.move(right, y)
        close.show()
        close.raise_()
        self._toast_timer.start(min(ms, TOAST_MS))  # (gone quickly: the bell keeps it)

    def _hide_toast(self):
        self._toast.hide()
        self._toast_action.hide()
        self._toast_close.hide()
        self._toast_action_slot = None

    # --- notifications: the footer bell's list ----------------------------------------

    def notices_panel(self) -> notices.NoticePanel:
        panel = notices.NoticePanel(self.notices, self)
        panel.closed_one.connect(self.close_notice)
        panel.clear_all.connect(self.clear_notices)
        panel.acted.connect(self._notice_action)
        return panel

    def show_notices(self):
        panel = self._notice_panel = self.notices_panel()
        r = self.footer.controls()["notices"]
        at = self.footer.mapToGlobal(r.topRight().toPoint())
        panel.adjustSize()
        size = panel.sizeHint()
        panel.move(at - QPoint(size.width(), size.height() + 6))  # above the bell, at the right
        panel.show()

    def close_notice(self, notice):
        self.notices = [n for n in self.notices if n is not notice]
        self.footer.set_notices(len(self.notices))

    def clear_notices(self):
        self.notices = []
        self.footer.set_notices(0)
        self._hide_toast()

    def _notice_action(self, notice):
        """A notice's button from the list (Undo…): runs once, then the notice goes."""
        if notice.can_act():
            slot = notice.action[1]
            self.close_notice(notice)
            slot()

    def _run_toast_action(self):
        slot = self._toast_action_slot
        self._hide_toast()
        if slot is not None:
            slot()

    def _update_title(self):
        n = len(self.canvas.tiles)
        name = f" — {Path(self._playlist_path).stem}" if self._playlist_path else ""
        self.setWindowTitle(f"{APP_NAME}{name} — {n} file{'s' * (n != 1)}" if n else APP_NAME)
        self._empty.setVisible(n == 0)

    def changeEvent(self, event):
        if event.type() == QEvent.WindowStateChange:
            self._sync_window_mode()
        if event.type() == QEvent.WindowStateChange and self.cfg.pause_when_minimized:
            if self.isMinimized() and not self.canvas.all_paused():
                self._paused_by_minimize = True
                for t in self.canvas.tiles:
                    t.player.pause = True  # keep each tile's own paused state
            elif not self.isMinimized() and self._paused_by_minimize:
                self._paused_by_minimize = False
                self.canvas.resume_after_minimize()
        super().changeEvent(event)

    def closeEvent(self, event):
        # In full screen, save the geometry to return to, and full screen apart from it.
        full = self.mode == FULLSCREEN
        geometry = self._before_fullscreen[0] if full else None
        settings_file.update_section(
            "window", fullscreen=full and not self._forced_fullscreen,
            geometry=bytes((geometry or self.saveGeometry()).toBase64()).decode("ascii"))
        self._remember_library_width()
        self._remember_details_width()
        # Gone from the screen at once (also when closed minimized, from the
        # taskbar): stopping the players and threads below takes a moment, and
        # nothing should show meanwhile.
        for popup in (self._tag_picker, self.radial):
            if popup is not None:
                popup.hide()
        self.hide()
        if self._job is not None:  # a copy in progress: stop it cleanly (the original stays)
            self._job.cancel()
            self._job.wait(10)
        self.sidebar.remember_layout()
        self.cfg.save()
        self.save_session()
        self._idle_check.stop()
        self.prefingerprint.stop()  # before the cache closes with the sidebar's service
        self.sidebar.shutdown()
        self.canvas.shutdown()
        # Browse's preview has its own render threads: left running, Qt ended the
        # app with "QThread: Destroyed while thread is still running" (the crash
        # on closing seen 50+ times in Windows' log).
        self.preview.canvas.shutdown()
        self.library_db.close()
        super().closeEvent(event)


def _clock(seconds: float) -> str:
    """0:12, 1:02:03."""
    s = int(seconds)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


BACKGROUND_CHECK_MS = 2000  # how often background work checks whether something plays
INDEX_AFTER_START_MS = 20_000  # the library is indexed (for background fingerprints) after start


def _key(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def _within(key: str, folder_key: str) -> bool:
    """A path's key is ``folder_key`` itself or inside that folder (a moved file,
    or a file in a moved folder)."""
    return key == folder_key or key.startswith(folder_key.rstrip("\\/") + os.sep)


def _follow(path: str, moved: dict) -> str | None:
    """Where ``path`` is after the moves in ``moved`` (key of the old place -> the
    new path): the moved file itself, or a file in a moved folder; None if it
    didn't move."""
    k = _key(path)
    if k in moved:
        return moved[k]
    for old, new in moved.items():
        if _within(k, old):
            return os.path.join(new, os.path.abspath(path)[len(old.rstrip("\\/")) + 1:])
    return None


def _copy(text: str):
    from PySide6.QtWidgets import QApplication
    QApplication.clipboard().setText(text)
