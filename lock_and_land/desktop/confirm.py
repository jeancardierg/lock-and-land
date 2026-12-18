"""Native yes/no prompts for the app's most sensitive actions.

The window's pages can call every route through the bridge, and a JavaScript confirm() can be skipped by any script
that ends up in a page. These prompts come from the tray process as an operating-system dialog, which page script
cannot see or click. Used for: showing or restoring the recovery key, sending an email, moving the data folder. choose() asks a
plain question the same way (on quitting: close Ollama too?).

Outside the desktop app (`python -m lock_and_land review`, tests) there is no tray: ask() returns True and the pages' own
confirmations stay the only check, as before.

Linux: zenity (GNOME and most desktops) or kdialog (KDE). With neither installed, ask() answers No, so a risky action
is refused with a message that names what to install, never let through without a question.
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
import sys

from lock_and_land.branding import APP_NAME

log = logging.getLogger(__name__)


NO_DIALOG = ("No confirmation dialog is available on this computer, so nothing was changed. Install zenity "
             "(sudo apt install zenity) or kdialog, then try again.")


def _linux() -> bool:
    return sys.platform.startswith("linux")


def active() -> bool:
    return os.environ.get("LOCK_AND_LAND_DESKTOP") == "1" and (sys.platform in ("win32", "darwin") or _linux())


def linux_tool() -> str | None:
    """The dialog program this Linux desktop has: zenity or kdialog, else None."""
    import shutil
    return next((t for t in ("zenity", "kdialog") if shutil.which(t)), None)


def _linux_ask(text: str, timeout_s: int, yes: str, no: str, warn: bool) -> bool:
    """True only when the person presses the yes button (exit code 0). Closing, a timeout or an error = No."""
    from lock_and_land.hostenv import clean_env
    tool = linux_tool()
    if tool is None:
        log.warning("no zenity or kdialog: confirmation treated as No")
        return False
    if tool == "zenity":  # zenity reads --text as Pango markup: escape it, so "&" shows and an ad can't style it
        import html
        argv = ["zenity", "--question", "--no-wrap", f"--title={APP_NAME}", f"--text={html.escape(text, quote=False)}", f"--ok-label={yes}",
                f"--cancel-label={no}", f"--timeout={int(timeout_s)}"] + (["--icon-name=dialog-warning"] if warn else [])
    else:  # Qt shows text with tags as rich text: no angle brackets, so it stays plain
        text = text.replace("<", "\u2039").replace(">", "\u203a")
        argv = ["kdialog", "--title", APP_NAME, "--warningyesno" if warn else "--yesno", text,
                "--yes-label", yes, "--no-label", no]
    try:
        r = subprocess.run(argv, capture_output=True, timeout=timeout_s + 10, env=clean_env())
    except subprocess.TimeoutExpired:
        return False
    return r.returncode == 0


IDYES = 6

# The app window runs in its own process (desktop/window.py). The tray sets this to return that process's id, so a
# box can be owned by the window: Windows always keeps an owned box above its owner, so it never opens behind the
# app (QA S6, S18: both boxes opened behind the maximised window). None: no window open, the box stands alone.
WINDOW_PID = lambda: None  # noqa: E731


def _plat() -> str:
    return sys.platform


def _window_hwnd() -> int:
    """The app window's handle (a visible top-level window of the window process), or 0."""
    try:
        pid = WINDOW_PID()
    except Exception:
        pid = None
    if not pid or _plat() != "win32":
        return 0
    return _find_hwnd(int(pid))


def _find_hwnd(pid: int) -> int:
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    found: list[int] = []
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def each(hwnd, _lp):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd) and not user32.GetWindow(hwnd, 4):  # GW_OWNER
            found.append(int(hwnd))
            return False
        return True
    try:
        user32.EnumWindows(proto(each), 0)
    except Exception as e:
        log.debug("window handle: %s", e)
    return found[0] if found else 0


def _bring_front(hwnd: int) -> None:
    """Let the box take the foreground: the window (the foreground app when you clicked) is restored if minimised."""
    try:
        import ctypes
        user32 = ctypes.windll.user32
        if hwnd and user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    except Exception as e:
        log.debug("bring to front: %s", e)


MAC_FRONT = "activate\n"  # osascript brings itself (and so the dialog) in front of every other app first


