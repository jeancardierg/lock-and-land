"""Linux AppImage: the self-update swaps the AppImage file in place (lock_and_land/updater_install.py), and the app starts
itself and other programs from outside its temporary mount (lock_and_land/hostenv.py). No network, no real AppImage: a
fake session serves the files, spawn() is recorded, and the swap script runs for real on small fake files."""
import hashlib
import os
import subprocess
import sys
from pathlib import Path

import pytest

from lock_and_land import backup, hostenv, updater
from lock_and_land import updater_install as U
from tests.test_updater import PUB, Resp, Session, manifest, sig

ELF = b"\x7fELF\x02\x01\x01\x00AI\x02" + b"\x00" * 5   # ELF header with the AppImage type 2 mark at byte 8
NEW = ELF + b"new appimage " * 100
OLD = ELF + b"old appimage " * 90
DL = f"https://github.com/{updater.REPO}/releases/download/"
CFG = {"updates": {"channel": "stable", "mode": "ask"}}


def h(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def mf(version, data):
    name = f"LockAndLand-{version}-x86_64.AppImage"
    return manifest(version, files={"linux-x64": {"name": name, "size": len(data), "sha256": h(data)}})


NEW_M, OLD_M = mf("0.9.0", NEW), mf("0.5.4", OLD)


def routes(new=NEW):
    return {updater.STABLE_URL: Resp(200, NEW_M), updater.STABLE_URL + ".sig": Resp(200, sig(NEW_M)),
            DL + "v0.9.0/LockAndLand-0.9.0-x86_64.AppImage": Resp(200, new),
            DL + "v0.5.4/" + updater.MANIFEST: Resp(200, OLD_M), DL + "v0.5.4/" + updater.SIGNATURE: Resp(200, sig(OLD_M))}


@pytest.fixture
def linux(monkeypatch, tmp_path):
    """An AppImage of 0.5.4 in ~/Applications (a tmp folder); spawn() recorded."""
    import shutil
    app = tmp_path / "Applications" / "LockAndLand.AppImage"
    app.parent.mkdir()
    app.write_bytes(OLD)
    app.chmod(0o755)
    monkeypatch.setattr(hostenv, "LINUX", True)  # the tests also run on the Windows CI runner
    monkeypatch.setattr(updater, "PUBLIC_KEYS", [PUB])
    monkeypatch.setattr(updater, "__version__", "0.5.4")
    monkeypatch.setenv("LOCK_AND_LAND_INSTALL_KIND", "appimage")
    monkeypatch.setenv("LOCK_AND_LAND_APPIMAGE", str(app))
    monkeypatch.setattr(updater, "platform_key", lambda: "linux-x64")
    monkeypatch.setattr(U, "is_windows", lambda: False)
    spawned = []
    monkeypatch.setattr(U, "spawn", lambda cmd: spawned.append(cmd))
    monkeypatch.setattr(backup, "daily", lambda force=False, path=None: {"health": {"ok": True}, "backup": "b.db"})
    monkeypatch.setattr(U, "_schema_version", lambda: 7)
    shutil.rmtree(U.updates_dir(), ignore_errors=True)
    updater._state_path().unlink(missing_ok=True)
    U.PROGRESS.clear()
    yield app, spawned
    shutil.rmtree(U.updates_dir(), ignore_errors=True)
    updater._state_path().unlink(missing_ok=True)


def downloaded(r=None):
    s = Session(r or routes())
    assert updater.check(CFG, session=s)["available"]
    U.download(CFG, session=s)
    return s


def test_appimage_can_update_itself(linux):
    app, _ = linux
    assert U.supported() and U.linux_note() == ""
    assert U.view_extra(CFG)["can_install"]


def test_appimage_without_write_access_offers_the_download_page(linux, monkeypatch):
    monkeypatch.setattr(U.os, "access", lambda p, mode: False)
    assert U.linux_note() == "linux_perm" and not U.supported()
    assert U.view_extra(CFG)["install_note"] == "linux_perm"


def test_not_an_appimage_install_is_not_supported(monkeypatch):
    monkeypatch.setenv("LOCK_AND_LAND_INSTALL_KIND", "linux-other")
    assert not U.supported()


def test_prepare_stages_the_new_appimage_and_swaps_at_exit(linux):
    app, _ = linux
    downloaded()
    cmd = U.prepare(CFG)
    staged = app.parent / ".LockAndLand.AppImage.new"
    assert staged.read_bytes() == NEW and os.access(staged, os.X_OK)
    assert cmd[:2] == ["/bin/sh", "-c"] and cmd[-3:] == [str(app), str(staged), str(app.parent / ".LockAndLand.AppImage.previous")]
    p = U.load_pending()
    assert p["platform"] == "linux" and p["from"] == "0.5.4" and p["to"] == "0.9.0"
    assert "rollback_installer" not in updater.load_state()  # the previous AppImage is kept instead


def test_prepare_refuses_a_download_that_is_not_an_appimage(linux):
    bad = b"#!/bin/sh\necho hi\n" * 50
    m = mf("0.9.0", bad)
    downloaded({**routes(new=bad), updater.STABLE_URL: Resp(200, m), updater.STABLE_URL + ".sig": Resp(200, sig(m))})
    with pytest.raises(U.InstallError, match="not an AppImage"):
        U.prepare(CFG)
    app, _ = linux
    assert not (app.parent / ".LockAndLand.AppImage.new").exists() and U.load_pending() is None


def test_prepare_refuses_a_file_changed_on_disk(linux):
    downloaded()
    Path(U.ready(CFG)["path"]).write_bytes(OLD)
    with pytest.raises(U.InstallError, match="changed"):
        U.prepare(CFG)


@pytest.mark.skipif(sys.platform == "win32", reason="runs the Linux sh swap script")
def test_swap_script_really_swaps_and_starts_the_new_file(tmp_path):
    """Run the actual script: the AppImage is replaced, the old one kept, the new one started; rollback; failure."""
    started = tmp_path / "started.txt"
    app, new, prev = tmp_path / "LL.AppImage", tmp_path / ".LL.AppImage.new", tmp_path / ".LL.AppImage.previous"

    def fake(path: Path, marker: str):  # an "AppImage" that records that it was started
        path.write_text(f"#!/bin/sh\necho {marker} >> '{started}'\n")
        path.chmod(0o755)
    fake(app, "old")
    fake(new, "new")
    gone_pid = "999999"  # a process that isn't running: no wait

    def run(cmd):
        cmd[4] = gone_pid
        rc = subprocess.run(cmd, timeout=30).returncode
        for _ in range(50):  # the script starts the app in the background
            if started.exists():
                break
            import time
            time.sleep(0.1)
        return rc
    assert run(U.linux_swap_cmd(str(app), str(new), str(prev))) == 0
    assert "new" in app.read_text() and "old" in prev.read_text() and not new.exists()
    assert started.read_text().split() == ["new"]
    started.unlink()
    failed = tmp_path / ".LL.AppImage.failed"
    assert run(U.linux_swap_cmd(str(app), str(prev), str(failed))) == 0   # rollback
    assert "old" in app.read_text() and "new" in failed.read_text()
    started.unlink()
    assert run(U.linux_swap_cmd(str(app), str(tmp_path / "missing"), str(tmp_path / "x"))) == 1
    assert "old" in app.read_text() and started.read_text().split() == ["old"]  # put back and started again


def test_rollback_checks_the_previous_appimage_against_the_signed_manifest(linux, monkeypatch):
    app, spawned = linux
    s = downloaded()
    U.prepare(CFG)
    prev = app.parent / ".LockAndLand.AppImage.previous"
    prev.write_bytes(OLD)  # what the swap script leaves behind
    app.write_bytes(NEW)
    monkeypatch.setattr(updater, "__version__", "0.9.0")
    for _ in range(3):
        result = U.startup(CFG, session=s)
    assert result == "exit" and spawned[-1][-3:] == [str(app), str(prev), str(app.parent / ".LockAndLand.AppImage.failed")]
    assert U.load_pending()["status"] == "rolled_back"


def test_rollback_refuses_a_previous_file_that_is_not_the_release(linux, monkeypatch):
    app, spawned = linux
    s = downloaded()
    U.prepare(CFG)
    (app.parent / ".LockAndLand.AppImage.previous").write_bytes(ELF + b"evil" * 10)
    U._save_pending({**U.load_pending(), "rollback": "/tmp/evil", "app": "/tmp/victim"})  # pending.json is not trusted
    monkeypatch.setattr(updater, "__version__", "0.9.0")
    for _ in range(3):
        result = U.startup(CFG, session=s)
    assert result == "" and spawned == [] and updater.load_state()["failed"]["manual"]


def test_healthy_start_cleans_up(linux, monkeypatch):
    app, _ = linux
    downloaded()
    U.prepare(CFG)
    prev = app.parent / ".LockAndLand.AppImage.previous"
    prev.write_bytes(OLD)
    monkeypatch.setattr(updater, "__version__", "0.9.0")
    assert U.mark_healthy(CFG)
    assert not prev.exists() and not list(U.updates_dir().glob("*"))
    assert updater.load_state()["updated"] == {**updater.load_state()["updated"], "from": "0.5.4", "to": "0.9.0"}


# ---------------- hostenv ----------------

def test_launcher_is_the_appimage_file(monkeypatch, tmp_path):
    monkeypatch.setattr(hostenv, "LINUX", True)
    monkeypatch.setenv("LOCK_AND_LAND_APPIMAGE", str(tmp_path / "LL.AppImage"))
    assert hostenv.launcher() == [str(tmp_path / "LL.AppImage")]
    monkeypatch.delenv("LOCK_AND_LAND_APPIMAGE")
    monkeypatch.delenv("APPIMAGE", raising=False)
    assert hostenv.launcher() == [sys.executable, "-m", "lock_and_land.desktop"]   # from source


def test_clean_env_drops_this_copys_variables(monkeypatch):
    monkeypatch.setattr(hostenv, "LINUX", True)
    for k in ("APPIMAGE", "APPDIR", "ARGV0", "OWD", "_PYI_ARCHIVE_FILE", "_PYI_PARENT_PROCESS_LEVEL"):
        monkeypatch.setenv(k, "x")
    env = hostenv.clean_env()
    assert not any(k in env for k in ("APPIMAGE", "APPDIR", "ARGV0", "OWD")) and not any(k.startswith("_PYI_") for k in env)
    assert env["PYINSTALLER_RESET_ENVIRONMENT"] == "1" and env["PATH"] == os.environ["PATH"]


def test_restore_library_path(monkeypatch):
    monkeypatch.setattr(hostenv, "LINUX", True)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/tmp/.mount_x/usr/lib/lock-and-land/_internal")
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/opt/mine")
    hostenv.restore_library_path()
    assert os.environ["LD_LIBRARY_PATH"] == "/opt/mine" and "LD_LIBRARY_PATH_ORIG" not in os.environ
    monkeypatch.setenv("LD_LIBRARY_PATH", "/tmp/.mount_x/usr/lib/lock-and-land/_internal")
    hostenv.restore_library_path()
    assert "LD_LIBRARY_PATH" not in os.environ


@pytest.mark.parametrize("argv,line", [
    (["/home/a/LL.AppImage", "--tray"], "/home/a/LL.AppImage --tray"),
    (["/home/a/My Apps/LL.AppImage", "--tray"], '"/home/a/My Apps/LL.AppImage" --tray'),
    (["/home/a/100%/x$y", "--tray"], '"/home/a/100%%/x\\\\$y" --tray'),
])
def test_desktop_exec_quoting(argv, line):
    assert hostenv.desktop_exec(argv) == line


def test_autostart_starts_the_appimage(monkeypatch, tmp_path):
    from lock_and_land.desktop import autostart
    monkeypatch.setattr(autostart.sys, "platform", "linux")
    monkeypatch.setattr(hostenv, "LINUX", True)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setenv("LOCK_AND_LAND_APPIMAGE", "/home/a/My Apps/LL.AppImage")   # a Linux path, also on Windows CI
    autostart.enable()
    text = (tmp_path / "autostart" / "lock-and-land.desktop").read_text()
    assert 'Exec="/home/a/My Apps/LL.AppImage" --tray' in text and autostart.enabled()
    autostart.disable()
    assert not autostart.enabled()


def test_install_hint_follows_the_package_manager(monkeypatch):
    import shutil
    monkeypatch.setattr(shutil, "which", lambda t: "/usr/bin/dnf" if t == "dnf" else None)
    assert "webkit2gtk4.1" in hostenv.install_hint()
    monkeypatch.setattr(shutil, "which", lambda t: None)
    assert hostenv.install_hint().startswith("sudo apt install gir1.2-webkit2-4.1")


def test_linux_notification_text_never_reaches_the_log(monkeypatch, caplog):
    import shutil
    from lock_and_land import notify
    calls = []
    monkeypatch.setattr(notify.sys, "platform", "linux")
    monkeypatch.setattr(shutil, "which", lambda t: "/usr/bin/notify-send" if t == "notify-send" else None)
    monkeypatch.setattr(subprocess, "run", lambda argv, **kw: calls.append(argv) or subprocess.CompletedProcess(argv, 0))
    assert notify.toast("-New job", "Engineer at Acme")
    assert calls[0][-3:] == ["--", "-New job", "Engineer at Acme"]   # a title starting with - is not an option
    assert "Acme" not in caplog.text


def test_mcp_apps_start_the_appimage_with_mcp(monkeypatch):
    """Claude Desktop must start the AppImage file (--mcp makes its AppRun start the helper), never the helper inside
    the temporary mount, which is gone once the app quits."""
    from lock_and_land import assistant_clients
    monkeypatch.setattr(hostenv, "LINUX", True)
    monkeypatch.setenv("LOCK_AND_LAND_APPIMAGE", "/home/a/Applications/LL.AppImage")
    e = assistant_clients.server_entry()
    assert e["command"].replace("\\", "/") == "/home/a/Applications/LL.AppImage" and e["args"] == ["--mcp"]
    assert "LOCK_AND_LAND_HOME" in e["env"]


def test_ipc_socket_in_the_users_runtime_folder(tmp_path, monkeypatch):
    """Review 10 Dec 2026, finding 7: not in the shared /tmp, where another account could take the name first."""
    from lock_and_land.desktop import ipc
    monkeypatch.setattr(ipc.sys, "platform", "linux")
    run = tmp_path / "run"
    run.mkdir()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(run))
    addr = ipc.address(tmp_path / "data")
    assert ipc.os.path.dirname(addr) == str(run) and ipc.os.path.basename(addr).startswith("lock-and-land-")
    monkeypatch.delenv("XDG_RUNTIME_DIR")
    assert ipc.os.path.dirname(ipc.address(tmp_path / "data")) == ipc.tempfile.gettempdir()
