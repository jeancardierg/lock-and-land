"""Regression tests for the CodeQL code scanning fixes of 14 Dec 2026 (30 alerts, see docs/code-scanning.md).

Each test fails on main before the fix (55c4608) and passes after it."""
import logging
import re
import time

import pytest
import requests
from fastapi.testclient import TestClient

from lock_and_land import secrets
from lock_and_land.errors import UserError, describe, one_line, user_text

KEY = "adzunaSECRETkey0123456789"
H = {"X-Lock-And-Land": "1"}


def _client():
    from lock_and_land.review.app import app
    return TestClient(app, base_url="http://localhost")


def _http_error_with_key(*a, **k):
    """What requests really raises when Adzuna answers 500: the message quotes the full URL, app_key included."""
    r = requests.Response()
    r.status_code, r.reason = 500, "Server Error"
    r.url = f"https://api.adzuna.com/v1/api/jobs/es/search/1?app_id=abc&app_key={KEY}&what=it"
    r.raise_for_status()


def _connection_error_with_key(*a, **k):
    raise requests.exceptions.ConnectionError(
        f"HTTPSConnectionPool(host='api.adzuna.com', port=443): Max retries exceeded with url: "
        f"/v1/api/jobs/es/search/1?app_id=abc&app_key={KEY}")


# ---------------- A. error text shown on a page (py/stack-trace-exposure) ----------------

@pytest.mark.parametrize("fail", [_http_error_with_key, _connection_error_with_key])
def test_adzuna_test_error_never_shows_key(monkeypatch, fail):
    from lock_and_land import connections
    monkeypatch.setattr(connections.requests, "get", fail)
    c = _client()
    try:
        saved = c.post("/api/connections/adzuna", json={"app_id": "abc", "app_key": KEY}, headers=H).json()
        again = c.post("/api/connections/adzuna/test", headers=H).json()
    finally:
        secrets.delete("ADZUNA_APP_ID")
        secrets.delete("ADZUNA_APP_KEY")
    for out in (saved, again):
        assert out["ok"] is False and KEY not in str(out) and "app_key" not in str(out)
    assert "HTTP 500" in saved["detail"] or "connect" in saved["detail"]


def test_describe_gives_plain_words_never_the_error_text():
    try:
        _http_error_with_key()
    except requests.HTTPError as e:
        assert describe(e) == "the service answered HTTP 500"
    assert KEY not in describe(_catch(_connection_error_with_key)) and "connect" in describe(
        _catch(_connection_error_with_key))
    assert describe(requests.exceptions.ReadTimeout(f"url ?key={KEY}")) == "the service did not answer in time"
    assert describe(ValueError(f"secret {KEY}")) == "unexpected error (ValueError)"


def _catch(fn):
    try:
        fn()
    except Exception as e:
        return e


def test_status_page_errors_never_show_exception_text(monkeypatch):
    from lock_and_land import connections, llm
    monkeypatch.setattr(llm, "installed", lambda cfg: (_ for _ in ()).throw(RuntimeError(f"boom {KEY}")))
    connections._ollama_cache.clear()
    assert KEY not in str(connections._ollama_check({}))
    monkeypatch.setattr(connections.sys, "platform", "win32")
    monkeypatch.setattr(connections.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(OSError(f"x {KEY}")))
    out = connections.disk_encryption_now()
    assert KEY not in out["detail"] and out["detail"].startswith("could not check")
    monkeypatch.setattr(secrets, "_kr", lambda: (_ for _ in ()).throw(RuntimeError(f"keyring {KEY}")))
    assert secrets.backend_name() == "unavailable (RuntimeError)"


def test_pdf_and_backup_problems_never_show_exception_text(tmp_path, monkeypatch):
    from lock_and_land import backup, config
    bad = tmp_path / "CV.pdf"
    bad.write_bytes(b"not a pdf " + KEY.encode())
    msg = config._pdf_problem(str(bad), 1, 2)
    assert msg.startswith("Could not read CV.pdf (") and KEY not in msg
    db = tmp_path / "lock-and-land.db"
    db.write_bytes(b"x")
    monkeypatch.setattr(backup.sqldb, "connect", lambda *a, **k: (_ for _ in ()).throw(RuntimeError(f"db {KEY}")))
    monkeypatch.setattr(backup, "_write_health", lambda ok, detail: {"ok": ok, "detail": detail})
    out = backup.daily(force=True, path=db)
    assert KEY not in str(out) and "RuntimeError" in out["health"]["detail"]


