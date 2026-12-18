"""The Lock & Land window: the review, Configuration and criteria pages in a native app window (WebView2 on Windows,
WebKit on macOS). No web server and no network port: the window gets its pages and data from the app over a
private local channel (see ipc.py), and the pages' fetch() calls go through the window's own bridge.

It runs as its own small process (`LockAndLand.exe --window <path> <cmdfile>`), because the tray icon owns the tray
process's main thread and both window toolkits need one too. The tray asks the window to show a page by writing the
path to <cmdfile>; the window loads it and comes to the front. The window's X asks whether to keep the app running
in the tray (fetching and drafting in the background) or quit, unless you ticked Remember my choice. Links to job ads and other sites open in your normal browser.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

from lock_and_land.branding import APP_NAME as TITLE

log = logging.getLogger("lock_and_land.window")


# ---------------- tray side ----------------

def post(cmd: Path, req: dict, tries: int = 40) -> None:
    """Add one request for the open window to window.cmd: one JSON line per request, so a second tray click before
    the window looked (it checks every 0.8 s) is queued instead of replacing the first. The file is written next to
    it and swapped in whole (os.replace), so the window never reads half a line. The tray calls this under its
    window lock, so two tray clicks never write at the same time. On Windows the swap fails with "Access is denied"
    while the window is taking the file or something else has it open for a moment, so it is tried again with a
    short back-off (about 7 s at most) instead of failing the tray click (CI on Windows, 0.7.1 RC, 18 Dec)."""
    import secrets
    req = {**req, "t": time.time(), "id": secrets.token_hex(6)}
    try:
        old = cmd.read_text(encoding="utf-8")
    except OSError:
        old = ""
    lines = [ln for ln in old.splitlines() if ln.strip()][-20:]  # a window that stopped reading: keep the newest
    lines.append(json.dumps(req))
    tmp = cmd.with_name(cmd.name + ".tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    for i in range(tries):
        try:
            os.replace(tmp, cmd)
            return
        except PermissionError:  # Windows: the window (take), a scanner or the hand-off check has it open right now
            if i == tries - 1:
                raise
            time.sleep(min(0.02 * (i + 1), 0.2))


def take(cmd: Path) -> list[dict]:
    """The window side: take every queued request at once (renamed away first, so a click posted meanwhile starts
    a new file and is read next time, never lost)."""
    taken = cmd.with_name(cmd.name + ".taken")
    try:
        os.replace(cmd, taken)
    except OSError:  # nothing queued (or the tray is writing it right now: next time)
        return []
    try:
        raw = taken.read_text(encoding="utf-8")
        taken.unlink(missing_ok=True)
    except OSError:
        return []
    out = []
    for ln in raw.splitlines():
        try:
            req = json.loads(ln)
        except ValueError:
            continue
        if isinstance(req, dict):
            out.append(req)
    return out


class WindowManager:
    """Owns the window process. open(path) shows that page, starting the window if it isn't running."""

    def __init__(self, data_dir: Path, enabled: bool = True):
        self.data = Path(data_dir)
        self.cmd = self.data / "window.cmd"
        self.enabled = enabled
        self.proc: subprocess.Popen | None = None
        self.lock = threading.Lock()

    def _argv(self, path: str) -> list[str]:
        from lock_and_land.config import FROZEN
        if FROZEN:
            return [sys.executable, "--window", path, str(self.cmd)]
        return [sys.executable, "-m", "lock_and_land.desktop", "--window", path, str(self.cmd)]

    def alive(self) -> bool:
        return bool(self.proc and self.proc.poll() is None)

    def pid(self) -> int | None:
        """The window process's id while it runs (desktop/confirm.py owns its boxes by that window)."""
        return self.proc.pid if self.alive() else None

    def open(self, path: str = "/") -> str:
        """Returns 'shown' (existing window), 'started' or 'off'."""
        path = path if path.startswith("/") else "/" + path
        if not self.enabled:
            log.info("app window is turned off (desktop.window: false)")
            return "off"
        with self.lock:
            if self.alive():
                post(self.cmd, {"path": path})
                proc = self.proc
                threading.Thread(target=self._ensure_taken, args=(proc, path), name="window-handoff",
                                 daemon=True).start()
                return "shown"
            self._spawn(path)
            return "started"

    HANDOFF_WAIT = 4.0  # the window reads window.cmd every 0.8 s

    def _spawn(self, path: str) -> None:
        self.cmd.unlink(missing_ok=True)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.proc = subprocess.Popen(self._argv(path), creationflags=flags, close_fds=True)

    def _ensure_taken(self, proc, path: str) -> None:
        """A window that was just closed (Minimise to tray) can still be shutting down for a second: it never reads
        the request, and the new start showed nothing (QA S1). Once that window process has gone with the request
        still waiting, start a fresh window for it."""
        end = time.monotonic() + self.HANDOFF_WAIT
        while time.monotonic() < end:
            if not self.cmd.exists():
                return  # the window took it
            if proc.poll() is not None:
                break
            time.sleep(0.1)
        else:
            if proc.poll() is None:  # still running and not reading: wait for it to finish closing, then reopen
                try:
                    proc.wait(self.HANDOFF_WAIT)
                except (subprocess.TimeoutExpired, AttributeError):
                    log.warning("the window isn't taking requests and doesn't close")
                    return
        with self.lock:
            if self.proc is proc and self.cmd.exists():
                log.info("the window closed before showing %s: opening a new one", path)
                self._spawn(path)

    def reload(self) -> None:
        """Show the open window's page again (after the language changed in the tray)."""
        with self.lock:
            if self.alive():
                post(self.cmd, {"reload": True})

    def theme(self) -> str | None:
        """The saved light/dark choice ("light", "dark") or None when the app follows the system."""
        t = read_prefs(self.data).get(THEME_KEY)
        return t if t in ("light", "dark") else None

    def dark(self) -> bool:
        """What the window shows now: the saved choice, or the system's when nothing is saved."""
        t = self.theme()
        return t == "dark" if t else system_dark()

    def toggle_theme(self) -> str:
        t = "light" if self.dark() else "dark"
        self.set_theme(t)
        return t

    def set_theme(self, theme: str | None) -> None:
        """Save the choice (the tray's Dark mode item) and switch an open window straight away."""
        theme = theme if theme in ("light", "dark") else None
        write_pref(self.data, THEME_KEY, theme)
        with self.lock:
            if self.alive():
                post(self.cmd, {"theme": theme})

    def close(self) -> None:
        if self.alive():
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()


