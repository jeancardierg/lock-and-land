"""Regression tests for the ISO 27001 / GDPR / CIS Controls IG2 gap audit of 12 Dec 2026 (docs/COMPLIANCE.md).
One test (or more) per finding, so a promise in PRIVACY.md, SECURITY.md or the pipeline can't silently stop being
true. Findings 2 (report retention) and 5 (encrypted export) are tested in test_feedback_script.py and
test_backup_export.py."""
import importlib.util
import json
import logging
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import requests
import yaml

from lock_and_land import audit, connections, folder_access, secrets

ROOT = Path(__file__).resolve().parents[1]
PRIVACY = (ROOT / "PRIVACY.md").read_text(encoding="utf-8")
PRIVACIDAD = (ROOT / "PRIVACIDAD.md").read_text(encoding="utf-8")
SECURITY = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
COMPLIANCE = (ROOT / "docs" / "COMPLIANCE.md").read_text(encoding="utf-8")


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _workflow(name):
    return yaml.safe_load((ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8"))


# ---------------- 1: GDPR Art. 13 items for Report a problem ----------------

def test_1_privacy_page_names_controller_basis_recipients_transfers_and_retention():
    for page, words in ((PRIVACY, ["The Lock & Land maintainer (GitHub: jeancardierg)", "Art. 6(1)(b)", "Art. 6(1)(f)",
                                   "Google", "Anthropic", "United States", "180 days", "AEPD"]),
                        (PRIVACIDAD, ["El responsable de mantener Lock & Land (GitHub: jeancardierg)", "art. 6.1.b",
                                      "art. 6.1.f", "Google", "Anthropic", "Estados Unidos", "180 días", "AEPD"])):
        missing = [w for w in words if w not in page]
        assert not missing, missing
    assert "deleted once no longer needed" not in PRIVACY  # the old vague promise


def test_1_no_new_personal_data_in_the_privacy_pages():
    # the controller is named by the public GitHub login only (already in LICENSE), never a full name or address
    assert "Cardier" not in PRIVACY + PRIVACIDAD + SECURITY + COMPLIANCE
    assert "hotmail" not in (PRIVACY + PRIVACIDAD + SECURITY + COMPLIANCE).lower()


# ---------------- 3: third-party licence notices in every installer ----------------

def _locked_here() -> set[str]:
    from packaging.markers import Marker
    sbom = _load("sbom", "packaging/sbom.py")
    tpn = _load("third_party_notices", "packaging/third_party_notices.py")
    out = set()
    for p in sbom.locked():
        if p["marker"] and not Marker(p["marker"]).evaluate():
            continue
        out.add(tpn.norm(p["name"]))
    return out - tpn.NOT_BUNDLED


def test_3_notices_list_every_bundled_package_with_a_licence(tmp_path):
    tpn = _load("third_party_notices", "packaging/third_party_notices.py")
    from importlib import metadata
    installed = {tpn.norm(d.metadata["Name"]) for d in metadata.distributions() if d.metadata.get("Name")}
    text = tpn.write(tmp_path / "N.txt").read_text(encoding="utf-8")
    summary = text[text.index("Summary"):text.index("=" * 78)]
    listed = {tpn.norm(line.split(" ", 1)[0]) for line in summary.splitlines()[2:] if line.strip()}
    want = _locked_here() & installed
    assert want and not (want - listed), sorted(want - listed)
    for name in ("fpdf2", "pystray", "certifi", "cryptography"):   # LGPL / MPL / Apache: the ones that ask most
        if name in installed:
            assert re.search(rf"(?im)^{name} \S+: \S", summary), name
    for native in ("SQLCipher", "OpenSSL", "Python", "Leaflet"):
        assert native in text
    assert "MIT License" in text and "Permission is hereby granted" in text


def test_3_every_installer_bundles_the_notices():
    spec = (ROOT / "packaging" / "lock-and-land.spec").read_text(encoding="utf-8")
    assert "third_party_notices.py" in spec and "THIRD-PARTY-NOTICES.txt" in spec and '"LICENSE"' in spec
    assert "THIRD-PARTY-NOTICES.txt" in (ROOT / "packaging" / "lock-and-land.iss").read_text(encoding="utf-8")


# ---------------- 4: the data folder is private to its owner ----------------

def _mkdir_with_umask(path, mask):
    old = os.umask(mask)
    try:
        path.mkdir()
    finally:
        os.umask(old)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
def test_4_posix_data_folder_becomes_owner_only(tmp_path):
    home = tmp_path / "ll"
    _mkdir_with_umask(home, 0o022)   # what a default umask makes: group- and world-readable
    assert stat.S_IMODE(home.stat().st_mode) & 0o077
    assert folder_access.restrict(home) == "changed"
    assert stat.S_IMODE(home.stat().st_mode) == 0o700
    assert folder_access.restrict(home) == "ok"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
def test_4_ensure_home_makes_the_real_data_folder_private(tmp_path, monkeypatch):
    home = tmp_path / "home"
    _mkdir_with_umask(home, 0o002)
    monkeypatch.setattr(connections, "HOME", home)
    connections.ensure_home()
    assert stat.S_IMODE(home.stat().st_mode) == 0o700


def test_4_windows_folder_outside_the_profile_gets_an_owner_only_acl(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(folder_access.sys, "platform", "win32")
    monkeypatch.setattr(folder_access, "_user_sid", lambda: "S-1-5-21-1-2-3-1001")
    monkeypatch.setattr(folder_access.subprocess, "run",
                        lambda cmd, **kw: calls.append(cmd) or subprocess.CompletedProcess(cmd, 0, "", ""))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "profile"))
    outside = tmp_path / "D" / "lock-and-land"
    outside.mkdir(parents=True)
    assert folder_access.restrict(outside) == "changed"
    assert calls[0][:4] == ["icacls", str(outside), "/inheritance:r", "/grant:r"]
    assert "*S-1-5-21-1-2-3-1001:(OI)(CI)F" in calls[0] and "*S-1-5-18:(OI)(CI)F" in calls[0]
    grants = [c for c in calls[0] if ":(" in c]
    assert grants == ["*S-1-5-21-1-2-3-1001:(OI)(CI)F", "*S-1-5-18:(OI)(CI)F"]  # nobody else (no Users group)
    assert folder_access.restrict(outside) == "ok" and len(calls) == 1  # remembered: once per folder
    inside = tmp_path / "profile" / "AppData" / "Local" / "lock-and-land"
    inside.mkdir(parents=True)
    assert folder_access.restrict(inside) == "ok" and len(calls) == 1  # the profile is already private


@pytest.mark.skipif(sys.platform != "win32", reason="real icacls")
def test_4_windows_real_icacls_removes_other_users(tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "elsewhere"))
    d = tmp_path / "data-outside"
    d.mkdir()
    assert folder_access.restrict(d) == "changed"
    acl = subprocess.run(["icacls", str(d)], capture_output=True, text=True).stdout
    assert "Authenticated Users" not in acl and "BUILTIN\\Users" not in acl and "Everyone" not in acl


