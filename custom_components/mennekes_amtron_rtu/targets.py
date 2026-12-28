"""Set the shared target time and clear every target at once."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .data import MennekesAmtronRuntimeData


async def async_set_target_time(runtime: MennekesAmtronRuntimeData, value: datetime | None) -> None:
    """Set or clear the target time; the selected car's observer adds its source."""
    if (observer := runtime.departure_observer) is not None:
        await observer.async_set_deadline(value)
    else:
        await runtime.control.async_set_target_time(value)


def _vehicle_target(runtime: MennekesAmtronRuntimeData) -> bool:
    """A vehicle target that can be cleared now; a guest leaves the car's saved one alone."""
    control = runtime.control
    return (
        runtime.vehicle_soc is not None and not control.guest_active()
        and control.soc_goal.target_percent > 0
    )


def has_targets(runtime: MennekesAmtronRuntimeData) -> bool:
    """Whether a target time, an energy or cost target or a vehicle target is set."""
    control = runtime.control
    departure = control.departure
    return (
        (departure is not None and departure.trip.deadline is not None)
        or control.energy_goal.target_kwh > 0
        or _vehicle_target(runtime)
    )


async def async_clear_targets(runtime: MennekesAmtronRuntimeData) -> None:
    """Clear the target time first, so its plan ends, then the other targets.

    Clearing never starts or resumes a charge; only a pause the plan set ends
    with it, as when the target time alone is cleared.
    """
    control = runtime.control
    departure = control.departure
    if departure is not None and departure.trip.deadline is not None:
        await async_set_target_time(runtime, None)
    # The energy target carries a cost target; zero ends both.
    if control.energy_goal.target_kwh > 0:
        await control.async_set_energy_goal(0)
    if _vehicle_target(runtime) and runtime.vehicle_soc is not None:
        await runtime.vehicle_soc.async_set_target(0)
