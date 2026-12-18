"""Regression tests for the rename to Lock & Land everywhere (Jean, 17 Dec 2026, plan "Rename jobhunter to Lock & Land",
all recommendations, shipped in 0.7.1). Each test fails on 0.7.0 and passes after the rename.

The old internal name lives only in lock_and_land/legacy.py (and here, to build old installs): the first test fails
the build if it shows up anywhere else. Delete this file with legacy.py in 0.7.3."""
from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

import keyring
import pytest

from lock_and_land import legacy

ROOT = Path(__file__).resolve().parents[1]
OLD = legacy.OLD
ALLOWED = {"lock_and_land/legacy.py", "tests/test_rename_lock_and_land.py"}
BINARY = {".png", ".webp", ".ico", ".icns", ".gz", ".jpg", ".jpeg", ".zip", ".pdf", ".docx"}


def _tracked() -> list[str]:
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True)
    if out.returncode != 0:
        pytest.skip("not a git checkout")
    return [f for f in out.stdout.splitlines() if f]


# ---------------- the old name never comes back ----------------

def test_no_old_name_left_in_repo():
    old = re.compile(OLD, re.I)
    short = re.compile(r"(?<![A-Za-z0-9])_*(jh|JH)(?=[A-Z_:\-]|\b)")  # jhAsk, jh_filters, JH_HASH, jh-theme, <!--jh:
    bad = []
    for f in _tracked():
        if old.search(f) or short.search(Path(f).name):
            bad.append(f"file name: {f}")
        if f in ALLOWED or Path(f).suffix.lower() in BINARY or not (ROOT / f).is_file():
            continue
        try:
            text = (ROOT / f).read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for i, line in enumerate(text.splitlines(), 1):
            if f == "packaging/lock-and-land.iss" and line.startswith("#define OldName "):
                continue  # the installer's one legacy name (it removes the old program and reads the old pointer)
            if old.search(line) or (f != "lock_and_land/legacy.py" and short.search(line)):
                bad.append(f"{f}:{i}: {line.strip()[:120]}")
    assert not bad, "old internal name found:\n" + "\n".join(bad[:40])


def test_new_names_in_the_places_that_matter():
    from lock_and_land import secrets
    from lock_and_land.desktop import autostart
    assert secrets.SERVICE == "lock-and-land"
    assert autostart.NAME == "lock-and-land" and autostart.LABEL == "app.lock-and-land.tray"
    spec = (ROOT / "packaging" / "lock-and-land.spec").read_text(encoding="utf-8")
    assert 'bundle_identifier="app.lock-and-land"' in spec
    assert '"lock-and-land" if LINUX else "LockAndLand"' in spec and 'name="lock-and-land")' in spec
    import lock_and_land.tasks as tasks
    assert tasks.main.name == "lock-and-land-main" and tasks.gpu.name == "lock-and-land-gpu"


# ---------------- a throwaway computer ----------------

@pytest.fixture
def pc(tmp_path, monkeypatch):
    """Per-user folders of a fake computer, for whichever OS the test runs on."""
    for k, sub in (("APPDATA", "Roaming"), ("LOCALAPPDATA", "Local"), ("XDG_CONFIG_HOME", "config"),
                   ("XDG_DATA_HOME", "share"), ("HOME", "home"), ("USERPROFILE", "home")):
        (tmp_path / sub).mkdir(exist_ok=True)
        monkeypatch.setenv(k, str(tmp_path / sub))
    monkeypatch.delenv("LOCK_AND_LAND_HOME", raising=False)
    (tmp_path / "home" / "Library" / "Application Support").mkdir(parents=True)
    return tmp_path


