"""The boiler / heat pump / zone relay on when a room needs heat, off when none does - never cycling."""
from datetime import datetime, timedelta, timezone

from heat_pilot import demand

NOW = datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc)
COLD = {"want": {"temp": 21.0}, "temp": 20.0, "devices": []}
WARM = {"want": {"temp": 21.0}, "temp": 21.3, "devices": []}


def test_on_while_a_room_asks_off_when_none_and_minimum_times():
    cfg, state = {"entity": "switch.kedel", "mode": "control"}, {}
    st = {"switch.kedel": {"state": "off"}}
    d = demand.decide(cfg, {"bad": COLD, "stue": WARM}, {"bad": "Bad"}, st, state, NOW)
    assert d["on"] and d["rooms"] == ["Bad"] and d["calls"][0]["service"] == "turn_on"
    st = {"switch.kedel": {"state": "on"}}
    d = demand.decide(cfg, {"bad": WARM}, {}, st, state, NOW + timedelta(minutes=2))
    assert not d["on"] and d["calls"] == [] and d.get("waits")  # runs its 6 minutes first
    d = demand.decide(cfg, {"bad": WARM}, {}, st, state, NOW + timedelta(minutes=7))
    assert d["calls"][0]["service"] == "turn_off"


def test_keeps_asking_until_just_over():
    state = {"asking": ["bad"]}
    nearly = {"want": {"temp": 21.0}, "temp": 21.05, "devices": []}
    assert demand.decide({"entity": "switch.k"}, {"bad": nearly}, {}, {"switch.k": {"state": "on"}}, state, NOW)["on"]


def test_shadow_sends_nothing_and_handback_turns_on():
    d = demand.decide({"entity": "climate.boiler"}, {"bad": COLD}, {}, {"climate.boiler": {"state": "off"}}, {}, NOW)
    assert d["on"] and d["calls"] == []
    assert demand.handback({"entity": "climate.boiler"}, {"climate.boiler": {"state": "off"}})[0]["data"]["hvac_mode"] == "heat"
    assert demand.handback({"entity": "climate.boiler"}, {"climate.boiler": {"state": "heat"}}) == []


def test_candidates_by_name():
    st = {"switch.kedel_relae": {"attributes": {"friendly_name": "Kedel relæ"}}, "switch.tv": {}, "climate.stue": {}}
    assert [c["entity_id"] for c in demand.candidates(st)] == ["switch.kedel_relae"]
