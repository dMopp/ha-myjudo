"""Client for the JUDO JU-Control cloud.

Written for devices with JUDO's older connectivity module, which report to this
cloud. The JU-Control app and its web version (https://www.ju-control.app) talk
to the interface at www.myjudo.eu/interface/ (server "knm" in config/config.js
and js/connection.js of the web app). It is not officially documented; see
docs/API.md for everything known about it. Register indices and byte offsets
were taken from the community project "getjudo" by ShapeLabs
(https://github.com/www-ShapeLabs-de/Judo-i-soft-save-plus-to-mqtt-bridge),
checked against the decoder of the JU-Control web app and verified against a
live i-soft safe device.
"""

from __future__ import annotations

from collections.abc import Mapping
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


@dataclass(frozen=True)
class WaterScene:
    """How the JU-Control app starts a water scene (js/knm_config.js)."""

    index: int
    action: str
    hardness_key: str
    default_hardness: int | None
    hours_key: str | None


WATER_SCENES: dict[str, WaterScene] = {
    SCENE_NORMAL: WaterScene(201, "normal", "waterscene_normal", None, None),
    "shower": WaterScene(202, "shower", "hardness_shower", 4, "waterscene_time"),
    "watering": WaterScene(
        203, "watering", "hardness_watering", 10, "waterscene_time_garden"
    ),
    "heater_filling": WaterScene(
        204, "heaterfilling", "hardness_heater", 1, "waterscene_time_heater"
    ),
    "washing": WaterScene(
        205, "washing", "hardness_washing", 1, "waterscene_time_washing"
    ),
}
SCENE_FROM_ACTION = {scene.action: name for name, scene in WATER_SCENES.items()}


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


def _parse_local(value: str | None, fmt: str) -> datetime | None:
    if not value:
        return None
    try:
        # fmt may carry %z; naive results get JUDO_TZ below
        dt = datetime.strptime(value, fmt)  # noqa: DTZ007
        if dt.tzinfo is not None:
            return dt
        return dt.replace(tzinfo=JUDO_TZ)
    except ValueError:
        return None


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
    if isinstance(value, bool):
        return None
    try:
        number = int(value)
    except TypeError, ValueError:
        # The cloud sends null or "" for settings never made
        return None
    return number if 0 <= number <= 0xFF else None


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
    hardness = _setting(device.scene_settings, spec.hardness_key)
    if hardness is None:
        hardness = spec.default_hardness or device.values["output_hardness"]
    extra = {"action": spec.action, "sleeptime": "", "disable_time": ""}
    if spec.hours_key is not None:
        hours = _setting(device.scene_settings, spec.hours_key)
        if hours is None:
            hours = SCENE_DEFAULT_HOURS
        extra["sleeptime"] = str(hours)
        extra["disable_time"] = str(now + hours * 3600)
    data = f"{hardness:x}" if scene == SCENE_NORMAL else str(hardness)
    return spec.index, data, extra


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
        except (aiohttp.ClientError, TimeoutError) as err:
            raise JudoConnectionError(
                f"Request failed: {err.__class__.__name__}"
            ) from err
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

    async def get_devices(self, softwell_p: bool | None) -> dict[str, JudoDevice]:
        """Fetch all devices of the account.

        softwell_p selects the register layout; None detects it per device.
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
            layout = is_softwell_p(registers) if softwell_p is None else softwell_p
            values = parse_values(registers, layout)
            values["water_scenes"] = has_water_scenes(entry, values, layout)
            values["water_scene"] = (
                parse_water_scene(entry) if values["water_scenes"] else None
            )
            devices[serial] = JudoDevice(
                serial=serial,
                da=sub.get("da", ""),
                dt=sub.get("dt", ""),
                online=entry.get("status") == "online",
                sw_version=sub.get("sv"),
                hw_version=sub.get("hv"),
                last_update=_parse_local(raw.get("lu"), "%Y-%m-%d %H:%M:%S"),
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
            ts = entry.get("ts_sort") or ""
            latest[serial] = JudoMessage(
                id=int(entry.get("id", 0)),
                msg_type=str(entry.get("type", "")),
                code=str(entry.get("error", "")),
                timestamp=_parse_local(ts.split(".")[0], "%Y-%m-%d %H:%M:%S"),
            )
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
