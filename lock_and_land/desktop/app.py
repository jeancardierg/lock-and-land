"""Lock & Land desktop app: one process with a tray icon, the review page and the background queues.

    LockAndLand.exe                 start the tray app (what the Start menu / login item runs)
    LockAndLand.exe <command> ...   any CLI command, e.g. `LockAndLand.exe doctor`, `LockAndLand.exe gmail-auth`

Replaces the PowerShell scheduled tasks: fetching every 3 h, letters every 2 min, and recruiter mail every 30 min all
run on the built-in Huey scheduler while the app is open. After sleep or a late login, a fetch
that is overdue runs a minute after start. Nothing is ever sent or submitted without you.
"""
from __future__ import annotations

import logging
import os
import sys
import threading
import time
from pathlib import Path

from lock_and_land.branding import APP_NAME
from lock_and_land.legacy import db_file

_PAUSE_LOCK = threading.Lock()  # tray clicks can overlap; the pause file is written or removed by one at a time


def toggle_pause_file(pause: Path, is_paused, tries: int = 40) -> bool:
    """Pause or resume background work; returns True when it is now paused. One toggle at a time, and on Windows a
    file another thread has open for a moment ("Access is denied") is tried again instead of failing the click. A
    file deleted a moment ago stays "delete pending" while a scanner or reader still holds it, which can last well
    over the old 0.4 s (CI on Windows, 16 Dec): tries back off, up to about 7 s in all."""
    with _PAUSE_LOCK:
        want = not is_paused()
        for i in range(tries):
            try:
                if want:
                    pause.write_text(time.strftime("%Y-%m-%d %H:%M"), encoding="utf-8")
                else:
                    pause.unlink(missing_ok=True)
                return want
            except PermissionError:
                if i == tries - 1:
                    raise
                time.sleep(min(0.02 * (i + 1), 0.2))
        return want

log = logging.getLogger("lock_and_land.desktop")
QUIT_GRACE = 10.0  # seconds background work gets to stop on its own when quitting, before it is cut off


def _cli(argv: list[str]) -> int:
    from lock_and_land.__main__ import main as cli
    return cli(argv)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    argv = [a for a in argv if not a.startswith("-psn_")]  # macOS Finder adds a process serial number
    if argv and argv[0] == "--window" and len(argv) >= 3:  # the app window (started by the tray)
        from lock_and_land.desktop import window
        return window.run(argv[1], argv[2])
    if argv and argv[0] == "--window-selftest":  # opens a real window on a throwaway data folder
        if not os.environ.get("LOCK_AND_LAND_HOME"):
            import tempfile
            os.environ["LOCK_AND_LAND_HOME"] = tempfile.mkdtemp(prefix="lock-and-land-selftest-")
        from lock_and_land.desktop import window
        return window.selftest(argv[1] if len(argv) > 1 else None)
    if argv and argv[0] == "--window-check":
        from lock_and_land.desktop import window
        return window.check()
    if argv and argv[0] not in ("--tray", "--restart"):
        return _cli(argv)
    restarting = bool(argv and argv[0] == "--restart")
    if not argv and getattr(sys, "frozen", False):  # a plain start of the installed app: never as administrator
        from lock_and_land.desktop import elevation
        if elevation.relaunch_unelevated(sys.executable):
            return 0
    from lock_and_land.desktop import move
    if not os.environ.get("LOCK_AND_LAND_HOME"):
        # A data-folder change requested on the Configuration page (before HOME is fixed). On a restart the old
        # instance may still be quitting: never copy a folder it can still write to. Still there: the move waits.
        old = _wait_for_old(move.current_home() / "data", _restart_wait()) if restarting else None
        if old is not None or not restarting:
            from lock_and_land.desktop import single
            held = old or single.acquire(move.current_home() / "data")
            if held is not None and (getattr(sys, "frozen", False) or os.environ.get("LOCK_AND_LAND_APP")):
                # nobody else uses it: an install from before the rename gets the new folder and file names
                # (legacy.py). Windows can't rename a folder with a file open in it, so the lock is let go first.
                held.release()
                from lock_and_land import legacy
                try:
                    legacy.move_folder(move.current_home())
                except Exception as e:  # never block a start on it: the app keeps the old names for now
                    log.warning("rename: %s", e)
                held = single.acquire(move.current_home() / "data")
            if held is not None:  # nobody else uses it: data at a drive root (older installs) moves to a subfolder
                move.request_lift()
                held.release()  # Tray.run takes the lock of the data folder it ends up using
            move.run_pending()
    return Tray(restarting=restarting, quiet=bool(argv and argv[0] == "--tray")).run()


