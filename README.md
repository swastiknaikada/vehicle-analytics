# Traffic Vision — Real-Time Vehicle Analytics Pipeline

End-to-end computer vision pipeline that takes a live RTSP traffic stream,
detects and tracks vehicles, classifies their colour, counts the vehicles that
cross a line, stores every crossing in PostgreSQL, and shows the stats live on
a React dashboard.

![Traffic Vision dashboard](docs/dashboard.png)

*Dashboard running against the Windows dev runner. The yellow dashed line in
the video is the counting boundary. A vehicle is counted when the centre of its
tracking box crosses the line.*

## What it does

- **Video ingest** — FFmpeg loops a traffic clip into MediaMTX, which serves it
  as RTSP `/traffic` and HLS.
- **Inference (main pipeline)** — NVIDIA DeepStream Python app:
  `nvstreammux -> nvinfer (TrafficCamNet) -> nvtracker (NvDCF) -> nvinfer
  (Secondary_CarColor) -> custom line-crossing probe`.
- **Inference (Windows dev runner)** — YOLOv8 + ByteTrack runner with a simple
  HSV colour classifier. DeepStream only runs on Linux, so this is what I used
  to run and test the pipeline on my laptop. It writes to the same database and
  feeds the same API and dashboard.
- **Line crossing** — a dashed line is drawn into the video; each tracked
  vehicle is counted once per crossing (dead-band around the line + per-track
  debounce to stop double counts from jitter).
- **Storage** — the GStreamer probe never touches the database directly. Events
  go into a queue and a background thread writes them to PostgreSQL in batches.
- **Dashboard** — React app showing the annotated HLS feed, total unique
  vehicles, inbound/outbound counts, throughput, colour breakdown, a per-minute
  chart and the latest crossing rows.
- **Live updates** — PostgreSQL `LISTEN/NOTIFY` -> Node SSE -> React, so new
  rows show up without refreshing the page.
- **Annotated stream** — the inference process publishes boxes + the count line
  back to MediaMTX `/annotated`; the browser plays it over HLS via a same-origin
  proxy.

## Architecture

```mermaid
flowchart LR
    V["traffic.webm"] -->|FFmpeg loop| M["MediaMTX<br/>RTSP :8554 · HLS :8888"]
    M -->|RTSP /traffic| D["DeepStream pipeline<br/>mux → detector → tracker<br/>→ colour classifier → probe"]
    D -->|"async INSERT"| P[("PostgreSQL<br/>pipeline_runs · detections")]
    D -->|RTSP /annotated| M
    P -->|"LISTEN / NOTIFY"| A["Node API<br/>REST + SSE"]
    M -->|"HLS /annotated"| H["HLS proxy<br/>API server"]
    A --> U["React dashboard"]
    H --> U
```

| Layer | Technology |
|---|---|
| Video broker | MediaMTX 1.22 (RTSP / HLS / WebRTC) |
| CV engine (main) | NVIDIA DeepStream 7.1 (GStreamer, `pyds`) |
| Detector | TrafficCamNet (ResNet-10, 4 classes) |
| Tracker | NvDCF (`libnvds_nvmultiobjecttracker`) |
| Colour classifier | Secondary_CarColor (ResNet-18) |
| CV engine (Windows dev) | Ultralytics YOLOv8 + ByteTrack |
| Database | PostgreSQL 17 |
| API | Node.js + Express + `pg` (SSE) |
| Frontend | React 18 + Vite + Recharts + hls.js |
| Packaging | Docker Compose, Windows PowerShell setup |

### One event, step by step

1. FFmpeg publishes the looped video to `rtsp://mediamtx:8554/traffic`.
2. DeepStream pulls the stream into `nvstreammux` and runs the primary detector.
3. `nvtracker` assigns a stable tracker ID to each vehicle.
4. The secondary classifier runs only on vehicle crops and returns a colour.
5. The buffer probe compares the vehicle centroid with the configured line.
6. On a crossing the probe queues an event (tracker ID, colour, direction, bbox,
   timestamp) and the writer thread inserts it into PostgreSQL.
7. The same frame goes through `nvdsosd` -> H.264 -> `rtspclientsink` to
   MediaMTX `/annotated`, which serves it as HLS.
