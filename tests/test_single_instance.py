"""One app per data folder (desktop/single.py) and the restart that waits for the old instance to really exit."""
import subprocess
import sys
import textwrap
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

HOLDER = textwrap.dedent("""
    import sys, time
    sys.path.insert(0, sys.argv[2])
    from lock_and_land.desktop import single
    lock = single.acquire(sys.argv[1])
    print("held" if lock else "busy", flush=True)
    sys.stdin.readline()  # hold it until the test lets go (or kills us)
""")


def _holder(data: Path) -> subprocess.Popen:
    p = subprocess.Popen([sys.executable, "-c", HOLDER, str(data), str(ROOT)], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, text=True)
    assert p.stdout.readline().strip() == "held"
    return p


def test_lock_is_held_by_one_process_and_freed_when_it_dies(tmp_path):
    from lock_and_land.desktop import single
    p = _holder(tmp_path)
    try:
        assert single.acquire(tmp_path) is None  # the other app has it
    finally:
        p.kill()  # a crash or a force-close: the operating system lets go
        p.wait(10)
    lock = single.acquire(tmp_path)
    assert lock is not None
    lock.release()
    lock.release()  # twice is fine
    again = single.acquire(tmp_path)
    assert again is not None
    again.release()


def test_missing_data_folder_is_free_and_not_created(tmp_path):
    from lock_and_land.desktop import single
    lock = single.acquire(tmp_path / "nope")
    assert lock is not None and not (tmp_path / "nope").exists()
    lock.release()


def test_second_start_shows_the_running_app_and_exits(tmp_path, monkeypatch):
    from lock_and_land import backup
    from lock_and_land.config import DATA
    from lock_and_land.desktop import app
    monkeypatch.setattr(app.Tray, "_logging", lambda self: None)
    restored, shown = [], []
    monkeypatch.setattr(backup, "run_pending_restore", lambda: restored.append(1))
    monkeypatch.setattr(app, "_show_running", lambda d: shown.append(d) or True)
    monkeypatch.setenv("LOCK_AND_LAND_DESKTOP", "0")
    DATA.mkdir(parents=True, exist_ok=True)
    p = _holder(DATA)
    try:
        assert app.Tray().run() == 0
    finally:
        p.kill()
        p.wait(10)
    assert shown == [DATA] and not restored  # nothing touched the database of the running app


def test_restart_waits_for_the_lock_not_just_the_channel(tmp_path, monkeypatch):
    """The old instance closes its window channel a moment before its process ends: wait for the lock too."""
    from lock_and_land.desktop import app, ipc
    monkeypatch.setattr(ipc, "running", lambda d: False)  # channel already closed
    p = _holder(tmp_path)
    slept = []

    def sleep(s):
        slept.append(s)
        if len(slept) == 3:
            p.kill()  # the old process ends
            p.wait(10)
    monkeypatch.setattr(app, "time", types.SimpleNamespace(sleep=sleep))
    try:
        lock = app._wait_for_old(tmp_path, 60)
    finally:
        if p.poll() is None:
            p.kill()
    assert lock is not None and len(slept) == 3
    lock.release()


def test_restart_gives_up_when_the_old_instance_never_exits(tmp_path, monkeypatch):
    from lock_and_land.desktop import app, ipc
    monkeypatch.setattr(ipc, "running", lambda d: False)
    monkeypatch.setattr(app, "time", types.SimpleNamespace(sleep=lambda s: None))
    p = _holder(tmp_path)
    try:
        assert app._wait_for_old(tmp_path, 5) is None
    finally:
        p.kill()
        p.wait(10)
    assert app._restart_wait() >= 90 + app.Tray.GRACE + 15


def test_restart_with_a_running_old_instance_does_not_move_the_data_folder(monkeypatch):
    from lock_and_land.desktop import app, move
    moved = []
    monkeypatch.setattr(app, "_wait_for_old", lambda d, s: None)  # still there after the full wait
    monkeypatch.setattr(move, "run_pending", lambda: moved.append(1))
    monkeypatch.setattr(app, "Tray", lambda **k: type("T", (), {"run": lambda self: 0})())
    monkeypatch.delenv("LOCK_AND_LAND_HOME")
    app.main(["--restart"])
    assert not moved  # stays pending for the next start


def test_move_finds_the_same_home_as_config(tmp_path, monkeypatch):
    from lock_and_land import config
    from lock_and_land.desktop import move
    monkeypatch.setattr(move, "cfg_dir", lambda: tmp_path)
    monkeypatch.setattr(config, "app_config_dir", lambda: tmp_path)
    assert move.current_home() == config._home()  # LOCK_AND_LAND_HOME (tests)
    monkeypatch.delenv("LOCK_AND_LAND_HOME")
    monkeypatch.delenv("LOCK_AND_LAND_APP", raising=False)
    assert move.current_home() == config._home() == config.ROOT  # from source
    monkeypatch.setenv("LOCK_AND_LAND_APP", "1")
    assert move.current_home() == config._home()  # the platform default
    (tmp_path / "home.txt").write_text(str(tmp_path / "elsewhere"), encoding="utf-8")
    assert move.current_home() == config._home() == tmp_path / "elsewhere"


def test_restore_still_pending_after_a_failed_swap_and_files_put_back(tmp_path, monkeypatch):
    from lock_and_land import backup
    monkeypatch.setattr(backup, "DATA", tmp_path)
    monkeypatch.setattr(backup, "_health_file", lambda: tmp_path / "db_health.json")
    (tmp_path / "backups").mkdir()
    (tmp_path / "backups" / "lock-and-land-20261201-0900.db").write_bytes(b"backup")
    (tmp_path / "lock-and-land.db").write_bytes(b"current")
    (tmp_path / "lock-and-land.db-wal").write_bytes(b"wal")
    (tmp_path / "restore.pending").write_text("lock-and-land-20261201-0900.db", encoding="utf-8")

    def broken_copy(a, b):
        Path(b).write_bytes(b"half")
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(backup.shutil, "copy2", broken_copy)
    try:
        backup.run_pending_restore()
    except OSError:
        pass
    assert (tmp_path / "restore.pending").exists()
    assert (tmp_path / "lock-and-land.db").read_bytes() == b"current"
    assert (tmp_path / "lock-and-land.db-wal").read_bytes() == b"wal"
    monkeypatch.undo()
    monkeypatch.setattr(backup, "DATA", tmp_path)
    monkeypatch.setattr(backup, "_health_file", lambda: tmp_path / "db_health.json")
    assert backup.run_pending_restore()["restored"] == "lock-and-land-20261201-0900.db"  # next start: it works
    assert not (tmp_path / "restore.pending").exists()
    assert (tmp_path / "lock-and-land.db").read_bytes() == b"backup"
