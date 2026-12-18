"""Employer review links: search links only, built from the company name and the ad's country."""
from urllib.parse import parse_qs, urlparse

import pytest

from lock_and_land import company_links as cl


@pytest.mark.parametrize("raw,clean", [
    ("Acme Spain S.L.", "Acme Spain"),
    ("Acme Spain, S.L.U.", "Acme Spain"),
    ("Telefónica S.A.", "Telefónica"),
    ("Brightwave GmbH", "Brightwave"),
    ("Brightwave GmbH & Co. KG", "Brightwave"),
    ("Lumen Health Ltd", "Lumen Health"),
    ("Lumen Health Limited", "Lumen Health"),
    ("Acme Logistics, Inc.", "Acme Logistics"),
    ("Northwind B.V.", "Northwind"),
    ("Contoso", "Contoso"),
    ("  Atlas   Copco  ", "Atlas Copco"),   # no suffix: only spaces tidied
    ("Gas", "Gas"),                         # a name that ends like a suffix but has no space before it
])
def test_clean_name(raw, clean):
    assert cl.clean_name(raw) == clean


@pytest.mark.parametrize("loc,cc", [
    ("Barcelona, Spain", "ES"), ("Barcelona, España", "ES"), ("Berlin, Germany", "DE"), ("Wien, Austria", "AT"),
    ("Zürich, Switzerland", "CH"), ("London, United Kingdom", "GB"), ("Remote", ""), ("", ""), (None, ""),
])
def test_country_of(loc, cc):
    assert cl.country_of(loc) == cc


def _ids(links):
    return [x["id"] for x in links]


def test_defaults_are_the_tuned_ones():
    st = cl.settings({})
    assert [s["id"] for s in st["sites"]] == ["glassdoor", "indeed", "comparably", "kununu"]
    assert st["delay_ms"] == 650 and st["cue"] == "icon" and st["width_px"] == 200 and st["kununu_dach_only"]


def test_kununu_only_for_dach_by_default():
    assert _ids(cl.links("Acme S.L.", "Madrid, Spain", {})) == ["glassdoor", "indeed", "comparably"]
    assert _ids(cl.links("Acme GmbH", "Berlin, Germany", {})) == ["glassdoor", "indeed", "comparably", "kununu"]
    everywhere = {"review_links": {"kununu_dach_only": False}}
    assert "kununu" in _ids(cl.links("Acme S.L.", "Madrid, Spain", everywhere))


def test_country_sites_and_encoding():
    by = {x["id"]: x["url"] for x in cl.links("Ðoña & Co. S.L.", "Barcelona, Spain", {})}
    assert urlparse(by["indeed"]).netloc == "es.indeed.com"
    assert urlparse(by["glassdoor"]).netloc == "www.glassdoor.es"
    assert parse_qs(urlparse(by["glassdoor"]).query)["keyword"] == ["Ðoña & Co"]
    at = {x["id"]: x["url"] for x in cl.links("Acme GmbH", "Wien, Austria", {})}
    assert at["kununu"].startswith("https://www.kununu.com/at/search?q=Acme")
    remote = {x["id"]: x["url"] for x in cl.links("Acme", "Remote", {})}
    assert urlparse(remote["indeed"]).netloc == "www.indeed.com"
    for u in [*by.values(), *at.values(), *remote.values()]:
        assert u.startswith("https://")


def test_order_and_switches_follow_settings():
    cfg = {"review_links": {"sites": [{"id": "indeed", "on": True}, {"id": "glassdoor", "on": False}]}}
    assert _ids(cl.links("Acme", "Berlin, Germany", cfg)) == ["indeed"]  # sites left out are added, off
    assert cl.links("Acme", "Berlin", {"review_links": {"enabled": False}}) == []


@pytest.mark.parametrize("name", [None, "", "  ", "—", "Confidential"])
def test_no_links_without_a_company(name):
    assert cl.links(name, "Madrid, Spain", {}) == []


def test_settings_clean_bad_saved_values():
    st = cl.settings({"review_links": {"delay_ms": 99999, "width_px": "x", "cue": "sparkles",
                                       "sites": [{"id": "trustpilot", "on": True}, "junk"], "spots": "all"}})
    assert st["delay_ms"] == 1000 and st["width_px"] == 200 and st["cue"] == "icon"
    assert [s["id"] for s in st["sites"]] == list(cl.SITES) and not any(s["on"] for s in st["sites"])


@pytest.mark.parametrize("body", [
    {"trigger": "always"}, {"delay_ms": -1}, {"width_px": 1000}, {"sites": [{"id": "trustpilot", "on": True}]},
    {"spots": {"homepage": True}}, {"delay_ms": "soon"},
])
def test_validate_refuses_what_the_page_cannot_send(body):
    with pytest.raises(ValueError):
        cl.validate(body)


def test_never_fetches_review_sites():
    from lock_and_land import enrich
    assert enrich.NEVER.search("www.glassdoor.com") and enrich.NEVER.search("es.indeed.com")


def test_save_settings_api_and_queue_carries_them():
    from fastapi.testclient import TestClient
    from lock_and_land import connections as C
    from lock_and_land.review.app import app
    c = TestClient(app, base_url="http://localhost")
    h = {"X-Lock-And-Land": "1"}
    body = {"enabled": True, "sites": [{"id": "kununu", "on": True}, {"id": "indeed", "on": True},
                                       {"id": "glassdoor", "on": False}, {"id": "comparably", "on": True}],
            "trigger": "click", "delay_ms": 300, "cue": "underline", "spots": {"tracker": False}}
    try:
        assert c.post("/api/connections/review-links", json=body, headers=h).status_code == 200
        st = c.get("/api/connections").json()["review_links"]
        assert [s["id"] for s in st["sites"]] == ["kununu", "indeed", "glassdoor", "comparably"]
        assert st["trigger"] == "click" and st["delay_ms"] == 300 and st["spots"]["tracker"] is False
        assert st["names"]["glassdoor"] == "Glassdoor"
        ui = c.get("/api/queue").json()["review_links_ui"]
        assert ui["cue"] == "underline" and ui["spots"] == {"review": True, "apply": True, "all_jobs": True,
                                                            "tracker": False}
        assert c.post("/api/connections/review-links", json={"cue": "glitter"}, headers=h).status_code == 400
        assert c.post("/api/connections/review-links", json=body).status_code == 403  # same-origin header needed
    finally:
        C._edit_config(lambda raw: raw.pop("review_links", None))


def test_job_lists_carry_links():
    from fastapi.testclient import TestClient
    from lock_and_land.review.app import app, _db
    db = _db()
    db.upsert_job({"source": "rl-test", "external_id": "1", "title": "Endpoint Engineer", "company": "Brightwave GmbH",
                   "location": "Berlin, Germany"})
    try:
        c = TestClient(app, base_url="http://localhost")
        row = next(j for j in c.get("/api/jobs").json()["jobs"] if j["company"] == "Brightwave GmbH")
        assert row["review_name"] == "Brightwave"
        assert [x["id"] for x in row["review_links"]] == ["glassdoor", "indeed", "comparably", "kununu"]
        assert row["review_links"][1]["url"] == "https://de.indeed.com/companies/search?q=Brightwave"
    finally:
        db.conn.execute("DELETE FROM jobs WHERE source='rl-test'")
        db.conn.commit()