def _old_install(home: Path, pointer: bool = True) -> Path:
    """An install from before the rename: config, CV, database (+ WAL), logs, backups, window choices, pointer."""
    d = home / "data"
    (d / "backups").mkdir(parents=True)
    (d / "window").mkdir()
    (home / "cv").mkdir()
    (home / "config.yaml").write_text("search: {}\n", encoding="utf-8")
    (home / "cv" / "cv.pdf").write_bytes(b"%PDF cv")
    (d / legacy.OLD_DB).write_bytes(b"db" * 100)
    (d / (legacy.OLD_DB + "-wal")).write_bytes(b"wal")
    (d / (legacy.OLD_DB + ".replaced-20261201-101010")).write_bytes(b"old")
    (d / legacy.OLD_LOG).write_text("log\n", encoding="utf-8")
    (d / (legacy.OLD_LOG + ".1")).write_text("log1\n", encoding="utf-8")
    (d / "backups" / f"{legacy.OLD_BACKUP_PREFIX}20261210-0900.db").write_bytes(b"b1")
    (d / "window" / "prefs.json").write_text(json.dumps({"jh_theme": "dark", "jh_filters": '{"q":"x"}',
                                                           "close": "tray"}), encoding="utf-8")
    if pointer and legacy.old_cfg_dir() != home:
        legacy.old_cfg_dir().mkdir(parents=True, exist_ok=True)
    if pointer:
        (legacy.old_cfg_dir() / "home.txt").write_text(str(home), encoding="utf-8")
    return home


# ---------------- the data folder ----------------

def test_data_folder_waits_for_update_health_check(pc):
    home = _old_install(legacy.old_default_home())
    (home / "data" / "updates").mkdir()
    (home / "data" / "updates" / "pending.json").write_text(json.dumps({"status": "installing", "to": "0.7.1"}))
    assert legacy.move_folder(home) == {"waiting": "update health check"}
    assert (home / "data" / legacy.OLD_DB).exists() and not legacy.new_default_home().exists()
    assert legacy.load_state() == {}  # a rollback now finds everything where 0.7.0 left it


def test_data_folder_renamed_after_healthy_start(pc):
    home = _old_install(legacy.old_default_home())
    res = legacy.move_folder(home)
    new = legacy.new_default_home()
    assert res["ok"] and res["data_folder"] == str(new)
    assert not home.exists() and (new / "config.yaml").exists() and (new / "cv" / "cv.pdf").exists()
    assert (new / "data" / "lock-and-land.db").read_bytes() == b"db" * 100
    assert (legacy.new_cfg_dir() / "home.txt").read_text(encoding="utf-8") == str(new)
    assert not legacy.old_cfg_dir().exists()
    assert legacy.move_folder(new) is None  # done once, never again
    assert legacy.notice() == str(new)


def test_custom_data_folder_never_renamed(pc):
    mine = _old_install(pc / "home" / f"My {OLD} data")
    res = legacy.move_folder(mine)
    assert res["ok"] and res["data_folder"] == str(mine)
    assert (mine / "data" / "lock-and-land.db").exists() and not (mine / "data" / legacy.OLD_DB).exists()
    assert (legacy.new_cfg_dir() / "home.txt").read_text(encoding="utf-8") == str(mine)
    assert not legacy.new_default_home().exists()


def test_data_folder_rename_falls_back_to_copy(pc, monkeypatch):
    home = _old_install(legacy.old_default_home())
    real = os.replace

    def locked(a, b):
        if Path(a) == home:
            raise PermissionError("in use")
        return real(a, b)
    monkeypatch.setattr(legacy.os, "replace", locked)
    res = legacy.move_folder(home)
    assert res["ok"], res
    assert (legacy.new_default_home() / "data" / "lock-and-land.db").exists()
    assert res["old_folder_kept_as"] == str(home)  # the old copy could not be renamed either: kept, never deleted


def test_db_and_log_files_renamed(pc):
    home = _old_install(legacy.old_default_home())
    legacy.move_folder(home)
    d = legacy.new_default_home() / "data"
    names = sorted(p.name for p in d.iterdir() if p.is_file())
    assert names == ["lock-and-land-old.log", "lock-and-land-old.log.1", "lock-and-land.db", "lock-and-land.db-wal",
                     "lock-and-land.db.replaced-20261201-101010"]
    assert [p.name for p in (d / "backups").iterdir()] == ["lock-and-land-20261210-0900.db"]


def test_both_databases_left_alone(pc):
    home = _old_install(pc / "home" / "data folder")
    (home / "data" / "lock-and-land.db").write_bytes(b"newer")
    res = legacy.move_folder(home)
    assert not res["ok"] and "left as they are" in res["error"]
    assert (home / "data" / legacy.OLD_DB).exists() and (home / "data" / "lock-and-land.db").read_bytes() == b"newer"


