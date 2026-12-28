"""A restart must retain a limit, and corruption must not silently remove it."""

from __future__ import annotations

import asyncio
import json
import threading
from pathlib import Path

import atomicwrites
import pytest
from homeassistant.const import EVENT_HOMEASSISTANT_FINAL_WRITE
from homeassistant.core import CoreState
from homeassistant.helpers.storage import Store
from homeassistant.util.file import WriteError

from custom_components.mennekes_amtron_rtu import model_store
from custom_components.mennekes_amtron_rtu.device.const import DOMAIN
from custom_components.mennekes_amtron_rtu.device.energy_goal import EnergyGoal
from custom_components.mennekes_amtron_rtu.device.persistence import (
    StorageCommitUncertainError,
)
from custom_components.mennekes_amtron_rtu.device.soc_goal import SocGoal
from tests.ha_fakes import FakeHass
from tests.test_home_assistant_smoke import _boot


def energy_store(hass, identity: str = "wallbox") -> model_store.ModelStore[EnergyGoal]:
    return model_store.ModelStore(hass, "entry", identity, kind="energy_goal", model=EnergyGoal)


def soc_store(hass, identity: str = "wallbox") -> model_store.ModelStore[SocGoal]:
    return model_store.ModelStore(hass, "entry", identity, kind="soc_goal", model=SocGoal)


def store_at(path: Path, identity: str = "wallbox") -> model_store.ModelStore[EnergyGoal]:
    hass = FakeHass(str(path))
    hass.state = CoreState.running
    hass.async_add_executor_job = asyncio.to_thread
    return energy_store(hass, identity)


def test_load_restores_once_off_the_event_loop(tmp_path, monkeypatch):
    async def run():
        store = store_at(tmp_path)
        await store.async_save(EnergyGoal())
        restore = EnergyGoal.restore
        calls = []

        def observed(raw):
            calls.append(threading.get_ident())
            return restore(raw)

        monkeypatch.setattr(EnergyGoal, "restore", staticmethod(observed))
        await store.async_load()
        assert len(calls) == 1
        assert calls[0] != threading.get_ident()

    asyncio.run(run())


def test_goal_survives_restart_without_saving_normal_progress(tmp_path):
    async def run():
        store = store_at(tmp_path)
        goal = await store.async_load()
        assert goal.status == "disabled"
        goal.set_target(12, 1200)
        await store.async_save(goal)
        path = store.path
        original = await asyncio.to_thread(path.read_bytes)
        mtime = (await asyncio.to_thread(path.stat)).st_mtime_ns
        assert goal.observe(1206) is False
        await store.async_save(goal)
        assert await asyncio.to_thread(path.read_bytes) == original
        assert (await asyncio.to_thread(path.stat)).st_mtime_ns == mtime
        restarted = store_at(tmp_path)
        restored = await restarted.async_load()
        assert restored.snapshot() == goal.snapshot()
        assert restored.observe(1212)
        await restarted.async_save(restored)
        assert (await store_at(tmp_path).async_load()).stop_requested
        await restarted.async_remove()
        await restarted.async_remove()
        assert not await asyncio.to_thread(path.exists)

    asyncio.run(run())


@pytest.mark.parametrize("raw", [
    "{broken", "[]", "null", " " * 32769,
    '{"version":true,"data":{}}', '{"version":2,"data":{}}',
    '{"version":1,"minor_version":true,"data":{}}',
    '{"version":1,"minor_version":2,"data":{}}',
    '{"version":1,"key":"other","data":{}}',
    '{"version":1,"data":null}',
    '{"version":1,"data":{"identity":"another","goal":{}}}',
    '{"version":1,"data":{"identity":"wallbox","goal":{}}}',
])
def test_invalid_goal_is_retained_and_blocks_loading(tmp_path, raw):
    async def run():
        store = store_at(tmp_path)
        path = store.path
        path.parent.mkdir(parents=True)
        await asyncio.to_thread(path.write_text, raw)
        with pytest.raises(ValueError, match=r"energy goal|saved energy"):
            await store.async_load()
        assert await asyncio.to_thread(path.read_text) == raw
        assert not list(path.parent.glob("*.corrupt*"))

    asyncio.run(run())


