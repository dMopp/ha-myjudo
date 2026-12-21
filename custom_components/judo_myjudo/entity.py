"""Base entity for JUDO myjudo."""

from __future__ import annotations

from typing import Any

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import JudoDevice
from .const import DOMAIN, MANUFACTURER, MODEL_NAMES
from .coordinator import JudoCoordinator


class JudoEntity(CoordinatorEntity[JudoCoordinator]):
    """Entity bound to one device of the account."""

    _attr_has_entity_name = True
    # Key in JudoDevice.values; None for entities that do not read a value.
    value_key: str | None = None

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
            self.coordinator.set_optimistic(self.serial, self.value_key, value)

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
