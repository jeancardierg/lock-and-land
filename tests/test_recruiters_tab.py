"""Recruiters tab (decision after the ponytail audit, finding 5): recruiter emails with their drafted reply, which you
copy and send yourself. The app never sends them."""
import json

import pytest

from lock_and_land.review import recruiters as rt

from .test_regress_ui import AppWindow, _playwright, app_env  # noqa: F401  (pytest fixture)


@pytest.fixture
def env(app_env, monkeypatch):  # noqa: F811
    monkeypatch.setattr(rt, "_db", lambda: app_env["db"].__class__.shared(app_env["tmp"] / "ui.db"))
    monkeypatch.setattr(rt, "load_config", lambda: {**app_env["cfg"], "recruiters": {"enabled": True}})
    return app_env


def call(env, method, path, body=None):
    h = {"content-type": "application/json", "x-lock-and-land": "1"} if body is not None else {}
    r = env["disp"].request(method, path, h, json.dumps(body).encode() if body is not None else b"")
    return r["status"], json.loads(r["body"] or b"null")


def msg(db, n, recruiter=1, status="drafted", body="We have a role for you.", draft="Hi Ana, thanks! Alex",
        channel="gmail", thread="18c2f0a1b2c3d4e5", link=""):
    db.upsert_msg({"channel": channel, "gmail_id": str(n), "thread_id": thread, "sender_name": f"Ana {n}",
                   "sender_email": f"ana{n}@recruit.example", "subject": f"Role {n}", "body": body, "link": link,
                   "received_at": f"2026-12-0{n}T10:00:00"})
    db.update_msg(n, is_recruiter=recruiter, status=status, draft_reply=draft, fit="good")
    return n


def test_list_shows_recruiters_only_newest_first(env):
    db = env["db"]
    msg(db, 1); msg(db, 2); msg(db, 3, recruiter=0, status="ignored"); msg(db, 4, status="answered")
    st, d = call(env, "GET", "/api/recruiters")
    assert st == 200 and [m["id"] for m in d["messages"]] == [2, 1, 4]   # answered ones last
    assert d["open"] == 2
    assert d["messages"][0]["open_url"] == "https://mail.google.com/mail/u/0/#all/18c2f0a1b2c3d4e5"
    st, q = call(env, "GET", "/api/queue")
    assert q["recruiters_open"] == 2


def test_imap_thread_id_becomes_a_gmail_link():
    assert rt.gmail_url("1784563211234567890") == "https://mail.google.com/mail/u/0/#all/" + format(1784563211234567890, "x")
    assert rt.gmail_url("javascript:alert(1)") == "" and rt.gmail_url(None) == ""


def test_linkedin_link_must_be_http(env):
    msg(env["db"], 1, channel="linkedin", link="javascript:alert(1)")
    msg(env["db"], 2, channel="linkedin", link="https://www.linkedin.com/messaging/thread/abc")
    st, d = call(env, "GET", "/api/recruiters")
    urls = {m["id"]: m["open_url"] for m in d["messages"]}
    assert urls == {1: "", 2: "https://www.linkedin.com/messaging/thread/abc"}


def test_answered_ignore_and_back(env):
    db = env["db"]
    msg(db, 1)
    assert call(env, "POST", "/api/recruiters/1/answered", {})[0] == 200
    assert db.msg(1)["status"] == "answered"
    call(env, "POST", "/api/recruiters/1/answered", {})              # pressed again: back to answer
    assert db.msg(1)["status"] == "drafted"
    call(env, "POST", "/api/recruiters/1/ignore", {})
    assert db.msg(1)["status"] == "ignored"
    assert call(env, "GET", "/api/recruiters")[1]["messages"] == []


def test_non_recruiter_and_unknown_ids_are_refused(env):
    msg(env["db"], 1, recruiter=0, status="ignored")
    assert call(env, "POST", "/api/recruiters/1/answered", {})[0] == 404
    assert call(env, "POST", "/api/recruiters/99/ignore", {})[0] == 404


def test_redraft_runs_in_the_background_once(env, monkeypatch):
    msg(env["db"], 1)
    started = []
    monkeypatch.setattr(rt.threading, "Thread", lambda target, daemon: type("T", (), {"start": lambda s: started.append(1)})())
    assert call(env, "POST", "/api/recruiters/1/redraft", {})[0] == 200
    assert call(env, "POST", "/api/recruiters/1/redraft", {})[0] == 409   # still writing the first one
    assert started == [1]
    rt._redrafting.clear()


def test_redraft_writes_a_new_reply(env, monkeypatch):
    from lock_and_land import recruiters
    msg(env["db"], 1, draft="old")
    monkeypatch.setattr(recruiters.llm, "draft_text", lambda *a, **k: "Hi Ana, new reply. Alex")
    monkeypatch.setattr(recruiters, "drafting_rules", lambda cfg: "")
    recruiters.redraft(env["db"], {"profile": {"name": "Alex Example"}, "recruiters": {}}, env["db"].msg(1))
    assert env["db"].msg(1)["draft_reply"] == "Hi Ana, new reply. Alex"


@pytest.fixture
def window(env):
    if not _playwright():
        pytest.skip("node + Playwright + Chromium not available")
    w = AppWindow(env)
    yield w
    w.close()


def test_tab_shows_a_hostile_email_as_text_and_copies_the_reply(env, window):
    msg(env["db"], 1, body='<img src=x onerror="window.__pwned=1">Hello', draft="Hi Ana, thanks! Alex")
    out = window.run("/#recruiters", """
      await until(() => typeof R === 'object' && R && R.messages.length === 1);
      await page.click('#rl .jr'); await wait(300);
      await page.click('#rl details summary'); await wait(200);
      await page.click('#rl .det button:has-text("Copy reply")'); await wait(500);
      return { tab: await page.evaluate(() => document.querySelector('#t-recruiters').className),
               label: await page.evaluate(() => document.querySelector('#t-recruiters').textContent),
               body: await page.evaluate(() => document.querySelector('#rl details pre').textContent),
               pwned: await page.evaluate(() => !!window.__pwned),
               toasts: await page.evaluate(() => window.__toasts || []) };""")
    assert out["tab"] == "on" and out["label"] == "Recruiters (1)", out
    assert out["body"].startswith("<img src=x") and out["pwned"] is False
    assert ("copy", "Hi Ana, thanks! Alex") in [tuple(c) for c in window.calls], window.calls
    assert out["_errors"] == []
