"""Vehicle profiles, detection, charge targets and departure planning forms."""

from __future__ import annotations

from typing import Any

import probatio
from homeassistant.helpers.selector import (
    BooleanSelector,
    DeviceSelector,
    DeviceSelectorConfig,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)

from ._flow_selectors import entity_selector
from .departure_const import (
    CONF_DEPARTURE_CALENDAR_ENTITY,
    CONF_DEPARTURE_CALENDAR_TITLE,
    CONF_DEPARTURE_CAPACITY_ENTITY,
    CONF_DEPARTURE_CAPACITY_KWH,
    CONF_DEPARTURE_ENTITY,
    CONF_DEPARTURE_MINIMUM_SOC,
    CONF_DEPARTURE_RESERVE_MINUTES,
    CONF_DEPARTURE_TIMER1_DAYS,
    CONF_DEPARTURE_TIMER2_DAYS,
    CONF_DEPARTURE_VEHICLE_TIME_ZONE,
    DEPARTURE_WEEKDAYS,
)
from .device.departure_step import MAX_RESERVE_MINUTES
from .vehicle_soc_const import (
    CONF_VEHICLE_CHARGE_LIMIT_ENTITY,
    CONF_VEHICLE_SOC_ENTITY,
    VEHICLE_CHARGE_LIMIT_DOMAINS,
    VEHICLE_SOC_DOMAINS,
)


def vehicle_soc_schema(current: dict[str, Any]) -> probatio.Schema:
    return probatio.Schema(
        {
            probatio.Required(
                CONF_VEHICLE_SOC_ENTITY,
                description={
                    "suggested_value": current.get(CONF_VEHICLE_SOC_ENTITY),
                },
            ): entity_selector(VEHICLE_SOC_DOMAINS),
            probatio.Required(
                "use_vehicle_limit",
                default=current.get(
                    "use_vehicle_limit",
                    bool(current.get(CONF_VEHICLE_CHARGE_LIMIT_ENTITY)),
                ),
            ): BooleanSelector(),
        }
    )


def vehicle_limit_schema(current: dict[str, Any]) -> probatio.Schema:
    return probatio.Schema(
        {
            probatio.Required(
                CONF_VEHICLE_CHARGE_LIMIT_ENTITY,
                description={
                    "suggested_value": current.get(CONF_VEHICLE_CHARGE_LIMIT_ENTITY),
                },
            ): entity_selector(VEHICLE_CHARGE_LIMIT_DOMAINS),
        }
    )


