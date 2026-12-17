"""Run a command now, or keep the one pending command until it may run."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from .client_errors import (
    AmtronBusError,
    AmtronRateLimitedError,
)
from .const import (
    MIN_CURRENT_WRITE_INTERVAL_SECONDS,
)
from .control_types import (
    STOPS,
    DepartureCommandCancelledError,
    InterruptedCharge,
    PendingCommand,
    PhaseWaitError,
)
from .errors import DeviceError
from .runtime_events import EventType

if TYPE_CHECKING:
    from .control import AmtronControl

_LOGGER = logging.getLogger(__name__)


class CommandQueue:
    """Submits commands to the write path and defers those that must wait."""

    def __init__(self, control: AmtronControl) -> None:
        self._control = control

    async def async_observe_command(self, command: PendingCommand, *, deferred: bool = False) -> PendingCommand | None:
        """Report the bus outcome independently of status/persistence callbacks."""
        self._control._active_command = command
        self._control._keep_pending = self._outlasts(command)
        self._control._command_acknowledged = False
        self._control._guest_release_applied = False
        self._control._command_write_started = False
        try:
            self._control._check_command_context()
            if deferred and self._control._validate_deferred is not None:
                self._control._validate_deferred()
            followup = await self._control.writes.async_apply_command(command)
        except DepartureCommandCancelledError as err:
            self._control.events.record("cancelled", command.action, err.reason, source=command.source, requested_value=command.value)
            return None
        except (PhaseWaitError, AmtronRateLimitedError):
            raise
        except (DeviceError, AmtronBusError, OSError, RuntimeError, ValueError, asyncio.CancelledError) as err:
            key = err.translation_key if isinstance(err, DeviceError) else ""
            reason = {
                "phase_pause_timeout": "phase_timeout",
                "phase_pause_state_unknown": "phase_unconfirmed",
                "phase_state_unknown": "phase_unconfirmed",
                "read_only_mode": "permission_denied",
                "energy_goal_stop_active": "energy_goal",
                "time_limit_reached": "time_limit",
            }.get(key, "write_rejected" if not self._control._uncertain(err) else "connection_error")
            if self._control._command_acknowledged:
                self._control.events.record("executed", command.action, "status_refresh_failed", source=command.source, requested_value=command.value)
            else:
                uncertain = self._control._guest_release_applied or (self._control._command_write_started and self._control._uncertain(err))
                self._control.events.record("uncertain" if uncertain else "failed", command.action, reason, source=command.source, requested_value=command.value)
            raise
        else:
            self._control._record_replaced(command)
            self._control.events.record("executed", command.action, command.completion_reason, source=command.source, requested_value=command.value)
            return followup
        finally:
            self._control._active_command = None
            self._control._keep_pending = False

    def _outlasts(self, command: PendingCommand) -> bool:
        """Whether the waiting command is a stop that this one does not settle.

        Only what overrides a stop takes its place: the same planner's newer
        decision, a start after a pause, or the switch that undoes it.
        Everything else leaves it waiting, including a different stop.
        """
        pending = self._control._pending
        if pending is None or pending == command or pending.action not in STOPS:
            return False
        if pending.owner is not None and pending.owner == command.owner:
            return False
        if pending.action == "pause":
            return not (command.action == "resume" or self._starts(command))
        if pending.action == "lock":
            return command.action != "unlock"
        return not (
            command.action == "enable_charging"
            or (command.action == "resume" and command.grant_release)
        )

    def _take_over_switch(self, command: PendingCommand) -> PendingCommand:
        """Hand the charge an unfinished phase switch paused to the switch replacing it."""
        pending, change = self._control._pending, self._control._phase_change
        if pending is None or command.action not in ("single_phase", "all_phases"):
            return command
        owed = pending.interrupted
        if replace(command, interrupted=owed) == pending:
            return pending
        if change is not None:
            owed = None if change.unplug_confirmed or change.resume_current is None or change.plug_scope is None else (
                InterruptedCharge(change.resume_current, change.plug_scope, release_owed=True)
            )
        elif pending.action == "resume" and pending.phase_scope is not None:
            owed = InterruptedCharge(pending.value, pending.phase_scope, release_owed=pending.reopens_release)
        return replace(command, interrupted=owed)

    def _starts(self, command: PendingCommand) -> bool:
        return command.action == "set_current" and self._control.writes._current_transition(command.value)

    async def async_submit_locked(self, command: PendingCommand, *, automatic: bool = False) -> None:
        """Accept the latest request, coalescing all deferred commands together."""
        if not automatic:
            self._control._write_state.command_intent_generation += 1
            if self._control.goal_controller is not None:
                await self._control.goal_controller.async_cancel_recovery_locked()
        command = self._take_over_switch(command)
        if self._control._phase_change is not None and command != self._control._pending:
            self._control._record_replaced(command)
            await self.async_cancel_pending()
        had_pending = self._control._pending is not None
        kept = self._outlasts(command)
        if kept and (command.action in ("single_phase", "all_phases") or command.grant_release):
            # A command of several steps is refused before its first write.
            # A phase change waits for its own pause and would then take the
            # stop's place; a guest start would open the release and then
            # fail at its current. The stop goes first.
            raise AmtronRateLimitedError("state_change", max(
                self._control._pending_due - self._control._monotonic(),
                MIN_CURRENT_WRITE_INTERVAL_SECONDS,
            ))
        try:
            followup = await self.async_observe_command(command)
        except PhaseWaitError as err:
            await self._async_queue(command, err.retry_after, preserve_deadline=err.preserve_deadline)
            return
        except AmtronRateLimitedError as err:
            self._control._diagnostics.writes_rate_limited += 1
            self._control._diagnostics.timeline.record(EventType.WRITE_RATE_LIMITED)
            remembered = command.action in ("set_current", "resume") and command.owner is None and not (
                command.keeps_setpoint and self._control.writes.line_planned
            )
            if kept:
                pending = self._control._pending
                if (
                    remembered and command.action == "set_current" and not self._starts(command)
                    and pending is not None and pending.action == "pause"
                ):
                    # The pause keeps its place; the resume after it uses the
                    # remembered current. Behind a lock or a withdrawn
                    # release nothing would ever write it.
                    self._control.charging_setpoint = command.value
                    self._control.writes.choice_waiting = True
                    return
                # It must not take the stop's place, nor pretend to be queued.
                raise
            if remembered:
                self._control.charging_setpoint = command.value
                self._control.writes.choice_waiting = True
            await self._async_queue(command, err.retry_after)
            return
        except (DeviceError, asyncio.CancelledError) as err:
            if not kept and (self._control._phase_change is not None or self._control._uncertain(err)):
                self._control._clear_pending()
                if had_pending:
                    await self._async_publish_pending()
            raise
        if followup is not None:
            await self._async_queue(followup, self._control._mode_change_remaining())
        elif not kept:
            await self.async_cancel_pending()

    async def _async_queue(
        self, command: PendingCommand, delay: float, *, preserve_deadline: bool = False,
    ) -> None:
        due = self._control._monotonic() + delay
        if preserve_deadline and self._control._pending == command:
            self._control._pending_due = due
            return
        if self._control._pending == command and abs(self._control._pending_due - due) < 0.01:
            return
        self._control._record_replaced(command)
        self._control._pending = command
        self._control._pending_due = due
        self._control._pending_until = (
            None if self._control._phase_change is not None and self._control._phase_change.ready_at is None
            else datetime.now(UTC) + timedelta(seconds=delay)
        )
        self._control._pending_changed.set()
        if self._control._flush_task is None or self._control._flush_task.done():
            self._control._flush_task = asyncio.create_task(
                self.async_flush_pending(), name="mennekes_amtron_rtu_control_flush"
            )
        await self._async_publish_pending()

    async def _async_publish_pending(self) -> None:
        if self._control._request_refresh is not None:
            try:
                await self._control._request_refresh()
            except (AmtronBusError, OSError):
                # A subsequent normal poll publishes the cleared/queued
                # status. Do not retry a command because visibility failed.
                _LOGGER.debug("Unable to refresh queued command status")

    async def async_cancel_pending(self) -> None:
        if self._control._clear_pending():
            await self._async_publish_pending()

    async def _async_wait_pending(self, delay: float) -> None:
        sleeping = asyncio.ensure_future(self._control._sleep(delay))
        changed = asyncio.create_task(self._control._pending_changed.wait())
        try:
            await asyncio.wait((sleeping, changed), return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in (sleeping, changed):
                task.cancel()
            await asyncio.gather(sleeping, changed, return_exceptions=True)

    def _usable(self) -> bool:
        """Whether a command that waited may reach the wallbox right now."""
        if self._control._validate_deferred is None:
            return True
        try:
            self._control._validate_deferred()
        except DeviceError:
            return False
        return True

    def _switch_in_gap(self, command: PendingCommand) -> bool:
        """Whether a phase switch that paused a charge meets a short gap in the polls."""
        change = self._control._phase_change
        scope = (
            command.phase_scope or (command.interrupted.scope if command.interrupted is not None else None)
            or (change.plug_scope if change is not None else None)
        )
        cycle = self._control.write_state.plug_cycle
        return (
            scope is not None and cycle.present is not False and cycle.scope == scope
            and (cycle.present is None or not self._usable())
        )

    async def async_flush_pending(self) -> None:
        try:
            while True:
                async with self._control._current_lock:
                    command = self._control._pending
                    if command is None:
                        return
                    if reason := self._control._command_cancellation_reason(command):
                        self._control._clear_pending(outcome="cancelled", reason=reason)
                        await self._async_publish_pending()
                        return
                    delay = self._control._pending_due - self._control._monotonic()
                    check_disconnect = (
                        self._control._phase_change.ready_at is not None
                        if self._control._phase_change is not None
                        else self._control._mode_change_remaining() > 0
                    )
                    if delay > 0 and check_disconnect and await self._control.writes.async_vehicle_absent():
                        delay = 0
                    if delay <= 0 and (
                        (command.action in STOPS and not self._usable()) or self._switch_in_gap(command)
                    ):
                        # A stop that came due during a lost poll waits for the
                        # wallbox instead of being dropped; a start would not.
                        # A phase switch waits as well while its car is surely
                        # the same: dropped, it would leave the car paused.
                        delay = MIN_CURRENT_WRITE_INTERVAL_SECONDS
                    if delay <= 0:
                        try:
                            followup = await self.async_observe_command(command, deferred=True)
                        except PhaseWaitError as err:
                            await self._async_queue(
                                command, err.retry_after, preserve_deadline=err.preserve_deadline,
                            )
                            delay = err.retry_after
                        except AmtronRateLimitedError as err:
                            await self._async_queue(command, err.retry_after)
                            delay = err.retry_after
                        except (DeviceError, AmtronBusError, OSError) as err:
                            if self._control._command_acknowledged:
                                # The wallbox has it; only the refresh failed.
                                self._control._clear_pending()
                                await self._async_publish_pending()
                                return
                            if command.action in STOPS and self._control._uncertain(err):
                                # A stop may be written twice; it must not be
                                # lost with a reply that did not come.
                                delay = MIN_CURRENT_WRITE_INTERVAL_SECONDS
                                await self._async_queue(command, delay)
                            else:
                                # One attempt only. A lost acknowledgement must
                                # never produce an automatic duplicate start.
                                _LOGGER.warning(
                                    "Control: queued %s command cancelled (%s)", command.action,
                                    err.translation_key if isinstance(err, DeviceError)
                                    else type(err).__name__,
                                )
                                self._control.withdraw_queued_release()
                                self._control._clear_pending()
                                await self._async_publish_pending()
                                return
                        else:
                            if followup is not None:
                                await self._async_queue(followup, self._control._mode_change_remaining())
                                continue
                            await self.async_cancel_pending()
                            return
                    self._control._pending_changed.clear()
                # Recheck unplugging without publishing a changing countdown.
                await self._async_wait_pending(min(delay, MIN_CURRENT_WRITE_INTERVAL_SECONDS))
        except (OSError, RuntimeError, ValueError) as err:
            # A failing refresh/persistence callback must not leave an
            # unobserved task or a queued start with no owner. Never retry it.
            self._control._clear_pending()
            _LOGGER.warning("Control: deferred command cancelled (%s)", type(err).__name__)
        finally:
            self._control._flush_task = None