def test_reloading_reads_and_validates_the_current_file(tmp_path):
    async def run():
        store = store_at(tmp_path)
        goal = EnergyGoal()
        goal.set_target(1, 100)
        await store.async_save(goal)
        payload = json.loads(await asyncio.to_thread(store.path.read_text))
        payload["data"]["identity"] = "other"
        await asyncio.to_thread(store.path.write_text, json.dumps(payload))
        with pytest.raises(ValueError, match="does not match"):
            await store.async_load()

    asyncio.run(run())


@pytest.mark.parametrize("failure", ["file_sync", "directory_sync"])
def test_atomic_sync_failure_classifies_visible_state_and_invalidates_cache(tmp_path, monkeypatch, failure):
    async def run():
        store = store_at(tmp_path)
        original, candidate = EnergyGoal(), EnergyGoal()
        original.set_target(1, 100)
        candidate.set_target(2, 100)
        await store.async_save(original)

        def fail(*_args):
            raise OSError("injected fsync failure")

        with monkeypatch.context() as scope:
            scope.setattr(atomicwrites, "_proper_fsync" if failure == "file_sync" else "_sync_directory", fail)
            expected = OSError if failure == "file_sync" else StorageCommitUncertainError
            with pytest.raises(expected) as error:
                await store.async_save(candidate)
            assert isinstance(error.value, StorageCommitUncertainError) is (failure == "directory_sync")
        visible = await store_at(tmp_path).async_load()
        assert visible.snapshot() == (original if failure == "file_sync" else candidate).snapshot()
        assert (await store.async_load()).snapshot() == visible.snapshot()
        assert store._last is None
        # After an uncertain replacement, saving the previously cached model
        # must actually rewrite the file rather than skip it as unchanged.
        await store.async_save(original)
        assert (await store_at(tmp_path).async_load()).snapshot() == original.snapshot()

    asyncio.run(run())


def test_cancel_during_failed_write_readback_still_classifies_commit(tmp_path, monkeypatch):
    async def run():
        store = store_at(tmp_path)
        goal = EnergyGoal()
        goal.set_target(1, 100)
        started, release = threading.Event(), threading.Event()
        read = store._validate_file

        def fail(_directory):
            raise OSError("directory sync")

        def delayed_read():
            started.set()
            assert release.wait(5)
            return read()

        monkeypatch.setattr(atomicwrites, "_sync_directory", fail)
        monkeypatch.setattr(store, "_validate_file", delayed_read)
        task = asyncio.create_task(store.async_save(goal))
        try:
            assert await asyncio.to_thread(started.wait, 5)
            task.cancel()
            await asyncio.sleep(0)
            task.cancel()
        finally:
            release.set()
        with pytest.raises(StorageCommitUncertainError):
            await task
        assert (await store_at(tmp_path).async_load()).snapshot() == goal.snapshot()

    asyncio.run(run())


def test_cancel_during_save_finishes_the_atomic_write(tmp_path, monkeypatch):
    async def run():
        store = store_at(tmp_path)
        goal = EnergyGoal()
        goal.set_target(1, 100)
        started, release = threading.Event(), threading.Event()
        real_write = model_store.write_utf8_file_atomic

        def delayed(*args, **kwargs):
            started.set()
            assert release.wait(5)
            real_write(*args, **kwargs)

        monkeypatch.setattr(model_store, "write_utf8_file_atomic", delayed)
        task = asyncio.create_task(store.async_save(goal))
        try:
            assert await asyncio.to_thread(started.wait, 5)
            task.cancel()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        data = json.loads(await asyncio.to_thread(store.path.read_text))["data"]
        assert data["goal"] == goal.snapshot()
        assert store._last == data

    asyncio.run(run())


