"""Build lock_and_land/geodata/places.tsv.gz, the offline town list used for "towns within my commute radius".

Source: GeoNames cities500 (every populated place with 500+ people), CC BY 4.0, https://www.geonames.org/.
Run it by hand to refresh the list (a few times a year is plenty), then run the tests and commit the file:

    python packaging/make_places.py            # downloads cities500.zip
    python packaging/make_places.py cities500.zip

One line per place: name, lat, lon, country code, population, other names joined by "|".
City districts and historical or abandoned places are left out. Other names keep only Latin-script forms that
an ad could use (no transliterations like "Ospitalet-de-L'obregat", no codes), and never the main name of another
place (so "Santa Coloma" is not an alias of Santa Coloma de Gramenet)."""
from __future__ import annotations

import gzip
import io
import re
import sys
import unicodedata
import urllib.request
import zipfile
from pathlib import Path

URL = "https://download.geonames.org/export/dump/cities500.zip"
OUT = Path(__file__).resolve().parent.parent / "lock_and_land" / "geodata" / "places.tsv.gz"
SKIP = {"PPLX", "PPLH", "PPLQ", "PPLW", "PPLCH"}  # districts, historical, abandoned, destroyed, religious centre
ALT_OK = re.compile(r"^[^\W\d_][\w .'’()-]{2,39}$")


def fold(s: str) -> str:
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c)).lower()
    return " ".join(re.sub(r"[^\w]+", " ", s).split())


def latin(s: str) -> bool:
    return all(ord(c) < 0x250 for c in s if c.isalpha())


def good_alt(a: str, name: str) -> bool:
    return (a != name and ALT_OK.match(a) is not None and a[0].isupper() and latin(a)
            and not re.search(r"\w-\w+-\w", a)  # Russian-style transliterations: Ospitalet-de-L'obregat
            and "'" not in a.replace("L'", "").replace("l'", "").replace("d'", "").replace("D'", ""))


def build(lines) -> bytes:
    rows = []
    for line in lines:
        p = line.rstrip("\n").split("\t")
        if len(p) < 15 or p[7] in SKIP or not p[1]:
            continue
        rows.append(p)
    names = {fold(p[1]) for p in rows}
    out = []
    for p in rows:
        name = p[1]
        alts = [a for a in dict.fromkeys(x.strip() for x in p[3].split(",")) if a and good_alt(a, name)]
        alts = [a for a in alts if fold(a) != fold(name) and fold(a) not in names][:5]
        out.append("\t".join([name, f"{float(p[4]):.4f}", f"{float(p[5]):.4f}", p[8], p[14] or "0", "|".join(alts)]))
    return gzip.compress("\n".join(out).encode("utf-8"), 9, mtime=0)


def main(argv: list[str]) -> None:
    raw = Path(argv[1]).read_bytes() if len(argv) > 1 else urllib.request.urlopen(URL, timeout=120).read()  # noqa: S310
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        text = z.read("cities500.txt").decode("utf-8")
    data = build(text.splitlines())
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_bytes(data)
    print(f"{OUT}: {len(data) / 1e6:.1f} MB")


if __name__ == "__main__":
    main(sys.argv)
