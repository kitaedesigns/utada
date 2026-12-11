"""The settings file (plan 2.8): one JSON file, %APPDATA%\\Diva Video Player\\settings.json.

It holds named sections ("settings", "window", "session"), each a JSON object,
plus ``schema_version``. Readers take what they know from a section and ignore
the rest, so a newer or older file still opens. A file that can't be read as
JSON is kept as ``settings.corrupt-<time>.json`` and the app starts with
defaults; ``take_problem()`` returns the notice to show for it once.

``DIVA_CONFIG_DIR`` puts the file elsewhere (the tests use a temporary folder).
"""

from __future__ import annotations

import json
import logging
import os
import sys
import tempfile
import time
from pathlib import Path

from . import APP_NAME

log = logging.getLogger(__name__)

SCHEMA_VERSION = 1
FILE_NAME = "settings.json"

_problem: str | None = None  # a notice for the window about a damaged file


def config_dir() -> Path:
    override = os.environ.get("DIVA_CONFIG_DIR")
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / APP_NAME
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "diva-video-player"


def settings_path() -> Path:
    return config_dir() / FILE_NAME


def exists() -> bool:
    return settings_path().is_file()


def read_all() -> dict:
    """Every section; {} when there is no file or it was damaged (then backed up)."""
    global _problem
    path = settings_path()
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return {}
    except OSError as e:
        log.warning("could not read %s: %s", path, e)
        return {}
    try:
        data = json.loads(text)
        if not isinstance(data, dict):
            raise ValueError("not a JSON object")
    except ValueError as e:
        backup = path.with_name(f"settings.corrupt-{time.strftime('%Y%m%d-%H%M%S')}.json")
        try:
            os.replace(path, backup)
        except OSError:
            backup = None
        log.warning("damaged settings file %s (%s); backed up as %s", path, e, backup)
        _problem = ("The settings file was damaged, so the app started with default "
                    "settings." + (f"\nA copy was kept as {backup.name}." if backup else ""))
        return {}
    return data


def section(name: str) -> dict:
    value = read_all().get(name)
    return value if isinstance(value, dict) else {}


def write_section(name: str, values: dict) -> None:
    """Replace one section, keeping the others (and anything unknown) as they are."""
    data = read_all()
    data[name] = values
    data["schema_version"] = SCHEMA_VERSION
    _write(data)


def update_section(name: str, **values) -> None:
    """Change some keys of one section."""
    data = read_all()
    current = data.get(name)
    current = dict(current) if isinstance(current, dict) else {}
    current.update(values)
    data[name] = current
    data["schema_version"] = SCHEMA_VERSION
    _write(data)


def _write(data: dict) -> None:
    """Write a temporary file and swap it in: a crash never leaves half a file."""
    path = settings_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".settings.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
                f.write("\n")
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
    except OSError as e:
        log.warning("could not save %s: %s", path, e)


def take_problem() -> str | None:
    """The notice about a damaged settings file, once."""
    global _problem
    problem, _problem = _problem, None
    return problem
