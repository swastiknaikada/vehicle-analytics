-- ============================================================================
-- Real-Time Vehicle Analytics Pipeline - PostgreSQL schema
-- ----------------------------------------------------------------------------
-- One row in "pipeline_runs" per inference-process start. Every detection is
-- tied to a run so the dashboard can show "this session" statistics without
-- mixing numbers from previous demo runs.
-- ============================================================================

CREATE TABLE IF NOT EXISTS pipeline_runs (
    run_id      UUID PRIMARY KEY,
    camera_id   TEXT        NOT NULL DEFAULT 'traffic-cam-1',
    pipeline    TEXT        NOT NULL DEFAULT 'deepstream',
    started_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    ended_at    TIMESTAMPTZ,
    notes       TEXT
);

CREATE TABLE IF NOT EXISTS detections (
    id                  BIGSERIAL PRIMARY KEY,
    run_id              UUID        NOT NULL REFERENCES pipeline_runs(run_id) ON DELETE CASCADE,
    vehicle_id          BIGINT      NOT NULL,              -- tracker / object ID
    vehicle_type        TEXT        NOT NULL DEFAULT 'car',
    color               TEXT        NOT NULL DEFAULT 'unknown',
    color_confidence    REAL,
    detection_confidence REAL,
    direction           TEXT        NOT NULL CHECK (direction IN ('in', 'out')),
    line_name           TEXT        NOT NULL DEFAULT 'main_line',
    camera_id           TEXT        NOT NULL DEFAULT 'traffic-cam-1',
    bbox_x              REAL,
    bbox_y              REAL,
    bbox_w              REAL,
    bbox_h              REAL,
    frame_width         INTEGER,
    frame_height        INTEGER,
    detected_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_detections_run_id
    ON detections (run_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_detections_detected_at
    ON detections (detected_at DESC);
CREATE INDEX IF NOT EXISTS idx_detections_vehicle_id
    ON detections (run_id, vehicle_id);
CREATE INDEX IF NOT EXISTS idx_detections_color
    ON detections (run_id, color);

-- ----------------------------------------------------------------------------
-- Real-time push: every inserted detection is broadcast on a PostgreSQL
-- notification channel. The Node API LISTENs on this channel and relays the
-- payload to the React dashboard over Server-Sent Events (SSE).
-- ----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION notify_detection_insert() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    PERFORM pg_notify('detections_channel', row_to_json(NEW)::text);
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS detections_notify ON detections;
CREATE TRIGGER detections_notify
    AFTER INSERT ON detections
    FOR EACH ROW
    EXECUTE FUNCTION notify_detection_insert();

-- ----------------------------------------------------------------------------
-- Convenience view used by the API / manual inspection.
-- ----------------------------------------------------------------------------
DROP VIEW IF EXISTS v_run_summary;
CREATE VIEW v_run_summary AS
SELECT
    r.run_id,
    r.camera_id,
    r.pipeline,
    r.started_at,
    r.ended_at,
    COUNT(d.id)::int                                 AS total_events,
    COUNT(DISTINCT d.vehicle_id)::int                AS unique_vehicles,
    COUNT(*) FILTER (WHERE d.direction = 'in')::int  AS inbound_events,
    COUNT(*) FILTER (WHERE d.direction = 'out')::int AS outbound_events,
    MIN(d.detected_at)                               AS first_event_at,
    MAX(d.detected_at)                               AS last_event_at
FROM pipeline_runs r
LEFT JOIN detections d ON d.run_id = r.run_id
GROUP BY r.run_id, r.camera_id, r.pipeline, r.started_at, r.ended_at;
