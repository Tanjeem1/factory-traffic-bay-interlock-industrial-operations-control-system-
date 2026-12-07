"""Deterministic phase scoring. See README for the formula."""
from __future__ import annotations

from .models import Axis, JunctionConfig, VehicleType, axis_of

PRIORITY_WEIGHT = {
    VehicleType.EMERGENCY: 100.0,
    VehicleType.TRUCK: 5.0,
    VehicleType.FORKLIFT: 3.0,
    VehicleType.EMPLOYEE_VEHICLE: 1.0,
}


def waiting_on_axis(vehicles: dict, axis: Axis) -> list:
    return [v for v in vehicles.values() if v.present and axis_of(v.direction) == axis]


def queue_count(vehicles: dict, axis: Axis) -> int:
    return len(waiting_on_axis(vehicles, axis))


def axis_score(vehicles: dict, axis: Axis, now: float, cfg: JunctionConfig) -> float:
    """score = w_q*N + w_p*sum(priority) + w_w*max_wait + starvation_bonus"""
    waiting = waiting_on_axis(vehicles, axis)
    if not waiting:
        return 0.0
    n = len(waiting)
    prio = sum(PRIORITY_WEIGHT[v.vehicle_type] for v in waiting)
    max_wait = max(0.0, max(now - v.arrived_at for v in waiting))
    score = cfg.w_queue * n + cfg.w_priority * prio + cfg.w_wait * max_wait
    if max_wait >= cfg.starvation_s:
        score += cfg.starvation_bonus * (1.0 + (max_wait - cfg.starvation_s) / cfg.starvation_s)
    return score
