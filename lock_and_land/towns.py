"""Towns near a point, from the town list shipped with the app. No network, no keys, no waiting.

The list is GeoNames cities500 (every populated place with 500+ people, CC BY 4.0, https://www.geonames.org/),
compacted by packaging/make_places.py into geodata/places.tsv.gz. It loads once (under a second) the first time it is
needed; after that finding every town within 50 km takes about 10 ms.

near()     towns within a radius, nearest first, for the Job criteria commute chips.
locate()   the town an ad's location names, nearest to home when several share the name.
distance() km from home to an ad's location, for the Distance filter in All jobs."""
from __future__ import annotations

import gzip
import math
import threading
from pathlib import Path

DATA = Path(__file__).resolve().parent / "geodata" / "places.tsv.gz"
CREDIT = "Town list: GeoNames (geonames.org), CC BY 4.0"
VILLAGE_KM = 25       # within this many km every place counts; beyond it only places with SMALL_TOWN+ people
SMALL_TOWN = 2000
LIMIT = 300

_lock = threading.Lock()
_rows: list[tuple] | None = None
_cells: dict[tuple[int, int], list[int]] = {}
_by_name: dict[str, list[int]] = {}


class TownsUnavailable(RuntimeError):
    pass


def _fold(s: str) -> str:
    from .places import fold
    return fold(s)


def _load() -> list[tuple]:
    """(name, lat, lon, country, population, alts) per place, plus a 1-degree grid and a name index."""
    global _rows
    if _rows is not None:
        return _rows
    with _lock:
        if _rows is not None:
            return _rows
        try:
            text = gzip.decompress(DATA.read_bytes()).decode("utf-8")
        except (OSError, EOFError, ValueError) as e:
            raise TownsUnavailable("The town list that comes with the app is missing or damaged. Reinstall "
                                   "Lock & Land, or type your towns by hand") from e
        rows, cells = [], {}
        for line in text.split("\n"):
            p = line.split("\t")
            if len(p) < 6:
                continue
            try:
                lat, lon, pop = float(p[1]), float(p[2]), int(p[4] or 0)
            except ValueError:
                continue
            i = len(rows)
            alts = tuple(a for a in p[5].split("|") if a)
            rows.append((p[0], lat, lon, p[3], pop, alts))
            cells.setdefault((math.floor(lat), math.floor(lon)), []).append(i)
        _cells.clear()
        _cells.update(cells)
        _rows = rows
    return _rows


def _names() -> dict[str, list[int]]:
    """Folded name and other names -> places. Built on the first locate() only (it takes ~2 s), so the commute
    chips never wait for it."""
    rows = _load()
    if _by_name:
        return _by_name
    with _lock:
        if not _by_name:
            names: dict[str, list[int]] = {}
            for i, r in enumerate(rows):
                for n in (r[0], *r[5]):
                    f = _fold(n)
                    if f:  # names in other scripts fold to nothing: never index those under ""
                        names.setdefault(f, []).append(i)
            _by_name.update(names)
    return _by_name


def km_between(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p = math.pi / 180
    a = (math.sin((lat2 - lat1) * p / 2) ** 2 +
         math.cos(lat1 * p) * math.cos(lat2 * p) * math.sin((lon2 - lon1) * p / 2) ** 2)
    return 12742 * math.asin(min(1.0, math.sqrt(a)))


def near(lat: float, lon: float, km: float, limit: int = LIMIT) -> list[dict]:
    """Towns and villages within km of a point, nearest first. Beyond VILLAGE_KM only places with SMALL_TOWN+
    people, so a 100 km circle gives the towns people commute from, not 2,000 hamlets."""
    rows = _load()
    lat, lon, km = float(lat), float(lon), max(1.0, min(float(km), 150.0))
    dlat = km / 111.0
    dlon = km / max(1.0, 111.32 * math.cos(math.radians(lat)))
    out = []
    for cy in range(math.floor(lat - dlat), math.floor(lat + dlat) + 1):
        for cx in range(math.floor(lon - dlon), math.floor(lon + dlon) + 1):
            for i in _cells.get((cy, cx), ()):
                name, la, lo, cc, pop, alts = rows[i]
                if abs(la - lat) > dlat or abs(lo - lon) > dlon:
                    continue
                d = km_between(lat, lon, la, lo)
                if d > km or (d > VILLAGE_KM and pop < SMALL_TOWN):
                    continue
                out.append({"name": name, "km": round(d, 1), "population": pop, "country": cc, "alt": list(alts)})
    out.sort(key=lambda t: (t["km"], -t["population"]))
    return out[:limit]


def _known() -> dict[str, str]:
    """Other names ads use -> official name, from places.KNOWN ("gerona" -> "girona", "san cugat" -> ...)."""
    from .places import KNOWN
    return {alt: official for official, alts in KNOWN.items() for alt in alts}


def locate(text: str, home: tuple[float, float] | None = None, country: str | None = None) -> dict | None:
    """The place an ad's location names ("Terrassa", "Sabadell, Barcelona", "Sant Cugat del Vallès (hybrid)").
    Tries the first comma part, then the whole text. When several places share the name, the one nearest to
    home wins (or the biggest one in `country`, then anywhere)."""
    if not text:
        return None
    rows, names = _load(), _names()
    parts = [x for x in (text.split(",")[0], text.split("(")[0], text) if x and x.strip()]
    for part in parts:
        f = _fold(part.strip())
        k = _known().get(f)
        ids = (names.get(f, []) + (names.get(k, []) if k else [])) if f else []
        if not ids:
            continue
        cand = [rows[i] for i in ids]
        if country:
            cand = [r for r in cand if r[3] == country] or cand
        if home:
            best = min(cand, key=lambda r: km_between(home[0], home[1], r[1], r[2]))
        else:
            best = max(cand, key=lambda r: r[4])
        return {"name": best[0], "lat": best[1], "lon": best[2], "country": best[3], "population": best[4]}
    return None


def distance(text: str, home: tuple[float, float]) -> float | None:
    """km from home to the place an ad names, or None when it names no town we know."""
    pl = locate(text, home)
    return None if pl is None else round(km_between(home[0], home[1], pl["lat"], pl["lon"]), 1)
