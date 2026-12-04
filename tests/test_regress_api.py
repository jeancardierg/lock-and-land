"""Regression tests from the API bug hunt (ids H-API-n): the routes the app's buttons call, run in-process with
FastAPI's TestClient on throwaway data (tmp_path databases and config, the in-memory keychain from conftest.py).

Tests marked xfail(strict=True) reproduce a bug that exists now: they flip to XPASS (and fail the suite) once it
is fixed, so drop the marker then. The plain tests guard behaviour that works."""
from __future__ import annotations

import json
import shutil
import threading
from pathlib import Path

import pytest

from jobhunter import master, pipeline
from jobhunter.db import DB

from .test_phase2 import cfg_for_tests, client, db, fake, job, ready  # noqa: F401

H = {"X-Jobhunter": "1"}
AD = ("We are hiring an engineer to look after laptops, identity and the help desk. You will work with Intune, "
      "Okta and Jamf, write runbooks and train colleagues. English needed. Hybrid, three days in the office.")


def _client(rv):
    from fastapi.testclient import TestClient
    return TestClient(rv.app, raise_server_exceptions=False)


def _no_drafting(rv, monkeypatch):
    """Add a job / Write letter hand the job to the workers instead of drafting it here on a thread."""
    import jobhunter.tasks as tasks
    monkeypatch.setattr(rv, "workers_alive", lambda: True)
    monkeypatch.setattr(tasks, "generate_one", lambda job_id: None)


@pytest.fixture
def cfgfile(tmp_path, monkeypatch):
    """A throwaway config.yaml that every config save (criteria page, Configuration page) writes to."""
    from jobhunter import criteria
    from jobhunter.config import ROOT
    p = tmp_path / "home" / "config.yaml"
    p.parent.mkdir()
    shutil.copy(ROOT / "config.example.yaml", p)
    monkeypatch.setattr(criteria, "config_path", lambda: p)
    return p


@pytest.fixture
def conn_client():
    from fastapi.testclient import TestClient
    from jobhunter.review.app import app
    return TestClient(app, base_url="http://localhost", raise_server_exceptions=False)


def _filtered(db, **kw) -> int:  # noqa: F811
    db.upsert_job(job(**kw))
    jid = max(j["id"] for j in db.jobs())
    db.move(jid, "filtered", reason="test")
    return jid


# ---------------------------------------------------------------------------------------------------------------
# H-API-1: the cross-source duplicate key throws away every non-Latin letter, so all jobs whose title and company
# are written in Cyrillic, Greek, CJK, Arabic, Hebrew... count as "the same job".
# ---------------------------------------------------------------------------------------------------------------

@pytest.mark.xfail(strict=True, reason="H-API-1: dedup_key drops non-Latin letters: different Cyrillic/CJK jobs collide")
def test_add_job_with_non_latin_titles_are_different_jobs(client, monkeypatch):  # noqa: F811
    c, rv = client
    _no_drafting(rv, monkeypatch)
    c = _client(rv)
    r1 = c.post("/api/jobs/add", json={"title": "Инженер поддержки", "company": "Яндекс", "text": AD, "tailor_cv": False})
    assert r1.status_code == 200, r1.text
    r2 = c.post("/api/jobs/add", json={"title": "Аналитик данных", "company": "Сбер", "text": AD + " x", "tailor_cv": False})
    assert r2.status_code == 200, r2.text   # now: 409 "This job is already in your list"


@pytest.mark.xfail(strict=True, reason="H-API-1: dedup_key('東京のエンジニア') == dedup_key('Ηλεκτρολόγος')")
def test_dedup_key_keeps_non_latin_titles_apart():
    from jobhunter.db import dedup_key
    keys = {dedup_key("東京のエンジニア", None), dedup_key("Ηλεκτρολόγος", None), dedup_key("مهندس شبكات", None),
            dedup_key("Инженер", "Acme")}
    assert len(keys) == 4  # now: {'|', '|acme'}


def test_dedup_key_still_matches_the_same_latin_job():
    from jobhunter.db import dedup_key
    assert dedup_key("Endpoint Engineer (m/f/d)", "ACME GmbH") == dedup_key("endpoint engineer m f d", "Acme gmbh")


