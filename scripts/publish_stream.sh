#!/usr/bin/env bash
# Loop a traffic video into MediaMTX over RTSP (the "camera" in the demo).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [ -f "$ROOT/.env" ]; then
  set -a
  # shellcheck disable=SC1091
  source "$ROOT/.env"
  set +a
fi

VIDEO="${VIDEO_FILE:-$ROOT/runtime/assets/traffic.webm}"
FFMPEG="${FFMPEG_BIN:-ffmpeg}"
TARGET="${RTSP_URL:-rtsp://127.0.0.1:8554/traffic}"

if [ ! -f "$VIDEO" ]; then
  echo "Video not found: $VIDEO" >&2
  echo "Run scripts/download_assets.sh first." >&2
  exit 1
fi

echo "Publishing $VIDEO -> $TARGET"
exec "$FFMPEG" -hide_banner -loglevel warning \
  -re -stream_loop -1 -i "$VIDEO" \
  -an -c:v libx264 -preset veryfast -tune zerolatency \
  -pix_fmt yuv420p -g 60 \
  -f rtsp -rtsp_transport tcp "$TARGET"
