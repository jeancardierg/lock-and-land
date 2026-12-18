"""Keep the data folder a folder of its own.

Picking a drive root (F:\\), your home folder or a folder that already holds other files as the data folder used to
mean the app treated all of it as its own: it made the whole thing owner-only (icacls /T on Windows, over every
game and document on the drive) and a later "Move my data there" would copy all of it. Now such a pick gets a
"Lock and Land" subfolder, and nothing app-wide (permissions, copies) ever runs on a folder that isn't dedicated.

Only stdlib here: desktop.move uses it before lock_and_land.config fixes HOME for the process.
"""
from __future__ import annotations

import os
from pathlib import Path

SUBFOLDER = "Lock and Land"
# What the app itself keeps at the top of its data folder (config.yaml and its dated backups, cv/, facts/, data/,
# cache/). Used when old data has to be lifted out of a folder that isn't dedicated.
APP_ENTRIES = ("config.yaml", "cv", "facts", "data", "cache")


# Not the app's, but harmless next to it: Windows/macOS folder files, hidden files, old secret files (moved to the
# keychain long ago). They neither make a folder "shared" nor get copied.
_TOLERATED = {"desktop.ini", "thumbs.db", "token.json", "credentials.json"}


def is_app_entry(name: str) -> bool:
    return name in APP_ENTRIES or name.startswith("config.yaml.")


def _tolerated(name: str) -> bool:
    return name.startswith(".") or name.lower() in _TOLERATED


def _norm(p: Path) -> str:
    return os.path.normcase(os.path.normpath(str(p)))


def is_root(p: Path) -> bool:
    """A drive or filesystem root: C:\\, F:\\, /, or a bare drive like F:."""
    p = Path(p)
    return _norm(p) == _norm(Path(p.anchor)) if p.anchor else False


def has_app_data(p: Path) -> bool:
    p = Path(p)
    from .legacy import db_file
    return (p / "config.yaml").is_file() or db_file(p / "data").is_file()


def is_dedicated(p: str | Path) -> bool:
    """True when the folder can belong to Lock & Land as a whole: not a drive root, not your home folder, and
    missing, empty, or holding only what the app makes (config.yaml, cv, facts, data, cache)."""
    p = Path(p).expanduser()
    try:
        p = p.resolve()
    except OSError:
        pass
    if is_root(p):
        return False
    try:
        if _norm(p) == _norm(Path.home().resolve()):
            return False
    except (OSError, RuntimeError):
        pass
    if not p.exists():
        return True
    if not p.is_dir():
        return False
    try:  # empty, or only what the app itself makes: anything else (games, documents) means it isn't the app's
        return all(is_app_entry(e.name) or _tolerated(e.name) for e in p.iterdir())
    except OSError:
        return False


def own_folder(p: str | Path) -> Path:
    """The folder to use when someone picks `p`: `p` itself if it can be dedicated, else `p`\\Lock and Land."""
    p = Path(p).expanduser()
    return p if is_dedicated(p) else p / SUBFOLDER
