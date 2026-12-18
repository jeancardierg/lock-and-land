"""Release manifests for the in-app update check: make one, sign it, check it.

  python packaging/update_signing.py keygen
      Makes an Ed25519 key pair. Run it on your own computer, twice (active + spare).
      Private key -> GitHub: Settings > Environments > release > secret UPDATE_SIGNING_KEY (spare: keep offline).
      Public key  -> lock_and_land/updater.py PUBLIC_KEYS. Never commit a private key.

  python packaging/update_signing.py manifest --version 0.6.0 --dist dist --out dist/release-manifest.json
      Lists the installers in dist/ (name, size, SHA256) and the release notes from CHANGES.md
      (and CHANGES.es.md when it has a section for the version).

  UPDATE_SIGNING_KEY=... python packaging/update_signing.py sign dist/release-manifest.json
      Writes dist/release-manifest.json.sig: base64 of the signature over the exact file bytes.

  python packaging/update_signing.py verify dist/release-manifest.json --key <public key>
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PATTERNS = {"windows-x64": "LockAndLand-setup-{v}.exe", "macos-arm64": "LockAndLand-{v}.dmg",
            "linux-x64": "LockAndLand-{v}-x86_64.AppImage"}


def keygen() -> int:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    k = Ed25519PrivateKey.generate()
    priv = k.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    pub = k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    print("PRIVATE (secret UPDATE_SIGNING_KEY, never commit):", base64.b64encode(priv).decode())
    print("PUBLIC  (lock_and_land/updater.py PUBLIC_KEYS):       ", base64.b64encode(pub).decode())
    return 0


def notes_for(version: str, path: Path) -> str:
    """The changelog section whose heading starts with '# v<version>' (text up to the next '# ')."""
    if not path.exists():
        return ""
    text = path.read_text(encoding="utf-8")
    m = re.search(rf"^# v{re.escape(version)}\b.*?$(.*?)(?=^# |\Z)", text, re.M | re.S)
    return m.group(1).strip() if m else ""


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def manifest(version: str, dist: Path, out: Path, min_supported: str | None, channel: str,
             expires_days: int | None = None) -> int:
    files = {}
    for key, pat in PATTERNS.items():
        p = dist / pat.format(v=version)
        if p.exists():
            files[key] = {"name": p.name, "size": p.stat().st_size, "sha256": sha256(p)}
    if not files:
        print(f"no installers for {version} in {dist}", file=sys.stderr)
        return 1
    notes = {"en": notes_for(version, ROOT / "CHANGES.md")}
    es = notes_for(version, ROOT / "CHANGES.es.md")
    if es:
        notes["es"] = es
    m = {"version": version, "channel": channel, "published": date.today().isoformat(),
         "min_supported": min_supported, "notes": {k: v for k, v in notes.items() if v}, "files": files}
    if expires_days:   # newer apps treat an expired manifest as "no update", so an old one can't be replayed forever
        m["expires"] = (date.today() + timedelta(days=expires_days)).isoformat()
    out.write_bytes(json.dumps(m, indent=1, ensure_ascii=False).encode("utf-8"))
    print(f"{out}: {', '.join(files)}")
    return 0


def sign(path: Path) -> int:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    raw = os.environ.get("UPDATE_SIGNING_KEY", "").strip()
    if not raw:
        print("UPDATE_SIGNING_KEY is not set", file=sys.stderr)
        return 2
    key = Ed25519PrivateKey.from_private_bytes(base64.b64decode(raw))
    sig = key.sign(path.read_bytes())
    path.with_name(path.name + ".sig").write_text(base64.b64encode(sig).decode() + "\n", encoding="ascii")
    print(f"signed {path.name}")
    return 0


def verify(path: Path, keys: list[str]) -> int:
    sys.path.insert(0, str(ROOT))
    from lock_and_land.updater import verify as v
    m = v(path.read_bytes(), path.with_name(path.name + ".sig").read_bytes(), keys or None)
    print(f"OK: {m['version']} ({', '.join(m['files'])})")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("keygen")
    mk = sub.add_parser("manifest")
    mk.add_argument("--version", required=True)
    mk.add_argument("--dist", type=Path, default=ROOT / "dist")
    mk.add_argument("--out", type=Path)
    mk.add_argument("--min-supported")
    mk.add_argument("--channel", default="stable", choices=("stable", "beta"))
    mk.add_argument("--expires-days", type=int)
    sg = sub.add_parser("sign")
    sg.add_argument("path", type=Path)
    vf = sub.add_parser("verify")
    vf.add_argument("path", type=Path)
    vf.add_argument("--key", action="append", default=[])
    a = ap.parse_args(argv)
    if a.cmd == "keygen":
        return keygen()
    if a.cmd == "manifest":
        version = a.version.lstrip("vV")
        return manifest(version, a.dist, a.out or a.dist / "release-manifest.json", a.min_supported, a.channel,
                        a.expires_days)
    if a.cmd == "sign":
        return sign(a.path)
    return verify(a.path, a.key)


if __name__ == "__main__":
    sys.exit(main())
