"""Distinguish an unavailable bus from a failed energy register read."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

from .data import WallboxData
from .registers import ENERGY_TOTAL

_GRACE_SECONDS = 60.0


@dataclass(slots=True)
class MeterAvailability:
    """Only a successful poll clears a bus outage and only a valid read clears a meter outage."""

    bus_failed_at: float | None = None
    meter_failed_at: float | None = None

    def bus_outage(self, now: float) -> bool:
        """One lost poll must not pause a charge for the whole resume interval."""
        if self.bus_failed_at is None:
            self.bus_failed_at = now
        return now - self.bus_failed_at >= _GRACE_SECONDS

    def for_goal(
        self, data: WallboxData, sample: dict[str, float | None] | None, now: float,
    ) -> WallboxData:
        """Hide short meter gaps only from the goal, never from history."""
        if sample is None:
            # The slow register was skipped. Keep any earlier failure pending.
            return data
        if sample["value"] is not None:
            self.meter_failed_at = None
            return data
        if self.meter_failed_at is None:
            self.meter_failed_at = now
        if now - self.meter_failed_at < _GRACE_SECONDS:
            return replace(data, energy_read=False)
        return data


def energy_sample(data: WallboxData, observed_at: float) -> dict[str, float | None]:
    """Timestamp even a failed attempt so a cached reading cannot fill a gap."""
    energy = data.get(ENERGY_TOTAL.key)
    return {
        "observed_at": observed_at,
        "value": (
            float(energy) if isinstance(energy, (int, float)) and not isinstance(energy, bool)
            and math.isfinite(energy) and energy >= 0 else None
        ),
    }
