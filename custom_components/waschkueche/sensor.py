from __future__ import annotations

from datetime import timedelta

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .api import build_grid
from .const import DOMAIN, HORIZON_DAYS

DAYS = {
    "de": ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"],
    "en": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
}
WORDS = {
    "de": {"today": "Heute", "tomorrow": "Morgen", "no_free": "Kein Slot frei", "no_booking": "Keine Buchung"},
    "en": {"today": "Today", "tomorrow": "Tomorrow", "no_free": "No free slot", "no_booking": "No booking"},
}


async def async_setup_entry(hass, entry, async_add_entities):
    c = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([
        NextBooking(c, entry), FreeSlots(c, entry), RemainingBookings(c, entry), CurrentBooking(c, entry),
        NextFreeSlot(c, entry), NextFreeSlotText(c, entry), NextBookingText(c, entry), Watchlist(c, entry),
    ])


def _hours(t) -> str:
    return f"{t:%H}" if t.minute == 0 else f"{t:%H:%M}"


def slot_text(slot, lang: str) -> str:
    """Kurztext wie 'Heute 10–14' oder 'So 14–18'."""
    w = WORDS[lang]
    diff = (slot.day - dt_util.now().date()).days
    day = w["today"] if diff == 0 else (w["tomorrow"] if diff == 1 else DAYS[lang][slot.day.weekday()])
    return f"{day} {_hours(slot.start)}–{_hours(slot.end)}"


class _Base(CoordinatorEntity, SensorEntity):
    _attr_has_entity_name = True

    def __init__(self, coordinator, entry, key):
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = {"identifiers": {(DOMAIN, entry.entry_id)}, "name": entry.title}

    @property
    def _lang(self) -> str:
        return "de" if self.hass.config.language.startswith("de") else "en"

    def _next_own(self):
        now = dt_util.now()
        own = [s for s in self.coordinator.data["slots"] if s.state == "own" and s.end > now]
        return min(own, key=lambda s: s.start, default=None)


class NextBooking(_Base):
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:washing-machine"

    def __init__(self, c, e):
        super().__init__(c, e, "next_booking")

    @property
    def native_value(self):
        s = self._next_own()
        return s.start if s else None

    @property
    def extra_state_attributes(self):
        s = self._next_own()
        return {"end": s.end.isoformat(), "pass": s.pass_no} if s else {}


class NextBookingText(_Base):
    _attr_icon = "mdi:washing-machine"

    def __init__(self, c, e):
        super().__init__(c, e, "next_booking_text")

    @property
    def native_value(self):
        s = self._next_own()
        return slot_text(s, self._lang) if s else WORDS[self._lang]["no_booking"]


class NextFreeSlot(_Base):
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:calendar-clock"

    def __init__(self, c, e):
        super().__init__(c, e, "next_free_slot")

    @property
    def native_value(self):
        s = self.coordinator.next_free_slot()
        return s.start if s else None

    @property
    def extra_state_attributes(self):
        s = self.coordinator.next_free_slot()
        return {"date": s.day.isoformat(), "pass": s.pass_no, "end": s.end.isoformat()} if s else {}


class NextFreeSlotText(_Base):
    _attr_icon = "mdi:calendar-clock"

    def __init__(self, c, e):
        super().__init__(c, e, "next_free_slot_text")

    @property
    def native_value(self):
        s = self.coordinator.next_free_slot()
        return slot_text(s, self._lang) if s else WORDS[self._lang]["no_free"]


class FreeSlots(_Base):
    _attr_icon = "mdi:calendar-check"
    _attr_native_unit_of_measurement = "Slots"

    def __init__(self, c, e):
        super().__init__(c, e, "free_slots")

    def _horizon(self):
        limit = dt_util.now().date() + timedelta(days=HORIZON_DAYS)
        return [s for s in self.coordinator.data["slots"] if s.day < limit and s.state != "past"]

    @property
    def native_value(self):
        return sum(1 for s in self._horizon() if s.state == "free")

    @property
    def extra_state_attributes(self):
        return {"slots": [s.as_dict() for s in self._horizon()],
                "grid": build_grid(self.coordinator.data["slots"])}


class RemainingBookings(_Base):
    _attr_icon = "mdi:counter"

    def __init__(self, c, e):
        super().__init__(c, e, "remaining")

    @property
    def native_value(self):
        return self.coordinator.data["remaining"]

    @property
    def extra_state_attributes(self):
        d = self.coordinator.data
        return {"max": d["max"], "own": d["own"], "server_remaining": d["server_remaining"]}


class CurrentBooking(_Base):
    """Status des gerade laufenden eigenen Slots: keine | gebucht | gestartet."""

    _attr_icon = "mdi:washing-machine"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["keine", "gebucht", "gestartet"]

    def __init__(self, c, e):
        super().__init__(c, e, "current_booking")

    @property
    def native_value(self):
        s = self.coordinator.current_own()
        if s is None:
            return "keine"
        return "gestartet" if s.started else "gebucht"

    @property
    def extra_state_attributes(self):
        s = self.coordinator.current_own()
        return {"start": s.start.isoformat(), "end": s.end.isoformat(), "pass": s.pass_no} if s else {}


class Watchlist(_Base):
    """Vorgemerkte Slots. entries: 'JJJJ-MM-TT|n' (beobachtet) bzw. 'JJJJ-MM-TT|n|v' (wartet auf freie Buchung)."""

    _attr_icon = "mdi:bell-ring"

    def __init__(self, c, e):
        super().__init__(c, e, "watchlist")

    @property
    def native_value(self):
        return len(self.coordinator.watchlist)

    @property
    def extra_state_attributes(self):
        items = []
        for e in self.coordinator.watchlist:
            day, n, *rest = e.split("|")
            items.append({"date": day, "slot": int(n), "waiting_for_quota": bool(rest)})
        return {"entries": list(self.coordinator.watchlist), "slots": items}
