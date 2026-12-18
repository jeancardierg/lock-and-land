"""Regression tests for "the towns in my commute radius never fill" (Jean, 17 Dec 2026, Phoenix, 0.7.0 RC3).

What was wrong (Phoenix log 17 Dec 00:49 to 01:01 Madrid: 10 presses of "Add the towns in this circle", 55 to 89 s
each, 8 errors): towns came from the Overpass API. Its main server dropped connections, the mirror answered
"200 OK" with an HTML error page, each of 3 tries could wait 40 s (a read timeout that restarts on every byte),
presses piled up behind one lock that was held while sleeping (so map tiles and place search slowed down too), and
nothing filled in unless you pressed the button. Plan: https://claude.ai/artifact/ShGHHQhCkGcHx1qYEvpKPg

Each test names what it guards and fails on the code before the fix."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest
import requests

from lock_and_land import geo

try:
    from lock_and_land import towns
except ImportError:  # before the fix there was no shipped town list: every test using it fails, as it should
    towns = None
from tests.test_regress_ui import app_env, call, window  # noqa: F401  (fixtures, helpers)

ROOT = Path(__file__).resolve().parents[1]
SETUP = ROOT / "lock_and_land" / "review" / "setup.html"
BCN = (41.387, 2.17)


class _Resp:
    status_code, text, content = 200, "", b""

    def raise_for_status(self):
        pass

    def json(self):
        raise ValueError("Expecting value: line 1 column 1 (char 0)")


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(geo, "_home", lambda: tmp_path)
    monkeypatch.setattr(geo, "_mem", None)
    monkeypatch.setattr(geo, "_last", {})
    return tmp_path


# ---------------------------------------------------------------- the lookup itself

def test_towns_work_when_overpass_drops_connections_and_its_mirror_sends_an_error_page(home, monkeypatch):
    """The exact Phoenix condition: main server resets, mirror says 200 with an HTML page. Was: GeoError."""
    def phoenix_17_dec(method, url, **kw):
        if "kumi" in url:
            return _Resp()  # 200 OK, body is "<html>... runtime error: open64 ... osm3s_osm_base"
        raise requests.ConnectionError("Connection reset by peer")
    monkeypatch.setattr(requests, "request", phoenix_17_dec)
    monkeypatch.setattr(geo.time, "sleep", lambda s: None)
    names = [t["name"] for t in geo.towns(*BCN, 20)]
    assert "L'Hospitalet de Llobregat" in names and "Badalona" in names


def test_towns_never_wait_on_a_slow_server(home, monkeypatch):
    """Was: up to 3 x 40 s plus pauses per press (55 to 89 s on Phoenix). Now a 100 km circle in well under 1 s."""
    def slow(*a, **k):
        time.sleep(2)
        raise requests.Timeout("read timed out")
    monkeypatch.setattr(requests, "request", slow)
    towns._load()  # the list loads once per app run (under a second); timed apart below
    t0 = time.perf_counter()
    found = geo.towns(*BCN, 100)
    assert time.perf_counter() - t0 < 0.5 and len(found) > 50


def test_town_list_loads_quickly():
    """The first lookup loads the shipped list; it must stay quick on a normal PC (budget 3 s, ~0.5 s measured)."""
    towns._rows = None
    t0 = time.perf_counter()
    towns._load()
    assert time.perf_counter() - t0 < 3.0 and len(towns._rows) > 200000


def test_big_circles_keep_towns_not_hamlets():
    """Beyond 25 km only places with 2,000+ people count, and never more than 300, nearest first."""
    t = towns.near(*BCN, 100)
    assert len(t) <= towns.LIMIT
    assert all(x["population"] >= towns.SMALL_TOWN for x in t if x["km"] > towns.VILLAGE_KM)
    assert [x["km"] for x in t] == sorted(x["km"] for x in t)
    small = towns.near(*BCN, 10)
    assert {"Badalona", "L'Hospitalet de Llobregat", "Esplugues de Llobregat"} <= {x["name"] for x in small}
    assert "Eixample" not in {x["name"] for x in towns.near(*BCN, 5)}  # city districts are left out


def test_other_names_are_kept_for_matching_ads(home):
    """The chips' other names still reach the ad matcher (town_aliases.json), as the Overpass names did."""
    geo.towns(*BCN, 15)
    al = geo.aliases()
    assert "Sant Cugat" in al.get("sant cugat del valles", [])


