"""Regression tests for every already-known bug and open finding (ids K-n).

Two kinds of tests live here:

* Guards for bugs that are already fixed (plain tests that must keep passing). Most fixed bugs already have a guard
  elsewhere in tests/ (cited in the comments below); this file only adds the ones that were missing.
* Reproductions of known, still-open problems, marked ``xfail(strict=True, reason="K-n: ...")``. They fail today for
  the reason given; when someone fixes the problem the test starts passing, strict xfail turns that into a failure,
  and the mark must be removed so the test becomes a guard.

Already covered elsewhere (fixed bugs, not repeated here):
  PR #45 tray-click deadlock (no on_top from a worker on Windows) .. tests/test_window_front.py::test_windows_never_sets_on_top,
                                                                     ::test_watch_source_has_no_on_top_on_windows
  PR #45 evaluate_js timeout ...................................... tests/test_window_front.py::test_js_times_out_instead_of_hanging,
                                                                     ::test_watcher_keeps_working_after_a_hung_script
  PR #45 IPC accept loop survives dropped clients ................. tests/test_ipc_resilience.py::test_accept_survives_clients_that_leave_during_the_handshake
  PR #45 BrokenPipe traceback ..................................... tests/test_ipc_resilience.py::test_client_leaving_before_the_answer_is_not_an_error
  PR #45 ipc.call reply timeout ................................... tests/test_ipc_resilience.py::test_call_gives_up_when_no_answer_comes
  PR #45 report outbox sent once with concurrent retries .......... tests/test_feedback.py::test_parallel_outbox_retries_send_each_report_once
  PR #45 75 s send cap ............................................ tests/test_feedback.py::test_a_send_that_never_finishes_is_cut_off
  PR #45 report page mailbox wait cap ............................. tests/test_feedback.py::test_report_page_does_not_wait_for_a_slow_mailbox_check
  0.6.0 installer missing review/report.html (PR #43) ............. tests/test_packaging.py::test_every_page_is_bundled
  "database is locked" after IntegrityError (PR #11) .............. tests/test_db_locks.py
  Mac focus loss during model download (PR #34) ................... tests/test_refresh_keeps_typing.py (static) + K-G3 here (real browser)
"""
from __future__ import annotations

import ctypes
import inspect
import json
import os
import re
import shutil
import subprocess
import sys
import textwrap
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "jobhunter"


def _xfail(reason: str):
    return pytest.mark.xfail(strict=True, reason=reason)


@pytest.fixture
def quit_reset():
    """Quitting sets process-wide flags and hooks: put them back for the rest of the suite."""
    from jobhunter import connections as C
    from jobhunter import shutdown
    shutdown.STOP.clear()
    shutdown._running.clear()
    yield
    shutdown.STOP.clear()
    shutdown._running.clear()
    C.QUIT_HOOK = C.QUIT_STATUS = C.QUIT_NOW_HOOK = None


class _QuitWin:
    def __init__(self, close_raises=False):
        self.opened, self.closed, self._raise = [], False, close_raises

    def open(self, path):
        self.opened.append(path)

    def close(self):
        if self._raise:
            raise RuntimeError("the window process would not stop")
        self.closed = True


def _quiet_tray(monkeypatch, win=None):
    from jobhunter import hardware
    from jobhunter.desktop.app import Tray
    tr = Tray()
    tr.GRACE, tr.SHOW_AFTER = 0.3, 0.2
    tr.win = win or _QuitWin()
    exits = []
    tr._exit = lambda code: exits.append(code)
    monkeypatch.setattr(hardware, "release_models", lambda host, timeout=5: 0)
    monkeypatch.setattr(hardware, "stop_ollama", lambda: True)
    return tr, exits


# =====================================================================================================================
# Guards for fixed bugs that had no test yet
# =====================================================================================================================

def test_K_G1_window_process_ends_when_its_window_closes(tmp_path, monkeypatch):
    """PR #45 "lingering window process": after webview.start returns the window process must os._exit, or a
    pywebview thread keeps it alive with no window and the tray's Open does nothing."""
    import types

    from jobhunter.desktop import window

    class Ev:
        def __init__(self):
            self.handlers = []

        def __iadd__(self, f):
            self.handlers.append(f)
            return self

        def wait(self, t=None):
            return True

    class W:
        events = types.SimpleNamespace(closing=Ev(), loaded=Ev())

    fake = types.ModuleType("webview")
    fake.settings = {}
    fake.create_window = lambda *a, **k: W()
    fake.start = lambda func=None, **kw: None  # the window was closed straight away
    monkeypatch.setitem(sys.modules, "webview", fake)
    monkeypatch.setattr(window.logging, "basicConfig", lambda **k: None)
    monkeypatch.setattr(window.logging, "shutdown", lambda: None)
    monkeypatch.setattr(window, "_watch", lambda *a: None)

    class Exited(BaseException):
        pass

    codes = []
    monkeypatch.setattr(window.os, "_exit", lambda c: codes.append(c) or (_ for _ in ()).throw(Exited()))
    with pytest.raises(Exited):
        window.run("/", str(tmp_path / "window.cmd"))
    assert codes == [0]


