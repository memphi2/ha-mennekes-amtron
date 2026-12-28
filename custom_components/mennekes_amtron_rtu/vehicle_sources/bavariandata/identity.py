"""Resolve and retain one local BavarianData vehicle across optional sources."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from contextlib import ExitStack

from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    EventStateReportedData,
    HomeAssistant,
    callback,
)
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_state_report_event,
)

DOMAIN = "bavariandata"


def bavarian_vehicle_vin(hass: HomeAssistant, device_id: object) -> str | None:
    """Resolve a real vehicle, never BavarianData's account-wide debug device.

    BavarianData identifies vehicle devices as (domain, VIN), while its debug
    device uses the config-entry ID. A source must establish a single vehicle
    before reading its published entities or querying its local history.
    """
    if not isinstance(device_id, str) or not device_id.strip() or len(device_id) > 256:
        return None
    try:
        device = dr.async_get(hass).async_get(device_id)
    except RuntimeError:  # The registry is not ready yet.
        return None
    if device is None:
        return None
    candidates = {
        value.strip().upper() for domain, value in device.identifiers
        if domain == DOMAIN and value != device.config_entry_id
        and re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", value.strip().upper())
    }
    return next(iter(candidates)) if len(candidates) == 1 else None


def enabled_entity(
    registry: er.EntityRegistry, device_id: object, vin: str, descriptor: str, domain: str = "sensor",
) -> str | None:
    """Resolve an enabled descriptor belonging to this vehicle, including renamed entities."""
    entity_id = registry.async_get_entity_id(domain, DOMAIN, f"{vin}_{descriptor}")
    entry = registry.async_get(entity_id) if entity_id is not None else None
    if entry is None or entry.device_id != device_id or entry.disabled_by is not None:
        return None
    return entity_id


def vehicle_source_key(device_id: str, vin: str | None) -> str:
    """Expose stable source identity without publishing the vehicle VIN."""
    identity = f"{DOMAIN}:{device_id}"
    return identity if vin is None else identity + ":" + hashlib.sha256(vin.encode()).hexdigest()


class BavarianVehicleBinding:
    """Bind once, including late registry setup, without following another VIN."""

    def __init__(self, hass: HomeAssistant, device_id: str, *, expected_source_key: str | None = None) -> None:
        self._hass = hass
        self._device_id = device_id
        self._expected_source_key = expected_source_key
        self._vin = self._matching_vin()

    def _matching_vin(self) -> str | None:
        vin = bavarian_vehicle_vin(self._hass, self._device_id)
        if self._expected_source_key is not None and vehicle_source_key(self._device_id, vin) != self._expected_source_key:
            return None
        return vin

    @property
    def source_key(self) -> str:
        # A persisted pin survives an unavailable registry. Keep the existing
        # key format so vehicle goals and loss aggregates retain their identity.
        return self._expected_source_key or vehicle_source_key(self._device_id, self._vin)

    @property
    def available(self) -> bool:
        current = self._matching_vin()
        if self._vin is None:
            self._vin = current
        return self._vin is not None and current == self._vin

    def _subscribe_states(
        self,
        bind: Callable[[], list[str]],
        observe: Callable[[Event[EventStateChangedData] | Event[EventStateReportedData]], None],
        notify: Callable[[], None],
        *,
        extra: tuple[str, ...] = (),
    ) -> CALLBACK_TYPE:
        """Keep registry and state listeners scoped to one consumer."""
        entity_ids: list[str] = []
        states = ExitStack()

        def refresh() -> None:
            nonlocal entity_ids, states
            entity_ids = bind()
            states.close()
            tracked = [*entity_ids, *extra]
            with ExitStack() as pending:
                if tracked:
                    pending.callback(async_track_state_change_event(self._hass, tracked, observe))
                    pending.callback(async_track_state_report_event(self._hass, tracked, observe))
                states = pending.pop_all()

        @callback
        def changed(event: Event[er.EventEntityRegistryUpdatedData] | Event[dr.EventDeviceRegistryUpdatedData]) -> None:
            entity_id = event.data.get("entity_id")
            entry = er.async_get(self._hass).async_get(entity_id) if isinstance(entity_id, str) else None
            if (
                event.data.get("device_id") == self._device_id
                or (entry is not None and entry.device_id == self._device_id)
                or entity_id in entity_ids
                or event.data.get("old_entity_id") in entity_ids
            ):
                refresh()
                notify()

        listen = self._hass.bus.async_listen
        with ExitStack() as pending:
            pending.callback(lambda: states.close())
            refresh()
            pending.callback(listen(er.EVENT_ENTITY_REGISTRY_UPDATED, changed))
            pending.callback(listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, changed))
            return pending.pop_all().close
