"""The app's pages, in the chosen language, with the shared colours and the light/dark and EN | ES switches inline.

The app window only runs the page's own <script> blocks (see desktop/window.py, CSP: no inline onclick="…"), so
instead of a <link> each page carries a <!--ll:theme--> marker in its <head> and gets static/theme/theme.css,
palette.js, theme.js, lang.js, actions.js (what buttons do: data-click="…") and dialog.js (llAsk) pasted in there. Text marked
⟦like this⟧ is swapped for the chosen language (lock_and_land/i18n)."""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).parent
THEME_DIR = HERE / "static" / "theme"
MARKER = "<!--ll:theme-->"


@lru_cache(maxsize=1)
def theme_block() -> str:
    css = (THEME_DIR / "theme.css").read_text(encoding="utf-8")
    palette_js = (THEME_DIR / "palette.js").read_text(encoding="utf-8")
    js = (THEME_DIR / "theme.js").read_text(encoding="utf-8")
    lang_js = (THEME_DIR / "lang.js").read_text(encoding="utf-8")
    actions_js = (THEME_DIR / "actions.js").read_text(encoding="utf-8")
    dialog_js = (THEME_DIR / "dialog.js").read_text(encoding="utf-8")  # llAsk: the app's own question box
    header_js = (THEME_DIR / "header.js").read_text(encoding="utf-8")  # llStats: the header's stats line (QA R1)
    pick_js = (THEME_DIR / "filepick.js").read_text(encoding="utf-8")  # file pickers in the app's language (R5)
    return (f"<style>\n{css}</style>\n<script>\n{palette_js}</script>\n<script>\n{js}</script>\n<script>\n{lang_js}</script>"
            f"\n<script>\n{actions_js}</script>\n<script>\n{dialog_js}</script>\n<script>\n{header_js}</script>\n<script>\n{pick_js}</script>")


# One header on every page (QA T6): the same tabs, in the same order, with the page you are on marked. The review
# page's own tabs switch in place (data-click="tab"); on the other pages they are links back to that tab.
NAV_ITEMS = (("review", "/#review", "⟦To review⟧"), ("all", "/#all", "⟦All jobs⟧"),
             ("waiting", "/#waiting", "⟦Waiting for you⟧"), ("tracker", "/#tracker", "⟦Tracker⟧"),
             ("recruiters", "/#recruiters", "⟦Recruiters⟧"), ("add", "/#add", "⟦Add a job⟧"),
             ("setup", "/setup", "⟦Job criteria⟧"), ("configuration", "/configuration", "⟦Configuration⟧"),
             ("report", "/report", "⟦Report a problem⟧"))
NAV_MARK = re.compile(r"<!--ll:nav:(\w+)-->")
TABS = ("review", "all", "waiting", "tracker", "recruiters", "add")


# Shorter tab names where the full ones are long (the full name stays as the tooltip)
NAV_SHORT = {"es": {"all": "Ofertas", "waiting": "Pendientes", "add": "Añadir oferta", "setup": "Criterios",
                    "report": "Informar de un fallo"}}


def nav(current: str, code: str = "en") -> str:
    from html import escape
    from lock_and_land import i18n
    out = []
    for key, href, label in NAV_ITEMS:
        on = ' class="on" aria-current="page"' if key == current else ""
        short = NAV_SHORT.get(code, {}).get(key)
        if short:
            on += f' title="{escape(i18n.translate_marks(label, code))}"'
            label = escape(short)
        if current in TABS and key in TABS:  # the review page: its tabs switch in place
            out.append(f'<button id="t-{key}"{on} data-click="tab" data-args=\'["{key}"]\'>{label}</button>')
        else:
            out.append(f'<a id="t-{key}" href="{href}"{on}>{label}</a>')
    return '<nav class="jhnav" aria-label="⟦Sections⟧">' + "".join(out) + "</nav>"


def render(name: str, lang: str | None = None) -> str:
    from lock_and_land import i18n
    code = lang if lang in i18n.LANGS else i18n.lang()
    html = (HERE / name).read_text(encoding="utf-8")
    head = f"<script>window.LL_LANG={json.dumps(code)};</script>\n" + theme_block()
    html = html.replace(MARKER, head, 1).replace('<html lang="en">', f'<html lang="{code}">', 1)
    html = NAV_MARK.sub(lambda m: nav(m.group(1), code), html)
    return i18n.translate_marks(html, code)
