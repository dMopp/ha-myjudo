"""Client for the JUDO JU-Control cloud.

Written for devices with JUDO's older connectivity module, which report to this
cloud. The JU-Control app and its web version (https://www.ju-control.app) talk
to the interface at www.myjudo.eu/interface/ (server "knm" in config/config.js
and js/connection.js of the web app). It is not officially documented; see
docs/API.md for everything known about it. Register indices and byte offsets
were taken from the community project "getjudo" by ShapeLabs
(https://github.com/www-ShapeLabs-de/Judo-i-soft-save-plus-to-mqtt-bridge),
checked against the decoder of the JU-Control web app and verified against a
live i-soft (0x32).

The client lives in the integration instead of a library on PyPI, unlike Home
Assistant core asks for: this integration is its only user.
"""

from __future__ import annotations

from collections.abc import Mapping, Set as AbstractSet
from dataclasses import dataclass, field
from datetime import datetime
import hashlib
import json
import logging
from typing import Any
from zoneinfo import ZoneInfo

import aiohttp

_LOGGER = logging.getLogger(__name__)

BASE_URL = "https://www.myjudo.eu/interface/"
# While the cloud is down it may accept no connections at all; give up on the
# connection sooner than on a slow answer.
TIMEOUT = aiohttp.ClientTimeout(total=30, connect=10)
# Sent by the proxy in front of the cloud when the cloud itself does not answer
GATEWAY_ERRORS = frozenset({502, 503, 504})
# Application key the JU-Control web app sends with its login
APPLICATION = "JC"
# The cloud reports timestamps in German local time without an offset.
JUDO_TZ = ZoneInfo("Europe/Berlin")

# Write indices
CMD_OUTPUT_HARDNESS = 60
CMD_START_REGENERATION = 65
CMD_CLOSE_VALVE = 72
CMD_OPEN_VALVE = 73
CMD_EXTRACTION_TIME = 74
CMD_MAX_FLOW = 75
CMD_EXTRACTION_QUANTITY = 76
CMD_HOLIDAY_MODE = 77
CMD_SALT_STOCK = 94
CMD_SLEEP_MODE = 171

# Salt container size as the JU-Control app assumes it (js/knm_config.js,
# "salz_nachfuellen"): 25 kg for the i-soft K family (device types from
# js/deviceList.js), 50 kg for all others.
SALT_CONTAINER_KG = 50
SALT_CONTAINER_SMALL_KG = 25
SALT_CONTAINER_SMALL_DT = frozenset({0x42, 0x43, 0x50, 0x51, 0x54, 0x67})

# Device types that cannot shut off the water: their pages in the JU-Control app
# offer neither a valve button nor a holiday mode (html/geraeteansicht/i-soft.html,
# i-soft-k.html, i-soft-c.html). An i-soft (0x32) tested on 2026-12-25 reported
# the valve as closed after the command, but the water kept running.
NO_SHUT_OFF_DT = frozenset({0x32, 0x37, 0x43, 0x4F, 0x50, 0x53, 0x54, 0x55, 0x6C})

HOLIDAY_OFF = "off"
HOLIDAY_LOCK = "lock"
HOLIDAY_MODE_1 = "mode_1"
HOLIDAY_MODE_2 = "mode_2"
HOLIDAY_TO_RAW = {HOLIDAY_OFF: 0, HOLIDAY_MODE_1: 3, HOLIDAY_MODE_2: 5, HOLIDAY_LOCK: 9}
# Register 792 byte 0 is a status bit field, byte 18 holds settings bits. As
# decoded by the JU-Control web app: the holiday variant stays set in byte 18
# after the holiday mode ended, only byte 0 tells whether it is running.
STATUS_VALVE_CLOSED = 0x80
STATUS_HOLIDAY_ACTIVE = 0x01
HOLIDAY_BITS = ((0x02, HOLIDAY_MODE_1), (0x04, HOLIDAY_MODE_2), (0x08, HOLIDAY_LOCK))

SCENE_NORMAL = "normal"
# Duration the JU-Control app uses when a scene has none set
SCENE_DEFAULT_HOURS = 2


