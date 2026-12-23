"""User settings, saved in the "settings" section of settings.json (plan 2.8).

Earlier versions kept them in QSettings (the registry on Windows); those are
imported once, the first time there is no settings.json yet.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field, fields

from PySide6.QtCore import QSettings

from . import settings_file
from .options import AUTO, GPU_COPY, GPU_ZERO_COPY, LOOP

CONFIG_VERSION = 10

# Allowed values for the settings that pick from a fixed set.
CHOICES = {
    "layout_mode": {"puzzle", "rows", "columns", "grid", "fixed-grid"},
    "size_balance": {"equal", "balanced", "fill"},
    "end_action": {"loop", "next", "random", "stop"},
    "autoplay_audio": {"first", "all", "none"},
    "queue_end": {"wrap", "stop"},
    "decoder_mode": {"auto", "gpu-copy", "gpu-zero-copy", "cpu"},
    "hwdec_api": {"auto", "nvdec", "vaapi", "vulkan", "d3d11va"},
    "scaling": {"balanced", "quality", "fast"},
    "titles": {"hover", "always", "never"},
    "transparency": {"dark", "checker"},
    "library_view": {"grid", "list"},
    "app_mode": {"playback", "browse"},
    "enhance_preset": {"off", "standard", "sharp"},
    "library_kind": {"all", "video", "gif", "image"},
    "library_sort": {"name", "modified", "added", "created", "size", "type", "duration",
                     "resolution"},
    "library_playlist_sort": {"playlist", "name", "modified", "added", "created", "size", "type",
                              "duration", "resolution"},
}

# Allowed ranges for numbers (the same as in the settings window). Values out
# of range in a hand-edited file are clamped; NaN falls back to the default.
RANGES = {
    "gap": (0, 40),
    "max_crop": (0.0, 0.4),
    "fixed_cols": (0, 20),
    "fixed_rows": (0, 20),
    "layout_effort": (0.2, 10.0),
    "gpu_budget_mpx": (50.0, 20000.0),
    "max_gpu_tiles": (0, 200),
    "auto_threshold_mpx": (0.0, 2000.0),
    "render_threads": (1, 16),
    "hide_cursor_ms": (0, 60000),
    "recent_limit": (0, 50),
    "master_volume": (0.0, 1.0),
    "library_width": (0, 4000),
    "library_tree_width": (150, 600),
    "details_width": (240, 400),
    "enhance_max_tiles": (1, 20),
    "max_playing": (0, 20),
    "library_thumb": (72, 360),
    "browse_thumb": (72, 360),
    "thumb_cache_mb": (64, 20000),
}


# Settings that belong to a playlist: saved in it and restored when it is
# opened. Changing them from the menus or keys affects the current playlist;
# they become defaults only through "Save current settings as default" (or the
# settings window).
PLAYLIST_FIELDS = ("layout_mode", "size_balance", "max_crop", "gap", "fixed_cols", "fixed_rows",
                   "end_action")

# Settings files from before the rename (GridMosaic): (old, new) QSettings names.
_RENAMED = ((("gridmosaic", "gridmosaic"), ("mosaicplayer", "mosaicplayer")),
            (("gridmosaic", "window"), ("mosaicplayer", "window")))


def import_old_settings() -> None:
    """The first time there is no settings.json: bring in the QSettings of
    earlier versions (under the old GridMosaic name, or MosaicPlayer's).
    Not with ``DIVA_FRESH_PROFILE`` (a packaged-build check that must not read
    the registry of the PC it runs on)."""
    if settings_file.exists() or os.environ.get("DIVA_FRESH_PROFILE"):
        return
    for old_name, new_name in _RENAMED:
        new = QSettings(*new_name)
        if new.allKeys():
            continue
        old = QSettings(*old_name)
        for key in old.allKeys():
            new.setValue(key, old.value(key))
        new.sync()
    store = QSettings("mosaicplayer", "mosaicplayer")
    settings = {key: store.value(key) for key in store.allKeys()
                if key in _FIELD_NAMES or key == "config_version"}
    window = QSettings("mosaicplayer", "window")
    win = {}
    geometry = window.value("geometry")
    if geometry is not None:
        try:
            win["geometry"] = bytes(geometry.toBase64()).decode("ascii")
        except AttributeError:
            pass  # not a saved geometry
    if window.contains("fullscreen"):
        win["fullscreen"] = str(window.value("fullscreen")).lower() == "true"
    if window.contains("last_dir"):
        win["last_dir"] = str(window.value("last_dir"))
    if settings or win:
        # Values from QSettings may be strings (INI files); Config.load checks them.
        settings_file.write_section("settings", {k: _jsonable(v) for k, v in settings.items()})
        settings_file.write_section("window", win)


def _jsonable(value):
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return str(value)


@dataclass
class Config:
    # Layout. Plan 2.3: an auto grid, and every picture shown whole (never
    # cropped or stretched). Cropping to fill is an opt-in setting.
    layout_mode: str = "grid"
    gap: int = 2
    max_crop: float = 0.0
    fixed_cols: int = 0  # 0 = automatic
    fixed_rows: int = 0
    size_balance: str = "equal"  # puzzle: equal / balanced / fill
    layout_effort: float = 2.5  # seconds the puzzle may spend refining in the background

    # Playback
    start_muted: bool = True  # before plan 2.12; read once to set autoplay_audio
    # Plan 2.12 C: new tiles play at once (off: paused on the first frame), with
    # sound ("all"; or only the first of a batch, "first"; or "none").
    autoplay: bool = True
    autoplay_audio: str = "all"
    # Plan 2.13: Next mode and queues.
    queue_end: str = "wrap"  # past the last file: wrap to the start, or "stop"
    still_seconds: float = 5.0  # images (and GIFs, whole cycles) in Next mode
    advance_after_move: bool = True  # Next mode: a moved/deleted file's tile shows the next
    end_action: str = LOOP
    start_random: bool = False
    pause_when_minimized: bool = True
    pause_others_when_focused: bool = True  # focus mode: the hidden tiles pause
    one_at_a_time: bool = False  # a new file replaces the current tile instead of adding

    # Global audio (plan 2.5): every tile plays at its own volume x the master.
    master_volume: float = 1.0
    master_muted: bool = False
    solo_audio: bool = False  # only the current (hovered or focused) tile is heard

    # Adding files
    allow_duplicates: bool = False  # the same file on the wall twice
    recursive_folders: bool = False  # a dropped folder adds its subfolders' media too

    # Decoding. Every video decodes on the GPU (plan 2.2): with at most 6 tiles
    # the GPU never runs out (6 x 4K30 HEVC: no dropped frames, measured in
    # Phase 1), while CPU-decoding a 4K tile would drop frames.
    # Plan 2.12: frames stay on the GPU where the driver allows it (measured:
    # switching files 3-4x faster than the copy-back path, see PROGRESS.md).
    decoder_mode: str = GPU_ZERO_COPY
    # "auto": NVIDIA's decoder (zero-copy into OpenGL) when the NVIDIA driver is
    # there, else Direct3D 11 (copy back; it has no OpenGL interop).
    hwdec_api: str = "auto"
    gpu_budget_mpx: float = 6000.0  # 6 x 4K60 is ~3000 Mpx/s
    max_gpu_tiles: int = 24
    auto_threshold_mpx: float = 70.0
    scaling: str = "balanced"
    render_threads: int = 4

    # Interface
    titles: str = "hover"  # never / hover / always
    remember_zoom: bool = False  # plan 2.9: zoom and pan per file, kept in settings.json
    # Plan 2.10 B: "Delete file" commands (to the Recycle Bin only). Off: none show.
    allow_disk_delete: bool = False
    # Plan 2.11: sending files to destination folders (the folders themselves are
    # in settings.json's "destinations" section).
    send_chips: bool = True  # the first 3 destinations in the right-click ring
    after_move: str = "remove"  # remove the tile, or "keep" it playing from the new place
    move_sidecars: bool = False  # subtitles etc. with the same name go along
    verify_mb: int = 2048  # checksum copies across drives up to this size
    hide_cursor_ms: int = 2500
    stay_on_top: bool = False
    show_menubar: bool = True
    start_fullscreen: bool = False
    background: str = "#000000"
    transparency: str = "dark"  # what transparent GIFs/PNGs show: dark or checker

    # Playlists
    # Plan 2.8: the wall as it was closed comes back at the next start (files
    # that are gone show as error tiles).
    restore_session: bool = False  # 2.14: the wall starts empty (videos cleared on close)
    save_positions: bool = True
    save_paused: bool = False
    recent_files: list = field(default_factory=list)
    recent_limit: int = 12

    # Library sidebar (plan 2.7)
    library_open: bool = True
    # The whole library (folder tree and files), the same in Playback and Browse;
    # 0: two thumbnail columns in each pane (until you drag it).
    library_width: int = 0
    library_tree_open: bool = True  # the folder tree column (Ctrl+Shift+B)
    library_tree_width: int = 180
    library_view: str = "grid"
    library_kind: str = "all"
    library_sort: str = "name"
    library_sort_desc: bool = False
    library_subfolders: bool = False
    library_thumb: int = 120  # two columns in the default width
    library_hidden_columns: list = field(default_factory=lambda: ["created"])
    library_column_widths: list = field(default_factory=list)
    library_column_order: list = field(default_factory=list)  # List view, by name; drag headers
    browse_thumb: int = 220  # unused since 2026-12-14 (Browse keeps the library's own size)
    browse_loop: bool = True  # Browse's preview loops its video (off: stops at the end)
    app_mode: str = "playback"  # "playback" (the wall) or "browse" (2.14)
    losslesscut_path: str = ""  # LosslessCut.exe, found or chosen once (radial menu)
    # The right-hand Details panel (2.14): closed at first, so the wall is wide.
    details_open: bool = False
    details_width: int = 300
    hide_panels_fullscreen: bool = True  # full screen collapses both panels
    # Enhance (plan 2.16): GPU upscaling (RAVU-lite) on the tiles you turn it on
    # for (E); "sharp" adds a light sharpen (CAS). At most this many at once.
    enhance_preset: str = "off"  # E on a tile while off switches to standard
    enhance_auto_focus: bool = False  # the focused tile is enhanced by itself
    enhance_max_tiles: int = 2
    # Smooth motion (smooth.py): RIFE frame interpolation on one video at a
    # time (Browse's preview; the wall's focused or only video). Needs
    # VapourSynth and the RIFE plugin, installed by the person.
    smooth_motion: bool = False
    # Phase 3: videos playing at once; 0 = Auto (no count: the wall's
    # resolution budget, measured on an RTX 5070 Ti, already keeps it smooth).
    max_playing: int = 0
    library_roots: list = field(default_factory=list)
    library_pinned: list = field(default_factory=list)
    # Folder colors (right-click a folder > Color): the folder's key (normcased
    # path) -> "#rrggbb". They follow a folder that is moved or renamed.
    folder_colors: dict = field(default_factory=dict)
    # Places: the folders left open (each its place in the tree, parts joined by
    # a newline) and the headings left closed (Tags starts closed).
    library_tree_expanded: list = field(default_factory=list)
    library_tree_closed: list = field(default_factory=lambda: ["::group:tags"])
    # The library as it was closed: Places' scroll position, the two panes'
    # sizes ([] with one pane), the pane Places opened folders in (1 or 2) and
    # each pane's current file (the second pane's is in library_pane2).
    library_tree_scroll: int = 0
    library_pane_sizes: list = field(default_factory=list)
    library_active_pane: int = 1
    library_current: str = ""
    library_folder: str = ""
    # R22: a manual playlist's own sort (its order by default), and the tag filter
    library_playlist_sort: str = "playlist"
    library_playlist_desc: bool = False
    library_tag_filter: list = field(default_factory=list)
    # A second library pane under the first (its own folder, view and sort),
    # to drag files between two folders.
    library_split: bool = False
    library_split_vertical: bool = False  # side by side unless a pane was dragged above/below
    library_pane2_first: bool = False  # the second pane dragged to the left (or top)
    library_pane2: dict = field(default_factory=dict)
    thumb_cache_mb: int = 1024

    def __post_init__(self):
        # The saved defaults for the playlist settings (not a dataclass field).
        self._defaults = self.playlist_settings()

    @classmethod
    def load(cls) -> "Config":
        store = settings_file.section("settings")
        cfg = cls()
        for f in fields(cls):
            if f.name not in store:
                continue
            value = _valid(f.name, store[f.name], getattr(cfg, f.name))
            if value is not None:
                setattr(cfg, f.name, value)
        if not store:
            version = CONFIG_VERSION  # a new file: the defaults are already current
        else:
            try:
                version = int(store.get("config_version", 1))
            except (TypeError, ValueError):
                version = 1
        if version < 2:
            # v2: equal-area puzzle. Move values still at the old defaults.
            if abs(cfg.max_crop - 0.12) < 1e-9:
                cfg.max_crop = 0.15
            if abs(cfg.layout_effort - 1.2) < 1e-9:
                cfg.layout_effort = 2.5
        if version < 3:
            # v3: every video on the GPU (at most 6 tiles). Move values still at
            # MosaicPlayer's defaults, which were made for 100+ tiles.
            if cfg.decoder_mode == AUTO:
                cfg.decoder_mode = GPU_COPY
            if abs(cfg.gpu_budget_mpx - 1200.0) < 1e-9:
                cfg.gpu_budget_mpx = 6000.0
        if version < 4:
            # v4: auto grid and whole pictures by default (plan 2.3). Values
            # still at MosaicPlayer's defaults move; your own choices stay.
            if cfg.layout_mode == "puzzle":
                cfg.layout_mode = "grid"
            if abs(cfg.max_crop - 0.15) < 1e-9:
                cfg.max_crop = 0.0
        if version < 5:
            # v5 (plan 2.12): zero-copy decoding with an automatic API. Values
            # still at the v3/v4 defaults move; your own choices stay.
            if cfg.decoder_mode == GPU_COPY:
                cfg.decoder_mode = GPU_ZERO_COPY
            if cfg.hwdec_api == ("d3d11va" if sys.platform == "win32" else "nvdec"):
                cfg.hwdec_api = "auto"
            # "Start new videos muted" turned off: every new tile was heard.
            if not cfg.start_muted:
                cfg.autoplay_audio = "all"
        if version < 6:
            # v6: new tiles are heard by default (they used to start muted
            # after the first). "none" was a deliberate choice and stays.
            if cfg.autoplay_audio == "first":
                cfg.autoplay_audio = "all"
        if version < 7:
            # v7: the folder tree became its own column beside the files; the
            # library gets wider by that much, so the files keep their width.
            cfg.library_width = min(cfg.library_width + cfg.library_tree_width, 1200)
        if version < 8:
            # v8: closing the app clears the wall; it starts empty (your request).
            # Settings > "Reopen the last session's videos" turns it back on.
            cfg.restore_session = False
        if version < 9:
            # v9: the library starts at a third of the window, in both modes
            # (your request, 2026-12-13); drag it and that width is kept.
            cfg.library_width = 0
        if version < 10:
            # v10: the library opens just wide enough for two thumbnail columns in
            # each pane, at the new default size (your request, 2026-12-14).
            cfg.library_width = 0
            cfg.library_thumb = Config.library_thumb
            cfg.library_tree_width = Config.library_tree_width
            pane2 = dict(cfg.library_pane2 or {})
            if "library_thumb" in pane2:
                pane2["library_thumb"] = Config.library_thumb
                cfg.library_pane2 = pane2
        cfg._defaults = cfg.playlist_settings()
        return cfg

    def save(self) -> None:
        """Save the settings; playlist settings are saved as their defaults."""
        values = {f.name: self._defaults.get(f.name, getattr(self, f.name))
                  for f in fields(self)}
        values["config_version"] = CONFIG_VERSION
        settings_file.write_section("settings", values)

    # --- playlist settings ---------------------------------------------------

    def playlist_settings(self) -> dict:
        return {name: getattr(self, name) for name in PLAYLIST_FIELDS}

    def apply_playlist_settings(self, settings) -> None:
        """Use the settings saved in a playlist (invalid or unknown ones are skipped)."""
        if not isinstance(settings, dict):
            return
        for name in PLAYLIST_FIELDS:
            if name in settings:
                value = _valid(name, settings[name], getattr(self, name))
                if value is not None:
                    setattr(self, name, value)

    def use_defaults(self) -> None:
        for name, value in self._defaults.items():
            setattr(self, name, value)

    def is_default(self) -> bool:
        return self.playlist_settings() == self._defaults

    def save_as_default(self, names=PLAYLIST_FIELDS) -> None:
        for name in names:
            self._defaults[name] = getattr(self, name)
        self.save()

    def add_recent(self, path: str) -> None:
        recent = [p for p in self.recent_files if p != path]
        self.recent_files = [path, *recent][: self.recent_limit]


_FIELD_NAMES = frozenset(f.name for f in fields(Config))


def _valid(name, raw, default):
    """``raw`` converted to the type of ``default`` and checked; None if unusable."""
    if isinstance(default, (int, float)) and not isinstance(default, bool) \
            and isinstance(raw, bool):
        return None  # JSON true/false is not a number here
    try:
        value = _coerce(raw, default)
    except (TypeError, ValueError, OverflowError):
        return None  # a damaged entry falls back to its default
    if name in CHOICES and value not in CHOICES[name]:
        return None
    if name in RANGES:
        if value != value:  # NaN
            return None
        lo, hi = RANGES[name]
        value = min(max(value, lo), hi)
    return value


def _coerce(raw, default):
    """Convert to the field type (values imported from QSettings INI files are strings)."""
    if isinstance(default, bool):
        return raw if isinstance(raw, bool) else str(raw).lower() in ("true", "1", "yes")
    if isinstance(default, int):
        return int(float(raw))
    if isinstance(default, float):
        return float(raw)
    if isinstance(default, dict):
        return dict(raw) if isinstance(raw, dict) else {}
    if isinstance(default, list):
        if raw is None:
            return []
        return [str(x) for x in raw] if isinstance(raw, (list, tuple)) else [str(raw)]
    return str(raw)
