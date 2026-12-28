"""Forward optional vehicle percentages without polling or controlling the car."""

from __future__ import annotations

import asyncio
import logging
import math
from contextlib import suppress
from copy import copy
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    EventStateReportedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_state_report_event,
)
from homeassistant.util import dt as dt_util

from .device.client_errors import AmtronBusError
from .device.errors import DeviceError
from .device.notice import FailureNotice
from .device.soc_choice import READING_SECONDS, SOC_AGE_LIMIT
from .device.soc_goal import SocGoal
from .exceptions import service_validation_error
from .model_store import PendingSaves
from .vehicle_sources import VehicleTelemetry, VehicleTelemetrySource

if TYPE_CHECKING:
    from collections.abc import Coroutine

    from .coordinator import ServiceCoordinator
    from .vehicle_binding import VehicleBinding
    from .vehicle_targets import VehicleTargetMemory

_LOGGER = logging.getLogger(__name__)
# An unchanged level is renewed in the service well before it forgets it.
SOC_RENEW_SECONDS = READING_SECONDS / 3


class SocControl(Protocol):
    """The source-bound percentage-goal operations of the service."""

    @property
    def supports_soc_goal(self) -> bool: ...

    @property
    def soc_goal(self) -> SocGoal: ...

    async def async_configure_soc(self, source: str | None, *, maximum_required: bool = False) -> None: ...

    async def async_observe_soc(
        self, soc: float | None, maximum: float | None = None, *, source: str,
        soc_age: float | None = None,
    ) -> None: ...

    async def async_set_soc_goal(
        self, value: float, *, source: str,
        soc: float | None = None, maximum: float | None = None, soc_age: float | None = None,
    ) -> None: ...

    async def async_end_soc_stop_pause(self) -> None: ...


@runtime_checkable
class TransactionalSocControl(Protocol):
    """The transaction operations of the service, beyond the plain goal calls."""

    @property
    def soc_goal_revision(self) -> str | None: ...

    @property
    def soc_goal_resolution_pending(self) -> bool: ...

    @property
    def soc_goal_resolution_fenced(self) -> bool: ...

    def abandon_fenced_soc_goal(self) -> None: ...

    async def async_resolve_soc_goal(self) -> str: ...

    async def async_observe_soc(
        self, soc: float | None, maximum: float | None = None, *, source: str,
        expected_soc_revision: str | None = None, soc_age: float | None = None,
    ) -> None: ...


def vehicle_percentage(state: State | None, *, limit: bool = False) -> float | None:
    """Read reported percentages; unavailable/restored data has no authority."""
    if state is None or state.attributes.get("restored") is True:
        return None
    if state.attributes.get("unit_of_measurement") not in (None, "%"):
        return None
    try:
        value = float(state.state.removesuffix("%").strip())
    except ValueError:
        return None
    if not math.isfinite(value) or not 0 <= value <= 100 or (limit and value == 0):
        return None
    return value


@dataclass(frozen=True, slots=True)
class _Observation:
    soc: float | None
    maximum: float | None
    # When the car last reported this level. Not part of the values: a
    # repeated report says the same.
    soc_reported: datetime | None = field(default=None, compare=False)

    @property
    def soc_age(self) -> float | None:
        """Seconds since the car reported the level, for the service to judge."""
        if self.soc is None or self.soc_reported is None:
            return None
        return min(max(0.0, (dt_util.utcnow() - self.soc_reported).total_seconds()), SOC_AGE_LIMIT)

    @property
    def judged(self) -> float | None:
        """The level a target may be judged on, as the service judges it: a recent one."""
        age = self.soc_age
        return self.soc if age is None or age <= READING_SECONDS else None


