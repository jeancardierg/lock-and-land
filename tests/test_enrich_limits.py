"""Ponytail audit finding 3: fetching an ad page has a size cap and a total time limit, so one bad link can't fill
the memory or hold the ingest lock for hours."""
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import requests

from lock_and_land import enrich


@pytest.fixture
def local_is_public(monkeypatch):
    """The test server runs on this computer; let enrich treat it as a public ad host (the SSRF checks are tested
    in test_regress_known.py K-21)."""
    monkeypatch.setattr(enrich, "public_url", lambda u: True)
    monkeypatch.setattr(enrich, "_peer_allowed", lambda peer: True)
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


def _counting_server():
    hits = []

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(200); self.send_header("Content-Length", "6"); self.end_headers()
            self.wfile.write(b"secret")

        def log_message(self, *a):
            pass
    return _serve(H), hits


def _no_proxy(monkeypatch):
    for v in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "all_proxy",
              "no_proxy"):
        monkeypatch.delenv(v, raising=False)


def test_dns_rebinding_to_this_computer_is_refused_before_sending(monkeypatch):
    """Security re-audit S1: the name answers with a public address for the check and with 127.0.0.1 for the
    fetch. The connected address is checked before the request goes out, so the local service sees nothing."""
    _no_proxy(monkeypatch)
    s, hits = _counting_server()
    port = s.server_address[1]
    real = socket.getaddrinfo
    answers = iter(["93.184.215.14"])

    def fake(host, *a, **kw):
        if host == "jobs.example.com":
            ip = next(answers, "127.0.0.1")
            return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (ip, port))]
        return real(host, *a, **kw)
    monkeypatch.setattr(socket, "getaddrinfo", fake)
    try:
        with pytest.raises(Exception, match="non-public address"):
            enrich._get(f"http://jobs.example.com:{port}/job")
    finally:
        s.shutdown(); s.server_close()
    assert hits == []


def test_peer_check_fails_closed(monkeypatch):
    """No public_url shortcut at all: the connection itself refuses a name that resolves to this computer, and an
    unreadable peer address counts as refused."""
    _no_proxy(monkeypatch)
    monkeypatch.setattr(enrich, "public_url", lambda u: True)
    s, hits = _counting_server()
    port = s.server_address[1]
    real = socket.getaddrinfo
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **kw: real("127.0.0.1", *a, **kw)
                        if host == "jobs.example.com" else real(host, *a, **kw))
    try:
        with pytest.raises(Exception, match="non-public address"):
            enrich._get(f"http://jobs.example.com:{port}/job")

        def boom(peer):
            raise OSError("no peer")
        monkeypatch.setattr(enrich, "_peer_allowed", boom)
        with pytest.raises(Exception, match="non-public address"):
            enrich._get(f"http://jobs.example.com:{port}/job")
    finally:
        s.shutdown(); s.server_close()
    assert hits == []


def test_public_ip_rules():
    for bad in ("127.0.0.1", "10.0.0.5", "192.168.1.1", "169.254.169.254", "100.64.0.1", "224.0.0.1", "0.0.0.0",
                "240.0.0.1", "::1", "::", "fe80::1", "fc00::1", "ff02::1", "::ffff:127.0.0.1", "::ffff:192.168.0.1"):
        assert not enrich._public_ip(bad), bad
    for good in ("93.184.215.14", "2606:4700::1111", "::ffff:93.184.215.14"):
        assert enrich._public_ip(good), good
