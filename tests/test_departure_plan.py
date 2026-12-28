"""The service's departure plan: binding, projection and the provisional stop."""

from __future__ import annotations

import asyncio
import logging
import threading
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.mennekes_amtron_rtu.device import departure_plan as dp
from custom_components.mennekes_amtron_rtu.device.client_errors import AmtronBusError
from custom_components.mennekes_amtron_rtu.device.departure_forecast import meter_at
from custom_components.mennekes_amtron_rtu.device.departure_model import CarModel
from custom_components.mennekes_amtron_rtu.device.departure_plan import (
    DepartureController,
    DepartureInputs,
    DepartureSample,
    SocAnchor,
    instant,
)
from custom_components.mennekes_amtron_rtu.device.departure_store import (
    DepartureStore,
)
from custom_components.mennekes_amtron_rtu.device.errors import (
    DeviceError,
    DeviceValidationError,
)
from custom_components.mennekes_amtron_rtu.device.session_mark import SessionMark

NOW = datetime(2026, 11, 13, 22, 0, tzinfo=UTC)
SCOPE = "a" * 64
OTHER = "b" * 64
CAR = "profile:bmw:sensor.soc|"
MARK = SessionMark(NOW, 3600, 5.0, 7, "c" * 64)


def sample(**changes) -> DepartureSample:
    return replace(DepartureSample(
        now=NOW, available=True, present=True, scope=SCOPE, session=MARK,
        total_kwh=100.0, meter_at=NOW.timestamp(), applied_a=8.0, max_current_a=16.0,
        offers_maximum=True, paused=False, pause_requested=False, paused_by_hand=False, pending=False, read_only=False,
        vehicle=CAR, target_percent=80.0, goal_status="active", target_is_limit=False,
        energy_reached=False, goal_stop=False, guest_mode=False, phases=3,
    ), **changes)


def inputs(**changes) -> DepartureInputs:
    values = {
        "vehicle": CAR, "scope": SCOPE, "capacity_kwh": 60.0, "phases": None,
        "soc_percent": 50.0, "soc_observed_at": NOW - timedelta(minutes=10),
        # Lets a two-hour trip start at once.
        "reserve_minutes": 30.0,
    }
    return DepartureInputs(**{**values, **changes})


class Box:
    """A wallbox double recording what the plan writes, cancels and resumes."""

    def __init__(self, tmp_path, **changes):
        self.path = tmp_path / "departure-plan.json"
        self.state = sample(**changes)
        self.writes: list[float | None] = []
        self.cancels = 0
        self.resumes = 0
        self.ends = 0
        self.clock = [1000.0]
        self.fail: Exception | None = None
        self.plan = self.controller()

    def controller(self) -> DepartureController:
        return DepartureController(
            DepartureStore(self.path, "fixture"), lambda: self.state,
            self.apply, self.cancel, self.resume, monotonic=lambda: self.clock[0],
            end_current=self.end_current,
        )

    async def apply(self, value, _deadline):
        if self.fail is not None:
            raise self.fail
        self.writes.append(value)
        self.set(paused=value is None, pause_requested=value is None,
                 applied_a=self.state.applied_a if value is None else value,
                 line_planned=self.state.line_planned or value is not None)

    async def cancel(self):
        self.cancels += 1

    async def resume(self):
        if self.fail is not None:
            raise self.fail
        self.resumes += 1
        self.set(paused=False, pause_requested=False, line_planned=False)

    async def end_current(self):
        if self.fail is not None:
            raise self.fail
        self.ends += 1
        self.set(line_planned=False)

    def set(self, **changes):
        self.state = replace(self.state, **changes)

    async def start(self, *, hours: float = 2, given: DepartureInputs | None = None):
        await self.plan.initialize()
        await self.plan.set_trip(NOW + timedelta(hours=hours), "manual")
        await self.plan.set_inputs(given or inputs())
        await self.plan.tick()
        return self.plan


def run(coro):
    return asyncio.run(coro)


def test_inputs_round_trip_and_digest_changes_with_any_field():
    given = inputs(phases=1, soc_observed_at=datetime(2026, 11, 13, 23, 0, tzinfo=UTC).astimezone())
    restored = DepartureInputs.restore(given.snapshot())
    assert restored == given
    assert restored.digest == given.digest
    assert restored.soc_observed_at.tzinfo is UTC
    assert inputs(capacity_kwh=61).digest != given.digest
    assert inputs(reserve_minutes=31).digest != given.digest
    incomplete = given.snapshot()
    del incomplete["reserve_minutes"]
    with pytest.raises(ValueError, match="fields"):
        DepartureInputs.restore(incomplete)
    with pytest.raises(ValueError, match="fields"):
        DepartureInputs.restore({**given.snapshot(), "unknown": 1})
    assert DepartureInputs(CAR).snapshot() == {
        "vehicle": CAR, "scope": None, "capacity_kwh": None, "phases": None,
        "soc_percent": None, "soc_observed_at": None, "minimum_percent": 0.0,
        "reserve_minutes": 0.0,
    }


@pytest.mark.parametrize(("change", "message"), [
    ({"vehicle": ""}, "vehicle"), ({"vehicle": "x" * 513}, "vehicle"), ({"vehicle": 3}, "vehicle"),
    ({"scope": "A" * 64}, "scope"), ({"scope": "a"}, "scope"),
    ({"capacity_kwh": 0}, "capacity"), ({"capacity_kwh": True}, "capacity"),
    ({"capacity_kwh": 251}, "capacity"), ({"phases": 4}, "phases"), ({"phases": True}, "phases"),
    ({"soc_percent": None}, "report time"), ({"soc_observed_at": None}, "report time"),
    ({"soc_percent": 101}, "percentage"),
    ({"soc_observed_at": NOW.replace(tzinfo=None)}, "timezone"),
    ({"soc_observed_at": "2026-11-13T22:00:00+00:00"}, "timezone"),
    ({"minimum_percent": 101}, "percentage"), ({"minimum_percent": None}, "percentage"),
    ({"reserve_minutes": -1}, "reserve"), ({"reserve_minutes": 121}, "reserve"),
    ({"reserve_minutes": True}, "reserve"), ({"reserve_minutes": "30"}, "reserve"),
])
def test_inputs_reject_anything_out_of_bounds(change, message):
    with pytest.raises(ValueError, match=message):
        inputs(**change)


def test_a_time_beyond_the_calendar_is_invalid():
    with pytest.raises(ValueError, match="out of range"):
        instant("0001-01-01T00:00:00+01:00")


@pytest.mark.parametrize(("raw", "message"), [
    (None, "fields"), ({}, "fields"), ({**inputs().snapshot(), "extra": 1}, "fields"),
    ({**inputs().snapshot(), "soc_observed_at": "2026-11-13T22:00:00"}, "timezone"),
    ({**inputs().snapshot(), "soc_observed_at": 5}, "invalid timestamp"),
])
def test_restored_inputs_need_exact_fields(raw, message):
    with pytest.raises(ValueError, match=message):
        DepartureInputs.restore(raw)


@pytest.mark.parametrize(("raw", "message"), [
    (None, "fields"), ({"percent": 50, "observed_at": NOW.isoformat()}, "fields"),
    ({"percent": 50, "observed_at": NOW.isoformat(), "meter_kwh": -1}, "meter"),
    ({"percent": 50, "observed_at": NOW.isoformat(), "meter_kwh": True}, "meter"),
    ({"percent": 50, "observed_at": NOW.isoformat(), "meter_kwh": float("inf")}, "meter"),
    ({"percent": 150, "observed_at": NOW.isoformat(), "meter_kwh": 1}, "percentage"),
])
def test_an_anchor_needs_a_level_time_and_meter(raw, message):
    with pytest.raises(ValueError, match=message):
        SocAnchor.restore(raw)


