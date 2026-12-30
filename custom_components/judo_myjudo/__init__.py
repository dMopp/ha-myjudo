"""The JUDO myjudo integration."""

from __future__ import annotations

from homeassistant.const import (
    CONF_PASSWORD,
    CONF_SCAN_INTERVAL,
    CONF_USERNAME,
    Platform,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import DeviceEntry
from homeassistant.helpers.typing import ConfigType

from .api import JudoClient
from .const import (
    CONF_MODEL,
    CONF_SOFTWELL_P,
    DOMAIN,
    MODEL_AUTO,
    MODEL_SOFTWELL_P,
)
from .coordinator import JudoConfigEntry, JudoCoordinator
from .services import async_setup_services

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.VALVE,
]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up the actions of JUDO myjudo."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: JudoConfigEntry) -> bool:
    """Set up JUDO myjudo from a config entry."""
    client = JudoClient(
        async_get_clientsession(hass),
        entry.data[CONF_USERNAME],
        entry.data[CONF_PASSWORD],
    )
    coordinator = JudoCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_migrate_entry(hass: HomeAssistant, entry: JudoConfigEntry) -> bool:
    """Migrate old config entries."""
    if entry.version > 1:
        return False
    if entry.minor_version < 2:
        # 1.2: the SOFTwell P checkbox became a model selection
        options = dict(entry.options)
        softwell_p = options.pop(CONF_SOFTWELL_P, False)
        options[CONF_MODEL] = MODEL_SOFTWELL_P if softwell_p else MODEL_AUTO
        hass.config_entries.async_update_entry(entry, options=options, minor_version=2)
    if entry.minor_version < 3:
        # 1.3: the polling interval is no longer an option
        options = dict(entry.options)
        options.pop(CONF_SCAN_INTERVAL, None)
        hass.config_entries.async_update_entry(entry, options=options, minor_version=3)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: JudoConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: JudoConfigEntry, device_entry: DeviceEntry
) -> bool:
    """Allow deleting devices the cloud no longer reports.

    They are not deleted automatically: an incomplete answer can lack a device.
    """
    return not any(
        domain == DOMAIN and serial in entry.runtime_data.data
        for domain, serial in device_entry.identifiers
    )
