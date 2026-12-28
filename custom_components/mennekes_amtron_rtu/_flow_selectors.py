"""Selectors shared by wallbox, vehicle and charging cost forms."""

from __future__ import annotations

from typing import Any

import probatio
from homeassistant.core import valid_entity_id
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
)


class IntegerSelector(NumberSelector):
    """Keep integer validation inside a selector HA can serialize for its UI.

    An arbitrary validator in ``All`` cannot be serialized by the flow API.
    The number selector's ``step`` only controls the UI, so validate whole
    numbers here as well instead of silently truncating submitted fractions.
    """

    def __call__(self, data: Any) -> int:
        if type(data) is not int and not (type(data) is float and data.is_integer()):
            raise probatio.Invalid("expected a whole number")
        return int(super().__call__(data))


def entity_selector(domains: tuple[str, ...]) -> EntitySelector:
    return EntitySelector(EntitySelectorConfig(filter={"domain": list(domains)}))


def valid_source(value: object, domains: tuple[str, ...]) -> bool:
    """Check a selected entity against the domains allowed by its selector."""
    return isinstance(value, str) and valid_entity_id(value) and value.partition(".")[0] in domains
