"""No browser automation: web jobs are a hand-off, and passwords saved by earlier builds stay usable."""
import importlib.util
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from lock_and_land import accounts, secrets

ROOT = Path(__file__).resolve().parents[1]
H = {"X-Lock-And-Land": "1"}
SITE = "acme.wd3.myworkdayjobs.com"


def test_no_form_filling_code_or_playwright_left():
    assert importlib.util.find_spec("lock_and_land.browser") is None
    from lock_and_land import tasks
    assert set(tasks.QUEUES) == {"main", "gpu"}
    for f in ("requirements.txt", "requirements-app.txt"):
        assert "playwright" not in (ROOT / f).read_text(encoding="utf-8").lower()
    assert "collect_data_files(\"playwright\")" not in (ROOT / "packaging" / "lock-and-land.spec").read_text(encoding="utf-8")
    from lock_and_land.review.app import app
    paths = {getattr(r, "path", "") for r in app.routes}
    assert not [p for p in paths if "/account/" in p or p.endswith("/refill") or "/connections/browser" in p]
    page = (ROOT / "lock_and_land" / "review" / "index.html").read_text(encoding="utf-8")
    assert "Approve &amp; fire" not in page and "account/create" not in page


@pytest.fixture
def saved(monkeypatch):
    from lock_and_land.desktop import confirm
    secrets.set(accounts.PREFIX + SITE, "Old-Pass-123")
    secrets.set(accounts.INDEX, json.dumps({SITE: {"email": "me@example.com", "company": "Acme",
                                                   "status": "created", "added": "2026-11-23"}}))
    ans = {"yes": True}
    monkeypatch.setattr(confirm, "ask", lambda q, d="": ans["yes"])
    yield ans
    accounts.forget(SITE)


def test_saved_passwords_are_shown_all_at_once_after_the_popup_then_forgotten(saved):
    from lock_and_land.review.app import app
    c = TestClient(app, base_url="http://localhost")
    rows = c.get("/api/accounts", headers=H).json()["accounts"]
    assert rows == [{"site": SITE, "email": "me@example.com", "company": "Acme", "status": "created",
                     "added": "2026-11-23"}]
    assert "Old-Pass-123" not in json.dumps(rows) and "Old-Pass-123" not in secrets.get(accounts.INDEX)
    saved["yes"] = False
    assert c.post("/api/accounts/reveal", json={}, headers=H).status_code == 403
    assert c.post("/api/accounts/forget", json={}, headers=H).status_code == 403
    assert accounts.password(SITE) == "Old-Pass-123"
    saved["yes"] = True
    assert c.post("/api/accounts/reveal", json={}, headers=H).json()["accounts"] == [
        {"site": SITE, "email": "me@example.com", "password": "Old-Pass-123"}]
    assert c.post("/api/accounts/forget", json={}, headers=H).status_code == 200
    assert accounts.get(SITE) is None and accounts.password(SITE) is None and secrets.get(accounts.INDEX) is None
    # nothing left: the panel's list is empty, so the Waiting tab no longer shows it
    assert c.get("/api/accounts", headers=H).json()["accounts"] == []
    assert c.post("/api/accounts/reveal", json={}, headers=H).status_code == 404


def test_password_panel_copies_as_secret_and_nothing_saves_new_passwords():
    page = (ROOT / "lock_and_land" / "review" / "index.html").read_text(encoding="utf-8")
    assert "copyText(ACCTS[k].password,true)" in page and "window.llCopy(t,secret)" in page
    assert "Show all saved site passwords" in page and "I have saved them: forget them" in page
    # the empty Waiting tab still shows the panel (it used to be reachable only with jobs waiting)
    assert 'Nothing is waiting for you.</div>⟧\'+\'<div id="accts"></div>\';loadAccounts()' in page
    for f in (ROOT / "lock_and_land").rglob("*.py"):
        src = f.read_text(encoding="utf-8")
        assert "secrets.set(PREFIX" not in src and "secrets.set(accounts.PREFIX" not in src, f


def test_handoff_text_adds_only_answered_questions():
    from lock_and_land.review.app import handoff_text
    assert handoff_text("Dear team", []) == "Dear team"
    out = handoff_text("Dear team", [{"question": "Notice period?", "answer": "One month"},
                                     {"question": "Salary?", "answer": "", "needs_jean": True}])
    assert out.startswith("Dear team\n\n---\nScreening answers") and "Notice period?\nOne month" in out
    assert "Salary?" not in out
