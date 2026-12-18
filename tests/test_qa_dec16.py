"""Regression tests for the High and Medium findings of the 0.7.0 hands-on QA on Phoenix (15-16 Dec 2026).

Test report findings are T1..T12 (https://claude.ai/artifact/2oegF7yLM9dN1kVFoMu9L9), stability report findings S1..S21
(https://claude.ai/artifact/8HFGaY6fY7kuYPAdxxqB8r). Each test names its finding and fails on the code before the fix.
Jean's rule: every confirmation box opens in the foreground, on top of all apps."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REVIEW = ROOT / "lock_and_land" / "review"


# ---------------------------------------------------------------- S6, S18: native boxes open in front of the window

def _win_capture(monkeypatch):
    from lock_and_land.desktop import confirm
    got = {}
    monkeypatch.setenv("LOCK_AND_LAND_DESKTOP", "1")
    monkeypatch.setattr(confirm, "_plat", lambda: "win32")
    monkeypatch.setattr(confirm, "active", lambda: True)
    monkeypatch.setattr(confirm, "WINDOW_PID", lambda: 4242)
    monkeypatch.setattr(confirm, "_find_hwnd", lambda pid: 9001 if pid == 4242 else 0)
    monkeypatch.setattr(confirm, "_bring_front", lambda h: got.setdefault("front", h))

    def show(text, flags, timeout_s, owner):
        got.update(text=text, flags=flags, owner=owner, timeout=timeout_s)
        return confirm.IDYES
    monkeypatch.setattr(confirm, "_win_show", show)
    return confirm, got


def test_s6_recovery_key_box_is_owned_by_the_window_and_topmost(monkeypatch):
    confirm, got = _win_capture(monkeypatch)
    assert confirm.ask("Show the database recovery key on screen?") is True
    assert got["owner"] == 9001  # owned by the app window: Windows keeps it above the window
    assert got["flags"] & 0x10000 and got["flags"] & 0x40000  # MB_SETFOREGROUND | MB_TOPMOST
    assert got["front"] == 9001


def test_s18_close_ollama_box_is_owned_by_the_window_and_topmost(monkeypatch):
    confirm, got = _win_capture(monkeypatch)
    assert confirm.choose("Close Ollama too?") is True
    assert got["owner"] == 9001
    assert got["flags"] & 0x10000 and got["flags"] & 0x40000


def test_s18_box_stands_alone_when_no_window_is_open(monkeypatch):
    confirm, got = _win_capture(monkeypatch)
    monkeypatch.setattr(confirm, "WINDOW_PID", lambda: None)
    confirm.choose("Close Ollama too?")
    assert got["owner"] == 0 and got["flags"] & 0x40000


def test_s6_tray_tells_confirm_the_window_process():
    src = (ROOT / "lock_and_land" / "desktop" / "app.py").read_text(encoding="utf-8")
    assert "confirm.WINDOW_PID = self.win.pid" in src
    from lock_and_land.desktop.window import WindowManager
    wm = WindowManager(Path("."))
    assert wm.pid() is None


def test_s6_window_lets_the_tray_take_the_foreground(monkeypatch, tmp_path):
    """The window is the foreground app when you click: it must hand the foreground on to the tray's box."""
    from lock_and_land.desktop import ipc, window
    calls = []
    monkeypatch.setattr(window, "allow_tray_front", lambda: calls.append("allow") or True)
    monkeypatch.setattr(ipc, "call", lambda *a, **k: {"ok": True, "status": 200, "headers": {}, "body": ""})
    b = window.Bridge(tmp_path)
    b.http("POST", "/api/connections/recovery-key", {}, "")
    assert calls == ["allow"]
    b.http("GET", "/api/jobs", {}, "")
    assert calls == ["allow"]  # plain reads don't
    b._quit()
    assert calls == ["allow", "allow"]


def test_s6_mac_dialog_activates_first(monkeypatch):
    from lock_and_land.desktop import confirm
    scripts = []
    monkeypatch.setattr(confirm, "_plat", lambda: "darwin")
    monkeypatch.setattr(confirm, "_linux", lambda: False)
    monkeypatch.setattr(confirm, "active", lambda: True)

    class R:
        returncode, stdout = 0, "button returned:Allow"
    monkeypatch.setattr(confirm.subprocess, "run", lambda argv, **k: scripts.append(argv[2]) or R())
    confirm.ask("Q?")
    confirm.choose("Q?")
    assert all(s.startswith("activate\n") for s in scripts) and len(scripts) == 2


def test_s6_timeout_says_so(monkeypatch):
    from fastapi import HTTPException

    from lock_and_land.desktop import confirm
    clock = iter([0.0, 500.0])
    monkeypatch.setattr(confirm, "ask", lambda *a, **k: False)
    import time as _time
    monkeypatch.setattr(_time, "monotonic", lambda: next(clock))
    with pytest.raises(HTTPException) as e:
        confirm.require("Show the database recovery key on screen?")
    assert "in time" in e.value.detail


def test_s6_recovery_key_error_stays_on_the_page():
    html = (REVIEW / "connections.html").read_text(encoding="utf-8")
    fn = html[html.index("async function showKey"):html.index("async function exportBackup")]
    assert "catch(e){$('#keyout').innerHTML" in fn


