# Use your Mennekes Amtron in Home Assistant

[Setup](#setup) · [First charge](#first-charge) · [Dashboard](#dashboard) · [Charging](#charging) · [Vehicle](#vehicle) · [Electricity](#electricity) · [Help](#help) · [Updates](#updates)

## Setup

### 1. Prepare the wallbox

Check the label for **Amtron 4You 300** (including 310), **Compact 2.0s** or **Start 2.0s**.
Keep the car unplugged. Read [Before you enable charging](../safety.md). Have an electrician connect the RS-485 cable, enable satellite mode and check the current limit and what happens if the connection fails.

| Choose one | What you need before opening Home Assistant |
|---|---|
| **USB** | A USB to RS-485 adapter plugged into your Home Assistant machine. If you run a virtual machine, assign the adapter to it. |
| **LAN** | A powered LAN to RS-485 adapter on your private network. Note its IP address, port and mode. No USB adapter is needed. |

**[Hardware checklist for you and your installer](hardware.md)** covers the switches, cables and adapter settings.
If an energy manager already uses the same connection, stop here. Only one system may access the wallbox through these wires, even in read-only mode.

### 2. Install Mennekes Amtron RTU

- **Home Assistant 2026.11 or newer** · [Open Marketplace](https://my.home-assistant.io/redirect/marketplace_repository/?owner=memphi2&repository=ha-mennekes-amtron&category=integration) and install **Mennekes Amtron RTU** by **memphi2**.
- **Home Assistant 2026.9 or 2026.10** · Find **Mennekes Amtron RTU** in HACS, download it and restart Home Assistant.

Complete any requested restart. Next, choose **one** of the two ways to connect.

### 3. Connect with the app or directly

**With the optional app on Home Assistant OS** · Recommended if you want charging or a pause to continue through a Home Assistant Core restart.

1. Switching from direct control? Note your pause, current and release settings. Disable the direct entry and keep it so your dashboard continues to work.
2. [Add the app repository](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fmemphi2%2Fha-mennekes-amtron%23apps). Under **Settings → Apps**, install **Mennekes Amtron Modbus Service**. Allow several minutes with internet access.
3. Leave **Read-only** on. Start the app. As an administrator, choose **Open Web UI → Settings → Connection** (Supervisor 2026.10.4 or newer). You can also use the **Configuration** tab. Enter the settings below, save and restart the app.
4. Under **Settings → Devices & services**, confirm the discovered wallbox. The app supplies its address and token automatically. Check the readings before enabling control.
5. Set the permitted current cap. In the app’s **Configuration** tab, turn **Read-only** off, save and restart the app. Enable **Start on boot** and **Watchdog**. Check any settings you noted before switching.

**Directly without the app** · Choose this for the simplest installation or if you use Home Assistant Container. Restarting Home Assistant briefly interrupts the wallbox connection.

1. Open **Settings → Devices & services → Add integration → Mennekes Amtron RTU**.
2. Choose **Direct serial connection** for USB or **Direct LAN adapter connection**. Enter the settings below. Confirm the wallbox identity and readings.
3. Under **Configure → Wallbox → Current limit and polling**, set the permitted current cap and choose **Modbus master** for **Control mode**.

| Connection | What to enter |
|---|---|
| USB | Select the adapter. The wallbox defaults are address **50**, **57600** baud and **8N2**. Use your installer’s values if different. |
| LAN | Enter the adapter IP, listening port (often **502**) and wallbox address (usually **50**). Choose **RTU over TCP** for a transparent adapter or **Modbus TCP** for a translating gateway. Set speed and format on the adapter. |

## First charge

Open the wallbox under **Settings → Devices & services → Mennekes Amtron RTU**.

1. Try **6 A** on **Charging current limit**. Check that **Wallbox locked** is off and **Charging release** is on.
2. Plug in the car and authorize it at the wallbox if required. Turn **Charging paused** off.
3. Check **Total power**. Once the car draws power, choose your usual current. The car can draw less than the limit.
4. Turn **Charging paused** on. Wait for confirmation, then turn it off to resume. If a change is waiting, check **Charging wait reason**.

To see charging energy on the Home Assistant Energy dashboard, add **Total energy** as an individual device.

**0 A removes the software current limit.** Use **Charging paused** to stop. Changing the slider can resume charging.

## Dashboard

Choose a card. **Basic** works with Home Assistant alone. For **Mushroom**, install [Mushroom](https://github.com/piitaya/lovelace-mushroom) through HACS first. Neither card requires helpers.

| Language | Basic | Mushroom |
|---|---|---|
| English | [Basic](../../examples/dashboard/basic.en.yaml) | [Mushroom](../../examples/dashboard/app.en.yaml) |
| Deutsch | [Standard](../../examples/dashboard/basic.de.yaml) | [Mushroom](../../examples/dashboard/app.de.yaml) |
| Français | [Standard](../../examples/dashboard/basic.fr.yaml) | [Mushroom](../../examples/dashboard/app.fr.yaml) |
| Nederlands | [Standaard](../../examples/dashboard/basic.nl.yaml) | [Mushroom](../../examples/dashboard/app.nl.yaml) |
| Italiano | [Standard](../../examples/dashboard/basic.it.yaml) | [Mushroom](../../examples/dashboard/app.it.yaml) |

1. Open the example, select **Raw** and copy the entire file.
2. Choose **Edit dashboard → Add card → Manual**, paste and save.
3. Leave edit mode. If an entity is missing, compare the names with **Settings → Devices & services → Entities**. Replace any IDs that differ. Home Assistant keeps the original IDs after a language change.

## Charging

Use the wallbox controls in Home Assistant or set targets on the [app’s Charging page](app-guide.md#charge-targets). Saving a limit alone does not start charging.

| I want to… | What to do |
|---|---|
| Pause until I come back | Clear a planned departure first, then turn **Charging paused** on. Turn it off to resume. |
| Add another 12 kWh | Set **Energy target** to **12**. Counting starts when you save it. |
| Spend about €5 | [Set your price](#electricity), then set **Cost target** to **5**. |
| Stop at 80% | [Set up the car](#vehicle), then set **Vehicle charge target** to **80**. |
| Remove a limit | Set that target to zero. **Clear targets** removes all targets including the time. The current limit stays unchanged. |

### Change phases

If your wallbox offers **Requested phases**, check that the car supports phase changes before using it. Leave the automatic pause enabled. Wait for the new phase setting to appear. If charging stays paused, check **Charging wait reason** before resuming.

### A visitor wants up to 10 kWh before 18:00

1. Plug in the visitor’s car. Review existing targets and clear any you no longer want.
2. Set **Energy target** to **10 kWh** and **Target time** to **today at 18:00**. In the app, save each change.
3. Press **Start guest charging**. This requests an immediate start, even during a pause. The wallbox must be unlocked and any local authorization still applies.

Charging ends at 10 kWh or 18:00, whichever comes first. You can use either limit alone, replace kWh with a cost target or leave all limits clear. The guest ignores your own car’s percentage target.

After an app restart, guest charging resumes only if the app can confirm the same car remained plugged in. Otherwise check the limits and press **Start guest charging** again. Guest permission ends when the car is unplugged. An unfinished energy or cost target can carry over. Check it before starting the next charge.

## Vehicle

Skip this section for ordinary charging and guests.

### Stop at 80%

1. Choose **Configure → Vehicles → Add profile**. Name the car and select its **BavarianData** device or an existing charge-level sensor in Home Assistant.
2. Optionally select the car’s own charge limit as a maximum. Save the profile.
3. On the wallbox, choose **Active vehicle**, set **Vehicle charge target** to **80%** and start charging as usual.

Changing a sensor for the same profile keeps its percentage target. Check the
target after the change. To clear it, set **Vehicle charge target** to **0%**.

Under **Configure → Vehicles**, choose **Reset learned charging data** to
relearn one car’s phase count, charging power and efficiency. Its target and
next departure stay in place. Choose **Remove profile** to delete that car’s
settings, target and learned values. Renaming a profile keeps its data.
Linking it to a different car starts a fresh profile.

If the car stops reporting its charge level, charging can continue. Set a hard maximum in the car itself.

### Recognize the car and allow charging

Create one profile per car. Select the car manually, or set up each profile’s **Detection signals** using its cable and home status. Then choose **Active vehicle → Automatic selection**.

To wait for one recognized car before allowing charging, turn on **Virtual Plug & Charge** on the wallbox device. Recognition alone only selects the profile. A fresh automatic release can lift an earlier pause. Keep the wallbox’s own authorization enabled if you need access protection.

### Leave tomorrow at 07:30 with 80%

In the vehicle profile, enable **Next departure**. Enter the **usable** battery capacity in kWh or select a suitable sensor. Set **Vehicle charge target** to **80%** and **Target time** to **tomorrow at 07:30**.

The plan can pause, start later and reduce the current to 6 A near the end. It applies to one trip. You can also copy a calendar event or a supported BavarianData climate timer. To start the climate system, open **Settings → Automations & scenes → Blueprints → Precondition before the next trip** and select the car’s climate action and lead time.

## Electricity

Open **Configure → Charging costs**. Enter your gross price per kWh or select a current price sensor such as Tibber. If the price already covers everything, choose no network adjustment.

- **German Module 2** needs the ordinary network price before reduction.
- **German Module 3** needs the three gross network prices, daily time windows, quarters and year from your operator’s price sheet. Enter one period per line, such as `17:00-20:00`. Update the figures each January.
- For **Charging losses**, open your vehicle profile. Select the energy received by the battery for the same charge. An unmatched reading can leave the estimate unavailable.

Costs and losses are estimates. Do not use them to bill visitors.

### Charge with surplus solar power

Open **Settings → Automations & scenes → Blueprints → Charge from PV surplus**. Choose a sensor reporting available surplus as positive W or kW and select the phases your car uses. This automation holds at least 6 A. Add **Pause and resume on PV surplus** if charging should stop when sunlight is low.

## Help

Start with **Charging wait reason** on the wallbox. Check **Activity** for the last change or open **Overview** in the app.

| What happened? | What to check |
|---|---|
| I see readings but no controls | Check **Read-only** in the app or **Control mode** for a direct connection. |
| Home Assistant asks for a service URL or token | On HA OS, wait for the app to connect to the wallbox, then confirm discovery under **Devices & services**. The LAN adapter’s IP belongs in **Connection**. |
| USB or LAN does not connect | Check the [adapter settings](hardware.md#making-the-adapter-visible-to-home-assistant). Stop any other system using the same adapter. |
| The car will not charge | Check lock, release, pause, completed targets and the car’s own charging schedule. |
| Plug & Charge is waiting | Open **Plug & Charge decision**. The car may report the cable later than the wallbox. Check for fresh cable and home signals for the right car. |
| A change is pending | The usual wait is 300 seconds. Wait for confirmation or press **Cancel pending change**. |
| Error 200 | Check power, adapter and app. Restore the connection and allow automatic recovery. If the fault remains, open **Settings → System → Repairs**. |

**Sharing diagnostics?** Open **Configure → Wallbox**. For a direct
connection, open **Current limit and polling**. Enable **Minimal diagnostics**,
save, then download a new diagnostics file. It contains connection status,
register layout and error counts. Earlier downloads stay unchanged.
Raw **pymodbus** debug logs can contain identifying data. Do not post them
unedited.

Still stuck? [Check the symptom](troubleshooting.md) or [ask for help](https://github.com/memphi2/ha-mennekes-amtron/issues/new/choose). Include what you pressed, what you expected and the time of the event. Remove personal data and passwords from screenshots.

### Where do I change settings later?

| Setting | Where to change it |
|---|---|
| Direct USB or LAN | **Settings → Devices & services → Mennekes Amtron RTU → Reconfigure** |
| App USB or LAN | **Open Web UI → Settings → Connection**. Save and restart the app. |
| App current cap and waiting time | **Open Web UI → Settings → Runtime**. Save to apply. |
| Car profiles, departure planning and prices | **Mennekes Amtron RTU → Configure** in Home Assistant |

## Updates

Back up Home Assistant, unplug the car and keep the existing entry. Moving from HACS to Marketplace also keeps the same wallbox. If both updates are available, update the app first, then the integration. Verify current, pause and release afterwards. Keep the same app repository. An app update needs internet access and may take a few minutes. A Core restart leaves the app running. Restarting the app or host can interrupt charging.

The app and integration can have different version numbers. If only the
integration has an update, leave the app running.

## Removal

To remove the integration, stop charging and its automations first. Remove the wallbox under **Devices & services**. Stop the separate app as well before another system takes control.
