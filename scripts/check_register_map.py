#!/usr/bin/env python3
"""Validate the register map against the entities and translations.

This is the gate the plan calls for: a register that gains an entity without
a translation, an enum value without a state string, a duplicate address or a
read block that drifted from the map all fail here instead of in a user's
log.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from check_reporting import report_failures

# Leave room below the 125-register Modbus limit for each read block.
MAX_BLOCK_REGISTERS = 100

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "mennekes_amtron_rtu"
ENTITY_REFERENCE = ROOT / "docs" / "reference" / "entities.md"
REGISTER_REFERENCE = ROOT / "tests" / "fixtures" / "registers.json"
LANGUAGES = ("en", "de", "fr", "it", "nl")

sys.path.insert(0, str(ROOT))


def main() -> int:
    """Run every register-map check."""

    failures: list[str] = []
    failures.extend(check_addresses())
    failures.extend(check_layouts())
    failures.extend(check_blocks())
    failures.extend(check_register_fixture())
    failures.extend(check_entity_translations())
    failures.extend(check_entity_icons())
    failures.extend(check_entity_reference())
    failures.extend(check_enum_states())
    return report_failures(failures, "Register map validation passed")


def check_addresses() -> list[str]:
    """Reject duplicate keys and overlapping register ranges."""

    from custom_components.mennekes_amtron_rtu.device.registers import REGISTERS

    failures: list[str] = []
    seen_keys: set[str] = set()
    occupied: dict[int, str] = {}
    for spec in REGISTERS:
        if spec.key in seen_keys:
            failures.append(f"duplicate register key: {spec.key}")
        seen_keys.add(spec.key)
        if spec.count < 1:
            failures.append(f"{spec.key} has a register count below one")
        for address in range(spec.address, spec.end_address):
            if address in occupied:
                failures.append(
                    f"register 0x{address:04X} is claimed by both "
                    f"{occupied[address]} and {spec.key}"
                )
            occupied[address] = spec.key
    return failures


def check_layouts() -> list[str]:
    """Reject register layout versions the specification does not define."""

    from custom_components.mennekes_amtron_rtu.device.registers import (
        LAYOUT_V01_00,
        LAYOUT_V01_01,
        LAYOUT_V01_02,
        LAYOUT_V01_03,
        REGISTERS,
    )

    return [
        f"{spec.key} declares the unknown layout 0x{spec.min_layout:04X}"
        for spec in REGISTERS
        if spec.min_layout not in (LAYOUT_V01_00, LAYOUT_V01_01, LAYOUT_V01_02, LAYOUT_V01_03)
    ]


def check_blocks() -> list[str]:
    """Reject read blocks that disagree with the register map."""

    from custom_components.mennekes_amtron_rtu.device.register_blocks import (
        REGISTER_BLOCKS,
        BlockCadence,
    )
    from custom_components.mennekes_amtron_rtu.device.registers import (
        REGISTERS,
        REGISTERS_BY_KEY,
    )

    failures: list[str] = []
    covered: dict[str, str] = {}
    for block in REGISTER_BLOCKS:
        if block.cadence not in tuple(BlockCadence):
            failures.append(
                f"block {block.name} declares the unknown cadence "
                f"{block.cadence!r}"
            )
        if not block.keys:
            failures.append(f"block {block.name} covers no register")
            continue
        if block.count > MAX_BLOCK_REGISTERS:
            failures.append(
                f"block {block.name} reads {block.count} registers, "
                f"more than the {MAX_BLOCK_REGISTERS} register cap"
            )
        expected_address = block.address
        for key in block.keys:
            spec = REGISTERS_BY_KEY.get(key)
            if spec is None:
                failures.append(f"block {block.name} names unknown register {key}")
                break
            if key in covered:
                failures.append(
                    f"register {key} is covered by both {covered[key]} "
                    f"and {block.name}"
                )
            covered[key] = block.name
            if not spec.readable:
                failures.append(
                    f"block {block.name} covers write-only register {key}"
                )
            if spec.address != expected_address:
                failures.append(
                    f"block {block.name} expects {key} at "
                    f"0x{expected_address:04X} but the map says "
                    f"0x{spec.address:04X}"
                )
                break
            if spec.min_layout != block.min_layout:
                failures.append(
                    f"block {block.name} declares layout "
                    f"0x{block.min_layout:04X} but {key} needs "
                    f"0x{spec.min_layout:04X}"
                )
            expected_address = spec.end_address
        else:
            if expected_address - block.address != block.count:
                failures.append(
                    f"block {block.name} declares count {block.count} but its "
                    f"registers span {expected_address - block.address}"
                )

    missing = sorted(
        spec.key for spec in REGISTERS if spec.readable and spec.key not in covered
    )
    if missing:
        failures.append(f"readable registers not covered by a block: {missing}")
    return failures


def check_register_fixture() -> list[str]:
    """Compare addresses, ranges, layouts and exception-sensitive read blocks."""
    from custom_components.mennekes_amtron_rtu.device.register_blocks import (
        REGISTER_BLOCKS,
    )
    from custom_components.mennekes_amtron_rtu.device.registers import (
        REGISTERS,
        layout_label,
    )

    expected = json.loads(REGISTER_REFERENCE.read_text(encoding="utf-8"))
    actual: dict[str, dict[str, object]] = {
        "registers": {
            spec.key: [
                f"0x{spec.address:04X}", spec.count, str(spec.datatype),
                str(spec.access), layout_label(spec.min_layout), spec.unit,
            ]
            for spec in REGISTERS
        },
        "blocks": {
            block.name: [f"0x{block.address:04X}", block.count, layout_label(block.min_layout)]
            for block in REGISTER_BLOCKS
        },
        "enums": {spec.key: sorted(spec.enum_map) for spec in REGISTERS if spec.enum_map is not None},
    }
    return [
        f"{group}.{key}: expected {expected[group].get(key)}, got {items.get(key)}"
        for group, items in actual.items()
        for key in sorted(items.keys() | expected[group].keys())
        if key not in items or key not in expected[group] or items[key] != expected[group][key]
    ]


def check_entity_translations() -> list[str]:
    """Every entity key needs a name in every shipped language."""

    failures: list[str] = []
    entities = _entity_keys()
    for language, payload in _translation_payloads().items():
        section = payload.get("entity", {})
        for platform, keys in entities.items():
            translated = section.get(platform, {})
            for key in sorted(keys):
                if key not in translated:
                    failures.append(
                        f"{language}: entity {platform}.{key} has no translation"
                    )
                elif not translated[key].get("name"):
                    failures.append(
                        f"{language}: entity {platform}.{key} has no name"
                    )
    return failures


def check_entity_icons() -> list[str]:
    """An icon belongs where the device class does not already give one.

    Home Assistant derives an icon from the device class, and for several of
    them a state-dependent one: a plug shows connected or not, a problem shows
    alert or ok. Declaring an icon overrides that. The enum device class has
    no icon of its own, so those entities do need one.
    """

    icons = json.loads((COMPONENT / "icons.json").read_text(encoding="utf-8"))
    section = icons.get("entity", {})
    failures: list[str] = []
    for platform, keys in _entity_keys().items():
        platform_icons = section.get(platform, {})
        with_icon_class = _device_classes_with_icon()[platform]
        for key in sorted(keys):
            declared = key in platform_icons
            if key in with_icon_class and declared:
                failures.append(
                    f"entity {platform}.{key} declares an icon although its "
                    f"device class {with_icon_class[key]!r} provides one"
                )
            elif key not in with_icon_class and not declared:
                failures.append(f"entity {platform}.{key} has no icon")
    return failures


def _device_classes_with_icon() -> dict[str, dict[str, str]]:
    """Return every entity whose device class already carries an icon."""

    classes: dict[str, dict[str, str]] = {
        platform: {} for platform in _entity_keys()
    }
    for platform, rows in _entity_tables().items():
        for row in rows:
            device_class = row.device_class
            # The enum device class has no icon of its own.
            if device_class is not None and device_class.value != "enum":
                classes[platform][row.key] = str(device_class.value)
    return classes


def check_entity_reference() -> list[str]:
    """Every entity has to be described in docs/reference/entities.md.

    The reference is what a user reads to find out what an entity means; an
    entity that is not in it is an entity nobody can use on purpose.
    """

    from homeassistant.util import slugify

    reference = ENTITY_REFERENCE.read_text(encoding="utf-8")
    translated = _translation_payloads()["en"].get("entity", {})
    failures: list[str] = []
    for platform, keys in _entity_keys().items():
        for key in sorted(keys):
            name = translated.get(platform, {}).get(key, {}).get("name", "")
            # HA generates default IDs from the translated name, not the
            # internal key (energy_total -> total_energy, for example).
            if not name or f"`{platform}.*_{slugify(name)}`" not in reference:
                failures.append(
                    f"docs/reference/entities.md does not describe {platform}.{key} "
                    "with its English entity ID"
                )
    return failures


def check_enum_states() -> list[str]:
    """Every enum option of an entity needs a state string in every language."""

    failures: list[str] = []
    expected = _enum_states()
    for language, payload in _translation_payloads().items():
        section = payload.get("entity", {})
        for (platform, key), options in expected.items():
            states = section.get(platform, {}).get(key, {}).get("state", {})
            missing = sorted(set(options) - set(states))
            extra = sorted(set(states) - set(options))
            if missing:
                failures.append(
                    f"{language}: {platform}.{key} misses state(s) "
                    + ", ".join(missing)
                )
            if extra:
                failures.append(
                    f"{language}: {platform}.{key} has unknown state(s) "
                    + ", ".join(extra)
                )
    return failures


def _entity_tables() -> dict[str, tuple[Any, ...]]:
    """Return the table each platform builds its entities from."""

    from custom_components.mennekes_amtron_rtu.binary_sensor import BINARY_SENSORS
    from custom_components.mennekes_amtron_rtu.button import BUTTONS
    from custom_components.mennekes_amtron_rtu.number import NUMBERS
    from custom_components.mennekes_amtron_rtu.select import SELECTS
    from custom_components.mennekes_amtron_rtu.sensor import SENSORS
    from custom_components.mennekes_amtron_rtu.switch import SWITCHES

    return {
        "sensor": SENSORS,
        "binary_sensor": BINARY_SENSORS,
        "number": NUMBERS,
        "switch": SWITCHES,
        "select": SELECTS,
        "button": BUTTONS,
    }


def _entity_keys() -> dict[str, set[str]]:
    keys = {
        platform: {row.key for row in rows}
        for platform, rows in _entity_tables().items()
    }
    # Entities that are built on their own instead of from a table.
    keys["select"].add("active_vehicle")
    keys["datetime"] = {"departure_time"}
    keys["event"] = {"activity"}
    return keys


def _enum_states() -> dict[tuple[str, str], tuple[str, ...]]:
    tables = _entity_tables()
    return {
        (platform, row.key): tuple(row.options)
        for platform in ("select", "sensor")
        for row in tables[platform]
        if row.options
    }


def _translation_payloads() -> dict[str, dict[str, Any]]:
    payloads: dict[str, dict[str, Any]] = {
        language: json.loads(
            (COMPONENT / "translations" / f"{language}.json").read_text(
                encoding="utf-8"
            )
        )
        for language in LANGUAGES
    }
    payloads["strings"] = json.loads(
        (COMPONENT / "strings.json").read_text(encoding="utf-8")
    )
    return payloads


if __name__ == "__main__":
    sys.exit(main())
