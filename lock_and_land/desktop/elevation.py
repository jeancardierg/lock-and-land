"""Never run the app as administrator (QA T1).

Started from an admin PowerShell (or by an installer that was elevated), LockAndLand.exe inherits admin rights: the
web view then runs elevated for no reason, and Windows stops normal apps (screen readers, drag and drop from
Explorer, automation) from seeing or driving the window. At start the tray hands itself over to Explorer, which
starts programs as the signed-in user without admin rights, and exits. A marker file stops a loop on a PC where
even Explorer runs elevated (UAC turned off): then it carries on as it is."""
from __future__ import annotations

import logging
import os
import sys
import tempfile
import time
from pathlib import Path

log = logging.getLogger(__name__)
MARKER = Path(tempfile.gettempdir()) / "lock-and-land-unelevate.stamp"
LOOP_GUARD = 60  # seconds: a second elevated start this soon after a hand-over means Explorer is elevated too


def is_admin() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _recent(marker: Path) -> bool:
    try:
        return time.time() - marker.stat().st_mtime < LOOP_GUARD
    except OSError:
        return False


def relaunch_unelevated(exe: str, marker: Path = MARKER, admin=is_admin, spawn=None) -> bool:
    """True when the app handed itself to Explorer (the caller then exits). False: carry on in this process."""
    if os.environ.get("LOCK_AND_LAND_ALLOW_ADMIN") == "1" or not admin():
        return False
    if _recent(marker):
        log.warning("running as administrator: Explorer runs elevated too, so carrying on")
        return False
    try:
        marker.write_text(str(time.time()), encoding="utf-8")
    except OSError:
        return False  # no marker means no loop guard: don't risk a loop
    if spawn is None:
        import subprocess

        def spawn(argv):
            windir = os.environ.get("WINDIR", r"C:\Windows")
            subprocess.Popen([os.path.join(windir, "explorer.exe"), *argv], close_fds=True)
    try:
        spawn([exe])
        return True
    except Exception as e:
        log.warning("couldn't restart without admin rights (%s): carrying on", type(e).__name__)
        return False
