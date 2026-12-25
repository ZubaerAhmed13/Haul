#!/bin/bash
# Puts Haul's Python files into the one archive that the Android app unpacks at its first start.
set -euo pipefail
cd "$(dirname "$0")/.."
BUILD=android/build/haul; rm -rf "${BUILD:?}"; mkdir -p "$BUILD"
android/site.sh "$BUILD/site"
cp app/ads.txt app/post.js android/app/src/main/assets/
cp -R app "$BUILD/app"; touch "$BUILD/app/packaged"
find "$BUILD" -name __pycache__ -prune -exec rm -r {} +
OUT="$PWD/android/app/src/main/assets/haul.zip"; rm -f "$OUT"
(cd "$BUILD" && zip -qrX "$OUT" app site)
ls -la "$OUT"
