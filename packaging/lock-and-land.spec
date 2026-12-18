# PyInstaller spec for the Lock & Land desktop app (Windows .exe folder / macOS .app / Linux folder for the AppImage).
# Build with packaging\build_windows.ps1, packaging/build_mac.sh or packaging/build_linux.sh, not by hand.
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).parent
ASSETS = ROOT / "build" / "assets"
APP_VERSION = "0.7.0"

datas = [
    (str(ROOT / "config.example.yaml"), "."),
    (str(ROOT / "lock_and_land" / "review" / "static"), "lock_and_land/review/static"),  # Leaflet map library, bundled
    (str(ROOT / "lock_and_land" / "i18n" / "es.json"), "lock_and_land/i18n"),  # Spanish for the whole app
    (str(ROOT / "lock_and_land" / "geodata" / "places.tsv.gz"), "lock_and_land/geodata"),  # offline town list (towns.py)
]
# Every page the app serves. A glob, so a new page can't be left out of the build (report.html was, in 0.6.0)
datas += [(str(p), "lock_and_land/review") for p in sorted((ROOT / "lock_and_land" / "review").glob("*.html"))]
datas += collect_data_files("googleapiclient")
datas += collect_data_files("certifi")
datas += collect_data_files("docx")                # python-docx templates (reading Word CVs, writing tailored CVs)
datas += collect_data_files("fpdf")                # fpdf2 colour profile (tailored CV PDFs)
# Licence notices of everything bundled (MIT/BSD/MPL/LGPL ask for them in every copy), made from this build's packages
import importlib.util as _ilu
_tpn_spec = _ilu.spec_from_file_location("third_party_notices", ROOT / "packaging" / "third_party_notices.py")
_tpn = _ilu.module_from_spec(_tpn_spec)
_tpn_spec.loader.exec_module(_tpn)
datas += [(str(_tpn.write(ROOT / "build" / "THIRD-PARTY-NOTICES.txt")), "."), (str(ROOT / "LICENSE"), ".")]

LINUX = sys.platform.startswith("linux")
# pywebview ships backends for every OS (GTK, Qt, CEF, Android): keep only this platform's (EdgeChromium/WinForms on
# Windows, Cocoa on macOS, GTK on Linux) and the shared modules
_WEBVIEW_DROP = ("webview.platforms.qt", "webview.platforms.cef", "webview.platforms.android")
if not LINUX:
    _WEBVIEW_DROP += ("webview.platforms.gtk",)
_webview = [m for m in collect_submodules("webview") if not m.startswith(_WEBVIEW_DROP)]
hidden = (collect_submodules("lock_and_land") + collect_submodules("keyring.backends")
          + collect_submodules("pystray") + collect_submodules("huey") + _webview + ["sqlcipher3", "sqlcipher3.dbapi2"])
if sys.platform == "win32":
    hidden += ["win11toast", "clr"]
if LINUX:
    hidden += ["gi", "gi.repository", "secretstorage", "jeepney"]

a = Analysis(
    [str(ROOT / "packaging" / "entry.py")],
    pathex=[str(ROOT)],
    datas=datas,
    hiddenimports=hidden,
    excludes=["streamlit", "tkinter", "matplotlib", "pytest", "IPython", *_WEBVIEW_DROP, "PyQt5", "PyQt6", "PySide2",
              "PySide6", "cefpython3", "playwright", *([] if LINUX else ["gi"])],
    noarchive=False,
)
if LINUX:
    # The window (GTK + WebKitGTK), the tray (AppIndicator) and the keychain (Secret Service) are the computer's own:
    # PyInstaller's GTK hooks would copy the build machine's GTK, typelibs and their dependencies into the bundle, and
    # those clash with the desktop's (WebKit starts helper processes that load the system libraries). Keep only the
    # Python side of PyGObject; it finds the system typelibs and libraries at run time. Also leave out the base
    # system libraries every desktop has, so the host GTK/WebKit never meets an older copy of them from the bundle.
    import re as _re
    # Libraries the Python side itself needs and a desktop may lack (or have in another version): kept. Libraries
    # vendored inside wheels carry a hash in their name (libjpeg-6dc8d115.so...): private to that wheel, kept too.
    _OWN = _re.compile(r"^(libpython3|libssl\.|libcrypto\.|libmpdec\.|libbz2\.)|-[0-9a-f]{8}(-[0-9a-f]{8})?\.so")
    _GTK_DIRS = ("gi_typelibs/", "share/", "lib/", "gio_modules/", "etc/")

    def _keep(dest: str) -> bool:
        dest = dest.replace("\\", "/")
        if dest.startswith(_GTK_DIRS):
            return False
        name = dest.rsplit("/", 1)[-1]
        if "/" in dest or not name.startswith("lib"):   # inside a package (numpy.libs/, sqlcipher3/, ...) or a module
            return True
        return bool(_OWN.search(name))

    a.binaries = [b for b in a.binaries if _keep(b[0])]
    a.datas = [d for d in a.datas if not d[0].replace("\\", "/").startswith(_GTK_DIRS)]
    # PyInstaller's GTK runtime hooks point GTK, GIO, gdk-pixbuf and the typelib search at the (now empty) bundle
    _GTK_RTH = {"pyi_rth_gi", "pyi_rth_gtk", "pyi_rth_gio", "pyi_rth_glib", "pyi_rth_gdkpixbuf"}
    a.scripts = [x for x in a.scripts if x[0] not in _GTK_RTH]
