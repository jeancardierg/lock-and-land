"""Regression tests for the desktop lifecycle: the tray menu (every item, many orders, in parallel), quitting,
restart, the private IPC channel, window prefs and the data-folder move.

The tray is built for real (Tray._tray) with pystray's own Menu/MenuItem classes and a fake Icon that behaves like
the Windows and macOS backends: the menu the person sees is a snapshot taken at update_menu(), and pystray calls
update_menu() after each tray click (Icon._handler). xfail(strict=True) tests are open bugs (ids H-DESK-n)."""
import json
import random
import sys
import threading
import time
import types

import pytest

from lock_and_land import shutdown


# ---------------------------------------------------------------- fake tray

class FakeIcon:
    def __init__(self, name, icon, title, menu):
        self.name, self.icon, self.title, self.menu = name, icon, title, menu
        self.stopped = False
        self.snap = []
        self.update_menu()

    def _items(self, menu, pre=""):
        from pystray._base import Menu
        for it in menu.items:
            if it is Menu.SEPARATOR:
                continue
            yield pre + it.text, it
            if it.submenu:
                yield from self._items(it.submenu, pre + it.text + " > ")

    def update_menu(self):  # what win32/darwin do: build the native menu now, from the current texts and checks
        self.snap = [(label, it.checked) for label, it in self._items(self.menu) if it.visible]

    def shown(self, label):
        return dict(self.snap)[label]

    def labels(self):
        return [label for label, _ in self.snap]

    def click(self, label):
        for lab, it in self._items(self.menu):
            if lab == label:
                try:
                    it(self)
                finally:
                    self.update_menu()  # pystray's Icon._handler
                return
        raise KeyError(label)

    def run(self):
        pass

    def stop(self):
        self.stopped = True


class FakeProc:
    def __init__(self, *a, **k):
        self.rc = None

    def poll(self):
        return self.rc

    def terminate(self):
        self.rc = -15

    def wait(self, timeout=None):
        return self.rc

    def kill(self):
        self.rc = -9


@pytest.fixture
def prefs_restored():
    from lock_and_land.config import DATA
    f = DATA / "window" / "prefs.json"
    old = f.read_bytes() if f.exists() else None
    yield f
    if old is None:
        f.unlink(missing_ok=True)
    else:
        f.write_bytes(old)


@pytest.fixture
def tray(monkeypatch, tmp_path, prefs_restored):
    monkeypatch.setenv("PYSTRAY_BACKEND", "dummy")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))  # Start at login writes here on Linux
    import pystray  # noqa: F401  (dummy backend: no display needed)
    from pystray._base import Menu, MenuItem
    monkeypatch.setitem(sys.modules, "pystray", types.SimpleNamespace(Menu=Menu, MenuItem=MenuItem, Icon=FakeIcon))
    from lock_and_land import notify, tasks
    from lock_and_land.config import DATA
    from lock_and_land.desktop import app, autostart, window
    if sys.platform in ("win32", "darwin"):  # never touch the real login items
        state = {"on": False}
        monkeypatch.setattr(autostart, "enabled", lambda: state["on"])
        monkeypatch.setattr(autostart, "enable", lambda: state.update(on=True))
        monkeypatch.setattr(autostart, "disable", lambda: state.update(on=False))
    monkeypatch.setattr(window.subprocess, "Popen", FakeProc)  # the window process and the folder/log openers
    monkeypatch.setattr(window, "system_dark", lambda: False)
    if sys.platform == "win32":
        monkeypatch.setattr(app.os, "startfile", lambda p: None, raising=False)
    toasts, fetches = [], []
    monkeypatch.setattr(notify, "toast", lambda title, body, url=None: toasts.append(title) or True)
    monkeypatch.setattr(tasks, "ingest_all", lambda: fetches.append(1))
    tasks.PAUSE.unlink(missing_ok=True)
    tr = app.Tray()
    tr.win = window.WindowManager(DATA)
    quits = []
    tr.quit = lambda *a, **k: quits.append(k)
    tr._tray()
    tr.toasts, tr.fetches, tr.quits = toasts, fetches, quits
    yield tr
    tasks.PAUSE.unlink(missing_ok=True)
    shutdown.STOP.clear()


# ---------------------------------------------------------------- tray menu: guards (these work)

def _last(cmd):
    """The newest request queued for the open window (window.cmd holds one JSON line per request)."""
    return json.loads(cmd.read_text(encoding="utf-8").splitlines()[-1])


