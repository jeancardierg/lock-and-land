"""Leftovers removed: the vision model, the one-shot `run` command; Työmarkkinatori marked untested; saved site
passwords copied with the Windows clipboard-history flags."""
import ctypes
import inspect
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_no_vision_model_or_images_parameter_left():
    from lock_and_land import llm
    assert "vision" not in llm.DEFAULT_MODELS and "vision" not in llm.TASK_OPTIONS
    assert "images" not in inspect.signature(llm.chat).parameters
    assert "images" not in inspect.signature(llm.structured).parameters
    assert "vision" not in (ROOT / "config.example.yaml").read_text(encoding="utf-8")


def test_old_run_command_is_gone(capsys):
    from lock_and_land import __main__ as cli, pipeline
    assert not hasattr(pipeline, "run") and not hasattr(pipeline, "run_in_progress") and not hasattr(pipeline, "LOCK")
    with pytest.raises(SystemExit):
        cli.main(["run"])
    assert "invalid choice" in capsys.readouterr().err


def test_tyomarkkinatori_is_marked_not_yet_tested():
    from lock_and_land import connections
    assert [k for k, m in connections.SOURCES.items() if m.get("untested")] == ["tyomarkkinatori"]
    page = (ROOT / "lock_and_land" / "review" / "connections.html").read_text(encoding="utf-8")
    assert "${s.untested?' <small class=\"muted\">⟦not yet tested⟧</small>':''}" in page


class _Fn:
    def __init__(self, fn):
        self.fn, self.argtypes, self.restype = fn, None, None

    def __call__(self, *a):
        return self.fn(*a)


class _FakeWin:
    """kernel32 + user32 just far enough for _win_copy: records what lands on the clipboard."""

    def __init__(self):
        self.bufs, self.clip, self.names = {}, {}, {}
        self.GlobalAlloc = _Fn(self._alloc)
        self.GlobalLock = _Fn(lambda h: ctypes.addressof(self.bufs[h]))
        self.GlobalUnlock = _Fn(lambda h: 1)
        self.GlobalFree = _Fn(lambda h: 0)
        self.OpenClipboard = _Fn(lambda w: 1)
        self.CloseClipboard = _Fn(lambda: 1)
        self.EmptyClipboard = _Fn(lambda: self.clip.clear() or 1)
        self.SetClipboardData = _Fn(lambda fmt, h: self.clip.__setitem__(fmt, bytes(self.bufs[h])) or h)
        self.RegisterClipboardFormatW = _Fn(lambda n: self.names.setdefault(n, 0xC000 + len(self.names)))

    def _alloc(self, flags, n):
        h = len(self.bufs) + 1
        self.bufs[h] = ctypes.create_string_buffer(n)
        return h

    def named(self):
        return {n: self.clip.get(f) for n, f in self.names.items()}


@pytest.mark.parametrize("secret", [False, True])
def test_windows_copy_keeps_passwords_out_of_clipboard_history(monkeypatch, secret):
    from lock_and_land.desktop import window
    fake = _FakeWin()
    monkeypatch.setattr(ctypes, "WinDLL", lambda *a, **k: fake, raising=False)
    assert window._win_copy("Pässword-1", secret) is True
    assert fake.clip[13] == "Pässword-1\0".encode("utf-16-le")
    if secret:
        zero = (0).to_bytes(4, "little")
        assert fake.named() == {"ExcludeClipboardContentFromMonitorProcessing": zero,
                                "CanIncludeInClipboardHistory": zero, "CanUploadToCloudClipboard": zero}
    else:
        assert fake.named() == {}  # a letter stays in history as before


def test_bridge_passes_the_secret_flag_on_windows(monkeypatch):
    from lock_and_land.desktop import window
    seen = []
    monkeypatch.setattr(window.sys, "platform", "win32")
    monkeypatch.setattr(window, "_win_copy", lambda t, s=False: seen.append((t, s)) or True)
    b = window.Bridge(ROOT)
    assert b.copy("letter") and b.copy("pw", True)
    assert seen == [("letter", False), ("pw", True)]
    assert "window.llCopy=async(t,secret)=>" in window.SHIM and "secret?a.copy(s,true):a.copy(s)" in window.SHIM
