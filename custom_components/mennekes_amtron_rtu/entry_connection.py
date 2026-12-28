"""The Modbus connection a direct config entry describes."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from .const import (
    CONF_BAUDRATE,
    CONF_BYTESIZE,
    CONF_CONNECTION_TYPE,
    CONF_DEVICE_ID,
    CONF_FRAME,
    CONF_HOST,
    CONF_PARITY,
    CONF_PORT,
    CONF_STOPBITS,
    CONF_TCP_AUTH_PASSWORD,
    CONF_TCP_AUTHENTICATION,
    CONF_TCP_PORT,
    CONNECTION_RTU_OVER_TCP,
    CONNECTION_SERIAL,
    DEFAULT_TCP_PORT,
)
from .device.connection import ConnectionConfig, NetworkConfig, SerialConfig
from .device.const import (
    DEFAULT_BAUDRATE,
    DEFAULT_BYTESIZE,
    DEFAULT_DEVICE_ID,
    DEFAULT_PARITY,
    DEFAULT_STOPBITS,
    frame_parts,
)

if TYPE_CHECKING:
    from .entry_types import MennekesAmtronConfigEntry


def connection_config(entry: MennekesAmtronConfigEntry) -> ConnectionConfig:
    """Load direct transport settings, using serial as the default."""

    data = entry.data
    if data.get(CONF_CONNECTION_TYPE, CONNECTION_SERIAL) != CONNECTION_SERIAL:
        return network_from_values(data)
    return serial_from_values(data, port=str(data[CONF_PORT]))


def serial_from_values(user_input: Mapping[str, Any], *, port: str | None = None) -> SerialConfig:
    """Return the bus configuration a form or an entry describes.

    The form asks for one frame, because the device documents exactly three.
    A stored entry keeps the data bits, parity and stop bits separately.
    """

    if CONF_FRAME in user_input:
        bytesize, parity, stopbits = frame_parts(str(user_input[CONF_FRAME]))
    else:
        bytesize = int(user_input.get(CONF_BYTESIZE, DEFAULT_BYTESIZE))
        parity = str(user_input.get(CONF_PARITY, DEFAULT_PARITY))
        stopbits = int(user_input.get(CONF_STOPBITS, DEFAULT_STOPBITS))
    return SerialConfig(
        port=port if port is not None else str(user_input.get(CONF_PORT, "")).strip(),
        baudrate=int(user_input.get(CONF_BAUDRATE, DEFAULT_BAUDRATE)),
        bytesize=bytesize,
        parity=parity,
        stopbits=stopbits,
        device_id=int(user_input.get(CONF_DEVICE_ID, DEFAULT_DEVICE_ID)),
    )


def serial_data(config: SerialConfig) -> dict[str, Any]:
    """Return the entry data for a serial configuration."""

    return {
        CONF_CONNECTION_TYPE: CONNECTION_SERIAL,
        CONF_PORT: config.port,
        CONF_DEVICE_ID: config.device_id,
        CONF_BAUDRATE: config.baudrate,
        CONF_BYTESIZE: config.bytesize,
        CONF_PARITY: config.parity,
        CONF_STOPBITS: config.stopbits,
    }


def network_from_values(user_input: Mapping[str, Any]) -> NetworkConfig:
    """Use the same endpoint validation as the independent service."""

    return NetworkConfig(
        host=user_input.get(CONF_HOST, ""),
        tcp_port=user_input.get(CONF_TCP_PORT, DEFAULT_TCP_PORT),
        connection_type=user_input.get(CONF_CONNECTION_TYPE, CONNECTION_RTU_OVER_TCP),
        device_id=user_input.get(CONF_DEVICE_ID, DEFAULT_DEVICE_ID),
        tcp_authentication=user_input.get(CONF_TCP_AUTHENTICATION, False),
        tcp_auth_password=user_input.get(CONF_TCP_AUTH_PASSWORD, ""),
    )


def network_data(config: NetworkConfig) -> dict[str, Any]:
    """Persist only settings belonging to the selected network transport."""

    return {
        CONF_CONNECTION_TYPE: config.connection_type,
        CONF_HOST: config.host,
        CONF_TCP_PORT: config.tcp_port,
        CONF_DEVICE_ID: config.device_id,
        **({
            CONF_TCP_AUTHENTICATION: True,
            CONF_TCP_AUTH_PASSWORD: config.tcp_auth_password,
        } if config.tcp_authentication else {}),
    }