def test_K_G2_ci_runs_the_window_selftest_on_windows():
    """PR #45 "CI window selftest": the Windows build job opens the real window and fails on a hang."""
    import yaml
    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "build.yml").read_text(encoding="utf-8"))
    steps = wf["jobs"]["windows"]["steps"]
    runs = "\n".join(str(s.get("run", "")) for s in steps)
    assert "--window-selftest" in runs
    st = next(s for s in steps if "--window-selftest" in str(s.get("run", "")))
    assert st.get("timeout-minutes"), "the self-test step needs a timeout so a frozen window fails the build"


def _node_playwright() -> bool:
    node = shutil.which("node")
    if not node:
        return False
    try:
        return subprocess.run([node, "-e", "require('playwright')"], capture_output=True, timeout=20).returncode == 0
    except Exception:
        return False


@pytest.mark.skipif(not _node_playwright(), reason="needs node + playwright (Chromium) to run the page's own script")
def test_K_G3_background_refresh_keeps_focus_and_typed_text(tmp_path):
    """PR #34 (Mac focus loss while a model downloads): Configuration's background poll patches the page with its
    own morph(); the box being typed in keeps focus, caret and text, and an opened fold stays open."""
    page = (PKG / "review" / "connections.html").read_text(encoding="utf-8")
    start = page.index("function morph(el,html)")
    end = page.index("function toast(", start)
    morph_js = page[start:end]
    script = tmp_path / "morph.js"
    script.write_text(textwrap.dedent("""
        const { chromium } = require('playwright');
        (async () => {
          const b = await chromium.launch();
          const p = await b.newPage();
          await p.setContent('<div id="main"></div>');
          const out = await p.evaluate((src) => {
            eval(src + ';window.morph=morph');
            const main = document.getElementById('main');
            const h = (pct) => `<section id="ai"><p>Downloading ${pct}%</p><details id="adv"><summary>More</summary>
              <input id="k" type="text" value=""></details></section>`;
            main.innerHTML = h(10);
            document.getElementById('adv').open = true;
            const k = document.getElementById('k'); k.focus(); k.value = 'typed'; k.setSelectionRange(2, 2);
            window.morph(main, h(55));
            const k2 = document.getElementById('k');
            return {same: k2 === k, focus: document.activeElement === k2, value: k2.value, caret: k2.selectionStart,
                    open: document.getElementById('adv').open, text: main.querySelector('p').textContent};
          }, process.argv[2]);
          console.log(JSON.stringify(out));
          await b.close();
        })().catch(e => { console.error(e); process.exit(1); });
    """), encoding="utf-8")
    r = subprocess.run([shutil.which("node"), str(script), morph_js], capture_output=True, text=True, timeout=90)
    if r.returncode != 0 and "Executable doesn't exist" in r.stderr:
        pytest.skip("Chromium for playwright is not installed")
    assert r.returncode == 0, r.stderr[-2000:]
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out == {"same": True, "focus": True, "value": "typed", "caret": 2, "open": True, "text": "Downloading 55%"}


def test_K_18_version_is_the_same_in_every_file():
    """Status audit: the version is hand-written in several files. They must at least agree (a mismatch ships an
    installer whose name, Add/Remove Programs entry or update check says another version)."""
    from jobhunter import __version__
    found = {"jobhunter/__init__.py": __version__}
    pats = {
        "packaging/jobhunter.spec": r'APP_VERSION\s*=\s*"([^"]+)"',
        "packaging/jobhunter.iss": r'#define\s+AppVersion\s+"([^"]+)"',
        "packaging/build_windows.ps1": r'\$Version\s*=\s*"([^"]+)"',
        "packaging/build_mac.sh": r'VERSION="\$\{1:-([^}]+)\}"',
        "CHANGES.md": r"^# v(\d+\.\d+\.\d+(?:-[\w.]+)?)",
    }
    for rel, rx in pats.items():
        m = re.search(rx, (ROOT / rel).read_text(encoding="utf-8"), re.M)
        assert m, f"{rel}: version line not found (update this test if it moved)"
        found[rel] = m.group(1)
    assert len(set(found.values())) == 1, found


