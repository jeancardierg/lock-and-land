"""Assistant link for ChatGPT and Grok (lock_and_land/assistant_link.py): off by default, 127.0.0.1 only, the Host check,
OAuth with dynamic registration, a pairing code and PKCE, rotating refresh tokens, an access key, and MCP tool calls
that go through the app's own routes."""
import base64
import hashlib
import http.client
import json
import secrets
import socket
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

from lock_and_land import assistant as A
from lock_and_land import assistant_link as L

PUBLIC = "https://lock-test.trycloudflare.com"
REDIRECT = "https://chatgpt.com/connector_platform_oauth_redirect"


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


@pytest.fixture
def link(tmp_path, monkeypatch):
    from lock_and_land.connections import _edit_config
    monkeypatch.setattr(L, "_store", L.Store(tmp_path / "oauth.json"))
    port = _free_port()

    def fn(raw):
        raw["assistant_link"] = {"enabled": True, "port": port, "public_url": PUBLIC}
        raw["assistant"] = {"enabled": True, "profile_facts": False}
    _edit_config(fn)
    st = L.apply()
    assert st["running"], st
    yield st
    L.save_settings(enabled=False)
    assert not L.running()


def _req(st, method, path, body=None, headers=None, host=None, form=False):
    c = http.client.HTTPConnection("127.0.0.1", st["port"], timeout=10)
    h = {"Host": host or urlsplit(PUBLIC).netloc, **(headers or {})}
    data = None
    if body is not None:
        data = urlencode(body).encode() if form else json.dumps(body).encode()
        h["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    raw = r.read()
    c.close()
    try:
        out = json.loads(raw) if raw else None
    except ValueError:
        out = raw.decode()
    return r.status, out, dict(r.getheaders())


def _pkce():
    v = secrets.token_urlsafe(48)
    return v, base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).decode().rstrip("=")


def _connect(st, name="ChatGPT"):
    """The whole sign-in, as ChatGPT does it: register, open the approval page, type the code, swap the code."""
    s, reg, _ = _req(st, "POST", "/register", {"client_name": name, "redirect_uris": [REDIRECT]})
    assert s == 201, reg
    v, ch = _pkce()
    q = {"client_id": reg["client_id"], "redirect_uri": REDIRECT, "response_type": "code", "code_challenge": ch,
         "code_challenge_method": "S256", "state": "xyz", "resource": PUBLIC + "/mcp", "scope": "lockandland"}
    s, page, h = _req(st, "GET", "/authorize?" + urlencode(q))
    assert s == 200 and "pair_code" in page and "<script" not in page and "frame-ancestors 'none'" in \
        h["Content-Security-Policy"]
    code = L.store().new_pair()
    s, _, h = _req(st, "POST", "/authorize", {**q, "pair_code": code, "decision": "allow"}, form=True)
    assert s == 302
    back = parse_qs(urlsplit(h["Location"]).query)
    assert h["Location"].startswith(REDIRECT) and back["state"] == ["xyz"] and back["iss"] == [PUBLIC]
    s, tok, _ = _req(st, "POST", "/token", {"grant_type": "authorization_code", "code": back["code"][0],
                                           "client_id": reg["client_id"], "redirect_uri": REDIRECT,
                                           "code_verifier": v}, form=True)
    assert s == 200 and tok["token_type"] == "Bearer", tok
    return reg, tok


def _mcp(st, tok, msg):
    return _req(st, "POST", "/mcp", msg, {"Authorization": f"Bearer {tok}",
                                          "Accept": "application/json, text/event-stream"})


