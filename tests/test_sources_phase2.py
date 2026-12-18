"""Phase 2 national sources: Get on Board (LATAM), USAJOBS (US), NAV (Norway); Jooble keys per country."""
import pytest

from lock_and_land.sources import getonbrd, nav, select, usajobs

NOW = 1795639175  # 2026-11-..., from a real Get on Board answer


def gob_item(id_, countries, modality="fully_remote", remote=True, comp_cc="CL", title="Backend Developer"):
    return {"id": id_, "type": "job", "attributes": {
        "title": title, "description_headline": "Requerimientos", "description": "<ul><li>Python</li></ul>",
        "remote": remote, "remote_modality": modality, "countries": countries, "published_at": NOW,
        "company": {"data": {"id": "acme", "type": "company", "attributes": {"name": "Acme", "country": comp_cc}}}},
        "links": {"public_url": f"https://www.getonbrd.com/jobs/{id_}"}}


def cfg(country, reloc=(), rules=None, **src):
    return {"profile": {"country": country}, "targets": {"relocation_countries": list(reloc)},
            "search": {"queries": ["developer"], "title_any": ["developer"], "max_age_days": 3650},
            "sources": {k: {"enabled": True, "min_hours_between": 0, **src} for k in ("getonbrd", "usajobs", "nav")}}


def test_getonbrd_parse_and_filter(monkeypatch):
    items = [gob_item("a", ["Remote"]), gob_item("b", ["Chile"], "no_remote", False),
             gob_item("c", ["Mexico"], "no_remote", False), gob_item("d", ["Remote"], "remote_local", True),
             gob_item("e", ["Chile"], title="Chef")]
    monkeypatch.setattr(getonbrd, "get_json", lambda *a, **k: {"data": items, "meta": {"total_pages": 1}})
    j = getonbrd.parse_job(items[0])
    assert j["company"] == "Acme" and j["remote"] and j["url"].endswith("/a") and "Python" in j["description"]
    assert j["posted_at"].startswith("2026-")
    mx = [x["external_id"] for x in getonbrd.fetch(cfg("MX"))]
    assert mx == ["a", "c", "d"]  # fully remote, a job in Mexico, remote within LATAM; not on-site in Chile
    es = [x["external_id"] for x in getonbrd.fetch(cfg("ES", reloc=["Chile"]))]
    assert es == ["a", "b", "d"]  # fully remote, and Chile (on-site or remote within Chile) as you would move there


def test_usajobs(monkeypatch):
    from lock_and_land import secrets
    with pytest.raises(RuntimeError):
        list(usajobs.fetch(cfg("US")))
    secrets.set("USAJOBS_API_KEY", "k" * 20)
    secrets.set("USAJOBS_EMAIL", "tester@example.com")
    seen = {}

    def fake(url, params=None, headers=None):
        seen.update(headers)
        return {"SearchResult": {"SearchResultItems": [{"MatchedObjectId": "123", "MatchedObjectDescriptor": {
            "PositionTitle": "IT Specialist", "OrganizationName": "NASA", "PositionLocationDisplay": "Houston, Texas",
            "PositionURI": "https://www.usajobs.gov/job/123", "PublicationStartDate": "2026-11-20T00:00:00",
            "QualificationSummary": "Q", "UserArea": {"Details": {"JobSummary": "<p>Run servers</p>",
                                                                   "RemoteIndicator": True}}}}]}}
    monkeypatch.setattr(usajobs, "get_json", fake)
    jobs = list(usajobs.fetch(cfg("US")))
    assert seen["User-Agent"] == "tester@example.com" and seen["Authorization-Key"] == "k" * 20
    assert jobs[0]["remote"] and jobs[0]["location"].startswith("Remote, Houston") and jobs[0]["company"] == "NASA"
    secrets.delete("USAJOBS_API_KEY")
    secrets.delete("USAJOBS_EMAIL")


class R:
    def __init__(self, code, body=None, text=""):
        self.status_code, self._b, self.text = code, body, text

    def json(self):
        return self._b

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


def entry(uid, status="ACTIVE", title="Backend Developer"):
    return {"id": uid, "url": f"/api/v1/feedentry/{uid}", "title": title,
            "_feed_entry": {"uuid": uid, "status": status, "title": title, "businessName": "B", "municipal": "OSLO"}}