# ---------------- window process ----------------

# Put first in every page: fetch(), links, window.open, the clipboard and saved filters go through the bridge.
SHIM = r"""<script>(function(){
const ready=new Promise(r=>{if(window.pywebview&&window.pywebview.api&&window.pywebview.api.http)r();else window.addEventListener('pywebviewready',()=>r())});
const api=async()=>{await ready;return window.pywebview.api};
const b64=u8=>{let s='';for(let i=0;i<u8.length;i+=32768)s+=String.fromCharCode.apply(null,u8.subarray(i,i+32768));return btoa(s)};
const unb64=s=>{const b=atob(s||''),u=new Uint8Array(b.length);for(let i=0;i<b.length;i++)u[i]=b.charCodeAt(i);return u};
const realFetch=window.fetch.bind(window);
window.LL_APP=true;window.LL_PATH=__PATH__;window.LL_HASH=__HASH__;
window.fetch=async function(input,init){init=init||{};const url=typeof input==='string'?input:input.url;
  if(/^[a-z]+:/i.test(url))return realFetch(input,init);
  const headers={};new Headers(init.headers||{}).forEach((v,k)=>headers[k]=v);
  let body='';const b=init.body;
  if(b!=null){if(typeof b==='string')body=b64(new TextEncoder().encode(b));else if(b instanceof Blob)body=b64(new Uint8Array(await b.arrayBuffer()));
    else if(b instanceof ArrayBuffer)body=b64(new Uint8Array(b));else if(ArrayBuffer.isView(b))body=b64(new Uint8Array(b.buffer,b.byteOffset,b.byteLength));
    else body=b64(new TextEncoder().encode(String(b)))}
  const r=await (await api()).http(init.method||'GET',url,headers,body);
  if(!r||!r.ok)throw new TypeError((r&&r.error)||'The app is not answering');
  const nobody=[101,204,205,304].includes(r.status);
  return new Response(nobody?null:unb64(r.body),{status:r.status,headers:r.headers})};
window.llGo=async p=>{const a=await api();a.go(p)};
window.llReload=()=>window.llGo(window.LL_PATH+(window.LL_HASH||''));
window.open=function(u){u=String(u||'');if(u.startsWith('/'))window.llGo(u);else if(/^(https?|mailto):/i.test(u))api().then(a=>a.external(u));return null};
document.addEventListener('click',e=>{const a=e.target.closest&&e.target.closest('a[href]');if(!a||e.defaultPrevented)return;
  const h=(a.getAttribute('href')||'').trim();if(!h||h.startsWith('#'))return;
  e.preventDefault();if(h.startsWith('/'))window.llGo(h);else if(/^(https?|mailto):/i.test(h))api().then(x=>x.external(h))},true);
window.llCopy=async(t,secret)=>{const a=await api(),s=String(t??''),ok=await (secret?a.copy(s,true):a.copy(s));if(ok===false)throw new Error('Could not copy to the clipboard');return true};
try{if(navigator.clipboard)navigator.clipboard.writeText=window.llCopy;else Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:window.llCopy}})}catch(e){}
window.__llErrors=[];addEventListener('error',e=>window.__llErrors.push(String(e.message||e.type)));
addEventListener('unhandledrejection',e=>window.__llErrors.push('promise: '+String(e.reason&&e.reason.message||e.reason)));
addEventListener('securitypolicyviolation',e=>window.__llErrors.push('CSP blocked '+e.violatedDirective+' '+e.blockedURI));
const PREFS=__PREFS__;
const store={getItem:k=>k in PREFS?PREFS[k]:null,setItem:(k,v)=>{PREFS[k]=String(v);api().then(a=>a.pref(k,String(v)))},
  removeItem:k=>{delete PREFS[k];api().then(a=>a.pref(k,null))},clear:()=>{},key:i=>Object.keys(PREFS)[i]??null,get length(){return Object.keys(PREFS).length}};
try{Object.defineProperty(window,'localStorage',{configurable:true,get:()=>store})}catch(e){}
})();</script>"""

# Before the first page arrives. Same colours as the pages (static/theme/theme.css) and the saved light/dark choice.
_LIGHT, _DARK = ("#f7f7f5", "#66655f"), ("#161614", "#a8a79f")


def loading_page(theme: str | None = None) -> str:
    if theme in ("light", "dark"):
        bg, fg = _DARK if theme == "dark" else _LIGHT
        css = f"body{{background:{bg};color:{fg}}}"
    else:
        css = (f"body{{background:{_LIGHT[0]};color:{_LIGHT[1]}}}"
               f"@media (prefers-color-scheme:dark){{body{{background:{_DARK[0]};color:{_DARK[1]}}}}}")
    return ("<!doctype html><meta charset=utf-8><style>" + css + "</style><body style='margin:0;display:grid;"
            "place-items:center;height:100vh;font:15px system-ui'>Opening Lock &amp; Land…</body>")


LOADING = loading_page()

MAX_KEY = "ll_maximized"  # the window opens maximised again if you left it maximised (QA R5)
THEME_KEY = "ll_theme"  # the pages' localStorage key (static/theme/theme.js), kept in window/prefs.json
CLOSE_KEY = "close_action"  # what the window's X does once remembered: "tray" (keep running) or "quit"
CLOSE_ACTIONS = ("tray", "quit")


