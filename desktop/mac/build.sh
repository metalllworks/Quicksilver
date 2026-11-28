#!/bin/bash
# Builds Quicksilver.app (universal: Apple silicon and Intel) and its disk images on macOS.
# Usage: mac/build.sh [tor-arm64-dir] [tor-x64-dir]   (unpacked Tor expert bundles; without them the app has no Tor)
set -euo pipefail
cd "$(dirname "$0")/.."
V=$(tr -d ' \n' < VERSION)
TOR_ARM=${1:-}; TOR_X64=${2:-}
B=build/mac; OUT=dist/mac; APP=$OUT/Quicksilver.app
rm -rf "$B" "$OUT"; mkdir -p "$B" "$APP/Contents/MacOS" "$APP/Contents/Resources"

clang -fobjc-arc -O2 -Wall -Wno-unused-function -Wunguarded-availability-new -arch arm64 -arch x86_64 -mmacosx-version-min=12.0 \
  -DQS_VERSION="\"$V\"" mac/main.m -framework Cocoa -framework WebKit -framework Network -o "$APP/Contents/MacOS/Quicksilver"

cp -R ui "$APP/Contents/Resources/ui"
cp LICENSE "$APP/Contents/Resources/"

ICON=$B/Quicksilver.iconset; mkdir -p "$ICON"
for s in 16 32 128 256 512; do
  sips -z $s $s ui/icon.png --out "$ICON/icon_${s}x${s}.png" >/dev/null
  sips -z $((s*2)) $((s*2)) ui/icon.png --out "$ICON/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$ICON" -o "$APP/Contents/Resources/Quicksilver.icns"

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleIdentifier</key><string>app.quicksilver.Browser</string>
  <key>CFBundleName</key><string>Quicksilver</string>
  <key>CFBundleDisplayName</key><string>Quicksilver</string>
  <key>CFBundleExecutable</key><string>Quicksilver</string>
  <key>CFBundleIconFile</key><string>Quicksilver</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>$V</string>
  <key>CFBundleVersion</key><string>$V</string>
  <key>LSMinimumSystemVersion</key><string>12.0</string>
  <key>LSApplicationCategoryType</key><string>public.app-category.productivity</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSPrincipalClass</key><string>NSApplication</string>
  <key>NSSupportsAutomaticGraphicsSwitching</key><true/>
  <key>NSCameraUsageDescription</key><string>Websites you allow can use the camera.</string>
  <key>NSMicrophoneUsageDescription</key><string>Websites you allow can use the microphone.</string>
  <key>NSLocationUsageDescription</key><string>Websites you allow can see your location.</string>
  <key>CFBundleURLTypes</key><array><dict>
    <key>CFBundleURLName</key><string>Web site URL</string>
    <key>CFBundleURLSchemes</key><array><string>http</string><string>https</string></array>
  </dict></array>
</dict></plist>
PLIST

if [ -n "$TOR_ARM" ] && [ -n "$TOR_X64" ]; then
  T=$APP/Contents/Resources/tor; mkdir -p "$T/data"
  lipo -create "$TOR_ARM/tor/tor" "$TOR_X64/tor/tor" -output "$T/tor"
  for lib in "$TOR_ARM"/tor/*.dylib; do
    n=$(basename "$lib"); lipo -create "$lib" "$TOR_X64/tor/$n" -output "$T/$n"
  done
  cp "$TOR_ARM/data/geoip" "$TOR_ARM/data/geoip6" "$T/data/"
  cp "$TOR_ARM/docs/tor.txt" "$T/LICENSE.txt"
  chmod +x "$T/tor"
  otool -L "$T/tor" | sed 1d
  for f in "$T"/*.dylib "$T/tor"; do codesign --force -s - "$f"; done
fi
codesign --force -s - "$APP"
codesign --verify --verbose "$APP"

for n in AppleSilicon Intel; do
  S=$B/dmg-$n; mkdir -p "$S"; cp -R "$APP" "$S/"; ln -s /Applications "$S/Applications"
  hdiutil create -quiet -volname Quicksilver -srcfolder "$S" -format UDZO -ov "dist/Quicksilver-macOS-$n.dmg"
done
echo "Built $APP $V"
