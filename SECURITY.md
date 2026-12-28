# Security

[User guide](docs/README.md) · [Supported versions](SUPPORT.md) · [Privacy](PRIVACY.md)

## Reporting a vulnerability

Report suspected vulnerabilities privately through the repository’s
[security advisories](https://github.com/memphi2/ha-mennekes-amtron/security/advisories).
Include the Home Assistant, integration and app versions, the wallbox model
and the steps that reproduce the problem. Remove passwords, tokens, serial
numbers and raw traffic. Keep unresolved vulnerabilities out of public issues.
Report wallbox firmware problems directly to MENNEKES.

## Protect your wallbox

- **Use one Modbus controller.** Connect either Home Assistant directly or
  the Modbus service. Even a read-only connection sends requests. Disconnect
  other controllers before setup, discovery or testing.
- **Protect the wiring.** Anyone with physical access to the RS-485 pair
  can communicate with the wallbox. Have your installer set the electrical
  limits and the fallback behavior for a lost heartbeat.
- **Restrict access in Home Assistant.** People with control permissions
  can release charging, pause it or restart the wallbox. Vehicle recognition
  relies on sensor readings and does not prove a driver’s identity.
- **Check what happens during an outage.** The app keeps the last charging
  state and heartbeat while Home Assistant Core restarts. A direct connection
  interrupts the heartbeat. A host or adapter failure can interrupt either
  connection. See [Safety and limits](docs/safety.md).

## LAN adapters

Keep the adapter on a trusted private network. Allow access only from the
host running the Modbus connection. Never expose the Modbus port or the
adapter’s administration page to the internet.

The optional [Waveshare login](docs/reference/lan-adapters.md#tcp-login-and-its-limits)
does not encrypt Modbus traffic or reliably prevent unauthorized access.
Use a strong, unique password. Applying adapter settings interrupts
communication, so choose a time when no one needs to charge.

## App and standalone service

The Home Assistant OS app sets up its own access token through Supervisor.
Keep protection mode enabled. If AppArmor blocks an operation, collect the
relevant Supervisor log lines and remove private data before sharing them.

For a [standalone service](docs/service-standalone.md), use a unique random
token of at least 32 characters. Anyone with this token and network access to
the service can control charging. The token protects the service only.
Restrict the adapter separately.

The service uses plain HTTP. Use a trusted private network or an HTTPS
reverse proxy. Never expose the service port to the internet. Protect
configuration files and backups, which may contain the token and adapter
password. Standalone Docker installations need their own AppArmor setup.