def close_action(data_dir: Path) -> str | None:
    """The remembered choice for the window's X, or None to ask each time."""
    v = read_prefs(data_dir).get(CLOSE_KEY)
    return v if v in CLOSE_ACTIONS else None


def close_prompt_js(code: str) -> str:
    """Script that shows "Close Lock & Land?" over the current page. Returns true once shown."""
    from lock_and_land.i18n import t
    txt = {
        "title": t("Close Lock & Land?", code),
        "body": t("Keep it running in the tray to keep fetching jobs and writing letters, or quit to stop everything.", code),
        "tray": t("Minimise to tray", code),
        "quit": t("Quit", code),
        "cancel": t("Cancel", code),
        "remember": t("Remember my choice", code),
        "later": t("You can change this later in the tray menu: When I close the window.", code),
    }
    return "(function(T){" + r"""
if(document.getElementById('ll-close'))return true;
const d=document.createElement('div');d.id='ll-close';
d.setAttribute('style','position:fixed;inset:0;z-index:2147483647;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;font:15px/1.5 system-ui,-apple-system,Segoe UI,sans-serif');
const b=document.createElement('div');b.setAttribute('role','dialog');b.setAttribute('aria-modal','true');
b.setAttribute('style','background:var(--card,#fff);color:var(--ink,#1d1d1b);border:1px solid var(--line,#e3e2dc);border-radius:14px;padding:22px 24px;max-width:440px;width:calc(100% - 32px);box-shadow:0 10px 40px rgba(0,0,0,.3)');
const el=(tag,text,style)=>{const e=document.createElement(tag);e.textContent=text;if(style)e.setAttribute('style',style);return e};
b.appendChild(el('h2',T.title,'font-size:18px;margin:0 0 8px'));
b.appendChild(el('p',T.body,'margin:0 0 14px;color:var(--muted,#66655f);font-size:14px'));
const lab=document.createElement('label');lab.setAttribute('style','display:flex;gap:8px;align-items:center;font-size:14px;margin:0 0 4px;cursor:pointer');
const cb=document.createElement('input');cb.type='checkbox';cb.id='ll-close-remember';lab.appendChild(cb);lab.appendChild(document.createTextNode(T.remember));b.appendChild(lab);
b.appendChild(el('p',T.later,'margin:0 0 16px;color:var(--muted,#66655f);font-size:12px'));
const row=el('div','','display:flex;gap:8px;justify-content:flex-end;flex-wrap:wrap');
const bs='font:inherit;padding:8px 16px;border-radius:9px;cursor:pointer;border:1px solid var(--field-line,#c9c8c1);background:var(--card,#fff);color:var(--ink,#1d1d1b)';
const go=a=>{d.remove();document.removeEventListener('keydown',esc,true);if(a!=='cancel')window.pywebview.api.close_choice(a,cb.checked)};
const esc=e=>{if(e.key==='Escape'){e.preventDefault();go('cancel')}};
const c=el('button',T.cancel,bs);c.type='button';c.onclick=()=>go('cancel');
const q=el('button',T.quit,bs);q.type='button';q.onclick=()=>go('quit');
const m=el('button',T.tray,bs+';background:var(--acc,#c2410c);border-color:var(--acc,#c2410c);color:var(--on-acc,#fff)');m.type='button';m.onclick=()=>go('tray');
row.appendChild(c);row.appendChild(q);row.appendChild(m);b.appendChild(row);d.appendChild(b);
document.addEventListener('keydown',esc,true);document.body.appendChild(d);m.focus();return true;
""" + "})(" + json.dumps(txt) + ")"


def system_dark() -> bool:
    """Is Windows or macOS set to dark apps? (what the pages follow until you choose light or dark)"""
    try:
        if sys.platform == "win32":
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
                return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
        if sys.platform == "darwin":
            r = subprocess.run(["defaults", "read", "-g", "AppleInterfaceStyle"], capture_output=True, text=True,
                               timeout=3, check=False)
            return "dark" in (r.stdout or "").lower()
    except (OSError, subprocess.SubprocessError):
        pass
    return False


def read_prefs(data_dir: Path) -> dict:
    return _read_prefs_file(Path(data_dir) / "window" / "prefs.json")


