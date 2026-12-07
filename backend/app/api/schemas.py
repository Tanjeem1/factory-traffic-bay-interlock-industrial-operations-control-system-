from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..domain.models import CommandType, Direction, EventType, VehicleType


class TelemetryEventIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: str = Field(min_length=1, max_length=128)
    event_type: EventType
    junction_id: str = Field(min_length=1, max_length=32)
    direction: Direction
    vehicle_id: str = Field(min_length=1, max_length=128)
    vehicle_type: VehicleType
    sequence_no: int = Field(ge=0)
    timestamp: datetime


class CommandIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    command_type: CommandType
    direction: Optional[Direction] = None
    duration_s: Optional[float] = Field(default=None, gt=0, le=3600)
    operator_id: str = Field(default="operator", min_length=1, max_length=64)

    @model_validator(mode="after")
    def _direction_required(self):
        if self.command_type == CommandType.MANUAL_GREEN_REQUEST and self.direction is None:
            raise ValueError("direction is required for MANUAL_GREEN_REQUEST")
        return self


class JunctionConfigIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Clearance times may be lengthened but never shortened below the mandated 5s / 2s.
    yellow_s: float = Field(5.0, ge=5.0, le=60)
    all_red_s: float = Field(2.0, ge=2.0, le=30)
    min_green_s: float = Field(10.0, ge=1, le=300)
    max_green_s: float = Field(45.0, ge=5, le=600)
    ack_timeout_s: float = Field(3.0, ge=0.5, le=30)
    manual_default_s: float = Field(30.0, ge=1, le=3600)
    manual_max_s: float = Field(300.0, ge=1, le=3600)
    emergency_max_hold_s: float = Field(30.0, ge=5, le=600)
    starvation_s: float = Field(60.0, ge=5, le=3600)

    @model_validator(mode="after")
    def _ordering(self):
        if self.max_green_s < self.min_green_s:
            raise ValueError("max_green_s must be >= min_green_s")
        return self


class JunctionCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    junction_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,32}$")
    name: str = Field(min_length=1, max_length=80)
    config: JunctionConfigIn = JunctionConfigIn()


class AckIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    junction_id: str
    status: Literal["ACK", "NACK", "OFFLINE", "DELAYED_ACK"]
    command_id: Optional[str] = None
    delay_seconds: float = Field(default=3.0, ge=0, le=60)


class BehaviorIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    junction_id: str
    mode: Literal["AUTO_ACK", "HOLD", "NACK", "OFFLINE", "DIVERGE"]
    delay_seconds: float = Field(default=0.2, ge=0, le=30)
