"""Resolve wallbox, user and temporary current limits before queuing a write."""

from __future__ import annotations

import math

from .const import CHARGING_CURRENT_MINIMUM, CHARGING_CURRENT_UNLIMITED
from .errors import validation_error


def maximum_current(wallbox: float | None, configured: float | None) -> float:
    """Use the tighter known limit, falling back to 6 A if both are unknown."""
    return min(
        (value for value in (wallbox, configured) if value is not None and value >= CHARGING_CURRENT_MINIMUM),
        default=CHARGING_CURRENT_MINIMUM,
    )


def planner_current(chosen: float | None, maximum: float) -> float:
    """Planning needs a numeric ceiling even when 0 A disables the EMS limit."""
    if chosen is None or not math.isfinite(chosen) or chosen < CHARGING_CURRENT_MINIMUM:
        return maximum
    return min(chosen, maximum)


def resume_current(chosen: float | None, maximum: float, cap: float | None = None) -> float:
    """Restore the chosen register value, preserving an explicit 0 A."""
    if cap is not None:
        if not math.isfinite(cap) or cap < CHARGING_CURRENT_MINIMUM:
            raise validation_error(
                "charging_current_invalid",
                {"value": str(cap), "minimum": str(CHARGING_CURRENT_MINIMUM)},
            )
        maximum = min(cap, maximum)
    if chosen is None:
        return maximum
    if chosen == CHARGING_CURRENT_UNLIMITED:
        return chosen
    return max(CHARGING_CURRENT_MINIMUM, min(chosen, maximum))