def _read_prefs_file(f: Path) -> dict:
    try:
        p = json.loads(Path(f).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(p, dict):
        return {}
    from lock_and_land import legacy
    legacy.fix_prefs(p, drop=False)  # choices saved before the rename (legacy.py)
    return p


_PREFS_LOCK = threading.Lock()  # the tray, the IPC threads and the window's bridge threads all save prefs


def write_pref(data_dir: Path, key: str, value: str | None) -> None:
    """Save one choice (None removes it) and keep every other one. One writer at a time in this process, and the
    file is replaced in one step, so a reader (or the other process) never sees it half written and drops the rest."""
    save_pref(Path(data_dir) / "window" / "prefs.json", key, value)


def save_pref(f: Path, key: str, value: str | None) -> None:
    """write_pref for a prefs file given by its path (the language choice uses it too)."""
    f = Path(f)
    with _PREFS_LOCK:
        p = _read_prefs_file(f)
        if value is None:
            p.pop(str(key), None)
        else:
            p[str(key)] = str(value)[:20000]
        tmp = f.with_name(f".prefs.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            f.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(p), encoding="utf-8")
            for i in range(10):
                try:
                    os.replace(tmp, f)
                    break
                except PermissionError:  # Windows: someone is reading the file this very moment
                    if i == 9:
                        raise
                    time.sleep(0.02)
        except OSError as e:
            log.debug("saving prefs: %s", e)
            tmp.unlink(missing_ok=True)


# Content Security Policy for every page in the window. The pages are the app's own: their <script> blocks (and the
# bundled map library, added as a script by the page) carry a nonce made fresh for each page load, and nothing else
# runs: no inline onclick="…" handlers (the pages use data-click, static/theme/actions.js), so markup slipped into a
# page by a bug runs nothing. It also stops remote scripts, frames, plugins, form posts and <base> tricks. fetch()
# goes through the bridge, so the page itself needs no network.
# 'unsafe-eval' stays: pywebview builds window.pywebview.api with new Function() and runs evaluate_js through eval()
# inside the page, so without it the bridge (and every page) could break. The pages themselves never eval.
# style-src 'unsafe-inline' stays too: the pages use style="…" attributes and set styles from script.
# LOCK_AND_LAND_NO_CSP=1 turns it off if a WebView version ever objects.
CSP = ("default-src 'none'; script-src 'nonce-{nonce}' 'unsafe-eval'; style-src 'unsafe-inline'; "
       "img-src data: blob:; font-src data:; connect-src 'none'; media-src 'none'; frame-src 'none'; "
       "child-src 'none'; worker-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'")
_SCRIPT_TAG = re.compile(r"<script(?=[\s>])", re.I)


def inject(html: str, path: str, prefs: dict | None = None) -> str:
    """The page as the window shows it: the CSP, the bridge shim, and the nonce on each of the page's own <script>
    tags (the page is the app's own template: data from the app reaches it only through fetch, as text)."""
    import secrets
    p, _, h = path.partition("#")
    nonce = secrets.token_urlsafe(18)
    csp = ("" if os.environ.get("LOCK_AND_LAND_NO_CSP") == "1"
           else f'<meta http-equiv="Content-Security-Policy" content="{CSP.format(nonce=nonce)}">')

    def js(v) -> str:  # a value inside the inline <script>: "</" can't end it early
        return json.dumps(v).replace("</", "<\\/")

    shim = csp + (SHIM.replace("__PATH__", js(p or "/")).replace("__HASH__", js("#" + h if h else ""))
            .replace("__PREFS__", js(prefs or {})))
    html = _SCRIPT_TAG.sub(f'<script nonce="{nonce}"', html)
    shim = _SCRIPT_TAG.sub(f'<script nonce="{nonce}"', shim)
    low = html[:2000].lower()
    i = low.find("<head>")
    if i >= 0:
        i += len("<head>")
        return html[:i] + shim + html[i:]
    return shim + html


def _error_page(msg: str, path: str) -> str:
    from html import escape
    go = json.dumps(path).replace("<", "\\u003c")
    return (f"<!doctype html><meta charset=utf-8><title>Lock &amp; Land</title><style>body{{background:#f7f7f5;color:#1d1d1b}}"
            f"@media (prefers-color-scheme:dark){{body{{background:#161614;color:#ecebe6}}}}</style>"
            f"<body style='font:15px system-ui;padding:40px'>"
            f"<h2>Lock &amp; Land isn't answering</h2><p>{escape(msg)}</p>"
            f"<p><button id=retry>Try again</button></p>"
            f"<script>document.getElementById('retry').addEventListener('click',()=>llGo({go}))</script></body>")


def _win_copy(text: str, secret: bool = False) -> bool:
    """Unicode text onto the Windows clipboard (CF_UNICODETEXT), so accents and symbols survive. A secret (a saved
    site password) is also marked so Windows keeps it out of clipboard history and cloud sync (Win+V)."""
    import ctypes
    from ctypes import wintypes
    k32, u32 = ctypes.WinDLL("kernel32", use_last_error=True), ctypes.WinDLL("user32", use_last_error=True)
    k32.GlobalAlloc.argtypes, k32.GlobalAlloc.restype = [wintypes.UINT, ctypes.c_size_t], wintypes.HGLOBAL
    k32.GlobalLock.argtypes, k32.GlobalLock.restype = [wintypes.HGLOBAL], ctypes.c_void_p
    k32.GlobalUnlock.argtypes, k32.GlobalFree.argtypes = [wintypes.HGLOBAL], [wintypes.HGLOBAL]
    u32.OpenClipboard.argtypes, u32.SetClipboardData.argtypes = [wintypes.HWND], [wintypes.UINT, wintypes.HANDLE]
    u32.SetClipboardData.restype = wintypes.HANDLE
    u32.RegisterClipboardFormatW.argtypes, u32.RegisterClipboardFormatW.restype = [wintypes.LPCWSTR], wintypes.UINT

    def put(fmt: int, data: bytes) -> bool:
        h = k32.GlobalAlloc(0x0002, len(data))  # GMEM_MOVEABLE
        if not h:
            return False
        p = k32.GlobalLock(h)
        ctypes.memmove(p, data, len(data))
        k32.GlobalUnlock(h)
        if not u32.SetClipboardData(fmt, h):  # on success Windows owns the memory
            k32.GlobalFree(h)
            return False
        return True

    for _ in range(10):  # another app may hold the clipboard for a moment
        if u32.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        return False
    try:
        u32.EmptyClipboard()
        if not put(13, (text + "\0").encode("utf-16-le")):  # CF_UNICODETEXT
            return False
        if secret:
            zero = (0).to_bytes(4, "little")  # DWORD 0 = "no"
            for name, data in (("ExcludeClipboardContentFromMonitorProcessing", zero),
                               ("CanIncludeInClipboardHistory", zero), ("CanUploadToCloudClipboard", zero)):
                if not put(u32.RegisterClipboardFormatW(name), data):
                    u32.EmptyClipboard()  # never leave a password on the clipboard without the flags
                    return False
        return True
    finally:
        u32.CloseClipboard()


def import_picked(path: str) -> dict:
    """Unpack the exported backup the person just picked, after the native Yes (Bridge.import_backup)."""
    from lock_and_land import backup
    from lock_and_land.desktop.confirm import ask
    if not ask("Import this exported backup into Lock & Land?",
               "Your settings, CVs and facts are replaced by the ones in the backup (the current files are kept next "
               "to them). The database backup then appears under Daily check and backups, ready to restore."):
        return {"ok": False, "error": "Not confirmed on this computer. Nothing was changed."}
    try:
        return {"ok": True, **backup.import_export(path)}
    except Exception as e:   # a wrong key, a damaged or foreign file: say so on the page
        return {"ok": False, "error": str(e)}


def allow_tray_front() -> bool:
    """Windows only lets the foreground app hand the foreground on. The window is that app when you click: let the
    tray process (its parent, which shows the native Yes/No boxes) take it, so a box never opens behind."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        return bool(ctypes.windll.user32.AllowSetForegroundWindow(os.getppid()))
    except Exception as e:
        log.debug("allow foreground: %s", e)
        return False


class Bridge:
    """What the pages can call (window.pywebview.api.*). Everything else stays in the app."""

    def __init__(self, data_dir: Path):
        self._data = Path(data_dir)
        self._win = None
        self._prefs_file = self._data / "window" / "prefs.json"
        self._closing_ok = False  # set when the window may really close (no prompt)
        self._path = "/"
        self._nav = threading.Lock()  # start-up and the tray's requests both navigate: one at a time, in order

    # --- called from JavaScript ---
    def http(self, method, path, headers, body):
        from lock_and_land.desktop import ipc
        if not str(path).startswith("/"):
            return {"ok": False, "error": "only app paths"}
        if str(method).upper() != "GET":
            allow_tray_front()  # an action you clicked may ask a native Yes/No from the tray: let it come in front
        t0 = time.perf_counter()
        try:
            r = ipc.call(self._data, {"op": "http", "method": method, "path": path, "headers": headers or {},
                                      "body": body or ""}, wait=15)
        except ConnectionError as e:
            return {"ok": False, "error": str(e)}
        ms = (time.perf_counter() - t0) * 1000
        if ms > 800:
            log.info("slow %s %s: %.0f ms round trip, %d bytes", method, str(path).split("?")[0], ms,
                     len(r.get("body") or "") * 3 // 4)
        return r

    def go(self, path):
        threading.Thread(target=self._navigate, args=(str(path or "/"),), daemon=True).start()
        return True

    def external(self, url):
        if str(url).startswith(("http://", "https://", "mailto:")):
            webbrowser.open(str(url))
        return True

    def copy(self, text, secret=False):
        """The page's clipboard. The window's pages have no secure origin, so navigator.clipboard doesn't exist
        there: every Copy button comes here. secret: keep it out of Windows clipboard history. Returns False if
        nothing could be copied."""
        text = str(text or "")
        try:
            if sys.platform == "win32":
                return _win_copy(text, bool(secret))
            if sys.platform == "darwin":
                return subprocess.run(["pbcopy"], input=text.encode("utf-8"), check=False).returncode == 0
        except OSError as e:
            log.warning("copy failed: %s", type(e).__name__)
            return False
        return False

    def pick_folder(self):
        """A native folder picker for Export backup. Returns the folder, or None if the person cancelled."""
        import webview
        try:
            got = self._win.create_file_dialog(webview.FileDialog.FOLDER)
        except Exception as e:
            log.warning("folder picker failed: %s", type(e).__name__)
            return None
        return str(got[0]) if got else None

    def import_backup(self):
        """Import exported backup: a native file picker, a native Yes, then the unpack. Done here, never through a
        page request, so no page script can name a file to read: only the person picking in the dialog can."""
        import webview
        try:
            got = self._win.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=False,
                                               file_types=("Lock & Land backup (*.llbackup;*.zip)", "All files (*.*)"))
        except Exception as e:
            log.warning("file picker failed: %s", type(e).__name__)
            return {"ok": False, "error": "The file picker didn't open"}
        if not got:
            return {"ok": False, "cancelled": True}
        return import_picked(str(got[0]))

    def close_choice(self, action, remember=False):
        """The "Close Lock & Land?" prompt's answer: "tray" closes only the window, "quit" stops the app."""
        action = str(action)
        if action not in CLOSE_ACTIONS:
            return False
        if remember:
            write_pref(self._data, CLOSE_KEY, action)
        if action == "quit":
            threading.Thread(target=self._quit, daemon=True).start()
        else:
            self._close_window()
        return True

    def pref(self, key, value):
        write_pref(self._data, str(key), None if value is None else str(value))
        if str(key) == THEME_KEY:
            self._title_bar()
        return True

    def _title_bar(self) -> None:
        """The Windows title bar follows the app's light/dark choice, not only the system's (QA R5)."""
        if sys.platform != "win32" or getattr(self, "_win", None) is None:
            return
        t = self._prefs().get(THEME_KEY)
        title_bar_dark(_hwnd(self._win), t == "dark" if t in ("light", "dark") else system_dark())

    # --- window side ---
    def _prefs(self) -> dict:
        return read_prefs(self._data)

    def _lang(self) -> str:
        from lock_and_land import i18n
        v = self._prefs().get(i18n.KEY)
        return v if v in i18n.LANGS else i18n.system_lang()

    def _close_window(self) -> None:
        self._closing_ok = True
        try:
            self._win.destroy()
        except Exception as e:
            log.debug("window close: %s", e)

    def _quit(self) -> None:
        """Ask the tray to quit. It shows the Stopping page here, then closes this window itself."""
        from lock_and_land.desktop import ipc
        allow_tray_front()  # "Close Ollama too?" comes from the tray: it may take the foreground
        try:
            r = ipc.call(self._data, {"op": "http", "method": "POST", "path": "/api/app/quit", "headers": {},
                                      "body": ""}, wait=2)
            if r.get("ok") and r.get("status") == 200:
                return
        except ConnectionError as e:
            log.info("quit: the app isn't answering (%s); closing the window", e)
        self._close_window()  # nothing to stop (the app already went): just close

    def _ask_close(self) -> None:
        try:
            if self._win.evaluate_js(close_prompt_js(self._lang())):
                return
        except Exception as e:
            log.info("close prompt: %s", e)
        self._close_window()  # the page can't show the question (still loading, error page): keep the old way

    def _on_closing(self) -> bool:
        """The window's X. False keeps the window open (pywebview's closing event)."""
        if self._closing_ok or self._path.startswith("/stopping"):
            return True
        choice = close_action(self._data)
        if choice == "tray":
            self._closing_ok = True
            return True
        target = self._quit if choice == "quit" else self._ask_close
        threading.Thread(target=target, daemon=True).start()  # never block the window's own thread here
        return False

    def _page(self, path: str) -> str:
        from lock_and_land.desktop import ipc
        try:
            r = ipc.call(self._data, {"op": "http", "method": "GET", "path": path.partition("#")[0]}, wait=20,
                         timeout=60)
        except ConnectionError as e:
            return _error_page(f"{e}. Start Lock & Land again from the Start menu or Applications.", path)
        if not r.get("ok") or r.get("status") != 200:
            return _error_page(r.get("error") or f"That page answered {r.get('status')}", path)
        return base64.b64decode(r["body"]).decode("utf-8", "replace")

    def _navigate(self, path: str) -> None:
        if self._win is None:
            return
        try:
            html = self._page(path)
            with self._nav:
                self._win.load_html(inject(html, path, self._prefs()))
                self._path = path
            log.info("showed %s (%d bytes)", path, len(html))
        except Exception:
            log.exception("couldn't show %s", path)


def _js(win, code: str, timeout: float = 5.0):
    """win.evaluate_js with a time limit. pywebview waits for the script's answer with no limit, and that answer
    never comes if the page is replaced meanwhile or the window is busy: the caller (the tray watcher, the start-up
    check) would hang for good and later tray clicks would be ignored. Raises TimeoutError instead."""
    out: dict = {}

    def go():
        try:
            out["v"] = win.evaluate_js(code)
        except Exception as e:  # noqa: BLE001  (handed to the caller)
            out["e"] = e
    t = threading.Thread(target=go, name="evaluate_js", daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        raise TimeoutError(f"the window didn't answer within {timeout:.0f} s")
    if "e" in out:
        raise out["e"]
    return out.get("v")


def _watch(win, bridge: Bridge, cmd: Path) -> None:
    """Follow the tray's requests: load the page asked for and bring the window to the front."""
    from collections import deque
    seen: deque = deque(maxlen=64)  # a request can be read twice if the tray rewrote the file as it was taken
    while True:
        time.sleep(0.8)  # a tray click shows the page within a second; fewer idle wake-ups
        if getattr(bridge, "_closing_ok", False):  # this window is going away: leave the requests for the next window (QA S1)
            return
        path = None
        for req in take(cmd):
            if req.get("id") and req["id"] in seen:
                continue
            seen.append(req.get("id"))
            if "path" in req:  # several pages asked for at once: only the last one needs showing
                path = req.get("path") or "/"
            elif req.get("reload"):  # the tray changed the language: show the same page again
                try:
                    _js(win, "window.llReload&&window.llReload()")
                except Exception as e:
                    log.debug("window reload: %s", e)
            elif "theme" in req:  # the tray's Dark mode item: switch in place, don't navigate
                try:
                    _js(win, f"window.llSetTheme&&window.llSetTheme({json.dumps(req.get('theme'))})")
                except Exception as e:
                    log.debug("window theme: %s", e)
        if path is None:
            continue
        try:
            bridge._navigate(path)
            _to_front(win)
        except Exception as e:  # window closed meanwhile
            log.debug("window: %s", e)


def _to_front(win) -> None:
    """Show the window and bring it to the front, from a helper thread, without ever stalling the window.

    Not `win.on_top = True` on Windows: pywebview sets the form's TopMost straight from this thread, and a .NET
    property set keeps Python's GIL while Windows waits for the window's own thread to answer. That thread needs
    the GIL for the page's first fetch() (or the Activated event) at that very moment, so both wait for ever: the
    window froze on "Loading…" (Not Responding), most often right after a tray item such as Report a problem.
    The Win32 calls below go through ctypes (GIL released) and are posted to the window (SWP_ASYNCWINDOWPOS), so
    nothing here waits on the window's thread."""
    if sys.platform == "win32":
        hwnd = _hwnd(win)
        if hwnd:
            _win_raise(hwnd)  # restores it only if it is minimised: a maximised window stays maximised
        else:
            win.restore()
        win.show()
        return
    win.restore()
    win.show()
    win.on_top = True  # macOS: pywebview posts this to the main thread (AppHelper.callAfter), so it can't block
    time.sleep(0.3)
    win.on_top = False


def _hwnd(win) -> int:
    try:
        return int(win.native.Handle.ToInt64())
    except Exception as e:
        log.debug("window handle: %s", e)
        return 0


_HWND_TOPMOST, _HWND_NOTOPMOST = -1, -2
_SWP_NOSIZE, _SWP_NOMOVE, _SWP_NOACTIVATE, _SWP_SHOWWINDOW, _SWP_ASYNC = 0x1, 0x2, 0x10, 0x40, 0x4000


def _win_raise(hwnd: int) -> None:
    import ctypes
    from ctypes import wintypes
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    u32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                 ctypes.c_int, wintypes.UINT]
    u32.SetForegroundWindow.argtypes = [wintypes.HWND]
    u32.IsIconic.argtypes = [wintypes.HWND]
    u32.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
    flags = _SWP_NOMOVE | _SWP_NOSIZE | _SWP_ASYNC
    if u32.IsIconic(hwnd):
        u32.ShowWindowAsync(hwnd, 9)  # SW_RESTORE
    u32.SetWindowPos(hwnd, _HWND_TOPMOST, 0, 0, 0, 0, flags | _SWP_SHOWWINDOW)
    time.sleep(0.3)
    u32.SetWindowPos(hwnd, _HWND_NOTOPMOST, 0, 0, 0, 0, flags | _SWP_NOACTIVATE)
    u32.SetForegroundWindow(hwnd)


def _macos_front() -> None:
    """The app is a menu-bar app (no Dock icon); a window needs a regular app to take focus."""
    try:
        from AppKit import NSApplication
        from PyObjCTools import AppHelper

        def go():
            app = NSApplication.sharedApplication()
            app.setActivationPolicy_(0)  # NSApplicationActivationPolicyRegular: Dock icon while the window is open
            app.activateIgnoringOtherApps_(True)
        AppHelper.callAfter(go)
    except Exception as e:
        log.debug("macOS activation: %s", e)


def check() -> int:
    """Build self-test: can this build open a window? (imports the platform's web view backend)."""
    try:
        import webview  # noqa: F401
        if sys.platform == "win32":
            import clr  # noqa: F401  (pythonnet, used for WebView2)
            from webview.platforms import edgechromium  # noqa: F401
        elif sys.platform == "darwin":
            from webview.platforms import cocoa  # noqa: F401
        else:  # Linux: GTK and WebKitGTK from the system, through PyGObject
            from webview.platforms import gtk  # noqa: F401
        print("window: ok")
        return 0
    except Exception as e:
        print(f"window: unavailable ({type(e).__name__}: {e})")
        return 1


def _log_handler(path: Path) -> logging.Handler:
    """window.log, like lock-and-land.log: secrets redacted (Report a problem attaches it) and rotated at 5 MB."""
    from lock_and_land.secrets import log_handler
    return log_handler(path)


def run(path: str, cmd: str) -> int:
    if sys.stdout is None or sys.stderr is None:  # windowed build: no console
        sys.stdout = sys.stdout or open(os.devnull, "w")
        sys.stderr = sys.stderr or open(os.devnull, "w")
    if path.startswith("http"):  # an older tray asked with a URL
        from urllib.parse import urlsplit
        u = urlsplit(path)
        path = (u.path or "/") + (f"?{u.query}" if u.query else "") + (f"#{u.fragment}" if u.fragment else "")
    data = Path(cmd).parent
    try:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                            handlers=[_log_handler(data / "window.log")])
    except OSError:
        pass
    bridge = Bridge(data)
    try:
        import webview
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True  # job ads, Google, Workday: your browser
        prefs = bridge._prefs()
        win = webview.create_window(TITLE, html=loading_page(prefs.get(THEME_KEY)), js_api=bridge, width=1280, height=860, min_size=(420, 500),
                                    text_select=True, zoomable=True, background_color="#f7f7f5",
                                    maximized=opens_maximized(prefs))
        bridge._win = win
        win.events.closing += lambda: bridge._on_closing()
        remember_maximized(win, data)
        threading.Thread(target=_watch, args=(win, bridge, Path(cmd)), daemon=True).start()

        def started():
            if sys.platform == "darwin":
                _macos_front()
            # Wait until the web view has shown its first (loading) page. Loading ours earlier races the web view's
            # own start-up, which then puts the loading page back: the window stayed on "Opening…" forever.
            if not win.events.loaded.wait(30):
                log.warning("the web view took over 30 s to start")
            bridge._title_bar()
            log.info("window ready, opening %s", path)
            for attempt in range(3):  # belt and braces: if the loading page is still there, load again
                bridge._navigate(path)
                time.sleep(4 + 4 * attempt)
                try:
                    if _js(win, "document.title"):  # every app page has a title; the loading page has none
                        return
                except Exception as e:
                    log.debug("title check: %s", e)
                log.warning("page didn't appear, retrying (%d)", attempt + 1)
        kw = {"private_mode": False, "storage_path": str(data / "window")}
        if sys.platform == "win32":
            kw["gui"] = "edgechromium"
        elif sys.platform.startswith("linux"):
            kw["gui"] = "gtk"
        webview.start(started, **kw)
        # The window is closed. pywebview runs start-up and page calls in non-daemon threads; one still waiting
        # (a slow page) would keep this process alive with no window, and the tray's Open would then do nothing.
        logging.shutdown()
        os._exit(0)
    except Exception as e:
        log.warning("no app window (%s)", e)
        _no_window(str(e))
        return 1


DWMWA_USE_IMMERSIVE_DARK_MODE = 20
_SWP_FRAMECHANGED, _SWP_NOZORDER = 0x20, 0x4


def title_bar_dark(hwnd: int, dark: bool, dwm=None, user32=None) -> bool:
    """Paint a window's title bar dark or light (Windows 10 2004+ / 11). False when it couldn't."""
    if not hwnd:
        return False
    try:
        import ctypes
        dwm = dwm or ctypes.windll.dwmapi
        user32 = user32 or ctypes.windll.user32
        val = ctypes.c_int(1 if dark else 0)
        if dwm.DwmSetWindowAttribute(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, ctypes.byref(val), ctypes.sizeof(val)):
            return False
        user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, _SWP_FRAMECHANGED | _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOZORDER
                            | _SWP_NOACTIVATE)  # repaint the frame now
        return True
    except Exception as e:
        log.debug("title bar colour: %s", e)
        return False


