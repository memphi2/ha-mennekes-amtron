"""Independent cost and loss configuration sections."""

from __future__ import annotations

import math
from typing import Any

from homeassistant.config_entries import ConfigFlowResult

from ._estimate_schemas import (
    cost_kind_schema,
    cost_module_schema,
    cost_network_schema,
    cost_source_schema,
    loss_sensor_schema,
)
from ._flow_selectors import valid_source
from ._options_base import SectionOptionsFlow
from ._options_draft import OptionsDraft
from ._vehicle_schemas import vehicle_device_schema
from .charge_loss_const import (
    CONF_CHARGE_LOSS_SOURCE,
    CONF_LOSS_AUTO_MATCH,
    CONF_VEHICLE_LAST_CHARGE_ENERGY,
    LOSS_SOURCE_DISABLED,
    LOSS_SOURCE_SENSOR,
    LOSS_SOURCE_VEHICLE_HISTORY,
)
from .charging_cost_const import (
    CONF_CHARGING_COST_SOURCE,
    CONF_CHARGING_NETWORK_MODULE,
    CONF_CHARGING_NETWORK_TARIFF,
    CONF_CHARGING_PRICE,
    CONF_CHARGING_PRICE_ENTITY,
    COST_SOURCE_DISABLED,
    COST_SOURCE_FIXED,
    COST_SOURCE_SENSOR,
    MAX_PRICE_PER_KWH,
    NETWORK_MODULE_2,
    NETWORK_MODULE_3,
    NETWORK_MODULE_NONE,
    NETWORK_MODULES,
)
from .network_tariff_config import (
    german_network_tariffs,
    parse_tariff_inputs,
    tariff_form_values,
)
from .vehicle_profiles import (
    CONF_VEHICLE_PROFILES,
    CONF_VEHICLE_PROVIDER,
)
from .vehicle_sources import (
    loss_source,
    provider_definitions,
    provider_device_is_valid,
)
from .vehicle_sources.bavariandata.history import HISTORY_SERVICE
from .vehicle_sources.const import (
    CONF_LOSS_VEHICLE_DEVICE,
    CONF_LOSS_VEHICLE_PROVIDER,
    PROVIDER_BAVARIANDATA,
)

COST_KEYS = {
    CONF_CHARGING_COST_SOURCE,
    CONF_CHARGING_PRICE,
    CONF_CHARGING_PRICE_ENTITY,
    CONF_CHARGING_NETWORK_TARIFF,
}
LOSS_KEYS = {
    CONF_CHARGE_LOSS_SOURCE,
    CONF_VEHICLE_LAST_CHARGE_ENERGY,
    CONF_LOSS_AUTO_MATCH,
    CONF_LOSS_VEHICLE_PROVIDER,
    CONF_LOSS_VEHICLE_DEVICE,
}


