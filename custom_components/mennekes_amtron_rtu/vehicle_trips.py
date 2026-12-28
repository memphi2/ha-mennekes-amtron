"""Remember each vehicle's planned departure across vehicle changes."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any, Self, TypeGuard

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .device.departure_trip import DepartureTrip
from .model_store import ModelStore
from .vehicle_memory import vehicle_values
from .vehicle_profiles import trim_vehicle_history

_LOGGER = logging.getLogger(__name__)


class VehicleTrips:
    """Open departures of the vehicles that are not selected, by profile."""

    def __init__(self, trips: dict[str, DepartureTrip] | None = None) -> None:
        self.trips = dict(trips or {})

    def snapshot(self) -> dict[str, Any]:
        return {"trips": {key: trip.snapshot() for key, trip in self.trips.items()}}

    @classmethod
    def restore(cls, raw: object) -> Self:
        trips = vehicle_values(raw, "trips", 64)
        return cls({key: DepartureTrip.restore(trip) for key, trip in trips.items()})


class VehicleTripStore(ModelStore[VehicleTrips]):
    """Keep parked trips in their own file, outside the selected car's trip."""

    def __init__(self, hass: HomeAssistant, entry_id: str, identity: str) -> None:
        super().__init__(hass, entry_id, identity, kind="vehicle_trips", model=VehicleTrips)


def _open(trip: DepartureTrip | None) -> TypeGuard[DepartureTrip]:
    return (
        trip is not None and trip.finished is None
        and trip.deadline is not None and trip.deadline > dt_util.utcnow()
    )


class VehicleTripMemory:
    """Best-effort memory; a storage problem only forgets a parked trip."""

    def __init__(self, hass: HomeAssistant, entry_id: str, identity: str) -> None:
        self._store = VehicleTripStore(hass, entry_id, identity)

    async def _async_load(self) -> VehicleTrips:
        try:
            return await self._store.async_load()
        except (OSError, ValueError) as err:
            _LOGGER.warning("Departure plan: ignoring saved vehicle departures (%s)", type(err).__name__)
            return VehicleTrips()

    async def _async_save(self, trips: VehicleTrips) -> None:
        try:
            await self._store.async_save(trips)
        except OSError as err:
            _LOGGER.warning("Departure plan: vehicle departure not saved (%s)", type(err).__name__)

    async def async_park(self, profile: str, trip: DepartureTrip | None) -> None:
        """Keep only an open departure for this car."""
        trips = await self._async_load()
        previous = trips.trips.pop(profile, None)
        if _open(trip):
            trips.trips[profile] = DepartureTrip.restore(trip.snapshot())
            trim_vehicle_history(trips.trips)
        elif previous is None:
            return
        await self._async_save(trips)

    async def async_resume(
        self, profile: str, accept: Callable[[DepartureTrip], Awaitable[bool]],
    ) -> bool:
        """Read once and keep the trip for retry until handover succeeds."""
        trips = await self._async_load()
        trip = trips.trips.get(profile)
        if trip is None:
            return True
        if _open(trip) and not await accept(trip):
            return False
        del trips.trips[profile]
        await self._async_save(trips)
        return True

    async def async_retain(self, planning: set[str]) -> None:
        """Drop the parked trips of cars that no longer plan departures."""
        trips = await self._async_load()
        if trips.trips.keys() <= planning:
            return
        trips.trips = {key: trip for key, trip in trips.trips.items() if key in planning}
        await self._async_save(trips)
