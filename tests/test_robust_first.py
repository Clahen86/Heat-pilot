"""Robustness: stops don't wait behind a routine retry, a quiet tank thermometer doesn't steer, handbacks are kept."""
from datetime import datetime, timedelta, timezone

from heat_pilot import hotwater
from heat_pilot.control import Sender

NOW = datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc)


def test_a_stop_is_sent_at_once_after_a_write():
    s = Sender()
    s.last["climate.a"] = NOW - timedelta(minutes=1)
    st = {"climate.a": {"state": "heat", "attributes": {"temperature": 22.0}}}
    up = {"domain": "climate", "service": "set_temperature", "data": {"entity_id": "climate.a", "temperature": 22.5}}
    down = {"domain": "climate", "service": "set_temperature", "data": {"entity_id": "climate.a", "temperature": 7.0}}
    off = {"domain": "climate", "service": "set_hvac_mode", "data": {"entity_id": "climate.a", "hvac_mode": "off"}}
    assert s.due([up], st, {}, NOW, {}) == []  # a routine change waits for the retry pause
    assert s.due([down], st, {}, NOW, {}) == [down]
    assert s.due([off], st, {}, NOW, {}) == [off]
    assert s.due([down], st, {"climate.a": 10.0}, NOW, {}) == []  # a cloud brand's own pace still holds


def test_a_quiet_tank_thermometer_doesnt_steer():
    cfg = {"entity": "switch.elpatron", "temp": "sensor.tank"}
    old = (NOW - timedelta(hours=7)).isoformat()
    states = {"switch.elpatron": {"state": "on"}, "sensor.tank": {"state": "40", "last_reported": old, "attributes": {"unit_of_measurement": "°C"}}}
    d = hotwater.decide(cfg, {}, states, "dear", NOW)
    assert d["stale"] and d["temp"] is None and d["why"] != "dear"
    fresh = {**states, "sensor.tank": {**states["sensor.tank"], "last_reported": NOW.isoformat()}}
    assert not hotwater.decide(cfg, {}, fresh, "dear", NOW)["stale"]
    steady = {**states, "sensor.tank": {**states["sensor.tank"], "last_reported": (NOW - timedelta(hours=3)).isoformat()}}
    assert not hotwater.decide(cfg, {}, steady, "dear", NOW)["stale"]  # a steady tank for 3 hours is still believed
    gone = {**states, "sensor.tank": {"state": "unavailable", "attributes": {}}}
    assert hotwater.decide(cfg, {}, gone, "dear", NOW)["stale"]


def test_a_fast_fall_is_an_open_window_without_a_sensor():
    from heat_pilot.engine import Pilot

    p = Pilot.__new__(Pilot)
    t0 = NOW
    assert not p._drop_window("bad", 21.0, t0)
    assert not p._drop_window("bad", 20.8, t0 + timedelta(minutes=3))
    assert p._drop_window("bad", 19.9, t0 + timedelta(minutes=6))  # 1.1 °C in 6 minutes
    assert p._drop_window("bad", 20.5, t0 + timedelta(minutes=15))  # held for 20 minutes
    assert not p._drop_window("bad", 20.6, t0 + timedelta(minutes=27))
    q = Pilot.__new__(Pilot)
    assert not any(q._drop_window("stue", 21.0 - i * 0.05, t0 + timedelta(minutes=i)) for i in range(10))  # slow cooling


def test_curve_counts_clock_minutes_not_room_minutes():
    from heat_pilot.plant import Plant

    p = Plant({})
    cold = {"want": {"temp": 21.0, "why": "comfort"}, "temp": 19.0, "valve": 100}
    for i in range(10):
        p.see(NOW + timedelta(minutes=i), {"a": cold, "b": cold, "c": cold}, 0.0)
    assert p.s["days"][NOW.date().isoformat()]["cold"] == 10  # not 30


def test_learning_comfort_from_turning_is_off_until_turned_on():
    from heat_pilot import features

    have = {"learn_comfort": True, "manual": True}
    assert not features.active({}, have)["learn_comfort"] and features.active({}, have)["manual"]
    assert features.active({"features": {"learn_comfort": True}}, have)["learn_comfort"]
