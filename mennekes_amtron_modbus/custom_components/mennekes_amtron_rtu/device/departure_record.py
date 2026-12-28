"""Persisted departure inputs and decisions, independent of the charging loop."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from .charging_plan import usable_capacity
from .departure_model import DepartureModel
from .departure_step import MAX_RESERVE_MINUTES
from .departure_store import DepartureStore
from .departure_trip import DepartureTrip
from .notice import FailureNotice
from .persistence import finish_storage_operation
from .session_mark import SessionMark
from .soc_goal import percentage

DIGEST_PATTERN = re.compile(r"[0-9a-f]{32}")
SCOPE_PATTERN = re.compile(r"[0-9a-f]{64}")
_INPUT_KEYS = frozenset({
    "vehicle", "scope", "capacity_kwh", "phases", "soc_percent", "soc_observed_at",
    "minimum_percent", "reserve_minutes",
})
_PLAN_KEYS = frozenset({
    "trip", "inputs", "anchor", "session", "planned_start", "plan_paused", "estimated_stop",
    "learned", "editor", "selection_vehicle", "edit_revision", "withdrawn",
})


def instant(raw: object) -> datetime:
    """Parse an ISO timestamp with its offset, as UTC."""
    if not isinstance(raw, str) or len(raw) > 64:
        raise ValueError("invalid timestamp")
    value = datetime.fromisoformat(raw)
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamp needs a timezone")
    try:
        return value.astimezone(UTC)
    except OverflowError as err:
        raise ValueError("timestamp out of range") from err


@dataclass(frozen=True, slots=True)
class DepartureInputs:
    """What Home Assistant knows about the selected car, as one value.

    ``scope`` names the plug-in Home Assistant confirmed the car for, as the
    service reported it; None means it confirms no car now. Below
    ``minimum_percent`` the car charges at once instead of waiting for the
    plan's start; zero switches that off. ``reserve_minutes`` starts the
    plan that much earlier, for a charge slower than estimated.
    """

    vehicle: str
    scope: str | None = None
    capacity_kwh: float | None = None
    phases: int | None = None
    soc_percent: float | None = None
    soc_observed_at: datetime | None = None
    minimum_percent: float = 0.0
    reserve_minutes: float = 0.0

    def __post_init__(self) -> None:
        object.__setattr__(self, "minimum_percent", percentage(self.minimum_percent))
        reserve = self.reserve_minutes
        if (
            isinstance(reserve, bool) or not isinstance(reserve, (int, float))
            or not 0 <= reserve <= MAX_RESERVE_MINUTES
        ):
            raise ValueError("invalid departure reserve")
        object.__setattr__(self, "reserve_minutes", float(reserve))
        if not isinstance(self.vehicle, str) or not 1 <= len(self.vehicle) <= 512:
            raise ValueError("invalid departure vehicle")
        if self.scope is not None and (not isinstance(self.scope, str) or SCOPE_PATTERN.fullmatch(self.scope) is None):
            raise ValueError("invalid departure scope")
        if self.capacity_kwh is not None:
            capacity = usable_capacity(self.capacity_kwh)
            if capacity is None:
                raise ValueError("invalid departure capacity")
            object.__setattr__(self, "capacity_kwh", capacity)
        if self.phases is not None and (type(self.phases) is not int or self.phases not in (1, 2, 3)):
            raise ValueError("invalid departure phases")
        if (self.soc_percent is None) != (self.soc_observed_at is None):
            raise ValueError("a charge level needs its report time")
        if self.soc_percent is not None:
            object.__setattr__(self, "soc_percent", percentage(self.soc_percent))
        observed = self.soc_observed_at
        if observed is not None:
            if not isinstance(observed, datetime) or observed.tzinfo is None or observed.utcoffset() is None:
                raise ValueError("the report time needs a timezone")
            object.__setattr__(self, "soc_observed_at", observed.astimezone(UTC))

    @classmethod
    def restore(cls, raw: object) -> DepartureInputs:
        if not isinstance(raw, dict) or raw.keys() != _INPUT_KEYS:
            raise ValueError("invalid departure input fields")
        observed = raw["soc_observed_at"]
        return cls(
            raw["vehicle"], raw["scope"], raw["capacity_kwh"], raw["phases"],
            raw["soc_percent"], None if observed is None else instant(observed),
            raw["minimum_percent"], raw["reserve_minutes"],
        )

    def snapshot(self) -> dict[str, Any]:
        return {
            "vehicle": self.vehicle, "scope": self.scope,
            "capacity_kwh": self.capacity_kwh, "phases": self.phases,
            "soc_percent": self.soc_percent,
            "soc_observed_at": None if self.soc_observed_at is None else self.soc_observed_at.isoformat(),
            "minimum_percent": self.minimum_percent,
            "reserve_minutes": self.reserve_minutes,
        }

    @property
    def digest(self) -> str:
        """Lets Home Assistant send the inputs only when they changed."""
        raw = json.dumps(self.snapshot(), allow_nan=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(raw.encode()).hexdigest()[:32]


@dataclass(frozen=True, slots=True)
class SocAnchor:
    """A charge level the car reported and the meter reading at that time."""

    percent: float
    observed_at: datetime
    meter_kwh: float

    @classmethod
    def restore(cls, raw: object) -> SocAnchor:
        if not isinstance(raw, dict) or raw.keys() != {"percent", "observed_at", "meter_kwh"}:
            raise ValueError("invalid charge level anchor fields")
        meter = raw["meter_kwh"]
        if isinstance(meter, bool) or not isinstance(meter, (int, float)) or not math.isfinite(meter) or meter < 0:
            raise ValueError("invalid charge level anchor meter")
        return cls(percentage(raw["percent"]), instant(raw["observed_at"]), float(meter))

    def snapshot(self) -> dict[str, Any]:
        return {"percent": self.percent, "observed_at": self.observed_at.isoformat(), "meter_kwh": self.meter_kwh}


def validate_selection(editor: object, vehicle: object) -> None:
    if editor not in ("ha", "app") or (vehicle is not None and (
        not isinstance(vehicle, str) or not vehicle or len(vehicle) > 512
    )):
        raise ValueError("invalid departure editor binding")


class DepartureRecord:
    """The controller's durable fields. All accesses run under its lock."""

    def __init__(self, store: DepartureStore, logger: logging.Logger) -> None:
        self.store = store
        self.storage_error = False
        self._durable: dict[str, Any] | None = None
        self._storage_notice = FailureNotice(logger, "Departure plan")
        self._now: datetime | None = None
        self.model = DepartureModel()
        self._reset_record()

    def _reset_record(self) -> None:
        self.editor = "ha"
        self.edit_revision = secrets.token_hex(16)
        self.selection_vehicle: str | None = None
        # Withdrawn while a guest charged: the time stays for the guest and
        # ends with it, unless someone sets a time meanwhile.
        self.withdrawn = False
        self.trip = DepartureTrip()
        self.inputs: DepartureInputs | None = None
        self.anchor: SocAnchor | None = None
        self.planned_start: datetime | None = None
        # This plan paused the wallbox, until its start or at its target.
        self.plan_paused = False
        # The projection, not a reading, reached the target.
        self.estimated_stop = False
        # The wallbox's record of the confirmed plug-in, to recognise it
        # after a restart or a lasting bus gap.
        self._session: SessionMark | None = None

    def _restore(self, raw: dict[str, Any]) -> None:
        if raw.keys() != _PLAN_KEYS:
            raise ValueError("invalid departure plan fields")
        validate_selection(raw["editor"], raw["selection_vehicle"])
        if not isinstance(raw["edit_revision"], str) or DIGEST_PATTERN.fullmatch(raw["edit_revision"]) is None:
            raise ValueError("invalid departure edit revision")
        self.editor, self.selection_vehicle = raw["editor"], raw["selection_vehicle"]
        self.edit_revision = raw["edit_revision"]
        trip = DepartureTrip.restore(raw["trip"])
        inputs = None if raw["inputs"] is None else DepartureInputs.restore(raw["inputs"])
        anchor = None if raw["anchor"] is None else SocAnchor.restore(raw["anchor"])
        session = None if raw["session"] is None else SessionMark.restore(raw["session"])
        start = None if raw["planned_start"] is None else instant(raw["planned_start"])
        if any(type(raw[key]) is not bool for key in ("plan_paused", "estimated_stop", "withdrawn")):
            raise ValueError("invalid departure plan flags")
        self.model = DepartureModel.restore(raw["learned"])
        self.trip, self.inputs, self.anchor, self._session = trip, inputs, anchor, session
        self.planned_start = start
        self.plan_paused, self.estimated_stop = raw["plan_paused"], raw["estimated_stop"]
        self.withdrawn = raw["withdrawn"]

    def _decision(self) -> dict[str, Any]:
        """Only session presence and visible learning changes trigger a save."""
        return {
            "trip": self.trip.snapshot(),
            "editor": self.editor, "selection_vehicle": self.selection_vehicle,
            "edit_revision": self.edit_revision,
            "inputs": None if self.inputs is None else self.inputs.snapshot(),
            "anchor": None if self.anchor is None else self.anchor.snapshot(),
            "session": self._session is not None,
            "planned_start": self._saved_start(),
            "plan_paused": self.plan_paused,
            "estimated_stop": self.estimated_stop,
            "withdrawn": self.withdrawn,
            "learned": self.model.visible(),
        }

    def _saved_start(self) -> str | None:
        """A start still ahead moves with every reading and is planned anew
        after a restart; only one that passed must survive it."""
        start = self.planned_start
        if start is None or (self._now is not None and start > self._now):
            return None
        return start.isoformat()

    async def _save(self) -> None:
        decision = self._decision()
        if decision == self._durable and not self.storage_error:
            return
        try:
            # Materialize the exact readings only when a write is needed.
            record = {
                **decision,
                "session": None if self._session is None else self._session.snapshot(),
                "learned": self.model.snapshot(),
            }
            await finish_storage_operation(asyncio.to_thread(self.store.save, record))
        except (OSError, ValueError) as err:
            self._storage_notice.failed("not saved; it continues in memory", type(err).__name__)
            self.storage_error = True
            task = asyncio.current_task()
            if task is not None and task.cancelling():
                # The save failed while this task was being cancelled: it
                # must not carry on as if only the save had failed.
                raise asyncio.CancelledError from err
            return
        self._durable = decision
        self.storage_error = False
        self._storage_notice.recovered("saved again")
