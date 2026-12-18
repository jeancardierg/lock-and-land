"""NAV job vacancy feed (Norway's public employment service, arbeidsplassen.no). Free, no account.

By default the app uses NAV's public token (fetched from pam-stilling-feed.nav.no/api/publicToken; NAV rotates it
now and then, so it is fetched again when refused). If you have your own token from NAV (by email to NAV, agreeing
to their terms), save it on the Configuration page as NAV_API_TOKEN and it is used instead.

The feed is a change log of pages (about 1000 changes each) that starts in 2023 and ignores If-Modified-Since (checked
Nov 2026). So the first run reads the newest page (?last=true) and remembers its id; later runs re-read that page and
follow next_url to every newer one. We keep ACTIVE ads whose title matches your search, then read their details. Terms: inactive ads must not be
kept searchable; the review queue already drops ads older than max_age_days. Finn.no ads are not in this feed."""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone
from typing import Iterator

import requests

from ..config import DATA, env
from .base import UA, Job, fetched, html_to_text, is_recent, throttled, title_ok

BASE = "https://pam-stilling-feed.nav.no"
TOKEN_URL = BASE + "/api/publicToken"
AD_URL = "https://arbeidsplassen.nav.no/stillinger/stilling/{uuid}"
STATE = "nav_feed.json"
_JWT = re.compile(r"eyJ[\w-]+\.[\w-]+\.[\w-]+")


def public_token(refresh: bool = False) -> str:
    f = DATA / "nav_public_token.txt"
    if not refresh:
        try:
            t = f.read_text(encoding="utf-8").strip()
            if t:
                return t
        except OSError:
            pass
    r = requests.get(TOKEN_URL, headers={"User-Agent": UA}, timeout=20)
    r.raise_for_status()
    m = _JWT.search(r.text)
    if not m:
        raise RuntimeError("NAV's public token page changed; update the app")
    DATA.mkdir(parents=True, exist_ok=True)
    f.write_text(m.group(0), encoding="utf-8")
    return m.group(0)


def _get(path: str, token_box: list, extra: dict | None = None) -> requests.Response:
    url = path if path.startswith("http") else BASE + path
    for attempt in range(2):
        h = {"User-Agent": UA, "Accept": "application/json", "Authorization": f"Bearer {token_box[0]}", **(extra or {})}
        r = requests.get(url, headers=h, timeout=30)
        if r.status_code in (401, 403) and attempt == 0 and not env("NAV_API_TOKEN"):
            token_box[0] = public_token(refresh=True)  # the public token rotated
            continue
        if r.status_code == 429:
            time.sleep(5)
            continue
        return r
    return r


def parse_detail(uuid: str, d: dict) -> Job:
    a = d.get("ad_content") or d.get("json") or d
    locs = a.get("workLocations") or []
    place = ", ".join(dict.fromkeys(x for loc in locs for x in [loc.get("city") or loc.get("municipal") or ""] if x))
    text = html_to_text(a.get("description") or "")
    remote = bool(re.search(r"\b(hjemmekontor|remote|fjernarbeid)\b", f"{a.get('title', '')} {text}", re.I))
    return Job(source="nav", external_id=uuid, title=a.get("title") or "",
               company=(a.get("employer") or {}).get("name") or "",
               location=(place + ", Norway") if place else "Norway", remote=remote,
               url=AD_URL.format(uuid=uuid), description=text,
               posted_at=a.get("published") or a.get("updated") or "", kind_hints=engagement_hints(a.get("engagementtype")))


def engagement_hints(kind) -> dict:
    """NAV's engagementtype: Fast (permanent), Vikariat, Engasjement, Prosjekt, Sesong (fixed-term),
    Selvstendig næringsdrivende (self-employed)."""
    k = str(kind or "").lower()
    if "selvstendig" in k:
        return {"freelance": [3, f"NAV: {kind}"]}
    if any(w in k for w in ("vikariat", "engasjement", "prosjekt", "sesong")):
        return {"fixed_term": [3, f"NAV: {kind}"]}
    return {}


def _state() -> dict:
    try:
        return json.loads((DATA / STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def fetch(cfg: dict) -> Iterator[Job]:
    scfg = cfg["sources"]["nav"]
    if throttled("nav", scfg.get("min_hours_between", 12)):
        return
    days = int(cfg["search"].get("max_age_days", 14))
    token = [env("NAV_API_TOKEN") or public_token()]
    st = _state()
    r = _get(f"/api/v1/feed/{st['page']}" if st.get("page") else "/api/v1/feed?last=true", token)
    if r.status_code == 404 and st.get("page"):  # the remembered page is gone: start again from the newest
        r = _get("/api/v1/feed?last=true", token)
    picked: dict[str, str] = {}
    pages = 0
    while r is not None and r.status_code == 200 and pages < scfg.get("max_pages", 40):
        page = r.json()
        pages += 1
        if page.get("id"):
            st["page"] = page["id"]
        for it in page.get("items") or []:
            fe = it.get("_feed_entry") or {}
            uid = fe.get("uuid") or it.get("id")
            if not uid:
                continue
            if fe.get("status") != "ACTIVE":
                picked.pop(uid, None)
                continue
            if title_ok(fe.get("title") or it.get("title") or "", cfg):
                picked[uid] = it.get("url") or f"/api/v1/feedentry/{uid}"
        nxt = page.get("next_url")
        if not nxt:
            break
        r = _get(nxt, token)
    if r is not None and r.status_code not in (200, 304):
        raise RuntimeError(f"NAV feed answered HTTP {r.status_code}")
    st["last_run"] = datetime.now(timezone.utc).isoformat()
    (DATA / STATE).write_text(json.dumps(st), encoding="utf-8")
    for uid, path in list(picked.items())[:scfg.get("max_details", 80)]:
        d = _get(path, token)
        if d.status_code != 200:
            continue
        body = d.json()
        if (body.get("status") or "ACTIVE") != "ACTIVE":
            continue
        job = parse_detail(uid, body)
        if job["title"] and is_recent(job["posted_at"], days):
            yield job
        time.sleep(0.2)
    fetched("nav")  # only a fetch that got through counts for min_hours_between
