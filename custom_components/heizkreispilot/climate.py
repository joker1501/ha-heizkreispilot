from math import isfinite

from homeassistant.components.climate import (
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
    RestoreClimate,
)
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.event import async_track_state_change_event

from .layout import DOMAIN, room_valves
from .runtime import celsius


async def async_setup_entry(hass, entry, async_add_entities):
    rt = entry.runtime_data
    async_add_entities(
        RoomClimate(rt, k, r)
        for k, r in rt.profile["rooms"].items()
        if not r.get("source")
    )


class RoomClimate(RestoreClimate):
    _attr_has_entity_name = True
    _attr_name = None
    _attr_should_poll = False
    _attr_hvac_modes = [HVACMode.OFF, HVACMode.HEAT]
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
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
        self._attr_native_target_temperature = 20.0

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        # Restored temperatures are converted to Celsius, the native unit.
        stored = await self.async_get_last_climate_data(validate_range=True)
        target = stored.native_target_temperature if stored else None
        if target is not None:
            self._attr_native_target_temperature = round(target, 1)
            old = await self.async_get_last_state()
            if old and old.state == HVACMode.HEAT:
                self._attr_hvac_mode = HVACMode.HEAT
        elif "setpoint" in self.room:
            # Taken over from an earlier thermostat by the assistant.
            self._attr_native_target_temperature = round(self.room["setpoint"], 1)
            self._attr_hvac_mode = HVACMode.HEAT
        self.rt.controls[self.key] = (self.hvac_mode, self.native_target_temperature)
        self.async_on_remove(
            async_track_state_change_event(
                self.hass,
                [self.room["sensor"], *room_valves(self.room)],
                self.changed,
            )
        )

    @callback
    def changed(self, event):
        self.async_write_ha_state()

    @property
    def native_current_temperature(self):
        state = self.hass.states.get(self.room["sensor"])
        if state is None:
            return None
        value = celsius(state.state, state.attributes.get("unit_of_measurement"))
        return value if value is not None and isfinite(value) else None

    @property
    def hvac_action(self):
        if self.hvac_mode == HVACMode.OFF:
            return HVACAction.OFF
        # A room with several valves heats while any of them is open.
        states = [self.hass.states.get(valve) for valve in room_valves(self.room)]
        states = [state.state if state else None for state in states]
        if "on" in states:
            return HVACAction.HEATING
        if any(state != "off" for state in states):
            return None
        return HVACAction.IDLE

    def publish(self):
        self.rt.controls[self.key] = (self.hvac_mode, self.native_target_temperature)
        self.async_write_ha_state()
        self.rt.wake(True)

    async def async_set_temperature(self, **kwargs):
        target = float(kwargs[ATTR_TEMPERATURE])
        if not isfinite(target) or not 5 <= target <= 35:
            raise ValueError("Temperature outside 5–35 °C")
        self._attr_native_target_temperature = round(target, 1)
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
