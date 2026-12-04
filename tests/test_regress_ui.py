"""UI regression tests from the real-app bug hunt (ids H-UI-n, and H-UI-PHX-n for the findings from the Windows pass).

Most tests call the routes the way the app window does (ipc.AsgiDispatcher, in-process, no port). Bugs that only show
in the page itself run in a real Chromium through Node Playwright, exactly like the window: page HTML from the route,
passed through desktop.window.inject (CSP + bridge shim + saved prefs), and a fake window.pywebview.api whose
http() goes to the same routes. Those tests skip cleanly when node, Playwright or its Chromium are missing.

Tests for bugs that still exist are xfail(strict=True): they start passing (and so fail the run) once fixed."""
from __future__ import annotations

import base64
import functools
import json
import os
import shutil
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from jobhunter.config import load_config
from jobhunter.db import DB

ROOT = Path(__file__).resolve().parents[1]

# ---------------------------------------------------------------- the app, called like the window calls it


@pytest.fixture
def app_env(tmp_path, monkeypatch):
    """The review app on a throwaway database, language and window prefs kept in tmp_path (never the shared home)."""
    from jobhunter import i18n
    from jobhunter.i18n import ai_text
    from jobhunter.review import app as rv
    prefs = tmp_path / "prefs.json"
    monkeypatch.setattr(i18n, "_prefs_file", lambda: prefs)
    monkeypatch.setattr(ai_text, "prewarm", lambda *a, **k: None)
    db = DB(tmp_path / "ui.db")
    monkeypatch.setattr(rv, "_db", lambda: DB.shared(tmp_path / "ui.db"))  # one connection per thread, like the app
    cfg = json.loads(json.dumps(load_config()))
    monkeypatch.setattr(rv, "load_config", lambda: cfg)
    monkeypatch.setattr(rv, "workers_alive", lambda: False)
    from jobhunter import pipeline
    monkeypatch.setattr(pipeline, "draft_job", lambda *a, **k: None)   # no background drafting on the shared home
    monkeypatch.setattr(pipeline, "rebuild_cv", lambda *a, **k: None)
    from jobhunter.desktop.ipc import AsgiDispatcher
    disp = AsgiDispatcher(rv.app)
    yield {"db": db, "disp": disp, "cfg": cfg, "tmp": tmp_path, "prefs": prefs}
    disp.loop.call_soon_threadsafe(disp.loop.stop)


def call(env, method, path, body=None):
    r = env["disp"].request(method, path, {"content-type": "application/json"} if body is not None else {},
                            json.dumps(body).encode() if body is not None else b"")
    try:
        data = json.loads(r["body"] or b"null")
    except ValueError:
        data = r["body"].decode("utf-8", "replace")
    return r["status"], data


def set_lang(env, code):
    env["prefs"].write_text(json.dumps({"jh_lang": code}), encoding="utf-8")


LETTER = {"p1": [{"kind": "claim", "text": "I led the Microsoft Intune rollout for ~90 devices.", "fact_ids": ["F-INTUNE-01"]}],
          "p2": [{"kind": "claim", "text": "I rolled out Okta SSO and MFA company-wide.", "fact_ids": ["F-OKTA-01"]}],
          "p3": [{"kind": "logistics", "text": "I am in Barcelona and free for a call.", "fact_ids": []}]}
PATHS = {"needs_review": ["extracted", "scored", "generated", "needs_review"],
         "approved": ["extracted", "scored", "generated", "needs_review", "approved"],
         "needs_human": ["extracted", "scored", "generated", "needs_review", "approved", "needs_human"],
         "submitting": ["extracted", "scored", "generated", "needs_review", "approved", "submitting"],
         "awaiting_click": ["extracted", "scored", "generated", "needs_review", "approved", "submitting", "awaiting_click"],
         "failed": ["extracted", "scored", "generated", "failed"], "scored": ["extracted", "scored"]}


