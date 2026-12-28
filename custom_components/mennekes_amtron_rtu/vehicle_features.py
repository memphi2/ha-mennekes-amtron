"""Which vehicle entities an entry has, independent of the selected car.

A vehicle switch is applied without reloading the entry, so entities exist as
soon as any profile uses their feature. They are unavailable while the
selected car does not use it.
"""

from __future__ import annotations

from .charge_loss_const import (
    CONF_CHARGE_LOSS_SOURCE,
    LOSS_SOURCE_DISABLED,
)
from .entry_types import MennekesAmtronConfigEntry
from .vehicle_profiles import profile_options, profiles, vehicle_soc_is_configured

SOC = "soc"
LOSS = "loss"


def vehicle_features(entry: MennekesAmtronConfigEntry) -> frozenset[str]:
    """Return the features any configured vehicle uses."""
    features: set[str] = set()
    catalog = profiles(entry.options)
    for profile in catalog.values() or (None,):
        options = profile_options(entry.options, profile)
        loss = options.get(CONF_CHARGE_LOSS_SOURCE, LOSS_SOURCE_DISABLED)
        if loss != LOSS_SOURCE_DISABLED:
            features.add(LOSS)
        if vehicle_soc_is_configured(options):
            features.add(SOC)
    return frozenset(features)
