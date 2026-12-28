"""Serialize one consistent view of the wallbox and charge controls."""

from __future__ import annotations

from dataclasses import asdict
from typing import TYPE_CHECKING, Any

from .connection_sample import connection_sample
from .data import WRITE_COUNTER_KEYS
from .operation import summarize
from .service_version import SERVICE_VERSION

if TYPE_CHECKING:
    from .service_runtime import ModbusService


def service_snapshot(service: ModbusService, api_version: int) -> dict[str, Any]:
    result = _device_snapshot(service, api_version)
    departure = service.departure
    result["control"].update({
        # None while the plan is loading; Home Assistant then waits
        # instead of planning on its own.
        "departure": departure.snapshot() if departure is not None and departure.ready else None,
        "target_time_revision": service.target_time_revision,
        "guest_revision": service.guest.revision,
        "guest_active": service.guest.active,
        "guest_mode": service.guest.mode,
        "guest_confirmation_required": service.guest.restore_pending,
    })
    # Who controls the charge, why it waits and what comes next.
    result["control"]["operation"] = summarize(
        available=result["available"] is True, present=connection_sample(service).present,
        control=result["control"], departure=result["control"]["departure"],
        # Shared energy, percentage and guest-time stops report a reached target.
        goal_stop=service.control is not None and service.control.energy_goal_stop_requested,
    )
    return result

def _device_snapshot(service: ModbusService, api_version: int) -> dict[str, Any]:
    control = service.control
    return {
        "api_version": api_version,
        "service_version": SERVICE_VERSION,
        "identity": asdict(service.identity),
        "available": service.is_available(),
        "values": service.data.values,
        "charging_display": service.data.charging_display,
        "failed_blocks": list(service.data.failed_blocks),
        "current_write_generation": service.data.current_write_generation,
        "connection_quality": service.data.connection_quality,
        "connection_failures": service.data.connection_failures,
        "connection_retries": service.data.connection_retries,
        "energy_sample": dict(service.energy_sample) if service.energy_sample is not None else None,
        "charge_meter": service.charge_meter.snapshot(),
        "command_events": control.events.snapshot() if control else None,
        "control": {
            "plug_charge": service.client.write_state.plug_charge.snapshot(service.client.write_state.plug_cycle),
            # Manual permission is distinct from automatic vehicle authorization.
            "plug_charge_manual": service.client.write_state.plug_charge.manual,
            "release_off_on_unplug": service.client.write_state.unplug_release.enabled,
            "supports_energy_goal": control.supports_energy_goal if control else False,
            "supports_soc_goal": control.supports_soc_goal if control else False,
            "soc_goal_revision": service.soc_choice.revision,
            "soc_maximum_required": service.soc_choice.maximum_required,
            "soc_goal": control.soc_goal.snapshot() if control else None,
            "energy_goal": control.energy_goal.snapshot() if control else None,
            "cost_price": (
                control.goal_controller.price
                if control is not None and control.goal_controller is not None else None
            ),
            "cost_currency": (
                control.goal_controller.currency
                if control is not None and control.goal_controller is not None else None
            ),
            "read_only": service.config.read_only or service.intent_rejected,
            "intent_rejected": service.intent_rejected,
            "current_cap": service.config.current_cap,
            "settings_writable": service.settings_writer is not None,
            "state_change_interval_seconds": service.config.state_change_interval_seconds,
            "pause_before_phase_switch": service.config.pause_before_phase_switch,
            "phase_switch_grace_seconds": service.config.phase_switch_grace_seconds,
            "pending_action": control.pending_action if control else None,
            "pending_until": (
                control.pending_until.isoformat()
                if control and control.pending_until is not None else None
            ),
            "max_charging_current": control.max_charging_current if control else 6,
            "charging_setpoint": control.charging_setpoint if control else None,
            "pause_requested": control.pause_requested if control else None,
            "charging_release_requested": control.charging_release_requested
            if control
            else None,
        },
        "heartbeat": {
            "running": service.heartbeat.running,
            "healthy": service.heartbeat.healthy,
        },
        "diagnostics": {key: getattr(service.diagnostics, key) for key in WRITE_COUNTER_KEYS},
        "write_errors": sorted(service.diagnostics.write_errors),
    }
