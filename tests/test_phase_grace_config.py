"""The active bus owner controls the vehicle's phase-switch grace period."""

from __future__ import annotations

import asyncio
import copy
from types import SimpleNamespace
from typing import Any

import probatio
import pytest
from aiohttp import ClientSession

from custom_components.mennekes_amtron_rtu.config_schemas import advanced_schema
from custom_components.mennekes_amtron_rtu.const import (
    CONF_MINIMAL_DIAGNOSTICS,
    CONF_PHASE_SWITCH_GRACE_SECONDS,
    CONF_RELEASE_OFF_ON_UNPLUG,
)
from custom_components.mennekes_amtron_rtu.device.client import MennekesModbusClient
from custom_components.mennekes_amtron_rtu.device.control import ControlOptions
from custom_components.mennekes_amtron_rtu.device.service_config import ServerConfig
from custom_components.mennekes_amtron_rtu.device.service_runtime import ModbusService
from custom_components.mennekes_amtron_rtu.embedded import embedded_config
from custom_components.mennekes_amtron_rtu.service_client import ServiceClient
from custom_components.mennekes_amtron_rtu.service_errors import ServiceConnectionError
from tests.fakes import FakeModbusClient, device_bank
from tests.ha_fakes import FakeConfigEntry
from tests.test_modbus_service import TOKEN, service_fixture
from tests.test_options_flow import Flow

SERVICE_OPTIONS = {"serial_port": "/dev/fake", "token": TOKEN}


@pytest.mark.parametrize("seconds", [0, 5, 13, 30])
def test_direct_options_store_whole_seconds_and_pass_them_to_control(seconds):
    async def run():
        entry = FakeConfigEntry()
        entry.runtime_data = SimpleNamespace(identity=SimpleNamespace(phase_options_hw=2))
        flow = Flow(entry)
        await flow.async_step_wallbox()
        form = await flow.async_step_wallbox_advanced()
        submitted = form["data_schema"]({CONF_PHASE_SWITCH_GRACE_SECONDS: float(seconds)})
        result = await flow.async_step_wallbox_advanced(submitted)
        stored = result["data"]
        assert type(stored[CONF_PHASE_SWITCH_GRACE_SECONDS]) is int
        entry = FakeConfigEntry(options=stored)
        assert embedded_config(entry).phase_switch_grace_seconds == seconds
        grace_field = next(
            marker for marker in advanced_schema(stored, phase_switch=True).schema
            if marker.schema == CONF_PHASE_SWITCH_GRACE_SECONDS
        )
        assert grace_field.default() == seconds

    asyncio.run(run())


def test_grace_defaults_to_five_seconds_in_direct_and_service_configuration():
    assert advanced_schema({}, phase_switch=True)({})[CONF_PHASE_SWITCH_GRACE_SECONDS] == 5
    assert embedded_config(FakeConfigEntry()).phase_switch_grace_seconds == 5
    assert ServerConfig.from_dict(SERVICE_OPTIONS).phase_switch_grace_seconds == 5


@pytest.mark.parametrize("value", [-1, 31, True, None, "5", float("nan"), float("inf")])
def test_core_rejects_invalid_grace_even_without_a_configuration_flow(value: Any):
    with pytest.raises(ValueError, match="phase_switch_grace_seconds"):
        ControlOptions(phase_switch_grace_seconds=value)


@pytest.mark.parametrize("value", [-1, 31, 1.5, True, None, "5", float("nan"), float("inf")])
def test_invalid_direct_grace_values_are_rejected(value: Any):
    with pytest.raises(probatio.Invalid):
        advanced_schema({}, phase_switch=True)({CONF_PHASE_SWITCH_GRACE_SECONDS: value})


