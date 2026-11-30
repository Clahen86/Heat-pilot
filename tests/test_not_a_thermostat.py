"""#81: a heat pump's settings (Husdata H66 over MQTT), cars and RoomMind's overrides came up as rooms - they aren't."""

from heat_pilot.discover import find, not_a_thermostat


def _c(eid, lo, hi, platform="mqtt", name=None):
    return eid, {"min_temp": lo, "max_temp": hi, "friendly_name": name or eid, "hvac_modes": ["heat"]}, platform


def test_settings_cars_and_overrides_are_not_thermostats():
    for eid, a, p in [_c("climate.hp_summer_mode", 0, 30), _c("climate.hp_holiday_mode", 0, 30), _c("climate.hp_alarm_reset", 0, 1),
                      _c("climate.hp_extra_warm_water", 0, 1440), _c("climate.hp_heat_set_1_curvel", 0, 10),
                      _c("climate.hp_heat_set_3_parallel", -10, 10), _c("climate.hp_warm_water_stop_temp", 20, 60),
                      _c("climate.hp_warm_water_difference", 2, 15), _c("climate.hp_elect_heater_max_powr", 1, 4),
                      _c("climate.roommind_stue_override", 5, 35, "roommind"),
                      _c("climate.garage_volkswagen_914333_climate_control", 16, 30, "vag_connect"),
                      _c("climate.seat_leon_electric_climatisation", 7, 35, "pycupra")]:
        assert not_a_thermostat(eid, a, p), eid


def test_real_thermostats_stay():
    for eid, a, p in [_c("climate.stue_thermostat_1", 5, 30, "mqtt"), _c("climate.termostat_traeningsrum_termostat", 4, 35, "zha"),
                      _c("climate.boiler_room_nilan_hvac", 5, 30, "nilan"), _c("climate.roommind_stue", 5, 35, "roommind"),
                      _c("climate.shellywalldisplay_00a90b80e9a9", 5, 35, "shelly"), _c("climate.hp_room_temp_setpoint", 5, 29),
                      _c("climate.badevaerelse_gulv", 5, 45, "tuya")]:
        assert not not_a_thermostat(eid, a, p), eid


def test_a_room_with_only_a_car_in_it_is_no_room():
    states = {"climate.vw": {"state": "off", "attributes": {"min_temp": 16, "max_temp": 30, "friendly_name": "VW climate control"}},
              "climate.hp_summer_mode": {"state": "heat", "attributes": {"min_temp": 0, "max_temp": 30}},
              "climate.stue": {"state": "heat", "attributes": {"min_temp": 5, "max_temp": 30}}}
    ents = [{"entity_id": "climate.vw", "platform": "vag_connect", "area_id": "garage"},
            {"entity_id": "climate.hp_summer_mode", "platform": "mqtt"},
            {"entity_id": "climate.stue", "platform": "mqtt", "area_id": "stue"}]
    rooms = find([{"area_id": "garage", "name": "Garage"}, {"area_id": "stue", "name": "Stue"}], [], ents, states)
    assert [r["area_id"] for r in rooms] == ["stue"]
