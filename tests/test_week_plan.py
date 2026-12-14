"""The room's own week (drawn in its page) or a Home Assistant Schedule helper: its hours win those days."""
from heat_pilot.engine import Pilot, schedule_hours


def test_schedule_helper_blocks_as_hours():
    week = {"monday": [{"from": "06:30:00", "to": "08:00:00"}, {"from": "17:00:00", "to": "22:15:00"}], "sunday": [{"from": "08:00:00", "to": "00:00:00"}]}
    h = schedule_hours(week)
    assert h[0] == [6, 7, 17, 18, 19, 20, 21] and h[6] == list(range(8, 24)) and h[2] == []


def test_own_week_and_helper():
    p = Pilot.__new__(Pilot)
    assert p.week_hours({"schedule": {"0": [7, 8, 99], "5": []}}) == {0: [7, 8], 5: []}
    p._sched_cache = {"schedule.kids": {0: [15, 16]}}
    assert p.week_hours({"schedule": {"0": [7]}, "schedule_entity": "schedule.kids"}) == {0: [15, 16]}
    assert p.week_hours({}) == {}
