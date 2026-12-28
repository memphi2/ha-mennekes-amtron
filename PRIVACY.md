# Privacy

[User guide](docs/guide/README.md) · [Support](SUPPORT.md)


## What this integration collects

Wallbox control has no cloud dependency or telemetry.
Direct mode speaks Modbus through a local
USB/serial adapter or an outgoing TCP connection to a configured LAN-to-RS-485
gateway. Service mode exchanges wallbox readings and control commands
with the configured Modbus service URL. Keep that service on a trusted private
network, or protect its HTTP connection with HTTPS. The gateway Modbus connection
itself is unencrypted and has no authentication by default. The optional
Waveshare login has known protocol weaknesses and does not provide TLS
protection; restrict gateway access to a trusted private LAN. See
[Security](SECURITY.md#app-and-standalone-service).

Supervisor builds the app on your device. Installation and
updates contact the base image registry and Python package hosting services
(Docker Hub, PyPI and their download hosts). They can see the requesting IP
address and requested artifacts. The build uses the app source and dependencies.
It does not need your wallbox connection settings or vehicle data.

## What is stored in Home Assistant

- The serial port path, bus parameters and Modbus device address, in the
  config entry for direct USB mode. Direct LAN mode stores the gateway host,
  TCP port, connection protocol and device address. When optional TCP
  authentication is enabled, it also stores the adapter's existing password.
  That password is not retained when authentication is disabled. Service mode
  stores the service URL and access token in the config entry; protect HA
  backups accordingly.
- The wallbox serial number, if the firmware exposes it, as the config entry's
  unique id and in the device registry.
- Register values, as entity states and in Home Assistant's recorder database
  like any other entity.
- If configured, vehicle source entity IDs, optional vehicle-provider and device
  selections for departure and charging history,
  and electricity-price/tariff settings in the integration options. Optional
  charging estimates retain the latest completed cycle, latest cost result and
  bounded loss totals with one correctable match in HA's local storage, outside
  Recorder. They do not retain a growing vehicle-history or price-history list.
- Optional departure planning stores the selected source entities, calendar and
  exact event title in the integration options, plus one departure and its
  source/finished marker in local storage. Calendar selection asks the chosen
  calendar for events over the next 14 days. The calendar provider may contact
  its own cloud service. The title is matched locally. The optional BavarianData adapter
  reads the last locally published timer sensors for the selected vehicle; no
  vehicle cloud refresh is requested. Timer weekdays and the vehicle time zone
  are optional local settings. The preconditioning blueprint's HA
  Text helper remembers the last attempted departure to avoid duplicate actions.
  A selected preconditioning action uses its vehicle integration, which may
  contact that vehicle's cloud service under its own privacy policy.

Optional vehicle profiles store up to eight local names, provider/device bindings,
selected entity IDs and independent feature settings. Automatic selection, when
explicitly enabled, reads configured local cable and home/location entities;
it does not request vehicle-cloud updates. The active profile and its selection
time are saved so charging-loss history cannot be reassigned to another car.
Loss totals remain bounded and separate per profile. Other vehicle integrations
may restore or cache values under their own policies.

Home Assistant remembers percentage targets and phase counts locally, with
up to 16 entries per store. The service remembers charging power and efficiency
for up to eight vehicles. **Reset learned charging data** clears the selected
profile’s phase count and learned model. **Remove profile** also deletes its
target. Binding a profile to a different vehicle retires its previous ID.
Cleanup runs when the entry reloads. If storage or the service is unavailable,
Home Assistant keeps the pending profile ID and retries on the next setup.
Check the logs and reload the entry after fixing the problem. Keep the service
connected until cleanup finishes. This does not purge Recorder or backups.

## What the independent service stores

Standalone service configuration contains its USB or LAN connection settings and
access token. LAN settings include the gateway host, TCP port and protocol,
plus the existing adapter password when optional TCP authentication is enabled.
The Supervisor app exclusively manages its own token in an owner-only
`service-token` file, reused across restarts. Supervisor stores the app's discovery
address and token and transfers them locally to Home Assistant; no network
broadcast or cloud discovery is involved. Protect Supervisor backups as well. Its
small `intent.json` file stores the wallbox identity, pause/release intent,
resume current, charging targets, the source of a vehicle target and the
Plug & Charge and guest permission state. It is replaced when that durable state
changes. `departure-plan.json` stores the planned trip, the selected vehicle's
planning values and what the plan learned about that car's charging power and
efficiency. `charge-meter.json` stores the wallbox's total-energy readings with
their times for the running and the last plug cycle, when the car was plugged
in and unplugged, and a profile reference including the selection mode,
a truncated hash of the car binding and the local profile ID, or a marker
for ambiguous ownership. The display name is not needed for this record. This
log retains up to 2,048 readings. The service thins older samples while
preserving cycle boundaries. When loading a file, it accepts up to 8,192
readings before thinning. It saves changes to the plug cycle, including
unplugging and profile updates, and saves rising energy readings at
five-minute intervals. It also saves the log when stopping. Heartbeats and ordinary polls are not
persisted. Deleting the three files in the service's data folder while the
service is stopped removes this state. Protect service data and backups.

The app's **connection page**, displays locally mapped adapter
names and paths to an authenticated administrator through Supervisor Ingress.
Those names can contain the adapter's serial number. Connection changes are
saved in the app's Supervisor options. The page does not send the service token
or saved adapter password to the browser. It reports only whether a password
is present; a blank password field reuses it only for the same gateway host
and TCP port. A newly entered password is sent locally to the app for the
explicitly requested configuration.

Opening the app's **Live log** starts a capture. The service keeps up to
200 decoded transactions in RAM. The visible page renews the capture, which
expires within ten minutes after the last renewal. Disabling capture or
letting it expire erases the service buffer. The browser holds up to 2,000
lines. **Clear** empties the browser view and **Download** saves the filtered
lines to a local file. Capture adds no Recorder entries or service log files.
Serial numbers, text registers, network-login traffic and exception-message
contents are excluded. Only an authenticated administrator through Supervisor
Ingress can read or change this capture.

Optional adapter detection queries only the entered endpoint and shows its
model, firmware, native identifier and connection settings. A small temporary
in-memory cache binds detected devices to the administrator and current app
options; detection tokens expire after five minutes. The raw adapter settings
are not returned through the API or saved as a scan history. Explicit setup
may update the selected adapter's serial, TCP and authentication settings; it
does not change its existing password. This work makes no cloud requests and
does not run periodically or during normal reconnects. The HA user ID is used
transiently for access and request validation, without being saved or logged
by the page.

## Debug logs

The app’s decoded Live log and Home Assistant’s **pymodbus** debug logger
are separate. The latter can include raw Modbus frames, even after a timeout.
These may encode the serial number, readings or usage times. Enable debug
logging only while troubleshooting. Turn it off afterwards and remove raw
traffic, addresses and identifiers before sharing any log.

## What diagnostics contain

Enable **Minimal diagnostics** in the wallbox settings before downloading
a file for support. This optional mode uses cached connection status,
register layout and error counts only. It omits the serial hash, presence,
charging values, registers and event history. It does not change older
exports or logging. The following details describe the standard export.


The diagnostics download is built from an allowlist. It deliberately omits:

- the service access token and URL;
- the optional adapter password and authentication challenge/response frames;
- the LAN gateway hostname/IP address;
- the serial port path — a `/dev/serial/by-id/...` path contains the USB
  adapter's serial number. Direct USB mode reports only a category (`by-id`,
  `tty`, `other`); direct LAN reports its protocol. Service mode reports that
  it uses the service, without inventing adapter settings.
