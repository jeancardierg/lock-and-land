"""Ponytail audit finding 2: one recruiter email the local AI can't handle must not stop the others from being
classified, drafted or announced."""
import pytest
import requests

from lock_and_land import notify, recruiters
from lock_and_land.db import DB

CFG = {"profile": {"name": "Alex Example", "email": "alex@example.com"}, "recruiters": {"tone": "friendly"},
       "notify": {}, "thresholds": {"draft_score": 70}}


@pytest.fixture
def db(tmp_path, monkeypatch):
    recruiters._fails.clear()
    monkeypatch.setattr(recruiters.master, "display_name", lambda cfg: "Alex Example")
    monkeypatch.setattr(recruiters, "drafting_rules", lambda cfg: "")
    monkeypatch.setattr(recruiters.llm, "draft_text", lambda *a, **k: "Hi, thanks for reaching out. Alex")
    d = DB(tmp_path / "r.db")
    for i in (1, 2, 3):
        d.upsert_msg({"channel": "gmail", "gmail_id": str(i), "sender_name": f"R{i}", "sender_email": f"r{i}@x.com",
                      "subject": "Role", "body": "We have a role for you", "received_at": f"2026-12-0{i}"})
    return d


def _state(db):
    return {m["sender_email"]: (m["is_recruiter"], m["status"]) for m in db.msgs()}


def test_odd_answer_for_one_email_does_not_block_the_rest(db, monkeypatch):
    # r3 is read first (newest); the local AI answers it with a JSON list instead of an object
    monkeypatch.setattr(recruiters.llm, "ollama_json",
                        lambda c, s, p, **k: [] if "r3@" in p else {"is_recruiter": True, "fit": "good"})
    assert recruiters.classify_and_draft(db, CFG, "cv") == 2
    st = _state(db)
    assert st["r1@x.com"] == (1, "drafted") and st["r2@x.com"] == (1, "drafted")
    assert st["r3@x.com"] == (None, "new")              # tried again next time
    recruiters.classify_and_draft(db, CFG, "cv")
    recruiters.classify_and_draft(db, CFG, "cv")
    assert _state(db)["r3@x.com"] == (0, "ignored")     # set aside after 3 tries
    assert "could not classify" in db.msgs()[0]["issues"]


def test_ollama_down_counts_against_no_email(db, monkeypatch):
    def down(*a, **k):
        raise requests.ConnectionError("refused")
    monkeypatch.setattr(recruiters.llm, "ollama_json", down)
    for _ in range(5):
        assert recruiters.classify_and_draft(db, CFG, "cv") == 0
    assert set(_state(db).values()) == {(None, "new")}   # nothing set aside while Ollama was off


def test_recruiter_whose_reply_keeps_failing_is_kept(db, monkeypatch):
    monkeypatch.setattr(recruiters.llm, "ollama_json", lambda c, s, p, **k: {"is_recruiter": "r1@" in p})

    def bad(*a, **k):
        raise ValueError("model returned nothing")
    monkeypatch.setattr(recruiters.llm, "draft_text", bad)
    for _ in range(3):
        recruiters.classify_and_draft(db, CFG, "cv")
    assert _state(db)["r1@x.com"] == (1, "drafted")      # still a recruiter, shown without a draft
    assert "could not draft" in [m for m in db.msgs() if m["sender_email"] == "r1@x.com"][0]["issues"]


def test_alert_goes_out_while_an_older_email_is_unclassified(db, tmp_path, monkeypatch):
    from lock_and_land import tasks
    monkeypatch.setattr("lock_and_land.config.DATA", tmp_path)
    monkeypatch.setattr(notify, "DATA", tmp_path, raising=False)
    monkeypatch.setattr(tasks, "_ctx", lambda: (CFG, db))
    sent = []
    monkeypatch.setattr(notify, "send", lambda c, title, body, path="/", event=None: sent.append((event, body)))
    monkeypatch.setattr(notify, "flush", lambda *a, **k: {})
    notify.save_state({"seeded": True, "jobs": []})
    db.update_msg(3, is_recruiter=1)          # email 1 and 2 not judged yet, email 3 is a recruiter
    tasks.notify_tick.call_local()
    assert [b for e, b in sent if e == "recruiter"] == ["R3: Role"]
    db.update_msg(1, is_recruiter=1)
    sent.clear()
    tasks.notify_tick.call_local()
    assert [b for e, b in sent if e == "recruiter"] == ["R1: Role"]   # each once
    tasks.notify_tick.call_local()
    assert [b for e, b in sent if e == "recruiter"] == ["R1: Role"]


def test_state_from_0_6_3_is_respected(db, tmp_path, monkeypatch):
    from lock_and_land import tasks
    monkeypatch.setattr("lock_and_land.config.DATA", tmp_path)
    monkeypatch.setattr(tasks, "_ctx", lambda: (CFG, db))
    sent = []
    monkeypatch.setattr(notify, "send", lambda c, title, body, path="/", event=None: sent.append((event, body)))
    monkeypatch.setattr(notify, "flush", lambda *a, **k: {})
    for i in (1, 2, 3):
        db.update_msg(i, is_recruiter=1)
    notify.save_state({"seeded": True, "jobs": [], "rec_id": 2})   # 0.6.3 already announced 1 and 2
    tasks.notify_tick.call_local()
    assert [b for e, b in sent if e == "recruiter"] == ["R3: Role"]
