"""The window's strict script policy (security re-audit S6): the pages run only their own <script> blocks, which
carry a nonce made for each page load, and no inline onclick="…" handlers. Markup slipped into a page by a bug runs
nothing. Buttons say what they do with data-click (static/theme/actions.js)."""
from __future__ import annotations

import re
from pathlib import Path

from tests.test_regress_ui import add_job, app_env, window  # noqa: F401  (pytest fixtures)

REVIEW = Path(__file__).resolve().parents[1] / "lock_and_land" / "review"
PAGES = sorted(p.name for p in REVIEW.glob("*.html"))
# an inline event handler attribute (onclick=, onchange=, oninput=, onerror=, ...), in markup or in a template string
# that makes markup; el.onclick=fn in script is fine (preceded by a dot)
HANDLER = re.compile(r"(?<![\w.$])on[a-z]{3,}\s*=")


def _code(text: str) -> str:
    return re.sub(r"/\*.*?\*/|<!--.*?-->", "", text, flags=re.S)  # comments may mention onclick="…"


def _served() -> dict[str, str]:
    from lock_and_land.desktop import window as w
    from lock_and_land.review.pages import render
    out = {f"{name} ({lang})": render(name, lang) for name in PAGES for lang in ("en", "es")}
    out.update({"error page": w._error_page("<b>x</b>", "/x'\"<"), "loading page": w.LOADING,
                "close prompt": w.close_prompt_js("en"), "bridge shim": w.SHIM})
    for js in sorted((REVIEW / "static" / "theme").glob("*.js")):
        out[js.name] = js.read_text(encoding="utf-8")
    return out


def test_no_inline_event_handlers_anywhere_in_the_pages():
    assert len(PAGES) >= 5
    found = {k: HANDLER.findall(_code(v)) for k, v in _served().items()}
    assert not {k: v for k, v in found.items() if v}


def test_every_named_action_is_listed_by_its_page():
    """A data-click="x" (or llOn('click','x',…)) whose page doesn't list x in llActions({...}) would do nothing."""
    for name in PAGES:
        src = (REVIEW / name).read_text(encoding="utf-8")
        used = set(re.findall(r'data-(?:click|change|input|keydown)="(\w+)"', src))
        used |= set(re.findall(r"llOn\('(?:click|change|input|keydown)','(\w+)'", src))
        listed = set()
        for block in re.findall(r"llActions\(\{(.*?)\}\);", src, re.S):
            listed |= set(re.findall(r"(?:^|,)\s*(\w+)", block))
        assert used <= listed, (name, used - listed)


def test_every_script_carries_this_loads_nonce_and_none_without_it():
    from lock_and_land.desktop.window import _error_page, inject
    from lock_and_land.review.pages import render
    seen = set()
    for html in [render(p, "en") for p in PAGES] + [_error_page("down", "/")]:
        out = inject(html, "/")
        nonce = re.search(r"script-src 'nonce-([\w-]+)'", out).group(1)
        tags = re.findall(r"<script\b[^>]*>", out, re.I)
        assert tags and all(t == f'<script nonce="{nonce}">' for t in tags), tags
        seen.add(nonce)
    assert len(seen) == len(PAGES) + 1  # a new nonce for every page load


def test_csp_script_src_has_no_unsafe_inline():
    from lock_and_land.desktop.window import CSP, inject
    src = re.search(r"script-src ([^;]+)", CSP.format(nonce="N")).group(1).split()
    assert "'unsafe-inline'" not in src and "'nonce-N'" in src
    # 'unsafe-eval' is kept only for pywebview's own bridge (window.pywebview.api is built with new Function)
    assert set(src) <= {"'nonce-N'", "'unsafe-eval'"}
    meta = re.search(r'Content-Security-Policy" content="([^"]+)"', inject("<head></head>", "/")).group(1)
    assert "unsafe-inline" not in re.search(r"script-src ([^;]+)", meta).group(1)


def test_pages_never_eval_strings():
    bad = re.compile(r"\beval\(|new Function\(|set(?:Timeout|Interval)\(\s*['\"`]")
    found = {k: bad.findall(_code(v)) for k, v in _served().items() if k not in ("close prompt", "bridge shim")}
    assert not {k: v for k, v in found.items() if v}


