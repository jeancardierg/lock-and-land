"""Release pipeline guards (ponytail re-audit, 4 Dec 2026): version agreement, hashed lock files, workflow token
permissions and the manifest expiry date."""
import importlib.util
import json
import re
from datetime import date, timedelta
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_version_is_the_same_everywhere_and_a_wrong_tag_fails():
    cv = _load("check_version", "packaging/check_version.py")
    assert cv.problems() == []
    v = cv.versions()["lock_and_land/__init__.py"]
    assert cv.problems(f"v{v}") == []
    assert cv.problems("v99.0.0") and cv.main(["--tag", "v99.0.0"]) == 1


def _pins(text):
    out = {}
    for line in text.splitlines():
        m = re.match(r"^([A-Za-z0-9_.\-]+)==([^\s;\\]+)", line)
        if m:
            out[m.group(1).lower().replace("_", "-")] = m.group(2)
    return out


def test_lock_files_match_the_pins_and_carry_hashes():
    for src, lock in (("requirements.txt", "requirements.lock"), ("requirements-app.txt", "requirements-app.lock")):
        want, text = _pins((ROOT / src).read_text(encoding="utf-8")), (ROOT / lock).read_text(encoding="utf-8")
        have = _pins(text)
        stale = {k: (v, have.get(k)) for k, v in want.items() if have.get(k) != v}
        assert not stale, f"{lock} is out of date, regenerate it (see the top of {src}): {stale}"
        blocks = re.split(r"\n(?=[A-Za-z0-9])", text.strip())
        assert all("--hash=sha256:" in b for b in blocks if not b.startswith("#")), f"{lock}: a package has no hash"


def _ver(s):
    return tuple(int(p) for p in re.findall(r"\d+", s)[:3])


def test_opentelemetry_146_is_only_pinned_with_a_fastapi_that_supports_it():
    """Dependabot PR 40 (14 Dec 2026): opentelemetry-api 1.46.0 broke every request and fastapi < 0.165.2 imports
    the deprecated opentelemetry._logs on 1.46.x. The two must move together, in every pin and lock file."""
    for name in ("requirements.txt", "requirements-app.txt", "requirements.lock", "requirements-app.lock"):
        pins = _pins((ROOT / name).read_text(encoding="utf-8"))
        otel, fastapi = pins.get("opentelemetry-api"), pins.get("fastapi")
        if otel and fastapi and _ver(otel) >= (1, 46, 0):
            assert _ver(otel) != (1, 46, 0), f"{name}: opentelemetry-api 1.46.0 breaks every request"
            assert _ver(fastapi) >= (0, 165, 2), f"{name}: opentelemetry-api {otel} needs fastapi 0.165.2+, has {fastapi}"


def test_build_jobs_cannot_write_and_the_signing_job_has_no_write_token():
    wf = yaml.safe_load((ROOT / ".github/workflows/build.yml").read_text(encoding="utf-8"))
    jobs = wf["jobs"]
    writers = {n for n, j in jobs.items() if (j.get("permissions") or {}).get("contents") == "write"}
    assert writers == {"publish", "manifest-upload"}
    for name in ("publish", "manifest-upload"):   # the write jobs run no repo code and no pip
        steps = jobs[name]["steps"]
        assert not any("checkout" in str(s.get("uses", "")) or "pip" in str(s.get("run", "")) for s in steps)
    assert jobs["manifest"]["environment"] == "release"
    for j in jobs.values():
        for s in j["steps"]:
            if "actions/checkout" in str(s.get("uses", "")):
                assert (s.get("with") or {}).get("persist-credentials") is False
            if "uses" in s:
                assert re.search(r"@[0-9a-f]{40}$", s["uses"]), s["uses"]   # pinned to a commit
    assert jobs["macos"]["runs-on"] != "macos-latest"
    assert "needs.windows.result == 'success'" in jobs["publish"]["if"]   # a missing Mac runner doesn't block Windows


def test_manifest_carries_an_expiry_date(tmp_path):
    us = _load("update_signing", "packaging/update_signing.py")
    (tmp_path / "LockAndLand-setup-1.2.3.exe").write_bytes(b"x" * 10)
    out = tmp_path / "m.json"
    assert us.manifest("1.2.3", tmp_path, out, None, "stable", expires_days=30) == 0
    m = json.loads(out.read_text(encoding="utf-8"))
    assert m["expires"] == (date.today() + timedelta(days=30)).isoformat() and "windows-x64" in m["files"]
