"""Tests for the JU-Control cloud client and register parsing."""

import traceback
from typing import Any
from urllib.parse import urlencode

import aiohttp
from aiohttp import web
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
import pytest
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.judo_myjudo.api import (
    BASE_URL,
    HOLIDAY_OFF,
    JudoAuthError,
    JudoClient,
    JudoConnectionError,
    JudoDevice,
    JudoError,
    JudoServerError,
    has_water_scenes,
    is_softwell_p,
    le_hex,
    parse_scene_settings,
    parse_values,
    parse_water_scene,
    water_scene_command,
)

from .conftest import LOGIN_REJECTED, SERIAL


@pytest.fixture
async def client(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> JudoClient:
    # aioclient_mock has to be in place before the session is created
    return JudoClient(async_get_clientsession(hass), "judouser", "secret")


def _registers(device_data, status: int, settings: int) -> dict[str, str]:
    """Registers of the fixture with register 792 byte 0 and byte 18 replaced."""
    raw = device_data["data"][0]["data"][0]["data"]
    registers = {
        k: v["data"] for k, v in raw.items() if isinstance(v, dict) and v.get("data")
    }
    reg = registers["792"]
    registers["792"] = f"{reg[:2]}{status:02X}{reg[4:38]}{settings:02X}{reg[40:]}"
    return registers


@pytest.mark.parametrize(
    ("status", "settings", "holiday", "valve_closed"),
    [
        # holiday mode 1 was used and ended: the variant stays in byte 18 (issue #9)
        pytest.param(0x00, 0x03, "off", False, id="ended_mode_1"),
        pytest.param(0x01, 0x03, "mode_1", False, id="mode_1"),
        pytest.param(0x01, 0x05, "mode_2", False, id="mode_2"),
        pytest.param(0x81, 0x09, "lock", True, id="lock"),
        # other settings bits (small leakage) do not count as a variant
        pytest.param(0x01, 0x61, "off", False, id="active_without_variant"),
        pytest.param(0x80, 0x00, "off", True, id="valve_closed_by_alarm"),
    ],
)
def test_parse_status_bits(device_data, status, settings, holiday, valve_closed):
    values = parse_values(_registers(device_data, status, settings), softwell_p=False)
    assert values["holiday_mode"] == holiday
    assert values["valve_closed"] is valve_closed


def test_parse_values(device_data):
    raw = device_data["data"][0]["data"][0]["data"]
    registers = {
        k: v["data"] for k, v in raw.items() if isinstance(v, dict) and v.get("data")
    }
    values = parse_values(registers, softwell_p=False)
    assert values == {
        "next_service": 354,
        "total_water": 667249,
        "soft_water": 439493,
        "hard_water": 227756,
        "output_hardness": 5,
        "input_hardness": 15,
        "regeneration_count": 1336,
        "regeneration_running": False,
        "salt_stock": 20.5,
        "salt_range": 205,
        "water_flow": 0,
        "battery": None,
        "valve_closed": False,
        "sleep_mode": 0,
        "max_flow": 3000,
        "extraction_quantity": 300,
        "extraction_time": 30,
        "holiday_mode": HOLIDAY_OFF,
    }


def test_battery_only_with_data():
    values = parse_values({"93": "000000550000000000"}, softwell_p=False)
    assert values["battery"] == 0x55


def test_is_softwell_p():
    assert is_softwell_p({"9": "C5B40600"})
    assert not is_softwell_p({"792": "2:00"})


async def test_get_devices_auto_layout(client, hass, mock_api):
    devices = await client.get_devices(softwell_p=None)
    assert devices[SERIAL].values["valve_closed"] is False


def test_parse_values_softwell_p_and_missing():
    values = parse_values({"9": "C5B40600"}, softwell_p=True)
    assert values["total_water"] == 439493
    assert values["output_hardness"] is None
    assert "valve_closed" not in values


@pytest.mark.parametrize(
    ("value", "bits", "expected"),
    [(5, 8, "05"), (3000, 16, "B80B"), (20500, 16, "1450")],
)
def test_le_hex(value, bits, expected):
    assert le_hex(value, bits) == expected


async def test_get_devices_and_messages(client, hass, mock_api):
    devices = await client.get_devices(softwell_p=False)
    assert list(devices) == [SERIAL]
    device = devices[SERIAL]
    assert device.online
    assert device.dt == "0x32"
    assert device.last_update.isoformat() == "2026-10-28T22:56:31+01:00"

    messages = await client.get_latest_messages()
    msg = messages[SERIAL]
    assert (msg.msg_type, msg.code, msg.id) == ("w", "28", 1003)
    assert msg.timestamp.isoformat() == "2026-02-22T09:10:06+01:00"


async def test_relogin_on_expired_token(client, hass, aioclient_mock, device_data):
    aioclient_mock.get(
        f"{BASE_URL}?command=login", json={"status": "ok", "token": "NEW"}
    )
    aioclient_mock.get(
        f"{BASE_URL}?command=get+device+data&token=OLD",
        json=LOGIN_REJECTED,
    )
    aioclient_mock.get(
        f"{BASE_URL}?command=get+device+data&token=NEW", json=device_data
    )
    client._token = "OLD"
    devices = await client.get_devices(softwell_p=False)
    assert SERIAL in devices


async def test_login_like_ju_control(client, hass, aioclient_mock):
    """Login sends what the JU-Control web app sends: MD5 password and app key."""
    aioclient_mock.get(
        f"{BASE_URL}?command=login", json={"status": "ok", "token": "TOKEN"}
    )
    await client.login()
    _method, url, _data, _headers = aioclient_mock.mock_calls[0]
    assert url.query["user"] == "judouser"
    assert url.query["password"] == "5ebe2294ecd0e0f08eab7690d2a6ee69"
    assert url.query["role"] == "customer"
    assert url.query["application"] == "JC"
    assert "nohash" not in url.query


async def test_login_rejected(hass, aioclient_mock):
    aioclient_mock.get(f"{BASE_URL}?command=login", json=LOGIN_REJECTED)
    client = JudoClient(async_get_clientsession(hass), "judouser", "wrong")
    with pytest.raises(JudoAuthError):
        await client.login()


async def test_not_json(client, hass, aioclient_mock):
    aioclient_mock.get(f"{BASE_URL}?command=login", text="<html>maintenance</html>")
    with pytest.raises(JudoConnectionError):
        await client.login()


@pytest.mark.parametrize(
    ("entry", "output_hardness", "softwell_p", "expected"),
    [
        pytest.param(
            {"waterscene": "normal", "waterscene_normal": 5},
            None,
            False,
            True,
            id="supported",
        ),
        pytest.param(
            {"waterscene": None}, 5, False, True, id="normal_from_target_hardness"
        ),
        pytest.param({}, 5, False, False, id="no_scene_field"),
        pytest.param({"waterscene": "normal"}, 5, True, False, id="softwell_p"),
        # without a hardness for normal operation a scene could not be ended
        pytest.param(
            {"waterscene": "normal", "waterscene_normal": ""},
            None,
            False,
            False,
            id="normal_hardness_unknown",
        ),
        pytest.param(
            {"waterscene": "normal", "waterscene_normal": "soft"},
            None,
            False,
            False,
            id="normal_hardness_unusable",
        ),
    ],
)
def test_has_water_scenes(
    entry: dict[str, Any],
    output_hardness: int | None,
    softwell_p: bool,
    expected: bool,
) -> None:
    values = {"output_hardness": output_hardness}
    assert has_water_scenes(entry, values, softwell_p) is expected


@pytest.mark.parametrize(
    ("scene", "expected"),
    [
        pytest.param("heaterfilling", "heater_filling", id="cloud_name_mapped"),
        # the JU-Control app shows an empty scene as normal operation
        pytest.param(None, "normal", id="null"),
        pytest.param("", "normal", id="empty"),
        pytest.param("party", None, id="unknown_scene"),
        pytest.param(["shower"], None, id="not_a_string"),
    ],
)
def test_parse_water_scene(scene: Any, expected: str | None) -> None:
    assert parse_water_scene({"waterscene": scene}) == expected


@pytest.mark.parametrize(
    ("entry", "expected"),
    [
        pytest.param(
            {
                "hardness_shower": 6,
                "waterscene_time": 1,
                "hardness_watering": "12",
                "waterscene_time_garden": "3",
                "hardness_heater": 1,
                "waterscene_time_heater": None,
                "hardness_washing": 6,
                "waterscene_time_washing": 2,
            },
            {
                "shower_hardness": 6,
                "shower_duration": 1,
                "watering_hardness": 12,
                "watering_duration": 3,
                "heater_filling_hardness": 1,
                "heater_filling_duration": 2,
                "washing_hardness": 6,
                "washing_duration": 2,
            },
            id="set_strings_and_null",
        ),
        # unset or unusable settings show the app's defaults (0 counts as unset)
        pytest.param(
            {
                "hardness_shower": "",
                "waterscene_time": 0,
                "hardness_watering": "x",
                "waterscene_time_garden": -1,
                "hardness_heater": 300,
                "waterscene_time_heater": True,
            },
            {
                "shower_hardness": 4,
                "shower_duration": 2,
                "watering_hardness": 10,
                "watering_duration": 2,
                "heater_filling_hardness": 1,
                "heater_filling_duration": 2,
                "washing_hardness": 1,
                "washing_duration": 2,
            },
            id="app_defaults",
        ),
    ],
)
def test_parse_scene_settings(entry: dict[str, Any], expected: dict[str, int]) -> None:
    assert parse_scene_settings(entry) == expected


def _scene_device(settings: dict[str, Any]) -> JudoDevice:
    return JudoDevice(
        serial=SERIAL,
        da="0x1",
        dt="0x33",
        online=True,
        sw_version=None,
        hw_version=None,
        last_update=None,
        registers={},
        values={"output_hardness": 7, **parse_scene_settings(settings)},
        scene_settings=settings,
    )


@pytest.mark.parametrize(
    ("scene", "settings", "expected"),
    [
        pytest.param(
            "normal",
            {},
            (201, "7", {"action": "normal", "sleeptime": "", "disable_time": ""}),
            id="normal_falls_back_to_target_hardness",
        ),
        # the app sends the hardness of normal operation as hex
        pytest.param(
            "normal",
            {"waterscene_normal": 12},
            (201, "c", {"action": "normal", "sleeptime": "", "disable_time": ""}),
            id="normal_in_hex",
        ),
        pytest.param(
            "shower",
            {},
            (
                202,
                "4",
                {"action": "shower", "sleeptime": "2", "disable_time": "7300"},
            ),
            id="shower_defaults_like_the_app",
        ),
        # a scene hardness goes out in decimal: the cloud rejects "0c"
        pytest.param(
            "watering",
            {"hardness_watering": 12, "waterscene_time_garden": 3},
            (
                203,
                "12",
                {"action": "watering", "sleeptime": "3", "disable_time": "10900"},
            ),
            id="watering_decimal",
        ),
        pytest.param(
            "heater_filling",
            {"hardness_heater": 2, "waterscene_time_heater": 10},
            (
                204,
                "2",
                {"action": "heaterfilling", "sleeptime": "10", "disable_time": "36100"},
            ),
            id="heater_filling",
        ),
        pytest.param(
            "washing",
            {"hardness_washing": 6, "waterscene_time_washing": 1},
            (
                205,
                "6",
                {"action": "washing", "sleeptime": "1", "disable_time": "3700"},
            ),
            id="washing",
        ),
    ],
)
def test_water_scene_command(
    scene: str, settings: dict[str, Any], expected: tuple[int, str, dict[str, str]]
) -> None:
    assert water_scene_command(_scene_device(settings), scene, 100) == expected


@pytest.mark.parametrize(
    ("command", "serial_key"),
    [
        # the cloud rejects a duration sent with "serialnumber"
        pytest.param("set_waterscene_time_garden", "serial_number", id="duration"),
        pytest.param("set waterscene watering", "serialnumber", id="hardness"),
    ],
)
async def test_set_scene_setting_like_the_app(
    client, hass, aioclient_mock, command: str, serial_key: str
) -> None:
    """Scene settings go to the cloud as the JU-Control app sends them."""
    aioclient_mock.get(f"{BASE_URL}?command=login", json={"status": "ok", "token": "T"})
    aioclient_mock.get(
        f"{BASE_URL}?{urlencode({'command': command})}", json={"status": "ok"}
    )
    await client.set_scene_setting(_scene_device({}), command, 3)
    _method, url, _data, _headers = aioclient_mock.mock_calls[-1]
    assert dict(url.query) == {
        "token": "T",
        "group": "register",
        "command": command,
        serial_key: SERIAL,
        "parameter": "3",
    }


@pytest.mark.parametrize(
    ("answer", "error", "detail"),
    [
        # the cloud answered: it refused the request, it is not unreachable
        pytest.param({"status": 500}, JudoServerError, "HTTP status 500", id="500"),
        pytest.param({"status": 400}, JudoServerError, "HTTP status 400", id="400"),
        pytest.param(
            {"status": 503}, JudoConnectionError, "HTTP status 503", id="gateway"
        ),
        pytest.param(
            {"exc": aiohttp.ClientConnectionError()},
            JudoConnectionError,
            "ClientConnectionError",
            id="no_connection",
        ),
        pytest.param(
            {"exc": TimeoutError()}, JudoConnectionError, "TimeoutError", id="timeout"
        ),
    ],
)
async def test_request_errors(
    client,
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    answer: dict[str, Any],
    error: type[JudoError],
    detail: str,
) -> None:
    """HTTP error answers are server errors, missing answers connection errors."""
    aioclient_mock.get(f"{BASE_URL}?command=login", **answer)
    with pytest.raises(error, match=detail) as exc:
        await client.login()
    # JudoServerError is a JudoConnectionError, so check the exact class
    assert type(exc.value) is error


@pytest.mark.usefixtures("socket_enabled")
@pytest.mark.parametrize("status", [500, 502])
async def test_http_error_hides_credentials(
    monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    """The URL holds login and token; Home Assistant logs tracebacks in debug mode."""

    async def answer(_request: web.Request) -> web.Response:
        return web.Response(status=status)

    app = web.Application()
    app.router.add_get("/", answer)
    runner = web.AppRunner(app)
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        port = runner.addresses[0][1]
        monkeypatch.setattr(
            "custom_components.judo_myjudo.api.BASE_URL", f"http://127.0.0.1:{port}/"
        )
        async with aiohttp.ClientSession() as session:
            client = JudoClient(session, "judouser", "secret")
            with pytest.raises(JudoConnectionError) as exc:
                await client.login()
    finally:
        await runner.cleanup()
    log = "".join(traceback.format_exception(exc.value))
    assert f"HTTP status {status}" in log
    assert "judouser" not in log
    assert "5ebe2294ecd0e0f08eab7690d2a6ee69" not in log


async def test_connection_error_hides_credentials(
    client: JudoClient, aioclient_mock: AiohttpClientMocker
) -> None:
    """aiohttp names the whole URL when connecting takes too long."""
    aioclient_mock.get(
        f"{BASE_URL}?command=login",
        exc=aiohttp.ConnectionTimeoutError(
            f"Connection timeout to host {BASE_URL}?user=judouser"
        ),
    )
    with pytest.raises(JudoConnectionError) as exc:
        await client.login()
    log = "".join(traceback.format_exception(exc.value))
    assert "ConnectionTimeoutError" in log
    assert "judouser" not in log
