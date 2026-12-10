"""Waschküche (Wendelius) – Buchungssystem für Home Assistant."""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import AuthError, BookingError, WendeliusApi, WendeliusError, build_slots
from .const import CONF_MAX_BOOKINGS, CONF_URL, DEFAULT_MAX_BOOKINGS, DOMAIN, OBJECT_ID, SCAN_INTERVAL_MIN

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.SENSOR, Platform.CALENDAR]

SERVICE_SCHEMA = vol.Schema({
    vol.Required("date"): cv.date,
    vol.Required("slot"): vol.All(vol.Coerce(int), vol.Range(min=1, max=4)),
})


class WaschkuecheCoordinator(DataUpdateCoordinator):
    def __init__(self, hass, entry, api: WendeliusApi):
        super().__init__(hass, _LOGGER, name=DOMAIN, config_entry=entry,
                         update_interval=timedelta(minutes=SCAN_INTERVAL_MIN))
        self.api = api
        self.write_lock = asyncio.Lock()  # Abruf wartet, solange Stornieren+Neubuchen läuft

    async def _async_update_data(self):
        try:
            async with self.write_lock:
                cfg = await self.api.get_config()
                bookings = await self.api.get_bookings()
        except AuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except (WendeliusError, OSError, TimeoutError) as err:
            raise UpdateFailed(str(err)) from err
        now = dt_util.now()
        slots = build_slots(cfg, bookings, now, dt_util.get_default_time_zone())
        max_b = self.config_entry.options.get(CONF_MAX_BOOKINGS, DEFAULT_MAX_BOOKINGS)
        # eingecheckte (gestartete) Slots gibt der Server wieder frei -> zählen nicht mehr zum Limit
        own = sum(1 for s in slots if s.state == "own" and s.end > now and not s.started)
        return {
            "slots": slots,
            "remaining": max(0, max_b - own),
            "max": max_b,
            "own": own,
            "server_remaining": cfg.get("RemainingBookingsForPeriod"),
            "name": cfg.get("Name", "Tvättstuga"),
        }


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    session = async_create_clientsession(hass)  # eigener Cookie-Jar
    api = WendeliusApi(session, entry.data[CONF_URL], entry.data[CONF_USERNAME],
                       entry.data[CONF_PASSWORD], OBJECT_ID)
    coordinator = WaschkuecheCoordinator(hass, entry, api)
    await coordinator.async_config_entry_first_refresh()
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_reload))

    def _find(call: ServiceCall, wanted: str):
        coord = next(iter(hass.data[DOMAIN].values()))
        d, n = call.data["date"], call.data["slot"]
        slot = next((s for s in coord.data["slots"] if s.day == d and s.pass_no == n), None)
        if slot is None:
            raise ServiceValidationError(f"Kein Slot am {d} (Pass {n}) gefunden")
        if slot.state != wanted:
            raise ServiceValidationError(
                f"Slot {d} Pass {n} ist '{slot.state}', erwartet wird '{wanted}'")
        return coord, slot

    async def _book(call: ServiceCall):
        coord, slot = _find(call, "free")
        try:
            await coord.api.book(slot)
        except BookingError as err:
            raise HomeAssistantError(str(err)) from err
        await coord.async_refresh()

    async def _cancel(call: ServiceCall):
        coord, slot = _find(call, "own")
        try:
            await coord.api.cancel(slot)
        except BookingError as err:
            raise HomeAssistantError(str(err)) from err
        await coord.async_refresh()

    async def _rebook(call: ServiceCall):
        """Laufenden, noch nicht gestarteten eigenen Slot stornieren und sofort neu buchen."""
        coord = next(iter(hass.data[DOMAIN].values()))
        await coord.async_refresh()  # frischer Status, damit ein gestarteter Slot nie storniert wird
        now = dt_util.now()
        slot = next((x for x in coord.data["slots"]
                     if x.state == "own" and x.start <= now < x.end), None)
        if slot is None:
            raise ServiceValidationError("Keine laufende eigene Buchung")
        if slot.started:
            raise ServiceValidationError("Slot ist bereits gestartet (pågående)")
        if (slot.end - now).total_seconds() < 16 * 60:
            raise ServiceValidationError(
                "Weniger als 16 Minuten bis Slotende: Neubuchen wird vom Server abgelehnt, daher wird nicht storniert")
        last_err = None
        async with coord.write_lock:
            try:
                await coord.api.cancel(slot)
            except WendeliusError as err:
                raise HomeAssistantError(f"Stornieren fehlgeschlagen: {err}") from err
            for attempt in range(3):
                try:
                    await coord.api.book(slot)
                    last_err = None
                    break
                except WendeliusError as err:
                    last_err = err
                    await asyncio.sleep(1)
        await coord.async_refresh()
        if last_err is not None:
            msg = (f"Der Slot am {slot.day} ({slot.start:%H:%M}-{slot.end:%H:%M}) wurde storniert, "
                   f"das Neubuchen ist aber fehlgeschlagen: {last_err}. Der Slot ist evtl. verloren.")
            persistent_notification.async_create(hass, msg, title="Waschküche", notification_id="waschkueche_rebook")
            raise HomeAssistantError(msg)

    if not hass.services.has_service(DOMAIN, "book"):
        hass.services.async_register(DOMAIN, "rebook", _rebook)
        hass.services.async_register(DOMAIN, "book", _book, SERVICE_SCHEMA)
        hass.services.async_register(DOMAIN, "cancel", _cancel, SERVICE_SCHEMA)
    return True


async def _reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        hass.data[DOMAIN].pop(entry.entry_id)
        if not hass.data[DOMAIN]:
            hass.services.async_remove(DOMAIN, "book")
            hass.services.async_remove(DOMAIN, "cancel")
            hass.services.async_remove(DOMAIN, "rebook")
    return ok
