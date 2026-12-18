"""AI assistants (Claude Desktop and other MCP clients): what the tools return, what they never return, proposals
that wait for you, the lock-and-land-mcp helper's protocol, and the Claude Desktop settings file."""
from __future__ import annotations

import io
import json

import pytest

from lock_and_land import assistant as A
from lock_and_land import assistant_clients as clients
from lock_and_land import assistant_spec as spec
from lock_and_land import mcp_stdio

from .test_phase2 import cfg_for_tests, client, db, fake, job, ready  # noqa: F401


@pytest.fixture
def api(client):  # noqa: F811
    """The routes as the app window calls them (local Host, X-Lock-And-Land header)."""
    from fastapi.testclient import TestClient
    return TestClient(client[1].app, base_url="http://localhost", headers={"X-Lock-And-Land": "1"}), client[1]


@pytest.fixture
def on(db, tmp_path, monkeypatch, client):  # noqa: F811
    cfg = cfg_for_tests(tmp_path)
    cfg["assistant"] = {"enabled": True, "profile_facts": False}
    monkeypatch.setattr(A, "load_config", lambda: cfg)
    monkeypatch.setattr(A, "DB", type("FakeDB", (), {"shared": staticmethod(lambda: db)}))
    A._ready.discard(str(db.path))
    return cfg


def _applied(db, title="Service desk analyst", ext="7"):  # noqa: F811
    db.upsert_job(job(external_id=ext, title=title))
    jid = max(j["id"] for j in db.jobs())
    db.move(jid, "filtered", reason="test")
    db.move(jid, "submitted", actor="jean", reason="test")
    return jid


def test_switched_off_by_default_refuses_every_tool(db, tmp_path, monkeypatch):  # noqa: F811
    cfg = cfg_for_tests(tmp_path)
    monkeypatch.setattr(A, "load_config", lambda: cfg)
    monkeypatch.setattr(A, "DB", type("FakeDB", (), {"shared": staticmethod(lambda: db)}))
    assert A.settings(cfg) == {"enabled": False, "profile_facts": False}
    with pytest.raises(A.ToolError, match="switched off"):
        A.call("search_jobs", {})
    assert A.recent_calls()[0] == {**A.recent_calls()[0], "tool": "search_jobs", "ok": False}


def test_search_and_get_job_return_only_listed_fields(on, db, fake, tmp_path):  # noqa: F811
    jid = ready(db, fake, tmp_path)
    out = A.call("search_jobs", {"text": "intune", "stage": "letter_ready"}, "claude-ai")
    assert [j["id"] for j in out["jobs"]] == [jid]
    assert set(out["jobs"][0]) == {"id", "title", "company", "location", "remote", "score", "list", "source", "url",
                                   "posted", "found"}
    assert A.call("search_jobs", {"text": "no-such-word"})["jobs"] == []
    one = A.call("get_job", {"job_id": jid})
    assert one["ad_text_untrusted"].startswith("We need Microsoft Intune") and one["letter_draft"]
    blob = json.dumps(one)
    for secret in ("attachment_path", str(tmp_path), "cv_main", ".pdf"):
        assert secret not in blob
    with pytest.raises(A.ToolError, match="no job"):
        A.call("get_job", {"job_id": 999999})


def test_arguments_are_checked(on):
    for bad, why in (({"job_id": "1"}, "whole number"), ({"job_id": 0}, "out of range"), ({"x": 1}, "Unknown"),
                     ({}, "Missing")):
        with pytest.raises(A.ToolError, match=why):
            A.call("get_job", bad)
    with pytest.raises(A.ToolError, match="one of"):
        A.call("search_jobs", {"stage": "everything"})
    with pytest.raises(A.ToolError, match="too long"):
        A.call("search_jobs", {"text": "x" * 201})
    with pytest.raises(A.ToolError, match="no tool"):
        A.call("send_email", {})


def test_search_text_is_not_sql(on, db, fake, tmp_path):  # noqa: F811
    ready(db, fake, tmp_path)
    for t in ("%", "_", "' OR 1=1 --", "\\"):
        assert A.call("search_jobs", {"text": t})["jobs"] == []


