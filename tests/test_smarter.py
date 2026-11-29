"""0.33: heating worked out for valves that don't say, starts that correct themselves, stuck valves, measured savings."""

from datetime import date, datetime, timedelta, timezone

from heat_pilot import measured, valves
from heat_pilot.alerts import Alerts, text
from heat_pilot.learning import Learning

T0 = datetime(2026, 11, 29, 6, 0, tzinfo=timezone.utc)
C = lambda v: None if v is None else float(v)  # noqa: E731


def th(e):
    return [{"entity_id": e}]


def test_heating_as_said_by_valve_position_or_worked_out():
    st = {"climate.a": {"state": "heat", "attributes": {"hvac_action": "idle", "temperature": 22}}}
    assert not valves.heating(st, th("climate.a"), 18, C)  # it says idle: believed
    st = {"climate.e1": {"state": "heat", "attributes": {"temperature": 18, "current_temperature": 16.5}}}
    assert valves.heating(st, th("climate.e1"), 16.46, C)  # an Aqara E1 (no hvac_action): setpoint above the room
    st["climate.e1"]["attributes"]["current_temperature"] = 18.0
    assert not valves.heating(st, th("climate.e1"), 16.0, C)  # what the valve itself reads, not a room sensor it never sees
    st["climate.e1"]["attributes"]["current_temperature"] = 16.5
    st["sensor.e1_position"] = {"state": "4"}
    assert not valves.heating(st, th("climate.e1"), 16.46, C)  # its valve says nearly closed
    st["sensor.e1_position"] = {"state": "31"}
    assert valves.heating(st, th("climate.e1"), 18.0, C) and valves.room_position(st, th("climate.e1")) == 31
    st = {"climate.off": {"state": "off", "attributes": {"temperature": 22}}}
    assert not valves.heating(st, th("climate.off"), 15, C)


def test_a_late_start_moves_the_next_one_earlier_and_an_early_one_later(tmp_path):
    lg = Learning(tmp_path)
    lg.see_start("krea", T0, "setback", 16.0, 18.0)
    lg.see_start("krea", T0 + timedelta(minutes=1), "preheat", 16.0, 20.0)
    lg.see_start("krea", T0 + timedelta(minutes=30), "comfort", 18.5, 20.0)  # cold at the start: late
    lg.see_start("krea", T0 + timedelta(minutes=70), "comfort", 19.8, 20.0)  # warm 40 min later
    assert lg.lead_extra("krea") == 12.0  # 0.3 x 40 minutes
    # no preheat at all, and cold: late too
    lg.see_start("silas", T0, "setback", 17.0, 18.0)
    lg.see_start("silas", T0 + timedelta(minutes=1), "comfort", 17.0, 20.0)
    lg.see_start("silas", T0 + timedelta(minutes=61), "comfort", 19.8, 20.0)
    assert lg.lead_extra("silas") == 18.0
    # warm an hour before it was used: start later
    lg.see_start("stue", T0, "preheat", 19.0, 21.0)
    lg.see_start("stue", T0 + timedelta(minutes=30), "preheat", 20.9, 21.0)
    lg.see_start("stue", T0 + timedelta(minutes=110), "comfort", 21.0, 21.0)
    assert lg.lead_extra("stue") == -18.0  # 80 min early, 20 of them fine: 0.3 x 60


def test_lead_extra_is_used_by_the_plan():
    from heat_pilot import plan

    room = {"area_id": "r", "name": "R", "kind": "bedroom", "heating": "radiator", "windows": [], "presence": []}
    cfg = {"comfort": 20.0, "setback": 17.0, "night": 17.0, "day_from": 7, "day_to": 22}
    now = datetime(2026, 11, 29, 6, 20, tzinfo=timezone.utc)
    args = (room, cfg, {}, now, False, None, None, 17.0, 12.0, False, False, False, False, None, False, False, None, 0, False)
    assert plan.target(*args, {})["why"] != "preheat"  # 3° x 12 min = 36 min before 07:00: not yet at 06:20
    assert plan.target(*args, {"lead_extra": 10})["why"] == "preheat"  # 46 min: now


def test_valve_low_instead_of_not_warming():
    a = Alerts({})
    rooms = [{"area_id": "bad", "name": "Badeværelse", "thermostats": [{"entity_id": "climate.w600", "name": "W600"}]}]
    now_rooms = {"bad": {"temp": 19.8, "want": {"temp": 22.0}, "heating": True, "valve": 17.6, "valve_asked": True}}
    a.check(rooms, now_rooms, {"climate.w600": {"state": "heat"}}, T0, 0.0, None)
    out = a.check(rooms, now_rooms, {"climate.w600": {"state": "heat"}}, T0 + timedelta(hours=3, minutes=1), 0.0, None)
    kinds = [x["kind"] for x in out]
    assert "valve_low" in kinds and "not_warming" not in kinds
    assert "18 %" in text([x for x in out if x["kind"] == "valve_low"][0], "en")
    # in shadow, the valve set to 17° and closed: it wasn't asked to heat - not stuck
    b = Alerts({})
    quiet = {"bad": {**now_rooms["bad"], "valve_asked": False}}
    b.check(rooms, quiet, {}, T0, 0.0, None)
    assert "valve_low" not in [x["kind"] for x in b.check(rooms, quiet, {}, T0 + timedelta(hours=4), 0.0, None)]


def test_saving_measured_against_the_weather():
    since = date(2026, 11, 11)
    energy, outdoor = {}, {}
    for i in range(40):
        d = since - timedelta(days=40 - i)
        outdoor[d] = 2.0 + (i % 8)
        energy[d] = 20 + 3.0 * measured.degree_days(outdoor[d])  # 20 kWh hot water + 3 kWh per degree day
    for i in range(14):
        d = since + timedelta(days=i)
        outdoor[d] = 1.0 + (i % 6)
        energy[d] = 0.9 * (20 + 3.0 * measured.degree_days(outdoor[d]))  # 10 % less
    got = measured.savings(energy, outdoor, since, since + timedelta(days=14))
    assert got and abs(got["pct"] - 10.0) < 0.5 and got["before"] == 40 and got["after"] == 13  # (the day it took over left out)
    assert measured.savings(energy, outdoor, since, since + timedelta(days=3)) is None  # too few days after
