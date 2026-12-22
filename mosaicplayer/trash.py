"""Deleting files from disk, safely (plan 2.10 B; off unless turned on in Settings).

Files only ever go to the Recycle Bin, through the Windows shell
(``SHFileOperationW`` with ``FOF_ALLOWUNDO``), never a permanent delete. If the
shell can't recycle a file (a network drive without a Recycle Bin, a locked
file), nothing is deleted and the reason is returned. Every deletion is logged.
"""

from __future__ import annotations

import logging
import os
import struct
import sys
import time
from dataclasses import dataclass

from .playlist import is_media

log = logging.getLogger(__name__)

BATCH_CONFIRM = 25  # more files than this in one go: a second, stronger question


@dataclass
class Refusal:
    path: str
    reason: str


def _system_folders() -> list[str]:
    if sys.platform != "win32":
        return ["/bin", "/boot", "/etc", "/lib", "/proc", "/sbin", "/sys", "/usr", "/var"]
    env = os.environ
    folders = [env.get("SystemRoot") or env.get("windir") or r"C:\Windows",
               env.get("ProgramFiles") or r"C:\Program Files",
               env.get("ProgramFiles(x86)") or r"C:\Program Files (x86)",
               env.get("ProgramData") or r"C:\ProgramData",
               env.get("ProgramW6432") or r"C:\Program Files"]
    return [f for f in folders if f]


def _inside(path: str, folder: str) -> bool:
    p = os.path.normcase(os.path.abspath(path))
    f = os.path.normcase(os.path.abspath(folder)).rstrip("\\/")
    return p == f or p.startswith(f + os.sep)


def check(path: str, opened: set[str]) -> str | None:
    """Why ``path`` must not be deleted, or None if it may go to the Recycle Bin.

    ``opened``: normcased paths of files the app shows (tiles, Browse's
    preview, the files listed in the library). Anything else is refused.
    """
    key = os.path.normcase(os.path.abspath(path))
    if key not in opened:
        return "not shown in the app (only files on the wall or in the library can be deleted)"
    if not is_media(path):
        return "not a video, GIF or image"
    if any(_inside(path, folder) for folder in _system_folders()):
        return "in a system folder"
    if not os.path.isfile(path):
        return "the file is gone"
    return None


def file_info(path: str) -> str:
    """'name — 12.3 MB' with the full path, for the confirmation."""
    try:
        size = os.path.getsize(path)
    except OSError:
        size = None
    return f"{os.path.basename(path)}  ({_size(size)})\n{os.path.normpath(path)}"


def _size(n: int | None) -> str:
    if n is None:
        return "size unknown"
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


@dataclass
class Recycled:
    """A file this app sent to the Recycle Bin: where it was, and its two files
    in the drive's ``$Recycle.Bin`` (``$R…`` the file itself, ``$I…`` the note
    of where it came from), so it can be put back (Ctrl+Z)."""
    path: str
    item: str
    info: str


def recycle_kept(path: str) -> tuple[Recycled | None, str | None]:
    """``recycle``, and then find the file in the Recycle Bin: (it, None) if it
    went there, (None, None) if it went but can't be found (no undo for it),
    (None, reason) if it wasn't deleted."""
    since = time.time() - 5
    reason = recycle(path)
    if reason is not None:
        return None, reason
    kept = find_recycled(path, since)
    if kept is None:
        log.warning("deleted, but not found in the Recycle Bin: %s", os.path.abspath(path))
    return kept, None


def find_recycled(path: str, since: float = 0.0) -> Recycled | None:
    """The newest Recycle Bin entry for ``path`` deleted after ``since`` (a
    ``time.time()``), or None. Reads the ``$I`` notes the shell writes: version
    1 (Vista, 7: a fixed 260-character path) and 2 (Windows 10 and later)."""
    if sys.platform != "win32":
        return None
    full = os.path.abspath(path)
    key = os.path.normcase(full)
    drive = os.path.splitdrive(full)[0]
    if not drive or drive.startswith("\\\\"):
        return None
    best, best_time = None, None
    try:
        owners = list(os.scandir(drive + "\\$Recycle.Bin"))
    except OSError:
        return None
    for owner in owners:  # one folder per user; other users' can't be read
        try:
            names = [e.name for e in os.scandir(owner.path) if e.name.startswith("$I")]
        except OSError:
            continue
        for name in names:
            info = os.path.join(owner.path, name)
            note = _read_note(info)
            if note is None:
                continue
            original, deleted = note
            if os.path.normcase(os.path.abspath(original)) != key or deleted < since:
                continue
            item = os.path.join(owner.path, "$R" + name[2:])
            if os.path.exists(item) and (best_time is None or deleted > best_time):
                best, best_time = Recycled(full, item, info), deleted
    return best


