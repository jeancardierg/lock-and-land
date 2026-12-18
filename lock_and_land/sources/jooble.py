"""Jooble REST API (free key per country site, about 100 requests/day). The key for your country of residence comes
from <country>.jooble.org/api/about (es.jooble.org for Spain) and is stored in the keychain as JOOBLE_API_KEY
(Configuration page). Countries you'd move to are searched too when their own key is saved as
JOOBLE_API_KEY_<ISO code> (for example JOOBLE_API_KEY_DE). Aggregates many boards; returns snippets, not full ads."""
from __future__ import annotations

import json
import time
from datetime import date
from typing import Iterator

import requests

from ..config import DATA, env
from .base import UA, Job, fetched, html_to_text, is_recent, throttled, type_hints

USAGE = "jooble_usage.json"
OLD_DEFAULT = ["Barcelona", "España"]  # the old example config's locations


def _usage() -> dict:
    try:
        u = json.loads((DATA / USAGE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        u = {}
    if u.get("day") != date.today().isoformat():
        u.update(day=date.today().isoformat(), calls=0)
    return u


def parse_job(j: dict) -> Job:
    text = f"{j.get('title') or ''} {j.get('snippet') or ''} {j.get('location') or ''}".lower()
    return Job(source="jooble", external_id=str(j.get("id")), title=html_to_text(j.get("title")) or "",
               company=j.get("company") or "", location=j.get("location") or "",
               remote=any(w in text for w in ("remote", "remoto", "teletrabajo", "híbrid", "hibrid", "hybrid")),
               url=j.get("link") or "", description=html_to_text(j.get("snippet")),
               posted_at=(j.get("updated") or "")[:19], kind_hints=type_hints(j.get("type"), "Jooble"))


def plan(cfg: dict, get=env) -> list[tuple[str, str, str, list[str]]]:
    """[(country, endpoint, key, locations)] to search: your country with JOOBLE_API_KEY, then each relocation country
    that has its own JOOBLE_API_KEY_<CC>. With no country set, the old Spain setup (endpoint and locations)."""
    from .. import regions
    from ..config import home_city
    scfg = (cfg.get("sources") or {}).get("jooble") or {}
    home = regions.residence(cfg)
    out = []
    key = get("JOOBLE_API_KEY") or (get(f"JOOBLE_API_KEY_{home}") if home else "")
    if key and (scfg.get("endpoint") or not home or home in regions.JOOBLE_SITE):
        endpoint = scfg.get("endpoint") or regions.JOOBLE_SITE.get(home or "ES")
        city = home_city(cfg)
        locs = [] if home and home != "ES" and scfg.get("locations") == OLD_DEFAULT else scfg.get("locations")
        locs = locs or [x for x in [city if city != "your city" else "", regions.name(home)] if x] \
            or ["Barcelona", "España"]
        out.append((home, endpoint, key, locs))
    for cc in regions.relocation(cfg):
        k = get(f"JOOBLE_API_KEY_{cc}")
        if k and cc in regions.JOOBLE_SITE:
            out.append((cc, regions.JOOBLE_SITE[cc], k, [regions.name(cc)]))
    return out


def fetch(cfg: dict) -> Iterator[Job]:
    todo = plan(cfg)
    if not todo:
        raise RuntimeError("Jooble key missing: add it on the Configuration page")
    scfg = cfg["sources"]["jooble"]
    if throttled("jooble", scfg.get("min_hours_between", 24)):
        return
    days = cfg["search"].get("max_age_days", 14)
    budget = scfg.get("max_calls_per_day", 60)
    u = _usage()
    seen: set[str] = set()
    for _cc, endpoint, key, locs in todo:
        endpoint = endpoint.rstrip("/") + "/"
        for loc in locs:
            for q in scfg.get("queries") or cfg["search"]["queries"]:
                if u["calls"] >= budget:
                    return
                u["calls"] += 1
                (DATA / USAGE).write_text(json.dumps(u), encoding="utf-8")
                r = requests.post(endpoint + key, json={"keywords": q, "location": loc, "page": 1,
                                                         "ResultOnPage": scfg.get("results_per_page", 50)},
                                  headers={"User-Agent": UA, "Content-Type": "application/json"}, timeout=30)
                if r.status_code in (403, 429):
                    raise RuntimeError(f"Jooble refused the request (HTTP {r.status_code}: "
                                       f"{'bad key' if r.status_code == 403 else 'daily limit'})")
                r.raise_for_status()
                for j in r.json().get("jobs", []):
                    job = parse_job(j)
                    if job["external_id"] in seen:  # the same ad comes back for several queries / locations
                        continue
                    seen.add(job["external_id"])
                    if is_recent(job["posted_at"], days):
                        yield job
                time.sleep(0.5)
    fetched("jooble")  # only a fetch that got through counts for min_hours_between
