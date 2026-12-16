# Architecture

## 1. Goals

The pipeline does four things:

1. **Ingest** a live stream through MediaMTX.
2. **Infer** with DeepStream: detect vehicles, track them, classify colour, and
   count boundary crossings without double-counting.
3. **Persist** every event with a timestamp and attributes in PostgreSQL.
4. **Visualise** live metrics and history in React.

Each layer has its own contract, so any one of them can be restarted or replaced
without touching the rest.

## 2. Components

| Component | Responsibility | Process |
|---|---|---|
| **FFmpeg publisher** | Loops the demo traffic video and publishes RTSP `/traffic` | `ffmpeg` |
| **MediaMTX** | RTSP broker; exposes `/traffic`, `/annotated`, HLS, WebRTC, control API | Docker or `mediamtx.exe` |
| **DeepStream app** | Detect -> track -> classify -> count -> DB insert -> annotated RTSP | DeepStream container |
| **Windows runner** | Same contract with YOLOv8 + ByteTrack for Windows demos | `python windows_runner/runner.py` |
| **PostgreSQL** | Event store, indexes, `NOTIFY` trigger | Docker or portable binary |
| **Node API** | Read-only REST, SSE fan-out, `/hls` same-origin proxy | `node backend/server.js` |
| **React dashboard** | Metrics, colour breakdown, chart, table, HLS player | Browser |

### Why both DeepStream and a Windows runner?

DeepStream is Linux-only (Ubuntu or Jetson). `deepstream/app.py` is the real
DeepStream implementation. The Windows runner exists because my dev machine is
Windows and DeepStream can't run there without Ubuntu/WSL2. Both runners:

- read the same RTSP path,
- use the same line geometry and line counter,
- write the same `detections` rows with the same `run_id` behaviour,
- publish the same annotated RTSP path,
- are read by the same API and React app.

The `pipeline_runs.pipeline` column records which engine produced a run
(`deepstream` or `yolov8-fallback`).

## 3. End-to-end sequence

```mermaid
sequenceDiagram
    autonumber
    participant F as FFmpeg
    participant M as MediaMTX
    participant D as Inference (DeepStream / runner)
    participant P as PostgreSQL
    participant A as Node API
    participant R as React

    F->>M: RTSP publish /traffic (looped video)
    M-->>D: RTSP pull /traffic
    D->>D: decode → mux → detect → track → classify
    D->>D: line-crossing probe (tracker ID + dead-band)
    D->>P: async batched INSERT detections
    P-->>A: NOTIFY detections_channel (row JSON)
    A-->>R: SSE event: detection
    D->>M: RTSP publish /annotated (boxes + line)
    R->>A: GET /hls/annotated/index.m3u8
    A->>M: proxy HLS (same origin)
    A-->>R: playlist + segments
```

## 4. Detection event lifecycle

### Geometry

The line is defined by:

- `LINE_ORIENTATION` — `vertical` or `horizontal`
- `LINE_POS` — fraction of width (vertical) or height (horizontal)
- `LINE_SPAN_START/END` — fraction of the other axis

For the demo video (1280x720, traffic left-to-right): `vertical`, `0.5`, span
`0.33-0.95`. That leaves out the sky and the bottom foreground.

### De-duplication

`common/line_counter.py` is a small state machine:

```
for each tracked vehicle:
    side = sign(centroid - line), with a dead-band
    if side changed AND track age >= 3 AND gap < 1.0s AND debounce > 1.2s:
        emit "in" or "out"
    update last position / last seen / hit count
expire tracks unseen for 10s
```

The tracker ID is the identity. A vehicle seen in 100 frames produces one event.
If it leaves the scene and a new track ID appears later, that's a new crossing.

### Event contract

The inference layer submits:

```json
{
  "vehicle_id": 42,
  "vehicle_type": "car",
  "color": "blue",
  "color_confidence": 0.87,
  "detection_confidence": 0.72,
  "direction": "in",
  "line_name": "main_line",
  "camera_id": "traffic-cam-1",
  "bbox_x": 611.6, "bbox_y": 478.6,
  "bbox_w": 38.8,  "bbox_h": 30.0,
  "frame_width": 1280, "frame_height": 720,
  "detected_at": "2026-12-15T14:47:48.925Z"
}
```

`EventWriter` maps that dict to the `detections` row and adds the current
`run_id`.

## 5. Concurrency and back-pressure

- **Inference thread** (GStreamer streaming thread): reads metadata, updates
  the line state, queues events. It never runs SQL.
- **Writer thread**: drains a bounded `queue.Queue` (2,000 events), inserts in
  batches of up to 32 with `execute_values()`, commits, retries failed batches.
- **SSE clients**: the API holds one `LISTEN` connection and a set of response
  streams, so a slow browser can't block the database listener. Heartbeats
  every 20 s keep proxies from closing the connection.
- **HLS**: MediaMTX is the only HLS producer; the API proxies bytes and
  rewrites the cookie-check redirect so the browser sees a same-origin URL.

## 6. Database model

```
pipeline_runs 1 ─── n detections
```

`pipeline_runs` is one inference process start. `detections.run_id` is a
foreign key, which lets the UI ask for the latest run instead of mixing demo
sessions.

Indexes:

- `(run_id, id DESC)` — newest rows for the table.
- `(detected_at DESC)` — retention / time-range queries.
- `(run_id, vehicle_id)` — unique vehicle counts.
- `(run_id, color)` — colour breakdown.

The trigger:

```sql
CREATE FUNCTION notify_detection_insert() RETURNS trigger AS $$
BEGIN
  PERFORM pg_notify('detections_channel', row_to_json(NEW)::text);
  RETURN NEW;
END; $$ LANGUAGE plpgsql;
```

## 7. Failure behaviour

| Failure | Behaviour |
|---|---|
| PostgreSQL down at startup | Writer retries 10x over ~15 s, then the runner exits with an error |
| PostgreSQL down mid-run | Batches retry 3x; failed batches are logged and dropped (counted) |
| API down | Dashboard shows "API offline"; SSE reconnects when it returns |
| SSE blocked | 5 s stats poll keeps the UI fresh |
| MediaMTX down | Inference exits/retries; annotated stream unavailable |
| FFmpeg publisher dies | MediaMTX path goes offline; restart the publisher |
| Annotated publisher dies | Analytics continue; only the video overlay stops |
| Browser HLS error | `hls.js` destroys and retries every 4 s; resumes on new fragments |

## 8. Scaling notes

- **More cameras**: one `nvstreammux` batch, one source per `sink_N` pad. Add
  `camera_id` per source and keep one tracker config for all sources.
- **Higher throughput**: raise `batch-size`, move the OSD/encoder branch to a
  separate GPU stage, or write through ZeroMQ instead of direct SQL.
- **Historical dashboard**: the schema already stores `run_id`; add a
  `GET /api/runs/:id/stats` view or materialise `v_run_summary` per hour.
- **Retention**: partition `detections` by month or add a TTL job; the indexes
  already match the dashboard queries.

## 9. Security / ops notes

- The demo uses trust auth on localhost (Windows) or `postgres/postgres` in
  Compose. Don't expose port 5432 publicly.
- The API is read-only and has no write endpoints.
- MediaMTX is configured without auth for the demo; add users and TLS for any
  non-local deployment.
