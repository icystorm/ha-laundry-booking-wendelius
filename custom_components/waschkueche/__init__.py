"""Waschküche (Wendelius) – Buchungssystem für Home Assistant."""
from __future__ import annotations

import logging

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .api import BookingError, WendeliusApi
from .const import CONF_URL, DOMAIN, OBJECT_ID
from .coordinator import WaschkuecheCoordinator, slot_data

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.SENSOR, Platform.CALENDAR]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

SERVICE_SCHEMA = vol.Schema({
    vol.Required("date"): cv.date,
    vol.Required("slot"): vol.All(vol.Coerce(int), vol.Range(min=1, max=8)),
})


def _coordinator(hass: HomeAssistant) -> WaschkuecheCoordinator:
    coords = list(hass.data.get(DOMAIN, {}).values())
    if not coords:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="not_loaded")
    return coords[0]


async def async_setup(hass: HomeAssistant, config) -> bool:
    async def _book(call: ServiceCall):
        coord = _coordinator(hass)
        slot = coord.find_slot(call.data["date"], call.data["slot"])
        if slot.state != "free":
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="wrong_state",
                                         translation_placeholders={"state": slot.state, "expected": "free"})
        try:
            await coord.async_book(slot)
        except BookingError as err:
            raise HomeAssistantError(str(err)) from err

    async def _cancel(call: ServiceCall):
        coord = _coordinator(hass)
        slot = coord.find_slot(call.data["date"], call.data["slot"])
        if slot.state != "own":
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="wrong_state",
                                         translation_placeholders={"state": slot.state, "expected": "own"})
        try:
            await coord.async_cancel(slot)
        except BookingError as err:
            raise HomeAssistantError(str(err)) from err

    async def _rebook(call: ServiceCall):
        await _coordinator(hass).async_rebook_current()

    async def _toggle(call: ServiceCall) -> ServiceResponse:
        coord = _coordinator(hass)
        try:
            result = await coord.async_toggle(call.data["date"], call.data["slot"])
        except BookingError as err:
            raise HomeAssistantError(str(err)) from err
        return {"result": result}

    async def _book_next(call: ServiceCall) -> ServiceResponse:
        coord = _coordinator(hass)
        slot = coord.next_free_slot()
        if slot is None or coord.data["remaining"] <= 0:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="nothing_to_book")
        try:
            await coord.async_book(slot)
        except BookingError as err:
            raise HomeAssistantError(str(err)) from err
        if coord._state_of(f"{slot.day.isoformat()}|{slot.pass_no}") != "own":
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="book_failed")
        return slot_data(slot)

    async def _watch(call: ServiceCall):
        await _coordinator(hass).async_watch(call.data["date"], call.data["slot"])

    async def _unwatch(call: ServiceCall):
        await _coordinator(hass).async_unwatch(call.data["date"], call.data["slot"])

    hass.services.async_register(DOMAIN, "book", _book, SERVICE_SCHEMA)
    hass.services.async_register(DOMAIN, "cancel", _cancel, SERVICE_SCHEMA)
    hass.services.async_register(DOMAIN, "rebook", _rebook)
    hass.services.async_register(DOMAIN, "toggle", _toggle, SERVICE_SCHEMA,
                                 supports_response=SupportsResponse.OPTIONAL)
    hass.services.async_register(DOMAIN, "book_next", _book_next,
                                 supports_response=SupportsResponse.OPTIONAL)
    hass.services.async_register(DOMAIN, "watch", _watch, SERVICE_SCHEMA)
    hass.services.async_register(DOMAIN, "unwatch", _unwatch, SERVICE_SCHEMA)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    session = async_create_clientsession(hass)  # eigener Cookie-Jar
    api = WendeliusApi(session, entry.data[CONF_URL], entry.data[CONF_USERNAME],
                       entry.data[CONF_PASSWORD], OBJECT_ID)
    coordinator = WaschkuecheCoordinator(hass, entry, api)
    await coordinator.async_setup()
    await coordinator.async_config_entry_first_refresh()
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_reload))
    return True


async def _reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        hass.data[DOMAIN].pop(entry.entry_id)
    return ok
