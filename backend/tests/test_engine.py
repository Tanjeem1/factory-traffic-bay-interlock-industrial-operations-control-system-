"""Pure domain tests: no HTTP, no DB, no event loop. A fake clock drives the engine."""
import json

from app.domain.engine import JunctionEngine, TelemetryEvent
from app.domain.invariants import assert_no_conflicting_greens
from app.domain.models import (AckStatus, CommandType, Direction, EventType, JunctionConfig, JunctionState,
                               Mode, Signal, Stage, VehicleType, uniform)

T0 = 1_000_000.0
CFG = JunctionConfig(yellow_s=5, all_red_s=2, min_green_s=3, max_green_s=20, ack_timeout_s=3)


class Sim:
    """Steps the engine in 100 ms ticks and plays the controller (auto-ACK on/off)."""

    def __init__(self, engine, auto_ack=True):
        self.e, self.now, self.auto_ack = engine, T0, auto_ack
        self.commands = []  # (time, command)
        self.service()

    def service(self):
        while True:
            _, cmds, _ = self.e.drain()
            if not cmds:
                return
            for c in cmds:
                self.commands.append((self.now, c))
                if self.auto_ack:
                    self.e.handle_ack(AckStatus.ACK, self.now, c.command_id)

    def run(self, seconds):
        for _ in range(int(seconds * 10)):
            self.now += 0.1
            self.e.tick(self.now)
            self.service()
            assert_no_conflicting_greens(self.e.s.desired)
            assert_no_conflicting_greens({d: v for d, v in self.e.s.actual.items()})

    def ev(self, etype, direction, vid, seq, vtype=VehicleType.TRUCK, eid=None):
        res = self.e.ingest_event(
            TelemetryEvent(eid or f"{vid}-{etype.value}-{seq}", etype, "A", direction, vid, vtype, seq, self.now),
            self.now)
        self.service()
        return res


def make(**kw):
    e = JunctionEngine.new("A", "Junction A", CFG, T0)
    e.start(T0, "test")
    return Sim(e, **kw)


def arrive(sim, d, vid, vtype=VehicleType.TRUCK, seq=1):
    return sim.ev(EventType.VEHICLE_ARRIVED, d, vid, seq, vtype)


def test_clearance_sequence_and_timing():
    sim = make()
    arrive(sim, Direction.NORTH, "n1")
    arrive(sim, Direction.EAST, "e1")
    sim.run(150)
    seq = [c.purpose for _, c in sim.commands if c.purpose != "RECOVERY"]
    assert seq.count("GREEN") >= 3
    nxt = {"GREEN": "YELLOW", "YELLOW": "ALL_RED", "ALL_RED": "GREEN"}
    for a, b in zip(seq, seq[1:]):
        assert nxt[a] == b, f"illegal order {a}->{b}"
    times = [(t, c.purpose) for t, c in sim.commands]
    for (t1, p1), (t2, _p2) in zip(times, times[1:]):
        if p1 == "YELLOW":
            assert t2 - t1 >= 5.0 - 1e-6
        if p1 == "ALL_RED":
            assert t2 - t1 >= 2.0 - 1e-6


def test_no_green_before_controller_confirms_all_red():
    sim = make(auto_ack=False)
    sim.run(2)  # recovery command unconfirmed
    assert all(c.purpose != "GREEN" for _, c in sim.commands)
    assert sim.e.s.stage == Stage.ALL_RED or sim.e.s.mode == Mode.DEGRADED


def test_dedupe_by_event_id():
    sim = make()
    assert arrive(sim, Direction.NORTH, "n1").status == "ACCEPTED"
    r = sim.ev(EventType.VEHICLE_ARRIVED, Direction.NORTH, "n1", 1, eid="n1-VEHICLE_ARRIVED-1")
    assert r.status == "DUPLICATE"
    assert sim.e.snapshot(sim.now)["queues"]["NORTH"]["count"] == 1


def test_out_of_order_and_never_negative():
    sim = make()
    assert sim.ev(EventType.VEHICLE_CLEARED, Direction.NORTH, "n1", 2).status == "ACCEPTED"
    assert sim.ev(EventType.VEHICLE_ARRIVED, Direction.NORTH, "n1", 1).status == "STALE"
    assert sim.e.snapshot(sim.now)["queues"]["NORTH"]["count"] == 0
    assert sim.ev(EventType.VEHICLE_CLEARED, Direction.SOUTH, "ghost", 1).status == "ACCEPTED"
    assert sim.e.snapshot(sim.now)["queues"]["SOUTH"]["count"] == 0


