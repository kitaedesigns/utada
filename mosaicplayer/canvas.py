"""The video wall: one OpenGL widget that draws every tile.

All mpv players render into framebuffers that belong to this widget's single
GL context, and the wall is composed with one blit per tile. That avoids
GridPlayer's design of one native window and one GL context per video.
"""

from __future__ import annotations

import logging
import os
import random
import threading
import time
from dataclasses import dataclass, replace

from PySide6.QtCore import (QEvent, QMimeData, QPoint, QPointF, QRect, QRectF, Qt, QTimer,
                            QUrl, Signal)
from PySide6.QtGui import (QColor, QCursor, QDrag, QFont, QFontMetricsF, QImage,
                           QOpenGLContext, QPainter, QPen, QPixmap)
from PySide6.QtOpenGL import QOpenGLTextureBlitter
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import QApplication, QToolTip

from . import dropwork, hoverbar, settings_file, tilequeue
from . import zoom as zoommath
from .audio import MasterAudio
from .config import Config
from .layout import (LayoutResult, Rect, filmstrip_layout, fixed_grid,
                     justified_columns, justified_rows, puzzle, smart_grid, toward_center)
from .playlist import GIF, IMAGE, VIDEO, Entry, media_kind, natural_key, siblings
from .render import Fence, RenderPool, sync_functions
from .options import NEXT, RANDOM
from .tile import DecoderPolicy, Tile

log = logging.getLogger(__name__)

GL_COLOR_BUFFER_BIT = 0x4000

QUICK_BUDGET_S = 0.12  # first puzzle layout, computed on the UI thread
REFINE_PASSES = 4  # background passes allowed to finish a large equal-area search
ANIMATION_S = 0.28  # tiles glide to new places when the layout changes
LAYOUT_CACHE_SIZE = 32
SIZE_STEPS = (0.35, 0.5, 0.71, 1.0, 1.41, 2.0, 2.83, 4.0)  # tile area multipliers (√2 apart)
SIZE_WAIT_S = 2.0  # how long new videos may hold the layout while reporting their size
DRAG_THRESHOLD_PX = 12  # Alt+drag to swap tiles
TILE_MIME = "application/x-diva-tile"  # a tile's file dragged by its handle
@dataclass
class TileState:
    """A closed tile, enough to bring it back (plan 2.10 undo)."""
    index: int
    entry: Entry
    zoom: float
    pan_x: float
    pan_y: float
    end_action: str
    solo: bool = False


ZOOM_MEMORY_LIMIT = 2000  # files whose zoom is remembered (oldest forgotten first)
ZOOM_BADGE_S = 1.5  # the "250%" badge stays this long after a change
MAX_TILES = 20  # the wall never holds more (6 decided 2026-11-20; 8, 12, 16, then 20 asked for 2026-12-12)
# Beyond FREE_TILES, a tile joins only while the wall's pictures add up to no
# more than MAX_WALL_PIXELS (decided 2026-12-11): 8 x 4K30 played at ~29 fps,
# 12 x 4K30 at 6-10 fps with the graphics memory full; 12 x 1080p60 at 60 fps.
FREE_TILES = 8
MAX_WALL_PIXELS = 8 * 3840 * 2160
WALL_FULL_TEXT = "The wall can't play more at this resolution (about 8 4K videos at once)"
ACCENT = QColor(76, 141, 255)  # the plan's single blue accent (#4C8DFF)