def test_4_restrict_never_raises(tmp_path):
    assert folder_access.restrict(tmp_path / "missing").startswith("skipped")


# ---------------- 6 and 7: CodeQL, SBOM and build provenance ----------------

_PINNED = re.compile(r"^[\w.\-]+/[\w.\-/]+@[0-9a-f]{40}$")


def test_6_codeql_scans_every_change_with_pinned_actions_and_a_read_only_token():
    wf = _workflow("codeql.yml")
    on = wf[True] if True in wf else wf["on"]   # YAML reads the key `on` as True
    assert {"pull_request", "push", "schedule"} <= set(on)
    assert wf["permissions"] == {"contents": "read"}
    job = wf["jobs"]["analyze"]
    assert job["permissions"] == {"contents": "read", "security-events": "write"}
    uses = [s["uses"] for s in job["steps"] if "uses" in s]
    assert all(_PINNED.match(u) for u in uses), uses
    assert any(u.startswith("github/codeql-action/init@") for u in uses)
    assert any(u.startswith("github/codeql-action/analyze@") for u in uses)
    init = next(s for s in job["steps"] if "codeql-action/init" in s.get("uses", ""))
    assert "python" in init["with"]["languages"]


def test_7_sbom_lists_every_locked_package_with_hashes():
    sbom = _load("sbom", "packaging/sbom.py")
    b = sbom.bom("9.9.9")
    assert b["bomFormat"] == "CycloneDX" and b["specVersion"] == "1.6"
    assert b["metadata"]["component"]["version"] == "9.9.9"
    lock = sbom.locked()
    comps = {c["name"]: c for c in b["components"]}
    assert len(lock) > 40
    for p in lock:
        c = comps[p["name"]]
        assert c["version"] == p["version"] and c["purl"].startswith("pkg:pypi/")
        assert c["hashes"] and all(len(h["content"]) == 64 for h in c["hashes"])
    assert any(c.get("properties") for c in b["components"])   # platform-only packages say so
    assert "SQLCipher (inside sqlcipher3-wheels)" in comps
    json.dumps(b)


