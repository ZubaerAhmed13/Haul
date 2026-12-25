#!/bin/bash
# Collects the Python parts for the phone. Only packages without machine code: Python itself, its encryption
# library, FFmpeg, aria2 and QuickJS come ready-made for Android from the youtubedl-android project.
set -euo pipefail
cd "$(dirname "$0")/.."
OUT="${1:?Say where to put them}"
rm -rf "${OUT:?}"; mkdir -p "$OUT"
python3 -m pip install -q --no-deps --only-binary :all: --python-version 3.12 --platform any --implementation py --abi none --target "$OUT" \
  yt-dlp yt-dlp-ejs gallery-dl requests urllib3 idna certifi charset-normalizer websockets PySocks
rm -rf "${OUT:?}/bin" "${OUT:?}/share"
find "$OUT" -name __pycache__ -prune -exec rm -r {} +
