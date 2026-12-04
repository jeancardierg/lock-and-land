"""Bundesagentur für Arbeit Jobsuche (Germany's public job board). No key, but also no official API: this uses the
shared client id its own website and app use (documented by the community project bundesAPI/jobsuche-api), with
this app's own User-Agent. It can stop working without notice, so it is off unless you turn it on.

Search endpoint /pc/v6/jobs (v4 answered 403 in Nov 2026). Results are short (title, employer, place, dates); the
link opens the ad on arbeitsagentur.de."""
from __future__ import annotations

import time
from typing import Iterator

from .. import regions
from .base import Job, fetched, get_json, is_recent, throttled, title_ok

URL = "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v6/jobs"
HEADERS = {"X-API-Key": "jobboerse-jobsuche"}
AD_URL = "https://www.arbeitsagentur.de/jobsuche/jobdetail/{ref}"


def parse_job(j: dict) -> Job:
    locs = j.get("stellenlokationen") or []
    places = [(l.get("adresse") or {}).get("ort") or "" for l in locs]
    place = ", ".join(dict.fromkeys(p for p in places if p))
    remote = bool(j.get("arbeitszeitHeimarbeitTelearbeit") or j.get("homeoffice"))
    ref = j.get("referenznummer") or j.get("refnr") or ""
    bits = [j.get("hauptberuf"), ", ".join(j.get("alleBerufe") or [])]
    if j.get("gehaltsspanneVon"):
        unit = "per hour" if j.get("verguetungsangabe") == "STUNDENLOHN" else ""
        bits.append(f"Pay: {j['gehaltsspanneVon']}-{j.get('gehaltsspanneBis') or ''} EUR {unit}".strip())
    return Job(source="ba_jobsuche", external_id=ref, title=(j.get("stellenangebotsTitel") or j.get("titel") or "").strip(),
               company=j.get("firma") or j.get("arbeitgeber") or "",
               location=(place + ", Germany") if place else "Germany", remote=remote,
               url=j.get("externeUrl") or AD_URL.format(ref=ref), description="\n".join(b for b in bits if b),
               posted_at=j.get("datumErsteVeroeffentlichung") or (j.get("veroeffentlichungszeitraum") or {}).get("von")
               or "")


def fetch(cfg: dict) -> Iterator[Job]:
    scfg = cfg["sources"]["ba_jobsuche"]
    if throttled("ba_jobsuche", scfg.get("min_hours_between", 12)):
        return
    days = int(cfg["search"].get("max_age_days", 14))
    from ..config import home_city
    home = regions.residence(cfg)
    wo = scfg.get("wo") or (home_city(cfg) if home == "DE" and home_city(cfg) != "your city" else "")
    seen: set[str] = set()
    for q in (scfg.get("queries") or cfg["search"].get("queries") or [])[:scfg.get("max_queries", 8)]:
        params = {"was": q, "size": scfg.get("size", 50), "page": 1, "angebotsart": 1,
                  "veroeffentlichtseit": min(days, 100)}
        if wo:
            params.update(wo=wo, umkreis=scfg.get("umkreis", 50))
        data = get_json(URL, params=params, headers=HEADERS)
        for j in (data or {}).get("ergebnisliste") or (data or {}).get("stellenangebote") or []:
            job = parse_job(j)
            if not job["external_id"] or job["external_id"] in seen:
                continue
            seen.add(job["external_id"])
            if title_ok(job["title"], cfg) and is_recent(job["posted_at"], days):
                yield job
        time.sleep(0.5)
    fetched("ba_jobsuche")  # only a fetch that got through counts for min_hours_between
