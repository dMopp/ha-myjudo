"""Tests for setup, entity states and commands."""

from datetime import timedelta
from typing import Any

import aiohttp
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    mock_restore_cache_with_extra_data,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker
from pytest_homeassistant_custom_component.typing import WebSocketGenerator

from custom_components.judo_myjudo.api import BASE_URL, le_hex
from custom_components.judo_myjudo.const import (
    CONF_SODIUM_INPUT,
    CONF_SODIUM_LIMIT,
    DOMAIN,
)
from custom_components.judo_myjudo.coordinator import AUTH_FAILED_SINCE, AUTH_GRACE

from .conftest import LOGIN_OK, LOGIN_REJECTED, SERIAL, async_setup, mock_cloud, writes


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
    assert state(hass, "select", "water_scene").state == "normal"
    # Scene settings from the cloud; heater filling has no duration set: 2 h
    assert state(hass, "number", "shower_hardness").state == "6"
    assert state(hass, "number", "watering_duration").state == "1"
    assert state(hass, "number", "heater_filling_duration").state == "2"
    assert state(hass, "number", "washing_hardness").state == "6"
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
    aioclient_mock.get(f"{BASE_URL}?command=login", json=LOGIN_REJECTED)
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.SETUP_RETRY
    assert not reauth_flows(hass)
    assert config_entry.entry_id in hass.data[AUTH_FAILED_SINCE]


async def test_rejected_login_asks_after_grace(hass, config_entry, aioclient_mock):
    aioclient_mock.get(f"{BASE_URL}?command=login", json=LOGIN_REJECTED)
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
    aioclient_mock.get(f"{BASE_URL}?command=login", json=LOGIN_REJECTED)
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
    await async_setup(hass, config_entry)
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
    await async_setup(hass, config_entry)
    assert (
        await _poll_with_counters(
            hass, config_entry, aioclient_mock, device_data, 667249, 439494
        )
        == 227.756
    )


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param({"exc": aiohttp.ClientConnectionError()}, id="no_connection"),
        pytest.param({"status": 500}, id="http_status"),
    ],
)
async def test_failing_login_retries(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    answer: dict[str, Any],
) -> None:
    """Only a rejected login can lead to a password prompt, other errors retry."""
    aioclient_mock.get(f"{BASE_URL}?command=login", **answer)
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.SETUP_RETRY
    assert not hass.data.get(AUTH_FAILED_SINCE)
    assert not reauth_flows(hass)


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
    # like the app: the target hardness is also the one of normal operation
    actions = [url.query.get("action") for _m, url, _d, _h in mock_api.mock_calls]
    assert actions[-1] == "normal"


async def test_target_hardness_without_water_scenes(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    device_data: dict[str, Any],
    error_messages: dict[str, Any],
) -> None:
    """Devices without water scenes get the target hardness without an action."""
    del device_data["data"][0]["waterscene"]
    mock_cloud(aioclient_mock, device_data, error_messages)
    await async_setup(hass, config_entry)
    await hass.services.async_call(
        "number",
        "set_value",
        {ATTR_ENTITY_ID: entity_id(hass, "number", "output_hardness"), "value": 6},
        blocking=True,
    )
    _method, url, _data, _headers = aioclient_mock.mock_calls[-1]
    assert url.query["index"] == "60"
    assert "action" not in url.query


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


async def test_sodium_limit_needs_raw_water_hardness(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    device_data: dict[str, Any],
    error_messages: dict[str, Any],
) -> None:
    """The sodium limit is not skipped while the raw water hardness is missing."""
    hass.config_entries.async_update_entry(
        setup_integration, options={CONF_SODIUM_INPUT: 7.74, CONF_SODIUM_LIMIT: 100}
    )
    eid = entity_id(hass, "number", "output_hardness")
    device_data["data"][0]["data"][0]["data"]["790"] = None
    mock_cloud(aioclient_mock, device_data, error_messages)
    await setup_integration.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(eid).state == "unknown"
    with pytest.raises(HomeAssistantError) as exc:
        await hass.services.async_call(
            "number", "set_value", {ATTR_ENTITY_ID: eid, "value": 3}, blocking=True
        )
    assert exc.value.translation_key == "input_hardness_unknown"
    assert writes(aioclient_mock) == []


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
        ("77", ""),
        ("73", ""),
        ("77", "0"),
        ("65", ""),
    ]
    assert state(hass, "binary_sensor", "regeneration_running").state == "on"