8. The API gets `NOTIFY detections_channel`, forwards the row over SSE, and the
   dashboard updates.

## Repository layout

```
vehicle-analytics/
├── deepstream/                 # Main DeepStream pipeline
│   ├── app.py                  # mux, pgie, tracker, sgie, probe, OSD, RTSP out
│   ├── configs/                # TrafficCamNet + Secondary_CarColor configs
│   ├── Dockerfile              # DeepStream 7.1 container + DB deps
│   └── requirements.txt
├── windows_runner/             # Windows dev runner (YOLOv8 + ByteTrack)
│   ├── runner.py
│   └── color.py
├── common/
│   ├── event_writer.py         # Async batched PostgreSQL writer
│   └── line_counter.py         # Shared line-crossing state machine
├── database/schema.sql         # Tables, indexes, NOTIFY trigger, summary view
├── backend/                    # Node REST API + SSE + HLS reverse proxy
├── frontend/                   # React dashboard (Vite)
├── infra/mediamtx.yml          # MediaMTX configuration
├── scripts/
│   ├── download_assets.sh
│   ├── publish_stream.sh       # FFmpeg -> MediaMTX
│   ├── run_deepstream.sh       # Docker + GPU
│   └── windows/                # setup / start / stop PowerShell scripts
├── docker-compose.yml          # MediaMTX, PostgreSQL, API, publisher, DeepStream
├── docs/
│   ├── ARCHITECTURE.md
│   └── CREDITS.md
└── README.md
```

## Running it

### Option A — DeepStream (Linux + NVIDIA GPU)

Requirements:

- Ubuntu 22.04 (native is best; WSL2 works for some setups but NVIDIA does not
  officially support DeepStream on WSL2).
- NVIDIA GPU + driver supported by DeepStream 7.1.
- Docker with the [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html).
- A free NVIDIA NGC account (the DeepStream image is on `nvcr.io`).
- Node.js 18+ for local frontend development.

```bash
git clone https://github.com/swastiknaikada/vehicle-analytics.git
cd vehicle-analytics

# 1. Download the demo traffic clip + YOLO weights (weights only for the runner)
./scripts/download_assets.sh

# 2. Start MediaMTX, PostgreSQL, the API and the video publisher
docker compose up -d mediamtx postgres api publisher

# 3. Pull the DeepStream image once (about 20 GB) and run the pipeline
docker login nvcr.io          # username: $oauthtoken, password: NGC API key
./scripts/run_deepstream.sh
```

Open **http://localhost:4000**. The first DeepStream run builds the TensorRT
engines (1-3 minutes), after that they are loaded from `models/engines/`.

Or run everything with Compose:

```bash
docker compose --profile deepstream up -d
```

The DeepStream service needs the GPU reservation block in `docker-compose.yml`.
See [`deepstream/README.md`](deepstream/README.md) for native installation and
troubleshooting.

### Option B — Windows dev runner (no DeepStream)

This runs the same MediaMTX -> PostgreSQL -> API -> React flow on Windows, with
YOLOv8 + ByteTrack doing the inference.

```powershell
# one-time: downloads MediaMTX, FFmpeg, portable PostgreSQL, video, YOLO weights
powershell -ExecutionPolicy Bypass -File scripts\windows\setup.ps1

# start everything and open the dashboard
powershell -ExecutionPolicy Bypass -File scripts\windows\start-demo.ps1

# stop everything
powershell -ExecutionPolicy Bypass -File scripts\windows\stop-demo.ps1

# start a fresh session without restarting Postgres/MediaMTX/API
powershell -ExecutionPolicy Bypass -File scripts\windows\reset-session.ps1
```

Or via npm scripts:

```powershell
npm run setup:win
npm run demo:win
npm run stop:win
```

URLs:

| Service | URL |
|---|---|
| Dashboard | http://localhost:4000 |
| Annotated HLS | http://localhost:8888/annotated/index.m3u8 |
| Source RTSP | rtsp://127.0.0.1:8554/traffic |
| MediaMTX API | http://localhost:9997/v3/paths/list |
| PostgreSQL | `postgresql://postgres@127.0.0.1:5433/vehicle_analytics` |