# ---------------------------------------------------------------------------------------------------------------
# H-API-2: config.yaml saves are read-modify-write with no lock, and the write truncates the live file in place.
# Two saves at once lose one change, and a save that reads while another writes sees an empty file and writes
# back a config with almost nothing in it (profile, search, sources gone).
# ---------------------------------------------------------------------------------------------------------------

@pytest.mark.xfail(strict=True, reason="H-API-2: concurrent config saves (no lock): one save's change is lost")
def test_two_config_saves_at_once_keep_both_changes(cfgfile, monkeypatch):
    import yaml
    from jobhunter import connections as C
    real = yaml.safe_load
    gate = threading.Barrier(2, timeout=1.5)

    def slow_load(stream, *a, **kw):  # both saves read config.yaml before either writes (a real double click)
        out = real(stream, *a, **kw)
        if threading.current_thread().name.startswith("save-"):
            try:
                gate.wait()
            except threading.BrokenBarrierError:
                pass  # saves are serialised (fixed): carry on alone
        return out
    monkeypatch.setattr(yaml, "safe_load", slow_load)
    errs = []

    def run(fn):
        try:
            fn()
        except Exception as e:  # pragma: no cover - shown in the assert
            errs.append(e)
    a = threading.Thread(target=run, name="save-a", args=(lambda: C.set_source("remotive", False),))
    b = threading.Thread(target=run, name="save-b",
                         args=(lambda: C.set_notify_prefs({"digest_time": "07:15"}),))
    a.start(); b.start(); a.join(5); b.join(5)
    assert not errs
    raw = real(cfgfile.read_text(encoding="utf-8"))
    assert raw["sources"]["remotive"]["enabled"] is False and raw["sources"]["remotive"].get("user_set")
    assert raw["notify"]["digest_time"] == "07:15"


