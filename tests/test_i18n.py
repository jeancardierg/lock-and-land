"""English and Spanish (lock_and_land/i18n): every marked text is translated, and a translation can't break a page.

Pages mark text ⟦like this⟧; review/pages.py swaps each mark when serving. The Spanish lands inside JavaScript strings
and HTML, so it must keep every ${...} part and may not add quote characters that could end a string early."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REVIEW = ROOT / "lock_and_land" / "review"
PAGES = ("index.html", "connections.html", "setup.html", "stopping.html", "report.html")
THEME_JS = tuple(sorted((REVIEW / "static" / "theme").glob("*.js")))  # pasted into every page, so marked too
ES = json.loads((ROOT / "lock_and_land" / "i18n" / "es.json").read_text(encoding="utf-8"))
MARK = re.compile("⟦(.*?)⟧", re.S)


def _page_keys() -> set:
    keys = set()
    for p in [REVIEW / p for p in PAGES] + list(THEME_JS):
        keys |= set(MARK.findall(p.read_text(encoding="utf-8")))
    return keys


def _py_keys() -> set:
    keys = set()
    for f in (ROOT / "lock_and_land").rglob("*.py"):
        src = f.read_text(encoding="utf-8")
        keys |= set(re.findall(r'\btr?\("([^"\n]+)"', src)) | set(re.findall(r"\btr?\('([^'\n]+)'", src))
    from lock_and_land import criteria, notify
    keys |= {v[0] for v in notify.EVENTS.values()} | set(criteria.WORK_MODES.values())
    from lock_and_land import master
    from lock_and_land.review import app
    keys |= set(app.REJECT_REASONS) | set(app.STAGE.values()) | {master.MISSING_HINT}
    keys |= {s.capitalize() for s in app.TRACK_STAGES}
    from lock_and_land import listing
    keys |= set(listing.WHY.values())
    return keys


def test_every_marked_page_text_has_spanish():
    missing = sorted(k for k in _page_keys() if k not in ES)
    assert not missing, missing[:20]


def test_every_python_text_has_spanish():
    missing = sorted(k for k in _py_keys() if k not in ES)
    assert not missing, missing


def test_marks_are_balanced_and_not_nested():
    for p in [REVIEW / p for p in PAGES] + list(THEME_JS):
        s = p.read_text(encoding="utf-8")
        depth = 0
        for c in s:
            depth += (c == "⟦") - (c == "⟧")
            assert 0 <= depth <= 1, p
        assert depth == 0, p


@pytest.mark.parametrize("en,es", sorted(ES.items()))
def test_spanish_keeps_placeholders_and_quotes(en, es):
    assert es.strip(), en
    en_ph, es_ph = re.findall(r"\$\{[^}]*\}", en), re.findall(r"\$\{[^}]*\}", es)
    assert all(es_ph.count(x) <= en_ph.count(x) for x in es_ph), ("no new ${...}", en)
    assert all(x in es_ph for x in en_ph if "?" not in x), ("every value is still shown", en)  # plural endings may go
    assert sorted(re.findall(r"(?<!\$)\{[a-z_]+\}", en)) == sorted(re.findall(r"(?<!\$)\{[a-z_]+\}", es)), en
    for q in ("'", '"', "`", "\\"):
        assert es.count(q) <= en.count(q), (q, en)
    assert re.findall(r"</?[a-z]+", en) == re.findall(r"</?[a-z]+", es), ("same HTML tags", en)


@pytest.mark.parametrize("page", PAGES)
def test_english_page_is_the_unmarked_source(page):
    from lock_and_land.review.pages import NAV_MARK, nav, render
    src = (REVIEW / page).read_text(encoding="utf-8")
    src = NAV_MARK.sub(lambda m: nav(m.group(1), "en"), src)  # the shared header (QA T6)
    html = render(page, "en")
    assert "⟦" not in html and "⟧" not in html
    assert html.split("</head>", 1)[1] == src.replace("⟦", "").replace("⟧", "").split("</head>", 1)[1]


@pytest.mark.parametrize("page", PAGES)
def test_spanish_page_scripts_still_parse(page, tmp_path):
    from lock_and_land.review.pages import render
    html = render(page, "es")
    assert '<html lang="es">' in html and "⟦" not in html and 'window.LL_LANG="es"' in html
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed: syntax check skipped")
    for i, js in enumerate(re.findall(r"<script>(.*?)</script\s*>", html, re.S | re.I)):
        f = tmp_path / f"{i}.js"
        f.write_text(js, encoding="utf-8")
        r = subprocess.run([node, "--check", str(f)], capture_output=True, text=True)
        assert r.returncode == 0, (page, i, r.stderr[:500])


def test_language_choice_is_saved_and_used(monkeypatch):
    from lock_and_land import i18n
    monkeypatch.delenv("LOCK_AND_LAND_LANG", raising=False)
    try:
        assert i18n.set_lang("es") == "es" and i18n.t("Dark mode") == "Modo oscuro"
        assert i18n.t("Open {app}", app="Lock & Land") == "Abrir Lock & Land"
        assert i18n.set_lang("en") == "en" and i18n.t("Dark mode") == "Dark mode"
        assert i18n.t("text that has no translation") == "text that has no translation"
    finally:
        i18n.set_lang(None)


def test_switch_endpoint(monkeypatch):
    from fastapi.testclient import TestClient
    from lock_and_land import i18n
    from lock_and_land.review.app import app
    monkeypatch.delenv("LOCK_AND_LAND_LANG", raising=False)
    c = TestClient(app, base_url="http://127.0.0.1")
    try:
        r = c.post("/api/ui/lang", json={"lang": "es"}, headers={"X-Lock-And-Land": "1"})
        assert r.status_code == 200 and r.json()["lang"] == "es"
        assert "Guardar criterios" in c.get("/setup").text
        assert "Por revisar" in c.get("/").text
    finally:
        i18n.set_lang(None)


def test_system_language_picks_spanish(monkeypatch):
    from lock_and_land import i18n
    monkeypatch.delenv("LOCK_AND_LAND_LANG", raising=False)
    for k in ("LC_ALL", "LC_MESSAGES"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("LANG", "es_ES.UTF-8")
    assert i18n.system_lang() == "es"
    monkeypatch.setenv("LANG", "en_GB.UTF-8")
    assert i18n.system_lang() == "en"


def test_spanish_readme_matches_english_sections():
    en = (ROOT / "README.md").read_text(encoding="utf-8")
    es = (ROOT / "README.es.md").read_text(encoding="utf-8")
    heads = lambda s: [len(h) for h in re.findall(r"^(#+) ", s, re.M)]  # noqa: E731
    assert heads(en) == heads(es)
    assert "README.es.md" in en and "README.md" in es
    for a, b in (("docs/GUIDE.md", "docs/GUIA.md"), ("docs/DEVELOPERS.md", "docs/DESARROLLADORES.md"),
                 ("PRIVACY.md", "PRIVACIDAD.md")):  # the guides that moved out of the READMEs, and the privacy page
        en, es = ((ROOT / f).read_text(encoding="utf-8") for f in (a, b))
        a, b = a.split("/")[-1], b.split("/")[-1]
        assert heads(en) == heads(es) and b in en and a in es, (a, b)


def test_language_switch_note_is_in_the_language_you_switch_to():
    """Hovering ES reads in Spanish and EN in English, whatever the page language, so the note is not page-translated."""
    js = (REVIEW / "static" / "theme" / "lang.js").read_text(encoding="utf-8")
    assert "⟦" not in js
    assert "Cambiar a español" in js and "la traducción completa puede tardar unos minutos" in js
    assert "Switch to English" in js and "the full translation can take a few minutes" in js
    assert "hint(b,0,other())" in js and "hint(b,8000,L)" in js
