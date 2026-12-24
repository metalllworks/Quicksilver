#!/bin/bash
# Builds Quicksilver for Windows (setup .exe + portable .zip), macOS (.dmg for Intel and Apple silicon) and Linux into dist/.
# Needs Node.js, xorriso and zip. No Wine: the Windows installer is made with NSIS directly.
set -euo pipefail
cd "$(dirname "$0")"; V=$(node -p 'require("./package.json").version')
npm install --no-audit --no-fund >/dev/null
rm -rf dist; npx electron-builder --linux --win --mac -c.win.target=dir >/dev/null
NSIS=$(find "${XDG_CACHE_HOME:-$HOME/.cache}/electron-builder" -path '*linux/makensis' -type f | head -1)
NSISDIR="$(dirname "$(dirname "$NSIS")")" "$NSIS" -V2 -DVERSION="$V" installer.nsi
(cd dist && rm -f "Quicksilver $V - Windows portable.zip" && cd win-unpacked && zip -qr "../Quicksilver $V - Windows portable.zip" .)
for a in mac:Intel mac-arm64:"Apple silicon"; do
  d=${a%%:*}; n=${a#*:}; s=$(mktemp -d); cp -a "dist/$d/Quicksilver.app" LICENSE ../THIRD-PARTY.md "$s/"; ln -s /Applications "$s/Applications"
  xorriso -as mkisofs -quiet -R -V Quicksilver -o "dist/Quicksilver $V - macOS ($n).dmg" "$s" 2>/dev/null; rm -rf "$s"
done
(cd dist && tar -czf "Quicksilver $V - Linux x64.tar.gz" --transform "s,^linux-unpacked,quicksilver-$V," linux-unpacked)
ls -la dist | grep -E "\.exe|\.zip|\.dmg|\.tar\.gz"
