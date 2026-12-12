"""All jobs filters are saved between visits (window prefs, key jh_filters). These cover the gaps found on 12 Dec 2026:
a saved source that no longer has jobs kept filtering while the dropdown said "All sources", and a tag chip added by
a newer version started switched off for people who had saved filters. Runs in a real Chromium like the app window
(see test_regress_ui); skips when node + Playwright are missing."""
from __future__ import annotations

import json

from tests.test_regress_ui import add_job, app_env, window  # noqa: F401  (fixtures)

ALL = """await page.click('#t-all'); await until(() => document.querySelector('#jl .jr'));"""


def _saved(window) -> dict:
    return json.loads(window.prefs.get("jh_filters") or "{}")


def test_saved_source_with_no_jobs_left_stops_filtering(window):
    for n in range(1, 4):
        add_job(window.env["db"], n, "scored")
    window.prefs["jh_filters"] = json.dumps({"src": "gone-board"})   # saved earlier, that board has no jobs now
    out = window.run("/", ALL + """
      return { rows: await page.$$eval('#jl .jr', r => r.length), shown: await page.$eval('#fsrc', s => s.value),
               src: await page.evaluate(() => F.src) };""")
    assert out["rows"] == 3, out
    assert out["shown"] == "" and out["src"] == "", out
    assert _saved(window).get("src") == "", "the stale source should be dropped from the saved filters"


def test_saved_source_that_still_has_jobs_is_kept(window):
    for n in range(1, 3):
        add_job(window.env["db"], n, "scored")
    window.prefs["jh_filters"] = json.dumps({"src": "uitest"})
    out = window.run("/", ALL + """return { shown: await page.$eval('#fsrc', s => s.value) };""")
    assert out["shown"] == "uitest", out


def test_tag_chip_added_by_a_newer_version_starts_on(window):
    add_job(window.env["db"], 1, "scored")
    # saved by a version that had no fixed_term chip; the user had switched ETT off
    window.prefs["jh_filters"] = json.dumps({"kinds": ["consultancy", "recruiter", "freelance", "none"],
                                             "seen": {"kinds": ["ett", "consultancy", "recruiter", "freelance", "none"]}})
    out = window.run("/", ALL + """return { kinds: await page.evaluate(() => F.kinds),
      on: await page.$$eval('.chipf[data-k].on', c => c.map(x => x.dataset.k)) };""")
    assert "fixed_term" in out["kinds"] and "fixed_term" in out["on"], out
    assert "ett" not in out["kinds"], "a chip the user switched off must stay off"


def test_tag_chip_switched_off_after_it_appeared_stays_off(window):
    add_job(window.env["db"], 1, "scored")
    out = window.run("/", ALL + """
      await page.click('.chipf[data-k="fixed_term"]'); await wait(300);
      return { kinds: await page.evaluate(() => F.kinds) };""")
    assert "fixed_term" not in out["kinds"]
    saved = _saved(window)
    assert "fixed_term" not in saved["kinds"] and "fixed_term" in saved["seen"]["kinds"], saved


def test_damaged_saved_values_fall_back_to_defaults(window):
    add_job(window.env["db"], 1, "scored")
    window.prefs["jh_filters"] = json.dumps({"group": "nope", "sort": "nope", "kinds": "x", "modes": ["remote", "hybrid", "onsite", "unknown", "bogus"]})
    out = window.run("/", ALL + """return await page.evaluate(() => ({ group: F.group, sort: F.sort, kinds: F.kinds, modes: F.modes }));""")
    assert out["group"] == "active" and out["sort"] == "best", out
    assert "ett" in out["kinds"] and out["modes"] == ["remote", "hybrid", "onsite", "unknown"], out


def test_note_says_filters_are_saved_and_reset_clears_them(window):
    for n in range(1, 4):
        add_job(window.env["db"], n, "scored")
    out = window.run("/", ALL + """
      const note0 = await page.$eval('#fcount', e => e.textContent);
      await page.fill('#fq', 'Engineer 2'); await wait(300);
      const note1 = await page.$eval('#fcount', e => e.textContent), rows1 = await page.$$eval('#jl .jr', r => r.length);
      await page.click('#fcount button'); await until(() => document.querySelectorAll('#jl .jr').length === 3);
      return { note0, note1, rows1, q: await page.$eval('#fq', e => e.value), note2: await page.$eval('#fcount', e => e.textContent) };""")
    assert "saved" not in out["note0"].lower(), out          # nothing set: no note
    assert out["rows1"] == 1 and "Filters saved" in out["note1"], out
    assert out["q"] == "" and "saved" not in out["note2"].lower(), out
    assert _saved(window)["q"] == ""