def add_job(db, n, state="needs_review", title=None, company=None, answers=None, **extra) -> int:
    title = title or f"Endpoint Engineer {n}"
    db.upsert_job({"source": "uitest", "external_id": str(n), "title": title, "company": company or f"Company {n}",
                   "location": "Barcelona", "remote": False, "url": f"https://boards.greenhouse.io/acme/jobs/{n}",
                   "description": "We need Microsoft Intune and Autopilot, Okta SSO and MFA. " * 3, "posted_at": "2026-11-20",
                   **extra})
    jid = db.conn.execute("SELECT id FROM jobs WHERE source='uitest' AND external_id=?", (str(n),)).fetchone()[0]
    db.update_job(jid, score=90 - n, embed_score=0.7, score_reasons={"reasons": ["Intune match"], "red_flags": [], "gaps": []})
    for s in PATHS[state]:
        if s == "failed":
            continue
        db.move(jid, s, reason="test")
    if state in ("needs_review", "approved", "needs_human", "submitting", "awaiting_click"):
        text = "Dear Hiring Team,\n\n" + "\n\n".join(" ".join(s["text"] for s in LETTER[k]) for k in ("p1", "p2", "p3"))
        db.add_application(jid, {"lang": "en", "letter_json": LETTER, "text": text, "subject": f"Application: {title}",
                                 "validation": {"score": 0.95, "hard": [], "soft": []}, "retrieval": {"gaps": []}},
                           answers=answers or [])
    return jid


# ---------------------------------------------------------------- a real browser, as the app window

NODE_RUNNER = r"""
const path = require('path');
const { chromium } = require('playwright');
const http = require('http');
const PORT = +process.env.JH_PORT, START = process.env.JH_START;
function relay(method, p, body) {
  return new Promise((res, rej) => {
    const data = body === undefined ? null : Buffer.from(JSON.stringify(body));
    const req = http.request({ host: '127.0.0.1', port: PORT, method, path: p,
      headers: data ? { 'Content-Type': 'application/json', 'Content-Length': data.length } : {} }, r => {
      const ch = []; r.on('data', c => ch.push(c)); r.on('end', () => { const s = Buffer.concat(ch).toString('utf8');
        try { res(JSON.parse(s)) } catch (e) { res(s) } }) });
    req.on('error', rej); if (data) req.write(data); req.end() });
}
(async () => {
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 860 }, deviceScaleFactor: 1, reducedMotion: 'reduce' });
  const page = await ctx.newPage();
  const errors = [], toasts = [];
  page.on('pageerror', e => errors.push(String(e && e.message || e)));
  page.on('dialog', d => d.accept());
  const go = async p => { await page.goto('http://app.invalid/r?p=' + encodeURIComponent(p), { waitUntil: 'load' }) };
  await page.exposeBinding('__jhb', async (_s, fn, args) => {
    if (fn === 'go') setTimeout(() => go(String(args[0] || '/')).catch(() => {}), 0);
    return relay('POST', '/bridge', { fn, args });
  });
  await page.addInitScript(() => {
    const api = {}; for (const f of ['http', 'go', 'external', 'copy', 'close_choice', 'pref']) api[f] = (...a) => window.__jhb(f, a);
    window.pywebview = { api };
    document.addEventListener('DOMContentLoaded', () => { const t = document.querySelector('#toast'); if (!t) return;
      new MutationObserver(() => (window.__toasts = window.__toasts || []).push(t.textContent)).observe(t, { childList: true, characterData: true, subtree: true }) });
  });
  await page.route('**/*', async route => {
    const u = new URL(route.request().url());
    if (u.origin === 'http://app.invalid' && u.pathname === '/r') {
      const html = await relay('GET', '/render?path=' + encodeURIComponent(u.searchParams.get('p') || '/'));
      return route.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: html });
    }
    return route.abort();
  });
  const wait = ms => page.waitForTimeout(ms);
  const until = (fn, arg, ms = 10000) => page.waitForFunction(fn, arg, { timeout: ms });
  const reloaded = () => page.waitForEvent('load', { timeout: 15000 });
  let out;
  try {
    out = await (async () => { %SCENARIO% })();
  } catch (e) { out = { fatal: String(e && e.message || e).split('\n')[0] } }
  console.log('@@RESULT@@' + JSON.stringify({ out, errors }));
  await browser.close();
})().catch(e => { console.log('@@RESULT@@' + JSON.stringify({ out: { fatal: String(e && e.stack || e) }, errors: [] })); process.exit(0) });
"""


