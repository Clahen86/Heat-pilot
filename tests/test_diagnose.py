"""Faults found: a radiator that gets no hot water while the others are warm, a valve open in a warm room, and
district cooling judged on the water that really ran - with the floors' extra heat checked against what it gives."""

from datetime import datetime, timedelta, timezone

from heat_pilot.alerts import Alerts, text
from heat_pilot.supply import Cooling

T0 = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
ROOMS = [{"area_id": "a", "name": "Stue", "thermostats": [{"entity_id": "climate.a", "name": "A"}]},
         {"area_id": "b", "name": "Kontor", "thermostats": [{"entity_id": "climate.b", "name": "B"}]}]
ST = {"climate.a": {"state": "heat", "last_changed": T0.isoformat(), "last_updated": T0.isoformat()},
      "climate.b": {"state": "heat", "last_changed": T0.isoformat(), "last_updated": T0.isoformat()}}


def run(now_rooms, minutes):
    al = Alerts({})
    for m in range(minutes + 1):
        now = T0 + timedelta(minutes=m)
        for s in ST.values():
            s["last_updated"] = now.isoformat()
        out = al.check(ROOMS, now_rooms, ST, now, 2.0, None)
    return {a["kind"] for a in out}


def test_starved_radiator():
    cold = {"temp": 18.5, "want": {"temp": 21.0}, "valve": 100.0, "slope": 0.05, "heating": True, "mode": "control"}
    warming = {"temp": 20.0, "want": {"temp": 21.0}, "valve": 60.0, "slope": 0.6, "heating": True, "mode": "control"}
    assert "starved" in run({"a": cold, "b": warming}, 121)
    assert "starved" not in run({"a": cold, "b": {**warming, "slope": 0.0}}, 121)  # nothing warms anywhere: the source, not this radiator


def test_shadow_room_judged_against_its_own_setpoint():
    # in shadow Heat Pilot would want 19°, but the valve is set to 23° by what runs it today: open at 21° is right
    n = {"temp": 21.0, "want": {"temp": 19.0}, "valve": 60.0, "slope": 0.2, "mode": "shadow", "devices": [{"setpoint": 23.0}]}
    assert "open_warm" not in run({"a": n}, 121)


def test_valve_open_in_a_warm_room():
    assert "open_warm" in run({"a": {"temp": 22.5, "want": {"temp": 21.0}, "valve": 45.0, "slope": 0.0}}, 121)
    assert "open_warm" not in run({"a": {"temp": 22.5, "want": {"temp": 21.0}, "valve": 10.0, "slope": 0.0}}, 121)


def test_texts_in_every_language():
    for lang in ("da", "en", "de", "fr", "nl", "sv", "nb"):
        assert "Stue" in text({"kind": "starved", "room": "Stue", "temp": 18.5, "want": 21.0}, lang)
        assert "45" in text({"kind": "open_warm", "room": "Stue", "temp": 22.5, "want": 21.0, "valve": 45}, lang)


def test_cooling_on_the_water_that_ran_and_the_buffer_judged():
    c = Cooling({})
    meter = {"supply": "s", "return": "r", "volume": "v"}
    vol = 100.0
    for m in range(24 * 60 * 2):
        now = T0 + timedelta(minutes=m)
        buffer = (m // 60) % 2 == 0
        vol += 0.01
        ret = 30.0 if buffer else 34.0  # the floors taking extra heat cool the water 4° more
        c.see(meter, {"s": {"state": "60"}, "r": {"state": str(ret)}, "v": {"state": str(vol)}}, now, buffer)
    assert c.buffer_helps() is True
    c2 = Cooling({})
    for m in range(24 * 60 * 2):
        now = T0 + timedelta(minutes=m)
        c2.see(meter, {"s": {"state": "60"}, "r": {"state": "33"}, "v": {"state": str(100 + m * 0.01)}}, now, (m // 60) % 2 == 0)
    assert c2.buffer_helps() is False  # no better while doing it: stop doing it
    # a minute without the volume is left out, not counted as one alike
    c3 = Cooling({})
    c3.see(meter, {"s": {"state": "60"}, "r": {"state": "30"}, "v": {"state": "1"}}, T0)
    c3.see(meter, {"s": {"state": "60"}, "r": {"state": "50"}}, T0 + timedelta(minutes=1))
    assert c3.s[T0.date().isoformat()]["w"] == 0.0


def test_saving_comes_with_how_sure_it_is():
    from datetime import date

    from heat_pilot.measured import savings

    since, energy, outdoor = date(2026, 11, 1), {}, {}
    for i in range(40):
        d = since - timedelta(days=40 - i)
        outdoor[d] = 2.0 + (i % 7)
        energy[d] = 10 + 4 * (17 - outdoor[d]) + (3 if i % 3 == 0 else -1.5)  # scatter of a few kWh a day
    for i in range(1, 21):
        d = since + timedelta(days=i)
        outdoor[d] = 2.0 + (i % 7)
        energy[d] = (10 + 4 * (17 - outdoor[d])) * 0.85
    r = savings(energy, outdoor, since, since + timedelta(days=25))
    assert 10 < r["pct"] < 20 and 0 < r["pm"] < r["pct"] and r["sure"]
