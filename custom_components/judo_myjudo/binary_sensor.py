"""Binary sensors for JUDO myjudo."""

from __future__ import annotations

from collections.abc import Iterator

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import JudoConfigEntry, JudoCoordinator
from .entity import JudoEntity, has_value, setup_entities

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: JudoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    setup_entities(entry, async_add_entities, _entities)


def _entities(coordinator: JudoCoordinator, serial: str) -> Iterator[JudoEntity]:
    yield JudoOnlineSensor(coordinator, serial, "online")
    if has_value(coordinator, serial, "regeneration_running"):
        yield JudoRegenerationSensor(coordinator, serial, "regeneration_running")


class JudoOnlineSensor(JudoEntity, BinarySensorEntity):
    """Whether the device is connected to the cloud."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def is_on(self) -> bool:
        return self.device.online


class JudoRegenerationSensor(JudoEntity, BinarySensorEntity):
    """Regeneration in progress."""

    _attr_device_class = BinarySensorDeviceClass.RUNNING
    value_key = "regeneration_running"

    @property
    def is_on(self) -> bool | None:
        value: bool | None = self._value
        return value
