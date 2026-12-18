"""Which job sources to search, worked out from where you live and how you want to work.

Every source stays in the app; this only decides which ones are on. Inputs, all from config.yaml (setup page):
- country of residence (profile.country, see regions.residence)
- countries you'd move to (targets.relocation_countries)
- work mode (preferences.work_mode) and remote regions (targets.remote_regions)
- languages (profile.languages)

You can still turn any source on or off on the Configuration page. That choice is saved as
`sources.<name>.user_set: true` and wins over the suggestion until you press "Reset to suggested".
Installs from before this file: a source whose on/off differs from the example config is treated as your choice.

CATALOG says what each source covers. It's the one place to add a source to the selection."""
from __future__ import annotations

from typing import Any

from .. import regions

ANY = "*"

# kind: remote (remote boards, filtered by your regions) | aggregator | national | companies | email
# countries: ISO codes the source has jobs for, or ANY. key: the keychain name of a free key it needs, if any.
# managed=False: never switched by the selection (paid, or needs something set up elsewhere).
CATALOG: dict[str, dict[str, Any]] = {
    "himalayas": {"kind": "remote", "countries": ANY},
    "jobicy": {"kind": "remote", "countries": ANY},
    "weworkremotely": {"kind": "remote", "countries": ANY},
    "workingnomads": {"kind": "remote", "countries": ANY},
    "remoteok": {"kind": "remote", "countries": ANY},
    "remotive": {"kind": "remote", "countries": ANY},
    "hnhiring": {"kind": "remote", "countries": ANY},
    "findwork": {"kind": "remote", "countries": ANY, "key": "FINDWORK_API_KEY"},
    "themuse": {"kind": "national", "countries": {"US", "CA", "GB"}, "remote_too": True},
    "jooble": {"kind": "aggregator", "countries": set(regions.JOOBLE_SITE), "key": "JOOBLE_API_KEY"},
    "careerjet": {"kind": "aggregator", "countries": set(regions.CAREERJET_LOCALE), "key": "CAREERJET_API_KEY"},
    "arbeitnow": {"kind": "national", "countries": {"DE", "AT", "CH"}, "remote_too": True, "remote_area": regions.EUROPE},
    "jobtech": {"kind": "national", "countries": {"SE"}, "languages": ["Swedish"]},
    "getonbrd": {"kind": "national", "countries": regions.LATAM, "remote_too": True, "remote_area": regions.LATAM},
    "usajobs": {"kind": "national", "countries": {"US"}, "key": "USAJOBS_API_KEY"},
    "nav": {"kind": "national", "countries": {"NO"}, "languages": ["Norwegian"]},
    "ba_jobsuche": {"kind": "national", "countries": {"DE"}, "managed": False,
                    "why": "unofficial (no official API), so only on if you turn it on"},
    "job_alerts": {"kind": "email", "countries": ANY, "key": ("GMAIL_TOKEN", "GMAIL_APP_PASSWORD"),
                   "key_word": "Gmail connected"},
    "tyomarkkinatori": {"kind": "national", "countries": {"FI"}, "managed": False,
                        "why": "needs credentials from KEHA-keskus, so only on if you turn it on"},
    "adzuna": {"kind": "aggregator", "countries": ANY, "managed": False, "why": "paid, so only on if you turn it on"},
    "watchlist": {"kind": "companies", "countries": ANY, "managed": False,
                  "why": "searches the companies you list in config.yaml"},
    "linkedin_alerts": {"kind": "email", "countries": ANY, "managed": False, "why": "reads LinkedIn alert emails"},
}

# on/off of each source in config.example.yaml and the old built-in defaults, to tell your own choices apart
EXAMPLE_DEFAULTS = {"jobtech": False, "adzuna": False, "remotive": True, "arbeitnow": True, "himalayas": True,
                    "jobicy": True, "weworkremotely": True, "workingnomads": True, "jooble": False,
                    "remoteok": True, "hnhiring": True, "themuse": True, "careerjet": False, "findwork": False,
                    "linkedin_alerts": True, "watchlist": False,
                    "getonbrd": False, "usajobs": False, "nav": False, "ba_jobsuche": False,
                    "job_alerts": False, "tyomarkkinatori": False}
VERSION = 1


def _has_key(name: str) -> bool:
    from ..config import env
    try:
        return bool(env(name))
    except Exception:
        return False


def _names(ccs) -> str:
    n = [regions.name(c) for c in ccs if regions.name(c)]
    return n[0] if len(n) == 1 else ", ".join(n[:-1]) + " and " + n[-1] if n else ""


def profile(cfg: dict) -> dict:
    p = cfg.get("profile") or {}
    pr = cfg.get("preferences") or {}
    home = regions.residence(cfg)
    return {"home": home, "relocation": regions.relocation(cfg), "work_mode": pr.get("work_mode") or "remote_or_hybrid",
            "languages": [str(x).strip().lower() for x in p.get("languages") or []],
            "remote_regions": (cfg.get("targets") or {}).get("remote_regions") or []}