def test_profile_facts_need_their_own_switch(on, monkeypatch):
    with pytest.raises(A.ToolError, match="CV facts"):
        A.call("get_profile_facts", {})
    assert "get_profile_facts" not in [t["name"] for t in spec.mcp_tools(profile_facts=False)]
    on["assistant"]["profile_facts"] = True
    out = A.call("get_profile_facts", {})
    assert out["facts"] and set(out) == {"experience", "facts", "skills_verified", "rule"}   # no identity, no Q&A


def test_letters_and_history_hide_contact_details(on, db, fake, tmp_path):  # noqa: F811
    jid = ready(db, fake, tmp_path)
    on["profile"].update(email="alex@example.com", phone="+34 600 111 222", linkedin_url="https://linkedin.com/in/alex")
    db.update_job(jid, cover_letter="x")
    app_row = db.application(jid)
    db.update_application(app_row["id"], letter_text="Dear team,\nAlex\nalex@example.com · +34 600111222 · "
                                                     "https://linkedin.com/in/alex")
    db.conn.execute("INSERT INTO job_events(job_id, from_state, to_state, actor, reason) VALUES (?,?,?,?,?)",
                    (jid, "needs_review", "needs_review", "jean", "emailed to hr@acme.example"))
    db.conn.commit()
    blob = json.dumps(A.call("get_job", {"job_id": jid}))
    for leak in ("alex@example.com", "600111222", "600 111 222", "linkedin.com/in/alex", "hr@acme.example"):
        assert leak not in blob, leak
    assert "[your phone]" in blob and "[your LinkedIn]" in blob


def test_criteria_leave_out_contact_details_and_cv(on):
    out = A.call("get_criteria", {})
    assert set(out) == set(A.CRITERIA_FIELDS) and "about" not in out


def test_proposals_change_nothing_until_confirmed(on, api, db, fake, tmp_path):  # noqa: F811
    c, _ = api
    jid = ready(db, fake, tmp_path)
    p = A.call("propose_reject", {"job_id": jid, "reason": "location"}, "claude-ai")
    assert p["status"] == "waiting for the user" and db.job(jid)["state"] == "needs_review"
    again = A.call("propose_reject", {"job_id": jid, "reason": "location"}, "claude-ai")
    assert again["proposal_id"] == p["proposal_id"]          # the same ask twice is one proposal
    waiting = c.get("/api/assistant").json()["proposals"]
    assert [w["id"] for w in waiting] == [p["proposal_id"]] and waiting[0]["client"] == "claude-ai"
    r = c.post(f"/api/assistant/proposals/{p['proposal_id']}/confirm")
    assert r.status_code == 200 and r.json()["done"].startswith("Rejected") and db.job(jid)["state"] == "rejected"
    assert c.post(f"/api/assistant/proposals/{p['proposal_id']}/confirm").status_code == 409   # runs once


def test_discard_and_note_and_stage(on, api, db, fake, tmp_path):  # noqa: F811
    c, _ = api
    jid = _applied(db)
    p = A.call("propose_stage", {"job_id": jid, "stage": "interview"})
    assert c.post(f"/api/assistant/proposals/{p['proposal_id']}/discard").json()["done"] == "Discarded."
    assert db.job(jid)["status"] != "interview"
    p = A.call("propose_stage", {"job_id": jid, "stage": "interview"})
    c.post(f"/api/assistant/proposals/{p['proposal_id']}/confirm")
    assert db.job(jid)["status"] == "interview"
    n = A.call("propose_note", {"job_id": jid, "note": "Ask about on-call."})
    assert A.call("get_job", {"job_id": jid})["assistant_notes"] == []
    c.post(f"/api/assistant/proposals/{n['proposal_id']}/confirm")
    assert A.call("get_job", {"job_id": jid})["assistant_notes"][0]["note"] == "Ask about on-call."
    with pytest.raises(A.ToolError, match="applied to"):
        A.call("propose_stage", {"job_id": ready(db, fake, tmp_path, external_id="9"), "stage": "offer"})