def test_7_release_carries_the_sbom_and_build_provenance():
    jobs = _workflow("build.yml")["jobs"]
    s = jobs["sbom"]
    assert s["permissions"] == {"contents": "read"} and "pip" not in json.dumps(s["steps"])
    assert any("packaging/sbom.py" in str(x.get("run", "")) for x in s["steps"])
    pub = jobs["publish"]
    assert "sbom" in pub["needs"] and "needs.sbom.result == 'success'" in pub["if"]
    assert pub["permissions"] == {"contents": "write", "id-token": "write", "attestations": "write"}
    att = next(x for x in pub["steps"] if "attest-build-provenance" in x.get("uses", ""))
    assert _PINNED.match(att["uses"]) and "dist/LockAndLand-*" in att["with"]["subject-path"]
    assert "gh attestation verify" in SECURITY


# ---------------- 8: vulnerability, breach and key-compromise policy ----------------

def test_8_security_policy_has_severity_fix_times_advisory_and_incident_steps():
    for words in ("CVSS", "Critical", "7 days", "30 days", "90 days", "security advisory", "signing key leaks",
                  "spare key", "72 hours", "Art. 33", "ENISA"):
        assert words in SECURITY, words


# ---------------- 9: the docs name all three systems ----------------

def test_9_privacy_and_security_cover_linux():
    assert "~/.local/share/lock-and-land" in PRIVACY and "~/.local/share/lock-and-land" in PRIVACIDAD
    assert "Secret Service" in PRIVACY and "Secret Service" in PRIVACIDAD and "Secret Service" in SECURITY
    assert "Unix socket (macOS and Linux)" in SECURITY
    assert "Claude above" not in PRIVACY and "Claude, más abajo" not in PRIVACIDAD   # pointed at a row below


# ---------------- 10: disk encryption: docs and the Linux check ----------------

def test_10_docs_recommend_disk_encryption_on_every_system():
    for word in ("BitLocker", "FileVault", "LUKS"):
        assert word in PRIVACY and word in PRIVACIDAD


def _fake_run(outputs):
    def run(cmd, **kw):
        return subprocess.CompletedProcess(cmd, 0, outputs[cmd[0]], "")
    return run


@pytest.mark.parametrize("types,on", [("crypt\nlvm\npart\ndisk\n", True), ("part\ndisk\n", False)])
def test_10_linux_luks_check(monkeypatch, tmp_path, types, on):
    monkeypatch.setattr(connections.subprocess, "run", _fake_run({"findmnt": "/dev/mapper/vg-root\n",
                                                                  "lsblk": types}))
    got = connections.linux_disk_encryption(tmp_path)
    assert got["tool"] == "LUKS" and got["on"] is on


def test_10_linux_check_says_not_checked_rather_than_warning(monkeypatch, tmp_path):
    monkeypatch.setattr(connections.subprocess, "run", _fake_run({"findmnt": "rpool/home\n", "lsblk": ""}))
    assert connections.linux_disk_encryption(tmp_path)["on"] is None

    def missing(cmd, **kw):
        raise FileNotFoundError(cmd[0])
    monkeypatch.setattr(connections.subprocess, "run", missing)
    assert connections.linux_disk_encryption(tmp_path)["on"] is None


