# Mennekes Amtron Modbus Service

Keep charging or stay paused while Home Assistant Core restarts. This optional app connects to your Amtron through USB or LAN. Install **Mennekes Amtron RTU** separately to control the wallbox in Home Assistant.

**Already connected directly?** Unplug the car, note the current and pause settings, then disable the existing wallbox entry. Keep it so your dashboard continues to work.

1. Start the app with **Read-only** enabled.
2. Open **Web UI → Settings → Connection**, select USB or LAN, save and restart the app.
3. Confirm the discovered wallbox under **Settings → Devices & services**. The connection details are filled in for you.

[Set up the app](DOCS.md) · [Hardware checklist](https://github.com/memphi2/ha-mennekes-amtron/blob/v1.1.0/docs/guide/hardware.md) · [Dashboard cards](https://github.com/memphi2/ha-mennekes-amtron/blob/v1.1.0/docs/guide/README.md#dashboard)
