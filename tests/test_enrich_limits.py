"""Ponytail audit finding 3: fetching an ad page has a size cap and a total time limit, so one bad link can't fill
the memory or hold the ingest lock for hours."""
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import requests

from jobhunter import enrich


@pytest.fixture
def local_is_public(monkeypatch):
    """The test server runs on this computer; let enrich treat it as a public ad host (the SSRF checks are tested
    in test_regress_known.py K-21)."""
    monkeypatch.setattr(enrich, "public_url", lambda u: True)
    monkeypatch.setattr(enrich, "_public_peer", lambda r: True)
    for v in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")


def _serve(handler):
    s = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


def test_normal_ad_page_is_read(local_is_public):
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200); self.send_header("Content-Length", "11"); self.end_headers()
            self.wfile.write(b"<p>Job</p>\n")

        def log_message(self, *a):
            pass
    s = _serve(H)
    try:
        assert enrich._get(f"http://127.0.0.1:{s.server_address[1]}/job").text == "<p>Job</p>\n"
    finally:
        s.shutdown(); s.server_close()


def test_huge_ad_page_is_refused(local_is_public, monkeypatch):
    monkeypatch.setattr(enrich, "MAX_BYTES", 300_000)

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200); self.end_headers()
            try:
                for _ in range(100):           # 6.4 MB without a Content-Length
                    self.wfile.write(b"x" * 64_000)
            except OSError:
                pass

        def log_message(self, *a):
            pass
    s = _serve(H)
    try:
        with pytest.raises(ValueError, match="too big"):
            enrich._get(f"http://127.0.0.1:{s.server_address[1]}/big.iso")
    finally:
        s.shutdown(); s.server_close()


def test_trickling_ad_page_stops_at_the_total_limit(local_is_public, monkeypatch):
    monkeypatch.setattr(enrich, "BODY_SECONDS", 1)
    srv = socket.socket(); srv.bind(("127.0.0.1", 0)); srv.listen(1)

    def run():
        c, _ = srv.accept()
        c.recv(65536)
        c.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Length: 100000\r\n\r\n")
        end = time.time() + 5
        try:
            while time.time() < end:           # one byte every 0.2 s: never idle long enough for a read timeout
                c.sendall(b" "); time.sleep(0.2)
        except OSError:
            pass
        c.close()
    threading.Thread(target=run, daemon=True).start()
    t0 = time.time()
    try:
        with pytest.raises(requests.Timeout, match="too slow"):
            enrich._get(f"http://127.0.0.1:{srv.getsockname()[1]}/job")
    finally:
        srv.close()
    assert time.time() - t0 < 3
