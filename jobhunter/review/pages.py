"""The app's pages, in the chosen language, with the shared colours and the light/dark and EN | ES switches inline.

The app window only runs inline styles and scripts (see desktop/window.py, CSP), so instead of a <link> each page
carries a <!--jh:theme--> marker in its <head> and gets static/theme/theme.css, palette.js, theme.js and lang.js pasted in
there. Text marked ⟦like this⟧ is swapped for the chosen language (jobhunter/i18n)."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).parent
THEME_DIR = HERE / "static" / "theme"
MARKER = "<!--jh:theme-->"


@lru_cache(maxsize=1)
def theme_block() -> str:
    css = (THEME_DIR / "theme.css").read_text(encoding="utf-8")
    palette_js = (THEME_DIR / "palette.js").read_text(encoding="utf-8")
    js = (THEME_DIR / "theme.js").read_text(encoding="utf-8")
    lang_js = (THEME_DIR / "lang.js").read_text(encoding="utf-8")
    return f"<style>\n{css}</style>\n<script>\n{palette_js}</script>\n<script>\n{js}</script>\n<script>\n{lang_js}</script>"


def render(name: str, lang: str | None = None) -> str:
    from jobhunter import i18n
    code = lang if lang in i18n.LANGS else i18n.lang()
    html = (HERE / name).read_text(encoding="utf-8")
    head = f"<script>window.JH_LANG={json.dumps(code)};</script>\n" + theme_block()
    html = html.replace(MARKER, head, 1).replace('<html lang="en">', f'<html lang="{code}">', 1)
    return i18n.translate_marks(html, code)