@functools.lru_cache(maxsize=1)
def _playwright() -> dict | None:
    """node + Playwright + its Chromium, or None (the browser tests then skip)."""
    node = shutil.which("node")
    if not node:
        return None
    env = dict(os.environ)
    paths = [p for p in env.get("NODE_PATH", "").split(os.pathsep) if p]
    npm = shutil.which("npm")
    if npm:
        try:
            paths.append(subprocess.run([npm, "root", "-g"], capture_output=True, text=True, timeout=20).stdout.strip())
        except (OSError, subprocess.SubprocessError):
            pass
    env["NODE_PATH"] = os.pathsep.join(p for p in paths if p)
    try:
        r = subprocess.run([node, "-e", "const fs=require('fs');const p=require('playwright').chromium.executablePath();"
                                        "process.exit(fs.existsSync(p)?0:3)"], env=env, capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return {"node": node, "env": env} if r.returncode == 0 else None


class AppWindow:
    """Serves pages and the window bridge to Node Playwright on 127.0.0.1 (test only; the app itself has no port)."""

    def __init__(self, env):
        from jobhunter.desktop.window import inject
        self.env, self.inject = env, inject
        self.prefs: dict = {}
        self.calls: list = []
        self.delay: dict[str, float] = {}  # path prefix -> seconds before the app answers (slow machine)
        win = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, body, ctype="application/json"):
                b = body.encode("utf-8") if isinstance(body, str) else body
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                u = urlsplit(self.path)
                p = parse_qs(u.query).get("path", ["/"])[0]
                r = win.env["disp"].request("GET", p.partition("#")[0])
                html = r["body"].decode("utf-8", "replace") if r["status"] == 200 else f"<title>x</title>{r['status']}"
                self._send(win.inject(html, p, dict(win.prefs)), "text/html; charset=utf-8")

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                fn, args = body.get("fn"), body.get("args") or []
                if fn == "http":
                    method, path, headers, data = (list(args) + [None] * 4)[:4]
                    for prefix, secs in win.delay.items():
                        if str(path).startswith(prefix):
                            time.sleep(secs)
                    r = win.env["disp"].request(method or "GET", path, headers or {}, base64.b64decode(data or ""))
                    win.calls.append(("http", method, path, r["status"]))
                    return self._send(json.dumps({"ok": True, "status": r["status"], "headers": r["headers"],
                                                  "body": base64.b64encode(r["body"]).decode()}))
                if fn == "pref":
                    k, v = (list(args) + [None, None])[:2]
                    if v is None:
                        win.prefs.pop(k, None)
                    else:
                        win.prefs[k] = v
                win.calls.append((fn, *args))
                return self._send("true")

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def run(self, start: str, scenario: str, timeout: float = 90) -> dict:
        pw = _playwright()
        js = NODE_RUNNER.replace("%SCENARIO%", f"await go({json.dumps(start)}); await wait(1200);\n{scenario}")
        script = self.env["tmp"] / "scenario.js"
        script.write_text(js, encoding="utf-8")
        r = subprocess.run([pw["node"], str(script)], env={**pw["env"], "JH_PORT": str(self.port)},
                           capture_output=True, text=True, timeout=timeout)
        line = next((x for x in r.stdout.splitlines() if x.startswith("@@RESULT@@")), None)
        assert line, f"browser run failed: {r.stdout[-800:]} {r.stderr[-1500:]}"
        res = json.loads(line[len("@@RESULT@@"):])
        out = res["out"] if isinstance(res["out"], dict) else {"value": res["out"]}
        assert "fatal" not in out, out["fatal"]
        out["_errors"] = res["errors"]
        return out

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