# ---------------------------------------------------------------- T12, S19: the app's own question box

def test_s19_no_page_uses_the_browser_confirm_box():
    for name in ("connections.html", "index.html", "setup.html", "report.html"):
        html = (REVIEW / name).read_text(encoding="utf-8")
        assert not re.search(r"(?<![\w.])confirm\(", html), name


def test_s19_cv_fill_question_comes_first():
    html = (REVIEW / "setup.html").read_text(encoding="utf-8")
    assert "llAsk('⟦Replace them with what the CV says?⟧',{detail:msg,yes:'⟦Replace⟧',no:'⟦Keep mine⟧'" in html


def test_t12_every_page_has_the_app_question_box():
    from lock_and_land.review import pages
    pages.theme_block.cache_clear()
    for name in ("connections.html", "index.html", "setup.html", "report.html"):
        assert "window.llAsk=" in pages.render(name, "en"), name


# ---------------------------------------------------------------- S1: reopen right after Minimise to tray

class _Proc:
    def __init__(self, exits_after: float | None):
        import time
        self.t0, self.after, self.pid = time.monotonic(), exits_after, 77

    def poll(self):
        import time
        if self.after is not None and time.monotonic() - self.t0 >= self.after:
            return 0
        return None

    def wait(self, t):
        import time
        time.sleep(self.after or 0)


def test_s1_reopen_while_the_old_window_is_closing_opens_a_new_one(tmp_path, monkeypatch):
    from lock_and_land.desktop.window import WindowManager
    wm = WindowManager(tmp_path)
    spawned = []
    monkeypatch.setattr(wm, "_spawn", lambda p: (spawned.append(p), wm.cmd.unlink(missing_ok=True)))
    wm.proc = _Proc(exits_after=0.3)  # the closing window: never reads window.cmd, gone 0.3 s later
    assert wm.open("/") == "shown"
    wm._ensure_taken(wm.proc, "/")  # what the hand-off thread does
    assert spawned == ["/"]


def test_s1_live_window_takes_the_request_and_nothing_new_starts(tmp_path, monkeypatch):
    import threading

    from lock_and_land.desktop.window import WindowManager, take
    wm = WindowManager(tmp_path)
    spawned = []
    monkeypatch.setattr(wm, "_spawn", lambda p: spawned.append(p))
    monkeypatch.setattr(threading, "Thread", lambda *a, **k: type("T", (), {"start": lambda self: None})())
    wm.proc = _Proc(exits_after=None)
    wm.open("/")
    assert take(wm.cmd)  # the window read it
    wm._ensure_taken(wm.proc, "/")
    assert spawned == []


def test_s1_closing_window_stops_reading_requests(tmp_path):
    from lock_and_land.desktop import window
    b = window.Bridge(tmp_path)
    b._closing_ok = True
    cmd = tmp_path / "window.cmd"
    window.post(cmd, {"path": "/"})
    import threading
    t = threading.Thread(target=window._watch, args=(object(), b, cmd), daemon=True)
    t.start()
    t.join(3)
    assert not t.is_alive() and cmd.exists()  # left for the next window


def test_s1_remembered_tray_close_marks_the_window_closing(tmp_path):
    from lock_and_land.desktop import window
    window.write_pref(tmp_path, window.CLOSE_KEY, "tray")
    b = window.Bridge(tmp_path)
    assert b._on_closing() is True and b._closing_ok is True


# ---------------------------------------------------------------- S7: Ollama back on at launch

def test_s7_launch_starts_a_local_ollama_that_is_not_running(monkeypatch):
    from lock_and_land import llm, tasks
    from lock_and_land.desktop.app import Tray
    started = []
    monkeypatch.setattr(llm, "reachable", lambda cfg: False)
    monkeypatch.setattr(tasks, "_autostart_ollama", lambda cfg: started.append(1) or True)
    t = Tray()
    monkeypatch.setattr(t.stop_evt, "wait", lambda s: False)
    t._start_ollama()
    assert started == [1]


def test_s7_launch_leaves_a_running_ollama_alone(monkeypatch):
    from lock_and_land import llm, tasks
    from lock_and_land.desktop.app import Tray
    monkeypatch.setattr(llm, "reachable", lambda cfg: True)
    monkeypatch.setattr(tasks, "_autostart_ollama", lambda cfg: pytest.fail("already running"))
    t = Tray()
    monkeypatch.setattr(t.stop_evt, "wait", lambda s: False)
    t._start_ollama()


def test_s7_tray_starts_the_ollama_check_at_launch():
    src = (ROOT / "lock_and_land" / "desktop" / "app.py").read_text(encoding="utf-8")
    assert 'target=self._start_ollama, name="ollama-start"' in src


# ---------------------------------------------------------------- T1: never left running as administrator

def test_t1_elevated_start_hands_over_to_explorer(tmp_path):
    from lock_and_land.desktop import elevation
    spawned = []
    assert elevation.relaunch_unelevated("C:/app/LockAndLand.exe", tmp_path / "m", admin=lambda: True,
                                         spawn=spawned.append) is True
    assert spawned == [["C:/app/LockAndLand.exe"]]


