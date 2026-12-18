"""Quitting: background work stops at once, a countdown force-closes what's left, an email send always finishes,
the window's X asks (or remembers), and backups are never left half-written."""
import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from lock_and_land import shutdown


@pytest.fixture(autouse=True)
def _reset():
    shutdown.STOP.clear()
    shutdown._running.clear()
    yield
    shutdown.STOP.clear()
    shutdown._running.clear()
    from lock_and_land import connections as C
    C.QUIT_HOOK = C.QUIT_STATUS = C.QUIT_NOW_HOOK = None


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_countdown_rules():
    clk = Clock()
    cd = shutdown.Countdown(10, send_cap=90, clock=clk)
    assert cd.over(busy=False, sends=0)  # nothing running: quit straight away
    assert not cd.over(busy=True, sends=0) and cd.remaining() == 10
    clk.t = 4.2
    assert cd.remaining() == 6
    clk.t = 10
    assert cd.over(busy=True, sends=0)  # time's up: force-close
    assert not cd.over(busy=False, sends=1)  # ...but never during an email send
    cd2 = shutdown.Countdown(10, clock=clk)
    cd2.quit_now()
    assert cd2.over(busy=True, sends=0) and cd2.remaining() == 0
    assert not cd2.over(busy=True, sends=1)  # Quit now still lets the send finish
    clk.t = 100
    assert cd2.over(busy=True, sends=1)  # a send that hangs past the cap doesn't keep the app forever


def test_stop_flag_counts_as_pause_everywhere():
    from lock_and_land import llm, pipeline, tasks
    assert not tasks.paused() and not pipeline._paused() and not llm._paused()
    shutdown.STOP.set()
    assert tasks.paused() and pipeline._paused() and llm._paused()


def test_letter_stream_stops_when_quitting():
    from lock_and_land import llm

    class Resp:
        def iter_lines(self):
            for i in range(100):
                if i == 3:
                    shutdown.STOP.set()
                time.sleep(0.2)
                yield json.dumps({"message": {"content": "x"}}).encode()

        def close(self):
            pass

    t0 = time.time()
    with pytest.raises(llm.Paused):
        llm._read_stream(Resp())
    assert time.time() - t0 < 3


def test_fetch_stops_without_waiting_for_slow_boards(monkeypatch):
    from lock_and_land import sources
    gate = threading.Event()

    def slow(cfg):
        gate.wait(5)
        return [{"title": "late"}]

    def quick(cfg):
        shutdown.STOP.set()  # you press Quit while the other boards are still answering
        return [{"title": "quick"}]

    monkeypatch.setattr(sources, "REGISTRY", {"slow": slow, "quick": quick})
    monkeypatch.setattr(sources, "_run_source", lambda n, f, cfg: f(cfg))
    monkeypatch.setattr(sources, "with_defaults", lambda cfg: cfg)
    cfg = {"sources": {"slow": {"enabled": True}, "quick": {"enabled": True}}, "limits": {"fetch_workers": 2}}
    t0 = time.time()
    got = [j["title"] for j in sources.fetch_all(cfg)]
    assert time.time() - t0 < 2 and "late" not in got
    gate.set()


def test_running_tasks_are_tracked():
    from huey import MemoryHuey
    from lock_and_land import tasks
    q = MemoryHuey("t", immediate=True)
    tasks._track_running(q)
    seen = []

    @q.task()
    def work():
        seen.append(shutdown.running())

    work()
    assert seen == [["work"]] and shutdown.running() == []


class FakeWin:
    def __init__(self):
        self.opened, self.closed = [], False

    def open(self, path):
        self.opened.append(path)

    def close(self):
        self.closed = True


def _tray(monkeypatch, grace=0.6):
    from lock_and_land import hardware
    from lock_and_land.desktop.app import Tray
    tr = Tray()
    tr.GRACE, tr.SHOW_AFTER = grace, 0.2
    tr.win = FakeWin()
    exits, released = [], []
    tr._exit = lambda code: exits.append(code)
    monkeypatch.setattr(hardware, "release_models", lambda host, timeout=5: released.append(host))
    monkeypatch.setattr(hardware, "stop_ollama", lambda: released.append("stopped") or True)
    return tr, exits, released


def test_quit_is_immediate_when_nothing_runs(monkeypatch):
    tr, exits, released = _tray(monkeypatch)
    t0 = time.time()
    tr.quit(ask_ollama=False, wait=True)
    assert time.time() - t0 < 0.5 and exits == [0] and tr.win.closed
    assert tr.win.opened == []  # no Stopping window for a quick quit
    assert released and shutdown.stopping()


def test_quit_force_closes_after_the_countdown(monkeypatch):
    tr, exits, released = _tray(monkeypatch)
    shutdown.task_started("gpu:1", "gpu_tick")  # a reply from Ollama that won't stop by itself
    t0 = time.time()
    tr.quit(ask_ollama=False, wait=True)
    assert 0.5 <= time.time() - t0 < 2 and exits == [0]
    assert tr.win.opened == ["/stopping"] and tr.win.closed
    assert released == []  # Ollama is busy with our reply: exiting cancels it, no release call to wait on


def test_quit_now_and_email_send(monkeypatch):
    from lock_and_land import connections as C
    tr, exits, _ = _tray(monkeypatch, grace=30)
    shutdown.task_started("gpu:1", "gpu_tick")
    done = threading.Event()

    def send():
        with shutdown.sending():
            done.wait(5)

    threading.Thread(target=send, daemon=True).start()
    time.sleep(0.05)
    tr.quit(ask_ollama=False)
    time.sleep(0.4)
    assert C.QUIT_STATUS()["sending"] == 1
    C.QUIT_NOW_HOOK()  # Quit now: still waits for the email
    time.sleep(0.5)
    assert exits == []
    done.set()
    for _ in range(40):
        if exits:
            break
        time.sleep(0.1)
    assert exits == [0]