def test_a_wait_for_one_service_never_blocks_another(home, monkeypatch):
    """Was: geo._get slept while holding the shared lock, so map tiles waited ~5 s behind a town lookup."""
    monkeypatch.setattr(requests, "request", lambda *a, **k: _Resp())
    geo._last["photon"] = time.time() + 1.5  # photon's next slot is 1.5 s away
    th = threading.Thread(target=geo._get, args=("https://photon.example/api", "photon", 1.0))
    th.start()
    time.sleep(0.1)
    t0 = time.perf_counter()
    geo._get("https://tile.example/1/0/0.png", "tiles", 0.0)
    took = time.perf_counter() - t0
    th.join()
    assert took < 0.5, f"a tile waited {took:.1f} s behind a place search"


def test_ad_location_gives_a_distance_from_home():
    """Tags for fine searching: an ad's town gives km from home; other-language names and ties pick the near one."""
    assert 20 < towns.distance("Terrassa, Barcelona", BCN) < 27
    assert towns.distance("Sant Cugat (hybrid)", BCN) < 15
    assert towns.locate("Gerona", BCN)["name"] == "Girona"  # not Gerona in the Philippines
    assert towns.distance("Remote", BCN) is None and towns.distance("北京", BCN) is None  # other scripts: no match


def test_a_missing_town_list_says_what_to_do(home, monkeypatch, tmp_path):
    monkeypatch.setattr(towns, "DATA", tmp_path / "nope.tsv.gz")
    monkeypatch.setattr(towns, "_rows", None)
    with pytest.raises(geo.GeoError, match="Reinstall"):
        geo.towns(*BCN, 10)


# ---------------------------------------------------------------- shipped in every installer, with its credit

def test_installer_bundles_the_town_list():
    spec = (ROOT / "packaging" / "lock-and-land.spec").read_text(encoding="utf-8")
    assert '"geodata" / "places.tsv.gz"' in spec
    assert (ROOT / "lock_and_land" / "geodata" / "places.tsv.gz").stat().st_size > 1_000_000


def test_geonames_is_credited():
    assert "GeoNames" in (ROOT / "packaging" / "third_party_notices.py").read_text(encoding="utf-8")
    assert "GeoNames" in (ROOT / "README.md").read_text(encoding="utf-8")


def test_privacy_no_longer_lists_overpass():
    for f in ("PRIVACY.md", "PRIVACIDAD.md"):
        assert "Overpass" not in (ROOT / f).read_text(encoding="utf-8"), f


# ---------------------------------------------------------------- the page: fills by itself, one run at a time

def test_page_fills_by_itself_and_has_a_hard_time_limit():
    html = SETUP.read_text(encoding="utf-8")
    assert 'data-change="radiusDone"' in html and "autoTowns()" in html  # slider stop and home pick fill in
    assert "AbortController" in html and "15000" in html                 # never minutes again
    assert "b.disabled=true" in html and "my!==TSEQ" in html               # one run at a time, newest wins


def test_removed_towns_are_saved(app_env, tmp_path, monkeypatch):
    import shutil
    import yaml
    from lock_and_land import criteria
    shutil.copy2(ROOT / "config.example.yaml", tmp_path / "config.yaml")
    monkeypatch.setattr(criteria, "HOME", tmp_path)
    criteria.apply({"roles": "Sysadmin", "home_city": "Barcelona", "commute_towns": "Badalona",
                    "commute_removed": "Montgat, Badalona"}, tmp_path / "config.yaml")
    raw = yaml.safe_load((tmp_path / "config.yaml").read_text(encoding="utf-8"))
    assert raw["rules"]["commute_removed"] == ["Montgat"]  # a town you added back is no longer "removed"
    assert criteria.from_config(raw)["commute_removed"] == ["Montgat"]


def _page_with_home(monkeypatch, towns_=(), removed=()):
    from lock_and_land import criteria
    orig = criteria.from_config

    def fake(cfg=None):
        v = orig(cfg)
        v.update(home_city="Barcelona", home_geo={"lat": BCN[0], "lon": BCN[1], "km": 10},
                 commute_towns=list(towns_), commute_removed=list(removed))
        return v
    monkeypatch.setattr(criteria, "from_config", fake)


def test_browser_towns_fill_in_on_opening_without_a_press(window, monkeypatch):
    _page_with_home(monkeypatch)
    out = window.run("/setup", """
      await until(() => document.querySelector('#commute_towns') && document.querySelector('#commute_towns').value, null, 8000);
      return { towns: await page.inputValue('#commute_towns'), chips: await page.evaluate(() => document.querySelector('#pk_commute_towns').innerText) };""")
    assert "Badalona" in out["towns"] and "Barcelona" not in out["towns"].split(", "), out
    assert "km" in out["chips"] and "Within 10 km" in out["chips"], out


