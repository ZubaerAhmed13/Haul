#!/bin/bash
# Puts Haul's Python files into the one archive that the Android app unpacks at its first start.
set -euo pipefail
cd "$(dirname "$0")/.."
BUILD=android/build/haul; rm -rf "${BUILD:?}"; mkdir -p "$BUILD"
android/site.sh "$BUILD/site"
A=android/app/src/main/assets; mkdir -p $A
cp app/ads.txt app/post.js app/tr/page.js extension/watch.js android/agent.js app/logo/light.webp app/logo/dark.webp $A/
cp -R app "$BUILD/app"; touch "$BUILD/app/packaged"
mkdir "$BUILD/app/shared"; cp extension/sites.js extension/choose.js extension/watch.js "$BUILD/app/shared/"
find "$BUILD" -name __pycache__ -prune -exec rm -r {} +
OUT="$PWD/android/app/src/main/assets/haul.zip"; rm -f "$OUT"
(cd "$BUILD" && zip -qrX "$OUT" app site)
ls -la "$OUT"
