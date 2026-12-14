"""What each room should be now - and why. Shadow first: this is only worked out and shown.

The order, highest first:
1. A window or door open for a few minutes: heating off (no heating the garden).
2. Someone turned the thermostat: their temperature, for a while.
3. Everyone away (no movement in the house for an hour, daytime): at most the away temperature.
4. Comfort in the room's hours (learned from when it is used, or as set) - and heating started in time before them,
   from the learned minutes per degree. Otherwise the setback, and at night the night temperature.
Always within the frost guard and the room's own limits.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Callable

# Starting points by kind of room - changed by the user, later learned.
COMFORT = {"living": 21.0, "kitchen": 20.0, "bedroom": 19.0, "kids": 20.0, "bathroom": 22.0, "office": 20.5, "other": 20.0}
NIGHT = {"bedroom": 18.0, "bathroom": 19.0}
DAY_HOURS = {"living": (6, 22), "kitchen": (6, 22), "bedroom": (6, 8), "kids": (6, 21), "bathroom": (5, 22),
             "office": (7, 18), "other": (6, 22)}
SETBACK = 18.0
NIGHT_FROM = 22  # night: from this hour …
NIGHT_TO = 6     # … to this one (both chosen in the settings)
AWAY = 17.0
HOLIDAY = 15.0
PRICE_FLEX = 1.0  # degrees up in the cheapest hours / down in the dearest (electric heating)
SUN_TRUST = 0.7  # of the sun forecast before a comfort time, this share is counted on when starting the heat
FLOOR_DROP = 2.0  # water floor heating is slow (a concrete floor takes hours): never more than this below comfort


FLOOR_GAP_H = 3  # water floor heating: a break in the used hours this short stays warm (the floor can't follow it)


def fill_gaps(hours: list[int] | None, max_gap: int = FLOOR_GAP_H) -> list[int] | None:
    """The used hours with short breaks filled: 7-8 and 11-12 used, 9-10 empty -> 7-12. For a water floor heating
    only - a concrete floor takes hours to cool and warm, so dropping back for an hour or two only makes the plan jump."""
    if not hours:
        return hours
    hs = sorted(set(hours))
    out = set(hs)
    for a, b in zip(hs, hs[1:]):
        if 1 < b - a <= max_gap + 1:
            out.update(range(a + 1, b))
    return sorted(out)


def floor_min(room: dict[str, Any], c: dict[str, Any]) -> float | None:
    """The lowest a water floor heating goes - None for radiators and electric floor heating (fast: set back freely)."""
    if room.get("heating") != "floor" or room.get("floor_kind") == "electric":
        return None
    return c["comfort"] - float(c.get("floor_drop", FLOOR_DROP))
FROST = 7.0
WINDOW_MIN = 5
AWAY_MIN = 60
MANUAL_MIN = 60


def defaults(room: dict[str, Any]) -> dict[str, Any]:
    kind = room.get("kind") or "other"
    start, end = DAY_HOURS.get(kind, (6, 22))
    return {"comfort": COMFORT.get(kind, 20.0), "setback": SETBACK, "night": NIGHT.get(kind, SETBACK),
            "day_from": start, "day_to": end, "away": AWAY, "holiday": HOLIDAY}


def _minutes_open(states: dict[str, Any], entity: str, now: datetime) -> float | None:
    s = states.get(entity) or {}
    if s.get("state") != "on":
        return None
    try:
        since = datetime.fromisoformat(s["last_changed"])
    except (KeyError, ValueError, TypeError):
        return 0.0
    return (now - since).total_seconds() / 60


def comfort_at(c: dict[str, Any], hours: list[int] | None, t: datetime) -> bool:
    """A comfort hour: learned when it is, else the room's own hours."""
    if hours is not None:
        return t.hour in hours
    h = t.hour + t.minute / 60
    return c["day_from"] <= h < c["day_to"]


def base(c: dict[str, Any], hours: list[int] | None, t: datetime) -> tuple[float, str]:
    if comfort_at(c, hours, t):
        ev = c.get("evening")
        if ev is not None and c.get("evening_from", 15) <= t.hour < c.get("evening_to", 22):
            return float(ev), "evening"  # a warmer (or cooler) evening, e.g. the living room at 22° from 15 to 22
        return c["comfort"], "comfort"
    h = t.hour + t.minute / 60
    return (c["night"], "night") if (h >= NIGHT_FROM or h < NIGHT_TO) else (c["setback"], "setback")


