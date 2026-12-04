"""Where the heat comes from - and what that means for when and how to heat.

District heating: the bill has a bonus or a penalty for cooling - how much the water cools in the house (supply
minus return). A heat meter in Home Assistant (Kamstrup, Danfoss, Landis+Gyr, Sensus … via an IR reader, M-Bus
or the utility) with a supply and a return temperature is found by itself. Shown: the cooling now and over the
day (weighted by the water that ran, the way utilities settle it), and the bonus or penalty it is heading for.
When cooling is poor, heating up is spread out: rooms warm gently over a longer time instead of every valve wide
open at once - which lowers the return temperature.

Electric heating and heat pumps: rooms heated by electricity follow the price - a little warmer in the cheapest
hours and a little cooler in the dearest, always within the comfort band. The price comes from the same
integrations Energy Pilot reads (Nordpool, Energi Data Service, Strømligning, Tibber, Octopus …).
"""

from __future__ import annotations

from datetime import datetime, timedelta
import re
from typing import Any, Callable
from zoneinfo import ZoneInfo

from . import pricefeed

PRICE_PLATFORMS = ("stromligning", "nordpool", "energidataservice", "tibber", "octopus_energy", "entsoe", "easyenergy",
                   "frank_energie", "awattar", "zonneplan_one", "amber", "elering")
HEAT_PUMP_PLATFORMS = ("daikin", "daikin_onecta", "melcloud", "mitsubishi", "panasonic_cc", "aquarea", "nibe_heatpump",
                       "myuplink", "mypyllant", "vicare", "sensibo", "gree", "midea_ac_lan", "fujitsu_hvac", "toshiba_ac",
                       "lg_thinq", "samsung_ac", "nilan", "thermia", "stiebel_eltron", "ochsner", "idm_heatpump")
SUPPLY = re.compile(r"supply|forward|flow_temp|fremløb|fremlob|frem_temp|vorlauf|framledning|tillopp|temperature_1|t1\b", re.I)
RETURN = re.compile(r"return|retur|rücklauf|rucklauf|returledning|temperature_2|t2\b", re.I)
FLOW = re.compile(r"flow_rate|flow|gennemstrømning|durchfluss|volume_flow", re.I)
VOLUME = re.compile(r"volume|m3|vandmængde|volumen", re.I)
STATS = re.compile(r"avg|average|mean|gennemsnit|durchschnitt|\bmin\b|_min_|min_|\bmax\b|_max_|max_|month|year|week|day\b|daily|"
                   r"monthly|yearly|weekly|måned|maned|år\b|total|peak|target|setpoint", re.I)
DH_WORDS = re.compile(r"kamstrup|multical|heat_meter|varmemåler|varmemaler|fjernvarme|district|wärmezähler|fernwärme|"
                      r"fjärrvärme|sensus|landis|ultrego|sharky|qundis|danfoss_sonometer|sonometer|heat_energy", re.I)


def find_heat_meter(entities: list[dict[str, Any]], devices: list[dict[str, Any]], states: dict[str, Any]) -> dict[str, str] | None:
    """A device with both a supply and a return temperature (and preferably flow/volume) - a district heating meter."""
    devs = {d["id"]: d for d in devices}
    by_dev: dict[str, list[str]] = {}
    for e in entities:
        if e["entity_id"].startswith("sensor.") and e.get("device_id") and not e.get("disabled_by") and e["entity_id"] in states:
            by_dev.setdefault(e["device_id"], []).append(e["entity_id"])
    best = None
    for dev, ents in by_dev.items():
        def first(pat, cls=None, unit=None):
            # The live value: never an average, a minimum or a maximum over a day/month/year (Kamstrup readers have
            # "Avg Temperature 1 (Month)" beside "Temperature 1 Supply"); names that say supply/return first.
            live = [x for x in sorted(ents) if not STATS.search(x + " " + str((states[x].get("attributes") or {}).get("friendly_name", "")))]
            live.sort(key=lambda x: not re.search(r"supply|forward|fremløb|fremlob|vorlauf|return|retur|rücklauf", x, re.I))
            for x in live:
                a = states[x].get("attributes") or {}
                text = f"{x} {a.get('friendly_name', '')}"
                if pat.search(text) and (cls is None or a.get("device_class") == cls) and \
                        (unit is None or str(a.get("unit_of_measurement") or "").lower() in unit):
                    return x
            return None
        sup = first(SUPPLY, "temperature")
        ret = first(RETURN, "temperature")
        if not (sup and ret) or sup == ret:
            continue
        d = devs.get(dev) or {}
        named = DH_WORDS.search(" ".join(str(d.get(k) or "") for k in ("manufacturer", "model", "name")) + " " + " ".join(ents))
        out = {"supply": sup, "return": ret, "flow": first(FLOW, None, ("m³/h", "m3/h", "l/h", "l/min")),
               "volume": first(VOLUME, None, ("m³", "m3")), "device": dev,
               # the heat it has delivered (GJ, MWh, kWh) - for what Heat Pilot really saves (measured.py)
               "energy": _energy(ents, states)}
        if named or out["flow"] or out["volume"]:
            if best is None or named:
                best = out
    return best


