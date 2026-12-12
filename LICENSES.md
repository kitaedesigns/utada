# Licenses of everything in the Windows download

`DivaVideoPlayer-portable.zip` holds Diva Video Player and the libraries below.
Each keeps its own license. The list comes from the files in the built folder
(`dist/DivaVideoPlayer`, built by `packaging/build_portable.py`); update it when
the build changes.

**Diva Video Player itself is GPL-3.0-or-later** (see `LICENSE`). It is based on
MosaicPlayer by itsui, also GPL-3.0-or-later (see `NOTICE.md`). Because it
links GPL code (MosaicPlayer, libmpv and FFmpeg in their GPL builds), the
combined program is GPL-3.0-or-later. That is fine for internal use; see the
README before distributing it commercially.

| In the download | What it is | License | Source |
|---|---|---|---|
| `DivaVideoPlayer.exe` (its Python code), `_internal/mosaicplayer/` (icons, shaders) | The app | GPL-3.0-or-later | this repository |
| `_internal/libmpv-2.dll` | mpv's player library ([shinchiro build](https://github.com/shinchiro/mpv-winbuild-cmake)) | GPL-2.0-or-later (GPL build) | https://github.com/mpv-player/mpv |
| (inside `libmpv-2.dll`) | FFmpeg `N-127683-gc2bbf2b83`, GPL build | GPL-2.0-or-later | https://ffmpeg.org/download.html |
| (inside `libmpv-2.dll`) | Libraries the shinchiro build links in. Names found in the DLL include libass, FreeType, HarfBuzz, FriBidi, libplacebo, shaderc, SPIRV-Cross, the Vulkan loader, dav1d, libvpx, libaom, SVT-AV1, x264, x265, zimg, Little CMS, libjpeg, libpng, libwebp, libjxl, zlib, zstd, brotli, Opus, Vorbis, Speex, LAME, libopenmpt, libbluray, libdvdnav, libarchive, uchardet, rubberband, Lua, libxml2, OpenSSL/GnuTLS and nv-codec-headers. The build's package list is the exact inventory. | Each its own (GPL, LGPL, BSD, MIT, ISC, zlib, Apache-2.0); the GPL ones make the DLL GPL | https://github.com/shinchiro/mpv-winbuild-cmake/tree/master/packages |
| `_internal/PySide6/Qt6*.dll`, `plugins/` | Qt 6.8 (Core, Gui, Widgets, OpenGL, OpenGLWidgets, Network, Svg; platform, style, image and TLS plugins), dynamically linked | LGPL-3.0 | https://download.qt.io/official_releases/qt/ |
| `_internal/PySide6/`, `_internal/shiboken6/` | PySide6 / Shiboken6 6.8.1 (Qt for Python) | LGPL-3.0 | https://code.qt.io/cgit/pyside/pyside-setup.git/ |
| (inside `DivaVideoPlayer.exe`) | python-mpv | GPL-2.0-or-later or LGPL-2.1-or-later | https://github.com/jaseg/python-mpv |
| `_internal/python312.dll`, `python3.dll`, `*.pyd`, `base_library.zip` | Python 3.12 runtime and standard library (with bzip2, xz/liblzma, expat, libmpdec) | PSF-2.0 (bundled parts: their own permissive licenses) | https://www.python.org/downloads/source/ |
| `_internal/libssl-3*.dll`, `libcrypto-3*.dll` | OpenSSL 3 (used by Python's and Qt's TLS code; the app makes no network connections) | Apache-2.0 | https://www.openssl.org/source/ |
| `_internal/libffi-8.dll` | libffi | MIT | https://github.com/libffi/libffi |
| `_internal/sqlite3.dll` | SQLite (thumbnail cache, library database) | Public domain | https://sqlite.org/download.html |
| `_internal/VCRUNTIME140*.dll`, `MSVCP140*.dll` | Microsoft Visual C++ runtime | Microsoft Visual C++ Redistributable license | https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist |
| `_internal/mosaicplayer/shaders/ravu-lite-ar-r3.hook` | RAVU-lite upscaler (Enhance) | LGPL-3.0-or-later | https://github.com/bjin/mpv-prescalers |
| `_internal/mosaicplayer/shaders/CAS.glsl` | AMD FidelityFX CAS, ported to mpv (Enhance, Sharp) | MIT | https://gist.github.com/agyild/bbb4e58298b2f86aa24da3032a0d2ee6 |

The full texts: GPL-3.0 is in `LICENSE`; the shaders' licenses are in their
file headers and in `mosaicplayer/shaders/README.md`; `THIRD-PARTY-NOTICES.md`
has the short form of this list. Qt and PySide6 are dynamically linked, so you
can replace them with your own builds by swapping the DLLs in `_internal`.

The source code of every component is at the links above; the source of this
app is this repository at the commit the download was built from.
