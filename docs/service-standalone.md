# Run the Modbus service with Docker or Python

[User guide](guide/README.md) · [Dashboard cards](guide/README.md#dashboard) · [Help](guide/troubleshooting.md)

Use this guide for Home Assistant Container or a service on another host.
Home Assistant OS users can use the simpler [app installation](guide/README.md#3-connect-with-the-app-or-directly).
Both options keep the heartbeat independent of Home Assistant Core.

Use service **1.1.0 or newer** (API 1). The integration and service can have
different version numbers. See [Updates](#operation-and-updates). The web interface needs Supervisor Ingress.
For a standalone installation, use the wallbox controls in Home Assistant,
including [guest charging](guide/README.md#charging).

## 1. Prepare the serial handover

The service must be the only Modbus master on the bus, including in read-only
mode. If HA currently owns the adapter, follow
[Move an existing wallbox](guide/README.md#3-connect-with-the-app-or-directly) first:
note the controls, disconnect the vehicle and disable the existing direct entry.
Keep that entry to retain its device and entity IDs.

Configure the wallbox's [fallback behavior](safety.md#the-heartbeat-and-what-happens-without-it).
The independent service survives HA outages; service, host, USB, network or
gateway failures can still interrupt the heartbeat.

## 2. Create the configuration

Create a private data directory containing `options.json`:

```json
{
  "serial_port": "/dev/ttyUSB0",
  "connection_type": "serial",
  "device_id": 50,
  "baudrate": 57600,
  "frame": "8n2",
  "token": "REPLACE_WITH_A_RANDOM_SECRET_OF_AT_LEAST_32_CHARACTERS",
  "read_only": true,
  "current_cap": 6,
  "listen": "0.0.0.0",
  "port": 8765
}
```

Replace the token placeholder with a random secret of **32–8183 printable ASCII
characters without spaces**. Control characters are not accepted because the
token must fit in a valid HTTP authorization header. Match the serial settings to the wallbox.
The default current cap is **6 A**; leave read-only enabled for the first check.
The service also accepts `scan_interval` and `measurement_interval`, which default
to 5 and 30 seconds. Protect this directory and its backups: they contain both
the credential and saved charging intent.

The service also accepts
`"state_change_interval_seconds": 300` (whole seconds, 0–3600). It controls
the wait between charging-state changes; early pause/resume, phase, release and
lock changes are queued. A stop replaces older pending work and also waits for
its due time. Zero disables the longer wait;
technical write guards remain. See
[Waiting between charging changes](reference/charging-controls.md#waiting-between-charging-changes).

Set `"pause_before_phase_switch": false` only if all vehicles using the wallbox support direct phase switching. With preparation enabled (default), a previously active charge can resume on the same plug-in after the state-change interval.

A standalone service reads `options.json` only at its start. Home Assistant
does not offer these settings for it; edit the file and restart the service.

The service also accepts `"phase_switch_grace_seconds": 5` (whole seconds,
0–30). This is an additional wait after live pause confirmation, before the
final status check and phase write. Zero disables only this grace time. It does
not replace the state-change interval or the bounded pause-confirmation check.

The API uses plain HTTP. Put it on a trusted private network or use an HTTPS
reverse proxy outside that network. Do not expose it to the Internet. The HA
client does not follow redirects, and credentials must not be embedded in its
URL. See [Security](../SECURITY.md#app-and-standalone-service).

### LAN adapter configuration

For a LAN-to-RS-485 adapter, replace `serial_port`, `baudrate` and `frame` with:

```json
{
  "connection_type": "rtu_over_tcp",
  "host": "192.168.1.40",
  "tcp_port": 502
}
```

Keep the other settings, including `device_id`, token and read-only mode, from
the full example. Use `modbus_tcp` instead for a gateway that translates Modbus
TCP to RTU. Set the serial baud/frame on the adapter, and match its listening TCP
port. No local serial path or container device mapping is needed for LAN.
The service's HTTP `port` remains **8765**; it is independent of `tcp_port`.
See [LAN setup and network access](guide/hardware.md#lan).

#### Optional TCP login

If a supported Waveshare adapter already has TCP login enabled, additionally
set `tcp_authentication` to `true` and `tcp_auth_password` to its existing web
password in your private service configuration. Leave these unset for ordinary
LAN adapters. This does not enable or disable login on the adapter itself;
configure that separately. The password is separate from the service API token.
It must contain 1–9 printable ASCII characters without spaces. This protocol
provides no traffic encryption and has a known firmware weakness; see
[TCP login and its limits](reference/lan-adapters.md#tcp-login-and-its-limits).

## 3. Start the service

Choose Docker or Python. In either case, use a restart policy or process manager
that runs independently of Home Assistant.

### Docker

Use the **source release** linked in the
[stable catalog](https://github.com/memphi2/ha-mennekes-amtron/tree/apps).
Download that release's source archive and unpack it. From its root, build
on a Linux amd64 or arm64 host with internet access and Docker installed.

```bash
docker build --pull -t amtron-modbus-service:local .
```

Use the release source for standalone installations. The app catalog adds
Supervisor-specific permissions that a standalone container does not need.

Configure the container with:

| Setting | Value |
|---|---|
| Image | `amtron-modbus-service:local` |
| Data mount | Your private data directory mounted at `/data` |
| Device mapping | USB only: map the required serial adapter to the path in `options.json`. None for LAN. |
| Network | A private network reachable by HA |
| Restart policy | Independent of the HA container, for example `unless-stopped` |

No privileged container or host networking is needed. The image runs as its
own user, **UID 10001**, never as root, and the service gives up every
capability at its start. Make the data directory and `options.json` readable
and writable for that user, for example `chown -R 10001 /path/to/data`, or run
the container as the directory's owner with `--user`. For USB, the user needs
the group of the adapter on the host: add it with
`--group-add "$(stat -c %g /dev/ttyUSB0)"`. `--cap-drop=ALL` and
`--security-opt=no-new-privileges` work and are recommended.

The container reads `/data/options.json` and saves intent to `/data/intent.json`.
Record the source tag. For updates, build the new tag before stopping the
old container. Keep the data mount and run only one instance at a time.

### Python

On Linux amd64 or arm64, activate a fresh Python 3.14 virtual environment
in the release source directory and install the verified wheels.

```bash
python -m pip install --only-binary=:all: --require-hashes -r requirements-service.txt
python -m pip install --no-deps --no-build-isolation .
python -m pip check
amtron-modbus-service --config /path/to/options.json --state /path/to/intent.json
```

The package contains the driver/service and its dependencies; Home Assistant is
not a dependency. Run it as an ordinary user, not as root: the service gives up
every capability at its start, so root could reach only root's own files. Give the process a writable state directory and either access
to the serial adapter or network access to the LAN gateway. Run it under an
independent process manager.

## 4. Connect Home Assistant

For a new wallbox, choose **Add integration → Mennekes Amtron RTU → Connect to the
Modbus service**. For an existing direct USB or LAN connection, use **Reconfigure** and
choose the service connection. Enter the service URL, such as
`http://amtron-service:8765`, and the token from `options.json`. The hostname must
be reachable from HA; `localhost` refers to HA's own host or container.

This URL addresses our HTTP service, not the LAN gateway's Modbus port. The
service's `host` and `tcp_port` options separately select the gateway.

Standalone services use manual URL/token setup. Supervisor's automatic discovery
is available only for the HA OS app. The service's wallbox serial
number must match the existing entry. Re-enable that entry if it remains disabled.

Compare readings while read-only. Then set the permitted `current_cap`, change
`read_only` to `false`, save the file and restart the service. Configuration is
read at startup; this briefly interrupts the heartbeat. HA needs no restart. After
fresh writable status, HA enables the controls automatically; no additional HA
write switch is needed. The app's current cap constrains limited-current
commands; deliberately selecting **0 A**
removes the EMS limit while hardware limits remain in force.

HA does not replay old commands after permission changes or reconnection. The
service may still recover error 200 automatically by reasserting its saved
charging state, including a deliberate pause.

Reapply and verify the noted pause, current and charging-release settings before
reconnecting the vehicle. Complete the [handover checks](guide/README.md#first-charge).

## Operation and updates

Use the HA controls for daily charging and the service configuration for write
permission and Modbus polling. Keep the state directory across restarts and
updates. A Core restart leaves the service running; a service update interrupts
its heartbeat briefly. Do not run the old and new service together on the bus.

Keep the clocks of the service host and Home Assistant in sync, for example
with NTP. The service reports when a car was plugged in by its own clock, and
Home Assistant compares that with the car's report; more than two minutes
apart, a car may not be confirmed for its plug-in.

An integration update alone does not require a service restart. When both
updates are available, update the service first and wait for it to initialize.
Keep the same data directory to preserve charging settings, limits, the vehicle
plan and credentials. Then update the integration and restart Home Assistant.

With writes enabled, the service keeps the heartbeat running while Home Assistant
restarts. After a service restart, guest charging resumes only if the service
can confirm the same plug-in. Otherwise, start guest charging again.

[Everyday operation and troubleshooting](guide/troubleshooting.md)