# googleapiclient ships ~110 MB of discovery documents (its own hook collects them all); only Gmail's is needed
a.datas = [d for d in a.datas
           if not (d[0].replace("\\", "/").startswith("googleapiclient/discovery_cache/documents/")
                   and "gmail.v1" not in d[0])]
pyz = PYZ(a.pure)

VERSION_INFO = None
if sys.platform == "win32":  # what Task Manager, the taskbar and file properties call the exe
    from PyInstaller.utils.win32.versioninfo import (FixedFileInfo, StringFileInfo, StringStruct, StringTable,
                                                     VarFileInfo, VarStruct, VSVersionInfo)
    _v = tuple(int(x) for x in APP_VERSION.split(".")) + (0,)
    VERSION_INFO = VSVersionInfo(
        ffi=FixedFileInfo(filevers=_v, prodvers=_v),
        kids=[StringFileInfo([StringTable("040904B0", [
                  StringStruct("FileDescription", "Lock & Land"), StringStruct("ProductName", "Lock & Land"),
                  StringStruct("CompanyName", "Lock & Land (personal)"), StringStruct("InternalName", "LockAndLand"),
                  StringStruct("OriginalFilename", "LockAndLand.exe"), StringStruct("FileVersion", APP_VERSION),
                  StringStruct("ProductVersion", APP_VERSION)])]),
              VarFileInfo([VarStruct("Translation", [1033, 1200])])])
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="lock-and-land" if LINUX else "LockAndLand",  # LockAndLand.exe / Lock & Land.app/Contents/MacOS/LockAndLand
    console=False,                      # tray app: no console window
    icon=None if LINUX else str(ASSETS / ("lock-and-land.ico" if sys.platform == "win32" else "lock-and-land.icns")),
    version=VERSION_INFO,
)
# lock-and-land-mcp: the small console helper AI assistants start (Claude Desktop runs it and talks MCP over its
# stdin/stdout). The tray app is built without a console, so on Windows it can't do that itself. The helper only
# needs the standard library, PyYAML and these few modules: it passes each call to the running app over its pipe.
b = Analysis(
    [str(ROOT / "packaging" / "mcp_entry.py")],
    pathex=[str(ROOT)],
    hiddenimports=["lock_and_land.mcp_stdio", "lock_and_land.assistant_spec", "lock_and_land.desktop.ipc", "lock_and_land.config"],
    excludes=["streamlit", "tkinter", "matplotlib", "pytest", "IPython", "numpy", "fastapi", "starlette", "pydantic",
              "sqlcipher3", "webview", "pystray", "PIL", "googleapiclient", "huey", "keyring", "playwright"],
    noarchive=False,
)
helper = EXE(
    PYZ(b.pure), b.scripts, [],
    exclude_binaries=True,
    name="lock-and-land-mcp",
    console=True,                       # MCP speaks over stdin/stdout; Claude Desktop starts it hidden
    version=VERSION_INFO,
)
if LINUX:  # the helper's libraries: the same rule as the app's (the desktop's own, never a copy)
    b.binaries = [x for x in b.binaries if _keep(x[0])]
    b.datas = [d for d in b.datas if not d[0].replace("\\", "/").startswith(_GTK_DIRS)]
coll = COLLECT(exe, a.binaries, a.datas, helper, b.binaries, b.datas, name="lock-and-land")

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="Lock & Land.app",
        icon=str(ASSETS / "lock-and-land.icns"),
        bundle_identifier="app.lock-and-land",
        version=APP_VERSION,
        info_plist={
            "CFBundleName": "Lock & Land",
            "CFBundleDisplayName": "Lock & Land",
            "LSUIElement": True,                 # menu-bar app, no Dock icon
            "NSHighResolutionCapable": True,
            "CFBundleDevelopmentRegion": "en",
            "CFBundleLocalizations": ["en", "es"],  # the app has English and Spanish
            "CFBundleShortVersionString": APP_VERSION,
            "NSAppleEventsUsageDescription": "Lock & Land shows notifications.",
        },
    )
