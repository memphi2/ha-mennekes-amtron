# Why isn’t my car charging?

[Setup](README.md#setup) · [Charging](README.md#charging) · [App](app-guide.md) · [Get help](#getting-help)

Open the wallbox in **Settings → Devices & services → Mennekes Amtron RTU**.
Read **Charging wait reason** first. With the app, you can also open **Overview**.

| What you see | Check first |
|---|---|
| No readings | [USB or LAN setup](#the-config-flow-cannot-connect) |
| The app works but Home Assistant asks for credentials | [App discovery](#app-connection-and-discovery) |
| No switches or targets | [Missing controls](#entities-are-missing) |
| Plug & Charge is waiting | [Vehicle recognition](#virtual-plug--charge-is-waiting) |
| A pause or 6 A setting you did not choose | [Activity](#understand-the-activity-timeline) and [departure planning](#targets-and-departure-planning) |
| Error 200 | [Restore the connection](#error-200-energy-manager-unavailable) |
| A change is waiting | [Current and phase changes](#the-charging-current-does-not-follow) |

## Understand the activity timeline

Filter Home Assistant’s **Activity** by the wallbox’s **Activity** entity. Find the first change near the time of the problem. In the app, use **Overview → Recent command results**.

- A request from **Home Assistant** may come from a person or an automation. Check your automation history for the same time.
- A **departure plan** can lower the current near the end. A **target** can pause charging. **Plug & Charge** controls permission to start.
- A successful command means the wallbox accepted the request. Look for **Charging started** or a rise in **Total power** to confirm that the car drew power.

## The config flow cannot connect

Check the [hardware checklist](hardware.md). Only one system can use the adapter. Stop an old connection before trying a new one.

- **USB adapter missing** · Check the USB connection. If Home Assistant runs in a virtual machine, assign the USB device to it.
- **LAN adapter unreachable** · Confirm the IP and listening port in the adapter settings. The port for the adapter’s web page can be different.
- **Adapter reachable but no wallbox readings** · Check that both ends use the same mode, wallbox address, speed and format. Ask your installer to check satellite mode and wiring.
- **Different wallbox reported** · Stop setup and check which adapter you selected. Keep the existing entry until you have identified the wallbox.

## App connection and discovery

On Home Assistant OS start the app, save the connection and restart the app. Wait for live readings in **Overview**. Confirm discovery in **Devices & services**. If the setup asks for a URL and token, go back to the discovered device. The adapter IP belongs in the app’s **Connection** settings.

If the app stops, open its **Log** tab. Check the last setting you changed. If an update is required, update the app first.

### Renew service access

Open the existing entry in **Devices & services** and confirm the access prompt. For the Home Assistant OS app, Home Assistant retrieves fresh credentials. For a separately hosted service, enter its current token. Never post a token in a support request.

## Entities are missing

- **Only readings appear** · With the app, turn **Read-only** off in **Configuration**, save and restart the app. With a direct connection, choose **Configure → Wallbox → Current limit and polling → Modbus master**.
- **Cost or percentage target missing** · Set up [charging costs](README.md#electricity) or a [vehicle profile](README.md#vehicle) and select the right car.
- **Dashboard reports a missing entity** · Leave edit mode. Compare the template with the entity IDs under **Devices & services → Entities**. A language change does not rename existing IDs.

## Charging status is being checked

Wait for the next readings. If the message stays, check the connection and compare the car’s display with the wallbox. Avoid repeating a command while its result is unclear.

## The charging current does not follow

**Charging current limit** is the most the car is offered. Check **Total power**, the car’s own limit, its schedule and any solar automation. The installation or grid operator can also limit the current.

If a change is pending, wait for the displayed time. The default wait between state changes is 300 seconds. Use **Cancel pending change** to withdraw a waiting request. **0 A removes the software limit.** Use **Charging paused** to stop.

## Phase switching leaves charging paused

The wallbox can pause before changing phases. Let the change finish, then check the selected phases and **Charging wait reason**. Only a previously active charge can resume automatically. If switching fails, confirm that your car supports it before trying again.

## Virtual Plug & Charge is waiting

1. Check **Plug & Charge decision**. The car may report its cable later than the wallbox. Leave it plugged in while waiting for the update.
2. Open the vehicle profile. Check that the selected car reports both **plugged in** and **home**. If several cars match, check the selected signals for each profile.
3. If authorization has succeeded, check **Charging wait reason**, any RFID requirement, a deliberate pause, a reached target or a planned departure.

For a visitor, check the limits first and use **Start guest charging**. It grants permission for this plug-in and can lift a pause. The wallbox must be unlocked.

## Targets and departure planning

- **The car waits or charges at 6 A** · Check your next departure. The plan may start later and reduce current near the end. Clear the target time if you no longer want the plan.
- **The car continues past the requested percentage** · Check the active vehicle and the last charge-level report. With missing data charging can continue. Use the car’s own maximum for a hard limit.
- **The energy target stopped the charge** · Check the meter and remaining target. After a meter reset, set a new goal. If the target was reached, clear or increase it before resuming.
- **A guest stopped early** · Check both the energy or money limit and the end time. The first limit reached ends charging. Energy already delivered since the target was set counts.
- **Cost or loss unknown** · Check the current price, tariff year and car’s last charge. For a complete estimate, let the wallbox report an unplugged car before the next charge and leave it connected to Home Assistant throughout.

## Heartbeat or service connection repair

Check that the app is running and the adapter is reachable. Restore the connection first. Connection repairs close when fresh readings confirm recovery.

## Error 200, "Energy manager unavailable"

The wallbox lost the signal it expects from its controller. Restore the connection and wait for automatic recovery with control enabled. If the error remains, open **Settings → System → Repairs** and follow the prompt or use **Recover from error**. A deliberate pause stays in place. If the error returns, note when it happens and check for adapter disconnects or app restarts.

### An occasional “No response received after 0 retries”

If readings continue normally, note the time and watch for repeats. If the message recurs, check for a second controller and inspect the USB or LAN connection. Avoid restarting before collecting information about the interruption.

## Saved charging settings could not be loaded

Review the repair before confirming a reset. It replaces the saved charging settings with a pause, release off, a 6 A setting and no targets. In read-only mode the app cannot stop a physical charge. Review limits and Plug & Charge settings before enabling release and resuming.

## Getting help

[Ask for help](https://github.com/memphi2/ha-mennekes-amtron/issues/new/choose). Include your wallbox model, versions, USB or LAN, app or direct connection, what you tried, the time and the exact message. Remove passwords, tokens, serial numbers, addresses and vehicle details before sharing anything.

### Watch app Modbus communication live

If support asks for a recording, open **Diagnostics → Log** in the app. Start recording, reproduce the problem once if safe and stop recording. Review the download before sharing an excerpt.