# Scene durations the JU-Control app offers, in hours
SCENE_HOURS_MIN = 1
SCENE_HOURS_MAX = 10
# The app offers scene hardnesses from 1 up to the raw water hardness, at least 10
SCENE_HARDNESS_MIN = 1
SCENE_HARDNESS_MAX = 10


@dataclass(frozen=True, kw_only=True)
class WaterScene:
    """How the JU-Control app starts and configures a water scene.

    Starting: js/knm_config.js; setting hardness and duration:
    js/optiSoft_config.js (changeSceneHardness) and js/knm_config.js.
    """

    index: int
    action: str
    hardness_key: str
    default_hardness: int | None = None
    hours_key: str | None = None
    hardness_command: str | None = None
    hours_command: str | None = None


WATER_SCENES: dict[str, WaterScene] = {
    SCENE_NORMAL: WaterScene(
        index=201, action="normal", hardness_key="waterscene_normal"
    ),
    "shower": WaterScene(
        index=202,
        action="shower",
        hardness_key="hardness_shower",
        default_hardness=4,
        hours_key="waterscene_time",
        hardness_command="set waterscene shower",
        hours_command="set_waterscene_time",
    ),
    "watering": WaterScene(
        index=203,
        action="watering",
        hardness_key="hardness_watering",
        default_hardness=10,
        hours_key="waterscene_time_garden",
        hardness_command="set waterscene watering",
        hours_command="set_waterscene_time_garden",
    ),
    "heater_filling": WaterScene(
        index=204,
        action="heaterfilling",
        hardness_key="hardness_heater",
        default_hardness=1,
        hours_key="waterscene_time_heater",
        hardness_command="set waterscene heaterfilling",
        hours_command="set_waterscene_time_heater",
    ),
    "washing": WaterScene(
        index=205,
        action="washing",
        hardness_key="hardness_washing",
        default_hardness=1,
        hours_key="waterscene_time_washing",
        hardness_command="set waterscene washing",
        hours_command="set_waterscene_time_washing",
    ),
}
SCENE_FROM_ACTION = {scene.action: name for name, scene in WATER_SCENES.items()}
SCENE_HOURS_COMMANDS = frozenset(
    scene.hours_command for scene in WATER_SCENES.values() if scene.hours_command
)


class JudoError(Exception):
    """Generic error talking to the JU-Control cloud."""


class JudoAuthError(JudoError):
    """Login rejected."""


class JudoConnectionError(JudoError):
    """Network problem or unexpected answer."""


class JudoServerError(JudoConnectionError):
    """The cloud answered, but refused the request."""


@dataclass
class JudoMessage:
    """Latest warning or error from the device message log."""

    id: int
    msg_type: str
    code: str
    timestamp: datetime | None


@dataclass
class JudoDevice:
    """Parsed state of one device."""

    serial: str
    da: str
    dt: str
    online: bool
    sw_version: str | None
    hw_version: str | None
    last_update: datetime | None
    registers: dict[str, str] = field(repr=False)
    values: dict[str, Any] = field(default_factory=dict)
    # Water scene settings, kept by the cloud next to the registers
    scene_settings: dict[str, Any] = field(default_factory=dict)
    message: JudoMessage | None = None


def _le(registers: dict[str, str], index: int, start: int, end: int) -> int | None:
    """Decode a little endian slice of a register's hex string.

    Offsets are character positions in the raw string as delivered by the
    cloud, including the "n:" prefix some registers carry.
    """
    raw = registers.get(str(index))
    if not raw or len(raw) < end:
        return None
    try:
        return int.from_bytes(bytes.fromhex(raw[start:end]), byteorder="little")
    except ValueError:
        return None


def _parse_local(value: str | None) -> datetime | None:
    """Parse a time of the cloud, which is given in JUDO's local time."""
    if not value:
        return None
    try:
        dt = datetime.strptime(value, "%Y-%m-%d %H:%M:%S")  # noqa: DTZ007
    except ValueError:
        return None
    return dt.replace(tzinfo=JUDO_TZ)


