"""A planner's current is its own: it never becomes the one a resume returns to."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.mennekes_amtron_rtu.device import registers as R
from custom_components.mennekes_amtron_rtu.device.client import (
    MennekesModbusClient,
    SerialConfig,
)
from custom_components.mennekes_amtron_rtu.device.client_errors import (
    AmtronProtocolError,
)
from custom_components.mennekes_amtron_rtu.device.service_config import ServerConfig
from custom_components.mennekes_amtron_rtu.device.service_runtime import ModbusService
from tests import service_guest_fixture as runtime
from tests.fakes import FakeModbusClient, device_bank, put
from tests.test_departure_planner import hand_over


@asynccontextmanager
async def svc(tmp_path, cap):
    transport = FakeModbusClient(device_bank(evse_state=2, charging_current=8))
    clock = [1000.0]
    client = MennekesModbusClient(
        SerialConfig("/dev/fake"),
        client_factory=lambda _: transport,
        monotonic=lambda: clock[0],
    )
    service = ModbusService(
        ServerConfig(client.config, runtime.TOKEN, read_only=False, current_cap=cap),
        tmp_path / "intent.json",
        client=client,
    )
    try:
        await service._initialize()
        await service.heartbeat.async_stop()
        transport.writes.clear()
        service.control._monotonic = lambda: clock[0]
        yield service, transport, clock
    finally:
        await service.stop()


async def plan_current(service, value=16.0):
    """Write a current as the plan does.

    The plan's full current is the chosen one; near the end of a trip it sets
    its own, which must never replace the chosen one.
    """
    await service.planner._apply_departure(value, datetime.now(UTC) + timedelta(hours=2))


async def withdraw(service):
    await service.command(
        {
            "command": "departure_trip",
            "deadline": None,
            "source": None,
            "withdraw": True,
            "expected_serial_number": service.identity.serial_number,
        }
    )


@pytest.mark.parametrize("cap", [16, 13.2])
def test_a_pause_after_the_plan_returns_to_the_chosen_current(tmp_path, cap):
    async def run():
        async with svc(tmp_path, cap) as (service, transport, clock):
            serial = service.identity.serial_number
            chosen = service.control.charging_setpoint
            await hand_over(service, hours=2)
            await plan_current(service)
            assert runtime.current_writes(transport)[-1] == pytest.approx(cap)
            assert service.control.charging_setpoint == chosen
            await withdraw(service)
            clock[0] += 1000
            await service.departure.tick()
            await service.refresh()
            await service.command(
                {"command": "pause", "expected_serial_number": serial}
            )
            clock[0] += 1000
            await service.command(
                {"command": "resume", "expected_serial_number": serial}
            )
            assert runtime.current_writes(transport)[-1] == chosen

    asyncio.run(run())


def test_lowering_a_plans_current_to_the_cap_keeps_the_chosen_one(tmp_path):
    async def run():
        async with svc(tmp_path, 16) as (service, transport, clock):
            control = service.control
            chosen = control.charging_setpoint
            await hand_over(service, hours=2)
            await plan_current(service)
            assert runtime.current_writes(transport)[-1] == 16
            clock[0] += 1000
            await service.refresh()
            await control.async_set_limits(replace(control.options, current_cap=12.0))
            assert await control.async_enforce_current_cap()
            assert runtime.current_writes(transport)[-1] == 12
            assert control.charging_setpoint == chosen

    asyncio.run(run())


def test_an_error_recovery_during_a_plan_keeps_both_currents(tmp_path):
    async def run():
        async with svc(tmp_path, 16) as (service, transport, clock):
            control = service.control
            chosen = control.charging_setpoint
            await hand_over(service, hours=2)
            await plan_current(service)
            assert runtime.current_writes(transport)[-1] == 16
            clock[0] += 1000
            runtime.put(transport.bank, R.ERROR_CODE, 200)
            await service.refresh()
            assert await control.async_recover_from_error()
            # The plan's current is reasserted, the chosen one is kept.
            assert runtime.current_writes(transport)[-1] == 16
            assert control.charging_setpoint == chosen

    asyncio.run(run())


def test_a_current_set_by_hand_during_a_plan_is_the_chosen_one(tmp_path):
    async def run():
        async with svc(tmp_path, 16) as (service, _transport, clock):
            serial = service.identity.serial_number
            await hand_over(service, hours=2)
            await plan_current(service)
            assert service.control.writes.line_planned
            clock[0] += 1000
            await service.command({"command": "set_current", "value": 10, "expected_serial_number": serial})
            assert not service.control.writes.line_planned
            assert service.control.charging_setpoint == 10

    asyncio.run(run())


def test_a_cap_that_has_to_wait_keeps_the_chosen_current_too(tmp_path):
    async def run():
        async with svc(tmp_path, 16) as (service, transport, clock):
            control = service.control
            chosen = control.charging_setpoint
            await hand_over(service, hours=2)
            await plan_current(service)
            assert runtime.current_writes(transport)[-1] == 16
            await service.refresh()
            await control.async_set_limits(replace(control.options, current_cap=12.0))
            # Inside the interval between two current writes the cap waits.
            await control.async_enforce_current_cap()
            assert control._pending is not None
            assert control.charging_setpoint == chosen
            clock[0] += 10
            control._pending_due = 0
            control._pending_changed.set()
            for _ in range(50):
                await asyncio.sleep(0.01)
                if control._pending is None:
                    break
            assert runtime.current_writes(transport)[-1] == 12
            assert control.charging_setpoint == chosen

    asyncio.run(run())


@pytest.mark.parametrize("chosen", [16, 0])
def test_a_restart_keeps_the_chosen_current_apart_from_the_plans(tmp_path, chosen):
    async def run():
        async with runtime.guest_service(tmp_path) as (service, transport, clock):
            serial = service.identity.serial_number
            await service.command({
                "command": "set_current", "value": chosen, "expected_serial_number": serial,
                # 0: no limit, the maximum.
                **({"allow_unlimited": True} if not chosen else {}),
            })
            clock[0] += 1000
            await hand_over(service, hours=2)
            await plan_current(service, 8.0)
            assert runtime.current_writes(transport)[-1] == 8
            bank = transport.bank
        # Whose current is on the line is not saved; it differs from the choice.
        async with runtime.guest_service(tmp_path, bank=bank) as (service, transport, clock):
            serial = service.identity.serial_number
            assert service.control.writes.line_planned
            clock[0] += 1000
            await service.command({"command": "pause", "expected_serial_number": serial})
            assert service.control.charging_setpoint == chosen
            assert service.control.chosen_charging_current == 16
            clock[0] += 1000
            await service.command({"command": "resume", "expected_serial_number": serial})
            # 0 lets the wallbox take its own maximum.
            assert runtime.current_writes(transport)[-1] == chosen
            clock[0] += 1000
            await service.command({"command": "pause", "expected_serial_number": serial})
            bank = transport.bank
        # A pause on the line is nobody's current.
        async with runtime.guest_service(tmp_path, bank=bank) as (service, _transport, _clock):
            assert not service.control.writes.line_planned
            assert service.control.charging_setpoint == chosen

    asyncio.run(run())


@pytest.mark.parametrize("order", ["pause_first", "clear_first", "untouched"])
def test_a_pause_by_hand_outlives_the_plan(tmp_path, order):
    async def run():
        async with runtime.guest_service(tmp_path) as (service, transport, clock):
            serial = service.identity.serial_number

            async def command(name, **values):
                await service.command({
                    "command": name, **values, "origin": "home_assistant", "expected_serial_number": serial,
                })

            async def later(seconds):
                clock[0] += seconds
                service.control._pending_changed.set()
                for _ in range(5):
                    await asyncio.sleep(0.01)
                await service.refresh()
                await service.departure.tick()

            service.departure._monotonic = lambda: clock[0]
            clock[0] = 10000.0
            await hand_over(service, hours=10)
            await service.departure.tick()
            assert service.departure.plan_paused
            # Within the waiting interval: the plan's resume is only queued.
            await later(60)
            if order == "pause_first":
                await command("pause")
                await later(5)
            await command("departure_trip", deadline=None, source=None)
            await later(5)
            if order == "clear_first":
                await command("pause")
            for _ in range(4):
                await later(400)
            paused = order != "untouched"
            assert service.control.pause_requested is paused
            assert (runtime.current_writes(transport)[-1] < 6) is paused
            assert not service.departure.plan_paused

    asyncio.run(run())


@pytest.mark.parametrize("order", ["new_time", "resumed_by_hand", "no_new_time"])
def test_a_new_time_keeps_the_pause_whose_end_still_waits(tmp_path, order):
    async def run():
        async with runtime.guest_service(tmp_path) as (service, transport, clock):
            serial = service.identity.serial_number

            async def command(name, **values):
                await service.command({
                    "command": name, **values, "origin": "home_assistant", "expected_serial_number": serial,
                })

            async def later(seconds):
                clock[0] += seconds
                service.control._pending_changed.set()
                for _ in range(5):
                    await asyncio.sleep(0.01)
                await service.refresh()
                await service.departure.tick()

            service.departure._monotonic = lambda: clock[0]
            clock[0] = 10000.0
            await hand_over(service, hours=10)
            await service.departure.tick()
            paused = len(runtime.current_writes(transport))
            await later(60)
            await command("departure_trip", deadline=None, source=None)
            await later(5)
            assert service.control.pending_action == "resume"
            if order == "resumed_by_hand":
                await command("resume")
            if order != "no_new_time":
                deadline = datetime.now(UTC) + timedelta(hours=11)
                await command("departure_trip", deadline=deadline.isoformat(), source=None)
                await later(5)
            assert service.control.pending_action == (None if order == "new_time" else "resume")
            for _ in range(5):
                await later(60)
            started = [value for value in runtime.current_writes(transport)[paused:] if value >= 6]
            assert bool(started) is (order != "new_time")
            if order == "new_time":
                assert service.departure.status == "paused_until_start"
                assert service.departure.plan_paused
                # The pause is still the plan's to end.
                await command("departure_trip", deadline=None, source=None)
                await later(400)
                assert runtime.current_writes(transport)[-1] >= 6

    asyncio.run(run())


async def _start_without_the_current(tmp_path, bank, lost):
    """Start the service while the first poll cannot read the current, nor maybe the register itself."""
    transport = FakeModbusClient(bank)
    for address in (0x0300, R.CHARGING_CURRENT_EMS.address)[: {"block": 1, "register_too": 2}[lost]]:
        transport.read_exceptions[address] = AmtronProtocolError("garbled reply")
    clock = [1000.0]
    client = MennekesModbusClient(
        SerialConfig("/dev/fake"), client_factory=lambda _: transport, monotonic=lambda: clock[0],
    )
    service = ModbusService(
        ServerConfig(client.config, runtime.TOKEN, read_only=False, current_cap=16),
        tmp_path / "intent.json", client=client,
    )
    await service._initialize()
    await service.heartbeat.async_stop()
    transport.read_exceptions.clear()
    transport.writes.clear()
    service.control._monotonic = lambda: clock[0]
    return service, transport, clock


@pytest.mark.parametrize("lost", ["block", "register_too"])
def test_a_start_that_cannot_read_the_current_keeps_the_choice(tmp_path, lost):
    async def run():
        async with runtime.guest_service(tmp_path) as (service, transport, clock):
            serial = service.identity.serial_number
            await service.command({"command": "set_current", "value": 16, "expected_serial_number": serial})
            clock[0] += 1000
            await hand_over(service, hours=2)
            await plan_current(service, 8.0)
            bank = transport.bank
        service, transport, clock = await _start_without_the_current(tmp_path, bank, lost)
        try:
            serial = service.identity.serial_number
            clock[0] += 10
            await service.refresh()
            clock[0] += 1000
            # The plan's 8 A, read only now, does not become the choice.
            await service.command({"command": "pause", "expected_serial_number": serial})
            assert service.control.charging_setpoint == 16
            assert service.control.chosen_charging_current == 16
        finally:
            await service.stop()

    asyncio.run(run())


@pytest.mark.parametrize("lost", ["block", "register_too"])
def test_a_start_that_cannot_read_the_current_resumes_a_pause_at_the_least(tmp_path, lost):
    async def run():
        bank = device_bank(evse_state=2, charging_current=8)
        put(bank, R.CHARGING_CURRENT_EMS, 1.0)
        service, transport, clock = await _start_without_the_current(tmp_path, bank, lost)
        try:
            assert service.control.charging_setpoint == 6
            clock[0] += 1000
            await service.command({"command": "resume", "expected_serial_number": service.identity.serial_number})
            assert runtime.current_writes(transport)[-1] == 6
        finally:
            await service.stop()

    asyncio.run(run())


@pytest.mark.parametrize("ending", ["withdrawn", "cleared"])
def test_the_chosen_current_returns_once_the_plan_no_longer_applies(tmp_path, ending):
    async def run():
        async with svc(tmp_path, 16) as (service, transport, clock):
            serial = service.identity.serial_number
            chosen = service.control.charging_setpoint
            await hand_over(service, hours=2)
            # The plan finishes at 6 A, then ends without pausing the car.
            await plan_current(service, 6.0)
            assert runtime.current_writes(transport)[-1] == 6
            clock[0] += 1000
            await service.refresh()
            if ending == "withdrawn":
                await withdraw(service)
            else:
                await service.command({
                    "command": "departure_trip", "deadline": None, "source": None,
                    "expected_serial_number": serial,
                })
            await service.departure.tick()
            # The next charge without a trip gets the chosen current, not 6 A.
            assert runtime.current_writes(transport)[-1] == chosen
            assert not service.control.writes.line_planned
            assert service.control.charging_setpoint == chosen
            writes = len(runtime.current_writes(transport))
            await service.departure.tick()
            assert len(runtime.current_writes(transport)) == writes

    asyncio.run(run())



@pytest.mark.parametrize(("chosen", "expected"), [(None, 13.0), (0.0, 0.0), (20.0, 13.0)])
def test_the_returned_current_follows_the_choice_within_the_cap(tmp_path, chosen, expected):
    async def run():
        async with svc(tmp_path, 13) as (service, transport, clock):
            await hand_over(service, hours=2)
            await plan_current(service, 6.0)
            clock[0] += 1000
            await service.refresh()
            # No choice: the maximum; no limit: none; above the cap: the cap.
            service.control.charging_setpoint = chosen
            await withdraw(service)
            await service.departure.tick()
            assert runtime.current_writes(transport)[-1] == expected

    asyncio.run(run())

def test_a_current_or_pause_set_after_the_plan_is_left_alone(tmp_path):
    async def run():
        async with svc(tmp_path, 16) as (service, transport, clock):
            serial = service.identity.serial_number
            await hand_over(service, hours=2)
            await plan_current(service, 6.0)
            clock[0] += 1000
            await service.refresh()
            await service.command({"command": "pause", "expected_serial_number": serial})
            paused = runtime.current_writes(transport)
            assert paused[-1] < 6
            await withdraw(service)
            await service.departure.tick()
            await service.control.async_end_plan_current()
            # The pause holds; its resume returns to the chosen current.
            assert runtime.current_writes(transport) == paused
            clock[0] += 1000
            await service.command({"command": "resume", "expected_serial_number": serial})
            assert runtime.current_writes(transport)[-1] == service.control.charging_setpoint
            # A current set by hand is the chosen one: nothing to give back.
            clock[0] += 1000
            await service.command({"command": "set_current", "value": 10, "expected_serial_number": serial})
            await service.control.async_end_plan_current()
            assert runtime.current_writes(transport)[-1] == 10

    asyncio.run(run())