def test_browser_slider_stop_refills_and_removed_towns_stay_removed(window, monkeypatch):
    _page_with_home(monkeypatch, towns_=["Badalona"], removed=["Montgat"])
    out = window.run("/setup", """
      await until(() => typeof GEO !== 'undefined' && GEO && document.querySelector('#radius'));
      await page.evaluate(() => { const r = document.querySelector('#radius'); r.value = 20;
        r.dispatchEvent(new Event('input', {bubbles: true})); r.dispatchEvent(new Event('change', {bubbles: true})); });
      await until(() => document.querySelector('#commute_towns').value.includes('Sabadell'), null, 8000);
      return { towns: await page.inputValue('#commute_towns'), msg: await page.evaluate(() => document.querySelector('#mapmsg').textContent) };""")
    assert "Sabadell" in out["towns"] and "Montgat" not in out["towns"], out
    assert "Added" in out["msg"], out


def test_browser_quick_presses_run_once(window, monkeypatch):
    """Was: every press started its own 2-minute lookup (9 at once in the Phoenix log)."""
    _page_with_home(monkeypatch, towns_=["Badalona"])
    window.delay["/api/geo/towns"] = 0.8
    out = window.run("/setup", """
      await until(() => typeof GEO !== 'undefined' && GEO && document.querySelector('#townsbtn'));
      await wait(1500);
      await page.evaluate(() => { window.__n0 = 0; });
      const press = () => page.evaluate(() => document.querySelector('#townsbtn').click());
      await press();
      const disabled = await page.evaluate(() => document.querySelector('#townsbtn').disabled);
      await press(); await press();
      await until(() => !document.querySelector('#townsbtn').disabled, null, 8000);
      return { disabled };""")
    presses = [c for c in window.calls if c[0] == "http" and str(c[2]).startswith("/api/geo/towns")]
    assert out["disabled"] is True, out
    assert len(presses) <= 2, presses  # the opening distance lookup + one press


# ---------------------------------------------------------------- fine searching: a Distance filter in All jobs

def _jobs_around_barcelona(env):
    from tests.test_regress_ui import add_job
    env["cfg"].setdefault("rules", {})["home_geo"] = {"lat": BCN[0], "lon": BCN[1], "km": 30}
    db = env["db"]
    ids = {}
    for n, (loc, remote) in enumerate([("Terrassa, Barcelona", False), ("Madrid", False), ("Remote", True)], 1):
        ids[loc] = add_job(db, n, "scored", location=loc, remote=remote)
    return ids


def test_all_jobs_rows_say_how_far_from_home(app_env):
    _jobs_around_barcelona(app_env)
    st, d = call(app_env, "GET", "/api/jobs")
    assert st == 200
    km = {j["location"]: j["km"] for j in d["jobs"]}
    assert 20 < km["Terrassa, Barcelona"] < 27 and km["Madrid"] > 450 and km["Remote"] is None
    assert d["prefs"]["home_km"] == 30


def test_all_jobs_without_a_home_on_the_map_has_no_distances(app_env):
    from tests.test_regress_ui import add_job
    (app_env["cfg"].get("rules") or {}).pop("home_geo", None)
    add_job(app_env["db"], 1, "scored", location="Terrassa")
    st, d = call(app_env, "GET", "/api/jobs")
    assert d["jobs"][0]["km"] is None and d["prefs"]["home_km"] is None


def test_browser_distance_filter_keeps_near_and_remote_jobs(window):
    _jobs_around_barcelona(window.env)
    out = window.run("/#all", """
      await until(() => typeof J !== 'undefined' && J && J.length === 3 && document.querySelector('#fkm'), null, 15000);
      await page.selectOption('#fkm', 'r'); await wait(300);
      const near = await page.evaluate(() => [...document.querySelectorAll('#jl .jr .sub')].map(x => x.textContent));
      await page.selectOption('#fkm', '10'); await wait(300);
      const ten = await page.evaluate(() => document.querySelectorAll('#jl .jr').length);
      return { near, ten, saved: await page.evaluate(() => JSON.parse(localStorage.getItem('ll_filters')).km) };""")
    assert len(out["near"]) == 2 and any("Terrassa" in x and "km from home" in x for x in out["near"]), out
    assert not any("Madrid" in x for x in out["near"]), out
    assert out["ten"] == 1 and out["saved"] == "10", out  # only the remote job; the choice is kept for next time
