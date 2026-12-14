"""The heat source itself: a heat pump's or a boiler's heating curve, tuned slowly to the lowest that keeps the rooms warm.

A heat pump gives about 2 % more heat per kWh for each degree lower its water runs (field data: ~30 °C water gives a
yearly efficiency of ~4.4, ~40 °C only ~3.4) - and most curves are set higher than the house needs. A boiler also
burns better on cooler water (it condenses). So, when Home Assistant can set the curve (a "heating curve", "curve
offset" or "parallel shift" number on the heat pump or boiler), it is judged once a night from the day before:

- a room stayed cold although its valve was wide open: the water is too cool - one step up
- every room was warm and no valve needed to open far: the water is warmer than needed - one step down
- otherwise left alone

Only one step a night, never more than three steps from where it was when Heat Pilot took over, always within the
number's own limits. In shadow (the start) it only says what it would do; back in shadow it is set back as it was.
"""

from __future__ import annotations

from datetime import datetime
import re
from typing import Any

CURVE = re.compile(r"heat(ing)?[_ ]?curve|curve[_ ]?(offset|shift|slope|parallel)|parallel[_ ]?shift|varmekurve|heizkurve|"
                   r"värmekurva|vaermekurva|courbe[_ ]?de[_ ]?chauffe|stooklijn|kurve(n)?[_ ]?(justering|forskydning|parallel)", re.I)
# A thermostat's own correction of its reading ("local temperature offset", "temperaturforskydning", "calibration")
# is never the heat source's curve - tuning it would make a valve misread its room.
NOT_CURVE = re.compile(r"local|lokal|calibrat|kalibr|temperature[_ ]?(offset|delta|correction)|temperatur[_ ]?(forskydning|"
                       r"korrektion|offset)|termostat|thermostat|trv|valve|ventil", re.I)
SOURCE_PLATFORMS = ("nibe_heatpump", "myuplink", "vicare", "mypyllant", "ebusd", "daikin_onecta", "aquarea", "panasonic_cc",
                    "melcloud", "thermia", "stiebel_eltron", "ochsner", "idm_heatpump", "bosch", "remeha", "opentherm_gw",
                    "atag", "intouch", "nefit", "luxtronik", "heishamon", "mqtt", "esphome", "modbus", "tuya")
MAX_STEPS = 3
WIDE = 90.0       # a valve this open is asking for all it can get
EASY = 60.0       # no valve needed to open further than this (95 % of the time): the water is warmer than needed
COLD_MIN = 30     # minutes a room stayed cold with its valve wide open before the water counts as too cool
JUDGE_HOUR = 4


def find(entities: list[dict[str, Any]], states: dict[str, Any]) -> dict[str, Any] | None:
    """The curve number of a heat pump or boiler - the first that looks like one."""
    for e in sorted(entities, key=lambda x: x["entity_id"]):
        eid = e["entity_id"]
        if not eid.startswith(("number.", "input_number.")) or eid not in states or e.get("disabled_by"):
            continue
        a = states[eid].get("attributes") or {}
        text = f"{eid} {a.get('friendly_name', '')} {e.get('original_name') or ''}"
        if CURVE.search(text) and not NOT_CURVE.search(text) and (eid.startswith("input_number.") or e.get("platform") in SOURCE_PLATFORMS):
            return {"entity": eid, "name": a.get("friendly_name") or eid}
    return None


