"""Native yes/no prompts for the app's most sensitive actions.

The window's pages can call every route through the bridge, and a JavaScript confirm() can be skipped by any script
that ends up in a page. These prompts come from the tray process as an operating-system dialog, which page script
cannot see or click. Used for: showing or restoring the recovery key, sending an email, moving the data folder. choose() asks a
plain question the same way (on quitting: close Ollama too?).

Outside the desktop app (`jobhunter review`, tests) there is no tray: ask() returns True and the pages' own
confirmations stay the only check, as before.
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
import sys

from jobhunter.branding import APP_NAME

log = logging.getLogger(__name__)


def active() -> bool:
    return os.environ.get("JOBHUNTER_DESKTOP") == "1" and sys.platform in ("win32", "darwin")


IDYES = 6


def _q(s: str) -> str:
    """An AppleScript string literal. AppleScript doesn't read JSON's \\u00e9 escapes, so accented text goes in as it
    is; only backslashes and quotes are escaped, and control characters other than new lines and tabs become spaces."""
    s = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", str(s))
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _win_box(text: str, flags: int, timeout_s: int) -> int:
    """A Windows message box that closes itself after timeout_s (MessageBoxW alone waits for ever, and an unanswered
    question would hold up Quit for good). Returns the button pressed, or 0 / 32000 when nobody answered."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    timed = getattr(user32, "MessageBoxTimeoutW", None)  # in every Windows since XP, not in the documentation
    if timed is not None:
        timed.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT, wintypes.WORD,
                          wintypes.DWORD]
        timed.restype = ctypes.c_int
        return int(timed(None, text, APP_NAME, flags, 0, int(timeout_s * 1000)))
    # No timed box: show the plain one on its own thread and stop waiting for it in time (it stays until closed).
    import threading
    out: dict = {}
    th = threading.Thread(target=lambda: out.update(v=user32.MessageBoxW(None, text, APP_NAME, flags)),
                          name="dialog", daemon=True)
    th.start()
    th.join(timeout_s)
    return int(out.get("v") or 0)


def ask(question: str, detail: str = "", timeout_s: int = 180) -> bool:
    """True only when the person presses Yes/Allow. Any error, timeout or close counts as No."""
    if not active():
        return True
    text = question + (f"\n\n{detail}" if detail else "")
    try:
        if sys.platform == "win32":
            # MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2 (No is the default) | MB_SETFOREGROUND | MB_TOPMOST
            flags = 0x4 | 0x30 | 0x100 | 0x10000 | 0x40000
            return _win_box(text, flags, timeout_s) == IDYES
        script = (f"display dialog {_q(text)} with title {_q(APP_NAME)} "
                  'buttons {"Cancel", "Allow"} default button "Cancel" cancel button "Cancel" with icon caution')
        r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=timeout_s)
        return r.returncode == 0 and "Allow" in r.stdout
    except Exception as e:
        log.warning("native confirmation failed (%s): treated as No", type(e).__name__)
        return False


def choose(question: str, detail: str = "", yes: str = "Yes", no: str = "No", timeout_s: int = 120) -> bool:
    """A plain Yes/No question (not a security check): True only for Yes. Closing it or no answer counts as No.
    Outside the desktop app it answers No, so nothing optional happens without a person."""
    if not active():
        return False
    text = question + (f"\n\n{detail}" if detail else "")
    try:
        if sys.platform == "win32":
            # MB_YESNO | MB_ICONQUESTION | MB_SETFOREGROUND | MB_TOPMOST (Windows labels the buttons in its language)
            flags = 0x4 | 0x20 | 0x10000 | 0x40000
            return _win_box(text, flags, timeout_s) == IDYES
        script = (f"display dialog {_q(text)} with title {_q(APP_NAME)} "
                  f"buttons {{{_q(no)}, {_q(yes)}}} default button {_q(yes)} "
                  f"cancel button {_q(no)} giving up after {int(timeout_s)}")
        r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=timeout_s + 10)
        return r.returncode == 0 and f"button returned:{yes}" in r.stdout and "gave up:true" not in r.stdout
    except Exception as e:
        log.warning("question failed (%s): treated as No", type(e).__name__)
        return False


def require(question: str, detail: str = "") -> None:
    """Raise HTTP 403 unless the person confirms in the native dialog."""
    if not ask(question, detail):
        from fastapi import HTTPException
        raise HTTPException(403, "Not confirmed on this computer. Nothing was changed.")