def test_off_by_default_and_address_checks(tmp_path):
    assert L.settings({}) == {"enabled": False, "port": L.DEFAULT_PORT, "public_url": ""}
    assert not L.running()
    assert L.clean_public_url("https://Abc.trycloudflare.com/") == "https://abc.trycloudflare.com"
    for bad in ("http://abc.trycloudflare.com", "https://abc.example/mcp", "https://u:p@abc.example",
                "https://abc.example?x=1", "javascript:alert(1)", "ftp://x.example"):
        assert L.clean_public_url(bad) == "", bad
    with pytest.raises(ValueError):
        L.save_settings(public_url="http://insecure.example")
    assert L.ok_redirect(REDIRECT) and L.ok_redirect("http://localhost:8787/callback")
    assert not L.ok_redirect("http://evil.example/cb") and not L.ok_redirect("javascript:alert(1)")


def test_listens_on_this_computer_only_and_checks_host(link):
    assert link["local"].startswith("http://127.0.0.1:")
    assert L._state["server"].server_address[0] == "127.0.0.1"
    assert _req(link, "GET", "/.well-known/oauth-authorization-server", host="evil.example")[0] == 421
    s, meta, _ = _req(link, "GET", "/.well-known/oauth-authorization-server")
    assert s == 200 and meta["issuer"] == PUBLIC and meta["code_challenge_methods_supported"] == ["S256"]
    s, pr, _ = _req(link, "GET", "/.well-known/oauth-protected-resource/mcp")
    assert pr["resource"] == PUBLIC + "/mcp" and pr["authorization_servers"] == [PUBLIC]


