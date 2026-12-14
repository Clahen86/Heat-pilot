"""The heating pilot: finds the rooms, works out what each should be, and (in shadow) shows what it would send.

Each room starts in shadow: worked out and shown, nothing sent. Control is turned on room by room.
"""

from __future__ import annotations

from datetime import datetime, timedelta
import json
import logging
import math
import re
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from . import air, alerts, brands, discover, features, hotwater, people, plan, plant, pricefeed, sunfeed, supply, thermal, valves, ventilation
from .signals import Watch
from .control import Sender, exercise_now
from .learning import Learning, Model, seed

_LOGGER = logging.getLogger(__name__)
ROOM_KEYS = {"no_learning", "doors_extra", "evening", "evening_from", "evening_to", "price_flex", "kind", "heating", "temp_sensor", "comfort", "setback", "night", "away", "day_from", "day_to", "excluded", "fixed_hours", "owner", "airflow"}


def f_to_c(v: float) -> float:
    return (v - 32) * 5 / 9


def c_to_f(v: float) -> float:
    return v * 9 / 5 + 32


def floor_level(name: str) -> int:
    """A floor without a level set: guessed from its name (basement below, ground floor, upstairs, attic)."""
    import re
    n = name.lower()
    if re.search(r"kælder|kaelder|basement|cellar|keller|källare|kjeller|sous-sol|kelder", n):
        return -1
    if re.search(r"loft|attic|dachboden|vind|grenier|zolder", n):
        return 2
    if re.search(r"1\.? ?sal|first|upstairs|ober|övervåning|overetasje|étage|eerste|1st|2\.? ?etage", n):
        return 1
    return 0


def _sane(v: float | None) -> bool:
    """A room temperature that can be true (°C): not missing, not NaN, not a sensor's -40 or 85 error value."""
    return v is not None and math.isfinite(v) and -20.0 <= v <= 45.0


def _num(s: dict[str, Any] | None) -> float | None:
    try:
        return float((s or {}).get("state"))
    except (TypeError, ValueError):
        return None


HOLD_MIN_CARD = 60  # a boost or +/- on the card lasts this long
BOOST_UP = 2.0  # a boost: this much above comfort (or above what it was)
MIN_HOLD, MAX_HOLD = 5.0, 28.0
ROOM_SENSOR_EVERY_MIN = 5  # the room temperature to the valve this often (it falls back to its own sensor if it stops)
ROOM_SENSOR_FRESH_H = 12  # a room sensor that hasn't changed in this long is taken as gone
INTERNAL_OPTIONS = ("internal", "internal_sensor", "local", "local_temperature")
SENSOR_LOST_MIN = 15  # a room sensor gone this long: valves back on their own sensor, floor heating to a safe setback
MIN_RUN_MIN = 10  # a heat pump stays on (or off) at least this long
SENSOR_SWITCH_S = 180  # a valve that swapped temperature sensor this recently: its setpoint jump isn't a person


def sensor_switched(states: dict[str, Any], climate: str, now: datetime) -> bool:
    """The valve's own "sensor" choice (internal/external - Aqara E1 and others in Zigbee2MQTT) changed just now.
    When an E1 loses its room sensor for a moment it falls back to its own and copies an older setpoint over."""
    base = climate.split(".", 1)[1]
    for e in (f"select.{base}_sensor", f"select.{base}_sensor_type", f"select.{base}_temperature_sensor_select"):
        t = (states.get(e) or {}).get("last_changed")
        if not t:
            continue
        try:
            when = datetime.fromisoformat(str(t).replace("Z", "+00:00"))
        except ValueError:
            continue
        if abs((now - when).total_seconds()) <= SENSOR_SWITCH_S:
            return True
    return False