@pytest.fixture
def window(app_env):
    if not _playwright():
        pytest.skip("node + Playwright + Chromium not available")
    w = AppWindow(app_env)
    yield w
    w.close()


# ================================================================ findings (xfail until fixed)

# ---------- H-UI-1: Spanish Configuration still shows English from the server ----------

@pytest.mark.xfail(strict=True, reason="H-UI-1: job-site notes on Configuration are never translated (connections.SOURCES)")
def test_h_ui_1_source_notes_follow_the_language(app_env):
    set_lang(app_env, "es")
    st, d = call(app_env, "GET", "/api/connections")
    assert st == 200
    notes = {s["key"]: s["note"] for s in d["sources"]}
    assert notes["remotive"] != "Free job site, nothing to sign in to."


@pytest.mark.xfail(strict=True, reason="H-UI-1: Local AI card (ai_advisor) is English on the Spanish page")
def test_h_ui_1_local_ai_advice_follows_the_language(app_env):
    set_lang(app_env, "es")
    st, d = call(app_env, "GET", "/api/connections/ai")
    assert st == 200
    labels = [t["label"] for t in d["plan"]["tasks"]]
    assert "Cover letters and answers (EN/ES)" not in labels and "Job facts and fit score" not in labels


@pytest.mark.xfail(strict=True, reason="H-UI-1: Adzuna usage line 'today · … this month' is outside the translation marks")
def test_h_ui_1_adzuna_usage_line_is_marked_for_translation(app_env):
    set_lang(app_env, "es")
    st, html = call(app_env, "GET", "/connections")
    assert st == 200 and "this month" not in html and "Llamadas:" in html


# ---------- H-UI-2: Waiting for you > Drop it fails on some waiting jobs ----------

@pytest.mark.xfail(strict=True, reason="H-UI-2: Drop it on an awaiting_click/submitting job answers 409 'not allowed'")
@pytest.mark.parametrize("state", ["awaiting_click", "submitting"])
def test_h_ui_2_drop_it_works_for_every_waiting_card(app_env, state):
    jid = add_job(app_env["db"], 1, state)
    st, d = call(app_env, "GET", "/api/queue")
    assert jid in [c["id"] for c in d["waiting"]]          # it is shown on Waiting for you, with a Drop it button
    st, d = call(app_env, "POST", f"/api/jobs/{jid}/reject", {"reason": "gave up"})
    assert st == 200, d
    assert app_env["db"].job(jid)["state"] == "rejected"


def test_drop_it_works_for_approved_and_needs_human(app_env):  # guard: the common waiting states
    for n, state in enumerate(["approved", "needs_human"], 1):
        jid = add_job(app_env["db"], n, state)
        st, d = call(app_env, "POST", f"/api/jobs/{jid}/reject", {"reason": "gave up"})
        assert st == 200 and app_env["db"].job(jid)["state"] == "rejected"


# ---------- H-UI-3: Data folder > Move accepts a relative path ----------

@pytest.mark.xfail(strict=True, reason="H-UI-3: a relative data-folder path is resolved against the app's working folder")
def test_h_ui_3_move_data_folder_refuses_relative_path(tmp_path, monkeypatch):
    from jobhunter.desktop import move
    monkeypatch.setattr(move, "cfg_dir", lambda: tmp_path / "cfg")
    monkeypatch.chdir(tmp_path)
    (tmp_path / "home").mkdir()
    with pytest.raises(ValueError):
        move.request(tmp_path / "home", Path("Documents/Lock and Land"), "move")
    assert not (tmp_path / "cfg" / move.PENDING).exists()


