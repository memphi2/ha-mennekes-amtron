"""Connection and wallbox settings for the config and options flows."""

from __future__ import annotations

from typing import Any

import probatio
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from ._flow_selectors import IntegerSelector
from ._flow_serial import PortOption
from .const import (
    CONF_BAUDRATE,
    CONF_CONFIGURE_GATEWAY,
    CONF_CONNECTION_TYPE,
    CONF_CONTROL_MODE,
    CONF_CURRENT_LIMIT,
    CONF_DEVICE_ID,
    CONF_FRAME,
    CONF_HOST,
    CONF_MEASUREMENT_INTERVAL_SECONDS,
    CONF_MINIMAL_DIAGNOSTICS,
    CONF_PAUSE_BEFORE_PHASE_SWITCH,
    CONF_PHASE_SWITCH_GRACE_SECONDS,
    CONF_PORT,
    CONF_RELEASE_OFF_ON_UNPLUG,
    CONF_SCAN_INTERVAL_SECONDS,
    CONF_SEARCH,
    CONF_STATE_CHANGE_INTERVAL_SECONDS,
    CONF_TCP_AUTH_PASSWORD,
    CONF_TCP_AUTHENTICATION,
    CONF_TCP_PORT,
    CONNECTION_RTU_OVER_TCP,
    CONTROL_MODES,
    DEFAULT_CONTROL_MODE,
    DEFAULT_FRAME,
    DEFAULT_SCAN_INTERVAL_SECONDS,
    DEFAULT_SEARCH,
    DEFAULT_TCP_PORT,
    DEVICE_ID_MAX,
    DEVICE_ID_MIN,
    MAX_SCAN_INTERVAL_SECONDS,
    MIN_SCAN_INTERVAL_SECONDS,
    NETWORK_CONNECTION_TYPES,
    SEARCH_MODES,
)
from .device.const import (
    CHARGING_SETPOINT_MAXIMUM,
    DEFAULT_BAUDRATE,
    DEFAULT_DEVICE_ID,
    DEFAULT_MEASUREMENT_INTERVAL_SECONDS,
    DEFAULT_PHASE_SWITCH_GRACE_SECONDS,
    DEFAULT_STATE_CHANGE_INTERVAL_SECONDS,
    MAX_PHASE_SWITCH_GRACE_SECONDS,
    MAX_STATE_CHANGE_INTERVAL_SECONDS,
    SUPPORTED_BAUDRATES,
    SUPPORTED_FRAMES,
)


def _device_id_selector() -> IntegerSelector:
    """Enter the wallbox bus address as a number for both serial and LAN."""
    return IntegerSelector(NumberSelectorConfig(
        min=DEVICE_ID_MIN, max=DEVICE_ID_MAX, step=1, mode=NumberSelectorMode.BOX,
    ))


def user_schema(ports: list[PortOption]) -> probatio.Schema:
    """Return the schema of the first config-flow step."""

    return probatio.Schema(
        {
            probatio.Required(CONF_PORT): _port_selector(ports),
            probatio.Required(CONF_DEVICE_ID, default=DEFAULT_DEVICE_ID): _device_id_selector(),
            probatio.Required(CONF_BAUDRATE, default=DEFAULT_BAUDRATE): probatio.In(
                SUPPORTED_BAUDRATES
            ),
            probatio.Required(CONF_FRAME, default=DEFAULT_FRAME): SelectSelector(
                SelectSelectorConfig(
                    options=list(SUPPORTED_FRAMES),
                    translation_key="frame",
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
            probatio.Required(CONF_SEARCH, default=DEFAULT_SEARCH): SelectSelector(
                SelectSelectorConfig(
                    options=list(SEARCH_MODES),
                    translation_key="search",
                    mode=SelectSelectorMode.LIST,
                )
            ),
        }
    )


def network_schema() -> probatio.Schema:
    """Ask for the gateway endpoint and its explicit Modbus framing."""

    return probatio.Schema(
        {
            probatio.Required(
                CONF_CONNECTION_TYPE, default=CONNECTION_RTU_OVER_TCP
            ): SelectSelector(
                SelectSelectorConfig(
                    options=list(NETWORK_CONNECTION_TYPES),
                    translation_key="connection_type",
                    mode=SelectSelectorMode.LIST,
                )
            ),
            probatio.Required(CONF_HOST): cv.string,
            probatio.Required(
                CONF_TCP_PORT, default=DEFAULT_TCP_PORT
            ): IntegerSelector(
                NumberSelectorConfig(
                    min=1, max=65535, step=1, mode=NumberSelectorMode.BOX
                )
            ),
            probatio.Required(CONF_DEVICE_ID, default=DEFAULT_DEVICE_ID): _device_id_selector(),
            probatio.Optional(CONF_TCP_AUTHENTICATION, default=False): BooleanSelector(),
            probatio.Optional(CONF_CONFIGURE_GATEWAY, default=False): BooleanSelector(),
        }
    )


def network_auth_schema() -> probatio.Schema:
    """Ask for an existing adapter password without publishing it as a default."""
    return probatio.Schema({
        probatio.Required(CONF_TCP_AUTH_PASSWORD): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
    })


def network_adapter_schema(baudrates: tuple[int, ...]) -> probatio.Schema:
    """Configure only supported adapter settings, keeping passwords optional."""
    return probatio.Schema({
        probatio.Required(CONF_BAUDRATE): probatio.In(baudrates),
        probatio.Required(CONF_FRAME): SelectSelector(SelectSelectorConfig(
            options=list(SUPPORTED_FRAMES), translation_key="frame", mode=SelectSelectorMode.DROPDOWN,
        )),
        probatio.Required(CONF_TCP_AUTHENTICATION): BooleanSelector(),
        probatio.Optional(CONF_TCP_AUTH_PASSWORD): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
    })


def _port_selector(ports: list[PortOption]) -> Any:
    if not ports:
        return cv.string
    return SelectSelector(
        SelectSelectorConfig(
            options=[
                SelectOptionDict(value=port.value, label=port.label) for port in ports
            ],
            custom_value=True,
            mode=SelectSelectorMode.DROPDOWN,
        )
    )


def service_schema(*, credentials_only: bool = False) -> probatio.Schema:
    """Connection details for the independent service."""
    from .service_client import CONF_SERVER_TOKEN, CONF_SERVER_URL

    fields = {
        probatio.Required(CONF_SERVER_TOKEN): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD)
        ),
    }
    if not credentials_only:
        fields = {
            probatio.Required(CONF_SERVER_URL): TextSelector(
                TextSelectorConfig(type=TextSelectorType.URL)
            ),
            **fields,
        }
    return probatio.Schema(fields)
