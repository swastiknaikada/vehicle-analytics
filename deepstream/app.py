#!/usr/bin/env python3
"""DeepStream vehicle analytics pipeline.

    RTSP /traffic
        -> nvstreammux
        -> nvinfer (TrafficCamNet)
        -> nvtracker (NvDCF)
        -> nvinfer (Secondary_CarColor)
        -> buffer probe: line crossing + async DB insert
        -> nvdsosd -> H.264 -> RTSP push /annotated

Configuration is read from environment variables (see deepstream/README.md).
"""

from __future__ import annotations

import logging
import os
import signal
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Tuple

import gi

gi.require_version("Gst", "1.0")
from gi.repository import Gst, GLib  # noqa: E402

try:
    import pyds  # noqa: E402
except ImportError as exc:  # pragma: no cover - only runs outside the container
    raise SystemExit(
        "pyds is not installed. Run this app inside the NVIDIA DeepStream "
        "container (see deepstream/README.md)."
    ) from exc

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)  # engine paths in the configs are relative to the repo root

from common.event_writer import EventWriter  # noqa: E402
from common.line_counter import LineCounter, TrackState  # noqa: E402

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("deepstream")

# Settings --------------------------------------------------------------------
RTSP_URL = os.getenv("RTSP_URL", "rtsp://127.0.0.1:8554/traffic")
ANNOTATED_URL = os.getenv("ANNOTATED_RTSP_URL", "rtsp://127.0.0.1:8554/annotated")
DATABASE_URL = os.getenv("DATABASE_URL", "")
CAMERA_ID = os.getenv("CAMERA_ID", "traffic-cam-1")

LINE_NAME = os.getenv("LINE_NAME", "main_line")
LINE_ORIENTATION = os.getenv("LINE_ORIENTATION", "vertical")
LINE_POS = float(os.getenv("LINE_POS", "0.5"))
LINE_SPAN = (
    float(os.getenv("LINE_SPAN_START", "0.33")),
    float(os.getenv("LINE_SPAN_END", "0.95")),
)

MUX_WIDTH = int(os.getenv("MUX_WIDTH", "1280"))
MUX_HEIGHT = int(os.getenv("MUX_HEIGHT", "720"))
VEHICLE_CLASS_IDS = {
    int(x) for x in os.getenv("VEHICLE_CLASS_IDS", "0").split(",") if x.strip() != ""
}

DEEPSTREAM_DIR = os.getenv("DEEPSTREAM_DIR", "/opt/nvidia/deepstream/deepstream")
PGIE_CONFIG = os.getenv(
    "PGIE_CONFIG", str(ROOT / "deepstream" / "configs" / "pgie_trafficcamnet.txt")
)
SGIE_CONFIG = os.getenv(
    "SGIE_CONFIG", str(ROOT / "deepstream" / "configs" / "sgie_carcolor.txt")
)
TRACKER_CONFIG = os.getenv(
    "TRACKER_CONFIG",
    f"{DEEPSTREAM_DIR}/samples/configs/deepstream-app/config_tracker_NvDCF_perf.yml",
)
TRACKER_LIB = os.getenv(
    "TRACKER_LIB", f"{DEEPSTREAM_DIR}/lib/libnvds_nvmultiobjecttracker.so"
)
ENABLE_ANNOTATED = os.getenv("DISABLE_ANNOTATED_STREAM", "0") != "1"

RUN_ID = str(uuid.uuid4())


def make(factory: str, name: str):
    element = Gst.ElementFactory.make(factory, name)
    if element is None:
        raise RuntimeError(f"could not create GStreamer element {factory!r}")
    return element


def link_chain(*elements) -> None:
    for upstream, downstream in zip(elements, elements[1:]):
        if not upstream.link(downstream):
            raise RuntimeError(
                f"could not link {upstream.get_name()} -> {downstream.get_name()}"
            )


