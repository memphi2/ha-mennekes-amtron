"""Run the shipped PV blueprints as real Home Assistant automations."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from homeassistant.components.blueprint.errors import MissingInput
from homeassistant.components.blueprint.models import Blueprint, BlueprintInputs
from homeassistant.components.blueprint.schemas import BLUEPRINT_SCHEMA
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.setup import async_setup_component
from homeassistant.util.yaml import load_yaml_dict

from custom_components.mennekes_amtron_rtu.blueprint_installer import SOURCE_DIR
from tests.test_home_assistant_smoke import _boot


def _expand(name: str, inputs: dict) -> dict:
    path = SOURCE_DIR / name
    blueprint = Blueprint(
        load_yaml_dict(str(path)),
        expected_domain="automation",
        path=str(path),
        schema=BLUEPRINT_SCHEMA,
    )
    configured = BlueprintInputs(
        blueprint,
        {
            "alias": "PV test",
            "id": "pv_test",
            "use_blueprint": {"path": str(path), "input": inputs},
        },
    )
    configured.validate()
    return configured.async_substitute()


@pytest.mark.parametrize(
    ("pause", "power", "unit", "phases", "expected", "current"),
    [
        ("off", "6900", "W", "all_available", 10, "6"),
        ("off", "6.9", "kW", "all_available", 10, "6"),
        ("off", "2300", "W", "single_phase", 10, "6"),
        ("off", "9000", "W", "single_phase", 16, "6"),
        ("off", "-200", "W", "all_available", 6, "6"),
        ("on", "6900", "W", "all_available", None, "6"),
        ("unavailable", "6900", "W", "all_available", None, "6"),
        (None, "6900", "W", "all_available", None, "6"),
        ("off", "unavailable", "W", "all_available", None, "6"),
        ("off", "nan", "W", "all_available", None, "6"),
        ("off", "6900", "VA", "all_available", None, "6"),
        ("off", "6900", "W", "unknown", None, "6"),
        ("off", "6900", "W", "all_available", 10, "unknown"),
        ("off", "6900", "W", "all_available", None, "unavailable"),
        # A wallbox without phase switching has no Requested phases.
        ("off", "6900", "W", None, 10, "6"),
    ],
)
def test_current_blueprint_respects_pause_and_power_units(
    tmp_path: Path,
    pause: str | None,
    power: str,
    unit: str,
    phases: str | None,
    expected: float | None,
    current: str,
) -> None:
    async def run() -> None:
        hass = await _boot(tmp_path / "config")
        calls = []
        try:

            async def record(call):
                calls.append(call.data)

            hass.services.async_register("number", "set_value", record)
            hass.states.async_set("sensor.surplus", "0", {"unit_of_measurement": unit})
            hass.states.async_set("select.phases", "all_available", {"switched": phases})
            hass.states.async_set("binary_sensor.vehicle", "on")
            hass.states.async_set("number.current", current, {"max": 16})
            hass.states.async_set("switch.paused", pause or "off")
            inputs = {
                "surplus_power": "sensor.surplus",
                "vehicle_connected": "binary_sensor.vehicle",
                "charging_current": "number.current",
            }
            if phases is not None:
                inputs["switched_phases"] = "select.phases"
            if pause is not None:
                inputs["charging_paused"] = "switch.paused"
            else:
                with pytest.raises(MissingInput):
                    _expand("solar_surplus_charging.yaml", inputs)
                return
            config = _expand("solar_surplus_charging.yaml", inputs)
            assert await async_setup_component(
                hass, "automation", {"automation": [config]}
            )
            await hass.async_block_till_done()
            assert hass.states.get("automation.pv_test").state == "on"
            hass.states.async_set(
                "sensor.surplus", power, {"unit_of_measurement": unit}
            )
            await hass.async_block_till_done()
            assert [call["value"] for call in calls] == (
                [] if expected is None else [expected]
            )
        finally:
            await hass.async_stop()

    asyncio.run(asyncio.wait_for(run(), timeout=60))


def test_latest_surplus_replaces_a_command_that_is_still_running(tmp_path: Path) -> None:
    async def run() -> None:
        hass = await _boot(tmp_path / "config")
        started = asyncio.Event()
        updated = asyncio.Event()
        release = asyncio.Event()
        completed = []
        try:
            async def record(call):
                if call.data["value"] == 10:
                    started.set()
                    await release.wait()
                else:
                    updated.set()
                completed.append(call.data["value"])

            hass.services.async_register("number", "set_value", record)
            hass.states.async_set("sensor.surplus", "0", {"unit_of_measurement": "W"})
            hass.states.async_set("select.phases", "single_phase", {"switched": "single_phase"})
            hass.states.async_set("binary_sensor.vehicle", "on")
            hass.states.async_set("number.current", "6", {"max": 16})
            hass.states.async_set("switch.paused", "off")
            config = _expand("solar_surplus_charging.yaml", {
                "surplus_power": "sensor.surplus",
                "switched_phases": "select.phases",
                "vehicle_connected": "binary_sensor.vehicle",
                "charging_current": "number.current",
                "charging_paused": "switch.paused",
            })
            assert await async_setup_component(hass, "automation", {"automation": [config]})
            await hass.async_block_till_done()
            hass.states.async_set("sensor.surplus", "2300", {"unit_of_measurement": "W"})
            await asyncio.wait_for(started.wait(), 3)
            hass.states.async_set("sensor.surplus", "1380", {"unit_of_measurement": "W"})
            await asyncio.wait_for(updated.wait(), 3)
            release.set()
            await hass.async_block_till_done()
            assert completed == [6]
        finally:
            release.set()
            await hass.async_stop()

    asyncio.run(asyncio.wait_for(run(), 30))


@pytest.mark.parametrize(
    ("power", "unit", "paused", "expected"),
    [
        ("900", "W", "off", "turn_on"),
        ("0.9", "kW", "off", "turn_on"),
        ("2400", "W", "on", "turn_off"),
        ("2.4", "kW", "on", "turn_off"),
        ("900", "W", "on", None),
        ("2400", "W", "off", None),
        ("unavailable", "W", "off", None),
        ("nan", "W", "on", None),
        ("2400", "VA", "on", None),
        ("900", "W", "unavailable", None),
    ],
)
def test_pause_blueprint_converts_power_and_checks_switch(
    tmp_path: Path, power: str, unit: str, paused: str, expected: str | None
) -> None:
    async def run() -> None:
        hass = await _boot(tmp_path / "config")
        calls = []
        try:

            async def record(call):
                calls.append(call.service)

            for service in ("turn_on", "turn_off"):
                hass.services.async_register("switch", service, record)
            hass.states.async_set(
                "sensor.surplus",
                "1.5" if unit == "kW" else "1500",
                {"unit_of_measurement": unit},
            )
            hass.states.async_set("switch.paused", paused)
            config = _expand(
                "pause_and_resume_on_surplus.yaml",
                {
                    "surplus_power": "sensor.surplus",
                    "charging_paused": "switch.paused",
                    # Exercise threshold behavior without wall-clock delays;
                    # control-layer hysteresis is covered in test_control.py.
                    "hold_time": {"seconds": 0},
                },
            )
            assert await async_setup_component(
                hass, "automation", {"automation": [config]}
            )
            await hass.async_block_till_done()
            assert hass.states.get("automation.pv_test").state == "on"
            hass.states.async_set(
                "sensor.surplus", power, {"unit_of_measurement": unit}
            )
            await hass.async_block_till_done()
            assert calls == ([] if expected is None else [expected])
        finally:
            await hass.async_stop()

    asyncio.run(asyncio.wait_for(run(), timeout=60))


@pytest.mark.parametrize("occasion", ["start", "reload"])
@pytest.mark.parametrize(
    ("power", "unit", "paused", "expected"),
    [
        # Already past a threshold: a value that does not cross it again.
        ("5000", "W", "on", "turn_off"),
        ("0.15", "kW", "off", "turn_on"),
        ("150", "W", "on", None),
        ("5000", "W", "off", None),
        ("1500", "W", "on", None),
        ("1500", "W", "off", None),
        ("unavailable", "W", "on", None),
        ("150", "VA", "off", None),
    ],
)
def test_pause_blueprint_checks_once_after_a_start(
    tmp_path: Path, occasion: str, power: str, unit: str, paused: str, expected: str | None
) -> None:
    async def run() -> None:
        hass = await _boot(tmp_path / "config")
        calls = []
        try:

            async def record(call):
                calls.append(call.service)

            for service in ("turn_on", "turn_off"):
                hass.services.async_register("switch", service, record)
            hass.states.async_set("sensor.surplus", power, {"unit_of_measurement": unit})
            hass.states.async_set("switch.paused", paused)
            config = _expand(
                "pause_and_resume_on_surplus.yaml",
                {
                    "surplus_power": "sensor.surplus",
                    "charging_paused": "switch.paused",
                    "hold_time": {"seconds": 0},
                },
            )
            assert await async_setup_component(hass, "automation", {"automation": [config]})
            await hass.async_block_till_done()
            # Setting up past a threshold fires nothing by itself.
            assert calls == []
            hass.bus.async_fire(
                EVENT_HOMEASSISTANT_STARTED if occasion == "start" else "automation_reloaded"
            )
            await hass.async_block_till_done()
            # Saving any automation reloads them: a charge resumed by hand
            # must not be paused for it.
            assert calls == ([] if expected is None or occasion == "reload" else [expected])
        finally:
            await hass.async_stop()

    asyncio.run(asyncio.wait_for(run(), timeout=60))


@pytest.mark.parametrize(
    ("timeline", "checks"),
    [
        # Past the resume threshold for the whole hold time: resumes then.
        ([(0, "5000")], [(2.4, ["turn_off"])]),
        # Only crosses during the hold: no early resume, the ordinary
        # trigger resumes after its own full hold time.
        ([(0, "1500"), (0.8, "5000")], [(2.4, []), (3.4, ["turn_off"])]),
        # Dips during the hold: the check ends, the ordinary trigger holds anew.
        ([(0, "5000"), (0.5, "1500"), (1.0, "5000")], [(2.4, []), (3.4, ["turn_off"])]),
        ([(0, "5000"), (0.5, "unavailable")], [(2.4, [])]),
    ],
)
def test_the_start_check_needs_the_surplus_for_the_whole_hold_time(
    tmp_path: Path, timeline: list, checks: list
) -> None:
    async def run() -> None:
        hass = await _boot(tmp_path / "config")
        calls = []
        try:

            async def record(call):
                calls.append(call.service)

            for service in ("turn_on", "turn_off"):
                hass.services.async_register("switch", service, record)
            hass.states.async_set("sensor.surplus", timeline[0][1], {"unit_of_measurement": "W"})
            hass.states.async_set("switch.paused", "on")
            config = _expand(
                "pause_and_resume_on_surplus.yaml",
                {
                    "surplus_power": "sensor.surplus",
                    "charging_paused": "switch.paused",
                    "hold_time": {"seconds": 2},
                },
            )
            assert await async_setup_component(hass, "automation", {"automation": [config]})
            await hass.async_block_till_done()
            loop = asyncio.get_running_loop()
            started = loop.time()
            hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
            # Never wait until done: that would wait out the hold time.
            events = [(at, "value", value) for at, value in timeline[1:]]
            events += [(at, "check", expected) for at, expected in checks]
            for at, kind, payload in sorted(events, key=lambda event: event[0]):
                await asyncio.sleep(max(0.0, started + at - loop.time()))
                if kind == "value":
                    hass.states.async_set("sensor.surplus", payload, {"unit_of_measurement": "W"})
                else:
                    assert calls == payload, at
        finally:
            await hass.async_stop()

    asyncio.run(asyncio.wait_for(run(), timeout=60))


@pytest.mark.parametrize(
    (
        "event",
        "power",
        "unit",
        "pause_input",
        "blueprint_cap",
        "entity_cap",
        "expected",
    ),
    [
        ("resume", "2300", "W", True, 16, 16, 10),
        ("resume", "2.3", "kW", True, 16, 16, 10),
        ("resume", "2300", "W", True, 8, 16, 8),
        ("resume", "2300", "W", True, 16, 8, 8),
        ("resume", "unavailable", "W", True, 16, 16, None),
        ("resume", "2300", "W", False, 16, 16, None),
        ("connect", "2300", "W", True, 16, 16, 10),
        ("phase", "2300", "W", True, 16, 16, 10),
    ],
)
def test_current_blueprint_recalculates_with_a_stable_surplus(
    tmp_path: Path,
    event: str,
    power: str,
    unit: str,
    pause_input: bool,
    blueprint_cap: int,
    entity_cap: int,
    expected: float | None,
) -> None:
    """A budget ignored while paused/disconnected must apply on activation."""

    async def run() -> None:
        hass = await _boot(tmp_path / "config")
        calls = []
        try:

            async def record(call):
                calls.append(call.data["value"])

            hass.services.async_register("number", "set_value", record)
            hass.states.async_set("sensor.surplus", "0", {"unit_of_measurement": unit})
            hass.states.async_set(
                "select.phases", "single_phase",
                {"switched": "all_available" if event == "phase" else "single_phase"},
            )
            hass.states.async_set(
                "binary_sensor.vehicle", "off" if event == "connect" else "on"
            )
            hass.states.async_set("number.current", "16", {"max": entity_cap})
            hass.states.async_set("switch.paused", "on" if event == "resume" else "off")
            inputs = {
                "surplus_power": "sensor.surplus",
                "switched_phases": "select.phases",
                "vehicle_connected": "binary_sensor.vehicle",
                "charging_current": "number.current",
                "maximum_current": blueprint_cap,
            }
            if pause_input:
                inputs["charging_paused"] = "switch.paused"
            else:
                with pytest.raises(MissingInput):
                    _expand("solar_surplus_charging.yaml", inputs)
                return
            config = _expand("solar_surplus_charging.yaml", inputs)
            assert await async_setup_component(
                hass, "automation", {"automation": [config]}
            )
            await hass.async_block_till_done()
            assert hass.states.get("automation.pv_test").state == "on"
            hass.states.async_set(
                "sensor.surplus", power, {"unit_of_measurement": unit}
            )
            await hass.async_block_till_done()
            assert calls == ([6] if event == "phase" else [])
            calls.clear()
            entity, value, attributes = {
                "resume": ("switch.paused", "off", {}),
                "connect": ("binary_sensor.vehicle", "on", {}),
                "phase": ("select.phases", "single_phase", {"switched": "single_phase"}),
            }[event]
            # No further surplus update: only the wallbox state changes.
            hass.states.async_set(entity, value, attributes)
            await hass.async_block_till_done()
            assert calls == ([] if expected is None else [expected])
        finally:
            await hass.async_stop()

    asyncio.run(asyncio.wait_for(run(), timeout=60))
