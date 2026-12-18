"""Reliability re-audit R7, R11, R12: a job site that keeps failing is announced once and marked on Configuration;
the letter tick asks the database only for the jobs it will draft; fail counters survive a restart."""
import pytest

from lock_and_land import notify, pipeline, sources, tasks
from lock_and_land.config import DATA
from lock_and_land.db import DB


@pytest.fixture(autouse=True)
def clean():
    files = (sources.FAILS_FILE, pipeline.FAILS_FILE, tasks.NOTIFIED_FILE)
    for f in files:
        (DATA / f).unlink(missing_ok=True)
    pipeline._fails.clear()
    tasks._notified.clear()
    yield
    for f in files:
        (DATA / f).unlink(missing_ok=True)
    pipeline._fails.clear()
    tasks._notified.clear()


# ---------------- R7: job sites that keep failing ----------------

def test_site_failing_three_times_alerts_once_and_resets(monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "send", lambda cfg, title, body, path="/", event=None: sent.append((body, event)))
    bad = {"themuse": "failed: 500", "remoteok": "ok: 3 jobs"}
    for _ in range(5):
        pipeline._alert_failing_sources({}, sources.record_source_results(bad))
    assert sent == [("themuse failed 3 times in a row. See Job sites on the Configuration page.", "problems")]
    assert sources.fail_counts() == {"themuse": 5}
    sources.record_source_results({"themuse": "ok: 1 jobs"})
    assert sources.fail_counts() == {}


def test_job_sites_card_shows_the_failing_mark(monkeypatch):
    from lock_and_land import connections
    for _ in range(3):
        sources.record_source_results({"themuse": "failed: timeout"})
    s = {x["key"]: x for x in connections.status()["sources"]}
    assert s["themuse"]["fails"] == 3 and s["remoteok"]["fails"] == 0
    from pathlib import Path
    html = (Path(connections.__file__).parent / "review" / "connections.html").read_text(encoding="utf-8")
    assert "s.fails>=3" in html and "⟦Failing⟧" in html


def test_corrupt_source_file_starts_empty():
    (DATA / sources.FAILS_FILE).write_text("{not json", encoding="utf-8")
    assert sources.fail_counts() == {}
    assert sources.record_source_results({"nav": "failed: x"}) == []
    assert sources.fail_counts() == {"nav": 1}


# ---------------- R11: the letter tick ----------------

def _job(db, ext, score):
    db.upsert_job(dict(source="pasted", external_id=ext, title=f"Lab tech {ext}", company="Acme",
                       description="x" * 200, posted_at=""))
    jid = db.conn.execute("SELECT id FROM jobs WHERE external_id=?", (ext,)).fetchone()[0]
    db.move(jid, "extracted")
    db.move(jid, "scored", score=score)
    return jid


def test_letter_tick_returns_only_qualifying_ids_and_is_bounded(tmp_path):
    db = DB(tmp_path / "t.db")
    high = [_job(db, f"h{i}", 80 + i) for i in range(5)]
    low = _job(db, "low", 40)
    asked = _job(db, "asked", 30)
    db.move(asked, "generated", actor="jean")
    db.move(asked, "failed")
    db.move(asked, "scored", actor="jean", reason=f"{pipeline.REQUEUED}after interrupted generation")
    restored = _job(db, "restored", 30)
    db.move(restored, "rejected", actor="jean")
    db.move(restored, "scored", actor="jean", reason="you brought it back")
    assert pipeline.asked_by_you(db, asked) and not pipeline.asked_by_you(db, restored)
    due = pipeline.letters_due(db, 70, 100)
    assert due == list(reversed(high)) + [asked]
    assert low not in due and restored not in due
    assert pipeline.letters_due(db, 70, 2) == [high[4], high[3]]


# ---------------- R12: fail counters survive a restart ----------------

def test_job_fail_counts_survive_a_restart(tmp_path):
    db = DB(tmp_path / "t.db")
    jid = _job(db, "j", 50)
    pipeline._failed(db, "score", jid, RuntimeError("boom"))
    pipeline._failed(db, "score", jid, RuntimeError("boom"))
    pipeline._fails.clear()                       # the app restarts
    pipeline._fails.update(pipeline._load_fails())
    assert pipeline._fails == {("score", jid): 2}
    pipeline._fail_cleared("score", jid)
    assert pipeline._load_fails() == {}


def test_corrupt_job_fail_file_starts_empty():
    (DATA / pipeline.FAILS_FILE).write_text("[1, 2", encoding="utf-8")
    assert pipeline._load_fails() == {}


def test_problem_alerts_are_not_repeated_after_a_restart(monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "send", lambda *a, **k: sent.append(a))
    monkeypatch.setattr(tasks, "load_config", lambda: {})
    from lock_and_land import connections
    monkeypatch.setattr(connections, "needs_attention", lambda: ["gmail"])
    tasks.auth_check.call_local()
    tasks._notified.clear()                        # the app restarts
    tasks._notified.update(tasks._load_notified())
    tasks.auth_check.call_local()
    assert len(sent) == 1
