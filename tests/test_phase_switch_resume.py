"""What a phase switch paused goes on, also after another switch or a short gap."""

from __future__ import annotations

import asyncio
from contextlib import suppress

import pytest

from custom_components.mennekes_amtron_rtu.device import registers as R
from custom_components.mennekes_amtron_rtu.device.client_errors import AmtronBusError
from custom_components.mennekes_amtron_rtu.device.decode import decode_register
from custom_components.mennekes_amtron_rtu.device.enums import CpState, EvseState
from custom_components.mennekes_amtron_rtu.device.errors import DeviceError
from tests import service_guest_fixture as runtime
from tests.fakes import put


class _Wallbox:
    """Closes its release with a pause while a car is plugged in, like the AMTRON."""

    def __init__(self, transport):
        self.bank, self.car = transport.bank, True
        self._write = transport._write
        transport._write = self.write
        self.settle()

    def current(self):
        address = R.CHARGING_CURRENT_EMS.address
        return decode_register(R.CHARGING_CURRENT_EMS, [self.bank[address], self.bank[address + 1]])

    def write(self, address, values, function):
        result = self._write(address, values, function)
        if address == R.CHARGING_CURRENT_EMS.address and self.car and 0 < self.current() < 6:
            self.bank[R.CHARGING_RELEASE.address] = 0
        self.settle()
        return result

    @property
    def charging(self):
        return self.car and self.current() >= 6 and self.bank[R.CHARGING_RELEASE.address] == 1

    def settle(self):
        put(self.bank, R.EVSE_STATE, (
            EvseState.IDLE if not self.car else EvseState.CHARGING if self.charging else EvseState.PRECONDITIONS_VALID
        ))
        put(self.bank, R.CP_STATE, CpState.A1 if not self.car else CpState.C2 if self.charging else CpState.B1)

    def plug(self, car):
        self.car = car
        self.settle()


@pytest.mark.parametrize(("steps", "phases", "charges"), [
    ([60, ("phases", 0)], 0, True),
    # Back before the first switch wrote its phases, its release still closed.
    ([("phases", 0)], 0, True),
    ([60, ("app", 1)], 1, True),
    ([("app", 1)], 1, True),
    ([60, ("phases", 0), 20, ("phases", 1), 20, ("phases", 0)], 0, True),
    ([60, ("phases", 0), 10, ("phases", 0)], 0, True),
    ([60, ("phases", 0), 10, ("pause", None)], 1, False),
    ([60, ("phases", 0), 10, ("release", False)], 1, False),
    ([60, ("phases", 0), "replug"], 0, False),
    ([("phases", 0), "replug"], 0, False),
])
def test_a_replaced_phase_switch_still_resumes_its_charge(tmp_path, steps, phases, charges):
    async def run():
        async with runtime.guest_service(tmp_path) as (service, transport, clock):
            control = service.control
            put(transport.bank, R.CHARGING_CURRENT_EMS, 16.0)
            put(transport.bank, R.CHARGING_RELEASE, 1)
            wallbox = _Wallbox(transport)
            clock[0] = 10000.0

            async def later(seconds):
                for _ in range(max(1, seconds // 10)):
                    clock[0] += min(10, seconds)
                    control._pending_changed.set()
                    for _ in range(4):
                        await asyncio.sleep(0.001)
                    await service.refresh()

            async def command(name, value):
                await service.command({
                    "command": "phases" if name == "app" else name,
                    "origin": "app" if name == "app" else "home_assistant",
                    **({} if value is None else {"value": value}),
                    "expected_serial_number": service.identity.serial_number,
                })

            await later(10)
            assert wallbox.charging
            await command("phases", 1)
            assert not wallbox.charging
            for step in steps:
                if step == "replug":
                    wallbox.plug(False)
                    await later(20)
                    wallbox.plug(True)
                    await later(20)
                elif isinstance(step, tuple):
                    await command(*step)
                else:
                    await later(step)
            await later(1500)
            assert wallbox.bank[R.REQUESTED_PHASES.address] == phases
            assert wallbox.charging is charges
            assert wallbox.current() == (16 if charges else 1)

    asyncio.run(run())


async def _gap(service, transport, clock, spec, seconds, meanwhile=lambda: None):
    control = service.control
    transport.read_exceptions[spec.address] = "error"
    for index in range(seconds // 5):
        if index == 1:
            meanwhile()
        clock[0] += 5
        control._pending_changed.set()
        for _ in range(4):
            await asyncio.sleep(0.001)
        with suppress(AmtronBusError, DeviceError):
            await service.refresh()
    transport.read_exceptions.clear()


@pytest.mark.parametrize("at", [0, 10, 100, 290])
@pytest.mark.parametrize(("gap", "charges"), [(5, True), (40, True), (90, False), ("replug", False), ("pause", False)])
def test_a_phase_switch_outlasts_a_short_gap_only(tmp_path, at, gap, charges):
    async def run():
        async with runtime.guest_service(tmp_path) as (service, transport, clock):
            put(transport.bank, R.CHARGING_CURRENT_EMS, 16.0)
            put(transport.bank, R.CHARGING_RELEASE, 1)
            wallbox = _Wallbox(transport)
            clock[0] = 10000.0

            async def command(name, **values):
                await service.command({
                    "command": name, **values, "origin": "home_assistant",
                    "expected_serial_number": service.identity.serial_number,
                })

            async def later(seconds):
                for _ in range(seconds // 10):
                    clock[0] += 10
                    service.control._pending_changed.set()
                    for _ in range(4):
                        await asyncio.sleep(0.001)
                    await service.refresh()

            await later(10)
            await command("phases", value=1)
            await later(at)
            seconds = gap if isinstance(gap, int) else 20
            await _gap(
                service, transport, clock, R.EVSE_STATE, seconds,
                (lambda: wallbox.plug(False)) if gap == "replug" else lambda: None,
            )
            if gap == "replug":
                await later(20)
                wallbox.plug(True)
            elif gap == "pause":
                await command("pause")
            await later(1500)
            assert wallbox.charging is charges
            if charges:
                assert wallbox.bank[R.REQUESTED_PHASES.address] == 1

    asyncio.run(run())


@pytest.mark.parametrize("spec", [R.REQUESTED_PHASES, R.CHARGING_RELEASE])
def test_a_status_lost_right_after_a_write_costs_no_resume(tmp_path, spec):
    async def run():
        async with runtime.guest_service(tmp_path) as (service, transport, clock):
            put(transport.bank, R.CHARGING_CURRENT_EMS, 16.0)
            put(transport.bank, R.CHARGING_RELEASE, 1)
            wallbox = _Wallbox(transport)
            clock[0] = 10000.0
            await service.refresh()
            write, lost = wallbox.write, []

            def losing(address, values, function):
                result = write(address, values, function)
                if address == spec.address and values == [1] and not lost:
                    lost.append(address)
                    transport.read_exceptions[R.EVSE_STATE.address] = "error"
                    transport.read_exceptions[R.CHARGING_RELEASE.address] = "error"
                return result

            transport._write = losing
            await service.command({
                "command": "phases", "value": 1, "origin": "home_assistant",
                "expected_serial_number": service.identity.serial_number,
            })
            for _ in range(60):
                clock[0] += 10
                service.control._pending_changed.set()
                for _ in range(4):
                    await asyncio.sleep(0.001)
                with suppress(AmtronBusError, DeviceError):
                    await service.refresh()
                if lost:
                    transport.read_exceptions.clear()
            assert lost
            assert wallbox.charging
            assert wallbox.current() == 16

    asyncio.run(run())
