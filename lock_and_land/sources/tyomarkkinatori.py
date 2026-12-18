"""Työmarkkinatori (Finland's public job market, KEHA-keskus) job-posting search API, version 2. Opt-in.

The API is free but not open: you accept its terms and send KEHA-keskus an activation notice
(tyomarkkinatori.fi, "Työpaikkailmoitusten rajapinnat"); they send credentials securely and may need your IP
address. Save what they send on the Configuration page as TMT_API_KEY: a subscription key is sent as the
KIPA-Subscription-Key header, a token that looks like a JWT ("eyJ...") as a Bearer token (their two documents
disagree on which one the gateway wants). Terms: name the source ("Lähde: Työmarkkinatorin
asiakastietojärjestelmä"), drop removed postings, don't pass postings on to third parties.

POST with a JSON filter (PUBLISHED, published since max_age_days); the answer is NDJSON, one posting per line. The
API has no keyword search, so titles are matched here. Built from the published OpenAPI description (Nov 2026),
not yet tried with real credentials."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Iterator

import requests

from ..config import env
from .base import UA, Job, fetched, is_recent, throttled, title_ok

URL = "https://api.ahtp.fi/kipa/p67/v2/jobpostings"
SITE = "https://tyomarkkinatori.fi/henkiloasiakkaat/avoimet-tyopaikat"
SOURCE_NOTE = "Lähde: Työmarkkinatorin asiakastietojärjestelmä"


def _text(v, langs=("en", "fi", "sv")) -> str:
    """Localized values come as {"fi": ..., "sv": ..., "en": ...} (or a plain string)."""
    if isinstance(v, str):
        return v
    if isinstance(v, dict):
        for k in langs:
            if v.get(k):
                return str(v[k])
        return next((str(x) for x in v.values() if isinstance(x, str) and x), "")
    return ""


def headers(key: str) -> dict:
    h = {"User-Agent": UA, "Content-Type": "application/json", "Accept": "application/x-ndjson"}
    if re.match(r"^eyJ[\w-]+\.[\w-]+\.[\w-]+$", key):
        h["Authorization"] = f"Bearer {key}"
    else:
        h["KIPA-Subscription-Key"] = key
    return h


def parse_posting(p: dict) -> Job:
    pos, loc, app = p.get("position") or {}, p.get("location") or {}, p.get("application") or {}
    meta = p.get("metadata") or {}
    comp = (p.get("client") or {}).get("company") or (p.get("owner") or {}).get("company") or ""
    place = loc.get("workplacePostOffice") or _text(loc.get("workplaceName")) or ""
    title = _text(pos.get("title"))
    desc = _text(pos.get("jobDescription"))
    remote = bool(re.search(r"\b(etätyö|remote|distansarbete)\b", f"{title} {desc}", re.I))
    return Job(source="tyomarkkinatori", external_id=str(meta.get("externalId") or ""), title=title,
               company=_text(comp) if not isinstance(comp, str) else comp,
               location=(f"{place}, Finland" if place else "Finland"), remote=remote,
               url=app.get("url") or SITE, description=f"{desc}\n\n{SOURCE_NOTE}".strip(),
               posted_at=app.get("published") or meta.get("created") or "")


def fetch(cfg: dict) -> Iterator[Job]:
    key = env("TMT_API_KEY")
    if not key:
        raise RuntimeError("Työmarkkinatori needs the credentials KEHA-keskus sends you: add them on Configuration")
    scfg = cfg["sources"]["tyomarkkinatori"]
    if throttled("tyomarkkinatori", scfg.get("min_hours_between", 12)):
        return
    days = int(cfg["search"].get("max_age_days", 14))
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
    body = {"onlyStatus": "PUBLISHED", "published": {"from": since}}
    if scfg.get("municipalities"):
        body["municipalityIn"] = list(scfg["municipalities"])[:10]
    with requests.post(scfg.get("url", URL), json=body, headers=headers(key), timeout=60, stream=True) as r:
        if r.status_code in (401, 403):
            raise RuntimeError(f"Työmarkkinatori refused the credentials (HTTP {r.status_code})")
        r.raise_for_status()
        n = 0
        for line in r.iter_lines(decode_unicode=True):
            if not line or not line.strip():
                continue
            try:
                p = json.loads(line)
            except ValueError:
                continue
            job = parse_posting(p)
            if job["external_id"] and title_ok(job["title"], cfg) and is_recent(job["posted_at"], days):
                yield job
                n += 1
                if n >= scfg.get("max_jobs", 300):
                    break
    fetched("tyomarkkinatori")  # only a fetch that got through counts for min_hours_between