class Pilot:
    def __init__(self, ha: Any, data_dir: Path) -> None:
        self.ha = ha
        self.file = data_dir / "heat_pilot_settings.json"
        self.settings: dict[str, Any] = {"rooms": {}, "modes": {}}
        try:
            self.settings.update(json.loads(self.file.read_text()))
        except (OSError, ValueError):
            pass
        self.found: list[dict[str, Any]] = []
        self.floors: list[dict[str, Any]] = []
        self.unplaced: list[str] = []
        self.now: dict[str, dict[str, Any]] = {}
        self.agree = {"same": 0, "checks": 0}
        self.learning = Learning(data_dir)
        self.watch = Watch()
        self.floor_pull: dict[str, bool] = {}
        self.airwatch = air.AirWatch()
        self.air_rooms: list[dict[str, Any]] = []
        self.doors: list[str] = []
        self.all_doors: list[str] = []
        self.have: dict[str, bool] = {}
        self.meter: dict[str, str] | None = None
        self.price_entity: str | None = None
        self.vent: dict[str, Any] | None = None
        self.vent_now: dict[str, Any] | None = None
        self.cooling_options: list[str] = []
        self.alerts = alerts.Alerts(self.learning.s)
        from . import watchdog

        self.watchdog = watchdog.Watchdog(self.learning.s)
        self.model = Model(self.learning.s)
        self.thermal = thermal.RoomModels(self.learning.s)
        self.plant = plant.Plant(self.learning.s)
        self.plant_found: dict[str, Any] | None = None
        self.plant_now: dict[str, Any] | None = None
        self.sender = Sender()
        self.forecast: list[tuple[datetime, float, str]] = []
        self.clouds: dict[int, float] = {}       # cloud cover % per hour (weather forecast)
        self.energy_pv: dict[int, float] = {}    # kWh per hour from the Energy dashboard's solar forecast
        self.sunfeed = sunfeed.SunFeed(self.learning.s)
        self.sun_hours: dict[int, float] = {}
        self.notify: list[str] = []
        self.cooling = supply.Cooling(self.learning.s)
        self.timelines: dict[str, list] = {}

    def save(self) -> None:
        self.file.write_text(json.dumps(self.settings, indent=1, ensure_ascii=False))

    # ---------- units: everything is worked out in °C; homes in °F are read and written in °F ----------

    @property
    def fahrenheit(self) -> bool:
        return "F" in str((self.ha.config.get("unit_system") or {}).get("temperature") or "")

    def c(self, v: Any, unit: str | None = None) -> float | None:
        """A temperature from Home Assistant in °C (a sensor's own unit, or the home's for climate and weather)."""
        try:
            x = float(v)
        except (TypeError, ValueError):
            return None
        u = unit if unit is not None else ("°F" if self.fahrenheit else "°C")
        return round(f_to_c(x), 2) if "F" in str(u) else x

    def out_unit(self, v: float) -> float:
        """A temperature to send to a thermostat, in the home's unit."""
        return round(c_to_f(v), 1) if self.fahrenheit else v

    def sensor_c(self, entity: str | None) -> float | None:
        s = self.ha.states.get(entity or "") or {}
        return self.c(s.get("state"), (s.get("attributes") or {}).get("unit_of_measurement") or "°C")

    # ---------- the house ----------

    async def discover(self) -> None:
        areas = await self.ha.command({"type": "config/area_registry/list"})
        devices = await self.ha.command({"type": "config/device_registry/list"})
        entities = await self.ha.command({"type": "config/entity_registry/list"})
        self.found = discover.find(areas, devices, entities, self.ha.states)
        self.reg_entities = {e["entity_id"]: e for e in entities}  # for the setup sent to the developer (setup.py)
        self.reg_devices = {d["id"]: d for d in devices}
        self.reg_areas = [a.get("name") or "" for a in areas]
        try:
            floors = await self.ha.command({"type": "config/floor_registry/list"})
        except Exception:  # noqa: BLE001 - older Home Assistant: no floors
            floors = []
        self.floors = sorted(({"floor_id": f["floor_id"], "name": f.get("name"),
                               "level": f.get("level") if f.get("level") is not None else floor_level(f.get("name") or "")} for f in floors),
                             key=lambda f: -f["level"])
        self.unplaced = discover.unplaced(entities, devices, self.ha.states)
        self.doors = discover.exit_doors(entities, self.ha.states)
        self.all_doors = discover.all_doors(entities, self.ha.states)
        self.meter = supply.find_heat_meter(entities, devices, self.ha.states)
        self.vent = ventilation.find(entities, devices, self.ha.states)
        self.plant_found = plant.find(entities, self.ha.states)
        self.air_rooms = air.find_air_rooms(areas, devices, entities, self.ha.states, {r["area_id"] for r in self.found})
        try:
            svc = await self.ha.command({"type": "get_services"})
            names = sorted((svc.get("notify") or {}).keys())
            self.notify = [n for n in names if n.startswith("mobile_app_")] + [n for n in names if not n.startswith("mobile_app_") and n not in ("notify", "send_message", "persistent_notification")]
        except Exception:  # noqa: BLE001
            self.notify = []
        self.cooling_options = sorted(e for e, s in self.ha.states.items() if e.split(".")[0] in ("binary_sensor", "switch", "input_boolean", "sensor")
                                      and (any(k in (s.get("attributes") or {}) for k in ("precool", "cooling", "free_cooling"))
                                           or any(w in e for w in ("precool", "free_cooling", "frikoling", "natkoling", "kole_mode", "cooling_mode"))))[:30]
        self.price_entity = supply.find_price(entities, self.ha.states, ZoneInfo(self.ha.config.get("time_zone") or "UTC"))
        _LOGGER.info("Found %s rooms with %s thermostats", len(self.found), sum(len(r["thermostats"]) for r in self.found))

    async def seed_history(self) -> None:
        """First start: learn when each room is used from the last 10 days of its motion sensors."""
        from datetime import timedelta

        tz = ZoneInfo(self.ha.config.get("time_zone") or "UTC")
        end = datetime.now(tz)
        start = end - timedelta(days=10)
        for r in self.found:
            if self.learning.s["use"].get(r["area_id"]) or not r["presence"]:
                continue
            intervals = []
            for p in r["presence"]:
                try:
                    hist = await self.ha.history(p, start, end)
                except Exception:  # noqa: BLE001
                    continue
                on = None
                for h in (hist[0] if hist else []):
                    t = datetime.fromisoformat(h["last_changed"]).astimezone(tz)
                    if h.get("state") == "on" and on is None:
                        on = t
                    elif h.get("state") != "on" and on is not None:
                        intervals.append((on, t))
                        on = None
                if on is not None:
                    intervals.append((on, end))
            seed(self.learning, r["area_id"], intervals, start, end)
            _LOGGER.info("Learned %s from %s motions", r["name"], len(intervals))
        self.learning.save()

    def rooms(self) -> list[dict[str, Any]]:
        """The rooms as found, with the user's own choices on top."""
        out = []
        for r in self.found:
            own = (self.settings.get("rooms") or {}).get(r["area_id"]) or {}
            room = {**r, **{k: v for k, v in own.items() if k in ("kind", "heating", "temp_sensor", "excluded")}}
            room["cfg"] = {**plan.defaults(room), **{k: v for k, v in own.items() if k in ROOM_KEYS - {"kind", "heating", "temp_sensor", "excluded", "fixed_hours", "owner", "doors_extra", "airflow"}}}
            if "comfort" not in own and not own.get("no_learning") and (learned := self.model.comfort(r["area_id"])) is not None:
                room["cfg"]["comfort"] = learned
                room["comfort_learned"] = True
            room["fixed_hours"] = bool(own.get("fixed_hours"))
            room["doors_extra"] = list(own.get("doors_extra") or [])
            room["doors"] = sorted(set(r.get("doors") or []) | set(room["doors_extra"]))
            # Whose room it is: chosen, or the person it is named after ("" = nobody's).
            room["owner"] = own["owner"] if "owner" in own else people.owner_of(r["name"], people.persons(self.ha.states), self.ha.states)
            out.append(room)
        return out

    def set_room(self, area: str, values: dict[str, Any]) -> None:
        own = self.settings.setdefault("rooms", {}).setdefault(area, {})
        if values.get("forget_comfort"):  # the comfort it learned was wrong (a valve that changed itself): back to the default
            self.model.s["comfort"].pop(area, None)
            self.learning.save()
        for k, v in values.items():
            if k in ROOM_KEYS:
                if k == "owner":
                    own[k] = v or ""  # "" = nobody's room (also stops the guess)
                elif v is None or v == "":
                    own.pop(k, None)
                else:
                    own[k] = v
        self.save()

    def hold(self, area: str, temp: float | None = None, step: float | None = None, boost: bool = False,
             minutes: float = HOLD_MIN_CARD) -> dict[str, Any] | None:
        """The dashboard card: a temperature for a while (or a boost) - kept apart from turning by hand, so nothing
        is learned from it. The hold ends by itself; resume() ends it now."""
        tz = ZoneInfo(self.ha.config.get("time_zone") or "UTC")
        now = datetime.now(tz)
        room = next((r for r in self.rooms() if r["area_id"] == area), None)
        if room is None:
            return None
        n = self.now.get(area) or {}
        cur = self.watch.manual_for(area, now)
        base_t = cur["temp"] if cur else ((n.get("want") or {}).get("temp") or room["cfg"].get("comfort") or 20.0)
        if boost:
            t = max(base_t, float(room["cfg"].get("comfort") or 20.0)) + BOOST_UP
        elif temp is not None:
            t = self.c(float(temp))  # the home's unit in, °C inside
        else:
            t = base_t + float(step or 0) * (5 / 9 if self.fahrenheit else 1)
        t = round(min(MAX_HOLD, max(MIN_HOLD, t)) * 2) / 2
        self.watch.manual[area] = {"temp": t, "until": now + timedelta(minutes=float(minutes)), "card": True, "boost": bool(boost)}
        return {"temp": t, "until": self.watch.manual[area]["until"].isoformat(), "boost": bool(boost)}

    def resume(self, area: str) -> None:
        self.watch.clear_manual(area)

    def mode(self, area: str) -> str:
        """shadow (the start for every room), control or off."""
        return (self.settings.get("modes") or {}).get(area, "shadow")

    def set_mode(self, area: str | None, mode: str) -> None:
        if mode not in ("shadow", "control", "off"):
            return
        modes = self.settings.setdefault("modes", {})
        if area == "*":  # the whole house at once (every room found)
            for r in self.found:
                modes[r["area_id"]] = mode
            self.save()
            return
        if area is None:  # every room back to shadow
            for a in list(modes):
                modes[a] = "shadow"
        else:
            modes[area] = mode
        self.save()

    async def control(self) -> None:
        """Send what the rooms in control need (nothing at all while every room is in shadow)."""
        tz = ZoneInfo(self.ha.config.get("time_zone") or "UTC")
        now = datetime.now(tz)
        rooms = {r["area_id"]: r for r in self.rooms() if not r.get("excluded")}
        todo = []
        for a_id, n in self.now.items():
            r = rooms.get(a_id)
            if not r or self.mode(a_id) != "control":
                continue
            calls = list(n.get("calls") or [])
            if exercise_now(now, getattr(self, "summer_now", False)):
                calls = []
                for th in r["thermostats"]:
                    attrs = dict((self.ha.states.get(th["entity_id"]) or {}).get("attributes") or {})
                    attrs["_state"] = (self.ha.states.get(th["entity_id"]) or {}).get("state")
                    calls += brands.heat_calls(th["entity_id"], attrs, th["profile"], float(attrs.get("max_temp") or 30))
            gaps = {th["entity_id"]: float(th["profile"].get("min_gap_min") or 1) for th in r["thermostats"]}
            steps = {th["entity_id"]: float(((self.ha.states.get(th["entity_id"]) or {}).get("attributes") or {}).get("target_temp_step") or 0.5)
                     for th in r["thermostats"]}
            todo += self.sender.due(calls, self.ha.states, gaps, now, steps)
        vn, vs = getattr(self, "vent_now", None), self.settings.get("ventilation") or {}
        if self.vent and vn and vs.get("mode") == "control" and not vn.get("paused"):
            vcalls = vn.get("calls") or []
            last = getattr(self, "vent_last_call", None)
            if vcalls and not (last and (now - last).total_seconds() < 120):  # a unit isn't written more than every two minutes
                todo += vcalls
                self.vent_last_call = now
                lv = next((c["data"].get("option") for c in vcalls if c["data"].get("entity_id") == self.vent.get("level_select")), None)
                if lv is not None:
                    self.vent_sent = (str(lv), now)
        hw = getattr(self, "hw_now", None)
        if hw and hw.get("mode") == "control" and hw.get("calls"):
            last = getattr(self, "hw_last_call", None)
            if not (last and (now - last).total_seconds() < 300):  # the tank isn't written more than every five minutes
                todo += hw["calls"]
                self.hw_last_call = now
        if self.plant_now and self.plant_now.get("calls"):
            last = getattr(self, "plant_last_call", None)
            if not (last and (now - last).total_seconds() < 300):  # the curve isn't written more than every five minutes
                todo += self.plant_now["calls"]
                self.plant_last_call = now
        if getattr(self, "plant_handback", None):
            todo += self.plant.handback(self.plant_handback, self.ha.states)
            self.plant_handback = None
        if getattr(self, "hw_handback", None):
            todo += hotwater.handback(self.hw_handback, self.ha.states, self.fahrenheit)
            self.hw_handback = None
        if self.vent and getattr(self, "vent_handback", False):
            todo += ventilation.handback_calls(self.vent, self.ha.states)
            self.vent_handback = False
        if todo:
            await self.sender.send(self.ha, todo, now, lambda e, v, t: self.watch.wrote(e, self.c(v) or v, t))
        if self.settings.get("watchdog_restart"):  # the radio drops commands: restart it (at most every 2 hours)
            for plat in list(self.watchdog.lost):
                if not self.watchdog.helps.get(plat, True):
                    continue  # off the network while the rest of the radio talks: a restart won't bring them back
                if self.watchdog.due(plat, now):
                    done = await self.watchdog.restart(self.ha, plat, now)
                    _LOGGER.warning("Thermostats in %s don't obey - %s", ", ".join(self.watchdog.lost[plat]),
                                    f"restarted {done}" if done else "nothing to restart here")
        for r in rooms.values():  # the room temperature to the valves - often, so kept out of the log of changes
            if self.mode(r["area_id"]) != "control":
                continue
            for c in self.room_sensor_calls(r, now):
                try:
                    await self.ha.call_service(c["domain"], c["service"], dict(c["data"]))
                except Exception as err:  # noqa: BLE001
                    _LOGGER.warning("Could not send the room temperature to %s: %s", c["data"].get("entity_id"), err)

    def room_sensor_calls(self, r: dict[str, Any], now: datetime) -> list[dict[str, Any]]:
        """Valves that take the room's temperature (Aqara E1, Sonoff TRVZB, Danfoss Ally, Bosch): send the room
        sensor's reading every few minutes - also when it stands still - and keep the valve on its external sensor.
        Only with a room sensor of its own (never the valve's own reading fed back). A sensor that is gone or hasn't
        changed in 12 hours isn't sent: the valve then falls back to its own sensor and keeps heating."""
        sensor = r.get("temp_sensor")
        if not sensor:
            return []
        s = self.ha.states.get(sensor) or {}
        value = None
        if not self.sensor_gone(r, now):  # (an unbelievable reading counts as gone)
            try:
                value = float(s.get("state"))  # as the sensor gives it: the valve's number takes the sensor's own unit
            except (TypeError, ValueError):
                value = None
        lost = self.sensor_lost(r, now)
        if value is None and not lost:
            return []  # just gone: wait a little before touching the valves (a sensor often blinks)
        fed = self.__dict__.setdefault("_fed", {})
        out = []
        for th in r["thermostats"]:
            prof = th.get("profile") or {}
            rule = prof.get("room_sensor")
            if not rule:
                continue
            names = lambda x: (x,) if isinstance(x, str) else tuple(x or ())  # noqa: E731
            base = th["entity_id"].split(".", 1)[1]
            # The valve's parts are named after the device, which may differ from the climate's own name
            # ("termostat_traeningsrum_termostat" -> "termostat_traeningsrum_..."): both are tried.
            bases = [base] + ([base.rsplit("_", 1)[0]] if "_" in base else [])
            find = lambda dom, ns: next((f"{dom}.{b}_{n}" for b in bases for n in ns if f"{dom}.{b}_{n}" in self.ha.states), None)  # noqa: E731
            number, select, option = rule
            sel = find("select", names(select)) if select else None
            if sel:
                st_sel = self.ha.states.get(sel) or {}
                opts = (st_sel.get("attributes") or {}).get("options") or []
                if value is None:  # the room sensor is lost: the valve back on its own sensor, not on an old number
                    want = next((o for o in INTERNAL_OPTIONS if o in opts), None)
                else:
                    want = next((o for o in names(option) if o in opts), None) if opts else (names(option) or (None,))[0]
                if want and st_sel.get("state") not in (want, "unavailable", "unknown"):
                    out.append({"domain": "select", "service": "select_option", "data": {"entity_id": sel, "option": want}})
            if value is None:
                continue
            num = find("number", names(number))
            if not num:
                continue
            every = float(prof.get("room_sensor_every_min") or ROOM_SENSOR_EVERY_MIN)
            last = fed.get(num)
            if last and (now - last).total_seconds() < every * 60 - 5:
                continue
            fed[num] = now
            v = round(value * float(prof.get("room_sensor_scale") or 1), 2)
            out.append({"domain": "number", "service": "set_value", "data": {"entity_id": num, "value": v}})
        return out

    def sensor_gone(self, r: dict[str, Any], now: datetime) -> bool:
        """The room's own sensor is unavailable, not a number, or hasn't changed in 12 hours."""
        sensor = r.get("temp_sensor")
        if not sensor:
            return False
        s = self.ha.states.get(sensor) or {}
        try:
            float(s.get("state"))
            seen = datetime.fromisoformat(s.get("last_updated") or s.get("last_changed"))
        except (TypeError, ValueError):
            return True
        if not _sane(self.sensor_c(sensor)):
            return True  # -40 or 85: a sensor's error value, never sent to a valve
        return (now - seen).total_seconds() > ROOM_SENSOR_FRESH_H * 3600

    def sensor_lost(self, r: dict[str, Any], now: datetime) -> bool:
        """Gone for SENSOR_LOST_MIN minutes in a row (counted from when Heat Pilot first saw it gone)."""
        since = self.__dict__.setdefault("_lost_since", {})
        a = r.get("area_id") or r.get("temp_sensor")
        if not self.sensor_gone(r, now):
            since.pop(a, None)
            return False
        first = since.setdefault(a, now)
        return (now - first).total_seconds() >= SENSOR_LOST_MIN * 60

    # ---------- every minute ----------

    def room_temp(self, room: dict[str, Any]) -> float | None:
        """The room's own sensor while it is fresh and believable, else the average of its thermostats' readings."""
        st = self.ha.states
        now = datetime.now(ZoneInfo(self.ha.config.get("time_zone") or "UTC"))
        if room.get("temp_sensor") and not self.sensor_gone(room, now) and _sane(t := self.sensor_c(room["temp_sensor"])):
            return t
        vals = []
        for th in room["thermostats"]:
            s = st.get(th["entity_id"]) or {}
            if s.get("state") in ("unavailable", "unknown"):
                continue  # an unavailable thermostat keeps its last reading as an attribute: not believed
            v = self.c((s.get("attributes") or {}).get("current_temperature"))
            if _sane(v):
                vals.append(v)
        return round(sum(vals) / len(vals), 1) if vals else None

    def tick(self) -> None:
        tz = ZoneInfo(self.ha.config.get("time_zone") or "UTC")
        now = datetime.now(tz)
        st = self.ha.states
        rooms = [r for r in self.rooms() if not r.get("excluded")]
        features.apply_tune(self.settings)
        ps = people.persons(st)
        self.have = features.found(rooms, st, self.doors, ps, self.meter, self.price_entity, self.vent)
        on = features.active(self.settings, self.have)
        self.on = on
        last_motion = self._last_motion(rooms, st)
        day = 6 <= now.hour < 23
        motion_away = plan.house_away(rooms, st, now, None) and day and not (on["people"] and not people.all_away(st, ps))
        # The front door is one sign - with tracked phones it needs them too (someone sitting still in a room
        # without a motion sensor isn't "away" because a door went 116 times a week)
        door_away = on["door"] and day and self.watch.door_away(self.doors, st, now, last_motion) \
            and (not on["people"] or people.all_away(st, ps))
        # Every phone away - and no movement for half an hour (someone without a tracked phone may be home).
        quiet = last_motion is None or (now - last_motion).total_seconds() >= 1800
        phones_away = on["people"] and people.all_away(st, ps) and quiet
        away = motion_away or door_away or phones_away
        self.away_why = "phones" if phones_away else "door" if door_away else "motion" if motion_away else None
        if not self.settings.get("control_since") and any(self.mode(r["area_id"]) == "control" for r in rooms):
            self.settings["control_since"] = now.date().isoformat()  # from here on, the meter shows what it saves
            self.save()
        coming = people.coming_home(st, ps) if on["people"] else []
        self.coming = coming
        outdoor_now = self.outdoor()
        self.learning.see_outdoor(now, outdoor_now)
        outdoor = outdoor_now if on["weather"] else None
        is_summer = on["summer"] and people.summer(self.learning.outdoor_days(), now)
        holiday = people.holiday(st, ps, now, True) if on["holiday"] else None
        self.summer_now, self.holiday_now = is_summer, holiday
        dh = self.settings.get("district") or {}
        need = float(dh.get("need", 25.0))
        self.cooling_now = self.cooling.see(self.meter, st, now, bool(getattr(self, "_buffer_on", False))) if on["district"] else None
        self.cooling_info = self.cooling.summary(now, need, dh.get("penalty"), dh.get("bonus")) if on["district"] else None
        spread = on["district"] and supply.poor_cooling(self.cooling_info, need)
        level = level_hp = None
        if on["price"]:
            prices, _ = pricefeed.collect(st, self.price_entity, [], tz)
            level = supply.price_level(prices, now)
            level_hp = supply.price_level(prices, now, self.cop_at)  # what an hour costs a heat pump: price ÷ its efficiency then
            self.levels_at = lambda t, _p=prices: (supply.price_level(_p, t), supply.price_level(_p, t, self.cop_at))
        else:
            self.levels_at = lambda t: (None, None)
        self.price_level = level
        self.price_level_hp = level_hp
        self._lv_cache = {}
        hw_cfg = self.settings.get("hotwater") or {}
        hw_state = self.settings.setdefault("hotwater_state", {})
        hot_before = hw_state.get("hot")
        self.hw_now = hotwater.decide(hw_cfg, hw_state, st, level, now, self.fahrenheit) if hw_cfg.get("entity") else None
        if hw_state.get("hot") != hot_before and (not hot_before or hw_state["hot"][:13] != hot_before[:13]):
            self.save()  # when the tank was last hot enough (against legionella) - at most once an hour
        sun_attr = (st.get("sun.sun") or {}).get("attributes") or {}
        try:
            sun_up = float(sun_attr.get("elevation", 0)) > 5
        except (TypeError, ValueError):
            sun_up = False
        sunny = any(v.get("state") in ("sunny", "partlycloudy") for e, v in st.items() if e.startswith("weather."))
        conditions = {sunfeed.hour_key(w): c for w, _t, c in self.forecast}
        self.sun_hours = self.sunfeed.factors(st, self.energy_pv, self.clouds, conditions, now)
        sun_now = self.sun_hours.get(sunfeed.hour_key(now)) if self.sun_hours else None
        # The ways of heating up are only tried on rooms Heat Pilot controls - in shadow nothing it tries changes
        # anything, so nothing could be learned from it (and a shadow day must not count as a result).
        controlled_any = any(self.mode(r["area_id"]) == "control" for r in rooms)
        arm = self.model.arm_today(now) if on["strategy"] and controlled_any else "normal"
        self.arm = arm
        cold_snap = on["weather"] and outdoor_now is not None and any(
            t <= outdoor_now - 8 for when, t, _c in self.forecast if now <= when <= now + timedelta(hours=48))
        self.cold_snap = cold_snap
        occupied_floors = {r.get("floor_id") for r in rooms if r.get("floor_id") and (
            any((st.get(p) or {}).get("state") == "on" or self._recent_on(st.get(p), now) for p in r["presence"]))}
        radiators_heating = any((self.now.get(r["area_id"]) or {}).get("heating") for r in rooms if r.get("heating") != "floor")
        cooling = ventilation.other_cooling(st, (self.settings.get("ventilation") or {}).get("cooling_entity"))
        self.vent_now = None
        if on["ventilation"] and self.vent:
            temps = [t for r in rooms if (t := self.room_temp(r)) is not None]
            comforts = [r["cfg"]["comfort"] for r in rooms]
            own_rooms = self.settings.get("rooms") or {}
            want_v = air.decide([r for r in rooms if not r.get("excluded")] + self.air_rooms, st, self.airwatch, now, away=away,
                                house_temp=sum(temps) / len(temps) if temps else None,
                                comfort=sum(comforts) / len(comforts) if comforts else 21.0, outdoor=outdoor_now,
                                outdoor_dp=air.outdoor_dewpoint(st), own=own_rooms,
                                params=(self.settings.get("ventilation") or {}).get("params") or {},
                                tomorrow_max=max((t for w, t, _c in self.forecast if now + timedelta(hours=6) <= w <= now + timedelta(hours=24)), default=None))
            vs = self.settings.get("ventilation") or {}
            hold = vs.get("hold")
            if hold and datetime.fromisoformat(hold["until"]) > now:
                want_v = {**want_v, "level": hold["level"], "why": hold["why"], "until": hold["until"], "cooling": False}
            elif hold:
                vs["hold"] = None
            # someone turned the unit by hand (not what Heat Pilot sent): leave it for two hours
            lvl_now = (st.get(self.vent.get("level_select") or "") or {}).get("state")
            sent = getattr(self, "vent_sent", None)
            if vs.get("mode") == "control" and sent and lvl_now not in (None, sent[0]) and (now - sent[1]).total_seconds() > 180:
                self.vent_manual_until = now + timedelta(hours=2)
                self.vent_sent = (lvl_now, now)
            if getattr(self, "vent_manual_until", None) and now < self.vent_manual_until:
                want_v = {**want_v, "why": "manual", "paused": True}
            if str(ventilation.mode_now(self.vent, st) or "").lower() in ventilation.PAUSE_MODES:
                want_v = {**want_v, "why": "unit_mode", "paused": True}  # fireplace, away … chosen on the unit
            cur = ventilation.current_level(self.vent, st)
            # how often it agrees with what runs the unit today (shadow): a slowly fading count, so last week weighs most
            va = self.settings.setdefault("vent_agree", {"same": 0.0, "checks": 0.0})
            if cur is not None:
                va["checks"] = va["checks"] * 0.9995 + 1
                va["same"] = va["same"] * 0.9995 + (cur == want_v["level"])
            step, steps = ventilation.current_step(self.vent, st)
            self.vent_now = {**want_v, "current": cur, "same": cur == want_v["level"], "step": step, "steps": steps,
                             "mode": vs.get("mode") or "shadow",
                             "agree": round(100 * va["same"] / va["checks"]) if va["checks"] >= 30 else None, "efficiency": ventilation.efficiency(self.vent, st),
                             "bypass": ventilation.bypass_open(self.vent, st), "calls": ventilation.calls(self.vent, st, want_v["level"]),
                             "temps": {k: self.sensor_c(self.vent.get(k)) for k in ("outdoor", "supply", "extract", "exhaust")},
                             "name": self.vent["name"], "model": self.vent.get("model")}
            if vs.get("mode") == "control" and not want_v.get("paused"):
                cooling = cooling or want_v["cooling"]  # only what the unit really does: a shadow or paused unit cools nothing
        self.cooling_flag = cooling
        out = {}
        heat_n = cold_n = 0
        for r in rooms:
            try:
                a_id = r["area_id"]
                temp = self.room_temp(r)
                rate, _n = self.learning.rate(a_id, r["heating"], outdoor)
                own = (self.settings.get("rooms") or {}).get(a_id, {})
                no_learn = bool(own.get("no_learning"))  # a room hardly used: its own hours and comfort, nothing learned
                own_hours = bool(own.get("fixed_hours")) or no_learn
                by_day = {d: (None if own_hours else self.learning.hours(a_id, d)) for d in range(7)}
                if plan.floor_min(r, {**plan.defaults(r), **r["cfg"]}) is not None:
                    by_day = {d: plan.fill_gaps(h) for d, h in by_day.items()}  # a slow floor: short breaks stay warm
                moving = any((st.get(p) or {}).get("state") == "on" or self._recent_on(st.get(p), now) for p in r["presence"])
                # Heating now: as the valve says - or, for one that never says (an Aqara E1), by its valve position or its
                # setpoint above the room (valves.py). Learned from: how fast the room warms, and what the sun gives.
                heating_now = valves.heating(st, r["thermostats"], temp, self.c)
                valve_pct = valves.room_position(st, r["thermostats"])
                # the valve was asked to heat (its own setpoint a degree over the room): only then is a closed valve stuck
                sps = [self.c(((st.get(th["entity_id"]) or {}).get("attributes") or {}).get("temperature")) for th in r["thermostats"]]
                valve_asked = temp is not None and any(sp is not None and sp >= temp + 1 for sp in sps)
                self.watch.see(r, st, now, heating_now, temp)
                signs = on["signals"] and self.watch.someone(r, st)
                controlled = self.mode(a_id) == "control"
                for th in r["thermostats"]:
                    sp = ((st.get(th["entity_id"]) or {}).get("attributes") or {}).get("temperature")
                    self.watch.see_setpoint(a_id, th["entity_id"], self.c(sp) if isinstance(sp, (int, float)) else None, now,
                                            controlled and on["manual"], sensor_switched(st, th["entity_id"], now))
                held = self.watch.manual_for(a_id, now)
                manual = held if (on["manual"] or (held and held.get("card"))) else None  # the card's hold works without the feature
                hours_today = by_day[now.weekday()]
                self.model.see(a_id, now, temp, outdoor_now, heating_now, sunny, sun_up, sun_now)
                window_open = any((st.get(w) or {}).get("state") == "on" for w in r.get("windows") or [])
                self.thermal.see(a_id, now, temp, outdoor_now, heating_now,
                                 ((sun_now if sun_now is not None else 1.0 if sunny else 0.0) if sun_up else 0.0),
                                 not window_open and not self.sensor_lost(r, now), self.model.loss(a_id), rate)
                cfg_full = {**plan.defaults(r), **r["cfg"]}
                nxt = plan.next_comfort(cfg_full, hours_today, now, by_day=by_day)
                goal = plan.comfort_temp(cfg_full, by_day.get(nxt.weekday()), nxt) if nxt else None
                # (from 0.5 °C short: a few tenths over the model's slow last stretch made minutes per degree huge)
                if nxt and temp is not None and goal is not None and goal > temp + 0.5:
                    mins = self.thermal.minutes_to(a_id, temp, goal, outdoor_now)
                    if mins is not None:
                        rate = mins / (goal - temp)  # the room's own heat model, once it forecasts well: minutes per degree from here
                gap_h = (nxt - now).total_seconds() / 3600 if nxt else None
                drop = self.model.drop(a_id, temp, outdoor_now, gap_h) if (temp is not None and gap_h is not None and gap_h <= 3) else None
                today = now.date().isoformat()
                seen_today = any(((st.get(p) or {}).get("last_changed") or "")[:10] == today or (st.get(p) or {}).get("state") == "on" for p in r["presence"])
                extra = {
                    "door": on["doors"] and any((st.get(d) or {}).get("state") == "on" and not self._recent_on_since(st.get(d), now, 10) for d in r.get("doors") or []),
                    "noshow": bool(r["presence"]) and now.hour >= 12 and not seen_today,
                    "sun_ahead": (self.model.sun_gain(a_id, now, gap_h, self.sun_hours) if self.sun_hours
                                  else self.model.sun_gain(a_id, now, gap_h) if sunny else 0.0) if (on["sun"] and gap_h) else 0.0,
                    "arm": arm, "cold_snap": cold_snap,
                    "floor_active": on["floor"] and r.get("floor_id") in occupied_floors,
                    "buffer": on["floor"] and on["district"] and radiators_heating and self.cooling.buffer_helps() is not False
                              and supply.poor_cooling(getattr(self, "cooling_info", None), float((self.settings.get("district") or {}).get("need", 25.0))),
                    "hold_warm": drop is not None and drop < 0.5,
                    "lead_extra": 0.0 if no_learn else self.learning.lead_extra(a_id),
                    "preheat_for": (self.__dict__.setdefault("_preheat_for", {})).get(a_id),
                }
                want = plan.target(r, r["cfg"], st, now, away, manual, hours_today, temp, rate, moving or signs,
                                   on["shower"] and self.watch.shower(a_id, now), on["sun"] and self.watch.sun_warms(r, st, now),
                                   is_summer, holiday, bool(on["people"] and people.owners_away(st, r.get("owner"))),
                                   bool(coming), self.room_level(r, level, level_hp), spread, cooling, extra, by_day)
                pf = self.__dict__.setdefault("_preheat_for", {})
                if want["why"] in ("preheat", "spread") and nxt:
                    pf[a_id] = nxt.isoformat()  # begun: a water floor carries the warm-up on until then (plan.target)
                elif nxt is None or (pf.get(a_id) and now >= datetime.fromisoformat(pf[a_id])):
                    pf.pop(a_id, None)
                if manual and r["cfg"].get("comfort") and plan.NIGHT_TO <= now.hour < plan.NIGHT_FROM and not no_learn and not self.watch.manual.get(a_id, {}).get("learned") \
                        and not self.watch.manual.get(a_id, {}).get("card"):  # boost and +/- on the card: never learned from
                    self.model.learn_comfort(a_id, manual["temp"], r["cfg"]["comfort"])  # turned by hand: comfort moves a little
                    self.watch.manual[a_id]["learned"] = True
                if controlled and want["temp"] is not None and temp is not None:
                    cold_n += int(want["why"] in ("comfort", "comfort_evening", "occupied") and temp < want["temp"] - 0.5)
                heat_n += int(heating_now and controlled)
                if r["presence"]:
                    self.learning.see_presence(a_id, now, moving)
                self.learning.see_heating(a_id, now, heating_now, temp, want["temp"], r["heating"], outdoor)
                self.learning.see_result(a_id, now, temp, want["temp"], r["cfg"]["comfort"], want["why"])
                in_comfort = plan.comfort_at(cfg_full, hours_today, now)
                flex = float(cfg_full.get("price_flex", plan.PRICE_FLEX)) if want.get("why") == "dear" else 0.0
                aiming = want["temp"] is not None and want["temp"] >= plan.comfort_temp(cfg_full, hours_today, now) - 0.6 - flex
                self.learning.see_arrival(a_id, now, nxt, goal, temp, in_comfort, aiming,
                                          not no_learn and not extra["noshow"] and controlled and not self.sensor_lost(r, now))
                self.timelines[a_id] = plan.forecast(
                    r, r["cfg"], now, by_day, temp, rate, extra,
                    price_at=(lambda t, _r=r: self.room_level(_r, *self._levels(t))) if supply.is_electric(r) else None,
                    sun_at=(lambda t, gap, _a=a_id: self.model.sun_gain(_a, t, gap, self.sun_hours)) if (on["sun"] and self.sun_hours) else None,
                    outdoor_at=self.outdoor_at, loss=self.model.loss(a_id), manual=manual)
                # Floor heating with a slow valve (a W600 keeps ~18 % open while the room is already over): when the room is
                # more than half a degree over, the valve is turned off (or, without an off, asked 2° less) - and back once
                # the room is down at its target.
                # The room sensor is lost and the valve isn't in the room (floor heating): a safe setback until it's back -
                # the valve's own reading is from somewhere else, so neither comfort nor an old number is trusted.
                if supply.is_heat_pump(r) and controlled:
                    want = self._min_run(r, want, now)
                if r.get("heating") == "floor" and want["temp"] is not None and self.sensor_lost(r, now):
                    safe = float(r["cfg"].get("setback") or plan.defaults(r).get("setback") or 18.0)
                    want = {**want, "temp": min(want["temp"], safe), "why": "safe"}
                send = want["temp"]
                if want["why"] == "safe":
                    self.floor_pull[a_id] = False  # no room reading to judge "too warm" by: never off on an old pull
                pulled = self.floor_pull.get(a_id, False)
                rising = self._rising(a_id, now, temp)
                if r.get("heating") == "floor" and send is not None and temp is not None and want["why"] != "safe":
                    # Off at half a degree over - or already at 0.2 over while it is still climbing (0.3°/h or more): the
                    # floor keeps giving heat for an hour after the valve closes, so waiting for +0.5 ends at +1.
                    # A floor that was seen to keep rising after it stopped (thermal.coast) is stopped that much earlier.
                    early = min(1.0, self.thermal.coast(a_id) or 0.0) * 0.8
                    pulled = temp > send + 0.5 or (temp > send + 0.2 - early and rising) or (pulled and temp > send + 0.1)
                    self.floor_pull[a_id] = pulled
                    if pulled:
                        send = max(send - 2.0, 5.0)
                        want = {**want, "pull": True}
                devs, calls, same = [], [], True
                for th in r["thermostats"]:
                    s = st.get(th["entity_id"]) or {}
                    a = dict(s.get("attributes") or {})
                    a["_state"] = s.get("state")
                    prof = th["profile"]
                    # Pulled and the valve can be turned off: off, not 2° less - some (a W600 in a cold basement) keep ~17 %
                    # open at any setpoint below the room, and warm water running through a warm room spoils the cooling.
                    off_pull = pulled and want["temp"] is not None and brands.can_turn_off(a, prof)
                    c = brands.off_calls(th["entity_id"], a, prof) if want["temp"] is None or off_pull else brands.heat_calls(th["entity_id"], a, prof, self.out_unit(send))
                    if off_pull and c and c[0].get("service") == "set_hvac_mode":
                        # Off because the room is warm: the setpoint shown goes to what the room wants too (not an old
                        # 22 °C) - set first, then off, so a valve that turns itself on at a new setpoint is off again.
                        c = [{"domain": "climate", "service": "set_temperature",
                              "data": {"entity_id": th["entity_id"], "temperature": self.out_unit(want["temp"])}}] + c
                    calls += c
                    cur_off = s.get("state") == "off"
                    cur = self.c(a.get("temperature"))
                    if off_pull:
                        same = same and cur_off
                    elif want["temp"] is None:
                        same = same and (cur_off or (cur is not None and cur <= (self.c(a.get("min_temp")) or 5) + 0.1))
                    else:
                        # Another system that turns the valve off once the room is warm enough heats to the same.
                        warm = (room_t := self.room_temp(r)) is not None and room_t >= want["temp"] - 0.3
                        same = same and cur is not None and abs(cur - send) <= 0.5 and (not cur_off or warm)
                    devs.append({"entity_id": th["entity_id"], "name": th["name"], "brand": th["brand"], "state": s.get("state"),
                                 "setpoint": cur, "temp": self.c(a.get("current_temperature")), "action": a.get("hvac_action")})
                self.agree["checks"] += 1
                self.agree["same"] += int(same)
                out[a_id] = {"want": want, "temp": temp, "devices": devs, "calls": calls, "same": same, "mode": self.mode(a_id),
                             "heating": heating_now, "valve": valve_pct, "valve_asked": valve_asked, "occupied": moving or signs, "signs": signs, "rate": rate, "rate_n": _n,
                             "learned": self.learning.known(a_id), "hours_today": by_day[now.weekday()],
                             "loss": self.model.loss(a_id), "sun_gain": self.model.s["sun"].get(a_id), "extra": {k: v for k, v in extra.items() if v},
                             "model": self.thermal.view(a_id), "ontime": self.learning.ontime(a_id), "slope": self._slope(a_id)}
            except Exception:  # noqa: BLE001 - one room's odd device never stops the others
                _LOGGER.exception("Room %s could not be worked out this minute", r.get("name"))
                out[r["area_id"]] = {**(self.now.get(r["area_id"]) or {}), "calls": [], "error": True}  # nothing sent on a guess
        self.now = out
        self.away = away
        # floors really taking extra heat this minute (in control, asked for it) - for judging whether it helps
        self._buffer_on = any((n.get("want") or {}).get("why") == "buffer" and n.get("mode") == "control" for n in out.values())
        self.plant.see(now, out, outdoor_now)
        pcfg = self.plant_cfg()
        self.plant_now = self.plant.decide(pcfg, st, now) if pcfg.get("entity") else None
        self.alerts.check(rooms, out, st, now, outdoor_now, getattr(self, "cooling_info", None))
        from . import watchdog

        bad = watchdog.disobeying(rooms, out, st, self.watch.ours, self.c, lambda a: self.mode(a) == "control",
                                  getattr(self.sender, "last", None), now)
        lost = self.watchdog.see(bad, now)
        self.watchdog.judge(bad, rooms, st, now)
        for plat, names in lost.items():
            restart = bool(self.settings.get("watchdog_restart")) and plat in watchdog.RADIOS and self.watchdog.helps.get(plat, True)
            self.alerts.active.append({"kind": "not_obeying_restart" if restart else "not_obeying", "room": ", ".join(names),
                                       "key": f"obey:{plat}", "rooms": ", ".join(names), "radio": watchdog.RADIOS.get(plat, plat)})
        if on["strategy"] and controlled_any:
            self.model.see_day(heat_n, cold_n)
        if now.minute % 10 == 0:
            self.learning.save()

    def _levels(self, t: datetime) -> tuple[str | None, str | None]:
        """The price levels for an hour ahead (worked out once an hour per round, not for every room's every quarter)."""
        cache = self.__dict__.setdefault("_lv_cache", {})
        key = int(t.timestamp() // 900)  # per quarter: quarter-hour prices are not flattened to the hour
        if key not in cache:
            cache[key] = getattr(self, "levels_at", lambda _t: (None, None))(t)
        return cache[key]

    def outdoor_at(self, t: datetime) -> float | None:
        """The forecast's temperature for that hour (the nearest one within two hours), else the one now."""
        best = min(self.forecast, key=lambda f: abs((f[0] - t).total_seconds()), default=None)
        if best is not None and abs((best[0] - t).total_seconds()) <= 7200:
            return best[1]
        return self.outdoor()

    def cop_at(self, t: datetime) -> float:
        return supply.cop(self.outdoor_at(t), (getattr(self, "forecast_hum", None) or {}).get(sunfeed.hour_key(t)))

    @staticmethod
    def room_level(r: dict[str, Any], level: str | None, level_hp: str | None) -> str | None:
        """The price level a room follows: a heat pump's (price ÷ efficiency), direct electric heating's, or none."""
        if not supply.is_electric(r):
            return None
        return level_hp if supply.is_heat_pump(r) else level

    def _min_run(self, r: dict[str, Any], want: dict[str, Any], now: datetime) -> dict[str, Any]:
        """A heat pump isn't switched on and off again within 10 minutes (each start wears the compressor and costs
        efficiency; runs under ~6 minutes are clearly worse) - except off for an open window. Judged on what the unit
        really did (its own on/off and when that changed), not on what was asked."""
        on = want["temp"] is not None
        for th in r.get("thermostats") or []:
            s = self.ha.states.get(th["entity_id"]) or {}
            if s.get("state") in (None, "unavailable", "unknown"):
                continue
            dev_on = s.get("state") != "off"
            try:
                since = (now - datetime.fromisoformat(s.get("last_changed"))).total_seconds()
            except (TypeError, ValueError):
                continue
            if dev_on != on and since < MIN_RUN_MIN * 60 and want.get("why") != "window":
                if dev_on:  # on only a few minutes: kept on at what it has
                    cur = self.c((s.get("attributes") or {}).get("temperature"))
                    return {**want, "temp": cur if cur is not None else 20.0, "min_run": True}
                return {**want, "temp": None, "min_run": True}  # off only a few minutes: stays off a little
        return want

    def _slope(self, a_id: str) -> float | None:
        """°C an hour over the last half hour or so (from what _rising keeps) - None while too little is seen."""
        h = (self.__dict__.get("_temps") or {}).get(a_id) or []
        if len(h) < 2 or h[-1][0] - h[0][0] < 1500:
            return None
        return round((h[-1][1] - h[0][1]) / ((h[-1][0] - h[0][0]) / 3600), 2)

    def _rising(self, a_id: str, now: datetime, temp: float | None) -> bool:
        """The room is getting warmer by 0.3° an hour or more (over the last 30-40 minutes)."""
        h = self.__dict__.setdefault("_temps", {}).setdefault(a_id, [])
        ts = now.timestamp()  # (seconds, not the wall clock: the clock jumps an hour twice a year)
        if temp is not None:
            h.append((ts, temp))
        h[:] = [x for x in h if ts - x[0] <= 2400]
        old = next((x for x in h if ts - x[0] >= 1800), None)
        if old is None or temp is None:
            return False
        hours = (ts - old[0]) / 3600
        return (temp - old[1]) / hours >= 0.3

    @staticmethod
    def _last_motion(rooms: list[dict[str, Any]], st: dict[str, Any]) -> datetime | None:
        latest = None
        for p in (p for r in rooms for p in r.get("presence") or []):
            s = st.get(p) or {}
            try:
                t = datetime.fromisoformat(s["last_changed"])
            except (KeyError, ValueError, TypeError):
                continue
            latest = t if latest is None or t > latest else latest
        return latest

    def lang(self) -> str:
        code = str(self.ha.config.get("language") or "en")[:2]
        code = "nb" if code in ("no", "nn") else code
        return code if code in ("da", "en", "de", "fr", "nl", "sv", "nb") else "en"

    SENTENCE = {
        "da": ("Sommer – varmen er slukket.", "Ferie – huset holdes køligt.", "Alle er ude – huset er sænket", "Vindue åbent i {r}",
               "{n} rum varmer", "{r} varmer", "{n} rum er sænket", "Alle rum har den rette temperatur."),
        "en": ("Summer – heating is off.", "Holiday – the house is kept cool.", "Everyone is away – the house is turned down", "Window open in {r}",
               "{n} rooms heating", "{r} is heating", "{n} rooms turned down", "Every room is as it should be."),
        "de": ("Sommer – die Heizung ist aus.", "Urlaub – das Haus bleibt kühl.", "Alle sind weg – das Haus ist abgesenkt", "Fenster offen in {r}",
               "{n} Räume heizen", "{r} heizt", "{n} Räume abgesenkt", "Jeder Raum hat die richtige Temperatur."),
        "fr": ("Été – le chauffage est coupé.", "Vacances – la maison reste fraîche.", "Tout le monde est absent – la maison est baissée", "Fenêtre ouverte : {r}",
               "{n} pièces chauffent", "{r} chauffe", "{n} pièces baissées", "Chaque pièce est à la bonne température."),
        "nl": ("Zomer – de verwarming is uit.", "Vakantie – het huis blijft koel.", "Iedereen is weg – het huis is verlaagd", "Raam open in {r}",
               "{n} kamers verwarmen", "{r} verwarmt", "{n} kamers verlaagd", "Elke kamer heeft de juiste temperatuur."),
        "sv": ("Sommar – värmen är avstängd.", "Semester – huset hålls svalt.", "Alla är borta – huset är sänkt", "Fönster öppet i {r}",
               "{n} rum värms", "{r} värms", "{n} rum sänkta", "Alla rum har rätt temperatur."),
        "nb": ("Sommer – varmen er av.", "Ferie – huset holdes kjølig.", "Alle er borte – huset er senket", "Vindu åpent i {r}",
               "{n} rom varmes", "{r} varmes", "{n} rom senket", "Alle rom har riktig temperatur."),
    }

    def sentence(self) -> str:
        """One sentence of what is going on - for the dashboard card and the sensor."""
        t = self.SENTENCE[self.lang()]
        rooms = {r["area_id"]: r for r in self.rooms()}
        whys = [(rooms[a]["name"], (n.get("want") or {}).get("why"), n.get("heating")) for a, n in self.now.items() if a in rooms]
        if getattr(self, "summer_now", False):
            return t[0]
        if getattr(self, "holiday_now", None):
            return t[1]
        parts = []
        if getattr(self, "away", False):
            parts.append(t[2])
        heat = [n for n, w, h in whys if h]
        down = [n for n, w, h in whys if w in ("setback", "owner_away")]
        win = [n for n, w, h in whys if w == "window"]
        if win:
            parts.append(t[3].replace("{r}", win[0]))
        if heat:
            parts.append(t[4].replace("{n}", str(len(heat))) if len(heat) > 1 else t[5].replace("{r}", heat[0]))
        if down:
            parts.append(t[6].replace("{n}", str(len(down))))
        return (". ".join(parts) + ".") if parts else t[7]

    def month_report(self, now: datetime) -> dict[str, Any] | None:
        """Last month: degrees turned down, about how much heat that saved, warm on time, district cooling."""
        first = now.replace(day=1)
        last_month = (first - __import__("datetime").timedelta(days=1)).strftime("%Y-%m")
        days = [d for d in self.learning.s["saved"] if d.startswith(last_month)]
        if not days:
            return None
        rooms = [r for r in self.rooms() if not r.get("excluded")]
        dh = sum(sum(self.learning.s["saved"][d].values()) for d in days)
        pct = round(dh / (24 * len(days) * max(1, len(rooms))) * 6, 1)
        cool = self.cooling.period(sorted(d for d in self.cooling.s if d.startswith(last_month))) if self.meter else None
        return {"month": last_month, "days": len(days), "degree_hours": round(dh), "pct": pct, "cooling": cool,
                "ontime": self.learning.summary(now, [r["area_id"] for r in rooms]).get("ontime")}

    async def send_alerts(self) -> None:
        """Messages for the warnings due now - only to the phones chosen."""
        tz = ZoneInfo(self.ha.config.get("time_zone") or "UTC")
        now = datetime.now(tz)
        due = self.alerts.to_send(self.settings, now)
        lang = self.lang()
        m = self.settings.get("messages") or {}
        if now.day == 1 and now.hour >= 9 and (m.get("kinds") or {}).get("monthly", True) and m.get("targets") \
                and self.alerts.s["sent"].get("monthly") != now.strftime("%Y-%m") and (rep := self.month_report(now)):
            self.alerts.s["sent"]["monthly"] = now.strftime("%Y-%m")
            due.append({"kind": "monthly", **rep})
        for a in due:
            for target in (self.settings.get("messages") or {}).get("targets") or []:
                try:
                    await self.ha.call_service("notify", target, {"title": alerts.TEXT[lang]["title"], "message": alerts.text(a, lang)})
                except Exception:  # noqa: BLE001
                    _LOGGER.warning("Could not send to notify.%s", target)

    def set_messages(self, values: dict[str, Any]) -> None:
        m = self.settings.setdefault("messages", {})
        if "targets" in values:
            m["targets"] = [str(t) for t in values["targets"] or [] if str(t) in self.notify]
        if "night" in values:
            m["night"] = bool(values["night"])
        if "kind" in values:
            m.setdefault("kinds", {})[str(values["kind"])] = bool(values.get("on"))
        if "restart" in values:  # the watchdog may restart Zigbee2MQTT / ZHA / Matter when they drop commands
            self.settings["watchdog_restart"] = bool(values["restart"])
        self.save()

    async def publish(self) -> None:
        """For Energy Pilot (and dashboards): the electric heating now and the hours it plans to heat - only when
        some rooms are heated by electricity."""
        rooms = [r for r in self.rooms() if not r.get("excluded") and supply.is_electric(r)]
        if not rooms:
            return
        heating = [r["name"] for r in rooms if (self.now.get(r["area_id"]) or {}).get("heating")]
        planned = sorted({q["t"] for r in rooms for q in self.timelines.get(r["area_id"]) or []
                          if q["why"] in ("comfort", "preheat", "cheap")})
        try:
            await self.ha.set_state("sensor.varmepilot_elvarme", len(heating),
                                    {"friendly_name": "Varmepilot elvarme", "rooms_heating": heating, "planned": planned[:96],
                                     "price_level": getattr(self, "price_level", None), "icon": "mdi:radiator"})
        except Exception:  # noqa: BLE001
            _LOGGER.debug("Could not publish", exc_info=True)

    def set_district(self, values: dict[str, Any]) -> None:
        d = self.settings.setdefault("district", {})
        for k in ("need", "penalty", "bonus"):
            if k in values:
                if values[k] in (None, ""):
                    d.pop(k, None)
                else:
                    d[k] = float(values[k])
        self.save()

    def set_hotwater(self, values: dict[str, Any]) -> None:
        """Settings -> Hot water: which tank, the temperatures, the shower times, and shadow or control."""
        h = self.settings.setdefault("hotwater", {})
        if values.get("mode") in ("shadow", "control"):
            if h.get("mode") == "control" and values["mode"] == "shadow":
                self.hw_handback = dict(h)  # the tank back to its normal temperature
            h["mode"] = values["mode"]
        for k in ("entity", "temp"):
            if k in values:
                if values[k] and str(values[k]).split(".")[0] in ("water_heater", "switch", "sensor"):
                    h[k] = str(values[k])
                else:
                    h.pop(k, None)
                    if k == "entity":
                        h["mode"] = "shadow"
        for k, lo, hi in (("min", 35, 60), ("normal", 40, 65), ("max", 45, 80), ("legionella", 60, 80)):
            if k in values:
                try:
                    h[k] = max(lo, min(hi, float(values[k])))
                except (TypeError, ValueError):
                    pass
        if "ready" in values and isinstance(values["ready"], list):
            h["ready"] = [str(t)[:5] for t in values["ready"] if re.fullmatch(r"\d{1,2}:\d{2}", str(t)[:5])][:4]
        self.save()

    def plant_cfg(self) -> dict[str, Any]:
        """The heat source's curve: the one found (or chosen) and shadow / control."""
        own = self.settings.get("plant") or {}
        if own.get("entity") == "":
            return {}  # turned off by the user
        return {**(self.plant_found or {}), **own}

    def set_plant(self, values: dict[str, Any]) -> None:
        p = self.settings.setdefault("plant", {})
        if values.get("mode") in ("shadow", "control"):
            if p.get("mode") == "control" and values["mode"] == "shadow":
                self.plant_handback = self.plant.letting_go(self.plant_cfg())  # the curve back where it was
            p["mode"] = values["mode"]
        if "entity" in values:
            e = str(values["entity"] or "")
            if e == "" or e.split(".")[0] in ("number", "input_number"):
                if p.get("mode") == "control":
                    self.plant_handback = self.plant.letting_go(self.plant_cfg())
                else:
                    self.plant.letting_go({})
                p.update({"entity": e, "mode": "shadow"})
        self.save()

    def set_ventilation(self, values: dict[str, Any]) -> None:
        v = self.settings.setdefault("ventilation", {})
        if values.get("mode") in ("shadow", "control"):
            if v.get("mode") == "control" and values["mode"] == "shadow":
                self.vent_handback = True  # give the unit back to its own automatic mode
            v["mode"] = values["mode"]
        if values.get("hold") in ("boost", "away", "auto"):
            # the card's buttons: boost for a while, low while away, or back to Heat Pilot's own choice
            tz = ZoneInfo(self.ha.config.get("time_zone") or "UTC")
            mins = float(values.get("minutes") or (30 if values["hold"] == "boost" else 720))
            v["hold"] = None if values["hold"] == "auto" else {"level": "boost" if values["hold"] == "boost" else "low", "why": "card_" + values["hold"],
                                                              "until": (datetime.now(tz) + timedelta(minutes=mins)).isoformat()}
        if "cooling_entity" in values:
            if values["cooling_entity"]:
                v["cooling_entity"] = str(values["cooling_entity"])
            else:
                v.pop("cooling_entity", None)
        self.save()

    def set_tune(self, key: str, value: Any) -> None:
        spec = features.TUNE.get(key)
        if spec and value in spec[3]:
            self.settings.setdefault("tune", {})[key] = value
            self.save()

    def set_feature(self, key: str, on: bool) -> None:
        if key in features.FEATURES:
            self.settings.setdefault("features", {})[key] = bool(on)
            self.save()

    @staticmethod
    def _recent_on_since(s: dict[str, Any] | None, now: datetime, minutes: float) -> bool:
        """True while the state changed less than `minutes` ago."""
        try:
            return (now - datetime.fromisoformat((s or {})["last_changed"])).total_seconds() < minutes * 60
        except (KeyError, ValueError, TypeError):
            return False

    async def refresh_forecast(self) -> None:
        """The weather's hourly forecast (for a cold snap coming)."""
        w = next((e for e in self.ha.states if e.startswith("weather.")), None)
        if not w:
            return
        try:
            res = await self.ha.call_service("weather", "get_forecasts", {"entity_id": w, "type": "hourly"}, response=True)
            fc = ((res or {}).get("response") or {}).get(w, {}).get("forecast") or []
            self.forecast = [(datetime.fromisoformat(f["datetime"]), float(f["temperature"]), f.get("condition") or "")
                             for f in fc if f.get("temperature") is not None]
            self.forecast_hum = {sunfeed.hour_key(datetime.fromisoformat(f["datetime"])): float(f["humidity"])
                                 for f in fc if isinstance(f.get("humidity"), (int, float))}
            clouds = {}
            for f in fc:
                try:
                    clouds[sunfeed.hour_key(datetime.fromisoformat(f["datetime"]))] = float(f["cloud_coverage"])
                except (KeyError, TypeError, ValueError):
                    continue
            self.clouds = clouds
        except Exception:  # noqa: BLE001
            _LOGGER.debug("No forecast", exc_info=True)
        await self.refresh_energy_pv()

    async def refresh_measured(self) -> None:
        """What it really saves, from the heat meter's and an outdoor sensor's statistics (measured.py) - a few times a day."""
        from datetime import date as _date

        from . import measured

        e = (self.meter or {}).get("energy")
        o = (self.vent or {}).get("outdoor") if getattr(self, "vent", None) else None
        o = o or self.outdoor_stat_sensor()
        since = self.settings.get("control_since")
        if not any(self.mode(r["area_id"]) == "control" for r in self.found):
            since = None  # back in shadow: nothing it controls to measure
        if not (e and o and since):
            self.measured = None
            return
        try:
            tz = ZoneInfo(self.ha.config.get("time_zone") or "UTC")
            unit = str(((self.ha.states.get(o) or {}).get("attributes") or {}).get("unit_of_measurement") or "")
            self.measured = await measured.measure(self.ha, e, o, _date.fromisoformat(since), tz, fahrenheit="F" in unit)
        except Exception:  # noqa: BLE001 - no statistics yet, or Home Assistant busy: the rule of thumb stays
            _LOGGER.debug("Could not measure the saving", exc_info=True)

    def outdoor_stat_sensor(self) -> str | None:
        """An outdoor temperature sensor that keeps statistics (the weather entity keeps none)."""
        import re as _re

        for e, s in sorted(self.ha.states.items()):
            a = s.get("attributes") or {}
            if e.startswith("sensor.") and a.get("device_class") == "temperature" and a.get("state_class") == "measurement" \
                    and _re.search(r"outdoor|outside|udend|ude_|_ude\b|aussen|außen|exterieur|utomhus|utendørs", f"{e} {a.get('friendly_name', '')}", _re.I):
                return e
        return None

    async def refresh_energy_pv(self) -> None:
        """The solar forecast set up in Home Assistant's Energy dashboard (Forecast.Solar and others), hour by hour."""
        try:
            prefs = await self.ha.command({"type": "energy/get_prefs"})
            ids = [i for src in (prefs or {}).get("energy_sources") or [] if src.get("type") == "solar"
                   for i in src.get("config_entry_solar_forecast") or []]
            fc = await self.ha.command({"type": "energy/solar_forecast"}) if ids else None
            self.energy_pv = sunfeed.pv_from_energy(fc, ids)
        except Exception:  # noqa: BLE001
            _LOGGER.debug("No Energy dashboard solar forecast", exc_info=True)

    def sky(self) -> dict[str, Any]:
        """What the front page draws above the house: the sun's place, the weather and how cloudy it is now."""
        st = self.ha.states
        sun = (st.get("sun.sun") or {}).get("attributes") or {}
        w = next((v for e, v in sorted(st.items()) if e.startswith("weather.")), None) or {}
        cloud = (w.get("attributes") or {}).get("cloud_coverage")
        f = self.sun_hours.get(sunfeed.hour_key(datetime.now())) if self.sun_hours else None
        if f is not None:
            cloud = round((1 - f) * 100)
        a = w.get("attributes") or {}
        wind = a.get("wind_speed")
        try:  # m/s whatever the weather entity uses
            unit = str(a.get("wind_speed_unit") or "km/h").lower()
            wind = round(float(wind) / {"km/h": 3.6, "mph": 2.237, "kn": 1.944, "ft/s": 3.281}.get(unit, 1.0), 1)
        except (TypeError, ValueError):
            wind = None
        # snow stays on the ground (and the roof) while it is cold - for up to three days after it fell
        now = datetime.now()
        if w.get("state") in ("snowy", "snowy-rainy"):
            self._snow_at = now
        outdoor = self.c(a.get("temperature"))
        snow_at = getattr(self, "_snow_at", None)
        lying = bool(snow_at and (now - snow_at).total_seconds() < 72 * 3600 and (outdoor is None or outdoor <= 1.5))
        return {"elevation": sun.get("elevation"), "azimuth": sun.get("azimuth"), "condition": w.get("state"), "cloud": cloud,
                "wind": wind, "snow_lying": lying}

    @staticmethod
    def _recent_on(s: dict[str, Any] | None, now: datetime) -> bool:
        from .learning import HOLD_MIN
        try:
            return (now - datetime.fromisoformat((s or {})["last_changed"])).total_seconds() < HOLD_MIN * 60 and (s or {}).get("state") == "off"
        except (KeyError, ValueError, TypeError):
            return False

    def status(self) -> dict[str, Any]:
        rooms = []
        for r in self.rooms():
            n = self.now.get(r["area_id"]) or {}
            rooms.append({k: r[k] for k in ("area_id", "name", "kind", "heating", "temp_sensor", "temp_options", "windows",
                                            "presence", "humidity", "excluded", "fixed_hours", "owner", "floor_id", "doors", "doors_extra", "comfort_learned", "floor_kind") if k in r}
                         | {"heat_type": r["heating"], "cfg": r["cfg"],
                            "temp_names": {e: ((self.ha.states.get(e) or {}).get("attributes") or {}).get("friendly_name") or e for e in r.get("temp_options") or []}, "thermostats": [{k: t[k] for k in ("entity_id", "name", "brand", "platform", "model")}
                                                             for t in r["thermostats"]]} | n)
        own_rooms = self.settings.get("rooms") or {}
        for room in rooms:
            src = next((r for r in self.found if r["area_id"] == room["area_id"]), room)
            room["air"] = air.room_air(src, self.ha.states, own_rooms.get(room["area_id"]))
        a = self.agree
        tz = ZoneInfo(self.ha.config.get("time_zone") or "UTC")
        now = datetime.now(tz)
        for room in rooms:
            room["timeline"] = self.timelines.get(room["area_id"]) or []
        out_t = self.outdoor()
        sun = (self.ha.states.get("sun.sun") or {}).get("state")
        return {"unit": "°F" if self.fahrenheit else "°C", "sent": self.sender.log[:20], "setup_done": bool(self.settings.get("setup_done")), "all_doors": [{"entity_id": e, "name": (self.ha.states.get(e) or {}).get("attributes", {}).get("friendly_name") or e} for e in self.all_doors],
                "arm": getattr(self, "arm", None), "cold_snap": getattr(self, "cold_snap", False), "tune": features.tune_view(self.settings), "month": self.month_report(now), "floors": self.floors, "layout": self.settings.get("layout") or {}, "layout_extra": self.settings.get("layout_extra") or [], "layout_plans": self.settings.get("layout_plans") or {}, "layout_openings": self.settings.get("layout_openings") or {}, "sun": sun, "sun_source": self.sunfeed.source, "sky": self.sky(), "rooms": rooms, "unplaced": self.unplaced, "away": getattr(self, "away", False), "now": now.isoformat(),
                "agree": round(100 * a["same"] / a["checks"]) if a["checks"] else None, "outdoor": out_t,
                "learning": {**self.learning.summary(now, [r["area_id"] for r in rooms if not r.get("excluded")]),
                             "measured": getattr(self, "measured", None)},  # saved on the heat meter, when it can be told
                "features": {k: {"found": bool(self.have.get(k)), "on": bool(getattr(self, "on", {}).get(k))}
                             for k in features.FEATURES if self.have.get(k)},
                "doors": self.doors, "persons": [{"entity_id": p, "name": (self.ha.states.get(p) or {}).get("attributes", {}).get("friendly_name") or p,
                                                  "home": people.home(self.ha.states, p)} for p in people.persons(self.ha.states)],
                "away_why": getattr(self, "away_why", None), "coming": getattr(self, "coming", []),
                "summer": getattr(self, "summer_now", False), "holiday": getattr(self, "holiday_now", None),
                "cooling": getattr(self, "cooling_info", None), "cooling_now": getattr(self, "cooling_now", None),
                "district": self.settings.get("district") or {}, "price_level": getattr(self, "price_level", None),
                "electric": [r["area_id"] for r in rooms if supply.is_electric(r)],
                "alerts": [{**a, "text": alerts.text(a, self.lang())}
                           for a in self.alerts.active],
                "messages": self.settings.get("messages") or {}, "notify": self.notify, "alert_kinds": alerts.KINDS,
                "watchdog_restart": bool(self.settings.get("watchdog_restart")),
                "vent": getattr(self, "vent_now", None), "plant": self.plant_now,
                "hotwater": getattr(self, "hw_now", None), "hotwater_cfg": {**hotwater.DEFAULT, **(self.settings.get("hotwater") or {})},
                "hotwater_found": hotwater.find(self.ha.states),
                "air_rooms": [{"area_id": r["area_id"], "name": r["name"], "floor_id": r.get("floor_id"),
                               **air.room_air(r, self.ha.states, own_rooms.get(r["area_id"]))} for r in self.air_rooms], "ventilation": self.settings.get("ventilation") or {},
                "cooling_options": [{"entity_id": e, "name": (self.ha.states.get(e) or {}).get("attributes", {}).get("friendly_name") or e} for e in self.cooling_options]}

    def outdoor_sensor(self) -> str | None:
        """The weather's or an outdoor sensor's temperature - shown beside the house."""
        st = self.ha.states
        for e, s in st.items():
            if e.startswith("weather."):
                return None if (s.get("attributes") or {}).get("temperature") is None else e
        return None

    def outdoor(self) -> float | None:
        e = self.outdoor_sensor()
        return self.c(((self.ha.states.get(e or "") or {}).get("attributes") or {}).get("temperature"))