def _read_note(info: str) -> tuple[str, float] | None:
    """(the original path, when it was deleted as a time.time()) from a ``$I`` file."""
    try:
        with open(info, "rb") as f:
            data = f.read(4096)
    except OSError:
        return None
    if len(data) < 24:
        return None
    version, _size, filetime = struct.unpack_from("<qqq", data)
    if version == 1:
        raw = data[24:24 + 520]
    elif version == 2 and len(data) >= 28:
        chars = struct.unpack_from("<I", data, 24)[0]
        raw = data[28:28 + 2 * chars]
    else:
        return None
    original = raw.decode("utf-16-le", "replace").split("\0", 1)[0]
    if not original:
        return None
    return original, filetime / 10_000_000 - 11_644_473_600  # FILETIME → Unix time


def restore(kept: Recycled) -> str | None:
    """Put a recycled file back where it was (what Explorer's Restore does: the
    ``$R`` file is renamed back, on the same drive, and its ``$I`` note goes).
    Returns None on success, else why not; changes nothing then."""
    from .fileops import long_path
    if os.path.exists(long_path(kept.path)):
        return "a file with that name is there now"
    if not os.path.exists(kept.item):
        return "it is no longer in the Recycle Bin"
    try:
        os.makedirs(long_path(os.path.dirname(kept.path)), exist_ok=True)
        os.rename(kept.item, long_path(kept.path))
    except OSError as e:
        return e.strerror or str(e)
    try:
        os.remove(kept.info)
    except OSError:
        log.warning("restored, but its Recycle Bin note stays: %s", kept.info)
    if sys.platform == "win32":
        import ctypes
        SHCNE_CREATE, SHCNE_DELETE, SHCNF_PATHW = 0x2, 0x4, 0x5
        notify = ctypes.windll.shell32.SHChangeNotify
        notify(SHCNE_DELETE, SHCNF_PATHW, ctypes.c_wchar_p(kept.item), None)
        notify(SHCNE_CREATE, SHCNF_PATHW, ctypes.c_wchar_p(kept.path), None)
    log.info("put back from the Recycle Bin: %s", kept.path)
    return None


def recycle(path: str) -> str | None:
    """Send one file (or a folder) to the Recycle Bin; returns None on success, else
    the reason."""
    if sys.platform != "win32":
        return "deleting to the Recycle Bin is only built for Windows"
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT),
                    ("pFrom", wintypes.LPCWSTR), ("pTo", wintypes.LPCWSTR),
                    ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p),
                    ("lpszProgressTitle", wintypes.LPCWSTR)]

    FO_DELETE = 3
    FOF_SILENT, FOF_NOCONFIRMATION, FOF_ALLOWUNDO = 0x0004, 0x0010, 0x0040
    FOF_NOERRORUI = 0x0400
    # A file too big for the Recycle Bin (or a bin turned off) would otherwise be
    # deleted for good without a word: Windows asks first instead.
    FOF_WANTNUKEWARNING = 0x4000
    full = os.path.abspath(path)
    folder = os.path.isdir(full)  # (a folder copy undone goes to the bin as a whole)
    if not folder and not os.path.isfile(full):
        return "the file is gone"
    if not folder and _is_locked(full):
        return "the file is in use by another program"
    op = SHFILEOPSTRUCTW()
    op.wFunc = FO_DELETE
    op.pFrom = full + "\0"  # the list ends with a second NUL
    op.fFlags = (FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
                 | FOF_WANTNUKEWARNING)
    # Where there is no Recycle Bin the shell would delete for good, and with
    # FOF_NOCONFIRMATION silently: refuse those drives instead.
    if not _has_recycle_bin(full):
        return "this drive has no Recycle Bin (a network or removable drive)"
    result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if result != 0 or op.fAnyOperationsAborted:
        return f"Windows refused (code 0x{result:x})"
    if os.path.exists(full):
        return "the file is still there"
    log.info("sent to the Recycle Bin: %s", full)
    return None


def _is_locked(path: str) -> bool:
    """Open for delete access with no sharing: fails while another program has it open."""
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                     ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
                                     wintypes.HANDLE]
    DELETE, OPEN_EXISTING = 0x00010000, 3
    handle = kernel32.CreateFileW(path, DELETE, 0, None, OPEN_EXISTING, 0, None)
    if handle == wintypes.HANDLE(-1).value or handle is None:
        return True
    kernel32.CloseHandle(handle)
    return False


def _has_recycle_bin(path: str) -> bool:
    """Fixed local drives have one; network shares and removable drives don't."""
    import ctypes
    drive = os.path.splitdrive(os.path.abspath(path))[0]
    if not drive or drive.startswith("\\\\"):
        return False
    DRIVE_FIXED = 3
    return ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") == DRIVE_FIXED
