"""Tests for starting and ending the holiday mode like the JU-Control app."""

from __future__ import annotations

import copy
from typing import Any
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.judo_myjudo.api import BASE_URL
from custom_components.judo_myjudo.const import DOMAIN

from .conftest import SERIAL, async_setup, mock_cloud, writes
from .test_cloud_answers import (
    HOLIDAY,
    VALVE,
    poll,
    refresh,
    registers,
    select_holiday,
    set_byte,
    setup_locked,
)


@pytest.mark.usefixtures("setup_integration")
@pytest.mark.parametrize(
    ("mode", "raw"), [("mode_1", "3"), ("mode_2", "5"), ("lock", "9")]
)
async def test_start(
    hass: HomeAssistant, mock_api: AiohttpClientMocker, mode: str, raw: str
) -> None:
    """The first write only selects the variant, an empty one starts it."""
    waits: list[tuple[float, list[tuple[str, str]]]] = []

    async def sleep(delay: float) -> None:
        waits.append((delay, writes(mock_api)))

    with (
        patch("custom_components.judo_myjudo.select.HOLIDAY_START_DELAY", 3.5),
        patch("custom_components.judo_myjudo.select.asyncio.sleep", sleep),
    ):
        await select_holiday(hass, mode)
    assert waits == [(3.5, [("77", raw)])]
    assert writes(mock_api) == [("77", raw), ("77", "")]


@pytest.mark.parametrize(
    ("status", "settings", "expected"),
    [
        pytest.param(0x01, 0x03, [("73", ""), ("77", "0")], id="mode_1"),
        pytest.param(0x01, 0x05, [("73", ""), ("77", "0")], id="mode_2"),
        pytest.param(0x81, 0x09, [("73", ""), ("77", "0")], id="lock"),
        # The leakage protection closed the valve during the holiday
        pytest.param(0x81, 0x03, [("77", "0")], id="mode_1_alarm"),
        pytest.param(0x81, 0x05, [("77", "0")], id="mode_2_alarm"),
        # The variant of an earlier holiday, not running
        pytest.param(0x00, 0x03, [("77", "0")], id="not_running"),
    ],
)
async def test_off(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    device_data: dict[str, Any],
    error_messages: dict[str, Any],
    status: int,
    settings: int,
    expected: list[tuple[str, str]],
) -> None:
    """Opening the valve ends a running mode, but not after an alarm."""
    set_byte(device_data, 2, status)
    set_byte(device_data, 38, settings)
    mock_cloud(aioclient_mock, device_data, error_messages)
    await async_setup(hass, config_entry)
    await select_holiday(hass, "off")
    assert writes(aioclient_mock) == expected


@pytest.mark.parametrize("dt", ["0x32", "0x43", "0x4F"])
async def test_not_offered_without_shut_off(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    device_data: dict[str, Any],
    error_messages: dict[str, Any],
    dt: str,
) -> None:
    """A model that cannot shut off the water loses the valve and the select."""
    config_entry.add_to_hass(hass)
    registry = er.async_get(hass)
    for platform, key, object_id in (
        ("select", "holiday_mode", "judo_holiday_mode"),
        ("valve", "valve", "judo_leakage_protection"),
    ):
        registry.async_get_or_create(
            platform,
            DOMAIN,
            f"{SERIAL}_{key}",
            config_entry=config_entry,
            suggested_object_id=object_id,
        )
    device_data["data"][0]["data"][0]["dt"] = dt
    mock_cloud(aioclient_mock, device_data, error_messages)
    await async_setup(hass, config_entry)
    for entity_id in (HOLIDAY, VALVE):
        assert hass.states.get(entity_id) is None
        assert registry.async_get(entity_id) is None
    # As in the app, a leakage alarm can still be ended
    await hass.services.async_call(
        "button",
        "press",
        {ATTR_ENTITY_ID: "button.judo_end_leakage_alarm"},
        blocking=True,
    )
    assert writes(aioclient_mock) == [("73", "")]
    # and its limits stay
    assert registry.async_get_entity_id("number", DOMAIN, f"{SERIAL}_max_flow")


@pytest.mark.parametrize("dt", ["0x33", "0x42", "0x57", "0xEE", "", None])
async def test_offered(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    device_data: dict[str, Any],
    error_messages: dict[str, Any],
    dt: str | None,
) -> None:
    """Safe models and unknown ones keep the valve and the select."""
    device_data["data"][0]["data"][0]["dt"] = dt
    mock_cloud(aioclient_mock, device_data, error_messages)
    await async_setup(hass, config_entry)
    assert hass.states.get(HOLIDAY) is not None
    assert hass.states.get(VALVE) is not None
    # The valve entity ends an alarm here
    assert hass.states.get("button.judo_end_leakage_alarm") is None


@pytest.mark.parametrize("late_answer", [False, True])
async def test_off_soon_after_leaving_lock(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    device_data: dict[str, Any],
    error_messages: dict[str, Any],
    late_answer: bool,
) -> None:
    """The valve the cloud still reports closed is from the lock, not an alarm."""
    await setup_locked(hass, config_entry, aioclient_mock, device_data, error_messages)
    await select_holiday(hass, "mode_1")
    if late_answer:
        await poll(hass, freezer)
        assert hass.states.get(HOLIDAY).state == "mode_1"
    aioclient_mock.mock_calls.clear()
    await select_holiday(hass, "off")
    assert writes(aioclient_mock) == [("73", ""), ("77", "0")]


