"""Step 1-2 fixes: comfort times never in the past or from the wrong day, the evening's own goal, flat tariffs, the
25-hour autumn night, a unit with no levels, a failed mode step, and unbelievable room readings."""

import asyncio
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from heat_pilot import plan, pricefeed, supply, ventilation
from heat_pilot.control import Sender

CPH = ZoneInfo("Europe/Copenhagen")
ROOM = {"kind": "living", "windows": []}


def test_next_comfort_is_never_in_the_past():
    c = plan.defaults(ROOM)
    now = datetime(2026, 12, 3, 16, 50, tzinfo=CPH)
    nxt = plan.next_comfort(c, [17], now)
    assert nxt == now.replace(hour=17, minute=0) and nxt > now


def test_next_comfort_past_midnight_uses_tomorrows_hours():
    c = plan.defaults(ROOM)
    now = datetime(2026, 12, 3, 23, 30, tzinfo=CPH)  # a Thursday; Friday is used from 6, Thursday from 9
    by_day = {3: [9, 10], 4: [6, 7]}
    assert plan.next_comfort(c, by_day[3], now, by_day=by_day) == datetime(2026, 12, 4, 6, 0, tzinfo=CPH)


def test_preheat_aims_at_the_warmer_evening():
    cfg = {"evening": 22.0, "evening_from": 17, "evening_to": 22}
    at = datetime(2026, 12, 3, 16, 40, tzinfo=CPH)  # 2° short at 12 min/° = 24 min ahead (for 21° it would be 12)
    w = plan.target(ROOM, cfg, {}, at, False, None, [17, 18], 20.0, 12.0)
    assert w["why"] == "preheat" and w["temp"] == 22.0


def test_flat_tariff_is_not_cheap():
    now = datetime(2026, 12, 3, 12, tzinfo=CPH)
    flat = {now + timedelta(hours=i): 2.0 for i in range(-1, 24)}
    assert supply.price_level(flat, now) == "mid"
    moving = {now + timedelta(hours=i): 1.0 + (i % 6) for i in range(-1, 24)}
    assert supply.price_level(moving, now) in ("cheap", "dear", "mid")


def test_autumn_night_keeps_all_25_hours():
    day0 = datetime(2026, 10, 25, tzinfo=CPH)
    out = pricefeed.parse({"today": [float(i) for i in range(25)]}, CPH, day0)
    assert len(out) == 25 and out[max(out)] == 24.0
    spring = pricefeed.parse({"today": [float(i) for i in range(23)]}, CPH, datetime(2026, 3, 29, tzinfo=CPH))
    assert len(spring) == 23 and max(spring).astimezone(CPH).hour == 23


def test_a_unit_with_no_levels_gets_nothing():
    unit = {"level_select": "select.vent", "mode_select": "select.vent_mode"}
    states = {"select.vent": {"state": "x", "attributes": {"options": ["auto", "off"]}}, "select.vent_mode": {"state": "auto"}}
    assert ventilation.level_value(unit, states, "high") is None
    assert ventilation.calls(unit, states, "high") == []


def test_a_failed_mode_step_stops_the_rest_for_that_device():
    sent = []

    class HA:
        async def call_service(self, dom, svc, data):
            if svc == "set_hvac_mode" and data["entity_id"] == "climate.a":
                raise RuntimeError("zigbee timeout")
            sent.append((data["entity_id"], svc))

    calls = [{"domain": "climate", "service": "set_hvac_mode", "data": {"entity_id": "climate.a", "hvac_mode": "heat"}},
             {"domain": "climate", "service": "set_temperature", "data": {"entity_id": "climate.a", "temperature": 21}},
             {"domain": "climate", "service": "set_temperature", "data": {"entity_id": "climate.b", "temperature": 20}}]
    asyncio.run(Sender().send(HA(), calls, datetime.now(timezone.utc), lambda *a: None))
    assert sent == [("climate.b", "set_temperature")]


def test_unbelievable_room_readings_are_not_used():
    from heat_pilot.engine import Pilot

    now = datetime.now(timezone.utc)

    class HA:
        config = {"time_zone": "Europe/Copenhagen"}
        states = {"sensor.t": {"state": "85", "attributes": {"unit_of_measurement": "°C"}, "last_updated": now.isoformat()},
                  "climate.a": {"state": "heat", "attributes": {"current_temperature": 20.0}},
                  "climate.b": {"state": "unavailable", "attributes": {"current_temperature": 30.0}},
                  "climate.c": {"state": "heat", "attributes": {"current_temperature": "junk"}}}

    p = Pilot.__new__(Pilot)
    p.ha = HA()
    room = {"area_id": "r", "temp_sensor": "sensor.t", "thermostats": [{"entity_id": e} for e in ("climate.a", "climate.b", "climate.c")]}
    assert p.room_temp(room) == 20.0  # not 85 (an error value), not the unavailable one, not junk


def test_a_failed_setpoint_never_stops_turning_off():
    sent = []

    class HA:
        async def call_service(self, dom, svc, data):
            if svc == "set_temperature":
                raise RuntimeError("rejected")
            sent.append(svc)

    calls = [{"domain": "climate", "service": "set_temperature", "data": {"entity_id": "climate.f", "temperature": 21}},
             {"domain": "climate", "service": "set_hvac_mode", "data": {"entity_id": "climate.f", "hvac_mode": "off"}}]
    asyncio.run(Sender().send(HA(), calls, datetime.now(timezone.utc), lambda *a: None))
    assert sent == ["set_hvac_mode"]


def test_next_comfort_in_the_repeated_autumn_hour():
    c = plan.defaults(ROOM)
    first = datetime(2026, 10, 25, 1, 37, tzinfo=timezone.utc).astimezone(CPH)  # 02:37, the second time round (CET)
    nxt = plan.next_comfort(c, [3], first)
    assert nxt.astimezone(timezone.utc) > first.astimezone(timezone.utc)
    assert (nxt.astimezone(timezone.utc) - first.astimezone(timezone.utc)) < timedelta(hours=1)
