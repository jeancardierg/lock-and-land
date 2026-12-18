"""CI upgrade check on Windows: an install from before the rename (the public v0.6.5 installer) moves over to the
new names by itself (plan "Rename to Lock & Land", 17 Dec 2026).

    python packaging/upgrade_test.py prepare   # after the old installer: a sample database, key and choices
    python packaging/upgrade_test.py wait      # after the new installer and one start of LockAndLand.exe
    python packaging/upgrade_test.py check

Uses a throwaway sample (no personal data). The old internal name comes from lock_and_land/legacy.py."""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lock_and_land import legacy  # noqa: E402

KEY_FILE = Path(os.environ.get("RUNNER_TEMP") or ".") / "upgrade-test-key.txt"


def _connect(path: Path, key: str):
    import sqlcipher3
    c = sqlcipher3.connect(str(path))
    c.execute(f"PRAGMA key = \"x'{key}'\"")
    return c


def prepare() -> None:
    import keyring
    home = legacy.old_home() or legacy.old_default_home()
    (home / "data" / "window").mkdir(parents=True, exist_ok=True)
    root = Path(__file__).resolve().parent.parent
    (home / "config.yaml").write_text((root / "config.example.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    key = os.urandom(32).hex()
    keyring.set_password(legacy.OLD_SERVICE, "DB_KEY", key)
    c = _connect(home / "data" / legacy.OLD_DB, key)
    c.execute("CREATE TABLE upgrade_probe (who TEXT)")
    c.execute("INSERT INTO upgrade_probe VALUES ('Alex Example')")
    c.commit()
    c.close()
    (home / "data" / "window" / "prefs.json").write_text(json.dumps({legacy.OLD_PREFS_PREFIX + "theme": "dark"}))
    KEY_FILE.write_text(key, encoding="utf-8")
    print("old install prepared in", home)


def wait(seconds: int = 120) -> None:
    for _ in range(seconds):
        if legacy.load_state().get("keychain") == "done":
            print("move finished:", json.dumps(legacy.load_state(), indent=1))
            return
        time.sleep(1)
    sys.exit(f"the move did not finish in {seconds} s: {legacy.load_state()}")


def check() -> None:
    import winreg

    import keyring
    key = KEY_FILE.read_text(encoding="utf-8").strip()
    local = Path(os.environ["LOCALAPPDATA"])
    errs = []
    if (local / "Programs" / legacy.OLD).exists():
        errs.append("the old program folder is still there")
    if not (local / "Programs" / "lock-and-land" / "LockAndLand.exe").exists():
        errs.append("LockAndLand.exe is not installed")
    new = legacy.new_default_home()
    if legacy.old_default_home().exists():
        errs.append("the old data folder is still there")
    db = new / "data" / "lock-and-land.db"
    if not db.exists():
        errs.append(f"{db} is missing")
    if keyring.get_password("lock-and-land", "DB_KEY") != key:
        errs.append("DB_KEY did not move to the new keychain service")
    if keyring.get_password(legacy.OLD_SERVICE, "DB_KEY") is not None:
        errs.append("the old DB_KEY entry is still there")
    if db.exists():
        c = _connect(db, key)
        if c.execute("SELECT who FROM upgrade_probe").fetchall() != [("Alex Example",)]:
            errs.append("the database does not open with the moved key")
        c.close()
    prefs = json.loads((new / "data" / "window" / "prefs.json").read_text(encoding="utf-8"))
    if prefs.get(legacy.NEW_PREFS_PREFIX + "theme") != "dark":
        errs.append(f"window choices not carried over: {prefs}")
    ptr = (legacy.new_cfg_dir() / "home.txt").read_text(encoding="utf-8").strip()
    if Path(ptr) != new:
        errs.append(f"home.txt points at {ptr}")
    if legacy.old_cfg_dir().exists():
        errs.append("the old pointer folder is still there")
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as k:
        names = [winreg.EnumValue(k, i)[0] for i in range(winreg.QueryInfoKey(k)[1])]
    if legacy.OLD_RUN_VALUE in names:
        errs.append("the old start-at-login entry is still there")
    if "lock-and-land" not in names:
        errs.append("no start-at-login entry under the new name")
    if errs:
        sys.exit("upgrade check failed:\n- " + "\n- ".join(errs))
    print("upgrade check passed")


if __name__ == "__main__":
    {"prepare": prepare, "wait": wait, "check": check}[sys.argv[1]]()
