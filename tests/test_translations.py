"""Meta tests: the shipped translations have to stay complete."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from custom_components.mennekes_amtron_rtu.device.enums import (
    AuthorizationStatus,
    CableLockStatus,
    CpState,
    EmsFallbackBehaviour,
    ErrorCategory,
    EvseState,
    SwitchedPhases,
    enum_options,
)
from custom_components.mennekes_amtron_rtu.device.registers import REGISTERS_BY_KEY

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "mennekes_amtron_rtu"
LANGUAGES = tuple(sorted(path.stem for path in (COMPONENT / "translations").glob("*.json")))
APP_TRANSLATIONS = ROOT / "modbus_service" / "translations"


def _load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _keys(payload: Any, prefix: str = "") -> set[str]:
    if not isinstance(payload, dict):
        return {prefix}
    keys: set[str] = set()
    for key, value in payload.items():
        keys |= _keys(value, f"{prefix}.{key}" if prefix else key)
    return keys


def test_strings_and_english_translations_are_identical() -> None:
    english = COMPONENT / "translations" / "en.json"
    assert _load(COMPONENT / "strings.json") == _load(english), (
        "Refresh translations/en.json with python scripts/build_hacs_release.py --sync-english"
    )


@pytest.mark.parametrize("language", LANGUAGES)
def test_every_language_has_the_same_keys(language: str) -> None:
    reference = _keys(_load(COMPONENT / "strings.json"))
    translated = _keys(_load(COMPONENT / "translations" / f"{language}.json"))
    assert translated == reference


@pytest.mark.parametrize("language", LANGUAGES)
def test_no_translation_is_empty(language: str) -> None:
    payload = _load(COMPONENT / "translations" / f"{language}.json")
    empty = sorted(key for key in _walk(payload) if not key[1].strip())
    assert empty == []


@pytest.mark.parametrize("language", LANGUAGES)
def test_translation_placeholders_match_the_english_source(language: str) -> None:
    reference = dict(_walk(_load(COMPONENT / "strings.json")))
    translated = dict(_walk(_load(COMPONENT / "translations" / f"{language}.json")))
    for key, value in reference.items():
        assert sorted(re.findall(r"\{[^{}]+\}", translated[key])) == sorted(
            re.findall(r"\{[^{}]+\}", value)
        ), (language, key)


def test_app_and_integration_support_the_same_languages() -> None:
    assert {"de", "en", "fr", "it", "nl"} <= set(LANGUAGES)
    assert {path.stem for path in APP_TRANSLATIONS.glob("*.yaml")} == set(LANGUAGES)


@pytest.mark.parametrize("language", LANGUAGES)
def test_app_translations_are_complete_and_nonempty(language: str) -> None:
    reference = yaml.safe_load((APP_TRANSLATIONS / "en.yaml").read_text())
    translated = yaml.safe_load((APP_TRANSLATIONS / f"{language}.yaml").read_text())
    assert _keys(translated) == _keys(reference)
    strings = dict(_walk(translated))
    assert strings.keys() == _keys(reference)
    assert all(value.strip() for value in strings.values())


def test_every_exception_translation_key_is_used() -> None:
    declared = set(_load(COMPONENT / "strings.json")["exceptions"])
    sources = "\n".join(
        path.read_text(encoding="utf-8") for path in COMPONENT.rglob("*.py")
    )
    unused = sorted(key for key in declared if f'"{key}"' not in sources)
    assert unused == []


def test_every_raised_translation_key_is_declared() -> None:
    declared = set(_load(COMPONENT / "strings.json")["exceptions"])
    pattern = re.compile(
        r"(?:service_validation_error|home_assistant_error|validation_error|device_error|DeviceError|DeviceValidationError)\(\s*\n?\s*\"([a-z_]+)\""
    )
    raised: set[str] = set()
    for path in COMPONENT.rglob("*.py"):
        raised |= set(pattern.findall(path.read_text(encoding="utf-8")))
    assert raised
    assert raised <= declared


def test_the_repair_issues_are_translated() -> None:
    from custom_components.mennekes_amtron_rtu import repair_issues

    declared = set(_load(COMPONENT / "strings.json")["issues"])
    expected = {
        repair_issues.ISSUE_EMS_HEARTBEAT_LOST,
        repair_issues.ISSUE_EMS_FALLBACK_NOT_CONFIGURED,
        repair_issues.ISSUE_UNSUPPORTED_LAYOUT,
        repair_issues.ISSUE_WRITE_REJECTED,
        repair_issues.ISSUE_HEARTBEAT_UNAVAILABLE,
        repair_issues.ISSUE_SERVICE_UNAVAILABLE,
        repair_issues.ISSUE_SERVICE_INTENT_REJECTED,
    }
    assert declared == expected


def test_the_action_fields_match_the_service_description() -> None:
    services = yaml.safe_load(
        (COMPONENT / "services.yaml").read_text(encoding="utf-8")
    )
    strings = _load(COMPONENT / "strings.json")["services"]
    assert set(services) == set(strings)
    for action, definition in services.items():
        assert set(definition.get("fields", {})) == set(strings[action].get("fields", {}))


def _walk(payload: Any, prefix: str = ""):
    if isinstance(payload, dict):
        for key, value in payload.items():
            yield from _walk(value, f"{prefix}.{key}" if prefix else key)
    elif isinstance(payload, str):
        yield (prefix, payload)


def _register_values(key: str) -> set[str]:
    return set(REGISTERS_BY_KEY[key].enum_map.values())


# Every value the code can put into an enumerated attribute, by
# (platform, translation key, attribute).
ATTRIBUTE_VALUES = {
    ("sensor", "charging_status", "evse_state"): set(enum_options(EvseState)),
    ("sensor", "charging_status", "cp_state"): set(enum_options(CpState)),
    ("binary_sensor", "error", "category"): set(enum_options(ErrorCategory)),
    ("binary_sensor", "error", "fallback"): set(enum_options(EmsFallbackBehaviour)),
    ("select", "requested_phases", "switched"): set(enum_options(SwitchedPhases)),
    ("sensor", "wallbox_settings", "phase_rotation"): _register_values("phase_rotation"),
    ("sensor", "wallbox_settings", "grid_phases_connected"): _register_values("grid_phases_connected"),
    ("sensor", "wallbox_settings", "phase_options"): _register_values("phase_options_hw"),
    ("sensor", "wallbox_settings", "phase_switching_mode"): _register_values("phase_switching_mode"),
    ("event", "activity", "evse_state"): set(enum_options(EvseState)),
    ("event", "activity", "cp_state"): set(enum_options(CpState)),
    ("event", "activity", "error_category"): set(enum_options(ErrorCategory)),
    ("event", "activity", "authorization"): set(enum_options(AuthorizationStatus)),
    ("event", "activity", "cable_lock"): set(enum_options(CableLockStatus)),
    ("event", "activity", "phases"): set(enum_options(SwitchedPhases)),
}


@pytest.mark.parametrize(("platform", "key", "attribute"), sorted(ATTRIBUTE_VALUES))
def test_every_enumerated_attribute_value_has_a_text(platform: str, key: str, attribute: str) -> None:
    # Without one, the more-info panel shows the raw option in every language;
    # the other languages follow from the same-keys test.
    entity = _load(COMPONENT / "strings.json")["entity"]
    texts = entity[platform][key]["state_attributes"][attribute]["state"]
    assert set(texts) == ATTRIBUTE_VALUES[platform, key, attribute]
