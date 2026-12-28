"""Manage stored vehicle trips and classify setup failures during a profile change."""

from __future__ import annotations

import logging
from typing import NoReturn

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryNotReady,
    HomeAssistantError,
)

from .departure_const import (
    CONF_DEPARTURE_RESET_PENDING,
    departure_is_enabled,
)
from .device.client_errors import AmtronBusError
from .device.const import DOMAIN
from .entry_types import MennekesAmtronConfigEntry
from .service_client import (
    ServiceClient,
)
from .vehicle_phases import VehiclePhaseStore
from .vehicle_profiles import (
    CONF_FORGET_PROFILES,
    profile_options,
    profiles,
    vehicle_soc_is_configured,
)
from .vehicle_targets import VehicleTargetStore
from .vehicle_trips import VehicleTripMemory

_LOGGER = logging.getLogger(__name__)


async def async_forget_profiles(hass: HomeAssistant, entry: MennekesAmtronConfigEntry) -> None:
    """Retry deletions after a reload, before any new observers load their data."""
    pending = entry.options.get(CONF_FORGET_PROFILES)
    if not pending or service_intent_rejected(entry.runtime_data.client):
        return
    identity = entry.runtime_data.identity.serial_number or ""
    targets = VehicleTargetStore(hass, entry.entry_id, identity)
    phases = VehiclePhaseStore(hass, entry.entry_id, identity)
    catalog = profiles(entry.options)
    try:
        saved_targets = await targets.async_load()
        saved_phases = await phases.async_load()
        counts = len(saved_targets.targets), len(saved_phases.phases)
        for key in pending:
            if key not in catalog:
                saved_targets.targets.pop(f"profile:{key}", None)
            saved_phases.phases.pop(key, None)
        if len(saved_targets.targets) != counts[0]:
            await targets.async_save(saved_targets)
        if len(saved_phases.phases) != counts[1]:
            await phases.async_save(saved_phases)
        for key in pending:
            await entry.runtime_data.control.async_forget_profile(key)
    except (OSError, ValueError, AmtronBusError, HomeAssistantError) as err:
        _LOGGER.warning("Vehicle: cleanup pending until next setup (%s)", type(err).__name__)
        return
    options = dict(entry.options)
    if options.get(CONF_FORGET_PROFILES) == pending:
        options.pop(CONF_FORGET_PROFILES)
        hass.config_entries.async_update_entry(entry, options=options)


def trip_memory(hass: HomeAssistant, entry: MennekesAmtronConfigEntry) -> VehicleTripMemory:
    return VehicleTripMemory(hass, entry.entry_id, entry.runtime_data.identity.serial_number or "")


async def async_park_trip(hass: HomeAssistant, entry: MennekesAmtronConfigEntry) -> None:
    """Remember the selected car's open trip before another car is selected."""
    runtime = entry.runtime_data
    if runtime.vehicle_profile_id is None or entry.options.get(CONF_DEPARTURE_RESET_PENDING) is not True:
        return
    # A deleted profile's trip is dropped rather than kept for no car.
    # While a guest charges, the one target time is the guest's.
    trip = (
        runtime.departure_observer.goal
        if runtime.departure_observer is not None and runtime.vehicle_profile_id in profiles(entry.options)
        and not runtime.control.guest_active()
        else None
    )
    await trip_memory(hass, entry).async_park(runtime.vehicle_profile_id, trip)


async def async_retain_trips(hass: HomeAssistant, entry: MennekesAmtronConfigEntry) -> None:
    """Drop the parked trips of cars that no longer plan departures.

    Any car can be edited without selecting it. A car whose planning was
    switched off loses its parked trip, so re-enabling never revives it. The
    selected car's observer gives its parked trip back to the service.
    """
    if service_intent_rejected(entry.runtime_data.client):
        return
    await trip_memory(hass, entry).async_retain({
        profile.id for profile in profiles(entry.options).values()
        if vehicle_soc_is_configured(each := profile_options(entry.options, profile))
        and departure_is_enabled(each)
    })


async def async_cancel_old_trip(hass: HomeAssistant, entry: MennekesAmtronConfigEntry) -> None:
    """Withdraw a disabled or replaced trip's current before a car starts."""
    runtime = entry.runtime_data
    if service_intent_rejected(runtime.client) or CONF_DEPARTURE_RESET_PENDING not in entry.options:
        return
    if entry.options.get(CONF_DEPARTURE_RESET_PENDING) is True:
        try:
            # The service still plans the old trip, e.g. after an unload that
            # could not reach it; withdrawing it also ends that plan's pause.
            await runtime.control.async_set_departure_trip(None, None, withdraw=True)
        except (AmtronBusError, HomeAssistantError) as err:
            raise_optional_setup_error(runtime.client, err, "departure_unavailable")
    stored_options = dict(entry.options)
    stored_options.pop(CONF_DEPARTURE_RESET_PENDING)
    # Only a withdrawn trip uses up the authority to withdraw it: a failed
    # reconnect must still cancel the old plan on the next attempt.
    hass.config_entries.async_update_entry(entry, options=stored_options)


def service_intent_rejected(client: ServiceClient) -> bool:
    return client.snapshot.get("control", {}).get("intent_rejected") is True


def raise_optional_setup_error(
    client: ServiceClient, err: Exception, translation_key: str,
) -> NoReturn:
    """Retry transient source setup failures while preserving reauthentication."""
    if isinstance(err, ConfigEntryAuthFailed):
        raise err
    if client.failure_reason == "service_auth_failed":
        raise ConfigEntryAuthFailed(
            translation_domain=DOMAIN, translation_key="service_auth_failed"
        ) from err
    if isinstance(err, ConfigEntryNotReady):
        raise err
    raise ConfigEntryNotReady(
        translation_domain=DOMAIN, translation_key=translation_key
    ) from err
