"""Regression tests from the background-work bug hunt (H-BG-n): tasks, pipeline, llm, notify, backup, db.

Bugs that exist now are xfail(strict=True) so the suite stays green and flips when one is fixed. Tests without an
xfail mark guard behaviour that works. No network: requests is faked or pointed at a local socket."""
from __future__ import annotations

import json
import socket
import threading
from datetime import datetime
from unittest import mock

import pytest
import requests

from jobhunter import backup, grounding, llm, notify, pipeline, sqldb
from jobhunter.db import DB

from . import test_phase2 as t2
from .fakellm import Script, fake_embed


# ---------------------------------------------------------------- helpers

@pytest.fixture
def fake(monkeypatch, tmp_path):
    sc = Script()
    monkeypatch.setattr(llm, "structured", sc.structured)
    monkeypatch.setattr(llm, "embed", fake_embed)
    monkeypatch.setattr(llm, "missing_models", lambda c: [])
    monkeypatch.setattr(llm, "reachable", lambda c: True)
    monkeypatch.setattr(pipeline.scoring.llm, "ollama_json",
                        lambda c, s, p, **kw: {"score": 85, "reasons": ["Intune match"]})
    monkeypatch.setattr("jobhunter.vectors.DATA", tmp_path, raising=False)
    monkeypatch.setattr(pipeline, "LOCK", tmp_path / "run.lock")
    monkeypatch.setattr(pipeline, "_paused", lambda: False)
    pipeline._fails.clear()
    yield sc
    pipeline._fails.clear()


def _scored_jobs(db, fake, cfg, n=2):
    """n jobs taken through prepare + score with the fake models, ready for a letter (state 'scored')."""
    ids = []
    for i in range(n):
        fake.push("extractor", t2.EXTRACTED)
        db.upsert_job(t2.job(external_id=str(100 + i), company=f"Acme{i}"))
        jid = max(j["id"] for j in db.jobs())
        pipeline.prepare(db, cfg, jid)
        pipeline.score(db, cfg, jid)
        assert db.job(jid)["state"] == "scored", dict(db.job(jid))
        ids.append(jid)
    return ids


def _queued_jobs(db, n=3):
    for i in range(n):
        db.upsert_job(t2.job(external_id=str(200 + i), company=f"Beta{i}"))
    return [j["id"] for j in db.in_state("queued", order="id")]


