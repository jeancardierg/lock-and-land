# Lock & Land desktop app internals

One app per OS: a tray icon (Windows, Linux) or menu-bar icon (macOS), the app window, and the background schedule, all in
one process. There is no web server and no network port, unless you turn on the optional phone link (below).

## What runs where
| Piece | How |
|---|---|
| App window | pywebview (WebView2 on Windows, WebKit on macOS, the system's WebKitGTK on Linux). Its pages call the app's routes in-process through a private named pipe (Windows) or Unix socket (macOS, Linux), protected by a random key in the data folder. Nothing listens on TCP. |
| Schedule | Built in: fetch every 3 h, letters every 2 min, recruiter mail every 30 min, sign-in check every 6 h. An overdue fetch runs a minute after start. Tray > Pause stops it. |
| Start at login | HKCU Run key (Windows), LaunchAgent `app.jobhunter.tray` (macOS), `~/.config/autostart/jobhunter.desktop` pointing at the AppImage file (Linux). Tray > Start at login. |
| Linux AppImage | Python and every Python package are inside; GTK, WebKitGTK, AppIndicator (tray, via PyGObject) and the keychain (Secret Service) are the desktop's own (packaging/jobhunter.spec drops PyInstaller's GTK copies). It runs from a temporary mount, so a restart, start at login and the updater start the AppImage file (`$APPIMAGE`, jobhunter/hostenv.py), and system programs don't get the bundle's `LD_LIBRARY_PATH`. The updater copies the new AppImage next to the old one and swaps the two at quit; the old one stays as a hidden `.previous` for a rollback. |
| Closing and quitting | The window's X asks: **Minimise to tray** (keeps working in the background) or **Quit**, with Remember my choice (change it in Tray > When I close the window). Quit asks whether to close Ollama too (only if it is running), stops background work at once, and shows a 10 s **Stopping** countdown with **Quit now** if something is still running; then it force-closes. An email being sent always finishes first. Half-done jobs go back to their queue. |
| Sign-ins and settings | The Configuration page. An amber tray icon means something needs you. |
| CLI | `jobhunter.exe doctor`, `jobhunter.exe gmail-auth --force`, `jobhunter.exe import <folder>` ... (same commands as `python -m jobhunter`) |

The only network traffic is outgoing: job sources, Gmail and Telegram if you set them up, and Ollama on your own
computer (`localhost:11434` by default). Gmail OAuth (the advanced option) opens a one-off sign-in page in your
browser, which is gone as soon as Google sends you back.

## Phone link (optional, off by default)
Configuration > Phone app turns it on, after a Yes in a native dialog. The app then listens on TCP port 8503 (all
interfaces, so a phone on your Wi-Fi or VPN can reach it) with TLS from a certificate made on your computer; the phone
pins its SHA-256 fingerprint from the pairing QR code. Every request needs the 256-bit token from that code, 10 wrong
tokens in 10 minutes lock the link for 10 minutes, and only the review list, one card, the tracker, skip, redraft,
I applied, tracker stage and web hand-off approval are reachable (`jobhunter/phonelink.py`, `ROUTES`). Email
applications are never approved from the phone. Unpair phones makes a new token. The private key of the certificate
and the token are in the keychain (`PHONE_LINK_TLS_KEY`, `PHONE_LINK_TOKEN`). The phone app itself is in `mobile/`.

## Where things live
| What | Where |
|---|---|
| Secrets (Gmail app password or OAuth token, job-source keys, Telegram token, database key) | Windows Credential Manager / macOS Keychain / Secret Service on Linux (GNOME Keyring, KWallet), service `jobhunter` |
| Settings, CVs, facts, letters, logs | The data folder: `%LOCALAPPDATA%\jobhunter` on Windows (movable on Configuration > Data folder), `~/Library/Application Support/jobhunter` on macOS, `~/.local/share/jobhunter` on Linux |
| Databases (jobs, vectors, queues, backups) | The data folder, encrypted with SQLCipher 4 (AES-256), key in the keychain |

**Recovery key:** Configuration > Database encryption > Show recovery key. Put it in a password manager. Without it a
lost keychain entry (new PC, OS reinstall) means the database can't be opened.

## Sign-in per source
| Source | Sign-in |
|---|---|
| Gmail | Easiest: an **app password** on Configuration > Gmail (needs 2-Step Verification; no Google Cloud project, no weekly expiry). Advanced: OAuth with your own Desktop app client (read + send); Google ends it every 7 days while the Cloud app is in Testing, and every other Gmail must be added as a test user. |
| Jooble, Careerjet, Findwork | Free API keys on Configuration |
| Adzuna | Developer API keys. Optional and paid after the trial; off by default |
| Other boards | Public, nothing to sign in to |
| LinkedIn | Never signed in to; job alerts are read from Gmail |
| Employer job sites | Not used by the app: you apply and sign in on them in your usual browser |

## Build
- Windows: `powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1` (Python 3.11 + Inno Setup 6) -> `dist\LockAndLand-setup-<version>.exe`
- macOS: `bash packaging/build_mac.sh` on a Mac -> `dist/LockAndLand-<version>.dmg`. Unsigned: see the README for the first-launch steps.
- Linux: `bash packaging/build_linux.sh` (Python 3.11 with its shared library, plus `libgirepository1.0-dev libcairo2-dev pkg-config` for PyGObject) -> `dist/LockAndLand-<version>-x86_64.AppImage`. Build on the oldest distro you want to support: the AppImage needs that glibc or newer (CI uses Ubuntu 22.04).
- All three: `.github/workflows/build.yml` builds them on GitHub runners for a `v*` tag (and from the Actions tab), opens the Linux AppImage's real window under Xvfb as a self-test, and attaches them to the GitHub Release.

Ollama is installed separately. Google Chrome is not needed.
