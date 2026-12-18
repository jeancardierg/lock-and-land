"""Ponytail audit finding 1: a letter you asked for by hand (Write letter, Redraft, Add a job) must not be lost when
the local AI is interrupted (Pause, quitting, Ollama crash), even when the job scores below the draft threshold."""
import pytest

from lock_and_land import llm, pipeline
from lock_and_land.db import DB

CFG = {"thresholds": {"draft_score": 70}}


@pytest.fixture
def db(tmp_path):
    return DB(tmp_path / "t.db")


def _job(db, score=40, ext="1"):
    db.upsert_job(dict(source="pasted", external_id=ext, title=f"Lab tech {ext}", company="Acme",
                       description="x" * 200, posted_at=""))
    jid = db.conn.execute("SELECT id FROM jobs WHERE external_id=?", (ext,)).fetchone()[0]
    db.move(jid, "extracted"); db.move(jid, "scored", score=score)
    return jid


@pytest.fixture
def interrupted(monkeypatch):
    """generate() with every model step faked; write_letter raises whatever the test sets."""
    class P:
        sha = "s"
    box = {"exc": llm.Paused()}
    monkeypatch.setattr(pipeline.master, "get", lambda: P())
    monkeypatch.setattr(pipeline, "Store", lambda cfg: None)
    monkeypatch.setattr(pipeline.grounding, "retrieve", lambda *a, **k: None)
    monkeypatch.setattr(pipeline, "_facts", lambda j: {})
    monkeypatch.setattr(pipeline.grounding, "extract", lambda *a, **k: None)

    def boom(*a, **k):
        raise box["exc"]
    monkeypatch.setattr(pipeline.grounding, "write_letter", boom)
    return box


def _batch_picks(db, monkeypatch):
    picked = []
    monkeypatch.setattr(pipeline, "generate", lambda db_, cfg, jid, *a, **k: picked.append(jid) or "needs_review")
    monkeypatch.setattr(pipeline, "check_pending", lambda *a, **k: 0)
    monkeypatch.setattr(pipeline.master, "get", lambda: None)
    pipeline.generate_batch(db, CFG)
    return picked


@pytest.mark.parametrize("exc", [llm.Paused(), ConnectionRefusedError("ollama down")])
def test_hand_asked_low_score_letter_is_written_again(db, interrupted, monkeypatch, exc):
    interrupted["exc"] = exc
    monkeypatch.setattr(pipeline, "_ollama_down", lambda e: isinstance(e, ConnectionRefusedError))
    jid = _job(db, score=40)
    assert pipeline.generate(db, {}, jid, actor="jean") == "scored"
    assert pipeline.asked_by_you(db, jid)
    assert _batch_picks(db, monkeypatch) == [jid]


def test_app_picked_low_score_job_still_skipped(db, interrupted, monkeypatch):
    jid = _job(db, score=40)
    assert pipeline.generate(db, {}, jid) == "scored"        # the batch's own attempt (actor system)
    assert not pipeline.asked_by_you(db, jid)
    assert _batch_picks(db, monkeypatch) == []


def test_restored_job_is_not_drafted_by_itself(db, monkeypatch):
    jid = _job(db, score=40)
    db.move(jid, "rejected", actor="jean")
    db.move(jid, "scored", actor="jean", reason="you brought it back")   # Restore: you press Write letter yourself
    assert _batch_picks(db, monkeypatch) == []


def test_interrupted_redraft_keeps_the_old_letter(db, interrupted):
    jid = _job(db, score=40)
    db.add_application(jid, {"text": "Dear team", "validation": {"score": 90}})
    db.move(jid, "generated"); db.move(jid, "needs_review", cover_letter="Dear team")
    assert pipeline.generate(db, {}, jid, actor="jean") == "needs_review"
    assert db.job(jid)["state"] == "needs_review" and db.job(jid)["cover_letter"] == "Dear team"


def test_crash_mid_letter_keeps_who_asked(db, monkeypatch):
    jid = _job(db, score=40)
    db.move(jid, "generated", actor="jean", reason="generating")
    db.conn.execute("UPDATE jobs SET updated_at='2020-01-01T00:00:00+00:00' WHERE id=?", (jid,)); db.conn.commit()
    assert pipeline.recover_interrupted(db) == 1
    assert db.job(jid)["state"] == "scored" and pipeline.asked_by_you(db, jid)
    assert _batch_picks(db, monkeypatch) == [jid]


def test_crash_mid_redraft_keeps_the_old_letter(db):
    jid = _job(db, score=80)
    db.add_application(jid, {"text": "Dear team", "validation": {"score": 90}})
    db.move(jid, "generated"); db.move(jid, "needs_review")
    db.move(jid, "generated", actor="jean", reason="generating")
    db.conn.execute("UPDATE jobs SET updated_at='2020-01-01T00:00:00+00:00' WHERE id=?", (jid,)); db.conn.commit()
    assert pipeline.recover_interrupted(db) == 1
    assert db.job(jid)["state"] == "needs_review"
