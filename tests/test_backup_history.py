"""Ponytail audit finding 4: backup rotation keeps a real week of history and the copies an update or a restore
still needs, however often "Back up now" is pressed."""
import json

from lock_and_land import backup
from lock_and_land.db import DB


def n(day, hhmm="0941"):
    return f"lock-and-land-{day}-{hhmm}.db"


def test_many_presses_today_keep_the_older_days():
    week = [n(f"202611{d:02d}") for d in range(27, 31)] + [n("20261201"), n("20261202"), n("20261203")]
    today = [n("20261204", f"{h:02d}00") for h in range(12)]       # Back up now pressed 12 times
    gone = backup.to_rotate(today + week, today="20261204")
    assert set(gone) == {n("20261204", "0000"), n("20261204", "0100")} | {n("20261127")}
    # kept: 10 of today + the newest of the 6 days before it (7 days with today)


def test_only_the_newest_of_an_older_day_is_kept():
    names = [n("20261203", "0941"), n("20261203", "1500"), n("20261202")]
    assert backup.to_rotate(names, today="20261204") == [n("20261203", "0941")]


def test_needed_backups_are_never_rotated():
    old = n("20261101")
    names = [old] + [n(f"202612{d:02d}") for d in range(1, 9)]
    assert old in backup.to_rotate(names, today="20261208")
    assert old not in backup.to_rotate(names, {old}, today="20261208")


def test_pre_update_backup_survives_daily_rotation(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "DATA", tmp_path)
    from lock_and_land import updater_install
    monkeypatch.setattr(updater_install, "updates_dir", lambda: tmp_path / "updates")
    db = DB(tmp_path / "lock-and-land.db")
    d = tmp_path / "backups"
    d.mkdir()
    pre = n("20261101")
    (d / pre).write_bytes(b"x")
    for day in range(1, 9):
        (d / n(f"202612{day:02d}")).write_bytes(b"x")
    (tmp_path / "updates").mkdir()
    (tmp_path / "updates" / "pending.json").write_text(json.dumps({"status": "installing", "backup": pre}))
    assert updater_install.load_pending()["backup"] == pre
    backup.daily(force=True)
    assert (d / pre).exists(), "the backup a rollback would restore was deleted"
    db.conn.close()


def test_staged_restore_backup_survives_rotation(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "DATA", tmp_path)
    DB(tmp_path / "lock-and-land.db")
    d = tmp_path / "backups"
    d.mkdir()
    for day in range(1, 10):
        (d / n(f"202611{day:02d}")).write_bytes(b"x")
    (tmp_path / "restore.pending").write_text(n("20261101"))
    backup.daily(force=True)
    assert (d / n("20261101")).exists()
