"""Tests for setup, entity states and commands."""

from datetime import timedelta

from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import State
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import (
    mock_restore_cache_with_extra_data,
)

from custom_components.judo_myjudo.api import BASE_URL, le_hex
from custom_components.judo_myjudo.const import (
    CONF_SODIUM_INPUT,
    CONF_SODIUM_LIMIT,
    DOMAIN,
)
from custom_components.judo_myjudo.coordinator import AUTH_FAILED_SINCE, AUTH_GRACE

from .conftest import LOGIN_OK, SERIAL, mock_cloud, writes


def entity_id(hass, platform: str, key: str) -> str:
    eid = er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"{SERIAL}_{key}")
    assert eid, f"{platform}.{key} missing"
    return eid


def state(hass, platform: str, key: str):
    return hass.states.get(entity_id(hass, platform, key))


async def test_states(hass, setup_integration):
    assert setup_integration.state is ConfigEntryState.LOADED
    assert state(hass, "sensor", "total_water").state == "667.249"
    assert (
        state(hass, "sensor", "total_water").attributes["unit_of_measurement"] == "m³"
    )
    assert state(hass, "sensor", "hard_water").state == "227.756"
    assert state(hass, "sensor", "input_hardness").state == "15"
    assert state(hass, "sensor", "salt_range").state == "205"
    assert state(hass, "sensor", "next_service").state == "354"
    assert state(hass, "sensor", "last_message").state == "w_28"
    assert (
        state(hass, "sensor", "last_message_time").state == "2026-02-22T08:10:06+00:00"
    )
    assert state(hass, "sensor", "last_regeneration").state == "unknown"
    assert state(hass, "number", "output_hardness").state == "5"
    assert state(hass, "number", "salt_stock").state == "20.5"
    assert state(hass, "number", "max_flow").state == "3000"
    assert state(hass, "select", "holiday_mode").state == "off"
    assert state(hass, "valve", "valve").state == "open"
    assert state(hass, "binary_sensor", "online").state == "on"
    assert state(hass, "binary_sensor", "regeneration_running").state == "off"
    # Register 93 is all zeros: no backup battery, so no entity
    assert not er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{SERIAL}_battery"
    )


async def test_unload(hass, setup_integration):
    assert await hass.config_entries.async_unload(setup_integration.entry_id)
    assert setup_integration.state is ConfigEntryState.NOT_LOADED


def reauth_flows(hass) -> list:
    return [
        f
        for f in hass.config_entries.flow.async_progress()
        if f["context"]["source"] == SOURCE_REAUTH
    ]


async def test_rejected_login_retries_first(hass, config_entry, aioclient_mock):
    """A rejected login (e.g. during JUDO maintenance) is retried, no prompt yet."""
    aioclient_mock.get(
        f"{BASE_URL}?command=login", json={"status": "error", "data": "login failed"}
    )
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.SETUP_RETRY
    assert not reauth_flows(hass)
    assert config_entry.entry_id in hass.data[AUTH_FAILED_SINCE]


async def test_rejected_login_asks_after_grace(hass, config_entry, aioclient_mock):
    aioclient_mock.get(
        f"{BASE_URL}?command=login", json={"status": "error", "data": "login failed"}
    )
    hass.data[AUTH_FAILED_SINCE] = {
        config_entry.entry_id: dt_util.utcnow() - AUTH_GRACE - timedelta(minutes=1)
    }
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.SETUP_RETRY
    assert reauth_flows(hass)


async def test_login_recovers_and_drops_prompt(hass, config_entry, mock_api):
    """Once the cloud accepts the login again, the password prompt goes away."""
    hass.data[AUTH_FAILED_SINCE] = {
        config_entry.entry_id: dt_util.utcnow() - AUTH_GRACE - timedelta(minutes=1)
    }
    config_entry.add_to_hass(hass)
    config_entry.async_start_reauth(hass)
    await hass.async_block_till_done()
    assert reauth_flows(hass)

    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.LOADED
    assert not reauth_flows(hass)
    assert config_entry.entry_id not in hass.data[AUTH_FAILED_SINCE]


async def test_rejected_login_while_running(hass, setup_integration, aioclient_mock):
    """Entities go unavailable while logins fail and come back afterwards."""
    coordinator = setup_integration.runtime_data
    coordinator.client._token = None
    aioclient_mock.clear_requests()
    aioclient_mock.get(
        f"{BASE_URL}?command=login", json={"status": "error", "data": "login failed"}
    )
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert state(hass, "sensor", "total_water").state == "unavailable"
    assert not reauth_flows(hass)


async def _poll_with_counters(hass, entry, aioclient_mock, device_data, total, soft):
    """Poll again with new total (register 8) and soft water (register 9) in L."""
    registers = device_data["data"][0]["data"][0]["data"]
    registers["8"]["data"] = total.to_bytes(4, "little").hex().upper()
    registers["9"]["data"] = soft.to_bytes(4, "little").hex().upper()
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{BASE_URL}?command=get+device+data", json=device_data)
    aioclient_mock.get(f"{BASE_URL}?command=get+error+messages", json={"data": []})
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    return float(state(hass, "sensor", "hard_water").state)


