"""Pure domain types. No FastAPI / SQL / asyncio imports allowed in app/domain."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Optional


class Direction(str, Enum):
    NORTH = "NORTH"
    SOUTH = "SOUTH"
    EAST = "EAST"
    WEST = "WEST"


class Axis(str, Enum):
    NS = "NS"
    EW = "EW"


class Signal(str, Enum):
    RED = "RED"
    YELLOW = "YELLOW"
    GREEN = "GREEN"
    UNKNOWN = "UNKNOWN"  # actual state we cannot vouch for (after restart / timeout)


class Mode(str, Enum):
    AUTOMATIC = "AUTOMATIC"
    MANUAL = "MANUAL"
    EMERGENCY = "EMERGENCY"
    DEGRADED = "DEGRADED"


class Stage(str, Enum):
    GREEN = "GREEN"
    YELLOW = "YELLOW"
    ALL_RED = "ALL_RED"


class VehicleType(str, Enum):
    EMERGENCY = "EMERGENCY"
    TRUCK = "TRUCK"
    FORKLIFT = "FORKLIFT"
    EMPLOYEE_VEHICLE = "EMPLOYEE_VEHICLE"


class ControllerStatus(str, Enum):
    ONLINE = "ONLINE"
    OFFLINE = "OFFLINE"
    NACK = "NACK"
    TIMEOUT = "TIMEOUT"


class AckStatus(str, Enum):
    ACK = "ACK"
    NACK = "NACK"
    OFFLINE = "OFFLINE"


class EventType(str, Enum):
    VEHICLE_ARRIVED = "VEHICLE_ARRIVED"
    VEHICLE_CLEARED = "VEHICLE_CLEARED"


class CommandType(str, Enum):
    MANUAL_GREEN_REQUEST = "MANUAL_GREEN_REQUEST"
    RETURN_TO_AUTOMATIC = "RETURN_TO_AUTOMATIC"


AXIS_DIRECTIONS = {
    Axis.NS: (Direction.NORTH, Direction.SOUTH),
    Axis.EW: (Direction.EAST, Direction.WEST),
}


def axis_of(direction: Direction) -> Axis:
    return Axis.NS if direction in AXIS_DIRECTIONS[Axis.NS] else Axis.EW


def opposite(axis: Axis) -> Axis:
    return Axis.EW if axis == Axis.NS else Axis.NS


def uniform(signal: Signal) -> dict:
    return {d: signal for d in Direction}


def signals_for(axis: Axis, color: Signal) -> dict:
    """`axis` shows `color`, every other approach is RED."""
    return {d: (color if axis_of(d) == axis else Signal.RED) for d in Direction}


@dataclass
class JunctionConfig:
    yellow_s: float = 5.0
    all_red_s: float = 2.0
    min_green_s: float = 10.0
    max_green_s: float = 45.0
    ack_timeout_s: float = 3.0
    failsafe_retry_s: float = 5.0
    manual_default_s: float = 30.0
    manual_max_s: float = 300.0
    emergency_max_hold_s: float = 30.0
    # scoring weights (see README "Scheduling")
    w_queue: float = 1.0
    w_priority: float = 1.0
    w_wait: float = 0.5
    starvation_s: float = 60.0
    starvation_bonus: float = 100.0
    switch_ratio: float = 1.25


@dataclass
class VehicleRecord:
    vehicle_id: str
    direction: Direction
    vehicle_type: VehicleType
    arrived_at: float
    present: bool
    last_seq: int


@dataclass
class PendingCommand:
    command_id: str
    signals: dict
    sent_at: float
    deadline: float
    purpose: str


def _sig(d: dict) -> dict:
    return {Direction(k): Signal(v) for k, v in d.items()}


def _opt(enum_cls, value):
    return enum_cls(value) if value is not None else None


@dataclass
class JunctionState:
    junction_id: str
    name: str
    config: JunctionConfig
    mode: Mode = Mode.AUTOMATIC
    stage: Stage = Stage.ALL_RED
    active_axis: Optional[Axis] = None
    next_axis: Optional[Axis] = None
    stage_started_at: float = 0.0
    stage_ends_at: Optional[float] = None
    stage_duration: float = 0.0
    desired: dict = field(default_factory=lambda: uniform(Signal.RED))
    actual: dict = field(default_factory=lambda: uniform(Signal.UNKNOWN))
    controller_status: ControllerStatus = ControllerStatus.ONLINE
    pending: Optional[PendingCommand] = None
    vehicles: dict = field(default_factory=dict)
    manual_axis: Optional[Axis] = None
    manual_operator: Optional[str] = None
    manual_expires_at: Optional[float] = None
    emergency_axis: Optional[Axis] = None
    emergency_started_at: Optional[float] = None
    failsafe_retry_at: Optional[float] = None
    degraded_reason: Optional[str] = None

    def to_json(self) -> str:
        return json.dumps(asdict(self), sort_keys=True)

    @classmethod
    def from_json(cls, raw: str) -> "JunctionState":
        return cls.from_dict(json.loads(raw))

    @classmethod
    def from_dict(cls, d: dict) -> "JunctionState":
        d = dict(d)
        config = JunctionConfig(**d.pop("config"))
        vehicles = {
            k: VehicleRecord(
                vehicle_id=v["vehicle_id"],
                direction=Direction(v["direction"]),
                vehicle_type=VehicleType(v["vehicle_type"]),
                arrived_at=v["arrived_at"],
                present=v["present"],
                last_seq=v["last_seq"],
            )
            for k, v in d.pop("vehicles").items()
        }
        p = d.pop("pending")
        pending = (
            PendingCommand(p["command_id"], _sig(p["signals"]), p["sent_at"], p["deadline"], p["purpose"])
            if p
            else None
        )
        return cls(
            config=config,
            vehicles=vehicles,
            pending=pending,
            mode=Mode(d.pop("mode")),
            stage=Stage(d.pop("stage")),
            active_axis=_opt(Axis, d.pop("active_axis")),
            next_axis=_opt(Axis, d.pop("next_axis")),
            desired=_sig(d.pop("desired")),
            actual=_sig(d.pop("actual")),
            controller_status=ControllerStatus(d.pop("controller_status")),
            manual_axis=_opt(Axis, d.pop("manual_axis")),
            emergency_axis=_opt(Axis, d.pop("emergency_axis")),
            **d,
        )