def test_emergency_preempts_with_safe_sequence_then_releases():
    sim = make()
    arrive(sim, Direction.NORTH, "n1")
    sim.run(8)
    assert sim.e.s.desired[Direction.NORTH] == Signal.GREEN
    arrive(sim, Direction.EAST, "amb", VehicleType.EMERGENCY)
    assert sim.e.s.mode == Mode.EMERGENCY
    sim.run(9)
    assert sim.e.s.desired[Direction.EAST] == Signal.GREEN
    assert sim.e.s.desired[Direction.NORTH] == Signal.RED
    sim.ev(EventType.VEHICLE_CLEARED, Direction.EAST, "amb", 2, VehicleType.EMERGENCY)
    sim.run(1)
    assert sim.e.s.mode == Mode.AUTOMATIC


def test_manual_arbitration_and_expiry():
    sim = make()
    sim.run(5)
    e = sim.e
    assert e.handle_command(CommandType.MANUAL_GREEN_REQUEST, sim.now, Direction.EAST, 8, "alice").status == "ACCEPTED"
    r = e.handle_command(CommandType.MANUAL_GREEN_REQUEST, sim.now, Direction.NORTH, 8, "bob")
    assert r.status == "REJECTED"
    sim.run(10)
    assert e.s.desired[Direction.EAST] == Signal.GREEN
    sim.run(8)  # 8s manual hold has expired
    assert e.s.mode == Mode.AUTOMATIC


def test_emergency_overrides_manual():
    sim = make()
    sim.run(5)
    sim.e.handle_command(CommandType.MANUAL_GREEN_REQUEST, sim.now, Direction.NORTH, 60, "alice")
    arrive(sim, Direction.EAST, "amb", VehicleType.EMERGENCY)
    assert sim.e.s.mode == Mode.EMERGENCY and sim.e.s.manual_axis is None
    r = sim.e.handle_command(CommandType.MANUAL_GREEN_REQUEST, sim.now, Direction.NORTH, 10, "alice")
    assert r.status == "REJECTED"


def test_ack_timeout_enters_degraded_all_red_and_recovers():
    sim = make(auto_ack=False)
    sim.run(3.5)
    s = sim.e.s
    assert s.mode == Mode.DEGRADED and s.degraded_reason == "COMMAND_TIMEOUT"
    assert s.desired == uniform(Signal.RED)
    sim.auto_ack = True
    sim.e.handle_ack(AckStatus.ACK, sim.now)  # fail-safe command confirmed
    assert sim.e.s.mode == Mode.DEGRADED  # stays degraded until an operator recovers it
    assert sim.e.handle_command(CommandType.MANUAL_GREEN_REQUEST, sim.now, Direction.NORTH, 5, "a").status == "REJECTED"
    assert sim.e.handle_command(CommandType.RETURN_TO_AUTOMATIC, sim.now).status == "ACCEPTED"
    sim.service()
    sim.run(6)
    assert sim.e.s.mode == Mode.AUTOMATIC and sim.e.s.stage == Stage.GREEN


def test_nack_and_divergence_degrade():
    sim = make(auto_ack=False)
    cid = sim.commands[0][1].command_id
    sim.e.handle_ack(AckStatus.NACK, sim.now, cid)
    assert sim.e.s.mode == Mode.DEGRADED and sim.e.s.controller_status.value == "NACK"

    sim2 = make(auto_ack=False)  # recovery command pending; controller ACKs but reports a different state
    cid = sim2.commands[0][1].command_id
    sim2.e.handle_ack(AckStatus.ACK, sim2.now, cid, {d: Signal.YELLOW for d in Direction})
    assert sim2.e.s.mode == Mode.DEGRADED and sim2.e.s.degraded_reason == "STATE_DIVERGENCE"
    assert sim2.e.s.desired == uniform(Signal.RED)


def test_late_ack_is_ignored():
    sim = make()
    assert sim.e.handle_ack(AckStatus.ACK, sim.now, "does-not-exist").status == "IGNORED"


def test_crash_recovery_never_trusts_persisted_signals():
    sim = make()
    arrive(sim, Direction.NORTH, "n1")
    sim.run(6)
    assert sim.e.s.stage == Stage.GREEN
    raw = sim.e.s.to_json()
    assert JunctionState.from_json(raw).to_json() == raw  # round-trip

    restored = JunctionEngine(JunctionState.from_json(raw))
    restored.start(sim.now + 30, "RESTART_RECOVERY")
    s = restored.s
    assert s.actual == uniform(Signal.UNKNOWN)
    assert s.desired == uniform(Signal.RED)
    assert s.pending.purpose == "RECOVERY"
    assert s.vehicles["n1"].present  # queues survive
    sim2 = Sim(restored)
    sim2.now = sim.now + 30
    sim2.run(6)
    assert [c.purpose for _, c in sim2.commands][0] == "RECOVERY"