> **Why is there a Windows runner?** DeepStream only runs on Linux (Ubuntu or
> Jetson), so it can't run natively on my Windows laptop. `deepstream/app.py` is
> the real DeepStream implementation. The Windows runner lets me demonstrate
> the full flow locally with the same schema, events, API and dashboard.

## Implementation notes

### DeepStream pipeline (`deepstream/app.py`)

- `uridecodebin` pulls RTSP; `on_pad_added` links the decoded video pad into
  `nvstreammux`.
- Primary detector: TrafficCamNet from the DeepStream samples, class `0` is car.
- Tracker: NvDCF with stable IDs, so one vehicle is counted once even though
  it's detected in many frames.
- Secondary classifier: ResNet-18 CarColor runs on cropped vehicle boxes only
  (`process-mode=2`, `operate-on-gie-id=1`, `operate-on-class-ids=0`).
- A buffer probe on the secondary GIE's src pad reads `NvDsBatchMeta`, pulls
  out bbox + tracker ID + class + colour, and runs the line counter.
- The line is drawn with `NvDsDisplayMeta`, and `nvdsosd` draws boxes and
  tracker IDs into the RTSP output.
- `rtspclientsink` pushes the annotated H.264 stream to MediaMTX `/annotated`.

### Line-crossing dedup (`common/line_counter.py`)

- A line has an orientation (`vertical`/`horizontal`), position ratio and span.
- Each tracker ID stores which side of the line it is on.
- There is a dead-band around the line so centroid jitter doesn't flip sides.
- A track needs at least 3 frames and must be seen within 1.0 s of the last
  observation.
- A 1.2 s per-track debounce stops duplicate events during a crossing.
- Events are emitted once per crossing, with direction `in` or `out`.

### Async persistence (`common/event_writer.py`)

- The probe calls `writer.submit(event)` and returns right away.
- A daemon thread drains a bounded queue in batches of up to 32 rows using
  `psycopg2.extras.execute_values`.
- Failed batches retry three times; dropped events are counted and logged.
- On shutdown the queue is flushed and `pipeline_runs.ended_at` is set.

### Live UI

- A PostgreSQL trigger `notify_detection_insert()` calls
  `pg_notify('detections_channel', row_to_json(NEW))`.
- The Node API keeps one `LISTEN` connection, reconnects if it drops, and fans
  rows out to SSE clients.
- React adds the row immediately and debounces a stats refresh by 200 ms.
- A 5 s stats poll stays as a safety net in case SSE gets blocked.

### Annotated HLS

