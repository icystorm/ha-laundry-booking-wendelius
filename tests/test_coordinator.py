"""Tests for booking logic: actions, external changes, watch list, swap and auto-extend."""

from datetime import date, datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_capture_events

from custom_components.waschkueche.api import BookingError
from custom_components.waschkueche.const import DOMAIN, EVENT

TZ = ZoneInfo("Europe/Stockholm")
MONDAY = date(2026, 12, 14)
PERIODS = [(7, 10), (10, 14), (14, 18), (18, 22)]


class FakeServer:
    """Booking site with one week starting on MONDAY, four slots per day."""

    def __init__(self):
        self.bookings: list[dict] = []
        self.next_id = 100
        self.fail_book: set[tuple[int, int]] = set()
        self.calls: list[tuple[str, str]] = []

    def pid(self, day: date, n: int) -> int:
        return day.weekday() * 10 + n

    def config(self) -> dict:
        return {
            "SchedulePeriodList": [
                [{"Id": wd * 10 + j + 1, "StartTime": a * 60, "StopTime": b * 60} for j, (a, b) in enumerate(PERIODS)]
                for wd in range(7)
            ],
            "WeekList": [{"WeekNumber": 51, "WeekDays": [
                {"Date": (MONDAY + timedelta(days=i)).isoformat()} for i in range(7)]}],
            "Name": "Test",
        }

    def add(self, day: date, n: int, owned: bool) -> None:
        self.bookings.append({"WeekNumber": 51, "SchedulePeriodId": self.pid(day, n),
                              "Id": self.next_id, "IsOwned": owned})
        self.next_id += 1

    def remove(self, day: date, n: int) -> None:
        self.bookings = [b for b in self.bookings if b["SchedulePeriodId"] != self.pid(day, n)]

    async def get_config(self):
        return self.config()

    async def get_bookings(self):
        return [dict(b) for b in self.bookings]

    async def book(self, slot):
        self.calls.append(("book", f"{slot.day}|{slot.pass_no}"))
        if (slot.day.weekday(), slot.pass_no) in self.fail_book:
            raise BookingError("taken")
        self.add(slot.day, slot.pass_no, True)

    async def cancel(self, slot):
        self.calls.append(("cancel", f"{slot.day}|{slot.pass_no}"))
        self.remove(slot.day, slot.pass_no)


@pytest.fixture(autouse=True)
def no_sleep():
    """The clock is frozen, so real sleeps would never end."""
    async def _sleep(_s):
        return None
    with patch("custom_components.waschkueche.coordinator.asyncio.sleep", _sleep):
        yield


@pytest.fixture
def server():
    return FakeServer()


async def setup(hass, server, freezer, options=None, at=datetime(2026, 12, 14, 8, 0, tzinfo=TZ)):
    await hass.config.async_set_time_zone("Europe/Stockholm")
    hass.config.language = "de"
    freezer.move_to(at)
    entry = MockConfigEntry(domain=DOMAIN, title="Waschküche", unique_id="x",
                            data={"url": "https://example.invalid", "username": "42", "password": "1"},
                            options=options or {})
    entry.add_to_hass(hass)
    patches = [patch(f"custom_components.waschkueche.WendeliusApi.{m}", getattr(server, m))
               for m in ("get_config", "get_bookings", "book", "cancel")]
    for p in patches:
        p.start()
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    return entry, patches


@pytest.fixture
async def stop_patches():
    started = []
    yield started
    for p in started:
        p.stop()


def coord(hass, entry):
    return hass.data[DOMAIN][entry.entry_id]


async def call(hass, service, d, n, response=False):
    return await hass.services.async_call(DOMAIN, service, {"date": d.isoformat(), "slot": n},
                                          blocking=True, return_response=response)


async def test_entities_keep_their_ids(hass, server, freezer, stop_patches):
    server.add(MONDAY + timedelta(days=1), 3, True)
    _, p = await setup(hass, server, freezer)
    stop_patches += p
    for eid in ("sensor.waschkuche_nachste_buchung", "sensor.waschkuche_freie_slots",
                "sensor.waschkuche_verbleibende_buchungen", "sensor.waschkuche_aktuelle_buchung",
                "sensor.waschkuche_nachster_freier_slot", "sensor.waschkuche_nachster_freier_slot_text",
                "sensor.waschkuche_nachste_buchung_text", "sensor.waschkuche_vormerkungen",
                "calendar.waschkuche_meine_buchungen"):
        assert hass.states.get(eid) is not None, eid
    assert hass.states.get("sensor.waschkuche_nachste_buchung_text").state == "Morgen 14–18"
    assert hass.states.get("sensor.waschkuche_nachster_freier_slot_text").state == "Heute 07–10"
    assert hass.states.get("sensor.waschkuche_verbleibende_buchungen").state == "1"


async def test_toggle_books_and_cancels_without_external_event(hass, server, freezer, stop_patches):
    entry, p = await setup(hass, server, freezer)
    stop_patches += p
    events = async_capture_events(hass, EVENT)
    tue = MONDAY + timedelta(days=1)
    assert await call(hass, "toggle", tue, 2, response=True) == {"result": "booked"}
    assert coord(hass, entry)._state_of(f"{tue}|2") == "own"
    assert await call(hass, "toggle", tue, 2, response=True) == {"result": "cancelled"}
    assert coord(hass, entry)._state_of(f"{tue}|2") == "free"
    await hass.async_block_till_done(wait_background_tasks=True)
    assert [e.data["type"] for e in events] == []


