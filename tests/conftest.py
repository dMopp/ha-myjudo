"""Fixtures for JUDO myjudo tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import patch
from urllib.parse import urlencode

from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.judo_myjudo.api import BASE_URL, WATER_SCENES
from custom_components.judo_myjudo.const import DOMAIN

FIXTURES = Path(__file__).parent / "fixtures"
SERIAL = "0123456789ab"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Enable custom integrations in all tests."""


@pytest.fixture(autouse=True)
def no_holiday_start_delay():
    """Do not wait between the two commands that start a holiday mode."""
    with patch("custom_components.judo_myjudo.select.HOLIDAY_START_DELAY", 0):
        yield


@pytest.fixture
def enable_all_entities():
    """Also enable entities that are disabled by default."""
    with patch(
        "homeassistant.helpers.entity.Entity.entity_registry_enabled_default", True
    ):
        yield


def load_fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text())


@pytest.fixture
def device_data() -> dict[str, Any]:
    return load_fixture("device_data.json")


@pytest.fixture
def error_messages() -> dict[str, Any]:
    return load_fixture("error_messages.json")


LOGIN_OK: dict[str, Any] = {"json": {"status": "ok", "token": "TOKEN"}}
LOGIN_REJECTED: dict[str, str] = {"status": "error", "data": "login failed"}


def mock_cloud(
    aioclient_mock: AiohttpClientMocker,
    device_data: dict[str, Any],
    error_messages: dict[str, Any],
    login: dict[str, Any] = LOGIN_OK,
) -> None:
    """Answer like the JU-Control cloud; `login` is the answer to logins."""
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{BASE_URL}?command=login", **login)
    aioclient_mock.get(f"{BASE_URL}?command=get+device+data", json=device_data)
    aioclient_mock.get(f"{BASE_URL}?command=get+error+messages", json=error_messages)
    aioclient_mock.get(f"{BASE_URL}?command=write+data", json={"status": "ok"})
    for scene in WATER_SCENES.values():
        for command in (scene.hardness_command, scene.hours_command):
            if command is not None:
                aioclient_mock.get(
                    f"{BASE_URL}?{urlencode({'command': command})}",
                    json={"status": "ok"},
                )


@pytest.fixture
def mock_api(
    aioclient_mock: AiohttpClientMocker, device_data, error_messages
) -> AiohttpClientMocker:
    """Answer login, device data, message log and writes like the JU-Control cloud does."""
    mock_cloud(aioclient_mock, device_data, error_messages)
    return aioclient_mock


@pytest.fixture
def config_entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="judouser",
        unique_id="judouser",
        data={CONF_USERNAME: "judouser", CONF_PASSWORD: "secret"},
    )


async def async_setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Add a config entry and set it up."""
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


@pytest.fixture
async def setup_integration(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_api
) -> MockConfigEntry:
    await async_setup(hass, config_entry)
    return config_entry


def writes(mock: AiohttpClientMocker) -> list[tuple[str, str]]:
    """(index, data) of all write requests sent so far."""
    result = []
    for _method, url, _data, _headers in mock.mock_calls:
        if url.query.get("command") == "write data":
            result.append((url.query["index"], url.query["data"]))
    return result
