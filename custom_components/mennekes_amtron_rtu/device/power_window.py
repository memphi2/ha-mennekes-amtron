"""Bounded metered-power sampling shared by direct and service planning."""
from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

from .departure_model import POWER_WINDOW_SECONDS
from .enums import GridPhasesConnected, SwitchedPhases


@dataclass(slots=True)
class PowerWindow:
    """One continuous full-current window; duplicate meter reads teach nothing.

    The window starts at the first reading that shows the car drawing: a car
    that still wakes up after a start or resume draws nothing at first, and
    that time would teach a power far below what it takes.
    """

    start: tuple[float, float, int, float] | None = None
    vehicle: str | None = None
    drawing: bool = False

    def reset(self) -> None:
        self.start = None
        self.vehicle = None
        self.drawing = False

    def sample(self, *, at: float, total: float, phases: int, current: float, vehicle: str) -> float | None:
        if not all(math.isfinite(value) for value in (at, total, current)) or total < 0:
            self.reset()
            return None
        previous = self.start
        sample = (at, total, phases, current)
        if (previous is None or self.vehicle != vehicle or previous[2:] != sample[2:]
                or at < previous[0] or total < previous[1]):
            self.start, self.vehicle, self.drawing = sample, vehicle, False
            return None
        if not self.drawing:
            if at > previous[0]:
                # Not drawing yet, or only since some time in between.
                self.start, self.drawing = sample, total > previous[1]
            return None
        seconds = at - previous[0]
        if seconds < POWER_WINDOW_SECONDS:
            return None
        self.start = sample
        return (total - previous[1]) * 3600 / seconds


def car_phases(fresh: Callable[[str], object]) -> int | None:
    """The phases the car itself draws on, where the wallbox offers all three."""
    switched, grid, detected = (fresh(key) for key in (
        "switched_phases", "grid_phases_connected", "detected_ev_phases",
    ))
    if isinstance(switched, bool) or isinstance(grid, bool) or isinstance(detected, bool):
        return None
    if (switched == SwitchedPhases.ALL_AVAILABLE and grid == GridPhasesConnected.L1_L2_L3
            and isinstance(detected, (int, float)) and detected in (1, 2, 3)):
        return int(detected)
    return None


def observed_phases(fresh: Callable[[str], object]) -> int | None:
    """Read the selected physical phase configuration, never a held fallback."""
    switched, grid = fresh("switched_phases"), fresh("grid_phases_connected")
    if isinstance(switched, bool):
        return None
    if switched == SwitchedPhases.SINGLE_PHASE:
        return 1
    if switched != SwitchedPhases.ALL_AVAILABLE or isinstance(grid, bool):
        return None
    if grid == GridPhasesConnected.L1:
        return 1
    return car_phases(fresh)