@pytest.mark.parametrize(("raw", "message"), [
    ("2026-11-13T22:00:00", "timezone"), (1, "invalid timestamp"), ("x" * 65, "invalid timestamp"),
])
def test_instant_needs_an_offset(raw, message):
    assert instant("2026-11-13T23:00:00+01:00") == NOW
    with pytest.raises(ValueError, match=message):
        instant(raw)


def test_without_a_trip_or_car_nothing_is_planned(tmp_path):
    async def go():
        box = Box(tmp_path)
        plan = box.plan
        await plan.tick()
        assert plan.status == "disabled"
        await plan.initialize()
        await plan.tick()
        assert (plan.status, plan.snapshot()) == ("disabled", {
            "trip": {"deadline": None, "source": None, "finished": None}, "status": "disabled",
            "planned_start": None, "estimated_soc": None, "inputs": None, "scope": SCOPE,
            "confirmed": False, "forecast": None, "editor": "ha", "selection_vehicle": None, "edit_revision": plan.edit_revision, "withdrawn": False,
        })
        await plan.set_trip(NOW + timedelta(hours=2), "manual")
        await plan.tick()
        assert plan.status == "vehicle_unconfirmed"
        assert box.writes == []
    run(go())


def test_a_late_start_pauses_until_it_then_charges_at_full_current(tmp_path):
    async def go():
        box = Box(tmp_path)
        plan = await box.start(hours=10)
        assert plan.status == "paused_until_start"
        start = plan.planned_start
        assert start is not None
        assert start > NOW + timedelta(hours=7)
        assert box.writes == [None]
        assert plan.plan_paused
        assert plan.snapshot()["estimated_soc"] == 50.0
        # The start arrives: the plan charges, after its write interval.
        box.set(now=start + timedelta(seconds=1), meter_at=(start + timedelta(seconds=1)).timestamp())
        box.clock[0] += 300
        await plan.tick()
        assert (plan.status, box.writes) == ("charging", [None, 16.0])
        # The pause is the plan's until the wallbox shows that it ended.
        assert plan.plan_paused
        await plan.tick()
        assert not plan.plan_paused
        # The start that passed stays the plan's start.
        assert plan.planned_start == start
        assert box.writes == [None, 16.0]
    run(go())


def test_the_plan_saves_its_pause_before_the_wallbox_pauses(tmp_path):
    async def go():
        box = Box(tmp_path)
        saved = []

        async def apply(value, deadline):
            saved.append(DepartureStore(box.path, "fixture").load()["plan_paused"])
            await Box.apply(box, value, deadline)

        box.plan._apply = apply
        await box.start(hours=10)
        assert (box.writes, saved) == ([None], [True])
        # A restart right after the pause: withdrawing the trip still ends it.
        restored = box.controller()
        await restored.initialize()
        assert restored.plan_paused
        await restored.set_trip(None, None, withdraw=True)
        assert (box.resumes, restored.plan_paused) == (1, False)
    run(go())


def test_a_pause_by_hand_that_replaced_the_plans_queued_pause_stays(tmp_path):
    async def go():
        box = Box(tmp_path)
        plan = await box.start(hours=10)
        await plan.tick()
        assert plan.plan_paused
        # The user resumes by hand; the plan queues its pause again.
        box.set(paused=False, pause_requested=False)
        await plan.tick()
        assert not plan.plan_paused

        async def queue(value, _deadline):
            box.writes.append(value)
            box.set(pending=True)

        plan._apply = queue
        box.clock[0] += 300
        await plan.tick()
        assert plan.plan_paused
        # A pause by hand replaces the queued one and then applies.
        box.set(pending_foreign=True)
        await plan.tick()
        assert not plan.plan_paused
        box.set(pending=False, pending_foreign=False, paused=True, pause_requested=True)
        await plan.tick()
        await plan.set_trip(None, None)
        await plan.tick()
        assert (box.resumes, box.state.paused) == (0, True)
    run(go())


def test_only_a_start_that_passed_is_saved(tmp_path):
    async def go():
        box = Box(tmp_path)
        plan = await box.start(hours=10)
        start = plan.planned_start
        assert plan.status == "paused_until_start"
        assert DepartureStore(box.path, "fixture").load()["planned_start"] is None
        box.set(now=start + timedelta(seconds=1), meter_at=(start + timedelta(seconds=1)).timestamp())
        box.clock[0] += 300
        await plan.tick()
        assert DepartureStore(box.path, "fixture").load()["planned_start"] == start.isoformat()
    run(go())


def test_charging_to_the_minimum_level_does_not_save_every_reading(tmp_path):
    async def go():
        box = Box(tmp_path)
        plan = await box.start(hours=12, given=inputs(minimum_percent=60.0))
        assert plan.status == "minimum_level"
        saves = []
        original = plan.store.save
        plan.store.save = lambda raw: (saves.append(raw), original(raw))
        starts = set()
        for minute in range(1, 6):
            at = NOW + timedelta(minutes=minute)
            box.set(now=at, meter_at=at.timestamp(), total_kwh=100.0 + minute * 0.18)
            await plan.tick()
            starts.add(plan.planned_start)
        # The start ahead moves with every reading; the file stays as it is.
        assert plan.status == "minimum_level"
        assert len(starts) == 5
        assert len(saves) <= 1  # One learned power update, not one write per reading.
    run(go())


def test_a_learned_power_is_saved_only_when_it_moves_visibly(tmp_path, monkeypatch):
    async def go():
        box = Box(tmp_path)
        plan = await box.start(hours=12)
        saves = []
        original = plan.store.save
        plan.store.save = lambda raw: (saves.append(raw["learned"]), original(raw))
        vehicle = plan.inputs.vehicle
        snapshots = []
        snapshot = type(plan.model).snapshot

        def record_snapshot(model):
            snapshots.append(snapshot(model))
            return snapshots[-1]

        monkeypatch.setattr(type(plan.model), "snapshot", record_snapshot)
        for kw in (10.512, 10.517, 10.509):
            plan.model.learn(vehicle, CarModel(None, (None, None, kw)))
            await plan._save()
        # A few watts between two windows of a charge are not worth a write ...
        assert len(saves) == 1
        plan.model.learn(vehicle, CarModel(None, (None, None, 10.2)))
        await plan._save()
        # ... a step the plan can see is, with its exact value.
        assert saves[-1][0][1]["power_kw"][2] == 10.2
        assert snapshots == saves
    run(go())


def test_a_start_that_never_landed_leaves_the_pause_to_the_plan(tmp_path):
    async def go():
        box = Box(tmp_path)
        plan = await box.start(hours=10)
        start = plan.planned_start
        box.set(now=start + timedelta(seconds=1), meter_at=(start + timedelta(seconds=1)).timestamp())
        box.clock[0] += 300
        await plan.tick()
        assert box.writes == [None, 16.0]
        # The start is still queued, or its write was lost: the car stays paused.
        box.set(paused=True, pause_requested=True)
        await plan.tick()
        assert plan.plan_paused
        box.set(present=False)
        await plan.tick()
        assert (box.resumes, plan.plan_paused) == (1, False)
    run(go())


