"""Regression tests for the findings of the 16 Dec 2026 retest of 0.7.0 @ 2c9439d on Phoenix (R1..R6).

Report: https://claude.ai/artifact/2oegF7yLM9dN1kVFoMu9L9 (retest section). Each test names its finding and fails on
the code before the fix."""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from tests.test_regress_ui import add_job, app_env, call, window  # noqa: F401  (fixtures, helpers)

ROOT = Path(__file__).resolve().parents[1]
REVIEW = ROOT / "lock_and_land" / "review"


# ---------------------------------------------------------------- R1: one header, with the stats, on every page

@pytest.mark.parametrize("page", ["index.html", "setup.html", "report.html", "connections.html"])
def test_r1_every_page_header_has_the_stats_line_before_the_buttons(page):
    from lock_and_land.review import pages
    html = pages.render(page, "en")
    head = html[html.index("<header"):html.index("</header>")]
    assert 'id="stat"' in head, page
    assert head.index('id="stat"') < head.index('id="ll-theme"'), page  # ES and theme go right of the stats
    assert 'id="home"' not in head and "margin-left:auto" not in head  # no data folder, no pushed-apart buttons


def test_r1_other_pages_link_the_waiting_tab_by_id():
    from lock_and_land.review import pages
    html = pages.render("setup.html", "en")
    assert '<a id="t-waiting" href="/#waiting"' in html and '<a id="t-recruiters"' in html


def test_r1_header_stats_endpoint_counts_without_cards(app_env):
    db = app_env["db"]
    add_job(db, 1)
    add_job(db, 2)
    add_job(db, 3, state="approved")
    st, d = call(app_env, "GET", "/api/header")
    assert st == 200, d
    assert d["review_n"] == 2 and d["waiting_n"] == 1 and "daily_cap" in d and "review" not in d


@pytest.mark.parametrize("path", ["/setup", "/report", "/configuration"])
def test_r1_browser_header_matches_the_review_page(window, path):
    out = window.run(path, """
      await page.setViewportSize({ width: 1266, height: 853 });
      await until(() => document.querySelector('#stat') && document.querySelector('#stat').textContent.length > 0);
      return await page.evaluate(() => { const r = e => e.getBoundingClientRect();
        const stat = document.querySelector('#stat'), lang = document.querySelector('#ll-lang'), h1 = document.querySelector('header h1');
        return { stat: stat.textContent, wait: document.querySelector('#t-waiting').textContent,
                 langRight: r(lang).left > r(stat).left && r(lang).left > window.innerWidth / 2, h1: r(h1).right } });""")
    assert "to review" in out["stat"] and "sent today" in out["stat"], out
    assert "(" in out["wait"], out  # Waiting for you (n), as on the review page
    assert out["langRight"], out  # ES sits on the right, not beside the logo


# ---------------------------------------------------------------- R2: letters written before the new checks

def _letter_job(db, n, text, soft):
    jid = add_job(db, n)
    app = db.application(jid)
    db.update_application(app["id"], letter_text=text, validation_json={"ok": True, "hard": [], "soft": soft})
    return jid


LONG = " ".join(["word"] * 170)


def test_r2_old_doubted_or_short_letters_are_rewritten_once(app_env, tmp_path):
    from lock_and_land import pipeline
    db, cfg = app_env["db"], {"grounding": {"words": [150, 240]}}
    doubted = _letter_job(db, 1, LONG, ["sentence 4: checker doubts it: autonomously led incident response"])
    short = _letter_job(db, 2, " ".join(["word"] * 110), [])
    fine = _letter_job(db, 3, LONG, [])
    seen = []
    m = tmp_path / "letters.json"
    assert pipeline.recheck_letters(db, cfg, limit=5, marker=m, gen=seen.append) == 2
    assert sorted(seen) == sorted([doubted, short]) and fine not in seen
    assert pipeline.recheck_letters(db, cfg, limit=5, marker=m, gen=seen.append) == 0  # once
    assert json.loads(m.read_text())["finished"] is True


def test_r2_rewrites_a_few_per_tick(app_env, tmp_path):
    from lock_and_land import pipeline
    db, cfg = app_env["db"], {}
    for n in range(1, 6):
        _letter_job(db, n, "short", [])
    seen, m = [], tmp_path / "l.json"
    assert pipeline.recheck_letters(db, cfg, limit=2, marker=m, gen=seen.append) == 2
    assert pipeline.recheck_letters(db, cfg, limit=2, marker=m, gen=seen.append) == 2
    assert pipeline.recheck_letters(db, cfg, limit=2, marker=m, gen=seen.append) == 1
    assert len(set(seen)) == 5