def test_every_tray_item_works_and_its_check_follows(tray):
    from lock_and_land import i18n, tasks
    from lock_and_land.config import DATA
    from lock_and_land.desktop import autostart, window
    ic = tray.icon
    assert ic.labels()[0] == "Open Lock & Land" and "Quit Lock & Land" in ic.labels()
    assert not any(lab.startswith("Update to") for lab in ic.labels())  # hidden until an update is found
    ic.click("Open Lock & Land")
    assert tray.win.alive()
    ic.click("Configuration and sign-in")
    assert _last(tray.win.cmd)["path"] == "/connections"
    ic.click("Report a problem")
    assert _last(tray.win.cmd)["path"] == "/report"
    ic.click("Fetch jobs now")
    assert tray.fetches == [1] and tray.toasts == ["Fetching jobs now"]
    ic.click("Pause background work")
    assert tasks.PAUSE.exists() and ic.shown("Pause background work") is True and "paused" in ic.title
    ic.click("Pause background work")
    assert not tasks.PAUSE.exists() and ic.shown("Pause background work") is False
    before = autostart.enabled()
    ic.click("Start at login")
    assert autostart.enabled() is (not before) and ic.shown("Start at login") is (not before)
    ic.click("Start at login")
    assert autostart.enabled() is before
    ic.click("Dark mode")
    assert window.read_prefs(DATA)[window.THEME_KEY] == "dark" and ic.shown("Dark mode") is True
    ic.click("When I close the window > Minimise to tray")
    assert window.close_action(DATA) == "tray" and ic.shown("When I close the window > Minimise to tray") is True
    assert ic.shown("When I close the window > Ask me") is False
    ic.click("When I close the window > Ask me")
    assert window.close_action(DATA) is None
    ic.click("Open data folder")
    ic.click("Open log")
    ic.click("Language / Idioma > Español")
    assert i18n.lang() == "es" and ic.labels()[0] == "Abrir Lock & Land"
    assert _last(tray.win.cmd).get("reload") is True  # the open window shows Spanish at once
    assert ic.shown("Language / Idioma > Español") is True and ic.shown("Language / Idioma > English") is False
    ic.click("Language / Idioma > English")
    assert ic.labels()[0] == "Open Lock & Land"
    tray.update_ready = "9.9.9"
    ic.update_menu()
    assert "Update to 9.9.9 available" in ic.labels()
    ic.click("Update to 9.9.9 available")
    assert _last(tray.win.cmd)["path"] == "/connections#updates"
    ic.click("Quit Lock & Land")
    assert tray.quits == [{}]


def test_tray_clicks_in_parallel_never_raise_and_checks_match_the_files(tray):
    from lock_and_land import tasks
    from lock_and_land.config import DATA
    from lock_and_land.desktop import autostart, window
    ic = tray.icon
    items = [it for lab, it in ic._items(ic.menu) if not it.submenu and "Quit" not in lab and "Salir" not in lab]
    errors = []

    def clicker(seed):
        r = random.Random(seed)
        for _ in range(30):
            try:
                r.choice(items)(ic)
                ic.update_menu()
            except Exception:  # noqa: BLE001
                import traceback
                errors.append(traceback.format_exc(limit=-3))  # where it came from, if it ever fails again

    ths = [threading.Thread(target=clicker, args=(i,)) for i in range(4)]
    [t.start() for t in ths]
    [t.join(20) for t in ths]
    assert errors == []
    ic.update_menu()
    checks = dict((lab, c) for lab, c in ic.snap)
    pause_label = [lab for lab in checks if "Paus" in lab][0]  # Pause / Pausar, whatever language is on
    assert checks[pause_label] is tasks.PAUSE.exists()
    login_label = [lab for lab, c in ic.snap if c is not None][1]
    assert checks[login_label] is autostart.enabled()
    assert (window.read_prefs(DATA).get(window.THEME_KEY) == "dark") is tray.win.dark()


def test_language_switch_reloads_only_an_open_window(tmp_path):
    from lock_and_land.desktop import window
    wm = window.WindowManager(tmp_path)
    wm.reload()
    assert not wm.cmd.exists()  # no window: nothing to reload, and no stale request for the next window
    wm.proc = FakeProc()
    wm.reload()
    assert json.loads(wm.cmd.read_text())["reload"] is True


# ---------------------------------------------------------------- tray menu: open bugs

