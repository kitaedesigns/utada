"""One video tile: an mpv player that renders into its own framebuffer."""

from __future__ import annotations

import logging
import math
import os
import random
import sys
import time
from pathlib import Path

import mpv
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QOpenGLContext
from PySide6.QtOpenGL import QOpenGLFramebufferObject

from . import support
from . import zoom as zoommath
from .audio import effective_volume
from .playlist import GIF, IMAGE, VIDEO, Entry, media_kind
from .render import TileTarget

log = logging.getLogger(__name__)

DEFAULT_ASPECT = 16 / 9
# Switching files (plan 2.12 B): the old frame stays up until the new file's
# first frame is ready (no black flash), but never longer than this.
SWITCH_HOLD_S = 3.0

from .options import AUTO, CPU, GPU_COPY, GPU_ZERO_COPY, LOOP, NEXT

SCALING = {
    "quality": dict(scale="spline36", dscale="mitchell", cscale="spline36"),
    # Tiles are nearly always smaller than the video; cheap downscaling keeps
    # dozens of tiles (and 4K sources) at full frame rate.
    "balanced": dict(scale="spline36", dscale="bilinear", cscale="bilinear",
                     correct_downscaling=False, linear_downscaling=False),
    "fast": dict(scale="bilinear", dscale="bilinear", cscale="bilinear",
                 correct_downscaling=False, linear_downscaling=False, sigmoid_upscaling=False),
}


def _while_open(method):
    """Skip player calls on a closed tile.

    mpv reports from its own threads, so a queued notification (say, the video
    size) can reach the UI after its tile was closed; acting on it would touch a
    shut-down player.
    """
    def wrapper(self, *args, **kwargs):
        if self.closed:
            return None
        return method(self, *args, **kwargs)
    wrapper.__name__, wrapper.__doc__ = method.__name__, method.__doc__
    return wrapper


def _mpv_log(level, prefix, text):
    # Smooth motion's filter fails quietly otherwise (mpv plays on without it).
    if prefix in ("vapoursynth", "user_filter_wrapper") and level in ("fatal", "error", "warn"):
        log.warning("mpv %s: %s", prefix, text.rstrip())
    else:
        log.debug("mpv[%s] %s: %s", level, prefix, text.rstrip())


def _get_proc_address(_ctx, name):
    gl = QOpenGLContext.currentContext()
    return gl.getProcAddress(name) if gl else 0


# Must outlive every render context, so keep a module-level reference.
_PROC_ADDRESS_FN = mpv.MpvGlGetProcAddressFn(_get_proc_address)


ZERO_COPY_APIS = ("nvdec", "vaapi", "vulkan")
_nvidia: bool | None = None


def has_nvidia() -> bool:
    """Is the NVIDIA driver (with its CUDA library, which NVDEC needs) installed?"""
    global _nvidia
    if _nvidia is None:
        import ctypes
        try:
            ctypes.CDLL("nvcuda.dll" if sys.platform == "win32" else "libcuda.so.1")
            _nvidia = True
        except OSError:
            _nvidia = False
    return _nvidia


# Enhance (plan 2.16): bundled mpv shaders, see mosaicplayer/shaders/README.md.
SHADER_DIR = Path(__file__).resolve().parent / "shaders"
ENHANCE_PRESETS = {
    "standard": ["ravu-lite-ar-r3.hook"],
    "sharp": ["ravu-lite-ar-r3.hook", "CAS.glsl"],
}
ENHANCE_MIN_SCALE = 1.0  # drawn at or below source size: no shaders (plan 2.16)


def enhance_shaders(preset: str | None) -> list[str]:
    """The shader files for a preset ([] for off or unknown)."""
    return [str(SHADER_DIR / name) for name in ENHANCE_PRESETS.get(preset or "", [])]


