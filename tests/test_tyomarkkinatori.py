"""Phase 4: Työmarkkinatori (Finland), opt-in with credentials from KEHA-keskus. Shapes from its OpenAPI description."""
import json

import pytest

from lock_and_land.sources import select, tyomarkkinatori as tmt


def posting(i, title, published="2026-11-25T10:00:00Z"):
    return {"metadata": {"externalId": f"00000000-0000-0000-0000-00000000000{i}", "created": published},
            "position": {"title": {"fi": title, "en": title}, "jobDescription": {"fi": "Etätyö mahdollinen."}},
            "client": {"company": "Oy Esimerkki Ab"}, "location": {"workplacePostOffice": "Helsinki"},
            "application": {"published": published, "url": f"https://example.fi/apply/{i}"}}


class Resp:
    def __init__(self, code, lines):
        self.status_code, self.lines = code, lines

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)

    def iter_lines(self, decode_unicode=False):
        return iter(self.lines)


def cfg():
    return {"profile": {"country": "FI"}, "search": {"queries": ["developer"], "title_any": ["developer"],
                                                      "max_age_days": 3650},
            "sources": {"tyomarkkinatori": {"enabled": True, "min_hours_between": 0}}}


def test_needs_credentials():
    with pytest.raises(RuntimeError):
        list(tmt.fetch(cfg()))


def test_search_and_parse(monkeypatch):
    from lock_and_land import secrets
    secrets.set("TMT_API_KEY", "subscription-key-123")
    sent = {}

    def post(url, json=None, headers=None, timeout=None, stream=None):
        sent.update(url=url, body=json, headers=headers)
        return Resp(200, [__import__("json").dumps(posting(1, "Backend Developer")), "",
                          __import__("json").dumps(posting(2, "Kokki")), "not json"])
    monkeypatch.setattr(tmt.requests, "post", post)
    jobs = list(tmt.fetch(cfg()))
    assert sent["url"] == tmt.URL and sent["headers"]["KIPA-Subscription-Key"] == "subscription-key-123"
    assert sent["body"]["onlyStatus"] == "PUBLISHED" and "from" in sent["body"]["published"]
    assert [j["title"] for j in jobs] == ["Backend Developer"]
    j = jobs[0]
    assert j["company"] == "Oy Esimerkki Ab" and j["location"] == "Helsinki, Finland" and j["remote"]
    assert tmt.SOURCE_NOTE in j["description"] and j["url"] == "https://example.fi/apply/1"
    secrets.delete("TMT_API_KEY")


def test_jwt_goes_as_bearer():
    assert tmt.headers("eyJabc.def.ghi")["Authorization"] == "Bearer eyJabc.def.ghi"
    assert "Authorization" not in tmt.headers("plainkey")


def test_opt_in_only():
    e = select.effective({"profile": {"country": "FI"}}, lambda n: True)["tyomarkkinatori"]
    assert e["managed"] is False and e["enabled"] is False
