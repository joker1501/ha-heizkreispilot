from math import isfinite

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.restore_state import RestoreEntity

from .layout import DOMAIN
from .runtime import celsius


async def async_setup_entry(hass, entry, async_add_entities):
    rt = entry.runtime_data
    async_add_entities(
        RoomClimate(rt, k, r)
        for k, r in rt.profile["rooms"].items()
        if not r.get("source")
    )


class RoomClimate(ClimateEntity, RestoreEntity):
    _attr_has_entity_name = True
    _attr_name = None
    _attr_should_poll = False
    _attr_hvac_modes = [HVACMode.OFF, HVACMode.HEAT]
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_target_temperature_step = 0.1
    _attr_min_temp = 5
    _attr_max_temp = 35
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )

    def __init__(self, rt, key, room):
        self.rt, self.key, self.room = rt, key, room
        self._attr_unique_id = f"{rt.entry.entry_id}_room_{key}_climate"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{rt.entry.entry_id}_room_{key}")}, name=room["name"]
        )
        self._attr_hvac_mode = HVACMode.OFF
        self._attr_target_temperature = 20.0

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        if old := await self.async_get_last_state():
            # Climate state attributes use the HA unit system.
            target = celsius(
                old.attributes.get(ATTR_TEMPERATURE),
                self.hass.config.units.temperature_unit,
            )
            if target is not None and isfinite(target) and 5 <= target <= 35:
                self._attr_target_temperature = target
                if old.state == "heat":
                    self._attr_hvac_mode = HVACMode.HEAT
        self.rt.controls[self.key] = (self.hvac_mode, self.target_temperature)
        self.async_on_remove(
            async_track_state_change_event(
                self.hass, [self.room["sensor"], self.room["valve"]], self.changed
            )
        )

    @callback
    def changed(self, event):
        self.async_write_ha_state()

    @property
    def current_temperature(self):
        state = self.hass.states.get(self.room["sensor"])
        if state is None:
            return None
        value = celsius(state.state, state.attributes.get("unit_of_measurement"))
        return value if value is not None and isfinite(value) else None

    @property
    def hvac_action(self):
        valve = self.hass.states.get(self.room["valve"])
        if valve is None or valve.state not in ("on", "off"):
            return None
        if valve.state == "on":
            return HVACAction.HEATING
        return HVACAction.OFF if self.hvac_mode == HVACMode.OFF else HVACAction.IDLE

    def publish(self):
        self.rt.controls[self.key] = (self.hvac_mode, self.target_temperature)
        self.async_write_ha_state()
        self.rt.wake(True)

    async def async_set_temperature(self, **kwargs):
        target = float(kwargs[ATTR_TEMPERATURE])
        if not isfinite(target) or not 5 <= target <= 35:
            raise ValueError("Temperature outside 5–35 °C")
        self._attr_target_temperature = round(target, 1)
        self.publish()

    async def async_set_hvac_mode(self, hvac_mode):
        self._attr_hvac_mode = HVACMode(hvac_mode)
        self.publish()

    async def async_turn_on(self):
        await self.async_set_hvac_mode(HVACMode.HEAT)

    async def async_turn_off(self):
        await self.async_set_hvac_mode(HVACMode.OFF)

    async def async_will_remove_from_hass(self):
        self.rt.controls.pop(self.key, None)
        self.rt.wake(True)
        await super().async_will_remove_from_hass()