class DecoderPolicy:
    """Decides which tiles decode on the GPU (NVDEC) and which on the CPU.

    Measured on an RTX 3090 with 32 clips of 480p-1080p h264:
      * GridPlayer's VLC/VDPAU path pinned NVDEC at 100% and stuttered;
      * NVDEC zero-copy ran at ~45% (it showed green line artifacts until the
        render workers synchronised with glFinish before handing textures over);
      * every GPU tile costs a CUDA context (a few hundred MB of VRAM), and with
        zero-copy so does every tile, because the interop is set up per player;
      * CPU decoding cost ~3 of 24 cores and no VRAM.
    So by default small videos use the CPU and only large ones use the GPU.
    """

    def __init__(self, mode=AUTO, budget_mpx=1200.0, max_gpu_tiles=24, auto_threshold_mpx=70.0,
                 hwdec_api="nvdec"):
        self.mode = mode
        self.budget_mpx = budget_mpx
        self.max_gpu_tiles = max_gpu_tiles
        self.auto_threshold_mpx = auto_threshold_mpx  # 1080p30 is ~62 Mpx/s
        self.hwdec_api = hwdec_api
        self._gpu: dict[int, float] = {}

    @property
    def apis(self) -> list[str]:
        """Hardware decoders to try, in order (mpv falls back along the list)."""
        if self.hwdec_api != "auto":
            return [self.hwdec_api]
        if sys.platform == "win32":
            return ["nvdec", "d3d11va"] if has_nvidia() else ["d3d11va"]
        return ["nvdec", "vaapi"] if has_nvidia() else ["vaapi"]

    @property
    def gpu_hwdec(self) -> str:
        """mpv's hwdec value. Zero-copy only where OpenGL can take the frames
        (NVDEC through CUDA, VA-API, Vulkan); Direct3D 11 always copies back."""
        zero = self.mode == GPU_ZERO_COPY
        return ",".join(api if zero and api in ZERO_COPY_APIS else f"{api}-copy"
                        for api in self.apis)

    @property
    def interop(self) -> str:
        # Interop is only needed for zero-copy; creating it costs a CUDA
        # context per tile even when the tile decodes on the CPU.
        zero = self.mode == GPU_ZERO_COPY and any(a in ZERO_COPY_APIS for a in self.apis)
        return "auto" if zero else "no"

    def used_mpx(self) -> float:
        return sum(self._gpu.values())

    def gpu_tiles(self) -> int:
        return len(self._gpu)

    def decide(self, tile_id: int, load_mpx: float) -> bool:
        """True if this tile should decode on the GPU."""
        self._gpu.pop(tile_id, None)
        if self.mode == CPU:
            return False
        if self.mode == AUTO and load_mpx < self.auto_threshold_mpx:
            return False
        if (self.used_mpx() + load_mpx > self.budget_mpx
                or self.gpu_tiles() >= self.max_gpu_tiles):
            return False
        self._gpu[tile_id] = load_mpx
        return True

    def release(self, tile_id: int) -> None:
        self._gpu.pop(tile_id, None)


