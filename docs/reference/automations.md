# Automations

[User guide](../guide/README.md) · [Dashboard cards](../guide/README.md#dashboard) · [Help](../guide/troubleshooting.md)

Start with the [bundled blueprints](blueprints.md) for PV charging and
downgrade notifications. They appear in Home Assistant
after you add the wallbox and need no YAML editing.

Use one control strategy at a time. A PV automation and a tariff schedule can
otherwise undo each other's pause or current setting. Enable writes with the
app's **Read-only** switch off for an app entry, saving and restarting the app,
or **Modbus master** in the integration options for a direct USB or LAN connection.
Current writes retain a **five-second minimum interval**. For automatic
pause/resume, use different start/stop thresholds and hold times; the PV blueprint
defaults to six minutes. Early pause/resume, phase,
release and lock changes are queued using the configurable state-change
interval (default 300 seconds). A newer charging request replaces older pending
work. A stop replaces a pending start and also waits for its due time. See
[Waiting between charging changes](charging-controls.md#waiting-between-charging-changes).

## PV charging

Follow the [PV setup instructions](blueprints.md#set-up-pv-charging). They
cover the required power-budget sensor, W/kW units, phase assumptions and
thresholds. The current blueprint respects the pause switch; the pause/resume
blueprint is allowed to turn it off again. Disable automatic resume if you
want a manual pause to remain in effect.

Missing power data does not automatically stop charging. The last current
setting remains while the active service or integration keeps its heartbeat
running. These recipes
are not house-connection overload protection. In particular, never turn an
insufficient current budget into a 6 A request merely by clamping it upwards.
The wallbox's static limit does not account for other household loads.

## Charge during a fixed tariff window

This example requests 10 A at 22:00 and pauses at 06:00. Choose a current that
suits your installation. Limited-current commands respect the configured current cap:
the integration options for a direct entry, the app's settings for an app entry. A current command can resume a paused charge after the waiting interval.

Create an empty automation, open its **Edit in YAML** editor and paste the
YAML file for your language below. Check both entity IDs against your
wallbox; the examples use the default **mennekes_amtron** prefix and translated
entity names. Later language changes do not rename existing IDs.

[Deutsch](../../examples/automations/night-charging.de.yaml) · [English](../../examples/automations/night-charging.en.yaml) · [Français](../../examples/automations/night-charging.fr.yaml) · [Nederlands](../../examples/automations/night-charging.nl.yaml) · [Italiano](../../examples/automations/night-charging.it.yaml)

A fixed time trigger is missed if Home Assistant is stopped at that time.
It does not restore the schedule when HA starts later. A recent
pause can delay an accepted start: inspect the `pending` and `pending_at`
attributes of **Charging wait reason** and the **automation trace**. The Modbus
service app can execute an already queued command while HA is offline. Check the current state after a restart rather
than assuming the schedule ran.

When using `automations.yaml` directly instead of the UI editor, add this as
one list item. Do not add a second `automation:` section to configuration.yaml.

## Change phases deliberately

Select **Requested phases** on the device page before automating a change.
With the default preparation enabled, an active charge resumes automatically after the switch and the transition interval. An automation that sends a separate resume can replace a pending phase change. Failed confirmation retains the pause. The PV blueprints do not coordinate dynamic phase switching.

See [Phase switching](charging-controls.md#phase-switching).

## Recovery and notifications

Error 200 is recovered automatically when writes are enabled and the heartbeat
is healthy. The wallbox service handles this on its own; no automation is
needed. If the error returns, investigate
[heartbeat failures](../guide/troubleshooting.md#error-200-energy-manager-unavailable).
Repeated recovery is not a substitute for a functioning connection.

Use **Notify on a grid-operator downgrade** to see when a hardware restriction
starts and ends. The integration observes that restriction; it cannot remove it.

## React to activity

**Activity** reports commands the service carried out and changes the wallbox
reported on its own: a car plugged in or unplugged, a charge that started or
stopped, a fault that appeared or cleared, an RFID decision, a downgrade, a
cable lock or a phase switch. It creates no entry at startup; see the
[event types and attributes](entities.md#activity). Use a state trigger on the
entity and filter its `event_type` attribute; the other attributes hold the
values of that moment, for example the energy of the session that just ended
or the `result` of a command. This follows Home Assistant's
[event-entity pattern](https://www.home-assistant.io/integrations/event/).
Use a state trigger, not a raw event-bus trigger.

This example reports the charged energy when the car is unplugged, raises a
notification for a wallbox fault, and one for a rejected command, an uncertain
write, a phase-pause timeout or a recovery that did not clear the error.
Replace the entity ID with your actual **Activity** entity. The action and
reason in the message are stable automation values, so they work in every UI
language. Read the [event meanings](entities.md#activity) before using an
outcome to issue another command.

```yaml
alias: Wallbox activity
triggers:
  - trigger: state
    entity_id: event.mennekes_amtron_activity
    not_from:
      - unavailable
    not_to:
      - unknown
      - unavailable
conditions: []
actions:
  - choose:
      - conditions:
          - condition: template
            value_template: >-
              {{ trigger.to_state.attributes.event_type == 'vehicle_unplugged' }}
        sequence:
          - action: notify.notify
            data:
              message: >-
                Charged {{ trigger.to_state.attributes.session_energy | round(1) }} kWh.
      - conditions:
          - condition: template
            value_template: >-
              {{ trigger.to_state.attributes.event_type == 'error_occurred' }}
        sequence:
          - action: persistent_notification.create
            data:
              notification_id: wallbox_error
              title: Wallbox error
              message: >-
                Error {{ trigger.to_state.attributes.error_code }}
                ({{ trigger.to_state.attributes.error_category }}).
      - conditions:
          - condition: template
            value_template: >-
              {{ trigger.to_state.attributes.event_type.endswith('_failed') }}
        sequence:
          - action: persistent_notification.create
            data:
              notification_id: wallbox_command_attention
              title: Wallbox command needs attention
              message: >-
                {{ trigger.to_state.attributes.action }}:
                {{ trigger.to_state.attributes.reason }}.
                Check the wallbox status before retrying.
mode: queued
max: 10
```

A reached charge target also ends in `charging_stopped`; the target's own stop
is reported as a command with reason `energy_goal` as well. Use `mode: queued`
so that a `charging_stopped` and a `vehicle_unplugged` from the same poll are
both handled.

The feed does not replay outcomes missed while HA was disconnected. Use the
current state to reconcile after a reconnect; this event entity is not a
persistent command journal. You can
[exclude it from Recorder](recorder.md#recorder-defaults) while keeping live
automation triggers.

## Call the current action

`mennekes_amtron_rtu.set_charging_current` takes these fields:

| Field | Meaning |
|---|---|
| `device_id` | The wallbox device, or a list of them. Required. |
| `current` | The limit in ampere: 6 to 32, or 0 with `allow_unlimited`. A value above the wallbox's own maximum or the configured cap is lowered to it; 0 removes the limit, the cap included. Required. |
| `allow_unlimited` | Must be `true` to send `current: 0`, which removes the limit. It is not a pause. |

```yaml
action: mennekes_amtron_rtu.set_charging_current
data:
  device_id: 0123456789abcdef0123456789abcdef
  current: 10
```

## Record charging energy

Add **Total energy** to the Energy dashboard's individual devices. The default
English ID is `sensor.mennekes_amtron_total_energy`; check your actual entity.
Keep this sensor recorded. It is **not usable for billing**. See
[Recorder](recorder.md) before excluding sensors from history.
