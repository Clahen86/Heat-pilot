"""2026-12-23: two Aqara E1 valves quiet for hours in a steady room were taken for a dead radio, and Zigbee2MQTT was
restarted - every Zigbee device in the house dropped out, about three times a day. Heat Pilot no longer restarts a
radio, and an E1 counts as fallen off only after 12 quiet hours."""

from datetime import datetime, timedelta, timezone

from heat_pilot import watchdog

NOW = datetime(2026, 12, 23, 9, 0, tzinfo=timezone.utc)


def _room(brand):
    return [{"area_id": "krea", "name": "Krea", "thermostats": [{"entity_id": "climate.krea", "brand": brand, "platform": "mqtt"}]}]


def _states(hours):
    seen = (NOW - timedelta(hours=hours)).isoformat()
    return {"climate.krea": {"state": "heat", "last_reported": seen, "attributes": {"temperature": 20}}}


def _bad(brand, hours):
    return watchdog.disobeying(_room(brand), {}, _states(hours), {}, lambda v: v, lambda a: True, None, NOW)


def test_a_quiet_e1_is_not_taken_for_gone():
    assert _bad("Aqara E1", 5) == []
    assert _bad("Aqara E1", 13) == [("Krea", "climate.krea", "mqtt")]


def test_other_valves_keep_the_3_hours():
    assert _bad("Aqara W600", 4) == [("Krea", "climate.krea", "mqtt")]


def test_heat_pilot_never_restarts_a_radio():
    import inspect

    from heat_pilot import engine

    src = inspect.getsource(engine)
    assert "watchdog.restart(" not in src and "not_obeying_restart" not in src
