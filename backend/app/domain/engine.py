"""Framework-agnostic junction state machine.

* No I/O, no threads, no clocks: callers pass `now` (epoch seconds) into every method.
* Side effects are *data*: audit records, controller commands and processed event ids are
  collected in outboxes and fetched with `drain()`. The runtime persists them, then dispatches.
"""
from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass
from typing import Optional

from .invariants import InvariantViolation, assert_legal_transition, assert_no_conflicting_greens
from .models import (
    AckStatus,
    Axis,
    CommandType,
    ControllerStatus,
    Direction,
    EventType,
    JunctionConfig,
    JunctionState,
    Mode,
    PendingCommand,
    Signal,
    Stage,
    VehicleRecord,
    VehicleType,
    axis_of,
    opposite,
    signals_for,
    uniform,
)
from .scoring import axis_score, queue_count, waiting_on_axis

ALL_RED = uniform(Signal.RED)
MAX_TRACKED_VEHICLES = 5000


@dataclass
class TelemetryEvent:
    event_id: str
    event_type: EventType
    junction_id: str
    direction: Direction
    vehicle_id: str
    vehicle_type: VehicleType
    sequence_no: int
    timestamp: float


@dataclass
class AuditRecord:
    ts: float
    event_type: str
    direction: Optional[str]
    mode: str
    actor: str
    details: dict


@dataclass
class ControllerCommand:
    command_id: str
    junction_id: str
    signals: dict
    purpose: str


@dataclass
class Result:
    status: str  # ACCEPTED | DUPLICATE | STALE | REJECTED | IGNORED | NOOP
    detail: str = ""


def _sig_str(signals: dict) -> dict:
    return {d.value: v.value for d, v in signals.items()}


