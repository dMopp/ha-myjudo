"""Tests for the actions."""

from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_DEVICE_ID
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker
import voluptuous as vol

from custom_components.judo_myjudo.api import le_hex
from custom_components.judo_myjudo.const import DOMAIN

from .conftest import SERIAL, mock_cloud, writes

SALT_STOCK = "salt_stock"


@pytest.fixture
def device_data(
    device_data: dict[str, Any], request: pytest.FixtureRequest
) -> dict[str, Any]:
    """Device data with the salt supply (g) and device type of `request.param`."""
    grams, dt = getattr(request, "param", (20500, "0x32"))
    sub = device_data["data"][0]["data"][0]
    sub["dt"] = dt
    if grams is None:
        del sub["data"]["94"]
    else:
        sub["data"]["94"]["data"] = f"{le_hex(grams, 16)}CD00"
    return device_data


def device_id(hass: HomeAssistant) -> str:
    # async_get_device is deprecated in newer Home Assistant versions,
    # async_get_devices is missing in the oldest supported one
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    (device,) = (
        device
        for device in dr.async_entries_for_config_entry(
            dr.async_get(hass), entry.entry_id
        )
        if (DOMAIN, SERIAL) in device.identifiers
    )
    return device.id


def salt_stock(hass: HomeAssistant) -> str:
    eid = er.async_get(hass).async_get_entity_id(
        "number", DOMAIN, f"{SERIAL}_{SALT_STOCK}"
    )
    assert eid
    state = hass.states.get(eid)
    assert state
    return state.state


async def refill(hass: HomeAssistant, device: str, amount: float) -> None:
    await hass.services.async_call(
        DOMAIN,
        "refill_salt",
        {ATTR_DEVICE_ID: device, "amount": amount},
        blocking=True,
    )


@pytest.mark.parametrize(
    ("device_data", "amount", "written", "shown"),
    [
        pytest.param((20500, "0x32"), 25, 45000, "45", id="rounds_supply_down"),
        pytest.param((45999, "0x32"), 5, 50000, "50", id="up_to_50_kg"),
        pytest.param((0, "0x32"), 50, 50000, "50", id="empty_container"),
        pytest.param((20000, "0x43"), 5, 25000, "25", id="i_soft_k_up_to_25_kg"),
        pytest.param((0, "0X67"), 25, 25000, "25", id="i_soft_k_safe_plus"),
    ],
    indirect=["device_data"],
)
@pytest.mark.usefixtures("setup_integration")
async def test_refill_salt(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    amount: int,
    written: int,
    shown: str,
) -> None:
    """The amount is added to the supply in whole kg, as the JU-Control app does."""
    await refill(hass, device_id(hass), amount)
    assert writes(aioclient_mock) == [("94", le_hex(written, 16))]
    assert salt_stock(hass) == shown


@pytest.mark.parametrize(
    ("device_data", "amount", "key", "placeholders"),
    [
        pytest.param(
            (46000, "0x32"),
            5,
            "salt_container_full",
            {"stock": "46"},
            id="full",
        ),
        pytest.param(
            (20500, "0x32"),
            35,
            "salt_refill_too_much",
            {"capacity": "50", "stock": "20", "amount": "30"},
            id="too_much",
        ),
        pytest.param(
            (45000, "0x32"),
            10,
            "salt_refill_too_much",
            {"capacity": "50", "stock": "45", "amount": "5"},
            id="almost_full",
        ),
        pytest.param(
            (21000, "0x43"),
            5,
            "salt_container_full",
            {"stock": "21"},
            id="i_soft_k_full",
        ),
        pytest.param(
            (0, "0x43"),
            30,
            "salt_refill_too_much",
            {"capacity": "25", "stock": "0", "amount": "25"},
            id="i_soft_k_too_much",
        ),
        pytest.param(
            (0, "0x67"),
            30,
            "salt_refill_too_much",
            {"capacity": "25", "stock": "0", "amount": "25"},
            id="i_soft_k_safe_plus_too_much",
        ),
    ],
    indirect=["device_data"],
)
@pytest.mark.usefixtures("setup_integration")
async def test_refill_salt_does_not_fit(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    amount: int,
    key: str,
    placeholders: dict[str, str],
) -> None:
    """Salt that does not fit is refused, with the amount that would fit."""
    with pytest.raises(ServiceValidationError) as exc:
        await refill(hass, device_id(hass), amount)
    assert exc.value.translation_key == key
    assert exc.value.translation_placeholders == placeholders
    assert writes(aioclient_mock) == []


@pytest.mark.parametrize("amount", [0, 12, 12.5, 55])
@pytest.mark.usefixtures("setup_integration")
async def test_refill_salt_invalid_amount(hass: HomeAssistant, amount: float) -> None:
    """Only the amounts of the JU-Control app are accepted."""
    with pytest.raises(vol.Invalid):
        await refill(hass, device_id(hass), amount)


@pytest.mark.parametrize("device_data", [(None, "0x32")], indirect=True)
@pytest.mark.usefixtures("setup_integration")
async def test_refill_salt_without_salt_supply(hass: HomeAssistant) -> None:
    with pytest.raises(ServiceValidationError) as exc:
        await refill(hass, device_id(hass), 25)
    assert exc.value.translation_key == "salt_stock_unknown"


@pytest.fixture
def other_device(hass: HomeAssistant) -> str:
    other = MockConfigEntry(domain="other")
    other.add_to_hass(hass)
    return (
        dr.async_get(hass)
        .async_get_or_create(
            config_entry_id=other.entry_id, identifiers={("other", "1")}
        )
        .id
    )


@pytest.mark.usefixtures("setup_integration")
async def test_refill_salt_other_integration(
    hass: HomeAssistant, other_device: str
) -> None:
    with pytest.raises(ServiceValidationError) as exc:
        await refill(hass, other_device, 25)
    assert exc.value.translation_key == "invalid_device"


@pytest.mark.usefixtures("setup_integration")
async def test_refill_salt_unknown_device(hass: HomeAssistant) -> None:
    with pytest.raises(ServiceValidationError) as exc:
        await refill(hass, "no_such_device", 25)
    assert exc.value.translation_key == "invalid_device"


async def test_refill_salt_entry_not_loaded(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    device = device_id(hass)
    assert await hass.config_entries.async_unload(setup_integration.entry_id)
    assert setup_integration.state is ConfigEntryState.NOT_LOADED
    with pytest.raises(ServiceValidationError) as exc:
        await refill(hass, device, 25)
    assert exc.value.translation_key == "entry_not_loaded"


async def test_refill_salt_device_gone(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    device_data: dict[str, Any],
    error_messages: dict[str, Any],
) -> None:
    """A device no longer on the account gives a clear error."""
    mock_cloud(aioclient_mock, {**device_data, "data": []}, error_messages)
    await setup_integration.runtime_data.async_refresh()
    with pytest.raises(HomeAssistantError) as exc:
        await refill(hass, device_id(hass), 25)
    assert not isinstance(exc.value, ServiceValidationError)
    assert exc.value.translation_key == "device_not_found"
