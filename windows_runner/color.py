"""Simple HSV based vehicle colour classifier for the Windows runner."""

from __future__ import annotations

from collections import Counter
from typing import Tuple

import cv2
import numpy as np

# OpenCV H is 0-179 (degrees / 2)
_HUE_BUCKETS = [
    ("red", 0, 8),
    ("orange", 8, 20),
    ("yellow", 20, 33),
    ("green", 33, 85),
    ("blue", 85, 130),
    ("purple", 130, 160),
    ("red", 160, 180),
]


def classify_color(frame: np.ndarray, x1: float, y1: float, x2: float, y2: float) -> Tuple[str, float]:
    """Return (colour name, confidence) for the vehicle in the box."""
    h, w = frame.shape[:2]

    # crop the middle of the box so road markings and background don't dominate
    bw, bh = max(1.0, x2 - x1), max(1.0, y2 - y1)
    ix1 = int(max(0, min(w - 1, x1 + bw * 0.18)))
    ix2 = int(max(0, min(w, x2 - bw * 0.18)))
    iy1 = int(max(0, min(h - 1, y1 + bh * 0.18)))
    iy2 = int(max(0, min(h, y2 - bh * 0.18)))
    if ix2 - ix1 < 4 or iy2 - iy1 < 4:
        return "unknown", 0.0

    crop = frame[iy1:iy2, ix1:ix2]
    crop = cv2.resize(crop, (64, 64), interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    hue, sat, val = cv2.split(hsv)
    hue = hue.astype(np.int32)

    mean_v = float(cv2.GaussianBlur(val, (3, 3), 0).mean())
    mean_s = float(sat.mean())

    if mean_v < 55:
        return "black", 0.85
    if mean_s < 32:
        if mean_v > 195:
            return "white", 0.9
        if mean_v > 135:
            return "silver", 0.75
        return "gray", 0.8

    # only count reasonably bright, saturated pixels
    mask = (sat > 45) & (val > 40)
    if int(mask.sum()) < 40:
        return "unknown", 0.0

    counts: Counter[str] = Counter()
    for name, lo, hi in _HUE_BUCKETS:
        if lo < hi:
            n = int(np.count_nonzero(mask & (hue >= lo) & (hue < hi)))
        else:
            n = int(np.count_nonzero(mask & ((hue >= lo) | (hue < hi))))
        if n:
            counts[name] += n

    if not counts:
        return "unknown", 0.0

    # dark orange usually means brown on trucks
    brown_mask = mask & (hue >= 5) & (hue < 22) & (val < 115)
    brown_n = int(np.count_nonzero(brown_mask))
    if brown_n > counts["orange"] * 0.6 and brown_n > 50:
        counts["brown"] = brown_n

    total = sum(counts.values())
    name, n = counts.most_common(1)[0]
    confidence = min(0.99, 0.45 + 0.55 * (n / max(1, total)))
    return name, round(confidence, 3)