def test_pages_work_under_the_strict_policy(window):  # noqa: F811
    """Each page in Chromium with the window's CSP: buttons still reach their functions, an injected inline handler
    is blocked (and reported), and the bundled map library still loads."""
    db = window.env["db"]
    add_job(db, 1, "scored", title="Desk Engineer", company="Acme Example")
    add_job(db, 2)
    odd = "https://jobs.example.com/a?q=\"><img/src=x/onerror=window.pwned=3>'&x=1"
    add_job(db, 3, "approved", url=odd)
    out = window.run("/", """
      const res = {}, blocked = async () => {
        await page.evaluate(() => { const d = document.createElement('div');
          d.innerHTML = '<img src="data:," onerror="window.pwned=1"><button id="evil" onclick="window.pwned=2">x</button>';
          document.body.appendChild(d) });
        await wait(300); await page.click('#evil').catch(() => {}); await wait(200);
        return { pwned: await page.evaluate(() => window.pwned || 0),
                 reported: await page.evaluate(() => (window.__llErrors || []).some(e => e.startsWith('CSP blocked'))) } };
      // review page: tabs, a job row, its Skip button
      await page.click('#t-all'); await until(() => document.querySelector('#jl .jr'));
      await page.click('#jl .jr .t'); await until(() => document.querySelector('#jl .det'));
      await page.click('#jl .det button[data-args*="skipped from list"]'); await wait(800);
      await page.click('#t-waiting'); await until(() => document.querySelector('#main button[data-click=openUrl]'));
      await page.click('#main button[data-click=openUrl]'); await wait(300);
      res.review = { tab: await page.evaluate(() => location.hash), ...(await blocked()),
                     errors: await page.evaluate(() => (window.__llErrors || []).filter(e => !e.startsWith('CSP blocked'))) };
      await page.click('nav a[href="/configuration"]'); await reloaded().catch(() => {}); await wait(1500);
      await until(() => document.querySelector('#appearance button[data-k="ocean"]'));
      await page.click('#appearance button[data-k="ocean"]'); await wait(300);
      res.config = { picked: await page.evaluate(() => document.querySelector('#appearance button[data-k="ocean"]').getAttribute('aria-pressed')),
                     ...(await blocked()), errors: await page.evaluate(() => (window.__llErrors || []).filter(e => !e.startsWith('CSP blocked'))) };
      await go('/setup'); await wait(1200);
      await page.click('#mapbtn'); await until(() => window.L, null, 15000).catch(() => {}); await wait(500);
      res.setup = { map: await page.evaluate(() => !!window.L && !document.querySelector('#mapwrap').hidden),
                    ...(await blocked()), errors: await page.evaluate(() => (window.__llErrors || []).filter(e => !e.startsWith('CSP blocked'))) };
      await go('/report'); await until(() => document.querySelector('#what'));
      await page.fill('#title', 'Example report'); await page.fill('#what', 'Something happened.');
      await page.click('input[name=kind][value=feature]'); await wait(200);
      const hidden = await page.evaluate(() => document.querySelector('#bugonly').style.display === 'none');
      await page.click('#go'); await until(() => document.querySelector('#main pre'), null, 20000).catch(() => {});
      res.report = { hidden, previewed: await page.evaluate(() => !!document.querySelector('#main pre')), ...(await blocked()),
                     errors: await page.evaluate(() => (window.__llErrors || []).filter(e => !e.startsWith('CSP blocked'))) };
      return res;""", timeout=150)
    calls = [c[2] for c in window.calls if c[0] == "http"]
    assert ("external", odd) in [tuple(c) for c in window.calls]  # the link reached the bridge intact
    assert out["review"]["tab"] == "#waiting" and any(p.endswith("/reject") for p in calls), calls
    assert out["config"]["picked"] == "true"
    assert out["setup"]["map"] is True
    assert out["report"]["hidden"] and out["report"]["previewed"]
    assert any(p == "/api/report/preview" for p in calls)
    for page in ("review", "config", "setup", "report"):
        assert out[page]["pwned"] == 0 and out[page]["reported"], (page, out[page])
        assert not out[page]["errors"], (page, out[page]["errors"])
    assert not out["_errors"]