def _num(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


class Plant:
    def __init__(self, state: dict[str, Any]) -> None:
        self.s = state.setdefault("plant", {})

    def see(self, now: datetime, rooms: dict[str, dict[str, Any]], outdoor: float | None) -> None:
        """Once a minute: the rooms that wanted comfort - cold with the valve wide open, and how far the valves were open."""
        day = now.date().isoformat()
        d = self.s.setdefault("days", {}).setdefault(day, {"cold": 0, "cool": 0, "valves": [], "warm_n": 0, "out": [0.0, 0]})
        minute = now.strftime("%H:%M")
        if d.get("last_min") == minute:
            return  # once a minute: a page that works it out again in between doesn't count twice
        d["last_min"] = minute
        if outdoor is not None:
            d["out"][0] += outdoor
            d["out"][1] += 1
        # Counted in minutes of the clock, not room-minutes: three cold rooms for ten minutes are ten cold minutes, not
        # thirty - the curve is only raised on half an hour that really was cold (stronger evidence before a change)
        cold = cool = warm = False
        for n in rooms.values():
            if any(dv.get("brand") == "Relay" for dv in n.get("devices") or []):
                continue  # an electric heater on a switch has nothing to do with the water's curve
            w, temp = n.get("want") or {}, n.get("temp")
            if w.get("temp") is None or temp is None or w.get("why") not in ("comfort", "comfort_evening", "occupied", "cheap", "dear", "floor"):
                continue
            v = n.get("valve")
            if temp < w["temp"] - 0.5 and ((v is not None and v >= WIDE) or (v is None and n.get("heating"))):
                cold = True
            elif temp < w["temp"] - 0.3:
                cool = True  # short of its target (valve not wide): no sign the water is too warm
            else:
                warm = True
            if v is not None and now.minute % 5 == 0:
                d["valves"] = (d["valves"] + [round(v)])[-400:]
        if cold:
            d["cold"] += 1
        elif cool:
            d["cool"] = d.get("cool", 0) + 1
        elif warm:
            d["warm_n"] += 1
        for old in sorted(self.s["days"])[:-3]:
            self.s["days"].pop(old, None)

    def judge(self, day: str) -> dict[str, Any]:
        """What the day said about the water: {"dir": +1 / -1 / 0, "why": ...}."""
        d = (self.s.get("days") or {}).get(day)
        if not d or d["out"][1] < 600:
            return {"dir": 0, "why": "little_seen"}
        if d["out"][0] / d["out"][1] >= 14:
            return {"dir": 0, "why": "mild"}  # hardly a heating day: nothing to learn about the curve
        if d["cold"] >= COLD_MIN:
            return {"dir": 1, "why": "cold"}
        vals = sorted(d["valves"])
        if d["warm_n"] >= 120 and d.get("cool", 0) < COLD_MIN and len(vals) >= 50 and vals[int(len(vals) * 0.95) - 1] < EASY:
            return {"dir": -1, "why": "easy"}
        if d["warm_n"] >= 120 and not vals and d["cold"] == 0:
            return {"dir": 0, "why": "no_valves"}  # no valve tells how far it opens: never lowered on a guess
        return {"dir": 0, "why": "right"}

    def decide(self, cfg: dict[str, Any], states: dict[str, Any], now: datetime) -> dict[str, Any] | None:
        """Once a night: the step to take (in control it is sent; in shadow it is only shown)."""
        e = cfg.get("entity")
        st = states.get(e or "") or {}
        cur = _num(st.get("state"))
        if not e or cur is None:
            return None
        a = st.get("attributes") or {}
        step = _num(a.get("step")) or 1.0
        lo, hi = _num(a.get("min")), _num(a.get("max"))
        mode = cfg.get("mode") or "shadow"
        if mode == "control" and self.s.get("base") is None:
            self.s["base"] = cur  # where it was when Heat Pilot took over: never more than MAX_STEPS from here
        base = self.s.get("base") if mode == "control" else cur
        yday = (now.replace(hour=12) - __import__("datetime").timedelta(days=1)).date().isoformat()
        if now.hour == JUDGE_HOUR and self.s.get("judged") != yday:
            self.s["judged"] = yday
            j = self.judge(yday)
            to = cur + j["dir"] * step
            to = max(base - MAX_STEPS * step, min(base + MAX_STEPS * step, to))
            if lo is not None:
                to = max(lo, to)
            if hi is not None:
                to = min(hi, to)
            self.s["last"] = {"day": yday, "dir": j["dir"], "why": j["why"], "from": cur, "to": round(to, 2), "entity": e}
        last = self.s.get("last") or {}
        if last.get("entity") not in (None, e):
            last = self.s["last"] = {}  # judged for another curve: nothing of it applies here
        out = {"entity": e, "name": cfg.get("name") or a.get("friendly_name") or e, "value": cur, "mode": mode,
               "last": last or None, "base": self.s.get("base"), "calls": []}
        # Sent while it still applies: the same curve, judged last night, still at the value it was judged from (so it
        # goes again next minute if it didn't take, and never once it has), and within the limits as they are now.
        fresh = last.get("day") == yday and now.hour >= JUDGE_HOUR
        if mode == "control" and fresh and last.get("to") is not None and last.get("from") == cur and last["to"] != cur:
            to = max(base - MAX_STEPS * step, min(base + MAX_STEPS * step, last["to"]))
            to = max(lo, to) if lo is not None else to
            to = min(hi, to) if hi is not None else to
            if to != cur:
                out["calls"] = [{"domain": e.split(".")[0], "service": "set_value", "data": {"entity_id": e, "value": to}}]
        return out

    def letting_go(self, cfg: dict[str, Any]) -> dict[str, Any]:
        """Taking back control: what to set back (the curve and where it was) - kept apart before anything is forgotten."""
        out = {**cfg, "base": self.s.pop("base", None)}
        self.s.pop("last", None)
        return out

    def handback(self, cfg: dict[str, Any], states: dict[str, Any]) -> list[dict[str, Any]]:
        """Back to shadow: the curve as it was when Heat Pilot took over."""
        base, e = cfg.get("base", self.s.get("base")), cfg.get("entity")
        if base is None or not e or _num((states.get(e) or {}).get("state")) == base:
            return []
        return [{"domain": e.split(".")[0], "service": "set_value", "data": {"entity_id": e, "value": base}}]