def _energy(ents: list[str], states: dict[str, Any]) -> str | None:
    """The meter's heat counter (GJ, MWh, kWh, always rising) - "total" in its name is fine here, unlike for temperatures."""
    for x in sorted(ents):
        a = states[x].get("attributes") or {}
        if a.get("device_class") == "energy" and a.get("state_class") in ("total_increasing", "total") \
                and str(a.get("unit_of_measurement") or "").lower() in ("gj", "mwh", "kwh") \
                and not re.search(r"cool|køl|kuehl|kühl|month|year|day\b|daily", x, re.I):
            return x
    return None


def _num(states: dict[str, Any], e: str | None) -> float | None:
    """A number - a temperature in °F is turned into °C (supply/return in American homes)."""
    s = states.get(e or "") or {}
    try:
        v = float(s.get("state"))
    except (TypeError, ValueError):
        return None
    if "F" in str((s.get("attributes") or {}).get("unit_of_measurement") or "") and "°" in str((s.get("attributes") or {}).get("unit_of_measurement")):
        v = (v - 32) * 5 / 9
    return v


class Cooling:
    """The day's cooling weighted by the water that ran (supply - return), kept a minute at a time."""

    def __init__(self, state: dict[str, Any]) -> None:
        self.s = state.setdefault("cooling", {})
        self._vol: float | None = None
        self._last_t: float | None = None

    def see(self, meter: dict[str, str] | None, states: dict[str, Any], now: datetime, buffer: bool = False) -> dict[str, Any] | None:
        """buffer: floors were asked to take extra heat this minute - kept apart, to see whether it really helps."""
        if not meter:
            return None
        if self.s.get("_meter") != meter["supply"]:
            # Another sensor than before (or the wrong one was used): what was kept is not this meter's.
            for k in [k for k in self.s if not k.startswith("_")]:
                self.s.pop(k, None)
            self.s["_meter"] = meter["supply"]
            self._vol = None
        sup, ret = _num(states, meter["supply"]), _num(states, meter["return"])
        if sup is None or ret is None:
            return None
        # One way of weighing per meter, never a mix: the water that ran (volume) if the meter counts it, else its flow
        # over the time since the last look, else each minute alike. A minute without its reading is left out.
        ts = now.timestamp()
        dt_h = min(0.1, (ts - self._last_t) / 3600) if self._last_t else 0.0
        self._last_t = ts
        if meter.get("volume"):
            vol = _num(states, meter.get("volume"))
            if vol is None:
                return {"supply": sup, "return": ret, "now": round(sup - ret, 1)}
            weight = max(0.0, vol - self._vol) if self._vol is not None and vol - self._vol < 5 else 0.0  # (a reset or a jump: not water)
            self._vol = vol
        elif meter.get("flow"):
            fl = _num(states, meter.get("flow"))
            if fl is None:
                return {"supply": sup, "return": ret, "now": round(sup - ret, 1)}
            weight = max(0.0, fl) * dt_h
        else:
            weight = 1.0
        day = self.s.setdefault(now.date().isoformat(), {"w": 0.0, "wdt": 0.0, "wret": 0.0})
        day["w"] += weight
        day["wdt"] += weight * (sup - ret)
        day["wret"] += weight * ret
        part = day.setdefault("b" if buffer else "n", [0.0, 0.0, 0])  # water, water × cooling, minutes
        part[0] += weight
        part[1] += weight * (sup - ret)
        part[2] += 1
        for old in sorted(k for k in self.s if not k.startswith("_"))[:-400]:
            self.s.pop(old, None)
        return {"supply": sup, "return": ret, "now": round(sup - ret, 1)}

    def period(self, days: list[str]) -> float | None:
        w = sum(self.s[d]["w"] for d in days if d in self.s)
        return round(sum(self.s[d]["wdt"] for d in days if d in self.s) / w, 1) if w > 0 else None

    def summary(self, now: datetime, need: float | None, penalty: float | None, bonus: float | None) -> dict[str, Any]:
        today = now.date().isoformat()
        days = sorted(k for k in self.s if not k.startswith("_"))
        year = [d for d in days if d.startswith(str(now.year))]
        out = {"today": self.period([today]), "week": self.period(days[-7:]), "year": self.period(year), "need": need}
        if need is not None and out["year"] is not None:
            diff = out["year"] - need
            out["per_mwh"] = round(diff * (bonus or 0) if diff > 0 else diff * (penalty or 0), 2)  # + bonus, - penalty
        return out


    def buffer_helps(self) -> bool | None:
        """Does letting the floors take extra heat really cool the water better? Over the last 14 days: None until
        10 hours of each are seen, then True only if the water came back cooler while it was done."""
        days = sorted(k for k in self.s if not k.startswith("_"))[-14:]
        b = [sum(x) for x in zip(*[self.s[d].get("b", [0.0, 0.0, 0]) for d in days])] if days else [0, 0, 0]
        n = [sum(x) for x in zip(*[self.s[d].get("n", [0.0, 0.0, 0]) for d in days])] if days else [0, 0, 0]
        if b[2] < 600 or n[2] < 600 or b[0] <= 0 or n[0] <= 0:
            return None
        return b[1] / b[0] > n[1] / n[0] + 0.5