def _restart_wait() -> float:
    """How long a restart waits for the old instance: as long as its quit can take (an email being sent, then the
    grace for background work) plus a margin for its window and the process itself to end."""
    from lock_and_land.shutdown import Countdown
    return Countdown().send_cap + QUIT_GRACE + 15


def _wait_for_old(data_dir: Path, seconds: float):
    """Wait until no other instance uses data_dir: its lock is released (the process is gone) and nothing answers
    on its window channel. Returns the lock, now held, or None if the other instance is still there after
    `seconds`. Counts its own sleeps, so a slow check never shortens the wait."""
    from lock_and_land.desktop import ipc, single
    lock, waited = None, 0.0
    while True:
        lock = lock or single.acquire(data_dir)
        if lock is not None and not ipc.running(data_dir):
            return lock
        if waited >= seconds:
            if lock is not None:
                lock.release()
            return None
        time.sleep(0.5)
        waited += 0.5


def _show_running(data_dir: Path) -> bool:
    """A second start: ask the running app (over its private channel) to show its window."""
    from lock_and_land.desktop import ipc
    try:
        return bool(ipc.call(data_dir, {"op": "show", "path": "/"}).get("ok"))
    except Exception:
        return False


def _fatal(msg: str) -> None:
    """Show a blocking error without a console (Windows message box / macOS dialog / zenity or kdialog on Linux)."""
    log.error(msg)
    try:
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, msg, APP_NAME, 0x10)
        elif sys.platform == "darwin":
            import subprocess
            subprocess.run(["osascript", "-e", f'display alert "{APP_NAME}" message {msg!r}'], timeout=60)
        else:
            print(msg, file=sys.stderr)
            from lock_and_land.hostenv import alert
            alert(APP_NAME, msg)
    except Exception:
        print(msg, file=sys.stderr)