def test_ollama_question_and_close(monkeypatch):
    from lock_and_land import hardware
    from lock_and_land.desktop import confirm
    tr, exits, released = _tray(monkeypatch)
    asked = []
    monkeypatch.setattr(hardware, "ollama_running", lambda host, timeout=1.5: True)
    monkeypatch.setattr(confirm, "choose", lambda q, d="", yes="Yes", no="No", timeout_s=120: asked.append(q) or True)
    tr.quit(wait=True)
    assert asked == ["Close Ollama too?"] and released == ["stopped"] and exits == [0]


def test_no_ollama_question_when_it_isnt_running(monkeypatch):
    from lock_and_land import hardware
    from lock_and_land.desktop import confirm
    tr, exits, released = _tray(monkeypatch)
    monkeypatch.setattr(hardware, "ollama_running", lambda host, timeout=1.5: False)
    monkeypatch.setattr(confirm, "choose", lambda *a, **k: pytest.fail("asked"))
    tr.quit(wait=True)
    assert exits == [0] and "stopped" not in released


def test_stopping_page_and_api():
    from lock_and_land import connections as C
    from lock_and_land.review.app import app
    c = TestClient(app, base_url="http://127.0.0.1")
    assert c.get("/api/app/stopping").json() == {"quitting": False}
    page = c.get("/stopping").text
    assert "Quit now" in page and "⟦" not in page
    called = []
    C.QUIT_HOOK = lambda: called.append("quit")
    C.QUIT_NOW_HOOK = lambda: called.append("now")
    C.QUIT_STATUS = lambda: {"remaining": 7, "sending": 0}
    assert c.post("/api/app/quit", headers={"X-Lock-And-Land": "1"}).json() == {"ok": True}
    assert c.post("/api/app/quit-now", headers={"X-Lock-And-Land": "1"}).json() == {"ok": True}
    assert c.get("/api/app/stopping").json() == {"quitting": True, "remaining": 7, "sending": 0}
    time.sleep(0.1)
    assert sorted(called) == ["now", "quit"]


def test_stopping_page_in_spanish():
    from lock_and_land.review.pages import render
    html = render("stopping.html", "es")
    assert "Salir ya" in html and "Deteniendo Lock &amp; Land" in html


class FakeWebview:
    def __init__(self, shows=True):
        self.shows, self.js, self.destroyed = shows, [], False

    def evaluate_js(self, js):
        self.js.append(js)
        return self.shows

    def destroy(self):
        self.destroyed = True


def _wait(pred):
    for _ in range(200):
        if pred():
            return True
        time.sleep(0.02)
    return False


def test_window_x_asks_then_remembers(tmp_path):
    from lock_and_land.desktop import window
    b = window.Bridge(tmp_path)
    b._win = FakeWebview()
    assert b._on_closing() is False  # stays open and asks
    assert _wait(lambda: b._win.js) and "Remember my choice" in b._win.js[0] and not b._win.destroyed
    assert b.close_choice("tray", True) and b._win.destroyed
    assert window.close_action(tmp_path) == "tray"
    b2 = window.Bridge(tmp_path)
    b2._win = FakeWebview()
    assert b2._on_closing() is True and b2._win.js == []  # remembered: closes to the tray without asking


def test_window_x_without_remember_and_fallbacks(tmp_path):
    from lock_and_land.desktop import window
    b = window.Bridge(tmp_path)
    b._win = FakeWebview()
    assert b.close_choice("tray", False) and window.close_action(tmp_path) is None
    assert b._on_closing() is True  # the window is really closing now: no second question
    b2 = window.Bridge(tmp_path)
    b2._win = FakeWebview(shows=False)  # the page can't show the question (still loading)
    assert b2._on_closing() is False and _wait(lambda: b2._win.destroyed)
    b3 = window.Bridge(tmp_path)
    b3._win, b3._path = FakeWebview(), "/stopping"
    assert b3._on_closing() is True  # closing the Stopping window never asks
    assert not b3.close_choice("bogus")


def test_window_x_quit_when_the_app_is_gone(tmp_path):
    from lock_and_land.desktop import window
    b = window.Bridge(tmp_path)
    b._win = FakeWebview()
    assert b.close_choice("quit", True) and window.close_action(tmp_path) == "quit"
    assert _wait(lambda: b._win.destroyed)  # nothing answers: just close the window


def test_close_prompt_in_spanish():
    from lock_and_land.desktop.window import close_prompt_js
    js = close_prompt_js("es")
    assert "Recordar mi elecci" in js and "Minimizar a la bandeja" in js and "Salir" in js


def test_backup_never_left_half_written(tmp_path, monkeypatch):
    from lock_and_land import backup, sqldb
    monkeypatch.setattr(backup, "_dir", lambda: tmp_path / "backups")
    db = tmp_path / "lock-and-land.db"
    c = sqldb.connect(db)
    c.execute("create table t(x)")
    c.commit()
    c.close()
    (tmp_path / "backups").mkdir()
    (tmp_path / "backups" / "lock-and-land-20260101-0000.db.part").write_bytes(b"cut off")
    out = backup.daily(force=True, path=db)
    names = sorted(p.name for p in (tmp_path / "backups").iterdir())
    assert out["backup"] in names and not any(n.endswith(".part") for n in names)
    assert [b["name"] for b in backup.backups()] == [out["backup"]]
