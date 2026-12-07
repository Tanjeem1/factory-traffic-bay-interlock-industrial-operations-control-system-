const EVENT_TYPES = [
  "VEHICLE_ARRIVED", "VEHICLE_CLEARED", "EVENT_DUPLICATE", "EVENT_STALE",
  "COMMAND_SENT", "ACK_RECEIVED", "ACK_IGNORED", "COMMAND_TIMEOUT",
  "CONTROLLER_NACK", "CONTROLLER_OFFLINE", "STATE_DIVERGENCE", "DEGRADED",
  "RECOVERED_FROM_DEGRADED", "STAGE_CHANGED", "EMERGENCY_PREEMPT", "EMERGENCY_CLEARED",
  "EMERGENCY_HOLD_TIMEOUT", "MANUAL_GREEN_REQUESTED", "MANUAL_RELEASED", "MANUAL_EXPIRED",
  "MANUAL_CANCELLED_BY_EMERGENCY", "COMMAND_REJECTED", "ENGINE_STARTED", "INVARIANT_VIOLATION",
];
const DIRS = ["NORTH", "SOUTH", "EAST", "WEST"];
const MODES = ["AUTOMATIC", "MANUAL", "EMERGENCY", "DEGRADED"];

const fmt = (ts) => new Date(ts * 1000).toLocaleTimeString([], { hour12: false });

function summarize(d) {
  return Object.entries(d)
    .filter(([k]) => k !== "event_id")
    .map(([k, v]) => `${k}=${typeof v === "object" ? JSON.stringify(v) : v}`)
    .join("  ");
}

export default function HistoryTable({ rows, filters, onFilters, loading }) {
  const set = (k) => (e) => onFilters({ ...filters, [k]: e.target.value });
  return (
    <div className="panel history">
      <div className="history-head">
        <h2>Audit log</h2>
        <div className="row filters">
          <select value={filters.event_type} onChange={set("event_type")} aria-label="Filter by event type">
            <option value="">All events</option>
            {EVENT_TYPES.map((t) => <option key={t}>{t}</option>)}
          </select>
          <select value={filters.direction} onChange={set("direction")} aria-label="Filter by direction">
            <option value="">All directions</option>
            {DIRS.map((t) => <option key={t}>{t}</option>)}
          </select>
          <select value={filters.mode} onChange={set("mode")} aria-label="Filter by mode">
            <option value="">All modes</option>
            {MODES.map((t) => <option key={t}>{t}</option>)}
          </select>
        </div>
      </div>
      <div className="table-wrap">
        <table>
          <thead>
            <tr><th>#</th><th>Time</th><th>Event</th><th>Dir</th><th>Mode</th><th>Actor</th><th>Details</th></tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id}>
                <td>{r.id}</td>
                <td>{fmt(r.ts)}</td>
                <td className={`ev ev-${r.event_type.toLowerCase()}`}>{r.event_type}</td>
                <td>{r.direction ?? ""}</td>
                <td>{r.mode}</td>
                <td>{r.actor}</td>
                <td className="details">{summarize(r.details)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {!loading && rows.length === 0 && <p className="empty">No entries match these filters yet.</p>}
      </div>
    </div>
  );
}