def opens_maximized(prefs: dict) -> bool:
    return str(prefs.get(MAX_KEY, "")).lower() == "true"


def remember_maximized(win, data: Path) -> None:
    """Maximise or restore the window and the choice is kept for the next time it opens (QA R5)."""
    try:
        win.events.maximized += lambda *a: write_pref(data, MAX_KEY, "true")
        win.events.restored += lambda *a: write_pref(data, MAX_KEY, "false")
    except AttributeError:  # an older pywebview without these events
        pass


def _no_window(err: str) -> None:
    msg = (f"{TITLE} couldn't open its window ({err}).\n\nOn Windows, install the Microsoft Edge WebView2 Runtime "
           "(free, from microsoft.com), then open the app again. It keeps working in the background meanwhile.")
    if sys.platform.startswith("linux"):
        from lock_and_land.hostenv import install_hint
        msg = (f"{TITLE} couldn't open its window ({err}).\n\nIt needs WebKitGTK from your system. Install it with:\n"
               f"{install_hint()}\n\nthen open the app again. It keeps working in the background meanwhile.")
    try:
        if sys.platform.startswith("linux"):
            from lock_and_land.hostenv import alert
            alert(TITLE, msg)
        elif sys.platform == "win32":
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, msg, TITLE, 0x30)
        elif sys.platform == "darwin":
            subprocess.run(["osascript", "-e", f'display alert "{TITLE}" message {json.dumps(msg)}'], timeout=60)
    except Exception:
        pass


