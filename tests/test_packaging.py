"""The PyInstaller spec must bundle every non-Python file the app reads at run time."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = (ROOT / "packaging" / "lock-and-land.spec").read_text(encoding="utf-8")


def test_every_page_is_bundled():
    pages = sorted((ROOT / "lock_and_land" / "review").glob("*.html"))
    assert any(p.name == "report.html" for p in pages)
    # either the spec globs all pages, or it names each one
    if '.glob("*.html")' not in SPEC:
        missing = [p.name for p in pages if f'"{p.name}"' not in SPEC]
        assert not missing, f"not in lock-and-land.spec: {missing}"


def test_other_data_files_are_bundled():
    data = [p for p in (ROOT / "lock_and_land").rglob("*")
            if p.is_file() and p.suffix not in (".py", ".pyc", ".html") and "__pycache__" not in p.parts]
    for p in data:
        rel = p.relative_to(ROOT / "lock_and_land").parts
        # static/ is bundled as a whole folder; other files must be named
        assert rel[:2] == ("review", "static") or f'"{p.name}"' in SPEC, f"{p} is not in lock-and-land.spec"
