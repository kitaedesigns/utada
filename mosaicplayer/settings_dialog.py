"""Settings window."""

from __future__ import annotations

from dataclasses import replace

from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFormLayout, QLabel, QPushButton, QSpinBox,
                               QTabWidget, QVBoxLayout, QWidget)

from . import APP_NAME
from .config import Config
from .layout import BALANCE_MODES, LAYOUT_MODES
from .options import DECODER_MODES, END_ACTIONS

RELOAD_FIELDS = ("decoder_mode", "hwdec_api", "gpu_budget_mpx", "max_gpu_tiles",
                 "auto_threshold_mpx", "scaling", "render_threads")


def _combo(options: dict, current: str) -> QComboBox:
    box = QComboBox()
    for key, label in options.items():
        box.addItem(label, key)
    box.setCurrentIndex(max(0, box.findData(current)))
    return box


def _note(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setStyleSheet("color: #888;")
    return label


class SettingsDialog(QDialog):
    def __init__(self, config: Config, parent=None, thumb_cache=None):
        """``thumb_cache``: the library's ThumbCache, for its size and Clear button."""
        super().__init__(parent)
        self.setWindowTitle(f"{APP_NAME} settings")
        self.setMinimumWidth(560)
        self._original = config
        self.result_config: Config | None = None
        c = config

        tabs = QTabWidget()

        # Layout
        self.layout_mode = _combo(LAYOUT_MODES, c.layout_mode)
        self.gap = QSpinBox(minimum=0, maximum=40, value=c.gap, suffix=" px")
        self.max_crop = QSpinBox(minimum=0, maximum=40, value=round(c.max_crop * 100), suffix=" %")
        self.fixed_cols = QSpinBox(minimum=0, maximum=20, value=c.fixed_cols, specialValueText="auto")
        self.fixed_rows = QSpinBox(minimum=0, maximum=20, value=c.fixed_rows, specialValueText="auto")
        self.balance = _combo(BALANCE_MODES, c.size_balance)
        self.effort = QDoubleSpinBox(minimum=0.2, maximum=10.0, singleStep=0.5,
                                     value=c.layout_effort, suffix=" s")
        form = QFormLayout()
        form.addRow(_note("Layout and end-of-video settings are saved in each playlist. "
                          "What you change here also becomes your default; changes from the "
                          "menus and keys apply to the current playlist until you choose "
                          "Settings → Save current settings as default."))
        form.addRow("Packing mode", self.layout_mode)
        form.addRow("Gap between videos", self.gap)
        form.addRow("Allow cropping up to", self.max_crop)
        form.addRow(_note("0% (the default) always shows the whole picture. A little "
                          "cropping fills tiles and lets the puzzle and justified layouts "
                          "cover the screen with no black bars."))
        form.addRow("Fixed grid columns", self.fixed_cols)
        form.addRow("Fixed grid rows", self.fixed_rows)
        form.addRow("Puzzle: tile sizes", self.balance)
        form.addRow(_note("Equal gives every video the same area; allowing ~15% crop lets it "
                          "fill the screen. Fill first covers more but sizes vary."))
        form.addRow("Puzzle: search time", self.effort)
        tabs.addTab(_page(form), "Layout")

        # Playback
        self.end_action = _combo(END_ACTIONS, c.end_action)
        self.autoplay = QCheckBox("Autoplay new tiles (off: they open paused on the first frame)",
                                  checked=c.autoplay)
        self.autoplay_audio = _combo({"all": "Every new tile", "first": "First new tile only (the rest start muted)",
                                      "none": "None (all start muted)"},
                                     c.autoplay_audio)
        self.start_random = QCheckBox("Start new videos at a random position", checked=c.start_random)
        self.pause_min = QCheckBox("Pause everything when minimised", checked=c.pause_when_minimized)
        self.duplicates = QCheckBox("Allow the same file on the wall more than once",
                                    checked=c.allow_duplicates)
        self.recursive = QCheckBox("Dropped folders include their subfolders",
                                   checked=c.recursive_folders)
        self.one_at_a_time = QCheckBox("Open one file at a time (a new file replaces the "
                                       "current one)", checked=c.one_at_a_time)
        self.max_playing = QSpinBox(minimum=0, maximum=16, value=c.max_playing)
        self.max_playing.setSpecialValueText("Auto")
        self.max_playing.setToolTip("Auto: every video on the wall plays (the wall only takes "
                                    "as many as the graphics card can play). A number: the "
                                    "rest wait, paused, with \"Paused (limit)\".")
        self.pause_others = QCheckBox("Pause the other videos while one is focused",
                                      checked=c.pause_others_when_focused)
        self.solo_audio = QCheckBox("Solo audio: only the tile under the mouse (or the "
                                    "focused one) is heard", checked=c.solo_audio)
        self.queue_end = _combo({"wrap": "Wrap to the first file", "stop": "Stop"}, c.queue_end)
        self.still_seconds = QSpinBox(minimum=1, maximum=60, value=round(c.still_seconds),
                                      suffix=" s")
        self.advance_after_move = QCheckBox("Next mode: after moving or deleting the file, show "
                                            "the next one (else the tile closes)",
                                            checked=c.advance_after_move)
        form = QFormLayout()
        form.addRow("When a video ends", self.end_action)
        form.addRow("Next mode: after the last file", self.queue_end)
        form.addRow("Next mode: show images and GIFs for", self.still_seconds)
        form.addRow(self.advance_after_move)
        form.addRow(self.autoplay)
        form.addRow("Sound for new tiles", self.autoplay_audio)
        form.addRow(self.start_random)
        form.addRow(self.pause_min)
        form.addRow(self.duplicates)
        form.addRow(self.recursive)
        form.addRow(self.one_at_a_time)
        form.addRow(self.pause_others)
        form.addRow("Videos playing at once", self.max_playing)
        form.addRow(self.solo_audio)
        tabs.addTab(_page(form), "Playback")

        # Decoding
        self.decoder_mode = _combo(DECODER_MODES, c.decoder_mode)
        apis = {"auto": "Automatic — NVIDIA zero-copy when available, else Direct3D 11",
                "nvdec": "NVIDIA (NVDEC)", "vaapi": "VA-API (Intel/AMD on Linux)",
                "vulkan": "Vulkan video", "d3d11va": "Direct3D 11 (any GPU on Windows)"}
        self.hwdec_api = _combo(apis, c.hwdec_api)
        self.budget = QSpinBox(minimum=50, maximum=20000, singleStep=100,
                               value=int(c.gpu_budget_mpx), suffix=" Mpx/s")
        self.max_gpu = QSpinBox(minimum=0, maximum=200, value=c.max_gpu_tiles)
        self.threshold = QSpinBox(minimum=0, maximum=2000, singleStep=10,
                                  value=int(c.auto_threshold_mpx), suffix=" Mpx/s")
        self.scaling = _combo({"balanced": "Balanced — cheap downscaling (default)",
                               "quality": "Quality — spline36 / mitchell everywhere",
                               "fast": "Fast — bilinear everywhere"}, c.scaling)
        form = QFormLayout()
        form.addRow("Decoder", self.decoder_mode)
        form.addRow("GPU API", self.hwdec_api)
        form.addRow("GPU decode budget", self.budget)
        form.addRow("Max videos on the GPU", self.max_gpu)
        form.addRow("Auto: GPU only above", self.threshold)
        form.addRow(_note("1080p at 30 fps is about 62 Mpx/s. Each GPU-decoded video also "
                          "costs a few hundred MB of video memory."))
        form.addRow("Scaling", self.scaling)
        self.render_threads = QSpinBox(minimum=1, maximum=16, value=c.render_threads)
        form.addRow("Render threads", self.render_threads)
        form.addRow(_note("More threads keep many tiles smooth; 4 suits ~60 videos."))
        form.addRow(_note("Changing decoder or scaling settings reloads all videos."))
        self.enhance = _combo({"off": "Off (default)",
                               "standard": "Standard — sharper upscaling (RAVU-lite)",
                               "sharp": "Sharp — upscaling plus a light sharpen (CAS)"},
                              c.enhance_preset)
        form.addRow("Enhance (E on a tile)", self.enhance)
        self.enhance_max = QSpinBox(minimum=1, maximum=16, value=c.enhance_max_tiles)
        form.addRow("Enhance at most", self.enhance_max)
        self.enhance_focus = QCheckBox("Enhance the focused tile automatically",
                                       checked=c.enhance_auto_focus)
        form.addRow(self.enhance_focus)
        form.addRow(_note("Enhance works only where a video is shown larger than it was "
                          "recorded (a 720p or 1080p video full screen on a 4K display); "
                          "smaller tiles skip it at no cost."))
        tabs.addTab(_page(form), "Decoding")

        # Interface
        self.titles = _combo({"hover": "Show titles on hover", "always": "Always show titles",
                              "never": "Only show progress on hover"}, c.titles)
        self.hide_cursor = QSpinBox(minimum=0, maximum=60000, singleStep=500,
                                    value=c.hide_cursor_ms, suffix=" ms", specialValueText="never")
        self.on_top = QCheckBox("Always on top (Ctrl+T)", checked=c.stay_on_top)
        self.menubar = QCheckBox("Show menu bar (right-click brings it back)", checked=c.show_menubar)
        self.start_fs = QCheckBox("Always start in full screen", checked=c.start_fullscreen)
        self.hide_panels_fs = QCheckBox("Hide panels in full screen",
                                        checked=c.hide_panels_fullscreen)
        self.remember_zoom = QCheckBox("Remember zoom and pan for each file",
                                       checked=c.remember_zoom)
        self.disk_delete = QCheckBox("Enable delete-from-disk commands (to the Recycle Bin, "
                                     "always asking first)", checked=c.allow_disk_delete)
        self._background = QColor(c.background)
        self.bg_button = QPushButton()
        self.bg_button.clicked.connect(self._pick_background)
        self._update_bg_button()
        self.transparency = _combo({"dark": "Show the background",
                                    "checker": "Show a checkerboard"}, c.transparency)
        form = QFormLayout()
        form.addRow("Titles", self.titles)
        form.addRow("Hide mouse after", self.hide_cursor)
        form.addRow("Background", self.bg_button)
        form.addRow("Transparent GIFs and images", self.transparency)
        form.addRow(self.on_top)
        form.addRow(self.menubar)
        form.addRow(self.start_fs)
        form.addRow(self.hide_panels_fs)
        form.addRow(self.remember_zoom)
        form.addRow(self.disk_delete)
        tabs.addTab(_page(form), "Interface")

        # Files (plan 2.11)
        self.send_chips = QCheckBox("Show the first 3 destinations in the right-click ring",
                                    checked=c.send_chips)
        self.after_move = _combo({"remove": "Remove the tile from the wall",
                                  "keep": "Keep the tile, playing from the new place"},
                                 c.after_move)
        self.move_sidecars = QCheckBox("Move subtitles and other files with the same name too",
                                       checked=c.move_sidecars)
        self.verify_mb = QSpinBox(minimum=0, maximum=1_000_000, singleStep=512,
                                  value=c.verify_mb, suffix=" MB",
                                  specialValueText="never (size only)")
        form = QFormLayout()
        form.addRow("After moving a file", self.after_move)
        form.addRow(self.send_chips)
        form.addRow(self.move_sidecars)
        form.addRow("Checksum copies to another drive up to", self.verify_mb)
        form.addRow(_note("Destinations are set up in Edit > Move to > Manage destinations. "
                          "Moves to another drive copy, check, then delete the original."))
        tabs.addTab(_page(form), "Files")

        # Playlists
        self.restore_session = QCheckBox("Reopen the last session's videos at start",
                                         checked=c.restore_session)
        self.save_positions = QCheckBox("Save playback positions in playlists and the last session",
                                        checked=c.save_positions)
        self.save_paused = QCheckBox("Save paused/playing state in playlists", checked=c.save_paused)
        self.recent_limit = QSpinBox(minimum=0, maximum=50, value=c.recent_limit)
        form = QFormLayout()
        form.addRow(self.restore_session)
        form.addRow(self.save_positions)
        form.addRow(self.save_paused)
        form.addRow("Recent playlists to remember", self.recent_limit)
        form.addRow(_note("Playlists are saved as GridPlayer .gpls files, so they open in "
                          "GridPlayer too."))
        tabs.addTab(_page(form), "Playlists")

        # Library (plan 2.7)
        self._thumb_cache = thumb_cache
        self.cache_cap = QSpinBox(minimum=64, maximum=20000, singleStep=256,
                                  value=c.thumb_cache_mb, suffix=" MB")
        self.cache_size = QLabel()
        self.clear_cache = QPushButton("Clear thumbnail cache")
        self.clear_cache.clicked.connect(self._clear_thumbs)
        self.clear_cache.setEnabled(thumb_cache is not None)
        self._show_cache_size()
        form = QFormLayout()
        form.addRow("Thumbnail cache limit", self.cache_cap)
        form.addRow("Thumbnail cache now", self.cache_size)
        form.addRow(self.clear_cache)
        form.addRow(_note("Thumbnails are kept on this computer so folders open instantly; "
                          "the least recently seen are removed above the limit."))
        tabs.addTab(_page(form), "Library")

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel
                                   | QDialogButtonBox.RestoreDefaults)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.RestoreDefaults).clicked.connect(self._defaults)

        layout = QVBoxLayout(self)
        layout.addWidget(tabs)
        layout.addWidget(buttons)

    def _pick_background(self):
        color = QColorDialog.getColor(self._background, self, "Background colour")
        if color.isValid():
            self._background = color
            self._update_bg_button()

    def _update_bg_button(self):
        self.bg_button.setText(self._background.name())
        self.bg_button.setStyleSheet(
            f"background: {self._background.name()}; color: "
            f"{'black' if self._background.lightness() > 128 else 'white'};")

    def _show_cache_size(self):
        if self._thumb_cache is None:
            self.cache_size.setText("not in use")
            return
        mb = self._thumb_cache.total_bytes() / (1024 * 1024)
        self.cache_size.setText(f"{mb:.1f} MB")

    def _clear_thumbs(self):
        self._thumb_cache.clear()
        self._show_cache_size()

    def _defaults(self):
        """Show the default values; OK applies them, Cancel keeps the current ones."""
        d = Config()
        for box, value in ((self.layout_mode, d.layout_mode), (self.balance, d.size_balance),
                           (self.end_action, d.end_action), (self.decoder_mode, d.decoder_mode),
                           (self.hwdec_api, d.hwdec_api), (self.scaling, d.scaling),
                           (self.titles, d.titles), (self.transparency, d.transparency),
                           (self.after_move, d.after_move),
                           (self.autoplay_audio, d.autoplay_audio),
                           (self.queue_end, d.queue_end), (self.enhance, d.enhance_preset)):
            box.setCurrentIndex(max(0, box.findData(value)))
        for spin, value in ((self.gap, d.gap), (self.max_crop, round(d.max_crop * 100)),
                            (self.fixed_cols, d.fixed_cols), (self.fixed_rows, d.fixed_rows),
                            (self.effort, d.layout_effort), (self.budget, int(d.gpu_budget_mpx)),
                            (self.max_gpu, d.max_gpu_tiles),
                            (self.threshold, int(d.auto_threshold_mpx)),
                            (self.render_threads, d.render_threads),
                            (self.enhance_max, d.enhance_max_tiles),
                            (self.max_playing, d.max_playing),
                            (self.hide_cursor, d.hide_cursor_ms),
                            (self.recent_limit, d.recent_limit),
                            (self.cache_cap, d.thumb_cache_mb),
                            (self.verify_mb, d.verify_mb),
                            (self.still_seconds, round(d.still_seconds))):
            spin.setValue(value)
        for check, value in ((self.autoplay, d.autoplay), (self.start_random, d.start_random),
                             (self.pause_min, d.pause_when_minimized),
                             (self.duplicates, d.allow_duplicates),
                             (self.recursive, d.recursive_folders),
                             (self.one_at_a_time, d.one_at_a_time),
                             (self.pause_others, d.pause_others_when_focused),
                             (self.solo_audio, d.solo_audio),
                             (self.on_top, d.stay_on_top),
                             (self.menubar, d.show_menubar), (self.start_fs, d.start_fullscreen),
                             (self.hide_panels_fs, d.hide_panels_fullscreen),
                             (self.enhance_focus, d.enhance_auto_focus),
                             (self.remember_zoom, d.remember_zoom),
                             (self.disk_delete, d.allow_disk_delete),
                             (self.send_chips, d.send_chips),
                             (self.advance_after_move, d.advance_after_move),
                             (self.move_sidecars, d.move_sidecars),
                             (self.restore_session, d.restore_session),
                             (self.save_positions, d.save_positions),
                             (self.save_paused, d.save_paused)):
            check.setChecked(value)
        self._background = QColor(d.background)
        self._update_bg_button()

    def _accept(self):
        self.result_config = replace(
            self._original,
            layout_mode=self.layout_mode.currentData(),
            gap=self.gap.value(),
            max_crop=self.max_crop.value() / 100,
            fixed_cols=self.fixed_cols.value(),
            fixed_rows=self.fixed_rows.value(),
            size_balance=self.balance.currentData(),
            layout_effort=self.effort.value(),
            end_action=self.end_action.currentData(),
            autoplay=self.autoplay.isChecked(),
            queue_end=self.queue_end.currentData(),
            still_seconds=float(self.still_seconds.value()),
            advance_after_move=self.advance_after_move.isChecked(),
            autoplay_audio=self.autoplay_audio.currentData(),
            start_random=self.start_random.isChecked(),
            pause_when_minimized=self.pause_min.isChecked(),
            allow_duplicates=self.duplicates.isChecked(),
            recursive_folders=self.recursive.isChecked(),
            one_at_a_time=self.one_at_a_time.isChecked(),
            pause_others_when_focused=self.pause_others.isChecked(),
            max_playing=self.max_playing.value(),
            solo_audio=self.solo_audio.isChecked(),
            decoder_mode=self.decoder_mode.currentData(),
            hwdec_api=self.hwdec_api.currentData(),
            gpu_budget_mpx=float(self.budget.value()),
            max_gpu_tiles=self.max_gpu.value(),
            auto_threshold_mpx=float(self.threshold.value()),
            scaling=self.scaling.currentData(),
            render_threads=self.render_threads.value(),
            titles=self.titles.currentData(),
            hide_cursor_ms=self.hide_cursor.value(),
            stay_on_top=self.on_top.isChecked(),
            show_menubar=self.menubar.isChecked(),
            start_fullscreen=self.start_fs.isChecked(),
            hide_panels_fullscreen=self.hide_panels_fs.isChecked(),
            enhance_preset=self.enhance.currentData(),
            enhance_max_tiles=self.enhance_max.value(),
            enhance_auto_focus=self.enhance_focus.isChecked(),
            remember_zoom=self.remember_zoom.isChecked(),
            allow_disk_delete=self.disk_delete.isChecked(),
            send_chips=self.send_chips.isChecked(),
            after_move=self.after_move.currentData(),
            move_sidecars=self.move_sidecars.isChecked(),
            verify_mb=self.verify_mb.value(),
            background=self._background.name(),
            transparency=self.transparency.currentData(),
            restore_session=self.restore_session.isChecked(),
            save_positions=self.save_positions.isChecked(),
            save_paused=self.save_paused.isChecked(),
            recent_limit=self.recent_limit.value(),
            thumb_cache_mb=self.cache_cap.value(),
            recent_files=self._original.recent_files[:self.recent_limit.value()],
        )
        self.accept()


def _page(form: QFormLayout) -> QWidget:
    page = QWidget()
    page.setLayout(form)
    return page
