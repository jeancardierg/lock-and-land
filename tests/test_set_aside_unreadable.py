"""Phoenix logs, 16-19 Dec 2026: a Delete everything in a build from before the pending-erase fix removed the database
key but left data/ behind. Every start since made a new key, couldn't open queue_main.db and stopped ("Background
workers failed to start ... Restore the recovery key"), with no old key left to restore."""
import pytest

from lock_and_land import connections, secrets, sqldb, tasks
from lock_and_land.config import ROOT

pytestmark = pytest.mark.skipif(not sqldb.enabled(), reason="needs the encrypted database (sqlcipher3)")
OLD, NEW = "a1" * 32, "b2" * 32


def _db(path, key):
    secrets.set("DB_KEY", key)
    c = sqldb.connect(path)
    c.execute("CREATE TABLE IF NOT EXISTS t (x)")
    c.execute("INSERT INTO t VALUES (1)")
    c.commit()
    c.close()


@pytest.fixture
def data(tmp_path, monkeypatch):
    d = tmp_path / "data"
    (d / "backups").mkdir(parents=True)
    monkeypatch.setattr(connections, "DATA", d)
    _db(d / "lock-and-land.db", OLD)
    _db(d / "queue_main.db", OLD)
    _db(d / "backups" / "lock-and-land-20261216-0841.db", OLD)
    secrets.set("DB_KEY", NEW)   # the key made at the next start
    yield d
    secrets.delete("DB_KEY")


def test_start_sets_aside_databases_the_key_cannot_open(data):
    moved = connections.fit_data_to_key()
    assert moved and moved.parent == data and moved.name.startswith(connections.SET_ASIDE)
    assert not list(data.glob("*.db")) and not (data / "backups").exists()   # the app starts fresh
    assert {"lock-and-land.db", "queue_main.db", "backups"} <= {f.name for f in moved.iterdir()}   # kept, not deleted


def test_restored_recovery_key_brings_set_aside_data_back(data):
    connections.fit_data_to_key()
    _db(data / "lock-and-land.db", NEW)       # the fresh start's database
    assert connections.restore_key(OLD)["ok"]  # accepted: it opens the set-aside data
    connections.fit_data_to_key()             # the next start
    assert sqldb.opens(data / "lock-and-land.db", OLD) and (data / "backups").is_dir()
    assert any(sqldb.opens(d / "lock-and-land.db", NEW) for d in data.glob(connections.SET_ASIDE + "*"))
    with pytest.raises(ValueError):
        connections.restore_key("c3" * 32)


def test_start_leaves_data_the_key_opens_alone(data):
    secrets.set("DB_KEY", OLD)
    assert connections.fit_data_to_key() is None and (data / "lock-and-land.db").exists()


def test_queue_written_with_another_key_is_set_aside(data):
    """With the main database fine, a queue the key can't open (it only holds pending work) no longer stops the
    workers: the old check skipped any error that mentioned the keychain, which the wrong-key error always does."""
    q = data / "queue_main.db"
    tasks._usable_queue(q)
    assert not q.exists() and list(data.glob("queue_main.db.corrupt-*"))


def test_tests_never_show_real_windows_notifications(monkeypatch):
    """Phoenix 19 Dec 01:16: the test run showed "Lock & Land was updated to 0.9.0" (the tests' made-up version)."""
    import sys

    from lock_and_land import notify
    monkeypatch.setattr(notify.sys, "platform", "win32")
    fake = sys.modules["win11toast"]
    assert not hasattr(fake, "__file__")   # the stand-in from conftest.py, not the real package
    assert notify.toast("Lock & Land was updated to 0.9.0", "test") and fake.sent[-1][0].endswith("0.9.0")


def test_start_checks_the_key_before_anything_opens_a_database():
    src = (ROOT / "lock_and_land" / "desktop" / "app.py").read_text(encoding="utf-8")
    assert src.index("fit_data_to_key()") < src.index("self._rename_leftovers()") < src.index("self._start_workers()")
