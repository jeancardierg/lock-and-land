"""Light/dark colours and the one-click switch (review/static/theme/).

WCAG 2.1 AA: 4.5:1 for normal text, 3:1 for the edges of text boxes and other controls and for the focus ring.
Needs no personal data, so it also runs in GitHub Actions."""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REVIEW = ROOT / "lock_and_land" / "review"
CSS = (REVIEW / "static" / "theme" / "theme.css").read_text(encoding="utf-8")
PAGES = ("index.html", "connections.html", "setup.html")


def _tokens(block: str) -> dict:
    return {k: v.lower() for k, v in re.findall(r"--([a-z-]+):(#[0-9a-fA-F]{6})", block)}


def _themes() -> dict:
    light = _tokens(re.search(r":root,:root\[data-theme=light\]\{(.*?)\}", CSS, re.S).group(1))
    dark_sys = _tokens(re.search(r"prefers-color-scheme:dark\)\{:root:not\(\[data-theme=light\]\)\{(.*?)\}\}", CSS, re.S).group(1))
    dark = _tokens(re.search(r"\n:root\[data-theme=dark\]\{(.*?)\}", CSS, re.S).group(1))
    assert dark == dark_sys, "the system-dark and chosen-dark colours must be the same"
    assert set(light) == set(dark), "light and dark must define the same tokens"
    return {"light": light, "dark": dark}


def _lum(h: str) -> float:
    c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    c = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def ratio(a: str, b: str) -> float:
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


TEXT = [(fg, bg) for fg in ("ink", "muted", "ok", "warn", "bad") for bg in ("bg", "card", "chip", "field")] + [
    ("acc", "bg"), ("acc", "card"), ("on-acc", "acc"), ("on-acc", "ok"), ("ink", "claim"), ("bg", "ink")]  # last: toast
EDGES = [("field-line", "card"), ("field-line", "field"), ("field-line", "bg"), ("focus", "card"), ("focus", "bg")]


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_text_meets_aa(mode):
    t = _themes()[mode]
    bad = [f"{fg} on {bg}: {ratio(t[fg], t[bg]):.2f}" for fg, bg in TEXT if ratio(t[fg], t[bg]) < 4.5]
    assert not bad, bad


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_text_box_edges_and_focus_meet_aa(mode):
    t = _themes()[mode]
    bad = [f"{fg} on {bg}: {ratio(t[fg], t[bg]):.2f}" for fg, bg in EDGES if ratio(t[fg], t[bg]) < 3.0]
    assert not bad, bad


def test_old_failing_pairs_are_fixed():
    """The pairs that failed before this test existed (input edges 1.3:1, dark button text 3.04:1)."""
    assert ratio("#e3e2dc", "#ffffff") < 3  # the old border colour: still used for dividers only
    t = _themes()
    assert ratio(t["dark"]["on-acc"], t["dark"]["acc"]) >= 4.5


@pytest.mark.parametrize("page", PAGES)
def test_every_page_uses_the_shared_theme_and_has_the_switch(page):
    html = (REVIEW / page).read_text(encoding="utf-8")
    assert "<!--ll:theme-->" in html.split("</head>")[0]
    assert "--bg:#" not in html, "colours belong in static/theme/theme.css"
    assert 'id="ll-theme"' in html.split("</header>")[0], "the light/dark button belongs in the header"
    style = html.split("<style>", 1)[1].split("</style>", 1)[0]
    assert "color:#fff" not in style, "use var(--on-acc) for text on the accent colour"
    for rule in re.findall(r"([^{}]*\b(?:input|textarea|select)\b[^{}]*)\{([^{}]*)\}", style):
        assert "var(--line)" not in rule[1] and "background:var(--card)" not in rule[1], rule


@pytest.mark.parametrize("page", PAGES)
def test_served_pages_carry_theme_inline(page):
    from lock_and_land.review.pages import render
    html = render(page)
    head = html.split("</head>")[0]
    assert "<!--ll:theme-->" not in html
    assert "--field-line:" in head and "window.llSetTheme=" in head
    assert 'src="/static' not in head and "<link" not in head  # the window's CSP allows only inline


def test_window_loading_page_follows_choice():
    from lock_and_land.desktop import window
    t = _themes()
    assert t["dark"]["bg"] in window.loading_page("dark")
    assert t["light"]["bg"] in window.loading_page("light") and "prefers-color-scheme:dark" in window.loading_page(None)


def test_tray_theme_choice_reaches_window(tmp_path):
    import json
    from lock_and_land.desktop import window
    wm = window.WindowManager(tmp_path, enabled=True)
    assert wm.theme() is None
    wm.set_theme("dark")
    assert wm.theme() == "dark" and wm.dark()
    assert json.loads((tmp_path / "window" / "prefs.json").read_text())["ll_theme"] == "dark"
    assert wm.toggle_theme() == "light" and wm.theme() == "light"
    wm.set_theme("bogus")
    assert wm.theme() is None
