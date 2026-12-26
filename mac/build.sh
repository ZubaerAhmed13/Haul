#!/bin/bash
# Builds Haul.app and a DMG. Usage: mac/build.sh arm64|x86_64
set -euo pipefail
cd "$(dirname "$0")/.."
ARCH="${1:?Say arm64 or x86_64}"; VERSION="$(cat app/VERSION)"
[ "$ARCH" = arm64 ] && { CPU=aarch64; NAME="Apple-silicon"; } || { CPU=x86_64; NAME="Intel"; }
OUT="$PWD/build/$ARCH"; APP="$OUT/Haul.app"; RES="$APP/Contents/Resources"
[ -e "$OUT" ] && { echo "Already built: move $OUT away first."; exit 1; }
mkdir -p "$RES" "$APP/Contents/MacOS" dist

# Python that works from any folder, with everything Haul needs
UV_PYTHON_INSTALL_DIR="$PWD/build/py-$ARCH" uv python install --no-bin "cpython-3.13-macos-$CPU-none"
cp -RL "$(find "build/py-$ARCH" -maxdepth 1 -type d -name "cpython-3.13.*" | head -1)" "$RES/python"
PY="$RES/python"; LIB="$PY/lib/python3.13"; SITE="$LIB/site-packages"
MACOSX_DEPLOYMENT_TARGET=12.0 uv pip install --python-platform "$CPU-apple-darwin" --python-version 3.13 \
  --only-binary :all: --target "build/site-$ARCH" -r app/requirements.txt
[ -f "build/site-$ARCH/bin/deno" ] && mv "build/site-$ARCH/bin/deno" "$PY/bin/deno"
cp -R "build/site-$ARCH"/. "$SITE/"

# Leave out what Haul never uses. ${X:?} stops the script if X is ever empty.
rm -f "${LIB:?}/EXTERNALLY-MANAGED"
rm -rf "${SITE:?}/bin" "${PY:?}/include" "${PY:?}/share"
rm -rf "${LIB:?}/test" "${LIB:?}/idlelib" "${LIB:?}/tkinter" "${LIB:?}/turtledemo" "${LIB:?}/ensurepip"
find "${LIB:?}/lib-dynload" -name '_tkinter*' -delete
cp -R app "$RES/app"; touch "$RES/app/packaged"
cp -R extension "$RES/app/extension"; rm -f "$RES/app/extension/make_safari.py"

xcrun swiftc -O -target "$ARCH-apple-macos12.0" -o "$APP/Contents/MacOS/Haul" mac/Haul.swift -framework Cocoa -framework WebKit -framework SafariServices -framework Network
sed "s/@VERSION@/$VERSION/" mac/Info.plist > "$APP/Contents/Info.plist"
# The extension for Safari has to live inside the app
APPEX="$APP/Contents/PlugIns/Haul Safari.appex"; mkdir -p "$APPEX/Contents/MacOS" "$APPEX/Contents/Resources"
xcrun swiftc -O -parse-as-library -application-extension -module-name HaulSafari -target "$ARCH-apple-macos12.0" \
  -o "$APPEX/Contents/MacOS/HaulSafari" mac/SafariHandler.swift -framework SafariServices -Xlinker -e -Xlinker _NSExtensionMain
sed "s/@VERSION@/$VERSION/" mac/Safari-Info.plist > "$APPEX/Contents/Info.plist"
python3 extension/make_safari.py "$APPEX/Contents/Resources"
# "Haul" in the Share menu. Unlike the Safari extension it works without a registration at Apple.
SHARE="$APP/Contents/PlugIns/Haul Share.appex"; mkdir -p "$SHARE/Contents/MacOS"
xcrun swiftc -O -parse-as-library -application-extension -module-name HaulShare -target "$ARCH-apple-macos12.0" \
  -o "$SHARE/Contents/MacOS/HaulShare" mac/ShareHandler.swift -framework Cocoa -Xlinker -e -Xlinker _NSExtensionMain
sed "s/@VERSION@/$VERSION/" mac/Share-Info.plist > "$SHARE/Contents/Info.plist"
SET="$OUT/icon.iconset"; mkdir "$SET"
for s in 16 32 128 256 512; do
  sips -z $s $s mac/icon.png --out "$SET/icon_${s}x$s.png" >/dev/null
  sips -z $((s*2)) $((s*2)) mac/icon.png --out "$SET/icon_${s}x$s@2x.png" >/dev/null
done
iconutil -c icns "$SET" -o "$RES/Haul.icns"

# Compiled files that never change, so they do not break the seal
if arch "-$ARCH" /usr/bin/true 2>/dev/null; then
  "$PY/bin/python3" -m compileall -q -f --invalidation-mode unchecked-hash "$LIB" "$RES/app" >/dev/null || true
fi
codesign --force --sign - --entitlements mac/Safari.entitlements "$APPEX"
codesign --force --sign - --entitlements mac/Share.entitlements "$SHARE"
codesign --force --sign - "$APP"
codesign --verify --deep --strict "$APP"

[ -n "${HAUL_ONLY_APP:-}" ] && exit 0
STAGE="$OUT/dmg"; mkdir "$STAGE"; cp -R "$APP" "$STAGE/"; ln -s /Applications "$STAGE/Applications"
DMG="dist/Haul-Mac-$NAME.dmg"
for n in 1 2 3 4; do hdiutil create -quiet -ov -volname Haul -srcfolder "$STAGE" -format ULFO "$DMG" && break; sleep 5; done
du -sh "$APP" "$DMG"
