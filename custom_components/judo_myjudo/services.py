"""Actions for JUDO myjudo."""

from __future__ import annotations

from enum import StrEnum

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv, device_registry as dr
import voluptuous as vol

from .api import (
    CMD_SALT_STOCK,
    SALT_CONTAINER_KG,
    JudoDevice,
    le_hex,
    salt_container_kg,
)
from .const import DOMAIN
from .coordinator import JudoConfigEntry


class JudoService(StrEnum):
    """Actions of the integration."""

    REFILL_SALT = "refill_salt"


class JudoServiceArgument(StrEnum):
    """Fields of the actions."""

    AMOUNT = "amount"


# The JU-Control app offers refills of 5 to 50 kg in steps of 5 kg
SALT_REFILL_STEP_KG = 5
REFILL_AMOUNTS = range(
    SALT_REFILL_STEP_KG, SALT_CONTAINER_KG + SALT_REFILL_STEP_KG, SALT_REFILL_STEP_KG
)

REFILL_SALT_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_DEVICE_ID): cv.string,
        # .value: voluptuous 0.15 (HA 2026.3) does not take enum members as keys
        vol.Required(JudoServiceArgument.AMOUNT.value): vol.All(
            vol.Coerce(float), vol.In(REFILL_AMOUNTS)
        ),
    }
)


def _get_device(
    hass: HomeAssistant, device_id: str
) -> tuple[JudoConfigEntry, JudoDevice]:
    """Loaded config entry and polled data of a device of this integration."""
    device = dr.async_get(hass).async_get(device_id)
    serial = next(
        (
            identifier
            for domain, identifier in (device.identifiers if device else ())
            if domain == DOMAIN
        ),
        None,
    )
    entries: list[JudoConfigEntry] = [
        entry
        for entry_id in (device.config_entries if device else ())
        if (entry := hass.config_entries.async_get_entry(entry_id))
        and entry.domain == DOMAIN
    ]
    if serial is None or not entries:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="invalid_device"
        )
    loaded = [entry for entry in entries if entry.state is ConfigEntryState.LOADED]
    if not loaded:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="entry_not_loaded"
        )
    # A device shared with several accounts belongs to one entry per account
    for entry in loaded:
        if (data := entry.runtime_data.data.get(serial)) is not None:
            return entry, data
    raise HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key="device_not_found",
        translation_placeholders={"serial": serial},
    )


async def _async_refill_salt(call: ServiceCall) -> None:
    """Add the refilled salt to the salt supply.

    Calculated like the JU-Control app (js/knm_config.js, "salz_nachfuellen"):
    the supply in whole kg (rounded down) plus the amount. A container already
    holding more than its size minus 5 kg (45 of 50 kg) is full. An amount
    that does not fit is refused like in the app, naming the largest amount in
    5 kg steps that fits; the app counts that down from the size minus 5 kg
    and so offers 20 kg instead of 25 kg for an empty 25 kg container.
    """
    entry, device = _get_device(call.hass, call.data[ATTR_DEVICE_ID])
    if (stock := device.values.get("salt_stock")) is None:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="salt_stock_unknown"
        )
    stock_kg = int(stock)
    amount = int(call.data[JudoServiceArgument.AMOUNT])
    capacity = salt_container_kg(device.dt)
    if stock_kg > capacity - SALT_REFILL_STEP_KG:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="salt_container_full",
            translation_placeholders={"stock": str(stock_kg)},
        )
    if stock_kg + amount > capacity:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="salt_refill_too_much",
            translation_placeholders={
                "capacity": str(capacity),
                "stock": str(stock_kg),
                "amount": str(
                    (capacity - stock_kg) // SALT_REFILL_STEP_KG * SALT_REFILL_STEP_KG
                ),
            },
        )
    total = stock_kg + amount
    coordinator = entry.runtime_data
    await coordinator.async_write(
        device.serial, CMD_SALT_STOCK, le_hex(total * 1000, 16)
    )
    coordinator.set_optimistic(device.serial, "salt_stock", total)


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions of the integration."""
    hass.services.async_register(
        DOMAIN, JudoService.REFILL_SALT, _async_refill_salt, schema=REFILL_SALT_SCHEMA
    )
