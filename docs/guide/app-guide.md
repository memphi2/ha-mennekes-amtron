# Use the app while charging

[Connect the wallbox](README.md#setup) · [Home Assistant dashboard](README.md#dashboard) · [Help](troubleshooting.md)

Open **Settings → Apps → Mennekes Amtron Modbus Service → Open Web UI** as an administrator. With a direct connection, use the wallbox controls in Home Assistant instead.

## Overview

Start here if the car is waiting. Check the reason, the next change and its earliest time. **Charging now** and the power reading tell you whether the car is actually drawing power.

Open **Recent command results** to see what last changed the current or paused the charge. The app shows the requested current. The car may draw less.

<details>
<summary>Show an example of the overview (German interface)</summary>

![Wallbox overview with recent command results](images/overview-activity-de.png)

</details>

## Charge targets

Open **Charging**. Change one target at a time and save it. The same values appear in Home Assistant.

- **Energy target** counts additional kWh from the time you save it.
- **Cost target** replaces the energy amount. Set up your electricity price in Home Assistant first.
- **Vehicle charge target** uses the selected car’s battery percentage. Set up the car in Home Assistant first.

<details>
<summary>Show an example of the charging page (German interface)</summary>

![Shared limits, vehicle target and guest start](images/charging-de.png)

</details>

## Target time

For a guest, this is the time to stop. For a car with departure planning enabled, this is the time to be ready. Edit the vehicle profile and planning settings in [Home Assistant](README.md#vehicle).

## Guest charging

Plug in, check the saved limits and press **Start guest charging**. Optional limits stop the session at the first one reached. To interrupt it, press **Pause guest charging**. Unplugging ends guest permission.

## Runtime settings

Under **Settings → Runtime**, set the current cap and waiting interval. Save to apply. Use the app’s **Configuration** tab for **Read-only** and restart the app after changing it.

## Connection

Under **Settings → Connection**, select the USB adapter or enter the LAN adapter’s IP address and port. Save and restart the app with the car unplugged. [Check your adapter settings](hardware.md).

## Registers

If support asks for a particular reading, open **Diagnostics → Registers** and look up its name. Normal charging needs no changes here.

## Log

For an intermittent problem, open **Diagnostics → Log**, start recording and note the time of the problem. Stop recording afterwards. Check any download for private information before sharing it.
