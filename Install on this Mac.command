#!/bin/bash
# Builds Haul on this Mac, with the browser extension for Chrome, Edge, Brave and Safari inside.
# Needs Apple's free Command Line Tools and an internet connection. Takes a few minutes.
cd "$(dirname "$0")" || exit 1
HERE="$PWD"
BASE="$HOME/Library/Application Support/Haul"
UV="$BASE/uv"
VERSION=0.11.32
case "$(uname -m)" in
  arm64) ARCH=arm64; TARGET=aarch64-apple-darwin; SUM=ed336d0ba49db8ef89b2b41fffa372ce63bd032f22a56f001c265891aec32829 ;;
  *) ARCH=x86_64; TARGET=x86_64-apple-darwin; SUM=77f5ca26c0de20e992a3677a174fe1121ee25c36f9b1434a863f75bf077a05eb ;;
esac

fail() { echo; echo "STOPPED: $1"; echo "Send a photo or a copy of this window to get help."; read -r -p "Press Enter to close." _; exit 1; }
tools() { xcode-select -p >/dev/null 2>&1 && xcrun --find swiftc >/dev/null 2>&1; }

[ -f mac/build.sh ] || fail "Some files are missing. Unzip the download again and keep the folder together."
echo "Step 1 of 3: Apple's tools"
if ! tools; then
  echo "  macOS now asks to install the Command Line Tools. Click Install and wait."
  echo "  This can take 10 minutes or more. Leave this window open, it continues by itself."
  xcode-select --install >/dev/null 2>&1
  n=0
  until tools; do sleep 10; n=$((n + 1)); [ $n -gt 540 ] && fail "The tools were not installed."; done
fi
echo "  Ready."

echo "Step 2 of 3: Building Haul. This takes a few minutes."
mkdir -p "$BASE" || fail "Haul can't write to $BASE."
WORK="$(mktemp -d)" || fail "No temporary folder."
if [ ! -x "$UV" ]; then
  curl -fsSL --retry 3 -o "$WORK/uv.tar.gz" "https://github.com/astral-sh/uv/releases/download/$VERSION/uv-$TARGET.tar.gz" || fail "The download failed. Check your internet connection."
  echo "$SUM  $WORK/uv.tar.gz" | shasum -a 256 -c - >/dev/null 2>&1 || fail "A downloaded file is damaged, so it was not used."
  tar -xzf "$WORK/uv.tar.gz" -C "$WORK" && mv "$WORK/uv-$TARGET/uv" "$UV" || fail "Unpacking failed."
fi
mkdir "$WORK/haul"
for part in app extension mac; do ditto --noextattr --noqtn "$HERE/$part" "$WORK/haul/$part" || fail "Copying failed."; done
cd "$WORK/haul" || fail "Copying failed."
export PATH="$BASE:$PATH" UV_CACHE_DIR="$BASE/uv-cache" UV_NO_CONFIG=1 HAUL_ONLY_APP=1
chmod +x mac/build.sh
if ! mac/build.sh "$ARCH" > "$BASE/build.log" 2>&1; then
  echo; tail -25 "$BASE/build.log"; fail "Building did not work. The lines above say why."
fi
APP="$WORK/haul/build/$ARCH/Haul.app"
[ -d "$APP/Contents/PlugIns/Haul Safari.appex" ] || fail "The Safari part is missing."
echo "  Ready."

echo "Step 3 of 3: Installing"
"$APP/Contents/Resources/python/bin/python3" -B -s "$APP/Contents/Resources/app/app.py" --quit
osascript -e 'tell application id "io.github.zubaerahmed13.haul" to quit' >/dev/null 2>&1
READY="$(mktemp -d "$BASE/New version.XXXX")" || fail "No room for the new version."
mv "$APP" "$READY/Haul.app" || fail "Moving the app failed."
open /Applications
open -R "$READY/Haul.app"
echo
echo "Haul is built. Two Finder windows are open:"
echo "  Drag Haul from the one window into Applications. If macOS asks, choose Replace."
echo "  Then open Haul from Applications."
echo
echo "In Haul, click \"Add to your browser\" at the bottom left."
echo "You can close this window."
