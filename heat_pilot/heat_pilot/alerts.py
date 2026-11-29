"""Keeping an eye on the house - shown in the app, and sent as a message only if you choose.

Each kind can be turned off on its own, and messages go only to the phones chosen (none until chosen). The same
warning is sent at most once every 12 hours, and not at night unless allowed.

- mold: humidity at 70 % or more for 6 hours - or a cold room (under 16°) at 65 % or more
- air: CO2 over 1,200 ppm for half an hour
- window: a window open for 30 minutes while it is under 10° outside
- offline: a thermostat that has been unavailable for 30 minutes
- sensor_lost: a room's own temperature sensor gone for 30 minutes (floor heating then holds a safe setback)
- battery: a thermostat's or room sensor's battery under 15 % - for a valve that tells its voltage, by the voltage:
  rechargeable AA cells (1.2 V) make it report a low % while they are full
- too_warm: a room more than 2 degrees above its target for 6 hours while it is under 15° outside - the valve
  doesn't close (stuck, or its battery), or something else heats it
- not_warming: a room that has been heating for 3 hours and is still more than a degree below its target -
  air in the radiator, a valve stuck, or a radiator too small
- not_obeying: two rooms or more on the same radio (Zigbee2MQTT, ZHA, Matter) whose thermostats haven't done what they
  were told for 20 minutes - the radio drops commands (see watchdog.py); "not_obeying_restart" when it is restarted
- cooling: district heating cooling well below what is required today
- valve_low: a room more than a degree below its target for 3 hours while its valve (one that tells its position)
  stays under 25 % open - the valve's own regulation is stuck low (a W600 crept up 0.2 % an hour for three days)
- window_lost: a window contact that has been unavailable for an hour - an open window would go unnoticed
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

KINDS = ["mold", "air", "window", "window_lost", "offline", "sensor_lost", "battery", "not_warming", "valve_low", "too_warm",
         "not_obeying", "cooling", "monthly"]
VALVE_LOW = 25.0  # % open: a cold room's valve under this for 3 hours is stuck low
REPEAT_H = 12
TOO_WARM = 2.0  # degrees over the target ...
TOO_WARM_H = 6  # ... for this long (the sun alone doesn't keep a room 2 degrees too warm for 6 hours)
CELL_LOW_V = 1.1  # per AA cell: empty below this, alkaline or rechargeable


def cells_ok(states: dict[str, Any], battery: str) -> bool:
    """A battery % that says low while the voltage beside it says fine: rechargeable cells (1.2 V) look nearly empty to
    a valve that expects 1.5 V. Valves run on two AA cells; the voltage sensor sits next to the % (…_voltage)."""
    if not battery.endswith("_battery"):
        return False
    vs = states.get(battery[: -len("_battery")] + "_voltage") or {}
    try:
        v = float(vs.get("state"))
    except (TypeError, ValueError):
        return False
    unit = str((vs.get("attributes") or {}).get("unit_of_measurement") or "mV")
    volts = v / 1000 if unit.lower() == "mv" or v > 100 else v
    return 1.5 < volts < 4.0 and volts / 2 >= CELL_LOW_V


def _num(states: dict[str, Any], e: str | None) -> float | None:
    try:
        return float((states.get(e or "") or {}).get("state"))
    except (TypeError, ValueError):
        return None


def _since(s: dict[str, Any] | None) -> datetime | None:
    try:
        return datetime.fromisoformat((s or {})["last_changed"])
    except (KeyError, ValueError, TypeError):
        return None


class Alerts:
    def __init__(self, state: dict[str, Any]) -> None:
        self.s = state.setdefault("alerts", {"sent": {}})
        self.since: dict[str, datetime] = {}  # condition key -> since when it has been true
        self.active: list[dict[str, Any]] = []

    def _hold(self, key: str, true: bool, now: datetime, minutes: float) -> bool:
        """True once the condition has held for `minutes`."""
        if not true:
            self.since.pop(key, None)
            return False
        start = self.since.setdefault(key, now)
        return (now - start).total_seconds() >= minutes * 60

    def check(self, rooms: list[dict[str, Any]], now_rooms: dict[str, dict[str, Any]], states: dict[str, Any], now: datetime,
              outdoor: float | None, cooling: dict[str, Any] | None) -> list[dict[str, Any]]:
        out = []
        for r in rooms:
            a, name = r["area_id"], r["name"]
            n = now_rooms.get(a) or {}
            temp = n.get("temp")
            hum = _num(states, (r.get("humidity") or [None])[0])
            co2 = _num(states, (r.get("co2") or [None])[0])
            if hum is not None and r.get("kind") != "bathroom":
                cold_damp = temp is not None and temp < 16 and hum >= 65
                if self._hold(f"mold:{a}", hum >= 70 or cold_damp, now, 0 if cold_damp else 360):
                    out.append({"kind": "mold", "room": name, "key": f"mold:{a}", "hum": round(hum), "temp": temp})
            if co2 is not None and self._hold(f"air:{a}", co2 >= 1200, now, 30):
                out.append({"kind": "air", "room": name, "key": f"air:{a}", "co2": round(co2)})
            for w in r.get("windows") or []:
                s = states.get(w) or {}
                t = _since(s)
                if s.get("state") in ("unavailable", "unknown") and t and (now - t) >= timedelta(hours=1):
                    out.append({"kind": "window_lost", "room": name, "key": f"window_lost:{w}",
                                "device": (s.get("attributes") or {}).get("friendly_name") or w})
                if s.get("state") == "on" and t and (now - t) >= timedelta(minutes=30) and outdoor is not None and outdoor < 10:
                    out.append({"kind": "window", "room": name, "key": f"window:{w}", "minutes": int((now - t).total_seconds() // 60)})
            for th in r.get("thermostats") or []:
                s = states.get(th["entity_id"]) or {}
                t = _since(s)
                # Silent too: Zigbee2MQTT keeps a lost valve's last state, so it never turns "unavailable" -
                # nothing reported for 3 hours is a valve that fell off the network (it kept heating a bathroom).
                try:
                    heard = datetime.fromisoformat(s.get("last_reported") or s.get("last_updated") or "")
                except (TypeError, ValueError):
                    heard = None
                silent = heard is not None and s.get("state") not in ("unavailable", "unknown") and (now - heard) >= timedelta(hours=3)
                if (s.get("state") in ("unavailable", "unknown") and t and (now - t) >= timedelta(minutes=30)) or silent:
                    out.append({"kind": "offline", "room": name, "key": f"offline:{th['entity_id']}", "device": th["name"]})
            ts = r.get("temp_sensor")
            if ts:
                s = states.get(ts) or {}
                t = _since(s)
                try:
                    float(s.get("state"))
                    gone = False
                except (TypeError, ValueError):
                    gone = True
                if gone and t and (now - t) >= timedelta(minutes=30):
                    out.append({"kind": "sensor_lost", "room": name, "key": f"sensor_lost:{ts}",
                                "device": (s.get("attributes") or {}).get("friendly_name") or ts,
                                "safe": (n.get("want") or {}).get("why") == "safe", "temp": (n.get("want") or {}).get("temp")})
            for b in r.get("batteries") or []:
                v = _num(states, b)
                if v is not None and v < 15 and not cells_ok(states, b):
                    out.append({"kind": "battery", "room": name, "key": f"battery:{b}", "level": round(v),
                                "device": (states.get(b) or {}).get("attributes", {}).get("friendly_name") or b})
            want = (n.get("want") or {}).get("temp")
            heating = bool(n.get("heating"))
            below = temp is not None and want is not None and temp < want - 1
            valve = n.get("valve")
            low = valve is not None and valve < VALVE_LOW and bool(n.get("valve_asked"))  # asked to heat, and doesn't
            if self._hold(f"valve:{a}", below and low, now, 180):
                out.append({"kind": "valve_low", "room": name, "key": f"valve:{a}", "temp": temp, "want": want,
                            "valve": round(valve)})
            elif self._hold(f"warm:{a}", heating and below and not low, now, 180):
                out.append({"kind": "not_warming", "room": name, "key": f"warm:{a}", "temp": temp, "want": want})
            above = temp is not None and want is not None and temp > want + TOO_WARM and outdoor is not None and outdoor < 15
            if self._hold(f"hot:{a}", above and bool(r.get("thermostats")), now, TOO_WARM_H * 60):
                out.append({"kind": "too_warm", "room": name, "key": f"hot:{a}", "temp": round(temp, 1), "want": want})
        if cooling and cooling.get("today") is not None and cooling.get("need") and now.hour >= 18 \
                and cooling["today"] < cooling["need"] - 5:
            out.append({"kind": "cooling", "room": "", "key": f"cooling:{now.date()}", "today": cooling["today"], "need": cooling["need"]})
        self.active = out
        return out

    def to_send(self, settings: dict[str, Any], now: datetime) -> list[dict[str, Any]]:
        """The warnings due to be sent now: kind turned on, recipients chosen, not sent lately, not at night."""
        cfg = settings.get("messages") or {}
        if not cfg.get("targets"):
            return []
        if not cfg.get("night") and (now.hour >= 22 or now.hour < 7):
            return []
        off = set(k for k, v in (cfg.get("kinds") or {}).items() if v is False)
        due = []
        for a in self.active:
            if a["kind"].replace("_restart", "") in off:
                continue
            last = self.s["sent"].get(a["key"])
            if last and now - datetime.fromisoformat(last) < timedelta(hours=REPEAT_H):
                continue
            self.s["sent"][a["key"]] = now.isoformat()
            due.append(a)
        for k in [k for k, v in self.s["sent"].items() if k != "monthly" and now - datetime.fromisoformat(v) > timedelta(days=3)]:
            self.s["sent"].pop(k, None)
        return due


TEXT = {
    "da": {"mold": "Skimmelrisiko i {room}: {hum} % fugt. Luft ud, og hold rummet varmere.",
           "air": "Dårlig luft i {room} ({co2} ppm CO₂). Luft ud et par minutter.",
           "window": "Vinduet i {room} har været åbent i {minutes} min. Varmen er slukket imens.",
           "offline": "{device} i {room} svarer ikke. Tjek batteri eller forbindelse.",
           "sensor_lost": "Rumføleren i {room} svarer ikke. Termostaten styrer på sin egen føler.",
           "sensor_lost_safe": "Rumføleren i {room} svarer ikke. Gulvvarmen holder sikre {temp}°, til føleren er tilbage.",
           "battery": "{device} har {level} % tilbage – skift batteriet.",
           "not_warming": "{room} bliver ikke varmt ({temp}° af {want}°). Måske luft i radiatoren eller en ventil, der sidder fast.",
           "valve_low": "Ventilen i {room} er kun {valve} % åben, selv om rummet er {temp}° af {want}°. Prøv at kalibrere ventilen på termostaten.",
           "window_lost": "Vindueskontakten {device} i {room} svarer ikke. Et åbent vindue bliver ikke opdaget – tjek batteriet.",
           "too_warm": "{room} er for varmt ({temp}° mod {want}°) i flere timer. Måske sidder ventilen fast åben, eller noget andet varmer rummet.",
           "not_obeying": "Radiatorerne i {rooms} gør ikke, hvad Varmepilot beder om ({radio}). Tjek {radio}.",
           "not_obeying_restart": "Radiatorerne i {rooms} gør ikke, hvad Varmepilot beder om. {radio} genstartes.",
           "cooling": "Fjernvarmen: afkøling {today}° i dag – kravet er {need}°. Tjek om nogle radiatorer står helt åbne.",
           "monthly": "Varmepilot i {month}: ca. {pct} % mindre varme end uden. Rummene var varme til tiden {ontime} % af gangene.",
           "title": "Varmepilot"},
    "en": {"mold": "Mould risk in {room}: {hum} % humidity. Air it out and keep the room warmer.",
           "air": "Stale air in {room} ({co2} ppm CO₂). Open a window for a few minutes.",
           "window": "The window in {room} has been open for {minutes} min. Heating is off meanwhile.",
           "offline": "{device} in {room} isn't responding. Check its battery or connection.",
           "sensor_lost": "The room sensor in {room} isn't responding. The thermostat uses its own sensor.",
           "sensor_lost_safe": "The room sensor in {room} isn't responding. The floor heating holds a safe {temp}° until it's back.",
           "battery": "{device} has {level} % left – change the battery.",
           "not_warming": "{room} isn't getting warm ({temp}° of {want}°). Maybe air in the radiator or a stuck valve.",
           "valve_low": "The valve in {room} is only {valve} % open while the room is {temp}° of {want}°. Try calibrating the valve on the thermostat.",
           "window_lost": "The window contact {device} in {room} isn't responding. An open window won't be noticed – check its battery.",
           "too_warm": "{room} has been too warm for hours ({temp}° vs {want}°). Maybe the valve is stuck open, or something else heats the room.",
           "not_obeying": "The radiators in {rooms} don't do what Heat Pilot asks ({radio}). Check {radio}.",
           "not_obeying_restart": "The radiators in {rooms} don't do what Heat Pilot asks. Restarting {radio}.",
           "cooling": "District heating: cooling {today}° today – required is {need}°. Check for radiators fully open.",
           "monthly": "Heat Pilot in {month}: about {pct} % less heat than without. Rooms were warm on time {ontime} % of the time.",
           "title": "Heat Pilot"},
}

TEXT["de"] = {"mold": "Schimmelgefahr in {room}: {hum} % Feuchte. Lüften und den Raum wärmer halten.",
              "air": "Schlechte Luft in {room} ({co2} ppm CO₂). Ein paar Minuten lüften.",
              "window": "Das Fenster in {room} ist seit {minutes} min offen. Die Heizung ist so lange aus.",
              "offline": "{device} in {room} antwortet nicht. Batterie oder Verbindung prüfen.",
              "sensor_lost": "Der Raumfühler in {room} antwortet nicht. Das Thermostat nutzt seinen eigenen Fühler.",
              "sensor_lost_safe": "Der Raumfühler in {room} antwortet nicht. Die Fußbodenheizung hält sichere {temp}°, bis er zurück ist.",
              "battery": "{device} hat noch {level} % – Batterie wechseln.",
              "not_warming": "{room} wird nicht warm ({temp}° von {want}°). Vielleicht Luft im Heizkörper oder ein klemmendes Ventil.",
              "valve_low": "Das Ventil in {room} ist nur {valve} % offen, obwohl der Raum {temp}° von {want}° hat. Kalibriere das Ventil am Thermostat.",
              "window_lost": "Der Fensterkontakt {device} in {room} antwortet nicht. Ein offenes Fenster wird nicht bemerkt – Batterie prüfen.",
              "too_warm": "{room} ist seit Stunden zu warm ({temp}° statt {want}°). Vielleicht klemmt das Ventil offen, oder etwas anderes heizt den Raum.",
              "not_obeying": "Die Heizkörper in {rooms} tun nicht, was Heat Pilot verlangt ({radio}). {radio} prüfen.",
              "not_obeying_restart": "Die Heizkörper in {rooms} tun nicht, was Heat Pilot verlangt. {radio} wird neu gestartet.",
              "cooling": "Fernwärme: Auskühlung heute {today}° – gefordert sind {need}°. Prüfen, ob Heizkörper voll offen stehen.",
              "monthly": "Heat Pilot im {month}: etwa {pct} % weniger Wärme als ohne. Rechtzeitig warm in {ontime} % der Fälle.",
              "title": "Heat Pilot"}
TEXT["fr"] = {"mold": "Risque de moisissure dans {room} : {hum} % d'humidité. Aérez et gardez la pièce plus chaude.",
              "air": "Air vicié dans {room} ({co2} ppm de CO₂). Aérez quelques minutes.",
              "window": "La fenêtre de {room} est ouverte depuis {minutes} min. Le chauffage est coupé en attendant.",
              "offline": "{device} dans {room} ne répond pas. Vérifiez la pile ou la connexion.",
              "sensor_lost": "La sonde de {room} ne répond pas. Le thermostat utilise sa propre sonde.",
              "sensor_lost_safe": "La sonde de {room} ne répond pas. Le plancher chauffant garde {temp}° en sécurité jusqu'à son retour.",
              "battery": "{device} n'a plus que {level} % – changez la pile.",
              "not_warming": "{room} ne chauffe pas ({temp}° sur {want}°). Peut-être de l'air dans le radiateur ou une vanne bloquée.",
              "valve_low": "La vanne de {room} n'est ouverte qu'à {valve} % alors que la pièce est à {temp}° sur {want}°. Essayez de calibrer la vanne sur le thermostat.",
              "window_lost": "Le contact de fenêtre {device} dans {room} ne répond pas. Une fenêtre ouverte ne sera pas détectée – vérifiez la pile.",
              "too_warm": "{room} est trop chaud depuis des heures ({temp}° au lieu de {want}°). La vanne est peut-être bloquée ouverte, ou autre chose chauffe la pièce.",
              "not_obeying": "Les radiateurs de {rooms} n'obéissent pas à Heat Pilot ({radio}). Vérifiez {radio}.",
              "not_obeying_restart": "Les radiateurs de {rooms} n'obéissent pas à Heat Pilot. Redémarrage de {radio}.",
              "cooling": "Chauffage urbain : refroidissement {today}° aujourd'hui – exigé {need}°. Vérifiez les radiateurs ouverts à fond.",
              "monthly": "Heat Pilot en {month} : environ {pct} % de chaleur en moins. Chaud à temps dans {ontime} % des cas.",
              "title": "Heat Pilot"}
TEXT["nl"] = {"mold": "Schimmelrisico in {room}: {hum} % vocht. Lucht en houd de kamer warmer.",
              "air": "Slechte lucht in {room} ({co2} ppm CO₂). Lucht een paar minuten.",
              "window": "Het raam in {room} staat al {minutes} min open. De verwarming is zolang uit.",
              "offline": "{device} in {room} reageert niet. Controleer batterij of verbinding.",
              "sensor_lost": "De kamersensor in {room} reageert niet. De thermostaat gebruikt zijn eigen sensor.",
              "sensor_lost_safe": "De kamersensor in {room} reageert niet. De vloerverwarming houdt veilig {temp}° tot hij terug is.",
              "battery": "{device} heeft nog {level} % – vervang de batterij.",
              "not_warming": "{room} wordt niet warm ({temp}° van {want}°). Misschien lucht in de radiator of een vastzittende klep.",
              "valve_low": "De klep in {room} staat maar {valve} % open terwijl de kamer {temp}° van {want}° is. Kalibreer de klep op de thermostaat.",
              "window_lost": "Het raamcontact {device} in {room} reageert niet. Een open raam wordt niet opgemerkt – controleer de batterij.",
              "too_warm": "{room} is al uren te warm ({temp}° i.p.v. {want}°). Misschien zit de klep open vast, of iets anders verwarmt de kamer.",
              "not_obeying": "De radiatoren in {rooms} doen niet wat Heat Pilot vraagt ({radio}). Controleer {radio}.",
              "not_obeying_restart": "De radiatoren in {rooms} doen niet wat Heat Pilot vraagt. {radio} wordt herstart.",
              "cooling": "Stadsverwarming: afkoeling vandaag {today}° – vereist is {need}°. Controleer of radiatoren volledig open staan.",
              "monthly": "Heat Pilot in {month}: ongeveer {pct} % minder warmte. Op tijd warm in {ontime} % van de keren.",
              "title": "Heat Pilot"}
TEXT["sv"] = {"mold": "Mögelrisk i {room}: {hum} % fukt. Vädra och håll rummet varmare.",
              "air": "Dålig luft i {room} ({co2} ppm CO₂). Vädra några minuter.",
              "window": "Fönstret i {room} har varit öppet i {minutes} min. Värmen är av så länge.",
              "offline": "{device} i {room} svarar inte. Kontrollera batteri eller anslutning.",
              "sensor_lost": "Rumsgivaren i {room} svarar inte. Termostaten använder sin egen givare.",
              "sensor_lost_safe": "Rumsgivaren i {room} svarar inte. Golvvärmen håller säkra {temp}° tills den är tillbaka.",
              "battery": "{device} har {level} % kvar – byt batteri.",
              "not_warming": "{room} blir inte varmt ({temp}° av {want}°). Kanske luft i elementet eller en ventil som fastnat.",
              "valve_low": "Ventilen i {room} är bara {valve} % öppen fast rummet är {temp}° av {want}°. Prova att kalibrera ventilen på termostaten.",
              "window_lost": "Fönsterkontakten {device} i {room} svarar inte. Ett öppet fönster märks inte – kontrollera batteriet.",
              "too_warm": "{room} har varit för varmt i flera timmar ({temp}° mot {want}°). Kanske har ventilen fastnat öppen, eller något annat värmer rummet.",
              "not_obeying": "Elementen i {rooms} gör inte som Heat Pilot ber ({radio}). Kontrollera {radio}.",
              "not_obeying_restart": "Elementen i {rooms} gör inte som Heat Pilot ber. {radio} startas om.",
              "cooling": "Fjärrvärme: avkylning {today}° i dag – kravet är {need}°. Kontrollera om element står helt öppna.",
              "monthly": "Heat Pilot i {month}: ungefär {pct} % mindre värme. Varmt i tid {ontime} % av gångerna.",
              "title": "Heat Pilot"}
TEXT["nb"] = {"mold": "Muggfare i {room}: {hum} % fukt. Luft ut og hold rommet varmere.",
              "air": "Dårlig luft i {room} ({co2} ppm CO₂). Luft ut noen minutter.",
              "window": "Vinduet i {room} har vært åpent i {minutes} min. Varmen er av så lenge.",
              "offline": "{device} i {room} svarer ikke. Sjekk batteri eller tilkobling.",
              "sensor_lost": "Romføleren i {room} svarer ikke. Termostaten bruker sin egen føler.",
              "sensor_lost_safe": "Romføleren i {room} svarer ikke. Gulvvarmen holder trygge {temp}° til den er tilbake.",
              "battery": "{device} har {level} % igjen – bytt batteri.",
              "not_warming": "{room} blir ikke varmt ({temp}° av {want}°). Kanskje luft i radiatoren eller en ventil som har satt seg fast.",
              "valve_low": "Ventilen i {room} er bare {valve} % åpen selv om rommet er {temp}° av {want}°. Prøv å kalibrere ventilen på termostaten.",
              "window_lost": "Vinduskontakten {device} i {room} svarer ikke. Et åpent vindu blir ikke oppdaget – sjekk batteriet.",
              "too_warm": "{room} har vært for varmt i flere timer ({temp}° mot {want}°). Kanskje ventilen står fast åpen, eller noe annet varmer rommet.",
              "not_obeying": "Radiatorene i {rooms} gjør ikke som Heat Pilot ber om ({radio}). Sjekk {radio}.",
              "not_obeying_restart": "Radiatorene i {rooms} gjør ikke som Heat Pilot ber om. {radio} startes på nytt.",
              "cooling": "Fjernvarme: avkjøling {today}° i dag – kravet er {need}°. Sjekk om radiatorer står helt åpne.",
              "monthly": "Heat Pilot i {month}: omtrent {pct} % mindre varme. Varmt i tide {ontime} % av gangene.",
              "title": "Heat Pilot"}


def text(a: dict[str, Any], lang: str) -> str:
    t = TEXT.get(lang, TEXT["en"])
    vals = {k: (f"{v:.1f}" if isinstance(v, float) else v) for k, v in a.items()}
    kind = "sensor_lost_safe" if a["kind"] == "sensor_lost" and a.get("safe") else a["kind"]
    return t[kind].format(**vals)
