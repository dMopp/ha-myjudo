"""Config flow for JUDO myjudo."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
import voluptuous as vol

from .api import JudoAuthError, JudoClient, JudoError
from .const import (
    CONF_MODEL,
    CONF_SODIUM_INPUT,
    CONF_SODIUM_LIMIT,
    DEFAULT_SODIUM_INPUT,
    DEFAULT_SODIUM_LIMIT,
    DOMAIN,
    MODEL_AUTO,
    MODELS,
)
from .coordinator import JudoConfigEntry

_LOGGER = logging.getLogger(__name__)

MODEL_SELECTOR = SelectSelector(
    SelectSelectorConfig(
        options=MODELS,
        translation_key=CONF_MODEL,
        mode=SelectSelectorMode.DROPDOWN,
    )
)

USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_USERNAME): TextSelector(
            TextSelectorConfig(type=TextSelectorType.TEXT, autocomplete="username")
        ),
        vol.Required(CONF_PASSWORD): TextSelector(
            TextSelectorConfig(
                type=TextSelectorType.PASSWORD, autocomplete="current-password"
            )
        ),
    }
)


class JudoConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for JUDO myjudo."""

    VERSION = 1
    MINOR_VERSION = 3

    async def _validate(self, username: str, password: str) -> str | None:
        """Try to log in. Return an error key or None."""
        client = JudoClient(async_get_clientsession(self.hass), username, password)
        try:
            await client.login()
        except JudoAuthError:
            return "invalid_auth"
        except JudoError:
            return "cannot_connect"
        except Exception:
            _LOGGER.exception("Unexpected error during login")
            return "unknown"
        return None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            username = user_input[CONF_USERNAME].strip()
            await self.async_set_unique_id(username.lower())
            self._abort_if_unique_id_configured()
            if not (error := await self._validate(username, user_input[CONF_PASSWORD])):
                return self.async_create_entry(
                    title=username,
                    data={
                        CONF_USERNAME: username,
                        CONF_PASSWORD: user_input[CONF_PASSWORD],
                    },
                    options={CONF_MODEL: user_input.get(CONF_MODEL, MODEL_AUTO)},
                )
            errors["base"] = error
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                USER_SCHEMA.extend(
                    {vol.Required(CONF_MODEL, default=MODEL_AUTO): MODEL_SELECTOR}
                ),
                user_input,
            ),
            errors=errors,
        )

    async def async_step_dhcp(
        self, discovery_info: DhcpServiceInfo
    ) -> ConfigFlowResult:
        """Offer the setup when a connectivity module is found in the network.

        The module does not tell its account or serial number, so it cannot be
        matched to an existing entry; only offer it while there is none.
        """
        await self._async_handle_discovery_without_unique_id()
        return await self.async_step_user()

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self._async_change_password(
            "reauth_confirm", self._get_reauth_entry(), user_input
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the password; another username is another account."""
        return await self._async_change_password(
            "reconfigure", self._get_reconfigure_entry(), user_input
        )

    async def _async_change_password(
        self,
        step_id: str,
        entry: JudoConfigEntry,
        user_input: dict[str, Any] | None,
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            username = entry.data[CONF_USERNAME]
            if not (error := await self._validate(username, user_input[CONF_PASSWORD])):
                return self.async_update_reload_and_abort(
                    entry, data_updates=user_input
                )
            errors["base"] = error
        return self.async_show_form(
            step_id=step_id,
            data_schema=vol.Schema(
                {vol.Required(CONF_PASSWORD): USER_SCHEMA.schema[CONF_PASSWORD]}
            ),
            description_placeholders={"username": entry.data[CONF_USERNAME]},
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: JudoConfigEntry) -> OptionsFlow:
        return JudoOptionsFlow()


class JudoOptionsFlow(OptionsFlowWithReload):
    """Options: device variant and sodium limit.

    Home Assistant reloads the entry itself when the options change.
    """

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        schema = vol.Schema(
            {
                vol.Required(CONF_MODEL, default=MODEL_AUTO): MODEL_SELECTOR,
                vol.Required(
                    CONF_SODIUM_INPUT, default=DEFAULT_SODIUM_INPUT
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=0,
                        max=500,
                        step=0.01,
                        unit_of_measurement="mg/L",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(
                    CONF_SODIUM_LIMIT, default=DEFAULT_SODIUM_LIMIT
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=1,
                        max=500,
                        step=1,
                        unit_of_measurement="mg/L",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
            }
        )
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                schema, self.config_entry.options
            ),
        )
