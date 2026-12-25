"""Base entity for JUDO myjudo."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import JudoDevice, can_shut_off
from .const import DOMAIN, MANUFACTURER, MODEL_NAMES
from .coordinator import JudoConfigEntry, JudoCoordinator


class JudoEntity(CoordinatorEntity[JudoCoordinator]):
    """Entity bound to one device of the account."""

    _attr_has_entity_name = True
    # Key in JudoDevice.values; None for entities that do not read a value.
    value_key: str | None = None
    # Whether a written value is kept while the cloud still reports the old one
    hold_written = False

    def __init__(self, coordinator: JudoCoordinator, serial: str, key: str) -> None:
        super().__init__(coordinator)
        self.serial = serial
        self._attr_unique_id = f"{serial}_{key}"
        self._attr_translation_key = key
        device = coordinator.data[serial]
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, serial)},
            manufacturer=MANUFACTURER,
            name=MANUFACTURER,
            model=MODEL_NAMES.get(coordinator.model),
            model_id=device.dt or None,
            serial_number=serial,
            sw_version=device.sw_version,
            hw_version=device.hw_version,
        )

    @property
    def device(self) -> JudoDevice:
        """Only valid while the entity is available."""
        return self.coordinator.data[self.serial]

    @property
    def _value(self) -> Any:
        """Parsed value this entity reads."""
        if self.value_key is None:
            return None
        return self.device.values.get(self.value_key)

    def _set_optimistic(self, value: object) -> None:
        # Only entities with a value key write values
        if self.value_key is not None:
            write = (
                self.coordinator.set_held
                if self.hold_written
                else self.coordinator.set_optimistic
            )
            write(self.serial, self.value_key, value)

    @property
    def available(self) -> bool:
        # A device that is no longer on the account makes its entities unavailable
        device = self.coordinator.data.get(self.serial)
        return (
            super().available
            and device is not None
            and (
                self.value_key is None or device.values.get(self.value_key) is not None
            )
        )


def has_value(coordinator: JudoCoordinator, serial: str, key: str) -> bool:
    """Only create entities for values the device actually reports."""
    return coordinator.data[serial].values.get(key) is not None


def remove_without_shut_off(
    hass: HomeAssistant, entry: JudoConfigEntry, platform: str, key: str
) -> None:
    """Remove an entity of earlier versions from models that cannot shut off."""
    registry = er.async_get(hass)
    for serial, device in entry.runtime_data.data.items():
        if not can_shut_off(device.dt) and (
            entity_id := registry.async_get_entity_id(
                platform, DOMAIN, f"{serial}_{key}"
            )
        ):
            registry.async_remove(entity_id)


def setup_entities(
    entry: JudoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
    build: Callable[[JudoCoordinator, str], Iterable[JudoEntity]],
) -> None:
    """Add the entities of all devices, now and when later polls report more.

    `build` gives the entities of one device for the values it reports.
    """
    coordinator = entry.runtime_data
    added: set[str | None] = set()
    data: dict[str, JudoDevice] | None = None

    @callback
    def add_new() -> None:
        nonlocal data
        # Only look at new polls: written values say nothing about the device
        if data is coordinator.data:
            return
        data = coordinator.data
        new = [
            entity
            for serial in data
            for entity in build(coordinator, serial)
            if entity.unique_id not in added
        ]
        if new:
            added.update(entity.unique_id for entity in new)
            async_add_entities(new)

    add_new()
    entry.async_on_unload(coordinator.async_add_listener(add_new))