def test_repeated_cancel_cannot_reorder_atomic_goal_writes(tmp_path, monkeypatch):
    async def run():
        store = store_at(tmp_path)
        first, second = EnergyGoal(), EnergyGoal()
        first.set_target(1, 100)
        second.set_target(2, 100)
        started, next_started, release = threading.Event(), threading.Event(), threading.Event()
        real_write = model_store.write_utf8_file_atomic

        def delayed(path, contents, **kwargs):
            target = json.loads(contents)["data"]["goal"]["target_kwh"]
            if target == 1:
                started.set()
                assert release.wait(5)
            else:
                next_started.set()
            real_write(path, contents, **kwargs)

        monkeypatch.setattr(model_store, "write_utf8_file_atomic", delayed)
        saving = asyncio.create_task(store.async_save(first))
        following = None
        try:
            assert await asyncio.to_thread(started.wait, 5)
            saving.cancel()
            await asyncio.sleep(0)
            saving.cancel()
            await asyncio.sleep(0)
            following = asyncio.create_task(store.async_save(second))
            started_early = await asyncio.to_thread(next_started.wait, 0.2)
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await saving
        assert following is not None
        await following
        assert not started_early
        assert (await store_at(tmp_path).async_load()).target_kwh == 2

    asyncio.run(run())


@pytest.mark.parametrize("cancel_count", [1, 2])
def test_cancelled_removal_cannot_delete_a_later_save(tmp_path, monkeypatch, cancel_count):
    async def run():
        store = store_at(tmp_path)
        goal = EnergyGoal()
        goal.set_target(1, 100)
        await store.async_save(goal)
        started, release = threading.Event(), threading.Event()
        real_unlink = Path.unlink

        def delayed(path, *args, **kwargs):
            if path == store.path:
                started.set()
                assert release.wait(5)
            return real_unlink(path, *args, **kwargs)

        monkeypatch.setattr(Path, "unlink", delayed)
        removing = asyncio.create_task(store.async_remove())
        following = None
        try:
            assert await asyncio.to_thread(started.wait, 5)
            for _ in range(cancel_count):
                removing.cancel()
                await asyncio.sleep(0)
            following = asyncio.create_task(store.async_save(goal))
            await asyncio.sleep(0)
            started_early = following.done()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await removing
        assert following is not None
        await following
        assert not started_early
        assert (await store_at(tmp_path).async_load()).target_kwh == 1

    asyncio.run(run())


@pytest.mark.parametrize("error", [WriteError("disk full"), OSError("read-only filesystem")])
def test_failed_atomic_save_keeps_previous_goal_and_propagates(tmp_path, monkeypatch, error):
    async def run():
        store = store_at(tmp_path)
        goal = EnergyGoal()
        goal.set_target(1, 100)
        await store.async_save(goal)
        previous = await asyncio.to_thread(store.path.read_bytes)

        def fail(*args, **kwargs):
            raise error

        monkeypatch.setattr(model_store, "write_utf8_file_atomic", fail)
        goal.set_target(0)
        with pytest.raises(OSError, match=r"persisted|read-only filesystem"):
            await store.async_save(goal)
        assert await asyncio.to_thread(store.path.read_bytes) == previous
        assert store._last is None
        assert (await store_at(tmp_path).async_load()).target_kwh == 1

    asyncio.run(run())


def test_goal_files_use_the_home_assistant_storage_envelope(tmp_path):
    async def run():
        store = store_at(tmp_path)
        goal = EnergyGoal()
        goal.set_target(1, 100)
        await store.async_save(goal)
        native = Store(store._hass, 1, f"{DOMAIN}.energy_goal.entry")
        assert await native.async_load() == {"identity": "wallbox", "goal": goal.snapshot()}
        assert (await asyncio.to_thread(store.path.stat)).st_mode & 0o777 == 0o600

    asyncio.run(run())


