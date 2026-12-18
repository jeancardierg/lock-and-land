"""Reliability finding R9: "Export backup" writes one file to a folder you pick (another drive, a USB stick) with a fresh
encrypted database backup, facts/, cv/ and config.yaml, and nothing else: no logs, caches, updates or secrets.
Compliance audit 5 (12 Dec 2026): the whole file is encrypted, so a lost stick shows no CV text."""
import io
import zipfile

import pytest
from fastapi.testclient import TestClient

from lock_and_land import backup, sqldb
from lock_and_land.db import DB
from lock_and_land.review.app import app

SECRET = "sk-test-not-a-real-secret-123"


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    data = h / "data"
    data.mkdir(parents=True)
    monkeypatch.setattr(backup, "DATA", data)
    DB(data / "lock-and-land.db").conn.close()
    (h / "facts").mkdir()
    (h / "facts" / "master_profile.json").write_text('{"name": "Alex Example"}', encoding="utf-8")
    (h / "cv").mkdir()
    (h / "cv" / "Alex_Example_CV.pdf").write_bytes(b"%PDF-1.4 fictional")
    (h / "config.yaml").write_text("profile:\n  name: Alex Example\n", encoding="utf-8")
    # never exported: old plain-text secret files, logs, caches, updates
    (h / ".env").write_text(f"JOOBLE_API_KEY={SECRET}\n", encoding="utf-8")
    (h / "token.json").write_text(SECRET, encoding="utf-8")
    (h / "facts" / ".env").write_text(SECRET, encoding="utf-8")
    for d in ("logs", "cache", "data/updates"):
        (h / d).mkdir(parents=True, exist_ok=True)
        (h / d / "x.txt").write_text(SECRET, encoding="utf-8")
    return h


def test_export_zip_has_the_data_and_no_secrets(home, tmp_path):
    out = tmp_path / "usb"
    out.mkdir()
    r = backup.export(out)
    raw = open(r["path"], "rb").read()
    assert b"Alex Example" not in raw and b"%PDF" not in raw and not raw.startswith(b"PK")  # sealed
    z = zipfile.ZipFile(io.BytesIO(backup.unseal(raw)))
    names = z.namelist()
    assert r["path"].endswith(".llbackup") and "LockAndLand-backup-" in r["path"]
    assert {"config.yaml", "facts/master_profile.json", "cv/Alex_Example_CV.pdf"} <= set(names)
    dbs = [n for n in names if n.startswith("data/backups/lock-and-land-") and n.endswith(".db")]
    assert len(dbs) == 1 and dbs[0] == f"data/backups/{r['database']}"
    if sqldb.enabled():
        assert not z.read(dbs[0]).startswith(sqldb.PLAIN_HEADER), "the exported database must stay encrypted"
    assert len(names) == 4, names
    assert all(SECRET.encode() not in z.read(n) for n in names)
    assert not list(out.glob("*.part"))


def test_export_refuses_a_folder_inside_the_data_folder(home):
    with pytest.raises(ValueError):
        backup.export(home / "cv")
    with pytest.raises(ValueError):
        backup.export("relative/folder")


def test_export_endpoint_has_the_write_guards(home, tmp_path):
    out = tmp_path / "usb"
    out.mkdir()
    c = TestClient(app, base_url="http://localhost")
    assert c.post("/api/connections/backup/export", json={"path": str(out)}).status_code == 403  # no X-Lock-And-Land
    assert c.post("/api/connections/backup/export", json={"path": str(out)},
                  headers={"X-Lock-And-Land": "1", "Host": "attacker.example"}).status_code == 403
    assert not list(out.iterdir())
    h = {"X-Lock-And-Land": "1"}
    assert c.post("/api/connections/backup/export", json={"path": str(home)}, headers=h).status_code == 400
    r = c.post("/api/connections/backup/export", json={"path": str(out)}, headers=h)
    assert r.status_code == 200 and len(list(out.glob("LockAndLand-backup-*.llbackup"))) == 1


def test_import_puts_an_export_back_on_a_new_computer(home, tmp_path):
    out = tmp_path / "usb"
    out.mkdir()
    r = backup.export(out)
    (home / "config.yaml").write_text("fresh install\n", encoding="utf-8")   # the new computer's own config
    (home / "cv" / "Alex_Example_CV.pdf").unlink()
    got = backup.import_export(r["path"])
    assert got["database"] == r["database"] and (home / "data" / "backups" / r["database"]).is_file()
    assert "Alex Example" in (home / "config.yaml").read_text(encoding="utf-8")
    assert (home / "cv" / "Alex_Example_CV.pdf").read_bytes() == b"%PDF-1.4 fictional"
    assert any(k.startswith("config.yaml.before-import-") for k in got["kept_aside"])   # nothing lost


def test_import_refuses_another_key_and_hostile_zips(home, tmp_path, monkeypatch):
    out = tmp_path / "usb"
    out.mkdir()
    r = backup.export(out)
    monkeypatch.setattr(sqldb, "db_key", lambda create=False: "ab" * 32)   # a different computer's key
    with pytest.raises(ValueError, match="another database key"):
        backup.import_export(r["path"])
    evil = tmp_path / "evil.zip"   # an old plain zip export is accepted, but only its known folders
    with zipfile.ZipFile(evil, "w") as z:
        z.writestr("../outside.txt", "x")
        z.writestr("data/lock-and-land.db", "x")
        z.writestr("startup/run.bat", "x")
        z.writestr("facts/ok.json", "{}")
    got = backup.import_export(evil)
    assert got["files"] == 1 and (home / "facts" / "ok.json").is_file()
    assert not (tmp_path / "outside.txt").exists() and not (home / "startup").exists()


def test_import_happens_in_the_window_after_the_native_confirm(home, tmp_path, monkeypatch):
    """No page request can name a file to import: only the window's own picker (Bridge.import_backup) can, and the
    unpack waits for the native Yes."""
    from lock_and_land.desktop import confirm, window
    out = tmp_path / "usb"
    out.mkdir()
    r = backup.export(out)
    monkeypatch.setattr(confirm, "ask", lambda q, d="": False)
    assert window.import_picked(r["path"])["ok"] is False
    monkeypatch.setattr(confirm, "ask", lambda q, d="": True)
    got = window.import_picked(r["path"])
    assert got["ok"] and got["database"] == r["database"]
    assert window.import_picked(str(tmp_path / "nothing.llbackup"))["ok"] is False
    c = TestClient(app, base_url="http://localhost")
    assert c.post("/api/connections/backup/import", json={"path": r["path"]},
                  headers={"X-Lock-And-Land": "1"}).status_code in (404, 405)
