"""Number entities for JUDO myjudo."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass
import math

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
)
from homeassistant.const import (
    EntityCategory,
    UnitOfMass,
    UnitOfTime,
    UnitOfVolume,
    UnitOfVolumeFlowRate,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import (
    CMD_EXTRACTION_QUANTITY,
    CMD_EXTRACTION_TIME,
    CMD_MAX_FLOW,
    CMD_OPEN_VALVE,
    CMD_OUTPUT_HARDNESS,
    CMD_SALT_STOCK,
    CMD_SLEEP_MODE,
    SCENE_HARDNESS_MAX,
    SCENE_HARDNESS_MIN,
    SCENE_HOURS_MAX,
    SCENE_HOURS_MIN,
    WATER_SCENES,
    le_hex,
)
from .const import (
    CONF_SODIUM_INPUT,
    CONF_SODIUM_LIMIT,
    DEFAULT_SODIUM_INPUT,
    DEFAULT_SODIUM_LIMIT,
    DOMAIN,
    SODIUM_PER_DH,
    UNIT_HARDNESS,
)
from .coordinator import JudoConfigEntry, JudoCoordinator
from .entity import JudoEntity, has_value, setup_entities

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class JudoNumberDescription(NumberEntityDescription):
    """Writable register. `write` sends the value, returns nothing."""

    write: Callable[[JudoCoordinator, str, float], Awaitable[None]]
    # Raise the maximum to the raw water hardness, as the JU-Control app does
    # for scene hardnesses.
    max_to_input_hardness: bool = False
    # Keep the written value while the cloud still reports the old one
    hold_written: bool = False


def _register(
    index: int, bits: int, factor: float = 1
) -> Callable[[JudoCoordinator, str, float], Awaitable[None]]:
    async def write(coordinator: JudoCoordinator, serial: str, value: float) -> None:
        await coordinator.async_write(
            serial, index, le_hex(round(value * factor), bits)
        )

    return write


async def _write_sleep_mode(
    coordinator: JudoCoordinator, serial: str, value: float
) -> None:
    hours = int(value)
    if hours == 0:
        # Opening the valve ends the sleep mode. Without an active sleep mode
        # it must not reopen a valve closed by the leakage protection.
        coordinator.check_mode_known(serial, "sleep_mode")
        if coordinator.needs_open_valve(serial, "sleep_mode"):
            await coordinator.async_write(serial, CMD_OPEN_VALVE)
        return
    # First set the duration, then an empty write starts the sleep mode.
    await coordinator.async_write(serial, CMD_SLEEP_MODE, str(hours))
    await coordinator.async_write(serial, CMD_SLEEP_MODE)


def _scene_setting(
    command: str,
) -> Callable[[JudoCoordinator, str, float], Awaitable[None]]:
    async def write(coordinator: JudoCoordinator, serial: str, value: float) -> None:
        await coordinator.async_set_scene_setting(serial, command, int(value))

    return write


async def _write_hardness(
    coordinator: JudoCoordinator, serial: str, value: float
) -> None:
    target = int(value)
    options = coordinator.config_entry.options
    sodium_input = options.get(CONF_SODIUM_INPUT, DEFAULT_SODIUM_INPUT)
    input_hardness = coordinator.data[serial].values.get("input_hardness")
    if sodium_input and input_hardness is None:
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="input_hardness_unknown"
        )
    if sodium_input and input_hardness:
        limit = options.get(CONF_SODIUM_LIMIT, DEFAULT_SODIUM_LIMIT)
        sodium = (input_hardness - target) * SODIUM_PER_DH + sodium_input
        if sodium >= limit:
            minimum = math.ceil(input_hardness - (limit - sodium_input) / SODIUM_PER_DH)
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="sodium_limit",
                translation_placeholders={
                    "sodium": f"{sodium:.1f}",
                    "limit": f"{limit:g}",
                    "minimum": str(minimum),
                },
            )
    # The JU-Control app marks the target hardness as the one of normal
    # operation (js/knm_config.js), which a water scene returns to.
    extra = (
        {"action": "normal"}
        if coordinator.data[serial].values["water_scenes"]
        else None
    )
    await coordinator.async_write(serial, CMD_OUTPUT_HARDNESS, le_hex(target, 8), extra)


NUMBERS: tuple[JudoNumberDescription, ...] = (
    JudoNumberDescription(
        key="output_hardness",
        native_min_value=1,
        native_max_value=30,
        native_step=1,
        native_unit_of_measurement=UNIT_HARDNESS,
        write=_write_hardness,
    ),
    JudoNumberDescription(
        key="salt_stock",
        device_class=NumberDeviceClass.WEIGHT,
        native_min_value=0,
        native_max_value=50,
        native_step=0.5,
        native_unit_of_measurement=UnitOfMass.KILOGRAMS,
        mode=NumberMode.BOX,
        write=_register(CMD_SALT_STOCK, 16, 1000),
    ),
    JudoNumberDescription(
        key="sleep_mode",
        device_class=NumberDeviceClass.DURATION,
        native_min_value=0,
        native_max_value=10,
        native_step=1,
        native_unit_of_measurement=UnitOfTime.HOURS,
        write=_write_sleep_mode,
        hold_written=True,
    ),
    JudoNumberDescription(
        key="max_flow",
        device_class=NumberDeviceClass.VOLUME_FLOW_RATE,
        native_min_value=500,
        native_max_value=5000,
        native_step=500,
        native_unit_of_measurement=UnitOfVolumeFlowRate.LITERS_PER_HOUR,
        entity_category=EntityCategory.CONFIG,
        mode=NumberMode.BOX,
        write=_register(CMD_MAX_FLOW, 16),
    ),
    JudoNumberDescription(
        key="extraction_quantity",
        device_class=NumberDeviceClass.VOLUME,
        native_min_value=100,
        native_max_value=3000,
        native_step=100,
        native_unit_of_measurement=UnitOfVolume.LITERS,
        entity_category=EntityCategory.CONFIG,
        mode=NumberMode.BOX,
        write=_register(CMD_EXTRACTION_QUANTITY, 16),
    ),
    JudoNumberDescription(
        key="extraction_time",
        device_class=NumberDeviceClass.DURATION,
        native_min_value=10,
        native_max_value=600,
        native_step=10,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        entity_category=EntityCategory.CONFIG,
        mode=NumberMode.BOX,
        write=_register(CMD_EXTRACTION_TIME, 16),
    ),
)


# Hardness and duration of each water scene, stored in the cloud like the
# JU-Control app does. The sodium limit of the target hardness is not applied:
# a scene only runs for a few hours, and the app does not check it either.
SCENE_NUMBERS: tuple[JudoNumberDescription, ...] = tuple(
    description
    for name, scene in WATER_SCENES.items()
    if scene.hardness_command is not None and scene.hours_command is not None
    for description in (
        JudoNumberDescription(
            key=f"{name}_hardness",
            native_min_value=SCENE_HARDNESS_MIN,
            native_max_value=SCENE_HARDNESS_MAX,
            native_step=1,
            native_unit_of_measurement=UNIT_HARDNESS,
            entity_category=EntityCategory.CONFIG,
            max_to_input_hardness=True,
            write=_scene_setting(scene.hardness_command),
        ),
        JudoNumberDescription(
            key=f"{name}_duration",
            device_class=NumberDeviceClass.DURATION,
            native_min_value=SCENE_HOURS_MIN,
            native_max_value=SCENE_HOURS_MAX,
            native_step=1,
            native_unit_of_measurement=UnitOfTime.HOURS,
            entity_category=EntityCategory.CONFIG,
            write=_scene_setting(scene.hours_command),
        ),
    )
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: JudoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    setup_entities(entry, async_add_entities, _entities)


def _entities(coordinator: JudoCoordinator, serial: str) -> Iterator[JudoEntity]:
    for desc in (*NUMBERS, *SCENE_NUMBERS):
        if has_value(coordinator, serial, desc.key):
            yield JudoNumber(coordinator, serial, desc)


class JudoNumber(JudoEntity, NumberEntity):
    """Writable setting of the device."""

    entity_description: JudoNumberDescription

    def __init__(
        self,
        coordinator: JudoCoordinator,
        serial: str,
        description: JudoNumberDescription,
    ) -> None:
        super().__init__(coordinator, serial, description.key)
        self.entity_description = description
        self.value_key = description.key
        self.hold_written = description.hold_written

    @property
    def native_value(self) -> float | None:
        value: float | None = self._value
        return value

    @property
    def native_max_value(self) -> float:
        maximum = super().native_max_value
        # Also read while unavailable, when the device may be gone
        device = self.coordinator.data.get(self.serial)
        if self.entity_description.max_to_input_hardness and device is not None:
            input_hardness = device.values.get("input_hardness")
            if input_hardness is not None:
                return max(maximum, int(input_hardness))
        return maximum

    async def async_set_native_value(self, value: float) -> None:
        await self.entity_description.write(self.coordinator, self.serial, value)
        # Polled values are ints for whole numbers; keep the optimistic one alike.
        self._set_optimistic(int(value) if value.is_integer() else value)
