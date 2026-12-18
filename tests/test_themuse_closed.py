"""The Muse closed its free jobs API (Nov 2026): every call answers 404, and its search pages answer a Cloudflare
browser check (403). That must show as Paused, not as a Failing site with a growing count, be looked at once a day,
and come back by itself if the API returns. The source is never removed."""
import pytest

from lock_and_land import connections, sources
from lock_and_land.config import DATA
from lock_and_land.sources import SourceUnavailable, themuse

CFG = {"search": {"queries": ["nurse"], "title_any": ["nurse"], "max_age_days": 3650},
       "sources": {"themuse": {"enabled": True, "min_hours_between": 24}}}
STAMP = DATA / "themuse_last_fetch.txt"


@pytest.fixture(autouse=True)
def clean():
    files = [DATA / sources.FAILS_FILE, DATA / sources.PAUSED_FILE, STAMP]
    for f in files:
        f.unlink(missing_ok=True)
    yield
    for f in files:
        f.unlink(missing_ok=True)


class R:
    def __init__(self, status, ctype="text/html; charset=utf-8", data=None, headers=None):
        self.status_code, self._data = status, data
        self.headers = {"Content-Type": ctype, **(headers or {})}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._data


def _serve(monkeypatch, *responses):
    calls = []
    it = iter(responses)
    monkeypatch.setattr(themuse.requests, "get", lambda url, params=None, **k: calls.append(params) or next(it))
    return calls


@pytest.mark.parametrize("resp", [R(404), R(403), R(403, "text/plain", headers={"cf-mitigated": "challenge"})])
def test_closed_api_is_unavailable_not_a_failure(monkeypatch, resp):
    _serve(monkeypatch, resp)
    with pytest.raises(SourceUnavailable, match="closed its free jobs API"):
        list(themuse.fetch(CFG))
    assert STAMP.exists()  # looked at: next look tomorrow, not every few hours


def test_other_errors_still_count_as_failures(monkeypatch):
    _serve(monkeypatch, R(500, "application/json"))
    with pytest.raises(RuntimeError) as e:
        list(themuse.fetch(CFG))
    assert not isinstance(e.value, SourceUnavailable) and not STAMP.exists()


def test_stays_paused_between_daily_checks_without_calling(monkeypatch):
    _serve(monkeypatch, R(404))
    with pytest.raises(SourceUnavailable):
        list(themuse.fetch(CFG))
    sources.record_source_results({"themuse": "unavailable: The Muse closed its free jobs API (HTTP 404)"})
    calls = _serve(monkeypatch)  # any call would raise StopIteration
    with pytest.raises(SourceUnavailable):
        list(themuse.fetch(CFG))
    assert calls == []


def test_fetch_all_reports_unavailable_and_it_is_not_counted(monkeypatch):
    _serve(monkeypatch, R(404))
    cfg = {**CFG, "sources": {"themuse": {"enabled": True, "min_hours_between": 24}}}
    monkeypatch.setattr(sources, "with_defaults", lambda c: c)
    assert list(sources.fetch_all(cfg)) == []
    assert sources.LAST_STATS["themuse"].startswith("unavailable: The Muse closed")
    (DATA / sources.FAILS_FILE).write_text('{"themuse": 18}', encoding="utf-8")  # Phoenix's count before the fix
    assert sources.record_source_results(dict(sources.LAST_STATS)) == []  # no "failing" alert
    assert sources.fail_counts() == {} and "themuse" in sources.paused_sources()
    for _ in range(5):  # paused day after day: still no failure count, no alert
        assert sources.record_source_results({"themuse": "unavailable: closed"}) == []
    assert sources.fail_counts() == {}


def test_back_by_itself_when_the_api_returns(monkeypatch):
    sources.record_source_results({"themuse": "unavailable: closed"})
    d = {"page_count": 1, "results": [{"id": 7, "name": "Nurse", "company": {"name": "H"},
                                       "locations": [{"name": "Flexible / Remote"}],
                                       "publication_date": "2026-12-01T00:00:00Z"}]}
    _serve(monkeypatch, R(200, "application/json", d))
    assert [j["external_id"] for j in themuse.fetch(CFG)] == ["7"]
    sources.record_source_results({"themuse": "ok: 1 jobs"})
    assert sources.paused_sources() == {}


def test_configuration_shows_paused_not_failing(monkeypatch):
    for _ in range(3):
        sources.record_source_results({"themuse": "unavailable: closed"})
    s = {x["key"]: x for x in connections.status()["sources"]}
    assert s["themuse"]["paused"] and s["themuse"]["fails"] == 0 and not s["remoteok"]["paused"]
    from pathlib import Path
    html = (Path(connections.__file__).parent / "review" / "connections.html").read_text(encoding="utf-8")
    assert "s.paused&&s.enabled" in html and "themuse.com/developers" not in html