# ---------- H-UI-PHX-8: a job in 'error' says nothing about why ----------

@pytest.mark.xfail(strict=True, reason="H-UI-PHX-8: All jobs shows no reason for a failed (error) job")
def test_h_ui_phx_8_failed_job_shows_its_reason(app_env):
    db = app_env["db"]
    jid = add_job(db, 1, "failed")
    db.move(jid, "failed", reason="validator blocked all attempts: claim not in your facts",
            notes=json.dumps({"cv_variant": "main"}))
    st, d = call(app_env, "GET", "/api/jobs")
    row = next(j for j in d["jobs"] if j["id"] == jid)
    assert row["stage"] == "error"
    assert "validator blocked" in row["why"] or "claim not in your facts" in row["why"]


# ---------- browser: H-UI-PHX-3 Updates says "Up to date" after a failed check ----------

@pytest.mark.xfail(strict=True, reason="H-UI-PHX-3: Updates shows green 'Up to date' (and Check now toasts 'latest') when the check failed")
def test_h_ui_phx_3_failed_update_check_is_not_up_to_date(window, monkeypatch):
    from jobhunter import updater
    st = {"last_check": time.time(), "error": "offline"}
    monkeypatch.setattr(updater, "enabled", lambda cfg: (True, ""))
    monkeypatch.setattr(updater, "load_state", lambda: dict(st))
    monkeypatch.setattr(updater, "save_state", lambda s: None)
    monkeypatch.setattr(updater, "check", lambda cfg, force=False, **k: updater.view(cfg, dict(st)))
    monkeypatch.setattr(updater, "maybe_notify", lambda *a, **k: False)
    out = window.run("/configuration", """
      await until(() => document.querySelector('#upd'));
      const before = await page.evaluate(() => document.querySelector('#upd').innerText);
      await page.click('#upd button:has-text("Check now")'); await wait(1500);
      return { before, toasts: await page.evaluate(() => window.__toasts || []) };""")
    assert "Could not reach GitHub" in out["before"]      # the card knows the check failed...
    assert "Up to date" not in out["before"]              # ...but still says Up to date (bug)
    assert not any("latest version" in t for t in out["toasts"])


# ---------- browser: H-UI-PHX-4 "Your own colours" shows a preset's colours ----------

@pytest.mark.xfail(strict=True, reason="H-UI-PHX-4: preset then 'Your own colours' loads the preset into the editor, not the saved custom colours")
def test_h_ui_phx_4_custom_colours_survive_a_preset_preview(window):
    custom = {"name": "custom", "light": {"bg": "#ffeedd", "card": "#ffffff", "ink": "#14212b", "acc": "#1d5f9e"},
              "dark": {"bg": "#161614", "card": "#1f1f1c", "ink": "#ecebe6", "acc": "#f0a35e"}}
    window.prefs["jh_palette"] = json.dumps(custom)
    out = window.run("/configuration", """
      await until(() => document.querySelector('#appearance .aps'));
      const saved = await page.inputValue('#apc-light-bg');
      await page.click('#appearance .aps .btn[data-k=ocean]');
      await page.click('#appearance .aps .btn[data-k=custom]');
      return { saved, editor: await page.inputValue('#apc-light-bg'),
               applyOn: await page.evaluate(() => !document.querySelector('#appearance button.go').disabled) };""")
    assert out["saved"] == "#ffeedd"
    assert out["editor"] == "#ffeedd", out


# ---------- browser: H-UI-PHX-6 the language switch loses your place ----------

