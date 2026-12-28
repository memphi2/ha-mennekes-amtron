"""Bounded vehicle preferences that must never block charging control."""

from __future__ import annotations

import logging
from typing import Any

from .model_store import ModelStore, StoredModel
from .vehicle_profiles import MAX_REMEMBERED_VEHICLES

_LOGGER = logging.getLogger(__name__)


def vehicle_values(raw: object, field: str, max_key_length: int) -> dict[str, Any]:
    """Validate the envelope and vehicle keys before checking individual values."""
    if not isinstance(raw, dict) or raw.keys() != {field}:
        raise ValueError(f"invalid saved vehicle {field}")
    values = raw[field]
    if (
        not isinstance(values, dict)
        or len(values) > MAX_REMEMBERED_VEHICLES
        or not all(isinstance(key, str) and 0 < len(key) <= max_key_length for key in values)
    ):
        raise ValueError(f"invalid saved vehicle {field}")
    return values


class VehicleMemory[Model: StoredModel]:
    """Keep the last usable values in memory if a read or write fails."""

    def __init__(self, store: ModelStore[Model], initial: Model, field: str) -> None:
        self._store = store
        self._saved = initial
        self._field = field

    async def async_load(self) -> None:
        try:
            self._saved = await self._store.async_load()
        except (OSError, ValueError) as err:
            _LOGGER.warning("Vehicle: ignoring saved %s (%s)", self._field, type(err).__name__)

    async def async_save(self) -> None:
        try:
            await self._store.async_save(self._saved)
        except OSError as err:
            _LOGGER.warning("Vehicle: %s not saved (%s)", self._field, type(err).__name__)
