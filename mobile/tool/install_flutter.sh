#!/usr/bin/env bash
# Installs the exact Flutter SDK the phone app is built with, checked against Google's published SHA-256, into
# $RUNNER_TEMP/flutter (CI) or ./.flutter-sdk. No third-party GitHub Action is involved. Bump on purpose: change
# VERSION and the three hashes from https://storage.googleapis.com/flutter_infra_release/releases/releases_<os>.json
set -euo pipefail
VERSION=3.50.2
BASE=https://storage.googleapis.com/flutter_infra_release/releases/stable
case "$(uname -s)-$(uname -m)" in
  Linux-x86_64)  FILE=linux/flutter_linux_${VERSION}-stable.tar.xz;       SHA=7a625ddf6a3370342e36e9a8b81092150f02455457ba81a17286e1ad0fd71462 ;;
  Darwin-arm64)  FILE=macos/flutter_macos_arm64_${VERSION}-stable.zip;    SHA=b68ccf5b6632f71ab0c8c7071e9e5017880933a311c164a51c7d03719f7d9578 ;;
  Darwin-x86_64) FILE=macos/flutter_macos_${VERSION}-stable.zip;          SHA=8f88d13c530affd56b358f0ca81468e44c58c9ce74bfc5c1e691766a994227cb ;;
  *) echo "unsupported platform $(uname -s)-$(uname -m)"; exit 1 ;;
esac
DEST=${RUNNER_TEMP:-$PWD/.flutter-sdk}
mkdir -p "$DEST"
ARCHIVE="$DEST/$(basename "$FILE")"
curl -fsSL --retry 3 -o "$ARCHIVE" "$BASE/$FILE"
echo "$SHA  $ARCHIVE" | shasum -a 256 -c -
case "$ARCHIVE" in
  *.tar.xz) tar -xJf "$ARCHIVE" -C "$DEST" ;;
  *.zip) unzip -q "$ARCHIVE" -d "$DEST" ;;
esac
rm -f "$ARCHIVE"
git config --global --add safe.directory "$DEST/flutter"
"$DEST/flutter/bin/flutter" --disable-analytics >/dev/null
if [ -n "${GITHUB_PATH:-}" ]; then echo "$DEST/flutter/bin" >> "$GITHUB_PATH"; fi
"$DEST/flutter/bin/flutter" --version
