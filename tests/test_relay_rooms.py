"""A room with only an electric heater on a switch: found, and Heat Pilot is its thermostat."""
from datetime import datetime, timedelta, timezone

from heat_pilot import discover
from heat_pilot.engine import Pilot

NOW = datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc)


def test_found_with_its_room_sensor_only():
    areas = [{"area_id": "kontor", "name": "Kontor"}, {"area_id": "koekken", "name": "Køkken"}]
    ents = [{"entity_id": "switch.elvarme_kontor", "area_id": "kontor"}, {"entity_id": "sensor.kontor_temp", "area_id": "kontor"},
            {"entity_id": "switch.ovn", "area_id": "koekken"}, {"entity_id": "sensor.koekken_temp", "area_id": "koekken"}]
    st = {"switch.elvarme_kontor": {"state": "off", "attributes": {"friendly_name": "Elvarme kontor"}},
          "sensor.kontor_temp": {"state": "19", "attributes": {"device_class": "temperature"}},
          "switch.ovn": {"state": "off", "attributes": {"friendly_name": "Ovn"}},
          "sensor.koekken_temp": {"state": "20", "attributes": {"device_class": "temperature"}}}
    rooms = discover.find(areas, [], ents, st)
    assert [(r["area_id"], r["relays"], r["heating"]) for r in rooms] == [("kontor", ["switch.elvarme_kontor"], "electric")]


def test_relay_as_a_thermostat():
    p = Pilot.__new__(Pilot)
    off, on = {"state": "off"}, {"state": "on"}
    c, _ = p.relay_calls("switch.h", off, 21.0, 20.5, NOW)
    assert c[0]["service"] == "turn_on"
    assert p.relay_calls("switch.h", on, 21.0, 21.1, NOW + timedelta(minutes=10))[0] == []  # in between: stays on
    assert p.relay_calls("switch.h", on, 21.0, 21.3, NOW + timedelta(minutes=2))[0][0]["service"] == "turn_off"  # off: at once
    assert p.relay_calls("switch.h", off, 21.0, 20.0, NOW + timedelta(minutes=3))[0] == []  # on again: waits its 5 minutes
    assert p.relay_calls("switch.h", off, 21.0, 20.0, NOW + timedelta(minutes=8))[0][0]["service"] == "turn_on"
    assert p.relay_calls("switch.h", on, None, 18.0, NOW + timedelta(minutes=9))[0][0]["service"] == "turn_off"  # a window
    assert p.relay_calls("switch.h", on, 21.0, None, NOW + timedelta(minutes=9))[0][0]["service"] == "turn_off"  # no reading: off
    q = Pilot.__new__(Pilot)
    q.relay_calls("switch.h", off, 21.0, 20.0, NOW, sending=False)
    assert q.relay_calls("switch.h", off, 21.0, 20.0, NOW + timedelta(minutes=1))[0]  # shadow didn't use up the wait


def test_a_whole_round_with_a_relay_room(tmp_path):
    import asyncio

    from tests.test_engine_round import FakeHA, st

    class House(FakeHA):
        def __init__(self):
            super().__init__()
            self.states["switch.elvarme_kontor"] = st("off", friendly_name="Elvarme kontor")
            self.states["sensor.kontor_temp"] = st("18.0", device_class="temperature")

        async def command(self, msg):
            out = await super().command(msg)
            if msg["type"] == "config/area_registry/list":
                out = out + [{"area_id": "kontor", "name": "Kontor", "floor_id": "f0"}]
            if msg["type"] == "config/entity_registry/list":
                for e in out:
                    if e["entity_id"] in ("switch.elvarme_kontor", "sensor.kontor_temp"):
                        e["area_id"] = "kontor"
            return out

    p = Pilot(House(), tmp_path)
    asyncio.run(p.discover())
    p.set_mode("kontor", "control")
    for _ in range(2):
        p.tick()
    k = p.now["kontor"]
    assert not k.get("error") and k["devices"][0]["brand"] == "Relay"
    s = p.status()
    assert any(r["area_id"] == "kontor" for r in s["rooms"])
    asyncio.run(p.control())
