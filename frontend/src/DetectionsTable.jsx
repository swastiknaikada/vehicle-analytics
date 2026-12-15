import Icon from "./Icon.jsx";
import { colorOf, formatTime, titleCase } from "./format.js";

function Confidence({ value }) {
  const pct = Math.round(Math.max(0, Math.min(1, value || 0)) * 100);
  return (
    <div className="conf">
      <span className="conf-track">
        <span className="conf-fill" style={{ width: `${pct}%` }} />
      </span>
      <span className="conf-value">{pct}%</span>
    </div>
  );
}

export default function DetectionsTable({ detections = [] }) {
  if (!detections.length) {
    return (
      <div className="empty-state table-empty">
        <span className="empty-icon">
          <Icon name="car" size={26} />
        </span>
        <p>
          No line-crossing events yet. Rows appear here as tracked vehicles cross
          the boundary.
        </p>
      </div>
    );
  }

  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Time</th>
            <th>Track</th>
            <th>Type</th>
            <th>Colour</th>
            <th>Direction</th>
            <th>Detection confidence</th>
            <th>Camera</th>
          </tr>
        </thead>
        <tbody>
          {detections.slice(0, 30).map((row) => (
            <tr key={row.id} className="detection-row">
              <td className="mono">{formatTime(row.detected_at)}</td>
              <td className="mono track-id">#{row.vehicle_id}</td>
              <td>{titleCase(row.vehicle_type || "vehicle")}</td>
              <td>
                <span className="color-cell">
                  <span
                    className="swatch"
                    style={{ background: colorOf(row.color) }}
                  />
                  {titleCase(row.color || "unknown")}
                </span>
              </td>
              <td>
                <span className={`dir ${row.direction}`}>
                  <Icon
                    name={row.direction === "in" ? "inbound" : "outbound"}
                    size={13}
                  />
                  {row.direction}
                </span>
              </td>
              <td>
                <Confidence value={row.detection_confidence} />
              </td>
              <td className="muted-cell">{row.camera_id || "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