# ---------------- self-test: every page in a real window, in a throwaway data folder ----------------

CHECKS = {
    "/": "!!document.querySelector('nav') && !/^\\s*Loading/.test((document.querySelector('#list,#main,main')||{}).innerText||'')",
    "/connections": "!!document.querySelector('#aicard') || !!document.querySelector('.card')",
    "/setup": "!!document.querySelector('#pk_home_city') && !!document.querySelector('#roles')",
    "/report": "!!document.querySelector('#what') && !!document.querySelector('#dev')",
}
TRAY_ROUNDS = 16  # tray clicks the self-test makes (Report a problem / Open, in turn)


def _tray_clicks(win, bridge: Bridge, cmd: Path, out: str | None, res: dict) -> dict:
    """Click the tray the way a person does: ask the open window for a page through window.cmd (the tray's own
    channel), let it come to the front, and check the window still answers. A window that stops answering is
    frozen for good (its own thread is stuck), so the result is written and the self-test ends right there."""
    threading.Thread(target=_watch, args=(win, bridge, cmd), daemon=True).start()
    front: dict = {"rounds": 0, "ok": False}
    for i in range(TRAY_ROUNDS):
        path = "/report" if i % 2 == 0 else "/"
        cmd.write_text(json.dumps({"path": path, "t": time.time()}), encoding="utf-8")
        t0 = time.time()
        while cmd.exists() and time.time() - t0 < 15:
            time.sleep(0.05)
        stuck = "the window stopped taking tray requests" if cmd.exists() else ""
        if not stuck:
            time.sleep(0.4 + (i % 4) * 0.3)  # the new page's first requests run now
            try:
                _js(win, "document.title", 15)
            except Exception as e:
                stuck = f"the window stopped answering ({type(e).__name__})"
        if stuck:
            front.update(stuck=stuck, at=path)
            res["front"] = front
            text = json.dumps(res, indent=1)
            print(text)
            if out:
                Path(out).write_text(text, encoding="utf-8")
            os._exit(1)  # the window's thread is stuck: closing it would hang too
        front["rounds"] += 1
    front["ok"] = True
    return front


