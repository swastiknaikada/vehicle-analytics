# DeepStream pipeline

`app.py` is the main implementation and requires **NVIDIA DeepStream 7.1** on
Linux (Ubuntu 22.04 recommended) with an NVIDIA GPU. It cannot run natively on
Windows; the Windows dev runner lives in `../windows_runner/`.

## Pipeline

```
uridecodebin(RTSP /traffic)
  └─ nvstreammux (1280×720, live-source=1)
      └─ nvinfer #1  TrafficCamNet (vehicles)
          └─ nvtracker NvDCF (stable object IDs)
              └─ nvinfer #2  Secondary_CarColor (colour on vehicle crops)
                  └─ tee
                      ├─ nvdsosd → nvvideoconvert → nvv4l2h264enc
                      │    → h264parse → rtph264pay → rtspclientsink
                      │    → MediaMTX /annotated
                      └─ fakesink (keeps the pipeline alive without a reader)
```

A buffer probe on the secondary GIE's src pad reads `NvDsBatchMeta`, applies the
line-crossing logic, and submits events to the async PostgreSQL writer.

## Prerequisites

- Ubuntu 22.04 (native recommended; WSL2 is *not* officially supported by
  NVIDIA for DeepStream, although headless dGPU setups often work).
- NVIDIA GPU and a driver supported by DeepStream 7.1.
- Docker 24+ with the NVIDIA Container Toolkit:

  ```bash
  sudo apt-get install -y nvidia-container-toolkit
  sudo nvidia-ctk runtime configure --runtime=docker
  sudo systemctl restart docker
  docker run --rm --gpus all nvidia/cuda:12.6.0-base-ubuntu22.04 nvidia-smi
  ```

- Free NVIDIA NGC account for `nvcr.io`:

  ```bash
  docker login nvcr.io
  # username: $oauthtoken
  # password: <your NGC API key>
  ```

- MediaMTX and PostgreSQL running. The fastest route is from the repository root:

  ```bash
  docker compose up -d mediamtx postgres api publisher
  # publisher requires runtime/assets/traffic.webm:
  ./scripts/download_assets.sh
  ```

## Build and run

From the repository root:

```bash
./scripts/run_deepstream.sh
```

The script:

1. builds `vehicle-analytics-deepstream:7.1` from `Dockerfile` (first run pulls
   the ≈20 GB DeepStream image and installs `psycopg2-binary` + `python-dotenv`);
2. runs it with `--gpus all --network host`;
3. mounts the repository at `/app` so configs/engines are writable;
4. passes `RTSP_URL`, `ANNOTATED_RTSP_URL`, `DATABASE_URL` and line settings.

Or through Compose:

```bash
docker compose --profile deepstream up -d
docker compose logs -f deepstream
```

### First run: TensorRT engines

`configs/pgie_trafficcamnet.txt` and `configs/sgie_carcolor.txt` reference
engines under `models/engines/`:

```
models/engines/resnet10.caffemodel_b1_fp16.engine
models/engines/resnet18.caffemodel_b16_fp16.engine
```

They are built on the first run (1–3 minutes) and reused afterwards. The
`.engine` files are ignored by git. If you change the model, precision or batch
size, delete the corresponding engine so it is rebuilt.

At startup `app.py` rewrites the relative `model-engine-file=` entries to
absolute paths under `models/engines/` (`runtime_*.txt`), so the pipeline works
regardless of the current working directory.

### Verify

```bash
# MediaMTX sees both paths
curl -s http://localhost:9997/v3/paths/list | jq '.items[] | {name, online, tracks}'

# Rows arrive
psql "postgresql://postgres:postgres@localhost:5432/vehicle_analytics" \
  -c "SELECT vehicle_id, color, direction, detected_at FROM detections ORDER BY id DESC LIMIT 5;"

# Dashboard
open http://localhost:4000
```

The pipeline log prints `COUNT id=... ... in/out` on every crossing and a
5-second heartbeat with frame count, totals and DB queue stats.

## Native installation (without Docker)

If you already have DeepStream 7.1 installed on Ubuntu:

```bash
# Python bindings (pyds) are in deepstream_python_apps; follow NVIDIA's guide.
python3 -m pip install psycopg2-binary python-dotenv

cd <repo>
export DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:5432/vehicle_analytics
export RTSP_URL=rtsp://127.0.0.1:8554/traffic
export ANNOTATED_RTSP_URL=rtsp://127.0.0.1:8554/annotated
python3 deepstream/app.py
```

The sample models must exist at
`/opt/nvidia/deepstream/deepstream/samples/models/` (they are shipped with the
DeepStream SDK package/container). `rtspclientsink` must be available
(`gst-inspect-1.0 rtspclientsink`); if it is not, the app logs a warning and
runs headless (analytics still work, annotated feed disabled).

## Configuration

All settings are environment variables; see the table in the root README.
Important ones:

| Variable | Meaning |
|---|---|
| `VEHICLE_CLASS_IDS` | TrafficCamNet class IDs to count. Default `0` = car |
| `MUX_WIDTH`, `MUX_HEIGHT` | `nvstreammux` output size; must match the source |
| `LINE_ORIENTATION`, `LINE_POS`, `LINE_SPAN_*` | boundary geometry |
| `PGIE_CONFIG`, `SGIE_CONFIG` | alternate nvinfer configs |
| `TRACKER_CONFIG`, `TRACKER_LIB` | NvDCF yml / shared library |
| `DISABLE_ANNOTATED_STREAM=1` | headless run (no OSD/encoder/RTSP output) |

## Troubleshooting

| Problem | Cause / fix |
|---|---|
| `pyds is not installed` | Run inside the DeepStream container or install `deepstream_python_apps` bindings |
| `model-file ... not found` | DeepStream samples are missing; use the official `deepstream:7.1-gc-triton-devel` image |
| `Could not create element rtspclientsink` | Install `gir1.2-gst-rtsp-server-1.0` / use the official image. App falls back to fakesink |
| Engine build fails | Check GPU compute capability, TensorRT version, and that the model paths in the configs exist |
| `connection to server ... refused` | PostgreSQL isn't reachable from the container; use `--network host` or the Compose service name |
| RTSP source never links | Ensure `/traffic` is online in MediaMTX (`v3/paths/list`); check `rtspsrc` logs with `GST_DEBUG=3` |
| Annotated stream missing | Check `rtspclientsink location` and MediaMTX logs; the stream only appears when the pipeline is publishing |
| DeepStream in WSL2 | Not officially supported; use native Ubuntu |

## Notes

- The tracker is NvDCF (`config_tracker_NvDCF_perf.yml` from the DeepStream
  samples), which is required so the same vehicle is not counted twice.
- The line counter is shared with the Windows runner
  (`../common/line_counter.py`), so both engines produce identical events.
- The animated OSD colours follow DeepStream defaults; the line is drawn cyan
  with `NvDsDisplayMeta`.
