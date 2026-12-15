import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { formatMinute } from "./format.js";

function ThroughputTooltip({ active, payload, label }) {
  if (!active || !payload?.length) return null;
  return (
    <div className="chart-tooltip">
      <strong>{formatMinute(label)}</strong>
      <span>{payload[0].value} events</span>
    </div>
  );
}

export default function ThroughputChart({ timeline = [] }) {
  const data = timeline.map((point) => ({
    minute: point.minute,
    count: point.count,
  }));

  return (
    <article className="card panel">
      <header className="panel-head">
        <div>
          <h2>Crossings per minute</h2>
          <p>Line-crossing events · last 30 minutes</p>
        </div>
        <span className="panel-tag">real-time</span>
      </header>

      {data.length === 0 ? (
        <div className="empty-state chart-empty">
          <div className="empty-bars">
            <span /><span /><span /><span /><span />
          </div>
          <p>No crossings yet — the chart fills in as vehicles pass the line.</p>
        </div>
      ) : (
        <div className="chart-wrap">
          <ResponsiveContainer width="100%" height={224}>
            <AreaChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: -18 }}>
              <defs>
                <linearGradient id="throughputFill" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor="#39d0ff" stopOpacity={0.38} />
                  <stop offset="100%" stopColor="#39d0ff" stopOpacity={0.01} />
                </linearGradient>
              </defs>
              <CartesianGrid stroke="#1c2a3e" strokeDasharray="3 6" vertical={false} />
              <XAxis
                dataKey="minute"
                tickFormatter={formatMinute}
                tick={{ fill: "#7e8ea6", fontSize: 11 }}
                axisLine={{ stroke: "#1c2a3e" }}
                tickLine={false}
                minTickGap={42}
              />
              <YAxis
                allowDecimals={false}
                tick={{ fill: "#7e8ea6", fontSize: 11 }}
                axisLine={false}
                tickLine={false}
                width={44}
              />
              <Tooltip content={<ThroughputTooltip />} />
              <Area
                type="monotone"
                dataKey="count"
                stroke="#39d0ff"
                strokeWidth={2.4}
                fill="url(#throughputFill)"
                dot={{ r: 2.6, fill: "#39d0ff", strokeWidth: 0 }}
                activeDot={{ r: 5, fill: "#39d0ff", stroke: "#071018", strokeWidth: 3 }}
                isAnimationActive
                animationDuration={450}
              />
            </AreaChart>
          </ResponsiveContainer>
        </div>
      )}
    </article>
  );
}