@pytest.mark.xfail(strict=True, reason="H-UI-PHX-6: EN/ES switch on To review jumps back to job 1")
def test_h_ui_phx_6_language_switch_keeps_the_card(window):
    for n in range(1, 6):
        add_job(window.env["db"], n)
    out = window.run("/", """
      await until(() => typeof Q === 'object' && Q.review.length === 5);
      for (let k = 0; k < 3; k++) await page.click('.bar button:has-text("Next")');
      const before = await page.evaluate(() => Q.review[i].id);
      const r = reloaded(); await page.click('#jh-lang'); await r; await wait(1500);
      return { before, after: await page.evaluate(() => Q.review[i].id), lang: await page.evaluate(() => document.documentElement.lang) };""")
    assert out["lang"] == "es"
    assert out["after"] == out["before"], out


@pytest.mark.xfail(strict=True, reason="H-UI-PHX-6: EN/ES switch on All jobs (or Tracker, Add a job) goes back to To review")
def test_h_ui_phx_6_language_switch_keeps_the_tab(window):
    add_job(window.env["db"], 1)
    out = window.run("/", """
      await until(() => typeof Q === 'object' && Q.review.length === 1);
      await page.click('#t-all'); await wait(800);
      const r = reloaded(); await page.click('#jh-lang'); await r; await wait(1500);
      return { view: await page.evaluate(() => view), lang: await page.evaluate(() => document.documentElement.lang) };""")
    assert out["lang"] == "es"
    assert out["view"] == "all", out


# ---------- browser: H-UI-PHX-1 Configuration jumps when the Local AI card arrives ----------

@pytest.mark.xfail(strict=True, reason="H-UI-PHX-1: Configuration reflows when /api/connections/ai lands (Gmail buttons move)")
def test_h_ui_phx_1_configuration_does_not_jump_when_ai_card_loads(window):
    window.delay["/api/connections/ai"] = 2.5   # a slower PC: the hardware check takes a few seconds
    out = window.run("/configuration", """
      await until(() => document.querySelector('#gmail'));
      const y = () => page.evaluate(() => Math.round(document.querySelector('#gmail').getBoundingClientRect().top + scrollY));
      const before = await y(), pending = await page.evaluate(() => AI === null);
      await until(() => AI !== null, null, 15000); await wait(300);
      return { before, after: await y(), pending };""")
    assert out["pending"], "the AI card answered before the page was measured"
    assert abs(out["after"] - out["before"]) <= 2, out


# ---------- browser: H-UI-4 #updates / #appearance links land at the top of Configuration ----------

@pytest.mark.xfail(strict=True, reason="H-UI-4: Configuration ignores the window's hash (uses location.hash, not JH_HASH)")
@pytest.mark.parametrize("target", ["updates", "appearance"])
def test_h_ui_4_configuration_scrolls_to_the_asked_section(window, monkeypatch, target):
    from jobhunter import updater
    monkeypatch.setattr(updater, "enabled", lambda cfg: (True, ""))
    out = window.run(f"/connections#{target}", f"""
      await until(() => document.querySelector('#{target}')); await wait(1500);
      return {{ top: await page.evaluate(() => Math.round(document.querySelector('#{target}').getBoundingClientRect().top)),
               scrollY: await page.evaluate(() => scrollY) }};""")
    assert 0 <= out["top"] < 400, out


# ---------- browser: H-UI-5 the 30 s refresh wipes a screening answer being typed ----------

@pytest.mark.xfail(strict=True, reason="H-UI-5: To review's 30 s refresh rebuilds the card and erases a half-typed screening answer")
def test_h_ui_5_refresh_keeps_a_half_typed_answer(window):
    add_job(window.env["db"], 1, answers=[{"question": "Do you need visa sponsorship?", "answer": "", "source": "jean",
                                           "needs_jean": True, "key": None, "fact_ids": [], "note": ""}])
    out = window.run("/", """
      await until(() => document.querySelector('#ans0'));
      await page.click('#ans0'); await page.keyboard.type('No, I hold an EU passport');
      await page.evaluate(() => { if (!editing && document.visibilityState === 'visible') return load(true) });  // the 30 s timer's call
      await wait(500);
      return { value: await page.inputValue('#ans0') };""")
    assert out["value"] == "No, I hold an EU passport", out


