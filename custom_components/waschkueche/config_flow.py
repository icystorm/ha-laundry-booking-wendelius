from __future__ import annotations

import asyncio

import aiohttp
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .api import AuthError, WendeliusApi, WendeliusError
from .const import CONF_MAX_BOOKINGS, CONF_URL, DEFAULT_MAX_BOOKINGS, DOMAIN


class WaschkuecheConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return WaschkuecheOptionsFlow()

    async def async_step_user(self, user_input=None):
        errors = {}
        if user_input is not None:
            user_input[CONF_URL] = user_input[CONF_URL].rstrip("/")
            api = WendeliusApi(async_create_clientsession(self.hass), user_input[CONF_URL],
                               user_input[CONF_USERNAME], user_input[CONF_PASSWORD])
            try:
                await api.login()
            except AuthError:
                errors["base"] = "invalid_auth"
            except (aiohttp.ClientError, asyncio.TimeoutError, WendeliusError):
                errors["base"] = "cannot_connect"
            else:
                await self.async_set_unique_id(f"{user_input[CONF_URL]}|{user_input[CONF_USERNAME]}")
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title="Waschküche", data=user_input)
        schema = vol.Schema({
            vol.Required(CONF_URL): str,
            vol.Required(CONF_USERNAME): str,
            vol.Required(CONF_PASSWORD): str,
        })
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)


class WaschkuecheOptionsFlow(config_entries.OptionsFlow):
    async def async_step_init(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        current = self.config_entry.options.get(CONF_MAX_BOOKINGS, DEFAULT_MAX_BOOKINGS)
        schema = vol.Schema({
            vol.Required(CONF_MAX_BOOKINGS, default=current): vol.All(vol.Coerce(int), vol.Range(min=1, max=20)),
        })
        return self.async_show_form(step_id="init", data_schema=schema)