def departure_configure_schema(
    current: dict[str, Any], *, vehicle_timer: bool, profile_capacity: bool = False,
    profile_timer: bool = True,
) -> probatio.Schema:
    profile = current.get("vehicle_provider") not in (None, "none")
    capacity_sources = ["fixed", "entity", "profile"] if profile_capacity else ["fixed", "entity"]
    default_source = "profile" if profile_capacity and current.get("departure_use_vehicle_capacity") is True else "entity" if current.get(CONF_DEPARTURE_CAPACITY_ENTITY) else "fixed"
    selected_source = current.get("capacity_source", default_source)
    if selected_source not in capacity_sources:
        selected_source = default_source
    fields = {
            probatio.Required(
                "capacity_source",
                default=selected_source,
            ): SelectSelector(
                SelectSelectorConfig(
                    options=capacity_sources,
                    translation_key="capacity_source",
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
            probatio.Required(
                "use_calendar",
                default=current.get(
                    "use_calendar", bool(current.get(CONF_DEPARTURE_CALENDAR_ENTITY))
                ),
            ): BooleanSelector(),
            probatio.Required(
                "use_departure_entity",
                default=current.get(
                    "use_departure_entity",
                    bool(current.get(CONF_DEPARTURE_ENTITY)),
                ),
            ): BooleanSelector(),
            probatio.Required(
                CONF_DEPARTURE_MINIMUM_SOC,
                default=current.get(CONF_DEPARTURE_MINIMUM_SOC, 0),
            ): NumberSelector(
                NumberSelectorConfig(
                    min=0, max=100, step=1, unit_of_measurement="%",
                    mode=NumberSelectorMode.BOX,
                )
            ),
            probatio.Required(
                CONF_DEPARTURE_RESERVE_MINUTES,
                default=current.get(CONF_DEPARTURE_RESERVE_MINUTES, 0),
            ): NumberSelector(
                NumberSelectorConfig(
                    min=0, max=MAX_RESERVE_MINUTES, step=5, unit_of_measurement="min",
                    mode=NumberSelectorMode.BOX,
                )
            ),
    }
    # A car offers its timers only when it sends them; one in use stays visible.
    if (profile and profile_timer) or "vehicle_profile_id" not in current or vehicle_timer:
        fields[
            probatio.Required(
                "use_vehicle_timer",
                default=current.get("use_vehicle_timer", vehicle_timer),
            )
        ] = BooleanSelector()
    return probatio.Schema(fields)


def departure_capacity_schema(
    current: dict[str, Any], *, entity: bool
) -> probatio.Schema:
    key = CONF_DEPARTURE_CAPACITY_ENTITY if entity else CONF_DEPARTURE_CAPACITY_KWH
    return probatio.Schema(
        {
            probatio.Required(
                key, description={"suggested_value": current.get(key)}
            ): entity_selector(("sensor",))
            if entity
            else NumberSelector(
                NumberSelectorConfig(
                    min=1,
                    max=250,
                    step=0.1,
                    unit_of_measurement="kWh",
                    mode=NumberSelectorMode.BOX,
                )
            ),
        }
    )


def departure_calendar_schema(current: dict[str, Any]) -> probatio.Schema:
    return probatio.Schema(
        {
            probatio.Required(
                CONF_DEPARTURE_CALENDAR_ENTITY,
                description={
                    "suggested_value": current.get(CONF_DEPARTURE_CALENDAR_ENTITY),
                },
            ): entity_selector(("calendar",)),
            probatio.Required(
                CONF_DEPARTURE_CALENDAR_TITLE,
                description={
                    "suggested_value": current.get(CONF_DEPARTURE_CALENDAR_TITLE),
                },
            ): TextSelector(),
        }
    )


def departure_entity_schema(current: dict[str, Any]) -> probatio.Schema:
    return probatio.Schema(
        {
            probatio.Required(
                CONF_DEPARTURE_ENTITY,
                description={
                    "suggested_value": current.get(CONF_DEPARTURE_ENTITY),
                },
            ): entity_selector(("sensor", "input_datetime")),
        }
    )


def vehicle_provider_schema(
    key: str, provider: str, providers: list[str]
) -> probatio.Schema:
    return probatio.Schema(
        {
            probatio.Required(
                key,
                description={
                    "suggested_value": provider if provider in providers else None
                },
            ): SelectSelector(
                SelectSelectorConfig(
                    options=providers,
                    translation_key="vehicle_provider",
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
        }
    )


def vehicle_profile_details_schema(
    current: dict[str, Any], *, providers: list[str] | None = None,
) -> probatio.Schema:
    """Name a profile and choose its optional manufacturer integration."""
    providers = ["none", "bavariandata"] if providers is None else providers
    return probatio.Schema({
        probatio.Required("vehicle_profile_name", description={
            "suggested_value": current.get("vehicle_profile_name"),
        }): TextSelector(),
        probatio.Required("vehicle_provider", default=(
            current.get("vehicle_provider") if current.get("vehicle_provider") in providers else "none"
        )):
            SelectSelector(SelectSelectorConfig(
                options=providers, translation_key="vehicle_provider",
                mode=SelectSelectorMode.DROPDOWN,
            )),
    })


def vehicle_profile_choice_schema(
    choices: list[SelectOptionDict], current: str | None, *, confirm: bool = False,
) -> probatio.Schema:
    fields: dict[Any, Any] = {
        probatio.Required("vehicle_profile_id", description={"suggested_value": current}):
            SelectSelector(SelectSelectorConfig(options=choices, mode=SelectSelectorMode.DROPDOWN)),
    }
    if confirm:
        fields[probatio.Required("confirm", default=False)] = BooleanSelector()
    return probatio.Schema(fields)


def vehicle_detection_source_schema(current: str, *, profile: bool) -> probatio.Schema:
    choices = ["disabled", "entities"]
    if profile:
        choices.insert(1, "profile")
    return probatio.Schema({
        probatio.Required("vehicle_detection_source", default=current if current in choices else "disabled"):
            SelectSelector(SelectSelectorConfig(
                options=choices, translation_key="vehicle_detection_source", mode=SelectSelectorMode.DROPDOWN,
            )),
    })


def vehicle_detection_entities_schema(current: dict[str, Any]) -> probatio.Schema:
    return probatio.Schema({
        probatio.Required("vehicle_connected_entity", description={
            "suggested_value": current.get("vehicle_connected_entity"),
        }): EntitySelector(EntitySelectorConfig(domain=["binary_sensor", "sensor"])),
        probatio.Required("vehicle_home_entity", description={
            "suggested_value": current.get("vehicle_home_entity"),
        }): EntitySelector(EntitySelectorConfig(domain=["device_tracker", "person", "binary_sensor"])),
    })


def vehicle_detection_connected_states_schema(
    choices: list[str], current: list[str],
) -> probatio.Schema:
    return probatio.Schema({
        probatio.Required("vehicle_connected_states", description={
            "suggested_value": current,
        }): SelectSelector(SelectSelectorConfig(
            options=choices, multiple=True, custom_value=True,
            mode=SelectSelectorMode.DROPDOWN,
        )),
    })


def vehicle_source_schema(current: dict[str, Any], *, profile: bool = True) -> probatio.Schema:
    return probatio.Schema({
        probatio.Required("vehicle_soc_source", default=(
            "profile" if profile and current.get("vehicle_soc_use_profile") is True else "entity"
        )): SelectSelector(SelectSelectorConfig(
            options=["profile", "entity"] if profile else ["entity"], translation_key="vehicle_soc_source",
            mode=SelectSelectorMode.DROPDOWN,
        )),
    })


def vehicle_profile_soc_schema(current: dict[str, Any]) -> probatio.Schema:
    return probatio.Schema({
        probatio.Required("use_vehicle_limit", default=bool(
            current.get("vehicle_limit_use_profile") or current.get(CONF_VEHICLE_CHARGE_LIMIT_ENTITY)
        )): BooleanSelector(),
    })


def vehicle_device_schema(
    current: dict[str, Any],
    *,
    key: str,
    integration: str,
    timer_options: bool = False,
    include_device: bool = True,
) -> probatio.Schema:
    fields: dict[Any, Any] = {
        probatio.Required(
            key, description={"suggested_value": current.get(key)}
        ): DeviceSelector(DeviceSelectorConfig(integration=integration)),
    } if include_device else {}
    if timer_options:
        fields[
            probatio.Optional(
                CONF_DEPARTURE_VEHICLE_TIME_ZONE,
                description={
                    "suggested_value": current.get(CONF_DEPARTURE_VEHICLE_TIME_ZONE),
                },
            )
        ] = TextSelector()
        for option in (CONF_DEPARTURE_TIMER1_DAYS, CONF_DEPARTURE_TIMER2_DAYS):
            fields[
                probatio.Optional(
                    option, description={"suggested_value": current.get(option)}
                )
            ] = SelectSelector(
                SelectSelectorConfig(
                    options=list(DEPARTURE_WEEKDAYS),
                    multiple=True,
                    translation_key="departure_weekdays",
                    mode=SelectSelectorMode.DROPDOWN,
                ),
            )
    return probatio.Schema(fields)
