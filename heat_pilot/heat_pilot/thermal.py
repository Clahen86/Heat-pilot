"""Each room's own heat model - learned from what really happens, every quarter of an hour.

    how fast the room warms (°C/h) = a × (outside − room) + b × heating + c × sun

a: how fast heat leaks out (per degree it is warmer than outside), b: what the heating gives when it runs (0-1 of the
quarter), c: what a clear sun gives. Fitted with recursive least squares, recent weeks weighing most, within bounds a
real room can have. It is used for when to start heating only once it has earned it: enough quarters seen with the
heating on and off, and its own forecast an hour ahead has hit within ~0.35 °C. Until then (and for any room it can't
explain) the learned minutes per degree are used, as before.

Shown per room: how well it forecasts (± °C an hour ahead), so a room's plan can be trusted before control is turned on.

Also learned, for slow floors: how much the room keeps rising after the heating stops (the floor gives off its heat
for an hour or more) - so it is stopped that much early, the way the best thermostats do.
"""

from __future__ import annotations

from datetime import datetime
import math
from typing import Any

STEP_H = 0.25           # a quarter of an hour
FORGET = 0.998          # each quarter weighs a little less than the next (about three weeks back counts)
BOUNDS = ((0.003, 0.5), (0.05, 8.0), (0.0, 5.0))
TRUST_ERR = 0.35        # °C an hour ahead: a forecast this good (or better) is used
TRUST_N = 24            # quarters with the heating on, and as many with it off, before it is trusted …
TRUST_DAYS = 5          # … seen on this many days (one day's weather and routine is not a room)
MAX_LEAD_H = 6.0
COAST_H = 3.0           # after the heating stops, the rise is followed this long


