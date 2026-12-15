import {
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
} from "recharts";
import { colorOf, titleCase } from "./format.js";

function DonutTooltip({ active, payload }) {
  if (!active || !payload?.length) return null;
  const item = payload[0].payload;
  return (
    <div className="chart-tooltip">
      <span className="swatch" style={{ background: colorOf(item.color) }} />
      <strong>{titleCase(item.color)}</strong>
      <span>{item.count} vehicles</span>
    </div>
  );
}

export default function ColorBreakdown({ colors = [] }) {
  const sorted = [...colors].sort((a, b) => b.count - a.count);
  const total = sorted.reduce((sum, item) => sum + item.count, 0);

  return (
    <article className="card panel">
      <header className="panel-head">
        <div>
          <h2>Colour breakdown</h2>
          <p>Classified on each vehicle crop</p>
        </div>
        <span className="panel-tag">secondary GIE</span>
      </header>

      {total === 0 ? (
        <div className="empty-state">
          <div className="empty-ring" />
          <p>Waiting for the first classified vehicle…</p>
        </div>
      ) : (
        <div className="color-layout">
          <div className="donut-wrap">
            <ResponsiveContainer width="100%" height={208}>
              <PieChart>
                <Pie
                  data={sorted}
                  dataKey="count"
                  nameKey="color"
                  innerRadius={62}
                  outerRadius={88}
                  paddingAngle={3}
                  stroke="none"
                  startAngle={90}
                  endAngle={-270}
                >
                  {sorted.map((item) => (
                    <Cell key={item.color} fill={colorOf(item.color)} />
                  ))}
                </Pie>
                <Tooltip content={<DonutTooltip />} />
              </PieChart>
            </ResponsiveContainer>
            <div className="donut-center">
              <strong>{total}</strong>
              <span>vehicles</span>
            </div>
          </div>

          <div className="legend">
            {sorted.slice(0, 7).map((item) => {
              const pct = Math.round((item.count / total) * 100);
              return (
                <div className="legend-row" key={item.color}>
                  <span
                    className="swatch"
                    style={{ background: colorOf(item.color) }}
                  />
                  <span className="legend-name">{titleCase(item.color)}</span>
                  <span className="legend-count">{item.count}</span>
                  <span className="legend-pct">{pct}%</span>
                  <span className="legend-bar">
                    <span
                      className="legend-bar-fill"
                      style={{
                        width: `${pct}%`,
                        background: colorOf(item.color),
                      }}
                    />
                  </span>
                </div>
              );
            })}
          </div>
        </div>
      )}
    </article>
  );
}
