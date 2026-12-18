"""Free maps and place search for Job criteria: answers are cached, offline falls back to the cache, and saving a
map pick keeps the home point and radius."""
import shutil
from pathlib import Path
from urllib.parse import urlsplit

import pytest
import requests
import yaml

from lock_and_land import criteria, geo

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


def test_towns_nearest_first(home, monkeypatch):
    monkeypatch.setattr(requests, "request", lambda *a, **k: pytest.fail("the town list needs no network"))
    t = geo.towns(41.3874, 2.1686, 20)
    names = [x["name"] for x in t]
    assert names[:2] == ["Barcelona", "Sant Adrià de Besòs"] and "Sabadell" in names
    assert [x["km"] for x in t] == sorted(x["km"] for x in t)
    sab = next(x for x in t if x["name"] == "Sabadell")
    assert 17 < sab["km"] < 20 and sab["population"] > 200000


def test_tiles_cached_and_bounded(home, monkeypatch):
    n = []
    monkeypatch.setattr(requests, "request", lambda *a, **k: n.append(1) or Resp(content=b"PNG"))
    assert geo.tile(5, 15, 12) == b"PNG" and geo.tile(5, 15, 12) == b"PNG" and len(n) == 1
    with pytest.raises(geo.GeoError):
        geo.tile(5, 40, 12)


def test_routes_and_static(monkeypatch):
    from fastapi.testclient import TestClient
    from lock_and_land.review.app import app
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
