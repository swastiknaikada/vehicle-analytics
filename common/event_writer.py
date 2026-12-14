"""Async PostgreSQL writer for detection events.

The probe runs on the GStreamer streaming thread, so it must not do a DB
round-trip per event. Events are pushed into a bounded queue and a background
thread inserts them in batches.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, Optional

import psycopg2
from psycopg2.extras import execute_values

log = logging.getLogger("event-writer")

INSERT_SQL = """
INSERT INTO detections (
    run_id, vehicle_id, vehicle_type, color, color_confidence,
    detection_confidence, direction, line_name, camera_id,
    bbox_x, bbox_y, bbox_w, bbox_h, frame_width, frame_height, detected_at
) VALUES %s
"""


class EventWriter:
    """Thread-safe, fire-and-forget detection writer."""

    def __init__(
        self,
        dsn: str,
        run_id: str,
        camera_id: str = "traffic-cam-1",
        pipeline: str = "deepstream",
        batch_size: int = 32,
        flush_interval: float = 0.25,
        queue_size: int = 2000,
    ) -> None:
        self.dsn = dsn
        self.run_id = run_id
        self.camera_id = camera_id
        self.pipeline = pipeline
        self.batch_size = batch_size
        self.flush_interval = flush_interval
        self._queue: "queue.Queue[Optional[Dict[str, Any]]]" = queue.Queue(queue_size)
        self._thread = threading.Thread(target=self._run, name="db-writer", daemon=True)
        self._stop = threading.Event()
        self._dropped = 0
        self._written = 0

    def start(self) -> "EventWriter":
        self._register_run()
        self._thread.start()
        return self

    def close(self, timeout: float = 10.0) -> None:
        self._stop.set()
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass
        self._thread.join(timeout=timeout)
        self._finish_run()
        log.info("event writer stopped (written=%d dropped=%d)", self._written, self._dropped)

    def submit(self, event: Dict[str, Any]) -> None:
        """Queue one detection. Never raises or blocks the caller."""
        try:
            self._queue.put_nowait(event)
        except queue.Full:
            self._dropped += 1
            if self._dropped % 50 == 1:
                log.warning("event queue full, dropped %d events so far", self._dropped)

    @property
    def stats(self) -> Dict[str, int]:
        return {"written": self._written, "dropped": self._dropped, "pending": self._queue.qsize()}

    def _connect(self):
        return psycopg2.connect(self.dsn, connect_timeout=5)

    def _register_run(self) -> None:
        # PostgreSQL may still be starting up when the pipeline launches.
        for attempt in range(1, 11):
            try:
                with self._connect() as conn, conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO pipeline_runs (run_id, camera_id, pipeline, started_at)
                        VALUES (%s, %s, %s, %s)
                        ON CONFLICT (run_id) DO NOTHING
                        """,
                        (self.run_id, self.camera_id, self.pipeline, datetime.now(timezone.utc)),
                    )
                log.info("registered run %s (%s)", self.run_id, self.pipeline)
                return
            except Exception as exc:
                log.warning("cannot register run (attempt %d/10): %s", attempt, exc)
                time.sleep(1.5)
        raise RuntimeError("PostgreSQL is not reachable")

    def _finish_run(self) -> None:
        try:
            with self._connect() as conn, conn.cursor() as cur:
                cur.execute(
                    "UPDATE pipeline_runs SET ended_at = now() WHERE run_id = %s AND ended_at IS NULL",
                    (self.run_id,),
                )
        except Exception as exc:
            log.warning("could not close run: %s", exc)

    def _row(self, e: Dict[str, Any]):
        ts = e.get("detected_at") or datetime.now(timezone.utc)
        if isinstance(ts, (int, float)):
            ts = datetime.fromtimestamp(ts, tz=timezone.utc)
        return (
            self.run_id,
            int(e["vehicle_id"]),
            e.get("vehicle_type", "car"),
            e.get("color", "unknown"),
            e.get("color_confidence"),
            e.get("detection_confidence"),
            e["direction"],
            e.get("line_name", "main_line"),
            e.get("camera_id", self.camera_id),
            e.get("bbox_x"),
            e.get("bbox_y"),
            e.get("bbox_w"),
            e.get("bbox_h"),
            e.get("frame_width"),
            e.get("frame_height"),
            ts,
        )

    def _run(self) -> None:
        conn = None
        while not self._stop.is_set() or not self._queue.empty():
            batch = []
            try:
                item = self._queue.get(timeout=self.flush_interval)
                if item is None:
                    break
                batch.append(item)

                deadline = time.monotonic() + self.flush_interval
                while len(batch) < self.batch_size and time.monotonic() < deadline:
                    try:
                        nxt = self._queue.get_nowait()
                    except queue.Empty:
                        break
                    if nxt is None:
                        self._stop.set()
                        break
                    batch.append(nxt)
            except queue.Empty:
                continue

            if not batch:
                continue

            for attempt in range(3):
                try:
                    if conn is None or conn.closed:
                        conn = self._connect()
                    with conn.cursor() as cur:
                        execute_values(cur, INSERT_SQL, [self._row(e) for e in batch])
                    conn.commit()
                    self._written += len(batch)
                    break
                except Exception as exc:
                    log.warning("batch insert failed (attempt %d/3): %s", attempt + 1, exc)
                    try:
                        if conn is not None:
                            conn.rollback()
                    except Exception:
                        pass
                    conn = None
                    time.sleep(0.5)

        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