# =====================================================================================================================
# PR #46 (not merged): the self-test's map check must run on the review page "/"
# =====================================================================================================================

@_xfail("K-22: PR #46 not on main: selftest runs toggleMap() on whatever page was checked last (/report)")
def test_K_22_selftest_opens_the_review_page_before_the_map_check():
    from jobhunter.desktop import window
    src = inspect.getsource(window.selftest)
    i = src.index('js("toggleMap()")')
    before = src[max(0, i - 400):i]
    assert re.search(r"""_navigate\(\s*["']/["']\s*\)""", before), "toggleMap() must run after going back to /"


# =====================================================================================================================
# Open findings #1 - #15
# =====================================================================================================================

# ---- K-1 (P0) job titles, companies and URLs land in the log that "Report a problem" sends ----

@_xfail("K-1: notify.toast logs the alert body (job title, company) on Linux and when a toast fails")
def test_K_1a_notification_text_is_not_logged(caplog, monkeypatch):
    from jobhunter import notify
    monkeypatch.setattr(notify.sys, "platform", "linux")
    caplog.set_level("DEBUG")
    notify.toast("Lock & Land: 1 strong match", "91 · Senior Endpoint Engineer, Contoso Robotics")
    assert "Contoso Robotics" not in caplog.text and "Senior Endpoint Engineer" not in caplog.text


@_xfail("K-1: enrich logs the full job URL when a fetch fails (enrich.py resolve/enrich)")
def test_K_1b_job_urls_are_not_logged(caplog, monkeypatch):
    from jobhunter import enrich
    url = "https://boards.greenhouse.io/contoso-robotics/jobs/4455667"
    monkeypatch.setattr(enrich, "_get", lambda *a, **k: (_ for _ in ()).throw(ConnectionError("offline")))
    caplog.set_level("DEBUG")
    enrich.enrich({"url": url, "description": ""})
    enrich.resolve("https://www.adzuna.de/land/ad/123456?se=contoso-robotics")
    assert "contoso-robotics" not in caplog.text


# ---- K-2 (P0) restart / restore / data-folder move race the old instance that is still shutting down ----

def _old_instance(n_alive: int):
    """ipc.running() as seen by a --restart: the old instance answers n_alive more times, then it is gone."""
    st = {"left": n_alive}

    def running(_data):
        if st["left"] > 0:
            st["left"] -= 1
            return True
        return False
    return st, running


@_xfail("K-2: --restart swaps in a staged backup before waiting for the old instance to stop")
def test_K_2a_restore_waits_for_the_old_instance(monkeypatch):
    from jobhunter import backup, updater_install
    from jobhunter.desktop import app, ipc
    st, running = _old_instance(3)
    seen = []
    monkeypatch.setattr(ipc, "running", running)
    monkeypatch.setattr(app.time, "sleep", lambda s: None)
    monkeypatch.setattr(app.Tray, "_logging", lambda self: None)
    monkeypatch.setattr(backup, "run_pending_restore", lambda: seen.append(st["left"] > 0))
    monkeypatch.setattr(updater_install, "startup", lambda cfg: "exit")  # stop right after the start checks
    monkeypatch.setenv("JOBHUNTER_DESKTOP", "0")  # run() sets it to 1: monkeypatch puts it back
    assert app.Tray(restarting=True).run() == 0
    assert seen == [False], "the backup was swapped in while the old instance still had the database open"


@_xfail("K-2: --restart runs a pending data-folder move 1.5 s in, while the old instance may still write")
def test_K_2b_data_folder_move_waits_for_the_old_instance(monkeypatch):
    from jobhunter.desktop import app, ipc, move
    st, running = _old_instance(3)
    seen = []
    monkeypatch.setattr(ipc, "running", running)
    monkeypatch.setattr(app.time, "sleep", lambda s: None)
    monkeypatch.setattr(move, "run_pending", lambda: seen.append(st["left"] > 0))

    class T:
        def __init__(self, **k):
            pass

        def run(self):
            return 0
    monkeypatch.setattr(app, "Tray", T)
    monkeypatch.delenv("JOBHUNTER_HOME")  # a real start: HOME comes from home.txt, so a move can be pending
    app.main(["--restart"])
    assert seen == [False], "the data folder was copied while the old instance was still running"


