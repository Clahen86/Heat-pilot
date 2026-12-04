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
    trv = {"number.termostat_traeningsrum_lokal_temperaturforskydning": {"state": "0", "attributes": {"friendly_name": "Termostat træningsrum Temperature delta"}},
           "number.e1_local_temperature_calibration": {"state": "0", "attributes": {}}}
    assert find([{"entity_id": e, "platform": "mqtt"} for e in trv], trv) is None  # a valve's own correction is never the curve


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

    t = datetime(2026, 12, 1, 12, tzinfo=CPH)

    class HA:
        config = {}
        states = {"climate.hp": {"state": "heat", "attributes": {"temperature": 21.0}, "last_changed": (t - timedelta(minutes=4)).isoformat()}}

    p = Pilot.__new__(Pilot)
    p.ha = HA()
    r = {"thermostats": [{"entity_id": "climate.hp"}]}
    off = {"temp": None, "why": "away"}
    assert p._min_run(r, off, t)["temp"] == 21.0  # on only 4 minutes: kept on
    assert p._min_run(r, {"temp": None, "why": "window"}, t)["temp"] is None  # a window: off at once
    HA.states["climate.hp"]["last_changed"] = (t - timedelta(minutes=11)).isoformat()
    assert p._min_run(r, off, t) == off
    HA.states["climate.hp"] = {"state": "off", "attributes": {}, "last_changed": (t - timedelta(minutes=2)).isoformat()}
    assert p._min_run(r, {"temp": 21.0, "why": "comfort"}, t)["temp"] is None  # off 2 minutes ago: stays off a little


def test_a_proposal_for_one_curve_is_never_sent_to_another():
    p = Plant({})
    d0 = datetime(2026, 12, 1, tzinfo=CPH)
    day(p, d0)
    p.decide({"entity": "number.nibe_heating_curve"}, CURVE, d0 + timedelta(days=1, hours=4))  # shadow: proposed 5 -> 4
    other = {"number.other_heating_curve": {"state": "5", "attributes": {"min": 0, "max": 15, "step": 1}}}
    out = p.decide({"entity": "number.other_heating_curve", "mode": "control"}, other, d0 + timedelta(days=1, hours=5))
    assert out["calls"] == [] and out["last"] is None
