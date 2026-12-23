"""The thermostats that don't do what they are told - and putting the radio right.

Heat Pilot knows what it sent to each thermostat. When a thermostat still shows something else 20 minutes later (or
has gone unavailable), the command was lost on the way. One room is a valve with a weak battery or a bad signal -
the "offline" warning covers that. Two or more rooms on the same integration at once is the radio: Zigbee2MQTT,
ZHA or Matter dropping commands (it happened here on 4 November 2026, 03-07 at night).

A restart only when it can help: a thermostat that answers but doesn't obey, or the whole radio quiet (nothing on it
reports). Valves that have fallen off the network while the rest of the radio talks fine (their router - a bulb -
switched off at the wall, 27 November 2026) don't come back from a restart: then only the warning, not a restart of
everything every 2 hours. Nor again when the last restart didn't bring the same ones back.

Then a warning is shown (and sent, if messages are chosen) and - only when turned on - the integration is restarted:
Zigbee2MQTT's app, or ZHA / Matter reloaded (Matter Server's app if a reload didn't help). At most once in 2 hours per
integration. A cloud thermostat (Tado, Netatmo …) only gets the warning: a restart here doesn't fix their servers.
"""

from __future__ import annotations

from datetime import datetime, timedelta
import logging
from typing import Any

_LOGGER = logging.getLogger(__name__)
LOST_MIN = 20       # a command not followed for this long is lost
SILENT_H = 3        # a thermostat that hasn't reported anything for this long has fallen off the network
SILENT_QUIET_H = 12  # ... one that only reports a change (Aqara E1): hours of quiet in a steady room is normal
QUIET = ("aqara e1",)
ALIVE_MIN = 30      # a thermostat that reported within this is proof the radio itself works
MIN_ROOMS = 2       # rooms on the same integration before it's the radio, not one valve
PAUSE_H = 2         # between two restarts of the same integration
RADIOS = {"mqtt": "Zigbee2MQTT", "zha": "ZHA", "matter": "Matter"}


def disobeying(rooms: list[dict[str, Any]], now_rooms: dict[str, dict[str, Any]], states: dict[str, Any],
               sent: dict[str, tuple[float, datetime]], to_c, controlled, last_sent: dict[str, datetime] | None = None,
               now: datetime | None = None) -> list[tuple[str, str, str]]:
    """(room name, thermostat, platform) for the thermostats that don't show what Heat Pilot sent them - a setpoint,
    but also "off" (a floor turned off while the room is warm) - and the ones that have gone silent: no report for
    SILENT_H hours while Zigbee2MQTT keeps showing their last state (a valve that fell off the network on 25 November
    2026 kept heating a bathroom to 24 °C for a day, and nothing said so)."""
    out = []
    for r in rooms:
        if not controlled(r["area_id"]):
            continue
        calls = (now_rooms.get(r["area_id"]) or {}).get("calls") or []
        wanted = {c["data"]["entity_id"]: c["data"]["temperature"] for c in calls if c.get("service") == "set_temperature"}
        for th in r.get("thermostats") or []:
            e = th["entity_id"]
            s = states.get(e) or {}
            if s.get("state") in ("unavailable", "unknown"):
                if e in sent:
                    out.append((r["name"], e, th.get("platform") or ""))
                continue
            if now is not None:
                seen = s.get("last_reported") or s.get("last_updated")
                try:
                    hours = SILENT_QUIET_H if any(q in str(th.get("brand") or "").lower() for q in QUIET) else SILENT_H
                    silent = seen and (now - datetime.fromisoformat(seen)).total_seconds() > hours * 3600
                except (TypeError, ValueError):
                    silent = False
                if silent:
                    out.append((r["name"], e, th.get("platform") or ""))
                    continue
            wants_off = any(c.get("service") == "set_hvac_mode" and c["data"].get("entity_id") == e and c["data"].get("hvac_mode") == "off"
                            for c in calls)
            if wants_off and s.get("state") != "off" and now is not None and (last_sent or {}).get(e) \
                    and (now - last_sent[e]).total_seconds() > LOST_MIN * 60:
                out.append((r["name"], e, th.get("platform") or ""))  # told "off" again and again, still heating
                continue
            if e not in wanted or e not in sent:
                continue
            want_c, cur_c = to_c(wanted[e]), to_c((s.get("attributes") or {}).get("temperature"))
            if want_c is None or cur_c is None or abs(want_c - cur_c) <= 0.3:
                continue
            if abs(sent[e][0] - want_c) < 0.05:  # sent, and still not there
                out.append((r["name"], e, th.get("platform") or ""))
    return out


def offline(e: str, states: dict[str, Any], now: datetime) -> bool:
    """Gone from the network: unavailable, or silent for SILENT_H hours - not one that answers but doesn't obey."""
    s = states.get(e) or {}
    if s.get("state") in ("unavailable", "unknown"):
        return True
    return _age(s, now) > SILENT_H * 3600


def _age(s: dict[str, Any], now: datetime) -> float:
    try:
        return (now - datetime.fromisoformat(s.get("last_reported") or s.get("last_updated"))).total_seconds()
    except (TypeError, ValueError):
        return float("inf")


