import { useEffect, useState } from "react";
import Icon from "./Icon.jsx";
import LivePlayer from "./LivePlayer.jsx";
import MetricCard from "./MetricCard.jsx";
import ColorBreakdown from "./ColorBreakdown.jsx";
import ThroughputChart from "./ThroughputChart.jsx";
import DetectionsTable from "./DetectionsTable.jsx";
import { useAnalytics } from "./useAnalytics.js";
import { formatClock, formatTime } from "./format.js";

export default function App() {
  const { stats, detections, connected, error } = useAnalytics();
  const [clock, setClock] = useState(() => new Date());

  useEffect(() => {
    const id = setInterval(() => setClock(new Date()), 1000);
    return () => clearInterval(id);
  }, []);

  const totals = stats?.totals ?? {
    events: 0,
    uniqueVehicles: 0,
    inbound: 0,
    outbound: 0,
    lastMinute: 0,
    vehiclesPerMinute: 0,
    durationMinutes: 0,
  };
  const colors = stats?.colors ?? [];

  const statusClass = error ? "offline" : connected ? "online" : "connecting";
  const statusLabel = error ? "API offline" : connected ? "Live" : "Connecting";

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <div className="brand-mark">
            <Icon name="camera" size={24} />
          </div>
          <div>
            <h1>
              Traffic <span>Vision</span>
            </h1>
            <p>Live vehicle analytics</p>
          </div>
        </div>

        <div className="top-status">
          <span className={`status-pill ${statusClass}`}>
            <span className="status-dot" />
            {statusLabel}
          </span>
          <span className="clock">{formatClock(clock)}</span>
        </div>
      </header>

      {error && (
        <div className="alert">
          <strong>Backend unreachable.</strong> {error}. Start the API with{" "}
          <code>npm start</code> inside <code>backend/</code> and make sure
          PostgreSQL is running.
        </div>
      )}

      <main>
        <section className="hero-grid">
          <article className="card player-card">
            <div className="panel-head player-head">
              <div>
                <h2>Live annotated feed</h2>
                <p>Bounding boxes, tracker IDs and the configured count line</p>
              </div>
              <span className="panel-tag">
                {stats?.run?.cameraId || "traffic-cam-1"}
              </span>
            </div>

            <LivePlayer />

            <div className="player-meta">
              <span>
                <Icon name="car" size={15} />
                {totals.uniqueVehicles} unique vehicles
              </span>
              <span>
                <Icon name="line" size={15} />
                {totals.events} crossing events
              </span>
              <span>
                <Icon name="database" size={15} />
                {colors.length} colours detected
              </span>
              <span>
                <Icon name="camera" size={15} />
                1280×720 · H.264
              </span>
            </div>
          </article>

          <div className="metrics-grid">
            <MetricCard
              label="Vehicles this session"
              value={totals.uniqueVehicles}
              hint={
                stats?.run?.startedAt
                  ? `since ${formatTime(stats.run.startedAt)} · ${totals.events} crossings`
                  : "waiting for an inference run"
              }
              tone="cyan"
              icon="car"
            />
            <MetricCard
              label="Inbound"
              value={totals.inbound}
              hint="crossings in the “in” direction"
              tone="green"
              icon="inbound"
            />
            <MetricCard
              label="Outbound"
              value={totals.outbound}
              hint="crossings in the “out” direction"
              tone="violet"
              icon="outbound"
            />
            <MetricCard
              label="Throughput"
              value={totals.vehiclesPerMinute}
              suffix="/min"
              hint={`last 60 s: ${totals.lastMinute} events`}
              tone="amber"
              icon="rate"
            />
          </div>
        </section>

        <section className="mid-grid">
          <ThroughputChart timeline={stats?.timeline ?? []} />
          <ColorBreakdown colors={colors} />
        </section>

        <section className="card table-card">
          <div className="panel-head">
            <div>
              <h2>Recent detections</h2>
              <p>Latest line-crossing events</p>
            </div>
            <div className="table-stats">
              <span className="panel-tag">{totals.events} events</span>
            </div>
          </div>
          <DetectionsTable detections={detections} />
        </section>
      </main>

      <footer className="footer">
        <span><b>Traffic Vision</b> / Elansol Technologies</span>
        <span>Vehicle analytics pipeline</span>
      </footer>
    </div>
  );
}
