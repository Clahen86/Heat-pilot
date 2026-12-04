"""The heat source's curve: found, judged from the day before, one step a night within three of where it was, and set
back when Heat Pilot lets go."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from heat_pilot.plant import Plant, find

CPH = ZoneInfo("Europe/Copenhagen")
CURVE = {"number.nibe_heating_curve": {"state": "5", "attributes": {"min": 0, "max": 15, "step": 1, "friendly_name": "Heating curve"}}}


def day(p, d, cold=False, valve=40.0, out=2.0):
    for m in range(0, 24 * 60, 1):
        now = d + timedelta(minutes=m)
        temp = 19.0 if cold and 600 <= m < 700 else 21.0
        p.see(now, {"r": {"want": {"temp": 21.0, "why": "comfort"}, "temp": temp, "valve": 100.0 if cold and 600 <= m < 700 else valve}}, out)


def test_found_on_the_heat_pump():
    ents = [{"entity_id": "number.nibe_heating_curve", "platform": "nibe_heatpump"}, {"entity_id": "number.lamp_level", "platform": "hue"}]
    assert find(ents, CURVE)["entity"] == "number.nibe_heating_curve"
    assert find([{"entity_id": "number.lamp_level", "platform": "hue"}], {"number.lamp_level": {"state": "1", "attributes": {}}}) is None


def test_easy_day_one_step_down_cold_day_one_up():
    p = Plant({})
    d0 = datetime(2026, 12, 1, tzinfo=CPH)
    day(p, d0)
    out = p.decide({"entity": "number.nibe_heating_curve", "mode": "control"}, CURVE, d0 + timedelta(days=1, hours=4))
    assert out["last"]["dir"] == -1 and out["calls"][0]["data"]["value"] == 4.0
    p2 = Plant({})
    day(p2, d0, cold=True)
    out2 = p2.decide({"entity": "number.nibe_heating_curve"}, CURVE, d0 + timedelta(days=1, hours=4))
    assert out2["last"]["dir"] == 1 and out2["calls"] == []  # shadow: only shown


def test_never_more_than_three_steps_from_where_it_was():
    p = Plant({})
    states = {k: {**v, "attributes": dict(v["attributes"])} for k, v in CURVE.items()}
    d = datetime(2026, 12, 1, tzinfo=CPH)
    for i in range(6):
        day(p, d + timedelta(days=i))
        out = p.decide({"entity": "number.nibe_heating_curve", "mode": "control"}, states, d + timedelta(days=i + 1, hours=4))
        if out["calls"]:
            states["number.nibe_heating_curve"]["state"] = str(out["calls"][0]["data"]["value"])
    assert float(states["number.nibe_heating_curve"]["state"]) == 2.0  # 5 - 3
    assert p.handback({"entity": "number.nibe_heating_curve"}, states)[0]["data"]["value"] == 5.0


def test_mild_day_teaches_nothing():
    p = Plant({})
    d0 = datetime(2026, 12, 1, tzinfo=CPH)
    day(p, d0, out=16.0)
    assert p.judge(d0.date().isoformat())["why"] == "mild"


def test_heat_pump_not_switched_back_within_ten_minutes():
    from heat_pilot.engine import Pilot

    p = Pilot.__new__(Pilot)
    t = datetime(2026, 12, 1, 12, tzinfo=CPH)
    on = {"temp": 21.0, "why": "comfort"}
    assert p._min_run("r", on, t) == on
    off = {"temp": None, "why": "away"}
    assert p._min_run("r", off, t + timedelta(minutes=4))["temp"] == 21.0  # kept on
    assert p._min_run("r", off, t + timedelta(minutes=11)) == off
    assert p._min_run("r", {"temp": None, "why": "window"}, t + timedelta(minutes=12))["why"] == "window"
    assert p._min_run("r", on, t + timedelta(minutes=13))["temp"] is None  # off only 2 min ago: stays off a little
