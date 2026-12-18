"""USAJOBS search API: US federal government jobs (free key from developer.usajobs.gov).

The API wants two things, both saved on the Configuration page (keychain): the key (USAJOBS_API_KEY) and the email
address you registered it with (USAJOBS_EMAIL), which USAJOBS asks to be sent as the User-Agent. Terms: public
data, reuse allowed; we link to the official announcement and never present the data as official."""
from __future__ import annotations

from typing import Iterator

from ..config import env
from .base import Job, fetched, get_json, html_to_text, is_recent, throttled

URL = "https://data.usajobs.gov/api/search"


def parse_item(it: dict) -> Job:
    d = it.get("MatchedObjectDescriptor") or {}
    det = ((d.get("UserArea") or {}).get("Details") or {})
    remote = bool(det.get("RemoteIndicator"))
    apply = d.get("ApplyURI") or []
    return Job(source="usajobs", external_id=str(it.get("MatchedObjectId") or d.get("PositionID") or ""),
               title=d.get("PositionTitle") or "", company=d.get("OrganizationName") or d.get("DepartmentName") or "",
               location=("Remote, " if remote else "") + (d.get("PositionLocationDisplay") or "United States"),
               remote=remote, url=d.get("PositionURI") or (apply[0] if apply else ""),
               description=html_to_text(det.get("JobSummary") or "") + "\n\n" + (d.get("QualificationSummary") or ""),
               posted_at=d.get("PublicationStartDate") or "")


def headers() -> dict:
    key, email = env("USAJOBS_API_KEY"), env("USAJOBS_EMAIL")
    if not key or not email:
        raise RuntimeError("USAJOBS needs its free key and the email you registered with: add both on the "
                           "Configuration page")
    return {"Host": "data.usajobs.gov", "User-Agent": email, "Authorization-Key": key}


def fetch(cfg: dict) -> Iterator[Job]:
    h = headers()
    scfg = cfg["sources"]["usajobs"]
    if throttled("usajobs", scfg.get("min_hours_between", 12)):
        return
    days = int(cfg["search"].get("max_age_days", 14))
    seen: set[str] = set()
    for q in (scfg.get("queries") or cfg["search"].get("queries") or [])[:scfg.get("max_queries", 8)]:
        params = {"Keyword": q, "ResultsPerPage": scfg.get("results_per_page", 100), "DatePosted": min(days, 60)}
        data = get_json(URL, params=params, headers=h)
        for it in ((data or {}).get("SearchResult") or {}).get("SearchResultItems") or []:
            job = parse_item(it)
            if job["external_id"] in seen:
                continue
            seen.add(job["external_id"])
            if is_recent(job["posted_at"], days):
                yield job
    fetched("usajobs")  # only a fetch that got through counts for min_hours_between
