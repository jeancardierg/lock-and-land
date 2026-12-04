"""Employer review links for a company name: Glassdoor, Indeed, Comparably and Kununu search pages.

The app never fetches these sites (their terms forbid automated access, and glassdoor.* stays on enrich.NEVER).
It only builds search links; the user opens them in their own browser from the hover card on a company name.
No score is fetched or stored.

Settings live in config.yaml under `review_links:`; DEFAULTS are the values tuned in the mock-up (3 Dec 2026).
"""
from __future__ import annotations

import copy
import re
import unicodedata
from urllib.parse import quote_plus

from . import regions

SITES: dict[str, str] = {"glassdoor": "Glassdoor", "indeed": "Indeed", "comparably": "Comparably", "kununu": "Kununu"}
DACH = {"DE", "AT", "CH"}
TRIGGERS = ("hover", "click")
PLACEMENTS = ("auto", "above", "below")
CUES = ("icon", "underline", "none")
STYLES = ("list", "buttons")
SPOTS = ("review", "apply", "all_jobs", "tracker")

DEFAULTS: dict = {
    "enabled": True,
    "sites": [{"id": "glassdoor", "on": True}, {"id": "indeed", "on": True},
              {"id": "comparably", "on": True}, {"id": "kununu", "on": True}],
    "kununu_dach_only": True,
    "trigger": "hover",
    "delay_ms": 650,
    "placement": "auto",
    "cue": "icon",
    "style": "list",
    "width_px": 200,
    "initials": True,
    "footer_note": True,
    "spots": {s: True for s in SPOTS},
}

# country sites; anything else uses the international site
GLASSDOOR = {"ES": "www.glassdoor.es", "DE": "www.glassdoor.de", "AT": "www.glassdoor.at", "CH": "www.glassdoor.ch",
             "GB": "www.glassdoor.co.uk", "IE": "www.glassdoor.ie", "FR": "www.glassdoor.fr", "NL": "www.glassdoor.nl",
             "BE": "www.glassdoor.be", "IT": "www.glassdoor.it", "CA": "www.glassdoor.ca", "AU": "www.glassdoor.com.au",
             "IN": "www.glassdoor.co.in", "MX": "www.glassdoor.com.mx", "BR": "www.glassdoor.com.br"}
INDEED = {"ES": "es.indeed.com", "DE": "de.indeed.com", "AT": "at.indeed.com", "CH": "ch.indeed.com",
          "GB": "uk.indeed.com", "IE": "ie.indeed.com", "FR": "fr.indeed.com", "NL": "nl.indeed.com",
          "BE": "be.indeed.com", "IT": "it.indeed.com", "PT": "pt.indeed.com", "CA": "ca.indeed.com",
          "AU": "au.indeed.com", "IN": "in.indeed.com", "MX": "mx.indeed.com", "BR": "br.indeed.com"}
KUNUNU = {"AT": "at", "CH": "ch"}  # kununu.com/<cc>/; Germany and everything else: /de/

# legal-form endings, dropped from the search text only ("Acme Spain S.L." -> "Acme Spain")
_SUFFIX = re.compile(
    r"[\s,]+(?:s\.?\s?l\.?\s?u?\.?|s\.?\s?a\.?\s?u?\.?|s\.?\s?c\.?\s?p\.?|gmbh(?:\s*&\s*co\.?\s*kg)?|ag|kg|se|ltd\.?|limited|"
    r"plc|inc\.?|incorporated|llc|l\.?l\.?p\.?|corp\.?|b\.?\s?v\.?|n\.?\s?v\.?|sas|sarl|s\.?\s?p\.?\s?a\.?|s\.?\s?r\.?\s?l\.?|"
    r"oy|ab|as|a/s|aps|pty\.?(?:\s*ltd\.?)?)$", re.I)


def clean_name(name: str | None) -> str:
    """Company name as a search term: legal suffixes and stray punctuation dropped, spaces tidied."""
    s = " ".join(str(name or "").replace(" ", " ").split()).strip(" ,.-")
    prev = None
    while s and s != prev:
        prev = s
        s = _SUFFIX.sub("", s).strip(" ,.-")
    return s or " ".join(str(name or "").split())


def _fold(s: str) -> str:
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()


def country_of(location: str | None) -> str:
    """Best guess at the ISO country of a job location ("Barcelona, Spain" -> "ES"); "" when unknown or remote-only."""
    parts = [p.strip() for p in re.split(r"[,/|·()\-–]", str(location or "")) if p.strip()]
    for p in reversed(parts):
        cc = regions.code(p)
        if cc:
            return cc
    return ""


