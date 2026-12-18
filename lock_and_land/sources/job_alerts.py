"""Jobs from the job-alert emails big job sites send you (read from your Gmail). The sites themselves are never
visited, scraped or logged in to: you create the alerts on each site once, and their emails do the rest.

Covered: Indeed (most countries), StepStone (DE, AT, BE, NL), InfoJobs (ES, IT, BR), Seek (AU, NZ), Computrabajo
(Latin America), JobStreet (MY, SG, PH, ID), Naukri (IN) and Canada's Job Bank. LinkedIn alerts have their own
source (linkedin_alerts.py). The Configuration page lists the sites for your countries with a link to set up alerts.

An alert email is a list of links. We keep each link that points to a job ad of that site (also inside tracking
redirects), use the link text as the title and the next lines as company and location. The ad's own page has the
full description; the card says so."""
from __future__ import annotations

import re
from typing import Iterator
from urllib.parse import unquote

from bs4 import BeautifulSoup

from .. import regions
from .base import Job

ANY = "*"
# name, sender domains, job-link regex (group "id", optional group "host"), canonical url, countries, alerts page
PORTALS: dict[str, dict] = {
    "indeed": {"name": "Indeed", "senders": ["indeed.com"],
               "re": r"(?P<host>(?<![a-z.])(?:[a-z]{2,3}\.)?indeed\.[a-z.]+)/[^\s\"'<>]*?[?&](?:amp;)?jk=(?P<id>[0-9a-f]{16})",
               "url": "https://{host}/viewjob?jk={id}", "countries": ANY,
               "alerts": "https://www.indeed.com/worldwide"},
    "stepstone": {"name": "StepStone", "senders": ["stepstone.de", "stepstone.at", "stepstone.be", "stepstone.nl"],
                  "re": r"(?P<host>(?:www\.)?stepstone\.(?:de|at|be|nl))/[^\s\"'<>]*?-(?P<id>\d{6,})-inline\.html",
                  "url": "https://{host}/stellenangebote--{id}-inline.html", "countries": {"DE", "AT", "BE", "NL"},
                  "alerts": "https://www.stepstone.de/"},
    "infojobs": {"name": "InfoJobs", "senders": ["infojobs.net", "infojobs.it", "infojobs.com.br"],
                 "re": r"(?P<host>(?:www\.)?infojobs\.(?:net|it|com\.br))/[^\s\"'<>]*?/of-i(?P<id>[0-9a-f]{20,})",
                 "url": "https://{host}/x/of-i{id}", "countries": {"ES", "IT", "BR"},
                 "alerts": "https://www.infojobs.net/"},
    "seek": {"name": "Seek", "senders": ["seek.com.au", "seek.co.nz"],
             "re": r"(?P<host>(?:www\.)?seek\.co(?:m\.au|\.nz))/job/(?P<id>\d{6,})",
             "url": "https://{host}/job/{id}", "countries": {"AU", "NZ"}, "alerts": "https://www.seek.com.au/"},
    "computrabajo": {"name": "Computrabajo", "senders": ["computrabajo.com"],
                     "re": r"(?P<host>(?<![a-z.])(?:[a-z]{2,3}\.)?computrabajo\.com)/ofertas-de-trabajo/[^\s\"'<>]*?-(?P<id>[0-9A-F]{32})",
                     "url": "https://{host}/ofertas-de-trabajo/oferta-de-trabajo-{id}", "countries": regions.LATAM,
                     "alerts": "https://www.computrabajo.com/"},
    "jobstreet": {"name": "JobStreet", "senders": ["jobstreet.com", "jobstreet.com.my", "jobstreet.com.sg",
                                                   "jobstreet.com.ph", "jobstreet.co.id"],
                  "re": r"(?P<host>(?<![a-z.])(?:[a-z]{2,3}\.)?jobstreet\.co[a-z.]*)/(?:[a-z-]+/)?job/(?P<id>\d{6,})",
                  "url": "https://{host}/job/{id}", "countries": {"MY", "SG", "PH", "ID"},
                  "alerts": "https://www.jobstreet.com/"},
    "naukri": {"name": "Naukri", "senders": ["naukri.com"],
               "re": r"(?P<host>(?:www\.)?naukri\.com)/job-listings-[^\s\"'<>]*?-(?P<id>\d{9,})",
               "url": "https://{host}/job-listings-{id}", "countries": {"IN"}, "alerts": "https://www.naukri.com/"},
    "jobbank": {"name": "Job Bank (Canada)", "senders": ["jobbank.gc.ca", "guichetemplois.gc.ca"],
                "re": r"(?P<host>(?:www\.)?(?:jobbank|guichetemplois)\.gc\.ca)/jobsearch/jobposting/(?P<id>\d+)",
                "url": "https://{host}/jobsearch/jobposting/{id}", "countries": {"CA"},
                "alerts": "https://www.jobbank.gc.ca/login"},
}
SKIP_TEXT = re.compile(r"^(view|apply|see|ver |aplicar|postular|bewerben|ansehen|mehr|more|unsubscribe|"
                       r"save|guardar|details?|job details|easy apply)\b", re.I)


