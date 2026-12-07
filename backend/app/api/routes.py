from __future__ import annotations

import asyncio
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from ..domain.engine import TelemetryEvent
from ..domain.models import JunctionConfig
from ..persistence.repository import JunctionExists
from ..runtime import JunctionManager
from .schemas import AckIn, BehaviorIn, CommandIn, JunctionCreateIn, TelemetryEventIn

router = APIRouter(prefix="/api")


def get_manager(request: Request) -> JunctionManager:
    return request.app.state.manager


def _runtime(m: JunctionManager, junction_id: str):
    try:
        return m.get(junction_id)
    except KeyError:
        raise HTTPException(404, f"junction '{junction_id}' not found")


@router.get("/health")
async def health():
    return {"status": "ok"}


# ---------------------------------------------------------------- telemetry
@router.post("/telemetry/events")
async def ingest_event(body: TelemetryEventIn, m: JunctionManager = Depends(get_manager)):
    rt = _runtime(m, body.junction_id)
    res = await rt.ingest(TelemetryEvent(
        event_id=body.event_id, event_type=body.event_type, junction_id=body.junction_id,
        direction=body.direction, vehicle_id=body.vehicle_id, vehicle_type=body.vehicle_type,
        sequence_no=body.sequence_no, timestamp=body.timestamp.timestamp()))
    return {"event_id": body.event_id, "status": res.status, "detail": res.detail}


# ---------------------------------------------------------------- junctions
@router.get("/junctions")
async def list_junctions(m: JunctionManager = Depends(get_manager)):
    return m.list()


@router.post("/junctions", status_code=201)
async def create_junction(body: JunctionCreateIn, m: JunctionManager = Depends(get_manager)):
    try:
        await m.create_junction(body.junction_id, body.name, JunctionConfig(**body.config.model_dump()))
    except JunctionExists:
        raise HTTPException(409, f"junction '{body.junction_id}' already exists")
    return m.snapshot(body.junction_id)


@router.get("/junctions/{junction_id}")
async def get_junction(junction_id: str, m: JunctionManager = Depends(get_manager)):
    _runtime(m, junction_id)
    return m.snapshot(junction_id)


@router.post("/junctions/{junction_id}/commands")
async def post_command(junction_id: str, body: CommandIn, m: JunctionManager = Depends(get_manager)):
    rt = _runtime(m, junction_id)
    res = await rt.command(body.command_type, body.direction, body.duration_s, body.operator_id)
    if res.status == "REJECTED":
        raise HTTPException(409, res.detail)
    return {"status": res.status, "detail": res.detail}


@router.get("/junctions/{junction_id}/history")
async def history(junction_id: str,
                  event_type: Optional[str] = None,
                  direction: Optional[str] = None,
                  mode: Optional[str] = None,
                  limit: int = Query(200, ge=1, le=1000),
                  before_id: Optional[int] = None,
                  m: JunctionManager = Depends(get_manager)):
    _runtime(m, junction_id)
    return await asyncio.to_thread(m.repo.history, junction_id, event_type, direction, mode, limit, before_id)


# ---------------------------------------------------------------- controller simulation
@router.post("/controller/ack")
async def controller_ack(body: AckIn, m: JunctionManager = Depends(get_manager)):
    _runtime(m, body.junction_id)
    return await m.controller_ack(body.junction_id, body.status, body.command_id, body.delay_seconds)


@router.put("/controller/behavior")
async def controller_behavior(body: BehaviorIn, m: JunctionManager = Depends(get_manager)):
    _runtime(m, body.junction_id)
    return m.controller.set_behavior(body.junction_id, body.mode, body.delay_seconds)
