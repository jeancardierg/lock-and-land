"""Reliability finding R9: "Export backup" writes one zip to a folder you pick (another drive, a USB stick) with a fresh
encrypted database backup, facts/, cv/ and config.yaml, and nothing else: no logs, caches, updates or secrets."""
import zipfile

import pytest
from fastapi.testclient import TestClient

from jobhunter import backup, sqldb
from jobhunter.db import DB
from jobhunter.review.app import app

SECRET = "sk-test-not-a-real-secret-123"


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    data = h / "data"
    data.mkdir(parents=True)
    monkeypatch.setattr(backup, "DATA", data)
    DB(data / "jobhunter.db").conn.close()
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
    z = zipfile.ZipFile(r["path"])
    names = z.namelist()
    assert r["path"].endswith(".zip") and "LockAndLand-backup-" in r["path"]
    assert {"config.yaml", "facts/master_profile.json", "cv/Alex_Example_CV.pdf"} <= set(names)
    dbs = [n for n in names if n.startswith("data/backups/jobhunter-") and n.endswith(".db")]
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
    assert c.post("/api/connections/backup/export", json={"path": str(out)}).status_code == 403  # no X-Jobhunter
    assert c.post("/api/connections/backup/export", json={"path": str(out)},
                  headers={"X-Jobhunter": "1", "Host": "attacker.example"}).status_code == 403
    assert not list(out.iterdir())
    h = {"X-Jobhunter": "1"}
    assert c.post("/api/connections/backup/export", json={"path": str(home)}, headers=h).status_code == 400
    r = c.post("/api/connections/backup/export", json={"path": str(out)}, headers=h)
    assert r.status_code == 200 and len(list(out.glob("LockAndLand-backup-*.zip"))) == 1
