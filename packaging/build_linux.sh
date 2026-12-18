#!/usr/bin/env bash
# Builds dist/LockAndLand-<version>-x86_64.AppImage (one file: download, make executable, run; no root, no install).
#   bash packaging/build_linux.sh
# Needs: Python 3.11 with its shared library (python.org/pyenv builds with --enable-shared, deadsnakes, setup-python),
# and the headers PyGObject compiles against:
#   sudo apt install libgirepository1.0-dev libcairo2-dev pkg-config     (Debian/Ubuntu)
# The AppImage carries Python and every Python package, but uses the computer's own GTK, WebKitGTK (the window),
# AppIndicator (the tray) and Secret Service (the keychain): those are part of the desktop and are kept up to date by
# the distro, which a bundled copy would not be. docs/GUIDE.md lists the one install command per distro.
# Build on the oldest system you want to support (glibc): CI builds on Ubuntu 22.04, so it runs on 22.04 and newer.
set -euo pipefail
VERSION="${1:-0.7.0}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
PY="${PYTHON:-python3.11}"
# appimagetool and the AppImage runtime at exact versions from their GitHub releases, checked against known SHA256s
AIT_URL="https://github.com/AppImage/appimagetool/releases/download/1.9.1/appimagetool-x86_64.AppImage"
AIT_SHA="ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0"
RT_URL="https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64"
RT_SHA="2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d"

[ -x .build-venv/bin/python ] || "$PY" -m venv .build-venv
.build-venv/bin/python -m pip install --quiet --require-hashes -r requirements-app.lock   # exact versions, hash-checked
.build-venv/bin/python -c "import sqlcipher3, gi; print('sqlcipher', sqlcipher3.connect(':memory:').execute('pragma cipher_version').fetchone()[0], '| PyGObject', gi.__version__)"
[ "${SKIP_TESTS:-0}" = 1 ] || .build-venv/bin/python -m pytest -q
.build-venv/bin/python -m lock_and_land.desktop.icon build/assets
.build-venv/bin/python packaging/stamp_build.py
.build-venv/bin/python -m PyInstaller --noconfirm --clean --distpath dist --workpath build/pyi packaging/lock-and-land.spec

fetch() {  # url sha256 dest
  [ -f "$3" ] && echo "$2  $3" | sha256sum -c --quiet - 2>/dev/null && return 0
  curl -fsSL --retry 3 -o "$3" "$1"
  echo "$2  $3" | sha256sum -c --quiet - || { echo "hash mismatch: $1" >&2; rm -f "$3"; exit 1; }
}
mkdir -p build/tools
fetch "$AIT_URL" "$AIT_SHA" build/tools/appimagetool
fetch "$RT_URL" "$RT_SHA" build/tools/runtime-x86_64
chmod +x build/tools/appimagetool

# AppDir: the PyInstaller folder under usr/lib, a launcher, the menu entry and the icon
APPDIR=build/AppDir
rm -rf "$APPDIR" && mkdir -p "$APPDIR/usr/lib" "$APPDIR/usr/share/applications" "$APPDIR/usr/share/icons/hicolor/256x256/apps"
cp -a dist/lock-and-land "$APPDIR/usr/lib/lock-and-land"
cat > "$APPDIR/AppRun" <<'EOF'
#!/bin/sh
# Starts Lock & Land from inside the AppImage. $APPIMAGE (set by the AppImage runtime) is the file you downloaded:
# the app uses it to start itself again (restart, start at login, after an update).
HERE="$(dirname "$(readlink -f "$0")")"
# --mcp: the console helper Claude Desktop (and other MCP apps) start, talking MCP over stdin/stdout
if [ "${1:-}" = "--mcp" ]; then shift; exec "$HERE/usr/lib/lock-and-land/lock-and-land-mcp" "$@"; fi
exec "$HERE/usr/lib/lock-and-land/lock-and-land" "$@"
EOF
chmod +x "$APPDIR/AppRun"
cat > "$APPDIR/lock-and-land.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Lock & Land
Comment=Find jobs, review them, apply with your approval
Exec=lock-and-land
Icon=lock-and-land
Categories=Office;
Terminal=false
StartupWMClass=lock-and-land
X-AppImage-Version=$VERSION
EOF
cp "$APPDIR/lock-and-land.desktop" "$APPDIR/usr/share/applications/"
.build-venv/bin/python -c "from lock_and_land.desktop.icon import image; image(256, pad=0.1).save('$APPDIR/lock-and-land.png')"
cp "$APPDIR/lock-and-land.png" "$APPDIR/usr/share/icons/hicolor/256x256/apps/"
ln -sf lock-and-land.png "$APPDIR/.DirIcon"

OUT="dist/LockAndLand-$VERSION-x86_64.AppImage"
rm -f "$OUT"
# --appimage-extract-and-run: no FUSE needed on the build machine (CI runners have none)
ARCH=x86_64 build/tools/appimagetool --appimage-extract-and-run --no-appstream \
  --runtime-file build/tools/runtime-x86_64 "$APPDIR" "$OUT"
chmod +x "$OUT"
echo '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18"}}' \
  | "$OUT" --appimage-extract-and-run --mcp | grep -q '"lock-and-land"' || { echo "lock-and-land-mcp self-test failed"; exit 1; }
"$OUT" --appimage-extract-and-run --window-check || echo "WARNING: app window (WebKitGTK) not available on this build machine"
echo "AppImage: $ROOT/$OUT"
