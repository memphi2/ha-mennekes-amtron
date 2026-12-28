"""A reached charge target takes over the pause that already holds the car."""

from __future__ import annotations

import asyncio
import time

import pytest

from custom_components.mennekes_amtron_rtu.device import registers as R
from custom_components.mennekes_amtron_rtu.device.enums import CpState, EvseState
from tests import service_guest_fixture as runtime
from tests.fakes import put
from tests.test_departure_planner import CAR, hand_over


@pytest.mark.parametrize("case", ["plan", "phase_switch", "by_hand"])
def test_the_next_car_is_not_left_paused_after_a_reached_target(tmp_path, case):
    async def run():
        async with runtime.guest_service(tmp_path) as (service, transport, clock):
            control, bank = service.control, transport.bank

            async def command(name, **values):
                await service.command({
                    "command": name, **values, "origin": "home_assistant",
                    "expected_serial_number": service.identity.serial_number,
                })

            async def later(seconds):
                clock[0] += seconds
                control._pending_changed.set()
                for _ in range(10):
                    await asyncio.sleep(0.005)
                await service.refresh()
                await service._close_release_after_unplug()
                await service.departure.tick()
                if service.soc_goal._task is not None:
                    await service.soc_goal._task

            def meter(kwh):
                put(bank, R.ENERGY_TOTAL, kwh)
                service.energy_sample = {"observed_at": time.time(), "value": kwh}
                service.energy_sample_at = time.monotonic()

            service.departure._monotonic = lambda: clock[0]
            clock[0] = 10000.0
            await command("set_current", value=16)
            clock[0] += 1000
            await hand_over(service, hours=2)
            meter(1234.5)
            await service.departure.tick()
            if case == "plan":
                # The energy metered since the last report reaches the target.
                clock[0] += 3600
                meter(1234.5 + 20.1)
                await service.departure.tick()
                assert service.departure.status == "estimated_reached"
            else:
                await command("departure_trip", deadline=None, source=None)
                await command("pause" if case == "by_hand" else "phases", **({} if case == "by_hand" else {"value": 1}))
            assert control.pause_owner == {
                "plan": "departure_plan", "phase_switch": "phase_switch", "by_hand": "manual",
            }[case]
            clock[0] += 10
            await command("soc_observation", source=CAR, soc=81.0, soc_age=0.0, maximum=None)
            await later(10)
            assert control.soc_goal.status == "reached"
            # While plugged in, the reached target holds the car.
            await later(1000)
            assert control.pause_requested is True
            put(bank, R.EVSE_STATE, EvseState.IDLE)
            put(bank, R.CP_STATE, CpState.A1)
            await later(1000)
            put(bank, R.EVSE_STATE, EvseState.EV_CONNECTED)
            put(bank, R.CP_STATE, CpState.B1)
            await later(1000)
            # What Home Assistant sends while the car is not confirmed.
            await command("soc_goal", value=80, source=CAR)
            await command("soc_stop_pause_end")
            await later(1000)
            assert control.pause_requested is (case == "by_hand")
            assert (runtime.current_writes(transport)[-1] < 6) is (case == "by_hand")

    asyncio.run(run())
