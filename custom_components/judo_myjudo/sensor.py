"""Sensors for JUDO myjudo."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorExtraStoredData,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfTime,
    UnitOfVolume,
    UnitOfVolumeFlowRate,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .api import JudoDevice
from .const import MESSAGE_CODES, UNIT_HARDNESS
from .coordinator import JudoConfigEntry, JudoCoordinator
from .entity import JudoEntity, has_value, setup_entities

PARALLEL_UPDATES = 0


def _water(key: str) -> SensorEntityDescription:
    return SensorEntityDescription(
        key=key,
        device_class=SensorDeviceClass.WATER,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfVolume.LITERS,
        suggested_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
        suggested_display_precision=3,
    )


SENSORS: tuple[SensorEntityDescription, ...] = (
    _water("total_water"),
    _water("soft_water"),
    _water("hard_water"),
    SensorEntityDescription(
        key="water_flow",
        device_class=SensorDeviceClass.VOLUME_FLOW_RATE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfVolumeFlowRate.LITERS_PER_HOUR,
    ),
    SensorEntityDescription(
        key="input_hardness", native_unit_of_measurement=UNIT_HARDNESS
    ),
    SensorEntityDescription(
        key="salt_range",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.DAYS,
    ),
    SensorEntityDescription(
        key="next_service",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.DAYS,
    ),
    SensorEntityDescription(
        key="regeneration_count", state_class=SensorStateClass.TOTAL_INCREASING
    ),
    SensorEntityDescription(
        key="battery",
        device_class=SensorDeviceClass.BATTERY,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)


@dataclass(frozen=True, kw_only=True)
class JudoTimestampDescription(SensorEntityDescription):
    """Timestamp taken from the device data."""

    value_fn: Callable[[JudoDevice], datetime | None]
    device_class: SensorDeviceClass = SensorDeviceClass.TIMESTAMP
    entity_category: EntityCategory = EntityCategory.DIAGNOSTIC


TIMESTAMPS: tuple[JudoTimestampDescription, ...] = (
    JudoTimestampDescription(
        key="last_message_time",
        value_fn=lambda d: d.message.timestamp if d.message else None,
    ),
    # Changes with every message of the device, about once a minute
    JudoTimestampDescription(
        key="last_update",
        value_fn=lambda d: d.last_update,
        entity_registry_enabled_default=False,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: JudoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    setup_entities(entry, async_add_entities, _entities)


def _entities(coordinator: JudoCoordinator, serial: str) -> Iterator[JudoEntity]:
    for desc in SENSORS:
        if has_value(coordinator, serial, desc.key):
            sensor = JudoHardWaterSensor if desc.key == "hard_water" else JudoSensor
            yield sensor(coordinator, serial, desc)
    yield JudoMessageSensor(coordinator, serial, "last_message")
    for timestamp in TIMESTAMPS:
        yield JudoTimestampSensor(coordinator, serial, timestamp)
    if has_value(coordinator, serial, "regeneration_count"):
        yield JudoLastRegenerationSensor(coordinator, serial, "last_regeneration")


class JudoSensor(JudoEntity, SensorEntity):
    """Plain value sensor."""

    entity_description: SensorEntityDescription

    def __init__(
        self,
        coordinator: JudoCoordinator,
        serial: str,
        description: SensorEntityDescription,
    ) -> None:
        super().__init__(coordinator, serial, description.key)
        self.entity_description = description
        self.value_key = description.key

    @property
    def native_value(self) -> Any:
        return self._value


class JudoTrackedSensor(JudoEntity, RestoreSensor):
    """Sensor computed from one poll to the next, kept across restarts."""

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        await self._async_restore()
        self._track_device()

    async def _async_restore(self) -> None:
        raise NotImplementedError

    def _track(self, values: dict[str, Any]) -> None:
        raise NotImplementedError

    def _track_device(self) -> None:
        if self.serial in self.coordinator.data:
            self._track(self.device.values)

    @callback
    def _handle_coordinator_update(self) -> None:
        self._track_device()
        super()._handle_coordinator_update()


@dataclass
class JudoHardWaterStoredData(SensorExtraStoredData):
    """Last hard water value plus the total water it was computed from."""

    total_water: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {**super().as_dict(), "total_water": self.total_water}


class JudoHardWaterSensor(JudoTrackedSensor, JudoSensor):
    """Hard water that never drops between two polls, even across restarts.

    Hard water is total minus soft water, and the device does not always
    update both counters at the same time: soft water can already count a
    litre that total water has not yet. The difference then drops by a litre
    for one poll, which the statistics would take for a meter reset. Keep the
    last value unless total water dropped too, i.e. the device's counters were
    really reset. The last values are restored after a restart.
    """

    _attr_native_value: int | None = None

    def __init__(
        self,
        coordinator: JudoCoordinator,
        serial: str,
        description: SensorEntityDescription,
    ) -> None:
        super().__init__(coordinator, serial, description)
        self._last_hard: int | None = None
        self._last_total: int | None = None

    async def _async_restore(self) -> None:
        if (extra := await self.async_get_last_extra_data()) is not None:
            data = extra.as_dict()
            hard = data.get("native_value")
            total = data.get("total_water")
            if (
                data.get("native_unit_of_measurement") == UnitOfVolume.LITERS
                and isinstance(hard, int)
                and isinstance(total, int)
            ):
                self._last_hard = hard
                self._last_total = total

    def _track(self, values: dict[str, Any]) -> None:
        hard = values.get("hard_water")
        total = values.get("total_water")
        if hard is None or total is None:
            self._attr_native_value = hard
            return
        if (
            self._last_hard is not None
            and self._last_total is not None
            and hard < self._last_hard
            and total >= self._last_total
        ):
            hard = self._last_hard
        self._last_hard = hard
        self._last_total = total
        self._attr_native_value = hard

    @property
    def native_value(self) -> int | None:
        return self._attr_native_value

    @property
    def extra_restore_state_data(self) -> JudoHardWaterStoredData:
        return JudoHardWaterStoredData(
            self._last_hard, UnitOfVolume.LITERS, self._last_total
        )


class JudoTimestampSensor(JudoEntity, SensorEntity):
    """Timestamp taken from the device data."""

    entity_description: JudoTimestampDescription

    def __init__(
        self,
        coordinator: JudoCoordinator,
        serial: str,
        description: JudoTimestampDescription,
    ) -> None:
        super().__init__(coordinator, serial, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> datetime | None:
        return self.entity_description.value_fn(self.device)


class JudoMessageSensor(JudoEntity, SensorEntity):
    """Latest entry of the device message log."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = MESSAGE_CODES

    @property
    def native_value(self) -> str | None:
        msg = self.device.message
        if msg is None:
            return None
        code = f"{msg.msg_type}_{msg.code}"
        # The attributes keep type and code of messages without a text
        return code if code in MESSAGE_CODES else "other"

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        msg = self.device.message
        if msg is None:
            return None
        return {"msg_type": msg.msg_type, "code": msg.code, "message_id": msg.id}


class JudoLastRegenerationSensor(JudoTrackedSensor):
    """When the regeneration counter last went up.

    The cloud does not report this, so it is tracked locally and survives
    restarts. It stays empty until the first regeneration after setup.
    """

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    value_key = "regeneration_count"

    def __init__(self, coordinator: JudoCoordinator, serial: str, key: str) -> None:
        super().__init__(coordinator, serial, key)
        self._last_count: int | None = None

    async def _async_restore(self) -> None:
        if (last_state := await self.async_get_last_state()) is not None:
            self._last_count = last_state.attributes.get("regeneration_count")
        if (last := await self.async_get_last_sensor_data()) is not None and isinstance(
            last.native_value, datetime
        ):
            self._attr_native_value = last.native_value

    def _track(self, values: dict[str, Any]) -> None:
        count = values.get("regeneration_count")
        if count is None:
            return
        if self._last_count is not None and count > self._last_count:
            self._attr_native_value = dt_util.utcnow()
        self._last_count = count

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"regeneration_count": self._last_count}
