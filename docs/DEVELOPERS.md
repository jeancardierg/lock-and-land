# Lock & Land for developers

**English** · [Español](DESARROLLADORES.md) · [Back to the README](../README.md)

Python 3.11. The app is a tray app (pystray) with a native window (pywebview), background queues (Huey on SQLite)
and an encrypted SQLite database (SQLCipher). There is no web server and no network port (unless you turn on the optional phone link, see DESKTOP.md, or the assistant link for ChatGPT and Grok, `jobhunter/assistant_link.py`, which listens on this computer only, port 8504): the window's pages call
the app's FastAPI routes in-process through a private named pipe (Windows) or Unix socket (macOS, Linux). The only
network connections are to the job sources, Gmail and Telegram if you set them up, and Ollama on your own computer.

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt        # Windows: .venv\Scripts\pip ...
.venv/bin/python -m pytest -q                     # runs on the fictional sample profile in tests/fixtures
.venv/bin/python -m jobhunter doctor              # checks your setup
```

- Installers: `packaging/build_windows.ps1` (needs Inno Setup 6) and `packaging/build_mac.sh`. GitHub Actions
  (`.github/workflows/build.yml`) builds both on every push to `main`. Publishing a GitHub Release with a new
  `v*` tag (for example `v0.4.1`) makes the same workflow attach both installers and their checksums to it.
- Config reference: [`config.example.yaml`](../config.example.yaml). The app writes your own `config.yaml` in the data folder.
- Desktop internals: [DESKTOP.md](../DESKTOP.md). History: [CHANGES.md](../CHANGES.md).
- App text lives in `jobhunter/i18n/es.json` (English → Spanish). Pages mark translatable text `⟦like this⟧`;
  `tests/test_i18n.py` checks a translation can't break anything.
- Personal files are never committed: `.gitignore` excludes `config.yaml`, `.env`, `cv/`, `facts/`, `data/` and databases.
- README screenshots: `python -m pytest -q tests/readme_shots.py` re-takes every image in `docs/readme/` from the
  real app pages on a fictional demo profile (needs node and its headless Chromium, like the browser tests). Run it
  before a release when the pages change. Never use real personal data for them: they are public.