def _q(s: str) -> str:
    """An AppleScript string literal. AppleScript doesn't read JSON's \\u00e9 escapes, so accented text goes in as it
    is; only backslashes and quotes are escaped, and control characters other than new lines and tabs become spaces."""
    s = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", str(s))
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


WIN_FRONT = 0x10000 | 0x40000  # MB_SETFOREGROUND | MB_TOPMOST: every box opens in front of all apps (Jean's rule)


def _win_box(text: str, flags: int, timeout_s: int) -> int:
    """A Windows message box that closes itself after timeout_s (MessageBoxW alone waits for ever, and an unanswered
    question would hold up Quit for good). Owned by the app window when it is open, so it is always above it, and
    topmost + foreground, so it is above every other app. Returns the button pressed, or 0 / 32000 when nobody
    answered."""
    owner = _window_hwnd()
    _bring_front(owner)
    return _win_show(text, flags | WIN_FRONT, timeout_s, owner)


def _win_show(text: str, flags: int, timeout_s: int, owner: int) -> int:
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    timed = getattr(user32, "MessageBoxTimeoutW", None)  # in every Windows since XP, not in the documentation
    if timed is not None:
        timed.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT, wintypes.WORD,
                          wintypes.DWORD]
        timed.restype = ctypes.c_int
        return int(timed(owner or None, text, APP_NAME, flags, 0, int(timeout_s * 1000)))
    # No timed box: show the plain one on its own thread and stop waiting for it in time (it stays until closed).
    import threading
    out: dict = {}
    th = threading.Thread(target=lambda: out.update(v=user32.MessageBoxW(owner or None, text, APP_NAME, flags)),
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
        if _plat() == "win32":
            # MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2 (No is the default) | MB_SETFOREGROUND | MB_TOPMOST
            flags = 0x4 | 0x30 | 0x100 | 0x10000 | 0x40000
            return _win_box(text, flags, timeout_s) == IDYES
        if _linux():
            return _linux_ask(text, timeout_s, "Allow", "Cancel", warn=True)
        script = (MAC_FRONT + f"display dialog {_q(text)} with title {_q(APP_NAME)} "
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
        if _plat() == "win32":
            # MB_YESNO | MB_ICONQUESTION | MB_SETFOREGROUND | MB_TOPMOST (Windows labels the buttons in its language)
            flags = 0x4 | 0x20 | 0x10000 | 0x40000
            return _win_box(text, flags, timeout_s) == IDYES
        if _linux():
            return _linux_ask(text, timeout_s, yes, no, warn=False)
        script = (MAC_FRONT + f"display dialog {_q(text)} with title {_q(APP_NAME)} "
                  f"buttons {{{_q(no)}, {_q(yes)}}} default button {_q(yes)} "
                  f"cancel button {_q(no)} giving up after {int(timeout_s)}")
        r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=timeout_s + 10)
        return r.returncode == 0 and f"button returned:{yes}" in r.stdout and "gave up:true" not in r.stdout
    except Exception as e:
        log.warning("question failed (%s): treated as No", type(e).__name__)
        return False


TIMED_OUT = "Not done: you didn't confirm in time. Press the button again and answer the Lock & Land box."
REQUIRE_TIMEOUT = 180


def require(question: str, detail: str = "", **kw) -> None:
    """Raise HTTP 403 unless the person confirms in the native dialog. The page shows the reason: No, or no answer
    in time (QA S6: after a timeout the page showed nothing). The box is in the app's language (RC2 Q6): question
    and detail are catalog texts, their {placeholders} filled from kw."""
    import time
    from .. import audit
    from ..i18n import t
    t0 = time.monotonic()
    shown_q, shown_d = t(question, **kw), (t(detail, **kw) if detail else "")
    audit_q = question.format(**kw) if kw else question  # the audit log stays in English
    if not ask(shown_q, shown_d):  # waits up to REQUIRE_TIMEOUT s (ask's default)
        audit.event("refused on this computer", audit_q)
        from fastapi import HTTPException
        if _linux() and active() and linux_tool() is None:
            raise HTTPException(403, t(NO_DIALOG))
        if time.monotonic() - t0 >= REQUIRE_TIMEOUT - 2:
            raise HTTPException(403, t(TIMED_OUT))
        raise HTTPException(403, t("Not confirmed on this computer. Nothing was changed."))
    audit.event("confirmed on this computer", audit_q)
