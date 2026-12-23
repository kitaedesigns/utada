"""Moving and copying files to a destination folder (plan 2.11), safely.

- Never overwrites by accident: ``target_for`` picks "name (2).mp4" for Keep
  both; Replace must be asked for explicitly.
- Same drive: a rename. Another drive: copy, check the size (and a SHA-256 of
  both files when the file is under the checksum limit), only then delete the
  original. If anything fails, the original stays and a partial copy is removed.
- Refuses system folders and destinations that are offline or missing (never
  creates them unless the destination says so). Long paths (over 260
  characters) and network paths work through the ``\\\\?\\`` prefix.
- Every operation is logged.

Runs in a worker thread; ``progress(done_bytes, total_bytes)`` is called as it
goes. Pure Python apart from that, so it is unit-tested without Qt.
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import sys
import time
from dataclasses import dataclass, field


from .trash import _inside, _system_folders

log = logging.getLogger(__name__)

CHUNK = 4 * 1024 * 1024
DEFAULT_VERIFY_MB = 2048  # checksum files up to 2 GB (setting)
SIDECAR_EXTENSIONS = (".srt", ".ass", ".ssa", ".vtt", ".sub", ".idx", ".sup", ".nfo",
                      ".txt", ".xmp", ".json")

KEEP_BOTH, REPLACE, SKIP = "keep_both", "replace", "skip"


class OperationError(Exception):
    """A move or copy that did not happen; the message says why (for the notice)."""


@dataclass
class Result:
    source: str
    target: str
    copied: bool  # True: a copy was made (Copy, or a move across drives)
    sidecars: list = field(default_factory=list)  # (source, target) pairs moved along


def long_path(path: str) -> str:
    """Windows: the \\\\?\\ form, so paths over 260 characters work."""
    if sys.platform != "win32":
        return path
    full = os.path.abspath(path)
    if full.startswith("\\\\?\\"):
        return full
    if full.startswith("\\\\"):
        return "\\\\?\\UNC\\" + full[2:]
    return "\\\\?\\" + full


def same_folder(path: str, folder: str) -> bool:
    return (os.path.normcase(os.path.abspath(os.path.dirname(path)))
            == os.path.normcase(os.path.abspath(folder)))


def check_destination(folder: str, create_missing=False) -> str | None:
    """Why a destination folder can't be used now, or None."""
    if not folder:
        return "no folder set"
    if any(_inside(folder, system) for system in _system_folders()):
        return "it is a system folder"
    if not os.path.isdir(long_path(folder)):
        if create_missing:
            return None  # made when first used
        return "the folder is missing or offline"
    if not os.access(long_path(folder), os.W_OK):
        return "the folder is read-only"
    return None


def target_for(source: str, folder: str, policy: str = KEEP_BOTH) -> str | None:
    """Where ``source`` goes in ``folder``. With a name collision: KEEP_BOTH adds
    " (2)", " (3)", … before the extension; REPLACE keeps the name; SKIP gives None."""
    name = os.path.basename(source.rstrip("\\/"))
    target = os.path.join(folder, name)
    if not os.path.exists(long_path(target)):
        return target
    if policy == SKIP:
        return None
    if policy == REPLACE:
        return target
    # (A folder's name has no extension: "My.Talks (2)", not "My (2).Talks".)
    stem, ext = (name, "") if os.path.isdir(long_path(source)) else os.path.splitext(name)
    n = 2
    while True:
        candidate = os.path.join(folder, f"{stem} ({n}){ext}")
        if not os.path.exists(long_path(candidate)):
            return candidate
        n += 1


def sidecars(path: str) -> list[str]:
    """Files next to ``path`` with the same base name and a subtitle/info extension."""
    folder, name = os.path.split(os.path.abspath(path))
    stem = os.path.splitext(name)[0]
    found = []
    try:
        entries = os.listdir(long_path(folder))
    except OSError:
        return []
    for other in entries:
        o_stem, o_ext = os.path.splitext(other)
        if o_ext.lower() in SIDECAR_EXTENSIONS and (o_stem == stem
                                                     or o_stem.startswith(stem + ".")):
            found.append(os.path.join(folder, other))
    return sorted(found)


