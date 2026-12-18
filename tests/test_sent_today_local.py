"""Ponytail audit finding 6: "sent today" counts by your own day, not the UTC day."""
import time

import pytest

from lock_and_land.db import DB


@pytest.fixture
def madrid(monkeypatch):
    if not hasattr(time, "tzset"):
        pytest.skip("needs time.tzset (not on Windows)")
    monkeypatch.setenv("TZ", "Europe/Madrid")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def test_application_just_after_midnight_counts_for_today(tmp_path, madrid):
    db = DB(tmp_path / "t.db")
    db.upsert_job({"source": "x", "external_id": "1", "title": "Job", "description": "", "posted_at": ""})
    jid = db.jobs()[0]["id"]
    db.conn.execute("INSERT INTO job_events(job_id, from_state, to_state, actor, reason, at) "
                    "VALUES (?, 'approved', 'submitted', 'jean', 'x', datetime('now', 'localtime', 'start of day', "
                    "'+30 minutes', 'utc'))", (jid,))   # 00:30 today in Madrid = 23:30 yesterday in UTC
    db.conn.commit()
    assert db.submitted_today() == 1