class _Observations:
    """Fold with the real model, retaining at most two outgoing observations."""

    def __init__(self, model: SocGoal, source: str | None, revision: str | None = None) -> None:
        self.model = copy(model)
        self.model.configure_source(source)
        self.revision = revision
        self.minimum: float | None = None
        self.maximum: float | None = None
        self.reached: _Observation | None = None
        self.latest = _Observation(None, None)

    def add(self, observation: _Observation) -> None:
        level = observation.judged
        self.model.observe(level, observation.maximum)
        if self.model.status != "reached":
            self.reached = None
        elif level is not None and level >= self.model.target_percent:
            # Also when a raised limit ended the latch and this charge level
            # reached the higher target at once.
            self.reached = observation
        if observation.maximum is not None:
            self.minimum = (
                min(self.minimum, observation.maximum)
                if self.minimum is not None else observation.maximum
            )
            self.maximum = observation.maximum
        self.latest = observation

    def outgoing(self) -> tuple[_Observation, ...]:
        # Preserve a temporary cap reduction without comparing it against an
        # earlier SoC that was never current with that cap. Only the pure model
        # may tell us that an actually observed combination reached the goal.
        # A target following a raised car limit can end that reach again; then
        # the stale reaching SoC must not latch the newer target.
        level = (
            self.reached if self.reached is not None and self.model.status == "reached"
            else self.latest
        )
        current = _Observation(level.soc, self.maximum, level.soc_reported)
        if self.minimum is not None and self.minimum != self.maximum:
            return _Observation(None, self.minimum), current
        return (current,)

    def combine(self, other: _Observations) -> _Observations:
        for observation in other.outgoing():
            self.add(observation)
        self.latest = other.latest
        return self


