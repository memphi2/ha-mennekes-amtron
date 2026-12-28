"""Estimate charge level and finish time from a vehicle report and meter readings."""

from __future__ import annotations

import math
from bisect import bisect_left
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .charging_plan import ChargePlan
    from .departure_model import DepartureModel
    from .departure_plan import DepartureInputs, DepartureSample, SocAnchor

_FORECAST_STEP = 300


def forecast_for(
    plan: ChargePlan, s: DepartureSample, deadline: datetime, soc: float,
    efficiency: float, power: float | None,
) -> dict[str, Any]:
    """When the target is reached, and the level the car leaves with."""
    finish, level = deadline, s.target_percent
    if plan.status in ("unreachable", "late") and plan.full_hours:
        # Rounded, so that the forecast does not change with every tick.
        at = (s.now + timedelta(hours=plan.full_hours)).timestamp()
        finish = datetime.fromtimestamp(math.ceil(at / _FORECAST_STEP) * _FORECAST_STEP, UTC)
        hours = max(0.0, (deadline - s.now).total_seconds() / 3600)
        level = soc + (s.target_percent - soc) * min(1.0, hours / plan.full_hours)
    return {
        "finish_at": finish.isoformat(), "level_at_departure": round(level),
        "efficiency": round(efficiency, 2), "full_power_kw": None if power is None else round(power, 1),
    }

def meter_at(trail: list[tuple[float, float]], at: float, s: DepartureSample) -> float | None:
    """The first reading of this plug-in at or after ``at``.

    A later reading counts slightly less energy since the report, so the
    projection errs towards charging more.
    """
    index = bisect_left(trail, at, key=lambda entry: entry[0])
    if index < len(trail):
        return trail[index][1]
    if s.total_kwh is not None and s.meter_at is not None and s.meter_at >= at:
        return s.total_kwh
    return None

def project_level(
    s: DepartureSample, anchor: SocAnchor | None, inputs: DepartureInputs | None,
    model: DepartureModel,
) -> float | None:
    if anchor is None or inputs is None or inputs.capacity_kwh is None or s.total_kwh is None:
        return None
    gained = max(0.0, s.total_kwh - anchor.meter_kwh) * model.efficiency(inputs.vehicle)
    return min(100.0, anchor.percent + gained / inputs.capacity_kwh * 100)
