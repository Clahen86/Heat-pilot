"""The boiler, heat pump or zone relay turned on when a room needs heat - and off when none does.

Many homes have one heat source behind all the valves: opening a valve does nothing while the boiler (or its zone
valve, its circulation pump) is off. Heat Pilot sums up what the rooms need: a room asks for heat when it is more than
0.3 °C under what it wants (and keeps asking until it is 0.1 °C over), or when its own thermostat says it is heating.
The source is turned on while any room asks, and off when none does - never shorter than MIN_RUN_MIN on or
MIN_OFF_MIN off, so a boiler or heat pump doesn't cycle.

The source is a switch, an input_boolean or a climate entity (the boiler's own thermostat: heat / off). It starts in
shadow like everything else; when control is turned off again, it is turned back on (heat), so the house is never left
without heat.
"""

from __future__ import annotations

from datetime import datetime
import re
from typing import Any

MIN_RUN_MIN = 6
MIN_OFF_MIN = 6
ASK_UNDER = 0.3
STOP_OVER = 0.1
WORDS = re.compile(r"boiler|kedel|kjel|panna|heizung|chaudi[eè]re|ketel|furnace|varmepumpe|v[äa]rmepump|w[äa]rmepumpe|heat_?pump|"
                   r"zone|zone_?valve|zoneventil|cirkulation|circulation|umw[äa]lz|pump|shunt|fyr|gasfyr|oliefyr|burner|br[äe]nner", re.I)


def candidates(states: dict[str, Any]) -> list[dict[str, str]]:
    """What could be the heat source's on/off: switches, input_booleans and climate entities that are named like one."""
    out = []
    for e, s in states.items():
        if not e.startswith(("switch.", "input_boolean.", "climate.")):
            continue
        name = (s.get("attributes") or {}).get("friendly_name") or e
        if WORDS.search(f"{e} {name}"):
            out.append({"entity_id": e, "name": name})
    return sorted(out, key=lambda x: x["name"].lower())


def asks(n: dict[str, Any], asked_before: bool) -> bool:
    """Does this room need heat now? (A room off for a window or summer never does.)"""
    w, t = n.get("want") or {}, n.get("temp")
    if w.get("temp") is None:
        return False
    if any(d.get("action") == "heating" for d in n.get("devices") or []):
        return True
    if t is None:
        return False
    return t < w["temp"] - ASK_UNDER or (asked_before and t < w["temp"] + STOP_OVER)


def is_on(e: str, states: dict[str, Any]) -> bool | None:
    st = (states.get(e) or {}).get("state")
    if st in (None, "unavailable", "unknown"):
        return None
    return st != "off"


def calls(e: str, on: bool) -> list[dict[str, Any]]:
    dom = e.split(".")[0]
    if dom == "climate":
        return [{"domain": "climate", "service": "set_hvac_mode", "data": {"entity_id": e, "hvac_mode": "heat" if on else "off"}}]
    return [{"domain": dom, "service": "turn_on" if on else "turn_off", "data": {"entity_id": e}}]


def decide(cfg: dict[str, Any], rooms: dict[str, dict[str, Any]], names: dict[str, str], states: dict[str, Any],
           state: dict[str, Any], now: datetime) -> dict[str, Any] | None:
    """{"on": wanted, "rooms": the rooms asking, "calls": what to send (only in control), "mode", "entity"}.
    state keeps which rooms asked last minute and when the source was last switched."""
    e = cfg.get("entity") or ""
    if not e or e not in states:
        return None
    before = set(state.get("asking") or [])
    asking = sorted(a for a, n in rooms.items() if asks(n, a in before))
    state["asking"] = asking
    want = bool(asking)
    cur = is_on(e, states)
    mode = cfg.get("mode") or "shadow"
    out = {"entity": e, "mode": mode, "on": want, "now_on": cur, "rooms": [names.get(a, a) for a in asking], "calls": []}
    if mode != "control" or cur is None or cur == want:
        return out
    # the last change seen on the source itself counts too (switched by hand, by its own thermostat, before a restart)
    seen = [x for x in (state.get("switched"), (states.get(e) or {}).get("last_changed")) if x]
    since = max(seen, key=lambda x: datetime.fromisoformat(x)) if seen else None
    if since:
        mins = (now - datetime.fromisoformat(since)).total_seconds() / 60
        if mins < (MIN_RUN_MIN if cur else MIN_OFF_MIN):
            out["waits"] = True  # just switched: it runs (or rests) its minimum first
            return out
    state["switched"] = now.isoformat()
    out["calls"] = calls(e, want)
    return out


def handback(cfg: dict[str, Any], states: dict[str, Any]) -> list[dict[str, Any]]:
    """Back to shadow: the heat source on again, so the house is never left without heat."""
    e = cfg.get("entity") or ""
    if not e or is_on(e, states) is not False:
        return []
    return calls(e, True)
