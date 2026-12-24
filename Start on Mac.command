#!/bin/bash
# Starts Haul. The first start downloads what it needs into
# ~/Library/Application Support/Haul. Nothing else on your Mac is changed.
cd "$(dirname "$0")/app" || exit 1
BASE="$HOME/Library/Application Support/Haul"
VERSION=0.11.32
case "$(uname -m)" in
  arm64) TARGET=aarch64-apple-darwin; SUM=ed336d0ba49db8ef89b2b41fffa372ce63bd032f22a56f001c265891aec32829 ;;
  *) TARGET=x86_64-apple-darwin; SUM=77f5ca26c0de20e992a3677a174fe1121ee25c36f9b1434a863f75bf077a05eb ;;
esac
export UV_PYTHON_INSTALL_DIR="$BASE/python" UV_CACHE_DIR="$BASE/uv-cache" UV_NO_CONFIG=1 HAUL_UV="$BASE/uv"
READY="$BASE/env/ready-1"

fail() { echo; echo "$1"; echo "Then start this file again."; read -r -p "Press Enter to close." _; exit 1; }

mkdir -p "$BASE" || fail "Haul can't write to $BASE."
if [ ! -f "$READY" ]; then
  echo "Setting up Haul. This happens once and needs a few minutes."
  if [ ! -x "$HAUL_UV" ]; then
    TMP="$(mktemp -d)"
    curl -fsSL --retry 3 -o "$TMP/uv.tar.gz" "https://github.com/astral-sh/uv/releases/download/$VERSION/uv-$TARGET.tar.gz" || fail "The download failed. Check your internet connection."
    echo "$SUM  $TMP/uv.tar.gz" | shasum -a 256 -c - >/dev/null 2>&1 || fail "The downloaded installer is damaged, so it was not used."
    tar -xzf "$TMP/uv.tar.gz" -C "$TMP" && mv "$TMP/uv-$TARGET/uv" "$HAUL_UV" || fail "Unpacking failed."
    rm -rf "$TMP"
  fi
  rm -rf "$BASE/env"
  "$HAUL_UV" venv --quiet --managed-python --python 3.13 "$BASE/env" || fail "Setting up Python failed. Check your internet connection."
  "$HAUL_UV" pip install --python "$BASE/env/bin/python" -r requirements.txt || fail "Downloading the parts failed. Check your internet connection."
  touch "$READY"
fi
nohup "$BASE/env/bin/python" app.py >/dev/null 2>&1 &
echo "Haul is open. You can close this window."
