"""A pause that ends after its car left must not keep the next car from charging."""

from __future__ import annotations

import asyncio

import pytest

from custom_components.mennekes_amtron_rtu.device import registers as R
from custom_components.mennekes_amtron_rtu.device.enums import CpState, EvseState
from custom_components.mennekes_amtron_rtu.device.service_store import IntentStore
from custom_components.mennekes_amtron_rtu.device.write_state import WriteState
from tests import service_guest_fixture as runtime
from tests.fakes import put
from tests.test_departure_planner import hand_over


def _car(bank, present):
    put(bank, R.EVSE_STATE, EvseState.PRECONDITIONS_VALID if present else EvseState.IDLE)
    put(bank, R.CP_STATE, CpState.B1 if present else CpState.A1)


@pytest.mark.parametrize("case", [
    "resumed", "plan", "energy_target", "restarted", "off_by_hand", "unplug_rule", "gate", "closed_before",
])
def test_the_release_a_pause_closed_is_open_for_the_next_car(tmp_path, case):
    async def run():
        async with runtime.guest_service(tmp_path) as (service, transport, clock):
            control, bank = service.control, transport.bank

            async def command(name, **values):
                clock[0] += 1000
                await service.command({
                    "command": name, **values, "origin": "home_assistant",
                    "expected_serial_number": service.identity.serial_number,
                })

            async def poll(seconds=1000):
                clock[0] += seconds
                await service.refresh()
                await service._close_release_after_unplug()
                await service.departure.tick()
                await service.refresh()

            service.departure._monotonic = lambda: clock[0]
            clock[0] = 10000.0
            put(bank, R.CHARGING_CURRENT_EMS, 16.0)
            put(bank, R.CHARGING_RELEASE, 1)
            _car(bank, case != "closed_before")
            await poll()
            if case == "unplug_rule":
                await command("unplug_release_config", value=True)
            if case == "gate":
                await command("plug_charge_config", value=True, policy="a" * 64)
            if case == "plan":
                await hand_over(service, hours=10)
                await service.departure.tick()
                assert service.departure.plan_paused
            elif case == "energy_target":
                await command("energy_goal", value=1)
                put(bank, R.ENERGY_TOTAL, control.energy_goal.baseline_kwh + 2)
                service._poller._slow_read_at = None
                await poll()
                if control.goal_controller._task is not None:
                    await control.goal_controller._task
                await poll()
            else:
                await command("pause")
            # The wallbox closes the release itself with the pause.
            put(bank, R.CHARGING_RELEASE, 0)
            await poll()
            assert control.pause_requested is True
            if case == "off_by_hand":
                await command("release", value=False)
            _car(bank, False)
            if case == "restarted":
                # The poll loop saves after every poll.
                await service.save_intent()
                saved = WriteState()
                assert IntentStore(service._store.path, service._store.identity).load(saved)
                assert saved.release_closed_by_pause
            await poll()
            await poll()
            if case not in ("plan", "energy_target", "unplug_rule"):
                await command("resume")
            await poll()
            assert control.pause_requested is False
            opened = case in ("resumed", "plan", "energy_target", "restarted")
            assert service.data.get("charging_release") == int(opened)
            assert service.data.get("charging_current_ems") >= 6
            if opened:
                assert control.write_state.release_closed_by_pause is False

    asyncio.run(run())


def test_the_saved_mark_is_optional_and_checked(tmp_path):
    store = IntentStore(tmp_path / "intent.json", "1")
    store.save(WriteState())
    assert b"release_closed_by_pause" not in store.path.read_bytes()
    store.save(WriteState(release_closed_by_pause=True))
    raw = store.path.read_bytes()
    state = WriteState()
    assert store.load(state)
    assert state.release_closed_by_pause
    store.path.write_bytes(raw.replace(b'"release_closed_by_pause": true', b'"release_closed_by_pause": 1'))
    assert not store.load(WriteState())
