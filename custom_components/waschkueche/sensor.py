from __future__ import annotations

from datetime import timedelta

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN, HORIZON_DAYS


async def async_setup_entry(hass, entry, async_add_entities):
    c = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([NextBooking(c, entry), FreeSlots(c, entry), RemainingBookings(c, entry), CurrentBooking(c, entry)])


class _Base(CoordinatorEntity, SensorEntity):
    _attr_has_entity_name = True

    def __init__(self, coordinator, entry, key):
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = {"identifiers": {(DOMAIN, entry.entry_id)}, "name": "Waschküche"}


class NextBooking(_Base):
    _attr_name = "Nächste Buchung"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:washing-machine"

    def __init__(self, c, e):
        super().__init__(c, e, "next_booking")

    @property
    def _slot(self):
        now = dt_util.now()
        own = [s for s in self.coordinator.data["slots"] if s.state == "own" and s.end > now]
        return min(own, key=lambda s: s.start, default=None)

    @property
    def native_value(self):
        return self._slot.start if self._slot else None

    @property
    def extra_state_attributes(self):
        s = self._slot
        return {"end": s.end.isoformat(), "pass": s.pass_no} if s else {}


class FreeSlots(_Base):
    _attr_name = "Freie Slots"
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
        # kompaktes Raster: Datum -> 4 Zeichen (f=frei, b=belegt, o=eigene, p=vorbei)
        code = {"free": "f", "booked": "b", "own": "o", "past": "p"}
        grid: dict[str, str] = {}
        for s in sorted(self.coordinator.data["slots"], key=lambda x: (x.day, x.pass_no)):
            grid[s.day.isoformat()] = grid.get(s.day.isoformat(), "") + code[s.state]
        return {"slots": [s.as_dict() for s in self._horizon()], "grid": grid}


class RemainingBookings(_Base):
    _attr_name = "Verbleibende Buchungen"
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

    _attr_name = "Aktuelle Buchung"
    _attr_icon = "mdi:washing-machine"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["keine", "gebucht", "gestartet"]

    def __init__(self, c, e):
        super().__init__(c, e, "current_booking")

    @property
    def _slot(self):
        now = dt_util.now()
        return next((s for s in self.coordinator.data["slots"]
                     if s.state == "own" and s.start <= now < s.end), None)

    @property
    def native_value(self):
        s = self._slot
        if s is None:
            return "keine"
        return "gestartet" if s.started else "gebucht"

    @property
    def extra_state_attributes(self):
        s = self._slot
        return {"start": s.start.isoformat(), "end": s.end.isoformat(), "pass": s.pass_no} if s else {}
