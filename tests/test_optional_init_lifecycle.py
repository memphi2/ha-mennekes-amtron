"""Real entry ownership cleans up failed timed setup."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError

from custom_components import mennekes_amtron_rtu as integration
from custom_components.mennekes_amtron_rtu import vehicle_lifecycle
from custom_components.mennekes_amtron_rtu.const import (
    CONF_CONTROL_MODE,
    CONTROL_MODE_MASTER,
)
from custom_components.mennekes_amtron_rtu.departure_const import (
    CONF_DEPARTURE_ENABLED,
)
from custom_components.mennekes_amtron_rtu.vehicle_soc_const import (
    CONF_VEHICLE_SOC_ENTITY,
)
from tests.fakes import FakeModbusClient, device_bank
from tests.ha_fakes import FakeConfigEntry, FakeHass, capture_timers, heartbeat_running
from tests.test_init import _patch_client, _patch_issues


@pytest.mark.parametrize("failure", ["departure", "departure_connection"])
def test_partial_departure_setup_stops_already_started_soc_and_heartbeat_owners(tmp_path, monkeypatch, failure):
    async def run():
        hass = FakeHass(str(tmp_path))
        entry = FakeConfigEntry(options={
            CONF_CONTROL_MODE: CONTROL_MODE_MASTER,
            CONF_VEHICLE_SOC_ENTITY: "sensor.car_soc",
            CONF_DEPARTURE_ENABLED: True,
        })
        transport = FakeModbusClient(device_bank())
        _patch_client(monkeypatch, transport)
        _patch_issues(monkeypatch)
        vehicle = Mock(async_start=AsyncMock(), async_stop=AsyncMock())
        departure_error = {"departure": ValueError("invalid saved trip"), "departure_connection": HomeAssistantError("service offline")}[failure]
        timed = Mock(async_start=AsyncMock(side_effect=departure_error), async_stop=AsyncMock())
        monkeypatch.setattr(vehicle_lifecycle, "VehicleSocObserver", lambda *_args, **_kwargs: vehicle)
        monkeypatch.setattr(vehicle_lifecycle, "DepartureObserver", lambda *_args: timed)
        timers = capture_timers(monkeypatch, integration.embedded)
        with pytest.raises(ConfigEntryNotReady) as caught:
            await integration.async_setup_entry(hass, entry)
        assert caught.value.translation_key == ("departure_state_invalid" if failure == "departure" else "departure_unavailable")
        vehicle.async_start.assert_awaited_once()
        vehicle.async_stop.assert_awaited_once()
        timed.async_start.assert_awaited_once()
        timed.async_stop.assert_awaited_once()
        runtime = entry.runtime_data
        assert not runtime.client.connected
        # The wallbox answered: the service keeps its heartbeat for the retry
        # and stops only when none comes.
        assert transport.close_calls == 0
        assert hass.data[f"{entry.domain}_embedded"]
        ((seconds, check, waiting),) = timers
        assert (seconds, waiting) == (30, True)
        # Home Assistant still plans its retry: the service stays.
        entry.state = ConfigEntryState.SETUP_RETRY
        timers.clear()
        await check(None)
        assert transport.close_calls == 0
        ((seconds, check, waiting),) = timers
        # No retry is coming any more.
        entry.state = ConfigEntryState.NOT_LOADED
        await check(None)
        assert not heartbeat_running(runtime.heartbeat)
        assert transport.close_calls == 1
        assert not hass.data[f"{entry.domain}_embedded"]

    asyncio.run(run())
