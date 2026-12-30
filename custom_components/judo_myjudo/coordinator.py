"""Data update coordinator for JUDO myjudo."""

from __future__ import annotations

from collections.abc import Awaitable, Mapping
from datetime import datetime, timedelta
import logging

from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey

from .api import (
    CMD_OPEN_VALVE,
    HOLIDAY_LOCK,
    HOLIDAY_OFF,
    JudoAuthError,
    JudoClient,
    JudoDevice,
    JudoError,
    JudoServerError,
    is_softwell_p,
)
from .const import CONF_MODEL, DOMAIN, MODEL_AUTO, MODEL_SOFTWELL_P, SCAN_INTERVAL

_LOGGER = logging.getLogger(__name__)

type JudoConfigEntry = ConfigEntry[JudoCoordinator]

# The cloud also rejects valid logins while JUDO maintains its servers
# (e.g. 2026-11-06 to 2026-11-09). Only ask for a new password once logins
# have been rejected for this long; until then keep retrying.
AUTH_GRACE = timedelta(hours=1)
# Pause after a rejected login, in seconds; every further poll would log in again.
AUTH_RETRY_AFTER = 300
# The cloud reports a written value only after the device's next message, about a
# minute later. Until then its answers still hold the old value.
HOLD_TIME = timedelta(seconds=90)
# First rejected login per config entry. Kept in hass.data so it survives the
# setup retries, which create a new coordinator each time.
AUTH_FAILED_SINCE: HassKey[dict[str, datetime]] = HassKey(f"{DOMAIN}_auth_failed_since")


def _error_key(err: JudoError) -> str:
    """Translation key for a cloud error; the details only go to the debug log."""
    if isinstance(err, JudoAuthError):
        return "login_rejected"
    if isinstance(err, JudoServerError):
        return "server_error"
    return "cannot_connect"


def _is_ended_by_valve(key: str, value: object) -> bool:
    """Whether this is a running sleep or holiday mode, which opening the valve ends."""
    return value not in (None, HOLIDAY_OFF) if key == "holiday_mode" else bool(value)