def test_t1_no_loop_when_explorer_is_elevated_too(tmp_path):
    from lock_and_land.desktop import elevation
    m = tmp_path / "m"
    assert elevation.relaunch_unelevated("x", m, admin=lambda: True, spawn=lambda a: None) is True
    assert elevation.relaunch_unelevated("x", m, admin=lambda: True,
                                         spawn=lambda a: pytest.fail("looped")) is False


def test_t1_normal_user_start_carries_on(tmp_path):
    from lock_and_land.desktop import elevation
    assert elevation.relaunch_unelevated("x", tmp_path / "m", admin=lambda: False,
                                         spawn=lambda a: pytest.fail("not elevated")) is False


def test_t1_installer_starts_the_app_as_the_signed_in_user():
    iss = (ROOT / "packaging" / "lock-and-land.iss").read_text(encoding="utf-8")
    run = iss[iss.index("[Run]"):iss.index("[UninstallRun]")]
    lines = [ln for ln in run.splitlines() if ln.startswith("Filename:")]
    assert lines and all("runasoriginaluser" in ln for ln in lines)


def test_t1_app_start_checks_for_admin_rights():
    src = (ROOT / "lock_and_land" / "desktop" / "app.py").read_text(encoding="utf-8")
    assert "elevation.relaunch_unelevated(sys.executable)" in src


# ---------------------------------------------------------------- T2: All jobs never shows a live review card

def test_t2_all_jobs_tab_clears_the_review_card_before_loading():
    html = (REVIEW / "index.html").read_text(encoding="utf-8")
    fn = html[html.index("function tab(v)"):html.index("function letterHtml")]
    assert "if(v==='all'){renderAll();if(!J)loadJobs()}" in fn
    ra = html[html.index("function renderAll()"):]
    assert ra.startswith("function renderAll(){const m=$('#main');$('#bar').innerHTML='';if(!J){m.innerHTML=")


def test_t2_approve_only_acts_on_the_review_tab():
    html = (REVIEW / "index.html").read_text(encoding="utf-8")
    assert "async function approve(extra={}){if(approve.on||view!=='review')return;" in html


from tests.test_regress_ui import add_job, app_env, call, window  # noqa: E402,F401  (fixtures, helpers)


def test_t2_browser_all_jobs_hides_the_action_bar_at_once(window):
    add_job(window.env["db"], 1)
    window.delay["/api/jobs"] = 2.5  # a slow list: the old code kept the review card live meanwhile
    out = window.run("/", """
      await until(() => typeof Q === 'object' && Q.review.length === 1);
      await page.click('#t-all'); await wait(300);
      return { bar: await page.evaluate(() => document.querySelector('#bar').innerText.trim()),
               approve: await page.evaluate(() => !!document.querySelector('#bar button')) };""")
    assert out["bar"] == "" and out["approve"] is False, out


def test_s19_browser_app_question_box_answers(window):
    out = window.run("/configuration", """
      await until(() => window.llAsk);
      const p1 = page.evaluate(() => llAsk('Q?', {yes: 'Go'}));
      await until(() => document.querySelector('#ll-ask-yes')); await page.click('#ll-ask-yes');
      const p2 = page.evaluate(() => llAsk('Q?'));
      await until(() => document.querySelector('#ll-ask-no')); await page.keyboard.press('Escape');
      return { yes: await p1, esc: await p2, left: await page.evaluate(() => !!document.querySelector('#ll-ask')) };""")
    assert out["yes"] is True and out["esc"] is False and out["left"] is False, out


# ---------------------------------------------------------------- T3: unsaved Job criteria changes

def test_t3_browser_leaving_job_criteria_with_changes_asks(window):
    out = window.run("/setup", """
      await until(() => document.querySelector('#roles') && typeof SNAP0 !== 'undefined' && SNAP0 !== null);
      await page.fill('#roles', 'Endpoint Engineer\\nSomething new');
      await page.evaluate(() => { llGo('/'); });
      await until(() => document.querySelector('#ll-ask'));
      const q = await page.evaluate(() => document.querySelector('#ll-ask-q').textContent);
      await page.click('#ll-ask-no'); await wait(400);
      return { q, still: await page.evaluate(() => !!document.querySelector('#roles')),
               value: await page.inputValue('#roles') };""")
    assert "Save your changes" in out["q"], out
    assert out["still"] and "Something new" in out["value"], out


def test_t3_browser_leaving_without_changes_does_not_ask(window):
    out = window.run("/setup", """
      await until(() => document.querySelector('#roles') && typeof SNAP0 !== 'undefined' && SNAP0 !== null);
      await wait(800);
      return { dirty: await page.evaluate(() => dirty()) };""")
    assert out["dirty"] is False, out


# ---------------------------------------------------------------- T5: Unix time instead of a date

@pytest.mark.parametrize("v", [1796097326, "1796097326", 1796097326000, "1796097326000"])
def test_t5_unix_time_becomes_a_date(v):
    from lock_and_land.sources.base import iso_date
    assert iso_date(v).startswith("2026-12-01")


def test_t5_dates_are_left_alone():
    from lock_and_land.sources.base import iso_date
    assert iso_date("2026-12-05T10:00:00Z") == "2026-12-05T10:00:00Z" and iso_date(None) == ""