async def test_external_booking_and_cancellation_fire_events(hass, server, freezer, stop_patches):
    entry, p = await setup(hass, server, freezer)
    stop_patches += p
    events = async_capture_events(hass, EVENT)
    wed = MONDAY + timedelta(days=2)
    server.add(wed, 1, True)
    await coord(hass, entry).async_refresh()
    server.remove(wed, 1)
    await coord(hass, entry).async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert [(e.data["type"], e.data["date"], e.data["slot"]) for e in events] == [
        ("external_booking", wed.isoformat(), 1), ("external_cancellation", wed.isoformat(), 1)]


async def test_watched_slot_is_booked_when_it_becomes_free(hass, server, freezer, stop_patches):
    thu = MONDAY + timedelta(days=3)
    server.add(thu, 3, False)
    entry, p = await setup(hass, server, freezer)
    stop_patches += p
    events = async_capture_events(hass, EVENT)
    assert await call(hass, "toggle", thu, 3, response=True) == {"result": "watched"}
    assert hass.states.get("sensor.waschkuche_vormerkungen").attributes["entries"] == [f"{thu}|3"]
    server.remove(thu, 3)
    await coord(hass, entry).async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert coord(hass, entry)._state_of(f"{thu}|3") == "own"
    assert coord(hass, entry).watchlist == []
    assert [e.data["type"] for e in events] == ["auto_booked"]


async def test_no_quota_without_swap_queues_slot(hass, server, freezer, stop_patches):
    thu, sat = MONDAY + timedelta(days=3), MONDAY + timedelta(days=5)
    server.add(thu, 3, False)
    server.add(sat, 1, True)
    server.add(sat, 2, True)
    entry, p = await setup(hass, server, freezer)
    stop_patches += p
    events = async_capture_events(hass, EVENT)
    await call(hass, "watch", thu, 3)
    server.remove(thu, 3)
    await coord(hass, entry).async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert coord(hass, entry).watchlist == [f"{thu}|3|v"]
    assert [e.data["type"] for e in events] == ["slot_free_no_quota"]
    assert ("cancel", f"{sat}|2") not in server.calls


async def test_swap_cancels_latest_booking_when_allowed(hass, server, freezer, stop_patches):
    thu, sat = MONDAY + timedelta(days=3), MONDAY + timedelta(days=5)
    server.add(thu, 3, False)
    server.add(sat, 1, True)
    server.add(sat, 2, True)
    entry, p = await setup(hass, server, freezer, options={"allow_swap": True})
    stop_patches += p
    events = async_capture_events(hass, EVENT)
    await call(hass, "watch", thu, 3)
    server.remove(thu, 3)
    await coord(hass, entry).async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    c = coord(hass, entry)
    assert c._state_of(f"{thu}|3") == "own"
    assert c._state_of(f"{sat}|2") == "free"
    assert c.watchlist == [f"{sat}|2|v"]
    assert [e.data["type"] for e in events] == ["swapped"]
    assert events[0].data["swapped_date"] == sat.isoformat() and events[0].data["swapped_slot"] == 2


async def test_failed_swap_restores_old_booking(hass, server, freezer, stop_patches):
    thu, sat = MONDAY + timedelta(days=3), MONDAY + timedelta(days=5)
    server.add(thu, 3, False)
    server.add(sat, 1, True)
    server.add(sat, 2, True)
    entry, p = await setup(hass, server, freezer, options={"allow_swap": True})
    stop_patches += p
    events = async_capture_events(hass, EVENT)
    await call(hass, "watch", thu, 3)
    server.fail_book.add((thu.weekday(), 3))
    server.remove(thu, 3)
    await coord(hass, entry).async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    c = coord(hass, entry)
    assert c._state_of(f"{sat}|2") == "own"
    assert c.watchlist == [f"{thu}|3"]
    assert events[0].data["type"] == "swap_failed" and events[0].data["restored"] is True


async def test_auto_extend_rebooks_running_unstarted_slot(hass, server, freezer, stop_patches):
    server.add(MONDAY, 2, True)
    entry, p = await setup(hass, server, freezer, options={"auto_extend": True},
                           at=datetime(2026, 12, 14, 11, 29, 50, tzinfo=TZ))
    stop_patches += p
    assert hass.states.get("sensor.waschkuche_aktuelle_buchung").state == "gebucht"
    await coord(hass, entry)._auto_extend_tick(datetime(2026, 12, 14, 11, 30, tzinfo=TZ))
    assert server.calls == [("cancel", f"{MONDAY}|2"), ("book", f"{MONDAY}|2")]
    assert coord(hass, entry)._state_of(f"{MONDAY}|2") == "own"


async def test_auto_extend_off_by_default(hass, server, freezer, stop_patches):
    server.add(MONDAY, 2, True)
    entry, p = await setup(hass, server, freezer, at=datetime(2026, 12, 14, 11, 29, 50, tzinfo=TZ))
    stop_patches += p
    await coord(hass, entry)._auto_extend_tick(datetime(2026, 12, 14, 11, 30, tzinfo=TZ))
    assert server.calls == []


async def test_book_next_skips_watched_slots(hass, server, freezer, stop_patches):
    entry, p = await setup(hass, server, freezer)
    stop_patches += p
    server.add(MONDAY, 1, False)
    await coord(hass, entry).async_refresh()
    await call(hass, "watch", MONDAY, 2)  # free + quota -> booked right away by the watch list
    await hass.async_block_till_done(wait_background_tasks=True)
    res = await hass.services.async_call(DOMAIN, "book_next", {}, blocking=True, return_response=True)
    assert res["date"] == MONDAY.isoformat() and res["slot"] == 3