# ---------- browser: H-UI-6 Advanced folds shut after one of its own buttons ----------

@pytest.mark.xfail(strict=True, reason="H-UI-6: pressing 'Check and back up now' re-renders Configuration and folds Advanced shut")
def test_h_ui_6_advanced_stays_open_after_backup_now(window, monkeypatch):
    from jobhunter import backup
    monkeypatch.setattr(backup, "daily", lambda force=False, path=None: {"ok": True})
    out = window.run("/configuration", """
      await until(() => document.querySelector('#adv'));
      await page.evaluate(() => { document.querySelector('#adv').open = true });
      await page.click('button:has-text("Check and back up now")'); await wait(1500);
      return { open: await page.evaluate(() => document.querySelector('#adv').open), toasts: await page.evaluate(() => window.__toasts || []) };""")
    assert any("backed up" in t for t in out["toasts"])
    assert out["open"] is True


# ---------- browser: H-UI-7 double clicks: buttons stay live while their request runs ----------

@pytest.mark.xfail(strict=True, reason="H-UI-7: double-click 'Add and write the letter' adds the job, then toasts 'already in your list'")
def test_h_ui_7_double_click_add_job_ends_on_success(window):
    out = window.run("/#add", """
      await until(() => document.querySelector('#a-title'));
      await page.fill('#a-title', 'Double click job'); await page.fill('#a-company', 'DC');
      await page.fill('#a-text', 'We are hiring an Endpoint engineer. '.repeat(10));
      await page.dblclick('#main button.go'); await wait(2000);
      return { toasts: await page.evaluate(() => window.__toasts || []) };""")
    assert any(t.startswith("Added") for t in out["toasts"]), out
    # the button stays live while the request runs, so a double click sends it twice; depending on which answer
    # comes back last, the page ends on "This job is already in your list" although the job was just added
    posts = [c for c in window.calls if c[0] == "http" and c[2] == "/api/jobs/add"]
    assert len(posts) == 1, (posts, out)


@pytest.mark.xfail(strict=True, reason="H-UI-7: double-click Approve flashes the raw 'approved -> approved not allowed' error")
def test_h_ui_7_double_click_approve_shows_no_state_machine_error(window):
    add_job(window.env["db"], 1)
    out = window.run("/", """
      await until(() => typeof Q === 'object' && Q.review.length === 1);
      await page.dblclick('.bar button.go'); await wait(2500);
      return { toasts: await page.evaluate(() => window.__toasts || []) };""")
    assert any("Letter copied" in t for t in out["toasts"])
    posts = [c for c in window.calls if c[0] == "http" and c[2].endswith("/approve")]
    assert len(posts) == 1 and not any("not allowed" in t for t in out["toasts"]), (posts, out)


# ================================================================ guards (behaviour that works: keep it working)

def test_add_job_validation_messages(app_env):
    ad = "We are hiring an Endpoint engineer. " * 10
    cases = [({"text": ad}, "Give the job title."), ({"title": "X", "text": "short"}, "Paste the whole ad text"),
             ({"title": "X", "text": ad, "url": "javascript:alert(1)"}, "http:// or https://"),
             ({"title": "X", "text": ad, "url": "ftp://x"}, "http:// or https://"),
             ({"title": "X", "text": ad, "apply_email": "not-an-email"}, "email address")]
    for body, msg in cases:
        st, d = call(app_env, "POST", "/api/jobs/add", body)
        assert st == 400 and msg in d["detail"], (body, d)
    st, d = call(app_env, "POST", "/api/jobs/add", {"title": "Pasted", "text": ad, "url": "https://example.com/j"})
    assert st == 200
    st, d = call(app_env, "POST", "/api/jobs/add", {"title": "Pasted", "text": ad})
    assert st == 409


