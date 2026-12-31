"""Tests for incomplete, late and broken answers of the JU-Control cloud."""

from datetime import timedelta
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_ENTITY_ID, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    mock_restore_cache_with_extra_data,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.judo_myjudo.api import BASE_URL
from custom_components.judo_myjudo.const import DOMAIN, SCAN_INTERVAL

from .conftest import LOGIN_REJECTED, SERIAL, async_setup, mock_cloud, writes

HOLIDAY = "select.judo_holiday_mode"
LAST_MESSAGE = "sensor.judo_last_message"
LAST_REGENERATION = "sensor.judo_last_regeneration"
SLEEP = "number.judo_sleep_mode"
TOTAL_WATER = "sensor.judo_total_water"
VALVE = "valve.judo_leakage_protection"


def registers(device_data: dict[str, Any]) -> dict[str, Any]:
    return device_data["data"][0]["data"][0]["data"]


def set_byte(device_data: dict[str, Any], start: int, value: int) -> None:
    """Set the byte of register 792 at a character position."""
    register = registers(device_data)["792"]
    raw = register["data"]
    register["data"] = f"{raw[:start]}{value:02X}{raw[start + 2 :]}"


async def poll(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    seconds: float = SCAN_INTERVAL.total_seconds() + 1,
) -> None:
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


async def refresh(hass: HomeAssistant) -> None:
    """Extra update before the next poll, as the update entity action does."""
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()


async def select_holiday(hass: HomeAssistant, option: str) -> None:
    await hass.services.async_call(
        "select",
        "select_option",
        {ATTR_ENTITY_ID: HOLIDAY, "option": option},
        blocking=True,
    )


async def set_sleep(hass: HomeAssistant, hours: int) -> None:
    await hass.services.async_call(
        "number",
        "set_value",
        {ATTR_ENTITY_ID: SLEEP, "value": hours},
        blocking=True,
    )


@pytest.mark.usefixtures("setup_integration")
@pytest.mark.parametrize(("mode", "raw"), [("mode_1", "3"), ("mode_2", "5")])
async def test_leaving_lock_for_a_mode_opens_valve(
    hass: HomeAssistant, mock_api: AiohttpClientMocker, mode: str, raw: str
) -> None:
    await select_holiday(hass, "lock")
    await select_holiday(hass, mode)
    assert writes(mock_api) == [
        ("77", "9"),
        ("77", ""),
        ("73", ""),
        ("77", raw),
        ("77", ""),
    ]


@pytest.mark.usefixtures("setup_integration")
async def test_lock_off_after_late_answer(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, mock_api: AiohttpClientMocker
) -> None:
    """The cloud still reports the state before the lock: ending it opens the valve."""
    await select_holiday(hass, "lock")
    await poll(hass, freezer)
    assert hass.states.get(HOLIDAY).state == "lock"
    await select_holiday(hass, "off")
    assert writes(mock_api) == [
        ("77", "9"),
        ("77", ""),
        ("73", ""),
        ("77", "0"),
    ]


@pytest.mark.usefixtures("setup_integration")
async def test_sleep_off_after_late_answer(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, mock_api: AiohttpClientMocker
) -> None:
    await set_sleep(hass, 2)
    await poll(hass, freezer)
    assert hass.states.get(SLEEP).state == "2"
    await set_sleep(hass, 0)
    assert writes(mock_api) == [("171", "2"), ("171", ""), ("73", "")]


async def test_lock_off_can_be_repeated(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    device_data: dict[str, Any],
    error_messages: dict[str, Any],
) -> None:
    """While the cloud keeps reporting the lock, switching off opens again."""
    await setup_locked(hass, config_entry, aioclient_mock, device_data, error_messages)
    await select_holiday(hass, "off")
    await poll(hass, freezer)
    assert hass.states.get(HOLIDAY).state == "off"
    await select_holiday(hass, "off")
    assert writes(aioclient_mock) == [("73", ""), ("77", "0")] * 2