def options_schema(
    current: dict[str, Any],
    *,
    max_current: float | None,
) -> probatio.Schema:
    """Basic wallbox settings; optional features have their own sections.

    ``max_current`` is the wallbox maximum, None while it is unknown, e.g.
    with the wallbox not reached. Then the cap goes up to the register's
    maximum, and without one saved it stays empty: no cap of its own, so the
    wallbox's maximum applies once it is known.
    """
    selector = NumberSelector(
        NumberSelectorConfig(
            min=6,
            max=CHARGING_SETPOINT_MAXIMUM if max_current is None else max(max_current, 6),
            step=0.1,
            unit_of_measurement="A",
            mode=NumberSelectorMode.BOX,
        )
    )
    cap: probatio.Marker = (
        probatio.Optional(CONF_CURRENT_LIMIT)
        if max_current is None and CONF_CURRENT_LIMIT not in current
        else probatio.Required(
            CONF_CURRENT_LIMIT,
            default=current.get(CONF_CURRENT_LIMIT, max_current),
        )
    )
    fields: dict[Any, Any] = {
        probatio.Required(
            CONF_SCAN_INTERVAL_SECONDS,
            default=current.get(
                CONF_SCAN_INTERVAL_SECONDS,
                DEFAULT_SCAN_INTERVAL_SECONDS,
            ),
        ): _seconds_selector(MIN_SCAN_INTERVAL_SECONDS, MAX_SCAN_INTERVAL_SECONDS),
        cap: selector,
    }
    fields[
        probatio.Required(
            CONF_CONTROL_MODE,
            default=current.get(
                CONF_CONTROL_MODE,
                DEFAULT_CONTROL_MODE,
            ),
        )
    ] = SelectSelector(
        SelectSelectorConfig(
            options=list(CONTROL_MODES),
            translation_key="control_mode",
            mode=SelectSelectorMode.LIST,
        )
    )
    fields.update(_local_wallbox_fields(current))
    return probatio.Schema(fields)


def _local_wallbox_fields(current: dict[str, Any]) -> dict[Any, Any]:
    return {
        probatio.Optional(
            CONF_MINIMAL_DIAGNOSTICS, default=current.get(CONF_MINIMAL_DIAGNOSTICS) is True,
        ): BooleanSelector(),
        probatio.Optional(
            CONF_RELEASE_OFF_ON_UNPLUG, default=current.get(CONF_RELEASE_OFF_ON_UNPLUG) is True
        ): BooleanSelector(),
    }


def service_wallbox_schema(current: dict[str, Any], *, phase: dict[str, Any] | None) -> probatio.Schema:
    """With the app: the unplug rule HA applies, and the app's phase settings."""
    fields = _local_wallbox_fields(current)
    if phase is not None:
        fields.update(_phase_fields(phase))
    return probatio.Schema(fields)


def _phase_fields(current: dict[str, Any]) -> dict[Any, Any]:
    return {
        probatio.Required(
            CONF_PAUSE_BEFORE_PHASE_SWITCH, default=current.get(CONF_PAUSE_BEFORE_PHASE_SWITCH, True),
        ): BooleanSelector(),
        probatio.Required(
            CONF_PHASE_SWITCH_GRACE_SECONDS,
            default=current.get(CONF_PHASE_SWITCH_GRACE_SECONDS, DEFAULT_PHASE_SWITCH_GRACE_SECONDS),
        ): _seconds_selector(0, MAX_PHASE_SWITCH_GRACE_SECONDS),
    }


def advanced_schema(current: dict[str, Any], *, phase_switch: bool) -> probatio.Schema:
    fields: dict[Any, Any] = {
        probatio.Required(
            CONF_MEASUREMENT_INTERVAL_SECONDS,
            default=current.get(
                CONF_MEASUREMENT_INTERVAL_SECONDS,
                DEFAULT_MEASUREMENT_INTERVAL_SECONDS,
            ),
        ): _seconds_selector(MIN_SCAN_INTERVAL_SECONDS, MAX_SCAN_INTERVAL_SECONDS),
        probatio.Required(
            CONF_STATE_CHANGE_INTERVAL_SECONDS,
            default=current.get(
                CONF_STATE_CHANGE_INTERVAL_SECONDS,
                DEFAULT_STATE_CHANGE_INTERVAL_SECONDS,
            ),
        ): _seconds_selector(0, MAX_STATE_CHANGE_INTERVAL_SECONDS),
    }
    if phase_switch:
        fields.update(_phase_fields(current))
    return probatio.Schema(fields)


def _seconds_selector(minimum: int, maximum: int) -> IntegerSelector:
    return IntegerSelector(
        NumberSelectorConfig(
            min=minimum,
            max=maximum,
            step=1,
            unit_of_measurement="s",
            mode=NumberSelectorMode.BOX,
        )
    )
