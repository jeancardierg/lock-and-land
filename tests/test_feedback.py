"""Report a problem (lock_and_land/feedback.py, review/report.py): what is collected, what is never sent, the send routes."""
import base64
import io
import json
import zipfile

import pytest
from PIL import Image

from lock_and_land import feedback as F

def _img(fmt: str) -> str:  # a real 2x2 image: screenshots are opened and saved again
    out = io.BytesIO()
    Image.new("RGB", (2, 2), "red").save(out, fmt)
    return base64.b64encode(out.getvalue()).decode()


PNG, JPG = _img("PNG"), _img("JPEG")


@pytest.fixture(autouse=True)
def no_real_endpoint(monkeypatch):
    """Tests never post to the real feedback inbox: each one that sends passes its own fake endpoint."""
    monkeypatch.setattr(F, "ENDPOINT", "")


def form(**kw):
    base = {"kind": "bug", "title": "Tracker stays empty", "what": "Nothing shows", "steps": "Open Tracker",
            "expected": "My jobs", "include_device": False, "include_logs": False}
    base.update(kw)
    return base


# ---------------- redaction ----------------

def test_scrub_removes_personal_and_secret_text(monkeypatch):
    monkeypatch.setattr(F, "_private_words", lambda: ["Hostbox", "alexex"])
    monkeypatch.setattr(F, "_home_paths", lambda: [r"C:\Users\alexex", "C:/Users/alexex"])
    text = (r"2026-12-03 12:00:01 INFO opened C:\Users\alexex\AppData\Local\lock-and-land\data on HOSTBOX "
            "mail alex@example.com api_key=abcdef123456 Authorization: Bearer xyz.abc "
            "token a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6 from 192.168.1.20 call +34 612 345 678 "
            "WebView2 131.0.2903.70 took 1234 ms")
    out = F.scrub(text)
    for bad in ("alexex", "HOSTBOX", "alex@example.com", "abcdef123456", "xyz.abc", "a1b2c3d4e5f6a1b2c3d4",
                "192.168.1.20", "612 345 678"):
        assert bad not in out, bad
    assert "2026-12-03 12:00:01" in out and "1234 ms" in out and "<HOME>" in out


def test_device_info_keeps_versions_and_hides_the_user(monkeypatch):
    monkeypatch.setattr(F, "_private_words", lambda: ["Hostbox"])
    info = F.device_info({}, {"screen": "1920x1080", "scale": 1.25, "window": "1200x800", "theme": "dark"})
    assert info["app"]["version"] and info["os"]["name"] and "python" in info["runtime"]
    assert info["display"]["screen"] == "1920x1080"
    assert "Hostbox" not in json.dumps(info)


def test_logs_are_tailed_and_redacted(monkeypatch):
    from lock_and_land.config import DATA
    DATA.mkdir(parents=True, exist_ok=True)
    lines = [f"line {i} sent to someone@example.org" for i in range(500)]
    (DATA / "lock-and-land.log").write_text("\n".join(lines), encoding="utf-8")
    out = F.log_tail(200)
    assert "line 499" in out and "line 299" not in out
    assert "someone@example.org" not in out and "<EMAIL>" in out


# ---------------- the report ----------------

@pytest.mark.parametrize("bad,error", [
    ({"title": ""}, "short title"),
    ({"what": " "}, "Describe"),
    ({"kind": "hack"}, "Choose"),
    ({"reply_to": "not an email"}, "reply email"),
    ({"images": [{"type": "image/png", "data": PNG}] * 4}, "at most 3"),
    ({"images": [{"type": "image/png", "data": JPG}]}, "real image"),
    ({"images": [{"type": "image/svg+xml", "data": PNG}]}, "PNG, JPEG"),
    ({"images": [{"type": "image/png", "data": "%%%"}]}, "couldn't be read"),
])
def test_bad_forms_are_refused_with_a_reason(bad, error):
    with pytest.raises(F.ReportError, match=error):
        F.build(form(**bad))


def test_screenshots_over_5_mb_together_are_refused(monkeypatch):
    monkeypatch.setattr(F, "MAX_IMAGES_BYTES", 100)
    with pytest.raises(F.ReportError, match="over 5 MB"):
        F.build(form(images=[{"type": "image/png", "data": PNG}, {"type": "image/jpeg", "data": JPG}]))


def test_report_text_is_what_the_preview_shows():
    r = F.build(form(reply_to="alex@example.com", images=[{"type": "image/png", "data": PNG}]))
    p = F.preview(r)
    assert p["subject"].startswith("[Bug] Lock & Land ") and r["id"] in p["subject"]
    assert "Nothing shows" in p["text"] and "Open Tracker" in p["text"] and "alex@example.com" in p["text"]
    assert p["images"] == [{"name": "screenshot-1.png", "kb": 0}]
    assert r["device"] is None and r["logs"] == ""


def test_device_and_logs_are_included_when_ticked():
    r = F.build(form(include_device=True, include_logs=True, include_install_id=True))
    assert r["device"]["app"]["version"] and r["logs"] and len(r["install_id"]) == 12
    assert r["install_id"] == F.build(form(include_install_id=True))["install_id"]  # stable per install
    assert "--- Device ---" in F.as_text(r)