@_xfail("K-2: restore.pending is deleted before the swap; a locked file (Windows) drops the restore for good")
def test_K_2c_a_failed_restore_stays_pending(tmp_path, monkeypatch):
    from jobhunter import backup
    monkeypatch.setattr(backup, "DATA", tmp_path)
    monkeypatch.setattr(backup, "_health_file", lambda: tmp_path / "db_health.json")
    (tmp_path / "backups").mkdir()
    (tmp_path / "backups" / "jobhunter-20261201-0900.db").write_bytes(b"backup")
    (tmp_path / "jobhunter.db").write_bytes(b"current")
    (tmp_path / "restore.pending").write_text("jobhunter-20261201-0900.db", encoding="utf-8")
    real = os.replace

    def locked(a, b):
        if Path(a).name == "jobhunter.db":
            raise PermissionError(32, "The process cannot access the file because it is being used")
        return real(a, b)
    monkeypatch.setattr(backup.os, "replace", locked)
    try:
        backup.run_pending_restore()
    except OSError:
        pass  # Tray.run logs it and carries on
    assert (tmp_path / "restore.pending").exists(), "the restore the user asked for is silently forgotten"


# ---- K-3 (P1) no single-instance guard ----

@pytest.mark.skipif(sys.platform == "win32", reason="uses the Unix socket family")
@_xfail("K-3: a second Server on the same data folder steals the socket and rewrites ipc.key")
def test_K_3_second_instance_does_not_hijack_the_first(tmp_path):
    from jobhunter.desktop import ipc

    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"first"})

    first = ipc.Server(tmp_path, app)
    try:
        assert ipc.running(tmp_path)
        try:
            second = ipc.Server(tmp_path, app)  # a double start that got past the ipc.running() check
        except Exception:
            second = None  # refusing is the right answer
        if second:
            second.close()  # the second start quits (or crashes)
        assert ipc.running(tmp_path), "the first, still running instance can no longer be reached"
    finally:
        first.close()


# ---- K-4 (P1) redaction gaps ----

@pytest.mark.parametrize("secret,text", [
    ("hunter2xyz", '{"password": "hunter2xyz"}'),
    ("GOCSPX-abcdEFGH", '{"client_secret": "GOCSPX-abcdEFGH"}'),
    ("efgh ijkl mnop", "app password: abcd efgh ijkl mnop"),
    ("1//0abcDEFgh", "refresh_token=1//0abcDEFgh"),
    ("dXNlcjpwYXNzd29yZA==", "Authorization: Basic dXNlcjpwYXNzd29yZA=="),
    ("AAH-dqTcvCHvGWJxfSeofSAsKPALDsawq", "bot 123456789:AAH-dqTcvCHvGWJxfSeofSAsKPALDsawq"),
], ids=["json-password", "json-client-secret", "app-password-spaces", "refresh-token", "basic-auth", "telegram"])
@_xfail("K-4: feedback.scrub misses this kind of secret")
def test_K_4a_scrub_removes_secrets(secret, text):
    from jobhunter import feedback
    assert secret not in feedback.scrub(text)


@_xfail("K-4: window.log has no RedactFilter, but Report a problem attaches it")
def test_K_4b_window_log_is_redacted(tmp_path, monkeypatch):
    import logging

    from jobhunter.desktop import window
    from jobhunter.secrets import RedactFilter
    handlers = []

    def basic(**k):
        handlers.extend(k.get("handlers") or [])
    monkeypatch.setattr(logging, "basicConfig", basic)
    monkeypatch.setitem(sys.modules, "webview", None)  # no window: run() returns early
    monkeypatch.setattr(window, "_no_window", lambda e: None)
    try:
        window.run("/", str(tmp_path / "window.cmd"))
    finally:
        for h in handlers:
            h.close()
    assert handlers and all(any(isinstance(f, RedactFilter) for f in h.filters) for h in handlers)


# ---- K-5 (P1) Ollama at "localhost" ----

@_xfail("K-5: default Ollama host is http://localhost:11434 (IPv6 ::1 tried first on Windows: slow/refused)")
def test_K_5_default_ollama_host_is_ipv4():
    from jobhunter import llm
    assert "localhost" not in llm.host({})
    assert "localhost" not in (ROOT / "config.example.yaml").read_text(encoding="utf-8").split("ollama:", 1)[1][:400]


# ---- K-6 (P1) Quit can hang for ever ----