def next_comfort(c: dict[str, Any], hours: list[int] | None, now: datetime, within_h: int = 8,
                 by_day: dict[int, list[int] | None] | None = None) -> datetime | None:
    """The next quarter (after the one now) that is a comfort time - each day's own learned hours when by_day is given
    (past midnight it is tomorrow's hours that count, not today's)."""
    u = _quarter_utc(now)
    for _ in range(within_h * 4):
        u += timedelta(minutes=15)  # counted on real time: the autumn night's repeated hour is neither skipped nor gone back to
        t = u.astimezone(now.tzinfo) if now.tzinfo else u
        if comfort_at(c, by_day.get(t.weekday(), hours) if by_day is not None else hours, t):
            return t
    return None


def _quarter_utc(now: datetime) -> datetime:
    """The quarter hour now starts in, as a moment (UTC) - wall-clock steps go wrong where the clock jumps."""
    if now.tzinfo is None:
        return now.replace(minute=now.minute // 15 * 15, second=0, microsecond=0)
    u = now.astimezone(timezone.utc)
    local_q = now.minute // 15 * 15
    return u.replace(second=0, microsecond=0) - timedelta(minutes=now.minute - local_q)


def comfort_temp(c: dict[str, Any], hours: list[int] | None, t: datetime) -> float:
    """The temperature wanted at a comfort time - the warmer evening when it falls in the evening."""
    v, why = base(c, hours, t)
    return v if why in ("comfort", "evening") else c["comfort"]


def target(room: dict[str, Any], cfg: dict[str, Any], states: dict[str, Any], now: datetime,
           house_away: bool, manual: dict[str, Any] | None, hours: list[int] | None = None,
           temp: float | None = None, rate: float | None = None, occupied: bool = False, shower: bool = False,
           sun: bool = False, summer: bool = False, holiday: str | None = None, owner_away: bool = False,
           coming: bool = False, price: str | None = None, spread: bool = False, cooling: bool = False,
           extra: dict[str, Any] | None = None, by_day: dict[int, list[int] | None] | None = None) -> dict[str, Any]:
    """{"temp": °C or None (off), "why": key, "until": time the reason ends or None}.

    extra (all optional, from what was learned and seen): door (a door in the room open a while), noshow (nobody in
    the room today, afternoon), sun_ahead (°C the sun will give before comfort), arm (today's strategy), cold_snap,
    floor_active (someone on the same floor - floor heating), buffer (district cooling poor - floors take heat),
    hold_warm (the gap to the next comfort is too short for setting back to pay)."""
    x = extra or {}
    c = {**defaults(room), **(cfg or {})}
    for w in room.get("windows") or []:
        m = _minutes_open(states, w, now)
        if m is not None and m >= WINDOW_MIN:
            return {"temp": None, "why": "window", "entity": w}
    if x.get("window_drop"):
        return {"temp": None, "why": "window", "entity": "temperature_drop"}  # no window sensor: the room fell fast
    if summer:
        return {"temp": None, "why": "summer"}
    if cooling and not shower:
        return {"temp": None, "why": "cooling"}  # the ventilation (or another system) cools the house: never heat against it
    if manual and manual.get("until") and now < manual["until"]:
        return {"temp": manual["temp"], "why": "manual", "until": manual["until"].isoformat()}
    t, why = base(c, hours, now)
    if why == "evening":
        why = "comfort_evening"
    if x.get("floor_active") and room.get("heating") == "floor" and NIGHT_TO <= now.hour < NIGHT_FROM and c["comfort"] > t:
        t, why = c["comfort"], "floor"  # floor heating is slow: warm while someone is on the same floor
    if x.get("hold_warm") and why in ("setback",) and c["comfort"] > t:
        t, why = c["comfort"], "hold"  # a short gap: setting back wouldn't pay (it hardly cools)
    if shower and c["comfort"] > t:
        t, why = c["comfort"], "shower"  # warm during and after the shower
    elif occupied and why != "comfort" and NIGHT_TO <= now.hour < NIGHT_FROM and c["comfort"] > t:
        t, why = c["comfort"], "occupied"  # someone is in the room now: comfort, whatever the plan said
    until = None
    if why in ("comfort", "comfort_evening"):
        e = now.replace(second=0, microsecond=0)
        while comfort_at(c, hours, e) and e < now + timedelta(hours=24):
            e += timedelta(minutes=15)
        until = e
    elif why not in ("occupied", "shower"):
        nxt = next_comfort(c, hours, now, by_day=by_day)
        if nxt is not None:
            until = nxt
            goal = comfort_temp(c, by_day.get(nxt.weekday(), hours) if by_day is not None else hours, nxt)
            # Start in time: warm when the room is used - the learned minutes per degree from where it is now.
            if temp is not None and rate:
                gentle = spread or x.get("arm") == "gentle"

                def lead_for(deficit: float) -> float:
                    lead = max(0.0, deficit) * rate
                    if lead > 0:
                        lead = max(0.0, lead + float(x.get("lead_extra") or 0.0))  # learned from late / early starts
                    if gentle:
                        lead *= 1.5  # district cooling poor (or today's strategy): start earlier, warm gently
                    if x.get("arm") == "early":
                        lead *= 1.4
                    if x.get("cold_snap"):
                        lead *= 1.3  # much colder weather coming: start earlier
                    return 0.0 if x.get("noshow") else lead  # nobody in the room today: warm it when someone comes

                sun_ahead = float(x.get("sun_ahead") or 0.0)
                full = lead_for(goal - temp)
                # what the sun is forecast to give before then is counted - only part of it (clouds come and go)
                lead = lead_for(goal - temp - SUN_TRUST * sun_ahead)
                if sun_ahead >= max(0.3, goal - temp):
                    sun = True  # the sun will do it all before the room is used
                # Water floor heating: once the warm-up for this comfort has begun it carries on until then. Worked out
                # anew each quarter, the room warming made the start look later, the plan dropped back, the room cooled
                # and it started again - the plan jumped up and down, and a floor that slow never followed anyway.
                # Once begun, a warm-up carries on until comfort - for radiators too: worked out anew each minute, the
                # room warming a little made the start look later, it dropped back and started again (a study's valve
                # went 18 → 20 → 18 every few minutes before 8 o'clock and the room was never warm)
                latched = x.get("preheat_for") == nxt.isoformat()
                if (now >= nxt - timedelta(minutes=lead) or latched) and goal > t:
                    if sun:
                        why = "sun"  # the sun warms it now (or will do it all): no heating for it
                    elif gentle:
                        t, why = min(goal, temp + 0.5), "spread"  # a little at a time: low return temperature
                    else:
                        t, why = goal, "preheat"
                elif sun and now >= nxt - timedelta(minutes=full) and goal > t:
                    why = "sun"  # it would have started heating now - the sun warms it for free instead
    if x.get("door") and t is not None and why not in ("shower",):
        t, why = t - 2.0, "door"  # a door open to the outside or a cold room: a little lower, not off
    if x.get("buffer") and room.get("heating") == "floor" and why not in ("setback", "night"):
        t, why = min(c["comfort"] + 1.0, 23.0), "buffer"  # floors take the heat: lower district return temperature
    # Electric heating / heat pump: warmer in the cheapest hours (heat stored in the house), cooler in the dearest.
    flex = float(c.get("price_flex", PRICE_FLEX))
    if price == "cheap" and why in ("comfort", "comfort_evening", "occupied", "preheat", "setback"):
        t, why = t + flex, "cheap"
    elif price == "dear" and why in ("comfort", "comfort_evening", "occupied"):
        t, why = t - flex, "dear"
    if holiday and not coming:
        return {"temp": max(FROST, c.get("holiday", HOLIDAY)), "why": "holiday", "kind": holiday}
    if owner_away and why not in ("shower",) and t > c["setback"]:
        t, why, until = c["setback"], "owner_away", None
    if house_away and not coming and t > c["away"]:
        t, why, until = c["away"], "away", None
    fm = floor_min(room, c)
    if fm is not None and t < fm:
        t, why = fm, "floor_keep"  # a warm floor: setting it back far saves little and takes hours to undo
    return {"temp": max(FROST, round(t, 1)), "why": why, "until": until.isoformat() if until else None}


def timeline(room: dict[str, Any], cfg: dict[str, Any], now: datetime, hours_by_day: dict[int, list[int] | None],
             temp: float | None, rate: float | None, steps: int = 96) -> list[dict[str, Any]]:
    """The next 24 hours in quarters: the temperature and why - with heating started in time before comfort."""
    c = {**defaults(room), **(cfg or {})}
    t0 = now.replace(minute=now.minute // 15 * 15, second=0, microsecond=0)
    out = []
    for i in range(steps):
        t = t0 + timedelta(minutes=15 * i)
        v, why = base(c, hours_by_day.get(t.weekday()), t)
        fm = floor_min(room, c)
        if fm is not None and v < fm:
            v, why = fm, "floor_keep"
        out.append({"t": t.isoformat(), "temp": v, "why": "comfort" if why == "evening" else why})
    lead_q = int(round(max(0.0, c["comfort"] - (temp if temp is not None else c["setback"])) * (rate or 12) / 15)) if rate else 0
    lead_q = max(lead_q, 1)
    for i in range(len(out)):
        if out[i]["why"] == "comfort" and i > 0 and out[i - 1]["why"] != "comfort":
            for j in range(max(0, i - lead_q), i):
                if out[j]["why"] != "comfort":
                    out[j] = {**out[j], "temp": c["comfort"], "why": "preheat"}
    return out


def forecast(room: dict[str, Any], cfg: dict[str, Any], now: datetime, by_day: dict[int, list[int] | None],
             temp: float | None, rate: float | None, extra: dict[str, Any] | None = None,
             price_at: Callable[[datetime], str | None] | None = None, sun_at: Callable[[datetime, float], float] | None = None,
             outdoor_at: Callable[[datetime], float | None] | None = None, loss: float | None = None,
             manual: dict[str, Any] | None = None, steps: int = 96) -> list[dict[str, Any]]:
    """The next 24 hours in quarters, worked out by the very same rules as the minute now (target) - so the plan shown
    is the plan sent. The room's temperature is run on with it: it warms at the learned minutes per degree towards
    what is asked, and cools by its learned heat loss when less is asked - so tomorrow morning's start is worked out
    from how cool the room will be by then, not from how warm it is now."""
    x0 = {k: v for k, v in (extra or {}).items() if k in ("lead_extra", "arm", "cold_snap", "buffer")}
    pre_for = (extra or {}).get("preheat_for")  # a warm-up already begun (water floor heating carries it on)
    u0 = _quarter_utc(now)
    T, out = temp, []
    k = loss if loss else 0.05
    for i in range(steps):
        u = u0 + timedelta(minutes=15 * i)
        t = u.astimezone(now.tzinfo) if now.tzinfo else u
        nxt = next_comfort({**defaults(room), **(cfg or {})}, by_day.get(t.weekday()), t, by_day=by_day)
        gap = (nxt - t).total_seconds() / 3600 if nxt else 0.0
        x = {**x0, "sun_ahead": sun_at(t, gap) if (sun_at and gap) else 0.0, "preheat_for": pre_for}
        held = manual if manual and manual.get("until") and t < manual["until"] else None
        w = target(room, cfg, {}, t, False, held, by_day.get(t.weekday()), T, rate,
                   price=price_at(t) if price_at else None, extra=x, by_day=by_day)
        out.append({"t": t.isoformat(), "temp": w["temp"], "why": "comfort" if w["why"] == "comfort_evening" else w["why"],
                    "room": None if T is None else round(T, 1)})
        if w["why"] in ("preheat", "spread") and nxt:
            pre_for = nxt.isoformat()
        elif nxt is None or (pre_for and t >= datetime.fromisoformat(pre_for)):
            pre_for = None
        if T is not None and w["temp"] is not None:  # the room a quarter on
            if w["temp"] > T:
                T = min(w["temp"], T + 15.0 / (rate or 12.0))
            else:
                o = outdoor_at(t) if outdoor_at else None
                T = max(w["temp"], T - k * (T - (o if o is not None else 5.0)) * 0.25)
    return out


def house_away(rooms: list[dict[str, Any]], states: dict[str, Any], now: datetime, last_motion: datetime | None) -> bool:
    """Nobody seen anywhere for an hour (only rooms with motion sensors count)."""
    sensors = [p for r in rooms for p in r.get("presence") or []]
    if not sensors:
        return False
    if any((states.get(p) or {}).get("state") == "on" for p in sensors):
        return False
    latest = last_motion
    for p in sensors:
        try:
            t = datetime.fromisoformat((states.get(p) or {})["last_changed"])
        except (KeyError, ValueError, TypeError):
            continue
        latest = t if latest is None or t > latest else latest
    return latest is not None and (now - latest).total_seconds() >= AWAY_MIN * 60
