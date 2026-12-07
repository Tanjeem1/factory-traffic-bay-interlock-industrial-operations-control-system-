import { useState } from "react";
import { api } from "../api";

const DIRS = ["NORTH", "SOUTH", "EAST", "WEST"];
const TYPES = ["EMERGENCY", "TRUCK", "FORKLIFT", "EMPLOYEE_VEHICLE"];
const BEHAVIORS = [
  ["AUTO_ACK", "Auto-confirm"],
  ["HOLD", "Hold (I confirm manually)"],
  ["NACK", "Reject every command"],
  ["OFFLINE", "Offline (no replies)"],
  ["DIVERGE", "Confirm but report wrong state"],
];

let vehicleCounter = Math.floor(Date.now() / 1000);
const nextVehicleId = () => `veh-${vehicleCounter++}`;

function arrivalEvent(junctionId, direction, vehicleType, vehicleId = nextVehicleId()) {
  return {
    event_id: crypto.randomUUID(),
    event_type: "VEHICLE_ARRIVED",
    junction_id: junctionId,
    direction,
    vehicle_id: vehicleId,
    vehicle_type: vehicleType,
    sequence_no: 1,
    timestamp: new Date().toISOString(),
  };
}

export default function ControlPanel({ snap, junctionId, run, busy, setBanner }) {
  const [dir, setDir] = useState("NORTH");
  const [type, setType] = useState("TRUCK");
  const [manualDir, setManualDir] = useState("EAST");
  const [duration, setDuration] = useState(30);
  const [operator, setOperator] = useState("operator-1");
  const [behavior, setBehavior] = useState(snap.controller_behavior?.mode ?? "AUTO_ACK");
  const [stress, setStress] = useState(null);

  const isBusy = busy !== null;
  const pending = snap.pending_command;
  const manualBlocked = snap.mode === "DEGRADED" || snap.mode === "EMERGENCY";
  const transitioning = snap.stage !== "GREEN";

  const arrive = (d, t) => run("arrive", () => api.sendEvent(arrivalEvent(junctionId, d, t)));

  const clearNext = (d) => {
    const v = snap.queues[d].vehicles[0];
    if (!v) return setBanner({ kind: "info", message: `No vehicle is waiting on ${d.toLowerCase()}.` });
    run("clear", () =>
      api.sendEvent({
        event_id: crypto.randomUUID(),
        event_type: "VEHICLE_CLEARED",
        junction_id: junctionId,
        direction: d,
        vehicle_id: v.vehicle_id,
        vehicle_type: v.vehicle_type,
        sequence_no: v.last_seq + 1,
        timestamp: new Date().toISOString(),
      })
    );
  };

  const manual = () =>
    run("manual", () =>
      api.sendCommand(junctionId, {
        command_type: "MANUAL_GREEN_REQUEST",
        direction: manualDir,
        duration_s: Number(duration),
        operator_id: operator || "operator",
      })
    );

  const release = () =>
    run("release", () =>
      api.sendCommand(junctionId, { command_type: "RETURN_TO_AUTOMATIC", operator_id: operator || "operator" })
    );

  const ack = (status) =>
    run("ack", () => api.ack({ junction_id: junctionId, status, delay_seconds: 4 }));

  const stressTest = () =>
    run("stress", async () => {
      const truck = arrivalEvent(junctionId, "NORTH", "TRUCK");
      const calls = [
        ["Truck arrives north", () => api.sendEvent(truck)],
        ["Emergency arrives east", () => api.sendEvent(arrivalEvent(junctionId, "EAST", "EMERGENCY"))],
        ["Manual green west", () =>
          api.sendCommand(junctionId, { command_type: "MANUAL_GREEN_REQUEST", direction: "WEST", duration_s: 20, operator_id: "stress-op" })],
        ["Truck event sent again (duplicate)", () => api.sendEvent(truck)],
        ["Forklift arrives south", () => api.sendEvent(arrivalEvent(junctionId, "SOUTH", "FORKLIFT"))],
      ];
      const settled = await Promise.allSettled(calls.map(([, fn]) => fn()));
      setStress(
        settled.map((r, i) => ({
          label: calls[i][0],
          outcome: r.status === "fulfilled" ? (r.value.status ?? "OK") : `Rejected: ${r.reason.message}`,
          ok: r.status === "fulfilled",
        }))
      );
    });

  return (
    <div className="panel controls">
      <h2>Operator console</h2>

      <fieldset disabled={isBusy}>
        <legend>Vehicles</legend>
        <div className="row">
          <select value={dir} onChange={(e) => setDir(e.target.value)} aria-label="Direction">
            {DIRS.map((d) => <option key={d}>{d}</option>)}
          </select>
          <select value={type} onChange={(e) => setType(e.target.value)} aria-label="Vehicle type">
            {TYPES.map((t) => <option key={t}>{t}</option>)}
          </select>
          <button className="primary" onClick={() => arrive(dir, type)}>Vehicle arrives</button>
          <button onClick={() => clearNext(dir)}>Clear next</button>
        </div>
        <div className="row">
          {DIRS.map((d) => (
            <button key={d} className="danger" onClick={() => arrive(d, "EMERGENCY")}>
              Emergency {d.toLowerCase()}
            </button>
          ))}
        </div>
      </fieldset>

      <fieldset disabled={isBusy}>
        <legend>Manual override</legend>
        <div className="row">
          <select value={manualDir} onChange={(e) => setManualDir(e.target.value)} aria-label="Manual direction">
            {DIRS.map((d) => <option key={d}>{d}</option>)}
          </select>
          <input type="number" min="1" max="300" value={duration} onChange={(e) => setDuration(e.target.value)} aria-label="Seconds" />
          <span className="unit">sec</span>
          <input value={operator} onChange={(e) => setOperator(e.target.value)} aria-label="Operator id" />
        </div>
        <div className="row">
          <button className="primary" onClick={manual} disabled={manualBlocked}>
            {busy === "manual" ? "Sending…" : transitioning && snap.mode === "MANUAL" ? "Switching…" : "Request green"}
          </button>
          <button onClick={release} disabled={snap.mode === "AUTOMATIC" || snap.mode === "EMERGENCY"}>
            Return to automatic
          </button>
        </div>
        {manualBlocked && (
          <p className="hint">
            {snap.mode === "EMERGENCY" ? "An emergency vehicle has priority." : "Junction is degraded. Return to automatic to recover."}
          </p>
        )}
      </fieldset>

      <fieldset disabled={isBusy}>
        <legend>Controller simulator</legend>
        <div className="row">
          <select
            value={behavior}
            onChange={(e) => {
              setBehavior(e.target.value);
              run("behavior", () => api.setBehavior({ junction_id: junctionId, mode: e.target.value }));
            }}
            aria-label="Controller behaviour"
          >
            {BEHAVIORS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
        </div>
        <div className="row">
          <button onClick={() => ack("ACK")} disabled={!pending}>ACK</button>
          <button onClick={() => ack("NACK")} disabled={!pending}>NACK</button>
          <button onClick={() => ack("OFFLINE")} disabled={!pending}>Offline</button>
          <button onClick={() => ack("DELAYED_ACK")} disabled={!pending}>ACK in 4s</button>
        </div>
        <p className="hint">
          {pending ? `Answering ${pending.purpose.toLowerCase().replace("_", " ")} (${pending.command_id}).` : "No command is waiting for an answer."}
        </p>
      </fieldset>

      <fieldset disabled={isBusy}>
        <legend>Race-condition check</legend>
        <button className="warn" onClick={stressTest}>
          {busy === "stress" ? "Firing…" : "Concurrent stress test"}
        </button>
        {stress && (
          <ul className="stress">
            {stress.map((s) => (
              <li key={s.label} className={s.ok ? "ok" : "bad"}>
                <span>{s.label}</span>
                <strong>{s.outcome}</strong>
              </li>
            ))}
          </ul>
        )}
      </fieldset>
    </div>
  );
}
