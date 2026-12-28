"""Each car's open departure is parked while another car is selected."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.util import dt as dt_util

from custom_components import mennekes_amtron_rtu as integration
from custom_components.mennekes_amtron_rtu import vehicle_trips as m
from custom_components.mennekes_amtron_rtu.device.departure_trip import DepartureTrip
from custom_components.mennekes_amtron_rtu.vehicle_profiles import (
    MAX_REMEMBERED_VEHICLES,
)
from tests.ha_fakes import FakeConfigEntry, FakeHass
from tests.test_vehicle_profiles import A, B, profile_options


def trip(hours: float = 8, *, finished: bool = False) -> DepartureTrip:
    goal = DepartureTrip()
    goal.set(dt_util.utcnow().replace(microsecond=0) + timedelta(hours=hours), "manual")
    if finished:
        goal.finish("reached")
    return goal


def test_open_trips_are_parked_and_resumed_once_per_car(tmp_path):
    async def run():
        memory = m.VehicleTripMemory(FakeHass(str(tmp_path)), "entry", "serial")
        first, second = trip(), trip(10)
        await memory.async_park("a", first)
        await memory.async_park("b", second)
        accept = AsyncMock(return_value=True)
        for profile in ("a", "b", "b"):
            restored = m.VehicleTripMemory(FakeHass(str(tmp_path)), "entry", "serial")
            assert await restored.async_resume(profile, accept)
        assert [call.args[0].snapshot() for call in accept.await_args_list] == [
            first.snapshot(), second.snapshot(),
        ]
        for closed in (None, trip(finished=True), trip(-1)):
            await memory.async_park("a", trip())
            await memory.async_park("a", closed)
            assert not (await memory._store.async_load()).trips

    asyncio.run(run())


def test_parking_is_bounded_and_drops_the_oldest_car(tmp_path):
    async def run():
        memory = m.VehicleTripMemory(FakeHass(str(tmp_path)), "entry", "serial")
        for index in range(MAX_REMEMBERED_VEHICLES + 1):
            await memory.async_park(str(index), trip())
        stored = (await memory._store.async_load()).trips
        assert "0" not in stored
        assert str(MAX_REMEMBERED_VEHICLES) in stored

    asyncio.run(run())


@pytest.mark.parametrize("raw", [
    None, {"trips": []}, {"trips": {}, "extra": 1}, {"trips": {"": trip().snapshot()}},
    {"trips": {str(index): trip().snapshot() for index in range(MAX_REMEMBERED_VEHICLES + 1)}},
    {"trips": {"a": {"deadline": 1}}},
])
def test_invalid_saved_trips_are_rejected(raw):
    with pytest.raises(ValueError, match="invalid"):
        m.VehicleTrips.restore(raw)


def test_storage_problems_only_forget_parked_trips(tmp_path, caplog):
    async def run():
        hass = FakeHass(str(tmp_path))
        memory = m.VehicleTripMemory(hass, "entry", "serial")
        with patch.object(m.VehicleTripStore, "async_save", AsyncMock(side_effect=OSError("disk"))):
            await memory.async_park("a", trip())
        assert "Departure plan: vehicle departure not saved" in caplog.text
        await memory.async_park("a", trip())
        # Another wallbox's file is ignored instead of resuming its trip.
        other = m.VehicleTripMemory(hass, "entry", "other")
        accept = AsyncMock()
        assert await other.async_resume("a", accept)
        accept.assert_not_awaited()
        assert "Departure plan: ignoring saved vehicle departures" in caplog.text

    asyncio.run(run())


@pytest.mark.parametrize("state", ["missing", "accepted", "rejected", "cancelled", "expired"])
def test_resume_reads_once_and_only_removes_consumed_or_expired_trips(tmp_path, state):
    async def run():
        memory = m.VehicleTripMemory(FakeHass(str(tmp_path)), "entry", "serial")
        if state != "missing":
            await memory._store.async_save(m.VehicleTrips({"a": trip(-1 if state == "expired" else 8)}))
        accept = AsyncMock(return_value=state == "accepted")
        store = memory._store
        with (
            patch.object(store, "async_load", wraps=store.async_load) as load,
            patch.object(store, "async_save", wraps=store.async_save) as save,
        ):
            if state == "cancelled":
                accept.side_effect = asyncio.CancelledError
                with pytest.raises(asyncio.CancelledError):
                    await memory.async_resume("a", accept)
            else:
                assert await memory.async_resume("a", accept) is (state != "rejected")
            load.assert_awaited_once()
            assert save.await_count == int(state in {"accepted", "expired"})
            assert accept.await_count == int(state not in {"missing", "expired"})
        assert ("a" in (await store.async_load()).trips) is (state in {"rejected", "cancelled"})

    asyncio.run(run())


def test_a_guests_time_is_not_parked_as_the_cars_trip(tmp_path):
    async def run():
        hass = FakeHass(str(tmp_path))
        entry = FakeConfigEntry(options={**profile_options(active=A), "departure_reset_pending": True})
        entry.runtime_data = SimpleNamespace(
            identity=SimpleNamespace(serial_number="serial"), vehicle_profile_id=A,
            departure_observer=SimpleNamespace(goal=trip()), control=SimpleNamespace(guest_active=lambda: True),
        )
        memory = m.VehicleTripMemory(hass, entry.entry_id, "serial")
        await integration.vehicle_setup.async_park_trip(hass, entry)
        assert (await memory._store.async_load()).trips.get(A) is None
        entry.runtime_data.control.guest_active = lambda: False
        await integration.vehicle_setup.async_park_trip(hass, entry)
        assert (await memory._store.async_load()).trips.get(A) is not None

    asyncio.run(run())


def test_a_deleted_cars_trip_is_dropped_instead_of_parked(tmp_path):
    async def run():
        hass = FakeHass(str(tmp_path))
        entry = FakeConfigEntry(options={"departure_reset_pending": True})
        entry.runtime_data = SimpleNamespace(
            identity=SimpleNamespace(serial_number="serial"), vehicle_profile_id="a" * 32,
            departure_observer=SimpleNamespace(goal=trip()),
        )
        memory = m.VehicleTripMemory(hass, entry.entry_id, "serial")
        await memory.async_park("a" * 32, trip())
        await integration.vehicle_setup.async_park_trip(hass, entry)
        assert not (await memory._store.async_load()).trips

    asyncio.run(run())


def test_a_car_that_stops_planning_loses_its_parked_trip(tmp_path):
    async def run():
        hass = FakeHass(str(tmp_path))
        # Car B plans departures; car A, selected, has none configured.
        entry = FakeConfigEntry(options=profile_options())
        entry.options["vehicle_profiles"][B]["options"]["departure_enabled"] = True
        entry.runtime_data = SimpleNamespace(client=SimpleNamespace(snapshot={}), identity=SimpleNamespace(serial_number="serial"))
        memory = m.VehicleTripMemory(hass, entry.entry_id, "serial")
        await memory.async_park(B, trip())
        await memory.async_park(A, trip())
        await memory.async_park("gone", trip())
        await integration.vehicle_setup.async_retain_trips(hass, entry)
        assert (await memory._store.async_load()).trips.keys() == {B}
        with patch.object(memory._store, "async_save") as save:
            await memory.async_retain({B})
            save.assert_not_awaited()
        # Switching B's planning off, even without selecting B, drops its trip.
        entry.options["vehicle_profiles"][B]["options"]["departure_enabled"] = False
        await integration.vehicle_setup.async_retain_trips(hass, entry)
        assert not (await memory._store.async_load()).trips

    asyncio.run(run())
