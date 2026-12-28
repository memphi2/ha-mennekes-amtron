"""Remember each vehicle's charge target across vehicle changes."""

from __future__ import annotations

from typing import Any, Self

from homeassistant.core import HomeAssistant

from .model_store import ModelStore
from .vehicle_memory import VehicleMemory, vehicle_values
from .vehicle_profiles import remember_vehicle_value


class VehicleTargets:
    """Charge targets by vehicle source; zero records an explicit disable."""

    def __init__(self, targets: dict[str, float] | None = None) -> None:
        self.targets = dict(targets or {})

    def snapshot(self) -> dict[str, Any]:
        return {"targets": dict(self.targets)}

    @classmethod
    def restore(cls, raw: object) -> Self:
        targets = vehicle_values(raw, "targets", 512)
        if not all(type(value) in (int, float) and 0 <= value <= 100 for value in targets.values()):
            raise ValueError("invalid saved vehicle targets")
        return cls({source: float(value) for source, value in targets.items()})

    def remember(self, source: str, target: float) -> bool:
        return remember_vehicle_value(self.targets, source, target)


class VehicleTargetStore(ModelStore[VehicleTargets]):
    """Keep remembered targets in their own file, outside the active goal."""

    def __init__(self, hass: HomeAssistant, entry_id: str, identity: str) -> None:
        super().__init__(hass, entry_id, identity, kind="vehicle_targets", model=VehicleTargets)


class VehicleTargetMemory(VehicleMemory[VehicleTargets]):
    """Best-effort memory; a storage problem never blocks charging control."""

    def __init__(self, hass: HomeAssistant, entry_id: str, identity: str) -> None:
        super().__init__(VehicleTargetStore(hass, entry_id, identity), VehicleTargets(), "targets")

    def recall(self, source: str) -> float | None:
        return self._saved.targets.get(source)

    def remember(self, source: str, target: float) -> bool:
        """Record a target; the caller saves when this returns True."""
        return self._saved.remember(source, target)
