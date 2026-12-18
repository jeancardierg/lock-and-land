"""Fails when the app version differs between the files that carry it, or from a release tag.

    python packaging/check_version.py            # all files agree
    python packaging/check_version.py --tag v0.6.5   # ... and match the tag (the release workflow runs this)

A tag that doesn't match __version__ would publish a signed manifest with the tag's version while the app reports
another one, and every install would be offered the same update again and again.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLACES = {
    "lock_and_land/__init__.py": r'__version__\s*=\s*"([^"]+)"',
    "packaging/lock-and-land.iss": r'#define AppVersion "([^"]+)"',
    "packaging/lock-and-land.spec": r'APP_VERSION\s*=\s*"([^"]+)"',
    "packaging/build_windows.ps1": r'\$Version\s*=\s*"([^"]+)"',
    "packaging/build_mac.sh": r'VERSION="\$\{1:-([^}]+)\}"',
    "packaging/build_linux.sh": r'VERSION="\$\{1:-([^}]+)\}"',
}


def versions() -> dict[str, str | None]:
    out = {}
    for rel, pat in PLACES.items():
        m = re.search(pat, (ROOT / rel).read_text(encoding="utf-8"))
        out[rel] = m.group(1) if m else None
    return out


def problems(tag: str | None = None) -> list[str]:
    found = versions()
    want = found["lock_and_land/__init__.py"]
    errs = [f"{rel}: version not found" for rel, v in found.items() if v is None]
    errs += [f"{rel}: {v} (lock_and_land/__init__.py says {want})" for rel, v in found.items() if v and v != want]
    if tag is not None and tag.removeprefix("v") != want:
        errs.append(f"tag {tag} does not match __version__ {want}")
    return errs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag")
    a = ap.parse_args(argv)
    errs = problems(a.tag)
    for e in errs:
        print(f"::error::{e}", file=sys.stderr)
    if not errs:
        print(f"version {versions()['lock_and_land/__init__.py']} everywhere" + (f", tag {a.tag}" if a.tag else ""))
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