- the wallbox serial number — only a stable FNV-1a 64 hash of it. The raw serial-number
  register block is omitted too. This hash is a pseudonymous support
  identifier, not a cryptographic anonymization guarantee.
- optional vehicle/price source identifiers, vehicle charging history and the
  stored loss or cost estimates.

It includes the bus parameters, the device capabilities, the write counters
and a raw register image excluding identifying fields. Known identifiers are
also redacted when they appear inside transport error messages.

Plug & Charge diagnostics include the start time of the current plug session,
the release decision and each profile’s selection, cable and Home status,
including the last known Home status for a parked vehicle. These can reveal
when a vehicle was at home. Profiles appear as numbered slots without names,
VINs or GPS coordinates.

A bounded in-memory history retains at most 20 failed write attempts and
subsequent confirmations, with register addresses, software timings, packet
callback counts and predefined outcomes. It stores no packet contents or write
values and creates no Recorder rows or files. The service exposes this history
only through its authenticated diagnostics endpoint, requested on demand.

A separate in-memory timeline retains up to 40 recent connection, heartbeat,
write and recovery events with relative times and optional register addresses.
Diagnostics may reveal presence and usage patterns. Review each export before
sharing it. GitHub issues and their attachments are public.

## Charging data

Charging sessions say when somebody was at home and when a vehicle was
charged. This integration keeps that data in Home Assistant and, when used,
the local Modbus service. Optional vehicle-energy and price sources are read
from existing HA entities or BavarianData's local history action; this
integration does not request a cloud refresh. Other integrations have their
own privacy policies. If you export data, share diagnostics or share backups,
you decide to share their contents.

## German network tariffs

You enter prices and time windows in Home Assistant. The integration stores
these settings locally. It does not read your Home coordinates for tariff
selection, contact a network operator or download tariffs at the new year.
An external electricity price sensor follows its own integration's privacy policy.

## Vehicle identifiers and Recorder

The BavarianData adapter reads a VIN from the local HA device registry
and checks the vehicle and returned history locally. Its service call requests
history by device ID and time window. HA can record those arguments as
`call_service` events. Older releases also sent the VIN in these arguments,
so existing Recorder data and backups may contain it in clear text.
Updating does not rewrite previous events.

The vehicle binding uses an unsalted SHA-256 hash of the VIN. This is a
pseudonym. Someone who knows the VIN can calculate the same value.
The vehicle provider has its own device records and retention settings.

## Review, export and removal

- Use HA history and diagnostics to review data. Downloaded files are separate
  copies. Keep backups private and remove exports you no longer need.
- [Remove the configuration entry](docs/guide/README.md#removal) to delete
  the integration's local per-entry stores. In direct mode this also removes
  the embedded service directory. If cleanup fails, check the HA logs and
  storage permissions for the affected entry. Removing the integration
  does not erase the wallbox, independent service, vehicle provider or helpers.
- Stop the independent service before removing its state files. Remove its
  configuration and credentials separately when decommissioning it. Never
  start a second bus owner to perform this cleanup.
- Recorder retention, long-term statistics and backups are managed separately
  by HA. Review their retention settings and any copies held elsewhere.
  Existing service events can remain until HA purges them. A backup can
  restore older data. Purging entity history alone may leave service events.
- For shared, workplace or rental charging, review who may see the data,
  why it is collected and how long it is kept before enabling vehicle tracking.
