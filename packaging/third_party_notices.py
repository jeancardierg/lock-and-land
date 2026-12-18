"""Writes THIRD-PARTY-NOTICES.txt: the name, version, licence and licence text of every Python package bundled into
the installer, plus the non-Python parts that ship inside it (Python itself, SQLCipher, OpenSSL).

MIT, BSD, Apache, MPL and LGPL licences all ask for their notice in every copy, binaries included, so the PyInstaller
spec (packaging/lock-and-land.spec) runs this at build time from the build environment and bundles the file next to the
app on Windows, macOS and Linux. No extra dependency: it reads the installed packages' own metadata.

    python packaging/third_party_notices.py [OUT]     (default: build/THIRD-PARTY-NOTICES.txt)
"""
from __future__ import annotations

import re
import sys
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Installed in the build environment but never bundled into the app (tests and the build tool itself)
NOT_BUNDLED = {"pytest", "pyinstaller", "pyinstaller-hooks-contrib", "pip", "setuptools", "wheel", "altgraph",
               "macholib", "pefile", "pywin32-ctypes", "iniconfig", "pluggy", "pip-audit", "pip-licenses",
               "httpx2", "coverage", "pytest-cov"}
_LICENSE_FILE = re.compile(r"(^|/)(licen[cs]e|copying|notice|authors)[^/]*$", re.I)

# Parts that are not Python packages, or are compiled into one, with where their full licence lives.
NATIVE = [
    ("Python", "3.11", "PSF-2.0", "https://docs.python.org/3.11/license.html"),
    ("SQLCipher (inside sqlcipher3-wheels)", "4", "BSD-3-Clause, Copyright (c) Zetetic LLC",
     "https://github.com/sqlcipher/sqlcipher/blob/master/LICENSE.md"),
    ("SQLite (inside SQLCipher)", "3", "Public domain", "https://www.sqlite.org/copyright.html"),
    ("OpenSSL (inside Python and cryptography)", "3", "Apache-2.0", "https://www.openssl.org/source/license.html"),
    ("Leaflet (map on Job criteria)", "1.9.4", "BSD-2-Clause", "https://github.com/Leaflet/Leaflet/blob/main/LICENSE"),
    ("GeoNames town list (lock_and_land/geodata/places.tsv.gz, commute towns)", "cities500", "CC BY 4.0, data by "
     "GeoNames (geonames.org), compacted: districts and historical places removed, other names filtered",
     "https://creativecommons.org/licenses/by/4.0/"),
    ("PyInstaller bootloader", "6", "GPL-2.0-or-later with the bootloader exception (no notice required, named "
     "for completeness)", "https://github.com/pyinstaller/pyinstaller/blob/develop/COPYING.txt"),
]


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def licence_of(dist: metadata.Distribution) -> str:
    md = dist.metadata
    expr = (md.get("License-Expression") or "").strip()
    if expr:
        return expr
    classifiers = [c.split("::")[-1].strip() for c in md.get_all("Classifier") or [] if c.startswith("License ::")]
    if classifiers:
        return "; ".join(dict.fromkeys(classifiers))
    text = (md.get("License") or "").strip()
    return text.splitlines()[0][:120] if text else "see the licence text below"


def licence_texts(dist: metadata.Distribution) -> list[tuple[str, str]]:
    out = []
    for f in dist.files or []:
        s = str(f).replace("\\", "/")
        if _LICENSE_FILE.search(s) and not s.endswith((".py", ".pyc")):
            try:
                out.append((s.rsplit("/", 1)[-1], Path(dist.locate_file(f)).read_text(encoding="utf-8", errors="replace")))
            except OSError:
                pass
    md_text = (dist.metadata.get("License") or "").strip()
    if not out and len(md_text.splitlines()) > 1:  # some packages put the whole licence in their metadata
        out.append(("License (from package metadata)", md_text))
    return out


def bundled() -> list[metadata.Distribution]:
    seen: dict[str, metadata.Distribution] = {}
    for d in metadata.distributions():
        name = d.metadata.get("Name") or ""
        if name and norm(name) not in NOT_BUNDLED and norm(name) not in seen:
            seen[norm(name)] = d
    return [seen[k] for k in sorted(seen)]


def render() -> str:
    own = (ROOT / "LICENSE").read_text(encoding="utf-8") if (ROOT / "LICENSE").is_file() else "MIT"
    parts = ["Lock & Land third-party notices", "=" * 31, "",
             "Lock & Land itself is released under the MIT licence:", "", own.strip(), "",
             "Lock & Land bundles the software below. Each part keeps its own licence. Where a licence is the GNU LGPL "
             "(for example fpdf2, pystray, python-xlib), you may replace that library: its Python files sit unchanged "
             "in the app's _internal folder, and its source is at the address on PyPI.", ""]
    dists = bundled()
    parts += ["Summary", "-------"]
    parts += [f"{d.metadata['Name']} {d.version}: {licence_of(d)}" for d in dists]
    parts += [f"{n} {v}: {lic}" for n, v, lic, _ in NATIVE]
    for d in dists:
        parts += ["", "=" * 78, f"{d.metadata['Name']} {d.version}", f"Licence: {licence_of(d)}"]
        home = d.metadata.get("Home-page") or next((u.split(",", 1)[-1].strip() for u in
                                                     d.metadata.get_all("Project-URL") or []), "")
        if home:
            parts.append(f"Source: {home}")
        for fname, text in licence_texts(d):
            parts += ["", f"--- {fname} ---", text.strip()]
    for n, v, lic, url in NATIVE:
        parts += ["", "=" * 78, f"{n} {v}", f"Licence: {lic}", f"Full text: {url}"]
    return "\n".join(parts) + "\n"


def write(out: Path) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(), encoding="utf-8")
    return out


if __name__ == "__main__":
    print(write(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "build" / "THIRD-PARTY-NOTICES.txt"))
