"""Exclusive bus access for reconfiguration, search and reauthentication."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant

from .device.client_errors import AmtronConnectionError
from .embedded import async_release

_LOGGER = logging.getLogger(__name__)


async def _async_finish_cleanup(task: asyncio.Task[Any]) -> Any:
    """Finish a lifecycle operation despite repeated flow cancellation."""
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            continue
    return task.result()


class BusProbe:
    """Snapshot the owner before waiting for its setup lock."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, original_data: dict[str, Any]) -> None:
        self.hass = hass
        self.entry = entry
        self.original_data = original_data
        self._state = entry.state
        self.loaded = self._state is ConfigEntryState.LOADED
        self._runtime = getattr(entry, "runtime_data", None) if self.loaded else None

    def stale(self) -> bool:
        """Check under the lock before touching the connection."""
        return (
            dict(self.entry.data) != self.original_data
            or self.entry.state is not self._state
            or (self.loaded and self.entry.runtime_data is not self._runtime)
        )

    async def async_free_bus(self, *, failure: str = "cannot release the active connection") -> None:
        """Release only a connection that HA can restore after the probe."""
        if self.loaded:
            if not await self._async_unload():
                raise AmtronConnectionError(failure)
        elif self.entry.state is ConfigEntryState.FAILED_UNLOAD:
            raise AmtronConnectionError("cannot release the active connection")
        else:
            # A pending HA setup retry may still own the bus.
            await async_release(self.hass, self.entry.entry_id, force=True)

    async def _async_unload(self) -> bool:
        """Keep HA's unload atomic when an in-progress flow is cancelled.

        The caller holds the entry's setup lock. HA does not complete an
        interrupted unload, so wait for it and restore only the entry we
        unloaded before propagating cancellation.
        """
        entry = self.entry

        async def unload() -> bool:
            unloaded = await self.hass.config_entries.async_unload(entry.entry_id, _lock=False)
            if unloaded:
                # The probe opens its own connection, so the bus must be free
                # even while a reload of this entry would keep the service.
                await async_release(self.hass, entry.entry_id, force=True)
            return unloaded

        task = asyncio.create_task(unload(), name="mennekes_amtron_rtu_probe_unload")
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            try:
                unloaded = await _async_finish_cleanup(task)
                if unloaded:
                    await self.async_restore()
            except Exception:
                _LOGGER.exception("Setup: cleanup after a cancelled connection probe failed")
            raise

    async def async_restore(self) -> None:
        """Finish restoring the original entry even if the flow is cancelled."""
        entry = self.entry
        if dict(entry.data) != self.original_data or entry.state is not ConfigEntryState.NOT_LOADED:
            return
        task = asyncio.create_task(
            self.hass.config_entries.async_setup(entry.entry_id, _lock=False),
            name="mennekes_amtron_rtu_probe_restore",
        )
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            try:
                await _async_finish_cleanup(task)
            except Exception:
                _LOGGER.exception("Setup: entry not restored after a cancelled connection probe")
            raise