@pytest.mark.parametrize(
    ("answer", "key"),
    [
        pytest.param(
            {"json": {"status": "error", "data": "busy"}},
            "server_error",
            id="server_error",
        ),
        # the cloud answered with an error status: it is reachable
        pytest.param({"status": 500}, "server_error", id="http_status"),
        pytest.param({"status": 502}, "cannot_connect", id="gateway"),
        pytest.param(
            {"exc": aiohttp.ClientConnectionError()},
            "cannot_connect",
            id="no_connection",
        ),
        pytest.param({"exc": TimeoutError()}, "cannot_connect", id="timeout"),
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
    ("login", "answer", "key", "logins"),
    [
        pytest.param(
            LOGIN_OK,
            {"json": {"status": "error", "data": "device offline"}},
            "server_error",
            0,
            id="server_error",
        ),
        # 2026-12-11: the cloud refused a write with an error status while it
        # answered everything else normally
        pytest.param(LOGIN_OK, {"status": 400}, "server_error", 0, id="http_status"),
        pytest.param(
            LOGIN_OK,
            {"exc": aiohttp.ClientConnectionError()},
            "cannot_connect",
            0,
            id="no_connection",
        ),
        # expired token, the new login is answered with an error status
        pytest.param(
            {"status": 500},
            {"json": LOGIN_REJECTED},
            "server_error",
            1,
            id="login_http_status",
        ),
        pytest.param(
            {"json": LOGIN_REJECTED},
            {"json": LOGIN_REJECTED},
            "login_rejected",
            1,
            id="login_rejected",
        ),
    ],
)
async def test_write_error(
    hass, setup_integration, aioclient_mock, login, answer, key, logins
):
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
    assert [c[1].query["command"] for c in aioclient_mock.mock_calls].count(
        "login"
    ) == logins


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param({"status": 500}, id="http_status"),
        pytest.param({"exc": aiohttp.ClientConnectionError()}, id="no_connection"),
        pytest.param({"json": {"status": "error", "data": "busy"}}, id="refused"),
    ],
)
async def test_message_log_error_keeps_message(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    device_data: dict[str, Any],
    answer: dict[str, Any],
) -> None:
    """A failing message log keeps the last message and the update succeeds."""
    # http_status passes only while JudoServerError stays a JudoConnectionError
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{BASE_URL}?command=get+device+data", json=device_data)
    aioclient_mock.get(f"{BASE_URL}?command=get+error+messages", **answer)
    coordinator = setup_integration.runtime_data
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert coordinator.last_update_success
    assert state(hass, "sensor", "last_message").state == "w_28"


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
        ("number", "shower_hardness"),
        ("select", "water_scene"),
    ):
        assert state(hass, platform, key).state == "unavailable"


@pytest.mark.parametrize(
    ("on_account", "deleted"),
    [
        pytest.param(True, False, id="on_account"),
        pytest.param(False, True, id="gone"),
    ],
)
async def test_delete_device(
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    device_registry: dr.DeviceRegistry,
    setup_integration: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    device_data: dict[str, Any],
    error_messages: dict[str, Any],
    on_account: bool,
    deleted: bool,
) -> None:
    """Only a device the cloud no longer reports can be deleted by hand."""
    device_data["data"] = device_data["data"] * on_account
    mock_cloud(aioclient_mock, device_data, error_messages)
    await setup_integration.runtime_data.async_refresh()
    [device] = dr.async_entries_for_config_entry(
        device_registry, setup_integration.entry_id
    )

    assert await async_setup_component(hass, "config", {})
    client = await hass_ws_client(hass)
    # config/device_registry/remove does not exist in the oldest supported HA
    # (2026.3); newer releases keep this command until 2027.9
    await client.send_json_auto_id(
        {
            "type": "config/device_registry/remove_config_entry",
            "config_entry_id": setup_integration.entry_id,
            "device_id": device.id,
        }
    )
    response = await client.receive_json()
    assert response["success"] is deleted
    assert (device_registry.async_get(device.id) is None) is deleted


@pytest.mark.usefixtures("setup_integration")
async def test_last_update_disabled_by_default(
    entity_registry: er.EntityRegistry,
) -> None:
    entity = entity_registry.async_get("sensor.judo_last_device_update")
    assert entity is not None
    assert entity.disabled_by is er.RegistryEntryDisabler.INTEGRATION