def test_the_same_level_reported_again_keeps_the_metered_energy(tmp_path):
    async def go():
        box = Box(tmp_path)
        plan = await box.start()
        anchor = plan.anchor
        later = NOW + timedelta(minutes=30)
        box.set(now=later, total_kwh=110.0, meter_at=later.timestamp())
        await plan.set_inputs(inputs(soc_observed_at=later - timedelta(minutes=1)))
        await plan.tick()
        assert plan.anchor == anchor
        # 10 kWh x 0.9 / 60 kWh still count on top of the repeated 50 %.
        assert plan.snapshot()["estimated_soc"] == 65.0
    run(go())


def test_an_unknown_pause_intent_is_asked_again_before_the_pause_ends(tmp_path):
    async def go():
        box = Box(tmp_path)
        plan = await box.start(hours=10)
        box.set(present=False, pause_requested=None)
        await plan.tick()
        assert (box.resumes, plan.plan_paused) == (0, True)
        box.set(pause_requested=True)
        await plan.tick()
        assert (box.resumes, plan.plan_paused) == (1, False)
    run(go())


def test_the_projection_stops_at_the_target_and_a_real_reading_decides(tmp_path):
    async def go():
        box = Box(tmp_path)
        plan = await box.start()
        assert (plan.status, box.writes) == ("charging", [16.0])
        # 20 kWh metered x 0.9 efficiency / 60 kWh is the missing 30 %.
        later = NOW + timedelta(hours=1)
        box.set(now=later, total_kwh=120.0, meter_at=later.timestamp())
        box.clock[0] += 10
        await plan.tick()
        # The stop skips the write interval once after a current of the plan.
        assert (plan.status, box.writes, plan.estimated_stop) == ("estimated_reached", [16.0, None], True)
        assert plan.snapshot()["estimated_soc"] == 80.0
        # A reading just below the target holds the stop.
        box.set(now=later + timedelta(minutes=2), meter_at=(later + timedelta(minutes=2)).timestamp())
        await plan.set_inputs(inputs(soc_percent=79.5, soc_observed_at=later + timedelta(minutes=1)))
        await plan.tick()
        assert (plan.status, box.writes) == ("estimated_reached", [16.0, None])
        # A reading further below plans the rest of the charge again.
        await plan.set_inputs(inputs(soc_percent=78, soc_observed_at=later + timedelta(minutes=2)))
        await plan.tick()
        assert not plan.estimated_stop
        assert plan.status == "paused_until_start"
        assert plan.snapshot()["estimated_soc"] == 78.0
    run(go())


def test_at_its_own_limit_the_car_is_not_paused_on_an_estimate(tmp_path):
    async def go():
        box = Box(tmp_path, target_is_limit=True)
        plan = await box.start()
        later = NOW + timedelta(hours=1)
        box.set(now=later, total_kwh=121.0, meter_at=later.timestamp())
        await plan.tick()
        assert (plan.status, box.writes) == ("estimated_reached", [16.0])
    run(go())


def test_the_deadline_finishes_an_estimated_stop_as_reached_and_others_as_late(tmp_path):
    async def go():
        box = Box(tmp_path)
        plan = await box.start()
        box.set(now=NOW + timedelta(hours=1), total_kwh=120.0, meter_at=(NOW + timedelta(hours=1)).timestamp())
        await plan.tick()
        box.set(now=NOW + timedelta(hours=3))
        await plan.tick()
        assert plan.trip.snapshot() == {"deadline": None, "source": "manual", "finished": "reached"}
        assert (plan.status, plan.estimated_stop) == ("reached", False)
        await plan.set_trip(NOW + timedelta(hours=4), "manual")
        box.set(now=NOW + timedelta(hours=5))
        await plan.tick()
        assert plan.trip.finished == "late"
        assert plan.status == "late"
    run(go())


@pytest.mark.parametrize("result", ["late", "reached"])
def test_the_result_of_an_ended_trip_stays_until_the_car_is_unplugged(tmp_path, result):
    async def go():
        box = Box(tmp_path)
        plan = await box.start()
        if result == "reached":
            box.set(goal_status="reached")
            await plan.tick()
        box.set(now=NOW + timedelta(hours=3), goal_status="active")
        await plan.tick()
        await plan.tick()
        assert plan.status == result
        # An unreadable plug state is no unplug.
        box.set(present=None, scope=None, session=None)
        await plan.tick()
        assert plan.status == result
        box.set(present=False)
        await plan.tick()
        assert plan.status == "disabled"
        # The source stays, so the same old time is not taken again.
        assert plan.trip.snapshot() == {"deadline": None, "source": "manual", "finished": None}
        # Neither the next plug-in nor a restart brings the message back.
        box.set(present=True, scope=OTHER, session=MARK)
        await plan.tick()
        assert plan.status == "disabled"
        restarted = box.controller()
        await restarted.initialize()
        await restarted.tick()
        assert restarted.status == "disabled"
        await plan.set_trip(NOW + timedelta(hours=5), "manual")
        await plan.tick()
        assert plan.status != "disabled"
    run(go())


def test_a_time_that_passes_without_a_car_leaves_no_message(tmp_path):
    async def go():
        box = Box(tmp_path)
        plan = await box.start()
        box.set(present=False, scope=None, session=None)
        await plan.tick()
        assert plan.status == "vehicle_unconfirmed"
        box.set(now=NOW + timedelta(hours=3))
        await plan.tick()
        assert plan.status == "disabled"
        assert plan.trip.snapshot() == {"deadline": None, "source": "manual", "finished": None}
    run(go())


def test_a_reported_target_finishes_and_a_raised_target_plans_again(tmp_path):
    async def go():
        box = Box(tmp_path)
        plan = await box.start()
        box.set(goal_status="reached")
        await plan.tick()
        assert plan.trip.finished == "reached"
        assert plan.status == "reached"
        box.set(target_percent=90.0, goal_status="active")
        box.clock[0] += 300
        await plan.tick()
        assert plan.trip.finished is None
        assert plan.status == "unreachable"
        # An energy goal that holds finishes the trip as well.
        box.set(energy_reached=True)
        await plan.tick()
        assert plan.trip.finished == "reached"
        box.set(energy_reached=False, target_percent=95.0)
        await plan.set_inputs(inputs(soc_percent=None, soc_observed_at=None))
        plan.anchor = None
        await plan.tick()
        # Without a known charge level a raised target cannot be judged.
        assert plan.trip.finished == "reached"
    run(go())


@pytest.mark.parametrize(("case", "plans"), [
    ("level_falls", False), ("set_again", True), ("lowered", True), ("energy_cleared", True),
    ("at_the_target", False), ("level_unknown", False), ("switched_off", False), ("energy_holds", False),
])
def test_a_reached_trip_plans_again_once_its_target_no_longer_holds(tmp_path, case, plans):
    async def go():
        box = Box(tmp_path)
        plan = await box.start()
        box.set(**({"energy_reached": True} if case.startswith("energy") else {"goal_status": "reached"}))
        await plan.tick()
        assert plan.trip.finished == "reached"
        level = {"at_the_target": 79.5, "level_unknown": None}.get(case, 40.0)
        await plan.set_inputs(inputs(
            soc_percent=level, soc_observed_at=None if level is None else NOW - timedelta(minutes=1),
        ))
        if level is None:
            plan.anchor = None
        box.set(**{
            # Before departure, e.g. from preconditioning: still reached.
            "level_falls": {},
            "set_again": {"goal_status": "active"},
            "lowered": {"goal_status": "active", "target_percent": 70.0},
            "energy_cleared": {"energy_reached": False},
            "at_the_target": {"goal_status": "active"},
            "level_unknown": {"goal_status": "active"},
            "switched_off": {"goal_status": "disabled", "target_percent": 0.0},
            "energy_holds": {"goal_status": "active"},
        }[case])
        box.clock[0] += 300
        await plan.tick()
        assert (plan.trip.finished is None) is plans
        assert (plan.status == "reached") is not plans
    run(go())


