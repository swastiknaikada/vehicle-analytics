"""Line crossing counter shared by the DeepStream and Windows runners."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple


@dataclass
class TrackState:
    side: int  # -1 before the line, 1 after it
    last_x: float
    last_y: float
    last_seen: float
    hits: int = 1
    last_cross: float = 0.0
    colors: Counter = field(default_factory=Counter)

    def color(self) -> str:
        return self.colors.most_common(1)[0][0] if self.colors else "unknown"


class LineCounter:
    """Counts tracked objects crossing a horizontal or vertical line."""

    def __init__(
        self,
        orientation: str,
        pos: float,
        span: Tuple[float, float],
        deadband_px: float,
        min_hits: int = 3,
        max_gap: float = 1.0,
    ) -> None:
        self.orientation = orientation
        self.pos_ratio = pos
        self.span = span
        self.deadband_px = deadband_px
        self.min_hits = min_hits
        self.max_gap = max_gap
        self.tracks: Dict[int, TrackState] = {}

    def update(
        self,
        track_id: int,
        cx: float,
        cy: float,
        now: float,
        width: int,
        height: int,
    ) -> Optional[str]:
        """Return 'in' or 'out' if the track crossed the line this frame."""
        if self.orientation == "horizontal":
            line = self.pos_ratio * height
            along, across = cx, cy
            span_lo, span_hi = self.span[0] * width, self.span[1] * width
        else:
            line = self.pos_ratio * width
            along, across = cy, cx
            span_lo, span_hi = self.span[0] * height, self.span[1] * height

        in_span = span_lo <= along <= span_hi

        # Dead band around the line stops the centroid jitter from flipping sides.
        if across < line - self.deadband_px:
            raw_side = -1
        elif across > line + self.deadband_px:
            raw_side = 1
        else:
            raw_side = 0

        st = self.tracks.get(track_id)
        if st is None:
            self.tracks[track_id] = TrackState(
                side=raw_side or -1, last_x=cx, last_y=cy, last_seen=now
            )
            return None

        crossing = None
        gap = now - st.last_seen
        if (
            raw_side != 0
            and raw_side != st.side
            and in_span
            and st.hits >= self.min_hits
            and gap <= self.max_gap
            and now - st.last_cross > 1.2
        ):
            crossing = "in" if st.side < 0 and raw_side > 0 else "out"
            st.last_cross = now
            st.side = raw_side
        elif raw_side != 0:
            st.side = raw_side

        st.last_x, st.last_y = cx, cy
        st.last_seen = now
        st.hits += 1
        return crossing

    def expire(self, now: float, max_age: float = 10.0) -> None:
        stale = [tid for tid, st in self.tracks.items() if now - st.last_seen > max_age]
        for tid in stale:
            self.tracks.pop(tid, None)