def _same_drive(a: str, b: str) -> bool:
    try:
        return os.stat(long_path(a)).st_dev == os.stat(long_path(os.path.dirname(b))).st_dev
    except OSError:
        return False


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(long_path(path), "rb") as f:
        for chunk in iter(lambda: f.read(CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def _copy_verified(source: str, target: str, progress=None, verify_bytes=None,
                   fail_after: int | None = None) -> None:
    """Copy to a temporary name next to the target, check it, then rename it into
    place. ``fail_after`` (tests only) simulates a disk that fails after N bytes."""
    total = os.path.getsize(long_path(source))
    tmp = target + ".diva-partial"
    done = 0
    try:
        with open(long_path(source), "rb") as src, open(long_path(tmp), "wb") as dst:
            while True:
                chunk = src.read(CHUNK)
                if not chunk:
                    break
                if fail_after is not None and done + len(chunk) > fail_after:
                    raise OSError(28, "No space left on device (simulated)")
                dst.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
            dst.flush()
            os.fsync(dst.fileno())
        shutil.copystat(long_path(source), long_path(tmp))
        if os.path.getsize(long_path(tmp)) != total:
            raise OperationError("the copy's size does not match")
        limit = DEFAULT_VERIFY_MB * 1024 * 1024 if verify_bytes is None else verify_bytes
        if total <= limit and _sha256(source) != _sha256(tmp):
            raise OperationError("the copy's checksum does not match")
        os.replace(long_path(tmp), long_path(target))
    except BaseException:
        try:
            os.remove(long_path(tmp))
        except OSError:
            pass
        raise


IN_USE_WAIT_S = 5.0  # how long a move waits for this app's own players to let go of the file
OTHER_PROGRAM_WAIT_S = 1.0  # and for another program (a virus scan passes; an editor stays)


def holders(path: str) -> list[str]:
    """The other programs that have ``path`` open, by name (Windows' Restart
    Manager): ["Topaz Video AI"]. [] when there are none, on other systems, or when
    Windows can't tell. Never raises; this app itself is left out."""
    if sys.platform != "win32":
        return []
    try:
        import ctypes
        from ctypes import wintypes

        class Unique(ctypes.Structure):
            _fields_ = [("pid", wintypes.DWORD), ("start", wintypes.FILETIME)]

        class Info(ctypes.Structure):
            _fields_ = [("process", Unique), ("app", wintypes.WCHAR * 256),
                        ("service", wintypes.WCHAR * 64), ("type", ctypes.c_int),
                        ("status", wintypes.ULONG), ("session", wintypes.DWORD),
                        ("restartable", wintypes.BOOL)]

        rm = ctypes.WinDLL("rstrtmgr")
        session = wintypes.DWORD()
        key = ctypes.create_unicode_buffer(64)
        if rm.RmStartSession(ctypes.byref(session), 0, key):
            return []
        try:
            files = (wintypes.LPCWSTR * 1)(os.path.abspath(path))
            if rm.RmRegisterResources(session, 1, files, 0, None, 0, None):
                return []
            size = 16
            for _attempt in range(2):
                needed, count, reasons = wintypes.UINT(), wintypes.UINT(size), wintypes.DWORD()
                infos = (Info * size)()
                result = rm.RmGetList(session, ctypes.byref(needed), ctypes.byref(count), infos,
                                      ctypes.byref(reasons))
                if result != 234:  # (234: more programs than the list holds)
                    break
                size = needed.value + 4
            if result != 0:
                return []
            names = []
            for info in infos[:min(count.value, size)]:
                name = info.app or f"process {info.process.pid}"
                if info.process.pid != os.getpid() and name not in names:
                    names.append(name)
            return names
        finally:
            rm.RmEndSession(session)
    except Exception:  # noqa: BLE001 - only ever a better message
        return []


def _when_free(path: str, action, *args):
    """``action(*args)`` on the file ``path``, tried again while Windows says it is
    in use, for up to IN_USE_WAIT_S: a file pressed to drag it starts playing in
    Browse's preview, and a thumbnail may be reading it; they let go within moments.
    When another program has it open (seen: a file dropped into Topaz Video AI stays
    open there) waiting is no use: the error is raised after a second, with the
    programs' names in ``holders`` (for ``_reason``). Runs on the file worker's thread."""
    started = time.monotonic()
    while True:
        try:
            return action(*args)
        except OSError as e:
            if getattr(e, "winerror", None) not in (32, 33):
                raise
            e.holders = holders(path)
            waited = time.monotonic() - started
            if waited >= (OTHER_PROGRAM_WAIT_S if e.holders else IN_USE_WAIT_S):
                raise
        time.sleep(0.1)


def inside(path: str, folder: str) -> bool:
    """``path`` is ``folder`` or somewhere in it."""
    return _inside(path, folder)


FOLDER_RETRY_S = 3.0  # a folder rename refused (a file in it still open): tried again


def _transfer_folder(source: str, target: str, copy: bool, progress=None) -> Result:
    """Move (or copy) a folder and everything in it to ``target``. A move within
    a drive is a rename; across drives the folder is copied, then the original
    removed. Never merges into or overwrites a folder that is there."""
    case_only = os.path.normcase(os.path.abspath(source)) == os.path.normcase(os.path.abspath(target))
    if not case_only:  # (a rename that only changes the case of the name is fine)
        if inside(target, source):
            raise OperationError("a folder can't go inside itself")
        if os.path.exists(long_path(target)):
            raise OperationError("a folder with that name is there")
    rename = not copy and _same_drive(source, target)
    try:
        os.makedirs(long_path(os.path.dirname(target)), exist_ok=True)
        if rename:
            # Refused while a file in it is open (5 or 32): a thumbnail being
            # read, a player letting go; tried again for a moment.
            started = time.monotonic()
            while True:
                try:
                    os.replace(long_path(source), long_path(target))
                    break
                except OSError as e:
                    if (getattr(e, "winerror", None) not in (5, 32, 33)
                            or time.monotonic() - started >= FOLDER_RETRY_S):
                        raise
                time.sleep(0.15)
        else:
            try:
                shutil.copytree(long_path(source), long_path(target))
            except BaseException as e:
                shutil.rmtree(long_path(target), ignore_errors=True)  # no half copy left
                if isinstance(e, shutil.Error):
                    raise OperationError(f"{len(e.args[0])} of its files couldn't be copied") \
                        from None
                raise
            if not copy:
                errors = []
                shutil.rmtree(long_path(source), onexc=lambda _f, _p, e: errors.append(e))
                if errors:
                    first = errors[0]
                    why = _reason(first) if isinstance(first, OSError) else str(first)
                    raise OperationError(f"copied, but some of the original couldn't be "
                                         f"removed ({why}); both are there now")
    except OperationError:
        log.warning("%s failed: %s -> %s", "folder copy" if copy else "folder move",
                    source, target)
        raise
    except OSError as e:
        log.warning("%s failed: %s -> %s (%s)", "folder copy" if copy else "folder move",
                    source, target, e)
        raise OperationError(_reason(e)) from None
    if progress:
        progress(1, 1)
    log.info("%s: %s -> %s", "copied folder" if copy else "moved folder", source, target)
    return Result(source, target, copied=not rename)


def transfer(source: str, target: str, copy: bool, progress=None, verify_bytes=None,
             fail_after: int | None = None) -> Result:
    """Move (or copy) one file, or a folder with everything in it, to ``target``
    (a full path from ``target_for``).

    Raises OperationError with a readable reason; the source is untouched then.
    """
    source = os.path.abspath(source)
    target = os.path.abspath(target)
    if os.path.isdir(long_path(source)):
        return _transfer_folder(source, target, copy, progress)
    if not os.path.isfile(long_path(source)):
        raise OperationError("the file is gone")
    folder = os.path.dirname(target)
    try:
        os.makedirs(long_path(folder), exist_ok=True)
    except OSError as e:
        raise OperationError(f"can't use the folder ({_reason(e)})") from None
    rename = not copy and _same_drive(source, target)
    try:
        if copy:
            _copy_verified(source, target, progress, verify_bytes, fail_after)
        elif rename:
            # A rename: instant, and Windows refuses it while another program has
            # the file open (the tile closed its own handle first).
            _when_free(source, os.replace, long_path(source), long_path(target))
            if progress:
                progress(1, 1)
        else:
            _copy_verified(source, target, progress, verify_bytes, fail_after)
            try:
                _when_free(source, os.remove, long_path(source))
            except OSError as e:
                # The original can't go (in use): take the copy back, change nothing.
                try:
                    os.remove(long_path(target))
                except OSError:
                    pass
                raise OperationError(f"the original couldn't be removed ({_reason(e)})") from None
    except OperationError:
        log.warning("%s failed: %s -> %s", "copy" if copy else "move", source, target)
        raise
    except OSError as e:
        log.warning("%s failed: %s -> %s (%s)", "copy" if copy else "move", source, target, e)
        raise OperationError(_reason(e)) from None
    log.info("%s: %s -> %s", "copied" if copy else "moved", source, target)
    return Result(source, target, copied=not rename)


def _reason(e: OSError) -> str:
    win = getattr(e, "winerror", None)
    if win in (32, 33):
        names = getattr(e, "holders", None)
        if names:
            return f"it's open in {' and '.join(names)} (close it there first)"
        return "the file is in use by another program"
    if win == 5 or e.errno == 13:
        return "no permission (read-only or protected)"
    if win in (39, 112) or e.errno == 28:
        return "the disk is full"
    if win in (2, 3) or e.errno == 2:
        return "the file or folder is gone"
    if win in (21, 53, 64, 67, 1222):
        return "the drive or network location is offline"
    return e.strerror or str(e)


def send(source: str, folder: str, copy: bool, policy: str = KEEP_BOTH,
         with_sidecars=False, progress=None, verify_bytes=None) -> Result | None:
    """Move or copy ``source`` into ``folder``; None when skipped (SKIP policy and
    a file of that name is there). Replace never overwrites in place: the file
    being replaced goes to the Recycle Bin first, so it can be got back."""
    problem = check_destination(folder, create_missing=True)
    if problem:
        raise OperationError(problem)
    if same_folder(source, folder):
        raise OperationError("it is already in that folder")
    is_folder = os.path.isdir(long_path(source))
    if is_folder:
        if inside(folder, source):
            raise OperationError("a folder can't go inside itself")
        policy = KEEP_BOTH  # never replaces or merges into a folder that is there
        with_sidecars = False
    target = target_for(source, folder, policy)
    if target is None:
        log.info("skipped (name taken): %s -> %s", source, folder)
        return None
    if os.path.exists(long_path(target)):  # REPLACE
        from . import trash
        reason = trash.recycle(target)
        if reason:
            raise OperationError(f"the file it would replace can't go to the Recycle Bin "
                                 f"({reason})")
    result = transfer(source, target, copy, progress, verify_bytes)
    if with_sidecars:
        for side in sidecars(source):
            side_target = target_for(side, folder, KEEP_BOTH)
            # Keep the sidecar's name matched to the video's new name.
            new_stem = os.path.splitext(os.path.basename(result.target))[0]
            old_stem = os.path.splitext(os.path.basename(source))[0]
            wanted = os.path.join(folder, new_stem + os.path.basename(side)[len(old_stem):])
            if not os.path.exists(long_path(wanted)):
                side_target = wanted
            try:
                transfer(side, side_target, copy)
                result.sidecars.append([side, side_target])
            except OperationError as e:
                log.warning("sidecar not %s: %s (%s)", "copied" if copy else "moved", side, e)
    return result


_BAD_CHARS = set('<>:"/\\|?*')
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
             *(f"LPT{i}" for i in range(1, 10))}


def valid_name(name: str) -> str:
    """``name`` tidied (Windows drops trailing dots and spaces itself), if it can
    be a file name; else OperationError with the reason."""
    name = name.strip().rstrip(". ")
    if not name:
        raise OperationError("the name is empty")
    if any(c in _BAD_CHARS or ord(c) < 32 for c in name):
        raise OperationError('a name can\'t hold any of < > : " / \\ | ? *')
    if os.path.splitext(name)[0].split(".")[0].upper() in _RESERVED:
        raise OperationError("Windows keeps that name for itself")
    return name


def rename_target(source: str, name: str) -> str:
    """The full path ``source`` gets when renamed to ``name`` (in its folder).
    The extension stays: typed without it (or with another one), the file's own
    is added. Raises OperationError with a readable reason when the name can't be
    used. A change of case only is allowed."""
    name = valid_name(name)
    ext = os.path.splitext(source)[1]
    if os.path.splitext(name)[1].lower() != ext.lower():
        name += ext
    if os.path.splitext(name)[0].split(".")[0].upper() in _RESERVED:
        raise OperationError("Windows keeps that name for itself")
    target = os.path.join(os.path.dirname(os.path.abspath(source)), name)
    if (os.path.normcase(target) != os.path.normcase(os.path.abspath(source))
            and os.path.exists(long_path(target))):
        raise OperationError("a file with that name is already there")
    return target


def rename_folder_target(source: str, name: str) -> str:
    """The full path folder ``source`` gets when renamed to ``name`` (in the
    folder it is in). Raises OperationError with a readable reason."""
    name = valid_name(name)
    if name.split(".")[0].upper() in _RESERVED:
        raise OperationError("Windows keeps that name for itself")
    src = os.path.abspath(source).rstrip("\\/")
    if os.path.splitdrive(src)[1] in ("", "\\", "/"):
        raise OperationError("a drive can't be renamed here")
    target = os.path.join(os.path.dirname(src), name)
    if os.path.normcase(target) != os.path.normcase(src) and os.path.exists(long_path(target)):
        raise OperationError("something with that name is already there")
    return target


def rename_folder(source: str, target: str, progress=None) -> Result:
    """Rename a folder (from ``rename_folder_target``); everything in it goes along."""
    return _transfer_folder(source, target, copy=False, progress=progress)


def rename(source: str, target: str, progress=None) -> Result:
    """Rename ``source`` to ``target`` (from ``rename_target``), with its
    subtitle and info files (``sidecars``) renamed to match. Never overwrites."""
    if (os.path.normcase(os.path.abspath(target)) != os.path.normcase(os.path.abspath(source))
            and os.path.exists(long_path(target))):
        raise OperationError("a file with that name is already there")
    sides = sidecars(source)
    result = transfer(source, target, copy=False, progress=progress)
    old_stem = os.path.splitext(os.path.basename(source))[0]
    new_stem = os.path.splitext(os.path.basename(target))[0]
    folder = os.path.dirname(os.path.abspath(target))
    for side in sides:
        wanted = os.path.join(folder, new_stem + os.path.basename(side)[len(old_stem):])
        if os.path.normcase(wanted) == os.path.normcase(side) or os.path.exists(long_path(wanted)):
            continue
        try:
            transfer(side, wanted, copy=False)
            result.sidecars.append([side, wanted])
        except OperationError as e:
            log.warning("sidecar not renamed: %s (%s)", side, e)
    return result


def undo(source: str, target: str, copy: bool, sidecar_pairs=()) -> None:
    """Take back one move (the file goes back where it was) or copy (the copy goes
    to the Recycle Bin). Raises OperationError and changes nothing if it can't."""
    if not os.path.exists(long_path(target)):
        raise OperationError("it is no longer where it was moved to")
    if copy:
        from . import trash
        reason = trash.recycle(target)
        if reason:
            raise OperationError(reason)
        for _, side_target in sidecar_pairs:
            if os.path.isfile(long_path(side_target)):
                trash.recycle(side_target)
        return
    if os.path.exists(long_path(source)):
        raise OperationError("a file with that name is back in the original folder")
    transfer(target, source, copy=False)
    for side_source, side_target in sidecar_pairs:
        if os.path.isfile(long_path(side_target)) and not os.path.exists(long_path(side_source)):
            try:
                transfer(side_target, side_source, copy=False)
            except OperationError as e:
                log.warning("sidecar not moved back: %s (%s)", side_target, e)


def redo(source: str, target: str, copy: bool, sidecar_pairs=(), progress=None) -> Result:
    """Do an undone move or copy again, to the same place. Never overwrites."""
    if os.path.exists(long_path(target)):
        raise OperationError("a file with that name is there now")
    result = transfer(source, target, copy, progress)
    for side_source, side_target in sidecar_pairs:
        if os.path.isfile(long_path(side_source)) and not os.path.exists(long_path(side_target)):
            try:
                transfer(side_source, side_target, copy)
                result.sidecars.append([side_source, side_target])
            except OperationError as e:
                log.warning("sidecar not moved again: %s (%s)", side_source, e)
    return result
