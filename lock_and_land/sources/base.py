from __future__ import annotations

import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, TypedDict

import requests
from bs4 import BeautifulSoup

UA = "LockAndLand/0.4 (personal desktop job-search app; low volume)"  # no name or account in it


class SourceUnavailable(RuntimeError):
    """The site closed or walled off its free feed (gone for good or behind a browser check), as opposed to a fetch
    that failed this time. It is shown as Paused, not Failing, and is checked again once a day."""


class Job(TypedDict, total=False):
    source: str
    external_id: str
    title: str
    company: str
    location: str
    remote: bool
    url: str
    apply_email: str
    description: str
    posted_at: str
    kind_hints: dict  # what the job site itself says about the employer or contract: {tag: [weight, why]}


def type_hints(value, site: str) -> dict:
    """A job site's own job-type field ("Contract", ["Full-Time", "Freelance"], "temporary") as kind hints."""
    vals = value if isinstance(value, (list, tuple)) else [value]
    words = " ".join(str(v or "") for v in vals).lower().replace("_", " ").replace("-", " ")
    out: dict = {}
    if "freelance" in words or "self employed" in words:
        out["freelance"] = [3, f"{site}: freelance"]
    elif "contractor" in words or re.search(r"\bcontract\b", words):
        out["freelance"] = [2, f"{site}: contract"]
    if re.search(r"\b(temporary|temp|fixed term)\b", words):
        out["fixed_term"] = [3, f"{site}: temporary"]
    return out


def html_to_text(html: str | None) -> str:
    if not html:
        return ""
    return BeautifulSoup(html, "html.parser").get_text("\n", strip=True)


def whole_body_deadline(r: requests.Response, *args, timeout=None, stream=False, **kwargs) -> requests.Response:
    """Response hook: read the body within the request's timeout in total. requests' own read timeout restarts with
    every byte, so a board that trickles bytes (a tarpit, a broken proxy, a captive portal) would hold the fetch and
    the ingest lock for ever."""
    limit = timeout[1] if isinstance(timeout, tuple) else timeout
    if stream or not limit:
        return r
    deadline = time.monotonic() + max(0.0, float(limit) - r.elapsed.total_seconds())
    # read1 (urllib3 2) returns whatever has arrived instead of waiting for a full chunk; small chunks otherwise
    read1 = getattr(r.raw, "read1", None)
    chunks = []
    try:
        while True:
            chunk = read1(64 * 1024, decode_content=True) if read1 else r.raw.read(1024, decode_content=True)
            if not chunk:
                break
            chunks.append(chunk)
            if time.monotonic() > deadline:
                raise requests.Timeout(f"{r.url} took more than {limit} s to answer")
    except requests.RequestException:
        r.close()
        raise
    except Exception as e:  # urllib3's own read errors: as a requests error, so get_json() retries them
        r.close()
        raise requests.ConnectionError(f"{r.url}: {e}") from e
    r._content, r._content_consumed = b"".join(chunks), True
    return r


def get_json(url: str, params: dict | None = None, headers: dict | None = None, retries: int = 2) -> Any:
    h = {"User-Agent": UA, "Accept": "application/json", **(headers or {})}
    last = None
    for i in range(retries + 1):
        try:
            r = requests.get(url, params=params, headers=h, timeout=30, hooks={"response": whole_body_deadline})
            if r.status_code in (429, 503) and i < retries:
                time.sleep(retry_after(r.headers.get("Retry-After"), 5 * (i + 1)))
                continue
            r.raise_for_status()
            return r.json()
        except requests.RequestException as e:
            last = e
            if i < retries:
                time.sleep(2 * (i + 1))
    raise RuntimeError(f"GET {url} failed: {last}")


def retry_after(value: str | None, default: float, cap: float = 60) -> float:
    """Seconds to wait from a Retry-After header (seconds or an HTTP date), capped, plus a little jitter."""
    import random
    from email.utils import parsedate_to_datetime
    wait = default
    if value:
        try:
            wait = float(value)
        except ValueError:
            try:
                wait = (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds()
            except (TypeError, ValueError):
                wait = default
    return max(0.5, min(cap, wait)) + random.uniform(0, 1)


def cutoff(days: int) -> datetime:
    return datetime.now(timezone.utc) - timedelta(days=days)


def parse_dt(v: Any) -> datetime | None:
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return datetime.fromtimestamp(v, tz=timezone.utc)
    s = str(v).replace("Z", "+00:00")
    try:
        d = datetime.fromisoformat(s)
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def iso_date(v: Any) -> str:
    """A posted date as ISO text. Some boards give Unix time (seconds or milliseconds), as a number or digits: it was
    stored as it came and All jobs showed 1796097326 instead of a date (QA T5)."""
    if v is None or v == "":
        return ""
    if isinstance(v, (int, float)) or (isinstance(v, str) and v.strip().isdigit() and len(v.strip()) >= 9):
        n = float(v)
        if n > 1e11:  # milliseconds
            n /= 1000
        try:
            return datetime.fromtimestamp(n, tz=timezone.utc).isoformat(timespec="seconds")
        except (OverflowError, OSError, ValueError):
            return ""
    return str(v)


def is_recent(v: Any, days: int) -> bool:
    d = parse_dt(v)
    return d is None or d >= cutoff(days)


# Title gate for broad boards (they list every kind of job): config `search.title_any` (the setup wizard's
# "Job title words"), else your search queries. DEFAULT_TITLE_ANY is only the wizard's suggestion for IT roles.
DEFAULT_TITLE_ANY = [
    "sysadmin", "system administrator", "systems administrator", "system engineer", "systems engineer",
    "administrador de sistemas", "técnico de sistemas", "ingeniero de sistemas", "endpoint", "intune", "identity",
    "iam", "okta", "entra", "azure ad", "workplace", "it operations", "it ops", "it lead", "it manager",
    "head of it", "it engineer", "it support engineer", "desktop engineer", "mdm", "jamf", "infrastructure",
    "it administrator", "microsoft 365", "m365", "end user computing", "euc",
]
EU_OK = ["anywhere", "worldwide", "europe", "european union", "eu ", "(eu", "emea", "spain", "españa", "barcelona",
         "cet", "cest", "utc+1", "utc+01"]


def title_ok(title: str, cfg: dict) -> bool:
    import re
    t = f" {(title or '').lower()} "
    s = cfg.get("search", {})
    words = s.get("title_any") or s.get("queries") or DEFAULT_TITLE_ANY
    return any(re.search(rf"(?<![a-z]){re.escape(w.lower())}(?![a-z])", t) for w in words)


def location_ok(loc: str, allowed: list[str] | None = None) -> bool:
    """Empty location = unrestricted. Otherwise one of the allowed words must appear."""
    l = f" {(loc or '').lower()} "
    return not l.strip() or any(a in l for a in (allowed or EU_OK))


def throttled(name: str, hours: float) -> bool:
    """True if this source already fetched within `hours` (most boards refresh daily and ask for low volume).
    Only a fetch that got through counts (fetched() at its end): a fetch that failed, for example while the PC was
    still offline after waking up, is tried again on the next tick instead of skipping the board for a day."""
    from ..config import DATA
    stamp = DATA / f"{name}_last_fetch.txt"
    try:
        return time.time() - float(stamp.read_text() or 0) < hours * 3600
    except (OSError, ValueError):
        return False


def fetched(name: str) -> None:
    """Record that this source fetched successfully just now (see throttled())."""
    from ..config import DATA
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / f"{name}_last_fetch.txt").write_text(str(time.time()))