def test_t5_stored_and_listed_as_a_date(tmp_path):
    from lock_and_land.db import DB
    from lock_and_land.review.app import iso_date
    db = DB(tmp_path / "d.db")
    db.upsert_job({"source": "x", "external_id": "1", "title": "Senior Infrastructure Solutions Engineer",
                   "company": "planetlabs", "url": "https://x", "posted_at": 1796097326})
    assert db.conn.execute("SELECT posted_at FROM jobs").fetchone()[0].startswith("2026-12-01")
    assert iso_date("1796097326")[:10] == "2026-12-01"  # rows stored before the fix are shown as a date too


# ---------------------------------------------------------------- T6, T11: one header, one row

def test_t6_every_page_has_the_same_tabs():
    from lock_and_land.review import pages
    want = [label for _k, _h, label in pages.NAV_ITEMS]
    for name in ("index.html", "connections.html", "setup.html", "report.html"):
        raw = (REVIEW / name).read_text(encoding="utf-8")
        assert re.search(r"<!--ll:nav:\w+-->", raw), name
        html = pages.render(name, "en")
        navs = re.findall(r'<nav class="jhnav".*?</nav>', html, re.S)
        assert len(navs) == 1, name
        labels = re.findall(r">([^<>]+)</(?:a|button)>", navs[0])
        assert labels == [x.strip("⟦⟧") for x in want], (name, labels)


def test_t6_current_page_is_marked():
    from lock_and_land.review import pages
    html = pages.render("setup.html", "en")
    assert '<a id="t-setup" href="/setup" class="on" aria-current="page">Job criteria</a>' in html
    assert '<button id="t-all" data-click="tab"' in pages.render("index.html", "en")


@pytest.mark.parametrize("path", ["/", "/setup", "/configuration", "/report"])
def test_t11_browser_spanish_header_is_one_row_at_the_default_size(window, path):
    window.prefs["ll_lang"] = "es"
    set_es = window.env["prefs"]
    set_es.write_text(json.dumps({"ll_lang": "es"}), encoding="utf-8")
    out = window.run(path, """
      await page.setViewportSize({ width: 1266, height: 853 }); await wait(600);
      return await page.evaluate(() => { const h = document.querySelector('body>header'), n = h.querySelector('nav.jhnav');
        const tops = [...h.children].filter(e => e !== n && e.offsetParent !== null).map(e => Math.round(e.getBoundingClientRect().top + e.offsetHeight / 2));
        return { height: h.offsetHeight, rows: new Set(tops.map(t => Math.round(t / 24))).size, nav: n.offsetHeight,
                 hidden: n.scrollWidth - n.clientWidth, lang: document.documentElement.lang } });""")
    assert out["lang"] == "es", out
    assert out["height"] < 110 and out["rows"] == 1 and out["nav"] < 45, out  # was three rows
    assert out["hidden"] <= 2, out  # every tab visible at the default window size


# ---------------------------------------------------------------- T7: Add a job shows the problem at the field

def test_t7_browser_add_a_job_marks_and_focuses_the_bad_field(window):
    out = window.run("/#add", """
      await until(() => document.querySelector('#a-title'));
      await page.click('.addf .btn.go'); await wait(300);
      const first = await page.evaluate(() => ({ focus: document.activeElement.id, inv: document.querySelector('#a-title').getAttribute('aria-invalid'),
        msg: (document.querySelector('#a-title-err') || {}).textContent }));
      await page.fill('#a-title', 'Endpoint Engineer'); await page.fill('#a-url', 'notaurl'); await page.fill('#a-email', 'notanemail');
      await page.fill('#a-text', 'An ad'); await page.click('.addf .btn.go'); await wait(300);
      const second = await page.evaluate(() => ({ focus: document.activeElement.id, errs: [...document.querySelectorAll('.addf .ferr')].map(e => e.id) }));
      return { first, second };""")
    assert out["first"] == {"focus": "a-title", "inv": "true", "msg": "Give the job title."}, out
    assert out["second"]["focus"] == "a-url" and out["second"]["errs"] == ["a-url-err", "a-email-err"], out
    assert not any(c[0] == "http" and "/api/jobs/add" in str(c[2]) for c in window.calls)


# ---------------------------------------------------------------- T8: Report a problem checks the form first

def test_t8_browser_report_says_the_title_is_missing_at_once(window):
    window.delay["/api/report/preview"] = 5  # what collecting device details cost on Phoenix
    out = window.run("/report", """
      await until(() => document.querySelector('#title') && document.querySelector('#go'));
      const x0 = await page.evaluate(() => document.querySelector('#go').getBoundingClientRect().left);
      const t0 = Date.now(); await page.click('#go'); await wait(200);
      return { ms: Date.now() - t0, msg: await page.evaluate(() => document.querySelector('#msg').textContent),
               err: await page.evaluate(() => (document.querySelector('#title-err') || {}).textContent),
               focus: await page.evaluate(() => document.activeElement.id),
               moved: Math.abs(await page.evaluate(() => document.querySelector('#go').getBoundingClientRect().left) - x0) };""")
    assert out["msg"] == "Give the report a short title." and out["err"] == out["msg"], out
    assert out["ms"] < 2000 and out["focus"] == "title", out
    assert out["moved"] < 2, out  # the button stays where it was
    assert not any(c[0] == "http" and "/api/report/preview" in str(c[2]) for c in window.calls)