def test_home_found_before_the_move(pc, monkeypatch):
    from lock_and_land import config
    from lock_and_land.desktop import move
    monkeypatch.setenv("LOCK_AND_LAND_APP", "1")
    home = _old_install(legacy.old_default_home(), pointer=False)
    assert config._home() == home and move.current_home() == home
    assert legacy.db_file(home / "data").name == legacy.OLD_DB  # the app keeps the old file name until the move
    legacy.move_folder(home)
    assert config._home() == legacy.new_default_home() == move.current_home()
    assert legacy.db_file(legacy.new_default_home() / "data").name == "lock-and-land.db"


def test_new_install_not_touched(pc):
    assert legacy.move_folder(legacy.new_default_home()) is None
    assert legacy.load_state() == {}


# ---------------- backups ----------------

def test_old_backups_still_restorable(tmp_path, monkeypatch):
    from lock_and_land import backup
    d = tmp_path / "backups"
    d.mkdir()
    monkeypatch.setattr(backup, "_dir", lambda: d)
    (d / f"{legacy.OLD_BACKUP_PREFIX}20261214-0900.db").write_bytes(b"a")
    (d / "lock-and-land-20261216-0900.db").write_bytes(b"b")
    (d / f"{legacy.OLD_BACKUP_PREFIX}20261215-0900.db").write_bytes(b"c")
    assert [b["name"][-16:] for b in backup.backups()] == ["20261216-0900.db", "20261215-0900.db", "20261214-0900.db"]
    names = [b["name"] for b in backup.backups()]
    assert backup.to_rotate(names, today="20261216") == []  # one per day, all kept, whatever their prefix


# ---------------- keychain ----------------

@pytest.fixture
def kc():
    kr = keyring.get_keyring()
    before = dict(kr.store)
    kr.store.clear()
    from lock_and_land import secrets
    secrets.clear_cache()
    yield kr.store
    kr.store.clear()
    kr.store.update(before)
    secrets.clear_cache()


def _folder_done():
    legacy._save_state({"folder": "done"})


def test_keychain_copied_and_verified_before_delete(pc, kc):
    _folder_done()
    kc[(OLD, "DB_KEY")] = "k" * 64
    kc[(OLD, "GMAIL_TOKEN")] = "chunks:2"
    kc[(OLD, "GMAIL_TOKEN#0")], kc[(OLD, "GMAIL_TOKEN#1")] = "abc", "def"
    seen = []
    res = legacy.move_keychain(["DB_KEY", "GMAIL_TOKEN", "NOT_SET"], lambda: seen.append(dict(kc)))
    assert res["ok"] and res["copied"] == 2 and res["deleted"] == 4
    assert seen and all(k[0] == "lock-and-land" or (OLD, k[1]) in seen[0] for k in seen[0])
    assert seen[0][("lock-and-land", "DB_KEY")] == "k" * 64  # the check ran with the copy in place, old still there
    assert (OLD, "DB_KEY") in seen[0]
    assert not [k for k in kc if k[0] == OLD]
    from lock_and_land import secrets
    assert secrets.get("GMAIL_TOKEN") == "abcdef"
    assert legacy.move_keychain(["DB_KEY"]) is None  # done


def test_keychain_waits_for_the_folder(pc, kc):
    kc[(OLD, "DB_KEY")] = "k"
    assert legacy.move_keychain(["DB_KEY"]) is None and (OLD, "DB_KEY") in kc


def test_db_opens_with_moved_key_or_nothing_is_deleted(pc, kc):
    _folder_done()
    kc[(OLD, "DB_KEY")] = "k"

    def fails():
        raise RuntimeError("cannot be opened")
    res = legacy.move_keychain(["DB_KEY"], fails)
    assert not res["ok"] and kc[(OLD, "DB_KEY")] == "k"
    assert legacy.load_state().get("keychain") != "done"  # tried again next start


