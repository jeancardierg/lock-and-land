"""Update check (lock_and_land/updater.py): signed manifests only, GitHub hosts only, ETag, rate limits, versions, and
nothing at all for Store builds. No network: a fake session answers every request."""
import base64
import json

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from lock_and_land import notify, updater


def _keypair():
    k = Ed25519PrivateKey.generate()
    pub = k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return k, base64.b64encode(pub).decode()


KEY, PUB = _keypair()
OTHER, OTHER_PUB = _keypair()
SHA = "ab" * 32


def manifest(version="0.9.0", **extra) -> bytes:
    m = {"version": version, "channel": "stable", "min_supported": None,
         "notes": {"en": "New things", "es": "Cosas nuevas"},
         "files": {"windows-x64": {"name": f"LockAndLand-setup-{version}.exe", "size": 123, "sha256": SHA},
                   "macos-arm64": {"name": f"LockAndLand-{version}.dmg", "size": 456, "sha256": SHA}}}
    m.update(extra)
    return json.dumps(m).encode()


def sig(data: bytes, key=KEY) -> bytes:
    return base64.b64encode(key.sign(data))


class Resp:
    def __init__(self, status=200, body=b"", headers=None):
        self.status_code, self._body, self.headers = status, body, headers or {}

    def iter_content(self, n):
        yield self._body

    def close(self):
        pass


class Session:
    """Maps URL -> Resp (or a list of Resps served in order). Records every request."""

    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def get(self, url, headers=None, timeout=None, allow_redirects=True, stream=False):
        assert allow_redirects is False  # every hop is checked by hand
        self.calls.append((url, dict(headers or {})))
        r = self.routes.get(url)
        if r is None:
            raise ConnectionError("offline")
        return r.pop(0) if isinstance(r, list) else r


def good_routes(data=None, etag='"v1"'):
    data = data or manifest()
    return {updater.STABLE_URL: Resp(200, data, {"ETag": etag}),
            updater.STABLE_URL + ".sig": Resp(200, sig(data))}


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    monkeypatch.setattr(updater, "PUBLIC_KEYS", [PUB])
    monkeypatch.setattr(updater, "__version__", "0.5.4")
    monkeypatch.setenv("LOCK_AND_LAND_INSTALL_KIND", "installer")
    monkeypatch.setattr(updater, "platform_key", lambda: "windows-x64")
    updater._state_path().unlink(missing_ok=True)
    yield
    updater._state_path().unlink(missing_ok=True)


CFG = {"updates": {"channel": "stable", "mode": "ask"}}


def test_versions_order_including_betas():
    p = updater.parse
    assert p("v0.6.0-beta.1") < p("v0.6.0") < p("0.6.1") < p("v1.0.0")
    assert p("0.5.10") > p("0.5.9")
    assert p("not a version") is None and p("") is None


def test_newer_signed_release_is_offered():
    info = updater.check(CFG, session=Session(good_routes()))
    assert info["available"] and info["latest"] == "0.9.0" and info["has_build"]
    assert info["notes"] == "New things" and not info["security"]
    assert info["release_url"].endswith("/releases/tag/v0.9.0")


def test_same_or_older_version_is_not_offered():
    assert not updater.check(CFG, session=Session(good_routes(manifest("0.5.4"))))["available"]
    assert not updater.check(CFG, force=True, session=Session(good_routes(manifest("0.5.0"))))["available"]


@pytest.mark.parametrize("bad", ["wrong_key", "tampered", "garbage"])
def test_bad_signature_is_refused(bad):
    data = manifest()
    s = {"wrong_key": sig(data, OTHER), "tampered": sig(manifest("0.9.1")), "garbage": b"not base64!!"}[bad]
    routes = {updater.STABLE_URL: Resp(200, data), updater.STABLE_URL + ".sig": Resp(200, s)}
    info = updater.check(CFG, session=Session(routes))
    assert not info["available"] and info["error"]


def test_spare_key_also_verifies(monkeypatch):
    monkeypatch.setattr(updater, "PUBLIC_KEYS", [OTHER_PUB, PUB])
    assert updater.check(CFG, session=Session(good_routes()))["available"]