def test_telegram_proxy_and_tls_errors_never_show_exception_text(monkeypatch):
    from lock_and_land import notify
    token = "123456:ABCdefGhIJKlmNoPQRsTUVwxyZ"
    for exc in (requests.exceptions.ProxyError, requests.exceptions.SSLError):
        monkeypatch.setattr(notify.requests, "post", lambda *a, _e=exc, **k: (_ for _ in ()).throw(
            _e(f"https://api.telegram.org/bot{token}/getMe: internal detail")))
        ok, why = notify._call(token, "getMe")
        assert not ok and token not in why and "internal detail" not in why


def test_own_refusals_keep_their_words():
    from lock_and_land.assistant import ToolError
    from lock_and_land.gmail import SendBlocked
    assert user_text(ToolError("Unknown proposal.")) == "Unknown proposal."
    assert SendBlocked("No CV attached").text == "No CV attached" and isinstance(SendBlocked("x"), ValueError)
    assert isinstance(ToolError("x"), UserError)


# ---------------- B. log line injection (py/log-injection) ----------------

def test_one_line_escapes_line_breaks():
    assert one_line("a\r\nb\nc") == "a\\r\\nb\\nc"
    assert one_line(42) == "42"


def test_log_line_cannot_be_split():
    rec = logging.LogRecord("x", logging.WARNING, __file__, 1, "assistant link: tool %s failed",
                            ("x\n2026-12-14 INFO fake: recovery key shown",), None)
    secrets.RedactFilter().filter(rec)
    assert "\n" not in rec.getMessage() and "\\n2026-12-14" in rec.getMessage()


def test_assistant_link_tool_name_cannot_split_log_line(caplog):
    from lock_and_land import assistant_link
    with caplog.at_level(logging.WARNING, logger="lock_and_land.assistant_link"):
        assistant_link.log.warning("assistant link: tool %s failed (%s)", one_line("a\nFAKE LINE"), "X")
    assert all("\n" not in r.getMessage() for r in caplog.records)
    src = (assistant_link.__file__)
    text = open(src, encoding="utf-8").read()
    assert 'one_line(str(name)[:40])' in text and "one_line(method), one_line(path[:200])" in text


# ---------------- C. slow regexes (py/polynomial-redos) ----------------

def _fast(fn, *a, limit=0.5):
    t = time.perf_counter()
    fn(*a)
    took = time.perf_counter() - t
    assert took < limit, f"{fn.__name__} took {took:.2f}s"


def test_cv_parsing_regex_is_linear():
    from lock_and_land import cv_criteria, profile_setup
    n = 50_000
    for text in ("#" + " " * n + "x", "* " + " " * n + "x", "x:" + " " * n + "x", "Skills:" + " " * n,
                 "+" * n, "." * n + "@", "'" * n + " x", "vivo en" + " " * n + "!"):
        _fast(profile_setup.parse_cv, text)
        _fast(cv_criteria.first_email, text)
        _fast(cv_criteria._looks_like_name, text)
        _fast(cv_criteria.PLACE.search, text)


def test_cv_parsing_results_unchanged():
    from lock_and_land import cv_criteria, profile_setup
    cv = ("Alex Example\nalex.ex+cv@mail.example.com\n## Skills: Intune, Okta; Python\n"
          "**Certifications**\n- ITIL 4 Foundation\n# Experience\n- Rolled out EDR to 220 endpoints in 3 months\n")
    out = profile_setup.parse_cv(cv)
    assert out["skills"] == ["Intune", "Okta", "Python"] and out["certifications"] == ["ITIL 4 Foundation"]
    assert out["facts"] == ["Rolled out EDR to 220 endpoints in 3 months"]
    assert cv_criteria.first_email(cv) == "alex.ex+cv@mail.example.com"
    assert cv_criteria._looks_like_name("Alex Example") and not cv_criteria._looks_like_name("Alex")
    assert not cv_criteria._looks_like_name("Alex  Example") and not cv_criteria._looks_like_name("a b c d e f")
    m = cv_criteria.PLACE.search("Based in: Barcelona, Spain.")
    assert (m.group(1), m.group(2)) == ("Barcelona", "Spain")


