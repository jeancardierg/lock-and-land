"""Phone link (jobhunter/phonelink.py): off by default, TLS with a pinned certificate, a bearer token, an allowlist
of routes, no local paths in answers, no email approvals, and a lockout after many wrong tokens."""
import base64
import hashlib
import http.client
import json
import socket
import ssl

import pytest

from jobhunter import phonelink


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _decode(code: str) -> dict:
    assert code.startswith(phonelink.CODE_PREFIX)
    raw = code[len(phonelink.CODE_PREFIX):]
    return json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))


@pytest.fixture
def link():
    from jobhunter.connections import _edit_config
    port = _free_port()

    def fn(raw):
        raw["phone_link"] = {"enabled": True, "port": port}
    _edit_config(fn)
    st = phonelink.apply()
    assert st["running"], st
    yield st
    phonelink.set_enabled(False)
    assert not phonelink.running()


def _req(st, method, path, tok=None, body=None, pin=True):
    info = _decode(st["code"])
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE  # the phone pins the fingerprint instead of trusting a CA; checked below
    c = http.client.HTTPSConnection("127.0.0.1", st["port"], context=ctx, timeout=30)
    c.connect()
    if pin:
        der = c.sock.getpeercert(binary_form=True)
        assert hashlib.sha256(der).hexdigest() == info["f"]
    hdrs = {"Content-Type": "application/json"}
    if tok is not False:
        hdrs["Authorization"] = f"Bearer {tok or info['t']}"
    c.request(method, path, body=json.dumps(body).encode() if body is not None else None, headers=hdrs)
    r = c.getresponse()
    out = r.status, json.loads(r.read() or b"null")
    c.close()
    return out


def test_off_by_default():
    phonelink.stop()
    from jobhunter.connections import _edit_config

    def fn(raw):
        raw.pop("phone_link", None)
    _edit_config(fn)
    st = phonelink.status()
    assert st["enabled"] is False and st["running"] is False and "code" not in st
    assert phonelink.apply()["running"] is False


def test_allowlist_only():
    ok = [("GET", "/api/queue"), ("GET", "/api/jobs/12/card"), ("GET", "/api/tracker"), ("POST", "/api/jobs/3/reject"),
          ("POST", "/api/jobs/3/approve"), ("POST", "/api/jobs/3/stage"), ("GET", "/api/phone/hello"),
          ("POST", "/api/jobs/add"), ("POST", "/api/phone/search"), ("GET", "/api/phone/jobs/4"), ("GET", "/api/jobs/4/notes")]
    for m, p in ok:
        assert phonelink.match(m, p), (m, p)
    refused = [("GET", "/api/connections"), ("POST", "/api/connections/secret"), ("GET", "/api/accounts"),
               ("POST", "/api/accounts/reveal"), ("GET", "/configuration"), ("GET", "/"), ("GET", "/api/jobs"),
               ("GET", "/api/jobs/1/handoff"), ("POST", "/api/jobs/1/cv/open"), ("POST", "/api/jobs/1/edit"),
               ("GET", "/api/queue/../connections"), ("GET", "/api/jobs/1/card/x"),
               ("POST", "/api/queue"), ("GET", "/api/jobs/abc/card"), ("GET", "/static/x.js"), ("GET", "/setup")]
    for m, p in refused:
        assert phonelink.match(m, p) is None, (m, p)


def test_scrub_drops_local_paths():
    data = {"review": [{"id": 1, "attachment_path": "C:\\Users\\someone\\cv.pdf", "attachment": "cv.pdf"}]}
    assert phonelink.scrub(data) == {"review": [{"id": 1, "attachment": "cv.pdf"}]}


class FakeDispatcher:
    def __init__(self, route):
        self.route, self.calls = route, []

    def request(self, method, path, headers=None, body=b"", timeout=0):
        self.calls.append((method, path, json.loads(body) if body else None))
        if path.endswith("/card"):
            return {"status": 200, "body": json.dumps({"id": 5, "route": self.route}).encode()}
        return {"status": 200, "body": b'{"open": "https://jobs.example/5", "copy": "letter", "done": "ok"}'}