def _ollama_on_socket(mode: str):
    """A one-purpose local 'Ollama' on 127.0.0.1 that misbehaves the way a crashing Ollama does."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(5)

    def run():
        while True:
            try:
                c, _ = s.accept()
            except OSError:
                return
            c.recv(65536)
            if mode == "die_mid_stream":   # 200, one chunk of the letter, then the runner process dies
                c.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/x-ndjson\r\nTransfer-Encoding: chunked\r\n\r\n")
                line = b'{"message":{"content":"Dear "}}\n'
                c.sendall(b"%x\r\n" % len(line) + line + b"\r\n")
            c.close()
    threading.Thread(target=run, daemon=True).start()
    return s, {"llm": {"ollama": {"host": f"http://127.0.0.1:{s.getsockname()[1]}"}}}


# ---------------------------------------------------------------- H-BG-1: Ollama crash mid-letter

def test_ollama_dying_mid_stream_raises_chunked_error_not_connection_error():
    """Guard for the premise of H-BG-1: what llm.chat really raises when Ollama dies while streaming a letter."""
    s, cfg = _ollama_on_socket("die_mid_stream")
    try:
        with pytest.raises(requests.exceptions.ChunkedEncodingError):
            llm.chat(cfg, "sys", "prompt", task="writer")
    finally:
        s.close()


@pytest.mark.xfail(strict=True, reason="H-BG-1: Ollama crashing mid-letter (ChunkedEncodingError) parks the job "
                                       "in 'failed' instead of requeueing it, and the batch goes on to the next job")
def test_ollama_crash_mid_letter_requeues_the_job(fake, tmp_path):
    db = DB(tmp_path / "t.db")
    cfg = t2.cfg_for_tests(tmp_path)
    ids = _scored_jobs(db, fake, cfg, n=2)
    calls = []

    def crash(prompt, schema):
        calls.append(1)
        raise requests.exceptions.ChunkedEncodingError("Response ended prematurely")
    for _ in range(6):
        fake.push("writer", crash)
    out = pipeline.generate_batch(db, cfg)
    states = [db.job(i)["state"] for i in ids]
    # expected: like a refused connection, this is "not the job's fault": requeued, batch stops after one try
    assert states == ["scored", "scored"], (states, out)
    assert len(calls) == 1 and out.get("ollama") == "down"


# ---------------------------------------------------------------- H-BG-2: Ollama runner crash / hang during extraction

@pytest.mark.xfail(strict=True, reason="H-BG-2: an Ollama 500 'runner process has terminated' is counted against "
                                       "every queued job; after 3 ticks they are all parked in 'failed'")
def test_ollama_runner_crash_does_not_park_queued_jobs(fake, tmp_path):
    db = DB(tmp_path / "t.db")
    cfg = t2.cfg_for_tests(tmp_path)
    ids = _queued_jobs(db, 3)
    r = requests.Response()
    r.status_code = 500
    r._content = b'{"error":"llama runner process has terminated: exit status 2"}'
    calls = []

    def extract(*a, **k):
        calls.append(1)
        raise requests.HTTPError("500 Server Error", response=r)
    with mock.patch.object(grounding, "extract", extract):
        for _ in range(pipeline.MAX_FAILS):
            pipeline.prepare_batch(db, cfg)
    assert [db.job(i)["state"] for i in ids] == ["queued"] * 3
    assert len(calls) <= pipeline.MAX_FAILS  # one try per tick, not one per job


@pytest.mark.xfail(strict=True, reason="H-BG-2: a hung Ollama (read timeout) does not stop the batch: every job waits "
                                       "the full timeout_s (600 s) in turn and is then blamed for it")
def test_ollama_read_timeout_stops_the_batch(fake, tmp_path):
    db = DB(tmp_path / "t.db")
    cfg = t2.cfg_for_tests(tmp_path)
    _queued_jobs(db, 3)
    calls = []

    def extract(*a, **k):
        calls.append(1)
        raise requests.ReadTimeout("Read timed out. (read timeout=600)")
    with mock.patch.object(grounding, "extract", extract):
        pipeline.prepare_batch(db, cfg)
    assert len(calls) == 1


def test_ollama_refused_connection_requeues_letter(fake, tmp_path):
    """Guard: the case pipeline already handles (connection refused) keeps the job and stops the batch."""
    db = DB(tmp_path / "t.db")
    cfg = t2.cfg_for_tests(tmp_path)
    ids = _scored_jobs(db, fake, cfg, n=2)
    def refused(prompt, schema):
        raise requests.ConnectionError("Connection refused")
    fake.push("writer", refused)
    out = pipeline.generate_batch(db, cfg)
    assert [db.job(i)["state"] for i in ids] == ["scored", "scored"] and out["ollama"] == "down"


def test_paused_mid_letter_requeues(fake, tmp_path):
    db = DB(tmp_path / "t.db")
    cfg = t2.cfg_for_tests(tmp_path)
    (jid,) = _scored_jobs(db, fake, cfg, n=1)
    with mock.patch.object(grounding, "write_letter", side_effect=llm.Paused("paused while writing")):
        assert pipeline.generate(db, cfg, jid) == "scored"


def test_interrupted_letter_is_recovered_after_restart(tmp_path):
    """Guard (soak test: kill -9 mid-letter): a job left in 'generated' goes back to 'scored'."""
    db = DB(tmp_path / "t.db")
    db.upsert_job(t2.job())
    jid = db.jobs()[0]["id"]
    for s in ("extracted", "scored", "generated"):
        db.move(jid, s)
    db.conn.execute("UPDATE jobs SET updated_at=datetime('now','-31 minutes') WHERE id=?", (jid,))
    db.conn.commit()
    assert pipeline.recover_interrupted(db) == 1 and db.job(jid)["state"] == "scored"


# ---------------------------------------------------------------- H-BG-3: first-start migration race

@pytest.mark.xfail(strict=True, reason="H-BG-3: two threads opening a new database at once both run the migration; "
                                       "the loser fails with 'duplicate column name' (first gpu tick / first page)")
def test_concurrent_first_open_does_not_fail(tmp_path, monkeypatch):
    from jobhunter import migrate
    p = tmp_path / "jobhunter.db"
    gate = threading.Barrier(2, timeout=5)
    orig = migrate.STEPS[2]

    def v2(conn):
        try:
            gate.wait()   # both threads got past "user_version < 3" (the natural race window, made certain)
        except threading.BrokenBarrierError:
            pass
        return orig(conn)
    monkeypatch.setitem(migrate.STEPS, 2, v2)
    errors = []

    def open_db():
        try:
            DB(p)
        except Exception as e:  # noqa: BLE001
            errors.append(repr(e))
    th = [threading.Thread(target=open_db) for _ in range(2)]
    for x in th:
        x.start()
    for x in th:
        x.join(60)
    assert errors == []


def test_migrations_upgrade_a_v02_database(tmp_path):
    """Guard: an old v0.2 database (no state column, user_version 0) opens and is migrated with its rows."""
    import sqlite3
    p = tmp_path / "old.db"
    c = sqlite3.connect(p)
    from jobhunter.db import SCHEMA
    c.executescript(SCHEMA)
    c.execute("INSERT INTO jobs (source, external_id, dedup_key, title, fetched_at, status) "
              "VALUES ('x','1','a|b','A','2025-01-01','drafted')")
    c.commit()
    c.close()
    db = DB(p)
    row = db.conn.execute("SELECT state FROM jobs").fetchone()
    assert row[0] == "scored"  # v0.2 drafts are redrafted
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == 3


# ---------------------------------------------------------------- H-BG-4 / H-BG-5: notifications

def _ncfg(**n):
    return {"notify": {"telegram": {"enabled": True, "chat_id": "1"}, **n}, "thresholds": {"draft_score": 70}}


@pytest.fixture
def ndata(tmp_path, monkeypatch):
    monkeypatch.setattr("jobhunter.config.DATA", tmp_path)
    return tmp_path


@pytest.mark.xfail(strict=True, reason="H-BG-4: an evening digest time inside quiet hours (e.g. 23:00 with quiet "
                                       "22:00-08:00) is never sent: flush skips quiet hours, and after them it is "
                                       "'before digest_time' again until the next quiet period")
def test_daily_digest_inside_quiet_hours_is_sent_after_them(ndata, monkeypatch):
    cfg = _ncfg(quiet_hours={"enabled": True, "start": "22:00", "end": "08:00"}, digest_time="23:00")
    sent = []
    monkeypatch.setattr(notify, "_deliver", lambda c, ch, title, body, path="/": sent.append((ch, title)) or True)
    summary = mock.Mock(return_value="3 new jobs")
    for day in (3, 4):  # two days of the 5-minute tick, 00:00 to 23:55
        for minute in range(0, 24 * 60, 5):
            notify.flush(cfg, now=datetime(2026, 12, day, minute // 60, minute % 60), summary=summary)
    assert summary.called, "the daily summary was never built in two days"


def test_daily_digest_outside_quiet_hours_is_sent_once(ndata, monkeypatch):
    cfg = _ncfg(quiet_hours={"enabled": True, "start": "22:00", "end": "08:00"}, digest_time="09:00")
    sent = []
    monkeypatch.setattr(notify, "_deliver", lambda c, ch, title, body, path="/": sent.append((ch, title)) or True)
    for minute in range(0, 24 * 60, 5):
        notify.flush(cfg, now=datetime(2026, 12, 3, minute // 60, minute % 60), summary=lambda: "3 new jobs")
    assert [s for s in sent if s[0] == "telegram"] == [("telegram", "Daily summary")]


def test_quiet_hours_across_midnight():
    p = notify.prefs(_ncfg(quiet_hours={"enabled": True, "start": "22:00", "end": "08:00"}))
    assert notify.in_quiet(p, datetime(2026, 3, 29, 23, 30)) and notify.in_quiet(p, datetime(2026, 3, 29, 2, 30))
    assert not notify.in_quiet(p, datetime(2026, 3, 29, 8, 0)) and not notify.in_quiet(p, datetime(2026, 3, 29, 21, 59))


@pytest.mark.xfail(strict=True, reason="H-BG-5: alerts held for quiet hours / the hourly batch are dropped when the "
                                       "Telegram send fails (network, 429): flush removes them anyway")
def test_failed_telegram_flush_keeps_the_queued_alerts(ndata, monkeypatch):
    cfg = _ncfg(quiet_hours={"enabled": True, "start": "22:00", "end": "08:00"})
    monkeypatch.setattr(notify, "toast", lambda *a, **k: False)
    monkeypatch.setattr(notify, "_token", lambda: "123456:" + "A" * 30)
    monkeypatch.setattr(notify, "in_quiet", lambda p, at=None: True)
    notify.send(cfg, "Lock & Land: your turn", "2 application(s) are waiting for you.", event="waiting")
    assert any(i["channel"] == "telegram" for i in json.loads((ndata / notify.QUEUE).read_text()))
    monkeypatch.setattr(notify, "in_quiet", lambda p, at=None: False)
    monkeypatch.setattr(notify, "_call", lambda *a, **k: (False, "Telegram says too many messages."))
    notify.flush(cfg, now=datetime(2026, 12, 3, 8, 5))
    left = json.loads((ndata / notify.QUEUE).read_text())
    assert any(i["channel"] == "telegram" for i in left), "the held alert was lost"


def test_telegram_errors_never_raise_or_leak_the_token(monkeypatch):
    tok = "123456:" + "B" * 30

    def boom(*a, **k):
        raise requests.ConnectionError(f"HTTPSConnectionPool: /bot{tok}/sendMessage")
    monkeypatch.setattr(notify.requests, "post", boom)
    ok, why = notify._call(tok, "sendMessage", chat_id="1", text="x")
    assert not ok and tok not in why
    r = requests.Response()
    r.status_code = 429
    r._content = b'{"ok":false,"description":"Too Many Requests: retry after 5"}'
    monkeypatch.setattr(notify.requests, "post", lambda *a, **k: r)
    ok, why = notify._call(tok, "sendMessage", chat_id="1", text="x")
    assert not ok and "too many" in why.lower()


# ---------------------------------------------------------------- sources: one bad board never stops the others

def test_one_source_raising_does_not_stop_the_others(monkeypatch):
    from jobhunter import sources
    good = lambda cfg: iter([{"source": "good", "external_id": "1", "title": "Endpoint Engineer"}])  # noqa: E731

    def bad(cfg):
        raise RuntimeError("GET https://board failed: 500")
        yield  # pragma: no cover
    monkeypatch.setattr(sources, "REGISTRY", {"bad": bad, "good": good})
    monkeypatch.setattr(sources, "with_defaults", lambda c: c)
    got = list(sources.fetch_all({"sources": {"bad": {"enabled": True}, "good": {"enabled": True}}}))
    assert [j["external_id"] for j in got] == ["1"]
    assert sources.LAST_STATS["bad"].startswith("failed") and sources.LAST_STATS["good"] == "ok: 1 jobs"


def test_get_json_retries_429_and_malformed_json(monkeypatch):
    from jobhunter.sources import base
    seq = []

    def resp(code, body, headers=None):
        r = requests.Response()
        r.status_code, r._content, r.headers = code, body, requests.structures.CaseInsensitiveDict(headers or {})
        return r
    replies = [resp(429, b"", {"Retry-After": "1"}), resp(200, b"<html>not json"), resp(200, b'[{"id": 1}]')]
    monkeypatch.setattr(base.requests, "get", lambda *a, **k: seq.append(1) or replies.pop(0))
    import types
    monkeypatch.setattr(base, "time", types.SimpleNamespace(sleep=lambda s: None, time=__import__("time").time))
    assert base.get_json("https://x.example/api") == [{"id": 1}] and len(seq) == 3
    replies[:] = [resp(500, b"")] * 3
    with pytest.raises(RuntimeError):
        base.get_json("https://x.example/api")


# ---------------------------------------------------------------- backup

def test_backup_rotation_and_stale_part(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "DATA", tmp_path)
    db = DB(tmp_path / "jobhunter.db")
    db.upsert_job(t2.job())
    d = tmp_path / "backups"
    d.mkdir()
    for i in range(9):
        (d / f"jobhunter-202611{10 + i:02d}-0941.db").write_bytes(b"x")
    (d / "jobhunter-20261203-0941.db.part").write_bytes(b"half")  # app killed mid-backup
    out = backup.daily(force=True)
    assert out["health"]["ok"] is True
    names = sorted(p.name for p in d.iterdir())
    assert len(names) == backup.KEEP and not any(n.endswith(".part") for n in names)
    assert out["backup"] in names


def test_backup_reports_a_corrupt_database(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "DATA", tmp_path)
    (tmp_path / "jobhunter.db").write_bytes(b"SQLite format 3\x00" + b"\x00" * 200)
    out = backup.daily(force=True)
    assert out["health"]["ok"] is False and not backup.backups()


# ---------------------------------------------------------------- H-BG-6: a board that trickles bytes never times out

def _dripping_server(seconds: float):
    """Answers 200 and then sends one byte every 0.2 s for `seconds` (a tarpit / broken proxy / captive portal)."""
    import time
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(5)

    def run():
        try:
            c, _ = s.accept()
        except OSError:
            return
        c.recv(65536)
        c.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 100000\r\n\r\n")
        end = time.time() + seconds
        try:
            while time.time() < end:
                c.sendall(b" ")
                time.sleep(0.2)
        except OSError:
            pass
        c.close()
    threading.Thread(target=run, daemon=True).start()
    return s


@pytest.mark.xfail(strict=True, reason="H-BG-6: source requests have only a per-read timeout, so a board that keeps "
                                       "trickling bytes holds the fetch (and the 'ingest' lock) for ever")
def test_trickling_board_gives_up_after_the_timeout(monkeypatch):
    import time
    from jobhunter.sources import base
    s = _dripping_server(4)
    real_get = requests.get
    monkeypatch.setattr(base.requests, "get", lambda *a, **k: real_get(*a, **{**k, "timeout": 1}))  # 30 s -> 1 s
    t0 = time.time()
    try:
        base.get_json(f"http://127.0.0.1:{s.getsockname()[1]}/jobs", retries=0)
    except RuntimeError:
        pass
    finally:
        s.close()
    assert time.time() - t0 < 2.5, "a 1 s timeout let the request run for the whole trickle"


# ---------------------------------------------------------------- H-BG-7: filtered jobs announced as strong matches

@pytest.mark.xfail(strict=True, reason="H-BG-7: notify_tick announces every job with a high score, including jobs "
                                       "the work-mode/pay preference just filtered out (and jobs you rejected)")
def test_filtered_job_is_not_announced_as_a_strong_match(fake, tmp_path, monkeypatch):
    from jobhunter import tasks
    db = DB(tmp_path / "t.db")
    cfg = t2.cfg_for_tests(tmp_path)
    cfg["preferences"] = {"work_mode": "remote_only"}   # setup wizard: "remote only"
    fake.push("extractor", t2.EXTRACTED)                 # the ad is hybrid
    db.upsert_job(t2.job())
    jid = db.jobs()[0]["id"]
    pipeline.prepare(db, cfg, jid)
    pipeline.score(db, cfg, jid)
    job = db.job(jid)
    assert job["state"] == "filtered" and job["score"] >= notify.prefs(cfg)["strong_score"], dict(job)
    monkeypatch.setattr("jobhunter.config.DATA", tmp_path)
    monkeypatch.setattr(tasks, "_ctx", lambda: (cfg, db))
    sent = []
    monkeypatch.setattr(notify, "send", lambda c, title, body, path="/", event=None: sent.append((event, body)))
    monkeypatch.setattr(notify, "flush", lambda *a, **k: {})
    notify.save_state({"seeded": True, "jobs": []})
    tasks.notify_tick.call_local()
    assert [s for s in sent if s[0] == "strong_jobs"] == [], sent


# ---------------------------------------------------------------- H-BG-8: restore that fails half-way

@pytest.mark.xfail(strict=True, reason="H-BG-8: if copying the backup fails at start (disk full, file locked), the "
                                       "current database has already been renamed away and the app starts on a new, "
                                       "empty one: every job seems lost")
def test_failed_restore_keeps_the_current_database(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "DATA", tmp_path)
    db = DB(tmp_path / "jobhunter.db")
    db.upsert_job(t2.job())
    backup.daily(force=True)
    db.conn.close()
    name = backup.backups()[0]["name"]
    backup.request_restore(name)

    def disk_full(*a, **k):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(backup.shutil, "copy2", disk_full)
    try:
        backup.run_pending_restore()
    except OSError:
        pass                                  # desktop/app.py logs it and starts anyway
    assert (tmp_path / "jobhunter.db").exists(), "jobhunter.db is gone: the next DB() creates an empty one"


# ---------------------------------------------------------------- H-BG-9: batched Telegram message cut at 1000 chars

@pytest.mark.xfail(strict=True, reason="H-BG-9: flush builds up to 3500 chars for Telegram (limit 4096) but "
                                       "notify.telegram() cuts every message to 1000, so held alerts are silently lost")
def test_batched_telegram_message_is_not_cut_at_1000(ndata, monkeypatch):
    cfg = _ncfg()
    got = []
    monkeypatch.setattr(notify, "toast", lambda *a, **k: False)
    monkeypatch.setattr(notify, "_token", lambda: "123456:" + "A" * 30)
    monkeypatch.setattr(notify, "_call", lambda tok, m, **p: got.append(p["text"]) or (True, {}))
    items = [{"event": "strong_jobs", "channel": "telegram", "mode": "hourly", "title": f"Lock & Land: match {i}",
              "body": f"{80 + i} · Endpoint Engineer number {i}, Company {i}", "at": "2026-12-03T08:00:00"}
             for i in range(30)]
    notify._save(notify.QUEUE, items)
    notify.flush(cfg, now=datetime(2026, 12, 3, 9, 0))
    assert got and "Company 29" in got[0], f"message cut at {len(got[0]) if got else 0} chars"


# ---------------------------------------------------------------- db: concurrent writers (workers + page)

def test_concurrent_writers_do_not_lock_each_other_out(tmp_path):
    p = tmp_path / "jobhunter.db"
    db = DB(p)
    for i in range(3):
        db.upsert_job(t2.job(external_id=str(i), company=f"C{i}"))
    ids = [j["id"] for j in db.jobs()]
    errors = []

    def writer(k):
        try:
            mine = DB.shared(p)
            for n in range(40):
                mine.update_job(ids[k], notes=f"w{k}-{n}")
                mine.upsert_job(t2.job(external_id=f"{k}-{n}", company=f"N{k}-{n}"))
                mine.log_run("x", {"n": n})
        except Exception as e:  # noqa: BLE001
            errors.append(repr(e))
    th = [threading.Thread(target=writer, args=(k,)) for k in range(3)]
    for x in th:
        x.start()
    for x in th:
        x.join(60)
    assert errors == []
    assert db.conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert db.conn.execute("SELECT count(*) FROM jobs").fetchone()[0] == 3 + 120


# ---------------------------------------------------------------- H-BG-10: a failed fetch still counts as "fetched today"

@pytest.mark.xfail(strict=True, reason="H-BG-10: throttled() stamps <source>_last_fetch.txt before the request, so one "
                                       "fetch while offline (PC just woke up) skips that board for 12-24 h")
def test_offline_fetch_does_not_lock_the_board_for_a_day(tmp_path, monkeypatch):
    from jobhunter.sources import himalayas
    monkeypatch.setattr("jobhunter.config.DATA", tmp_path)
    cfg = {"sources": {"himalayas": {"enabled": True}}, "search": {"queries": ["endpoint engineer"],
                                                                     "title_any": ["endpoint"]},
           "profile": {"country": "ES"}}
    calls = []

    def offline(*a, **k):
        calls.append(1)
        raise RuntimeError("GET https://himalayas.app/jobs/api/search failed: Max retries exceeded")
    monkeypatch.setattr(himalayas, "get_json", offline)
    with pytest.raises(RuntimeError):
        list(himalayas.fetch(cfg))
    monkeypatch.setattr(himalayas, "get_json", lambda *a, **k: calls.append(1) or {"jobs": []})
    list(himalayas.fetch(cfg))   # the next tick, back online
    assert len(calls) == 2, "the board was skipped after a failed fetch"