def radio_alive(rooms: list[dict[str, Any]], states: dict[str, Any], platform: str, now: datetime,
                skip: set[str]) -> bool:
    """Another thermostat on the same radio reported lately: the radio works, the bad ones fell off by themselves."""
    for r in rooms:
        for th in r.get("thermostats") or []:
            e = th["entity_id"]
            if (th.get("platform") or "") != platform or e in skip:
                continue
            s = states.get(e) or {}
            if s.get("state") not in ("unavailable", "unknown") and _age(s, now) <= ALIVE_MIN * 60:
                return True
    return False


class Watchdog:
    def __init__(self, state: dict[str, Any]) -> None:
        self.s = state.setdefault("watchdog", {"restarted": {}})
        self.s.setdefault("gone_at_restart", {})
        self.since: dict[str, datetime] = {}
        self.lost: dict[str, list[str]] = {}  # platform -> rooms whose commands are lost (for the warning)
        self.helps: dict[str, bool] = {}  # platform -> a restart can bring them back
        self.gone: dict[str, set[str]] = {}  # platform -> its bad thermostats that are off the network
        self.just_restarted: dict[str, datetime] = {}

    def judge(self, bad: list[tuple[str, str, str]], rooms: list[dict[str, Any]], states: dict[str, Any],
              now: datetime) -> None:
        """For each radio with lost rooms: is a restart worth it? Yes when one of them answers but doesn't obey (the
        radio drops commands), or when the radio is quiet altogether. No when they are off the network while the rest
        of the radio reports, or the same ones stayed off after the last restart."""
        self.helps, self.gone = {}, {}
        for plat in list(self.s["gone_at_restart"]):
            if plat not in self.lost:
                self.s["gone_at_restart"].pop(plat)  # back again: next time a restart may help
        for plat in self.lost:
            mine = {e for _, e, p in bad if p == plat}
            gone = {e for e in mine if offline(e, states, now)}
            self.gone[plat] = gone
            if mine - gone:
                self.helps[plat] = True  # answers, doesn't obey: commands are lost on the way
            elif set(self.s["gone_at_restart"].get(plat) or []) >= gone:
                self.helps[plat] = False  # the last restart didn't bring these back
            else:
                self.helps[plat] = not radio_alive(rooms, states, plat, now, mine)

    def see(self, bad: list[tuple[str, str, str]], now: datetime) -> dict[str, list[str]]:
        """platform -> rooms, for the integrations where at least two rooms have lost commands for 20 minutes."""
        bad_e = {e for _, e, _ in bad}
        for e in list(self.since):
            if e not in bad_e:
                self.since.pop(e)
        rooms: dict[str, set[str]] = {}
        for name, e, plat in bad:
            start = self.since.setdefault(e, now)
            if now - start >= timedelta(minutes=LOST_MIN):
                rooms.setdefault(plat, set()).add(name)
        self.lost = {p: sorted(n) for p, n in rooms.items() if len(n) >= MIN_ROOMS}
        return self.lost

    def due(self, platform: str, now: datetime) -> bool:
        last = self.s["restarted"].get(platform)
        return platform in RADIOS and (not last or now - datetime.fromisoformat(last) >= timedelta(hours=PAUSE_H))

    async def restart(self, ha: Any, platform: str, now: datetime) -> str | None:
        """Restart the radio. Returns what was done (None: nothing could be done here)."""
        self.s["restarted"][platform] = now.isoformat()
        self.s["gone_at_restart"][platform] = sorted(self.gone.get(platform) or [])
        try:
            if platform == "mqtt":
                slug = await _addon(ha, "zigbee2mqtt")
                if not slug:
                    return None  # runs outside Home Assistant (Docker): only the warning
                await ha.call_service("hassio", "addon_restart", {"addon": slug})
                return "Zigbee2MQTT"
            if platform in ("zha", "matter"):
                entries = await ha.command({"type": "config_entries/get", "domain": platform})
                for en in entries or []:
                    await ha.call_service("homeassistant", "reload_config_entry", {"entry_id": en["entry_id"]})
                if platform == "matter" and (slug := await _addon(ha, "matter_server")):
                    last = self.just_restarted.get("matter")
                    if last and now - last < timedelta(hours=PAUSE_H * 2):
                        await ha.call_service("hassio", "addon_restart", {"addon": slug})  # the reload alone didn't help last time
                self.just_restarted[platform] = now
                return RADIOS[platform]
        except Exception:  # noqa: BLE001
            _LOGGER.warning("Could not restart %s", platform, exc_info=True)
        return None


async def _addon(ha: Any, name: str) -> str | None:
    """The slug of an installed app (add-on) whose slug ends in `name`: apps are devices ("hassio", slug) in Home
    Assistant's device registry - None outside Home Assistant OS (Docker) or when it isn't installed."""
    try:
        devices = await ha.command({"type": "config/device_registry/list"})
    except Exception:  # noqa: BLE001
        return None
    for d in devices or []:
        for ident in d.get("identifiers") or []:
            if len(ident) == 2 and ident[0] == "hassio" and str(ident[1]).endswith(name):
                return str(ident[1])
    return None