def _parse_message(entry: dict[str, Any]) -> JudoMessage:
    ts = entry.get("ts_sort") or ""
    return JudoMessage(
        id=int(entry.get("id", 0)),
        msg_type=str(entry.get("type", "")),
        code=str(entry.get("error", "")),
        timestamp=_parse_local(ts.split(".")[0]),
    )


def is_softwell_p(registers: dict[str, str]) -> bool:
    """Guess the register layout: SOFTwell P has no leakage protection data."""
    return "792" not in registers


def parse_values(registers: dict[str, str], softwell_p: bool) -> dict[str, Any]:
    """Turn raw registers into entity values. Missing registers give None."""
    v: dict[str, Any] = {}

    hours = _le(registers, 7, 0, 4)
    v["next_service"] = None if hours is None else hours // 24

    v["total_water"] = _le(registers, 9 if softwell_p else 8, 0, 8)
    v["output_hardness"] = _le(registers, 790, 18, 20)
    v["input_hardness"] = _le(registers, 790, 54, 56)
    v["regeneration_count"] = _le(registers, 791, 62, 66)
    regen = _le(registers, 791, 2, 4)
    v["regeneration_running"] = None if regen is None else bool(regen & 0x0F)

    if softwell_p:
        return v

    v["soft_water"] = _le(registers, 9, 0, 8)
    if v["total_water"] is not None and v["soft_water"] is not None:
        v["hard_water"] = max(v["total_water"] - v["soft_water"], 0)
    else:
        v["hard_water"] = None
    salt = _le(registers, 94, 0, 4)
    v["salt_stock"] = None if salt is None else salt / 1000
    v["salt_range"] = _le(registers, 94, 4, 8)
    v["water_flow"] = _le(registers, 790, 34, 38)
    # Devices without a backup battery report the register as all zeros.
    battery = registers.get("93", "")
    v["battery"] = _le(registers, 93, 6, 8) if battery.strip("0") else None
    status = _le(registers, 792, 2, 4)
    v["valve_closed"] = None if status is None else bool(status & STATUS_VALVE_CLOSED)
    v["sleep_mode"] = _le(registers, 792, 20, 22)
    v["max_flow"] = _le(registers, 792, 26, 30)
    v["extraction_quantity"] = _le(registers, 792, 30, 34)
    v["extraction_time"] = _le(registers, 792, 34, 38)
    holiday = _le(registers, 792, 38, 40)
    if status is None or holiday is None:
        v["holiday_mode"] = None
    elif not status & STATUS_HOLIDAY_ACTIVE:
        v["holiday_mode"] = HOLIDAY_OFF
    else:
        v["holiday_mode"] = next(
            (name for bit, name in HOLIDAY_BITS if holiday & bit), HOLIDAY_OFF
        )
    return v


def _setting(settings: Mapping[str, Any], key: str) -> int | None:
    """Scene setting (hardness or hours) as int, None if unset or unusable."""
    value = settings.get(key)
    if value is None or isinstance(value, bool):
        return None
    try:
        number = int(value)
    except TypeError, ValueError:
        # The cloud sends null or "" for settings never made
        return None
    # 0 counts as unset, as in the app (`data['hardness_shower'] || 4`)
    return number if 1 <= number <= 0xFF else None


def has_water_scenes(
    entry: dict[str, Any], values: dict[str, Any], softwell_p: bool
) -> bool:
    """Whether the device reports water scenes that can be switched."""
    return (
        not softwell_p
        and "waterscene" in entry
        # Ending a scene needs the hardness of normal operation
        and (
            _setting(entry, "waterscene_normal") is not None
            or values["output_hardness"] is not None
        )
    )


def parse_water_scene(entry: dict[str, Any]) -> str | None:
    """Active water scene, None if the cloud reports one this client does not know."""
    scene = entry.get("waterscene")
    if scene in (None, ""):
        # The JU-Control app shows an empty scene as normal operation
        return SCENE_NORMAL
    return SCENE_FROM_ACTION.get(scene) if isinstance(scene, str) else None


