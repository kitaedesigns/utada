"""Open a file in LosslessCut (an outside editor for lossless trims), if installed.

Only starts the program on this PC with the file as its argument; nothing goes
over the network.
"""

from __future__ import annotations

import os
import shutil
import subprocess

EXE = "LosslessCut.exe"


def candidates() -> list[str]:
    """Where installers and the Microsoft Store put it."""
    env = os.environ.get
    places = [
        os.path.join(env("LOCALAPPDATA", ""), "Programs", "LosslessCut", EXE),
        os.path.join(env("ProgramFiles", ""), "LosslessCut", EXE),
        os.path.join(env("ProgramFiles(x86)", ""), "LosslessCut", EXE),
        os.path.join(env("LOCALAPPDATA", ""), "Microsoft", "WindowsApps", EXE),
        os.path.join(os.path.expanduser("~"), "scoop", "apps", "losslesscut", "current", EXE),
    ]
    found = shutil.which("LosslessCut")
    if found:
        places.insert(0, found)
    return places


def find(saved: str = "") -> str:
    """The program to run: the one chosen before, else the first one found; "" if none."""
    for path in ([saved] if saved else []) + candidates():
        if path and os.path.isfile(path):
            return path
    return ""


def launch(exe: str, path: str) -> None:
    """Start LosslessCut on ``path``, detached from this app (it outlives us)."""
    flags = 0
    if os.name == "nt":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([exe, path], close_fds=True, creationflags=flags,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)
