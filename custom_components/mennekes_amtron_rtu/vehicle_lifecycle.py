"""Start, stop and switch the observers belonging to one selected vehicle."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError

from . import vehicle_setup
from .charge_loss_const import CONF_CHARGE_LOSS_SOURCE, LOSS_SOURCE_DISABLED
from .charge_loss_observer import ChargeLossObserver
from .charge_watch import loss_vehicle_options
from .data import MennekesAmtronRuntimeData
from .departure_const import CONF_DEPARTURE_RESET_PENDING, departure_is_enabled
from .departure_observer import DepartureObserver
from .device.client_errors import AmtronBusError
from .device.const import DOMAIN
from .entry_types import MennekesAmtronConfigEntry
from .vehicle_detection import VehicleDetectionObserver
from .vehicle_profiles import (
    CONF_VEHICLE_AUTO_SELECTION,
    CONF_VEHICLE_LIMIT_USE_PROFILE,
    CONF_VEHICLE_PROFILE_ID,
    CONF_VEHICLE_SOC_USE_PROFILE,
    SELECTION_KEYS,
    vehicle_options,
    vehicle_soc_is_configured,
    without_selection,
)
from .vehicle_soc import VehicleSocObserver
from .vehicle_soc_const import CONF_VEHICLE_CHARGE_LIMIT_ENTITY, CONF_VEHICLE_SOC_ENTITY
from .vehicle_sources import resolve_telemetry_source
from .vehicle_targets import VehicleTargetMemory

_LOGGER = logging.getLogger(__name__)


async def async_start_vehicle(
    hass: HomeAssistant, entry: MennekesAmtronConfigEntry, options: dict[str, Any],
    validate_vehicle_selection: Callable[[], None],
) -> None:
    """Start the observers that belong to the selected vehicle."""
    runtime = entry.runtime_data
    # A repair must remain reachable even if source binding/configuration is
    # deliberately refused by the quarantined service. Rebuild after reset.
    if vehicle_setup.service_intent_rejected(runtime.client):
        return
    control, coordinator, client = runtime.control, runtime.coordinator, runtime.client
    validate_vehicle_selection()
    runtime.vehicle_telemetry = resolve_telemetry_source(hass, options)
    if vehicle_soc_is_configured(options) or control.soc_goal.source is not None:
        memory = VehicleTargetMemory(hass, entry.entry_id, runtime.identity.serial_number or "")
        await memory.async_load()
        observer = VehicleSocObserver(
            hass, control, coordinator,
            options.get(CONF_VEHICLE_SOC_ENTITY),
            options.get(CONF_VEHICLE_CHARGE_LIMIT_ENTITY),
            telemetry=runtime.vehicle_telemetry,
            use_vehicle_soc=options.get(CONF_VEHICLE_SOC_USE_PROFILE) is True,
            use_vehicle_limit=options.get(CONF_VEHICLE_LIMIT_USE_PROFILE) is True,
            profile_id=options.get(CONF_VEHICLE_PROFILE_ID),
            memory=memory,
            binding=runtime.vehicle_binding,
        )
        runtime.vehicle_soc = observer
        try:
            await observer.async_start()
        except (AmtronBusError, HomeAssistantError, OSError) as err:
            vehicle_setup.raise_optional_setup_error(client, err, "soc_goal_unavailable")
    validate_vehicle_selection()
    if vehicle_soc_is_configured(options) and departure_is_enabled(options):
        plan = DepartureObserver(hass, entry)
        runtime.departure_observer = plan
        try:
            await plan.async_start()
        except (OSError, ValueError) as err:
            raise ConfigEntryNotReady(
                translation_domain=DOMAIN, translation_key="departure_state_invalid"
            ) from err
        except (AmtronBusError, HomeAssistantError) as err:
            vehicle_setup.raise_optional_setup_error(client, err, "departure_unavailable")
    loss_enabled = loss_vehicle_options(entry).get(CONF_CHARGE_LOSS_SOURCE, LOSS_SOURCE_DISABLED) != LOSS_SOURCE_DISABLED
    if loss_enabled:
        runtime.charge_loss = ChargeLossObserver(hass, entry)
        await runtime.charge_loss.async_start()
    runtime.vehicle_profile_id = options.get(CONF_VEHICLE_PROFILE_ID)


# How long a cancelled vehicle switch waits for the old car's observers.
VEHICLE_STOP_SECONDS = 30.0


async def _async_stop_vehicle(
    runtime: MennekesAmtronRuntimeData, *, withdraw: bool = False,
) -> None:
    """Stop the selected vehicle's observers; the wallbox keeps running.

    ``withdraw`` ends the car's plan pause when another car takes over.
    """
    runtime.vehicle_profile_id = None
    observer, soc, loss = runtime.departure_observer, runtime.vehicle_soc, runtime.charge_loss
    runtime.departure_observer = runtime.vehicle_soc = runtime.charge_loss = None
    runtime.vehicle_telemetry = None

    async def stop_all() -> None:
        try:
            if observer is not None:
                await observer.async_stop(withdraw=withdraw)
        finally:
            try:
                if soc is not None:
                    await soc.async_stop()
            finally:
                if loss is not None:
                    await loss.async_stop()

    # The runtime no longer names them, so nobody else would stop them: an
    # unload that cancels the switch waits until all of them have stopped.
    # A stop that hangs is cancelled after a while; the ones after it still run.
    stopping = asyncio.create_task(stop_all(), name="amtron_vehicle_stop")
    try:
        await asyncio.shield(stopping)
    except asyncio.CancelledError:
        if not (await asyncio.wait({stopping}, timeout=VEHICLE_STOP_SECONDS))[0]:
            stopping.cancel()
            await asyncio.wait({stopping})
        if not stopping.cancelled() and (error := stopping.exception()) is not None:
            _LOGGER.debug("Stopping the previous car failed", exc_info=error)
        raise


def _selection(entry: MennekesAmtronConfigEntry) -> dict[str, Any]:
    return {
        key: entry.options.get(key) for key in SELECTION_KEYS if key != CONF_DEPARTURE_RESET_PENDING
    }


def remember_vehicle(entry: MennekesAmtronConfigEntry) -> None:
    """Record what the running observers were started for."""
    runtime = entry.runtime_data
    runtime.vehicle_base_options = without_selection(entry.options)
    runtime.vehicle_selection = _selection(entry)


async def async_apply_selection(
    hass: HomeAssistant, entry: MennekesAmtronConfigEntry, *, on_cancel: Callable[[], None],
) -> bool:
    """Apply a vehicle-only change or request an entry reload."""
    runtime = entry.runtime_data
    if (
        vehicle_setup.service_intent_rejected(runtime.client)
        or runtime.entry_data != dict(entry.data)
        or runtime.vehicle_base_options != without_selection(entry.options)
    ):
        return False
    selection = _selection(entry)
    if selection == runtime.vehicle_selection and entry.options.get(CONF_DEPARTURE_RESET_PENDING) is not True:
        return True
    # Like at setup, a poll during the switch must not retry the previous
    # car's stop before the new car's source has been bound or cleared.
    runtime.vehicle_switching = True
    try:
        await vehicle_setup.async_park_trip(hass, entry)
        # The same car, e.g. only automatic selection switched: its trip and
        # its plan's pause stay with it.
        same_car = (
            vehicle_options(entry.options).get(CONF_VEHICLE_PROFILE_ID) == runtime.vehicle_profile_id
            and entry.options.get(CONF_DEPARTURE_RESET_PENDING) is not True
        )
        await _async_stop_vehicle(runtime, withdraw=not same_car)
        auto = entry.options.get(CONF_VEHICLE_AUTO_SELECTION) is True
        if not auto and runtime.vehicle_detection is not None:
            runtime.vehicle_detection.stop()
            runtime.vehicle_detection = None
        await vehicle_setup.async_retain_trips(hass, entry)
        await vehicle_setup.async_cancel_old_trip(hass, entry)
        options = vehicle_options(entry.options)
        if runtime.vehicle_binding is not None:
            # Its rest state still judges the previous car until the next poll.
            runtime.vehicle_binding.refresh()
        await async_start_vehicle(hass, entry, options, lambda: None)
        if auto and runtime.vehicle_detection is None:
            runtime.vehicle_detection = VehicleDetectionObserver(hass, entry)
            runtime.vehicle_detection.start()
    except asyncio.CancelledError:
        # Only a cancellation during handover can leave partially stopped observers.
        on_cancel()
        raise
    except Exception:
        # Any failure falls back to a full reload, which retries the setup.
        _LOGGER.debug("Vehicle switch needs a reload", exc_info=True)
        await _async_stop_vehicle(runtime)
        return False
    finally:
        runtime.vehicle_switching = False
    runtime.vehicle_selection = selection
    runtime.coordinator.async_update_listeners()
    return True