@_xfail("K-6: Tray._shutdown has no try/finally: one failing step and the process never exits")
def test_K_6a_quit_exits_even_when_a_step_fails(monkeypatch, quit_reset):
    tr, exits = _quiet_tray(monkeypatch, _QuitWin(close_raises=True))
    try:
        tr.quit(ask_ollama=False, wait=True)
    except Exception:
        pass
    assert exits == [0], "a failing window close left the app running with no way to quit"


@_xfail("K-6: confirm.choose/ask on Windows (MessageBoxW) ignore timeout_s: an unanswered dialog blocks Quit")
def test_K_6b_windows_dialog_respects_its_timeout(monkeypatch):
    """Runs on Linux by playing user32.MessageBoxW: a dialog nobody answers."""
    from jobhunter.desktop import confirm
    release = threading.Event()

    class User32:
        @staticmethod
        def MessageBoxW(*a):
            release.wait(10)
            return 7  # IDNO

    monkeypatch.setattr(ctypes, "windll", type("W", (), {"user32": User32})(), raising=False)
    monkeypatch.setattr(confirm.sys, "platform", "win32")
    monkeypatch.setenv("JOBHUNTER_DESKTOP", "1")
    out = {}
    th = threading.Thread(target=lambda: out.update(v=confirm.choose("Close Ollama too?", timeout_s=1)), daemon=True)
    th.start()
    th.join(3)
    finished = not th.is_alive()
    release.set()
    th.join(5)
    assert finished and out.get("v") is False


# ---- K-7 (P1) gpu_tick piles up behind a long tick ----

@_xfail("K-7: every 2-minute gpu_tick queued during a long tick runs in full afterwards (no expiry/dedupe)")
def test_K_7_gpu_ticks_do_not_pile_up(monkeypatch):
    from jobhunter import llm, tasks
    runs = []
    monkeypatch.setattr(tasks, "paused", lambda: False)
    monkeypatch.setattr(llm, "reachable", lambda cfg: runs.append(1) or False)
    monkeypatch.setattr(tasks, "_autostart_ollama", lambda cfg: False)
    q = tasks.gpu
    q.flush()
    try:
        for _ in range(5):  # the scheduler fired 5 times while a 10-minute letter batch was running
            q.enqueue(tasks.gpu_tick.s())
        later = datetime.now() + timedelta(minutes=10)
        while (t := q.dequeue()) is not None:  # the single gpu worker gets free and drains the queue
            q.execute(t, timestamp=later)
    finally:
        q.flush()
    assert len(runs) <= 1, f"{len(runs)} full gpu ticks ran back to back"


# ---- K-8 (P1) /api/jobs re-sends everything every 30 s ----

@_xfail("K-8: /api/jobs has no ETag / If-None-Match, so the All jobs poll re-downloads every job every 30 s")
def test_K_8_unchanged_job_list_is_not_sent_again():
    from fastapi.testclient import TestClient

    from jobhunter.review.app import app
    c = TestClient(app, base_url="http://localhost")
    h = {"X-Jobhunter": "1"}
    r1 = c.get("/api/jobs", headers=h)
    assert r1.status_code == 200
    etag = r1.headers.get("etag")
    assert etag, "no validator on /api/jobs"
    r2 = c.get("/api/jobs", headers={**h, "If-None-Match": etag})
    assert r2.status_code == 304 and not r2.content


# ---- K-9 (P2) report preview hardware probes ----

@_xfail("K-9: on Windows the report preview can wait up to 50 s for powershell/nvidia-smi probes")
def test_K_9_report_preview_hardware_probes_are_bounded(monkeypatch):
    from jobhunter import feedback, hardware
    budget = []
    monkeypatch.setattr(hardware, "_cache", None)
    monkeypatch.setattr(hardware.sys, "platform", "win32")
    monkeypatch.setattr(hardware, "_ram_windows", lambda: (16.0, 8.0))
    monkeypatch.setattr(hardware.shutil, "which", lambda n: sys.executable)  # nvidia-smi installed
    monkeypatch.setattr(hardware, "_run", lambda cmd, timeout=15: budget.append(timeout) or "")  # each one hangs
    monkeypatch.setattr(hardware, "ollama_info", lambda host: {})
    feedback.device_info({})
    assert sum(budget) <= 10, f"worst case {sum(budget)} s of probes ({budget}) before the preview shows"


# ---- K-10 (P2) report page shows a blank message on a server error ----

