"""Owner-only access to the data folder (CV, facts, letters, config and the encrypted databases).

- Linux and macOS: the folder is set to mode 700 (only your user) whenever it is group- or world-readable. A
  default umask of 022 would otherwise let other accounts on the same computer read your CV and letters.
- Windows: a folder inside your user profile (the default, %LOCALAPPDATA%\\lock-and-land) is already private. A folder
  you picked elsewhere (for example D:\\lock-and-land) inherits the drive's permissions, which on a second drive let
  every signed-in user read it, so it gets an owner-only list: you and SYSTEM, inheritance from the drive removed.
  Done once per folder (data/.private-acl remembers it); `icacls` ships with Windows and needs no admin rights.

Never raises: a folder the app can't change (a network share, a FAT USB stick) just stays as it is, with a log line.
"""
from __future__ import annotations

import logging
import os
import stat
import subprocess
import sys
from pathlib import Path

log = logging.getLogger(__name__)
MARK = ".private-acl"


def _inside_profile(path: Path) -> bool:
    prof = os.environ.get("USERPROFILE")
    if not prof:
        return False
    try:
        return Path(os.path.normcase(str(path.resolve()))).is_relative_to(os.path.normcase(str(Path(prof).resolve())))
    except (OSError, ValueError):
        return False


def _user_sid() -> str:
    out = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, text=True, timeout=20,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip()
    sid = out.rsplit(",", 1)[-1].strip().strip('"')
    if not sid.startswith("S-1-"):
        raise RuntimeError(f"no user SID from whoami: {out!r}")
    return sid


def windows_command(path: Path, sid: str) -> list[str]:
    """icacls: drop inherited entries and grant full control to you and SYSTEM only, for the folder and all in it."""
    return ["icacls", str(path), "/inheritance:r", "/grant:r", f"*{sid}:(OI)(CI)F", "*S-1-5-18:(OI)(CI)F", "/T",
            "/C", "/Q"]


def restrict(path: Path) -> str:
    """Make `path` readable by its owner only. Returns "ok" (already private), "changed", or "skipped: <why>"."""
    path = Path(path)
    try:
        if not path.is_dir():
            return "skipped: not a folder"
        from .home_folder import is_dedicated
        if not is_dedicated(path):  # a drive root, your home or a folder with other files: never change all of it
            log.warning("security: %s is not a folder of its own (drive root, home folder or other files in it): "
                        "its permissions were left alone. Move the data to a folder of its own.", path)
            return "skipped: not a folder of its own"
        if sys.platform == "win32":
            return _restrict_windows(path)
        mode = stat.S_IMODE(path.stat().st_mode)
        if mode & 0o077 == 0:
            return "ok"
        os.chmod(path, 0o700)
        log.info("security: data folder made private (mode %o -> 700)", mode)
        return "changed"
    except Exception as e:  # a share or a stick that can't hold permissions: leave it, say so
        log.warning("could not make the data folder private: %s", e)
        return f"skipped: {e}"


def _restrict_windows(path: Path) -> str:
    if _inside_profile(path):
        return "ok"
    mark = path / "data" / MARK
    if mark.is_file() and mark.read_text(encoding="utf-8").strip() == str(path.resolve()):
        return "ok"
    r = subprocess.run(windows_command(path, _user_sid()), capture_output=True, text=True, timeout=120,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode:
        raise RuntimeError((r.stderr or r.stdout).strip() or f"icacls exited with {r.returncode}")
    mark.parent.mkdir(parents=True, exist_ok=True)
    mark.write_text(str(path.resolve()), encoding="utf-8")
    log.info("security: data folder outside the user profile made private (you and SYSTEM only)")
    return "changed"
