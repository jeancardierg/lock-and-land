"""Build jobhunter/towns.tsv.gz, the offline town list behind "Add the towns in this circle".

Source: GeoNames cities1000 (every place with 1,000+ people; CC BY 4.0, https://www.geonames.org), in GeoNames'
own tab-separated format: the official https://download.geonames.org/export/dump/cities1000.zip, or the copy in
the cities-with-1000 npm package (MIT; what the shipped file was made from):
    npm pack cities-with-1000@1.0.4 && tar xzf cities-with-1000-1.0.4.tgz
    python packaging/make_towns.py package/cities1000.txt
City districts and lost places (PPLX, PPLH, PPLQ, PPLW, PPLCH) are left out: "Eixample" is not a commuting town.
One line per place: name, lat, lon, population, then up to 3 other spellings in Latin letters (tab-separated)."""
import difflib
import gzip
import io
import sys
import unicodedata
import zipfile
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "jobhunter" / "towns.tsv.gz"
SKIP = {"PPLX", "PPLH", "PPLQ", "PPLW", "PPLCH"}


def latin(s: str) -> bool:
    return all(ord(c) < 0x250 or c in "’ʼ" for c in s)


def fold(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s.casefold()) if not unicodedata.combining(c))


def spelling_of(a: str, name: str) -> bool:
    """Another spelling of the same name (L'Hospitalet, San Cugat del Valles), not a nickname, an old name or a
    region (BCN, Aemona, Ile-de-France): those would make unrelated ads look local."""
    a, n = fold(a), fold(name)
    return len(a) >= 4 and (a in n or difflib.SequenceMatcher(None, a, n).ratio() >= 0.75)


def rows(lines):
    for line in lines:
        f = line.rstrip("\n").split("\t")
        if len(f) < 15 or f[6] != "P" or f[7] in SKIP:
            continue
        name = " ".join(f[1].split())
        seen, alts = {fold(name), fold(f[2])}, []
        for a in f[3].split(","):
            a = " ".join(a.split())
            if a and latin(a) and len(a) <= 40 and fold(a) not in seen and spelling_of(a, name) and len(alts) < 3:
                seen.add(fold(a))
                alts.append(a)
        yield "\t".join([name, f"{float(f[4]):.3f}", f"{float(f[5]):.3f}", str(int(f[14] or 0)), *alts])


def main(src: str) -> None:
    if src.endswith(".zip"):
        with zipfile.ZipFile(src) as z:
            text = io.TextIOWrapper(z.open("cities1000.txt"), encoding="utf-8")
            out = sorted(rows(text))
    else:
        with open(src, encoding="utf-8") as text:
            out = sorted(rows(text))
    with gzip.GzipFile(OUT, "wb", mtime=0) as f:  # mtime=0: the same data gives the same file
        f.write(("\n".join(out) + "\n").encode("utf-8"))
    print(f"{len(out)} places -> {OUT} ({OUT.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main(sys.argv[1])
