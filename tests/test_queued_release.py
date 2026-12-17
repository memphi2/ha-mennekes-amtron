"""A queued manual release that never runs leaves no permission behind."""
from __future__ import annotations

import asyncio

import pytest

from custom_components.mennekes_amtron_rtu.device.errors import DeviceError
from tests import service_guest_fixture as runtime
from tests.fakes import device_bank


@pytest.mark.parametrize("case", ["cancelled", "repeated", "failed", "executed", "released_before", "paused"])
def test_only_a_release_that_ran_or_still_counts_permits_charging(tmp_path, monkeypatch, case):
    async def run():
        async with runtime.guest_service(
            tmp_path, bank=device_bank(evse_state=2, charging_current=16),
        ) as (service, _transport, clock):
            control = service.control
            gate = control.write_state.plug_charge

            async def command(name, **values):
                await service.command({
                    "command": name, **values, "origin": "home_assistant",
                    "expected_serial_number": service.identity.serial_number,
                })
                await service.refresh()

            async def due():
                clock[0] += 1000
                control._pending_changed.set()
                for _ in range(10):
                    await asyncio.sleep(0.01)
                await service.refresh()

            clock[0] = 10000.0
            await command("plug_charge_config", value=True, policy="a" * 64)
            if case == "released_before":
                clock[0] += 1000
                await command("release", value=True)
                # The wallbox closed it meanwhile; the permission still counts.
                await control.writes.async_write(runtime.R.CHARGING_RELEASE, 0)
            control.write_state.mode_change_at = clock[0]
            clock[0] += 60
            await command("release", value=True)
            assert control.pending_action == "enable_charging"
            assert gate.manual
            if case == "repeated":
                await command("release", value=True)
            if case == "failed":
                async def refuse(*_args, **_kwargs):
                    raise DeviceError("write_rejected")
                monkeypatch.setattr(control.writes, "async_apply_release", refuse)
                await due()
                monkeypatch.undo()
            elif case == "executed":
                await due()
            elif case == "paused":
                await command("pause")
            else:
                await command("cancel_pending")
            assert control.pending_action is None
            permitted = case in ("executed", "released_before", "paused")
            assert gate.manual is permitted
            assert gate.blocked is not permitted
            if case != "paused":
                clock[0] += 1000
                await command("pause")
            clock[0] += 1000
            if permitted:
                await command("resume")
            else:
                try:
                    await command("resume")
                except DeviceError:
                    await service.refresh()
            assert service.data.get("charging_release") == int(permitted)

    asyncio.run(run())
