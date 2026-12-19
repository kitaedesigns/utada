"""Saved walls (the library's "Saved walls" section): the wall as it is, its
files, each tile's settings (volume, size, zoom, position) and the layout
settings with the arrangement's seed, kept by name. Each is a GridPlayer
playlist (.gpls) in the settings folder's "walls" folder, named after the wall,
so opening one lays the wall out the same way again, and the files open in
GridPlayer too. No Qt here."""

from __future__ import annotations

import os
from pathlib import Path

from . import fileops, settings_file
from .playlist import natural_key

EXTENSION = ".gpls"
MAX_NAME = 120


def folder() -> Path:
    return settings_file.config_dir() / "walls"


def list_walls() -> list[tuple[str, str]]:
    """(name, path) of every saved wall, in natural name order."""
    try:
        names = [n for n in os.listdir(folder()) if n.lower().endswith(EXTENSION)
                 and not n.startswith(".")]
    except OSError:
        return []
    out = [(n[:-len(EXTENSION)], str(folder() / n)) for n in names]
    return sorted(out, key=lambda t: natural_key(t[0]))


def path_for(name: str) -> str:
    """The file a wall called ``name`` is kept in. Raises fileops.OperationError
    (with the reason) for a name that can't be a file name."""
    name = fileops.valid_name(name)
    if len(name) > MAX_NAME:
        raise fileops.OperationError(f"the name is longer than {MAX_NAME} characters")
    return str(folder() / (name + EXTENSION))


def name_of(path: str) -> str:
    base = os.path.basename(path)
    return base[:-len(EXTENSION)] if base.lower().endswith(EXTENSION) else base


def rename(path: str, name: str) -> str:
    """Rename a saved wall; returns its new path. A change of case only is fine."""
    target = path_for(name)
    if (os.path.normcase(target) != os.path.normcase(path)) and os.path.exists(target):
        raise fileops.OperationError("a wall with that name is already saved")
    os.replace(path, target)
    return target
