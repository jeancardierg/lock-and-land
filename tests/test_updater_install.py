"""Update install, phase 2 (lock_and_land/updater_install.py): download only what the signed manifest says, install only
after checks and a backup, count the new version's starts, roll back after two bad starts, clean up after a good one.
No network and no real installer: a fake session serves files and spawn() is recorded."""
import hashlib
import json
import sys
from pathlib import Path

import pytest

from lock_and_land import backup, shutdown, updater
from lock_and_land import updater_install as U
from tests.test_updater import PUB, Resp, Session, manifest, sig

NEW = b"new installer bytes " * 100
OLD = b"old installer bytes " * 90


def h(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def mf(version, data, name):
    return manifest(version, files={"windows-x64": {"name": name, "size": len(data), "sha256": h(data)}})


NEW_M = mf("0.9.0", NEW, "LockAndLand-setup-0.9.0.exe")
OLD_M = mf("0.5.4", OLD, "LockAndLand-setup-0.5.4.exe")
DL = f"https://github.com/{updater.REPO}/releases/download/"


def routes(new=NEW, old_manifest=True):
    r = {updater.STABLE_URL: Resp(200, NEW_M), updater.STABLE_URL + ".sig": Resp(200, sig(NEW_M)),
         DL + "v0.9.0/LockAndLand-setup-0.9.0.exe": Resp(200, new)}
    if old_manifest:
        r.update({DL + "v0.5.4/" + updater.MANIFEST: Resp(200, OLD_M),
                  DL + "v0.5.4/" + updater.SIGNATURE: Resp(200, sig(OLD_M)),
                  DL + "v0.5.4/LockAndLand-setup-0.5.4.exe": Resp(200, OLD)})
    return r


CFG = {"updates": {"channel": "stable", "mode": "ask"}}


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    import shutil
    monkeypatch.setattr(updater, "PUBLIC_KEYS", [PUB])
    monkeypatch.setattr(updater, "__version__", "0.5.4")
    monkeypatch.setenv("LOCK_AND_LAND_INSTALL_KIND", "installer")
    monkeypatch.setattr(updater, "platform_key", lambda: "windows-x64")
    monkeypatch.setattr(U, "supported", lambda: True)
    monkeypatch.setattr(U, "is_windows", lambda: True)  # these tests follow the Windows path; macOS has its own below
    spawned = []
    monkeypatch.setattr(U, "spawn", lambda cmd: spawned.append(cmd))
    monkeypatch.setattr(backup, "daily", lambda force=False, path=None: {"health": {"ok": True}, "backup": "lock-and-land-x.db"})
    monkeypatch.setattr(U, "_schema_version", lambda: 7)
    shutil.rmtree(U.updates_dir(), ignore_errors=True)
    updater._state_path().unlink(missing_ok=True)
    U.PROGRESS.clear()
    yield spawned
    shutil.rmtree(U.updates_dir(), ignore_errors=True)
    updater._state_path().unlink(missing_ok=True)


def offered(r=None):
    s = Session(r or routes())
    assert updater.check(CFG, session=s)["available"]
    return s


def test_download_verifies_and_keeps_the_current_installer():
    s = offered()
    d = U.download(CFG, session=s)
    assert Path(d["path"]).read_bytes() == NEW and U.ready(CFG)
    rb = updater.load_state()["rollback_installer"]
    assert rb["version"] == "0.5.4" and Path(rb["path"]).read_bytes() == OLD
    assert U.PROGRESS["state"] == "ready" and U.PROGRESS["done"] == len(NEW)
    assert not list(U.updates_dir().glob("*.part"))


@pytest.mark.parametrize("bad", [NEW + b"x", NEW[:-1] + b"?"])
def test_download_refuses_wrong_size_or_hash(bad):
    s = offered(routes(new=bad))
    with pytest.raises(U.InstallError):
        U.download(CFG, session=s)
    assert not U.ready(CFG) and not list(U.updates_dir().glob("*.exe*"))
    assert U.PROGRESS["state"] == "failed"


def test_download_without_old_release_manifest_still_works():
    s = offered(routes(old_manifest=False))
    U.download(CFG, session=s)
    assert U.ready(CFG) and "rollback_installer" not in updater.load_state()


def test_download_only_when_offered_and_supported(monkeypatch):
    with pytest.raises(U.InstallError):
        U.download(CFG, session=Session({}))
    s = offered()
    monkeypatch.setattr(U, "supported", lambda: False)
    with pytest.raises(U.InstallError):
        U.download(CFG, session=s)


def test_prepare_checks_then_records_pending(monkeypatch):
    with pytest.raises(U.InstallError, match="download"):
        U.prepare(CFG)
    U.download(CFG, session=offered())
    with shutdown.sending():
        with pytest.raises(U.InstallError, match="email"):
            U.prepare(CFG)
    monkeypatch.setattr(backup, "daily", lambda force=False, path=None: {"health": {"ok": False}})
    with pytest.raises(U.InstallError, match="database"):
        U.prepare(CFG)
    assert U.load_pending() is None
    monkeypatch.setattr(backup, "daily", lambda force=False, path=None: {"health": {"ok": True}, "backup": "b.db"})
    cmd = U.prepare(CFG)
    assert cmd[0].endswith("LockAndLand-setup-0.9.0.exe")
    assert {"/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS", "/RELAUNCH=1"} <= set(cmd)
    p = U.load_pending()
    assert p["from"] == "0.5.4" and p["to"] == "0.9.0" and p["backup"] == "b.db" and p["schema"] == 7
    assert p["rollback"].endswith("LockAndLand-setup-0.5.4.exe") and p["status"] == "installing"


def test_prepare_refuses_a_file_changed_on_disk():
    d = U.download(CFG, session=offered())
    Path(d["path"]).write_bytes(b"tampered")
    with pytest.raises(U.InstallError, match="changed"):
        U.prepare(CFG)
    assert not Path(d["path"]).exists()


def _installed_new(monkeypatch):
    U.download(CFG, session=offered())
    U.prepare(CFG)
    monkeypatch.setattr(updater, "__version__", "0.9.0")


def test_two_bad_starts_then_rollback(monkeypatch, setup):
    _installed_new(monkeypatch)
    assert U.startup(CFG) == "" and U.startup(CFG) == ""  # starts 1 and 2 never reached healthy
    restored = []
    monkeypatch.setattr(backup, "request_restore", lambda name: restored.append(name))
    monkeypatch.setattr(U, "_schema_version", lambda: 8)  # the new version migrated the database
    assert U.startup(CFG, session=Session(routes())) == "exit"
    assert setup[-1][0].endswith("LockAndLand-setup-0.5.4.exe") and "/RELAUNCH=1" in setup[-1]
    assert restored == ["lock-and-land-x.db"]
    assert updater.load_state()["skipped"] == "0.9.0" and U.load_pending()["status"] == "rolled_back"
    monkeypatch.setattr(updater, "__version__", "0.5.4")  # the old version is back
    assert U.startup(CFG) == "" and U.load_pending() is None
    assert updater.load_state()["failed"] == {**updater.load_state()["failed"], "version": "0.9.0", "rolled_back": True}


def test_rollback_keeps_the_database_when_schema_did_not_change(monkeypatch, setup):
    _installed_new(monkeypatch)
    restored = []
    monkeypatch.setattr(backup, "request_restore", lambda name: restored.append(name))
    for _ in range(3):
        U.startup(CFG, session=Session(routes()))
    assert setup and restored == []


def test_no_rollback_installer_means_manual_message(monkeypatch, setup):
    U.download(CFG, session=offered(routes(old_manifest=False)))
    U.prepare(CFG)
    monkeypatch.setattr(updater, "__version__", "0.9.0")
    for _ in range(3):
        result = U.startup(CFG)
    assert result == "" and setup == [] and U.load_pending() is None
    assert updater.load_state()["failed"]["manual"]


def _three_bad_starts(session):
    for _ in range(3):
        result = U.startup(CFG, session=session)
    return result


def test_rollback_offline_asks_for_a_manual_reinstall(monkeypatch, setup):
    """Security re-audit S7: the installer kept for a rollback is checked against its signed manifest first; with
    no way to check it (offline), nothing runs and you are told to reinstall by hand."""
    _installed_new(monkeypatch)
    assert _three_bad_starts(Session({})) == "" and setup == []
    assert updater.load_state()["failed"]["manual"]


def test_rollback_refuses_a_swapped_installer(monkeypatch, setup):
    """pending.json is in the data folder: a new hash written next to a swapped file proves nothing."""
    _installed_new(monkeypatch)
    p = U.load_pending()
    Path(p["rollback"]).write_bytes(b"MZ evil")
    p["rollback_sha256"] = h(b"MZ evil")
    U._save_pending(p)
    assert _three_bad_starts(Session(routes())) == "" and setup == []


def test_rollback_refuses_a_path_outside_the_updates_folder(monkeypatch, setup, tmp_path):
    _installed_new(monkeypatch)
    p = U.load_pending()
    elsewhere = tmp_path / Path(p["rollback"]).name
    elsewhere.write_bytes(OLD)  # even the genuine bytes: only data/updates is ever run from
    p["rollback"] = str(elsewhere)
    U._save_pending(p)
    assert _three_bad_starts(Session(routes())) == "" and setup == []
    if sys.platform != "win32":  # a symlink in data/updates pointing elsewhere counts as elsewhere
        link = U.updates_dir() / "LockAndLand-setup-0.5.4.exe"
        link.unlink()
        link.symlink_to(elsewhere)
        U._save_pending({**p, "rollback": str(link), "status": "installing", "starts": 0})
        assert _three_bad_starts(Session(routes())) == "" and setup == []


def test_healthy_start_finishes_the_update(monkeypatch):
    _installed_new(monkeypatch)
    assert U.startup(CFG) == ""
    (U.updates_dir() / "junk.part").write_text("x")
    assert U.mark_healthy(CFG)
    st = updater.load_state()
    assert st["updated"]["to"] == "0.9.0" and st["updated"]["from"] == "0.5.4"
    assert st["rollback_installer"]["path"].endswith("LockAndLand-setup-0.9.0.exe")
    assert sorted(f.name for f in U.updates_dir().iterdir()) == ["LockAndLand-setup-0.9.0.exe"]
    assert U.load_pending() is None and not U.mark_healthy(CFG)


def test_installer_that_never_ran_is_reported(monkeypatch):
    U.download(CFG, session=offered())
    U.prepare(CFG)
    assert U.startup(CFG) == "" and U.load_pending()  # just now: the installer may still be running
    p = U.load_pending()
    p["at"] -= U.STALE_PENDING + 1
    U._save_pending(p)
    assert U.startup(CFG) == "" and U.load_pending() is None
    assert updater.load_state()["failed"]["rolled_back"] is False


def test_tray_install_and_install_on_quit(monkeypatch, setup):
    from tests.test_quit import _tray
    U.download(CFG, session=offered())
    U.set_install_on_quit(True)
    tr, exits, _ = _tray(monkeypatch)
    tr.quit(ask_ollama=False, wait=True)  # a plain quit installs
    assert exits == [0] and setup and setup[-1][0].endswith("0.9.0.exe")
    assert updater.load_state()["install_on_quit"] is False
    shutdown.STOP.clear()
    U._save_pending(None)
    U.set_install_on_quit(True)
    tr2, exits2, _ = _tray(monkeypatch)
    n = len(setup)
    tr2.quit(ask_ollama=False, wait=True, install=False)  # a restart never installs
    assert exits2 == [0] and len(setup) == n
    shutdown.STOP.clear()


def test_api_install_needs_the_desktop_app():
    from lock_and_land import connections as C
    old = C.INSTALL_HOOK
    C.INSTALL_HOOK = None
    try:
        with pytest.raises(ValueError):
            C.install_update()
        assert C._updates_view(CFG)["can_install"] is False
    finally:
        C.INSTALL_HOOK = old


def test_installer_relaunches_only_when_asked():
    iss = (Path(__file__).resolve().parents[1] / "packaging" / "lock-and-land.iss").read_text(encoding="utf-8-sig")
    assert 'Check: WantRelaunch' in iss and "{param:RELAUNCH|0}" in iss
    json.dumps(U.view_extra(CFG))  # the page can always serialise it


# ---------------- macOS: stage from the .dmg, swap after quitting, swap back on rollback ----------------

def _bundle(path: Path, version: str, marker: str) -> Path:
    import plistlib
    (path / "Contents" / "MacOS").mkdir(parents=True)
    (path / "Contents" / "Info.plist").write_bytes(plistlib.dumps({"CFBundleShortVersionString": version}))
    (path / "Contents" / "MacOS" / "LockAndLand").write_text(marker)
    return path


@pytest.fixture
def mac(monkeypatch, tmp_path):
    """A fake installed app in tmp/Applications; hdiutil/ditto/codesign simulated, the dmg holding 0.9.0."""
    import shutil as sh
    monkeypatch.setattr(U, "is_windows", lambda: False)
    app = _bundle(tmp_path / "Applications" / "Lock & Land.app", "0.5.4", "old")
    monkeypatch.setenv("LOCK_AND_LAND_MAC_APP", str(app))
    calls, dmg_version = [], {"v": "0.9.0"}

    def run(cmd, timeout=300):
        calls.append(cmd[0])
        if cmd[0] == "hdiutil":
            _bundle(Path(cmd[cmd.index("-mountpoint") + 1]) / "Lock & Land.app", dmg_version["v"], "new")
        elif cmd[0] == "ditto":
            sh.copytree(cmd[1], cmd[2], symlinks=True)
    monkeypatch.setattr(U, "_run", run)
    monkeypatch.setattr(U, "_quiet", lambda cmd: calls.append(cmd[0]))
    return app, calls, dmg_version


def test_mac_prepare_stages_the_new_app_and_swaps_at_exit(mac, setup):
    app, calls, _ = mac
    U.download(CFG, session=offered())
    cmd = U.prepare(CFG)
    staged = app.parent / ".Lock & Land.app.new"
    assert (staged / "Contents" / "MacOS" / "LockAndLand").read_text() == "new"
    assert calls == ["hdiutil", "ditto", "hdiutil", "codesign", "xattr"]  # quarantine cleared only after the checks
    assert cmd[:2] == ["/bin/sh", "-c"] and str(app) in cmd and str(staged) in cmd
    p = U.load_pending()
    assert p["platform"] == "mac" and p["rollback"].endswith(".Lock & Land.app.previous")
    assert "rollback_installer" not in updater.load_state()  # macOS keeps the previous app instead


def test_mac_refuses_a_dmg_with_another_version(mac):
    app, _, dmg_version = mac
    dmg_version["v"] = "0.8.0"
    U.download(CFG, session=offered())
    with pytest.raises(U.InstallError, match="not version"):
        U.prepare(CFG)
    assert not (app.parent / ".Lock & Land.app.new").exists() and U.load_pending() is None


def test_mac_without_write_access_offers_the_download_page(mac, monkeypatch):
    monkeypatch.setattr(U.os, "access", lambda p, mode: False)
    assert U.mac_note() == "mac_perm"
    monkeypatch.undo()


@pytest.mark.skipif(sys.platform == "win32", reason="runs the macOS sh swap script")
def test_swap_script_really_swaps(tmp_path):
    """Run the actual shell script: the app is replaced, the old one kept, and a failed move puts it back."""
    import subprocess
    app = _bundle(tmp_path / "Lock & Land.app", "0.5.4", "old")
    new = _bundle(tmp_path / ".Lock & Land.app.new", "0.9.0", "new")
    prev = tmp_path / ".Lock & Land.app.previous"
    gone_pid = "999999"  # a process that isn't running: no wait
    cmd = U.mac_swap_cmd(str(app), str(new), str(prev), opener="true")
    cmd[4] = gone_pid
    subprocess.run(cmd, check=True, timeout=30)
    assert (app / "Contents/MacOS/LockAndLand").read_text() == "new"
    assert (prev / "Contents/MacOS/LockAndLand").read_text() == "old" and not new.exists()
    # rollback: the previous app goes back, the bad one is set aside
    failed = tmp_path / ".Lock & Land.app.failed"
    cmd = U.mac_swap_cmd(str(app), str(prev), str(failed), opener="true")
    cmd[4] = gone_pid
    subprocess.run(cmd, check=True, timeout=30)
    assert (app / "Contents/MacOS/LockAndLand").read_text() == "old"
    # a missing new app: the installed one stays where it is
    cmd = U.mac_swap_cmd(str(app), str(tmp_path / "missing.app"), str(tmp_path / "x"), opener="true")
    cmd[4] = gone_pid
    assert subprocess.run(cmd, timeout=30).returncode == 1
    assert (app / "Contents/MacOS/LockAndLand").read_text() == "old"


def test_mac_rollback_and_healthy_cleanup(mac, monkeypatch, setup):
    app, _, _ = mac
    U.download(CFG, session=offered())
    U.prepare(CFG)
    prev = Path(U.load_pending()["previous"])
    _bundle(prev, "0.5.4", "old")  # what the swap script leaves behind
    monkeypatch.setattr(updater, "__version__", "0.9.0")
    for _ in range(3):
        result = U.startup(CFG)
    assert result == "exit" and setup[-1][:2] == ["/bin/sh", "-c"]
    assert str(prev) in setup[-1] and setup[-1][-2].endswith(".Lock & Land.app.failed")
    # a good update instead: the previous app and the dmg are cleaned up
    U._save_pending({**U.load_pending(), "status": "installing", "starts": 0})
    assert U.mark_healthy(CFG)
    assert not prev.exists() and not list(U.updates_dir().glob("*"))


def test_mac_rollback_uses_the_app_next_to_this_one_not_pending_json(mac, monkeypatch, setup, tmp_path):
    """Security re-audit S7 (macOS): the paths in pending.json are ignored, and the previous app must be the
    version you had."""
    app, _, _ = mac
    U.download(CFG, session=offered())
    U.prepare(CFG)
    prev = Path(U.load_pending()["previous"])
    _bundle(prev, "0.4.0", "old")  # not the version the update started from
    U._save_pending({**U.load_pending(), "rollback": str(_bundle(tmp_path / "evil.app", "0.5.4", "evil")),
                     "app": str(tmp_path / "victim.app")})
    monkeypatch.setattr(updater, "__version__", "0.9.0")
    for _ in range(3):
        result = U.startup(CFG)
    assert result == "" and setup == [] and updater.load_state()["failed"]["manual"]
