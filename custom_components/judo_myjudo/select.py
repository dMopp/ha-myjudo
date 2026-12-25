"""Select entities for JUDO myjudo."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import datetime
import logging

from homeassistant.components.select import DOMAIN as SELECT_DOMAIN, SelectEntity
from homeassistant.core import CALLBACK_TYPE, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later
from homeassistant.util import dt as dt_util

from .api import (
    CMD_HOLIDAY_MODE,
    CMD_OPEN_VALVE,
    HOLIDAY_LOCK,
    HOLIDAY_OFF,
    HOLIDAY_TO_RAW,
    WATER_SCENES,
    has_holiday_mode,
    water_scene_command,
)
from .const import DOMAIN
from .coordinator import JudoConfigEntry, JudoCoordinator
from .entity import JudoEntity, has_value, setup_entities

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 1

# The JU-Control app sends a water scene a second time after 5 seconds.
SCENE_REPEAT_DELAY = 5
# The app waits this long between selecting a holiday mode and starting it.
HOLIDAY_START_DELAY = 3.5


async def async_setup_entry(
    hass: HomeAssistant,
    entry: JudoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    # Up to 0.6.4 the holiday mode was also offered for models without one
    registry = er.async_get(hass)
    for serial, device in entry.runtime_data.data.items():
        if not has_holiday_mode(device.dt) and (
            entity_id := registry.async_get_entity_id(
                SELECT_DOMAIN, DOMAIN, f"{serial}_holiday_mode"
            )
        ):
            registry.async_remove(entity_id)
    setup_entities(entry, async_add_entities, _entities)


def _entities(coordinator: JudoCoordinator, serial: str) -> Iterator[JudoEntity]:
    if has_holiday_mode(coordinator.data[serial].dt) and has_value(
        coordinator, serial, "holiday_mode"
    ):
        yield JudoHolidaySelect(coordinator, serial, "holiday_mode")
    if coordinator.data[serial].values["water_scenes"]:
        yield JudoWaterSceneSelect(coordinator, serial, "water_scene")


class JudoHolidaySelect(JudoEntity, SelectEntity):
    """Holiday mode of the leakage protection."""

    _attr_options = list(HOLIDAY_TO_RAW)
    value_key = "holiday_mode"
    hold_written = True

    @property
    def current_option(self) -> str | None:
        option: str | None = self._value
        return option

    async def async_select_option(self, option: str) -> None:
        if option != HOLIDAY_LOCK and self.coordinator.needs_open_valve(
            self.serial, self.value_key
        ):
            # The app ends a running holiday mode by opening the valve.
            await self.coordinator.async_write(self.serial, CMD_OPEN_VALVE)
        await self.coordinator.async_write(
            self.serial, CMD_HOLIDAY_MODE, str(HOLIDAY_TO_RAW[option])
        )
        # Before the start: if that fails, the device may still have acted on this
        self._set_optimistic(option)
        if option != HOLIDAY_OFF:
            # The first write only selects the variant, an empty one starts it.
            await asyncio.sleep(HOLIDAY_START_DELAY)
            if self.coordinator.is_held(self.serial, self.value_key):
                await self.coordinator.async_write(self.serial, CMD_HOLIDAY_MODE)
            else:
                # The valve was opened meanwhile
                self.coordinator.set_optimistic(
                    self.serial, self.value_key, HOLIDAY_OFF
                )


class JudoWaterSceneSelect(JudoEntity, SelectEntity):
    """Water scene: started with the hardness and duration set in the JU-Control app."""

    _attr_options = list(WATER_SCENES)
    # Available while the device has water scenes; a scene name the cloud
    # reports but this integration does not know shows as unknown.
    value_key = "water_scenes"
    scene_key = "water_scene"
    _cancel_repeat: CALLBACK_TYPE | None = None

    @property
    def available(self) -> bool:
        return super().available and bool(self.device.values[self.value_key])

    @property
    def current_option(self) -> str | None:
        option: str | None = self.device.values[self.scene_key]
        return option

    async def async_select_option(self, option: str) -> None:
        # A pending repeat of an earlier choice must not override this one
        self._stop_repeat()
        index, data, extra = water_scene_command(
            self.device, option, int(dt_util.utcnow().timestamp())
        )
        await self.coordinator.async_write(self.serial, index, data, extra)
        self.coordinator.set_optimistic(self.serial, self.scene_key, option)

        async def repeat(_now: datetime) -> None:
            self._cancel_repeat = None
            try:
                await self.coordinator.async_write(self.serial, index, data, extra)
            except HomeAssistantError:
                # The first write went through; the repeat is only a safeguard.
                _LOGGER.debug("Repeating water scene %s failed", option)

        self._cancel_repeat = async_call_later(self.hass, SCENE_REPEAT_DELAY, repeat)

    async def async_will_remove_from_hass(self) -> None:
        self._stop_repeat()
        await super().async_will_remove_from_hass()

    def _stop_repeat(self) -> None:
        if self._cancel_repeat is not None:
            self._cancel_repeat()
            self._cancel_repeat = None
