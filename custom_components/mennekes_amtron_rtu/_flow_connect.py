"""The config flow's real connection test.

The flow opens the bus and reads the layout version and serial number before
an entry is created, so a wrong port, baud rate or device id fails during
setup instead of producing an entry with no entities.
"""

from __future__ import annotations

from .const import CONF_TCP_AUTH_PASSWORD
from .data import DeviceIdentity
from .device.client import MennekesModbusClient
from .device.client_errors import AmtronBusError, AmtronConnectionError
from .device.connection import ConnectionConfig
from .device.identity import async_read_identity
from .device.waveshare_auth import WaveshareAuthenticationRejectedError


async def async_test_connection(config: ConnectionConfig) -> DeviceIdentity:
    """Connect once, read the device identity and close the port again."""

    client = MennekesModbusClient(config)
    try:
        await client.async_connect()
        return await async_read_identity(client)
    finally:
        await client.async_close()


def network_auth_errors(error: ValueError | AmtronBusError) -> dict[str, str]:
    """Present the same gateway login failure during setup and reauthentication."""
    if isinstance(error, ValueError):
        return {CONF_TCP_AUTH_PASSWORD: "invalid_tcp_auth_password"}
    if isinstance(error, WaveshareAuthenticationRejectedError):
        return {"base": "gateway_authentication_failed"}
    if isinstance(error, AmtronConnectionError):
        return {"base": "cannot_connect_network"}
    return {"base": "invalid_network_response"}
