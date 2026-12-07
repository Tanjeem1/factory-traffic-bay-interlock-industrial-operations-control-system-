const DIRS = ["NORTH", "WEST", "EAST", "SOUTH"];
const COLORS = ["RED", "YELLOW", "GREEN"];

function SignalHead({ label, value }) {
  return (
    <div className="head" title={`${label}: ${value}`}>
      <span className="head-label">{label}</span>
      <div className="lamps">
        {COLORS.map((c) => (
          <i key={c} className={`lamp ${value === c ? `on ${c.toLowerCase()}` : ""}`} />
        ))}
      </div>
      <span className="head-value">{value === "UNKNOWN" ? "unknown" : value.toLowerCase()}</span>
    </div>
  );
}

function Approach({ dir, snap }) {
  const q = snap.queues[dir];
  const desired = snap.desired_signals[dir];
  const actual = snap.actual_signals[dir];
  const diverged = desired !== actual;
  return (
    <section className={`approach a-${dir.toLowerCase()} ${diverged ? "diverged" : ""}`}>
      <header>
        <h3>{dir.charAt(0) + dir.slice(1).toLowerCase()}</h3>
        <span className="queue">
          <strong>{q.count}</strong> waiting
          {q.oldest_wait_s > 0 && <em> · oldest {q.oldest_wait_s}s</em>}
        </span>
      </header>
      <div className="heads">
        <SignalHead label="Desired" value={desired} />
        <SignalHead label="Actual" value={actual} />
      </div>
      <div className="chips">
        {Object.entries(q.by_type).map(([t, n]) => (
          <span key={t} className={`chip chip-${t.toLowerCase()}`}>
            {n} {t.replace("_", " ").toLowerCase()}
          </span>
        ))}
      </div>
    </section>
  );
}

function Center({ snap }) {
  const detail = [];
  if (snap.manual) detail.push(`${snap.manual.operator} holds ${snap.manual.axis} · ${snap.manual.remaining_s}s left`);
  if (snap.emergency) detail.push(`emergency on ${snap.emergency.axis} · ${snap.emergency.held_s}s`);
  if (snap.degraded_reason) detail.push(`cause: ${snap.degraded_reason.toLowerCase().replaceAll("_", " ")}`);
  const pending = snap.pending_command;
  return (
    <section className={`center mode-${snap.mode.toLowerCase()}`}>
      <div className="mode">{snap.mode.charAt(0) + snap.mode.slice(1).toLowerCase()}</div>
      <div className="stage">
        {snap.stage.replace("_", " ").toLowerCase()}
        {snap.active_axis && ` · ${snap.active_axis}`}
        {snap.next_axis && snap.stage !== "GREEN" && ` → ${snap.next_axis}`}
      </div>
      <div className="countdown">
        {snap.stage_remaining_s != null ? `${snap.stage_remaining_s}s left in stage` : pending ? "waiting for controller" : "holding"}
      </div>
      {detail.map((d) => (
        <div key={d} className="detail">{d}</div>
      ))}
      <div className={`ctrl ctrl-${snap.controller_status.toLowerCase()}`}>
        Controller {snap.controller_status.toLowerCase()}
        {pending && ` · ${pending.purpose.toLowerCase().replace("_", " ")} unconfirmed (${pending.timeout_in_s}s to timeout)`}
      </div>
      <div className="scores" title="Phase score: higher axis gets the next green">
        Score NS {snap.scores.NS} · EW {snap.scores.EW}
      </div>
    </section>
  );
}

export default function IntersectionView({ snap }) {
  return (
    <div className="intersection" aria-label={`Intersection ${snap.name}`}>
      <div className="road road-v" />
      <div className="road road-h" />
      {DIRS.map((d) => (
        <Approach key={d} dir={d} snap={snap} />
      ))}
      <Center snap={snap} />
    </div>
  );
}