def resolve_engine_paths(config_path: str) -> str:
    """Turn relative model-engine-file paths into absolute paths under models/engines.

    nvinfer resolves paths relative to its config file, which breaks when the
    repo is mounted at /app in the container. Writing a copy with absolute paths
    keeps both container and native runs the same.
    """
    src = Path(config_path)
    if not src.exists():
        return config_path
    changed = False
    lines = []
    for line in src.read_text().splitlines():
        stripped = line.strip()
        if stripped.startswith("model-engine-file=") and not stripped.startswith("#"):
            key, value = line.split("=", 1)
            value = value.strip()
            if value and not os.path.isabs(value):
                absolute = (ROOT / value).resolve()
                absolute.parent.mkdir(parents=True, exist_ok=True)
                line = f"{key}={absolute.as_posix()}"
                changed = True
        lines.append(line)
    if not changed:
        return str(src.resolve())
    dest = ROOT / "models" / "engines" / f"runtime_{src.name}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(dest)


def on_pad_added(_decodebin, pad, mux) -> None:
    caps = pad.get_current_caps()
    if not caps:
        return
    structure = caps.get_structure(0)
    if not structure.get_name().startswith("video"):
        return
    sinkpad = mux.get_request_pad("sink_0")
    if sinkpad is None:
        return
    ret = pad.link(sinkpad)
    if ret != Gst.PadLinkReturn.OK:
        log.error("failed to link decodebin pad: %s", ret)


def get_color(obj_meta) -> Tuple[str, float]:
    """Best label from the secondary classifier (highest probability wins)."""
    best_label, best_prob = "unknown", 0.0
    l_class = obj_meta.classifier_meta_list
    while l_class is not None:
        classifier = pyds.NvDsClassifierMeta.cast(l_class.data)
        l_label = classifier.label_info_list
        while l_label is not None:
            label = pyds.NvDsLabelInfo.cast(l_label.data)
            prob = float(label.result_prob)
            if prob > best_prob:
                best_prob = prob
                best_label = str(label.result_label).strip().lower() or "unknown"
            l_label = l_label.next
        l_class = l_class.next
    return best_label, best_prob


def add_line_display_meta(batch_meta, frame_meta, width: int, height: int) -> None:
    """Draw the counting line into the OSD output."""
    try:
        display_meta = pyds.nvds_acquire_display_meta_from_pool(batch_meta)
        display_meta.num_lines = 1
        line = display_meta.line_params[0]
        if LINE_ORIENTATION == "horizontal":
            y = int(LINE_POS * height)
            line.x1, line.y1 = int(LINE_SPAN[0] * width), y
            line.x2, line.y2 = int(LINE_SPAN[1] * width), y
        else:
            x = int(LINE_POS * width)
            line.x1, line.y1 = x, int(LINE_SPAN[0] * height)
            line.x2, line.y2 = x, int(LINE_SPAN[1] * height)
        line.line_width = 3
        line.line_color.set(0.0, 0.85, 1.0, 0.9)
        pyds.nvds_add_display_meta_to_frame(frame_meta, display_meta)
    except Exception as exc:
        # Drawing is cosmetic, don't let it kill the pipeline.
        log.debug("could not add line display meta: %s", exc)