def suggest(cfg: dict, has_key=_has_key) -> dict[str, dict]:
    """{source: {on, why, needs_key, relevant}} for every source in CATALOG.

    on: the suggestion. relevant: the source covers you, even if it's off because a free key is missing."""
    pf = profile(cfg)
    home, reloc, mode = pf["home"], pf["relocation"], pf["work_mode"]
    targets = [c for c in [home, *reloc] if c]
    out: dict[str, dict] = {}
    for key, c in CATALOG.items():
        if c.get("managed") is False:
            out[key] = {"on": None, "why": c.get("why", ""), "needs_key": False, "relevant": True, "managed": False}
            continue
        cov = c["countries"]
        why, relevant = "", False
        if c["kind"] == "email":
            relevant = True
            from . import job_alerts
            names = [job_alerts.PORTALS[k]["name"] for k in job_alerts.portals_for(cfg)]
            why = "alert emails from " + ", ".join(names)
        elif c["kind"] == "remote":
            relevant = True
            where = regions.name(home) if home else "anywhere"
            why = f"remote jobs open to {where}" if home else "remote jobs open worldwide"
        else:
            hit = [t for t in targets if cov == ANY or t in cov]
            if hit:
                relevant = True
                parts = []
                if home in hit:
                    parts.append(f"you live in {regions.name(home)}")
                moves = [t for t in hit if t != home]
                if moves:
                    parts.append(f"open to moving to {_names(moves)}")
                why = "; ".join(parts)
                need = [lang.lower() for lang in c.get("languages") or []]
                if need and home not in hit and not any(n in lang for n in need for lang in pf["languages"]):
                    relevant, why = False, f"ads are mostly in {c['languages'][0]}, which isn't in your languages"
            elif c.get("remote_too") and mode != "any" and (not c.get("remote_area") or home in c["remote_area"]):
                relevant, why = True, "has remote jobs open to your region"
            else:
                why = "doesn't cover " + (regions.name(home) if home else "your country (set it on Job criteria)")
        if relevant and mode == "remote_only" and c["kind"] == "national" and not c.get("remote_too"):
            relevant, why = False, "mostly on-site jobs, and you asked for remote only"
        needs_key = bool(c.get("key"))
        keys = c["key"] if isinstance(c.get("key"), tuple) else (c.get("key"),)
        on = relevant and (not needs_key or any(has_key(k) for k in keys))
        if relevant and needs_key and not on:
            why += f" ({'connect Gmail' if c.get('key_word') else 'add the free key'} to use it)"
        out[key] = {"on": on, "why": why, "needs_key": needs_key, "relevant": relevant, "managed": True}
    return out


def user_choice(cfg: dict, key: str) -> bool | None:
    """Your own on/off for a source, or None if you left it to the suggestion."""
    s = (cfg.get("sources") or {}).get(key)
    if not isinstance(s, dict) or "enabled" not in s:
        return None
    if s.get("user_set"):
        return bool(s["enabled"])
    if (cfg.get("source_selection") or {}).get("version", 0) >= VERSION:
        return None
    # an install from before automatic selection: an on/off that differs from the example was your choice
    if key in EXAMPLE_DEFAULTS and bool(s["enabled"]) != EXAMPLE_DEFAULTS[key]:
        return bool(s["enabled"])
    return None


def migrate(raw: dict) -> dict:
    """Before writing config.yaml: turn an older install's own choices (see user_choice) into explicit user_set
    flags and mark the file as using automatic selection, so later saves can't be mistaken for your choices."""
    if (raw.get("source_selection") or {}).get("version", 0) >= VERSION:
        return raw
    for key in CATALOG:
        s = (raw.get("sources") or {}).get(key)
        if isinstance(s, dict) and not s.get("user_set") and user_choice(raw, key) is not None:
            s["user_set"] = True
    raw["source_selection"] = {"version": VERSION}
    return raw


def effective(cfg: dict, has_key=_has_key) -> dict[str, dict]:
    """suggest() plus your own choices: {source: {enabled, suggested, why, user_set, ...}}."""
    sug = suggest(cfg, has_key)
    out = {}
    for key, s in sug.items():
        mine = user_choice(cfg, key)
        if not s["managed"]:
            en = bool(((cfg.get("sources") or {}).get(key) or {}).get("enabled", False))
            out[key] = {**s, "enabled": en, "suggested": None, "user_set": False}
        else:
            out[key] = {**s, "enabled": s["on"] if mine is None else mine, "suggested": s["on"],
                        "user_set": mine is not None and mine != s["on"]}
    return out


def apply(cfg: dict, has_key=_has_key) -> dict:
    """Set sources.<name>.enabled in this (in-memory) config to what the selection and your choices say."""
    src = cfg.setdefault("sources", {})
    for key, e in effective(cfg, has_key).items():
        if not isinstance(src.get(key), dict):
            src[key] = {}
        src[key]["enabled"] = bool(e["enabled"])
    return cfg