@pytest.mark.parametrize(
    ("total", "soft", "hard"),
    [
        # soft water counted a litre before total water: keep the last value
        (667249, 439494, 227.756),
        # both counters moved on: new difference
        (667254, 439494, 227.76),
        # device counters were reset: follow them down
        (10000, 5000, 5.0),
    ],
)
async def test_hard_water_never_drops(
    hass, setup_integration, aioclient_mock, device_data, total, soft, hard
):
    """Hard water is a difference of two counters that do not update together."""
    assert float(state(hass, "sensor", "hard_water").state) == 227.756
    assert (
        await _poll_with_counters(
            hass, setup_integration, aioclient_mock, device_data, total, soft
        )
        == hard
    )


HARD_WATER = "sensor.judo_hard_water"


@pytest.mark.parametrize(
    ("restored", "hard"),
    [
        # restored a litre above the fixture value, counters unchanged: keep it
        ({"native_value": 227757, "total_water": 667249}, 227.757),
        # restored total above the current one: the device was reset, follow it
        ({"native_value": 300000, "total_water": 700000}, 227.756),
        # stored in another unit: ignore it
        (
            {
                "native_value": 300000,
                "total_water": 667249,
                "native_unit_of_measurement": "m³",
            },
            227.756,
        ),
    ],
)
async def test_hard_water_restored_after_restart(
    hass, config_entry, mock_api, restored, hard
):
    """The last hard water value survives a restart of Home Assistant."""
    mock_restore_cache_with_extra_data(
        hass,
        [
            (
                State(HARD_WATER, str(restored["native_value"])),
                {"native_unit_of_measurement": "L", **restored},
            )
        ],
    )
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert state(hass, "sensor", "hard_water").entity_id == HARD_WATER
    assert float(state(hass, "sensor", "hard_water").state) == hard


async def test_hard_water_after_restart_then_drop(
    hass, config_entry, aioclient_mock, mock_api, device_data
):
    """Restored values also guard the first polls after a restart."""
    mock_restore_cache_with_extra_data(
        hass,
        [
            (
                State(HARD_WATER, "227756"),
                {
                    "native_value": 227756,
                    "native_unit_of_measurement": "L",
                    "total_water": 667249,
                },
            )
        ],
    )
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert (
        await _poll_with_counters(
            hass, config_entry, aioclient_mock, device_data, 667249, 439494
        )
        == 227.756
    )


async def test_offline_cloud_retries(hass, config_entry, aioclient_mock):
    aioclient_mock.get(f"{BASE_URL}?command=login", status=500)
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_set_numbers(hass, setup_integration, mock_api):
    for key, value in (("max_flow", 2500), ("salt_stock", 25), ("output_hardness", 6)):
        await hass.services.async_call(
            "number",
            "set_value",
            {ATTR_ENTITY_ID: entity_id(hass, "number", key), "value": value},
            blocking=True,
        )
    assert writes(mock_api) == [("75", "C409"), ("94", "A861"), ("60", "06")]
    assert state(hass, "number", "max_flow").state == "2500"


async def test_sleep_mode(hass, setup_integration, mock_api):
    eid = entity_id(hass, "number", "sleep_mode")
    await hass.services.async_call(
        "number", "set_value", {ATTR_ENTITY_ID: eid, "value": 4}, blocking=True
    )
    await hass.services.async_call(
        "number", "set_value", {ATTR_ENTITY_ID: eid, "value": 0}, blocking=True
    )
    assert writes(mock_api) == [("171", "4"), ("171", ""), ("73", "")]


async def test_sleep_mode_off_keeps_valve_closed(hass, setup_integration, mock_api):
    eid = entity_id(hass, "number", "sleep_mode")
    await hass.services.async_call(
        "number", "set_value", {ATTR_ENTITY_ID: eid, "value": 0}, blocking=True
    )
    assert writes(mock_api) == []


async def test_sodium_limit(hass, setup_integration, mock_api):
    hass.config_entries.async_update_entry(
        setup_integration, options={CONF_SODIUM_INPUT: 7.74, CONF_SODIUM_LIMIT: 100}
    )
    await hass.async_block_till_done()
    eid = entity_id(hass, "number", "output_hardness")
    # (15 - 3) * 8.2 + 7.74 = 106.1 mg/L > 100
    with pytest.raises(ServiceValidationError) as exc:
        await hass.services.async_call(
            "number", "set_value", {ATTR_ENTITY_ID: eid, "value": 3}, blocking=True
        )
    assert exc.value.translation_placeholders["minimum"] == "4"
    await hass.services.async_call(
        "number", "set_value", {ATTR_ENTITY_ID: eid, "value": 4}, blocking=True
    )
    assert writes(mock_api) == [("60", "04")]


