"""Check a packaged build the way a fresh PC would run it (plan Phase 4, dev only).

    python tools/check_frozen.py [seconds]

Builds a test copy of the release (same spec, plus tools/frozen_check_hook.py,
which keeps its window on virtual desktop 2 and writes a report), copies it to a
new temporary folder and starts it there with a bare environment: PATH is only
Windows' own folders, no Python variables, and a fresh profile (DIVA_CONFIG_DIR,
DIVA_CACHE_DIR), so nothing of the development setup or your settings is used.
It opens HEVC 4K, HEVC 1080p60, HEVC 10-bit, H.264, VP9, a GIF and a JPEG, then
prints what played, the decoder used and whether any Windows codec DLL loaded.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
MEDIA = ["hevc_4k_30.mp4", "hevc_1080_60.mp4", "hevc_10bit.mp4", "h264_1080_30.mp4",
         "vp9.webm", "anim.gif", "still.jpg"]
# DLLs that would mean Windows' own codecs (Media Foundation, the HEVC Video
# Extensions) were involved.
WINDOWS_CODECS = ("mfplat", "mfcore", "msmpeg2vdec", "hevcdecoder", "mfh265", "msvproc")


def main() -> int:
    seconds = sys.argv[1] if len(sys.argv) > 1 else "12"
    dist = os.path.join(ROOT, "build", "check-dist")
    env = dict(os.environ, DIVA_CHECK_BUILD="1",
               LIBMPV_DLL=os.path.join(ROOT, "vendor", "mpv", "libmpv-2.dll"))
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--distpath", dist,
                    "--workpath", os.path.join(ROOT, "build", "check-work"),
                    os.path.join(ROOT, "packaging", "mosaicplayer.spec")],
                   cwd=ROOT, env=env, check=True, capture_output=True)
    place = tempfile.mkdtemp(prefix="diva-fresh-")
    app = os.path.join(place, "DivaVideoPlayer")
    shutil.copytree(os.path.join(dist, "DivaVideoPlayer"), app)
    windir = os.environ.get("SystemRoot", r"C:\Windows")
    bare = {
        "SystemRoot": windir, "windir": windir, "SystemDrive": os.environ.get("SystemDrive", "C:"),
        "PATH": os.pathsep.join([os.path.join(windir, "System32"), windir,
                                 os.path.join(windir, "System32", "Wbem")]),
        "TEMP": place, "TMP": place,
        "USERPROFILE": os.environ["USERPROFILE"], "APPDATA": os.environ["APPDATA"],
        "LOCALAPPDATA": os.environ["LOCALAPPDATA"],
        "DIVA_CONFIG_DIR": os.path.join(place, "config"),
        "DIVA_CACHE_DIR": os.path.join(place, "cache"),
        "DIVA_FRESH_PROFILE": "1",
        "DIVA_TEST_DESKTOP": os.environ.get("DIVA_TEST_DESKTOP", "2"),
        "DIVA_CHECK_SECONDS": seconds,
        "DIVA_CHECK_REPORT": os.path.join(place, "report.json"),
    }
    files = [os.path.join(ROOT, "testmedia", m) for m in MEDIA]
    run = subprocess.run([os.path.join(app, "DivaVideoPlayer.exe"), *files], env=bare,
                         cwd=place, capture_output=True, text=True, timeout=180)
    print("exit code", run.returncode)
    if run.stderr.strip():
        print(run.stderr.strip()[-2000:])
    err = bare["DIVA_CHECK_REPORT"] + ".err"
    if os.path.exists(err):
        with open(err, encoding="utf-8") as f:
            print(f.read().strip()[-2000:])
    with open(bare["DIVA_CHECK_REPORT"], encoding="utf-8") as f:
        report = json.load(f)
    print(report["diagnostics"])
    for t in report["tiles"]:
        print(f"  {t['name']}: {t['kind']}, frames drawn {t['frames']}, error {t['error']}")
    mods = [m for m in report["modules"]]
    codec = [m for m in mods if any(k in os.path.basename(m).lower() for k in WINDOWS_CODECS)]
    outside = sorted({os.path.dirname(m).lower() for m in mods
                      if not m.lower().startswith(app.lower())
                      and not m.lower().startswith(windir.lower())})
    print("Windows codec DLLs loaded:", codec or "none")
    print("DLL folders outside the app and Windows:", outside or "none")
    shutil.rmtree(place, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
