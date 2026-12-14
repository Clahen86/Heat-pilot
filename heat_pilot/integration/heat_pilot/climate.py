"""One thermostat per room in Home Assistant: Heat Pilot's room as a plain climate entity - for the usual thermostat
cards, automations, Assist ("set the living room to 22") and Google/Apple Home.

The app keeps doing the thinking. The entity shows the room's temperature and what the plan wants now. Setting a
temperature holds it until the plan's next change (comfort ends, night begins); "auto" goes back to the plan at once;
the "boost" preset warms the room for an hour. None of it is learned from - as with the dashboard card.
"""

from __future__ import annotations

from datetime import timedelta
import logging
from typing import Any

import aiohttp

from homeassistant.components.climate import ClimateEntity, ClimateEntityFeature, HVACAction, HVACMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity, DataUpdateCoordinator, UpdateFailed

from . import DOMAIN, headers

_LOGGER = logging.getLogger(__name__)
SCAN = timedelta(seconds=30)
BOOST = "boost"


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    url = entry.data["url"].rstrip("/")
    session = async_get_clientsession(hass)

    async def fetch() -> dict[str, Any]:
        try:
            async with session.get(f"{url}/api/status", headers=headers(entry), timeout=aiohttp.ClientTimeout(total=20)) as r:
                r.raise_for_status()
                return await r.json()
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise UpdateFailed(f"Varmepilot isn't answering: {err}") from err

    coord = DataUpdateCoordinator(hass, _LOGGER, config_entry=entry, name="Varmepilot", update_method=fetch, update_interval=SCAN)
    await coord.async_config_entry_first_refresh()
    known: set[str] = set()

    @callback
    def new_rooms() -> None:
        rooms = [r for r in (coord.data or {}).get("rooms") or [] if not r.get("excluded") and r.get("area_id") not in known]
        if rooms:
            known.update(r["area_id"] for r in rooms)
            add(RoomThermostat(coord, entry, url, session, r) for r in rooms)

    new_rooms()
    entry.async_on_unload(coord.async_add_listener(new_rooms))  # a room found later gets its thermostat too


class RoomThermostat(CoordinatorEntity, ClimateEntity):
    _attr_has_entity_name = True
    _attr_name = None
    _attr_hvac_modes = [HVACMode.AUTO, HVACMode.HEAT]
    _attr_preset_modes = ["none", BOOST]
    _attr_supported_features = ClimateEntityFeature.TARGET_TEMPERATURE | ClimateEntityFeature.PRESET_MODE
    _attr_target_temperature_step = 0.5

    def __init__(self, coord: DataUpdateCoordinator, entry: ConfigEntry, url: str, session: aiohttp.ClientSession, room: dict[str, Any]) -> None:
        super().__init__(coord)
        self._entry, self._url, self._session = entry, url, session
        self._area = room["area_id"]
        self._attr_unique_id = f"{DOMAIN}_{self._area}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, self._area)}, name=f"Varmepilot {room.get('name') or self._area}",
                                            manufacturer="Varmepilot", model="Room", suggested_area=room.get("name"))

    @property
    def _room(self) -> dict[str, Any]:
        return next((r for r in (self.coordinator.data or {}).get("rooms") or [] if r.get("area_id") == self._area), {})

    @property
    def available(self) -> bool:
        return super().available and bool(self._room)

    @property
    def temperature_unit(self) -> str:
        return UnitOfTemperature.FAHRENHEIT if "F" in str((self.coordinator.data or {}).get("unit") or "") else UnitOfTemperature.CELSIUS

    @property
    def min_temp(self) -> float:
        return 41.0 if self.temperature_unit == UnitOfTemperature.FAHRENHEIT else 5.0

    @property
    def max_temp(self) -> float:
        return 82.0 if self.temperature_unit == UnitOfTemperature.FAHRENHEIT else 28.0

    def _unit(self, c: float | None) -> float | None:
        """The app keeps °C inside; a °F home sees °F."""
        if c is None:
            return None
        return round(c * 9 / 5 + 32, 1) if self.temperature_unit == UnitOfTemperature.FAHRENHEIT else c

    @property
    def current_temperature(self) -> float | None:
        return self._unit(self._room.get("temp"))

    @property
    def target_temperature(self) -> float | None:
        return self._unit((self._room.get("want") or {}).get("temp"))

    @property
    def _held(self) -> bool:
        return (self._room.get("want") or {}).get("why") == "manual"  # a hold from the card, a service or here

    @property
    def hvac_mode(self) -> HVACMode:
        return HVACMode.HEAT if self._held else HVACMode.AUTO

    @property
    def hvac_action(self) -> HVACAction | None:
        h = self._room.get("heating")
        return None if h is None else HVACAction.HEATING if h else HVACAction.IDLE

    @property
    def preset_mode(self) -> str:
        return BOOST if self._room.get("boost") else "none"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        w = self._room.get("want") or {}
        return {"why": w.get("why"), "until": w.get("until"), "control": self._room.get("mode"), "area_id": self._area}

    async def _post(self, body: dict[str, Any]) -> None:
        try:
            async with self._session.post(f"{self._url}/api/hold", json={"area_id": self._area, **body}, headers=headers(self._entry),
                                          timeout=aiohttp.ClientTimeout(total=20)) as r:
                r.raise_for_status()
        except (aiohttp.ClientError, TimeoutError) as err:
            raise HomeAssistantError(f"Varmepilot isn't answering: {err}") from err
        await self.coordinator.async_request_refresh()

    async def async_set_temperature(self, **kwargs: Any) -> None:
        if (t := kwargs.get(ATTR_TEMPERATURE)) is not None:
            await self._post({"temperature": float(t), "until": "next"})

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        if hvac_mode == HVACMode.AUTO:
            await self._post({"resume": True})
        elif hvac_mode == HVACMode.HEAT and self.target_temperature is not None:
            await self._post({"temperature": float(self.target_temperature), "until": "next"})

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        await self._post({"boost": True, "minutes": 60} if preset_mode == BOOST else {"resume": True})