def poor_cooling(info: dict[str, Any] | None, need: float | None) -> bool:
    return bool(info and need and info.get("today") is not None and info["today"] < need - 2)


def find_price(entities: list[dict[str, Any]], states: dict[str, Any], tz: ZoneInfo) -> str | None:
    now = datetime.now(tz)
    day0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
    for e in sorted(entities, key=lambda x: x["entity_id"]):
        if e.get("platform") in PRICE_PLATFORMS and e["entity_id"].startswith("sensor.") and e["entity_id"] in states:
            if len(pricefeed.parse(states[e["entity_id"]].get("attributes") or {}, tz, day0)) >= 12:
                return e["entity_id"]
    return None


def cop(outdoor: float | None, humidity: float | None = None) -> float:
    """About how many kWh of heat an air-source heat pump gives per kWh of power at this outdoor temperature: about
    half the ideal (Carnot) for heat delivered at ~35 °C, between 1.5 and 5.5 - and some 15 % less in the raw, humid
    weather around freezing, when the outdoor unit has to defrost (field studies: up to 17 %)."""
    if outdoor is None:
        return 3.0
    c = max(1.5, min(5.5, 0.5 * (273.15 + 35.0) / max(5.0, 35.0 - outdoor)))
    if humidity is not None and humidity >= 80 and -3.0 <= outdoor <= 6.0:
        c *= 0.85
    return round(c, 2)


def price_level(prices: dict[datetime, float], now: datetime, cop_at: Callable[[datetime], float] | None = None,
                min_spread: float = 0.10) -> str | None:
    """The hour now against the coming day: "cheap" (cheapest quarter), "dear" (dearest quarter) or "mid".

    cop_at: for a heat pump, what an hour really costs is its price divided by how well the pump works then - a cheap
    hour at -8° can cost more heat than a dearer one at +5°. min_spread: when the cheapest and dearest quarter are
    closer than this (a share of the average), moving heat isn't worth the extra it leaks out while stored."""
    cost = {k: v / (cop_at(k) if cop_at else 1.0) for k, v in prices.items()}
    ahead = sorted(v for k, v in cost.items() if now.replace(minute=0, second=0, microsecond=0) <= k < now + timedelta(hours=24))
    past = [k for k in cost if k <= now]
    if len(ahead) < 8 or not past:
        return None
    cur = cost[max(past)]
    lo, hi = ahead[len(ahead) // 4], ahead[(3 * len(ahead)) // 4]
    mean = sum(ahead) / len(ahead)
    if hi - lo < max(0.01, min_spread * abs(mean)):
        return "mid"  # a flat tariff (or nearly): no hour is worth storing heat for
    return "cheap" if cur <= lo else "dear" if cur >= hi else "mid"


def is_heat_pump(room: dict[str, Any]) -> bool:
    return room.get("heating") == "heatpump" or (room.get("heating") != "electric" and any(
        t.get("platform") in HEAT_PUMP_PLATFORMS for t in room.get("thermostats") or []))


def is_electric(room: dict[str, Any]) -> bool:
    if room.get("heating") in ("heatpump", "electric"):
        return True
    return any(t.get("platform") in HEAT_PUMP_PLATFORMS for t in room.get("thermostats") or [])
