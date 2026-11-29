"""Is a radiator heating right now - also when its valve doesn't say so - and how far open is it?

Many valves report "heating" / "idle" (hvac_action). Others never do: an Aqara E1 has no running state at all, so a
room with one looked as if it never heated (it never learned how fast it warms, and took the radiator's heat for the
sun's - 8 of 11 rooms here, November 2026). Then, in this order:

1. its valve position, where the valve tells it (a W600, a Sonoff TRVZB, Danfoss Ally's pi_heating_demand): open is heating
2. else worked out: the valve set to heat with its setpoint above the room - it heats until the room gets there

A valve that says neither and can't be worked out (off, no setpoint) is not heating.
"""

from __future__ import annotations

from typing import Any, Callable

OPEN_PCT = 10.0  # a valve open this much or more is letting water through
CALL_DEG = 0.3   # a setpoint this far above the room: the valve opens
POSITION_SUFFIXES = ("_position", "_valve_position", "_pi_heating_demand", "_valve_opening_degree", "_heating_demand")


def position(states: dict[str, Any], climate: str) -> float | None:
    """How far open the valve is (%), from the sensor beside the thermostat (sensor.<name>_position and the like) or
    an attribute of the thermostat itself - None when it doesn't tell."""
    base = climate.split(".", 1)[-1]
    for suf in POSITION_SUFFIXES:
        s = states.get(f"sensor.{base}{suf}") or {}
        try:
            v = float(s.get("state"))
        except (TypeError, ValueError):
            continue
        if 0 <= v <= 100:
            return v
    a = (states.get(climate) or {}).get("attributes") or {}
    for k in ("valve_position", "pi_heating_demand", "position"):
        v = a.get(k)
        if isinstance(v, (int, float)) and 0 <= v <= 100:
            return float(v)
    return None


def heating(states: dict[str, Any], thermostats: list[dict[str, Any]], room_temp: float | None,
            to_c: Callable[[Any], float | None]) -> bool:
    """One of the room's valves is heating: as it says, else by its valve position, else worked out."""
    for th in thermostats:
        e = th["entity_id"]
        s = states.get(e) or {}
        a = s.get("attributes") or {}
        action = a.get("hvac_action")
        if action is not None:
            if action in ("heating", "preheating"):
                return True
            continue  # it says idle / off: believed
        if s.get("state") in ("off", "unavailable", "unknown", None):
            continue
        pos = position(states, e)
        if pos is not None:
            if pos >= OPEN_PCT:
                return True
            continue
        sp = to_c(a.get("temperature"))
        # what the valve itself regulates on (its own sensor, or the room's when it is sent to it) - not a room sensor
        # it never sees: a valve content at 21° on its own reading doesn't heat because the room says 19°
        cur = to_c(a.get("current_temperature"))
        cur = cur if cur is not None else room_temp
        if sp is not None and cur is not None and sp - cur >= CALL_DEG:
            return True
    return False


def room_position(states: dict[str, Any], thermostats: list[dict[str, Any]]) -> float | None:
    """The most open valve in the room (%) - None when none of them tells."""
    got = [p for th in thermostats if (p := position(states, th["entity_id"])) is not None]
    return max(got) if got else None
