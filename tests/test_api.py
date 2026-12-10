"""Tests for the API helpers that need no Home Assistant."""

from datetime import datetime
from zoneinfo import ZoneInfo

from custom_components.waschkueche.api import build_login_payload, build_slots, md5

TZ = ZoneInfo("Europe/Stockholm")


def test_login_payload_tag_id_strips_leading_zeros():
    p = build_login_payload("n1", "n2", "0042", "1234")
    assert p["user"] == md5("n1" + "42")
    assert p["pass"] == md5("n2" + "42" + "1234")


def test_login_payload_email():
    p = build_login_payload("n1", "n2", "a@b.se", "pw")
    assert p["email"] == "a@b.se"
    assert p["pass"] == md5("n2" + md5("pw"))
    assert "pass2" in p


def test_build_slots_states():
    cfg = {
        "SchedulePeriodList": [[
            {"Id": 1, "StartTime": 7 * 60, "StopTime": 10 * 60},
            {"Id": 2, "StartTime": 10 * 60, "StopTime": 14 * 60},
            {"Id": 3, "StartTime": 14 * 60, "StopTime": 18 * 60},
        ]],
        "WeekList": [{"WeekNumber": 50, "WeekDays": [{"Date": "2026-12-07"}]}],
    }
    bookings = [
        {"WeekNumber": 50, "SchedulePeriodId": 2, "Id": 9, "IsOwned": True, "IsStarted": True},
        {"WeekNumber": 50, "SchedulePeriodId": 3, "Id": 10, "IsOwned": False},
    ]
    now = datetime(2026, 12, 7, 11, 0, tzinfo=TZ)
    slots = build_slots(cfg, bookings, now, TZ)
    assert [s.state for s in slots] == ["past", "own", "booked"]
    assert slots[1].started and slots[1].booking_id == 9
    assert slots[2].pass_no == 3