def portals_for(cfg: dict) -> list[str]:
    """Portals that cover where you live or would move to."""
    mine = {c for c in [regions.residence(cfg), *regions.relocation(cfg)] if c}
    return [k for k, p in PORTALS.items() if p["countries"] == ANY or not mine or mine & p["countries"]]


def _match(key: str, href: str):
    p = PORTALS[key]
    h = href
    for _ in range(3):  # tracking redirects carry the real link percent-encoded, sometimes twice
        m = re.search(p["re"], h, re.I)
        if m:
            return m
        h2 = unquote(h)
        if h2 == h:
            break
        h = h2
    return None


def _lines_after(a, text: str, n: int = 3) -> list[str]:
    out = []
    for s in a.find_all_next(string=True, limit=20):
        t = " ".join(s.split())
        if t and t != text and not SKIP_TEXT.match(t) and len(t) < 120:
            out.append(t)
        if len(out) >= n:
            break
    return out


def parse_alert_html(key: str, html: str) -> list[Job]:
    soup = BeautifulSoup(html or "", "html.parser")
    jobs: dict[str, Job] = {}
    for a in soup.find_all("a", href=True):
        m = _match(key, a["href"])
        if not m:
            continue
        jid = m.group("id")
        host = (m.groupdict().get("host") or "").lower()
        text = " ".join(a.get_text(" ", strip=True).split())
        j = jobs.setdefault(jid, Job(source=f"alert_{key}", external_id=jid, title="", company="", location="",
                                     url=PORTALS[key]["url"].format(host=host, id=jid), remote=False,
                                     description=""))
        if j["title"] or not text or len(text) > 160 or SKIP_TEXT.match(text):
            continue
        j["title"] = text
        tail = _lines_after(a, text)
        if tail:
            first = tail[0]
            if "·" in first or " - " in first:
                comp, _, loc = first.partition("·" if "·" in first else " - ")
                j["company"], j["location"] = comp.strip(), loc.strip()
            else:
                j["company"] = first
                if len(tail) > 1:
                    j["location"] = tail[1]
    out = []
    for j in jobs.values():
        if not j["title"]:
            continue
        j["remote"] = bool(re.search(r"\b(remote|remoto|teletrabajo|homeoffice|home office|télétravail)\b",
                                     f"{j['title']} {j['location']}", re.I))
        j["description"] = (f"({PORTALS[key]['name']} job alert: the full description is on the ad)\n"
                            f"{j['title']} at {j['company']}, {j['location']}")
        out.append(j)
    return out


def sender_of(meta: dict, key: str) -> bool:
    frm = (meta.get("sender_email") or "").lower()
    body = (meta.get("html") or "")[:4000].lower()
    return any(d in frm or f"@{d}" in body for d in PORTALS[key]["senders"])


def fetch(cfg: dict) -> Iterator[Job]:
    from .. import gmail
    scfg = cfg["sources"]["job_alerts"]
    days = scfg.get("lookback_days", 7)
    keys = [k for k in (scfg.get("portals") or portals_for(cfg)) if k in PORTALS]
    if not keys:
        return
    domains = [d for k in keys for d in PORTALS[k]["senders"]]
    query = "{" + " ".join(f"from:{d}" for d in domains) + "} " + f"newer_than:{days}d"
    for msg in gmail.search(query, max_results=scfg.get("max_emails", 80)):
        meta = gmail.message_meta(msg)
        for key in keys:
            if not sender_of(meta, key):
                continue
            for job in parse_alert_html(key, meta.get("html") or ""):
                job["posted_at"] = meta.get("received_at") or ""
                yield job
