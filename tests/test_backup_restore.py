"""Reinstall into an empty HA directory using only a backup of persisted state."""

import asyncio
import shutil

from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component

from custom_components.mennekes_amtron_rtu.const import (
    CONF_MEASUREMENT_INTERVAL_SECONDS,
)
from custom_components.mennekes_amtron_rtu.device.const import DOMAIN
from custom_components.mennekes_amtron_rtu.vehicle_phases import VehiclePhaseMemory
from custom_components.mennekes_amtron_rtu.vehicle_targets import VehicleTargetMemory
from tests.fakes import device_bank
from tests.test_home_assistant_smoke import SERIAL_NUMBER, _running_wallbox
from tests.test_serial_loopback import _virtual_serial_link


def test_reinstalled_integration_restores_configuration_and_vehicle_preferences(tmp_path, request):
    original = tmp_path / "original"
    restored = tmp_path / "restored"
    device, client = _virtual_serial_link(request)

    def entity_ids(hass, entry):
        return {entity.entity_id for entity in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)}

    async def save():
        async with _running_wallbox(original, device, device_bank()) as hass:
            flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
            flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {"next_step_id": "serial"})
            await hass.config_entries.flow.async_configure(flow["flow_id"], {
                "port": client, "device_id": 50, "baudrate": 57600, "frame": "8n2", "search": "off",
            })
            await hass.async_block_till_done()
            entry, = hass.config_entries.async_entries(DOMAIN)
            hass.config_entries.async_update_entry(entry, options={CONF_MEASUREMENT_INTERVAL_SECONDS: 60})
            await hass.async_block_till_done()
            for model, value in ((VehiclePhaseMemory, 1), (VehicleTargetMemory, 83)):
                memory = model(hass, entry.entry_id, SERIAL_NUMBER)
                memory.remember("car", value)
                await memory.async_save()
            ids = entity_ids(hass, entry)
            assert ids
            assert await hass.config_entries.async_unload(entry.entry_id)
            return entry.entry_id, ids

    async def verify():
        async with _running_wallbox(restored, device, device_bank()) as hass:
            assert await async_setup_component(hass, DOMAIN, {})
            await hass.async_block_till_done()
            entry, = hass.config_entries.async_entries(DOMAIN)
            assert (entry.entry_id, entry.unique_id) == (expected_id, SERIAL_NUMBER)
            assert entry.state is ConfigEntryState.LOADED
            assert hass.data[f"{DOMAIN}_embedded"][entry.entry_id].config.measurement_interval == 60
            assert entity_ids(hass, entry) == expected_ids
            for model, value in ((VehiclePhaseMemory, 1), (VehicleTargetMemory, 83)):
                memory = model(hass, entry.entry_id, SERIAL_NUMBER)
                await memory.async_load()
                assert memory.recall("car") == value
            assert await hass.config_entries.async_unload(entry.entry_id)

    expected_id, expected_ids = asyncio.run(save())
    shutil.copytree(original / "config/.storage", restored / "config/.storage")
    shutil.rmtree(original)
    asyncio.run(verify())
