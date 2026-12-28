# Before you enable charging

[Setup](guide/README.md#setup) · [Hardware checklist](guide/hardware.md) · [Help](guide/README.md#help)

## Electrical work

Have an electrician install the adapter wiring and check the permitted current and the behavior after a connection loss. Leave the car unplugged during initial setup. Never open the wallbox to troubleshoot a Home Assistant message.

## Modbus RTU uses a single master

Only one system may use the adapter. When moving from a direct connection to the app, disable the direct entry first. When moving back, stop the app first. This also applies when you only want readings.

Keep LAN adapters on a private network. Restrict access to the machine controlling the wallbox. The wallbox’s own installation limits and any grid-operator restrictions still apply.

## The heartbeat, and what happens without it

The wallbox expects a regular signal while Home Assistant or the app controls it. A direct connection loses that signal during a Home Assistant restart. The app keeps sending it through a Core restart but cannot do so during an app restart, power failure or adapter outage.

Ask your installer whether the wallbox will pause, keep its last setting or use a preset current if that signal stops. Do not rely on Home Assistant to stop charging during a connection failure.

**Error 200?** Restore the connection. With control enabled, recovery runs automatically. If the error stays, open **Settings → System → Repairs**. An intentional pause stays in place. Check release, lock and pause before resuming.

## How to keep the car paused

Clear any planned departure, turn on **Charging paused** and check that power drops. **0 A removes the software current limit.** Moving the current slider, starting a guest charge or enabling an automatic schedule can resume charging.

## Virtual Plug & Charge

A newly recognized car can receive permission to charge and lift a previous pause. Vehicle reports may arrive late. Keep the wallbox’s own authorization if you need access protection. Guest charging does not unlock the wallbox.

## Phase switching can abort a charge

Check that your car supports changing phases during a charge. Keep the pause before switching enabled unless you know the car supports switching under load. Wait for confirmation before making another change. If the change fails, check **Charging wait reason** and the selected phases before resuming.
