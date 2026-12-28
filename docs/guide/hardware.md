# Connect the wallbox to your home

[Back to setup](README.md#setup) · [Connection problems](README.md#help)

Check the label on your wallbox. This guide covers **Amtron 4You 300** (including 310), **Compact 2.0s** and **Start 2.0s**.

## What you need

Choose one route. Both use the same RS-485 connection inside the wallbox.

| Where is Home Assistant? | What to use | How it connects |
|---|---|---|
| Close to the wallbox | USB to RS-485 adapter | Wallbox → RS-485 cable → adapter → USB on the Home Assistant machine |
| Elsewhere in the house | LAN to RS-485 adapter | Wallbox → RS-485 cable → adapter → home network |

A LAN adapter needs power and a network connection. With a PoE model, check that the switch or injector provides the power the adapter requires. You do not need a USB adapter as well.

## Before the installer leaves

**Have an electrician do the work inside the wallbox.** Leave the car unplugged.
The electrician must isolate the supply and follow the installation instructions for your exact model.

- Ask the electrician to check the RS-485 terminals, cable, reference connection and termination against the wallbox and adapter manuals. Have them confirm the safe current limit and what the wallbox will do if the connection fails.
- MENNEKES marks the data lines **A (+)** and **B (−)**. Adapter lettering can vary. Have the electrician verify polarity on both devices.
- For satellite mode the electrician sets **bank S1, DIP 4 and DIP 5** to **ON** and restarts the wallbox. This step enables external control.
- Ask how any grid-operator control is connected. A separate **XG1** input can limit charging. If another energy manager already controls the same RS-485 wires, stop here. Modbus RTU allows exactly one master, even if you only want readings.

Have the installer write down the actual values. Check the wiring in the installation instructions for your model **(Manual)**. The switch positions and defaults are on page 2 of the [MENNEKES setup sheet](https://www.mennekes.de/fileadmin/MEN-Deutschland/emobility/01_documents/04_installer/Modbus_RTU_Specification_AMTRON_4You300_Compact_2.0s_Start_2.0s-v2.5.pdf#page=2) **(Spec)**.

| Setting | Default |
|---|---|
| Wallbox address | **50** |
| Baud rate | **57600** |
| Serial format | **8N2** (8 data bits, no parity, 2 stop bits) |

## Making the adapter visible to Home Assistant

### USB

Plug the adapter into the machine running the app or the direct connection.
For a virtual machine, assign the USB device to that machine first. If you run
Home Assistant Container, make the device available to the container.

Select the adapter in the setup list. If several paths identify the same adapter,
prefer the one containing `/dev/serial/by-id/` so it remains identifiable after a restart.

### LAN

1. Find the adapter in your router’s connected devices. Reserve its IP address so it stays the same. Allow access only from the machine running the app or Home Assistant. Never forward the port to the internet.
2. Set the adapter’s serial side to the wallbox baud rate and format above. Set it to **TCP server** and note its listening port. **502** is the suggested port in the form. Use the actual port if different.
3. Match the mode at both ends. Choose **RTU over TCP** for a transparent adapter. Choose **Modbus TCP** only if the adapter converts Modbus TCP to RTU. If it offers storage or polling, select request/reply instead. Disable automatic serial queries, heartbeat packets, registration packets and buffered replay.
4. In the app or integration, enter the adapter’s IP and port plus the **wallbox address**. Leave the USB field empty. If you see a service URL field, go back and choose the LAN connection.

**Compatible Waveshare adapter?** If the setup offers to configure it, check the detected model and address before applying settings. The adapter restarts. Wait for it to reconnect. If the option is unavailable, use the manual steps above.

## Checking that it worked

[Continue with setup](README.md#setup). Start in read-only mode. Check that the
wallbox identity and measurements match your installation before enabling control.
If the adapter connects but no wallbox appears, check the address, speed and format
at both ends. Ask the installer to check satellite mode and wiring if it still fails.