@pytest.mark.usefixtures("setup_integration")
async def test_written_value_expires(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """A value the cloud never confirms gives way to the one it reports."""
    await set_sleep(hass, 2)
    await poll(hass, freezer, 60)
    assert hass.states.get(SLEEP).state == "2"
    await poll(hass, freezer, 60)
    assert hass.states.get(SLEEP).state == "0"


async def setup_locked(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    device_data: dict[str, Any],
    error_messages: dict[str, Any],
) -> None:
    """Set up with a cloud that reports the holiday lock."""
    set_byte(device_data, 2, 0x81)
    set_byte(device_data, 38, 0x09)
    mock_cloud(aioclient_mock, device_data, error_messages)
    await async_setup(hass, entry)
    assert hass.states.get(HOLIDAY).state == "lock"


async def test_old_lock_does_not_open_valve_later(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    device_data: dict[str, Any],
    error_messages: dict[str, Any],
) -> None:
    """Without polling, a lock ended long ago must not open the valve again."""
    await setup_locked(hass, config_entry, aioclient_mock, device_data, error_messages)
    await select_holiday(hass, "off")
    freezer.tick(timedelta(minutes=10))
    await select_holiday(hass, "mode_1")
    assert writes(aioclient_mock) == [
        ("73", ""),
        ("77", "0"),
        ("77", "3"),
        ("77", ""),
    ]


async def test_lock_again_survives_late_answers(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    device_data: dict[str, Any],
    error_messages: dict[str, Any],
) -> None:
    """An old answer that happens to match does not count as confirmation."""
    await setup_locked(hass, config_entry, aioclient_mock, device_data, error_messages)
    await select_holiday(hass, "off")
    await select_holiday(hass, "lock")
    await poll(hass, freezer)
    set_byte(device_data, 2, 0x00)
    mock_cloud(aioclient_mock, device_data, error_messages)
    await poll(hass, freezer)
    await select_holiday(hass, "off")
    assert writes(aioclient_mock) == [("73", ""), ("77", "0")]


@pytest.mark.usefixtures("setup_integration")
async def test_lock_survives_empty_answer(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    aioclient_mock: AiohttpClientMocker,
    device_data: dict[str, Any],
    error_messages: dict[str, Any],
) -> None:
    await select_holiday(hass, "lock")
    mock_cloud(aioclient_mock, {**device_data, "data": []}, error_messages)
    await poll(hass, freezer)
    mock_cloud(aioclient_mock, device_data, error_messages)
    await refresh(hass)
    assert hass.states.get(HOLIDAY).state == "lock"
    await select_holiday(hass, "off")
    assert writes(aioclient_mock) == [("73", ""), ("77", "0")]


@pytest.mark.usefixtures("setup_integration")
@pytest.mark.parametrize("mode", ["lock", "mode_1", "mode_2"])
async def test_opening_valve_ends_held_mode(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, mode: str
) -> None:
    await select_holiday(hass, mode)
    await hass.services.async_call(
        "valve", "open_valve", {ATTR_ENTITY_ID: VALVE}, blocking=True
    )
    await poll(hass, freezer)
    assert hass.states.get(HOLIDAY).state == "off"


@pytest.mark.usefixtures("setup_integration")
async def test_valve_alarm_shows_at_once(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    aioclient_mock: AiohttpClientMocker,
    device_data: dict[str, Any],
    error_messages: dict[str, Any],
) -> None:
    """A valve closed right after it was opened is not hidden."""
    await hass.services.async_call(
        "valve", "open_valve", {ATTR_ENTITY_ID: VALVE}, blocking=True
    )
    set_byte(device_data, 2, 0x80)
    mock_cloud(aioclient_mock, device_data, error_messages)
    await poll(hass, freezer)
    assert hass.states.get(VALVE).state == "closed"


@pytest.mark.parametrize("dt", ["0x32", "0x33"])
@pytest.mark.parametrize(
    ("restart", "sleep_state"),
    # After a restart the entity is only created once its value is reported
    [(False, STATE_UNKNOWN), (True, STATE_UNAVAILABLE)],
)
async def test_layout_kept_without_register_792(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    device_data: dict[str, Any],
    error_messages: dict[str, Any],
    restart: bool,
    sleep_state: str,
    dt: str,
) -> None:
    """Without its leakage data an i-soft is not read as a SOFTwell P."""
    device_data["data"][0]["data"][0]["dt"] = dt
    mock_cloud(aioclient_mock, device_data, error_messages)
    await async_setup(hass, config_entry)
    total = hass.states.get(TOTAL_WATER).state
    registers(device_data)["792"] = None
    mock_cloud(aioclient_mock, device_data, error_messages)
    if restart:
        await hass.config_entries.async_reload(config_entry.entry_id)
    await poll(hass, freezer)
    assert hass.states.get(TOTAL_WATER).state == total
    assert hass.states.get(SLEEP).state == sleep_state


@pytest.mark.usefixtures("setup_integration")
async def test_missing_values_are_unknown(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    aioclient_mock: AiohttpClientMocker,
    device_data: dict[str, Any],
    error_messages: dict[str, Any],
) -> None:
    """Values missing in an answer are unknown, and modes cannot be ended blindly."""
    registers(device_data)["792"] = None
    mock_cloud(aioclient_mock, device_data, error_messages)
    await poll(hass, freezer)
    for entity_id in (HOLIDAY, SLEEP, VALVE):
        assert hass.states.get(entity_id).state == STATE_UNKNOWN

    with pytest.raises(HomeAssistantError) as sleep_error:
        await set_sleep(hass, 0)
    with pytest.raises(HomeAssistantError) as holiday_error:
        await select_holiday(hass, "off")
    assert sleep_error.value.translation_key == "mode_unknown"
    assert holiday_error.value.translation_key == "mode_unknown"
    assert writes(aioclient_mock) == []

    # Shutting off the water does not depend on the current mode
    await select_holiday(hass, "lock")
    assert writes(aioclient_mock) == [("77", "9"), ("77", "")]


@pytest.mark.parametrize("missing", ["devices", "register_792", "all_registers"])
async def test_entities_added_later(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    error_messages: dict[str, Any],
    device_data: dict[str, Any],
    missing: str,
) -> None:
    """Entities missing after an incomplete first answer come with a later one."""
    device = device_data["data"][0]["data"][0]
    incomplete = {
        "devices": [],
        "register_792": [
            {
                **device_data["data"][0],
                "data": [{**device, "data": {**device["data"], "792": None}}],
            }
        ],
        "all_registers": [{**device_data["data"][0], "data": [{**device, "data": {}}]}],
    }[missing]
    mock_cloud(aioclient_mock, {**device_data, "data": incomplete}, error_messages)
    await async_setup(hass, config_entry)
    assert config_entry.state is ConfigEntryState.LOADED
    assert hass.states.get(VALVE) is None

    mock_cloud(aioclient_mock, device_data, error_messages)
    await poll(hass, freezer)
    assert hass.states.get(VALVE).state == "open"
    count = len(hass.states.async_all())
    await poll(hass, freezer)
    assert len(hass.states.async_all()) == count == 31


async def test_written_value_adds_no_entity(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    device_data: dict[str, Any],
    error_messages: dict[str, Any],
) -> None:
    """Starting a regeneration adds no sensor the device does not report."""
    registers(device_data)["791"] = None
    mock_cloud(aioclient_mock, device_data, error_messages)
    await async_setup(hass, config_entry)
    await hass.services.async_call(
        "button",
        "press",
        {ATTR_ENTITY_ID: "button.judo_start_regeneration"},
        blocking=True,
    )
    await hass.async_block_till_done()
    assert not er.async_get(hass).async_get_entity_id(
        "binary_sensor", DOMAIN, f"{SERIAL}_regeneration_running"
    )


@pytest.mark.usefixtures("setup_integration")
@pytest.mark.parametrize(
    "broken", [{"id": None}, {"id": "x"}, {"ts_sort": 5}], ids=["none", "text", "time"]
)
async def test_unreadable_message_is_skipped(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    aioclient_mock: AiohttpClientMocker,
    device_data: dict[str, Any],
    error_messages: dict[str, Any],
    broken: dict[str, Any],
) -> None:
    """The next older message shows instead, and the update succeeds."""
    error_messages["data"][0].update(broken)
    mock_cloud(aioclient_mock, device_data, error_messages)
    await poll(hass, freezer)
    assert hass.states.get(TOTAL_WATER).state != STATE_UNAVAILABLE
    assert hass.states.get(LAST_MESSAGE).attributes["message_id"] == 1002


@pytest.mark.usefixtures("setup_integration")
async def test_message_log_login_rejected(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    aioclient_mock: AiohttpClientMocker,
    device_data: dict[str, Any],
) -> None:
    """A login rejected between the two requests keeps the device data."""
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{BASE_URL}?command=login", json=LOGIN_REJECTED)
    aioclient_mock.get(f"{BASE_URL}?command=get+device+data", json=device_data)
    aioclient_mock.get(f"{BASE_URL}?command=get+error+messages", json=LOGIN_REJECTED)
    await poll(hass, freezer)
    assert hass.states.get(TOTAL_WATER).state != STATE_UNAVAILABLE
    assert hass.states.get(LAST_MESSAGE).state == "w_28"


@pytest.mark.usefixtures("setup_integration")
async def test_rejected_login_is_retried_slowly(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{BASE_URL}?command=login", json=LOGIN_REJECTED)
    aioclient_mock.get(f"{BASE_URL}?command=get+device+data", json=LOGIN_REJECTED)

    def logins() -> int:
        return sum(
            url.query["command"] == "login"
            for _method, url, _data, _headers in aioclient_mock.mock_calls
        )

    await poll(hass, freezer)
    assert logins() == 1
    await poll(hass, freezer, 240)
    assert logins() == 1
    await poll(hass, freezer, 62)
    assert logins() == 2


@pytest.mark.usefixtures("setup_integration")
async def test_missing_counters_and_messages(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    aioclient_mock: AiohttpClientMocker,
    device_data: dict[str, Any],
) -> None:
    registers(device_data)["8"] = None
    registers(device_data)["791"] = None
    mock_cloud(aioclient_mock, device_data, {"status": "ok", "data": []})
    await poll(hass, freezer)
    assert hass.states.get("sensor.judo_hard_water").state == STATE_UNKNOWN
    assert hass.states.get(LAST_REGENERATION).state == STATE_UNKNOWN
    message = hass.states.get(LAST_MESSAGE)
    assert message.state == STATE_UNKNOWN
    assert "message_id" not in message.attributes


@pytest.mark.usefixtures("mock_api")
async def test_last_regeneration_restored(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    last = dt_util.utcnow().replace(microsecond=0) - timedelta(days=2)
    mock_restore_cache_with_extra_data(
        hass,
        [
            (
                State(
                    LAST_REGENERATION, last.isoformat(), {"regeneration_count": 1336}
                ),
                {
                    "native_value": {
                        "__type": "<class 'datetime.datetime'>",
                        "isoformat": last.isoformat(),
                    },
                    "native_unit_of_measurement": None,
                },
            )
        ],
    )
    await async_setup(hass, config_entry)
    assert hass.states.get(LAST_REGENERATION).state == last.isoformat()
