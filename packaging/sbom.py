"""Writes a CycloneDX 1.6 software bill of materials (SBOM) for a release: every Python package the installers bundle,
taken from the hash-locked requirements-app.lock (exact version, PyPI package URL, the SHA-256 of each allowed file,
and the platforms a package is limited to), plus the native parts listed in third_party_notices.NATIVE.

The release attaches it as sbom-<version>.cdx.json, so anyone can check what a release contains against a
vulnerability database (for example `osv-scanner --sbom sbom-0.7.0.cdx.json`). Standard library only.
Compliance audit 12 Dec 2026, finding 7 (ISO 27001 5.9, CIS 16.4; the EU Cyber Resilience Act asks for one too).

    python packaging/sbom.py --version 0.7.0 --out dist/sbom-0.7.0.cdx.json
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "requirements-app.lock"
_PKG = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._\-]*)==([^\s;\\]+)\s*(?:;\s*([^\\]+?))?\s*\\?$")


def locked(lock: Path = LOCK) -> list[dict]:
    """[{name, version, marker, hashes}] for every package in the lock file, in file order."""
    out: list[dict] = []
    for line in lock.read_text(encoding="utf-8").splitlines():
        m = _PKG.match(line.strip())
        if m:
            out.append({"name": m.group(1), "version": m.group(2), "marker": (m.group(3) or "").strip(), "hashes": []})
        elif out and "--hash=sha256:" in line:
            out[-1]["hashes"].append(line.split("--hash=sha256:", 1)[1].strip(" \\"))
    return out


def _native() -> list[tuple]:
    spec = importlib.util.spec_from_file_location("third_party_notices", ROOT / "packaging" / "third_party_notices.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.NATIVE


def bom(version: str, lock: Path = LOCK) -> dict:
    comps = []
    for p in locked(lock):
        name = re.sub(r"[-_.]+", "-", p["name"]).lower()
        c = {"type": "library", "bom-ref": f"pkg:pypi/{name}@{p['version']}", "name": p["name"],
             "version": p["version"], "purl": f"pkg:pypi/{name}@{p['version']}",
             "hashes": [{"alg": "SHA-256", "content": h} for h in p["hashes"]]}
        if p["marker"]:
            c["properties"] = [{"name": "python:environment_marker", "value": p["marker"]}]
        comps.append(c)
    for n, v, lic, url in _native():
        comps.append({"type": "library", "bom-ref": f"native:{n}", "name": n, "version": v,
                      "licenses": [{"license": {"name": lic}}],
                      "externalReferences": [{"type": "license", "url": url}]})
    return {
        "bomFormat": "CycloneDX", "specVersion": "1.6", "serialNumber": f"urn:uuid:{uuid.uuid4()}", "version": 1,
        "metadata": {
            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "component": {"type": "application", "bom-ref": "lock-and-land", "name": "Lock & Land", "version": version,
                          "licenses": [{"license": {"id": "MIT"}}],
                          "externalReferences": [{"type": "vcs",
                                                  "url": "https://github.com/jeancardierg/lock-and-land"}]},
        },
        "components": comps,
        "dependencies": [{"ref": "lock-and-land", "dependsOn": [c["bom-ref"] for c in comps]}],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(bom(a.version), indent=1) + "\n", encoding="utf-8")
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
