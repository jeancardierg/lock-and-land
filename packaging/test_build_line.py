"""The one PowerShell line that installs a CI test build on a tester's PC (QA R6).

    python packaging/test_build_line.py <run id> "<folder>" [label]

It waits for the run, empties the target folder (a second run must never install an old installer left there),
downloads the LockAndLand-windows artifact, stops with a red "nothing installed" on any failure, installs it
silently and starts the app. The folder is the tester's own: nothing personal is stored here."""
from __future__ import annotations

import sys

REPO = "jeancardierg/lock-and-land"


def line(run_id: int, folder: str, version: str = "", label: str = "test", repo: str = REPO) -> str:
    sub = f"LockAndLand-{version}-{label}" if version else f"LockAndLand-{label}"
    d = folder.rstrip("\\/") + "\\" + sub
    if '"' in d or "`" in d or "$" in d:
        raise ValueError("folder must not contain quotes, backticks or $")
    return (f'$r="{repo}"; $d="{d}"; $id={int(run_id)}; gh run watch $id -R $r --exit-status; '
            'if ($LASTEXITCODE -ne 0) { Write-Host "Build failed, nothing installed." -ForegroundColor Red } else { '
            'Remove-Item $d -Recurse -Force -ErrorAction SilentlyContinue; '
            'gh run download $id -R $r -n LockAndLand-windows -D $d; $ok=($LASTEXITCODE -eq 0); '
            '$exe=Get-ChildItem $d -Filter LockAndLand-setup-*.exe -ErrorAction SilentlyContinue | Select-Object -First 1; '
            'if (-not $ok -or -not $exe) { Write-Host "Download failed, nothing installed." -ForegroundColor Red } else { '
            '& $exe.FullName /SILENT /CLOSEAPPLICATIONS | Out-Null; '
            'Start-Process "$env:LOCALAPPDATA\\Programs\\lock-and-land\\LockAndLand.exe" } }')


if __name__ == "__main__":
    a = sys.argv[1:]
    if len(a) < 2:
        sys.exit(__doc__)
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from lock_and_land import __version__
    print(line(int(a[0]), a[1], __version__, a[2] if len(a) > 2 else "test"))