async def test_message_without_text(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    device_data: dict[str, Any],
    error_messages: dict[str, Any],
) -> None:
    """A message code without a text shows as other, its code in the attributes."""
    error_messages["data"][0]["error"] = 99
    mock_cloud(aioclient_mock, device_data, error_messages)
    await setup_integration.runtime_data.async_refresh()
    await hass.async_block_till_done()
    message = state(hass, "sensor", "last_message")
    assert message.state == "other"
    assert message.attributes["msg_type"] == "w"
    assert message.attributes["code"] == "99"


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


NOW = "2026-12-11 10:00:00+00:00"
NOW_TS = 1796983200
WATER_SCENE = "select.judo_water_scene"


def scene_writes(mock: AiohttpClientMocker) -> list[tuple[str, ...]]:
    """(index, data, action, sleeptime, disable_time) of all scene writes."""
    return [
        tuple(
            url.query[key]
            for key in ("index", "data", "action", "sleeptime", "disable_time")
        )
        for _method, url, _data, _headers in mock.mock_calls
        if url.query.get("command") == "write data"
    ]


@pytest.mark.usefixtures("setup_integration")
@pytest.mark.parametrize(
    ("option", "expected"),
    [
        pytest.param("normal", ("201", "5", "normal", "", ""), id="normal"),
        pytest.param(
            "shower", ("202", "6", "shower", "1", str(NOW_TS + 3600)), id="shower"
        ),
        # scene hardness in decimal: the cloud rejects "0A"
        pytest.param(
            "watering",
            ("203", "10", "watering", "1", str(NOW_TS + 3600)),
            id="watering",
        ),
        # no duration set for this scene: 2 hours, like the JU-Control app
        pytest.param(
            "heater_filling",
            ("204", "1", "heaterfilling", "2", str(NOW_TS + 7200)),
            id="heater_filling",
        ),
        pytest.param(
            "washing", ("205", "6", "washing", "2", str(NOW_TS + 7200)), id="washing"
        ),
    ],
)
async def test_water_scene(
    hass: HomeAssistant,
    mock_api: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    option: str,
    expected: tuple[str, ...],
) -> None:
    """A scene is written like the JU-Control app does it, and repeated after 5 s."""
    freezer.move_to(NOW)
    await hass.services.async_call(
        "select",
        "select_option",
        {ATTR_ENTITY_ID: WATER_SCENE, "option": option},
        blocking=True,
    )
    assert hass.states.get(WATER_SCENE).state == option
    assert scene_writes(mock_api) == [expected]

    freezer.tick(timedelta(seconds=5))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert scene_writes(mock_api) == [expected, expected]


async def test_water_scene_repeat_failure_is_ignored(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    device_data: dict[str, Any],
    error_messages: dict[str, Any],
) -> None:
    """A failing repeat does not raise; the scene was already written once."""
    await hass.services.async_call(
        "select",
        "select_option",
        {ATTR_ENTITY_ID: WATER_SCENE, "option": "shower"},
        blocking=True,
    )
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{BASE_URL}?command=write+data", status=500)
    aioclient_mock.get(f"{BASE_URL}?command=get+device+data", json=device_data)
    aioclient_mock.get(f"{BASE_URL}?command=get+error+messages", json=error_messages)
    freezer.tick(timedelta(seconds=5))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert len(scene_writes(aioclient_mock)) == 1


