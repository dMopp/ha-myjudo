"""Leakage protection valve for JUDO myjudo."""

from __future__ import annotations

from collections.abc import Iterator

from homeassistant.components.valve import (
    ValveDeviceClass,
    ValveEntity,
    ValveEntityFeature,
)
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import CMD_CLOSE_VALVE, CMD_OPEN_VALVE, can_shut_off
from .coordinator import JudoConfigEntry, JudoCoordinator
from .entity import (
    JudoEntity,
    has_value,
    remove_without_shut_off,
    setup_entities,
)

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: JudoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    # Up to 0.7.0 the valve was also offered for models without one
    remove_without_shut_off(hass, entry, Platform.VALVE, "valve")
    setup_entities(entry, async_add_entities, _entities)


def _entities(coordinator: JudoCoordinator, serial: str) -> Iterator[JudoEntity]:
    if can_shut_off(coordinator.data[serial].dt) and has_value(
        coordinator, serial, "valve_closed"
    ):
        yield JudoValve(coordinator, serial, "valve")


class JudoValve(JudoEntity, ValveEntity):
    """Main water valve of the leakage protection."""

    _attr_device_class = ValveDeviceClass.WATER
    _attr_supported_features = ValveEntityFeature.OPEN | ValveEntityFeature.CLOSE
    _attr_reports_position = False
    value_key = "valve_closed"

    @property
    def is_closed(self) -> bool | None:
        value: bool | None = self._value
        return value

    async def async_open_valve(self) -> None:
        await self.coordinator.async_write(self.serial, CMD_OPEN_VALVE)
        self._set_optimistic(False)

    async def async_close_valve(self) -> None:
        await self.coordinator.async_write(self.serial, CMD_CLOSE_VALVE)
        self._set_optimistic(True)
