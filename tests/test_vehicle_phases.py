"""Each car's phases from its last charge plan its next late start."""

from __future__ import annotations

import asyncio
from unittest.mock import patch

import pytest

from custom_components.mennekes_amtron_rtu import vehicle_phases as m
from custom_components.mennekes_amtron_rtu.vehicle_profiles import (
    MAX_REMEMBERED_VEHICLES,
)
from tests.ha_fakes import FakeHass


def test_phases_are_remembered_per_car_and_bounded(tmp_path):
    async def run():
        memory = m.VehiclePhaseMemory(FakeHass(str(tmp_path)), "entry", "serial")
        await memory.async_load()
        assert memory.recall("a") is None
        assert memory.remember("a", 1)
        assert not memory.remember("a", 1)
        first = asyncio.create_task(memory.async_save())
        await asyncio.sleep(0)
        assert memory.remember("b", 3)
        await asyncio.gather(first, memory.async_save())
        reloaded = m.VehiclePhaseMemory(FakeHass(str(tmp_path)), "entry", "serial")
        await reloaded.async_load()
        assert (reloaded.recall("a"), reloaded.recall("b")) == (1, 3)
        for index in range(MAX_REMEMBERED_VEHICLES):
            memory.remember(str(index), 2)
        assert memory.recall("a") is None
        assert memory.recall(str(MAX_REMEMBERED_VEHICLES - 1)) == 2

    asyncio.run(run())


@pytest.mark.parametrize("raw", [
    None, {"phases": []}, {"phases": {"a": 4}}, {"phases": {"a": True}},
    {"phases": {"": 1}}, {"phases": {"x" * 65: 1}}, {"phases": {str(index): 1 for index in range(MAX_REMEMBERED_VEHICLES + 1)}},
])
def test_invalid_saved_phases_are_rejected(raw):
    with pytest.raises(ValueError, match="vehicle phases"):
        m.VehiclePhases.restore(raw)


def test_storage_problems_only_forget_the_phases(tmp_path, caplog):
    async def run():
        memory = m.VehiclePhaseMemory(FakeHass(str(tmp_path)), "entry", "serial")
        with patch.object(m.VehiclePhaseStore, "async_load", side_effect=ValueError("broken")):
            await memory.async_load()
            assert memory.recall("a") is None
        with patch.object(m.VehiclePhaseStore, "async_save", side_effect=OSError("full")):
            assert memory.remember("a", 1)
            await memory.async_save()
        assert "Vehicle: ignoring saved phases (ValueError)" in caplog.text
        assert "broken" not in caplog.text
        assert "Vehicle: phases not saved" in caplog.text

    asyncio.run(run())
