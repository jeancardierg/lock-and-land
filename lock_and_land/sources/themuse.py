"""The Muse public jobs API (no key needed; an optional key raised the limit from 500 to 3,600 calls an hour).
Every kind of job, mostly US and some Europe; we ask for your city and for remote ("Flexible / Remote").

The Muse closed this API around 9 Nov 2026: every /api/public/* address answers 404 with the site's HTML not-found
page, the developer page redirects away, and the job search pages sit behind a Cloudflare browser check (403) that
Lock & Land does not get around. So a 404, or a browser-check page, means "closed" (SourceUnavailable: shown as
Paused, not Failing) and is checked again once a day; if The Muse brings the API back, the source works again by
itself."""
from __future__ import annotations

from typing import Iterator

import requests

from ..config import env
from ..regions import remote_words_for
from .base import UA, Job, SourceUnavailable, fetched, html_to_text, is_recent, location_ok, throttled, title_ok

URL = "https://www.themuse.com/api/public/jobs"
CLOSED = "The Muse closed its free jobs API in November 2026"


def closed(r: requests.Response) -> bool:
    """The API is gone (404) or walled off by a browser check (Cloudflare challenge page instead of JSON)."""
    if r.status_code == 404:
        return True
    if r.status_code not in (403, 503):
        return False
    h = r.headers or {}
    return "text/html" in (h.get("Content-Type") or "").lower() or h.get("cf-mitigated") == "challenge"


def parse_job(j: dict) -> Job:
    locs = ", ".join(l.get("name", "") for l in j.get("locations") or [])
    return Job(source="themuse", external_id=str(j.get("id")), title=j.get("name") or "",
               company=(j.get("company") or {}).get("name") or "", location=locs,
               remote="remote" in locs.lower() or "flexible" in locs.lower(),
               url=(j.get("refs") or {}).get("landing_page") or "", description=html_to_text(j.get("contents")),
               posted_at=j.get("publication_date") or "")


def fetch(cfg: dict) -> Iterator[Job]:
    scfg = cfg["sources"]["themuse"]
    if throttled("themuse", scfg.get("min_hours_between", 24)):
        from . import paused_sources
        if "themuse" in paused_sources():  # still closed since the last look: stay Paused until tomorrow's check
            raise SourceUnavailable(paused_sources()["themuse"])
        return
    days = cfg["search"].get("max_age_days", 14)
    from ..config import home_city
    city = home_city(cfg)
    city = "" if city == "your city" else city
    locs = scfg.get("locations") or [x for x in [f"{city}, Spain" if city else "", "Flexible / Remote"] if x]
    key = env("MUSE_API_KEY")
    seen: set[str] = set()
    for page in range(scfg.get("pages", 5)):
        params = {"page": page, "location": locs, "descending": "true"}
        if scfg.get("categories"):
            params["category"] = scfg["categories"]
        if key:
            params["api_key"] = key
        r = requests.get(URL, params=params, headers={"User-Agent": UA, "Accept": "application/json"}, timeout=30)
        if closed(r):
            if page == 0:  # closed for good: don't knock every few hours, look again tomorrow
                fetched("themuse")
                raise SourceUnavailable(f"{CLOSED} (HTTP {r.status_code})")
            break  # it closed mid-run: keep the pages already read
        r.raise_for_status()
        d = r.json()
        for j in d.get("results", []):
            job = parse_job(j)
            if job["external_id"] in seen:
                continue
            seen.add(job["external_id"])
            if title_ok(job["title"], cfg) and (location_ok(job["location"], remote_words_for(cfg)) or job["remote"]) \
                    and is_recent(job["posted_at"], days):
                yield job
        if page + 1 >= d.get("page_count", 0):
            break
    fetched("themuse")  # only a fetch that got through counts for min_hours_between