@pytest.mark.parametrize("value", [-1, 31, 1.5, 5.0, True, None, "5", float("nan"), float("inf")])
def test_service_grace_requires_an_integer_within_range(value: Any):
    with pytest.raises(ValueError, match="phase_switch_grace_seconds"):
        ServerConfig.from_dict({**SERVICE_OPTIONS, "phase_switch_grace_seconds": value})


def test_service_entry_without_status_offers_privacy_and_unplug_rule():
    async def run():
        entry = FakeConfigEntry(
            data={"server_url": "http://service:8765"},
            options={CONF_PHASE_SWITCH_GRACE_SECONDS: 20},
        )
        flow = Flow(entry)
        form = await flow.async_step_wallbox()
        assert form["step_id"] == "wallbox_service"
        assert [marker.schema for marker in form["data_schema"].schema] == [
            CONF_MINIMAL_DIAGNOSTICS, CONF_RELEASE_OFF_ON_UNPLUG,
        ]
        result = await flow.async_step_wallbox_service({})
        assert result["data"] == {CONF_PHASE_SWITCH_GRACE_SECONDS: 20, CONF_RELEASE_OFF_ON_UNPLUG: False}

    asyncio.run(run())


@pytest.mark.parametrize("seconds", [0, 5, 13, 30])
def test_service_owns_grace_and_publishes_authoritative_configuration(tmp_path, seconds):
    async def run():
        config = ServerConfig.from_dict({
            **SERVICE_OPTIONS, "phase_switch_grace_seconds": seconds,
        })
        transport = FakeModbusClient(device_bank())
        client = MennekesModbusClient(config.connection, client_factory=lambda _: transport)
        service = ModbusService(config, tmp_path / "intent.json", client=client)
        try:
            await service._initialize()
            assert service.control.options.phase_switch_grace_seconds == seconds
            payload = service.snapshot()
            assert payload["control"]["phase_switch_grace_seconds"] == seconds
            async with ClientSession() as session:
                remote = ServiceClient(session, "http://service:8765", TOKEN)
                remote.apply_snapshot(payload)
                assert remote.connected
                payload["control"].pop("phase_switch_grace_seconds")
                remote.apply_snapshot(payload)
                assert remote.connected
        finally:
            await service.stop()

    asyncio.run(run())


@pytest.mark.parametrize("value", [-1, 31, 1.5, True, None, "5", float("nan"), float("inf")])
def test_malformed_optional_service_grace_invalidates_snapshot(tmp_path, value):
    async def run():
        service, _transport, _clock = await service_fixture(tmp_path)
        try:
            async with ClientSession() as session:
                remote = ServiceClient(session, "http://service:8765", TOKEN)
                remote.apply_snapshot(service.snapshot())
                payload = copy.deepcopy(service.snapshot())
                payload["control"]["phase_switch_grace_seconds"] = value
                with pytest.raises(ServiceConnectionError, match=r"control\.phase_switch_grace_seconds"):
                    remote.apply_snapshot(payload)
                assert not remote.connected
        finally:
            await service.stop()

    asyncio.run(run())


def test_preparatory_pause_defaults_on_for_every_bus_owner():
    assert ControlOptions().pause_before_phase_switch is True
    assert ServerConfig.from_dict(SERVICE_OPTIONS).pause_before_phase_switch is True
    assert embedded_config(FakeConfigEntry()).pause_before_phase_switch is True
    assert advanced_schema({}, phase_switch=True)({})["pause_before_phase_switch"] is True
    assert embedded_config(FakeConfigEntry(options={"pause_before_phase_switch": False})).pause_before_phase_switch is False


def test_wallbox_without_switching_has_no_phase_pause_option():
    async def run():
        flow = Flow(FakeConfigEntry())
        await flow.async_step_wallbox()
        form = await flow.async_step_wallbox_advanced()
        submitted = form["data_schema"]({})
        assert "pause_before_phase_switch" not in submitted
        result = await flow.async_step_wallbox_advanced(submitted)
        assert "pause_before_phase_switch" not in result["data"]

    asyncio.run(run())