# ---------------- 11: security event lines ----------------

def test_11_security_lines_hide_addresses_and_stay_short(caplog):
    with caplog.at_level(logging.INFO, logger="lock_and_land.security"):
        line = audit.event("email application sent", "to hiring@example.org\nnext")
    assert line == "security: email application sent (to [email] next)"
    assert "security: email application sent" in caplog.text and "example.org" not in caplog.text


def test_11_every_native_confirm_is_logged(caplog, monkeypatch):
    from fastapi import HTTPException
    from lock_and_land.desktop import confirm
    with caplog.at_level(logging.INFO, logger="lock_and_land.security"):
        monkeypatch.setattr(confirm, "ask", lambda q, d="": True)
        confirm.require("Show the database recovery key on screen?")
        monkeypatch.setattr(confirm, "ask", lambda q, d="": False)
        with pytest.raises(HTTPException):
            confirm.require("Replace your database with this backup and restart Lock & Land?")
    assert "security: confirmed on this computer (Show the database recovery key on screen?)" in caplog.text
    assert "security: refused on this computer (Replace your database" in caplog.text


def test_11_sensitive_actions_log_a_security_line(caplog, monkeypatch, tmp_path):
    from lock_and_land import sqldb
    monkeypatch.setattr(sqldb, "db_key", lambda create=True: "ab" * 32)
    monkeypatch.setattr(connections, "app_config_dir", lambda: tmp_path / "cfg")
    with caplog.at_level(logging.INFO, logger="lock_and_land.security"):
        connections.recovery_key()
        connections.set_home(tmp_path / "newhome")
    assert "security: recovery key shown on screen" in caplog.text
    assert "security: data folder changed" in caplog.text
    src = {f: (ROOT / "lock_and_land" / f).read_text(encoding="utf-8") for f in
           ("backup.py", "assistant_link.py", "review/app.py", "connections.py")}
    for f, event in (("backup.py", "backup exported"), ("backup.py", "backup imported"),
                     ("backup.py", "database restored from a backup"), ("assistant_link.py", "assistant link approved"),
                     ("review/app.py", "email application sent"), ("connections.py", "delete everything confirmed"),
                     ("connections.py", "database key replaced from a recovery key")):
        assert f'audit.event("{event}"' in src[f], (f, event)


# ---------------- 12: delete everything ----------------

@pytest.fixture(autouse=False)
def own_keychain(monkeypatch):
    """A keychain of its own: these tests delete entries, and the shared one holds the test database key."""
    import keyring
    saved = dict(keyring.get_keyring().store)
    secrets.clear_cache()
    yield
    keyring.get_keyring().store.clear()
    keyring.get_keyring().store.update(saved)
    secrets.clear_cache()


def test_12_delete_everything_removes_folder_keychain_and_pointer(tmp_path, monkeypatch, own_keychain):
    home = tmp_path / "Lock and Land"
    (home / "data" / "backups").mkdir(parents=True)
    (home / "cv").mkdir()
    (home / "cv" / "Alex_Example_CV.pdf").write_bytes(b"%PDF")
    (home / "config.yaml").write_text("x: 1\n", encoding="utf-8")
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "home.txt").write_text(str(home), encoding="utf-8")
    monkeypatch.setattr(connections, "HOME", home)
    monkeypatch.setattr(connections, "QUIT_HOOK", None)
    monkeypatch.setattr(connections, "app_config_dir", lambda: cfg)
    from lock_and_land.desktop import autostart
    off = []
    monkeypatch.setattr(autostart, "disable", lambda: off.append(1))
    for n in ("DB_KEY", "TELEGRAM_BOT_TOKEN", "JOOBLE_API_KEY_DE", "ATS_ACCOUNTS"):
        secrets.set(n, "value-" + n)
    out = connections.erase_everything()
    assert out["ok"] and not home.exists() and not (cfg / "home.txt").exists() and off == [1]
    secrets.clear_cache()
    assert not any(secrets.get(n) for n in ("DB_KEY", "TELEGRAM_BOT_TOKEN", "JOOBLE_API_KEY_DE", "ATS_ACCOUNTS"))