def settings(cfg: dict | None) -> dict:
    """The saved settings over DEFAULTS, cleaned: unknown sites dropped, missing sites added (off), values clamped."""
    out = copy.deepcopy(DEFAULTS)
    raw = (cfg or {}).get("review_links")
    if not isinstance(raw, dict):
        return out
    for k in ("enabled", "kununu_dach_only", "initials", "footer_note"):
        if k in raw:
            out[k] = bool(raw[k])
    for k, allowed in (("trigger", TRIGGERS), ("placement", PLACEMENTS), ("cue", CUES), ("style", STYLES)):
        if raw.get(k) in allowed:
            out[k] = raw[k]
    for k, lo, hi in (("delay_ms", 0, 1000), ("width_px", 200, 380)):
        try:
            out[k] = max(lo, min(hi, int(raw[k])))
        except (KeyError, TypeError, ValueError):
            pass
    if isinstance(raw.get("sites"), list):
        seen, sites = set(), []
        for s in raw["sites"]:
            if isinstance(s, dict) and s.get("id") in SITES and s["id"] not in seen:
                seen.add(s["id"])
                sites.append({"id": s["id"], "on": bool(s.get("on", True))})
        sites += [{"id": i, "on": False} for i in SITES if i not in seen]
        out["sites"] = sites
    if isinstance(raw.get("spots"), dict):
        for s in SPOTS:
            if s in raw["spots"]:
                out["spots"][s] = bool(raw["spots"][s])
    return out


def validate(body: dict) -> dict:
    """Settings sent from the Configuration page; refuses anything the page can't send. Returns the clean dict."""
    if not isinstance(body, dict):
        raise ValueError("Settings must be an object")
    for k, allowed in (("trigger", TRIGGERS), ("placement", PLACEMENTS), ("cue", CUES), ("style", STYLES)):
        if k in body and body[k] not in allowed:
            raise ValueError(f"{k}: choose one of {', '.join(allowed)}")
    for k, lo, hi in (("delay_ms", 0, 1000), ("width_px", 200, 380)):
        if k in body:
            try:
                v = int(body[k])
            except (TypeError, ValueError):
                raise ValueError(f"{k} must be a number") from None
            if not lo <= v <= hi:
                raise ValueError(f"{k} must be between {lo} and {hi}")
    if "sites" in body:
        if not isinstance(body["sites"], list) or any(not isinstance(s, dict) or s.get("id") not in SITES
                                                      for s in body["sites"]):
            raise ValueError("Unknown review site")
    if "spots" in body and (not isinstance(body["spots"], dict) or set(body["spots"]) - set(SPOTS)):
        raise ValueError("Unknown place in the app")
    return settings({"review_links": body})


def url(site: str, company: str, cc: str = "") -> str:
    """Search URL for one site. Only search pages: the app never knows a company's exact review page."""
    q = quote_plus(clean_name(company))
    cc = (cc or "").upper()
    if site == "glassdoor":
        return f"https://{GLASSDOOR.get(cc, 'www.glassdoor.com')}/Search/results.htm?keyword={q}"
    if site == "indeed":
        return f"https://{INDEED.get(cc, 'www.indeed.com')}/companies/search?q={q}"
    if site == "comparably":
        return f"https://www.comparably.com/search?q={q}"
    if site == "kununu":
        return f"https://www.kununu.com/{KUNUNU.get(cc, 'de')}/search?q={q}"
    raise ValueError(f"Unknown review site {site!r}")


def links(company: str | None, location: str | None, cfg: dict | None, st: dict | None = None) -> list[dict]:
    """Links for the hover card, in the saved order. Empty when switched off or the company is unknown."""
    st = st or settings(cfg)
    name = clean_name(company)
    if not st["enabled"] or not name or _fold(name) in ("", "-", "—", "n/a", "unknown", "confidential"):
        return []
    cc = country_of(location)
    out = []
    for s in st["sites"]:
        if not s["on"]:
            continue
        if s["id"] == "kununu" and st["kununu_dach_only"] and cc not in DACH:
            continue
        out.append({"id": s["id"], "name": SITES[s["id"]], "url": url(s["id"], company or "", cc)})
    return out


def ui(cfg: dict | None) -> dict:
    """What the review page needs to draw the card (no links: those come with each job)."""
    st = settings(cfg)
    return {k: st[k] for k in ("enabled", "trigger", "delay_ms", "placement", "cue", "style", "width_px",
                               "initials", "footer_note", "spots")}
