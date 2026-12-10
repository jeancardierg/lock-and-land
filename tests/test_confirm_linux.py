"""Linux: the native safety questions really ask (zenity or kdialog), and with neither installed they answer No."""
import subprocess

import pytest

from jobhunter.desktop import confirm


@pytest.fixture
def linux_desktop(monkeypatch):
    monkeypatch.setenv("JOBHUNTER_DESKTOP", "1")
    monkeypatch.setattr(confirm.sys, "platform", "linux")
    monkeypatch.setattr(confirm, "LINUX", True)


def _tools(monkeypatch, have):
    import shutil
    monkeypatch.setattr(shutil, "which", lambda t: f"/usr/bin/{t}" if t in have else None)


def _run(monkeypatch, code):
    calls = []

    def fake(argv, **kw):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, code, b"", b"")
    monkeypatch.setattr(confirm.subprocess, "run", fake)
    return calls


def test_no_dialog_program_means_no(linux_desktop, monkeypatch):
    _tools(monkeypatch, set())
    calls = _run(monkeypatch, 0)
    assert confirm.active()
    assert confirm.ask("Send this application by email?") is False
    assert confirm.choose("Close Ollama too?") is False
    assert calls == []


def test_require_names_what_to_install(linux_desktop, monkeypatch):
    from fastapi import HTTPException
    _tools(monkeypatch, set())
    with pytest.raises(HTTPException) as e:
        confirm.require("Show the recovery key?")
    assert e.value.status_code == 403 and "zenity" in e.value.detail


@pytest.mark.parametrize("code, ok", [(0, True), (1, False), (5, False)])
def test_zenity_yes_only_on_exit_0(linux_desktop, monkeypatch, code, ok):
    _tools(monkeypatch, {"zenity"})
    calls = _run(monkeypatch, code)
    assert confirm.ask("Send to <b>a&b</b>?") is ok
    argv = calls[0]
    assert argv[0] == "zenity" and "--question" in argv
    text = next(a for a in argv if a.startswith("--text="))
    assert "&lt;b&gt;a&amp;b&lt;/b&gt;" in text  # markup from an ad is shown, not applied


def test_kdialog_when_no_zenity(linux_desktop, monkeypatch):
    _tools(monkeypatch, {"kdialog"})
    calls = _run(monkeypatch, 0)
    assert confirm.ask("Send to <b>x</b>?") is True
    assert calls[0][0] == "kdialog" and "--warningyesno" in calls[0]
    assert not any("<b>" in a for a in calls[0])


def test_timeout_is_no(linux_desktop, monkeypatch):
    _tools(monkeypatch, {"zenity"})

    def slow(argv, **kw):
        raise subprocess.TimeoutExpired(argv, 1)
    monkeypatch.setattr(confirm.subprocess, "run", slow)
    assert confirm.ask("Restore this backup?") is False