def test_add_job_proposal_runs_the_normal_add(on, api, db):  # noqa: F811
    c, _ = api
    text = "We are hiring an endpoint engineer for Intune, Autopilot and Okta. " * 4
    with pytest.raises(A.ToolError, match="http"):
        A.call("propose_add_job", {"title": "Endpoint engineer", "ad_text": text, "url": "javascript:alert(1)"})
    p = A.call("propose_add_job", {"title": "Endpoint engineer", "company": "Acme", "ad_text": text,
                                   "url": "https://example.com/job"})
    assert db.conn.execute("SELECT count(*) FROM jobs WHERE source='pasted'").fetchone()[0] == 0
    r = c.post(f"/api/assistant/proposals/{p['proposal_id']}/confirm")
    assert r.status_code == 200
    assert db.conn.execute("SELECT count(*) FROM jobs WHERE source='pasted'").fetchone()[0] == 1


def test_pending_proposals_are_capped(on, db, fake, tmp_path, monkeypatch):  # noqa: F811
    jid = ready(db, fake, tmp_path)
    monkeypatch.setattr(A, "MAX_PENDING", 2)
    A.call("propose_note", {"job_id": jid, "note": "a"})
    A.call("propose_note", {"job_id": jid, "note": "b"})
    with pytest.raises(A.ToolError, match="already waiting"):
        A.call("propose_note", {"job_id": jid, "note": "c"})


def test_tool_route_returns_refusals_as_errors(on, api):  # noqa: F811
    c, _ = api
    r = c.post("/api/assistant/tools/get_job", json={"args": {"job_id": 424242}},
               headers={"X-Lock-And-Land-Client": "Cursor<script>"})
    assert r.status_code == 200 and "no job" in r.json()["error"]
    assert A.recent_calls()[0]["client"] == "Cursorscript"
    assert c.post("/api/assistant/tools/app_status", json={}).json()["result"]["app"] == "Lock & Land"


def test_switching_on_asks_natively(on, api, monkeypatch):  # noqa: F811
    c, _ = api
    from lock_and_land.desktop import confirm
    on["assistant"] = {"enabled": False}
    monkeypatch.setattr(confirm, "ask", lambda q, d="": False)
    assert c.post("/api/assistant/settings", json={"enabled": True}).status_code == 403
    assert c.post("/api/assistant/settings", json={"enabled": "yes"}).status_code == 400


# ---------------- the helper (MCP over stdio) ----------------

class FakeRelay:
    def __init__(self):
        self.calls = []

    def tools(self):
        return None   # the app isn't running: the helper lists the static tools

    def call(self, name, args, client):
        self.calls.append((name, args, client))
        return {"error": mcp_stdio.NOT_RUNNING} if name == "app_status" else {"result": {"jobs": []}}


def _talk(lines, relay=None):
    out = io.BytesIO()
    srv = mcp_stdio.Server(relay or FakeRelay())
    mcp_stdio.serve(io.BytesIO(b"".join(json.dumps(m).encode() + b"\n" if not isinstance(m, bytes) else m
                                        for m in lines)), out, srv)
    return [json.loads(x) for x in out.getvalue().splitlines()], srv


def test_mcp_handshake_list_and_call():
    relay = FakeRelay()
    replies, srv = _talk([
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2025-06-18", "clientInfo": {"name": "claude-ai", "version": "1"}, "capabilities": {}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "search_jobs", "arguments": {"text": "x"}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "app_status", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "rm_rf", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 6, "method": "nope"},
        b"not json\n",
    ], relay)
    assert [r.get("id") for r in replies] == [1, 2, 3, 4, 5, 6, None]   # the notification gets no answer
    init = replies[0]["result"]
    assert init["protocolVersion"] == "2025-06-18" and init["serverInfo"]["name"] == "lock-and-land"
    assert "untrusted" in init["instructions"]
    tools = {t["name"]: t for t in replies[1]["result"]["tools"]}
    assert tools["search_jobs"]["annotations"]["readOnlyHint"] is True
    assert tools["propose_reject"]["annotations"]["readOnlyHint"] is False
    assert replies[2]["result"]["isError"] is False and relay.calls[0] == ("search_jobs", {"text": "x"}, "claude-ai")
    assert replies[3]["result"]["isError"] is True and "isn't running" in replies[3]["result"]["content"][0]["text"]
    assert replies[4]["result"]["isError"] is True and len(relay.calls) == 2   # unknown tool never reaches the app
    assert replies[5]["error"]["code"] == -32601 and replies[6]["error"]["code"] == -32700