def _listening_ports() -> list[str]:
    """TCP ports this process listens on (should be none)."""
    pid = str(os.getpid())
    try:
        if sys.platform == "win32":
            out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, timeout=30,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
            return [ln.split()[1] for ln in out.splitlines() if "LISTENING" in ln and ln.split()[-1] == pid]
        out = subprocess.run(["lsof", "-nP", "-a", "-p", pid, "-iTCP", "-sTCP:LISTEN"], capture_output=True,
                             text=True, timeout=30).stdout
        return [ln.split()[8] for ln in out.splitlines()[1:] if len(ln.split()) > 8]
    except Exception as e:
        return [f"(couldn't check: {e})"]


def selftest(out: str | None = None) -> int:
    """LockAndLand.exe --window-selftest [result.json]: opens the window on a throwaway data folder, shows each page,
    checks it rendered with no script or CSP errors, tries the map, checks no TCP port is open, clicks the tray's
    page items many times (the window must keep answering), then closes."""
    from lock_and_land import connections
    from lock_and_land.config import DATA, HOME
    from lock_and_land.desktop import ipc
    from lock_and_land.review.app import app
    connections.ensure_home()
    DATA.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, handlers=[_log_handler(DATA / "window.log")])
    srv = ipc.Server(DATA, app)
    bridge = Bridge(DATA)
    res: dict = {"home": str(HOME), "pages": {}, "ok": False}
    import webview
    win = webview.create_window(TITLE + " self-test", html=LOADING, js_api=bridge, width=1100, height=800)
    bridge._win = win

    def js(code):
        try:
            return win.evaluate_js(code)
        except Exception as e:
            return f"error: {e}"

    def run_checks():
        try:
            if not win.events.loaded.wait(60):
                res["error"] = "web view didn't start in 60 s"
                return
            for path, check in CHECKS.items():
                t0 = time.time()
                bridge._navigate(path)
                ok = False
                while time.time() - t0 < 25:
                    time.sleep(1)
                    if js(f"Boolean({check})") is True:
                        ok = True
                        break
                time.sleep(1.5)
                res["pages"][path] = {"ok": ok, "seconds": round(time.time() - t0, 1), "title": js("document.title"),
                                      "errors": js("JSON.stringify(window.__llErrors||[])")}
            bridge._navigate("/setup")  # the map lives on the job criteria page (the last page checked may be another)
            time.sleep(3)
            js("toggleMap()")  # the map: bundled library + tiles through the app
            time.sleep(12)
            res["map"] = {"leaflet": js("!!window.L"), "tiles": js("document.querySelectorAll('.leaflet-tile-loaded').length"),
                          "errors": js("JSON.stringify(window.__llErrors||[])")}
            res["listening_ports"] = _listening_ports()
            res["front"] = _tray_clicks(win, bridge, DATA / "window.cmd", out, res)
            res["ok"] = (all(p["ok"] and p["errors"] in ("[]", None) for p in res["pages"].values())
                         and res["map"]["leaflet"] is True and not res["listening_ports"] and res["front"]["ok"])
        except Exception as e:
            res["error"] = f"{type(e).__name__}: {e}"
        finally:
            try:
                win.destroy()
            except Exception:
                pass

    kw = {"private_mode": True}
    if sys.platform == "win32":
        kw["gui"] = "edgechromium"
    try:
        webview.start(lambda: threading.Thread(target=run_checks, daemon=True).start(), **kw)
    except Exception as e:
        res["error"] = f"window: {type(e).__name__}: {e}"
    srv.close()
    text = json.dumps(res, indent=1)
    print(text)
    if out:
        Path(out).write_text(text, encoding="utf-8")
    return 0 if res["ok"] else 1

