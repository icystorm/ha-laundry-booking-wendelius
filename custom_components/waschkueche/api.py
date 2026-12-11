"""Client für das Wendelius/Washserv Buchungssystem (ohne HA-Abhängigkeiten)."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date, datetime, time, tzinfo

import aiohttp

HEADERS = {
    "Content-Type": "application/json; charset=UTF-8",
    "X-Requested-With": "XMLHttpRequest",
}

RESULT_MESSAGES = {
    0: "OK",
    1: "Buchung außerhalb des erlaubten Zeitraums",
    2: "Keine Buchungen mehr übrig (Limit erreicht)",
    3: "Der Slot ist bereits abgelaufen",
    4: "Der Slot ist nicht mehr verfügbar",
    5: "Stornierung nicht möglich",
    6: "Stornierung nicht möglich, Slot wurde bereits benutzt",
}


class WendeliusError(Exception):
    """Allgemeiner Fehler."""


class AuthError(WendeliusError):
    """Login fehlgeschlagen."""


class BookingError(WendeliusError):
    """Buchen/Stornieren abgelehnt."""


def md5(s: str) -> str:
    return hashlib.md5(s.encode("utf-8")).hexdigest()


def build_login_payload(nonce1: str, nonce2: str, user: str, password: str) -> dict:
    """Wie das JavaScript der Login-Seite (get_nonce)."""
    payload = {"nonce1": nonce1, "nonce2": nonce2}
    if "@" in user:
        payload["email"] = user
        payload["pass"] = md5(nonce2 + md5(password))
        payload["pass2"] = md5(
            nonce2 + md5("C5mT362bS7BsHJhXrzqD8ulGFKLZdEVe" + password)
        )
    else:
        user = str(int(user))  # führende Nullen entfernen
        payload["user"] = md5(nonce1 + user)
        payload["pass"] = md5(nonce2 + user + password)
    return payload


@dataclass
class Slot:
    day: date
    week: int
    pass_no: int  # 1..4
    period_id: int
    start: datetime
    end: datetime
    state: str  # free | booked | own | past
    booking_id: int | None = None
    started: bool = False

    def as_dict(self) -> dict:
        return {
            "date": self.day.isoformat(),
            "pass": self.pass_no,
            "start": self.start.strftime("%H:%M"),
            "end": self.end.strftime("%H:%M"),
            "state": self.state,
        }


def build_slots(cfg: dict, bookings: list[dict], now: datetime, tz: tzinfo) -> list[Slot]:
    """Baut aus Konfiguration + belegten Slots das komplette Raster."""
    periods = cfg["SchedulePeriodList"]
    min_remaining = cfg.get("MinRemainingScheduleTimeRequiredForReservation", 0)
    idx = {(b["WeekNumber"], b["SchedulePeriodId"]): b for b in bookings}
    slots: list[Slot] = []
    for week in cfg["WeekList"]:
        for wd, day in enumerate(week["WeekDays"]):
            d = date.fromisoformat(day["Date"])
            for j, p in enumerate(periods[wd]):
                start = datetime.combine(
                    d, time(p["StartTime"] // 60, p["StartTime"] % 60), tzinfo=tz
                )
                end = datetime.combine(
                    d, time(p["StopTime"] // 60, p["StopTime"] % 60), tzinfo=tz
                )
                b = idx.get((week["WeekNumber"], p["Id"]))
                if b is not None:
                    state = "own" if b.get("IsOwned") else "booked"
                elif (end - now).total_seconds() < min_remaining * 60:
                    state = "past"
                else:
                    state = "free"
                slots.append(
                    Slot(d, week["WeekNumber"], j + 1, p["Id"], start, end, state,
                         b["Id"] if b else None, bool(b.get("IsStarted")) if b else False)
                )
    return slots


def build_grid(slots: list[Slot]) -> dict[str, str]:
    """Kompaktes Raster: Datum -> ein Zeichen je Pass (f=frei, b=belegt, o=eigene, p=vorbei)."""
    code = {"free": "f", "booked": "b", "own": "o", "past": "p"}
    grid: dict[str, str] = {}
    for s in sorted(slots, key=lambda x: (x.day, x.pass_no)):
        grid[s.day.isoformat()] = grid.get(s.day.isoformat(), "") + code[s.state]
    return grid


class WendeliusApi:
    def __init__(self, session: aiohttp.ClientSession, base_url: str, user: str, password: str, object_id: int = 0):
        self._s = session
        self._base = base_url.rstrip("/") + "/fcgi_reservation/"
        self._user = user
        self._pw = password
        self.object_id = object_id
        self._logged_in = False

    async def _raw(self, path: str, payload: dict | None):
        data = json.dumps(payload) if payload is not None else ""
        async with self._s.post(
            self._base + path, data=data, headers=HEADERS,
            timeout=aiohttp.ClientTimeout(total=20),
        ) as resp:
            text = await resp.text()
            status = resp.status
        try:
            return status, json.loads(text)
        except ValueError:
            return status, None

    async def login(self) -> None:
        _, nonce = await self._raw("get_nonce", None)
        if not isinstance(nonce, dict) or "nonce1" not in nonce:
            raise WendeliusError("Kein Nonce erhalten")
        try:
            payload = build_login_payload(nonce["nonce1"], nonce["nonce2"], self._user, self._pw)
        except ValueError as err:
            raise AuthError("Benutzername ungültig") from err
        _, res = await self._raw("login", payload)
        if not isinstance(res, dict) or str(res.get("logged_in")).lower() != "true":
            raise AuthError("Login abgelehnt")
        self._logged_in = True

    async def _call(self, path: str, payload: dict | None = None, expect: str | None = None):
        """Ruft einen Endpunkt auf; loggt bei Bedarf (neu) ein."""
        if not self._logged_in:
            await self.login()
        for attempt in (1, 2):
            status, data = await self._raw(path, payload)
            ok = data is not None and status not in (401, 403)
            if ok and expect is not None:
                ok = isinstance(data, dict) and expect in data
            if ok:
                return data
            if attempt == 1:
                self._logged_in = False
                await self.login()
        snippet = json.dumps(data)[:300] if data is not None else "keine JSON-Antwort"
        raise WendeliusError(f"Unerwartete Antwort von {path} (HTTP {status}): {snippet}")

    async def get_config(self) -> dict:
        data = await self._call(
            "request_booking_view", {"reservation_object_id": self.object_id}, expect="LaundryUnits")
        return data["LaundryUnits"][0]

    async def get_bookings(self) -> list[dict]:
        data = await self._call("request_reservations", {"ObjectId": self.object_id}, expect="Bookings")
        return data["Bookings"]

    async def book(self, slot: Slot) -> None:
        res = await self._call("request_booking", {
            "weekNumber": slot.week, "ObjectId": self.object_id,
            "SchedulePeriodId": slot.period_id, "Date": slot.day.isoformat(),
        }, expect="Result")
        if res.get("Result") != 0:
            raise BookingError(RESULT_MESSAGES.get(res.get("Result"), f"Fehlercode {res.get('Result')}"))

    async def cancel(self, slot: Slot) -> None:
        res = await self._call("remove_booking", {
            "ObjectId": self.object_id, "BookingId": slot.booking_id,
            "Date": slot.day.isoformat(),
        }, expect="Result")
        if res.get("Result") != 0:
            raise BookingError(RESULT_MESSAGES.get(res.get("Result"), f"Fehlercode {res.get('Result')}"))