def test_r2_a_failed_rewrite_keeps_the_letter_you_had(app_env, monkeypatch):
    from lock_and_land import pipeline
    db = app_env["db"]
    jid = _letter_job(db, 1, "short", [])
    old = db.application(jid)["id"]
    notes = db.job(jid)["notes"]

    def blocked(db_, cfg_, job_id, actor="system"):
        db_.move(job_id, "generated", reason="generating")
        db_.add_application(job_id, {"lang": "en", "letter_json": {}, "text": "bad", "validation": {"ok": False}})
        db_.move(job_id, "failed", reason="validator blocked all attempts", notes='{"x": 1}')
        return "failed"
    monkeypatch.setattr(pipeline, "generate", blocked)
    assert pipeline._rewrite_keeping_old(db, {}, jid) == "needs_review"
    assert db.application(jid)["id"] == old and db.job(jid)["notes"] == notes


def test_r2_tick_runs_the_letter_recheck():
    src = (ROOT / "lock_and_land" / "tasks.py").read_text(encoding="utf-8")
    assert "pipeline.recheck_letters(db, cfg)" in src


# ---------------------------------------------------------------- R3: the build's commit in Configuration > Updates

def test_r3_build_stamp_is_read_back(tmp_path, monkeypatch):
    import importlib.util
    spec = importlib.util.spec_from_file_location("stamp_build", ROOT / "packaging" / "stamp_build.py")
    stamp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(stamp)
    monkeypatch.setenv("GITHUB_SHA", "2c9439d117a08ad089057acab5ad22bebf91ad5a")
    out = tmp_path / "_build.py"
    assert stamp.main(out) == "2c9439d"
    assert 'COMMIT = "2c9439d"' in out.read_text()
    monkeypatch.setenv("GITHUB_SHA", "not a sha; rm -rf")
    monkeypatch.setattr(stamp.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(OSError()))
    assert stamp.commit() == ""


def test_r3_updates_status_and_page_show_the_commit(monkeypatch):
    import sys
    import types
    from lock_and_land import updater
    monkeypatch.setitem(sys.modules, "lock_and_land._build", types.SimpleNamespace(COMMIT="2c9439d"))
    assert updater.build_commit() == "2c9439d"
    assert '"commit": build_commit()' in (ROOT / "lock_and_land" / "updater.py").read_text(encoding="utf-8")
    assert "u.commit" in (REVIEW / "connections.html").read_text(encoding="utf-8")
    for f in ("build_windows.ps1", "build_mac.sh", "build_linux.sh"):
        assert "stamp_build.py" in (ROOT / "packaging" / f).read_text(encoding="utf-8"), f


# ---------------------------------------------------------------- R4: the open card's notes translate first

def test_r4_notes_on_screen_go_in_a_small_first_batch():
    from lock_and_land.i18n import ai_text
    w = ai_text._Worker()
    w.thread = type("T", (), {"is_alive": lambda self: True})()  # no real thread in the test
    w.add([f"background {i}" for i in range(30)], "es", urgent=False)
    w.add(["on screen 1", "on screen 2"], "es")
    code, part = w._next()
    assert part == ["on screen 1", "on screen 2"]  # not a batch of 10 behind the prewarm
    code, part = w._next()
    assert len(part) == ai_text.BATCH and part[0] == "background 0"


def test_r4_prewarm_queues_behind_the_page():
    src = (ROOT / "lock_and_land" / "i18n" / "ai_text.py").read_text(encoding="utf-8")
    assert "localize(db, notes, code, urgent=False)" in src
    assert "load(true)},3000)" in (REVIEW / "index.html").read_text(encoding="utf-8")


# ---------------------------------------------------------------- R5: older Low findings

class _Ev:
    def __init__(self):
        self.h = []

    def __iadd__(self, f):
        self.h.append(f)
        return self

    def fire(self):
        for f in self.h:
            f()


def test_r5_window_remembers_maximised(tmp_path):
    from lock_and_land.desktop import window as w
    win = type("W", (), {})()
    win.events = type("E", (), {"maximized": _Ev(), "restored": _Ev()})()
    w.remember_maximized(win, tmp_path)
    win.events.maximized.fire()
    assert w.opens_maximized(w.read_prefs(tmp_path))
    win.events.restored.fire()
    assert not w.opens_maximized(w.read_prefs(tmp_path))
    assert "maximized=opens_maximized(prefs)" in (ROOT / "lock_and_land" / "desktop" / "window.py").read_text(encoding="utf-8")


