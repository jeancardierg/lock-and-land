"""Write lock_and_land/_build.py with the commit being built, so Configuration > Updates can show it (QA R3).

Uses GITHUB_SHA in CI, else `git rev-parse HEAD`; writes an empty commit when neither is there."""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "lock_and_land" / "_build.py"


def commit() -> str:
    sha = os.environ.get("GITHUB_SHA", "")
    if not sha:
        try:
            sha = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, timeout=10,
                                 cwd=OUT.parent.parent).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            sha = ""
    return sha[:7] if re.fullmatch(r"[0-9a-f]{7,40}", sha) else ""


def main(out: Path = OUT) -> str:
    sha = commit()
    out.write_text(f'"""Written by packaging/stamp_build.py at build time."""\nCOMMIT = "{sha}"\n', encoding="utf-8")
    print("build commit:", sha or "(unknown)")
    return sha


if __name__ == "__main__":
    main()
