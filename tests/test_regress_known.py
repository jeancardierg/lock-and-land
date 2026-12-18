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
PKG = ROOT / "lock_and_land"


def _xfail(reason: str):
    return pytest.mark.xfail(strict=True, reason=reason)


@pytest.fixture
def quit_reset():
    """Quitting sets process-wide flags and hooks: put them back for the rest of the suite."""
    from lock_and_land import connections as C
    from lock_and_land import shutdown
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
    from lock_and_land import hardware
    from lock_and_land.desktop.app import Tray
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

    from lock_and_land.desktop import window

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
    from lock_and_land import __version__
    found = {"lock_and_land/__init__.py": __version__}
    pats = {
        "packaging/lock-and-land.spec": r'APP_VERSION\s*=\s*"([^"]+)"',
        "packaging/lock-and-land.iss": r'#define\s+AppVersion\s+"([^"]+)"',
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

def test_K_22_selftest_opens_the_review_page_before_the_map_check():
    from lock_and_land.desktop import window
    src = inspect.getsource(window.selftest)
    i = src.index('js("toggleMap()")')
    before = src[max(0, i - 400):i]
    # PR #46: the map lives on the job criteria page, so the self-test opens /setup right before toggleMap()
    assert re.search(r"""_navigate\(\s*["']/setup["']\s*\)""", before), \
        "toggleMap() must run on the page that has the map (/setup), not on whatever page was checked last"


# =====================================================================================================================
# Open findings #1 - #15
# =====================================================================================================================

# ---- K-1 (P0) job titles, companies and URLs land in the log that "Report a problem" sends ----

def test_K_1a_notification_text_is_not_logged(caplog, monkeypatch):
    from lock_and_land import notify
    monkeypatch.setattr(notify.sys, "platform", "linux")
    caplog.set_level("DEBUG")
    notify.toast("Lock & Land: 1 strong match", "91 · Senior Endpoint Engineer, Contoso Robotics")
    assert "Contoso Robotics" not in caplog.text and "Senior Endpoint Engineer" not in caplog.text


def test_K_1b_job_urls_are_not_logged(caplog, monkeypatch):
    from lock_and_land import enrich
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


def test_K_2a_restore_waits_for_the_old_instance(monkeypatch):
    from lock_and_land import backup, updater_install
    from lock_and_land.desktop import app, ipc
    st, running = _old_instance(3)
    seen = []
    monkeypatch.setattr(ipc, "running", running)
    monkeypatch.setattr(app.time, "sleep", lambda s: None)
    monkeypatch.setattr(app.Tray, "_logging", lambda self: None)
    monkeypatch.setattr(backup, "run_pending_restore", lambda: seen.append(st["left"] > 0))
    monkeypatch.setattr(updater_install, "startup", lambda cfg: "exit")  # stop right after the start checks
    monkeypatch.setenv("LOCK_AND_LAND_DESKTOP", "0")  # run() sets it to 1: monkeypatch puts it back
    assert app.Tray(restarting=True).run() == 0
    assert seen == [False], "the backup was swapped in while the old instance still had the database open"


def test_K_2b_data_folder_move_waits_for_the_old_instance(monkeypatch):
    from lock_and_land.desktop import app, ipc, move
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
    monkeypatch.delenv("LOCK_AND_LAND_HOME")  # a real start: HOME comes from home.txt, so a move can be pending
    app.main(["--restart"])
    assert seen == [False], "the data folder was copied while the old instance was still running"


def test_K_2c_a_failed_restore_stays_pending(tmp_path, monkeypatch):
    from lock_and_land import backup
    monkeypatch.setattr(backup, "DATA", tmp_path)
    monkeypatch.setattr(backup, "_health_file", lambda: tmp_path / "db_health.json")
    (tmp_path / "backups").mkdir()
    (tmp_path / "backups" / "lock-and-land-20261201-0900.db").write_bytes(b"backup")
    (tmp_path / "lock-and-land.db").write_bytes(b"current")
    (tmp_path / "restore.pending").write_text("lock-and-land-20261201-0900.db", encoding="utf-8")
    real = os.replace

    def locked(a, b):
        if Path(a).name == "lock-and-land.db":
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
def test_K_3_second_instance_does_not_hijack_the_first(tmp_path):
    from lock_and_land.desktop import ipc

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
def test_K_4a_scrub_removes_secrets(secret, text):
    from lock_and_land import feedback
    assert secret not in feedback.scrub(text)


def test_K_4b_window_log_is_redacted(tmp_path, monkeypatch):
    import logging

    from lock_and_land.desktop import window
    from lock_and_land.secrets import RedactFilter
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

def test_K_5_default_ollama_host_is_ipv4():
    from lock_and_land import llm
    assert "localhost" not in llm.host({})
    assert "localhost" not in (ROOT / "config.example.yaml").read_text(encoding="utf-8").split("ollama:", 1)[1][:400]


def test_K_5b_a_host_you_set_is_kept():
    from lock_and_land import llm
    assert llm.host({"llm": {"ollama": {"host": "http://localhost:11434/"}}}) == "http://localhost:11434"
    assert llm.host({"llm": {"ollama": {"host": "http://gpu-box:11434"}}}) == "http://gpu-box:11434"



@pytest.mark.parametrize("old,new", [
    ("http://localhost:11434", "http://127.0.0.1:11434"),
    ("http://localhost:11434/", "http://127.0.0.1:11434/"),
    ("localhost:11434", "127.0.0.1:11434"),
    ("http://LOCALHOST:9999", "http://127.0.0.1:9999"),
])
def test_K_5c_old_config_localhost_is_rewritten_once(tmp_path, old, new):
    import yaml
    from lock_and_land import config
    p = tmp_path / "config.yaml"
    p.write_text(yaml.safe_dump({"llm": {"ollama": {"host": old, "model": "m"}}, "other": 1}), encoding="utf-8")
    cfg = config.load_config(p)
    assert cfg["llm"]["ollama"]["host"] == new
    saved = yaml.safe_load(p.read_text(encoding="utf-8"))
    assert saved["llm"]["ollama"]["host"] == new and saved["llm"]["ollama"]["model"] == "m" and saved["other"] == 1
    assert list(tmp_path.glob("config.yaml.bak-*")), "no backup before the rewrite"
    before = p.read_text(encoding="utf-8")
    config.load_config(p)
    assert p.read_text(encoding="utf-8") == before and len(list(tmp_path.glob("config.yaml.bak-*"))) == 1


@pytest.mark.parametrize("host", ["http://gpu-box:11434", "http://localhost.example:11434", "http://192.168.1.5:11434"])
def test_K_5c_other_hosts_are_left_alone(tmp_path, host):
    import yaml
    from lock_and_land import config
    p = tmp_path / "config.yaml"
    p.write_text(yaml.safe_dump({"llm": {"ollama": {"host": host}}}), encoding="utf-8")
    before = p.read_text(encoding="utf-8")
    assert config.load_config(p)["llm"]["ollama"]["host"] == host
    assert p.read_text(encoding="utf-8") == before and not list(tmp_path.glob("config.yaml.bak-*"))

# ---- K-6 (P1) Quit can hang for ever ----

def test_K_6a_quit_exits_even_when_a_step_fails(monkeypatch, quit_reset):
    tr, exits = _quiet_tray(monkeypatch, _QuitWin(close_raises=True))
    try:
        tr.quit(ask_ollama=False, wait=True)
    except Exception:
        pass
    assert exits == [0], "a failing window close left the app running with no way to quit"


def test_K_6b_windows_dialog_respects_its_timeout(monkeypatch):
    """Runs on Linux by playing user32.MessageBoxW: a dialog nobody answers."""
    from lock_and_land.desktop import confirm
    release = threading.Event()

    class User32:
        @staticmethod
        def MessageBoxW(*a):
            release.wait(10)
            return 7  # IDNO

    monkeypatch.setattr(ctypes, "windll", type("W", (), {"user32": User32})(), raising=False)
    monkeypatch.setattr(confirm.sys, "platform", "win32")
    monkeypatch.setenv("LOCK_AND_LAND_DESKTOP", "1")
    out = {}
    th = threading.Thread(target=lambda: out.update(v=confirm.choose("Close Ollama too?", timeout_s=1)), daemon=True)
    th.start()
    th.join(3)
    finished = not th.is_alive()
    release.set()
    th.join(5)
    assert finished and out.get("v") is False


def test_K_6c_windows_dialog_uses_the_self_closing_message_box(monkeypatch):
    """Real Windows has MessageBoxTimeoutW: it gets the timeout in ms, and its 'timed out' answer counts as No."""
    from lock_and_land.desktop import confirm
    calls = []

    class Fn:
        def __call__(self, hwnd, text, title, flags, lang, ms):
            calls.append(ms)
            return 32000  # MB_TIMEDOUT

    class User32:
        MessageBoxTimeoutW = Fn()

    monkeypatch.setattr(ctypes, "windll", type("W", (), {"user32": User32})(), raising=False)
    monkeypatch.setattr(confirm.sys, "platform", "win32")
    monkeypatch.setenv("LOCK_AND_LAND_DESKTOP", "1")
    assert confirm.choose("Close Ollama too?", timeout_s=7) is False
    assert confirm.ask("Send this email?", timeout_s=9) is False
    assert calls == [7000, 9000]


# ---- K-7 (P1) gpu_tick piles up behind a long tick ----

def test_K_7_gpu_ticks_do_not_pile_up(monkeypatch):
    from lock_and_land import llm, tasks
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


def test_K_7b_a_fresh_gpu_tick_still_runs(monkeypatch):
    from lock_and_land import llm, tasks
    runs = []
    monkeypatch.setattr(tasks, "paused", lambda: False)
    monkeypatch.setattr(llm, "reachable", lambda cfg: runs.append(1) or False)
    monkeypatch.setattr(tasks, "_autostart_ollama", lambda cfg: False)
    q = tasks.gpu
    q.flush()
    try:
        q.enqueue(tasks.gpu_tick.s())
        q.execute(q.dequeue(), timestamp=datetime.now() + timedelta(seconds=30))  # picked up by an idle worker
    finally:
        q.flush()
    assert runs == [1]


# ---- K-8 (P1) /api/jobs re-sends everything every 30 s ----

def test_K_8_unchanged_job_list_is_not_sent_again():
    from fastapi.testclient import TestClient

    from lock_and_land.review.app import app
    c = TestClient(app, base_url="http://localhost")
    h = {"X-Lock-And-Land": "1"}
    r1 = c.get("/api/jobs", headers=h)
    assert r1.status_code == 200
    etag = r1.headers.get("etag")
    assert etag, "no validator on /api/jobs"
    r2 = c.get("/api/jobs", headers={**h, "If-None-Match": etag})
    assert r2.status_code == 304 and not r2.content


def test_K_8b_a_changed_job_list_is_sent_and_the_page_asks_with_its_etag(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from lock_and_land.db import DB
    from lock_and_land.review import app as review

    from . import test_phase2 as t2
    db = DB(tmp_path / "k8.db")
    monkeypatch.setattr(review, "_db", lambda: db)
    c = TestClient(review.app, base_url="http://localhost")
    h = {"X-Lock-And-Land": "1"}
    r1 = c.get("/api/jobs", headers=h)
    db.upsert_job(t2.job(external_id="k8b", title="Field engineer"))
    r2 = c.get("/api/jobs", headers={**h, "If-None-Match": r1.headers["etag"]})
    assert r2.status_code == 200 and r2.headers["etag"] != r1.headers["etag"]
    assert any(j["title"] == "Field engineer" for j in r2.json()["jobs"])
    page = (PKG / "review" / "index.html").read_text(encoding="utf-8")
    load = page[page.index("async function loadJobs()"):].split("\n", 1)[0]
    assert "If-None-Match" in load and "304" in load


# ---- K-9 (P2) report preview hardware probes ----

def test_K_9_report_preview_hardware_probes_are_bounded(monkeypatch):
    from lock_and_land import feedback, hardware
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

def test_K_10_report_send_error_has_a_message(monkeypatch):
    from fastapi.testclient import TestClient

    from lock_and_land import feedback
    from lock_and_land.review.app import app
    c = TestClient(app, base_url="http://localhost", raise_server_exceptions=False)
    h = {"X-Lock-And-Land": "1"}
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
def test_K_11_bad_outbox_reports_do_not_stay_for_ever(tmp_path, monkeypatch, content, err):
    from lock_and_land import feedback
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

def test_K_12a_parallel_alerts_are_all_queued(tmp_path, monkeypatch):
    from lock_and_land import config, notify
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


def test_K_12b_skip_during_an_update_check_is_kept(tmp_path, monkeypatch):
    from lock_and_land import updater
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


def test_K_12c_concurrent_backups_both_succeed(tmp_path, monkeypatch):
    from lock_and_land import backup, sqldb
    db = tmp_path / "lock-and-land.db"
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

def test_K_13_clean_restarts_after_an_update_do_not_roll_back(tmp_path, monkeypatch, quit_reset):
    from lock_and_land import updater, updater_install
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
        from lock_and_land import shutdown
        shutdown.STOP.clear()
    assert rolled == [] and "exit" not in results


def test_K_13b_crashed_starts_still_roll_back(tmp_path, monkeypatch):
    from lock_and_land import updater, updater_install
    monkeypatch.setattr(updater_install, "_pending_path", lambda: tmp_path / "pending.json")
    monkeypatch.setattr(updater, "_state_path", lambda: tmp_path / "updater_state.json")
    rolled = []
    monkeypatch.setattr(updater_install, "rollback", lambda cfg, p, session=None: rolled.append(p) or True)
    cur = str(updater.parse(updater.current()))
    updater_install._save_pending({"status": "installing", "from": "0.0.1", "to": cur, "starts": 0,
                                   "at": time.time()})
    assert updater_install.startup({}) == ""
    updater_install.clean_exit()  # one normal quit
    updater_install.clean_exit()  # never below zero
    assert updater_install.load_pending()["starts"] == 0
    results = [updater_install.startup({}) for _ in range(3)]  # then three starts that crash (no quit)
    assert results == ["", "", "exit"] and len(rolled) == 1


# ---- K-14 (P2) one Gmail client shared by every thread ----

def test_K_14_each_thread_gets_its_own_gmail_client(monkeypatch):
    import googleapiclient.discovery

    from lock_and_land import gmail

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

def test_K_15_two_quick_tray_clicks_both_happen(tmp_path, monkeypatch):
    from lock_and_land.desktop import window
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
    assert any("llSetTheme" in s and "dark" in s for s in scripts), "the Dark mode click was lost"


def test_K_15b_a_click_posted_while_the_window_takes_the_queue_is_kept(tmp_path):
    from lock_and_land.desktop import window
    cmd = tmp_path / "window.cmd"
    window.post(cmd, {"theme": "dark"})
    window.post(cmd, {"path": "/report"})
    assert [r.get("theme") or r.get("path") for r in window.take(cmd)] == ["dark", "/report"]
    assert window.take(cmd) == [] and not cmd.exists()
    window.post(cmd, {"path": "/"})  # the next click starts a new queue
    assert [r["path"] for r in window.take(cmd)] == ["/"]
    cmd.write_text('{"path": "/old"}', encoding="utf-8")  # the one-request format (self-test) still reads
    cmd.with_name("window.cmd.tmp").write_text("half a li", encoding="utf-8")  # never read
    assert [r["path"] for r in window.take(cmd)] == ["/old"]


# =====================================================================================================================
# Status audit P1s
# =====================================================================================================================

def _workflow() -> dict:
    import yaml
    return yaml.safe_load((ROOT / ".github" / "workflows" / "build.yml").read_text(encoding="utf-8"))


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
    import lock_and_land.notify as n  # after conftest.py fixed LOCK_AND_LAND_HOME
    n.datetime = _Night
'''


# K-16 (fixed): test_notify_settings left quiet hours 23:00-07:00 on, so test_telegram failed at night
def test_K_16_telegram_test_passes_at_night(tmp_path):
    (tmp_path / "night_clock.py").write_text(_CLOCK_PLUGIN, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST_", "LOCK_AND_LAND_HOME"))}
    env["PYTHONPATH"] = os.pathsep.join([str(tmp_path), env.get("PYTHONPATH", "")]).rstrip(os.pathsep)
    r = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-x", "-p", "night_clock", "-p", "no:cacheprovider",
         "tests/test_notify_settings.py::test_save_settings_api",
         "tests/test_telegram.py::test_connect_finds_chat_turns_on_and_says_hello"],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout[-1500:]


def _pins(name):
    pins, loose = {}, []
    for line in (ROOT / name).read_text(encoding="utf-8").splitlines():
        spec = line.split("#", 1)[0].split(";", 1)[0].strip()
        if not spec:
            continue
        if "==" not in spec:
            loose.append(spec)
        else:
            pkg, ver = spec.split("==", 1)
            pins[pkg.strip().lower()] = ver.strip()
    return pins, loose


@pytest.mark.parametrize("name", ["requirements.txt", "requirements-app.txt"])
def test_K_19_dependencies_are_pinned(name):
    assert not _pins(name)[1]


def test_K_19_dev_and_app_requirements_pin_the_same_versions():
    dev, app = _pins("requirements.txt")[0], _pins("requirements-app.txt")[0]
    differ = {k: (dev[k], app[k]) for k in dev.keys() & app.keys() if dev[k] != app[k]}
    assert not differ, differ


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

def test_K_21_redirect_to_a_private_address_is_not_followed(monkeypatch):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from urllib.parse import urlparse

    from lock_and_land import enrich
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
    real_peer = enrich._peer_allowed
    monkeypatch.setattr(enrich, "_peer_allowed", lambda peer: peer[1] == public_port or real_peer(peer))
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
