from __future__ import annotations

import logging
from typing import Callable, Iterator

from .base import Job, SourceUnavailable
from . import (adzuna, arbeitnow, ba_jobsuche, careerjet, findwork, getonbrd, himalayas, hnhiring, job_alerts, jobicy, jobtech, jooble,
               linkedin_alerts, nav, remoteok, remotive, themuse, tyomarkkinatori, usajobs, watchlist, weworkremotely, workingnomads)

log = logging.getLogger(__name__)
LAST_STATS: dict[str, str] = {}  # source -> "ok: N jobs" | "failed: reason" | "unavailable: reason" (fetch_all)
FAILS_FILE = "source_fails.json"  # in data/: source -> fetches failed in a row (gone once it works again)
PAUSED_FILE = "source_paused.json"  # in data/: source -> why the site's free feed is closed (gone once it works)
SOURCE_ALERT_AFTER = 3

REGISTRY: dict[str, Callable[[dict], Iterator[Job]]] = {
    "jobtech": jobtech.fetch,
    "adzuna": adzuna.fetch,
    "remotive": remotive.fetch,
    "arbeitnow": arbeitnow.fetch,
    "linkedin_alerts": linkedin_alerts.fetch,
    "himalayas": himalayas.fetch,
    "jobicy": jobicy.fetch,
    "weworkremotely": weworkremotely.fetch,
    "workingnomads": workingnomads.fetch,
    "jooble": jooble.fetch,
    "watchlist": watchlist.fetch,
    "remoteok": remoteok.fetch,
    "hnhiring": hnhiring.fetch,
    "themuse": themuse.fetch,
    "careerjet": careerjet.fetch,
    "findwork": findwork.fetch,
    "getonbrd": getonbrd.fetch,
    "usajobs": usajobs.fetch,
    "nav": nav.fetch,
    "ba_jobsuche": ba_jobsuche.fetch,
    "job_alerts": job_alerts.fetch,
    "tyomarkkinatori": tyomarkkinatori.fetch,
}


# Kept for older code and tests; which sources are on now comes from sources/select.py (where you live, how you
# want to work, and your own on/off choices on the Configuration page).
DEFAULT_ON = {"himalayas", "jobicy", "weworkremotely", "workingnomads", "remoteok", "hnhiring", "themuse"}


def with_defaults(cfg: dict) -> dict:
    """Set each source's on/off in this in-memory config from the automatic selection plus your own choices."""
    from . import select
    return select.apply(cfg)


def fail_counts() -> dict[str, int]:
    from .. import notify
    d = notify._load(FAILS_FILE, {})
    return {k: v for k, v in d.items() if isinstance(v, int)} if isinstance(d, dict) else {}


def paused_sources() -> dict[str, str]:
    """Sites whose free feed is closed (SourceUnavailable): name -> reason. Shown as Paused, never as Failing."""
    from .. import notify
    d = notify._load(PAUSED_FILE, {})
    return {k: v for k, v in d.items() if isinstance(v, str)} if isinstance(d, dict) else {}


def record_source_results(stats: dict[str, str]) -> list[str]:
    """Count failed fetches in a row per site (a success resets it). Returns the sites that just reached
    SOURCE_ALERT_AFTER, so they are announced once. A failing site is never turned off. A site whose free feed
    is closed ("unavailable: ...") is remembered as paused instead: it is not a failure and raises no alert."""
    from .. import notify
    hit = []
    with notify._lock:
        counts = fail_counts()
        paused = paused_sources()
        before = dict(paused)
        for name, s in stats.items():
            if s.startswith("unavailable"):
                counts.pop(name, None)
                paused[name] = s.partition(": ")[2] or s
                continue
            paused.pop(name, None)
            if not s.startswith("failed"):
                counts.pop(name, None)
                continue
            counts[name] = counts.get(name, 0) + 1
            if counts[name] == SOURCE_ALERT_AFTER:
                hit.append(name)
        if stats:
            notify._save(FAILS_FILE, counts)
        if paused != before:
            notify._save(PAUSED_FILE, paused)
    return hit


def _run_source(name: str, fn, cfg: dict) -> list[Job]:
    """One source, fully read into a list (runs on a worker thread; the database is written by the caller)."""
    jobs = list(fn(cfg))
    log.info("source %s: %d jobs", name, len(jobs))
    return jobs


def fetch_all(cfg: dict) -> Iterator[Job]:
    """All enabled sources, a few at a time (limits.fetch_workers, default 4): one slow or retrying board no longer
    holds up the others. Jobs are yielded on the calling thread as each source finishes, so the database is only
    ever written from one thread. One broken source never stops the run."""
    from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
    LAST_STATS.clear()
    with_defaults(cfg)
    todo = [(n, f) for n, f in REGISTRY.items() if (cfg.get("sources", {}).get(n) or {}).get("enabled", False)]
    if not todo:
        return
    workers = max(1, min(len(todo), int((cfg.get("limits") or {}).get("fetch_workers", 4))))
    from ..shutdown import stopping
    pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="fetch")
    futs = {pool.submit(_run_source, n, f, cfg): n for n, f in todo}
    pending = set(futs)
    try:
        while pending:
            done, pending = wait(pending, timeout=0.5, return_when=FIRST_COMPLETED)
            if stopping():  # quitting: don't wait for the boards still answering, drop what they'd bring
                log.info("fetch stopped: the app is quitting")
                return
            for fut in done:
                name = futs[fut]
                try:
                    jobs = fut.result()
                except SourceUnavailable as e:  # the site closed its free feed: paused, not failing
                    from ..secrets import redact
                    log.info("source %s paused: %s", name, redact(e))
                    LAST_STATS[name] = f"unavailable: {redact(e)[:200]}"
                    continue
                except Exception as e:  # one broken source must not kill the run
                    from ..secrets import redact
                    log.warning("source %s failed: %s", name, redact(e))
                    LAST_STATS[name] = f"failed: {redact(e)[:200]}"
                    continue
                LAST_STATS[name] = f"ok: {len(jobs)} jobs"
                yield from jobs
    finally:
        pool.shutdown(wait=not stopping(), cancel_futures=True)
