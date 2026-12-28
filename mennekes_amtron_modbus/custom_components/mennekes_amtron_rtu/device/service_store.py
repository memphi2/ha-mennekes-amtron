"""Persist accepted control intent atomically."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .energy_goal import EnergyGoal
from .guest_permission import GuestPermission
from .persistence import StorageCommitUncertainError, read_json_file, replace_file
from .plug_charge import PlugChargeState
from .service_config import number
from .soc_goal import SocGoal
from .unplug_release import UnplugReleaseState
from .write_state import WriteState

# The intent is a few hundred bytes; anything far larger is not ours.
_MAX_BYTES = 65536


class IntentStore:
    def __init__(self, path: Path, identity: str) -> None:
        self.path = path
        self.identity = identity
        self._last: dict[str, Any] | None = None

    def load(self, state: WriteState) -> bool:
        """Apply the saved intent; False when the file was rejected.

        A missing file is a first start. An incompatible or damaged file is
        rejected without applying it. The service must preserve that file and
        block charging commands until the user acknowledges a safe reset.
        """
        self._last = None
        try:
            _, payload = read_json_file(self.path, _MAX_BYTES, "control intent")
        except FileNotFoundError:
            return True
        except ValueError:
            return False
        try:
            self._apply(payload, state)
        except (ValueError, TypeError, ArithmeticError, RecursionError):
            return False
        return True

    def _apply(self, payload: dict[str, Any], state: WriteState) -> None:
        if (
            payload.keys() - {"release_closed_by_pause"} != {"version", "identity", "pause_requested", "unplug_release",
                                  "charging_release_requested", "charging_setpoint",
                                  "energy_goal", "soc_goal", "plug_charge", "guest_permission"}
            or type(payload["version"]) is not int or payload["version"] != 1
            or payload.get("identity") != self.identity
        ):
            raise ValueError("saved intent does not match this wallbox or state format")
        for key in ("pause_requested", "charging_release_requested"):
            value = payload.get(key)
            if value is not None and not isinstance(value, bool):
                raise ValueError("invalid saved control intent")
        if type(payload.get("release_closed_by_pause", False)) is not bool:
            raise ValueError("invalid saved control intent")
        current = payload.get("charging_setpoint")
        if current is not None:
            current = number(current, 0, 32)
            if 0 < current < 6:
                raise ValueError("invalid saved resume current")
        guest = None if payload["guest_permission"] is None else GuestPermission.restore(payload["guest_permission"])
        goal = EnergyGoal.restore(payload["energy_goal"])
        soc_goal = SocGoal.restore(payload["soc_goal"])
        plug_charge = PlugChargeState.restore(payload["plug_charge"])
        unplug_release = UnplugReleaseState.restore(payload["unplug_release"])
        state.pause_requested = payload.get("pause_requested")
        state.charging_release_requested = payload.get("charging_release_requested")
        state.charging_setpoint = current
        state.release_closed_by_pause = payload.get("release_closed_by_pause", False)
        state.guest_permission = guest
        state.energy_goal = goal
        state.soc_goal = soc_goal
        state.plug_charge = plug_charge
        state.unplug_release = unplug_release
        self._last = payload

    def save(self, state: WriteState) -> None:
        payload = {
            "version": 1,
            "identity": self.identity,
            "pause_requested": state.pause_requested,
            "charging_release_requested": state.charging_release_requested,
            "charging_setpoint": state.charging_setpoint,
            "guest_permission": state.guest_permission.snapshot() if state.guest_permission is not None else None,
            "energy_goal": state.energy_goal.snapshot(),
            "soc_goal": state.soc_goal.snapshot(),
            "plug_charge": state.plug_charge.durable(),
            "unplug_release": state.unplug_release.snapshot(),
        }
        if state.release_closed_by_pause:
            payload["release_closed_by_pause"] = True
        if payload == self._last:
            return
        raw = json.dumps(payload, allow_nan=False).encode()
        if len(raw) > _MAX_BYTES:
            raise ValueError("control intent exceeds size limit")
        try:
            replace_file(self.path, raw, prefix=".intent-")
        except StorageCommitUncertainError:
            # The target file already names the new snapshot: the goal
            # controllers must not take it for an uncommitted save, and the
            # older cached payload must not skip the write that restores it.
            self._last = None
            raise
        self._last = payload