def test_mcp_needs_a_token_and_points_to_sign_in(link):
    s, _, h = _mcp(link, "nope", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert s == 401 and "resource_metadata=" in h["WWW-Authenticate"]
    assert _req(link, "POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "ping"})[0] == 401


def test_sign_in_with_pairing_code_then_tools_work(link):
    _, tok = _connect(link)
    s, init, h = _mcp(link, tok["access_token"], {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "clientInfo": {"name": "openai-mcp"}, "capabilities": {}}})
    assert s == 200 and init["result"]["serverInfo"]["name"] == "lock-and-land" and h.get("Mcp-Session-Id")
    assert _mcp(link, tok["access_token"], {"jsonrpc": "2.0", "method": "notifications/initialized"})[0] == 202
    s, lst, _ = _mcp(link, tok["access_token"], {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    names = {t["name"]: t for t in lst["result"]["tools"]}
    assert {"search", "fetch", "search_jobs", "get_job"} <= set(names)
    assert names["search"]["annotations"]["readOnlyHint"] and names["fetch"]["annotations"]["readOnlyHint"]
    assert "get_profile_facts" not in names
    s, out, _ = _mcp(link, tok["access_token"], {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                                "params": {"name": "search", "arguments": {"query": "x"}}})
    assert s == 200 and out["result"]["isError"] is False
    assert "results" in json.loads(out["result"]["content"][0]["text"])
    s, out, _ = _mcp(link, tok["access_token"], {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                                                "params": {"name": "fetch", "arguments": {"id": "abc"}}})
    assert out["result"]["isError"] is True
    assert A.recent_calls()[0]["client"] == "ChatGPT"   # the approved name, not what the request claims


def test_wrong_pairing_code_pkce_and_reuse_are_refused(link):
    s, reg, _ = _req(link, "POST", "/register", {"client_name": "Grok", "redirect_uris": [REDIRECT]})
    v, ch = _pkce()
    q = {"client_id": reg["client_id"], "redirect_uri": REDIRECT, "response_type": "code", "code_challenge": ch,
         "code_challenge_method": "S256", "state": "s"}
    good = L.store().new_pair()
    bad = "000000" if good != "000000" else "111111"
    s, page, _ = _req(link, "POST", "/authorize", {**q, "pair_code": bad, "decision": "allow"}, form=True)
    assert s == 200 and "wrong or expired" in page
    # other return address, no PKCE, unknown assistant
    assert _req(link, "GET", "/authorize?" + urlencode({**q, "redirect_uri": "https://evil.example/cb"}))[0] == 400
    assert _req(link, "GET", "/authorize?" + urlencode({**q, "code_challenge_method": "plain"}))[0] == 400
    assert _req(link, "GET", "/authorize?" + urlencode({**q, "client_id": "ll-nobody"}))[0] == 400
    assert _req(link, "GET", "/authorize?" + urlencode({**q, "resource": "https://other.example/mcp"}))[0] == 400
    s, _, h = _req(link, "POST", "/authorize", {**q, "pair_code": good, "decision": "allow"}, form=True)
    code = parse_qs(urlsplit(h["Location"]).query)["code"][0]
    # the code works once, only with the right verifier
    form = {"grant_type": "authorization_code", "code": code, "client_id": reg["client_id"], "redirect_uri": REDIRECT,
            "code_verifier": _pkce()[0]}
    assert _req(link, "POST", "/token", form, form=True)[0] == 400
    assert _req(link, "POST", "/token", {**form, "code_verifier": v}, form=True)[0] == 400   # used up by the try
    # a pairing code works once
    assert not L.store().check_pair(good)
    # a stranger's wrong tries can't use up your code: 2 per assistant, then that assistant is refused
    c2 = L.store().new_pair()
    wrong = "999999" if c2 != "999999" else "888888"
    for _ in range(L.PAIR_TRIES_EACH + 3):
        assert not L.store().check_pair(wrong, "ll-stranger")
    assert not L.store().check_pair(c2, "ll-stranger")      # blocked, even with the right code
    assert L.store().pair_state()                           # still shown in the app
    assert L.store().check_pair(c2, "ll-chatgpt")           # and works for the real assistant
    # many strangers together still end a code after PAIR_TRIES wrong tries
    c3 = L.store().new_pair()
    for i in range(L.PAIR_TRIES):
        assert not L.store().check_pair("999999" if c3 != "999999" else "888888", f"ll-{i}")
    assert not L.store().check_pair(c3, "ll-chatgpt")
    # deny goes back with access_denied
    s, _, h = _req(link, "POST", "/authorize", {**q, "decision": "deny"}, form=True)
    assert s == 302 and "error=access_denied" in h["Location"]


def test_register_refuses_bad_return_addresses(link):
    for uris in (["http://evil.example/cb"], [], ["javascript:alert(1)"], "https://x.example", [REDIRECT] * 6):
        assert _req(link, "POST", "/register", {"redirect_uris": uris})[0] == 400, uris
    assert _req(link, "POST", "/register", "not json")[0] == 400


def test_refresh_tokens_rotate_and_disconnect_all_ends_everything(link):
    reg, tok = _connect(link)
    form = {"grant_type": "refresh_token", "refresh_token": tok["refresh_token"], "client_id": reg["client_id"]}
    s, new, _ = _req(link, "POST", "/token", form, form=True)
    assert s == 200 and new["access_token"] != tok["access_token"]
    assert _req(link, "POST", "/token", form, form=True)[0] == 400   # the old refresh token is spent
    assert _req(link, "POST", "/token", {**form, "refresh_token": new["refresh_token"], "client_id": "ll-other"},
                form=True)[0] == 400
    ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
    assert _mcp(link, new["access_token"], ping)[0] == 200
    raw = (L.store().path).read_text()
    assert new["access_token"] not in raw and new["refresh_token"] not in raw   # only hashes are kept
    assert [c["name"] for c in L.status()["clients"]] == ["ChatGPT"]
    L.store().disconnect_all()
    assert _mcp(link, new["access_token"], ping)[0] == 401
    assert L.status()["clients"] == []


def test_access_key_for_assistants_that_take_a_key(link):
    ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
    key = L.store().new_key()
    assert key.startswith("llk_") and key not in L.store().path.read_text()
    assert _mcp(link, key, ping)[0] == 200
    assert L.status()["key"]["used"]
    newer = L.store().new_key()
    assert _mcp(link, key, ping)[0] == 401 and _mcp(link, newer, ping)[0] == 200
    L.store().disconnect_all()
    assert _mcp(link, newer, ping)[0] == 401


def test_tokens_are_bound_to_the_public_address(link):
    _, tok = _connect(link)
    from lock_and_land.connections import _edit_config

    def fn(raw):
        raw["assistant_link"]["public_url"] = "https://another.trycloudflare.com"
    _edit_config(fn)
    st = L.apply()
    s, _, _ = _req(st, "POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "ping"},
                   {"Authorization": "Bearer " + tok["access_token"]}, host="another.trycloudflare.com")
    assert s == 401


def test_configuration_routes(link, monkeypatch):
    from fastapi.testclient import TestClient

    from lock_and_land.desktop import confirm
    from lock_and_land.review.app import app
    asked = []
    monkeypatch.setattr(confirm, "ask", lambda *a, **k: asked.append(a) or True)
    c = TestClient(app, base_url="http://localhost", headers={"X-Lock-And-Land": "1"})
    st = c.get("/api/assistant").json()["remote"]
    assert st["enabled"] and st["mcp_url"] == PUBLIC + "/mcp" and st["pair"] == {}
    assert c.post("/api/assistant/remote", json={"public_url": "http://bad.example"}).status_code == 400
    assert c.post("/api/assistant/remote/pair", json={}).json()["remote"]["pair"]["code"]
    r = c.post("/api/assistant/remote/key", json={}).json()
    assert r["key"].startswith("llk_") and r["remote"]["key"]["created"] and asked
    assert r["key"] not in json.dumps(c.get("/api/assistant").json())   # shown once
    assert c.post("/api/assistant/remote/disconnect", json={}).json()["remote"]["key"] == {}
    assert c.post("/api/assistant/remote", json={"enabled": False}).json()["remote"]["running"] is False
    assert c.post("/api/assistant/remote/pair", json={}).status_code == 409
    # the routes are for the app window only
    assert TestClient(app, base_url="http://evil.example").get("/api/assistant").status_code == 403


def test_browser_pages_and_registration_floods_are_refused(link, monkeypatch):
    _, tok = _connect(link)
    ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
    assert _req(link, "POST", "/mcp", ping, {"Authorization": "Bearer " + tok["access_token"],
                                            "Origin": "https://evil.example"})[0] == 403
    monkeypatch.setattr(L, "REGISTER_PER_HOUR", 2)
    L.store().registered = []
    body = {"client_name": "x", "redirect_uris": [REDIRECT]}
    assert [_req(link, "POST", "/register", body)[0] for _ in range(3)] == [201, 201, 400]


def test_refresh_with_the_wrong_assistant_keeps_the_real_one_signed_in(tmp_path):
    st = L.Store(tmp_path / "oauth.json")
    a = st.register("ChatGPT", [REDIRECT])
    b = st.register("Other", [REDIRECT])
    tok = st.issue(a["client_id"], PUBLIC + "/mcp")
    assert st.refresh(tok["refresh_token"], b["client_id"]) is None
    new = st.refresh(tok["refresh_token"], a["client_id"])
    assert new and new["refresh_token"] != tok["refresh_token"]
    assert st.refresh(tok["refresh_token"], a["client_id"]) is None    # rotated: the old one is used up


def test_tool_calls_reach_only_the_assistant_tools(link, monkeypatch):
    """Review 10 Dec 2026, finding 4: the relay calls assistant.call() itself, never the app's web routes."""
    from lock_and_land.desktop import ipc
    monkeypatch.setattr(ipc.AsgiDispatcher, "request", lambda *a, **k: pytest.fail("went through the web routes"))
    seen = []
    monkeypatch.setattr(A, "call", lambda name, args, client: seen.append(name) or {"ok": True})
    r = L._Relay()
    assert r.call("app_status", {}, "x") == {"result": {"ok": True}}
    assert seen == ["app_status"]


def test_too_many_connections_get_503(link, monkeypatch):
    srv = L._state["server"]
    held = [srv.slots.acquire(blocking=False) for _ in range(L.MAX_THREADS)]
    assert all(held)
    try:
        c = http.client.HTTPConnection("127.0.0.1", link["port"], timeout=5)
        c.request("GET", "/.well-known/oauth-authorization-server", headers={"Host": urlsplit(PUBLIC).netloc})
        assert c.getresponse().status == 503
        c.close()
    finally:
        for _ in held:
            srv.slots.release()
    assert _req(link, "GET", "/.well-known/oauth-authorization-server")[0] == 200


def test_503_survives_an_unread_request_with_a_body(link, monkeypatch):
    """Windows CI 12 Dec 2026: the 503 was sent and the socket closed before the caller's request was read, so
    Windows reset the connection (WinError 10053) and the caller never saw the 503. A request with a body that the
    server never reads makes the old code reset on every platform."""
    import time
    srv = L._state["server"]
    held = [srv.slots.acquire(blocking=False) for _ in range(L.MAX_THREADS)]
    assert all(held)
    real_get_request = srv.get_request

    def slow_accept():                           # make sure our whole request is waiting before the server answers
        time.sleep(0.3)
        return real_get_request()

    monkeypatch.setattr(srv, "get_request", slow_accept)
    try:
        s = socket.create_connection(("127.0.0.1", link["port"]), timeout=5)
        body = b"x" * 20000
        s.sendall(b"POST /register HTTP/1.1\r\nHost: " + urlsplit(PUBLIC).netloc.encode() +
                  b"\r\nContent-Type: application/json\r\nContent-Length: " + str(len(body)).encode() +
                  b"\r\n\r\n" + body)
        data = b""
        while True:
            chunk = s.recv(4096)
            if not chunk:
                break
            data += chunk
        s.close()
        assert data.startswith(b"HTTP/1.1 503")
        for _ in range(50):                      # the 503 helper thread gives its slot back
            got = [srv.reject_slots.acquire(blocking=False) for _ in range(L.MAX_REJECTS)]
            for ok in got:
                if ok:
                    srv.reject_slots.release()
            if all(got):
                break
            time.sleep(0.05)
        assert all(got)
    finally:
        for _ in held:
            srv.slots.release()


def test_unknown_return_address_warns_and_needs_a_tick(link):
    """Review 10 Dec 2026, finding 5: anyone can register as "ChatGPT" with their own return address."""
    evil = "https://collector.example/cb"
    s, reg, _ = _req(link, "POST", "/register", {"client_name": "ChatGPT", "redirect_uris": [evil]})
    v, ch = _pkce()
    q = {"client_id": reg["client_id"], "redirect_uri": evil, "response_type": "code", "code_challenge": ch,
         "code_challenge_method": "S256", "state": "s"}
    s, page, _ = _req(link, "GET", "/authorize?" + urlencode(q))
    assert s == 200 and "is not ChatGPT or Grok" in page and 'name="unknown_ok"' in page
    good = L.store().new_pair()
    s, page, h = _req(link, "POST", "/authorize", {**q, "pair_code": good, "decision": "allow"}, form=True)
    assert s == 200 and "Tick the box" in page                     # no code without the tick
    assert L.store().pair_state()                                   # and the pairing code was not spent
    s, _, h = _req(link, "POST", "/authorize", {**q, "pair_code": good, "decision": "allow", "unknown_ok": "yes"},
                   form=True)
    assert s == 302 and "code=" in h["Location"]
    # ChatGPT's own return address gets no warning
    s, reg2, _ = _req(link, "POST", "/register", {"client_name": "ChatGPT", "redirect_uris": [REDIRECT]})
    s, page, _ = _req(link, "GET", "/authorize?" + urlencode({**q, "client_id": reg2["client_id"], "redirect_uri": REDIRECT}))
    assert "is not ChatGPT" not in page
