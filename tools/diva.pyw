"""Start Diva Video Player from source without a console window.

Used by the desktop shortcut that tools/make_shortcut.ps1 makes. Puts the
libmpv in vendor/mpv on PATH (as tools/dev.ps1 run does) and starts the app.
"""

import os
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
mpv_dir = root / "vendor" / "mpv"
os.environ["PATH"] = str(mpv_dir) + os.pathsep + os.environ.get("PATH", "")
if hasattr(os, "add_dll_directory") and mpv_dir.is_dir():
    os.add_dll_directory(str(mpv_dir))
sys.path.insert(0, str(root))
# pythonw has no console: give print() and logging somewhere harmless to write.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w")

from mosaicplayer.__main__ import main  # noqa: E402

sys.exit(main())
