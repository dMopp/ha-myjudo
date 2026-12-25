"""Buttons for JUDO myjudo."""

from __future__ import annotations

from collections.abc import Iterator

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import CMD_START_REGENERATION
from .coordinator import JudoConfigEntry, JudoCoordinator
from .entity import JudoEntity, setup_entities

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: JudoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    setup_entities(entry, async_add_entities, _entities)


def _entities(coordinator: JudoCoordinator, serial: str) -> Iterator[JudoEntity]:
    yield JudoRegenerationButton(coordinator, serial, "start_regeneration")


class JudoRegenerationButton(JudoEntity, ButtonEntity):
    """Start a regeneration."""

    async def async_press(self) -> None:
        await self.coordinator.async_write(self.serial, CMD_START_REGENERATION)
        self.coordinator.set_optimistic(self.serial, "regeneration_running", True)