# ---------------------------------------------------------------- S9: fit scores tell jobs apart

def test_s9_partial_must_haves_never_score_100():
    from lock_and_land.scoring import calibrate
    assert calibrate(100, 10, 0.67, ["Ping Identity"], "mid", ["mid"]) < 85  # Joko: 67% of must-haves


def test_s9_senior_role_for_a_mid_level_search_is_a_stretch():
    from lock_and_land.scoring import calibrate
    assert calibrate(100, 10, 1.0, [], "senior", ["mid"]) <= 88
    assert calibrate(100, 10, 1.0, [], "lead", ["mid"]) <= 76


def test_s9_a_real_fit_can_still_score_100():
    from lock_and_land.scoring import calibrate
    assert calibrate(98, 4, 1.0, [], "mid", ["mid"]) >= 95


def test_s9_top_fourteen_spread_out():
    from lock_and_land.scoring import calibrate, title_level
    jobs = [("Senior IAM Engineer", 0.8, ["SailPoint"]), ("Client Platform Engineer", 0.75, ["macOS"]),
            ("Senior Identity Engineer", 1.0, []), ("Ping Identity Consultant", 0.6, ["Ping"]),
            ("IT Operations Manager", 0.67, ["budget"]), ("Técnico N3 Intune con Inglés Alto", 1.0, []),
            ("Senior Systems Administrator", 0.5, ["AWS", "Terraform"]), ("IAM Analyst", 0.9, []),
            ("Endpoint Engineer", 1.0, []), ("Workplace Engineer", 0.85, []), ("IT Lead", 0.7, ["budget"]),
            ("Okta Administrator", 1.0, []), ("Intune Engineer", 0.95, []), ("Security Engineer", 0.6, ["SIEM"])]
    scores = [calibrate(100, 10, cov, gaps, title_level(t), ["mid"]) for t, cov, gaps in jobs]
    assert scores.count(100) <= 4 and len(set(scores)) >= 7, scores  # was 13 of 14 at 100


def test_s9_title_level():
    from lock_and_land.scoring import title_level
    assert title_level("Senior IAM Engineer") == "senior" and title_level("IT Operations Manager") == "lead"
    assert title_level("Técnico N3 Intune") == "senior" and title_level("Endpoint Engineer") == "unknown"


def test_s9_stored_scores_are_recalibrated_once(tmp_path):
    from lock_and_land import pipeline
    from lock_and_land.db import DB
    db = DB(tmp_path / "d.db")
    db.upsert_job({"source": "x", "external_id": "1", "title": "Senior IAM Engineer", "company": "Wave", "url": "https://x",
                   "description": "Remote EU"})
    jid = db.conn.execute("SELECT id FROM jobs").fetchone()[0]
    db.update_job(jid, score=100, score_reasons={"llm_score": 100, "keyword_bonus": 10, "coverage": 0.7,
                                                 "gaps": ["SailPoint"], "reasons": ["Candidate has Okta"]})
    cfg = {"targets": {"seniority": ["mid"]}, "profile": {}, "rules": {}}
    assert pipeline.recalibrate_scores(db, cfg, marker=tmp_path / "m") == 1
    score, d = db.conn.execute("SELECT score, score_reasons FROM jobs").fetchone()
    assert score < 80 and json.loads(d)["calibrated"] == pipeline.CALIBRATION
    assert pipeline.recalibrate_scores(db, cfg, marker=tmp_path / "m") == 0  # once


def test_s9_pipeline_scores_through_calibrate():
    src = (ROOT / "lock_and_land" / "pipeline.py").read_text(encoding="utf-8")
    assert "final = scoring.calibrate(" in src
    assert "pipeline.recalibrate_scores(db, cfg)" in (ROOT / "lock_and_land" / "tasks.py").read_text(encoding="utf-8")


# ---------------------------------------------------------------- T9, S10: the AI's notes

def test_t9_notes_say_you_not_the_candidate():
    from lock_and_land.scoring import you_voice
    assert you_voice("Candidate has extensive experience with Okta") == "You have extensive experience with Okta"
    assert you_voice("The candidate's Intune work matches") == "Your Intune work matches"
    assert you_voice("Strong match for the candidate") == "Strong match for you"


def test_t9_stored_notes_are_shown_as_you():
    from lock_and_land.review.app import _voiced
    assert _voiced({"reasons": ["Candidate has Okta"], "red_flags": ["The candidate lacks Ping"]}) == \
        {"reasons": ["You have Okta"], "red_flags": ["You lack Ping"]}


def test_t9_checker_line_is_translated_with_a_real_plural():
    from lock_and_land.i18n.display import tx
    assert tx("the checker removed 1 sentence(s) that the facts don't support", "es") == \
        "el verificador quitó 1 frase que tus datos no respaldan"
    assert tx("the checker removed 2 sentences that the facts don't support", "es").endswith("2 frases que tus datos no respaldan")
    src = (ROOT / "lock_and_land" / "grounding.py").read_text(encoding="utf-8")
    assert "sentence(s)" not in src


