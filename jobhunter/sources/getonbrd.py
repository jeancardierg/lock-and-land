"""Get on Board public search API: tech and digital jobs in Latin America (many remote). Free, no key.

Terms (getonbrd.com help, "public API"): show Get on Board as the source, link each job to its public_url so people
apply there, refresh at least daily and drop jobs the API no longer returns, no reselling, no ML training, no
candidate profiling. Fetching at one user's request, only for that user, is allowed. About 20 requests per 5 s."""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Iterator

from .. import regions
from .base import Job, fetched, get_json, html_to_text, is_recent, throttled, title_ok

URL = "https://www.getonbrd.com/api/v0/search/jobs"


def parse_job(j: dict) -> Job:
    a = j.get("attributes") or {}
    comp = (((a.get("company") or {}).get("data") or {}).get("attributes") or {})
    countries = [c for c in a.get("countries") or [] if c]
    modality = a.get("remote_modality") or ""
    remote = bool(a.get("remote")) or modality in ("fully_remote", "remote_local")
    where = ", ".join(countries) or regions.name(comp.get("country") or "") or "Latin America"
    if remote and "remote" not in where.lower():
        where = f"Remote ({where})"
    pub = a.get("published_at")
    parts = [a.get("description_headline"), a.get("description"), a.get("functions_headline"), a.get("functions"),
             a.get("desirable_headline"), a.get("desirable"), a.get("benefits_headline"), a.get("benefits")]
    return Job(source="getonbrd", external_id=str(j.get("id") or ""), title=a.get("title") or "",
               company=comp.get("name") or "", location=where, remote=remote,
               url=(j.get("links") or {}).get("public_url") or f"https://www.getonbrd.com/jobs/{j.get('id')}",
               description="\n".join(html_to_text(p) for p in parts if p),
               posted_at=datetime.fromtimestamp(pub, timezone.utc).isoformat() if isinstance(pub, (int, float)) else "")


def open_to_you(job: Job, j: dict, cfg: dict) -> bool:
    """Jobs in a country you live in or would move to, or remote ones open to your region."""
    a = j.get("attributes") or {}
    mine = {c for c in [regions.residence(cfg), *regions.relocation(cfg)] if c}
    in_country = {regions.code(c) for c in a.get("countries") or []} - {""}
    comp_cc = ((((a.get("company") or {}).get("data") or {}).get("attributes") or {}).get("country") or "").upper()
    if in_country & mine or (not in_country and comp_cc in mine):
        return True
    if not job["remote"]:
        return False
    if a.get("remote_modality") == "fully_remote":
        return True
    home = regions.residence(cfg)
    return home in regions.LATAM or not home  # "remote_local": remote within the region


def fetch(cfg: dict) -> Iterator[Job]:
    scfg = cfg["sources"]["getonbrd"]
    if throttled("getonbrd", scfg.get("min_hours_between", 12)):
        return
    days = int(cfg["search"].get("max_age_days", 14))
    seen: set[str] = set()
    for q in (scfg.get("queries") or cfg["search"].get("queries") or [])[:scfg.get("max_queries", 8)]:
        for page in range(1, scfg.get("pages", 2) + 1):
            data = get_json(URL, params={"query": q, "per_page": 50, "page": page, "expand": '["company"]'})
            items = (data or {}).get("data") or []
            for j in items:
                job = parse_job(j)
                if job["external_id"] in seen:
                    continue
                seen.add(job["external_id"])
                if title_ok(job["title"], cfg) and is_recent(job["posted_at"], days) and open_to_you(job, j, cfg):
                    yield job
            if page >= int(((data or {}).get("meta") or {}).get("total_pages") or 1):
                break
            time.sleep(0.3)
    fetched("getonbrd")  # only a fetch that got through counts for min_hours_between