def test_keychain_move_resumes_after_crash(pc, kc, monkeypatch):
    _folder_done()
    for n in ("A", "B", "C"):
        kc[(OLD, n)] = n.lower()
    kr = keyring.get_keyring()
    real, calls = kr.set_password, []

    def power_cut(service, user, pw):
        calls.append(user)
        if len(calls) == 2:
            raise OSError("power cut")
        return real(service, user, pw)
    monkeypatch.setattr(kr, "set_password", power_cut)
    assert not legacy.move_keychain(["A", "B", "C"])["ok"]
    assert all((OLD, n) in kc for n in "ABC")  # nothing old deleted
    from lock_and_land import secrets
    secrets.clear_cache()
    assert secrets.get("B") == "b"  # still readable from the old place
    monkeypatch.setattr(kr, "set_password", real)
    assert legacy.move_keychain(["A", "B", "C"])["ok"]
    assert {kc[("lock-and-land", n)] for n in "ABC"} == {"a", "b", "c"} and not [k for k in kc if k[0] == OLD]


def test_secrets_keep_the_old_copy_until_moved(pc, kc):
    from lock_and_land import secrets
    kc[(OLD, "TELEGRAM_BOT_TOKEN")] = "old"
    assert secrets.get("TELEGRAM_BOT_TOKEN") == "old"
    secrets.set("TELEGRAM_BOT_TOKEN", "x" * 2000)  # e.g. a token refresh before the move: a rollback still has it
    secrets.clear_cache()
    assert secrets.get("TELEGRAM_BOT_TOKEN") == "x" * 2000
    assert legacy.get_old_secret(keyring.get_keyring(), "TELEGRAM_BOT_TOKEN") == "x" * 2000
    assert legacy.get_new_secret(keyring.get_keyring(), "TELEGRAM_BOT_TOKEN") == "x" * 2000
    secrets.delete("TELEGRAM_BOT_TOKEN")  # Forget / Delete everything: gone from both
    assert not [k for k in kc if k[1].startswith("TELEGRAM_BOT_TOKEN")]


def test_stray_new_key_never_shadows_the_database_key(pc, kc):
    """CI upgrade check, 18 Dec 2026: a DB_KEY already under the new name (left by an earlier fresh start) was read
    instead of the key the old database is encrypted with, so the database would not open after the update."""
    from lock_and_land import secrets
    kc[(OLD, "DB_KEY")] = "real"
    kc[("lock-and-land", "DB_KEY")] = "stray"
    assert secrets.get("DB_KEY") == "real"
    _folder_done()
    checked = []
    res = legacy.move_keychain(["DB_KEY"], lambda: checked.append(legacy.get_new_secret(keyring.get_keyring(), "DB_KEY")))
    assert res["ok"] and checked == ["real"] and kc[("lock-and-land", "DB_KEY")] == "real"
    secrets.clear_cache()
    assert secrets.get("DB_KEY") == "real" and (OLD, "DB_KEY") not in kc


# ---------------- queues, prefs, entries ----------------

def test_queue_tasks_carried_over():
    c = sqlite3.connect(":memory:")
    c.executescript("create table task (id integer primary key, queue text, data blob, priority real default 0);"
                    "create table schedule (id integer primary key, queue text, data blob, timestamp real);"
                    "create table kv (queue text, key text, value blob, primary key(queue, key));")
    old_main = f"{OLD}-main"
    c.execute("insert into task(queue, data) values (?, 'letter')", (old_main,))
    c.execute("insert into schedule(queue, data, timestamp) values (?, 'later', 1)", (f"{OLD}-gpu",))
    c.execute("insert into kv values (?, 'r1', 'x')", (old_main,))
    c.execute("insert into kv values ('lock-and-land-main', 'r1', 'newer')")
    assert legacy.fix_queue_names(c) == 2
    assert c.execute("select queue, data from task").fetchall() == [("lock-and-land-main", "letter")]
    assert c.execute("select queue from schedule").fetchall() == [("lock-and-land-gpu",)]
    assert c.execute("select queue, value from kv").fetchall() == [("lock-and-land-main", "newer")]


def test_saved_filters_carried_over(tmp_path):
    from lock_and_land.desktop import window
    f = tmp_path / "prefs.json"
    f.write_text(json.dumps({"jh_filters": '{"q":"data"}', "jh_theme": "dark", "ll_theme": "light"}))
    p = window._read_prefs_file(f)
    assert p["ll_filters"] == '{"q":"data"}' and p["ll_theme"] == "light"  # a newer choice wins
    assert p["jh_filters"]  # kept until the move, so a rollback still has them
    d = {"jh_filters": "x"}
    assert legacy.fix_prefs(d) and d == {"ll_filters": "x"}


