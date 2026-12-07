"""Runtime: concurrency + persistence around the pure domain engine.

Concurrency strategy (see README): one `JunctionRuntime` per junction = an actor. Every
mutation (HTTP event, command, controller ACK, timer tick) takes the junction's asyncio.Lock,
so they are applied strictly one at a time. Persistence is done off-loop with a version check
(optimistic locking) as a second line of defence.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Callable, Optional

from .controller.adapter import ControllerSimulator
from .domain.engine import JunctionEngine, Result, TelemetryEvent
from .domain.models import AckStatus, CommandType, Direction, JunctionConfig, JunctionState, Signal
from .persistence.repository import JunctionExists, Repository

log = logging.getLogger("interlock.runtime")
TICK_S = 0.25

__all__ = ["JunctionRuntime", "JunctionManager", "JunctionExists"]


class JunctionRuntime:
    def __init__(self, engine: JunctionEngine, version: int, repo: Repository,
                 controller: ControllerSimulator, clock: Callable[[], float] = time.time):
        self.engine = engine
        self.repo = repo
        self.controller = controller
        self.clock = clock
        self.lock = asyncio.Lock()
        self._version = version
        self._last_json: Optional[str] = None
        self._task: Optional[asyncio.Task] = None

    # ---- lifecycle
    async def start(self, reason: str) -> None:
        async with self.lock:
            self.engine.start(self.clock(), reason)
            await self._flush()
        self._task = asyncio.create_task(self._ticker())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def _ticker(self) -> None:
        while True:
            await asyncio.sleep(TICK_S)  # timers are driven here, never inside request handlers
            try:
                async with self.lock:
                    self.engine.tick(self.clock())
                    await self._flush()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("tick failed for %s", self.engine.s.junction_id)

    # ---- mutations (all serialized by self.lock)
    async def ingest(self, ev: TelemetryEvent) -> Result:
        async with self.lock:
            res = self.engine.ingest_event(ev, self.clock())
            await self._flush()
            return res

    async def command(self, command_type: CommandType, direction: Optional[Direction],
                      duration_s: Optional[float], operator_id: str) -> Result:
        async with self.lock:
            res = self.engine.handle_command(command_type, self.clock(), direction, duration_s, operator_id)
            await self._flush()
            return res

    async def apply_ack(self, status: AckStatus, command_id: Optional[str],
                        reported: Optional[dict] = None) -> Result:
        async with self.lock:
            res = self.engine.handle_ack(status, self.clock(), command_id, reported)
            await self._flush()
            return res

    def snapshot(self) -> dict:
        return self.engine.snapshot(self.clock())  # pure read of in-memory state

    # ---- persist-then-dispatch
    async def _flush(self) -> None:
        audit, commands, event_ids = self.engine.drain()
        state_json = self.engine.s.to_json()
        if audit or event_ids or state_json != self._last_json:
            jid, now = self.engine.s.junction_id, self.clock()
            audit_rows = [(jid, a.ts, a.event_type, a.direction, a.mode, a.actor, json.dumps(a.details))
                          for a in audit]
            event_rows = [(jid, e, now) for e in event_ids]
            self._version = await asyncio.to_thread(
                self.repo.save, jid, state_json, audit_rows, event_rows, self._version, now)
            self._last_json = state_json
        for cmd in commands:  # write-ahead: a command is only sent once its intent is durable
            self.controller.dispatch(cmd)


class JunctionManager:
    def __init__(self, repo: Repository, controller: ControllerSimulator):
        self.repo = repo
        self.controller = controller
        self.runtimes: dict = {}
        self._create_lock = asyncio.Lock()
        controller.on_response = self._on_controller_response

    async def start(self) -> None:
        rows = await asyncio.to_thread(self.repo.load_junctions)
        for row in rows:
            state = JunctionState.from_json(row["state_json"])
            seen = set(await asyncio.to_thread(self.repo.load_event_ids, row["junction_id"]))
            rt = JunctionRuntime(JunctionEngine(state, seen), row["version"], self.repo, self.controller)
            self.runtimes[row["junction_id"]] = rt
            await rt.start("RESTART_RECOVERY")
        if not rows:
            await self.create_junction("A", "Junction A", JunctionConfig())

    async def stop(self) -> None:
        for rt in self.runtimes.values():
            await rt.stop()
        await self.controller.shutdown()

    async def create_junction(self, junction_id: str, name: str, config: JunctionConfig) -> JunctionRuntime:
        async with self._create_lock:
            if junction_id in self.runtimes:
                raise JunctionExists(junction_id)
            now = time.time()
            engine = JunctionEngine.new(junction_id, name, config, now)
            await asyncio.to_thread(self.repo.insert_junction, junction_id, name, engine.s.to_json(), now)
            rt = JunctionRuntime(engine, 0, self.repo, self.controller)
            self.runtimes[junction_id] = rt
            await rt.start("JUNCTION_CREATED")
            return rt

    def get(self, junction_id: str) -> JunctionRuntime:
        return self.runtimes[junction_id]  # KeyError -> 404 in the API layer

    def list(self) -> list:
        return [{"junction_id": j, "name": rt.engine.s.name, "mode": rt.engine.s.mode.value}
                for j, rt in sorted(self.runtimes.items())]

    def snapshot(self, junction_id: str) -> dict:
        snap = self.get(junction_id).snapshot()
        snap["controller_behavior"] = self.controller.get_behavior(junction_id)
        return snap

    # ---- controller simulation
    async def controller_ack(self, junction_id: str, status: str, command_id: Optional[str],
                             delay_s: float) -> dict:
        rt = self.get(junction_id)
        pending = rt.engine.s.pending
        cid = command_id or (pending.command_id if pending else None)
        if cid is None:
            return {"status": "IGNORED", "detail": "no pending command to answer"}
        if status == "DELAYED_ACK":
            self.controller.schedule(junction_id, cid, "ACK", delay_s)
            return {"status": "SCHEDULED", "command_id": cid, "delay_s": delay_s}
        res = await rt.apply_ack(AckStatus(status), cid)
        return {"status": res.status, "detail": res.detail, "command_id": cid}

    async def _on_controller_response(self, junction_id: str, command_id: str, status: str,
                                      reported: Optional[dict]) -> None:
        rt = self.runtimes.get(junction_id)
        if rt is None:
            return
        rep = {Direction(k): Signal(v) for k, v in reported.items()} if reported else None
        await rt.apply_ack(AckStatus(status), command_id, rep)