def test_soc_and_energy_stores_keep_separate_models_files_and_cached_payloads(tmp_path):
    async def run():
        energy_file = store_at(tmp_path)
        soc_file = soc_store(energy_file._hass)
        energy = EnergyGoal()
        energy.set_target(12, 100)
        soc = await soc_file.async_load()
        assert isinstance(soc, SocGoal)
        soc.configure_source("sensor.car_soc|number.car_charge_limit")
        soc.set_target(80, soc=20, maximum=90)
        await asyncio.gather(energy_file.async_save(energy), soc_file.async_save(soc))
        assert energy_file.path != soc_file.path
        assert soc_file.path.name == f"{DOMAIN}.soc_goal.entry"
        original_energy = await asyncio.to_thread(energy_file.path.read_bytes)

        # A falling car cap is persistent, even if that entity later disappears.
        soc.observe(40, 70)
        await soc_file.async_save(soc)
        restored = await soc_store(energy_file._hass).async_load()
        assert restored.target_percent == 70
        assert restored.maximum_percent == 70
        assert restored.observe(75)
        # At the car's own limit, the car ends the charge; nothing is paused.
        assert restored.status == "reached"
        assert not restored.stop_requested
        await soc_file.async_save(restored)
        assert (await soc_file.async_load()).status == "reached"
        assert (await energy_file.async_load()).snapshot() == energy.snapshot()
        assert await asyncio.to_thread(energy_file.path.read_bytes) == original_energy

        # The right filename cannot make the wrong model schema acceptable.
        malformed = json.loads(await asyncio.to_thread(soc_file.path.read_text))
        malformed["data"]["goal"] = energy.snapshot()
        await asyncio.to_thread(soc_file.path.write_text, json.dumps(malformed))
        with pytest.raises(ValueError, match="percentage goal"):
            await soc_file.async_load()
        await soc_file.async_remove()
        assert (await energy_file.async_load()).target_kwh == 12
        assert (await soc_file.async_load()).status == "disabled"

    asyncio.run(run())


@pytest.mark.parametrize("kind", ["energy", "soc"])
def test_stopping_save_is_durable_before_final_write_and_failure_is_never_queued(tmp_path, monkeypatch, kind):
    async def run():
        hass = await _boot(tmp_path)
        try:
            store_type = energy_store if kind == "energy" else soc_store
            store = store_type(hass)
            if kind == "energy":
                goal = EnergyGoal()
                goal.set_target(1, 100)
            else:
                goal = SocGoal()
                goal.configure_source("sensor.car_soc|number.car_charge_limit")
                goal.set_target(80, soc=20, maximum=90)
            await store.async_save(goal)
            hass.set_state(CoreState.stopping)

            # A goal reached during shutdown must be durable immediately.
            goal.observe(101 if kind == "energy" else 80)
            await store.async_save(goal)
            restarted = store_type(hass)
            assert (await restarted.async_load()).status == "reached"

            # The rejected disable must not get written later by HA FINAL_WRITE.
            goal.set_target(0)
            with monkeypatch.context() as patch:
                def fail(*args, **kwargs):
                    raise WriteError("disk full")
                patch.setattr(model_store, "write_utf8_file_atomic", fail)
                with pytest.raises(OSError, match="persisted"):
                    await store.async_save(goal)
            hass.bus.async_fire(EVENT_HOMEASSISTANT_FINAL_WRITE)
            await hass.async_block_till_done()
            assert (await restarted.async_load()).status == "reached"

            # An accepted disable is likewise durable before HA's final event.
            await store.async_save(goal)
            assert (await restarted.async_load()).status == "disabled"
            hass.bus.async_fire(EVENT_HOMEASSISTANT_FINAL_WRITE)
            await hass.async_block_till_done()
            assert (await restarted.async_load()).status == "disabled"
        finally:
            hass.set_state(CoreState.running)
            await hass.async_stop()

    asyncio.run(run())


def test_failed_reload_does_not_skip_restoring_the_last_good_value(tmp_path):
    async def run():
        store = store_at(tmp_path)
        goal = EnergyGoal()
        goal.set_target(10, 123)
        await store.async_save(goal)
        store.path.write_bytes(b"{")
        with pytest.raises(ValueError, match="JSON"):
            await store.async_load()
        await store.async_save(goal)
        assert (await store_at(tmp_path).async_load()).target_kwh == 10

    asyncio.run(run())


def test_oversized_snapshot_keeps_last_readable_file(tmp_path, monkeypatch):
    async def run():
        store = store_at(tmp_path)
        goal = EnergyGoal()
        await store.async_save(goal)
        before = store.path.read_bytes()
        monkeypatch.setattr(model_store, "_MAX_BYTES", len(before))
        goal.set_target(12, 123456.78)
        with pytest.raises(OSError, match="size limit"):
            await store.async_save(goal)
        assert store.path.read_bytes() == before

    asyncio.run(run())