@pytest.mark.xfail(strict=True, reason="H-API-2: config.yaml written in place: a reader mid-save gets an empty/partial config")
def test_config_reader_never_sees_a_half_written_file(cfgfile, monkeypatch):
    from jobhunter import connections as C
    from jobhunter.config import load_config
    real_write = Path.write_text
    half, done = threading.Event(), threading.Event()

    def slow_write(self, data, *a, **kw):
        if Path(self) != cfgfile:
            return real_write(self, data, *a, **kw)
        with open(self, "w", encoding="utf-8") as f:  # what write_text does, with a pause half way through
            f.write(data[: len(data) // 2])
            f.flush()
            half.set()
            done.wait(2)
            f.write(data[len(data) // 2:])
        return len(data)
    monkeypatch.setattr(Path, "write_text", slow_write)
    seen = {}

    def reader():
        half.wait(2)
        try:
            seen["cfg"] = load_config(cfgfile)   # the workers and every route read config.yaml like this
        except Exception as e:
            seen["err"] = e
        done.set()
    t = threading.Thread(target=reader)
    t.start()
    C.set_source("remotive", False)
    t.join(5)
    assert "err" not in seen, seen.get("err")
    assert "profile" in seen["cfg"] and "sources" in seen["cfg"]


# ---------------------------------------------------------------------------------------------------------------
# H-API-3: "Write letter" on a skipped/filtered job moves it to 'scored' before checking it can write a letter.
# ---------------------------------------------------------------------------------------------------------------

@pytest.mark.xfail(strict=True, reason="H-API-3: redraft un-rejects the job even when it then refuses (no profile)")
def test_redraft_refused_leaves_a_skipped_job_skipped(client, db, monkeypatch):  # noqa: F811
    c, rv = client
    db.upsert_job(job())
    jid = max(j["id"] for j in db.jobs())
    db.move(jid, "filtered", reason="test")
    db.move(jid, "scored", reason="test")
    db.move(jid, "rejected", actor="jean", reason="wrong role")
    monkeypatch.setattr(master, "exists", lambda: False)
    r = c.post(f"/api/jobs/{jid}/redraft")
    assert r.status_code == 409
    assert db.job(jid)["state"] == "rejected"  # now: 'scored', so the next batch can write it a letter anyway


# ---------------------------------------------------------------------------------------------------------------
# H-API-4: two "Write letter" presses on a filtered job: the second one's move isn't guarded -> 500.
# ---------------------------------------------------------------------------------------------------------------

@pytest.mark.xfail(strict=True, reason="H-API-4: concurrent redraft of a filtered job: IllegalTransition escapes as a 500")
def test_double_write_letter_on_filtered_job_is_not_a_server_error(tmp_path, monkeypatch):
    from fastapi import HTTPException
    from jobhunter.review import app as rv
    path = tmp_path / "r.db"
    DB(path)
    jid = _filtered(DB(path))
    local = threading.local()
    monkeypatch.setattr(rv, "_db", lambda: getattr(local, "db", None) or setattr(local, "db", DB(path)) or local.db)
    _no_drafting(rv, monkeypatch)
    real_job, gate = rv._job, threading.Barrier(2, timeout=1.5)

    def job_then_wait(d, job_id):
        row = real_job(d, job_id)
        if not getattr(local, "waited", False):
            local.waited = True
            try:
                gate.wait()   # both presses read the job while it is still 'filtered'
            except threading.BrokenBarrierError:
                pass
        return row
    monkeypatch.setattr(rv, "_job", job_then_wait)
    out = []

    def press():
        try:
            out.append(("ok", rv.redraft(jid)))
        except HTTPException as e:
            out.append(("http", e.status_code))
        except Exception as e:
            out.append(("crash", type(e).__name__))
    ts = [threading.Thread(target=press) for _ in range(2)]
    [t.start() for t in ts]
    [t.join(5) for t in ts]
    assert len(out) == 2 and not [o for o in out if o[0] == "crash"], out


# ---------------------------------------------------------------------------------------------------------------
# H-API-5: Tailor CV again when it fails (local AI stopped, PDF open in a viewer on Windows...) wipes the CV you
# already had from the job: the card says "no tailored CV" and email applications attach the standard CV.
# ---------------------------------------------------------------------------------------------------------------

def _with_tailored_cv(db, fake, tmp_path) -> tuple[int, Path]:  # noqa: F811
    jid = ready(db, fake, tmp_path)
    pdf = tmp_path / "Alex_CV_Acme.pdf"
    pdf.write_bytes(b"%PDF-1.4 good cv")
    notes = json.loads(db.job(jid)["notes"] or "{}")
    notes.update(tailored_cv={"pdf": str(pdf), "docx": str(pdf.with_suffix(".docx")), "lang": "en", "cv": {}},
                 tailored_cv_error=None)
    db.update_job(jid, notes=json.dumps(notes))
    return jid, pdf


@pytest.mark.xfail(strict=True, reason="H-API-5: a failed CV rebuild sets notes.tailored_cv=None, losing the good CV")
def test_failed_cv_rebuild_keeps_the_previous_cv(client, db, fake, tmp_path, monkeypatch):  # noqa: F811
    from jobhunter import tailored_cv
    c, rv = client
    jid, pdf = _with_tailored_cv(db, fake, tmp_path)
    assert c.get(f"/api/jobs/{jid}/card").json()["tailored_cv"]["pdf_name"] == pdf.name

    def boom(*a, **k):
        raise PermissionError("The PDF is open in another program")
    monkeypatch.setattr(tailored_cv, "make", boom)
    pipeline.rebuild_cv(db, cfg_for_tests(tmp_path), jid)   # what the Tailor CV button's thread runs
    card = c.get(f"/api/jobs/{jid}/card").json()
    assert card["tailored_cv_error"]                       # the problem is shown...
    assert card["tailored_cv"] and card["tailored_cv"]["pdf_name"] == pdf.name   # ...but the CV is still there


# ---------------------------------------------------------------------------------------------------------------
# H-API-6: "Tailor CV" pressed twice starts two builds of the same job at once, both writing the same files.
# ---------------------------------------------------------------------------------------------------------------

@pytest.mark.xfail(strict=True, reason="H-API-6: cv/build has no in-progress guard: two builds of one job run at once")
def test_cv_build_twice_runs_one_build(client, db, fake, tmp_path, monkeypatch):  # noqa: F811
    c, rv = client
    jid = ready(db, fake, tmp_path)
    gate = threading.Barrier(2, timeout=1.5)
    together, finished = [], threading.Semaphore(0)

    def fake_rebuild(d, cfg, job_id):
        try:
            gate.wait()
            together.append(job_id)   # two builds of the same job are running at the same moment
        except threading.BrokenBarrierError:
            pass
        finally:
            finished.release()
        return {}
    monkeypatch.setattr(pipeline, "rebuild_cv", fake_rebuild)
    monkeypatch.setattr("jobhunter.review.app.DB", lambda *a, **k: db)
    r1, r2 = c.post(f"/api/jobs/{jid}/cv/build"), c.post(f"/api/jobs/{jid}/cv/build")
    started = sum(r.status_code == 200 for r in (r1, r2))
    for _ in range(started):
        finished.acquire(timeout=3)
    assert not together


# ---------------------------------------------------------------------------------------------------------------
# H-API-7: "Back up now" twice: the second backup deletes the first one's .part file (same minute = same name)
# and the first one then fails with FileNotFoundError (500 on the Configuration page).
# ---------------------------------------------------------------------------------------------------------------

@pytest.mark.xfail(strict=True, reason="H-API-7: two backups in the same minute share a .part file; one crashes")
def test_back_up_now_twice_at_once_both_succeed(tmp_path, monkeypatch):
    from jobhunter import backup, sqldb
    monkeypatch.setattr(backup, "DATA", tmp_path)
    monkeypatch.setattr(sqldb, "enabled", lambda: False)
    import sqlite3
    c = sqlite3.connect(tmp_path / "jobhunter.db")
    c.execute("CREATE TABLE t(x)"); c.execute("INSERT INTO t VALUES (1)"); c.commit(); c.close()
    real_copy = sqldb.copy
    first_copied, second_done = threading.Event(), threading.Event()

    def copy(conn, dst):
        out = real_copy(conn, dst)
        if threading.current_thread().name == "first":
            first_copied.set()
            second_done.wait(3)   # the second press runs while the first is still finishing
        return out
    monkeypatch.setattr(sqldb, "copy", copy)
    res, errs = {}, []

    def press(name):
        try:
            res[name] = backup.daily(force=True)
        except Exception as e:
            errs.append(repr(e))
        if name == "second":
            second_done.set()
    t1 = threading.Thread(target=press, args=("first",), name="first")
    t1.start()
    first_copied.wait(3)
    press("second")
    t1.join(5)
    assert not errs, errs
    assert all(r.get("backup") for r in res.values()), res


# ---------------------------------------------------------------------------------------------------------------
# H-API-8: restoring a backup that can't be opened (damaged file, made with another key) -> 500, not the
# "fails the database check; pick another backup" message request_restore was written to give.
# ---------------------------------------------------------------------------------------------------------------

@pytest.mark.xfail(strict=True, reason="H-API-8: restore of an unreadable backup raises RuntimeError/DatabaseError -> 500")
def test_restore_of_unreadable_backup_is_a_clear_400(conn_client, tmp_path, monkeypatch):
    from jobhunter import backup
    monkeypatch.setattr(backup, "DATA", tmp_path)
    (tmp_path / "backups").mkdir()
    (tmp_path / "backups" / "jobhunter-20260101-0300.db").write_bytes(b"not a database " * 400)
    r = conn_client.post("/api/connections/backup/restore",
                         json={"confirm": "restore", "name": "jobhunter-20260101-0300.db"}, headers=H)
    assert r.status_code == 400, (r.status_code, r.text)
    assert not (tmp_path / "restore.pending").exists()


# ---------------------------------------------------------------------------------------------------------------
# H-API-9: "Move my data there" accepts a relative folder ("LockLand", "Documents/jobs"): it is resolved against
# whatever the app process's working folder happens to be (on Windows often the install folder or System32).
# ---------------------------------------------------------------------------------------------------------------

@pytest.mark.xfail(strict=True, reason="H-API-9: data-folder move accepts a relative path, resolved against the process cwd")
def test_data_folder_move_refuses_a_relative_path(conn_client, tmp_path, monkeypatch):
    from jobhunter import connections as C
    from jobhunter.desktop import move
    monkeypatch.setattr(move, "cfg_dir", lambda: tmp_path / "appcfg")
    monkeypatch.setattr(C, "RESTART_HOOK", None)
    monkeypatch.chdir(tmp_path)
    r = conn_client.post("/api/connections/home", json={"path": "LockLand data", "mode": "move"}, headers=H)
    assert r.status_code == 400, r.text
    assert not (tmp_path / "appcfg" / move.PENDING).exists()


def test_data_folder_move_still_refuses_inside_current_folder(conn_client, tmp_path, monkeypatch):
    from jobhunter import connections as C
    from jobhunter.desktop import move
    monkeypatch.setattr(move, "cfg_dir", lambda: tmp_path / "appcfg")
    monkeypatch.setattr(C, "RESTART_HOOK", None)
    monkeypatch.setattr(C, "HOME", tmp_path)
    for path, mode in ((str(tmp_path), "move"), (str(tmp_path / "sub"), "move"), (str(tmp_path / "x"), "use"),
                       (str(tmp_path / "y"), "copy")):
        r = conn_client.post("/api/connections/home", json={"path": path, "mode": mode}, headers=H)
        assert r.status_code == 400, (path, mode, r.text)
    assert not (tmp_path / "appcfg" / move.PENDING).exists()


# ---------------------------------------------------------------------------------------------------------------
# H-API-10: a field of the wrong type (number, list, null) in a request body is a bare 500 "Internal Server
# Error" instead of a 400 that says what is wrong. Each case below is one route.
# ---------------------------------------------------------------------------------------------------------------

BAD_BODIES = [
    ("job", "answer", {"question": None, "answer": "1 month", "save": True}),
    ("job", "answer", {"question": "Notice period?", "answer": 30}),
    ("job", "edit", {"letter": 12345}),
    ("job", "reject", {"reason": ["location"]}),
    ("conn", "/api/connections/secret", {"name": ["JOOBLE_API_KEY"], "value": "k"}),
    ("conn", "/api/connections/secret", {"name": "JOOBLE_API_KEY", "value": 12345}),
    ("conn", "/api/connections/notify", {"events": ["waiting"]}),
    ("conn", "/api/connections/notify", {"quiet_hours": ["22:00"]}),
    ("conn", "/api/connections/source", {"key": ["remotive"], "enabled": True}),
    ("conn", "/api/setup", {"roles": 5}),
    ("conn", "/api/setup", {"roles": "IT support", "max_age_days": {"days": 3}}),
    ("conn", "/api/setup", {"roles": "IT support", "about": "Alex"}),
    ("conn", "/api/connections/recovery-key/restore", {"key": 1234}),
    ("conn", "/api/window", {"path": ["/"]}),
]


@pytest.mark.parametrize("kind,route,body", BAD_BODIES, ids=[f"{r.strip('/').replace('/', '_')}-{i}"
                                                              for i, (_k, r, _b) in enumerate(BAD_BODIES)])
@pytest.mark.xfail(strict=True, reason="H-API-10: wrong-typed JSON fields crash the route (500) instead of a 400")
def test_wrong_typed_fields_are_a_400_not_a_500(kind, route, body, client, db, fake, tmp_path, cfgfile,  # noqa: F811
                                               monkeypatch):
    from jobhunter import connections as C
    from jobhunter import secrets
    monkeypatch.setattr(master, "save_qa", lambda *a, **k: None)
    monkeypatch.setattr(C, "source_test", lambda *a, **k: {"ok": True})
    monkeypatch.setattr(secrets, "set", lambda *a, **k: None)
    monkeypatch.setattr(secrets, "delete", lambda *a, **k: None)
    _, rv = client
    if kind == "job":
        jid = ready(db, fake, tmp_path)
        r = _client(rv).post(f"/api/jobs/{jid}/{route}", json=body)
    else:
        from fastapi.testclient import TestClient
        r = TestClient(rv.app, base_url="http://localhost", raise_server_exceptions=False).post(route, json=body,
                                                                                                headers=H)
    assert r.status_code < 500, (r.status_code, r.text[:200])


# ---------------------------------------------------------------------------------------------------------------
# Regression guards: behaviour that works today and must keep working.
# ---------------------------------------------------------------------------------------------------------------

def test_every_job_button_on_a_missing_job_is_404(client):  # noqa: F811
    c, rv = client
    c = _client(rv)
    for how, path, body in (("get", "card", None), ("get", "notes", None), ("get", "handoff", None),
                            ("post", "restore", {}), ("post", "approve", {}), ("post", "edit", {"letter": "x"}),
                            ("post", "answer", {"question": "q", "answer": "a"}), ("post", "reject", {}),
                            ("post", "redraft", {}), ("post", "submitted", {}), ("post", "stage", {"stage": "offer"}),
                            ("post", "cv/open", {}), ("post", "cv/choice", {"use": "standard"}),
                            ("post", "cv/build", {})):
        r = c.get(f"/api/jobs/424242/{path}") if how == "get" else c.post(f"/api/jobs/424242/{path}", json=body)
        assert r.status_code == 404, (path, r.status_code, r.text)


@pytest.mark.xfail(strict=True, reason="H-API-11: a job id beyond SQLite's 64-bit range is an OverflowError 500, not 404")
def test_huge_job_id_is_404(client):  # noqa: F811
    c, rv = client
    r = _client(rv).get("/api/jobs/99999999999999999999999/card")
    assert r.status_code == 404, r.status_code


def test_illegal_button_presses_are_409_and_change_nothing(client, db, fake, tmp_path):  # noqa: F811
    c, rv = client
    jid = ready(db, fake, tmp_path)
    assert c.post(f"/api/jobs/{jid}/reject", json={"reason": "location"}).status_code == 200
    n = len(db.events(jid))
    c2 = _client(rv)
    assert c2.post(f"/api/jobs/{jid}/approve", json={}).status_code == 409        # approve a rejected job
    assert c2.post(f"/api/jobs/{jid}/submitted").status_code == 409               # rejected -> applied isn't allowed
    assert c2.post(f"/api/jobs/{jid}/reject", json={}).status_code == 409         # reject twice
    assert c2.post(f"/api/jobs/{jid}/stage", json={"stage": "offer"}).status_code == 409
    assert db.job(jid)["state"] == "rejected" and len(db.events(jid)) == n
    assert c2.post(f"/api/jobs/{jid}/restore").status_code == 200
    assert db.job(jid)["state"] == "scored"
    assert c2.post(f"/api/jobs/{jid}/restore").status_code == 409                 # already back


def test_applied_job_cannot_be_moved_again(client, db, fake, tmp_path):  # noqa: F811
    c, rv = client
    jid = ready(db, fake, tmp_path)
    assert c.post(f"/api/jobs/{jid}/approve", json={}).status_code == 200
    assert c.post(f"/api/jobs/{jid}/submitted").status_code == 200
    c2 = _client(rv)
    for path, body in (("submitted", None), ("approve", {}), ("reject", {}), ("restore", None)):
        assert c2.post(f"/api/jobs/{jid}/{path}", json=body).status_code == 409, path
    assert c2.post(f"/api/jobs/{jid}/redraft").status_code == 409
    assert db.job(jid)["state"] == "submitted"
    assert db.submitted_today() == 1


@pytest.mark.xfail(strict=True, reason="H-API-12: a second Approve while the first email is still sending moves "
                   "submitting -> approved -> submitting and sends the application email a second time")
def test_email_approve_pressed_again_while_sending_sends_once(client, db, fake, tmp_path, monkeypatch):  # noqa: F811
    """Deterministic: the second press arrives while the first one is inside gmail.send (state 'submitting').
    states.ALLOWED lets submitting -> approved, so the second press passes db.move(..., "approved") and sends the
    same application again; the first press then ends 200 and the second 409, so the page looks fine."""
    from jobhunter import gmail
    c, rv = client
    jid = ready(db, fake, tmp_path, apply_email="jobs@acme.example")
    monkeypatch.setattr(rv, "attachment_problem", lambda p: None)
    local = threading.local()   # one connection per thread, as DB.shared() gives the app
    monkeypatch.setattr(rv, "_db", lambda: getattr(local, "db", None) or setattr(local, "db", DB(db.path)) or local.db)
    cl = _client(rv)
    sends, second = [], []

    def send(*a, **k):
        sends.append(a[0])
        if len(sends) == 1:  # the user presses Send again while the first email is still going out
            t = threading.Thread(target=lambda: second.append(
                cl.post(f"/api/jobs/{jid}/approve", json={"confirm_email": True}).status_code))
            t.start()
            t.join(10)
    monkeypatch.setattr(gmail, "send", send)
    first = cl.post(f"/api/jobs/{jid}/approve", json={"confirm_email": True}).status_code
    assert len(sends) == 1, f"the application email was sent {len(sends)} times (codes {first}, {second})"
    assert db.job(jid)["state"] == "submitted"


def test_email_approve_pressed_twice_after_sending_sends_once(client, db, fake, tmp_path, monkeypatch):  # noqa: F811
    """Guard: a second press after the first send finished is refused (409) and sends nothing."""
    from unittest import mock
    from jobhunter import gmail
    c, rv = client
    jid = ready(db, fake, tmp_path, apply_email="jobs@acme.example")
    monkeypatch.setattr(rv, "attachment_problem", lambda p: None)
    sent = mock.Mock()
    monkeypatch.setattr(gmail, "send", sent)
    cl = _client(rv)
    assert cl.post(f"/api/jobs/{jid}/approve", json={"confirm_email": True}).status_code == 200
    assert cl.post(f"/api/jobs/{jid}/approve", json={"confirm_email": True}).status_code == 409
    sent.assert_called_once()


def test_add_job_validates_and_refuses_duplicates(client, monkeypatch):  # noqa: F811
    c, rv = client
    _no_drafting(rv, monkeypatch)
    c = _client(rv)
    assert c.post("/api/jobs/add", json={"title": "", "text": AD}).status_code == 400
    assert c.post("/api/jobs/add", json={"title": "Engineer", "text": "too short"}).status_code == 400
    assert c.post("/api/jobs/add", json={"title": "Engineer", "text": AD, "url": "javascript:alert(1)"}).status_code == 400
    assert c.post("/api/jobs/add", json={"title": "Engineer", "text": AD, "apply_email": "nope"}).status_code == 400
    big = {"title": "Ingeniero de soporte – Ñandú ☕" * 20, "company": "Acmé" * 100, "text": AD * 400,
           "location": "Málaga " * 50, "tailor_cv": False}
    r = c.post("/api/jobs/add", json=big)
    assert r.status_code == 200, r.text
    assert c.post("/api/jobs/add", json=big).status_code == 409


def test_redraft_while_letter_is_being_written_is_409(client, db, fake, tmp_path):  # noqa: F811
    c, rv = client
    db.upsert_job(job())
    jid = max(j["id"] for j in db.jobs())
    for s in ("extracted", "scored", "generated"):
        db.move(jid, s)
    r = _client(rv).post(f"/api/jobs/{jid}/redraft")
    assert r.status_code == 409 and db.job(jid)["state"] == "generated"


def test_setup_save_refuses_without_roles_and_keeps_config(conn_client, cfgfile):
    before = cfgfile.read_text(encoding="utf-8")
    r = conn_client.post("/api/setup", json={"roles": ""}, headers=H)
    assert r.status_code == 400 and cfgfile.read_text(encoding="utf-8") == before
    r = conn_client.post("/api/setup", json={"roles": "IT support", "min_salary": "50k"}, headers=H)
    assert r.status_code == 400 and cfgfile.read_text(encoding="utf-8") == before


def test_setup_save_round_trips_unicode(conn_client, cfgfile):
    import yaml
    r = conn_client.post("/api/setup", json={"roles": "Técnico de sistemas, Инженер", "home_city": "Málaga",
                                             "skills": "Intune\nÑ-tools", "work_mode": "any"}, headers=H)
    assert r.status_code == 200, r.text
    raw = yaml.safe_load(cfgfile.read_text(encoding="utf-8"))
    assert raw["search"]["queries"] == ["Técnico de sistemas", "Инженер"]
    assert raw["rules"]["home_cities"][0] == "málaga" and "Ñ-tools" in raw["targets"]["keywords"]


def test_ui_lang_unknown_code_falls_back(conn_client, tmp_path, monkeypatch):
    from jobhunter import i18n
    from jobhunter.i18n import ai_text
    monkeypatch.setattr(i18n, "_prefs_file", lambda: tmp_path / "prefs.json")
    monkeypatch.setattr(ai_text, "prewarm", lambda code: None)
    r = conn_client.post("/api/ui/lang", json={"lang": "es"}, headers=H)
    assert r.status_code == 200 and r.json()["lang"] == "es"
    r = conn_client.post("/api/ui/lang", json={"lang": "<script>"}, headers=H)
    assert r.status_code == 200 and r.json()["lang"] in i18n.LANGS
    assert conn_client.post("/api/ui/lang", json={"lang": "es"}).status_code == 403   # no X-Jobhunter header


def test_accounts_reveal_and_forget_unknown_site_are_404(conn_client):
    for route in ("/api/accounts/reveal", "/api/accounts/forget"):
        for site in ("", "nobody.example", "../../etc"):
            assert conn_client.post(route, json={"site": site}).status_code == 404


def test_backup_restore_refuses_names_not_in_the_list(conn_client, tmp_path, monkeypatch):
    from jobhunter import backup
    monkeypatch.setattr(backup, "DATA", tmp_path)
    (tmp_path / "backups").mkdir()
    for name in ("../jobhunter.db", "/etc/passwd", "", "jobhunter-x.db"):
        r = conn_client.post("/api/connections/backup/restore", json={"confirm": "restore", "name": name}, headers=H)
        assert r.status_code == 400, (name, r.text)
    r = conn_client.post("/api/connections/backup/restore", json={"name": "x"}, headers=H)
    assert r.status_code == 400
    assert not (tmp_path / "restore.pending").exists()


def test_secret_endpoint_refuses_unknown_names(conn_client):
    for name in ("DB_KEY", "ATS_PW:x", "JOOBLE_API_KEY_ZZ", "", None):
        r = conn_client.post("/api/connections/secret", json={"name": name, "value": "x"}, headers=H)
        assert r.status_code == 400, name


# ---------------------------------------------------------------------------------------------------------------
# Findings from the real Windows app, reproduced here.
# H-API-PHX-1: GET /api/connections (the Configuration page, and its refreshes) asks Ollama for its model list on
# every call, inline and uncached (requests.get(.../api/tags, timeout=5) in llm.available via ollama_state). With
# localhost resolving to IPv6 first on Windows (known #5) or Ollama busy loading a model, each open waits 2-5 s.
# ---------------------------------------------------------------------------------------------------------------

@pytest.mark.xfail(strict=True, reason="H-API-PHX-1: /api/connections waits on an uncached Ollama probe every call")
def test_configuration_status_does_not_wait_on_ollama_each_time(monkeypatch):
    import time
    from jobhunter import connections as C
    from jobhunter import llm
    calls = []

    def slow_tags(cfg):  # Ollama answering slowly (IPv6 fallback, model loading)
        calls.append(1)
        time.sleep(1.0)
        return set()
    monkeypatch.setattr(llm, "available", slow_tags)
    monkeypatch.setattr(C, "legacy_candidates", lambda: [])
    C.status()                       # the first open may start the probe
    t = time.monotonic()
    C.status()                       # opening the page again a moment later must not wait for Ollama again
    assert time.monotonic() - t < 0.5, f"waited {time.monotonic() - t:.2f} s, {len(calls)} Ollama probes"


# ---------------------------------------------------------------------------------------------------------------
# H-API-PHX-2: GET /api/queue sends every review card in full (letter, every sentence with its facts' text, all
# checks, tailored CV data, review links), ~3.5 KB per job here with a short fixture letter and no tailored CV,
# ~6.9 KB per job on the real app (1.16 MB for 169 jobs). The page shows one card at a time and already has
# GET /api/jobs/{id}/card for the full card; the queue is reloaded after every approve/reject/edit/answer.
# ---------------------------------------------------------------------------------------------------------------

@pytest.mark.xfail(strict=True, reason="H-API-PHX-2: /api/queue is ~3.5 KB per job (full cards), budget 1.5 KB")
def test_review_queue_payload_per_job_budget(client, db, fake, tmp_path):  # noqa: F811
    c, rv = client
    for i in range(10):
        ready(db, fake, tmp_path, external_id=f"q{i}", title=f"Endpoint Engineer {i}", company=f"Acme {i}")
    r = c.get("/api/queue")
    n = len(r.json()["review"])
    assert n == 10
    assert len(r.content) / n <= 1500, f"{len(r.content) / n:.0f} bytes per job"


# ---------------------------------------------------------------------------------------------------------------
# H-API-PHX-3: every config save (criteria page, source toggles, notifications, review links, Telegram, Gmail, AI
# apply) copies config.yaml to config.yaml.bak-<time> and nothing ever deletes old ones (21 on the real app).
# Writers: connections._edit_config, connections.set_source, connections.reset_sources, criteria.apply.
# ---------------------------------------------------------------------------------------------------------------

@pytest.mark.xfail(strict=True, reason="H-API-PHX-3: config.yaml.bak-* files are never pruned")
def test_config_backups_are_pruned(cfgfile):
    from jobhunter import connections as C
    from jobhunter import criteria
    for i in range(30):   # a month of saves
        (cfgfile.parent / f"config.yaml.bak-202611{i % 28 + 1:02d}-1{i % 10}0000").write_text("old: 1\n")
    C.set_source("remotive", False)
    C.set_notify_prefs({"digest_time": "07:15"})
    criteria.apply({"roles": "IT support"})
    left = sorted(cfgfile.parent.glob("config.yaml.bak-*"))
    assert len(left) <= 10, f"{len(left)} backups kept"