class EstimateOptionsFlow(SectionOptionsFlow):
    """Each estimate can be configured without editing the other features."""

    async def async_step_costs(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        draft = self._begin("costs", COST_KEYS)
        errors = {}
        if user_input is not None:
            source = user_input.get(CONF_CHARGING_COST_SOURCE)
            if source == COST_SOURCE_DISABLED:
                draft.clear(COST_KEYS)
                return await self._finish_section()
            if source in (COST_SOURCE_FIXED, COST_SOURCE_SENSOR):
                self._details["cost_source"] = source
                return await self._cost_source(source, None)
            errors[CONF_CHARGING_COST_SOURCE] = "cost_source_invalid"
        return self.async_show_form(
            step_id="costs", data_schema=cost_kind_schema(draft.values), errors=errors,
        )

    async def async_step_cost_fixed(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self._cost_source(COST_SOURCE_FIXED, user_input)

    async def async_step_cost_sensor(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self._cost_source(COST_SOURCE_SENSOR, user_input)

    async def _cost_source(
        self, source: str, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        if (draft := self._section("costs")) is None or self._details.get("cost_source") != source:
            return await self.async_step_init()
        allow_network = german_network_tariffs(self.hass.config)
        errors = _cost_errors(source, user_input) if user_input is not None else {}
        if user_input is not None and not errors:
            draft.values[CONF_CHARGING_COST_SOURCE] = source
            key, other = CONF_CHARGING_PRICE, CONF_CHARGING_PRICE_ENTITY
            if source == COST_SOURCE_SENSOR:
                key, other = other, key
            draft.values[key] = user_input[key]
            draft.clear({other})
            if not allow_network:
                return await self._finish_tariff(draft, {"module": NETWORK_MODULE_NONE})
            previous = draft.values.get(CONF_CHARGING_NETWORK_TARIFF)
            self._details["tariff"] = tariff_form_values(
                previous if isinstance(previous, dict) else {}
            )
            self._details["cost_ready"] = True
            return await self.async_step_cost_network()
        current = dict(draft.values) if user_input is None else user_input
        return self.async_show_form(
            step_id=f"cost_{source}",
            data_schema=cost_source_schema(current, source=source, currency=self.hass.config.currency),
            errors=errors,
            last_step=not allow_network,
        )

    async def async_step_cost_network(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if (
            (draft := self._section("costs")) is None
            or not self._details.get("cost_ready")
            or not german_network_tariffs(self.hass.config)
        ):
            return await self.async_step_init()
        errors = {}
        if user_input is not None:
            module = user_input.get(CONF_CHARGING_NETWORK_MODULE)
            if module not in NETWORK_MODULES:
                errors[CONF_CHARGING_NETWORK_MODULE] = "network_tariff_invalid"
            else:
                self._details["module"] = module
                if module == NETWORK_MODULE_NONE:
                    return await self._finish_tariff(draft, {"module": NETWORK_MODULE_NONE})
                if module == NETWORK_MODULE_3:
                    return await self.async_step_cost_module3_prices()
                return await self.async_step_cost_module2()
        return self.async_show_form(
            step_id="cost_network",
            data_schema=cost_module_schema(draft.values),
            errors=errors,
        )

    async def async_step_cost_module2(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self._network_details(NETWORK_MODULE_2, user_input)

    async def async_step_cost_module3_prices(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self._network_details(NETWORK_MODULE_3, user_input)

    async def _network_details(
        self, module: str, user_input: dict[str, Any] | None,
    ) -> ConfigFlowResult:
        draft = self._section("costs")
        if draft is None or self._details.get("module") != module:
            return await self.async_step_init()
        module_three = module == NETWORK_MODULE_3
        errors = {}
        if user_input is not None:
            try:
                tariff = parse_tariff_inputs(user_input, module=module)
            except KeyError, TypeError, ValueError:
                errors["base"] = "network_tariff_invalid"
            else:
                return await self._finish_tariff(draft, tariff)
        return self.async_show_form(
            step_id="cost_module3_prices" if module_three else "cost_module2",
            data_schema=cost_network_schema(
                self._details["tariff"] if user_input is None else user_input,
                module=module, currency=self.hass.config.currency,
            ),
            errors=errors,
            last_step=True,
        )

    async def _finish_tariff(
        self, draft: OptionsDraft, tariff: dict[str, Any]
    ) -> ConfigFlowResult:
        draft.values[CONF_CHARGING_NETWORK_TARIFF] = tariff
        return await self._finish_section()

    async def async_step_losses(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if not self._target_ready():
            return await self.async_step_vehicle()
        draft = self._begin("losses", LOSS_KEYS)
        choices = ["loss_sensor"]
        if draft.values.get(CONF_VEHICLE_PROVIDER) not in (None, "none"):
            if "charge_history" in self._vehicle_capabilities(draft.values):
                choices.append("loss_profile")
        elif CONF_VEHICLE_PROFILES not in self._options or self._suggested_vehicle(draft.values, "charge_history").provider_id != "none":
            choices.append("loss_vehicle")
        if loss_source(draft.values) != LOSS_SOURCE_DISABLED:
            choices.append("loss_disable")
        return self.async_show_menu(
            step_id="losses",
            menu_options=self._area_menu(choices),
            description_placeholders={**self._loss_placeholders(), "loss_entity": self._loss_entity(draft.values)},
        )

    def _loss_entity(self, values: dict[str, Any]) -> str:
        """Where the losses come from, for display."""
        source = loss_source(values)
        if source == LOSS_SOURCE_VEHICLE_HISTORY:
            return f"{PROVIDER_BAVARIANDATA}.{HISTORY_SERVICE}"
        if source == LOSS_SOURCE_SENSOR:
            return values.get(CONF_VEHICLE_LAST_CHARGE_ENERGY) or "—"
        return "—"

    def _loss_placeholders(self) -> dict[str, str]:
        return self._vehicle_placeholders()

    async def async_step_loss_profile(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if (draft := self._section("losses")) is None:
            return await self.async_step_init()
        if "charge_history" not in self._vehicle_capabilities(draft.values):
            return await self.async_step_losses()
        draft.clear(LOSS_KEYS)
        draft.values[CONF_CHARGE_LOSS_SOURCE] = "vehicle_history"
        draft.values[CONF_LOSS_VEHICLE_PROVIDER] = "profile"
        return await self._finish_section()

    async def async_step_loss_disable(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if (draft := self._section("losses")) is None:
            return await self.async_step_init()
        draft.clear(LOSS_KEYS)
        return await self._finish_section()

    async def async_step_loss_sensor(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if (draft := self._section("losses")) is None:
            return await self.async_step_init()
        errors = {}
        if user_input is not None:
            entity = user_input.get(CONF_VEHICLE_LAST_CHARGE_ENERGY)
            if not valid_source(entity, ("sensor",)):
                errors[CONF_VEHICLE_LAST_CHARGE_ENERGY] = "loss_source_invalid"
            if type(user_input.get(CONF_LOSS_AUTO_MATCH, False)) is not bool:
                errors[CONF_LOSS_AUTO_MATCH] = "loss_source_invalid"
            if not errors:
                draft.clear(LOSS_KEYS)
                draft.values.update(
                    {
                        CONF_CHARGE_LOSS_SOURCE: "sensor",
                        CONF_VEHICLE_LAST_CHARGE_ENERGY: entity,
                        CONF_LOSS_AUTO_MATCH: user_input.get(
                            CONF_LOSS_AUTO_MATCH, False
                        ),
                    }
                )
                return await self._finish_section()
        return self.async_show_form(
            step_id="loss_sensor",
            data_schema=loss_sensor_schema(
                draft.values if user_input is None else user_input,
            ),
            errors=errors,
            description_placeholders=self._loss_placeholders(),
            last_step=True,
        )

    async def async_step_loss_vehicle(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if (draft := self._section("losses")) is None:
            return await self.async_step_init()
        result = await self._async_vehicle_provider_step(
            values=draft.values, capability="charge_history",
            key=CONF_LOSS_VEHICLE_PROVIDER, step_id="loss_vehicle",
            user_input=user_input, next_step=self.async_step_loss_vehicle_details,
        )
        # Both paths show a form: the provider choice or the initial device
        # choice. Saving requires a later submission to the device step.
        result["description_placeholders"] = self._loss_placeholders()
        return result

    async def async_step_loss_vehicle_details(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if (
            draft := self._section("losses")
        ) is None or "provider" not in self._details:
            return await self.async_step_init()
        provider = next(
            item
            for item in provider_definitions("charge_history")
            if item.id == self._details["provider"]
        )
        errors = {}
        if user_input is not None:
            device = user_input.get(CONF_LOSS_VEHICLE_DEVICE)
            if not provider_device_is_valid(self.hass, provider.id, device):
                errors[CONF_LOSS_VEHICLE_DEVICE] = "vehicle_device_invalid"
            else:
                draft.clear(LOSS_KEYS)
                draft.values.update(
                    {
                        CONF_CHARGE_LOSS_SOURCE: "vehicle_history",
                        CONF_LOSS_VEHICLE_PROVIDER: provider.id,
                        CONF_LOSS_VEHICLE_DEVICE: device,
                    }
                )
                return await self._finish_section()
        current = (
            {CONF_LOSS_VEHICLE_DEVICE: self._details["suggested_device"]}
            if user_input is None
            else user_input
        )
        return self.async_show_form(
            step_id="loss_vehicle_details",
            data_schema=vehicle_device_schema(
                current,
                key=CONF_LOSS_VEHICLE_DEVICE,
                integration=provider.integration_domain,
            ),
            errors=errors,
            description_placeholders=self._loss_placeholders(),
            last_step=True,
        )


def _cost_errors(
    source: str,
    values: dict[str, Any],
) -> dict[str, str]:
    errors = {}
    if source == COST_SOURCE_FIXED:
        value = values.get(CONF_CHARGING_PRICE)
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or abs(value) > MAX_PRICE_PER_KWH
            or not math.isfinite(value)
        ):
            errors[CONF_CHARGING_PRICE] = "cost_price_invalid"
    else:
        value = values.get(CONF_CHARGING_PRICE_ENTITY)
        if not valid_source(value, ("sensor",)):
            errors[CONF_CHARGING_PRICE_ENTITY] = "cost_source_invalid"
    return errors