def test_t9_score_prompt_asks_for_you():
    from lock_and_land.scoring import system_prompt
    assert "never \"the\ncandidate\"" in system_prompt({})


def _prof():
    from lock_and_land import master
    return master.load()


def test_s10_language_you_speak_is_not_a_gap():
    from lock_and_land.scoring import language_met
    p = _prof()  # the sample profile: English and Spanish native
    assert language_met("High English level (B2/C1)", p) and language_met("Nivel alto de inglés", p)
    assert not language_met("Fluent German", p) and not language_met("Microsoft Intune", p)


def test_s10_retrieval_does_not_list_english_as_missing(monkeypatch):
    from lock_and_land import grounding
    from lock_and_land.schemas import JobFacts

    class Store:
        def search(self, reqs, docs, k=3):
            return [[] for _ in reqs]
    jf = JobFacts(requirements_must=["High English level (B2/C1)", "Ping Identity"])
    ret = grounding.retrieve({}, _prof(), {"title": "Técnico N3 Intune", "description": ""}, jf, Store())
    assert ret.gaps == ["Ping Identity"]


def test_s10_reasons_naming_a_tool_you_never_used_are_dropped():
    from lock_and_land.scoring import check_notes
    p = _prof()
    out = check_notes(["Candidate's skills in SailPoint IdentityIQ match", "You rolled out Okta SSO"], p, "reasons")
    assert out == ["You rolled out Okta SSO"]
    flags = check_notes(["You don't have: High English level (B2/C1)", "No Ping Identity experience"], p, "red_flags")
    assert flags == ["No Ping Identity experience"]


# ---------------------------------------------------------------- S11: letters only claim what the facts back

def test_s11_broad_expertise_claims_need_the_facts():
    from lock_and_land import validate
    from lock_and_land.schemas import Sentence
    p = _prof()
    for text in ("I led delivery of the Microsoft Intune rollout, demonstrating my advanced knowledge of security frameworks.",
                 "I led delivery of the Microsoft Intune rollout and autonomously led incident response for critical systems."):
        h = validate.validate_letter([Sentence(kind="claim", text=text, fact_ids=["F-INTUNE-01"])], p, "en", (0, 999)).hard
        assert any("is not in the cited facts" in x for x in h), text
    h = validate.validate_letter([Sentence(kind="motivation", text="I have experience with monitoring and alerting systems.",
                                           fact_ids=[])], p, "en", (0, 999)).hard
    assert any("without citing a fact" in x for x in h)


def test_s11_doubted_sentences_are_taken_out_before_review():
    from lock_and_land import grounding, validate
    from lock_and_land.schemas import Letter
    p = _prof()
    letter = Letter.model_validate({"subject": "s", "p1": [{"kind": "motivation", "text": "I would like to apply for this role.", "fact_ids": []}],
        "p2": [{"kind": "claim", "text": "I led delivery of the Microsoft Intune and Windows Autopilot rollout for ~90 Windows devices.", "fact_ids": ["F-INTUNE-01"]},
               {"kind": "claim", "text": "I rolled out Okta SSO and MFA company-wide.", "fact_ids": ["F-OKTA-01"]},
               {"kind": "claim", "text": "I resolved ~900 tickets with a 3.9-hour median.", "fact_ids": ["F-SVC-01"]}],
        "p3": [{"kind": "logistics", "text": "I am in Barcelona.", "fact_ids": []}]})
    rep = validate.validate_letter(letter.sentences(), p, "en", (0, 999))
    rep.soft.append("sentence 3: checker doubts it: company-wide is not in the fact")
    new, r = grounding.drop_doubted(letter, rep, p, "en", (0, 999), "")
    assert "Okta" not in " ".join(x.text for x in new.sentences())
    assert any("checker removed 1 sentence that" in x for x in r.soft)


def test_s11_approve_asks_first_when_the_checker_doubts_a_sentence(app_env):
    from tests.test_regress_ui import add_job as _add
    jid = _add(app_env["db"], 1)
    app_env["db"].conn.execute("UPDATE applications SET validation_json=? WHERE job_id=?",
                               (json.dumps({"score": 80, "hard": [], "soft": ["sentence 2: checker doubts it: x"]}), jid))
    app_env["db"].conn.commit()
    st, d = call(app_env, "POST", f"/api/jobs/{jid}/approve", {})
    assert st == 200 and "checker doubts 1 sentence" in d["confirm"] and d["override"] is True, d


# ---------------------------------------------------------------- S12: letters open on why, at full length

def test_s12_a_letter_that_starts_with_a_cv_bullet_gets_an_opening():
    from lock_and_land import grounding
    from lock_and_land.schemas import Letter
    letter = Letter.model_validate({"subject": "s", "p1": [{"kind": "claim", "text": "I rolled out Okta SSO and MFA company-wide.", "fact_ids": ["F-OKTA-01"]}],
                                    "p2": [], "p3": []})
    grounding.ensure_opening(letter, {"company": "IRIUM"}, "es")
    assert letter.p1[0].kind == "motivation" and "IRIUM" in letter.p1[0].text


