"""Free maps and place search for Job criteria: answers are cached, offline falls back to the cache, and saving a
map pick keeps the home point and radius."""
import shutil
import time
from pathlib import Path
from urllib.parse import urlsplit

import pytest
import requests
import yaml

from jobhunter import criteria, geo

ROOT = Path(__file__).resolve().parent.parent


class Resp:
    def __init__(self, data=None, content=b""):
        self.data, self.content = data, content

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(geo, "_home", lambda: tmp_path)
    monkeypatch.setattr(geo, "_mem", None)
    monkeypatch.setattr(geo, "_last", {})
    return tmp_path


def test_search_is_cached_and_works_offline_from_cache(home, monkeypatch):
    calls = []

    def fake(method, url, headers=None, **kw):
        calls.append((url, kw.get("params"), headers))
        return Resp({"features": [
            {"geometry": {"coordinates": [2.1686, 41.3874]},
             "properties": {"name": "Barcelona", "osm_value": "city", "state": "Catalonia", "country": "Spain"}},
            {"geometry": {"coordinates": [0, 0]}, "properties": {"name": "Barcelona Street", "osm_value": "street"}}]})
    monkeypatch.setattr(requests, "request", fake)
    r = geo.search("Barcel")
    assert r == [{"name": "Barcelona", "label": "Barcelona, Catalonia, Spain", "country": "Spain", "kind": "city",
                  "lat": 41.3874, "lon": 2.1686}]
    assert urlsplit(calls[0][0]).hostname == "photon.komoot.io" and "LockAndLand" in calls[0][2]["User-Agent"]
    monkeypatch.setattr(geo, "_mem", None)  # a fresh start reads the cache file

    def offline(*a, **k):
        raise requests.ConnectionError("offline")
    monkeypatch.setattr(requests, "request", offline)
    assert geo.search("barcel") == r and len(calls) == 1
    with pytest.raises(geo.GeoError):
        geo.search("Madrid")


def _no_network(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("towns must not use the network")
    monkeypatch.setattr(requests, "request", boom)


def test_towns_nearest_first_from_the_built_in_list(home, monkeypatch):
    _no_network(monkeypatch)
    t = geo.towns(41.3874, 2.1686, 20)
    names = [x["name"] for x in t]
    assert names[0] == "Barcelona" and "L'Hospitalet de Llobregat" in names and "Sabadell" in names
    assert [x["km"] for x in t] == sorted(x["km"] for x in t) and all(x["km"] <= 20 for x in t)
    assert not {"Eixample", "Gràcia", "el Raval"} & set(names)  # city districts aren't commuting towns
    hosp = next(x for x in t if x["name"] == "L'Hospitalet de Llobregat")
    assert hosp["population"] > 200000 and "l'Hospitalet" in hosp["alt"]
    assert "l'Hospitalet" in geo.aliases()["l hospitalet de llobregat"]  # ads that shorten the name still match


def test_towns_100_km_circle_answers_in_seconds_offline(home, monkeypatch):
    """Dec 2026: a 100 km circle around Ljubljana sat on "Finding towns in the circle..." for 7 minutes, then said
    the map service didn't answer (every public Overpass server was down or overloaded). The towns now come from
    the list that ships with the app: no network, and well under the 3 s budget even on a slow CI machine."""
    _no_network(monkeypatch)
    t0 = time.perf_counter()
    t = geo.towns(46.056, 14.506, 100)
    took = time.perf_counter() - t0
    names = [x["name"] for x in t]
    assert took < 3, f"town search took {took:.1f} s"
    assert names[0] == "Ljubljana" and {"Kranj", "Celje", "Novo Mesto"} <= set(names) and 50 < len(t) <= 300
    assert all(x["population"] >= 3000 for x in t)  # big circles: towns and cities, not every village
    assert any(x["population"] < 3000 for x in geo.towns(46.056, 14.506, 20))  # small circles keep villages


def test_towns_across_the_date_line(home, monkeypatch):
    _no_network(monkeypatch)
    assert "Suva" in [x["name"] for x in geo.towns(-18.14, 178.44, 30)]
    assert geo.towns(0.0, -179.99, 50) == []  # open ocean


def test_town_list_keeps_spellings_not_nicknames():
    import importlib.util
    spec = importlib.util.spec_from_file_location("make_towns", ROOT / "packaging" / "make_towns.py")
    mt = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mt)
    line = "\t".join(["3", "Barcelona", "Barcelona", "BCN,Barcelone,Barcino,Ile-de-France,Барселона", "41.38879",
                      "2.15899", "P", "PPLA", "ES", "", "56", "B", "", "", "1620343", "", "", "Europe/Madrid", "x"])
    district = line.replace("Barcelona", "Eixample").replace("PPLA", "PPLX")
    assert list(mt.rows([line, district])) == ["Barcelona\t41.389\t2.159\t1620343\tBarcelone"]


def test_towns_missing_list_says_so(home, monkeypatch):
    monkeypatch.setattr(geo, "Path", lambda *a: Path("/nonexistent/geo.py"))
    with pytest.raises(geo.GeoError, match="town list"):
        geo.towns(41.4, 2.2, 10)


def test_tiles_cached_and_bounded(home, monkeypatch):
    n = []
    monkeypatch.setattr(requests, "request", lambda *a, **k: n.append(1) or Resp(content=b"PNG"))
    assert geo.tile(5, 15, 12) == b"PNG" and geo.tile(5, 15, 12) == b"PNG" and len(n) == 1
    with pytest.raises(geo.GeoError):
        geo.tile(5, 40, 12)


def test_routes_and_static(monkeypatch):
    from fastapi.testclient import TestClient
    from jobhunter.review.app import app
    c = TestClient(app, base_url="http://localhost")
    assert c.get("/static/leaflet/leaflet.js").status_code == 200
    assert c.get("/static/%2e%2e/connections.py").status_code == 404
    monkeypatch.setattr(geo, "search", lambda q: [{"name": "Badalona"}])
    assert c.get("/api/geo/search?q=bada").json() == [{"name": "Badalona"}]

    def down(*a):
        raise geo.GeoError("Couldn't reach the free map service")
    monkeypatch.setattr(geo, "towns", down)
    assert c.get("/api/geo/towns?lat=41&lon=2&km=10").status_code == 503


def test_saving_a_map_pick(tmp_path, monkeypatch):
    shutil.copy2(ROOT / "config.example.yaml", tmp_path / "config.yaml")
    monkeypatch.setattr(criteria, "HOME", tmp_path)
    criteria.apply({"roles": "Materials engineer", "home_city": "Sabadell", "commute_towns": "Terrassa, Barcelona",
                    "home_geo": {"lat": 41.54321, "lon": 2.1, "km": 500}}, tmp_path / "config.yaml")
    raw = yaml.safe_load((tmp_path / "config.yaml").read_text(encoding="utf-8"))
    assert raw["rules"]["home_geo"] == {"lat": 41.5432, "lon": 2.1, "km": 150}
    assert raw["rules"]["home_cities"] == ["sabadell", "terrassa", "barcelona"]
    v = criteria.from_config(raw)
    assert v["home_geo"]["km"] == 150 and "Spanish" in v["language_options"] and "EU" in v["region_options"]
