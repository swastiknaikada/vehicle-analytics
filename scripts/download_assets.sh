#!/usr/bin/env bash
# Download the demo assets (traffic video + YOLO weights).
# The DeepStream path only needs the traffic video for the FFmpeg publisher.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
mkdir -p "$ROOT/runtime/assets" "$ROOT/models"

VIDEO="$ROOT/runtime/assets/traffic.webm"
MODEL="$ROOT/models/yolov8n.pt"

if [ ! -f "$VIDEO" ]; then
  echo "Downloading demo traffic video (Wikimedia Commons, CC BY-SA)..."
  curl -L --fail --retry 3 -o "$VIDEO" \
    "https://upload.wikimedia.org/wikipedia/commons/7/75/Motorway_A40_-_on_bridge_above_the_traffic.webm"
else
  echo "Video already present: $VIDEO"
fi

if [ ! -f "$MODEL" ]; then
  echo "Downloading YOLOv8n weights (Windows fallback runner)..."
  curl -L --fail --retry 3 -o "$MODEL" \
    "https://github.com/ultralytics/assets/releases/download/v8.3.0/yolov8n.pt"
else
  echo "Model already present: $MODEL"
fi

echo "Done. Start MediaMTX, publish the stream, then run the DeepStream container."