@pytest.mark.usefixtures("setup_integration")
async def test_off_after_failed_start(
    hass: HomeAssistant, mock_api: AiohttpClientMocker
) -> None:
    """The device may have acted on the first write: ending opens the valve."""

    async def cloud_fails(_delay: float) -> None:
        mock_api.clear_requests()
        mock_api.get(f"{BASE_URL}?command=write+data", status=500)

    with (
        patch(
            "custom_components.judo_myjudo.select.asyncio.sleep",
            side_effect=cloud_fails,
        ),
        pytest.raises(HomeAssistantError),
    ):
        await select_holiday(hass, "lock")
    assert hass.states.get(HOLIDAY).state == "lock"
    mock_api.clear_requests()
    mock_api.get(f"{BASE_URL}?command=write+data", json={"status": "ok"})
    await select_holiday(hass, "off")
    assert writes(mock_api) == [("73", ""), ("77", "0")]


class Cloud:
    """Lets the cloud report other states of the leakage protection."""

    def __init__(
        self,
        hass: HomeAssistant,
        freezer: FrozenDateTimeFactory,
        aioclient_mock: AiohttpClientMocker,
        device_data: dict[str, Any],
        error_messages: dict[str, Any],
    ) -> None:
        self.hass = hass
        self.freezer = freezer
        self.mock = aioclient_mock
        self.data = device_data
        self.messages = error_messages

    async def report(self, status: int, settings: int) -> None:
        """Poll an answer with these bytes; forgets earlier writes."""
        set_byte(self.data, 2, status)
        set_byte(self.data, 38, settings)
        await self.report_data(self.data)

    async def report_data(self, data: dict[str, Any]) -> None:
        mock_cloud(self.mock, data, self.messages)
        await poll(self.hass, self.freezer)

    async def select(self, option: str) -> list[tuple[str, str]]:
        """Select a holiday mode and return the writes."""
        self.mock.mock_calls.clear()
        await select_holiday(self.hass, option)
        return writes(self.mock)


@pytest.fixture
def cloud(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    setup_integration: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    device_data: dict[str, Any],
    error_messages: dict[str, Any],
) -> Cloud:
    return Cloud(hass, freezer, aioclient_mock, device_data, error_messages)


@pytest.mark.parametrize("status", [0x80, 0x81])
async def test_alarm_keeps_valve_closed(cloud: Cloud, status: int) -> None:
    """No change of the holiday mode reopens the valve after an alarm."""
    await cloud.select("mode_1")
    await cloud.report(status, 0x03)
    assert await cloud.select("off") == [("77", "0")]
    assert await cloud.select("off") == [("77", "0")]
    assert await cloud.select("mode_1") == [("77", "3"), ("77", "")]
    assert await cloud.select("mode_2") == [("77", "5"), ("77", "")]
    assert await cloud.select("off") == [("77", "0")]


async def test_alarm_survives_incomplete_answer(cloud: Cloud) -> None:
    await cloud.select("mode_1")
    await cloud.report(0x81, 0x03)
    incomplete = copy.deepcopy(cloud.data)
    del registers(incomplete)["792"]
    mock_cloud(cloud.mock, incomplete, cloud.messages)
    await refresh(cloud.hass)
    assert await cloud.select("off") == [("77", "0")]


async def test_alarm_after_opening_valve(hass: HomeAssistant, cloud: Cloud) -> None:
    await cloud.select("mode_1")
    await hass.services.async_call(
        "valve", "open_valve", {ATTR_ENTITY_ID: VALVE}, blocking=True
    )
    await cloud.report(0x80, 0x03)
    assert await cloud.select("off") == [("77", "0")]


async def test_second_alarm_after_opening_valve(
    hass: HomeAssistant, cloud: Cloud
) -> None:
    """The valve closed again before the cloud reported it open."""
    await cloud.report(0x81, 0x03)
    await hass.services.async_call(
        "valve", "open_valve", {ATTR_ENTITY_ID: VALVE}, blocking=True
    )
    for _ in range(4):
        await cloud.report(0x80, 0x03)
    assert await cloud.select("mode_1") == [("77", "3"), ("77", "")]
    assert await cloud.select("off") == [("77", "0")]


async def test_alarm_soon_after_lock(cloud: Cloud) -> None:
    await cloud.select("lock")
    await cloud.select("off")
    for _ in range(4):
        await cloud.report(0x80, 0x00)
    assert await cloud.select("mode_1") == [("77", "3"), ("77", "")]
    assert await cloud.select("off") == [("77", "0")]


async def test_opened_after_alarm(cloud: Cloud) -> None:
    """Once the valve is open again, ending a mode opens it as usual."""
    await cloud.report(0x81, 0x03)
    await cloud.report(0x01, 0x03)
    assert await cloud.select("off") == [("73", ""), ("77", "0")]


@pytest.mark.parametrize("answer", [(0x81, 0x09), (0x80, 0x09), (0x81, 0x03)])
@pytest.mark.parametrize("reported", [False, True])
async def test_valve_closed_by_lock(
    cloud: Cloud, reported: bool, answer: tuple[int, int]
) -> None:
    """A valve closed by the lock opens, also with an answer in between."""
    await cloud.select("lock")
    if reported:
        await cloud.report(0x81, 0x09)
    assert await cloud.select("mode_1") == [("73", ""), ("77", "3"), ("77", "")]
    await cloud.report(*answer)
    assert await cloud.select("off") == [("73", ""), ("77", "0")]


async def test_valve_opened_before_start(hass: HomeAssistant, cloud: Cloud) -> None:
    """Opening the valve while a mode waits for its start cancels the start."""

    async def open_valve(_delay: float) -> None:
        await hass.services.async_call(
            "valve", "open_valve", {ATTR_ENTITY_ID: VALVE}, blocking=True
        )

    with patch("custom_components.judo_myjudo.select.asyncio.sleep", open_valve):
        assert await cloud.select("lock") == [("77", "9"), ("73", "")]
    assert hass.states.get(HOLIDAY).state == "off"
