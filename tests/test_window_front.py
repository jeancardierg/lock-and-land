"""The window comes to the front without ever touching pywebview's on_top from a helper thread on Windows.

On Windows that property set kept Python's GIL while Windows waited for the window's thread, which needed the GIL
for the page's first request: the window froze on "Loading…" (seen after the tray's Report a problem)."""
import threading
import time

import pytest

from lock_and_land.desktop import window


class FakeWin:
    def __init__(self, title="Lock & Land", hang=False):
        self.calls = []
        self._title = title
        self._hang = hang

    def restore(self):
        self.calls.append("restore")

    def show(self):
        self.calls.append("show")

    @property
    def on_top(self):
        return False

    @on_top.setter
    def on_top(self, v):
        self.calls.append(f"on_top={v}")

    def evaluate_js(self, code):
        if self._hang:
            threading.Event().wait()  # pywebview: the script's answer never comes
        return self._title


def test_windows_never_sets_on_top(monkeypatch):
    raised = []
    monkeypatch.setattr(window.sys, "platform", "win32")
    monkeypatch.setattr(window, "_hwnd", lambda w: 1234)
    monkeypatch.setattr(window, "_win_raise", raised.append)
    w = FakeWin()
    window._to_front(w)
    assert w.calls == ["show"]  # no blind restore: a maximised window stays maximised
    assert raised == [1234]


def test_windows_without_handle_still_shows(monkeypatch):
    monkeypatch.setattr(window.sys, "platform", "win32")
    monkeypatch.setattr(window, "_hwnd", lambda w: 0)
    monkeypatch.setattr(window, "_win_raise", lambda h: pytest.fail("no handle, nothing to raise"))
    w = FakeWin()
    window._to_front(w)
    assert w.calls == ["restore", "show"]


def test_macos_keeps_on_top_trick(monkeypatch):
    monkeypatch.setattr(window.sys, "platform", "darwin")
    monkeypatch.setattr(window.time, "sleep", lambda s: None)
    w = FakeWin()
    window._to_front(w)
    assert w.calls == ["restore", "show", "on_top=True", "on_top=False"]


def test_hwnd_reads_native_handle():
    class H:
        def ToInt64(self):
            return 777

    class N:
        Handle = H()

    w = FakeWin()
    w.native = N()
    assert window._hwnd(w) == 777
    assert window._hwnd(FakeWin()) == 0  # no native form yet


def test_js_times_out_instead_of_hanging():
    t0 = time.monotonic()
    with pytest.raises(TimeoutError):
        window._js(FakeWin(hang=True), "document.title", timeout=0.3)
    assert time.monotonic() - t0 < 2
    assert window._js(FakeWin(title="ok"), "document.title") == "ok"


def test_watcher_keeps_working_after_a_hung_script(tmp_path, monkeypatch):
    """A theme switch the page never answers must not stop the watcher from showing the next page."""
    monkeypatch.setattr(window, "_js", lambda win, code, timeout=5.0: (_ for _ in ()).throw(TimeoutError("x")))
    shown = []

    class B:
        def _navigate(self, path):
            shown.append(path)

    monkeypatch.setattr(window, "_to_front", lambda w: None)
    real_sleep = time.sleep
    monkeypatch.setattr(window.time, "sleep", lambda s: real_sleep(0.01))
    cmd = tmp_path / "window.cmd"
    threading.Thread(target=window._watch, args=(FakeWin(), B(), cmd), daemon=True).start()
    cmd.write_text('{"theme": "dark"}', encoding="utf-8")
    for _ in range(200):
        if not cmd.exists():
            break
        real_sleep(0.01)
    cmd.write_text('{"path": "/report"}', encoding="utf-8")
    for _ in range(200):
        if shown:
            break
        real_sleep(0.01)
    assert shown == ["/report"]


def test_watch_source_has_no_on_top_on_windows():
    import inspect
    assert "on_top" not in inspect.getsource(window._watch)
