"""jobhunter desktop app: one process with a tray icon, the review page and the background queues.

    jobhunter.exe                 start the tray app (what the Start menu / login item runs)
    jobhunter.exe <command> ...   any CLI command, e.g. `jobhunter.exe doctor`, `jobhunter.exe gmail-auth`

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

from jobhunter.branding import APP_NAME

log = logging.getLogger("jobhunter.desktop")


def _cli(argv: list[str]) -> int:
    from jobhunter.__main__ import main as cli
    return cli(argv)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    argv = [a for a in argv if not a.startswith("-psn_")]  # macOS Finder adds a process serial number
    if argv and argv[0] == "--window" and len(argv) >= 3:  # the app window (started by the tray)
        from jobhunter.desktop import window
        return window.run(argv[1], argv[2])
    if argv and argv[0] == "--window-selftest":  # opens a real window on a throwaway data folder
        if not os.environ.get("JOBHUNTER_HOME"):
            import tempfile
            os.environ["JOBHUNTER_HOME"] = tempfile.mkdtemp(prefix="lockandland-selftest-")
        from jobhunter.desktop import window
        return window.selftest(argv[1] if len(argv) > 1 else None)
    if argv and argv[0] == "--window-check":
        from jobhunter.desktop import window
        return window.check()
    if argv and argv[0] not in ("--tray", "--restart"):
        return _cli(argv)
    if argv and argv[0] == "--restart":
        time.sleep(1.5)  # let the old instance release the port and its files
    from jobhunter.desktop import move
    if not os.environ.get("JOBHUNTER_HOME"):
        move.run_pending()  # a data-folder change requested on the Configuration page (before HOME is fixed)
    return Tray(restarting=bool(argv and argv[0] == "--restart"), quiet=bool(argv and argv[0] == "--tray")).run()


def _show_running(data_dir: Path) -> bool:
    """A second start: ask the running app (over its private channel) to show its window."""
    from jobhunter.desktop import ipc
    try:
        return bool(ipc.call(data_dir, {"op": "show", "path": "/"}).get("ok"))
    except Exception:
        return False


def _fatal(msg: str) -> None:
    """Show a blocking error without a console (Windows message box / macOS dialog)."""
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
        self.update_ready: str | None = None  # a newer version found by the daily update check
        self._after_exit: list[str] | None = None  # the update installer to start as the app exits
        self._install_on_quit = True

    # ---------- setup ----------
    def _logging(self) -> None:
        from jobhunter.config import DATA
        from jobhunter.secrets import log_handler
        DATA.mkdir(parents=True, exist_ok=True)
        if sys.stdout is None or sys.stderr is None:  # windowed build: no console
            con = open(DATA / "console.log", "a", encoding="utf-8", buffering=1)
            sys.stdout = sys.stdout or con
            sys.stderr = sys.stderr or con
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                            handlers=[log_handler(DATA / "jobhunter.log")])
        logging.getLogger("httpx").setLevel(logging.WARNING)

    def run(self) -> int:
        os.environ["JOBHUNTER_DESKTOP"] = "1"
        from jobhunter import connections, secrets, sqldb
        from jobhunter.config import FROZEN, HOME, load_config
        connections.ensure_home()
        self._logging()
        log.info("starting jobhunter desktop, data folder %s", HOME)
        try:  # a backup restore asked for on the Configuration page, before anything opens the database
            from jobhunter import backup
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
        cfg = load_config()
        from jobhunter.config import DATA
        from jobhunter.desktop import ipc
        for _ in range(40 if self.restarting else 0):  # restart: wait for the old instance to stop
            if not ipc.running(DATA):
                break
            time.sleep(0.5)
        if ipc.running(DATA):  # already running: ask it to show its window
            _show_running(DATA)
            return 0
        try:  # after an update: count this start, or hand over to a rollback (jobhunter/updater_install.py)
            from jobhunter import updater_install
            if updater_install.startup(cfg) == "exit":
                log.warning("update rollback started: exiting")
                return 0
        except Exception as e:
            log.exception("update start check: %s", e)
        first_run = not (HOME / "data" / "jobhunter.db").exists()
        from jobhunter.desktop.window import WindowManager
        self.win = WindowManager(DATA, enabled=(cfg.get("desktop") or {}).get("window", True) is not False)
        connections.RESTART_HOOK = self.restart
        connections.WINDOW_HOOK = self.win.open
        connections.QUIT_HOOK = self.quit
        connections.INSTALL_HOOK = self.install_update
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
        from jobhunter import criteria
        if not criteria.done():
            threading.Timer(1.0, lambda: self.win.open("/setup")).start()  # ask for job criteria once
        elif first_run or connections.needs_attention() or self.restarting:
            threading.Timer(1.0, lambda: self.win.open("/connections")).start()
        elif not self.quiet:
            threading.Timer(1.0, lambda: self.win.open("/")).start()
        return self._tray()

    def _start_server(self) -> None:
        """No web server: the window reaches the pages through a private pipe/socket (desktop/ipc.py)."""
        from jobhunter.config import DATA
        from jobhunter.desktop import ipc
        from jobhunter.review.app import app
        self.server = ipc.Server(DATA, app, on_show=self.win.open)

    def _start_workers(self) -> None:
        from jobhunter.__main__ import start_workers
        try:
            self.consumers = start_workers()
        except Exception as e:
            log.exception("workers failed to start")
            _fatal(f"Background workers failed to start: {e}")

    def _heartbeat(self) -> None:
        from jobhunter.__main__ import beat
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
                from jobhunter import feedback
                from jobhunter.config import load_config
                feedback.retry_outbox(load_config())  # reports written while offline
            except Exception as e:
                log.info("feedback outbox: %s", type(e).__name__)
        threading.Thread(target=outbox, name="feedback-outbox", daemon=True).start()  # never delays the fetch
        try:
            from jobhunter import tasks
            from jobhunter.db import DB
            runs = DB().last_runs(1)
            last = datetime.fromisoformat(runs[0]["finished_at"]) if runs else None
            if last is None or datetime.now(timezone.utc) - last > timedelta(hours=3):
                log.info("catch-up fetch (last run %s)", last)
                tasks.ingest_all()
        except Exception as e:
            log.warning("catch-up: %s", e)

    def _updates(self) -> None:
        """Ask the public repo once a day whether a newer version exists, and say so once per version.
        Nothing is downloaded or installed here (jobhunter/updater.py)."""
        from jobhunter import updater
        from jobhunter.config import load_config
        if self.stop_evt.wait(120):
            return
        while not self.stop_evt.is_set():
            try:
                cfg = load_config()
                info = updater.check(cfg)
                self.update_ready = info.get("latest") if info.get("available") else None
                if self.icon:
                    self.icon.update_menu()
                updater.maybe_notify(cfg, info)
            except Exception as e:
                log.info("update check: %s", e)
            if self.stop_evt.wait(updater.next_wait()):
                return

    def _update_health(self) -> None:
        """Right after an update: once this version has stayed up and the database opens, the update is done."""
        from jobhunter import updater_install
        if not updater_install.load_pending() or self.stop_evt.wait(updater_install.HEALTHY_AFTER):
            return
        try:
            from jobhunter.config import load_config
            from jobhunter.db import DB
            DB().last_runs(1)
            updater_install.mark_healthy(load_config())
        except Exception as e:
            log.error("update health check failed: %s", e)

    def install_update(self) -> None:
        """Install now (the second yes): checks and backup first, then the normal quit; the installer starts as the
        app exits and starts the new version when it is done. Raises if something is not right (nothing changes)."""
        from jobhunter import updater_install
        from jobhunter.config import load_config
        self._after_exit = updater_install.prepare(load_config())
        threading.Timer(0.5, lambda: self.quit(ask_ollama=False, install=False)).start()

    def _watch(self) -> None:
        """Keep the tray icon colour current: amber = a sign-in needs you, grey = paused."""
        from jobhunter import connections
        while not self.stop_evt.is_set():
            try:
                need = connections.needs_attention()
                self._set_state(need)
            except Exception as e:
                log.debug("watch: %s", e)
            self.stop_evt.wait(120)

    # ---------- tray ----------
    def _state(self, need: list[str] | None = None) -> str:
        from jobhunter.tasks import paused
        if paused():
            return "paused"
        return "attention" if need else "ok"

    def _set_state(self, need: list[str]) -> None:
        if not self.icon:
            return
        from jobhunter.desktop.icon import image
        st = self._state(need)
        self.icon.icon = image(64, st)
        self.icon.title = {"ok": APP_NAME, "paused": f"{APP_NAME} (paused)",
                           "attention": f"{APP_NAME}: sign-in needed (" + ", ".join(need) + ")"}[st]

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
        from jobhunter.desktop import autostart
        from jobhunter.desktop.icon import image
        from jobhunter.tasks import PAUSE, paused

        def open_url(path: str):
            return lambda *_: self.win.open(path)

        def fetch_now(*_):
            from jobhunter import tasks
            tasks.ingest_all()  # enqueue on the main queue
            from jobhunter.i18n import t
            self._notify(t("Fetching jobs now"), t("New jobs appear in the review page as they are scored."))

        def toggle_pause(*_):
            if paused():
                PAUSE.unlink(missing_ok=True)
            else:
                PAUSE.write_text(time.strftime("%Y-%m-%d %H:%M"), encoding="utf-8")
            self._set_state([])

        def toggle_login(*_):
            autostart.disable() if autostart.enabled() else autostart.enable()

        def open_folder(*_):
            from jobhunter.config import HOME
            _open_path(HOME)

        def open_log(*_):
            from jobhunter.config import DATA
            _open_path(DATA / "jobhunter.log")

        from jobhunter import i18n

        def tr(text: str):
            return lambda _item: i18n.t(text)  # pystray asks again each time the menu opens

        def set_lang(code: str):
            def go(*_):
                i18n.set_lang(code)
                self.win.reload()  # an open window shows the new language straight away
            return go

        from jobhunter.desktop.window import CLOSE_KEY, close_action, write_pref

        def set_close(value: str | None):
            def go(*_):
                from jobhunter.config import DATA
                write_pref(DATA, CLOSE_KEY, value)
            return go

        def close_is(value: str | None):
            def check(_i):
                from jobhunter.config import DATA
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
        self.icon = pystray.Icon("jobhunter", image(64, self._state()), APP_NAME, menu)
        self.icon.run()
        return 0

    def _notify(self, title: str, body: str) -> None:
        from jobhunter import notify
        notify.toast(title, body)

    def restart(self) -> None:
        """Start a fresh instance (it waits for this one to exit), then quit."""
        import subprocess
        from jobhunter.config import FROZEN
        cmd = [sys.executable, "--restart"] if FROZEN else [sys.executable, "-m", "jobhunter.desktop", "--restart"]
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
        subprocess.Popen(cmd, creationflags=flags, close_fds=True)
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

    GRACE = 10.0  # seconds background work gets to stop on its own before it is cut off
    SHOW_AFTER = 1.5  # most quits are done by then: only show the Stopping window when they aren't

    def _busy(self) -> bool:
        from jobhunter import shutdown
        return bool(shutdown.running())

    def _shutdown(self, ask_ollama: bool) -> None:
        from jobhunter import connections, shutdown
        from jobhunter.i18n import t
        log.info("quitting")
        self._prepare_install_on_quit()
        close_ollama = self._ask_close_ollama() if ask_ollama else False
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
        self._release_ai(close_ollama)
        if self.win:
            self.win.close()
        if self.server:
            self.server.close()
        log.info("stopped%s", " (forced)" if forced else "")
        if self._after_exit:
            try:
                from jobhunter import updater_install
                updater_install.spawn(self._after_exit)
                log.info("update installer started")
            except Exception as e:
                log.error("could not start the update installer: %s", e)
        if self.icon:
            self.icon.stop()
        self._exit(0)

    def _prepare_install_on_quit(self) -> None:
        """"Install when I quit": a plain quit (not a restart) installs the downloaded update."""
        if self._after_exit or not self._install_on_quit:
            return
        try:
            from jobhunter import updater, updater_install
            from jobhunter.config import load_config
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
        from jobhunter import llm
        from jobhunter.config import load_config
        try:
            return llm.host(load_config())
        except Exception:
            return "http://127.0.0.1:11434"

    def _ask_close_ollama(self) -> bool:
        """Only when a local Ollama is running. No (or no answer) keeps Ollama running."""
        from jobhunter import hardware
        from jobhunter.desktop import confirm
        from jobhunter.i18n import t
        if not hardware.ollama_running(self._ollama_host()):
            return False
        return confirm.choose(t("Close Ollama too?"),
                              t("Ollama runs the local AI. Closing it frees your graphics card's memory, but other apps that use Ollama stop working until it starts again. Choose No to keep it running: Lock & Land still frees the memory its models use."),  # noqa: E501
                              yes=t("Yes"), no=t("No"))

    def _release_ai(self, close_ollama: bool) -> None:
        """Close Ollama, or ask it to free the models' memory (quick: a local call to an idle Ollama)."""
        from jobhunter import hardware
        host = self._ollama_host()
        if not hardware.is_local(host):
            return
        if close_ollama:
            log.info("closing Ollama: %s", hardware.stop_ollama())
            return
        if not self._busy():  # a reply still being generated would hold the release up: it ends when we exit
            hardware.release_models(host, 2)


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
