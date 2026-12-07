"""Simulated PLC / signal controller.

The engine only *requests* a signal state. This adapter decides whether, when and how the
"hardware" answers. Replies are delivered by background tasks (never inside a request handler).
"""
from __future__ import annotations

import asyncio
import logging
from typing import Awaitable, Callable, Optional

from ..domain.engine import ControllerCommand
from ..domain.models import Signal

log = logging.getLogger("interlock.controller")

MODES = ("AUTO_ACK", "HOLD", "NACK", "OFFLINE", "DIVERGE")

# on_response(junction_id, command_id, status, reported_signals)
ResponseCallback = Callable[[str, str, str, Optional[dict]], Awaitable[None]]


class ControllerSimulator:
    def __init__(self) -> None:
        self.on_response: Optional[ResponseCallback] = None
        self._behavior: dict = {}
        self._tasks: set = set()

    def set_behavior(self, junction_id: str, mode: str, delay_s: float = 0.2) -> dict:
        if mode not in MODES:
            raise ValueError(f"unknown controller mode {mode}")
        self._behavior[junction_id] = {"mode": mode, "delay_s": delay_s}
        return self._behavior[junction_id]

    def get_behavior(self, junction_id: str) -> dict:
        return self._behavior.get(junction_id, {"mode": "AUTO_ACK", "delay_s": 0.2})

    def dispatch(self, cmd: ControllerCommand) -> None:
        """Called by the runtime AFTER the command was persisted (write-ahead)."""
        b = self.get_behavior(cmd.junction_id)
        mode, delay = b["mode"], b["delay_s"]
        if mode == "AUTO_ACK":
            self.schedule(cmd.junction_id, cmd.command_id, "ACK", delay)
        elif mode == "NACK":
            self.schedule(cmd.junction_id, cmd.command_id, "NACK", delay)
        elif mode == "DIVERGE":
            wrong = {d: Signal.RED for d in cmd.signals}  # claims to be all-red whatever we asked
            self.schedule(cmd.junction_id, cmd.command_id, "ACK", delay, {d.value: v.value for d, v in wrong.items()})
        # HOLD: wait for the operator (POST /api/controller/ack) ; OFFLINE: never answers -> timeout

    def schedule(self, junction_id: str, command_id: str, status: str, delay_s: float,
                 reported: Optional[dict] = None) -> None:
        task = asyncio.create_task(self._respond(junction_id, command_id, status, delay_s, reported))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _respond(self, junction_id, command_id, status, delay_s, reported) -> None:
        try:
            await asyncio.sleep(delay_s)  # non-blocking; runs in a background task
            if self.on_response:
                await self.on_response(junction_id, command_id, status, reported)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("controller response failed")

    async def shutdown(self) -> None:
        for t in list(self._tasks):
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