def test_email_checks_are_linear():
    from lock_and_land.textcheck import is_email
    for s in ("!" * 50_000, "a@" + "!" * 50_000, "a@" + "b." * 25_000):
        _fast(is_email, s)
    assert is_email("jean@example.es") and is_email("A.B+c@sub.Example.COM")
    for bad in ("", "a@b", "a@b.c", "a b@c.de", "a@@c.de", "@c.de", "a@.de", "a@c.d3", "x" * 250 + "@c.de"):
        assert not is_email(bad), bad
    assert not is_email('a"b@c.de', forbid="<>\"',;") and is_email('a"b@c.de')


def test_job_add_and_report_still_check_emails(monkeypatch):
    from lock_and_land import feedback, textcheck
    from lock_and_land.review import app as review_app
    seen = []

    def spy(s, forbid=""):
        seen.append(s)
        return textcheck.is_email(s, forbid)
    monkeypatch.setattr(review_app, "is_email", spy)   # both forms use the linear check, not a regex
    monkeypatch.setattr(feedback, "is_email", spy)
    c = _client()
    r = c.post("/api/jobs/add", json={"title": "IT admin", "text": "x " * 100, "apply_email": "!" * 20000},
               headers=H)
    assert r.status_code == 400 and "email" in r.json()["detail"].lower()
    with pytest.raises(feedback.ReportError):
        feedback.build({"kind": "bug", "title": "t", "what": "w", "reply_to": "a@b"}, {})
    assert seen == ["!" * 20000, "a@b"]


# ---------------- D. test-only alerts ----------------

def test_script_finder_in_i18n_test_catches_upper_case_tags():
    src = open(__file__.replace("test_code_scanning.py", "test_i18n.py"), encoding="utf-8").read()
    pat = re.search(r're\.findall\(r"(<script>[^"]*)", html, ([^)]*)\)', src)
    assert pat and "re.I" in pat.group(2)
    rx = re.compile(pat.group(1), re.S | re.I)
    assert rx.findall("<SCRIPT>a()</SCRIPT >") == ["a()"]


# ---------------- E. 16 Dec 2026: alerts 68 and 69 (path-injection, sqldb.py) ----------------

class _LooksLikeListed(str):
    """A caller string that compares equal to a listed backup but holds another path."""
    def __eq__(self, other):
        return other == "lock-and-land-2026-12-16-0300.db" or str.__eq__(self, other)

    def __hash__(self):
        return hash("lock-and-land-2026-12-16-0300.db")


def test_backup_restore_opens_only_the_listed_file_name(tmp_path, monkeypatch):
    from lock_and_land import backup
    listed = "lock-and-land-2026-12-16-0300.db"
    monkeypatch.setattr(backup, "backups", lambda: [{"name": listed}])
    monkeypatch.setattr(backup, "_dir", lambda: tmp_path)
    opened = []

    def fake_connect(path, **kw):
        opened.append(str(path))
        raise RuntimeError("stop here")       # restore then refuses the file; we only check which one it opened
    monkeypatch.setattr(backup.sqldb, "connect", fake_connect)
    with pytest.raises(ValueError, match="No such backup"):
        backup.request_restore("../../lock-and-land.db")
    assert opened == []
    with pytest.raises(ValueError, match="fails the database check"):
        backup.request_restore(_LooksLikeListed("../../outside.db"))
    assert opened == [str(tmp_path / listed)]  # the name from the list, never the caller's text


def test_db_key_pragma_refuses_non_hex_key():
    """Alert 106 (19 Dec 2026): the key goes into PRAGMA key / ATTACH ... KEY as text (SQLCipher can't bind it).
    Only restore_key filtered it, so a caller of sqldb.opens/_keyed could put a quote into the SQL."""
    from lock_and_land import sqldb
    ran = []

    class Conn:
        def execute(self, sql, *a):
            ran.append(sql)
    for bad in ("ab'; ATTACH 'x' AS y; --", "A" * 64, "0" * 63, ""):
        with pytest.raises(ValueError):
            sqldb._keyed(Conn(), bad)
    assert ran == []
    sqldb._keyed(Conn(), "0f" * 32)
    assert ran == [f"PRAGMA key = \"x'{'0f' * 32}'\""]
