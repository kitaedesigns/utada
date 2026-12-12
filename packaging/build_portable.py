"""Build the Windows portable zip (plan Phase 4):  python packaging/build_portable.py

1. PyInstaller builds dist/DivaVideoPlayer/ from packaging/mosaicplayer.spec,
   bundling vendor/mpv/libmpv-2.dll (FFmpeg is linked into it).
2. The licenses and a short README.txt go next to the exe.
3. Everything is zipped to dist/DivaVideoPlayer-portable.zip (one top folder).

Needs: the dev venv (requirements.txt plus pyinstaller) and libmpv from
tools/get_libmpv.ps1. Nothing is downloaded here.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import zipfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
NAME = "DivaVideoPlayer"
DIST = os.path.join(ROOT, "dist")
FOLDER = os.path.join(DIST, NAME)
ZIP = os.path.join(DIST, f"{NAME}-portable.zip")
EXTRA = ("LICENSE", "NOTICE.md", "LICENSES.md", "THIRD-PARTY-NOTICES.md")


def main() -> int:
    libmpv = os.environ.get("LIBMPV_DLL") or os.path.join(ROOT, "vendor", "mpv", "libmpv-2.dll")
    if not os.path.isfile(libmpv):
        print("libmpv-2.dll not found: run tools/get_libmpv.ps1 or set LIBMPV_DLL")
        return 1
    env = dict(os.environ, LIBMPV_DLL=libmpv)
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
                    "--distpath", DIST, "--workpath", os.path.join(ROOT, "build", "pyinstaller"),
                    os.path.join(ROOT, "packaging", "mosaicplayer.spec")],
                   cwd=ROOT, env=env, check=True)
    for name in EXTRA:
        shutil.copy2(os.path.join(ROOT, name), os.path.join(FOLDER, name))
    shutil.copy2(os.path.join(ROOT, "packaging", "windows", "README.txt"),
                 os.path.join(FOLDER, "README.txt"))
    if os.path.exists(ZIP):
        os.remove(ZIP)
    with zipfile.ZipFile(ZIP, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for folder, _dirs, files in os.walk(FOLDER):
            for f in files:
                full = os.path.join(folder, f)
                z.write(full, os.path.relpath(full, DIST))
    print(f"{ZIP}: {os.path.getsize(ZIP) / 2**20:.0f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
