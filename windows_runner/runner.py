"""Windows dev runner for the vehicle analytics pipeline.

DeepStream only runs on Linux, so this does the same job on Windows with
YOLOv8 + ByteTrack. It reads the same RTSP stream, uses the same line counter
and writes the same rows to PostgreSQL, so the API and dashboard work with
either engine.

    RTSP /traffic
        -> OpenCV frame grab
        -> YOLOv8 + ByteTrack
        -> HSV colour check on each vehicle crop
        -> line crossing counter
        -> async PostgreSQL writer
        -> annotated frames -> FFmpeg -> RTSP /annotated
"""

from __future__ import annotations

import argparse
import logging
import os
import signal
import subprocess
import sys
import threading
import time
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

# force TCP for RTSP, UDP drops packets on wifi
os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")

import cv2
import numpy as np
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
load_dotenv(ROOT / ".env")

from common.event_writer import EventWriter  # noqa: E402
from common.line_counter import LineCounter, TrackState  # noqa: E402
from windows_runner.color import classify_color  # noqa: E402

log = logging.getLogger("runner")

VEHICLE_CLASSES = [2, 3, 5, 7]  # coco: car, motorcycle, bus, truck
CLASS_NAMES = {2: "car", 3: "motorcycle", 5: "bus", 7: "truck"}


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="YOLOv8 vehicle analytics runner")
    p.add_argument("--source", default=os.getenv("RTSP_URL", "rtsp://127.0.0.1:8554/traffic"))
    p.add_argument("--publish-url", default=os.getenv("ANNOTATED_RTSP_URL", "rtsp://127.0.0.1:8554/annotated"))
    p.add_argument("--database-url", default=os.getenv("DATABASE_URL", ""))
    p.add_argument("--model", default=str(ROOT / "models" / "yolov8n.pt"))
    p.add_argument("--device", default=os.getenv("YOLO_DEVICE", "0"), help="0 = first CUDA GPU, cpu = CPU")
    p.add_argument("--conf", type=float, default=float(os.getenv("YOLO_CONF", "0.30")))
    p.add_argument("--iou", type=float, default=float(os.getenv("YOLO_IOU", "0.5")))
    p.add_argument("--camera-id", default=os.getenv("CAMERA_ID", "traffic-cam-1"))
    p.add_argument("--line-name", default=os.getenv("LINE_NAME", "main_line"))
    p.add_argument("--line-orientation", choices=["horizontal", "vertical"],
                   default=os.getenv("LINE_ORIENTATION", "vertical"))
    p.add_argument("--line-pos", type=float, default=float(os.getenv("LINE_POS", "0.5")),
                   help="line position as a fraction of frame height (or width for vertical)")
    p.add_argument("--line-span", type=float, nargs=2,
                   default=[float(os.getenv("LINE_SPAN_START", "0.33")),
                            float(os.getenv("LINE_SPAN_END", "0.95"))],
                   metavar=("START", "END"), help="line extent as fractions of the frame")
    p.add_argument("--max-frames", type=int, default=0, help="stop after N frames (testing)")
    p.add_argument("--no-db", action="store_true", help="do not write to PostgreSQL")
    p.add_argument("--no-publish", action="store_true", help="do not push the annotated RTSP stream")
    p.add_argument("--no-overlay", action="store_true", help="skip drawing")
    p.add_argument("--save-video", default="", help="write annotated output to this file instead of RTSP")
    p.add_argument("--show", action="store_true", help="show a local OpenCV window")
    return p.parse_args()