@_xfail("K-10: a server error on Send gives plain 'Internal Server Error'; the page shows d.detail||statusText = ''")
def test_K_10_report_send_error_has_a_message(monkeypatch):
    from fastapi.testclient import TestClient

    from jobhunter import feedback
    from jobhunter.review.app import app
    c = TestClient(app, base_url="http://localhost", raise_server_exceptions=False)
    h = {"X-Jobhunter": "1"}
    form = {"kind": "question", "title": "K-10", "what": "x", "include_device": False, "include_logs": False}
    pv = c.post("/api/report/preview", json=form, headers=h)
    assert pv.status_code == 200
    monkeypatch.setattr(feedback, "send", lambda report, cfg=None: (_ for _ in ()).throw(KeyError("boom")))
    r = c.post("/api/report/send", json={"id": pv.json()["id"]}, headers=h)
    try:
        server_ok = r.status_code >= 400 and bool((r.json() or {}).get("detail"))
    except ValueError:
        server_ok = False
    page = (PKG / "review" / "report.html").read_text(encoding="utf-8")
    page_ok = "d.detail||r.statusText)" not in page  # the page falls back to something visible
    assert server_ok or page_ok


# ---- K-11 (P2) a corrupt or refused outbox report stays for ever ----

@pytest.mark.parametrize("content,err", [("{not json", None), (None, RuntimeError("Report refused: too large"))],
                         ids=["corrupt-file", "refused-by-script"])
@_xfail("K-11: retry_outbox leaves corrupt/refused reports in the outbox and retries them on every start")
def test_K_11_bad_outbox_reports_do_not_stay_for_ever(tmp_path, monkeypatch, content, err):
    from jobhunter import feedback
    box = tmp_path / "outbox"
    box.mkdir()
    monkeypatch.setattr(feedback, "_outbox", lambda: box)
    p = box / "ABC123.json"
    p.write_text(content if content is not None else json.dumps({"id": "ABC123"}), encoding="utf-8")
    calls = []

    def send_direct(report, endpoint, timeout=30):
        calls.append(report.get("id"))
        raise err
    monkeypatch.setattr(feedback, "send_direct", send_direct)
    for _ in range(3):  # three app starts
        feedback.retry_outbox({})
    assert not p.exists() and len(calls) <= 1


# ---- K-12 (P2) notify / update state saved without locks; backup during install ----

