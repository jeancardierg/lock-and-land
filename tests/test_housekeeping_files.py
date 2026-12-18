"""Reliability re-audit R6, R8, R10: files in data/ that grew or stayed forever."""
import sys
import traceback

from lock_and_land import backup, secrets, tasks
from lock_and_land.db import DB


def test_console_log_rotates_and_redacts(tmp_path):
    con = secrets.console_stream(tmp_path / "console.log")
    try:
        con.write("GET https://api.example.com/v1?app_key=deadbeef99secret&what=it\n")
        try:
            raise ValueError("boom")
        except ValueError:
            traceback.print_exc(file=con)       # crash tracebacks are still captured
        for _ in range(60_000):                 # ~6 MB of print() output: past the 5 MB limit
            print("x" * 100, file=con)
        con.flush()
    finally:
        con._h.close()
    text = "".join(f.read_text(encoding="utf-8") for f in tmp_path.glob("console.log*"))
    assert (tmp_path / "console.log.1").exists(), "console.log was not rotated"
    assert (tmp_path / "console.log").stat().st_size <= 5_000_000
    assert "deadbeef99secret" not in text and "app_key=[redacted]" in text
    assert "ValueError: boom" in text and "Traceback" in text


def test_console_stream_works_as_stderr(tmp_path, monkeypatch):
    con = secrets.console_stream(tmp_path / "console.log")
    monkeypatch.setattr(sys, "stderr", con)
    print("partial", end="", file=sys.stderr)
    print(" line", file=sys.stderr)
    con._h.close()
    assert (tmp_path / "console.log").read_text(encoding="utf-8").splitlines() == ["partial line"]


def test_old_browser_files_are_removed(tmp_path):
    for side in ("", "-wal", "-shm"):
        (tmp_path / f"queue_browser.db{side}").write_bytes(b"x")
    (tmp_path / "browser" / "Default").mkdir(parents=True)
    (tmp_path / "browser" / "Default" / "Cookies").write_bytes(b"x")
    (tmp_path / "queue_main.db").write_bytes(b"x")
    tasks.remove_old_browser_files(tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["queue_main.db"]
    tasks.remove_old_browser_files(tmp_path)    # nothing left: no error


def test_only_the_newest_replaced_database_is_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "DATA", tmp_path)
    db = DB(tmp_path / "lock-and-land.db")
    for stamp in ("20261101-090000", "20261120-101500", "20261203-174512"):
        for side in ("", "-wal"):
            (tmp_path / f"lock-and-land.db.replaced-{stamp}{side}").write_bytes(b"x")
    backup.daily(force=True)
    db.conn.close()
    assert sorted(p.name for p in tmp_path.glob("lock-and-land.db.replaced-*")) == [
        "lock-and-land.db.replaced-20261203-174512", "lock-and-land.db.replaced-20261203-174512-wal"]