def test_tracker_stage_moves_and_refuses_unapplied(app_env):
    db = app_env["db"]
    jid = add_job(db, 1, "approved")
    st, d = call(app_env, "POST", f"/api/jobs/{jid}/stage", {"stage": "interview"})
    assert st == 409
    db.move(jid, "submitted", actor="jean", reason="test")
    for stage in ("interview", "offer", "withdrawn", "applied"):
        st, d = call(app_env, "POST", f"/api/jobs/{jid}/stage", {"stage": stage})
        assert st == 200 and db.job(jid)["status"] == stage


def test_every_page_loads_without_script_errors_en_es(window):
    add_job(window.env["db"], 1, title='<b>Bold</b> & <script>alert(1)</script> "Admin"', company="<img src=x onerror=alert(2)>")
    add_job(window.env["db"], 2, title="מהנדס מערכות — ünïcødé 日本語", company="Zürich Ärzte GmbH")
    add_job(window.env["db"], 3, "approved")
    out = window.run("/", """
      const res = {};
      for (const lang of ['en', 'es']) {
        for (const p of ['/', '/#waiting', '/#all', '/#tracker', '/#add', '/setup', '/configuration', '/report', '/stopping']) {
          await go(p); await wait(900);
          res[lang + p] = { jh: await page.evaluate(() => window.__jhErrors || []),
                            stuck: await page.evaluate(() => /Loading…|Cargando…/.test(document.body.innerText)),
                            injected: await page.evaluate(() => !!document.querySelector('#main script, img[src=x], h2 b')) };
        }
        await page.evaluate(() => fetch('/api/ui/lang', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ lang: 'es' }) }));
      }
      return res;""", timeout=150)
    bad = {k: v for k, v in out.items() if k != "_errors" and (v["jh"] or v["stuck"] or v["injected"])}
    assert not bad and not out["_errors"], (bad, out["_errors"])


def test_close_prompt_escape_cancels_and_choices_reach_the_bridge(window):
    from jobhunter.desktop.window import close_prompt_js
    out = window.run("/", f"""
      const js = {json.dumps(close_prompt_js('es'))};
      const shown = await page.evaluate(js);
      const text = await page.evaluate(() => document.getElementById('jh-close').innerText);
      await page.keyboard.press('Escape');
      const gone = await page.evaluate(() => !document.getElementById('jh-close'));
      await page.evaluate(js); await page.check('#jh-close-remember'); await page.click('#jh-close button >> nth=2');
      await wait(500);
      return {{ shown, text, gone }};""")
    assert out["shown"] is True and out["gone"] is True
    assert "Close Lock & Land?" not in out["text"]                 # Spanish prompt
    assert ("close_choice", "tray", True) in [tuple(c) for c in window.calls]


def test_report_screenshot_limits(window, tmp_path):
    import struct
    import zlib

    def png(path, pad=0):
        def ch(t, d):
            return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
        raw = b"".join(b"\x00" + bytes(30) for _ in range(10))
        path.write_bytes(b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", 10, 10, 8, 2, 0, 0, 0))
                         + ch(b"IDAT", zlib.compress(raw)) + ch(b"tEXt", b"pad\x00" + b"x" * pad) + ch(b"IEND", b""))
        return str(path)
    small = [png(tmp_path / f"s{k}.png") for k in range(4)]
    big = png(tmp_path / "big.png", 6 * 1024 * 1024)
    out = window.run("/report", f"""
      await until(() => document.querySelector('#file'));
      await page.setInputFiles('#file', {json.dumps(small)}); await wait(500);
      const four = await page.evaluate(() => SHOTS.length);
      await page.evaluate(() => {{ SHOTS = []; shots() }});
      await page.setInputFiles('#file', [{json.dumps(big)}]); await wait(500);
      return {{ four, big: await page.evaluate(() => SHOTS.length), msg: await page.evaluate(() => document.querySelector('#msg').innerText) }};""")
    assert out["four"] == 3 and out["big"] == 0 and "size limit" in out["msg"]