@_xfail("K-12: notify.send loads, extends and saves the queue with no lock: parallel alerts are lost")
def test_K_12a_parallel_alerts_are_all_queued(tmp_path, monkeypatch):
    from jobhunter import config, notify
    monkeypatch.setattr(config, "DATA", tmp_path)
    gate = threading.Barrier(2)
    real = notify._load

    def load(name, default):
        v = real(name, default)
        if name == notify.QUEUE:
            try:
                gate.wait(1)  # both alerts have read the queue before either writes it
            except threading.BrokenBarrierError:
                pass  # a lock made the other one wait: fine
        return v
    monkeypatch.setattr(notify, "_load", load)
    cfg = {"notify": {"events": {"waiting": {"desktop": "hourly", "telegram": "off"}}}}
    errors = []

    def alert(i):
        try:
            notify.send(cfg, f"t{i}", "b", event="waiting")
        except Exception as e:  # noqa: BLE001  (today: the shared .tmp file can vanish under the other writer)
            errors.append(e)
    ts = [threading.Thread(target=alert, args=(i,)) for i in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(10)
    assert not errors and len(real(notify.QUEUE, [])) == 2, errors


@_xfail("K-12: updater.check saves the state it read before the network call, undoing a Skip pressed meanwhile")
def test_K_12b_skip_during_an_update_check_is_kept(tmp_path, monkeypatch):
    from jobhunter import updater
    monkeypatch.setattr(updater, "_state_path", lambda: tmp_path / "updater_state.json")
    monkeypatch.setattr(updater, "enabled", lambda cfg: (True, ""))

    def fetch(url_m, url_s, st, session=None):
        th = threading.Thread(target=updater.skip, args=("9.9.9",))  # the user presses Skip this version
        th.start()
        th.join(2)
        return None  # 304: nothing new
    monkeypatch.setattr(updater, "_fetch_signed", fetch)
    updater.check({}, force=True)
    assert updater.load_state().get("skipped") == "9.9.9"


@_xfail("K-12: two backups at once (install-time + hourly) delete each other's .part file: the install fails")
def test_K_12c_concurrent_backups_both_succeed(tmp_path, monkeypatch):
    from jobhunter import backup, sqldb
    db = tmp_path / "jobhunter.db"
    c = sqldb.connect(db)
    c.execute("CREATE TABLE t (x)")
    c.execute("INSERT INTO t VALUES (1)")
    c.commit()
    c.close()
    monkeypatch.setattr(backup, "_dir", lambda: tmp_path / "backups")
    monkeypatch.setattr(backup, "_health_file", lambda: tmp_path / "db_health.json")
    real_copy = sqldb.copy
    other = {}

    def hourly():
        try:
            other["r"] = backup.daily(force=True, path=db)
        except Exception as e:  # noqa: BLE001
            other["e"] = e

    def copy(conn, dst):
        real_copy(conn, dst)
        if "t" not in other:  # the hourly backup task starts while the install's backup is being written
            other["t"] = threading.Thread(target=hourly)
            other["t"].start()
            other["t"].join(3)
    monkeypatch.setattr(sqldb, "copy", copy)
    err = None
    try:
        backup.daily(force=True, path=db)
    except Exception as e:  # noqa: BLE001
        err = e
    other["t"].join(10)
    assert err is None and "e" not in other, (err, other.get("e"))


# ---- K-13 (P2) quick restarts right after an update roll a healthy version back ----

@_xfail("K-13: three clean starts+quits inside HEALTHY_AFTER count as failed starts and trigger a rollback")
def test_K_13_clean_restarts_after_an_update_do_not_roll_back(tmp_path, monkeypatch, quit_reset):
    from jobhunter import updater, updater_install
    monkeypatch.setattr(updater_install, "_pending_path", lambda: tmp_path / "pending.json")
    monkeypatch.setattr(updater, "_state_path", lambda: tmp_path / "updater_state.json")
    rolled = []
    monkeypatch.setattr(updater_install, "rollback", lambda cfg, p: rolled.append(p) or True)
    cur = str(updater.parse(updater.current()))
    updater_install._save_pending({"status": "installing", "from": "0.0.1", "to": cur, "starts": 0,
                                   "at": time.time()})
    results = []
    for _ in range(3):  # the person restarts the app a few times (language, a setting) in the first minute
        results.append(updater_install.startup({}))
        tr, exits = _quiet_tray(monkeypatch)
        tr.quit(ask_ollama=False, wait=True)  # a normal, clean quit
        assert exits == [0]
        from jobhunter import shutdown
        shutdown.STOP.clear()
    assert rolled == [] and "exit" not in results


# ---- K-14 (P2) one Gmail client shared by every thread ----

@_xfail("K-14: gmail.service() hands the same httplib2-backed client to every thread (not thread-safe)")
def test_K_14_each_thread_gets_its_own_gmail_client(monkeypatch):
    import googleapiclient.discovery

    from jobhunter import gmail

    class Creds:
        valid = True
    monkeypatch.setattr(gmail, "_service", None)
    monkeypatch.setattr(gmail, "_load_creds", lambda: Creds())
    monkeypatch.setattr(googleapiclient.discovery, "build", lambda *a, **k: object())
    got = []
    ts = [threading.Thread(target=lambda: got.append(gmail.service())) for _ in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(5)
    assert len(got) == 2 and got[0] is not got[1]


# ---- K-15 (P2) window.cmd loses a request sent < 0.8 s after another ----

@_xfail("K-15: window.cmd holds one request: Dark mode then Report a problem within 0.8 s loses the theme switch")
def test_K_15_two_quick_tray_clicks_both_happen(tmp_path, monkeypatch):
    from jobhunter.desktop import window
    wm = window.WindowManager(tmp_path)

    class Proc:
        def poll(self):
            return None
    wm.proc = Proc()
    wm.set_theme("dark")  # tray: Dark mode
    wm.open("/report")    # tray: Report a problem, right after
    scripts, shown = [], []
    monkeypatch.setattr(window, "_js", lambda win, code, timeout=5.0: scripts.append(code))
    monkeypatch.setattr(window, "_to_front", lambda w: None)
    real_sleep = time.sleep
    monkeypatch.setattr(window.time, "sleep", lambda s: real_sleep(0.01))

    class B:
        def _navigate(self, path):
            shown.append(path)
    threading.Thread(target=window._watch, args=(object(), B(), wm.cmd), daemon=True).start()
    for _ in range(100):
        if shown:
            break
        real_sleep(0.01)
    real_sleep(0.1)
    assert shown == ["/report"]
    assert any("jhSetTheme" in s and "dark" in s for s in scripts), "the Dark mode click was lost"


# =====================================================================================================================
# Status audit P1s
# =====================================================================================================================

def _workflow() -> dict:
    import yaml
    return yaml.safe_load((ROOT / ".github" / "workflows" / "build.yml").read_text(encoding="utf-8"))


@_xfail("K-17: the windows/macos build jobs don't need the tests job: a red suite still builds and releases")
def test_K_17_builds_wait_for_the_tests():
    jobs = _workflow()["jobs"]
    for name in ("windows", "macos"):
        needs = jobs[name].get("needs") or []
        needs = [needs] if isinstance(needs, str) else needs
        assert "tests" in needs, f"build job {name!r} runs even when the tests fail"


_CLOCK_PLUGIN = '''
import datetime as _dt


class _Night(_dt.datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 11, 23, 23, 30, tzinfo=tz)


def pytest_runtest_setup(item):
    import jobhunter.notify as n  # after conftest.py fixed JOBHUNTER_HOME
    n.datetime = _Night
'''


@_xfail("K-16: test_notify_settings leaves quiet hours 23:00-07:00 on, so test_telegram fails between 23:00 and 07:00")
def test_K_16_telegram_test_passes_at_night(tmp_path):
    (tmp_path / "night_clock.py").write_text(_CLOCK_PLUGIN, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST_", "JOBHUNTER_HOME"))}
    env["PYTHONPATH"] = os.pathsep.join([str(tmp_path), env.get("PYTHONPATH", "")]).rstrip(os.pathsep)
    r = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-x", "-p", "night_clock", "-p", "no:cacheprovider",
         "tests/test_notify_settings.py::test_save_settings_api",
         "tests/test_telegram.py::test_connect_finds_chat_turns_on_and_says_hello"],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout[-1500:]


@_xfail("K-19: requirements.txt has only lower bounds (>=): a new upstream release can break or poison a build")
def test_K_19_dependencies_are_pinned():
    loose = []
    for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        spec = line.split("#", 1)[0].split(";", 1)[0].strip()
        if spec and "==" not in spec:
            loose.append(spec)
    assert not loose, loose


@_xfail("K-20 (security N1): the job that holds UPDATE_SIGNING_KEY pip-installs unpinned packages")
def test_K_20_signing_job_installs_only_pinned_packages():
    jobs = _workflow()["jobs"]
    for name, job in jobs.items():
        for step in job.get("steps") or []:
            if "UPDATE_SIGNING_KEY" not in json.dumps(step.get("env") or {}):
                continue
            for cmd in re.findall(r"pip install ([^\n]+)", str(step.get("run", ""))):
                assert "--require-hashes" in cmd or all("==" in a for a in cmd.split() if not a.startswith("-")), \
                    f"{name}: unpinned install next to the signing key: {cmd}"


# =====================================================================================================================
# Security N2: enrich._get follows redirects to private addresses
# =====================================================================================================================

@_xfail("K-21 (security N2): enrich._get checks only the first URL; a redirect reaches 127.0.0.1 / the LAN")
def test_K_21_redirect_to_a_private_address_is_not_followed(monkeypatch):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from urllib.parse import urlparse

    from jobhunter import enrich
    hits = []

    class Internal(BaseHTTPRequestHandler):  # e.g. a router page or Ollama on this computer
        def do_GET(self):
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"internal secret")

        def log_message(self, *a):
            pass

    inner = ThreadingHTTPServer(("127.0.0.1", 0), Internal)
    target = f"http://localhost:{inner.server_address[1]}/api/tags"

    class Public(BaseHTTPRequestHandler):  # the "job ad" host: answers with a redirect into the LAN
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", target)
            self.end_headers()

        def log_message(self, *a):
            pass

    outer = ThreadingHTTPServer(("127.0.0.1", 0), Public)
    for s in (inner, outer):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    public_port = outer.server_address[1]
    real_public = enrich.public_url
    # the planted ad's own host counts as public (in real life it is a public address); everything else is checked
    monkeypatch.setattr(enrich, "public_url",
                        lambda u: urlparse(u).port == public_port or real_public(u))
    for v in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    try:
        try:
            enrich._get(f"http://127.0.0.1:{public_port}/job/123")
        except Exception:
            pass  # refusing is the right answer
    finally:
        inner.shutdown()
        outer.shutdown()
        inner.server_close()
        outer.server_close()
    assert hits == [], "the app fetched a local service because a job link redirected there"
