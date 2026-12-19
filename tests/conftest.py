"""Test setup: an in-memory keychain so no test touches the real OS keychain, and a throwaway data folder so tests
never write (or encrypt with a test key) anything in a real install's data/ folder."""
import os
import shutil
import tempfile
from pathlib import Path

_fixtures = Path(__file__).resolve().parent / "fixtures"
_home = Path(tempfile.mkdtemp(prefix="lock-and-land-test-home-"))
# Tests always use the fictional sample profile and CVs in tests/fixtures (Alex Example), never your own files,
# so they give the same result on every machine and in CI. config.example.yaml is the config.
for d in ("cv", "facts"):
    shutil.copytree(_fixtures / d, _home / d)
os.environ["LOCK_AND_LAND_HOME"] = str(_home)
os.environ.setdefault("LOCK_AND_LAND_LANG", "en")  # tests check English text whatever the computer's language

import keyring  # noqa: E402
from keyring.backend import KeyringBackend  # noqa: E402


class MemoryKeyring(KeyringBackend):
    priority = 1

    def __init__(self):
        super().__init__()
        self.store = {}

    def get_password(self, service, username):
        return self.store.get((service, username))

    def set_password(self, service, username, password):
        self.store[(service, username)] = password

    def delete_password(self, service, username):
        from keyring.errors import PasswordDeleteError
        if (service, username) not in self.store:
            raise PasswordDeleteError(username)
        del self.store[(service, username)]


keyring.set_keyring(MemoryKeyring())

# Tests never show real Windows notifications: the update tests popped "Lock & Land was updated to 0.9.0" on Phoenix.
import sys  # noqa: E402
import types  # noqa: E402

_toasts = types.SimpleNamespace(sent=[])
_toasts.notify = lambda *a, **k: _toasts.sent.append(a)
sys.modules["win11toast"] = _toasts


# Tests never reach the internet (compliance audit 12 Dec 2026, finding 14): a test that forgets to fake a job site,
# map tiles or an update check fails here instead of quietly sending a request from CI or the developer's PC.
# Only connections to this computer's own loopback addresses (and local sockets) pass.
# LOCK_AND_LAND_TEST_NETWORK=1 lifts it for a deliberate live check.
if os.environ.get("LOCK_AND_LAND_TEST_NETWORK") != "1":
    import ipaddress  # noqa: E402
    import socket  # noqa: E402

    _real_connect, _real_connect_ex = socket.socket.connect, socket.socket.connect_ex

    def _check(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6) and isinstance(address, tuple):
            try:
                local = ipaddress.ip_address(str(address[0]).split("%", 1)[0]).is_loopback
            except ValueError:
                local = str(address[0]).lower() == "localhost"
            if not local:
                raise ConnectionRefusedError(f"tests never reach the internet (blocked {address[0]}); fake this "
                                             f"request")

    def _connect(self, address):
        _check(self, address)
        return _real_connect(self, address)

    def _connect_ex(self, address):
        _check(self, address)
        return _real_connect_ex(self, address)

    socket.socket.connect, socket.socket.connect_ex = _connect, _connect_ex