class AnnotatedPublisher:
    """Pipes BGR frames into FFmpeg and publishes them to MediaMTX."""

    def __init__(self, url: str, width: int, height: int, fps: float, save_path: str = "") -> None:
        ffmpeg = os.getenv("FFMPEG_BIN") or self._find_ffmpeg()
        if not ffmpeg:
            raise RuntimeError("ffmpeg not found; run scripts/windows/setup.ps1 or set FFMPEG_BIN")
        self.ffmpeg = ffmpeg
        self.url = url
        self.width, self.height = width, height
        self.fps = fps if fps and fps > 1 else 12.5
        self.proc: Optional[subprocess.Popen] = None
        self.disabled = False
        self._lock = threading.Lock()

        # Timestamp frames on arrival instead of assuming a fixed 30 fps: the
        # runner is slower than the source on CPU-heavy laptops, and fixed-rate
        # timestamps make the HLS stream run slower than real time (browser
        # buffer drains, video keeps stalling).
        input_args = [
            "-f", "rawvideo", "-pix_fmt", "bgr24",
            "-s", f"{width}x{height}",
        ]
        if save_path:
            Path(save_path).parent.mkdir(parents=True, exist_ok=True)
            input_args += ["-r", str(self.fps), "-i", "pipe:0"]
            out_args = ["-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", save_path]
        else:
            input_args += ["-use_wallclock_as_timestamps", "1", "-i", "pipe:0"]
            out_args = [
                "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
                "-pix_fmt", "yuv420p", "-fps_mode", "passthrough",
                # one keyframe per wall-clock second so HLS gets 1s segments
                "-force_key_frames", "expr:gte(t,n_forced*1)",
                "-f", "rtsp", "-rtsp_transport", "tcp", url,
            ]

        cmd = [ffmpeg, "-hide_banner", "-loglevel", "warning", *input_args, "-an", *out_args]
        try:
            self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL, bufsize=10 ** 7)
            log.info("annotated output -> %s", save_path or url)
            time.sleep(0.4)
            if self.proc.poll() is not None:
                raise RuntimeError(f"FFmpeg exited immediately (code {self.proc.returncode})")
        except Exception as exc:
            self.disabled = True
            log.warning("annotated stream disabled: %s", exc)

    @staticmethod
    def _find_ffmpeg() -> str:
        local = ROOT / "runtime" / "bin" / "ffmpeg"
        if local.exists():
            hits = sorted(local.glob("**/ffmpeg.exe")) + sorted(local.glob("**/ffmpeg"))
            if hits:
                return str(hits[0])
        from shutil import which
        return which("ffmpeg") or ""

    def write(self, frame: np.ndarray) -> None:
        if self.disabled or self.proc is None or self.proc.stdin is None:
            return
        if self.proc.poll() is not None:
            self.disabled = True
            log.warning("FFmpeg publisher exited; annotated stream stopped")
            return
        try:
            with self._lock:
                self.proc.stdin.write(frame.tobytes())
        except (BrokenPipeError, OSError):
            self.disabled = True
            log.warning("FFmpeg pipe closed; annotated stream stopped")

    def close(self) -> None:
        if self.proc is None:
            return
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
            self.proc.wait(timeout=6)
        except Exception:
            try:
                self.proc.terminate()
            except Exception:
                pass


FONT = cv2.FONT_HERSHEY_SIMPLEX

INK = (17, 18, 14)
WHITE = (246, 246, 242)
YELLOW = (0, 196, 240)
RED = (46, 70, 227)


def draw_dashed_line(frame: np.ndarray, p1, p2, color, thickness=2, dash=16, gap=10) -> None:
    x1, y1 = p1
    x2, y2 = p2
    length = max(abs(x2 - x1), abs(y2 - y1))
    if length == 0:
        return
    ux, uy = (x2 - x1) / length, (y2 - y1) / length
    pos = 0.0
    while pos < length:
        end = min(pos + dash, length)
        cv2.line(frame,
                 (int(x1 + ux * pos), int(y1 + uy * pos)),
                 (int(x1 + ux * end), int(y1 + uy * end)),
                 color, thickness, cv2.LINE_AA)
        pos += dash + gap