async def test_valve_select_button(hass, setup_integration, mock_api):
    valve = entity_id(hass, "valve", "valve")
    await hass.services.async_call(
        "valve", "close_valve", {ATTR_ENTITY_ID: valve}, blocking=True
    )
    assert hass.states.get(valve).state == "closed"
    await hass.services.async_call(
        "valve", "open_valve", {ATTR_ENTITY_ID: valve}, blocking=True
    )

    select = entity_id(hass, "select", "holiday_mode")
    await hass.services.async_call(
        "select",
        "select_option",
        {ATTR_ENTITY_ID: select, "option": "lock"},
        blocking=True,
    )
    await hass.services.async_call(
        "select",
        "select_option",
        {ATTR_ENTITY_ID: select, "option": "off"},
        blocking=True,
    )

    await hass.services.async_call(
        "button",
        "press",
        {ATTR_ENTITY_ID: entity_id(hass, "button", "start_regeneration")},
        blocking=True,
    )
    assert writes(mock_api) == [
        ("72", ""),
        ("73", ""),
        ("77", "9"),
        ("73", ""),
        ("77", "0"),
        ("65", ""),
    ]
    assert state(hass, "binary_sensor", "regeneration_running").state == "on"


async def test_holiday_off_keeps_valve_closed(hass, setup_integration, mock_api):
    select = entity_id(hass, "select", "holiday_mode")
    for option in ("mode_1", "off"):
        await hass.services.async_call(
            "select",
            "select_option",
            {ATTR_ENTITY_ID: select, "option": option},
            blocking=True,
        )
    assert writes(mock_api) == [("77", "3"), ("77", "0")]


@pytest.mark.parametrize(
    ("answer", "key"),
    [
        pytest.param(
            {"json": {"status": "error", "data": "busy"}},
            "server_error",
            id="server_error",
        ),
        pytest.param({"status": 500}, "cannot_connect", id="cannot_connect"),
    ],
)
async def test_update_error(hass, setup_integration, aioclient_mock, answer, key):
    """Update errors carry a translated message without English details."""
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{BASE_URL}?command=get+device+data", **answer)
    coordinator = setup_integration.runtime_data
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert state(hass, "sensor", "total_water").state == "unavailable"
    assert coordinator.last_exception.translation_key == key
    assert not coordinator.last_exception.translation_placeholders


@pytest.mark.parametrize(
    ("login", "answer", "key"),
    [
        pytest.param(
            LOGIN_OK,
            {"json": {"status": "error", "data": "device offline"}},
            "server_error",
            id="server_error",
        ),
        pytest.param(LOGIN_OK, {"status": 500}, "cannot_connect", id="cannot_connect"),
        pytest.param(
            {"json": {"status": "error", "data": "login failed"}},
            {"json": {"status": "error", "data": "login failed"}},
            "login_rejected",
            id="login_rejected",
        ),
    ],
)
async def test_write_error(hass, setup_integration, aioclient_mock, login, answer, key):
    """Write errors carry a translated message without English details."""
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{BASE_URL}?command=login", **login)
    aioclient_mock.get(f"{BASE_URL}?command=write+data", **answer)
    with pytest.raises(HomeAssistantError) as exc:
        await hass.services.async_call(
            "button",
            "press",
            {ATTR_ENTITY_ID: entity_id(hass, "button", "start_regeneration")},
            blocking=True,
        )
    assert exc.value.translation_key == key
    assert not exc.value.translation_placeholders


async def test_device_removed_from_account(
    hass, setup_integration, aioclient_mock, device_data, error_messages
):
    """Entities of a device that is no longer on the account become unavailable."""
    mock_cloud(aioclient_mock, {**device_data, "data": []}, error_messages)
    await setup_integration.runtime_data.async_refresh()
    await hass.async_block_till_done()
    for platform, key in (
        ("sensor", "total_water"),
        ("sensor", "hard_water"),
        ("sensor", "last_regeneration"),
        ("binary_sensor", "online"),
    ):
        assert state(hass, platform, key).state == "unavailable"


async def test_last_regeneration(
    hass, setup_integration, aioclient_mock, device_data, error_messages
):
    """A rising regeneration counter sets the time of the last regeneration."""
    assert state(hass, "sensor", "last_regeneration").state == "unknown"
    registers = device_data["data"][0]["data"][0]["data"]
    raw = registers["791"]["data"]
    registers["791"]["data"] = raw[:62] + le_hex(1337, 16) + raw[66:]
    mock_cloud(aioclient_mock, device_data, error_messages)
    await setup_integration.runtime_data.async_refresh()
    await hass.async_block_till_done()
    last = state(hass, "sensor", "last_regeneration")
    assert dt_util.parse_datetime(last.state) is not None
    assert last.attributes["regeneration_count"] == 1337
