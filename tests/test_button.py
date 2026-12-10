from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.exceptions import ServiceValidationError

from custom_components.mennekes_amtron_rtu.button import async_setup_entry
from custom_components.mennekes_amtron_rtu.device import registers as R
from custom_components.mennekes_amtron_rtu.device.enums import EvseState
from custom_components.mennekes_amtron_rtu.targets import has_targets
from tests.fakes import device_bank
from tests.ha_fakes import build_runtime, collect


async def _buttons(**kwargs: object):
    hass, entry, transport = await build_runtime(**kwargs)
    added: dict[str, object] = {}
    await async_setup_entry(hass, entry, lambda items: added.update(collect(items)))
    return added, entry, transport


def test_the_recover_button_writes_the_documented_sequence() -> None:
    async def run() -> None:
        buttons, _entry, transport = await _buttons(bank=device_bank(error_code=200))
        await buttons["recover_from_error"].async_press()
        assert [address for address, _ in transport.writes] == [
            R.HEARTBEAT.address,
            R.CHARGING_RELEASE.address,
            R.CHARGING_CURRENT_EMS.address,
        ]

    asyncio.run(run())


def test_the_restart_button_refuses_outside_idle() -> None:
    async def run() -> None:
        buttons, entry, transport = await _buttons()
        entry.runtime_data.coordinator.data.values["evse_state"] = EvseState.CHARGING
        transport.bank[R.EVSE_STATE.address] = int(EvseState.CHARGING)
        with pytest.raises(ServiceValidationError):
            await buttons["restart"].async_press()
        assert transport.writes == []

        entry.runtime_data.coordinator.data.values["evse_state"] = EvseState.IDLE
        transport.bank[R.EVSE_STATE.address] = int(EvseState.IDLE)
        await buttons["restart"].async_press()
        assert dict(transport.writes)[R.SYSTEM_RESTART.address] == [0xBB]

    asyncio.run(run())


def test_the_restart_button_needs_the_newest_layout() -> None:
    async def run() -> None:
        buttons, _entry, _transport = await _buttons(layout=R.LAYOUT_V01_02)
        assert "restart" not in buttons
        assert "recover_from_error" in buttons

    asyncio.run(run())


class _Observer:
    def __init__(self) -> None:
        self.deadlines: list[object] = []

    async def async_set_deadline(self, value) -> None:
        self.deadlines.append(value)


def test_clear_targets_clears_every_target_without_a_wallbox_write(monkeypatch) -> None:
    async def run() -> None:
        buttons, entry, transport = await _buttons()
        button = buttons["clear_targets"]
        runtime = entry.runtime_data
        control = runtime.control
        # Nothing to clear: the button is not offered.
        assert not has_targets(runtime)
        assert not button.available
        deadline = datetime.now(UTC).replace(microsecond=0) + timedelta(hours=6)
        await control.async_set_target_time(deadline)
        await control.async_set_energy_goal(5)
        vehicle = SimpleNamespace(async_set_target=AsyncMock())
        runtime.vehicle_soc = vehicle
        goal = SimpleNamespace(target_percent=80.0)
        monkeypatch.setattr(type(control), "soc_goal", property(lambda _: goal))
        assert button.available
        writes = list(transport.writes)
        await button.async_press()
        assert control.departure is None or control.departure.trip.deadline is None
        assert control.energy_goal.target_kwh == 0
        vehicle.async_set_target.assert_awaited_once_with(0)
        # Clearing never starts or resumes a charge.
        assert transport.writes == writes

    asyncio.run(run())


def test_clear_targets_ends_the_plan_first_and_hands_the_time_to_the_cars_observer(monkeypatch) -> None:
    async def run() -> None:
        buttons, entry, _transport = await _buttons()
        runtime = entry.runtime_data
        control = runtime.control
        deadline = datetime.now(UTC).replace(microsecond=0) + timedelta(hours=6)
        await control.async_set_target_time(deadline)
        await control.async_set_energy_goal(5)
        order: list[str] = []
        runtime.departure_observer = observer = _Observer()
        monkeypatch.setattr(observer, "async_set_deadline", AsyncMock(side_effect=lambda _: order.append("time")))
        control.async_set_energy_goal = AsyncMock(side_effect=lambda _: order.append("energy"))
        runtime.vehicle_soc = SimpleNamespace(async_set_target=AsyncMock(side_effect=lambda _: order.append("vehicle")))
        goal = SimpleNamespace(target_percent=80.0)
        monkeypatch.setattr(type(control), "soc_goal", property(lambda _: goal))
        await buttons["clear_targets"].async_press()
        observer.async_set_deadline.assert_awaited_once_with(None)
        assert order == ["time", "energy", "vehicle"]

    asyncio.run(run())


def test_clear_targets_leaves_a_vehicle_target_it_cannot_or_must_not_clear(monkeypatch) -> None:
    async def run() -> None:
        buttons, entry, _transport = await _buttons()
        runtime = entry.runtime_data
        control = runtime.control
        goal = SimpleNamespace(target_percent=80.0)
        monkeypatch.setattr(type(control), "soc_goal", property(lambda _: goal))
        # Without the car's observer there is nothing to clear it with.
        runtime.vehicle_soc = None
        assert not has_targets(runtime)
        vehicle = SimpleNamespace(async_set_target=AsyncMock())
        runtime.vehicle_soc = vehicle
        assert has_targets(runtime)
        # A guest charges: the selected car's saved target stays.
        control.guest_active = lambda: True
        assert not has_targets(runtime)
        await control.async_set_energy_goal(5)
        await buttons["clear_targets"].async_press()
        assert control.energy_goal.target_kwh == 0
        vehicle.async_set_target.assert_not_awaited()
        goal.target_percent = 0.0
        control.guest_active = lambda: False
        assert not has_targets(runtime)

    asyncio.run(run())