def draw_overlay(frame: np.ndarray, args: argparse.Namespace, counter: LineCounter,
                 boxes: list, counts: Counter, fps: float, run_id: str) -> np.ndarray:
    """Draw the count line, tracker boxes and a small status strip."""
    h, w = frame.shape[:2]

    # count line
    if args.line_orientation == "horizontal":
        y = int(args.line_pos * h)
        p1 = (int(args.line_span[0] * w), y)
        p2 = (int(args.line_span[1] * w), y)
        label_at = (p1[0] + 6, y - 10)
    else:
        x = int(args.line_pos * w)
        p1 = (x, int(args.line_span[0] * h))
        p2 = (x, int(args.line_span[1] * h))
        label_at = (x + 8, p1[1] + 16)

    draw_dashed_line(frame, p1, p2, YELLOW, thickness=2, dash=18, gap=12)

    if args.line_orientation == "horizontal":
        for px in (p1[0], p2[0]):
            cv2.line(frame, (px, p1[1] - 7), (px, p1[1] + 7), YELLOW, 2, cv2.LINE_AA)
    else:
        for py in (p1[1], p2[1]):
            cv2.line(frame, (p1[0] - 7, py), (p1[0] + 7, py), YELLOW, 2, cv2.LINE_AA)

    text = "COUNT LINE"
    (tw, th), _ = cv2.getTextSize(text, FONT, 0.42, 1)
    lx = min(max(4, label_at[0]), w - tw - 10)
    ly = min(max(th + 6, label_at[1]), h - 8)
    cv2.rectangle(frame, (lx - 4, ly - th - 5), (lx + tw + 4, ly + 4), INK, -1)
    cv2.putText(frame, text, (lx, ly), FONT, 0.42, YELLOW, 1, cv2.LINE_AA)

    for tid, x1, y1, x2, y2, label, color, conf in boxes:
        cv2.rectangle(frame, (int(x1), int(y1)), (int(x2), int(y2)), YELLOW, 2, cv2.LINE_AA)
        text = f"#{tid} {color}"
        (tw, th), _ = cv2.getTextSize(text, FONT, 0.38, 1)
        tx, ty = int(x1), max(0, int(y1) - th - 7)
        cv2.rectangle(frame, (tx, ty), (tx + tw + 7, ty + th + 6), INK, -1)
        cv2.putText(frame, text, (tx + 3, ty + th + 1), FONT, 0.38, WHITE, 1, cv2.LINE_AA)

    block_w, block_h = min(w, 560), 58
    panel = frame.copy()
    cv2.rectangle(panel, (0, 0), (block_w, block_h), INK, -1)
    cv2.addWeighted(panel, 0.84, frame, 0.16, 0, frame)
    cv2.rectangle(frame, (13, 13), (22, 22), RED, -1)
    cv2.putText(frame, "LIVE", (29, 22), FONT, 0.44, WHITE, 1, cv2.LINE_AA)
    cv2.putText(frame, f"{fps:.1f} FPS", (block_w - 84, 22), FONT, 0.38, YELLOW, 1, cv2.LINE_AA)
    cv2.putText(frame,
                f"CROSSINGS {counts['total']}    IN {counts['in']}    OUT {counts['out']}    ACTIVE {len(boxes)}",
                (13, 46), FONT, 0.42, WHITE, 1, cv2.LINE_AA)
    cv2.line(frame, (0, block_h), (block_w, block_h), YELLOW, 1, cv2.LINE_AA)
    return frame


