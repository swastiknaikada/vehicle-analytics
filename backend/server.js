/**
 * Vehicle Analytics API
 *
 * Read-only REST endpoints for the dashboard, an SSE stream fed by
 * PostgreSQL LISTEN/NOTIFY, and a reverse proxy for the MediaMTX HLS feed.
 */

import path from "node:path";
import fs from "node:fs";
import { fileURLToPath } from "node:url";
import express from "express";
import cors from "cors";
import dotenv from "dotenv";
import pg from "pg";
import { createProxyMiddleware } from "http-proxy-middleware";

const { Pool, Client } = pg;
const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");
dotenv.config({ path: path.join(ROOT, ".env") });

const PORT = Number(process.env.API_PORT || 4000);
const DATABASE_URL =
  process.env.DATABASE_URL ||
  "postgresql://postgres:postgres@127.0.0.1:5432/vehicle_analytics";

const pool = new Pool({ connectionString: DATABASE_URL, max: 10 });
pool.on("error", (err) => console.error("[pg] idle client error:", err.message));

const app = express();
app.disable("x-powered-by");
app.use(cors());
app.use(express.json());

async function resolveRunId(runId) {
  if (runId && runId !== "latest") return runId;
  const { rows } = await pool.query(
    "SELECT run_id FROM pipeline_runs ORDER BY started_at DESC LIMIT 1"
  );
  return rows[0]?.run_id ?? null;
}

const asyncHandler = (fn) => (req, res, next) => Promise.resolve(fn(req, res, next)).catch(next);

app.get("/api/health", asyncHandler(async (_req, res) => {
  let db = false;
  try {
    await pool.query("SELECT 1");
    db = true;
  } catch (err) {
    console.error("[health] db:", err.message);
  }
  res.status(db ? 200 : 503).json({
    status: db ? "ok" : "degraded",
    db,
    uptimeSeconds: Math.round(process.uptime()),
    timestamp: new Date().toISOString(),
  });
}));

app.get("/api/runs", asyncHandler(async (_req, res) => {
  const { rows } = await pool.query(`
    SELECT run_id, camera_id, pipeline, started_at, ended_at
    FROM pipeline_runs
    ORDER BY started_at DESC
    LIMIT 20
  `);
  res.json({ runs: rows });
}));

app.get("/api/stats", asyncHandler(async (req, res) => {
  const runId = await resolveRunId(req.query.runId);
  if (!runId) {
    return res.json({
      run: null,
      totals: { events: 0, uniqueVehicles: 0, inbound: 0, outbound: 0, lastMinute: 0, vehiclesPerMinute: 0 },
      colors: [], types: [], timeline: [], lastEventAt: null,
    });
  }

  const runQ = pool.query(
    `SELECT run_id, camera_id, pipeline, started_at, ended_at FROM pipeline_runs WHERE run_id = $1`,
    [runId]
  );
  const summaryQ = pool.query(
    `SELECT total_events, unique_vehicles, inbound_events, outbound_events,
            first_event_at, last_event_at
       FROM v_run_summary WHERE run_id = $1`,
    [runId]
  );
  // one classification per tracked vehicle (first row by id)
  const colorsQ = pool.query(
    `SELECT color, COUNT(*)::int AS count FROM (
       SELECT DISTINCT ON (vehicle_id) vehicle_id, color
       FROM detections WHERE run_id = $1
       ORDER BY vehicle_id, id
     ) t GROUP BY color ORDER BY count DESC, color ASC`,
    [runId]
  );
  const typesQ = pool.query(
    `SELECT vehicle_type AS type, COUNT(*)::int AS count FROM (
       SELECT DISTINCT ON (vehicle_id) vehicle_id, vehicle_type
       FROM detections WHERE run_id = $1
       ORDER BY vehicle_id, id
     ) t GROUP BY vehicle_type ORDER BY count DESC, type ASC`,
    [runId]
  );
  const timelineQ = pool.query(
    `SELECT date_trunc('minute', detected_at) AS minute, COUNT(*)::int AS count
       FROM detections
      WHERE run_id = $1 AND detected_at > now() - interval '30 minutes'
      GROUP BY 1 ORDER BY 1`,
    [runId]
  );
  const minuteQ = pool.query(
    `SELECT COUNT(*)::int AS count FROM detections
      WHERE run_id = $1 AND detected_at > now() - interval '1 minute'`,
    [runId]
  );

  const [run, summary, colors, types, timeline, minute] = await Promise.all([
    runQ, summaryQ, colorsQ, typesQ, timelineQ, minuteQ,
  ]);

  if (!run.rows.length) {
    return res.status(404).json({ error: "run not found" });
  }

  const s = summary.rows[0] || {};
  const startedAt = run.rows[0].started_at;
  const durationMinutes = Math.max(
    1 / 60,
    (Date.now() - new Date(startedAt).getTime()) / 60000
  );
  const events = Number(s.total_events ?? 0);

  res.json({
    run: {
      runId: run.rows[0].run_id,
      cameraId: run.rows[0].camera_id,
      pipeline: run.rows[0].pipeline,
      startedAt,
      endedAt: run.rows[0].ended_at,
    },
    totals: {
      events,
      uniqueVehicles: Number(s.unique_vehicles ?? 0),
      inbound: Number(s.inbound_events ?? 0),
      outbound: Number(s.outbound_events ?? 0),
      lastMinute: Number(minute.rows[0]?.count ?? 0),
      vehiclesPerMinute: Number((events / durationMinutes).toFixed(1)),
      durationMinutes: Number(durationMinutes.toFixed(1)),
    },
    colors: colors.rows,
    types: types.rows,
    timeline: timeline.rows,
    lastEventAt: s.last_event_at,
  });
}));

