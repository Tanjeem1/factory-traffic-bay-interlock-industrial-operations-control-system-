"""Hard safety invariants. Every desired-state change passes through these checks."""
from __future__ import annotations

from .models import AXIS_DIRECTIONS, Axis, Direction, Signal, opposite


class InvariantViolation(RuntimeError):
    pass


def assert_no_conflicting_greens(signals: dict) -> None:
    """Invariant 1: if one axis shows GREEN, every approach of the conflicting axis must be RED."""
    for axis in Axis:
        if any(signals[d] == Signal.GREEN for d in AXIS_DIRECTIONS[axis]):
            if any(signals[d] != Signal.RED for d in AXIS_DIRECTIONS[opposite(axis)]):
                raise InvariantViolation(f"conflicting signals with {axis.value} GREEN: {signals}")


def assert_legal_transition(prev: dict, new: dict, *, fail_safe: bool = False) -> None:
    """Invariant 2: only GREEN->YELLOW, YELLOW->RED, and RED->GREEN (from an ALL_RED state).

    `fail_safe=True` additionally allows any -> ALL_RED, because all-red is the safe state
    we must be able to reach from anywhere (controller fault, crash recovery).
    """
    if fail_safe and all(v == Signal.RED for v in new.values()):
        return
    prev_all_red = all(v == Signal.RED for v in prev.values())
    for d in Direction:
        p, n = prev[d], new[d]
        if p == n:
            continue
        if (p, n) in ((Signal.GREEN, Signal.YELLOW), (Signal.YELLOW, Signal.RED)):
            continue
        if (p, n) == (Signal.RED, Signal.GREEN) and prev_all_red:
            continue
        raise InvariantViolation(f"illegal transition {p.value}->{n.value} on {d.value}")