def _clip(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else hi if v > hi else v


class RoomModels:
    def __init__(self, state: dict[str, Any]) -> None:
        self.s = state.setdefault("thermal", {})
        self._acc: dict[str, dict[str, Any]] = {}
        self._coast: dict[str, dict[str, Any]] = {}
        self._was_heating: dict[str, bool] = {}

    # ---------- learning ----------

    def _room(self, room: str, a0: float | None, per_deg: float | None) -> dict[str, Any]:
        r = self.s.get(room)
        if r is None:
            a = _clip(a0 or 0.05, *BOUNDS[0])
            b = _clip((60.0 / per_deg if per_deg else 3.0) + a * 15.0, *BOUNDS[1])  # warms 1/per_deg °C a minute at ~15° over outside
            r = self.s[room] = {"th": [a, b, 0.5], "P": [[0.01, 0, 0], [0, 4.0, 0], [0, 0, 1.0]], "n_on": 0, "n_off": 0,
                                "err": None, "n_err": 0, "hist": [], "coast": None, "n_coast": 0}
        return r

    def see(self, room: str, now: datetime, temp: float | None, outdoor: float | None, heating: bool, sun: float | None,
            usable: bool, a0: float | None = None, per_deg: float | None = None) -> None:
        """Once a minute. usable: nothing that spoils the room's own physics (a window open, the sensor lost)."""
        self._see_coast(room, now, temp, heating)
        acc = self._acc.get(room)
        ts = now.timestamp()
        if temp is None or outdoor is None or not usable:
            self._acc.pop(room, None)  # the quarter is spoiled: start a fresh one
            return
        if acc is None:
            self._acc[room] = {"t0": ts, "T0": temp, "out": 0.0, "u": 0.0, "sun": 0.0, "n": 0}
            return
        acc["out"] += outdoor
        acc["u"] += 1.0 if heating else 0.0
        acc["sun"] += sun or 0.0
        acc["n"] += 1
        if ts - acc["t0"] < STEP_H * 3600 - 5:
            return
        hours = (ts - acc["t0"]) / 3600
        n = max(1, acc["n"])
        T0, x_out, u, s = acc["T0"], acc["out"] / n, acc["u"] / n, acc["sun"] / n
        self._acc[room] = {"t0": ts, "T0": temp, "out": 0.0, "u": 0.0, "sun": 0.0, "n": 0}
        if hours > 0.5:
            return  # a gap (a restart): not one quarter
        y = (temp - T0) / hours
        if abs(y) > 4.0:
            return  # a jump no radiator makes: a door, a sensor moved, a window
        r = self._room(room, a0, per_deg)
        x = [x_out - (T0 + temp) / 2, u, s]
        self._score(r, T0, temp, x)  # scored with what it knew before each hour began (no peeking at the hour itself)
        self._rls(r, x, y)
        day = now.date().isoformat()
        if day not in r.setdefault("days", []):
            r["days"] = (r["days"] + [day])[-TRUST_DAYS:]
        if u >= 0.3:
            r["n_on"] += 1
        elif u == 0:
            r["n_off"] += 1

    def _rls(self, r: dict[str, Any], x: list[float], y: float) -> None:
        th, P = r["th"], r["P"]
        Px = [sum(P[i][j] * x[j] for j in range(3)) for i in range(3)]
        denom = FORGET + sum(x[i] * Px[i] for i in range(3))
        if denom <= 1e-9:
            return
        k = [v / denom for v in Px]
        e = y - sum(th[i] * x[i] for i in range(3))
        r["th"] = [round(_clip(th[i] + k[i] * e, *BOUNDS[i]), 5) for i in range(3)]
        newP = [[(P[i][j] - k[i] * Px[j]) / FORGET for j in range(3)] for i in range(3)]
        for i in range(3):  # kept sane: never blows up while one input stands still for days (heating off all summer)
            newP[i][i] = _clip(newP[i][i], 1e-6, 100.0)
        r["P"] = [[round(v, 8) for v in row] for row in newP]

    def _score(self, r: dict[str, Any], T0: float, T1: float, x: list[float]) -> None:
        """The forecast an hour ahead, made before the hour was seen: four quarters run on with what really happened
        outside and with the heating - against the room's real temperature."""
        h = r["hist"]
        h.append([T0, x[0] + (T0 + T1) / 2, x[1], x[2], list(r["th"])])  # start, outside, heating, sun - and the model then
        del h[:-4]
        if len(h) < 4:
            return
        a, b, c = h[0][4] if len(h[0]) > 4 else r["th"]
        T = h[0][0]
        for q in h:
            T += (a * (q[1] - T) + b * q[2] + c * q[3]) * STEP_H
        err = abs(T - T1)
        if sum(q[2] for q in h) < 0.5:
            r["err_off"] = round(err if r.get("err_off") is None else 0.95 * r["err_off"] + 0.05 * err, 3)
            return  # an hour without heating says nothing about what the heating gives: trust is earned on heating hours
        r["err"] = round(err if r["err"] is None else 0.9 * r["err"] + 0.1 * err, 3)
        r["n_err"] += 1

    def _see_coast(self, room: str, now: datetime, temp: float | None, heating: bool) -> None:
        """How far the room keeps rising after the heating stops."""
        was = self._was_heating.get(room)
        self._was_heating[room] = heating
        c = self._coast.get(room)
        if was and not heating and temp is not None:
            self._coast[room] = {"t0": now.timestamp(), "T0": temp, "max": temp}
            return
        if not c:
            return
        if heating or temp is None:
            self._coast.pop(room, None)  # it started again: not a clean coast
            return
        c["max"] = max(c["max"], temp)
        if now.timestamp() - c["t0"] >= COAST_H * 3600:
            r = self.s.get(room)
            if r is not None:
                rise = _clip(c["max"] - c["T0"], 0.0, 2.0)
                r["coast"] = round(rise if r.get("coast") is None else 0.7 * r["coast"] + 0.3 * rise, 2)
                r["n_coast"] = r.get("n_coast", 0) + 1
            self._coast.pop(room, None)

    # ---------- using it ----------

    def trusted(self, room: str) -> bool:
        r = self.s.get(room)
        if not r or r["n_on"] < TRUST_N or r["n_off"] < TRUST_N or r["err"] is None or r["n_err"] < 24 \
                or len(r.get("days") or []) < TRUST_DAYS:
            return False
        a, b, _c = r["th"]
        return r["err"] <= TRUST_ERR and b > a * 10  # and the heating can lift it 10° over outside

    def minutes_to(self, room: str, temp: float, goal: float, outdoor: float | None) -> float | None:
        """Minutes for the heating (full on) to bring the room from temp to goal - None while it isn't trusted."""
        if outdoor is None or goal <= temp or not self.trusted(room):
            return None
        a, b, _c = self.s[room]["th"]
        top = outdoor + b / a  # where the room would end with the heating on for ever
        if temp >= top - 0.2:
            # The room is already warmer than the model says it could ever get: the model is wrong here (a floor that
            # keeps giving heat it doesn't see) - not used, the learned minutes per degree are (a bathroom preheated
            # all night: 0.2 °C short read as "hardly gets there", 1895 min per degree)
            return None
        if goal >= top - 0.2:
            return MAX_LEAD_H * 60  # it hardly gets there: as early as it may
        hours = -math.log((top - goal) / (top - temp)) / a
        return min(MAX_LEAD_H * 60, hours * 60)

    def coast(self, room: str) -> float | None:
        """How much it keeps rising after the heating stops (°C) - once seen three times."""
        r = self.s.get(room) or {}
        return r.get("coast") if r.get("n_coast", 0) >= 3 else None

    def view(self, room: str) -> dict[str, Any] | None:
        r = self.s.get(room)
        if not r:
            return None
        return {"err": r["err"], "trusted": self.trusted(room), "n_on": r["n_on"], "n_off": r["n_off"],
                "loss": r["th"][0], "heat": r["th"][1], "sun": r["th"][2], "coast": self.coast(room)}