@pytest.mark.parametrize("change", [
    {"files": {"windows-x64": {"name": "../evil.exe", "size": 1, "sha256": SHA}}},
    {"files": {"windows-x64": {"name": "a.exe", "size": 1, "sha256": "xyz"}}},
    {"files": {"plan9": {"name": "a.exe", "size": 1, "sha256": SHA}}},
    {"files": {"windows-x64": {"name": "a.exe", "size": 0, "sha256": SHA}}},
    {"version": "latest"},
    {"min_supported": "soon"},
])
def test_malformed_manifest_is_refused(change):
    data = manifest(**change)
    with pytest.raises(updater.UpdateError):
        updater.verify(data, sig(data), [PUB])


def test_other_hosts_and_http_are_refused():
    data = manifest()
    s = Session({updater.STABLE_URL: Resp(302, b"", {"Location": "https://evil.example.com/m.json"})})
    info = updater.check(CFG, session=s)
    assert not info["available"] and "refused update host" in info["error"]
    with pytest.raises(updater.UpdateError):
        updater._check_url("http://github.com/x")
    # a redirect to GitHub's asset host is followed
    asset = "https://release-assets.githubusercontent.com/x/release-manifest.json"
    s = Session({updater.STABLE_URL: Resp(302, b"", {"Location": asset}), asset: Resp(200, data),
                 updater.STABLE_URL + ".sig": Resp(200, sig(data))})
    assert updater.check(CFG, force=True, session=s)["available"]


def test_etag_304_keeps_the_cached_manifest():
    updater.check(CFG, session=Session(good_routes()))
    s = Session({updater.STABLE_URL: Resp(304)})
    info = updater.check(CFG, force=True, session=s)
    assert info["available"] and info["latest"] == "0.9.0"
    assert s.calls[0][1].get("If-None-Match") == '"v1"' and len(s.calls) == 1


def test_rate_limit_waits_and_does_not_retry(monkeypatch):
    s = Session({updater.STABLE_URL: Resp(403, b"", {"x-ratelimit-reset": "9999999999"})})
    info = updater.check(CFG, session=s)
    assert info["error"] == "rate_limited"
    s2 = Session(good_routes())
    updater.check(CFG, session=s2, now=updater.load_state()["last_check"] + updater.MIN_GAP + 1)
    assert s2.calls == []  # still waiting for the reset time


def test_offline_is_quiet_and_checks_are_spaced():
    info = updater.check(CFG, session=Session({}))
    assert info["error"] == "offline" and not info["available"]
    s = Session(good_routes())
    updater.check(CFG, session=s)  # within 6 hours: no request
    assert s.calls == []
    assert updater.check(CFG, force=True, session=s)["available"]  # Check now


def test_store_builds_never_check(monkeypatch):
    monkeypatch.setenv("LOCK_AND_LAND_INSTALL_KIND", "store")
    s = Session(good_routes())
    info = updater.check(CFG, force=True, session=s)
    assert s.calls == [] and info["disabled"] == "store" and not info["available"]


def test_no_key_or_channel_off_means_no_check(monkeypatch):
    s = Session(good_routes())
    assert updater.check({"updates": {"channel": "off", "mode": "ask"}}, force=True, session=s)["disabled"] == "off"
    monkeypatch.setattr(updater, "PUBLIC_KEYS", [])
    assert updater.check(CFG, force=True, session=s)["disabled"] == "no_key"
    assert s.calls == []


def test_skip_this_version():
    updater.check(CFG, session=Session(good_routes()))
    updater.skip("0.9.0")
    assert not updater.view(CFG)["available"]
    updater.check(CFG, force=True, session=Session(good_routes(manifest("0.9.1"), etag='"v2"')))
    assert updater.view(CFG)["available"]


def test_security_fix_flag():
    info = updater.check(CFG, session=Session(good_routes(manifest(min_supported="0.6.0"))))
    assert info["available"] and info["security"]


