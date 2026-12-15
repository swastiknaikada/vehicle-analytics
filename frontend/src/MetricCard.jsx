import Icon from "./Icon.jsx";

export default function MetricCard({ label, value, suffix, hint, tone = "cyan", icon = "car" }) {
  return (
    <article className={`metric-card tone-${tone}`}>
      <div className="metric-icon">
        <Icon name={icon} size={18} />
      </div>
      <div className="metric-body">
        <div className="metric-label">{label}</div>
        <div className="metric-value">
          {value}
          {suffix ? <span className="metric-suffix">{suffix}</span> : null}
        </div>
        <div className="metric-hint">{hint}</div>
      </div>
    </article>
  );
}