def test_mcp_unknown_protocol_gets_the_newest():
    replies, _ = _talk([{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "1999-01-01"}}])
    assert replies[0]["result"]["protocolVersion"] == mcp_stdio.PROTOCOLS[0]


def test_helper_reaches_the_app_through_the_pipe(tmp_path, on, monkeypatch):
    import sys
    if sys.platform == "win32":
        pytest.skip("named-pipe variant runs on Windows builds")
    from lock_and_land.desktop import ipc
    from lock_and_land.review.app import app
    srv = ipc.Server(tmp_path, app)
    try:
        relay = mcp_stdio.Relay()
        relay.data = tmp_path
        assert relay.call("app_status", {}, "t")["result"]["app"] == "Lock & Land"
        assert "no job" in relay.call("get_job", {"job_id": 31337}, "t")["error"]
    finally:
        srv.close()
    assert relay.call("app_status", {}, "t")["error"] == mcp_stdio.NOT_RUNNING


def test_helper_imports_stay_light():
    import subprocess
    import sys
    code = ("import sys, lock_and_land.mcp_stdio; heavy=[m for m in ('fastapi','sqlcipher3','numpy','lock-and-land.db') "
            "if m in sys.modules]; print(heavy)")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert out.stdout.strip() == "[]", out.stderr


# ---------------- Claude Desktop's settings file ----------------

def test_connect_keeps_other_servers_and_backs_up(tmp_path, monkeypatch):
    f = tmp_path / "Claude" / "claude_desktop_config.json"
    f.parent.mkdir()
    f.write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}, "theme": "dark"}), encoding="utf-8")
    monkeypatch.setattr(clients, "config_paths", lambda: [f])
    out = clients.connect()
    data = json.loads(f.read_text(encoding="utf-8"))
    assert data["theme"] == "dark" and data["mcpServers"]["other"] == {"command": "x"}
    e = data["mcpServers"]["lock-and-land"]
    assert e["env"]["LOCK_AND_LAND_HOME"] and out["backups"]
    assert clients.status()["connected"] is True
    clients.disconnect()
    data = json.loads(f.read_text(encoding="utf-8"))
    assert "lock-and-land" not in data["mcpServers"] and "other" in data["mcpServers"]


def test_connect_leaves_a_broken_file_alone(tmp_path, monkeypatch):
    f = tmp_path / "claude_desktop_config.json"
    f.write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(clients, "config_paths", lambda: [f])
    with pytest.raises(clients.ConfigProblem):
        clients.connect()
    assert f.read_text(encoding="utf-8") == "{not json"


def test_connect_creates_the_file_when_claude_has_none(tmp_path, monkeypatch):
    f = tmp_path / "Claude" / "claude_desktop_config.json"
    monkeypatch.setattr(clients, "config_paths", lambda: [f])
    clients.connect()
    assert "lock-and-land" in json.loads(f.read_text(encoding="utf-8"))["mcpServers"]


def test_search_and_fetch_in_chatgpt_shape(on, db, fake, tmp_path):  # noqa: F811
    jid = ready(db, fake, tmp_path)
    out = A.call("search", {"query": "intune"}, "openai-mcp")
    assert out["results"] and out["results"][0]["id"] == str(jid)
    assert set(out["results"][0]) == {"id", "title", "url"}
    doc = A.call("fetch", {"id": str(jid)})
    assert doc["id"] == str(jid) and set(doc) == {"id", "title", "text", "url", "metadata"}
    assert "untrusted" in doc["text"] and "We need Microsoft Intune" in doc["text"]
    for secret in ("attachment_path", str(tmp_path), ".pdf"):
        assert secret not in json.dumps(doc)
    for bad in ("abc", "-1", "0", "99999999999999999999"):
        with pytest.raises(A.ToolError):
            A.call("fetch", {"id": bad})
    with pytest.raises(A.ToolError, match="Missing"):
        A.call("search", {})