def test_tray_menu_follows_language_changed_on_a_page(tray, monkeypatch):
    """Windows and macOS build the tray menu at update_menu(); nothing calls it when the language (or theme, or the
    remembered close choice) changes in the window, so the menu stays in the old language until a tray click."""
    from fastapi.testclient import TestClient

    from lock_and_land.i18n import ai_text
    from lock_and_land.review.app import app
    monkeypatch.setattr(ai_text, "prewarm", lambda code=None: None)
    assert tray.icon.labels()[0] == "Open Lock & Land"
    c = TestClient(app, base_url="http://127.0.0.1")
    assert c.post("/api/ui/lang", json={"lang": "es"}, headers={"X-Lock-And-Land": "1"}).json()["lang"] == "es"
    time.sleep(0.2)
    assert tray.icon.labels()[0] == "Abrir Lock & Land"


def test_fetch_now_while_paused_does_not_claim_to_fetch(tray):
    from lock_and_land import tasks
    tray.icon.click("Pause background work")
    assert tasks.paused()
    tray.icon.click("Fetch jobs now")
    # tasks.ingest_all returns {"skipped": "paused"} straight away: the toast must not promise new jobs
    assert tray.toasts and tray.toasts[-1] != "Fetching jobs now"


def test_resume_keeps_the_sign_in_needed_state(tray, monkeypatch):
    from lock_and_land import connections
    monkeypatch.setattr(connections, "needs_attention", lambda: ["gmail"])
    tray._set_state(["gmail"])
    assert "sign-in needed" in tray.icon.title
    tray.icon.click("Pause background work")
    tray.icon.click("Pause background work")  # Resume
    assert "sign-in needed" in tray.icon.title


def test_tray_tooltip_is_translated(tray):
    from lock_and_land import i18n
    tray.icon.click("Language / Idioma > Español")
    assert i18n.lang() == "es"
    tray._set_state(["gmail"])
    assert "sign-in needed" not in tray.icon.title  # es.json has "Lock & Land: hay que iniciar sesión"
    tray.icon.click("Pausar el trabajo en segundo plano")
    assert "(paused)" not in tray.icon.title


# ---------------------------------------------------------------- window prefs

def test_concurrent_pref_writes_keep_every_setting(prefs_restored):
    """The tray (language, theme, close choice), the IPC threads (/api/ui/lang) and the window's bridge threads
    (localStorage: filters on every keystroke, theme, palette) all rewrite data/window/prefs.json in place. A read
    that lands while another writer has truncated the file sees {} and the next write drops everything else."""
    from lock_and_land import i18n
    from lock_and_land.config import DATA
    from lock_and_land.desktop.window import read_prefs, write_pref
    for _trial in range(3):
        prefs_restored.unlink(missing_ok=True)

        def writer(k):
            for i in range(150):
                write_pref(DATA, k, str(i))

        def lang():
            for i in range(150):
                i18n.set_lang("es" if i % 2 else "en")

        ths = [threading.Thread(target=writer, args=(f"k{i}",)) for i in range(3)] + [threading.Thread(target=lang)]
        [t.start() for t in ths]
        [t.join(30) for t in ths]
        p = read_prefs(DATA)
        assert {"k0", "k1", "k2", i18n.KEY} <= set(p), p


def test_pref_write_roundtrip_and_bad_file(tmp_path):
    from lock_and_land.desktop import window
    window.write_pref(tmp_path, window.CLOSE_KEY, "quit")
    assert window.close_action(tmp_path) == "quit"
    (tmp_path / "window" / "prefs.json").write_text("{not json")  # damaged: treated as nothing saved
    assert window.close_action(tmp_path) is None and window.read_prefs(tmp_path) == {}


# ---------------------------------------------------------------- quit

def _quit_tray(monkeypatch, grace=0.6):
    from lock_and_land import hardware
    from lock_and_land.desktop.app import Tray
    tr = Tray()
    tr.GRACE, tr.SHOW_AFTER = grace, 0.2
    tr.win = types.SimpleNamespace(opened=[], closed=0)
    tr.win.open = lambda p: tr.win.opened.append(p)
    tr.win.close = lambda: setattr(tr.win, "closed", tr.win.closed + 1)
    tr.icon = types.SimpleNamespace(title="", stop=lambda: None)
    exits = []
    tr._exit = lambda code: exits.append(code)
    monkeypatch.setattr(hardware, "release_models", lambda host, timeout=5: None)
    monkeypatch.setattr(hardware, "ollama_running", lambda host, timeout=1.5: False)
    return tr, exits


