"""The room's own heat model: learned from a simulated room, trusted only once it forecasts well, and the start time
taken from it; the floor's rise after it stops; and comfort starts followed by their own time."""

import math
from datetime import datetime, timedelta, timezone

from heat_pilot.learning import Learning
from heat_pilot.thermal import RoomModels

T0 = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
A, B, C = 0.06, 2.4, 1.0  # the "real" room


def simulate(m, days=6, noise=0.0):
    import random

    rnd = random.Random(1)
    T, out = 19.0, 2.0
    for i in range(days * 24 * 60):
        now = T0 + timedelta(minutes=i)
        h = now.hour
        heating = (6 <= h < 8) or (16 <= h < 19) or (T < 17.5)
        sun = max(0.0, math.sin((h - 8) / 8 * math.pi)) if 8 <= h < 16 else 0.0
        T += (A * (out - T) + B * heating + C * sun) / 60
        m.see("r", now, round(T + rnd.gauss(0, noise), 2), out, heating, sun, True)
    return T


def test_learns_the_room_and_earns_trust():
    m = RoomModels({})
    simulate(m)
    a, b, c = m.s["r"]["th"]
    assert abs(a - A) < 0.02 and abs(b - B) < 0.4 and abs(c - C) < 0.4
    assert m.trusted("r") and m.view("r")["err"] < 0.1
    # from 18 to 21 with 2° outside: top = 2 + 2.4/0.06 = 42, t = -ln(21/24)/0.06 h
    want = -math.log((42 - 21) / (42 - 18)) / 0.06 * 60
    assert abs(m.minutes_to("r", 18.0, 21.0, 2.0) - want) < 20


def test_not_trusted_before_it_has_seen_enough():
    m = RoomModels({})
    simulate(m, days=1)
    assert not m.trusted("r") and m.minutes_to("r", 18.0, 21.0, 2.0) is None


def test_a_room_it_cannot_explain_is_not_trusted():
    m = RoomModels({})
    simulate(m, noise=0.5)  # a sensor jumping half a degree each minute
    assert not m.trusted("r")


def test_floor_keeps_rising_after_it_stops():
    m = RoomModels({})
    m.s["r"] = {"th": [0.05, 1, 0], "P": [[1, 0, 0], [0, 1, 0], [0, 0, 1]], "n_on": 0, "n_off": 0, "err": None, "n_err": 0, "hist": []}
    for d in range(3):
        base = T0 + timedelta(days=d)
        m.see("r", base, 21.0, 0.0, True, 0.0, True)
        for i in range(1, 200):  # stops at 21.0, rises 0.6 over the next hour, then falls
            T = 21.0 + 0.6 * min(i, 60) / 60 - 0.002 * max(0, i - 60)
            m.see("r", base + timedelta(minutes=i), T, 0.0, False, 0.0, True)
    assert abs(m.coast("r") - 0.6) < 0.05


def test_comfort_start_followed_by_its_own_time(tmp_path):
    lr = Learning(tmp_path)
    at = T0.replace(hour=17)
    # warm at 16:20 already, comfort at 17:00 - 40 min early: start 20 min later next time
    for i in range(-120, 1):
        now = at + timedelta(minutes=i)
        temp = 21.0 if i >= -40 else 19.0
        lr.see_arrival("r", now, at if i < 0 else at + timedelta(minutes=15), 21.0, temp, i >= 0, True, True)
    assert lr.ontime("r") == {"pct": 100, "n": 1} and lr.lead_extra("r") < 0
    # next day: cold at the start, warm 30 min later - started late
    at2 = at + timedelta(days=1)
    for i in range(-60, 31):
        now = at2 + timedelta(minutes=i)
        temp = 19.0 if i < 30 else 21.0
        lr.see_arrival("r", now, at2 if i < 0 else at2 + timedelta(minutes=15), 21.0, temp, i >= 0, True, True)
    assert lr.ontime("r")["pct"] < 60 and lr.lead_extra("r") > -6 + 0.3 * 30 - 1


def test_not_used_when_the_room_is_already_warmer_than_its_top():
    # A floor-heated bathroom at 21.8 °C, the model's top about 21 °C: "hardly gets there" made the warm-up 1895 min
    # per degree and it preheated all night - the model isn't used then, the learned minutes per degree are
    m = RoomModels({})
    simulate(m)
    top = 2.0 + m.s["r"]["th"][1] / m.s["r"]["th"][0]
    assert m.minutes_to("r", top + 0.5, top + 0.7, 2.0) is None
    assert m.minutes_to("r", 18.0, 21.0, 2.0) is not None


def test_a_short_comfort_that_ended_cold_counts_as_late(tmp_path):
    # The study: comfort 8-9 only, still cold when it ended - late by the whole hour, so the start moves earlier
    lr = Learning(tmp_path)
    at = T0.replace(hour=8)
    for i in range(-30, 70):
        now = at + timedelta(minutes=i)
        lr.see_arrival("r", now, at if i < 0 else None, 20.0, 18.5, 0 <= i < 60, 0 <= i < 60, True)
    assert lr.ontime("r")["pct"] == 0 and lr.lead_extra("r") > 0


def test_a_radiator_warm_up_carries_on_once_begun():
    from heat_pilot import plan

    room = {"area_id": "r", "name": "R", "kind": "office", "heating": "radiator", "windows": [], "presence": []}
    cfg = {"comfort": 20.0, "setback": 18.0, "night": 18.0, "day_from": 7, "day_to": 22}
    now = datetime(2026, 11, 29, 7, 50, tzinfo=timezone.utc)
    args = (room, cfg, {}, now, False, None, [8], 19.9, 12.0, False, False, False, False, None, False, False, None, 0, False)
    assert plan.target(*args, {})["why"] != "preheat"  # 0.1° short: hardly any lead - not yet
    assert plan.target(*args, {"preheat_for": now.replace(hour=8, minute=0).isoformat()})["why"] == "preheat"  # begun: carries on
