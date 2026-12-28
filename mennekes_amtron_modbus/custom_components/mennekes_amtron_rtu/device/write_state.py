"""The service's write state, shared by its replacement clients and controllers.

No clients or tasks are retained. The saved intent restores part of it; a
service restart deliberately starts a fresh conservative guard period.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ._client_write import WriteRateLimiter
from .energy_goal import EnergyGoal
from .guest_permission import GuestPermission
from .plug_charge import PlugChargeState
from .plug_cycle import PlugCycle
from .registers import CHARGING_CURRENT_EMS, REQUESTED_PHASES
from .soc_goal import SocGoal
from .unplug_release import UnplugReleaseState


@dataclass(slots=True)
class WriteState:
    """Timing shared by replacement clients and controllers for one entry."""

    limiter: WriteRateLimiter = field(default_factory=WriteRateLimiter)
    # Last actual/uncertain pause, resume, phase, release or lock transition.
    # Deferred commands live only on their controller and never survive unload.
    mode_change_at: float | None = None
    confirmed_current: float | None = None
    charging_setpoint: float | None = None
    charging_release_requested: bool | None = None
    pause_requested: bool | None = None
    # The wallbox closed the release with a pause while a car was plugged in.
    # It stays closed after the unplug, so the end of the pause opens it again.
    release_closed_by_pause: bool = False
    current_write_generation: int = 0
    command_intent_generation: int = 0
    energy_goal_generation: int = 0
    energy_goal: EnergyGoal = field(default_factory=EnergyGoal)
    soc_goal_generation: int = 0
    soc_goal: SocGoal = field(default_factory=SocGoal)
    guest_permission: GuestPermission | None = None
    # The physical connection; never saved, a restart has to see it again.
    plug_cycle: PlugCycle = field(default_factory=PlugCycle)
    plug_charge: PlugChargeState = field(default_factory=PlugChargeState)
    unplug_release: UnplugReleaseState = field(default_factory=UnplugReleaseState)

    def forget_connection(self) -> None:
        """A new, closed or reconfigured client proves nothing about the car that was there."""
        self.plug_charge.invalidate(ended=self.plug_cycle.id is not None)
        self.plug_cycle.forget()

    @classmethod
    def cold_start(cls, now: float) -> WriteState:
        """Guard writes whose history is unknown after a process restart."""

        state = cls(mode_change_at=now)
        for spec in (CHARGING_CURRENT_EMS, REQUESTED_PHASES):
            state.limiter.record(spec.key, now=now)
        return state