class Tray:
    def __init__(self, restarting: bool = False, quiet: bool = False):
        self.restarting = restarting
        self.quiet = quiet  # started at login: no window unless something needs you
        self.consumers: list = []
        self.server = None
        self.icon = None
        self.win = None
        self.stop_evt = threading.Event()
        self._quit_lock = threading.Lock()
        self._quitting = False
        self._countdown = None
        self._need: list[str] = []  # what needs you, from the last check (keeps the tray amber across a pause)
        self.update_ready: str | None = None  # a newer version found by the daily update check
        self._after_exit: list[str] | None = None  # the update installer to start as the app exits
        self._install_on_quit = True
        self._lock = None  # the one-app-per-data-folder lock (desktop/single.py), held while the app runs

    # ---------- setup ----------
    def _logging(self) -> None:
        from lock_and_land.config import DATA
        from lock_and_land.secrets import log_handler
        DATA.mkdir(parents=True, exist_ok=True)
        if sys.stdout is None or sys.stderr is None:  # windowed build: no console
            from lock_and_land.secrets import console_stream
            con = console_stream(DATA / "console.log")  # redacted, rotated at 5 MB
            sys.stdout = sys.stdout or con
            sys.stderr = sys.stderr or con
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                            handlers=[log_handler(DATA / "lock-and-land.log")])
        logging.getLogger("httpx").setLevel(logging.WARNING)

    def run(self) -> int:
        try:
            return self._run()
        finally:
            if self._lock is not None:  # quitting ends the process (os._exit), which also releases it
                self._lock.release()
                self._lock = None

    def _single_instance(self, data: Path):
        """Take the one-app-per-data-folder lock (desktop/single.py). None: don't start (already running)."""
        from lock_and_land.desktop import ipc, single
        from lock_and_land.i18n import t
        lock = None if self.restarting else single.acquire(data)
        if lock is None and not self.restarting and _show_running(data):
            return None  # already running: it shows its window
        if lock is None:  # a restart, or an instance that is still quitting: wait until it has really exited
            lock = _wait_for_old(data, _restart_wait())
        if lock is not None and not ipc.running(data):
            return lock
        if lock is not None:
            lock.release()
        if not _show_running(data):  # it neither exits nor answers
            _fatal(t("{app} is still closing. Try again in a minute.", app=APP_NAME))
        return None

    def _run(self) -> int:
        os.environ["LOCK_AND_LAND_DESKTOP"] = "1"
        from lock_and_land import connections, secrets, sqldb
        from lock_and_land.config import DATA, FROZEN, HOME, load_config
        if not connections.finish_pending_erase():  # opened again right after Delete everything: finish it first
            from lock_and_land.i18n import t
            _fatal(t("{app} is still finishing Delete everything. Try again in a minute.", app=APP_NAME))
            return 2
        connections.ensure_home()
        self._logging()
        log.info("starting Lock & Land desktop, data folder %s", HOME)
        DATA.mkdir(parents=True, exist_ok=True)
        # First, before the database, a restore or the window channel: one app per data folder. A restart waits here
        # for the old instance to exit for real (a quit can take over 100 s while an email is being sent).
        self._lock = self._single_instance(DATA)
        if self._lock is None:
            return 0
        try:  # a backup restore asked for on the Configuration page, before anything opens the database
            from lock_and_land import backup
            backup.run_pending_restore()
        except Exception as e:
            log.exception("restore failed: %s", e)
        if FROZEN:
            try:
                sqldb.require()
            except RuntimeError as e:
                _fatal(str(e))
                return 2
        if secrets.backend_name().startswith("unavailable"):
            _fatal("No OS keychain is available, so Lock & Land can't store sign-ins safely.\n" + secrets.backend_name())
            return 2
        try:  # databases the key can't open: set aside, so the app starts instead of failing every time
            connections.fit_data_to_key()
        except Exception as e:
            log.exception("set aside unreadable data: %s", e)
        cfg = load_config()
        try:  # after an update: count this start, or hand over to a rollback (lock_and_land/updater_install.py)
            from lock_and_land import updater_install
            if updater_install.startup(cfg) == "exit":
                log.warning("update rollback started: exiting")
                return 0
        except Exception as e:
            log.exception("update start check: %s", e)
        first_run = not db_file(HOME / "data").exists()
        self._rename_leftovers()
        from lock_and_land.desktop.window import WindowManager
        self.win = WindowManager(DATA, enabled=(cfg.get("desktop") or {}).get("window", True) is not False)
        connections.RESTART_HOOK = self.restart
        connections.WINDOW_HOOK = self.win.open
        connections.QUIT_HOOK = self.quit
        connections.INSTALL_HOOK = self.install_update
        from lock_and_land.desktop import confirm
        confirm.WINDOW_PID = self.win.pid  # native boxes are owned by the window, so they open in front of it
        try:
            self._start_server()
        except OSError as e:
            _fatal(f"{APP_NAME} couldn't open its private window channel ({e}). Is it already running?")
            return 3
        self._start_workers()
        threading.Thread(target=self._heartbeat, name="heartbeat", daemon=True).start()
        threading.Thread(target=self._catch_up, name="catch-up", daemon=True).start()
        threading.Thread(target=self._watch, name="watch", daemon=True).start()
        threading.Thread(target=self._updates, name="updates", daemon=True).start()
        threading.Thread(target=self._update_health, name="update-health", daemon=True).start()
        threading.Thread(target=self._warm_hardware, name="hardware", daemon=True).start()
        threading.Thread(target=self._start_ollama, name="ollama-start", daemon=True).start()
        threading.Thread(target=self._watch_prefs, name="watch-prefs", daemon=True).start()
        from lock_and_land import criteria
        if not criteria.done():
            threading.Timer(1.0, lambda: self.win.open("/setup")).start()  # ask for job criteria once
        elif first_run or connections.needs_attention() or self.restarting:
            threading.Timer(1.0, lambda: self.win.open("/connections")).start()
        elif not self.quiet:
            threading.Timer(1.0, lambda: self.win.open("/")).start()
        return self._tray()

    def _rename_leftovers(self) -> None:
        """legacy.py: the start-at-login and Claude Desktop entries (they name the program's path) and, once the
        data folder has moved, the keychain entries (checked against the database before the old ones go)."""
        from lock_and_land import connections, legacy
        legacy.early()
        try:
            names = connections.keychain_names()
            try:
                from lock_and_land import accounts
                names += [accounts.PREFIX + site for site in accounts.index()]
            except Exception as e:
                log.info("rename: saved sites: %s", e)

            def db_check():  # the database must open with the key as it now stands under the new name
                from lock_and_land import sqldb
                from lock_and_land.config import DATA
                db = db_file(DATA)
                if db.exists() and sqldb.enabled():
                    import keyring
                    key = legacy.get_new_secret(keyring, "DB_KEY")
                    if not key:
                        raise RuntimeError("no DB_KEY under the new name")
                    c = sqldb.sqlite.connect(str(db), timeout=10)
                    try:
                        sqldb._keyed(c, key)
                        c.execute("SELECT count(*) FROM sqlite_master").fetchone()
                    finally:
                        c.close()
            if legacy.move_keychain(names, db_check):
                from lock_and_land import secrets
                secrets.clear_cache()
        except Exception as e:
            log.warning("rename: keychain: %s", e)

    def _start_server(self) -> None:
        """No web server: the window reaches the pages through a private pipe/socket (desktop/ipc.py)."""
        from lock_and_land.config import DATA
        from lock_and_land.desktop import ipc
        from lock_and_land.review.app import app
        self.server = ipc.Server(DATA, app, on_show=self.win.open)
        from lock_and_land import assistant_link  # off unless you turned it on (Configuration > AI assistants)
        assistant_link.attach()

    def _start_workers(self) -> None:
        from lock_and_land.__main__ import start_workers
        try:
            self.consumers = start_workers()
        except Exception as e:
            log.exception("workers failed to start")
            _fatal(f"Background workers failed to start: {e}")

    def _warm_hardware(self) -> None:
        """Look at the hardware once in the background (up to a minute of probes on Windows), so the AI setup and
        the Report a problem preview find the answer ready."""
        if self.stop_evt.wait(20):  # after the start rush
            return
        try:
            from lock_and_land import hardware
            hardware.detect()
        except Exception as e:
            log.info("hardware check: %s", type(e).__name__)

    def _start_ollama(self) -> None:
        """At launch: a local Ollama that isn't running (closed by the last Quit, or never started) is started now,
        so letters and scores don't wait until you press Start Ollama (QA S7). Off with llm.ollama.autostart: false."""
        if self.stop_evt.wait(3):
            return
        try:
            from lock_and_land import llm, tasks
            from lock_and_land.config import load_config
            cfg = load_config()
            if not llm.reachable(cfg):
                tasks._autostart_ollama(cfg)
        except Exception as e:
            log.info("starting Ollama: %s", type(e).__name__)

    def _heartbeat(self) -> None:
        from lock_and_land.__main__ import beat
        while not self.stop_evt.is_set():
            try:
                beat()
            except OSError:
                pass
            self.stop_evt.wait(5)

    def _catch_up(self) -> None:
        """Run a fetch soon after start if the last one is older than the schedule (PC was off or asleep)."""
        from datetime import datetime, timedelta, timezone
        if self.stop_evt.wait(60):
            return
        def outbox():
            try:
                from lock_and_land import feedback
                from lock_and_land.config import load_config
                feedback.retry_outbox(load_config())  # reports written while offline
            except Exception as e:
                log.info("feedback outbox: %s", type(e).__name__)
        threading.Thread(target=outbox, name="feedback-outbox", daemon=True).start()  # never delays the fetch
        try:
            from lock_and_land import tasks
            from lock_and_land.db import DB
            runs = DB().last_runs(1)
            last = datetime.fromisoformat(runs[0]["finished_at"]) if runs else None
            if last is None or datetime.now(timezone.utc) - last > timedelta(hours=3):
                log.info("catch-up fetch (last run %s)", last)
                tasks.ingest_all()
        except Exception as e:
            log.warning("catch-up: %s", e)

    def _updates(self) -> None:
        """Ask the public repo once a day whether a newer version exists, and say so once per version.
        Nothing is downloaded or installed here (lock_and_land/updater.py)."""
        from lock_and_land import updater
        from lock_and_land.config import load_config
        if self.stop_evt.wait(120):
            return
        while not self.stop_evt.is_set():
            try:
                cfg = load_config()
                info = updater.check(cfg)
                self.update_ready = info.get("latest") if info.get("available") else None
                self.refresh_menu()
                updater.maybe_notify(cfg, info)
            except Exception as e:
                log.info("update check: %s", e)
            if self.stop_evt.wait(updater.next_wait()):
                return

    def _update_health(self) -> None:
        """Right after an update: once this version has stayed up and the database opens, the update is done."""
        from lock_and_land import updater_install
        if not updater_install.load_pending() or self.stop_evt.wait(updater_install.HEALTHY_AFTER):
            return
        try:
            from lock_and_land.config import load_config
            from lock_and_land.db import DB
            DB().last_runs(1)
            updater_install.mark_healthy(load_config())
        except Exception as e:
            log.error("update health check failed: %s", e)

    def install_update(self) -> None:
        """Install now (the second yes): checks and backup first, then the normal quit; the installer starts as the
        app exits and starts the new version when it is done. Raises if something is not right (nothing changes)."""
        from lock_and_land import updater_install
        from lock_and_land.config import load_config
        self._after_exit = updater_install.prepare(load_config())
        threading.Timer(0.5, lambda: self.quit(ask_ollama=False, install=False)).start()

    def _watch(self) -> None:
        """Keep the tray icon colour current: amber = a sign-in needs you, grey = paused."""
        from lock_and_land import connections
        while not self.stop_evt.is_set():
            try:
                need = connections.needs_attention()
                self._set_state(need)
            except Exception as e:
                log.debug("watch: %s", e)
            self.stop_evt.wait(120)

    def _watch_prefs(self) -> None:
        """The window saves the language, light/dark and the close choice in window/prefs.json from its own process:
        when that file changes, rebuild the tray menu so its texts and ticks match (Windows and macOS only build the
        menu when asked)."""
        from lock_and_land.config import DATA
        f = DATA / "window" / "prefs.json"

        def stamp():
            try:
                st = f.stat()
                return st.st_mtime_ns, st.st_size
            except OSError:
                return None
        last = stamp()
        while not self.stop_evt.wait(1):
            now = stamp()
            if now != last:
                last = now
                self.refresh_menu()

    # ---------- tray ----------
    def refresh_menu(self) -> None:
        """Rebuild the tray menu now (after the language, theme or close choice changed outside the tray).
        macOS: AppKit menus may only be touched on the main thread, so the rebuild is posted there."""
        icon = self.icon
        if not icon:
            return
        try:
            if sys.platform == "darwin" and threading.current_thread() is not threading.main_thread():
                from PyObjCTools import AppHelper
                AppHelper.callAfter(icon.update_menu)
            else:
                icon.update_menu()
        except Exception as e:
            log.debug("tray menu: %s", e)

    def _state(self, need: list[str] | None = None) -> str:
        from lock_and_land.tasks import paused
        if paused():
            return "paused"
        return "attention" if need else "ok"

    def _set_state(self, need: list[str] | None = None) -> None:
        """need: what needs you now; None keeps the last check's answer (Pause / Resume in the tray)."""
        if need is not None:
            self._need = list(need)
        if not self.icon:
            return
        from lock_and_land.desktop.icon import image
        from lock_and_land.i18n import t
        need = self._need
        st = self._state(need)
        self.icon.icon = image(64, st)
        if st == "paused":
            self.icon.title = t("{app} (paused)", app=APP_NAME)
        elif st == "attention":
            self.icon.title = t("{app}: sign-in needed ({what})", app=APP_NAME, what=", ".join(_need_name(n) for n in need))
        else:
            self.icon.title = APP_NAME

    def _tray(self) -> int:
        try:
            import pystray
        except Exception as e:  # no tray support (e.g. headless Linux): keep running until Ctrl+C
            log.warning("no tray (%s); running headless", e)
            try:
                while True:
                    time.sleep(3600)
            except KeyboardInterrupt:
                self.quit(ask_ollama=False, wait=True)
            return 0
        from lock_and_land.desktop import autostart
        from lock_and_land.desktop.icon import image
        from lock_and_land.tasks import PAUSE, paused

        def open_url(path: str):
            return lambda *_: self.win.open(path)

        def fetch_now(*_):
            from lock_and_land import tasks
            from lock_and_land.i18n import t
            if paused():  # a paused app fetches nothing: say so instead of promising new jobs
                self._notify(t("Background work is paused"), t("Untick Pause background work in the tray menu to fetch jobs."))
                return
            tasks.ingest_all()  # enqueue on the main queue
            self._notify(t("Fetching jobs now"), t("New jobs appear in the review page as they are scored."))

        def toggle_pause(*_):
            toggle_pause_file(PAUSE, paused)
            self._set_state()  # Resume goes back to amber if a sign-in still needs you

        def toggle_login(*_):
            autostart.disable() if autostart.enabled() else autostart.enable()

        def open_folder(*_):
            from lock_and_land.config import HOME
            _open_path(HOME)

        def open_log(*_):
            from lock_and_land.config import DATA
            _open_path(DATA / "lock-and-land.log")

        from lock_and_land import i18n

        def tr(text: str):
            return lambda _item: i18n.t(text)  # pystray asks again each time the menu opens

        def set_lang(code: str):
            def go(*_):
                i18n.set_lang(code)
                self.win.reload()  # an open window shows the new language straight away
            return go

        from lock_and_land.desktop.window import CLOSE_KEY, close_action, write_pref

        def set_close(value: str | None):
            def go(*_):
                from lock_and_land.config import DATA
                write_pref(DATA, CLOSE_KEY, value)
            return go

        def close_is(value: str | None):
            def check(_i):
                from lock_and_land.config import DATA
                return close_action(DATA) == value
            return check

        menu = pystray.Menu(
            pystray.MenuItem(lambda _i: i18n.t("Open {app}", app=APP_NAME), open_url("/"), default=True),
            pystray.MenuItem(tr("Configuration and sign-in"), open_url("/connections")),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(tr("Fetch jobs now"), fetch_now),
            pystray.MenuItem(tr("Pause background work"), toggle_pause, checked=lambda _: paused()),
            pystray.MenuItem(tr("Start at login"), toggle_login, checked=lambda _: autostart.enabled()),
            pystray.MenuItem(tr("Dark mode"), lambda *_: self.win.toggle_theme(), checked=lambda _: self.win.dark()),
            pystray.MenuItem("Language / Idioma", pystray.Menu(
                *(pystray.MenuItem(i18n.NAMES[c], set_lang(c), radio=True, checked=lambda _i, c=c: i18n.lang() == c)
                  for c in i18n.LANGS))),
            pystray.MenuItem(tr("When I close the window"), pystray.Menu(
                pystray.MenuItem(tr("Ask me"), set_close(None), radio=True, checked=close_is(None)),
                pystray.MenuItem(tr("Minimise to tray"), set_close("tray"), radio=True, checked=close_is("tray")),
                pystray.MenuItem(tr("Quit"), set_close("quit"), radio=True, checked=close_is("quit")))),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(tr("Open data folder"), open_folder),
            pystray.MenuItem(tr("Open log"), open_log),
            pystray.MenuItem(tr("Report a problem"), open_url("/report")),
            pystray.MenuItem(lambda _i: i18n.t("Update to {version} available", version=self.update_ready or ""),
                             open_url("/connections#updates"), visible=lambda _i: bool(self.update_ready)),
            pystray.MenuItem(lambda _i: i18n.t("Quit {app}", app=APP_NAME), lambda *_: self.quit()),
        )
        self.icon = pystray.Icon("lock-and-land", image(64, self._state()), APP_NAME, menu)
        log.info("tray: %s", type(self.icon).__module__)  # Linux: appindicator, gtk or xorg (no menu on xorg)
        from lock_and_land import connections
        connections.MENU_HOOK = self.refresh_menu
        self.icon.run()
        return 0

    def _notify(self, title: str, body: str) -> None:
        from lock_and_land import notify
        notify.toast(title, body)

    def restart(self) -> None:
        """Start a fresh instance (it waits for this one to exit), then quit."""
        import subprocess
        from lock_and_land.hostenv import clean_env, launcher
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
        # Linux AppImage: the AppImage file, in its own session, since this copy's mount goes away when it quits
        subprocess.Popen([*launcher(), "--restart"], creationflags=flags, close_fds=True, env=clean_env(),
                         start_new_session=sys.platform.startswith("linux"))
        threading.Timer(0.5, lambda: self.quit(ask_ollama=False, install=False)).start()  # a restart never closes Ollama

    def quit(self, ask_ollama: bool = True, wait: bool = False, install: bool = True) -> None:
        """Quit: stop all background work, show a Stopping countdown if it takes a while, then force-close.

        1. If a local Ollama is running, ask whether to close it too (No = keep it, just free the graphics memory).
        2. Stop now: the shared stop flag ends letter streaming, fetching and batches within a second or two, and
           the queues take no new tasks. Jobs left half-done go back to their queue for next time.
        3. Anything still running after GRACE seconds (a non-streamed Ollama reply, a slow job board) is cut off:
           the process exits, which also drops its connections, so Ollama stops that generation. An email being
           sent always finishes first. Quit now on the Stopping window skips the rest of the countdown.
        """
        with self._quit_lock:
            if self._quitting:  # a second Quit while stopping: show the countdown again
                if self.win and self._countdown:
                    self.win.open("/stopping")
                return
            self._quitting = True
        self._install_on_quit = install
        if wait:
            self._shutdown(ask_ollama)
        else:
            threading.Thread(target=self._shutdown, args=(ask_ollama,), name="quit", daemon=True).start()

    GRACE = QUIT_GRACE
    OLLAMA_ASK_S = 45  # unanswered "Close Ollama too?" = No; the box now opens in front, so this is rarely reached (QA S8)
    SHOW_AFTER = 1.5  # most quits are done by then: only show the Stopping window when they aren't

    def _busy(self) -> bool:
        from lock_and_land import shutdown
        return bool(shutdown.running())

    def _shutdown(self, ask_ollama: bool) -> None:
        """Whatever fails or raises on the way, the process always ends: Quit must never leave a half-closed app."""
        try:
            self._stop_all(ask_ollama)
        except BaseException as e:  # noqa: BLE001 (even an unexpected error must not keep the app running)
            log.exception("quitting: %s; closing anyway", type(e).__name__)
        finally:
            if self.icon:
                try:
                    self.icon.stop()
                except Exception as e:
                    log.warning("tray icon: %s", e)
            self._exit(0)

    def _step(self, what: str, fn) -> None:
        """One closing step: an error is logged and the next step still runs."""
        try:
            fn()
        except Exception as e:
            log.warning("quitting: %s failed (%s: %s)", what, type(e).__name__, e)

    def _stop_all(self, ask_ollama: bool) -> None:
        from lock_and_land import connections, shutdown
        from lock_and_land.i18n import t
        log.info("quitting")
        self._prepare_install_on_quit()
        close_ollama = False
        if ask_ollama:
            try:
                close_ollama = self._ask_close_ollama()
            except Exception as e:  # no answer counts as No: keep Ollama running
                log.warning("close Ollama question: %s", e)
        shutdown.STOP.set()
        self.stop_evt.set()
        for c in self.consumers:
            try:
                c.stop(graceful=False)  # only sets the consumer's stop flag: never waits here
            except Exception as e:
                log.warning("stopping worker: %s", e)
        cd = self._countdown = shutdown.Countdown(self.GRACE)
        connections.QUIT_NOW_HOOK = cd.quit_now
        connections.QUIT_STATUS = lambda: {"remaining": cd.remaining(), "sending": shutdown.sends_in_progress()}
        try:  # a normal quit or restart right after an update is not a failed start (only crashes count)
            from lock_and_land import updater_install
            updater_install.clean_exit()
        except Exception as e:
            log.warning("update start count: %s", e)
        shown = False
        while True:
            busy, sends = self._busy(), shutdown.sends_in_progress()
            if cd.over(busy, sends):
                break
            if not shown and cd.clock() - cd.start >= self.SHOW_AFTER:
                shown = True
                self._show_stopping()
            if self.icon:
                self.icon.title = t("Stopping… {secs} s", secs=cd.remaining())
            time.sleep(0.25)
        forced = self._busy()
        if forced:
            log.warning("still running after %.0f s (%s): closing anyway", self.GRACE, ", ".join(shutdown.running()))
        from lock_and_land import assistant_link
        self._step("closing the assistant link", assistant_link.stop)
        self._step("freeing the AI's memory", lambda: self._release_ai(close_ollama))
        if self.win:
            self._step("closing the window", self.win.close)
        if self.server:
            self._step("closing the window channel", self.server.close)
        log.info("stopped%s", " (forced)" if forced else "")
        if self._after_exit:
            try:
                from lock_and_land import updater_install
                updater_install.spawn(self._after_exit)
                log.info("update installer started")
            except Exception as e:
                log.error("could not start the update installer: %s", e)

    def _prepare_install_on_quit(self) -> None:
        """"Install when I quit": a plain quit (not a restart) installs the downloaded update."""
        if self._after_exit or not self._install_on_quit:
            return
        try:
            from lock_and_land import updater, updater_install
            from lock_and_land.config import load_config
            if updater.load_state().get("install_on_quit") and updater_install.ready():
                self._after_exit = updater_install.prepare(load_config())
        except Exception as e:
            log.warning("install on quit skipped: %s", e)

    @staticmethod
    def _exit(code: int) -> None:
        """Threads still running (a reply from Ollama, a job board) would keep the process alive, and Python waits
        for fetch threads at exit: end the process for real. Tests replace this."""
        time.sleep(0.5)  # let the tray remove its icon
        logging.shutdown()
        os._exit(code)

    def _show_stopping(self) -> None:
        if self.win:
            try:
                self.win.open("/stopping")
            except Exception as e:
                log.debug("stopping window: %s", e)

    def _ollama_host(self) -> str:
        from lock_and_land import llm
        from lock_and_land.config import load_config
        try:
            return llm.host(load_config())
        except Exception:
            return "http://127.0.0.1:11434"

    def _ask_close_ollama(self) -> bool:
        """Only when a local Ollama is running. No (or no answer) keeps Ollama running."""
        from lock_and_land import hardware
        from lock_and_land.desktop import confirm
        from lock_and_land.i18n import t
        if not hardware.ollama_running(self._ollama_host()):
            return False
        return confirm.choose(t("Close Ollama too?"),
                              t("Ollama runs the local AI. Closing it frees your graphics card's memory, but other apps that use Ollama stop working until it starts again. Choose No to keep it running: Lock & Land still frees the memory its models use."),  # noqa: E501
                              yes=t("Yes"), no=t("No"), timeout_s=self.OLLAMA_ASK_S)

    def _release_ai(self, close_ollama: bool) -> None:
        """Close Ollama, or ask it to free the models' memory (quick: a local call to an idle Ollama)."""
        from lock_and_land import hardware
        host = self._ollama_host()
        if not hardware.is_local(host):
            return
        if close_ollama:
            log.info("closing Ollama: %s", hardware.stop_ollama())
            return
        if not self._busy():  # a reply still being generated would hold the release up: it ends when we exit
            hardware.release_models(host, 2)


def _need_name(key: str) -> str:
    """A readable name for something that needs you (connections.needs_attention keys), for the tray tooltip."""
    from lock_and_land import connections
    from lock_and_land.i18n import t
    names = {"gmail": "Gmail", "db": t("database"), "facts": t("your facts profile"), "cv": t("your CV"),
             "ai": t("Local AI"), "criteria": t("job criteria"), "import": t("import your old data")}
    if key in names:
        return names[key]
    return (connections.SOURCES.get(key) or {}).get("name") or key


def _open_path(p: Path) -> None:
    import subprocess
    if sys.platform == "win32":
        os.startfile(str(p))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(p)])
    else:
        subprocess.Popen(["xdg-open", str(p)])


if __name__ == "__main__":
    sys.exit(main())