class JudoCoordinator(DataUpdateCoordinator[dict[str, JudoDevice]]):
    """Polls the JU-Control cloud for all devices of the account."""

    config_entry: JudoConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: JudoConfigEntry, client: JudoClient
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=SCAN_INTERVAL,
        )
        self.client = client
        # Written values by serial and key, and until when they are shown
        self._held: dict[tuple[str, str], tuple[object, datetime]] = {}
        # Until when a mode that opening the valve ends may still be running
        self._active_until: dict[tuple[str, str], datetime] = {}
        # Devices whose valve something other than the holiday lock closed, such
        # as an alarm. Changing the holiday mode must not reopen it.
        self._keep_closed: set[str] = set()
        # Until when a valve reported closed can come from a holiday lock just
        # written, or be the state before the valve was opened
        self._closed_until: dict[str, datetime] = {}
        # Devices that reported leakage protection data before. An answer can
        # lack it, which must not switch them to the SOFTwell P layout. After a
        # restart, their sleep mode entity tells.
        self._leakage_serials = {
            entity.unique_id.removesuffix("_sleep_mode")
            for entity in er.async_entries_for_config_entry(
                er.async_get(hass), entry.entry_id
            )
            if entity.unique_id.endswith("_sleep_mode")
        }

    @property
    def model(self) -> str:
        model: str = self.config_entry.options.get(CONF_MODEL, MODEL_AUTO)
        return model

    @property
    def softwell_p(self) -> bool | None:
        """Register layout to use; None lets the client detect it."""
        if self.model == MODEL_AUTO:
            return None
        return self.model == MODEL_SOFTWELL_P

    async def _async_update_data(self) -> dict[str, JudoDevice]:
        try:
            devices = await self.client.get_devices(
                self.softwell_p, self._leakage_serials
            )
        except JudoAuthError as err:
            self._handle_auth_failure()
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="auth_failed",
                retry_after=AUTH_RETRY_AFTER,
            ) from err
        except JudoError as err:
            _LOGGER.debug("Update failed: %s", err)
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key=_error_key(err)
            ) from err
        self._handle_auth_success()

        # The message log is a nice-to-have; keep the last known message if it fails.
        try:
            messages = await self.client.get_latest_messages()
        except JudoError as err:
            _LOGGER.debug("Could not fetch message log: %s", err)
            messages = {
                serial: dev.message
                for serial, dev in (self.data or {}).items()
                if dev.message
            }
        for serial, device in devices.items():
            device.message = messages.get(serial)
            if not is_softwell_p(device.registers):
                self._leakage_serials.add(serial)
            self._check_valve(serial, device)
        self._apply_held(devices)
        return devices

    def _check_valve(self, serial: str, device: JudoDevice) -> None:
        """Remember a valve that something other than the holiday lock closed."""
        closed = device.values.get("valve_closed")
        if closed is None:
            return
        until = self._closed_until.get(serial)
        if not closed:
            self._keep_closed.discard(serial)
        elif device.values.get("holiday_mode") != HOLIDAY_LOCK and (
            until is None or dt_util.utcnow() >= until
        ):
            self._keep_closed.add(serial)

    def _apply_held(self, devices: dict[str, JudoDevice]) -> None:
        """Keep showing written values until HOLD_TIME is over."""
        now = dt_util.utcnow()
        for (serial, key), (value, until) in list(self._held.items()):
            if now >= until:
                del self._held[serial, key]
            elif device := devices.get(serial):
                if _is_ended_by_valve(key, device.values.get(key)):
                    self._active_until[serial, key] = now + HOLD_TIME
                device.values[key] = value

    def _handle_auth_failure(self) -> None:
        """Ask for a new password once logins failed for longer than AUTH_GRACE."""
        failed_since = self.hass.data.setdefault(AUTH_FAILED_SINCE, {})
        entry_id = self.config_entry.entry_id
        now = dt_util.utcnow()
        first = failed_since.setdefault(entry_id, now)
        if now - first >= AUTH_GRACE:
            self.config_entry.async_start_reauth(self.hass)
        else:
            _LOGGER.debug("Login rejected since %s, retrying", first)

    def _handle_auth_success(self) -> None:
        """Forget earlier rejected logins and drop a pending password prompt."""
        failed_since = self.hass.data.get(AUTH_FAILED_SINCE)
        if (
            not failed_since
            or failed_since.pop(self.config_entry.entry_id, None) is None
        ):
            return
        for flow in list(
            self.config_entry.async_get_active_flows(self.hass, {SOURCE_REAUTH})
        ):
            self.hass.config_entries.flow.async_abort(flow["flow_id"])

    async def async_write(
        self,
        serial: str,
        index: int,
        data: str = "",
        extra: Mapping[str, str] | None = None,
    ) -> None:
        """Write a register and raise a user-facing error on failure."""
        device = self.device(serial)
        await self._async_command(
            self.client.write(device, index, data, extra), f"register {index}"
        )
        if index == CMD_OPEN_VALVE:
            self._keep_closed.discard(serial)
            if device.values.get("valve_closed"):
                self._closed_until[serial] = dt_util.utcnow() + HOLD_TIME
            # Opening the valve ends the sleep mode and the holiday mode
            for (held_serial, key), (value, _until) in list(self._held.items()):
                if held_serial == serial and _is_ended_by_valve(key, value):
                    del self._held[held_serial, key]

    async def async_set_scene_setting(
        self, serial: str, command: str, value: int
    ) -> None:
        """Store a water scene setting and raise a user-facing error on failure."""
        device = self.device(serial)
        await self._async_command(
            self.client.set_scene_setting(device, command, value), command
        )

    async def _async_command(self, request: Awaitable[None], what: str) -> None:
        try:
            await request
        except JudoError as err:
            _LOGGER.debug("Writing %s failed: %s", what, err)
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key=_error_key(err)
            ) from err

    def device(self, serial: str) -> JudoDevice:
        """Device of the last poll, or a user-facing error if it is gone."""
        device = self.data.get(serial) if self.data else None
        if device is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="device_not_found",
                translation_placeholders={"serial": serial},
            )
        return device

    def set_optimistic(self, serial: str, key: str, value: object) -> None:
        """Show a written value right away; the next poll confirms it."""
        device = self.data.get(serial) if self.data else None
        if device is None:
            return
        device.values[key] = value
        self.async_update_listeners()

    def set_held(self, serial: str, key: str, value: object) -> None:
        """Like set_optimistic, but keep the value while the cloud lags behind."""
        until = dt_util.utcnow() + HOLD_TIME
        if _is_ended_by_valve(key, value) or self.needs_open_valve(serial, key):
            self._active_until[serial, key] = until
        if value == HOLIDAY_LOCK:
            self._closed_until[serial] = until
        self._held[serial, key] = (value, until)
        self.set_optimistic(serial, key, value)

    def is_held(self, serial: str, key: str) -> bool:
        """Whether a written value still applies; opening the valve ends modes."""
        return (serial, key) in self._held

    def check_mode_known(self, serial: str, key: str) -> None:
        """Refuse to end a mode while the cloud does not report whether it runs."""
        if self.device(serial).values.get(key) is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="mode_unknown"
            )

    def needs_open_valve(self, serial: str, key: str) -> bool:
        """Whether ending this mode has to open the valve.

        Also true shortly after the mode ended: the device may not have
        followed yet. Later it must not reopen a valve closed by an alarm.
        """
        value = self.device(serial).values.get(key)
        if (
            key == "holiday_mode"
            and value != HOLIDAY_LOCK
            and serial in self._keep_closed
        ):
            return False
        if _is_ended_by_valve(key, value):
            return True
        until = self._active_until.get((serial, key))
        return until is not None and dt_util.utcnow() < until