@pytest.fixture
def clean_quit():
    shutdown.STOP.clear()
    shutdown._running.clear()
    yield
    shutdown.STOP.clear()
    shutdown._running.clear()
    from lock_and_land import connections as C
    C.QUIT_STATUS = C.QUIT_NOW_HOOK = None


def test_rapid_parallel_quits_shut_down_once_within_the_countdown(monkeypatch, clean_quit):
    tr, exits = _quit_tray(monkeypatch)
    shutdown.task_started("fetch:1", "ingest_all")  # a job board that never answers

    class Hung:
        def stop(self, graceful=False):
            raise RuntimeError("consumer already gone")

    tr.consumers = [Hung()]
    t0 = time.time()
    ths = [threading.Thread(target=tr.quit, kwargs={"ask_ollama": False}) for _ in range(10)]
    [t.start() for t in ths]
    [t.join() for t in ths]
    while not exits and time.time() - t0 < 5:
        time.sleep(0.05)
    assert exits == [0] and time.time() - t0 < 2.5 and tr.win.closed == 1
    tr.quit()  # a click after the end: no second shutdown
    time.sleep(0.2)
    assert exits == [0]


# ---------------------------------------------------------------- restart

def test_restart_waits_as_long_as_a_quit_can_take(monkeypatch):
    """restart() starts `--restart` and then quits; the new instance waits for the old one at most 40 x 0.5 s. A quit
    waits up to send_cap (90 s) for an email being sent, so the new instance sees the old one still answering, asks
    it (the one that is closing) to show its window, and exits: after the restart nothing is running."""
    from lock_and_land.desktop import app, ipc
    waited = {"s": 0.0}
    fake_time = types.SimpleNamespace(sleep=lambda s: waited.__setitem__("s", waited["s"] + s), time=time.time,
                                      strftime=time.strftime)
    monkeypatch.setattr(app, "time", fake_time)
    monkeypatch.setattr(ipc, "running", lambda data_dir: True)  # the old instance is still quitting
    shown = []
    monkeypatch.setattr(app, "_show_running", lambda d: shown.append(d) or True)
    monkeypatch.setattr(app.Tray, "_logging", lambda self: None)
    monkeypatch.delenv("LOCK_AND_LAND_DESKTOP", raising=False)
    try:
        rc = app.Tray(restarting=True).run()
    finally:
        import os
        os.environ.pop("LOCK_AND_LAND_DESKTOP", None)
    assert rc == 0 and shown  # gave up and handed over to the dying instance
    assert waited["s"] >= shutdown.Countdown().send_cap + app.Tray.GRACE


# ---------------------------------------------------------------- data-folder move

def test_damaged_pending_move_does_not_stop_the_app_starting(monkeypatch, tmp_path):
    from lock_and_land.desktop import move
    monkeypatch.setattr(move, "cfg_dir", lambda: tmp_path)
    (tmp_path / move.PENDING).write_text('{"src": "C:/x", "dst"', encoding="utf-8")  # cut short (power loss)
    try:
        move.run_pending()
    except Exception as e:  # noqa: BLE001
        pytest.fail(f"start-up crashed: {type(e).__name__}; the file stays, so every start crashes the same way")


def test_move_copies_checks_and_keeps_the_old_folder(monkeypatch, tmp_path):
    from lock_and_land.desktop import move
    monkeypatch.setattr(move, "cfg_dir", lambda: tmp_path / "cfg")
    src, dst = tmp_path / "old", tmp_path / "new"
    (src / "data").mkdir(parents=True)
    (src / "config.yaml").write_text("x: 1")
    (src / "data" / "lock-and-land.db").write_bytes(b"db" * 1000)
    (src / "data" / "workers.heartbeat").write_text("1")
    move.request(src, dst, "move")
    res = move.run_pending()
    assert res["ok"] and (dst / "data" / "lock-and-land.db").read_bytes() == b"db" * 1000
    assert not (dst / "data" / "workers.heartbeat").exists() and not src.exists()
    assert (tmp_path / "cfg" / "home.txt").read_text() == str(dst.resolve())
    assert move.run_pending() is None  # done once
    with pytest.raises(ValueError):
        move.request(dst, dst / "inside", "move")


# ---------------------------------------------------------------- IPC

unix_only = pytest.mark.skipif(sys.platform == "win32", reason="uses a Unix socket to play the stalled client")


