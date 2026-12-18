"""One app per data folder: an operating-system file lock on <data>/app.lock.

The tray takes this lock first, before it touches the database or its private window channel. The lock belongs to
the process: when the app exits, crashes or is force-closed, the operating system releases it, so it can never be
left behind. That makes it the reliable answer to "has the old instance really exited?" that a restart, a backup
restore and a data-folder move wait for (the window channel closes a moment before the process ends).

Only the standard library here: a restart uses it before lock_and_land.config fixes the data folder (desktop/move.py).
"""
from __future__ import annotations

import sys
from pathlib import Path

NAME = "app.lock"  # data-folder moves skip *.lock files (desktop/move.py)


def lock_file(data_dir: Path) -> Path:
    return Path(data_dir) / NAME


class Lock:
    """A held lock. release() is safe to call more than once."""

    def __init__(self, fh=None):
        self._fh = fh

    def release(self) -> None:
        fh, self._fh = self._fh, None
        if fh is None:
            return
        try:
            if sys.platform == "win32":
                import msvcrt
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            fh.close()


def acquire(data_dir: Path) -> Lock | None:
    """Take the lock without waiting. None: another running app holds it.
    A data folder that doesn't exist yet can't be in use: that counts as free (nothing is created)."""
    p = lock_file(data_dir)
    if not p.parent.is_dir():
        return Lock()
    try:
        fh = open(p, "a+b")
    except OSError:
        return None
    try:
        if sys.platform == "win32":
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)  # byte 0, may lie past the end of the empty file
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return None
    return Lock(fh)  # Python files are not inherited: a restart or the update installer never holds it