class Canvas(QOpenGLWidget):
    tiles_changed = Signal()
    selection_changed = Signal()
    message = Signal(str)
    # A video's bookmarks changed (B, Delete bookmark): path, before, after, what
    # happened. The window makes it one undo step.
    bookmarks_edited = Signal(str, object, object, str)
    hover_changed = Signal()  # the tile under the mouse changed (the Details panel)
    info_requested = Signal(object, object)  # middle click on a tile: (tile, global QPoint)
    solo_changed = Signal()  # a tile was focused, or the wall came back
    _layout_done = Signal(int, object)

    def __init__(self, config: Config, parent=None):
        super().__init__(parent)
        self.cfg = config
        self.policy = self._make_policy()
        self.tiles: list[Tile] = []
        self._unchecked: set[Tile] = set()  # joined past FREE_TILES, size not known yet
        self._limit_note = False  # a "too many playing" notice is on its way
        self.rects: list[Rect] = []
        self._layout_tiles: list[Tile] = []
        self._layout_mode_now = ""  # the engine of the last layout ("puzzle", "grid", ...)
        self.layout_info: LayoutResult | None = None
        self.solo: Tile | None = None
        self.featured: Tile | None = None  # expanded: big, the rest in a strip on the right
        self.hovered: Tile | None = None
        self.dragging_tile: Tile | None = None  # its file is being dragged (the handle)
        self.full_width_bars = False  # Browse mode's preview: the timeline spans the video
        # Browse mode's preview: the controls stay up, at the bottom centre of the
        # preview (not of the picture), since only one video plays there.
        self.sticky_bars = False
        # Browse mode's preview: the plain wheel zooms over the top two thirds of
        # the preview and scrubs over the bottom third (the black around the
        # picture too); it never changes the file.
        self.wheel_seeks = False
        # Browse's preview: a click on a GIF or image calls this with +1 (the
        # library's next file) instead of pausing.
        self.click_still = None
        self.never_crop = False  # Browse mode's preview: the whole picture, always
        self.name_tile: Tile | None = None  # the mouse is over this tile's top centre
        self.last_hovered: Tile | None = None  # stays when the mouse leaves the wall
        self.show_hud = False
        self._seed = 0
        self._layout_generation = 0
        self._frame_times: list[float] = []
        self._press: tuple[QPointF, Tile] | None = None
        self._dragging = False
        self._press_on_title = False  # the press was on a tile's title (drag to swap)
        self._click_paused = None  # the tile the last click paused or played
        # What a left-drag does (plan 2.9): "scrub" a video, "swap" with Alt, or "none".
        self._press_mode = "none"
        self._scrub: dict | None = None  # tile, start, target, x0, width, wheel
        self._pan: tuple[Tile, QPointF] | None = None  # middle-drag on a zoomed tile
        # Multi-select (plan 2.10): Ctrl+click, Shift+click, Ctrl+A.
        self.selected: list[Tile] = []
        self._select_anchor: Tile | None = None
        self._selection_bar: dict[str, QRectF] = {}  # "remove", "clear" -> where to click
        # Set by the window: closing tiles goes through it so it can be undone.
        self.remove_handler = None
        # Plan 2.11, set by the window: the bar's "Move to…" button and the
        # destination chips ((label, color), the first three destinations).
        self.send_handler = None  # (tiles, destination index, copy)
        self.move_menu_handler = None  # (tiles, global QPoint)
        self.store = None  # the library database: each file's flip and bookmarks
        self.chips: list[tuple[str, str]] = []
        self._wheel_scrub_end = QTimer(self, singleShot=True, interval=350)
        self._wheel_scrub_end.timeout.connect(self._end_wheel_scrub)
        # "Remember zoom per file" (plan 2.9): path -> [zoom, pan x, pan y].
        self._zoom_memory: dict | None = None  # read from settings.json when first needed
        self._save_zoom_timer = QTimer(self, singleShot=True, interval=1000)
        self._save_zoom_timer.timeout.connect(self._save_zoom_memory)
        self.pool: RenderPool | None = None  # created once the GL context exists
        self._blitter: QOpenGLTextureBlitter | None = None
        self._unassigned: list[Tile] = []
        # Master volume and mute (plan 2.5), shared by every tile.
        self.master = MasterAudio(config.master_volume, config.master_muted,
                                  config.solo_audio, self)
        self.master.changed.connect(self._apply_master)
        self.tiles_changed.connect(self._sync_solo_audio)
        self._previous_rects: dict[int, Rect] = {}  # tile id -> rect before the change
        self._layout_cache: dict = {}  # finished layouts by videos/window/settings
        self._shown_size = (0, 0)  # canvas size the current layout was made for
        self._refine_token = 0  # bumped per background search; older ones stop
        self._overlay_image: QImage | None = None  # cached static overlays
        self._overlay_key = None
        self._wheel_key = None  # (tile, action) the wheel deltas below belong to
        self._wheel_accum = 0
        self._wheel_time = 0.0
        self._animation_start = 0.0
        # While files are dragged over the wall: (message, tile that a drop replaces).
        self.drop_hint: tuple[str, Tile | None] | None = None
        # Waiting for a click on the tile to replace: (message, callback(tile)).
        self.pick: tuple[str, object] | None = None
        self._pick_done_at = 0.0

        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)

        self._relayout_timer = QTimer(self, singleShot=True, interval=120)
        self._relayout_timer.timeout.connect(self._relayout_now)
        self._layout_done.connect(self._apply_layout)

        # The zoom dock (zoomdock.py): while a video is zoomed in, a zoom slider
        # and Reset at the top centre. It drives the last tile zoomed; a timer
        # hides it when that tile is gone, replaced or back at fit.
        from .zoomdock import ZoomDock
        self.zoom_dock = ZoomDock(self)
        self.zoom_dock.zoom_set.connect(self._dock_zoom)
        self.zoom_dock.reset.connect(
            lambda: self._dock_tile is not None and self.reset_zoom(self._dock_tile))
        self._dock_tile: Tile | None = None
        self._dock_timer = QTimer(self, interval=300)
        self._dock_timer.timeout.connect(self._sync_zoom_dock)

        # Progress bars and the stats overlay need repainting even when videos are
        # paused; the timer only runs while one of them is on screen.
        self._overlay_timer = QTimer(self, interval=250)
        self._overlay_timer.timeout.connect(self.update)
        # Next mode (plan 2.13): images and GIFs move on after a display time.
        self._still_timer = QTimer(self, interval=250)
        self._still_timer.timeout.connect(self._advance_stills)
        self._still_timer.start()

        self._cursor_timer = QTimer(self, singleShot=True)
        self._cursor_timer.timeout.connect(self._hide_cursor)

        # Hover controls (plan 2.4): one tile's bars at a time, faded in and out.
        self._bar_tile: Tile | None = None
        self._bar_opacity = 0.0
        self._bar_fade: tuple[float, float, float] = (0.0, 0.0, 0.0)  # from, to, start time
        self._bar_hot: str | None = None  # control under the mouse
        self._bar_drag: tuple[str, Tile] | None = None  # ("seek" | "volume", tile) while dragging
        self._bar_idle = QTimer(self, singleShot=True, interval=hoverbar.IDLE_MS)
        self._bar_idle.timeout.connect(self._bar_idle_timeout)
        self._bar_timer = QTimer(self, interval=16)  # runs only while fading
        self._bar_timer.timeout.connect(self._bar_step)

    def _make_policy(self) -> DecoderPolicy:
        c = self.cfg
        return DecoderPolicy(c.decoder_mode, c.gpu_budget_mpx, c.max_gpu_tiles,
                             c.auto_threshold_mpx, c.hwdec_api)

    # --- tile management ----------------------------------------------------

    def add_entries(self, entries: list[Entry], keep_missing=False):
        """Add tiles for local files that exist, never more than MAX_TILES in all.

        MainWindow.load filters and explains first; this is the last guard.
        ``keep_missing``: files that are gone still get a tile, which says so
        (a restored session, plan 2.8: you see what was there and can close it).
        """
        added = 0
        for entry in entries:
            # Web addresses are not played: the app is local-only (plan rule 7).
            if "://" in entry.path or not (keep_missing or os.path.isfile(entry.path)):
                continue
            if len(self.tiles) >= MAX_TILES:
                break
            self._add_tile(entry)
            added += 1
        missing = len(entries) - added
        if missing:
            self.message.emit(f"Skipped {missing} file{'s' * (missing > 1)}")
        self.schedule_relayout()
        self.tiles_changed.emit()

    def wall_pixels(self) -> int:
        """Picture pixels of every tile whose size is known."""
        return sum(t.size[0] * t.size[1] for t in self.tiles)

    def admit(self, sizes: list) -> int:
        """How many of these new files (picture pixels each, None if not known
        yet) fit on the wall, in order: the count and the resolution budget."""
        n, total = len(self.tiles), self.wall_pixels()
        for i, px in enumerate(sizes):
            if n >= MAX_TILES or (n >= FREE_TILES and total + (px or 0) > MAX_WALL_PIXELS):
                return i
            n, total = n + 1, total + (px or 0)
        return len(sizes)

    def _check_budget(self, tile: Tile):
        """A file whose size wasn't known when it joined turned out too big for
        the wall: take it off again (it never played for long) and say why."""
        if (tile not in self._unchecked or tile not in self.tiles
                or len(self.tiles) <= FREE_TILES or self.wall_pixels() <= MAX_WALL_PIXELS):
            self._unchecked.discard(tile)
            return
        self._unchecked.discard(tile)
        name = tile.title
        self.remove_tiles([tile])
        self.message.emit(f"{WALL_FULL_TEXT}. Not added: {name}")

    def _add_tile(self, entry: Entry) -> Tile:
        # A "Play folder in a tile" tile goes through its queue (plan 2.7); a tile
        # restored from the session keeps its own mode (plan 2.13).
        own = entry.end_action or (NEXT if entry.queue else "")
        end_action = own or self.cfg.end_action
        entry.end_action = own
        tile = Tile(entry, self.policy, end_action, self.cfg.scaling, self,
                    background=self.cfg.background, checker=self.cfg.transparency == "checker",
                    crop=self._crop(), master=self.master)
        tile.aspect_changed.connect(lambda t=tile: self._on_aspect(t))
        tile.failed.connect(self.update)
        tile.reached_end.connect(lambda t=tile: self._on_reached_end(t))
        tile.play_gate = self._may_play
        tile.store = self.store
        tile.load_view(new_file=False)  # a wall layout's own flip stays if never set
        if not entry.paused and not self._may_play(tile):
            tile.set_paused(True)  # over the limit of videos playing at once
            tile.limited = True
        if self.pool is not None:
            self.pool.add(tile)
        else:
            self._unassigned.append(tile)
            self._make_pool()  # GL is ready but the pool was still to come
        self.tiles.append(tile)
        if len(self.tiles) > FREE_TILES:
            self._unchecked.add(tile)
        return tile

    # --- limits and failures (Phase 3) -------------------------------------------

    def _may_play(self, tile: Tile) -> bool:
        """May ``tile`` start playing? "Videos playing at once" (0 = Auto: no count;
        the wall's resolution budget keeps it smooth). Only videos count."""
        limit = self.cfg.max_playing
        if not limit or tile.entry.kind != VIDEO:
            return True
        playing = sum(1 for t in self.tiles if t is not tile and t.entry.kind == VIDEO
                      and not t.paused and not t.error)
        if playing < limit:
            return True
        if not self._limit_note:  # one notice for a whole batch
            self._limit_note = True
            QTimer.singleShot(0, self._say_limit)
        return False

    def _say_limit(self):
        self._limit_note = False
        n = self.cfg.max_playing
        self.message.emit(f"At most {n} video{'s' * (n != 1)} play at once (Settings > "
                          "Playback); the others wait, paused. Pause one to play another.")

    def error_buttons(self, tile: Tile) -> list[tuple[str, QRectF]]:
        """Retry and Remove on a tile that failed, if it has room for them."""
        r = self._rect_of(tile)
        if r is None or not tile.error or r.width() < 190 or r.height() < 100:
            return []
        w, h, gap = 80, 28, 10
        top = r.center().y() + 12
        left = r.center().x() - w - gap / 2
        return [("retry", QRectF(left, top, w, h)), ("remove", QRectF(left + w + gap, top, w, h))]

    def retry_tile(self, tile: Tile):
        """Open a failed tile's file again (it may be back, or readable now)."""
        if tile not in self.tiles:
            return
        if not os.path.isfile(tile.entry.path):
            tile.error = "file not found"
            self.message.emit(f"Still not found: {os.path.basename(tile.entry.path)}")
            self.update()
            return
        tile.replace(tile.entry.path)
        tile.set_paused(False)
        self.schedule_relayout()
        self.update()

    def sync_hidden_video(self):
        """Tiles nobody can see (another one focused, the window minimised or the
        wall hidden) decode no video while they play; shown again, they do."""
        win = self.window()
        gone = not self.isVisible() or (win is not None and win.isMinimized())
        for t in self.tiles:
            unseen = gone or (self.solo is not None and t is not self.solo)
            t.set_video_hidden(unseen and (not t.paused or t._video_hidden))

    # --- removing and restoring (plan 2.10) ----------------------------------------

    def request_remove(self, tiles: list[Tile]):
        """Close tiles the way the user asked to (X, Del): undoable via the window."""
        tiles = [t for t in tiles if t in self.tiles]
        if not tiles:
            return
        if self.remove_handler is not None:
            self.remove_handler(tiles)
        else:
            self.remove_tiles(tiles)

    def remove_tiles(self, tiles: list[Tile]) -> list[TileState]:
        """Close several tiles at once; returns what restore_tiles needs to bring
        them back (each player is freed now; only these small records stay)."""
        tiles = [t for t in self.tiles if t in tiles]  # wall order, no duplicates
        if not tiles:
            return []
        self.cancel_pick()
        states = []
        for tile in tiles:
            tile.snapshot_position()
            entry = replace(tile.entry, queue=list(tile.entry.queue), extra=dict(tile.entry.extra))
            entry.paused = tile.paused
            states.append(TileState(self.tiles.index(tile), entry, tile.zoom, tile.pan_x,
                                    tile.pan_y, tile.end_action, self.solo is tile))
        if self.solo in tiles:
            self.set_solo(None)
        if self.featured in tiles:
            self.featured = None
        for tile in tiles:
            self._unchecked.discard(tile)
            self._destroy_tile(tile)
        gone = {id(t) for t in tiles}
        self.tiles = [t for t in self.tiles if id(t) not in gone]
        self._forget_from_layout(gone)
        self.selected = [t for t in self.selected if id(t) not in gone]
        self.hovered = None
        self.schedule_relayout()
        self.tiles_changed.emit()
        self.selection_changed.emit()
        return states

    def restore_tiles(self, states: list[TileState]) -> list[Tile]:
        """Put removed tiles back where they were, with their volume, zoom,
        position and end action. Tiles that no longer fit (the wall filled up
        meanwhile) are left out; returns the tiles made."""
        made = []
        for state in sorted(states, key=lambda s: s.index):
            if len(self.tiles) >= MAX_TILES:
                self.message.emit(f"The wall is full ({MAX_TILES} tiles): not everything "
                                  "came back")
                break
            entry = replace(state.entry, queue=list(state.entry.queue),
                            extra=dict(state.entry.extra))
            tile = self._add_tile(entry)
            self.tiles.remove(tile)
            self.tiles.insert(min(state.index, len(self.tiles)), tile)
            tile.set_end_action(state.end_action)
            if state.zoom:
                tile.set_view(state.zoom, state.pan_x, state.pan_y, badge=False)
            made.append(tile)
            if state.solo:
                self.set_solo(tile)
        self.schedule_relayout()
        self.tiles_changed.emit()
        return made

    # --- selection (plan 2.10) ------------------------------------------------------

    def set_selected(self, tiles):
        tiles = [t for t in self.tiles if t in tiles]
        if tiles != self.selected:
            self.selected = tiles
            self.selection_changed.emit()
            self.update()

    def select_all(self):
        self.set_selected(list(self.tiles))

    def clear_selection(self):
        self.set_selected([])

    def _toggle_selected(self, tile: Tile):
        chosen = [t for t in self.selected if t is not tile]
        if len(chosen) == len(self.selected):
            chosen.append(tile)
        self._select_anchor = tile
        self.set_selected(chosen)

    def _select_range(self, tile: Tile):
        anchor = self._select_anchor if self._select_anchor in self.tiles else None
        if anchor is None:
            self._toggle_selected(tile)
            return
        a, b = sorted((self.tiles.index(anchor), self.tiles.index(tile)))
        self.set_selected(self.tiles[a:b + 1])

    @property
    def targets(self) -> list[Tile]:
        """What Delete (and later Send to folder) acts on: the selected tiles,
        else the current one."""
        if self.selected:
            return list(self.selected)
        return [self.current] if self.current is not None else []

    @property
    def current(self) -> Tile | None:
        """The tile keyboard commands act on (plan 2.3), in this order: the one
        under the mouse; the focused one; the one last under the mouse; the
        only one. (Selected tiles join this list with multi-select in 2.10.)"""
        for tile in (self.hovered, self.solo, self.last_hovered):
            if tile is not None and tile in self.tiles:
                return tile
        return self.tiles[0] if len(self.tiles) == 1 else None

    @property
    def room(self) -> int:
        """How many more tiles fit on the wall."""
        return max(0, MAX_TILES - len(self.tiles))

    def replace_tile(self, tile: Tile, path: str, start: float = 0.0):
        """Show another file in an existing tile, reusing its player (from
        ``start`` seconds if given)."""
        if tile not in self.tiles:
            return
        tile.replace(path, start)
        if len(self.tiles) > FREE_TILES:
            self._unchecked.add(tile)
        self.schedule_relayout()
        self.tiles_changed.emit()

    # --- choosing a tile with a click ----------------------------------------

    def begin_pick(self, text: str, on_pick):
        """Wait for a click on a tile, then call ``on_pick(tile)``. Esc cancels."""
        self.pick = (text, on_pick)
        self._sync_overlay_timer()
        self.update()

    def cancel_pick(self) -> bool:
        """End a pending pick; True if there was one."""
        if self.pick is None:
            return False
        self.pick = None
        self.update()
        return True

    def set_drop_hint(self, hint: tuple[str, Tile | None] | None):
        if hint != self.drop_hint:
            self.drop_hint = hint
            self.update()

    def _destroy_tile(self, tile: Tile):
        tile.closed = True  # from here on, mpv's late reports are ignored
        if self.pool is not None:
            self.pool.remove(tile)  # waits until its GL objects are freed
        if tile in self._unassigned:
            self._unassigned.remove(tile)
        tile.close()
        # The canvas is the tile's Qt parent, which would keep it (and its
        # player wrapper) alive forever; detach and delete it.
        for signal in (tile.aspect_changed, tile.failed, tile.reached_end):
            signal.disconnect()
        tile.setParent(None)
        tile.deleteLater()
        if self.hovered is tile:
            self.hovered = None
        if self.last_hovered is tile:
            self.last_hovered = None  # don't keep a closed player alive
        if self._bar_tile is tile:
            self._bar_tile, self._bar_opacity, self._bar_hot = None, 0.0, None
            self._bar_timer.stop()
            QToolTip.hideText()
        if self._bar_drag is not None and self._bar_drag[1] is tile:
            self._bar_drag = None

    def remove_tile(self, tile: Tile):
        if tile not in self.tiles:
            return
        if tile in self.selected:
            self.selected.remove(tile)
            self.selection_changed.emit()
        self.cancel_pick()  # the wall changed under the question
        if self.solo is tile:
            self.set_solo(None)
        if self.featured is tile:
            self.featured = None
        self._destroy_tile(tile)
        self.tiles.remove(tile)
        self._forget_from_layout({id(tile)})
        self.hovered = None
        self.schedule_relayout()
        self.tiles_changed.emit()

    def clear(self):
        self.cancel_pick()
        self.set_solo(None)
        self.featured = None
        if self.selected:
            self.selected = []
            self.selection_changed.emit()
        for tile in self.tiles:
            self._destroy_tile(tile)
        self._forget_from_layout({id(t) for t in self.tiles})
        self.tiles.clear()
        self.hovered = None
        self.schedule_relayout()
        self.tiles_changed.emit()

    def _forget_from_layout(self, ids: set[int]):
        """Drop closed tiles from what's drawn and clickable until the next layout."""
        # A layout still being computed for the old set would put them back
        # (clickable, and keeping the closed players alive): ignore it.
        self._layout_generation += 1
        self._refine_token += 1
        kept = [(t, r) for t, r in zip(self._layout_tiles, self.rects) if id(t) not in ids]
        self._layout_tiles = [t for t, _ in kept]
        self.rects = [r for _, r in kept]
        self.update()

    def reload_all(self):
        """Recreate every player (needed after decoder or scaling changes)."""
        self.snapshot_positions()
        entries = [t.entry for t in self.tiles]
        enhanced = {id(t.entry): t.enhance for t in self.tiles if t.enhance}
        self.clear()
        self.policy = self._make_policy()
        if self.pool is not None and len(self.pool.workers) != self.cfg.render_threads:
            self.pool.stop()
            self.pool = RenderPool(self.context(), self.cfg.render_threads)
            self.pool.frames_ready.connect(self._on_frames_ready)
        self.add_entries(entries)
        for t in self.tiles:  # Enhance stays on where it was
            if id(t.entry) in enhanced:
                t.set_enhance(enhanced[id(t.entry)])

    def entries(self) -> list[Entry]:
        return [t.entry for t in self.tiles]

    def snapshot_positions(self):
        for t in self.tiles:
            t.snapshot_position()

    def _on_aspect(self, tile: Tile):
        if tile not in self.tiles:
            return  # closed while the notification was queued
        if tile in self._unchecked:
            self._check_budget(tile)
            if tile not in self.tiles:
                return
        tile.apply_decoder_policy()
        self.schedule_relayout()
        self._restore_zoom(tile)
        # The decoder has started; give it a moment to settle, then say so if
        # hardware decoding didn't work out (plan 2.2: never silently).
        path = tile.entry.path
        # (Tied to the canvas: a closed window's check never runs or keeps the tile.)
        QTimer.singleShot(1500, self, lambda: self._check_decoder(tile, path))

    def _check_decoder(self, tile: Tile, path: str):
        if tile not in self.tiles or tile.entry.path != path or not tile.software_fallback:
            return
        log.warning("%s: hardware decoding not available, decoding on the CPU", tile.title)
        self.message.emit(f"{tile.title}: the GPU can't decode this video; "
                          "it plays with software decoding")

    def apply_look(self):
        """Settings changed: background, transparency and cropping, in every tile."""
        for t in self.tiles:
            t.set_look(self.cfg.background, self.cfg.transparency == "checker",
                       self._crop())

    def _crop(self) -> bool:
        """Tiles fill their cell by cropping ("Allow cropping"); never in Browse's
        preview, which always shows the whole picture."""
        return self.cfg.max_crop > 0 and not self.never_crop

    def _on_reached_end(self, tile: Tile):
        if tile not in self.tiles:
            return
        if tile.end_action == NEXT:
            # keep-open paused the ended file; the next one plays
            if self.advance(tile, 1, quiet=True):
                tile.set_paused(False)
        elif tile.end_action == RANDOM:
            if self.replace_with_random(tile, quiet=True):
                tile.set_paused(False)

    # --- queues (plan 2.13) ---------------------------------------------------

    def queue_of(self, tile: Tile, kinds=(VIDEO, GIF, IMAGE)) -> list[str]:
        """The files ``tile`` steps through: its own queue, else its folder in the
        library's current sort order and type filter. Files shown in other tiles
        are left out unless duplicates are allowed."""
        queue = tile.entry.queue
        if queue:
            files = [f for f in queue if media_kind(f) in kinds]
        else:
            files = [f for f in tilequeue.implicit_queue(
                tile.entry.path, self.cfg.library_sort, self.cfg.library_sort_desc,
                self.cfg.library_kind) if media_kind(f) in kinds]
        if not self.cfg.allow_duplicates:
            here = os.path.normcase(os.path.abspath(tile.entry.path))
            elsewhere = {os.path.normcase(os.path.abspath(t.entry.path))
                         for t in self.tiles if t is not tile} - {here}
            files = [f for f in files if os.path.normcase(os.path.abspath(f)) not in elsewhere]
        return files

    def next_for(self, tile: Tile, step: int = 1, skip=()) -> str | None:
        """The file ``tile`` would show next (None: nothing, or the end with "stop").
        ``skip``: paths to pass over (files about to be moved away)."""
        gone = {os.path.normcase(os.path.abspath(p)) for p in skip}
        files = [f for f in self.queue_of(tile)
                 if os.path.normcase(os.path.abspath(f)) not in gone
                 or os.path.normcase(os.path.abspath(f))
                 == os.path.normcase(os.path.abspath(tile.entry.path))]
        following = tilequeue.step(tile.entry.path, files, step, self.cfg.queue_end)
        if following and os.path.normcase(os.path.abspath(following)) in gone:
            return None
        return following

    def advance(self, tile: Tile, step: int = 1, quiet=False) -> bool:
        following = self.next_for(tile, step)
        if following is None:
            if not quiet:
                self.message.emit("End of the queue" if self.cfg.queue_end == "stop"
                                  else "No other files to show")
            return False
        self.replace_tile(tile, following)
        return True

    def _advance_stills(self):
        """Next mode: an image after ``still_seconds``; a GIF after whole cycles
        of at least that long. Paused or hidden tiles wait."""
        now = time.perf_counter()
        for tile in list(self.tiles):
            kind = tile.entry.kind
            if (tile.end_action != NEXT or kind not in (GIF, IMAGE) or tile.shown_at is None
                    or tile.error or (kind == GIF and tile.paused)
                    or (self.solo is not None and tile is not self.solo)):
                continue
            hold = self.cfg.still_seconds
            if kind == GIF:
                hold = tilequeue.gif_hold(hold, tile.duration)
            if now - tile.shown_at >= hold:
                tile.shown_at = None  # once; the next file sets it again
                if not self.advance(tile, 1, quiet=True):
                    tile.shown_at = now  # nothing else to show: try again later

    # --- layout -------------------------------------------------------------

    @property
    def layout_seed(self) -> int:
        """Which of the equally good puzzle arrangements is shown (R changes it)."""
        return self._seed

    def set_seed(self, seed: int):
        if seed != self._seed:
            self._seed = seed
            self.schedule_relayout()

    def schedule_relayout(self, reshuffle=False):
        if reshuffle:
            self._seed += 1
        self._relayout_timer.start()

    def _visible_tiles(self) -> list[Tile]:
        return [self.solo] if self.solo else list(self.tiles)

    def _layout_key(self, tiles, w, h):
        c = self.cfg
        return (c.layout_mode if len(tiles) > 1 else "single",
                tuple(id(t) for t in tiles), tuple(round(t.aspect, 3) for t in tiles),
                tuple(t.entry.size_weight for t in tiles), round(w), round(h), c.gap,
                round(c.max_crop, 3), c.size_balance, self._seed, c.fixed_cols, c.fixed_rows,
                id(self.featured) if self.featured in tiles else None)

    def _relayout_now(self):
        tiles = self._visible_tiles()
        # Videos report their size a moment after opening. Wait for them (up to
        # SIZE_WAIT_S) instead of reshuffling once per video while they load.
        now = time.monotonic()
        if any(not t.aspect_known and not t.error and now - t.created < SIZE_WAIT_S
               for t in tiles):
            self._relayout_timer.start(150)
            return
        self._layout_generation += 1
        generation = self._layout_generation
        if not tiles:
            self._apply_layout(generation, (tiles, LayoutResult([], 0, 1, 0), None))
            return
        dpr = self.devicePixelRatioF()
        w, h = self.width() * dpr, self.height() * dpr
        if w < 2 or h < 2:
            return  # minimised or not shown yet; lay out when there's room
        key = self._layout_key(tiles, w, h)
        cached = self._layout_cache.get(key)
        if cached is not None:
            # Same videos, window and settings as a layout we already made
            # (e.g. coming back from focusing one video): reuse it exactly.
            self._apply_layout(generation, (tiles, cached, key))
            return
        aspects = [t.aspect for t in tiles]
        weights = [t.entry.size_weight for t in tiles]
        c = self.cfg
        gap = c.gap * dpr
        mode = "grid" if len(tiles) == 1 else c.layout_mode
        if mode in ("grid", "rows", "columns") and any(w != 1.0 for w in weights):
            mode = "puzzle"  # a tile made bigger or smaller: lay out by size
        self._layout_mode_now = mode  # (the puzzle's pictures go toward the middle)
        if self.never_crop and len(tiles) == 1:
            # Browse's preview: the tile is the whole pane (mpv letterboxes the
            # picture in it), so a zoomed picture uses the room beside it too.
            result = LayoutResult([Rect(0.0, 0.0, w, h)], 1.0, 1.0, 0.0)
        elif self.featured in tiles and len(tiles) > 1:
            result = filmstrip_layout(aspects, w, h, tiles.index(self.featured), gap)
        elif mode == "grid":
            result = smart_grid(aspects, w, h, gap)
        elif mode == "fixed-grid":
            result = fixed_grid(aspects, w, h, c.fixed_cols, c.fixed_rows, gap)
        elif mode == "rows":
            result = justified_rows(aspects, w, h, gap=gap, max_crop=c.max_crop)
        elif mode == "columns":
            result = justified_columns(aspects, w, h, gap=gap, max_crop=c.max_crop)
        else:
            args = dict(gap=gap, max_crop=c.max_crop, balance=c.size_balance, seed=self._seed,
                        weights=weights)
            same_videos = (set(map(id, tiles)) == set(map(id, self._layout_tiles))
                           and self._shown_size == (round(w), round(h)))
            if not same_videos:
                # New or removed videos, or a new window size: tiles need a place
                # right away, so show a quick layout until the refined one is ready.
                self._apply_layout(generation, (tiles, puzzle(
                    aspects, w, h, time_budget=QUICK_BUDGET_S, quick=True, **args), None))
            # Otherwise (a size or setting change) keep the current layout on
            # screen and glide to the refined one when it's done.

            def emit(result):
                if result is None:
                    return  # superseded by a newer search
                try:
                    self._layout_done.emit(generation, (tiles, result, key))
                except RuntimeError:
                    pass  # window closed while the layout was being refined

            # Only one background search at a time: a newer one (say, while the
            # window is being resized) makes the older stop. Focusing a single
            # video doesn't start a search, so the full layout still finishes
            # and is cached for when you come back.
            self._refine_token += 1
            token = self._refine_token

            def refine():
                # Show the first good result at once; deeper passes may improve it.
                for attempt in range(REFINE_PASSES):
                    result = puzzle(aspects, w, h, time_budget=c.layout_effort, on_progress=emit,
                                    abort=lambda: self._refine_token != token, **args)
                    if result is None:
                        return  # superseded
                    if (result.method == "equal" or c.size_balance == "fill"
                            or attempt == REFINE_PASSES - 1):
                        emit(result)
                        return
                    # The equal-area search ran out of time. Its memo keeps the work
                    # done so far, so another pass finishes it instead of settling
                    # for the uneven fallback layout.

            threading.Thread(target=refine, daemon=True).start()
            return
        self._apply_layout(generation, (tiles, result, key))

    def _apply_layout(self, generation: int, payload):
        tiles, result, key = payload
        if key is not None:
            self._remember_layout(key, result)
        if generation != self._layout_generation:
            return  # a newer layout is on its way
        if (getattr(self, "_layout_mode_now", "") == "puzzle" and len(tiles) > 1
                and not self._crop() and self.featured not in tiles):
            # Letterboxed puzzle tiles: the black goes to the outer edges.
            dpr = self.devicePixelRatioF()
            result = toward_center(result, [t.aspect for t in tiles],
                                   self.width() * dpr, self.height() * dpr)
        dpr = self.devicePixelRatioF()
        self._shown_size = (round(self.width() * dpr), round(self.height() * dpr))
        old = {id(t): self._shown_rect(t, r) for t, r in zip(self._layout_tiles, self.rects)}
        self._previous_rects = old
        self._animation_start = time.perf_counter()
        self._layout_tiles = tiles
        self.rects = result.rects
        self.layout_info = result
        self.update()

    def _on_frames_ready(self):
        if self.pool is None:
            return  # shutting down
        self.pool.acknowledge()
        self.update()

    def _remember_layout(self, key, result: LayoutResult):
        self._layout_cache.pop(key, None)
        self._layout_cache[key] = result
        while len(self._layout_cache) > LAYOUT_CACHE_SIZE:
            self._layout_cache.pop(next(iter(self._layout_cache)))

    def _shown_rect(self, tile: Tile, final: Rect) -> Rect:
        """Where the tile is drawn right now (mid-animation if one is running)."""
        start = self._previous_rects.get(id(tile))
        t = (time.perf_counter() - self._animation_start) / ANIMATION_S
        if start is None or t >= 1.0:
            return final
        e = 1 - (1 - t) ** 3  # ease out
        return Rect(start.x + (final.x - start.x) * e, start.y + (final.y - start.y) * e,
                    start.w + (final.w - start.w) * e, start.h + (final.h - start.h) * e)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.schedule_relayout()
        if self.zoom_dock.isVisible():
            self.zoom_dock.place(self.width())

    def event(self, event):
        # Moving to a screen with another scale factor changes the size in device
        # pixels without a resize event; lay out again for the new screen.
        if event.type() == QEvent.DevicePixelRatioChange:
            self.schedule_relayout()
        return super().event(event)

    # --- painting -----------------------------------------------------------

    def initializeGL(self):
        # For the diagnostics overlay (plan 2.12): which GPU and driver draw the wall.
        f = self.context().functions()
        GL_VENDOR, GL_RENDERER, GL_VERSION = 0x1F00, 0x1F01, 0x1F02
        self.gl_info = {k: (f.glGetString(v) or "?") for k, v in
                        (("vendor", GL_VENDOR), ("renderer", GL_RENDERER),
                         ("version", GL_VERSION))}
        log.info("OpenGL: %s, %s, %s", self.gl_info["vendor"], self.gl_info["renderer"],
                 self.gl_info["version"])
        self._blitter = QOpenGLTextureBlitter()
        self._blitter.create()
        # Phase 3 startup: the render threads' OpenGL contexts (~0.4 s with the
        # NVIDIA driver) are made a second after the window is up, or at once
        # when a tile needs them, so the empty window shows and responds sooner.
        self._pool_allowed = True
        if self._unassigned:
            self._make_pool()
        else:
            QTimer.singleShot(1000, self._make_pool)

    def _make_pool(self):
        if self.pool is not None or not getattr(self, "_pool_allowed", False):
            return
        self.pool = RenderPool(self.context(), self.cfg.render_threads)
        self.pool.frames_ready.connect(self._on_frames_ready)
        for tile in self._unassigned:
            self.pool.add(tile)
        self._unassigned.clear()

    def _sync_enhance(self):
        """Enhanced tiles get their shaders only while drawn larger than their
        source (zoom included); the others have none (plan 2.16)."""
        dpr = self.devicePixelRatioF()
        for tile in self.tiles:
            if not tile.enhance and not tile.enhancing():
                continue
            r = self.video_rect(tile) if tile.size[0] else None
            scale = 0.0
            if r is not None and tile.size[0] and tile.size[1]:
                scale = min(r.width() * dpr / tile.size[0], r.height() * dpr / tile.size[1])
                scale *= 2.0 ** tile.zoom  # mpv's video-zoom is a power of two
            tile.set_drawn_scale(scale)

    def paintGL(self):
        if any(t.enhance or t.enhancing() for t in self.tiles):
            # Just after this paint: a shader change asks mpv for a new frame,
            # which must not land in the middle of drawing this one.
            QTimer.singleShot(0, self._sync_enhance)
        p = QPainter(self)
        # Raw GL (clear + texture blits) must be bracketed so QPainter's own
        # GL state is saved and restored around it.
        p.beginNativePainting()
        f = QOpenGLContext.currentContext().functions()
        bg = QColor(self.cfg.background)
        f.glClearColor(bg.redF(), bg.greenF(), bg.blueF(), 1.0)
        f.glClear(GL_COLOR_BUFFER_BIT)
        dpr = self.devicePixelRatioF()
        viewport = QRect(0, 0, int(self.width() * dpr), int(self.height() * dpr))
        f.glViewport(0, 0, viewport.width(), viewport.height())
        blitter = self._blitter
        blitter.bind()
        drawn = []  # targets read this frame: their buffers get a fence below
        released = []  # workers' write fences waited for (released after the frame)
        for tile, rect in zip(self._layout_tiles, self.rects):
            if tile not in self.tiles:
                continue
            # Render at the final size; mid-animation the texture is just scaled.
            tile.request_size(int(round(rect.w)), int(round(rect.h)))
            shown = self._shown_rect(tile, rect)
            with tile.target.lock:
                fbo = tile.target.front
                if fbo is None:
                    continue
                written = tile.target.take_write_fence()
                if written is not None:
                    written.gpu_wait()  # the frame must be fully rendered first
                    released.append(written)
                target = QRectF(round(shown.x), round(shown.y), round(shown.w), round(shown.h))
                transform = QOpenGLTextureBlitter.targetTransform(target, viewport)
                if tile.entry.flip:
                    transform.scale(-1.0, 1.0)  # mirrored about the tile's middle
                blitter.blit(fbo.texture(), transform, QOpenGLTextureBlitter.OriginTopLeft)
                tile.target.reading = True
                drawn.append((tile.target, fbo))
        blitter.release()
        if drawn:
            # Workers must not render into these buffers until the GPU has drawn
            # this frame from them (see render.Fence).
            try:
                fence = Fence(sync_functions(QOpenGLContext.currentContext()))
                f.glFlush()  # other contexts can only wait for a fence once it's flushed
            except Exception:  # no fences: play on (with the old risk of flicker)
                log.exception("could not create an OpenGL fence")
                fence = None
            for target, fbo in drawn:
                with target.lock:
                    old = target.mark_read(fbo, fence)
                if old is not None:
                    old.release()
        for fence in released:
            fence.release()
        p.endNativePainting()
        if time.perf_counter() - self._animation_start < ANIMATION_S:
            self.update()  # keep animating even if no video has a new frame
        self._paint_overlays(p)
        p.end()
        now = time.perf_counter()
        self._frame_times = [t for t in self._frame_times if now - t < 1.0] + [now]

    def tile_fps(self) -> float:
        """Average frames each tile actually showed per second (1 s window)."""
        now = time.perf_counter()
        total = sum(t.frames_drawn for t in self.tiles)
        last_t, last_total = getattr(self, "_fps_mark", (now, total))
        if not hasattr(self, "_fps_mark"):
            self._fps_mark = (now, total)
        if now - last_t < 1.0 or not self.tiles:
            return getattr(self, "_last_fps", 0.0)
        self._fps_mark = (now, total)
        self._last_fps = max(0.0, (total - last_total) / (now - last_t) / len(self.tiles))
        return self._last_fps

    def _logical(self, rect: Rect) -> QRectF:
        dpr = self.devicePixelRatioF()
        return QRectF(rect.x / dpr, rect.y / dpr, rect.w / dpr, rect.h / dpr)

    def _paint_overlays(self, p: QPainter):
        # The tile with the hover controls: its own title and icons step aside.
        bar_tile = self._bar_tile if self._bars_shown() else None
        hovered = bar_tile
        animating = time.perf_counter() - self._animation_start < ANIMATION_S
        if animating:
            # Tiles are moving: draw everything live so overlays stay on them.
            self._paint_static_overlays(p, None)
        else:
            # Titles, pause/mute icons and error tiles rarely change; drawing them
            # for 100 tiles every frame took ~18 ms. Cache them in one image.
            dpr = self.devicePixelRatioF()
            key = (self.width(), self.height(), dpr, self.cfg.titles, id(hovered),
                   tuple((id(t), r, t.paused, t.audible, t.error, t.title, t.entry.kind,
                          t.has_audio, t.frames_drawn == 0, t.limited)
                         for t, r in zip(self._layout_tiles, self.rects)))
            if key != self._overlay_key:
                image = QImage(int(self.width() * dpr), int(self.height() * dpr),
                               QImage.Format_ARGB32_Premultiplied)
                image.setDevicePixelRatio(dpr)
                image.fill(Qt.transparent)
                cache_painter = QPainter(image)
                self._paint_static_overlays(cache_painter, hovered)
                cache_painter.end()
                self._overlay_image, self._overlay_key = image, key
            p.drawImage(0, 0, self._overlay_image)
        p.setFont(self._overlay_font())
        p.setRenderHint(QPainter.Antialiasing)
        if bar_tile is not None:
            bars = self._bars_for(bar_tile)
            if bars is not None:
                facts = "  ·  ".join(_tile_facts(bar_tile, with_time=False)[1:])
                hoverbar.paint_bars(p, bars, bar_tile, self._bar_opacity, self._bar_hot, facts,
                                    self.solo is bar_tile, self._overlay_font(),
                                    overridden=self._overridden(bar_tile))
        self._paint_zoom_badges(p, bar_tile)
        self._paint_name(p)
        self._paint_enhance_badges(p)
        self._paint_selection(p)
        if self._scrub is not None:
            self._paint_scrub(p)
        if (self._dragging and self._press_mode in ("swap", "handle") and self._press and self.hovered
                and self.hovered is not self._press[1]):
            target = self._rect_of(self.hovered)
            if target:
                p.setPen(QPen(QColor(120, 200, 255), 3))
                p.setBrush(QColor(120, 200, 255, 40))
                p.drawRect(target)
        if self.show_hud:
            self._paint_hud(p)
        if self.pick is not None:
            self._paint_pick(p)
        if self.drop_hint is not None:
            self._paint_drop_hint(p)

    def _paint_selection(self, p: QPainter):
        """Selected tiles get an accent outline; with 2 or more, a small bar on
        top says how many, with Remove and Clear selection."""
        self._selection_bar = {}
        if not self.selected:
            return
        p.save()
        p.setPen(QPen(ACCENT, 3))
        p.setBrush(Qt.NoBrush)
        for tile in self.selected:
            r = self._rect_of(tile)
            if r is not None:
                p.drawRect(r.adjusted(1.5, 1.5, -1.5, -1.5))
        if len(self.selected) >= 2:
            font = QFont(self.font())
            font.setPointSizeF(10)
            p.setFont(font)
            m = p.fontMetrics()
            parts = [(f"{len(self.selected)} selected", None), ("Remove", "remove"),
                     ("Clear selection", "clear")]
            widths = [m.horizontalAdvance(text) + 24 for text, _ in parts]
            total = sum(widths) + 12
            x = self.width() / 2 - total / 2
            box = QRectF(x, 12, total, 34)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(16, 16, 18, 235))
            p.drawRoundedRect(box, 10, 10)
            x += 6
            for (text, key), w in zip(parts, widths):
                r = QRectF(x, box.top() + 4, w, 26)
                if key is not None:
                    p.setBrush(QColor(255, 255, 255, 30))
                    p.setPen(Qt.NoPen)
                    p.drawRoundedRect(r, 6, 6)
                    self._selection_bar[key] = r
                p.setPen(QColor(245, 245, 247))
                p.drawText(r, Qt.AlignCenter, text)
                x += w
        p.restore()

    def _selection_bar_press(self, pos: QPointF) -> bool:
        for key, r in self._selection_bar.items():
            if r.contains(pos) and len(self.selected) >= 2:
                if key == "remove":
                    self.request_remove(list(self.selected))
                else:
                    self.clear_selection()
                return True
        return False

    def _badge_live(self) -> bool:
        now = time.monotonic()
        return any(t.zoomed and now - t.zoom_changed_at < ZOOM_BADGE_S for t in self.tiles)

    def _paint_zoom_badges(self, p: QPainter, bar_tile: Tile | None):
        """A small "250%" in the corner of a tile whose zoom just changed (plan 2.9)."""
        now = time.monotonic()
        for tile in self.tiles:
            age = now - tile.zoom_changed_at
            if not tile.zoomed or age >= ZOOM_BADGE_S:
                continue
            r = self._rect_of(tile)
            if r is None:
                continue
            p.save()
            p.setOpacity(min(1.0, (ZOOM_BADGE_S - age) / 0.3))  # fades out at the end
            font = QFont(self.font())
            font.setPointSizeF(10)
            font.setBold(True)
            p.setFont(font)
            text = f"{zoommath.percent(tile.zoom)}%"
            w = p.fontMetrics().horizontalAdvance(text) + 16
            top = r.top() + 10
            box = QRectF(r.left() + 10, top, w, 24)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(16, 16, 18, 200))
            p.drawRoundedRect(box, 6, 6)
            p.setPen(QColor(240, 240, 240))
            p.drawText(box, Qt.AlignCenter, text)
            p.restore()
        if not self._badge_live():
            self._sync_overlay_timer()

    def enhance_badge_rect(self, tile: Tile) -> QRectF | None:
        """Where a tile's "ENHANCED" badge is (top right), if it has one."""
        r = self._rect_of(tile)
        if r is None or not tile.enhance or r.width() < 120 or r.height() < 60:
            return None
        return QRectF(r.right() - 10 - 78, r.top() + 10, 78, 20)

    def _paint_enhance_badges(self, p: QPainter):
        """A small "ENHANCED" on each tile with Enhance on (plan 2.16)."""
        for tile in self.tiles:
            box = self.enhance_badge_rect(tile)
            if box is None:
                continue
            p.save()
            font = QFont(self.font())
            font.setPixelSize(10)
            font.setBold(True)
            font.setLetterSpacing(QFont.AbsoluteSpacing, 0.6)
            p.setFont(font)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(16, 16, 18, 190))
            p.drawRoundedRect(box, 5, 5)
            p.setPen(QColor(120, 200, 255))
            p.drawText(box, Qt.AlignCenter, "ENHANCED")
            p.restore()

    def scrub_marks(self) -> tuple[QRectF, QRectF, str] | None:
        """While drag-scrubbing: (progress line, time chip, chip text). Both sit on
        the picture's bottom edge; nothing covers the middle of the video."""
        if self._scrub is None:
            return None
        tile = self._scrub["tile"]
        r = self._rect_of(tile)
        if r is None or tile not in self.tiles:
            return None
        vr = self.video_rect(tile)
        pic = r if vr is None else vr.intersected(r)
        _, dur = tile.progress()
        target = self._scrub["target"]
        text = f"{zoommath.clock(target)} / {zoommath.clock(dur)}"
        line = QRectF(pic.left(), pic.bottom() - 3, pic.width(), 3)
        metrics = QFontMetricsF(self._overlay_font())
        w = min(metrics.horizontalAdvance(text) + 16, pic.width() - 8)
        chip = QRectF(pic.left() + 8, line.top() - 8 - (metrics.height() + 8), w,
                      metrics.height() + 8)
        return line, chip, text

    def _paint_scrub(self, p: QPainter):
        marks = self.scrub_marks()
        if marks is None:
            return
        line, chip, text = marks
        tile = self._scrub["tile"]
        _, dur = tile.progress()
        fraction = max(0.0, min(self._scrub["target"] / dur, 1.0)) if dur else 0.0
        p.save()
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 60))
        p.drawRect(line)
        p.setBrush(ACCENT)
        p.drawRect(QRectF(line.left(), line.top(), line.width() * fraction, line.height()))
        p.setBrush(QColor(16, 16, 18, 200))
        p.drawRoundedRect(chip, 7, 7)
        p.setFont(self._overlay_font())
        p.setPen(QColor(245, 245, 247))
        p.drawText(chip, Qt.AlignCenter, text)
        p.restore()

    def _paint_target(self, p: QPainter, tile: Tile | None, label: str):
        """Outline the tile an action will replace, with ``label`` in its middle."""
        r = self._rect_of(tile) if tile is not None else None
        if r is None:
            return
        p.setPen(QPen(ACCENT, 3))
        p.setBrush(QColor(ACCENT.red(), ACCENT.green(), ACCENT.blue(), 60))
        p.drawRect(r.adjusted(1.5, 1.5, -1.5, -1.5))
        self._paint_label(p, r.center(), label)

    def _paint_label(self, p: QPainter, center: QPointF, text: str):
        """A dark rounded box with light text, centred on ``center``."""
        font = QFont(self.font())
        font.setPointSizeF(12)
        p.setFont(font)
        metrics = p.fontMetrics()
        width = min(metrics.horizontalAdvance(text) + 32, self.width() - 24)
        text = metrics.elidedText(text, Qt.ElideMiddle, int(width - 32))
        box = QRectF(center.x() - width / 2, center.y() - 22, width, 44)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(16, 16, 18, 225))
        p.drawRoundedRect(box, 10, 10)
        p.setPen(QColor(240, 240, 240))
        p.drawText(box, Qt.AlignCenter, text)

    def _paint_pick(self, p: QPainter):
        text, _ = self.pick
        self._paint_label(p, QPointF(self.width() / 2, 40), text)
        if self.hovered is not None and self.cursor().shape() != Qt.BlankCursor:
            self._paint_target(p, self.hovered, "Replace")

    def _paint_drop_hint(self, p: QPainter):
        text, target = self.drop_hint
        if target is not None:
            self._paint_target(p, target, text)
            return
        area = QRectF(self.rect()).adjusted(12, 12, -12, -12)
        p.setBrush(QColor(ACCENT.red(), ACCENT.green(), ACCENT.blue(), 40))
        pen = QPen(ACCENT, 2, Qt.DashLine)
        p.setPen(pen)
        p.drawRoundedRect(area, 12, 12)
        self._paint_label(p, area.center(), text)

    def _overlay_font(self) -> QFont:
        font = QFont(self.font())
        font.setPointSizeF(9.5)
        return font

    def _paint_static_overlays(self, p: QPainter, skip: Tile | None):
        """Per-tile overlays that only change with state (not with time)."""
        p.setRenderHint(QPainter.Antialiasing)
        p.setFont(self._overlay_font())
        for tile, rect in zip(self._layout_tiles, self.rects):
            r = self._logical(self._shown_rect(tile, rect))
            if tile.error:
                p.fillRect(r, QColor(40, 10, 10))
                p.setPen(QColor(255, 140, 140))
                buttons = self.error_buttons(tile)
                text = r if not buttons else QRectF(r.left() + 8, r.top(), r.width() - 16,
                                                    buttons[0][1].top() - 10 - r.top())
                p.drawText(text, (Qt.AlignHCenter | Qt.AlignBottom if buttons else Qt.AlignCenter)
                           | Qt.TextWordWrap, f"{tile.title}\n{tile.error}")
                for key, box in buttons:
                    p.setPen(QPen(QColor(255, 140, 140, 160), 1))
                    p.setBrush(QColor(255, 255, 255, 18) if key == "remove" else QColor(ACCENT))
                    p.drawRoundedRect(box, 14, 14)
                    p.setPen(QColor(245, 245, 245))
                    p.drawText(box, Qt.AlignCenter, "Retry" if key == "retry" else "Remove")
                continue
            if tile.limited and tile.paused:
                label = "Paused (limit)"
                w = p.fontMetrics().horizontalAdvance(label) + 20
                box = QRectF(r.center().x() - w / 2, r.center().y() - 13, w, 26)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(16, 16, 18, 210))
                p.drawRoundedRect(box, 13, 13)
                p.setPen(QColor(235, 235, 235))
                p.drawText(box, Qt.AlignCenter, label)
            if tile.frames_drawn == 0:
                # Opening (a large GIF can take a moment): say so instead of black.
                p.setPen(QColor(150, 150, 150))
                p.drawText(r, Qt.AlignCenter, "Loading…")
            if tile is skip:
                continue  # its hover controls show all of this
            if tile.paused and tile.entry.kind != IMAGE:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(0, 0, 0, 140))
                p.drawRoundedRect(QRectF(r.right() - 30, r.top() + 8, 22, 22), 4, 4)
                p.setBrush(QColor(255, 255, 255, 220))
                p.drawRect(QRectF(r.right() - 25, r.top() + 13, 4, 12))
                p.drawRect(QRectF(r.right() - 17, r.top() + 13, 4, 12))
            if self.cfg.titles == "always":
                self._paint_info_bar(p, tile, r, full=False)

    NAME_ZONE = 50  # px: hovering this much of a picture's top centre shows its name

    def _in_name_zone(self, tile: Tile, pos: QPointF) -> bool:
        """On the Mosaic Wall: the mouse is over the top 50 px of the picture, away
        from its corners (the drag handle, Expand)."""
        if self.full_width_bars:  # Browse's preview: its name is in the footer
            return False
        r = self._rect_of(tile)
        vr = self.video_rect(tile)
        shown = r if vr is None else vr.intersected(r)
        side = hoverbar.BAR_H + 2 * hoverbar.INSET
        return (not shown.isEmpty() and shown.top() <= pos.y() < shown.top() + self.NAME_ZONE
                and shown.left() + side <= pos.x() <= shown.right() - side)

    def _paint_name(self, p: QPainter):
        """The file's name in a pill at the top centre of the picture."""
        tile = self.name_tile
        if tile is None or tile not in self.tiles:
            return
        r = self._rect_of(tile)
        vr = self.video_rect(tile)
        shown = r if vr is None else vr.intersected(r)
        side = hoverbar.BAR_H + 2 * hoverbar.INSET
        room = shown.width() - 2 * side
        if room < 40:
            return
        p.save()
        p.setFont(self._overlay_font())
        fm = p.fontMetrics()
        name = os.path.basename(tile.entry.path) or tile.title
        text = fm.elidedText(name, Qt.ElideMiddle, int(room - 20))
        w = fm.horizontalAdvance(text) + 20
        pill = QRectF(shown.center().x() - w / 2, shown.top() + hoverbar.INSET, w, 26)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(hoverbar.BAR_EDGE, 1))
        p.setBrush(hoverbar.BAR_COLOR)
        p.drawRoundedRect(pill, pill.height() / 2, pill.height() / 2)
        p.setPen(hoverbar.TEXT)
        p.drawText(pill, Qt.AlignCenter, text)
        p.restore()

    def _paint_info_bar(self, p: QPainter, tile: Tile, r: QRectF, full: bool):
        if self.cfg.titles == "never" and not full:
            return
        bar = QRectF(r.left(), r.bottom() - 26, r.width(), 26)
        p.fillRect(bar, QColor(0, 0, 0, 150))
        text = tile.title
        if full:
            text = "   ".join(_tile_facts(tile))
            if tile.entry.kind != IMAGE:  # stills have no timeline
                pos, dur = tile.progress()
                if dur > 0:
                    p.fillRect(QRectF(bar.left(), bar.bottom() - 3, bar.width() * pos / dur, 3),
                               ACCENT)
        p.setPen(QColor(235, 235, 235))
        elided = p.fontMetrics().elidedText(text, Qt.ElideMiddle, int(bar.width() - 16))
        p.drawText(bar.adjusted(8, 0, -8, -3), Qt.AlignVCenter | Qt.AlignLeft, elided)

    def _paint_hud(self, p: QPainter):
        """Diagnostics (F3 or H; plan 2.12): proof of what the GPU does."""
        gpu = sum(1 for t in self.tiles if t.on_gpu)
        info = self.layout_info
        gl = getattr(self, "gl_info", {})
        lines = [
            f"GPU: {gl.get('renderer', '?')}   driver: {gl.get('version', '?')}",
            f"renderer: mpv render API → OpenGL framebuffers, drawn by Qt's OpenGL widget"
            f"   hwdec: {self.policy.gpu_hwdec}",
            f"{len(self.tiles)} videos   {gpu} on GPU   {len(self.tiles) - gpu} on CPU"
            f"   decoder mode: {self.policy.mode}",
            f"GPU decode budget: {self.policy.used_mpx():.0f} / {self.policy.budget_mpx:.0f} Mpx/s"
            f"   GPU tiles {self.policy.gpu_tiles()} / {self.policy.max_gpu_tiles}",
            f"layout: {self.cfg.layout_mode}"
            + (f"   covered {info.coverage * 100:.1f}%   size spread {info.size_spread:.1f}x"
               f"   max crop {info.max_crop * 100:.0f}%" if info and info.rects else ""),
            f"redraws/s: {len(self._frame_times)}   video frames/s per tile: {self.tile_fps():.1f}",
        ]
        for i, t in enumerate(self.tiles, 1):
            switch = (f"{'open' if t.last_switch_cold else 'switch'} {t.last_switch_ms:.0f} ms"
                      if t.last_switch_ms is not None else "opening…")
            dec = "—" if t.entry.kind != VIDEO else (t._hwdec_current if t.on_gpu else "CPU")
            active = t.enhancing()
            enhance = ("" if not t.enhance else f"   enhance {t.enhance}: " + (
                "upscaling" if active else "idle (not drawn larger than its source)"
                if active is False else "?"))
            lines.append(f"{i}. {t.title[:28]:28}  {dec:12} dropped {t.dropped_frames:<5} "
                         f"{switch}{enhance}")
        p.save()
        p.setFont(QFont("Consolas", 9))  # columns line up
        width = max(p.fontMetrics().horizontalAdvance(line) for line in lines) + 20
        box = QRectF(10, 10, min(width, self.width() - 20), 18 * len(lines) + 12)
        p.fillRect(box, QColor(0, 0, 0, 170))
        p.setPen(QColor(200, 255, 200))
        for i, line in enumerate(lines):
            p.drawText(QPointF(box.left() + 10, box.top() + 20 + 18 * i), line)
        p.restore()

    # --- input --------------------------------------------------------------

    def tile_at(self, pos: QPointF) -> Tile | None:
        for tile, rect in zip(self._layout_tiles, self.rects):
            if self._logical(self._shown_rect(tile, rect)).contains(pos):
                return tile
        return None

    def _rect_of(self, tile: Tile) -> QRectF | None:
        for t, rect in zip(self._layout_tiles, self.rects):
            if t is tile:
                return self._logical(self._shown_rect(t, rect))
        return None

    def video_rect(self, tile: Tile) -> QRectF | None:
        """The picture as mpv fits it in the tile at fit zoom: letterboxed, or
        filling the tile when cropping is on (panscan)."""
        r = self._rect_of(tile)
        if r is None:
            return None
        x, y, w, h = zoommath.video_rect(r.x(), r.y(), r.width(), r.height(), tile.aspect,
                                         cover=self._crop())
        return QRectF(x, y, w, h)

    def on_picture(self, tile: Tile, pos: QPointF) -> bool:
        """Whether ``pos`` is on the picture itself, not the black bars around
        it: the fitted picture, grown by the zoom and moved by the pan (a zoomed
        picture can cover the bars), within the tile."""
        r, vr = self._rect_of(tile), self.video_rect(tile)
        if r is None or vr is None:
            return False
        scale = 2.0 ** tile.zoom if tile.zoomed else 1.0
        w, h = vr.width() * scale, vr.height() * scale
        cx = vr.center().x() + tile.pan_x * w
        cy = vr.center().y() + tile.pan_y * h
        return QRectF(cx - w / 2, cy - h / 2, w, h).intersected(r).contains(pos)

    def _fractions(self, tile: Tile, pos: QPointF | None) -> tuple[float, float]:
        """``pos`` as fractions of the tile's picture; the middle if it isn't over it."""
        vr = self.video_rect(tile)
        if pos is None or vr is None or vr.width() <= 0 or vr.height() <= 0:
            return 0.5, 0.5
        if not self._rect_of(tile).contains(pos):
            return 0.5, 0.5
        return (pos.x() - vr.left()) / vr.width(), (pos.y() - vr.top()) / vr.height()

    # --- zoom and pan (plan 2.9) -------------------------------------------------

    def _cursor_pos(self) -> QPointF:
        return self.mapFromGlobal(QCursor.pos()).toPointF()

    def zoom_step(self, tile: Tile, steps: float):
        """Zoom ``tile`` by ``steps`` (log2) toward the cursor if it is over the tile."""
        tile.zoom_at(steps, *self._fractions(tile, self._cursor_pos()))
        self._zoom_changed(tile)

    def zoom_native(self, tile: Tile):
        """100 %: one video pixel per screen pixel (fit if the picture is smaller)."""
        vr = self.video_rect(tile)
        width = tile.size[0] if tile.size else 0
        if vr is None or not width:
            return
        z = zoommath.native_zoom(width, vr.width() * self.devicePixelRatioF())
        tile.zoom_to(z, *self._fractions(tile, self._cursor_pos()))
        self._zoom_changed(tile)

    def pan_step(self, tile: Tile, x: int, y: int):
        """Shift+arrow: look a tenth of the tile further that way (the picture moves back)."""
        vr = self.video_rect(tile)
        if vr is None or not tile.zoomed:
            return
        step = zoommath.PAN_KEY_FRACTION
        tile.pan_by(-x * step * vr.width(), -y * step * vr.height(), vr.width(), vr.height())
        self.update()

    def reset_zoom(self, tile: Tile):
        tile.reset_zoom()
        self._zoom_changed(tile)

    def _zoom_changed(self, tile: Tile):
        if tile.zoomed:
            self._dock_tile = tile
        self._sync_zoom_dock()
        self._remember_zoom(tile)
        self.show_bar(tile)  # the reset button appears or goes
        self._sync_overlay_timer()
        self.update()

    def _sync_zoom_dock(self):
        """The dock shows the zoomed tile's zoom, or goes once it is back at fit
        (or gone, or showing another file)."""
        t, dock = self._dock_tile, self.zoom_dock
        if t is None or t not in self.tiles or t.closed or not t.zoomed:
            self._dock_tile = None
            self._dock_timer.stop()
            dock.hide()
            return
        dock.set_zoom(t.zoom)
        if not dock.isVisible():
            dock.place(self.width())
            dock.show()
            dock.raise_()
        self._dock_timer.start()

    def _dock_zoom(self, zoom: float):
        """The dock's slider or −/+: zoom about the middle of what is shown."""
        t = self._dock_tile
        if t is not None and t in self.tiles:
            t.zoom_to(zoom, 0.5, 0.5)
            self._zoom_changed(t)

    def _end_pan(self):
        if self._pan is not None:
            self._remember_zoom(self._pan[0])
            self._pan = None
            self.unsetCursor()

    def _memory(self) -> dict:
        if self._zoom_memory is None:
            saved = settings_file.section("zoom").get("files")
            self._zoom_memory = dict(saved) if isinstance(saved, dict) else {}
        return self._zoom_memory

    def _remember_zoom(self, tile: Tile):
        if not self.cfg.remember_zoom or tile.error:
            return
        memory = self._memory()
        key = os.path.normcase(os.path.abspath(tile.entry.path))
        memory.pop(key, None)  # newest last, so the oldest go first past the limit
        if tile.zoomed:
            memory[key] = [round(tile.zoom, 4), round(tile.pan_x, 4), round(tile.pan_y, 4)]
        while len(memory) > ZOOM_MEMORY_LIMIT:
            memory.pop(next(iter(memory)))
        self._save_zoom_timer.start()

    def _save_zoom_memory(self):
        if self._zoom_memory is not None:
            settings_file.write_section("zoom", {"files": self._zoom_memory})

    def _restore_zoom(self, tile: Tile):
        """A file opened again shows at its remembered zoom (once per load)."""
        if not self.cfg.remember_zoom or tile.zoomed:
            return
        path = tile.entry.path
        if getattr(tile, "_zoom_restored_for", None) == path:
            return
        tile._zoom_restored_for = path
        saved = self._memory().get(os.path.normcase(os.path.abspath(path)))
        if isinstance(saved, list) and len(saved) == 3:
            try:
                tile.set_view(*(float(v) for v in saved), badge=False)
            except (TypeError, ValueError):
                return
            if tile.zoomed:  # the dock shows it can be reset
                self._dock_tile = tile
                self._sync_zoom_dock()

    # --- hover controls (plan 2.4) -------------------------------------------

    def _bars_for(self, tile: Tile) -> hoverbar.Bars | None:
        r = self._rect_of(tile)
        if r is None or tile.error:
            return None
        expand = (None if self.full_width_bars or self.solo is not None or len(self.tiles) < 2
                  else self.featured is tile)
        return hoverbar.layout_bars(self._bars_frame(tile, r), tile.entry.kind,
                                    self._time_width(), zoomed=tile.zoomed,
                                    full_width=self.full_width_bars, expand=expand)

    def _bars_frame(self, tile: Tile, r: QRectF) -> QRectF:
        """The pill sits over the bottom centre of the picture (not the letterbox);
        with sticky bars, of the whole tile."""
        if self.sticky_bars:
            return r
        vr = self.video_rect(tile)
        picture = r if vr is None else vr.intersected(r)
        return r if picture.isEmpty() else picture

    def _tile_under(self, pos: QPointF) -> Tile | None:
        """The tile under the mouse; on the shown bars, theirs (they can lie over
        a neighbouring tile)."""
        live = self._live_bars(pos)
        return live[0] if live is not None else self.tile_at(pos)

    def _time_width(self) -> float:
        return QFontMetricsF(self._overlay_font()).horizontalAdvance("00:00") + 4

    def _bars_shown(self) -> bool:
        return (self._bar_tile is not None and self._bar_opacity > 0
                and self.pick is None and self.drop_hint is None and not self._dragging)

    def _live_bars(self, pos: QPointF) -> tuple[Tile, hoverbar.Bars] | None:
        """The shown bars, if ``pos`` is on them (clicks there go to the controls)."""
        if not self._bars_shown() or self._bar_opacity < 0.5:
            return None
        bars = self._bars_for(self._bar_tile)
        if bars is None or not bars.contains(pos):
            return None
        return self._bar_tile, bars

    def show_bar(self, tile: Tile | None):
        """Fade in ``tile``'s controls (or keep them up); they hide after the idle time."""
        if tile is None or tile not in self.tiles:
            return
        if tile is not self._bar_tile:
            self._bar_tile = tile
            self._bar_opacity = 0.0
            self._bar_hot = None
            self.update()
        self._fade_bar(1.0)
        self._bar_idle.start()
        self._sync_overlay_timer()

    def hide_bar(self):
        if self.sticky_bars and self._bar_tile in self.tiles:
            return  # Browse's preview: always shown
        self._fade_bar(0.0)

    def _fade_bar(self, to: float):
        if self._bar_fade[1] == to and (self._bar_timer.isActive() or self._bar_opacity == to):
            return
        self._bar_fade = (self._bar_opacity, to, time.monotonic())
        self._bar_timer.start()

    def _bar_step(self):
        start, end, t0 = self._bar_fade
        k = min(1.0, (time.monotonic() - t0) / hoverbar.FADE_S)
        self._bar_opacity = start + (end - start) * k
        if k >= 1.0:
            self._bar_timer.stop()
            if self._bar_opacity == 0.0:
                self._bar_hot = None
                QToolTip.hideText()
            self._sync_overlay_timer()
        self.update()

    def _bar_idle_timeout(self):
        # Keep the controls while the mouse rests on them or drags a slider.
        pos = self.mapFromGlobal(QCursor.pos()).toPointF()
        if self._bar_drag is not None or self._live_bars(pos) is not None:
            self._bar_idle.start()
            return
        self.hide_bar()

    def _handle_at(self, tile: Tile | None, pos: QPointF) -> hoverbar.Bars | None:
        """``tile``'s bars, if ``pos`` is on its top-left drag handle."""
        if tile is None or tile.error:
            return None
        bars = self._bars_for(tile)
        handle = bars.controls.get("handle") if bars is not None else None
        return bars if handle is not None and handle.contains(pos) else None

    def _bar_hover(self, pos: QPointF, global_pos):
        live = self._live_bars(pos)
        hot = live[1].control_at(pos) if live else None
        if ((live is not None and (self._on_title(live[1], pos) or hot == "handle"))
                or (live is None and self._handle_at(self.hovered, pos) is not None)):
            self.setCursor(Qt.OpenHandCursor)  # drag to rearrange, or out as a file
        if hot != self._bar_hot:
            self._bar_hot = hot
            if hot == "expand":
                tip = "Back to the wall" if self.featured is live[0] else "Expand"
            else:
                tip = hoverbar.tip_for(hot, live[0], self.solo is live[0]) if live else ""
            if tip:
                QToolTip.showText(global_pos, tip, self)
            else:
                QToolTip.hideText()
            self.update()

    def _on_title(self, bars: hoverbar.Bars, pos: QPointF) -> bool:
        """On the pill's grip, or the pill between controls: a handle to drag the tile."""
        return bars.contains(pos) and bars.control_at(pos) in (None, "grip")

    def _bar_press(self, tile: Tile, bars: hoverbar.Bars, pos: QPointF, mods=Qt.NoModifier):
        name = bars.control_at(pos)
        if self._on_title(bars, pos):
            # Drag the title onto another tile to swap them (like Alt+drag);
            # a click there does nothing.
            self._press = (pos, tile)
            self._dragging = False
            self._press_mode = "swap"
            self._press_on_title = True
            self.setCursor(Qt.ClosedHandCursor)
            return
        if name == "handle":
            # Drag the tile: onto another tile swaps them, right here in the wall
            # (no system drag, so it follows the mouse exactly); out of the wall
            # it becomes a file drag (a folder in the library, Explorer).
            self._press = (pos, tile)
            self._dragging = False
            self._press_mode = "handle"
            self._press_on_title = True  # a click on the handle doesn't pause
            self.setCursor(Qt.OpenHandCursor)
            return
        if name == "play":
            tile.toggle_pause()
        elif name in ("prev", "next"):
            self.step_file(tile, -1 if name == "prev" else 1)
        elif name == "mute":
            tile.set_muted(not tile.entry.muted)
        elif name == "volume":
            self._bar_drag = ("volume", tile)
            self._bar_slide(pos)
        elif name == "seek":
            self._bar_drag = ("seek", tile)
            self._bar_slide(pos)
        elif name == "mode":
            tile.set_end_action(hoverbar.next_mode(tile.end_action))
            self._bar_hot = None  # show the new mode's tooltip
        elif name == "focus":
            self.set_solo(None if self.solo is tile else tile)
        elif name == "expand":
            self.set_featured(None if self.featured is tile else tile)
            self._bar_hot = None  # show the other tooltip
        elif name == "zoom":
            tile.reset_zoom()
            self._bar_hot = None
        elif name == "close":
            self.request_remove([tile])
            return
        elif name == "move" and self.move_menu_handler is not None:
            r = bars.controls["move"]
            self._bar_hot = None
            self.move_menu_handler(self._send_targets(tile),
                                   self.mapToGlobal(r.bottomLeft().toPoint()))
            return
        elif name and name.startswith("chip") and self.send_handler is not None:
            copy = bool(mods & Qt.ShiftModifier)
            self.send_handler(self._send_targets(tile), int(name[4:]), copy)
            return
        self.show_bar(tile)
        self.update()

    def _start_file_drag(self):
        """The handle was dragged: a real file drag (as from Explorer). The
        library moves it into the folder it lands on; Explorer copies it; the
        wall swaps it with the tile it lands on (TILE_MIME)."""
        _, tile = self._press
        self._press = None
        self._press_mode = "none"
        self._press_on_title = False  # the system drag takes the mouse release
        self._dragging = False
        self.unsetCursor()
        path = tile.entry.path
        if "://" in path or not os.path.isfile(path):
            return
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(path)])
        data.setData(TILE_MIME, str(id(tile)).encode())
        drag = QDrag(self)
        drag.setMimeData(data)
        r = self._rect_of(tile)
        if r is not None:
            shot = self.grabFramebuffer().copy(QRect(
                int(r.left() * self.devicePixelRatioF()), int(r.top() * self.devicePixelRatioF()),
                int(r.width() * self.devicePixelRatioF()),
                int(r.height() * self.devicePixelRatioF())))
            if not shot.isNull():
                pix = QPixmap.fromImage(shot.scaledToWidth(160, Qt.SmoothTransformation))
                drag.setPixmap(pix)
                drag.setHotSpot(QPoint(pix.width() // 2, pix.height() // 2))
        self.dragging_tile = tile
        try:
            # Copy only: Explorer must never take the file away from a playing
            # tile; the library decides to move by itself (safely, undoably).
            with dropwork.dragging():
                drag.exec(Qt.CopyAction, Qt.CopyAction)
        finally:
            self.dragging_tile = None
        self.update()

    def _send_targets(self, tile: Tile) -> list[Tile]:
        """A bar's Move acts on the whole selection when the tile is part of it."""
        return list(self.selected) if tile in self.selected else [tile]

    def _bar_slide(self, pos: QPointF, done=False):
        what, tile = self._bar_drag
        bars = self._bars_for(tile)
        if bars is None or what not in bars.controls:
            return
        if what == "volume":
            if tile.entry.muted:
                tile.set_muted(False)  # dragging the volume up unmutes, like most players
            tile.set_volume(hoverbar.volume_fraction(bars, pos.x()))
        else:
            _, dur = tile.progress()
            if dur > 0:
                tile.seek_to(hoverbar.seek_fraction(bars, pos.x()) * dur, exact=done)
        self.update()

    # --- mouse --------------------------------------------------------------

    def mouseMoveEvent(self, event):
        self.unsetCursor()
        if self.cfg.hide_cursor_ms > 0:
            self._cursor_timer.start(self.cfg.hide_cursor_ms)
        pos = event.position()
        if self._bar_drag is not None:
            self._bar_slide(pos)
            self._bar_idle.start()
            return
        if self._pan is not None:
            tile, last = self._pan
            vr = self.video_rect(tile)
            if vr is not None and tile in self.tiles:
                tile.pan_by(pos.x() - last.x(), pos.y() - last.y(), vr.width(), vr.height())
            self._pan = (tile, pos)
            self.setCursor(Qt.ClosedHandCursor)
            self.update()
            return
        if self._press and not self._dragging:
            limit = (DRAG_THRESHOLD_PX if self._press_mode in ("swap", "handle")
                     else zoommath.CLICK_SLOP_PX)
            if (pos - self._press[0]).manhattanLength() > limit:
                self._dragging = True
                QToolTip.hideText()
                if self._press_mode == "scrub":
                    self._start_scrub(self._press[1], self._press[0].x())
        if (self._dragging and self._press_mode == "handle"
                and not QRectF(self.rect()).contains(pos)):
            self._start_file_drag()  # left the wall: now it's the file being dragged
            return
        if self._dragging:
            if self._press_mode in ("swap", "handle"):
                self.setCursor(Qt.ClosedHandCursor)
            elif self._press_mode == "scrub":
                self._scrub_to(pos.x())
                return  # the bars stay hidden and the tile under the mouse doesn't change
        tile = self._tile_under(pos)
        if tile is not None:
            self.last_hovered = tile
            self.show_bar(tile)
        if tile is not self.hovered:
            self.hovered = tile
            self._sync_solo_audio()
            self.update()
            self.hover_changed.emit()
        self._bar_hover(pos, event.globalPosition().toPoint())
        named = tile if tile is not None and self._in_name_zone(tile, pos) else None
        if named is not self.name_tile:
            self.name_tile = named
            self.update()
        self._sync_overlay_timer()

    def leaveEvent(self, event):
        # The controls stay for the idle time, then fade (plan 2.4).
        self.name_tile = None
        if self.hovered is not None:
            self.hovered = None
            self.hover_changed.emit()
        if self._bar_hot is not None:
            self._bar_hot = None
            QToolTip.hideText()
        self._sync_overlay_timer()
        self.update()

    def _hide_cursor(self):
        if self._bar_drag is not None:
            return
        self.setCursor(Qt.BlankCursor)
        self.hide_bar()
        self._sync_overlay_timer()
        self.update()

    def set_hud(self, on: bool):
        self.show_hud = on
        self._sync_overlay_timer()
        self.update()

    def _sync_overlay_timer(self):
        # The seek bar moves even when no video draws a new frame (paused, stills).
        needed = self.show_hud or self._bars_shown() or self._badge_live()
        if needed and not self._overlay_timer.isActive():
            self._overlay_timer.start()
        elif not needed:
            self._overlay_timer.stop()

    def mousePressEvent(self, event):
        pos = event.position()
        tile = self._tile_under(pos)
        if event.button() == Qt.LeftButton:
            self._click_paused = None  # (a double-click's second press keeps it: no press)
        if self.pick is None and event.button() == Qt.LeftButton:
            live = self._live_bars(pos)
            if live is not None:
                # The bars are controls: no pause toggle, no tile drag from here.
                self._bar_press(*live, pos, event.modifiers())
                return
            handle = self._handle_at(tile, pos)
            if handle is not None:
                # The corner handle works even while the controls are still fading
                # in (or have faded out): that corner always drags the tile.
                self.show_bar(tile)
                self._bar_press(tile, handle, pos, event.modifiers())
                return
        if self.pick is not None:
            # Choosing a tile to replace: a left click on a tile answers;
            # nothing else plays, pauses or drags meanwhile.
            if event.button() == Qt.LeftButton and tile is not None:
                _, on_pick = self.pick
                self.pick = None
                self._pick_done_at = time.monotonic()
                on_pick(tile)
                self.update()
            return
        if event.button() == Qt.LeftButton and self._selection_bar_press(pos):
            return
        if tile is None:
            return
        if event.button() == Qt.LeftButton and tile.error:
            for key, box in self.error_buttons(tile):
                if box.contains(pos):
                    if key == "retry":
                        self.retry_tile(tile)
                    else:
                        self.request_remove([tile])
                    return
        mods = event.modifiers()
        if event.button() == Qt.LeftButton and mods & (Qt.ControlModifier | Qt.ShiftModifier):
            # Multi-select (plan 2.10): Ctrl+click toggles, Shift+click takes a range.
            if mods & Qt.ShiftModifier:
                self._select_range(tile)
            else:
                self._toggle_selected(tile)
            return
        if event.button() == Qt.LeftButton:
            if self.selected:
                self.clear_selection()  # a plain click starts over, as in a file list
            # Left-drag scrubs a video (plan 2.9); Alt+drag swaps two tiles; a
            # click without moving pauses. On GIFs and images a drag does nothing.
            self._press = (event.position(), tile)
            self._dragging = False
            if event.modifiers() & Qt.AltModifier:
                self._press_mode = "swap"
            elif tile.entry.kind == VIDEO and not tile.error:
                self._press_mode = "scrub"
            else:
                self._press_mode = "none"
        elif event.button() == Qt.MiddleButton:
            # Middle-drag pans a zoomed tile; a middle click (no drag) shows the
            # file's name and facts.
            self._middle_press = (event.position(), tile)
            if tile.zoomed:
                self._pan = (tile, event.position())
                self.setCursor(Qt.ClosedHandCursor)
            event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._bar_drag is not None:
            self._bar_slide(event.position(), done=True)  # seeks land on the exact frame
            self._bar_drag = None
            return
        if event.button() == Qt.MiddleButton:
            self._end_pan()
            press, self._middle_press = getattr(self, "_middle_press", None), None
            if press is not None and (event.position() - press[0]).manhattanLength() \
                    < QApplication.startDragDistance() and press[1] in self.tiles:
                self.info_requested.emit(press[1], event.globalPosition().toPoint())
            return
        if event.button() != Qt.LeftButton or not self._press:
            return
        _, source = self._press
        target = self.tile_at(event.position())
        if self._dragging:
            if self._press_mode in ("swap", "handle"):
                if target is not None and target is not source:
                    self.swap(source, target)
            elif self._press_mode == "scrub":
                self._finish_scrub()
            self.unsetCursor()
        elif target is source and not self._press_on_title:
            if self.click_still is not None and source.entry.kind in (GIF, IMAGE):
                self.click_still(1)
            elif self.on_picture(source, self._press[0]):
                # Only a click on the picture pauses or plays, not one on the
                # black bars around it.
                source.toggle_pause()
                self._click_paused = source
        self._press_on_title = False
        self._press = None
        self._press_mode = "none"
        self._dragging = False
        if target is not None:
            self.show_bar(target)
        self.update()

    # --- scrubbing (plan 2.9) ----------------------------------------------------

    def _start_scrub(self, tile: Tile, x0: float, wheel=False):
        r = self._rect_of(tile)
        start = tile.progress()[0]
        self._scrub = {"tile": tile, "start": start, "target": start, "x0": x0,
                       "width": r.width() if r is not None else 1.0, "wheel": wheel}
        self.hide_bar()

    def _scrub_to(self, x: float):
        sc = self._scrub
        if sc is None or sc["tile"] not in self.tiles:
            return
        _, dur = sc["tile"].progress()
        target = zoommath.scrub_time(sc["start"], x - sc["x0"], sc["width"], dur)
        if abs(target - sc["target"]) >= 0.02:
            sc["target"] = target
            sc["tile"].seek_to(target)  # keyframe seek: fast while moving
        self.update()

    def _finish_scrub(self):
        sc, self._scrub = self._scrub, None
        if sc is not None and sc["tile"] in self.tiles and sc["target"] != sc["start"]:
            sc["tile"].seek_to(sc["target"], exact=True)  # lands on the exact frame
        self.update()

    def _end_wheel_scrub(self):
        if self._scrub is not None and self._scrub.get("wheel"):
            self._finish_scrub()

    def mouseDoubleClickEvent(self, event):
        if self.pick is not None or (time.monotonic() - self._pick_done_at
                                     < QApplication.doubleClickInterval() / 1000):
            return  # the click that chose a tile (or a click while choosing)
        live = self._live_bars(event.position()) if event.button() == Qt.LeftButton else None
        if live is not None:
            # Quick clicks on a control are two clicks (next, next), not a focus:
            # Qt already sent the second click as a press, which acted on it.
            return
        tile = self.tile_at(event.position())
        if tile is not None and event.button() == Qt.LeftButton:
            self._press = None  # don't treat the second click as a pause toggle
            self._press_mode = "none"
            paused, self._click_paused = self._click_paused, None
            if paused is tile:
                tile.toggle_pause()  # undo the pause from the first click (if it paused)
            self.set_solo(None if self.solo else tile)

    def wheelEvent(self, event):
        """The wheel (or Ctrl+wheel, a touchpad pinch) zooms the tile under the
        mouse toward the cursor (plan 2.9); the wall itself never moves. Alt+wheel
        makes the tile bigger or smaller on the wall. A sideways swipe scrubs.
        Over the hover bars the wheel works the control under it (volume, seek).
        Shift+wheel seeks, and so does the plain wheel over the bottom third of a
        video (the top two thirds zoom). In Browse's preview (``wheel_seeks``)
        the thirds are of the preview itself, the black around the picture too.
        """
        pos = event.position()
        tile = self._tile_under(pos)
        if tile is None and self.wheel_seeks and len(self.tiles) == 1:
            tile = self.tiles[0]  # the black around the preview's picture
        if tile is None:
            return
        mods = event.modifiers()
        dx, dy = event.angleDelta().x(), event.angleDelta().y()
        live = self._live_bars(pos)
        if live is not None:
            control = live[1].control_at(pos)
            action = {"volume": "volume", "mute": "volume", "seek": "seek"}.get(control)
            if action is None:
                return  # elsewhere on the bars the wheel does nothing
        elif mods & Qt.ShiftModifier:
            action = "seek"
        elif (not mods & (Qt.AltModifier | Qt.ControlModifier) and tile.entry.kind == VIDEO
              and not (dx and abs(dx) > abs(dy))
              and (pos.y() >= self.height() * 2 / 3 if self.wheel_seeks
                   else self._in_bottom_third(tile, pos))):
            action = "seek"  # the bottom third of a video scrubs; the rest zooms
        elif dx and abs(dx) > abs(dy) and not mods & Qt.AltModifier:
            self._wheel_scrub(tile, event)
            return
        elif not mods & Qt.AltModifier:
            # Smooth: touchpads and fine wheels magnify a little per event.
            if dy:
                tile.zoom_at(dy / 120 * zoommath.WHEEL_STEP, *self._fractions(tile, pos))
                self._zoom_changed(tile)
            return
        else:
            action = "size"  # Alt+wheel: the tile's size on the wall
        self.show_bar(tile)
        # Touchpads and high-resolution wheels send many small deltas per notch
        # (often 15 of the usual 120); act once per full notch, not per event.
        delta = dy or dx  # Alt may turn it sideways
        now = time.monotonic()
        key = (id(tile), action)
        if self._wheel_key != key or now - self._wheel_time > 0.5:
            self._wheel_key, self._wheel_accum = key, 0
        self._wheel_time = now
        self._wheel_accum += delta
        notches = int(self._wheel_accum / 120)
        if not notches:
            return
        self._wheel_accum -= notches * 120
        if action == "size":
            self.resize_tile(tile, notches)
        elif action == "volume":
            if tile.entry.muted:
                tile.set_muted(False)
            tile.set_volume(max(0.0, min(1.0, tile.entry.volume + 0.05 * notches)))
            self.update()
        else:
            tile.seek(5 * notches)

    def _in_bottom_third(self, tile: Tile, pos: QPointF) -> bool:
        """``pos`` is over the lowest third of the tile's picture as shown."""
        r = self._rect_of(tile)
        vr = self.video_rect(tile)
        shown = r if vr is None else vr.intersected(r)
        return not shown.isEmpty() and pos.y() >= shown.top() + shown.height() * 2 / 3

    def _wheel_scrub(self, tile: Tile, event):
        """A sideways touchpad swipe scrubs like a left-drag (videos only)."""
        if tile.entry.kind != VIDEO or tile.error:
            return
        sc = self._scrub
        if sc is None or sc["tile"] is not tile or not sc.get("wheel"):
            if sc is not None and sc.get("wheel"):
                self._finish_scrub()
            self._start_scrub(tile, 0.0, wheel=True)
            self._scrub["x"] = 0.0
        px = event.pixelDelta().x() or event.angleDelta().x() / 3  # a notch is ~40 px
        self._scrub["x"] += px
        self._scrub_to(self._scrub["x"])
        self._wheel_scrub_end.start()

    # --- commands -----------------------------------------------------------

    def sized_layout(self) -> bool:
        """The puzzle places the tiles: chosen, or because a tile was made bigger
        or smaller in the grid, rows or columns layout."""
        mode = self.cfg.layout_mode
        return mode == "puzzle" or (mode in ("grid", "rows", "columns") and any(
            t.entry.size_weight != 1.0 for t in self.tiles))

    def swap(self, a: Tile, b: Tile):
        """Swap two videos' places in the playlist order and the layout."""
        if self.sized_layout():
            # The puzzle picks positions itself, so a swap trades slots in the
            # current arrangement. That only looks right for similar shapes.
            if max(a.aspect, b.aspect) / min(a.aspect, b.aspect) > 1.3:
                self.message.emit("The puzzle can only swap videos of a similar shape. "
                                  "For free arrangement use justified rows (2) or a grid (4, 5).")
                return
            lt = self._layout_tiles
            if a in lt and b in lt:
                ja, jb = lt.index(a), lt.index(b)
                lt[ja], lt[jb] = b, a
            ia, ib = self.tiles.index(a), self.tiles.index(b)
            self.tiles[ia], self.tiles[ib] = b, a
            self.update()
            return
        ia, ib = self.tiles.index(a), self.tiles.index(b)
        self.tiles[ia], self.tiles[ib] = b, a
        self.schedule_relayout()

    def resize_tile(self, tile: Tile, steps: int):
        """Make a video bigger (steps > 0) or smaller on the wall."""
        current = tile.entry.size_weight
        index = min(range(len(SIZE_STEPS)), key=lambda i: abs(SIZE_STEPS[i] - current))
        index = max(0, min(index + steps, len(SIZE_STEPS) - 1))
        self._set_weight(tile, SIZE_STEPS[index])

    def reset_tile_size(self, tile: Tile):
        self._set_weight(tile, 1.0)

    def reset_all_sizes(self):
        for t in self.tiles:
            t.entry.size_weight = 1.0
        self.schedule_relayout()

    def _set_weight(self, tile: Tile, weight: float):
        if tile.entry.size_weight == weight:
            return
        tile.entry.size_weight = weight
        if self.cfg.layout_mode == "fixed-grid":
            self.message.emit("The fixed grid keeps every cell the same size")
            return
        self.message.emit(f"{tile.title}: size ×{weight:g}")
        self.schedule_relayout()

    def shuffle_order(self):
        random.shuffle(self.tiles)
        self.schedule_relayout(reshuffle=True)

    def sort_by_name(self):
        self.tiles.sort(key=lambda t: natural_key(t.title))
        self.schedule_relayout()

    def set_featured(self, tile: Tile | None):
        """Expand ``tile`` (big on the left, the others in a column on the right,
        all still playing), or None for the usual wall."""
        if tile is self.featured or (tile is not None and tile not in self.tiles):
            return
        self.featured = tile
        self._relayout_timer.stop()
        self._relayout_now()
        self.update()

    def set_solo(self, tile: Tile | None):
        if tile is self.solo:
            return
        self.solo = tile
        self.solo_changed.emit()
        self._sync_solo_audio()
        # Hidden tiles stop decoding while one video is focused.
        self.resume_after_minimize()
        self.sync_hidden_video()
        self._relayout_timer.stop()
        self._relayout_now()

    def step_image(self, tile: Tile, step: int):
        """Show the previous (-1) or next (+1) picture (GIF or image) of the folder."""
        self._step(tile, step, {GIF, IMAGE}, "No other GIFs or images in this folder")

    def step_file(self, tile: Tile, step: int):
        """Previous (-1) or next (+1) file of any kind in the tile's folder
        (the hover bar's buttons, PageUp / PageDown; plan 2.4, 2.13)."""
        self._step(tile, step, {VIDEO, GIF, IMAGE}, "No other files in this folder")

    def _step(self, tile: Tile, step: int, kinds: set, nothing: str):
        """Through the tile's queue (plan 2.13: its own, else its folder in the
        library's order). Past the end: Next mode follows the "at end of queue"
        setting; otherwise it wraps."""
        files = self.queue_of(tile, kinds)
        at_end = self.cfg.queue_end if tile.end_action == NEXT else tilequeue.WRAP
        following = tilequeue.step(tile.entry.path, files, step, at_end)
        if following is None:
            self.message.emit("End of the queue" if len(files) > 1 else nothing)
            return
        self.replace_tile(tile, following)

    # --- bookmarks: moments in a video to jump back to ---------------------------

    def add_bookmark(self, tile: Tile):
        """B: a bookmark where the video is now (not twice in the same second)."""
        if tile.entry.kind != VIDEO:
            self.message.emit("Bookmarks are for videos")
            return
        at = round(tile.progress()[0], 2)
        if any(abs(b - at) < 1.0 for b in tile.bookmarks):
            self.message.emit(f"There is a bookmark at {_fmt(at)} already")
            return
        before = list(tile.bookmarks)
        tile.set_bookmarks([*tile.bookmarks, at])
        self.message.emit(f"Bookmark at {_fmt(at)} (Left/Right jump between bookmarks)")
        self.bookmarks_edited.emit(tile.entry.path, before, list(tile.bookmarks),
                                   f"Bookmark at {_fmt(at)}")
        self.update()

    def remove_bookmark(self, tile: Tile, at: float | None = None):
        """One bookmark, or with ``at`` None all of the video's."""
        before = list(tile.bookmarks)
        tile.set_bookmarks([] if at is None else [b for b in tile.bookmarks if b != at])
        if tile.bookmarks != before:
            gone = len(before) - len(tile.bookmarks)
            self.bookmarks_edited.emit(
                tile.entry.path, before, list(tile.bookmarks),
                f"Deleted the bookmark at {_fmt(at)}" if at is not None and gone == 1
                else f"Deleted {gone} bookmark{'s' * (gone != 1)}")
        self.update()

    def jump_bookmark(self, tile: Tile, step: int) -> bool:
        """Left/Right on a video with bookmarks: the previous or next one (before
        the first: the start). False when it has none (the keys seek instead)."""
        if tile.entry.kind != VIDEO or not tile.bookmarks:
            return False
        now = tile.progress()[0]
        if step > 0:
            later = [b for b in tile.bookmarks if b > now + 0.5]
            if not later:
                self.message.emit("No bookmark after this")
                return True
            to = later[0]
        else:
            # Just after a bookmark (it was jumped to and played on a moment): the one before.
            earlier = [b for b in tile.bookmarks if b < now - 1.5]
            to = earlier[-1] if earlier else 0.0
        tile.seek_to(to, exact=True)
        return True

    def bookmark_at(self, tile: Tile, pos: QPointF) -> float | None:
        """The bookmark whose mark on the seek bar is at ``pos``, if any."""
        bars = self._bars_for(tile)
        seek = bars.controls.get("seek") if bars is not None else None
        duration = tile.progress()[1]
        if seek is None or duration <= 0 or not tile.bookmarks:
            return None
        if abs(pos.y() - seek.center().y()) > seek.height() / 2 + 4:
            return None
        best = min(tile.bookmarks, key=lambda b: abs(seek.left() + seek.width() * b / duration
                                                    - pos.x()))
        x = seek.left() + seek.width() * best / duration
        return best if abs(x - pos.x()) <= 6 else None

    def clip_mark_at(self, tile: Tile, pos: QPointF):
        """The clip mark on the seek bar at ``pos``: ("in", None) for the In mark,
        ("part", i) for a marked part (its band or its ends), else None."""
        bars = self._bars_for(tile)
        seek = bars.controls.get("seek") if bars is not None else None
        duration = tile.progress()[1]
        if seek is None or duration <= 0 or (tile.clip_in is None and not tile.clip_parts):
            return None
        if abs(pos.y() - seek.center().y()) > seek.height() / 2 + 6:
            return None

        def x(t):
            return seek.left() + seek.width() * min(max(t / duration, 0.0), 1.0)

        if tile.clip_in is not None and abs(x(tile.clip_in) - pos.x()) <= 6:
            return ("in", None)
        for i, (a, b) in enumerate(tile.clip_parts):
            if x(a) - 6 <= pos.x() <= x(b) + 6:
                return ("part", i)
        return None

    def replace_with_random(self, tile: Tile, quiet=False) -> bool:
        in_use = {t.entry.path for t in self.tiles}
        choices = [p for p in siblings(tile.entry.path) if p not in in_use]
        if not choices:
            if not quiet:
                self.message.emit("No other videos in that folder")
            return False
        tile.replace(random.choice(choices))
        return True

    def _hidden_paused(self) -> bool:
        """Focus mode with "pause others while focused" (plan 2.3, default on)."""
        return self.solo is not None and self.cfg.pause_others_when_focused

    def set_all_paused(self, paused: bool):
        # While one video is focused, the hidden ones stay paused regardless.
        for t in [self.solo] if self._hidden_paused() else self.tiles:
            t.set_paused(paused)
        self.update()

    def all_paused(self) -> bool:
        if self._hidden_paused():
            return self.solo.paused
        playable = [t for t in self.tiles if t.entry.kind != IMAGE]  # stills don't pause
        return bool(playable) and all(t.paused for t in playable)

    def resume_after_minimize(self):
        """Restore each video's own paused state (hidden ones stay paused in focus
        mode, unless "pause others while focused" is off)."""
        for t in self.tiles:
            hidden = self._hidden_paused() and t is not self.solo
            t.player.pause = True if hidden else t.entry.paused

    def set_all_muted(self, muted: bool):
        for t in self.tiles:
            t.set_muted(muted)
        self.update()

    def mute_all_but(self, tile: Tile):
        """Only ``tile`` is heard (Ctrl+Shift+M, plan 2.5). The master unmutes too,
        or nothing would be heard."""
        for t in self.tiles:
            t.set_muted(t is not tile)
        self.master.set_muted(False)
        self.update()

    def _apply_master(self):
        """The master changed: every tile plays at its own level x the master."""
        for t in self.tiles:
            t.apply_audio()
        self.update()

    def set_solo_audio(self, on: bool):
        self.master.set_solo_audio(on)
        self._sync_solo_audio()

    def _sync_solo_audio(self):
        """Solo audio (a setting, plan 2.5): only the current tile is heard."""
        self.master.set_solo_tile(self.current if self.master.solo_audio else None)

    def restart_all(self):
        for t in self.tiles:
            t.seek_to(0)

    def sync_to(self, source: Tile):
        """Seek every video to the same time as ``source``."""
        pos, _ = source.progress()
        for t in self.tiles:
            if t is not source:
                t.seek_to(pos, exact=True)

    def set_all_end_action(self, action: str):
        """The global mode (footer, Playback menu): every tile follows it again."""
        self.cfg.end_action = action
        for t in self.tiles:
            t.set_end_action(action, own=False)
        self.update()

    def _overridden(self, tile: Tile) -> bool:
        return bool(tile.entry.end_action) and tile.end_action != self.cfg.end_action

    def save_screenshot(self, path: str):
        self.grabFramebuffer().save(path)

    def shutdown(self):
        if self._save_zoom_timer.isActive():
            self._save_zoom_timer.stop()
            self._save_zoom_memory()
        for tile in self.tiles:
            self._destroy_tile(tile)
        self._forget_from_layout({id(t) for t in self.tiles})
        self.tiles.clear()
        self._pool_allowed = False
        if self.pool is not None:
            self.pool.stop()
            self.pool = None


def _fmt(seconds: float) -> str:
    seconds = int(seconds or 0)
    return f"{seconds // 60}:{seconds % 60:02d}"


KIND_LABELS = {VIDEO: "VIDEO", GIF: "GIF", IMAGE: "IMG"}


def _size_text(n: int | None) -> str:
    if n is None:
        return ""
    for unit, scale in (("GB", 1 << 30), ("MB", 1 << 20), ("KB", 1 << 10)):
        if n >= scale:
            return f"{n / scale:.1f} {unit}"
    return f"{n} B"


def _tile_facts(tile: Tile, with_time=True) -> list[str]:
    """What the hover bar says about a tile: name, type, size, time, decoder.

    The plan keeps tiles free of permanent badges (2.14): type, resolution and
    the decode path show here, on hover, instead.
    """
    kind = tile.entry.kind
    label = KIND_LABELS[kind]
    if kind == GIF and not tile.entry.path.lower().endswith(".gif"):
        label = "ANIM"  # an animated WebP or AVIF
    facts = [tile.title, label]
    w, h = tile.size
    if w and h:
        facts.append(f"{w}×{h}")
    size = _size_text(tile.file_bytes)
    if size:
        facts.append(size)
    if kind != IMAGE and with_time:
        pos, dur = tile.progress()
        facts.append(f"{_fmt(pos)} / {_fmt(dur)}")
    if kind == VIDEO:
        if tile.software_fallback:
            facts.append("SW decode")
        else:
            facts.append("GPU decode" if tile.on_gpu else "CPU decode")
        if tile.has_audio is False:
            facts.append("no audio")
    return facts
