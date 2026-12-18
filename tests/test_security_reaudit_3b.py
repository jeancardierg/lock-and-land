"""4 Dec re-audit: credential changes and the Google sign-in file need the native Yes, screenshots lose their
metadata, macOS dialogs take accented text, and two spots escape what they put in a page."""
import base64
import io
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from lock_and_land import feedback as F
from lock_and_land import secrets
from lock_and_land.desktop import confirm, window
from lock_and_land.review.app import app

ROOT = Path(__file__).resolve().parents[1]
H = {"X-Lock-And-Land": "1"}


def test_google_signin_file_needs_the_native_yes(monkeypatch):
    monkeypatch.setattr(confirm, "ask", lambda q, d="": False)
    c = TestClient(app, base_url="http://localhost")
    before = secrets.get("GMAIL_CLIENT")
    r = c.post("/api/connections/gmail/client", json={"json": '{"installed": {"client_id": "x"}}'}, headers=H)
    assert r.status_code == 403 and secrets.get("GMAIL_CLIENT") == before


def test_screenshot_exif_is_dropped():
    exif = Image.Exif()
    exif[0x010F] = "PhoneMaker"  # Make
    exif[0x8825] = {1: "N", 2: (40.0, 26.0, 46.0)}  # GPS
    src = io.BytesIO()
    Image.new("RGB", (8, 8), "blue").save(src, "JPEG", exif=exif)
    assert b"PhoneMaker" in src.getvalue()
    out = F._image({"type": "image/jpeg", "data": base64.b64encode(src.getvalue()).decode()}, 1)
    raw = base64.b64decode(out["data"])
    assert out["type"] == "image/jpeg" and b"PhoneMaker" not in raw and b"Exif" not in raw
    with Image.open(io.BytesIO(raw)) as im:
        assert not im.getexif() and im.size == (8, 8)


def test_screenshot_pillow_cannot_open_is_refused():
    import pytest
    bad = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\0" * 64).decode()
    with pytest.raises(F.ReportError, match="real image"):
        F._image({"type": "image/png", "data": bad}, 1)


def test_macos_dialog_script_keeps_accents_and_escapes_quotes(monkeypatch):
    seen = []

    class R:
        returncode, stdout = 0, "button returned:Allow"
    monkeypatch.setattr(confirm, "active", lambda: True)
    monkeypatch.setattr(confirm.sys, "platform", "darwin")
    monkeypatch.setattr(confirm.subprocess, "run", lambda cmd, **k: seen.append(cmd[2]) or R())
    assert confirm.ask('¿Enviar a José "Pepe"?', "C:\\carpeta\x07fin")
    script = seen[0]
    assert '"¿Enviar a José \\"Pepe\\"?\n\nC:\\\\carpeta fin"' in script and "\\u00" not in script


def test_review_page_escapes_the_answer_source():
    page = (ROOT / "lock_and_land" / "review" / "index.html").read_text(encoding="utf-8")
    assert 'class="src ${esc(a.source)}"' in page and 'class="src ${a.source}"' not in page


def test_window_shim_escapes_script_end_in_the_path():
    out = window.inject("<html><head></head></html>", "/x</script><img src=x onerror=alert(1)>#</script>")
    assert "</script><img" not in out and out.count("</script>") == window.SHIM.count("</script>")