app.get("/api/detections", asyncHandler(async (req, res) => {
  const runId = await resolveRunId(req.query.runId);
  if (!runId) return res.json({ detections: [] });

  const limit = Math.min(500, Math.max(1, Number(req.query.limit) || 50));
  const { rows } = await pool.query(
    `SELECT id, run_id, vehicle_id, vehicle_type, color, color_confidence,
            detection_confidence, direction, line_name, camera_id,
            bbox_x, bbox_y, bbox_w, bbox_h, detected_at
       FROM detections
      WHERE run_id = $1
      ORDER BY id DESC
      LIMIT $2`,
    [runId, limit]
  );
  res.json({ detections: rows });
}));

// --- SSE ---------------------------------------------------------------------
const sseClients = new Set();

app.get("/api/stream", (req, res) => {
  res.writeHead(200, {
    "Content-Type": "text/event-stream",
    "Cache-Control": "no-cache, no-transform",
    Connection: "keep-alive",
    "X-Accel-Buffering": "no",
  });
  res.write("retry: 3000\n\n");
  res.write(`event: hello\ndata: ${JSON.stringify({ ts: Date.now() })}\n\n`);

  const client = { res, runId: req.query.runId || "latest" };
  sseClients.add(client);
  req.on("close", () => sseClients.delete(client));
});

setInterval(() => {
  for (const client of sseClients) {
    try {
      client.res.write(`event: heartbeat\ndata: ${JSON.stringify({ ts: Date.now() })}\n\n`);
    } catch {
      sseClients.delete(client);
    }
  }
}, 20000).unref();

// one LISTEN connection shared by all SSE clients, reconnects if PG restarts
let listenClient = null;
let listenRetry = 0;

async function listenLoop() {
  const client = new Client({ connectionString: DATABASE_URL });
  listenClient = client;

  client.on("error", (err) => {
    console.error("[listen] connection error:", err.message);
  });
  client.on("end", () => {
    console.warn("[listen] connection ended; reconnecting");
    scheduleListen();
  });

  try {
    await client.connect();
    await client.query("LISTEN detections_channel");
    listenRetry = 0;
    console.log("[listen] subscribed to detections_channel");

    client.on("notification", (msg) => {
      if (!msg.payload) return;
      let row;
      try {
        row = JSON.parse(msg.payload);
      } catch {
        return;
      }
      const payload = `event: detection\ndata: ${msg.payload}\n\n`;
      for (const c of sseClients) {
        if (c.runId === "latest" || c.runId === row.run_id) {
          try {
            c.res.write(payload);
          } catch {
            sseClients.delete(c);
          }
        }
      }
    });
  } catch (err) {
    console.error("[listen] connect failed:", err.message);
    try { await client.end(); } catch { /* ignore */ }
    scheduleListen();
  }
}

let listenTimer = null;
function scheduleListen() {
  if (listenTimer) return;
  listenRetry = Math.min(listenRetry + 1, 10);
  const delay = Math.min(1000 * 2 ** (listenRetry - 1), 15000);
  listenTimer = setTimeout(() => {
    listenTimer = null;
    listenLoop();
  }, delay);
}

listenLoop();

// --- HLS proxy ---------------------------------------------------------------
// MediaMTX redirects HLS requests with a cookie check, which browsers block
// cross-origin, so serve it from the same origin as the dashboard.
const HLS_ORIGIN = process.env.HLS_ORIGIN || "http://127.0.0.1:8888";
app.use(createProxyMiddleware({
  target: HLS_ORIGIN,
  pathFilter: "/hls",
  pathRewrite: { "^/hls": "" },
  changeOrigin: false,
  ws: false,
  on: {
    proxyRes(proxyRes) {
      const loc = proxyRes.headers.location;
      if (loc && loc.startsWith("/")) proxyRes.headers.location = "/hls" + loc;
    },
  },
}));

// --- React build -------------------------------------------------------------
const distDir = path.join(ROOT, "frontend", "dist");
if (fs.existsSync(distDir)) {
  app.use(express.static(distDir));
  app.get(/^(?!\/api).*/, (_req, res) => res.sendFile(path.join(distDir, "index.html")));
  console.log("[api] serving frontend from", distDir);
}

app.use((err, _req, res, _next) => {
  console.error("[api]", err);
  res.status(500).json({ error: "internal error", detail: err.message });
});

const server = app.listen(PORT, () => {
  console.log(`[api] listening on http://localhost:${PORT}`);
  console.log(`[api] database: ${DATABASE_URL.replace(/:\/\/([^@]+)@/, "://***@")}`);
});

async function shutdown(signal) {
  console.log(`[api] ${signal} received, shutting down`);
  server.close();
  if (listenClient) {
    try { await listenClient.end(); } catch { /* ignore */ }
  }
  await pool.end().catch(() => {});
  process.exit(0);
}
process.on("SIGINT", () => shutdown("SIGINT"));
process.on("SIGTERM", () => shutdown("SIGTERM"));