def parse_scene_settings(entry: dict[str, Any]) -> dict[str, int]:
    """Hardness and duration of each scene, with the app's defaults if unset.

    Keys are `<scene>_hardness` (°dH) and `<scene>_duration` (hours).
    """
    values: dict[str, int] = {}
    for name, spec in WATER_SCENES.items():
        if spec.hours_key is None or spec.default_hardness is None:
            continue
        hardness = _setting(entry, spec.hardness_key)
        hours = _setting(entry, spec.hours_key)
        values[f"{name}_hardness"] = (
            spec.default_hardness if hardness is None else hardness
        )
        values[f"{name}_duration"] = SCENE_DEFAULT_HOURS if hours is None else hours
    return values


def water_scene_command(
    device: JudoDevice, scene: str, now: int
) -> tuple[int, str, dict[str, str]]:
    """Index, data and extra parameters that start a water scene.

    Sent like the JU-Control app does: the scene's hardness as data, its name
    as action, the duration in hours as sleeptime and the end as Unix time.
    The app sends the hardness of normal operation as hex but a scene hardness
    in decimal; the cloud answers a scene hardness in hex ("0A") with an HTTP
    error (tested on an i-soft, 2026-12-11).
    """
    spec = WATER_SCENES[scene]
    extra = {"action": spec.action, "sleeptime": "", "disable_time": ""}
    if scene == SCENE_NORMAL:
        hardness = _setting(device.scene_settings, spec.hardness_key)
        if hardness is None:
            hardness = device.values["output_hardness"]
        return spec.index, f"{hardness:x}", extra
    hours = device.values[f"{scene}_duration"]
    extra["sleeptime"] = str(hours)
    extra["disable_time"] = str(now + hours * 3600)
    return spec.index, str(device.values[f"{scene}_hardness"]), extra


def _is_type(dt: str, types: AbstractSet[int]) -> bool:
    """Whether a device type ("0x43") is one of these; unknown ones are not."""
    try:
        return int(dt, 16) in types
    except ValueError:
        return False


def salt_container_kg(dt: str) -> int:
    """Size of the salt container of a device type ("0x43")."""
    small = _is_type(dt, SALT_CONTAINER_SMALL_DT)
    return SALT_CONTAINER_SMALL_KG if small else SALT_CONTAINER_KG


def can_shut_off(dt: str) -> bool:
    """Whether a device type can have a shut-off valve and a holiday mode."""
    return not _is_type(dt, NO_SHUT_OFF_DT)


def le_hex(value: int, length: int) -> str:
    """Encode an integer as little endian hex with 8 or 16 bits."""
    if length == 8:
        return f"{value:02X}"
    return value.to_bytes(2, byteorder="little").hex().upper()


