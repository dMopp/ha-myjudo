"""Tests for the config and options flow."""

from typing import Any
from unittest.mock import patch

import aiohttp
from homeassistant import config_entries
from homeassistant.const import CONF_PASSWORD, CONF_SCAN_INTERVAL, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.judo_myjudo.const import (
    CONF_MODEL,
    CONF_SODIUM_INPUT,
    CONF_SODIUM_LIMIT,
    CONF_SOFTWELL_P,
    DOMAIN,
    MODEL_AUTO,
    MODEL_SOFTWELL_P,
    SCAN_INTERVAL,
)

from .conftest import LOGIN_REJECTED, async_setup, mock_cloud

USER_INPUT = {CONF_USERNAME: "JudoUser", CONF_PASSWORD: "secret"}
DISCOVERY = DhcpServiceInfo(
    ip="192.0.2.10", hostname="ewac123456", macaddress="020000123456"
)
LOGIN_ERRORS = [
    pytest.param(
        {"json": LOGIN_REJECTED},
        "invalid_auth",
        id="invalid_auth",
    ),
    # config flows only use the standard errors, also when the cloud answered
    pytest.param({"status": 500}, "cannot_connect", id="refused"),
    pytest.param({"status": 503}, "cannot_connect", id="gateway"),
    pytest.param(
        {"exc": aiohttp.ClientConnectionError()}, "cannot_connect", id="no_connection"
    ),
]


async def test_user_flow(hass, mock_api):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "JudoUser"
    assert result["data"] == USER_INPUT
    assert result["options"] == {CONF_MODEL: MODEL_AUTO}
    assert result["result"].unique_id == "judouser"


async def test_user_flow_strips_username(
    hass: HomeAssistant, mock_api: AiohttpClientMocker
) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, CONF_USERNAME: " JudoUser "}
    )
    assert result["title"] == "JudoUser"
    assert result["data"] == USER_INPUT
    assert mock_api.mock_calls[0][1].query["user"] == "JudoUser"


async def test_user_flow_with_model(hass, mock_api):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, CONF_MODEL: MODEL_SOFTWELL_P}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == USER_INPUT
    assert result["options"] == {CONF_MODEL: MODEL_SOFTWELL_P}


@pytest.mark.parametrize(("answer", "error"), LOGIN_ERRORS)
async def test_user_flow_error_then_ok(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_api: AiohttpClientMocker,
    device_data: dict[str, Any],
    error_messages: dict[str, Any],
    answer: dict[str, Any],
    error: str,
) -> None:
    mock_cloud(aioclient_mock, device_data, error_messages, login=answer)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}

    mock_cloud(aioclient_mock, device_data, error_messages)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_user_flow_unknown_error_then_ok(
    hass: HomeAssistant, mock_api: AiohttpClientMocker
) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    with patch(
        "custom_components.judo_myjudo.config_flow.JudoClient.login",
        side_effect=RuntimeError,
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], USER_INPUT
        )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "unknown"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_dhcp_flow(hass: HomeAssistant, mock_api: AiohttpClientMocker) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_DHCP}, data=DISCOVERY
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == "judouser"


@pytest.mark.usefixtures("setup_integration")
async def test_dhcp_already_configured(hass: HomeAssistant) -> None:
    """A module is not offered again once an account is set up."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_DHCP}, data=DISCOVERY
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_already_configured(hass, setup_integration):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reauth(hass, setup_integration, caplog):
    result = await setup_integration.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "new"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert setup_integration.data[CONF_PASSWORD] == "new"
    await hass.async_block_till_done()
    assert setup_integration.state is config_entries.ConfigEntryState.LOADED
    # HA reloads the entry itself; an own update listener is deprecated
    assert "update listener" not in caplog.text


@pytest.mark.parametrize(("answer", "error"), LOGIN_ERRORS)
async def test_reauth_error_then_ok(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    device_data: dict[str, Any],
    error_messages: dict[str, Any],
    answer: dict[str, Any],
    error: str,
) -> None:
    result = await setup_integration.start_reauth_flow(hass)
    mock_cloud(aioclient_mock, device_data, error_messages, login=answer)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "wrong"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}

    mock_cloud(aioclient_mock, device_data, error_messages)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "new"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert setup_integration.data[CONF_PASSWORD] == "new"


@pytest.mark.parametrize(("answer", "error"), LOGIN_ERRORS)
async def test_reconfigure_error_then_ok(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
    device_data: dict[str, Any],
    error_messages: dict[str, Any],
    answer: dict[str, Any],
    error: str,
) -> None:
    result = await setup_integration.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"
    mock_cloud(aioclient_mock, device_data, error_messages, login=answer)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "wrong"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}
    assert setup_integration.data == {
        CONF_USERNAME: "judouser",
        CONF_PASSWORD: "secret",
    }

    mock_cloud(aioclient_mock, device_data, error_messages)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "new"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert setup_integration.data == {CONF_USERNAME: "judouser", CONF_PASSWORD: "new"}
    await hass.async_block_till_done()
    assert setup_integration.state is config_entries.ConfigEntryState.LOADED


async def test_options(hass, setup_integration):
    result = await hass.config_entries.options.async_init(setup_integration.entry_id)
    assert result["type"] is FlowResultType.FORM
    options = {
        CONF_MODEL: MODEL_SOFTWELL_P,
        CONF_SODIUM_INPUT: 7.74,
        CONF_SODIUM_LIMIT: 200,
    }
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], options
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert setup_integration.options == options
    # The entry was reloaded with the new options
    assert setup_integration.state is config_entries.ConfigEntryState.LOADED
    assert setup_integration.runtime_data.update_interval == SCAN_INTERVAL


@pytest.mark.parametrize(
    ("old", "model"), [(True, MODEL_SOFTWELL_P), (False, MODEL_AUTO)]
)
async def test_migrate_softwell_option(hass, mock_api, old, model):
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=1,
        minor_version=1,
        unique_id="judouser",
        data=USER_INPUT,
        options={CONF_SOFTWELL_P: old},
    )
    await async_setup(hass, entry)
    assert entry.minor_version == 3
    assert entry.options == {CONF_MODEL: model}


async def test_migrate_drops_scan_interval(
    hass: HomeAssistant, mock_api: AiohttpClientMocker
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=1,
        minor_version=2,
        unique_id="judouser",
        data=USER_INPUT,
        options={CONF_MODEL: MODEL_AUTO, CONF_SCAN_INTERVAL: 60},
    )
    await async_setup(hass, entry)
    assert entry.minor_version == 3
    assert entry.options == {CONF_MODEL: MODEL_AUTO}
    assert entry.runtime_data.update_interval == SCAN_INTERVAL
