"""A water floor heating's plan didn't jump up and down: short breaks stay warm, a warm-up once begun carries on."""
from datetime import datetime, timedelta, timezone

from heat_pilot import plan

TZ = timezone(timedelta(hours=1))


def test_fill_gaps_only_short_breaks():
    assert plan.fill_gaps([7, 8, 11, 12]) == [7, 8, 9, 10, 11, 12]  # 2 empty hours: filled
    assert plan.fill_gaps([7, 8, 13, 14]) == [7, 8, 13, 14]  # 4 empty hours: left
    assert plan.fill_gaps(None) is None and plan.fill_gaps([]) == []


def test_floor_warm_up_does_not_jump_in_the_forecast():
    room = {"area_id": "bad", "heating": "floor"}
    cfg = {"comfort": 22, "setback": 18}
    hours = {d: list(range(7, 9)) + list(range(15, 22)) for d in range(7)}
    now = datetime(2026, 12, 9, 2, 0, tzinfo=TZ)
    out = plan.forecast(room, cfg, now, hours, 20.0, 90.0, {"cold_snap": True}, outdoor_at=lambda t: 0.0, loss=0.05)
    whys = [x["why"] for x in out if x["t"] < datetime(2026, 12, 9, 7, 0, tzinfo=TZ).isoformat()]
    first = whys.index("preheat") if "preheat" in whys else None
    assert first is not None
    assert all(w == "preheat" for w in whys[first:])  # once begun, no drop back before comfort


def test_radiator_rooms_are_unchanged():
    assert plan.floor_min({"heating": "radiator"}, plan.defaults({"heating": "radiator"})) is None
