from __future__ import annotations

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([WaschkuecheCalendar(hass.data[DOMAIN][entry.entry_id], entry)])


class WaschkuecheCalendar(CoordinatorEntity, CalendarEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "my_bookings"
    _attr_icon = "mdi:washing-machine"

    def __init__(self, coordinator, entry):
        super().__init__(coordinator)
        self._title = entry.title
        self._attr_unique_id = f"{entry.entry_id}_calendar"
        self._attr_device_info = {"identifiers": {(DOMAIN, entry.entry_id)}, "name": entry.title}

    def _events(self):
        return sorted(
            (CalendarEvent(s.start, s.end, f"{self._title} Pass {s.pass_no}")
             for s in self.coordinator.data["slots"] if s.state == "own"),
            key=lambda e: e.start)

    @property
    def event(self):
        now = dt_util.now()
        return next((e for e in self._events() if e.end > now), None)

    async def async_get_events(self, hass, start_date, end_date):
        return [e for e in self._events() if e.end > start_date and e.start < end_date]