async def test_water_scene_repeat_cancelled(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    mock_api: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A new scene replaces a pending repeat; unloading drops it."""
    for option in ("shower", "washing"):
        await hass.services.async_call(
            "select",
            "select_option",
            {ATTR_ENTITY_ID: WATER_SCENE, "option": option},
            blocking=True,
        )
    await hass.config_entries.async_unload(setup_integration.entry_id)
    await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=5))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert [write[2] for write in scene_writes(mock_api)] == ["shower", "washing"]


async def test_water_scene_failed_write_drops_pending_repeat(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    device_data: dict[str, Any],
    error_messages: dict[str, Any],
) -> None:
    """A failed new choice still stops the repeat of the earlier one."""
    await hass.services.async_call(
        "select",
        "select_option",
        {ATTR_ENTITY_ID: WATER_SCENE, "option": "shower"},
        blocking=True,
    )
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{BASE_URL}?command=write+data", status=500)
    aioclient_mock.get(f"{BASE_URL}?command=get+device+data", json=device_data)
    aioclient_mock.get(f"{BASE_URL}?command=get+error+messages", json=error_messages)
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "select",
            "select_option",
            {ATTR_ENTITY_ID: WATER_SCENE, "option": "normal"},
            blocking=True,
        )
    freezer.tick(timedelta(seconds=5))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert [write[2] for write in scene_writes(aioclient_mock)] == ["normal"]


async def test_water_scene_unknown_to_integration(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    device_data: dict[str, Any],
    error_messages: dict[str, Any],
) -> None:
    """A scene name the integration does not know keeps the select, as unknown."""
    device_data["data"][0]["waterscene"] = "holiday"
    mock_cloud(aioclient_mock, device_data, error_messages)
    await async_setup(hass, config_entry)
    assert hass.states.get(WATER_SCENE).state == "unknown"


async def test_no_water_scenes(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    device_data: dict[str, Any],
    error_messages: dict[str, Any],
) -> None:
    """Devices whose cloud data has no water scenes get no select for them."""
    del device_data["data"][0]["waterscene"]
    mock_cloud(aioclient_mock, device_data, error_messages)
    await async_setup(hass, config_entry)
    assert hass.states.get(WATER_SCENE) is None
    assert not er.async_get(hass).async_get_entity_id(
        "number", DOMAIN, f"{SERIAL}_shower_hardness"
    )
    assert hass.states.get("select.judo_holiday_mode") is not None


def scene_settings(mock: AiohttpClientMocker) -> list[tuple[str, str]]:
    """(command, parameter) of all scene settings sent so far."""
    return [
        (url.query["command"], url.query["parameter"])
        for _method, url, _data, _headers in mock.mock_calls
        if "parameter" in url.query
    ]


@pytest.mark.usefixtures("setup_integration")
async def test_scene_settings(
    hass: HomeAssistant,
    mock_api: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Scene settings are stored like the app does, and used for the next scene."""
    freezer.move_to(NOW)
    for key, value in (("watering_hardness", 12), ("watering_duration", 3)):
        await hass.services.async_call(
            "number",
            "set_value",
            {ATTR_ENTITY_ID: entity_id(hass, "number", key), "value": value},
            blocking=True,
        )
    assert scene_settings(mock_api) == [
        ("set waterscene watering", "12"),
        ("set_waterscene_time_garden", "3"),
    ]
    assert state(hass, "number", "watering_hardness").state == "12"
    assert state(hass, "number", "watering_duration").state == "3"
    await hass.services.async_call(
        "select",
        "select_option",
        {ATTR_ENTITY_ID: WATER_SCENE, "option": "watering"},
        blocking=True,
    )
    assert scene_writes(mock_api) == [
        ("203", "12", "watering", "3", str(NOW_TS + 3 * 3600))
    ]


@pytest.mark.parametrize(
    ("input_hardness", "maximum"),
    [
        # the fixture's raw water hardness is 15 °dH
        pytest.param(None, 15.0, id="up_to_raw_water_hardness"),
        pytest.param(8, 10.0, id="at_least_10"),
    ],
)
async def test_scene_hardness_maximum(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    input_hardness: int | None,
    maximum: float,
) -> None:
    """Scene hardnesses go up to the raw water hardness, at least 10 °dH (app)."""
    if input_hardness is not None:
        coordinator = setup_integration.runtime_data
        coordinator.set_optimistic(SERIAL, "input_hardness", input_hardness)
        await hass.async_block_till_done()
    for key in ("shower_hardness", "watering_hardness"):
        assert state(hass, "number", key).attributes["max"] == maximum
    assert state(hass, "number", "shower_duration").attributes["max"] == 10
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            "number",
            "set_value",
            {ATTR_ENTITY_ID: entity_id(hass, "number", "shower_duration"), "value": 11},
            blocking=True,
        )


async def test_scene_setting_error(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """A rejected scene setting raises a translated error and keeps the value."""
    aioclient_mock.clear_requests()
    aioclient_mock.get(
        f"{BASE_URL}?command=set+waterscene+shower",
        json={"status": "error", "data": "not allowed"},
    )
    with pytest.raises(HomeAssistantError) as exc:
        await hass.services.async_call(
            "number",
            "set_value",
            {ATTR_ENTITY_ID: entity_id(hass, "number", "shower_hardness"), "value": 3},
            blocking=True,
        )
    assert exc.value.translation_key == "server_error"
    assert state(hass, "number", "shower_hardness").state == "6"
