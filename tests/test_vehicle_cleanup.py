"""Profile removal and learned-value resets across both service transports."""

import asyncio
from unittest.mock import patch

import pytest
from aiohttp.test_utils import TestServer
from homeassistant.exceptions import HomeAssistantError

from custom_components.mennekes_amtron_rtu.device.departure_model import CarModel
from custom_components.mennekes_amtron_rtu.device.departure_plan import DepartureInputs
from custom_components.mennekes_amtron_rtu.device.errors import DeviceError
from custom_components.mennekes_amtron_rtu.device.service_http import create_app
from custom_components.mennekes_amtron_rtu.service_control import ServiceControl
from custom_components.mennekes_amtron_rtu.vehicle_phases import (
    VehiclePhases,
    VehiclePhaseStore,
)
from custom_components.mennekes_amtron_rtu.vehicle_targets import (
    VehicleTargets,
    VehicleTargetStore,
)
from tests.fakes import FakeModbusClient, device_bank
from tests.test_departure_activation import planning_service
from tests.test_home_assistant_smoke import _boot
from tests.test_service_reauth import add_entry
from tests.test_soc_goal_ha_lifecycle import _entry
from tests.test_vehicle_profiles import A, B, profile_options

PENDING = "forget_vehicle_profiles"


@pytest.mark.parametrize("remote", [False, True])
@pytest.mark.parametrize("remove", [False, True])
def test_selective_profile_cleanup(tmp_path, remote, remove):
    async def run():
        service = await planning_service(tmp_path)
        hass = await _boot(tmp_path / "ha")
        try:
            async with TestServer(create_app(service)) as server:
                with patch(
                    "custom_components.mennekes_amtron_rtu.device.client.AsyncModbusSerialClient",
                    return_value=FakeModbusClient(device_bank()),
                ):
                    entry = (
                        await add_entry(hass, str(server.make_url("/")))
                        if remote
                        else await _entry(hass)
                    )
                    identity = entry.runtime_data.identity.serial_number
                    targets = VehicleTargetStore(hass, entry.entry_id, identity)
                    phases = VehiclePhaseStore(hass, entry.entry_id, identity)
                    await targets.async_save(
                        VehicleTargets({f"profile:{A}": 75, f"profile:{B}": 80})
                    )
                    await phases.async_save(VehiclePhases({A: 1, B: 3}))
                    if remote:
                        for key in (A, B):
                            service.departure.model.learn(
                                f"profile:{key}:source", CarModel(0.9)
                            )
                        await service.departure._save()
                    options = profile_options(active=None, provider="none")
                    if remove:
                        options["vehicle_profiles"].pop(A)
                    options[PENDING] = [A]
                    hass.config_entries.async_update_entry(entry, options=options)
                    await hass.async_block_till_done()
                    assert PENDING not in entry.options
                    assert (await phases.async_load()).phases == {B: 3}
                    expected = {f"profile:{B}": 80}
                    if not remove:
                        expected[f"profile:{A}"] = 75
                    assert (await targets.async_load()).targets == expected
                    if remote:
                        assert service.departure.model.cars == {
                            f"profile:{B}": CarModel(0.9)
                        }
                        assert [
                            row[0] for row in service.departure.store.load()["learned"]
                        ] == [f"profile:{B}"]
        finally:
            await hass.async_stop()
            await service.stop()

    asyncio.run(asyncio.wait_for(run(), 60))


def test_service_cleanup_validates_identity_and_retries_failed_storage(tmp_path):
    async def run():
        service = await planning_service(tmp_path)
        try:
            plan = service.departure
            plan.model.learn(f"profile:{A}:sensor.first", CarModel(0.9))
            plan.inputs = DepartureInputs(f"profile:{A}:sensor.first")
            plan.forecast = {"active": True}
            await plan._save()
            payload = {
                "command": "forget_profile",
                "profile_id": A,
                "expected_serial_number": service.identity.serial_number,
            }
            with pytest.raises(ValueError, match="invalid vehicle profile"):
                await service.command({**payload, "profile_id": ""})
            with pytest.raises(DeviceError):
                await service.command({**payload, "expected_serial_number": "other"})
            assert len(plan.model.cars) == 1
            with (
                patch.object(plan.store, "save", side_effect=OSError),
                pytest.raises(DeviceError),
            ):
                await service.command(payload)
            assert plan.storage_error
            await service.command(payload)
            assert plan.store.load()["learned"] == []
            assert not plan.storage_error
            assert plan.forecast is None
            assert plan.inputs.vehicle == f"profile:{A}:sensor.first"
            plan.ready = False
            with pytest.raises(DeviceError):
                await service.command(payload)
        finally:
            await service.stop()

    asyncio.run(run())


def test_cleanup_retries_on_next_setup_and_privacy_change_is_live(tmp_path):
    async def run():
        hass = await _boot(tmp_path / "ha")
        try:
            with patch(
                "custom_components.mennekes_amtron_rtu.device.client.AsyncModbusSerialClient",
                return_value=FakeModbusClient(device_bank()),
            ):
                entry = await _entry(hass)
                options = profile_options(active=None, provider="none")
                options[PENDING] = [A]
                with patch.object(
                    ServiceControl,
                    "async_forget_profile",
                    side_effect=HomeAssistantError,
                ):
                    hass.config_entries.async_update_entry(entry, options=options)
                    await hass.async_block_till_done()
                assert entry.options[PENDING] == [A]
                assert await hass.config_entries.async_reload(entry.entry_id)
                await hass.async_block_till_done()
                assert PENDING not in entry.options
                runtime = entry.runtime_data
                hass.config_entries.async_update_entry(
                    entry, options={**entry.options, "minimal_diagnostics": True}
                )
                await hass.async_block_till_done()
                assert entry.runtime_data is runtime
        finally:
            await hass.async_stop()

    asyncio.run(asyncio.wait_for(run(), 60))