def main() -> int:
    args = parse_args()
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
                        datefmt="%H:%M:%S")

    run_id = str(uuid.uuid4())
    log.info("run id: %s", run_id)
    log.info("source: %s", args.source)

    if not Path(args.model).exists():
        log.error("model not found: %s (run scripts/windows/setup.ps1)", args.model)
        return 2

    writer: Optional[EventWriter] = None
    if not args.no_db:
        if not args.database_url:
            log.error("DATABASE_URL is not set (copy .env.example to .env)")
            return 2
        try:
            writer = EventWriter(args.database_url, run_id, camera_id=args.camera_id,
                                 pipeline="yolov8-fallback").start()
        except Exception as exc:
            log.error("cannot start database writer: %s", exc)
            return 2

    from ultralytics import YOLO
    model = YOLO(args.model)
    log.info("model loaded: %s (device=%s)", Path(args.model).name, args.device)

    cap = cv2.VideoCapture(args.source, cv2.CAP_FFMPEG)
    if not cap.isOpened():
        log.error("cannot open video source: %s", args.source)
        if writer:
            writer.close()
        return 2
    try:
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    except Exception:
        pass

    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)) or 768
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)) or 432
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 12.5)
    log.info("stream: %dx%d @ %.2f fps", width, height, fps)

    counter = LineCounter(args.line_orientation, args.line_pos, tuple(args.line_span),
                          deadband_px=max(3.0, height * 0.012))
    counts = Counter(total=0, **{"in": 0, "out": 0})

    publisher: Optional[AnnotatedPublisher] = None
    if not args.no_publish or args.save_video:
        publisher = AnnotatedPublisher(args.publish_url, width, height, fps, args.save_video)
    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, lambda *_: stop.set())

    frames = 0
    last_log = time.monotonic()
    last_ts = time.monotonic()
    measured_fps = fps
    try:
        while not stop.is_set():
            ok, frame = cap.read()
            if not ok:
                log.warning("frame grab failed; reconnecting in 2s")
                cap.release()
                time.sleep(2)
                cap = cv2.VideoCapture(args.source, cv2.CAP_FFMPEG)
                if not cap.isOpened():
                    log.warning("reconnect failed")
                    continue
                continue

            frames += 1
            now = time.monotonic()
            dt = now - last_ts
            last_ts = now
            if dt > 0:
                measured_fps = 0.9 * measured_fps + 0.1 * (1.0 / dt)

            results = model.track(
                frame, persist=True, classes=VEHICLE_CLASSES, conf=args.conf, iou=args.iou,
                tracker="bytetrack.yaml", verbose=False, device=args.device,
            )
            boxes_out = []
            r = results[0] if results else None
            if r is not None and r.boxes is not None and r.boxes.id is not None:
                xyxy = r.boxes.xyxy.cpu().numpy()
                ids = r.boxes.id.int().cpu().numpy()
                clss = r.boxes.cls.int().cpu().numpy()
                confs = r.boxes.conf.cpu().numpy()

                for (x1, y1, x2, y2), tid, cls, det_conf in zip(xyxy, ids, clss, confs):
                    tid = int(tid)
                    cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
                    state = counter.tracks.get(tid)
                    if state is None:
                        state = TrackState(side=-1, last_x=cx, last_y=cy, last_seen=now)
                        counter.tracks[tid] = state

                    color_name, color_conf = classify_color(frame, x1, y1, x2, y2)
                    if color_name != "unknown":
                        state.colors[color_name] += 1
                        if len(state.colors) > 8:
                            state.colors = Counter(dict(state.colors.most_common(6)))

                    direction = counter.update(tid, cx, cy, now, width, height)
                    if direction:
                        counts["total"] += 1
                        counts[direction] += 1
                        event = {
                            "vehicle_id": tid,
                            "vehicle_type": CLASS_NAMES.get(int(cls), "vehicle"),
                            "color": state.color(),
                            "color_confidence": color_conf,
                            "detection_confidence": float(det_conf),
                            "direction": direction,
                            "line_name": args.line_name,
                            "camera_id": args.camera_id,
                            "bbox_x": float(x1), "bbox_y": float(y1),
                            "bbox_w": float(x2 - x1), "bbox_h": float(y2 - y1),
                            "frame_width": width, "frame_height": height,
                            "detected_at": datetime.now(timezone.utc),
                        }
                        if writer:
                            writer.submit(event)
                        log.info("COUNT  id=%-4d %-10s %-6s %-3s  conf=%.2f",
                                 tid, event["vehicle_type"], event["color"], direction, det_conf)

                    boxes_out.append((tid, x1, y1, x2, y2,
                                      CLASS_NAMES.get(int(cls), "vehicle"),
                                      state.color(), float(det_conf)))

            counter.expire(now)

            if publisher is not None or args.show:
                if not args.no_overlay:
                    frame = draw_overlay(frame, args, counter, boxes_out, counts, measured_fps, run_id)
                if publisher is not None:
                    publisher.write(frame)
                if args.show:
                    cv2.imshow("Vehicle Analytics (Windows runner)", frame)
                    if cv2.waitKey(1) & 0xFF == 27:
                        stop.set()

            if now - last_log >= 5:
                log.info("frames=%d  %s  active_tracks=%d  queue=%s", frames,
                         dict(counts), len(counter.tracks),
                         writer.stats if writer else "-")
                last_log = now

            if args.max_frames and frames >= args.max_frames:
                break

    except KeyboardInterrupt:
        stop.set()
    finally:
        cap.release()
        if publisher:
            publisher.close()
        if args.show:
            cv2.destroyAllWindows()
        if writer:
            writer.close()

    log.info("finished: %d frames, %s", frames, dict(counts))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