def test_email_applications_are_not_approved_from_the_phone():
    d = FakeDispatcher("email")
    st, data = phonelink.handle(d, "POST", "approve", ("5",), {"override": True})
    assert st == 409 and "computer" in data["detail"]
    assert [c[0] for c in d.calls] == ["GET"]  # never reached the approve route


def test_web_approve_passes_only_override():
    d = FakeDispatcher("manual")
    st, data = phonelink.handle(d, "POST", "approve", ("5",), {"override": True})
    assert st == 200 and data["copy"] == "letter"
    assert d.calls[-1] == ("POST", "/api/jobs/5/approve", {"override": True})


def test_end_to_end_tls_token_and_routes(link):
    st, data = _req(link, "GET", "/api/phone/hello", tok=False)
    assert st == 401
    st, data = _req(link, "GET", "/api/phone/hello")
    assert st == 200 and data["app"] == "lockandland"
    st, data = _req(link, "GET", "/api/connections")
    assert st == 404
    st, data = _req(link, "GET", "/api/queue")
    assert st == 200 and "review" in data and "attachment_path" not in json.dumps(data)
    st, data = _req(link, "GET", "/api/tracker")
    assert st == 200 and "stages" in data
    st, data = _req(link, "POST", "/api/jobs/999999/stage", body={"stage": "interview", "x": 1})
    assert st == 404


def test_pairing_code_has_this_computer_and_pinned_cert(link):
    info = _decode(link["code"])
    assert info["v"] == 1 and info["p"] == link["port"] and len(info["t"]) >= 40 and len(info["f"]) == 64
    assert link["qr"].startswith("<svg")


def test_unpair_makes_old_code_useless(link):
    old = _decode(link["code"])["t"]
    new = phonelink.unpair()
    assert _decode(new["code"])["t"] != old
    assert _req(new, "GET", "/api/phone/hello", tok=old)[0] == 401
    assert _req(new, "GET", "/api/phone/hello")[0] == 200


def test_lockout_after_many_wrong_tokens(link, monkeypatch):
    for _ in range(phonelink.FAIL_LIMIT):
        assert _req(link, "GET", "/api/phone/hello", tok="wrong")[0] == 401
    assert _req(link, "GET", "/api/phone/hello")[0] == 429  # even the right token waits


def test_configuration_toggle_needs_native_yes(monkeypatch):
    from fastapi.testclient import TestClient
    from jobhunter.review.app import app
    asked = []
    from jobhunter.desktop import confirm
    monkeypatch.setattr(confirm, "ask", lambda q, d="": asked.append(q) or False)
    phonelink.stop()
    from jobhunter.connections import _edit_config
    _edit_config(lambda raw: raw.pop("phone_link", None))
    c = TestClient(app, base_url="http://localhost")
    r = c.post("/api/connections/phone-link", json={"enabled": True}, headers={"X-Jobhunter": "1"})
    assert r.status_code == 403 and asked and not phonelink.running()
    r = c.post("/api/connections/phone-link", json={"enabled": "yes"}, headers={"X-Jobhunter": "1"})
    assert r.status_code == 400


def test_phone_search_job_and_add(link):
    text = "We are hiring an endpoint engineer for Intune, Autopilot and Okta in Barcelona. " * 3
    st, out = _req(link, "POST", "/api/jobs/add", body={"title": "Endpoint engineer", "company": "Acme",
                                                          "text": text, "tailor_cv": False, "evil": 1})
    assert st == 200 and out["id"]
    st, found = _req(link, "POST", "/api/phone/search", body={"text": "autopilot"})
    assert st == 200 and [j["id"] for j in found["jobs"]] == [out["id"]]
    st, one = _req(link, "GET", f"/api/phone/jobs/{out['id']}")
    assert st == 200 and one["ad_text_untrusted"].startswith("We are hiring")
    assert _req(link, "GET", "/api/phone/jobs/987654")[0] == 404
    assert _req(link, "POST", "/api/phone/search", body={"stage": "all of them"})[0] == 400
    assert _req(link, "GET", f"/api/jobs/{out['id']}/notes")[0] == 200