def test_r5_title_bar_follows_light_and_dark():
    import ctypes
    from lock_and_land.desktop import window as w
    got = []

    class Dwm:
        def DwmSetWindowAttribute(self, hwnd, attr, ref, size):
            got.append((hwnd, attr, ctypes.cast(ref, ctypes.POINTER(ctypes.c_int)).contents.value))
            return 0

    class U32:
        def SetWindowPos(self, *a):
            got.append("repaint")
    assert w.title_bar_dark(77, False, Dwm(), U32()) and got[0] == (77, 20, 0) and got[1] == "repaint"
    assert w.title_bar_dark(77, True, Dwm(), U32()) and got[2] == (77, 20, 1)
    assert not w.title_bar_dark(0, True, Dwm(), U32())


def test_r5_theme_choice_repaints_the_title_bar(tmp_path):
    from lock_and_land.desktop import window as w
    b = w.Bridge(tmp_path)
    hit = []
    b._title_bar = lambda: hit.append(1)
    b.pref(w.THEME_KEY, "light")
    b.pref("other", "x")
    assert hit == [1]


def test_r5_browser_file_picker_follows_the_language(window):
    window.env["prefs"].write_text(json.dumps({"ll_lang": "es"}), encoding="utf-8")
    out = window.run("/report", """
      await until(() => document.querySelector('#what'));
      await page.evaluate(() => { const i = document.createElement('input'); i.type = 'file'; i.id = 'probe'; document.body.appendChild(i) });
      await until(() => document.querySelector('.ll-pick'));
      return await page.evaluate(() => ({ btn: document.querySelector('#probe').previousElementSibling.textContent,
        name: document.querySelector('#probe').nextElementSibling.textContent }));""")
    assert out["btn"] == "Elegir archivo" and out["name"] == "Ningún archivo elegido", out


def test_r5_recovery_steps_drop_the_missing_button_once_saved():
    src = (REVIEW / "connections.html").read_text(encoding="utf-8")
    assert "...(S.recovery_saved?[]:['⟦Press <b>I\\'ve saved it</b>.⟧'])" in src


# ---------------------------------------------------------------- R6: the install line is safe on a second run

def _line():
    import importlib.util
    spec = importlib.util.spec_from_file_location("tbl", ROOT / "packaging" / "test_build_line.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_r6_install_line_empties_the_folder_and_stops_on_a_failed_download():
    m = _line()
    s = m.line(49736615723, r"C:\Users\someone\QA", "0.7.0", "rc")
    assert '$d="C:\\Users\\someone\\QA\\LockAndLand-0.7.0-rc"' in s
    assert s.index("Remove-Item $d -Recurse -Force") < s.index("gh run download")
    assert "$ok=($LASTEXITCODE -eq 0)" in s and "if (-not $ok -or -not $exe)" in s
    assert s.count("nothing installed") == 2
    with pytest.raises(ValueError):
        m.line(1, 'C:\\x"; Remove-Item C:\\ ;"')



# ---------------------------------------------------------------- RC build: parallel tray clicks on Windows

def test_rc_pause_toggle_retries_a_file_windows_has_open(tmp_path, monkeypatch):
    """Release-candidate run 49762590525: overlapping Pause clicks on Windows raised PermissionError(13, 'Access is
    denied') because one click removed the pause file while another was writing it."""
    from lock_and_land.desktop import app
    f = tmp_path / "paused"
    real = Path.write_text
    left = {"n": 2}

    def busy(self, *a, **k):
        if self == f and left["n"]:
            left["n"] -= 1
            raise PermissionError(13, "Access is denied")
        return real(self, *a, **k)
    monkeypatch.setattr(Path, "write_text", busy)
    assert app.toggle_pause_file(f, f.exists) is True and f.exists()
    assert app.toggle_pause_file(f, f.exists) is False and not f.exists()


def test_rc_pause_toggles_never_overlap(tmp_path):
    import threading
    from lock_and_land.desktop import app
    f, inside, worst = tmp_path / "paused", [0], [0]

    def is_paused():
        inside[0] += 1
        worst[0] = max(worst[0], inside[0])
        time.sleep(0.002)
        inside[0] -= 1
        return f.exists()
    ths = [threading.Thread(target=lambda: [app.toggle_pause_file(f, is_paused) for _ in range(20)]) for _ in range(4)]
    [t.start() for t in ths]
    [t.join(20) for t in ths]
    assert worst[0] == 1 and not f.exists()  # 80 toggles: back to not paused, one at a time
