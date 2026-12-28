# Connect your Amtron

## First setup

Leave the car unplugged. Ask your installer to confirm that the wallbox is ready for external control. [Check the hardware](https://github.com/memphi2/ha-mennekes-amtron/blob/v1.1.0/docs/guide/hardware.md).

Install **Mennekes Amtron RTU** in Home Assistant. If you already control the wallbox directly, note the current, pause and release settings. Disable the existing entry before starting the app. Keep the entry so your dashboard still works.

1. Leave **Read-only** on. Start the app and open **Web UI → Settings → Connection** as an administrator. The web interface requires Supervisor 2026.10.4 or newer. You can also use **Configuration**.
2. Choose your connection below. Save, then restart the app from **Info**. Enable **Start on boot** and **Watchdog**.
3. Check **Overview** for current wallbox readings. In Home Assistant, open **Settings → Devices & services** and confirm the discovered wallbox. No address or token needs copying. Re-enable the existing entry if it stays disabled.
4. To control charging, set a suitable current cap. In the app’s **Configuration** tab, turn **Read-only** off, save and restart the app. The controls appear in Home Assistant once the app reconnects.
5. Check the current, pause and release settings before plugging in. [Try your first charge](https://github.com/memphi2/ha-mennekes-amtron/blob/v1.1.0/docs/guide/README.md#first-charge).

## Connection settings

| What you have | What to select |
|---|---|
| USB to RS-485 adapter | **USB / RS-485** and the adapter from the list |
| LAN adapter forwarding serial data | **RTU over TCP** and the adapter’s IP address and listening port |
| LAN adapter converting Modbus TCP | **Modbus TCP** and the adapter’s IP address and listening port |

The wallbox address defaults to **50**. The usual speed and format are **57600** and **8N2**. Use the actual settings from your installer. For LAN, configure speed and format on the adapter. Use port **502** only if it matches the adapter. Keep the adapter on a private network.

## Daily use

| I want to… | Where to go |
|---|---|
| Check why the car is waiting | **Overview** |
| Change a limit or start a guest | **Charging**. Save each changed target before pressing **Start guest charging**. |
| Pause or resume | **Charging paused** on the wallbox in Home Assistant. **0 A removes the current limit.** |
| Set up a car or plan a trip | Home Assistant → **Mennekes Amtron RTU → Configure → Vehicles** |
| Change the current cap or waiting time | **Settings → Runtime**. Save to apply. |
| Change between USB and LAN | **Settings → Connection**. Save and restart the app. |

## Updates

Unplug the car before an app update. Keep the existing app repository. Installation and updates can take several minutes and need internet access. If both updates are available, update the app first. Restarting the app or the host interrupts the wallbox connection.

## Help

- **No wallbox found** · Check the connection settings, restart the app after saving and check that no other system uses the adapter.
- **No controls** · Check **Read-only** in the app’s **Configuration** tab. There is no second switch in Home Assistant.
- **Error 200** · Restore the connection and let the app recover. If the error remains, open **Settings → System → Repairs** in Home Assistant.

[Charging, guest access and dashboard cards](https://github.com/memphi2/ha-mennekes-amtron/blob/v1.1.0/docs/guide/README.md)
