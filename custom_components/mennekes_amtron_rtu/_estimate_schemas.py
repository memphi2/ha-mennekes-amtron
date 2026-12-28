"""Charging loss, electricity price and network tariff forms."""

from __future__ import annotations

from typing import Any

import probatio
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
)

from ._flow_selectors import IntegerSelector, entity_selector
from .charge_loss_const import (
    CONF_LOSS_AUTO_MATCH,
    CONF_VEHICLE_LAST_CHARGE_ENERGY,
)
from .charging_cost_const import (
    CONF_ACTIVE_QUARTERS,
    CONF_CHARGING_COST_SOURCE,
    CONF_CHARGING_NETWORK_MODULE,
    CONF_CHARGING_NETWORK_TARIFF,
    CONF_CHARGING_PRICE,
    CONF_CHARGING_PRICE_ENTITY,
    CONF_HIGH_NETWORK,
    CONF_HIGH_PERIODS,
    CONF_LOW_NETWORK,
    CONF_LOW_PERIODS,
    CONF_PRICE_INCLUDES_NETWORK,
    CONF_REGULAR_NETWORK,
    CONF_TARIFF_YEAR,
    COST_SOURCE_DISABLED,
    COST_SOURCE_FIXED,
    COST_SOURCE_SENSOR,
    MAX_PRICE_PER_KWH,
    NETWORK_MODULE_3,
    NETWORK_MODULE_NONE,
    NETWORK_MODULES,
)


def loss_sensor_schema(current: dict[str, Any]) -> probatio.Schema:
    return probatio.Schema(
        {
            probatio.Required(
                CONF_VEHICLE_LAST_CHARGE_ENERGY,
                description={
                    "suggested_value": current.get(CONF_VEHICLE_LAST_CHARGE_ENERGY),
                },
            ): entity_selector(("sensor",)),
            probatio.Required(
                CONF_LOSS_AUTO_MATCH, default=current.get(CONF_LOSS_AUTO_MATCH, False)
            ): BooleanSelector(),
        }
    )


def cost_kind_schema(current: dict[str, Any]) -> probatio.Schema:
    """Select the price source before showing its own inputs."""
    return probatio.Schema({
        probatio.Required(
            CONF_CHARGING_COST_SOURCE,
            default=current.get(CONF_CHARGING_COST_SOURCE, COST_SOURCE_DISABLED),
        ): SelectSelector(SelectSelectorConfig(
            options=[COST_SOURCE_FIXED, COST_SOURCE_SENSOR, COST_SOURCE_DISABLED],
            translation_key="charging_cost_source",
            mode=SelectSelectorMode.DROPDOWN,
        )),
    })


def cost_source_schema(
    current: dict[str, Any],
    *,
    source: str,
    currency: str,
) -> probatio.Schema:
    fields: dict[Any, Any] = {}
    if source == COST_SOURCE_FIXED:
        fields[
            probatio.Required(
                CONF_CHARGING_PRICE,
                description={
                    "suggested_value": current.get(CONF_CHARGING_PRICE, 0.40),
                },
            )
        ] = _price_selector(currency, allow_negative=True)
    else:
        fields[
            probatio.Required(
                CONF_CHARGING_PRICE_ENTITY,
                description={
                    "suggested_value": current.get(CONF_CHARGING_PRICE_ENTITY),
                },
            )
        ] = entity_selector(("sensor",))
    return probatio.Schema(fields)


def cost_module_schema(current: dict[str, Any]) -> probatio.Schema:
    """Keep the optional German adjustment separate from the energy price."""
    tariff = current.get(CONF_CHARGING_NETWORK_TARIFF)
    module = tariff.get("module", NETWORK_MODULE_NONE) if isinstance(tariff, dict) else NETWORK_MODULE_NONE
    return probatio.Schema({
        probatio.Required(CONF_CHARGING_NETWORK_MODULE, default=module): SelectSelector(
            SelectSelectorConfig(
                options=list(NETWORK_MODULES),
                translation_key="charging_network_module",
                mode=SelectSelectorMode.DROPDOWN,
            ),
        ),
    })


def cost_network_schema(current: dict[str, Any], *, module: str, currency: str) -> probatio.Schema:
    """Published network prices, shared by Module 2 and the full Module 3 form."""
    fields: dict[Any, Any] = {
        probatio.Required(
            CONF_REGULAR_NETWORK,
            description={
                "suggested_value": current.get(CONF_REGULAR_NETWORK),
            },
        ): _price_selector(currency),
        probatio.Required(
            CONF_PRICE_INCLUDES_NETWORK,
            default=current.get(CONF_PRICE_INCLUDES_NETWORK, True),
        ): BooleanSelector(),
    }
    if module != NETWORK_MODULE_3:
        return probatio.Schema(fields)
    for key in (CONF_HIGH_NETWORK, CONF_LOW_NETWORK):
        fields[
            probatio.Required(
                key, description={"suggested_value": current.get(key)}
            )
        ] = _price_selector(currency)
    fields[
        probatio.Required(
            CONF_TARIFF_YEAR,
            description={
                "suggested_value": current.get(CONF_TARIFF_YEAR),
            },
        )
    ] = IntegerSelector(
        NumberSelectorConfig(
            min=2024, max=9998, step=1, mode=NumberSelectorMode.BOX
        )
    )
    for key in (CONF_HIGH_PERIODS, CONF_LOW_PERIODS):
        fields[
            probatio.Required(key, description={"suggested_value": current.get(key)})
        ] = TextSelector(TextSelectorConfig(multiline=True))
    fields[
        probatio.Required(
            CONF_ACTIVE_QUARTERS,
            description={
                "suggested_value": current.get(CONF_ACTIVE_QUARTERS),
            },
        )
    ] = SelectSelector(
        SelectSelectorConfig(
            options=["1", "2", "3", "4"],
            translation_key="charging_tariff_quarter",
            multiple=True,
            mode=SelectSelectorMode.LIST,
        )
    )
    return probatio.Schema(fields)


def _price_selector(currency: str, *, allow_negative: bool = False) -> NumberSelector:
    return NumberSelector(
        NumberSelectorConfig(
            min=-MAX_PRICE_PER_KWH if allow_negative else 0,
            max=MAX_PRICE_PER_KWH,
            step="any",
            unit_of_measurement=f"{currency}/kWh",
            mode=NumberSelectorMode.BOX,
        )
    )
