"""English and Spanish for everything the app shows: pages, tray menu, notifications and error messages.

Keyed by the English text itself (like gettext): es.json maps English -> Spanish, and anything missing simply
stays in English. Pages mark text as ⟦English text⟧; review/pages.py swaps each mark for the chosen language when
the page is served, so the browser never sees the marks. Inside JavaScript a mark may hold ${...} parts: the
Spanish keeps exactly the same ${...} parts and JavaScript fills them in (tests/test_i18n.py checks this).

The choice is jh_lang in data/window/prefs.json, next to the light/dark choice, so the window, the tray and the
background workers all read the same thing. With nothing saved: Spanish if the computer is set to Spanish."""
from __future__ import annotations

import json
import locale
import os
import re
from functools import lru_cache
from pathlib import Path

LANGS = ("en", "es")
NAMES = {"en": "English", "es": "Español"}
KEY = "jh_lang"
HERE = Path(__file__).parent
MARK = re.compile("⟦(.*?)⟧", re.S)


def _prefs_file() -> Path:
    from jobhunter.config import DATA
    return DATA / "window" / "prefs.json"


def system_lang() -> str:
    """Spanish when the computer's language is Spanish, otherwise English. JOBHUNTER_LANG overrides (tests)."""
    if os.environ.get("JOBHUNTER_LANG") in LANGS:
        return os.environ["JOBHUNTER_LANG"]
    for v in (os.environ.get("LC_ALL"), os.environ.get("LC_MESSAGES"), os.environ.get("LANG")):
        if v:
            return "es" if v.lower().startswith("es") else "en"
    try:
        loc = (locale.getlocale()[0] or "").lower()
    except (ValueError, TypeError):
        loc = ""
    if not loc and os.name == "nt":
        try:
            import ctypes
            loc = locale.windows_locale.get(ctypes.windll.kernel32.GetUserDefaultUILanguage(), "").lower()
        except Exception:
            loc = ""
    return "es" if loc.startswith(("es", "spanish")) else "en"


def saved() -> str | None:
    try:
        v = json.loads(_prefs_file().read_text(encoding="utf-8")).get(KEY)
    except (OSError, ValueError, AttributeError):
        return None
    return v if v in LANGS else None


def lang() -> str:
    return saved() or system_lang()


def set_lang(value: str | None) -> str:
    f = _prefs_file()
    try:
        p = json.loads(f.read_text(encoding="utf-8"))
        if not isinstance(p, dict):
            p = {}
    except (OSError, ValueError):
        p = {}
    if value in LANGS:
        p[KEY] = value
    else:
        p.pop(KEY, None)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(p), encoding="utf-8")
    return lang()


@lru_cache(maxsize=None)
def catalog(code: str) -> dict:
    if code == "en":
        return {}
    try:
        return json.loads((HERE / f"{code}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def t(text: str, _lang: str | None = None, **kw) -> str:
    """The text in the chosen language. Placeholders use {name} and are filled from kw."""
    s = catalog(_lang or lang()).get(text) or text
    return s.format(**kw) if kw else s


def ai_note(fields: str = "reasons and red_flags", code: str | None = None) -> str:
    """A line for an AI prompt so the short texts people read (fit reasons, checker doubts) come out in the
    chosen language. Empty in English, so English prompts stay exactly as they were. Stored texts keep their language."""
    if (code or lang()) != "es":
        return ""
    return f"\nWrite the {fields} in Spanish (Spain, informal tú). Keep JSON keys, tool and company names as they are."


def translate_marks(html: str, code: str | None = None) -> str:
    cat = catalog(code or lang())
    return MARK.sub(lambda m: cat.get(m.group(1)) or m.group(1), html)