def test_s12_short_letter_is_written_again(monkeypatch):
    from lock_and_land import grounding
    from lock_and_land.schemas import Letter
    short = Letter.model_validate({"subject": "s", "p1": [{"kind": "motivation", "text": "Hi.", "fact_ids": []}], "p2": [], "p3": []})
    assert grounding.too_short(short, (150, 240))
    src = (ROOT / "lock_and_land" / "grounding.py").read_text(encoding="utf-8")
    assert "if rep.ok and not short:" in src


# ---------------------------------------------------------------- S17: Fill from your CV

JEAN_LIKE_CV = """Sam Example
IT Helpdesk Technician
Barcelona, Spain | sam@example.com
Summary: 7 years in corporate IT. Looking for a Systems Administrator or Endpoint Engineer role.
Experience
IT Helpdesk Technician, Titan OS, Barcelona 2025 - present
IT Support Professional, ERNI (Swiss software engineering), Barcelona 2019 - 2024
Skills: Okta, Microsoft Intune, Jamf
"""


def test_s17_cv_fill_keeps_only_job_titles(monkeypatch):
    from lock_and_land import cv_criteria, llm
    monkeypatch.setattr(llm, "ollama_ok", lambda cfg: True)
    monkeypatch.setattr(llm, "structured", lambda *a, **k: {
        "full_name": "Sam Example", "current_title": "IT Helpdesk Technician",
        "job_titles": ["IT Helpdesk Technician, Titan OS, Barcelona",
                       "IT Support Professional, ERNI (Swiss software engineering), Barcelona", "Barcelona", "Titan OS"],
        "target_titles": ["Systems Administrator", "Endpoint Engineer"],
        "skills": ["Okta"], "city": "Barcelona", "country": "Spain", "languages": [], "years_experience": 7})
    v = cv_criteria.extract(JEAN_LIKE_CV, {})["values"]
    assert v["roles"] == ["Systems Administrator", "Endpoint Engineer", "IT Helpdesk Technician", "IT Support Professional"]
    assert v["primary"] == "Systems Administrator"  # the role you're looking for, not your current one
    for bad in ("titan", "barcelona", "erni", "swiss", "software", "engineering"):
        assert bad not in [w.lower() for w in v["title_words"]], (bad, v["title_words"])


def test_s17_current_job_is_never_the_main_target_by_default(monkeypatch):
    from lock_and_land import cv_criteria, llm
    monkeypatch.setattr(llm, "ollama_ok", lambda cfg: False)
    v = cv_criteria.extract(JEAN_LIKE_CV, {})["values"]
    assert v["primary"] == ""


def test_s17_clean_role():
    from lock_and_land.cv_criteria import clean_role
    assert clean_role("IT Support Professional, ERNI (Swiss software engineering), Barcelona") == "IT Support Professional"
    assert clean_role("Barcelona", ["Barcelona"]) == "" and clean_role("Titan OS") == ""
    assert clean_role("Técnico de sistemas, NTT Europe") == "Técnico de sistemas"
    assert clean_role("Técnico en sistemas microinformáticos") == "Técnico en sistemas microinformáticos"


def test_s17_fill_keeps_the_seniority_you_ticked():
    html = (REVIEW / "setup.html").read_text(encoding="utf-8")
    assert "if(k==='seniority'&&cur!=='')continue;" in html


# ---------------------------------------------------------------- S15: a Tracker stage change keeps the date

def test_s15_stage_change_keeps_the_applied_date(app_env):
    db = app_env["db"]
    jid = add_job(db, 1, state="approved")
    db.move(jid, "submitted", reason="test")
    db.conn.execute("UPDATE job_events SET at='2026-12-05T10:00:00+00:00' WHERE job_id=?", (jid,))
    db.conn.commit()
    assert call(app_env, "POST", f"/api/jobs/{jid}/stage", {"stage": "interview"})[0] == 200
    assert call(app_env, "POST", f"/api/jobs/{jid}/stage", {"stage": "withdrawn"})[0] == 200
    st, d = call(app_env, "GET", "/api/tracker")
    row = next(r for r in d["jobs"] if r["id"] == jid)
    assert row["applied"] == "2026-12-05" and row["changed"] != "2026-12-05", row


def test_s15_tracker_shows_the_applied_date():
    html = (REVIEW / "index.html").read_text(encoding="utf-8")
    assert "${esc(j.applied)}</small></div>" in html


# ---------------------------------------------------------------- S20, S2: All jobs left open

def test_s20_unchanged_job_list_is_not_rebuilt(app_env, monkeypatch):
    from lock_and_land.review import app as rv
    rv._JOBS_CACHE.clear()
    add_job(app_env["db"], 1)
    built = []
    real = rv._all_jobs
    monkeypatch.setattr(rv, "_all_jobs", lambda: built.append(1) or real())
    r1 = app_env["disp"].request("GET", "/api/jobs")
    tag = dict(r1["headers"]).get("etag") or dict((k.lower(), v) for k, v in r1["headers"]).get("etag")
    r2 = app_env["disp"].request("GET", "/api/jobs", {"if-none-match": tag})
    assert r2["status"] == 304 and len(built) == 1  # was rebuilt every 30 s
    app_env["db"].update_job(app_env["db"].conn.execute("SELECT id FROM jobs").fetchone()[0], score=12)
    r3 = app_env["disp"].request("GET", "/api/jobs", {"if-none-match": tag})
    assert r3["status"] == 200 and len(built) == 2  # a change is still seen


