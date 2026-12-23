"""2026-12-23: a W600 on floor heating kept its valve ~19 % open with the room a degree under 22 °C all day - it opens
fast only after a setpoint change. Heat Pilot asks 2° more until the room is close, then back."""

from datetime import datetime, timedelta, timezone

from heat_pilot.engine import Pilot

T0 = datetime(2026, 12, 23, 6, 0, tzinfo=timezone.utc)


def _e():
    return Pilot.__new__(Pilot)


def test_pushed_after_45_minutes_under_with_a_shut_valve():
    e = _e()
    assert not e._push("bad", T0, 20.9, 22.0, 19.0)
    assert not e._push("bad", T0 + timedelta(minutes=30), 20.9, 22.0, 19.0)
    assert e._push("bad", T0 + timedelta(minutes=46), 20.9, 22.0, 19.0)
    assert e._push("bad", T0 + timedelta(minutes=90), 21.5, 22.0, 60.0)  # stays on while the room climbs
    assert not e._push("bad", T0 + timedelta(minutes=120), 21.85, 22.0, 70.0)  # close: back to 22


def test_not_pushed_with_an_open_valve_or_no_position():
    e = _e()
    for m in (0, 60):
        assert not e._push("k", T0 + timedelta(minutes=m), 20.9, 22.0, 79.0)
        assert not e._push("e1", T0 + timedelta(minutes=m), 20.9, 22.0, None)


def test_a_lower_target_ends_the_push():
    e = _e()
    e._push("bad", T0, 20.9, 22.0, 19.0)
    assert e._push("bad", T0 + timedelta(minutes=50), 20.9, 22.0, 19.0)
    assert not e._push("bad", T0 + timedelta(minutes=60), 20.9, 20.0, 19.0)  # night