class Tile(QObject):
    aspect_changed = Signal()
    failed = Signal()
    reached_end = Signal()
    _loaded = Signal()  # mpv thread -> UI thread

    def __init__(self, entry: Entry, policy: DecoderPolicy, end_action=LOOP,
                 scaling="balanced", parent=None, background="#000000", checker=False,
                 crop=False, master=None):
        super().__init__(parent)
        self.entry = entry
        # The file's own view, kept in the library database (``store``, set by
        # the canvas): its flip, its rotation and its bookmarks (seconds, in order).
        self.store = None
        self.bookmarks: list[float] = []
        # Clip (I, O, Shift+O): the parts marked so far, (start, end) seconds in
        # the order marked, and the In mark of the next one (None: none).
        self.clip_in: float | None = None
        self.clip_parts: list[tuple[float, float]] = []
        # While a clip is being marked the video stops at its end (no loop, no
        # next file), so the end can be marked with O.
        self._clip_hold = False
        self.master = master  # audio.MasterAudio (plan 2.5); None: no master
        self.policy = policy
        self.end_action = end_action
        self.aspect = DEFAULT_ASPECT
        self.aspect_known = False
        self.created = time.monotonic()
        # A file that is gone (a restored session) shows as an error tile.
        self.error: str | None = None if os.path.isfile(entry.path) else "file not found"
        if self.error:
            log.warning("%s: file not found", entry.path)
        self.uses_gpu = False
        self.load_mpx = 0.0
        self._ctx: mpv.MpvRenderContext | None = None
        self.target = TileTarget()
        self.worker = None  # RenderWorker that owns this tile's GL objects
        self.frames_drawn = 0  # for the stats overlay
        self._dirty = True
        self._paused = bool(entry.paused)
        self._pause_set_at = 0.0  # when the app last set pause (mpv's reports lag)
        self._hwdec_current = "no"
        self._resume_at = entry.position  # restore a saved playlist position once
        self._at_end = False
        self.closed = False
        self._video_pixels = 0
        self.size = (0, 0)  # picture size as shown (after rotation), once known
        self.enhance: str | None = None  # Enhance preset on this tile (plan 2.16), or off
        self.smooth: str | None = None  # Smooth motion: the vf value (smooth.py), or off
        self._shaders_on: str | None = None  # the preset whose shaders mpv has now
        self._drawn_scale = 0.0  # how much larger than its source the picture is drawn
        # Phase 3: the wall's limit on videos playing at once. ``play_gate(tile)``
        # says whether this one may start; ``limited`` marks one it held back.
        self.play_gate = None
        self.limited = False
        self._video_hidden = False  # not on screen: mpv decodes no video (vid=no)
        self._hide_when_loaded = False  # asked to hide before the file had loaded
        self.has_audio: bool | None = None  # None until the file's tracks are known
        self.video_codec: str | None = None  # for the Details panel
        self.audio_codec: str | None = None
        self._fps: float | None = None  # container frame rate, as mpv reports it
        self._file_bytes: tuple[str, int | None] | None = None  # (path, size) cache
        # Zoom and pan (plan 2.9), in mpv's units (see zoom.py). Kept here and
        # sent to mpv without waiting, so the wheel never waits on a busy player.
        self.zoom = 0.0
        self.pan_x = 0.0
        self.pan_y = 0.0
        self.zoom_changed_at = 0.0  # when the zoom badge should show from
        # Switch latency (plan 2.12 B): from the request to the first frame shown.
        self._switch_started: float | None = time.perf_counter()  # the first open too
        self._restarted = False
        # mpv's playback-restart doesn't say which file it is for: a late one from
        # the previous file must not end a switch. Restarts count only after the
        # playlist entry the switch loaded has started.
        self._want_entry: int | None = None
        self._started_entry: int | None = None
        self.hold_decision = (False, False)  # (switching, restarted) at the last render
        self.last_switch_ms: float | None = None
        self.last_switch_cold = True  # the first open of a tile, not a switch
        self.shown_at: float | None = None  # when the current file's first frame showed
        self.duration: float | None = None  # mpv's, for a GIF's cycle (plan 2.13)

        # GPU modes start on the GPU (if there's room) before the size is known;
        # auto/CPU start on the CPU and move up once the video turns out large.
        # GIFs and stills have no hardware decoder: they always use the CPU.
        start_gpu = (policy.mode in (GPU_COPY, GPU_ZERO_COPY) and entry.kind == VIDEO
                     and policy.decide(id(self), 30.0))
        self.uses_gpu = start_gpu

        self.player = mpv.MPV(
            vo="libmpv",
            hwdec=policy.gpu_hwdec if start_gpu else "no",
            gpu_hwdec_interop=policy.interop,
            loop_file=self._loop_value(end_action),
            keep_open="yes",
            # Still images stay on screen (mpv's default shows them for 1 s).
            image_display_duration="inf",
            # Transparent pixels: the tile background, or a checkerboard if chosen
            # (mpv 0.41's default is the checkerboard).
            background="tiles" if checker else "color",
            background_color=background,
            mute="yes" if self._silent() else "no",
            aid="no" if entry.muted else "auto",
            pause=entry.paused,
            speed=1.0,  # no speed controls (plan: out of scope); a playlist's rate is kept
            video_rotate=entry.rotate % 360,
            volume=self._effective_volume() * 100,
            # Whole picture, never stretched (plan 2.3). The layouts size tiles to
            # the picture; panscan=0 letterboxes any leftover instead of cropping.
            # With cropping allowed, fill the tile (the layout keeps the crop small).
            keepaspect="yes",
            panscan=1.0 if crop else 0.0,
            # Many players at once: keep each one lean.
            cache="no",
            demuxer_max_bytes="16MiB",
            demuxer_max_back_bytes="8MiB",
            vd_lavc_threads=2,
            hr_seek="no",
            osc=False,
            input_default_bindings=False,
            input_vo_keyboard=False,
            terminal=False,
            ytdl=False,  # local files only: no network (build plan rule 7)
            sub_auto="no",
            log_handler=_mpv_log,  # (warnings only, unless debugging)
            loglevel="v" if log.isEnabledFor(logging.DEBUG) else "warn",
            **SCALING.get(scaling, SCALING["balanced"]),
        )
        self.player.observe_property("video-params", self._on_video_params)
        self.player.observe_property("pause", self._on_pause)
        self.player.observe_property("hwdec-current", self._on_hwdec)
        self.player.observe_property("eof-reached", self._on_eof)
        self.player.observe_property("track-list", self._on_tracks)
        self.player.observe_property("container-fps", self._on_fps)
        self.player.observe_property("duration", self._on_duration)
        self._drops = {"frame-drop-count": 0, "decoder-frame-drop-count": 0}
        for name in self._drops:
            self.player.observe_property(name, self._on_drops)
        self.player.event_callback("end-file")(self._on_end_file)
        self.player.event_callback("file-loaded")(lambda _event: self._loaded.emit())
        self.player.event_callback("playback-restart")(self._on_restart)
        self.player.event_callback("start-file")(self._on_start_file)
        self._loaded.connect(self._after_load)  # queued: runs on the UI thread
        # Playback starts in init_gl(): libmpv's video output fails to open
        # unless the render context already exists.

    # --- mpv callbacks -----------------------------------------------------
    #
    # These run on mpv's event thread. They only record values and emit
    # signals: calling into the player from here races with the UI thread
    # closing it, and a seek during terminate() crashed libmpv (use after free).

    def _on_video_params(self, _name, params):
        if not params or not params.get("aspect"):
            return
        aspect = params["aspect"]
        if params.get("rotate", 0) % 180 == 90:
            # mpv reports the shape before rotation (EXIF orientation, a phone
            # video's rotation tag) but shows it rotated: lay out the shown shape.
            aspect = 1 / aspect
        w, h = params.get("w", 0), params.get("h", 0)
        size = (h, w) if params.get("rotate", 0) % 180 == 90 else (w, h)
        # A new size counts too, even at the same shape (1080p -> 4K): the
        # decoder choice and the wall's resolution budget depend on it.
        if not self.aspect_known or abs(aspect - self.aspect) > 1e-3 or size != self.size:
            self.size = size
            self.aspect = aspect
            self.aspect_known = True
            self._video_pixels = w * h
            self.aspect_changed.emit()
        self.size = size

    def _on_start_file(self, event):
        self._started_entry = event.data.playlist_entry_id

    def _on_restart(self, _event):
        """mpv: the (new) file's first frame is ready; stop holding the old one."""
        if self._want_entry is not None and self._started_entry != self._want_entry:
            return  # the previous file's, or one skipped by quick switching
        if self._switch_started is not None and not self._restarted:
            self._restarted = True
            self._on_render_update()

    def _on_pause(self, _name, value):
        # mpv reports from its own thread: a report of the state before a quick
        # second press (Space twice) must not undo it. Changes mpv makes itself
        # (paused at the end of a file) still come through.
        if bool(value) != self._paused and time.monotonic() - self._pause_set_at < 0.5:
            return
        self._paused = bool(value)

    def _on_hwdec(self, _name, value):
        value = value or "no"
        if value != self._hwdec_current:
            log.info("%s: decoding with %s", self.title, "CPU" if value == "no" else value)
        self._hwdec_current = value

    def _on_duration(self, _name, value):
        self.duration = value or None

    def _on_drops(self, name, value):
        self._drops[name] = int(value or 0)

    @property
    def dropped_frames(self) -> int:
        """Frames mpv dropped (at output plus in the decoder), for this file."""
        return sum(self._drops.values())

    def _on_fps(self, _name, value):
        self._fps = value or None

    def _on_tracks(self, _name, tracks):
        if tracks:  # empty while a file is opening
            self.has_audio = any(t.get("type") == "audio" for t in tracks)
            # For the Details panel (2.14): the video and audio codecs (the
            # selected track, else the first: a muted tile may select none).
            for kind in ("video", "audio"):
                mine = [t for t in tracks if t.get("type") == kind]
                t = next((t for t in mine if t.get("selected")), mine[0] if mine else None)
                if t is None:
                    continue
                name = (t.get("codec-desc") or t.get("codec") or "").split(" (")[0]
                if kind == "audio" and t.get("demux-channel-count"):
                    name += f", {t['demux-channel-count']} ch"
                setattr(self, f"{kind}_codec", name or None)
            # An image file with a moving picture (animated WebP or AVIF) plays
            # like a GIF; mpv marks real stills as "image".
            if (media_kind(self.entry.path) == IMAGE
                    and any(t.get("type") == "video" and t.get("image") is False
                            for t in tracks)):
                self.entry.animated_path = self.entry.path

    def _on_eof(self, _name, value):
        self._at_end = bool(value)
        if value and self.end_action != LOOP and not self._clip_hold:
            self.reached_end.emit()

    @_while_open
    def _after_load(self):
        """UI thread: restore a saved position or jump to a random one."""
        if self._hide_when_loaded:
            self.set_video_hidden(True)
        if self._resume_at:
            self.seek_to(self._resume_at, exact=True)
            self._resume_at = 0.0
        elif self.entry.start_random:
            self.seek_random()

    def _on_end_file(self, event):
        if self.closed:
            # Closing frees the render context first, which mpv reports as a
            # playback error. Signalling it from here during teardown kept the
            # closed tile (and its player) alive for good.
            return
        reason = getattr(event.data, "reason", None)
        if reason == mpv.MpvEventEndFile.ERROR:
            self.error = "cannot play this file"
            log.warning("%s: cannot play this file (%s)", self.title,
                        getattr(event.data, "error", None) or "unknown error")
            self.failed.emit()

    # --- decoder assignment (UI thread) -------------------------------------

    @_while_open
    def apply_decoder_policy(self):
        if self.entry.kind != VIDEO:
            # GIFs and stills have no hardware decoder (a still decodes once anyway).
            self.load_mpx = 0.0
            self.policy.release(id(self))
            use_gpu = False
        else:
            # The frame rate as mpv reported it: asking the player directly waits
            # while it is busy opening files, which froze the UI for up to 0.2 s
            # per new video.
            self.load_mpx = self._video_pixels * (self._fps or 30.0) / 1e6
            use_gpu = self.policy.decide(id(self), self.load_mpx)
        if use_gpu != self.uses_gpu:
            self.uses_gpu = use_gpu
            # Asynchronous for the same reason.
            self.player.command_async("set", "hwdec", self._hwdec(use_gpu))

    @property
    def on_gpu(self) -> bool:
        return self._hwdec_current not in ("no", "")

    @property
    def software_fallback(self) -> bool:
        """Hardware decoding was asked for but this video decodes on the CPU
        (a format the GPU can't decode, or the GPU refused)."""
        return (self.uses_gpu and self.entry.kind == VIDEO and self.aspect_known
                and not self.error and not self.on_gpu)

    @property
    def file_bytes(self) -> int | None:
        """Size of the file on disk (looked up once per file)."""
        path = self.entry.path
        if self._file_bytes is None or self._file_bytes[0] != path:
            try:
                size = os.path.getsize(path)
            except OSError:
                size = None
            self._file_bytes = (path, size)
        return self._file_bytes[1]

    @_while_open
    def set_look(self, color: str, checker: bool, crop: bool):
        """Background behind transparent pixels and around the picture; cropping."""
        self.player.background = "tiles" if checker else "color"
        self.player.background_color = color
        self.player.panscan = 1.0 if crop else 0.0

    # --- rendering (render-worker thread, its GL context current) -----------

    def init_gl(self):
        try:
            self._ctx = mpv.MpvRenderContext(
                self.player, "opengl",
                opengl_init_params={"get_proc_address": _PROC_ADDRESS_FN},
            )
        except Exception:
            log.exception("could not create the video output for %s", self.entry.path)
            self.error = "could not start video output"
            self.failed.emit()
            return
        self._ctx.update_cb = self._on_render_update
        if self.player.path is None and self.error is None:
            if self._resume_at and math.isfinite(self._resume_at) and self._resume_at > 0:
                # Start there (mpv's own start option, on the exact frame: these
                # players otherwise seek to keyframes) rather than seeking once
                # loaded, so the first frame shown is already the right one.
                self.player.loadfile(self.entry.path, start=f"{self._resume_at:.3f}",
                                     hr_seek="yes")
                self._resume_at = 0.0
            else:
                self.player.play(self.entry.path)

    def _on_render_update(self):
        self._dirty = True
        worker = self.worker
        if worker is not None:
            worker.mark(self)

    def needs_render(self) -> bool:
        return self._dirty

    def request_size(self, width: int, height: int):
        """Called by the window when the layout changes the tile's size."""
        if self.target.size != (width, height):
            self.target.size = (width, height)
            self._dirty = True
            if self.worker is not None:
                self.worker.mark(self)

    def render_into_back(self) -> bool | None:
        """Render a new frame into the back buffer.

        True if something was drawn, None if the window is drawing from this
        tile right now (try again shortly), False if there was nothing to do.
        """
        if self._ctx is None or self._video_hidden:
            return False  # hidden: keep the last frame, don't render "no video"
        width, height = self.target.size
        if width < 1 or height < 1:
            return False
        back = self.target.back
        resized = back is None or back.width() != width or back.height() != height
        # Switching files: mpv must keep rendering to make progress, but what it
        # draws before the new file's first frame (black) isn't shown: the
        # previous file's last frame stays up instead (no black flash).
        switching, restarted = self._switch_started is not None, self._restarted
        self.hold_decision = (switching, restarted)
        hold = (switching and not restarted
                and self.frames_drawn > 0
                and time.perf_counter() - self._switch_started < SWITCH_HOLD_S)
        has_frame = self._ctx.update()
        if not (has_frame or resized or self._dirty):
            return False
        # Wait until the window is done drawing from this buffer (also before
        # replacing it with a resized one).
        if not self.target.claim_back():
            self._dirty = True  # don't lose the new frame
            return None
        if resized:
            self.target.back = back = QOpenGLFramebufferObject(width, height)
        self._dirty = False
        # Don't wait for the frame's display time: with dozens of tiles those
        # waits add up and the whole wall drops frames.
        self._ctx.render(flip_y=False, block_for_target_time=False,
                         opengl_fbo={"w": width, "h": height, "fbo": back.handle()})
        return not hold

    def swap_buffers(self, written=None):
        """Show the frame just rendered; ``written`` is the fence after rendering it."""
        self.frames_drawn += 1
        if self._switch_started is not None and self._restarted:
            self.last_switch_ms = (time.perf_counter() - self._switch_started) * 1000
            self._switch_started = None
            self.shown_at = time.perf_counter()
            log.info("%s: first frame after %.0f ms (%s)", self.title, self.last_switch_ms,
                     "open" if self.last_switch_cold else "switch")
        with self.target.lock:
            self.target.front, self.target.back = self.target.back, self.target.front
            old, self.target.write_fence = self.target.write_fence, (
                written.acquire() if written is not None else None)
        if old is not None:
            old.release()  # an earlier frame the window never drew
        # The new back buffer still holds an older frame; re-render it next time
        # even if mpv has no new frame, so both buffers converge after a resize.
        self._dirty = self._dirty or self.target.back is None

    def release_gl(self):
        if self._ctx is not None:
            self._ctx.free()
            self._ctx = None
        self.target.drop_fences()
        with self.target.lock:
            self.target.front = self.target.back = None

    # --- controls (UI thread) -----------------------------------------------

    @property
    def title(self) -> str:
        return Path(self.entry.path).stem if "://" not in self.entry.path else self.entry.path

    @property
    def paused(self) -> bool:
        return self._paused

    @_while_open
    def set_paused(self, paused: bool):
        if self.entry.kind == IMAGE:
            return  # a still has nothing to play or pause
        if not paused and self.play_gate is not None and not self.play_gate(self):
            paused = True  # over the limit of videos playing at once
            self.limited = True
        else:
            self.limited = False
        if not paused and self._at_end:
            self.seek_to(0)  # stopped at the end ("stop" mode): play again from the start
        self._paused = paused
        self._pause_set_at = time.monotonic()
        self.player.pause = paused
        self.entry.paused = paused

    def toggle_pause(self):
        self.set_paused(not self.paused)

    @_while_open
    def set_video_hidden(self, hidden: bool):
        """Phase 3: a tile that can't be seen (another one focused, the window
        minimised) but keeps playing decodes no video; its sound goes on."""
        if hidden == self._video_hidden or self.entry.kind != VIDEO or self.error:
            self._hide_when_loaded = False
            return
        if hidden and self.has_audio is not True:
            # Only a tile with sound keeps playing without its video. A silent one
            # would have no track left: mpv gives up on a file still loading
            # (a silent video added from Browse) or loops back to the start.
            # Until the tracks are known, wait and decide once loaded.
            self._hide_when_loaded = self.has_audio is None
            return
        self._hide_when_loaded = False
        self._video_hidden = hidden
        self.player["vid"] = "no" if hidden else "auto"
        if not hidden:
            self._on_render_update()

    def _effective_volume(self) -> float:
        master = self.master.volume if self.master is not None else 1.0
        return effective_volume(self.entry.volume, master)

    def _silent(self) -> bool:
        return self.entry.muted or (self.master is not None and self.master.silences(self))

    @property
    def audible(self) -> bool:
        """Heard right now: not muted by itself, the master or solo audio."""
        return not self._silent()

    @_while_open
    def apply_audio(self):
        """Send the effective volume and mute to mpv (after a tile or master change)."""
        volume = self._effective_volume()
        silent = self._silent()
        self.player.volume = volume * 100
        self.player.mute = silent
        log.debug("%s: tile %d%% x master %d%% = %d%%%s", self.title,
                  round(self.entry.volume * 100),
                  round((self.master.volume if self.master else 1.0) * 100),
                  round(volume * 100), ", silent" if silent else "")

    @_while_open
    def set_muted(self, muted: bool):
        self.entry.muted = muted
        if not muted:
            self.player.aid = "auto"
        self.apply_audio()
        if muted:
            # Muted by itself: skip audio decoding entirely. (The master and solo
            # audio only mute, so unmuting them is instant.)
            self.player.aid = "no"

    @_while_open
    def set_volume(self, volume: float):
        self.entry.volume = max(0.0, min(volume, 1.5))
        self.apply_audio()

    @_while_open
    def rotate_by(self, degrees: int = 90):
        """Turn the picture clockwise (mpv rotates on the GPU; the new shape comes
        back through video-params and the wall lays out again). Remembered for
        this file, not for the tile: the next file shows its own turn."""
        self.entry.rotate = (self.entry.rotate + degrees) % 360
        self.reset_zoom()
        self.player.command_async("set", "video-rotate", str(self.entry.rotate))
        if self.store is not None and "://" not in self.entry.path:
            self.store.set_rotation(self.entry.path, self.entry.rotate)

    def toggle_flip(self):
        """Mirror left to right. Drawn mirrored by the canvas: free, and it keeps
        the zero-copy GPU decoding (an mpv filter would not)."""
        self.entry.flip = not self.entry.flip
        if self.store is not None and "://" not in self.entry.path:
            self.store.set_flip(self.entry.path, self.entry.flip)

    def load_view(self, new_file: bool):
        """The file's remembered flip, rotation and bookmarks. ``new_file``: another
        file in this tile, so a flip or turn never set for it means none."""
        known = self.store is not None and "://" not in self.entry.path
        if new_file:
            self.clip_in, self.clip_parts = None, []
            self._clip_hold = False
        flip, self.bookmarks = self.store.media_info(self.entry.path) if known else (None, [])
        if flip is not None:
            self.entry.flip = flip
        elif new_file:
            self.entry.flip = False
        turn = self.store.rotation(self.entry.path) if known else None
        before = self.entry.rotate
        if turn is not None:
            self.entry.rotate = turn
        elif new_file:
            self.entry.rotate = 0
        if self.entry.rotate != before and not self.closed:
            self.player.command_async("set", "video-rotate", str(self.entry.rotate))

    def set_bookmarks(self, seconds):
        self.bookmarks = sorted(seconds)
        if self.store is not None and "://" not in self.entry.path:
            self.store.set_bookmarks(self.entry.path, self.bookmarks)

    @_while_open
    def _loop_value(self, action: str) -> str:
        # GIFs keep looping in Next mode: they advance after a display time
        # (plan 2.13), not after one cycle. Marking a clip: stop at the end.
        if self._clip_hold:
            return "no"
        return "inf" if action == LOOP or (action == NEXT and self.entry.kind == GIF) else "no"

    def set_clip_hold(self, on: bool):
        """Marking a clip (I pressed, or parts marked): the video stops at its
        end instead of looping or going on to the next file; off: as before."""
        on = bool(on)
        if on != self._clip_hold:
            self._clip_hold = on
            if not self.closed:
                self.player.loop_file = self._loop_value(self.end_action)

    def set_end_action(self, action: str, own=True):
        """``own``: the tile's own choice (kept in the session), not the global one."""
        self.end_action = action
        self.entry.end_action = action if own else ""
        self.player.loop_file = self._loop_value(action)

    def set_enhance(self, preset: str | None):
        """Enhance (plan 2.16) on or off (``None``) for this tile. GIFs are left
        alone. The shaders are only given to mpv while the picture is drawn
        larger than its source (``set_drawn_scale``); otherwise mpv has none,
        so an idle Enhance costs nothing."""
        if self.entry.kind == GIF or not enhance_shaders(preset):
            preset = None
        self.enhance = preset
        self._sync_shaders()

    def set_smooth(self, vf: str | None):
        """Smooth motion (smooth.py) on (mpv's ``vf`` value) or off (None), for
        videos only. Hardware decoding goes to its copy-back form while it is
        on: the filter needs the frames in memory."""
        if self.entry.kind != VIDEO:
            vf = None
        if vf == self.smooth:
            return
        self.smooth = vf
        self._sync_smooth()

    def _hwdec(self, use_gpu: bool) -> str:
        if not use_gpu:
            return "no"
        hwdec = self.policy.gpu_hwdec
        if self.smooth:
            hwdec = ",".join(a if a.endswith("-copy") else f"{a}-copy" for a in hwdec.split(","))
        return hwdec

    @_while_open
    def _sync_smooth(self):
        if self.uses_gpu:
            self.player.command_async("set", "hwdec", self._hwdec(True))
        self.player.command_async("set", "vf", self.smooth or "")

    def set_drawn_scale(self, scale: float):
        """How many screen pixels per source pixel the picture is drawn at now."""
        if abs(scale - self._drawn_scale) > 1e-3:
            self._drawn_scale = scale
            self._sync_shaders()

    @_while_open
    def _sync_shaders(self):
        want = self.enhance if self.enhance and self._drawn_scale > ENHANCE_MIN_SCALE else None
        if want == self._shaders_on:
            return
        # Changed while it plays: no reload, no black frame.
        self.player.command("change-list", "glsl-shaders", "clr", "")
        for path in enhance_shaders(want):
            self.player.command("change-list", "glsl-shaders", "append", path)
        self._shaders_on = want

    def enhancing(self) -> bool:
        """Enhance is on and its shaders are working on this picture now (it is
        drawn larger than its source); False when off or idle."""
        return self._shaders_on is not None

    def seek(self, seconds: float):
        self._seek(seconds, "relative", "keyframes")

    @_while_open
    def seek_to(self, seconds: float, exact=False):
        """Seek to a time. Keyframe seeks are fast; ``exact`` lands on the frame."""
        duration = self.player.duration
        if duration:  # past the end (e.g. syncing to a longer video): go near the end
            seconds = min(seconds, max(duration - 0.05, 0.0))
        self._seek(max(0.0, seconds), "absolute", "exact" if exact else "keyframes")

    @_while_open
    def _seek(self, amount, reference, precision):
        if self.error or self.player.duration is None or not math.isfinite(amount):
            return  # nothing playable (yet) to seek in, or a nonsense target
        try:
            self.player.seek(amount, reference, precision)
        except (SystemError, ValueError) as e:  # mpv refused (mid-load, odd file)
            log.warning("seek %s %s failed for %s: %s", amount, reference, self.title, e)

    @_while_open
    def seek_random(self):
        duration = self.player.duration
        if duration and math.isfinite(duration) and duration > 0:
            # Exact: a keyframe seek snaps to the nearest keyframe, often seconds
            # apart, so similar videos all landed on the same few spots.
            self.seek_to(random.uniform(0, duration * 0.9), exact=True)

    @property
    def zoomed(self) -> bool:
        return self.zoom > 0.0

    @_while_open
    def set_view(self, zoom: float, pan_x: float = 0.0, pan_y: float = 0.0, badge=True):
        """Zoom (log2, 0 = fit) and pan, clamped so the picture never leaves the tile."""
        zoom = zoommath.clamp_zoom(zoom)
        pan_x, pan_y = zoommath.clamp_pan(zoom, pan_x), zoommath.clamp_pan(zoom, pan_y)
        if (zoom, pan_x, pan_y) == (self.zoom, self.pan_x, self.pan_y):
            return
        if badge and zoom != self.zoom:
            self.zoom_changed_at = time.monotonic()
        self.zoom, self.pan_x, self.pan_y = zoom, pan_x, pan_y
        for name, value in (("video-zoom", zoom), ("video-pan-x", pan_x),
                            ("video-pan-y", pan_y)):
            self.player.command_async("set", name, f"{value:.6f}")

    def zoom_at(self, steps: float, fx: float, fy: float):
        """Zoom by ``steps`` (log2 units) keeping the picture point under (fx, fy) still.

        fx, fy: the cursor as fractions of the picture's unzoomed rectangle.
        """
        if self.entry.flip:
            fx = 1.0 - fx
        self.set_view(*zoommath.zoom_about(self.zoom, self.pan_x, self.pan_y,
                                           self.zoom + steps, fx, fy))

    def zoom_to(self, zoom: float, fx: float = 0.5, fy: float = 0.5):
        self.set_view(*zoommath.zoom_about(self.zoom, self.pan_x, self.pan_y, zoom, fx, fy))

    def pan_by(self, dx: float, dy: float, video_w: float, video_h: float):
        """Move the zoomed picture by (dx, dy) screen pixels (it follows the cursor)."""
        if not self.zoomed:
            return
        if self.entry.flip:
            dx = -dx  # the picture is mirrored: drag the way it looks
        self.set_view(self.zoom, zoommath.pan_by(self.zoom, self.pan_x, dx, video_w),
                      zoommath.pan_by(self.zoom, self.pan_y, dy, video_h), badge=False)

    def reset_zoom(self):
        self.set_view(0.0, 0.0, 0.0)

    def progress(self) -> tuple[float, float]:
        if self.closed:
            return (0.0, 0.0)
        return (self.player.time_pos or 0.0, self.player.duration or 0.0)

    @_while_open
    def snapshot_position(self):
        """Copy the current position into the entry before saving a playlist.

        A video that hasn't loaded yet (or hasn't reached its saved position)
        keeps the position it was opened with.
        """
        if self._resume_at or self.error:
            return
        position = self.player.time_pos
        if position is not None:
            self.entry.position = position

    @_while_open
    def replace(self, path: str, start: float = 0.0):
        """Load another file into this tile's player (volume and mute carry over),
        from ``start`` seconds (on that exact frame) if given."""
        self.entry.path = path
        self.load_view(new_file=True)
        self.error = None
        self.aspect_known = False
        self.has_audio = None
        self.video_codec = self.audio_codec = None
        self.created = time.monotonic()
        self.reset_zoom()  # a new file starts at fit
        self._switch_started = time.perf_counter()
        self._restarted = False
        self.last_switch_cold = False
        self.shown_at = None
        self.duration = None
        self.player.loop_file = self._loop_value(self.end_action)  # the kind may differ
        self._want_entry = None  # until known: any restart counts
        if start and math.isfinite(start) and start > 0:
            self.player.loadfile(path, start=f"{start:.3f}", hr_seek="yes")
        else:
            self.player.play(path)
        try:  # loadfile appends the new entry last
            self._want_entry = self.player.playlist[-1]["id"]
        except Exception:  # an mpv without entry ids: the old behaviour
            self._want_entry = None

    def close(self):
        """Free the player. GL resources must already be released by the worker."""
        self.policy.release(id(self))
        self.closed = True  # late calls (queued from mpv threads) become no-ops
        support.terminate_player(self.player)  # (keeps drag-and-drop working)
