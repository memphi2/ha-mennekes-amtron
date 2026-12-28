"""Remember the phases each vehicle charged with, for planning its next start."""

from __future__ import annotations

from typing import Any, Self

from homeassistant.core import HomeAssistant

from .model_store import ModelStore
from .vehicle_memory import VehicleMemory, vehicle_values
from .vehicle_profiles import remember_vehicle_value


class VehiclePhases:
    """The detected phase count of each profile's last charge."""

    def __init__(self, phases: dict[str, int] | None = None) -> None:
        self.phases = dict(phases or {})

    def snapshot(self) -> dict[str, Any]:
        return {"phases": dict(self.phases)}

    @classmethod
    def restore(cls, raw: object) -> Self:
        phases = vehicle_values(raw, "phases", 64)
        if not all(type(value) is int and value in (1, 2, 3) for value in phases.values()):
            raise ValueError("invalid saved vehicle phases")
        return cls(phases)


class VehiclePhaseStore(ModelStore[VehiclePhases]):
    """Keep the phases in their own file; losing it only plans with three."""

    def __init__(self, hass: HomeAssistant, entry_id: str, identity: str) -> None:
        super().__init__(hass, entry_id, identity, kind="vehicle_phases", model=VehiclePhases)


class VehiclePhaseMemory(VehicleMemory[VehiclePhases]):
    """Best-effort memory; a storage problem only forgets a car's phases."""

    def __init__(self, hass: HomeAssistant, entry_id: str, identity: str) -> None:
        super().__init__(VehiclePhaseStore(hass, entry_id, identity), VehiclePhases(), "phases")

    def recall(self, profile_id: str) -> int | None:
        return self._saved.phases.get(profile_id)

    def remember(self, profile_id: str, phases: int) -> bool:
        return remember_vehicle_value(self._saved.phases, profile_id, phases)
