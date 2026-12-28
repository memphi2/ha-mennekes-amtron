"""Optional local cable/GPS hints from BavarianData's public HA entities.

The upstream tracker can restore old coordinates without exposing their origin.
HA report freshness therefore bounds this heuristic, not the age of the GPS fix.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    EventStateReportedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from homeassistant.util.location import distance

from custom_components.mennekes_amtron_rtu.vehicle_sources.types import (
    DETECTION_MAX_AGE_SECONDS,
    Capability,
    VehicleDetection,
)

from .identity import (
    BavarianVehicleBinding,
    bavarian_vehicle_vin,
    enabled_entity,
)

CHARGING_CABLE = "charging_cable"
# BavarianData's derived "Charging Cable" plug sensor is the only cable source:
# from 0.9.30 it names the plug reading that decided it and carries BMW's time
# for it, so it proves a fresh plug-in for every car, whichever plug field the
# car streams. Without that source and time its state is not evidence.
_CABLE_READINGS = frozenset({
    "vehicle.powertrain.tractionBattery.charging.port.anyPosition.isPlugged",
    "vehicle.body.chargingPort.status",
    "vehicle.body.chargingPort.statusClearText",
    "vehicle.drivetrain.electricEngine.charging.connectorStatus",
})
_PLUG_STATES = {"on": True, "off": False, "connected": True, "disconnected": False}
HOME_ENTITY = "zone.home"


def _entities(hass: HomeAssistant, device_id: str, vin: str) -> tuple[str | None, str | None]:
    registry = er.async_get(hass)
    return (
        enabled_entity(registry, device_id, vin, CHARGING_CABLE, "binary_sensor"),
        enabled_entity(registry, device_id, vin, "tracker", "device_tracker"),
    )


def detection_entities(hass: HomeAssistant, device_id: str) -> tuple[str | None, str | None]:
    """The enabled plug and location entities, for display."""
    vin = bavarian_vehicle_vin(hass, device_id)
    if vin is None:
        return None, None
    return _entities(hass, device_id, vin)


def detection_capabilities(hass: HomeAssistant, device_id: str) -> frozenset[Capability]:
    """Offer the optional source only when both enabled vehicle entities exist."""
    if not all(detection_entities(hass, device_id)):
        return frozenset()
    return frozenset({"detection"})


@dataclass(frozen=True, slots=True)
class _Observation:
    state: State | None
    reported: datetime | None


def _observation(state: State | None) -> _Observation:
    return _Observation(state, state.last_reported if state is not None else None)


def _fresh(observation: _Observation, now: datetime, max_age: float = DETECTION_MAX_AGE_SECONDS) -> State | None:
    state, reported = observation.state, observation.reported
    if (
        state is None or reported is None
        or state.state in ("unknown", "unavailable")
        or state.attributes.get("restored") is True
        or not 0 <= (now - reported).total_seconds() <= max_age
    ):
        return None
    return state


def _cable_reading(observation: _Observation, now: datetime) -> tuple[bool | None, datetime | None]:
    state = _fresh(observation, now)
    if (
        state is None or state.attributes.get("from_before_restart") is True
        or state.attributes.get("source") not in _CABLE_READINGS
    ):
        return None, None
    timestamp = state.attributes.get("timestamp")
    stamp = dt_util.parse_datetime(timestamp) if isinstance(timestamp, str) else None
    if stamp is None or stamp.tzinfo is None or not 0 <= (now - stamp).total_seconds() <= DETECTION_MAX_AGE_SECONDS:
        return None, None
    return _PLUG_STATES.get(state.state.strip().lower()), stamp


def _number(value: object, minimum: float, maximum: float = math.inf) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (float, int)):
        return None
    try:
        result = float(value)
    except OverflowError:
        return None
    return result if math.isfinite(result) and minimum <= result <= maximum else None


def _home(
    observation: _Observation, zone: State | None, now: datetime, max_age: float = DETECTION_MAX_AGE_SECONDS,
) -> bool | None:
    state = _fresh(observation, now, max_age)
    if (
        state is None or state.attributes.get("source_type") != "gps"
        or zone is None or zone.state in ("unknown", "unavailable")
        or zone.attributes.get("restored") is True or zone.attributes.get("passive") is True
    ):
        return None
    latitude = _number(state.attributes.get("latitude"), -90, 90)
    longitude = _number(state.attributes.get("longitude"), -180, 180)
    accuracy = _number(state.attributes.get("gps_accuracy", 0), 0)
    home_latitude = _number(zone.attributes.get("latitude"), -90, 90)
    home_longitude = _number(zone.attributes.get("longitude"), -180, 180)
    radius = _number(zone.attributes.get("radius"), 0)
    if (
        latitude is None or longitude is None or accuracy is None
        or home_latitude is None or home_longitude is None or radius is None
    ):
        return None
    apart = distance(latitude, longitude, home_latitude, home_longitude)
    if apart is None:
        return None
    # A GPS uncertainty circle crossing the home boundary proves neither home
    # nor away. Distances are in metres, like the configured Home radius; the
    # check is our own so it stays the same in every Home Assistant release.
    if apart + accuracy < radius:
        return True
    return None if apart - accuracy < radius else False


class BavarianDetectionSource(BavarianVehicleBinding):
    """Keep one vehicle's cable and GPS hints separate from charging status."""

    # HA keeps last_changed across attribute updates, including confirmation
    # after a restore. Use it only to identify a previously observed BMW change.
    _plug_change: tuple[str, datetime, datetime] | None = None

    def _bindings(self) -> tuple[str | None, ...]:
        if not self.available or self._vin is None:
            return (None, None)
        return _entities(self._hass, self._device_id, self._vin)

    def _snapshot(self, states: list[_Observation], zone: State | None) -> VehicleDetection:
        if not self.available:
            return VehicleDetection()
        now = dt_util.utcnow()
        state = states[0].state
        connected, reported = _cable_reading(states[0], now)
        if state is None or connected is not True or reported is None:
            self._plug_change = None
        elif state.last_updated == state.last_changed:
            self._plug_change = (state.entity_id, state.last_changed, reported)
        elif self._plug_change and self._plug_change[:2] != (state.entity_id, state.last_changed):
            self._plug_change = None
        return VehicleDetection(
            connected, _home(states[1], zone, now), reported,
            parked_home=_home(states[1], zone, now, math.inf),
            changed_at=self._plug_change[2] if self._plug_change else None,
        )

    @property
    def snapshot(self) -> VehicleDetection:
        states = [_observation(self._hass.states.get(entity_id)) if entity_id else _observation(None) for entity_id in self._bindings()]
        return self._snapshot(states, self._hass.states.get(HOME_ENTITY))

    def subscribe(self, on_change: Callable[[VehicleDetection], None]) -> CALLBACK_TYPE:
        """Use bounded listeners and each event's evidence, including reports."""
        bindings: tuple[str | None, ...] = ()
        states: list[_Observation] = []
        zone: State | None = None

        @callback
        def observe(event: Event[EventStateChangedData] | Event[EventStateReportedData]) -> None:
            nonlocal zone
            current_bindings = self._bindings()
            new_state = event.data["new_state"]
            reported = event.data.get("last_reported")
            observation = _Observation(
                new_state,
                reported if isinstance(reported, datetime) else new_state.last_updated if new_state is not None else None,
            )
            for index, entity_id in enumerate(bindings):
                if current_bindings[index] != entity_id:
                    states[index] = _observation(None)
                elif entity_id is not None and event.data["entity_id"] == entity_id:
                    states[index] = observation
            if event.data["entity_id"] == HOME_ENTITY:
                zone = new_state
            on_change(self._snapshot(states, zone))

        def bind() -> list[str]:
            nonlocal bindings, states, zone
            bindings = self._bindings()
            states = [_observation(self._hass.states.get(entity_id)) if entity_id else _observation(None) for entity_id in bindings]
            zone = self._hass.states.get(HOME_ENTITY)
            return [entity_id for entity_id in bindings if entity_id is not None]

        return self._subscribe_states(
            bind, observe, lambda: on_change(self._snapshot(states, zone)), extra=(HOME_ENTITY,),
        )
