"""No longer listed (listing.py, plan 15 Dec 2026): ads taken down at the source leave All jobs for their own filter,
and keep their history, Tracker stage and letters. Only clear, official signals mark an ad gone."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import requests

from lock_and_land import listing, pipeline
from lock_and_land.db import DB
from lock_and_land.sources import watchlist

from .test_phase2 import cfg_for_tests, client, db, fake, job, ready  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]


class Resp:
    def __init__(self, status=200, text="", ctype="text/html", data=None):
        self.status_code, self.text, self.headers, self._data = status, text, {"content-type": ctype}, data

    def json(self):
        return self._data


def fake_get(monkeypatch, answers: dict):
    """enrich._get replaced: url -> status or Resp. Records every address asked."""
    asked = []

    def get(url, **kw):
        asked.append(url)
        a = answers.get(url, 200)
        r = a if isinstance(a, Resp) else Resp(a)
        if r.status_code >= 400:
            raise requests.HTTPError(f"{r.status_code}", response=r)
        return r
    monkeypatch.setattr("lock_and_land.enrich._get", get)
    return asked


def add(db, n="1", **kw) -> int:
    db.upsert_job(job(external_id=n, title=f"Endpoint Engineer {n}", **kw))
    return db.conn.execute("SELECT id FROM jobs WHERE external_id=?", (n,)).fetchone()[0]


def age_strike(db, jid, hours=25):
    """Move the first gone answer back in time, as if it came a day ago."""
    d = json.loads(db.job(jid)["listing_json"])
    d["strike"]["at"] = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(timespec="seconds")
    db._write("UPDATE jobs SET listing_json=? WHERE id=?", (json.dumps(d), jid))


GH_API = "https://boards-api.greenhouse.io/v1/boards/acme/jobs/{}"


# ---------------- All jobs: hidden everywhere but its own filter ----------------

def test_listing_gone_hidden_from_queue_and_counts(client, db, fake, tmp_path):  # noqa: F811
    c, _ = client
    jid = ready(db, fake, tmp_path)
    assert [j["id"] for j in c.get("/api/queue").json()["review"]] == [jid]
    listing.mark(db, jid, True)
    assert c.get("/api/queue").json()["review"] == []          # D6: leaves To review
    assert db.count_in_state("needs_review", listed=True) == 0
    row = next(j for j in c.get("/api/jobs").json()["jobs"] if j["id"] == jid)
    assert row["listing"]["gone"] and row["listing"]["by_you"] and row["listing"]["since"]
    assert c.get(f"/api/jobs/{jid}/card").status_code == 200    # the letter is still there to read


def _node():
    return shutil.which("node")


def _groups_js() -> str:
    from lock_and_land.review.pages import render
    html = render("index.html")
    start = html.index("const GROUPS=")
    end = html.index("\n", html.index("const lbadge="))
    return html[start:end]


@pytest.mark.skipif(not _node(), reason="needs node")
def test_listing_gone_filter_shows_only_gone():
    """The page's own group logic, run in node: a gone job is in No longer listed only, Everything included."""
    js = "const esc=s=>String(s);" + _groups_js() + """
const jobs=[{id:1,state:'scored',listing:{gone:false}},{id:2,state:'scored',listing:{gone:true}},
            {id:3,state:'submitted',listing:{gone:true}},{id:4,state:'filtered'}];
const out={};for(const g of Object.keys(GROUPS))out[g]=jobs.filter(j=>inGroup(j,g)).map(j=>j.id);
console.log(JSON.stringify(out));"""
    r = subprocess.run([_node(), "-e", js], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["gone"] == [2, 3]
    assert out["all"] == [1, 4] and out["active"] == [1] and out["applied"] == [] and out["filtered"] == [4]


def test_all_jobs_group_counts_are_counted():
    """Regression (found 15 Dec 2026): the loop that counts each group sat at the end of a // comment line, so
    every group in the dropdown said (0)."""
    from lock_and_land.review.pages import render
    html = render("index.html")
    line = next(l for l in html.splitlines() if "cnt[g]=(cnt[g]||0)+1" in l)
    assert "//" not in line.split("cnt[g]=")[0], line


# ---------------- the checks ----------------

def test_ats_404_marks_gone_after_two_checks(db, monkeypatch):  # noqa: F811
    jid = add(db)
    fake_get(monkeypatch, {GH_API.format(1): 404})
    assert listing.run(db, {}, sleep=lambda s: None)["listing_gone"] == 0
    assert not listing.is_gone(db.job(jid))
    age_strike(db, jid)
    db._write("UPDATE jobs SET listing_checked_at='2000-01-01' WHERE id=?", (jid,))
    assert listing.run(db, {}, sleep=lambda s: None)["listing_gone"] == 1
    j = db.job(jid)
    assert listing.is_gone(j) and listing.info(j)["why"] == "api_404"
    ev = db.events(jid)[-1]
    assert ev["actor"] == "system" and ev["reason"].startswith("ad no longer listed")
    assert ev["from_state"] == ev["to_state"] == j["state"]


def test_single_404_not_enough(db, monkeypatch):  # noqa: F811
    jid = add(db)
    fake_get(monkeypatch, {GH_API.format(1): 404})
    listing.run(db, {}, sleep=lambda s: None)
    db._write("UPDATE jobs SET listing_checked_at='2000-01-01' WHERE id=?", (jid,))
    listing.run(db, {}, sleep=lambda s: None)            # a second 404 within the day: still not enough
    assert not listing.is_gone(db.job(jid))
    fake_get(monkeypatch, {GH_API.format(1): 200})        # and an answer in between clears it
    db._write("UPDATE jobs SET listing_checked_at='2000-01-01' WHERE id=?", (jid,))
    listing.run(db, {}, sleep=lambda s: None)
    assert "strike" not in listing.info(db.job(jid))


def test_410_and_valid_through_mark_gone_at_once(db, monkeypatch):  # noqa: F811
    a = add(db, "1", url="https://careers.example.com/jobs/1")
    b = add(db, "2", url="https://careers.example.com/jobs/2")
    page = ('<html><script type="application/ld+json">{"@type": "JobPosting", "title": "x", '
            '"validThrough": "2020-01-31T00:00"}</script></html>')
    fake_get(monkeypatch, {"https://careers.example.com/jobs/1": 410,
                           "https://careers.example.com/jobs/2": Resp(200, page)})
    assert listing.run(db, {}, sleep=lambda s: None)["listing_gone"] == 2
    assert listing.info(db.job(a))["why"] == "page_410"
    assert listing.info(db.job(b))["why"] == "expired" and listing.info(db.job(b))["valid_through"] == "2020-01-31"


@pytest.mark.parametrize("status", [401, 403, 429, 500, 503, 0])
def test_403_429_5xx_challenge_never_gone(db, monkeypatch, status):  # noqa: F811
    jid = add(db, url="https://careers.example.com/jobs/1")
    if status:
        fake_get(monkeypatch, {"https://careers.example.com/jobs/1": status})
    else:  # a timeout or a refused link
        monkeypatch.setattr("lock_and_land.enrich._get", lambda url, **kw: (_ for _ in ()).throw(requests.Timeout("x")))
    for _ in range(3):
        db._write("UPDATE jobs SET listing_checked_at='2000-01-01' WHERE id=?", (jid,))
        listing.run(db, {}, sleep=lambda s: None)
    j = db.job(jid)
    assert not listing.is_gone(j) and "strike" not in listing.info(j)


def test_never_fetch_sites_not_checked(db, monkeypatch):  # noqa: F811
    add(db, "1", url="https://www.linkedin.com/jobs/view/1")
    add(db, "2", url="https://es.indeed.com/viewjob?jk=2")
    asked = fake_get(monkeypatch, {})
    listing.run(db, {}, sleep=lambda s: None)
    assert asked == []


def test_listing_check_ssrf_guard(db, monkeypatch):  # noqa: F811
    """The checks go through enrich._get (public addresses only, each redirect checked) and nothing else."""
    import lock_and_land.enrich as en
    src = Path(listing.__file__).read_text(encoding="utf-8")
    assert "requests.get(" not in src and "requests.Session(" not in src
    monkeypatch.setattr(requests.Session, "get", lambda *a, **k: pytest.fail("a local address was fetched"))
    for n, url in enumerate(("http://127.0.0.1:11434/api/tags", "http://192.168.1.1/admin", "file:///etc/passwd")):
        jid = add(db, str(n + 1), url=url)
        assert listing.check(dict(db.job(jid)))[0] == listing.NOT_SURE
    assert en.public_url("http://10.0.0.1/") is False


def test_listing_checks_can_be_switched_off(db, monkeypatch):  # noqa: F811
    add(db)
    asked = fake_get(monkeypatch, {GH_API.format(1): 404})
    assert listing.run(db, {"listing": {"check": False}}, sleep=lambda s: None)["listing_checked"] == 0
    assert asked == []


def test_one_request_per_site_every_5_s(db, monkeypatch):  # noqa: F811
    for n in ("1", "2", "3"):
        add(db, n)
    fake_get(monkeypatch, {})
    waits = []
    listing.run(db, {}, sleep=waits.append)
    assert len(waits) == 2 and all(4 < w <= listing.SITE_GAP_S for w in waits)


def test_old_and_filtered_jobs_not_checked(db, monkeypatch):  # noqa: F811
    old = add(db, "1")
    db._write("UPDATE jobs SET fetched_at='2020-01-01T00:00:00+00:00' WHERE id=?", (old,))
    f = add(db, "2")
    db.move(f, "filtered", reason="test")
    asked = fake_get(monkeypatch, {})
    listing.run(db, {}, sleep=lambda s: None)
    assert asked == []


# ---------------- full board feeds (Company watchlist) ----------------

def _gh_board(monkeypatch, ids):
    monkeypatch.setattr(watchlist, "get_json", lambda url, params=None, **kw: {"jobs": [
        {"id": i, "title": "Endpoint Engineer" if i != 99 else "Chef", "absolute_url": f"https://x/{i}",
         "location": {"name": "Remote"}} for i in ids]})


def _cfg_watch():
    return {"search": {"title_any": ["endpoint"], "max_age_days": 30},
            "sources": {"watchlist": {"enabled": True, "companies": [
                {"name": "Acme", "ats": "greenhouse", "board": "acme"}]}}}


def _store(db, ext):
    db.upsert_job({"source": "watchlist", "external_id": ext, "title": f"Endpoint Engineer {ext}",
                   "company": "Acme", "url": "https://x/1"})
    return db.conn.execute("SELECT id FROM jobs WHERE external_id=?", (ext,)).fetchone()[0]


def test_full_board_absence_marks_gone(db, monkeypatch):  # noqa: F811
    keep, gone = _store(db, "gh-acme-1"), _store(db, "gh-acme-2")
    other = _store(db, "gh-acme-inc-5")                     # another board whose name starts the same
    _gh_board(monkeypatch, [1])
    watchlist.BOARDS_SEEN.clear()
    list(watchlist.fetch(_cfg_watch()))
    out = listing.sweep_boards(db, dict(watchlist.BOARDS_SEEN), watchlist.ID_PATTERN)
    assert out["board_gone"] == 1
    assert listing.is_gone(db.job(gone)) and listing.info(db.job(gone))["why"] == "board_drop"
    assert not listing.is_gone(db.job(keep)) and db.job(keep)["last_seen_at"]
    assert not listing.is_gone(db.job(other))


def test_title_filtered_job_not_marked_gone(db, monkeypatch):  # noqa: F811
    """A job your title words now filter out is still on the board: it must not count as taken down."""
    chef = _store(db, "gh-acme-99")
    _gh_board(monkeypatch, [1, 99])
    watchlist.BOARDS_SEEN.clear()
    assert [j["external_id"] for j in watchlist.fetch(_cfg_watch())] == ["gh-acme-1"]
    listing.sweep_boards(db, dict(watchlist.BOARDS_SEEN), watchlist.ID_PATTERN)
    assert not listing.is_gone(db.job(chef))


def test_board_that_failed_is_not_swept(db, monkeypatch):  # noqa: F811
    _store(db, "gh-acme-1")
    monkeypatch.setattr(watchlist, "get_json", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    watchlist.BOARDS_SEEN.clear()
    with pytest.raises(RuntimeError):
        list(watchlist.fetch(_cfg_watch()))
    assert watchlist.BOARDS_SEEN == {}


# ---------------- what is kept, who wins ----------------

def test_gone_keeps_state_stage_letters(client, db, fake, tmp_path):  # noqa: F811
    c, _ = client
    jid = ready(db, fake, tmp_path)
    db.move(jid, "submitted", actor="jean", reason="test")
    db.set_track_stage(jid, "interview")
    before = dict(db.job(jid))
    letters = db.conn.execute("SELECT count(*) FROM applications WHERE job_id=?", (jid,)).fetchone()[0]
    assert c.post(f"/api/jobs/{jid}/listing", json={"gone": True}).status_code == 200
    after = dict(db.job(jid))
    for k in ("state", "status", "cover_letter", "description", "score", "notes"):
        assert after[k] == before[k], k
    assert db.conn.execute("SELECT count(*) FROM applications WHERE job_id=?", (jid,)).fetchone()[0] == letters
    t = c.get("/api/tracker").json()           # D7: applied jobs stay in the Tracker, with the badge data
    row = next(j for j in t["jobs"] if j["id"] == jid)
    assert row["track"] == "interview" and row["listing"]["gone"]


def test_manual_mark_wins_over_checks(db, monkeypatch):  # noqa: F811
    jid = add(db)
    listing.mark(db, jid, True)
    asked = fake_get(monkeypatch, {GH_API.format(1): 200})
    db._write("UPDATE jobs SET listing_checked_at='2000-01-01' WHERE id=?", (jid,))
    listing.run(db, {}, sleep=lambda s: None)
    assert listing.is_gone(db.job(jid)) and asked == []      # yours: not even checked
    listing.mark(db, jid, False)                              # Still listed
    assert not listing.is_gone(db.job(jid))
    assert listing.apply_answer(db, db.job(jid), listing.GONE, "page_410", True) == "unchanged"
    ev = db.events(jid)
    assert [e["actor"] for e in ev[-2:]] == ["jean", "jean"]


def test_reappearing_ad_listed_again(db, monkeypatch):  # noqa: F811
    jid = add(db, url="https://careers.example.com/jobs/1")
    fake_get(monkeypatch, {"https://careers.example.com/jobs/1": 410})
    listing.run(db, {}, sleep=lambda s: None)
    assert listing.is_gone(db.job(jid))
    fake_get(monkeypatch, {"https://careers.example.com/jobs/1": 200})
    db._write("UPDATE jobs SET listing_checked_at='2000-01-01' WHERE id=?", (jid,))
    assert listing.run(db, {}, sleep=lambda s: None)["listing_back"] == 1
    assert not listing.is_gone(db.job(jid))
    assert db.events(jid)[-1]["reason"].startswith("ad listed again")


def test_gone_jobs_not_scored_or_drafted(db, tmp_path):  # noqa: F811
    a = add(db, "1")
    b = add(db, "2")
    db.move(b, "filtered", reason="test")
    db.move(b, "scored", reason="test")
    db.update_job(b, score=99)
    listing.mark(db, a, True)
    listing.mark(db, b, True)
    assert [j["id"] for j in db.in_state("queued", listed=True)] == []
    assert pipeline.letters_due(db, 70, 10) == []
    assert pipeline.prepare_batch(db, cfg_for_tests(tmp_path))["prepared"] == 0


def test_gone_letter_notice_names_only_the_title(db, monkeypatch, fake, tmp_path):  # noqa: F811
    jid = ready(db, fake, tmp_path)
    sent = []
    monkeypatch.setattr("lock_and_land.notify.send", lambda cfg, title, body, path="/", event=None:
                        sent.append((title, body, event)))
    fake_get(monkeypatch, {GH_API.format(1): 410, "https://boards.greenhouse.io/acme/jobs/1": 410})
    listing.apply_answer(db, db.job(jid), listing.GONE, "page_410", True)
    assert len(sent) == 1 and sent[0][2] == "problems" and "Endpoint Engineer" in sent[0][1]
    assert "Dear" not in sent[0][1]                           # never letter text


def test_still_seen_in_feed_updates_last_seen(db):  # noqa: F811
    jid = add(db)
    assert db.job(jid)["last_seen_at"] is None
    db.upsert_job(job(external_id="1", title="Endpoint Engineer 1"))
    assert db.job(jid)["last_seen_at"]


def test_listing_endpoint_refuses_bad_body(client, db):  # noqa: F811
    c, _ = client
    jid = add(db)
    assert c.post(f"/api/jobs/{jid}/listing", json={"gone": "yes"}).status_code == 400
    assert c.post("/api/jobs/9999/listing", json={"gone": True}).status_code == 404


def test_configuration_switch_saves(monkeypatch):
    from lock_and_land import connections as C
    saved = {}
    monkeypatch.setattr(C, "_edit_config", lambda fn: fn(saved))
    assert C.set_listing_check({"check": False})["listing"] == {"check": False}
    assert saved["listing"]["check"] is False
    with pytest.raises(ValueError):
        C.set_listing_check({"check": "off"})


# ---------------- migration ----------------

def test_migration_v5_backup_and_columns(tmp_path):
    from lock_and_land import migrate, sqldb
    p = tmp_path / "old.db"
    DB(p)
    conn = sqldb.connect(p)
    conn.execute("INSERT INTO jobs(source, external_id, dedup_key, title, fetched_at, status, state) "
                 "VALUES ('x','1','k','t','2026-01-01','new','queued')")
    conn.execute("PRAGMA user_version=4")
    conn.commit()
    conn.close()
    import lock_and_land.db as dbm
    dbm._ready.discard(str(p.resolve()))
    out = migrate.migrate(p)
    assert out["from"] == 4 and out["to"] == 5 and Path(out["backup"]).exists()
    d = DB(p)
    cols = {r[1] for r in d.conn.execute("PRAGMA table_info(jobs)")}
    assert {"listing", "listing_json", "listing_checked_at", "last_seen_at"} <= cols
    assert d.conn.execute("SELECT listing FROM jobs").fetchone()[0] is None   # every old job starts listed


def test_privacy_notices_list_the_ad_checks():
    for f in ("PRIVACY.md", "PRIVACIDAD.md", "docs/COMPLIANCE.md"):
        s = (ROOT / f).read_text(encoding="utf-8")
        assert re.search(r"no longer listed|ya no (está )?publicada", s, re.I), f
