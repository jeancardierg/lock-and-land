"""The app's private channel keeps answering after clients misbehave (a killed window, a second start that gave up)."""
import socket
import sys
import threading
import time
from multiprocessing.connection import Client

import pytest

from lock_and_land.desktop import ipc

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="uses a Unix socket to play the rude client")


async def _app(scope, receive, send):
    if scope["path"] == "/slow":
        import asyncio
        await asyncio.sleep(1.0)
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"hi"})


@pytest.fixture
def server(tmp_path):
    s = ipc.Server(tmp_path, _app)
    yield tmp_path, s
    s.close()


def test_accept_survives_clients_that_leave_during_the_handshake(server):
    d, _ = server
    assert ipc.call(d, {"op": "ping"}, timeout=5)["ok"]
    for _ in range(5):
        so = socket.socket(socket.AF_UNIX)
        so.connect(ipc.address(d))
        so.close()
    time.sleep(0.3)
    assert any(t.name == "ipc" for t in threading.enumerate())
    assert ipc.call(d, {"op": "ping"}, wait=2, timeout=5)["ok"]


def test_client_leaving_before_the_answer_is_not_an_error(server, recwarn):
    d, _ = server
    errors = []
    old = threading.excepthook
    threading.excepthook = lambda a: errors.append(a.exc_type)
    try:
        c = Client(ipc.address(d), family="AF_UNIX", authkey=ipc._key_file(d).read_bytes())
        c.send({"op": "http", "method": "GET", "path": "/slow"})
        c.close()
        time.sleep(1.5)
    finally:
        threading.excepthook = old
    assert errors == []
    assert ipc.call(d, {"op": "ping"}, timeout=5)["ok"]


def test_call_gives_up_when_no_answer_comes(server):
    d, _ = server
    t0 = time.monotonic()
    with pytest.raises(ConnectionError):
        ipc.call(d, {"op": "http", "method": "GET", "path": "/slow"}, timeout=0.2)
    assert time.monotonic() - t0 < 1.0


def test_call_still_retries_while_the_app_starts(tmp_path):
    out = {}

    def later():
        time.sleep(0.8)
        out["s"] = ipc.Server(tmp_path, _app)
    threading.Thread(target=later, daemon=True).start()
    try:
        # the key file doesn't exist yet either: the retry covers that too
        assert ipc.call(tmp_path, {"op": "ping"}, wait=5, timeout=5)["ok"]
    finally:
        if "s" in out:
            out["s"].close()