def test_only_an_apps_script_endpoint_is_used():
    assert F.settings({"feedback": {"endpoint": "https://evil.example.com/x"}})["endpoint"] == ""
    ok = "https://script.google.com/macros/s/abc/exec"
    assert F.settings({"feedback": {"endpoint": ok, "address": "fb@example.com"}}) == \
        {"address": "fb@example.com", "endpoint": ok, "ready": True}


# ---------------- sending ----------------

class Resp:
    def __init__(self, status=200, body=None):
        self.status_code, self._b = status, body if body is not None else {"ok": True}

    def json(self):
        return self._b


CFG = {"feedback": {"endpoint": "https://script.google.com/macros/s/abc/exec", "address": "fb@example.com"}}


def test_direct_route_posts_the_report(monkeypatch):
    import requests
    seen = {}

    def post(url, data, headers, timeout):
        seen.update(url=url, payload=json.loads(data))
        return Resp()
    monkeypatch.setattr(requests, "post", post)
    r = F.build(form(images=[{"type": "image/png", "data": PNG}]))
    assert F.send(r, CFG) == {"route": "direct", "id": r["id"]}
    assert seen["url"] == CFG["feedback"]["endpoint"] and seen["payload"]["website"] == ""
    assert seen["payload"]["images"][0]["name"] == "screenshot-1.png" and r["id"] in seen["payload"]["subject"]


def test_offline_reports_wait_in_the_outbox_and_go_later(monkeypatch):
    import requests

    def down(*a, **k):
        raise requests.ConnectionError("offline")
    monkeypatch.setattr(requests, "post", down)
    for p in F._outbox().glob("*.json"):
        p.unlink()
    r = F.build(form())
    out = F.send(r, CFG)
    assert out["route"] == "none" and out["queued"] and out["can_mail_app"] and F.waiting() == 1
    assert F.retry_outbox(CFG) == 0 and F.waiting() == 1  # still offline
    monkeypatch.setattr(requests, "post", lambda *a, **k: Resp())
    assert F.retry_outbox(CFG) == 1 and F.waiting() == 0


def test_a_refused_report_is_not_queued(monkeypatch):
    import requests
    monkeypatch.setattr(requests, "post", lambda *a, **k: Resp(200, {"ok": False, "error": "bad format"}))
    for p in F._outbox().glob("*.json"):
        p.unlink()
    out = F.send(F.build(form()), CFG)
    assert out["route"] == "none" and not out["queued"] and F.waiting() == 0


def test_a_busy_service_keeps_the_report_and_sends_it_later(monkeypatch):
    import requests
    monkeypatch.setattr(requests, "post", lambda *a, **k: Resp(200, {"ok": False, "error": "rate limited"}))
    for p in F._outbox().glob("*.json"):
        p.unlink()
    out = F.send(F.build(form()), CFG)
    assert out["route"] == "none" and out["queued"] and out["busy"] and F.waiting() == 1
    assert F.retry_outbox(CFG) == 0 and F.waiting() == 1  # still busy: kept, not set aside
    monkeypatch.setattr(requests, "post", lambda *a, **k: Resp())
    assert F.retry_outbox(CFG) == 1 and F.waiting() == 0


def test_own_mailbox_only_when_the_user_chose_it(monkeypatch):
    import requests
    from lock_and_land import gmail, mailimap
    monkeypatch.setattr(requests, "post", lambda *a, **k: Resp(500, {}))
    monkeypatch.setattr(gmail, "backend", lambda: ("imap", "alex@example.com"))
    sent = []
    monkeypatch.setattr(mailimap, "send", lambda user, m: sent.append(m) or "id")
    out = F.send(F.build(form(reply_to="someone.else@example.com")), CFG)
    assert out["route"] == "none" and not sent
    r = F.build(form(reply_to="alex@example.com", images=[{"type": "image/png", "data": PNG}]))
    assert F.send(r, CFG)["route"] == "email"
    m = sent[0]
    assert m["To"] == "fb@example.com" and m["From"] == "alex@example.com" and m["Reply-To"] == "alex@example.com"
    assert [p.get_filename() for p in m.iter_attachments()] == ["screenshot-1.png"]


def test_nothing_set_up_sends_nothing(monkeypatch):
    monkeypatch.setattr(F, "ADDRESS", "")
    monkeypatch.setattr(F, "ENDPOINT", "")
    out = F.send(F.build(form()), {})
    assert out["route"] == "none" and not out["queued"] and not out["can_mail_app"]


def test_mail_app_file_has_everything_and_a_mailto(tmp_path):
    r = F.build(form(include_logs=True, images=[{"type": "image/png", "data": PNG}]))
    out = F.save_for_mail_app(r, "fb@example.com", tmp_path)
    with zipfile.ZipFile(out["file"]) as z:
        assert sorted(z.namelist()) == ["logs.txt", "report.txt", "screenshot-1.png"]
    assert out["mailto"].startswith("mailto:fb@example.com?subject=%5BBug%5D") and r["id"] in out["mailto"]