class DetectorProbe:
    """Buffer probe: line crossing, async DB insert, OSD line."""

    def __init__(self, writer: EventWriter) -> None:
        self.writer = writer
        self.counter = LineCounter(
            LINE_ORIENTATION, LINE_POS, LINE_SPAN, deadband_px=max(3.0, MUX_WIDTH * 0.008)
        )
        self.counts: Dict[str, int] = {"total": 0, "in": 0, "out": 0}
        self.frames = 0
        self.last_log = time.monotonic()

    def probe(self, _pad, info, _data):
        buffer = info.get_buffer()
        if buffer is None:
            return Gst.PadProbeReturn.OK

        batch_meta = pyds.gst_buffer_get_nvds_batch_meta(hash(buffer))
        if batch_meta is None:
            return Gst.PadProbeReturn.OK

        l_frame = batch_meta.frame_meta_list
        while l_frame is not None:
            try:
                frame_meta = pyds.NvDsFrameMeta.cast(l_frame.data)
            except StopIteration:
                break

            self.frames += 1
            width = int(getattr(frame_meta, "source_frame_width", 0) or MUX_WIDTH)
            height = int(getattr(frame_meta, "source_frame_height", 0) or MUX_HEIGHT)
            if ENABLE_ANNOTATED:
                add_line_display_meta(batch_meta, frame_meta, width, height)

            if frame_meta.ntp_timestamp:
                now = frame_meta.ntp_timestamp / 1_000_000_000.0
                event_ts: float | datetime = now
            else:
                now = time.monotonic()
                event_ts = time.time()

            l_obj = frame_meta.obj_meta_list
            while l_obj is not None:
                try:
                    obj = pyds.NvDsObjectMeta.cast(l_obj.data)
                except StopIteration:
                    break

                if obj.class_id in VEHICLE_CLASS_IDS and obj.object_id > 0:
                    rect = obj.rect_params
                    cx = rect.left + rect.width / 2.0
                    cy = rect.top + rect.height / 2.0
                    track_id = int(obj.object_id)

                    state = self.counter.tracks.get(track_id)
                    if state is None:
                        # create state early so colour votes survive until the crossing
                        state = TrackState(side=-1, last_x=cx, last_y=cy, last_seen=now)
                        self.counter.tracks[track_id] = state

                    color, color_conf = get_color(obj)
                    if color != "unknown":
                        state.colors[color] += 1

                    direction = self.counter.update(track_id, cx, cy, now, width, height)
                    if direction:
                        self.counts["total"] += 1
                        self.counts[direction] += 1
                        class_name = {0: "car", 1: "bicycle", 2: "person", 3: "roadsign"}.get(
                            obj.class_id, "vehicle"
                        )
                        self.writer.submit(
                            {
                                "vehicle_id": track_id,
                                "vehicle_type": class_name,
                                "color": state.color(),
                                "color_confidence": color_conf,
                                "detection_confidence": float(obj.confidence),
                                "direction": direction,
                                "line_name": LINE_NAME,
                                "camera_id": CAMERA_ID,
                                "bbox_x": float(rect.left),
                                "bbox_y": float(rect.top),
                                "bbox_w": float(rect.width),
                                "bbox_h": float(rect.height),
                                "frame_width": width,
                                "frame_height": height,
                                "detected_at": event_ts,
                            }
                        )
                        log.info(
                            "COUNT id=%-4d %-7s %-6s %-3s conf=%.2f",
                            track_id,
                            class_name,
                            color,
                            direction,
                            float(obj.confidence),
                        )

                l_obj = l_obj.next

            self.counter.expire(now)
            l_frame = l_frame.next

        if time.monotonic() - self.last_log >= 5:
            log.info(
                "frames=%d counts=%s tracks=%d db=%s",
                self.frames,
                self.counts,
                len(self.counter.tracks),
                self.writer.stats,
            )
            self.last_log = time.monotonic()

        return Gst.PadProbeReturn.OK