@pytest.mark.parametrize(("changes", "status"), [
    ({"goal_status": "disabled"}, "waiting_for_target"),
    ({"target_percent": 0.0}, "waiting_for_target"),
    ({"available": False}, "waiting_for_device"),
    ({"read_only": True}, "read_only"),
    ({"total_kwh": None, "meter_at": None}, "waiting_for_device"),
    ({"guest_mode": True}, "guest_mode"),
    ({"goal_stop": True}, "waiting_for_device"),
])
def test_missing_inputs_wait_without_writing(tmp_path, changes, status):
    async def go():
        box = Box(tmp_path, **changes)
        plan = await box.start()
        assert plan.status == status
        assert box.writes == []
    run(go())


@pytest.mark.parametrize(("given", "status"), [
    (inputs(capacity_kwh=None), "waiting_for_capacity"),
    (inputs(soc_percent=None, soc_observed_at=None), "waiting_for_soc"),
    (inputs(soc_observed_at=NOW + timedelta(minutes=6)), "waiting_for_soc"),
])
def test_a_car_without_capacity_or_reading_waits(tmp_path, given, status):
    async def go():
        box = Box(tmp_path)
        plan = await box.start(given=given)
        assert plan.status == status
        assert box.writes == []
    run(go())


def test_a_slightly_early_report_counts_from_now(tmp_path):
    async def go():
        box = Box(tmp_path)
        plan = await box.start(given=inputs(soc_observed_at=NOW + timedelta(minutes=4)))
        assert plan.anchor == SocAnchor(50.0, NOW, 100.0)
    run(go())


def test_a_started_charge_survives_a_short_gap_in_the_inputs(tmp_path):
    async def go():
        box = Box(tmp_path)
        plan = await box.start()
        started = plan.planned_start
        box.set(available=False, now=NOW + timedelta(minutes=5))
        await plan.tick()
        assert (plan.status, plan.planned_start) == ("waiting_for_device", started)
    run(go())


def test_a_charge_ahead_of_its_plan_survives_a_short_gap_in_the_capacity(tmp_path):
    async def go():
        box = Box(tmp_path)
        plan = await box.start(hours=2)
        started = plan.planned_start
        assert box.writes == [16.0]
        # The car is ahead: a start planned anew would lie in the future.
        later = NOW + timedelta(minutes=45)
        box.set(now=later, total_kwh=107.0, meter_at=later.timestamp())
        await plan.set_inputs(inputs(capacity_kwh=None, soc_percent=70, soc_observed_at=later))
        await plan.tick()
        assert (plan.status, plan.planned_start) == ("waiting_for_capacity", started)
        await plan.set_inputs(inputs(soc_percent=70, soc_observed_at=later))
        await plan.tick()
        box.clock[0] += 400
        await plan.tick()
        assert plan.planned_start == started
        assert None not in box.writes
    run(go())


@pytest.mark.parametrize("held", [
    None, {"pause_requested": True}, {"pause_requested": None}, {"pending": True},
    {"read_only": True}, {"available": False},
])
def test_a_plan_that_no_longer_applies_gives_back_its_current(tmp_path, caplog, held):
    caplog.set_level(logging.INFO)
    async def go():
        box = Box(tmp_path)
        plan = await box.start(hours=2)
        assert box.writes == [16.0]
        assert box.state.line_planned
        if held is not None:
            box.set(**held)
        await plan.set_trip(None, None)
        await plan.tick()
        assert box.ends == (1 if held is None else 0)
        await plan.tick()
        assert box.ends == (1 if held is None else 0)
        if held is None:
            assert "chosen current restored" in caplog.text
    run(go())


