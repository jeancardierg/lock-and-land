"""Linux AppImage: starting the app again, and starting other programs, from inside the AppImage.

The AppImage runs the app from a temporary mount (/tmp/.mount_*) that disappears when the app quits. So anything that
must outlive this process (a restart, start at login, the updater's swap script) starts the AppImage file itself
($APPIMAGE), never sys.executable. And programs from the system (xdg-open, notify-send, the new version after an
update) must not inherit the bundle's library path or PyInstaller's bookkeeping variables.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

LINUX = sys.platform.startswith("linux")
# Set by the AppImage runtime (APPIMAGE, APPDIR, ARGV0, OWD) and by PyInstaller's bootloader (_PYI_*): they describe
# this copy of the app and would mislead another one
_INHERITED = ("APPIMAGE", "APPDIR", "ARGV0", "OWD")


def _appimage_path() -> str:
    if not LINUX:
        return ""
    return os.environ.get("LOCK_AND_LAND_APPIMAGE") or (os.environ.get("APPIMAGE") if getattr(sys, "frozen", False) else "")


def appimage() -> Path | None:
    """The AppImage file this app runs from (LOCK_AND_LAND_APPIMAGE overrides, for tests), or None."""
    p = _appimage_path()
    return Path(p) if p else None


def launcher() -> list[str]:
    """The command that starts this app from outside this process."""
    a = _appimage_path()
    if a:
        return [a]
    if getattr(sys, "frozen", False):
        return [sys.executable]
    return [sys.executable, "-m", "lock_and_land.desktop"]


def restore_library_path() -> None:
    """Call first thing in the frozen app on Linux. PyInstaller points LD_LIBRARY_PATH at the bundle; the dynamic
    loader already read it for this process, so only the programs we start would see it, and a system program
    (a browser from xdg-open, a file manager) must load the system's libraries, not ours."""
    if not (LINUX and getattr(sys, "frozen", False)):
        return
    orig = os.environ.pop("LD_LIBRARY_PATH_ORIG", None)
    if orig:
        os.environ["LD_LIBRARY_PATH"] = orig
    else:
        os.environ.pop("LD_LIBRARY_PATH", None)


def clean_env() -> dict | None:
    """Environment for starting another copy of the app (the AppImage after an update, a restart): without the
    AppImage's and PyInstaller's variables for this copy. None (inherit) outside Linux."""
    if not LINUX:
        return None
    env = {k: v for k, v in os.environ.items() if k not in _INHERITED and not k.startswith("_PYI_")}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


def desktop_exec(argv: list[str]) -> str:
    """argv as an Exec= line of a .desktop file. Freedesktop quoting: an argument with special characters goes in
    double quotes with \\ before " ` $ \\, % is written %%, and then every \\ is doubled (the value's own escaping)."""
    def q(a: str) -> str:
        a = a.replace("%", "%%")
        if a and not any(c in a for c in ' \t\n"\'\\><~|&;$*?#()`'):
            return a
        return '"' + "".join("\\" + c if c in '"`$\\' else c for c in a) + '"'
    return " ".join(q(a) for a in argv).replace("\\", "\\\\")


# What a desktop needs for the AppImage's window, tray and keychain, per package manager (docs/GUIDE.md says the same)
NEEDS = {
    "apt": "sudo apt install gir1.2-webkit2-4.1 gir1.2-ayatanaappindicator3-0.1 gnome-keyring zenity",
    "dnf": "sudo dnf install gobject-introspection webkit2gtk4.1 libayatana-appindicator-gtk3 gnome-keyring zenity",
    "pacman": "sudo pacman -S --needed gobject-introspection-runtime webkit2gtk-4.1 libayatana-appindicator "
              "gnome-keyring zenity",
    "zypper": "sudo zypper install libgirepository-1_0-1 typelib-1_0-WebKit2-4_1 typelib-1_0-AyatanaAppIndicator3-0_1 "
              "gnome-keyring zenity",
}


def install_hint() -> str:
    """The one command that adds what the AppImage needs, for this computer's package manager."""
    import shutil
    for tool, cmd in NEEDS.items():
        if shutil.which(tool):
            return cmd
    return NEEDS["apt"]


def alert(title: str, msg: str) -> bool:
    """A message box on a Linux desktop with no console: zenity (GNOME) or kdialog (KDE), else a notification."""
    import html
    import shutil
    import subprocess
    for argv in (["zenity", "--warning", "--no-wrap", f"--title={title}", f"--text={html.escape(msg, quote=False)}"],
                 ["kdialog", "--title", title, "--sorry", msg],
                 ["notify-send", "--urgency=critical", title, msg]):
        if shutil.which(argv[0]):
            try:
                subprocess.run(argv, timeout=600, env=clean_env(), capture_output=True)
                return True
            except (OSError, subprocess.SubprocessError):
                continue
    return False
