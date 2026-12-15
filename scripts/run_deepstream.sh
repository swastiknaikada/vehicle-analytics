#!/usr/bin/env bash
# Run the NVIDIA DeepStream pipeline in the official container.
# Requirements:
#   - Linux (Ubuntu 22.04 recommended) or WSL2 with GPU passthrough
#   - NVIDIA driver + nvidia-container-toolkit
#   - docker login nvcr.io (free NGC account) before the first run
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

: "${DATABASE_URL:=postgresql://postgres:postgres@127.0.0.1:5432/vehicle_analytics}"
: "${RTSP_URL:=rtsp://127.0.0.1:8554/traffic}"
: "${ANNOTATED_RTSP_URL:=rtsp://127.0.0.1:8554/annotated}"
: "${IMAGE:=vehicle-analytics-deepstream:7.1}"

if ! command -v docker >/dev/null 2>&1; then
  echo "docker is required" >&2
  exit 1
fi

if ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
  echo "Building $IMAGE (first run pulls ~20 GB from nvcr.io)..."
  docker build -t "$IMAGE" "$ROOT/deepstream"
fi

echo "Starting DeepStream pipeline..."
exec docker run --rm -it \
  --gpus all \
  --network host \
  --ipc host \
  -v "$ROOT:/app" \
  -w /app \
  -e RTSP_URL="$RTSP_URL" \
  -e ANNOTATED_RTSP_URL="$ANNOTATED_RTSP_URL" \
  -e DATABASE_URL="$DATABASE_URL" \
  -e CAMERA_ID="${CAMERA_ID:-traffic-cam-1}" \
  -e LINE_NAME="${LINE_NAME:-main_line}" \
  -e LINE_ORIENTATION="${LINE_ORIENTATION:-vertical}" \
  -e LINE_POS="${LINE_POS:-0.5}" \
  -e LINE_SPAN_START="${LINE_SPAN_START:-0.33}" \
  -e LINE_SPAN_END="${LINE_SPAN_END:-0.95}" \
  -e MUX_WIDTH="${MUX_WIDTH:-1280}" \
  -e MUX_HEIGHT="${MUX_HEIGHT:-720}" \
  -e PYTHONUNBUFFERED=1 \
  "$IMAGE" \
  python3 deepstream/app.py