async def _asgi(scope, receive, send):
    import asyncio
    if scope["path"] == "/slow":
        await asyncio.sleep(0.5)
    body = b"x" * (8 * 1024 * 1024) if scope["path"] == "/big" else b"hi"
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": body})


@pytest.fixture
def ipc_server(tmp_path):
    from lock_and_land.desktop import ipc
    s = ipc.Server(tmp_path, _asgi)
    yield tmp_path, s
    s.close()


@unix_only
def test_a_stalled_client_does_not_block_the_channel(ipc_server):
    """The key handshake runs inside the single accept thread with no time limit, and call()'s timeout covers only
    the reply. A client that connects and then stalls (a frozen window process) blocks every page request and makes
    a second start (ipc.running, 'timeout=10') hang for good."""
    import socket

    from lock_and_land.desktop import ipc
    d, _ = ipc_server
    rude = socket.socket(socket.AF_UNIX)
    rude.connect(ipc.address(d))
    out = {}

    def ask():
        try:
            out["r"] = ipc.call(d, {"op": "ping"}, timeout=1)
        except Exception as e:  # noqa: BLE001
            out["e"] = e

    th = threading.Thread(target=ask, daemon=True)
    th.start()
    th.join(4)
    finished = not th.is_alive()
    rude.close()
    th.join(5)
    assert finished, "call(timeout=1) was still waiting after 4 s"


@unix_only
def test_ipc_survives_concurrent_big_bad_and_wrong_key_clients(ipc_server):
    import base64
    from multiprocessing import AuthenticationError
    from multiprocessing.connection import Client

    from lock_and_land.desktop import ipc
    d, _ = ipc_server
    statuses = []

    def one():
        statuses.append(ipc.call(d, {"op": "http", "method": "GET", "path": "/slow"}, timeout=10)["status"])

    ths = [threading.Thread(target=one) for _ in range(20)]
    t0 = time.time()
    [t.start() for t in ths]
    [t.join(15) for t in ths]
    assert statuses == [200] * 20 and time.time() - t0 < 5  # served in parallel, not one after another
    r = ipc.call(d, {"op": "http", "method": "GET", "path": "/big"}, timeout=10)
    assert len(base64.b64decode(r["body"])) == 8 * 1024 * 1024
    r = ipc.call(d, {"op": "http", "method": "POST", "path": "/", "body": base64.b64encode(b"y" * 4_000_000).decode()},
                 timeout=10)
    assert r["status"] == 200
    assert ipc.call(d, {"op": "nope"}, timeout=5)["ok"] is False
    assert ipc.call(d, {"op": "http", "path": "/", "headers": [1]}, timeout=5)["ok"] is False  # error, not a crash
    with pytest.raises(AuthenticationError):
        Client(ipc.address(d), family=ipc.FAMILY, authkey=b"wrong key")
    assert ipc.call(d, {"op": "ping"}, timeout=5)["ok"]  # still answering everyone


@unix_only
def test_ipc_server_restart_and_stale_key(tmp_path):
    from lock_and_land.desktop import ipc
    s = ipc.Server(tmp_path, _asgi)
    old_key = ipc._key_file(tmp_path).read_bytes()
    s.close()
    assert not ipc.running(tmp_path)
    with pytest.raises(ConnectionError):
        ipc.call(tmp_path, {"op": "ping"}, timeout=2)
    s2 = ipc.Server(tmp_path, _asgi)
    try:
        assert ipc._key_file(tmp_path).read_bytes() != old_key
        assert ipc.call(tmp_path, {"op": "ping"}, wait=2, timeout=5)["ok"]
    finally:
        s2.close()


def test_window_request_survives_access_denied_on_windows(tmp_path, monkeypatch):
    """0.7.1 RC (18 Dec 2026, CI on Windows): a tray click that asked the open window to show a page failed with
    PermissionError [WinError 5] when window.cmd was swapped in while the window was taking it. The swap is now
    tried again, and the request still arrives."""
    from lock_and_land.desktop import window
    real = window.os.replace
    fails = {"n": 3}

    def flaky(src, dst):
        if str(dst).endswith("window.cmd") and fails["n"]:
            fails["n"] -= 1
            raise PermissionError(13, "Access is denied", str(dst))
        return real(src, dst)

    monkeypatch.setattr(window.os, "replace", flaky)
    cmd = tmp_path / "window.cmd"
    window.post(cmd, {"path": "/config"})
    monkeypatch.setattr(window.os, "replace", real)
    assert [r["path"] for r in window.take(cmd)] == ["/config"]
    assert fails["n"] == 0
