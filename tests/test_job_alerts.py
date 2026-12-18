"""Job-alert emails from big job sites (phase 3). Synthetic emails shaped like the real ones: a list of ad links."""
from urllib.parse import quote

from lock_and_land import enrich
from lock_and_land.sources import job_alerts, select


def email(*cards):
    return "<html><body>" + "".join(
        f'<table><tr><td><a href="{href}">{title}</a></td></tr><tr><td>{company}</td></tr><tr><td>{loc}</td></tr>'
        f'<tr><td><a href="{href}">View job</a></td></tr></table>' for href, title, company, loc in cards) + \
        '<a href="https://es.indeed.com/unsubscribe">Unsubscribe</a></body></html>'


def test_indeed_alert_with_tracking_redirect():
    inner = "https://es.indeed.com/rc/clk?jk=0123456789abcdef&from=ja"
    html = email(("https://click.example-tracker.com/c?u=" + quote(quote(inner, safe="")), "Técnico de sistemas",
                  "Acme SL", "Barcelona"),
                 ("https://es.indeed.com/viewjob?jk=fedcba9876543210&amp;tk=1", "Administrador IT (remoto)",
                  "Beta SA", "Teletrabajo"))
    jobs = job_alerts.parse_alert_html("indeed", html)
    assert [j["external_id"] for j in jobs] == ["0123456789abcdef", "fedcba9876543210"]
    a, b = jobs
    assert a["title"] == "Técnico de sistemas" and a["company"] == "Acme SL" and a["location"] == "Barcelona"
    assert a["url"] == "https://es.indeed.com/viewjob?jk=0123456789abcdef" and a["source"] == "alert_indeed"
    assert b["remote"] and not a["remote"]


def test_other_portals():
    cases = {
        "stepstone": ("https://www.stepstone.de/stellenangebote--IT-Admin-Berlin-Acme--12345678-inline.html",
                      "https://www.stepstone.de/stellenangebote--12345678-inline.html"),
        "infojobs": ("https://www.infojobs.net/barcelona/tecnico-sistemas/of-i0123456789abcdef0123456789abcd",
                     "https://www.infojobs.net/x/of-i0123456789abcdef0123456789abcd"),
        "seek": ("https://www.seek.com.au/job/81234567?type=standout", "https://www.seek.com.au/job/81234567"),
        "computrabajo": ("https://mx.computrabajo.com/ofertas-de-trabajo/oferta-de-trabajo-de-soporte-"
                         "0123456789ABCDEF0123456789ABCDEF", None),
        "jobstreet": ("https://www.jobstreet.com.my/job/81234567", "https://www.jobstreet.com.my/job/81234567"),
        "naukri": ("https://www.naukri.com/job-listings-it-admin-acme-bengaluru-3-to-5-years-251126012345",
                   "https://www.naukri.com/job-listings-251126012345"),
        "jobbank": ("https://www.jobbank.gc.ca/jobsearch/jobposting/43123456?source=alert",
                    "https://www.jobbank.gc.ca/jobsearch/jobposting/43123456"),
    }
    for key, (href, canonical) in cases.items():
        jobs = job_alerts.parse_alert_html(key, email((href, "IT Administrator", "Acme · Remote", "")))
        assert len(jobs) == 1, key
        j = jobs[0]
        assert j["title"] == "IT Administrator" and j["company"] == "Acme" and j["location"] == "Remote", key
        if canonical:
            assert j["url"] == canonical, key
        assert enrich.detect(j["url"])[0] == "blocked", key  # the ad page is never fetched


def test_links_of_other_sites_are_ignored():
    html = email(("https://www.example.com/jobs/1", "Not a job", "X", "Y"))
    assert job_alerts.parse_alert_html("indeed", html) == []


def test_portals_follow_your_countries():
    def c(cc, reloc=()):
        return {"profile": {"country": cc}, "targets": {"relocation_countries": list(reloc)}}
    assert job_alerts.portals_for(c("ES")) == ["indeed", "infojobs"]
    assert set(job_alerts.portals_for(c("AU", ["CA"]))) == {"indeed", "seek", "jobbank"}
    assert "computrabajo" in job_alerts.portals_for(c("CO"))


def test_fetch_reads_matching_senders(monkeypatch):
    from lock_and_land import gmail
    html = email(("https://es.indeed.com/viewjob?jk=0123456789abcdef", "Técnico de sistemas", "Acme", "Madrid"))
    msgs = [{"_meta": {"sender_email": "alert@indeed.com", "html": html, "received_at": "2026-11-27T08:00:00"}},
            {"_meta": {"sender_email": "news@shop.example", "html": html, "received_at": "2026-11-27T08:00:00"}}]
    seen = {}

    def search(q, max_results=100):
        seen["q"] = q
        return iter(msgs)
    monkeypatch.setattr(gmail, "search", search)
    cfg = {"profile": {"country": "ES"}, "sources": {"job_alerts": {"enabled": True}}}
    jobs = list(job_alerts.fetch(cfg))
    assert len(jobs) == 1 and jobs[0]["posted_at"].startswith("2026-11-27")
    assert "from:indeed.com" in seen["q"] and "from:infojobs.net" in seen["q"] and "seek" not in seen["q"]


def test_selection_needs_gmail():
    cfg = {"profile": {"country": "ES"}}
    s = select.suggest(cfg, lambda n: False)["job_alerts"]
    assert s["relevant"] and not s["on"] and "connect Gmail" in s["why"] and "InfoJobs" in s["why"]
    assert select.suggest(cfg, lambda n: n == "GMAIL_APP_PASSWORD")["job_alerts"]["on"]