def test_nav_feed_public_token_and_rotation(monkeypatch, tmp_path):
    monkeypatch.setattr(nav, "DATA", tmp_path)
    calls = []
    pages = {"/api/v1/feed?last=true": {"id": "p1", "items": [entry("u1"), entry("u2"), entry("u3", title="Kokk")],
                              "next_url": "/api/v1/feed/p2"},
             "/api/v1/feed/p2": {"id": "p2", "items": [entry("u2", "INACTIVE")], "next_url": None}}
    tokens = iter(["old-token", "new-token"])

    def get(url, headers=None, timeout=None):
        calls.append((url, headers.get("Authorization"), headers.get("If-Modified-Since")))
        if url == nav.TOKEN_URL:
            return R(200, text=f'Public token: "eyJ{next(tokens)}.abc.def"')
        if headers["Authorization"] == "Bearer eyJold-token.abc.def":
            return R(401)
        path = url.replace(nav.BASE, "")
        if path.startswith("/api/v1/feedentry/"):
            uid = path.rsplit("/", 1)[1]
            return R(200, {"uuid": uid, "status": "ACTIVE", "ad_content": {
                "title": "Backend Developer", "description": "<p>Python, hjemmekontor mulig</p>",
                "published": "2026-11-27T20:29:46+01:00", "employer": {"name": "Fly AS"},
                "workLocations": [{"city": "OSLO", "municipal": "OSLO"}]}})
        return R(200, pages[path])
    monkeypatch.setattr(nav.requests, "get", get)
    jobs = list(nav.fetch(cfg("NO")))
    assert [j["external_id"] for j in jobs] == ["u1"]  # u2 went inactive, u3 doesn't match the title words
    j = jobs[0]
    assert j["url"] == "https://arbeidsplassen.nav.no/stillinger/stilling/u1" and j["remote"]
    assert j["location"] == "OSLO, Norway" and j["company"] == "Fly AS"
    assert calls[1][0].endswith("?last=true")  # the first run starts at the newest page
    assert (tmp_path / nav.STATE).read_text().count('"p2"') == 1  # and remembers where it got to
    calls.clear()
    list(nav.fetch(cfg("NO")))
    assert any(c[0].endswith("/api/v1/feed/p2") for c in calls)  # the next run carries on from there
    assert any(c[1] == "Bearer eyJnew-token.abc.def" for c in calls)  # fetched the rotated token and retried


def test_selection_for_new_sources():
    assert select.suggest(cfg("CL"), lambda n: False)["getonbrd"]["on"]
    assert select.suggest(cfg("US"), lambda n: True)["usajobs"]["on"]
    assert not select.suggest(cfg("US"), lambda n: False)["usajobs"]["on"]
    assert select.suggest(cfg("NO"), lambda n: False)["nav"]["on"]
    s = select.effective(cfg("DE"), lambda n: False)["ba_jobsuche"]
    assert s["managed"] is False


def test_jooble_relocation_key_is_settable():
    from lock_and_land.review import connections as RC
    assert RC._extra_jooble("JOOBLE_API_KEY_DE") and not RC._extra_jooble("JOOBLE_API_KEY_XX")
    assert not RC._extra_jooble("OTHER")


def test_ba_jobsuche_v6(monkeypatch):
    from lock_and_land.sources import ba_jobsuche
    item = {"stellenangebotsTitel": "Backend Developer (m/w/d) ", "stellenlokationen": [
        {"adresse": {"plz": "04229", "ort": "Leipzig", "land": "DEUTSCHLAND"}}], "datumErsteVeroeffentlichung":
        "2026-11-27", "hauptberuf": "Softwareentwickler/in", "firma": "ARWA GmbH",
        "referenznummer": "14385-438-2662119-26-S", "gehaltsspanneVon": 16.5, "gehaltsspanneBis": 18.0,
        "verguetungsangabe": "STUNDENLOHN"}
    got = {}

    def fake(url, params=None, headers=None):
        got.update(params=params, headers=headers, url=url)
        return {"ergebnisliste": [item, dict(item, stellenangebotsTitel="Koch")], "maxErgebnisse": 2}
    monkeypatch.setattr(ba_jobsuche, "get_json", fake)
    c = cfg("DE", rules={})
    c["sources"]["ba_jobsuche"] = {"enabled": True, "min_hours_between": 0}
    c["rules"] = {"home_cities": ["leipzig"]}
    jobs = list(ba_jobsuche.fetch(c))
    assert got["url"].endswith("/pc/v6/jobs") and got["headers"] == {"X-API-Key": "jobboerse-jobsuche"}
    assert got["params"]["wo"] == "Leipzig" and "User-Agent" not in got["headers"]  # our own UA from get_json
    assert [j["title"] for j in jobs] == ["Backend Developer (m/w/d)"]
    assert jobs[0]["url"].endswith("/jobdetail/14385-438-2662119-26-S") and jobs[0]["location"] == "Leipzig, Germany"