@pytest.mark.parametrize("bad", ["source", "userhome", "notdata"])
def test_12_delete_everything_refuses_anything_but_a_data_folder(tmp_path, monkeypatch, bad, own_keychain):
    target = {"source": connections.ROOT, "userhome": Path.home(), "notdata": tmp_path / "a" / "b"}[bad]
    if bad == "notdata":
        target.mkdir(parents=True)
    monkeypatch.setattr(connections, "HOME", target)
    secrets.set("DB_KEY", "keep-me")
    with pytest.raises(ValueError):
        connections.erase_everything()
    assert target.exists() and secrets.get("DB_KEY") == "keep-me"


def test_12_desktop_app_deletes_the_folder_after_it_exits(tmp_path, monkeypatch, own_keychain):
    home = tmp_path / "ll"
    (home / "data").mkdir(parents=True)
    spawned, quit_called = [], []
    monkeypatch.setattr(connections, "HOME", home)
    monkeypatch.setattr(connections, "app_config_dir", lambda: tmp_path / "cfg")
    monkeypatch.setattr(connections, "QUIT_HOOK", lambda **kw: quit_called.append(kw))
    monkeypatch.setattr(connections.subprocess, "Popen", lambda cmd, **kw: spawned.append(cmd))
    from lock_and_land.desktop import autostart
    monkeypatch.setattr(autostart, "disable", lambda: None)
    monkeypatch.setattr(connections.threading, "Timer", lambda s, f: type("T", (), {"start": lambda self: f()})())
    out = connections.erase_everything()
    assert out["closing"] and home.exists() and spawned and quit_called == [{"ask_ollama": False}]  # the helper deletes it once the app has exited
    cmd = connections.erase_command(home, 4242)
    assert str(home) in " ".join(cmd) and "4242" in " ".join(cmd)


def test_12_erase_endpoint_needs_both_confirms(monkeypatch):
    from fastapi.testclient import TestClient
    from lock_and_land.desktop import confirm
    from lock_and_land.review.app import app
    called = []
    monkeypatch.setattr(connections, "erase_everything", lambda: called.append(1) or {"ok": True})
    monkeypatch.setattr(connections, "_erase_targets", lambda h: [h])  # a deletable data folder (RC2 pre-check)
    c = TestClient(app, base_url="http://localhost")
    h = {"X-Lock-And-Land": "1"}
    assert c.post("/api/connections/erase", json={}, headers=h).status_code == 400
    monkeypatch.setattr(confirm, "ask", lambda q, d="": False)
    assert c.post("/api/connections/erase", json={"confirm": "erase"}, headers=h).status_code == 403
    assert not called
    monkeypatch.setattr(confirm, "ask", lambda q, d="": True)
    assert c.post("/api/connections/erase", json={"confirm": "erase"}, headers=h).status_code == 200 and called


# ---------------- 13, 15-19: maintainer checklist and planning notes ----------------

def test_13_to_19_compliance_notes_keep_the_checklist_and_the_paid_launch_list():
    for words in ("Two-factor authentication on the GitHub account", "push protection", "`release` environment",
                  "model training turned off", "installPurgeTrigger", "k3rber0s", "Cyber Resilience Act", "ENISA",
                  "11 Dec 2027", "SignPath", "data processing agreement", "record of processing"):
        assert words in COMPLIANCE, words


# ---------------- 14: tests never reach the internet ----------------

def test_14_tests_cannot_reach_the_internet():
    if os.environ.get("LOCK_AND_LAND_TEST_NETWORK") == "1":
        pytest.skip("live network allowed on purpose")
    import socket
    s = socket.socket()
    try:
        with pytest.raises(ConnectionRefusedError, match="never reach the internet"):
            s.connect(("93.184.215.14", 443))
    finally:
        s.close()
    with pytest.raises(requests.ConnectionError):
        requests.get("https://93.184.215.14/", timeout=5, proxies={"http": None, "https": None})