def test_s20_all_jobs_stops_refreshing_when_idle():
    html = (REVIEW / "index.html").read_text(encoding="utf-8")
    assert "if(view==='all'&&Date.now()-LAST_ACT<IDLE_MS)loadJobs();" in html


# ---------------------------------------------------------------- S21: the recruiter check has a time limit

def test_s21_recruiter_check_stops_when_its_time_is_up(monkeypatch):
    from lock_and_land import recruiters
    t = {"now": 0.0}
    done = []

    class DB:
        def msgs(self, states):
            return [{"id": i} for i in range(10)]

    def one(db, cfg, cv, m):
        done.append(m["id"])
        t["now"] += 40  # a slow local AI
        return 1
    monkeypatch.setattr(recruiters, "_classify_and_draft_one", one)
    n = recruiters.classify_and_draft(DB(), {}, "cv", budget_s=90, clock=lambda: t["now"])
    assert n == 3 and done == [0, 1, 2]


def test_s21_background_run_uses_the_limit():
    src = (ROOT / "lock_and_land" / "tasks.py").read_text(encoding="utf-8")
    assert "budget_s=recruiters.BUDGET_S" in src


# ---------------------------------------------------------------- T10: the letter editor ends above the action bar

def test_t10_browser_editor_ends_above_the_action_bar(window):
    jid = add_job(window.env["db"], 1)
    many = [f"You have done thing number {k} that this ad asks for, in a long sentence" for k in range(8)]
    window.env["db"].update_job(jid, score_reasons={"reasons": many, "red_flags": many[:4], "gaps": []})  # a tall card
    out = window.run("/", """
      await page.setViewportSize({ width: 1266, height: 853 });
      await until(() => typeof Q === 'object' && Q.review.length === 1 && document.querySelector('#bar button'));
      await page.evaluate(() => startEdit()); await wait(600);
      return await page.evaluate(() => ({ ed: document.querySelector('#ed').getBoundingClientRect().bottom,
                                         top: document.querySelector('#ed').getBoundingClientRect().top,
                                         head: document.querySelector('body>header').getBoundingClientRect().bottom,
                                         bar: document.querySelector('#bar').getBoundingClientRect().top,
                                         h: document.querySelector('#ed').offsetHeight }));""")
    # the whole editor, resize corner included, is in view between the header and the action bar
    assert out["top"] >= out["head"] - 1 and out["ed"] <= out["bar"] + 1 and out["h"] >= 200, out


# ---------------------------------------------------------------- S3: reopening keeps your place

def test_s3_browser_reopen_comes_back_to_the_same_job(window):
    for n in range(1, 6):
        add_job(window.env["db"], n)
    out = window.run("/", """
      await until(() => typeof Q === 'object' && Q.review.length === 5 && document.querySelector('#bar button'));
      for (let k = 0; k < 3; k++) { await page.click('.bar button:has-text("Next")'); await wait(250) }
      const before = await page.evaluate(() => Q.review[i].id);
      await go('/'); await wait(1500);
      await until(() => typeof Q === 'object' && Q.review.length === 5);
      await wait(500);
      return { before, after: await page.evaluate(() => Q.review[i].id) };""")
    assert out["after"] == out["before"], out


# ---------------------------------------------------------------- T12: styled controls

def test_t12_file_picker_dropdowns_and_numbers_use_the_app_style():
    css = (REVIEW / "static" / "theme" / "theme.css").read_text(encoding="utf-8")
    assert "input[type=file]::file-selector-button{" in css and ":where(select){" in css
    assert ":where(input[type=number]){" in css


# ---------------------------------------------------------------- S8: Quit doesn't sit for minutes on a question

def test_s8_close_ollama_question_waits_at_most_45_seconds(monkeypatch):
    from lock_and_land import hardware
    from lock_and_land.desktop import confirm
    from lock_and_land.desktop.app import Tray
    got = {}
    monkeypatch.setattr(hardware, "ollama_running", lambda host, timeout=1.5: True)
    monkeypatch.setattr(confirm, "choose", lambda q, d="", yes="Yes", no="No", timeout_s=120: got.update(t=timeout_s) or False)
    t = Tray()
    monkeypatch.setattr(t, "_ollama_host", lambda: "http://127.0.0.1:11434")
    assert t._ask_close_ollama() is False
    assert got["t"] <= 45  # was 120 s with the box hidden behind the window


def test_s22_clean_role_no_slow_regex_on_long_spaces():
    """CodeQL py/polynomial-redos: clean_role must stay fast on many spaces."""
    import time
    from lock_and_land import cv_criteria
    assert r"\s*" not in cv_criteria.ROLE_CUT.pattern
    t = time.monotonic()
    cv_criteria.clean_role("Engineer" + " " * 50000 + "x")
    assert time.monotonic() - t < 0.5
    assert cv_criteria.clean_role("Systems Administrator , Acme") == "Systems Administrator"
    assert cv_criteria.clean_role("IT Engineer - Acme 2021") == "IT Engineer"
