"""Coordinator: Abruf, Buchen/Stornieren, Verlängern, Vormerkungen und Ereignisse."""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError, ServiceValidationError
from homeassistant.helpers.event import async_track_point_in_time, async_track_time_change
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import AuthError, Slot, WendeliusApi, WendeliusError, build_grid, build_slots
from .const import (
    CONF_ALLOW_SWAP,
    CONF_AUTO_EXTEND,
    CONF_MAX_BOOKINGS,
    DEFAULT_MAX_BOOKINGS,
    DOMAIN,
    EVENT,
    EXPECTED_TTL_SECONDS,
    EXTEND_MIN_SECONDS,
    SCAN_INTERVAL_MIN,
    WATCH_MIN_SECONDS,
)

_LOGGER = logging.getLogger(__name__)


def slot_key(slot: Slot) -> str:
    return f"{slot.day.isoformat()}|{slot.pass_no}"


class WaschkuecheCoordinator(DataUpdateCoordinator):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, api: WendeliusApi):
        super().__init__(hass, _LOGGER, name=DOMAIN, config_entry=entry,
                         update_interval=timedelta(minutes=SCAN_INTERVAL_MIN))
        self.api = api
        self.write_lock = asyncio.Lock()  # Abruf wartet, solange Stornieren+Neubuchen läuft
        self._watch_lock = asyncio.Lock()
        self._store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.watchlist")
        # Vormerkliste: "JJJJ-MM-TT|n" = belegten Slot beobachten, "JJJJ-MM-TT|n|v" = freier Slot wartet auf eine freie Buchung
        self.watchlist: list[str] = []
        self._expected: dict[str, float] = {}  # eigene Änderungen, die nicht als "extern" gemeldet werden
        self._last_grid: dict[str, str] | None = None
        self._unsub_boundary = None

    # ---------- Lebenszyklus ----------

    async def async_setup(self) -> None:
        stored = await self._store.async_load()
        self.watchlist = list(stored or [])
        self.config_entry.async_on_unload(
            async_track_time_change(self.hass, self._auto_extend_tick, minute=[10, 30, 50], second=0))
        self.config_entry.async_on_unload(self._cancel_boundary)
        self.async_add_listener(self._after_update)

    @callback
    def _cancel_boundary(self) -> None:
        if self._unsub_boundary:
            self._unsub_boundary()
            self._unsub_boundary = None

    # ---------- Abruf ----------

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
        self._detect_external(slots)
        return {
            "slots": slots,
            "remaining": max(0, max_b - own),
            "max": max_b,
            "own": own,
            "server_remaining": cfg.get("RemainingBookingsForPeriod"),
            "name": cfg.get("Name", "Tvättstuga"),
        }

    @callback
    def _after_update(self) -> None:
        if not self.last_update_success or not self.data:
            return
        self._schedule_boundary()
        if self.watchlist and not self._watch_lock.locked():
            self.config_entry.async_create_background_task(
                self.hass, self.async_process_watchlist(), "waschkueche_watchlist")

    @callback
    def _schedule_boundary(self) -> None:
        """Zusätzlicher Abruf 5 s nach dem nächsten Slotwechsel."""
        self._cancel_boundary()
        now = dt_util.now()
        times = sorted({t for s in self.data["slots"] for t in (s.start, s.end) if t > now})
        if not times:
            return

        @callback
        def _fire(_now: datetime) -> None:
            self._unsub_boundary = None
            self.hass.async_create_task(self.async_request_refresh())

        self._unsub_boundary = async_track_point_in_time(self.hass, _fire, times[0] + timedelta(seconds=5))

    # ---------- Externe Buchungen ----------

    def _expect(self, key: str) -> None:
        self._expected[key] = time.monotonic()

    def _detect_external(self, slots: list[Slot]) -> None:
        new = build_grid(slots)
        old, self._last_grid = self._last_grid, new
        now = time.monotonic()
        self._expected = {k: t for k, t in self._expected.items() if now - t < EXPECTED_TTL_SECONDS}
        if old is None:
            return
        by_key = {slot_key(s): s for s in slots}
        for day, cells in new.items():
            before = old.get(day)
            if before is None:
                continue
            for i, c in enumerate(cells):
                key = f"{day}|{i + 1}"
                if key in self._expected or i >= len(before):
                    continue
                if c == "o" and before[i] != "o":
                    self._fire("external_booking", by_key.get(key))
                elif before[i] == "o" and c not in ("o", "p"):
                    self._fire("external_cancellation", by_key.get(key))

    # ---------- Ereignisse ----------

    def _fire(self, kind: str, slot: Slot | None, **extra) -> None:
        data = {"type": kind}
        if slot is not None:
            data.update(slot_data(slot))
        data.update(extra)
        self.hass.bus.async_fire(EVENT, data)

    # ---------- Slots ----------

    def find_slot(self, day, pass_no: int) -> Slot:
        slot = next((s for s in self.data["slots"] if s.day == day and s.pass_no == pass_no), None)
        if slot is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="slot_not_found",
                translation_placeholders={"date": str(day), "slot": str(pass_no)})
        return slot

    def _state_of(self, key: str) -> str | None:
        day, _, n = key.partition("|")
        return next((s.state for s in self.data["slots"]
                     if s.day.isoformat() == day and str(s.pass_no) == n.split("|")[0]), None)

    def _slot_by_key(self, key: str) -> Slot | None:
        return next((s for s in self.data["slots"] if slot_key(s) == key), None)

    async def async_book(self, slot: Slot) -> None:
        self._expect(slot_key(slot))
        await self.api.book(slot)
        await self.async_refresh()

    async def async_cancel(self, slot: Slot) -> None:
        self._expect(slot_key(slot))
        await self.api.cancel(slot)
        await self.async_refresh()

    async def async_toggle(self, day, pass_no: int) -> str:
        """Wie ein Tipp auf die Kalenderzelle: buchen, stornieren oder vormerken."""
        slot = self.find_slot(day, pass_no)
        key = slot_key(slot)
        remaining = self.data["remaining"]
        left = (slot.end - dt_util.now()).total_seconds()
        if slot.state == "booked" or (slot.state == "free" and remaining <= 0):
            if left < WATCH_MIN_SECONDS:
                raise ServiceValidationError(translation_domain=DOMAIN, translation_key="too_late")
            if key in self.watchlist or f"{key}|v" in self.watchlist:
                await self._set_watchlist([e for e in self.watchlist if e not in (key, f"{key}|v")])
                return "unwatched"
            await self._set_watchlist(self.watchlist + [f"{key}|v" if slot.state == "free" else key])
            return "watched"
        if slot.state == "free":
            await self.async_book(slot)
            if self._state_of(key) != "own":
                raise HomeAssistantError(translation_domain=DOMAIN, translation_key="book_failed")
            return "booked"
        if slot.state == "own":
            await self.async_cancel(slot)
            if self._state_of(key) == "own":
                raise HomeAssistantError(translation_domain=DOMAIN, translation_key="cancel_failed")
            return "cancelled"
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="not_bookable")

    def next_free_slot(self) -> Slot | None:
        """Erster freier Slot, der nicht vorgemerkt ist."""
        watched = {e.split("|v")[0] for e in self.watchlist}
        return next((s for s in sorted(self.data["slots"], key=lambda x: x.start)
                     if s.state == "free" and slot_key(s) not in watched), None)

    # ---------- Verlängern ----------

    def current_own(self) -> Slot | None:
        now = dt_util.now()
        return next((s for s in self.data["slots"] if s.state == "own" and s.start <= now < s.end), None)

    async def async_rebook_current(self) -> None:
        """Laufenden, noch nicht gestarteten eigenen Slot stornieren und sofort neu buchen."""
        await self.async_refresh()  # frischer Status, damit ein gestarteter Slot nie storniert wird
        now = dt_util.now()
        slot = self.current_own()
        if slot is None:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_running_booking")
        if slot.started:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="already_started")
        if (slot.end - now).total_seconds() < EXTEND_MIN_SECONDS:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="too_late_to_extend")
        self._expect(slot_key(slot))
        last_err = None
        async with self.write_lock:
            try:
                await self.api.cancel(slot)
            except WendeliusError as err:
                raise HomeAssistantError(f"Stornieren fehlgeschlagen: {err}") from err
            for _ in range(3):
                try:
                    await self.api.book(slot)
                    last_err = None
                    break
                except WendeliusError as err:
                    last_err = err
                    await asyncio.sleep(1)
        await self.async_refresh()
        if last_err is not None:
            msg = (f"Der Slot am {slot.day} ({slot.start:%H:%M}-{slot.end:%H:%M}) wurde storniert, "
                   f"das Neubuchen ist aber fehlgeschlagen: {last_err}. Der Slot ist evtl. verloren.")
            persistent_notification.async_create(self.hass, msg, title="Waschküche",
                                                 notification_id="waschkueche_rebook")
            self._fire("rebook_failed", slot, error=str(last_err))
            raise HomeAssistantError(msg)

    async def _auto_extend_tick(self, _now: datetime) -> None:
        if not self.config_entry.options.get(CONF_AUTO_EXTEND, False) or not self.data:
            return
        slot = self.current_own()
        if slot is None or slot.started or (slot.end - dt_util.now()).total_seconds() < EXTEND_MIN_SECONDS:
            return
        try:
            await self.async_rebook_current()
        except HomeAssistantError as err:
            _LOGGER.warning("Automatisches Verlängern nicht möglich: %s", err)

    # ---------- Vormerkungen ----------

    async def _set_watchlist(self, entries: list[str]) -> None:
        self.watchlist = list(dict.fromkeys(entries))
        await self._store.async_save(self.watchlist)
        self.async_update_listeners()

    async def async_watch(self, day, pass_no: int) -> None:
        slot = self.find_slot(day, pass_no)
        key = slot_key(slot)
        if slot.state not in ("free", "booked"):
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="not_watchable")
        if key in self.watchlist or f"{key}|v" in self.watchlist:
            return
        await self._set_watchlist(self.watchlist + [f"{key}|v" if slot.state == "free" else key])

    async def async_unwatch(self, day, pass_no: int) -> None:
        key = f"{day.isoformat()}|{pass_no}"
        await self._set_watchlist([e for e in self.watchlist if e not in (key, f"{key}|v")])

    async def async_process_watchlist(self) -> None:
        """Vorgemerkte Slots buchen, sobald es geht (wie früher das Skript 'Beobachtete Slots prüfen')."""
        if self._watch_lock.locked():
            return
        async with self._watch_lock:
            for entry in list(self.watchlist):
                if entry in self.watchlist:
                    await self._process_entry(entry)

    async def _process_entry(self, entry: str) -> None:
        key = entry.removesuffix("|v")
        queued = entry.endswith("|v")
        day = key.split("|")[0]
        state = self._state_of(key)
        slot = self._slot_by_key(key)
        if state in ("own", "past") or day < dt_util.now().date().isoformat():
            await self._set_watchlist([e for e in self.watchlist if e != entry])
            return
        if state is None or slot is None:
            return  # außerhalb des abgerufenen Zeitraums: behalten
        if state == "free" and self.data["remaining"] > 0:
            try:
                await self.async_book(slot)
            except WendeliusError as err:
                _LOGGER.info("Vorgemerkter Slot %s nicht buchbar: %s", key, err)
                return
            if self._state_of(key) == "own":
                await self._set_watchlist([e for e in self.watchlist if e != entry])
                self._fire("auto_booked", slot)
            return
        if state == "free" and queued:
            return  # wartet, bis wieder eine Buchung frei ist
        if state == "booked" and queued:
            await self._set_watchlist([key if e == entry else e for e in self.watchlist])
            return
        if state == "free":
            swap = self._swap_candidate(key)
            if swap is not None and self.config_entry.options.get(CONF_ALLOW_SWAP, False):
                await self._swap(entry, slot, swap)
                return
            await self._set_watchlist([f"{key}|v" if e == entry else e for e in self.watchlist])
            self._fire("slot_free_no_quota", slot)

    def _swap_candidate(self, key: str) -> Slot | None:
        """Späteste eigene künftige Buchung, die nach dem frei gewordenen Slot liegt."""
        now = dt_util.now()
        later = [s for s in self.data["slots"] if s.state == "own" and s.end > now and slot_key(s) > key]
        return max(later, key=slot_key, default=None)

    async def _swap(self, entry: str, slot: Slot, old: Slot) -> None:
        key, old_key = slot_key(slot), slot_key(old)
        self._expect(key)
        self._expect(old_key)
        async with self.write_lock:
            try:
                await self.api.cancel(old)
            except WendeliusError as err:
                _LOGGER.info("Tausch: Stornieren von %s fehlgeschlagen: %s", old_key, err)
                return
            await asyncio.sleep(1)
            try:
                await self.api.book(slot)
            except WendeliusError as err:
                _LOGGER.info("Tausch: Buchen von %s fehlgeschlagen: %s", key, err)
        await self.async_refresh()
        if self._state_of(key) == "own":
            rest = [e for e in self.watchlist if e != entry]
            await self._set_watchlist(rest + self._watch_entry_for(old_key, rest))
            self._fire("swapped", slot, **{f"swapped_{k}": v for k, v in slot_data(old).items()})
            return
        try:
            async with self.write_lock:
                await self.api.book(old)
        except WendeliusError as err:
            _LOGGER.info("Tausch: Wiederherstellen von %s fehlgeschlagen: %s", old_key, err)
        await self.async_refresh()
        restored = self._state_of(old_key) == "own"
        if not restored:
            await self._set_watchlist(self.watchlist + self._watch_entry_for(old_key, self.watchlist))
        self._fire("swap_failed", slot, restored=restored,
                   **{f"swapped_{k}": v for k, v in slot_data(old).items()})

    def _watch_entry_for(self, key: str, current: list[str]) -> list[str]:
        state = self._state_of(key)
        if state not in ("free", "booked") or key in current or f"{key}|v" in current:
            return []
        return [f"{key}|v" if state == "free" else key]


def slot_data(slot: Slot) -> dict:
    return {
        "date": slot.day.isoformat(),
        "slot": slot.pass_no,
        "start": slot.start.isoformat(),
        "end": slot.end.isoformat(),
    }
