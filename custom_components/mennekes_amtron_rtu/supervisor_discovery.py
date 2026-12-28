"""Read app connection details from the authenticated local Supervisor API."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.service_info.hassio import HassioServiceInfo

from .const import DEFAULT_NAME
from .device.const import DOMAIN
from .device.service_config import validate_token
from .device.service_discovery import APP_HOSTNAME
from .service_client import CONF_SERVER_TOKEN, CONF_SERVER_URL


async def async_app_discoveries(hass: HomeAssistant) -> list[HassioServiceInfo]:
    """Find this app without requiring Supervisor on standalone HA installs."""
    if "hassio" not in hass.config.components:
        return []
    # These optional dependencies exist only when HA has loaded hassio.
    from aiohasupervisor import SupervisorError
    from homeassistant.components.hassio.handler import get_supervisor_client

    try:
        discoveries = await get_supervisor_client(hass).discovery.list()
    except SupervisorError:
        return []
    return [
        HassioServiceInfo(
            config=item.config, name=DEFAULT_NAME, slug=item.addon, uuid=item.uuid.hex
        )
        for item in discoveries
        if item.service == DOMAIN
        and APP_HOSTNAME.fullmatch(item.addon.replace("_", "-"))
    ]


def discovered_connection(info: HassioServiceInfo) -> dict[str, Any]:
    """Validate every announcement, including one refreshed during a retry."""
    hostname = info.slug.replace("_", "-")
    if (
        not APP_HOSTNAME.fullmatch(hostname)
        or info.config.get("host") != hostname
        or type(info.config.get("port")) is not int
        or info.config["port"] != 8765
    ):
        raise ValueError("invalid app discovery")
    return {
        CONF_SERVER_URL: f"http://{hostname}:8765",
        CONF_SERVER_TOKEN: validate_token(info.config.get("token")),
    }