class VehicleSocObserver:
    """One bounded event worker; missing inputs leave charging unchanged."""

    def __init__(
        self, hass: HomeAssistant, control: SocControl,
        coordinator: ServiceCoordinator,
        soc_entity: str | None, limit_entity: str | None = None,
        *, telemetry: VehicleTelemetrySource | None = None,
        use_vehicle_soc: bool = False, use_vehicle_limit: bool = False,
        profile_id: str | None = None,
        memory: VehicleTargetMemory | None = None,
        binding: VehicleBinding | None = None,
    ) -> None:
        self._hass = hass
        self._memory = memory
        self._saves = PendingSaves()
        # While another car may be plugged in, this car's data has no say.
        self._binding = binding
        self._rest_task: asyncio.Task[None] | None = None
        # The wallbox was empty since: a reached target may be an earlier
        # plug-in's, judged again on what the car reports.
        self._earlier_reach = False
        # A released reach whose stop pause is still to be ended.
        self._pause_owed = False
        # Record targets only after a remembered one had its chance: binding
        # a new vehicle source resets the goal before it can be restored.
        self._remembering = False
        self._restore_task: asyncio.Task[None] | None = None
        self._control = control
        self._coordinator = coordinator
        self._soc_entity = soc_entity
        self._limit_entity = limit_entity
        self._telemetry = telemetry
        self._use_vehicle_soc = use_vehicle_soc
        self._use_vehicle_limit = use_vehicle_limit
        self.source = f"{soc_entity}|{limit_entity or ''}" if soc_entity else None
        if use_vehicle_soc:
            self.source = f"vehicle:{telemetry.source_key}" if telemetry is not None else None
        if self.source is not None and use_vehicle_limit:
            self.source += f"|maximum:{telemetry.source_key if telemetry is not None else 'unavailable'}"
        # A profile keeps its target even if its source description changes,
        # for example once a vehicle's identity resolves after a restart.
        self._memory_key = self.source
        if self.source is not None and profile_id:
            self.source = f"profile:{profile_id}:{self.source}"
            self._memory_key = f"profile:{profile_id}"
        self._unsubscribers: list[CALLBACK_TYPE] = []
        self._pending: _Observations | None = None
        self._inflight: _Observations | None = None
        self._previous_target_model: SocGoal | None = None
        self._previous_target_revision: str | None = None
        self._target_model: SocGoal | None = None
        self._target_pending: _Observations | None = None
        self._last_sent: _Observation | None = None
        # When the car's level last reached the service: the service counts
        # it as known for READING_SECONDS after the car reported it.
        self._sent_at: float | None = None
        self._task: asyncio.Task[None] | None = None
        self._command_lock = asyncio.Lock()
        self._configured = False
        self._stopping = False
        self._target_choice_generation = 0
        self._notice = FailureNotice(_LOGGER, "Vehicle charge target")
        self._was_available = coordinator.last_update_success

    def _resting(self) -> bool:
        return self._binding is not None and self._binding.resting

    @property
    def latest_soc(self) -> float | None:
        if self._resting():
            return None
        if self._use_vehicle_soc:
            return self._telemetry.snapshot.soc_percent if self._telemetry is not None else None
        return vehicle_percentage(
            self._hass.states.get(self._soc_entity) if self._soc_entity else None,
        )

    @property
    def latest_soc_reading(self) -> tuple[float, datetime] | None:
        """The charge level with the time its source first reported this value.

        A source repeating an unchanged value says nothing new about the car.
        """
        if self._resting():
            return None
        if self._use_vehicle_soc:
            reading = self._telemetry.snapshot if self._telemetry is not None else None
            value = reading.soc_percent if reading is not None else None
            reported = reading.soc_reported_at if reading is not None else None
        else:
            state = self._hass.states.get(self._soc_entity) if self._soc_entity else None
            value = vehicle_percentage(state)
            reported = state.last_changed if state is not None else None
        return (value, reported) if value is not None and reported is not None else None

    @property
    def latest_soc_reported(self) -> datetime | None:
        """When the source last reported the charge level, also an unchanged one."""
        if self._use_vehicle_soc:
            return self._telemetry.snapshot.soc_last_reported if self._telemetry is not None else None
        state = self._hass.states.get(self._soc_entity) if self._soc_entity else None
        return state.last_reported if vehicle_percentage(state) is not None and state is not None else None

    def _current(self) -> _Observation:
        return _Observation(self.latest_soc, self.maximum, self.latest_soc_reported)

    @property
    def maximum(self) -> float | None:
        if self._use_vehicle_limit:
            return self._telemetry.snapshot.maximum_percent if self._telemetry is not None else None
        return vehicle_percentage(
            self._hass.states.get(self._limit_entity) if self._limit_entity else None,
            limit=True,
        )

    async def async_start(self) -> None:
        """Bind the source before accepting observations; fail setup if binding fails."""
        self._unsubscribers.append(
            self._coordinator.async_add_listener(self._coordinator_updated),
        )
        if self._binding is not None:
            self._unsubscribers.append(self._binding.subscribe(self._binding_changed))
        observed_values = self._current()
        if self._telemetry is not None and (self._use_vehicle_soc or self._use_vehicle_limit):
            @callback
            def telemetry_changed(value: VehicleTelemetry) -> None:
                nonlocal observed_values
                observed_values = _Observation(
                    value.soc_percent if self._use_vehicle_soc else observed_values.soc,
                    value.maximum_percent if self._use_vehicle_limit else observed_values.maximum,
                    value.soc_last_reported if self._use_vehicle_soc else observed_values.soc_reported,
                )
                self._queue_observation(observed_values)

            self._unsubscribers.append(self._telemetry.subscribe(telemetry_changed))
        entities = []
        if self._soc_entity and not self._use_vehicle_soc:
            entities.append(self._soc_entity)
        if self._limit_entity and not self._use_vehicle_limit:
            entities.append(self._limit_entity)
        if entities:

            @callback
            def observed(event: Event[EventStateChangedData] | Event[EventStateReportedData]) -> None:
                nonlocal observed_values
                # Use the event's value, not a newer global state written by
                # another listener before this event reaches our callback.
                state = event.data["new_state"]
                soc = vehicle_percentage(state)
                observed_values = (
                    _Observation(soc, observed_values.maximum, state.last_reported if soc is not None and state is not None else None)
                    if event.data["entity_id"] == self._soc_entity else
                    _Observation(
                        observed_values.soc, vehicle_percentage(state, limit=True), observed_values.soc_reported,
                    )
                )
                self._queue_observation(observed_values)

            self._unsubscribers.extend((
                async_track_state_change_event(self._hass, entities, observed),
                async_track_state_report_event(self._hass, entities, observed),
            ))
        try:
            if self._control.supports_soc_goal:
                async with self._command_lock:
                    await self._control.async_configure_soc(self.source, maximum_required=self._limit_entity is not None or self._use_vehicle_limit)
                    self._source_configured()
            self._queue_current()
            if self._task is not None:
                await asyncio.shield(self._task)
            if self._restore_task is not None:
                await asyncio.shield(self._restore_task)
        except BaseException:
            await self.async_stop()
            raise
        if self._resting():
            # The binding announced an unconfirmed car before this start.
            self._binding_changed()
        self._follow_wallbox()

    @callback
    def _coordinator_updated(self) -> None:
        available = self._coordinator.last_update_success
        recovered = available and not self._was_available
        self._was_available = available
        if recovered or getattr(self._control, "soc_configuration_required", False) is True:
            self._configured = False
        if recovered or not self._configured:
            self._last_sent = None
            self._queue_current()
        self._ensure_task()
        self._remember_target()
        self._follow_wallbox()

    @callback
    def _follow_wallbox(self) -> None:
        """Judge a target reached at an earlier plug-in on the car's current level.

        A reach belongs to its connection. Once the wallbox was empty, a
        current level below the target releases it, so the car charges at the
        next plug-in; an older level changes nothing, as everywhere else. The
        reach counts for that plug-in again once the car reports a level at or
        above the target while plugged in.
        """
        if self._stopping or self.source is None or not self._coordinator.last_update_success:
            return
        meter = self._coordinator.current_data().charge_meter
        present = meter["present"] if meter is not None else None
        if present is False:
            self._earlier_reach = True
        if self._pause_owed:
            self._start_rest(self._async_end_owed_pause())
            return
        if not self._earlier_reach or present is None or self._resting():
            return
        goal = self._control.soc_goal
        if goal.source != self.source or goal.status != "reached":
            if present:
                # Not reached when the car came: a reach from now on is this plug-in's.
                self._earlier_reach = False
            return
        current = self._current()
        level = current.judged
        if level is None:
            return
        if level < goal.target_percent:
            self._start_rest(self._async_release_reached(earlier=level))
            return
        reported, plugged_at = current.soc_reported, meter["plugged_at"] if meter is not None else None
        if present and reported is not None and plugged_at is not None and reported.timestamp() >= plugged_at:
            self._earlier_reach = False

    def _start_rest(self, work: Coroutine[Any, Any, None]) -> None:
        if self._rest_task is None or self._rest_task.done():
            self._rest_task = self._hass.async_create_task(work, "amtron_vehicle_rest", eager_start=False)
        else:
            work.close()

    @callback
    def _binding_changed(self) -> None:
        if self._stopping:
            return
        if not self._resting():
            # The car confirmed: its current data applies again.
            self._last_sent = None
            self._queue_current()
        else:
            self._start_rest(self._async_release_reached())

    async def _async_release_reached(self, *, earlier: float | None = None) -> None:
        """Let a reached target not stop a car that may be another one, or that reports less.

        Setting the same target again ends the reach, judged on the level of
        a confirmed car; the stop pause it wrote ends too, unless a current
        was set since, a pause by hand included. The target is reached again
        once the confirmed car reports a level at or above it. ``earlier``:
        the level below the target that a car reported after an unplug.
        """
        goal = self._control.soc_goal
        if self.source is None or goal.source != self.source or goal.status != "reached":
            return
        stopped = goal.stop_requested
        try:
            # The chosen value again, which a pressing limit leaves in place.
            await self.async_set_target(goal.chosen_percent, automatic=True)
        except (HomeAssistantError, DeviceError, AmtronBusError, OSError) as err:
            _LOGGER.debug("Reached charge target not released: %s", err)
            return
        if earlier is None:
            _LOGGER.info("Vehicle charge target: reached target released, the car at the wallbox is not confirmed")
        else:
            _LOGGER.info(
                "Vehicle charge target: reached target released (the car reports %.0f%% after an unplug)", earlier,
            )
        if stopped:
            self._pause_owed = True
            await self._async_end_owed_pause()

    async def _async_end_owed_pause(self) -> None:
        """End the stop pause of a released reach; tried again with the next update.

        Whose pause it is, the service decides: one set since stays.
        """
        try:
            await self._control.async_end_soc_stop_pause()
        except (HomeAssistantError, DeviceError, AmtronBusError, OSError) as err:
            _LOGGER.debug("Stop pause of a released charge target not ended: %s", err)
            return
        self._pause_owed = False

    @callback
    def _source_configured(self) -> None:
        self._configured = True
        self._remember_target()

    async def _async_restore_target(self) -> None:
        """Give a reselected vehicle its own target instead of none.

        A restore that is refused, by a car limit that is unavailable for now
        or a service that does not answer, keeps the remembered target and is
        tried again at the next update. A target chosen meanwhile, here or in
        the app, ends that; from then on the chosen one is remembered.
        """
        refused = False
        try:
            goal = self._control.soc_goal
            remembered = None
            if self._memory and self.source and self._memory_key:
                remembered = self._memory.recall(self._memory_key)
            if remembered and not self._stopping and goal.status == "disabled" and not self.target_choice_generation:
                if getattr(self._control, "read_only", False) is True:
                    # A read-only owner refuses the command: nothing to send.
                    refused = True
                else:
                    try:
                        # As chosen: the car's limit presses it down by itself.
                        await self.async_set_target(remembered, automatic=True)
                    except (HomeAssistantError, DeviceError, AmtronBusError, OSError) as err:
                        _LOGGER.debug("Remembered vehicle charge target not restored: %s", err)
                        refused = True
        finally:
            if refused and not self._stopping:
                self._restore_task = None
            else:
                self._remembering = True
                self._remember_target()

    @callback
    def _remember_target(self) -> None:
        if self._stopping or self._memory is None or self.source is None or not self._configured:
            return
        goal = self._control.soc_goal
        # A service snapshot can still show the previous source after binding.
        if goal.source != self.source:
            return
        if not self._remembering:
            if self._restore_task is None:
                self._restore_task = self._hass.async_create_task(
                    self._async_restore_target(), "amtron_vehicle_target", eager_start=False,
                )
            return
        if self._memory_key is not None and self._memory.remember(self._memory_key, goal.chosen_percent):
            self._saves.start(self._hass, self._memory.async_save(), "amtron_vehicle_target_memory")

    @callback
    def _queue_current(self) -> None:
        self._queue_observation(self._current())

    @callback
    def _queue_observation(self, observation: _Observation) -> None:
        """Queue what the car said.

        An unchanged level is new information only as a sign of life: a new
        report of the level itself renews it in the service before the service
        forgets it, so a target chosen in the app meanwhile is judged on it.
        A report of the limit, or a poll, carries the level with its own age
        and renews nothing.
        """
        if self._stopping or self._resting():
            return
        if self._target_model is not None:
            if self._target_pending is None:
                self._target_pending = _Observations(self._target_model, self.source)
            self._target_pending.add(observation)
        if self._pending is None and observation == self._last_sent and not self._renews(observation):
            return
        if self._pending is None:
            model = (
                self._previous_target_model or
                (self._inflight.model if self._inflight is not None else self._control.soc_goal)
            )
            revision = (
                self._previous_target_revision if self._previous_target_model is not None else
                self._inflight.revision if self._inflight is not None else
                getattr(self._control, "soc_goal_revision", None)
            )
            self._pending = _Observations(model, self.source, revision)
        self._pending.add(observation)
        self._ensure_task()

    def _renews(self, observation: _Observation) -> bool:
        """A newer report renews the level once the service's copy has aged."""
        sent = self._last_sent
        if sent is None or self._sent_at is None or observation.soc_reported is None:
            return False
        if sent.soc_reported is None:
            # The service took it as reported when it arrived.
            return self._hass.loop.time() - self._sent_at >= SOC_RENEW_SECONDS
        return (
            observation.soc_reported > sent.soc_reported
            and (dt_util.utcnow() - sent.soc_reported).total_seconds() >= SOC_RENEW_SECONDS
        )

    @callback
    def _ensure_task(self) -> None:
        if (
            not self._stopping and (not self._configured or self._pending is not None or self._resolution_pending()) and self._task is None
            and self._control.supports_soc_goal
        ):
            self._task = self._hass.async_create_task(
                self._run(), "amtron_vehicle_soc", eager_start=False,
            )

    async def _run(self) -> None:
        try:
            while (not self._configured or self._pending is not None or self._resolution_pending()) and not self._stopping:
                async with self._command_lock:
                    if not self._configured:
                        try:
                            await self._control.async_configure_soc(self.source, maximum_required=self._limit_entity is not None or self._use_vehicle_limit)
                        except (HomeAssistantError, DeviceError, AmtronBusError, OSError) as err:
                            self._notice.failed("cannot be configured", type(err).__name__)
                            return
                        self._source_configured()
                    if self._resolution_pending():
                        transaction = self._transaction_control()
                        if transaction is None:
                            return
                        try:
                            outcome = await transaction.async_resolve_soc_goal()
                        except (HomeAssistantError, DeviceError, AmtronBusError, OSError):
                            return
                        if outcome == "unknown":
                            return
                        if outcome == "applied":
                            self._pending = self._target_pending
                            if self._pending is not None:
                                self._pending.revision = getattr(self._control, "soc_goal_revision", None)
                        elif outcome == "superseded":
                            self._pending = None
                            self._last_sent = None
                        self._clear_target_models()
                        if outcome == "superseded":
                            self._queue_current()
                    observations = self._pending
                    self._pending = None
                    if observations is None:
                        continue
                    revision = getattr(self._control, "soc_goal_revision", None)
                    if observations.revision is not None and revision != observations.revision:
                        self._last_sent = None
                        self._queue_current()
                        continue
                    self._inflight = observations
                    try:
                        if self.source is not None:
                            for observation in observations.outgoing():
                                transaction = self._transaction_control()
                                if observations.revision is not None and transaction is not None:
                                    await transaction.async_observe_soc(
                                        observation.soc, observation.maximum, source=self.source,
                                        expected_soc_revision=observations.revision,
                                        soc_age=observation.soc_age,
                                    )
                                else:
                                    await self._control.async_observe_soc(
                                        observation.soc, observation.maximum, source=self.source,
                                        soc_age=observation.soc_age,
                                    )
                    except (HomeAssistantError, DeviceError, AmtronBusError, OSError) as err:
                        self._pending = (
                            observations.combine(self._pending)
                            if self._pending is not None else observations
                        )
                        self._notice.failed("cannot be updated", type(err).__name__)
                        return
                    self._last_sent = observations.latest
                    self._sent_at = self._hass.loop.time()
                    self._notice.recovered("updated again")
        finally:
            self._inflight = None
            self._task = None
            self._remember_target()

    @property
    def target_choice_generation(self) -> int:
        return self._target_choice_generation

    async def async_set_target(
        self, value: float, *, automatic: bool = False, expected_choice: int | None = None,
    ) -> None:
        """Use the current sources atomically when the user chooses a target."""
        if not automatic:
            self._target_choice_generation = self.target_choice_generation + 1
        if self._stopping or self.source is None:
            raise service_validation_error("soc_goal_unavailable")
        if self._task is not None:
            await asyncio.shield(self._task)
        async with self._command_lock:
            if self._stopping or (expected_choice is not None and expected_choice != self.target_choice_generation):
                raise service_validation_error("soc_goal_unavailable")
            if self._resolution_pending():
                transaction = self._transaction_control()
                if transaction is None or not transaction.soc_goal_resolution_fenced:
                    raise service_validation_error("soc_goal_unavailable")
                # The service has fenced the earlier request. An explicit new
                # selection supersedes its unknown outcome and both folds.
                transaction.abandon_fenced_soc_goal()
                self._pending = None
                self._last_sent = None
                self._clear_target_models()
            if (
                value > 0 and (self._limit_entity is not None or self._use_vehicle_limit)
                and self.maximum is None
                and self._control.soc_goal.maximum_percent is None
            ):
                raise service_validation_error("soc_goal_limit_unavailable")
            previous = self._pending
            self._pending = None
            current = self._current()
            soc, maximum = current.judged, current.maximum
            limit = maximum if maximum is not None else self._control.soc_goal.maximum_percent
            if not automatic and value > 0 and value == limit:
                # Picked at the top of the scale: the car's limit, wherever
                # it goes. Only a choice by hand means that.
                value = 100.0
            self._previous_target_model = copy(self._control.soc_goal)
            self._previous_target_revision = getattr(self._control, "soc_goal_revision", None)
            original = self._previous_target_model.snapshot()
            candidate_model = copy(self._previous_target_model)
            candidate: SocGoal | None
            try:
                candidate_model.set_target(value, soc, maximum)
            except ValueError:
                # The control remains responsible for validating the request.
                candidate = None
            else:
                candidate = candidate_model
            self._target_model = candidate
            self._target_pending = None
            try:
                await self._control.async_set_soc_goal(
                    value, source=self.source,
                    soc=current.soc, maximum=maximum, soc_age=current.soc_age,
                )
            except BaseException:
                if self._resolution_pending():
                    if previous is not None:
                        self._pending = previous.combine(self._pending) if self._pending is not None else previous
                elif (
                    candidate is not None and candidate.snapshot() != original
                    and self._control.soc_goal.snapshot() == candidate.snapshot()
                ):
                    # A cancelled or uncertain write can still publish its
                    # candidate; preserve evidence against that live target.
                    self._pending = self._target_pending
                elif previous is not None:
                    self._pending = (
                        previous.combine(self._pending) if self._pending is not None else previous
                    )
                raise
            else:
                # Events received while the command was in flight were also
                # folded against the requested target. A remote snapshot can
                # still contain the old goal until the response arrives.
                if candidate is not None:
                    self._pending = self._target_pending
                    if self._pending is not None:
                        self._pending.revision = getattr(self._control, "soc_goal_revision", None)
            finally:
                if not self._resolution_pending():
                    self._clear_target_models()
                self._ensure_task()
                self._remember_target()

    def _resolution_pending(self) -> bool:
        transaction = self._transaction_control()
        return transaction is not None and transaction.soc_goal_resolution_pending

    def _transaction_control(self) -> TransactionalSocControl | None:
        if isinstance(self._control, TransactionalSocControl):
            return self._control
        return None

    def _clear_target_models(self) -> None:
        self._previous_target_model = None
        self._previous_target_revision = None
        self._target_model = None
        self._target_pending = None

    async def async_stop(self) -> None:
        """Detach inputs and finish cancellation before this owner is unloaded."""
        self._stopping = True
        for unsubscribe in self._unsubscribers:
            unsubscribe()
        self._unsubscribers.clear()
        self._pending = None
        for task in (self._task, self._restore_task, self._rest_task):
            if task is not None and not task.done():
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
        await self._saves.async_wait()
