"""Dash Pilot shows what Varmepilot saves: the measured saving goes out with sensor.varmepilot."""

from types import SimpleNamespace

from heat_pilot import cards


class Pilot:
    def __init__(self, measured):
        self.measured = measured

    def status(self):
        return {"rooms": [], "alerts": []}

    def sentence(self):
        return "Alt er roligt."

    def out_unit(self, v):
        return v


class HA:
    def __init__(self):
        self.states, self.written = {}, []

    async def set_state(self, eid, state, attrs):
        self.written.append(attrs)
        self.states[eid] = {"state": state, "attributes": attrs}


async def test_saving_goes_out_with_the_sensor():
    c, ha = cards.Publisher(), HA()
    await c.publish(ha, Pilot({"pct": 14.2, "pm": 4.1, "sure": True, "since": "2026-11-11", "before": 20, "after": 30}))
    assert ha.written[-1]["saved"] == {"pct": 14.2, "pm": 4.1, "sure": True, "since": "2026-11-11"}


async def test_no_saving_yet_no_attribute():
    c, ha = cards.Publisher(), HA()
    await c.publish(ha, Pilot(None))
    assert "saved" not in ha.written[-1]