class JudoClient:
    """Minimal async client for the JU-Control cloud."""

    def __init__(
        self, session: aiohttp.ClientSession, username: str, password: str
    ) -> None:
        self._session = session
        self._username = username
        # The login of this server only takes the MD5 of the password, the
        # JU-Control app hashes it the same way. A plain password login
        # ("loginNoHash") exists only for JUDO's other server, see docs/API.md.
        self._password_md5 = hashlib.md5(
            password.encode("utf-8"), usedforsecurity=False
        ).hexdigest()
        self._token: str | None = None

    async def _request(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            async with self._session.get(
                BASE_URL,
                params=params,
                timeout=TIMEOUT,
                headers={"User-Agent": "Mozilla"},
            ) as resp:
                resp.raise_for_status()
                text = await resp.text()
        # Raised without their cause: it can name the URL, which holds the login
        # or the token, and Home Assistant logs the cause in debug mode.
        except aiohttp.ClientResponseError as err:
            if err.status in GATEWAY_ERRORS:
                raise JudoConnectionError(f"HTTP status {err.status}") from None
            raise JudoServerError(f"HTTP status {err.status}") from None
        except (aiohttp.ClientError, TimeoutError) as err:
            raise JudoConnectionError(
                f"Request failed: {err.__class__.__name__}"
            ) from None
        try:
            data = json.loads(text)
        except ValueError as err:
            raise JudoConnectionError("Answer is not JSON") from err
        if not isinstance(data, dict):
            raise JudoConnectionError("Unexpected answer")
        return data

    async def login(self) -> None:
        """Get a fresh token, logging in the way the JU-Control app does."""
        data = await self._request(
            {
                "group": "register",
                "command": "login",
                "name": "login",
                "user": self._username,
                "password": self._password_md5,
                "role": "customer",
                "application": APPLICATION,
            }
        )
        token = data.get("token")
        if data.get("status") != "ok" or not token:
            raise JudoAuthError("Login rejected")
        self._token = token

    async def _authed(self, params: dict[str, Any]) -> dict[str, Any]:
        """Run a request with the token, logging in again once if it expired."""
        for attempt in range(2):
            if self._token is None:
                await self.login()
            data = await self._request(
                {"token": self._token, "group": "register", **params}
            )
            if data.get("status") == "ok":
                return data
            if data.get("data") == "login failed" and attempt == 0:
                _LOGGER.debug("Token expired, logging in again")
                self._token = None
                continue
            raise JudoServerError(f"Server answered: {data.get('data')}")
        raise JudoConnectionError("Unreachable")  # pragma: no cover

    async def get_devices(
        self, softwell_p: bool | None, leakage_serials: AbstractSet[str] = frozenset()
    ) -> dict[str, JudoDevice]:
        """Fetch all devices of the account.

        softwell_p selects the register layout; None detects it per device,
        except for leakage_serials, which are known not to be a SOFTwell P.
        """
        data = await self._authed({"command": "get device data"})
        devices: dict[str, JudoDevice] = {}
        for entry in data.get("data") or []:
            serial = entry.get("serialnumber")
            sub = (entry.get("data") or [None])[0]
            if not serial or not isinstance(sub, dict):
                continue
            raw = sub.get("data") or {}
            registers = {
                key: reg["data"]
                for key, reg in raw.items()
                if isinstance(reg, dict) and reg.get("data")
            }
            layout = softwell_p
            if layout is None:
                layout = serial not in leakage_serials and is_softwell_p(registers)
            values = parse_values(registers, layout)
            values["water_scenes"] = has_water_scenes(entry, values, layout)
            values["water_scene"] = None
            if values["water_scenes"]:
                values["water_scene"] = parse_water_scene(entry)
                values.update(parse_scene_settings(entry))
            devices[serial] = JudoDevice(
                serial=serial,
                da=sub.get("da", ""),
                dt=sub.get("dt") or "",
                online=entry.get("status") == "online",
                sw_version=sub.get("sv"),
                hw_version=sub.get("hv"),
                last_update=_parse_local(raw.get("lu")),
                registers=registers,
                values=values,
                scene_settings={
                    key: value
                    for key, value in entry.items()
                    if key.startswith(("waterscene", "hardness_"))
                },
            )
        return devices

    async def get_latest_messages(self) -> dict[str, JudoMessage]:
        """Return the newest message per device serial."""
        data = await self._authed({"command": "get error messages"})
        latest: dict[str, JudoMessage] = {}
        for entry in data.get("data") or []:
            serial = entry.get("serialnumber")
            if not serial or serial in latest:
                continue
            try:
                latest[serial] = _parse_message(entry)
            except AttributeError, TypeError, ValueError:
                _LOGGER.debug("Skipping an unreadable message")
        return latest

    async def write(
        self,
        device: JudoDevice,
        index: int,
        data: str = "",
        extra: Mapping[str, str] | None = None,
    ) -> None:
        """Write a register on the device."""
        await self._authed(
            {
                "command": "write data",
                "serial_number": device.serial,
                "dt": device.dt,
                "index": index,
                "data": data,
                "da": device.da,
                "role": "customer",
                **(extra or {}),
            }
        )

    async def set_scene_setting(
        self, device: JudoDevice, command: str, value: int
    ) -> None:
        """Store a hardness or duration of a water scene in the cloud.

        The app sends the serial number of a hardness as `serialnumber`
        (changeSceneHardness) but of a duration as `serial_number` (its
        knm_config parameters); the cloud rejects a duration sent with
        `serialnumber` with an HTTP error (tested on an i-soft, 2026-12-11).
        """
        serial_key = (
            "serial_number" if command in SCENE_HOURS_COMMANDS else "serialnumber"
        )
        await self._authed(
            {"command": command, serial_key: device.serial, "parameter": str(value)}
        )