def test_beta_is_not_selectable_yet():
    with pytest.raises(ValueError):
        updater.validate_settings({"channel": "beta", "mode": "ask"})
    assert updater.settings({"updates": {"channel": "beta"}})["channel"] == "stable"
    assert updater.validate_settings({"channel": "off", "mode": "notify"}) == {"channel": "off", "mode": "notify"}


def test_beta_channel_picks_newest_release_with_a_manifest(monkeypatch):
    monkeypatch.setattr(updater, "BETA_AVAILABLE", True)
    data = manifest("0.9.0b1")
    rel = lambda tag, files, pre=True, draft=False: {
        "tag_name": tag, "prerelease": pre, "draft": draft,
        "assets": [{"name": n, "browser_download_url": f"https://github.com/r/{tag}/{n}"} for n in files]}
    listing = [rel("v1.0.0", [updater.MANIFEST, updater.SIGNATURE], draft=True),
               rel("v0.9.0-beta.2", ["LockAndLand-setup-0.9.0b2.exe"]),
               rel("v0.9.0-beta.1", [updater.MANIFEST, updater.SIGNATURE]),
               rel("v0.8.0", [updater.MANIFEST, updater.SIGNATURE], pre=False)]
    s = Session({updater.API_RELEASES: Resp(200, json.dumps(listing).encode()),
                 f"https://github.com/r/v0.9.0-beta.1/{updater.MANIFEST}": Resp(200, data),
                 f"https://github.com/r/v0.9.0-beta.1/{updater.SIGNATURE}": Resp(200, sig(data))})
    info = updater.check({"updates": {"channel": "beta", "mode": "ask"}}, session=s)
    assert info["available"] and info["latest"] == "0.9.0b1"


def test_notifies_once_per_version_with_telegram_off_by_default(monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "_deliver", lambda cfg, ch, t, b, path="/": sent.append((ch, t)) or True)
    monkeypatch.setattr(notify, "in_quiet", lambda p, at=None: False)
    info = updater.check(CFG, session=Session(good_routes()))
    assert updater.maybe_notify(CFG, info) and not updater.maybe_notify(CFG, info)
    assert sent == [("desktop", "Lock & Land 0.9.0 is available")]
    assert notify.prefs({})["events"]["update_available"]["telegram"] == "off"


def test_signing_script_round_trip(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    (tmp_path / "LockAndLand-setup-9.9.9.exe").write_bytes(b"x" * 10)
    raw = KEY.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                            serialization.NoEncryption())
    env = dict(os.environ, UPDATE_SIGNING_KEY=base64.b64encode(raw).decode())
    script = [sys.executable, str(root / "packaging" / "update_signing.py")]
    out = tmp_path / "release-manifest.json"
    subprocess.run(script + ["manifest", "--version", "v9.9.9", "--dist", str(tmp_path)], check=True, env=env)
    subprocess.run(script + ["sign", str(out)], check=True, env=env)
    m = updater.verify(out.read_bytes(), (tmp_path / "release-manifest.json.sig").read_bytes(), [PUB])
    assert m["version"] == "9.9.9" and m["files"]["windows-x64"]["size"] == 10


def _in_days(n: int) -> str:
    import datetime
    return (datetime.datetime.now(datetime.timezone.utc).date() + datetime.timedelta(days=n)).isoformat()


@pytest.mark.parametrize("days,offered", [(-1, False), (0, True), (30, True), (None, True)])
def test_expired_manifest_offers_nothing(days, offered):
    """Security re-audit S9: a replayed old manifest past its "expires" day is not an update (and no error)."""
    extra = {} if days is None else {"expires": _in_days(days)}  # dated when the test runs, not when it's collected
    info = updater.check(CFG, session=Session(good_routes(manifest(**extra))))
    assert info["available"] is offered and info["error"] == ""


@pytest.mark.parametrize("bad", ["2026-13-01", "next week", "2026-1-5", 20261231, ""])
def test_malformed_expires_is_refused(bad):
    info = updater.check(CFG, session=Session(good_routes(manifest(expires=bad))))
    assert not info["available"] and "expires" in info["error"]
