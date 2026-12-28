"""Bind local BavarianData entities by their public descriptor identities.

Verified against JustChr/BavarianData's entity.py and catalogue.json. The
maxEnergy descriptor is usable energy of the full battery under current
conditions. batterySizeMax is an installed size and is deliberately not used.
"""

from __future__ import annotations

import math
from collections.abc import Callable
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

from custom_components.mennekes_amtron_rtu.vehicle_sources.types import (
    Capability,
    VehicleTelemetry,
)

from .identity import (
    BavarianVehicleBinding,
    bavarian_vehicle_vin,
    enabled_entity,
)

SOC_DESCRIPTORS = (
    "vehicle.drivetrain.batteryManagement.header",
    "vehicle.powertrain.electric.battery.stateOfCharge.displayed",
)
# BavarianData's own prediction continues between the car's rare reports.
ESTIMATE_DESCRIPTOR = "soc_estimate"
LIMIT_DESCRIPTOR = "vehicle.powertrain.electric.battery.stateOfCharge.target"
CAPACITY_DESCRIPTOR = "vehicle.drivetrain.batteryManagement.maxEnergy"
_DESCRIPTORS = ((ESTIMATE_DESCRIPTOR, *SOC_DESCRIPTORS), (LIMIT_DESCRIPTOR,), (CAPACITY_DESCRIPTOR,))
_CAPABILITIES: tuple[Capability, ...] = ("soc", "charge_limit", "capacity")


def _entity(hass: HomeAssistant, device_id: str, vin: str, descriptors: tuple[str, ...]) -> tuple[str, str] | None:
    registry = er.async_get(hass)
    for descriptor in descriptors:
        entity_id = enabled_entity(registry, device_id, vin, descriptor)
        if entity_id is not None:
            return entity_id, descriptor
    return None


def telemetry_entities(hass: HomeAssistant, device_id: str) -> dict[Capability, str]:
    """The enabled entity each capability reads, for display."""
    vin = bavarian_vehicle_vin(hass, device_id)
    if vin is None:
        return {}
    return {
        capability: found[0]
        for capability, descriptors in zip(_CAPABILITIES, _DESCRIPTORS, strict=True)
        if (found := _entity(hass, device_id, vin, descriptors)) is not None
    }


def telemetry_capabilities(hass: HomeAssistant, device_id: str) -> frozenset[Capability]:
    """A registered, enabled source can be configured while its value is missing."""
    return frozenset(telemetry_entities(hass, device_id))


def _value(state: State | None, descriptor: str) -> float | None:
    if state is None or state.attributes.get("restored") is True or state.attributes.get("descriptor") != descriptor:
        return None
    unit = state.attributes.get("unit_of_measurement")
    capacity = descriptor == CAPACITY_DESCRIPTOR
    if unit not in (("kWh", "Wh") if capacity else ("%",)):
        return None
    try:
        value = float(state.state)
    except ValueError:
        return None
    if capacity and unit == "Wh":
        value /= 1000
    lower, upper = (1, 250) if capacity else (0, 100)
    if not math.isfinite(value) or not lower <= value <= upper or (descriptor == LIMIT_DESCRIPTOR and value == 0):
        return None
    return value


class BavarianTelemetrySource(BavarianVehicleBinding):
    """Keep one vehicle binding and event snapshots across entity renames."""

    def _bindings(self) -> tuple[tuple[str, str] | None, ...]:
        if not self.available or self._vin is None:
            return (None, None, None)
        return tuple(_entity(self._hass, self._device_id, self._vin, descriptors) for descriptors in _DESCRIPTORS)

    @property
    def snapshot(self) -> VehicleTelemetry:
        bindings = self._bindings()
        states = [self._hass.states.get(binding[0]) if binding is not None else None for binding in bindings]
        values = [
            _value(state, binding[1]) if binding is not None else None
            for state, binding in zip(states, bindings, strict=True)
        ]
        soc = states[0]
        if soc is None or values[0] is None:
            return VehicleTelemetry(*values)
        return VehicleTelemetry(*values, soc_reported_at=soc.last_changed, soc_last_reported=soc.last_reported)

    def subscribe(self, on_change: Callable[[VehicleTelemetry], None]) -> CALLBACK_TYPE:
        """Each consumer owns bounded listeners and its own chronological cache."""
        bindings: tuple[tuple[str, str] | None, ...] = ()
        values: list[float | None] = []
        # When the charge level was last reported; a report of another value
        # leaves it alone.
        soc_reported: datetime | None = None

        @callback
        def observe(event: Event[EventStateChangedData] | Event[EventStateReportedData]) -> None:
            nonlocal soc_reported
            if not self.available:
                on_change(VehicleTelemetry())
                return
            current_bindings = self._bindings()
            for index, binding in enumerate(bindings):
                if current_bindings[index] != binding:
                    values[index] = None
                    if index == 0:
                        soc_reported = None
                    continue
                if binding is not None and event.data["entity_id"] == binding[0]:
                    # Other fields retain their preceding event values. Reading
                    # global state here would lose a queued 85 -> 50 transition.
                    state = event.data["new_state"]
                    values[index] = _value(state, binding[1])
                    if index == 0:
                        soc_reported = state.last_reported if state is not None and values[0] is not None else None
            on_change(VehicleTelemetry(*values, soc_last_reported=soc_reported))

        def bind() -> list[str]:
            nonlocal bindings, values, soc_reported
            bindings = self._bindings()
            values = [
                _value(self._hass.states.get(binding[0]), binding[1]) if binding is not None else None
                for binding in bindings
            ]
            soc = self._hass.states.get(bindings[0][0]) if bindings[0] is not None else None
            soc_reported = soc.last_reported if soc is not None and values[0] is not None else None
            return [binding[0] for binding in bindings if binding is not None]

        return self._subscribe_states(
            bind, observe, lambda: on_change(VehicleTelemetry(*values, soc_last_reported=soc_reported)),
        )