def test_a_current_that_cannot_be_given_back_is_tried_again(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    async def go():
        box = Box(tmp_path)
        plan = await box.start(hours=2)
        await plan.set_trip(None, None)
        box.fail = AmtronBusError("bus")
        await plan.tick()
        await plan.tick()
        assert caplog.text.count("chosen current not restored") == 1
        box.fail = None
        await plan.tick()
        assert box.ends == 1
        assert "Departure plan: chosen current restored" in caplog.text
    run(go())


def test_a_reading_waits_for_a_newer_meter_reading(tmp_path):
    async def go():
        box = Box(tmp_path)
        await box.plan.initialize()
        await box.plan.set_trip(NOW + timedelta(hours=2), "manual")
        await box.plan.set_inputs(inputs(soc_observed_at=NOW))
        box.set(meter_at=(NOW - timedelta(seconds=10)).timestamp())
        await box.plan.tick()
        # The only meter reading predates the report: wait for the next poll.
        assert box.plan.anchor is None
        assert box.plan.status == "waiting_for_soc"
        box.set(meter_at=NOW.timestamp(), total_kwh=100.5)
        box.plan.observe()
        await box.plan.tick()
        assert box.plan.anchor == SocAnchor(50.0, NOW, 100.5)
    run(go())


def test_a_reading_before_the_plug_in_counts_from_its_first_meter_reading(tmp_path):
    async def go():
        box = Box(tmp_path)
        plan = box.plan
        await plan.initialize()
        plan.observe()
        box.set(total_kwh=101.0, meter_at=NOW.timestamp() + 60)
        plan.observe()
        box.set(total_kwh=101.0, meter_at=NOW.timestamp() + 120)
        plan.observe()
        assert plan._trail == [(NOW.timestamp(), 100.0), (NOW.timestamp() + 60, 101.0)]
        # A report between the readings counts from the next one: the
        # projection errs towards charging more.
        assert meter_at(plan._trail, NOW.timestamp() + 30, box.state) == 101.0
        assert meter_at(plan._trail, NOW.timestamp() - 3600, box.state) == 100.0
        assert meter_at(plan._trail, NOW.timestamp() + 90, box.state) == 101.0
        assert meter_at(plan._trail, NOW.timestamp() + 200, box.state) is None
        # Another plug-in starts its own trail.
        box.set(scope=OTHER)
        plan.observe()
        assert plan._trail == [(NOW.timestamp() + 120, 101.0)]
        box.set(scope=None)
        plan.observe()
        assert plan._trail == []
    run(go())


def test_a_long_trail_thins_out_but_keeps_the_plug_in(tmp_path, monkeypatch):
    monkeypatch.setattr(dp, "_TRAIL_LIMIT", 4)

    async def go():
        box = Box(tmp_path)
        plan = box.plan
        await plan.initialize()
        for step in range(5):
            box.set(total_kwh=100.0 + step, meter_at=NOW.timestamp() + step)
            plan.observe()
        assert plan._trail == [(NOW.timestamp() + step, 100.0 + step) for step in (0, 2, 4)]
    run(go())


def test_unplugging_withdraws_the_plan_and_ends_its_own_pause(tmp_path):
    async def go():
        box = Box(tmp_path)
        plan = await box.start(hours=10)
        assert box.writes == [None]
        assert plan.plan_paused
        cancels = box.cancels
        box.set(present=False)
        await plan.tick()
        assert plan.status == "vehicle_unconfirmed"
        assert (box.resumes, box.cancels, plan.plan_paused, plan.anchor) == (1, cancels + 1, False, None)
        await plan.tick()
        assert box.resumes == 1
    run(go())


@pytest.mark.parametrize("owner", ["goal_stop", "guest_mode", "read_only"])
def test_a_pause_another_owner_holds_is_left_alone(tmp_path, owner):
    async def go():
        box = Box(tmp_path)
        plan = await box.start(hours=10)
        box.set(present=False, **{owner: True})
        await plan.tick()
        assert box.resumes == 0
        # Its pause is not ended yet: the plan keeps it until it is.
        assert plan.plan_paused is (owner == "guest_mode")
    run(go())


def test_home_assistant_withdrawing_its_confirmation_rests_the_plan(tmp_path):
    async def go():
        box = Box(tmp_path)
        plan = await box.start(hours=10)
        await plan.set_inputs(inputs(scope=None))
        await plan.tick()
        assert (plan.status, box.resumes, plan.confirmed) == ("vehicle_unconfirmed", 1, False)
        # A confirmation for an older plug-in does not count either.
        await plan.set_inputs(inputs(scope=OTHER))
        box.set(session=None)
        await plan.tick()
        assert plan.status == "vehicle_unconfirmed"
    run(go())


def test_another_car_brings_its_own_reading(tmp_path):
    async def go():
        box = Box(tmp_path)
        plan = await box.start()
        assert plan.anchor is not None
        await plan.set_inputs(inputs(vehicle="profile:other:sensor.soc|"))
        assert plan.anchor is None
        await plan.tick()
        assert plan.status == "vehicle_unconfirmed"
    run(go())


def test_a_withdrawn_trip_ends_the_plans_pause(tmp_path):
    async def go():
        box = Box(tmp_path)
        plan = await box.start(hours=10)
        await plan.set_trip(None, None, withdraw=True)
        assert (box.resumes, plan.inputs, plan.plan_paused) == (1, None, False)
        assert plan.trip.snapshot() == {"deadline": None, "source": None, "finished": None}
        # The same trip again changes nothing.
        cancels = box.cancels
        await plan.set_trip(None, None)
        assert box.cancels == cancels
    run(go())


def test_a_trip_that_ends_while_the_plan_pauses_ends_the_pause(tmp_path):
    async def go():
        # The departure is cleared: nothing is left to wait for.
        box = Box(tmp_path)
        plan = await box.start(hours=10)
        assert plan.plan_paused
        await plan.set_trip(None, "manual")
        await plan.tick()
        assert (plan.status, box.resumes, plan.plan_paused) == ("disabled", 1, False)
        await plan.tick()
        assert box.resumes == 1
    run(go())


def test_a_departure_that_passes_during_the_pause_ends_it_unless_the_target_holds(tmp_path):
    async def go():
        # The car's level went missing while the plan paused; the trip ends late.
        box = Box(tmp_path)
        plan = await box.start(hours=10)
        box.set(now=NOW + timedelta(hours=11))
        await plan.tick()
        assert (plan.status, box.resumes, plan.plan_paused) == ("late", 1, False)
        # A stop at the estimated target is kept until the car leaves.
        other = Box(tmp_path / "other")
        (tmp_path / "other").mkdir()
        plan = await other.start()
        other.set(now=NOW + timedelta(hours=1), total_kwh=120.0, meter_at=(NOW + timedelta(hours=1)).timestamp())
        await plan.tick()
        assert plan.plan_paused
        other.set(now=NOW + timedelta(hours=3))
        await plan.tick()
        await plan.tick()
        assert (plan.status, other.resumes, plan.plan_paused) == ("reached", 0, True)
        # A goal's stop or an order owns a pause; the ended trip leaves it alone.
        third = Box(tmp_path / "third")
        (tmp_path / "third").mkdir()
        plan = await third.start(hours=10)
        third.set(now=NOW + timedelta(hours=11), guest_mode=True)
        await plan.tick()
        assert (plan.status, third.resumes) == ("guest_mode", 0)
    run(go())


def test_a_trip_cleared_at_the_projected_target_keeps_the_stop(tmp_path):
    async def go():
        box = Box(tmp_path)
        plan = await box.start()
        box.set(now=NOW + timedelta(hours=1), total_kwh=120.0, meter_at=(NOW + timedelta(hours=1)).timestamp())
        await plan.tick()
        assert (plan.status, plan.estimated_stop, plan.plan_paused) == ("estimated_reached", True, True)
        await plan.set_trip(None, "manual")
        await plan.tick()
        assert plan.trip.snapshot() == {"deadline": None, "source": "manual", "finished": "reached"}
        assert (plan.status, box.resumes, plan.plan_paused) == ("reached", 0, True)
    run(go())


def test_a_pause_someone_else_ended_is_no_longer_the_plans(tmp_path):
    async def go():
        box = Box(tmp_path)
        plan = await box.start(hours=10)
        await plan.tick()
        assert plan.plan_paused
        # The target is switched off and the user resumes, then pauses again.
        box.set(goal_status="disabled", paused=False, pause_requested=False)
        await plan.tick()
        assert (plan.status, plan.plan_paused) == ("waiting_for_target", False)
        box.set(paused=True, pause_requested=True, now=NOW + timedelta(hours=11))
        await plan.tick()
        assert (plan.status, box.resumes) == ("late", 0)
    run(go())


def test_a_resume_that_is_only_queued_keeps_the_pause_the_plans(tmp_path):
    async def go():
        box = Box(tmp_path)
        plan = await box.start(hours=10)
        assert plan.plan_paused
        resume = box.resume

        async def queue_only():
            # Rate-limited: the control queues the resume instead.
            box.resumes += 1
            box.set(pending=True)

        plan._resume = queue_only
        box.set(present=False)
        await plan.tick()
        assert (box.resumes, plan.plan_paused) == (1, True)
        # While the resume is queued nothing is sent again.
        await plan.tick()
        assert box.resumes == 1
        # The queue was lost, as after a restart: the plan asks again.
        box.set(pending=False)
        await plan.tick()
        assert (box.resumes, plan.plan_paused) == (2, True)
        plan._resume = resume
        box.set(pending=False)
        await plan.tick()
        assert (box.resumes, plan.plan_paused) == (3, False)
    run(go())


def test_the_same_plug_in_is_recognised_after_a_restart(tmp_path):
    async def go():
        box = Box(tmp_path)
        await box.start(hours=10)
        later = NOW + timedelta(minutes=10)
        restarted = Box(tmp_path, now=later, scope=OTHER, paused=True, pause_requested=True,
                        session=SessionMark(later, 4200, 5.0, 7, MARK.context))
        await restarted.plan.initialize()
        assert restarted.plan.plan_paused
        await restarted.plan.tick()
        assert (restarted.plan.status, restarted.plan.confirmed) == ("paused_until_start", True)
        assert restarted.writes == []
        assert restarted.resumes == 0
        # The wallbox has not reported the session yet: wait for it.
        unknown = Box(tmp_path, now=later, scope=OTHER, session=None)
        await unknown.plan.initialize()
        await unknown.plan.tick()
        assert unknown.plan.status == "waiting_for_device"
        assert unknown.resumes == 0
        # A new session counter is another plug-in.
        replugged = Box(tmp_path, now=later, scope=OTHER, pause_requested=True,
                        session=SessionMark(later, 60, 0.0, 8, MARK.context))
        await replugged.plan.initialize()
        await replugged.plan.tick()
        assert replugged.plan.status == "vehicle_unconfirmed"
        assert replugged.resumes == 1
    run(go())


def test_a_bus_gap_without_a_session_record_waits(tmp_path):
    async def go():
        box = Box(tmp_path, session=None)
        plan = await box.start()
        box.set(scope=None, present=None, now=NOW + timedelta(minutes=2))
        await plan.tick()
        assert plan.status == "waiting_for_device"
        assert box.resumes == 0
        # A new scope without any record of the confirmed plug-in is another one.
        box.set(scope=OTHER, present=True)
        await plan.tick()
        assert plan.status == "vehicle_unconfirmed"
    run(go())


def test_a_manual_command_waits_and_an_outdated_plan_command_is_cancelled(tmp_path):
    async def go():
        box = Box(tmp_path)
        plan = await box.start(hours=3)
        assert box.writes == [None]
        cancels = box.cancels
        box.set(pending=True)
        await plan.tick()
        # Our queued pause still fits; the queue keeps it.
        assert (plan.status, box.cancels) == ("queued", cancels)
        # A new reading needs charging at once: the queued pause goes.
        await plan.set_inputs(inputs(soc_percent=20, soc_observed_at=NOW - timedelta(minutes=5)))
        await plan.tick()
        assert box.cancels == cancels + 1
        assert plan.status == "queued"
        box.set(pending=False)
        await plan.tick()
        assert plan.status == "unreachable"
    run(go())


def test_cancelling_its_own_queued_command_lets_the_plan_go_on(tmp_path):
    async def go():
        box = Box(tmp_path)
        plan = await box.start(hours=3)
        cancel = box.cancel

        async def clears_queue():
            await cancel()
            box.set(pending=False)

        box.cancel = clears_queue
        plan._cancel = clears_queue
        box.set(pending=True)
        await plan.set_inputs(inputs(soc_percent=20, soc_observed_at=NOW - timedelta(minutes=5)))
        await plan.tick()
        assert plan.status == "unreachable"
    run(go())


def test_a_trip_reached_before_a_restart_plans_again_for_a_higher_target(tmp_path):
    async def go():
        box = Box(tmp_path)
        plan = await box.start()
        box.set(goal_status="reached")
        await plan.tick()
        restarted = Box(tmp_path, goal_status="reached")
        await restarted.plan.initialize()
        await restarted.plan.tick()
        assert restarted.plan.trip.finished == "reached"
        restarted.set(target_percent=95.0, goal_status="active")
        await restarted.plan.tick()
        assert restarted.plan.trip.finished is None
    run(go())


def test_an_estimated_stop_cancels_a_queued_plan_current(tmp_path):
    async def go():
        box = Box(tmp_path)
        plan = await box.start()
        cancels = box.cancels
        box.set(pending=True, total_kwh=125.0, meter_at=NOW.timestamp() + 60, now=NOW + timedelta(minutes=1))
        await plan.tick()
        assert box.cancels == cancels + 1
        assert plan.status == "estimated_reached"
    run(go())


def test_write_failures_defer_and_log_once(tmp_path, caplog):
    async def go():
        box = Box(tmp_path)
        box.fail = DeviceError("service_unavailable")
        with caplog.at_level(logging.INFO, logger=dp.__name__):
            plan = await box.start()
            assert plan.status == "write_pending"
            box.clock[0] += 300
            await plan.tick()
            box.fail = AmtronBusError("lost")
            box.clock[0] += 300
            await plan.tick()
            # One episode warns once per cause, so the log names the current one.
            assert [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING] == [
                "Departure plan: command deferred (service_unavailable)",
                "Departure plan: command deferred (AmtronBusError)",
            ]
            box.clock[0] += 300
            await plan.tick()
            assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 2
            box.fail = None
            box.clock[0] += 300
            await plan.tick()
        assert caplog.text.count("Departure plan: command accepted again") == 1
        assert plan.status == "charging"
    run(go())


def test_an_unknown_pause_state_or_close_current_writes_nothing(tmp_path):
    async def go():
        box = Box(tmp_path, paused=None)
        plan = await box.start()
        assert plan.status == "charging"
        assert box.writes == []
        box.set(paused=False, applied_a=15.5)
        await plan.tick()
        assert box.writes == []
    run(go())


def test_the_plan_survives_storage_failures(tmp_path, caplog, monkeypatch):
    async def go():
        box = Box(tmp_path)
        await box.plan.initialize()
        monkeypatch.setattr(box.plan.store, "save", lambda _plan: (_ for _ in ()).throw(OSError("full")))
        with caplog.at_level(logging.WARNING, logger=dp.__name__):
            with pytest.raises(DeviceError, match="service_unavailable"):
                await box.plan.set_trip(NOW + timedelta(hours=2), "manual")
            await box.plan.set_inputs(inputs())
        assert box.plan.storage_error
        assert caplog.text.count("Departure plan: not saved") == 1
        monkeypatch.undo()
        with caplog.at_level(logging.INFO, logger=dp.__name__):
            await box.plan.tick()
        assert not box.plan.storage_error
        assert caplog.text.count("Departure plan: saved again") == 1
        assert DepartureStore(box.path, "fixture").load()["trip"]["deadline"] == (NOW + timedelta(hours=2)).isoformat()
    run(go())


def test_cancelled_save_still_reports_storage_failure_and_retries(tmp_path, monkeypatch):
    async def go():
        box = Box(tmp_path)
        plan = box.plan
        await plan.initialize()
        loop = asyncio.get_running_loop()
        started = asyncio.Event()
        finish = threading.Event()

        def fail(_record):
            loop.call_soon_threadsafe(started.set)
            assert finish.wait(5)
            raise OSError("full")

        with monkeypatch.context() as patch:
            patch.setattr(plan.store, "save", fail)
            task = asyncio.create_task(plan.set_trip(NOW + timedelta(hours=2), "manual"))
            try:
                await asyncio.wait_for(started.wait(), 5)
                task.cancel()
            finally:
                finish.set()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert plan.storage_error
        await plan._save()
        assert not plan.storage_error
        assert plan.store.load()["trip"] == plan.trip.snapshot()
    run(go())


@pytest.mark.parametrize("change", [
    {"editor": "unknown"},
    {"selection_vehicle": ""},
    {"plan_paused": 1},
    {"estimated_stop": 0},
    {"withdrawn": None},
    {"learned": {}},
    {"anchor": {"percent": 50, "observed_at": NOW.isoformat(), "meter_kwh": 10**400}},
    {"planned_start": "0001-01-01T00:00:00+01:00"},
])
def test_invalid_plan_fields_discard_the_entire_trip(tmp_path, change):
    async def go():
        box = Box(tmp_path)
        plan = await box.start()
        plan.store.save({**plan.store.load(), **change})
        restarted = box.controller()
        await restarted.initialize()
        assert restarted.ready
        assert restarted.trip.deadline is None
        assert restarted.inputs is None
        assert not restarted.plan_paused
    run(go())


@pytest.mark.parametrize("content", [
    b"{", b'{"version":1,"identity":"fixture","plan":{"trip":null}}',
])
def test_an_unreadable_plan_waits_for_home_assistant(tmp_path, caplog, content):
    async def go():
        (tmp_path / "departure-plan.json").write_bytes(content)
        box = Box(tmp_path)
        with caplog.at_level(logging.WARNING, logger=dp.__name__):
            await box.plan.initialize()
        assert box.plan.ready
        assert box.plan.trip.deadline is None
        assert "Departure plan: saved plan unavailable" in caplog.text
    run(go())


def test_commands_need_a_ready_plan_and_shutdown_saves(tmp_path):
    async def go():
        box = Box(tmp_path)
        with pytest.raises(DeviceError, match="service_unavailable"):
            await box.plan.set_trip(None, None)
        with pytest.raises(DeviceError, match="service_unavailable"):
            await box.plan.set_inputs(inputs())
        await box.start()
        await box.plan.shutdown()
        await box.plan.tick()
        box.plan.observe()
        with pytest.raises(DeviceError, match="service_unavailable"):
            await box.plan.set_trip(None, None)
        restored = box.controller()
        await restored.initialize()
        assert restored.inputs == inputs()
        assert restored.anchor == box.plan.anchor
    run(go())


def test_below_its_minimum_level_the_car_charges_at_once_then_waits_for_the_start(tmp_path):
    async def go():
        box = Box(tmp_path)
        plan = await box.start(hours=10, given=inputs(minimum_percent=55))
        assert (plan.status, box.writes) == ("minimum_level", [16.0])
        start = plan.planned_start
        assert start > NOW + timedelta(hours=7)
        assert not plan.plan_paused
        # 3 kWh metered x 0.9 / 60 kWh are 4.5 %: still below the level.
        later = NOW + timedelta(minutes=20)
        box.set(now=later, total_kwh=103.0, meter_at=later.timestamp())
        await plan.tick()
        assert (plan.status, box.writes) == ("minimum_level", [16.0])
        # At the level the plan pauses for its start, which moved later.
        later = NOW + timedelta(minutes=30)
        box.set(now=later, total_kwh=103.4, meter_at=later.timestamp())
        box.clock[0] += 300
        await plan.tick()
        assert (plan.status, box.writes) == ("paused_until_start", [16.0, None])
        assert plan.planned_start > start
        assert DepartureInputs.restore(inputs(minimum_percent=55).snapshot()).minimum_percent == 55.0
    run(go())


def test_two_reports_of_the_car_teach_its_efficiency(tmp_path):
    async def go():
        box = Box(tmp_path)
        # A report from before the plug-in may predate the drive: nothing is learned from it.
        plan = await box.start(hours=10, given=inputs(minimum_percent=100))
        assert plan.status == "minimum_level"
        later = NOW + timedelta(hours=1)
        box.set(now=later, total_kwh=106.0, meter_at=later.timestamp())
        await plan.tick()
        await plan.set_inputs(inputs(minimum_percent=100, soc_percent=58, soc_observed_at=later))
        await plan.tick()
        assert plan.model.cars == {}
        # From here both reports belong to this plug-in: 10 % of 60 kWh from 7.5 kWh metered.
        end = later + timedelta(hours=1)
        box.set(now=end, total_kwh=113.5, meter_at=end.timestamp())
        await plan.tick()
        await plan.set_inputs(inputs(minimum_percent=100, soc_percent=68, soc_observed_at=end))
        await plan.tick()
        # The first sample of 0.8 moves the assumed 0.9 by a part only.
        assert plan.model.cars["profile:bmw"].efficiency == 0.87
        assert plan.forecast["efficiency"] == 0.87
        # A small rise is mostly rounding; a fall starts over.
        for percent, minutes in ((70, 10), (60, 20)):
            at = end + timedelta(minutes=minutes)
            box.set(now=at, total_kwh=114.0 + minutes / 10, meter_at=at.timestamp())
            await plan.tick()
            await plan.set_inputs(inputs(minimum_percent=100, soc_percent=percent, soc_observed_at=at))
            await plan.tick()
        assert plan.model.cars["profile:bmw"].efficiency == 0.87
        assert plan._learn_from.percent == 60
        # The projection uses what was learned: 5 kWh x 0.87 / 60 kWh.
        at = end + timedelta(minutes=50)
        box.set(now=at, total_kwh=121.0, meter_at=at.timestamp())
        await plan.tick()
        assert plan.snapshot()["estimated_soc"] == round(60 + 5 * 0.87 / 60 * 100, 1)
        # What was learned survives a restart, and unplugging ends the comparison.
        restarted = Box(tmp_path)
        await restarted.plan.initialize()
        assert restarted.plan.model.cars["profile:bmw"].efficiency == 0.87
        box.set(present=False)
        await plan.tick()
        assert plan._learn_from is None
    run(go())


def test_the_power_at_full_current_is_metered_and_corrects_the_forecast(tmp_path):
    async def go():
        box = Box(tmp_path, applied_a=16.0)
        plan = await box.start(hours=2)
        assert (plan.status, box.writes) == ("charging", [])
        assert plan.forecast == {
            "finish_at": (NOW + timedelta(hours=2)).isoformat(), "level_at_departure": 80,
            "efficiency": 0.9, "full_power_kw": None,
        }
        # The car draws 7 kW although 16 A on three phases would be 11 kW.
        # The first reading that shows it drawing starts the window.
        for minutes in (5, 10, 15):
            at = NOW + timedelta(minutes=minutes)
            box.set(now=at, total_kwh=100.0 + 7.0 * minutes / 60, meter_at=at.timestamp())
            await plan.tick()
        assert plan.model.cars["profile:bmw"].power_kw == (None, None, 7.0)
        assert plan.status == "unreachable"
        # At 7 kW the rest takes about 2.7 h: the target is no longer reachable.
        await plan.tick()
        assert plan.status == "unreachable"
        assert plan.forecast["full_power_kw"] == 7.0
        assert 70 < plan.forecast["level_at_departure"] < 80
        finish = instant(plan.forecast["finish_at"])
        assert NOW + timedelta(hours=2, minutes=45) < finish < NOW + timedelta(hours=3)
        assert finish.timestamp() % 300 == 0
        # Another current or unknown phases end the measurement.
        box.set(applied_a=8.0)
        box.clock[0] += 300
        await plan.tick()
        assert plan._power_window.start is None
        box.set(phases=None)
        await plan.tick()
        assert plan._power_window.start is None
    run(go())


def test_a_current_the_user_limited_teaches_no_power_ceiling(tmp_path):
    async def go():
        # 10 A chosen on a 16 A wallbox: the car takes all of it, about 6.9 kW.
        box = Box(tmp_path, applied_a=10.0, max_current_a=10.0, offers_maximum=False)
        plan = await box.start(hours=3)
        assert plan.status == "charging"
        for minutes in (5, 10):
            at = NOW + timedelta(minutes=minutes)
            box.set(now=at, total_kwh=100.0 + 6.9 * minutes / 60, meter_at=at.timestamp())
            await plan.tick()
        assert plan.model.car(CAR).power_kw == (None, None, None)
        assert plan.forecast["full_power_kw"] is None
    asyncio.run(go())


def test_a_change_of_phases_starts_the_power_measurement_again(tmp_path):
    async def go():
        box = Box(tmp_path, applied_a=16.0)
        plan = await box.start(hours=2)
        assert plan._power_window.start == (NOW.timestamp(), 100.0, 3, 16.0)
        at = NOW + timedelta(minutes=5)
        box.set(now=at, total_kwh=100.5, meter_at=at.timestamp(), phases=1)
        await plan.tick()
        assert plan._power_window.start == (at.timestamp(), 100.5, 1, 16.0)
        # So does another maximum current.
        later = NOW + timedelta(minutes=8)
        box.set(now=later, total_kwh=100.7, meter_at=later.timestamp(), max_current_a=10.0, applied_a=10.0)
        await plan.tick()
        assert plan._power_window.start == (later.timestamp(), 100.7, 1, 10.0)
        assert plan.model.cars == {}
    run(go())


def test_a_reduced_current_is_not_measured_as_full_power(tmp_path):
    async def go():
        box = Box(tmp_path, applied_a=6.0)
        plan = await box.start(hours=0.2, given=inputs(soc_percent=79))
        assert (plan.status, box.writes, plan._power_window.start) == ("finishing", [], None)
    run(go())


def test_app_edit_rechecks_the_vehicle_after_cancelling_queued_work(tmp_path):
    async def body():
        box = Box(tmp_path)
        plan = await box.start()
        saved = plan.trip.snapshot()
        plan._command_submitted = True
        async def change_car():
            box.set(vehicle="another-car")
        plan._cancel = change_car
        with pytest.raises(DeviceError, match="soc_goal_source_changed"):
            await plan.set_trip(NOW + timedelta(hours=7), None, editor="app",
                                expected_revision=plan.choice_revision, expected_vehicle=CAR)
        assert plan.trip.snapshot() == saved
    run(body())


def test_stale_ha_selection_cannot_overwrite_a_new_app_trip(tmp_path):
    async def body():
        box = Box(tmp_path)
        plan = await box.start()
        expected = dp.DepartureState.restore(plan.snapshot()).selection()
        deadline = NOW + timedelta(hours=7)
        await plan.set_trip(deadline, None, editor="app", expected_revision=plan.choice_revision, expected_vehicle=CAR)
        with pytest.raises(DeviceError, match="soc_goal_source_changed"):
            await plan.set_trip(NOW + timedelta(hours=3), "manual", expected_selection=expected)
        assert plan.trip.deadline == deadline
        assert plan.store.load()["trip"]["deadline"] == deadline.isoformat()
    run(body())


@pytest.mark.parametrize(("change", "error"), [
    ({"read_only": True}, "read_only_mode"),
])
def test_app_trip_requires_a_writable_selected_vehicle(tmp_path, change, error):
    async def body():
        box = Box(tmp_path)
        plan = await box.start()
        before = plan.trip.snapshot()
        box.set(**change)
        with pytest.raises(DeviceError, match=error):
            await plan.set_trip(NOW + timedelta(hours=3), None, editor="app",
                                expected_revision=plan.choice_revision, expected_vehicle=box.state.vehicle)
        assert plan.trip.snapshot() == before
    run(body())


def test_app_departure_refuses_a_past_instant_and_uninitialized_inputs(tmp_path):
    async def body():
        box = Box(tmp_path)
        plan = await box.start()
        before = plan.trip.snapshot()
        with pytest.raises(DeviceValidationError, match="target_time_not_future"):
            await plan.set_trip(NOW, None, editor="app", expected_revision=plan.choice_revision, expected_vehicle=CAR)
        assert plan.trip.snapshot() == before
        plan.inputs = None
        await plan.set_trip(NOW + timedelta(hours=3), None, editor="app", expected_revision=plan.choice_revision, expected_vehicle=CAR)
        assert plan.trip.deadline == NOW + timedelta(hours=3)
    run(body())


def test_edit_revision_survives_restart_and_ignores_automatic_completion(tmp_path):
    async def body():
        box = Box(tmp_path)
        plan = await box.start()
        revision = plan.choice_revision
        selection = dp.DepartureState.restore(plan.snapshot()).selection()
        plan.trip.finish("late")
        assert plan.choice_revision == revision
        await plan._save()
        restored = box.controller()
        await restored.initialize()
        assert dp.DepartureState.restore(restored.snapshot()).selection() == selection
        await restored.set_trip(NOW + timedelta(hours=6), "manual", expected_selection=selection)
        assert restored.choice_revision != revision
        with pytest.raises(DeviceError, match="soc_goal_source_changed"):
            await restored.set_trip(NOW + timedelta(hours=8), "manual", expected_selection=selection)
    run(body())


@pytest.mark.parametrize("invalid", [None, 1, "not-a-revision"])
def test_invalid_edit_revision_is_not_restored_or_published(tmp_path, invalid):
    async def body():
        box = Box(tmp_path)
        plan = await box.start()
        raw = plan.snapshot()
        raw["edit_revision"] = invalid
        with pytest.raises(ValueError, match="edit revision"):
            dp.DepartureState.restore(raw)
        saved = plan.store.load()
        saved["edit_revision"] = invalid
        plan.store.save(saved)
        restarted = box.controller()
        await restarted.initialize()
        assert restarted.trip.deadline is None
        assert restarted.inputs is None
    run(body())


def test_lower_car_limit_replans_after_two_minutes_of_measured_delivery(tmp_path):
    async def body():
        box = Box(tmp_path)
        plan = await box.start()
        await plan.tick()  # Readback confirms the initial 16 A offer.
        assert box.state.applied_a == 16
        assert plan.forecast["full_power_kw"] is None
        # Drawing since the first reading; two minutes later it teaches.
        for seconds in (60, 180):
            at = NOW + timedelta(seconds=seconds)
            box.set(now=at, total_kwh=100 + 5.5 * seconds / 3600, meter_at=at.timestamp())
            await plan.tick()
        await plan.tick()
        assert plan.forecast["full_power_kw"] == 5.5
        assert plan.status == "unreachable"
        assert plan.forecast["level_at_departure"] < 80
    run(body())


@pytest.mark.parametrize(("unknown", "handover"), [(False, True), (False, False), (True, True)])
def test_a_withdrawn_plan_still_ends_its_pause_when_the_guest_start_never_ran(tmp_path, unknown, handover):
    async def go():
        box = Box(tmp_path)
        plan = await box.start(hours=10)
        assert plan.plan_paused
        # The guest's start waits: the plan's pause is still on the wallbox.
        box.set(guest_mode=True, pause_requested=None if unknown else True)
        await plan.tick()
        await plan.set_trip(None, None, withdraw=True, vehicle_handover=handover)
        assert plan.plan_paused
        box.set(guest_mode=False, present=False, pause_requested=True)
        await plan.tick()
        await plan.tick()
        assert (box.resumes, plan.plan_paused) == (1, False)

    run(go())


@pytest.mark.parametrize("edited", [False, True])
def test_a_time_withdrawn_during_a_guest_ends_with_the_guest_unless_set_since(tmp_path, edited):
    async def go():
        box = Box(tmp_path)
        plan = await box.start(hours=10)
        kept = plan.trip.deadline
        box.set(guest_mode=True)
        await plan.tick()
        # Another car is selected: the guest keeps the time meanwhile.
        await plan.set_trip(None, None, withdraw=True, vehicle_handover=True)
        assert (plan.trip.deadline, plan.withdrawn, plan.snapshot()["withdrawn"]) == (kept, True, True)
        # The mark survives a restart of the service.
        box.plan = plan = box.controller()
        await plan.initialize()
        assert plan.withdrawn
        if edited:
            await plan.set_trip(kept + timedelta(hours=1), None)
            assert not plan.withdrawn
        revision = plan.edit_revision
        box.set(guest_mode=False)
        await plan.tick()
        # No other car inherits a time nobody set for it.
        assert plan.trip.deadline == (kept + timedelta(hours=1) if edited else None)
        assert not plan.withdrawn
        assert (plan.edit_revision != revision) is (not edited)

    run(go())


def test_after_a_restart_a_guest_start_that_still_waits_leaves_the_pause_the_plans(tmp_path):
    async def go():
        box = Box(tmp_path)
        plan = await box.start(hours=10)
        box.plan = plan = box.controller()
        await plan.initialize()
        box.set(guest_mode=True)
        await plan.tick()
        assert plan.plan_paused
        box.set(guest_mode=False, present=False)
        await plan.tick()
        await plan.tick()
        assert (box.resumes, plan.plan_paused) == (1, False)

    run(go())


def test_a_pause_the_guests_start_ended_is_given_up_for_good(tmp_path):
    async def go():
        box = Box(tmp_path)
        plan = await box.start(hours=10)
        box.set(guest_mode=True, paused=False, pause_requested=False)
        await plan.tick()
        assert not plan.plan_paused
        # Saved: a restart does not bring the pause back as the plan's.
        box.plan = plan = box.controller()
        await plan.initialize()
        assert not plan.plan_paused
        box.set(guest_mode=False, present=False, paused=True, pause_requested=True)
        await plan.tick()
        await plan.tick()
        assert box.resumes == 0

    run(go())