# ---------------- page and API ----------------

def client():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from lock_and_land.review import report as R
    app = FastAPI()
    app.include_router(R.router)
    return TestClient(app, base_url="http://localhost")


def test_page_and_preview_then_send(monkeypatch):
    from lock_and_land.review import report as R
    monkeypatch.setattr(R, "load_config", lambda: CFG)
    monkeypatch.setattr(R, "_connected_email", lambda cfg: "")
    c = client()
    assert "Report a problem or suggest an idea" in c.get("/report").text
    st = c.get("/api/report").json()
    assert st["ready"] and st["direct"] and st["max_images"] == 3
    h = {"X-Lock-And-Land": "1"}
    assert c.post("/api/report/preview", json=form(title=""), headers=h).status_code == 400
    p = c.post("/api/report/preview", json=form(), headers=h).json()
    sent = []
    monkeypatch.setattr(F, "send_direct", lambda report, endpoint: sent.append(report["id"]) or "direct")
    assert c.post("/api/report/send", json={"id": p["id"]}, headers=h).json()["route"] == "direct"
    assert sent == [p["id"]]
    assert c.post("/api/report/send", json={"id": p["id"]}, headers=h).status_code == 404  # sent once only


def test_api_refuses_calls_from_outside_the_app():
    c = client()
    assert c.post("/api/report/preview", json=form()).status_code == 403  # no X-Lock-And-Land header


def test_report_page_is_linked_from_the_app():
    from pathlib import Path
    root = Path(F.__file__).parent
    from lock_and_land.review.pages import render
    for page in ("index.html", "setup.html", "connections.html"):  # the shared header (QA T6) has the link
        assert '"/report"' in render(page, "en"), page
    assert '"/report"' in (root / "desktop" / "app.py").read_text(encoding="utf-8")


def test_subject_passes_the_apps_script_check():
    import re
    from pathlib import Path
    gs = (Path(F.__file__).parents[1] / "packaging" / "feedback" / "apps-script.gs").read_text(encoding="utf-8")
    kind = re.search(r"const KIND = /(.+)/;", gs).group(1)
    for k in ("bug", "feature", "question"):
        assert re.match(kind, F.subject(F.build(form(kind=k)))), k


def test_apps_script_is_hardened():
    from pathlib import Path
    gs = (Path(F.__file__).parents[1] / "packaging" / "feedback" / "apps-script.gs").read_text(encoding="utf-8")
    assert "bcc" not in gs.lower() and "COPY_TO = " not in gs  # no hidden copy to any personal inbox
    assert "imageType_(bytes)" in gs and "0x89, 0x50, 0x4E, 0x47" in gs  # screenshots checked by their bytes
    assert "image/(png" not in gs  # never trust the sender's label
    assert "MAX_PER_HOUR = 20" in gs and "sentHour >= MAX_PER_HOUR" in gs  # global hourly limit
    assert "isOneAddress_(replyTo)" in gs and "254" in gs  # Reply-To: one plain address only


# ---------------- stability: no duplicate sends, no endless waits ----------------

def test_parallel_outbox_retries_send_each_report_once(monkeypatch):
    import threading
    import time

    import requests
    posts = []

    def slow_ok(*a, **k):
        posts.append(json.loads(k["data"])["id"])
        time.sleep(0.3)
        return Resp()
    for p in F._outbox().glob("*.json"):
        p.unlink()
    monkeypatch.setattr(requests, "post", lambda *a, **k: (_ for _ in ()).throw(requests.ConnectionError("x")))
    for _ in range(3):
        F.send(F.build(form()), CFG)
    assert F.waiting() == 3
    monkeypatch.setattr(requests, "post", slow_ok)
    ts = [threading.Thread(target=F.retry_outbox, args=(CFG,)) for _ in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(posts) == 3 and len(set(posts)) == 3 and F.waiting() == 0


def test_a_send_that_never_finishes_is_cut_off(monkeypatch):
    import threading
    import time

    import requests
    monkeypatch.setattr(F, "TOTAL_SEND_S", 0.3)
    monkeypatch.setattr(requests, "post", lambda *a, **k: threading.Event().wait())  # drips for ever
    t0 = time.monotonic()
    with pytest.raises(ConnectionError):
        F.send_direct(F.build(form()), "https://example.invalid/x")
    assert time.monotonic() - t0 < 2


def test_report_page_does_not_wait_for_a_slow_mailbox_check(monkeypatch):
    import threading
    import time

    from lock_and_land import connections
    from lock_and_land.review import report
    monkeypatch.setattr(connections, "gmail_state", lambda cfg: threading.Event().wait(5) or {"state": "ok"})
    t0 = time.monotonic()
    assert report._connected_email({"profile": {"email": "a@example.com"}}, wait=0.2) == ""
    assert time.monotonic() - t0 < 1
    monkeypatch.setattr(connections, "gmail_state", lambda cfg: {"state": "ok"})
    assert report._connected_email({"profile": {"email": "a@example.com"}}) == "a@example.com"