def build_pipeline(annotated_enabled: bool):
    pgie_config = resolve_engine_paths(PGIE_CONFIG)
    sgie_config = resolve_engine_paths(SGIE_CONFIG)
    log.info("pgie config: %s", pgie_config)
    log.info("sgie config: %s", sgie_config)

    pipeline = Gst.Pipeline.new("vehicle-analytics")

    source = make("uridecodebin", "source")
    source.set_property("uri", RTSP_URL)

    mux = make("nvstreammux", "mux")
    mux.set_property("batch-size", 1)
    mux.set_property("width", MUX_WIDTH)
    mux.set_property("height", MUX_HEIGHT)
    mux.set_property("live-source", 1)
    mux.set_property("batched-push-timeout", 40_000)
    mux.set_property("enable-padding", 1)

    pgie = make("nvinfer", "pgie")
    pgie.set_property("config-file-path", pgie_config)

    tracker = make("nvtracker", "tracker")
    tracker.set_property("ll-lib-file", TRACKER_LIB)
    tracker.set_property("ll-config-file", TRACKER_CONFIG)
    tracker.set_property("tracker-width", 640)
    tracker.set_property("tracker-height", 384)
    tracker.set_property("gpu-id", 0)
    tracker.set_property("display-tracking-id", 1)

    sgie = make("nvinfer", "sgie")
    sgie.set_property("config-file-path", sgie_config)

    for element in (source, mux, pgie, tracker, sgie):
        pipeline.add(element)

    link_chain(mux, pgie, tracker, sgie)
    source.connect("pad-added", on_pad_added, mux)

    rtsp_sink = None
    if annotated_enabled:
        rtsp_sink = Gst.ElementFactory.make("rtspclientsink", "annotated_sink")
        if rtsp_sink is None:
            log.warning("rtspclientsink is unavailable; annotated stream disabled")
            annotated_enabled = False

    probe_target = sgie
    if annotated_enabled:
        tee = make("tee", "tee")
        queue_osd = make("queue", "queue_osd")
        osd = make("nvdsosd", "osd")
        conv = make("nvvideoconvert", "convert")
        encoder = make("nvv4l2h264enc", "encoder")
        parser = make("h264parse", "parser")
        pay = make("rtph264pay", "pay")
        queue_meta = make("queue", "queue_meta")
        fakesink = make("fakesink", "meta_sink")

        osd.set_property("process-mode", 0)
        encoder.set_property("bitrate", 4_000_000)
        pay.set_property("config-interval", 1)
        rtsp_sink.set_property("location", ANNOTATED_URL)
        fakesink.set_property("sync", False)
        fakesink.set_property("async", False)

        for element in (tee, queue_osd, osd, conv, encoder, parser, pay, rtsp_sink,
                        queue_meta, fakesink):
            pipeline.add(element)

        sgie.link(tee)
        link_chain(tee, queue_osd, osd, conv, encoder, parser, pay, rtsp_sink)
        # keep a fakesink branch so the pipeline doesn't stall when no one reads /annotated
        tee.link(queue_meta)
        queue_meta.link(fakesink)
        probe_target = sgie
    else:
        fakesink = make("fakesink", "sink")
        fakesink.set_property("sync", False)
        fakesink.set_property("async", False)
        pipeline.add(fakesink)
        sgie.link(fakesink)

    return pipeline, probe_target, probe_target.get_static_pad("src"), annotated_enabled


def main() -> int:
    if not DATABASE_URL:
        log.error("DATABASE_URL is not set")
        return 2

    log.info("run id: %s", RUN_ID)
    log.info("source: %s", RTSP_URL)
    log.info("line: %s %s=%.2f span=%s", LINE_NAME, LINE_ORIENTATION, LINE_POS, LINE_SPAN)

    writer = EventWriter(DATABASE_URL, RUN_ID, camera_id=CAMERA_ID, pipeline="deepstream").start()
    probe = DetectorProbe(writer)

    pipeline, _, srcpad, annotated_enabled = build_pipeline(ENABLE_ANNOTATED)
    srcpad.add_probe(Gst.PadProbeType.BUFFER, probe.probe, None)

    loop = GLib.MainLoop()
    bus = pipeline.get_bus()
    bus.add_signal_watch()

    def on_message(_bus, message):
        t = message.type
        if t == Gst.MessageType.EOS:
            log.info("end of stream")
            loop.quit()
        elif t == Gst.MessageType.ERROR:
            err, debug = message.parse_error()
            log.error("GStreamer error: %s (%s)", err.message, debug)
            loop.quit()

    bus.connect("message", on_message)

    def on_signal(_signum, _frame):
        log.info("signal received, stopping")
        loop.quit()
        return True

    GLib.unix_signal_add(GLib.PRIORITY_HIGH, signal.SIGINT, on_signal, None)
    GLib.unix_signal_add(GLib.PRIORITY_HIGH, signal.SIGTERM, on_signal, None)

    pipeline.set_state(Gst.State.PLAYING)
    log.info("pipeline playing (annotated stream: %s)", "on" if annotated_enabled else "off")
    try:
        loop.run()
    finally:
        pipeline.set_state(Gst.State.NULL)
        writer.close()
        log.info("stopped: %s", probe.counts)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
