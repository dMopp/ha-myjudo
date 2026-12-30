"""Tests for the translations."""

import importlib.util
import json
from pathlib import Path
import re
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
import yaml

from custom_components.judo_myjudo.const import DOMAIN

REPO = Path(__file__).parent.parent
INTEGRATION = REPO / "custom_components" / DOMAIN


def load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def leaves(data: dict[str, Any], prefix: str = "") -> dict[str, str]:
    """Every text by its dotted key."""
    result: dict[str, str] = {}
    for key, value in data.items():
        if isinstance(value, dict):
            result.update(leaves(value, f"{prefix}{key}."))
        else:
            result[f"{prefix}{key}"] = value
    return result


# Attributes Home Assistant itself names
HA_ATTRIBUTES = {
    "device_class",
    "friendly_name",
    "is_closed",
    "max",
    "min",
    "mode",
    "options",
    "state_class",
    "step",
    "supported_features",
    "unit_of_measurement",
}

EN = leaves(load(INTEGRATION / "translations" / "en.json"))
DE = leaves(load(INTEGRATION / "translations" / "de.json"))


def test_generated_files_are_current() -> None:
    """strings.json and the translations are what scripts/gen_translations.py makes."""
    spec = importlib.util.spec_from_file_location(
        "gen_translations", REPO / "scripts" / "gen_translations.py"
    )
    assert spec
    assert spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for path, data in module.files().items():
        assert path.read_text(encoding="utf-8") == module.render(data), path.name


def test_strings_match_english() -> None:
    assert leaves(load(INTEGRATION / "strings.json")) == EN


def test_languages_have_the_same_keys() -> None:
    assert EN.keys() == DE.keys()


@pytest.mark.parametrize("texts", [EN, DE], ids=["en", "de"])
def test_no_empty_texts(texts: dict[str, str]) -> None:
    assert [key for key, text in texts.items() if not text.strip()] == []


def test_same_placeholders() -> None:
    """A placeholder must not be lost or renamed in the German text."""
    placeholder = re.compile(r"\{(\w+)\}")
    assert {
        key: (placeholder.findall(text), placeholder.findall(DE[key]))
        for key, text in EN.items()
        if sorted(placeholder.findall(text)) != sorted(placeholder.findall(DE[key]))
    } == {}


def test_exceptions_are_translated() -> None:
    """Every translation key raised in the code has a text."""
    used = {
        key
        for path in INTEGRATION.glob("*.py")
        for key in re.findall(
            r'translation_key="(\w+)"', path.read_text(encoding="utf-8")
        )
    }
    used.update(("cannot_connect", "server_error", "login_rejected"))
    assert used
    assert sorted(key for key in used if f"exceptions.{key}.message" not in EN) == []


def test_actions_are_translated() -> None:
    services = yaml.safe_load((INTEGRATION / "services.yaml").read_text())
    for service, spec in services.items():
        assert f"services.{service}.name" in EN
        assert f"services.{service}.description" in EN
        for field in spec.get("fields", {}):
            assert f"services.{service}.fields.{field}.name" in EN
            assert f"services.{service}.fields.{field}.description" in EN
    icons = load(INTEGRATION / "icons.json")
    assert icons["services"].keys() == services.keys()


@pytest.mark.usefixtures("enable_all_entities")
async def test_entities_are_translated(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Every entity of the test device has a translated name, states included."""
    entries = er.async_entries_for_config_entry(
        er.async_get(hass), setup_integration.entry_id
    )
    assert entries
    for entry in entries:
        assert f"entity.{entry.domain}.{entry.translation_key}.name" in EN
        state = hass.states.get(entry.entity_id)
        assert state
        for option in state.attributes.get("options", []):
            assert f"entity.{entry.domain}.{entry.translation_key}.state.{option}" in EN
        for attribute in state.attributes.keys() - HA_ATTRIBUTES:
            assert (
                f"entity.{entry.domain}.{entry.translation_key}"
                f".state_attributes.{attribute}.name"
            ) in EN