def test_autostart_entry_replaced(pc, monkeypatch):
    from lock_and_land.desktop import autostart
    monkeypatch.setattr(sys, "platform", "linux")
    assert legacy.fix_autostart() is False and not autostart.enabled()  # was off: stays off
    old = legacy.old_autostart_paths()[0]
    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_text("[Desktop Entry]\nExec=/gone\n", encoding="utf-8")
    assert legacy.fix_autostart() is True
    assert not old.exists() and autostart.enabled()


def test_claude_desktop_entry_rewritten(tmp_path, monkeypatch):
    from lock_and_land import assistant_clients as ac
    f = tmp_path / "claude_desktop_config.json"
    monkeypatch.setattr(ac, "config_paths", lambda: [f])
    assert legacy.fix_claude_entry() is False and not f.exists()  # never connected: nothing written
    f.write_text(json.dumps({"mcpServers": {ac.ENTRY: {"command": f"C:/Programs/{OLD}/x.exe",
                                                       "env": {legacy.OLD_ENV + "HOME": "C:/d"}},
                                            "other": {"command": "y"}}}))
    assert legacy.fix_claude_entry() is True
    data = json.loads(f.read_text())
    assert data["mcpServers"][ac.ENTRY] == ac.server_entry() and data["mcpServers"]["other"] == {"command": "y"}
    assert legacy.fix_claude_entry() is False  # once


def test_old_env_vars_still_read(monkeypatch):
    monkeypatch.setenv(legacy.OLD_ENV + "RENAME_PROBE", "1")
    monkeypatch.setenv(legacy.OLD_ENV + "LANG", "es")
    monkeypatch.setenv("LOCK_AND_LAND_LANG", "en")
    try:
        legacy.import_env()
        assert os.environ["LOCK_AND_LAND_RENAME_PROBE"] == "1" and os.environ["LOCK_AND_LAND_LANG"] == "en"
    finally:
        os.environ.pop("LOCK_AND_LAND_RENAME_PROBE", None)


def test_header_renamed_both_sides():
    pages = list((ROOT / "lock_and_land" / "review").glob("*.html")) + \
        list((ROOT / "lock_and_land" / "review" / "static" / "theme").glob("*.js"))
    sent = [p.name for p in pages if "'X-Lock-And-Land':'1'" in p.read_text(encoding="utf-8")]
    assert {"index.html", "connections.html", "setup.html", "report.html"} <= set(sent)
    guard = (ROOT / "lock_and_land" / "review" / "connections.py").read_text(encoding="utf-8")
    assert 'request.headers.get("x-lock-and-land") != "1"' in guard


def test_installer_moves_install_folder():
    iss = (ROOT / "packaging" / "lock-and-land.iss").read_text(encoding="utf-8")
    assert "DefaultDirName={localappdata}\\Programs\\lock-and-land" in iss and "UsePreviousAppDir=no" in iss
    assert 'Type: filesandordirs; Name: "{localappdata}\\Programs\\{#OldName}"' in iss
    assert "taskkill /IM {#OldName}.exe /F" in iss and "function PrepareToInstall" in iss
    assert "OldPointerFile()" in iss.split("procedure InitializeWizard")[1]  # an upgrade keeps the data folder
    assert f'#define OldName "{OLD}"' in iss
    assert '{app}\\LockAndLand.exe' in iss and 'ValueName: "lock-and-land"' in iss


def test_test_build_line_new_path():
    import importlib.util
    spec = importlib.util.spec_from_file_location("tbl", ROOT / "packaging" / "test_build_line.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    line = m.line(1, "C:\\Work", "0.7.1", "rename")
    assert "Programs\\lock-and-land\\LockAndLand.exe" in line


def test_updates_page_says_where_data_went(pc):
    _old_install(legacy.old_default_home())
    legacy.move_folder(legacy.old_default_home())
    from lock_and_land import updater_install
    assert updater_install.view_extra({})["renamed"] == str(legacy.new_default_home())
    html = (ROOT / "lock_and_land" / "review" / "connections.html").read_text(encoding="utf-8")
    assert "if(u.renamed)" in html
