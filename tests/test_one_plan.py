"""One plan: the 24 hours shown are worked out by the same rules as now, the room run on with them; a heat pump's
hour costs its price divided by how well it works then."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from heat_pilot import plan, supply

CPH = ZoneInfo("Europe/Copenhagen")
ROOM = {"kind": "living", "windows": []}


def test_the_shown_plan_preheats_from_how_cool_the_room_will_be():
    now = datetime(2026, 12, 3, 23, 0, tzinfo=CPH)
    by_day = {d: [7, 8, 17, 18, 19, 20] for d in range(7)}
    tl = plan.forecast(ROOM, {}, now, by_day, 21.0, 30.0, loss=0.05, outdoor_at=lambda t: 0.0)
    pre = [q for q in tl if q["why"] == "preheat"]
    assert pre and all(datetime.fromisoformat(q["t"]).hour in (5, 6) for q in pre[:4])  # the room cooled overnight: starts before 7
    first_comfort = next(q for q in tl if q["why"] == "comfort")
    assert datetime.fromisoformat(first_comfort["t"]).hour == 7


def test_no_preheat_slot_when_the_room_is_already_warm():
    now = datetime(2026, 12, 3, 16, 0, tzinfo=CPH)
    tl = plan.forecast(ROOM, {}, now, {d: [17, 18] for d in range(7)}, 21.5, 12.0, steps=8)
    assert not any(q["why"] == "preheat" for q in tl)


def test_heat_pump_cost_follows_its_efficiency():
    assert supply.cop(-10) < supply.cop(0) < supply.cop(10)
    assert supply.cop(2, 90) < supply.cop(2, 50)  # defrosting in raw weather
    now = datetime(2026, 12, 3, 12, tzinfo=CPH)
    # the same price all day, but the night is 15° colder: for a heat pump the night is the dear part
    prices = {now + timedelta(hours=i): 2.0 for i in range(-1, 24)}
    prices[now] = 1.9
    cold_night = lambda t: supply.cop(-10 if t.hour < 6 or t.hour >= 20 else 5)
    assert supply.price_level(prices, now) == "mid"  # a flat tariff
    assert supply.price_level(prices, now, cold_night) == "cheap"
    assert supply.price_level(prices, now.replace(hour=22), cold_night) == "dear"