class JunctionEngine:
    def __init__(self, state: JunctionState, seen_events: Optional[set] = None):
        self.s = state
        self.seen: set = seen_events if seen_events is not None else set()
        self._audit: list = []
        self._outbox: list = []
        self._new_event_ids: list = []

    # ------------------------------------------------------------------ lifecycle
    @classmethod
    def new(cls, junction_id: str, name: str, config: JunctionConfig, now: float) -> "JunctionEngine":
        return cls(JunctionState(junction_id=junction_id, name=name, config=config, stage_started_at=now))

    def drain(self):
        out = (self._audit, self._outbox, self._new_event_ids)
        self._audit, self._outbox, self._new_event_ids = [], [], []
        return out

    def start(self, now: float, reason: str) -> None:
        """Used for first boot AND crash recovery.

        We never trust a persisted signal state: the physical controller may have moved on.
        Actual is marked UNKNOWN, desired becomes ALL_RED, and nothing turns GREEN until the
        controller confirms ALL_RED.
        """
        s = self.s
        s.actual = uniform(Signal.UNKNOWN)
        s.pending = None
        s.manual_axis = s.manual_operator = s.manual_expires_at = None
        if s.mode != Mode.DEGRADED:
            s.mode = Mode.AUTOMATIC
            s.emergency_axis = None
            s.emergency_started_at = None
        s.stage = Stage.ALL_RED
        s.active_axis = None
        s.next_axis = self._best_axis(now)
        s.stage_started_at = now
        s.stage_ends_at = None  # timer starts when the controller ACKs ALL_RED
        s.stage_duration = s.config.all_red_s
        self._log(now, "ENGINE_STARTED", reason=reason, previous_desired=_sig_str(s.desired))
        self._issue(ALL_RED, "RECOVERY", now, fail_safe=True)

    # ------------------------------------------------------------------ telemetry
    def ingest_event(self, ev: TelemetryEvent, now: float) -> Result:
        s = self.s
        d = ev.direction.value
        if ev.event_id in self.seen:
            self._log(now, "EVENT_DUPLICATE", d, "telemetry", event_id=ev.event_id)
            return Result("DUPLICATE", "event_id already processed")
        self.seen.add(ev.event_id)
        self._new_event_ids.append(ev.event_id)

        base = dict(
            event_id=ev.event_id,
            vehicle_id=ev.vehicle_id,
            vehicle_type=ev.vehicle_type.value,
            sequence_no=ev.sequence_no,
            client_timestamp=ev.timestamp,
        )
        rec = s.vehicles.get(ev.vehicle_id)
        if rec is not None and ev.sequence_no <= rec.last_seq:
            self._log(now, "EVENT_STALE", d, "telemetry", last_seq=rec.last_seq, **base)
            return Result("STALE", f"sequence_no {ev.sequence_no} <= last applied {rec.last_seq}")

        if ev.event_type == EventType.VEHICLE_ARRIVED:
            if rec is not None and rec.present:
                rec.last_seq = ev.sequence_no  # already queued -> idempotent
            else:
                s.vehicles[ev.vehicle_id] = VehicleRecord(
                    ev.vehicle_id, ev.direction, ev.vehicle_type, now, True, ev.sequence_no
                )
        else:  # VEHICLE_CLEARED
            if rec is None:
                # CLEARED before ARRIVED: keep a tombstone so the late ARRIVED is rejected as stale.
                s.vehicles[ev.vehicle_id] = VehicleRecord(
                    ev.vehicle_id, ev.direction, ev.vehicle_type, now, False, ev.sequence_no
                )
            else:
                rec.present = False
                rec.last_seq = ev.sequence_no

        if len(s.vehicles) > MAX_TRACKED_VEHICLES:
            s.vehicles = {k: v for k, v in s.vehicles.items() if v.present}

        qn = sum(1 for v in s.vehicles.values() if v.present and v.direction == ev.direction)
        self._log(now, ev.event_type.value, d, "telemetry", queue_after=qn, **base)
        self.tick(now)
        return Result("ACCEPTED")

    # ------------------------------------------------------------------ operator commands
    def handle_command(
        self,
        command_type: CommandType,
        now: float,
        direction: Optional[Direction] = None,
        duration_s: Optional[float] = None,
        operator_id: str = "operator",
    ) -> Result:
        s = self.s
        cfg = s.config

        def reject(reason: str) -> Result:
            self._log(now, "COMMAND_REJECTED", direction.value if direction else None, operator_id,
                      command=command_type.value, reason=reason)
            return Result("REJECTED", reason)

        if command_type == CommandType.MANUAL_GREEN_REQUEST:
            if direction is None:
                return reject("direction is required")
            if s.mode == Mode.DEGRADED:
                return reject("junction is DEGRADED (fail-safe all-red); send RETURN_TO_AUTOMATIC first")
            if s.mode == Mode.EMERGENCY:
                return reject("emergency vehicle has priority; manual override refused")
            if s.mode == Mode.MANUAL and s.manual_operator != operator_id:
                return reject(f"manual control is held by '{s.manual_operator}'")
            dur = min(max(duration_s or cfg.manual_default_s, 1.0), cfg.manual_max_s)
            s.mode = Mode.MANUAL
            s.manual_axis = axis_of(direction)
            s.manual_operator = operator_id
            s.manual_expires_at = now + dur
            self._log(now, "MANUAL_GREEN_REQUESTED", direction.value, operator_id,
                      axis=s.manual_axis.value, duration_s=dur)
            self.tick(now)
            return Result("ACCEPTED", f"manual green for {s.manual_axis.value} for {dur:.0f}s")

        if command_type == CommandType.RETURN_TO_AUTOMATIC:
            if s.mode == Mode.EMERGENCY:
                return reject("emergency in progress; it releases automatically when cleared")
            if s.mode == Mode.AUTOMATIC:
                return Result("NOOP", "already AUTOMATIC")
            if s.mode == Mode.MANUAL:
                self._release_manual(now, "MANUAL_RELEASED", operator_id)
                self.tick(now)
                return Result("ACCEPTED", "returned to AUTOMATIC")
            # DEGRADED -> controlled recovery through ALL_RED
            s.mode = Mode.AUTOMATIC
            s.degraded_reason = None
            s.stage = Stage.ALL_RED
            s.active_axis = None
            s.next_axis = self._best_axis(now)
            s.stage_started_at = now
            s.stage_ends_at = None
            s.stage_duration = cfg.all_red_s
            self._log(now, "RECOVERED_FROM_DEGRADED", None, operator_id)
            if s.pending is None:
                self._issue(ALL_RED, "RECOVERY", now, fail_safe=True)
            return Result("ACCEPTED", "recovering via ALL_RED")

        return reject("unknown command")

    # ------------------------------------------------------------------ controller feedback
    def handle_ack(self, status: AckStatus, now: float, command_id: Optional[str] = None,
                   reported: Optional[dict] = None) -> Result:
        s = self.s
        p = s.pending
        if p is None or (command_id is not None and command_id != p.command_id):
            self._log(now, "ACK_IGNORED", None, "controller", status=status.value, command_id=command_id,
                      reason="no matching pending command (late or duplicate)")
            return Result("IGNORED", "no matching pending command")

        s.pending = None
        if status == AckStatus.ACK:
            if reported is not None and reported != p.signals and s.mode != Mode.DEGRADED:
                s.actual = dict(reported)
                s.controller_status = ControllerStatus.ONLINE
                self._log(now, "STATE_DIVERGENCE", None, "controller", command_id=p.command_id,
                          desired=_sig_str(p.signals), actual=_sig_str(reported))
                self._degrade("STATE_DIVERGENCE", now)
                return Result("ACCEPTED", "divergence -> DEGRADED")
            s.actual = dict(p.signals)
            s.controller_status = ControllerStatus.ONLINE
            self._log(now, "ACK_RECEIVED", None, "controller", command_id=p.command_id, purpose=p.purpose)
            if s.mode != Mode.DEGRADED:
                if s.stage in (Stage.YELLOW, Stage.ALL_RED):
                    s.stage_ends_at = now + s.stage_duration  # clearance timers run from CONFIRMED state
                elif s.stage == Stage.GREEN:
                    s.stage_started_at = now
        else:
            s.controller_status = ControllerStatus.NACK if status == AckStatus.NACK else ControllerStatus.OFFLINE
            if status == AckStatus.OFFLINE:
                s.actual = uniform(Signal.UNKNOWN)
            self._log(now, "CONTROLLER_" + status.value, None, "controller", command_id=p.command_id,
                      purpose=p.purpose)
            if s.mode == Mode.DEGRADED:
                s.failsafe_retry_at = now + s.config.failsafe_retry_s
            else:
                self._degrade("CONTROLLER_" + status.value, now)
        self.tick(now)
        return Result("ACCEPTED")

    # ------------------------------------------------------------------ time
    def tick(self, now: float) -> None:
        try:
            self._tick(now)
        except InvariantViolation as exc:  # should never happen; if it does, fail safe
            self._log(now, "INVARIANT_VIOLATION", None, "engine", error=str(exc))
            self.s.pending = None
            self._degrade("INVARIANT_VIOLATION", now)

    def _tick(self, now: float) -> None:
        s = self.s
        if s.pending and now >= s.pending.deadline:
            self._on_timeout(now)
        if s.mode == Mode.DEGRADED:
            if s.pending is None and s.failsafe_retry_at is not None and now >= s.failsafe_retry_at:
                self._issue_failsafe(now)
            return
        if s.pending:
            return  # never advance while the previous command is unconfirmed
        self._expire_manual(now)
        self._reconcile_emergency(now)
        if s.pending or s.mode == Mode.DEGRADED:
            return
        self._advance_stage(now)

    # ------------------------------------------------------------------ internals: stage machine
    def _advance_stage(self, now: float) -> None:
        s = self.s
        cfg = s.config
        if s.stage == Stage.GREEN:
            target = self._green_yield_target(now)
            if target is not None:
                self._issue(signals_for(s.active_axis, Signal.YELLOW), "YELLOW", now)
                s.stage, s.next_axis = Stage.YELLOW, target
                s.stage_started_at, s.stage_ends_at, s.stage_duration = now, None, cfg.yellow_s
                self._log(now, "STAGE_CHANGED", None, frm="GREEN", to="YELLOW", axis=s.active_axis.value,
                          next_axis=target.value)
            return
        if s.stage_ends_at is None:
            s.stage_ends_at = now + s.stage_duration  # defensive (e.g. restored state)
        if now < s.stage_ends_at:
            return
        if s.stage == Stage.YELLOW:
            self._issue(ALL_RED, "ALL_RED", now)
            s.stage, s.active_axis = Stage.ALL_RED, None
            s.stage_started_at, s.stage_ends_at, s.stage_duration = now, None, cfg.all_red_s
            self._log(now, "STAGE_CHANGED", None, frm="YELLOW", to="ALL_RED")
        elif s.stage == Stage.ALL_RED:
            if any(v != Signal.RED for v in s.actual.values()):
                return  # no GREEN until the controller has CONFIRMED all-red
            target = self._target_axis(now)
            self._issue(signals_for(target, Signal.GREEN), "GREEN", now)
            s.stage, s.active_axis, s.next_axis = Stage.GREEN, target, None
            s.stage_started_at, s.stage_ends_at = now, None
            self._log(now, "STAGE_CHANGED", None, frm="ALL_RED", to="GREEN", axis=target.value)

    def _green_yield_target(self, now: float) -> Optional[Axis]:
        s = self.s
        cur = s.active_axis
        if s.mode == Mode.EMERGENCY:
            return None if s.emergency_axis == cur else s.emergency_axis
        if s.mode == Mode.MANUAL:
            return None if s.manual_axis == cur else s.manual_axis
        cfg = s.config
        other = opposite(cur)
        elapsed = now - s.stage_started_at
        if elapsed < cfg.min_green_s or queue_count(s.vehicles, other) == 0:
            return None
        if queue_count(s.vehicles, cur) == 0 or elapsed >= cfg.max_green_s:
            return other
        mine = axis_score(s.vehicles, cur, now, cfg)
        theirs = axis_score(s.vehicles, other, now, cfg)
        return other if theirs > mine * cfg.switch_ratio else None

    def _target_axis(self, now: float) -> Axis:
        s = self.s
        if s.mode == Mode.EMERGENCY and s.emergency_axis:
            return s.emergency_axis
        if s.mode == Mode.MANUAL and s.manual_axis:
            return s.manual_axis
        return self._best_axis(now)

    def _best_axis(self, now: float) -> Axis:
        s = self.s
        ns = axis_score(s.vehicles, Axis.NS, now, s.config)
        ew = axis_score(s.vehicles, Axis.EW, now, s.config)
        if ns > ew:
            return Axis.NS
        if ew > ns:
            return Axis.EW
        return s.next_axis or Axis.NS  # deterministic tie-break

    # ------------------------------------------------------------------ internals: modes
    def _expire_manual(self, now: float) -> None:
        s = self.s
        if s.mode == Mode.MANUAL and s.manual_expires_at is not None and now >= s.manual_expires_at:
            self._release_manual(now, "MANUAL_EXPIRED", "system")

    def _release_manual(self, now: float, event: str, actor: str) -> None:
        s = self.s
        self._log(now, event, None, actor, axis=s.manual_axis.value if s.manual_axis else None,
                  held_by=s.manual_operator)
        s.mode = Mode.AUTOMATIC
        s.manual_axis = s.manual_operator = s.manual_expires_at = None

    def _emergency_axes(self) -> list:
        em = [v for v in self.s.vehicles.values() if v.present and v.vehicle_type == VehicleType.EMERGENCY]
        em.sort(key=lambda v: (v.arrived_at, v.vehicle_id))
        axes: list = []
        for v in em:
            a = axis_of(v.direction)
            if a not in axes:
                axes.append(a)
        return axes

    def _reconcile_emergency(self, now: float) -> None:
        """Level-triggered: looks at queues, so ordering of arrival events cannot desync it."""
        s = self.s
        axes = self._emergency_axes()
        if s.mode != Mode.EMERGENCY:
            if axes:
                if s.mode == Mode.MANUAL:
                    self._release_manual(now, "MANUAL_CANCELLED_BY_EMERGENCY", "system")
                s.mode = Mode.EMERGENCY
                s.emergency_axis, s.emergency_started_at = axes[0], now
                self._log(now, "EMERGENCY_PREEMPT", None, "system", axis=axes[0].value)
            return
        ax = s.emergency_axis
        held = now - (s.emergency_started_at or now)
        timed_out = held >= s.config.emergency_max_hold_s
        if ax in axes and not timed_out:
            return
        if timed_out and ax in axes:  # stuck telemetry: expire the stale emergency vehicles
            for v in waiting_on_axis(s.vehicles, ax):
                if v.vehicle_type == VehicleType.EMERGENCY:
                    v.present = False
            self._log(now, "EMERGENCY_HOLD_TIMEOUT", None, "system", axis=ax.value)
            axes = self._emergency_axes()
        others = [a for a in axes if a != ax]
        if others:
            s.emergency_axis, s.emergency_started_at = others[0], now
            self._log(now, "EMERGENCY_PREEMPT", None, "system", axis=others[0].value)
        else:
            self._log(now, "EMERGENCY_CLEARED", None, "system", axis=ax.value)
            s.mode, s.emergency_axis, s.emergency_started_at = Mode.AUTOMATIC, None, None

    # ------------------------------------------------------------------ internals: faults
    def _on_timeout(self, now: float) -> None:
        s = self.s
        p, s.pending = s.pending, None
        s.controller_status = ControllerStatus.TIMEOUT
        s.actual = uniform(Signal.UNKNOWN)  # command may or may not have executed
        self._log(now, "COMMAND_TIMEOUT", None, "controller", command_id=p.command_id, purpose=p.purpose)
        if s.mode != Mode.DEGRADED:
            self._degrade("COMMAND_TIMEOUT", now)
        else:
            s.failsafe_retry_at = now + s.config.failsafe_retry_s

    def _degrade(self, reason: str, now: float) -> None:
        s = self.s
        s.mode = Mode.DEGRADED
        s.degraded_reason = reason
        s.manual_axis = s.manual_operator = s.manual_expires_at = None
        s.emergency_axis = s.emergency_started_at = None
        s.stage, s.active_axis, s.next_axis, s.stage_ends_at = Stage.ALL_RED, None, None, None
        self._log(now, "DEGRADED", None, "engine", reason=reason)
        self._issue_failsafe(now)

    def _issue_failsafe(self, now: float) -> None:
        s = self.s
        if s.desired == ALL_RED and s.actual == ALL_RED:
            return
        s.failsafe_retry_at = now + s.config.failsafe_retry_s
        self._issue(ALL_RED, "FAIL_SAFE", now, fail_safe=True)

    # ------------------------------------------------------------------ internals: output
    def _issue(self, signals: dict, purpose: str, now: float, fail_safe: bool = False) -> None:
        s = self.s
        assert_no_conflicting_greens(signals)
        assert_legal_transition(s.desired, signals, fail_safe=fail_safe)
        s.desired = dict(signals)
        cmd = ControllerCommand(uuid.uuid4().hex[:12], s.junction_id, dict(signals), purpose)
        s.pending = PendingCommand(cmd.command_id, dict(signals), now, now + s.config.ack_timeout_s, purpose)
        self._outbox.append(cmd)
        self._log(now, "COMMAND_SENT", None, "engine", command_id=cmd.command_id, purpose=purpose,
                  signals=_sig_str(signals))

    def _log(self, now: float, event_type: str, direction: Optional[str] = None, actor: str = "system",
             **details) -> None:
        self._audit.append(AuditRecord(now, event_type, direction, self.s.mode.value, actor, details))

    # ------------------------------------------------------------------ read model
    def snapshot(self, now: float) -> dict:
        s = self.s
        queues = {}
        for d in Direction:
            vs = sorted((v for v in s.vehicles.values() if v.present and v.direction == d),
                        key=lambda v: (v.arrived_at, v.vehicle_id))
            by_type: dict = {}
            for v in vs:
                by_type[v.vehicle_type.value] = by_type.get(v.vehicle_type.value, 0) + 1
            queues[d.value] = {
                "count": len(vs),
                "oldest_wait_s": round(now - vs[0].arrived_at, 1) if vs else 0,
                "by_type": by_type,
                "vehicles": [
                    {"vehicle_id": v.vehicle_id, "vehicle_type": v.vehicle_type.value,
                     "wait_s": round(now - v.arrived_at, 1), "last_seq": v.last_seq}
                    for v in vs[:15]
                ],
            }
        p = s.pending
        return {
            "junction_id": s.junction_id,
            "name": s.name,
            "mode": s.mode.value,
            "stage": s.stage.value,
            "active_axis": s.active_axis.value if s.active_axis else None,
            "next_axis": s.next_axis.value if s.next_axis else None,
            "desired_signals": _sig_str(s.desired),
            "actual_signals": _sig_str(s.actual),
            "in_sync": s.desired == s.actual,
            "controller_status": s.controller_status.value,
            "pending_command": None if p is None else {
                "command_id": p.command_id, "purpose": p.purpose, "signals": _sig_str(p.signals),
                "age_s": round(now - p.sent_at, 1), "timeout_in_s": round(max(0.0, p.deadline - now), 1)},
            "stage_remaining_s": None if s.stage_ends_at is None else round(max(0.0, s.stage_ends_at - now), 1),
            "queues": queues,
            "scores": {a.value: round(axis_score(s.vehicles, a, now, s.config), 1) for a in Axis},
            "manual": None if s.mode != Mode.MANUAL else {
                "axis": s.manual_axis.value, "operator": s.manual_operator,
                "remaining_s": round(max(0.0, (s.manual_expires_at or now) - now), 1)},
            "emergency": None if s.mode != Mode.EMERGENCY else {
                "axis": s.emergency_axis.value, "held_s": round(now - (s.emergency_started_at or now), 1)},
            "degraded_reason": s.degraded_reason,
            "config": asdict(s.config),
            "server_time": now,
        }