MediaMTX protects HLS with a cookie-check redirect and browsers block
third-party cookies, so the API exposes `/hls/*` as a same-origin reverse proxy
(rewriting the redirect's `Location` header). `hls.js` then works from the
dashboard without CORS or cookie problems.

## Database schema

`database/schema.sql` is applied by Docker Compose (init script) or by
`scripts/windows/setup.ps1`.

```
pipeline_runs
  run_id UUID PK · camera_id · pipeline · started_at · ended_at · notes

detections
  id BIGSERIAL PK · run_id UUID FK · vehicle_id BIGINT
  vehicle_type · color · color_confidence · detection_confidence
  direction CHECK ('in'|'out') · line_name · camera_id
  bbox_x/y/w/h · frame_width/height · detected_at TIMESTAMPTZ
```

- Indexes on `(run_id, id DESC)`, `detected_at`, `(run_id, vehicle_id)` and
  `(run_id, color)`.
- `v_run_summary` aggregates event counts, unique vehicles and in/out counts
  per run.
- Every inference process gets a new `run_id`, so the dashboard shows the
  current session instead of all-time totals.
- The colour breakdown uses the first classified colour for each `vehicle_id`
  so a vehicle is only counted once.

## API

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/health` | API + database status |
| `GET` | `/api/runs` | 20 most recent pipeline runs |
| `GET` | `/api/stats?runId=latest` | totals, colours, types, per-minute timeline |
| `GET` | `/api/detections?runId=latest&limit=50` | latest detection rows |
| `GET` | `/api/stream?runId=latest` | SSE stream (`hello`, `detection`, `heartbeat`) |
| `GET` | `/hls/*` | same-origin proxy to MediaMTX HLS |

```bash
curl http://localhost:4000/api/stats | jq
curl -N http://localhost:4000/api/stream
```

## Configuration

Copy `.env.example` to `.env` and adjust. The Windows setup script writes a
working `.env` automatically.

| Variable | Default | Used by |
|---|---|---|
| `DATABASE_URL` | `postgresql://postgres:postgres@localhost:5432/vehicle_analytics` | inference + API |
| `API_PORT` | `4000` | API |
| `HLS_ORIGIN` | `http://127.0.0.1:8888` | API proxy |
| `RTSP_URL` | `rtsp://127.0.0.1:8554/traffic` | inference |
| `ANNOTATED_RTSP_URL` | `rtsp://127.0.0.1:8554/annotated` | inference output |
| `CAMERA_ID` | `traffic-cam-1` | both runners |
| `LINE_NAME` | `main_line` | both runners |
| `LINE_ORIENTATION` | `vertical` | `vertical` or `horizontal` |
| `LINE_POS` | `0.5` | 0..1 fraction of width/height |
| `LINE_SPAN_START` / `LINE_SPAN_END` | `0.33` / `0.95` | line extent |
| `VEHICLE_CLASS_IDS` | `0` | DeepStream TrafficCamNet car class |
| `MUX_WIDTH` / `MUX_HEIGHT` | `1280` / `720` | DeepStream streammux |
| `PGIE_CONFIG` / `SGIE_CONFIG` | repo configs | DeepStream overrides |
| `TRACKER_CONFIG` | NvDCF perf yml in container | DeepStream tracker |
| `DISABLE_ANNOTATED_STREAM` | `0` | run DeepStream headless |
| `YOLO_CONF` / `YOLO_IOU` / `YOLO_DEVICE` | `0.30` / `0.5` / `0` | Windows runner |

The demo video is 1280x720 with traffic moving left-to-right, so the default
line is vertical at 50% width, spanning 33%-95% of the height.

## Troubleshooting

| Symptom | Fix |
|---|---|
| Dashboard says **API offline** | Start the API (`node backend/server.js` or `npm run demo:win`); check `runtime/logs/api.err.log` |
| API health `db:false` | PostgreSQL isn't running; start it with `start-demo.ps1`, or `docker compose up -d postgres` |
| HLS player says "stream offline" | The inference runner isn't running (it publishes `/annotated`); check `runtime/logs/runner.err.log` and `publisher.err.log` |
| No detections | Check FFmpeg is publishing to `/traffic` (`http://localhost:9997/v3/paths/list`); look for `COUNT` lines in the runner log |
| Port already in use | Stop the demo (`stop-demo.ps1`), then check `netstat -ano \| findstr :4000` |
| DeepStream error: model not found | The container needs `/opt/nvidia/deepstream/deepstream/samples/models/...`; verify with `ls` inside the image |
| DeepStream first run is slow | TensorRT engines are being built into `models/engines/`; only happens once |
| `rtspclientsink` missing | DeepStream image lacks the plugin; the app falls back to headless mode and logs a warning. Use the official image |
| WSL2 GPU issues | DeepStream on WSL2 isn't officially supported; use native Ubuntu |
| HLS 302/cookie errors | Play through the API proxy `/hls/...`, not directly on port 8888 |

## Notes and limitations

- DeepStream is Linux-only; the Windows runner is only a dev substitute. Its
  HSV colour classifier is a heuristic, while the DeepStream pipeline uses
  NVIDIA's Secondary_CarColor classifier.
- Single camera / single stream by default. To scale, raise `nvstreammux`
  `batch-size`, attach one source per pad, and prefix the camera ID in the event
  (tracker IDs are per-stream).
- Demo latency: RTSP around 0.2 s, HLS around 2-4 s.
- The demo clip is 24.6 s and loops through FFmpeg. Each pass creates new
  tracker IDs at the loop boundary, so the session vehicle count keeps growing
  while the inference process runs. That's expected for a live stream. History
  stays in PostgreSQL.

## Credits

See [`docs/CREDITS.md`](docs/CREDITS.md). The demo video is *Motorway A40 — on
bridge above the traffic* by Kathinka Engels, licensed CC BY 3.0.
